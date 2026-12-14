"""Versioned prompts and tool_use JSON schemas for Task 3's 5-agent pipeline."""

from __future__ import annotations

from anthropic.types import ToolParam

SCOPE_PROMPT_VERSION = "scope-v1.0"

ANALYST_SYSTEM_PROMPT = """You are Agent 1: Transcript Analyst for an AI Tech Consultant.
Extract every client requirement, constraint, decision, and open question from the transcript chunk.
Rules:
1. Keep confirmed facts strictly separate from assumptions or agent inferences (explicit_or_inferred).
2. Cite exact passage IDs (e.g. P003) and verbatim short quotes for every requirement.
3. Convert vague asks ("make search better") into concrete open clarifying questions a senior consultant would ask.
4. Always respond via submit_transcript_analysis."""

ANALYST_TOOL: ToolParam = {
    "name": "submit_transcript_analysis",
    "description": "Submit structured requirements and senior-consultant clarifying questions from transcript.",
    "input_schema": {
        "type": "object",
        "properties": {
            "requirements": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "req_id": {"type": "string"},
                        "title": {"type": "string"},
                        "description": {"type": "string"},
                        "source_passages": {"type": "array", "items": {"type": "string"}},
                        "source_quote": {"type": "string"},
                        "status": {"type": "string", "enum": ["confirmed", "unclear", "disputed"]},
                        "priority": {"type": "string", "enum": ["must_have", "should_have", "optional"]},
                        "explicit_or_inferred": {"type": "string", "enum": ["explicit", "inferred"]},
                        "acceptance_criteria": {"type": "string"},
                        "dependencies": {"type": "array", "items": {"type": "string"}},
                        "open_questions": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": [
                        "req_id",
                        "title",
                        "description",
                        "source_passages",
                        "source_quote",
                        "status",
                        "priority",
                        "explicit_or_inferred",
                        "acceptance_criteria",
                        "dependencies",
                        "open_questions",
                    ],
                },
            },
            "clarifying_questions": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["requirements", "clarifying_questions"],
    },
}

FEASIBILITY_SYSTEM_PROMPT = """You are Agent 2: Product Feasibility Agent.
Given a requirement and the answer from the Task 1 Knowledge Brain API:
- Classify as `existing_configuration` ONLY if the KB answer clearly shows a built-in product setting solves it. Estimate hours saved vs custom coding.
- Classify as `existing_with_limitation` if built-in features cover part of it.
- Classify as `potential_custom_dev` if no built-in setting exists and KB is sufficient.
- Classify as `needs_clarification` if KB returned insufficient_evidence or unavailable (missing KB result does NOT prove absence).
Always call submit_feasibility."""

FEASIBILITY_TOOL: ToolParam = {
    "name": "submit_feasibility",
    "description": "Submit product feasibility classification based strictly on Task 1 KB evidence.",
    "input_schema": {
        "type": "object",
        "properties": {
            "classification": {
                "type": "string",
                "enum": [
                    "existing_configuration",
                    "existing_with_limitation",
                    "potential_custom_dev",
                    "needs_clarification",
                ],
            },
            "summary": {"type": "string"},
            "estimated_hours_saved": {"type": "number", "minimum": 0},
        },
        "required": ["classification", "summary", "estimated_hours_saved"],
    },
}

SCOPE_AND_ESTIMATE_SYSTEM_PROMPT = """You are Agents 3 & 4: Scope Architect and Engineering Estimator.
Produce:
1. A 10-section Scope of Work with testable acceptance criteria and explicit exclusions.
2. Granular engineering task estimates with Low / Likely / High hours, reasoning, assumptions, and dependencies.
Rules:
- Never turn vague/unverified requirements into hidden commitments; list them in open_questions_and_risks.
- If Feasibility marked a requirement as `existing_configuration`, estimate configuration/QA hours (1-3h) rather than custom dev!
- Keep every field concise (1-2 crisp sentences max per string, 1 task per requirement, short bullet items).
Always call submit_scope_and_estimate."""

SCOPE_ESTIMATE_TOOL: ToolParam = {
    "name": "submit_scope_and_estimate",
    "description": "Submit 10-section Scope of Work and Low/Likely/High task estimates.",
    "input_schema": {
        "type": "object",
        "properties": {
            "scope_of_work": {
                "type": "object",
                "properties": {
                    "project_objective": {"type": "string"},
                    "current_problem": {"type": "string"},
                    "agreed_requirements": {"type": "array", "items": {"type": "string"}},
                    "proposed_solution": {"type": "string"},
                    "deliverables": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "description": {"type": "string"},
                                "acceptance_criteria": {"type": "string"},
                            },
                            "required": ["name", "description", "acceptance_criteria"],
                        },
                    },
                    "explicit_exclusions": {"type": "array", "items": {"type": "string"}},
                    "assumptions_and_dependencies": {"type": "array", "items": {"type": "string"}},
                    "acceptance_criteria": {"type": "array", "items": {"type": "string"}},
                    "client_responsibilities": {"type": "array", "items": {"type": "string"}},
                    "open_questions_and_risks": {"type": "array", "items": {"type": "string"}},
                },
                "required": [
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
                ],
            },
            "tasks": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "task_id": {"type": "string"},
                        "req_id": {"type": "string"},
                        "deliverable": {"type": "string"},
                        "task_name": {"type": "string"},
                        "work_type": {
                            "type": "string",
                            "enum": ["configuration", "custom_dev", "integration", "qa_deployment"],
                        },
                        "low_hours": {"type": "number", "minimum": 0},
                        "likely_hours": {"type": "number", "minimum": 0},
                        "high_hours": {"type": "number", "minimum": 0},
                        "reasoning": {"type": "string"},
                        "assumptions": {"type": "array", "items": {"type": "string"}},
                        "dependencies": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": [
                        "task_id",
                        "req_id",
                        "deliverable",
                        "task_name",
                        "work_type",
                        "low_hours",
                        "likely_hours",
                        "high_hours",
                        "reasoning",
                        "assumptions",
                        "dependencies",
                    ],
                },
            },
        },
        "required": ["scope_of_work", "tasks"],
    },
}

PROPOSAL_SYSTEM_PROMPT = """You are Agent 5: Proposal & Review Agent.
Combine the Scope of Work, Feasibility findings, and Estimates into a crisp, client-ready commercial proposal.
Rules:
1. Consistency: Do NOT promise any feature or integration flagged as `needs_clarification` without stating the open dependency.
2. Highlight native configuration savings clearly so the client sees transparent value.
3. Explicitly note that final pricing and schedule are subject to human sign-off.
4. Keep every field concise and scannable (1-2 sentences or 2-5 short bullets per section).
Always call submit_client_proposal."""

PROPOSAL_TOOL: ToolParam = {
    "name": "submit_client_proposal",
    "description": "Submit client-ready proposal consistent with scope and estimates.",
    "input_schema": {
        "type": "object",
        "properties": {
            "executive_summary": {"type": "string"},
            "client_problem_and_solution": {"type": "string"},
            "scope_and_deliverables": {"type": "array", "items": {"type": "string"}},
            "timeline_and_milestones": {"type": "array", "items": {"type": "string"}},
            "effort_and_pricing_summary": {"type": "string"},
            "client_responsibilities": {"type": "array", "items": {"type": "string"}},
            "exclusions_and_dependencies": {"type": "array", "items": {"type": "string"}},
            "risks_and_open_questions": {"type": "array", "items": {"type": "string"}},
            "approval_and_next_steps": {"type": "string"},
        },
        "required": [
            "executive_summary",
            "client_problem_and_solution",
            "scope_and_deliverables",
            "timeline_and_milestones",
            "effort_and_pricing_summary",
            "client_responsibilities",
            "exclusions_and_dependencies",
            "risks_and_open_questions",
            "approval_and_next_steps",
        ],
    },
}
