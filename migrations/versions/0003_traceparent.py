"""Trace na outbox e no job

Revision: 0003
Previous: 0002
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Nulo nas linhas antigas. Adicionar coluna nula não reescreve a tabela.
    for table in ("flowguard_outbox", "flowguard_jobs"):
        op.add_column(table, sa.Column("traceparent", sa.String(length=55), nullable=True))


def downgrade() -> None:
    for table in ("flowguard_jobs", "flowguard_outbox"):
        op.drop_column(table, "traceparent")
