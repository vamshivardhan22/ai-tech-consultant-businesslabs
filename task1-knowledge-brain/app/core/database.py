"""Async SQLite + FTS5 persistence layer for Task 1."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiosqlite


def utc_now_iso() -> str:
    """Return current UTC ISO-8601 timestamp."""
    return datetime.now(UTC).isoformat()


SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS tenants (
    tenant_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    sitemap_url TEXT NOT NULL,
    article_url_prefix TEXT NOT NULL,
    brand_voice TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ingestion_runs (
    run_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    pages_total_sitemap INTEGER NOT NULL DEFAULT 0,
    pages_added INTEGER NOT NULL DEFAULT 0,
    pages_updated INTEGER NOT NULL DEFAULT 0,
    pages_unchanged INTEGER NOT NULL DEFAULT 0,
    pages_removed INTEGER NOT NULL DEFAULT 0,
    pages_failed INTEGER NOT NULL DEFAULT 0,
    images_processed INTEGER NOT NULL DEFAULT 0,
    snapshot_version INTEGER NOT NULL DEFAULT 1,
    error_summary TEXT
);

CREATE TABLE IF NOT EXISTS crawl_manifest (
    tenant_id TEXT NOT NULL,
    url TEXT NOT NULL,
    url_type TEXT NOT NULL,
    lastmod TEXT,
    etag TEXT,
    content_hash TEXT,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    last_run_id TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, url)
);

CREATE TABLE IF NOT EXISTS articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    url TEXT NOT NULL,
    article_id TEXT NOT NULL,
    title TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    folder TEXT NOT NULL DEFAULT '',
    body_markdown TEXT NOT NULL,
    raw_html_hash TEXT NOT NULL,
    lastmod TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    version INTEGER NOT NULL DEFAULT 1,
    run_id TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (tenant_id, url, version)
);

CREATE INDEX IF NOT EXISTS idx_articles_active ON articles(tenant_id, url, active);

CREATE TABLE IF NOT EXISTS article_images (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    article_url TEXT NOT NULL,
    image_url TEXT NOT NULL,
    image_hash TEXT NOT NULL DEFAULT '',
    alt_text TEXT NOT NULL DEFAULT '',
    nearby_text TEXT NOT NULL DEFAULT '',
    position_index INTEGER NOT NULL DEFAULT 0,
    vision_caption TEXT NOT NULL DEFAULT '',
    ui_elements_json TEXT NOT NULL DEFAULT '[]',
    uncertainty_note TEXT NOT NULL DEFAULT '',
    vision_model TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    version INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL,
    UNIQUE (tenant_id, article_url, image_url, version)
);

CREATE INDEX IF NOT EXISTS idx_images_active ON article_images(tenant_id, article_url, active);

CREATE TABLE IF NOT EXISTS chunks (
    chunk_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    article_url TEXT NOT NULL,
    article_title TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    folder TEXT NOT NULL DEFAULT '',
    section_heading TEXT NOT NULL DEFAULT '',
    chunk_index INTEGER NOT NULL,
    content TEXT NOT NULL,
    image_refs_json TEXT NOT NULL DEFAULT '[]',
    embedding_json TEXT NOT NULL DEFAULT '[]',
    embedding_model TEXT NOT NULL DEFAULT '',
    source_type TEXT NOT NULL DEFAULT 'article',
    active INTEGER NOT NULL DEFAULT 1,
    version INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chunks_active ON chunks(tenant_id, active, article_url);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    chunk_id UNINDEXED,
    tenant_id UNINDEXED,
    article_title,
    section_heading,
    content,
    tokenize='porter unicode61'
);

CREATE TABLE IF NOT EXISTS escalations (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    question TEXT NOT NULL,
    context TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL,
    candidate_sources_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'open',
    expert_answer TEXT,
    expert_sources_json TEXT NOT NULL DEFAULT '[]',
    resolved_by TEXT,
    expires_at TEXT,
    created_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS expert_knowledge (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    escalation_id TEXT NOT NULL,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    sources_json TEXT NOT NULL DEFAULT '[]',
    version INTEGER NOT NULL DEFAULT 1,
    active INTEGER NOT NULL DEFAULT 1,
    expires_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS query_telemetry (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    question TEXT NOT NULL,
    status TEXT NOT NULL,
    confidence REAL NOT NULL,
    model_used TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    latency_ms INTEGER NOT NULL,
    cost_usd REAL NOT NULL,
    created_at TEXT NOT NULL
);
"""


class Database:
    """Async SQLite wrapper managing Task 1 schema and queries."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    async def init(self) -> None:
        """Create parent directories, initialize schema, and ensure default tenant."""
        if str(self.db_path) != ":memory:":
            os.makedirs(self.db_path.parent, exist_ok=True)
        async with self.connect() as conn:
            await conn.executescript(SCHEMA_SQL)
            await conn.commit()

    def connect(self) -> aiosqlite.Connection:
        """Return an aiosqlite connection context manager."""
        return aiosqlite.connect(str(self.db_path), timeout=30.0)

    async def ensure_tenant(
        self,
        tenant_id: str,
        name: str,
        sitemap_url: str,
        article_url_prefix: str,
        brand_voice: str,
    ) -> dict[str, Any]:
        """Insert tenant if missing, or return existing tenant."""
        now = utc_now_iso()
        async with self.connect() as conn:
            conn.row_factory = aiosqlite.Row
            await conn.execute(
                """
                INSERT INTO tenants (tenant_id, name, sitemap_url, article_url_prefix, brand_voice, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(tenant_id) DO UPDATE SET
                    name = excluded.name,
                    sitemap_url = excluded.sitemap_url,
                    article_url_prefix = excluded.article_url_prefix,
                    brand_voice = excluded.brand_voice
                """,
                (tenant_id, name, sitemap_url, article_url_prefix, brand_voice, now),
            )
            await conn.commit()
            cur = await conn.execute("SELECT * FROM tenants WHERE tenant_id = ?", (tenant_id,))
            row = await cur.fetchone()
            return dict(row) if row else {}

    async def get_next_snapshot_version(self, tenant_id: str) -> int:
        """Return next integer snapshot version for a tenant."""
        async with self.connect() as conn:
            cur = await conn.execute(
                "SELECT COALESCE(MAX(snapshot_version), 0) FROM ingestion_runs WHERE tenant_id = ?",
                (tenant_id,),
            )
            row = await cur.fetchone()
            return int(row[0]) + 1 if row else 1

    async def rebuild_fts_for_tenant(self, conn: aiosqlite.Connection, tenant_id: str) -> None:
        """Synchronize FTS5 index with currently active chunks for a tenant."""
        await conn.execute("DELETE FROM chunks_fts WHERE tenant_id = ?", (tenant_id,))
        await conn.execute(
            """
            INSERT INTO chunks_fts (chunk_id, tenant_id, article_title, section_heading, content)
            SELECT chunk_id, tenant_id, article_title, section_heading, content
            FROM chunks
            WHERE tenant_id = ? AND active = 1
            """,
            (tenant_id,),
        )

    async def log_query_telemetry(
        self,
        *,
        request_id: str,
        tenant_id: str,
        question: str,
        status: str,
        confidence: float,
        model_used: str,
        prompt_version: str,
        latency_ms: int,
        cost_usd: float,
    ) -> None:
        """Persist query cost, latency, and outcome metrics."""
        async with self.connect() as conn:
            await conn.execute(
                """
                INSERT INTO query_telemetry
                (request_id, tenant_id, question, status, confidence, model_used, prompt_version, latency_ms, cost_usd, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    request_id,
                    tenant_id,
                    question[:500],
                    status,
                    confidence,
                    model_used,
                    prompt_version,
                    latency_ms,
                    cost_usd,
                    utc_now_iso(),
                ),
            )
            await conn.commit()


def dumps_json(data: Any) -> str:
    """Compact deterministic JSON serializer."""
    return json.dumps(data, ensure_ascii=False)
