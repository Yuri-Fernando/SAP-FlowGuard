"""API DealerOps. Toda rota resolve o escopo de concessionárias pelo usuário autenticado."""

from __future__ import annotations

import base64
import binascii
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Select, select, tuple_

from apps.api.http import CurrentUser, IdempotencyKey
from flowguard import sanitize
from flowguard.dealerops import assistant, incidents, metrics
from flowguard.dealerops.orders import OrderService, iso, order_view
from flowguard.dealerops.worker import Worker
from flowguard.domain.models import ApprovalState
from flowguard.errors import FlowGuardError, Invalid, NotFound, Unavailable
from flowguard.persistence import Replay
from flowguard.security import Principal
from flowguard.tables import (
    AuditRow,
    Customer,
    Dataset,
    Dealer,
    Delivery,
    ExceptionRow,
    Incident,
    IncidentEvent,
    IntegrationJob,
    Invoice,
    Order,
    OrderEvent,
    Product,
    Stock,
    User,
)

router = APIRouter(prefix="/api/v1")
Period = Literal["7d", "30d", "90d", "all"]
OrderStatus = Literal[
    "DRAFT", "VALIDATED", "CONFIRMED", "BACKORDER", "ALLOCATED", "SHIPPED", "DELIVERED", "CANCELLED"
]
Limit = Annotated[int, Query(ge=1, le=100)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OrderLine(Strict):
    sku: str = Field(min_length=1, max_length=32)
    qty: int = Field(gt=0, le=10_000)


class OrderCreate(Strict):
    dealer_id: UUID | None = None
    customer_id: UUID
    external_reference: str = Field(pattern=r"^[A-Za-z0-9][\w./-]{2,39}$")
    currency: str = Field(min_length=3, max_length=3)
    declared_total: Decimal = Field(ge=0, max_digits=14, decimal_places=2)
    items: list[OrderLine] = Field(min_length=1, max_length=50)


class Reason(Strict):
    reason: str = Field(min_length=3, max_length=300)


class Allocation(Strict):
    order_id: UUID


class Resolution(Strict):
    root_cause_code: str = Field(pattern=r"^[A-Z][A-Z0-9_]{2,39}$")
    root_cause: str = Field(min_length=10, max_length=2000)
    prevention: str = Field(min_length=10, max_length=2000)


class DemoLogin(Strict):
    subject: str = Field(max_length=120)


# --- apoio ----------------------------------------------------------------------------------


def _scoped(query: Select, column, scope: list[str] | None) -> Select:
    return query if scope is None else query.where(column.in_(scope))


def _dealer(value: UUID | None) -> str | None:
    return str(value) if value else None


def _page(session, query: Select, at, key, cursor: str | None, limit: int, view) -> dict:
    """Cursor por (data, id): estável mesmo com inserções entre uma página e outra."""
    if cursor:
        try:
            moment, last = base64.urlsafe_b64decode(cursor).decode().split("|")
            query = query.where(tuple_(at, key) < (datetime.fromisoformat(moment), str(UUID(last))))
        except (binascii.Error, ValueError) as error:
            raise Invalid("Invalid cursor") from error
    rows = session.execute(query.order_by(at.desc(), key.desc()).limit(limit + 1)).all()
    following = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1][0]
        raw = f"{getattr(last, at.key).isoformat()}|{getattr(last, key.key)}"
        following = base64.urlsafe_b64encode(raw.encode()).decode()
    return {"items": [view(row) for row in rows], "next_cursor": following}


def _reply(replay: Replay) -> JSONResponse:
    return JSONResponse(replay.body, replay.status)


def _orders(request: Request) -> OrderService:
    return OrderService(request.app.state.repository, request.app.state.settings)


# --- sessão, saúde --------------------------------------------------------------------------


@router.get("/health/live", tags=["health"])
def live():
    return {"status": "alive"}


@router.get("/health/ready", tags=["health"])
def ready(request: Request):
    """Só o banco decide a prontidão. SAP fora do ar é degradação: a fila absorve."""
    if not request.app.state.repository.ping():
        raise Unavailable("Database is not ready")
    return {"status": "ready"}


@router.get("/demo/personas", tags=["demo"])
def personas(request: Request):
    if not request.app.state.demo:
        raise NotFound("Demo login is disabled")
    with request.app.state.repository.session() as session:
        users = session.scalars(select(User).where(User.active.is_(True)).order_by(User.subject))
        return [{"subject": u.subject, "name": u.display_name} for u in users]


@router.post("/demo/token", tags=["demo"])
def demo_token(body: DemoLogin, request: Request):
    """Token local para personas sintéticas. Não existe fora de ENVIRONMENT=local/ci."""
    if not request.app.state.demo:
        raise NotFound("Demo login is disabled")
    if request.app.state.repository.principal(body.subject) is None:
        raise NotFound("Unknown persona")
    return {"access_token": request.app.state.demo.token(body.subject), "token_type": "bearer"}


@router.get("/me", tags=["session"])
def me(request: Request, user: CurrentUser):
    scope = user.scope()
    with request.app.state.repository.session() as session:
        dataset = session.execute(select(Dataset.seed, Dataset.anchor_at)).first()
        dealers = session.scalars(_scoped(select(Dealer).order_by(Dealer.code), Dealer.id, scope))
        permissions = sorted(
            {
                permission
                for permission in (
                    "order:write",
                    "approval:request",
                    "approval:decide",
                    "writeback",
                    "incident:write",
                    "audit:read",
                    "integration:manage",
                )
                if any(user.can(permission, dealer) for dealer in user.grants)
            }
        )
        return {
            "subject": user.subject, "all_dealers": scope is None, "permissions": permissions,
            "dealers": [
                {"id": d.id, "code": d.code, "name": d.name, "region": d.region} for d in dealers
            ],
            "sap_mode": request.app.state.settings.sap_mode,
            "dataset": {"seed": dataset.seed, "anchor": dataset.anchor_at} if dataset else None,
        }  # fmt: skip


# --- cadastros e pedidos --------------------------------------------------------------------


@router.get("/dealers", tags=["dealers"])
def dealers(request: Request, user: CurrentUser):
    with request.app.state.repository.session() as session:
        rows = session.scalars(
            _scoped(select(Dealer).order_by(Dealer.code), Dealer.id, user.scope())
        )
        return [
            {"id": d.id, "code": d.code, "name": d.name, "region": d.region, "active": d.active}
            for d in rows
        ]


@router.get("/customers", tags=["dealers"])
def customers(
    request: Request, user: CurrentUser, dealer_id: UUID | None = None, limit: Limit = 50
):
    scope = user.narrow("read", _dealer(dealer_id))
    with request.app.state.repository.session() as session:
        rows = session.scalars(
            _scoped(select(Customer), Customer.dealer_id, scope)
            .order_by(Customer.name)
            .limit(limit)
        )
        return [
            {"id": c.id, "dealer_id": c.dealer_id, "name": c.name, "city": c.city} for c in rows
        ]


def _order_query(
    user: Principal, dealer_id: UUID | None, status: str | None, start: datetime | None,
    end: datetime | None,
) -> Select:  # fmt: skip
    query = select(Order, Dealer.code).join(Dealer, Dealer.id == Order.dealer_id)
    query = _scoped(query, Order.dealer_id, user.narrow("read", _dealer(dealer_id)))
    if status:
        query = query.where(Order.status == status)
    if start:
        query = query.where(Order.requested_at >= start)
    if end:
        query = query.where(Order.requested_at < end)
    return query


def _order_row(row) -> dict:
    order, code = row
    return {
        "id": order.id, "dealer_id": order.dealer_id, "dealer_code": code,
        "external_reference": order.external_reference, "status": order.status,
        "currency": order.currency, "total": str(order.total), "origin": order.origin,
        "sap_document": order.sap_document, "requested_at": iso(order.requested_at),
        "updated_at": iso(order.updated_at),
    }  # fmt: skip


@router.get("/orders", tags=["orders"])
@router.get("/dealers/{dealer_id}/orders", tags=["orders"])
def list_orders(
    request: Request, user: CurrentUser, dealer_id: UUID | None = None,
    status: OrderStatus | None = None,
    start: Annotated[datetime | None, Query(alias="from")] = None,
    end: Annotated[datetime | None, Query(alias="to")] = None,
    cursor: Annotated[str | None, Query(max_length=200)] = None, limit: Limit = 25,
):  # fmt: skip
    query = _order_query(user, dealer_id, status, start, end)
    with request.app.state.repository.session() as session:
        return _page(session, query, Order.requested_at, Order.id, cursor, limit, _order_row)


@router.get("/orders/export.csv", tags=["orders"])
def export_orders(
    request: Request, user: CurrentUser, dealer_id: UUID | None = None,
    status: OrderStatus | None = None,
):  # fmt: skip
    """Sem dados de cliente e com teto de 5.000 linhas."""
    columns = ["external_reference", "dealer_code", "status", "currency", "total", "requested_at",
               "sap_document"]  # fmt: skip
    query = _order_query(user, dealer_id, status, None, None)
    with request.app.state.repository.session() as session:
        rows = session.execute(query.order_by(Order.requested_at.desc()).limit(5000)).all()
    return Response(
        sanitize.to_csv(columns, map(_order_row, rows)),
        media_type="text/csv; charset=utf-8",
        headers={"content-disposition": 'attachment; filename="orders.csv"'},
    )


@router.post("/orders", status_code=201, tags=["orders"])
def create_order(body: OrderCreate, key: IdempotencyKey, request: Request, user: CurrentUser):
    dealer_id = user.tenant(_dealer(body.dealer_id))
    data = body.model_dump(mode="python", exclude={"dealer_id"})
    data["customer_id"] = str(body.customer_id)
    return _reply(_orders(request).create(user, dealer_id, data, key, request.state.correlation_id))


def _visible_order(session, user: Principal, order_id: UUID) -> Order:
    order = session.get(Order, str(order_id))
    if order is None or not user.can("read", order.dealer_id):
        raise NotFound("Order not found")
    return order


@router.get("/orders/{order_id}", tags=["orders"])
def get_order(order_id: UUID, request: Request, user: CurrentUser):
    with request.app.state.repository.session() as session:
        order = _visible_order(session, user, order_id)
        body = order_view(session, order)
        body["exceptions"] = [
            _exception_row(row)
            for row in session.scalars(
                select(ExceptionRow).where(ExceptionRow.order_id == order.id)
            )
        ]
        body["jobs"] = [
            _job_row(job)
            for job in session.scalars(
                select(IntegrationJob)
                .where(IntegrationJob.order_id == order.id)
                .order_by(IntegrationJob.created_at)
            )
        ]
        return body


@router.get("/orders/{order_id}/timeline", tags=["orders"])
def order_timeline(order_id: UUID, request: Request, user: CurrentUser):
    with request.app.state.repository.session() as session:
        order = _visible_order(session, user, order_id)
        events = session.scalars(
            select(OrderEvent)
            .where(OrderEvent.order_id == order.id)
            .order_by(OrderEvent.at, OrderEvent.id)
        )
        return [
            {"at": iso(e.at), "event": e.event_type, "actor": e.actor, "detail": e.detail}
            for e in events
        ]


@router.post("/orders/{order_id}/confirm", tags=["orders"])
def confirm(order_id: UUID, key: IdempotencyKey, request: Request, user: CurrentUser):
    return _reply(_orders(request).confirm(user, str(order_id), key, request.state.correlation_id))


@router.post("/orders/{order_id}/cancel", tags=["orders"])
def cancel(order_id: UUID, body: Reason, key: IdempotencyKey, request: Request, user: CurrentUser):
    return _reply(
        _orders(request).cancel(user, str(order_id), body.reason, key, request.state.correlation_id)
    )


@router.post("/orders/{order_id}/ship", tags=["orders"])
def ship(order_id: UUID, key: IdempotencyKey, request: Request, user: CurrentUser):
    return _reply(_orders(request).ship(user, str(order_id), key, request.state.correlation_id))


@router.post("/orders/{order_id}/deliver", tags=["orders"])
def deliver(order_id: UUID, key: IdempotencyKey, request: Request, user: CurrentUser):
    return _reply(_orders(request).deliver(user, str(order_id), key, request.state.correlation_id))


@router.post("/allocations", tags=["orders"])
def allocate(body: Allocation, key: IdempotencyKey, request: Request, user: CurrentUser):
    """Reserva o pedido inteiro ou nada. Sem saldo, responde 200 com status BACKORDER."""
    return _reply(
        _orders(request).allocate(user, str(body.order_id), key, request.state.correlation_id)
    )


@router.get("/stock", tags=["fulfillment"])
def stock(
    request: Request, user: CurrentUser, dealer_id: UUID | None = None,
    sku: Annotated[str | None, Query(max_length=32)] = None, limit: Limit = 50,
):  # fmt: skip
    query = select(Stock, Product, Dealer.code).join(Product, Product.id == Stock.product_id)
    query = query.join(Dealer, Dealer.id == Stock.dealer_id)
    query = _scoped(query, Stock.dealer_id, user.narrow("read", _dealer(dealer_id)))
    if sku:
        query = query.where(Product.sku == sku)
    with request.app.state.repository.session() as session:
        return [
            {
                "dealer_id": s.dealer_id,
                "dealer_code": code,
                "sku": p.sku,
                "name": p.name,
                "price": str(p.price),
                "active": p.active,
                "on_hand": s.on_hand,
                "reserved": s.reserved,
                "available": s.on_hand - s.reserved,
            }
            for s, p, code in session.execute(query.order_by(Product.sku, Dealer.code).limit(limit))
        ]


@router.get("/deliveries", tags=["fulfillment"])
def deliveries(
    request: Request, user: CurrentUser, dealer_id: UUID | None = None,
    cursor: Annotated[str | None, Query(max_length=200)] = None, limit: Limit = 25,
):  # fmt: skip
    query = _scoped(select(Delivery), Delivery.dealer_id, user.narrow("read", _dealer(dealer_id)))

    def view(row) -> dict:
        d = row[0]
        return {"id": d.id, "order_id": d.order_id, "dealer_id": d.dealer_id, "status": d.status,
                "planned_at": iso(d.planned_at), "actual_at": iso(d.actual_at)}  # fmt: skip

    with request.app.state.repository.session() as session:
        return _page(session, query, Delivery.planned_at, Delivery.id, cursor, limit, view)


@router.get("/invoices", tags=["billing"])
def invoices(
    request: Request, user: CurrentUser, dealer_id: UUID | None = None,
    missing_fi: bool | None = None,
    cursor: Annotated[str | None, Query(max_length=200)] = None, limit: Limit = 25,
):  # fmt: skip
    query = _scoped(select(Invoice), Invoice.dealer_id, user.narrow("read", _dealer(dealer_id)))
    if missing_fi is not None:
        found = Invoice.fi_document.is_(None)
        query = query.where(found if missing_fi else ~found)

    def view(row) -> dict:
        i = row[0]
        return {"id": i.id, "order_id": i.order_id, "dealer_id": i.dealer_id,
                "document_ref": i.document_ref, "amount": str(i.amount), "currency": i.currency,
                "issued_at": iso(i.issued_at), "fi_document": i.fi_document}  # fmt: skip

    with request.app.state.repository.session() as session:
        return _page(session, query, Invoice.issued_at, Invoice.id, cursor, limit, view)


# --- integração -----------------------------------------------------------------------------


def _job_row(job: IntegrationJob) -> dict:
    return {
        "id": job.id, "order_id": job.order_id, "dealer_id": job.dealer_id,
        "operation": job.operation, "status": job.status, "attempts": job.attempts,
        "last_error_code": job.last_error_code, "last_error": job.last_error,
        "correlation_id": job.correlation_id, "created_at": iso(job.created_at),
        "finished_at": iso(job.finished_at), "synthetic": job.synthetic,
    }  # fmt: skip


@router.get("/integrations/health", tags=["integrations"])
async def integration_health(request: Request, user: CurrentUser):
    user.scope()
    provider, repository = request.app.state.provider, request.app.state.repository
    capabilities = await provider.discover_capabilities()
    with repository.session() as session:
        found = metrics.workers(session)
        return {
            "mode": request.app.state.settings.sap_mode,
            "write_target": {"mock": "mock", "hybrid": "mock"}.get(
                request.app.state.settings.sap_mode, "none"
            ),
            "circuit": found["circuit"],
            "workers": found,
            "capabilities": capabilities,
            "traffic": metrics.upstream(session),
            "queue": metrics.backlog(session, user.scope()),
        }


@router.get("/integrations/jobs", tags=["integrations"])
def jobs(
    request: Request,
    user: CurrentUser,
    dealer_id: UUID | None = None,
    status: Literal["PENDING", "IN_PROGRESS", "RETRY", "UNKNOWN", "SUCCEEDED", "DEAD"]
    | None = None,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
    limit: Limit = 25,
):
    scope = user.narrow("read", _dealer(dealer_id))
    query = _scoped(select(IntegrationJob), IntegrationJob.dealer_id, scope)
    if status:
        query = query.where(IntegrationJob.status == status)
    with request.app.state.repository.session() as session:
        return _page(
            session, query, IntegrationJob.created_at, IntegrationJob.id, cursor, limit,
            lambda row: _job_row(row[0]),
        )  # fmt: skip


def _worker(request: Request) -> Worker:
    state = request.app.state
    return Worker(state.repository, state.provider, state.settings)


@router.post("/integrations/sync-orders", status_code=202, tags=["integrations"])
def sync_orders(request: Request, user: CurrentUser):
    """Publica a outbox e roda a detecção. A chamada ao SAP continua sendo do worker."""
    user.require("integration:manage", None)
    published = _worker(request).publish(limit=500)
    found = incidents.detect(request.app.state.repository, UUID(request.state.correlation_id))
    return {"published_events": published, "open_exceptions": found}


@router.post("/integrations/jobs/{job_id}/redrive", status_code=202, tags=["integrations"])
def redrive(job_id: UUID, body: Reason, request: Request, user: CurrentUser):
    return _worker(request).redrive(user, str(job_id), body.reason, request.state.correlation_id)


# --- exceções, incidentes, auditoria --------------------------------------------------------


def _exception_row(row: ExceptionRow) -> dict:
    p = row.payload
    return {
        "exception_id": row.exception_id, "dealer_id": row.dealer_id, "order_id": row.order_id,
        "rule_id": row.rule_id, "status": row.status, "document": p["related_document_ids"][:1],
        **{k: p[k] for k in ("severity", "amount_at_risk", "currency", "evidence", "detected_at",
                             "recommended_action", "approval_required")},
    }  # fmt: skip


@router.get("/exceptions", tags=["exceptions"])
def exceptions(
    request: Request, user: CurrentUser, dealer_id: UUID | None = None,
    rule_id: Annotated[str | None, Query(pattern=r"^DO\d{3}$")] = None,
    status: Literal["OPEN", "RESOLVED"] = "OPEN", limit: Limit = 50,
):  # fmt: skip
    scope = user.narrow("read", _dealer(dealer_id))
    query = select(ExceptionRow).where(
        ExceptionRow.dealer_id.is_not(None), ExceptionRow.status == status
    )
    if rule_id:
        query = query.where(ExceptionRow.rule_id == rule_id)
    query = _scoped(query, ExceptionRow.dealer_id, scope).order_by(
        ExceptionRow.created_at.desc(), ExceptionRow.exception_id
    )
    with request.app.state.repository.session() as session:
        return [_exception_row(row) for row in session.scalars(query.limit(limit))]


def _incident_row(i: Incident) -> dict:
    return {
        "id": i.id, "dealer_id": i.dealer_id, "source": i.source, "title": i.title,
        "severity": i.severity, "status": i.status, "occurrences": i.occurrences,
        "opened_at": iso(i.opened_at), "last_seen_at": iso(i.last_seen_at),
        "acknowledged_at": iso(i.acknowledged_at), "acknowledged_by": i.acknowledged_by,
        "resolved_at": iso(i.resolved_at), "root_cause_code": i.root_cause_code,
        "root_cause": i.root_cause, "prevention": i.prevention, "runbook": i.runbook,
    }  # fmt: skip


@router.get("/incidents", tags=["incidents"])
def list_incidents(
    request: Request, user: CurrentUser, dealer_id: UUID | None = None,
    status: Literal["OPEN", "ACKNOWLEDGED", "RESOLVED"] | None = None,
    cursor: Annotated[str | None, Query(max_length=200)] = None, limit: Limit = 25,
):  # fmt: skip
    query = _scoped(select(Incident), Incident.dealer_id, user.narrow("read", _dealer(dealer_id)))
    if status:
        query = query.where(Incident.status == status)
    with request.app.state.repository.session() as session:
        return _page(
            session, query, Incident.opened_at, Incident.id, cursor, limit,
            lambda row: _incident_row(row[0]),
        )  # fmt: skip


def _visible_incident(session, user: Principal, incident_id: UUID) -> Incident:
    incident = session.get(Incident, str(incident_id))
    if incident is None or not user.can("read", incident.dealer_id):
        raise NotFound("Incident not found")
    return incident


@router.get("/incidents/{incident_id}", tags=["incidents"])
def get_incident(incident_id: UUID, request: Request, user: CurrentUser):
    with request.app.state.repository.session() as session:
        incident = _visible_incident(session, user, incident_id)
        events = session.scalars(
            select(IncidentEvent)
            .where(IncidentEvent.incident_id == incident.id)
            .order_by(IncidentEvent.at, IncidentEvent.id)
        )
        timeline = [
            {"at": iso(e.at), "actor": e.actor, "event": e.event_type, "notes": e.notes}
            for e in events
        ]
        return {**_incident_row(incident), "timeline": timeline}


@router.post("/incidents/{incident_id}/ack", tags=["incidents"])
def acknowledge(incident_id: UUID, request: Request, user: CurrentUser):
    return _incident_row(
        incidents.acknowledge(
            request.app.state.repository, user, str(incident_id), request.state.correlation_id
        )
    )


@router.post("/incidents/{incident_id}/resolve", tags=["incidents"])
def resolve(incident_id: UUID, body: Resolution, request: Request, user: CurrentUser):
    return _incident_row(
        incidents.resolve(
            request.app.state.repository,
            user,
            str(incident_id),
            **body.model_dump(),
            correlation=request.state.correlation_id,
        )  # fmt: skip
    )


@router.post("/assistant/incidents/{incident_id}/explain", tags=["assistant"])
def explain(incident_id: UUID, request: Request, user: CurrentUser):
    with request.app.state.repository.session() as session:
        _visible_incident(session, user, incident_id)
        return assistant.explain(assistant.ReadOnlyTools(session), str(incident_id))


@router.get("/approvals", tags=["writeback"])
def approvals(
    request: Request, user: CurrentUser, state: ApprovalState | None = None,
    dealer_id: UUID | None = None,
):  # fmt: skip
    scope = user.narrow("read", _dealer(dealer_id))
    return request.app.state.repository.list_approvals(state, scope, include_dealers=True)


@router.get("/audit", tags=["audit"])
def audit(
    request: Request, user: CurrentUser,
    resource_id: Annotated[str | None, Query(max_length=80)] = None,
    dealer_id: UUID | None = None, limit: Limit = 50,
):  # fmt: skip
    scope = user.narrow("audit:read", _dealer(dealer_id))
    query = _scoped(select(AuditRow), AuditRow.dealer_id, scope)
    if resource_id:
        query = query.where(AuditRow.resource_id == resource_id)
    with request.app.state.repository.session() as session:
        rows = session.scalars(query.order_by(AuditRow.event_id.desc()).limit(limit))
        return [
            {
                "event_id": a.event_id,
                "at": iso(a.occurred_at),
                "type": a.event_type,
                "actor": a.actor,
                "dealer_id": a.dealer_id,
                "resource_id": a.resource_id,
                "payload": a.payload,
                "correlation_id": a.correlation_id,
                "event_hash": a.event_hash,
            }
            for a in rows
        ]


@router.get("/audit/verify", tags=["audit"])
def verify_audit(request: Request, user: CurrentUser, dealer_id: UUID | None = None):
    user.require("audit:read", _dealer(dealer_id))
    return request.app.state.repository.verify_audit(_dealer(dealer_id))


# --- painel ---------------------------------------------------------------------------------


def _dashboard(request: Request, user: Principal, dealer_id: UUID | None, compute):
    scope = user.narrow("read", _dealer(dealer_id))
    with request.app.state.repository.session() as session:
        return {"data": compute(session, scope), "as_of": metrics.business_now(session)}


@router.get("/dashboard/overview", tags=["dashboard"])
def overview(
    request: Request, user: CurrentUser, period: Period = "30d", dealer_id: UUID | None = None
):
    return _dashboard(request, user, dealer_id, lambda s, d: metrics.overview(s, d, period))


@router.get("/dashboard/timeseries", tags=["dashboard"])
def timeseries(
    request: Request, user: CurrentUser, period: Period = "30d",
    group_by: Literal["day", "week", "month"] = "day", dealer_id: UUID | None = None,
):  # fmt: skip
    return _dashboard(
        request, user, dealer_id, lambda s, d: metrics.timeseries(s, d, period, group_by)
    )


@router.get("/dashboard/funnel", tags=["dashboard"])
def funnel(
    request: Request, user: CurrentUser, period: Period = "30d", dealer_id: UUID | None = None
):
    return _dashboard(request, user, dealer_id, lambda s, d: metrics.funnel(s, d, period))


@router.get("/dashboard/dealers", tags=["dashboard"])
def dealer_performance(
    request: Request, user: CurrentUser, period: Period = "30d", dealer_id: UUID | None = None
):
    return _dashboard(request, user, dealer_id, lambda s, d: metrics.dealers(s, d, period))


@router.get("/dashboard/errors", tags=["dashboard"])
def errors(
    request: Request, user: CurrentUser, period: Period = "30d", dealer_id: UUID | None = None
):
    return _dashboard(request, user, dealer_id, lambda s, d: metrics.errors(s, d, period))


@router.get("/dashboard/quality", tags=["dashboard"])
def quality(request: Request, user: CurrentUser):
    """Relatório gravado por ``scripts/quality_report.py``. Sem arquivo, responde NOT_RUN."""
    user.scope()
    path = Path(request.app.state.settings.quality_report_path)
    if not path.is_file():
        return {"status": "NOT_RUN", "suites": []}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise FlowGuardError("Quality report is not readable") from error
