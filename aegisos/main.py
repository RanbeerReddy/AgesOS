from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from aegisos.api.routes import router
from aegisos.config import settings
from aegisos.database.session import engine, init_db
from aegisos.scheduler.presentation.router import router as scheduler_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    await init_db()
    yield
    await engine.dispose()


app = FastAPI(title=settings.app_name, debug=settings.debug, lifespan=lifespan)
app.include_router(router)
app.include_router(scheduler_router)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
