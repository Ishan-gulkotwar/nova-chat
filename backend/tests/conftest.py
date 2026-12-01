"""Shared pytest fixtures. pytest loads this file automatically."""

from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.providers import get_registry
from app.config import Settings
from app.main import create_app
from app.providers import ChatMessage, LLMProvider, ModelInfo, ProviderError
from app.providers.registry import ProviderRegistry, RegisteredProvider


class FakeProvider(LLMProvider):
    """Deterministic stand-in for a real LLM. Records what it was asked."""

    name = "fake"

    def __init__(self, chunks: list[str] | None = None, fail: bool = False) -> None:
        self.chunks = chunks if chunks is not None else ["Hello", ", ", "world"]
        self.fail = fail
        self.calls: list[tuple[str, list[ChatMessage]]] = []

    async def list_models(self) -> list[ModelInfo]:
        if self.fail:
            raise ProviderError("Could not connect to Ollama")
        return [ModelInfo(id="fake-model", name="fake-model", provider=self.name)]

    async def stream_chat(self, model: str, messages: list[ChatMessage]) -> AsyncIterator[str]:
        self.calls.append((model, messages))
        for chunk in self.chunks:
            yield chunk
        if self.fail:
            raise ProviderError("model crashed")


@pytest.fixture
def app(tmp_path: Path) -> FastAPI:
    """A fresh app with its own throwaway SQLite database for each test."""
    settings = Settings(
        environment="test",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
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
