"""FastAPI entrypoint for Task 3: Meeting to Scope of Work."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.agents.pipeline import MeetingScopePipeline
from app.api.routes import router
from app.core.config import Settings, get_settings
from app.core.database import ScopeDatabase


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Create configured Task 3 FastAPI application."""
    settings = settings_override or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db = ScopeDatabase(settings.db_file)
        await db.init()
        app.state.scope_pipeline = MeetingScopePipeline(db, settings)
        yield

    app = FastAPI(
        title="AI Tech Consultant — Task 3: Meeting to Scope of Work",
        version=settings.service_version,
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
