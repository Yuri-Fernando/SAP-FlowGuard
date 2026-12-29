from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi import FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from apps.api import v1
from apps.api.http import CurrentUser, LegacyReader, install
from flowguard import __version__, migrate, telemetry, tenancy
from flowguard.config import Settings, get_settings
from flowguard.dealerops.metrics import workers
from flowguard.domain.models import ApprovalDecision, ApprovalState
from flowguard.errors import NotFound, UpstreamFailed
from flowguard.persistence import Repository
from flowguard.providers import SapProvider, create_provider
from flowguard.providers.base import SapProviderError
from flowguard.ratelimit import RateLimiter
from flowguard.rules import RulesEngine
from flowguard.security import DemoIssuer, TokenVerifier
from flowguard.services import ApprovalService, MonitorService, WritebackService
from flowguard.tables import Incident, IntegrationJob, OutboxEvent

log = logging.getLogger("flowguard.api")


class CommandRequest(BaseModel):
    exception_id: UUID
    action: str = Field(max_length=80)
    resource_id: str = Field(min_length=1, max_length=80)
    payload: dict[str, Any] = Field(default_factory=dict)
    etag: str = Field(min_length=1, max_length=200)


class DecisionRequest(BaseModel):
    decision: ApprovalDecision
    reason: str | None = Field(None, max_length=500)


class WritebackRequest(CommandRequest):
    idempotency_key: str = Field(min_length=8, max_length=160)
    approval_id: UUID | None = None


def create_app(settings: Settings | None = None, provider: SapProvider | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if settings.database_auto_migrate:
            migrate.upgrade(settings.database_url)
        else:
            migrate.require_current(settings.database_url)
        repository = Repository(settings.database_url)
        sap = provider or create_provider(settings, repository.record_call)
        app.state.repository = repository
        app.state.provider = sap
        app.state.monitor = MonitorService(sap, RulesEngine(), repository)
        app.state.approvals = ApprovalService(repository, settings)
        app.state.writeback = WritebackService(sap, repository, settings)
        app.state.limiter = RateLimiter(settings.rate_limit_per_minute, settings.redis_url)
        exporting = telemetry.setup("flowguard-api", settings.otel_exporter_otlp_endpoint)
        yield
        await app.state.limiter.close()
        await sap.close()
        repository.engine.dispose()
        if exporting:
            telemetry.shutdown()

    app = FastAPI(
        title="SAP FlowGuard API",
        version=__version__,
        description="DealerOps e torre de controle FI/SD/MM sobre SAP simulado. Dados sintéticos.",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.demo = DemoIssuer(settings.auth_audience) if settings.demo_auth else None
    app.state.verifier = TokenVerifier(
        audience=settings.auth_audience,
        issuer=settings.auth_issuer,
        jwks_url=settings.auth_jwks_url,
        demo=app.state.demo,
    )
    install(app)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[o.strip() for o in settings.cors_origins.split(",")],
            allow_methods=["GET", "POST"],
            allow_headers=["authorization", "content-type", "idempotency-key", "x-correlation-id"],
        )
    app.include_router(v1.router)
    _legacy_routes(app)
    return app


def _legacy_routes(app: FastAPI) -> None:
    """Rotas da v0.1, mantidas para o n8n e o painel antigo (ver docs/api-v01-migration.md)."""

    @app.get("/", tags=["legacy"])
    def root():
        return {
            "name": "SAP FlowGuard",
            "docs": "/docs",
            "safety": "SAP writes are disabled by default",
        }

    @app.get("/health", tags=["legacy"])
    async def health():
        provider_ok = await app.state.provider.health_check()
        return {
            "status": "ok" if provider_ok else "degraded",
            "sap_mode": app.state.settings.sap_mode,
            "provider_healthy": provider_ok,
            "sap_write_enabled": app.state.settings.enable_sap_write,
        }

    @app.get("/metrics", include_in_schema=False)
    def metrics():
        """Responde mesmo sem banco: é quando o alerta mais precisa da leitura."""
        try:
            _read_gauges(app)
            up = True
        except OperationalError:
            up = False
        body = app.state.metrics.render(database_up=up)
        return Response(body, media_type="text/plain; version=0.0.4")

    def _read_gauges(app: FastAPI) -> None:
        found = app.state.metrics
        # Contagens da rede inteira, sem rótulo de concessionária.
        with tenancy.scoped(None), app.state.repository.session() as session:
            jobs = dict(
                session.execute(
                    select(IntegrationJob.status, func.count()).group_by(IntegrationJob.status)
                ).all()
            )
            for status in ("PENDING", "IN_PROGRESS", "RETRY", "UNKNOWN", "SUCCEEDED", "DEAD"):
                found.jobs.labels(status).set(jobs.get(status, 0))
            found.outbox.set(
                session.scalar(
                    select(func.count())
                    .select_from(OutboxEvent)
                    .where(OutboxEvent.published_at.is_(None))  # fmt: skip
                )
            )
            open_now = dict(
                session.execute(
                    select(Incident.severity, func.count())
                    .where(Incident.status != "RESOLVED")
                    .group_by(Incident.severity)
                ).all()
            )
            beats = workers(session)
        for severity in ("LOW", "MEDIUM", "HIGH", "CRITICAL"):
            found.incidents.labels(severity).set(open_now.get(severity, 0))
        found.circuit.set(beats["circuit"] == "open")
        found.workers.set(beats["alive"])

    @app.get("/capabilities", tags=["legacy"])
    async def capabilities(_: LegacyReader):
        return await app.state.provider.discover_capabilities()

    @app.post("/runs/{workflow}", tags=["legacy"])
    async def run_monitor(workflow: str, request: Request, _: LegacyReader):
        if workflow.lower() not in {"o2c", "p2p", "fi"}:
            raise NotFound("Workflow must be o2c, p2p or fi")
        try:
            return await app.state.monitor.run(workflow, UUID(request.state.correlation_id))
        except SapProviderError as error:
            log.warning("monitor failed request_id=%s", request.state.request_id, exc_info=True)
            raise UpstreamFailed("SAP provider failed; see the server log") from error

    @app.get("/exceptions", tags=["legacy"])
    def exceptions(_: LegacyReader):
        return app.state.repository.list_exceptions()

    @app.get("/approvals", tags=["legacy"])
    def approvals(_: LegacyReader, state: ApprovalState | None = Query(None)):
        return app.state.repository.list_approvals(state)

    # As três rotas abaixo servem também a /api/v1: são o mesmo comando protegido.
    @app.post("/approvals", status_code=201, tags=["legacy"])
    @app.post("/api/v1/approvals", status_code=201, tags=["writeback"])
    def request_approval(body: CommandRequest, request: Request, user: CurrentUser):
        return app.state.approvals.request(user, request.state.correlation_id, **body.model_dump())

    @app.post("/approvals/{approval_id}/decision", tags=["legacy"])
    @app.post("/api/v1/approvals/{approval_id}/decision", tags=["writeback"])
    def decide_approval(
        approval_id: UUID, body: DecisionRequest, request: Request, user: CurrentUser
    ):
        return app.state.approvals.decide(
            user, approval_id, body.decision, body.reason, request.state.correlation_id
        )

    @app.post("/writebacks", tags=["legacy"])
    @app.post("/api/v1/writebacks/mock", tags=["writeback"])
    async def writeback(body: WritebackRequest, request: Request, user: CurrentUser):
        return await app.state.writeback.execute(
            user, **body.model_dump(), correlation_id=request.state.correlation_id
        )

    @app.post("/api/v1/writebacks/{idempotency_key}/reconcile", tags=["writeback"])
    async def reconcile(
        idempotency_key: str, request: Request, user: CurrentUser, dealer_id: UUID | None = None
    ):
        return await app.state.writeback.reconcile(
            user, str(dealer_id) if dealer_id else None, idempotency_key,
            request.state.correlation_id,
        )  # fmt: skip


def _portal(app: FastAPI) -> None:
    """Serve o build do portal, se existir. Em desenvolvimento, o Vite faz esse papel."""
    folder = Path(__file__).parents[1] / "dealer-web" / "dist"
    if folder.is_dir():
        from fastapi.staticfiles import StaticFiles

        app.mount("/portal", StaticFiles(directory=folder, html=True), name="portal")


app = create_app()
_portal(app)
