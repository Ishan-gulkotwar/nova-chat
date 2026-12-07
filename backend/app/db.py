"""Database engine, session factory and FastAPI session dependency.

We use SQLAlchemy's async engine (through SQLModel), so database calls never
block the event loop. That matters here: one slow query must not stall every
other user's streaming reply.
"""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated, Any

import anyio
from alembic.config import Config
from fastapi import Depends, Request
from sqlalchemy import event, inspect
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlmodel.ext.asyncio.session import AsyncSession

from alembic import command

SessionMaker = async_sessionmaker[AsyncSession]


def create_engine(database_url: str, echo: bool = False, pooled: bool = True) -> AsyncEngine:
    # pooled=False is for tests: test clients may run each request on a new event loop,
    # and asyncpg connections can't be reused across loops. Real servers keep the pool.
    engine = create_async_engine(database_url, echo=echo, **({} if pooled else {"poolclass": NullPool}))

    if engine.dialect.name == "sqlite":
        # SQLite ignores foreign keys unless asked, per connection.
        @event.listens_for(engine.sync_engine, "connect")
        def _enable_sqlite_foreign_keys(dbapi_connection: Any, _record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


def create_sessionmaker(engine: AsyncEngine) -> SessionMaker:
    # expire_on_commit=False: objects stay usable after commit (no surprise
    # lazy reloads, which async sessions can't do implicitly).
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


# Revision that matches the schema of databases created before Alembic was added.
BASELINE_REVISION = "0001"
ALEMBIC_INI = Path(__file__).resolve().parent.parent / "alembic.ini"


def _alembic_config(database_url: str) -> Config:
    config = Config(str(ALEMBIC_INI))
    # Escape % because Alembic's config file format treats it as interpolation.
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return config


def migrate(database_url: str) -> None:
    """Bring the database schema up to date. Safe to run on every startup.

    A database created before migrations existed (tables, but no `alembic_version`)
    is first "stamped" at the baseline revision: Alembic records that the baseline
    is already applied instead of trying to create tables that already exist.
    """
    config = _alembic_config(database_url)
    tables = asyncio.run(_table_names(database_url))
    if "alembic_version" not in tables and "conversation" in tables:
        command.stamp(config, BASELINE_REVISION)
    command.upgrade(config, "head")


async def _table_names(database_url: str) -> set[str]:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return set(await connection.run_sync(lambda sync: inspect(sync).get_table_names()))
    finally:
        await engine.dispose()


async def init_db(engine: AsyncEngine) -> None:
    """Run migrations at startup (in a worker thread: Alembic drives its own event loop)."""
    await anyio.to_thread.run_sync(migrate, engine.url.render_as_string(hide_password=False))


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session per request, closed afterwards."""
    sessionmaker: SessionMaker = request.app.state.sessionmaker
    async with sessionmaker() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]
