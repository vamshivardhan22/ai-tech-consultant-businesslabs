import { KnowledgeQueryResponseSchema, type KnowledgeQueryResponse } from "./types.js";

export interface KnowledgeClientOptions {
  baseUrl: string;
  timeoutMs?: number;
  maxRetries?: number;
}

export interface KnowledgeQueryResult {
  available: boolean;
  data: KnowledgeQueryResponse | null;
  error: string | null;
}

/**
 * Typed HTTP client calling Task 1 (Knowledge Brain) API with retries and clean degradation.
 * Never imports or duplicates Task 1 retrieval/RAG code.
 */
export class KnowledgeBrainClient {
  private readonly baseUrl: string;
  private readonly timeoutMs: number;
  private readonly maxRetries: number;

  constructor(options: KnowledgeClientOptions) {
    this.baseUrl = options.baseUrl.replace(/\/+$/, "");
    this.timeoutMs = options.timeoutMs ?? 12000;
    this.maxRetries = options.maxRetries ?? 2;
  }

  async health(): Promise<{ ok: boolean; statusText: string }> {
    try {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 4000);
      const res = await fetch(`${this.baseUrl}/health`, { signal: controller.signal });
      clearTimeout(timer);
      return { ok: res.ok, statusText: res.ok ? "ok" : `HTTP ${res.status}` };
    } catch (err) {
      return { ok: false, statusText: err instanceof Error ? err.message : "unreachable" };
    }
  }

  async query(params: {
    question: string;
    tenantId: string;
    context?: string;
    requestId?: string;
    autoEscalate?: boolean;
  }): Promise<KnowledgeQueryResult> {
    let lastError = "Knowledge Brain unavailable";

    for (let attempt = 0; attempt <= this.maxRetries; attempt++) {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), this.timeoutMs);

      try {
        const res = await fetch(`${this.baseUrl}/v1/query`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Tenant-ID": params.tenantId,
            ...(params.requestId ? { "X-Request-ID": params.requestId } : {}),
          },
          body: JSON.stringify({
            question: params.question,
            tenant_id: params.tenantId,
            context: params.context ?? null,
            auto_escalate: params.autoEscalate ?? true,
            include_images: true,
          }),
          signal: controller.signal,
        });
        clearTimeout(timer);

        if (res.status >= 500 && attempt < this.maxRetries) {
          lastError = `Knowledge Brain returned HTTP ${res.status}`;
          await sleep(300 * 2 ** attempt);
          continue;
        }

        if (!res.ok) {
          const text = await res.text().catch(() => "");
          return {
            available: false,
            data: null,
            error: `Knowledge Brain HTTP ${res.status}: ${text.slice(0, 200)}`,
          };
        }

        const json: unknown = await res.json();
        const parsed = KnowledgeQueryResponseSchema.safeParse(json);
        if (!parsed.success) {
          return {
            available: false,
            data: null,
            error: `Invalid Knowledge Brain contract response: ${parsed.error.message}`,
          };
        }
        return { available: true, data: parsed.data, error: null };
      } catch (err) {
        clearTimeout(timer);
        lastError = err instanceof Error ? err.message : String(err);
        if (attempt < this.maxRetries) {
          await sleep(300 * 2 ** attempt);
        }
      }
    }

    return { available: false, data: null, error: lastError };
  }
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}
