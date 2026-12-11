import fs from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import type { DatabaseSync as DatabaseSyncType } from "node:sqlite";

const require = createRequire(import.meta.url);
const { DatabaseSync } = require("node:sqlite") as {
  DatabaseSync: typeof DatabaseSyncType;
};

export function nowIso(): string {
  return new Date().toISOString();
}

export class InboxDatabase {
  public readonly db: DatabaseSyncType;

  constructor(dbPath: string) {
    if (dbPath !== ":memory:") {
      fs.mkdirSync(path.dirname(dbPath), { recursive: true });
    }
    this.db = new DatabaseSync(dbPath);
    this.initSchema();
  }

  private initSchema(): void {
    this.db.exec(`
      PRAGMA journal_mode = WAL;
      PRAGMA foreign_keys = ON;

      CREATE TABLE IF NOT EXISTS emails (
        id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL,
        sender_name TEXT NOT NULL,
        sender_email_redacted TEXT NOT NULL,
        subject TEXT NOT NULL,
        body TEXT NOT NULL,
        thread_id TEXT,
        idempotency_key TEXT UNIQUE,
        predicted_category TEXT NOT NULL,
        urgency TEXT NOT NULL,
        risk_level TEXT NOT NULL,
        intent_summary TEXT NOT NULL,
        kb_status TEXT NOT NULL,
        retrieved_sources_json TEXT NOT NULL,
        generated_draft_json TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending_review',
        auto_sent INTEGER NOT NULL DEFAULT 0,
        model_used TEXT NOT NULL,
        prompt_version TEXT NOT NULL,
        latency_ms INTEGER NOT NULL DEFAULT 0,
        cost_usd REAL NOT NULL DEFAULT 0.0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
      );

      CREATE TABLE IF NOT EXISTS feedback_events (
        id TEXT PRIMARY KEY,
        email_id TEXT NOT NULL,
        tenant_id TEXT NOT NULL,
        category TEXT NOT NULL,
        action TEXT NOT NULL,
        generated_reply TEXT NOT NULL,
        final_reply TEXT NOT NULL,
        exact_match INTEGER NOT NULL,
        edit_distance_ratio REAL NOT NULL,
        correction_reasons_json TEXT NOT NULL DEFAULT '[]',
        notes TEXT NOT NULL DEFAULT '',
        reviewer TEXT NOT NULL,
        model_used TEXT NOT NULL,
        prompt_version TEXT NOT NULL,
        idempotency_key TEXT UNIQUE,
        created_at TEXT NOT NULL
      );

      CREATE TABLE IF NOT EXISTS prompt_versions (
        id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL,
        category TEXT NOT NULL,
        version TEXT NOT NULL,
        instructions_addendum TEXT NOT NULL,
        rationale TEXT NOT NULL,
        eval_pass_rate REAL NOT NULL DEFAULT 0.0,
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL
      );

      CREATE TABLE IF NOT EXISTS autonomy_state (
        tenant_id TEXT NOT NULL,
        category TEXT NOT NULL,
        consecutive_unchanged INTEGER NOT NULL DEFAULT 0,
        threshold INTEGER NOT NULL DEFAULT 20,
        eligible INTEGER NOT NULL DEFAULT 0,
        auto_send_enabled INTEGER NOT NULL DEFAULT 0,
        hard_locked INTEGER NOT NULL DEFAULT 0,
        lock_reason TEXT,
        total_reviewed INTEGER NOT NULL DEFAULT 0,
        total_unchanged INTEGER NOT NULL DEFAULT 0,
        last_revoked_reason TEXT,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (tenant_id, category)
      );

      CREATE TABLE IF NOT EXISTS autonomy_audit_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id TEXT NOT NULL,
        category TEXT NOT NULL,
        event_type TEXT NOT NULL,
        previous_streak INTEGER NOT NULL,
        new_streak INTEGER NOT NULL,
        details TEXT NOT NULL,
        created_at TEXT NOT NULL
      );
    `);
  }

  close(): void {
    this.db.close();
  }
}
