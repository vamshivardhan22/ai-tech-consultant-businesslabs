import type Anthropic from "@anthropic-ai/sdk";

export interface StructuredToolCallResult {
  payload: Record<string, unknown>;
  modelUsed: string;
  costUsd: number;
}

export function resolveLlmTarget(params: {
  requestedModel: string;
  anthropicKey: string;
  compatKey: string;
  defaultCompatModel: string;
  fastCompatModel: string;
}): { provider: "anthropic" | "openai_compat" | "none"; modelId: string } {
  const low = params.requestedModel.toLowerCase();
  if (params.anthropicKey) {
    if (!low.includes("claude")) {
      return { provider: "openai_compat", modelId: params.requestedModel };
    }
    return { provider: "anthropic", modelId: params.requestedModel };
  }
  if (params.compatKey) {
    if (!low.includes("claude")) {
      return { provider: "openai_compat", modelId: params.requestedModel };
    }
    const mapped = low.includes("haiku") ? params.fastCompatModel : params.defaultCompatModel;
    return { provider: "openai_compat", modelId: mapped };
  }
  return { provider: "none", modelId: "unconfigured" };
}

export async function invokeStructuredLlmTool(params: {
  provider: "anthropic" | "openai_compat";
  modelId: string;
  anthropicClient: Anthropic | null;
  compatApiKey: string;
  compatBaseUrl: string;
  systemPrompt: string;
  userText: string;
  tool: Anthropic.Messages.Tool;
  maxTokens: number;
  temperature: number;
}): Promise<StructuredToolCallResult> {
  if (params.provider === "anthropic" && params.anthropicClient) {
    const resp = await params.anthropicClient.messages.create({
      model: params.modelId,
      max_tokens: params.maxTokens,
      temperature: params.temperature,
      system: params.systemPrompt,
      tools: [params.tool],
      tool_choice: { type: "tool", name: params.tool.name },
      messages: [{ role: "user", content: params.userText }],
    });
    let payload: Record<string, unknown> = {};
    for (const block of resp.content) {
      if (block.type === "tool_use" && typeof block.input === "object" && block.input !== null) {
        payload = block.input as Record<string, unknown>;
        break;
      }
    }
    const costUsd = estimateCost(
      params.modelId,
      resp.usage?.input_tokens ?? 0,
      resp.usage?.output_tokens ?? 0
    );
    return { payload, modelUsed: params.modelId, costUsd };
  }

  if (params.provider === "openai_compat" && params.compatApiKey) {
    const url = `${params.compatBaseUrl.replace(/\/+$/, "")}/chat/completions`;
    const mLow = params.modelId.toLowerCase();
    const body: Record<string, unknown> = {
      model: params.modelId,
      temperature: params.temperature,
      max_tokens: Math.max(params.maxTokens, 3500),
      messages: [
        { role: "system", content: params.systemPrompt },
        { role: "user", content: params.userText },
      ],
      tools: [
        {
          type: "function",
          function: {
            name: params.tool.name,
            description: params.tool.description ?? "",
            parameters: params.tool.input_schema,
          },
        },
      ],
      tool_choice: { type: "function", function: { name: params.tool.name } },
    };
    if (mLow.includes("kimi") || mLow.includes("minimax") || mLow.includes("nemotron")) {
      body["reasoning_effort"] = "low";
    }
    let res: Response | null = null;
    for (let attempt = 0; attempt < 3; attempt++) {
      res = await fetch(url, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${params.compatApiKey}`,
        },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(60000),
      });
      if (res.ok) {
        break;
      }
      if (attempt < 2 && (res.status === 429 || res.status >= 500)) {
        await new Promise((r) => setTimeout(r, 2000 * (attempt + 1)));
        continue;
      }
      const txt = await res.text().catch(() => "");
      throw new Error(`OpenAI-compat HTTP ${res.status}: ${txt.slice(0, 200)}`);
    }
    if (!res || !res.ok) {
      throw new Error("OpenAI-compat request failed after retries.");
    }
    const data = (await res.json()) as {
      choices?: Array<{
        message?: {
          content?: string;
          tool_calls?: Array<{ function?: { arguments?: string | Record<string, unknown> } }>;
        };
      }>;
      usage?: { prompt_tokens?: number; completion_tokens?: number };
    };

    let payload: Record<string, unknown> = {};
    const msg = data.choices?.[0]?.message;
    const rawArgs = msg?.tool_calls?.[0]?.function?.arguments;
    if (typeof rawArgs === "string") {
      payload = JSON.parse(rawArgs) as Record<string, unknown>;
    } else if (rawArgs && typeof rawArgs === "object") {
      payload = rawArgs;
    } else if (msg?.content) {
      const match = /\{[\s\S]*\}/.exec(msg.content);
      if (match) {
        payload = JSON.parse(match[0]) as Record<string, unknown>;
      }
    }

    const costUsd = estimateCost(
      params.modelId,
      data.usage?.prompt_tokens ?? 0,
      data.usage?.completion_tokens ?? 0
    );
    return { payload, modelUsed: params.modelId, costUsd };
  }

  throw new Error("No LLM provider configured.");
}

function estimateCost(model: string, inputTokens: number, outputTokens: number): number {
  const m = model.toLowerCase();
  if (
    m.includes("llama") ||
    m.includes("groq") ||
    m.includes(":free") ||
    m.includes("ollama") ||
    m.includes("kimi") ||
    m.includes("minimax") ||
    m.includes("nemotron") ||
    m.includes("mistral") ||
    m.includes("glm")
  ) {
    return 0;
  }
  const [inRate, outRate] = m.includes("haiku")
    ? [1.0, 5.0]
    : m.includes("opus")
      ? [15.0, 75.0]
      : [3.0, 15.0];
  return (inputTokens * inRate + outputTokens * outRate) / 1_000_000;
}
