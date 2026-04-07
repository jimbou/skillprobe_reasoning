import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import crypto from "node:crypto";
import { execSync } from "node:child_process";

type ToolEvent = {
  type: "tool_call" | "tool_result";
  toolName: string;
  toolCallId: string;
  input?: Record<string, unknown>;
};

type Snapshot = {
  timestamp: string;
  cwd: string;
  command?: string;
  toolName: string;
  fileState: Map<string, string>;
  git?: GitState;
  env?: EnvState;
};

type GitState = {
  root: string | null;
  head: string | null;
  branch: string | null;
  statusShort: string;
  diff: string;
  diffCached: string;
};

type EnvState = {
  pythonVersion: string | null;
  pythonPath: string | null;
  pipFreeze: string | null;
  nodeVersion: string | null;
};

const TRACE_DIR =
  process.env.SUMMARY_PROBE_TRACE_DIR || path.join(os.homedir(), ".summary-probe", "traces");
const MAX_DEPTH = 4;
const MAX_FILE_SIZE_BYTES = 1024 * 1024;

function ensureDir(): void {
  fs.mkdirSync(TRACE_DIR, { recursive: true });
}

function writeJson(file: string, obj: unknown): void {
  ensureDir();
  fs.writeFileSync(path.join(TRACE_DIR, file), JSON.stringify(obj, null, 2) + "\n");
}

function timestamp(): string {
  return new Date().toISOString();
}

function safeExec(command: string, cwd: string, timeout = 5000): { ok: boolean; stdout: string; stderr: string } {
  try {
    const stdout = execSync(command, {
      cwd,
      encoding: "utf8",
      stdio: ["ignore", "pipe", "pipe"],
      timeout,
      maxBuffer: 10 * 1024 * 1024,
    });
    return { ok: true, stdout, stderr: "" };
  } catch (err: any) {
    return {
      ok: false,
      stdout: err?.stdout?.toString?.() ?? "",
      stderr: err?.stderr?.toString?.() ?? String(err),
    };
  }
}

function isGitRepo(cwd: string): boolean {
  const result = safeExec("git rev-parse --is-inside-work-tree", cwd);
  return result.ok && result.stdout.trim() === "true";
}

function getGitState(cwd: string): GitState | undefined {
  if (!isGitRepo(cwd)) {
    return undefined;
  }
  return {
    root: safeExec("git rev-parse --show-toplevel", cwd).stdout.trim() || null,
    head: safeExec("git rev-parse HEAD", cwd).stdout.trim() || null,
    branch: safeExec("git rev-parse --abbrev-ref HEAD", cwd).stdout.trim() || null,
    statusShort: safeExec("git status --short", cwd).stdout,
    diff: safeExec("git diff --no-ext-diff", cwd, 8000).stdout,
    diffCached: safeExec("git diff --cached --no-ext-diff", cwd, 8000).stdout,
  };
}

function getEnvState(cwd: string): EnvState {
  return {
    pythonVersion: safeExec("python --version", cwd).stdout.trim() || null,
    pythonPath: safeExec("which python", cwd).stdout.trim() || null,
    pipFreeze: safeExec("pip freeze", cwd, 4000).stdout || null,
    nodeVersion: safeExec("node -v", cwd).stdout.trim() || null,
  };
}

function shouldTrackEnv(command?: string): boolean {
  if (!command) return false;
  return [
    /\bpip\s+install\b/,
    /\bpython\s+-m\s+pip\s+install\b/,
    /\bnpm\s+(install|i|add|update)\b/,
    /\bpnpm\s+(add|install|update)\b/,
    /\byarn\s+(add|install|up)\b/,
  ].some((pattern) => pattern.test(command));
}

function shouldTrackFilesystem(toolName: string, command?: string): boolean {
  if (toolName === "write" || toolName === "edit") return true;
  if (toolName !== "bash") return false;
  if (!command) return true;
  return [
    /\btouch\b/,
    /\brm\b/,
    /\bmv\b/,
    /\bcp\b/,
    /\bmkdir\b/,
    /\brmdir\b/,
    /\bchmod\b/,
    /\bchown\b/,
    /\bsed\b/,
    /\btee\b/,
    /\bgit\b/,
    />/,
  ].some((pattern) => pattern.test(command));
}

function walkFiles(root: string, maxDepth: number): string[] {
  const out: string[] = [];
  function recurse(current: string, depth: number): void {
    if (depth > maxDepth) return;
    let entries: fs.Dirent[];
    try {
      entries = fs.readdirSync(current, { withFileTypes: true });
    } catch {
      return;
    }
    for (const entry of entries) {
      if (entry.name === ".git") continue;
      const full = path.join(current, entry.name);
      const rel = path.relative(root, full) || ".";
      if (entry.isDirectory()) {
        recurse(full, depth + 1);
      } else if (entry.isFile()) {
        out.push(rel);
      }
    }
  }
  recurse(root, 0);
  out.sort();
  return out;
}

function fileFingerprint(root: string, relPath: string): string {
  const full = path.join(root, relPath);
  try {
    const stat = fs.statSync(full);
    const prefix = `${stat.size}:${Math.floor(stat.mtimeMs)}:${stat.mode}`;
    if (stat.size > MAX_FILE_SIZE_BYTES) {
      return `${prefix}:TOO_LARGE`;
    }
    const buf = fs.readFileSync(full);
    const hash = crypto.createHash("sha256").update(buf).digest("hex");
    return `${prefix}:${hash}`;
  } catch {
    return "MISSING";
  }
}

function snapshotFilesystem(root: string): Map<string, string> {
  const files = walkFiles(root, MAX_DEPTH);
  const state = new Map<string, string>();
  for (const rel of files) {
    state.set(rel, fileFingerprint(root, rel));
  }
  return state;
}

function diffMaps(before: Map<string, string>, after: Map<string, string>): { added: string[]; removed: string[]; modified: string[] } {
  const added: string[] = [];
  const removed: string[] = [];
  const modified: string[] = [];
  for (const key of after.keys()) {
    if (!before.has(key)) added.push(key);
    else if (before.get(key) !== after.get(key)) modified.push(key);
  }
  for (const key of before.keys()) {
    if (!after.has(key)) removed.push(key);
  }
  added.sort();
  removed.sort();
  modified.sort();
  return { added, removed, modified };
}

function textDiff(before: string | null | undefined, after: string | null | undefined): boolean {
  return (before ?? "") !== (after ?? "");
}

function buildSnapshot(toolName: string, command: string | undefined, cwd: string): Snapshot {
  return {
    timestamp: timestamp(),
    cwd,
    command,
    toolName,
    fileState: snapshotFilesystem(cwd),
    git: getGitState(cwd),
    env: shouldTrackEnv(command) ? getEnvState(cwd) : undefined,
  };
}

function summarizeDiff(before: Snapshot, after: Snapshot): Record<string, unknown> {
  const fileDiff = diffMaps(before.fileState, after.fileState);
  const gitChanged =
    textDiff(before.git?.statusShort, after.git?.statusShort) ||
    textDiff(before.git?.diff, after.git?.diff) ||
    textDiff(before.git?.diffCached, after.git?.diffCached) ||
    textDiff(before.git?.head, after.git?.head) ||
    textDiff(before.git?.branch, after.git?.branch);
  const envChanged =
    textDiff(before.env?.pythonVersion, after.env?.pythonVersion) ||
    textDiff(before.env?.pythonPath, after.env?.pythonPath) ||
    textDiff(before.env?.pipFreeze, after.env?.pipFreeze) ||
    textDiff(before.env?.nodeVersion, after.env?.nodeVersion);
  return {
    toolName: after.toolName,
    command: after.command ?? "",
    cwd: after.cwd,
    beforeTimestamp: before.timestamp,
    afterTimestamp: after.timestamp,
    filesAdded: fileDiff.added,
    filesRemoved: fileDiff.removed,
    filesModified: fileDiff.modified,
    gitChanged,
    git: gitChanged ? { before: before.git, after: after.git } : undefined,
    envChanged,
    env: envChanged ? { before: before.env, after: after.env } : undefined,
  };
}

export default function (pi: any) {
  ensureDir();
  const beforeByToolCallId = new Map<string, Snapshot>();

  pi.on("tool_call", async (event: ToolEvent) => {
    const command = typeof event.input?.command === "string" ? (event.input.command as string) : undefined;
    if (!shouldTrackFilesystem(event.toolName, command) && !shouldTrackEnv(command)) {
      return;
    }
    beforeByToolCallId.set(event.toolCallId, buildSnapshot(event.toolName, command, process.cwd()));
  });

  pi.on("tool_result", async (event: ToolEvent) => {
    const before = beforeByToolCallId.get(event.toolCallId);
    if (!before) return;
    const command = typeof event.input?.command === "string" ? (event.input.command as string) : undefined;
    const after = buildSnapshot(event.toolName, command, before.cwd);
    writeJson(`diff-${event.toolCallId}.json`, summarizeDiff(before, after));
    beforeByToolCallId.delete(event.toolCallId);
  });
}
