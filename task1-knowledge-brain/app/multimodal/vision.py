"""Claude Vision screenshot analyzer with hash caching and uncertainty tracking."""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass, field
from typing import Any, Literal

import anthropic
import httpx
import structlog
from anthropic.types import (
    ImageBlockParam,
    MessageParam,
    TextBlockParam,
    ToolChoiceToolParam,
    ToolParam,
)

from app.core.config import Settings
from app.ingestion.parser import ExtractedImage

logger = structlog.get_logger(__name__)

MediaType = Literal["image/jpeg", "image/png", "image/gif", "image/webp"]

_SUPPORTED_MIME: dict[str, MediaType] = {
    "image/png": "image/png",
    "image/jpeg": "image/jpeg",
    "image/jpg": "image/jpeg",
    "image/webp": "image/webp",
    "image/gif": "image/gif",
}


@dataclass(frozen=True)
class VisionResult:
    """Structured screenshot analysis returned by Claude Vision."""

    image_hash: str
    vision_caption: str
    ui_elements: list[str] = field(default_factory=list)
    uncertainty_note: str = ""
    vision_model: str = ""
    cost_usd: float = 0.0


_VISION_TOOL: ToolParam = {
    "name": "record_screenshot_analysis",
    "description": "Record structured UI elements and factual description visible in a help-center screenshot.",
    "input_schema": {
        "type": "object",
        "properties": {
            "vision_caption": {
                "type": "string",
                "description": "Concise factual summary of what the screenshot shows and what setting/action it illustrates.",
            },
            "ui_elements": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Exact menu paths, tab names, field labels, toggles, or button names clearly readable in the image.",
            },
            "uncertainty_note": {
                "type": "string",
                "description": "Empty string if clear; otherwise describe any blurry, cropped, or unreadable parts without guessing.",
            },
        },
        "required": ["vision_caption", "ui_elements", "uncertainty_note"],
    },
}


class ScreenshotAnalyzer:
    """Downloads article screenshots and analyzes them with Claude Vision."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client = (
            anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
            if settings.anthropic_api_key
            else None
        )

    async def analyze(
        self,
        *,
        image: ExtractedImage,
        article_title: str,
        model: str | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> VisionResult:
        """Analyze a screenshot, or return a safe metadata fallback if offline/unconfigured."""
        model_id = model or self.settings.claude_fast_model
        if self._client is None:
            fallback_caption = image.alt_text or f"Screenshot in '{article_title}'"
            return VisionResult(
                image_hash="",
                vision_caption=fallback_caption,
                ui_elements=[],
                uncertainty_note="Vision analysis skipped: ANTHROPIC_API_KEY not configured.",
                vision_model="metadata-fallback",
                cost_usd=0.0,
            )

        raw_bytes, media_type, fetch_err = await self._fetch_image(image.image_url, http_client)
        if fetch_err or raw_bytes is None or media_type is None:
            return VisionResult(
                image_hash="",
                vision_caption=image.alt_text or "",
                ui_elements=[],
                uncertainty_note=fetch_err or "Image could not be retrieved.",
                vision_model="fetch-failed",
                cost_usd=0.0,
            )

        image_hash = hashlib.sha256(raw_bytes).hexdigest()
        b64 = base64.standard_b64encode(raw_bytes).decode("ascii")

        prompt = (
            f"Analyze this help-center screenshot from the article '{article_title}'.\n"
            f"Existing alt text: {image.alt_text or '(none)'}\n"
            f"Nearby article text: {image.nearby_text or '(none)'}\n\n"
            "Extract ONLY clearly visible UI labels, navigation paths, buttons, toggles, or settings. "
            "If any label or text is blurry, cropped, or ambiguous, record that in uncertainty_note "
            "instead of inventing details. Call record_screenshot_analysis."
        )

        try:
            tool_choice: ToolChoiceToolParam = {"type": "tool", "name": "record_screenshot_analysis"}
            img_block: ImageBlockParam = {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": media_type,
                    "data": b64,
                },
            }
            txt_block: TextBlockParam = {"type": "text", "text": prompt}
            msg: MessageParam = {"role": "user", "content": [img_block, txt_block]}
            resp = await self._client.messages.create(
                model=model_id,
                max_tokens=500,
                temperature=0.0,
                tools=[_VISION_TOOL],
                tool_choice=tool_choice,
                messages=[msg],
            )
            payload = _extract_tool_input(resp)
            cost = _estimate_claude_cost(
                model_id,
                getattr(resp.usage, "input_tokens", 0),
                getattr(resp.usage, "output_tokens", 0),
            )
            return VisionResult(
                image_hash=image_hash,
                vision_caption=str(payload.get("vision_caption") or image.alt_text or ""),
                ui_elements=[str(x) for x in payload.get("ui_elements", [])],
                uncertainty_note=str(payload.get("uncertainty_note") or ""),
                vision_model=model_id,
                cost_usd=cost,
            )
        except (anthropic.APIError, httpx.HTTPError, ValueError, RuntimeError) as exc:
            logger.warning("vision_analysis_failed", url=image.image_url, error=str(exc))
            return VisionResult(
                image_hash=image_hash,
                vision_caption=image.alt_text or "",
                ui_elements=[],
                uncertainty_note=f"Vision API error: {exc}",
                vision_model=model_id,
                cost_usd=0.0,
            )

    async def _fetch_image(
        self, url: str, existing_client: httpx.AsyncClient | None
    ) -> tuple[bytes | None, MediaType | None, str | None]:
        """Download image bytes safely with size cap (5 MB) and MIME check."""
        try:
            if existing_client is not None:
                resp = await existing_client.get(url)
            else:
                async with httpx.AsyncClient(
                    timeout=15.0,
                    follow_redirects=True,
                    headers={"User-Agent": self.settings.crawl_user_agent},
                ) as client:
                    resp = await client.get(url)
            if resp.status_code != 200:
                return None, None, f"HTTP {resp.status_code} fetching image"
            ct = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
            media_type = _SUPPORTED_MIME.get(ct)
            if not media_type:
                # Infer from extension if CDN omits MIME
                low = url.lower().split("?")[0]
                if low.endswith(".png"):
                    media_type = "image/png"
                elif low.endswith((".jpg", ".jpeg")):
                    media_type = "image/jpeg"
                elif low.endswith(".webp"):
                    media_type = "image/webp"
                else:
                    return None, None, f"Unsupported image content-type: {ct or 'unknown'}"
            if len(resp.content) > 5 * 1024 * 1024:
                return None, None, "Image exceeds 5 MB limit"
            return resp.content, media_type, None
        except httpx.HTTPError as exc:
            return None, None, f"Image fetch error: {exc}"


def _extract_tool_input(resp: Any) -> dict[str, Any]:
    """Extract first tool_use input dict from Anthropic response."""
    for block in getattr(resp, "content", []):
        if getattr(block, "type", None) == "tool_use":
            data = getattr(block, "input", None)
            if isinstance(data, dict):
                return data
    return {}


def _estimate_claude_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    """Estimate USD cost using published Anthropic per-1M token rates."""
    m = model.lower()
    if "haiku" in m:
        in_rate, out_rate = 1.00, 5.00
    elif "opus" in m:
        in_rate, out_rate = 15.00, 75.00
    else:
        # Sonnet default
        in_rate, out_rate = 3.00, 15.00
    return round((input_tokens * in_rate + output_tokens * out_rate) / 1_000_000, 6)
