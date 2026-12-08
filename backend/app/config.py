"""Application settings, loaded from environment variables and an optional .env file.

All configuration lives here so every setting is typed, validated at startup,
and documented in one place. Import `get_settings()` rather than instantiating
`Settings` directly, so the same cached instance is shared across the app.
"""

from functools import lru_cache
from typing import Literal, Self

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import make_url

INSECURE_DEV_SECRET = "dev-insecure-secret-change-me"


class Settings(BaseSettings):
    """Typed application configuration.

    Each field maps to an environment variable of the same name
    (case-insensitive), e.g. `app_name` <- `APP_NAME`.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",  # ignore unrelated variables in .env
    )

    app_name: str = "Nova Chat"
    environment: Literal["development", "test", "production"] = "development"

    # Origins allowed to call the API from a browser. In development the Vite
    # proxy makes requests same-origin, but production (Vercel frontend ->
    # separately hosted backend) needs CORS. In .env, write it as a JSON list:
    # CORS_ORIGINS=["http://localhost:5173","https://nova-chat.vercel.app"]
    cors_origins: list[str] = ["http://localhost:5173"]

    # --- Security --------------------------------------------------------------
    # Master secret. Separate keys are derived from it for encrypting stored API
    # keys and for signing login tokens. Changing it makes saved
    # API keys unreadable, so they'd have to be re-entered.
    # Generate one with:  python -c "import secrets; print(secrets.token_urlsafe(32))"
    # SecretStr keeps it out of logs and error messages.
    secret_key: SecretStr = SecretStr(INSECURE_DEV_SECRET)
    # How long a login lasts before the user must sign in again.
    access_token_expire_minutes: int = 60 * 24 * 7  # one week
    # Whether new people can sign up. The very first account can always be created
    # (it becomes the admin); after that, set this to false for an invite-only server.
    allow_registration: bool = True
    # Messages each regular user can send per 24 hours (0 = unlimited). Keeps a public
    # demo from using up your API quota. Admins are never limited.
    daily_message_limit: int = 0

    # --- Database --------------------------------------------------------------
    # SQLAlchemy async URL. SQLite file for local dev; Postgres in Docker/production,
    # e.g. postgresql+asyncpg://user:pass@host:5432/nova_chat. A plain postgresql://
    # URL as hosts like Neon give it also works (see _normalize_database_url).
    database_url: str = "sqlite+aiosqlite:///./nova_chat.db"
    # Log every SQL statement (useful while learning, noisy otherwise).
    database_echo: bool = False

    # --- LLM providers -------------------------------------------------------
    # Ollama is built in (no API key). Turn it off where there's no Ollama server,
    # e.g. a cloud deployment that only uses Groq.
    ollama_enabled: bool = True
    # Where the Ollama server listens. Inside Docker (Phase 8) this becomes
    # http://ollama:11434 or http://host.docker.internal:11434.
    ollama_base_url: str = "http://localhost:11434"
    # Seconds to wait for the model to produce the next chunk. Generous because
    # a local model's first token can be slow while it loads into memory.
    llm_timeout_seconds: float = 120.0
    # Upper bound on reply length for providers that require one (Anthropic).
    llm_max_output_tokens: int = 4096

    # --- Documents (RAG) -------------------------------------------------------
    # Embeddings turn text into vectors so similar meanings end up close together.
    # "ollama" runs locally (ollama pull nomic-embed-text); "openai" works with any
    # OpenAI-compatible /embeddings endpoint (OpenAI, Together, LM Studio...);
    # "gemini" uses Google's Gemini API (free tier; model gemini-embedding-2).
    embedding_provider: Literal["ollama", "openai", "gemini"] = "ollama"
    embedding_model: str = "nomic-embed-text"
    embedding_base_url: str | None = None  # default: OLLAMA_BASE_URL for "ollama"
    embedding_api_key: SecretStr | None = None
    max_upload_mb: int = 10
    chunk_size: int = 1000  # characters per chunk (~250 tokens)
    chunk_overlap: int = 150  # characters shared between neighbouring chunks
    retrieval_top_k: int = 5  # how many chunks to give the model per question

    # --- Tools --------------------------------------------------------------------
    # Tavily web search (https://app.tavily.com). Without a key, the search tool is
    # simply not offered; the calculator, clock and web page reader still work.
    tavily_api_key: SecretStr | None = None
    tools_max_rounds: int = 5  # tool-call rounds per answer before the model must reply
    web_fetch_max_bytes: int = 2 * 1024 * 1024
    web_fetch_timeout_seconds: float = 15.0

    @field_validator("database_url")
    @classmethod
    def _normalize_database_url(cls, url: str) -> str:
        return normalize_database_url(url)

    @model_validator(mode="after")
    def _require_real_secret_in_production(self) -> Self:
        if self.environment == "production" and (
            self.secret_key.get_secret_value() == INSECURE_DEV_SECRET
            or len(self.secret_key.get_secret_value()) < 32
        ):
            raise ValueError("Set SECRET_KEY to a random value of at least 32 characters in production.")
        return self


def normalize_database_url(url: str) -> str:
    """Accept Postgres URLs as hosting providers hand them out.

    Neon, Render and others give `postgres(ql)://...?sslmode=require&channel_binding=require`.
    The async driver (asyncpg) needs the `+asyncpg` scheme, spells the SSL option `ssl`,
    and doesn't take `channel_binding`.
    """
    parsed = make_url(url)
    if parsed.drivername not in ("postgres", "postgresql", "postgresql+asyncpg"):
        return url
    query = dict(parsed.query)
    if "sslmode" in query:
        query.setdefault("ssl", query.pop("sslmode"))
    query.pop("channel_binding", None)
    normalized = parsed.set(drivername="postgresql+asyncpg", query=query)
    return normalized.render_as_string(hide_password=False)


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance (read the environment once per process)."""
    return Settings()
