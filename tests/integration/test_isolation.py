"""Row-Level Security: o banco recusa outra concessionária mesmo se a aplicação errar o filtro."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import func, insert, select, text, update
from sqlalchemy.exc import ProgrammingError

from flowguard import tenancy
from flowguard.tables import Base, Customer, IncidentEvent, Order, OutboxEvent

# Papéis são lidos antes de se saber quem é a pessoa; não podem depender do escopo dela.
OPEN = {"flowguard_user_roles"}
TENANT_TABLES = [
    table
    for table in Base.metadata.sorted_tables
    if "dealer_id" in table.columns and table.name not in OPEN
]


def totals(repository, scope: str | None, *, foreign_to: str) -> dict[str, int]:
    with tenancy.scoped(scope), repository.session() as session:
        return {
            table.name: session.scalar(
                select(func.count()).select_from(table).where(table.c.dealer_id != foreign_to)
            )
            for table in TENANT_TABLES
        }


def test_every_tenant_table_hides_the_other_dealers(repository, world):
    """Percorre o modelo: tabela nova com ``dealer_id`` e sem política reprova aqui."""
    assert len(TENANT_TABLES) >= 13
    everyone = totals(repository, None, foreign_to=world.d1)
    assert sum(value > 0 for value in everyone.values()) >= 9  # há o que esconder
    assert not any(totals(repository, world.d1, foreign_to=world.d1).values())


def test_own_rows_stay_visible_and_no_scope_sees_nothing(repository, world):
    count = select(func.count()).select_from(Order)
    with repository.session() as session:
        mine = session.scalar(count.where(Order.dealer_id == world.d1))
        everything = session.scalar(count)
    for scope, expected in ((world.d1, mine), ("*", everything), ("", 0)):
        with tenancy.scoped(scope), repository.session() as session:
            assert session.scalar(count) == expected, scope


def test_incident_notes_follow_the_incident(repository, world):
    count = select(func.count()).select_from(IncidentEvent)
    with repository.session() as session:
        everything = session.scalar(count)
    with tenancy.scoped(world.d1), repository.session() as session:
        assert 0 < session.scalar(count) < everything


def test_writes_for_another_dealer_are_refused_by_the_database(repository, world):
    row = {"id": str(uuid4()), "dealer_id": world.d2, "name": "x", "sector": "x", "city": "x"}
    with tenancy.scoped(world.d1), repository.session() as session:
        with pytest.raises(ProgrammingError, match="row-level security"):
            session.execute(insert(Customer).values(**row))
        session.rollback()
        changed = session.execute(
            update(Order).where(Order.dealer_id == world.d2).values(status="CANCELLED")
        )
        assert changed.rowcount == 0


def test_a_missing_filter_in_the_application_does_not_leak(client, world, monkeypatch):
    """O defeito que a segunda barreira existe para conter: uma rota que esquece o escopo."""
    from apps.api import v1

    monkeypatch.setattr(v1, "_scoped", lambda query, _column, _scope: query)
    auth = client.login("operador.d001")
    for path in ("orders", "stock", "invoices", "deliveries", "integrations/jobs", "incidents"):
        answer = client.get(f"/api/v1/{path}?limit=100", headers=auth).json()
        rows = answer["items"] if isinstance(answer, dict) else answer
        assert rows and {row["dealer_id"] for row in rows} <= {world.d1, None}, path


def test_scope_does_not_stick_to_the_pooled_connection(database_url, world):
    from flowguard.persistence import Repository

    single = Repository(database_url, pool_size=1, max_overflow=0)
    count = select(func.count(Order.dealer_id.distinct()))
    try:
        for scope, expected in ((world.d1, 1), (None, 18), ("", 0), (world.d2, 1), (None, 18)):
            with tenancy.scoped(scope), single.session() as session:
                assert session.scalar(count) == expected, scope
    finally:
        single.engine.dispose()


def test_background_work_is_not_restricted(repository, client, world, new_order):
    """Worker e métricas atendem a rede inteira."""
    new_order(upto="CONFIRMED")
    with repository.session() as session:
        assert session.scalar(select(func.count()).select_from(OutboxEvent)) == 1
        assert session.scalar(text("SELECT current_user = session_user"))
    assert "flowguard_outbox_pending 1.0" in client.get("/metrics").text
