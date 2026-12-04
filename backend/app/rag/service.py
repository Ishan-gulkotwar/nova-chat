"""Ingest uploaded documents and turn search results into prompt context + citations."""

import logging
from typing import Any

import anyio

from app.config import Settings
from app.db import SessionMaker
from app.models import Document, DocumentChunk, DocumentStatus
from app.providers.base import ProviderError
from app.rag.chunking import chunk_pages
from app.rag.embeddings import Embedder
from app.rag.extract import ExtractionError, extract_pages
from app.rag.search import ScoredChunk, search_chunks

logger = logging.getLogger(__name__)

MAX_CHUNKS_PER_DOCUMENT = 2000  # ~2 MB of text; keeps one upload from hogging the embedder
SNIPPET_CHARS = 300


async def ingest_document(
    sessionmaker: SessionMaker, embedder: Embedder, settings: Settings, document_id: str, data: bytes
) -> None:
    """Extract, chunk and embed one document. Runs as a background task after the upload returns."""
    async with sessionmaker() as session:
        document = await session.get(Document, document_id)
        if document is None:  # deleted before we got to it
            return
        try:
            # PDF parsing is CPU-bound: run it in a worker thread so the event loop stays responsive.
            pages = await anyio.to_thread.run_sync(extract_pages, document.filename, data)
            chunks = chunk_pages(pages, settings.chunk_size, settings.chunk_overlap)
            if not chunks:
                raise ExtractionError("No text found in this file.")
            if len(chunks) > MAX_CHUNKS_PER_DOCUMENT:
                raise ExtractionError("This document is too long to index.")
            vectors = await embedder.embed_documents([c.content for c in chunks])
            session.add_all(
                DocumentChunk(
                    document_id=document.id,
                    conversation_id=document.conversation_id,
                    chunk_index=chunk.index,
                    page=chunk.page,
                    content=chunk.content,
                    embedding=vector,
                )
                for chunk, vector in zip(chunks, vectors, strict=True)
            )
            document.status = DocumentStatus.READY
            document.chunk_count = len(chunks)
        except (ExtractionError, ProviderError) as exc:
            document.status, document.error = DocumentStatus.ERROR, str(exc)[:500]
        except Exception:
            logger.exception("Failed to ingest document %s", document_id)
            document.status, document.error = DocumentStatus.ERROR, "Unexpected error while processing."
        session.add(document)
        await session.commit()


async def retrieve(
    sessionmaker: SessionMaker, embedder: Embedder, conversation_id: str, question: str, top_k: int
) -> list[ScoredChunk]:
    query_vector = await embedder.embed_query(question)
    async with sessionmaker() as session:
        return await search_chunks(session, conversation_id, query_vector, top_k)


def to_sources(chunks: list[ScoredChunk]) -> list[dict[str, Any]]:
    """Citation records saved with the answer and shown under it. `index` matches [1], [2]..."""
    return [
        {
            "index": i,
            "document_id": c.document_id,
            "filename": c.filename,
            "page": c.page,
            "snippet": c.content[:SNIPPET_CHARS],
            "score": round(c.score, 4),
        }
        for i, c in enumerate(chunks, 1)
    ]


def context_prompt(chunks: list[ScoredChunk]) -> str:
    """The instructions + excerpts we add to the conversation for this one answer."""
    excerpts = "\n\n".join(
        f"[{i}] {c.filename}{f' (page {c.page})' if c.page else ''}:\n{c.content}"
        for i, c in enumerate(chunks, 1)
    )
    return (
        "The user has shared documents in this chat. Below are the excerpts most relevant to their "
        "latest message. Use them to answer, and cite the excerpts you rely on with their numbers in "
        "square brackets, like [1] or [2][3]. If the excerpts don't contain the answer, say so plainly "
        "rather than guessing, then answer from general knowledge if appropriate.\n\n"
        f"{excerpts}"
    )
