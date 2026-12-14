"use client";

import { useEffect, useState } from "react";
import { InboxTab } from "@/components/InboxTab";
import { KnowledgeTab } from "@/components/KnowledgeTab";
import { ScopeTab } from "@/components/ScopeTab";
import { SystemTab } from "@/components/SystemTab";

type TabId = "knowledge" | "inbox" | "scope" | "system";

const TASK1_URL =
  process.env.NEXT_PUBLIC_USE_DIRECT_URLS === "true"
    ? (process.env.NEXT_PUBLIC_TASK1_URL ?? "http://localhost:8001")
    : "/proxy/t1";
const TASK2_URL =
  process.env.NEXT_PUBLIC_USE_DIRECT_URLS === "true"
    ? (process.env.NEXT_PUBLIC_TASK2_URL ?? "http://localhost:8002")
    : "/proxy/t2";
const TASK3_URL =
  process.env.NEXT_PUBLIC_USE_DIRECT_URLS === "true"
    ? (process.env.NEXT_PUBLIC_TASK3_URL ?? "http://localhost:8003")
    : "/proxy/t3";

export default function HomePage() {
  const [tab, setTab] = useState<TabId>("knowledge");
  const [health, setHealth] = useState<{ t1: boolean; t2: boolean; t3: boolean }>({
    t1: false,
    t2: false,
    t3: false,
  });

  useEffect(() => {
    async function checkAll() {
      const check = async (url: string) => {
        try {
          const r = await fetch(`${url}/health`);
          return r.ok;
        } catch {
          return false;
        }
      };
      const [t1, t2, t3] = await Promise.all([check(TASK1_URL), check(TASK2_URL), check(TASK3_URL)]);
      setHealth({ t1, t2, t3 });
    }
    void checkAll();
    const timer = setInterval(() => {
      void checkAll();
    }, 5000);
    return () => clearInterval(timer);
  }, []);

  return (
    <main className="shell">
      <header className="topbar">
        <div className="brand">
          <h1>AI Tech Consultant Console</h1>
          <p>
            One shared Knowledge Brain (Python) powering the Inbox Agent (TypeScript) &amp;
            Meeting-to-Scope Studio (Python)
          </p>
        </div>
        <div className="health-strip">
          <span className={`pill ${health.t1 ? "ok" : "err"}`}>
            Task 1 KB (Python): {health.t1 ? "Online" : "Offline"}
          </span>
          <span className={`pill ${health.t2 ? "ok" : "err"}`}>
            Task 2 Inbox (TS): {health.t2 ? "Online" : "Offline"}
          </span>
          <span className={`pill ${health.t3 ? "ok" : "err"}`}>
            Task 3 Scope (Python): {health.t3 ? "Online" : "Offline"}
          </span>
        </div>
      </header>

      <nav className="tabs">
        <button
          className={`tab-btn ${tab === "knowledge" ? "active" : ""}`}
          onClick={() => setTab("knowledge")}
        >
          1. Knowledge Brain
        </button>
        <button
          className={`tab-btn ${tab === "inbox" ? "active" : ""}`}
          onClick={() => setTab("inbox")}
        >
          2. Inbox Agent
        </button>
        <button
          className={`tab-btn ${tab === "scope" ? "active" : ""}`}
          onClick={() => setTab("scope")}
        >
          3. Meeting to Scope
        </button>
        <button
          className={`tab-btn ${tab === "system" ? "active" : ""}`}
          onClick={() => setTab("system")}
        >
          4. Architecture &amp; Telemetry
        </button>
      </nav>

      {tab === "knowledge" && <KnowledgeTab baseUrl={TASK1_URL} />}
      {tab === "inbox" && <InboxTab baseUrl={TASK2_URL} />}
      {tab === "scope" && <ScopeTab baseUrl={TASK3_URL} />}
      {tab === "system" && <SystemTab urls={{ task1: TASK1_URL, task2: TASK2_URL, task3: TASK3_URL }} />}
    </main>
  );
}
