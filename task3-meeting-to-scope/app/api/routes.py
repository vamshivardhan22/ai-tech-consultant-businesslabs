"""REST API endpoints for Task 3: Meeting to Scope of Work."""

from __future__ import annotations

from typing import Any

import aiosqlite
from fastapi import APIRouter, HTTPException, Request

from app.agents.pipeline import MeetingScopePipeline
from app.core.schemas import (
    ApprovalDecisionRequest,
    ScopeRevisionOut,
    TranscriptIngestRequest,
)
from app.transcripts.sample_meetings import SAMPLE_MEETINGS

router = APIRouter()


def _get_pipeline(request: Request) -> MeetingScopePipeline:
    return request.app.state.scope_pipeline  # type: ignore[no-any-return]


@router.get("/health", tags=["system"])
async def health_check(request: Request) -> dict[str, Any]:
    """Return service health and Task 1 Knowledge Brain connectivity."""
    pipe = _get_pipeline(request)
    kb_health = await pipe.kb_client.health()
    return {
        "status": "ok",
        "service": pipe.settings.service_name,
        "language": "python",
        "knowledge_brain": kb_health,
        "anthropic_configured": bool(pipe.settings.anthropic_api_key),
    }


@router.get("/v1/sample-meetings", tags=["transcripts"])
async def list_sample_meetings() -> dict[str, Any]:
    """Return the 3 role-play meeting scenarios (Meetings A, B, and C follow-up)."""
    return {"total": len(SAMPLE_MEETINGS), "items": SAMPLE_MEETINGS}


@router.post("/v1/transcripts/process", response_model=ScopeRevisionOut, tags=["scope"])
async def process_transcript(
    payload: TranscriptIngestRequest, request: Request
) -> ScopeRevisionOut:
    """Run the 5-agent pipeline on a transcript (or follow-up transcript linked to project_id)."""
    pipe = _get_pipeline(request)
    return await pipe.process_transcript(payload)


@router.get("/v1/projects", tags=["projects"])
async def list_projects(request: Request) -> dict[str, Any]:
    """List projects with latest revision summary."""
    pipe = _get_pipeline(request)
    async with pipe.db.connect() as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute("SELECT * FROM projects ORDER BY updated_at DESC")
        projects = [dict(r) for r in await cur.fetchall()]
        return {"total": len(projects), "items": projects}


@router.get("/v1/projects/{project_id}/revisions", response_model=list[ScopeRevisionOut], tags=["projects"])
async def list_project_revisions(project_id: str, request: Request) -> list[ScopeRevisionOut]:
    """List all scope revisions and baseline history for a project."""
    pipe = _get_pipeline(request)
    async with pipe.db.connect() as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute(
            "SELECT * FROM scope_revisions WHERE project_id = ? ORDER BY version DESC",
            (project_id,),
        )
        return [pipe.row_to_revision(r) for r in await cur.fetchall()]


@router.post("/v1/revisions/{revision_id}/decide", response_model=ScopeRevisionOut, tags=["approval"])
async def decide_revision_approval(
    revision_id: str, payload: ApprovalDecisionRequest, request: Request
) -> ScopeRevisionOut:
    """Human-in-the-loop approval gate before any scope or proposal can be sent."""
    pipe = _get_pipeline(request)
    try:
        return await pipe.decide_approval(revision_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/v1/projects/{project_id}/audit", tags=["approval"])
async def project_audit_log(project_id: str, request: Request) -> dict[str, Any]:
    """Return human approval and rejection audit history."""
    pipe = _get_pipeline(request)
    async with pipe.db.connect() as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute(
            "SELECT * FROM approval_audit_log WHERE project_id = ? ORDER BY id DESC",
            (project_id,),
        )
        return {"project_id": project_id, "audit_log": [dict(r) for r in await cur.fetchall()]}
