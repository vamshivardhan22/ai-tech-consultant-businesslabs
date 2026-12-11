"""Async SQLite persistence for Task 3 projects, transcripts, revisions, and approval audit."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiosqlite


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS projects (
    project_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    name TEXT NOT NULL,
    hourly_rate REAL NOT NULL,
    currency TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transcripts (
    transcript_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    meeting_label TEXT NOT NULL,
    meeting_date TEXT NOT NULL,
    raw_text TEXT NOT NULL,
    passage_count INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scope_revisions (
    revision_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    transcript_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    meeting_label TEXT NOT NULL,
    approval_status TEXT NOT NULL DEFAULT 'pending_approval',
    is_approved_baseline INTEGER NOT NULL DEFAULT 0,
    approved_by TEXT,
    approved_at TEXT,
    requirements_json TEXT NOT NULL,
    feasibility_json TEXT NOT NULL,
    scope_json TEXT NOT NULL,
    estimate_json TEXT NOT NULL,
    proposal_json TEXT NOT NULL,
    clarifying_questions_json TEXT NOT NULL,
    change_report_json TEXT,
    model_used TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    latency_ms INTEGER NOT NULL,
    cost_usd REAL NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approval_audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL,
    revision_id TEXT NOT NULL,
    decision TEXT NOT NULL,
    reviewer TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
"""


class ScopeDatabase:
    """Async SQLite storage for Task 3."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    async def init(self) -> None:
        if str(self.db_path) != ":memory:":
            os.makedirs(self.db_path.parent, exist_ok=True)
        async with self.connect() as conn:
            await conn.executescript(SCHEMA_SQL)
            await conn.commit()

    def connect(self) -> aiosqlite.Connection:
        return aiosqlite.connect(str(self.db_path))


def dumps_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False)
