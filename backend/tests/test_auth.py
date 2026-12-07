"""Tests for sign-up, login, tokens, roles and per-user isolation."""

from datetime import timedelta

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import JWT_ALGORITHM, TokenService
from app.models import utcnow
from tests.conftest import PASSWORD, bearer, register

# ---- Sign-up & login ------------------------------------------------------------


def test_first_account_is_admin_and_later_ones_are_users(anon_client: TestClient) -> None:
    first = anon_client.post("/api/auth/register", json={"email": "Ana@Example.com", "password": PASSWORD})
    second = anon_client.post("/api/auth/register", json={"email": "bo@example.com", "password": PASSWORD})

    assert first.status_code == second.status_code == 201
    assert first.json()["user"]["role"] == "admin"
    assert first.json()["user"]["email"] == "ana@example.com"  # normalized to lowercase
    assert second.json()["user"]["role"] == "user"
    assert "password" not in first.text and "hash" not in first.text


def test_duplicate_email_is_rejected_case_insensitively(anon_client: TestClient) -> None:
    register(anon_client, "ana@example.com")
    response = anon_client.post("/api/auth/register", json={"email": "ANA@example.com", "password": PASSWORD})
    assert response.status_code == 409


@pytest.mark.parametrize(
    "body",
    [
        {"email": "not-an-email", "password": PASSWORD},
        {"email": "ana@example.com", "password": "short"},  # under 8 characters
        {"email": "ana@example.com"},
    ],
)
def test_register_validation(anon_client: TestClient, body: dict[str, str]) -> None:
    assert anon_client.post("/api/auth/register", json=body).status_code == 422


def test_login_and_me(anon_client: TestClient) -> None:
    register(anon_client, "ana@example.com")
    response = anon_client.post("/api/auth/login", json={"email": "ANA@example.com", "password": PASSWORD})

    assert response.status_code == 200
    token = response.json()["access_token"]
    me = anon_client.get("/api/auth/me", headers=bearer(token))
    assert me.json()["email"] == "ana@example.com"


def test_wrong_password_and_unknown_email_get_the_same_error(anon_client: TestClient) -> None:
    register(anon_client, "ana@example.com")
    login = "/api/auth/login"
    wrong_password = anon_client.post(login, json={"email": "ana@example.com", "password": "nope-nope"})
    unknown_email = anon_client.post(login, json={"email": "who@example.com", "password": PASSWORD})

    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json() == unknown_email.json()  # doesn't reveal which emails exist


def test_registration_can_be_closed_after_the_first_account(app: FastAPI, anon_client: TestClient) -> None:
    app.state.settings = app.state.settings.model_copy(update={"allow_registration": False})
    register(anon_client, "admin@example.com")  # the first account is always allowed
    response = anon_client.post("/api/auth/register", json={"email": "x@example.com", "password": PASSWORD})
    assert response.status_code == 403


# ---- Tokens -------------------------------------------------------------------


@pytest.mark.parametrize(
    "path", ["/api/conversations", "/api/models", "/api/providers", "/api/users", "/api/auth/me"]
)
def test_protected_routes_require_login(anon_client: TestClient, path: str) -> None:
    response = anon_client.get(path)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_health_stays_public(anon_client: TestClient) -> None:
    assert anon_client.get("/api/health").status_code == 200


def test_tampered_expired_and_foreign_tokens_are_rejected(app: FastAPI, anon_client: TestClient) -> None:
    token = register(anon_client, "ana@example.com")
    tokens: TokenService = app.state.token_service
    user_id = tokens.user_id_from(token)
    assert user_id is not None

    header, payload, signature = token.split(".")
    tampered = f"{header}.{payload}.{signature[:-2]}xx"
    expired = jwt.encode(
        {"sub": user_id, "type": "access", "exp": utcnow() - timedelta(minutes=1)},
        tokens._key,
        algorithm=JWT_ALGORITHM,
    )
    signed_elsewhere = TokenService("some-other-server-secret-0123456789", 60).create(user_id)
    claims = {"sub": user_id, "type": "access", "exp": utcnow() + timedelta(hours=1)}
    unsigned = jwt.encode(claims, None, "none")  # the classic "alg: none" attack

    for bad in (tampered, expired, signed_elsewhere, unsigned, "garbage"):
        assert anon_client.get("/api/auth/me", headers=bearer(bad)).status_code == 401, bad


# ---- Per-user isolation -------------------------------------------------------


def test_users_only_see_their_own_chats(client: TestClient, user_client: TestClient) -> None:
    mine = client.post("/api/conversations", json={"title": "Admin's chat"}).json()
    theirs = user_client.post("/api/conversations", json={"title": "User's chat"}).json()

    assert [c["title"] for c in client.get("/api/conversations").json()] == ["Admin's chat"]
    assert [c["title"] for c in user_client.get("/api/conversations").json()] == ["User's chat"]

    # Someone else's chat looks exactly like one that doesn't exist.
    for method in ("get", "delete"):
        assert getattr(user_client, method)(f"/api/conversations/{mine['id']}").status_code == 404
    assert user_client.patch(f"/api/conversations/{mine['id']}", json={"title": "pwned"}).status_code == 404
    stream = user_client.post(
        f"/api/conversations/{mine['id']}/messages/stream",
        json={"content": "hi", "model": "m", "provider": "p"},
    )
    assert stream.status_code == 404
    assert client.get(f"/api/conversations/{mine['id']}").json()["title"] == "Admin's chat"
    assert client.get(f"/api/conversations/{theirs['id']}").status_code == 404


def test_search_never_leaks_other_users_chats(client: TestClient, user_client: TestClient) -> None:
    client.post("/api/conversations", json={"title": "secret project"})
    assert user_client.get("/api/conversations", params={"q": "secret"}).json() == []


# ---- Admin-only routes & user management --------------------------------------


def test_regular_users_cannot_manage_providers_or_users(user_client: TestClient) -> None:
    assert user_client.get("/api/providers").status_code == 403
    assert (
        user_client.post(
            "/api/providers", json={"kind": "openai", "name": "X", "base_url": "https://x.test"}
        ).status_code
        == 403
    )
    assert user_client.get("/api/users").status_code == 403


def test_admin_can_promote_and_deactivate_users(client: TestClient, user_client: TestClient) -> None:
    users = client.get("/api/users").json()
    regular = next(u for u in users if u["email"] == "user@example.com")

    promoted = client.patch(f"/api/users/{regular['id']}", json={"role": "admin"}).json()
    assert promoted["role"] == "admin"
    assert user_client.get("/api/providers").status_code == 200  # takes effect immediately

    client.patch(f"/api/users/{regular['id']}", json={"is_active": False})
    assert user_client.get("/api/conversations").status_code == 401  # existing token stops working
    login = user_client.post("/api/auth/login", json={"email": "user@example.com", "password": PASSWORD})
    assert login.status_code == 403


def test_admin_cannot_lock_themselves_out(client: TestClient) -> None:
    me = client.get("/api/auth/me").json()
    assert client.patch(f"/api/users/{me['id']}", json={"role": "user"}).status_code == 400
    assert client.patch(f"/api/users/{me['id']}", json={"is_active": False}).status_code == 400
