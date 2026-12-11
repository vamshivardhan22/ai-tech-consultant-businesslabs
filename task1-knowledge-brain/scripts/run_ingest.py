"""CLI script to run polite sitemap ingestion for Task 1."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.config import get_settings
from app.core.database import Database
from app.core.service import KnowledgeBrainService


async def main() -> None:
    parser = argparse.ArgumentParser(description="Run polite Task 1 sitemap ingestion.")
    parser.add_argument("--mode", choices=["incremental", "full"], default="incremental")
    parser.add_argument("--max-pages", type=int, default=20, help="Limit pages (omit or 0 for all)")
    parser.add_argument("--no-vision", action="store_true", help="Skip Claude Vision calls")
    parser.add_argument("--tenant", default=None)
    parser.add_argument("--db", default=None, help="Override SQLite DB path")
    args = parser.parse_args()

    settings = get_settings()
    tenant_id = args.tenant or settings.default_tenant_id
    db = Database(args.db or settings.db_file)
    await db.init()
    await db.ensure_tenant(
        tenant_id=tenant_id,
        name=settings.default_tenant_name,
        sitemap_url=settings.default_sitemap_url,
        article_url_prefix=settings.default_article_prefix,
        brand_voice="Clear, helpful, accurate, and grounded in product documentation.",
    )
    svc = KnowledgeBrainService(db, settings)
    max_pages = None if args.max_pages == 0 else args.max_pages
    result = await svc.crawler.run_ingestion(
        tenant_id=tenant_id,
        mode=args.mode,
        max_pages=max_pages,
        run_vision=not args.no_vision,
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
