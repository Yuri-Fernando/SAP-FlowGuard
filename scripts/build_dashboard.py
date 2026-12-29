"""Gera o painel do Grafana: ``python scripts/build_dashboard.py``."""

from __future__ import annotations

import json
from pathlib import Path

TARGET = Path(__file__).parents[1] / "observability" / "grafana" / "dashboards" / "flowguard.json"
SOURCE = {"type": "prometheus", "uid": "prometheus"}
GOOD, WARNING, CRITICAL = "#0ca30c", "#fab219", "#d03b3b"


def query(expr: str, legend: str = "") -> dict:
    return {"expr": expr, "legendFormat": legend, "datasource": SOURCE}


def panel(kind: str, title: str, box: tuple[int, int, int, int], *targets: dict, **extra) -> dict:
    x, y, w, h = box
    defaults = {"unit": extra.pop("unit", "short"), **extra.pop("defaults", {})}
    return {
        "type": kind, "title": title, "datasource": SOURCE,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "targets": [{**t, "refId": chr(65 + n)} for n, t in enumerate(targets)],
        "fieldConfig": {"defaults": defaults, "overrides": []}, **extra,
    }  # fmt: skip


def state(title: str, x: int, expr: str, words: dict[str, tuple[str, str]]) -> dict:
    """Um estado: a palavra diz o que é, a cor só reforça. Sem dado também é uma resposta."""
    options = {
        value: {"text": text, "color": color, "index": n}
        for n, (value, (text, color)) in enumerate(words.items())
    }
    defaults = {"mappings": [{"type": "value", "options": options}], "noValue": "sem dado"}
    return panel("stat", title, (x, 0, 6, 4), query(expr), defaults=defaults,
                 options={"colorMode": "background", "graphMode": "none"})  # fmt: skip


def number(title: str, x: int, expr: str, unit: str = "short") -> dict:
    return panel("stat", title, (x, 4, 6, 4), query(expr), unit=unit,
                 defaults={"noValue": "sem dado", "color": {"mode": "fixed", "fixedColor": "text"}},
                 options={"colorMode": "none", "graphMode": "area"})  # fmt: skip


LATENCY = "histogram_quantile({q}, sum by (le) (rate(flowguard_http_request_seconds_bucket[1m])))"
PANELS = [
    state("Banco", 0, "flowguard_database_up", {"1": ("NO AR", GOOD), "0": ("FORA", CRITICAL)}),
    state("Circuito do SAP", 6, "flowguard_sap_circuit_open",
          {"0": ("FECHADO", GOOD), "1": ("ABERTO", CRITICAL)}),
    state("Worker", 12, "clamp_max(flowguard_workers_alive, 1)",
          {"1": ("VIVO", GOOD), "0": ("NENHUM", CRITICAL)}),
    state("Alertas", 18, 'clamp_max(count(ALERTS{alertstate="firing"}) or vector(0), 1)',
          {"0": ("NENHUM", GOOD), "1": ("DISPARANDO", WARNING)}),
    number("Requisições por segundo", 0, "sum(rate(flowguard_http_requests_total[1m]))", "reqps"),
    number("Erros do servidor", 6,
           '(sum(rate(flowguard_http_requests_total{status=~"5.."}[5m])) or vector(0))'
           " / sum(rate(flowguard_http_requests_total[5m]))", "percentunit"),
    number("Jobs esperando", 12,
           'sum(flowguard_jobs{status=~"PENDING|RETRY|UNKNOWN|IN_PROGRESS"})'),
    number("Eventos por publicar", 18, "flowguard_outbox_pending"),
    panel("timeseries", "Latência das requisições", (0, 8, 12, 8),
          query(LATENCY.format(q=0.5), "p50"), query(LATENCY.format(q=0.95), "p95"),
          query(LATENCY.format(q=0.99), "p99"), unit="s"),
    panel("timeseries", "Respostas por código", (12, 8, 12, 8),
          query("sum by (status) (rate(flowguard_http_requests_total[1m]))", "{{status}}"),
          unit="reqps"),
    panel("timeseries", "Fila de integração", (0, 16, 12, 8),
          query('flowguard_jobs{status!~"SUCCEEDED|DEAD"}', "{{status}}")),
    panel("timeseries", "Incidentes abertos por severidade", (12, 16, 12, 8),
          query("flowguard_incidents_open", "{{severity}}")),
    panel("state-timeline", "Circuito, worker e banco ao longo do tempo", (0, 24, 24, 6),
          query("flowguard_sap_circuit_open", "circuito aberto"),
          query("clamp_max(flowguard_workers_alive, 1)", "worker vivo"),
          query("flowguard_database_up", "banco no ar")),
]  # fmt: skip


def main() -> None:
    board = {
        "uid": "flowguard", "title": "SAP FlowGuard", "schemaVersion": 39, "editable": False,
        "time": {"from": "now-15m", "to": "now"}, "refresh": "5s", "panels": PANELS,
        "tags": ["flowguard"],
    }  # fmt: skip
    for number_, item in enumerate(PANELS, 1):
        item["id"] = number_
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(board, indent=1, ensure_ascii=False) + "\n"
    TARGET.write_text(body, encoding="utf-8", newline="\n")
    print(f"{TARGET.name}: {len(PANELS)} painéis")


if __name__ == "__main__":
    main()
