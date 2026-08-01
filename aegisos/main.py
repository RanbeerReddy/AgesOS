from fastapi import FastAPI, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from typing import Dict

from aegisos.config import get_settings
from aegisos.shared.infrastructure.database import get_db_session

settings = get_settings()

app = FastAPI(
    title=settings.project_name,
    version=settings.version,
    description="AegisOS Runtime Infrastructure",
)

@app.get("/health/live")
async def health_live() -> Dict[str, str]:
    """
    Liveness probe to check if the application is running.
    """
    return {"status": "up"}

@app.get("/health/ready")
async def health_ready(db: AsyncSession = Depends(get_db_session)) -> Dict[str, str]:
    """
    Readiness probe to check if the application can connect to databases.
    """
    try:
        # Check database connection
        await db.execute(text("SELECT 1"))
        return {"status": "ready", "database": "up"}
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Database connection failed: {e}")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("aegisos.main:app", host="0.0.0.0", port=8000, reload=settings.debug)
