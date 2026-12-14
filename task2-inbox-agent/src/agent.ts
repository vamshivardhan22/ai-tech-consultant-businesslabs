import crypto from "node:crypto";
import Anthropic from "@anthropic-ai/sdk";
import type { AutonomyEngine } from "./autonomy.js";
import { nowIso, type InboxDatabase } from "./database.js";
import type { FeedbackAndLearningService } from "./feedback.js";
import type { KnowledgeBrainClient, KnowledgeQueryResult } from "./knowledgeClient.js";
import { invokeStructuredLlmTool, resolveLlmTarget } from "./llmRouter.js";
import {
  buildDraftSystemPrompt,
  CLASSIFY_SYSTEM_PROMPT,
  CLASSIFY_TOOL,
  DRAFT_TOOL,
} from "./prompts.js";
import { redactPiiForLogs, validateDraftSafety, wrapUntrustedEmail } from "./security.js";
import {
  ClassificationOutputSchema,
  HIGH_RISK_LOCKED_CATEGORIES,
  StructuredDraftSchema,
  type ClassificationOutput,
  type EmailCategory,
  type HumanReviewAction,
  type IncomingEmailInput,
  type StructuredDraft,
} from "./types.js";

export interface InboxAgentConfig {
  anthropicApiKey: string;
  classifyModel: string;
  draftModel: string;
  compatApiKey?: string;
  compatBaseUrl?: string;
  compatDefaultModel?: string;
  compatFastModel?: string;
}

export interface ProcessedEmailRecord {
  id: string;
  tenant_id: string;
  sender_name: string;
  subject: string;
  body: string;
  classification: ClassificationOutput;
  kb_result: KnowledgeQueryResult;
  draft: StructuredDraft;
  status: "pending_review" | "auto_sent" | "sent" | "escalated" | "rejected";
  auto_sent: boolean;
  model_used: string;
  prompt_version: string;
  latency_ms: number;
  cost_usd: number;
  created_at: string;
}

export class InboxAgentService {
  private readonly anthropic: Anthropic | null;

  constructor(
    private readonly store: InboxDatabase,
    private readonly kbClient: KnowledgeBrainClient,
    private readonly autonomy: AutonomyEngine,
    private readonly feedback: FeedbackAndLearningService,
    private readonly config: InboxAgentConfig
  ) {
    this.anthropic = config.anthropicApiKey
      ? new Anthropic({ apiKey: config.anthropicApiKey })
      : null;
  }

  async processEmail(
    input: IncomingEmailInput,
    opts?: { classifyModelOverride?: string; draftModelOverride?: string }
  ): Promise<ProcessedEmailRecord> {
    const t0 = Date.now();
    const tenantId = input.tenant_id;

    // Idempotency guard against duplicate ingestion
    if (input.idempotency_key) {
      const existing = this.store.db
        .prepare("SELECT * FROM emails WHERE idempotency_key = ?")
        .get(input.idempotency_key) as Record<string, unknown> | undefined;
      if (existing) {
        return this.hydrateEmailRow(existing);
      }
    }

    const emailId = input.id ?? `eml_${crypto.randomBytes(6).toString("hex")}`;
    const classifyModel = opts?.classifyModelOverride ?? this.config.classifyModel;
    const draftModel = opts?.draftModelOverride ?? this.config.draftModel;

    let totalCost = 0;

    // 1. Classify email intent, urgency, and risk
    const clsRes = await this.classifyEmail(input, classifyModel);
    totalCost += clsRes.costUsd;
    const classification = clsRes.output;

    // 2. Query Task 1 Knowledge Brain API (strictly over HTTP, never duplicating KB code)
    const kbResult = await this.kbClient.query({
      question: classification.kb_query || `${input.subject}\n${input.body.slice(0, 400)}`,
      tenantId,
      context: `Email category: ${classification.category}; Subject: ${input.subject}`,
      requestId: emailId,
      autoEscalate: true,
    });

    // 3. Generate grounded structured draft using learned prompt version
    const { version: promptVersion, addendum } = this.feedback.getActivePromptAddendum(
      tenantId,
      classification.category
    );
    const draftRes = await this.generateDraft({
      input,
      classification,
      kbResult,
      addendum,
      model: draftModel,
    });
    totalCost += draftRes.costUsd;

    const sources = kbResult.data?.sources ?? [];
    const kbAvailable = kbResult.available && kbResult.data?.status !== "error";

    // 4. Safety & link validation
    const safety = validateDraftSafety(
      draftRes.draft,
      classification.category,
      sources,
      kbAvailable
    );
    const finalDraft = safety.sanitizedDraft;

    // 5. Check whether category is eligible & enabled for autonomous sending
    const autonomyState = this.autonomy.ensureCategoryRow(tenantId, classification.category);
    const canAutoSend =
      autonomyState.auto_send_enabled &&
      autonomyState.eligible &&
      !autonomyState.hard_locked &&
      !HIGH_RISK_LOCKED_CATEGORIES.has(classification.category) &&
      !finalDraft.human_approval_required &&
      !finalDraft.escalation_needed &&
      safety.safe &&
      kbAvailable &&
      kbResult.data?.status === "answered";

    const status: ProcessedEmailRecord["status"] = canAutoSend
      ? "auto_sent"
      : finalDraft.escalation_needed
        ? "escalated"
        : "pending_review";

    const latencyMs = Date.now() - t0;
    const now = nowIso();
    const modelSummary = `${clsRes.modelUsed} -> ${draftRes.modelUsed}`;

    this.store.db
      .prepare(
        `INSERT INTO emails
         (id, tenant_id, sender_name, sender_email_redacted, subject, body, thread_id,
          idempotency_key, predicted_category, urgency, risk_level, intent_summary,
          kb_status, retrieved_sources_json, generated_draft_json, status, auto_sent,
          model_used, prompt_version, latency_ms, cost_usd, created_at, updated_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`
      )
      .run(
        emailId,
        tenantId,
        input.sender_name,
        redactPiiForLogs(input.sender_email),
        input.subject,
        input.body,
        input.thread_id ?? null,
        input.idempotency_key ?? null,
        classification.category,
        classification.urgency,
        classification.risk_level,
        classification.intent_summary,
        kbResult.available ? (kbResult.data?.status ?? "error") : "unavailable",
        JSON.stringify(sources),
        JSON.stringify(finalDraft),
        status,
        canAutoSend ? 1 : 0,
        modelSummary,
        promptVersion,
        latencyMs,
        Number(totalCost.toFixed(6)),
        now,
        now
      );

    return {
      id: emailId,
      tenant_id: tenantId,
      sender_name: input.sender_name,
      subject: input.subject,
      body: input.body,
      classification,
      kb_result: kbResult,
      draft: finalDraft,
      status,
      auto_sent: canAutoSend,
      model_used: modelSummary,
      prompt_version: promptVersion,
      latency_ms: latencyMs,
      cost_usd: Number(totalCost.toFixed(6)),
      created_at: now,
    };
  }

  reviewEmail(emailId: string, review: HumanReviewAction): Record<string, unknown> {
    if (review.idempotency_key) {
      const dup = this.store.db
        .prepare("SELECT * FROM feedback_events WHERE idempotency_key = ?")
        .get(review.idempotency_key) as Record<string, unknown> | undefined;
      if (dup) {
        return { deduplicated: true, feedback_event: dup };
      }
    }

    const row = this.store.db
      .prepare("SELECT * FROM emails WHERE id = ?")
      .get(emailId) as Record<string, unknown> | undefined;
    if (!row) {
      throw new Error(`Email '${emailId}' not found.`);
    }

    const tenantId = String(row["tenant_id"]);
    const category = String(row["predicted_category"]) as EmailCategory;
    const draft = JSON.parse(String(row["generated_draft_json"])) as StructuredDraft;
    const generatedReply = draft.suggested_reply;
    const finalReply =
      review.action === "approve"
        ? (review.final_reply ?? generatedReply)
        : (review.final_reply ?? "");

    if ((review.action === "edit" || review.action === "reject") && !finalReply.trim()) {
      throw new Error("final_reply is required when editing or rejecting a draft.");
    }

    const qualityPassed =
      review.action === "approve" && review.correction_reasons.length === 0;

    const outcome = this.autonomy.recordReviewOutcome({
      tenantId,
      category,
      action: review.action,
      generatedReply,
      finalReply,
      qualityCheckPassed: qualityPassed,
    });

    const feedbackId = `fb_${crypto.randomBytes(6).toString("hex")}`;
    const now = nowIso();
    this.store.db
      .prepare(
        `INSERT INTO feedback_events
         (id, email_id, tenant_id, category, action, generated_reply, final_reply,
          exact_match, edit_distance_ratio, correction_reasons_json, notes, reviewer,
          model_used, prompt_version, idempotency_key, created_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`
      )
      .run(
        feedbackId,
        emailId,
        tenantId,
        category,
        review.action,
        generatedReply,
        finalReply,
        outcome.exactMatch ? 1 : 0,
        outcome.editDistanceRatio,
        JSON.stringify(review.correction_reasons),
        review.notes,
        review.reviewer,
        String(row["model_used"]),
        String(row["prompt_version"]),
        review.idempotency_key ?? null,
        now
      );

    const nextEmailStatus =
      review.action === "escalate"
        ? "escalated"
        : review.action === "reject"
          ? "rejected"
          : "sent";

    this.store.db
      .prepare("UPDATE emails SET status = ?, updated_at = ? WHERE id = ?")
      .run(nextEmailStatus, now, emailId);

    return {
      feedback_id: feedbackId,
      email_id: emailId,
      email_status: nextEmailStatus,
      exact_match: outcome.exactMatch,
      edit_distance_ratio: outcome.editDistanceRatio,
      autonomy_status: outcome.status,
    };
  }

  listEmails(tenantId: string, limit = 100): Array<Record<string, unknown>> {
    const rows = this.store.db
      .prepare("SELECT * FROM emails WHERE tenant_id = ? ORDER BY created_at DESC LIMIT ?")
      .all(tenantId, limit) as Array<Record<string, unknown>>;
    return rows.map((r) => ({
      ...r,
      retrieved_sources: JSON.parse(String(r["retrieved_sources_json"] ?? "[]")),
      draft: JSON.parse(String(r["generated_draft_json"] ?? "{}")),
    }));
  }

  private async classifyEmail(
    input: IncomingEmailInput,
    model: string
  ): Promise<{ output: ClassificationOutput; costUsd: number; modelUsed: string }> {
    const target = resolveLlmTarget({
      requestedModel: model,
      anthropicKey: this.config.anthropicApiKey,
      compatKey: this.config.compatApiKey ?? "",
      defaultCompatModel: this.config.compatDefaultModel ?? "llama-3.3-70b-versatile",
      fastCompatModel: this.config.compatFastModel ?? "llama-3.1-8b-instant",
    });
    if (target.provider === "none") {
      return { output: heuristicClassify(input), costUsd: 0, modelUsed: "heuristic" };
    }

    const userText = `${wrapUntrustedEmail(input.subject, input.body, input.sender_name)}\n\nClassify this email via submit_email_classification.`;
    const res = await invokeStructuredLlmTool({
      provider: target.provider,
      modelId: target.modelId,
      anthropicClient: this.anthropic,
      compatApiKey: this.config.compatApiKey ?? "",
      compatBaseUrl: this.config.compatBaseUrl ?? "https://integrate.api.nvidia.com/v1",
      systemPrompt: CLASSIFY_SYSTEM_PROMPT,
      userText,
      tool: CLASSIFY_TOOL,
      maxTokens: 400,
      temperature: 0,
    });

    const parsed = ClassificationOutputSchema.safeParse(res.payload);
    if (!parsed.success) {
      return { output: heuristicClassify(input), costUsd: res.costUsd, modelUsed: res.modelUsed };
    }
    return { output: parsed.data, costUsd: res.costUsd, modelUsed: res.modelUsed };
  }

  private async generateDraft(params: {
    input: IncomingEmailInput;
    classification: ClassificationOutput;
    kbResult: KnowledgeQueryResult;
    addendum: string;
    model: string;
  }): Promise<{ draft: StructuredDraft; costUsd: number; modelUsed: string }> {
    const { input, classification, kbResult, addendum, model } = params;

    // Failure state when Knowledge Brain service itself is unreachable
    if (!kbResult.available || !kbResult.data) {
      return {
        costUsd: 0,
        modelUsed: "kb-unavailable-fallback",
        draft: {
          category: classification.category,
          urgency: classification.urgency,
          risk_level: "high",
          summary: classification.intent_summary,
          suggested_reply:
            `Hi ${input.sender_name},\n\nThank you for reaching out. Our Knowledge Brain service is temporarily unavailable to verify the exact product steps, so I am routing your request to a human specialist to ensure you receive accurate guidance.\n\nBest regards,\nSupport Team`,
          cited_urls: [],
          human_approval_required: true,
          escalation_needed: true,
          suggested_next_action: `Retry Knowledge Brain query or assign to product specialist (${kbResult.error ?? "KB unavailable"}).`,
          follow_up_days: 1,
          policy_warnings: [`Knowledge Brain unavailable: ${kbResult.error ?? "connection error"}`],
        },
      };
    }

    const target = resolveLlmTarget({
      requestedModel: model,
      anthropicKey: this.config.anthropicApiKey,
      compatKey: this.config.compatApiKey ?? "",
      defaultCompatModel: this.config.compatDefaultModel ?? "llama-3.3-70b-versatile",
      fastCompatModel: this.config.compatFastModel ?? "llama-3.1-8b-instant",
    });

    if (target.provider === "none") {
      const kbData = kbResult.data;
      const isAnswered = kbData.status === "answered";
      const cited = kbData.sources.slice(0, 2).map((s) => s.url);
      return {
        costUsd: 0,
        modelUsed: "template-fallback",
        draft: {
          category: classification.category,
          urgency: classification.urgency,
          risk_level: classification.risk_level,
          summary: classification.intent_summary,
          suggested_reply: isAnswered
            ? `Hi ${input.sender_name},\n\n${kbData.answer}\n\nReference: ${cited.join(", ")}\n\nBest regards,\nSupport Team`
            : `Hi ${input.sender_name},\n\nThanks for your message. I could not verify a complete answer in our documentation yet, so I have escalated this to our product specialist for review.\n\nBest regards,\nSupport Team`,
          cited_urls: cited,
          human_approval_required:
            !isAnswered || HIGH_RISK_LOCKED_CATEGORIES.has(classification.category),
          escalation_needed: !isAnswered,
          suggested_next_action: isAnswered ? "Review and send" : "Resolve Task 1 escalation",
          follow_up_days: classification.category === "follow_up" ? 1 : 0,
          policy_warnings: ["No LLM API key configured; deterministic template fallback used."],
        },
      };
    }

    const kbData = kbResult.data;
    const evidenceText = [
      "<knowledge_brain_evidence>",
      `Status: ${kbData.status}`,
      `Confidence: ${kbData.confidence}`,
      `Answer Summary: ${kbData.answer}`,
      ...kbData.sources.map(
        (s, i) => `Source ${i + 1}: [${s.title}](${s.url}) (relevance=${s.relevance})\nSnippet: ${s.snippet}`
      ),
      "</knowledge_brain_evidence>",
    ].join("\n");

    const prompt = [
      wrapUntrustedEmail(input.subject, input.body, input.sender_name),
      `Classification: category=${classification.category}, urgency=${classification.urgency}, risk=${classification.risk_level}`,
      evidenceText,
      "Write the draft reply and call submit_email_draft.",
    ].join("\n\n");

    const res = await invokeStructuredLlmTool({
      provider: target.provider,
      modelId: target.modelId,
      anthropicClient: this.anthropic,
      compatApiKey: this.config.compatApiKey ?? "",
      compatBaseUrl: this.config.compatBaseUrl ?? "https://integrate.api.nvidia.com/v1",
      systemPrompt: buildDraftSystemPrompt(addendum),
      userText: prompt,
      tool: DRAFT_TOOL,
      maxTokens: 900,
      temperature: 0.1,
    });

    const rawPayload = res.payload ?? {};
    const normalizedPayload: Record<string, unknown> = {
      category: rawPayload["category"] ?? classification.category,
      urgency: rawPayload["urgency"] ?? classification.urgency,
      risk_level: rawPayload["risk_level"] ?? classification.risk_level,
      summary: rawPayload["summary"] ?? classification.intent_summary,
      suggested_reply: rawPayload["suggested_reply"],
      cited_urls: Array.isArray(rawPayload["cited_urls"]) ? rawPayload["cited_urls"] : [],
      human_approval_required:
        typeof rawPayload["human_approval_required"] === "boolean"
          ? rawPayload["human_approval_required"]
          : true,
      escalation_needed:
        typeof rawPayload["escalation_needed"] === "boolean"
          ? rawPayload["escalation_needed"]
          : kbData.status !== "answered",
      suggested_next_action:
        rawPayload["suggested_next_action"] ?? "Review draft and confirm reply before sending.",
      follow_up_days:
        typeof rawPayload["follow_up_days"] === "number" ? rawPayload["follow_up_days"] : 1,
      policy_warnings: Array.isArray(rawPayload["policy_warnings"])
        ? rawPayload["policy_warnings"]
        : [],
    };
    const parsed = StructuredDraftSchema.safeParse(normalizedPayload);
    if (!parsed.success) {
      throw new Error(`Structured draft validation failed: ${parsed.error.message}`);
    }
    return { draft: parsed.data, costUsd: res.costUsd, modelUsed: res.modelUsed };
  }

  private hydrateEmailRow(row: Record<string, unknown>): ProcessedEmailRecord {
    const draft = JSON.parse(String(row["generated_draft_json"])) as StructuredDraft;
    const sources = JSON.parse(String(row["retrieved_sources_json"])) as KnowledgeQueryResult["data"] extends infer T
      ? T extends { sources: infer S }
        ? S
        : never
      : never;
    const kbStatus = String(row["kb_status"]);
    return {
      id: String(row["id"]),
      tenant_id: String(row["tenant_id"]),
      sender_name: String(row["sender_name"]),
      subject: String(row["subject"]),
      body: String(row["body"]),
      classification: {
        category: String(row["predicted_category"]) as EmailCategory,
        urgency: String(row["urgency"]) as ClassificationOutput["urgency"],
        risk_level: String(row["risk_level"]) as ClassificationOutput["risk_level"],
        intent_summary: String(row["intent_summary"]),
        kb_query: String(row["subject"]),
        contains_commercial_or_policy_ask: HIGH_RISK_LOCKED_CATEGORIES.has(
          String(row["predicted_category"]) as EmailCategory
        ),
      },
      kb_result: {
        available: kbStatus !== "unavailable",
        data: null,
        error: kbStatus === "unavailable" ? "Previously unavailable" : null,
      },
      draft: {
        ...draft,
        cited_urls: draft.cited_urls ?? sources.map(() => "").filter(Boolean),
      },
      status: String(row["status"]) as ProcessedEmailRecord["status"],
      auto_sent: Boolean(row["auto_sent"]),
      model_used: String(row["model_used"]),
      prompt_version: String(row["prompt_version"]),
      latency_ms: Number(row["latency_ms"] ?? 0),
      cost_usd: Number(row["cost_usd"] ?? 0),
      created_at: String(row["created_at"]),
    };
  }
}

export function heuristicClassify(input: IncomingEmailInput): ClassificationOutput {
  const txt = `${input.subject} ${input.body}`.toLowerCase();
  if (/\b(refund|cancel|chargeback|billing dispute|money back)\b/.test(txt)) {
    return {
      category: "refund_cancellation",
      urgency: "high",
      risk_level: "critical",
      intent_summary: "Customer requests cancellation or refund.",
      kb_query: "refund cancellation policy billing",
      contains_commercial_or_policy_ask: true,
    };
  }
  if (/\b(broken|outage|down|angry|unacceptable|terrible|lawsuit|worst)\b/.test(txt)) {
    return {
      category: "complaint",
      urgency: "urgent",
      risk_level: "critical",
      intent_summary: "Customer submitted a complaint or reported a disruptive issue.",
      kb_query: input.subject,
      contains_commercial_or_policy_ask: true,
    };
  }
  if (/\b(how much|quote|pricing|cost|estimate|budget)\b/.test(txt)) {
    return {
      category: "quote_request",
      urgency: "normal",
      risk_level: "high",
      intent_summary: "Customer requested a quote or pricing estimate.",
      kb_query: input.subject,
      contains_commercial_or_policy_ask: true,
    };
  }
  if (/\b(build|custom feature|new feature|develop|integrate|booking system|redesign)\b/.test(txt)) {
    return {
      category: "project_request",
      urgency: "normal",
      risk_level: "high",
      intent_summary: "Customer requested new custom project work.",
      kb_query: input.subject,
      contains_commercial_or_policy_ask: true,
    };
  }
  if (/\b(follow up|following up|previous email|any update|ticket #|status on)\b/.test(txt)) {
    return {
      category: "follow_up",
      urgency: "normal",
      risk_level: "moderate",
      intent_summary: "Customer is following up on an earlier inquiry.",
      kb_query: input.subject,
      contains_commercial_or_policy_ask: false,
    };
  }
  if (/\b(error|not working|stopped working|failed|500|404|cannot login|bug|issue)\b/.test(txt)) {
    return {
      category: "troubleshooting",
      urgency: "high",
      risk_level: "moderate",
      intent_summary: "Customer needs troubleshooting assistance.",
      kb_query: `${input.subject} ${input.body.slice(0, 120)}`,
      contains_commercial_or_policy_ask: false,
    };
  }
  return {
    category: "how_to",
    urgency: "normal",
    risk_level: "low",
    intent_summary: "Customer is asking a product how-to question.",
    kb_query: `${input.subject} ${input.body.slice(0, 120)}`,
    contains_commercial_or_policy_ask: false,
  };
}
