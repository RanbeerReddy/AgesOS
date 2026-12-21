import pytest

from aegisos.config import Settings, settings


def test_settings_initialization() -> None:
    """Test that settings exposes the expected configuration fields and defaults."""
    assert isinstance(settings, Settings)
    assert settings.app_name == "AegisOS"
    assert isinstance(settings.debug, bool)
    assert isinstance(settings.host, str) and settings.host
    assert isinstance(settings.port, int) and settings.port > 0
    assert isinstance(settings.database_url, str) and settings.database_url
    assert isinstance(settings.redis_url, str) and settings.redis_url


def test_settings_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that environment variables override defaults when Settings is instantiated."""
    monkeypatch.setenv("APP_NAME", "TestOS")
    monkeypatch.setenv("DEBUG", "true")
    monkeypatch.setenv("PORT", "9000")
    monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

    overridden = Settings(_env_file=None)  # type: ignore[call-arg]
    assert overridden.app_name == "TestOS"
    assert overridden.debug is True
    assert overridden.port == 9000
    assert overridden.database_url == "sqlite+aiosqlite:///:memory:"
