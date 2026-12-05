"""Request/response shapes for the conversations API.

Kept separate from the table models so the API contract can't accidentally
expose (or accept) database-only fields.
"""

from datetime import UTC, datetime
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, HttpUrl, SecretStr

from app.models import DocumentStatus, MessageStatus, ProviderKind, UserRole
from app.providers import ModelInfo


def _as_utc(value: datetime) -> datetime:
    # SQLite stores datetimes without a timezone; they are UTC by construction.
    return value if value.tzinfo else value.replace(tzinfo=UTC)


UTCDatetime = Annotated[datetime, AfterValidator(_as_utc)]

Title = Annotated[str, Field(min_length=1, max_length=200)]
SystemPrompt = Annotated[str, Field(max_length=20_000)]


ModelId = Annotated[str, Field(min_length=1, max_length=200)]
ProviderId = Annotated[str, Field(min_length=1, max_length=32)]


class ConversationCreate(BaseModel):
    title: Title | None = None
    model: ModelId | None = None
    provider: ProviderId | None = None
    system_prompt: SystemPrompt = ""


class ConversationUpdate(BaseModel):
    """PATCH body: only the fields that are sent get changed."""

    title: Title | None = None
    model: ModelId | None = None
    provider: ProviderId | None = None
    system_prompt: SystemPrompt | None = None


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    model: str | None
    provider: str | None
    system_prompt: str
    created_at: UTCDatetime
    updated_at: UTCDatetime


class MessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    role: str
    content: str
    model: str | None
    provider: str | None
    status: MessageStatus
    error: str | None
    sources: list[dict[str, Any]] | None = None
    tool_calls: list[dict[str, Any]] | None = None
    created_at: UTCDatetime


class ConversationDetail(ConversationRead):
    messages: list[MessageRead]


class SendMessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=100_000)
    model: ModelId
    provider: ProviderId
    use_tools: bool = False  # let the model call tools (calculator, clock, web) for this message


# ---- Providers ----------------------------------------------------------------

ProviderName = Annotated[str, Field(min_length=1, max_length=100)]


class ProviderCreate(BaseModel):
    kind: ProviderKind
    name: ProviderName
    base_url: HttpUrl
    # SecretStr: never echoed in logs, reprs or validation errors.
    api_key: SecretStr | None = None


class ProviderUpdate(BaseModel):
    """PATCH body. Send `api_key: ""` to remove the saved key."""

    name: ProviderName | None = None
    base_url: HttpUrl | None = None
    api_key: SecretStr | None = None
    enabled: bool | None = None


class ProviderRead(BaseModel):
    """What the API reveals about a provider. Note: no API key, only a hint."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    kind: ProviderKind
    name: str
    base_url: str
    enabled: bool
    has_api_key: bool
    api_key_hint: str | None
    builtin: bool = False  # Ollama: configured via settings, can't be edited here


class ProviderTestResult(BaseModel):
    ok: bool
    model_count: int = 0
    error: str | None = None


class ProviderIssue(BaseModel):
    provider: str
    provider_name: str
    message: str


class ModelsResponse(BaseModel):
    """All models from every enabled provider, plus the providers that failed to answer."""

    models: list[ModelInfo]
    errors: list[ProviderIssue]


# ---- Auth & users -------------------------------------------------------------

# Length rules only: long passphrases beat complex short passwords (NIST SP 800-63B).
# The upper bound keeps hashing cost bounded.
Password = Annotated[str, Field(min_length=8, max_length=128)]


class RegisterRequest(BaseModel):
    email: EmailStr
    password: Password
    name: str = Field(default="", max_length=100)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    name: str
    role: UserRole
    is_active: bool
    created_at: UTCDatetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int  # seconds
    user: UserRead


class UserUpdate(BaseModel):
    """Admin-only changes to another account."""

    role: UserRole | None = None
    is_active: bool | None = None


# ---- Documents (RAG) -----------------------------------------------------------


class DocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    filename: str
    size_bytes: int
    status: DocumentStatus
    error: str | None
    chunk_count: int
    created_at: UTCDatetime


class ToolInfo(BaseModel):
    name: str
    description: str
