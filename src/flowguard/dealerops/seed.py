"""Carga sintética determinística: mesma seed, mesmos dados, mesmos hashes.

    python -m flowguard.dealerops.seed --reset [--export demo/]

Pessoas, concessionárias e máquinas são inventadas. O gabarito dos cenários (C01..C06) é anotado
no momento em que o gerador estraga cada pedido; ele não usa as regras de ``incidents.py``, e por
isso serve para avaliá-las.
"""

from __future__ import annotations

import argparse
import json
import math
import random
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid5

from sqlalchemy import delete, func, insert, select, text
from sqlalchemy.orm import Session

from flowguard import sanitize
from flowguard import tables as t
from flowguard.config import get_settings
from flowguard.dealerops import incidents
from flowguard.persistence import Repository

UTC = timezone.utc
SEED = 20261210
ANCHOR = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)
NAMESPACE = UUID("6d1f0a52-0d6b-4f0e-9d53-0f1a5e6c7b88")
DAYS, OBSERVED_MINUTES = 120, 720
DEALERS, CUSTOMERS, MACHINES, PARTS, ORDERS = 18, 450, 24, 140, 1600

REGIONS = ["Norte Fictício", "Vale Azul", "Serra Clara", "Planalto Leste", "Costa Sul"]
SECTORS = ["Grãos", "Cana", "Pecuária", "Florestal", "Construção"]
CITIES = ["Vila Aurora", "Porto Lúmen", "Campo Sereno", "Rio Manso", "Pedra Alta", "Nova Trilha"]
FAMILIES = ["Trator", "Colheitadeira", "Pulverizador", "Plantadeira", "Carregadeira", "Escavadeira"]
PART_KINDS = ["Filtro", "Correia", "Rolamento", "Sensor", "Bomba", "Vedação", "Lâmina", "Válvula"]

# Personas da demo: (subject, nome, [(código da concessionária ou None = todas, papel)])
PERSONAS: list[tuple[str, str, list[tuple[str | None, str]]]] = [
    ("operador.d001", "Operação D001", [("D001", "OPERATOR")]),
    ("gerencia.d001", "Gerência D001", [("D001", "REVIEWER")]),
    ("operador.d002", "Operação D002", [("D002", "OPERATOR")]),
    ("consulta.d002", "Consulta D002", [("D002", "VIEWER")]),
    ("auditoria", "Auditoria", [(None, "AUDITOR")]),
    ("admin", "Administração", [(None, "ADMIN")]),
]

# (código, causa raiz, prevenção, fonte, título, severidade, runbook) dos incidentes históricos.
PAST_CAUSES = [
    ("SAP_THROTTLING", "Rajada de sincronização estourou a cota do SAP simulado.",
     "Respeitar Retry-After e espaçar o lote.", "integration", "SAP 429 em rajada", "HIGH", "RB-001"),
    ("SAP_OUTAGE", "Janela de indisponibilidade do SAP simulado.",
     "Circuit breaker e fila absorvem a janela.", "integration", "SAP 503 prolongado", "CRITICAL", "RB-001"),
    ("MASTER_DATA", "Produto sem conta contábil no cadastro sintético.",
     "Validar o cadastro antes de liberar o SKU.", "rules", "Fatura sem documento FI", "HIGH", "RB-003"),
    ("CARRIER_DELAY", "Transportadora fictícia perdeu a janela de coleta.",
     "Alerta 24 h antes do prazo.", "rules", "Entrega atrasada", "MEDIUM", "RB-003"),
    ("POISON_MESSAGE", "Mensagem com referência inválida foi para a DLQ.",
     "Validar o contrato do evento na publicação.", "integration", "Mensagem na DLQ", "HIGH", "RB-002"),
]  # fmt: skip


def uid(*parts: object) -> str:
    return str(uuid5(NAMESPACE, "|".join(map(str, parts))))


class Generator:
    def __init__(self, seed: int = SEED, orders: int = ORDERS) -> None:
        self.seed, self.order_count = seed, orders
        self.rng = random.Random(seed)
        self.rows: dict[type[t.Base], list[dict[str, Any]]] = defaultdict(list)
        self.truth: dict[str, dict] = {}

    def build(self) -> Generator:
        self._catalog()
        self._orders()
        self._inject()
        self._documents()
        self._stock()
        self._integration()
        self._past_incidents()
        return self

    # --- cadastros --------------------------------------------------------------------------

    def _catalog(self) -> None:
        r = self.rng
        created = ANCHOR - timedelta(days=400)
        for n in range(1, DEALERS + 1):
            code = f"D{n:03d}"
            self.rows[t.Dealer].append(
                {"id": uid("dealer", code), "code": code, "name": f"Concessionária Fictícia {n:02d}",
                 "region": REGIONS[(n - 1) % len(REGIONS)], "active": True, "created_at": created}
            )  # fmt: skip
        for subject, name, roles in PERSONAS:
            user = uid("user", subject)
            self.rows[t.User].append(
                {"id": user, "subject": subject, "display_name": name, "active": True}
            )
            for scope, role in roles:
                self.rows[t.UserRole].append(
                    {"id": uid("role", subject, scope, role), "user_id": user, "role": role,
                     "dealer_id": uid("dealer", scope) if scope else None}
                )  # fmt: skip
        for n in range(CUSTOMERS):
            dealer = self.rows[t.Dealer][n % DEALERS]["id"]
            self.rows[t.Customer].append(
                {"id": uid("customer", n), "dealer_id": dealer, "name": f"Cliente Sintético {n:03d}",
                 "sector": r.choice(SECTORS), "city": r.choice(CITIES)}
            )  # fmt: skip
        for n in range(MACHINES):
            family = FAMILIES[n % len(FAMILIES)]
            price = Decimal(r.randrange(180, 1900)) * 1000
            self._product(f"MAQ-{n:03d}", "MACHINE", f"{family} FG-{100 + n}", price, True)
        for n in range(PARTS):
            price = Decimal(r.randrange(2500, 480000)) / 100
            name = f"{PART_KINDS[n % len(PART_KINDS)]} P{n:03d}"
            self._product(f"PEC-{n:03d}", "PART", name, price, n % 35 != 34)

    def _product(self, sku: str, category: str, name: str, price: Decimal, active: bool) -> None:
        self.rows[t.Product].append(
            {"id": uid("product", sku), "sku": sku, "category": category, "name": name,
             "unit": "UN", "price": price.quantize(Decimal("0.01")), "active": active}
        )  # fmt: skip

    # --- pedidos ----------------------------------------------------------------------------

    def _orders(self) -> None:
        r = self.rng
        products = [p for p in self.rows[t.Product] if p["active"]]
        machines = [p for p in products if p["category"] == "MACHINE"]
        parts = [p for p in products if p["category"] == "PART"]
        customers = defaultdict(list)
        for customer in self.rows[t.Customer]:
            customers[customer["dealer_id"]].append(customer["id"])
        weights = [1 / (n + 3) for n in range(DEALERS)]  # concessionárias de tamanhos diferentes
        self.orders: list[dict] = []
        for n in range(self.order_count):
            dealer = r.choices(self.rows[t.Dealer], weights)[0]
            # sqrt: volume cresce até a âncora.
            age = DAYS * (1 - math.sqrt(r.random()))
            requested = ANCHOR - timedelta(days=age, minutes=r.randrange(60))
            lines = r.sample(machines, 1) if r.random() < 0.3 else []
            lines += r.sample(parts, r.choice([1, 1, 2, 2, 3]) if lines or r.random() < 0.9 else 4)
            items = [
                {"product": p, "qty": 1 if p["category"] == "MACHINE" else r.randrange(1, 13)}
                for p in lines
            ]
            confirmed = requested + timedelta(hours=r.uniform(1, 20))
            allocated = confirmed + timedelta(hours=r.uniform(2, 30))
            shipped = allocated + timedelta(days=r.uniform(1, 3))
            planned = shipped + timedelta(days=r.uniform(3, 6))
            late = r.random() < 0.11
            shift = r.uniform(0.3, 4) if late else -r.uniform(0, 1.5)
            actual = planned + timedelta(days=shift)
            if planned <= ANCHOR < actual:
                actual = planned  # atraso em aberto só existe quando injetado (C03)
            issued = actual + timedelta(hours=r.uniform(2, 30))
            posted = issued + timedelta(hours=r.uniform(1, 12))
            self.orders.append(
                {
                    "ref": f"PV-{n:05d}",
                    "dealer": dealer["id"],
                    "items": items,
                    "customer": r.choice(customers[dealer["id"]]),
                    "requested": requested,
                    "confirmed": confirmed,
                    "allocated": allocated,
                    "shipped": shipped,
                    "planned": planned,
                    "actual": actual,
                    "issued": issued,
                    "posted": posted,
                    "cancelled": r.random() < 0.04,
                    "backorder": False,
                    "short": 0,
                    "document": None,
                    "status": "",
                }  # fmt: skip
            )
        for order in self.orders:
            order["status"] = self._status(order)

    @staticmethod
    def _status(order: dict) -> str:
        if order["cancelled"]:
            return "CANCELLED"
        steps = [("actual", "DELIVERED"), ("shipped", "SHIPPED"), ("allocated", "ALLOCATED"),
                 ("confirmed", "CONFIRMED")]  # fmt: skip
        return next((s for key, s in steps if order[key] <= ANCHOR), "VALIDATED")

    def _inject(self) -> None:
        """Estraga pedidos escolhidos e anota o gabarito. Cada pedido entra em um cenário só."""
        r = self.rng
        pool = self.orders[:]
        r.shuffle(pool)
        used: set[str] = set()

        def take(count: int, fits) -> list[dict]:
            chosen = [o for o in pool if o["ref"] not in used and fits(o)][:count]
            used.update(o["ref"] for o in chosen)
            return chosen

        def note(code: str, rule: str, title: str, orders: list[dict]) -> None:
            self.truth[code] = {
                "rule": rule, "title": title, "orders": sorted(o["ref"] for o in orders),
            }  # fmt: skip

        def delivered(o: dict, days: int) -> bool:
            return o["status"] == "DELIVERED" and o["actual"] < ANCHOR - timedelta(days=days)

        unbilled = take(24, lambda o: delivered(o, 10))
        for o in unbilled:
            o["issued"] = None
        note("C01", "DO001", "Entrega concluída sem cobrança no prazo", unbilled)

        no_fi = take(30, lambda o: delivered(o, 6))
        for o in no_fi:
            o["posted"] = None
        note("C02", "DO002", "Fatura sem documento contábil", no_fi)

        overdue = take(18, lambda o: delivered(o, 1) and o["actual"] > ANCHOR - timedelta(days=25))
        for o in overdue:
            o["status"], o["actual"], o["issued"] = "SHIPPED", None, None
            o["planned"] = min(o["planned"], ANCHOR - timedelta(hours=r.uniform(6, 60)))
        note("C03", "DO003", "Entrega em aberto e atrasada", overdue)

        waiting = take(20, lambda o: o["status"] in ("CONFIRMED", "ALLOCATED"))
        for o in waiting:
            o["status"], o["backorder"] = "BACKORDER", True
        note("C04", "DO004", "Estoque insuficiente", waiting)

        short = take(16, lambda o: delivered(o, 3) and any(i["qty"] > 1 for i in o["items"]))
        for o in short:
            o["short"] = 1
        note("C05", "DO005", "Quantidade entregue diferente da pedida", short)

        pairs: list[dict] = []
        by_dealer = defaultdict(list)
        for o in pool:
            if o["ref"] not in used and delivered(o, 6):
                by_dealer[o["dealer"]].append(o)
        for candidates in list(by_dealer.values())[:10]:
            if len(candidates) >= 2:
                first, second = candidates[:2]
                first["document"] = second["document"] = f"NF-DUP-{first['ref'][3:]}"
                pairs += [first, second]
                used.update((first["ref"], second["ref"]))
        note("C06", "DO006", "Referência de fatura repetida", pairs)

    def _documents(self) -> None:
        for o in self.orders:
            order_id, dealer = uid("order", o["ref"]), o["dealer"]
            o["id"] = order_id
            total = sum((i["product"]["price"] * i["qty"] for i in o["items"]), Decimal("0"))
            reached = o["status"]
            shipped = reached in ("SHIPPED", "DELIVERED")
            known = shipped or reached in ("CONFIRMED", "ALLOCATED", "BACKORDER")
            trail = [("ORDER_CREATED", o["requested"]), ("ORDER_VALIDATED", o["requested"])]
            if reached == "CANCELLED":
                trail.append(("ORDER_CANCELLED", min(o["confirmed"], ANCHOR)))
            if known:
                trail.append(("ORDER_CONFIRMED", o["confirmed"]))
            if reached == "BACKORDER":
                trail.append(("ORDER_BACKORDER", min(o["allocated"], ANCHOR)))
            if reached == "ALLOCATED" or shipped:
                trail.append(("ORDER_ALLOCATED", o["allocated"]))
            if shipped:
                trail.append(("ORDER_SHIPPED", o["shipped"]))
            if reached == "DELIVERED":
                trail.append(("ORDER_DELIVERED", o["actual"]))
            self.rows[t.Order].append(
                {"id": order_id, "dealer_id": dealer, "customer_id": o["customer"],
                 "external_reference": o["ref"], "status": reached, "currency": "BRL", "total": total,
                 "revision": len(trail) - 1, "origin": "seed",
                 "sap_document": f"70{o['ref'][3:]}" if known else None,
                 "requested_at": o["requested"], "validated_at": o["requested"],
                 "updated_at": trail[-1][1]}
            )  # fmt: skip
            for kind, at in trail:
                self.rows[t.OrderEvent].append(
                    {"order_id": order_id, "dealer_id": dealer, "at": at, "actor": "seed",
                     "event_type": kind, "detail": {}}
                )  # fmt: skip
            delivery = uid("delivery", o["ref"])
            if shipped:
                self.rows[t.Delivery].append(
                    {"id": delivery, "order_id": order_id, "dealer_id": dealer,
                     "planned_at": o["planned"], "status": reached,
                     "actual_at": o["actual"] if reached == "DELIVERED" else None}
                )  # fmt: skip
            short = o["short"]
            for n, item in enumerate(o["items"]):
                product, qty = item["product"], item["qty"]
                item_id = uid("item", o["ref"], n)
                self.rows[t.OrderItem].append(
                    {"id": item_id, "order_id": order_id, "dealer_id": dealer,
                     "product_id": product["id"], "qty": qty,
                     "qty_reserved": qty if reached == "ALLOCATED" else 0,
                     "unit_price": product["price"], "line_total": product["price"] * qty}
                )  # fmt: skip
                if shipped:
                    missing = short if qty > 1 else 0
                    short -= missing
                    self.rows[t.DeliveryItem].append(
                        {"id": uid("delivery-item", o["ref"], n), "delivery_id": delivery,
                         "order_item_id": item_id, "dealer_id": dealer, "qty": qty - missing}
                    )  # fmt: skip
            if reached == "DELIVERED" and o["issued"] and o["issued"] <= ANCHOR:
                posted = o["posted"] if o["posted"] and o["posted"] <= ANCHOR else None
                self.rows[t.Invoice].append(
                    {"id": uid("invoice", o["ref"]), "order_id": order_id, "dealer_id": dealer,
                     "document_ref": o["document"] or f"NF-{o['ref'][3:]}", "amount": total,
                     "currency": "BRL", "issued_at": o["issued"], "fi_posted_at": posted,
                     "fi_document": f"19{o['ref'][3:]}" if posted else None}
                )  # fmt: skip

    def _stock(self) -> None:
        reserved: Counter = Counter()
        blocked: dict[tuple[str, str], int] = {}
        for o in self.orders:
            for item in o["items"]:
                key = (o["dealer"], item["product"]["id"])
                if o["status"] == "ALLOCATED":
                    reserved[key] += item["qty"]
            if o["status"] == "BACKORDER":
                first = o["items"][0]
                key = (o["dealer"], first["product"]["id"])
                blocked[key] = min(blocked.get(key, first["qty"] - 1), first["qty"] - 1)
        for dealer in self.rows[t.Dealer]:
            for product in self.rows[t.Product]:
                key = (dealer["id"], product["id"])
                free = self.rng.randrange(0, 6 if product["category"] == "MACHINE" else 80)
                free = min(free, blocked.get(key, free))
                self.rows[t.Stock].append(
                    {"dealer_id": key[0], "product_id": key[1], "on_hand": reserved[key] + free,
                     "reserved": reserved[key], "version": 1, "updated_at": ANCHOR}
                )  # fmt: skip

    # --- integração e operação --------------------------------------------------------------

    def _integration(self) -> None:
        r = self.rng
        outage = range(420, 438)  # janela de 18 min com SAP 503
        for minute in range(OBSERVED_MINUTES):
            at = ANCHOR - timedelta(minutes=OBSERVED_MINUTES - minute)
            for _ in range(r.randrange(3, 8)):
                status: int | None = 200
                latency = r.lognormvariate(4.4, 0.45)
                if minute in outage and r.random() < 0.7:
                    status, latency = r.choice([503, 503, None]), r.uniform(900, 5000)
                elif r.random() < 0.008:
                    status = 429
                self.rows[t.UpstreamCall].append(
                    {"at": at + timedelta(seconds=r.uniform(0, 59)), "status_code": status,
                     "operation": r.choice(["sales-orders", "billing-documents", "order-sync"]),
                     "latency_ms": round(latency, 1), "synthetic": True}
                )  # fmt: skip
        for o in self.orders:
            for operation, moment, applies in (
                (
                    "order.confirmed.v1",
                    o["confirmed"],
                    o["status"] not in ("VALIDATED", "CANCELLED"),
                ),
                ("order.delivered.v1", o["actual"], o["status"] == "DELIVERED"),
            ):
                if not applies:
                    continue
                dead = (
                    operation == "order.confirmed.v1"
                    and o["status"] == "BACKORDER"
                    and r.random() < 0.3
                )
                items = [{"sku": i["product"]["sku"], "qty": i["qty"]} for i in o["items"]]
                total = sum((i["product"]["price"] * i["qty"] for i in o["items"]), Decimal("0"))
                self.rows[t.IntegrationJob].append(
                    {"id": uid("job", o["ref"], operation), "event_id": uid("event", o["ref"], operation),
                     "dealer_id": o["dealer"], "order_id": o["id"], "operation": operation,
                     "payload": {"schema": 1, "external_reference": o["ref"], "currency": "BRL",
                                 "amount": str(total), "items": items},
                     "status": "DEAD" if dead else "SUCCEEDED", "attempts": 8 if dead else 1,
                     "next_attempt_at": moment, "correlation_id": uid("correlation", o["ref"]),
                     "last_error_code": "SAP_503" if dead else None,
                     "last_error": "SAP POST failed with HTTP 503" if dead else None,
                     "created_at": moment, "synthetic": True,
                     "finished_at": moment + timedelta(seconds=r.uniform(1, 40))}
                )  # fmt: skip

    def _past_incidents(self) -> None:
        r = self.rng
        for n in range(32):
            code, cause, prevention, source, title, severity, runbook = r.choice(PAST_CAUSES)
            opened = ANCHOR - timedelta(days=r.uniform(2, DAYS - 1))
            acked = opened + timedelta(minutes=r.lognormvariate(2.6, 0.6))
            resolved = acked + timedelta(minutes=r.lognormvariate(4.6, 0.7))
            dealer = r.choice(self.rows[t.Dealer])["id"]
            incident = uid("incident", n)
            self.rows[t.Incident].append(
                {"id": incident, "dealer_id": dealer, "fingerprint": sanitize.digest(["past", n]),
                 "source": source, "title": title, "severity": severity, "status": "RESOLVED",
                 "occurrences": r.randrange(1, 9), "opened_at": opened, "last_seen_at": acked,
                 "acknowledged_at": acked, "acknowledged_by": "plantao.sintetico",
                 "resolved_at": resolved, "root_cause_code": code, "root_cause": cause,
                 "prevention": prevention, "runbook": runbook}
            )  # fmt: skip
            for kind, at, notes in (("OPENED", opened, title), ("ACKNOWLEDGED", acked, ""),
                                    ("RESOLVED", resolved, cause)):  # fmt: skip
                self.rows[t.IncidentEvent].append(
                    {"incident_id": incident, "at": at, "actor": "seed", "event_type": kind, "notes": notes}
                )  # fmt: skip

    # --- saída ------------------------------------------------------------------------------

    def manifest(self) -> dict:
        return {
            "seed": self.seed,
            "anchor": ANCHOR.isoformat(),
            "counts": {k.__tablename__: len(v) for k, v in self.rows.items()},
            "hashes": {k.__tablename__: sanitize.digest(v) for k, v in self.rows.items()},
            "scenarios": {code: len(item["orders"]) for code, item in self.truth.items()},
        }

    def load(self, session: Session) -> None:
        for table in t.Base.metadata.sorted_tables:  # pais antes dos filhos
            for model, rows in self.rows.items():
                if model.__table__ is table:
                    session.execute(insert(model), rows)
        session.execute(
            insert(t.Dataset).values(
                id=1,
                seed=self.seed,
                anchor_at=ANCHOR,
                loaded_at=datetime.now(UTC),
                manifest=self.manifest(),
            )  # fmt: skip
        )


DEALEROPS = [
    t.Dataset, t.IncidentEvent, t.Incident, t.UpstreamCall, t.IntegrationJob, t.OutboxEvent,
    t.OrderEvent, t.Invoice, t.DeliveryItem, t.Delivery, t.OrderItem, t.Order, t.Stock, t.Product,
    t.Customer, t.UserRole, t.User, t.CommandRow, t.Dealer,
]  # fmt: skip


def seed(repository: Repository, *, reset: bool = False, orders: int = ORDERS) -> Generator:
    generator = Generator(orders=orders).build()
    with repository.session() as session, session.begin():
        if session.scalar(select(func.count()).select_from(t.Dealer)):
            if not reset:
                raise SystemExit("O banco já tem dados; use --reset para trocar a carga sintética.")
            session.execute(delete(t.ExceptionRow).where(t.ExceptionRow.dealer_id.is_not(None)))
            for model in DEALEROPS:
                session.execute(delete(model))
        generator.load(session)
    with repository.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.execute(text("ANALYZE"))
    incidents.detect(repository)
    return generator


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reset", action="store_true", help="apaga e recria os dados do DealerOps")
    parser.add_argument("--if-empty", action="store_true", help="não faz nada se já houver dados")
    parser.add_argument("--export", type=Path, help="grava manifesto e gabarito nesta pasta")
    arguments = parser.parse_args()
    settings = get_settings()
    if settings.environment == "production":
        raise SystemExit("Carga sintética só com ENVIRONMENT=local ou ci.")
    repository = Repository(settings.database_url)
    if arguments.if_empty:
        with repository.session() as session:
            if session.scalar(select(func.count()).select_from(t.Dealer)):
                print("Dados já carregados.")
                return
    generator = seed(repository, reset=arguments.reset)
    if arguments.export:
        arguments.export.mkdir(parents=True, exist_ok=True)
        for name, data in (("seed_manifest.json", generator.manifest()),
                           ("scenarios_ground_truth.json", generator.truth)):  # fmt: skip
            body = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
            (arguments.export / name).write_text(body, encoding="utf-8", newline="\n")
    print(json.dumps(generator.manifest()["counts"], indent=2))


if __name__ == "__main__":
    main()
