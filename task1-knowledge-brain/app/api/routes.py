"""REST API endpoints for Task 1: Knowledge Brain."""

from __future__ import annotations

import uuid
from typing import Any

import aiosqlite
from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request

from app.core.database import utc_now_iso
from app.core.schemas import (
    EscalationCreate,
    EscalationOut,
    EscalationResolveRequest,
    HealthResponse,
    IngestionRunOut,
    IngestionRunRequest,
    QueryRequest,
    QueryResponse,
    TenantCreate,
    TenantOut,
)
from app.core.service import KnowledgeBrainService

router = APIRouter()


def _get_service(request: Request) -> KnowledgeBrainService:
    return request.app.state.kb_service  # type: ignore[no-any-return]


@router.get("/health", response_model=HealthResponse, tags=["system"])
async def health_check(request: Request) -> HealthResponse:
    """Return service readiness and corpus statistics."""
    svc = _get_service(request)
    async with svc.db.connect() as conn:
        cur_art = await conn.execute("SELECT COUNT(*) FROM articles WHERE active = 1")
        active_articles = int((await cur_art.fetchone() or [0])[0])
        cur_chk = await conn.execute("SELECT COUNT(*) FROM chunks WHERE active = 1")
        active_chunks = int((await cur_chk.fetchone() or [0])[0])
        cur_img = await conn.execute("SELECT COUNT(*) FROM article_images WHERE active = 1")
        active_images = int((await cur_img.fetchone() or [0])[0])
        cur_esc = await conn.execute("SELECT COUNT(*) FROM escalations WHERE status = 'open'")
        open_escalations = int((await cur_esc.fetchone() or [0])[0])

    return HealthResponse(
        status="ok",
        service=svc.settings.service_name,
        version=svc.settings.service_version,
        active_articles=active_articles,
        active_chunks=active_chunks,
        active_images=active_images,
        open_escalations=open_escalations,
        anthropic_configured=bool(svc.settings.anthropic_api_key),
    )


@router.post("/v1/tenants", response_model=TenantOut, tags=["tenants"])
async def register_tenant(payload: TenantCreate, request: Request) -> TenantOut:
    """Register or update a plug-and-play business help-center tenant."""
    svc = _get_service(request)
    row = await svc.db.ensure_tenant(
        tenant_id=payload.tenant_id,
        name=payload.name,
        sitemap_url=payload.sitemap_url,
        article_url_prefix=payload.article_url_prefix,
        brand_voice=payload.brand_voice,
    )
    return TenantOut(**row)


@router.get("/v1/tenants", response_model=list[TenantOut], tags=["tenants"])
async def list_tenants(request: Request) -> list[TenantOut]:
    """List configured business tenants."""
    svc = _get_service(request)
    async with svc.db.connect() as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute("SELECT * FROM tenants ORDER BY created_at ASC")
        return [TenantOut(**dict(r)) for r in await cur.fetchall()]


@router.post("/v1/query", response_model=QueryResponse, tags=["query"])
@router.post("/query", response_model=QueryResponse, include_in_schema=False)
async def query_knowledge(payload: QueryRequest, request: Request) -> QueryResponse:
    """Answer a product question using hybrid multimodal RAG with verified citations."""
    svc = _get_service(request)
    req_id = request.headers.get("X-Request-ID") or f"req_{uuid.uuid4().hex[:12]}"
    tenant_hdr = request.headers.get("X-Tenant-ID")
    if tenant_hdr and payload.tenant_id == "brilliant_directories":
        payload = payload.model_copy(update={"tenant_id": tenant_hdr})
    return await svc.answer_question(payload, request_id=req_id)


@router.post("/v1/ingestion/run", response_model=IngestionRunOut, tags=["ingestion"])
@router.post("/ingestion/run", response_model=IngestionRunOut, include_in_schema=False)
async def trigger_ingestion(
    payload: IngestionRunRequest,
    background_tasks: BackgroundTasks,
    request: Request,
) -> IngestionRunOut:
    """Start a polite full or incremental sitemap ingestion run."""
    svc = _get_service(request)
    run_id = f"run_{uuid.uuid4().hex[:12]}"
    started_at = utc_now_iso()
    snap_ver = await svc.db.get_next_snapshot_version(payload.tenant_id)

    async with svc.db.connect() as conn:
        cur = await conn.execute(
            "SELECT tenant_id FROM tenants WHERE tenant_id = ?", (payload.tenant_id,)
        )
        if not await cur.fetchone():
            raise HTTPException(status_code=404, detail=f"Tenant '{payload.tenant_id}' not found")

        if payload.background:
            await conn.execute(
                """
                INSERT INTO ingestion_runs
                (run_id, tenant_id, mode, status, started_at, snapshot_version)
                VALUES (?, ?, ?, 'queued', ?, ?)
                """,
                (run_id, payload.tenant_id, payload.mode, started_at, snap_ver),
            )
            await conn.commit()

    if payload.background:
        background_tasks.add_task(
            svc.crawler.run_ingestion,
            tenant_id=payload.tenant_id,
            mode=payload.mode,
            max_pages=payload.max_pages,
            run_vision=payload.run_vision,
            run_id=run_id,
        )
        return IngestionRunOut(
            run_id=run_id,
            tenant_id=payload.tenant_id,
            mode=payload.mode,
            status="queued",
            started_at=started_at,
            snapshot_version=snap_ver,
        )

    result = await svc.crawler.run_ingestion(
        tenant_id=payload.tenant_id,
        mode=payload.mode,
        max_pages=payload.max_pages,
        run_vision=payload.run_vision,
        run_id=run_id,
    )
    return IngestionRunOut(**result)


@router.get("/v1/ingestion/status", response_model=list[IngestionRunOut], tags=["ingestion"])
@router.get("/ingestion/status", response_model=list[IngestionRunOut], include_in_schema=False)
async def ingestion_status(
    request: Request,
    tenant_id: str = Query(default="brilliant_directories"),
    limit: int = Query(default=10, ge=1, le=50),
) -> list[IngestionRunOut]:
    """List recent ingestion runs and diff counts."""
    svc = _get_service(request)
    async with svc.db.connect() as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute(
            """
            SELECT * FROM ingestion_runs
            WHERE tenant_id = ?
            ORDER BY started_at DESC
            LIMIT ?
            """,
            (tenant_id, limit),
        )
        return [IngestionRunOut(**dict(r)) for r in await cur.fetchall()]


@router.post("/v1/ingestion/rollback/{run_id}", tags=["ingestion"])
async def rollback_ingestion(
    run_id: str,
    request: Request,
    tenant_id: str = Query(default="brilliant_directories"),
) -> dict[str, Any]:
    """Roll back an ingestion run and restore previous active article versions."""
    svc = _get_service(request)
    return await svc.crawler.rollback_run(tenant_id, run_id)


@router.post("/v1/escalations", response_model=EscalationOut, tags=["escalations"])
@router.post("/escalations", response_model=EscalationOut, include_in_schema=False)
async def create_escalation(payload: EscalationCreate, request: Request) -> EscalationOut:
    """Create a task for a human product expert."""
    svc = _get_service(request)
    return await svc.create_escalation(payload)


@router.get("/v1/escalations", response_model=list[EscalationOut], tags=["escalations"])
@router.get("/escalations", response_model=list[EscalationOut], include_in_schema=False)
async def list_escalations(
    request: Request,
    tenant_id: str = Query(default="brilliant_directories"),
    status: str | None = Query(default=None),
) -> list[EscalationOut]:
    """List human expert escalation tasks."""
    svc = _get_service(request)
    async with svc.db.connect() as conn:
        conn.row_factory = aiosqlite.Row
        if status:
            cur = await conn.execute(
                "SELECT * FROM escalations WHERE tenant_id = ? AND status = ? ORDER BY created_at DESC",
                (tenant_id, status),
            )
        else:
            cur = await conn.execute(
                "SELECT * FROM escalations WHERE tenant_id = ? ORDER BY created_at DESC",
                (tenant_id,),
            )
        return [svc._row_to_escalation(r) for r in await cur.fetchall()]


@router.post("/v1/escalations/{escalation_id}/resolve", response_model=EscalationOut, tags=["escalations"])
@router.post("/escalations/{escalation_id}/resolve", response_model=EscalationOut, include_in_schema=False)
async def resolve_escalation(
    escalation_id: str,
    payload: EscalationResolveRequest,
    request: Request,
) -> EscalationOut:
    """Record a human expert answer and promote it into searchable memory."""
    svc = _get_service(request)
    try:
        return await svc.resolve_escalation(escalation_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/v1/escalations/{escalation_id}/deactivate", tags=["escalations"])
async def deactivate_escalation_memory(escalation_id: str, request: Request) -> dict[str, Any]:
    """Deactivate / roll back an expert answer from retrieval memory."""
    svc = _get_service(request)
    try:
        return await svc.deactivate_expert_knowledge(escalation_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/v1/articles", tags=["corpus"])
async def list_articles(
    request: Request,
    tenant_id: str = Query(default="brilliant_directories"),
    active_only: bool = Query(default=True),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Inspect ingested articles and screenshot counts."""
    svc = _get_service(request)
    where = "WHERE tenant_id = ?" + (" AND active = 1" if active_only else "")
    async with svc.db.connect() as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute(
            f"""
            SELECT url, article_id, title, category, folder, active, version, lastmod, updated_at
            FROM articles {where}
            ORDER BY updated_at DESC LIMIT ? OFFSET ?
            """,
            (tenant_id, limit, offset),
        )
        items = [dict(r) for r in await cur.fetchall()]
        cnt_cur = await conn.execute(f"SELECT COUNT(*) FROM articles {where}", (tenant_id,))
        total = int((await cnt_cur.fetchone() or [0])[0])
        return {"total": total, "items": items}


@router.get("/v1/metrics", tags=["system"])
async def get_metrics(
    request: Request,
    tenant_id: str = Query(default="brilliant_directories"),
) -> dict[str, Any]:
    """Return query latency, cost, and answer/abstention telemetry."""
    svc = _get_service(request)
    async with svc.db.connect() as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute(
            """
            SELECT status, COUNT(*) as count, AVG(latency_ms) as avg_latency_ms,
                   SUM(cost_usd) as total_cost_usd, AVG(confidence) as avg_confidence
            FROM query_telemetry
            WHERE tenant_id = ?
            GROUP BY status
            """,
            (tenant_id,),
        )
        breakdown = [dict(r) for r in await cur.fetchall()]
        return {"tenant_id": tenant_id, "breakdown": breakdown}
