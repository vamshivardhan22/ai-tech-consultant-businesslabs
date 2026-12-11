import "dotenv/config";
import path from "node:path";
import { createInboxApp } from "./server.js";

const port = Number(process.env["TASK2_PORT"] ?? 8002);
const dbPath = process.env["TASK2_DB_PATH"] ?? path.resolve("./data/inbox_agent.db");
const task1ApiUrl = process.env["TASK1_API_URL"] ?? "http://localhost:8001";
const anthropicApiKey = process.env["ANTHROPIC_API_KEY"] ?? "";
const classifyModel = process.env["CLAUDE_FAST_MODEL"] ?? "claude-haiku-4-5";
const draftModel = process.env["CLAUDE_DEFAULT_MODEL"] ?? "claude-sonnet-4-6";
const autonomyThreshold = Number(process.env["AUTONOMY_STREAK_THRESHOLD"] ?? 20);

const { app } = createInboxApp({
  dbPath,
  task1ApiUrl,
  anthropicApiKey,
  classifyModel,
  draftModel,
  autonomyThreshold,
});

app.listen(port, () => {
  console.log(`Task 2 Inbox Agent (TypeScript) listening on http://localhost:${port}`);
});
