"""Transporte opcional por AWS SQS e consumidor Lambda. Desligado sem ``SQS_QUEUE_URL``.

O SQS só entrega. Estado, tentativas e deduplicação continuam no banco, com as mesmas regras do
worker local: ``event_id`` é único na tabela de jobs e vira o ``command_id`` no SAP.
Testado com cliente falso e PostgreSQL real; nunca foi publicado em uma conta AWS.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from uuid import UUID

from sqlalchemy import select

from flowguard import telemetry
from flowguard.config import Settings, get_settings
from flowguard.dealerops.worker import LocalQueue, Worker
from flowguard.persistence import Repository
from flowguard.providers.base import SapProvider
from flowguard.tables import IntegrationJob, OutboxEvent

VERSION = 1
FIELDS = (
    "event_id",
    "dealer_id",
    "order_id",
    "operation",
    "payload",
    "correlation_id",
    "created_at",
)
log = logging.getLogger("flowguard.sqs")


class SqsTransport:
    """Publica o evento da outbox. Reenvio é inofensivo: o consumidor deduplica por ``event_id``."""

    def __init__(self, queue_url: str, client=None) -> None:
        if client is None:
            import boto3  # extra "aws"

            client = boto3.client("sqs")
        self.queue_url, self.client = queue_url, client

    def send(self, event: OutboxEvent) -> None:
        body = {
            "v": VERSION, "event_id": event.id, "dealer_id": event.dealer_id,
            "order_id": event.aggregate_id, "operation": event.event_type,
            "payload": event.payload, "correlation_id": event.correlation_id,
            "created_at": event.created_at.isoformat(), "traceparent": event.traceparent,
        }  # fmt: skip
        self.client.send_message(QueueUrl=self.queue_url, MessageBody=json.dumps(body))


def _parse(body: str) -> dict:
    message = json.loads(body)
    if message.get("v") != VERSION:
        raise ValueError("unsupported message version")
    found = {name: message[name] for name in FIELDS}
    for name in ("event_id", "dealer_id", "order_id"):
        UUID(found[name])
    # Opcional: mensagem publicada pela 0.2 não traz o campo. Valor malformado vira nulo.
    trace = message.get("traceparent")
    found["traceparent"] = trace if telemetry.parse(trace) else None
    return {**found, "created_at": datetime.fromisoformat(found["created_at"])}


async def consume(event: dict, repository: Repository, provider: SapProvider, settings: Settings):
    """Processa o lote e devolve só as mensagens que o SQS deve entregar de novo.

    Sai da fila o que terminou: concluído, ou morto no banco, de onde é reenviado por uma pessoa.
    Mensagem ilegível volta até o ``maxReceiveCount`` e então vai para a DLQ do SQS.
    """
    queue, worker = LocalQueue(repository), Worker(repository, provider, settings)
    failures = []
    for record in event["Records"]:
        try:
            message = _parse(record["body"])
            queue.deliver(message)
            outcome = await worker.process_one(message["event_id"])
            if outcome is None:  # repetida, ainda não venceu ou está com outro consumidor
                with repository.session() as session:
                    outcome = session.scalar(
                        select(IntegrationJob.status).where(
                            IntegrationJob.event_id == message["event_id"]
                        )
                    )
            done = outcome in ("SUCCEEDED", "DEAD")
        except Exception:  # uma mensagem ruim não pode reter nem repetir as boas do lote
            log.exception("message failed message_id=%s", record["messageId"])
            done = False
        if not done:
            failures.append({"itemIdentifier": record["messageId"]})
    return {"batchItemFailures": failures}


def handler(event: dict, _context) -> dict:
    from flowguard.providers import create_provider

    async def run() -> dict:
        settings = get_settings()
        repository = Repository(settings.database_url)
        provider = create_provider(settings, repository.record_call)
        try:
            return await consume(event, repository, provider, settings)
        finally:
            await provider.close()
            repository.engine.dispose()

    return asyncio.run(run())
