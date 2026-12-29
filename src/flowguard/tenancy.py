"""Escopo de concessionárias levado até o PostgreSQL (Row-Level Security).

A aplicação continua filtrando cada consulta. Esta é a segunda barreira: dentro de uma requisição
HTTP, toda transação roda no papel ``flowguard_app``, que só enxerga as linhas do escopo. Uma rota
que esqueça o filtro devolve menos linhas, nunca as de outra concessionária.

O escopo é um texto: ``*`` (rede inteira), ids separados por vírgula, ou vazio (nada). ``None``
significa processo interno (worker, carga, migração): vale o papel da própria conexão, sem limite.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from sqlalchemy import Connection, event, text
from sqlalchemy.orm import Session, SessionTransaction

ROLE = "flowguard_app"


@dataclass
class Scope:
    """Mutável de propósito: a dependência que lê o token roda em outra cópia do contexto."""

    dealers: str | None


_NONE = Scope(None)
_current: ContextVar[Scope] = ContextVar("flowguard_scope", default=_NONE)


@contextmanager
def scoped(dealers: str | None) -> Iterator[Scope]:
    found = Scope(dealers)
    token = _current.set(found)
    try:
        yield found
    finally:
        _current.reset(token)


def narrow_to(dealers: str) -> None:
    """Define o escopo da requisição em curso. Fora de uma requisição, não faz nada."""
    found = _current.get()
    if found is not _NONE:
        found.dealers = dealers


class ScopedSession(Session):
    """Sessão que aplica o escopo ao abrir cada transação. O efeito termina com ela."""


@event.listens_for(ScopedSession, "after_begin")
def _apply(_session: Session, transaction: SessionTransaction, connection: Connection) -> None:
    dealers = _current.get().dealers
    if dealers is None or transaction.nested or connection.dialect.name != "postgresql":
        return
    # O search_path padrão começa por "$user", que muda junto com o papel. Fixá-lo antes mantém as
    # tabelas visíveis quando elas moram num schema com o nome do dono, como no Compose.
    connection.execute(
        text(
            "SELECT set_config('search_path', quote_ident(current_schema()), true), "
            "set_config('flowguard.scope', :scope, true), set_config('role', :role, true)"
        ),
        {"scope": dealers, "role": ROLE},
    )
