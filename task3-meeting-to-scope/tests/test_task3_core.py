"""Unit and integration tests for Task 3: Meeting to Scope of Work."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.agents.pipeline import MeetingScopePipeline
from app.core.config import Settings
from app.core.database import ScopeDatabase
from app.core.schemas import (
    ApprovalDecisionRequest,
    EstimateSummary,
    StructuredRequirement,
    TaskEstimateItem,
    TranscriptIngestRequest,
)
from app.main import create_app
from app.scope_diff.diff_engine import compare_against_approved_baseline
from app.transcripts.chunker import chunk_passages, parse_transcript_passages
from app.transcripts.sample_meetings import SAMPLE_MEETINGS


def test_long_transcript_chunking_with_overlap() -> None:
    lines = [
        f"[00:0{i // 60}:{i % 60:02d}] Client (Maya): Requirement item number {i} for directory search."
        for i in range(1, 140)
    ]
    passages = parse_transcript_passages("\n".join(lines))
    assert len(passages) == 139
    assert passages[0].passage_id == "P001"
    chunks = chunk_passages(passages, max_chars=2200, overlap_chars=300)
    assert len(chunks) >= 3
    # Confirm overlap shares at least one passage ID between consecutive chunks
    overlap = set(chunks[0].passage_ids) & set(chunks[1].passage_ids)
    assert len(overlap) >= 1


def test_approved_baseline_diff_detects_added_modified_removed_and_out_of_scope() -> None:
    base_reqs = [
        StructuredRequirement(
            req_id="REQ-001",
            title="Sidebar search filters",
            description="Add category and location filters to search sidebar.",
        ),
        StructuredRequirement(
            req_id="REQ-002",
            title="AI natural language search assistant",
            description="Add AI assistant on homepage.",
        ),
    ]
    base_est = EstimateSummary(
        tasks=[
            TaskEstimateItem(
                task_id="T1",
                req_id="REQ-001",
                deliverable="Sidebar search filters",
                task_name="Configure filters",
                work_type="configuration",
                low_hours=2,
                likely_hours=3,
                high_hours=4,
                reasoning="Native",
            ),
            TaskEstimateItem(
                task_id="T2",
                req_id="REQ-002",
                deliverable="AI search",
                task_name="Build AI assistant",
                work_type="custom_dev",
                low_hours=12,
                likely_hours=18,
                high_hours=26,
                reasoning="Custom",
            ),
        ],
        total_low_hours=14,
        total_likely_hours=21,
        total_high_hours=30,
    )

    new_reqs = [
        StructuredRequirement(
            req_id="REQ-001",
            title="Sidebar search filters",
            description="Add category, location filters, and persist last 3 filters in local storage.",
        ),
        StructuredRequirement(
            req_id="REQ-003",
            title="Saved Search Email Alerts",
            description="Send weekly email alerts for saved contractor searches.",
        ),
        StructuredRequirement(
            req_id="REQ-004",
            title="Real-time NetSuite ERP inventory sync",
            description="Two-way NetSuite ERP inventory sync with member listings.",
            source_quote="connect NetSuite ERP inventory sync before launch",
        ),
    ]
    new_est = EstimateSummary(
        tasks=[
            TaskEstimateItem(
                task_id="T1",
                req_id="REQ-001",
                deliverable="Sidebar search filters",
                task_name="Custom persisted filters",
                work_type="custom_dev",
                low_hours=5,
                likely_hours=8,
                high_hours=12,
                reasoning="Local storage state",
            ),
            TaskEstimateItem(
                task_id="T3",
                req_id="REQ-003",
                deliverable="Saved Search Email Alerts",
                task_name="Build weekly alert job",
                work_type="custom_dev",
                low_hours=6,
                likely_hours=9,
                high_hours=14,
                reasoning="Cron + email",
            ),
            TaskEstimateItem(
                task_id="T4",
                req_id="REQ-004",
                deliverable="NetSuite ERP sync",
                task_name="ERP two-way connector",
                work_type="integration",
                low_hours=20,
                likely_hours=30,
                high_hours=45,
                reasoning="External ERP API",
            ),
        ],
        total_low_hours=31,
        total_likely_hours=47,
        total_high_hours=71,
    )

    report = compare_against_approved_baseline(
        baseline_version=1,
        new_version=2,
        baseline_reqs=base_reqs,
        new_reqs=new_reqs,
        baseline_estimate=base_est,
        new_estimate=new_est,
        hourly_rate=100.0,
    )

    types = {c.req_id: c.change_type for c in report.changes}
    assert types["REQ-001"] == "modified"
    assert types["REQ-002"] == "removed"
    assert types["REQ-003"] == "added"
    assert types["REQ-004"] == "out_of_scope"
    assert report.out_of_scope_count == 1
    assert report.net_hour_delta_likely == 26.0
    assert report.net_cost_delta_likely == 2600.0


@pytest.mark.asyncio
async def test_pipeline_human_approval_gate_and_followup_diff(tmp_path: Path) -> None:
    settings = Settings(
        task3_db_path=str(tmp_path / "scope.db"),
        task1_api_url="http://127.0.0.1:59998",  # test graceful unreachable KB
        anthropic_api_key="",
    )
    db = ScopeDatabase(settings.db_file)
    await db.init()
    pipe = MeetingScopePipeline(db, settings)

    rev1 = await pipe.process_transcript(
        TranscriptIngestRequest(
            project_name=SAMPLE_MEETINGS[0]["project_name"],
            meeting_label=SAMPLE_MEETINGS[0]["meeting_label"],
            meeting_date=SAMPLE_MEETINGS[0]["meeting_date"],
            transcript_text=SAMPLE_MEETINGS[0]["transcript_text"],
        )
    )
    assert rev1.approval_status == "pending_approval"
    assert rev1.is_approved_baseline is False
    assert len(rev1.requirements) >= 1
    assert all(f.classification == "needs_clarification" for f in rev1.feasibility)

    # Human approves revision 1 as baseline
    approved = await pipe.decide_approval(
        rev1.revision_id,
        ApprovalDecisionRequest(decision="approve", reviewer="senior_lead", notes="Baseline signed off"),
    )
    assert approved.approval_status == "approved"
    assert approved.is_approved_baseline is True

    # Follow-up Meeting C automatically diffs against approved baseline v1
    rev2 = await pipe.process_transcript(
        TranscriptIngestRequest(
            project_id=rev1.project_id,
            project_name=SAMPLE_MEETINGS[2]["project_name"],
            meeting_label=SAMPLE_MEETINGS[2]["meeting_label"],
            meeting_date=SAMPLE_MEETINGS[2]["meeting_date"],
            transcript_text=SAMPLE_MEETINGS[2]["transcript_text"],
        )
    )
    assert rev2.version == 2
    assert rev2.change_report is not None
    assert rev2.change_report.baseline_version == 1
    assert rev2.approval_status == "pending_approval"


def test_task3_fastapi_smoke(tmp_path: Path) -> None:
    settings = Settings(
        task3_db_path=str(tmp_path / "api_scope.db"),
        task1_api_url="http://127.0.0.1:59998",
        anthropic_api_key="",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        h = client.get("/health")
        assert h.status_code == 200
        assert h.json()["service"] == "meeting-to-scope"

        samples = client.get("/v1/sample-meetings")
        assert samples.status_code == 200
        assert samples.json()["total"] == 3
