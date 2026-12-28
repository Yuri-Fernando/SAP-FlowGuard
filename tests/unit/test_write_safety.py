"""Portões de escrita, sem banco externo (SQLite) e sem SAP."""

import asyncio
from uuid import uuid4

import pytest

from flowguard.config import Settings
from flowguard.domain.models import ExceptionRecord, Module, Severity
from flowguard.errors import FlowGuardError, Forbidden
from flowguard.persistence import Repository
from flowguard.providers.base import SapProvider
from flowguard.security import Principal
from flowguard.services import WritebackService

ADMIN = Principal("tester", {None: frozenset({"ADMIN"})})


class NeverCalledProvider(SapProvider):
    name = "never-called"

    async def health_check(self):
        return True

    async def discover_capabilities(self):
        raise AssertionError

    async def list_sales_orders(self):
        return []

    async def list_billing_documents(self):
        return []

    async def list_purchase_orders(self):
        return []

    async def list_supplier_invoices(self):
        return []

    async def list_journal_entries(self):
        return []

    async def write(self, action, payload, etag=None, *, command_id=None):
        raise AssertionError("Provider must not be called while writes are disabled")


@pytest.fixture
def repository(tmp_path):
    repository = Repository(f"sqlite:///{tmp_path / 'test.db'}")
    repository.create_schema()
    yield repository
    repository.engine.dispose()


def execute(repository, settings=None, **changes):
    record = ExceptionRecord(
        exception_type="MM004", module=Module.MM, process="P2P", source_document_id="INV1",
        severity=Severity.HIGH, rule_id="MM004", correlation_id=uuid4(),
    )  # fmt: skip
    repository.save_exceptions([record])
    command = {
        "exception_id": repository.list_exceptions()[0].exception_id,
        "action": "release_supplier_invoice", "resource_id": "INV1",
        "payload": {"SupplierInvoice": "INV1"}, "etag": 'W/"1"',
        "idempotency_key": "release-INV1-v1", "approval_id": None, "correlation_id": uuid4(),
        **changes,
    }  # fmt: skip
    service = WritebackService(
        NeverCalledProvider(), repository, settings or Settings(_env_file=None)
    )
    return asyncio.run(service.execute(ADMIN, **command))


def test_writeback_is_disabled_by_default(repository):
    with pytest.raises(Forbidden, match="ENABLE_SAP_WRITE=false"):
        execute(repository)


def test_each_action_needs_its_own_flag(repository):
    with pytest.raises(Forbidden, match="ALLOW_INVOICE_RELEASE=false"):
        execute(repository, Settings(_env_file=None, enable_sap_write=True))


@pytest.mark.parametrize(
    ("changes", "status"),
    [
        ({"action": "delete_company_code"}, 403),  # SEC-06, T-007
        ({"etag": "*"}, 412),
        ({"etag": " "}, 412),
        ({"etag": 'W/"1", *'}, 412),
        ({"etag": 'W/"1", W/"2"'}, 412),
        ({"payload": {"SupplierInvoice": "INV2"}}, 422),
        ({"resource_id": "INV2", "payload": {"SupplierInvoice": "INV2"}}, 422),
        ({"exception_id": uuid4()}, 404),
        ({}, 403),  # tudo liberado, falta a aprovação
        ({"approval_id": uuid4()}, 403),
    ],
)
def test_refusals_happen_before_the_provider(repository, changes, status):
    settings = Settings(_env_file=None, enable_sap_write=True, allow_invoice_release=True)
    with pytest.raises(FlowGuardError) as caught:
        execute(repository, settings, **changes)
    assert caught.value.status == status


def test_refused_command_does_not_burn_the_idempotency_key(repository):
    for _ in range(2):
        with pytest.raises(Forbidden, match="ENABLE_SAP_WRITE"):
            execute(repository)


def test_redetection_keeps_the_exception_id_usable(repository):
    """Regressão da v0.1: a 2ª detecção trocava o id listado por um que não existia na tabela."""
    for _ in range(2):
        with pytest.raises(Forbidden):
            execute(repository)
    listed = repository.list_exceptions()
    assert len(listed) == 1
    assert repository.get_exception(listed[0].exception_id) is not None
