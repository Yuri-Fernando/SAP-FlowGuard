"""Escrita protegida com PostgreSQL real e Mock SAP real (SEC-04..08, T-005..007, T-017)."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fg_support import make_provider
from sqlalchemy import func, select, update

from flowguard.domain.models import ExceptionRecord, Module, Severity
from flowguard.errors import FlowGuardError
from flowguard.persistence import Repository
from flowguard.services import GLOBAL_TENANT, WritebackService
from flowguard.tables import AuditRow, CommandRow, IdempotencyRow

ACTION = "release_supplier_invoice"


@pytest.fixture
def invoice(repository):
    """Cria uma exceção MM004 para a nota informada e devolve o comando pronto."""

    def build(document: str = "5100000010", etag: str = 'W/"1"') -> dict:
        repository.save_exceptions(
            [
                ExceptionRecord(
                    exception_type="MM004",
                    module=Module.MM,
                    process="P2P",
                    rule_id="MM004",
                    source_document_id=document,
                    severity=Severity.HIGH,
                    correlation_id=uuid4(),
                )  # fmt: skip
            ]
        )
        found = next(e for e in repository.list_exceptions() if e.source_document_id == document)
        return {
            "exception_id": str(found.exception_id), "action": ACTION, "resource_id": document,
            "payload": {"SupplierInvoice": document}, "etag": etag,
        }  # fmt: skip

    return build


@pytest.fixture
def admins(repository):
    """Duas pessoas com papel global: 4-eyes exige revisor diferente."""
    from flowguard.tables import User, UserRole

    with repository.session() as session, session.begin():
        for name in ("ana", "bia"):
            user = User(id=str(uuid4()), subject=name, display_name=name, active=True)
            session.add(user)
            session.flush()
            session.add(UserRole(id=str(uuid4()), user_id=user.id, dealer_id=None, role="ADMIN"))


@pytest.fixture
def approve(client, admins):
    def run(command: dict) -> str:
        asked = client.post("/api/v1/approvals", json=command, headers=client.login("ana"))
        assert asked.status_code == 201, asked.text
        approval = asked.json()["approval_id"]
        done = client.post(
            f"/api/v1/approvals/{approval}/decision", json={"decision": "APPROVE"},
            headers=client.login("bia"),
        )  # fmt: skip
        assert done.status_code == 200, done.text
        return approval

    return run


@pytest.fixture
def write(client):
    def run(command: dict, key: str, approval: str | None, user: str = "ana", path="/writebacks"):
        body = {**command, "idempotency_key": key, "approval_id": approval}
        return client.post(path, json=body, headers=client.login(user))

    return run


def test_happy_path_replay_and_single_use(client, sap, invoice, approve, write):
    command = invoice()
    approval = approve(command)
    first = write(command, "release-0001", approval)
    assert first.status_code == 200 and first.json()["status"] == "SIMULATED"
    again = write(command, "release-0001", approval)
    assert again.json() == {**first.json(), "idempotent_replay": True}
    assert len(sap.commands) == 1
    # A aprovação foi consumida: outra chave não a reaproveita.
    reused = write(command, "release-0002", approval)
    assert reused.status_code == 403 and len(sap.commands) == 1


def test_same_key_with_other_payload_is_409_and_never_reaches_sap(sap, invoice, approve, write):
    first, second = invoice("5100000010"), invoice("5100000011")
    assert write(first, "shared-key-1", approve(first)).status_code == 200
    refused = write(second, "shared-key-1", approve(second))
    assert refused.status_code == 409
    assert refused.json()["type"] == "urn:flowguard:problem:idempotency-conflict"
    assert len(sap.commands) == 1


@pytest.mark.parametrize("change", ["document", "etag", "payload"])
def test_approval_only_fits_the_exact_command(sap, invoice, approve, write, change):
    command = invoice("5100000010")
    approval = approve(command)
    other = {
        "document": invoice("5100000099"),
        "etag": {**command, "etag": 'W/"7"'},
        "payload": {**command, "payload": {**command["payload"], "Amount": "999999"}},
    }[change]
    refused = write(other, "other-cmd-1", approval)
    assert refused.status_code == 403 and "exact command" in refused.json()["detail"]
    assert not sap.commands


def test_four_eyes_and_roles(client, invoice, admins):
    command = invoice()
    asked = client.post("/approvals", json=command, headers=client.login("ana")).json()
    path = f"/approvals/{asked['approval_id']}/decision"
    own = client.post(path, json={"decision": "APPROVE"}, headers=client.login("ana"))
    assert own.status_code == 403 and "Four-eyes" in own.json()["detail"]
    # Exceção global: quem só tem papel em uma concessionária não alcança.
    for persona in ("gerencia.d001", "auditoria"):
        other = client.post(path, json={"decision": "APPROVE"}, headers=client.login(persona))
        assert other.status_code == 403
    assert client.post(path, json={"decision": "APPROVE"}).status_code == 401


def test_two_simultaneous_decisions_have_one_winner(client, invoice, admins):
    asked = client.post("/approvals", json=invoice(), headers=client.login("ana")).json()
    path = f"/approvals/{asked['approval_id']}/decision"

    def decide(kind):
        return client.post(path, json={"decision": kind}, headers=client.login("bia")).status_code

    with ThreadPoolExecutor(6) as pool:
        codes = list(pool.map(decide, ["APPROVE", "REJECT"] * 3))
    assert sorted(codes) == [200, 409, 409, 409, 409, 409]


def test_stale_etag_is_412_without_write(sap, invoice, approve, write):
    command = invoice(etag='W/"9"')
    refused = write(command, "stale-etag-1", approve(command))
    assert refused.status_code == 412 and not sap.commands
    replay = write(command, "stale-etag-1", None)
    assert replay.status_code == 412 and replay.json()["idempotent_replay"] is True


def test_concurrent_commands_with_the_same_key_write_once(sap, invoice, approve, write):
    command = invoice()
    approval = approve(command)
    with ThreadPoolExecutor(8) as pool:
        answers = list(pool.map(lambda _: write(command, "race-key-01", approval), range(8)))
    codes = [a.status_code for a in answers]
    assert codes.count(200) >= 1 and set(codes) <= {200, 409}
    assert len(sap.commands) == 1
    assert sap.versions["5100000010"] == 2  # o efeito aconteceu exatamente uma vez


def test_lost_response_is_unknown_until_reconciled(client, sap, invoice, approve, write):
    """C14/T-017: o SAP aplicou, a resposta se perdeu. Nem sucesso, nem reenvio."""
    from mock_sap.main import Fault

    command = invoice()
    approval = approve(command)
    sap.faults.append(Fault(status=504, path="/mock/actions", apply_first=True))
    lost = write(command, "lost-reply-1", approval)
    assert lost.status_code == 504 and lost.json()["type"].endswith("outcome-unknown")
    assert write(command, "lost-reply-1", approval).status_code == 504
    assert sap.versions["5100000010"] == 2  # nenhum reenvio

    path = "/api/v1/writebacks/lost-reply-1/reconcile"
    found = client.post(path, headers=client.login("ana")).json()
    assert found["state"] == "COMPLETED" and found["result"]["status"] == "SIMULATED"
    assert write(command, "lost-reply-1", approval).status_code == 200
    assert sap.versions["5100000010"] == 2


def test_reconcile_discovers_that_nothing_was_written(client, sap, invoice, approve, write):
    from mock_sap.main import Fault

    command = invoice()
    sap.faults.append(Fault(status=504, path="/mock/actions"))
    assert write(command, "never-ran-1", approve(command)).status_code == 504
    path = "/api/v1/writebacks/never-ran-1/reconcile"
    assert client.post(path, headers=client.login("operador.d001")).status_code == 403
    assert client.post(path, headers=client.login("ana")).json()["state"] == "FAILED"
    assert write(command, "never-ran-1", None).status_code == 409


def test_crash_in_the_middle_never_reexecutes(repository, settings, sap, invoice, approve):
    """Processo morto entre reservar a chave e ouvir o SAP: vencido o lease, é 'unknown'."""
    command = invoice()
    approval = approve(command)
    principal = repository.principal("ana")

    class Dies:
        async def write(self, *_, **__):
            raise KeyboardInterrupt

    arguments = {
        **command, "exception_id": command["exception_id"], "idempotency_key": "crash-key-1",
        "approval_id": approval, "correlation_id": uuid4(),
    }  # fmt: skip

    def run(provider):
        return asyncio.run(
            WritebackService(provider, repository, settings).execute(principal, **arguments)
        )

    with pytest.raises(KeyboardInterrupt):
        run(Dies())
    with pytest.raises(FlowGuardError) as busy:
        run(make_provider())
    assert busy.value.status == 409
    with repository.session() as session, session.begin():
        past = datetime.now(timezone.utc) - timedelta(seconds=1)
        session.execute(update(CommandRow).values(lease_until=past))
    with pytest.raises(FlowGuardError) as unknown:
        run(make_provider())
    assert unknown.value.status == 504 and not sap.commands


def test_expired_key_can_be_reused_but_unknown_never_expires(repository):
    common = {
        "dealer_id": GLOBAL_TENANT, "key": "ttl-key-01", "actor": "ana", "action": "a",
        "ttl": timedelta(0), "lease": timedelta(0),
    }  # fmt: skip
    with repository.session() as session, session.begin():
        assert repository.claim(session, command_hash="1" * 64, **common) is None
        repository.finish(session, GLOBAL_TENANT, "ttl-key-01", "COMPLETED", 200, {})
    with repository.session() as session, session.begin():
        assert repository.claim(session, command_hash="2" * 64, **common) is None
        repository.finish(session, GLOBAL_TENANT, "ttl-key-01", "UNKNOWN", 504, None)
    with repository.session() as session, pytest.raises(FlowGuardError) as caught:
        repository.claim(session, command_hash="2" * 64, **common)
    assert caught.value.status == 504


def test_key_from_v01_is_refused_because_it_cannot_be_verified(repository, invoice, approve, write):
    with repository.session() as session, session.begin():
        session.add(
            IdempotencyRow(
                idempotency_key="old-key-001",
                action=ACTION,
                result_json="{}",
                created_at=datetime.now(timezone.utc),
            )  # fmt: skip
        )
    command = invoice()
    assert write(command, "old-key-001", approve(command)).status_code == 409


def test_unknown_action_is_refused_and_audited(client, repository, sap, invoice, write, admins):
    refused = write({**invoice(), "action": "delete_company_code"}, "unknown-act-1", None)
    assert refused.status_code == 403 and not sap.commands
    events = client.get("/api/v1/audit", headers=client.login("auditoria")).json()
    assert events[0]["type"] == "WRITEBACK_REFUSED"


def test_expired_approval_is_refused(client, repository, sap, invoice, approve, write):
    from flowguard.tables import ApprovalRow

    command = invoice()
    approval = approve(command)
    with repository.session() as session, session.begin():
        row = session.get(ApprovalRow, approval)
        row.payload = {**row.payload, "expires_at": "2020-01-01T00:00:00Z"}
    refused = write(command, "expired-ap-1", approval)
    assert refused.status_code == 403 and "expired" in refused.json()["detail"] and not sap.commands


def test_provider_error_text_never_leaks(client, sap, invoice, approve, write):
    """SEC-11: o corpo do erro do SAP traz um token; resposta e auditoria não podem repeti-lo."""
    from mock_sap.main import Fault

    leak = "Bearer super-secret-token-123"
    sap.faults.append(Fault(status=400, path="/mock/actions", body=leak))
    command = invoice()
    refused = write(command, "leaky-err-01", approve(command))
    assert refused.status_code == 502 and "secret" not in refused.text
    audit = client.get("/api/v1/audit", headers=client.login("auditoria")).text
    assert "super-secret" not in audit


def test_audit_chain_is_valid_under_concurrency_and_detects_tampering(repository: Repository):
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda n: repository.audit(uuid4(), "T", "x", {"count": n}), range(40)))
    healthy = repository.verify_audit(None)
    assert healthy["valid"] and healthy["checked"] >= 40
    with repository.session() as session, session.begin():
        middle = session.scalar(
            select(func.max(AuditRow.event_id)).where(AuditRow.dealer_id.is_(None))
        ) - 5  # fmt: skip
        session.execute(update(AuditRow).where(AuditRow.event_id == middle).values(actor="outro"))
    broken = repository.verify_audit(None)
    assert not broken["valid"] and broken["broken_at"] == middle


def test_refusals_around_approval_and_reconciliation(client, sap, invoice, approve, write):
    """Cada portão responde o motivo certo, e nenhum deles chama o SAP."""
    ana, bia = client.login("ana"), client.login("bia")
    command = invoice()
    unknown = {**command, "action": "delete_everything"}
    assert client.post("/api/v1/approvals", json=unknown, headers=ana).status_code == 403
    missing = f"/api/v1/approvals/{uuid4()}/decision"
    assert client.post(missing, json={"decision": "APPROVE"}, headers=bia).status_code == 404

    approval = approve(command)
    again = f"/api/v1/approvals/{approval}/decision"
    assert client.post(again, json={"decision": "REJECT"}, headers=bia).status_code == 409
    assert not sap.commands

    path = "/api/v1/writebacks/{}/reconcile"
    assert client.post(path.format("never-used"), headers=ana).status_code == 404
    assert write(command, "key-reconcile", approval).status_code == 200
    known = client.post(path.format("key-reconcile"), headers=ana).json()
    assert known["state"] == "COMPLETED" and len(sap.commands) == 1


def test_reconcile_waits_for_the_lease_and_survives_sap_down(
    client, repository, sap, invoice, approve, write
):
    from mock_sap.main import Fault

    ana, path = client.login("ana"), "/api/v1/writebacks/key-lease/reconcile"
    command = invoice()
    sap.faults.append(Fault(status=504, path="/mock/actions", apply_first=True))
    assert write(command, "key-lease", approve(command)).status_code == 504

    def set_state(state: str, lease: timedelta) -> None:
        with repository.session() as session, session.begin():
            values = {"state": state, "lease_until": datetime.now(timezone.utc) + lease}
            session.execute(
                update(CommandRow).where(CommandRow.idempotency_key == "key-lease").values(**values)
            )

    set_state("IN_PROGRESS", timedelta(minutes=1))
    assert client.post(path, headers=ana).status_code == 409  # ainda pode estar rodando
    set_state("UNKNOWN", -timedelta(minutes=1))
    sap.faults.append(Fault(status=503, path="/mock/commands", count=50))
    assert client.post(path, headers=ana).status_code == 503  # sem resposta, continua incerto
    sap.faults.clear()
    assert client.post(path, headers=ana).json()["state"] == "COMPLETED"
    assert len(sap.commands) == 1
