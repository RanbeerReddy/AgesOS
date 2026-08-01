import pytest
from aegisos.config import Settings, get_settings

def test_settings_initialization() -> None:
    """Test that the settings can be instantiated with default environment values."""
    settings = get_settings()
    assert isinstance(settings, Settings)
    assert settings.project_name == "AegisOS"
    assert settings.api_v1_str == "/api/v1"

def test_settings_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that environment variables successfully override default settings."""
    monkeypatch.setenv("PROJECT_NAME", "TestOS")
    monkeypatch.setenv("DEBUG", "True")
    
    settings = Settings() # type: ignore
    assert settings.project_name == "TestOS"
    assert settings.debug is True
