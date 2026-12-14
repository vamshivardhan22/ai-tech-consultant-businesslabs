"""Zero-cost retrieval benchmark comparing BM25, Vector, and Hybrid (RRF) on Task 1."""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "task1-knowledge-brain"))

from app.core.config import Settings  # noqa: E402
from app.core.database import Database  # noqa: E402
from app.retrieval.embedder import Embedder  # noqa: E402
from app.retrieval.search import HybridRetriever  # noqa: E402


async def run_benchmark(db_path: str, tenant_id: str, out_dir: Path) -> None:
    cases = json.loads((ROOT / "evals" / "datasets" / "task1_kb_25.json").read_text(encoding="utf-8"))
    answerable = [c for c in cases if not c["expect_abstention"]]
    unanswerable = [c for c in cases if c["expect_abstention"]]

    settings = Settings(task1_db_path=db_path)
    db = Database(db_path)
    embedder = Embedder(settings)
    retriever = HybridRetriever(db, embedder)

    rows: list[dict[str, Any]] = []
    summary: dict[str, Any] = {}

    for mode in ("bm25", "vector", "hybrid"):
        hits_pass = 0
        abstention_pass = 0
        latencies: list[int] = []

        for c in cases:
            t0 = time.perf_counter()
            chunks = await retriever.search(
                tenant_id=tenant_id,
                query=c["question"],
                top_k=5,
                mode=mode,
            )
            ms = int((time.perf_counter() - t0) * 1000)
            latencies.append(ms)

            top_score = chunks[0].score if chunks else 0.0
            combined = " ".join(ch.content.lower() for ch in chunks[:3])

            if c["expect_abstention"]:
                # Expect low retrieval score below threshold or zero keyword alignment
                ok = top_score < settings.min_relevance_threshold or len(chunks) == 0
                if ok:
                    abstention_pass += 1
                reason = "" if ok else f"High false score {top_score:.3f}"
            else:
                kws = [k.lower() for k in c["expected_keywords"]]
                matched = sum(1 for k in kws if k in combined)
                ok = len(chunks) > 0 and matched >= max(1, len(kws) // 2)
                if ok:
                    hits_pass += 1
                reason = "" if ok else f"matched {matched}/{len(kws)} keywords in top-3"

            rows.append(
                {
                    "mode": mode,
                    "case_id": c["case_id"],
                    "category": c["category"],
                    "top_score": round(top_score, 4),
                    "chunks_returned": len(chunks),
                    "latency_ms": ms,
                    "passed": ok,
                    "reason": reason,
                }
            )

        summary[mode] = {
            "answerable_recall_at_5": round(hits_pass / max(len(answerable), 1), 4),
            "abstention_precision": round(abstention_pass / max(len(unanswerable), 1), 4),
            "overall_pass_rate": round((hits_pass + abstention_pass) / len(cases), 4),
            "avg_latency_ms": round(sum(latencies) / max(len(latencies), 1), 2),
        }

    os.makedirs(out_dir, exist_ok=True)
    with (out_dir / "retrieval_benchmark.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    (out_dir / "retrieval_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True, help="Path to ingested knowledge_brain.db")
    parser.add_argument("--tenant", default="brilliant_directories")
    parser.add_argument("--out-dir", default=str(ROOT / "evals" / "results"))
    args = parser.parse_args()
    asyncio.run(run_benchmark(args.db, args.tenant, Path(args.out_dir)))
