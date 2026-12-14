"use client";

import { useEffect, useState } from "react";

interface EmailRecord {
  id: string;
  sender_name: string;
  subject: string;
  body: string;
  predicted_category: string;
  urgency: string;
  risk_level: string;
  kb_status: string;
  status: string;
  auto_sent: boolean;
  model_used: string;
  prompt_version: string;
  latency_ms: number;
  cost_usd: number;
  retrieved_sources: Array<{ title: string; url: string; relevance: number }>;
  draft: {
    summary: string;
    suggested_reply: string;
    cited_urls: string[];
    human_approval_required: boolean;
    escalation_needed: boolean;
    suggested_next_action: string;
    policy_warnings: string[];
  };
}

interface AutonomyStatus {
  category: string;
  consecutive_unchanged: number;
  threshold: number;
  eligible: boolean;
  auto_send_enabled: boolean;
  hard_locked: boolean;
  lock_reason: string | null;
  total_reviewed: number;
  total_unchanged: number;
  last_revoked_reason: string | null;
}

interface PromptVersionItem {
  id: string;
  category: string;
  version: string;
  instructions_addendum: string;
  rationale: string;
  active: boolean;
}

export function InboxTab({ baseUrl }: { baseUrl: string }) {
  const [emails, setEmails] = useState<EmailRecord[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [autonomy, setAutonomy] = useState<AutonomyStatus[]>([]);
  const [promptVersions, setPromptVersions] = useState<PromptVersionItem[]>([]);
  const [editedReply, setEditedReply] = useState("");
  const [correctionReason, setCorrectionReason] = useState("too_verbose");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [newSubject, setNewSubject] = useState("How do I upload a new header logo?");
  const [newBody, setNewBody] = useState(
    "Hi, we updated our brand and want to upload a PNG logo in Design Settings."
  );

  async function refresh() {
    try {
      const [eRes, aRes, lRes] = await Promise.all([
        fetch(`${baseUrl}/v1/emails?tenant_id=brilliant_directories`),
        fetch(`${baseUrl}/v1/autonomy?tenant_id=brilliant_directories`),
        fetch(`${baseUrl}/v1/learning/versions?tenant_id=brilliant_directories`),
      ]);
      if (eRes.ok) {
        const data = (await eRes.json()) as { items: EmailRecord[] };
        setEmails(data.items);
        if (!selectedId && data.items[0]) {
          setSelectedId(data.items[0].id);
          setEditedReply(data.items[0].draft.suggested_reply);
        }
      }
      if (aRes.ok) {
        const aData = (await aRes.json()) as { categories: AutonomyStatus[] };
        setAutonomy(aData.categories);
      }
      if (lRes.ok) {
        const lData = (await lRes.json()) as { versions: PromptVersionItem[] };
        setPromptVersions(lData.versions);
      }
      setError(null);
    } catch (err) {
      setError(
        `Inbox service unavailable (${err instanceof Error ? err.message : "network error"}).`
      );
    }
  }

  useEffect(() => {
    void refresh();
  }, [baseUrl]);

  const selected = emails.find((e) => e.id === selectedId) ?? null;

  async function seedSample() {
    setBusy(true);
    try {
      await fetch(`${baseUrl}/v1/dataset/seed-sample`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tenant_id: "brilliant_directories", count: 5 }),
      });
      await refresh();
    } finally {
      setBusy(false);
    }
  }

  async function processNewEmail(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    try {
      const res = await fetch(`${baseUrl}/v1/emails/process`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          tenant_id: "brilliant_directories",
          sender_name: "Demo Client",
          sender_email: "client@example.com",
          subject: newSubject,
          body: newBody,
        }),
      });
      if (res.ok) {
        const created = (await res.json()) as EmailRecord;
        await refresh();
        setSelectedId(created.id);
        setEditedReply(created.draft.suggested_reply);
      }
    } finally {
      setBusy(false);
    }
  }

  async function submitReview(action: "approve" | "edit" | "reject" | "escalate") {
    if (!selected) return;
    setBusy(true);
    try {
      await fetch(`${baseUrl}/v1/emails/${selected.id}/review`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action,
          final_reply: action === "approve" ? selected.draft.suggested_reply : editedReply,
          correction_reasons: action === "edit" ? [correctionReason] : [],
          reviewer: "human_consultant",
        }),
      });
      await refresh();
    } finally {
      setBusy(false);
    }
  }

  async function toggleAutonomy(category: string, enabled: boolean) {
    const res = await fetch(`${baseUrl}/v1/autonomy/${category}/toggle`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tenant_id: "brilliant_directories", enabled }),
    });
    if (!res.ok) {
      const errBody = (await res.json()) as { error?: string };
      setError(errBody.error ?? "Cannot toggle autonomy");
    } else {
      await refresh();
    }
  }

  async function refineFromFeedback(category: string) {
    setBusy(true);
    try {
      await fetch(`${baseUrl}/v1/learning/refine`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tenant_id: "brilliant_directories", category }),
      });
      await refresh();
    } finally {
      setBusy(false);
    }
  }

  async function rollbackPrompt(category: string, targetVersionId: string) {
    setBusy(true);
    try {
      await fetch(`${baseUrl}/v1/learning/rollback`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          tenant_id: "brilliant_directories",
          category,
          target_version_id: targetVersionId,
        }),
      });
      await refresh();
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid-2">
      <div>
        <div className="card">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h2 style={{ margin: 0 }}>Inbox Agent Queue (Task 2 — TypeScript)</h2>
            <button className="btn primary" type="button" disabled={busy} onClick={() => void seedSample()}>
              {busy ? "Processing..." : "Load 5 Dataset Emails"}
            </button>
          </div>
          {error && <div className="alert err">{error}</div>}

          <form onSubmit={processNewEmail} style={{ marginTop: 12 }}>
            <input
              className="input"
              style={{ marginBottom: 6 }}
              value={newSubject}
              onChange={(e) => setNewSubject(e.target.value)}
              placeholder="Incoming email subject"
            />
            <textarea
              className="textarea"
              style={{ minHeight: 70, marginBottom: 6 }}
              value={newBody}
              onChange={(e) => setNewBody(e.target.value)}
              placeholder="Customer email body..."
            />
            <button className="btn" type="submit" disabled={busy}>
              Process Custom Email via Task 1 API
            </button>
          </form>

          <div style={{ marginTop: 14 }}>
            {emails.map((em) => (
              <div
                key={em.id}
                className={`list-item ${em.id === selectedId ? "selected" : ""}`}
                style={{ cursor: "pointer" }}
                onClick={() => {
                  setSelectedId(em.id);
                  setEditedReply(em.draft.suggested_reply);
                }}
              >
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <strong>{em.subject}</strong>
                  <span className="pill">{em.predicted_category}</span>
                </div>
                <div className="row" style={{ marginTop: 4 }}>
                  <span className={`pill ${em.risk_level === "critical" ? "err" : "warn"}`}>
                    risk: {em.risk_level}
                  </span>
                  <span className="pill">status: {em.status}</span>
                  <span className="pill">kb: {em.kb_status}</span>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      <div>
        {selected && (
          <div className="card">
            <h3>Human Review &amp; Feedback</h3>
            <p className="muted">
              <strong>From:</strong> {selected.sender_name} | <strong>Prompt:</strong>{" "}
              {selected.prompt_version} | <strong>Model:</strong> {selected.model_used}
            </p>
            <div className="list-item" style={{ background: "#fafbfe" }}>
              <strong>Customer Email:</strong>
              <p style={{ margin: "4px 0 0" }}>{selected.body}</p>
            </div>

            {selected.retrieved_sources.length > 0 && (
              <div className="list-item" style={{ background: "#f8faff" }}>
                <strong>Knowledge Brain Evidence ({selected.retrieved_sources.length}):</strong>
                <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
                  {selected.retrieved_sources.slice(0, 3).map((s, idx) => (
                    <li key={`${s.url}-${idx}`} className="muted">
                      <a href={s.url} target="_blank" rel="noreferrer">
                        {s.title}
                      </a>{" "}
                      ({(s.relevance * 100).toFixed(0)}%)
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {selected.draft.policy_warnings.length > 0 && (
              <div className="alert warn">
                <strong>Policy Guardrails:</strong> {selected.draft.policy_warnings.join(" | ")}
              </div>
            )}

            <label className="muted" style={{ display: "block", marginBottom: 4 }}>
              <strong>Generated / Editable Reply</strong>
            </label>
            <textarea
              className="textarea"
              value={editedReply}
              onChange={(e) => setEditedReply(e.target.value)}
            />

            <div className="row" style={{ marginTop: 10 }}>
              <button
                className="btn success"
                type="button"
                disabled={busy}
                onClick={() => void submitReview("approve")}
              >
                Approve &amp; Send Unchanged
              </button>
              <select
                className="select"
                style={{ width: 170 }}
                value={correctionReason}
                onChange={(e) => setCorrectionReason(e.target.value)}
              >
                <option value="too_verbose">Too verbose</option>
                <option value="missing_citation">Missing citation</option>
                <option value="wrong_tone">Wrong tone</option>
                <option value="factual_error">Factual error</option>
                <option value="unsafe_commitment">Unsafe commitment</option>
              </select>
              <button
                className="btn primary"
                type="button"
                disabled={busy}
                onClick={() => void submitReview("edit")}
              >
                Edit &amp; Send
              </button>
              <button
                className="btn danger"
                type="button"
                disabled={busy}
                onClick={() => void submitReview("reject")}
              >
                Reject
              </button>
            </div>
          </div>
        )}

        <div className="card">
          <h3>20-Consecutive-Approval Autonomy Meter</h3>
          <p className="muted">
            Categories unlock autonomous sending only after 20 consecutive unedited approvals.
            Refunds, complaints, quotes, and custom projects stay hard-locked for human review.
          </p>
          {autonomy.map((a) => {
            const pct = Math.min(100, Math.round((a.consecutive_unchanged / a.threshold) * 100));
            return (
              <div key={a.category} className="list-item">
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <strong>{a.category}</strong>
                  <div className="row">
                    {a.hard_locked ? (
                      <span className="pill err">Safety Locked</span>
                    ) : a.eligible ? (
                      <button
                        className="btn primary"
                        type="button"
                        onClick={() => void toggleAutonomy(a.category, !a.auto_send_enabled)}
                      >
                        {a.auto_send_enabled ? "Auto-Send ON" : "Enable Auto-Send"}
                      </button>
                    ) : (
                      <span className="pill">
                        {a.consecutive_unchanged}/{a.threshold} streak
                      </span>
                    )}
                  </div>
                </div>
                <div className="progress-bar">
                  <div className="progress-fill" style={{ width: `${pct}%` }} />
                </div>
                {a.last_revoked_reason && (
                  <p className="muted" style={{ color: "var(--danger)", margin: 0 }}>
                    {a.last_revoked_reason}
                  </p>
                )}
              </div>
            );
          })}
        </div>

        <div className="card">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <h3 style={{ margin: 0 }}>Self-Improvement &amp; Prompt Versions</h3>
            {selected && (
              <button
                className="btn primary"
                type="button"
                disabled={busy}
                onClick={() => void refineFromFeedback(selected.predicted_category)}
              >
                Learn from {selected.predicted_category} Edits
              </button>
            )}
          </div>
          <p className="muted">
            Human edit reasons generate versioned prompt addenda with 1-click rollback.
          </p>
          {promptVersions.length === 0 ? (
            <p className="muted">No learned prompt refinements yet—edit a draft and click Learn.</p>
          ) : (
            promptVersions.slice(0, 5).map((pv) => (
              <div key={pv.id} className="list-item">
                <div className="row" style={{ justifyContent: "space-between" }}>
                  <strong>
                    {pv.category} · {pv.version}
                  </strong>
                  {pv.active ? (
                    <span className="pill ok">Active</span>
                  ) : (
                    <button
                      className="btn"
                      type="button"
                      onClick={() => void rollbackPrompt(pv.category, pv.id)}
                    >
                      Rollback to This
                    </button>
                  )}
                </div>
                <p style={{ margin: "4px 0" }}>{pv.instructions_addendum}</p>
                <p className="muted" style={{ margin: 0 }}>
                  {pv.rationale}
                </p>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
