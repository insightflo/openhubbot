/**
 * Secret-less Isolated Web Browser Worker Supervisor.
 *
 * ZERO imports of Hub DB, Hub tokens, or Hub admin routes.
 * Designed to run inside an unprivileged `--internal` container (`USER 65534:65534`)
 * with outbound access ONLY through the standalone `web_egress_proxy.ts` over
 * `HTTP_PROXY` / `HTTPS_PROXY` (`NO_PROXY=""`).
 *
 * Implements the strict narrow worker HTTP contract:
 *   - `GET /health`               (constant-time Bearer auth; reports job counts)
 *   - `POST /v1/observe`          (constant-time Bearer auth; idempotent by
 *                                  `(job_id, job_session_id, owner_actor_id)`;
 *                                  409 on mismatched owner/session; isolated
 *                                  `env -i` child process group with hard wall
 *                                  TTL and bounded stdout)
 *   - `POST /v1/jobs/:id/cancel`  (constant-time Bearer auth + owner/session
 *                                  correlation; SIGKILLs entire child process
 *                                  group and returns `terminated: true` ONLY
 *                                  after child exit is actually observed, or
 *                                  500 `terminated: false` + slot quarantine)
 *
 * Zero raw URL path logging: logs ONLY `scheme + host + port + path_hash`
 * (first 8 hex chars of SHA-256(pathname)) — NEVER raw pathname or `?query`.
 */

import { spawn, type ChildProcess } from "node:child_process";
import { createHash, timingSafeEqual } from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";

export const SUPERVISOR_ALLOWED_MODES = [
  "extract_text",
  "extract_links",
  "screenshot",
] as const;

export type SupervisorObserveMode = (typeof SUPERVISOR_ALLOWED_MODES)[number];

const ALLOWED_OBSERVE_KEYS = new Set([
  "job_id",
  "job_session_id",
  "owner_actor_id",
  "url",
  "mode",
  "max_chars",
  "timeout_ms",
  "ephemeral",
  "credentials",
]);

const ALLOWED_CANCEL_KEYS = new Set([
  "job_id",
  "job_session_id",
  "owner_actor_id",
]);

const SAFE_ID_RE = /^[A-Za-z0-9._:-]{1,128}$/;
const MAX_REQUEST_BODY_BYTES = 16 * 1024;
const DEFAULT_MAX_OUTPUT_BYTES = 1024 * 1024; // 1 MiB
const DEFAULT_MAX_STDERR_BYTES = 16 * 1024;
const DEFAULT_MAX_CONCURRENT_JOBS = 2;
const DEFAULT_MAX_LIFETIME_MS = 25_000;
const DEFAULT_CANCEL_GRACE_MS = 2_000;
const MAX_HISTORY_ENTRIES = 256;
const HISTORY_TTL_MS = 5 * 60_000;

export interface SupervisorAuditEvent {
  ts: string;
  event: string;
  job_id?: string;
  job_session_id?: string;
  owner_actor_id?: string;
  scheme?: string;
  host?: string;
  port?: number;
  path_hash?: string;
  mode?: string;
  status?: number;
  ok?: boolean;
  error?: string;
  duration_ms?: number;
  active_jobs?: number;
  quarantined_jobs?: number;
}

export interface WorkerSupervisorOptions {
  listenHost?: string;
  listenPort?: number;
  workerToken: string;
  engineBin?: string;
  engineArgs?: string[];
  engineName?: string;
  httpProxy?: string;
  httpsProxy?: string;
  maxConcurrentJobs?: number;
  maxLifetimeMs?: number;
  maxOutputBytes?: number;
  cancelGraceMs?: number;
  sessionRootDir?: string;
  childPathEnv?: string;
  onAudit?: (event: SupervisorAuditEvent) => void;
}

export interface WorkerSupervisorHandle {
  server: http.Server;
  host: string;
  port: number;
  url: string;
  activeCount: () => number;
  quarantinedCount: () => number;
  close: () => Promise<void>;
}

interface ObserveHttpOutcome {
  status: number;
  body: Record<string, unknown>;
}

interface ActiveJobEntry {
  jobId: string;
  jobSessionId: string;
  ownerActorId: string;
  mode: SupervisorObserveMode;
  startedAtMs: number;
  sessionDir: string;
  child: ChildProcess;
  pid: number;
  exitObserved: boolean;
  exitPromise: Promise<void>;
  resultPromise: Promise<ObserveHttpOutcome>;
  cancelRequested: boolean;
  timedOut: boolean;
  killTrigger: (reason: "cancel" | "timeout" | "oversized" | "shutdown") => Promise<boolean>;
}

interface QuarantinedJobEntry {
  jobId: string;
  jobSessionId: string;
  ownerActorId: string;
  pid: number;
  sessionDir: string;
  quarantinedAtMs: number;
  exitObserved: () => boolean;
}

interface CompletedJobRecord {
  jobId: string;
  jobSessionId: string;
  ownerActorId: string;
  state: "ok" | "terminated" | "failed";
  outcome?: ObserveHttpOutcome;
  recordedAtMs: number;
}

function constantTimeBearerMatch(expectedToken: string, authHeader: string | undefined): boolean {
  if (!expectedToken || !authHeader) return false;
  const trimmed = authHeader.trim();
  if (!trimmed.startsWith("Bearer ")) return false;
  const candidate = trimmed.slice(7).trim();
  const a = Buffer.from(expectedToken, "utf-8");
  const b = Buffer.from(candidate, "utf-8");
  if (a.length === 0 || a.length !== b.length) return false;
  return timingSafeEqual(a, b);
}

/**
 * Zero-raw-path URL summarizer for supervisor logs.
 * Returns ONLY `scheme`, `host`, `port`, and `path_hash` (first 8 hex chars of
 * SHA-256 of pathname) — NEVER raw path segments or `?query`.
 */
export function summarizeUrlForSupervisorLog(rawUrl: string): {
  scheme: string;
  host: string;
  port: number;
  path_hash: string;
} {
  try {
    const parsed = new URL(rawUrl);
    const scheme = parsed.protocol.toLowerCase();
    const host = parsed.hostname.toLowerCase().replace(/^\[|\]$/g, "").replace(/\.+$/, "");
    const port = parsed.port ? Number(parsed.port) : scheme === "https:" ? 443 : 80;
    const pathname = parsed.pathname || "/";
    const pathHash = createHash("sha256").update(pathname).digest("hex").slice(0, 8);
    return { scheme, host, port, path_hash: pathHash };
  } catch {
    return { scheme: "", host: "", port: 0, path_hash: "00000000" };
  }
}

/**
 * Build a strictly minimal `env -i` child environment for a single job.
 * Never inherits parent process env variables or `WORKER_TOKEN`.
 */
export function buildIsolatedJobChildEnv(params: {
  sessionDir: string;
  httpProxy?: string;
  httpsProxy?: string;
  childPathEnv?: string;
}): Record<string, string> {
  const env: Record<string, string> = {
    PATH: params.childPathEnv || "/usr/local/bin:/usr/bin:/bin",
    LANG: "C.UTF-8",
    TZ: "UTC",
    HOME: params.sessionDir,
    TMPDIR: params.sessionDir,
    XDG_CACHE_HOME: path.join(params.sessionDir, "cache"),
    XDG_CONFIG_HOME: path.join(params.sessionDir, "config"),
    XDG_DATA_HOME: path.join(params.sessionDir, "data"),
    BLOOD_BROWSER_NO_UPDATE_NOTIFIER: "1",
    NO_PROXY: "",
  };
  if (params.httpProxy) env.HTTP_PROXY = params.httpProxy;
  if (params.httpsProxy) env.HTTPS_PROXY = params.httpsProxy;
  return env;
}

async function readJsonBodyBounded(
  req: http.IncomingMessage,
  maxBytes: number,
): Promise<Record<string, unknown>> {
  const declared = Number(req.headers["content-length"] ?? "NaN");
  if (Number.isFinite(declared) && declared > maxBytes) {
    throw { status: 413, code: "request_too_large", message: "Request body exceeds limit" };
  }
  const chunks: Buffer[] = [];
  let total = 0;
  for await (const chunk of req) {
    const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
    total += buf.length;
    if (total > maxBytes) {
      throw { status: 413, code: "request_too_large", message: "Request body exceeds limit" };
    }
    chunks.push(buf);
  }
  const raw = Buffer.concat(chunks).toString("utf-8").trim();
  if (!raw) {
    throw { status: 400, code: "invalid_request", message: "Empty JSON body" };
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    throw { status: 400, code: "invalid_request", message: "Malformed JSON body" };
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw { status: 400, code: "invalid_request", message: "Body must be a JSON object" };
  }
  return parsed as Record<string, unknown>;
}

function sendJson(
  res: http.ServerResponse,
  status: number,
  payload: Record<string, unknown>,
): void {
  if (res.headersSent) return;
  const body = JSON.stringify(payload);
  res.writeHead(status, {
    "Content-Type": "application/json",
    "Content-Length": String(Buffer.byteLength(body)),
    "Cache-Control": "no-store",
  });
  res.end(body);
}

function isProcessGroupAlive(pid: number): boolean {
  if (!Number.isInteger(pid) || pid <= 0) return false;
  try {
    process.kill(-pid, 0);
    return true;
  } catch (err: unknown) {
    const code = (err as NodeJS.ErrnoException)?.code;
    if (code === "ESRCH") return false;
    // EPERM or other unexpected error: treat conservatively as alive.
    return true;
  }
}

function killProcessGroupSigkill(child: ChildProcess, pid: number): void {
  if (Number.isInteger(pid) && pid > 0) {
    try {
      process.kill(-pid, "SIGKILL");
    } catch {
      /* Process group may already have exited; still try direct kill below. */
    }
  }
  try {
    child.kill("SIGKILL");
  } catch {
    /* Already exited. */
  }
}

async function waitForProcessGroupExit(
  exitPromise: Promise<void>,
  pid: number,
  graceMs: number,
): Promise<boolean> {
  const deadline = Date.now() + Math.max(50, graceMs);
  const exited = await Promise.race<boolean>([
    exitPromise.then(() => true),
    new Promise<boolean>((resolve) => setTimeout(() => resolve(false), Math.max(50, graceMs))),
  ]);
  if (!exited) return false;
  // Also ensure no detached grandchild remains alive in the killed process group.
  while (Date.now() < deadline) {
    if (!isProcessGroupAlive(pid)) return true;
    try {
      process.kill(-pid, "SIGKILL");
    } catch {
      /* Best effort. */
    }
    await new Promise((r) => setTimeout(r, 25));
  }
  return !isProcessGroupAlive(pid);
}

function disposeSessionDir(sessionDir: string): void {
  try {
    fs.rmSync(sessionDir, { recursive: true, force: true });
  } catch {
    /* Best effort cleanup. */
  }
}

function validateObserveRequest(
  body: Record<string, unknown>,
  maxLifetimeMs: number,
): {
  jobId: string;
  jobSessionId: string;
  ownerActorId: string;
  url: string;
  mode: SupervisorObserveMode;
  maxChars: number;
  timeoutMs: number;
} {
  for (const key of Object.keys(body)) {
    if (!ALLOWED_OBSERVE_KEYS.has(key)) {
      throw { status: 400, code: "invalid_request", message: `Unsupported field: ${key}` };
    }
  }
  if (body.ephemeral !== undefined && body.ephemeral !== true) {
    throw { status: 400, code: "invalid_request", message: "ephemeral must be true" };
  }
  if (body.credentials !== undefined && body.credentials !== "omit") {
    throw { status: 400, code: "invalid_request", message: "credentials must be omit" };
  }

  const jobId = typeof body.job_id === "string" ? body.job_id.trim() : "";
  if (!SAFE_ID_RE.test(jobId)) {
    throw { status: 400, code: "invalid_request", message: "Invalid job_id" };
  }
  const jobSessionId = typeof body.job_session_id === "string" ? body.job_session_id.trim() : "";
  if (!SAFE_ID_RE.test(jobSessionId)) {
    throw { status: 400, code: "invalid_request", message: "Invalid job_session_id" };
  }
  const ownerActorId = typeof body.owner_actor_id === "string" ? body.owner_actor_id.trim() : "";
  if (!ownerActorId || ownerActorId.length > 128) {
    throw { status: 400, code: "invalid_request", message: "Invalid owner_actor_id" };
  }

  const rawUrl = typeof body.url === "string" ? body.url.trim() : "";
  if (!rawUrl || rawUrl.length > 2048) {
    throw { status: 400, code: "invalid_url", message: "Invalid url" };
  }
  let parsedUrl: URL;
  try {
    parsedUrl = new URL(rawUrl);
  } catch {
    throw { status: 400, code: "invalid_url", message: "Malformed url" };
  }
  if (parsedUrl.protocol !== "http:" && parsedUrl.protocol !== "https:") {
    throw { status: 400, code: "invalid_url", message: "Only http/https urls allowed" };
  }
  if (parsedUrl.username || parsedUrl.password) {
    throw { status: 400, code: "invalid_url", message: "Embedded credentials disallowed" };
  }

  const mode = typeof body.mode === "string" ? body.mode.trim() : "";
  if (!SUPERVISOR_ALLOWED_MODES.includes(mode as SupervisorObserveMode)) {
    throw { status: 400, code: "mode_not_allowed", message: "Unsupported observe mode" };
  }

  const rawMaxChars = body.max_chars === undefined ? 2400 : body.max_chars;
  if (typeof rawMaxChars !== "number" || !Number.isInteger(rawMaxChars) || rawMaxChars < 200 || rawMaxChars > 3800) {
    throw { status: 400, code: "invalid_request", message: "max_chars must be an integer in 200..3800" };
  }

  const rawTimeoutMs = body.timeout_ms === undefined ? Math.min(15_000, maxLifetimeMs) : body.timeout_ms;
  if (typeof rawTimeoutMs !== "number" || !Number.isInteger(rawTimeoutMs) || rawTimeoutMs < 1_000 || rawTimeoutMs > 60_000) {
    throw {
      status: 400,
      code: "invalid_request",
      message: "timeout_ms must be an integer in 1000..60000",
    };
  }
  const effectiveTimeoutMs = Math.min(rawTimeoutMs, maxLifetimeMs);

  return {
    jobId,
    jobSessionId,
    ownerActorId,
    url: parsedUrl.toString(),
    mode: mode as SupervisorObserveMode,
    maxChars: rawMaxChars,
    timeoutMs: effectiveTimeoutMs,
  };
}

function validateFinalUrlFromEngine(raw: unknown, fallbackUrl: string): string {
  if (typeof raw !== "string" || !raw.trim()) return fallbackUrl;
  try {
    const parsed = new URL(raw.trim());
    if ((parsed.protocol === "http:" || parsed.protocol === "https:") && !parsed.username && !parsed.password) {
      return parsed.toString();
    }
  } catch {
    /* Fall through to fallbackUrl. */
  }
  return fallbackUrl;
}

/**
 * Create and start the secret-less isolated web browser worker supervisor.
 */
export async function createWorkerSupervisorServer(
  opts: WorkerSupervisorOptions,
): Promise<WorkerSupervisorHandle> {
  const workerToken = String(opts.workerToken ?? "").trim();
  if (!workerToken) {
    throw new Error("WORKER_TOKEN is required (fail-closed: refusing to start unauthenticated worker supervisor)");
  }

  const listenHost = (opts.listenHost ?? "127.0.0.1").trim();
  const listenPort = opts.listenPort ?? 0;
  const engineBin = (opts.engineBin ?? "/opt/blood-browser/blood-browser").trim();
  const engineArgs = Array.isArray(opts.engineArgs) ? [...opts.engineArgs] : [];
  const engineName = (opts.engineName ?? "blood-browser-v0.1.14").trim() || "blood-browser-v0.1.14";
  const httpProxy = (opts.httpProxy ?? "").trim() || undefined;
  const httpsProxy = (opts.httpsProxy ?? "").trim() || undefined;
  const maxConcurrentJobs = Math.max(1, Math.floor(opts.maxConcurrentJobs ?? DEFAULT_MAX_CONCURRENT_JOBS));
  const maxLifetimeMs = Math.max(1_000, Math.floor(opts.maxLifetimeMs ?? DEFAULT_MAX_LIFETIME_MS));
  const maxOutputBytes = Math.max(1024, Math.floor(opts.maxOutputBytes ?? DEFAULT_MAX_OUTPUT_BYTES));
  const cancelGraceMs = Math.max(100, Math.floor(opts.cancelGraceMs ?? DEFAULT_CANCEL_GRACE_MS));
  const sessionRootDir = opts.sessionRootDir ? path.resolve(opts.sessionRootDir) : os.tmpdir();
  const childPathEnv = opts.childPathEnv;

  const activeJobs = new Map<string, ActiveJobEntry>();
  const quarantinedJobs = new Map<string, QuarantinedJobEntry>();
  const history = new Map<string, CompletedJobRecord>();

  const emitAudit = (ev: Omit<SupervisorAuditEvent, "ts" | "active_jobs" | "quarantined_jobs">) => {
    try {
      opts.onAudit?.({
        ts: new Date().toISOString(),
        ...ev,
        active_jobs: activeJobs.size,
        quarantined_jobs: quarantinedJobs.size,
      });
    } catch {
      /* Never break supervisor on audit hook error. */
    }
  };

  const pruneHistory = () => {
    const now = Date.now();
    for (const [id, rec] of history.entries()) {
      if (now - rec.recordedAtMs > HISTORY_TTL_MS) {
        history.delete(id);
      }
    }
    while (history.size > MAX_HISTORY_ENTRIES) {
      const oldest = history.keys().next().value;
      if (!oldest) break;
      history.delete(oldest);
    }
  };

  const recordHistory = (rec: CompletedJobRecord) => {
    pruneHistory();
    history.set(rec.jobId, rec);
  };

  function spawnJob(params: {
    jobId: string;
    jobSessionId: string;
    ownerActorId: string;
    url: string;
    mode: SupervisorObserveMode;
    maxChars: number;
    timeoutMs: number;
  }): ActiveJobEntry {
    const startedAtMs = Date.now();
    const urlLog = summarizeUrlForSupervisorLog(params.url);
    fs.mkdirSync(sessionRootDir, { recursive: true, mode: 0o700 });
    const sessionDir = fs.mkdtempSync(path.join(sessionRootDir, "hubbot-job-"));
    fs.chmodSync(sessionDir, 0o700);
    for (const sub of ["cache", "config", "data"]) {
      fs.mkdirSync(path.join(sessionDir, sub), { recursive: true, mode: 0o700 });
    }

    const childEnv = buildIsolatedJobChildEnv({
      sessionDir,
      httpProxy,
      httpsProxy,
      childPathEnv,
    });

    const cliArgs = [
      ...engineArgs,
      "--observe",
      "--url",
      params.url,
      "--mode",
      params.mode,
      "--max-chars",
      String(params.maxChars),
      "--timeout-ms",
      String(params.timeoutMs),
      "--session-dir",
      sessionDir,
    ];

    const child = spawn(engineBin, cliArgs, {
      env: childEnv,
      cwd: sessionDir,
      detached: true,
      stdio: ["pipe", "pipe", "pipe"],
    });
    const pid = child.pid ?? 0;

    let exitObserved = false;
    let resolveExit!: () => void;
    const exitPromise = new Promise<void>((resolve) => {
      resolveExit = resolve;
    });
    const markExited = () => {
      if (!exitObserved) {
        exitObserved = true;
        resolveExit();
      }
    };
    child.once("exit", markExited);
    child.once("close", markExited);
    child.once("error", markExited);

    // Feed strict JSON job descriptor over stdin for wrapper/synthetic engines.
    try {
      child.stdin?.end(
        JSON.stringify({
          job_id: params.jobId,
          job_session_id: params.jobSessionId,
          owner_actor_id: params.ownerActorId,
          url: params.url,
          mode: params.mode,
          max_chars: params.maxChars,
          timeout_ms: params.timeoutMs,
          session_dir: sessionDir,
        }),
      );
    } catch {
      /* Child may ignore stdin. */
    }

    let oversized = false;
    let timedOut = false;
    let cancelRequested = false;
    let settled = false;
    let killPromise: Promise<boolean> | null = null;

    const stdoutChunks: Buffer[] = [];
    let stdoutBytes = 0;
    let stderrBytes = 0;

    const killTrigger = (reason: "cancel" | "timeout" | "oversized" | "shutdown"): Promise<boolean> => {
      if (reason === "cancel") cancelRequested = true;
      if (reason === "timeout") timedOut = true;
      if (reason === "oversized") oversized = true;
      if (!killPromise) {
        killPromise = (async () => {
          killProcessGroupSigkill(child, pid);
          const confirmed = await waitForProcessGroupExit(exitPromise, pid, cancelGraceMs);
          if (confirmed) {
            disposeSessionDir(sessionDir);
          }
          return confirmed;
        })();
      }
      return killPromise;
    };

    const ttlTimer = setTimeout(() => {
      void killTrigger("timeout");
    }, params.timeoutMs);

    child.stdout?.on("data", (chunk: Buffer | string) => {
      if (oversized || settled) return;
      const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
      stdoutBytes += buf.length;
      if (stdoutBytes > maxOutputBytes) {
        oversized = true;
        void killTrigger("oversized");
        return;
      }
      stdoutChunks.push(buf);
    });

    child.stderr?.on("data", (chunk: Buffer | string) => {
      const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
      stderrBytes += buf.length;
      if (stderrBytes > DEFAULT_MAX_STDERR_BYTES) {
        // Ignore excess stderr bytes without buffering unbounded data.
        return;
      }
    });

    const resultPromise = new Promise<ObserveHttpOutcome>((resolve) => {
      let exitCode: number | null = null;
      let spawnError: Error | null = null;

      child.once("error", (err) => {
        spawnError = err;
      });
      child.once("exit", (code) => {
        exitCode = code;
      });
      child.once("close", (code) => {
        if (settled) return;
        settled = true;
        clearTimeout(ttlTimer);
        if (exitCode === null) exitCode = code;

        // Reap any lingering process-group children (best effort).
        if (pid > 0) {
          try {
            process.kill(-pid, "SIGKILL");
          } catch {
            /* Already gone. */
          }
        }
        disposeSessionDir(sessionDir);
        activeJobs.delete(params.jobId);

        const durationMs = Date.now() - startedAtMs;

        if (cancelRequested) {
          const outcome: ObserveHttpOutcome = {
            status: 499,
            body: { ok: false, error: "cancelled", job_id: params.jobId, job_session_id: params.jobSessionId },
          };
          recordHistory({
            jobId: params.jobId,
            jobSessionId: params.jobSessionId,
            ownerActorId: params.ownerActorId,
            state: "terminated",
            recordedAtMs: Date.now(),
          });
          emitAudit({
            event: "observe_cancelled",
            job_id: params.jobId,
            job_session_id: params.jobSessionId,
            owner_actor_id: params.ownerActorId,
            ...urlLog,
            mode: params.mode,
            status: 499,
            ok: false,
            error: "cancelled",
            duration_ms: durationMs,
          });
          resolve(outcome);
          return;
        }

        if (timedOut) {
          const outcome: ObserveHttpOutcome = {
            status: 504,
            body: { ok: false, error: "worker_timeout", job_id: params.jobId, job_session_id: params.jobSessionId },
          };
          recordHistory({
            jobId: params.jobId,
            jobSessionId: params.jobSessionId,
            ownerActorId: params.ownerActorId,
            state: "terminated",
            recordedAtMs: Date.now(),
          });
          emitAudit({
            event: "observe_timeout",
            job_id: params.jobId,
            job_session_id: params.jobSessionId,
            owner_actor_id: params.ownerActorId,
            ...urlLog,
            mode: params.mode,
            status: 504,
            ok: false,
            error: "worker_timeout",
            duration_ms: durationMs,
          });
          resolve(outcome);
          return;
        }

        if (oversized) {
          const outcome: ObserveHttpOutcome = {
            status: 413,
            body: { ok: false, error: "response_too_large", job_id: params.jobId, job_session_id: params.jobSessionId },
          };
          recordHistory({
            jobId: params.jobId,
            jobSessionId: params.jobSessionId,
            ownerActorId: params.ownerActorId,
            state: "failed",
            recordedAtMs: Date.now(),
          });
          emitAudit({
            event: "observe_oversized",
            job_id: params.jobId,
            job_session_id: params.jobSessionId,
            owner_actor_id: params.ownerActorId,
            ...urlLog,
            mode: params.mode,
            status: 413,
            ok: false,
            error: "response_too_large",
            duration_ms: durationMs,
          });
          resolve(outcome);
          return;
        }

        if (spawnError || exitCode !== 0) {
          const outcome: ObserveHttpOutcome = {
            status: 503,
            body: { ok: false, error: "worker_unavailable", job_id: params.jobId, job_session_id: params.jobSessionId },
          };
          recordHistory({
            jobId: params.jobId,
            jobSessionId: params.jobSessionId,
            ownerActorId: params.ownerActorId,
            state: "failed",
            recordedAtMs: Date.now(),
          });
          emitAudit({
            event: "observe_engine_error",
            job_id: params.jobId,
            job_session_id: params.jobSessionId,
            owner_actor_id: params.ownerActorId,
            ...urlLog,
            mode: params.mode,
            status: 503,
            ok: false,
            error: "worker_unavailable",
            duration_ms: durationMs,
          });
          resolve(outcome);
          return;
        }

        const rawStdout = Buffer.concat(stdoutChunks).toString("utf-8").trim();
        let parsed: Record<string, unknown>;
        try {
          const candidate = JSON.parse(rawStdout);
          if (!candidate || typeof candidate !== "object" || Array.isArray(candidate)) {
            throw new Error("not object");
          }
          parsed = candidate as Record<string, unknown>;
        } catch {
          const outcome: ObserveHttpOutcome = {
            status: 502,
            body: { ok: false, error: "worker_unavailable", job_id: params.jobId, job_session_id: params.jobSessionId },
          };
          recordHistory({
            jobId: params.jobId,
            jobSessionId: params.jobSessionId,
            ownerActorId: params.ownerActorId,
            state: "failed",
            recordedAtMs: Date.now(),
          });
          emitAudit({
            event: "observe_malformed_output",
            job_id: params.jobId,
            job_session_id: params.jobSessionId,
            owner_actor_id: params.ownerActorId,
            ...urlLog,
            mode: params.mode,
            status: 502,
            ok: false,
            error: "worker_unavailable",
            duration_ms: durationMs,
          });
          resolve(outcome);
          return;
        }

        if (parsed.ok === false) {
          const errCode = typeof parsed.error === "string" && parsed.error.trim()
            ? parsed.error.trim()
            : "worker_unavailable";
          const errStatus =
            errCode === "private_address_blocked" || errCode === "origin_not_allowed"
              ? 422
              : errCode === "response_too_large"
                ? 413
                : errCode === "worker_timeout"
                  ? 504
                  : 503;
          const outcome: ObserveHttpOutcome = {
            status: errStatus,
            body: { ok: false, error: errCode, job_id: params.jobId, job_session_id: params.jobSessionId },
          };
          recordHistory({
            jobId: params.jobId,
            jobSessionId: params.jobSessionId,
            ownerActorId: params.ownerActorId,
            state: "failed",
            recordedAtMs: Date.now(),
          });
          emitAudit({
            event: "observe_engine_rejected",
            job_id: params.jobId,
            job_session_id: params.jobSessionId,
            owner_actor_id: params.ownerActorId,
            ...urlLog,
            mode: params.mode,
            status: errStatus,
            ok: false,
            error: errCode,
            duration_ms: durationMs,
          });
          resolve(outcome);
          return;
        }

        const finalUrl = validateFinalUrlFromEngine(parsed.final_url, params.url);
        const observedAt =
          typeof parsed.observed_at === "string" && Number.isFinite(Date.parse(parsed.observed_at))
            ? new Date(Date.parse(parsed.observed_at)).toISOString()
            : new Date().toISOString();
        const title = typeof parsed.title === "string" ? parsed.title : "";
        const engine =
          typeof parsed.engine === "string" && parsed.engine.trim()
            ? parsed.engine.trim().slice(0, 64)
            : engineName;

        const responseBody: Record<string, unknown> = {
          ok: true,
          job_id: params.jobId,
          job_session_id: params.jobSessionId,
          status: "ok",
          final_url: finalUrl,
          observed_at: observedAt,
          engine,
          title,
        };
        if (params.mode === "extract_text") {
          responseBody.text =
            typeof parsed.text === "string"
              ? parsed.text
              : typeof parsed.content === "string"
                ? parsed.content
                : "";
        } else if (params.mode === "extract_links") {
          responseBody.links = Array.isArray(parsed.links) ? parsed.links : [];
        } else if (params.mode === "screenshot") {
          responseBody.screenshot_base64 =
            typeof parsed.screenshot_base64 === "string" ? parsed.screenshot_base64 : "";
        }

        const outcome: ObserveHttpOutcome = { status: 200, body: responseBody };
        recordHistory({
          jobId: params.jobId,
          jobSessionId: params.jobSessionId,
          ownerActorId: params.ownerActorId,
          state: "ok",
          outcome,
          recordedAtMs: Date.now(),
        });
        emitAudit({
          event: "observe_ok",
          job_id: params.jobId,
          job_session_id: params.jobSessionId,
          owner_actor_id: params.ownerActorId,
          ...urlLog,
          mode: params.mode,
          status: 200,
          ok: true,
          duration_ms: durationMs,
        });
        resolve(outcome);
      });
    });

    const entry: ActiveJobEntry = {
      jobId: params.jobId,
      jobSessionId: params.jobSessionId,
      ownerActorId: params.ownerActorId,
      mode: params.mode,
      startedAtMs,
      sessionDir,
      child,
      pid,
      get exitObserved() {
        return exitObserved;
      },
      set exitObserved(_v: boolean) {
        /* Read-only facade backed by exitObserved closure flag. */
      },
      exitPromise,
      resultPromise,
      get cancelRequested() {
        return cancelRequested;
      },
      set cancelRequested(v: boolean) {
        cancelRequested = v;
      },
      get timedOut() {
        return timedOut;
      },
      set timedOut(v: boolean) {
        timedOut = v;
      },
      killTrigger,
    };

    activeJobs.set(params.jobId, entry);
    return entry;
  }

  const server = http.createServer(async (req, res) => {
    const method = String(req.method ?? "GET").toUpperCase();
    const rawPath = String(req.url ?? "/").split("?")[0];

    if (!constantTimeBearerMatch(workerToken, req.headers["authorization"])) {
      sendJson(res, 401, { ok: false, error: "unauthorized" });
      return;
    }

    // 1. Authenticated liveness & slot telemetry
    if (method === "GET" && rawPath === "/health") {
      sendJson(res, 200, {
        ok: true,
        status: "ok",
        engine: engineName,
        active_jobs: activeJobs.size,
        quarantined_jobs: quarantinedJobs.size,
        max_concurrent_jobs: maxConcurrentJobs,
      });
      return;
    }

    // 2. POST /v1/observe
    if (method === "POST" && rawPath === "/v1/observe") {
      let body: Record<string, unknown>;
      try {
        body = await readJsonBodyBounded(req, MAX_REQUEST_BODY_BYTES);
      } catch (err: unknown) {
        const e = err as { status?: number; code?: string; message?: string };
        sendJson(res, e.status ?? 400, {
          ok: false,
          error: e.code ?? "invalid_request",
          message: e.message ?? "Invalid request",
        });
        return;
      }

      let validated: ReturnType<typeof validateObserveRequest>;
      try {
        validated = validateObserveRequest(body, maxLifetimeMs);
      } catch (err: unknown) {
        const e = err as { status?: number; code?: string; message?: string };
        sendJson(res, e.status ?? 400, {
          ok: false,
          error: e.code ?? "invalid_request",
          message: e.message ?? "Invalid observe request",
        });
        return;
      }

      // Check quarantined jobs first for same job_id.
      const existingQuarantined = quarantinedJobs.get(validated.jobId);
      if (existingQuarantined) {
        if (
          existingQuarantined.jobSessionId !== validated.jobSessionId ||
          existingQuarantined.ownerActorId !== validated.ownerActorId
        ) {
          sendJson(res, 409, { ok: false, error: "job_conflict", message: "job_id conflict" });
          return;
        }
        sendJson(res, 500, { ok: false, error: "job_quarantined", state: "quarantined" });
        return;
      }

      // Check active jobs for idempotent retry vs conflict.
      const existingActive = activeJobs.get(validated.jobId);
      if (existingActive) {
        if (
          existingActive.jobSessionId !== validated.jobSessionId ||
          existingActive.ownerActorId !== validated.ownerActorId
        ) {
          sendJson(res, 409, {
            ok: false,
            error: "job_conflict",
            message: "job_id already active for a different session or owner",
          });
          return;
        }
        const outcome = await existingActive.resultPromise;
        sendJson(res, outcome.status, outcome.body);
        return;
      }

      // Check recent history for idempotent retry vs conflict.
      pruneHistory();
      const existingHistory = history.get(validated.jobId);
      if (existingHistory) {
        if (
          existingHistory.jobSessionId !== validated.jobSessionId ||
          existingHistory.ownerActorId !== validated.ownerActorId
        ) {
          sendJson(res, 409, {
            ok: false,
            error: "job_conflict",
            message: "job_id already bound to a different session or owner",
          });
          return;
        }
        if (existingHistory.state === "ok" && existingHistory.outcome) {
          sendJson(res, existingHistory.outcome.status, existingHistory.outcome.body);
          return;
        }
        sendJson(res, 409, {
          ok: false,
          error: "job_terminated",
          job_id: validated.jobId,
          job_session_id: validated.jobSessionId,
        });
        return;
      }

      // Enforce bounded concurrency (active + quarantined slots).
      if (activeJobs.size + quarantinedJobs.size >= maxConcurrentJobs) {
        sendJson(res, 429, {
          ok: false,
          error: "worker_busy",
          active_jobs: activeJobs.size,
          quarantined_jobs: quarantinedJobs.size,
        });
        return;
      }

      const entry = spawnJob(validated);
      const outcome = await entry.resultPromise;
      sendJson(res, outcome.status, outcome.body);
      return;
    }

    // 3. POST /v1/jobs/:id/cancel
    const cancelMatch = /^\/v1\/jobs\/([^/]+)\/cancel$/.exec(rawPath);
    if (method === "POST" && cancelMatch) {
      let pathJobId: string;
      try {
        pathJobId = decodeURIComponent(cancelMatch[1]);
      } catch {
        sendJson(res, 400, { ok: false, error: "invalid_request", terminated: false });
        return;
      }
      if (!SAFE_ID_RE.test(pathJobId)) {
        sendJson(res, 400, { ok: false, error: "invalid_request", terminated: false });
        return;
      }

      let body: Record<string, unknown>;
      try {
        body = await readJsonBodyBounded(req, MAX_REQUEST_BODY_BYTES);
      } catch (err: unknown) {
        const e = err as { status?: number; code?: string; message?: string };
        sendJson(res, e.status ?? 400, {
          ok: false,
          error: e.code ?? "invalid_request",
          terminated: false,
        });
        return;
      }

      for (const key of Object.keys(body)) {
        if (!ALLOWED_CANCEL_KEYS.has(key)) {
          sendJson(res, 400, { ok: false, error: "invalid_request", terminated: false });
          return;
        }
      }
      if (body.job_id !== undefined && body.job_id !== pathJobId) {
        sendJson(res, 400, { ok: false, error: "invalid_request", terminated: false });
        return;
      }
      const jobSessionId = typeof body.job_session_id === "string" ? body.job_session_id.trim() : "";
      const ownerActorId = typeof body.owner_actor_id === "string" ? body.owner_actor_id.trim() : "";
      if (!SAFE_ID_RE.test(jobSessionId) || !ownerActorId || ownerActorId.length > 128) {
        sendJson(res, 400, { ok: false, error: "invalid_request", terminated: false });
        return;
      }

      const active = activeJobs.get(pathJobId);
      if (active) {
        if (active.jobSessionId !== jobSessionId || active.ownerActorId !== ownerActorId) {
          sendJson(res, 409, {
            ok: false,
            job_id: pathJobId,
            terminated: false,
            error: "job_conflict",
          });
          return;
        }
        const confirmed = await active.killTrigger("cancel");
        if (confirmed && active.exitObserved) {
          activeJobs.delete(pathJobId);
          quarantinedJobs.delete(pathJobId);
          disposeSessionDir(active.sessionDir);
          recordHistory({
            jobId: pathJobId,
            jobSessionId,
            ownerActorId,
            state: "terminated",
            recordedAtMs: Date.now(),
          });
          emitAudit({
            event: "cancel_confirmed",
            job_id: pathJobId,
            job_session_id: jobSessionId,
            owner_actor_id: ownerActorId,
            status: 200,
            ok: true,
          });
          sendJson(res, 200, {
            ok: true,
            job_id: pathJobId,
            job_session_id: jobSessionId,
            terminated: true,
            state: "terminated",
          });
          return;
        }

        // Termination NOT confirmed: quarantine slot and return 500 terminated: false!
        activeJobs.delete(pathJobId);
        quarantinedJobs.set(pathJobId, {
          jobId: pathJobId,
          jobSessionId,
          ownerActorId,
          pid: active.pid,
          sessionDir: active.sessionDir,
          quarantinedAtMs: Date.now(),
          exitObserved: () => active.exitObserved,
        });
        emitAudit({
          event: "cancel_unconfirmed_quarantined",
          job_id: pathJobId,
          job_session_id: jobSessionId,
          owner_actor_id: ownerActorId,
          status: 500,
          ok: false,
          error: "termination_unconfirmed",
        });
        sendJson(res, 500, {
          ok: false,
          job_id: pathJobId,
          job_session_id: jobSessionId,
          terminated: false,
          state: "quarantined",
          error: "termination_unconfirmed",
        });
        return;
      }

      const quarantined = quarantinedJobs.get(pathJobId);
      if (quarantined) {
        if (quarantined.jobSessionId !== jobSessionId || quarantined.ownerActorId !== ownerActorId) {
          sendJson(res, 409, {
            ok: false,
            job_id: pathJobId,
            terminated: false,
            error: "job_conflict",
          });
          return;
        }
        if (quarantined.pid > 0) {
          try {
            process.kill(-quarantined.pid, "SIGKILL");
          } catch {
            /* Already gone. */
          }
        }
        if (quarantined.exitObserved() && !isProcessGroupAlive(quarantined.pid)) {
          quarantinedJobs.delete(pathJobId);
          disposeSessionDir(quarantined.sessionDir);
          recordHistory({
            jobId: pathJobId,
            jobSessionId,
            ownerActorId,
            state: "terminated",
            recordedAtMs: Date.now(),
          });
          sendJson(res, 200, {
            ok: true,
            job_id: pathJobId,
            job_session_id: jobSessionId,
            terminated: true,
            state: "terminated",
          });
          return;
        }
        sendJson(res, 500, {
          ok: false,
          job_id: pathJobId,
          job_session_id: jobSessionId,
          terminated: false,
          state: "quarantined",
          error: "termination_unconfirmed",
        });
        return;
      }

      pruneHistory();
      const past = history.get(pathJobId);
      if (past) {
        if (past.jobSessionId !== jobSessionId || past.ownerActorId !== ownerActorId) {
          sendJson(res, 409, {
            ok: false,
            job_id: pathJobId,
            terminated: false,
            error: "job_conflict",
          });
          return;
        }
        sendJson(res, 200, {
          ok: true,
          job_id: pathJobId,
          job_session_id: jobSessionId,
          terminated: true,
          state: "terminated",
        });
        return;
      }

      sendJson(res, 404, {
        ok: false,
        job_id: pathJobId,
        job_session_id: jobSessionId,
        terminated: false,
        error: "job_not_found",
      });
      return;
    }

    sendJson(res, 404, { ok: false, error: "not_found" });
  });

  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(listenPort, listenHost, () => {
      server.removeListener("error", reject);
      resolve();
    });
  });

  const addr = server.address();
  const boundPort = typeof addr === "object" && addr ? addr.port : listenPort;
  const boundHost = typeof addr === "object" && addr ? addr.address : listenHost;
  const formattedHost = boundHost.includes(":") ? `[${boundHost}]` : boundHost;

  return {
    server,
    host: boundHost,
    port: boundPort,
    url: `http://${formattedHost}:${boundPort}`,
    activeCount: () => activeJobs.size,
    quarantinedCount: () => quarantinedJobs.size,
    close: async () => {
      const kills = Array.from(activeJobs.values()).map((entry) => entry.killTrigger("shutdown"));
      await Promise.allSettled(kills);
      for (const q of quarantinedJobs.values()) {
        if (q.pid > 0) {
          try {
            process.kill(-q.pid, "SIGKILL");
          } catch {
            /* Best effort. */
          }
        }
        disposeSessionDir(q.sessionDir);
      }
      quarantinedJobs.clear();
      await new Promise<void>((resolve) => {
        server.close(() => resolve());
        if (typeof (server as { closeAllConnections?: () => void }).closeAllConnections === "function") {
          (server as { closeAllConnections: () => void }).closeAllConnections();
        }
      });
    },
  };
}

function parseIntEnv(raw: string | undefined, fallback: number): number {
  const n = Number(raw);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : fallback;
}

if (import.meta.main) {
  const workerToken = (process.env.WORKER_TOKEN ?? "").trim();
  if (!workerToken) {
    console.error(
      JSON.stringify({
        component: "web_browser_worker_supervisor",
        event: "startup_refused",
        error: "worker_token_required",
      }),
    );
    process.exit(2);
  }
  const listenHost = (process.env.WORKER_HOST ?? "127.0.0.1").trim();
  const listenPort = parseIntEnv(process.env.WORKER_PORT, 18090);
  const engineArgs = (process.env.WORKER_ENGINE_ARGS ?? "")
    .split(" ")
    .map((s) => s.trim())
    .filter(Boolean);

  createWorkerSupervisorServer({
    listenHost,
    listenPort,
    workerToken,
    engineBin: (process.env.WORKER_ENGINE_BIN ?? "/opt/blood-browser/blood-browser").trim(),
    engineArgs,
    engineName: (process.env.WORKER_ENGINE_NAME ?? "blood-browser-v0.1.14").trim(),
    httpProxy: (process.env.HTTP_PROXY ?? "").trim() || undefined,
    httpsProxy: (process.env.HTTPS_PROXY ?? "").trim() || undefined,
    maxConcurrentJobs: parseIntEnv(
      process.env.WORKER_MAX_CONCURRENT_JOBS,
      DEFAULT_MAX_CONCURRENT_JOBS,
    ),
    maxLifetimeMs: parseIntEnv(process.env.WORKER_MAX_LIFETIME_MS, DEFAULT_MAX_LIFETIME_MS),
    maxOutputBytes: parseIntEnv(process.env.WORKER_MAX_OUTPUT_BYTES, DEFAULT_MAX_OUTPUT_BYTES),
    cancelGraceMs: parseIntEnv(process.env.WORKER_CANCEL_GRACE_MS, DEFAULT_CANCEL_GRACE_MS),
    sessionRootDir: (process.env.WORKER_SESSION_ROOT ?? os.tmpdir()).trim(),
    onAudit: (ev) => {
      console.error(JSON.stringify({ component: "web_browser_worker_supervisor", ...ev }));
    },
  }).then((handle) => {
    console.error(
      JSON.stringify({
        component: "web_browser_worker_supervisor",
        event: "listening",
        url: handle.url,
      }),
    );
  });
}
