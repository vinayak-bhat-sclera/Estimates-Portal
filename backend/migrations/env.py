"""Alembic environment.

The URL comes from the application's own settings, not from ``alembic.ini`` — one
source of truth, so a migration can never be run against a different database than
the app is using. Set ``ESTIMATES_DATABASE_URL`` (or put it in ``.env``) and both
follow it.

``compare_type=True`` matters here specifically: this project moved JSON to JSONB and
naive timestamps to TIMESTAMPTZ, and without it autogenerate would have reported "no
changes" for exactly the alterations that were the point of the move.
"""
from __future__ import annotations

import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

# The app package lives one directory up from migrations/.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import models  # noqa: F401,E402  (import registers every table on Base)
from app.config import settings  # noqa: E402
from app.database import Base  # noqa: E402

config = context.config
config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _include_object(obj, name, type_, reflected, compare_to):
    """Keep Alembic's hands off tables it does not own."""
    if type_ == "table" and name in {"spatial_ref_sys"}:
        return False
    return True


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
        include_object=_include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
            include_object=_include_object,
            # SQLite cannot ALTER most things in place; batch mode rebuilds the table
            # instead. Harmless on PostgreSQL, and it keeps one migration file
            # runnable against both.
            render_as_batch=connection.dialect.name == "sqlite",
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
