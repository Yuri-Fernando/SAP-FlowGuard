"""EXPLAIN (ANALYZE, BUFFERS) das consultas que mais pesam, com a carga sintética padrão.

DATABASE_URL=postgresql+psycopg://... python scripts/explain.py > docs/evidence/explain.txt
"""

import sys

from sqlalchemy import create_engine, text

from flowguard.config import get_settings

DEALER = "(SELECT id FROM flowguard_dealers WHERE code = 'D001')"
QUERIES = {
    "Lista de pedidos de uma concessionária, primeira página": f"""
        SELECT * FROM flowguard_orders WHERE dealer_id = {DEALER}
         ORDER BY requested_at DESC, id DESC LIMIT 26""",
    "Lista de pedidos de todas as concessionárias, primeira página": """
        SELECT * FROM flowguard_orders ORDER BY requested_at DESC, id DESC LIMIT 26""",
    "Próximo job da fila": """
        SELECT * FROM flowguard_jobs
         WHERE (status IN ('PENDING', 'RETRY', 'UNKNOWN') AND next_attempt_at <= now())
            OR (status = 'IN_PROGRESS' AND lease_until < now())
         ORDER BY next_attempt_at LIMIT 1 FOR UPDATE SKIP LOCKED""",
    "Entregas atrasadas (DO003)": """
        SELECT d.order_id FROM flowguard_deliveries d JOIN flowguard_orders o ON o.id = d.order_id
         WHERE d.status IN ('PLANNED', 'SHIPPED') AND d.planned_at < now()""",
}

engine = create_engine(get_settings().database_url)
sys.stdout.reconfigure(encoding="utf-8", newline="\n")
with engine.connect() as connection:
    print(connection.scalar(text("SELECT version()")).split(" on ")[0])
    for table in ("orders", "jobs", "deliveries"):
        size = connection.scalar(text(f"SELECT count(*) FROM flowguard_{table}"))  # noqa: S608
        print(f"flowguard_{table}: {size} linhas")
    connection.rollback()
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as maintenance:
        maintenance.execute(text("ANALYZE"))
    for title, query in QUERIES.items():
        print(f"\n## {title}")
        for line in connection.scalars(text(f"EXPLAIN (ANALYZE, BUFFERS) {query}")):
            print(line)
        connection.rollback()
