"""Três ensaios de falha contra a stack do docker compose, com linha do tempo medida.

    WORKER_LEASE_SECONDS=10 docker compose up --build -d --wait flowguard-api worker
    python scripts/failure_drills.py            # grava docs/evidence/failure_drills.json

Derruba e religa contêineres do projeto compose informado. Só para ambiente local descartável.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import httpx

TARGET = Path(__file__).parents[1] / "docs" / "evidence" / "failure_drills.json"


class Stack:
    def __init__(self, project: str, api: str, sap: str) -> None:
        self.project = project
        self.api = httpx.Client(base_url=api, timeout=10)
        self.sap = httpx.Client(base_url=sap, timeout=10)
        token = self.api.post("/api/v1/demo/token", json={"subject": "admin"}).json()
        self.api.headers["authorization"] = f"Bearer {token['access_token']}"
        me = self.get("/me")
        self.dealer = me["dealers"][0]["id"]
        self.customer = self.get(f"/customers?dealer_id={self.dealer}")[0]["id"]
        stock = self.get(f"/stock?dealer_id={self.dealer}&limit=100")
        self.product = max((s for s in stock if s["active"]), key=lambda s: s["available"])

    def get(self, path: str):
        response = self.api.get(f"/api/v1{path}")
        response.raise_for_status()
        return response.json()

    def post(self, path: str, body: dict | None = None):
        headers = {"idempotency-key": str(uuid4())}
        response = self.api.post(f"/api/v1{path}", json=body, headers=headers)
        response.raise_for_status()
        return response.json()

    def container(self, action: str, service: str, *options: str) -> None:
        """Age no contêiner e espera o estado mudar: ligar um que ainda morre não faz nada."""
        name = f"{self.project}-{service}-1"
        subprocess.run(["docker", action, *options, name], check=True, capture_output=True)
        wanted, probe = action == "start", ["docker", "inspect", "-f", "{{.State.Running}}", name]
        for _ in range(60):
            state = subprocess.run(probe, check=True, capture_output=True, text=True).stdout.strip()
            if (state == "true") == wanted:
                return
            time.sleep(0.25)
        raise SystemExit(f"{name}: {action} não teve efeito")

    def draft_order(self) -> str:
        body = {
            "dealer_id": self.dealer,
            "customer_id": self.customer,
            "external_reference": f"DRILL-{uuid4().hex[:10]}",
            "currency": "BRL",
            "declared_total": self.product["price"],
            "items": [{"sku": self.product["sku"], "qty": 1}],
        }
        return self.post("/orders", body)["id"]

    def confirmed_order(self) -> str:
        order = self.draft_order()
        self.post(f"/orders/{order}/confirm")
        return order

    def jobs(self, orders: list[str]) -> list[dict]:
        return [job for order in orders for job in self.get(f"/orders/{order}")["jobs"]]

    def effects(self, order: str) -> dict[str, int]:
        """O que o SAP simulado viu do pedido. Mais de um efeito por evento é duplicidade."""
        reference = self.get(f"/orders/{order}")["external_reference"]
        return self.sap.get(f"/mock/order-effects/{reference}").json()


class Drill:
    def __init__(self, name: str) -> None:
        self.name, self.started, self.events = name, time.monotonic(), []

    def note(self, text: str) -> None:
        self.events.append({"t_seconds": round(time.monotonic() - self.started, 1), "event": text})
        print(f"  {self.events[-1]['t_seconds']:6.1f}s  {text}")

    def until(self, text: str, check: Callable[[], bool], limit: float = 90) -> None:
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if check():
                self.note(text)
                return
            time.sleep(0.5)
        raise SystemExit(f"{self.name}: não aconteceu em {limit} s: {text}")

    def result(self, **checks: object) -> dict:
        passed = all(v for v in checks.values() if isinstance(v, bool))
        return {"name": self.name, "status": "PASS" if passed else "FAIL", "checks": checks,
                "timeline": self.events}  # fmt: skip


def sap_down(stack: Stack) -> dict:
    drill = Drill("SAP responde 503")
    health = lambda: stack.get("/integrations/health")  # noqa: E731
    stack.sap.post("/mock/faults", json={"status": 503, "count": 10_000}).raise_for_status()
    drill.note("Injetado 503 em todo envio de pedido ao SAP")
    orders = [stack.confirmed_order() for _ in range(6)]
    drill.note("6 pedidos confirmados com o SAP fora: a API não depende dele")
    drill.until("Circuito do worker abre", lambda: health()["circuit"] == "open")
    synced = [j for j in stack.jobs(orders) if j["status"] == "SUCCEEDED"]
    incidents = stack.get(f"/incidents?dealer_id={stack.dealer}&limit=100")["items"]
    opened = any(i["title"].endswith("SAP_503") and i["status"] == "OPEN" for i in incidents)
    drill.note(
        f"{health()['queue']['integration_backlog']} jobs esperando, {len(synced)} concluídos"
    )
    stack.sap.delete("/mock/faults").raise_for_status()
    drill.note("Falha removida")
    drill.until("Todos os 6 pedidos concluídos sem ação humana",
                lambda: [j["status"] for j in stack.jobs(orders)] == ["SUCCEEDED"] * 6)  # fmt: skip
    drill.until("Circuito fechado", lambda: health()["circuit"] == "closed")
    return drill.result(
        no_false_success=not synced,
        incident_opened=opened,
        one_document_per_order=all(stack.effects(o)["effects"] == 1 for o in orders),
        attempts_per_job=[j["attempts"] for j in stack.jobs(orders)],
    )


def worker_killed(stack: Stack) -> dict:
    drill = Drill("Worker morto no meio do envio")
    fault = {"status": 503, "count": 1, "delay_s": 8, "apply_first": True}
    stack.sap.post("/mock/faults", json=fault).raise_for_status()
    drill.note("Próximo envio: o SAP grava o pedido, mas demora 8 s e a resposta se perde")
    order = stack.confirmed_order()
    drill.until("Job em execução", 
                lambda: any(j["status"] == "IN_PROGRESS" for j in stack.jobs([order])))  # fmt: skip
    drill.until("SAP já gravou o documento", lambda: stack.effects(order)["effects"] == 1)
    stack.container("kill", "worker")
    drill.note("Worker morto com SIGKILL, antes de registrar o resultado")
    stuck = stack.jobs([order])[0]["status"]
    stack.container("start", "worker")
    drill.note(f"Worker religado; o job ainda consta como {stuck}")
    drill.until("Lease vence, o novo worker consulta o SAP e conclui",
                lambda: stack.jobs([order])[0]["status"] == "SUCCEEDED")  # fmt: skip
    return drill.result(
        was_in_progress=stuck == "IN_PROGRESS",
        one_document_per_order=stack.effects(order)["effects"] == 1,
        requests_received_by_sap=stack.effects(order)["requests"],
        attempts=stack.jobs([order])[0]["attempts"],
    )


def database_down(stack: Stack) -> dict:
    drill = Drill("PostgreSQL parado")
    order = stack.confirmed_order()
    done = lambda o: any(j["status"] == "SUCCEEDED" for j in stack.jobs([o]))  # noqa: E731
    drill.until("Pedido de controle concluído", lambda: done(order))
    status = lambda path: stack.api.get(f"/api/v1{path}").status_code  # noqa: E731
    stack.container("stop", "postgres", "-t", "2")
    drill.note("Banco parado")
    ready, orders = status("/health/ready"), status("/orders")
    drill.note(f"/health/ready responde {ready}; /orders responde {orders}")
    alive = status("/health/live")
    stack.container("start", "postgres")
    drill.note("Banco religado")
    drill.until("API pronta sem reinício", lambda: status("/health/ready") == 200)
    later = stack.confirmed_order()
    drill.until("Worker voltou sozinho e concluiu um pedido novo",
                lambda: done(later))  # fmt: skip
    audit = stack.get(f"/audit/verify?dealer_id={stack.dealer}")
    return drill.result(
        not_ready_while_down=ready == 503,
        reads_fail_closed=orders == 503,
        process_stays_alive=alive == 200,
        audit_chain_valid=bool(audit["valid"]),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default="sap-flowguard")
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--sap", default="http://127.0.0.1:8080")
    arguments = parser.parse_args()
    stack = Stack(arguments.project, arguments.api, arguments.sap)
    results = []
    for drill in (sap_down, worker_killed, database_down):
        print(drill.__name__)
        results.append(drill(stack))
        print("  ", results[-1]["status"], results[-1]["checks"])
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=TARGET.parents[2]
    ).stdout.strip()
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "commit": commit,
        "environment": "docker compose local, SAP simulado, dados sintéticos",
        "drills": results,
    }
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    TARGET.write_text(body, encoding="utf-8", newline="\n")
    if any(r["status"] != "PASS" for r in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
