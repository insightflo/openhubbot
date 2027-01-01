// Bot Inspector + message-trace subsystem (broker/inspector.ts).
//
// Two responsibilities, kept out of broker.remote-hub.ts so the broker stays slim:
// 1. `sanitizeTracePayload` — the single validation/normalization gate every
//    message `trace` passes through before it is persisted to
//    `messages.trace_json` (object shape check, control-char stripping, span
//    caps, KPI allow-list, and a hard 32 KiB serialized budget that trims
//    `detail` / sheds excess spans instead of crashing).
// 2. `createInspectorModule` — the read-only Bot Inspector API behind
//    `GET /api/peers/:id/inspector`, assembled with injected broker runtime
//    deps (same DI pattern as broker/telephony.ts & broker/voice.ts) so this
//    module never imports the broker directly.

import type { Database } from "bun:sqlite";
import { HUBBOT_ID, HUBBOT_NAME, HUBBOT_SUMMARY } from "../hubbot_shared.ts";
import { redactVaultText } from "./vault";

// Dedicated vault-secret redactor for trace payloads. The broker wires this to
// the encrypted vault (decrypted secrets, length >= 16 only) at startup.
let vaultTraceSecretProvider: (() => string[]) | null = null;

export function setVaultTraceSecretProvider(provider: (() => string[]) | null): void {
  vaultTraceSecretProvider = provider;
}

function deepRedactTraceSecrets(value: unknown, secrets: string[], depth = 0): unknown {
  if (depth > 10) return value;
  if (typeof value === "string") return redactVaultText(value, secrets);
  if (Array.isArray(value)) return value.map((item) => deepRedactTraceSecrets(item, secrets, depth + 1));
  if (value && typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [key, child] of Object.entries(value as Record<string, unknown>)) {
      out[key] = deepRedactTraceSecrets(child, secrets, depth + 1);
    }
    return out;
  }
  return value;
}

// --- Message trace sanitization ------------------------------------------------

export const TRACE_MAX_JSON_BYTES = 32 * 1024;
export const TRACE_MAX_SPANS = 64;

const TRACE_SPAN_KINDS = new Set(["llm", "tool", "wait", "handoff", "error", "event", "status"]);
const TRACE_SPAN_STATUSES = new Set(["ok", "running", "error"]);
const TRACE_NUMBER_KEYS = [
  "version",
  "duration_ms",
  "cost_usd",
  "input_tokens",
  "output_tokens",
  "total_tokens",
  "cached_tokens",
  "llm_calls",
  "tool_calls",
  "error_count",
] as const;
const TRACE_TEXT_KEYS = ["cost_status", "provider", "model", "actor_label", "goal", "split_reason"] as const;
const TRACE_TEXT_KEY_MAX_CHARS = 200;

// C0 controls minus \t \n \r, plus DEL. Newlines stay: span details are prose.
const TRACE_CONTROL_CHARS_RE = /[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]/g;

function traceClipText(value: unknown, maxChars: number): string {
  if (typeof value !== "string") return "";
  const cleaned = value.replace(TRACE_CONTROL_CHARS_RE, " ");
  return cleaned.length > maxChars ? cleaned.slice(0, maxChars) : cleaned;
}

function traceNumber(value: unknown): number | null {
  const num = typeof value === "number"
    ? value
    : (typeof value === "string" && value.trim() !== "" ? Number(value) : Number.NaN);
  return Number.isFinite(num) ? num : null;
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function traceBytes(payload: Record<string, unknown>): number {
  try {
    return Buffer.byteLength(JSON.stringify(payload), "utf8");
  } catch {
    return Number.POSITIVE_INFINITY;
  }
}

function sanitizeTraceSpan(raw: unknown): Record<string, unknown> | null {
  if (!isPlainObject(raw)) return null;
  const out: Record<string, unknown> = {};
  const rawId = raw.id;
  if (typeof rawId === "string" && rawId.trim() !== "") {
    out.id = traceClipText(rawId, 64);
  } else {
    const numericId = traceNumber(rawId);
    if (numericId !== null) out.id = String(numericId);
  }
  out.kind = typeof raw.kind === "string" && TRACE_SPAN_KINDS.has(raw.kind) ? raw.kind : "event";
  const label = traceClipText(raw.label, 200);
  if (label) out.label = label;
  const startMs = traceNumber(raw.start_ms);
  if (startMs !== null && startMs >= 0) out.start_ms = startMs;
  const durationMs = traceNumber(raw.duration_ms);
  if (durationMs !== null && durationMs >= 0) out.duration_ms = durationMs;
  if (typeof raw.status === "string" && TRACE_SPAN_STATUSES.has(raw.status)) out.status = raw.status;
  const summary = traceClipText(raw.summary, 300);
  if (summary) out.summary = summary;
  const detail = traceClipText(raw.detail, 1500);
  if (detail) out.detail = detail;
  const purpose = traceClipText(raw.purpose, 280);
  if (purpose) out.purpose = purpose;
  const reason = traceClipText(raw.reason, 140);
  if (reason) out.reason = reason;
  const targetPeer = traceClipText(raw.target_peer, 80);
  if (targetPeer) out.target_peer = targetPeer;
  const subtaskTitle = traceClipText(raw.subtask_title, 140);
  if (subtaskTitle) out.subtask_title = subtaskTitle;
  // A span carrying nothing but the defaulted kind is noise: drop it.
  return Object.keys(out).length >= 2 ? out : null;
}

/**
 * Validates and normalizes a message `trace` payload for persistence.
 *
 * - Rejects anything that is not a plain object (arrays, strings, null, …).
 * - Keeps a `spans` array capped at 64 sanitized spans (`id`, `kind`,
 *   `label`, `start_ms`, `duration_ms`, `status`, `summary`, `detail`,
 *   plus optional purpose/delegation metadata).
 * - Preserves the numeric KPI allow-list plus short text KPIs.
 * - Enforces a 32 KiB serialized budget by progressively trimming span
 *   `detail` fields and then shedding spans from the tail — never throwing.
 * - Returns null when nothing survivable remains (caller stores SQL NULL).
 */
export function sanitizeTracePayload(raw: unknown, extraSecrets?: string[]): Record<string, unknown> | null {
  if (!isPlainObject(raw)) return null;
  const secrets = extraSecrets && extraSecrets.length > 0
    ? extraSecrets
    : (vaultTraceSecretProvider ? vaultTraceSecretProvider() : []);
  if (secrets.length > 0) {
    raw = deepRedactTraceSecrets(raw, secrets) as Record<string, unknown>;
  }
  const out: Record<string, unknown> = {};
  const spans: Record<string, unknown>[] = [];
  if (Array.isArray(raw.spans)) {
    for (const candidate of raw.spans) {
      if (spans.length >= TRACE_MAX_SPANS) break;
      const span = sanitizeTraceSpan(candidate);
      if (span) spans.push(span);
    }
    if (spans.length > 0) out.spans = spans;
  }
  for (const key of TRACE_NUMBER_KEYS) {
    const num = traceNumber(raw[key]);
    if (num !== null) out[key] = num;
  }
  for (const key of TRACE_TEXT_KEYS) {
    if (typeof raw[key] === "string") {
      const text = traceClipText(raw[key], TRACE_TEXT_KEY_MAX_CHARS);
      if (text) out[key] = text;
    }
  }
  // Security invariant: server-only provenance markers (`silent_routine_verified`,
  // `ephemeral_notice`, `server_ephemeral_kind`) are strictly server-stamped and
  // MUST NEVER survive client trace sanitization.
  delete out.silent_routine_verified;
  delete out.ephemeral_notice;
  delete out.server_ephemeral_kind;
  if (traceBytes(out) > TRACE_MAX_JSON_BYTES && Array.isArray(out.spans)) {
    for (const detailCap of [512, 128, 32]) {
      for (const span of spans) {
        if (typeof span.detail === "string" && span.detail.length > detailCap) {
          span.detail = span.detail.slice(0, detailCap);
        }
      }
      if (traceBytes(out) <= TRACE_MAX_JSON_BYTES) break;
    }
    while (traceBytes(out) > TRACE_MAX_JSON_BYTES && spans.length > 0) {
      spans.pop();
      if (spans.length === 0) delete out.spans;
    }
  }
  return Object.keys(out).length > 0 ? out : null;
}

// --- Bot Inspector (GET /api/peers/:id/inspector) -------------------------------

/** Structural subset of broker.remote-hub.ts PeerWithAlias used here. */
export type InspectorPeerView = {
  id: string;
  alias: string | null;
  summary: string | null;
  status?: string | null;
  activity?: string | null;
  role?: string | null;
  kind?: string | null;
};

export type RustHubBotCallShape<T> =
  | { ok: true; status: number; data: T }
  | { ok: false; status: number; error: string };

export interface InspectorDeps {
  db: Database;
  getPeer: (id: string) => InspectorPeerView | null;
  resolvePeer: (address: string) => InspectorPeerView | null;
  hubBotRuntime: () => "bun" | "rust";
  callRustHubBot: <T>(
    method: string,
    path: string,
    body?: unknown,
    opts?: { timeoutMs?: number },
  ) => Promise<RustHubBotCallShape<T>>;
}

const INSPECTOR_JOBS_LIMIT = 40;
const INSPECTOR_JOBS_TIMEOUT_MS = 2_500;
const INSPECTOR_TASKS_LIMIT = 40;
const INSPECTOR_TASK_EVENTS_LIMIT = 40;
const INSPECTOR_TRACE_MESSAGES_LIMIT = 20;
const INSPECTOR_SCHEDULES_LIMIT = 20;
const INSPECTOR_APPROVALS_LIMIT = 20;
const INSPECTOR_SHARED_STATES_LIMIT = 20;
const INSPECTOR_BUCKET_CAPS = { today: 25, yesterday: 25, earlier: 15 } as const;
const KST_OFFSET_MS = 9 * 60 * 60 * 1000;

type InspectorStep = {
  id: string;
  kind: string;
  label: string;
  status: string;
  at?: string | null;
  detail?: string;
};

type InspectorWorkItem = {
  id: string;
  kind: "job" | "task" | "turn";
  title: string;
  status: string;
  summary: string;
  updated_at: string;
  steps?: InspectorStep[];
  trace?: Record<string, unknown>;
  task_id?: number;
  message_id?: number;
  ts: number;
};

function clip(value: unknown, maxChars: number): string {
  if (typeof value !== "string") return "";
  return value.length > maxChars ? value.slice(0, maxChars) : value;
}

function clipOr(value: unknown, maxChars: number, fallback: string): string {
  const text = clip(value, maxChars).trim();
  return text || fallback;
}

function timestampMs(value: unknown): number | null {
  if (typeof value !== "string" || !value.trim()) return null;
  const parsed = Date.parse(value.trim());
  return Number.isFinite(parsed) ? parsed : null;
}

function normalizeTimestamp(value: unknown, fallbackMs: number): string {
  const parsed = timestampMs(value);
  return new Date(parsed ?? fallbackMs).toISOString();
}

/** KST (Asia/Seoul, UTC+9) calendar key `YYYY-MM-DD` for a UTC millisecond stamp. */
function kstDateKey(ms: number): string {
  return new Date(ms + KST_OFFSET_MS).toISOString().slice(0, 10);
}

function parseTraceRecord(raw: unknown): Record<string, unknown> | null {
  if (typeof raw !== "string" || !raw.trim()) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    return isPlainObject(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

function spansToSteps(spans: unknown): InspectorStep[] {
  if (!Array.isArray(spans)) return [];
  const steps: InspectorStep[] = [];
  for (const candidate of spans) {
    if (!isPlainObject(candidate)) continue;
    if (steps.length >= INSPECTOR_TASK_EVENTS_LIMIT) break;
    const label = clip(candidate.label, 200).trim() || clip(candidate.summary, 200).trim() || "span";
    steps.push({
      id: clipOr(candidate.id, 64, `span-${steps.length + 1}`),
      kind: typeof candidate.kind === "string" && candidate.kind.trim() ? clip(candidate.kind, 32) : "event",
      label,
      status: typeof candidate.status === "string" && candidate.status.trim() ? clip(candidate.status, 32) : "ok",
      ...(typeof candidate.detail === "string" && candidate.detail.trim()
        ? { detail: clip(candidate.detail, 1500) }
        : {}),
    });
  }
  return steps;
}

function terminalStep(status: string): InspectorStep | null {
  const normalized = status.trim().toLowerCase();
  if (normalized === "failed" || normalized === "error" || normalized === "cancelled" || normalized === "canceled") {
    return { id: "failed", kind: "status", label: "failed", status: "error" };
  }
  if (normalized === "done" || normalized === "completed" || normalized === "succeeded" || normalized === "success") {
    return { id: "completed", kind: "status", label: "completed", status: "ok" };
  }
  return null;
}

interface JobView {
  item: InspectorWorkItem;
  messageIds: Set<number>;
}

function collectJobMessageId(job: Record<string, unknown>): number[] {
  const ids: number[] = [];
  for (const source of [job.message_id, isPlainObject(job.input) ? job.input.message_id : undefined]) {
    const num = traceNumber(source);
    if (num !== null && Number.isInteger(num) && num > 0) ids.push(num);
  }
  return ids;
}

function mapJobToWorkItem(job: Record<string, unknown>, nowMs: number): JobView | null {
  const rawId = job.id;
  const jobId = typeof rawId === "string" && rawId.trim() !== ""
    ? clip(rawId, 64)
    : (traceNumber(rawId) !== null ? String(traceNumber(rawId)) : "");
  if (!jobId) return null;
  const input = isPlainObject(job.input) ? job.input : {};
  const status = clipOr(job.status, 40, "unknown");
  const trace = sanitizeTracePayload(job.trace);
  const steps = spansToSteps(trace?.spans);
  const synthesized: InspectorStep[] = [{ id: "started", kind: "status", label: "started", status: "ok" }];
  const terminal = terminalStep(status);
  if (terminal) synthesized.push(terminal);
  const item: InspectorWorkItem = {
    id: `job:${jobId}`,
    kind: "job",
    title: clipOr(job.title, 200, clipOr(input.title, 200, `Job ${jobId}`)),
    status,
    summary: clip(job.summary, 300).trim() || clip(input.text, 300).trim() || clip(input.title, 300),
    updated_at: normalizeTimestamp(job.updated_at ?? job.created_at, nowMs),
    ...(steps.length ? { steps } : { steps: synthesized }),
    ...(trace ? { trace } : {}),
    ts: timestampMs(job.updated_at ?? job.created_at) ?? nowMs,
  };
  return { item, messageIds: new Set(collectJobMessageId(job)) };
}

function mapTaskToWorkItem(task: Record<string, unknown>): InspectorWorkItem | null {
  const taskId = traceNumber(task.id);
  if (taskId === null || !Number.isInteger(taskId) || taskId <= 0) return null;
  const updatedAt = typeof task.updated_at === "string" ? task.updated_at : "";
  const createdAt = typeof task.created_at === "string" ? task.created_at : "";
  return {
    id: `task:${taskId}`,
    kind: "task",
    task_id: taskId,
    title: clipOr(task.title, 200, `Task ${taskId}`),
    status: clipOr(task.status, 40, "queued"),
    summary: clip(task.description, 300),
    updated_at: normalizeTimestamp(updatedAt || createdAt, Date.now()),
    ts: timestampMs(updatedAt) ?? timestampMs(createdAt) ?? Date.now(),
  };
}

function stepsFromActivityEvents(events: Array<Record<string, unknown>>): InspectorStep[] {
  return events.map((event) => {
    const seq = traceNumber(event.seq);
    const step: InspectorStep = {
      id: `evt:${seq ?? 0}`,
      kind: clipOr(event.kind, 32, "event"),
      label: clipOr(event.summary, 200, "activity"),
      status: "ok",
      at: normalizeTimestamp(event.created_at, Date.now()),
    };
    return step;
  });
}

function mapTurnMessageToWorkItem(
  row: Record<string, unknown>,
  messageId: number,
): InspectorWorkItem | null {
  const trace = sanitizeTracePayload(parseTraceRecord(row.trace_json));
  if (!trace) return null;
  const steps = spansToSteps(trace.spans);
  const errorCount = traceNumber(trace.error_count);
  const hasErrorSpan = Array.isArray(trace.spans)
    && trace.spans.some((span) => isPlainObject(span) && span.status === "error");
  const sentAt = typeof row.sent_at === "string" ? row.sent_at : "";
  const title = clip(row.text, 60).trim() || "(empty message)";
  const item: InspectorWorkItem = {
    id: `msg:${messageId}`,
    kind: "turn",
    message_id: messageId,
    title,
    status: (errorCount !== null && errorCount > 0) || hasErrorSpan ? "error" : "ok",
    summary: clip(row.text, 300),
    updated_at: normalizeTimestamp(sentAt, Date.now()),
    ...(steps.length ? { steps } : {}),
    trace,
    ts: timestampMs(sentAt) ?? Date.now(),
  };
  return item;
}

function peerViewFor(
  peer: InspectorPeerView | null,
): { id: string; name: string; summary: string; status: "online" | "busy" | "offline"; activity: string } | null {
  if (!peer || !peer.id) return null;
  const online = (peer.status ?? "online").trim().toLowerCase() === "online";
  const activity = typeof peer.activity === "string" && peer.activity.trim() ? peer.activity.trim() : "idle";
  const status: "online" | "busy" | "offline" = online ? (activity !== "idle" ? "busy" : "online") : "offline";
  return {
    id: peer.id,
    name: (peer.alias ?? "").trim() || peer.id,
    summary: (peer.summary ?? "").trim(),
    status,
    activity,
  };
}

export function createInspectorModule(deps: InspectorDeps) {
  const { db, getPeer, resolvePeer, hubBotRuntime, callRustHubBot } = deps;

  function hubBotPeerView(): { id: string; name: string; summary: string; status: "online" | "busy" | "offline"; activity: string } {
    return {
      id: HUBBOT_ID,
      name: HUBBOT_NAME,
      summary: HUBBOT_SUMMARY,
      status: "online",
      activity: "idle",
    };
  }

  function schedulesFor(botId: string): { schedules: Array<Record<string, unknown>>; scheduled_count: number } {
    const activeWhere = "bot_id = ? AND status NOT IN ('cancelled', 'deleted')";
    const countRow = db.query(
      `SELECT COUNT(*) AS n FROM bot_schedules WHERE ${activeWhere}`,
    ).get(botId) as { n: number } | null;
    const rows = db.query(
      `SELECT * FROM bot_schedules WHERE ${activeWhere} ORDER BY scheduled_at ASC, id ASC LIMIT ?`,
    ).all(botId, INSPECTOR_SCHEDULES_LIMIT) as Array<Record<string, unknown>>;
    const schedules = rows.map((row) => {
      const durationMin = traceNumber(row.duration_min) ?? 60;
      const startMs = timestampMs(row.scheduled_at);
      return {
        id: row.id,
        bot_id: row.bot_id,
        theme: row.theme,
        title: row.title,
        why: row.why ?? "",
        details: row.details ?? "",
        scheduled_at: row.scheduled_at,
        end_at: startMs !== null ? new Date(startMs + durationMin * 60_000).toISOString() : null,
        duration_min: durationMin,
        status: row.status,
        task_id: row.task_id ?? null,
        room_id: row.room_id ?? null,
        created_at: row.created_at,
        updated_at: row.updated_at,
      };
    });
    return { schedules, scheduled_count: Number(countRow?.n ?? 0) || 0 };
  }

  function approvalsFor(botId: string, isHubBot: boolean): Array<Record<string, unknown>> {
    const where = isHubBot ? "status = 'pending'" : "requester_id = ?";
    const params: unknown[] = isHubBot ? [] : [botId];
    const rows = db.query(
      `SELECT * FROM human_approvals WHERE ${where} ORDER BY created_at DESC, id DESC LIMIT ?`,
    ).all(...params, INSPECTOR_APPROVALS_LIMIT) as Array<Record<string, unknown>>;
    const parseArray = (raw: unknown): unknown[] => {
      if (typeof raw !== "string" || !raw.trim()) return [];
      try {
        const parsed: unknown = JSON.parse(raw);
        return Array.isArray(parsed) ? parsed : [];
      } catch {
        return [];
      }
    };
    const parseObject = (raw: unknown): Record<string, unknown> | null => {
      if (typeof raw !== "string" || !raw.trim()) return null;
      try {
        const parsed: unknown = JSON.parse(raw);
        return parsed && typeof parsed === "object" && !Array.isArray(parsed)
          ? (parsed as Record<string, unknown>)
          : null;
      } catch {
        return null;
      }
    };
    return rows.map((row) => ({
      id: row.id,
      requester_id: row.requester_id,
      requester_alias: row.requester_alias,
      target_human_id: row.target_human_id ?? "",
      title: row.title,
      summary: row.summary,
      options: parseArray(row.options_json),
      fields: parseArray(row.fields_json),
      answers: parseObject(row.answers_json),
      multi_select: row.multi_select === 1 || row.multi_select === true,
      allow_other: row.allow_other === 1 || row.allow_other === true,
      selected_option: typeof row.selected_option === "string" ? row.selected_option : null,
      status: row.status,
      decision_note: row.decision_note ?? null,
      created_at: row.created_at,
      decided_at: row.decided_at ?? null,
    }));
  }

  function sharedStatesFor(botId: string): Array<Record<string, unknown>> {
    const rows = db.query(
      `SELECT * FROM shared_states WHERE bot_id = ? AND status != 'dropped'
       ORDER BY updated_at DESC, id DESC LIMIT ?`,
    ).all(botId, INSPECTOR_SHARED_STATES_LIMIT) as Array<Record<string, unknown>>;
    return rows.map((row) => ({
      id: row.id,
      topic_key: row.topic_key,
      topic: row.topic,
      bot_id: row.bot_id,
      bot_alias: row.bot_alias ?? "",
      status: row.status,
      summary: row.summary,
      next_action: row.next_action ?? "",
      needs_ceo_decision: row.needs_ceo_decision === 1 || row.needs_ceo_decision === true,
      schedule_id: row.schedule_id ?? null,
      task_id: row.task_id ?? null,
      created_at: row.created_at,
      updated_at: row.updated_at,
    }));
  }

  async function hubBotJobs(nowMs: number): Promise<{ items: InspectorWorkItem[]; jobMessageIds: Set<number> }> {
    if (hubBotRuntime() !== "rust") return { items: [], jobMessageIds: new Set() };
    // Fail-soft: an unreachable sidecar must never break the inspector.
    const result = await callRustHubBot<{ ok?: unknown; jobs?: unknown }>(
      "GET",
      `/internal/jobs?limit=${INSPECTOR_JOBS_LIMIT}`,
      undefined,
      { timeoutMs: INSPECTOR_JOBS_TIMEOUT_MS },
    );
    if (!result.ok || result.status < 200 || result.status >= 300) return { items: [], jobMessageIds: new Set() };
    const jobs = result.data && Array.isArray((result.data as { jobs?: unknown }).jobs)
      ? ((result.data as { jobs: unknown[] }).jobs)
      : [];
    const items: InspectorWorkItem[] = [];
    const jobMessageIds = new Set<number>();
    for (const job of jobs) {
      if (!isPlainObject(job)) continue;
      const view = mapJobToWorkItem(job, nowMs);
      if (!view) continue;
      items.push(view.item);
      for (const messageId of view.messageIds) jobMessageIds.add(messageId);
    }
    return { items, jobMessageIds };
  }

  function tasksFor(peerId: string): InspectorWorkItem[] {
    let rows: Array<Record<string, unknown>>;
    try {
      rows = db.query(
        `SELECT * FROM tasks
         WHERE created_by = ?
            OR EXISTS (SELECT 1 FROM json_each(tasks.assignees_json) je WHERE je.value = ?)
         ORDER BY updated_at DESC, id DESC
         LIMIT ?`,
      ).all(peerId, peerId, INSPECTOR_TASKS_LIMIT) as Array<Record<string, unknown>>;
    } catch {
      // json_each is unavailable (or a legacy row holds invalid JSON): degrade
      // to creator-only matching instead of failing the whole inspector.
      rows = db.query(
        "SELECT * FROM tasks WHERE created_by = ? ORDER BY updated_at DESC, id DESC LIMIT ?",
      ).all(peerId, INSPECTOR_TASKS_LIMIT) as Array<Record<string, unknown>>;
    }
    const items: InspectorWorkItem[] = [];
    for (const row of rows) {
      const item = mapTaskToWorkItem(row);
      if (!item) continue;
      const steps = stepsForTask(item.task_id, peerId, row);
      if (steps.length) item.steps = steps;
      items.push(item);
    }
    return items;
  }

  function stepsForTask(
    taskId: number | undefined,
    peerId: string,
    task: Record<string, unknown>,
  ): InspectorStep[] {
    if (taskId === undefined) return [];
    const windowStart = typeof task.created_at === "string" && task.created_at.trim() ? task.created_at : "";
    const windowEnd = typeof task.updated_at === "string" && task.updated_at.trim() ? task.updated_at : windowStart;
    const params: unknown[] = [`task:${taskId}`];
    const clauses = ["object_key = ?"];
    if (windowStart && windowEnd) {
      clauses.push("(actor_id = ? AND created_at >= ? AND created_at <= ?)");
      params.push(peerId, windowStart, windowEnd);
    } else {
      clauses.push("actor_id = ?");
      params.push(peerId);
    }
    const events = db.query(
      `SELECT * FROM activity_events WHERE ${clauses.join(" OR ")} ORDER BY seq ASC LIMIT ?`,
    ).all(...params, INSPECTOR_TASK_EVENTS_LIMIT) as Array<Record<string, unknown>>;
    return stepsFromActivityEvents(events);
  }

  function traceTurnsFor(peerId: string, jobMessageIds: Set<number>): InspectorWorkItem[] {
    const rows = db.query(
      `SELECT id, text, sent_at, room_id, trace_json FROM messages
       WHERE from_id = ? AND trace_json IS NOT NULL AND TRIM(trace_json) != ''
       ORDER BY id DESC LIMIT ?`,
    ).all(peerId, INSPECTOR_TRACE_MESSAGES_LIMIT) as Array<Record<string, unknown>>;
    const items: InspectorWorkItem[] = [];
    for (const row of rows) {
      const messageId = traceNumber(row.id);
      if (messageId === null || !Number.isInteger(messageId)) continue;
      if (jobMessageIds.has(messageId)) continue; // already attached to a Rust job
      const item = mapTurnMessageToWorkItem(row, messageId);
      if (item) items.push(item);
    }
    return items;
  }

  function bucketWorkItems(items: InspectorWorkItem[]): Record<string, Array<Record<string, unknown>>> {
    const nowMs = Date.now();
    const todayKey = kstDateKey(nowMs);
    const yesterdayKey = kstDateKey(nowMs - 24 * 60 * 60 * 1000);
    const buckets: Record<string, InspectorWorkItem[]> = { today: [], yesterday: [], earlier: [] };
    for (const item of items) {
      const key = kstDateKey(item.ts);
      if (key >= todayKey) buckets.today.push(item);
      else if (key === yesterdayKey) buckets.yesterday.push(item);
      else buckets.earlier.push(item);
    }
    const toPublic = (item: InspectorWorkItem): Record<string, unknown> => {
      const { ts: _ts, ...rest } = item;
      return rest;
    };
    const capped = (bucket: InspectorWorkItem[], cap: number) =>
      bucket
        .sort((a, b) => b.ts - a.ts)
        .slice(0, cap)
        .map(toPublic);
    return {
      today: capped(buckets.today, INSPECTOR_BUCKET_CAPS.today),
      yesterday: capped(buckets.yesterday, INSPECTOR_BUCKET_CAPS.yesterday),
      earlier: capped(buckets.earlier, INSPECTOR_BUCKET_CAPS.earlier),
    };
  }

  async function handleInspectorRequest(rawId: string): Promise<Response> {
    const requestedId = (rawId ?? "").trim();
    const isHubBot = requestedId === HUBBOT_ID;
    let peer: ReturnType<typeof peerViewFor> = null;
    let peerId = "";
    if (isHubBot) {
      peer = hubBotPeerView();
      peerId = HUBBOT_ID;
    } else if (requestedId) {
      const resolved = resolvePeer(requestedId) ?? getPeer(requestedId);
      peer = peerViewFor(resolved);
      peerId = resolved?.id ?? "";
    }
    if (!peer || !peerId) {
      return Response.json({ error: "peer_not_found" }, { status: 404, headers: { "Cache-Control": "no-store" } });
    }
    const nowMs = Date.now();
    const { schedules, scheduled_count } = schedulesFor(peerId);
    const approvals = approvalsFor(peerId, isHubBot);
    const shared_states = sharedStatesFor(peerId);
    const jobs = isHubBot ? await hubBotJobs(nowMs) : { items: [], jobMessageIds: new Set<number>() };
    const workItems = [
      ...jobs.items,
      ...tasksFor(peerId),
      ...traceTurnsFor(peerId, jobs.jobMessageIds),
    ];
    return Response.json(
      {
        peer,
        scheduled_count,
        schedules,
        work_groups: bucketWorkItems(workItems),
        approvals,
        shared_states,
      },
      { headers: { "Cache-Control": "no-store" } },
    );
  }

  return {
    handleInspectorRequest,
  };
}
