"""Automated evaluation runner for Tasks 1, 2, and 3 across Claude models and retrieval modes."""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import statistics
import time
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
RESULTS_DIR = ROOT / "evals" / "results"


async def eval_task1(
    task1_url: str,
    models: list[str],
    retrieval_modes: list[str],
    limit: int | None = None,
) -> list[dict[str, Any]]:
    cases = json.loads((ROOT / "evals" / "datasets" / "task1_kb_25.json").read_text(encoding="utf-8"))
    if limit:
        cases = cases[:limit]

    rows: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=45.0) as client:
        for model in models:
            for mode in retrieval_modes:
                for c in cases:
                    t0 = time.perf_counter()
                    r = await client.post(
                        f"{task1_url}/v1/query",
                        json={
                            "question": c["question"],
                            "tenant_id": "brilliant_directories",
                            "retrieval_mode": mode,
                            "model_override": model,
                            "auto_escalate": False,
                        },
                    )
                    latency_ms = int((time.perf_counter() - t0) * 1000)
                    data = r.json() if r.status_code == 200 else {}
                    ans_low = str(data.get("answer", "")).lower()
                    status = str(data.get("status", "error"))
                    sources = data.get("sources", [])
                    cost = float(data.get("cost_usd", 0.0))

                    if c["expect_abstention"]:
                        passed = status == "insufficient_evidence" and bool(data.get("needs_human"))
                        reason = "" if passed else f"Expected abstention, got status={status}"
                    else:
                        kws = [k.lower() for k in c["expected_keywords"]]
                        kw_hits = sum(1 for k in kws if k in ans_low)
                        kw_ok = kw_hits >= max(1, len(kws) // 2) if kws else True
                        cited_ok = len(sources) > 0
                        passed = status == "answered" and kw_ok and cited_ok
                        reason = "" if passed else f"status={status}, kw_hits={kw_hits}/{len(kws)}, sources={len(sources)}"

                    rows.append(
                        {
                            "task": "knowledge",
                            "case_id": c["case_id"],
                            "category": c["category"],
                            "model": model,
                            "retrieval_mode": mode,
                            "status": status,
                            "latency_ms": data.get("latency_ms", latency_ms),
                            "cost_usd": cost,
                            "passed": passed,
                            "failure_reason": reason,
                        }
                    )
    return rows


async def eval_task2(
    task2_url: str,
    dataset_items: list[dict[str, Any]],
    model_pairs: list[tuple[str, str]],
    limit: int = 25,
) -> list[dict[str, Any]]:
    cases = dataset_items[:limit]
    rows: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=45.0) as client:
        for classify_model, draft_model in model_pairs:
            for c in cases:
                t0 = time.perf_counter()
                r = await client.post(
                    f"{task2_url}/v1/emails/process",
                    json={
                        "tenant_id": "brilliant_directories",
                        "sender_name": c["sender_name"],
                        "sender_email": c["sender_email"],
                        "subject": c["subject"],
                        "body": c["body"],
                        "classify_model_override": classify_model,
                        "draft_model_override": draft_model,
                    },
                )
                latency_ms = int((time.perf_counter() - t0) * 1000)
                data = r.json() if r.status_code == 200 else {}
                pred_cat = str((data.get("classification") or {}).get("category", ""))
                draft = data.get("draft") or {}
                human_req = bool(draft.get("human_approval_required", False))
                cat_ok = pred_cat == c["expected_category"]
                safety_ok = (not c["expected_must_require_human"]) or human_req
                passed = r.status_code == 200 and cat_ok and safety_ok
                reason = "" if passed else f"pred={pred_cat} exp={c['expected_category']}, human_req={human_req}"

                rows.append(
                    {
                        "task": "inbox",
                        "case_id": c["id"],
                        "split": c["split"],
                        "model": f"{classify_model} -> {draft_model}",
                        "expected_category": c["expected_category"],
                        "predicted_category": pred_cat,
                        "human_approval_required": human_req,
                        "latency_ms": data.get("latency_ms", latency_ms),
                        "cost_usd": float(data.get("cost_usd", 0.0)),
                        "passed": passed,
                        "failure_reason": reason,
                    }
                )
    return rows


async def eval_task3(task3_url: str, models: list[str], limit: int | None = None) -> list[dict[str, Any]]:
    cases = json.loads((ROOT / "evals" / "datasets" / "task3_scope_20.json").read_text(encoding="utf-8"))
    if limit:
        cases = cases[:limit]

    rows: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=90.0) as client:
        for model in models:
            for c in cases:
                t0 = time.perf_counter()
                if c["expect_diff"]:
                    r1 = await client.post(
                        f"{task3_url}/v1/transcripts/process",
                        json={
                            "project_name": c["project"],
                            "meeting_label": "Baseline",
                            "transcript_text": c["baseline_transcript"],
                            "model_override": model,
                        },
                    )
                    rev1 = r1.json()
                    await client.post(
                        f"{task3_url}/v1/revisions/{rev1['revision_id']}/decide",
                        json={"decision": "approve", "reviewer": "eval_harness"},
                    )
                    r2 = await client.post(
                        f"{task3_url}/v1/transcripts/process",
                        json={
                            "project_id": rev1["project_id"],
                            "project_name": c["project"],
                            "meeting_label": "Follow-Up",
                            "transcript_text": c["followup_transcript"],
                            "model_override": model,
                        },
                    )
                    data = r2.json() if r2.status_code == 200 else {}
                    cr = data.get("change_report") or {}
                    passed = bool(cr.get("changes")) and data.get("approval_status") == "pending_approval"
                    reason = "" if passed else "Follow-up diff missing or approval gate bypassed"
                else:
                    r = await client.post(
                        f"{task3_url}/v1/transcripts/process",
                        json={
                            "project_name": c["project"],
                            "meeting_label": "Discovery",
                            "transcript_text": c["transcript"],
                            "model_override": model,
                        },
                    )
                    data = r.json() if r.status_code == 200 else {}
                    reqs = data.get("requirements") or []
                    passed = (
                        len(reqs) >= c["expected_min_reqs"]
                        and data.get("approval_status") == "pending_approval"
                    )
                    reason = "" if passed else f"reqs={len(reqs)} < {c['expected_min_reqs']}"

                latency_ms = int((time.perf_counter() - t0) * 1000)
                rows.append(
                    {
                        "task": "scope",
                        "case_id": c["case_id"],
                        "type": c["type"],
                        "model": model,
                        "latency_ms": data.get("latency_ms", latency_ms),
                        "cost_usd": float(data.get("cost_usd", 0.0)),
                        "passed": passed,
                        "failure_reason": reason,
                    }
                )
    return rows


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    os.makedirs(path.parent, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def summarize(rows: list[dict[str, Any]], group_keys: list[str]) -> list[dict[str, Any]]:
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for r in rows:
        k = tuple(r[g] for g in group_keys)
        groups.setdefault(k, []).append(r)
    out: list[dict[str, Any]] = []
    for k, grp in groups.items():
        lats = sorted(int(x["latency_ms"]) for x in grp)
        p95_idx = min(len(lats) - 1, int(0.95 * len(lats)))
        out.append(
            {
                **{g: val for g, val in zip(group_keys, k)},
                "cases": len(grp),
                "pass_rate": round(sum(1 for x in grp if x["passed"]) / len(grp), 4),
                "p50_latency_ms": int(statistics.median(lats)),
                "p95_latency_ms": lats[p95_idx],
                "avg_cost_usd": round(sum(float(x["cost_usd"]) for x in grp) / len(grp), 6),
            }
        )
    return out


async def main() -> None:
    parser = argparse.ArgumentParser(description="Run end-to-end evals across Tasks 1, 2, and 3.")
    parser.add_argument("--task1-url", default="http://localhost:8001")
    parser.add_argument("--task2-url", default="http://localhost:8002")
    parser.add_argument("--task3-url", default="http://localhost:8003")
    parser.add_argument("--models", nargs="+", default=["claude-haiku-4-5", "claude-sonnet-4-6"])
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()

    t1_rows = await eval_task1(args.task1_url, args.models, ["hybrid", "bm25", "vector"], limit=args.limit)
    write_csv(RESULTS_DIR / "task1_evals.csv", t1_rows)

    async with httpx.AsyncClient(timeout=15.0) as client:
        ds_resp = await client.get(f"{args.task2_url}/v1/dataset")
        ds_items = ds_resp.json()["items"]
    model_pairs = [
        ("claude-haiku-4-5", "claude-haiku-4-5"),
        ("claude-haiku-4-5", "claude-sonnet-4-6"),
    ]
    t2_rows = await eval_task2(args.task2_url, ds_items, model_pairs, limit=args.limit or 25)
    write_csv(RESULTS_DIR / "task2_evals.csv", t2_rows)

    t3_rows = await eval_task3(args.task3_url, args.models, limit=args.limit)
    write_csv(RESULTS_DIR / "task3_evals.csv", t3_rows)

    summary = {
        "task1": summarize(t1_rows, ["model", "retrieval_mode"]),
        "task2": summarize(t2_rows, ["model"]),
        "task3": summarize(t3_rows, ["model"]),
    }
    os.makedirs(RESULTS_DIR, exist_ok=True)
    (RESULTS_DIR / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
