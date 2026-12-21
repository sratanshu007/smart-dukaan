import asyncio
from contextlib import asynccontextmanager, suppress
import logging
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api import admin as admin_router
from app.api import auth as auth_router
from app.api import free_demo as free_demo_router
from app.api import plivo as plivo_router
from app.core.config import BACKEND_DIR, ROOT_DIR, get_settings
from app.core.redis_client import state_store
from app.db.base import AsyncSessionLocal, engine, init_db
from app.db.seed import ensure_seed_data
from app.services.notifications import process_retry_queue

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)
logger = logging.getLogger("smart_dukaan")


async def _notification_retry_worker() -> None:
    while True:
        await asyncio.sleep(60)
        try:
            async with AsyncSessionLocal() as db:
                processed = await process_retry_queue(db)
                if processed:
                    logger.info("Retried %d owner notifications", processed)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("Notification retry loop error: %s", exc)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await init_db()
    async with AsyncSessionLocal() as db:
        await ensure_seed_data(db)
    await state_store.connect()
    retry_task = asyncio.create_task(_notification_retry_worker(), name="notif-retry")
    try:
        yield
    finally:
        retry_task.cancel()
        with suppress(asyncio.CancelledError):
            await retry_task
        await state_store.close()
        await engine.dispose()


settings = get_settings()
app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="Real-time AI Customer Care & Order Booking Executive for SDZ Foods Products (Gemini Live API + Plivo Voice Streaming)",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router.router)
app.include_router(plivo_router.router)
app.include_router(admin_router.router)
app.include_router(free_demo_router.router)


@app.get("/api/health")
async def health() -> dict[str, Any]:
    db_ok = False
    try:
        async with AsyncSessionLocal() as db:
            await db.execute(text("SELECT 1"))
            db_ok = True
    except Exception:
        db_ok = False
    return {
        "status": "ok" if db_ok else "degraded",
        "service": "sdz-foods-voice-agent",
        "database": "connected" if db_ok else "error",
        "redis": "connected" if state_store.redis_connected else "in_memory_fallback",
        "gemini_configured": bool(settings.gemini_api_key),
        "plivo_configured": bool(settings.plivo_auth_id and settings.plivo_auth_token),
    }


def _find_frontend_dist() -> Path | None:
    for candidate in (
        BACKEND_DIR / "static_frontend",
        ROOT_DIR / "frontend" / "dist",
    ):
        if (candidate / "index.html").is_file():
            return candidate
    return None


_FRONTEND_DIST = _find_frontend_dist()
if _FRONTEND_DIST is not None:
    assets_dir = _FRONTEND_DIST / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        # Never swallow API paths
        if full_path.startswith("api/"):
            return {"detail": "Not Found"}
        candidate = _FRONTEND_DIST / full_path
        if full_path and candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(str(_FRONTEND_DIST / "index.html"))
