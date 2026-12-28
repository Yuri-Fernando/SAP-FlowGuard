from typing import Any

from flowguard.domain.models import CapabilityReport
from flowguard.providers.base import (
    SapOutcomeUnknownError,
    SapPreconditionError,
    SapProvider,
    SapProviderError,
    SapUnavailableError,
    SapWriteError,
    is_specific_etag,
)
from flowguard.providers.http import ODataHttpClient
from flowguard.providers.mappers import (
    billing_document,
    journal_entry,
    purchase_order,
    sales_order,
    supplier_invoice,
)


class MockSapProvider(SapProvider):
    name = "mock"

    def __init__(self, base_url: str, timeout: float = 15, **http_options) -> None:
        self.http = ODataHttpClient(base_url, timeout=timeout, **http_options)

    @property
    def circuit_state(self) -> str:
        return self.http.breaker.state

    async def health_check(self) -> bool:
        return await self.http.health()

    async def discover_capabilities(self) -> CapabilityReport:
        healthy = await self.health_check()
        return CapabilityReport(
            provider=self.name,
            healthy=healthy,
            odata_v2=True,
            odata_v4=True,
            sales_order_read=True,
            sales_order_write=True,
            purchase_order_read=True,
            supplier_invoice_read=True,
            supplier_invoice_release=True,
            journal_entry_read=True,
            journal_entry_post=True,
            csrf=True,
            etag=True,
        )

    async def list_sales_orders(self):
        rows = await self.http.get_collection(
            "/sap/opu/odata/sap/API_SALES_ORDER_SRV/A_SalesOrder", {"$top": 100}
        )
        return [sales_order(row) for row in rows]

    async def list_billing_documents(self):
        rows = await self.http.get_collection(
            "/sap/opu/odata/sap/API_BILLING_DOCUMENT_SRV/A_BillingDocument", {"$top": 100}
        )
        return [billing_document(row) for row in rows]

    async def list_purchase_orders(self):
        rows = await self.http.get_collection(
            "/sap/opu/odata4/sap/api_purchaseorder_2/srvd_a2x/sap/purchaseorder/0001/PurchaseOrder",
            {"$top": 100},
        )
        return [purchase_order(row) for row in rows]

    async def list_supplier_invoices(self):
        rows = await self.http.get_collection(
            "/sap/opu/odata/sap/API_SUPPLIERINVOICE_PROCESS_SRV_0001/A_SupplierInvoice",
            {"$top": 100},
        )
        return [supplier_invoice(row) for row in rows]

    async def list_journal_entries(self):
        rows = await self.http.get_collection("/mock/fi/journal-entries", {"$top": 100})
        return [journal_entry(row) for row in rows]

    async def write(
        self,
        action: str,
        payload: dict[str, Any],
        etag: str | None = None,
        *,
        command_id: str | None = None,
    ) -> dict:
        if not is_specific_etag(etag):
            raise SapPreconditionError("A specific ETag is required for SAP writes")
        headers = {"if-match": etag, **({"x-command-id": command_id} if command_id else {})}
        return await self._post(action, f"/mock/actions/{action}", payload, headers)

    async def sync_order(self, operation: str, payload: dict[str, Any], *, command_id: str) -> dict:
        headers = {"x-command-id": command_id}
        return await self._post(operation, f"/mock/order-events/{operation}", payload, headers)

    async def _post(self, action: str, path: str, payload: dict, headers: dict) -> dict:
        token = await self.http.send(
            "GET", "/mock/csrf", preparatory=True, headers={"x-csrf-token": "fetch"}
        )
        headers = {**headers, "x-csrf-token": token.headers.get("x-csrf-token", "")}
        try:
            response = await self.http.send("POST", path, json=payload, headers=headers)
        except SapUnavailableError as error:
            # 429 and 503 are explicit refusals; 502/504 and dropped connections may hide an effect.
            if error.sent and error.status_code not in {429, 503}:
                raise SapOutcomeUnknownError(f"No confirmed result for {action}") from error
            raise
        if response.status_code == 412:
            raise SapPreconditionError(f"The SAP resource changed before {action}")
        if response.status_code >= 500:
            raise SapOutcomeUnknownError(f"No confirmed result for {action}")
        if not response.is_success:
            raise SapWriteError(f"Mock action {action} failed with HTTP {response.status_code}")
        return response.json()

    async def find_command(self, command_id: str) -> dict | None:
        response = await self.http.send("GET", f"/mock/commands/{command_id}")
        if response.status_code == 404:
            return None
        if not response.is_success:
            raise SapProviderError(f"SAP lookup failed with HTTP {response.status_code}")
        return response.json()

    async def close(self) -> None:
        await self.http.close()
