import asyncio
import os
import zlib
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from mock_sap.data import SCENARIOS, load_scenario

app = FastAPI(
    title="SAP FlowGuard Mock S/4HANA",
    version="0.3.0",
    description="OData-like SAP simulator for safe, reproducible FI/SD/MM demonstrations.",
)
app.state.scenario = os.getenv("DEMO_SCENARIO", "billing_without_fi")
app.state.data = load_scenario(app.state.scenario)
app.state.faults = []
app.state.order_effects = {}  # referência -> pedidos recebidos e efeitos gravados
app.state.commands = {}  # command_id -> resultado: é o que permite reconciliar
app.state.versions = {}  # documento -> versão, para o ETag


@app.middleware("http")
async def inject_failures(request: Request, call_next):
    forced_error = request.headers.get("x-mock-error")
    if forced_error in {"401", "403", "404", "429", "500"}:
        return Response(status_code=int(forced_error), content=f"Injected HTTP {forced_error}")
    if app.state.scenario == "api_timeout" and request.url.path != "/mock/scenario":
        await asyncio.sleep(5)
    latency_ms = int(request.headers.get("x-mock-latency-ms", "0"))
    if latency_ms:
        await asyncio.sleep(min(latency_ms, 10000) / 1000)
    fault = _next_fault(request.url.path)
    if fault:
        if fault.apply_first:  # efeito aconteceu, a resposta é que se perdeu
            await call_next(request)
        await asyncio.sleep(fault.delay_s)
        headers = {"retry-after": str(fault.retry_after)} if fault.retry_after is not None else {}
        return Response(status_code=fault.status, content=fault.body, headers=headers)
    return await call_next(request)


class Fault(BaseModel):
    """Falha injetada nas próximas ``count`` chamadas cujo caminho contém ``path``."""

    status: int = Field(503, ge=400, le=599)
    count: int = Field(1, ge=1, le=10_000)
    path: str = "/mock/order-events"
    retry_after: float | None = None
    delay_s: float = Field(0, ge=0, le=60)
    apply_first: bool = False
    body: str = "Injected failure"


def _next_fault(path: str) -> Fault | None:
    if path.startswith("/mock/faults") or path == "/health":
        return None
    for fault in app.state.faults:
        if fault.path in path:
            fault.count -= 1
            if fault.count == 0:
                app.state.faults.remove(fault)
            return fault
    return None


@app.post("/mock/faults", status_code=201)
async def inject(fault: Fault):
    app.state.faults.append(fault)
    return {"active": len(app.state.faults)}


@app.delete("/mock/faults")
async def clear_faults():
    app.state.faults.clear()
    return {"active": 0}


def odata_v2(request: Request, rows: list[dict], top: int, skip: int) -> dict:
    page = rows[skip : skip + top]
    data: dict[str, Any] = {"results": page}
    if skip + top < len(rows):
        data["__next"] = str(request.url.include_query_params(**{"$skip": skip + top, "$top": top}))
    return {"d": data}


def odata_v4(request: Request, rows: list[dict], top: int, skip: int) -> dict:
    page = rows[skip : skip + top]
    data: dict[str, Any] = {"@odata.context": "$metadata#PurchaseOrder", "value": page}
    if skip + top < len(rows):
        data["@odata.nextLink"] = str(
            request.url.include_query_params(**{"$skip": skip + top, "$top": top})
        )
    return data


@app.get("/health")
async def health():
    return {"status": "ok", "provider": "mock-sap", "scenario": app.state.scenario}


@app.get("/mock/scenarios")
async def scenarios():
    return {"available": sorted(SCENARIOS), "active": app.state.scenario}


@app.post("/mock/scenario/{name}")
async def activate_scenario(name: str):
    try:
        app.state.data = load_scenario(name)
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    app.state.scenario = name
    return {"active": name, "records": {key: len(value) for key, value in app.state.data.items()}}


@app.get("/sap/opu/odata/sap/API_SALES_ORDER_SRV/$metadata")
async def sales_metadata():
    return Response(
        content='<?xml version="1.0"?><edmx:Edmx Version="1.0" xmlns:edmx="http://schemas.microsoft.com/ado/2007/06/edmx"><edmx:DataServices m:DataServiceVersion="2.0" xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata"/></edmx:Edmx>',
        media_type="application/xml",
    )


@app.get("/sap/opu/odata/sap/API_SALES_ORDER_SRV/A_SalesOrder")
async def sales_orders(
    request: Request,
    top: int = Query(20, alias="$top", ge=1, le=1000),
    skip: int = Query(0, alias="$skip", ge=0),
):
    return odata_v2(request, app.state.data["sales_orders"], top, skip)


@app.get("/sap/opu/odata/sap/API_BILLING_DOCUMENT_SRV/A_BillingDocument")
async def billing_documents(
    request: Request,
    top: int = Query(20, alias="$top", ge=1, le=1000),
    skip: int = Query(0, alias="$skip", ge=0),
):
    return odata_v2(request, app.state.data["billings"], top, skip)


@app.get("/sap/opu/odata4/sap/api_purchaseorder_2/srvd_a2x/sap/purchaseorder/0001/PurchaseOrder")
async def purchase_orders(
    request: Request,
    top: int = Query(20, alias="$top", ge=1, le=1000),
    skip: int = Query(0, alias="$skip", ge=0),
):
    return odata_v4(request, app.state.data["purchase_orders"], top, skip)


@app.get("/sap/opu/odata/sap/API_SUPPLIERINVOICE_PROCESS_SRV_0001/A_SupplierInvoice")
async def supplier_invoices(
    request: Request,
    top: int = Query(20, alias="$top", ge=1, le=1000),
    skip: int = Query(0, alias="$skip", ge=0),
):
    return odata_v2(request, app.state.data["supplier_invoices"], top, skip)


@app.get("/mock/fi/journal-entries")
async def journal_entries(
    request: Request,
    top: int = Query(20, alias="$top", ge=1, le=1000),
    skip: int = Query(0, alias="$skip", ge=0),
):
    return odata_v4(request, app.state.data["journal_entries"], top, skip)


@app.get("/mock/csrf")
async def csrf(response: Response, x_csrf_token: str | None = Header(None)):
    if x_csrf_token and x_csrf_token.lower() == "fetch":
        response.headers["x-csrf-token"] = "flowguard-mock-csrf-token"
    return {"csrf": "issued"}


@app.post("/mock/actions/{action}")
async def action(
    action: str,
    payload: dict,
    response: Response,
    x_csrf_token: str | None = Header(None),
    if_match: str | None = Header(None),
    x_command_id: str | None = Header(None),
):
    if x_command_id in app.state.commands:
        return app.state.commands[x_command_id]
    if app.state.scenario == "csrf_failure" or x_csrf_token != "flowguard-mock-csrf-token":
        raise HTTPException(status_code=403, detail="Invalid CSRF token")
    if action not in DOCUMENT_FIELD:
        raise HTTPException(status_code=404, detail="Unknown mock action")
    document = str(payload.get(DOCUMENT_FIELD[action], ""))
    if app.state.scenario == "etag_conflict" or if_match != etag_of(document):
        raise HTTPException(status_code=412, detail="ETag precondition failed")
    app.state.versions[document] = app.state.versions.get(document, 1) + 1
    response.headers["etag"] = etag_of(document)
    result = {
        "status": "SIMULATED",
        "action": action,
        "payload": payload,
        "scenario": app.state.scenario,
    }
    if x_command_id:
        app.state.commands[x_command_id] = result
    return result


DOCUMENT_FIELD = {
    "post_journal_entry": "BillingDocument",
    "cancel_billing_document": "BillingDocument",
    "release_supplier_invoice": "SupplierInvoice",
}


def etag_of(document: str) -> str:
    return f'W/"{app.state.versions.get(document, 1)}"'


@app.get("/mock/documents/{document}/etag")
async def document_etag(document: str):
    """ETag vigente: quem vai pedir aprovação lê daqui a versão que está aprovando."""
    return {"document": document, "etag": etag_of(document)}


@app.get("/mock/commands/{command_id}")
async def find_command(command_id: str):
    if command_id not in app.state.commands:
        raise HTTPException(status_code=404, detail="Command was never applied")
    return app.state.commands[command_id]


@app.get("/mock/order-effects/{reference}")
async def order_effects(reference: str):
    """Quantas vezes o pedido chegou e quantos efeitos deixou. Prova de não duplicidade."""
    return app.state.order_effects.get(reference, {"requests": 0, "effects": 0})


@app.post("/mock/order-events/{operation}")
async def order_event(
    operation: str,
    payload: dict,
    x_csrf_token: str | None = Header(None),
    x_command_id: str = Header(),
):
    """Recebe eventos de pedido. Repetir o mesmo ``x-command-id`` devolve o mesmo resultado."""
    if x_csrf_token != "flowguard-mock-csrf-token":
        raise HTTPException(status_code=403, detail="Invalid CSRF token")
    reference = str(payload.get("external_reference", ""))
    seen = app.state.order_effects.setdefault(reference, {"requests": 0, "effects": 0})
    seen["requests"] += 1
    if x_command_id in app.state.commands:
        return app.state.commands[x_command_id]
    if not reference or payload.get("schema") != 1:
        raise HTTPException(status_code=400, detail="Unsupported event payload")
    number = f"{zlib.crc32(reference.encode()):010d}"
    if operation in {"order.confirmed.v1", "order.cancelled.v1"}:
        result = {"SalesOrder": f"5{number}"}
    elif operation == "order.delivered.v1":
        result = {
            "SalesOrder": f"5{number}",
            "BillingDocument": f"9{number}",
            "AccountingDocument": "" if "SEM-FI" in reference else f"1{number}",
        }
    else:
        raise HTTPException(status_code=404, detail="Unknown event")
    seen["effects"] += 1
    app.state.commands[x_command_id] = {**result, "simulated": True}
    return app.state.commands[x_command_id]
