#!/usr/bin/env node
/**
 * Stop hook — engineering-insights nudge.
 *
 * At session end, if the working tree is dirty, nudge once per session to run
 * /engineering-insights so learnings land in docs/INSIGHTS.md.
 * Guards: loop guard (stop_hook_active), dirty-tree gate, once-per-session sentinel.
 * Exit 2 feeds stderr back to Claude; exit 0 is silent.
 */
import { execSync } from "node:child_process";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";

function readPayload() {
  try {
    return JSON.parse(readFileSync(0, "utf8"));
  } catch {
    return {};
  }
}

const payload = readPayload();
if (payload.stop_hook_active) process.exit(0);

const repoRoot = process.env.CLAUDE_PROJECT_DIR || payload.cwd || process.cwd();
const sessionId = payload.session_id || "nosession";

let dirty = false;
try {
  dirty = execSync("git status --porcelain", { cwd: repoRoot, encoding: "utf8" }).trim().length > 0;
} catch {
  dirty = false;
}
if (!dirty) process.exit(0);

const sentinelPath = join(tmpdir(), `relay-insights-${sessionId}.done`);
if (existsSync(sentinelPath)) process.exit(0);
try {
  writeFileSync(sentinelPath, new Date().toISOString(), "utf8");
} catch {
  // non-fatal
}

process.stderr.write(
  "Session end: this session changed files. Run /engineering-insights to capture learnings into docs/INSIGHTS.md. Skip if the session was trivial.\n",
);
process.exit(2);
