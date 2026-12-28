"""Migrations: ``python -m flowguard.migrate [upgrade|current|downgrade <revisão>]``."""

from __future__ import annotations

import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine

FOLDER = Path(__file__).parents[2] / "migrations"


def config(database_url: str) -> Config:
    found = Config()
    found.set_main_option("script_location", str(FOLDER).replace("%", "%%"))
    found.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return found


def upgrade(database_url: str, revision: str = "head") -> None:
    command.upgrade(config(database_url), revision)


def downgrade(database_url: str, revision: str) -> None:
    command.downgrade(config(database_url), revision)


def current(database_url: str) -> str | None:
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            options = {"version_table": "flowguard_schema_version"}
            return MigrationContext.configure(connection, opts=options).get_current_revision()
    finally:
        engine.dispose()


def require_current(database_url: str) -> None:
    """A API não altera schema ao subir: ou ele está na versão certa, ou ela não sobe."""
    head = ScriptDirectory.from_config(config(database_url)).get_current_head()
    found = current(database_url)
    if found != head:
        raise RuntimeError(
            f"Database schema is at {found}, expected {head}. Run: python -m flowguard.migrate"
        )


def main() -> None:
    from flowguard.config import get_settings

    url = get_settings().database_url
    action = sys.argv[1] if len(sys.argv) > 1 else "upgrade"
    if action == "upgrade":
        upgrade(url)
    elif action == "downgrade" and len(sys.argv) == 3:
        downgrade(url, sys.argv[2])
    elif action != "current":
        raise SystemExit(__doc__)
    print("schema:", current(url))


if __name__ == "__main__":
    main()
