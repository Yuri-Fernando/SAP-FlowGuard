"""Detecção de exceções de concessionária e ciclo de vida dos incidentes."""

from __future__ import annotations

import hashlib
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from flowguard import sanitize
from flowguard.dealerops.clock import business_now
from flowguard.domain.models import ExceptionRecord, ExceptionStatus, Module, Severity
from flowguard.errors import Conflict, NotFound
from flowguard.persistence import Repository
from flowguard.security import Principal
from flowguard.tables import ExceptionRow, Incident, IncidentEvent

# (regra, módulo, processo, severidade, runbook, ação sugerida, consulta)
# Toda consulta devolve: dealer_id, order_id, document, amount, evidence (texto).
RULES: list[tuple[str, Module, str, Severity, str, str, str]] = [
    (
        "DO001", Module.SD, "O2C", Severity.HIGH, "RB-003",
        "Verificar por que a entrega concluída não foi faturada",
        """SELECT o.dealer_id, o.id AS order_id, o.external_reference AS document,
                  o.total AS amount,
                  'entregue em ' || to_char(max(d.actual_at), 'YYYY-MM-DD') AS evidence
             FROM flowguard_orders o JOIN flowguard_deliveries d ON d.order_id = o.id
            WHERE o.status = 'DELIVERED'
              AND NOT EXISTS (SELECT 1 FROM flowguard_invoices i WHERE i.order_id = o.id)
            GROUP BY o.id
           HAVING max(d.actual_at) < CAST(:now AS timestamptz) - interval '5 days'""",
    ),
    (
        "DO002", Module.CROSS, "O2C", Severity.CRITICAL, "RB-003",
        "Investigar a fatura sem documento contábil; não lançar automaticamente",
        """SELECT i.dealer_id, i.order_id, i.document_ref AS document, i.amount,
                  'emitida em ' || to_char(i.issued_at, 'YYYY-MM-DD') AS evidence
             FROM flowguard_invoices i
            WHERE i.fi_document IS NULL
              AND i.issued_at < CAST(:now AS timestamptz) - interval '1 day'""",
    ),
    (
        "DO003", Module.SD, "LOGISTICS", Severity.MEDIUM, "RB-003",
        "Cobrar nova previsão da transportadora e avisar a concessionária",
        """SELECT d.dealer_id, d.order_id, o.external_reference AS document,
                  o.total AS amount,
                  'prevista para ' || to_char(d.planned_at, 'YYYY-MM-DD') AS evidence
             FROM flowguard_deliveries d JOIN flowguard_orders o ON o.id = d.order_id
            WHERE d.status IN ('PLANNED', 'SHIPPED')
              AND d.planned_at < CAST(:now AS timestamptz)""",
    ),
    (
        "DO004", Module.MM, "LOGISTICS", Severity.MEDIUM, "RB-003",
        "Repor o estoque ou renegociar o prazo",
        """SELECT o.dealer_id, o.id AS order_id, o.external_reference AS document,
                  o.total AS amount, 'pedido aguardando estoque' AS evidence
             FROM flowguard_orders o WHERE o.status = 'BACKORDER'""",
    ),
    (
        "DO005", Module.CROSS, "O2C", Severity.HIGH, "RB-003",
        "Conferir o comprovante e corrigir a entrega ou a fatura",
        """SELECT o.dealer_id, o.id AS order_id, o.external_reference AS document,
                  sum(abs(oi.qty - coalesce(x.qty, 0)) * oi.unit_price) AS amount,
                  'pedido ' || sum(oi.qty) || ', entregue ' || sum(coalesce(x.qty, 0)) AS evidence
             FROM flowguard_orders o JOIN flowguard_order_items oi ON oi.order_id = o.id
             LEFT JOIN (SELECT order_item_id, sum(qty) AS qty FROM flowguard_delivery_items
                         GROUP BY order_item_id) x ON x.order_item_id = oi.id
            WHERE o.status = 'DELIVERED'
            GROUP BY o.id HAVING bool_or(oi.qty <> coalesce(x.qty, 0))""",
    ),
    (
        "DO006", Module.FI, "O2C", Severity.CRITICAL, "RB-003",
        "Bloquear a cobrança e investigar a referência repetida",
        """SELECT i.dealer_id, i.order_id, i.document_ref AS document, i.amount,
                  'referência usada em ' || g.uses || ' faturas' AS evidence
             FROM flowguard_invoices i
             JOIN (SELECT dealer_id, document_ref, count(*) AS uses FROM flowguard_invoices
                    GROUP BY 1, 2 HAVING count(*) > 1) g USING (dealer_id, document_ref)""",
    ),
]  # fmt: skip


def detect(repository: Repository, correlation_id: UUID | None = None) -> dict[str, int]:
    """Roda as regras, atualiza exceções, fecha as que sumiram e agrega em incidentes."""
    correlation_id = correlation_id or uuid4()
    counts: dict[str, int] = {}
    with repository.session() as session, session.begin():
        # Uma varredura por vez: duas simultâneas fechariam as exceções uma da outra.
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended('flowguard-detect', 0))")
        )
        now = business_now(session)
        for rule_id, module, process, severity, runbook, action, query in RULES:
            rows = session.execute(text(query), {"now": now}).all()
            per_dealer: dict[str, int] = {}
            fresh: dict[str, int] = {}
            active: set[str] = set()
            for row in rows:
                dealer = str(row.dealer_id)
                finding = ExceptionRecord(
                    exception_type=rule_id,
                    module=module,
                    process=process,
                    # A mesma referência em dois pedidos (DO006) precisa gerar duas exceções.
                    source_document_id=f"{row.document}#{str(row.order_id)[:8]}",
                    related_document_ids=[row.document],
                    severity=severity,
                    amount_at_risk=Decimal(row.amount),
                    rule_id=rule_id,
                    evidence={"detail": row.evidence, "order_id": str(row.order_id)},
                    detected_at=now,
                    recommended_action=action,
                    approval_required=severity is Severity.CRITICAL,
                    correlation_id=correlation_id,
                )
                new = repository.upsert_exception(
                    session, finding, dealer_id=dealer, order_id=str(row.order_id)
                )
                active.add(repository._fingerprint(finding, dealer))
                per_dealer[dealer] = per_dealer.get(dealer, 0) + 1
                fresh[dealer] = fresh.get(dealer, 0) + new
            session.flush()
            _close_missing(session, rule_id, active)
            for dealer, total in per_dealer.items():
                if fresh[dealer]:
                    record(
                        session, dealer_id=dealer, source="rules", key=rule_id,
                        title=f"{rule_id}: {action}", severity=severity.value, runbook=runbook,
                        note=f"{total} exceção(ões) abertas, {fresh[dealer]} nova(s)", now=now,
                    )  # fmt: skip
            counts[rule_id] = len(rows)
    return counts


def _close_missing(session: Session, rule_id: str, active: set[str]) -> None:
    query = select(ExceptionRow).where(
        ExceptionRow.rule_id == rule_id, ExceptionRow.status == ExceptionStatus.OPEN.value
    )
    for row in session.scalars(query):
        if row.fingerprint not in active:
            row.status = ExceptionStatus.RESOLVED.value
            row.payload = {**row.payload, "status": row.status}


def record(
    session: Session,
    *,
    dealer_id: str | None,
    source: str,
    key: str,
    title: str,
    severity: str,
    runbook: str,
    note: str,
    now: datetime | None = None,
) -> str:
    """Abre um incidente ou soma uma ocorrência ao que já está ativo com a mesma impressão."""
    now = now or business_now(session)
    fingerprint = hashlib.sha256(f"{dealer_id}|{source}|{key}".encode()).hexdigest()
    query = (
        select(Incident)
        .where(Incident.fingerprint == fingerprint, Incident.status != "RESOLVED")
        .with_for_update()
    )
    incident = session.scalars(query).first()
    kind = "RECURRED"
    if incident is None:
        try:
            with session.begin_nested():
                incident = Incident(
                    id=str(uuid4()), dealer_id=dealer_id, fingerprint=fingerprint, source=source,
                    title=title[:200], severity=severity, status="OPEN", occurrences=0,
                    opened_at=now, last_seen_at=now, runbook=runbook,
                )  # fmt: skip
                session.add(incident)
            kind = "OPENED"
        except IntegrityError:
            incident = session.scalars(query).one()
    incident.occurrences += 1
    incident.last_seen_at = now
    if severity == "CRITICAL":
        incident.severity, incident.runbook = severity, runbook
    _event(session, incident, now, "system", kind, note)
    return incident.id


def note_recovery(session: Session, dealer_id: str, now: datetime) -> None:
    """Registra que a integração voltou. Não encerra: encerrar exige causa raiz."""
    query = select(Incident).where(
        Incident.dealer_id == dealer_id,
        Incident.source == "integration",
        Incident.status != "RESOLVED",
    )
    for incident in session.scalars(query):
        last = session.scalar(
            select(IncidentEvent.event_type)
            .where(IncidentEvent.incident_id == incident.id)
            .order_by(IncidentEvent.id.desc())
            .limit(1)
        )
        if last != "RECOVERED":
            _event(
                session, incident, now, "system", "RECOVERED", "integração voltou a concluir jobs"
            )


def _event(
    session: Session, incident: Incident, at: datetime, actor: str, kind: str, notes: str
) -> None:
    session.add(
        IncidentEvent(
            incident_id=incident.id, at=at, actor=actor, event_type=kind, notes=sanitize.text(notes)
        )
    )
    session.flush()


def _locked(session: Session, principal: Principal, incident_id: str, permission: str) -> Incident:
    incident = session.get(Incident, incident_id, with_for_update=True)
    if incident is None:
        raise NotFound("Incident not found")
    if incident.dealer_id is None and principal.scope("read") is not None:
        raise NotFound("Incident not found")
    principal.require(permission, incident.dealer_id)
    return incident


def acknowledge(
    repository: Repository, principal: Principal, incident_id: str, correlation: str
) -> Incident:
    with repository.session() as session, session.begin():
        incident = _locked(session, principal, incident_id, "incident:write")
        if incident.status != "OPEN":
            raise Conflict(f"Incident is already {incident.status}")
        now = business_now(session)
        incident.status, incident.acknowledged_at = "ACKNOWLEDGED", now
        incident.acknowledged_by = principal.subject
        _event(session, incident, now, principal.subject, "ACKNOWLEDGED", "")
        _audit(repository, session, incident, principal, "INCIDENT_ACKNOWLEDGED", correlation)
        return incident


def resolve(
    repository: Repository,
    principal: Principal,
    incident_id: str,
    *,
    root_cause_code: str,
    root_cause: str,
    prevention: str,
    correlation: str,
) -> Incident:
    with repository.session() as session, session.begin():
        incident = _locked(session, principal, incident_id, "incident:write")
        if incident.status == "RESOLVED":
            raise Conflict("Incident is already RESOLVED")
        now = business_now(session)
        incident.status, incident.resolved_at = "RESOLVED", now
        incident.root_cause_code = root_cause_code
        incident.root_cause = sanitize.text(root_cause, 2000)
        incident.prevention = sanitize.text(prevention, 2000)
        _event(session, incident, now, principal.subject, "RESOLVED", root_cause)
        _audit(repository, session, incident, principal, "INCIDENT_RESOLVED", correlation)
        return incident


def _audit(
    repository: Repository, session: Session, incident: Incident, principal: Principal,
    event: str, correlation: str,
) -> None:  # fmt: skip
    repository.audit(
        correlation, event, principal.subject,
        {"incident_id": incident.id, "status": incident.status,
         "root_cause_code": incident.root_cause_code},
        dealer_id=incident.dealer_id, resource_id=incident.id, session=session,
    )  # fmt: skip
