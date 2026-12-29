"""Fixtures. Os testes marcados com ``db`` usam um PostgreSQL real.

    TEST_DATABASE_URL=postgresql+psycopg://postgres:test@127.0.0.1:55439/postgres

O banco migrado e semeado vira um template; cada teste recebe um clone próprio. Sem a variável,
esses testes são pulados; com REQUIRE_POSTGRES=1 (CI), a falta dela é erro.
"""

from __future__ import annotations

import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fg_support import make_provider
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url

from flowguard import migrate
from flowguard.config import Settings
from flowguard.dealerops.seed import seed
from flowguard.persistence import Repository
from flowguard.tables import Customer, Dealer, Product, Stock
from mock_sap.main import app as sap_app

ADMIN_URL = os.getenv("TEST_DATABASE_URL", "")


def _sql(statement: str, url: str = "") -> None:
    engine = create_engine(url or ADMIN_URL, isolation_level="AUTOCOMMIT")
    with engine.connect() as connection:
        connection.execute(text(statement))
    engine.dispose()


def _url(name: str) -> str:
    return make_url(ADMIN_URL).set(database=name).render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def template():
    if not ADMIN_URL:
        if os.getenv("REQUIRE_POSTGRES"):
            pytest.fail("REQUIRE_POSTGRES está ligado, mas TEST_DATABASE_URL não foi definida")
        pytest.skip("defina TEST_DATABASE_URL para rodar os testes com PostgreSQL")
    name = f"fg_template_{uuid4().hex[:8]}"
    _sql(f"CREATE DATABASE {name}")
    # Como no Compose: tabelas num schema com o nome do usuário, achado pelo "$user".
    _sql("CREATE SCHEMA AUTHORIZATION CURRENT_USER", _url(name))
    migrate.upgrade(_url(name))
    repository = Repository(_url(name))
    generator = seed(repository)
    repository.engine.dispose()
    yield SimpleNamespace(name=name, generator=generator)
    _sql(f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture
def database_url(template):
    name = f"fg_test_{uuid4().hex[:8]}"
    _sql(f"CREATE DATABASE {name} TEMPLATE {template.name}")
    yield _url(name)
    _sql(f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture
def repository(database_url):
    found = Repository(database_url, pool_size=20)
    yield found
    found.engine.dispose()


@pytest.fixture
def settings(database_url):
    return Settings(
        _env_file=None, environment="ci", demo_auth=True, database_url=database_url,
        enable_sap_write=True, allow_invoice_release=True, allow_fi_posting=True,
        rate_limit_per_minute=100_000,
    )  # fmt: skip


@pytest.fixture
def sap():
    """Mock SAP em memória, limpo a cada teste."""
    sap_app.state.faults.clear()
    sap_app.state.commands.clear()
    sap_app.state.versions.clear()
    sap_app.state.order_effects.clear()
    sap_app.state.scenario = "normal"
    return sap_app.state


@pytest.fixture
def provider(sap):
    return make_provider()


@pytest.fixture
def client(settings, provider):
    from fastapi.testclient import TestClient

    from apps.api.main import create_app

    app = create_app(settings, provider)
    with TestClient(app, raise_server_exceptions=False) as found:
        found.login = lambda subject: {"Authorization": f"Bearer {app.state.demo.token(subject)}"}
        yield found


@pytest.fixture
def world(repository):
    """Referências prontas: duas concessionárias, cliente e um SKU com estoque controlado."""
    with repository.session() as session, session.begin():
        first, second = session.scalars(select(Dealer).order_by(Dealer.code).limit(2)).all()
        customer = session.scalars(select(Customer).where(Customer.dealer_id == first.id)).first()
        other = session.scalars(select(Customer).where(Customer.dealer_id == second.id)).first()
        product = session.scalars(select(Product).where(Product.sku == "PEC-001")).one()
        stock = session.get(Stock, (first.id, product.id))
        stock.on_hand, stock.reserved = 10, 0
        return SimpleNamespace(
            d1=first.id, d2=second.id, customer=customer.id, other_customer=other.id,
            sku=product.sku, product=product.id, price=product.price,
        )  # fmt: skip


@pytest.fixture
def order_body(world):
    def build(qty: int = 1, **changes) -> dict:
        return {
            "customer_id": world.customer, "external_reference": f"T-{uuid4().hex[:10]}",
            "currency": "BRL", "declared_total": str(world.price * qty),
            "items": [{"sku": world.sku, "qty": qty}], **changes,
        }  # fmt: skip

    return build


@pytest.fixture
def new_order(client, order_body):
    """Cria (e opcionalmente avança) um pedido pela API."""

    def build(qty: int = 1, upto: str = "VALIDATED", **changes) -> dict:
        auth = client.login("operador.d001")

        def call(path: str, body: dict | None = None):
            headers = {**auth, "Idempotency-Key": f"k-{uuid4()}"}
            response = client.post(f"/api/v1{path}", json=body, headers=headers)
            assert response.status_code in (200, 201), response.text
            return response.json()

        order = call("/orders", order_body(qty, **changes))
        steps = [("CONFIRMED", lambda i: call(f"/orders/{i}/confirm")),
                 ("ALLOCATED", lambda i: call("/allocations", {"order_id": i})),
                 ("SHIPPED", lambda i: call(f"/orders/{i}/ship")),
                 ("DELIVERED", lambda i: call(f"/orders/{i}/deliver"))]  # fmt: skip
        for state, step in steps:
            if order["status"] == upto:
                break
            order = step(order["id"])
            assert order["status"] == state
        return order

    return build
