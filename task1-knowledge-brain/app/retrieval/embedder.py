"""Pluggable text embedder supporting local deterministic vectors, OpenAI, and Voyage."""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Sequence

import httpx
import numpy as np

from app.core.config import Settings

_TOKEN_RE = re.compile(r"[a-z0-9]+")


class Embedder:
    """Generates normalized float vectors for semantic retrieval."""

    def __init__(self, settings: Settings, dim: int = 384) -> None:
        self.settings = settings
        self.dim = dim

    @property
    def model_name(self) -> str:
        """Identifier of active embedding model."""
        prov = self.settings.embedding_provider.lower()
        if prov == "openai" and self.settings.openai_api_key:
            return "text-embedding-3-small"
        if prov == "voyage" and self.settings.voyage_api_key:
            return "voyage-3-lite"
        return "local-hashed-ngram-384"

    async def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed a batch of strings into L2-normalized vectors."""
        if not texts:
            return []
        prov = self.settings.embedding_provider.lower()
        if prov == "openai" and self.settings.openai_api_key:
            return await self._embed_openai(texts)
        if prov == "voyage" and self.settings.voyage_api_key:
            return await self._embed_voyage(texts)
        return [self._embed_local(t) for t in texts]

    def _embed_local(self, text: str) -> list[float]:
        """Deterministic feature-hashing vector over word unigrams, bigrams, and 4-char grams."""
        vec = np.zeros(self.dim, dtype=np.float32)
        low = text.lower()
        words = _TOKEN_RE.findall(low)
        features: list[tuple[str, float]] = []
        for w in words:
            features.append((f"w:{w}", 1.5))
            if len(w) >= 4:
                for i in range(len(w) - 3):
                    features.append((f"c:{w[i:i+4]}", 0.5))
        for i in range(len(words) - 1):
            features.append((f"b:{words[i]}_{words[i+1]}", 1.2))

        for feat, weight in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            val = int.from_bytes(digest, "little")
            idx = val % self.dim
            sign = 1.0 if ((val >> 17) & 1) == 0 else -1.0
            vec[idx] += sign * weight

        norm = float(np.linalg.norm(vec))
        if norm > 0:
            vec /= norm
        return [round(float(x), 6) for x in vec]

    async def _embed_openai(self, texts: Sequence[str]) -> list[list[float]]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                "https://api.openai.com/v1/embeddings",
                headers={"Authorization": f"Bearer {self.settings.openai_api_key}"},
                json={"model": "text-embedding-3-small", "input": list(texts)},
            )
            resp.raise_for_status()
            data = resp.json()["data"]
            return [item["embedding"] for item in sorted(data, key=lambda x: x["index"])]

    async def _embed_voyage(self, texts: Sequence[str]) -> list[list[float]]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                "https://api.voyageai.com/v1/embeddings",
                headers={"Authorization": f"Bearer {self.settings.voyage_api_key}"},
                json={"model": "voyage-3-lite", "input": list(texts)},
            )
            resp.raise_for_status()
            data = resp.json()["data"]
            return [item["embedding"] for item in sorted(data, key=lambda x: x["index"])]


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    """Compute cosine similarity between two equal-length vectors."""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return max(0.0, min(1.0, dot / (na * nb)))
