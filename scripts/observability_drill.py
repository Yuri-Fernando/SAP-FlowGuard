"""Ensaio de observabilidade: provoca falhas e mede até o alerta ser entregue e encerrado.

    export OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
    docker compose --profile observability up --build -d --wait
    python scripts/observability_drill.py    # grava docs/evidence/observability_drill.json

Também confere no Jaeger que um pedido vira um trace só, da API ao SAP. Leva cerca de 6 minutos,
quase todos esperando o tempo mínimo que cada alerta exige. Só para ambiente local descartável.
"""

from __future__ import annotations

import argparse
import json
import secrets
import subprocess
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import httpx
from failure_drills import Drill, Stack

TARGET = Path(__file__).parents[1] / "docs" / "evidence" / "observability_drill.json"


class Watch:
    """O que chegou ao receptor. Consultar o Prometheus só provaria que a regra disparou."""

    def __init__(self, sink: str, prometheus: str) -> None:
        self.sink = httpx.Client(base_url=sink, timeout=10)
        self.prometheus = httpx.Client(base_url=prometheus, timeout=10)

    def quiet(self, name: str) -> bool:
        """Nem disparando nem a caminho. O Alertmanager não reenvia um alerta que já está ativo."""
        active = self.prometheus.get("/api/v1/alerts").json()["data"]["alerts"]
        if any(a["labels"]["alertname"] == name for a in active):
            return False
        seen = [r["status"] for r in self.sink.get("/alerts").json() if r["alertname"] == name]
        return not seen or seen[-1] == "resolved"

    def seen(self, name: str, status: str, after: datetime) -> bool:
        return any(
            row["alertname"] == name
            and row["status"] == status
            and datetime.fromisoformat(row["received_at"]) >= after
            for row in self.sink.get("/alerts").json()
        )


def alert(
    watch: Watch, name: str, cause: str, alertname: str, *, break_it: Callable, fix_it: Callable
) -> dict:
    before = Drill(name)
    before.until(f"{alertname} sem disparo anterior ativo", lambda: watch.quiet(alertname), 180)
    drill, started = Drill(name), datetime.now(timezone.utc)
    try:
        break_it()
        drill.note(cause)
        drill.until(f"{alertname} entregue ao receptor",
                    lambda: watch.seen(alertname, "firing", started), limit=240)  # fmt: skip
    finally:
        fix_it()
    drill.note("Causa removida")
    drill.until("Aviso de resolvido entregue",
                lambda: watch.seen(alertname, "resolved", started), limit=240)  # fmt: skip
    fired, resolved = drill.events[1]["t_seconds"], drill.events[3]["t_seconds"]
    return drill.result(
        delivered=True,
        resolved=True,
        seconds_to_deliver=round(fired - drill.events[0]["t_seconds"], 1),
        seconds_to_resolve=round(resolved - drill.events[2]["t_seconds"], 1),
    )


def one_trace(stack: Stack, jaeger: str) -> dict:
    drill = Drill("Um pedido, um trace")
    trace = secrets.token_hex(16)
    order = stack.draft_order()
    headers = {
        "idempotency-key": str(uuid4()),
        "traceparent": f"00-{trace}-{secrets.token_hex(8)}-01",
    }
    stack.api.post(f"/api/v1/orders/{order}/confirm", headers=headers).raise_for_status()
    drill.note("Pedido confirmado com um traceparent escolhido pelo ensaio")
    found: dict = {}

    def complete() -> bool:
        answer = httpx.get(f"{jaeger}/api/traces/{trace}", timeout=10)
        if answer.status_code != 200 or not answer.json().get("data"):
            return False
        data = answer.json()["data"][0]
        names = {key: p["serviceName"] for key, p in data["processes"].items()}
        found["spans"] = sorted(
            f"{names[s['processID']]}: {s['operationName']}" for s in data["spans"]
        )
        found["tags"] = {t["key"] for s in data["spans"] for t in s["tags"]}
        # API e worker exportam em lotes separados: o do worker pode chegar primeiro.
        return any("SAP POST" in s for s in found["spans"]) and "flowguard-api" in names.values()

    drill.until("Trace completo no Jaeger", complete, limit=60)
    services = {s.split(":")[0] for s in found["spans"]}
    return drill.result(
        api_and_worker_in_the_same_trace=services == {"flowguard-api", "flowguard-worker"},
        no_tenant_or_document_in_tags=not any(
            word in tag for tag in found["tags"] for word in ("dealer", "customer", "order_id")
        ),
        spans=found["spans"],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default="sap-flowguard")
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--sap", default="http://127.0.0.1:8080")
    parser.add_argument("--sink", default="http://127.0.0.1:9095")
    parser.add_argument("--prometheus", default="http://127.0.0.1:9090")
    parser.add_argument("--jaeger", default="http://127.0.0.1:16686")
    arguments = parser.parse_args()
    stack = Stack(arguments.project, arguments.api, arguments.sap)
    watch = Watch(arguments.sink, arguments.prometheus)

    def sap_down() -> None:
        fault = {"status": 503, "count": 10_000}
        stack.sap.post("/mock/faults", json=fault).raise_for_status()
        for _ in range(6):
            stack.confirmed_order()

    def database_back() -> None:
        stack.container("start", "postgres")
        ready = lambda: stack.api.get("/api/v1/health/ready").status_code == 200  # noqa: E731
        for _ in range(60):
            if ready():
                return
            time.sleep(1)

    steps: list[Callable[[], dict]] = [
        lambda: one_trace(stack, arguments.jaeger),
        lambda: alert(
            watch, "SAP fora", "SAP simulado responde 503 e 6 pedidos são confirmados",
            "FlowGuardSapCircuitOpen", break_it=sap_down,
            fix_it=lambda: stack.sap.delete("/mock/faults").raise_for_status(),
        ),
        lambda: alert(
            watch, "Worker parado", "Contêiner do worker morto", "FlowGuardNoWorker",
            break_it=lambda: stack.container("kill", "worker"),
            fix_it=lambda: stack.container("start", "worker"),
        ),
        lambda: alert(
            watch, "Banco parado", "Contêiner do PostgreSQL parado", "FlowGuardDatabaseDown",
            break_it=lambda: stack.container("stop", "postgres", "-t", "2"), fix_it=database_back,
        ),
    ]  # fmt: skip
    results = []
    for step in steps:
        results.append(step())
        print(results[-1]["name"], results[-1]["status"], results[-1]["checks"])
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=TARGET.parents[2]
    ).stdout.strip()
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "commit": commit,
        "environment": "docker compose local, SAP simulado, dados sintéticos",
        "drills": results,
    }
    body = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    TARGET.write_text(body, encoding="utf-8", newline="\n")
    if any(r["status"] != "PASS" for r in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
