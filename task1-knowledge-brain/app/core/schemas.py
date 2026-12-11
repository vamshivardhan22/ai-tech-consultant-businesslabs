"""Typed request, response, and domain schemas for Task 1."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class TenantCreate(BaseModel):
    """Payload to register or update a plug-and-play business tenant."""

    tenant_id: str = Field(..., min_length=2, max_length=64, pattern=r"^[a-z0-9_-]+$")
    name: str = Field(..., min_length=2, max_length=120)
    sitemap_url: str = Field(..., min_length=8)
    article_url_prefix: str = Field(default="/support/solutions/articles/")
    brand_voice: str = Field(
        default="Clear, concise, polite, and grounded in product documentation."
    )


class TenantOut(TenantCreate):
    """Stored tenant record."""

    created_at: str


class IngestionRunRequest(BaseModel):
    """Trigger a full or incremental sitemap ingestion run."""

    tenant_id: str = Field(default="brilliant_directories")
    mode: Literal["incremental", "full"] = "incremental"
    max_pages: int | None = Field(default=None, ge=1, le=5000)
    run_vision: bool = True
    background: bool = True


class IngestionRunOut(BaseModel):
    """Status and counters for an ingestion run."""

    run_id: str
    tenant_id: str
    mode: str
    status: Literal["queued", "running", "completed", "failed", "rolled_back"]
    started_at: str
    finished_at: str | None = None
    pages_total_sitemap: int = 0
    pages_added: int = 0
    pages_updated: int = 0
    pages_unchanged: int = 0
    pages_removed: int = 0
    pages_failed: int = 0
    images_processed: int = 0
    snapshot_version: int = 1
    error_summary: str | None = None


class SourceCitation(BaseModel):
    """Verifiable source citation returned with a RAG answer."""

    title: str
    url: str
    category: str = ""
    folder: str = ""
    section_heading: str = ""
    relevance: float = Field(ge=0.0, le=1.0)
    snippet: str = ""
    source_type: Literal["article", "expert_knowledge"] = "article"


class ImageReference(BaseModel):
    """Relevant screenshot metadata matched to an answer."""

    article_url: str
    image_url: str
    alt_text: str = ""
    vision_caption: str = ""
    uncertainty_note: str = ""


class QueryRequest(BaseModel):
    """Question payload sent by UI or downstream Tasks 2 and 3."""

    question: str = Field(..., min_length=2, max_length=4000)
    tenant_id: str = Field(default="brilliant_directories")
    top_k: int = Field(default=6, ge=1, le=20)
    include_images: bool = True
    auto_escalate: bool = True
    retrieval_mode: Literal["hybrid", "vector", "bm25"] = "hybrid"
    model_override: str | None = None
    context: str | None = None


class QueryResponse(BaseModel):
    """Stable API response contract consumed by Tasks 2 and 3."""

    answer: str
    status: Literal["answered", "insufficient_evidence", "error"]
    sources: list[SourceCitation] = Field(default_factory=list)
    image_references: list[ImageReference] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    needs_human: bool = False
    escalation_id: str | None = None
    uncertainty_reason: str | None = None
    model_used: str = ""
    prompt_version: str = "qa-v1.0"
    latency_ms: int = 0
    cost_usd: float = 0.0
    request_id: str = ""


class EscalationCreate(BaseModel):
    """Create a task for a human product expert."""

    tenant_id: str = Field(default="brilliant_directories")
    question: str = Field(..., min_length=2, max_length=4000)
    context: str = ""
    reason: str = "Insufficient evidence in knowledge base"
    candidate_sources: list[SourceCitation] = Field(default_factory=list)


class EscalationResolveRequest(BaseModel):
    """Human expert resolution flowing back into versioned memory."""

    expert_answer: str = Field(..., min_length=5, max_length=8000)
    expert_sources: list[str] = Field(default_factory=list)
    resolved_by: str = Field(default="product_expert")
    expires_at: datetime | None = None
    promote_to_memory: bool = True


class EscalationOut(BaseModel):
    """Stored escalation record."""

    id: str
    tenant_id: str
    question: str
    context: str
    reason: str
    candidate_sources: list[SourceCitation] = Field(default_factory=list)
    status: Literal["open", "resolved", "dismissed"]
    expert_answer: str | None = None
    expert_sources: list[str] = Field(default_factory=list)
    resolved_by: str | None = None
    expires_at: str | None = None
    created_at: str
    resolved_at: str | None = None


class HealthResponse(BaseModel):
    """Service health & corpus readiness summary."""

    status: Literal["ok", "degraded"]
    service: str
    version: str
    active_articles: int
    active_chunks: int
    active_images: int
    open_escalations: int
    anthropic_configured: bool
