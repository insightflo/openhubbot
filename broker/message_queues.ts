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
}

const ACTION_TEXT_RE = /\[(승인요청|승인 필요|결정 필요|확인 필요|장애)\]/;
const TASK_ACTION_TEXT_RE = /\[(업무 검토|검토 요청)\]/;
const TASK_ROOM_CUE_RE = /(승인|확인|검토|결정)/;
const SILENT_ROUTINE_ACTION_GUARD_RE = /\[(승인요청|승인\s*필요|결정\s*필요|확인\s*필요|업무\s*검토|검토\s*요청|장애)\]/;
const SILENT_ROUTINE_NEGATIVE_GUARD_RE =
  /실패|오류|에러|장애|복구|누락|경고|주의|만료|초과|중단|확인\s*필요|조치|승인|결정|긴급|문제|이상\s*발견|비정상|⚠️|⚠|❌|🚨|\b(?:error|fail(?:ed|ure)?|exception|timeout|incident|recover(?:y)?|missing|alert|critical|warning|urgent)\b/i;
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
const ACK_CHUNK_SIZE = 100;
const MAX_ACK_IDS = 10_000;
const RETRY_COOLDOWN_MS = 15_000;

function isPlainRecord(raw: unknown): raw is Record<string, unknown> {
  return raw !== null && typeof raw === "object" && !Array.isArray(raw);
}

function hasNonEmptyRoutineId(value: unknown): boolean {
  if (typeof value === "string") return value.trim().length > 0;
  if (typeof value === "number") return Number.isFinite(value) && value > 0;
  return false;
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

/**
 * Validates explicit, trusted structured routine metadata for a no-change
 * `changes_only` routine execution. Bare `silent: true` is NEVER accepted.
 */
export function hasTrustedSilentRoutineMetadata(rawMeta: Record<string, unknown> | null | undefined): boolean {
  if (!isPlainRecord(rawMeta)) return false;
  const nestedRoutine = isPlainRecord(rawMeta.routine) ? rawMeta.routine : null;
  const merged: Record<string, unknown> = nestedRoutine ? { ...nestedRoutine, ...rawMeta } : rawMeta;

  for (const src of nestedRoutine ? [rawMeta, nestedRoutine] : [rawMeta]) {
    if (src.decision_needed === true || src.daily_briefing === true || src.notify === true) return false;
    const srcKind = typeof src.kind === "string" ? src.kind.trim().toLowerCase() : "";
    if (srcKind === "daily_briefing" || srcKind === "decision") return false;
    const srcRoutineKind = typeof src.routine_kind === "string" ? src.routine_kind.trim().toLowerCase() : "";
    if (srcRoutineKind === "daily_briefing") return false;
  }

  const routineKind = typeof merged.routine_kind === "string" ? merged.routine_kind.trim().toLowerCase() : "";
  const hasRoutineContext =
    hasNonEmptyRoutineId(merged.routine_id)
    || hasNonEmptyRoutineId(merged.routine_run_id)
    || hasNonEmptyRoutineId(merged.schedule_id)
    || (routineKind.length > 0 && routineKind !== "daily_briefing");
  if (!hasRoutineContext) return false;

  const policy = typeof merged.notify_policy === "string" ? merged.notify_policy.trim().toLowerCase() : "";
  if (policy !== "changes_only") return false;

  const routineStatus = typeof merged.routine_status === "string" ? merged.routine_status.trim().toLowerCase() : "";
  const rawStatus = typeof merged.status === "string" ? merged.status.trim().toLowerCase() : "";
  if (routineStatus && !ALLOWED_NON_ERROR_ROUTINE_STATUSES.has(routineStatus)) return false;
  if (rawStatus && !ALLOWED_NON_ERROR_ROUTINE_STATUSES.has(rawStatus)) return false;

  if (merged.changed === true || merged.no_change === false) return false;
  return (
    merged.changed === false
    || merged.no_change === true
    || routineStatus === "no_change"
    || routineStatus === "silent"
  );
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
 * guard AND explicit structured routine execution context + policy + no-change
 * outcome. Bare `{text, silent: true}` ALWAYS returns `false`.
 */
export function isSilentRoutineCompletionPayload(rawBody: Record<string, unknown>, text: string): boolean {
  if (hasSilentRoutineNegativeCue(text)) return false;
  return hasTrustedSilentRoutineMetadata(rawBody);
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
    if (storedMeta && hasTrustedSilentRoutineMetadata(storedMeta)) {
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
    const rawKind = (searchParams.get("kind") ?? "all").trim().toLowerCase() || "all";
    if (rawKind !== "all" && rawKind !== "action" && rawKind !== "info" && rawKind !== "silent") {
      throw new RequestValidationError("kind must be one of all, action, info, silent");
    }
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
       WHERE delivered = 0 AND to_id IN (${ph})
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

    const filtered = rawKind === "all"
      ? classified
      : rawKind === "action"
        ? classified.filter((entry) => entry.requires_action)
        : rawKind === "silent"
          ? classified.filter((entry) => entry.is_silent_routine)
          : classified.filter((entry) => !entry.requires_action);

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
        human_peer_id: null,
      };
    }
    const ph = humanPeerIds.map(() => "?").join(", ");
    const rows = db.query(
      `SELECT ${messageSelectCols}
       FROM messages
       WHERE delivered = 0 AND to_id IN (${ph})`,
    ).all(...humanPeerIds) as RawUndeliveredRow[];
    const sets = loadActionClassifierSets();
    let actionCount = 0;
    let silentRoutineCount = 0;
    let oldestActionAt: string | null = null;
    for (const row of rows) {
      const cls = classifyHumanUnreadAction(row, sets);
      if (cls.requires_action) {
        actionCount += 1;
        if (!oldestActionAt || row.sent_at < oldestActionAt) oldestActionAt = row.sent_at;
      }
      if (cls.is_silent_routine) silentRoutineCount += 1;
    }
    return {
      total: rows.length,
      action_count: actionCount,
      info_count: rows.length - actionCount,
      silent_routine_count: silentRoutineCount,
      actionable_total: Math.max(0, rows.length - silentRoutineCount),
      oldest_action_at: oldestActionAt,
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
         WHERE delivered = 0 AND to_id IN (${humanPh0})`,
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
         WHERE delivered = 0 AND to_id IN (${humanPh})${upToId !== null ? " AND id <= ?" : ""}`,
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
           WHERE delivered = 0 AND to_id IN (${humanPh}) AND id IN (${idPh})`,
        ).all(...humanPeerIds, ...chunk) as DeliveredTransition[];
        if (matched.length === 0) continue;
        db.run(
          `UPDATE messages SET delivered = 1
           WHERE delivered = 0 AND to_id IN (${humanPh}) AND id IN (${idPh})`,
          [...humanPeerIds, ...chunk],
        );
        for (const row of matched) transitioned.push(row);
      }

      const remRow = db.query(
        `SELECT COUNT(*) AS n FROM messages WHERE delivered = 0 AND to_id IN (${humanPh})`,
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
    const botIdFilter = (searchParams?.get("bot_id") ?? "").trim() || null;
    const rawStatus = (searchParams?.get("status") ?? "all").trim().toLowerCase() || "all";
    if (rawStatus !== "all" && rawStatus !== "online" && rawStatus !== "offline") {
      throw new RequestValidationError("status must be one of all, online, offline");
    }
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

    const undeliveredRows = db.query(
      `SELECT id, from_id, to_id, text, sent_at, from_alias, from_kind, room_id
       FROM messages
       WHERE delivered = 0
       ORDER BY sent_at DESC, id DESC`,
    ).all() as RawUndeliveredRow[];

    const botRows: Array<{ row: RawUndeliveredRow; peer: QueuePeerRow }> = [];
    const orphanRows: RawUndeliveredRow[] = [];

    for (const row of undeliveredRows) {
      if (humanIds.has(row.to_id)) continue;
      const targetPeer = peerMap.get(row.to_id);
      if (!targetPeer) {
        orphanRows.push(row);
        continue;
      }
      botRows.push({ row, peer: targetPeer });
    }

    let onlineBotStuckTotal = 0;
    let offlineBotQueuedTotal = 0;
    let oldestOnlineStuckAt: string | null = null;

    const byBotMap = new Map<string, {
      bot_id: string;
      bot_label: string;
      status: string;
      offline_since: string | null;
      backend_status: string | null;
      backend_error: string | null;
      count: number;
      oldest_at: string;
      can_retry: boolean;
      retry_policy_note: string;
    }>();

    for (const { row, peer } of botRows) {
      const isOnline = peer.status === "online";
      if (isOnline) {
        onlineBotStuckTotal += 1;
        if (!oldestOnlineStuckAt || row.sent_at < oldestOnlineStuckAt) oldestOnlineStuckAt = row.sent_at;
      } else {
        offlineBotQueuedTotal += 1;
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
          oldest_at: row.sent_at,
          can_retry: canRetry,
          retry_policy_note: retryPolicyNote,
        });
      } else {
        existing.count += 1;
        if (row.sent_at < existing.oldest_at) existing.oldest_at = row.sent_at;
      }
    }

    const filteredBotRows = botRows.filter(({ peer }) => {
      if (botIdFilter && peer.id !== botIdFilter) return false;
      if (rawStatus === "online" && peer.status !== "online") return false;
      if (rawStatus === "offline" && peer.status === "online") return false;
      return true;
    });

    const by_bot = [...byBotMap.values()]
      .filter((entry) => {
        if (botIdFilter && entry.bot_id !== botIdFilter) return false;
        if (rawStatus === "online" && entry.status !== "online") return false;
        if (rawStatus === "offline" && entry.status === "online") return false;
        return true;
      })
      .sort((a, b) => b.count - a.count || a.oldest_at.localeCompare(b.oldest_at));

    const pageRows = filteredBotRows.slice(offset, offset + limit);
    const items = pageRows.map(({ row, peer }) => ({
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
    }));

    const orphanSlice = orphanRows.slice(orphanOffset, orphanOffset + orphanLimit);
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

    return {
      ok: true,
      total: botRows.length,
      filtered_total: filteredBotRows.length,
      limit,
      offset,
      has_more: offset + items.length < filteredBotRows.length,
      ids: filteredBotRows.map(({ row }) => row.id),
      online_bot_stuck_total: onlineBotStuckTotal,
      offline_bot_queued_total: offlineBotQueuedTotal,
      oldest_online_stuck_at: oldestOnlineStuckAt,
      orphan_total: orphanRows.length,
      orphan_limit: orphanLimit,
      orphan_offset: orphanOffset,
      orphan_has_more: orphanOffset + orphans.length < orphanRows.length,
      orphan_ids: orphanRows.map((row) => row.id),
      by_bot,
      items,
      orphans,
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
      "SELECT COUNT(*) AS n, MIN(id) AS oldest_id FROM messages WHERE to_id = ? AND delivered = 0",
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

  return {
    getHumanPeers,
    resolveHumanScope,
    getHumanUnread,
    getHumanUnreadSummary,
    ackHumanUnread,
    getBotDelivery,
    retryBotDelivery,
  };
}
