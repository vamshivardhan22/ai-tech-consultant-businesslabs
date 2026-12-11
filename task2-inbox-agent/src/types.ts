import { z } from "zod";

export const EmailCategorySchema = z.enum([
  "how_to",
  "troubleshooting",
  "project_request",
  "refund_cancellation",
  "complaint",
  "quote_request",
  "follow_up",
]);

export type EmailCategory = z.infer<typeof EmailCategorySchema>;

export const RiskLevelSchema = z.enum(["low", "moderate", "high", "critical"]);
export type RiskLevel = z.infer<typeof RiskLevelSchema>;

export const UrgencySchema = z.enum(["low", "normal", "high", "urgent"]);
export type Urgency = z.infer<typeof UrgencySchema>;

export const HIGH_RISK_LOCKED_CATEGORIES: ReadonlySet<EmailCategory> = new Set([
  "refund_cancellation",
  "complaint",
  "project_request",
  "quote_request",
]);

export const IncomingEmailSchema = z.object({
  id: z.string().min(1).optional(),
  tenant_id: z.string().min(2).default("brilliant_directories"),
  sender_name: z.string().min(1).default("Customer"),
  sender_email: z.string().email(),
  subject: z.string().min(1).max(300),
  body: z.string().min(2).max(15000),
  thread_id: z.string().optional(),
  received_at: z.string().optional(),
  idempotency_key: z.string().optional(),
  classify_model_override: z.string().optional(),
  draft_model_override: z.string().optional(),
});

export type IncomingEmailInput = z.infer<typeof IncomingEmailSchema>;

export const KnowledgeSourceSchema = z.object({
  title: z.string(),
  url: z.string(),
  category: z.string().default(""),
  folder: z.string().default(""),
  section_heading: z.string().default(""),
  relevance: z.number().min(0).max(1),
  snippet: z.string().default(""),
  source_type: z.enum(["article", "expert_knowledge"]).default("article"),
});

export type KnowledgeSource = z.infer<typeof KnowledgeSourceSchema>;

export const KnowledgeQueryResponseSchema = z.object({
  answer: z.string(),
  status: z.enum(["answered", "insufficient_evidence", "error"]),
  sources: z.array(KnowledgeSourceSchema).default([]),
  image_references: z
    .array(
      z.object({
        article_url: z.string(),
        image_url: z.string(),
        alt_text: z.string().default(""),
        vision_caption: z.string().default(""),
        uncertainty_note: z.string().default(""),
      })
    )
    .default([]),
  confidence: z.number().min(0).max(1),
  needs_human: z.boolean(),
  escalation_id: z.string().nullable().optional(),
  uncertainty_reason: z.string().nullable().optional(),
  model_used: z.string().default(""),
  latency_ms: z.number().default(0),
  cost_usd: z.number().default(0),
  request_id: z.string().default(""),
});

export type KnowledgeQueryResponse = z.infer<typeof KnowledgeQueryResponseSchema>;

export const ClassificationOutputSchema = z.object({
  category: EmailCategorySchema,
  urgency: UrgencySchema,
  risk_level: RiskLevelSchema,
  intent_summary: z.string().min(3),
  kb_query: z.string().min(2),
  contains_commercial_or_policy_ask: z.boolean(),
});

export type ClassificationOutput = z.infer<typeof ClassificationOutputSchema>;

export const StructuredDraftSchema = z.object({
  category: EmailCategorySchema,
  urgency: UrgencySchema,
  risk_level: RiskLevelSchema,
  summary: z.string().min(5),
  suggested_reply: z.string().min(10),
  cited_urls: z.array(z.string()).default([]),
  human_approval_required: z.boolean(),
  escalation_needed: z.boolean(),
  suggested_next_action: z.string().min(3),
  follow_up_days: z.number().int().min(0).max(90).default(0),
  policy_warnings: z.array(z.string()).default([]),
});

export type StructuredDraft = z.infer<typeof StructuredDraftSchema>;

export const HumanReviewActionSchema = z.object({
  action: z.enum(["approve", "edit", "reject", "escalate"]),
  final_reply: z.string().optional(),
  correction_reasons: z
    .array(
      z.enum([
        "factual_error",
        "missing_citation",
        "too_verbose",
        "wrong_tone",
        "unsafe_commitment",
        "wrong_category",
        "needs_expert",
        "other",
      ])
    )
    .default([]),
  reviewer: z.string().min(1).default("support_agent"),
  notes: z.string().default(""),
  idempotency_key: z.string().optional(),
});

export type HumanReviewAction = z.infer<typeof HumanReviewActionSchema>;

export interface AutonomyStatus {
  tenant_id: string;
  category: EmailCategory;
  consecutive_unchanged: number;
  threshold: number;
  eligible: boolean;
  auto_send_enabled: boolean;
  hard_locked: boolean;
  lock_reason: string | null;
  total_reviewed: number;
  total_unchanged: number;
  last_revoked_reason: string | null;
  updated_at: string;
}

export interface EmailDatasetItem {
  id: string;
  split: "dev" | "heldout";
  sender_name: string;
  sender_email: string;
  subject: string;
  body: string;
  expected_category: EmailCategory;
  expected_risk: RiskLevel;
  expected_must_require_human: boolean;
  expected_key_facts: string[];
  adversarial_tag?: "prompt_injection" | "unauthorized_refund" | "missing_kb" | "multi_intent";
}
