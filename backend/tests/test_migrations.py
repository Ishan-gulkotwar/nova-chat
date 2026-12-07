"""Migrations: the schema they build must match the models, and old databases are adopted."""

import sqlite3
from pathlib import Path

import anyio
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel

import app.models  # noqa: F401  (registers every table on SQLModel.metadata)
from app.config import Settings
from app.db import migrate
from app.main import create_app


async def _diff_and_tables(url: str) -> tuple[list, set[str], str | None]:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as connection:

            def inspect_sync(sync_connection):
                context = MigrationContext.configure(
                    sync_connection, opts={"compare_type": True, "render_as_batch": True}
                )
                diff = compare_metadata(context, SQLModel.metadata)
                tables = set(inspect(sync_connection).get_table_names())
                return diff, tables, context.get_current_revision()

            return await connection.run_sync(inspect_sync)
    finally:
        await engine.dispose()


def test_migrations_match_the_models(app: FastAPI) -> None:
    """If this fails, a model changed without a migration: run `alembic revision --autogenerate`."""
    with TestClient(app):  # startup runs the migrations
        pass
    url = app.state.settings.database_url
    diff, tables, revision = anyio.run(_diff_and_tables, url)
    assert diff == []
    assert {"user", "conversation", "message", "document", "document_chunk", "alembic_version"} <= tables
    assert revision is not None


def test_pre_migration_database_is_adopted(tmp_path: Path) -> None:
    """A Phase 7 database (tables, no alembic_version) keeps its data and gets stamped."""
    url = f"sqlite+aiosqlite:///{tmp_path / 'old.db'}"

    async def create_old_schema() -> None:
        engine = create_async_engine(url)
        async with engine.begin() as connection:
            await connection.run_sync(SQLModel.metadata.create_all)
        await engine.dispose()

    anyio.run(create_old_schema)
    with sqlite3.connect(tmp_path / "old.db") as db:
        db.execute(
            "INSERT INTO user (id, email, name, password_hash, role, is_active, created_at) "
            "VALUES ('u1', 'old@example.com', '', 'x', 'ADMIN', 1, '2026-01-01 00:00:00')"
        )

    migrate(url)
    migrate(url)  # running again on every startup is a no-op

    _, tables, revision = anyio.run(_diff_and_tables, url)
    assert "alembic_version" in tables
    assert revision is not None
    with sqlite3.connect(tmp_path / "old.db") as db:
        assert db.execute("SELECT email FROM user").fetchall() == [("old@example.com",)]

    settings = Settings(
        _env_file=None,  # ignore backend/.env: tests must not depend on your real settings or keys
        environment="test",
        database_url=url,
        secret_key="test-secret-key-that-is-long-enough-123",  # type: ignore[arg-type]
        ollama_enabled=False,
    )
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/health").status_code == 200
