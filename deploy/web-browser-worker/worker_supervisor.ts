/**
 * Isolated Web Browser Worker Supervisor (Layer 1 Controller).
 *
 * ZERO imports of Hub DB, Hub tokens, or Hub admin routes.
 *
 * 3-Layer Secret-Less Isolated-VM Topology:
 *   - Layer 1 (THIS process): Runs in a dedicated controller namespace/UID on
 *     the isolated VM OUTSIDE every browser container! Holds `WORKER_TOKEN` and
 *     spawns ephemeral per-job browser containers via `PodmanPerJobContainerRunner`.
 *     NEVER reachable from `hubbot-web-internal`!
 *   - Layer 2 (`egress-proxy` container): Dual-homed bridge between
 *     `hubbot-web-internal` (`egress-proxy:3128`) and `hubbot-web-outbound`
 *     (`env -i`, zero Hub secrets).
 *   - Layer 3 (Ephemeral per-job `blood-browser v0.1.14` container): Minimal
 *     secret-less single-job image (`USER 65534:65534`, NO Bun, NO supervisor,
 *     NO `WORKER_TOKEN`, NO listening port) attached ONLY to `hubbot-web-internal`
 *     with `--dns=none`, separate PID/mount/network/cgroup namespace per job,
 *     unique job labels (`hubbot.web_worker=1`, `hubbot.job_id=<id>`,
 *     `hubbot.job_session_id=<sid>`) + out-of-band `--cidfile`, and killed via
 *     `podman kill --signal SIGKILL` + `podman rm -f` + explicit container-absence
 *     proof via `podman container exists` (exit `1` without daemon error) AND
 *     empty `podman ps -aq --filter label=hubbot.job_id=<id>` (exit `0`) —
 *     killing the entire per-job cgroup including any `setsid()`-escaped
 *     descendants and failing closed to `quarantined` on exit `125` / daemon
 *     errors / unconfirmed absence!
 *
 * Exact `blood-browser v0.1.14` (`f0302b6f00984a7d9acc06bffe0abf56ca9d5ffa`)
 * CLI mapping verified against upstream `pkg/app/cli.blood`, `pkg/app/api.blood`,
 * `pkg/app/job.blood`, `pkg/app/render.blood`, `pkg/extract/extract.blood`,
 * `pkg/net/policy.blood`, and `pkg/netio/conn.blood`:
 *   - `extract_text`  -> `markdown <url> --block-private-networks --allow-origin <origin> --timeout <ms> [--proxy <url>] --json`
 *   - `extract_links` -> `links <url> --block-private-networks --allow-origin <origin> --timeout <ms> [--proxy <url>] --json`
 *   - `screenshot`    -> `screenshot <url> -o <out.json> --format png --block-private-networks --allow-origin <origin> --timeout <ms> [--proxy <url>] --json`
 *
 *   Both `--block-private-networks` AND `--allow-origin <origin>` are ALWAYS
 *   enabled (`--block-private-networks` is NEVER removed). In `v0.1.14`
 *   `pkg/netio/conn.blood:132, 207-216`, `--block-private-networks` + `--proxy`
 *   performs a pre-dial `.AskTarget` lookup and validates `is_public(a)` before
 *   sending the hostname to `egress-proxy:3128`. Under `--dns=none`, Layer 1
 *   injects ONLY a constrained single-host strictly-public IP pin
 *   (`--add-host=<target_host>:<verified_public_ip>`) when configured/resolved,
 *   preserving `--dns=none`, `--block-private-networks`, and `--allow-origin`.
 *
 * Synthetic test driver (`WEB_WORKER_ENGINE_DRIVER=synthetic-test-only`) is
 * STRICTLY opt-in for local contract tests without a Podman daemon — NEVER the
 * default, NOT real-engine E2E, and NOT a container/cgroup security boundary!
 *
 * Zero raw URL path logging: logs ONLY `scheme + host + port + path_hash`
 * (first 8 hex chars of SHA-256(pathname)) — NEVER raw pathname or `?query`.
 */

import { spawn, type ChildProcess } from "node:child_process";
import { createHash, randomBytes, timingSafeEqual } from "node:crypto";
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

export type WorkerEngineDriver =
  | "podman-blood-browser-v0.1.14"
  | "blood-browser-v0.1.14"
  | "synthetic-test-only";

export const DEFAULT_ENGINE_DRIVER: WorkerEngineDriver = "podman-blood-browser-v0.1.14";
export const MAX_SCREENSHOT_BYTES = 512 * 1024; // 512 KiB strict cap on decoded PNG bytes
export const MAX_SCREENSHOT_JSON_BYTES = 2 * 1024 * 1024; // 2 MiB strict cap on /out/screenshot.json envelope
export const MAX_EXTRACTED_LINKS = 100;
export const MAX_LINK_TEXT_CHARS = 200;
export const PNG_MAGIC_BYTES = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);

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
const SAFE_CONTAINER_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,120}$/;
const SAFE_CID_RE = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/;
const SAFE_NET_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,120}$/;
const SAFE_IP_RE = /^[0-9A-Fa-f:.]{3,64}$/;
export const PODMAN_WORKER_LABEL = "hubbot.web_worker=1";

export type PodmanContainerAbsenceState = "absent" | "exists" | "unknown";

export interface StartupOrphanReconcileResult {
  ok: boolean;
  foundContainerIds: string[];
  removedContainerIds: string[];
  remainingContainerIds: string[];
  error?: string;
}
const MAX_REQUEST_BODY_BYTES = 16 * 1024;
const DEFAULT_MAX_OUTPUT_BYTES = 1024 * 1024; // 1 MiB stdout cap
const DEFAULT_MAX_STDERR_BYTES = 16 * 1024;
const DEFAULT_MAX_CONCURRENT_JOBS = 2;
/** Podman default concurrency is 1 so at most ONE job container + egress-proxy
 *  ever share `hubbot-web-internal` (prevents sibling-worker lateral movement). */
export const DEFAULT_PODMAN_MAX_CONCURRENT_JOBS = 1;
const DEFAULT_MAX_LIFETIME_MS = 25_000;
const DEFAULT_CANCEL_GRACE_MS = 2_000;
const MAX_HISTORY_ENTRIES = 256;
const HISTORY_TTL_MS = 5 * 60_000;
const CONTAINER_SCREENSHOT_PATH = "/out/screenshot.json";

export interface SupervisorAuditEvent {
  ts: string;
  event: string;
  driver?: WorkerEngineDriver;
  synthetic_test_only?: boolean;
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

export interface BloodBrowserV0114CommandRequest {
  url: string;
  mode: SupervisorObserveMode;
  timeoutMs: number;
  maxChars?: number;
}

export interface BloodBrowserV0114CommandOptions {
  screenshotOutputPath?: string;
  httpProxy?: string;
  httpsProxy?: string;
  /** Optional explicit proxy URL override for `--proxy`; defaults to `httpsProxy || httpProxy`. */
  proxyUrl?: string;
  homeDir?: string;
  childPathEnv?: string;
}

export interface BloodBrowserV0114CommandSpec {
  subcommand: "markdown" | "links" | "screenshot";
  args: string[];
  env: Record<string, string>;
  screenshotOutputPath?: string;
  usesJsonEnvelope: boolean;
}

export interface ParsedBloodBrowserLink {
  href: string;
  text: string;
}

export type ParsedBloodBrowserOutput =
  | {
      ok: true;
      final_url: string;
      title: string;
      text?: string;
      links?: ParsedBloodBrowserLink[];
      screenshot_base64?: string;
      byte_length?: number;
      truncated?: boolean;
    }
  | {
      ok: false;
      status: number;
      error: string;
      upstream_status?: number;
      message?: string;
    };

export interface PodmanPerJobRunConfig {
  podmanBin?: string;
  pinnedBrowserImage: string;
  internalNetwork: string;
  egressProxyIp: string;
  httpProxy?: string;
  httpsProxy?: string;
  memoryLimit?: string;
  pidsLimit?: number;
  cpus?: string;
  tmpfsSpec?: string;
  containerUser?: string;
  /**
   * Pass `--userns=keep-id:uid=65534,gid=65534` on `screenshot` mode (when
   * `/out` is written to the host `0700` bind mount) so rootless Podman maps
   * container `65534:65534` to the invoking host UID/GID without weakening the
   * host directory mode (`0700`). Defaults to `true` when rootless
   * (`process.getuid?.() !== 0`). Never passed on `markdown` / `links` modes.
   */
  podmanUsernsKeepId?: boolean;
  /**
   * Optional constrained single-host public-IP pin table (`hostname -> public_ip`),
   * e.g. from `HUBBOT_WEB_CONSTRAINED_HOST_PIN=synth.example=198.51.101.1`.
   * ONLY an exact target hostname match gets `--add-host=<host>:<ip>`, and every
   * IP MUST pass `isStrictlyPublicIp()` (fail-closed otherwise).
   */
  constrainedHostPins?: Record<string, string>;
  /**
   * Optional external single-host pre-resolver callback for isolated non-synthetic VMs.
   * Resolves ONLY the requested target domain once outside the container and returns
   * a single verified strictly-public IP (or null); non-public IPs fail closed.
   */
  constrainedHostPinResolver?: (hostname: string) => Promise<string | null> | string | null;
}

export interface TargetHostPublicPin {
  host: string;
  ip: string;
}

export interface WorkerSupervisorOptions {
  listenHost?: string;
  listenPort?: number;
  workerToken: string;
  /**
   * Execution driver:
   * - `"podman-blood-browser-v0.1.14"` (DEFAULT): per-job ephemeral rootless
   *   Podman container running pinned `blood-browser v0.1.14` in its own
   *   PID/mount/net/cgroup namespace.
   * - `"blood-browser-v0.1.14"`: direct CLI adapter subprocess (contract tests
   *   only; NOT a container/cgroup security boundary).
   * - `"synthetic-test-only"`: explicit opt-in synthetic harness for local
   *   contract tests without Podman (NEVER the default; NOT real-engine E2E!).
   */
  engineDriver?: WorkerEngineDriver;
  /** Required for `podman-blood-browser-v0.1.14` driver (default). */
  podman?: Partial<PodmanPerJobRunConfig>;
  /** Binary path for `blood-browser-v0.1.14` or `synthetic-test-only` drivers. */
  engineBin?: string;
  /** Prefix args (e.g. `["run", "synthetic.ts", "--"]`) for `synthetic-test-only` or local shim. */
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
  driver: WorkerEngineDriver;
  activeCount: () => number;
  quarantinedCount: () => number;
  startupQuarantined: () => boolean;
  startupReconciledOrphans: () => number;
  close: () => Promise<void>;
}

interface ObserveHttpOutcome {
  status: number;
  body: Record<string, unknown>;
}

interface ValidatedObserveRequest {
  jobId: string;
  jobSessionId: string;
  ownerActorId: string;
  url: string;
  mode: SupervisorObserveMode;
  maxChars: number;
  timeoutMs: number;
}

interface RunningJobHandle {
  jobId: string;
  jobSessionId: string;
  ownerActorId: string;
  mode: SupervisorObserveMode;
  startedAtMs: number;
  sessionDir: string;
  containerName?: string;
  cidFilePath?: string;
  pid: number;
  isExitObserved: () => boolean;
  resultPromise: Promise<ObserveHttpOutcome>;
  killTrigger: (reason: "cancel" | "timeout" | "oversized" | "shutdown") => Promise<boolean>;
  verifyTerminated: () => Promise<boolean>;
  quarantineUnconfirmed: (eventName: string, status: number, errCode: string) => void;
}

interface QuarantinedJobEntry {
  jobId: string;
  jobSessionId: string;
  ownerActorId: string;
  pid: number;
  containerName?: string;
  cidFilePath?: string;
  sessionDir: string;
  quarantinedAtMs: number;
  verifyTerminated: () => Promise<boolean>;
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

/**
 * Build the minimal controller env used ONLY to invoke the local `podman` CLI.
 * Strips `WORKER_TOKEN` and all Hub secrets while retaining rootless Podman
 * socket/runtime vars (`PATH`, `HOME`, `XDG_RUNTIME_DIR`, `DBUS_SESSION_BUS_ADDRESS`,
 * `CONTAINER_HOST`).
 */
export function buildMinimalPodmanClientEnv(
  sourceEnv: NodeJS.ProcessEnv = process.env,
): Record<string, string> {
  const env: Record<string, string> = {
    PATH: sourceEnv.PATH || "/usr/local/bin:/usr/bin:/bin",
    HOME: sourceEnv.HOME || os.homedir() || "/tmp",
    LANG: "C.UTF-8",
    TZ: "UTC",
  };
  for (const key of [
    "XDG_RUNTIME_DIR",
    "DBUS_SESSION_BUS_ADDRESS",
    "CONTAINER_HOST",
    "CONTAINERS_CONF",
    "CONTAINERS_STORAGE_CONF",
  ]) {
    const val = sourceEnv[key];
    if (typeof val === "string" && val.length > 0) {
      env[key] = val;
    }
  }
  return env;
}

/**
 * Build the exact verified `blood-browser v0.1.14` CLI command & environment.
 *
 * Verified against upstream `context-dot-dev/blood-browser` tag `v0.1.14`
 * (`f0302b6f00984a7d9acc06bffe0abf56ca9d5ffa`), `pkg/app/cli.blood`,
 * `pkg/app/api.blood`, `pkg/app/job.blood`, `pkg/app/render.blood`,
 * `pkg/net/policy.blood`, `pkg/netio/conn.blood`, and `pkg/app/update_notice.blood`:
 *   - Subcommands (`what_of`): `markdown`, `links`, `screenshot`
 *   - Verified flags (`page_spec_with_intro`):
 *     * `--block-private-networks` (ALWAYS enabled — NEVER omitted; sets
 *       `allow_private = false`, `allow_file = false`)
 *     * `--allow-origin <parsed.origin>` (ALWAYS enabled alongside
 *       `--block-private-networks`; enforces strict single-origin POC boundary
 *       via `origin_allowed` in `pkg/net/policy.blood:123` and keeps
 *       `allow_file = false` per `pkg/app/cli.blood:249-251`)
 *     * `--timeout <ms>` (timeout in ms, `1..=3600000`)
 *     * `--proxy <url>` (HTTP(S)/SOCKS5 proxy URL when configured)
 *     * `--json` (ALWAYS passed on ALL 3 modes — `markdown`, `links`, and
 *       `screenshot -o /out/screenshot.json --format png --json` — so every
 *       mode emits an explicit HTTP `status` field for strict 2xx enforcement!)
 *     * `-o <path>` + `--format png` + `--json` (for `screenshot` JSON envelope
 *       containing `{ url, status, title, content_type, width, height, base64 }`)
 *   - Verified env:
 *     * `BLOOD_BROWSER_NO_UPDATE_NOTIFIER=1` (checked in `maybe_offer_update`)
 *     * `HTTP_PROXY` / `HTTPS_PROXY`, `NO_PROXY=""`, `TZ=UTC`, `LANG=C.UTF-8`
 *     * ZERO `WORKER_TOKEN` or Hub secrets
 */
export function buildBloodBrowserV0114Command(
  req: BloodBrowserV0114CommandRequest,
  opts: BloodBrowserV0114CommandOptions = {},
): BloodBrowserV0114CommandSpec {
  const rawUrl = String(req.url ?? "").trim();
  let parsed: URL;
  try {
    parsed = new URL(rawUrl);
  } catch {
    throw new Error("Invalid URL for blood-browser v0.1.14 command");
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new Error("blood-browser v0.1.14 adapter allows http/https URLs only");
  }
  if (parsed.username || parsed.password) {
    throw new Error("blood-browser v0.1.14 adapter disallows embedded URL credentials");
  }
  const normalizedUrl = parsed.toString();
  if (normalizedUrl.startsWith("-") || /[\r\n\0]/.test(normalizedUrl)) {
    throw new Error("Unsafe URL for blood-browser v0.1.14 CLI");
  }

  const timeoutMs = Math.max(1_000, Math.min(60_000, Math.floor(Number(req.timeoutMs) || 15_000)));
  const httpProxy = (opts.httpProxy ?? "").trim() || undefined;
  const httpsProxy = (opts.httpsProxy ?? "").trim() || undefined;
  const proxyUrl = (opts.proxyUrl ?? httpsProxy ?? httpProxy ?? "").trim() || undefined;

  const commonFlags: string[] = [
    "--block-private-networks",
    "--allow-origin",
    parsed.origin,
    "--timeout",
    String(timeoutMs),
  ];
  if (proxyUrl) {
    commonFlags.push("--proxy", proxyUrl);
  }

  const env = buildIsolatedJobChildEnv({
    sessionDir: opts.homeDir || "/tmp",
    httpProxy: httpProxy ?? proxyUrl,
    httpsProxy: httpsProxy ?? proxyUrl,
    childPathEnv: opts.childPathEnv,
  });

  if (req.mode === "extract_text") {
    return {
      subcommand: "markdown",
      args: ["markdown", normalizedUrl, ...commonFlags, "--json"],
      env,
      usesJsonEnvelope: true,
    };
  }
  if (req.mode === "extract_links") {
    return {
      subcommand: "links",
      args: ["links", normalizedUrl, ...commonFlags, "--json"],
      env,
      usesJsonEnvelope: true,
    };
  }
  if (req.mode === "screenshot") {
    const outPath = (opts.screenshotOutputPath ?? CONTAINER_SCREENSHOT_PATH).trim();
    if (!outPath || outPath === "-" || outPath.startsWith("-") || /[\r\n\0]/.test(outPath)) {
      throw new Error("screenshot mode requires a safe non-stdout output file path");
    }
    return {
      subcommand: "screenshot",
      args: [
        "screenshot",
        normalizedUrl,
        "-o",
        outPath,
        "--format",
        "png",
        ...commonFlags,
        "--json",
      ],
      env,
      screenshotOutputPath: outPath,
      usesJsonEnvelope: true,
    };
  }

  throw new Error(`Unsupported mode for blood-browser v0.1.14: ${String(req.mode)}`);
}

/**
 * Strict HTTP status enforcement for ALL `blood-browser v0.1.14` `--json`
 * envelopes (`markdown`, `links`, and `screenshot`):
 *   - `status` MUST be an integer in `200..=299`.
 *   - `status === 403` ALWAYS fails closed with HTTP `422` (`private_address_blocked`)
 *     — NEVER inspects response body text to allow/unblock a `403`, preventing
 *     any body-string spoofing or bypass!
 *   - Any other non-2xx (`status < 200 || status >= 300`) or missing/non-integer
 *     `status` ALWAYS fails closed with HTTP `502` (`upstream_http_error`).
 */
function enforceBloodBrowserHttpStatus(
  rawStatus: unknown,
):
  | { ok: true; status: number }
  | { ok: false; status: number; error: string; upstream_status?: number } {
  if (typeof rawStatus !== "number" || !Number.isInteger(rawStatus)) {
    return { ok: false, status: 502, error: "upstream_http_error" };
  }
  if (rawStatus === 403) {
    return {
      ok: false,
      status: 422,
      error: "private_address_blocked",
      upstream_status: 403,
    };
  }
  if (rawStatus < 200 || rawStatus >= 300) {
    return {
      ok: false,
      status: 502,
      error: "upstream_http_error",
      upstream_status: rawStatus,
    };
  }
  return { ok: true, status: rawStatus };
}

function mapBloodBrowserFailCode(
  code: string,
  exitCode?: number | null,
): { status: number; error: string } {
  const normalized = code.trim().toLowerCase();
  if (normalized === "blocked") {
    return { status: 422, error: "private_address_blocked" };
  }
  if (normalized === "timeout" || exitCode === 5) {
    return { status: 504, error: "worker_timeout" };
  }
  if (normalized === "too_large") {
    return { status: 413, error: "response_too_large" };
  }
  if (normalized === "bad_url") {
    return { status: 400, error: "invalid_url" };
  }
  if (normalized === "bad_request" || exitCode === 2) {
    return { status: 400, error: "invalid_request" };
  }
  return { status: 503, error: "worker_unavailable" };
}

function extractStderrBloodFailCode(stderrText: string): string {
  // Upstream `cli.blood` emits: `blood-browser: page 1: <fail_code>: <message>`
  const match = /blood-browser:\s*page\s+\d+:\s*([a-z_]+)\s*:/i.exec(stderrText);
  return match ? match[1].toLowerCase() : "";
}

function validateFinalUrlFromEngine(raw: unknown, fallbackUrl: string): string {
  if (typeof raw !== "string" || !raw.trim()) return fallbackUrl;
  try {
    const parsed = new URL(raw.trim());
    if (
      (parsed.protocol === "http:" || parsed.protocol === "https:") &&
      !parsed.username &&
      !parsed.password
    ) {
      return parsed.toString();
    }
  } catch {
    /* Fall through to fallbackUrl. */
  }
  return fallbackUrl;
}

function normalizeHttpHttpsLinkHref(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!trimmed || trimmed.length > 2048) return null;
  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return null;
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
  if (parsed.username || parsed.password) return null;
  return parsed.toString();
}

function boundExtractedLinks(
  rawEntries: unknown[],
  maxChars: number,
): { links: ParsedBloodBrowserLink[]; truncated: boolean } {
  const out: ParsedBloodBrowserLink[] = [];
  const seen = new Set<string>();
  const charBudget = Math.max(200, Math.min(3800, Math.floor(maxChars || 2400)));
  let usedChars = 0;
  let truncated = false;

  for (const item of rawEntries) {
    if (!item || typeof item !== "object" || Array.isArray(item)) continue;
    const rec = item as Record<string, unknown>;
    // Exact v0.1.14 `extract.Link` uses `url`; also accept `href` if normalized upstream.
    const href = normalizeHttpHttpsLinkHref(rec.url ?? rec.href);
    if (!href) continue;
    if (seen.has(href)) continue;
    const rawText = typeof rec.text === "string" ? rec.text.replace(/\s+/g, " ").trim() : "";
    const text = rawText.slice(0, MAX_LINK_TEXT_CHARS);
    const entryCost = href.length + text.length + 12;
    if (out.length >= MAX_EXTRACTED_LINKS || (out.length > 0 && usedChars + entryCost > charBudget)) {
      truncated = true;
      break;
    }
    seen.add(href);
    out.push({ href, text });
    usedChars += entryCost;
  }
  return { links: out, truncated };
}

function readRegularFileBoundedNoFollow(
  filePath: string,
  maxBytes: number,
): { ok: true; data: Buffer } | { ok: false; status: number; error: string } {
  if (!filePath || !filePath.trim()) {
    return { ok: false, status: 502, error: "worker_unavailable" };
  }

  // 1. lstat check FIRST: reject symlinks and non-regular files (FIFO/socket/dir/device)!
  let lstatInfo: fs.Stats;
  try {
    lstatInfo = fs.lstatSync(filePath);
  } catch {
    return { ok: false, status: 502, error: "worker_unavailable" };
  }
  if (lstatInfo.isSymbolicLink() || !lstatInfo.isFile()) {
    return { ok: false, status: 502, error: "worker_unavailable" };
  }
  if (lstatInfo.size > maxBytes) {
    return { ok: false, status: 413, error: "response_too_large" };
  }
  if (lstatInfo.size < 2) {
    return { ok: false, status: 502, error: "worker_unavailable" };
  }

  // 2. Open with O_NOFOLLOW (when available) to prevent TOCTOU symlink swap!
  const openFlags =
    fs.constants.O_RDONLY | (typeof fs.constants.O_NOFOLLOW === "number" ? fs.constants.O_NOFOLLOW : 0);
  let fd: number;
  try {
    fd = fs.openSync(filePath, openFlags);
  } catch {
    return { ok: false, status: 502, error: "worker_unavailable" };
  }

  try {
    const fstatInfo = fs.fstatSync(fd);
    if (!fstatInfo.isFile()) {
      return { ok: false, status: 502, error: "worker_unavailable" };
    }
    if (fstatInfo.size > maxBytes) {
      return { ok: false, status: 413, error: "response_too_large" };
    }
    if (fstatInfo.size < 2) {
      return { ok: false, status: 502, error: "worker_unavailable" };
    }

    // Read up to maxBytes + 1 bytes to guard against concurrent growth.
    const maxRead = maxBytes + 1;
    const chunks: Buffer[] = [];
    let total = 0;
    const scratch = Buffer.allocUnsafe(Math.min(65_536, maxRead));
    while (true) {
      const n = fs.readSync(fd, scratch, 0, Math.min(scratch.length, maxRead - total), null);
      if (n <= 0) break;
      total += n;
      if (total > maxBytes) {
        return { ok: false, status: 413, error: "response_too_large" };
      }
      chunks.push(Buffer.from(scratch.subarray(0, n)));
    }
    return { ok: true, data: Buffer.concat(chunks, total) };
  } catch {
    return { ok: false, status: 502, error: "worker_unavailable" };
  } finally {
    try {
      fs.closeSync(fd);
    } catch {
      /* Best effort close. */
    }
  }
}

/**
 * Parse and verify `blood-browser v0.1.14` `screenshot -o /out/screenshot.json
 * --format png --json` output envelope (`{ url, status, title, content_type,
 * width, height, base64, notes, request_id }`).
 *
 * Enforces strict HTTP `status` (`200..=299`) BEFORE trusting any PNG bytes:
 *   - `status === 403` -> `422 private_address_blocked` (zero PNG returned)
 *   - non-2xx / missing `status` -> `502 upstream_http_error` (zero PNG returned)
 *   - `content_type` MUST be `image/png`
 *   - `base64` decodes to valid PNG magic (`\x89PNG\r\n\x1a\n`) within `<= 512 KiB`
 */
function readVerifiedScreenshotJsonEnvelope(
  screenshotJsonPath: string,
  fallbackUrl: string,
): ParsedBloodBrowserOutput {
  const fileRes = readRegularFileBoundedNoFollow(screenshotJsonPath, MAX_SCREENSHOT_JSON_BYTES);
  if (!fileRes.ok) {
    return { ok: false, status: fileRes.status, error: fileRes.error };
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(fileRes.data.toString("utf-8"));
  } catch {
    return { ok: false, status: 502, error: "worker_unavailable" };
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    return { ok: false, status: 502, error: "worker_unavailable" };
  }
  const obj = parsed as Record<string, unknown>;

  if (obj.error && typeof obj.error === "object") {
    const errObj = obj.error as Record<string, unknown>;
    const code = typeof errObj.code === "string" ? errObj.code : "";
    const mapped = mapBloodBrowserFailCode(code);
    return { ok: false, status: mapped.status, error: mapped.error };
  }

  const statusCheck = enforceBloodBrowserHttpStatus(obj.status);
  if (!statusCheck.ok) {
    return {
      ok: false,
      status: statusCheck.status,
      error: statusCheck.error,
      ...(typeof statusCheck.upstream_status === "number"
        ? { upstream_status: statusCheck.upstream_status }
        : {}),
    };
  }

  const contentType =
    typeof obj.content_type === "string"
      ? obj.content_type.toLowerCase().split(";")[0].trim()
      : "";
  if (contentType !== "image/png") {
    return { ok: false, status: 502, error: "worker_unavailable" };
  }

  if (typeof obj.base64 !== "string") {
    return { ok: false, status: 502, error: "worker_unavailable" };
  }
  const compactB64 = obj.base64.replace(/\s+/g, "");
  if (
    !compactB64 ||
    compactB64.length % 4 !== 0 ||
    !/^[A-Za-z0-9+/]*={0,2}$/.test(compactB64)
  ) {
    return { ok: false, status: 502, error: "worker_unavailable" };
  }

  const pngBuf = Buffer.from(compactB64, "base64");
  if (pngBuf.length > MAX_SCREENSHOT_BYTES) {
    return { ok: false, status: 413, error: "response_too_large" };
  }
  if (
    pngBuf.length < PNG_MAGIC_BYTES.length ||
    !pngBuf.subarray(0, PNG_MAGIC_BYTES.length).equals(PNG_MAGIC_BYTES)
  ) {
    return { ok: false, status: 502, error: "worker_unavailable" };
  }

  return {
    ok: true,
    final_url: validateFinalUrlFromEngine(obj.url, fallbackUrl),
    title: typeof obj.title === "string" ? obj.title : "",
    screenshot_base64: pngBuf.toString("base64"),
    byte_length: pngBuf.length,
  };
}

/**
 * Parse exact `blood-browser v0.1.14` `--json` output envelopes for
 * `extract_text` (`markdown --json`), `extract_links` (`links --json`), and
 * `screenshot` (`screenshot -o /out/screenshot.json --format png --json`).
 *
 * Enforces strict HTTP `status` (`200..=299`) across ALL 3 modes BEFORE
 * trusting any body/links/PNG (ZERO body-string unblock bypass):
 *   - `v0.1.14` `--json` error envelope `{"error":{"code":"...","message":"..."}}`
 *   - `status === 403` -> HTTP `422` (`private_address_blocked`, `upstream_status: 403`)
 *   - any other non-2xx or missing `status` -> HTTP `502` (`upstream_http_error`)
 *   - `extract_text`: `{ url, status, title, content_type, content }` bounded to `maxChars`
 *   - `extract_links`: `{ url, status, title, data: Link[] }` bounded `{ href, text }[]` (`http:`/`https:` only)
 *   - `screenshot`: validates `/out/screenshot.json` via `lstat` (non-symlink regular
 *     file) + `O_NOFOLLOW`, strict `status` (`200..=299`), `content_type: "image/png"`,
 *     PNG magic bytes, and `<= 512 KiB` decoded PNG cap
 */
export function parseBloodBrowserV0114Output(
  mode: SupervisorObserveMode,
  stdout: string,
  screenshotPath: string | undefined,
  maxChars: number,
  fallbackUrl = "",
): ParsedBloodBrowserOutput {
  const safeMaxChars = Math.max(200, Math.min(3800, Math.floor(Number(maxChars) || 2400)));
  const trimmed = String(stdout ?? "").trim();

  // Check if stdout is a v0.1.14 JSON error envelope first.
  if (trimmed.startsWith("{")) {
    try {
      const obj = JSON.parse(trimmed) as Record<string, unknown>;
      if (obj && typeof obj === "object" && !Array.isArray(obj) && obj.error && typeof obj.error === "object") {
        const errObj = obj.error as Record<string, unknown>;
        const code = typeof errObj.code === "string" ? errObj.code : "";
        const mapped = mapBloodBrowserFailCode(code);
        return { ok: false, status: mapped.status, error: mapped.error };
      }
    } catch {
      /* Not JSON; handled below per mode. */
    }
  }

  if (mode === "screenshot") {
    return readVerifiedScreenshotJsonEnvelope(screenshotPath ?? "", fallbackUrl);
  }

  if (mode === "extract_text") {
    if (!trimmed.startsWith("{")) {
      return { ok: false, status: 502, error: "worker_unavailable" };
    }
    let parsed: unknown;
    try {
      parsed = JSON.parse(trimmed);
    } catch {
      return { ok: false, status: 502, error: "worker_unavailable" };
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return { ok: false, status: 502, error: "worker_unavailable" };
    }
    const envObj = parsed as Record<string, unknown>;
    const statusCheck = enforceBloodBrowserHttpStatus(envObj.status);
    if (!statusCheck.ok) {
      return {
        ok: false,
        status: statusCheck.status,
        error: statusCheck.error,
        ...(typeof statusCheck.upstream_status === "number"
          ? { upstream_status: statusCheck.upstream_status }
          : {}),
      };
    }
    if (typeof envObj.content !== "string") {
      return { ok: false, status: 502, error: "worker_unavailable" };
    }
    const fullText = envObj.content;
    const truncated = fullText.length > safeMaxChars;
    return {
      ok: true,
      final_url: validateFinalUrlFromEngine(envObj.url, fallbackUrl),
      title: typeof envObj.title === "string" ? envObj.title : "",
      text: truncated ? fullText.slice(0, safeMaxChars) : fullText,
      truncated,
    };
  }

  if (mode === "extract_links") {
    if (!trimmed.startsWith("{")) {
      return { ok: false, status: 502, error: "worker_unavailable" };
    }
    let parsed: unknown;
    try {
      parsed = JSON.parse(trimmed);
    } catch {
      return { ok: false, status: 502, error: "worker_unavailable" };
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return { ok: false, status: 502, error: "worker_unavailable" };
    }
    const envObj = parsed as Record<string, unknown>;
    const statusCheck = enforceBloodBrowserHttpStatus(envObj.status);
    if (!statusCheck.ok) {
      return {
        ok: false,
        status: statusCheck.status,
        error: statusCheck.error,
        ...(typeof statusCheck.upstream_status === "number"
          ? { upstream_status: statusCheck.upstream_status }
          : {}),
      };
    }
    if (!Array.isArray(envObj.data)) {
      return { ok: false, status: 502, error: "worker_unavailable" };
    }
    const bounded = boundExtractedLinks(envObj.data, safeMaxChars);
    return {
      ok: true,
      final_url: validateFinalUrlFromEngine(envObj.url, fallbackUrl),
      title: typeof envObj.title === "string" ? envObj.title : "",
      links: bounded.links,
      truncated: bounded.truncated,
    };
  }

  return { ok: false, status: 400, error: "mode_not_allowed" };
}

/**
 * Derive a deterministic, safe Podman container name for a single ephemeral job.
 */
export function makeSafePerJobContainerName(jobId: string, nonce?: string): string {
  const safeId = jobId
    .replace(/[^A-Za-z0-9_.-]/g, "-")
    .replace(/^-+/, "")
    .slice(0, 64) || "job";
  const suffix = (nonce ?? randomBytes(4).toString("hex"))
    .replace(/[^A-Za-z0-9]/g, "")
    .slice(0, 12);
  const name = `hubbot-web-job-${safeId}${suffix ? `-${suffix}` : ""}`.slice(0, 120);
  if (!SAFE_CONTAINER_NAME_RE.test(name)) {
    throw new Error("Invalid per-job container name");
  }
  return name;
}

/**
 * Build the exact `podman run` argv for Layer-3 per-job ephemeral browser execution.
 *
 * Security invariants enforced on EVERY job container:
 *   - `--rm` + unique `--name hubbot-web-job-<safeJobId>-<nonce>`
 *   - `--label hubbot.web_worker=1`, `--label hubbot.job_id=<jobId>`,
 *     `--label hubbot.job_session_id=<jobSessionId>`
 *   - `--cidfile <perJobMetaDir>/container.cid` (strictly OUTSIDE `/out` so the
 *     untrusted browser container cannot tamper with its own cidfile!)
 *   - `--network <internalNetwork>` ONLY (zero outbound net, zero host net, zero supervisor access!)
 *   - `--dns=none` + `--add-host=egress-proxy:<egressProxyIp>`
 *   - `--read-only`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`
 *   - `--user 65534:65534`
 *   - `--memory=768m`, `--memory-swap=768m`, `--pids-limit=128`, `--cpus=1`
 *   - `--tmpfs /tmp:rw,noexec,nosuid,size=64m`
 *   - `-v <hostOutDir>:/out:rw,Z` (private ephemeral per-job output dir ONLY)
 *   - ZERO `WORKER_TOKEN`, ZERO Hub secrets in container args or `--env`
 *   - Pinned browser image ONLY (`:latest` rejected fail-closed)
 *   - Exact `blood-browser v0.1.14` CLI args appended after the image
 */
export function buildPodmanPerJobRunArgs(params: {
  containerName: string;
  jobId: string;
  jobSessionId: string;
  cidFilePath: string;
  config: PodmanPerJobRunConfig;
  hostOutDir: string;
  bloodCmd: BloodBrowserV0114CommandSpec;
  targetHostPin?: TargetHostPublicPin;
}): string[] {
  const {
    containerName,
    jobId,
    jobSessionId,
    cidFilePath,
    config,
    hostOutDir,
    bloodCmd,
    targetHostPin,
  } = params;
  if (!SAFE_CONTAINER_NAME_RE.test(containerName)) {
    throw new Error("Unsafe Podman container name");
  }
  if (!SAFE_ID_RE.test(jobId)) {
    throw new Error("Unsafe jobId for Podman container label");
  }
  if (!SAFE_ID_RE.test(jobSessionId)) {
    throw new Error("Unsafe jobSessionId for Podman container label");
  }
  const internalNetwork = String(config.internalNetwork ?? "").trim();
  if (!SAFE_NET_NAME_RE.test(internalNetwork)) {
    throw new Error("PodmanPerJobContainerRunner requires a valid internalNetwork");
  }
  const egressProxyIp = String(config.egressProxyIp ?? "").trim();
  if (!SAFE_IP_RE.test(egressProxyIp)) {
    throw new Error("PodmanPerJobContainerRunner requires a valid egressProxyIp");
  }
  const pinnedImage = String(config.pinnedBrowserImage ?? "").trim();
  if (!pinnedImage || pinnedImage.endsWith(":latest") || /\s/.test(pinnedImage)) {
    throw new Error("PodmanPerJobContainerRunner requires a pinned browser image (no :latest)");
  }
  if (!hostOutDir || /[:,\r\n\0]/.test(hostOutDir)) {
    throw new Error("Unsafe per-job output directory path for Podman bind mount");
  }
  if (!cidFilePath || /[:,\r\n\0]/.test(cidFilePath) || cidFilePath.startsWith("-")) {
    throw new Error("Unsafe per-job cidfile path for Podman");
  }
  const resolvedOutDir = path.resolve(hostOutDir);
  const resolvedCidPath = path.resolve(cidFilePath);
  const relCidToOut = path.relative(resolvedOutDir, resolvedCidPath);
  if (
    relCidToOut === "" ||
    (!relCidToOut.startsWith("..") && !path.isAbsolute(relCidToOut))
  ) {
    throw new Error("Podman cidfile must live outside the container-writable /out bind mount");
  }

  const memoryLimit = (config.memoryLimit ?? "768m").trim() || "768m";
  const pidsLimit = Math.max(16, Math.min(512, Math.floor(config.pidsLimit ?? 128)));
  const cpus = (config.cpus ?? "1").trim() || "1";
  const tmpfsSpec = (config.tmpfsSpec ?? "/tmp:rw,noexec,nosuid,size=64m").trim();
  const containerUser = (config.containerUser ?? "65534:65534").trim() || "65534:65534";

  const args: string[] = [
    "run",
    "--rm",
    "--name",
    containerName,
    "--label",
    PODMAN_WORKER_LABEL,
    "--label",
    `hubbot.job_id=${jobId}`,
    "--label",
    `hubbot.job_session_id=${jobSessionId}`,
    "--cidfile",
    cidFilePath,
    "--network",
    internalNetwork,
    "--dns=none",
    `--add-host=egress-proxy:${egressProxyIp}`,
  ];

  // Optional constrained single-host strictly-public IP pin for target domain ONLY.
  // Allows blood-browser v0.1.14's `.AskTarget` public-IP check (under
  // `--block-private-networks` + `--proxy` + `--dns=none`) to resolve ONLY the
  // requested target hostname to a verified strictly-public IP without opening DNS.
  if (targetHostPin) {
    const pinHost = normalizeSupervisorHost(targetHostPin.host);
    const pinIp = String(targetHostPin.ip ?? "").trim().toLowerCase().replace(/^\[|\]$/g, "");
    if (!isValidConstrainedPinHostname(pinHost)) {
      throw new Error(`Invalid constrained pin hostname: ${pinHost}`);
    }
    if (!isStrictlyPublicIp(pinIp)) {
      throw new Error(`Constrained pin IP is not strictly public: ${pinIp}`);
    }
    // Enforce exact match with the target URL hostname in bloodCmd.args[1].
    const cmdTargetUrl = bloodCmd.args[1] ?? "";
    let cmdHost = "";
    try {
      cmdHost = normalizeSupervisorHost(new URL(cmdTargetUrl).hostname);
    } catch {
      cmdHost = "";
    }
    if (!cmdHost || cmdHost !== pinHost) {
      throw new Error(`Constrained pin host '${pinHost}' does not match target URL host '${cmdHost}'`);
    }
    args.push(`--add-host=${pinHost}:${pinIp}`);
  }

  args.push(
    "--read-only",
    "--cap-drop=ALL",
    "--security-opt=no-new-privileges",
    "--user",
    containerUser,
    `--memory=${memoryLimit}`,
    `--memory-swap=${memoryLimit}`,
    `--pids-limit=${pidsLimit}`,
    `--cpus=${cpus}`,
    "--tmpfs",
    tmpfsSpec,
    "-v",
    `${hostOutDir}:/out:rw,Z`,
  );

  // Under rootless Podman, `screenshot` writes `/out/screenshot.png` into the
  // host `0700` bind mount as container UID/GID 65534:65534. Mapping 65534:65534
  // to the invoking host UID/GID via `--userns=keep-id:uid=65534,gid=65534` lets
  // the container write a host-readable PNG while keeping host dir mode `0700`
  // (never `0777`). Applied ONLY to `screenshot` so `markdown`/`links` avoid
  // keep-id layer chown overhead.
  const isRootlessHost = typeof process.getuid === "function" ? process.getuid() !== 0 : false;
  const useKeepId = bloodCmd.subcommand === "screenshot" && (config.podmanUsernsKeepId ?? isRootlessHost);
  if (useKeepId) {
    const uidGidMatch = /^(\d+):(\d+)$/.exec(containerUser);
    const keepUid = uidGidMatch ? uidGidMatch[1] : "65534";
    const keepGid = uidGidMatch ? uidGidMatch[2] : "65534";
    args.push(`--userns=keep-id:uid=${keepUid},gid=${keepGid}`);
  }

  // Pass ONLY explicit minimal env vars — NEVER WORKER_TOKEN or parent env!
  const allowedContainerEnvKeys = [
    "BLOOD_BROWSER_NO_UPDATE_NOTIFIER",
    "LANG",
    "TZ",
    "HOME",
    "TMPDIR",
    "XDG_CACHE_HOME",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "NO_PROXY",
    "HTTP_PROXY",
    "HTTPS_PROXY",
  ];
  for (const key of allowedContainerEnvKeys) {
    if (Object.prototype.hasOwnProperty.call(bloodCmd.env, key)) {
      args.push("--env", `${key}=${bloodCmd.env[key]}`);
    }
  }

  args.push(pinnedImage, ...bloodCmd.args);
  return args;
}

interface PodmanControlCommandResult {
  code: number | null;
  stdout: string;
  stderr: string;
  timedOut: boolean;
  spawnError: boolean;
}

async function runPodmanControlCommand(
  podmanBin: string,
  args: string[],
  timeoutMs: number,
): Promise<PodmanControlCommandResult> {
  return new Promise((resolve) => {
    let proc: ChildProcess;
    try {
      proc = spawn(podmanBin, args, {
        env: buildMinimalPodmanClientEnv(),
        stdio: ["ignore", "pipe", "pipe"],
      });
    } catch {
      resolve({ code: 127, stdout: "", stderr: "spawn_failed", timedOut: false, spawnError: true });
      return;
    }
    const outChunks: Buffer[] = [];
    const errChunks: Buffer[] = [];
    let outBytes = 0;
    let errBytes = 0;
    let done = false;
    let timedOut = false;
    let spawnError = false;

    const timer = setTimeout(() => {
      if (done) return;
      timedOut = true;
      try {
        proc.kill("SIGKILL");
      } catch {
        /* Best effort. */
      }
    }, Math.max(100, timeoutMs));

    proc.stdout?.on("data", (d: Buffer | string) => {
      const b = Buffer.isBuffer(d) ? d : Buffer.from(d);
      if (outBytes + b.length <= 16_384) {
        outBytes += b.length;
        outChunks.push(b);
      }
    });
    proc.stderr?.on("data", (d: Buffer | string) => {
      const b = Buffer.isBuffer(d) ? d : Buffer.from(d);
      if (errBytes + b.length <= 16_384) {
        errBytes += b.length;
        errChunks.push(b);
      }
    });

    const finish = (code: number | null) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      resolve({
        code,
        stdout: Buffer.concat(outChunks).toString("utf-8"),
        stderr: Buffer.concat(errChunks).toString("utf-8"),
        timedOut,
        spawnError,
      });
    };
    proc.once("error", () => {
      spawnError = true;
      finish(127);
    });
    proc.once("close", (code) => finish(code));
  });
}

function isPodmanDaemonOrRuntimeErrorStderr(stderr: string): boolean {
  const trimmed = String(stderr ?? "").trim();
  if (!trimmed) return false;
  const lower = trimmed.toLowerCase();
  const daemonErrorRe =
    /(permission denied|access denied|eacces|eperm|operation not permitted|cannot connect|unable to connect|connection refused|no such file or directory|socket|daemon|storage|database|boltdb|sqlite|libpod|overlay|fuse|exec|enoent|timed out|timeout|panic|fatal|crun|conmon|rootless|cgroup|systemd|dbus|xdg_runtime_dir|cannot open|i\/o error|read-only file system)/i;
  if (daemonErrorRe.test(lower)) {
    return true;
  }
  // Any other non-empty stderr on `container exists` / `ps` that is not an
  // explicit container-not-found message fails closed as unknown/runtime error.
  const benignNotFoundRe = /^(error:\s*)?(no such container|container\b.*\bnot found)\b/i;
  return !benignNotFoundRe.test(trimmed);
}

function parsePodmanPsQuietOutput(
  stdout: string,
): { ok: true; ids: string[] } | { ok: false } {
  const trimmed = String(stdout ?? "").trim();
  if (!trimmed) return { ok: true, ids: [] };
  const lines = trimmed
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  const ids: string[] = [];
  const seen = new Set<string>();
  for (const line of lines) {
    if (!SAFE_CID_RE.test(line)) {
      return { ok: false };
    }
    if (!seen.has(line)) {
      seen.add(line);
      ids.push(line);
    }
  }
  return { ok: true, ids };
}

function readContainerCidFile(
  cidFilePath: string | undefined,
): { present: boolean; cid?: string; invalid?: boolean } {
  if (!cidFilePath) return { present: false };
  let st: fs.Stats;
  try {
    st = fs.lstatSync(cidFilePath);
  } catch (err: unknown) {
    if ((err as NodeJS.ErrnoException)?.code === "ENOENT") {
      return { present: false };
    }
    return { present: true, invalid: true };
  }
  if (st.isSymbolicLink() || !st.isFile() || st.size > 512) {
    return { present: true, invalid: true };
  }
  try {
    const raw = fs.readFileSync(cidFilePath, "utf-8").trim();
    if (!raw) return { present: false };
    if (!SAFE_CID_RE.test(raw)) {
      return { present: true, invalid: true };
    }
    return { present: true, cid: raw };
  } catch {
    return { present: true, invalid: true };
  }
}

async function checkPodmanContainerExistsSingle(
  podmanBin: string,
  target: string,
  timeoutMs: number,
): Promise<PodmanContainerAbsenceState> {
  if (!SAFE_CID_RE.test(target)) return "unknown";
  const res = await runPodmanControlCommand(
    podmanBin,
    ["container", "exists", target],
    timeoutMs,
  );
  if (res.timedOut || res.spawnError) return "unknown";
  if (res.code === 0) return "exists";
  if (res.code === 1) {
    if (isPodmanDaemonOrRuntimeErrorStderr(res.stderr)) {
      return "unknown";
    }
    return "absent";
  }
  // Exit 125 (Podman daemon/permission/storage error) or any other non-zero
  // MUST NEVER be treated as absent -> fail closed as 'unknown'!
  return "unknown";
}

/**
 * Explicit fail-closed container-absence proof for a single job container.
 *
 * Uses `podman container exists <name>` (plus `<cid>` if provided & different)
 * AND cross-checks `podman ps -aq --filter label=hubbot.job_id=<jobId>`:
 *   - `'exists'`  -> container is still present (exit 0 or non-empty ps list).
 *   - `'absent'`  -> ONLY when `container exists` returns exit `1` without
 *                    daemon/permission/storage/exec stderr (for both name & cid)
 *                    AND `podman ps -aq --filter label=hubbot.job_id=<jobId>`
 *                    exits `0` with empty stdout!
 *   - `'unknown'` -> exit `125`, any other non-zero exit, daemon/storage stderr,
 *                    spawn error, unparseable output, or timeout (MUST quarantine!).
 */
export async function confirmPodmanContainerAbsent(
  podmanBin: string,
  containerName: string,
  jobId: string,
  cid?: string,
  timeoutMs = 1_000,
): Promise<PodmanContainerAbsenceState> {
  if (!SAFE_CONTAINER_NAME_RE.test(containerName) || !SAFE_ID_RE.test(jobId)) {
    return "unknown";
  }
  const stepTimeout = Math.max(100, timeoutMs);

  const nameState = await checkPodmanContainerExistsSingle(podmanBin, containerName, stepTimeout);
  if (nameState !== "absent") {
    return nameState;
  }

  const trimmedCid = typeof cid === "string" ? cid.trim() : "";
  if (trimmedCid && trimmedCid !== containerName) {
    if (!SAFE_CID_RE.test(trimmedCid)) {
      return "unknown";
    }
    const cidState = await checkPodmanContainerExistsSingle(podmanBin, trimmedCid, stepTimeout);
    if (cidState !== "absent") {
      return cidState;
    }
  }

  // Cross-check by unique job label to guarantee zero labeled containers remain!
  const ps = await runPodmanControlCommand(
    podmanBin,
    ["ps", "-aq", "--filter", `label=hubbot.job_id=${jobId}`],
    stepTimeout,
  );
  if (ps.timedOut || ps.spawnError || ps.code !== 0) {
    return "unknown";
  }
  if (isPodmanDaemonOrRuntimeErrorStderr(ps.stderr)) {
    return "unknown";
  }
  const parsed = parsePodmanPsQuietOutput(ps.stdout);
  if (!parsed.ok) {
    return "unknown";
  }
  if (parsed.ids.length > 0) {
    return "exists";
  }
  return "absent";
}

/**
 * Layer-1 Controller Runner that launches each observation job inside a
 * fresh ephemeral Layer-3 rootless Podman container (separate PID, mount,
 * network, and cgroup namespace per job).
 *
 * Enforces:
 *   1. Startup orphan reconciliation (`reconcileOrphanContainersOnStartup`)
 *      listing `podman ps -aq --filter label=hubbot.web_worker=1`, killing &
 *      removing any leftovers from a prior supervisor crash, and failing closed
 *      if the daemon errors or orphans remain.
 *   2. Explicit container-absence proof (`confirmPodmanContainerAbsent`) using
 *      `podman container exists` (exit `1` without daemon error) + `cidfile` +
 *      `podman ps -aq --filter label=hubbot.job_id=<jobId>` (exit `0`, empty).
 *      Exit `125` / daemon / permission / storage / timeout -> `'unknown'` ->
 *      slot MUST be quarantined fail-closed!
 */
export class PodmanPerJobContainerRunner {
  readonly podmanBin: string;
  readonly config: PodmanPerJobRunConfig;
  readonly constrainedHostPins: Record<string, string>;

  constructor(config: PodmanPerJobRunConfig) {
    this.podmanBin = (config.podmanBin ?? process.env.PODMAN_BIN ?? "podman").trim() || "podman";
    // Fail-closed validation of any configured constrained single-host public-IP pins.
    this.constrainedHostPins = validateConstrainedHostPinsMap(config.constrainedHostPins);
    this.config = {
      ...config,
      podmanBin: this.podmanBin,
      constrainedHostPins: this.constrainedHostPins,
    };
    // Fail-closed config validation up front.
    buildPodmanPerJobRunArgs({
      containerName: "hubbot-web-job-preflight",
      jobId: "preflight-job",
      jobSessionId: "preflight-session",
      cidFilePath: "/tmp/preflight-meta/container.cid",
      config: this.config,
      hostOutDir: "/tmp/preflight-out",
      bloodCmd: buildBloodBrowserV0114Command(
        { url: "https://example.com", mode: "extract_text", timeoutMs: 5000 },
        { httpProxy: this.config.httpProxy, httpsProxy: this.config.httpsProxy, homeDir: "/tmp" },
      ),
    });
  }

  /**
   * Resolve an optional constrained single-host public-IP pin for `rawUrl`.
   * Returns `{ host, ip }` ONLY when `hostname` is a valid domain name matching
   * an exact configured pin or returned by `constrainedHostPinResolver` AND the
   * IP passes `isStrictlyPublicIp()`. Fails closed if a resolver yields a
   * private/reserved/non-public IP.
   */
  async resolveTargetHostPin(rawUrl: string): Promise<TargetHostPublicPin | undefined> {
    let parsed: URL;
    try {
      parsed = new URL(rawUrl);
    } catch {
      return undefined;
    }
    const host = normalizeSupervisorHost(parsed.hostname);
    if (!isValidConstrainedPinHostname(host)) {
      return undefined;
    }
    const staticPinIp = this.constrainedHostPins[host];
    if (staticPinIp) {
      return { host, ip: staticPinIp };
    }
    if (this.config.constrainedHostPinResolver) {
      const resolved = await this.config.constrainedHostPinResolver(host);
      if (resolved === null || resolved === undefined) {
        return undefined;
      }
      const cleanIp = String(resolved).trim().toLowerCase().replace(/^\[|\]$/g, "");
      if (!cleanIp) {
        return undefined;
      }
      if (!isStrictlyPublicIp(cleanIp)) {
        throw {
          status: 422,
          code: "private_address_blocked",
          message: "Constrained target host pin IP is not strictly public",
        };
      }
      return { host, ip: cleanIp };
    }
    return undefined;
  }

  async confirmPodmanContainerAbsent(
    containerName: string,
    jobId: string,
    cid?: string,
    timeoutMs = 1_000,
  ): Promise<PodmanContainerAbsenceState> {
    return confirmPodmanContainerAbsent(this.podmanBin, containerName, jobId, cid, timeoutMs);
  }

  async forceKillAndRemoveTargets(
    containerName: string,
    jobId: string,
    cid: string | undefined,
    stepTimeoutMs: number,
  ): Promise<void> {
    const targets: string[] = [];
    const seen = new Set<string>();
    const addTarget = (t: string | undefined) => {
      const trimmed = typeof t === "string" ? t.trim() : "";
      if (trimmed && SAFE_CID_RE.test(trimmed) && !seen.has(trimmed)) {
        seen.add(trimmed);
        targets.push(trimmed);
      }
    };
    addTarget(containerName);
    addTarget(cid);

    // Also discover any container labeled with this jobId (e.g. late creation or CID-only match).
    const ps = await runPodmanControlCommand(
      this.podmanBin,
      ["ps", "-aq", "--filter", `label=hubbot.job_id=${jobId}`],
      stepTimeoutMs,
    );
    if (!ps.timedOut && !ps.spawnError && ps.code === 0) {
      const parsed = parsePodmanPsQuietOutput(ps.stdout);
      if (parsed.ok) {
        for (const id of parsed.ids) {
          addTarget(id);
        }
      }
    }

    for (const target of targets) {
      await runPodmanControlCommand(
        this.podmanBin,
        ["kill", "--signal", "SIGKILL", target],
        stepTimeoutMs,
      );
      await runPodmanControlCommand(
        this.podmanBin,
        ["rm", "-f", target],
        stepTimeoutMs,
      );
    }
  }

  async ensureContainerAbsent(
    containerName: string,
    jobId: string,
    opts: {
      cidFilePath?: string;
      graceMs: number;
      forceKillFirst: boolean;
    },
  ): Promise<PodmanContainerAbsenceState> {
    const deadline = Date.now() + Math.max(250, opts.graceMs);
    const stepTimeout = Math.max(200, Math.min(1_000, Math.floor(opts.graceMs / 2)));

    if (!opts.forceKillFirst) {
      const cidInfo = readContainerCidFile(opts.cidFilePath);
      if (!cidInfo.invalid) {
        const initial = await this.confirmPodmanContainerAbsent(
          containerName,
          jobId,
          cidInfo.cid,
          Math.min(stepTimeout, Math.max(100, deadline - Date.now())),
        );
        if (initial === "absent") {
          return "absent";
        }
      }
    }

    let lastState: PodmanContainerAbsenceState = "unknown";
    while (true) {
      const cidBeforeKill = readContainerCidFile(opts.cidFilePath);
      const killTimeout = Math.min(stepTimeout, Math.max(100, deadline - Date.now()));
      await this.forceKillAndRemoveTargets(
        containerName,
        jobId,
        cidBeforeKill.cid,
        killTimeout,
      );

      const cidAfterKill = readContainerCidFile(opts.cidFilePath);
      if (cidAfterKill.invalid) {
        lastState = "unknown";
      } else {
        lastState = await this.confirmPodmanContainerAbsent(
          containerName,
          jobId,
          cidAfterKill.cid,
          Math.min(stepTimeout, Math.max(100, deadline - Date.now())),
        );
      }
      if (lastState === "absent") {
        return "absent";
      }
      if (Date.now() >= deadline) {
        return lastState;
      }
      await new Promise((r) => setTimeout(r, 40));
    }
  }

  async killAndVerifyContainerAbsent(
    containerName: string,
    jobId: string,
    graceMs: number,
    cidFilePath?: string,
  ): Promise<boolean> {
    const state = await this.ensureContainerAbsent(containerName, jobId, {
      cidFilePath,
      graceMs,
      forceKillFirst: true,
    });
    return state === "absent";
  }

  async reconcileOrphanContainersOnStartup(
    graceMs = DEFAULT_CANCEL_GRACE_MS,
  ): Promise<StartupOrphanReconcileResult> {
    const budgetMs = Math.max(1_000, graceMs);
    const deadline = Date.now() + budgetMs;
    const stepTimeout = Math.max(300, Math.min(1_500, Math.floor(budgetMs / 2)));

    const initialList = await runPodmanControlCommand(
      this.podmanBin,
      ["ps", "-aq", "--filter", `label=${PODMAN_WORKER_LABEL}`],
      stepTimeout,
    );
    if (
      initialList.timedOut ||
      initialList.spawnError ||
      initialList.code !== 0 ||
      isPodmanDaemonOrRuntimeErrorStderr(initialList.stderr)
    ) {
      return {
        ok: false,
        foundContainerIds: [],
        removedContainerIds: [],
        remainingContainerIds: [],
        error: "startup_reconcile_daemon_error",
      };
    }
    const parsedInitial = parsePodmanPsQuietOutput(initialList.stdout);
    if (!parsedInitial.ok) {
      return {
        ok: false,
        foundContainerIds: [],
        removedContainerIds: [],
        remainingContainerIds: [],
        error: "startup_reconcile_parse_error",
      };
    }

    const foundContainerIds = parsedInitial.ids;
    if (foundContainerIds.length === 0) {
      return {
        ok: true,
        foundContainerIds: [],
        removedContainerIds: [],
        remainingContainerIds: [],
      };
    }

    let targetsToKill = [...foundContainerIds];
    while (true) {
      for (const cid of targetsToKill) {
        await runPodmanControlCommand(
          this.podmanBin,
          ["kill", "--signal", "SIGKILL", cid],
          Math.min(stepTimeout, Math.max(100, deadline - Date.now())),
        );
        await runPodmanControlCommand(
          this.podmanBin,
          ["rm", "-f", cid],
          Math.min(stepTimeout, Math.max(100, deadline - Date.now())),
        );
      }

      const verifyList = await runPodmanControlCommand(
        this.podmanBin,
        ["ps", "-aq", "--filter", `label=${PODMAN_WORKER_LABEL}`],
        Math.min(stepTimeout, Math.max(100, deadline - Date.now())),
      );
      let daemonFailed =
        verifyList.timedOut ||
        verifyList.spawnError ||
        verifyList.code !== 0 ||
        isPodmanDaemonOrRuntimeErrorStderr(verifyList.stderr);
      const parsedVerify = daemonFailed
        ? { ok: false as const }
        : parsePodmanPsQuietOutput(verifyList.stdout);
      if (!parsedVerify.ok) {
        daemonFailed = true;
      }

      const remaining = new Set<string>(parsedVerify.ok ? parsedVerify.ids : foundContainerIds);
      if (!daemonFailed && remaining.size === 0) {
        // Also explicitly verify every discovered orphan CID via `container exists`!
        for (const cid of foundContainerIds) {
          const st = await checkPodmanContainerExistsSingle(
            this.podmanBin,
            cid,
            Math.min(stepTimeout, Math.max(100, deadline - Date.now())),
          );
          if (st === "exists") {
            remaining.add(cid);
          } else if (st === "unknown") {
            daemonFailed = true;
            remaining.add(cid);
          }
        }
      }

      if (!daemonFailed && remaining.size === 0) {
        return {
          ok: true,
          foundContainerIds,
          removedContainerIds: [...foundContainerIds],
          remainingContainerIds: [],
        };
      }

      if (Date.now() >= deadline) {
        const remainingList = Array.from(remaining);
        return {
          ok: false,
          foundContainerIds,
          removedContainerIds: foundContainerIds.filter((id) => !remaining.has(id)),
          remainingContainerIds: remainingList,
          error: daemonFailed
            ? "startup_reconcile_daemon_error"
            : "startup_reconcile_orphans_remain",
        };
      }

      targetsToKill = Array.from(remaining);
      await new Promise((r) => setTimeout(r, 40));
    }
  }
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
    return true;
  }
}

function isSinglePidAlive(pid: number): boolean {
  if (!Number.isInteger(pid) || pid <= 0) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch (err: unknown) {
    const code = (err as NodeJS.ErrnoException)?.code;
    if (code === "ESRCH") return false;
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
    try {
      process.kill(pid, "SIGKILL");
    } catch {
      /* Direct child may already have exited. */
    }
  }
  try {
    child.kill("SIGKILL");
  } catch {
    /* Already exited. */
  }
}

/**
 * Wait for BOTH full stdio `close` (catches `setsid()`-escaped descendants that
 * still hold inherited pipe FDs open!) AND zero remaining processes in `-pid`
 * and `pid`.
 *
 * SECURITY NOTE: Even stdio-close observation is NOT a complete OS security
 * boundary against a hostile child that calls `setsid()` and closes all FDs
 * (daemonization). That is why `PodmanPerJobContainerRunner` (separate PID
 * namespace + cgroup v2 termination + explicit `podman container exists` &
 * `label=hubbot.job_id` absence verification) is MANDATORY for real
 * isolated-VM execution, and `synthetic-test-only` subprocess mode is strictly
 * a local contract harness!
 */
async function waitForSubprocessFullClose(
  closePromise: Promise<void>,
  pid: number,
  graceMs: number,
): Promise<boolean> {
  const deadline = Date.now() + Math.max(50, graceMs);
  const closed = await Promise.race<boolean>([
    closePromise.then(() => true),
    new Promise<boolean>((resolve) => setTimeout(() => resolve(false), Math.max(50, graceMs))),
  ]);
  if (!closed) return false;
  while (Date.now() < deadline) {
    if (!isProcessGroupAlive(pid) && !isSinglePidAlive(pid)) return true;
    try {
      process.kill(-pid, "SIGKILL");
    } catch {
      /* Best effort. */
    }
    try {
      process.kill(pid, "SIGKILL");
    } catch {
      /* Best effort. */
    }
    await new Promise((r) => setTimeout(r, 25));
  }
  return !isProcessGroupAlive(pid) && !isSinglePidAlive(pid);
}

function disposeSessionDir(sessionDir: string): void {
  try {
    fs.rmSync(sessionDir, { recursive: true, force: true });
  } catch {
    /* Best effort cleanup. */
  }
}

const STRICT_PIN_DOMAIN_RE =
  /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/;

function normalizeSupervisorHost(rawHost: string): string {
  return String(rawHost ?? "")
    .trim()
    .toLowerCase()
    .replace(/^\[|\]$/g, "")
    .replace(/\.+$/, "");
}

function parseStrictIpv4OctetsSupervisor(ip: string): [number, number, number, number] | null {
  const match = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(ip);
  if (!match) return null;
  const parts = [match[1], match[2], match[3], match[4]];
  if (parts.some((p) => p.length > 1 && p.startsWith("0"))) return null;
  const octets = parts.map((p) => Number(p)) as [number, number, number, number];
  if (octets.some((n) => !Number.isInteger(n) || n < 0 || n > 255)) return null;
  return octets;
}

function parseIpv6WordsSupervisor(raw: string, allowZoneId = false): number[] | null {
  let ip = String(raw ?? "").trim().toLowerCase().replace(/^\[|\]$/g, "");
  if (!ip) return null;
  const zoneIndex = ip.indexOf("%");
  if (zoneIndex >= 0) {
    if (!allowZoneId) return null;
    ip = ip.slice(0, zoneIndex);
  }
  if (!ip.includes(":")) return null;
  const doubleColonCount = ip.split("::").length - 1;
  if (doubleColonCount > 1) return null;
  const parts = ip.split("::");
  const head = parts[0] ? parts[0].split(":") : [];
  const tail = parts.length === 2 && parts[1] ? parts[1].split(":") : [];

  const expandLastIpv4 = (tokens: string[]): string[] | null => {
    if (!tokens.length) return tokens;
    const last = tokens[tokens.length - 1];
    if (!last.includes(".")) return tokens;
    const octets = parseStrictIpv4OctetsSupervisor(last);
    if (!octets) return null;
    const hi = ((octets[0] << 8) | octets[1]).toString(16);
    const lo = ((octets[2] << 8) | octets[3]).toString(16);
    return [...tokens.slice(0, -1), hi, lo];
  };

  let headTokens: string[];
  let tailTokens: string[];
  if (parts.length === 2) {
    const expandedTail = expandLastIpv4(tail);
    if (!expandedTail) return null;
    headTokens = head;
    tailTokens = expandedTail;
  } else {
    const expandedHead = expandLastIpv4(head);
    if (!expandedHead) return null;
    headTokens = expandedHead;
    tailTokens = [];
  }

  const parseWord = (token: string): number | null => {
    if (!/^[0-9a-f]{1,4}$/.test(token)) return null;
    return parseInt(token, 16);
  };
  const headWords: number[] = [];
  for (const token of headTokens) {
    const word = parseWord(token);
    if (word === null) return null;
    headWords.push(word);
  }
  const tailWords: number[] = [];
  for (const token of tailTokens) {
    const word = parseWord(token);
    if (word === null) return null;
    tailWords.push(word);
  }

  if (parts.length === 1) {
    return headWords.length === 8 ? headWords : null;
  }
  if (headWords.length + tailWords.length > 7) return null;
  const missing = 8 - headWords.length - tailWords.length;
  return [...headWords, ...new Array<number>(missing).fill(0), ...tailWords];
}

function isBlockedIpv4OctetsSupervisor(octets: [number, number, number, number]): boolean {
  const [a, b, c, d] = octets;
  if (a === 0) return true; // 0.0.0.0/8
  if (a === 10) return true; // 10.0.0.0/8 (RFC1918 / Podman bridges)
  if (a === 100 && b >= 64 && b <= 127) return true; // 100.64.0.0/10 (CGNAT / Tailscale / Alibaba IMDS)
  if (a === 127) return true; // 127.0.0.0/8 (Loopback)
  if (a === 168 && b === 63 && c === 129 && d === 16) return true; // 168.63.129.16/32 (Azure wire server)
  if (a === 169 && b === 254) return true; // 169.254.0.0/16 (IMDS / Link-Local)
  if (a === 172 && b >= 16 && b <= 31) return true; // 172.16.0.0/12 (RFC1918)
  if (a === 192 && b === 0 && c === 0) return true; // 192.0.0.0/24 (OCI metadata / IETF)
  if (a === 192 && b === 0 && c === 2) return true; // 192.0.2.0/24 (TEST-NET-1)
  if (a === 192 && b === 88 && c === 99) return true; // 192.88.99.0/24 (6to4 relay)
  if (a === 192 && b === 168) return true; // 192.168.0.0/16 (RFC1918)
  if (a === 198 && (b === 18 || b === 19)) return true; // 198.18.0.0/15 (Benchmarking)
  if (a === 198 && b === 51 && c === 100) return true; // 198.51.100.0/24 (TEST-NET-2)
  if (a === 203 && b === 0 && c === 113) return true; // 203.0.113.0/24 (TEST-NET-3)
  if (a >= 224) return true; // 224.0.0.0/4 multicast + 240.0.0.0/4 reserved/broadcast
  return false;
}

function isBlockedIpv6WordsSupervisor(words: number[]): boolean {
  // Unwrap IPv4-mapped IPv6 (`::ffff:a.b.c.d` / `::ffff:7f00:1`) -> check IPv4 blocklist.
  if (
    words[0] === 0 &&
    words[1] === 0 &&
    words[2] === 0 &&
    words[3] === 0 &&
    words[4] === 0 &&
    words[5] === 0xffff
  ) {
    const octets: [number, number, number, number] = [
      (words[6] >> 8) & 0xff,
      words[6] & 0xff,
      (words[7] >> 8) & 0xff,
      words[7] & 0xff,
    ];
    return isBlockedIpv4OctetsSupervisor(octets);
  }
  // Deprecated IPv4-compatible IPv6 (`::/96`, includes `::` and `::1`) -> always block.
  if (
    words[0] === 0 &&
    words[1] === 0 &&
    words[2] === 0 &&
    words[3] === 0 &&
    words[4] === 0 &&
    words[5] === 0
  ) {
    return true;
  }
  // NAT64 well-known prefix (`64:ff9b::/96`) -> always block.
  if (
    words[0] === 0x0064 &&
    words[1] === 0xff9b &&
    words[2] === 0 &&
    words[3] === 0 &&
    words[4] === 0 &&
    words[5] === 0
  ) {
    return true;
  }
  // Permit ONLY global unicast 2000::/3 (blocks ::, ::1, fc00::/7, fe80::/10, ff00::/8, etc.).
  if ((words[0] & 0xe000) !== 0x2000) return true;
  if (words[0] === 0x2001 && (words[1] & 0xfe00) === 0x0000) return true; // 2001::/23
  if (words[0] === 0x2001 && words[1] === 0x0db8) return true; // 2001:db8::/32
  if (words[0] === 0x2002) return true; // 2002::/16 (6to4)
  if (words[0] === 0x3fff && (words[1] & 0xf000) === 0x0000) return true; // 3fff::/20
  return false;
}

function looksLikeNumericOrIpLiteralSupervisor(host: string): boolean {
  if (!host) return false;
  if (host.includes(":")) return true;
  if (/^[\d.]+$/.test(host)) return true;
  if (/^(?:0x[0-9a-f]+|0[0-7]+|\d+)$/i.test(host)) return true;
  if (host.split(".").every((part) => /^(?:0x[0-9a-f]+|\d+)$/i.test(part))) return true;
  return false;
}

/**
 * Returns `true` ONLY if `rawIp` is a canonical strict IPv4 or IPv6 literal
 * outside EVERY private, loopback, link-local, IMDS, CGNAT, RFC1918, TEST-NET,
 * benchmarking, Azure wire-server, multicast, ULA, IPv4-mapped, and reserved range
 * (matching `blood-browser v0.1.14` `pkg/net/policy.blood` `V4_BLOCKS` & `is_public_v6`).
 */
export function isStrictlyPublicIp(rawIp: string): boolean {
  const cleaned = String(rawIp ?? "").trim().toLowerCase().replace(/^\[|\]$/g, "");
  if (!cleaned || /\s/.test(cleaned) || cleaned.includes("%")) return false;
  if (cleaned.includes(":")) {
    const words = parseIpv6WordsSupervisor(cleaned, false);
    if (!words) return false;
    return !isBlockedIpv6WordsSupervisor(words);
  }
  const octets = parseStrictIpv4OctetsSupervisor(cleaned);
  if (!octets) return false;
  return !isBlockedIpv4OctetsSupervisor(octets);
}

/**
 * Fail-closed literal private/loopback/link-local/IMDS/RFC1918/CGNAT/ULA/reserved
 * IP and local/internal hostname check enforced BEFORE spawning any container.
 */
export function isBlockedSupervisorLiteralHost(rawHost: string): boolean {
  const host = normalizeSupervisorHost(rawHost);
  if (!host) return true;
  if (
    host === "localhost" ||
    host.endsWith(".localhost") ||
    host.endsWith(".local") ||
    host.endsWith(".internal") ||
    host.endsWith(".home.arpa")
  ) {
    return true;
  }
  if (!looksLikeNumericOrIpLiteralSupervisor(host)) {
    return false;
  }
  return !isStrictlyPublicIp(host);
}

export function isValidConstrainedPinHostname(rawHost: string): boolean {
  const host = normalizeSupervisorHost(rawHost);
  if (!host || host.length > 253) return false;
  if (host === "egress-proxy") return false;
  if (isBlockedSupervisorLiteralHost(host)) return false;
  if (looksLikeNumericOrIpLiteralSupervisor(host)) return false;
  return STRICT_PIN_DOMAIN_RE.test(host);
}

export function validateConstrainedHostPinsMap(
  pins?: Record<string, string>,
): Record<string, string> {
  const validated: Record<string, string> = {};
  if (!pins) return validated;
  for (const [rawHost, rawIp] of Object.entries(pins)) {
    const host = normalizeSupervisorHost(rawHost);
    const ip = String(rawIp ?? "").trim().toLowerCase().replace(/^\[|\]$/g, "");
    if (!isValidConstrainedPinHostname(host)) {
      throw new Error(`Invalid constrained host pin domain '${rawHost}'`);
    }
    if (!isStrictlyPublicIp(ip)) {
      throw new Error(`Constrained host pin for '${host}' rejected non-public IP '${rawIp}'`);
    }
    validated[host] = ip;
  }
  return validated;
}

/**
 * Parse `HUBBOT_WEB_CONSTRAINED_HOST_PIN` (`host=public_ip[,host2=public_ip2]`).
 * Fails closed (throws) on any malformed entry, IP-literal key, local/internal
 * host, `egress-proxy`, or private/IMDS/TEST-NET/reserved IP!
 */
export function parseConstrainedHostPinsEnv(raw: string | undefined): Record<string, string> {
  const trimmed = String(raw ?? "").trim();
  if (!trimmed) return {};
  const map: Record<string, string> = {};
  for (const entry of trimmed.split(",")) {
    const pair = entry.trim();
    if (!pair) continue;
    const eqIdx = pair.indexOf("=");
    if (eqIdx <= 0 || eqIdx !== pair.lastIndexOf("=")) {
      throw new Error(`Malformed HUBBOT_WEB_CONSTRAINED_HOST_PIN entry '${pair}'`);
    }
    const host = pair.slice(0, eqIdx).trim();
    const ip = pair.slice(eqIdx + 1).trim();
    map[host] = ip;
  }
  return validateConstrainedHostPinsMap(map);
}

function validateObserveRequest(
  body: Record<string, unknown>,
  maxLifetimeMs: number,
): ValidatedObserveRequest {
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
  if (isBlockedSupervisorLiteralHost(parsedUrl.hostname)) {
    throw {
      status: 422,
      code: "private_address_blocked",
      message: "Private/loopback/reserved host blocked",
    };
  }

  const mode = typeof body.mode === "string" ? body.mode.trim() : "";
  if (!SUPERVISOR_ALLOWED_MODES.includes(mode as SupervisorObserveMode)) {
    throw { status: 400, code: "mode_not_allowed", message: "Unsupported observe mode" };
  }

  const rawMaxChars = body.max_chars === undefined ? 2400 : body.max_chars;
  if (
    typeof rawMaxChars !== "number" ||
    !Number.isInteger(rawMaxChars) ||
    rawMaxChars < 200 ||
    rawMaxChars > 3800
  ) {
    throw {
      status: 400,
      code: "invalid_request",
      message: "max_chars must be an integer in 200..3800",
    };
  }

  const rawTimeoutMs =
    body.timeout_ms === undefined ? Math.min(15_000, maxLifetimeMs) : body.timeout_ms;
  if (
    typeof rawTimeoutMs !== "number" ||
    !Number.isInteger(rawTimeoutMs) ||
    rawTimeoutMs < 1_000 ||
    rawTimeoutMs > 60_000
  ) {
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

function resolveEngineDriver(raw?: string): WorkerEngineDriver {
  const normalized = String(raw ?? "").trim();
  if (!normalized || normalized === "podman-blood-browser-v0.1.14") {
    return "podman-blood-browser-v0.1.14";
  }
  if (normalized === "blood-browser-v0.1.14") {
    return "blood-browser-v0.1.14";
  }
  if (normalized === "synthetic-test-only") {
    return "synthetic-test-only";
  }
  throw new Error(
    `Unsupported WEB_WORKER_ENGINE_DRIVER '${normalized}' (allowed: podman-blood-browser-v0.1.14, blood-browser-v0.1.14, synthetic-test-only)`,
  );
}

/**
 * Create and start the isolated web browser worker supervisor (Layer 1 controller).
 */
export async function createWorkerSupervisorServer(
  opts: WorkerSupervisorOptions,
): Promise<WorkerSupervisorHandle> {
  const workerToken = String(opts.workerToken ?? "").trim();
  if (!workerToken) {
    throw new Error(
      "WORKER_TOKEN is required (fail-closed: refusing to start unauthenticated worker supervisor)",
    );
  }

  const engineDriver = resolveEngineDriver(opts.engineDriver);
  const isSyntheticTestOnly = engineDriver === "synthetic-test-only";
  const listenHost = (opts.listenHost ?? "127.0.0.1").trim();
  const listenPort = opts.listenPort ?? 0;
  const engineBin = (opts.engineBin ?? "/opt/blood-browser/blood-browser").trim();
  const engineArgs = Array.isArray(opts.engineArgs) ? [...opts.engineArgs] : [];
  const engineName =
    (opts.engineName ?? (isSyntheticTestOnly ? "synthetic-test-only" : "blood-browser-v0.1.14")).trim() ||
    "blood-browser-v0.1.14";
  const httpProxy = (opts.httpProxy ?? "").trim() || undefined;
  const httpsProxy = (opts.httpsProxy ?? "").trim() || undefined;
  const defaultMaxConcurrent =
    engineDriver === "podman-blood-browser-v0.1.14"
      ? DEFAULT_PODMAN_MAX_CONCURRENT_JOBS
      : DEFAULT_MAX_CONCURRENT_JOBS;
  const maxConcurrentJobs = Math.max(
    1,
    Math.floor(opts.maxConcurrentJobs ?? defaultMaxConcurrent),
  );
  const maxLifetimeMs = Math.max(1_000, Math.floor(opts.maxLifetimeMs ?? DEFAULT_MAX_LIFETIME_MS));
  const maxOutputBytes = Math.max(1024, Math.floor(opts.maxOutputBytes ?? DEFAULT_MAX_OUTPUT_BYTES));
  const cancelGraceMs = Math.max(100, Math.floor(opts.cancelGraceMs ?? DEFAULT_CANCEL_GRACE_MS));
  const sessionRootDir = opts.sessionRootDir ? path.resolve(opts.sessionRootDir) : os.tmpdir();
  const childPathEnv = opts.childPathEnv;

  let podmanRunner: PodmanPerJobContainerRunner | null = null;
  if (engineDriver === "podman-blood-browser-v0.1.14") {
    const podmanCfg: PodmanPerJobRunConfig = {
      podmanBin: opts.podman?.podmanBin ?? process.env.PODMAN_BIN ?? "podman",
      pinnedBrowserImage:
        opts.podman?.pinnedBrowserImage ??
        process.env.HUBBOT_WEB_BROWSER_IMAGE ??
        "localhost/openhubbot-web-browser:v0.1.14",
      internalNetwork:
        opts.podman?.internalNetwork ??
        process.env.HUBBOT_WEB_WORKER_INTERNAL_NET ??
        "hubbot-web-internal",
      egressProxyIp:
        opts.podman?.egressProxyIp ??
        process.env.HUBBOT_WEB_EGRESS_PROXY_IP ??
        "",
      httpProxy: opts.podman?.httpProxy ?? httpProxy,
      httpsProxy: opts.podman?.httpsProxy ?? httpsProxy,
      memoryLimit: opts.podman?.memoryLimit ?? "768m",
      pidsLimit: opts.podman?.pidsLimit ?? 128,
      cpus: opts.podman?.cpus ?? "1",
      tmpfsSpec: opts.podman?.tmpfsSpec ?? "/tmp:rw,noexec,nosuid,size=64m",
      containerUser: opts.podman?.containerUser ?? "65534:65534",
      podmanUsernsKeepId: opts.podman?.podmanUsernsKeepId,
      constrainedHostPins:
        opts.podman?.constrainedHostPins !== undefined
          ? opts.podman.constrainedHostPins
          : parseConstrainedHostPinsEnv(process.env.HUBBOT_WEB_CONSTRAINED_HOST_PIN),
      constrainedHostPinResolver: opts.podman?.constrainedHostPinResolver,
    };
    podmanRunner = new PodmanPerJobContainerRunner(podmanCfg);
  }

  const activeJobs = new Map<string, RunningJobHandle>();
  const quarantinedJobs = new Map<string, QuarantinedJobEntry>();
  const history = new Map<string, CompletedJobRecord>();
  let startupQuarantined = false;
  let startupQuarantineError: string | null = null;
  let startupReconciledOrphans = 0;

  const emitAudit = (
    ev: Omit<
      SupervisorAuditEvent,
      "ts" | "driver" | "synthetic_test_only" | "active_jobs" | "quarantined_jobs"
    >,
  ) => {
    try {
      opts.onAudit?.({
        ts: new Date().toISOString(),
        driver: engineDriver,
        synthetic_test_only: isSyntheticTestOnly,
        ...ev,
        active_jobs: activeJobs.size,
        quarantined_jobs: quarantinedJobs.size,
      });
    } catch {
      /* Never break supervisor on audit hook error. */
    }
  };

  // Startup orphan reconciliation: reap any leftover `hubbot.web_worker=1`
  // containers from a prior supervisor crash before serving traffic. If the
  // Podman daemon errors or orphans cannot be removed, fail closed into
  // startup quarantine (refuse new jobs & report unhealthy /health).
  if (podmanRunner) {
    const reconcile = await podmanRunner.reconcileOrphanContainersOnStartup(cancelGraceMs);
    if (reconcile.ok) {
      startupReconciledOrphans = reconcile.removedContainerIds.length;
      emitAudit({
        event: "startup_orphan_reconcile_ok",
        status: 200,
        ok: true,
      });
    } else {
      startupQuarantined = true;
      startupQuarantineError = reconcile.error ?? "startup_reconcile_failed";
      emitAudit({
        event: "startup_orphan_reconcile_quarantined",
        status: 503,
        ok: false,
        error: startupQuarantineError,
      });
    }
  }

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

  function buildSuccessResponseBody(
    params: ValidatedObserveRequest,
    parsed: {
      final_url: string;
      title: string;
      text?: string;
      links?: ParsedBloodBrowserLink[];
      screenshot_base64?: string;
      observed_at?: string;
      engine?: string;
    },
  ): Record<string, unknown> {
    const observedAt =
      typeof parsed.observed_at === "string" && Number.isFinite(Date.parse(parsed.observed_at))
        ? new Date(Date.parse(parsed.observed_at)).toISOString()
        : new Date().toISOString();
    const engine =
      typeof parsed.engine === "string" && parsed.engine.trim()
        ? parsed.engine.trim().slice(0, 64)
        : engineName;
    const responseBody: Record<string, unknown> = {
      ok: true,
      job_id: params.jobId,
      job_session_id: params.jobSessionId,
      status: "ok",
      final_url: validateFinalUrlFromEngine(parsed.final_url, params.url),
      observed_at: observedAt,
      engine,
      title: typeof parsed.title === "string" ? parsed.title : "",
    };
    if (params.mode === "extract_text") {
      responseBody.text = typeof parsed.text === "string" ? parsed.text : "";
    } else if (params.mode === "extract_links") {
      responseBody.links = Array.isArray(parsed.links) ? parsed.links : [];
    } else if (params.mode === "screenshot") {
      responseBody.screenshot_base64 =
        typeof parsed.screenshot_base64 === "string" ? parsed.screenshot_base64 : "";
    }
    return responseBody;
  }

  function spawnJob(
    params: ValidatedObserveRequest,
    targetHostPin?: TargetHostPublicPin,
  ): RunningJobHandle {
    const startedAtMs = Date.now();
    const urlLog = summarizeUrlForSupervisorLog(params.url);
    fs.mkdirSync(sessionRootDir, { recursive: true, mode: 0o700 });
    const sessionDir = fs.mkdtempSync(path.join(sessionRootDir, "hubbot-job-"));
    fs.chmodSync(sessionDir, 0o700);
    const outDir = path.join(sessionDir, "out");
    fs.mkdirSync(outDir, { recursive: true, mode: 0o700 });
    fs.chmodSync(outDir, 0o700);
    // Keep per-job metadata (including container.cid) strictly OUTSIDE /out so
    // the untrusted browser container can NEVER see or tamper with its cidfile!
    const metaDir = path.join(sessionDir, "meta");
    fs.mkdirSync(metaDir, { recursive: true, mode: 0o700 });
    const cidFilePath = path.join(metaDir, "container.cid");

    const hostScreenshotPath = path.join(outDir, "screenshot.json");
    const isPodmanMode = engineDriver === "podman-blood-browser-v0.1.14" && Boolean(podmanRunner);
    const containerName = isPodmanMode ? makeSafePerJobContainerName(params.jobId) : undefined;

    let child: ChildProcess | null = null;
    let pid = 0;

    // Track `close` (all stdio FDs closed!) rather than merely `exit` so a
    // `setsid()`-escaped descendant holding stdio open prevents false clean teardown.
    let closeObserved = false;
    let resolveClose!: () => void;
    const closePromise = new Promise<void>((resolve) => {
      resolveClose = resolve;
    });
    const markClosed = () => {
      if (!closeObserved) {
        closeObserved = true;
        resolveClose();
      }
    };

    let oversized = false;
    let timedOut = false;
    let cancelRequested = false;
    let shutdownRequested = false;
    let settled = false;
    let closeHandlerStarted = false;
    let killPromise: Promise<boolean> | null = null;
    let teardownConfirmed = false;

    const stdoutChunks: Buffer[] = [];
    const stderrChunks: Buffer[] = [];
    let stdoutBytes = 0;
    let stderrBytes = 0;
    let exitCode: number | null = null;
    let spawnError: Error | null = null;

    let resolveOutcome!: (outcome: ObserveHttpOutcome) => void;
    const resultPromise = new Promise<ObserveHttpOutcome>((resolve) => {
      resolveOutcome = resolve;
    });

    const verifyTerminated = async (): Promise<boolean> => {
      if (podmanRunner && containerName) {
        if (child) {
          killProcessGroupSigkill(child, pid);
        }
        const clientClosed = child
          ? await waitForSubprocessFullClose(
              closePromise,
              pid,
              Math.min(cancelGraceMs, 500),
            )
          : true;
        const absence = await podmanRunner.ensureContainerAbsent(containerName, params.jobId, {
          cidFilePath,
          graceMs: cancelGraceMs,
          forceKillFirst: true,
        });
        return clientClosed && absence === "absent";
      }
      if (child) {
        killProcessGroupSigkill(child, pid);
      }
      return closeObserved && !isProcessGroupAlive(pid) && !isSinglePidAlive(pid);
    };

    const killTrigger = (
      reason: "cancel" | "timeout" | "oversized" | "shutdown",
    ): Promise<boolean> => {
      if (reason === "cancel") cancelRequested = true;
      if (reason === "timeout") timedOut = true;
      if (reason === "oversized") oversized = true;
      if (reason === "shutdown") shutdownRequested = true;
      if (!killPromise) {
        killPromise = (async () => {
          let confirmed = false;
          if (podmanRunner && containerName) {
            const deadline = Date.now() + Math.max(200, cancelGraceMs);
            // 1. Kill any already-created container by name / cid / job_id label.
            const cidBefore = readContainerCidFile(cidFilePath);
            await podmanRunner.forceKillAndRemoveTargets(
              containerName,
              params.jobId,
              cidBefore.cid,
              Math.min(500, Math.max(150, Math.floor(cancelGraceMs / 3))),
            );
            // 2. Kill the `podman run` client process and wait for full stdio close
            //    so it cannot create any new container after this point.
            if (child) {
              killProcessGroupSigkill(child, pid);
            }
            const clientClosed = child
              ? await waitForSubprocessFullClose(
                  closePromise,
                  pid,
                  Math.min(cancelGraceMs, 600),
                )
              : true;
            // 3. Re-read cidfile and explicitly prove absence via
            //    `podman container exists` + `ps -aq --filter label=hubbot.job_id=...`,
            //    killing/removing any late-created container if discovered!
            const remainingGrace = Math.max(150, deadline - Date.now());
            const absence = await podmanRunner.ensureContainerAbsent(containerName, params.jobId, {
              cidFilePath,
              graceMs: remainingGrace,
              forceKillFirst: false,
            });
            confirmed = clientClosed && absence === "absent";
          } else {
            if (child) {
              killProcessGroupSigkill(child, pid);
            }
            confirmed = child
              ? await waitForSubprocessFullClose(closePromise, pid, cancelGraceMs)
              : true;
          }
          teardownConfirmed = confirmed;
          if (confirmed) {
            disposeSessionDir(sessionDir);
          }
          return confirmed;
        })();
      }
      return killPromise;
    };

    const finalizeUnconfirmedQuarantine = (
      eventName: string,
      status: number,
      errCode: string,
    ) => {
      if (settled) return;
      settled = true;
      clearTimeout(ttlTimer);
      activeJobs.delete(params.jobId);
      quarantinedJobs.set(params.jobId, {
        jobId: params.jobId,
        jobSessionId: params.jobSessionId,
        ownerActorId: params.ownerActorId,
        pid,
        containerName,
        cidFilePath: isPodmanMode ? cidFilePath : undefined,
        sessionDir,
        quarantinedAtMs: Date.now(),
        verifyTerminated,
      });
      emitAudit({
        event: eventName,
        job_id: params.jobId,
        job_session_id: params.jobSessionId,
        owner_actor_id: params.ownerActorId,
        ...urlLog,
        mode: params.mode,
        status,
        ok: false,
        error: errCode,
        duration_ms: Date.now() - startedAtMs,
      });
      resolveOutcome({
        status,
        body: {
          ok: false,
          error: errCode,
          job_id: params.jobId,
          job_session_id: params.jobSessionId,
          terminated: false,
          state: "quarantined",
        },
      });
    };

    const ttlTimer = setTimeout(() => {
      void (async () => {
        const confirmed = await killTrigger("timeout");
        if (!confirmed) {
          finalizeUnconfirmedQuarantine(
            "observe_timeout_unconfirmed_quarantined",
            504,
            "termination_unconfirmed",
          );
        }
      })();
    }, params.timeoutMs);

    // Register containerName & jobId in activeJobs BEFORE invoking `podman run`
    // so a cancel arriving before/during container creation always targets the
    // exact containerName, cidfile, and `hubbot.job_id` label!
    const entry: RunningJobHandle = {
      jobId: params.jobId,
      jobSessionId: params.jobSessionId,
      ownerActorId: params.ownerActorId,
      mode: params.mode,
      startedAtMs,
      sessionDir,
      containerName,
      cidFilePath: isPodmanMode ? cidFilePath : undefined,
      pid,
      isExitObserved: () => closeObserved,
      resultPromise,
      killTrigger,
      verifyTerminated,
      quarantineUnconfirmed: finalizeUnconfirmedQuarantine,
    };
    activeJobs.set(params.jobId, entry);

    const handleChildClose = async (code: number | null) => {
      if (closeHandlerStarted) return;
      closeHandlerStarted = true;
      clearTimeout(ttlTimer);
      if (exitCode === null) exitCode = code;

      const rawStdout = Buffer.concat(stdoutChunks).toString("utf-8");
      const rawStderr = Buffer.concat(stderrChunks).toString("utf-8");
      const durationMs = Date.now() - startedAtMs;

      // Read screenshot file BEFORE confirming absence / disposing sessionDir!
      const parsedBlood =
        !isSyntheticTestOnly &&
        !cancelRequested &&
        !timedOut &&
        !oversized &&
        !shutdownRequested &&
        !spawnError &&
        exitCode === 0
          ? parseBloodBrowserV0114Output(
              params.mode,
              rawStdout,
              hostScreenshotPath,
              params.maxChars,
              params.url,
            )
          : null;

      // Full lifecycle cleanup BEFORE releasing slot or deleting session:
      // NEVER release slot until container absence is explicitly confirmed!
      if (podmanRunner && containerName) {
        let confirmedAbsent = false;
        if (killPromise) {
          confirmedAbsent = await killPromise;
        } else if (cancelRequested || timedOut || oversized || shutdownRequested) {
          const reason = cancelRequested
            ? "cancel"
            : timedOut
              ? "timeout"
              : oversized
                ? "oversized"
                : "shutdown";
          confirmedAbsent = await killTrigger(reason);
        } else {
          // On every normal/error exit of `podman run`, explicitly confirm
          // container absence (and kill+rm any late/lingering container on
          // error or leftover!). If absence cannot be confirmed ('exists' or
          // 'unknown'), quarantine the slot fail-closed!
          const absence = await podmanRunner.ensureContainerAbsent(containerName, params.jobId, {
            cidFilePath,
            graceMs: cancelGraceMs,
            forceKillFirst: Boolean(spawnError || exitCode !== 0),
          });
          confirmedAbsent = absence === "absent";
        }
        if (!confirmedAbsent) {
          const quarantineEvent = cancelRequested
            ? "observe_cancel_unconfirmed_quarantined"
            : timedOut
              ? "observe_timeout_unconfirmed_quarantined"
              : oversized
                ? "observe_oversized_unconfirmed_quarantined"
                : "observe_cleanup_unconfirmed_quarantined";
          const quarantineStatus = timedOut ? 504 : oversized ? 413 : 500;
          finalizeUnconfirmedQuarantine(
            quarantineEvent,
            quarantineStatus,
            "termination_unconfirmed",
          );
          return;
        }
      } else {
        if (killPromise) {
          const confirmed = await killPromise;
          if (!confirmed) {
            const quarantineEvent = cancelRequested
              ? "observe_cancel_unconfirmed_quarantined"
              : timedOut
                ? "observe_timeout_unconfirmed_quarantined"
                : oversized
                  ? "observe_oversized_unconfirmed_quarantined"
                  : "observe_cleanup_unconfirmed_quarantined";
            const quarantineStatus = timedOut ? 504 : oversized ? 413 : 500;
            finalizeUnconfirmedQuarantine(
              quarantineEvent,
              quarantineStatus,
              "termination_unconfirmed",
            );
            return;
          }
        }
        // Reap any lingering process-group children (best effort).
        if (pid > 0) {
          try {
            process.kill(-pid, "SIGKILL");
          } catch {
            /* Already gone. */
          }
        }
      }

      if (settled) return;
      settled = true;
      disposeSessionDir(sessionDir);
      activeJobs.delete(params.jobId);

      if (cancelRequested) {
        const outcome: ObserveHttpOutcome = {
          status: 499,
          body: {
            ok: false,
            error: "cancelled",
            job_id: params.jobId,
            job_session_id: params.jobSessionId,
          },
        };
        if (teardownConfirmed || !quarantinedJobs.has(params.jobId)) {
          recordHistory({
            jobId: params.jobId,
            jobSessionId: params.jobSessionId,
            ownerActorId: params.ownerActorId,
            state: "terminated",
            recordedAtMs: Date.now(),
          });
        }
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
        resolveOutcome(outcome);
        return;
      }

      if (timedOut) {
        const outcome: ObserveHttpOutcome = {
          status: 504,
          body: {
            ok: false,
            error: "worker_timeout",
            job_id: params.jobId,
            job_session_id: params.jobSessionId,
          },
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
        resolveOutcome(outcome);
        return;
      }

      if (oversized) {
        const outcome: ObserveHttpOutcome = {
          status: 413,
          body: {
            ok: false,
            error: "response_too_large",
            job_id: params.jobId,
            job_session_id: params.jobSessionId,
          },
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
        resolveOutcome(outcome);
        return;
      }

      if (spawnError || exitCode !== 0) {
        let errStatus = 503;
        let errCode = "worker_unavailable";
        if (!isSyntheticTestOnly && !spawnError) {
          // Check structured JSON error envelope or stderr fail code from v0.1.14.
          const errParsed = parseBloodBrowserV0114Output(
            params.mode,
            rawStdout,
            undefined,
            params.maxChars,
            params.url,
          );
          if (!errParsed.ok && errParsed.error !== "worker_unavailable") {
            errStatus = errParsed.status;
            errCode = errParsed.error;
          } else {
            const stderrFail = extractStderrBloodFailCode(rawStderr);
            const mapped = mapBloodBrowserFailCode(stderrFail, exitCode);
            errStatus = mapped.status;
            errCode = mapped.error;
          }
        }
        const outcome: ObserveHttpOutcome = {
          status: errStatus,
          body: {
            ok: false,
            error: errCode,
            job_id: params.jobId,
            job_session_id: params.jobSessionId,
          },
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
          status: errStatus,
          ok: false,
          error: errCode,
          duration_ms: durationMs,
        });
        resolveOutcome(outcome);
        return;
      }

      // Production / real v0.1.14 CLI output path.
      if (!isSyntheticTestOnly) {
        if (!parsedBlood || !parsedBlood.ok) {
          const errStatus = parsedBlood && !parsedBlood.ok ? parsedBlood.status : 502;
          const errCode = parsedBlood && !parsedBlood.ok ? parsedBlood.error : "worker_unavailable";
          const upstreamStatus =
            parsedBlood && !parsedBlood.ok && typeof parsedBlood.upstream_status === "number"
              ? parsedBlood.upstream_status
              : undefined;
          const outcome: ObserveHttpOutcome = {
            status: errStatus,
            body: {
              ok: false,
              error: errCode,
              ...(upstreamStatus !== undefined ? { upstream_status: upstreamStatus } : {}),
              job_id: params.jobId,
              job_session_id: params.jobSessionId,
            },
          };
          recordHistory({
            jobId: params.jobId,
            jobSessionId: params.jobSessionId,
            ownerActorId: params.ownerActorId,
            state: "failed",
            recordedAtMs: Date.now(),
          });
          emitAudit({
            event:
              errStatus === 422
                ? "observe_egress_denied"
                : errCode === "upstream_http_error"
                  ? "observe_upstream_http_error"
                  : "observe_malformed_output",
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
          resolveOutcome(outcome);
          return;
        }
        const responseBody = buildSuccessResponseBody(params, parsedBlood);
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
        resolveOutcome(outcome);
        return;
      }

      // Explicit opt-in `synthetic-test-only` JSON output path.
      let parsed: Record<string, unknown>;
      try {
        const candidate = JSON.parse(rawStdout.trim());
        if (!candidate || typeof candidate !== "object" || Array.isArray(candidate)) {
          throw new Error("not object");
        }
        parsed = candidate as Record<string, unknown>;
      } catch {
        const outcome: ObserveHttpOutcome = {
          status: 502,
          body: {
            ok: false,
            error: "worker_unavailable",
            job_id: params.jobId,
            job_session_id: params.jobSessionId,
          },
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
        resolveOutcome(outcome);
        return;
      }

      if (parsed.ok === false) {
        const errCode =
          typeof parsed.error === "string" && parsed.error.trim()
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
          body: {
            ok: false,
            error: errCode,
            job_id: params.jobId,
            job_session_id: params.jobSessionId,
          },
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
        resolveOutcome(outcome);
        return;
      }

      const responseBody = buildSuccessResponseBody(params, {
        final_url: validateFinalUrlFromEngine(parsed.final_url, params.url),
        title: typeof parsed.title === "string" ? parsed.title : "",
        text:
          typeof parsed.text === "string"
            ? parsed.text
            : typeof parsed.content === "string"
              ? parsed.content
              : "",
        links: Array.isArray(parsed.links)
          ? boundExtractedLinks(parsed.links, params.maxChars).links
          : [],
        screenshot_base64:
          typeof parsed.screenshot_base64 === "string" ? parsed.screenshot_base64 : "",
        observed_at: typeof parsed.observed_at === "string" ? parsed.observed_at : undefined,
        engine: typeof parsed.engine === "string" ? parsed.engine : undefined,
      });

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
      resolveOutcome(outcome);
    };

    try {
      if (isPodmanMode && podmanRunner && containerName) {
        const bloodCmd = buildBloodBrowserV0114Command(
          {
            url: params.url,
            mode: params.mode,
            timeoutMs: params.timeoutMs,
            maxChars: params.maxChars,
          },
          {
            screenshotOutputPath: CONTAINER_SCREENSHOT_PATH,
            httpProxy: podmanRunner.config.httpProxy,
            httpsProxy: podmanRunner.config.httpsProxy,
            homeDir: "/tmp",
          },
        );
        const podmanArgs = buildPodmanPerJobRunArgs({
          containerName,
          jobId: params.jobId,
          jobSessionId: params.jobSessionId,
          cidFilePath,
          config: podmanRunner.config,
          hostOutDir: outDir,
          bloodCmd,
          targetHostPin,
        });
        child = spawn(podmanRunner.podmanBin, podmanArgs, {
          env: buildMinimalPodmanClientEnv(),
          cwd: sessionDir,
          detached: true,
          stdio: ["ignore", "pipe", "pipe"],
        });
      } else if (engineDriver === "blood-browser-v0.1.14") {
        for (const sub of ["cache", "config", "data"]) {
          fs.mkdirSync(path.join(sessionDir, sub), { recursive: true, mode: 0o700 });
        }
        const bloodCmd = buildBloodBrowserV0114Command(
          {
            url: params.url,
            mode: params.mode,
            timeoutMs: params.timeoutMs,
            maxChars: params.maxChars,
          },
          {
            screenshotOutputPath: hostScreenshotPath,
            httpProxy,
            httpsProxy,
            homeDir: sessionDir,
            childPathEnv,
          },
        );
        child = spawn(engineBin, [...engineArgs, ...bloodCmd.args], {
          env: bloodCmd.env,
          cwd: sessionDir,
          detached: true,
          stdio: ["ignore", "pipe", "pipe"],
        });
      } else {
        // Explicit opt-in `synthetic-test-only` harness (NEVER default!).
        for (const sub of ["cache", "config", "data"]) {
          fs.mkdirSync(path.join(sessionDir, sub), { recursive: true, mode: 0o700 });
        }
        const childEnv = buildIsolatedJobChildEnv({
          sessionDir,
          httpProxy,
          httpsProxy,
          childPathEnv,
        });
        child = spawn(engineBin, [...engineArgs], {
          env: childEnv,
          cwd: sessionDir,
          detached: true,
          stdio: ["pipe", "pipe", "pipe"],
        });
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
              out_dir: outDir,
              screenshot_path: hostScreenshotPath,
            }),
          );
        } catch {
          /* Synthetic harness may ignore stdin. */
        }
      }
    } catch (err) {
      spawnError = err instanceof Error ? err : new Error(String(err));
      markClosed();
      void handleChildClose(null);
      return entry;
    }

    pid = child.pid ?? 0;
    entry.pid = pid;

    child.once("close", markClosed);
    child.once("error", markClosed);

    child.stdout?.on("data", (chunk: Buffer | string) => {
      if (oversized || settled) return;
      const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
      stdoutBytes += buf.length;
      if (stdoutBytes > maxOutputBytes) {
        oversized = true;
        void (async () => {
          const confirmed = await killTrigger("oversized");
          if (!confirmed) {
            finalizeUnconfirmedQuarantine(
              "observe_oversized_unconfirmed_quarantined",
              413,
              "termination_unconfirmed",
            );
          }
        })();
        return;
      }
      stdoutChunks.push(buf);
    });

    child.stderr?.on("data", (chunk: Buffer | string) => {
      const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
      if (stderrBytes + buf.length <= DEFAULT_MAX_STDERR_BYTES) {
        stderrBytes += buf.length;
        stderrChunks.push(buf);
      }
    });

    child.once("error", (err) => {
      spawnError = err;
      if (!child?.pid) {
        queueMicrotask(() => {
          void handleChildClose(exitCode);
        });
      }
    });
    child.once("exit", (code) => {
      exitCode = code;
    });
    child.once("close", (code) => {
      void handleChildClose(code);
    });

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
      const healthy = !startupQuarantined;
      sendJson(res, healthy ? 200 : 503, {
        ok: healthy,
        status: healthy ? "ok" : "quarantined",
        ...(startupQuarantined
          ? { error: startupQuarantineError ?? "startup_reconcile_failed" }
          : {}),
        engine: engineName,
        driver: engineDriver,
        per_job_container_isolation: engineDriver === "podman-blood-browser-v0.1.14",
        synthetic_test_only: isSyntheticTestOnly,
        startup_reconciled: !startupQuarantined,
        startup_quarantined: startupQuarantined,
        startup_reconciled_orphans: startupReconciledOrphans,
        active_jobs: activeJobs.size,
        quarantined_jobs: quarantinedJobs.size,
        max_concurrent_jobs: maxConcurrentJobs,
      });
      return;
    }

    // 2. POST /v1/observe
    if (method === "POST" && rawPath === "/v1/observe") {
      if (startupQuarantined) {
        sendJson(res, 503, {
          ok: false,
          error: "worker_unavailable",
          state: "quarantined",
          startup_quarantined: true,
          reason: startupQuarantineError ?? "startup_reconcile_failed",
        });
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
          message: e.message ?? "Invalid request",
        });
        return;
      }

      let validated: ValidatedObserveRequest;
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

      let targetHostPin: TargetHostPublicPin | undefined;
      if (podmanRunner) {
        try {
          targetHostPin = await podmanRunner.resolveTargetHostPin(validated.url);
        } catch (err: unknown) {
          const e = err as { status?: number; code?: string; message?: string };
          sendJson(res, e.status ?? 422, {
            ok: false,
            error: e.code ?? "private_address_blocked",
            message: e.message ?? "Constrained target host pin rejected",
          });
          return;
        }
      }

      const entry = spawnJob(validated, targetHostPin);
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
        if (confirmed && active.isExitObserved()) {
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

        // Termination NOT confirmed (e.g., `podman container exists` returned 0
        // or exit 125 / daemon error, or `setsid()`-escaped descendant still
        // holds pipe FDs open): quarantine slot fail-closed!
        active.quarantineUnconfirmed(
          "cancel_unconfirmed_quarantined",
          500,
          "termination_unconfirmed",
        );
        if (!quarantinedJobs.has(pathJobId)) {
          activeJobs.delete(pathJobId);
          quarantinedJobs.set(pathJobId, {
            jobId: pathJobId,
            jobSessionId,
            ownerActorId,
            pid: active.pid,
            containerName: active.containerName,
            cidFilePath: active.cidFilePath,
            sessionDir: active.sessionDir,
            quarantinedAtMs: Date.now(),
            verifyTerminated: active.verifyTerminated,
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
        const nowConfirmed = await quarantined.verifyTerminated();
        if (nowConfirmed) {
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
    driver: engineDriver,
    activeCount: () => activeJobs.size,
    quarantinedCount: () => quarantinedJobs.size,
    startupQuarantined: () => startupQuarantined,
    startupReconciledOrphans: () => startupReconciledOrphans,
    close: async () => {
      const kills = Array.from(activeJobs.values()).map((entry) => entry.killTrigger("shutdown"));
      await Promise.allSettled(kills);
      for (const q of quarantinedJobs.values()) {
        const confirmed = await q.verifyTerminated().catch(() => false);
        if (confirmed) {
          disposeSessionDir(q.sessionDir);
        }
      }
      quarantinedJobs.clear();
      await new Promise<void>((resolve) => {
        server.close(() => resolve());
        if (
          typeof (server as { closeAllConnections?: () => void }).closeAllConnections === "function"
        ) {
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
  const engineDriver = resolveEngineDriver(process.env.WEB_WORKER_ENGINE_DRIVER);
  const engineArgs = (process.env.WORKER_ENGINE_ARGS ?? "")
    .split(" ")
    .map((s) => s.trim())
    .filter(Boolean);

  const defaultCliMaxConcurrent =
    engineDriver === "podman-blood-browser-v0.1.14"
      ? DEFAULT_PODMAN_MAX_CONCURRENT_JOBS
      : DEFAULT_MAX_CONCURRENT_JOBS;
  let constrainedHostPins: Record<string, string>;
  try {
    constrainedHostPins = parseConstrainedHostPinsEnv(
      process.env.HUBBOT_WEB_CONSTRAINED_HOST_PIN,
    );
  } catch (err) {
    console.error(
      JSON.stringify({
        component: "web_browser_worker_supervisor",
        event: "startup_refused",
        error: "invalid_constrained_host_pin",
        message: err instanceof Error ? err.message : String(err),
      }),
    );
    process.exit(2);
  }

  createWorkerSupervisorServer({
    listenHost,
    listenPort,
    workerToken,
    engineDriver,
    podman: {
      podmanBin: (process.env.PODMAN_BIN ?? "podman").trim(),
      pinnedBrowserImage: (
        process.env.HUBBOT_WEB_BROWSER_IMAGE ?? "localhost/openhubbot-web-browser:v0.1.14"
      ).trim(),
      internalNetwork: (
        process.env.HUBBOT_WEB_WORKER_INTERNAL_NET ?? "hubbot-web-internal"
      ).trim(),
      egressProxyIp: (process.env.HUBBOT_WEB_EGRESS_PROXY_IP ?? "").trim(),
      constrainedHostPins,
    },
    engineBin: (process.env.WORKER_ENGINE_BIN ?? "/opt/blood-browser/blood-browser").trim(),
    engineArgs,
    engineName: (
      process.env.WORKER_ENGINE_NAME ??
      (engineDriver === "synthetic-test-only" ? "synthetic-test-only" : "blood-browser-v0.1.14")
    ).trim(),
    httpProxy: (process.env.HTTP_PROXY ?? "").trim() || undefined,
    httpsProxy: (process.env.HTTPS_PROXY ?? "").trim() || undefined,
    maxConcurrentJobs: parseIntEnv(
      process.env.WORKER_MAX_CONCURRENT_JOBS,
      defaultCliMaxConcurrent,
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
        driver: handle.driver,
        url: handle.url,
      }),
    );
  });
}
