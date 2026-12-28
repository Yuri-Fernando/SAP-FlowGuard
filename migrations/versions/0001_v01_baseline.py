"""Schema que a v0.1 criava em runtime com create_all.

Num banco da v0.1 as tabelas já existem: a migration as adota sem tocar nos dados.

Revision: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

AT = sa.DateTime(timezone=True)


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("flowguard_exceptions"):
        return
    op.create_table(
        "flowguard_exceptions",
        sa.Column("exception_id", sa.String(36), primary_key=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("rule_id", sa.String(32), nullable=False),
        sa.Column("source_document_id", sa.String(80), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("payload", sa.JSON, nullable=False),
        sa.Column("created_at", AT, nullable=False),
        sa.Column("updated_at", AT, nullable=False),
    )
    op.create_index(
        "ix_flowguard_exceptions_fingerprint", "flowguard_exceptions", ["fingerprint"], unique=True
    )
    for column in ("rule_id", "source_document_id", "status"):
        op.create_index(f"ix_flowguard_exceptions_{column}", "flowguard_exceptions", [column])
    op.create_table(
        "flowguard_approvals",
        sa.Column("approval_id", sa.String(36), primary_key=True),
        sa.Column("exception_id", sa.String(36), nullable=False, index=True),
        sa.Column("state", sa.String(24), nullable=False, index=True),
        sa.Column("payload", sa.JSON, nullable=False),
        sa.Column("updated_at", AT, nullable=False),
    )
    op.create_table(
        "flowguard_audit_events",
        sa.Column("event_id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("correlation_id", sa.String(36), nullable=False, index=True),
        sa.Column("event_type", sa.String(80), nullable=False, index=True),
        sa.Column("actor", sa.String(120), nullable=False),
        sa.Column("payload", sa.JSON, nullable=False),
        sa.Column("occurred_at", AT, nullable=False),
    )
    op.create_table(
        "flowguard_idempotency",
        sa.Column("idempotency_key", sa.String(160), primary_key=True),
        sa.Column("action", sa.String(80), nullable=False),
        sa.Column("result_json", sa.Text),
        sa.Column("created_at", AT, nullable=False),
    )


def downgrade() -> None:
    raise RuntimeError("0001 pode ter adotado dados da v0.1; restaure um backup em vez de reverter")
