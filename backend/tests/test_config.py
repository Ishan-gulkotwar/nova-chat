import pytest

from app.config import Settings, normalize_database_url


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        # Neon's connection string, as copied from its dashboard.
        (
            "postgresql://alex:pa%40ss@ep-cool-1.us-east-2.aws.neon.tech/neondb?sslmode=require&channel_binding=require",
            "postgresql+asyncpg://alex:pa%40ss@ep-cool-1.us-east-2.aws.neon.tech/neondb?ssl=require",
        ),
        ("postgres://u:p@db.example.com:5432/app", "postgresql+asyncpg://u:p@db.example.com:5432/app"),
        (
            "postgresql+asyncpg://u:p@db:5432/app?ssl=require",
            "postgresql+asyncpg://u:p@db:5432/app?ssl=require",
        ),
        ("sqlite+aiosqlite:///./nova_chat.db", "sqlite+aiosqlite:///./nova_chat.db"),
    ],
)
def test_hosting_provider_urls_are_normalized(given: str, expected: str) -> None:
    assert normalize_database_url(given) == expected


def test_settings_apply_the_normalization() -> None:
    settings = Settings(_env_file=None, database_url="postgres://u:p@h/db?sslmode=require")  # type: ignore[call-arg]
    assert settings.database_url == "postgresql+asyncpg://u:p@h/db?ssl=require"
