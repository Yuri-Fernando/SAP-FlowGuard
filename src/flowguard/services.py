from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from flowguard import sanitize
from flowguard.config import Settings
from flowguard.domain.models import Approval, ApprovalDecision, ApprovalState, MonitorResult
from flowguard.errors import (
    Conflict,
    FlowGuardError,
    Forbidden,
    IdempotencyConflict,
    Invalid,
    NotFound,
    OutcomeUnknown,
    PreconditionFailed,
    Unavailable,
    UpstreamFailed,
)
from flowguard.persistence import UTC, Replay, Repository
from flowguard.providers.base import (
    SapOutcomeUnknownError,
    SapPreconditionError,
    SapProvider,
    SapProviderError,
    SapUnavailableError,
    SapWriteError,
    is_specific_etag,
)
from flowguard.rules import RulesEngine
from flowguard.security import Principal
from flowguard.tables import CommandRow

# Exceções dos monitores O2C/P2P/FI não têm concessionária: comandos ficam neste tenant, que só
# papéis globais alcançam.
GLOBAL_TENANT = "00000000-0000-0000-0000-000000000000"


class MonitorService:
    def __init__(self, provider: SapProvider, rules: RulesEngine, repository: Repository) -> None:
        self.provider = provider
        self.rules = rules
        self.repository = repository

    async def run(self, workflow: str, correlation_id: UUID | None = None) -> MonitorResult:
        correlation_id = correlation_id or uuid4()
        started = datetime.now(UTC)
        workflow = workflow.lower()
        if workflow == "o2c":
            orders = await self.provider.list_sales_orders()
            billings = await self.provider.list_billing_documents()
            exceptions = self.rules.o2c(orders, billings, correlation_id)
            count = len(orders) + len(billings)
        elif workflow == "p2p":
            purchases = await self.provider.list_purchase_orders()
            invoices = await self.provider.list_supplier_invoices()
            exceptions = self.rules.p2p(purchases, invoices, correlation_id)
            count = len(purchases) + len(invoices)
        elif workflow == "fi":
            entries = await self.provider.list_journal_entries()
            exceptions = self.rules.fi(entries, correlation_id)
            count = len(entries)
        else:
            raise ValueError(f"Unknown workflow: {workflow}")

        self.repository.save_exceptions(exceptions)
        self.repository.audit(
            correlation_id,
            "MONITOR_COMPLETED",
            "system",
            {"workflow": workflow, "documents_processed": count, "exceptions": len(exceptions)},
        )
        return MonitorResult(
            workflow=workflow,
            correlation_id=correlation_id,
            documents_processed=count,
            exceptions=exceptions,
            started_at=started,
            finished_at=datetime.now(UTC),
        )


@dataclass(frozen=True)
class WriteAction:
    flag: str
    document_field: str


ACTIONS = {
    "post_journal_entry": WriteAction("allow_fi_posting", "BillingDocument"),
    "cancel_billing_document": WriteAction("allow_billing_cancel", "BillingDocument"),
    "release_supplier_invoice": WriteAction("allow_invoice_release", "SupplierInvoice"),
}


@dataclass(frozen=True)
class Command:
    """Tudo que o efeito no SAP depende. Aprovação e idempotência se ligam ao hash disto."""

    dealer_id: str | None
    exception_id: UUID
    action: str
    resource_id: str
    payload: dict[str, Any]
    etag: str

    @property
    def tenant(self) -> str:
        return self.dealer_id or GLOBAL_TENANT

    @property
    def hash(self) -> str:
        return sanitize.digest(
            [
                self.tenant, str(self.exception_id), self.action, self.resource_id,
                self.payload, self.etag,
            ]
        )  # fmt: skip

    def validate(self) -> WriteAction:
        rule = ACTIONS.get(self.action)
        if rule is None:
            raise Forbidden("Action is not in the writeback allowlist")
        if not is_specific_etag(self.etag):
            raise PreconditionFailed("A specific ETag is required")
        if self.payload.get(rule.document_field) != self.resource_id:
            raise Invalid(f"payload.{rule.document_field} must be equal to resource_id")
        return rule


def _command(repository: Repository, **fields: Any) -> Command:
    """Monta o comando com o tenant da exceção gravada, nunca com um informado pelo cliente."""
    found = repository.get_exception(fields["exception_id"])
    if not found:
        raise NotFound("Exception not found")
    exception, dealer_id = found
    command = Command(dealer_id=dealer_id, **fields)
    if command.resource_id not in {exception.source_document_id, *exception.related_document_ids}:
        raise Invalid("resource_id does not belong to this exception")
    return command


class ApprovalService:
    def __init__(self, repository: Repository, settings: Settings) -> None:
        self.repository = repository
        self.settings = settings

    def request(self, principal: Principal, correlation_id: UUID | str, **fields: Any) -> Approval:
        command = _command(self.repository, **fields)
        principal.require("approval:request", command.dealer_id)
        command.validate()
        now = datetime.now(UTC)
        approval = Approval(
            exception_id=command.exception_id,
            action=command.action,
            requested_by=principal.subject,
            requested_at=now,
            dealer_id=command.dealer_id,
            resource_id=command.resource_id,
            command_payload=command.payload,
            etag=command.etag,
            command_hash=command.hash,
            expires_at=now + timedelta(hours=self.settings.approval_ttl_hours),
        )
        self.repository.add_approval(approval)
        self._audit(approval, "APPROVAL_REQUESTED", principal.subject, correlation_id)
        return approval

    def decide(
        self,
        principal: Principal,
        approval_id: UUID,
        decision: ApprovalDecision,
        reason: str | None,
        correlation_id: UUID | str,
    ) -> Approval:
        approval = self.repository.get_approval(approval_id)
        if not approval:
            raise NotFound("Approval not found")
        principal.require("approval:decide", approval.dealer_id)
        if approval.requested_by == principal.subject:
            raise Forbidden("Four-eyes rule: the requester cannot decide the approval")
        if approval.state != ApprovalState.PENDING:
            raise Conflict(f"Approval is already {approval.state.value}")
        now = datetime.now(UTC)
        if (
            approval.command_hash is None
            or approval.expires_at is None
            or approval.expires_at <= now
        ):
            raise Conflict("Approval expired; request a new one")
        approval.state = (
            ApprovalState.APPROVED
            if decision == ApprovalDecision.APPROVE
            else ApprovalState.REJECTED
        )
        approval.decided_by, approval.decided_at = principal.subject, now
        approval.reason = sanitize.text(reason) if reason else None
        with self.repository.session() as session, session.begin():
            self.repository.move_approval(session, approval, ApprovalState.PENDING)
        self._audit(approval, "APPROVAL_DECIDED", principal.subject, correlation_id)
        return approval

    def _audit(
        self, approval: Approval, event: str, actor: str, correlation_id: UUID | str
    ) -> None:
        self.repository.audit(
            correlation_id,
            event,
            actor,
            {
                "approval_id": approval.approval_id,
                "exception_id": approval.exception_id,
                "action": approval.action,
                "command_hash": approval.command_hash,
                "state": approval.state.value,
                "reason": approval.reason,
            },
            dealer_id=approval.dealer_id,
            resource_id=approval.resource_id,
        )


class WritebackService:
    def __init__(self, provider: SapProvider, repository: Repository, settings: Settings) -> None:
        self.provider = provider
        self.repository = repository
        self.settings = settings

    async def execute(
        self,
        principal: Principal,
        *,
        exception_id: UUID,
        action: str,
        resource_id: str,
        payload: dict[str, Any],
        etag: str,
        idempotency_key: str,
        approval_id: UUID | None,
        correlation_id: UUID | str,
    ) -> dict:
        """Ordem dos portões: allowlist, papel, replay, flags, aprovação, e só então o SAP."""
        if action not in ACTIONS:
            self.repository.audit(
                correlation_id, "WRITEBACK_REFUSED", principal.subject,
                {"action": action, "reason": "action outside the allowlist"},
            )  # fmt: skip
            raise Forbidden("Action is not in the writeback allowlist")
        command = _command(
            self.repository, exception_id=exception_id, action=action, resource_id=resource_id,
            payload=payload, etag=etag,
        )  # fmt: skip
        principal.require("writeback", command.dealer_id)
        try:
            rule = command.validate()
            replay = self._claim(principal, command, idempotency_key, approval_id, rule)
        except FlowGuardError as error:
            self._audit(command, "WRITEBACK_REFUSED", principal, correlation_id, error=error.code)
            raise
        if replay:
            return self._answer(replay)

        try:
            result = await self.provider.write(
                action, payload, etag, command_id=self._command_id(command, idempotency_key)
            )
        except SapOutcomeUnknownError as error:
            self._finish(command, idempotency_key, "UNKNOWN", 504, None, principal, correlation_id)
            raise OutcomeUnknown(
                "SAP did not confirm the result; reconcile this command before retrying"
            ) from error
        except SapProviderError as error:
            failure = _definite_failure(error)
            self._finish(
                command, idempotency_key, "FAILED", failure.status,
                {"code": failure.code, "message": failure.message}, principal, correlation_id,
            )  # fmt: skip
            raise failure from error
        # Qualquer outra exceção (bug, queda) deixa IN_PROGRESS: ao vencer o lease, vira "unknown".
        self._finish(command, idempotency_key, "COMPLETED", 200, result, principal, correlation_id)
        return result

    async def reconcile(
        self, principal: Principal, dealer_id: str | None, key: str, correlation_id: UUID | str
    ) -> dict:
        """Pergunta ao SAP se o comando sem resposta foi aplicado. Nunca reenvia o comando."""
        principal.require("writeback", dealer_id)
        tenant = dealer_id or GLOBAL_TENANT
        with self.repository.session() as session:
            row = session.get(CommandRow, (tenant, key))
        if row is None or row.action not in ACTIONS:
            raise NotFound("Command not found")
        if row.state in ("COMPLETED", "FAILED"):
            return {"state": row.state, "result": row.response_body}
        lease = row.lease_until if row.lease_until.tzinfo else row.lease_until.replace(tzinfo=UTC)
        if row.state == "IN_PROGRESS" and lease > datetime.now(UTC):
            raise Conflict("The command is still in progress")
        try:
            result = await self.provider.find_command(
                sanitize.digest([tenant, key, row.command_hash])
            )
        except SapProviderError as error:
            raise Unavailable("SAP could not be consulted; the command is still unknown") from error
        state = "COMPLETED" if result is not None else "FAILED"
        body = result or {"code": "not-applied", "message": "SAP never applied this command"}
        with self.repository.session() as session, session.begin():
            self.repository.finish(session, tenant, key, state, 200 if result else 409, body)
            self.repository.audit(
                correlation_id, "SAP_WRITEBACK_RECONCILED", principal.subject,
                {"action": row.action, "state": state, "command_hash": row.command_hash},
                dealer_id=dealer_id, session=session,
            )  # fmt: skip
        return {"state": state, "result": body}

    @staticmethod
    def _command_id(command: Command, key: str) -> str:
        return sanitize.digest([command.tenant, key, command.hash])

    def _claim(
        self,
        principal: Principal,
        command: Command,
        key: str,
        approval_id: UUID | None,
        rule: WriteAction,
    ) -> Replay | None:
        """Reserva da chave e consumo da aprovação na mesma transação: ou as duas, ou nenhuma."""
        with self.repository.session() as session, session.begin():
            if self.repository.used_before_v02(session, key):
                raise IdempotencyConflict("Key belongs to a v0.1 command that cannot be verified")
            replay = self.repository.claim(
                session,
                dealer_id=command.tenant,
                key=key,
                actor=principal.subject,
                action=command.action,
                command_hash=command.hash,
                ttl=timedelta(hours=self.settings.idempotency_ttl_hours),
                lease=timedelta(seconds=self.settings.idempotency_lease_seconds),
                approval_id=str(approval_id) if approval_id else None,
            )
            if replay:
                return replay
            if not self.settings.enable_sap_write:
                raise Forbidden("SAP writes are disabled: ENABLE_SAP_WRITE=false")
            if not getattr(self.settings, rule.flag):
                raise Forbidden(f"Action {command.action} is disabled by {rule.flag.upper()}=false")
            if self.settings.require_human_approval:
                approval = self.repository.get_approval(approval_id) if approval_id else None
                if approval is None or approval.state != ApprovalState.APPROVED:
                    raise Forbidden("Approval is missing or not APPROVED")
                if approval.command_hash != command.hash:
                    raise Forbidden("Approval does not match this exact command")
                if approval.expires_at is None or approval.expires_at <= datetime.now(UTC):
                    raise Forbidden("Approval expired")
                approval.state = ApprovalState.EXECUTED  # uso único
                self.repository.move_approval(session, approval, ApprovalState.APPROVED)
        return None

    def _finish(
        self, command: Command, key: str, state: str, status: int, body: Any,
        principal: Principal, correlation_id: UUID | str,
    ) -> None:  # fmt: skip
        with self.repository.session() as session, session.begin():
            self.repository.finish(session, command.tenant, key, state, status, body)
            self._audit(
                command, "SAP_WRITEBACK", principal, correlation_id, session=session,
                state=state, status=status,
            )  # fmt: skip

    def _audit(
        self, command: Command, event: str, principal: Principal, correlation_id: UUID | str,
        session: Session | None = None, **detail: Any,
    ) -> None:  # fmt: skip
        self.repository.audit(
            correlation_id, event, principal.subject,
            {"action": command.action, "command_hash": command.hash, **detail},
            dealer_id=command.dealer_id, resource_id=command.resource_id, session=session,
        )  # fmt: skip

    @staticmethod
    def _answer(replay: Replay) -> dict:
        if replay.status == 200:
            return {**replay.body, "idempotent_replay": True}
        error = FlowGuardError(replay.body["message"], idempotent_replay=True)
        error.status, error.code = replay.status, replay.body["code"]
        raise error


def _definite_failure(error: SapProviderError) -> FlowGuardError:
    """Falhas em que o SAP certamente não executou nada. A mensagem original não é repassada."""
    if isinstance(error, SapPreconditionError):
        return PreconditionFailed("The SAP resource changed; read it again and request approval")
    if isinstance(error, SapUnavailableError):
        return Unavailable("SAP refused or did not receive the command; nothing was written")
    if isinstance(error, SapWriteError):
        return UpstreamFailed("SAP rejected the command; nothing was written")
    return UpstreamFailed("SAP integration failed before the write")
