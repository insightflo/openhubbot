/**
 * HubBot daily briefing queue (`hubbot_briefing_items`).
 *
 * Non-urgent proactive bot messages (quieted by `focus` / `decisions` notify
 * modes), unsolicited bot-report digests without a user-initiated origin room,
 * and `notify_policy='briefing'` routine summaries are stored here instead of
 * interrupting the CEO immediately.
 *
 * Zero external dependencies: uses Bun's built-in `bun:sqlite`.
 *
 * Licensed under AGPL-3.0 (see LICENSE).
 */

import type { Database } from "bun:sqlite";

export type BriefingItemKind = "report" | "approval_mention" | "blocker" | "digest" | "routine";

export const HUBBOT_BRIEFING_KINDS: readonly BriefingItemKind[] = Object.freeze([
  "report",
  "approval_mention",
  "blocker",
  "digest",
  "routine",
]);

const BRIEFING_KIND_SET = new Set<string>(HUBBOT_BRIEFING_KINDS);

export const BRIEFING_DEFAULT_HUB_ID = "default";
export const BRIEFING_TITLE_MAX = 160;
export const BRIEFING_SUMMARY_MAX = 600;
export const BRIEFING_DEDUP_KEY_MAX = 240;
/** One day of items must fit, or the oldest ones would wait forever. */
export const BRIEFING_DEFAULT_LIST_LIMIT = 100;
export const BRIEFING_MAX_LIST_LIMIT = 100;
export const BRIEFING_MAX_ACK_IDS = 500;
/** Unread items leave the queue after two briefings; the original message stays in its room. */
export const BRIEFING_PENDING_TTL_MS = 48 * 60 * 60_000;
/**
 * Items at this priority or above are questions only a person can answer. The
 * briefing never leaves one out: what it does not ask today waits for the next one
 * (Rust `BRIEFING_MUST_ASK`).
 */
export const BRIEFING_QUESTION_PRIORITY = 10;
/** A question may have to wait for its turn, so it outlives a report. */
export const BRIEFING_QUESTION_TTL_MS = 7 * 86_400_000;
/**
 * A question that runs out this soon goes first (Rust `BRIEFING_LAST_CALL_MS`). A question about a date
 * stays in the queue two days past it, so four days here means the day before the date at the latest.
 */
export const BRIEFING_LAST_CALL_MS = 4 * 86_400_000;
export const BRIEFING_PROCESSED_TTL_MS = 14 * 86_400_000;
export const BRIEFING_RETRY_DELAY_MS = 15 * 60_000;
export const BRIEFING_MAX_RETRIES = 3;

export interface BriefingItemRow {
  id: number;
  hub_id: string;
  bot_id: string | null;
  source_room_id: string | null;
  source_message_id: number | null;
  kind: BriefingItemKind;
  priority: number;
  title: string;
  summary: string;
  dedup_key: string;
  created_at: number;
  expires_at: number | null;
  processed_at: number | null;
  processed_run_id: number | null;
  posted_message_id: number | null;
}

export interface EnqueueBriefingItemInput {
  hub_id?: string | null;
  bot_id?: string | null;
  source_room_id?: string | null;
  source_message_id?: number | null;
  kind: string;
  priority?: number | null;
  title: string;
  summary?: string | null;
  dedup_key?: string | null;
  expires_at?: number | null;
}

export interface ListPendingBriefingResult {
  items: BriefingItemRow[];
  overflow_count: number;
  total_pending: number;
}

export class HubBotBriefingError extends Error {
  constructor(
    message: string,
    readonly status: number = 400,
    readonly code: string = "invalid_request",
  ) {
    super(message);
    this.name = "HubBotBriefingError";
  }
}

export function ensureHubBotBriefingSchema(db: Database): void {
  db.run(`
    CREATE TABLE IF NOT EXISTS hubbot_briefing_items (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      hub_id TEXT NOT NULL DEFAULT 'default',
      bot_id TEXT,
      source_room_id TEXT,
      source_message_id INTEGER,
      kind TEXT NOT NULL,
      priority INTEGER NOT NULL DEFAULT 0,
      title TEXT NOT NULL,
      summary TEXT NOT NULL,
      dedup_key TEXT NOT NULL,
      created_at INTEGER NOT NULL,
      expires_at INTEGER,
      processed_at INTEGER,
      processed_run_id INTEGER,
      posted_message_id INTEGER
    )
  `);
  // Partial UNIQUE index: while an item is unprocessed, identical (hub_id, dedup_key)
  // updates the existing row in place so the newest summary wins per hub tenant.
  const existingIdxCols = (
    db.query("PRAGMA index_info(idx_hubbot_briefing_items_dedup_pending)").all() as Array<{ name: string }>
  ).map((col) => col.name);
  if (existingIdxCols.length > 0 && (existingIdxCols.length !== 2 || existingIdxCols[0] !== "hub_id" || existingIdxCols[1] !== "dedup_key")) {
    db.run("DROP INDEX IF EXISTS idx_hubbot_briefing_items_dedup_pending");
  }
  db.run(`
    CREATE UNIQUE INDEX IF NOT EXISTS idx_hubbot_briefing_items_dedup_pending
      ON hubbot_briefing_items(hub_id, dedup_key)
      WHERE processed_at IS NULL
  `);
  db.run(`
    CREATE INDEX IF NOT EXISTS idx_hubbot_briefing_items_pending_order
      ON hubbot_briefing_items(hub_id, processed_at, priority DESC, created_at DESC)
  `);
  db.run(`
    CREATE INDEX IF NOT EXISTS idx_hubbot_briefing_items_processed_ttl
      ON hubbot_briefing_items(processed_at)
      WHERE processed_at IS NOT NULL
  `);
}

function clipText(value: string, max: number): string {
  const normalized = value.trim();
  if (normalized.length <= max) return normalized;
  if (max <= 1) return normalized.slice(0, max);
  return `${normalized.slice(0, max - 1)}…`;
}

function optionalTrimmed(value: unknown, max: number): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  if (!trimmed) return null;
  return trimmed.slice(0, max);
}

function optionalPositiveInt(value: unknown): number | null {
  const n = typeof value === "number" ? value : (typeof value === "string" && value.trim() !== "" ? Number(value) : Number.NaN);
  if (!Number.isSafeInteger(n) || n <= 0) return null;
  return n;
}

function normalizePriority(value: unknown): number {
  const n = typeof value === "number" ? value : (typeof value === "string" && value.trim() !== "" ? Number(value) : 0);
  if (!Number.isFinite(n)) return 0;
  return Math.max(-100, Math.min(100, Math.trunc(n)));
}

function normalizeBriefingKind(value: unknown): BriefingItemKind {
  const raw = typeof value === "string" ? value.trim().toLowerCase() : "";
  if (!BRIEFING_KIND_SET.has(raw)) {
    throw new HubBotBriefingError(
      "kind는 report, approval_mention, blocker, digest, routine 중 하나여야 합니다.",
      400,
      "invalid_briefing_kind",
    );
  }
  return raw as BriefingItemKind;
}

function normalizeHubId(value: unknown): string {
  return optionalTrimmed(value, 120) ?? BRIEFING_DEFAULT_HUB_ID;
}

/**
 * Deletes processed rows older than 14 days and any unprocessed rows past
 * their explicit `expires_at`. Safe to call on enqueue and periodic reads.
 */
export function pruneExpiredBriefingItems(db: Database, now: number = Date.now()): number {
  const stamp = Number.isFinite(now) ? Math.trunc(now) : Date.now();
  const processedCutoff = stamp - BRIEFING_PROCESSED_TTL_MS;
  const processedRes = db.run(
    "DELETE FROM hubbot_briefing_items WHERE processed_at IS NOT NULL AND processed_at < ?",
    [processedCutoff],
  );
  const expiredRes = db.run(
    "DELETE FROM hubbot_briefing_items WHERE processed_at IS NULL AND expires_at IS NOT NULL AND expires_at <= ?",
    [stamp],
  );
  return Number(processedRes.changes || 0) + Number(expiredRes.changes || 0);
}

/**
 * Enqueues a briefing item. If an unprocessed row with the same `dedup_key`
 * already exists, updates it in place with the newest summary/timestamp while
 * keeping the higher priority.
 */
export function enqueueBriefingItem(
  db: Database,
  item: EnqueueBriefingItemInput,
  now: number = Date.now(),
): BriefingItemRow {
  const stamp = Number.isFinite(now) ? Math.trunc(now) : Date.now();
  const kind = normalizeBriefingKind(item.kind);
  const hubId = normalizeHubId(item.hub_id);
  const botId = optionalTrimmed(item.bot_id, 120);
  const sourceRoomId = optionalTrimmed(item.source_room_id, 160);
  const sourceMessageId = optionalPositiveInt(item.source_message_id);
  const priority = normalizePriority(item.priority);
  const rawTitle = typeof item.title === "string" ? item.title.trim() : "";
  if (!rawTitle) {
    throw new HubBotBriefingError("title은 비워 둘 수 없습니다.", 400, "invalid_briefing_title");
  }
  const title = clipText(rawTitle.replace(/\s+/g, " "), BRIEFING_TITLE_MAX);
  const rawSummary = typeof item.summary === "string" ? item.summary.trim() : "";
  const summary = clipText(rawSummary || title, BRIEFING_SUMMARY_MAX);
  const expiresAt = optionalPositiveInt(item.expires_at)
    ?? stamp + (priority >= BRIEFING_QUESTION_PRIORITY ? BRIEFING_QUESTION_TTL_MS : BRIEFING_PENDING_TTL_MS);
  const explicitDedup = optionalTrimmed(item.dedup_key, BRIEFING_DEDUP_KEY_MAX);
  const dedupKey = explicitDedup
    ?? `${hubId}:${kind}:${botId ?? ""}:${sourceRoomId ?? ""}:${title}`.slice(0, BRIEFING_DEDUP_KEY_MAX);

  return db.transaction(() => {
    pruneExpiredBriefingItems(db, stamp);
    db.run(
      `INSERT INTO hubbot_briefing_items (
        hub_id, bot_id, source_room_id, source_message_id, kind, priority,
        title, summary, dedup_key, created_at, expires_at
      ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
      ON CONFLICT(hub_id, dedup_key) WHERE processed_at IS NULL DO UPDATE SET
        bot_id = excluded.bot_id,
        source_room_id = excluded.source_room_id,
        source_message_id = excluded.source_message_id,
        kind = excluded.kind,
        priority = MAX(hubbot_briefing_items.priority, excluded.priority),
        title = excluded.title,
        summary = excluded.summary,
        created_at = excluded.created_at,
        expires_at = excluded.expires_at`,
      [
        hubId,
        botId,
        sourceRoomId,
        sourceMessageId,
        kind,
        priority,
        title,
        summary,
        dedupKey,
        stamp,
        expiresAt,
      ],
    );
    const row = db.query(
      "SELECT * FROM hubbot_briefing_items WHERE hub_id = ? AND dedup_key = ? AND processed_at IS NULL LIMIT 1",
    ).get(hubId, dedupKey) as BriefingItemRow | null;
    if (!row) {
      throw new Error(`failed to read back enqueued briefing item for dedup_key=${dedupKey}`);
    }
    return row;
  }).immediate();
}

/**
 * Lists unprocessed, non-expired briefing items ordered by priority DESC then
 * newest first (questions: the one that runs out first), returning overflow count when more than `limit` items wait.
 */
export function listPendingBriefingItems(
  db: Database,
  opts: { limit?: number; hubId?: string | null; now?: number } = {},
): ListPendingBriefingResult {
  const stamp = Number.isFinite(opts.now) ? Math.trunc(opts.now!) : Date.now();
  const hubId = normalizeHubId(opts.hubId);
  const rawLimit = Number(opts.limit);
  const limit = Number.isFinite(rawLimit) && rawLimit > 0
    ? Math.max(1, Math.min(BRIEFING_MAX_LIST_LIMIT, Math.trunc(rawLimit)))
    : BRIEFING_DEFAULT_LIST_LIMIT;

  const countRow = db.query(
    `SELECT COUNT(*) AS cnt FROM hubbot_briefing_items
     WHERE hub_id = ? AND processed_at IS NULL AND (expires_at IS NULL OR expires_at > ?)`,
  ).get(hubId, stamp) as { cnt: number } | null;
  const totalPending = Math.max(0, Number(countRow?.cnt ?? 0));
  const items = db.query(
    `SELECT * FROM hubbot_briefing_items
     WHERE hub_id = ? AND processed_at IS NULL AND (expires_at IS NULL OR expires_at > ?)
     ORDER BY (priority >= ${BRIEFING_QUESTION_PRIORITY} AND expires_at IS NOT NULL AND expires_at <= ?) DESC, priority DESC,
       CASE WHEN priority >= ${BRIEFING_QUESTION_PRIORITY} THEN expires_at END ASC,
       created_at DESC, id DESC
     LIMIT ?`,
  ).all(hubId, stamp, stamp + BRIEFING_LAST_CALL_MS, limit) as BriefingItemRow[];
  return {
    items,
    overflow_count: Math.max(0, totalPending - items.length),
    total_pending: totalPending,
  };
}

/** Takes back a waiting item that no longer needs saying. */
export function dropPendingBriefingItem(db: Database, dedupKey: string, hubId?: string | null): boolean {
  return db.run(
    "DELETE FROM hubbot_briefing_items WHERE hub_id = ? AND dedup_key = ? AND processed_at IS NULL",
    [normalizeHubId(hubId), dedupKey.slice(0, BRIEFING_DEDUP_KEY_MAX)],
  ).changes > 0;
}

/**
 * Marks unprocessed briefing items as delivered. Callers MUST invoke this
 * only after the briefing post returned `ok && message_id > 0`.
 */
export function ackBriefingItems(
  db: Database,
  opts: {
    ids: number[];
    routineRunId?: number | null;
    messageId?: number | null;
    now?: number;
  },
): { acked: number } {
  const stamp = Number.isFinite(opts.now) ? Math.trunc(opts.now!) : Date.now();
  const cleanIds = Array.from(
    new Set(
      (Array.isArray(opts.ids) ? opts.ids : [])
        .map((value) => Number(value))
        .filter((value) => Number.isSafeInteger(value) && value > 0),
    ),
  ).slice(0, BRIEFING_MAX_ACK_IDS);
  if (cleanIds.length === 0) return { acked: 0 };
  const routineRunId = optionalPositiveInt(opts.routineRunId);
  const messageId = optionalPositiveInt(opts.messageId);
  if (messageId === null) {
    throw new HubBotBriefingError(
      "ack requires a positive posted message_id.",
      400,
      "invalid_message_id",
    );
  }
  const placeholders = cleanIds.map(() => "?").join(", ");
  const res = db.run(
    `UPDATE hubbot_briefing_items
     SET processed_at = ?, processed_run_id = ?, posted_message_id = ?
     WHERE processed_at IS NULL AND id IN (${placeholders})`,
    [stamp, routineRunId, messageId, ...cleanIds],
  );
  return { acked: Number(res.changes || 0) };
}

function briefingKindLabelKo(kind: string): string {
  switch (kind) {
    case "approval_mention":
      return "확인 필요";
    case "blocker":
      return "막힘";
    case "digest":
      return "보고 요약";
    case "routine":
      return "루틴";
    default:
      return "보고";
  }
}

function collapseOneLine(text: string, max: number): string {
  const collapsed = text.replace(/\s+/g, " ").trim();
  return clipText(collapsed, max);
}

/**
 * Clean Korean 1-line-per-item fallback body posted directly by the broker
 * after a daily briefing routine exhausts all 3 LLM retries.
 */
export function formatRawBriefingFallback(params: {
  items: ReadonlyArray<Pick<BriefingItemRow, "kind" | "bot_id" | "title" | "summary">>;
  overflow_count: number;
}): string {
  const header = [
    "📋 **일일 브리핑 (원문 목록)**",
    "자동 요약이 3회 재시도 후에도 실패하여 대기 항목 원문을 한 줄씩 전달합니다.",
  ];
  const lines = params.items.map((item) => {
    const label = briefingKindLabelKo(item.kind);
    const title = collapseOneLine(item.title, 80);
    const summary = collapseOneLine(item.summary, 180);
    const botOneLine = item.bot_id ? collapseOneLine(item.bot_id, 60) : "";
    const botTag = botOneLine && botOneLine !== title
      ? `${botOneLine} · `
      : "";
    if (!summary || summary === title) {
      return `- [${label}] ${botTag}${title}`;
    }
    return `- [${label}] ${botTag}${title}: ${summary}`;
  });
  const body = [...header, "", ...lines];
  const overflow = Math.max(0, Math.trunc(Number(params.overflow_count) || 0));
  if (overflow > 0) {
    body.push("", `외 ${overflow}건은 다음 브리핑 대기열에 남아 있습니다.`);
  }
  return body.join("\n");
}
