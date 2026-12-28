"""Sanitização de tudo que vai para auditoria, log e resposta de erro.

Duas camadas: chaves fora da allowlist viram hash (o valor não é guardado) e, nos
valores permitidos, padrões de credencial e de dado pessoal são mascarados.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

SAFE_KEYS = {
    "action",
    "aggregate_id",
    "aggregate_type",
    "amount",
    "approval_id",
    "attempts",
    "backorder",
    "billing_document",
    "body",
    "code",
    "command_hash",
    "command_id",
    "correlation_id",
    "count",
    "currency",
    "dealer_id",
    "decision",
    "delivery_id",
    "document_id",
    "documents_processed",
    "error",
    "etag",
    "event_id",
    "event_type",
    "exception_id",
    "exceptions",
    "external_reference",
    "fi_document",
    "from",
    "hash",
    "incident_id",
    "invoice",
    "items",
    "job_id",
    "mode",
    "operation",
    "order_id",
    "path",
    "qty",
    "reason",
    "resource_id",
    "result",
    "revision",
    "root_cause_code",
    "rule_id",
    "scenario",
    "sku",
    "state",
    "status",
    "target",
    "to",
    "total",
    "workflow",
}

_PATTERNS = (
    (re.compile(r"(?i)\b(bearer|basic)\s+[\w.~+/=-]{6,}"), r"\1 [REDACTED]"),
    (re.compile(r"\beyJ[\w-]+\.[\w-]+\.[\w-]*"), "[REDACTED_JWT]"),
    (
        re.compile(
            r"(?i)\b(api[_-]?key|apikey|token|password|passwd|senha|secret|cookie)\b"
            r"([\"']?\s*[=:]\s*[\"']?)[^\s\"'&,;}]+"
        ),
        r"\1\2[REDACTED]",
    ),
    (re.compile(r"(?i)(https?://)[^/\s:@]+:[^/\s@]+@"), r"\1[REDACTED]@"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[REDACTED_EMAIL]"),
    (re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-\d{2}\b"), "[REDACTED_CPF]"),
    (re.compile(r"\b\d{2}\.?\d{3}\.?\d{3}/\d{4}-\d{2}\b"), "[REDACTED_CNPJ]"),
)


def text(value: str, limit: int = 500) -> str:
    for pattern, replacement in _PATTERNS:
        value = pattern.sub(replacement, value)
    return value if len(value) <= limit else value[:limit] + "…"


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def canonical(value: Any) -> str:
    """JSON canônico: a mesma informação gera sempre os mesmos bytes."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def payload(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): payload(item) if key in SAFE_KEYS else {"redacted_sha256": digest(item)[:16]}
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set)):
        return [payload(item) for item in list(value)[:100]]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return text(str(value))


def to_csv(columns: list[str], rows: Iterable[Mapping[str, Any]]) -> str:
    """CSV com proteção contra fórmula: planilhas executam células que começam com ``=+-@``."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(columns)
    for row in rows:
        cells = ["" if row[column] is None else str(row[column]) for column in columns]
        writer.writerow(
            [f"'{c}" if c[:1] in ("=", "+", "-", "@", "\t", "\r") else c for c in cells]
        )
    return out.getvalue()
