"""Relógio de negócio.

Os dados sintéticos terminam numa data fixa (âncora). Com uma carga ativa, "agora" é a âncora mais
o tempo decorrido desde a carga: o painel mostra o mesmo quadro em qualquer ano em que a demo rode,
e os pedidos criados ao vivo continuam a série. Sem carga, é o relógio real.

Token, lease e validade de chave usam sempre o relógio real, nunca este.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from flowguard.tables import Dataset


def business_now(session: Session) -> datetime:
    now = datetime.now(timezone.utc)
    offset = session.info.get("clock_offset")
    if offset is None:
        row = session.execute(select(Dataset.anchor_at, Dataset.loaded_at)).first()
        offset = session.info["clock_offset"] = row.anchor_at - row.loaded_at if row else now - now
    return now + offset
