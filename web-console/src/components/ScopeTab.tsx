"use client";

import { useEffect, useState } from "react";

interface SampleMeeting {
  id: string;
  project_name: string;
  meeting_label: string;
  meeting_date: string;
  transcript_text: string;
}

interface ScopeRevision {
  revision_id: string;
  project_id: string;
  version: number;
  meeting_label: string;
  approval_status: "pending_approval" | "approved" | "rejected";
  is_approved_baseline: boolean;
  requirements: Array<{
    req_id: string;
    title: string;
    description: string;
    source_passages: string[];
    source_quote: string;
    status: string;
  }>;
  feasibility: Array<{
    req_id: string;
    classification: string;
    summary: string;
    cited_urls: string[];
    estimated_hours_saved: number;
  }>;
  scope_of_work: {
    project_objective: string;
    proposed_solution: string;
    explicit_exclusions: string[];
    acceptance_criteria?: string[];
  };
  estimate: {
    tasks: Array<{
      task_id: string;
      req_id: string;
      task_name: string;
      work_type: string;
      low_hours: number;
      likely_hours: number;
      high_hours: number;
    }>;
    total_low_hours: number;
    total_likely_hours: number;
    total_high_hours: number;
    currency: string;
    estimated_cost_likely: number;
    hours_saved_via_existing_features: number;
    cost_saved_via_existing_features: number;
  };
  proposal: {
    executive_summary: string;
    effort_and_pricing_summary: string;
    approval_and_next_steps: string;
  };
  clarifying_questions: string[];
  change_report: {
    baseline_version: number;
    new_version: number;
    summary: string;
    net_hour_delta_likely: number;
    net_cost_delta_likely: number;
    out_of_scope_count: number;
    changes: Array<{
      change_type: string;
      req_id: string;
      title: string;
      details: string;
      hour_delta_likely: number;
      requires_change_order: boolean;
    }>;
  } | null;
}

export function ScopeTab({ baseUrl }: { baseUrl: string }) {
  const [samples, setSamples] = useState<SampleMeeting[]>([]);
  const [projectName, setProjectName] = useState("MetroPro Directory Modernization");
  const [meetingLabel, setMeetingLabel] = useState("Meeting A — Initial Discovery");
  const [transcript, setTranscript] = useState("");
  const [activeProjectId, setActiveProjectId] = useState<string>("");
  const [revision, setRevision] = useState<ScopeRevision | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void (async () => {
      try {
        const res = await fetch(`${baseUrl}/v1/sample-meetings`);
        if (res.ok) {
          const data = (await res.json()) as { items: SampleMeeting[] };
          setSamples(data.items);
          if (data.items[0]) {
            setProjectName(data.items[0].project_name);
            setMeetingLabel(data.items[0].meeting_label);
            setTranscript(data.items[0].transcript_text);
          }
        }
      } catch {
        setError("Meeting-to-Scope service unavailable.");
      }
    })();
  }, [baseUrl]);

  async function runPipeline(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await fetch(`${baseUrl}/v1/transcripts/process`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          project_id: activeProjectId || null,
          project_name: projectName,
          tenant_id: "brilliant_directories",
          meeting_label: meetingLabel,
          transcript_text: transcript,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const rev = (await res.json()) as ScopeRevision;
      setRevision(rev);
      setActiveProjectId(rev.project_id);
    } catch (err) {
      setError(`Pipeline failed: ${err instanceof Error ? err.message : "error"}`);
    } finally {
      setBusy(false);
    }
  }

  async function decideApproval(decision: "approve" | "reject") {
    if (!revision) return;
    const res = await fetch(`${baseUrl}/v1/revisions/${revision.revision_id}/decide`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        decision,
        reviewer: "senior_consultant",
        notes: decision === "approve" ? "Approved baseline" : "Needs rework",
      }),
    });
    if (res.ok) {
      setRevision((await res.json()) as ScopeRevision);
    }
  }

  return (
    <div className="grid-2">
      <div>
        <div className="card">
          <h2>Meeting to Scope of Work (Task 3 — Python)</h2>
          <p className="muted">
            5-agent pipeline calling Task 1 Knowledge Brain to catch built-in settings before
            quoting custom development, plus baseline-locked follow-up change tracking.
          </p>
          <div className="row" style={{ marginBottom: 10 }}>
            {samples.map((s) => (
              <button
                key={s.id}
                className="btn"
                type="button"
                onClick={() => {
                  setProjectName(s.project_name);
                  setMeetingLabel(s.meeting_label);
                  setTranscript(s.transcript_text);
                  if (s.id !== "MTG-C") setActiveProjectId("");
                }}
              >
                Load {s.id}
              </button>
            ))}
            <label className="btn" style={{ cursor: "pointer" }}>
              Upload .txt/.md
              <input
                type="file"
                accept=".txt,.md"
                style={{ display: "none" }}
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (!file) return;
                  void file.text().then((txt) => setTranscript(txt));
                }}
              />
            </label>
          </div>

          <form onSubmit={runPipeline}>
            <div className="row" style={{ marginBottom: 8 }}>
              <input
                className="input"
                style={{ flex: 1 }}
                value={projectName}
                onChange={(e) => setProjectName(e.target.value)}
                placeholder="Project name"
              />
              <input
                className="input"
                style={{ flex: 1 }}
                value={meetingLabel}
                onChange={(e) => setMeetingLabel(e.target.value)}
                placeholder="Meeting label"
              />
            </div>
            {activeProjectId && (
              <p className="muted" style={{ margin: "0 0 6px" }}>
                Linked Project ID: <strong>{activeProjectId}</strong> (follow-up will diff against
                approved baseline)
              </p>
            )}
            <textarea
              className="textarea"
              style={{ minHeight: 200 }}
              value={transcript}
              onChange={(e) => setTranscript(e.target.value)}
            />
            <div className="row" style={{ marginTop: 10 }}>
              <button className="btn primary" type="submit" disabled={busy}>
                {busy ? "Running 5 Agents..." : "Generate Scope, Estimate & Proposal"}
              </button>
              {activeProjectId && (
                <button
                  className="btn"
                  type="button"
                  onClick={() => setActiveProjectId("")}
                >
                  Start Fresh Project
                </button>
              )}
            </div>
          </form>
          {error && <div className="alert err">{error}</div>}
        </div>
      </div>

      <div>
        {revision && (
          <>
            <div className="card">
              <div className="row" style={{ justifyContent: "space-between" }}>
                <h3 style={{ margin: 0 }}>
                  Revision v{revision.version} — {revision.meeting_label}
                </h3>
                <span
                  className={`pill ${
                    revision.approval_status === "approved"
                      ? "ok"
                      : revision.approval_status === "rejected"
                        ? "err"
                        : "warn"
                  }`}
                >
                  {revision.approval_status}
                  {revision.is_approved_baseline ? " (Baseline)" : ""}
                </span>
              </div>
              <div className="row" style={{ marginTop: 10 }}>
                <button
                  className="btn success"
                  type="button"
                  onClick={() => void decideApproval("approve")}
                >
                  Approve as Baseline
                </button>
                <button
                  className="btn danger"
                  type="button"
                  onClick={() => void decideApproval("reject")}
                >
                  Reject Revision
                </button>
              </div>
              <div className="alert ok" style={{ marginTop: 10 }}>
                <strong>Native Settings Savings:</strong> ~
                {revision.estimate.hours_saved_via_existing_features}h (
                {revision.estimate.cost_saved_via_existing_features.toFixed(2)}{" "}
                {revision.estimate.currency}) saved via existing product features verified by Task
                1!
              </div>
            </div>

            {revision.change_report && (
              <div className="card">
                <h3>Follow-Up Diff vs Approved Baseline v{revision.change_report.baseline_version}</h3>
                <p>{revision.change_report.summary}</p>
                {revision.change_report.changes.map((c, i) => (
                  <div key={`${c.req_id}-${i}`} className="list-item">
                    <div className="row" style={{ justifyContent: "space-between" }}>
                      <strong>
                        {c.req_id}: {c.title}
                      </strong>
                      <span
                        className={`pill ${
                          c.change_type === "out_of_scope" || c.change_type === "removed"
                            ? "err"
                            : "warn"
                        }`}
                      >
                        {c.change_type} ({c.hour_delta_likely >= 0 ? "+" : ""}
                        {c.hour_delta_likely}h)
                      </span>
                    </div>
                    <p className="muted" style={{ margin: "4px 0 0" }}>
                      {c.details}
                    </p>
                  </div>
                ))}
              </div>
            )}

            <div className="card">
              <h3>Requirements &amp; Task 1 Feasibility ({revision.requirements.length})</h3>
              {revision.requirements.map((r) => {
                const feas = revision.feasibility.find((f) => f.req_id === r.req_id);
                return (
                  <div key={r.req_id} className="list-item">
                    <div className="row" style={{ justifyContent: "space-between" }}>
                      <strong>
                        {r.req_id}: {r.title}
                      </strong>
                      <span className="pill">{feas?.classification ?? "pending"}</span>
                    </div>
                    <p className="muted" style={{ margin: "4px 0" }}>
                      Passages: {r.source_passages.join(", ")} — {feas?.summary}
                    </p>
                  </div>
                );
              })}
            </div>

            <div className="card">
              <h3>Task Estimate &amp; Proposal</h3>
              <p>
                <strong>Effort:</strong> {revision.estimate.total_low_hours}h low /{" "}
                <strong>{revision.estimate.total_likely_hours}h likely</strong> /{" "}
                {revision.estimate.total_high_hours}h high ({revision.estimate.estimated_cost_likely}{" "}
                {revision.estimate.currency})
              </p>
              <table className="tbl">
                <thead>
                  <tr>
                    <th>Task</th>
                    <th>Type</th>
                    <th>Low / Likely / High</th>
                  </tr>
                </thead>
                <tbody>
                  {revision.estimate.tasks.map((t) => (
                    <tr key={t.task_id}>
                      <td>{t.task_name}</td>
                      <td>{t.work_type}</td>
                      <td>
                        {t.low_hours}h / {t.likely_hours}h / {t.high_hours}h
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="list-item" style={{ marginTop: 10 }}>
                <strong>Client Proposal Executive Summary</strong>
                <p style={{ marginBottom: 6 }}>{revision.proposal.executive_summary}</p>
                <p className="muted" style={{ margin: 0 }}>
                  {revision.proposal.effort_and_pricing_summary}
                </p>
              </div>
              {revision.clarifying_questions.length > 0 && (
                <div className="list-item" style={{ marginTop: 8 }}>
                  <strong>Senior Consultant Clarifying Questions</strong>
                  <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
                    {revision.clarifying_questions.map((q, idx) => (
                      <li key={idx} className="muted">
                        {q}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {revision.scope_of_work.explicit_exclusions.length > 0 && (
                <div className="list-item" style={{ marginTop: 8 }}>
                  <strong>Explicit Exclusions</strong>
                  <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
                    {revision.scope_of_work.explicit_exclusions.map((ex, idx) => (
                      <li key={idx} className="muted">
                        {ex}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
