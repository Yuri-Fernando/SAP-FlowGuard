"""Rastreamento distribuído: requisição -> outbox -> worker -> SAP num trace só.

O ``traceparent`` (W3C) viaja na linha da outbox e do job, então o trace sobrevive à fila, a uma
queda do worker e ao SQS. Sem coletor, só o identificador é propagado e nada é exportado.

Atributos de span levam rota, operação, código e desfecho. Nunca concessionária, pessoa, pedido
ou documento: quem precisa disso parte do ``correlation_id`` na auditoria, que tem controle de
acesso.
"""

from __future__ import annotations

import logging
import re
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from opentelemetry import context, trace
from opentelemetry.trace import (
    NonRecordingSpan,
    Span,
    SpanContext,
    SpanKind,
    Status,
    StatusCode,
    TraceFlags,
)

log = logging.getLogger("flowguard.telemetry")
TRACEPARENT = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")
_provider: Any = None  # próprio, e não o global do SDK, que só aceita ser definido uma vez


def setup(service: str, endpoint: str | None = None, *, processor: Any = None) -> bool:
    """Liga a exportação. Devolve False, sem quebrar o processo, se o extra não está instalado."""
    global _provider
    if not endpoint and processor is None:  # o Compose passa texto vazio quando está desligado
        return False
    try:
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        if processor is None:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

            exporter = OTLPSpanExporter(endpoint=f"{(endpoint or '').rstrip('/')}/v1/traces")
            processor = BatchSpanProcessor(exporter)
    except ImportError:
        log.warning('tracing is off: install the "otel" extra')
        return False
    shutdown()
    _provider = TracerProvider(resource=Resource.create({"service.name": service}))
    _provider.add_span_processor(processor)
    return True


def shutdown() -> None:
    """Envia o que falta e desliga."""
    global _provider
    if _provider is not None:
        _provider.shutdown()
        _provider = None


def parse(traceparent: str | None) -> SpanContext | None:
    found = TRACEPARENT.match(traceparent or "")
    if not found:
        return None
    trace_id, span_id, flags = (int(part, 16) for part in found.groups())
    parent = SpanContext(trace_id, span_id, is_remote=True, trace_flags=TraceFlags(flags))
    return parent if parent.is_valid else None


def current() -> str | None:
    """``traceparent`` do span ativo, para gravar na outbox ou enviar num cabeçalho."""
    found = trace.get_current_span().get_span_context()
    if not found.is_valid:
        return None
    return f"00-{found.trace_id:032x}-{found.span_id:016x}-{found.trace_flags:02x}"


@contextmanager
def span(
    name: str, kind: SpanKind = SpanKind.INTERNAL, *, parent: str | None = None, **attributes: Any
) -> Iterator[Span]:
    """Abre um span filho de ``parent``, se informado, ou do span ativo."""
    remote = parse(parent)
    base = trace.set_span_in_context(NonRecordingSpan(remote)) if remote else context.get_current()
    if _provider is None:
        # Sem exportador, repassa o pai. Sem pai, cria um identificador, para haver o que propagar.
        inherited = trace.get_current_span(base).get_span_context()
        if not inherited.is_valid:
            inherited = SpanContext(
                int(secrets.token_hex(16), 16), int(secrets.token_hex(8), 16), is_remote=False
            )
        found: Span = NonRecordingSpan(inherited)
    else:
        found = _provider.get_tracer("flowguard").start_span(
            name, context=base, kind=kind, attributes=attributes
        )
    # O padrão do SDK grava a mensagem da exceção, que pode ter endereço ou dado do SAP.
    with trace.use_span(
        found, end_on_exit=True, record_exception=False, set_status_on_exception=False
    ):
        try:
            yield found
        except BaseException as error:
            found.set_status(Status(StatusCode.ERROR, type(error).__name__))
            raise
