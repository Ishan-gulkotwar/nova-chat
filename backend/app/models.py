"""Database tables.

A Conversation has many Messages. Conversation ids are random UUID hex strings
(they appear in URLs, so they shouldn't be guessable or reveal how many chats
exist); message ids are auto-increment integers that also give a stable order.
"""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from sqlalchemy import JSON, Column
from sqlmodel import Field, SQLModel

from app.rag.vector_type import EmbeddingType

DEFAULT_TITLE = "New chat"


def utcnow() -> datetime:
    return datetime.now(UTC)


class MessageStatus(StrEnum):
    DONE = "done"  # reply completed normally
    STOPPED = "stopped"  # user pressed Stop; content is partial
    ERROR = "error"  # provider failed; content may be partial


class UserRole(StrEnum):
    ADMIN = "admin"  # manages providers and users
    USER = "user"  # chats


class User(SQLModel, table=True):
    id: str = Field(default_factory=lambda: uuid4().hex, primary_key=True, max_length=32)
    # Stored lowercase, so "Ana@X.com" and "ana@x.com" are the same account.
    email: str = Field(max_length=254, unique=True, index=True)
    name: str = Field(default="", max_length=100)
    # Argon2id hash (includes its own random salt). The password itself is never stored.
    password_hash: str
    role: UserRole = UserRole.USER
    is_active: bool = True  # deactivated users can't log in, and their tokens stop working
    created_at: datetime = Field(default_factory=utcnow)


class ProviderKind(StrEnum):
    OLLAMA = "ollama"  # built in, configured from settings (not stored in the table)
    OPENAI = "openai"  # any OpenAI-compatible API: OpenAI, Groq, OpenRouter...
    ANTHROPIC = "anthropic"


class ProviderConfig(SQLModel, table=True):
    """A cloud LLM provider the admin has configured in Settings."""

    __tablename__ = "provider"

    id: str = Field(default_factory=lambda: uuid4().hex[:12], primary_key=True, max_length=32)
    kind: ProviderKind
    name: str = Field(max_length=100)  # shown in the UI, e.g. "Groq"
    base_url: str = Field(max_length=500)
    # Encrypted with Fernet (see app/security.py); never returned by the API.
    api_key_encrypted: str | None = None
    # Last 4 characters, so the UI can show which key is saved without decrypting it.
    api_key_hint: str | None = Field(default=None, max_length=10)
    enabled: bool = True
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class Conversation(SQLModel, table=True):
    id: str = Field(default_factory=lambda: uuid4().hex, primary_key=True, max_length=32)
    # Every chat belongs to exactly one user; all queries filter on this.
    user_id: str = Field(foreign_key="user.id", index=True, ondelete="CASCADE", max_length=32)
    title: str = Field(default=DEFAULT_TITLE, max_length=200)
    model: str | None = Field(default=None, max_length=200)  # last model used
    provider: str | None = Field(default=None, max_length=32)  # ...and its provider id
    system_prompt: str = Field(default="", max_length=20_000)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow, index=True)  # sidebar sort key


class Message(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    conversation_id: str = Field(foreign_key="conversation.id", index=True, ondelete="CASCADE")
    role: str = Field(max_length=20)  # "user" | "assistant"
    content: str = ""
    model: str | None = Field(default=None, max_length=200)  # which model wrote it
    provider: str | None = Field(default=None, max_length=32)  # ...via which provider
    status: MessageStatus = MessageStatus.DONE
    error: str | None = None
    # Document excerpts the answer was based on (RAG citations), shown under the reply.
    sources: list[dict[str, Any]] | None = Field(default=None, sa_column=Column(JSON))
    # Tools the model used for this reply: name, arguments, ok, one-line summary.
    tool_calls: list[dict[str, Any]] | None = Field(default=None, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow)


class DocumentStatus(StrEnum):
    PROCESSING = "processing"  # extracting, chunking and embedding in the background
    READY = "ready"  # searchable
    ERROR = "error"  # see Document.error


class Document(SQLModel, table=True):
    """A file uploaded into a chat. Its text is searchable only within that chat."""

    id: str = Field(default_factory=lambda: uuid4().hex, primary_key=True, max_length=32)
    conversation_id: str = Field(foreign_key="conversation.id", index=True, ondelete="CASCADE")
    user_id: str = Field(foreign_key="user.id", index=True, ondelete="CASCADE", max_length=32)
    filename: str = Field(max_length=255)
    size_bytes: int
    status: DocumentStatus = DocumentStatus.PROCESSING
    error: str | None = Field(default=None, max_length=500)
    chunk_count: int = 0
    created_at: datetime = Field(default_factory=utcnow)


class DocumentChunk(SQLModel, table=True):
    """One passage of a document plus its embedding vector."""

    __tablename__ = "document_chunk"

    id: int | None = Field(default=None, primary_key=True)
    document_id: str = Field(foreign_key="document.id", index=True, ondelete="CASCADE")
    # Copied from the document so search can filter on it without a join.
    conversation_id: str = Field(index=True, max_length=32)
    chunk_index: int
    page: int | None = None
    content: str
    embedding: Any = Field(sa_column=Column(EmbeddingType(), nullable=False))
