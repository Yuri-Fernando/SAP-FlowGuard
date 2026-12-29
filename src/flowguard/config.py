from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    app_name: str = "SAP FlowGuard"
    sap_mode: Literal["mock", "sandbox", "hybrid", "live"] = "mock"
    sap_mock_base_url: str = "http://localhost:8080"
    sap_sandbox_base_url: str = "https://sandbox.api.sap.com/s4hanacloud"
    sap_api_key: SecretStr | None = None
    sap_live_base_url: str | None = None
    sap_read_username: str | None = None
    sap_read_password: SecretStr | None = None
    sap_write_username: str | None = None
    sap_write_password: SecretStr | None = None

    enable_sap_write: bool = False
    require_human_approval: bool = True
    allow_fi_posting: bool = False
    allow_billing_cancel: bool = False
    allow_invoice_release: bool = False

    database_url: str = "sqlite:///./flowguard.db"
    # Optional: shares the request limit between replicas. Without it, each process counts alone.
    redis_url: str | None = None
    demo_scenario: str = "billing_without_fi"
    request_timeout_seconds: float = 15.0
    log_level: str = "INFO"

    environment: Literal["local", "ci", "production"] = "production"
    database_auto_migrate: bool = False
    # Identity: any OIDC provider that publishes a JWKS. Without it, every token is refused.
    auth_issuer: str = "https://issuer.invalid/"
    auth_audience: str = "sap-flowguard"
    auth_jwks_url: str | None = None
    # Demo identity: in-memory key and synthetic personas. Refused outside "local" and "ci".
    demo_auth: bool = False
    # Keeps the v0.1 unauthenticated reads and /runs for local n8n. Never covers approvals/writes.
    legacy_anonymous_access: bool = False

    approval_ttl_hours: int = 24
    idempotency_ttl_hours: int = 24
    idempotency_lease_seconds: int = 120
    max_request_bytes: int = 256_000
    rate_limit_per_minute: int = 600
    cors_origins: str = ""
    # Com espera dobrada a cada falha, 8 tentativas cobrem perto de 3 minutos de SAP fora.
    worker_max_attempts: int = 8
    worker_lease_seconds: int = 60
    # Optional: publish the outbox to SQS instead of the local queue. Needs the "aws" extra.
    sqs_queue_url: str | None = None
    quality_report_path: str = "docs/evidence/quality.json"
    # Tracing: OTLP/HTTP collector, e.g. http://otel-collector:4318. Empty = nothing is exported.
    otel_exporter_otlp_endpoint: str | None = None

    @model_validator(mode="after")
    def refuse_demo_shortcuts_in_production(self) -> "Settings":
        if self.environment == "production" and (self.demo_auth or self.legacy_anonymous_access):
            raise ValueError(
                "DEMO_AUTH and LEGACY_ANONYMOUS_ACCESS require ENVIRONMENT=local or ci"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
