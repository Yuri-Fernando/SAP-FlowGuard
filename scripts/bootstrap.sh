#!/usr/bin/env bash
# Sobe a stack local do zero e confere se ela responde.
#
#   ./scripts/bootstrap.sh                  núcleo
#   ./scripts/bootstrap.sh observability    soma Grafana, Prometheus, Alertmanager e Jaeger
set -euo pipefail
cd "$(dirname "$0")/.."

docker compose version >/dev/null 2>&1 || { echo "Instale o Docker com Compose v2." >&2; exit 1; }
docker info >/dev/null 2>&1 || { echo "O Docker está instalado, mas não está rodando." >&2; exit 1; }

services=(flowguard-api worker)
if [ "${1:-}" = observability ]; then
  export OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318 COMPOSE_PROFILES=observability
  services+=(otel-collector jaeger prometheus alertmanager alert-sink grafana)
elif [ -n "${1:-}" ]; then
  echo "Opção desconhecida: $1. Use observability ou nada." >&2; exit 2
fi

docker compose up --build -d --wait "${services[@]}" || {
  echo "Não subiu. Porta ocupada? Defina API_PORT, POSTGRES_PORT, REDIS_PORT ou SAP_MOCK_PORT." >&2
  exit 1
}

address=$(docker compose port flowguard-api 8000)
curl -fsS "http://$address/api/v1/health/ready" >/dev/null
echo "Portal: http://$address/portal/ (entre como admin, sem senha)"
[ "${1:-}" != observability ] || echo "Grafana: http://$(docker compose port grafana 3000)"
echo "Para encerrar e apagar os dados: docker compose --profile observability down -v"
