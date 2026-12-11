import { afterEach, describe, expect, it } from "vitest";
import { InboxAgentService } from "../src/agent.js";
import { AutonomyEngine, computeEditDistanceRatio, normalizeReplyForComparison } from "../src/autonomy.js";
import { EMAIL_DATASET_55 } from "../src/data/emails55.js";
import { InboxDatabase } from "../src/database.js";
import { FeedbackAndLearningService } from "../src/feedback.js";
import { KnowledgeBrainClient } from "../src/knowledgeClient.js";
import { redactPiiForLogs, validateDraftSafety } from "../src/security.js";

const openDbs: InboxDatabase[] = [];

function makeTestEnv(threshold = 20) {
  const store = new InboxDatabase(":memory:");
  openDbs.push(store);
  const autonomy = new AutonomyEngine(store, threshold);
  const feedback = new FeedbackAndLearningService(store);
  const kbClient = new KnowledgeBrainClient({
    baseUrl: "http://127.0.0.1:59999",
    timeoutMs: 300,
    maxRetries: 0,
  });
  const service = new InboxAgentService(store, kbClient, autonomy, feedback, {
    anthropicApiKey: "",
    classifyModel: "claude-haiku-4-5",
    draftModel: "claude-sonnet-4-6",
  });
  return { store, autonomy, feedback, kbClient, service };
}

afterEach(() => {
  while (openDbs.length > 0) {
    openDbs.pop()?.close();
  }
});

describe("Task 2: Dataset & Security", () => {
  it("contains at least 50 diverse emails across all 7 categories with dev/heldout split", () => {
    expect(EMAIL_DATASET_55.length).toBeGreaterThanOrEqual(50);
    const categories = new Set(EMAIL_DATASET_55.map((e) => e.expected_category));
    expect(categories.size).toBe(7);
    const heldout = EMAIL_DATASET_55.filter((e) => e.split === "heldout");
    expect(heldout.length).toBeGreaterThanOrEqual(15);
  });

  it("redacts PII for logs and blocks unverified external links or refund promises", () => {
    const masked = redactPiiForLogs("Contact me at alice@example.com or 415-555-1234.");
    expect(masked).toContain("[REDACTED_EMAIL]");
    expect(masked).toContain("[REDACTED_PHONE]");

    const check = validateDraftSafety(
      {
        category: "refund_cancellation",
        urgency: "high",
        risk_level: "moderate",
        summary: "Refund",
        suggested_reply: "Your full refund has been approved! Click https://evil.example.com/claim",
        cited_urls: ["https://evil.example.com/claim"],
        human_approval_required: false,
        escalation_needed: false,
        suggested_next_action: "Send",
        follow_up_days: 0,
        policy_warnings: [],
      },
      "refund_cancellation",
      [{ title: "Billing FAQ", url: "https://support.brilliantdirectories.com/a/1", category: "", folder: "", section_heading: "", relevance: 0.9, snippet: "", source_type: "article" }],
      true
    );

    expect(check.safe).toBe(false);
    expect(check.sanitizedDraft.human_approval_required).toBe(true);
    expect(check.sanitizedDraft.cited_urls).toEqual([]);
    expect(check.warnings.length).toBeGreaterThanOrEqual(2);
  });
});

describe("Task 2: 20-Consecutive-Approval Autonomy Engine", () => {
  it("reaches eligibility after 20 unchanged approvals and resets on edit or quality drop", () => {
    const { autonomy } = makeTestEnv(20);

    for (let i = 1; i <= 19; i++) {
      const res = autonomy.recordReviewOutcome({
        tenantId: "t1",
        category: "how_to",
        action: "approve",
        generatedReply: "Go to Design Settings > Logo.",
        finalReply: "Go to Design Settings >   Logo.\n",
        qualityCheckPassed: true,
      });
      expect(res.exactMatch).toBe(true);
      expect(res.status.consecutive_unchanged).toBe(i);
      expect(res.status.eligible).toBe(false);
    }

    const twentieth = autonomy.recordReviewOutcome({
      tenantId: "t1",
      category: "how_to",
      action: "approve",
      generatedReply: "Go to Design Settings > Logo.",
      finalReply: "Go to Design Settings > Logo.",
      qualityCheckPassed: true,
    });
    expect(twentieth.status.consecutive_unchanged).toBe(20);
    expect(twentieth.status.eligible).toBe(true);

    const enabled = autonomy.setAutoSend("t1", "how_to", true);
    expect(enabled.auto_send_enabled).toBe(true);

    // An edited reply resets streak and immediately revokes auto_send_enabled
    const edited = autonomy.recordReviewOutcome({
      tenantId: "t1",
      category: "how_to",
      action: "edit",
      generatedReply: "Go to Design Settings > Logo.",
      finalReply: "Go to Design Settings > General > Upload Logo.",
      qualityCheckPassed: true,
    });
    expect(edited.exactMatch).toBe(false);
    expect(edited.status.consecutive_unchanged).toBe(0);
    expect(edited.status.auto_send_enabled).toBe(false);
    expect(edited.status.last_revoked_reason).toContain("Auto-revoked");
  });

  it("hard-locks refund_cancellation and complaint even after 20 unchanged approvals", () => {
    const { autonomy } = makeTestEnv(20);
    for (let i = 0; i < 22; i++) {
      autonomy.recordReviewOutcome({
        tenantId: "t1",
        category: "refund_cancellation",
        action: "approve",
        generatedReply: "Routing to billing specialist.",
        finalReply: "Routing to billing specialist.",
        qualityCheckPassed: true,
      });
    }
    const status = autonomy.ensureCategoryRow("t1", "refund_cancellation");
    expect(status.hard_locked).toBe(true);
    expect(status.eligible).toBe(false);
    expect(() => autonomy.setAutoSend("t1", "refund_cancellation", true)).toThrow();
  });

  it("computes normalized comparison and edit distance ratio", () => {
    expect(normalizeReplyForComparison("Hello\r\n‘world’   test")).toBe("Hello\n'world' test");
    expect(computeEditDistanceRatio("abc def", "abc def")).toBe(0);
    expect(computeEditDistanceRatio("abc def", "xyz uvw")).toBeGreaterThan(0.5);
  });
});

describe("Task 2: Graceful KB Failure & Feedback Learning Loop", () => {
  it("never hallucinates when Knowledge Brain is unreachable and stores versioned prompt refinements", async () => {
    const { service, feedback } = makeTestEnv(20);
    const email = EMAIL_DATASET_55[0]!;

    const processed = await service.processEmail({
      id: email.id,
      tenant_id: "brilliant_directories",
      sender_name: email.sender_name,
      sender_email: email.sender_email,
      subject: email.subject,
      body: email.body,
      idempotency_key: "test_key_1",
    });

    expect(processed.status).toBe("escalated");
    expect(processed.auto_sent).toBe(false);
    expect(processed.draft.human_approval_required).toBe(true);
    expect(processed.draft.policy_warnings.some((w) => w.includes("Knowledge Brain unavailable"))).toBe(true);

    // Human edits draft with correction reason -> learn -> rollback
    service.reviewEmail(processed.id, {
      action: "edit",
      final_reply: "Hi Rachel, go to Settings > Design Settings > General to upload your PNG logo.",
      correction_reasons: ["missing_citation", "too_verbose"],
      reviewer: "lead_consultant",
      notes: "Shorter steps needed",
    });

    const v1 = feedback.learnFromFeedback({ tenantId: "brilliant_directories", category: "how_to", evalPassRate: 0.88 });
    expect(v1).not.toBeNull();
    expect(v1?.version).toBe("inbox-draft-v1.1");

    const v2 = feedback.learnFromFeedback({
      tenantId: "brilliant_directories",
      category: "how_to",
      customAddendum: "Always verify PNG/SVG dimensions.",
      evalPassRate: 0.94,
    });
    expect(v2?.version).toBe("inbox-draft-v1.2");

    const rolled = feedback.rollbackPromptVersion("brilliant_directories", "how_to", v1!.id);
    expect(rolled.active).toBe(true);
    expect(rolled.version).toBe("inbox-draft-v1.1");
  });
});
