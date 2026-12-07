"""Shared pytest fixtures. pytest loads this file automatically."""

import hashlib
import os
import re
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import anyio
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.conversations import get_embedder
from app.api.providers import get_registry
from app.config import Settings
from app.main import create_app
from app.providers import ChatMessage, LLMProvider, ModelInfo, ProviderError, StreamItem, ToolSpec
from app.providers.registry import ProviderRegistry, RegisteredProvider
from app.rag.embeddings import Embedder

# Run the whole suite against Postgres + pgvector by setting e.g.
#   TEST_DATABASE_URL=postgresql+asyncpg://postgres@localhost:5432/nova_test
# Otherwise each test gets its own temporary SQLite file.
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")


class FakeProvider(LLMProvider):
    """Deterministic stand-in for a real LLM. Records what it was asked.

    `script` lets a test play out a tool-using conversation: each call to
    stream_chat pops the next list of items (text chunks and/or ToolCalls).
    When the script runs out, it falls back to `chunks`.
    """

    name = "fake"

    def __init__(self, chunks: list[str] | None = None, fail: bool = False) -> None:
        self.chunks = chunks if chunks is not None else ["Hello", ", ", "world"]
        self.fail = fail
        self.script: list[list[StreamItem]] = []
        self.calls: list[tuple[str, list[ChatMessage]]] = []
        self.tools_offered: list[list[ToolSpec] | None] = []

    async def list_models(self) -> list[ModelInfo]:
        if self.fail:
            raise ProviderError("Could not connect to Ollama")
        return [ModelInfo(id="fake-model", name="fake-model", provider=self.name)]

    async def stream_chat(
        self, model: str, messages: list[ChatMessage], tools: list[ToolSpec] | None = None
    ) -> AsyncIterator[StreamItem]:
        self.calls.append((model, list(messages)))
        self.tools_offered.append(tools)
        items: list[StreamItem] = self.script.pop(0) if self.script else list(self.chunks)
        for item in items:
            yield item
        if self.fail:
            raise ProviderError("model crashed")


class FakeEmbedder(Embedder):
    """Deterministic embeddings: each word is hashed into one of 256 dimensions.

    Texts that share words get similar vectors, so similarity search behaves
    realistically in tests without a real embedding model.
    """

    model = "fake-embed"
    dimensions = 256

    def __init__(self) -> None:
        self.fail = False
        self.calls: list[list[str]] = []

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        if self.fail:
            raise ProviderError("Could not connect to the embedding model")
        self.calls.append(texts)
        vectors = []
        for text in texts:
            vector = [0.0] * self.dimensions
            for word in re.findall(r"[a-z0-9]+", text.lower()):
                vector[int(hashlib.md5(word.encode()).hexdigest(), 16) % self.dimensions] += 1.0
            vectors.append(vector)
        return vectors


async def _reset_postgres(url: str) -> None:
    """Start every Postgres test from an empty database; the app's migrations rebuild it."""
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(url)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    await engine.dispose()


@pytest.fixture
def app(tmp_path: Path) -> FastAPI:
    """A fresh app with an empty database for each test."""
    if TEST_DATABASE_URL:
        anyio.run(_reset_postgres, TEST_DATABASE_URL)
    settings = Settings(
        _env_file=None,  # ignore backend/.env: tests must not depend on your real settings or keys
        environment="test",
        database_url=TEST_DATABASE_URL or f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        secret_key="test-secret-key-that-is-long-enough-123",  # type: ignore[arg-type]
        ollama_enabled=False,  # never call a real Ollama from tests
    )
    return create_app(settings)


@pytest.fixture
def provider(app: FastAPI) -> FakeProvider:
    """A fake LLM registered as provider "fake", swapped in via dependency overrides."""
    fake = FakeProvider()
    registry = ProviderRegistry([RegisteredProvider(id="fake", name="Fake", kind="fake", provider=fake)])
    app.dependency_overrides[get_registry] = lambda: registry
    return fake


PASSWORD = "correct horse battery staple"


def register(client: TestClient, email: str, password: str = PASSWORD) -> str:
    """Create an account and return its access token."""
    response = client.post("/api/auth/register", json={"email": email, "password": password})
    assert response.status_code == 201, response.text
    token: str = response.json()["access_token"]
    return token


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def embedder(app: FastAPI) -> FakeEmbedder:
    """A fake embedding model, swapped in via dependency overrides."""
    fake = FakeEmbedder()
    app.dependency_overrides[get_embedder] = lambda: fake
    return fake


@pytest.fixture
def anon_client(app: FastAPI) -> Iterator[TestClient]:
    """A client that isn't logged in."""
    # Using TestClient as a context manager runs the app's startup (creates tables).
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def client(app: FastAPI, anon_client: TestClient) -> TestClient:
    """A client logged in as the first account, which is the admin."""
    token = register(anon_client, "admin@example.com")
    return TestClient(app, headers=bearer(token))


@pytest.fixture
def user_client(app: FastAPI, client: TestClient, anon_client: TestClient) -> TestClient:
    """A second, regular (non-admin) account. Depends on `client` so the admin exists first."""
    token = register(anon_client, "user@example.com")
    return TestClient(app, headers=bearer(token))
