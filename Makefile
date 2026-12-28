.PHONY: install test lint openapi web-install web-check e2e quality up down logs reset validate-workflows

install:
	python -m pip install -e ".[dev]"

# Sem TEST_DATABASE_URL, os testes de integração são pulados. Com REQUIRE_POSTGRES=1, falham.
test:
	python -m pytest

lint:
	python -m ruff check .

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

down:
	docker compose down

logs:
	docker compose logs -f flowguard-api worker sap-mock

# Apaga só os dados do DealerOps e recria a mesma carga.
reset:
	docker compose run --rm seed python -m flowguard.dealerops.seed --reset

validate-workflows:
	python scripts/validate_workflows.py
