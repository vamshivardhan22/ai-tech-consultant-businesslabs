"""5-agent Meeting-to-Scope orchestration pipeline with baseline diff and human approval gate."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any

import aiosqlite
import anthropic
import structlog

from app.agents.knowledge_client import Task1KnowledgeClient
from app.agents.llm_router import invoke_structured_tool, resolve_provider_and_model
from app.agents.prompts import (
    ANALYST_SYSTEM_PROMPT,
    ANALYST_TOOL,
    FEASIBILITY_SYSTEM_PROMPT,
    FEASIBILITY_TOOL,
    PROPOSAL_SYSTEM_PROMPT,
    PROPOSAL_TOOL,
    SCOPE_AND_ESTIMATE_SYSTEM_PROMPT,
    SCOPE_ESTIMATE_TOOL,
    SCOPE_PROMPT_VERSION,
)
from app.core.config import Settings
from app.core.database import ScopeDatabase, dumps_json, utc_now_iso
from app.core.schemas import (
    ApprovalDecisionRequest,
    ChangeReport,
    ClientProposal,
    EstimateSummary,
    FeasibilityCheck,
    ScopeOfWork,
    ScopeRevisionOut,
    StructuredRequirement,
    TaskEstimateItem,
    TranscriptIngestRequest,
)
from app.scope_diff.diff_engine import compare_against_approved_baseline
from app.transcripts.chunker import chunk_passages, parse_transcript_passages

logger = structlog.get_logger(__name__)


class MeetingScopePipeline:
    """Orchestrates Transcript Analyst -> Feasibility -> Scope -> Estimator -> Proposal + Diff."""

    def __init__(self, db: ScopeDatabase, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self.kb_client = Task1KnowledgeClient(settings.task1_api_url)
        self._anthropic = (
            anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
            if settings.anthropic_api_key
            else None
        )

    async def process_transcript(self, req: TranscriptIngestRequest) -> ScopeRevisionOut:
        """Run all 5 agents on a transcript and optionally diff against approved baseline."""
        t0 = time.perf_counter()
        now = utc_now_iso()
        _provider, model_id = resolve_provider_and_model(
            requested_model=req.model_override,
            anthropic_key=self.settings.anthropic_api_key,
            compat_key=self.settings.compat_api_key,
            default_claude_model=self.settings.claude_default_model,
            default_compat_model=self.settings.compat_default_model,
        )
        project_id = req.project_id or f"prj_{uuid.uuid4().hex[:10]}"
        transcript_id = f"trn_{uuid.uuid4().hex[:10]}"
        revision_id = f"rev_{uuid.uuid4().hex[:10]}"

        passages = parse_transcript_passages(req.transcript_text)
        chunks = chunk_passages(
            passages,
            max_chars=self.settings.transcript_chunk_chars,
            overlap_chars=self.settings.transcript_chunk_overlap,
        )

        # Ensure project row & check previous approved baseline
        baseline_row: aiosqlite.Row | None = None
        next_version = 1
        async with self.db.connect() as conn:
            conn.row_factory = aiosqlite.Row
            cur = await conn.execute(
                "SELECT * FROM projects WHERE project_id = ?", (project_id,)
            )
            proj = await cur.fetchone()
            if proj is None:
                await conn.execute(
                    """
                    INSERT INTO projects
                    (project_id, tenant_id, name, hourly_rate, currency, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        project_id,
                        req.tenant_id,
                        req.project_name,
                        req.hourly_rate,
                        req.currency,
                        now,
                        now,
                    ),
                )
            else:
                await conn.execute(
                    "UPDATE projects SET updated_at = ? WHERE project_id = ?",
                    (now, project_id),
                )

            cur_v = await conn.execute(
                "SELECT COALESCE(MAX(version), 0) FROM scope_revisions WHERE project_id = ?",
                (project_id,),
            )
            v_row = await cur_v.fetchone()
            next_version = (int(v_row[0]) if v_row else 0) + 1

            cur_base = await conn.execute(
                """
                SELECT * FROM scope_revisions
                WHERE project_id = ? AND is_approved_baseline = 1
                ORDER BY version DESC LIMIT 1
                """,
                (project_id,),
            )
            baseline_row = await cur_base.fetchone()

            await conn.execute(
                """
                INSERT INTO transcripts
                (transcript_id, project_id, meeting_label, meeting_date, raw_text, passage_count, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    transcript_id,
                    project_id,
                    req.meeting_label,
                    req.meeting_date,
                    req.transcript_text,
                    len(passages),
                    now,
                ),
            )
            await conn.commit()

        total_cost = 0.0

        # Agent 1: Transcript Analyst (staged across chunks)
        requirements, clarifying_qs, c1 = await self._run_transcript_analyst(chunks, model_id)
        total_cost += c1

        # Agent 2: Product Feasibility Agent (calls Task 1 API per requirement)
        feasibility, c2 = await self._run_feasibility_checks(
            tenant_id=req.tenant_id,
            requirements=requirements,
            request_id=revision_id,
            model_id=self.settings.claude_fast_model,
        )
        total_cost += c2

        # Agents 3 & 4: Scope Architect + Estimator
        scope_of_work, estimate, c34 = await self._run_scope_and_estimate(
            project_name=req.project_name,
            requirements=requirements,
            feasibility=feasibility,
            hourly_rate=req.hourly_rate,
            currency=req.currency,
            model_id=model_id,
        )
        total_cost += c34

        # Agent 5: Proposal & Review Agent
        proposal, c5 = await self._run_proposal_agent(
            project_name=req.project_name,
            scope_of_work=scope_of_work,
            feasibility=feasibility,
            estimate=estimate,
            clarifying_questions=clarifying_qs,
            model_id=model_id,
        )
        total_cost += c5

        # Optional Follow-Up Diff strictly against human-approved baseline
        change_report: ChangeReport | None = None
        if baseline_row is not None:
            base_reqs = [
                StructuredRequirement(**r)
                for r in json.loads(str(baseline_row["requirements_json"]))
            ]
            base_est = EstimateSummary(**json.loads(str(baseline_row["estimate_json"])))
            change_report = compare_against_approved_baseline(
                baseline_version=int(baseline_row["version"]),
                new_version=next_version,
                baseline_reqs=base_reqs,
                new_reqs=requirements,
                baseline_estimate=base_est,
                new_estimate=estimate,
                hourly_rate=req.hourly_rate,
            )

        latency_ms = int((time.perf_counter() - t0) * 1000)

        async with self.db.connect() as conn:
            await conn.execute(
                """
                INSERT INTO scope_revisions
                (revision_id, project_id, transcript_id, version, meeting_label,
                 approval_status, is_approved_baseline, requirements_json, feasibility_json,
                 scope_json, estimate_json, proposal_json, clarifying_questions_json,
                 change_report_json, model_used, prompt_version, latency_ms, cost_usd, created_at)
                VALUES (?, ?, ?, ?, ?, 'pending_approval', 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    revision_id,
                    project_id,
                    transcript_id,
                    next_version,
                    req.meeting_label,
                    dumps_json([r.model_dump() for r in requirements]),
                    dumps_json([f.model_dump() for f in feasibility]),
                    dumps_json(scope_of_work.model_dump()),
                    dumps_json(estimate.model_dump()),
                    dumps_json(proposal.model_dump()),
                    dumps_json(clarifying_qs),
                    dumps_json(change_report.model_dump()) if change_report else None,
                    model_id,
                    SCOPE_PROMPT_VERSION,
                    latency_ms,
                    round(total_cost, 6),
                    now,
                ),
            )
            await conn.commit()

        return ScopeRevisionOut(
            revision_id=revision_id,
            project_id=project_id,
            version=next_version,
            meeting_label=req.meeting_label,
            approval_status="pending_approval",
            is_approved_baseline=False,
            requirements=requirements,
            feasibility=feasibility,
            scope_of_work=scope_of_work,
            estimate=estimate,
            proposal=proposal,
            clarifying_questions=clarifying_qs,
            change_report=change_report,
            model_used=model_id,
            prompt_version=SCOPE_PROMPT_VERSION,
            latency_ms=latency_ms,
            cost_usd=round(total_cost, 6),
            created_at=now,
        )

    async def decide_approval(
        self, revision_id: str, body: ApprovalDecisionRequest
    ) -> ScopeRevisionOut:
        """Enforce human approval gate before any scope/proposal is approved as baseline."""
        now = utc_now_iso()
        async with self.db.connect() as conn:
            conn.row_factory = aiosqlite.Row
            cur = await conn.execute(
                "SELECT * FROM scope_revisions WHERE revision_id = ?", (revision_id,)
            )
            row = await cur.fetchone()
            if not row:
                raise KeyError(f"Revision '{revision_id}' not found")
            project_id = str(row["project_id"])

            if body.decision == "approve":
                await conn.execute(
                    "UPDATE scope_revisions SET is_approved_baseline = 0 WHERE project_id = ?",
                    (project_id,),
                )
                await conn.execute(
                    """
                    UPDATE scope_revisions
                    SET approval_status = 'approved', is_approved_baseline = 1,
                        approved_by = ?, approved_at = ?
                    WHERE revision_id = ?
                    """,
                    (body.reviewer, now, revision_id),
                )
            else:
                await conn.execute(
                    """
                    UPDATE scope_revisions
                    SET approval_status = 'rejected', is_approved_baseline = 0,
                        approved_by = ?, approved_at = ?
                    WHERE revision_id = ?
                    """,
                    (body.reviewer, now, revision_id),
                )

            await conn.execute(
                """
                INSERT INTO approval_audit_log
                (project_id, revision_id, decision, reviewer, notes, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (project_id, revision_id, body.decision, body.reviewer, body.notes, now),
            )
            await conn.commit()
            cur2 = await conn.execute(
                "SELECT * FROM scope_revisions WHERE revision_id = ?", (revision_id,)
            )
            updated = await cur2.fetchone()
            assert updated is not None
            return self.row_to_revision(updated)

    async def _run_transcript_analyst(
        self, chunks: list[Any], model_id: str
    ) -> tuple[list[StructuredRequirement], list[str], float]:
        provider, active_model = resolve_provider_and_model(
            requested_model=model_id,
            anthropic_key=self.settings.anthropic_api_key,
            compat_key=self.settings.compat_api_key,
            default_claude_model=self.settings.claude_default_model,
            default_compat_model=self.settings.compat_default_model,
        )
        if provider == "none":
            return self._heuristic_extract_requirements(chunks), [
                "Confirm exact acceptance criteria and target delivery dates with the client."
            ], 0.0

        merged_reqs: list[StructuredRequirement] = []
        questions: list[str] = []
        cost = 0.0

        for ch in chunks:
            prompt = (
                f"Analyze transcript chunk #{ch.chunk_index + 1} (passages {', '.join(ch.passage_ids[:5])}..):\n\n"
                f"<transcript_chunk>\n{ch.rendered_text}\n</transcript_chunk>"
            )
            res = await invoke_structured_tool(
                provider=provider,
                model_id=active_model,
                anthropic_client=self._anthropic,
                compat_api_key=self.settings.compat_api_key,
                compat_base_url=self.settings.compat_base_url,
                system_prompt=ANALYST_SYSTEM_PROMPT,
                user_text=prompt,
                tool=ANALYST_TOOL,
                max_tokens=2000,
                temperature=0.0,
            )
            cost += res.cost_usd
            data = res.payload
            for item in data.get("requirements", []):
                if not isinstance(item, dict):
                    continue
                idx = len(merged_reqs) + 1
                item["req_id"] = f"REQ-{idx:03d}"
                item.setdefault("title", f"Requirement {idx}")
                item.setdefault("description", item["title"])
                item.setdefault("source_passages", ["P001"])
                item.setdefault("source_quote", item["description"][:120])
                if item.get("status") not in ("confirmed", "unclear", "disputed"):
                    item["status"] = "confirmed"
                if item.get("priority") not in ("must_have", "should_have", "optional"):
                    item["priority"] = "must_have"
                if item.get("explicit_or_inferred") not in ("explicit", "inferred"):
                    item["explicit_or_inferred"] = "explicit"
                item.setdefault("acceptance_criteria", "Verified in staging environment.")
                item.setdefault("dependencies", [])
                item.setdefault("open_questions", [])
                merged_reqs.append(StructuredRequirement(**item))
            for q in data.get("clarifying_questions", []):
                if str(q) not in questions:
                    questions.append(str(q))

        if not merged_reqs:
            merged_reqs = self._heuristic_extract_requirements(chunks)
            if not questions:
                questions.append("Confirm exact acceptance criteria and target delivery dates with the client.")

        return merged_reqs, questions, cost

    async def _run_feasibility_checks(
        self,
        *,
        tenant_id: str,
        requirements: list[StructuredRequirement],
        request_id: str,
        model_id: str,
    ) -> tuple[list[FeasibilityCheck], float]:
        sem = asyncio.Semaphore(2)
        provider, active_model = resolve_provider_and_model(
            requested_model=model_id,
            anthropic_key=self.settings.anthropic_api_key,
            compat_key=self.settings.compat_api_key,
            default_claude_model=self.settings.claude_fast_model,
            default_compat_model=self.settings.compat_fast_model,
        )

        async def _check_one(req: StructuredRequirement) -> tuple[FeasibilityCheck, float]:
            async with sem:
                kb = await self.kb_client.check_capability(
                    tenant_id=tenant_id,
                    requirement_title=req.title,
                    requirement_description=req.description,
                    request_id=f"{request_id}_{req.req_id}",
                )

                if not kb.available:
                    return (
                        FeasibilityCheck(
                            req_id=req.req_id,
                            classification="needs_clarification",
                            kb_status="unavailable",
                            summary=f"Knowledge Brain unreachable ({kb.error}); requires manual feasibility check.",
                            cited_urls=[],
                            estimated_hours_saved=0.0,
                        ),
                        0.0,
                    )

                if kb.status != "answered":
                    return (
                        FeasibilityCheck(
                            req_id=req.req_id,
                            classification="needs_clarification",
                            kb_status=kb.status,
                            summary=kb.answer[:300] or "Insufficient evidence in Knowledge Brain.",
                            cited_urls=kb.cited_urls,
                            estimated_hours_saved=0.0,
                        ),
                        0.0,
                    )

                if provider == "none":
                    is_config = kb.status == "answered" and any(
                        w in kb.answer.lower()
                        for w in ("setting", "admin", "enable", "built-in", "dashboard")
                    )
                    return (
                        FeasibilityCheck(
                            req_id=req.req_id,
                            classification="existing_configuration"
                            if is_config
                            else ("needs_clarification" if kb.status != "answered" else "potential_custom_dev"),
                            kb_status=kb.status,
                            summary=kb.answer[:300] or "Insufficient evidence in Knowledge Brain.",
                            cited_urls=kb.cited_urls,
                            estimated_hours_saved=10.0 if is_config else 0.0,
                        ),
                        0.0,
                    )

                prompt = (
                    f"Requirement {req.req_id}: {req.title}\n"
                    f"Description: {req.description}\n\n"
                    f"Knowledge Brain Status: {kb.status} (confidence={kb.confidence})\n"
                    f"Knowledge Brain Answer:\n{kb.answer}\n"
                    f"Cited URLs: {', '.join(kb.cited_urls) or 'none'}"
                )
                res = await invoke_structured_tool(
                    provider=provider,
                    model_id=active_model,
                    anthropic_client=self._anthropic,
                    compat_api_key=self.settings.compat_api_key,
                    compat_base_url=self.settings.compat_base_url,
                    system_prompt=FEASIBILITY_SYSTEM_PROMPT,
                    user_text=prompt,
                    tool=FEASIBILITY_TOOL,
                    max_tokens=450,
                    temperature=0.0,
                )
                payload = res.payload
                return (
                    FeasibilityCheck(
                        req_id=req.req_id,
                        classification=payload.get("classification", "needs_clarification"),
                        kb_status=kb.status,
                        summary=str(payload.get("summary") or kb.answer[:240]),
                        cited_urls=kb.cited_urls,
                        estimated_hours_saved=float(payload.get("estimated_hours_saved") or 0.0),
                    ),
                    res.cost_usd,
                )

        checked = await asyncio.gather(*(_check_one(req) for req in requirements))
        results = [item[0] for item in checked]
        cost = sum(item[1] for item in checked)
        return results, cost

    async def _run_scope_and_estimate(
        self,
        *,
        project_name: str,
        requirements: list[StructuredRequirement],
        feasibility: list[FeasibilityCheck],
        hourly_rate: float,
        currency: str,
        model_id: str,
    ) -> tuple[ScopeOfWork, EstimateSummary, float]:
        hours_saved = round(sum(f.estimated_hours_saved for f in feasibility), 1)
        cost_saved = round(hours_saved * hourly_rate, 2)

        provider, active_model = resolve_provider_and_model(
            requested_model=model_id,
            anthropic_key=self.settings.anthropic_api_key,
            compat_key=self.settings.compat_api_key,
            default_claude_model=self.settings.claude_default_model,
            default_compat_model=self.settings.compat_default_model,
        )
        if provider == "none":
            tasks: list[TaskEstimateItem] = []
            feas_by_id = {f.req_id: f for f in feasibility}
            for i, r in enumerate(requirements, start=1):
                f = feas_by_id.get(r.req_id)
                is_cfg = f is not None and f.classification == "existing_configuration"
                low, likely, high = (1.0, 2.0, 3.0) if is_cfg else (4.0, 7.0, 11.0)
                tasks.append(
                    TaskEstimateItem(
                        task_id=f"TSK-{i:03d}",
                        req_id=r.req_id,
                        deliverable=r.title,
                        task_name=f"{'Configure' if is_cfg else 'Implement'} {r.title}",
                        work_type="configuration" if is_cfg else "custom_dev",
                        low_hours=low,
                        likely_hours=likely,
                        high_hours=high,
                        reasoning=f.summary if f else "Standard engineering breakdown.",
                        assumptions=["Client provides staging credentials and test data."],
                        dependencies=r.dependencies,
                    )
                )
            sow = ScopeOfWork(
                project_objective=f"Deliver scoped enhancements for {project_name}.",
                current_problem="Client reported workflow gaps in current site setup.",
                agreed_requirements=[f"{r.req_id}: {r.title}" for r in requirements],
                proposed_solution="Combine native product configuration where verified by Knowledge Brain with targeted custom engineering.",
                deliverables=[
                    {
                        "name": r.title,
                        "description": r.description,
                        "acceptance_criteria": r.acceptance_criteria or "Verified on staging by client.",
                    }
                    for r in requirements
                ],
                explicit_exclusions=["Third-party licensing fees", "Unscoped ERP/mobile modules"],
                assumptions_and_dependencies=["Timely client feedback within 2 business days."],
                acceptance_criteria=[
                    r.acceptance_criteria or f"{r.title} passes staging QA." for r in requirements
                ],
                client_responsibilities=["Provide DNS/API credentials and sign off on staging."],
                open_questions_and_risks=[
                    q for r in requirements for q in r.open_questions
                ],
            )
            est = _build_estimate_summary(tasks, hourly_rate, currency, hours_saved, cost_saved)
            return sow, est, 0.0

        req_briefs = [
            {
                "req_id": r.req_id,
                "title": r.title,
                "status": r.status,
                "priority": r.priority,
                "acceptance_criteria": r.acceptance_criteria,
            }
            for r in requirements
        ]
        feas_briefs = [
            {
                "req_id": f.req_id,
                "classification": f.classification,
                "hours_saved": f.estimated_hours_saved,
                "summary": f.summary[:220],
            }
            for f in feasibility
        ]
        prompt = (
            f"Project: {project_name}\n"
            f"Requirements:\n{dumps_json(req_briefs)}\n\n"
            f"Feasibility Results from Task 1 KB:\n{dumps_json(feas_briefs)}"
        )
        res = await invoke_structured_tool(
            provider=provider,
            model_id=active_model,
            anthropic_client=self._anthropic,
            compat_api_key=self.settings.compat_api_key,
            compat_base_url=self.settings.compat_base_url,
            system_prompt=SCOPE_AND_ESTIMATE_SYSTEM_PROMPT,
            user_text=prompt,
            tool=SCOPE_ESTIMATE_TOOL,
            max_tokens=3000,
            temperature=0.0,
        )
        cost = res.cost_usd
        payload = res.payload
        raw_sow = payload.get("scope_of_work")
        if not isinstance(raw_sow, dict):
            raw_sow = {
                k: payload[k]
                for k in (
                    "project_objective",
                    "current_problem",
                    "agreed_requirements",
                    "proposed_solution",
                    "deliverables",
                    "explicit_exclusions",
                    "assumptions_and_dependencies",
                    "acceptance_criteria",
                    "client_responsibilities",
                    "open_questions_and_risks",
                )
                if k in payload
            }
        raw_sow.setdefault("project_objective", f"Deliver scoped enhancements for {project_name}.")
        raw_sow.setdefault("current_problem", "Client requested workflow and directory improvements.")
        raw_sow.setdefault("agreed_requirements", [f"{r.req_id}: {r.title}" for r in requirements])
        raw_sow.setdefault(
            "proposed_solution",
            "Combine verified native platform configuration with targeted custom development.",
        )
        raw_sow.setdefault(
            "deliverables",
            [
                {
                    "name": r.title,
                    "description": r.description,
                    "acceptance_criteria": r.acceptance_criteria or "Verified on staging by client.",
                }
                for r in requirements
            ],
        )
        raw_sow.setdefault("explicit_exclusions", ["Third-party subscription or API usage fees"])
        raw_sow.setdefault("assumptions_and_dependencies", ["Client provides timely staging review."])
        raw_sow.setdefault(
            "acceptance_criteria",
            [r.acceptance_criteria or f"{r.title} passes staging QA." for r in requirements],
        )
        raw_sow.setdefault("client_responsibilities", ["Provide credentials and staging sign-off."])
        raw_sow.setdefault("open_questions_and_risks", [q for r in requirements for q in r.open_questions])
        clean_deliverables: list[dict[str, str]] = []
        for idx_d, d in enumerate(raw_sow.get("deliverables") or [], start=1):
            if isinstance(d, dict):
                clean_deliverables.append(
                    {
                        "name": str(d.get("name") or f"Deliverable {idx_d}"),
                        "description": str(d.get("description") or d.get("name") or "Scoped deliverable."),
                        "acceptance_criteria": str(d.get("acceptance_criteria") or "Verified on staging by client."),
                    }
                )
            else:
                clean_deliverables.append(
                    {
                        "name": str(d),
                        "description": str(d),
                        "acceptance_criteria": "Verified on staging by client.",
                    }
                )
        raw_sow["deliverables"] = clean_deliverables
        for list_key in (
            "agreed_requirements",
            "explicit_exclusions",
            "assumptions_and_dependencies",
            "acceptance_criteria",
            "client_responsibilities",
            "open_questions_and_risks",
        ):
            val = raw_sow.get(list_key)
            if isinstance(val, str):
                raw_sow[list_key] = [val]
            elif isinstance(val, list):
                raw_sow[list_key] = [str(x) for x in val]
            else:
                raw_sow[list_key] = []
        sow = ScopeOfWork(**raw_sow)

        raw_tasks = payload.get("tasks") if isinstance(payload.get("tasks"), list) else []
        tasks = []
        feas_by_id = {f.req_id: f for f in feasibility}
        if raw_tasks:
            for i, t in enumerate(raw_tasks, start=1):
                if not isinstance(t, dict):
                    continue
                t.setdefault("task_id", f"TSK-{i:03d}")
                t.setdefault("req_id", requirements[min(i - 1, len(requirements) - 1)].req_id if requirements else f"REQ-{i:03d}")
                t.setdefault("deliverable", t.get("task_name", f"Deliverable {i}"))
                t.setdefault("task_name", f"Implement {t['deliverable']}")
                if t.get("work_type") not in ("configuration", "custom_dev", "integration", "qa_deployment"):
                    t["work_type"] = "custom_dev"
                t.setdefault("low_hours", 2.0)
                t.setdefault("likely_hours", max(float(t["low_hours"]), 4.0))
                t.setdefault("high_hours", max(float(t["likely_hours"]), 6.0))
                t.setdefault("reasoning", "Scoped based on transcript requirements and KB feasibility.")
                t.setdefault("assumptions", ["Standard staging QA cycle."])
                t.setdefault("dependencies", [])
                tasks.append(TaskEstimateItem(**t))
        else:
            for i, r in enumerate(requirements, start=1):
                f = feas_by_id.get(r.req_id)
                is_cfg = f is not None and f.classification == "existing_configuration"
                low, likely, high = (1.0, 2.0, 3.0) if is_cfg else (4.0, 7.0, 11.0)
                tasks.append(
                    TaskEstimateItem(
                        task_id=f"TSK-{i:03d}",
                        req_id=r.req_id,
                        deliverable=r.title,
                        task_name=f"{'Configure' if is_cfg else 'Implement'} {r.title}",
                        work_type="configuration" if is_cfg else "custom_dev",
                        low_hours=low,
                        likely_hours=likely,
                        high_hours=high,
                        reasoning=f.summary if f else "Standard engineering breakdown.",
                        assumptions=["Client provides staging credentials and test data."],
                        dependencies=r.dependencies,
                    )
                )
        est = _build_estimate_summary(tasks, hourly_rate, currency, hours_saved, cost_saved)
        return sow, est, cost

    async def _run_proposal_agent(
        self,
        *,
        project_name: str,
        scope_of_work: ScopeOfWork,
        feasibility: list[FeasibilityCheck],
        estimate: EstimateSummary,
        clarifying_questions: list[str],
        model_id: str,
    ) -> tuple[ClientProposal, float]:
        provider, active_model = resolve_provider_and_model(
            requested_model=model_id,
            anthropic_key=self.settings.anthropic_api_key,
            compat_key=self.settings.compat_api_key,
            default_claude_model=self.settings.claude_default_model,
            default_compat_model=self.settings.compat_default_model,
        )
        if provider == "none":
            return (
                ClientProposal(
                    executive_summary=(
                        f"Proposal for {project_name}: {estimate.total_likely_hours} likely hours "
                        f"({estimate.estimated_cost_likely:.2f} {estimate.currency}). "
                        f"Native product settings save ~{estimate.hours_saved_via_existing_features}h "
                        f"({estimate.cost_saved_via_existing_features:.2f} {estimate.currency})."
                    ),
                    client_problem_and_solution=scope_of_work.proposed_solution,
                    scope_and_deliverables=[d.get("name", "") for d in scope_of_work.deliverables],
                    timeline_and_milestones=["Week 1: Config & Core Build", "Week 2: QA & Launch"],
                    effort_and_pricing_summary=(
                        f"Low: {estimate.total_low_hours}h ({estimate.estimated_cost_low:.2f} {estimate.currency}) | "
                        f"Likely: {estimate.total_likely_hours}h ({estimate.estimated_cost_likely:.2f} {estimate.currency}) | "
                        f"High: {estimate.total_high_hours}h ({estimate.estimated_cost_high:.2f} {estimate.currency})"
                    ),
                    client_responsibilities=scope_of_work.client_responsibilities,
                    exclusions_and_dependencies=scope_of_work.explicit_exclusions,
                    risks_and_open_questions=clarifying_questions or scope_of_work.open_questions_and_risks,
                    approval_and_next_steps="Pending human consultant approval before sending to client.",
                ),
                0.0,
            )

        prompt = (
            f"Project: {project_name}\n"
            f"Scope of Work:\n{dumps_json(scope_of_work.model_dump())}\n"
            f"Feasibility:\n{dumps_json([f.model_dump() for f in feasibility])}\n"
            f"Estimate Summary:\n{dumps_json(estimate.model_dump())}\n"
            f"Clarifying Questions:\n{dumps_json(clarifying_questions)}"
        )
        res = await invoke_structured_tool(
            provider=provider,
            model_id=active_model,
            anthropic_client=self._anthropic,
            compat_api_key=self.settings.compat_api_key,
            compat_base_url=self.settings.compat_base_url,
            system_prompt=PROPOSAL_SYSTEM_PROMPT,
            user_text=prompt,
            tool=PROPOSAL_TOOL,
            max_tokens=2000,
            temperature=0.0,
        )
        prop = dict(res.payload)
        prop.setdefault(
            "executive_summary",
            f"Proposal for {project_name}: {estimate.total_likely_hours} likely hours "
            f"({estimate.estimated_cost_likely:.2f} {estimate.currency}).",
        )
        prop.setdefault("client_problem_and_solution", scope_of_work.proposed_solution)
        prop.setdefault("scope_and_deliverables", [d.get("name", "") for d in scope_of_work.deliverables])
        prop.setdefault("timeline_and_milestones", ["Week 1: Config & Build", "Week 2: QA & Launch"])
        prop.setdefault(
            "effort_and_pricing_summary",
            f"Low: {estimate.total_low_hours}h | Likely: {estimate.total_likely_hours}h | High: {estimate.total_high_hours}h ({estimate.currency})",
        )
        prop.setdefault("client_responsibilities", scope_of_work.client_responsibilities)
        prop.setdefault("exclusions_and_dependencies", scope_of_work.explicit_exclusions)
        prop.setdefault("risks_and_open_questions", clarifying_questions or scope_of_work.open_questions_and_risks)
        prop.setdefault("approval_and_next_steps", "Pending human consultant sign-off before client delivery.")
        return ClientProposal(**prop), res.cost_usd

    def _heuristic_extract_requirements(self, chunks: list[Any]) -> list[StructuredRequirement]:
        """Deterministic offline extractor used only when ANTHROPIC_API_KEY is unset."""
        reqs: list[StructuredRequirement] = []
        seen_titles: set[str] = set()
        for ch in chunks:
            for line in ch.rendered_text.splitlines():
                low = line.lower()
                if any(
                    kw in low
                    for kw in ("we want", "we need", "please add", "remove", "change", "replace", "also need", "must have")
                ):
                    if "remove" in low or "drop" in low or "cancel" in low or "don't need" in low:
                        continue
                    passage_id = line.split("]")[0].lstrip("[") if line.startswith("[P") else "P001"
                    title = line.split(":", 1)[-1].strip()[:75]
                    if title in seen_titles:
                        continue
                    seen_titles.add(title)
                    idx = len(reqs) + 1
                    reqs.append(
                        StructuredRequirement(
                            req_id=f"REQ-{idx:03d}",
                            title=title,
                            description=line.split(":", 1)[-1].strip(),
                            source_passages=[passage_id],
                            source_quote=line[:180],
                            status="confirmed",
                            priority="must_have",
                            explicit_or_inferred="explicit",
                            acceptance_criteria="Verified in staging review.",
                        )
                    )
        return reqs

    @staticmethod
    def row_to_revision(row: aiosqlite.Row) -> ScopeRevisionOut:
        cr_raw = row["change_report_json"]
        return ScopeRevisionOut(
            revision_id=str(row["revision_id"]),
            project_id=str(row["project_id"]),
            version=int(row["version"]),
            meeting_label=str(row["meeting_label"]),
            approval_status=str(row["approval_status"]),  # type: ignore[arg-type]
            is_approved_baseline=bool(row["is_approved_baseline"]),
            approved_by=row["approved_by"],
            approved_at=row["approved_at"],
            requirements=[StructuredRequirement(**r) for r in json.loads(str(row["requirements_json"]))],
            feasibility=[FeasibilityCheck(**f) for f in json.loads(str(row["feasibility_json"]))],
            scope_of_work=ScopeOfWork(**json.loads(str(row["scope_json"]))),
            estimate=EstimateSummary(**json.loads(str(row["estimate_json"]))),
            proposal=ClientProposal(**json.loads(str(row["proposal_json"]))),
            clarifying_questions=[str(q) for q in json.loads(str(row["clarifying_questions_json"]))],
            change_report=ChangeReport(**json.loads(str(cr_raw))) if cr_raw else None,
            model_used=str(row["model_used"]),
            prompt_version=str(row["prompt_version"]),
            latency_ms=int(row["latency_ms"]),
            cost_usd=float(row["cost_usd"]),
            created_at=str(row["created_at"]),
        )


def _build_estimate_summary(
    tasks: list[TaskEstimateItem],
    hourly_rate: float,
    currency: str,
    hours_saved: float,
    cost_saved: float,
) -> EstimateSummary:
    low = round(sum(t.low_hours for t in tasks), 1)
    likely = round(sum(t.likely_hours for t in tasks), 1)
    high = round(sum(t.high_hours for t in tasks), 1)
    return EstimateSummary(
        tasks=tasks,
        total_low_hours=low,
        total_likely_hours=likely,
        total_high_hours=high,
        hourly_rate=hourly_rate,
        currency=currency,
        estimated_cost_low=round(low * hourly_rate, 2),
        estimated_cost_likely=round(likely * hourly_rate, 2),
        estimated_cost_high=round(high * hourly_rate, 2),
        hours_saved_via_existing_features=hours_saved,
        cost_saved_via_existing_features=cost_saved,
    )
