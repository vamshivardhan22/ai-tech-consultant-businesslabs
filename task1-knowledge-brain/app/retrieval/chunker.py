"""Heading-aware document chunker preserving table headers and screenshot descriptions."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ImageMetaForChunk:
    """Screenshot metadata linked into matching text chunks."""

    image_url: str
    alt_text: str
    vision_caption: str
    ui_elements: list[str] = field(default_factory=list)
    uncertainty_note: str = ""


@dataclass(frozen=True)
class DocumentChunk:
    """Single searchable unit with provenance and image references."""

    chunk_id: str
    article_url: str
    article_title: str
    category: str
    folder: str
    section_heading: str
    chunk_index: int
    content: str
    image_refs: list[dict[str, str]] = field(default_factory=list)


_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+)$", re.MULTILINE)
_IMAGE_MARKER_RE = re.compile(r"\[IMAGE #(\d+)[^\]]*\]\(([^)]+)\)")


def chunk_article(
    *,
    tenant_id: str,
    article_url: str,
    article_title: str,
    category: str,
    folder: str,
    body_markdown: str,
    images: list[ImageMetaForChunk],
    max_chars: int = 1600,
    overlap_chars: int = 200,
) -> list[DocumentChunk]:
    """Split markdown by heading boundaries while keeping tables & screenshot context intact."""
    image_by_url = {img.image_url: img for img in images}
    sections = _split_by_headings(body_markdown, default_heading=article_title)

    raw_chunks: list[tuple[str, str]] = []
    for heading, section_body in sections:
        enriched = _inject_image_captions(section_body, image_by_url)
        if len(enriched) <= max_chars:
            if enriched.strip():
                raw_chunks.append((heading, enriched.strip()))
        else:
            for sub in _split_long_section(enriched, max_chars=max_chars, overlap=overlap_chars):
                if sub.strip():
                    raw_chunks.append((heading, sub.strip()))

    if not raw_chunks and body_markdown.strip():
        raw_chunks.append((article_title, body_markdown.strip()[:max_chars]))

    chunks: list[DocumentChunk] = []
    for idx, (heading, text) in enumerate(raw_chunks):
        matched_imgs: list[dict[str, str]] = []
        seen_urls: set[str] = set()
        for _num, img_url in _IMAGE_MARKER_RE.findall(text):
            if img_url in seen_urls:
                continue
            seen_urls.add(img_url)
            meta = image_by_url.get(img_url)
            matched_imgs.append(
                {
                    "image_url": img_url,
                    "alt_text": meta.alt_text if meta else "",
                    "vision_caption": meta.vision_caption if meta else "",
                    "uncertainty_note": meta.uncertainty_note if meta else "",
                }
            )

        prefix = f"Article: {article_title}"
        if category or folder:
            prefix += f" ({' > '.join(p for p in [category, folder] if p)})"
        if heading and heading != article_title:
            prefix += f"\nSection: {heading}"

        full_text = f"{prefix}\n\n{text}"
        cid = hashlib.sha256(f"{tenant_id}|{article_url}|{idx}".encode()).hexdigest()[:24]
        chunks.append(
            DocumentChunk(
                chunk_id=cid,
                article_url=article_url,
                article_title=article_title,
                category=category,
                folder=folder,
                section_heading=heading,
                chunk_index=idx,
                content=full_text,
                image_refs=matched_imgs,
            )
        )
    return chunks


def _split_by_headings(md: str, default_heading: str) -> list[tuple[str, str]]:
    """Split markdown into (heading, content) pairs."""
    matches = list(_HEADING_RE.finditer(md))
    if not matches:
        return [(default_heading, md)]

    sections: list[tuple[str, str]] = []
    if matches[0].start() > 0:
        intro = md[: matches[0].start()].strip()
        if intro:
            sections.append((default_heading, intro))

    for i, m in enumerate(matches):
        heading = m.group(2).strip()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(md)
        body = md[start:end].strip()
        if body:
            sections.append((heading, body))
    return sections


def _inject_image_captions(text: str, image_by_url: dict[str, ImageMetaForChunk]) -> str:
    """Append extracted Claude Vision caption and UI labels inline beside image anchors."""
    def repl(match: re.Match[str]) -> str:
        full = match.group(0)
        url = match.group(2)
        meta = image_by_url.get(url)
        if not meta:
            return full
        parts: list[str] = [full]
        if meta.vision_caption:
            parts.append(f"Screenshot shows: {meta.vision_caption}")
        if meta.ui_elements:
            parts.append(f"Visible UI labels: {', '.join(meta.ui_elements)}")
        if meta.uncertainty_note:
            parts.append(f"Screenshot note: {meta.uncertainty_note}")
        return "\n".join(parts)

    return _IMAGE_MARKER_RE.sub(repl, text)


def _split_long_section(text: str, *, max_chars: int, overlap: int) -> list[str]:
    """Split oversized section on paragraph boundaries, keeping markdown table headers."""
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    out: list[str] = []
    current: list[str] = []
    current_len = 0

    for para in paragraphs:
        if len(para) > max_chars and para.startswith("|") and "\n| ---" in para:
            # Keep table header attached across splits
            lines = para.splitlines()
            header = "\n".join(lines[:2])
            rows = lines[2:]
            buf = [header]
            buf_len = len(header)
            for row in rows:
                if buf_len + len(row) + 1 > max_chars and len(buf) > 1:
                    out.append("\n".join(buf))
                    buf = [header, row]
                    buf_len = len(header) + len(row) + 1
                else:
                    buf.append(row)
                    buf_len += len(row) + 1
            if len(buf) > 1:
                out.append("\n".join(buf))
            continue

        if current_len + len(para) + 2 > max_chars and current:
            joined = "\n\n".join(current)
            out.append(joined)
            tail = joined[-overlap:] if overlap > 0 else ""
            current = [tail, para] if tail else [para]
            current_len = sum(len(x) for x in current) + 2
        else:
            current.append(para)
            current_len += len(para) + 2

    if current:
        out.append("\n\n".join(current))
    return out
