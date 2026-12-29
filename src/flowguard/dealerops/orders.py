"""Casos de uso do pedido. Cada comando é uma única transação SQL.

Dentro dela ficam: reserva da chave de idempotência, mudança de estado, estoque, linha do tempo,
evento na outbox e auditoria. Se algo falha, nada disso existe.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from flowguard import sanitize, telemetry
from flowguard.config import Settings
from flowguard.dealerops.clock import business_now
from flowguard.errors import Conflict, Invalid, InvalidTransition, NotFound
from flowguard.persistence import Replay, Repository, affected
from flowguard.security import Principal
from flowguard.tables import (
    Customer,
    Dealer,
    Delivery,
    DeliveryItem,
    Order,
    OrderEvent,
    OrderItem,
    OutboxEvent,
    Product,
    Stock,
)

CURRENCY = "BRL"
TRANSITIONS: dict[str, frozenset[str]] = {
    "DRAFT": frozenset({"VALIDATED", "CANCELLED"}),
    "VALIDATED": frozenset({"CONFIRMED", "CANCELLED"}),
    "CONFIRMED": frozenset({"ALLOCATED", "BACKORDER", "CANCELLED"}),
    "BACKORDER": frozenset({"ALLOCATED", "BACKORDER", "CANCELLED"}),
    "ALLOCATED": frozenset({"SHIPPED", "CANCELLED"}),
    "SHIPPED": frozenset({"DELIVERED"}),
    "DELIVERED": frozenset(),
    "CANCELLED": frozenset(),
}
DELIVERY_LEAD = timedelta(days=5)


def check_transition(current: str, target: str) -> None:
    if target not in TRANSITIONS[current]:
        raise InvalidTransition(f"Order cannot go from {current} to {target}")


class OrderService:
    def __init__(self, repository: Repository, settings: Settings) -> None:
        self.repository = repository
        self.settings = settings

    # --- comandos ---------------------------------------------------------------------------

    def create(
        self, principal: Principal, dealer_id: str, body: dict[str, Any], key: str, correlation: str
    ) -> Replay:
        principal.require("order:write", dealer_id)

        def work(session: Session) -> tuple[int, dict]:
            dealer = session.get(Dealer, dealer_id)
            if dealer is None or not dealer.active:
                raise NotFound("Dealer not found")
            customer = session.get(Customer, body["customer_id"])
            if customer is None or customer.dealer_id != dealer_id:
                raise NotFound("Customer not found")
            if body["currency"] != CURRENCY:
                raise Invalid(f"Currency must be {CURRENCY}")
            lines, total = self._price(session, body["items"])
            if body["declared_total"] != total:
                raise Invalid(
                    "declared_total does not match the current price list", total=str(total)
                )
            taken = select(Order.id).where(
                Order.dealer_id == dealer_id,
                Order.external_reference == body["external_reference"],
            )
            if session.scalar(taken):
                raise Conflict("external_reference already exists for this dealer")
            now = business_now(session)
            order = Order(
                id=str(uuid4()), dealer_id=dealer_id, customer_id=customer.id,
                external_reference=body["external_reference"], status="DRAFT", currency=CURRENCY,
                total=total, revision=1, origin="api", requested_at=now, updated_at=now,
            )  # fmt: skip
            session.add(order)
            session.flush()
            session.add_all(
                OrderItem(
                    id=str(uuid4()), order_id=order.id, dealer_id=dealer_id, qty_reserved=0, **line
                )
                for line in lines
            )
            self._event(session, order, principal.subject, "ORDER_CREATED", {"total": str(total)})
            self._move(session, order, "VALIDATED", principal.subject)
            order.validated_at = now
            return 201, order_view(session, order)

        return self._command(principal, dealer_id, "order.create", body, key, correlation, work)

    def confirm(self, principal: Principal, order_id: str, key: str, correlation: str) -> Replay:
        def work(session: Session, order: Order) -> None:
            self._move(session, order, "CONFIRMED", principal.subject)
            self._emit(session, order, "order.confirmed.v1", correlation)

        return self._on_order(principal, order_id, "order.confirm", {}, key, correlation, work)

    def allocate(self, principal: Principal, order_id: str, key: str, correlation: str) -> Replay:
        def work(session: Session, order: Order) -> None:
            missing = self._reserve(session, order)
            self._move(
                session, order, "BACKORDER" if missing else "ALLOCATED", principal.subject,
                {"backorder": missing} if missing else {},
            )  # fmt: skip

        return self._on_order(principal, order_id, "order.allocate", {}, key, correlation, work)

    def cancel(
        self, principal: Principal, order_id: str, reason: str, key: str, correlation: str
    ) -> Replay:
        def work(session: Session, order: Order) -> None:
            known_by_sap = order.status in ("CONFIRMED", "BACKORDER", "ALLOCATED")
            self._move(
                session, order, "CANCELLED", principal.subject, {"reason": sanitize.text(reason)}
            )
            self._release(session, order)
            if known_by_sap:
                self._emit(session, order, "order.cancelled.v1", correlation)

        body = {"reason": reason}
        return self._on_order(principal, order_id, "order.cancel", body, key, correlation, work)

    def ship(self, principal: Principal, order_id: str, key: str, correlation: str) -> Replay:
        def work(session: Session, order: Order) -> None:
            self._move(session, order, "SHIPPED", principal.subject)
            now = business_now(session)
            delivery = Delivery(
                id=str(uuid4()), order_id=order.id, dealer_id=order.dealer_id,
                planned_at=now + DELIVERY_LEAD, status="SHIPPED",
            )  # fmt: skip
            session.add(delivery)
            session.flush()
            for item in self._items(session, order):
                session.add(
                    DeliveryItem(
                        id=str(uuid4()),
                        delivery_id=delivery.id,
                        order_item_id=item.id,
                        dealer_id=order.dealer_id,
                        qty=item.qty,
                    )  # fmt: skip
                )
                # Sai do estoque físico e da reserva ao mesmo tempo.
                self._stock(session, order, item, on_hand=-item.qty, reserved=-item.qty)
                item.qty_reserved = 0

        return self._on_order(principal, order_id, "order.ship", {}, key, correlation, work)

    def deliver(self, principal: Principal, order_id: str, key: str, correlation: str) -> Replay:
        def work(session: Session, order: Order) -> None:
            self._move(session, order, "DELIVERED", principal.subject)
            session.execute(
                update(Delivery)
                .where(Delivery.order_id == order.id, Delivery.status == "SHIPPED")
                .values(status="DELIVERED", actual_at=business_now(session))
            )
            self._emit(session, order, "order.delivered.v1", correlation)

        return self._on_order(principal, order_id, "order.deliver", {}, key, correlation, work)

    # --- infraestrutura dos comandos --------------------------------------------------------

    def _on_order(
        self, principal: Principal, order_id: str, action: str, body: dict, key: str,
        correlation: str, change: Callable[[Session, Order], None],
    ) -> Replay:  # fmt: skip
        with self.repository.session() as session:
            dealer_id = session.scalar(select(Order.dealer_id).where(Order.id == order_id))
        if dealer_id is None:
            raise NotFound("Order not found")
        principal.require("order:write", dealer_id)

        def work(session: Session) -> tuple[int, dict]:
            order = session.scalars(
                select(Order).where(Order.id == order_id).with_for_update()
            ).one()
            change(session, order)
            session.flush()
            return 200, order_view(session, order)

        try:
            return self._command(
                principal,
                dealer_id,
                action,
                {"order_id": order_id, **body},
                key,
                correlation,
                work,
                resource_id=order_id,
            )
        except InvalidTransition as error:
            self.repository.audit(
                correlation, "TRANSITION_REFUSED", principal.subject,
                {"action": action, "reason": error.message},
                dealer_id=dealer_id, resource_id=order_id,
            )  # fmt: skip
            raise

    def _command(
        self,
        principal: Principal,
        dealer_id: str,
        action: str,
        body: dict,
        key: str,
        correlation: str,
        work: Callable[[Session], tuple[int, dict]],
        resource_id: str | None = None,
    ) -> Replay:
        with self.repository.session() as session, session.begin():
            replay = self.repository.claim(
                session, dealer_id=dealer_id, key=key, actor=principal.subject, action=action,
                command_hash=sanitize.digest([dealer_id, action, body]),
                ttl=timedelta(hours=self.settings.idempotency_ttl_hours), lease=timedelta(0),
            )  # fmt: skip
            if replay:
                return replay
            status, result = work(session)
            self.repository.finish(session, dealer_id, key, "COMPLETED", status, result)
            self.repository.audit(
                correlation,
                action.upper().replace(".", "_"),
                principal.subject,
                {
                    "order_id": result["id"],
                    "status": result["status"],
                    "revision": result["revision"],
                },
                dealer_id=dealer_id,
                resource_id=resource_id or result["id"],
                session=session,
            )
            return Replay(status, result)

    def _move(
        self, session: Session, order: Order, target: str, actor: str, detail: dict | None = None
    ) -> None:
        check_transition(order.status, target)
        self._event(
            session,
            order,
            actor,
            f"ORDER_{target}",
            {"from": order.status, "to": target, **(detail or {})},
        )
        order.status, order.updated_at = target, business_now(session)
        order.revision += 1
        session.flush()

    @staticmethod
    def _event(session: Session, order: Order, actor: str, kind: str, detail: dict) -> None:
        session.add(
            OrderEvent(
                order_id=order.id,
                dealer_id=order.dealer_id,
                at=business_now(session),
                actor=actor,
                event_type=kind,
                detail=detail,
            )  # fmt: skip
        )

    def _emit(self, session: Session, order: Order, event_type: str, correlation: str) -> None:
        """Evento compacto, sem dado de cliente. Commit do pedido e do evento são o mesmo commit."""
        session.add(
            OutboxEvent(
                id=str(uuid4()),
                dealer_id=order.dealer_id,
                aggregate_id=order.id,
                event_type=event_type,
                correlation_id=correlation,
                created_at=business_now(session),
                payload=event_payload(session, order),
                traceparent=telemetry.current(),
            )  # fmt: skip
        )

    @staticmethod
    def _price(session: Session, items: list[dict]) -> tuple[list[dict], Decimal]:
        skus = [item["sku"] for item in items]
        if len(set(skus)) != len(skus):
            raise Invalid("Each SKU can appear only once")
        products = {p.sku: p for p in session.scalars(select(Product).where(Product.sku.in_(skus)))}
        lines, total = [], Decimal("0.00")
        for item in items:
            product = products.get(item["sku"])
            if product is None or not product.active:
                raise Invalid(f"Product {item['sku']} is unknown or inactive")
            line_total = product.price * item["qty"]
            total += line_total
            lines.append(
                {"product_id": product.id, "qty": item["qty"], "unit_price": product.price,
                 "line_total": line_total}
            )  # fmt: skip
        return lines, total

    @staticmethod
    def _items(session: Session, order: Order) -> list[OrderItem]:
        # Ordem fixa de produto: dois pedidos concorrentes travam as linhas de estoque na mesma
        # sequência e não entram em deadlock.
        query = select(OrderItem).where(OrderItem.order_id == order.id)
        return list(session.scalars(query.order_by(OrderItem.product_id)))

    @staticmethod
    def _stock(
        session: Session, order: Order, item: OrderItem, *, on_hand: int, reserved: int
    ) -> bool:
        """Update condicional: a linha só muda se o saldo livre continuar suficiente."""
        available = Stock.on_hand - Stock.reserved
        statement = (
            update(Stock)
            .where(Stock.dealer_id == order.dealer_id, Stock.product_id == item.product_id)
            .where(available >= reserved - on_hand)
            .values(
                on_hand=Stock.on_hand + on_hand,
                reserved=Stock.reserved + reserved,
                version=Stock.version + 1,
                updated_at=business_now(session),
            )  # fmt: skip
            .execution_options(synchronize_session=False)
        )
        return affected(session.execute(statement)) == 1

    def _reserve(self, session: Session, order: Order) -> int:
        """Reserva tudo ou nada. Devolve quantos itens faltaram."""
        check_transition(order.status, "ALLOCATED")
        items = self._items(session, order)
        attempt = session.begin_nested()
        missing = sum(not self._stock(session, order, i, on_hand=0, reserved=i.qty) for i in items)
        if missing:
            attempt.rollback()
            return missing
        for item in items:
            item.qty_reserved = item.qty
        attempt.commit()
        return 0

    def _release(self, session: Session, order: Order) -> None:
        for item in self._items(session, order):
            if item.qty_reserved:
                self._stock(session, order, item, on_hand=0, reserved=-item.qty_reserved)
                item.qty_reserved = 0


def event_payload(session: Session, order: Order) -> dict:
    items = session.execute(
        select(Product.sku, OrderItem.qty)
        .join(Product, Product.id == OrderItem.product_id)
        .where(OrderItem.order_id == order.id)
        .order_by(Product.sku)
    ).all()
    return {
        "schema": 1,
        "external_reference": order.external_reference,
        "revision": order.revision,
        "currency": order.currency,
        "amount": str(order.total),
        "items": [{"sku": sku, "qty": qty} for sku, qty in items],
    }


def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def order_view(session: Session, order: Order) -> dict:
    items = session.execute(
        select(OrderItem, Product.sku, Product.name)
        .join(Product, Product.id == OrderItem.product_id)
        .where(OrderItem.order_id == order.id)
        .order_by(Product.sku)
    ).all()
    return {
        "id": order.id,
        "dealer_id": order.dealer_id,
        "customer_id": order.customer_id,
        "external_reference": order.external_reference,
        "status": order.status,
        "currency": order.currency,
        "total": str(order.total),
        "revision": order.revision,
        "origin": order.origin,
        "sap_document": order.sap_document,
        "requested_at": iso(order.requested_at),
        "updated_at": iso(order.updated_at),
        "items": [
            {"sku": sku, "name": name, "qty": item.qty, "qty_reserved": item.qty_reserved,
             "unit_price": str(item.unit_price), "line_total": str(item.line_total)}
            for item, sku, name in items
        ],
    }  # fmt: skip
