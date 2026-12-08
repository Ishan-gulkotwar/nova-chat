"""Unit tests for text extraction, chunking and the embedding clients."""

import itertools
import json

import httpx
import pytest

from app.config import Settings
from app.providers.base import ProviderError
from app.rag.chunking import chunk_pages
from app.rag.embeddings import GeminiEmbedder, OllamaEmbedder, OpenAICompatibleEmbedder, build_embedder
from app.rag.extract import ExtractionError, Page, extract_pages
from tests.pdf import make_pdf

# ---- Extraction -----------------------------------------------------------------


def test_extracts_pdf_text_with_page_numbers() -> None:
    pages = extract_pages("report.pdf", make_pdf(["Revenue grew in Q1.", "Costs fell in Q2."]))
    assert [(p.number, p.text.strip()) for p in pages] == [
        (1, "Revenue grew in Q1."),
        (2, "Costs fell in Q2."),
    ]


def test_text_files_handle_utf8_bom() -> None:
    [page] = extract_pages("notes.md", "# Title\nCafé".encode("utf-8-sig"))  # adds a BOM
    assert page.text == "# Title\nCafé" and page.number is None


@pytest.mark.parametrize(
    ("filename", "data", "message"),
    [
        ("broken.pdf", b"this is not a pdf", "isn't a readable PDF"),
        ("blank.pdf", make_pdf(["   "]), "No text found"),
        ("image.png", b"\x89PNG", "Unsupported file type"),
    ],
)
def test_extraction_errors_are_friendly(filename: str, data: bytes, message: str) -> None:
    with pytest.raises(ExtractionError, match=message):
        extract_pages(filename, data)


# ---- Chunking -------------------------------------------------------------------


def test_chunks_respect_size_and_keep_page_numbers() -> None:
    paragraph = " ".join(f"word{i}" for i in range(120))  # ~900 characters
    pages = [Page(f"{paragraph}\n\n{paragraph}", 1), Page("Short last page.", 2)]

    chunks = chunk_pages(pages, size=300, overlap=50)

    assert all(len(c.content) <= 300 for c in chunks)
    assert [c.index for c in chunks] == list(range(len(chunks)))
    assert chunks[-1].page == 2 and chunks[-1].content == "Short last page."
    assert {c.page for c in chunks[:-1]} == {1}


def test_neighbouring_chunks_overlap_on_word_boundaries() -> None:
    text = " ".join(f"w{i}" for i in range(200))
    chunks = chunk_pages([Page(text, None)], size=200, overlap=40)

    for first, second in itertools.pairwise(chunks):
        assert second.content.split()[0] in first.content.split()  # starts with a whole shared word


def test_prefers_paragraph_boundaries() -> None:
    chunks = chunk_pages([Page("First paragraph here.\n\nSecond paragraph here.", None)], size=30, overlap=0)
    assert [c.content for c in chunks] == ["First paragraph here.", "Second paragraph here."]


def test_very_long_words_are_hard_split() -> None:
    chunks = chunk_pages([Page("x" * 250, None)], size=100, overlap=0)
    assert [len(c.content) for c in chunks] == [100, 100, 50]


def test_empty_pages_produce_no_chunks() -> None:
    assert chunk_pages([Page("  \n\n ", 1)]) == []


# ---- Embedding clients -------------------------------------------------------------


async def test_ollama_embedder_batches_and_adds_nomic_prefixes() -> None:
    requests: list[dict] = []  # type: ignore[type-arg]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        requests.append(body)
        return httpx.Response(200, json={"embeddings": [[0.1, 0.2]] * len(body["input"])})

    transport = httpx.MockTransport(handler)
    embedder = OllamaEmbedder("http://ollama.test", "nomic-embed-text", transport=transport)
    vectors = await embedder.embed_documents([f"chunk {i}" for i in range(40)])
    await embedder.embed_query("what is it?")

    assert len(vectors) == 40
    assert [len(r["input"]) for r in requests] == [32, 8, 1]  # batches of 32
    assert requests[0]["input"][0] == "search_document: chunk 0"
    assert requests[-1]["input"] == ["search_query: what is it?"]


async def test_openai_embedder_returns_vectors_in_input_order() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer sk-test"
        return httpx.Response(
            200, json={"data": [{"index": 1, "embedding": [2.0]}, {"index": 0, "embedding": [1.0]}]}
        )

    embedder = OpenAICompatibleEmbedder(
        "https://api.test/v1", "text-embedding-3-small", "sk-test", transport=httpx.MockTransport(handler)
    )
    assert await embedder.embed_documents(["a", "b"]) == [[1.0], [2.0]]


async def test_gemini_embedder_uses_the_native_api_with_task_prompts() -> None:
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == (
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-embedding-2:batchEmbedContents"
        )
        assert request.headers["x-goog-api-key"] == "AQ.test-key"  # new-style keys, sent natively
        body = json.loads(request.content)
        seen.append(body)
        return httpx.Response(
            200, json={"embeddings": [{"values": [float(i)]} for i in range(len(body["requests"]))]}
        )

    embedder = GeminiEmbedder("gemini-embedding-2", "AQ.test-key", transport=httpx.MockTransport(handler))

    assert await embedder.embed_documents(["alpha", "beta"]) == [[0.0], [1.0]]
    assert await embedder.embed_query("what?") == [0.0]

    documents, query = seen[0]["requests"], seen[1]["requests"][0]
    assert documents[0] == {
        "model": "models/gemini-embedding-2",
        "content": {"parts": [{"text": "title: none | text: alpha"}]},
        "outputDimensionality": 768,
    }
    assert query["content"]["parts"][0]["text"] == "task: search result | query: what?"
    assert "taskType" not in query


async def test_gemini_embedding_001_gets_task_types_instead_of_prompts() -> None:
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"embeddings": [{"values": [1.0]}]})

    embedder = GeminiEmbedder("models/gemini-embedding-001", "k", transport=httpx.MockTransport(handler))
    await embedder.embed_documents(["alpha"])
    await embedder.embed_query("what?")

    assert bodies[0]["requests"][0]["taskType"] == "RETRIEVAL_DOCUMENT"
    assert bodies[0]["requests"][0]["content"]["parts"][0]["text"] == "alpha"
    assert bodies[1]["requests"][0]["taskType"] == "RETRIEVAL_QUERY"


async def test_gemini_errors_are_readable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"code": 400, "message": "API key not valid."}})

    embedder = GeminiEmbedder("gemini-embedding-2", "bad", transport=httpx.MockTransport(handler))
    with pytest.raises(ProviderError, match="API key not valid"):
        await embedder.embed_query("hello")


def test_build_embedder_picks_gemini() -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        embedding_provider="gemini",
        embedding_model="gemini-embedding-2",
        embedding_api_key="AQ.k",  # type: ignore[arg-type]
    )
    embedder = build_embedder(settings)
    assert isinstance(embedder, GeminiEmbedder)
    assert embedder.model == "gemini-embedding-2"
