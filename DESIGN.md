# System Design — AI Tech Consultant

## 1. The Business Problem (Why Before What)
Writing code used to be the expensive part of software consulting—a small business website or feature change cost around **\$2,000**. Today, AI coding assistants drop that price to roughly **\$200** (a 90% collapse). To pay the same engineering salaries, a software services business must deliver **10x to 20x more projects**.

Coding is no longer the bottleneck. The bottleneck is the three slow, manual consulting loops around code:
1. **Product knowledge:** Staff spend hours searching hundreds of help articles and screenshots that change every day.
2. **Customer inbox:** Support staff read, research, and reply to repetitive questions by hand while risking tone errors or unauthorized refund promises.
3. **Meetings to scopes:** Senior consultants spend days turning vague client requests (*"make search better"*) into exact tasks, hour estimates, and proposals—often quoting custom code for settings the product already has, or losing money to untracked scope creep.

To scale 10x–20x, we built one reusable, multi-tenant **AI Tech Consultant** platform where any business can plug in its own help center, inbox, and meeting transcripts.

---

## 2. Architecture: One Shared Brain, Two Downstream Applications

```mermaid
flowchart LR
    UI["Unified Web Console<br/>Next.js / TypeScript (:3000)"] --> T1["Task 1: Knowledge Brain API<br/>Python / FastAPI (:8001)"]
    UI --> T2["Task 2: Inbox Agent<br/>TypeScript / Express (:8002)"]
    UI --> T3["Task 3: Meeting-to-Scope<br/>Python / FastAPI (:8003)"]

    T2 -- "HTTP REST + Retries<br/>(/v1/query)" --> T1
    T3 -- "HTTP REST Feasibility Check<br/>(/v1/query)" --> T1

    T1 --> CRAWL["Polite Resumable Crawler<br/>robots.txt + Daily Sitemap Diff"]
    T1 --> VISION["Claude Vision<br/>SHA-256 Image Cache"]
    T1 --> STORE["SQLite + FTS5 BM25<br/>+ Dense Vectors (RRF)"]
    T1 --> ESC["Human Escalation<br/>& Versioned Expert Memory"]
```

**Why Task 1 is a separate HTTP service (never copied code):**
* **Single source of truth:** When the daily sitemap sync detects a deleted or updated article, both the Inbox Agent and Meeting-to-Scope feasibility checker reflect that change immediately.
* **Language independence:** Task 2 runs in strict **TypeScript** (`Node 24`) and Tasks 1 and 3 run in typed **Python 3.14**, communicating over a documented OpenAPI 3.1 JSON contract (`shared-docs/knowledge-brain-api.md`).
* **Multi-tenancy:** Every endpoint accepts `tenant_id` (Brilliant Directories is simply seeded as the default tenant), allowing any SaaS or agency to onboard via `POST /v1/tenants`.

---

## 3. Key Features Chosen & Why

### Task 1 — The Knowledge Brain (`Python`)
* **Polite, checkpointed crawler:** Parses `sitemap.xml` (1,560 articles on Brilliant Directories) and `robots.txt`. Limits concurrency (`2` workers, `0.35s` + jitter delay), checkpoints every URL in `crawl_manifest`, retries transient `429`/`5xx` with exponential backoff, and stops on `404`/`410`.
* **Multimodal screenshot memory with hash caching:** Help-center screenshots often hold exact menu paths and labels. We extract `<img>` tags with surrounding paragraph context, analyze images via Claude Vision with an explicit `uncertainty_note` field (never guessing blurry labels), and cache captions by image URL/hash so unchanged screenshots are never billed twice.
* **Daily incremental sync + rollback:** Compares live sitemap `lastmod` and article SHA-256 hashes against stored versions. Removed articles are deactivated (`active = 0`) across `articles`, `article_images`, `chunks`, and `chunks_fts` so they stop appearing immediately. Bad runs can be rolled back via `POST /v1/ingestion/rollback/{run_id}`.
* **Hybrid retrieval (BM25 + Dense Vector via RRF):** Combines SQLite FTS5 BM25 (exact product terms/error codes) with normalized vector similarity (semantic phrasing) using Reciprocal Rank Fusion.
* **Abstention + human expert loop:** Low-confidence queries return `status: "insufficient_evidence"`, set `needs_human: true`, and create an escalation ticket. When an expert resolves it, the answer becomes a versioned, expirable `expert_knowledge` chunk.

### Task 2 — The Inbox Agent (`TypeScript`, Strict Mode)
* **7-category risk triage & safety guardrails:** Classifies into `how_to`, `troubleshooting`, `follow_up`, `project_request`, `quote_request`, `refund_cancellation`, and `complaint`. Wraps customer emails in `<untrusted_customer_email>` delimiters, redacts PII in logs, and strips any link not returned by Task 1.
* **Auditable 20-consecutive-approval autonomy engine:** Counts `consecutive_unchanged` only when `action === "approve"` and normalized text equality (`normalizeReplyForComparison(draft) === normalizeReplyForComparison(sent)`) holds. Any human edit, rejection, or quality failure resets the streak to `0` and immediately revokes `auto_send_enabled`. High-risk categories (`refund_cancellation`, `complaint`, `project_request`, `quote_request`) are permanently hard-locked.
* **Versioned self-improvement with rollback:** Human edits capture Levenshtein edit distance and correction reason tags (`too_verbose`, `missing_citation`, `wrong_tone`, etc.), generating versioned prompt addenda (`inbox-draft-v1.1`, `v1.2`) with 1-click rollback.

### Task 3 — Meeting to Scope of Work (`Python`)
* **5 single-responsibility agents:** `TranscriptAnalyst` (chunks long transcripts with speaker/passage provenance `[P001]`) → `FeasibilityAgent` (queries Task 1 API to spot native settings vs custom code and calculate hours saved) → `ScopeAgent` (10-section SOW + testable acceptance criteria) → `EstimatorAgent` (Low / Likely / High task hours) → `ProposalAgent` (client-ready summary).
* **Approved-baseline diff engine:** Follow-up transcripts (Meeting C) compare strictly against the **human-approved baseline** (`is_approved_baseline = 1`), never an unapproved AI draft—classifying `added`, `modified`, `removed`, and `out_of_scope` items with net hour and cost deltas.
* **Strict human approval gate:** Every revision starts as `pending_approval` with full audit logging.

---

## 4. Features Intentionally Dropped & Why
1. **Live Gmail/Outlook OAuth & SMTP sending:** Replaced by a deterministic JSON/SQLite inbox workflow and simulated delivery so evaluators can test 55+ scenarios and the 20-streak autonomy loop without OAuth tokens or sending real spam.
2. **LLM weight fine-tuning:** Rejected in favor of versioned prompt addenda + few-shot/feedback logs because fine-tuning is slow, hard to audit, and cannot be rolled back per category in one click.
3. **Full multi-user RBAC & SSO:** Out of scope for a 4-day single-consultant prototype; kept `tenant_id` isolation cleanly ready for future auth middleware.
4. **Heavy vector infrastructure (Pinecone/Weaviate cloud):** Replaced with local SQLite + FTS5 + vector store so the entire 4-service stack boots reliably via **one command** with zero external DB keys.

---

## 5. Model Routing Choices (Claude at the Center + Dual-Provider Router)
* **Routing strategy:** Primary Anthropic routing uses **`claude-haiku-4-5`** for high-volume structured steps (screenshot UI extraction, email classification, per-requirement feasibility tagging) and **`claude-sonnet-4-6`** for nuanced synthesis (grounded multi-article QA, customer email drafting, multi-agent SOW/estimation/proposal generation). When `ANTHROPIC_API_KEY` is omitted, the router transparently targets OpenAI-compatible function calling (benchmarked live via NVIDIA NIM across `minimaxai/minimax-m3.1-flash`, `nvidia/nemotron-3.5-lightning-30b-a3b`, and `moonshotai/kimi-k3.1-pro` Vision).
* **Justification:** Verified empirically across all 70 end-to-end test cases and 25 retrieval comparisons in `EVALS.md` (showing `minimax` excels at fast answerable QA at `6.5s` p50 while `nemotron-3.5-lightning` leads abstention precision at `100%` and Task 3 scope synthesis at `85%`).

---

## 6. Known Failure Modes & What We Would Build Next
1. **Unanswerable or newly launched UI features:** Mitigated via strict abstention threshold + human escalation queue; still depends on human experts resolving tickets promptly.
2. **Local embedding fallback vs. dedicated neural embeddings:** Default local hashed-ngram vectors + FTS5 work offline with zero keys, but `EMBEDDING_PROVIDER=voyage|openai` improves synonym recall on colloquial phrasing.
3. **Follow-up requirement matching across wildly reworded transcripts:** Jaccard + ID matching can miss heavily paraphrased items; next step is an LLM semantic-alignment pass over candidate pairs before computing the baseline diff.
4. **Next milestone:** Add native MCP server exposure on Task 1, real IMAP/Gmail webhook adapter on Task 2, and Whisper audio upload directly inside Task 3's UI.
