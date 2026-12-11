"""Async HTTP client calling Task 1 Knowledge Brain API (strict API boundary)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx


@dataclass
class KBFeasibilityResponse:
    """Result from querying Task 1 for an existing product capability."""

    available: bool
    status: str
    answer: str
    confidence: float
    cited_urls: list[str] = field(default_factory=list)
    error: str | None = None


class Task1KnowledgeClient:
    """Calls Task 1 over HTTP REST with retries and clean degradation."""

    def __init__(self, base_url: str, timeout_seconds: float = 12.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout_seconds

    async def health(self) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                r = await client.get(f"{self.base_url}/health")
                return {"ok": r.status_code == 200, "status_code": r.status_code}
        except httpx.HTTPError as exc:
            return {"ok": False, "error": str(exc)}

    async def check_capability(
        self,
        *,
        tenant_id: str,
        requirement_title: str,
        requirement_description: str,
        request_id: str = "",
    ) -> KBFeasibilityResponse:
        question = (
            f"Does the product already have built-in settings or features to support: "
            f"{requirement_title}? Details: {requirement_description}. "
            "Include exact settings, configuration steps, and any documented limitations."
        )
        for attempt in range(2):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    resp = await client.post(
                        f"{self.base_url}/v1/query",
                        headers={
                            "X-Tenant-ID": tenant_id,
                            **({"X-Request-ID": request_id} if request_id else {}),
                        },
                        json={
                            "question": question,
                            "tenant_id": tenant_id,
                            "top_k": 5,
                            "include_images": False,
                            "auto_escalate": False,
                        },
                    )
                    if resp.status_code >= 500 and attempt == 0:
                        continue
                    if resp.status_code != 200:
                        return KBFeasibilityResponse(
                            available=False,
                            status="error",
                            answer="",
                            confidence=0.0,
                            error=f"Task 1 HTTP {resp.status_code}",
                        )
                    data = resp.json()
                    return KBFeasibilityResponse(
                        available=True,
                        status=str(data.get("status", "insufficient_evidence")),
                        answer=str(data.get("answer", "")),
                        confidence=float(data.get("confidence", 0.0)),
                        cited_urls=[str(s["url"]) for s in data.get("sources", []) if "url" in s],
                    )
            except httpx.HTTPError as exc:
                if attempt == 0:
                    continue
                return KBFeasibilityResponse(
                    available=False,
                    status="unavailable",
                    answer="",
                    confidence=0.0,
                    error=str(exc),
                )
        return KBFeasibilityResponse(available=False, status="unavailable", answer="", confidence=0.0)
