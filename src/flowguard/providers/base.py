import re
from abc import ABC, abstractmethod
from typing import Any

from flowguard.domain.models import (
    BillingDocument,
    CapabilityReport,
    JournalEntry,
    PurchaseOrder,
    SalesOrder,
    SupplierInvoice,
)


def is_specific_etag(value: str | None) -> bool:
    """Uma única ETag entre aspas. Recusa vazio, ``*`` e listas, que liberariam qualquer versão."""
    return bool(value and re.fullmatch(r'(W/)?"[^"*,]+"', value))


class SapProviderError(RuntimeError):
    """Base provider failure."""


class SapPaginationError(SapProviderError):
    """Unsafe, looping or unbounded pagination."""


class SapUnavailableError(SapProviderError):
    """Timeout, network failure or a retryable HTTP status."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retry_after: float | None = None,
        sent: bool = True,
    ) -> None:
        super().__init__(message)
        self.status_code, self.retry_after = status_code, retry_after
        self.sent = sent  # False only when the request certainly never reached SAP


class SapCircuitOpenError(SapUnavailableError):
    def __init__(self, message: str) -> None:
        super().__init__(message, sent=False)


class SapWriteError(SapProviderError):
    """SAP (or our own policy) definitely refused the write: no effect happened."""


class SapPreconditionError(SapWriteError):
    """The resource changed since it was read (HTTP 412)."""


class SapOutcomeUnknownError(SapProviderError):
    """The write was sent but its result was not observed. Reconcile before retrying."""


class SapProvider(ABC):
    name: str

    @abstractmethod
    async def health_check(self) -> bool: ...

    @abstractmethod
    async def discover_capabilities(self) -> CapabilityReport: ...

    @abstractmethod
    async def list_sales_orders(self) -> list[SalesOrder]: ...

    @abstractmethod
    async def list_billing_documents(self) -> list[BillingDocument]: ...

    @abstractmethod
    async def list_purchase_orders(self) -> list[PurchaseOrder]: ...

    @abstractmethod
    async def list_supplier_invoices(self) -> list[SupplierInvoice]: ...

    @abstractmethod
    async def list_journal_entries(self) -> list[JournalEntry]: ...

    async def write(
        self,
        action: str,
        payload: dict[str, Any],
        etag: str | None = None,
        *,
        command_id: str | None = None,
    ) -> dict:
        raise SapWriteError(f"Provider {self.name} does not support action {action}")

    async def sync_order(self, operation: str, payload: dict[str, Any], *, command_id: str) -> dict:
        """Envia um evento de pedido. ``command_id`` repetido não pode gerar segundo efeito."""
        raise SapWriteError(f"Provider {self.name} is read-only")

    async def find_command(self, command_id: str) -> dict | None:
        """Result of a previous command, or None when SAP never applied it."""
        raise SapWriteError(f"Provider {self.name} cannot look up commands")

    @property
    def circuit_state(self) -> str:
        return "unknown"

    async def close(self) -> None:
        return None
