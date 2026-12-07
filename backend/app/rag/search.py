"""Find the chunks most similar to a question: in Postgres with pgvector, or in Python for SQLite."""

from dataclasses import dataclass

import numpy as np
from sqlalchemy import Float, bindparam
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import Document, DocumentChunk, DocumentStatus
from app.rag.vector_type import EmbeddingType


@dataclass(frozen=True)
class ScoredChunk:
    chunk_id: int
    document_id: str
    filename: str
    page: int | None
    content: str
    score: float  # cosine similarity, -1..1 (higher is more similar)


def _ready_chunks_query(conversation_id: str):  # type: ignore[no-untyped-def]
    return (
        select(DocumentChunk, Document.filename)
        .join(Document, col(Document.id) == col(DocumentChunk.document_id))
        .where(DocumentChunk.conversation_id == conversation_id, Document.status == DocumentStatus.READY)
    )


async def search_chunks(
    session: AsyncSession, conversation_id: str, query_vector: list[float], top_k: int
) -> list[ScoredChunk]:
    dialect = session.bind.dialect.name if session.bind else "sqlite"
    if dialect == "postgresql":
        return await _search_pgvector(session, conversation_id, query_vector, top_k)
    return await _search_in_python(session, conversation_id, query_vector, top_k)


async def _search_pgvector(
    session: AsyncSession, conversation_id: str, query_vector: list[float], top_k: int
) -> list[ScoredChunk]:
    # `<=>` is pgvector's cosine distance (0 = same direction); similarity = 1 - distance.
    query = bindparam("query_vector", query_vector, type_=EmbeddingType())
    distance = col(DocumentChunk.embedding).op("<=>", return_type=Float)(query)
    statement = _ready_chunks_query(conversation_id).add_columns(distance).order_by(distance).limit(top_k)
    rows = (await session.exec(statement)).all()  # type: ignore[call-overload]
    return [
        ScoredChunk(chunk.id, chunk.document_id, filename, chunk.page, chunk.content, 1 - float(dist))
        for chunk, filename, dist in rows
    ]


async def _search_in_python(
    session: AsyncSession, conversation_id: str, query_vector: list[float], top_k: int
) -> list[ScoredChunk]:
    # Fine for a chat's worth of documents (thousands of chunks). Production uses pgvector.
    rows = (await session.exec(_ready_chunks_query(conversation_id))).all()
    if not rows:
        return []
    matrix = np.stack([chunk.embedding for chunk, _ in rows])
    query = np.asarray(query_vector, dtype=np.float32)
    norms = np.linalg.norm(matrix, axis=1) * np.linalg.norm(query)
    scores = matrix @ query / np.where(norms == 0, 1, norms)
    best = np.argsort(-scores)[:top_k]
    return [
        ScoredChunk(
            rows[i][0].id or 0,
            rows[i][0].document_id,
            rows[i][1],
            rows[i][0].page,
            rows[i][0].content,
            float(scores[i]),
        )
        for i in best
    ]
