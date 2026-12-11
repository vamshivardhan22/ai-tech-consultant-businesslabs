"use client";

import { useEffect, useState } from "react";

interface SourceCitation {
  title: string;
  url: string;
  category: string;
  folder: string;
  section_heading: string;
  relevance: number;
  snippet: string;
  source_type: string;
}

interface ImageRef {
  article_url: string;
  image_url: string;
  alt_text: string;
  vision_caption: string;
  uncertainty_note: string;
}

interface QueryResponse {
  answer: string;
  status: "answered" | "insufficient_evidence" | "error";
  sources: SourceCitation[];
  image_references: ImageRef[];
  confidence: number;
  needs_human: boolean;
  escalation_id?: string | null;
  uncertainty_reason?: string | null;
  model_used: string;
  latency_ms: number;
  cost_usd: number;
}

interface EscalationItem {
  id: string;
  question: string;
  reason: string;
  status: string;
  expert_answer?: string | null;
  created_at: string;
}

interface IngestionRun {
  run_id: string;
  mode: string;
  status: string;
  pages_total_sitemap: number;
  pages_added: number;
  pages_updated: number;
  pages_unchanged: number;
  pages_removed: number;
  pages_failed: number;
  images_processed: number;
  started_at: string;
}

export function KnowledgeTab({ baseUrl }: { baseUrl: string }) {
  const [question, setQuestion] = useState("How do I update my website logo in Brilliant Directories?");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<QueryResponse | null>(null);

  const [escalations, setEscalations] = useState<EscalationItem[]>([]);
  const [runs, setRuns] = useState<IngestionRun[]>([]);
  const [expertInputs, setExpertInputs] = useState<Record<string, string>>({});
  const [syncBusy, setSyncBusy] = useState(false);

  async function refreshSidePanels() {
    try {
      const [escRes, runRes] = await Promise.all([
        fetch(`${baseUrl}/v1/escalations?tenant_id=brilliant_directories`),
        fetch(`${baseUrl}/v1/ingestion/status?tenant_id=brilliant_directories&limit=5`),
      ]);
      if (escRes.ok) setEscalations((await escRes.json()) as EscalationItem[]);
      if (runRes.ok) setRuns((await runRes.json()) as IngestionRun[]);
    } catch {
      // Handled gracefully when service is offline
    }
  }

  useEffect(() => {
    void refreshSidePanels();
  }, [baseUrl]);

  async function askQuestion(e: React.FormEvent) {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${baseUrl}/v1/query`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question,
          tenant_id: "brilliant_directories",
          include_images: true,
          auto_escalate: true,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = (await res.json()) as QueryResponse;
      setResult(data);
      await refreshSidePanels();
    } catch (err) {
      setError(
        `Knowledge service unavailable (${err instanceof Error ? err.message : "network error"}).`
      );
    } finally {
      setLoading(false);
    }
  }

  async function resolveEscalation(escId: string) {
    const answer = (expertInputs[escId] ?? "").trim();
    if (answer.length < 5) return;
    const res = await fetch(`${baseUrl}/v1/escalations/${escId}/resolve`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        expert_answer: answer,
        expert_sources: ["Human Product Specialist"],
        resolved_by: "senior_consultant",
        promote_to_memory: true,
      }),
    });
    if (res.ok) {
      setExpertInputs((prev) => ({ ...prev, [escId]: "" }));
      await refreshSidePanels();
    }
  }

  async function triggerSync(maxPages: number) {
    setSyncBusy(true);
    setError(null);
    try {
      const res = await fetch(`${baseUrl}/v1/ingestion/run`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          tenant_id: "brilliant_directories",
          mode: "incremental",
          max_pages: maxPages,
          run_vision: true,
          background: false,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      await refreshSidePanels();
    } catch (err) {
      setError(`Sync failed: ${err instanceof Error ? err.message : "error"}`);
    } finally {
      setSyncBusy(false);
    }
  }

  return (
    <div className="grid-2">
      <div>
        <div className="card">
          <h2>Ask the Knowledge Brain (Task 1 — Python)</h2>
          <p className="muted">
            Hybrid retrieval (Vector + SQLite FTS5 BM25 + Claude Vision screenshot captions) with
            verified citations and automatic escalation when evidence is missing.
          </p>
          <form onSubmit={askQuestion} className="row" style={{ marginTop: 10 }}>
            <input
              className="input"
              style={{ flex: 1 }}
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder="Ask about Brilliant Directories settings, refunds, Stripe, logos..."
            />
            <button className="btn primary" type="submit" disabled={loading}>
              {loading ? "Searching..." : "Ask Brain"}
            </button>
          </form>
          <div className="row" style={{ marginTop: 8 }}>
            <button
              className="btn"
              type="button"
              onClick={() => setQuestion("How do I configure Stripe live API keys?")}
            >
              Sample: Stripe Keys
            </button>
            <button
              className="btn"
              type="button"
              onClick={() => setQuestion("What is our custom HIPAA enterprise SLA penalty clause?")}
            >
              Sample: Unanswerable (Escalates)
            </button>
          </div>

          {error && <div className="alert err">{error}</div>}

          {result && (
            <div style={{ marginTop: 14 }}>
              <div className="row" style={{ marginBottom: 8 }}>
                <span
                  className={`pill ${
                    result.status === "answered"
                      ? "ok"
                      : result.status === "insufficient_evidence"
                        ? "warn"
                        : "err"
                  }`}
                >
                  {result.status}
                </span>
                <span className="pill">Confidence: {(result.confidence * 100).toFixed(0)}%</span>
                <span className="pill">{result.latency_ms} ms</span>
                <span className="pill">${result.cost_usd.toFixed(4)}</span>
                <span className="pill">{result.model_used}</span>
              </div>

              {result.needs_human && (
                <div className="alert warn">
                  <strong>Escalated to Human Expert</strong>
                  {result.escalation_id ? ` (Ticket ${result.escalation_id})` : ""}:{" "}
                  {result.uncertainty_reason || "Insufficient evidence in Knowledge Base."}
                </div>
              )}

              <div className="list-item">
                <strong>Answer</strong>
                <p style={{ whiteSpace: "pre-wrap", marginBottom: 0 }}>{result.answer}</p>
              </div>

              {result.sources.length > 0 && (
                <div style={{ marginTop: 10 }}>
                  <strong>Verified Sources ({result.sources.length})</strong>
                  {result.sources.map((src, i) => (
                    <div key={`${src.url}-${i}`} className="list-item" style={{ marginTop: 6 }}>
                      <div className="row" style={{ justifyContent: "space-between" }}>
                        <strong>{src.title}</strong>
                        <span className="pill">
                          {src.source_type} • {(src.relevance * 100).toFixed(0)}%
                        </span>
                      </div>
                      <div className="muted">
                        {src.url.startsWith("http") ? (
                          <a href={src.url} target="_blank" rel="noreferrer">
                            {src.url}
                          </a>
                        ) : (
                          <span>{src.url}</span>
                        )}
                      </div>
                      <p className="muted" style={{ margin: "6px 0 0" }}>
                        {src.snippet}
                      </p>
                    </div>
                  ))}
                </div>
              )}

              {result.image_references.length > 0 && (
                <div style={{ marginTop: 12 }}>
                  <strong>Matched Screenshots ({result.image_references.length})</strong>
                  <div className="thumb-grid">
                    {result.image_references.map((img, i) => (
                      <div key={`${img.image_url}-${i}`} className="thumb-card">
                        <img src={img.image_url} alt={img.alt_text || "Help screenshot"} />
                        <p style={{ margin: "6px 0 2px" }}>
                          <strong>Vision:</strong> {img.vision_caption || img.alt_text || "N/A"}
                        </p>
                        {img.uncertainty_note && (
                          <p className="muted" style={{ margin: 0 }}>
                            Note: {img.uncertainty_note}
                          </p>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      <div>
        <div className="card">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h3 style={{ margin: 0 }}>Human Escalation Queue</h3>
            <button className="btn" type="button" onClick={() => void refreshSidePanels()}>
              Refresh
            </button>
          </div>
          <p className="muted">
            Questions the Brain cannot verify flow here. Resolving one promotes it back into
            versioned searchable memory immediately.
          </p>
          {escalations.length === 0 ? (
            <p className="muted">No escalations logged yet.</p>
          ) : (
            escalations.slice(0, 6).map((esc) => (
              <div key={esc.id} className="list-item">
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <strong>{esc.id}</strong>
                  <span className={`pill ${esc.status === "resolved" ? "ok" : "warn"}`}>
                    {esc.status}
                  </span>
                </div>
                <p style={{ margin: "6px 0" }}>{esc.question}</p>
                {esc.status === "open" ? (
                  <div className="row">
                    <input
                      className="input"
                      style={{ flex: 1 }}
                      placeholder="Enter verified expert answer..."
                      value={expertInputs[esc.id] ?? ""}
                      onChange={(e) =>
                        setExpertInputs((prev) => ({ ...prev, [esc.id]: e.target.value }))
                      }
                    />
                    <button
                      className="btn success"
                      type="button"
                      onClick={() => void resolveEscalation(esc.id)}
                    >
                      Resolve &amp; Teach
                    </button>
                  </div>
                ) : (
                  <p className="muted" style={{ margin: 0 }}>
                    <strong>Expert Answer:</strong> {esc.expert_answer}
                  </p>
                )}
              </div>
            ))
          )}
        </div>

        <div className="card">
          <h3>Daily Sitemap Sync &amp; Freshness</h3>
          <p className="muted">
            Checks <code>sitemap.xml</code>, reprocesses only changed pages, and deactivates removed
            articles.
          </p>
          <div className="row">
            <button
              className="btn primary"
              type="button"
              disabled={syncBusy}
              onClick={() => void triggerSync(10)}
            >
              {syncBusy ? "Syncing 10 pages..." : "Run Incremental Sync (10 pages)"}
            </button>
          </div>
          <div style={{ marginTop: 10 }}>
            {runs.map((r) => (
              <div key={r.run_id} className="list-item">
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <strong>{r.run_id}</strong>
                  <span className={`pill ${r.status === "completed" ? "ok" : "warn"}`}>
                    {r.status}
                  </span>
                </div>
                <div className="muted">
                  Sitemap: {r.pages_total_sitemap} | +{r.pages_added} added | {r.pages_updated}{" "}
                  updated | {r.pages_unchanged} unchanged | {r.pages_removed} removed |{" "}
                  {r.pages_failed} failed | {r.images_processed} images
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
