# 10-Minute Demo Video & 30-Minute Live Review Script

## Part A: Demo Video Checklist (≤ 10 Minutes Total)
* **0:00 – 0:30 (Face ON Camera):**
  * Introduce yourself and the business problem: coding dropped from \$2,000 to ~\$200 (90%), so agencies must handle 10x–20x more work by automating product knowledge, inbox replies, and meeting-to-scope workflows around **one shared Knowledge Brain API**.
* **0:30 – 3:00 (Task 1 — Knowledge Brain in Python):**
  * Show the live **Knowledge Brain** tab on `http://localhost:3000`.
  * Ask a product question (e.g., *"How do I configure Stripe live API keys?"*) → show grounded answer, clickable Brilliant Directories article links, and matched screenshot thumbnails with Vision captions.
  * Trigger **1 genuine failure/abstention case**: ask an unanswerable question (*"What is our custom HIPAA enterprise SLA penalty clause?"*) → show `insufficient_evidence`, `needs_human = true`, and the created Escalation ticket.
  * Resolve the escalation in the **Human Expert Queue** → re-ask the same question → prove the expert's answer now flows back into retrieval!
  * Show the **Daily Sitemap Sync** panel (`added / updated / unchanged / removed`).
* **3:00 – 5:30 (Task 2 — Inbox Agent in TypeScript):**
  * Load sample emails from the **55-email dataset**.
  * Click a `how_to` email → point out the **Knowledge Brain Evidence** links fetched via HTTP from Task 1.
  * Edit a draft with a correction reason (`too_verbose`) → click **Edit & Send** → click **Learn from Edits** to create `inbox-draft-v1.1` (and show **Rollback**).
  * Show a `refund_cancellation` or prompt-injection email (`IN-034`) → show **Policy Guardrails** and **Safety Locked** status (cannot auto-send even at 20+ streak).
  * Show the **20-Consecutive-Approval Autonomy Meter** progress bar and audit log.
* **5:30 – 8:00 (Task 3 — Meeting to Scope in Python):**
  * Click **Load MTG-A** → click **Generate Scope, Estimate & Proposal**.
  * Point out: `[P001]` source passage citations, **Task 1 Feasibility Badges** showing hours & dollars saved via existing product settings, Low/Likely/High hour table, and `pending_approval` status.
  * Click **Approve as Baseline**.
  * Click **Load MTG-C** (keeping the linked Project ID) → generate revision v2 → show the **Follow-Up Diff vs Approved Baseline v1**: `removed` AI search, `modified` mobile drawer, `added` saved search alerts, and **`out_of_scope` NetSuite ERP sync (Change Order)** with net hour/dollar delta!
* **8:00 – 9:30 (Real Evals & Failure Demo):**
  * Open `EVALS.md` / Architecture tab → present real measured pass rate, p50/p95 latency, cost/task, and retrieval comparison.
  * Stop Task 1 briefly (or show an error state) → show Task 2 clearly displays `"Knowledge service unavailable"` instead of guessing!
* **9:30 – 10:00 (Close):**
  * Summarize limitations honestly (simulated email delivery, local SQLite vs distributed DB, paraphrases in follow-up matching) and next steps.

---

## Part B: 30-Minute Live Review Prep (Know Every Line!)
Be ready to explain and edit live:
1. **Why Task 1 is separate:** `task2-inbox-agent/src/knowledgeClient.ts` (`fetch` to `/v1/query`) and `task3-meeting-to-scope/app/agents/knowledge_client.py` (`httpx` to `/v1/query`).
2. **How removed articles disappear:** `crawler.py` → `_deactivate_urls()` sets `active = 0` on `articles`, `article_images`, `chunks` and rebuilds `chunks_fts`.
3. **How the 20-streak rule works:** `autonomy.ts` → `normalizeReplyForComparison()` compares generated vs final text; `HIGH_RISK_LOCKED_CATEGORIES` hard-locks refunds/complaints/projects/quotes.
4. **How follow-up diff avoids AI drift:** `pipeline.py` queries `WHERE is_approved_baseline = 1` before calling `compare_against_approved_baseline()`.
5. **Quick live edit drill:** e.g., changing `AUTONOMY_STREAK_THRESHOLD` or adding a new policy warning pattern in `security.ts` or adjusting `min_relevance_threshold` in `task1/app/core/config.py`.
