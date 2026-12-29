"""Falhas aleatórias, mas repetíveis, no SAP simulado. Usado pelo perfil ``chaos`` do Compose.

    CHAOS_SEED=7 CHAOS_SECONDS=120 docker compose --profile chaos up chaos

Só fala com ``/mock/faults``, que não existe num SAP de verdade. Ao terminar, limpa as falhas.
"""

from __future__ import annotations

import json
import os
import random
import time
import urllib.request

SAP = os.getenv("SAP_MOCK_BASE_URL", "http://127.0.0.1:8080")
KINDS = [
    ("indisponível", {"status": 503, "count": 6}),
    ("cota excedida", {"status": 429, "count": 2, "retry_after": 3}),
    ("resposta perdida, efeito gravado", {"status": 504, "count": 1, "apply_first": True}),
    ("lento e depois falha", {"status": 503, "count": 1, "delay_s": 4}),
]


def call(method: str, body: dict | None = None) -> None:
    data = json.dumps(body).encode() if body else None
    request = urllib.request.Request(f"{SAP}/mock/faults", data, method=method)
    request.add_header("content-type", "application/json")
    urllib.request.urlopen(request, timeout=5).close()


def main() -> None:
    seed, seconds = int(os.getenv("CHAOS_SEED", "7")), int(os.getenv("CHAOS_SECONDS", "120"))
    chooser, end = random.Random(seed), time.monotonic() + seconds
    print(f"semente {seed}, {seconds} s", flush=True)
    try:
        while time.monotonic() < end:
            name, fault = chooser.choice(KINDS)
            call("POST", fault)
            print(f"injetado: {name}", flush=True)
            time.sleep(chooser.uniform(5, 15))
    finally:
        call("DELETE")
        print("falhas removidas", flush=True)


if __name__ == "__main__":
    main()
