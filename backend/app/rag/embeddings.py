"""Embedding providers: text in, vectors (lists of floats) out.

Similar meanings produce vectors that point in similar directions, which is
what makes "find the chunks most related to this question" possible.
"""

from abc import ABC, abstractmethod
from collections.abc import Sequence

import httpx

from app.config import Settings
from app.providers.base import ProviderError
from app.providers.http import raise_for_status, transport_error

BATCH_SIZE = 32


class Embedder(ABC):
    model: str

    @abstractmethod
    async def _embed(self, texts: list[str]) -> list[list[float]]: ...

    def _document_prefix(self) -> str:
        # nomic-embed models are trained with task prefixes and work noticeably better with them.
        return "search_document: " if "nomic-embed" in self.model else ""

    def _query_prefix(self) -> str:
        return "search_query: " if "nomic-embed" in self.model else ""

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH_SIZE):
            batch = [self._document_prefix() + t for t in texts[start : start + BATCH_SIZE]]
            vectors.extend(await self._embed(batch))
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        return (await self._embed([self._query_prefix() + text]))[0]


class OllamaEmbedder(Embedder):
    def __init__(self, base_url: str, model: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.model = model
        self._base_url = base_url.rstrip("/")
        self._transport = transport

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url, timeout=httpx.Timeout(120, connect=5), transport=self._transport
            ) as client:
                response = await client.post("/api/embed", json={"model": self.model, "input": texts})
                await raise_for_status(response, "Ollama embeddings")
                vectors: list[list[float]] = response.json()["embeddings"]
        except httpx.HTTPError as exc:
            raise transport_error(exc, "Ollama (embeddings)", self._base_url) from exc
        if len(vectors) != len(texts):
            raise ProviderError("Ollama returned the wrong number of embeddings.")
        return vectors


class OpenAICompatibleEmbedder(Embedder):
    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str | None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.model = model
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._transport = transport

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url, headers=headers, timeout=60, transport=self._transport
            ) as client:
                response = await client.post("/embeddings", json={"model": self.model, "input": texts})
                await raise_for_status(response, "Embeddings API")
                data = sorted(response.json()["data"], key=lambda item: item["index"])
        except httpx.HTTPError as exc:
            raise transport_error(exc, "Embeddings API", self._base_url) from exc
        return [item["embedding"] for item in data]


class GeminiEmbedder(Embedder):
    """Google's Gemini API, called natively.

    Natively rather than through Google's OpenAI-compatible endpoint, because the
    API keys AI Studio issues now (`AQ.` prefix) aren't accepted on that endpoint.
    """

    BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
    DIMENSIONS = 768  # Gemini offers 768-3072; 768 keeps the database small with little quality loss

    def __init__(
        self,
        model: str,
        api_key: str,
        base_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.model = model.removeprefix("models/")
        self._api_key = api_key
        self._base_url = (base_url or self.BASE_URL).rstrip("/")
        self._transport = transport

    # gemini-embedding-2 is told the task inside the text; older models take a taskType field.
    def _uses_text_prompts(self) -> bool:
        return not self.model.startswith(("gemini-embedding-001", "text-embedding"))

    def _document_prefix(self) -> str:
        return "title: none | text: " if self._uses_text_prompts() else ""

    def _query_prefix(self) -> str:
        return "task: search result | query: " if self._uses_text_prompts() else ""

    # The task type is passed along explicitly (not stored on self): one embedder
    # serves concurrent requests, e.g. a search while a document is being indexed.
    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH_SIZE):
            batch = [self._document_prefix() + t for t in texts[start : start + BATCH_SIZE]]
            vectors.extend(await self._embed_for(batch, "RETRIEVAL_DOCUMENT"))
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        return (await self._embed_for([self._query_prefix() + text], "RETRIEVAL_QUERY"))[0]

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        return await self._embed_for(texts, None)

    async def _embed_for(self, texts: list[str], task_type: str | None) -> list[list[float]]:
        requests = []
        for text in texts:
            request: dict[str, object] = {
                "model": f"models/{self.model}",
                "content": {"parts": [{"text": text}]},
                "outputDimensionality": self.DIMENSIONS,
            }
            if task_type and not self._uses_text_prompts():
                request["taskType"] = task_type
            requests.append(request)
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url,
                headers={"x-goog-api-key": self._api_key},
                timeout=60,
                transport=self._transport,
            ) as client:
                response = await client.post(
                    f"/models/{self.model}:batchEmbedContents", json={"requests": requests}
                )
                await raise_for_status(response, "Gemini embeddings")
                vectors = [item["values"] for item in response.json()["embeddings"]]
        except httpx.HTTPError as exc:
            raise transport_error(exc, "Gemini (embeddings)", self._base_url) from exc
        if len(vectors) != len(texts):
            raise ProviderError("Gemini returned the wrong number of embeddings.")
        return vectors


def build_embedder(settings: Settings) -> Embedder:
    api_key = settings.embedding_api_key.get_secret_value() if settings.embedding_api_key else None
    if settings.embedding_provider == "gemini":
        if not api_key:
            raise ValueError("EMBEDDING_API_KEY is required when EMBEDDING_PROVIDER=gemini")
        return GeminiEmbedder(settings.embedding_model, api_key, settings.embedding_base_url)
    if settings.embedding_provider == "openai":
        if not settings.embedding_base_url:
            raise ValueError("EMBEDDING_BASE_URL is required when EMBEDDING_PROVIDER=openai")
        return OpenAICompatibleEmbedder(settings.embedding_base_url, settings.embedding_model, api_key)
    return OllamaEmbedder(settings.embedding_base_url or settings.ollama_base_url, settings.embedding_model)
