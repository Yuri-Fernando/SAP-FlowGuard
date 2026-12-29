"""Tabelas SQL do FlowGuard. A fonte do schema em produção é ``migrations/`` (Alembic).

``dealer_id`` é o tenant. As FKs compostas ``(id, dealer_id)`` impedem, no próprio banco, que
um item, uma entrega ou uma fatura aponte para o pedido de outra concessionária.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

MONEY = Numeric(14, 2)
Id = Uuid(as_uuid=False)
BigId = BigInteger().with_variant(Integer, "sqlite")
At = DateTime(timezone=True)


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


def order_fk(cascade: bool = False) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["order_id", "dealer_id"],
        ["flowguard_orders.id", "flowguard_orders.dealer_id"],
        ondelete="CASCADE" if cascade else None,
    )


# --- v0.1 -----------------------------------------------------------------------------------


class ExceptionRow(Base):
    __tablename__ = "flowguard_exceptions"

    exception_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    rule_id: Mapped[str] = mapped_column(String(32), index=True)
    source_document_id: Mapped[str] = mapped_column(String(80), index=True)
    status: Mapped[str] = mapped_column(String(24), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(At)
    updated_at: Mapped[datetime] = mapped_column(At)
    # v0.2: nulos nas exceções dos monitores O2C/P2P/FI, que não têm concessionária.
    dealer_id: Mapped[str | None] = mapped_column(Id, index=True)
    order_id: Mapped[str | None] = mapped_column(Id, index=True)


class ApprovalRow(Base):
    __tablename__ = "flowguard_approvals"

    approval_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    exception_id: Mapped[str] = mapped_column(String(36), index=True)
    state: Mapped[str] = mapped_column(String(24), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(At)
    # v0.2: nulos nas aprovações antigas, que por isso não autorizam mais nada.
    dealer_id: Mapped[str | None] = mapped_column(Id, index=True)
    command_hash: Mapped[str | None] = mapped_column(String(64))


class AuditRow(Base):
    __tablename__ = "flowguard_audit_events"

    event_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    correlation_id: Mapped[str] = mapped_column(String(36), index=True)
    event_type: Mapped[str] = mapped_column(String(80), index=True)
    actor: Mapped[str] = mapped_column(String(120))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    occurred_at: Mapped[datetime] = mapped_column(At)
    dealer_id: Mapped[str | None] = mapped_column(Id, index=True)
    resource_id: Mapped[str | None] = mapped_column(String(80), index=True)
    prev_hash: Mapped[str | None] = mapped_column(String(64))
    event_hash: Mapped[str | None] = mapped_column(String(64))


class IdempotencyRow(Base):
    """Resultados da v0.1, sem hash do comando. Só leitura: uma chave daqui não é reutilizável."""

    __tablename__ = "flowguard_idempotency"

    idempotency_key: Mapped[str] = mapped_column(String(160), primary_key=True)
    action: Mapped[str] = mapped_column(String(80))
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(At)


# --- v0.2: comandos, identidade -------------------------------------------------------------


class CommandRow(Base):
    __tablename__ = "flowguard_commands"
    __table_args__ = (
        CheckConstraint("state IN ('IN_PROGRESS','COMPLETED','FAILED','UNKNOWN')", "state"),
        Index("ix_flowguard_commands_state_expires", "state", "expires_at"),
    )

    dealer_id: Mapped[str] = mapped_column(Id, primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(160), primary_key=True)
    actor: Mapped[str] = mapped_column(String(120))
    action: Mapped[str] = mapped_column(String(80))
    command_hash: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(16))
    approval_id: Mapped[str | None] = mapped_column(String(36))
    response_status: Mapped[int | None]
    response_body: Mapped[Any | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(At)
    lease_until: Mapped[datetime] = mapped_column(At)
    expires_at: Mapped[datetime] = mapped_column(At)


class Dealer(Base):
    __tablename__ = "flowguard_dealers"

    id: Mapped[str] = mapped_column(Id, primary_key=True)
    code: Mapped[str] = mapped_column(String(16), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    region: Mapped[str] = mapped_column(String(40))
    active: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(At)


class User(Base):
    __tablename__ = "flowguard_users"

    id: Mapped[str] = mapped_column(Id, primary_key=True)
    subject: Mapped[str] = mapped_column(String(120), unique=True)
    display_name: Mapped[str] = mapped_column(String(120))
    active: Mapped[bool] = mapped_column(Boolean)


class UserRole(Base):
    __tablename__ = "flowguard_user_roles"
    __table_args__ = (
        CheckConstraint("role IN ('VIEWER','OPERATOR','REVIEWER','AUDITOR','ADMIN')", "role"),
        UniqueConstraint("user_id", "dealer_id", "role"),
    )

    id: Mapped[str] = mapped_column(Id, primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("flowguard_users.id"))
    dealer_id: Mapped[str | None] = mapped_column(ForeignKey("flowguard_dealers.id"))
    role: Mapped[str] = mapped_column(String(16))


# --- v0.2: DealerOps ------------------------------------------------------------------------


class Customer(Base):
    __tablename__ = "flowguard_customers"
    __table_args__ = (UniqueConstraint("id", "dealer_id"),)

    id: Mapped[str] = mapped_column(Id, primary_key=True)
    dealer_id: Mapped[str] = mapped_column(ForeignKey("flowguard_dealers.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    sector: Mapped[str] = mapped_column(String(40))
    city: Mapped[str] = mapped_column(String(80))


class Product(Base):
    __tablename__ = "flowguard_products"
    __table_args__ = (CheckConstraint("price >= 0", "price"),)

    id: Mapped[str] = mapped_column(Id, primary_key=True)
    sku: Mapped[str] = mapped_column(String(32), unique=True)
    category: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(120))
    unit: Mapped[str] = mapped_column(String(8))
    price: Mapped[Decimal] = mapped_column(MONEY)
    active: Mapped[bool] = mapped_column(Boolean)


class Stock(Base):
    __tablename__ = "flowguard_stock"
    __table_args__ = (CheckConstraint("reserved >= 0 AND reserved <= on_hand", "no_oversell"),)

    dealer_id: Mapped[str] = mapped_column(ForeignKey("flowguard_dealers.id"), primary_key=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("flowguard_products.id"), primary_key=True)
    on_hand: Mapped[int]
    reserved: Mapped[int]
    version: Mapped[int]
    updated_at: Mapped[datetime] = mapped_column(At)


class Order(Base):
    __tablename__ = "flowguard_orders"
    __table_args__ = (
        UniqueConstraint("id", "dealer_id"),
        UniqueConstraint("dealer_id", "external_reference"),
        ForeignKeyConstraint(
            ["customer_id", "dealer_id"],
            ["flowguard_customers.id", "flowguard_customers.dealer_id"],
        ),
        CheckConstraint(
            "status IN ('DRAFT','VALIDATED','CONFIRMED','BACKORDER','ALLOCATED','SHIPPED',"
            "'DELIVERED','CANCELLED')",
            "status",
        ),
        CheckConstraint("total >= 0", "total"),
        Index("ix_flowguard_orders_scope", "dealer_id", "status", "requested_at"),
        Index("ix_flowguard_orders_cursor", "requested_at", "id"),
    )

    id: Mapped[str] = mapped_column(Id, primary_key=True)
    dealer_id: Mapped[str] = mapped_column(ForeignKey("flowguard_dealers.id"))
    customer_id: Mapped[str] = mapped_column(Id)
    external_reference: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(16))
    currency: Mapped[str] = mapped_column(String(3))
    total: Mapped[Decimal] = mapped_column(MONEY)
    revision: Mapped[int]
    origin: Mapped[str] = mapped_column(String(16))  # seed | api
    sap_document: Mapped[str | None] = mapped_column(String(40))
    requested_at: Mapped[datetime] = mapped_column(At)
    validated_at: Mapped[datetime | None] = mapped_column(At)
    updated_at: Mapped[datetime] = mapped_column(At)


class OrderItem(Base):
    __tablename__ = "flowguard_order_items"
    __table_args__ = (
        order_fk(cascade=True),
        UniqueConstraint("id", "dealer_id"),
        CheckConstraint("qty > 0", "qty"),
    )

    id: Mapped[str] = mapped_column(Id, primary_key=True)
    order_id: Mapped[str] = mapped_column(Id, index=True)
    dealer_id: Mapped[str] = mapped_column(Id)
    product_id: Mapped[str] = mapped_column(ForeignKey("flowguard_products.id"))
    qty: Mapped[int]
    qty_reserved: Mapped[int]
    unit_price: Mapped[Decimal] = mapped_column(MONEY)
    line_total: Mapped[Decimal] = mapped_column(MONEY)


class Delivery(Base):
    __tablename__ = "flowguard_deliveries"
    __table_args__ = (
        order_fk(),
        UniqueConstraint("id", "dealer_id"),
        CheckConstraint("status IN ('PLANNED','SHIPPED','DELIVERED','CANCELLED')", "status"),
        Index("ix_flowguard_deliveries_scope", "dealer_id", "status", "planned_at"),
    )

    id: Mapped[str] = mapped_column(Id, primary_key=True)
    order_id: Mapped[str] = mapped_column(Id, index=True)
    dealer_id: Mapped[str] = mapped_column(Id)
    planned_at: Mapped[datetime] = mapped_column(At)
    actual_at: Mapped[datetime | None] = mapped_column(At)
    status: Mapped[str] = mapped_column(String(16))


class DeliveryItem(Base):
    __tablename__ = "flowguard_delivery_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["delivery_id", "dealer_id"],
            ["flowguard_deliveries.id", "flowguard_deliveries.dealer_id"],
        ),
        ForeignKeyConstraint(
            ["order_item_id", "dealer_id"],
            ["flowguard_order_items.id", "flowguard_order_items.dealer_id"],
        ),
        CheckConstraint("qty >= 0", "qty"),
    )

    id: Mapped[str] = mapped_column(Id, primary_key=True)
    delivery_id: Mapped[str] = mapped_column(Id, index=True)
    order_item_id: Mapped[str] = mapped_column(Id, index=True)
    dealer_id: Mapped[str] = mapped_column(Id)
    qty: Mapped[int]


class Invoice(Base):
    """Fatura e vínculo com FI. Faturado/contabilizado não é estado do pedido."""

    __tablename__ = "flowguard_invoices"
    __table_args__ = (
        order_fk(),
        CheckConstraint("amount >= 0", "amount"),
        # Sem UNIQUE em document_ref: referência duplicada é um defeito a detectar (C06).
        Index("ix_flowguard_invoices_document", "dealer_id", "document_ref"),
        Index("ix_flowguard_invoices_issued", "dealer_id", "issued_at"),
    )

    id: Mapped[str] = mapped_column(Id, primary_key=True)
    order_id: Mapped[str] = mapped_column(Id, index=True)
    dealer_id: Mapped[str] = mapped_column(Id)
    document_ref: Mapped[str] = mapped_column(String(40))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(String(3))
    issued_at: Mapped[datetime] = mapped_column(At)
    fi_document: Mapped[str | None] = mapped_column(String(40))
    fi_posted_at: Mapped[datetime | None] = mapped_column(At)


class OrderEvent(Base):
    __tablename__ = "flowguard_order_events"
    __table_args__ = (order_fk(cascade=True),)

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(Id, index=True)
    dealer_id: Mapped[str] = mapped_column(Id)
    at: Mapped[datetime] = mapped_column(At)
    actor: Mapped[str] = mapped_column(String(120))
    event_type: Mapped[str] = mapped_column(String(40))
    detail: Mapped[dict[str, Any]] = mapped_column(JSON)


# --- v0.2: integração -----------------------------------------------------------------------


class OutboxEvent(Base):
    __tablename__ = "flowguard_outbox"
    __table_args__ = (
        Index(
            "ix_flowguard_outbox_pending",
            "created_at",
            postgresql_where=text("published_at IS NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(Id, primary_key=True)
    dealer_id: Mapped[str] = mapped_column(ForeignKey("flowguard_dealers.id"))
    aggregate_id: Mapped[str] = mapped_column(Id, index=True)
    event_type: Mapped[str] = mapped_column(String(60))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    correlation_id: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(At)
    published_at: Mapped[datetime | None] = mapped_column(At)
    traceparent: Mapped[str | None] = mapped_column(String(55))


class IntegrationJob(Base):
    __tablename__ = "flowguard_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','IN_PROGRESS','RETRY','UNKNOWN','SUCCEEDED','DEAD')", "status"
        ),
        Index("ix_flowguard_jobs_due", "status", "next_attempt_at"),
    )

    id: Mapped[str] = mapped_column(Id, primary_key=True)
    event_id: Mapped[str] = mapped_column(Id, unique=True)  # reentrega não duplica o job
    dealer_id: Mapped[str] = mapped_column(ForeignKey("flowguard_dealers.id"), index=True)
    order_id: Mapped[str] = mapped_column(Id, index=True)
    operation: Mapped[str] = mapped_column(String(60))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16))
    attempts: Mapped[int]
    next_attempt_at: Mapped[datetime] = mapped_column(At)
    lease_until: Mapped[datetime | None] = mapped_column(At)
    lease_token: Mapped[str | None] = mapped_column(Id)
    correlation_id: Mapped[str] = mapped_column(String(36), index=True)
    last_error_code: Mapped[str | None] = mapped_column(String(40))
    last_error: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(At)
    finished_at: Mapped[datetime | None] = mapped_column(At)
    synthetic: Mapped[bool] = mapped_column(Boolean)
    traceparent: Mapped[str | None] = mapped_column(String(55))


class UpstreamCall(Base):
    """Uma linha por chamada ao SAP: base de p50/p95/p99 e disponibilidade."""

    __tablename__ = "flowguard_upstream_calls"

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(At, index=True)
    operation: Mapped[str] = mapped_column(String(60))
    status_code: Mapped[int | None]  # nulo = sem resposta (timeout ou rede)
    latency_ms: Mapped[float]
    synthetic: Mapped[bool] = mapped_column(Boolean)


class WorkerBeat(Base):
    """Batimento de cada worker. O circuito do SAP vive na memória dele, não na da API."""

    __tablename__ = "flowguard_workers"

    id: Mapped[str] = mapped_column(String(120), primary_key=True)
    circuit: Mapped[str] = mapped_column(String(20))
    seen_at: Mapped[datetime] = mapped_column(At)


# --- v0.2: operação -------------------------------------------------------------------------


class Incident(Base):
    __tablename__ = "flowguard_incidents"
    __table_args__ = (
        CheckConstraint("status IN ('OPEN','ACKNOWLEDGED','RESOLVED')", "status"),
        Index(
            "uq_flowguard_incidents_active",
            "fingerprint",
            unique=True,
            postgresql_where=text("status <> 'RESOLVED'"),
            sqlite_where=text("status <> 'RESOLVED'"),
        ),
        Index("ix_flowguard_incidents_scope", "dealer_id", "status", "opened_at"),
    )

    id: Mapped[str] = mapped_column(Id, primary_key=True)
    dealer_id: Mapped[str | None] = mapped_column(ForeignKey("flowguard_dealers.id"))
    fingerprint: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(200))
    severity: Mapped[str] = mapped_column(String(12))
    status: Mapped[str] = mapped_column(String(16))
    occurrences: Mapped[int]
    opened_at: Mapped[datetime] = mapped_column(At)
    last_seen_at: Mapped[datetime] = mapped_column(At)
    acknowledged_at: Mapped[datetime | None] = mapped_column(At)
    acknowledged_by: Mapped[str | None] = mapped_column(String(120))
    resolved_at: Mapped[datetime | None] = mapped_column(At)
    root_cause_code: Mapped[str | None] = mapped_column(String(40))
    root_cause: Mapped[str | None] = mapped_column(Text)
    prevention: Mapped[str | None] = mapped_column(Text)
    runbook: Mapped[str] = mapped_column(String(16))


class IncidentEvent(Base):
    __tablename__ = "flowguard_incident_events"

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    incident_id: Mapped[str] = mapped_column(ForeignKey("flowguard_incidents.id"), index=True)
    at: Mapped[datetime] = mapped_column(At)
    actor: Mapped[str] = mapped_column(String(120))
    event_type: Mapped[str] = mapped_column(String(40))
    notes: Mapped[str] = mapped_column(Text)


class Dataset(Base):
    """Carga sintética ativa. Ancora o relógio de negócio (ver ``dealerops.clock``)."""

    __tablename__ = "flowguard_datasets"

    id: Mapped[int] = mapped_column(primary_key=True)
    seed: Mapped[int]
    anchor_at: Mapped[datetime] = mapped_column(At)
    loaded_at: Mapped[datetime] = mapped_column(At)
    manifest: Mapped[dict[str, Any]] = mapped_column(JSON)
