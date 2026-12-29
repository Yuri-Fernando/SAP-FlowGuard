"""Acesso a dados: exceções, aprovações, auditoria encadeada e comandos idempotentes."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, cast
from uuid import UUID

from sqlalchemy import CursorResult, Result, create_engine, event, func, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from flowguard import sanitize
from flowguard.dealerops.clock import business_now
from flowguard.domain.models import Approval, ApprovalState, ExceptionRecord
from flowguard.errors import Conflict, IdempotencyConflict, OutcomeUnknown
from flowguard.security import Principal
from flowguard.tables import (
    ApprovalRow,
    AuditRow,
    Base,
    CommandRow,
    ExceptionRow,
    IdempotencyRow,
    UpstreamCall,
    User,
    UserRole,
)
from flowguard.tenancy import ScopedSession

UTC = timezone.utc
log = logging.getLogger("flowguard")


def utc(value: datetime) -> datetime:
    """SQLite devolve datas sem fuso; tudo que gravamos é UTC."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def affected(result: Result[Any]) -> int:
    """Linhas alteradas por um UPDATE ou DELETE."""
    return cast(CursorResult[Any], result).rowcount


def connection_lost(error: DBAPIError) -> bool:
    """Banco inalcançável, e não uma consulta com defeito: vale a pena tentar de novo.

    Classe 08 é falha de conexão e 57P é o servidor desligando ou iniciando. Sem SQLSTATE, a
    conexão nem chegou a existir.
    """
    state = getattr(error.orig, "sqlstate", None)
    return error.connection_invalidated or state is None or state.startswith(("08", "57P"))


@dataclass(frozen=True)
class Replay:
    """Resposta canônica de um comando que já terminou."""

    status: int
    body: Any


class Repository:
    def __init__(self, database_url: str, **engine_options) -> None:
        connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
        self.engine = create_engine(
            database_url, pool_pre_ping=True, connect_args=connect_args, **engine_options
        )
        if connect_args:
            # O pysqlite não abre transação antes de um SAVEPOINT, e o rollback externo não
            # desfaria a reserva da chave. Receita da documentação do SQLAlchemy.
            event.listen(self.engine, "connect", lambda c, _: setattr(c, "isolation_level", None))
            event.listen(self.engine, "begin", lambda c: c.exec_driver_sql("BEGIN"))

    def session(self) -> Session:
        return ScopedSession(self.engine, expire_on_commit=False)

    def create_schema(self) -> None:
        """Só para testes em SQLite. Ambientes reais usam ``python -m flowguard.migrate``."""
        Base.metadata.create_all(self.engine)

    # --- exceções ---------------------------------------------------------------------------

    @staticmethod
    def _fingerprint(exception: ExceptionRecord, dealer_id: str | None = None) -> str:
        value = f"{exception.rule_id}|{exception.source_document_id}|{exception.status}"
        if dealer_id:
            value = f"{dealer_id}|{value}"
        return hashlib.sha256(value.encode()).hexdigest()

    def save_exceptions(self, exceptions: list[ExceptionRecord]) -> int:
        with self.session() as session, session.begin():
            return sum(self.upsert_exception(session, exception) for exception in exceptions)

    def upsert_exception(
        self,
        session: Session,
        exception: ExceptionRecord,
        *,
        dealer_id: str | None = None,
        order_id: str | None = None,
    ) -> bool:
        """Devolve True se é nova. Redetecção atualiza a evidência e preserva id e 1ª detecção."""
        fingerprint = self._fingerprint(exception, dealer_id)
        query = select(ExceptionRow).where(ExceptionRow.fingerprint == fingerprint)
        now = datetime.now(UTC)
        existing = session.scalar(query)
        if existing is None:
            try:
                with session.begin_nested():
                    session.add(
                        ExceptionRow(
                            exception_id=str(exception.exception_id),
                            fingerprint=fingerprint,
                            rule_id=exception.rule_id,
                            source_document_id=exception.source_document_id,
                            status=exception.status.value,
                            payload=exception.model_dump(mode="json"),
                            created_at=now,
                            updated_at=now,
                            dealer_id=dealer_id,
                            order_id=order_id,
                        )
                    )
                return True
            except IntegrityError:  # outro monitor inseriu a mesma exceção neste instante
                existing = session.scalars(query).one()
        payload = exception.model_dump(mode="json")
        payload["exception_id"] = existing.exception_id
        payload["detected_at"] = existing.payload["detected_at"]
        existing.payload, existing.updated_at = payload, now
        existing.status = exception.status.value  # reabre a que tinha sumido e voltou
        return False

    def list_exceptions(self) -> list[ExceptionRecord]:
        """Exceções dos monitores O2C/P2P/FI. As de concessionária só saem por ``/api/v1``."""
        with self.session() as session:
            rows = session.scalars(
                select(ExceptionRow)
                .where(ExceptionRow.dealer_id.is_(None))
                .order_by(ExceptionRow.created_at.desc())
                .limit(500)
            )
            return [self._exception(row) for row in rows]

    @staticmethod
    def _exception(row: ExceptionRow) -> ExceptionRecord:
        # A v0.1 gravava no payload um id novo a cada redetecção; a chave da linha é a correta.
        return ExceptionRecord.model_validate({**row.payload, "exception_id": row.exception_id})

    def get_exception(self, exception_id: UUID) -> tuple[ExceptionRecord, str | None] | None:
        with self.session() as session:
            row = session.get(ExceptionRow, str(exception_id))
            return (self._exception(row), row.dealer_id) if row else None

    # --- aprovações -------------------------------------------------------------------------

    def add_approval(self, approval: Approval) -> None:
        with self.session() as session, session.begin():
            session.add(
                ApprovalRow(
                    approval_id=str(approval.approval_id),
                    exception_id=str(approval.exception_id),
                    state=approval.state.value,
                    payload=approval.model_dump(mode="json"),
                    updated_at=datetime.now(UTC),
                    dealer_id=approval.dealer_id,
                    command_hash=approval.command_hash,
                )
            )

    def move_approval(self, session: Session, approval: Approval, expected: ApprovalState) -> None:
        """Compare-and-set: duas decisões simultâneas não vencem ao mesmo tempo."""
        result = session.execute(
            update(ApprovalRow)
            .where(
                ApprovalRow.approval_id == str(approval.approval_id),
                ApprovalRow.state == expected.value,
            )
            .values(
                state=approval.state.value,
                payload=approval.model_dump(mode="json"),
                updated_at=datetime.now(UTC),
            )
        )
        if affected(result) != 1:
            raise Conflict(f"Approval is no longer {expected.value}")

    def get_approval(self, approval_id: UUID) -> Approval | None:
        with self.session() as session:
            row = session.get(ApprovalRow, str(approval_id))
            return Approval.model_validate(row.payload) if row else None

    def list_approvals(
        self,
        state: ApprovalState | None = None,
        dealers: list[str] | None = None,
        *,
        include_dealers: bool = False,
    ) -> list[Approval]:
        with self.session() as session:
            statement = select(ApprovalRow).order_by(ApprovalRow.updated_at.desc()).limit(200)
            if not include_dealers:
                statement = statement.where(ApprovalRow.dealer_id.is_(None))
            elif dealers is not None:
                statement = statement.where(ApprovalRow.dealer_id.in_(dealers))
            if state:
                statement = statement.where(ApprovalRow.state == state.value)
            return [Approval.model_validate(row.payload) for row in session.scalars(statement)]

    # --- auditoria --------------------------------------------------------------------------

    def audit(
        self,
        correlation_id: UUID | str,
        event_type: str,
        actor: str,
        payload: dict,
        *,
        dealer_id: str | None = None,
        resource_id: str | None = None,
        session: Session | None = None,
    ) -> None:
        if session is None:
            with self.session() as own, own.begin():
                self.audit(
                    correlation_id, event_type, actor, payload,
                    dealer_id=dealer_id, resource_id=resource_id, session=own,
                )  # fmt: skip
            return
        scope = AuditRow.dealer_id == dealer_id if dealer_id else AuditRow.dealer_id.is_(None)
        if session.get_bind().dialect.name == "postgresql":
            # Um elo por vez em cada concessionária; o lock cai no fim da transação.
            session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
                {"k": f"flowguard-audit:{dealer_id or 'global'}"},
            )
        previous = session.scalar(
            select(AuditRow.event_hash).where(scope).order_by(AuditRow.event_id.desc()).limit(1)
        )
        row = AuditRow(
            correlation_id=str(correlation_id),
            event_type=event_type,
            actor=actor,
            payload=sanitize.payload(payload),
            occurred_at=datetime.now(UTC),
            dealer_id=dealer_id,
            resource_id=resource_id,
            prev_hash=previous,
        )
        row.event_hash = self._audit_hash(row)
        session.add(row)
        session.flush()

    @staticmethod
    def _audit_hash(row: AuditRow) -> str:
        return sanitize.digest(
            [
                row.prev_hash, row.correlation_id, row.event_type, row.actor, row.payload,
                utc(row.occurred_at).isoformat(), row.dealer_id, row.resource_id,
            ]
        )  # fmt: skip

    def verify_audit(self, dealer_id: str | None) -> dict:
        """Recalcula a corrente. Detecta edição e remoção no meio; não substitui um log WORM."""
        scope = AuditRow.dealer_id == dealer_id if dealer_id else AuditRow.dealer_id.is_(None)
        checked, previous = 0, None
        with self.session() as session:
            rows = session.scalars(
                select(AuditRow)
                .where(scope, AuditRow.event_hash.is_not(None))
                .order_by(AuditRow.event_id)
                .execution_options(yield_per=500)
            )
            for row in rows:
                if row.prev_hash != previous or self._audit_hash(row) != row.event_hash:
                    return {"valid": False, "checked": checked, "broken_at": row.event_id}
                checked, previous = checked + 1, row.event_hash
        return {"valid": True, "checked": checked, "broken_at": None}

    # --- comandos idempotentes --------------------------------------------------------------

    def claim(
        self,
        session: Session,
        *,
        dealer_id: str,
        key: str,
        actor: str,
        action: str,
        command_hash: str,
        ttl: timedelta,
        lease: timedelta,
        approval_id: str | None = None,
    ) -> Replay | None:
        """Reserva a chave ou devolve a resposta já salva.

        A chave primária decide a corrida: no PostgreSQL o segundo INSERT espera a primeira
        transação terminar e só então enxerga o resultado dela.
        """
        now = datetime.now(UTC)
        fresh = {
            "actor": actor, "action": action, "command_hash": command_hash,
            "state": "IN_PROGRESS", "approval_id": approval_id, "response_status": None,
            "response_body": None, "created_at": now, "lease_until": now + lease,
            "expires_at": now + ttl,
        }  # fmt: skip
        try:
            with session.begin_nested():
                session.add(CommandRow(dealer_id=dealer_id, idempotency_key=key, **fresh))
            return None
        except IntegrityError:
            row = session.get(CommandRow, (dealer_id, key), with_for_update=True)
        assert row is not None
        if row.state in ("COMPLETED", "FAILED") and utc(row.expires_at) <= now:
            for name, value in fresh.items():
                setattr(row, name, value)
            session.flush()
            return None
        if (row.actor, row.action, row.command_hash) != (actor, action, command_hash):
            raise IdempotencyConflict("Idempotency key was already used for a different command")
        if row.state in ("COMPLETED", "FAILED"):
            return Replay(row.response_status or 200, row.response_body)
        if row.state == "IN_PROGRESS" and utc(row.lease_until) > now:
            raise Conflict("The same command is still in progress")
        # Processo morreu no meio, ou o SAP não respondeu: o efeito pode existir. Nunca reexecutar.
        raise OutcomeUnknown("The result of this command is unknown; reconcile it before retrying")

    def finish(
        self, session: Session, dealer_id: str, key: str, state: str, status: int, body: Any
    ) -> None:
        session.execute(
            update(CommandRow)
            .where(CommandRow.dealer_id == dealer_id, CommandRow.idempotency_key == key)
            .values(state=state, response_status=status, response_body=body)
        )

    def used_before_v02(self, session: Session, key: str) -> bool:
        return session.get(IdempotencyRow, key) is not None

    # --- identidade -------------------------------------------------------------------------

    def principal(self, subject: str) -> Principal | None:
        with self.session() as session:
            rows = session.execute(
                select(UserRole.dealer_id, UserRole.role)
                .join(User, User.id == UserRole.user_id)
                .where(User.subject == subject, User.active.is_(True))
            ).all()
        grants: dict[str | None, set[str]] = {}
        for dealer_id, role in rows:
            grants.setdefault(dealer_id, set()).add(role)
        return Principal(subject, {k: frozenset(v) for k, v in grants.items()}) if rows else None

    def record_call(self, operation: str, status_code: int | None, latency_ms: float) -> None:
        """Telemetria de uma chamada ao SAP. Falhar aqui não pode derrubar a integração."""
        try:
            with self.session() as session, session.begin():
                session.add(
                    UpstreamCall(
                        at=business_now(session),
                        operation=operation[:60],
                        status_code=status_code,
                        latency_ms=latency_ms,
                        synthetic=False,
                    )  # fmt: skip
                )
        except Exception:
            log.warning("could not record a SAP call", exc_info=True)

    def ping(self) -> bool:
        try:
            with self.engine.connect() as connection:
                connection.execute(select(func.count()).select_from(ExceptionRow).limit(1))
            return True
        except Exception:
            log.warning("database is not ready", exc_info=True)
            return False
