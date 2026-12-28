"""Reproduz, no código do commit 06d7258, os débitos corrigidos na v0.2.0.

    git worktree add ../flowguard-baseline 06d7258
    PYTHONPATH="../flowguard-baseline/src" python scripts/reproduce_baseline_defects.py

Só funciona contra o baseline: a API interna mudou depois da correção.
"""

import asyncio
import tempfile
from pathlib import Path
from uuid import uuid4

import httpx

from flowguard.config import Settings
from flowguard.domain.models import ApprovalDecision, ExceptionRecord, Module, Severity
from flowguard.persistence import Repository
from flowguard.providers.http import ODataHttpClient
from flowguard.services import ApprovalService, WritebackService


class Recorder:
    def __init__(self):
        self.calls = []

    async def write(self, action, payload, etag=None):
        self.calls.append((action, payload, etag))
        await asyncio.sleep(0.01)
        return {"n": len(self.calls)}


def exception(document):
    return ExceptionRecord(
        exception_type="X",
        module=Module.FI,
        process="P2P",
        rule_id="MM005",
        source_document_id=document,
        severity=Severity.HIGH,
        correlation_id=uuid4(),
    )


async def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        repo = Repository(f"sqlite:///{Path(folder) / 'b.db'}")
        repo.create_schema()
        sap = Recorder()
        writes = WritebackService(
            sap,
            repo,
            Settings(
                _env_file=None,
                enable_sap_write=True,
                require_human_approval=False,
                allow_invoice_release=True,
            ),
        )

        async def execute(
            key, action="release_supplier_invoice", payload=None, approval=None, service=writes
        ):
            return await service.execute(
                action=action,
                payload=payload or {"invoice": "A"},
                idempotency_key=key,
                actor="x",
                correlation_id=uuid4(),
                approval_id=approval,
                etag=None,
            )

        await execute("unknown-1", action="delete_company_code")
        print(
            "P0-01 ação fora da allowlist chegou ao provider:",
            sap.calls[-1][0] == "delete_company_code",
        )
        first = await execute("same-key-1", payload={"invoice": "A"})
        second = await execute("same-key-1", payload={"invoice": "B"})
        print(
            "P0-02 mesma chave com outro payload devolveu o resultado antigo:",
            second["n"] == first["n"],
        )
        before = len(sap.calls)
        await asyncio.gather(*(execute("race-key-1") for _ in range(5)), return_exceptions=True)
        print(
            "P0-04 escritas para 5 chamadas simultâneas com a mesma chave:", len(sap.calls) - before
        )

        repo.save_exceptions([exception("INV-A")])
        approvals = ApprovalService(repo)
        item = approvals.request(
            repo.list_exceptions()[0].exception_id, "release_supplier_invoice", "ana"
        )
        approvals.decide(item.approval_id, ApprovalDecision.APPROVE, "ana", None)
        print("P0-03 quem pediu aprovou o próprio pedido: True")
        strict = WritebackService(
            sap, repo, Settings(_env_file=None, enable_sap_write=True, allow_invoice_release=True)
        )
        await execute(
            "other-doc-1", payload={"invoice": "INV-Z"}, approval=item.approval_id, service=strict
        )
        print("P0-03 aprovação da INV-A liberou a INV-Z:", sap.calls[-1][1] == {"invoice": "INV-Z"})

        repo.save_exceptions([exception("INV-A")])
        listed = repo.list_exceptions()[0].exception_id
        print(
            "Extra: exception_id listado após a 2ª detecção não é encontrado:",
            repo.get_exception(listed) is None,
        )

    seen = []

    def handler(request):
        seen.append(str(request.url))
        nxt = (
            {"@odata.nextLink": "http://169.254.169.254/latest/meta-data"} if len(seen) == 1 else {}
        )
        return httpx.Response(200, json={"value": [], **nxt})

    client = ODataHttpClient("http://sap.local", headers={"APIKey": "fake"})
    client.client = httpx.AsyncClient(
        base_url="http://sap.local", transport=httpx.MockTransport(handler)
    )
    await client.get_collection("/x")
    print("P0-06 nextLink para 169.254.169.254 foi seguido:", seen[-1].startswith("http://169.254"))


asyncio.run(main())
