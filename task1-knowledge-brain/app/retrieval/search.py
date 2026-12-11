"""Hybrid retrieval combining SQLite FTS5 BM25, dense vectors, and RRF fusion."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime

import aiosqlite

from app.core.database import Database
from app.retrieval.embedder import Embedder, cosine_similarity

_FTS_SAFE_RE = re.compile(r"[a-zA-Z0-9_]+")


@dataclass
class RetrievedChunk:
    """Scored chunk returned from hybrid search."""

    chunk_id: str
    article_url: str
    article_title: str
    category: str
    folder: str
    section_heading: str
    content: str
    score: float
    source_type: str = "article"
    image_refs: list[dict[str, str]] = field(default_factory=list)


class HybridRetriever:
    """Supports bm25, vector, and RRF hybrid search across active chunks and expert knowledge."""

    def __init__(self, db: Database, embedder: Embedder) -> None:
        self.db = db
        self.embedder = embedder

    async def search(
        self,
        *,
        tenant_id: str,
        query: str,
        top_k: int = 6,
        mode: str = "hybrid",
    ) -> list[RetrievedChunk]:
        """Retrieve top_k active chunks using the chosen strategy."""
        q_vecs = await self.embedder.embed_texts([query])
        q_vec = q_vecs[0] if q_vecs else []

        async with self.db.connect() as conn:
            conn.row_factory = aiosqlite.Row

            # 1. Load active chunks for tenant
            cur = await conn.execute(
                """
                SELECT chunk_id, article_url, article_title, category, folder,
                       section_heading, content, image_refs_json, embedding_json, source_type
                FROM chunks
                WHERE tenant_id = ? AND active = 1
                """,
                (tenant_id,),
            )
            rows = await cur.fetchall()
            if not rows:
                return []

            by_id: dict[str, aiosqlite.Row] = {str(r["chunk_id"]): r for r in rows}

            # 2. Vector ranking
            vec_scores: dict[str, float] = {}
            for r in rows:
                cid = str(r["chunk_id"])
                emb = json.loads(str(r["embedding_json"] or "[]"))
                sim = cosine_similarity(q_vec, emb)
                # Slight bonus if query terms appear in title or heading
                q_terms = set(_FTS_SAFE_RE.findall(query.lower()))
                title_terms = set(_FTS_SAFE_RE.findall(str(r["article_title"]).lower()))
                overlap = len(q_terms & title_terms) / max(len(q_terms), 1)
                vec_scores[cid] = min(1.0, sim * 0.85 + overlap * 0.15)

            vec_ranked = sorted(vec_scores.items(), key=lambda x: x[1], reverse=True)

            # 3. BM25 FTS5 ranking
            bm25_ranked: list[tuple[str, float]] = []
            fts_query = self._build_fts_query(query)
            if fts_query:
                fts_cur = await conn.execute(
                    """
                    SELECT chunk_id, bm25(chunks_fts, 1.0, 2.0, 1.5, 1.0) AS rank
                    FROM chunks_fts
                    WHERE chunks_fts MATCH ? AND tenant_id = ?
                    ORDER BY rank
                    LIMIT ?
                    """,
                    (fts_query, tenant_id, max(top_k * 4, 25)),
                )
                fts_rows = await fts_cur.fetchall()
                for fr in fts_rows:
                    cid = str(fr["chunk_id"])
                    if cid in by_id:
                        # SQLite bm25() returns negative values where more negative = better
                        bm25_ranked.append((cid, float(-fr["rank"])))

            # 4. Also check non-expired expert knowledge boost
            now_iso = datetime.now(UTC).isoformat()
            exp_cur = await conn.execute(
                """
                SELECT escalation_id FROM expert_knowledge
                WHERE tenant_id = ? AND active = 1 AND (expires_at IS NULL OR expires_at > ?)
                """,
                (tenant_id, now_iso),
            )
            valid_expert_ids = {f"expert:{r['escalation_id']}" for r in await exp_cur.fetchall()}

            # Combine according to mode
            final_scores: dict[str, float] = {}
            if mode == "bm25":
                if bm25_ranked:
                    max_b = max(s for _, s in bm25_ranked) or 1.0
                    for cid, s in bm25_ranked:
                        final_scores[cid] = min(1.0, s / max_b)
            elif mode == "vector":
                for cid, s in vec_ranked[: max(top_k * 3, 20)]:
                    final_scores[cid] = s
            else:
                # Reciprocal Rank Fusion + normalized semantic signal
                rrf_k = 60.0
                rrf: dict[str, float] = {}
                for rank_idx, (cid, _) in enumerate(vec_ranked[: max(top_k * 5, 30)], start=1):
                    rrf[cid] = rrf.get(cid, 0.0) + 1.0 / (rrf_k + rank_idx)
                for rank_idx, (cid, _) in enumerate(bm25_ranked, start=1):
                    rrf[cid] = rrf.get(cid, 0.0) + 1.35 / (rrf_k + rank_idx)
                if rrf:
                    max_rrf = max(rrf.values())
                    for cid, r_score in rrf.items():
                        sem = vec_scores.get(cid, 0.0)
                        final_scores[cid] = round(min(1.0, 0.65 * (r_score / max_rrf) + 0.35 * sem), 4)

            ordered = sorted(final_scores.items(), key=lambda x: x[1], reverse=True)[:top_k]
            results: list[RetrievedChunk] = []
            for cid, score in ordered:
                row = by_id[cid]
                if str(row["source_type"]) == "expert_knowledge" and str(row["article_url"]) not in valid_expert_ids:
                    continue
                results.append(
                    RetrievedChunk(
                        chunk_id=cid,
                        article_url=str(row["article_url"]),
                        article_title=str(row["article_title"]),
                        category=str(row["category"]),
                        folder=str(row["folder"]),
                        section_heading=str(row["section_heading"]),
                        content=str(row["content"]),
                        score=round(score, 4),
                        source_type=str(row["source_type"]),
                        image_refs=json.loads(str(row["image_refs_json"] or "[]")),
                    )
                )
            return results

    @staticmethod
    def _build_fts_query(query: str) -> str:
        """Convert free text into safe FTS5 OR query."""
        tokens = [t for t in _FTS_SAFE_RE.findall(query.lower()) if len(t) >= 2]
        if not tokens:
            return ""
        # Deduplicate preserving order
        unique = list(dict.fromkeys(tokens))[:12]
        return " OR ".join(f'"{tok}"' for tok in unique)
