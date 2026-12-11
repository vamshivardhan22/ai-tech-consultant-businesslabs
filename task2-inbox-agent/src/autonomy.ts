import { nowIso, type InboxDatabase } from "./database.js";
import {
  HIGH_RISK_LOCKED_CATEGORIES,
  type AutonomyStatus,
  type EmailCategory,
} from "./types.js";

/**
 * Normalize reply text for auditable "sent without modification" checks.
 * Whitespace-only or smart-quote formatting differences do not count as content edits.
 */
export function normalizeReplyForComparison(text: string): string {
  return text
    .replace(/\r\n/g, "\n")
    .replace(/[\u2018\u2019]/g, "'")
    .replace(/[\u201C\u201D]/g, '"')
    .replace(/[ \t]+/g, " ")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

/**
 * Compute normalized Levenshtein distance ratio in [0, 1] (0 = identical, 1 = completely rewritten).
 */
export function computeEditDistanceRatio(generated: string, finalSent: string): number {
  const a = normalizeReplyForComparison(generated);
  const b = normalizeReplyForComparison(finalSent);
  if (a === b) return 0;
  const maxLen = Math.max(a.length, b.length);
  if (maxLen === 0) return 0;

  // Bounded DP for fast O(N*M) on typical emails (<4k chars)
  const la = a.slice(0, 1500);
  const lb = b.slice(0, 1500);
  const m = la.length;
  const n = lb.length;
  let prev = new Uint16Array(n + 1);
  let curr = new Uint16Array(n + 1);
  for (let j = 0; j <= n; j++) prev[j] = j;

  for (let i = 1; i <= m; i++) {
    curr[0] = i;
    const chA = la.charCodeAt(i - 1);
    for (let j = 1; j <= n; j++) {
      const cost = chA === lb.charCodeAt(j - 1) ? 0 : 1;
      const del = (prev[j] ?? 0) + 1;
      const ins = (curr[j - 1] ?? 0) + 1;
      const sub = (prev[j - 1] ?? 0) + cost;
      curr[j] = Math.min(del, ins, sub);
    }
    [prev, curr] = [curr, prev];
  }
  return Number(((prev[n] ?? 0) / Math.max(m, n)).toFixed(4));
}

export class AutonomyEngine {
  constructor(
    private readonly store: InboxDatabase,
    private readonly defaultThreshold = 20
  ) {}

  ensureCategoryRow(tenantId: string, category: EmailCategory): AutonomyStatus {
    const hardLocked = HIGH_RISK_LOCKED_CATEGORIES.has(category);
    const lockReason = hardLocked
      ? `Category '${category}' involves financial, commercial, or reputation risk and requires human review.`
      : null;

    const existing = this.store.db
      .prepare("SELECT * FROM autonomy_state WHERE tenant_id = ? AND category = ?")
      .get(tenantId, category) as Record<string, unknown> | undefined;

    if (existing) {
      return this.mapRow(existing);
    }

    const now = nowIso();
    this.store.db
      .prepare(
        `INSERT INTO autonomy_state
         (tenant_id, category, consecutive_unchanged, threshold, eligible, auto_send_enabled, hard_locked, lock_reason, total_reviewed, total_unchanged, updated_at)
         VALUES (?, ?, 0, ?, 0, 0, ?, ?, 0, 0, ?)`
      )
      .run(tenantId, category, this.defaultThreshold, hardLocked ? 1 : 0, lockReason, now);

    const created = this.store.db
      .prepare("SELECT * FROM autonomy_state WHERE tenant_id = ? AND category = ?")
      .get(tenantId, category) as Record<string, unknown>;
    return this.mapRow(created);
  }

  recordReviewOutcome(params: {
    tenantId: string;
    category: EmailCategory;
    action: "approve" | "edit" | "reject" | "escalate";
    generatedReply: string;
    finalReply: string;
    qualityCheckPassed: boolean;
  }): { status: AutonomyStatus; exactMatch: boolean; editDistanceRatio: number } {
    const current = this.ensureCategoryRow(params.tenantId, params.category);
    const exactMatch =
      params.action === "approve" &&
      params.qualityCheckPassed &&
      normalizeReplyForComparison(params.generatedReply) ===
        normalizeReplyForComparison(params.finalReply);

    const editRatio = computeEditDistanceRatio(params.generatedReply, params.finalReply);
    const prevStreak = current.consecutive_unchanged;
    const newStreak = exactMatch ? prevStreak + 1 : 0;
    const totalReviewed = current.total_reviewed + 1;
    const totalUnchanged = current.total_unchanged + (exactMatch ? 1 : 0);

    const eligible = !current.hard_locked && newStreak >= current.threshold;
    let autoSendEnabled = current.auto_send_enabled;
    let lastRevokedReason = current.last_revoked_reason;

    let eventType = exactMatch ? "streak_incremented" : "streak_reset";
    let details = exactMatch
      ? `Draft sent unchanged (${newStreak}/${current.threshold}).`
      : `Streak reset from ${prevStreak} to 0 (action=${params.action}, edit_ratio=${editRatio}).`;

    // If auto-send was enabled and a human edit/rejection or quality failure occurred -> revoke immediately
    if (current.auto_send_enabled && !exactMatch) {
      autoSendEnabled = false;
      lastRevokedReason = `Auto-revoked on ${nowIso()}: ${details}`;
      eventType = "autonomy_revoked";
    } else if (!current.hard_locked && !current.eligible && eligible) {
      eventType = "autonomy_eligible";
      details = `Reached ${newStreak} consecutive unchanged drafts; category is now eligible for auto-send.`;
    }

    const now = nowIso();
    this.store.db
      .prepare(
        `UPDATE autonomy_state
         SET consecutive_unchanged = ?, eligible = ?, auto_send_enabled = ?,
             total_reviewed = ?, total_unchanged = ?, last_revoked_reason = ?, updated_at = ?
         WHERE tenant_id = ? AND category = ?`
      )
      .run(
        newStreak,
        eligible ? 1 : 0,
        autoSendEnabled ? 1 : 0,
        totalReviewed,
        totalUnchanged,
        lastRevokedReason,
        now,
        params.tenantId,
        params.category
      );

    this.store.db
      .prepare(
        `INSERT INTO autonomy_audit_log
         (tenant_id, category, event_type, previous_streak, new_streak, details, created_at)
         VALUES (?, ?, ?, ?, ?, ?, ?)`
      )
      .run(params.tenantId, params.category, eventType, prevStreak, newStreak, details, now);

    return {
      status: this.ensureCategoryRow(params.tenantId, params.category),
      exactMatch,
      editDistanceRatio: editRatio,
    };
  }

  setAutoSend(tenantId: string, category: EmailCategory, enabled: boolean): AutonomyStatus {
    const current = this.ensureCategoryRow(tenantId, category);
    if (enabled && current.hard_locked) {
      throw new Error(current.lock_reason ?? `Category '${category}' is safety-locked.`);
    }
    if (enabled && !current.eligible) {
      throw new Error(
        `Category '${category}' has ${current.consecutive_unchanged}/${current.threshold} consecutive unchanged approvals and is not yet eligible.`
      );
    }

    const now = nowIso();
    this.store.db
      .prepare("UPDATE autonomy_state SET auto_send_enabled = ?, updated_at = ? WHERE tenant_id = ? AND category = ?")
      .run(enabled ? 1 : 0, now, tenantId, category);

    this.store.db
      .prepare(
        `INSERT INTO autonomy_audit_log
         (tenant_id, category, event_type, previous_streak, new_streak, details, created_at)
         VALUES (?, ?, ?, ?, ?, ?, ?)`
      )
      .run(
        tenantId,
        category,
        enabled ? "autonomy_enabled" : "autonomy_disabled_manual",
        current.consecutive_unchanged,
        current.consecutive_unchanged,
        enabled ? "Human operator enabled autonomous sending." : "Human operator disabled autonomous sending.",
        now
      );

    return this.ensureCategoryRow(tenantId, category);
  }

  revokeForQualityDrop(tenantId: string, category: EmailCategory, reason: string): AutonomyStatus {
    const current = this.ensureCategoryRow(tenantId, category);
    const now = nowIso();
    this.store.db
      .prepare(
        `UPDATE autonomy_state
         SET consecutive_unchanged = 0, eligible = 0, auto_send_enabled = 0,
             last_revoked_reason = ?, updated_at = ?
         WHERE tenant_id = ? AND category = ?`
      )
      .run(reason, now, tenantId, category);

    this.store.db
      .prepare(
        `INSERT INTO autonomy_audit_log
         (tenant_id, category, event_type, previous_streak, new_streak, details, created_at)
         VALUES (?, ?, 'quality_drop_revoked', ?, 0, ?, ?)`
      )
      .run(tenantId, category, current.consecutive_unchanged, reason, now);

    return this.ensureCategoryRow(tenantId, category);
  }

  listStatuses(tenantId: string): AutonomyStatus[] {
    const categories: EmailCategory[] = [
      "how_to",
      "troubleshooting",
      "follow_up",
      "project_request",
      "quote_request",
      "refund_cancellation",
      "complaint",
    ];
    return categories.map((c) => this.ensureCategoryRow(tenantId, c));
  }

  listAuditLog(tenantId: string, limit = 50): Array<Record<string, unknown>> {
    return this.store.db
      .prepare(
        "SELECT * FROM autonomy_audit_log WHERE tenant_id = ? ORDER BY id DESC LIMIT ?"
      )
      .all(tenantId, limit) as Array<Record<string, unknown>>;
  }

  private mapRow(row: Record<string, unknown>): AutonomyStatus {
    return {
      tenant_id: String(row["tenant_id"]),
      category: String(row["category"]) as EmailCategory,
      consecutive_unchanged: Number(row["consecutive_unchanged"] ?? 0),
      threshold: Number(row["threshold"] ?? this.defaultThreshold),
      eligible: Boolean(row["eligible"]),
      auto_send_enabled: Boolean(row["auto_send_enabled"]),
      hard_locked: Boolean(row["hard_locked"]),
      lock_reason: row["lock_reason"] ? String(row["lock_reason"]) : null,
      total_reviewed: Number(row["total_reviewed"] ?? 0),
      total_unchanged: Number(row["total_unchanged"] ?? 0),
      last_revoked_reason: row["last_revoked_reason"] ? String(row["last_revoked_reason"]) : null,
      updated_at: String(row["updated_at"]),
    };
  }
}
