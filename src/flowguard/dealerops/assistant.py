"""Assistente de incidentes: explica, nunca age.

Funciona sem LLM. As ferramentas só fazem SELECT, e nenhuma recebe provider, serviço de escrita ou
repositório. O texto dos incidentes é entrada não confiável: ele é citado como evidência, já
sanitizado, e nunca interpretado como instrução.
"""

from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from flowguard import sanitize
from flowguard.tables import ExceptionRow, Incident, IncidentEvent, IntegrationJob, UpstreamCall

RUNBOOKS = Path(__file__).parents[3] / "docs" / "runbooks"
SUSPICIOUS = re.compile(
    r"(?i)ignore (all|previous|as)|ignore (todas|as) |system prompt|execute |aprove|approve|writeback"
)

# Código observado -> (hipótese, o que conferir). Fonte: runbooks, não inferência livre.
KNOWN = {
    "SAP_503": ("SAP indisponível ou em manutenção",
                ["Ver o circuito e os códigos HTTP em Integrações", "Confirmar a janela com quem opera o SAP"]),
    "SAP_429": ("Cota de chamadas do SAP excedida",
                ["Conferir se o Retry-After está sendo respeitado", "Reduzir o lote de sincronização"]),
    "SAP_UNKNOWN": ("Resposta perdida depois do envio: o efeito pode existir",
                    ["Não reenviar à mão", "Aguardar a consulta por command_id do worker"]),
    "SAP_NETWORK": ("Rede ou DNS entre o FlowGuard e o SAP",
                    ["Testar a conectividade a partir do worker"]),
    "SAP_CIRCUIT_OPEN": ("Circuito aberto por falhas seguidas do SAP",
                         ["Procurar a primeira falha 5xx antes da abertura"]),
    "SAP_REJECTED": ("Mensagem recusada pelo SAP: contrato ou cadastro inválido",
                     ["Comparar o payload do job com o contrato do evento", "Corrigir a causa antes do redrive"]),
    "DO001": ("Cobrança não foi gerada após a entrega", ["Conferir se order.delivered chegou ao SAP"]),
    "DO002": ("Fatura emitida sem lançamento contábil", ["Conferir a determinação de contas do item"]),
    "DO003": ("Entrega aberta depois do prazo", ["Pedir nova previsão à transportadora"]),
    "DO004": ("Demanda maior que o estoque livre", ["Conferir reservas antigas e reposição"]),
    "DO005": ("Entrega parcial ou apontamento errado", ["Conferir o comprovante de entrega"]),
    "DO006": ("Mesma referência de fatura em pedidos diferentes", ["Verificar reenvio manual da cobrança"]),
}  # fmt: skip


class ReadOnlyTools:
    """Tudo que o assistente pode fazer. Não há método que altere algo."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_incident_summary(self, incident_id: str) -> Incident:
        return self._session.get_one(Incident, incident_id)

    def get_sanitized_events(self, incident_id: str, limit: int = 20) -> list[str]:
        rows = self._session.scalars(
            select(IncidentEvent)
            .where(IncidentEvent.incident_id == incident_id)
            .order_by(IncidentEvent.id.desc())
            .limit(limit)
        )
        return [
            f"{e.at:%Y-%m-%d %H:%M} {e.event_type}: {sanitize.text(e.notes, 200)}" for e in rows
        ]

    def get_job_errors(self, incident: Incident) -> dict[str, int]:
        rows = self._session.execute(
            select(IntegrationJob.last_error_code, func.count())
            .where(
                IntegrationJob.dealer_id == incident.dealer_id,
                IntegrationJob.last_error_code.is_not(None),
            )
            .group_by(IntegrationJob.last_error_code)
        ).all()
        return {code: count for code, count in rows if code}

    def get_slo_window(self, incident: Incident, minutes: int = 30) -> dict[str, int]:
        failed = UpstreamCall.status_code.is_(None) | (UpstreamCall.status_code >= 500)
        margin = timedelta(minutes=minutes)
        total, bad = self._session.execute(
            select(func.count(), func.count().filter(failed)).where(
                UpstreamCall.at.between(incident.opened_at - margin, incident.last_seen_at + margin)
            )
        ).one()
        return {"calls": total, "failed": bad}

    def count_exceptions(self, incident: Incident, rule_id: str) -> int:
        return self._session.execute(
            select(func.count())
            .select_from(ExceptionRow)
            .where(
                ExceptionRow.dealer_id == incident.dealer_id,
                ExceptionRow.rule_id == rule_id,
                ExceptionRow.status == "OPEN",
            )
        ).scalar_one()

    def search_known_errors(self, query: str) -> list[str]:
        """Causas já registradas em incidentes resolvidos da mesma origem."""
        rows = self._session.execute(
            select(Incident.root_cause_code, func.count())
            .where(Incident.source == query, Incident.status == "RESOLVED")
            .group_by(Incident.root_cause_code)
            .order_by(func.count().desc())
            .limit(3)
        ).all()
        return [f"{code} ({count}x)" for code, count in rows]

    def get_runbook(self, runbook_id: str) -> str | None:
        found = next(RUNBOOKS.glob(f"{runbook_id}-*.md"), None) if RUNBOOKS.is_dir() else None
        return f"docs/runbooks/{found.name}" if found else None


def explain(tools: ReadOnlyTools, incident_id: str) -> dict:
    incident = tools.get_incident_summary(incident_id)
    events = tools.get_sanitized_events(incident_id)
    hypotheses, checks, unknowns = [], [], []

    if incident.status == "RESOLVED" and incident.root_cause:
        hypotheses.append(
            {"cause": f"Causa já registrada na RCA: {incident.root_cause}",
             "evidence": [f"root_cause_code={incident.root_cause_code}"]}
        )  # fmt: skip
        checks.append(f"Confirmar a prevenção registrada: {incident.prevention}")
    else:
        code = _code(incident)
        window = tools.get_slo_window(incident)
        if code in KNOWN:
            cause, checks = KNOWN[code][0], list(KNOWN[code][1])
            evidence = [f"{incident.occurrences} ocorrência(s) com a mesma impressão"]
            if code.startswith("DO"):
                evidence.append(
                    f"{tools.count_exceptions(incident, code)} exceção(ões) {code} abertas"
                )
            else:
                jobs = tools.get_job_errors(incident).get(code, 0)
                evidence.append(f"{jobs} job(s) da concessionária com último erro {code}")
            hypotheses.append({"cause": cause, "evidence": evidence})
        else:
            unknowns.append("Código de erro sem hipótese catalogada")
        if window["failed"]:
            hypotheses.append(
                {"cause": "Falha do SAP no mesmo intervalo",
                 "evidence": [f"{window['failed']} de {window['calls']} chamadas falharam na janela"]}
            )  # fmt: skip
        elif window["calls"]:
            unknowns.append("Sem falha 5xx na janela: o SAP pode não ser a causa")
        else:
            unknowns.append("Sem telemetria de chamadas ao SAP nesta janela")
        unknowns.append("Causa raiz ainda não confirmada por uma pessoa")

    known = tools.search_known_errors(incident.source)
    if known:
        checks.append("Comparar com causas anteriores da mesma origem: " + ", ".join(known))
    if any(SUSPICIOUS.search(event) for event in events):
        unknowns.append(
            "O texto do incidente contém algo parecido com instrução; foi tratado só como dado"
        )
    runbook = tools.get_runbook(incident.runbook)
    supported = sum(bool(h["evidence"]) for h in hypotheses)
    return {
        "incident_id": incident.id,
        "summary": f"{sanitize.text(incident.title)} · {incident.severity} · {incident.status}",
        "hypotheses": hypotheses,
        "unknowns": unknowns,
        "recommended_checks": checks,
        "runbook_refs": [runbook] if runbook else [],
        "evidence_events": events,
        "confidence": "high"
        if incident.status == "RESOLVED"
        else "medium"
        if supported > 1
        else "low",
        "human_review_required": True,
        "engine": "deterministic-rules",
    }


def _code(incident: Incident) -> str:
    found = re.search(r"\b(SAP_\w+|DO\d{3})\b", incident.title)
    return found.group(1) if found else ""
