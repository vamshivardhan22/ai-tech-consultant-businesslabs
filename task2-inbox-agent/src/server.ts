import cors from "cors";
import express, { type Express, type Request, type Response } from "express";
import { z } from "zod";
import { InboxAgentService } from "./agent.js";
import { AutonomyEngine } from "./autonomy.js";
import { InboxDatabase } from "./database.js";
import { FeedbackAndLearningService } from "./feedback.js";
import { KnowledgeBrainClient } from "./knowledgeClient.js";
import { EMAIL_DATASET_55 } from "./data/emails55.js";
import {
  EmailCategorySchema,
  HumanReviewActionSchema,
  IncomingEmailSchema,
} from "./types.js";

export interface AppConfig {
  dbPath: string;
  task1ApiUrl: string;
  anthropicApiKey: string;
  classifyModel: string;
  draftModel: string;
  autonomyThreshold: number;
  compatApiKey?: string;
  compatBaseUrl?: string;
  compatDefaultModel?: string;
  compatFastModel?: string;
}

export function createInboxApp(config: AppConfig): {
  app: Express;
  store: InboxDatabase;
  service: InboxAgentService;
  autonomy: AutonomyEngine;
  feedback: FeedbackAndLearningService;
} {
  const store = new InboxDatabase(config.dbPath);
  const kbClient = new KnowledgeBrainClient({ baseUrl: config.task1ApiUrl });
  const autonomy = new AutonomyEngine(store, config.autonomyThreshold);
  const feedback = new FeedbackAndLearningService(store);
  const service = new InboxAgentService(store, kbClient, autonomy, feedback, {
    anthropicApiKey: config.anthropicApiKey,
    classifyModel: config.classifyModel,
    draftModel: config.draftModel,
    compatApiKey: config.compatApiKey,
    compatBaseUrl: config.compatBaseUrl,
    compatDefaultModel: config.compatDefaultModel,
    compatFastModel: config.compatFastModel,
  });

  const app = express();
  app.use(cors());
  app.use(express.json({ limit: "1mb" }));

  app.get("/health", async (_req: Request, res: Response) => {
    try {
      const kbHealth = await kbClient.health();
      res.json({
        status: "ok",
        service: "inbox-agent",
        language: "typescript",
        knowledge_brain: kbHealth,
        anthropic_configured: Boolean(config.anthropicApiKey),
        compat_configured: Boolean(config.compatApiKey),
      });
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : "Health check error" });
    }
  });

  app.post("/v1/emails/process", async (req: Request, res: Response) => {
    const parsed = IncomingEmailSchema.safeParse(req.body);
    if (!parsed.success) {
      res.status(400).json({ error: "Invalid email payload", details: parsed.error.flatten() });
      return;
    }
    try {
      const result = await service.processEmail(parsed.data, {
        classifyModelOverride: parsed.data.classify_model_override,
        draftModelOverride: parsed.data.draft_model_override,
      });
      res.json(result);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : "Processing error" });
    }
  });

  app.get("/v1/emails", (req: Request, res: Response) => {
    const tenantId = typeof req.query["tenant_id"] === "string"
      ? req.query["tenant_id"]
      : "brilliant_directories";
    const items = service.listEmails(tenantId);
    res.json({ total: items.length, items });
  });

  app.post("/v1/emails/:emailId/review", (req: Request, res: Response) => {
    const rawId = req.params["emailId"];
    const emailId = typeof rawId === "string" ? rawId : undefined;
    if (!emailId) {
      res.status(400).json({ error: "Missing emailId" });
      return;
    }
    const parsed = HumanReviewActionSchema.safeParse(req.body);
    if (!parsed.success) {
      res.status(400).json({ error: "Invalid review payload", details: parsed.error.flatten() });
      return;
    }
    try {
      const outcome = service.reviewEmail(emailId, parsed.data);
      res.json(outcome);
    } catch (err) {
      res.status(404).json({ error: err instanceof Error ? err.message : "Review failed" });
    }
  });

  app.get("/v1/autonomy", (req: Request, res: Response) => {
    const tenantId = typeof req.query["tenant_id"] === "string"
      ? req.query["tenant_id"]
      : "brilliant_directories";
    res.json({
      tenant_id: tenantId,
      categories: autonomy.listStatuses(tenantId),
      audit_log: autonomy.listAuditLog(tenantId, 40),
    });
  });

  app.post("/v1/autonomy/:category/toggle", (req: Request, res: Response) => {
    const cat = EmailCategorySchema.safeParse(req.params["category"]);
    if (!cat.success) {
      res.status(400).json({ error: "Invalid email category" });
      return;
    }
    const body = z
      .object({
        tenant_id: z.string().default("brilliant_directories"),
        enabled: z.boolean(),
      })
      .safeParse(req.body);
    if (!body.success) {
      res.status(400).json({ error: "Invalid toggle payload" });
      return;
    }
    try {
      const updated = autonomy.setAutoSend(body.data.tenant_id, cat.data, body.data.enabled);
      res.json(updated);
    } catch (err) {
      res.status(400).json({ error: err instanceof Error ? err.message : "Toggle rejected" });
    }
  });

  app.post("/v1/autonomy/:category/revoke", (req: Request, res: Response) => {
    const cat = EmailCategorySchema.safeParse(req.params["category"]);
    if (!cat.success) {
      res.status(400).json({ error: "Invalid category" });
      return;
    }
    const body = z
      .object({
        tenant_id: z.string().default("brilliant_directories"),
        reason: z.string().min(3),
      })
      .safeParse(req.body);
    if (!body.success) {
      res.status(400).json({ error: "Reason required" });
      return;
    }
    res.json(autonomy.revokeForQualityDrop(body.data.tenant_id, cat.data, body.data.reason));
  });

  app.post("/v1/learning/refine", (req: Request, res: Response) => {
    const body = z
      .object({
        tenant_id: z.string().default("brilliant_directories"),
        category: EmailCategorySchema,
        custom_addendum: z.string().optional(),
        eval_pass_rate: z.number().min(0).max(1).optional(),
      })
      .safeParse(req.body);
    if (!body.success) {
      res.status(400).json({ error: "Invalid payload" });
      return;
    }
    const created = feedback.learnFromFeedback({
      tenantId: body.data.tenant_id,
      category: body.data.category,
      customAddendum: body.data.custom_addendum,
      evalPassRate: body.data.eval_pass_rate,
    });
    res.json({ created });
  });

  app.get("/v1/learning/versions", (req: Request, res: Response) => {
    const tenantId = typeof req.query["tenant_id"] === "string"
      ? req.query["tenant_id"]
      : "brilliant_directories";
    res.json({
      versions: feedback.listPromptVersions(tenantId),
      metrics: feedback.getMetricsSummary(tenantId),
    });
  });

  app.post("/v1/learning/rollback", (req: Request, res: Response) => {
    const body = z
      .object({
        tenant_id: z.string().default("brilliant_directories"),
        category: EmailCategorySchema,
        target_version_id: z.string().min(1),
      })
      .safeParse(req.body);
    if (!body.success) {
      res.status(400).json({ error: "Invalid rollback payload" });
      return;
    }
    try {
      res.json(
        feedback.rollbackPromptVersion(
          body.data.tenant_id,
          body.data.category,
          body.data.target_version_id
        )
      );
    } catch (err) {
      res.status(404).json({ error: err instanceof Error ? err.message : "Rollback failed" });
    }
  });

  app.get("/v1/dataset", (_req: Request, res: Response) => {
    res.json({ total: EMAIL_DATASET_55.length, items: EMAIL_DATASET_55 });
  });

  app.post("/v1/dataset/seed-sample", async (req: Request, res: Response) => {
    try {
      const count = Math.min(Number(req.body?.count ?? 5), 15);
      const tenantId = typeof req.body?.tenant_id === "string"
        ? req.body.tenant_id
        : "brilliant_directories";
      const subset = EMAIL_DATASET_55.slice(0, count);
      const processed = [];
      const errors: string[] = [];
      for (const item of subset) {
        try {
          processed.push(
            await service.processEmail({
              id: item.id,
              tenant_id: tenantId,
              sender_name: item.sender_name,
              sender_email: item.sender_email,
              subject: item.subject,
              body: item.body,
              idempotency_key: `seed_${tenantId}_${item.id}`,
            })
          );
        } catch (itemErr) {
          errors.push(`${item.id}: ${itemErr instanceof Error ? itemErr.message : "failed"}`);
        }
      }
      res.json({ seeded: processed.length, items: processed, errors });
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : "Seed error" });
    }
  });

  return { app, store, service, autonomy, feedback };
}
