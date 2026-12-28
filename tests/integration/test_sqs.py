"""Consumidor Lambda/SQS com cliente falso e PostgreSQL real. Nada aqui fala com a AWS."""

import asyncio
import json

import pytest
from sqlalchemy import func, select, update

from flowguard.dealerops.sqs import SqsTransport, consume
from flowguard.dealerops.worker import Worker
from flowguard.tables import IntegrationJob, OutboxEvent
from mock_sap.main import Fault


class FakeSqs:
    def __init__(self):
        self.bodies = []

    def send_message(self, QueueUrl, MessageBody):  # noqa: N803 - assinatura do boto3
        self.bodies.append(MessageBody)


def batch(*bodies: str) -> dict:
    return {"Records": [{"messageId": f"m{i}", "body": body} for i, body in enumerate(bodies)]}


@pytest.fixture
def published(repository, settings, provider, new_order):
    """Confirma pedidos e devolve os corpos que chegaram ao SQS."""

    def publish(amount: int = 1) -> list[str]:
        for _ in range(amount):
            new_order(upto="CONFIRMED")
        sqs = FakeSqs()
        worker = Worker(repository, provider, settings, SqsTransport("https://sqs.test/q", sqs))
        assert worker.publish() == amount
        return sqs.bodies

    return publish


def live_jobs(repository) -> dict[str, int]:
    with repository.session() as session:
        query = select(IntegrationJob.status, func.count()).where(
            IntegrationJob.synthetic.is_(False)
        )
        return dict(session.execute(query.group_by(IntegrationJob.status)).all())


def test_publisher_only_sends_and_message_has_no_personal_data(repository, published):
    body = json.loads(published()[0])
    assert body["v"] == 1 and "customer" not in json.dumps(body).lower()
    assert live_jobs(repository) == {}  # quem cria o job é o consumidor
    with repository.session() as session:
        query = select(func.count()).where(OutboxEvent.published_at.is_(None))
        assert session.scalar(query) == 0


def test_batch_reports_only_the_messages_that_failed(
    repository, settings, provider, sap, published
):
    good, unlucky = published(2)
    sap.faults.append(Fault(status=503, count=1))
    broken = json.dumps({**json.loads(good), "v": 99})
    reply = asyncio.run(consume(batch(unlucky, good, broken, "{"), repository, provider, settings))
    assert [f["itemIdentifier"] for f in reply["batchItemFailures"]] == ["m0", "m2", "m3"]
    assert live_jobs(repository) == {"SUCCEEDED": 1, "RETRY": 1}
    assert len(sap.commands) == 1


def test_redelivery_and_duplicates_have_one_effect(repository, settings, provider, sap, published):
    (body,) = published()
    first = asyncio.run(consume(batch(body, body), repository, provider, settings))
    again = asyncio.run(consume(batch(body), repository, provider, settings))
    assert first == again == {"batchItemFailures": []}
    assert live_jobs(repository) == {"SUCCEEDED": 1} and len(sap.commands) == 1


def test_early_redelivery_waits_and_exhausted_job_leaves_the_queue(
    repository, settings, provider, sap, published
):
    (body,) = published()
    limited = settings.model_copy(update={"worker_max_attempts": 2})
    sap.faults.append(Fault(status=503, count=10))
    failed = {"batchItemFailures": [{"itemIdentifier": "m0"}]}
    assert asyncio.run(consume(batch(body), repository, provider, limited)) == failed
    # Entregue de novo antes da hora: não chama o SAP e continua na fila.
    assert asyncio.run(consume(batch(body), repository, provider, limited)) == failed
    assert sap.faults[0].count == 9
    with repository.session() as session, session.begin():
        session.execute(update(IntegrationJob).values(next_attempt_at=func.now()))
    # Esgotou: fica morto no banco, visível no portal, e sai do SQS sem laço infinito.
    assert asyncio.run(consume(batch(body), repository, provider, limited)) == {
        "batchItemFailures": []
    }
    assert live_jobs(repository) == {"DEAD": 1}
