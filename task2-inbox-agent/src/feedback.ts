import crypto from "node:crypto";
import { nowIso, type InboxDatabase } from "./database.js";
import type { EmailCategory } from "./types.js";

export interface PromptVersionRecord {
  id: string;
  tenant_id: string;
  category: string;
  version: string;
  instructions_addendum: string;
  rationale: string;
  eval_pass_rate: number;
  active: boolean;
  created_at: string;
}

const REASON_GUIDANCE: Record<string, string> = {
  too_verbose: "Keep replies concise (under 140 words) with bulleted steps.",
  missing_citation: "Always include the exact Knowledge Brain help article URL.",
  wrong_tone: "Use warm, empathetic, non-defensive phrasing acknowledging the customer's frustration.",
  factual_error: "Double-check every UI menu path against retrieved evidence; abstain if unsure.",
  unsafe_commitment: "Never promise refunds, fixed timelines, or custom pricing without human approval.",
  needs_expert: "When evidence is incomplete, clearly state what was escalated to a specialist.",
};

export class FeedbackAndLearningService {
  constructor(private readonly store: InboxDatabase) {}

  getActivePromptAddendum(tenantId: string, category: EmailCategory): {
    version: string;
    addendum: string;
  } {
    const row = this.store.db
      .prepare(
        `SELECT version, instructions_addendum FROM prompt_versions
         WHERE tenant_id = ? AND category = ? AND active = 1
         ORDER BY created_at DESC LIMIT 1`
      )
      .get(tenantId, category) as Record<string, unknown> | undefined;

    if (!row) {
      return { version: "inbox-draft-v1.0", addendum: "" };
    }
    return {
      version: String(row["version"]),
      addendum: String(row["instructions_addendum"]),
    };
  }

  /**
   * Analyze human correction tags for a category and synthesize a versioned prompt refinement.
   * Supports rollback by keeping prior prompt versions intact.
   */
  learnFromFeedback(params: {
    tenantId: string;
    category: EmailCategory;
    customAddendum?: string;
    evalPassRate?: number;
  }): PromptVersionRecord | null {
    const rows = this.store.db
      .prepare(
        `SELECT correction_reasons_json, edit_distance_ratio, action
         FROM feedback_events
         WHERE tenant_id = ? AND category = ?
         ORDER BY created_at DESC LIMIT 30`
      )
      .all(params.tenantId, params.category) as Array<Record<string, unknown>>;

    const reasonCounts = new Map<string, number>();
    for (const r of rows) {
      const reasons = JSON.parse(String(r["correction_reasons_json"] ?? "[]")) as string[];
      for (const reason of reasons) {
        reasonCounts.set(reason, (reasonCounts.get(reason) ?? 0) + 1);
      }
    }

    const sortedReasons = Array.from(reasonCounts.entries()).sort((a, b) => b[1] - a[1]);
    const derivedRules = sortedReasons
      .filter(([, count]) => count >= 1)
      .slice(0, 3)
      .map(([reason]) => REASON_GUIDANCE[reason])
      .filter((x): x is string => Boolean(x));

    const addendum = params.customAddendum?.trim() || derivedRules.join(" ");
    if (!addendum) {
      return null;
    }

    const existingCountRow = this.store.db
      .prepare("SELECT COUNT(*) as cnt FROM prompt_versions WHERE tenant_id = ? AND category = ?")
      .get(params.tenantId, params.category) as { cnt: number };
    const nextMinor = (existingCountRow?.cnt ?? 0) + 1;
    const version = `inbox-draft-v1.${nextMinor}`;
    const id = `pv_${crypto.randomBytes(6).toString("hex")}`;
    const now = nowIso();
    const rationale =
      sortedReasons.length > 0
        ? `Derived from ${rows.length} feedback events; top corrections: ${sortedReasons
            .slice(0, 3)
            .map(([k, v]) => `${k}(${v})`)
            .join(", ")}.`
        : "Manual or regression-gated prompt refinement.";

    this.store.db
      .prepare("UPDATE prompt_versions SET active = 0 WHERE tenant_id = ? AND category = ?")
      .run(params.tenantId, params.category);

    this.store.db
      .prepare(
        `INSERT INTO prompt_versions
         (id, tenant_id, category, version, instructions_addendum, rationale, eval_pass_rate, active, created_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)`
      )
      .run(
        id,
        params.tenantId,
        params.category,
        version,
        addendum,
        rationale,
        params.evalPassRate ?? 0,
        now
      );

    return {
      id,
      tenant_id: params.tenantId,
      category: params.category,
      version,
      instructions_addendum: addendum,
      rationale,
      eval_pass_rate: params.evalPassRate ?? 0,
      active: true,
      created_at: now,
    };
  }

  rollbackPromptVersion(tenantId: string, category: EmailCategory, targetVersionId: string): PromptVersionRecord {
    const target = this.store.db
      .prepare("SELECT * FROM prompt_versions WHERE id = ? AND tenant_id = ? AND category = ?")
      .get(targetVersionId, tenantId, category) as Record<string, unknown> | undefined;

    if (!target) {
      throw new Error(`Prompt version ${targetVersionId} not found.`);
    }

    this.store.db
      .prepare("UPDATE prompt_versions SET active = 0 WHERE tenant_id = ? AND category = ?")
      .run(tenantId, category);
    this.store.db
      .prepare("UPDATE prompt_versions SET active = 1 WHERE id = ?")
      .run(targetVersionId);

    return {
      id: String(target["id"]),
      tenant_id: String(target["tenant_id"]),
      category: String(target["category"]),
      version: String(target["version"]),
      instructions_addendum: String(target["instructions_addendum"]),
      rationale: String(target["rationale"]),
      eval_pass_rate: Number(target["eval_pass_rate"] ?? 0),
      active: true,
      created_at: String(target["created_at"]),
    };
  }

  listPromptVersions(tenantId: string): PromptVersionRecord[] {
    const rows = this.store.db
      .prepare("SELECT * FROM prompt_versions WHERE tenant_id = ? ORDER BY created_at DESC")
      .all(tenantId) as Array<Record<string, unknown>>;
    return rows.map((r) => ({
      id: String(r["id"]),
      tenant_id: String(r["tenant_id"]),
      category: String(r["category"]),
      version: String(r["version"]),
      instructions_addendum: String(r["instructions_addendum"]),
      rationale: String(r["rationale"]),
      eval_pass_rate: Number(r["eval_pass_rate"] ?? 0),
      active: Boolean(r["active"]),
      created_at: String(r["created_at"]),
    }));
  }

  getMetricsSummary(tenantId: string): Record<string, unknown> {
    const stats = this.store.db
      .prepare(
        `SELECT category,
                COUNT(*) as total_reviews,
                SUM(exact_match) as unchanged_count,
                AVG(edit_distance_ratio) as avg_edit_ratio
         FROM feedback_events
         WHERE tenant_id = ?
         GROUP BY category`
      )
      .all(tenantId) as Array<Record<string, unknown>>;
    return { tenant_id: tenantId, category_feedback: stats };
  }
}
