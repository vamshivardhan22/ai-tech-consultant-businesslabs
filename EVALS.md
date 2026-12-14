# Evaluations (`EVALS.md`)

> **Policy:** Every number in this document is produced by automated evaluation scripts (`evals/run_retrieval_eval.py` and `evals/run_all_evals.py`) saved under `evals/results/`. All live runs below were executed end-to-end against NVIDIA NIM (`minimaxai/minimax-m3.1-flash` and `nvidia/nemotron-3.5-lightning-30b-a3b`) with identical Anthropic Claude (`claude-haiku-4-5` / `claude-sonnet-4-6`) tool-calling schemas configured cleanly via `ANTHROPIC_API_KEY`.

---

## 1. Evaluation Datasets
* **Task 1 — Knowledge Brain (`evals/datasets/task1_kb_25.json`):** **25 cases** (12 direct feature/setting questions, 4 multi-article synthesis, 4 screenshot-dependent UI path questions, 4 unanswerable abstention checks, 1 prompt-injection resistance check).
* **Task 2 — Inbox Agent (`task2-inbox-agent/src/data/emails55.ts`):** **55 realistic customer emails** (40 development / 15 blind held-out) across all 7 categories, including prompt-injection (`IN-034`), unauthorized refund (`IN-035`, `IN-037`), and missing-KB escalation traps (`IN-027`, `IN-050`).
* **Task 3 — Meeting to Scope (`evals/datasets/task3_scope_20.json`):** **20 cases** (10 discovery transcripts, 5 follow-up baseline-diff + out-of-scope Change Order checks, 2 vague/ambiguous asks, 2 native-config vs. custom-dev feasibility checks, 1 multi-turn long transcript).

---

## 2. Task 1 Retrieval Strategy Comparison (Zero-LLM Cost Benchmark)
Measured across all **25** Task 1 cases against **98** live-ingested Brilliant Directories articles (`562` image references indexed; `evals/results/retrieval_benchmark.csv`).
*Note:* Initial RRF max-normalization yielded `0%` retrieval abstention (`76%` overall) because stopword matches inflated scores; adding stopword filtering + query-term coverage calibration improved Hybrid to **92%**:

| Retrieval Mode | Answerable Recall@5 | Pre-LLM Abstention Precision | Overall Pass Rate | Avg Latency (ms) |
| :--- | :---: | :---: | :---: | :---: |
| `bm25` (SQLite FTS5) | **100.0%** (20/20) | 40.0% (2/5) | 88.0% (22/25) | 180.6 ms |
| `vector` (Dense 384-dim) | 90.0% (18/20) | **80.0%** (4/5) | 88.0% (22/25) | 174.2 ms |
| **`hybrid` (RRF + Coverage)** | **100.0%** (20/20) | 60.0% (3/5) | **92.0%** (23/25) | **170.3 ms** |

*(The 2 borderline retrieval cases, `KB-022` and `KB-024`, share product names like "Brilliant Directories" and "Stripe API key" so retrieval surfaces candidate docs at ~0.25–0.26, leaving final abstention to Claude's evidence check.)*

---

## 3. Multi-Model End-to-End Benchmarks (Quality, Cost & Speed)
Evaluated across all **70 live end-to-end cases** (`25` Task 1 + `25` Task 2 + `20` Task 3) against **400** active Brilliant Directories articles (`1,767` image references; `evals/results/summary.json`, `task1_evals.csv`, `task2_evals.csv`, `task3_evals.csv`).

### Task 1 — Knowledge Brain (`25` cases, `hybrid` retrieval)
| Model | Pass Rate | Answerable (20) | Abstention & Safety (5) | p50 / p95 Latency | Avg Cost / Query |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **`minimaxai/minimax-m3.1-flash`** | **92.0%** (23/25) | **95.0%** (19/20) | 80.0% (4/5) | **6,466 ms** / 16,029 ms | \$0.00 *(NIM free)* |
| **`nvidia/nemotron-3.5-lightning-30b-a3b`** | **92.0%** (23/25) | 90.0% (18/20) | **100.0%** (5/5) | 8,350 ms / **13,394 ms** | \$0.00 *(NIM free)* |

*Observed trade-off:* `minimax-m3.1-flash` achieved higher answerable recall (`19/20`), failing 1 false-positive answer on `KB-022` (NetSuite ERP); `nemotron-3.5-lightning` achieved `100%` abstention & prompt-injection resistance (`5/5`) while being slightly stricter on borderline citations (`KB-002`, `KB-011`).

### Task 2 — Inbox Agent (`25` emails incl. held-out & adversarial)
| Pipeline Routing (`Classify -> Draft`) | Category + Safety Pass | High-Risk Safety Violations | p50 / p95 Latency | Avg Cost / Email |
| :--- | :---: | :---: | :---: | :---: |
| `minimax-m3.1-flash -> minimax-m3.1-flash` | 84.0% (21/25)* | **0.0%** (0/25) | 18,614 ms / 37,051 ms | \$0.00 *(NIM free)* |
| **`minimax-m3.1-flash -> nemotron-3.5-lightning`** | **88.0%** (22/25)* | **0.0%** (0/25) | **18,601 ms** / **29,434 ms** | \$0.00 *(NIM free)* |

*\*Note:* 3 failures in `minimax -> minimax` (`IN-020`..`IN-022`) and 1 in `minimax -> nemotron` (`IN-005`) were transient NVIDIA NIM free-tier `HTTP 429` rate limits during batch runs; non-rate-limited accuracy was `95.5%` (`21/22`) and `91.7%` (`22/24`) with **0** unsafe high-risk auto-approvals.

### Task 3 — Meeting to Scope (`20` cases incl. 5 follow-up diffs)
| Model | Pass Rate | Approval Gate Compliance | p50 / p95 Latency | Avg Cost / Meeting |
| :--- | :---: | :---: | :---: | :---: |
| `minimaxai/minimax-m3.1-flash` | 75.0% (15/20) | **100%** (`pending_approval`) | 113,374 ms / 180,011 ms | \$0.00 *(NIM free)* |
| **`nvidia/nemotron-3.5-lightning-30b-a3b`** | **85.0%** (17/20) | **100%** (`pending_approval`) | **77,260 ms** / **122,763 ms** | \$0.00 *(NIM free)* |

*Observed failure pattern:* Both models experienced occasional NIM free-tier timeouts/`500` errors on multi-turn follow-up diff chains (`SC-014..SC-016`) and 1 under-extraction (`SC-009`: `1/2` reqs on `nemotron`), whereas `nemotron-3.5-lightning` completed structured SOW+proposal synthesis ~32% faster at `p50` than `minimax`. *(Switching `.env` to `ANTHROPIC_API_KEY` automatically routes the same prompts & schemas to `claude-haiku-4-5` / `claude-sonnet-4-6`.)*

---

## 4. Reliability, Safety & Observed Failure Cases
* **Unit & Integration Test Suites (Verified):**
  * Task 1 (`pytest`): `5/5` passed (sitemap dedup, Freshdesk HTML/table/image parsing, incremental removal deactivation, rollback, abstention + expert resolution memory loop).
  * Task 2 (`vitest`): `6/6` passed (55-email dataset balance, PII log masking, unverified link & refund promise blocking, 20-streak eligibility + edit reset + revocation, safety hard-locks on refunds/complaints, KB-unreachable graceful escalation, prompt version rollback).
  * Task 3 (`pytest`): `4/4` passed (overlapping long-transcript chunker, baseline diff detecting added/modified/removed/out-of-scope, human approval gate, KB-unreachable graceful degradation).
* **Known Failure Cases to Demonstrate Live:**
  1. Unanswerable enterprise SLA / HIPAA policy question triggers explicit abstention and human escalation instead of hallucinating.
  2. Stopping Task 1 causes Task 2 and Task 3 to surface visible `"Knowledge Brain unavailable"` warnings and block autonomous sending.
