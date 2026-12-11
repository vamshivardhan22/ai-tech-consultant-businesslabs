"""FastAPI entrypoint for Task 1: The Knowledge Brain."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router
from app.core.config import Settings, get_settings
from app.core.database import Database
from app.core.service import KnowledgeBrainService

logger = structlog.get_logger(__name__)


async def _daily_sync_loop(service: KnowledgeBrainService, tenant_id: str) -> None:
    """Run incremental sitemap sync once every 24 hours."""
    while True:
        await asyncio.sleep(24 * 60 * 60)
        try:
            logger.info("daily_sitemap_sync_started", tenant_id=tenant_id)
            await service.crawler.run_ingestion(
                tenant_id=tenant_id,
                mode="incremental",
                run_vision=True,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("daily_sitemap_sync_failed", error=str(exc))


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Build configured FastAPI application."""
    settings = settings_override or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db = Database(settings.db_file)
        await db.init()
        await db.ensure_tenant(
            tenant_id=settings.default_tenant_id,
            name=settings.default_tenant_name,
            sitemap_url=settings.default_sitemap_url,
            article_url_prefix=settings.default_article_prefix,
            brand_voice="Clear, helpful, accurate, and strictly grounded in product documentation.",
        )
        service = KnowledgeBrainService(db, settings)
        app.state.kb_service = service
        sync_task = asyncio.create_task(_daily_sync_loop(service, settings.default_tenant_id))
        try:
            yield
        finally:
            sync_task.cancel()
            try:
                await sync_task
            except asyncio.CancelledError:
                pass

    app = FastAPI(
        title="AI Tech Consultant — Task 1: Knowledge Brain API",
        version=settings.service_version,
        description=(
            "Shared Knowledge Brain API providing polite resumable sitemap ingestion, "
            "Claude Vision screenshot understanding, daily incremental sync, hybrid RAG "
            "with citations & abstention, and human-in-the-loop escalations."
        ),
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(router)
    return app


app = create_app()
