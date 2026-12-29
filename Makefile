.PHONY: up-observability alerts-test drills contract retention quality-hub install test lint openapi web-install web-check e2e quality up down logs reset validate-workflows

install:
	python -m pip install -e ".[dev]"

# Sem TEST_DATABASE_URL, os testes de integração são pulados. Com REQUIRE_POSTGRES=1, falham.
test:
	python -m pytest

lint:
	python -m ruff check .
	python -m mypy

openapi:
	PYTHONPATH=src:. python scripts/export_openapi.py

web-install:
	cd apps/dealer-web && npm ci

web-check:
	cd apps/dealer-web && npm run typecheck && npm test && npm run build

# Exige a stack no ar (make up).
e2e:
	cd apps/dealer-web && npm run e2e

quality:
	python scripts/quality_report.py

up:
	docker compose up --build -d --wait flowguard-api worker

# Soma coletor, Jaeger, Prometheus, Alertmanager e Grafana (http://localhost:3000).
up-observability:
	OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318 docker compose --profile observability up --build -d --wait

alerts-test:
	docker run --rm -v "$(CURDIR)/observability:/o:ro" --entrypoint promtool prom/prometheus:v3.5.5 test rules /o/alerts_test.yml

# Derruba e religa contêineres da stack local.
drills:
	python scripts/failure_drills.py
	python scripts/observability_drill.py

# Confere no SAP simulado os campos que as regras leem. Para a sandbox: docs/plans/sap-sandbox-e-real.md
contract:
	PYTHONPATH=src python scripts/sap_contract_check.py

# Só conta. Para apagar de verdade, ver RB-009.
retention:
	docker compose run --rm seed python -m flowguard.dealerops.retention

# QUALITYFABRIC=../QualityFabric make quality-hub
quality-hub:
	python scripts/quality_hub.py --qualityfabric "$(QUALITYFABRIC)"

down:
	docker compose --profile observability --profile chaos down

logs:
	docker compose logs -f flowguard-api worker sap-mock

# Apaga só os dados do DealerOps e recria a mesma carga.
reset:
	docker compose run --rm seed python -m flowguard.dealerops.seed --reset

validate-workflows:
	python scripts/validate_workflows.py
