"""Sitemap XML parsing, robots.txt compliance, and diff computation."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.parse import urlparse, urlunparse
from urllib.robotparser import RobotFileParser

import httpx


@dataclass(frozen=True)
class SitemapEntry:
    """Single URL entry parsed from a sitemap."""

    url: str
    lastmod: str | None = None
    url_type: str = "article"


@dataclass(frozen=True)
class SitemapDiff:
    """Comparison between live sitemap and persisted crawl manifest."""

    added: list[SitemapEntry]
    updated: list[SitemapEntry]
    unchanged: list[SitemapEntry]
    removed_urls: list[str]
    total_live: int


def normalize_url(raw_url: str) -> str:
    """Strip fragments and normalize scheme/host casing for deduplication."""
    parsed = urlparse(raw_url.strip())
    clean = parsed._replace(
        scheme=parsed.scheme.lower(),
        netloc=parsed.netloc.lower(),
        fragment="",
    )
    url = urlunparse(clean)
    return url.rstrip("/") if clean.path != "/" else url


def classify_url(url: str, article_prefix: str) -> str:
    """Classify a help center URL into article, folder, category, or other."""
    path = urlparse(url).path
    if article_prefix in path:
        return "article"
    if "/support/solutions/folders/" in path:
        return "folder"
    if "/support/solutions/" in path:
        return "category"
    return "other"


def parse_sitemap_xml(
    xml_text: str,
    *,
    article_prefix: str = "/support/solutions/articles/",
    articles_only: bool = True,
) -> tuple[list[SitemapEntry], list[str]]:
    """Parse sitemap <urlset> or <sitemapindex>.

    Returns:
        (entries, child_sitemap_urls)
    """
    root = ET.fromstring(xml_text.strip())
    tag = root.tag.lower()
    entries: list[SitemapEntry] = []
    child_sitemaps: list[str] = []
    seen: set[str] = set()

    if tag.endswith("sitemapindex"):
        for node in root:
            if not node.tag.lower().endswith("sitemap"):
                continue
            loc = _find_child_text(node, "loc")
            if loc:
                child_sitemaps.append(loc.strip())
        return entries, child_sitemaps

    for node in root:
        if not node.tag.lower().endswith("url"):
            continue
        loc = _find_child_text(node, "loc")
        if not loc:
            continue
        parsed = urlparse(loc.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            continue
        norm = normalize_url(loc)
        if norm in seen:
            continue
        seen.add(norm)
        url_type = classify_url(norm, article_prefix)
        if articles_only and url_type != "article":
            continue
        lastmod = _find_child_text(node, "lastmod")
        entries.append(
            SitemapEntry(
                url=norm,
                lastmod=lastmod.strip() if lastmod else None,
                url_type=url_type,
            )
        )
    return entries, child_sitemaps


def _find_child_text(parent: ET.Element, local_name: str) -> str | None:
    """Return text of child element matching local XML tag name (namespace-agnostic)."""
    for child in parent:
        if child.tag.split("}")[-1].lower() == local_name:
            return child.text
    return None


async def fetch_all_sitemap_entries(
    client: httpx.AsyncClient,
    sitemap_url: str,
    *,
    article_prefix: str = "/support/solutions/articles/",
    articles_only: bool = True,
) -> list[SitemapEntry]:
    """Fetch a sitemap (or sitemapindex) and return deduplicated SitemapEntry items."""
    resp = await client.get(sitemap_url)
    resp.raise_for_status()
    entries, child_sitemaps = parse_sitemap_xml(
        resp.text,
        article_prefix=article_prefix,
        articles_only=articles_only,
    )
    if not child_sitemaps:
        return entries

    seen: set[str] = {e.url for e in entries}
    all_entries = list(entries)
    for child_url in child_sitemaps:
        child_resp = await client.get(child_url)
        child_resp.raise_for_status()
        sub_entries, _ = parse_sitemap_xml(
            child_resp.text,
            article_prefix=article_prefix,
            articles_only=articles_only,
        )
        for entry in sub_entries:
            if entry.url not in seen:
                seen.add(entry.url)
                all_entries.append(entry)
    return all_entries


async def load_robots_parser(
    client: httpx.AsyncClient,
    base_url: str,
) -> RobotFileParser:
    """Fetch and parse robots.txt for the target origin (permissive if absent)."""
    parsed = urlparse(base_url)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    rp = RobotFileParser()
    rp.set_url(robots_url)
    try:
        resp = await client.get(robots_url)
        if resp.status_code == 200:
            rp.parse(resp.text.splitlines())
        else:
            rp.parse([])
    except httpx.HTTPError:
        rp.parse([])
    return rp


def compute_sitemap_diff(
    live_entries: list[SitemapEntry],
    existing_manifest: dict[str, dict[str, str | int | None]],
    *,
    mode: str = "incremental",
) -> SitemapDiff:
    """Compare live sitemap URLs against saved crawl_manifest rows."""
    live_map = {e.url: e for e in live_entries}
    added: list[SitemapEntry] = []
    updated: list[SitemapEntry] = []
    unchanged: list[SitemapEntry] = []

    for url, entry in live_map.items():
        prev = existing_manifest.get(url)
        if prev is None:
            added.append(entry)
        elif mode == "full":
            updated.append(entry)
        elif prev.get("active") == 0 or prev.get("status") != "parsed":
            # Previously removed/re-added or incomplete previous attempt -> reprocess
            updated.append(entry)
        elif entry.lastmod and prev.get("lastmod") and entry.lastmod != prev.get("lastmod"):
            updated.append(entry)
        else:
            unchanged.append(entry)

    removed_urls = [
        url
        for url, prev in existing_manifest.items()
        if url not in live_map and prev.get("active", 1) == 1
    ]

    return SitemapDiff(
        added=added,
        updated=updated,
        unchanged=unchanged,
        removed_urls=removed_urls,
        total_live=len(live_entries),
    )
