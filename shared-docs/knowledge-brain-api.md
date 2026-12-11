# Knowledge Brain API Contract (Task 1)

Tasks 2 (Inbox Agent, TypeScript) and 3 (Meeting-to-Scope, Python) communicate with Task 1 strictly over HTTP REST—never by importing Task 1 internals.

## Base URL
- Local: `http://localhost:8001`
- Interactive OpenAPI Docs: `http://localhost:8001/docs`

## Standard Headers
- `Content-Type: application/json`
- `X-Tenant-ID`: Optional tenant override (defaults to `brilliant_directories`)
- `X-Request-ID`: Optional correlation ID echoed in `QueryResponse.request_id`

## Endpoints

### `GET /health`
Returns service readiness, corpus counts (`active_articles`, `active_chunks`, `active_images`), and `open_escalations`.

### `POST /v1/query`
Retrieves evidence from active help-center articles, screenshot captions, and non-expired expert resolutions, then synthesizes a grounded answer via Claude.

**Request:**
```json
{
  "question": "How do I update my website logo?",
  "tenant_id": "brilliant_directories",
  "top_k": 6,
  "include_images": true,
  "auto_escalate": true,
  "retrieval_mode": "hybrid"
}
```

**Response:**
```json
{
  "answer": "...",
  "status": "answered",
  "sources": [
    {
      "title": "Design Settings",
      "url": "https://support.brilliantdirectories.com/support/solutions/articles/...",
      "category": "Design",
      "folder": "General Design",
      "section_heading": "Logo Upload",
      "relevance": 0.91,
      "snippet": "...",
      "source_type": "article"
    }
  ],
  "image_references": [
    {
      "article_url": "...",
      "image_url": "...",
      "alt_text": "...",
      "vision_caption": "...",
      "uncertainty_note": ""
    }
  ],
  "confidence": 0.89,
  "needs_human": false,
  "escalation_id": null,
  "uncertainty_reason": null,
  "model_used": "claude-sonnet-4-6",
  "prompt_version": "qa-v1.0",
  "latency_ms": 842,
  "cost_usd": 0.0042,
  "request_id": "req_..."
}
```

### `POST /v1/ingestion/run` & `GET /v1/ingestion/status`
Triggers full or incremental sitemap diff ingestion (`added`, `updated`, `unchanged`, `removed`, `failed`) with resumable checkpointing.

### `POST /v1/escalations`, `GET /v1/escalations`, `POST /v1/escalations/{id}/resolve`
Manages human-in-the-loop expert escalations. Resolving an escalation promotes the expert answer into versioned searchable memory (`expert_knowledge`).
