"""Outbox, fila de integração e worker.

    python -m flowguard.dealerops.worker [--once]

Entrega "pelo menos uma vez" em toda a cadeia; o efeito único vem de duas chaves: ``event_id`` é
UNIQUE na fila e vira o ``command_id`` que o SAP simulado usa para reconhecer repetição.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import random
import signal
import socket
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Protocol
from uuid import uuid4

from opentelemetry.trace import SpanKind
from sqlalchemy import and_, delete, or_, select, true, update
from sqlalchemy.dialects.postgresql import insert

from flowguard import sanitize, telemetry
from flowguard.config import Settings, get_settings
from flowguard.dealerops import incidents
from flowguard.dealerops.clock import business_now
from flowguard.errors import Conflict, NotFound
from flowguard.persistence import Repository
from flowguard.providers.base import (
    SapCircuitOpenError,
    SapOutcomeUnknownError,
    SapProvider,
    SapProviderError,
    SapUnavailableError,
)
from flowguard.security import Principal
from flowguard.tables import (
    IntegrationJob,
    Invoice,
    Order,
    OrderEvent,
    OutboxEvent,
    WorkerBeat,
)

UTC = timezone.utc
log = logging.getLogger("flowguard.worker")


class Transport(Protocol):
    def send(self, event: OutboxEvent) -> None: ...


class LocalQueue:
    """Fila local: a própria tabela de jobs. Reenvio do mesmo evento não cria outro job."""

    def __init__(self, repository: Repository) -> None:
        self.repository = repository

    def send(self, event: OutboxEvent) -> None:
        self.deliver(
            {
                "event_id": event.id,
                "dealer_id": event.dealer_id,
                "order_id": event.aggregate_id,
                "operation": event.event_type,
                "payload": event.payload,
                "correlation_id": event.correlation_id,
                "created_at": event.created_at,
                "traceparent": event.traceparent,
            }  # fmt: skip
        )

    def deliver(self, message: dict) -> None:
        values = {
            **message, "id": str(uuid4()), "status": "PENDING", "attempts": 0,
            "next_attempt_at": datetime.now(UTC), "synthetic": False,
        }  # fmt: skip
        with self.repository.session() as session, session.begin():
            session.execute(insert(IntegrationJob).values(**values).on_conflict_do_nothing())


@dataclass(frozen=True)
class ClaimedJob:
    id: str
    token: str
    event_id: str
    order_id: str
    dealer_id: str
    operation: str
    payload: dict
    correlation_id: str
    attempts: int
    may_have_run: bool
    traceparent: str | None = None


class Worker:
    def __init__(
        self,
        repository: Repository,
        provider: SapProvider,
        settings: Settings,
        transport: Transport | None = None,
    ) -> None:
        self.repository, self.provider, self.settings = repository, provider, settings
        self.transport = transport or LocalQueue(repository)
        self.id = f"{socket.gethostname()}:{os.getpid()}"
        self._last_beat: tuple[float, str] = (0.0, "")

    def beat(self, every_seconds: float = 5.0) -> None:
        """Publica que está vivo e o estado do circuito: a cada 5 s, ou assim que o estado muda."""
        circuit, clock = self.provider.circuit_state, time.monotonic()
        if circuit == self._last_beat[1] and clock - self._last_beat[0] < every_seconds:
            return
        now = datetime.now(UTC)
        values = {"circuit": circuit, "seen_at": now}
        with self.repository.session() as session, session.begin():
            session.execute(
                insert(WorkerBeat)
                .values(id=self.id, **values)
                .on_conflict_do_update(index_elements=["id"], set_=values)
            )
            session.execute(delete(WorkerBeat).where(WorkerBeat.seen_at < now - timedelta(days=1)))
        self._last_beat = (clock, circuit)

    # --- outbox -> fila ---------------------------------------------------------------------

    def publish(self, limit: int = 50) -> int:
        """Envia primeiro, marca depois. Queda entre os dois reenvia, e a fila deduplica."""
        with self.repository.session() as session, session.begin():
            events = session.scalars(
                select(OutboxEvent)
                .where(OutboxEvent.published_at.is_(None))
                .order_by(OutboxEvent.created_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            ).all()
            for event in events:
                self.transport.send(event)
                event.published_at = datetime.now(UTC)
            return len(events)

    # --- fila -> SAP ------------------------------------------------------------------------

    def claim(self, event_id: str | None = None) -> ClaimedJob | None:
        now = datetime.now(UTC)
        due = and_(
            IntegrationJob.status.in_(("PENDING", "RETRY", "UNKNOWN")),
            IntegrationJob.next_attempt_at <= now,
        )
        abandoned = and_(IntegrationJob.status == "IN_PROGRESS", IntegrationJob.lease_until < now)
        chosen = IntegrationJob.event_id == event_id if event_id else true()
        with self.repository.session() as session, session.begin():
            job = session.scalars(
                select(IntegrationJob)
                .where(or_(due, abandoned), chosen)
                .order_by(IntegrationJob.next_attempt_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            ).first()
            if job is None:
                return None
            may_have_run = job.status in ("UNKNOWN", "IN_PROGRESS")
            job.status, job.attempts = "IN_PROGRESS", job.attempts + 1
            job.lease_token = str(uuid4())
            job.lease_until = now + timedelta(seconds=self.settings.worker_lease_seconds)
            return ClaimedJob(
                job.id, job.lease_token, job.event_id, job.order_id, job.dealer_id, job.operation,
                job.payload, job.correlation_id, job.attempts, may_have_run, job.traceparent,
            )  # fmt: skip

    async def process_one(self, event_id: str | None = None) -> str | None:
        """Processa o próximo job vencido, ou só o do evento informado."""
        job = self.claim(event_id)
        if job is None:
            return None
        attributes = {"flowguard.attempt": job.attempts, "flowguard.may_have_run": job.may_have_run}
        # O trace continua de onde a requisição parou, mesmo horas depois ou em outro worker.
        with telemetry.span(
            f"job {job.operation}", SpanKind.CONSUMER, parent=job.traceparent, **attributes
        ) as span:
            outcome = await self._process(job)
            span.set_attribute("flowguard.outcome", outcome)
        self.beat()
        return outcome

    async def _process(self, job: ClaimedJob) -> str:
        try:
            # Se a tentativa anterior pode ter surtido efeito, pergunta antes de reenviar.
            result = await self.provider.find_command(job.event_id) if job.may_have_run else None
            if result is None:
                result = await self.provider.sync_order(
                    job.operation, job.payload, command_id=job.event_id
                )
        except SapProviderError as error:
            return self._fail(job, error)
        return self._succeed(job, result)

    def _succeed(self, job: ClaimedJob, result: dict) -> str:
        with self.repository.session() as session, session.begin():
            if not self._close(
                session, job, status="SUCCEEDED", last_error_code=None, last_error=None
            ):
                return "LEASE_LOST"
            order = session.scalars(
                select(Order).where(Order.id == job.order_id).with_for_update()
            ).one()
            now = business_now(session)
            if result.get("SalesOrder"):
                order.sap_document = result["SalesOrder"]
            billing = result.get("BillingDocument")
            already = select(Invoice.id).where(
                Invoice.order_id == order.id, Invoice.document_ref == billing
            )
            if billing and not session.scalar(already):
                fi_document = result.get("AccountingDocument") or None
                session.add(
                    Invoice(
                        id=str(uuid4()),
                        order_id=order.id,
                        dealer_id=order.dealer_id,
                        document_ref=billing,
                        amount=order.total,
                        currency=order.currency,
                        issued_at=now,
                        fi_document=fi_document,
                        fi_posted_at=now if fi_document else None,
                    )  # fmt: skip
                )
            session.add(
                OrderEvent(
                    order_id=order.id,
                    dealer_id=order.dealer_id,
                    at=now,
                    actor="worker",
                    event_type="SAP_SYNCED",
                    detail={"operation": job.operation, **result},
                )  # fmt: skip
            )
            incidents.note_recovery(session, job.dealer_id, now)
        return "SUCCEEDED"

    def _fail(self, job: ClaimedJob, error: SapProviderError) -> str:
        code, retry_after, consumed = _classify(error)
        retryable = isinstance(error, (SapUnavailableError, SapOutcomeUnknownError))
        if not retryable or (consumed and job.attempts >= self.settings.worker_max_attempts):
            status = "DEAD"
        else:
            unknown = isinstance(error, SapOutcomeUnknownError)
            # Nunca esquecer que uma tentativa anterior pode ter surtido efeito.
            status = "UNKNOWN" if unknown or job.may_have_run else "RETRY"
        delay = max(retry_after, min(2**job.attempts, 300) * (0.5 + random.random() / 2))
        with self.repository.session() as session, session.begin():
            closed = self._close(
                session, job, status=status, last_error_code=code,
                last_error=sanitize.text(str(error)),
                attempts=job.attempts if consumed else job.attempts - 1,
                next_attempt_at=datetime.now(UTC) + timedelta(seconds=delay),
            )  # fmt: skip
            if not closed:
                return "LEASE_LOST"
            incidents.record(
                session, dealer_id=job.dealer_id, source="integration", key=code,
                title=f"Integração SAP com falha: {code}",
                severity="CRITICAL" if status == "DEAD" else "HIGH",
                runbook="RB-002" if status == "DEAD" else "RB-001",
                note=f"job {job.id} -> {status} (tentativa {job.attempts})",
            )  # fmt: skip
        return status

    @staticmethod
    def _close(session, job: ClaimedJob, **values) -> bool:
        """Só o dono do lease fecha o job: um worker atrasado não sobrescreve o que o substituiu."""
        if values["status"] in ("SUCCEEDED", "DEAD"):
            values["finished_at"] = datetime.now(UTC)
        return (
            session.execute(
                update(IntegrationJob)
                .where(IntegrationJob.id == job.id, IntegrationJob.lease_token == job.token)
                .values(lease_token=None, lease_until=None, **values)
            ).rowcount
            == 1
        )

    def redrive(self, principal: Principal, job_id: str, reason: str, correlation: str) -> dict:
        """Tira o job da DLQ. Volta como UNKNOWN: consulta o SAP antes de reenviar."""
        with self.repository.session() as session, session.begin():
            job = session.get(IntegrationJob, job_id, with_for_update=True)
            if job is None:
                raise NotFound("Job not found")
            principal.require("integration:manage", job.dealer_id)
            if job.status != "DEAD":
                raise Conflict(f"Only DEAD jobs can be redriven; this one is {job.status}")
            job.status, job.attempts, job.finished_at = "UNKNOWN", 0, None
            job.next_attempt_at = datetime.now(UTC)
            self.repository.audit(
                correlation, "JOB_REDRIVEN", principal.subject,
                {"job_id": job.id, "operation": job.operation, "reason": reason},
                dealer_id=job.dealer_id, resource_id=job.order_id, session=session,
            )  # fmt: skip
            return {"id": job.id, "status": job.status}

    async def drain(self, limit: int = 1000) -> dict[str, int]:
        """Publica e processa o que já venceu. Devolve a contagem por desfecho."""
        outcome: dict[str, int] = {}
        while self.publish():
            pass
        if not isinstance(self.transport, LocalQueue):
            return outcome  # a fila é externa: este processo só publica
        for _ in range(limit):
            status = await self.process_one()
            if status is None:
                break
            outcome[status] = outcome.get(status, 0) + 1
        return outcome

    async def run(self, stop: asyncio.Event, idle_seconds: float = 1.0) -> None:
        while not stop.is_set():
            try:
                self.beat()
                busy = sum((await self.drain(limit=50)).values())
            except Exception:  # banco fora do ar não pode matar o worker
                log.exception("worker loop failed; retrying")
                busy = 0
            if not busy:
                try:
                    await asyncio.wait_for(stop.wait(), idle_seconds)
                except asyncio.TimeoutError:
                    continue


def _classify(error: SapProviderError) -> tuple[str, float, bool]:
    """Código estável, espera mínima e se a tentativa conta para o limite."""
    if isinstance(error, SapOutcomeUnknownError):
        return "SAP_UNKNOWN", 0.0, True
    if isinstance(error, SapCircuitOpenError):
        return "SAP_CIRCUIT_OPEN", 15.0, False  # o SAP nem foi chamado
    if isinstance(error, SapUnavailableError):
        code = f"SAP_{error.status_code}" if error.status_code else "SAP_NETWORK"
        return code, error.retry_after or 0.0, True
    return "SAP_REJECTED", 0.0, True


async def main() -> None:
    from flowguard.providers import create_provider

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="processa o que venceu e sai")
    arguments = parser.parse_args()
    settings = get_settings()
    logging.basicConfig(level=settings.log_level)
    telemetry.setup("flowguard-worker", settings.otel_exporter_otlp_endpoint)
    repository = Repository(settings.database_url)
    provider = create_provider(settings, repository.record_call)
    transport = None
    if settings.sqs_queue_url:
        from flowguard.dealerops.sqs import SqsTransport

        transport = SqsTransport(settings.sqs_queue_url)
    worker = Worker(repository, provider, settings, transport)
    try:
        if arguments.once:
            log.info("drained: %s", await worker.drain())
            return
        stop = asyncio.Event()
        for name in (signal.SIGTERM, signal.SIGINT):
            try:
                asyncio.get_running_loop().add_signal_handler(name, stop.set)
            except NotImplementedError:  # Windows
                signal.signal(name, lambda *_: stop.set())
        await worker.run(stop)
    finally:
        await provider.close()
        telemetry.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
