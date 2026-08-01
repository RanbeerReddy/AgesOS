import pytest
from httpx import AsyncClient

@pytest.mark.asyncio
async def test_health_live(async_client: AsyncClient) -> None:
    """Test the liveness probe endpoint."""
    response = await async_client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "up"}

@pytest.mark.asyncio
async def test_health_ready_failure(async_client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Test readiness probe when DB is unreachable.
    By default in unit tests, without a real DB running, it will fail to connect.
    We just want to ensure it handles the exception and returns 503.
    """
    # Overwrite database URL to an invalid one to force failure
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://invalid:invalid@localhost:5432/invalid")
    
    response = await async_client.get("/health/ready")
    assert response.status_code == 503
    assert "Database connection failed" in response.json()["detail"]
