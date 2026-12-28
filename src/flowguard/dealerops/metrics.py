"""Indicadores calculados em SQL. Cada função documenta numerador e denominador.

O escopo de concessionárias entra sempre como parâmetro. ``None`` = todas.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from flowguard.dealerops.clock import business_now

PERIODS = {"7d": 7, "30d": 30, "90d": 90, "all": 3650}
SCOPE = "(CAST(:dealers AS uuid[]) IS NULL OR {c}.dealer_id = ANY(CAST(:dealers AS uuid[])))"


def _in_scope(alias: str) -> str:
    return SCOPE.format(c=alias)


def window(session: Session, period: str) -> tuple[datetime, datetime]:
    end = business_now(session)
    return end - timedelta(days=PERIODS[period]), end


def _run(session: Session, sql: str, scope: list[str] | None, **params: Any) -> list[dict]:
    rows = session.execute(text(sql), {"dealers": scope, **params}).mappings()
    return [dict(row) for row in rows]


def overview(session: Session, scope: list[str] | None, period: str) -> dict:
    start, end = window(session, period)
    orders = _run(session, f"""
        SELECT count(*) AS order_count,
               coalesce(sum(o.total) FILTER (WHERE o.status <> 'CANCELLED'), 0) AS gross_total,
               count(*) FILTER (WHERE o.status NOT IN ('DELIVERED','CANCELLED')) AS open_orders,
               count(*) FILTER (WHERE o.status = 'BACKORDER') AS backorders,
               count(*) FILTER (WHERE EXISTS (SELECT 1 FROM flowguard_invoices i
                                               WHERE i.order_id = o.id)) AS billed_orders,
               -- Elegível: pedido não cancelado. Conta PEDIDOS com exceção aberta, não exceções.
               count(*) FILTER (WHERE o.status <> 'CANCELLED') AS eligible_orders,
               count(*) FILTER (WHERE o.status <> 'CANCELLED' AND EXISTS (
                   SELECT 1 FROM flowguard_exceptions e
                    WHERE e.order_id = o.id AND e.status = 'OPEN')) AS orders_with_exception
          FROM flowguard_orders o
         WHERE {_in_scope("o")} AND o.requested_at > :start AND o.requested_at <= :end
        """, scope, start=start, end=end)[0]  # fmt: skip
    # Só entregas concluídas no período; as abertas não contam como no prazo nem como atrasadas.
    delivery = _run(session, f"""
        SELECT count(*) AS completed,
               count(*) FILTER (WHERE d.actual_at <= d.planned_at) AS on_time,
               avg(extract(epoch FROM d.actual_at - o.validated_at)) / 86400 AS lead_time_days
          FROM flowguard_deliveries d JOIN flowguard_orders o ON o.id = d.order_id
         WHERE {_in_scope("d")} AND d.status = 'DELIVERED'
           AND d.actual_at > :start AND d.actual_at <= :end
        """, scope, start=start, end=end)[0]  # fmt: skip
    risk = _run(session, f"""
        SELECT count(*) AS open_exceptions,
               coalesce(sum(CAST(e.payload->>'amount_at_risk' AS numeric)), 0) AS amount_at_risk
          FROM flowguard_exceptions e
         WHERE e.dealer_id IS NOT NULL AND {_in_scope("e")} AND e.status = 'OPEN'
        """, scope)[0]  # fmt: skip
    return {
        "period": period, "from": start, "to": end,
        **orders,
        "exception_rate": _ratio(orders["orders_with_exception"], orders["eligible_orders"]),
        "deliveries_completed": delivery["completed"],
        "on_time_delivery": _ratio(delivery["on_time"], delivery["completed"]),
        "lead_time_days": delivery["lead_time_days"],
        **risk,
        **incident_times(session, scope, period),
        **backlog(session, scope),
    }  # fmt: skip


def _ratio(part: int, whole: int) -> float | None:
    return part / whole if whole else None  # sem denominador é "sem dado", não zero


def incident_times(session: Session, scope: list[str] | None, period: str) -> dict:
    """MTTA/MTTR em minutos. MTTR usa só incidentes RESOLVIDOS no período; abertos ficam à parte."""
    start, end = window(session, period)
    return _run(session, f"""
        SELECT count(*) FILTER (WHERE i.status <> 'RESOLVED') AS open_incidents,
               count(*) FILTER (WHERE i.resolved_at > :start AND i.resolved_at <= :end)
                   AS resolved_incidents,
               avg(extract(epoch FROM i.resolved_at - i.opened_at) / 60)
                   FILTER (WHERE i.resolved_at > :start AND i.resolved_at <= :end) AS mttr_minutes,
               avg(extract(epoch FROM i.acknowledged_at - i.opened_at) / 60)
                   FILTER (WHERE i.acknowledged_at > :start AND i.acknowledged_at <= :end)
                   AS mtta_minutes
          FROM flowguard_incidents i WHERE {_in_scope("i")}
        """, scope, start=start, end=end)[0]  # fmt: skip


def backlog(session: Session, scope: list[str] | None) -> dict:
    now = business_now(session)
    return _run(session, f"""
        SELECT count(*) FILTER (WHERE j.status IN ('PENDING','RETRY','UNKNOWN','IN_PROGRESS'))
                   AS integration_backlog,
               extract(epoch FROM CAST(:now AS timestamptz) - min(j.created_at)
                   FILTER (WHERE j.status IN ('PENDING','RETRY','UNKNOWN','IN_PROGRESS')))
                   AS backlog_age_seconds,
               count(*) FILTER (WHERE j.status = 'DEAD') AS dead_letters,
               max(j.finished_at) FILTER (WHERE j.status = 'SUCCEEDED' AND j.synthetic)
                   AS last_seeded_sync,
               max(j.finished_at) FILTER (WHERE j.status = 'SUCCEEDED' AND NOT j.synthetic)
                   AS last_live_sync
          FROM flowguard_jobs j WHERE {_in_scope("j")}
        """, scope, now=now)[0]  # fmt: skip


def timeseries(session: Session, scope: list[str] | None, period: str, group_by: str) -> list[dict]:
    start, end = window(session, period)
    if period == "all":
        start = end - timedelta(days=120)
    return _run(session, f"""
        SELECT to_char(b.bucket, 'YYYY-MM-DD') AS bucket,
               (SELECT count(*) FROM flowguard_orders o WHERE {_in_scope("o")}
                   AND date_trunc(:unit, o.requested_at, 'UTC') = b.bucket) AS orders,
               (SELECT count(*) FROM flowguard_deliveries d WHERE {_in_scope("d")}
                   AND date_trunc(:unit, d.actual_at, 'UTC') = b.bucket) AS deliveries,
               (SELECT count(*) FROM flowguard_incidents i WHERE {_in_scope("i")}
                   AND date_trunc(:unit, i.opened_at, 'UTC') = b.bucket) AS incidents
          FROM generate_series(date_trunc(:unit, CAST(:start AS timestamptz), 'UTC'),
                               date_trunc(:unit, CAST(:end AS timestamptz), 'UTC'),
                               CAST('1 ' || :unit AS interval), 'UTC') AS b(bucket)
         ORDER BY b.bucket
        """, scope, start=start, end=end, unit=group_by)  # fmt: skip


def funnel(session: Session, scope: list[str] | None, period: str) -> list[dict]:
    """Quantos pedidos do período CHEGARAM a cada etapa (pela linha do tempo, não pelo estado)."""
    start, end = window(session, period)
    row = _run(session, f"""
        SELECT count(*) AS "Pedido",
               count(*) FILTER (WHERE EXISTS (SELECT 1 FROM flowguard_order_events v
                   WHERE v.order_id = o.id AND v.event_type = 'ORDER_ALLOCATED')) AS "Alocado",
               count(*) FILTER (WHERE EXISTS (SELECT 1 FROM flowguard_deliveries d
                   WHERE d.order_id = o.id AND d.status = 'DELIVERED')) AS "Entregue",
               count(*) FILTER (WHERE EXISTS (SELECT 1 FROM flowguard_invoices i
                   WHERE i.order_id = o.id)) AS "Faturado",
               count(*) FILTER (WHERE EXISTS (SELECT 1 FROM flowguard_invoices i
                   WHERE i.order_id = o.id AND i.fi_document IS NOT NULL)) AS "Contabilizado"
          FROM flowguard_orders o
         WHERE {_in_scope("o")} AND o.requested_at > :start AND o.requested_at <= :end
        """, scope, start=start, end=end)[0]  # fmt: skip
    return [{"stage": stage, "orders": count} for stage, count in row.items()]


def dealers(session: Session, scope: list[str] | None, period: str) -> list[dict]:
    start, end = window(session, period)
    return _run(session, f"""
        SELECT x.dealer_id, x.code, x.name, x.region,
               count(o.id) AS orders,
               coalesce(sum(o.total) FILTER (WHERE o.status <> 'CANCELLED'), 0) AS gross_total,
               (SELECT avg(CASE WHEN d.actual_at <= d.planned_at THEN 1.0 ELSE 0.0 END)
                  FROM flowguard_deliveries d
                 WHERE d.dealer_id = x.dealer_id AND d.status = 'DELIVERED'
                   AND d.actual_at > :start AND d.actual_at <= :end) AS on_time_delivery,
               (SELECT coalesce(sum(CAST(e.payload->>'amount_at_risk' AS numeric)), 0)
                  FROM flowguard_exceptions e
                 WHERE e.dealer_id = x.dealer_id AND e.status = 'OPEN') AS amount_at_risk
          FROM (SELECT id AS dealer_id, code, name, region FROM flowguard_dealers) x
          LEFT JOIN flowguard_orders o ON o.dealer_id = x.dealer_id
               AND o.requested_at > :start AND o.requested_at <= :end
         WHERE {_in_scope("x")}
         GROUP BY x.dealer_id, x.code, x.name, x.region ORDER BY gross_total DESC, x.code
        """, scope, start=start, end=end)  # fmt: skip


def errors(session: Session, scope: list[str] | None, period: str) -> dict:
    start, end = window(session, period)
    return {
        "exceptions": _run(session, f"""
            SELECT e.rule_id, count(*) AS open, count(DISTINCT e.order_id) AS orders,
                   min(e.payload->>'recommended_action') AS action,
                   sum(CAST(e.payload->>'amount_at_risk' AS numeric)) AS amount_at_risk
              FROM flowguard_exceptions e
             WHERE e.dealer_id IS NOT NULL AND {_in_scope("e")} AND e.status = 'OPEN'
             GROUP BY e.rule_id ORDER BY e.rule_id""", scope),
        "root_causes": _run(session, f"""
            SELECT i.root_cause_code AS code, count(*) AS incidents,
                   avg(extract(epoch FROM i.resolved_at - i.opened_at) / 60) AS mttr_minutes
              FROM flowguard_incidents i
             WHERE {_in_scope("i")} AND i.resolved_at > :start AND i.resolved_at <= :end
             GROUP BY 1 ORDER BY 2 DESC, 1""", scope, start=start, end=end),
        "severities": _run(session, f"""
            SELECT i.severity, i.status, count(*) AS incidents FROM flowguard_incidents i
             WHERE {_in_scope("i")} AND (i.status <> 'RESOLVED' OR i.resolved_at > :start)
             GROUP BY 1, 2 ORDER BY 1, 2""", scope, start=start),
    }  # fmt: skip


def workers(session: Session, alive_seconds: int = 30) -> dict:
    """Workers vistos há pouco e o pior circuito entre eles. Sem worker vivo, é ``unknown``."""
    rows = _run(session, """
        SELECT id, circuit, seen_at,
               seen_at > clock_timestamp() - make_interval(secs => :alive) AS alive
          FROM flowguard_workers ORDER BY seen_at DESC LIMIT 20""",
        None, alive=alive_seconds)  # fmt: skip
    states = {row["circuit"] for row in rows if row["alive"]}
    worst = next((s for s in ("open", "half-open", "closed") if s in states), "unknown")
    return {"circuit": worst, "alive": sum(row["alive"] for row in rows), "items": rows}


def upstream(session: Session, minutes: int = 720) -> dict:
    """Saúde da integração na janela. Percentis sobre as chamadas observadas, não sobre médias.

    Disponibilidade (SLI): minutos bons / minutos com tráfego. Minuto bom tem menos de 1% de
    chamadas com 5xx ou sem resposta. 429 é cota, aparece no código HTTP e não conta aqui.
    """
    now = business_now(session)
    params = {"start": now - timedelta(minutes=minutes), "end": now}
    summary = _run(session, """
        WITH calls AS (SELECT *, (status_code IS NULL OR status_code >= 500) AS failed
                         FROM flowguard_upstream_calls WHERE at > :start AND at <= :end),
             minutes AS (SELECT date_trunc('minute', at) AS m, avg(CAST(failed AS int)) AS rate
                           FROM calls GROUP BY 1)
        SELECT count(*) AS calls, count(*) FILTER (WHERE failed) AS failed_calls,
               bool_or(synthetic) AS has_synthetic, max(at) AS last_call_at,
               percentile_cont(0.50) WITHIN GROUP (ORDER BY latency_ms) AS p50_ms,
               percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_ms,
               percentile_cont(0.99) WITHIN GROUP (ORDER BY latency_ms) AS p99_ms,
               (SELECT avg(CASE WHEN rate < 0.01 THEN 1.0 ELSE 0.0 END) FROM minutes)
                   AS availability
          FROM calls""", None, **params)[0]  # fmt: skip
    codes = _run(session, """
        SELECT coalesce(CAST(status_code AS text), 'sem resposta') AS status, count(*) AS calls
          FROM flowguard_upstream_calls WHERE at > :start AND at <= :end
         GROUP BY 1 ORDER BY 2 DESC""", None, **params)  # fmt: skip
    series = _run(session, """
        SELECT to_char(date_bin('30 minutes', at, CAST(:start AS timestamptz)), 'HH24:MI')
                   AS bucket,
               date_bin('30 minutes', at, CAST(:start AS timestamptz)) AS at,
               count(*) AS calls,
               count(*) FILTER (WHERE status_code IS NULL OR status_code >= 500) AS failed,
               percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_ms
          FROM flowguard_upstream_calls WHERE at > :start AND at <= :end
         GROUP BY 1, 2 ORDER BY 2""", None, **params)  # fmt: skip
    return {"window_minutes": minutes, **summary, "codes": codes, "series": series}
