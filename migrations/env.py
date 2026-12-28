from alembic import context
from sqlalchemy import create_engine, pool

from flowguard.tables import Base


def ours(obj, name, type_, reflected, compare_to) -> bool:
    """O n8n divide o mesmo banco local: só tabelas ``flowguard_*`` nos pertencem."""
    table = obj if type_ == "table" else getattr(obj, "table", None)
    return table is None or table.name.startswith("flowguard_")


engine = create_engine(context.config.get_main_option("sqlalchemy.url"), poolclass=pool.NullPool)
with engine.connect() as connection:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        include_object=ours,
        version_table="flowguard_schema_version",
        render_as_batch=connection.dialect.name == "sqlite",
    )
    with context.begin_transaction():
        context.run_migrations()
