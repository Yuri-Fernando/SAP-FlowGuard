<#
.SYNOPSIS
Sobe a stack local do zero e confere se ela responde.
.EXAMPLE
./scripts/bootstrap.ps1
.EXAMPLE
./scripts/bootstrap.ps1 -Observability
#>
param([switch]$Observability)
$ErrorActionPreference = 'Stop'

function Stop-Setup([string]$Message) { [Console]::Error.WriteLine($Message); exit 1 }

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { Stop-Setup 'Instale o Docker com Compose v2.' }
docker info *> $null
if ($LASTEXITCODE) { Stop-Setup 'O Docker está instalado, mas não está rodando.' }

$before = $env:OTEL_EXPORTER_OTLP_ENDPOINT, $env:COMPOSE_PROFILES
Push-Location (Split-Path $PSScriptRoot)
try {
    $services = @('flowguard-api', 'worker')
    if ($Observability) {
        $env:OTEL_EXPORTER_OTLP_ENDPOINT = 'http://otel-collector:4318'
        $env:COMPOSE_PROFILES = 'observability'
        $services += 'otel-collector', 'jaeger', 'prometheus', 'alertmanager', 'alert-sink', 'grafana'
    }
    docker compose up --build -d --wait @services
    if ($LASTEXITCODE) {
        Stop-Setup 'Não subiu. Porta ocupada? Defina API_PORT, POSTGRES_PORT, REDIS_PORT ou SAP_MOCK_PORT.'
    }
    $address = docker compose port flowguard-api 8000
    Invoke-RestMethod "http://$address/api/v1/health/ready" | Out-Null
    "Portal: http://$address/portal/ (entre como admin, sem senha)"
    if ($Observability) { "Grafana: http://$(docker compose port grafana 3000)" }
    'Para encerrar e apagar os dados: docker compose --profile observability down -v'
}
finally {
    $env:OTEL_EXPORTER_OTLP_ENDPOINT, $env:COMPOSE_PROFILES = $before
    Pop-Location
}
