"""Operação: banco fora do ar, retenção de dados e rastreamento da API até o SAP."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select, text, update

from flowguard.dealerops.worker import Worker
from flowguard.tables import (
    AuditRow,
    CommandRow,
    IntegrationJob,
    Order,
    OutboxEvent,
    UpstreamCall,
)
from mock_sap.main import Fault

UTC = timezone.utc
NOWHERE = "postgresql+psycopg://nobody:x@127.0.0.1:1/none?connect_timeout=2"


def key() -> dict:
    return {"Idempotency-Key": f"k-{uuid4()}"}


@pytest.fixture
def database_off(client):
    """Troca o banco da API por um endereço que recusa conexão."""
    repository = client.app.state.repository
    alive, repository.engine = repository.engine, create_engine(NOWHERE)
    yield
    repository.engine.dispose()
    repository.engine = alive


# --- banco fora do ar -----------------------------------------------------------------------


def test_database_down_is_503_and_not_an_internal_error(client, order_body, database_off):
    auth = client.login("operador.d001")
    read = client.get("/api/v1/orders", headers=auth)
    write = client.post("/api/v1/orders", json=order_body(), headers={**auth, **key()})
    for response in (read, write):
        assert response.status_code == 503, response.text
        assert response.json()["type"] == "urn:flowguard:problem:database-unavailable"
        assert int(response.headers["retry-after"]) > 0
        assert "127.0.0.1" not in response.text and "nobody" not in response.text


def test_metrics_survive_the_database_and_say_it_is_down(client, database_off):
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "flowguard_database_up 0.0" in response.text
    assert "flowguard_http_requests_total" in response.text
    # Sem banco não se sabe a fila. Repetir o último valor, ou zero, seria mentira.
    assert "flowguard_outbox_pending" not in response.text


def test_metrics_say_the_database_is_up(client):
    body = client.get("/metrics").text
    assert "flowguard_database_up 1.0" in body and "flowguard_outbox_pending" in body


def test_a_query_defect_is_still_an_internal_error(client, monkeypatch):
    """503 pede para tentar de novo. Um SQL errado não melhora com nova tentativa."""

    def broken(_subject):
        with client.app.state.repository.session() as session:
            session.execute(text("SELECT nope FROM flowguard_orders"))

    monkeypatch.setattr(client.app.state.repository, "principal", broken)
    response = client.get("/api/v1/me", headers=client.login("operador.d001"))
    assert response.status_code == 500 and "nope" not in response.text


# --- retenção -------------------------------------------------------------------------------


def count(repository, table, *where) -> int:
    with repository.session() as session:
        return session.scalar(select(func.count()).select_from(table).where(*where))


@pytest.fixture
def aged(repository, settings, provider, new_order):
    """Um pedido sincronizado há 100 dias e outro de hoje."""
    old, recent = new_order(upto="CONFIRMED"), new_order(upto="CONFIRMED")
    asyncio.run(Worker(repository, provider, settings).drain())
    past = datetime.now(UTC) - timedelta(days=100)
    with repository.session() as session, session.begin():
        session.execute(
            update(IntegrationJob)
            .where(IntegrationJob.order_id == old["id"])
            .values(finished_at=past)
        )
        session.execute(
            update(OutboxEvent).where(OutboxEvent.aggregate_id == old["id"])
            .values(published_at=past)
        )  # fmt: skip
        first = session.scalar(
            select(func.min(UpstreamCall.id)).where(UpstreamCall.synthetic.is_(False))
        )
        session.execute(
            update(UpstreamCall).where(UpstreamCall.id == first)
            .values(at=UpstreamCall.at - timedelta(days=200))
        )  # fmt: skip
        session.execute(
            update(CommandRow)
            .where(CommandRow.action == "order.create")
            .values(expires_at=past)
        )
    return old, recent


def test_retention_dry_run_counts_and_deletes_nothing(repository, aged):
    from flowguard.dealerops.retention import purge

    before = [count(repository, t) for t in (IntegrationJob, OutboxEvent, UpstreamCall, CommandRow)]
    found = purge(repository, days=30)
    assert found == {"jobs": 1, "outbox": 1, "upstream_calls": 1, "commands": 2}
    after = [count(repository, t) for t in (IntegrationJob, OutboxEvent, UpstreamCall, CommandRow)]
    assert after == before


def test_retention_removes_only_what_is_finished_and_old(repository, aged):
    from flowguard.dealerops.retention import purge

    old, recent = aged
    orders, audits = count(repository, Order), count(repository, AuditRow)
    synthetic = count(repository, IntegrationJob, IntegrationJob.synthetic.is_(True))
    assert sum(purge(repository, days=30, apply=True).values()) == 5
    assert count(repository, IntegrationJob, IntegrationJob.order_id == old["id"]) == 0
    assert count(repository, IntegrationJob, IntegrationJob.order_id == recent["id"]) == 1
    assert count(repository, IntegrationJob, IntegrationJob.synthetic.is_(True)) == synthetic
    assert count(repository, Order) == orders
    assert count(repository, AuditRow) == audits + 1  # a própria limpeza fica registrada
    assert repository.verify_audit(None)["valid"]
    assert sum(purge(repository, days=30, apply=True).values()) == 0


def test_retention_never_touches_what_still_needs_a_decision(
    repository, settings, provider, sap, new_order
):
    from flowguard.dealerops.retention import purge

    new_order(upto="CONFIRMED")
    worker = Worker(repository, provider, settings.model_copy(update={"worker_max_attempts": 1}))
    sap.faults.append(Fault(status=503))
    assert asyncio.run(worker.drain()) == {"DEAD": 1}
    past = datetime.now(UTC) - timedelta(days=400)
    with repository.session() as session, session.begin():
        session.execute(update(IntegrationJob).values(finished_at=past, created_at=past))
        session.execute(
            update(CommandRow).where(CommandRow.action == "order.confirm")
            .values(state="UNKNOWN", expires_at=past)
        )  # fmt: skip
    purge(repository, days=30, apply=True)
    live = IntegrationJob.synthetic.is_(False)
    assert count(repository, IntegrationJob, live, IntegrationJob.status == "DEAD") == 1
    assert count(repository, CommandRow, CommandRow.state == "UNKNOWN") == 1


def test_retention_refuses_a_window_shorter_than_queue_redelivery(repository):
    """O SQS guarda até 14 dias. Apagar o job antes disso reabriria a porta para o duplicado."""
    from flowguard.dealerops.retention import purge

    with pytest.raises(ValueError, match="15"):
        purge(repository, days=14, apply=True)


# --- rastreamento ---------------------------------------------------------------------------


@pytest.fixture
def spans():
    from flowguard import telemetry

    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    telemetry.setup("test", processor=SimpleSpanProcessor(exporter))
    yield exporter
    telemetry.shutdown()


def test_one_trace_goes_from_the_request_to_sap(
    client, repository, settings, provider, sap, new_order, spans
):
    order = new_order()
    trace = "ab" * 16
    headers = {**client.login("operador.d001"), **key(),
               "traceparent": f"00-{trace}-{'cd' * 8}-01"}  # fmt: skip
    answer = client.post(f"/api/v1/orders/{order['id']}/confirm", headers=headers)
    assert answer.headers["traceparent"].split("-")[1] == trace
    spans.clear()
    asyncio.run(Worker(repository, provider, settings).drain())
    mine = [s for s in spans.get_finished_spans() if f"{s.context.trace_id:032x}" == trace]
    names = [s.name for s in mine]
    assert "job order.confirmed.v1" in names and "SAP POST order.confirmed.v1" in names
    job = next(s for s in mine if s.name.startswith("job "))
    call = next(s for s in mine if s.name.startswith("SAP POST"))
    assert call.parent.span_id == job.context.span_id
    assert job.attributes["flowguard.outcome"] == "SUCCEEDED"


def test_spans_carry_no_tenant_person_or_document(
    client, repository, settings, provider, world, new_order, spans
):
    order = new_order(upto="CONFIRMED")
    asyncio.run(Worker(repository, provider, settings).drain())
    body = " ".join(s.to_json() for s in spans.get_finished_spans())
    assert "SAP POST" in body
    for private in (world.d1, world.customer, order["id"], order["external_reference"], "operador"):
        assert private not in body


def test_trace_survives_the_queue_without_an_exporter(client, repository, new_order):
    """Sem coletor configurado, o identificador ainda acompanha o pedido até a fila."""
    order = new_order()
    trace = "12" * 16
    headers = {**client.login("operador.d001"), **key(),
               "traceparent": f"00-{trace}-{'34' * 8}-01"}  # fmt: skip
    client.post(f"/api/v1/orders/{order['id']}/confirm", headers=headers)
    with repository.session() as session:
        event = session.scalars(
            select(OutboxEvent).where(OutboxEvent.aggregate_id == order["id"])
        ).one()
    assert event.traceparent.split("-")[1] == trace
