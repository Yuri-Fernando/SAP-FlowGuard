"""Limpeza de dados operacionais antigos.

    python -m flowguard.dealerops.retention [--days 30] [--apply]

Sem ``--apply``, só conta. Remove o que terminou e venceu. Fica sempre:

- pedido, fatura, incidente e auditoria, que são registro de negócio;
- job em DEAD e comando em UNKNOWN ou IN_PROGRESS, que ainda esperam decisão;
- dado sintético da carga de demonstração, que sustenta os painéis.
"""

from __future__ import annotations

import argparse
import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from flowguard.dealerops.clock import business_now
from flowguard.persistence import Repository, affected
from flowguard.tables import CommandRow, IntegrationJob, OutboxEvent, UpstreamCall

# O job é a memória que impede processar o mesmo evento duas vezes, e o SQS guarda uma mensagem por
# até 14 dias. Apagar antes disso faria uma entrega repetida parecer nova.
MINIMUM_DAYS = 15
# O painel de integração mostra até 90 dias de chamadas.
UPSTREAM_MINIMUM_DAYS = 90
BATCH = 1000
log = logging.getLogger("flowguard.retention")


def _expired(session: Session, days: int) -> dict[str, tuple[Any, Any, list[Any]]]:
    limit = datetime.now(timezone.utc) - timedelta(days=days)
    calls = business_now(session) - timedelta(days=max(days, UPSTREAM_MINIMUM_DAYS))
    return {
        "jobs": (
            IntegrationJob,
            IntegrationJob.id,
            [
                IntegrationJob.status == "SUCCEEDED",
                IntegrationJob.finished_at < limit,
                IntegrationJob.synthetic.is_(False),
            ],
        ),
        "outbox": (OutboxEvent, OutboxEvent.id, [OutboxEvent.published_at < limit]),
        "upstream_calls": (
            UpstreamCall,
            UpstreamCall.id,
            [UpstreamCall.at < calls, UpstreamCall.synthetic.is_(False)],
        ),
        "commands": (
            CommandRow,
            CommandRow.idempotency_key,
            [CommandRow.state.in_(("COMPLETED", "FAILED")), CommandRow.expires_at < limit],
        ),
    }


def purge(repository: Repository, days: int, *, apply: bool = False) -> dict[str, int]:
    """Conta ou remove, em lotes curtos para não segurar bloqueio enquanto o worker trabalha."""
    if days < MINIMUM_DAYS:
        raise ValueError(f"Retention must be at least {MINIMUM_DAYS} days")
    with repository.session() as session:
        rules = _expired(session, days)
        found = {
            name: session.scalar(select(func.count()).select_from(table).where(*where)) or 0
            for name, (table, _, where) in rules.items()
        }
    if not apply:
        return found
    removed = dict.fromkeys(rules, 0)
    for name, (table, column, where) in rules.items():
        while True:
            with repository.session() as session, session.begin():
                chosen = select(column).where(*where).limit(BATCH)
                # Repete a condição: a chave de idempotência só é única junto com a concessionária.
                deleted = affected(
                    session.execute(
                        delete(table)
                        .where(column.in_(chosen), *where)
                        .execution_options(synchronize_session=False)
                    )
                )
            removed[name] += deleted
            if deleted < BATCH:
                break
    if any(removed.values()):
        repository.audit(
            uuid4(), "RETENTION_APPLIED", "system",
            {"items": [f"{name}: {total}" for name, total in removed.items()]},
        )  # fmt: skip
    return removed


def main() -> None:
    from flowguard.config import get_settings

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--apply", action="store_true", help="remove; sem isto, só conta")
    arguments = parser.parse_args()
    repository = Repository(get_settings().database_url)
    found = purge(repository, arguments.days, apply=arguments.apply)
    print("removido:" if arguments.apply else "seria removido:", found)


if __name__ == "__main__":
    main()
