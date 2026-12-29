"""Ramos de security.py, sanitize.py e services.py que os demais testes não alcançavam."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import update

from flowguard import sanitize
from flowguard.config import Settings
from flowguard.domain.models import (
    ApprovalDecision,
    ExceptionRecord,
    JournalEntry,
    Module,
    Severity,
)
from flowguard.errors import (
    Conflict,
    Forbidden,
    OutcomeUnknown,
    Unauthenticated,
    Unavailable,
    UpstreamFailed,
)
from flowguard.persistence import Repository
from flowguard.providers.base import (
    SapOutcomeUnknownError,
    SapProviderError,
    SapUnavailableError,
    SapWriteError,
)
from flowguard.rules import RulesEngine
from flowguard.security import Principal, TokenVerifier
from flowguard.services import ApprovalService, MonitorService, WritebackService
from flowguard.tables import ApprovalRow, CommandRow

UTC = timezone.utc
ANA = Principal("ana", {None: frozenset({"ADMIN"})})
BIA = Principal("bia", {None: frozenset({"ADMIN"})})


# --- provedor de identidade externo, por HTTP de verdade ------------------------------------


@pytest.fixture
def identity_provider():
    """Publica um JWKS em 127.0.0.1. ``keys`` pode mudar, como numa rotação."""
    keys: dict[str, rsa.RSAPrivateKey] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            found = [
                {**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(k.public_key())), "kid": kid}
                for kid, k in keys.items()
            ]
            body = json.dumps({"keys": found}).encode()
            self.send_response(200)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            return None

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    keys["first"] = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    yield keys, f"http://127.0.0.1:{server.server_port}/jwks.json"
    server.shutdown()
    server.server_close()


def token(key, kid: str) -> str:
    now = int(time.time())
    claims = {"sub": "ana", "iss": "https://idp.test/", "aud": "fg", "nbf": now, "exp": now + 60}
    return "Bearer " + jwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})


def test_external_identity_provider_and_key_rotation(identity_provider):
    keys, url = identity_provider
    verifier = TokenVerifier(audience="fg", issuer="https://idp.test/", jwks_url=url)
    assert verifier.subject(token(keys["first"], "first")) == "ana"
    keys["second"] = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    # Desde a 2.15, o PyJWT espera 30 s entre buscas: token inventado não vira enxurrada de chamadas.
    verifier._jwks.cooldown_duration = 0
    assert verifier.subject(token(keys["second"], "second")) == "ana"  # busca as chaves de novo
    stranger = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    for bad in (token(stranger, "first"), token(stranger, "nobody")):
        with pytest.raises(Unauthenticated):
            verifier.subject(bad)


def test_identity_provider_down_refuses_instead_of_trusting():
    verifier = TokenVerifier(audience="fg", issuer="i", jwks_url="http://127.0.0.1:1/jwks.json")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(Unauthenticated):
        verifier.subject(token(key, "first"))


# --- sanitização ----------------------------------------------------------------------------


def test_long_text_is_cut_and_lists_are_cleaned_and_bounded():
    assert sanitize.text("a" * 600) == "a" * 500 + "…"
    found = sanitize.payload(
        {"items": ["senha=abc", None, True, 3, {"cpf": "1"}], "count": list(range(500))}
    )
    assert found["items"][0] == "senha=[REDACTED]" and found["items"][1:4] == [None, True, 3]
    assert set(found["items"][4]["cpf"]) == {"redacted_sha256"}
    assert len(found["count"]) == 100


# --- monitores ------------------------------------------------------------------------------


@pytest.fixture
def repository(tmp_path):
    found = Repository(f"sqlite:///{tmp_path / 'test.db'}")
    found.create_schema()
    yield found
    found.engine.dispose()


class Sap:
    """Só o que cada teste precisa: devolve listas, um resultado, ou falha."""

    def __init__(self, answer=None, entries=()):
        self.answer, self.entries, self.calls = answer, list(entries), 0

    async def list_journal_entries(self):
        return self.entries

    async def _reply(self, *_, **__):
        self.calls += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    write = find_command = _reply


def test_fi_monitor_saves_what_it_finds_and_unknown_workflow_is_a_defect(repository):
    entry = {
        "company_code": "1000", "amount": "10", "currency": "BRL", "reference_document": "R1",
        "raw_payload": {},
    }  # fmt: skip
    twice = [JournalEntry(document_id=str(n), **entry) for n in range(2)]
    service = MonitorService(Sap(entries=twice), RulesEngine(), repository)
    result = asyncio.run(service.run("FI"))
    assert result.documents_processed == 2
    assert len(repository.list_exceptions()) == len(result.exceptions)
    with pytest.raises(ValueError, match="payroll"):
        asyncio.run(service.run("payroll"))


# --- aprovação e escrita --------------------------------------------------------------------


@pytest.fixture
def command(repository):
    record = ExceptionRecord(
        exception_type="MM004", module=Module.MM, process="P2P", source_document_id="INV1",
        severity=Severity.HIGH, rule_id="MM004", correlation_id=uuid4(),
    )  # fmt: skip
    repository.save_exceptions([record])
    return {
        "exception_id": repository.list_exceptions()[0].exception_id,
        "action": "release_supplier_invoice", "resource_id": "INV1",
        "payload": {"SupplierInvoice": "INV1"}, "etag": 'W/"1"',
    }  # fmt: skip


def open_settings(**changes) -> Settings:
    return Settings(_env_file=None, enable_sap_write=True, allow_invoice_release=True, **changes)


def execute(repository, command, sap, settings=None, key="key-000001", approval=None):
    service = WritebackService(sap, repository, settings or open_settings())
    return asyncio.run(
        service.execute(
            ANA, **command, idempotency_key=key, approval_id=approval, correlation_id=uuid4()
        )
    )


def test_expired_or_legacy_approval_cannot_be_decided(repository, command):
    service = ApprovalService(repository, open_settings())
    approval = service.request(ANA, uuid4(), **command)
    with repository.session() as session, session.begin():
        row = session.get(ApprovalRow, str(approval.approval_id))
        row.payload = {**row.payload, "expires_at": "2020-01-01T00:00:00Z"}
    decide = (approval.approval_id, ApprovalDecision.APPROVE, "ok", uuid4())
    with pytest.raises(Conflict, match="expired"):
        service.decide(BIA, *decide)
    with repository.session() as session, session.begin():
        row = session.get(ApprovalRow, str(approval.approval_id))
        row.payload = {**row.payload, "expires_at": None, "command_hash": None}  # como na v0.1
    with pytest.raises(Conflict, match="expired"):
        service.decide(BIA, *decide)


def test_rejected_approval_keeps_a_clean_reason_and_never_authorizes(repository, command):
    service = ApprovalService(repository, open_settings())
    approval = service.request(ANA, uuid4(), **command)
    found = service.decide(
        BIA, approval.approval_id, ApprovalDecision.REJECT, "token=abc não confere", uuid4()
    )
    assert found.state.value == "REJECTED" and "abc" not in found.reason
    sap = Sap({"ok": True})
    with pytest.raises(Forbidden, match="not APPROVED"):
        execute(repository, command, sap, approval=approval.approval_id)
    assert sap.calls == 0


def test_approval_can_only_be_waived_by_explicit_configuration(repository, command):
    sap = Sap({"status": "SIMULATED"})
    with pytest.raises(Forbidden):
        execute(repository, command, sap)
    settings = open_settings(require_human_approval=False)
    assert execute(repository, command, sap, settings) == {"status": "SIMULATED"}
    assert sap.calls == 1


@pytest.mark.parametrize(
    ("failure", "error", "text"),
    [
        (SapUnavailableError("x", status_code=503), Unavailable, "nothing was written"),
        (SapWriteError("password=hunter2"), UpstreamFailed, "rejected the command"),
        (SapProviderError("password=hunter2"), UpstreamFailed, "before the write"),
        (SapOutcomeUnknownError("x"), OutcomeUnknown, "reconcile"),
    ],
)
def test_each_sap_failure_has_one_safe_answer(repository, command, failure, error, text):
    settings = open_settings(require_human_approval=False)
    with pytest.raises(error, match=text) as caught:
        execute(repository, command, Sap(failure), settings)
    assert "hunter2" not in caught.value.message


def test_reconcile_with_a_lease_stored_without_timezone(repository, command):
    """SQLite devolve a data sem fuso; comparar com UTC não pode quebrar nem adiantar o lease."""
    settings = open_settings(require_human_approval=False)
    sap = Sap(SapOutcomeUnknownError("x"))
    with pytest.raises(OutcomeUnknown):
        execute(repository, command, sap, settings)
    service = WritebackService(sap, repository, settings)

    def reconcile():
        return asyncio.run(service.reconcile(ANA, None, "key-000001", uuid4()))

    def set_lease(delta):
        with repository.session() as session, session.begin():
            session.execute(
                update(CommandRow).values(
                    state="IN_PROGRESS", lease_until=datetime.now(UTC) + delta
                )
            )

    set_lease(timedelta(minutes=5))
    with pytest.raises(Conflict, match="in progress"):
        reconcile()
    set_lease(-timedelta(minutes=5))
    sap.answer = SapProviderError("x")
    with pytest.raises(Unavailable):
        reconcile()
    sap.answer = None
    assert reconcile()["state"] == "FAILED"
