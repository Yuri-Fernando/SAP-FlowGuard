"""Confere se um SAP responde com os campos que o FlowGuard lê. Só leitura, só GET.

    python scripts/sap_contract_check.py                       # SAP simulado local
    python scripts/sap_contract_check.py --sandbox             # Business Accelerator Hub

A chave vem de ``SAP_API_KEY``, nunca da linha de comando, onde ficaria no histórico do terminal.
O relatório guarda nomes de campo e contagens, nunca valores: mesmo a sandbox pública devolve
documentos, e um tenant real devolveria dado de cliente.

Sai com 0 se tudo que as regras usam existe, 1 se falta algo e 2 se não deu para consultar.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import httpx

from flowguard.providers.base import SapProviderError
from flowguard.providers.http import ODataHttpClient

SANDBOX = "https://sandbox.api.sap.com/s4hanacloud"
TARGET = Path(__file__).parents[1] / "docs" / "evidence"

# API -> caminho e, por campo lido em providers/mappers.py, o que quebra se ele faltar.
CONTRACT: dict[str, tuple[str, dict[str, str]]] = {
    "API_SALES_ORDER_SRV": (
        "/sap/opu/odata/sap/API_SALES_ORDER_SRV/A_SalesOrder",
        {
            "SalesOrder": "todas as regras O2C",
            "TotalNetAmount": "SD004",
            "TransactionCurrency": "SD005",
            "SalesOrderDate": "SD001",
        },
    ),
    "API_BILLING_DOCUMENT_SRV": (
        "/sap/opu/odata/sap/API_BILLING_DOCUMENT_SRV/A_BillingDocument",
        {
            "BillingDocument": "todas as regras O2C",
            "SalesDocument": "SD001, SD004, SD005 e CROSS004: sem ele não se liga fatura a pedido",
            "AccountingDocument": "SD002: sem ele toda fatura parece não contabilizada",
            "TotalNetAmount": "SD004",
            "TransactionCurrency": "SD005",
            "BillingDocumentDate": "SD002",
            "CancelledBillingDocument": "SD002: fatura cancelada viraria exceção",
        },
    ),
    "API_PURCHASEORDER_2": (
        "/sap/opu/odata4/sap/api_purchaseorder_2/srvd_a2x/sap/purchaseorder/0001/PurchaseOrder",
        {
            "PurchaseOrder": "todas as regras P2P",
            "Supplier": "MM007",
            "PurchaseOrderNetAmount": "MM005: sem ele o valor vira zero e toda nota estoura",
            "DocumentCurrency": "MM005",
        },
    ),
    "API_SUPPLIERINVOICE_PROCESS_SRV": (
        "/sap/opu/odata/sap/API_SUPPLIERINVOICE_PROCESS_SRV_0001/A_SupplierInvoice",
        {
            "SupplierInvoice": "todas as regras P2P",
            "PurchaseOrder": "MM003 e MM005: sem ele toda nota parece sem pedido",
            "InvoicingParty": "MM007",
            "InvoiceGrossAmount": "MM005 e MM007",
            "DocumentCurrency": "MM007",
            "DocumentDate": "MM004 e MM007",
            "PaymentBlockingReason": "MM004",
        },
    ),
}


async def check(client: ODataHttpClient, path: str, fields: dict[str, str], top: int) -> dict:
    try:
        response = await client.send(
            "GET", path, params={"$top": top}, headers={"accept": "application/json"}
        )
    except SapProviderError as error:
        return {"status": "UNREACHABLE", "http_status": getattr(error, "status_code", None)}
    if not response.is_success:
        status = "REFUSED" if response.status_code in (401, 403) else "UNREACHABLE"
        return {"status": status, "http_status": response.status_code}
    try:
        body = response.json()
        rows = body["d"]["results"] if "d" in body else body["value"]
    except (ValueError, KeyError, TypeError):
        return {"status": "UNEXPECTED_FORMAT", "http_status": response.status_code}
    if not rows:
        return {"status": "EMPTY", "http_status": response.status_code, "rows": 0}
    seen = {name for row in rows for name in row}
    missing = {name: effect for name, effect in fields.items() if name not in seen}
    return {
        "status": "MISSING_FIELDS" if missing else "OK",
        "http_status": response.status_code,
        "rows": len(rows),
        "protocol": "V2" if "d" in body else "V4",
        "missing": missing,
        # Existe a chave, mas nenhuma das linhas lidas a preenche: conferir com uma amostra maior.
        "always_empty": sorted(
            name for name in fields if name in seen and not any(row.get(name) for row in rows)
        ),
        "has_etag": bool(response.headers.get("etag"))
        or any("etag" in (row.get("__metadata") or {}) or "@odata.etag" in row for row in rows),
    }


async def run(base_url: str, api_key: str | None, top: int) -> dict:
    headers = {"APIKey": api_key} if api_key else {}
    client = ODataHttpClient(base_url, headers=headers, timeout=30)
    try:
        return {
            name: await check(client, path, fields, top)
            for name, (path, fields) in CONTRACT.items()
        }
    finally:
        await client.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    where = parser.add_mutually_exclusive_group()
    where.add_argument("--sandbox", action="store_true")
    where.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--top", type=int, default=50)
    parser.add_argument("--out", type=Path)
    arguments = parser.parse_args()
    base_url = SANDBOX if arguments.sandbox else arguments.base_url
    host = httpx.URL(base_url)
    local = host.host in {"127.0.0.1", "localhost"}
    if host.scheme != "https" and not local:
        raise SystemExit("Fora desta máquina, só HTTPS: a chave iria em texto claro.")
    api_key = os.getenv("SAP_API_KEY") or None
    if not local and not api_key:
        print("NOT_RUN: defina SAP_API_KEY para consultar a sandbox.")
        return 2
    results = asyncio.run(run(base_url, None if local else api_key, arguments.top))
    states = {row["status"] for row in results.values()}
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "target": "simulado" if local else host.host,
        "status": "PASS" if states == {"OK"} else "FAIL",
        "apis": results,
    }
    body = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    name = "sap_contract_mock.json" if local else "sap_contract_sandbox.json"
    (arguments.out or TARGET / name).write_text(body, encoding="utf-8", newline="\n")
    print(body)
    if states & {"UNREACHABLE", "REFUSED"}:
        return 2
    return 0 if states == {"OK"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
