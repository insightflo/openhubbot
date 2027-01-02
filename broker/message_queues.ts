// Separated Human Unread / Action-Pending Queue, Bot Delivery Queue, and Legacy
// Orphan Queue (Executive Dashboard v4, Issue #478).
//
// Strictly separates:
//   1. Human Unread Queue (`messages.delivered = 0` where `to_id` is a `role='human'` peer)
//   2. Bot Delivery Queue (`messages.delivered = 0` where `to_id` is a non-human peer)
//   3. Legacy Orphan Queue (`messages.delivered = 0` where `to_id` is `'dashboard'` or not in `peers`)
//
// Read endpoints NEVER mutate rows. Human ack requires explicit `confirm: true`,
// strictly scopes SQL updates to `role='human'` peer IDs, chunks >100 IDs inside
// a single SQLite transaction, preserves message rows, and writes an audit event.
// Bot delivery retry NEVER force-marks `delivered = 1` or deletes messages.

import type { Database } from "bun:sqlite";
import { parseIncidentMarker } from "./notify_policy";

export type QueueAgeBucketKey = "lt1h" | "1_6h" | "6_24h" | "1_3d" | "gt3d";

export interface QueueAgeBucketDef {
  key: QueueAgeBucketKey;
  label: string;
  min_sec: number;
  max_sec: number | null;
}

export const QUEUE_AGE_BUCKETS: readonly QueueAgeBucketDef[] = [
  { key: "lt1h", label: "<1시간", min_sec: 0, max_sec: 3_600 },
  { key: "1_6h", label: "1-6시간", min_sec: 3_600, max_sec: 21_600 },
  { key: "6_24h", label: "6-24시간", min_sec: 21_600, max_sec: 86_400 },
  { key: "1_3d", label: "1-3일", min_sec: 86_400, max_sec: 259_200 },
  { key: "gt3d", label: "3일+", min_sec: 259_200, max_sec: null },
] as const;

const VALID_QUEUE_AGE_BUCKETS = new Set<QueueAgeBucketKey>(
  QUEUE_AGE_BUCKETS.map((b) => b.key),
);

export function classifyQueueAgeBucket(ageSec: number): QueueAgeBucketKey {
  const safe = Number.isFinite(ageSec) ? Math.max(0, ageSec) : 0;
  if (safe < 3_600) return "lt1h";
  if (safe < 21_600) return "1_6h";
  if (safe < 86_400) return "6_24h";
  if (safe < 259_200) return "1_3d";
  return "gt3d";
}

function parseQueueAgeBucketParam(
  raw: string | null,
  ValidationError: new (m: string) => Error,
): QueueAgeBucketKey | null {
  if (raw === null || raw.trim() === "") return null;
  const clean = raw.trim().toLowerCase() as QueueAgeBucketKey;
  if (!VALID_QUEUE_AGE_BUCKETS.has(clean)) {
    throw new ValidationError("age_bucket must be one of lt1h, 1_6h, 6_24h, 1_3d, gt3d");
  }
  return clean;
}

export interface QueuePeerRow {
  id: string;
  alias: string | null;
  role: string | null;
  status: string;
  kind: string;
  host_id: string | null;
  offline_since: string | null;
  backend_status: string | null;
  backend_error: string | null;
  last_seen: string;
  registered_at: string;
}

export interface DeliveredTransition {
  id: number;
  room_id: string | null;
  to_id: string;
}

export interface MessageQueuesDeps {
  db: Database;
  hubBotId: string;
  hubBotName: string;
  getPeer: (id: string) => QueuePeerRow | null;
  resolvePeer: (address: string) => QueuePeerRow | null;
  isPeerMuted: (peerId: string) => boolean;
  hasActiveSseSubscriber: (peer: QueuePeerRow) => boolean;
  nudgePeerSse: (peer: QueuePeerRow) => boolean;
  enqueueServiceDispatch: (peerId: string, messageId: number) => void;
  hasWakeHook: (peer: QueuePeerRow) => boolean;
  triggerWakeHookForPeer: (peer: QueuePeerRow) => { dispatched: boolean; detail: string };
  insertActivityEvent: (input: {
    kind: string;
    objectKey: string;
    roomId?: string | null;
    actorId?: string | null;
    revision?: number | null;
    summary: string;
    payload?: Record<string, unknown>;
  }) => number;
  broadcastMessagesDelivered: (rows: DeliveredTransition[]) => void;
  broadcastSnapshot: () => void;
  RequestValidationError: new (message: string) => Error;
  PeerNotFoundError: new (message: string) => Error;
}

interface RawUndeliveredRow {
  id: number;
  from_id: string;
  to_id: string;
  text: string;
  sent_at: string;
  from_alias: string | null;
  from_kind: string | null;
  room_id: string | null;
  trace_json?: string | null;
  delivery_state?: string | null;
  reply_to_id?: number | null;
}

export interface OutboxQuarantineCandidateRow {
  id: number;
  from_id: string;
  to_id: string;
  text: string;
  room_id: string | null;
  reply_to_id?: number | null;
  from_kind?: string | null;
  delivery_state?: string | null;
}

export interface OutboxRollbackStateBreakdown {
  dismissed: number;
  quarantined_expired: number;
  quarantined_overflow: number;
}

export interface OutboxRollbackReadiness {
  ok: true;
  legacy_rollback_safe: boolean;
  unsealed_non_active_count: number;
  by_state: OutboxRollbackStateBreakdown;
  sealed_count: number;
  sealed_by_state: OutboxRollbackStateBreakdown;
  recommended_path: string;
  recommended_action: string;
  emergency_fence_limitation: string;
}

export const SERVER_EPHEMERAL_DELIVERY_STATE = "ephemeral_pending";
export const RESTORED_PENDING_DELIVERY_STATE = "restored_pending";

export const QUARANTINED_DELIVERY_STATES = new Set([
  "quarantined_expired",
  "quarantined_overflow",
]);

export const INACTIVE_UNDELIVERED_STATES = new Set([
  "quarantined_expired",
  "quarantined_overflow",
  "dismissed",
]);

const OUTBOX_CRITICAL_MARKER_RE =
  /\[승인\s*완료|\[승인요청|\[승인\s*필요|\[결정\s*필요|\[확인\s*필요|\[업무\s*검토|\[검토\s*요청|\[확정|\[장애|approval_id/i;

const ACTION_TEXT_RE = /\[(승인요청|승인 필요|결정 필요|확인 필요|장애)\]/;
const TASK_ACTION_TEXT_RE = /\[(업무 검토|검토 요청)\]/;
const TASK_ROOM_CUE_RE = /(승인|확인|검토|결정)/;
const SILENT_ROUTINE_ACTION_GUARD_RE = /\[(승인요청|승인\s*필요|결정\s*필요|확인\s*필요|업무\s*검토|검토\s*요청|장애)\]/;
const SILENT_ROUTINE_NEGATIVE_GUARD_RE =
  /실패|오류|에러|장애|복구|누락|경고|주의|만료|초과|중단|확인\s*필요|확인해\s*주|확인\s*부탁|검토해\s*주|처리해\s*주|조치|승인|결정|긴급|문제|이상\s*발견|비정상|⚠️|⚠|❌|🚨|\b(?:error|fail(?:ed|ure)?|exception|timeout|incident|recover(?:y)?|missing|alert|critical|warning|urgent)\b/i;
const STRICT_ROUTINE_HEADER_RE = /^⏰\s*\[루틴\s*완료\s*·\s*[^\]\r\n]{1,120}\]$/;
const STRICT_SILENT_BODY_QUIET_RE =
  /^(?:\(\s*(?:이상\s*없음|변화\s*없음|변동\s*없음|변경\s*없음)\s*[·•]\s*조용히\s*완료\s*\)|(?:이상\s*없음|변화\s*없음|변동\s*없음|변경\s*없음)\s*[·•]\s*조용히\s*완료)$/;
const STRICT_SILENT_BODY_NO_NOTIFY_RE =
  /^즉시\s*통보\s*대상\s*없음\s*(?:[—–\-·•:]\s*|\s+)[^\r\n]{1,140}$/;
const STRICT_SILENT_BODY_NO_CHANGE_TOKEN_RE =
  /(?:변화\s*없음|변동\s*없음|변경\s*없음|이상\s*없음|Δ\s*0(?=$|[^\d]))/;
const STRICT_SILENT_BODY_DISQUALIFY_RE =
  /(?:[.!?]\s+\S|[;]|하지만|그러나|다만|그런데|반면|단,|부탁|필요합니다|확인해|조치해)/;
const ALLOWED_NON_ERROR_ROUTINE_STATUSES = new Set([
  "no_change",
  "silent",
  "ok",
  "completed",
  "success",
  "unchanged",
]);
const DISALLOWED_SCHEDULE_STATUSES = new Set([
  "failed",
  "error",
  "cancelled",
  "canceled",
]);
const ACK_CHUNK_SIZE = 100;
const MAX_ACK_IDS = 10_000;
const RETRY_COOLDOWN_MS = 15_000;
// Fail-safe opt-in OFF defaults: never auto-quarantine undelivered messages
// unless explicitly configured by the operator.
const DEFAULT_BOT_OUTBOX_TTL_HOURS = 0;
const DEFAULT_BOT_OUTBOX_MAX_PER_BOT = 0;
export const DEFAULT_BOT_DELIVERY_FRESH_GRACE_SEC = 120;

export type BotDeliveryReconciliationClass =
  | "actionable_pending"
  | "offline_waiting"
  | "delivery_ack_unknown"
  | "resolved_or_informational";

export const BOT_DELIVERY_RECONCILIATION_CLASSES: readonly BotDeliveryReconciliationClass[] = [
  "actionable_pending",
  "offline_waiting",
  "delivery_ack_unknown",
  "resolved_or_informational",
] as const;

export const BOT_RECONCILIATION_LABELS: Record<BotDeliveryReconciliationClass, string> = {
  actionable_pending: "실제 조치 대기",
  offline_waiting: "오프라인 대기",
  delivery_ack_unknown: "전달 확인 불명",
  resolved_or_informational: "이미 종결·참고",
};

export interface BotReconciliationRef {
  kind: "task" | "schedule" | "reply";
  id: number;
  status?: string | null;
}

export interface BotReconciliationResult {
  reconciliation_class: BotDeliveryReconciliationClass;
  reconciliation_label: string;
  reconciliation_reason: string;
  reconciliation_detail: string;
  reconciliation_ref: BotReconciliationRef | null;
}

export interface OldestQueueWaitItem {
  message_id: number;
  room_id: string | null;
  raw_room_id?: string | null;
  from_id: string;
  from_label: string;
  to_id?: string;
  to_label?: string;
  sent_at: string;
  preview: string;
}

const RECON_CRITICAL_TEXT_RE =
  /\[승인\s*완료|\[승인요청|\[승인\s*필요|\[결정\s*필요|\[확인\s*필요|\[업무\s*검토|\[검토\s*요청|\[확정|\[장애|approval_id|보안\s*확인|접근\s*권한|승인\s*요청|결정\s*요청|긴급/i;
const RECON_INFO_PREFIX_RE =
  /^\[(?:공지|참고|안내|알림|상태\s*공유|PR\s*머지\s*완료|머지\s*완료|철회\s*안내|완료\s*안내|FYI)\]/i;
const RECON_ACTION_ASK_RE =
  /(?:확인해|처리해|회신해|답변해|승인해|조치해|검토해|수정해|재확인|부탁|요청합니다|\?)/;
const TASK_ROOM_ID_RE = /^task:(\d+)$/i;
const SCHEDULE_ROOM_ID_RE = /^schedule:(\d+)$/i;
const TASK_TEXT_REF_RE = /(?:업무|태스크|task)\s*#(\d+)/gi;
const SCHEDULE_TEXT_REF_RE = /(?:일정|예약|스케줄|schedule)\s*#(\d+)/gi;

export function parseBotDeliveryFreshGraceSec(raw = process.env.PEERS_BOT_DELIVERY_FRESH_GRACE_SEC): number {
  if (raw === undefined || raw === null) return DEFAULT_BOT_DELIVERY_FRESH_GRACE_SEC;
  const trimmed = String(raw).trim();
  if (trimmed === "") return DEFAULT_BOT_DELIVERY_FRESH_GRACE_SEC;
  const parsed = Number(trimmed);
  if (!Number.isFinite(parsed) || parsed < 0) return DEFAULT_BOT_DELIVERY_FRESH_GRACE_SEC;
  return Math.floor(parsed);
}

function extractNumericRefs(text: string, re: RegExp): number[] {
  const out: number[] = [];
  const seen = new Set<number>();
  re.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) {
    const id = parsePositiveIntId(m[1]);
    if (id !== null && !seen.has(id)) {
      seen.add(id);
      out.push(id);
    }
  }
  return out;
}

export function parseBotOutboxTtlHours(raw = process.env.PEERS_BOT_OUTBOX_TTL_HOURS): number {
  if (raw === undefined || raw === null) return DEFAULT_BOT_OUTBOX_TTL_HOURS;
  const trimmed = String(raw).trim();
  if (trimmed === "") return DEFAULT_BOT_OUTBOX_TTL_HOURS;
  const parsed = Number(trimmed);
  if (!Number.isFinite(parsed) || parsed < 0) return DEFAULT_BOT_OUTBOX_TTL_HOURS;
  return parsed;
}

export function parseBotOutboxMaxPerBot(raw = process.env.PEERS_BOT_OUTBOX_MAX_PER_BOT): number {
  if (raw === undefined || raw === null) return DEFAULT_BOT_OUTBOX_MAX_PER_BOT;
  const trimmed = String(raw).trim();
  if (trimmed === "") return DEFAULT_BOT_OUTBOX_MAX_PER_BOT;
  if (!/^\d+$/.test(trimmed)) return DEFAULT_BOT_OUTBOX_MAX_PER_BOT;
  const parsed = Number(trimmed);
  if (!Number.isSafeInteger(parsed) || parsed < 0) return DEFAULT_BOT_OUTBOX_MAX_PER_BOT;
  return parsed;
}

export interface OutboxSweepResult {
  quarantined_expired_count: number;
  quarantined_overflow_count: number;
  total_quarantined: number;
  quarantined_expired_ids: number[];
  quarantined_overflow_ids: number[];
  affected_bots: string[];
}

/**
 * Strict fail-closed allowlist predicate for automatic bot outbox quarantine.
 *
 * SOLE trust criterion:
 *   - Explicit server-only column marker `delivery_state === 'ephemeral_pending'`,
 *     which did not exist before PR #527 and is writable ONLY by trusted internal
 *     broker producers inside `insertMessageRow`.
 *
 * NEVER consults `trace_json` (so legacy pre-#527 rows carrying any client-supplied
 * `trace_json` — including `ephemeral_notice` or `silent_routine_verified` — can
 * NEVER be misclassified) and NEVER auto-quarantines:
 *   - Operator-restored rows (`delivery_state === 'restored_pending'`)
 *   - Legacy or unmarked rows (`delivery_state === ''` / `NULL`)
 *   - CEO / human-origin or dashboard-origin directives
 *   - Threaded replies (`reply_to_id != null`)
 *   - Task-room directives/updates (`room_id` starting with `task:`)
 *   - Messages carrying approval/decision/action/incident markers or error cues
 *   - Arbitrary natural-language text (including `[heartbeat] ...`, `[ping] ...`, etc.)
 */
export function isAutoQuarantinableEphemeralMessage(
  row: OutboxQuarantineCandidateRow,
  humanIds: ReadonlySet<string>,
): boolean {
  // SOLE trust criterion: server-only `delivery_state = 'ephemeral_pending'` column.
  // Fail closed for every other value (including '', NULL, 'restored_pending',
  // 'dismissed', 'quarantined_*', 'delivered') with ZERO `trace_json` reliance.
  const deliveryState = String(row.delivery_state ?? "").trim();
  if (deliveryState !== SERVER_EPHEMERAL_DELIVERY_STATE) return false;

  const fromId = String(row.from_id ?? "").trim();
  if (!fromId || humanIds.has(fromId) || fromId.toLowerCase() === "dashboard") return false;
  if (String(row.from_kind ?? "").trim().toLowerCase() === "human") return false;

  if (row.reply_to_id !== null && row.reply_to_id !== undefined) return false;

  const roomId = String(row.room_id ?? "").trim();
  if (roomId.startsWith("task:")) return false;

  const text = String(row.text ?? "").trim();
  if (!text) return false;
  if (OUTBOX_CRITICAL_MARKER_RE.test(text)) return false;
  if (ACTION_TEXT_RE.test(text) || TASK_ACTION_TEXT_RE.test(text)) return false;
  if (hasSilentRoutineNegativeCue(text)) return false;

  return true;
}

function isPlainRecord(raw: unknown): raw is Record<string, unknown> {
  return raw !== null && typeof raw === "object" && !Array.isArray(raw);
}

function parsePositiveIntId(value: unknown): number | null {
  if (typeof value === "number") {
    return Number.isSafeInteger(value) && value > 0 ? value : null;
  }
  if (typeof value === "string") {
    const trimmed = value.trim();
    if (!/^[1-9]\d*$/.test(trimmed)) return null;
    const parsed = Number(trimmed);
    return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
  }
  return null;
}

function hasRawIdField(value: unknown): boolean {
  if (value === null || value === undefined) return false;
  if (typeof value === "string") return value.trim().length > 0;
  return true;
}

interface SilentRoutineClaim {
  scheduleId: number | null;
  routineRunId: number | null;
  routineId: number | null;
  hasMalformedId: boolean;
}

function extractSilentRoutineClaim(rawMeta: Record<string, unknown> | null | undefined): SilentRoutineClaim | null {
  if (!isPlainRecord(rawMeta)) return null;
  const nestedRoutine = isPlainRecord(rawMeta.routine) ? rawMeta.routine : null;
  const merged: Record<string, unknown> = nestedRoutine ? { ...nestedRoutine, ...rawMeta } : rawMeta;

  for (const src of nestedRoutine ? [rawMeta, nestedRoutine] : [rawMeta]) {
    if (src.decision_needed === true || src.daily_briefing === true || src.notify === true) return null;
    const srcKind = typeof src.kind === "string" ? src.kind.trim().toLowerCase() : "";
    if (srcKind === "daily_briefing" || srcKind === "decision") return null;
    const srcRoutineKind = typeof src.routine_kind === "string" ? src.routine_kind.trim().toLowerCase() : "";
    if (srcRoutineKind === "daily_briefing") return null;
  }

  const policy = typeof merged.notify_policy === "string" ? merged.notify_policy.trim().toLowerCase() : "";
  if (policy !== "changes_only") return null;

  const routineStatus = typeof merged.routine_status === "string" ? merged.routine_status.trim().toLowerCase() : "";
  const rawStatus = typeof merged.status === "string" ? merged.status.trim().toLowerCase() : "";
  if (routineStatus && !ALLOWED_NON_ERROR_ROUTINE_STATUSES.has(routineStatus)) return null;
  if (rawStatus && !ALLOWED_NON_ERROR_ROUTINE_STATUSES.has(rawStatus)) return null;

  if (merged.changed === true || merged.no_change === false) return null;
  const isNoChange =
    merged.changed === false
    || merged.no_change === true
    || routineStatus === "no_change"
    || routineStatus === "silent";
  if (!isNoChange) return null;

  const scheduleId = parsePositiveIntId(merged.schedule_id);
  const routineRunId = parsePositiveIntId(merged.routine_run_id);
  const routineId = parsePositiveIntId(merged.routine_id);
  const hasMalformedId =
    (hasRawIdField(merged.schedule_id) && scheduleId === null)
    || (hasRawIdField(merged.routine_run_id) && routineRunId === null)
    || (hasRawIdField(merged.routine_id) && routineId === null);

  // Bare `routine_kind` strings are NEVER accepted as a trust credential.
  if (scheduleId === null && routineRunId === null && routineId === null) return null;
  return { scheduleId, routineRunId, routineId, hasMalformedId };
}

/**
 * Fail-closed negative guard: any failure, incident, warning, or action cue
 * disqualifies a message from silent-routine classification or auto-delivery.
 */
export function hasSilentRoutineNegativeCue(text: string): boolean {
  const raw = String(text ?? "");
  if (!raw.trim()) return true;
  if (parseIncidentMarker(raw) !== null) return true;
  if (SILENT_ROUTINE_ACTION_GUARD_RE.test(raw)) return true;
  if (SILENT_ROUTINE_NEGATIVE_GUARD_RE.test(raw)) return true;
  return false;
}

export interface VerifySilentRoutineInput {
  senderId: string;
  isInternalHubBot: boolean;
  rawBody: Record<string, unknown> | null | undefined;
}

/**
 * Server-verified trust boundary for silent `changes_only` no-change routine
 * completions. NEVER trusts bare `routine_kind` strings or unverified IDs.
 *
 * Returns `true` ONLY when:
 *   - Path A (Verified Schedule Ownership): `schedule_id` matches an existing
 *     non-failed/non-cancelled `bot_schedules` row owned by `senderId` (or any
 *     non-failed schedule when `isInternalHubBot === true`).
 *   - Path B (Verified Internal Routine / Run): `isInternalHubBot === true` AND
 *     either `routine_run_id` matches a real non-failed `hubbot_routine_runs`
 *     row (joined to a non-briefing `hubbot_routines` row, matching `routine_id`
 *     when also given), or `routine_id` matches a real non-briefing, non-error
 *     `hubbot_routines` row.
 */
export function verifyServerRoutineExecutionForSilentCompletion(
  db: Database,
  input: VerifySilentRoutineInput,
): boolean {
  const claim = extractSilentRoutineClaim(input.rawBody);
  if (!claim || claim.hasMalformedId) return false;

  const senderId = String(input.senderId ?? "").trim();
  const hasRoutineRef = claim.routineRunId !== null || claim.routineId !== null;

  if (hasRoutineRef) {
    if (!input.isInternalHubBot) return false;
    try {
      if (claim.routineRunId !== null) {
        const runRow = db.query(
          `SELECT r.id, r.routine_id, r.status, rt.is_daily_briefing
           FROM hubbot_routine_runs r
           JOIN hubbot_routines rt ON rt.id = r.routine_id
           WHERE r.id = ?`,
        ).get(claim.routineRunId) as {
          id: number;
          routine_id: number;
          status: string | null;
          is_daily_briefing: number | null;
        } | null;
        if (!runRow) return false;
        if (claim.routineId !== null && Number(runRow.routine_id) !== claim.routineId) return false;
        if (Number(runRow.is_daily_briefing ?? 0) === 1) return false;
        const runStatus = String(runRow.status ?? "").trim().toLowerCase();
        if (!ALLOWED_NON_ERROR_ROUTINE_STATUSES.has(runStatus)) return false;
        if (claim.scheduleId === null) return true;
      } else if (claim.routineId !== null) {
        const routineRow = db.query(
          "SELECT id, is_daily_briefing, last_status FROM hubbot_routines WHERE id = ?",
        ).get(claim.routineId) as {
          id: number;
          is_daily_briefing: number | null;
          last_status: string | null;
        } | null;
        if (!routineRow) return false;
        if (Number(routineRow.is_daily_briefing ?? 0) === 1) return false;
        const lastStatus = String(routineRow.last_status ?? "").trim().toLowerCase();
        if (lastStatus === "error" || lastStatus === "failed") return false;
        if (claim.scheduleId === null) return true;
      }
    } catch {
      return false;
    }
  }

  if (claim.scheduleId !== null) {
    try {
      const schedRow = db.query(
        "SELECT id, bot_id, status FROM bot_schedules WHERE id = ?",
      ).get(claim.scheduleId) as {
        id: number;
        bot_id: string | null;
        status: string | null;
      } | null;
      if (!schedRow) return false;
      const schedStatus = String(schedRow.status ?? "").trim().toLowerCase();
      if (DISALLOWED_SCHEDULE_STATUSES.has(schedStatus)) return false;
      if (!input.isInternalHubBot) {
        if (!senderId || String(schedRow.bot_id ?? "").trim() !== senderId) return false;
      }
      return true;
    } catch {
      return false;
    }
  }

  return false;
}

/**
 * Validates server-verified routine provenance stored in `messages.trace_json`:
 *   - Trusts `silent_routine_verified === true` (which `sanitizeTracePayload`
 *     strips from all client inputs and ONLY the broker stamps after DB verification), OR
 *   - Verifies directly against server DB tables (`bot_schedules` / `hubbot_routine_runs`
 *     / `hubbot_routines`).
 */
export function hasTrustedSilentRoutineMetadata(
  db: Database,
  rawMeta: Record<string, unknown> | null | undefined,
  ctx: { senderId: string; isInternalHubBot: boolean },
): boolean {
  if (!isPlainRecord(rawMeta)) return false;
  if (rawMeta.silent_routine_verified === true) return true;
  return verifyServerRoutineExecutionForSilentCompletion(db, {
    senderId: ctx.senderId,
    isInternalHubBot: ctx.isInternalHubBot,
    rawBody: rawMeta,
  });
}

/**
 * Strict full-message anchored matcher for historical silent routine completion
 * messages. Rejects loose substrings, failure headers, multi-sentence prose,
 * and mixed status/incident content.
 */
export function isStrictHistoricalSilentRoutineText(text: string): boolean {
  if (hasSilentRoutineNegativeCue(text)) return false;
  const trimmed = String(text ?? "").trim();
  if (!trimmed) return false;
  const lines = trimmed
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line.length > 0);
  if (lines.length !== 2) return false;
  const [header, body] = lines;
  if (!STRICT_ROUTINE_HEADER_RE.test(header)) return false;
  if (STRICT_SILENT_BODY_DISQUALIFY_RE.test(body)) return false;
  if (STRICT_SILENT_BODY_QUIET_RE.test(body)) return true;
  if (STRICT_SILENT_BODY_NO_NOTIFY_RE.test(body) && STRICT_SILENT_BODY_NO_CHANGE_TOKEN_RE.test(body)) {
    return true;
  }
  return false;
}

/**
 * Shared outbound payload gate for auto-settling no-change `changes_only`
 * routine completions. Requires BOTH a clean text pass against the negative
 * guard AND server-verified DB routine/schedule ownership & non-error status.
 */
export function isSilentRoutineCompletionPayload(
  db: Database,
  rawBody: Record<string, unknown>,
  text: string,
  ctx: { senderId: string; isInternalHubBot: boolean },
): boolean {
  if (hasSilentRoutineNegativeCue(text)) return false;
  return verifyServerRoutineExecutionForSilentCompletion(db, {
    senderId: ctx.senderId,
    isInternalHubBot: ctx.isInternalHubBot,
    rawBody,
  });
}

function parseStoredTraceMeta(raw: string | null | undefined): Record<string, unknown> | null {
  if (typeof raw !== "string" || !raw.trim()) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    return isPlainRecord(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

function ageSecFromIso(iso: string, nowMs: number): number {
  const parsed = Date.parse(iso);
  if (!Number.isFinite(parsed)) return 0;
  return Math.max(0, Math.floor((nowMs - parsed) / 1000));
}

function previewText(raw: string, maxLen = 200): string {
  const flat = String(raw ?? "").replace(/\s+/g, " ").trim();
  if (flat.length <= maxLen) return flat;
  return `${flat.slice(0, maxLen - 1)}…`;
}

function parseIntParam(raw: string | null, fallback: number, min: number, max: number, name: string, ValidationError: new (m: string) => Error): number {
  if (raw === null || raw.trim() === "") return fallback;
  if (!/^-?\d+$/.test(raw.trim())) throw new ValidationError(`${name} must be an integer`);
  const n = Number(raw.trim());
  if (!Number.isSafeInteger(n) || n < min || n > max) {
    throw new ValidationError(`${name} must be between ${min} and ${max}`);
  }
  return n;
}

function parseIsoParam(raw: string | null, name: string, ValidationError: new (m: string) => Error): string | null {
  if (raw === null || raw.trim() === "") return null;
  const trimmed = raw.trim();
  const ms = Date.parse(trimmed);
  if (!Number.isFinite(ms)) throw new ValidationError(`${name} must be a valid ISO timestamp`);
  return new Date(ms).toISOString();
}

export function createMessageQueuesModule(deps: MessageQueuesDeps) {
  const { db, RequestValidationError, PeerNotFoundError } = deps;
  const retryCooldownByBot = new Map<string, number>();
  const hasTraceJsonColumn = (() => {
    try {
      const cols = db.query("PRAGMA table_info(messages)").all() as Array<{ name: string }>;
      return cols.some((c) => c.name === "trace_json");
    } catch {
      return false;
    }
  })();
  const hasDeliveryStateColumn = (() => {
    try {
      const cols = db.query("PRAGMA table_info(messages)").all() as Array<{ name: string }>;
      return cols.some((c) => c.name === "delivery_state");
    } catch {
      return false;
    }
  })();
  const hasReplyToIdColumn = (() => {
    try {
      const cols = db.query("PRAGMA table_info(messages)").all() as Array<{ name: string }>;
      return cols.some((c) => c.name === "reply_to_id");
    } catch {
      return false;
    }
  })();
  const activeDeliveryStateClause = hasDeliveryStateColumn
    ? " AND COALESCE(delivery_state, '') NOT IN ('quarantined_expired', 'quarantined_overflow', 'dismissed')"
    : "";
  const messageSelectCols = hasTraceJsonColumn
    ? "id, from_id, to_id, text, sent_at, from_alias, from_kind, room_id, trace_json"
    : "id, from_id, to_id, text, sent_at, from_alias, from_kind, room_id";

  function getHumanPeers(): Array<{ id: string; alias: string | null }> {
    return db.query(
      "SELECT id, alias FROM peers WHERE LOWER(COALESCE(role, '')) = 'human' ORDER BY last_seen DESC, registered_at ASC, id ASC",
    ).all() as Array<{ id: string; alias: string | null }>;
  }

  function resolveHumanScope(explicitHumanId?: string | null): { humanPeerIds: string[]; primaryHumanId: string | null } {
    const humans = getHumanPeers();
    if (explicitHumanId) {
      const match = humans.find((h) => h.id === explicitHumanId);
      if (match) return { humanPeerIds: [match.id], primaryHumanId: match.id };
      return { humanPeerIds: [], primaryHumanId: null };
    }
    return {
      humanPeerIds: humans.map((h) => h.id),
      primaryHumanId: humans[0]?.id ?? null,
    };
  }

  function loadPeerLabelMap(): Map<string, string> {
    const rows = db.query("SELECT id, alias FROM peers").all() as Array<{ id: string; alias: string | null }>;
    const map = new Map<string, string>();
    map.set(deps.hubBotId, deps.hubBotName);
    map.set("dashboard", "Dashboard");
    for (const row of rows) {
      map.set(row.id, (row.alias ?? "").trim() || row.id);
    }
    return map;
  }

  function loadRoomNameMap(): Map<string, string> {
    const rows = db.query("SELECT id, name FROM chat_rooms WHERE deleted = 0").all() as Array<{ id: string; name: string }>;
    const map = new Map<string, string>();
    for (const row of rows) {
      map.set(row.id, row.name);
    }
    return map;
  }

  function resolveRoomName(
    roomId: string | null,
    fallbackPeerId: string,
    roomNames: Map<string, string>,
    peerLabels: Map<string, string>,
  ): string {
    const effectiveId = (roomId ?? "").trim() || `direct:${fallbackPeerId}`;
    const known = roomNames.get(effectiveId);
    if (known) return known;
    if (effectiveId === `direct:${deps.hubBotId}`) return deps.hubBotName;
    if (effectiveId.startsWith("direct:")) {
      const peerId = effectiveId.slice("direct:".length);
      return peerLabels.get(peerId) ?? peerId;
    }
    return effectiveId;
  }

  function loadActionClassifierSets(): {
    pendingApprovalMsgIds: Set<number>;
    openQuestionMsgIds: Set<number>;
    mutedNotifySenderIds: Set<string>;
  } {
    const pendingApprovalMsgIds = new Set<number>();
    const approvalRows = db.query(
      "SELECT source_message_id, relay_message_id FROM human_approvals WHERE status = 'pending'",
    ).all() as Array<{ source_message_id: number | null; relay_message_id: number | null }>;
    for (const row of approvalRows) {
      if (row.source_message_id !== null) pendingApprovalMsgIds.add(Number(row.source_message_id));
      if (row.relay_message_id !== null) pendingApprovalMsgIds.add(Number(row.relay_message_id));
    }

    const openQuestionMsgIds = new Set<number>();
    try {
      const questionRows = db.query(
        "SELECT shown_message_id FROM person_questions WHERE state IN ('new', 'open') AND shown_message_id IS NOT NULL",
      ).all() as Array<{ shown_message_id: number | null }>;
      for (const row of questionRows) {
        if (row.shown_message_id !== null) openQuestionMsgIds.add(Number(row.shown_message_id));
      }
    } catch {
      /* person_questions table may not exist in isolated unit tests */
    }

    // Informational metadata only: `notify_mode='off'` is a notification preference
    // and NEVER classifies a message as `kind='silent'` or eligible for silent_only ack.
    const mutedNotifySenderIds = new Set<string>();
    try {
      const mutedPeers = db.query(
        "SELECT id FROM peers WHERE LOWER(COALESCE(notify_mode, '')) = 'off' OR (notify_mode IS NULL AND COALESCE(notify_muted, 0) = 1)",
      ).all() as Array<{ id: string }>;
      for (const row of mutedPeers) mutedNotifySenderIds.add(row.id);
    } catch {
      /* notify_mode column may not exist in minimal schemas */
    }

    return { pendingApprovalMsgIds, openQuestionMsgIds, mutedNotifySenderIds };
  }

  function classifyHumanUnreadAction(
    row: RawUndeliveredRow,
    sets: {
      pendingApprovalMsgIds: Set<number>;
      openQuestionMsgIds: Set<number>;
      mutedNotifySenderIds: Set<string>;
    },
  ): {
    requires_action: boolean;
    action_reason: string | null;
    is_silent_routine: boolean;
    silent_reason: string | null;
    sender_notify_off: boolean;
  } {
    const sender_notify_off = sets.mutedNotifySenderIds.has(row.from_id);
    if (sets.pendingApprovalMsgIds.has(row.id)) {
      return { requires_action: true, action_reason: "pending_approval", is_silent_routine: false, silent_reason: null, sender_notify_off };
    }
    if (sets.openQuestionMsgIds.has(row.id)) {
      return { requires_action: true, action_reason: "question_open", is_silent_routine: false, silent_reason: null, sender_notify_off };
    }
    const text = String(row.text ?? "");
    if (ACTION_TEXT_RE.test(text)) {
      return { requires_action: true, action_reason: "approval_request", is_silent_routine: false, silent_reason: null, sender_notify_off };
    }
    if (
      TASK_ACTION_TEXT_RE.test(text)
      || (typeof row.room_id === "string" && row.room_id.startsWith("task:") && TASK_ROOM_CUE_RE.test(text))
    ) {
      return { requires_action: true, action_reason: "task_mention", is_silent_routine: false, silent_reason: null, sender_notify_off };
    }
    if (hasSilentRoutineNegativeCue(text)) {
      return { requires_action: false, action_reason: null, is_silent_routine: false, silent_reason: null, sender_notify_off };
    }
    const storedMeta = parseStoredTraceMeta(row.trace_json);
    if (
      storedMeta
      && hasTrustedSilentRoutineMetadata(db, storedMeta, {
        senderId: row.from_id,
        isInternalHubBot: row.from_id === deps.hubBotId,
      })
    ) {
      return {
        requires_action: false,
        action_reason: null,
        is_silent_routine: true,
        silent_reason: "structured_routine_no_change",
        sender_notify_off,
      };
    }
    if (isStrictHistoricalSilentRoutineText(text)) {
      return {
        requires_action: false,
        action_reason: null,
        is_silent_routine: true,
        silent_reason: "routine_no_change",
        sender_notify_off,
      };
    }
    return { requires_action: false, action_reason: null, is_silent_routine: false, silent_reason: null, sender_notify_off };
  }

  function effectiveRoomKeyForHumanMsg(row: Pick<RawUndeliveredRow, "room_id" | "from_id">): string {
    return (row.room_id ?? "").trim() || `direct:${row.from_id}`;
  }

  function getHumanUnread(searchParams: URLSearchParams, opts?: { humanPeerId?: string | null }) {
    const nowMs = Date.now();
    const roomFilter = (searchParams.get("room_id") ?? "").trim() || null;
    const sinceIso = parseIsoParam(searchParams.get("since"), "since", RequestValidationError);
    const untilIso = parseIsoParam(searchParams.get("until"), "until", RequestValidationError);
    const ageBucket = parseQueueAgeBucketParam(searchParams.get("age_bucket"), RequestValidationError);
    const ageAsOfIso = parseIsoParam(searchParams.get("age_as_of"), "age_as_of", RequestValidationError);
    const ageRefMs = ageAsOfIso ? Date.parse(ageAsOfIso) : nowMs;
    const effectiveAgeAsOfIso = new Date(ageRefMs).toISOString();
    const rawKind = (searchParams.get("kind") ?? "all").trim().toLowerCase() || "all";
    if (rawKind !== "all" && rawKind !== "action" && rawKind !== "info" && rawKind !== "silent") {
      throw new RequestValidationError("kind must be one of all, action, info, silent");
    }
    const rawSort = (searchParams.get("sort") ?? "newest").trim().toLowerCase() || "newest";
    if (rawSort !== "newest" && rawSort !== "oldest") {
      throw new RequestValidationError("sort must be one of newest, oldest");
    }
    const searchQuery = (searchParams.get("q") ?? "").trim().toLowerCase();
    const limit = parseIntParam(searchParams.get("limit"), 50, 1, 200, "limit", RequestValidationError);
    const offset = parseIntParam(searchParams.get("offset"), 0, 0, 100_000, "offset", RequestValidationError);

    const { humanPeerIds, primaryHumanId } = resolveHumanScope(opts?.humanPeerId);
    if (humanPeerIds.length === 0) {
      return {
        ok: true,
        total: 0,
        server_total: 0,
        action_count: 0,
        info_count: 0,
        silent_routine_count: 0,
        actionable_total: 0,
        age_bucket: ageBucket,
        age_as_of_iso: effectiveAgeAsOfIso,
        limit,
        offset,
        has_more: false,
        human_peer_id: null,
        by_room: [],
        items: [],
      };
    }

    const ph = humanPeerIds.map(() => "?").join(", ");
    const allRows = db.query(
      `SELECT ${messageSelectCols}
       FROM messages
       WHERE delivered = 0${activeDeliveryStateClause} AND to_id IN (${ph})
       ORDER BY sent_at DESC, id DESC`,
    ).all(...humanPeerIds) as RawUndeliveredRow[];

    const serverTotal = allRows.length;
    const classifierSets = loadActionClassifierSets();
    const peerLabels = loadPeerLabelMap();
    const roomNames = loadRoomNameMap();

    const scoped = allRows.filter((row) => {
      if (roomFilter) {
        const effRoom = effectiveRoomKeyForHumanMsg(row);
        if (row.room_id !== roomFilter && effRoom !== roomFilter) return false;
      }
      if (sinceIso && row.sent_at < sinceIso) return false;
      if (untilIso && row.sent_at > untilIso) return false;
      if (ageBucket && classifyQueueAgeBucket(ageSecFromIso(row.sent_at, ageRefMs)) !== ageBucket) return false;
      return true;
    });

    const classified = scoped.map((row) => {
      const cls = classifyHumanUnreadAction(row, classifierSets);
      return { row, ...cls };
    });

    let actionCount = 0;
    let infoCount = 0;
    let silentRoutineCount = 0;
    for (const entry of classified) {
      if (entry.requires_action) actionCount += 1;
      else infoCount += 1;
      if (entry.is_silent_routine) silentRoutineCount += 1;
    }

    const kindFiltered = rawKind === "all"
      ? classified
      : rawKind === "action"
        ? classified.filter((entry) => entry.requires_action)
        : rawKind === "silent"
          ? classified.filter((entry) => entry.is_silent_routine)
          : classified.filter((entry) => !entry.requires_action);

    const searchFiltered = searchQuery
      ? kindFiltered.filter(({ row, action_reason, silent_reason }) => {
        const fromLabel = (row.from_alias ?? "").trim() || peerLabels.get(row.from_id) || row.from_id;
        const roomName = resolveRoomName(row.room_id, row.from_id, roomNames, peerLabels);
        const hay = [
          String(row.id),
          `#${row.id}`,
          row.from_id,
          fromLabel,
          row.to_id,
          row.room_id ?? "",
          roomName,
          row.text,
          action_reason ?? "",
          silent_reason ?? "",
        ].join(" ").toLowerCase();
        return hay.includes(searchQuery);
      })
      : kindFiltered;

    const filtered = rawSort === "oldest"
      ? [...searchFiltered].sort((a, b) => a.row.sent_at.localeCompare(b.row.sent_at) || a.row.id - b.row.id)
      : searchFiltered;

    const byRoomMap = new Map<string, {
      room_id: string;
      room_name: string;
      count: number;
      action_count: number;
      silent_count: number;
      oldest_at: string;
      latest_at: string;
    }>();

    for (const entry of filtered) {
      const key = effectiveRoomKeyForHumanMsg(entry.row);
      const existing = byRoomMap.get(key);
      if (!existing) {
        byRoomMap.set(key, {
          room_id: key,
          room_name: resolveRoomName(entry.row.room_id, entry.row.from_id, roomNames, peerLabels),
          count: 1,
          action_count: entry.requires_action ? 1 : 0,
          silent_count: entry.is_silent_routine ? 1 : 0,
          oldest_at: entry.row.sent_at,
          latest_at: entry.row.sent_at,
        });
      } else {
        existing.count += 1;
        if (entry.requires_action) existing.action_count += 1;
        if (entry.is_silent_routine) existing.silent_count += 1;
        if (entry.row.sent_at < existing.oldest_at) existing.oldest_at = entry.row.sent_at;
        if (entry.row.sent_at > existing.latest_at) existing.latest_at = entry.row.sent_at;
      }
    }

    const by_room = [...byRoomMap.values()].sort((a, b) =>
      b.latest_at.localeCompare(a.latest_at) || b.count - a.count,
    );

    const items = filtered.slice(offset, offset + limit).map(({ row, requires_action, action_reason, is_silent_routine, silent_reason, sender_notify_off }) => ({
      message_id: row.id,
      room_id: row.room_id,
      room_name: resolveRoomName(row.room_id, row.from_id, roomNames, peerLabels),
      from_id: row.from_id,
      from_alias: row.from_alias,
      from_label: (row.from_alias ?? "").trim() || peerLabels.get(row.from_id) || row.from_id,
      preview: previewText(row.text),
      body: row.text,
      created_at: row.sent_at,
      sent_at: row.sent_at,
      age_sec: ageSecFromIso(row.sent_at, nowMs),
      kind: requires_action ? "action" : (is_silent_routine ? "silent" : "info"),
      requires_action,
      action_reason,
      is_silent_routine,
      silent_reason,
      sender_notify_off,
    }));

    return {
      ok: true,
      total: filtered.length,
      server_total: serverTotal,
      action_count: actionCount,
      info_count: infoCount,
      silent_routine_count: silentRoutineCount,
      actionable_total: Math.max(0, scoped.length - silentRoutineCount),
      age_bucket: ageBucket,
      age_as_of_iso: effectiveAgeAsOfIso,
      limit,
      offset,
      has_more: offset + items.length < filtered.length,
      human_peer_id: primaryHumanId,
      by_room,
      items,
    };
  }

  function getHumanUnreadSummary(opts?: { humanPeerId?: string | null }): {
    total: number;
    action_count: number;
    info_count: number;
    silent_routine_count: number;
    actionable_total: number;
    oldest_action_at: string | null;
    oldest_action_item: OldestQueueWaitItem | null;
    human_peer_id: string | null;
  } {
    const { humanPeerIds, primaryHumanId } = resolveHumanScope(opts?.humanPeerId);
    if (humanPeerIds.length === 0) {
      return {
        total: 0,
        action_count: 0,
        info_count: 0,
        silent_routine_count: 0,
        actionable_total: 0,
        oldest_action_at: null,
        oldest_action_item: null,
        human_peer_id: null,
      };
    }
    const ph = humanPeerIds.map(() => "?").join(", ");
    const rows = db.query(
      `SELECT ${messageSelectCols}
       FROM messages
       WHERE delivered = 0${activeDeliveryStateClause} AND to_id IN (${ph})`,
    ).all(...humanPeerIds) as RawUndeliveredRow[];
    const sets = loadActionClassifierSets();
    const peerLabels = loadPeerLabelMap();
    let actionCount = 0;
    let silentRoutineCount = 0;
    let oldestActionAt: string | null = null;
    let oldestActionRow: RawUndeliveredRow | null = null;
    for (const row of rows) {
      const cls = classifyHumanUnreadAction(row, sets);
      if (cls.requires_action) {
        actionCount += 1;
        if (
          !oldestActionRow
          || row.sent_at < oldestActionRow.sent_at
          || (row.sent_at === oldestActionRow.sent_at && row.id < oldestActionRow.id)
        ) {
          oldestActionRow = row;
          oldestActionAt = row.sent_at;
        }
      }
      if (cls.is_silent_routine) silentRoutineCount += 1;
    }
    const oldestActionItem: OldestQueueWaitItem | null = oldestActionRow
      ? {
          message_id: oldestActionRow.id,
          room_id: effectiveRoomKeyForHumanMsg(oldestActionRow),
          raw_room_id: oldestActionRow.room_id,
          from_id: oldestActionRow.from_id,
          from_label: (oldestActionRow.from_alias ?? "").trim() || peerLabels.get(oldestActionRow.from_id) || oldestActionRow.from_id,
          to_id: oldestActionRow.to_id,
          sent_at: oldestActionRow.sent_at,
          preview: previewText(oldestActionRow.text, 120),
        }
      : null;
    return {
      total: rows.length,
      action_count: actionCount,
      info_count: rows.length - actionCount,
      silent_routine_count: silentRoutineCount,
      actionable_total: Math.max(0, rows.length - silentRoutineCount),
      oldest_action_at: oldestActionAt,
      oldest_action_item: oldestActionItem,
      human_peer_id: primaryHumanId,
    };
  }

  function ackHumanUnread(
    body: Record<string, unknown>,
    opts?: { humanPeerId?: string | null; actorId?: string | null },
  ) {
    if (body.confirm !== true) {
      throw new RequestValidationError("confirm: true is required to acknowledge human unread messages");
    }

    const hasMessageIds = Object.prototype.hasOwnProperty.call(body, "message_ids") && body.message_ids !== undefined;
    const hasRoomId = Object.prototype.hasOwnProperty.call(body, "room_id") && body.room_id !== undefined;
    const hasSilentOnly = body.silent_only === true;
    if (!hasMessageIds && !hasRoomId && !hasSilentOnly) {
      throw new RequestValidationError("either message_ids, room_id, or silent_only: true is required");
    }
    if (hasMessageIds && hasRoomId) {
      throw new RequestValidationError("provide either message_ids or room_id, not both");
    }

    const { humanPeerIds, primaryHumanId } = resolveHumanScope(opts?.humanPeerId);
    if (humanPeerIds.length === 0) {
      return { ok: true, acked_count: 0, acked_ids: [] as number[], remaining_total: 0, human_peer_id: null };
    }

    let mode: "message_ids" | "room_id" | "silent_all";
    let targetIds: number[] = [];
    let roomIdArg: string | null = null;
    let scopeArg: "info_only" | "silent_only" | "all" = "info_only";

    if (hasMessageIds) {
      mode = "message_ids";
      if (!Array.isArray(body.message_ids)) {
        throw new RequestValidationError("message_ids must be an array of positive integers");
      }
      if (body.message_ids.length > MAX_ACK_IDS) {
        throw new RequestValidationError(`message_ids cannot exceed ${MAX_ACK_IDS} items`);
      }
      const dedup = new Set<number>();
      for (const raw of body.message_ids) {
        if (typeof raw !== "number" || !Number.isInteger(raw) || raw <= 0) {
          throw new RequestValidationError("each message_id must be a positive integer");
        }
        dedup.add(raw);
      }
      targetIds = [...dedup];
    } else if (hasSilentOnly && !hasRoomId) {
      mode = "silent_all";
      scopeArg = "silent_only";
      const humanPh0 = humanPeerIds.map(() => "?").join(", ");
      const candidates = db.query(
        `SELECT ${messageSelectCols}
         FROM messages
         WHERE delivered = 0${activeDeliveryStateClause} AND to_id IN (${humanPh0})`,
      ).all(...humanPeerIds) as RawUndeliveredRow[];
      const sets = loadActionClassifierSets();
      targetIds = candidates
        .filter((row) => classifyHumanUnreadAction(row, sets).is_silent_routine)
        .map((row) => row.id);
    } else {
      mode = "room_id";
      roomIdArg = typeof body.room_id === "string" ? body.room_id.trim() : "";
      if (!roomIdArg) throw new RequestValidationError("room_id must be a non-empty string");
      const rawScope = body.scope === undefined || body.scope === null || body.scope === ""
        ? "info_only"
        : String(body.scope).trim().toLowerCase();
      if (rawScope !== "info_only" && rawScope !== "silent_only" && rawScope !== "all") {
        throw new RequestValidationError("scope must be 'info_only', 'silent_only', or 'all'");
      }
      scopeArg = rawScope;

      let upToId: number | null = null;
      if (body.up_to_message_id !== undefined && body.up_to_message_id !== null) {
        if (typeof body.up_to_message_id !== "number" || !Number.isInteger(body.up_to_message_id) || body.up_to_message_id <= 0) {
          throw new RequestValidationError("up_to_message_id must be a positive integer");
        }
        upToId = body.up_to_message_id;
      }

      const humanPh = humanPeerIds.map(() => "?").join(", ");
      const candidates = db.query(
        `SELECT ${messageSelectCols}
         FROM messages
         WHERE delivered = 0${activeDeliveryStateClause} AND to_id IN (${humanPh})${upToId !== null ? " AND id <= ?" : ""}`,
      ).all(...humanPeerIds, ...(upToId !== null ? [upToId] : [])) as RawUndeliveredRow[];

      const roomMatched = candidates.filter((row) =>
        row.room_id === roomIdArg || effectiveRoomKeyForHumanMsg(row) === roomIdArg,
      );

      if (scopeArg === "info_only") {
        const sets = loadActionClassifierSets();
        targetIds = roomMatched
          .filter((row) => !classifyHumanUnreadAction(row, sets).requires_action)
          .map((row) => row.id);
      } else if (scopeArg === "silent_only") {
        const sets = loadActionClassifierSets();
        targetIds = roomMatched
          .filter((row) => classifyHumanUnreadAction(row, sets).is_silent_routine)
          .map((row) => row.id);
      } else {
        targetIds = roomMatched.map((row) => row.id);
      }
    }

    const humanPh = humanPeerIds.map(() => "?").join(", ");
    const result = db.transaction(() => {
      const transitioned: DeliveredTransition[] = [];
      for (let i = 0; i < targetIds.length; i += ACK_CHUNK_SIZE) {
        const chunk = targetIds.slice(i, i + ACK_CHUNK_SIZE);
        const idPh = chunk.map(() => "?").join(", ");
        const matched = db.query(
          `SELECT id, room_id, to_id FROM messages
           WHERE delivered = 0${activeDeliveryStateClause} AND to_id IN (${humanPh}) AND id IN (${idPh})`,
        ).all(...humanPeerIds, ...chunk) as DeliveredTransition[];
        if (matched.length === 0) continue;
        db.run(
          `UPDATE messages SET delivered = 1${hasDeliveryStateColumn ? ", delivery_state = 'delivered'" : ""}
           WHERE delivered = 0${activeDeliveryStateClause} AND to_id IN (${humanPh}) AND id IN (${idPh})`,
          [...humanPeerIds, ...chunk],
        );
        for (const row of matched) transitioned.push(row);
      }

      const remRow = db.query(
        `SELECT COUNT(*) AS n FROM messages WHERE delivered = 0${activeDeliveryStateClause} AND to_id IN (${humanPh})`,
      ).get(...humanPeerIds) as { n: number } | null;
      const remainingTotal = Number(remRow?.n ?? 0) || 0;

      if (transitioned.length > 0) {
        deps.insertActivityEvent({
          kind: "queue_ack",
          objectKey: "queue:human-unread",
          roomId: roomIdArg,
          actorId: opts?.actorId ?? primaryHumanId ?? "dashboard",
          summary: mode === "room_id"
            ? `사람 미확인 읽음 처리 (${roomIdArg}, ${scopeArg}): ${transitioned.length}건`
            : `사람 미확인 읽음 처리: ${transitioned.length}건`,
          payload: {
            mode,
            acked_count: transitioned.length,
            remaining_total: remainingTotal,
            requested_count: targetIds.length,
            scope: mode === "silent_all" ? "silent_only" : (mode === "room_id" ? scopeArg : "explicit_ids"),
            room_id: roomIdArg,
            sample_ids: transitioned.slice(0, 20).map((r) => r.id),
          },
        });
      }

      return { transitioned, remainingTotal };
    })();

    if (result.transitioned.length > 0) {
      deps.broadcastMessagesDelivered(result.transitioned);
      deps.broadcastSnapshot();
    }

    return {
      ok: true,
      acked_count: result.transitioned.length,
      acked_ids: result.transitioned.map((r) => r.id),
      remaining_total: result.remainingTotal,
      human_peer_id: primaryHumanId,
    };
  }

  function getBotDelivery(searchParams?: URLSearchParams) {
    const nowMs = Date.now();
    const freshGraceSec = parseBotDeliveryFreshGraceSec();
    const botIdFilter = (searchParams?.get("bot_id") ?? "").trim() || null;
    const ageBucket = parseQueueAgeBucketParam(searchParams?.get("age_bucket") ?? null, RequestValidationError);
    const ageAsOfIso = parseIsoParam(searchParams?.get("age_as_of") ?? null, "age_as_of", RequestValidationError);
    const ageRefMs = ageAsOfIso ? Date.parse(ageAsOfIso) : nowMs;
    const effectiveAgeAsOfIso = new Date(ageRefMs).toISOString();
    const rawReconParam = (searchParams?.get("reconciliation_class") ?? searchParams?.get("class") ?? "").trim().toLowerCase();
    const rawStatusInput = (searchParams?.get("status") ?? "all").trim().toLowerCase() || "all";

    type NormalizedBotFilter =
      | "all"
      | "actionable_pending"
      | "offline_waiting"
      | "delivery_ack_unknown"
      | "resolved_or_informational"
      | "online_raw";

    const normalizeFilter = (raw: string, paramName: string): NormalizedBotFilter => {
      if (!raw || raw === "all") return "all";
      if (raw === "actionable_pending" || raw === "online_stuck" || raw === "online") return "actionable_pending";
      if (raw === "offline_waiting" || raw === "offline_queued" || raw === "offline") return "offline_waiting";
      if (raw === "delivery_ack_unknown") return "delivery_ack_unknown";
      if (raw === "resolved_or_informational") return "resolved_or_informational";
      if (raw === "online_raw" || raw === "online_all") return "online_raw";
      throw new RequestValidationError(
        `${paramName} must be one of all, actionable_pending, offline_waiting, delivery_ack_unknown, resolved_or_informational, online, offline, online_stuck, offline_queued`,
      );
    };

    const statusFilter = normalizeFilter(rawStatusInput, "status");
    const reconFilter = rawReconParam ? normalizeFilter(rawReconParam, "reconciliation_class") : "all";
    const activeFilter: NormalizedBotFilter = reconFilter !== "all" ? reconFilter : statusFilter;

    const rawSort = (searchParams?.get("sort") ?? "newest").trim().toLowerCase() || "newest";
    if (rawSort !== "newest" && rawSort !== "oldest") {
      throw new RequestValidationError("sort must be one of newest, oldest");
    }
    const searchQuery = (searchParams?.get("q") ?? "").trim().toLowerCase();
    const limit = searchParams
      ? parseIntParam(searchParams.get("limit"), 50, 1, 200, "limit", RequestValidationError)
      : 50;
    const offset = searchParams
      ? parseIntParam(searchParams.get("offset"), 0, 0, 100_000, "offset", RequestValidationError)
      : 0;
    const orphanLimit = searchParams
      ? parseIntParam(searchParams.get("orphan_limit"), 50, 1, 200, "orphan_limit", RequestValidationError)
      : 50;
    const orphanOffset = searchParams
      ? parseIntParam(searchParams.get("orphan_offset"), 0, 0, 100_000, "orphan_offset", RequestValidationError)
      : 0;
    const quarantineLimit = searchParams
      ? parseIntParam(searchParams.get("quarantine_limit"), 50, 1, 200, "quarantine_limit", RequestValidationError)
      : 50;
    const quarantineOffset = searchParams
      ? parseIntParam(searchParams.get("quarantine_offset"), 0, 0, 100_000, "quarantine_offset", RequestValidationError)
      : 0;

    const allPeers = db.query(
      `SELECT id, alias, role, status, kind, host_id, offline_since, backend_status, backend_error, last_seen, registered_at
       FROM peers`,
    ).all() as QueuePeerRow[];
    const peerMap = new Map<string, QueuePeerRow>();
    const humanIds = new Set<string>();
    for (const p of allPeers) {
      peerMap.set(p.id, p);
      if ((p.role ?? "").toLowerCase() === "human") humanIds.add(p.id);
    }

    const peerLabels = loadPeerLabelMap();
    const roomNames = loadRoomNameMap();

    const botSelectParts = [
      "id",
      "from_id",
      "to_id",
      "text",
      "sent_at",
      "from_alias",
      "from_kind",
      "room_id",
    ];
    if (hasDeliveryStateColumn) botSelectParts.push("delivery_state");
    if (hasTraceJsonColumn) botSelectParts.push("trace_json");
    if (hasReplyToIdColumn) botSelectParts.push("reply_to_id");

    const undeliveredRows = db.query(
      `SELECT ${botSelectParts.join(", ")}
       FROM messages
       WHERE delivered = 0
       ORDER BY sent_at DESC, id DESC`,
    ).all() as RawUndeliveredRow[];

    const botRows: Array<{ row: RawUndeliveredRow; peer: QueuePeerRow }> = [];
    const orphanRows: RawUndeliveredRow[] = [];
    const quarantinedRows: Array<{ row: RawUndeliveredRow; peer: QueuePeerRow | null; reason: "expired" | "overflow" }> = [];

    for (const row of undeliveredRows) {
      if (humanIds.has(row.to_id)) continue;
      const dState = String(row.delivery_state ?? "").trim();
      if (dState === "dismissed") continue;
      const targetPeer = peerMap.get(row.to_id) ?? null;
      if (QUARANTINED_DELIVERY_STATES.has(dState)) {
        quarantinedRows.push({
          row,
          peer: targetPeer,
          reason: dState === "quarantined_expired" ? "expired" : "overflow",
        });
        continue;
      }
      if (!targetPeer) {
        orphanRows.push(row);
        continue;
      }
      botRows.push({ row, peer: targetPeer });
    }

    // 100% READ-ONLY deterministic ledger reconciliation for active undelivered bot messages.
    // Strictly separates AUTHORITATIVE server provenance (exact task:<id>/schedule:<id> room,
    // tasks.source_message_id/latest_message_id, bot_schedule_wake_attempts.message_id with
    // recipient match) from CANDIDATE hints (trace_json metadata & raw message text regex).
    // Raw text/metadata alone NEVER proves binding or downgrades a message to resolved.
    // ZERO SQLite mutations (never forges delivered=1, never deletes, never bulk-retries).
    const referencedTaskIds = new Set<number>();
    const referencedScheduleIds = new Set<number>();
    const rowRefs = new Map<number, {
      authTaskIds: number[];
      authSchedRoomIds: number[];
      candidateTaskIds: number[];
      candidateScheduleIds: number[];
      traceMeta: Record<string, unknown> | null;
    }>();
    const onlineMsgIds: number[] = [];
    const onlineBotIds = new Set<string>();
    let earliestOnlineSentAt: string | null = null;

    for (const { row, peer } of botRows) {
      const traceMeta = parseStoredTraceMeta(row.trace_json);
      const authTaskIds: number[] = [];
      const authSchedRoomIds: number[] = [];
      const candidateTaskIds: number[] = [];
      const candidateScheduleIds: number[] = [];
      const roomStr = String(row.room_id ?? "").trim();

      const taskRoomMatch = TASK_ROOM_ID_RE.exec(roomStr);
      if (taskRoomMatch) {
        const tid = parsePositiveIntId(taskRoomMatch[1]);
        if (tid !== null) authTaskIds.push(tid);
      }
      const schedRoomMatch = SCHEDULE_ROOM_ID_RE.exec(roomStr);
      if (schedRoomMatch) {
        const sid = parsePositiveIntId(schedRoomMatch[1]);
        if (sid !== null) authSchedRoomIds.push(sid);
      }
      // Untrusted metadata and raw text regex are CANDIDATE HINTS ONLY (never binding proof).
      if (traceMeta) {
        const tTid = parsePositiveIntId(traceMeta.task_id);
        if (tTid !== null && !candidateTaskIds.includes(tTid)) candidateTaskIds.push(tTid);
        const tSid = parsePositiveIntId(traceMeta.schedule_id);
        if (tSid !== null && !candidateScheduleIds.includes(tSid)) candidateScheduleIds.push(tSid);
      }
      for (const tid of extractNumericRefs(String(row.text ?? ""), TASK_TEXT_REF_RE)) {
        if (!candidateTaskIds.includes(tid)) candidateTaskIds.push(tid);
      }
      for (const sid of extractNumericRefs(String(row.text ?? ""), SCHEDULE_TEXT_REF_RE)) {
        if (!candidateScheduleIds.includes(sid)) candidateScheduleIds.push(sid);
      }

      for (const tid of authTaskIds) referencedTaskIds.add(tid);
      for (const tid of candidateTaskIds) referencedTaskIds.add(tid);
      for (const sid of authSchedRoomIds) referencedScheduleIds.add(sid);
      for (const sid of candidateScheduleIds) referencedScheduleIds.add(sid);
      rowRefs.set(row.id, {
        authTaskIds,
        authSchedRoomIds,
        candidateTaskIds,
        candidateScheduleIds,
        traceMeta,
      });

      if (peer.status === "online") {
        onlineMsgIds.push(row.id);
        onlineBotIds.add(peer.id);
        if (!earliestOnlineSentAt || row.sent_at < earliestOnlineSentAt) {
          earliestOnlineSentAt = row.sent_at;
        }
      }
    }

    // Batch-load authoritative server wake attempts (`bot_schedule_wake_attempts.message_id = msg.id`)
    const wakeAttemptsByMsgId = new Map<
      number,
      Array<{ schedule_id: number; bot_id: string; room_id: string }>
    >();
    if (onlineMsgIds.length > 0) {
      try {
        for (let i = 0; i < onlineMsgIds.length; i += ACK_CHUNK_SIZE) {
          const chunk = onlineMsgIds.slice(i, i + ACK_CHUNK_SIZE);
          const ph = chunk.map(() => "?").join(", ");
          const rows = db.query(
            `SELECT schedule_id, bot_id, room_id, message_id
             FROM bot_schedule_wake_attempts
             WHERE message_id IN (${ph})`,
          ).all(...chunk) as Array<{
            schedule_id: number;
            bot_id: string;
            room_id: string | null;
            message_id: number;
          }>;
          for (const a of rows) {
            const mid = Number(a.message_id);
            const sid = Number(a.schedule_id);
            if (!Number.isSafeInteger(mid) || !Number.isSafeInteger(sid)) continue;
            referencedScheduleIds.add(sid);
            const list = wakeAttemptsByMsgId.get(mid) ?? [];
            list.push({
              schedule_id: sid,
              bot_id: String(a.bot_id ?? "").trim(),
              room_id: String(a.room_id ?? "").trim(),
            });
            wakeAttemptsByMsgId.set(mid, list);
          }
        }
      } catch {
        /* bot_schedule_wake_attempts table may not exist in isolated unit tests */
      }
    }

    // Batch-load authoritative task message links (`tasks.source_message_id` / `latest_message_id`)
    const authTaskIdsByMsgLink = new Map<number, number[]>();
    if (onlineMsgIds.length > 0) {
      try {
        for (let i = 0; i < onlineMsgIds.length; i += ACK_CHUNK_SIZE) {
          const chunk = onlineMsgIds.slice(i, i + ACK_CHUNK_SIZE);
          const ph = chunk.map(() => "?").join(", ");
          const rows = db.query(
            `SELECT id, source_message_id, latest_message_id
             FROM tasks
             WHERE source_message_id IN (${ph}) OR latest_message_id IN (${ph})`,
          ).all(...chunk, ...chunk) as Array<{
            id: number;
            source_message_id: number | null;
            latest_message_id: number | null;
          }>;
          const chunkSet = new Set(chunk);
          for (const t of rows) {
            const tid = Number(t.id);
            if (!Number.isSafeInteger(tid)) continue;
            for (const rawMid of [t.source_message_id, t.latest_message_id]) {
              const mid = parsePositiveIntId(rawMid);
              if (mid !== null && chunkSet.has(mid)) {
                referencedTaskIds.add(tid);
                const list = authTaskIdsByMsgLink.get(mid) ?? [];
                if (!list.includes(tid)) list.push(tid);
                authTaskIdsByMsgLink.set(mid, list);
              }
            }
          }
        }
      } catch {
        /* tasks table or columns may not exist in isolated unit tests */
      }
    }

    const scheduleById = new Map<
      number,
      { id: number; bot_id: string; status: string; title: string; task_id: number | null }
    >();
    if (referencedScheduleIds.size > 0) {
      const ids = [...referencedScheduleIds];
      try {
        for (let i = 0; i < ids.length; i += ACK_CHUNK_SIZE) {
          const chunk = ids.slice(i, i + ACK_CHUNK_SIZE);
          const ph = chunk.map(() => "?").join(", ");
          const rows = db.query(
            `SELECT id, bot_id, status, title, task_id FROM bot_schedules WHERE id IN (${ph})`,
          ).all(...chunk) as Array<{
            id: number;
            bot_id: string;
            status: string;
            title: string;
            task_id: number | null;
          }>;
          for (const s of rows) {
            const linkedTid = parsePositiveIntId(s.task_id);
            if (linkedTid !== null) referencedTaskIds.add(linkedTid);
            scheduleById.set(Number(s.id), {
              id: Number(s.id),
              bot_id: String(s.bot_id ?? "").trim(),
              status: String(s.status ?? "").trim().toLowerCase(),
              title: String(s.title ?? ""),
              task_id: linkedTid,
            });
          }
        }
      } catch {
        /* bot_schedules table may not exist in isolated unit tests */
      }
    }

    const taskById = new Map<
      number,
      { id: number; status: string; title: string; completed_at: string | null }
    >();
    if (referencedTaskIds.size > 0) {
      const ids = [...referencedTaskIds];
      try {
        for (let i = 0; i < ids.length; i += ACK_CHUNK_SIZE) {
          const chunk = ids.slice(i, i + ACK_CHUNK_SIZE);
          const ph = chunk.map(() => "?").join(", ");
          const rows = db.query(
            `SELECT id, status, title, completed_at FROM tasks WHERE id IN (${ph})`,
          ).all(...chunk) as Array<{
            id: number;
            status: string;
            title: string;
            completed_at: string | null;
          }>;
          for (const t of rows) {
            taskById.set(Number(t.id), {
              id: Number(t.id),
              status: String(t.status ?? "").trim().toLowerCase(),
              title: String(t.title ?? ""),
              completed_at: typeof t.completed_at === "string" && t.completed_at.trim() ? t.completed_at.trim() : null,
            });
          }
        }
      } catch {
        /* tasks table may not exist in isolated unit tests */
      }
    }

    // Batch-load direct replies (`reply_to_id = msg.id` from target bot)
    const directReplyByMsgId = new Map<number, { reply_id: number; sent_at: string }>();
    if (hasReplyToIdColumn && onlineMsgIds.length > 0) {
      const expectedResponderByMsgId = new Map<number, string>();
      for (const { row, peer } of botRows) {
        if (peer.status === "online") expectedResponderByMsgId.set(row.id, peer.id);
      }
      try {
        for (let i = 0; i < onlineMsgIds.length; i += ACK_CHUNK_SIZE) {
          const chunk = onlineMsgIds.slice(i, i + ACK_CHUNK_SIZE);
          const ph = chunk.map(() => "?").join(", ");
          const replyRows = db.query(
            `SELECT id, from_id, reply_to_id, sent_at
             FROM messages
             WHERE reply_to_id IN (${ph})
             ORDER BY sent_at ASC, id ASC`,
          ).all(...chunk) as Array<{ id: number; from_id: string; reply_to_id: number; sent_at: string }>;
          for (const r of replyRows) {
            const parentId = Number(r.reply_to_id);
            const expectedBot = expectedResponderByMsgId.get(parentId);
            if (expectedBot && r.from_id === expectedBot && !directReplyByMsgId.has(parentId)) {
              directReplyByMsgId.set(parentId, { reply_id: Number(r.id), sent_at: r.sent_at });
            }
          }
        }
      } catch {
        /* ignore if reply_to_id query fails */
      }
    }

    // Batch-load subsequent turns sent by online target bots in the same named/task/group room
    const latestBotRoomTurn = new Map<string, { id: number; sent_at: string }>();
    if (onlineBotIds.size > 0 && earliestOnlineSentAt) {
      const botIdsArr = [...onlineBotIds];
      try {
        for (let i = 0; i < botIdsArr.length; i += ACK_CHUNK_SIZE) {
          const chunk = botIdsArr.slice(i, i + ACK_CHUNK_SIZE);
          const ph = chunk.map(() => "?").join(", ");
          const sentRows = db.query(
            `SELECT id, from_id, room_id, sent_at
             FROM messages
             WHERE from_id IN (${ph}) AND sent_at >= ? AND COALESCE(room_id, '') != ''
             ORDER BY sent_at DESC, id DESC`,
          ).all(...chunk, earliestOnlineSentAt) as Array<{
            id: number;
            from_id: string;
            room_id: string | null;
            sent_at: string;
          }>;
          for (const m of sentRows) {
            const rId = String(m.room_id ?? "").trim();
            if (rId && !rId.startsWith("direct:")) {
              const roomKey = `${m.from_id}\u0000${rId}`;
              if (!latestBotRoomTurn.has(roomKey)) {
                latestBotRoomTurn.set(roomKey, { id: Number(m.id), sent_at: m.sent_at });
              }
            }
          }
        }
      } catch {
        /* ignore */
      }
    }

    function reconcileBotRow(row: RawUndeliveredRow, peer: QueuePeerRow): BotReconciliationResult {
      // 1. Offline target bot: ALWAYS preserve visibly in `offline_waiting` (never buried/resolved).
      if (peer.status !== "online") {
        const offlineNote = peer.backend_error
          ? `대상 봇 오프라인 (${peer.backend_error})`
          : peer.offline_since
            ? `대상 봇 오프라인 대기 (재연결 시 자동 전달)`
            : "대상 봇 오프라인 대기 (재연결 시 자동 전달)";
        return {
          reconciliation_class: "offline_waiting",
          reconciliation_label: BOT_RECONCILIATION_LABELS.offline_waiting,
          reconciliation_reason: "peer_offline",
          reconciliation_detail: offlineNote,
          reconciliation_ref: null,
        };
      }

      const refs = rowRefs.get(row.id) ?? {
        authTaskIds: [],
        authSchedRoomIds: [],
        candidateTaskIds: [],
        candidateScheduleIds: [],
        traceMeta: null,
      };
      const text = String(row.text ?? "");
      const ageSec = ageSecFromIso(row.sent_at, nowMs);
      const roomStr = String(row.room_id ?? "").trim();

      const isClosedTaskStatus = (status: string): boolean =>
        status === "done" || status === "cancelled" || status === "canceled";
      const isClosedScheduleStatus = (status: string): boolean =>
        status === "done" || status === "cancelled" || status === "canceled";

      // Check critical/open/ambiguous/cross-ref boundaries FIRST before ANY resolved downgrade.
      const isCritical =
        RECON_CRITICAL_TEXT_RE.test(text)
        || ACTION_TEXT_RE.test(text)
        || TASK_ACTION_TEXT_RE.test(text)
        || OUTBOX_CRITICAL_MARKER_RE.test(text);

      // Authoritative task bindings ONLY from exact task:<id> room or tasks.source_message_id/latest_message_id.
      const authTaskSet = new Set<number>(refs.authTaskIds);
      for (const tid of authTaskIdsByMsgLink.get(row.id) ?? []) {
        authTaskSet.add(tid);
      }

      // Authoritative schedule bindings ONLY from bot_schedule_wake_attempts.message_id or schedule:<id> room,
      // Authoritative schedule bindings ONLY from exact bot_schedule_wake_attempts.message_id
      // with strict recipient match (`attempt.bot_id === peer.id && sched.bot_id === peer.id`)
      // AND strict non-empty exact room match (`attempt.room_id !== "" && roomStr !== "" && attempt.room_id === roomStr`).
      // A `schedule:<id>` room name alone without a matching wake_attempt row NEVER proves binding.
      const verifiedAuthSchedSet = new Set<number>();
      let hasInvalidOrMismatchedBinding = false;
      const wakeAttempts = wakeAttemptsByMsgId.get(row.id) ?? [];
      for (const attempt of wakeAttempts) {
        const sched = scheduleById.get(attempt.schedule_id);
        const roomOk = attempt.room_id !== "" && roomStr !== "" && attempt.room_id === roomStr;
        if (!sched || attempt.bot_id !== peer.id || sched.bot_id !== peer.id || !roomOk) {
          hasInvalidOrMismatchedBinding = true;
        } else {
          verifiedAuthSchedSet.add(attempt.schedule_id);
        }
      }

      // Collect linked task IDs from authoritative schedules and ALL cross-referenced tasks/schedules
      // (including candidate hints & schedule:<id> rooms so open/unknown/mismatched refs ALWAYS block resolved).
      const linkedAuthSchedTaskSet = new Set<number>();
      for (const sid of verifiedAuthSchedSet) {
        const sched = scheduleById.get(sid);
        if (sched && sched.task_id !== null) linkedAuthSchedTaskSet.add(sched.task_id);
      }

      const allTaskRefSet = new Set<number>([
        ...authTaskSet,
        ...linkedAuthSchedTaskSet,
        ...refs.candidateTaskIds,
      ]);
      const allSchedRefSet = new Set<number>([
        ...verifiedAuthSchedSet,
        ...refs.authSchedRoomIds,
        ...wakeAttempts.map((a) => a.schedule_id),
        ...refs.candidateScheduleIds,
      ]);
      for (const sid of allSchedRefSet) {
        const sched = scheduleById.get(sid);
        if (sched && sched.task_id !== null) allTaskRefSet.add(sched.task_id);
      }

      let hasOpenTask = false;
      let hasOpenSchedule = false;
      let hasUnverifiedRef = false;
      let hasWrongBotSchedule = false;
      let hasPostCompletionMessage = false;

      for (const tid of allTaskRefSet) {
        const t = taskById.get(tid);
        if (!t) {
          hasUnverifiedRef = true;
        } else {
          if (!isClosedTaskStatus(t.status)) hasOpenTask = true;
          if (t.completed_at && row.sent_at > t.completed_at) hasPostCompletionMessage = true;
        }
      }
      for (const sid of allSchedRefSet) {
        const s = scheduleById.get(sid);
        if (!s) {
          hasUnverifiedRef = true;
        } else {
          if (s.bot_id !== peer.id) hasWrongBotSchedule = true;
          if (!isClosedScheduleStatus(s.status)) hasOpenSchedule = true;
          if (s.task_id !== null) {
            const linkedTask = taskById.get(s.task_id);
            if (!linkedTask) hasUnverifiedRef = true;
            else {
              if (!isClosedTaskStatus(linkedTask.status)) hasOpenTask = true;
              if (linkedTask.completed_at && row.sent_at > linkedTask.completed_at) {
                hasPostCompletionMessage = true;
              }
            }
          }
        }
      }

      // Ambiguous multi-reference or unproved external candidate/room reference blocks resolved_or_informational.
      const hasExternalCandidateTask = refs.candidateTaskIds.some(
        (tid) => !authTaskSet.has(tid) && !linkedAuthSchedTaskSet.has(tid),
      );
      const hasExternalCandidateSched = refs.candidateScheduleIds.some(
        (sid) => !verifiedAuthSchedSet.has(sid),
      );
      const hasUnboundSchedRoom = refs.authSchedRoomIds.some(
        (sid) => !verifiedAuthSchedSet.has(sid),
      );
      const hasAmbiguousRefs =
        hasInvalidOrMismatchedBinding
        || hasUnverifiedRef
        || hasWrongBotSchedule
        || hasPostCompletionMessage
        || hasUnboundSchedRoom
        || allTaskRefSet.size > 1
        || allSchedRefSet.size > 1
        || hasExternalCandidateTask
        || hasExternalCandidateSched;

      // 2. Authoritative server-proven closed task or closed/cancelled schedule -> `resolved_or_informational`.
      //    Raw text regex, untrusted trace_json metadata, schedule:<id> room alone, or ANY message sent
      //    after task completion (`sent_at > completed_at`) NEVER enters this branch.
      if (!isCritical && !hasOpenTask && !hasOpenSchedule && !hasAmbiguousRefs) {
        if (authTaskSet.size === 1) {
          const authTaskId = [...authTaskSet][0];
          const doneTask = taskById.get(authTaskId) ?? null;
          if (doneTask && isClosedTaskStatus(doneTask.status)) {
            return {
              reconciliation_class: "resolved_or_informational",
              reconciliation_label: BOT_RECONCILIATION_LABELS.resolved_or_informational,
              reconciliation_reason: "linked_task_done",
              reconciliation_detail: `연결된 업무 #${doneTask.id} 완료됨 (서버 원장 바인딩 대조 · 읽기 전용)`,
              reconciliation_ref: { kind: "task", id: doneTask.id, status: doneTask.status },
            };
          }
        }

        if (verifiedAuthSchedSet.size === 1) {
          const authSchedId = [...verifiedAuthSchedSet][0];
          const closedSchedule = scheduleById.get(authSchedId) ?? null;
          if (
            closedSchedule
            && closedSchedule.bot_id === peer.id
            && isClosedScheduleStatus(closedSchedule.status)
          ) {
            const stLbl = closedSchedule.status === "done" ? "완료됨" : "취소됨";
            return {
              reconciliation_class: "resolved_or_informational",
              reconciliation_label: BOT_RECONCILIATION_LABELS.resolved_or_informational,
              reconciliation_reason: "linked_schedule_closed",
              reconciliation_detail: `연결된 일정 #${closedSchedule.id} ${stLbl} (깨우기 원장·수신 봇·방 일치 대조 · 읽기 전용)`,
              reconciliation_ref: { kind: "schedule", id: closedSchedule.id, status: closedSchedule.status },
            };
          }
        }
      }

      // 3. Delivery ACK unknown: bot replied to this message, acted in the same room after sent_at,
      //    or message is still inside the fresh grace window (< freshGraceSec).
      const directReply = directReplyByMsgId.get(row.id);
      if (directReply) {
        return {
          reconciliation_class: "delivery_ack_unknown",
          reconciliation_label: BOT_RECONCILIATION_LABELS.delivery_ack_unknown,
          reconciliation_reason: "target_replied_to_message",
          reconciliation_detail: `전달 확인 불명 (작업 완료 미확인) · 대상 봇 답장(#${directReply.reply_id}) 확인, 전달 ACK(delivered=1) 미기록`,
          reconciliation_ref: { kind: "reply", id: directReply.reply_id },
        };
      }

      const isDirectRoom =
        !roomStr
        || roomStr === `direct:${row.to_id}`
        || roomStr === `direct:${row.from_id}`;
      // In named/task/group rooms, a subsequent turn by the target bot in the exact
      // same room after sent_at indicates an un-ACKed transport rather than silence.
      // In 1:1 direct rooms, bots emit unrelated proactive reports/routines, so only
      // an explicit `reply_to_id = row.id` (handled above) proves the bot saw this DM.
      const subsequentTurn = !isDirectRoom
        ? latestBotRoomTurn.get(`${row.to_id}\u0000${roomStr}`)
        : undefined;
      if (
        subsequentTurn
        && (subsequentTurn.sent_at > row.sent_at
          || (subsequentTurn.sent_at === row.sent_at && subsequentTurn.id > row.id))
      ) {
        return {
          reconciliation_class: "delivery_ack_unknown",
          reconciliation_label: BOT_RECONCILIATION_LABELS.delivery_ack_unknown,
          reconciliation_reason: "target_active_in_room_after_sent",
          reconciliation_detail: `전달 확인 불명 (작업 완료 미확인) · 같은 방 이후 응답(#${subsequentTurn.id}) 확인, 전달 ACK 미기록`,
          reconciliation_ref: { kind: "reply", id: subsequentTurn.id },
        };
      }

      if (freshGraceSec > 0 && ageSec < freshGraceSec) {
        return {
          reconciliation_class: "delivery_ack_unknown",
          reconciliation_label: BOT_RECONCILIATION_LABELS.delivery_ack_unknown,
          reconciliation_reason: "within_fresh_grace_window",
          reconciliation_detail: `전달 확인 불명 (작업 완료 미확인) · 전송 직후 유예 구간 (${ageSec}초 < ${freshGraceSec}초)`,
          reconciliation_ref: null,
        };
      }

      // 4. Conservative server-marked informational check ONLY:
      //    NEVER downgrade based on free-text notice prefixes (`[공지]`/`[PR 머지 완료]`) or untrusted trace_json.
      //    ONLY server-controlled `delivery_state === 'ephemeral_pending'` (or strict historical silent routine text)
      //    with zero critical/open/unverified/wrong-bot/candidate refs.
      if (
        !isCritical
        && !hasOpenTask
        && !hasOpenSchedule
        && !hasUnverifiedRef
        && !hasWrongBotSchedule
        && !hasPostCompletionMessage
        && authTaskSet.size === 0
        && verifiedAuthSchedSet.size === 0
        && refs.authSchedRoomIds.length === 0
        && refs.candidateTaskIds.length === 0
        && refs.candidateScheduleIds.length === 0
      ) {
        const isStructuredInfo =
          String(row.delivery_state ?? "").trim() === SERVER_EPHEMERAL_DELIVERY_STATE
          || isStrictHistoricalSilentRoutineText(text);
        if (isStructuredInfo) {
          return {
            reconciliation_class: "resolved_or_informational",
            reconciliation_label: BOT_RECONCILIATION_LABELS.resolved_or_informational,
            reconciliation_reason: "informational_notice",
            reconciliation_detail: "서버 표시 단순 참고 알림 (별도 수행 요청 없음)",
            reconciliation_ref: null,
          };
        }
      }

      // 5. Genuine actionable online pending work (candidate refs preserved read-only without hiding).
      const primaryAuthTask = authTaskSet.size > 0 ? taskById.get([...authTaskSet][0]) : undefined;
      const primaryAuthSched = verifiedAuthSchedSet.size > 0 ? scheduleById.get([...verifiedAuthSchedSet][0]) : undefined;
      const primaryCandTask = refs.candidateTaskIds.length > 0 ? taskById.get(refs.candidateTaskIds[0]) : undefined;
      const primaryCandSched = refs.candidateScheduleIds.length > 0 ? scheduleById.get(refs.candidateScheduleIds[0]) : undefined;
      const fallbackRef: BotReconciliationRef | null = primaryAuthTask
        ? { kind: "task", id: primaryAuthTask.id, status: primaryAuthTask.status }
        : primaryAuthSched
          ? { kind: "schedule", id: primaryAuthSched.id, status: primaryAuthSched.status }
          : primaryCandTask
            ? { kind: "task", id: primaryCandTask.id, status: primaryCandTask.status }
            : primaryCandSched
              ? { kind: "schedule", id: primaryCandSched.id, status: primaryCandSched.status }
              : null;
      return {
        reconciliation_class: "actionable_pending",
        reconciliation_label: BOT_RECONCILIATION_LABELS.actionable_pending,
        reconciliation_reason: "online_unacked_actionable",
        reconciliation_detail: "온라인 봇 미수신 · 실제 수행/후속 조치 필요",
        reconciliation_ref: fallbackRef,
      };
    }

    const classifiedBotRows = botRows.map(({ row, peer }) => ({
      row,
      peer,
      recon: reconcileBotRow(row, peer),
    }));

    const reconCounts: Record<BotDeliveryReconciliationClass, number> = {
      actionable_pending: 0,
      offline_waiting: 0,
      delivery_ack_unknown: 0,
      resolved_or_informational: 0,
    };
    const reconIdsByClass: Record<BotDeliveryReconciliationClass, number[]> = {
      actionable_pending: [],
      offline_waiting: [],
      delivery_ack_unknown: [],
      resolved_or_informational: [],
    };
    let onlineRawTotal = 0;
    let offlineRawTotal = 0;
    let oldestOnlineStuckAt: string | null = null;
    let oldestOnlineStuckEntry: { row: RawUndeliveredRow; peer: QueuePeerRow } | null = null;

    const byBotMap = new Map<string, {
      bot_id: string;
      bot_label: string;
      status: string;
      offline_since: string | null;
      backend_status: string | null;
      backend_error: string | null;
      count: number;
      actionable_pending_count: number;
      offline_waiting_count: number;
      delivery_ack_unknown_count: number;
      resolved_or_informational_count: number;
      oldest_at: string;
      can_retry: boolean;
      retry_policy_note: string;
    }>();

    for (const entry of classifiedBotRows) {
      const { row, peer, recon } = entry;
      const cls = recon.reconciliation_class;
      reconCounts[cls] += 1;
      reconIdsByClass[cls].push(row.id);

      const isOnline = peer.status === "online";
      if (isOnline) onlineRawTotal += 1;
      else offlineRawTotal += 1;

      if (cls === "actionable_pending") {
        if (
          !oldestOnlineStuckEntry
          || row.sent_at < oldestOnlineStuckEntry.row.sent_at
          || (row.sent_at === oldestOnlineStuckEntry.row.sent_at && row.id < oldestOnlineStuckEntry.row.id)
        ) {
          oldestOnlineStuckEntry = { row, peer };
          oldestOnlineStuckAt = row.sent_at;
        }
      }

      const existing = byBotMap.get(peer.id);
      if (!existing) {
        const muted = deps.isPeerMuted(peer.id);
        const hasWake = deps.hasWakeHook(peer);
        const hasSse = deps.hasActiveSseSubscriber(peer);
        const canRetry = !muted && (isOnline || hasSse || hasWake);
        const retryPolicyNote = muted
          ? "음소거 상태 - 재전송 보류"
          : isOnline
            ? "온라인 상태 - SSE 재전송 알림 가능"
            : hasWake
              ? "오프라인 - wake hook 깨우기 가능"
              : "오프라인(wake hook 없음) - 재연결 시 자동 전달";
        byBotMap.set(peer.id, {
          bot_id: peer.id,
          bot_label: (peer.alias ?? "").trim() || peer.id,
          status: peer.status,
          offline_since: peer.offline_since ?? null,
          backend_status: peer.backend_status ?? null,
          backend_error: peer.backend_error ?? null,
          count: 1,
          actionable_pending_count: cls === "actionable_pending" ? 1 : 0,
          offline_waiting_count: cls === "offline_waiting" ? 1 : 0,
          delivery_ack_unknown_count: cls === "delivery_ack_unknown" ? 1 : 0,
          resolved_or_informational_count: cls === "resolved_or_informational" ? 1 : 0,
          oldest_at: row.sent_at,
          can_retry: canRetry,
          retry_policy_note: retryPolicyNote,
        });
      } else {
        existing.count += 1;
        if (cls === "actionable_pending") existing.actionable_pending_count += 1;
        else if (cls === "offline_waiting") existing.offline_waiting_count += 1;
        else if (cls === "delivery_ack_unknown") existing.delivery_ack_unknown_count += 1;
        else existing.resolved_or_informational_count += 1;
        if (row.sent_at < existing.oldest_at) existing.oldest_at = row.sent_at;
      }
    }

    const onlineBotStuckTotal = reconCounts.actionable_pending;
    const offlineBotQueuedTotal = reconCounts.offline_waiting;
    const oldestOnlineStuckItem: OldestQueueWaitItem | null = oldestOnlineStuckEntry
      ? {
          message_id: oldestOnlineStuckEntry.row.id,
          room_id: (oldestOnlineStuckEntry.row.room_id ?? "").trim() || `direct:${oldestOnlineStuckEntry.peer.id}`,
          raw_room_id: oldestOnlineStuckEntry.row.room_id,
          from_id: oldestOnlineStuckEntry.row.from_id,
          from_label: (oldestOnlineStuckEntry.row.from_alias ?? "").trim()
            || peerLabels.get(oldestOnlineStuckEntry.row.from_id)
            || oldestOnlineStuckEntry.row.from_id,
          to_id: oldestOnlineStuckEntry.peer.id,
          to_label: (oldestOnlineStuckEntry.peer.alias ?? "").trim() || oldestOnlineStuckEntry.peer.id,
          sent_at: oldestOnlineStuckEntry.row.sent_at,
          preview: previewText(oldestOnlineStuckEntry.row.text, 120),
        }
      : null;

    const baseFilteredBotRows = classifiedBotRows.filter(({ row, peer, recon }) => {
      if (botIdFilter && peer.id !== botIdFilter) return false;
      if (activeFilter === "online_raw") {
        if (peer.status !== "online") return false;
      } else if (activeFilter !== "all" && recon.reconciliation_class !== activeFilter) {
        return false;
      }
      if (ageBucket && classifyQueueAgeBucket(ageSecFromIso(row.sent_at, ageRefMs)) !== ageBucket) return false;
      if (searchQuery) {
        const fromLabel = (row.from_alias ?? "").trim() || peerLabels.get(row.from_id) || row.from_id;
        const toLabel = (peer.alias ?? "").trim() || peer.id;
        const roomName = row.room_id ? resolveRoomName(row.room_id, peer.id, roomNames, peerLabels) : "";
        const hay = [
          String(row.id),
          `#${row.id}`,
          row.from_id,
          fromLabel,
          row.to_id,
          toLabel,
          row.room_id ?? "",
          roomName,
          row.text,
          peer.backend_error ?? "",
          peer.status,
          recon.reconciliation_class,
          recon.reconciliation_label,
          recon.reconciliation_reason,
          recon.reconciliation_detail,
        ].join(" ").toLowerCase();
        if (!hay.includes(searchQuery)) return false;
      }
      return true;
    });

    const filteredBotRows = rawSort === "oldest"
      ? [...baseFilteredBotRows].sort((a, b) => a.row.sent_at.localeCompare(b.row.sent_at) || a.row.id - b.row.id)
      : baseFilteredBotRows;

    const baseFilteredOrphanRows = orphanRows.filter((row) => {
      if (ageBucket && classifyQueueAgeBucket(ageSecFromIso(row.sent_at, ageRefMs)) !== ageBucket) return false;
      if (!searchQuery) return true;
      const fromLabel = (row.from_alias ?? "").trim() || peerLabels.get(row.from_id) || row.from_id;
      const roomName = row.room_id ? resolveRoomName(row.room_id, row.from_id, roomNames, peerLabels) : "";
      const hay = [
        String(row.id),
        `#${row.id}`,
        row.from_id,
        fromLabel,
        row.to_id,
        row.room_id ?? "",
        roomName,
        row.text,
      ].join(" ").toLowerCase();
      return hay.includes(searchQuery);
    });

    const filteredOrphanRows = rawSort === "oldest"
      ? [...baseFilteredOrphanRows].sort((a, b) => a.sent_at.localeCompare(b.sent_at) || a.id - b.id)
      : baseFilteredOrphanRows;

    const by_bot = [...byBotMap.values()]
      .filter((entry) => {
        if (botIdFilter && entry.bot_id !== botIdFilter) return false;
        if (activeFilter === "actionable_pending" && entry.actionable_pending_count === 0) return false;
        if (activeFilter === "offline_waiting" && entry.offline_waiting_count === 0) return false;
        if (activeFilter === "delivery_ack_unknown" && entry.delivery_ack_unknown_count === 0) return false;
        if (activeFilter === "resolved_or_informational" && entry.resolved_or_informational_count === 0) return false;
        if (activeFilter === "online_raw" && entry.status !== "online") return false;
        return true;
      })
      .sort((a, b) =>
        b.actionable_pending_count - a.actionable_pending_count
        || b.count - a.count
        || a.oldest_at.localeCompare(b.oldest_at),
      );

    const pageRows = filteredBotRows.slice(offset, offset + limit);
    const items = pageRows.map(({ row, peer, recon }) => ({
      message_id: row.id,
      to_id: row.to_id,
      to_label: (peer.alias ?? "").trim() || peer.id,
      from_id: row.from_id,
      from_alias: row.from_alias,
      from_label: (row.from_alias ?? "").trim() || peerLabels.get(row.from_id) || row.from_id,
      room_id: row.room_id,
      room_name: row.room_id ? resolveRoomName(row.room_id, peer.id, roomNames, peerLabels) : null,
      preview: previewText(row.text),
      body: row.text,
      created_at: row.sent_at,
      sent_at: row.sent_at,
      age_sec: ageSecFromIso(row.sent_at, nowMs),
      status: peer.status,
      error: peer.backend_error ?? null,
      reconciliation_class: recon.reconciliation_class,
      reconciliation_label: recon.reconciliation_label,
      reconciliation_reason: recon.reconciliation_reason,
      reconciliation_detail: recon.reconciliation_detail,
      reconciliation_ref: recon.reconciliation_ref,
    }));

    const orphanSlice = filteredOrphanRows.slice(orphanOffset, orphanOffset + orphanLimit);
    const orphans = orphanSlice.map((row) => ({
      message_id: row.id,
      to_id: row.to_id,
      from_id: row.from_id,
      from_alias: row.from_alias,
      from_label: (row.from_alias ?? "").trim() || peerLabels.get(row.from_id) || row.from_id,
      room_id: row.room_id,
      room_name: row.room_id ? resolveRoomName(row.room_id, row.from_id, roomNames, peerLabels) : null,
      preview: previewText(row.text),
      body: row.text,
      created_at: row.sent_at,
      sent_at: row.sent_at,
      age_sec: ageSecFromIso(row.sent_at, nowMs),
    }));

    const baseFilteredQuarantinedRows = quarantinedRows.filter(({ row, peer, reason }) => {
      if (botIdFilter && row.to_id !== botIdFilter) return false;
      if (ageBucket && classifyQueueAgeBucket(ageSecFromIso(row.sent_at, ageRefMs)) !== ageBucket) return false;
      if (!searchQuery) return true;
      const fromLabel = (row.from_alias ?? "").trim() || peerLabels.get(row.from_id) || row.from_id;
      const toLabel = (peer?.alias ?? "").trim() || row.to_id;
      const roomName = row.room_id ? resolveRoomName(row.room_id, row.to_id, roomNames, peerLabels) : "";
      const hay = [
        String(row.id),
        `#${row.id}`,
        row.from_id,
        fromLabel,
        row.to_id,
        toLabel,
        row.room_id ?? "",
        roomName,
        row.text,
        reason,
        row.delivery_state ?? "",
      ].join(" ").toLowerCase();
      return hay.includes(searchQuery);
    });

    const filteredQuarantinedRows = rawSort === "oldest"
      ? [...baseFilteredQuarantinedRows].sort((a, b) => a.row.sent_at.localeCompare(b.row.sent_at) || a.row.id - b.row.id)
      : baseFilteredQuarantinedRows;

    const quarantineSlice = filteredQuarantinedRows.slice(quarantineOffset, quarantineOffset + quarantineLimit);
    const quarantined = quarantineSlice.map(({ row, peer, reason }) => ({
      message_id: row.id,
      bot_id: row.to_id,
      to_id: row.to_id,
      to_label: (peer?.alias ?? "").trim() || row.to_id,
      from_id: row.from_id,
      from_alias: row.from_alias,
      from_label: (row.from_alias ?? "").trim() || peerLabels.get(row.from_id) || row.from_id,
      room_id: row.room_id,
      room_name: row.room_id ? resolveRoomName(row.room_id, row.to_id, roomNames, peerLabels) : null,
      preview: previewText(row.text),
      body: row.text,
      reason,
      delivery_state: row.delivery_state ?? (reason === "expired" ? "quarantined_expired" : "quarantined_overflow"),
      created_at: row.sent_at,
      sent_at: row.sent_at,
      age_sec: ageSecFromIso(row.sent_at, nowMs),
      status: peer?.status ?? "offline",
    }));

    return {
      ok: true,
      total: botRows.length,
      filtered_total: filteredBotRows.length,
      age_bucket: ageBucket,
      age_as_of_iso: effectiveAgeAsOfIso,
      limit,
      offset,
      has_more: offset + items.length < filteredBotRows.length,
      ids: filteredBotRows.map(({ row }) => row.id),
      online_bot_stuck_total: onlineBotStuckTotal,
      offline_bot_queued_total: offlineBotQueuedTotal,
      oldest_online_stuck_at: oldestOnlineStuckAt,
      oldest_online_stuck_item: oldestOnlineStuckItem,
      counts: {
        total: botRows.length,
        actionable_pending: reconCounts.actionable_pending,
        offline_waiting: reconCounts.offline_waiting,
        delivery_ack_unknown: reconCounts.delivery_ack_unknown,
        resolved_or_informational: reconCounts.resolved_or_informational,
        online_raw_total: onlineRawTotal,
        offline_raw_total: offlineRawTotal,
      },
      breakdown: {
        actionable_pending: {
          label: BOT_RECONCILIATION_LABELS.actionable_pending,
          count: reconCounts.actionable_pending,
          message_ids: reconIdsByClass.actionable_pending,
        },
        offline_waiting: {
          label: BOT_RECONCILIATION_LABELS.offline_waiting,
          count: reconCounts.offline_waiting,
          message_ids: reconIdsByClass.offline_waiting,
        },
        delivery_ack_unknown: {
          label: BOT_RECONCILIATION_LABELS.delivery_ack_unknown,
          count: reconCounts.delivery_ack_unknown,
          message_ids: reconIdsByClass.delivery_ack_unknown,
        },
        resolved_or_informational: {
          label: BOT_RECONCILIATION_LABELS.resolved_or_informational,
          count: reconCounts.resolved_or_informational,
          message_ids: reconIdsByClass.resolved_or_informational,
        },
      },
      reconciliation: {
        read_only: true as const,
        fresh_grace_sec: freshGraceSec,
        counts: reconCounts,
        ids_by_class: reconIdsByClass,
      },
      orphan_total: orphanRows.length,
      orphan_filtered_total: filteredOrphanRows.length,
      orphan_limit: orphanLimit,
      orphan_offset: orphanOffset,
      orphan_has_more: orphanOffset + orphans.length < filteredOrphanRows.length,
      orphan_ids: filteredOrphanRows.map((row) => row.id),
      quarantined_total: quarantinedRows.length,
      quarantined_filtered_total: filteredQuarantinedRows.length,
      quarantine_limit: quarantineLimit,
      quarantine_offset: quarantineOffset,
      quarantine_has_more: quarantineOffset + quarantined.length < filteredQuarantinedRows.length,
      quarantined_ids: filteredQuarantinedRows.map(({ row }) => row.id),
      by_bot,
      items,
      orphans,
      quarantined,
    };
  }

  function retryBotDelivery(rawBotId: string, body: Record<string, unknown>, opts?: { actorId?: string | null }) {
    if (body.confirm !== true) {
      throw new RequestValidationError("confirm: true is required to trigger bot delivery retry");
    }
    const cleanId = String(rawBotId ?? "").trim();
    if (!cleanId) throw new RequestValidationError("botId is required");
    const peer = deps.resolvePeer(cleanId) ?? deps.getPeer(cleanId);
    if (!peer) throw new PeerNotFoundError(`Bot peer ${cleanId} not found`);
    if ((peer.role ?? "").toLowerCase() === "human") {
      throw new RequestValidationError("Bot delivery retry cannot target a human peer");
    }

    const pendingRow = db.query(
      `SELECT COUNT(*) AS n, MIN(id) AS oldest_id FROM messages WHERE to_id = ? AND delivered = 0${activeDeliveryStateClause}`,
    ).get(peer.id) as { n: number; oldest_id: number | null } | null;
    const pendingCount = Number(pendingRow?.n ?? 0) || 0;
    const oldestId = pendingRow?.oldest_id ? Number(pendingRow.oldest_id) : null;

    if (deps.isPeerMuted(peer.id)) {
      return {
        ok: true,
        bot_id: peer.id,
        action: "offline_deferred" as const,
        pending_count: pendingCount,
        detail: "봇이 음소거(일시 정지) 상태여서 재전송을 보류했습니다. 음소거를 해제하면 메시지가 전달됩니다.",
      };
    }

    const nowMs = Date.now();
    const lastRetryMs = retryCooldownByBot.get(peer.id) ?? 0;
    const inCooldown = nowMs - lastRetryMs < RETRY_COOLDOWN_MS;

    const isOnlineOrSubscribed = peer.status === "online" || deps.hasActiveSseSubscriber(peer);
    if (isOnlineOrSubscribed) {
      if (!inCooldown) {
        retryCooldownByBot.set(peer.id, nowMs);
        deps.nudgePeerSse(peer);
        if (peer.kind === "service" && oldestId !== null) {
          deps.enqueueServiceDispatch(peer.id, oldestId);
        }
        deps.insertActivityEvent({
          kind: "queue_retry",
          objectKey: `queue:bot-delivery:${peer.id}`,
          roomId: `direct:${peer.id}`,
          actorId: opts?.actorId ?? "dashboard",
          summary: `봇 전달 재시도 알림: ${peer.alias || peer.id} (대기 ${pendingCount}건)`,
          payload: { bot_id: peer.id, action: "nudged", pending_count: pendingCount },
        });
      }
      return {
        ok: true,
        bot_id: peer.id,
        action: "nudged" as const,
        pending_count: pendingCount,
        detail: inCooldown
          ? "방금 재전송 알림을 보냈습니다(쿨다운 내 중복 무시). 미전달 메시지는 그대로 유지됩니다."
          : `온라인 봇(${peer.alias || peer.id})에 재전송 SSE wake 알림을 보냈습니다.`,
      };
    }

    if (deps.hasWakeHook(peer)) {
      if (!inCooldown) {
        retryCooldownByBot.set(peer.id, nowMs);
        const wake = deps.triggerWakeHookForPeer(peer);
        deps.insertActivityEvent({
          kind: "queue_retry",
          objectKey: `queue:bot-delivery:${peer.id}`,
          roomId: `direct:${peer.id}`,
          actorId: opts?.actorId ?? "dashboard",
          summary: `오프라인 봇 wake hook 호출: ${peer.alias || peer.id} (대기 ${pendingCount}건)`,
          payload: { bot_id: peer.id, action: "wake_dispatched", pending_count: pendingCount, detail: wake.detail },
        });
        return {
          ok: true,
          bot_id: peer.id,
          action: "wake_dispatched" as const,
          pending_count: pendingCount,
          detail: wake.detail,
        };
      }
      return {
        ok: true,
        bot_id: peer.id,
        action: "wake_dispatched" as const,
        pending_count: pendingCount,
        detail: "이미 wake 신호가 최근에 전송되었습니다(쿨다운 내 중복 무시).",
      };
    }

    return {
      ok: true,
      bot_id: peer.id,
      action: "offline_deferred" as const,
      pending_count: pendingCount,
      detail: `${peer.alias || peer.id}은(는) 현재 오프라인이며 설정된 wake hook이 없습니다. 봇이 다시 연결되면 대기 중인 ${pendingCount}건이 자동 전달됩니다.`,
    };
  }

  function dismissOrphans(
    body: Record<string, unknown>,
    opts?: { actorId?: string | null },
  ) {
    if (body.confirm !== true) {
      throw new RequestValidationError("confirm: true is required to dismiss orphan undelivered messages");
    }
    const hasIds = Object.prototype.hasOwnProperty.call(body, "ids") && body.ids !== undefined && body.ids !== null;
    let requestedIds: number[] = [];
    if (hasIds) {
      if (!Array.isArray(body.ids)) {
        throw new RequestValidationError("ids must be an array of positive integers");
      }
      if (body.ids.length > MAX_ACK_IDS) {
        throw new RequestValidationError(`ids cannot exceed ${MAX_ACK_IDS} items`);
      }
      const dedup = new Set<number>();
      for (const raw of body.ids) {
        if (typeof raw !== "number" || !Number.isInteger(raw) || raw <= 0) {
          throw new RequestValidationError("each id must be a positive integer");
        }
        dedup.add(raw);
      }
      requestedIds = [...dedup];
    }

    if (!hasDeliveryStateColumn) {
      return {
        ok: true as const,
        dismissed: 0,
        ids: [] as number[],
        remaining_orphans: 0,
      };
    }

    // Explicit terminal cancel keeps delivered = 0 so it is NEVER conflated with
    // a real bot ACK (delivered = 1).
    const result = db.transaction(() => {
      const transitioned: DeliveredTransition[] = [];
      if (hasIds) {
        for (let i = 0; i < requestedIds.length; i += ACK_CHUNK_SIZE) {
          const chunk = requestedIds.slice(i, i + ACK_CHUNK_SIZE);
          const idPh = chunk.map(() => "?").join(", ");
          const matched = db.query(
            `SELECT id, room_id, to_id FROM messages
             WHERE delivered = 0${activeDeliveryStateClause}
               AND to_id NOT IN (SELECT id FROM peers)
               AND id IN (${idPh})`,
          ).all(...chunk) as DeliveredTransition[];
          if (matched.length === 0) continue;
          db.run(
            `UPDATE messages SET delivery_state = 'dismissed'
             WHERE delivered = 0${activeDeliveryStateClause}
               AND to_id NOT IN (SELECT id FROM peers)
               AND id IN (${idPh})`,
            chunk,
          );
          for (const row of matched) transitioned.push(row);
        }
      } else {
        const allOrphans = db.query(
          `SELECT id, room_id, to_id FROM messages
           WHERE delivered = 0${activeDeliveryStateClause}
             AND to_id NOT IN (SELECT id FROM peers)
           ORDER BY id ASC`,
        ).all() as DeliveredTransition[];
        for (let i = 0; i < allOrphans.length; i += ACK_CHUNK_SIZE) {
          const chunkRows = allOrphans.slice(i, i + ACK_CHUNK_SIZE);
          const chunkIds = chunkRows.map((r) => r.id);
          const idPh = chunkIds.map(() => "?").join(", ");
          db.run(
            `UPDATE messages SET delivery_state = 'dismissed'
             WHERE delivered = 0${activeDeliveryStateClause}
               AND to_id NOT IN (SELECT id FROM peers)
               AND id IN (${idPh})`,
            chunkIds,
          );
          for (const row of chunkRows) transitioned.push(row);
        }
      }

      const remRow = db.query(
        `SELECT COUNT(*) AS n FROM messages
         WHERE delivered = 0${activeDeliveryStateClause}
           AND to_id NOT IN (SELECT id FROM peers)`,
      ).get() as { n: number } | null;
      const remainingOrphans = Number(remRow?.n ?? 0) || 0;

      if (transitioned.length > 0) {
        deps.insertActivityEvent({
          kind: "queue_orphan_dismiss",
          objectKey: "queue:orphans",
          roomId: null,
          actorId: opts?.actorId ?? "dashboard",
          summary: `레거시 · 미등록 대상 미전달 정리: ${transitioned.length}건`,
          payload: {
            mode: hasIds ? "ids" : "all",
            dismissed: transitioned.length,
            remaining_orphans: remainingOrphans,
            requested_count: hasIds ? requestedIds.length : null,
            sample_ids: transitioned.slice(0, 20).map((r) => r.id),
          },
        });
      }

      return { transitioned, remainingOrphans };
    })();

    // Explicit operator cancel/dismiss is NOT a bot ACK — NEVER emit broadcastMessagesDelivered.
    if (result.transitioned.length > 0) {
      deps.broadcastSnapshot();
    }

    return {
      ok: true as const,
      dismissed: result.transitioned.length,
      ids: result.transitioned.map((r) => r.id),
      remaining_orphans: result.remainingOrphans,
    };
  }

  function parseOptionalPositiveIds(body: Record<string, unknown>): { hasIds: boolean; ids: number[] } {
    const hasIds = Object.prototype.hasOwnProperty.call(body, "ids") && body.ids !== undefined && body.ids !== null;
    if (!hasIds) return { hasIds: false, ids: [] };
    if (!Array.isArray(body.ids)) {
      throw new RequestValidationError("ids must be an array of positive integers");
    }
    if (body.ids.length > MAX_ACK_IDS) {
      throw new RequestValidationError(`ids cannot exceed ${MAX_ACK_IDS} items`);
    }
    const dedup = new Set<number>();
    for (const raw of body.ids) {
      if (typeof raw !== "number" || !Number.isInteger(raw) || raw <= 0) {
        throw new RequestValidationError("each id must be a positive integer");
      }
      dedup.add(raw);
    }
    return { hasIds: true, ids: [...dedup] };
  }

  function restoreQuarantinedBotMessages(
    body: Record<string, unknown>,
    opts?: { actorId?: string | null },
  ) {
    if (body.confirm !== true) {
      throw new RequestValidationError("confirm: true is required to restore quarantined bot messages");
    }
    const { hasIds, ids: requestedIds } = parseOptionalPositiveIds(body);
    if (!hasDeliveryStateColumn) {
      return {
        ok: true as const,
        restored: 0,
        ids: [] as number[],
        affected_bots: [] as string[],
        remaining_quarantined: 0,
      };
    }

    const result = db.transaction(() => {
      const restored: DeliveredTransition[] = [];
      if (hasIds) {
        for (let i = 0; i < requestedIds.length; i += ACK_CHUNK_SIZE) {
          const chunk = requestedIds.slice(i, i + ACK_CHUNK_SIZE);
          const idPh = chunk.map(() => "?").join(", ");
          const matched = db.query(
            `SELECT id, room_id, to_id FROM messages
             WHERE delivered = 0
               AND delivery_state IN ('quarantined_expired', 'quarantined_overflow')
               AND id IN (${idPh})`,
          ).all(...chunk) as DeliveredTransition[];
          if (matched.length === 0) continue;
          db.run(
            `UPDATE messages SET delivery_state = '${RESTORED_PENDING_DELIVERY_STATE}'
             WHERE delivered = 0
               AND delivery_state IN ('quarantined_expired', 'quarantined_overflow')
               AND id IN (${idPh})`,
            chunk,
          );
          for (const row of matched) restored.push(row);
        }
      } else {
        const allQuarantined = db.query(
          `SELECT id, room_id, to_id FROM messages
           WHERE delivered = 0
             AND delivery_state IN ('quarantined_expired', 'quarantined_overflow')
           ORDER BY id ASC`,
        ).all() as DeliveredTransition[];
        for (let i = 0; i < allQuarantined.length; i += ACK_CHUNK_SIZE) {
          const chunkRows = allQuarantined.slice(i, i + ACK_CHUNK_SIZE);
          const chunkIds = chunkRows.map((r) => r.id);
          const idPh = chunkIds.map(() => "?").join(", ");
          db.run(
            `UPDATE messages SET delivery_state = '${RESTORED_PENDING_DELIVERY_STATE}'
             WHERE delivered = 0
               AND delivery_state IN ('quarantined_expired', 'quarantined_overflow')
               AND id IN (${idPh})`,
            chunkIds,
          );
          for (const row of chunkRows) restored.push(row);
        }
      }

      const remRow = db.query(
        `SELECT COUNT(*) AS n FROM messages
         WHERE delivered = 0
           AND delivery_state IN ('quarantined_expired', 'quarantined_overflow')`,
      ).get() as { n: number } | null;
      const remainingQuarantined = Number(remRow?.n ?? 0) || 0;
      const affectedBots = [...new Set(restored.map((r) => r.to_id))];

      if (restored.length > 0) {
        deps.insertActivityEvent({
          kind: "bot_outbox_quarantine_restore",
          objectKey: affectedBots.length === 1 ? `queue:bot-quarantine:${affectedBots[0]}` : "queue:bot-quarantine",
          roomId: affectedBots.length === 1 ? `direct:${affectedBots[0]}` : null,
          actorId: opts?.actorId ?? "dashboard",
          summary: `봇 격리 메시지 복구 (전달 대기 큐 복귀): ${restored.length}건`,
          payload: {
            mode: hasIds ? "ids" : "all",
            restored: restored.length,
            remaining_quarantined: remainingQuarantined,
            affected_bots: affectedBots,
            restored_ids: restored.map((r) => r.id),
          },
        });
      }

      return { restored, affectedBots, remainingQuarantined };
    })();

    if (result.restored.length > 0) {
      for (const botId of result.affectedBots) {
        const peer = deps.getPeer(botId);
        if (peer && !deps.isPeerMuted(peer.id) && (peer.status === "online" || deps.hasActiveSseSubscriber(peer))) {
          deps.nudgePeerSse(peer);
        }
      }
      deps.broadcastSnapshot();
    }

    return {
      ok: true as const,
      restored: result.restored.length,
      ids: result.restored.map((r) => r.id),
      affected_bots: result.affectedBots,
      remaining_quarantined: result.remainingQuarantined,
    };
  }

  function dismissQuarantinedBotMessages(
    body: Record<string, unknown>,
    opts?: { actorId?: string | null },
  ) {
    if (body.confirm !== true) {
      throw new RequestValidationError("confirm: true is required to dismiss quarantined bot messages");
    }
    const { hasIds, ids: requestedIds } = parseOptionalPositiveIds(body);
    if (!hasDeliveryStateColumn) {
      return {
        ok: true as const,
        dismissed: 0,
        ids: [] as number[],
        remaining_quarantined: 0,
      };
    }

    const result = db.transaction(() => {
      const dismissed: DeliveredTransition[] = [];
      if (hasIds) {
        for (let i = 0; i < requestedIds.length; i += ACK_CHUNK_SIZE) {
          const chunk = requestedIds.slice(i, i + ACK_CHUNK_SIZE);
          const idPh = chunk.map(() => "?").join(", ");
          const matched = db.query(
            `SELECT id, room_id, to_id FROM messages
             WHERE delivered = 0
               AND delivery_state IN ('quarantined_expired', 'quarantined_overflow')
               AND id IN (${idPh})`,
          ).all(...chunk) as DeliveredTransition[];
          if (matched.length === 0) continue;
          // Explicit terminal cancel keeps delivered = 0 (distinct from real bot ACK delivered = 1).
          db.run(
            `UPDATE messages SET delivery_state = 'dismissed'
             WHERE delivered = 0
               AND delivery_state IN ('quarantined_expired', 'quarantined_overflow')
               AND id IN (${idPh})`,
            chunk,
          );
          for (const row of matched) dismissed.push(row);
        }
      } else {
        const allQuarantined = db.query(
          `SELECT id, room_id, to_id FROM messages
           WHERE delivered = 0
             AND delivery_state IN ('quarantined_expired', 'quarantined_overflow')
           ORDER BY id ASC`,
        ).all() as DeliveredTransition[];
        for (let i = 0; i < allQuarantined.length; i += ACK_CHUNK_SIZE) {
          const chunkRows = allQuarantined.slice(i, i + ACK_CHUNK_SIZE);
          const chunkIds = chunkRows.map((r) => r.id);
          const idPh = chunkIds.map(() => "?").join(", ");
          db.run(
            `UPDATE messages SET delivery_state = 'dismissed'
             WHERE delivered = 0
               AND delivery_state IN ('quarantined_expired', 'quarantined_overflow')
               AND id IN (${idPh})`,
            chunkIds,
          );
          for (const row of chunkRows) dismissed.push(row);
        }
      }

      const remRow = db.query(
        `SELECT COUNT(*) AS n FROM messages
         WHERE delivered = 0
           AND delivery_state IN ('quarantined_expired', 'quarantined_overflow')`,
      ).get() as { n: number } | null;
      const remainingQuarantined = Number(remRow?.n ?? 0) || 0;

      if (dismissed.length > 0) {
        deps.insertActivityEvent({
          kind: "bot_outbox_quarantine_dismiss",
          objectKey: "queue:bot-quarantine",
          roomId: null,
          actorId: opts?.actorId ?? "dashboard",
          summary: `봇 격리 메시지 운영자 명시 취소: ${dismissed.length}건 (원문 보존)`,
          payload: {
            mode: hasIds ? "ids" : "all",
            dismissed: dismissed.length,
            remaining_quarantined: remainingQuarantined,
            sample_ids: dismissed.slice(0, 20).map((r) => r.id),
          },
        });
      }

      return { dismissed, remainingQuarantined };
    })();

    // Explicit operator cancellation is NOT a bot ACK — NEVER emit broadcastMessagesDelivered.
    if (result.dismissed.length > 0) {
      deps.broadcastSnapshot();
    }

    return {
      ok: true as const,
      dismissed: result.dismissed.length,
      ids: result.dismissed.map((r) => r.id),
      remaining_quarantined: result.remainingQuarantined,
    };
  }

  function sweepBotOutbox(
    nowMs = Date.now(),
    opts?: { targetIds?: string[]; reason?: string; skipBroadcastSnapshot?: boolean },
  ): OutboxSweepResult {
    const emptyResult: OutboxSweepResult = {
      quarantined_expired_count: 0,
      quarantined_overflow_count: 0,
      total_quarantined: 0,
      quarantined_expired_ids: [],
      quarantined_overflow_ids: [],
      affected_bots: [],
    };
    const ttlHours = parseBotOutboxTtlHours();
    const maxPerBot = parseBotOutboxMaxPerBot();
    if ((ttlHours <= 0 && maxPerBot <= 0) || !hasDeliveryStateColumn) {
      return emptyResult;
    }

    let scopedPeerIds: string[] | null = null;
    if (opts?.targetIds !== undefined) {
      scopedPeerIds = [...new Set(opts.targetIds.map((id) => String(id ?? "").trim()).filter(Boolean))];
      if (scopedPeerIds.length === 0) return emptyResult;
    }

    const reason = opts?.reason ?? "sweep";
    const selectFields = [
      "id",
      "from_id",
      "to_id",
      "text",
      "room_id",
      "sent_at",
      "from_kind",
      hasReplyToIdColumn ? "reply_to_id" : "NULL AS reply_to_id",
      hasDeliveryStateColumn ? "delivery_state" : "NULL AS delivery_state",
    ].join(", ");

    const result = db.transaction(() => {
      type SweepPeerRow = {
        id: string;
        role: string | null;
        status: string;
        backend_status: string | null;
      };
      const allPeers = db.query(
        "SELECT id, role, status, backend_status FROM peers",
      ).all() as SweepPeerRow[];
      const humanIds = new Set<string>();
      const scopedSet = scopedPeerIds !== null ? new Set(scopedPeerIds) : null;
      const peerById = new Map<string, SweepPeerRow>();
      const botIds: string[] = [];

      for (const peer of allPeers) {
        if ((peer.role ?? "").toLowerCase() === "human") {
          humanIds.add(peer.id);
          continue;
        }
        if (scopedSet !== null && !scopedSet.has(peer.id)) continue;
        peerById.set(peer.id, peer);
        botIds.push(peer.id);
      }

      if (botIds.length === 0) {
        return {
          expiredRows: [] as DeliveredTransition[],
          overflowRows: [] as DeliveredTransition[],
          affectedBots: [] as string[],
        };
      }

      type PendingOutboxRow = OutboxQuarantineCandidateRow & { sent_at: string };
      const pendingByBot = new Map<string, PendingOutboxRow[]>();
      for (let i = 0; i < botIds.length; i += ACK_CHUNK_SIZE) {
        const chunk = botIds.slice(i, i + ACK_CHUNK_SIZE);
        const ph = chunk.map(() => "?").join(", ");
        const rows = db.query(
          `SELECT ${selectFields} FROM messages
           WHERE delivered = 0
             AND COALESCE(delivery_state, '') NOT IN ('quarantined_expired', 'quarantined_overflow', 'dismissed')
             AND to_id IN (${ph})
           ORDER BY id ASC`,
        ).all(...chunk) as PendingOutboxRow[];
        for (const row of rows) {
          let list = pendingByBot.get(row.to_id);
          if (!list) {
            list = [];
            pendingByBot.set(row.to_id, list);
          }
          list.push(row);
        }
      }

      const expiredRows: DeliveredTransition[] = [];
      const overflowRows: DeliveredTransition[] = [];
      const affectedBotSet = new Set<string>();
      const cutoffMs = ttlHours > 0 ? nowMs - ttlHours * 3_600_000 : null;

      for (const [botId, rows] of pendingByBot.entries()) {
        const peer = peerById.get(botId);
        if (!peer) continue;
        const freshRows: Array<{ row: PendingOutboxRow; sentMs: number; quarantinable: boolean }> = [];
        for (const row of rows) {
          const sentMs = Date.parse(row.sent_at);
          // Operator-restored rows (`delivery_state = 'restored_pending'`) are
          // durably protected on the row itself and MUST NEVER be re-quarantined.
          const quarantinable =
            String(row.delivery_state ?? "").trim() !== RESTORED_PENDING_DELIVERY_STATE
            && isAutoQuarantinableEphemeralMessage(row, humanIds);
          if (quarantinable && cutoffMs !== null && Number.isFinite(sentMs) && sentMs < cutoffMs) {
            expiredRows.push({ id: row.id, room_id: row.room_id, to_id: row.to_id });
            affectedBotSet.add(botId);
          } else {
            freshRows.push({
              row,
              sentMs: Number.isFinite(sentMs) ? sentMs : 0,
              quarantinable,
            });
          }
        }

        const isOfflineOrDegraded =
          peer.status !== "online"
          || String(peer.backend_status ?? "").trim().toLowerCase() === "degraded";
        if (maxPerBot > 0 && isOfflineOrDegraded && freshRows.length > maxPerBot) {
          // Only quarantine eligible non-critical/ephemeral messages (oldest first).
          // Protected messages (CEO/human, approvals, replies, task rooms, regular messages)
          // are NEVER auto-quarantined even if total exceeds maxPerBot.
          const excessCount = freshRows.length - maxPerBot;
          const eligibleOverflow = freshRows
            .filter((entry) => entry.quarantinable)
            .sort((a, b) => (a.sentMs - b.sentMs) || (a.row.id - b.row.id));
          for (const overflow of eligibleOverflow.slice(0, excessCount)) {
            overflowRows.push({
              id: overflow.row.id,
              room_id: overflow.row.room_id,
              to_id: overflow.row.to_id,
            });
            affectedBotSet.add(botId);
          }
        }
      }

      // Recoverable quarantine: ALWAYS keep delivered = 0 so no message is ever
      // falsely marked as bot-ACKed.
      const quarantineBatch = (rows: DeliveredTransition[], state: "quarantined_expired" | "quarantined_overflow") => {
        for (let i = 0; i < rows.length; i += ACK_CHUNK_SIZE) {
          const chunk = rows.slice(i, i + ACK_CHUNK_SIZE).map((r) => r.id);
          const ph = chunk.map(() => "?").join(", ");
          db.run(
            `UPDATE messages SET delivery_state = ?
             WHERE delivered = 0
               AND COALESCE(delivery_state, '') NOT IN ('quarantined_expired', 'quarantined_overflow', 'dismissed', '${RESTORED_PENDING_DELIVERY_STATE}')
               AND id IN (${ph})`,
            [state, ...chunk],
          );
        }
      };

      if (expiredRows.length > 0) quarantineBatch(expiredRows, "quarantined_expired");
      if (overflowRows.length > 0) quarantineBatch(overflowRows, "quarantined_overflow");

      const affectedBots = [...affectedBotSet];
      if (expiredRows.length > 0 || overflowRows.length > 0) {
        deps.insertActivityEvent({
          kind: "bot_outbox_quarantined",
          objectKey: affectedBots.length === 1 ? `queue:bot-outbox:${affectedBots[0]}` : "queue:bot-outbox",
          roomId: affectedBots.length === 1 ? `direct:${affectedBots[0]}` : null,
          actorId: "system",
          summary: `봇 아웃박스 비핵심 격리 (${reason}): 만료 ${expiredRows.length}건, 초과 ${overflowRows.length}건 (복구 가능)`,
          payload: {
            reason,
            quarantined_expired_count: expiredRows.length,
            quarantined_overflow_count: overflowRows.length,
            ttl_hours: ttlHours,
            max_per_bot: maxPerBot,
            recoverable: true,
            affected_bots: affectedBots,
            sample_expired_ids: expiredRows.slice(0, 20).map((r) => r.id),
            sample_overflow_ids: overflowRows.slice(0, 20).map((r) => r.id),
          },
        });
      }

      return { expiredRows, overflowRows, affectedBots };
    })();

    const totalQuarantined = result.expiredRows.length + result.overflowRows.length;
    // NEVER call deps.broadcastMessagesDelivered — quarantined messages have delivered = 0
    // and were NOT ACKed by any bot. Only refresh dashboard snapshot.
    if (totalQuarantined > 0 && !opts?.skipBroadcastSnapshot) {
      deps.broadcastSnapshot();
    }

    return {
      quarantined_expired_count: result.expiredRows.length,
      quarantined_overflow_count: result.overflowRows.length,
      total_quarantined: totalQuarantined,
      quarantined_expired_ids: result.expiredRows.map((r) => r.id),
      quarantined_overflow_ids: result.overflowRows.map((r) => r.id),
      affected_bots: result.affectedBots,
    };
  }

  function getOutboxRollbackReadiness(): OutboxRollbackReadiness {
    const byState: OutboxRollbackStateBreakdown = {
      dismissed: 0,
      quarantined_expired: 0,
      quarantined_overflow: 0,
    };
    if (hasDeliveryStateColumn) {
      const rows = db.query(
        `SELECT delivery_state AS state, COUNT(*) AS n
         FROM messages
         WHERE delivered = 0
           AND COALESCE(delivery_state, '') IN ('dismissed', 'quarantined_expired', 'quarantined_overflow')
         GROUP BY delivery_state`,
      ).all() as Array<{ state: string; n: number }>;
      for (const row of rows) {
        const count = Number(row.n ?? 0) || 0;
        if (row.state === "dismissed") byState.dismissed = count;
        else if (row.state === "quarantined_expired") byState.quarantined_expired = count;
        else if (row.state === "quarantined_overflow") byState.quarantined_overflow = count;
      }
    }

    const sealedByState: OutboxRollbackStateBreakdown = {
      dismissed: 0,
      quarantined_expired: 0,
      quarantined_overflow: 0,
    };
    const fenceTableExists = Boolean(
      db.query(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'outbox_rollback_fence'",
      ).get(),
    );
    if (fenceTableExists) {
      const fenceRows = db.query(
        `SELECT original_delivery_state AS state, COUNT(*) AS n
         FROM outbox_rollback_fence
         GROUP BY original_delivery_state`,
      ).all() as Array<{ state: string; n: number }>;
      for (const row of fenceRows) {
        const count = Number(row.n ?? 0) || 0;
        if (row.state === "dismissed") sealedByState.dismissed = count;
        else if (row.state === "quarantined_expired") sealedByState.quarantined_expired = count;
        else if (row.state === "quarantined_overflow") sealedByState.quarantined_overflow = count;
      }
    }

    const unsealedTotal =
      byState.dismissed + byState.quarantined_expired + byState.quarantined_overflow;
    const sealedTotal =
      sealedByState.dismissed + sealedByState.quarantined_expired + sealedByState.quarantined_overflow;
    const legacyRollbackSafe = unsealedTotal === 0;

    const emergencyFenceLimitation =
      "Emergency delivery-only fence: while sealed, a downgraded pre-#527 legacy broker sees fenced rows as delivered=1 in delivery/unanswered stats until unsealed on #527+. Forward-fix or a delivery_state-aware compatibility broker is strongly preferred.";

    return {
      ok: true,
      legacy_rollback_safe: legacyRollbackSafe,
      unsealed_non_active_count: unsealedTotal,
      by_state: byState,
      sealed_count: sealedTotal,
      sealed_by_state: sealedByState,
      recommended_path: "forward_fix_or_delivery_state_compat_broker",
      emergency_fence_limitation: emergencyFenceLimitation,
      recommended_action: !legacyRollbackSafe
        ? "Strongly prefer forward-fix or a delivery_state-aware compatibility broker. Only if an emergency downgrade to a pre-#527 broker is unavoidable: note that `seal` is an emergency delivery-only fence (the downgraded legacy broker will see sealed rows as delivered=1 in delivery/unanswered stats until unsealed). Stop the broker, back up the SQLite DB, run `python3 scripts/outbox_rollback_preflight.py --db <db_path> seal --confirm-service-stopped-and-backed-up`, and later run `unseal --confirm-service-stopped-and-backed-up` when returning to #527+."
        : (sealedTotal > 0
          ? "Database has active emergency delivery-only rollback fence entries (seen as delivered=1 by a downgraded legacy broker). When returning to #527+, stop the broker, back up the SQLite DB, and run `python3 scripts/outbox_rollback_preflight.py --db <db_path> unseal --confirm-service-stopped-and-backed-up` to atomically CAS-verify and restore exact dismissed/quarantined states."
          : "No unsealed dismissed/quarantined rows with delivered=0; strongly prefer forward-fix or a delivery_state-aware compatibility broker."),
    };
  }

  return {
    getHumanPeers,
    resolveHumanScope,
    getHumanUnread,
    getHumanUnreadSummary,
    ackHumanUnread,
    getBotDelivery,
    retryBotDelivery,
    dismissOrphans,
    restoreQuarantinedBotMessages,
    dismissQuarantinedBotMessages,
    sweepBotOutbox,
    getOutboxRollbackReadiness,
  };
}
