"""DAILY_MESSAGE_LIMIT: a public demo shouldn't let one visitor use up the API quota."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.conftest import FakeProvider


def send(client: TestClient, chat: str, text: str = "hi") -> int:
    response = client.post(
        f"/api/conversations/{chat}/messages/stream",
        json={"content": text, "model": "fake-model", "provider": "fake"},
    )
    return response.status_code


def limit(app: FastAPI, value: int) -> None:
    app.state.settings = app.state.settings.model_copy(update={"daily_message_limit": value})


def test_regular_users_are_limited_per_day(
    app: FastAPI, user_client: TestClient, provider: FakeProvider
) -> None:
    limit(app, 2)
    first = user_client.post("/api/conversations", json={}).json()["id"]
    second = user_client.post("/api/conversations", json={}).json()["id"]

    assert send(user_client, first) == 200
    assert send(user_client, second) == 200  # the limit counts across all chats

    response = user_client.post(
        f"/api/conversations/{first}/messages/stream",
        json={"content": "one more", "model": "fake-model", "provider": "fake"},
    )
    assert response.status_code == 429
    assert "limit of 2 messages per day" in response.json()["detail"]
    # The refused message wasn't saved.
    messages = user_client.get(f"/api/conversations/{first}").json()["messages"]
    assert [m["content"] for m in messages if m["role"] == "user"] == ["hi"]


def test_admins_and_unlimited_settings_are_not_limited(
    app: FastAPI, client: TestClient, user_client: TestClient, provider: FakeProvider
) -> None:
    limit(app, 1)
    chat = client.post("/api/conversations", json={}).json()["id"]
    assert [send(client, chat) for _ in range(3)] == [200, 200, 200]  # admin

    limit(app, 0)
    chat = user_client.post("/api/conversations", json={}).json()["id"]
    assert [send(user_client, chat) for _ in range(3)] == [200, 200, 200]


def test_each_user_has_their_own_count(
    app: FastAPI, client: TestClient, user_client: TestClient, anon_client: TestClient, provider: FakeProvider
) -> None:
    from tests.conftest import bearer, register

    limit(app, 1)
    other = TestClient(app, headers=bearer(register(anon_client, "other@example.com")))
    assert send(user_client, user_client.post("/api/conversations", json={}).json()["id"]) == 200
    assert send(other, other.post("/api/conversations", json={}).json()["id"]) == 200
