"""Unified LLM router: Anthropic Claude (primary) + OpenAI-compatible free fallback (Groq/OpenRouter/Ollama)."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from typing import Any

import anthropic
import httpx
from anthropic.types import MessageParam, ToolChoiceToolParam, ToolParam


@dataclass(frozen=True)
class ToolCallResult:
    """Structured JSON output plus token cost and model provenance."""

    payload: dict[str, Any]
    model_used: str
    cost_usd: float


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    """Estimate USD cost for Claude or free-tier/open models."""
    m = model.lower()
    if any(k in m for k in ("llama", "groq", ":free", "ollama", "kimi", "minimax", "nemotron", "mistral", "glm")):
        return 0.0
    if "haiku" in m:
        in_r, out_r = 1.00, 5.00
    elif "opus" in m:
        in_r, out_r = 15.00, 75.00
    else:
        in_r, out_r = 3.00, 15.00
    return round((input_tokens * in_r + output_tokens * out_r) / 1_000_000, 6)


def resolve_provider_and_model(
    *,
    requested_model: str | None,
    anthropic_key: str,
    compat_key: str,
    default_claude_model: str,
    default_compat_model: str,
) -> tuple[str, str]:
    """Select ('anthropic'|'openai_compat'|'none', model_id)."""
    if anthropic_key:
        if requested_model and not requested_model.lower().startswith("claude"):
            return "openai_compat", requested_model
        return "anthropic", requested_model or default_claude_model
    if compat_key:
        if requested_model and "claude" not in requested_model.lower():
            return "openai_compat", requested_model
        return "openai_compat", default_compat_model
    return "none", "unconfigured"


async def invoke_structured_tool(
    *,
    provider: str,
    model_id: str,
    anthropic_client: anthropic.AsyncAnthropic | None,
    compat_api_key: str,
    compat_base_url: str,
    system_prompt: str,
    user_text: str,
    tool: ToolParam,
    max_tokens: int = 2000,
    temperature: float = 0.0,
) -> ToolCallResult:
    """Invoke Claude tool_use or OpenAI-compatible function calling with identical JSON output."""
    if provider == "anthropic" and anthropic_client is not None:
        tool_choice: ToolChoiceToolParam = {"type": "tool", "name": tool["name"]}
        msg: MessageParam = {"role": "user", "content": user_text}
        resp = await anthropic_client.messages.create(
            model=model_id,
            max_tokens=max_tokens,
            temperature=temperature,
            system=system_prompt,
            tools=[tool],
            tool_choice=tool_choice,
            messages=[msg],
        )
        payload: dict[str, Any] = {}
        for block in getattr(resp, "content", []):
            if getattr(block, "type", None) == "tool_use" and isinstance(
                getattr(block, "input", None), dict
            ):
                payload = block.input
                break
        cost = estimate_cost(
            model_id,
            getattr(resp.usage, "input_tokens", 0),
            getattr(resp.usage, "output_tokens", 0),
        )
        return ToolCallResult(payload=payload, model_used=model_id, cost_usd=cost)

    if provider == "openai_compat" and compat_api_key:
        req_body: dict[str, Any] = {
            "model": model_id,
            "temperature": temperature,
            "max_tokens": max(max_tokens, 5000),
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_text},
            ],
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": tool["name"],
                        "description": tool.get("description", ""),
                        "parameters": tool["input_schema"],
                    },
                }
            ],
            "tool_choice": {"type": "function", "function": {"name": tool["name"]}},
        }
        if any(tag in model_id.lower() for tag in ("kimi", "minimax", "nemotron")):
            req_body["reasoning_effort"] = "low"
        url = f"{compat_base_url.rstrip('/')}/chat/completions"
        data: dict[str, Any] = {}
        async with httpx.AsyncClient(timeout=90.0) as client:
            for attempt in range(3):
                try:
                    http_resp = await client.post(
                        url,
                        headers={"Authorization": f"Bearer {compat_api_key}"},
                        json=req_body,
                    )
                    http_resp.raise_for_status()
                    data = http_resp.json()
                    break
                except (httpx.TimeoutException, httpx.HTTPStatusError) as exc:
                    status_code = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else 504
                    if attempt < 2 and (isinstance(exc, httpx.TimeoutException) or status_code in (429, 502, 503, 504)):
                        await asyncio.sleep(2.0 * (attempt + 1))
                        continue
                    raise

        payload = {}
        choices = data.get("choices") or []
        if choices:
            message = choices[0].get("message") or {}
            tool_calls = message.get("tool_calls") or []
            if tool_calls:
                raw_args = (tool_calls[0].get("function") or {}).get("arguments", "{}")
                if isinstance(raw_args, dict):
                    payload = raw_args
                elif isinstance(raw_args, str):
                    payload = json.loads(raw_args)
            elif message.get("content"):
                match = re.search(r"\{.*\}", str(message["content"]), re.DOTALL)
                if match:
                    payload = json.loads(match.group(0))

        usage = data.get("usage") or {}
        cost = estimate_cost(
            model_id,
            int(usage.get("prompt_tokens", 0)),
            int(usage.get("completion_tokens", 0)),
        )
        return ToolCallResult(payload=payload, model_used=model_id, cost_usd=cost)

    raise RuntimeError("No LLM provider configured (set ANTHROPIC_API_KEY or COMPAT_API_KEY).")
