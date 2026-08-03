from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text
from typing import Dict

from aegisos.shared.infrastructure.database import get_db_session

router = APIRouter(prefix="/health", tags=["System Health"])

@router.get("/live")
async def health_live() -> Dict[str, str]:
    """
    Liveness probe to check if the application is running.
    """
    return {"status": "up"}

@router.get("/ready")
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
