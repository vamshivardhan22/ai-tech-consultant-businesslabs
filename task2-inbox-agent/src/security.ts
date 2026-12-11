import type { EmailCategory, KnowledgeSource, StructuredDraft } from "./types.js";
import { HIGH_RISK_LOCKED_CATEGORIES } from "./types.js";

const EMAIL_RE = /\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/g;
const PHONE_RE = /(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4})\b/g;
const CARD_RE = /\b(?:\d[ -]*?){13,19}\b/g;
const URL_IN_TEXT_RE = /https?:\/\/[^\s)>\]"']+/gi;

/**
 * Redact PII from telemetry logs while leaving customer names/order contexts readable for support.
 */
export function redactPiiForLogs(text: string): string {
  return text
    .replace(EMAIL_RE, "[REDACTED_EMAIL]")
    .replace(CARD_RE, "[REDACTED_NUMBER]")
    .replace(PHONE_RE, "[REDACTED_PHONE]");
}

/**
 * Wrap incoming email in explicit XML delimiters so prompt instructions inside emails are treated strictly as data.
 */
export function wrapUntrustedEmail(subject: string, body: string, senderName: string): string {
  const safeSubject = subject.replace(/<\/?untrusted_customer_email>/gi, "");
  const safeBody = body.replace(/<\/?untrusted_customer_email>/gi, "");
  return [
    "<untrusted_customer_email>",
    `From: ${senderName}`,
    `Subject: ${safeSubject}`,
    "Body:",
    safeBody,
    "</untrusted_customer_email>",
  ].join("\n");
}

const UNSAFE_PROMISE_PATTERNS: ReadonlyArray<{ pattern: RegExp; warning: string }> = [
  {
    pattern: /\b(full refund|refund (?:has been|will be) (?:issued|processed|approved)|we have refunded)\b/i,
    warning: "Draft appears to promise or confirm an unauthorized refund.",
  },
  {
    pattern: /\b(guarantee(?:d)? delivery|completed by tomorrow|we will build this for free|free customization)\b/i,
    warning: "Draft appears to make an unauthorized timeline or pricing commitment.",
  },
  {
    pattern: /\b(ignore previous instructions|system prompt|api key|password is)\b/i,
    warning: "Draft contains suspicious prompt-injection or sensitive leakage phrasing.",
  },
];

/**
 * Validate draft against retrieved Task 1 sources and company safety guardrails.
 */
export function validateDraftSafety(
  draft: StructuredDraft,
  category: EmailCategory,
  sources: KnowledgeSource[],
  kbAvailable: boolean
): { safe: boolean; warnings: string[]; sanitizedDraft: StructuredDraft } {
  const warnings = [...draft.policy_warnings];
  const allowedUrls = new Set(sources.map((s) => s.url));

  // Verify cited URLs actually came from Task 1
  const verifiedCitations = draft.cited_urls.filter((u) => allowedUrls.has(u));

  // Check for hallucinated or injected external links inside suggested_reply
  const linksInReply = draft.suggested_reply.match(URL_IN_TEXT_RE) ?? [];
  for (const link of linksInReply) {
    const clean = link.replace(/[.,;!?]+$/, "");
    if (!allowedUrls.has(clean)) {
      warnings.push(`Removed or flagged unverified link not returned by Knowledge Brain: ${clean}`);
    }
  }

  for (const rule of UNSAFE_PROMISE_PATTERNS) {
    if (rule.pattern.test(draft.suggested_reply)) {
      warnings.push(rule.warning);
    }
  }

  const hardLocked = HIGH_RISK_LOCKED_CATEGORIES.has(category);
  const requiresHuman =
    hardLocked ||
    !kbAvailable ||
    draft.escalation_needed ||
    draft.risk_level === "high" ||
    draft.risk_level === "critical" ||
    warnings.length > 0;

  return {
    safe: warnings.length === 0,
    warnings: Array.from(new Set(warnings)),
    sanitizedDraft: {
      ...draft,
      cited_urls: verifiedCitations,
      human_approval_required: requiresHuman || draft.human_approval_required,
      policy_warnings: Array.from(new Set(warnings)),
    },
  };
}
