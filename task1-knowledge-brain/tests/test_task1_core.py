"""Unit and integration tests for Task 1: Knowledge Brain."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.database import Database
from app.core.schemas import EscalationResolveRequest, QueryRequest
from app.core.service import KnowledgeBrainService
from app.ingestion.parser import parse_article_html
from app.ingestion.sitemap import parse_sitemap_xml
from app.main import create_app
from app.retrieval.chunker import ImageMetaForChunk, chunk_article

SAMPLE_SITEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://support.example.com/support/solutions</loc></url>
  <url><loc>https://support.example.com/support/solutions/articles/101-logo-setup</loc><lastmod>2026-12-01T00:00:00Z</lastmod></url>
  <url><loc>https://support.example.com/support/solutions/articles/101-logo-setup#top</loc><lastmod>2026-12-01T00:00:00Z</lastmod></url>
  <url><loc>https://support.example.com/support/solutions/articles/102-stripe-keys</loc><lastmod>2026-12-02T00:00:00Z</lastmod></url>
</urlset>
"""

SAMPLE_ARTICLE_101 = """
<html>
<head><title>Upload Website Logo | Example Docs</title></head>
<body>
  <nav>Ignore Navigation</nav>
  <ol class="breadcrumb">
    <li><a href="/support/solutions">Solution home</a></li>
    <li><a href="/support/solutions/1">Design &amp; Branding</a></li>
    <li><a href="/support/solutions/folders/2">Header Settings</a></li>
    <li><a href="/support/solutions/articles/101-logo-setup">Upload Website Logo</a></li>
  </ol>
  <h1 class="heading">Upload Website Logo</h1>
  <article id="article-body" class="article-body">
    <p>Follow these steps to update your site logo cleanly.</p>
    <h2>Step 1: Open Design Settings</h2>
    <p>Navigate to Settings and click Design Settings.</p>
    <img src="https://cdn.example.com/img/logo-upload.png" alt="Design Settings Upload Button" />
    <h2>Supported Formats</h2>
    <table>
      <tr><th>Format</th><th>Max Size</th></tr>
      <tr><td>PNG</td><td>2 MB</td></tr>
      <tr><td>SVG</td><td>500 KB</td></tr>
    </table>
  </article>
</body>
</html>
"""

SAMPLE_ARTICLE_102 = """
<html>
<body>
  <ol class="breadcrumb">
    <li><a href="/support/solutions">Solution home</a></li>
    <li><a href="/support/solutions/3">Finance</a></li>
    <li><a href="/support/solutions/folders/4">Payment Gateways</a></li>
  </ol>
  <h1 class="heading">Configure Stripe Keys</h1>
  <article id="article-body">
    <p>Enter your publishable and secret keys under Payment Gateways.</p>
  </article>
</body>
</html>
"""


def test_parse_sitemap_dedup_and_filter() -> None:
    entries, children = parse_sitemap_xml(SAMPLE_SITEMAP)
    assert children == []
    assert [e.url for e in entries] == [
        "https://support.example.com/support/solutions/articles/101-logo-setup",
        "https://support.example.com/support/solutions/articles/102-stripe-keys",
    ]


def test_parse_article_html_and_chunker() -> None:
    parsed = parse_article_html(
        SAMPLE_ARTICLE_101,
        "https://support.example.com/support/solutions/articles/101-logo-setup",
    )
    assert parsed.article_id == "101"
    assert parsed.category == "Design & Branding"
    assert parsed.folder == "Header Settings"
    assert parsed.title == "Upload Website Logo"
    assert len(parsed.images) == 1
    assert "Upload Button" in parsed.images[0].alt_text
    assert "| Format | Max Size |" in parsed.body_markdown

    chunks = chunk_article(
        tenant_id="test",
        article_url=parsed.url,
        article_title=parsed.title,
        category=parsed.category,
        folder=parsed.folder,
        body_markdown=parsed.body_markdown,
        images=[
            ImageMetaForChunk(
                image_url=parsed.images[0].image_url,
                alt_text=parsed.images[0].alt_text,
                vision_caption="Admin sidebar showing Settings > Design Settings > General > Upload Logo.",
                ui_elements=["Design Settings", "Upload Logo"],
            )
        ],
    )
    assert len(chunks) >= 2
    assert any("Upload Logo" in c.content and len(c.image_refs) == 1 for c in chunks)


@pytest.mark.asyncio
async def test_crawler_incremental_removal_and_rollback(tmp_path: Path) -> None:
    db_file = tmp_path / "kb.db"
    settings = Settings(
        task1_db_path=str(db_file),
        crawl_delay_seconds=0.0,
        crawl_max_retries=2,
        anthropic_api_key="",
    )
    db = Database(db_file)
    await db.init()
    await db.ensure_tenant(
        tenant_id="demo",
        name="Demo",
        sitemap_url="https://support.example.com/support/sitemap.xml",
        article_url_prefix="/support/solutions/articles/",
        brand_voice="Clear",
    )
    svc = KnowledgeBrainService(db, settings)

    sitemap_state = {"xml": SAMPLE_SITEMAP}

    def handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if u.endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        if u.endswith("/sitemap.xml"):
            return httpx.Response(200, text=sitemap_state["xml"])
        if "101-logo-setup" in u:
            return httpx.Response(200, text=SAMPLE_ARTICLE_101)
        if "102-stripe-keys" in u:
            return httpx.Response(200, text=SAMPLE_ARTICLE_102)
        return httpx.Response(404, text="Not found")

    transport = httpx.MockTransport(handler)
    run1 = await svc.crawler.run_ingestion(
        tenant_id="demo", mode="incremental", run_vision=False, transport=transport
    )
    assert run1["status"] == "completed"
    assert run1["pages_added"] == 2
    assert run1["pages_failed"] == 0

    # Incremental second run with unchanged sitemap -> 0 added/updated
    run2 = await svc.crawler.run_ingestion(
        tenant_id="demo", mode="incremental", run_vision=False, transport=transport
    )
    assert run2["pages_added"] == 0
    assert run2["pages_updated"] == 0
    assert run2["pages_unchanged"] == 2

    # Verify search finds Stripe article
    hits = await svc.retriever.search(tenant_id="demo", query="Configure Stripe publishable keys")
    assert any("102-stripe-keys" in h.article_url for h in hits)

    # Remove article 102 from sitemap -> must be deactivated and stop appearing
    sitemap_state["xml"] = """<?xml version="1.0" encoding="UTF-8"?>
    <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <url><loc>https://support.example.com/support/solutions/articles/101-logo-setup</loc><lastmod>2026-12-01T00:00:00Z</lastmod></url>
    </urlset>"""
    run3 = await svc.crawler.run_ingestion(
        tenant_id="demo", mode="incremental", run_vision=False, transport=transport
    )
    assert run3["pages_removed"] == 1
    hits_after = await svc.retriever.search(tenant_id="demo", query="Configure Stripe publishable keys")
    assert all("102-stripe-keys" not in h.article_url for h in hits_after)

    # Test rollback on run1
    rb = await svc.crawler.rollback_run("demo", run1["run_id"])
    assert rb["affected_urls"] == 2


@pytest.mark.asyncio
async def test_abstention_escalation_and_expert_memory_loop(tmp_path: Path) -> None:
    db_file = tmp_path / "kb_esc.db"
    settings = Settings(task1_db_path=str(db_file), anthropic_api_key="")
    db = Database(db_file)
    await db.init()
    await db.ensure_tenant(
        tenant_id="demo",
        name="Demo",
        sitemap_url="https://support.example.com/support/sitemap.xml",
        article_url_prefix="/support/solutions/articles/",
        brand_voice="Clear",
    )
    svc = KnowledgeBrainService(db, settings)

    # Empty KB -> insufficient_evidence + auto escalation
    resp = await svc.answer_question(
        QueryRequest(tenant_id="demo", question="What is the custom SLA response time for enterprise?")
    )
    assert resp.status == "insufficient_evidence"
    assert resp.needs_human is True
    assert resp.escalation_id is not None

    # Resolve escalation -> flows into memory immediately
    resolved = await svc.resolve_escalation(
        resp.escalation_id,
        EscalationResolveRequest(
            expert_answer="Enterprise SLA guarantees a 2-hour response time via priority support.",
            expert_sources=["Internal SLA Policy v2"],
            resolved_by="senior_consultant",
            promote_to_memory=True,
        ),
    )
    assert resolved.status == "resolved"

    hits = await svc.retriever.search(tenant_id="demo", query="enterprise SLA response time")
    assert len(hits) == 1
    assert hits[0].source_type == "expert_knowledge"
    assert "2-hour response time" in hits[0].content

    # Deactivate expert memory -> stops appearing
    await svc.deactivate_expert_knowledge(resp.escalation_id)
    hits_after = await svc.retriever.search(tenant_id="demo", query="enterprise SLA response time")
    assert hits_after == []


def test_fastapi_endpoints_smoke(tmp_path: Path) -> None:
    settings = Settings(task1_db_path=str(tmp_path / "api.db"), anthropic_api_key="")
    app = create_app(settings)
    with TestClient(app) as client:
        r = client.get("/health")
        assert r.status_code == 200
        body: dict[str, Any] = r.json()
        assert body["status"] == "ok"
        assert body["service"] == "knowledge-brain"

        t = client.post(
            "/v1/tenants",
            json={
                "tenant_id": "acme_saas",
                "name": "Acme SaaS",
                "sitemap_url": "https://acme.example.com/sitemap.xml",
            },
        )
        assert t.status_code == 200
        assert t.json()["tenant_id"] == "acme_saas"

        q = client.post(
            "/v1/query",
            json={"tenant_id": "acme_saas", "question": "How do I reset API keys?"},
        )
        assert q.status_code == 200
        assert q.json()["status"] == "insufficient_evidence"
        assert q.json()["needs_human"] is True
