"""Polite, resumable, checkpointed crawler with daily diff and rollback support."""

from __future__ import annotations

import asyncio
import random
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import aiosqlite
import httpx
import structlog

from app.core.config import Settings
from app.core.database import Database, utc_now_iso
from app.ingestion.parser import ParsedArticle, parse_article_html
from app.ingestion.sitemap import (
    SitemapEntry,
    compute_sitemap_diff,
    fetch_all_sitemap_entries,
    load_robots_parser,
)

logger = structlog.get_logger(__name__)

# Callback type for downstream chunking + embedding + optional vision indexing
IndexArticleCallback = Callable[
    [aiosqlite.Connection, str, ParsedArticle, int, bool],
    Awaitable[int],
]


@dataclass
class CrawlStats:
    """Counters tracked during a single ingestion run."""

    pages_total_sitemap: int = 0
    pages_added: int = 0
    pages_updated: int = 0
    pages_unchanged: int = 0
    pages_removed: int = 0
    pages_failed: int = 0
    images_processed: int = 0


class PoliteCrawler:
    """Resumable, rate-limited help-center ingestion orchestrator."""

    def __init__(
        self,
        db: Database,
        settings: Settings,
        index_callback: IndexArticleCallback | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.index_callback = index_callback
        self._db_write_lock = asyncio.Lock()

    async def run_ingestion(
        self,
        *,
        tenant_id: str,
        mode: str = "incremental",
        max_pages: int | None = None,
        run_vision: bool = True,
        run_id: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> dict[str, Any]:
        """Execute sitemap diff, polite fetch, checkpointing, and removal deactivation."""
        run_id = run_id or f"run_{uuid.uuid4().hex[:12]}"
        started_at = utc_now_iso()
        snapshot_version = await self.db.get_next_snapshot_version(tenant_id)

        async with self.db.connect() as conn:
            conn.row_factory = aiosqlite.Row
            cur = await conn.execute("SELECT * FROM tenants WHERE tenant_id = ?", (tenant_id,))
            tenant = await cur.fetchone()
            if not tenant:
                raise ValueError(f"Unknown tenant_id: {tenant_id}")
            sitemap_url = str(tenant["sitemap_url"])
            article_prefix = str(tenant["article_url_prefix"])

            await conn.execute(
                """
                INSERT INTO ingestion_runs
                (run_id, tenant_id, mode, status, started_at, snapshot_version)
                VALUES (?, ?, ?, 'running', ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET status = 'running', started_at = excluded.started_at
                """,
                (run_id, tenant_id, mode, started_at, snapshot_version),
            )
            await conn.commit()

        stats = CrawlStats()
        error_summary: str | None = None
        status = "completed"

        try:
            async with httpx.AsyncClient(
                timeout=self.settings.crawl_timeout_seconds,
                follow_redirects=True,
                headers={"User-Agent": self.settings.crawl_user_agent},
                transport=transport,
            ) as client:
                rp = await load_robots_parser(client, sitemap_url)
                live_entries = await fetch_all_sitemap_entries(
                    client,
                    sitemap_url,
                    article_prefix=article_prefix,
                    articles_only=True,
                )
                stats.pages_total_sitemap = len(live_entries)

                existing_manifest = await self._load_manifest(tenant_id)
                diff = compute_sitemap_diff(live_entries, existing_manifest, mode=mode)
                stats.pages_unchanged = len(diff.unchanged)

                # Deactivate removed URLs immediately (unless doing partial max_pages test)
                if diff.removed_urls and max_pages is None:
                    stats.pages_removed = await self._deactivate_urls(tenant_id, diff.removed_urls)

                work_queue: list[tuple[SitemapEntry, bool]] = [
                    (e, True) for e in diff.added
                ] + [(e, False) for e in diff.updated]

                if max_pages is not None:
                    work_queue = work_queue[:max_pages]

                sem = asyncio.Semaphore(self.settings.crawl_concurrency)
                lock = asyncio.Lock()

                async def process_one(entry: SitemapEntry, is_new: bool) -> None:
                    if not rp.can_fetch(self.settings.crawl_user_agent, entry.url):
                        await self._mark_manifest_failure(
                            tenant_id, entry, run_id, "Blocked by robots.txt"
                        )
                        async with lock:
                            stats.pages_failed += 1
                        return

                    async with sem:
                        jitter = random.uniform(0.0, 0.15)
                        await asyncio.sleep(self.settings.crawl_delay_seconds + jitter)
                        html, etag, fetch_err = await self._fetch_with_retries(client, entry.url)

                    if fetch_err or html is None:
                        await self._mark_manifest_failure(
                            tenant_id, entry, run_id, fetch_err or "Empty body"
                        )
                        async with lock:
                            stats.pages_failed += 1
                        return

                    parsed = parse_article_html(html, entry.url)
                    prev_hash = (existing_manifest.get(entry.url) or {}).get("content_hash")
                    if mode == "incremental" and prev_hash == parsed.raw_html_hash:
                        await self._touch_manifest_parsed(
                            tenant_id, entry, run_id, parsed.raw_html_hash, etag
                        )
                        async with lock:
                            stats.pages_unchanged += 1
                        return

                    imgs_count = await self._persist_article_and_index(
                        tenant_id=tenant_id,
                        entry=entry,
                        parsed=parsed,
                        etag=etag,
                        run_id=run_id,
                        snapshot_version=snapshot_version,
                        run_vision=run_vision,
                    )
                    async with lock:
                        if is_new:
                            stats.pages_added += 1
                        else:
                            stats.pages_updated += 1
                        stats.images_processed += imgs_count

                await asyncio.gather(*(process_one(e, is_new) for e, is_new in work_queue))

                # Rebuild FTS5 index once after batch completes
                async with self.db.connect() as conn:
                    await self.db.rebuild_fts_for_tenant(conn, tenant_id)
                    await conn.commit()

        except Exception as exc:
            logger.exception("ingestion_run_failed", run_id=run_id, error=str(exc))
            status = "failed"
            error_summary = str(exc)

        finished_at = utc_now_iso()
        async with self.db.connect() as conn:
            await conn.execute(
                """
                UPDATE ingestion_runs SET
                    status = ?,
                    finished_at = ?,
                    pages_total_sitemap = ?,
                    pages_added = ?,
                    pages_updated = ?,
                    pages_unchanged = ?,
                    pages_removed = ?,
                    pages_failed = ?,
                    images_processed = ?,
                    error_summary = ?
                WHERE run_id = ?
                """,
                (
                    status,
                    finished_at,
                    stats.pages_total_sitemap,
                    stats.pages_added,
                    stats.pages_updated,
                    stats.pages_unchanged,
                    stats.pages_removed,
                    stats.pages_failed,
                    stats.images_processed,
                    error_summary,
                    run_id,
                ),
            )
            await conn.commit()
            conn.row_factory = aiosqlite.Row
            cur = await conn.execute("SELECT * FROM ingestion_runs WHERE run_id = ?", (run_id,))
            row = await cur.fetchone()
            return dict(row) if row else {}

    async def _fetch_with_retries(
        self, client: httpx.AsyncClient, url: str
    ) -> tuple[str | None, str | None, str | None]:
        """Fetch URL with exponential backoff on 429/5xx/network errors, stopping on 404/410."""
        max_attempts = self.settings.crawl_max_retries
        last_err: str | None = None
        for attempt in range(1, max_attempts + 1):
            try:
                resp = await client.get(url)
                if resp.status_code == 200:
                    return resp.text, resp.headers.get("etag"), None
                if resp.status_code in {404, 410}:
                    return None, None, f"HTTP {resp.status_code} permanent"
                if resp.status_code in {429, 500, 502, 503, 504}:
                    retry_after = resp.headers.get("retry-after")
                    delay = (
                        float(retry_after)
                        if retry_after and retry_after.isdigit()
                        else (0.75 * (2 ** (attempt - 1)))
                    )
                    last_err = f"HTTP {resp.status_code}"
                    if attempt < max_attempts:
                        await asyncio.sleep(min(delay, 10.0))
                        continue
                return None, None, f"HTTP {resp.status_code}"
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                if attempt < max_attempts:
                    await asyncio.sleep(0.75 * (2 ** (attempt - 1)))
        return None, None, last_err or "Fetch failed"

    async def _load_manifest(self, tenant_id: str) -> dict[str, dict[str, str | int | None]]:
        """Load persisted manifest keyed by normalized URL."""
        async with self.db.connect() as conn:
            conn.row_factory = aiosqlite.Row
            cur = await conn.execute(
                "SELECT * FROM crawl_manifest WHERE tenant_id = ?", (tenant_id,)
            )
            rows = await cur.fetchall()
            return {str(r["url"]): dict(r) for r in rows}

    async def _mark_manifest_failure(
        self, tenant_id: str, entry: SitemapEntry, run_id: str, error: str
    ) -> None:
        """Checkpoint failed fetch without crashing the rest of the crawl."""
        async with self._db_write_lock, self.db.connect() as conn:
            await conn.execute(
                """
                INSERT INTO crawl_manifest
                (tenant_id, url, url_type, lastmod, status, attempts, last_error, active, last_run_id, updated_at)
                VALUES (?, ?, ?, ?, 'failed', 1, ?, 1, ?, ?)
                ON CONFLICT(tenant_id, url) DO UPDATE SET
                    status = 'failed',
                    attempts = crawl_manifest.attempts + 1,
                    last_error = excluded.last_error,
                    last_run_id = excluded.last_run_id,
                    updated_at = excluded.updated_at
                """,
                (tenant_id, entry.url, entry.url_type, entry.lastmod, error[:400], run_id, utc_now_iso()),
            )
            await conn.commit()

    async def _touch_manifest_parsed(
        self,
        tenant_id: str,
        entry: SitemapEntry,
        run_id: str,
        content_hash: str,
        etag: str | None,
    ) -> None:
        """Update lastmod/run checkpoint for unchanged article content."""
        async with self._db_write_lock, self.db.connect() as conn:
            await conn.execute(
                """
                UPDATE crawl_manifest
                SET lastmod = ?, etag = ?, content_hash = ?, status = 'parsed',
                    active = 1, last_run_id = ?, updated_at = ?
                WHERE tenant_id = ? AND url = ?
                """,
                (entry.lastmod, etag, content_hash, run_id, utc_now_iso(), tenant_id, entry.url),
            )
            await conn.commit()

    async def _deactivate_urls(self, tenant_id: str, urls: list[str]) -> int:
        """Deactivate articles, images, and chunks for URLs removed from sitemap."""
        if not urls:
            return 0
        now = utc_now_iso()
        async with self.db.connect() as conn:
            for url in urls:
                await conn.execute(
                    "UPDATE crawl_manifest SET active = 0, status = 'removed', updated_at = ? WHERE tenant_id = ? AND url = ?",
                    (now, tenant_id, url),
                )
                await conn.execute(
                    "UPDATE articles SET active = 0, updated_at = ? WHERE tenant_id = ? AND url = ?",
                    (now, tenant_id, url),
                )
                await conn.execute(
                    "UPDATE article_images SET active = 0, updated_at = ? WHERE tenant_id = ? AND article_url = ?",
                    (now, tenant_id, url),
                )
                await conn.execute(
                    "UPDATE chunks SET active = 0, updated_at = ? WHERE tenant_id = ? AND article_url = ?",
                    (now, tenant_id, url),
                )
            await self.db.rebuild_fts_for_tenant(conn, tenant_id)
            await conn.commit()
        return len(urls)

    async def _persist_article_and_index(
        self,
        *,
        tenant_id: str,
        entry: SitemapEntry,
        parsed: ParsedArticle,
        etag: str | None,
        run_id: str,
        snapshot_version: int,
        run_vision: bool,
    ) -> int:
        """Store versioned article, images, manifest checkpoint, and trigger indexing."""
        now = utc_now_iso()
        async with self._db_write_lock, self.db.connect() as conn:
            cur = await conn.execute(
                "SELECT COALESCE(MAX(version), 0) FROM articles WHERE tenant_id = ? AND url = ?",
                (tenant_id, parsed.url),
            )
            row = await cur.fetchone()
            next_ver = (int(row[0]) if row else 0) + 1

            # Deactivate previous versions (idempotent replacement)
            await conn.execute(
                "UPDATE articles SET active = 0 WHERE tenant_id = ? AND url = ?",
                (tenant_id, parsed.url),
            )
            await conn.execute(
                "UPDATE article_images SET active = 0 WHERE tenant_id = ? AND article_url = ?",
                (tenant_id, parsed.url),
            )
            await conn.execute(
                "UPDATE chunks SET active = 0 WHERE tenant_id = ? AND article_url = ? AND source_type = 'article'",
                (tenant_id, parsed.url),
            )

            await conn.execute(
                """
                INSERT INTO articles
                (tenant_id, url, article_id, title, category, folder, body_markdown, raw_html_hash, lastmod, active, version, run_id, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                """,
                (
                    tenant_id,
                    parsed.url,
                    parsed.article_id,
                    parsed.title,
                    parsed.category,
                    parsed.folder,
                    parsed.body_markdown,
                    parsed.raw_html_hash,
                    entry.lastmod,
                    next_ver,
                    run_id,
                    now,
                ),
            )

            imgs_processed = 0
            if self.index_callback is not None:
                imgs_processed = await self.index_callback(
                    conn, tenant_id, parsed, next_ver, run_vision
                )
            else:
                for img in parsed.images:
                    await conn.execute(
                        """
                        INSERT INTO article_images
                        (tenant_id, article_url, image_url, alt_text, nearby_text, position_index, active, version, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
                        """,
                        (
                            tenant_id,
                            parsed.url,
                            img.image_url,
                            img.alt_text,
                            img.nearby_text,
                            img.position_index,
                            next_ver,
                            now,
                        ),
                    )
                    imgs_processed += 1

            await conn.execute(
                """
                INSERT INTO crawl_manifest
                (tenant_id, url, url_type, lastmod, etag, content_hash, status, attempts, last_error, active, last_run_id, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 'parsed', 1, NULL, 1, ?, ?)
                ON CONFLICT(tenant_id, url) DO UPDATE SET
                    lastmod = excluded.lastmod,
                    etag = excluded.etag,
                    content_hash = excluded.content_hash,
                    status = 'parsed',
                    attempts = crawl_manifest.attempts + 1,
                    last_error = NULL,
                    active = 1,
                    last_run_id = excluded.last_run_id,
                    updated_at = excluded.updated_at
                """,
                (
                    tenant_id,
                    parsed.url,
                    entry.url_type,
                    entry.lastmod,
                    etag,
                    parsed.raw_html_hash,
                    run_id,
                    now,
                ),
            )
            await conn.commit()
            return imgs_processed

    async def rollback_run(self, tenant_id: str, run_id: str) -> dict[str, Any]:
        """Deactivate articles/chunks introduced by a bad run and restore prior active versions."""
        async with self.db.connect() as conn:
            conn.row_factory = aiosqlite.Row
            cur = await conn.execute(
                "SELECT url, version FROM articles WHERE tenant_id = ? AND run_id = ?",
                (tenant_id, run_id),
            )
            affected = list(await cur.fetchall())
            restored = 0
            for item in affected:
                url = str(item["url"])
                bad_ver = int(item["version"])
                await conn.execute(
                    "UPDATE articles SET active = 0 WHERE tenant_id = ? AND url = ? AND version = ?",
                    (tenant_id, url, bad_ver),
                )
                await conn.execute(
                    "UPDATE article_images SET active = 0 WHERE tenant_id = ? AND article_url = ? AND version = ?",
                    (tenant_id, url, bad_ver),
                )
                await conn.execute(
                    "UPDATE chunks SET active = 0 WHERE tenant_id = ? AND article_url = ? AND version = ?",
                    (tenant_id, url, bad_ver),
                )
                if bad_ver > 1:
                    prev_ver = bad_ver - 1
                    await conn.execute(
                        "UPDATE articles SET active = 1 WHERE tenant_id = ? AND url = ? AND version = ?",
                        (tenant_id, url, prev_ver),
                    )
                    await conn.execute(
                        "UPDATE article_images SET active = 1 WHERE tenant_id = ? AND article_url = ? AND version = ?",
                        (tenant_id, url, prev_ver),
                    )
                    await conn.execute(
                        "UPDATE chunks SET active = 1 WHERE tenant_id = ? AND article_url = ? AND version = ?",
                        (tenant_id, url, prev_ver),
                    )
                    restored += 1
            await conn.execute(
                "UPDATE ingestion_runs SET status = 'rolled_back' WHERE run_id = ? AND tenant_id = ?",
                (run_id, tenant_id),
            )
            await self.db.rebuild_fts_for_tenant(conn, tenant_id)
            await conn.commit()
            return {"run_id": run_id, "affected_urls": len(affected), "restored_prior_versions": restored}
