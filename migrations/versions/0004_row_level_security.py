"""Row-Level Security

Revision: 0004
Previous: 0003

Cria o papel ``flowguard_app``, sem login, que a API assume dentro de cada requisição. A conexão
continua sendo a do dono das tabelas, para o qual as políticas não valem: worker e migração não
mudam. Quem roda esta migração precisa poder criar papéis, ou o papel precisa já existir.

Tabela nova com ``dealer_id`` precisa de política e de GRANT na própria migração. O teste
``test_every_tenant_table_hides_the_other_dealers`` reprova se isso for esquecido.
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

ROLE = "flowguard_app"
OWNED = (
    "commands", "customers", "stock", "orders", "order_items", "deliveries", "delivery_items",
    "invoices", "order_events", "outbox", "jobs",
)  # fmt: skip
# dealer_id nulo é registro da rede inteira; quem pode vê-lo continua decidido na aplicação.
SHARED = ("exceptions", "approvals", "audit_events", "incidents")

# Subconsultas escalares: o PostgreSQL calcula uma vez por consulta, e não uma vez por linha.
SETTING = "(SELECT current_setting('flowguard.scope', true))"
IN_SCOPE = (
    f"{SETTING} = '*' OR dealer_id::text = ANY "
    "((SELECT string_to_array(current_setting('flowguard.scope', true), ','))::text[])"
)


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(f"""
        DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{ROLE}') THEN
                BEGIN
                    CREATE ROLE {ROLE} NOLOGIN;
                EXCEPTION WHEN duplicate_object OR unique_violation THEN
                    NULL;  -- outra migração criou o papel neste instante
                END;
            END IF;
            IF NOT pg_has_role(current_user, '{ROLE}', 'MEMBER') THEN
                EXECUTE format('GRANT {ROLE} TO %I', current_user);
            END IF;
            EXECUTE format('GRANT USAGE ON SCHEMA %I TO {ROLE}', current_schema());
        END $$""")
    op.execute(_each_table("GRANT SELECT, INSERT, UPDATE, DELETE ON %I TO " + ROLE))
    op.execute(f"""
        DO $$ DECLARE name text; BEGIN
            FOR name IN SELECT sequencename FROM pg_sequences
                WHERE schemaname = current_schema() AND sequencename LIKE 'flowguard\\_%'
            LOOP EXECUTE format('GRANT USAGE ON SEQUENCE %I TO {ROLE}', name); END LOOP;
        END $$""")
    for table in OWNED:
        _policy(table, IN_SCOPE)
    for table in SHARED:
        _policy(table, f"dealer_id IS NULL OR {IN_SCOPE}")
    # A nota não tem dealer_id: segue o incidente, que já passa pela política dele.
    _policy(
        "incident_events",
        "EXISTS (SELECT 1 FROM flowguard_incidents i WHERE i.id = incident_id)",
    )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for table in (*OWNED, *SHARED, "incident_events"):
        op.execute(f"DROP POLICY flowguard_tenant ON flowguard_{table}")
        op.execute(f"ALTER TABLE flowguard_{table} DISABLE ROW LEVEL SECURITY")
    # O papel fica: é do servidor inteiro, e outro banco pode estar usando.
    op.execute(_each_table("REVOKE ALL ON %I FROM " + ROLE))


def _policy(table: str, rule: str) -> None:
    op.execute(f"ALTER TABLE flowguard_{table} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY flowguard_tenant ON flowguard_{table} TO {ROLE} "
        f"USING ({rule}) WITH CHECK ({rule})"
    )


def _each_table(statement: str) -> str:
    return f"""
        DO $$ DECLARE name text; BEGIN
            FOR name IN SELECT tablename FROM pg_tables
                WHERE schemaname = current_schema() AND tablename LIKE 'flowguard\\_%'
            LOOP EXECUTE format('{statement}', name); END LOOP;
        END $$"""
