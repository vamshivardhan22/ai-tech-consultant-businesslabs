"""Core Knowledge Brain orchestration: indexing, RAG QA, and human escalation."""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

import aiosqlite
import anthropic
import httpx
import structlog

from app.core.config import Settings
from app.core.database import Database, dumps_json, utc_now_iso
from app.core.llm_router import invoke_structured_tool, resolve_provider_and_model
from app.core.schemas import (
    EscalationCreate,
    EscalationOut,
    EscalationResolveRequest,
    ImageReference,
    QueryRequest,
    QueryResponse,
    SourceCitation,
)
from app.ingestion.crawler import PoliteCrawler
from app.ingestion.parser import ParsedArticle
from app.multimodal.vision import ScreenshotAnalyzer
from app.prompts.qa_prompt import (
    QA_PROMPT_VERSION,
    QA_SYSTEM_PROMPT,
    QA_TOOL_SCHEMA,
    format_evidence_block,
)
from app.retrieval.chunker import ImageMetaForChunk, chunk_article
from app.retrieval.embedder import Embedder
from app.retrieval.search import HybridRetriever, RetrievedChunk

logger = structlog.get_logger(__name__)


class KnowledgeBrainService:
    """High-level coordinator for ingestion, multimodal indexing, RAG QA, and escalations."""

    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self.embedder = Embedder(settings)
        self.retriever = HybridRetriever(db, self.embedder)
        self.vision = ScreenshotAnalyzer(settings)
        self.crawler = PoliteCrawler(db, settings, index_callback=self.index_article)
        self._anthropic = (
            anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
            if settings.anthropic_api_key
            else None
        )

    async def index_article(
        self,
        conn: aiosqlite.Connection,
        tenant_id: str,
        parsed: ParsedArticle,
        version: int,
        run_vision: bool,
    ) -> int:
        """Analyze screenshots (using cache when unchanged), chunk, and embed an article."""
        now = utc_now_iso()
        img_metas: list[ImageMetaForChunk] = []

        async with httpx.AsyncClient(
            timeout=15.0,
            follow_redirects=True,
            headers={"User-Agent": self.settings.crawl_user_agent},
        ) as http_client:
            for img in parsed.images:
                # Reuse cached vision caption if same image_url already analyzed
                cur = await conn.execute(
                    """
                    SELECT image_hash, vision_caption, ui_elements_json, uncertainty_note, vision_model
                    FROM article_images
                    WHERE tenant_id = ? AND image_url = ? AND vision_caption != ''
                      AND vision_model NOT IN ('', 'metadata-fallback', 'fetch-failed')
                    ORDER BY id DESC LIMIT 1
                    """,
                    (tenant_id, img.image_url),
                )
                cached = await cur.fetchone()
                if cached:
                    img_hash = str(cached[0] or "")
                    v_caption = str(cached[1] or "")
                    ui_elems = json.loads(str(cached[2] or "[]"))
                    uncert = str(cached[3] or "")
                    v_model = str(cached[4] or "")
                elif run_vision:
                    res = await self.vision.analyze(
                        image=img,
                        article_title=parsed.title,
                        http_client=http_client,
                    )
                    img_hash = res.image_hash
                    v_caption = res.vision_caption
                    ui_elems = res.ui_elements
                    uncert = res.uncertainty_note
                    v_model = res.vision_model
                else:
                    img_hash = ""
                    v_caption = img.alt_text
                    ui_elems = []
                    uncert = "Vision skipped by ingestion options."
                    v_model = "skipped"

                await conn.execute(
                    """
                    INSERT INTO article_images
                    (tenant_id, article_url, image_url, image_hash, alt_text, nearby_text,
                     position_index, vision_caption, ui_elements_json, uncertainty_note,
                     vision_model, active, version, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    """,
                    (
                        tenant_id,
                        parsed.url,
                        img.image_url,
                        img_hash,
                        img.alt_text,
                        img.nearby_text,
                        img.position_index,
                        v_caption,
                        dumps_json(ui_elems),
                        uncert,
                        v_model,
                        version,
                        now,
                    ),
                )
                img_metas.append(
                    ImageMetaForChunk(
                        image_url=img.image_url,
                        alt_text=img.alt_text,
                        vision_caption=v_caption,
                        ui_elements=ui_elems,
                        uncertainty_note=uncert,
                    )
                )

        doc_chunks = chunk_article(
            tenant_id=tenant_id,
            article_url=parsed.url,
            article_title=parsed.title,
            category=parsed.category,
            folder=parsed.folder,
            body_markdown=parsed.body_markdown,
            images=img_metas,
            max_chars=self.settings.chunk_max_chars,
            overlap_chars=self.settings.chunk_overlap_chars,
        )
        embeddings = await self.embedder.embed_texts([c.content for c in doc_chunks])
        for ch, emb in zip(doc_chunks, embeddings):
            await conn.execute(
                """
                INSERT INTO chunks
                (chunk_id, tenant_id, article_url, article_title, category, folder,
                 section_heading, chunk_index, content, image_refs_json, embedding_json,
                 embedding_model, source_type, active, version, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'article', 1, ?, ?)
                ON CONFLICT(chunk_id) DO UPDATE SET
                    article_title = excluded.article_title,
                    category = excluded.category,
                    folder = excluded.folder,
                    section_heading = excluded.section_heading,
                    content = excluded.content,
                    image_refs_json = excluded.image_refs_json,
                    embedding_json = excluded.embedding_json,
                    embedding_model = excluded.embedding_model,
                    active = 1,
                    version = excluded.version,
                    updated_at = excluded.updated_at
                """,
                (
                    ch.chunk_id,
                    tenant_id,
                    ch.article_url,
                    ch.article_title,
                    ch.category,
                    ch.folder,
                    ch.section_heading,
                    ch.chunk_index,
                    ch.content,
                    dumps_json(ch.image_refs),
                    dumps_json(emb),
                    self.embedder.model_name,
                    version,
                    now,
                ),
            )
        return len(parsed.images)

    async def answer_question(
        self, req: QueryRequest, *, request_id: str | None = None
    ) -> QueryResponse:
        """Retrieve grounded evidence and generate a cited answer with abstention + escalation."""
        t0 = time.perf_counter()
        req_id = request_id or f"req_{uuid.uuid4().hex[:12]}"
        provider, model_id = resolve_provider_and_model(
            requested_model=req.model_override,
            anthropic_key=self.settings.anthropic_api_key,
            compat_key=self.settings.compat_api_key,
            default_claude_model=self.settings.claude_default_model,
            default_compat_model=self.settings.compat_default_model,
        )

        chunks = await self.retriever.search(
            tenant_id=req.tenant_id,
            query=req.question,
            top_k=req.top_k,
            mode=req.retrieval_mode,
        )

        sources = self._chunks_to_citations(chunks)
        images = self._chunks_to_images(chunks) if req.include_images else []

        top_score = chunks[0].score if chunks else 0.0
        if not chunks or top_score < self.settings.min_relevance_threshold:
            reason = (
                "No relevant documentation found in the Knowledge Brain."
                if not chunks
                else f"Top retrieval score ({top_score:.2f}) is below confidence threshold."
            )
            esc_id: str | None = None
            if req.auto_escalate:
                esc = await self.create_escalation(
                    EscalationCreate(
                        tenant_id=req.tenant_id,
                        question=req.question,
                        context=req.context or "",
                        reason=reason,
                        candidate_sources=sources[:3],
                    )
                )
                esc_id = esc.id

            latency_ms = int((time.perf_counter() - t0) * 1000)
            resp = QueryResponse(
                answer="I don't have enough verified information in the knowledge base to answer this safely. I have logged this question for a human product expert.",
                status="insufficient_evidence",
                sources=sources[:3],
                image_references=images[:4],
                confidence=round(top_score, 3),
                needs_human=True,
                escalation_id=esc_id,
                uncertainty_reason=reason,
                model_used=model_id,
                prompt_version=QA_PROMPT_VERSION,
                latency_ms=latency_ms,
                cost_usd=0.0,
                request_id=req_id,
            )
            await self._log_telemetry(req, resp)
            return resp

        if provider == "none":
            latency_ms = int((time.perf_counter() - t0) * 1000)
            resp = QueryResponse(
                answer="Knowledge Brain retrieval succeeded, but no LLM API key (ANTHROPIC_API_KEY or COMPAT_API_KEY) is configured for answer synthesis.",
                status="error",
                sources=sources,
                image_references=images[:4],
                confidence=round(top_score, 3),
                needs_human=True,
                uncertainty_reason="No LLM API key configured",
                model_used="unconfigured",
                prompt_version=QA_PROMPT_VERSION,
                latency_ms=latency_ms,
                cost_usd=0.0,
                request_id=req_id,
            )
            await self._log_telemetry(req, resp)
            return resp

        evidence_xml = format_evidence_block(chunks)
        user_msg = f"Question: {req.question}\n"
        if req.context:
            user_msg += f"Additional context: {req.context}\n"
        user_msg += f"\n{evidence_xml}\n\nProvide your grounded response via `submit_kb_answer`."

        try:
            llm_res = await invoke_structured_tool(
                provider=provider,
                model_id=model_id,
                anthropic_client=self._anthropic,
                compat_api_key=self.settings.compat_api_key,
                compat_base_url=self.settings.compat_base_url,
                system_prompt=QA_SYSTEM_PROMPT,
                user_text=user_msg,
                tool=QA_TOOL_SCHEMA,
                max_tokens=1100,
                temperature=0.0,
            )
            payload = llm_res.payload
            model_id = llm_res.model_used
            cost_usd = llm_res.cost_usd
        except Exception as exc:
            logger.exception("claude_qa_failed", request_id=req_id, error=str(exc))
            latency_ms = int((time.perf_counter() - t0) * 1000)
            resp = QueryResponse(
                answer="Answer generation temporarily failed due to an upstream model error.",
                status="error",
                sources=sources,
                image_references=images[:4],
                confidence=0.0,
                needs_human=True,
                uncertainty_reason=str(exc),
                model_used=model_id,
                prompt_version=QA_PROMPT_VERSION,
                latency_ms=latency_ms,
                cost_usd=0.0,
                request_id=req_id,
            )
            await self._log_telemetry(req, resp)
            return resp

        raw_status = str(payload.get("status") or "insufficient_evidence")
        status: str = "answered" if raw_status == "answered" else "insufficient_evidence"
        cited_urls = {str(u) for u in payload.get("cited_urls", [])}
        valid_urls = {c.article_url for c in chunks}
        verified_cited = cited_urls & valid_urls

        filtered_sources = [s for s in sources if s.url in verified_cited] or sources[:3]
        confidence = max(0.0, min(1.0, float(payload.get("confidence") or top_score)))
        uncertainty_reason = str(payload.get("uncertainty_reason") or "") or None
        needs_human = status != "answered"

        esc_id = None
        if needs_human and req.auto_escalate:
            esc = await self.create_escalation(
                EscalationCreate(
                    tenant_id=req.tenant_id,
                    question=req.question,
                    context=req.context or "",
                    reason=uncertainty_reason or "Model flagged insufficient evidence.",
                    candidate_sources=filtered_sources[:3],
                )
            )
            esc_id = esc.id

        latency_ms = int((time.perf_counter() - t0) * 1000)
        resp = QueryResponse(
            answer=str(payload.get("answer") or ""),
            status=status,  # type: ignore[arg-type]
            sources=filtered_sources,
            image_references=images[:5],
            confidence=round(confidence, 3),
            needs_human=needs_human,
            escalation_id=esc_id,
            uncertainty_reason=uncertainty_reason,
            model_used=model_id,
            prompt_version=QA_PROMPT_VERSION,
            latency_ms=latency_ms,
            cost_usd=cost_usd,
            request_id=req_id,
        )
        await self._log_telemetry(req, resp)
        return resp

    async def create_escalation(self, req: EscalationCreate) -> EscalationOut:
        """Persist an unanswered question for human expert review."""
        esc_id = f"esc_{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()
        cand_json = dumps_json([c.model_dump() for c in req.candidate_sources])
        async with self.db.connect() as conn:
            await conn.execute(
                """
                INSERT INTO escalations
                (id, tenant_id, question, context, reason, candidate_sources_json, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'open', ?)
                """,
                (esc_id, req.tenant_id, req.question, req.context, req.reason, cand_json, now),
            )
            await conn.commit()
        return EscalationOut(
            id=esc_id,
            tenant_id=req.tenant_id,
            question=req.question,
            context=req.context,
            reason=req.reason,
            candidate_sources=req.candidate_sources,
            status="open",
            created_at=now,
        )

    async def resolve_escalation(
        self, escalation_id: str, req: EscalationResolveRequest
    ) -> EscalationOut:
        """Record expert answer and feed it into versioned searchable memory."""
        now = utc_now_iso()
        exp_iso = req.expires_at.isoformat() if req.expires_at else None

        async with self.db.connect() as conn:
            conn.row_factory = aiosqlite.Row
            cur = await conn.execute("SELECT * FROM escalations WHERE id = ?", (escalation_id,))
            row = await cur.fetchone()
            if not row:
                raise KeyError(f"Escalation {escalation_id} not found")

            tenant_id = str(row["tenant_id"])
            question = str(row["question"])

            await conn.execute(
                """
                UPDATE escalations
                SET status = 'resolved', expert_answer = ?, expert_sources_json = ?,
                    resolved_by = ?, expires_at = ?, resolved_at = ?
                WHERE id = ?
                """,
                (
                    req.expert_answer,
                    dumps_json(req.expert_sources),
                    req.resolved_by,
                    exp_iso,
                    now,
                    escalation_id,
                ),
            )

            if req.promote_to_memory:
                cur_v = await conn.execute(
                    "SELECT COALESCE(MAX(version), 0) FROM expert_knowledge WHERE escalation_id = ?",
                    (escalation_id,),
                )
                v_row = await cur_v.fetchone()
                next_ver = (int(v_row[0]) if v_row else 0) + 1
                ek_id = f"ek_{uuid.uuid4().hex[:10]}"
                await conn.execute(
                    "UPDATE expert_knowledge SET active = 0 WHERE escalation_id = ?",
                    (escalation_id,),
                )
                await conn.execute(
                    """
                    INSERT INTO expert_knowledge
                    (id, tenant_id, escalation_id, question, answer, sources_json, version, active, expires_at, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    """,
                    (
                        ek_id,
                        tenant_id,
                        escalation_id,
                        question,
                        req.expert_answer,
                        dumps_json(req.expert_sources),
                        next_ver,
                        exp_iso,
                        now,
                    ),
                )

                # Index as searchable chunk
                chunk_text = (
                    f"Expert Verified Answer (Q: {question})\n\n"
                    f"{req.expert_answer}\n\n"
                    f"Supporting references: {', '.join(req.expert_sources) or 'Human Product Expert'}"
                )
                emb = (await self.embedder.embed_texts([chunk_text]))[0]
                chunk_id = f"exp_{escalation_id}_v{next_ver}"
                await conn.execute(
                    "UPDATE chunks SET active = 0 WHERE article_url = ? AND tenant_id = ?",
                    (f"expert:{escalation_id}", tenant_id),
                )
                await conn.execute(
                    """
                    INSERT INTO chunks
                    (chunk_id, tenant_id, article_url, article_title, category, folder,
                     section_heading, chunk_index, content, image_refs_json, embedding_json,
                     embedding_model, source_type, active, version, updated_at)
                    VALUES (?, ?, ?, ?, 'Human Expert Knowledge', 'Escalation Resolutions',
                            ?, 0, ?, '[]', ?, ?, 'expert_knowledge', 1, ?, ?)
                    """,
                    (
                        chunk_id,
                        tenant_id,
                        f"expert:{escalation_id}",
                        f"Expert Answer: {question[:80]}",
                        "Verified Expert Resolution",
                        chunk_text,
                        dumps_json(emb),
                        self.embedder.model_name,
                        next_ver,
                        now,
                    ),
                )
                await self.db.rebuild_fts_for_tenant(conn, tenant_id)

            await conn.commit()
            cur2 = await conn.execute("SELECT * FROM escalations WHERE id = ?", (escalation_id,))
            updated = await cur2.fetchone()
            assert updated is not None
            return self._row_to_escalation(updated)

    async def deactivate_expert_knowledge(self, escalation_id: str) -> dict[str, Any]:
        """Roll back / deactivate a previously promoted expert answer."""
        async with self.db.connect() as conn:
            conn.row_factory = aiosqlite.Row
            cur = await conn.execute("SELECT tenant_id FROM escalations WHERE id = ?", (escalation_id,))
            row = await cur.fetchone()
            if not row:
                raise KeyError(f"Escalation {escalation_id} not found")
            tenant_id = str(row["tenant_id"])
            await conn.execute(
                "UPDATE expert_knowledge SET active = 0 WHERE escalation_id = ?",
                (escalation_id,),
            )
            await conn.execute(
                "UPDATE chunks SET active = 0 WHERE tenant_id = ? AND article_url = ?",
                (tenant_id, f"expert:{escalation_id}"),
            )
            await self.db.rebuild_fts_for_tenant(conn, tenant_id)
            await conn.commit()
            return {"escalation_id": escalation_id, "deactivated": True}

    def _chunks_to_citations(self, chunks: list[RetrievedChunk]) -> list[SourceCitation]:
        seen: set[str] = set()
        out: list[SourceCitation] = []
        for ch in chunks:
            if ch.article_url in seen:
                continue
            seen.add(ch.article_url)
            out.append(
                SourceCitation(
                    title=ch.article_title,
                    url=ch.article_url,
                    category=ch.category,
                    folder=ch.folder,
                    section_heading=ch.section_heading,
                    relevance=round(ch.score, 4),
                    snippet=ch.content[:280],
                    source_type="expert_knowledge" if ch.source_type == "expert_knowledge" else "article",
                )
            )
        return out

    def _chunks_to_images(self, chunks: list[RetrievedChunk]) -> list[ImageReference]:
        seen: set[str] = set()
        out: list[ImageReference] = []
        for ch in chunks:
            for ref in ch.image_refs:
                img_url = ref.get("image_url", "")
                if not img_url or img_url in seen:
                    continue
                seen.add(img_url)
                out.append(
                    ImageReference(
                        article_url=ch.article_url,
                        image_url=img_url,
                        alt_text=ref.get("alt_text", ""),
                        vision_caption=ref.get("vision_caption", ""),
                        uncertainty_note=ref.get("uncertainty_note", ""),
                    )
                )
        return out

    @staticmethod
    def _row_to_escalation(row: aiosqlite.Row) -> EscalationOut:
        cands = [SourceCitation(**c) for c in json.loads(str(row["candidate_sources_json"] or "[]"))]
        exp_srcs = [str(s) for s in json.loads(str(row["expert_sources_json"] or "[]"))]
        return EscalationOut(
            id=str(row["id"]),
            tenant_id=str(row["tenant_id"]),
            question=str(row["question"]),
            context=str(row["context"] or ""),
            reason=str(row["reason"]),
            candidate_sources=cands,
            status=str(row["status"]),  # type: ignore[arg-type]
            expert_answer=row["expert_answer"],
            expert_sources=exp_srcs,
            resolved_by=row["resolved_by"],
            expires_at=row["expires_at"],
            created_at=str(row["created_at"]),
            resolved_at=row["resolved_at"],
        )

    async def _log_telemetry(self, req: QueryRequest, resp: QueryResponse) -> None:
        await self.db.log_query_telemetry(
            request_id=resp.request_id,
            tenant_id=req.tenant_id,
            question=req.question,
            status=resp.status,
            confidence=resp.confidence,
            model_used=resp.model_used,
            prompt_version=resp.prompt_version,
            latency_ms=resp.latency_ms,
            cost_usd=resp.cost_usd,
        )
