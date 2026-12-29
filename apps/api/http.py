"""Bordas HTTP: contexto da requisição, limites, métricas, erros RFC 9457 e autenticação."""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from opentelemetry.trace import SpanKind
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from starlette.exceptions import HTTPException

from flowguard import telemetry
from flowguard.errors import FlowGuardError, Unauthenticated
from flowguard.persistence import connection_lost
from flowguard.security import Principal

log = logging.getLogger("flowguard.api")
TITLES = {
    400: "Bad request",
    401: "Authentication required",
    403: "Forbidden",
    404: "Not found",
    405: "Method not allowed",
    409: "Conflict",
    412: "Precondition failed",
    413: "Payload too large",
    422: "Invalid request",
    429: "Too many requests",
    500: "Internal error",
    502: "Upstream failed",
    503: "Unavailable",
    504: "Outcome unknown",
}


class Metrics:
    """Um registro por aplicação. Rótulos são rota e código; nunca tenant, usuário ou documento."""

    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        # O que vem do banco fica separado: sem banco, essas séries somem em vez de mentir.
        self.stored = CollectorRegistry()
        self.database = Gauge(
            "flowguard_database_up", "1 = banco respondeu nesta leitura", registry=self.registry
        )
        self.requests = Counter(
            "flowguard_http_requests_total", "Requisições", ["method", "route", "status"],
            registry=self.registry,
        )  # fmt: skip
        self.latency = Histogram(
            "flowguard_http_request_seconds", "Latência", ["method", "route"],
            buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10), registry=self.registry,
        )  # fmt: skip
        self.jobs = Gauge(
            "flowguard_jobs", "Jobs de integração por estado", ["status"], registry=self.stored
        )
        self.outbox = Gauge(
            "flowguard_outbox_pending", "Eventos ainda não publicados", registry=self.stored
        )
        self.incidents = Gauge(
            "flowguard_incidents_open", "Incidentes não resolvidos", ["severity"],
            registry=self.stored,
        )  # fmt: skip
        self.circuit = Gauge(
            "flowguard_sap_circuit_open",
            "1 = circuito do SAP aberto em algum worker",
            registry=self.stored,
        )
        self.workers = Gauge(
            "flowguard_workers_alive", "Workers vistos nos últimos 30 s", registry=self.stored
        )

    def render(self, *, database_up: bool) -> bytes:
        self.database.set(database_up)
        body = generate_latest(self.registry)
        return body + generate_latest(self.stored) if database_up else body


def problem(request: Request, status: int, code: str, detail: str, **extra) -> JSONResponse:
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else {}
    if status == 429:
        headers["Retry-After"] = "60"
    if code == "database-unavailable":
        headers["Retry-After"] = "5"
    body = {
        "type": f"urn:flowguard:problem:{code}", "title": TITLES.get(status, "Error"),
        "status": status, "detail": detail, "instance": request.url.path,
        "request_id": getattr(request.state, "request_id", None), **extra,
    }  # fmt: skip
    return JSONResponse(body, status, headers, media_type="application/problem+json")


def install(app: FastAPI) -> None:
    app.state.metrics = Metrics()
    hits: dict[tuple[str, int], int] = defaultdict(int)

    def over_limit(request: Request) -> bool:
        """Janela fixa por minuto, em memória: vale por processo, não para um cluster."""
        minute = int(time.time() // 60)
        client = request.client.host if request.client else "?"
        for key in [k for k in hits if k[1] < minute]:
            del hits[key]
        hits[(client, minute)] += 1
        return hits[(client, minute)] > app.state.settings.rate_limit_per_minute

    @app.middleware("http")
    async def context(request: Request, call_next):
        started = time.perf_counter()
        request.state.request_id = str(uuid4())
        raw = request.headers.get("x-correlation-id", "")
        try:
            request.state.correlation_id = str(UUID(raw))
        except ValueError:
            request.state.correlation_id = str(uuid4())
        settings = app.state.settings
        response: Response
        parent = request.headers.get("traceparent")
        with telemetry.span(f"HTTP {request.method}", SpanKind.SERVER, parent=parent) as span:
            trace = telemetry.current()
            if over_limit(request) and not request.url.path.endswith(
                ("/health", "/live", "/metrics")
            ):
                response = problem(
                    request, 429, "rate-limited", "Too many requests from this client"
                )
            elif await _too_big(request, settings.max_request_bytes):
                response = problem(
                    request, 413, "payload-too-large",
                    f"Limit is {settings.max_request_bytes} bytes",
                )  # fmt: skip
            else:
                try:
                    response = await call_next(request)
                except Exception:
                    log.exception("unhandled error request_id=%s", request.state.request_id)
                    response = problem(request, 500, "internal-error", "Unexpected error")
            route = getattr(request.scope.get("route"), "path", "unmatched")
            # A rota só é conhecida depois; o caminho real teria identificadores.
            span.update_name(f"{request.method} {route}")
            span.set_attribute("http.route", route)
            span.set_attribute("http.response.status_code", response.status_code)
        elapsed = time.perf_counter() - started
        app.state.metrics.requests.labels(request.method, route, response.status_code).inc()
        app.state.metrics.latency.labels(request.method, route).observe(elapsed)
        response.headers["x-request-id"] = request.state.request_id
        response.headers["x-correlation-id"] = request.state.correlation_id
        response.headers["traceparent"] = trace
        response.headers["x-content-type-options"] = "nosniff"
        response.headers.setdefault("cache-control", "no-store")
        return response

    @app.exception_handler(FlowGuardError)
    async def known(request: Request, error: FlowGuardError):
        return problem(request, error.status, error.code, error.message, **error.extra)

    @app.exception_handler(OperationalError)
    async def database(request: Request, error: OperationalError):
        if not connection_lost(error):
            raise error  # consulta com defeito: 500, sem sugerir nova tentativa
        log.warning("database unavailable request_id=%s", request.state.request_id)
        return problem(request, 503, "database-unavailable", "Database is unavailable; try again")

    @app.exception_handler(PoolTimeout)
    async def saturated(request: Request, _error: PoolTimeout):
        log.warning("connection pool exhausted request_id=%s", request.state.request_id)
        return problem(request, 503, "database-unavailable", "Database is busy; try again")

    @app.exception_handler(HTTPException)
    async def http(request: Request, error: HTTPException):
        return problem(request, error.status_code, "http-error", str(error.detail))

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, error: RequestValidationError):
        # Sem o valor enviado: pode conter dado pessoal ou segredo.
        fields = [
            {"field": ".".join(map(str, item["loc"])), "message": item["msg"]}
            for item in error.errors()[:20]
        ]
        return problem(request, 422, "invalid", "Request validation failed", errors=fields)


async def _too_big(request: Request, limit: int) -> bool:
    """Confere o cabeçalho e o corpo real: ``Content-Length`` pode faltar ou mentir."""
    if request.method not in {"POST", "PUT", "PATCH"}:
        return False
    declared = request.headers.get("content-length", "0")
    if not declared.isdigit() or int(declared) > limit:
        return True
    size, chunks = 0, []
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            return True
        chunks.append(chunk)
    request._body = b"".join(chunks)  # devolve o corpo já lido ao FastAPI
    return False


def current(request: Request, authorization: Annotated[str | None, Header()] = None) -> Principal:
    subject = request.app.state.verifier.subject(authorization)
    principal = request.app.state.repository.principal(subject)
    if principal is None:
        raise Unauthenticated("User is not registered or is inactive")
    return principal


def legacy_reader(
    request: Request, authorization: Annotated[str | None, Header()] = None
) -> Principal | None:
    """Leituras e ``/runs`` da v0.1: anônimas só com LEGACY_ANONYMOUS_ACCESS (local/ci)."""
    if authorization is None and request.app.state.settings.legacy_anonymous_access:
        return None
    principal = current(request, authorization)
    principal.require("read", None)
    return principal


CurrentUser = Annotated[Principal, Depends(current)]
LegacyReader = Annotated[Principal | None, Depends(legacy_reader)]
IdempotencyKey = Annotated[
    str, Header(alias="Idempotency-Key", min_length=8, max_length=160, pattern=r"^[\w.:-]+$")
]
