"""Erros de negócio com código estável e mensagem segura para o cliente.

A mensagem de um ``FlowGuardError`` é escrita por nós e pode sair na resposta HTTP.
Qualquer outra exceção vira "internal-error" sem detalhe (ver ``apps/api/problems.py``).
"""

from __future__ import annotations

from typing import Any


class FlowGuardError(Exception):
    status = 400
    code = "bad-request"

    def __init__(self, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.message = message
        self.extra = extra


class Unauthenticated(FlowGuardError):
    status, code = 401, "unauthenticated"


class Forbidden(FlowGuardError):
    status, code = 403, "forbidden"


class NotFound(FlowGuardError):
    """Também usado para recurso de outro tenant: não revelar que ele existe."""

    status, code = 404, "not-found"


class Conflict(FlowGuardError):
    status, code = 409, "conflict"


class IdempotencyConflict(Conflict):
    code = "idempotency-conflict"


class InvalidTransition(Conflict):
    code = "invalid-transition"


class PreconditionFailed(FlowGuardError):
    status, code = 412, "etag-mismatch"


class Invalid(FlowGuardError):
    status, code = 422, "invalid"


class UpstreamFailed(FlowGuardError):
    status, code = 502, "upstream-failed"


class Unavailable(FlowGuardError):
    status, code = 503, "unavailable"


class OutcomeUnknown(FlowGuardError):
    """O SAP pode ter ou não executado o comando. Nunca afirmar sucesso nem falha."""

    status, code = 504, "outcome-unknown"
