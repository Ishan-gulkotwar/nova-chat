"""API tests for document upload/processing and for answers grounded in documents (RAG)."""

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.providers import ChatMessage
from tests.conftest import FakeEmbedder, FakeProvider
from tests.pdf import make_pdf
from tests.sse import parse_sse

HANDBOOK = (
    "Vacation policy: employees receive 25 days of paid vacation per year.\n\n"
    "Remote work: staff may work remotely up to three days each week.\n\n"
    "Expenses: submit receipts within 30 days through the finance portal."
)


def new_chat(client: TestClient) -> str:
    chat_id: str = client.post("/api/conversations", json={}).json()["id"]
    return chat_id


def upload(client: TestClient, chat_id: str, filename: str, data: bytes) -> Any:
    return client.post(f"/api/conversations/{chat_id}/documents", files={"file": (filename, data)})


def ask(client: TestClient, chat_id: str, question: str) -> list[tuple[str, dict[str, Any]]]:
    response = client.post(
        f"/api/conversations/{chat_id}/messages/stream",
        json={"content": question, "model": "fake-model", "provider": "fake"},
    )
    assert response.status_code == 200
    return parse_sse(response.text)


# ---- Upload & processing ------------------------------------------------------


def test_upload_is_chunked_embedded_and_listed(client: TestClient, embedder: FakeEmbedder) -> None:
    chat = new_chat(client)

    created = upload(client, chat, "handbook.md", HANDBOOK.encode())

    assert created.status_code == 201
    assert created.json()["status"] == "processing"  # the response returns before processing
    [document] = client.get(f"/api/conversations/{chat}/documents").json()
    assert document["status"] == "ready"
    assert document["chunk_count"] >= 1
    assert document["filename"] == "handbook.md"
    assert embedder.calls[0][0].startswith("Vacation policy")


def test_pdf_upload_keeps_page_numbers_for_citations(
    client: TestClient, embedder: FakeEmbedder, provider: FakeProvider
) -> None:
    chat = new_chat(client)
    upload(client, chat, "report.pdf", make_pdf(["Intro page.", "The launch date is March 14."]))

    events = ask(client, chat, "When is the launch date?")

    sources = dict(events)["sources"]["sources"]
    assert sources[0]["filename"] == "report.pdf"
    assert sources[0]["page"] == 2


@pytest.mark.parametrize(
    ("filename", "data", "status_code"),
    [
        ("photo.png", b"\x89PNG", 415),
        ("empty.txt", b"", 400),
        ("../../etc/notes.txt", b"hi", 201),  # path parts are stripped from the name
    ],
)
def test_upload_validation(
    client: TestClient, embedder: FakeEmbedder, filename: str, data: bytes, status_code: int
) -> None:
    response = upload(client, new_chat(client), filename, data)
    assert response.status_code == status_code
    if status_code == 201:
        assert response.json()["filename"] == "notes.txt"


def test_upload_size_limit(app: FastAPI, client: TestClient, embedder: FakeEmbedder) -> None:
    app.state.settings = app.state.settings.model_copy(update={"max_upload_mb": 1})
    response = upload(client, new_chat(client), "big.txt", b"x" * (1024 * 1024 + 1))
    assert response.status_code == 413


def test_processing_errors_are_reported_on_the_document(client: TestClient, embedder: FakeEmbedder) -> None:
    chat = new_chat(client)
    upload(client, chat, "scan.pdf", make_pdf([" "]))
    embedder.fail = True
    upload(client, chat, "notes.txt", b"some text")

    scan, notes = client.get(f"/api/conversations/{chat}/documents").json()
    assert scan["status"] == "error" and scan["error"].startswith("No text found in this PDF")
    assert notes["status"] == "error" and "embedding model" in notes["error"]


def test_documents_are_private_to_their_owner(
    client: TestClient, user_client: TestClient, embedder: FakeEmbedder
) -> None:
    chat = new_chat(client)
    document = upload(client, chat, "secret.txt", b"top secret").json()

    assert upload(user_client, chat, "x.txt", b"x").status_code == 404
    assert user_client.get(f"/api/conversations/{chat}/documents").status_code == 404
    assert user_client.delete(f"/api/conversations/{chat}/documents/{document['id']}").status_code == 404


def test_delete_document_removes_it_from_search(
    client: TestClient, embedder: FakeEmbedder, provider: FakeProvider
) -> None:
    chat = new_chat(client)
    document = upload(client, chat, "handbook.md", HANDBOOK.encode()).json()

    assert client.delete(f"/api/conversations/{chat}/documents/{document['id']}").status_code == 204
    assert client.get(f"/api/conversations/{chat}/documents").json() == []
    assert "sources" not in dict(ask(client, chat, "vacation days?"))


def test_deleting_the_chat_deletes_its_documents(
    client: TestClient, embedder: FakeEmbedder, provider: FakeProvider
) -> None:
    chat = new_chat(client)
    upload(client, chat, "handbook.md", HANDBOOK.encode())
    assert client.delete(f"/api/conversations/{chat}").status_code == 204
    assert client.get(f"/api/conversations/{chat}/documents").status_code == 404


# ---- Answering with documents ---------------------------------------------------


def test_answer_uses_the_most_relevant_chunks_and_cites_them(
    app: FastAPI, client: TestClient, embedder: FakeEmbedder, provider: FakeProvider
) -> None:
    app.state.settings = app.state.settings.model_copy(update={"chunk_size": 80, "chunk_overlap": 0})
    chat = new_chat(client)
    upload(client, chat, "handbook.md", HANDBOOK.encode())
    provider.chunks = ["Employees get 25 days ", "of vacation per year [1]."]

    events = ask(client, chat, "How many vacation days do employees get per year?")

    # Sources arrive before the answer text.
    assert [e for e, _ in events][:2] == ["sources", "token"]
    sources = events[0][1]["sources"]
    assert sources[0]["index"] == 1
    assert sources[0]["snippet"].startswith("Vacation policy")
    assert sources[0]["score"] >= sources[-1]["score"]

    # The model saw the excerpts as numbered sources, with citation instructions.
    _, prompt = provider.calls[-1]
    context = prompt[0]
    assert context.role == "system"
    assert "[1] handbook.md" in context.content and "cite" in context.content
    assert prompt[-1] == ChatMessage(role="user", content="How many vacation days do employees get per year?")

    # Only the cited excerpt is kept: in the final event, and saved with the reply.
    assert events[-1][0] == "done"
    assert [s["index"] for s in events[-1][1]["sources"]] == [1]
    reply = client.get(f"/api/conversations/{chat}").json()["messages"][-1]
    assert [(s["index"], s["filename"]) for s in reply["sources"]] == [(1, "handbook.md")]


def test_sources_the_answer_does_not_cite_are_dropped(
    client: TestClient, embedder: FakeEmbedder, provider: FakeProvider
) -> None:
    """Retrieval always finds *something*; an unrelated question shouldn't list it."""
    chat = new_chat(client)
    upload(client, chat, "handbook.md", HANDBOOK.encode())
    provider.chunks = ["15% of 240 is 36."]

    events = ask(client, chat, "What's 15% of 240?")

    assert events[0][0] == "sources"  # shown while the answer is being written...
    assert events[-1][0] == "done"
    assert events[-1][1]["sources"] == []  # ...then dropped
    reply = client.get(f"/api/conversations/{chat}").json()["messages"][-1]
    assert reply["sources"] is None


def test_system_prompt_comes_before_document_context(
    client: TestClient, embedder: FakeEmbedder, provider: FakeProvider
) -> None:
    chat = client.post("/api/conversations", json={"system_prompt": "Be brief."}).json()["id"]
    upload(client, chat, "handbook.md", HANDBOOK.encode())
    ask(client, chat, "remote work?")

    _, prompt = provider.calls[-1]
    assert [m.role for m in prompt[:2]] == ["system", "system"]
    assert prompt[0].content == "Be brief."


def test_chats_without_documents_skip_retrieval(
    client: TestClient, embedder: FakeEmbedder, provider: FakeProvider
) -> None:
    events = ask(client, new_chat(client), "hello")
    assert [e for e, _ in events] == ["token", "token", "token", "done"]
    assert embedder.calls == []


def test_search_is_limited_to_the_current_chat(
    client: TestClient, embedder: FakeEmbedder, provider: FakeProvider
) -> None:
    upload(client, new_chat(client), "handbook.md", HANDBOOK.encode())
    other = new_chat(client)
    upload(client, other, "recipes.txt", b"Pancakes need flour, eggs and milk.")

    sources = dict(ask(client, other, "vacation policy"))["sources"]["sources"]
    assert {s["filename"] for s in sources} == {"recipes.txt"}


def test_embedding_outage_warns_but_still_answers(
    client: TestClient, embedder: FakeEmbedder, provider: FakeProvider
) -> None:
    chat = new_chat(client)
    upload(client, chat, "handbook.md", HANDBOOK.encode())
    embedder.fail = True

    events = ask(client, chat, "vacation?")

    assert events[0][0] == "warning" and "Couldn't search your documents" in events[0][1]["message"]
    assert events[-1][0] == "done"
