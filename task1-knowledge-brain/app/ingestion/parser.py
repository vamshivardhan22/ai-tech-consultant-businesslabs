"""HTML article parser extracting clean markdown, hierarchy, and screenshot context."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag


@dataclass(frozen=True)
class ExtractedImage:
    """Image found inside an article body with surrounding context."""

    image_url: str
    alt_text: str
    nearby_text: str
    position_index: int


@dataclass
class ParsedArticle:
    """Normalized article extracted from HTML."""

    url: str
    article_id: str
    title: str
    category: str
    folder: str
    body_markdown: str
    raw_html_hash: str
    images: list[ExtractedImage] = field(default_factory=list)


_ARTICLE_ID_RE = re.compile(r"/articles/(\d+)")
_WHITESPACE_RE = re.compile(r"[ \t]+")


def extract_article_id(url: str) -> str:
    """Extract numeric Freshdesk article ID or fallback slug."""
    match = _ARTICLE_ID_RE.search(url)
    if match:
        return match.group(1)
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]


def parse_article_html(html: str, url: str) -> ParsedArticle:
    """Parse Freshdesk / generic help-center HTML into normalized structured content."""
    soup = BeautifulSoup(html, "html.parser")

    for junk in soup.select("script, style, noscript, nav, footer, header, .related-articles"):
        junk.decompose()

    category, folder, bc_title = _extract_breadcrumb(soup)
    title = _extract_title(soup) or bc_title or url

    body_el = (
        soup.select_one("article#article-body")
        or soup.select_one("article.article-body")
        or soup.select_one(".article-body")
        or soup.select_one("main")
        or soup.body
    )

    images: list[ExtractedImage] = []
    if body_el is None:
        body_md = ""
    else:
        body_md, images = _convert_body_to_markdown(body_el, base_url=url)

    content_hash = hashlib.sha256(
        f"{title}\n{category}\n{folder}\n{body_md}".encode()
    ).hexdigest()

    return ParsedArticle(
        url=url,
        article_id=extract_article_id(url),
        title=title.strip(),
        category=category.strip(),
        folder=folder.strip(),
        body_markdown=body_md.strip(),
        raw_html_hash=content_hash,
        images=images,
    )


def _extract_breadcrumb(soup: BeautifulSoup) -> tuple[str, str, str]:
    """Extract (category, folder, title) from Freshdesk breadcrumbs."""
    crumbs: list[str] = []
    for selector in (".breadcrumb a", "nav.breadcrumb a", ".c-breadcrumb a", "ol.breadcrumb li"):
        els = soup.select(selector)
        if els:
            crumbs = [el.get_text(" ", strip=True) for el in els if el.get_text(strip=True)]
            break
    # Freshdesk pattern: ['Solution home', 'Section: ...', 'Folder', 'Article Title']
    filtered = [c for c in crumbs if c.lower() not in {"solution home", "home", "solutions"}]
    category = filtered[0] if len(filtered) >= 1 else ""
    folder = filtered[1] if len(filtered) >= 2 else ""
    title = filtered[2] if len(filtered) >= 3 else ""
    return category, folder, title


def _extract_title(soup: BeautifulSoup) -> str:
    """Extract primary heading or document title."""
    for sel in ("h1.heading", "h1.article-title", "main h1", "h1"):
        el = soup.select_one(sel)
        if el and el.get_text(strip=True):
            return el.get_text(" ", strip=True)
    if soup.title and soup.title.string:
        return soup.title.string.split("|")[0].strip()
    return ""


def _clean_text(text: str) -> str:
    """Collapse internal horizontal whitespace while keeping readability."""
    return _WHITESPACE_RE.sub(" ", text).strip()


def _table_to_markdown(table: Tag) -> str:
    """Convert an HTML table into markdown while preserving header row."""
    rows = table.find_all("tr")
    if not rows:
        return ""
    md_rows: list[list[str]] = []
    for row in rows:
        cells = [_clean_text(c.get_text(" ", strip=True)).replace("|", "\\|") for c in row.find_all(["th", "td"])]
        if any(cells):
            md_rows.append(cells)
    if not md_rows:
        return ""
    col_count = max(len(r) for r in md_rows)
    padded = [r + [""] * (col_count - len(r)) for r in md_rows]
    header = "| " + " | ".join(padded[0]) + " |"
    sep = "| " + " | ".join(["---"] * col_count) + " |"
    body = ["| " + " | ".join(r) + " |" for r in padded[1:]]
    return "\n".join([header, sep, *body])


def _get_nearby_text(img: Tag, collected_lines: list[str]) -> str:
    """Capture text context around an image for vision grounding."""
    snippets: list[str] = []
    if collected_lines:
        tail = " ".join(line for line in collected_lines[-3:] if not line.startswith("[IMAGE"))
        if tail:
            snippets.append(tail[-300:])
    parent = img.parent
    if parent:
        nxt = parent.find_next_sibling(["p", "li", "h2", "h3", "h4", "div"])
        if nxt:
            txt = _clean_text(nxt.get_text(" ", strip=True))
            if txt:
                snippets.append(txt[:250])
    return " | ".join(snippets)[:500]


def _convert_body_to_markdown(body_el: Tag, *, base_url: str) -> tuple[str, list[ExtractedImage]]:
    """Walk block elements in order, preserving headings, lists, tables, and image anchors."""
    lines: list[str] = []
    images: list[ExtractedImage] = []
    seen_img_urls: set[str] = set()

    def handle_images_in(node: Tag) -> None:
        for img in node.find_all("img"):
            raw_src = img.get("src") or img.get("data-src") or ""
            raw_src = str(raw_src).strip()
            if not raw_src or raw_src.startswith("data:image/svg"):
                continue
            abs_url = urljoin(base_url, raw_src)
            if abs_url in seen_img_urls:
                continue
            seen_img_urls.add(abs_url)
            alt = _clean_text(str(img.get("alt") or img.get("title") or ""))
            idx = len(images) + 1
            nearby = _get_nearby_text(img, lines)
            images.append(
                ExtractedImage(
                    image_url=abs_url,
                    alt_text=alt,
                    nearby_text=nearby,
                    position_index=idx,
                )
            )
            label = f" — {alt}" if alt else ""
            lines.append(f"[IMAGE #{idx}{label}]({abs_url})")

    block_tags = {"h1", "h2", "h3", "h4", "h5", "h6", "p", "ul", "ol", "table", "pre", "blockquote"}

    def walk(node: Tag) -> None:
        for child in node.children:
            if not isinstance(child, Tag):
                continue
            name = child.name.lower()
            if name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
                level = min(int(name[1]), 4)
                txt = _clean_text(child.get_text(" ", strip=True))
                if txt:
                    lines.append(f"\n{'#' * level} {txt}")
                handle_images_in(child)
            elif name == "table":
                tbl = _table_to_markdown(child)
                if tbl:
                    lines.append(f"\n{tbl}\n")
                handle_images_in(child)
            elif name in {"ul", "ol"}:
                for i, li in enumerate(child.find_all("li", recursive=False), start=1):
                    txt = _clean_text(li.get_text(" ", strip=True))
                    prefix = f"{i}." if name == "ol" else "-"
                    if txt:
                        lines.append(f"{prefix} {txt}")
                    handle_images_in(li)
            elif name == "pre":
                code = child.get_text("\n", strip=True)
                if code:
                    lines.append(f"\n```\n{code}\n```\n")
            elif name == "blockquote":
                txt = _clean_text(child.get_text(" ", strip=True))
                if txt:
                    lines.append(f"> {txt}")
                handle_images_in(child)
            elif name == "img":
                handle_images_in(node)
            elif name == "p":
                txt = _clean_text(child.get_text(" ", strip=True))
                if txt:
                    lines.append(txt)
                handle_images_in(child)
            else:
                # Container (div/section): recurse if it holds nested blocks, else emit text + images
                has_nested_blocks = child.find(list(block_tags)) is not None
                if has_nested_blocks:
                    walk(child)
                else:
                    txt = _clean_text(child.get_text(" ", strip=True))
                    if txt:
                        lines.append(txt)
                    handle_images_in(child)

    walk(body_el)

    # Deduplicate consecutive identical blank lines
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned, images
