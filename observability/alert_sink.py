"""Receptor local do Alertmanager: guarda em memória o que chegou e devolve em ``GET /alerts``.

Só biblioteca padrão. Existe para o ensaio provar a entrega; não é um sistema de plantão.
"""

import json
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RECEIVED: list[dict] = []
LIMIT = 1_000_000


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        size = int(self.headers.get("content-length", 0))
        if size > LIMIT:
            return self._reply(413, {"error": "too large"})
        try:
            alerts = json.loads(self.rfile.read(size))["alerts"]
        except (ValueError, KeyError, TypeError):
            return self._reply(400, {"error": "not an Alertmanager payload"})
        now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        for alert in alerts:
            row = {
                "received_at": now, "status": alert["status"],
                "alertname": alert["labels"].get("alertname"),
                "severity": alert["labels"].get("severity"),
                "runbook": alert.get("annotations", {}).get("runbook"),
                "starts_at": alert.get("startsAt"),
            }  # fmt: skip
            RECEIVED.append(row)
            print(f"{row['status']:<9} {row['alertname']} -> {row['runbook']}", flush=True)
        del RECEIVED[:-500]
        return self._reply(200, {"stored": len(alerts)})

    def do_GET(self):
        self._reply(200, RECEIVED)

    def _reply(self, status: int, body) -> None:
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        return None


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 9095), Handler).serve_forever()
