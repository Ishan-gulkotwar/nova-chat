"""Alembic environment: how migrations connect to the database.

Works with the app's async drivers (aiosqlite, asyncpg). The URL comes from
`sqlalchemy.url` when set programmatically (see app/db.py), otherwise from the
app settings, i.e. DATABASE_URL.
"""

import asyncio
from logging.config import fileConfig
from typing import Any

from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from sqlmodel import SQLModel

import app.models  # noqa: F401  (registers every table on SQLModel.metadata)
from alembic import context
from app.config import get_settings
from app.rag.vector_type import EmbeddingType

config = context.config
target_metadata = SQLModel.metadata

# Set up logging only for the `alembic` command line (cmd_opts is None when the app runs
# migrations at startup, where reconfiguring logging would silence uvicorn's loggers).
if config.cmd_opts is not None and config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)


def database_url() -> str:
    return config.get_main_option("sqlalchemy.url") or get_settings().database_url


def render_item(type_: str, obj: Any, autogen_context: Any) -> str | bool:
    """Write our custom column types into migration files with the right imports."""
    if type_ == "type" and isinstance(obj, EmbeddingType):
        autogen_context.imports.add("from app.rag.vector_type import EmbeddingType")
        return "EmbeddingType()"
    return False  # default rendering for everything else


def configure(connection: Connection | None = None, **kwargs: Any) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_item=render_item,
        # SQLite can't ALTER most things in place; batch mode rebuilds the table instead.
        render_as_batch=True,
        compare_type=True,
        **kwargs,
    )


def run_migrations_offline() -> None:
    """`alembic upgrade head --sql`: print the SQL instead of running it."""
    configure(url=database_url(), literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def _run_sync(connection: Connection) -> None:
    configure(connection)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    engine = create_async_engine(database_url(), poolclass=NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(_run_sync)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
