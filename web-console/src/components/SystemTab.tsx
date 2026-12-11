"use client";

import { useEffect, useState } from "react";

interface ServiceUrls {
  task1: string;
  task2: string;
  task3: string;
}

export function SystemTab({ urls }: { urls: ServiceUrls }) {
  const [metrics, setMetrics] = useState<Array<Record<string, unknown>>>([]);
  const [kbStats, setKbStats] = useState<Record<string, unknown> | null>(null);

  useEffect(() => {
    void (async () => {
      try {
        const [h1, m1] = await Promise.all([
          fetch(`${urls.task1}/health`),
          fetch(`${urls.task1}/v1/metrics?tenant_id=brilliant_directories`),
        ]);
        if (h1.ok) setKbStats((await h1.json()) as Record<string, unknown>);
        if (m1.ok) {
          const data = (await m1.json()) as { breakdown?: Array<Record<string, unknown>> };
          setMetrics(data.breakdown ?? []);
        }
      } catch {
        // Offline handled via top status strip
      }
    })();
  }, [urls]);

  return (
    <div className="grid-2">
      <div className="card">
        <h2>Architecture &amp; API Integration</h2>
        <p className="muted">
          Strict separation of concerns across polyglot services:
        </p>
        <div className="list-item">
          <strong>Task 1 — Knowledge Brain (Python / FastAPI · Port 8001)</strong>
          <p className="muted" style={{ margin: "4px 0 0" }}>
            Polite sitemap ingestion, Claude Vision screenshot understanding, hybrid Vector + FTS5
            BM25 retrieval, citations, abstention, and human expert memory loop.
          </p>
        </div>
        <div className="list-item">
          <strong>Task 2 — Inbox Agent (TypeScript / Strict Mode · Port 8002)</strong>
          <p className="muted" style={{ margin: "4px 0 0" }}>
            Calls Task 1 via typed HTTP client. Classifies 7 email types, prevents unsafe promises
            and prompt injections, logs edit diffs, and tracks 20-consecutive-approval streaks.
          </p>
        </div>
        <div className="list-item">
          <strong>Task 3 — Meeting-to-Scope (Python / FastAPI · Port 8003)</strong>
          <p className="muted" style={{ margin: "4px 0 0" }}>
            5-agent pipeline calling Task 1 API to spot native settings before quoting custom code,
            with Low/Likely/High hour estimates, baseline diffing, and human approval gate.
          </p>
        </div>
      </div>

      <div className="card">
        <h2>Live Corpus &amp; Query Telemetry</h2>
        {kbStats ? (
          <div className="row" style={{ marginBottom: 12 }}>
            <span className="pill ok">Articles: {String(kbStats["active_articles"] ?? 0)}</span>
            <span className="pill">Chunks: {String(kbStats["active_chunks"] ?? 0)}</span>
            <span className="pill">Images: {String(kbStats["active_images"] ?? 0)}</span>
            <span className="pill warn">
              Open Escalations: {String(kbStats["open_escalations"] ?? 0)}
            </span>
          </div>
        ) : (
          <div className="alert warn">Start Task 1 on port 8001 to view live corpus telemetry.</div>
        )}

        <table className="tbl">
          <thead>
            <tr>
              <th>Status</th>
              <th>Count</th>
              <th>Avg Latency</th>
              <th>Total Cost</th>
            </tr>
          </thead>
          <tbody>
            {metrics.length === 0 ? (
              <tr>
                <td colSpan={4} className="muted">
                  No queries recorded yet.
                </td>
              </tr>
            ) : (
              metrics.map((row, idx) => (
                <tr key={idx}>
                  <td>{String(row["status"])}</td>
                  <td>{String(row["count"])}</td>
                  <td>{Math.round(Number(row["avg_latency_ms"] ?? 0))} ms</td>
                  <td>${Number(row["total_cost_usd"] ?? 0).toFixed(4)}</td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
