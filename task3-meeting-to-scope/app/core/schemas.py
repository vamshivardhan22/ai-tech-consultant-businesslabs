"""Strict Pydantic schemas for Task 3 multi-agent handoffs, diffs, and human approvals."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class TranscriptIngestRequest(BaseModel):
    """Upload a meeting transcript to start a project or attach a follow-up meeting."""

    project_id: str | None = None
    project_name: str = Field(default="Client Project", min_length=2, max_length=200)
    tenant_id: str = Field(default="brilliant_directories")
    meeting_label: str = Field(default="Meeting A", min_length=1, max_length=100)
    meeting_date: str = Field(default="2026-12-12")
    transcript_text: str = Field(..., min_length=20, max_length=250000)
    hourly_rate: float = Field(default=100.0, gt=0)
    currency: str = Field(default="USD", min_length=3, max_length=6)
    model_override: str | None = None


class StructuredRequirement(BaseModel):
    """Single requirement extracted from transcript with source provenance."""

    req_id: str
    title: str
    description: str
    source_passages: list[str] = Field(default_factory=list)
    source_quote: str = ""
    status: Literal["confirmed", "unclear", "disputed"] = "confirmed"
    priority: Literal["must_have", "should_have", "optional"] = "must_have"
    explicit_or_inferred: Literal["explicit", "inferred"] = "explicit"
    acceptance_criteria: str = ""
    dependencies: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)


class FeasibilityCheck(BaseModel):
    """Result from querying Task 1 Knowledge Brain for a requirement."""

    req_id: str
    classification: Literal[
        "existing_configuration",
        "existing_with_limitation",
        "potential_custom_dev",
        "needs_clarification",
    ]
    kb_status: str = "answered"
    summary: str
    cited_urls: list[str] = Field(default_factory=list)
    estimated_hours_saved: float = 0.0


class ScopeOfWork(BaseModel):
    """10-section structured Scope of Work document."""

    project_objective: str
    current_problem: str
    agreed_requirements: list[str] = Field(default_factory=list)
    proposed_solution: str
    deliverables: list[dict[str, str]] = Field(default_factory=list)
    explicit_exclusions: list[str] = Field(default_factory=list)
    assumptions_and_dependencies: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    client_responsibilities: list[str] = Field(default_factory=list)
    open_questions_and_risks: list[str] = Field(default_factory=list)


class TaskEstimateItem(BaseModel):
    """Granular engineering task with Low / Likely / High hour estimates."""

    task_id: str
    req_id: str
    deliverable: str
    task_name: str
    work_type: Literal["configuration", "custom_dev", "integration", "qa_deployment"]
    low_hours: float = Field(ge=0.0)
    likely_hours: float = Field(ge=0.0)
    high_hours: float = Field(ge=0.0)
    reasoning: str
    assumptions: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)


class EstimateSummary(BaseModel):
    """Aggregated hours, commercial quote range, and native-config savings."""

    tasks: list[TaskEstimateItem] = Field(default_factory=list)
    total_low_hours: float = 0.0
    total_likely_hours: float = 0.0
    total_high_hours: float = 0.0
    hourly_rate: float = 100.0
    currency: str = "USD"
    estimated_cost_low: float = 0.0
    estimated_cost_likely: float = 0.0
    estimated_cost_high: float = 0.0
    hours_saved_via_existing_features: float = 0.0
    cost_saved_via_existing_features: float = 0.0


class ClientProposal(BaseModel):
    """Client-ready commercial proposal requiring human approval."""

    executive_summary: str
    client_problem_and_solution: str
    scope_and_deliverables: list[str] = Field(default_factory=list)
    timeline_and_milestones: list[str] = Field(default_factory=list)
    effort_and_pricing_summary: str
    client_responsibilities: list[str] = Field(default_factory=list)
    exclusions_and_dependencies: list[str] = Field(default_factory=list)
    risks_and_open_questions: list[str] = Field(default_factory=list)
    approval_and_next_steps: str


class ScopeChangeItem(BaseModel):
    """Single item in a follow-up change report compared against the approved baseline."""

    change_type: Literal["added", "modified", "removed", "out_of_scope"]
    req_id: str
    title: str
    details: str
    hour_delta_likely: float = 0.0
    cost_delta_likely: float = 0.0
    requires_change_order: bool = False


class ChangeReport(BaseModel):
    """Comparison between a follow-up meeting and the human-approved baseline."""

    baseline_version: int
    new_version: int
    changes: list[ScopeChangeItem] = Field(default_factory=list)
    net_hour_delta_likely: float = 0.0
    net_cost_delta_likely: float = 0.0
    out_of_scope_count: int = 0
    summary: str = ""


class ScopeRevisionOut(BaseModel):
    """Complete generated revision awaiting or holding human approval."""

    revision_id: str
    project_id: str
    version: int
    meeting_label: str
    approval_status: Literal["pending_approval", "approved", "rejected"]
    is_approved_baseline: bool
    approved_by: str | None = None
    approved_at: str | None = None
    requirements: list[StructuredRequirement]
    feasibility: list[FeasibilityCheck]
    scope_of_work: ScopeOfWork
    estimate: EstimateSummary
    proposal: ClientProposal
    clarifying_questions: list[str]
    change_report: ChangeReport | None = None
    model_used: str
    prompt_version: str
    latency_ms: int
    cost_usd: float
    created_at: str


class ApprovalDecisionRequest(BaseModel):
    """Human approval or rejection before any proposal can leave the company."""

    decision: Literal["approve", "reject"]
    reviewer: str = Field(default="senior_consultant", min_length=2)
    notes: str = ""
