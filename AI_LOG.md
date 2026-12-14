# AI Coding Log (`AI_LOG.md`)

**AI Coding Assistant Used:** Antigravity (single continuous thread retained end-to-end across Days 1–4).

---

## Five Most Useful Prompts Used

1. **System Architecture & Contract First:**
   > *"Design a 3-service polyglot architecture (Task 1 Python FastAPI, Task 2 TypeScript strict mode, Task 3 Python FastAPI) plus a Next.js console where Tasks 2 and 3 consume Task 1 strictly via HTTP REST—never copying retrieval code—and define the exact OpenAPI contract and SQLite+FTS5 schema first."*
   * **Why it worked:** Locking the HTTP contract (`QueryRequest` / `QueryResponse`) and SQLite schema before writing UI or agents prevented integration mismatches between Python and TypeScript.

2. **Polite Checkpointed Crawler & Freshdesk Inspection:**
   > *"Inspect `robots.txt` and `sitemap.xml` on `support.brilliantdirectories.com` first, verify the HTML breadcrumb and screenshot DOM selectors on live pages, and then implement a resumable crawler with per-URL checkpointing, exponential backoff, removal deactivation, and rollback."*
   * **Why it worked:** Checking the live DOM upfront revealed Freshdesk's 3-level breadcrumb structure (`Solution home > Section > Folder > Article`) and CDN screenshot URLs before writing the parser.

3. **Auditable 20-Consecutive-Approval Autonomy Engine:**
   > *"Implement Task 2's 20-consecutive-approval rule in strict TypeScript using normalized draft-vs-sent diff comparison, automatic streak reset and autonomy revocation on any edit or quality drop, and permanent hard-locks on refund, complaint, quote, and project-request categories."*
   * **Why it worked:** Turned a vague requirement (*"20 drafts without changing"*) into a deterministic, auditable state machine with unit tests.

4. **Task 3 Baseline-Locked Scope Diff Engine:**
   > *"Build Task 3's 5-agent pipeline and ensure follow-up meeting comparisons diff strictly against the latest `is_approved_baseline=1` revision—never an unapproved AI draft—flagging added, modified, removed, and out-of-scope Change Order items with hour and cost deltas."*
   * **Why it worked:** Prevented unapproved AI suggestions from silently turning into baseline commitments.

5. **Unified End-to-End Eval & Retrieval Benchmark Harness:**
   > *"Write an evaluation harness (`evals/run_all_evals.py`) and zero-cost retrieval benchmark (`evals/run_retrieval_eval.py`) producing real CSVs comparing `bm25`, `vector`, and `hybrid` (RRF) plus Claude Haiku vs. Sonnet on quality, p50/p95 latency, cost, and safety."*
   * **Why it worked:** Guaranteed every metric in `EVALS.md` comes from reproducible code outputs rather than guesswork.

---

## One Time I Rejected/Corrected the AI's Output (and Why)

* **Case — Freshdesk Duplicate Breadcrumb Selector & Node 24 Vitest Bundler Mismatch:**
  1. In Task 1's initial HTML parser, the CSS selector combined `.breadcrumb a` and `ol.breadcrumb li` in a single `.select(...)` call. Running `pytest` caught that it matched both the `<li>` and its inner `<a>`, duplicating `category` into `folder` (`"Design & Branding"` instead of `"Header Settings"`). I rejected the combined selector and changed `_extract_breadcrumb()` to pick only the first matching selector.
  2. In Task 2, TypeScript's `vitest` bundler stripped the `node:` prefix from `import { DatabaseSync } from "node:sqlite"` (`Failed to load url sqlite`), and Express 5 `@types/express` typed `req.params` as `string | string[]`. I rejected the direct `node:sqlite` ESM import in favor of `createRequire(import.meta.url)("node:sqlite")` (keeping type safety via `import type`) and narrowed `req.params["emailId"]`, bringing `tsc --noEmit` and `vitest` to 6/6 passing.
