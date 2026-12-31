// True state-transition activity spans for bots (Executive Dashboard v4).
//
// Records discrete state transitions (working / waiting / idle / offline / unknown)
// without heartbeat write amplification, handles process crash/restart gaps as
// `unknown`, rolls up closed spans older than 35 days into daily KST buckets,
// and computes honest window summaries where unmeasured coverage yields `null`
// utilization (never 0% and never inferred from message counts or last_seen).

import type { Database } from "bun:sqlite";

export const PEER_SPAN_STATES = ["working", "waiting", "idle", "offline", "unknown"] as const;
export type PeerSpanState = (typeof PEER_SPAN_STATES)[number];

export const PEER_SPAN_SOURCES = ["reported", "inferred", "system"] as const;
export type PeerSpanSource = (typeof PEER_SPAN_SOURCES)[number];

export const ACTIVITY_WINDOWS = ["24h", "7d", "30d"] as const;
export type ActivityWindowKey = (typeof ACTIVITY_WINDOWS)[number];

const SOURCE_RANK: Record<PeerSpanSource, number> = {
  reported: 3,
  system: 2,
  inferred: 1,
};

const HOUR_MS = 3_600_000;
const DAY_MS = 24 * HOUR_MS;
const KST_OFFSET_MS = 9 * HOUR_MS;
const DEFAULT_CONFIRM_THROTTLE_MS = 60_000;
const MIN_MEASURED_COVERAGE_PCT = 5;

const round1 = (value: number): number => Math.round(value * 10) / 10;

export function windowDurationMs(window: ActivityWindowKey): number {
  if (window === "24h") return DAY_MS;
  if (window === "30d") return 30 * DAY_MS;
  return 7 * DAY_MS;
}

export function normalizeActivityWindow(raw: string | null | undefined): ActivityWindowKey {
  const val = (raw ?? "").trim().toLowerCase();
  if (!val || val === "7d") return "7d";
  if (val === "24h" || val === "30d") return val;
  throw new Error(`window must be one of ${ACTIVITY_WINDOWS.join(", ")}`);
}

export function ensurePeerActivitySpansSchema(db: Database): void {
  db.run(`
    CREATE TABLE IF NOT EXISTS peer_state_spans (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      hub_id TEXT NOT NULL DEFAULT 'default',
      peer_id TEXT NOT NULL,
      state TEXT NOT NULL CHECK (state IN ('working','waiting','idle','offline','unknown')),
      source TEXT NOT NULL DEFAULT 'reported' CHECK (source IN ('reported','inferred','system')),
      started_at_ms INTEGER NOT NULL,
      ended_at_ms INTEGER,
      last_confirmed_at_ms INTEGER NOT NULL
    )
  `);
  db.run("CREATE UNIQUE INDEX IF NOT EXISTS idx_peer_state_spans_open ON peer_state_spans(peer_id) WHERE ended_at_ms IS NULL");
  db.run("CREATE INDEX IF NOT EXISTS idx_peer_state_spans_range ON peer_state_spans(peer_id, started_at_ms, ended_at_ms)");
  db.run("CREATE INDEX IF NOT EXISTS idx_peer_state_spans_hub_range ON peer_state_spans(hub_id, started_at_ms, ended_at_ms)");
  db.run(`
    CREATE TABLE IF NOT EXISTS peer_state_daily (
      hub_id TEXT NOT NULL DEFAULT 'default',
      peer_id TEXT NOT NULL,
      day_kst TEXT NOT NULL,
      state TEXT NOT NULL,
      source TEXT NOT NULL,
      duration_ms INTEGER NOT NULL,
      PRIMARY KEY (hub_id, peer_id, day_kst, state, source)
    )
  `);
}

interface OpenSpanRow {
  id: number;
  hub_id: string;
  peer_id: string;
  state: PeerSpanState;
  source: PeerSpanSource;
  started_at_ms: number;
  last_confirmed_at_ms: number;
}

export interface TransitionOptions {
  hubId?: string;
  confirmThrottleMs?: number;
  /** Transition only if no open span exists (when allowNoOpen is true) or current state is in this list. */
  onlyIfCurrentStates?: readonly PeerSpanState[];
  allowNoOpen?: boolean;
  /** Transition only when the current open span has this exact source. */
  onlyIfCurrentSource?: PeerSpanSource;
}

export interface TransitionResult {
  changed: boolean;
  confirmed: boolean;
  spanId: number | null;
}

export function recordPeerStateTransition(
  db: Database,
  peerId: string,
  nextState: PeerSpanState,
  source: PeerSpanSource,
  nowMs: number = Date.now(),
  opts: TransitionOptions = {},
): TransitionResult {
  const cleanPeerId = peerId.trim();
  if (!cleanPeerId) return { changed: false, confirmed: false, spanId: null };
  const hubId = opts.hubId ?? "default";
  const throttleMs = opts.confirmThrottleMs ?? DEFAULT_CONFIRM_THROTTLE_MS;
  const ts = Math.trunc(Number.isFinite(nowMs) ? nowMs : Date.now());

  return db.transaction((): TransitionResult => {
    const open = db.query(
      `SELECT id, hub_id, peer_id, state, source, started_at_ms, last_confirmed_at_ms
       FROM peer_state_spans
       WHERE peer_id = ? AND ended_at_ms IS NULL
       LIMIT 1`,
    ).get(cleanPeerId) as OpenSpanRow | null;

    if (opts.onlyIfCurrentSource) {
      if (!open || open.source !== opts.onlyIfCurrentSource) {
        return { changed: false, confirmed: false, spanId: open?.id ?? null };
      }
    }

    if (opts.onlyIfCurrentStates) {
      if (!open) {
        if (opts.allowNoOpen === false) {
          return { changed: false, confirmed: false, spanId: null };
        }
      } else if (!opts.onlyIfCurrentStates.includes(open.state)) {
        return { changed: false, confirmed: false, spanId: open.id };
      }
    }

    if (open && open.state === nextState) {
      if (SOURCE_RANK[open.source] >= SOURCE_RANK[source]) {
        if (ts - open.last_confirmed_at_ms >= throttleMs) {
          db.run("UPDATE peer_state_spans SET last_confirmed_at_ms = ? WHERE id = ?", [ts, open.id]);
          return { changed: false, confirmed: true, spanId: open.id };
        }
        return { changed: false, confirmed: false, spanId: open.id };
      }
      // Higher-priority source confirming the same state: upgrade cleanly.
      const closeAt = Math.max(open.started_at_ms, ts);
      if (closeAt <= open.started_at_ms) {
        db.run(
          "UPDATE peer_state_spans SET source = ?, last_confirmed_at_ms = MAX(last_confirmed_at_ms, ?) WHERE id = ?",
          [source, ts, open.id],
        );
        return { changed: false, confirmed: true, spanId: open.id };
      }
      db.run(
        "UPDATE peer_state_spans SET ended_at_ms = ?, last_confirmed_at_ms = MAX(last_confirmed_at_ms, ?) WHERE id = ?",
        [closeAt, closeAt, open.id],
      );
      const inserted = db.run(
        `INSERT INTO peer_state_spans (hub_id, peer_id, state, source, started_at_ms, ended_at_ms, last_confirmed_at_ms)
         VALUES (?, ?, ?, ?, ?, NULL, ?)`,
        [hubId, cleanPeerId, nextState, source, closeAt, closeAt],
      );
      return { changed: true, confirmed: true, spanId: Number(inserted.lastInsertRowid) };
    }

    // State transition (or initial open span).
    let startAt = ts;
    if (open) {
      const closeAt = Math.max(open.started_at_ms, ts);
      db.run(
        "UPDATE peer_state_spans SET ended_at_ms = ?, last_confirmed_at_ms = MAX(last_confirmed_at_ms, ?) WHERE id = ?",
        [closeAt, closeAt, open.id],
      );
      startAt = closeAt;
    }

    const inserted = db.run(
      `INSERT INTO peer_state_spans (hub_id, peer_id, state, source, started_at_ms, ended_at_ms, last_confirmed_at_ms)
       VALUES (?, ?, ?, ?, ?, NULL, ?)`,
      [hubId, cleanPeerId, nextState, source, startAt, startAt],
    );
    return { changed: true, confirmed: true, spanId: Number(inserted.lastInsertRowid) };
  })();
}

/**
 * On broker startup, close any open spans left behind by a prior process crash
 * or restart at `min(nowMs, last_confirmed_at_ms + staleGraceMs)` and insert a
 * closed `unknown` (`source='system'`) span covering any real restart gap.
 */
export function reconcileOpenSpansOnBoot(
  db: Database,
  nowMs: number = Date.now(),
  staleGraceMs: number = 90_000,
  hubId?: string,
): { closedCount: number; unknownGapCount: number } {
  const ts = Math.trunc(Number.isFinite(nowMs) ? nowMs : Date.now());
  const grace = Math.max(0, Math.trunc(staleGraceMs));

  return db.transaction(() => {
    const openRows = (hubId
      ? db.query(
          "SELECT id, hub_id, peer_id, state, source, started_at_ms, last_confirmed_at_ms FROM peer_state_spans WHERE hub_id = ? AND ended_at_ms IS NULL",
        ).all(hubId)
      : db.query(
          "SELECT id, hub_id, peer_id, state, source, started_at_ms, last_confirmed_at_ms FROM peer_state_spans WHERE ended_at_ms IS NULL",
        ).all()) as OpenSpanRow[];

    let closedCount = 0;
    let unknownGapCount = 0;
    for (const row of openRows) {
      const closedAt = Math.min(ts, Math.max(row.started_at_ms, row.last_confirmed_at_ms + grace));
      db.run("UPDATE peer_state_spans SET ended_at_ms = ? WHERE id = ?", [closedAt, row.id]);
      closedCount += 1;
      if (ts > closedAt) {
        db.run(
          `INSERT INTO peer_state_spans (hub_id, peer_id, state, source, started_at_ms, ended_at_ms, last_confirmed_at_ms)
           VALUES (?, ?, 'unknown', 'system', ?, ?, ?)`,
          [row.hub_id, row.peer_id, closedAt, ts, ts],
        );
        unknownGapCount += 1;
      }
    }
    return { closedCount, unknownGapCount };
  })();
}

function kstDayKey(epochMs: number): string {
  const shifted = new Date(epochMs + KST_OFFSET_MS);
  const y = shifted.getUTCFullYear();
  const m = String(shifted.getUTCMonth() + 1).padStart(2, "0");
  const d = String(shifted.getUTCDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function kstDayStartMs(dayKey: string): number {
  const [y, m, d] = dayKey.split("-").map(Number);
  return Date.UTC(y, m - 1, d) - KST_OFFSET_MS;
}

function splitSpanIntoKstDays(startMs: number, endMs: number): Array<{ dayKst: string; durationMs: number }> {
  const out: Array<{ dayKst: string; durationMs: number }> = [];
  let cursor = startMs;
  while (cursor < endMs) {
    const dayKey = kstDayKey(cursor);
    const nextDayStart = kstDayStartMs(dayKey) + DAY_MS;
    const segEnd = Math.min(endMs, nextDayStart);
    if (segEnd > cursor) {
      out.push({ dayKst: dayKey, durationMs: segEnd - cursor });
    }
    cursor = Math.max(segEnd, cursor + 1);
  }
  return out;
}

/**
 * Folds closed spans older than `keepDays` into `peer_state_daily` (KST day
 * buckets) and prunes them from `peer_state_spans` in one atomic transaction.
 */
export function rollupOldSpans(
  db: Database,
  nowMs: number = Date.now(),
  keepDays: number = 35,
  hubId: string = "default",
): { rolledUpSpans: number; dailyBucketsUpdated: number } {
  const cutoffMs = Math.trunc(nowMs - Math.max(1, keepDays) * DAY_MS);

  return db.transaction(() => {
    const oldRows = db.query(
      `SELECT id, hub_id, peer_id, state, source, started_at_ms, ended_at_ms
       FROM peer_state_spans
       WHERE hub_id = ? AND ended_at_ms IS NOT NULL AND ended_at_ms <= ?`,
    ).all(hubId, cutoffMs) as Array<{
      id: number;
      hub_id: string;
      peer_id: string;
      state: PeerSpanState;
      source: PeerSpanSource;
      started_at_ms: number;
      ended_at_ms: number;
    }>;

    if (oldRows.length === 0) return { rolledUpSpans: 0, dailyBucketsUpdated: 0 };

    const upsert = db.prepare(`
      INSERT INTO peer_state_daily (hub_id, peer_id, day_kst, state, source, duration_ms)
      VALUES (?, ?, ?, ?, ?, ?)
      ON CONFLICT(hub_id, peer_id, day_kst, state, source)
      DO UPDATE SET duration_ms = duration_ms + excluded.duration_ms
    `);

    let dailyBucketsUpdated = 0;
    for (const row of oldRows) {
      if (row.ended_at_ms <= row.started_at_ms) continue;
      for (const seg of splitSpanIntoKstDays(row.started_at_ms, row.ended_at_ms)) {
        upsert.run(row.hub_id, row.peer_id, seg.dayKst, row.state, row.source, seg.durationMs);
        dailyBucketsUpdated += 1;
      }
    }

    db.run(
      "DELETE FROM peer_state_spans WHERE hub_id = ? AND ended_at_ms IS NOT NULL AND ended_at_ms <= ?",
      [hubId, cutoffMs],
    );
    return { rolledUpSpans: oldRows.length, dailyBucketsUpdated };
  })();
}

export interface PeerActivityOrgRef {
  id: number | null;
  name: string;
}

export interface BotActivitySummary {
  peer_id: string;
  label: string;
  org_id: number | null;
  org_name: string;
  eff_duration_ms: number;
  working_ms: number;
  waiting_ms: number;
  idle_ms: number;
  offline_ms: number;
  unknown_ms: number;
  online_observable_ms: number;
  observable_ms: number;
  coverage_pct: number;
  utilization_pct: number | null;
  idle_pct: number | null;
  working_hours: number;
  waiting_hours: number;
  idle_hours: number;
  offline_hours: number;
  unknown_hours: number;
  measured: boolean;
  prior_utilization_pct: number | null;
  utilization_delta_pp: number | null;
}

export interface OrgActivitySummary {
  org_id: number | null;
  org_name: string;
  bot_count: number;
  measured_bot_count: number;
  eff_duration_ms: number;
  working_ms: number;
  waiting_ms: number;
  idle_ms: number;
  offline_ms: number;
  unknown_ms: number;
  online_observable_ms: number;
  observable_ms: number;
  coverage_pct: number;
  utilization_pct: number | null;
  idle_pct: number | null;
  working_hours: number;
  idle_hours: number;
  measured: boolean;
  prior_utilization_pct: number | null;
  utilization_delta_pp: number | null;
}

export interface ActivityHeatmapSlot {
  hour_start: number;
  state: "unmeasured" | "offline" | "idle" | "working_low" | "working_high";
  working_ms: number;
  observable_ms: number;
}

export interface ActivityHeatmapDay {
  day_kst: string;
  label: string;
  slots: ActivityHeatmapSlot[];
}

export interface ActivityWindowSummary {
  window: ActivityWindowKey;
  range_start_iso: string;
  range_end_iso: string;
  range_label_kst: string;
  has_history: boolean;
  bot_count: number;
  wall_clock_observed_hours: number;
  wall_clock_observed_ms: number;
  observed_bot_hours: number;
  observed_bot_ms: number;
  denominator_bot_hours: number;
  denominator_bot_ms: number;
  coverage_pct: number;
  utilization_pct: number | null;
  idle_pct: number | null;
  working_hours: number;
  waiting_hours: number;
  idle_hours: number;
  offline_hours: number;
  unknown_hours: number;
  prior_comparison_available: boolean;
  prior_period: {
    available: boolean;
    coverage_pct: number;
    utilization_pct: number | null;
    idle_pct: number | null;
    delta_utilization_pp: number | null;
  };
  by_org: OrgActivitySummary[];
  by_bot: BotActivitySummary[];
  long_idle_bots: BotActivitySummary[];
  kst_heatmap_days: ActivityHeatmapDay[];
}

interface RawSpanRow {
  peer_id: string;
  state: PeerSpanState;
  source: PeerSpanSource;
  started_at_ms: number;
  ended_at_ms: number | null;
}

interface RawDailyRow {
  peer_id: string;
  day_kst: string;
  state: PeerSpanState;
  duration_ms: number;
}

interface StateBuckets {
  working: number;
  waiting: number;
  idle: number;
  offline: number;
  unknownExplicit: number;
}

function emptyBuckets(): StateBuckets {
  return { working: 0, waiting: 0, idle: 0, offline: 0, unknownExplicit: 0 };
}

function addToBucket(buckets: StateBuckets, state: PeerSpanState, durationMs: number): void {
  if (durationMs <= 0) return;
  if (state === "working") buckets.working += durationMs;
  else if (state === "waiting") buckets.waiting += durationMs;
  else if (state === "idle") buckets.idle += durationMs;
  else if (state === "offline") buckets.offline += durationMs;
  else buckets.unknownExplicit += durationMs;
}

function computeHonestMetrics(effDurationMs: number, buckets: StateBuckets) {
  const safeEff = Math.max(0, effDurationMs);
  const rawWorking = Math.max(0, buckets.working);
  const rawWaiting = Math.max(0, buckets.waiting);
  const rawIdle = Math.max(0, buckets.idle);
  const rawOffline = Math.max(0, buckets.offline);
  const rawObservable = rawWorking + rawWaiting + rawIdle + rawOffline;

  // Guard against any minor overlap/clock skew exceeding effective window length.
  const scale = safeEff > 0 && rawObservable > safeEff ? safeEff / rawObservable : 1;
  const working_ms = Math.round(rawWorking * scale);
  const waiting_ms = Math.round(rawWaiting * scale);
  const idle_ms = Math.round(rawIdle * scale);
  const offline_ms = Math.round(rawOffline * scale);
  const online_observable_ms = working_ms + waiting_ms + idle_ms;
  const observable_ms = online_observable_ms + offline_ms;
  const unknown_ms = Math.max(0, safeEff - observable_ms);

  const coverage_pct = safeEff > 0 ? round1((observable_ms / safeEff) * 100) : 0;
  const measured = observable_ms > 0 && coverage_pct >= MIN_MEASURED_COVERAGE_PCT;
  const utilization_pct = (online_observable_ms > 0 && coverage_pct >= MIN_MEASURED_COVERAGE_PCT)
    ? round1((working_ms / online_observable_ms) * 100)
    : null;
  const idle_pct = (safeEff > 0 && coverage_pct >= MIN_MEASURED_COVERAGE_PCT)
    ? round1((idle_ms / safeEff) * 100)
    : null;

  return {
    eff_duration_ms: safeEff,
    working_ms,
    waiting_ms,
    idle_ms,
    offline_ms,
    unknown_ms,
    online_observable_ms,
    observable_ms,
    coverage_pct,
    utilization_pct,
    idle_pct,
    working_hours: round1(working_ms / HOUR_MS),
    waiting_hours: round1(waiting_ms / HOUR_MS),
    idle_hours: round1(idle_ms / HOUR_MS),
    offline_hours: round1(offline_ms / HOUR_MS),
    unknown_hours: round1(unknown_ms / HOUR_MS),
    measured,
  };
}

export function formatRangeLabelKst(winStartMs: number, winEndMs: number, window: ActivityWindowKey, timeZone = "Asia/Seoul"): string {
  try {
    const md = new Intl.DateTimeFormat("en-US", { timeZone, month: "2-digit", day: "2-digit" });
    const startStr = md.format(new Date(winStartMs));
    const endStr = md.format(new Date(winEndMs));
    const tzShort = timeZone === "Asia/Seoul" ? "KST" : timeZone;
    if (window === "24h") {
      const hm = new Intl.DateTimeFormat("en-GB", { timeZone, hour: "2-digit", minute: "2-digit", hour12: false });
      return `${startStr} ${hm.format(new Date(winStartMs))}–${endStr} ${hm.format(new Date(winEndMs))} ${tzShort}`;
    }
    return `${startStr}–${endStr} ${tzShort}`;
  } catch {
    return `${new Date(winStartMs).toISOString().slice(5, 10)}–${new Date(winEndMs).toISOString().slice(5, 10)} KST`;
  }
}

export function summarizePeerActivityWindow(params: {
  db: Database;
  window: ActivityWindowKey;
  nowMs?: number;
  peerIds: string[];
  peerLabels?: Map<string, string>;
  registeredAtByPeer: Map<string, number>;
  orgByPeer: Map<string, PeerActivityOrgRef>;
  timeZone?: string;
  hubId?: string;
}): ActivityWindowSummary {
  const {
    db,
    window,
    peerIds,
    peerLabels = new Map<string, string>(),
    registeredAtByPeer,
    orgByPeer,
    timeZone = "Asia/Seoul",
    hubId = "default",
  } = params;
  const nowMs = Math.trunc(Number.isFinite(params.nowMs) ? Number(params.nowMs) : Date.now());
  const durMs = windowDurationMs(window);
  const winEnd = nowMs;
  const winStart = nowMs - durMs;
  const priorEnd = winStart;
  const priorStart = winStart - durMs;
  const rangeLabelKst = formatRangeLabelKst(winStart, winEnd, window, timeZone);

  const uniquePeers = [...new Set(peerIds.map((id) => id.trim()).filter(Boolean))];
  if (uniquePeers.length === 0) {
    return {
      window,
      range_start_iso: new Date(winStart).toISOString(),
      range_end_iso: new Date(winEnd).toISOString(),
      range_label_kst: rangeLabelKst,
      has_history: false,
      bot_count: 0,
      wall_clock_observed_hours: 0,
      wall_clock_observed_ms: 0,
      observed_bot_hours: 0,
      observed_bot_ms: 0,
      denominator_bot_hours: 0,
      denominator_bot_ms: 0,
      coverage_pct: 0,
      utilization_pct: null,
      idle_pct: null,
      working_hours: 0,
      waiting_hours: 0,
      idle_hours: 0,
      offline_hours: 0,
      unknown_hours: 0,
      prior_comparison_available: false,
      prior_period: {
        available: false,
        coverage_pct: 0,
        utilization_pct: null,
        idle_pct: null,
        delta_utilization_pp: null,
      },
      by_org: [],
      by_bot: [],
      long_idle_bots: [],
      kst_heatmap_days: [],
    };
  }

  // Batched span load covering both prior and current windows (zero N+1).
  const spansByPeer = new Map<string, RawSpanRow[]>();
  const dailyByPeer = new Map<string, RawDailyRow[]>();
  const CHUNK = 200;
  const earliestDayKey = kstDayKey(priorStart);
  const latestDayKey = kstDayKey(winEnd);

  for (let i = 0; i < uniquePeers.length; i += CHUNK) {
    const slice = uniquePeers.slice(i, i + CHUNK);
    const ph = slice.map(() => "?").join(", ");
    const spanRows = db.query(
      `SELECT peer_id, state, source, started_at_ms, ended_at_ms
       FROM peer_state_spans
       WHERE hub_id = ? AND peer_id IN (${ph})
         AND started_at_ms < ?
         AND (ended_at_ms IS NULL OR ended_at_ms > ?)`,
    ).all(hubId, ...slice, winEnd, priorStart) as RawSpanRow[];
    for (const row of spanRows) {
      let arr = spansByPeer.get(row.peer_id);
      if (!arr) spansByPeer.set(row.peer_id, arr = []);
      arr.push(row);
    }

    const dailyRows = db.query(
      `SELECT peer_id, day_kst, state, duration_ms
       FROM peer_state_daily
       WHERE hub_id = ? AND peer_id IN (${ph})
         AND day_kst >= ? AND day_kst <= ?`,
    ).all(hubId, ...slice, earliestDayKey, latestDayKey) as RawDailyRow[];
    for (const row of dailyRows) {
      let arr = dailyByPeer.get(row.peer_id);
      if (!arr) dailyByPeer.set(row.peer_id, arr = []);
      arr.push(row);
    }
  }

  const clipPeerWindow = (peerId: string, rangeStart: number, rangeEnd: number) => {
    const regMs = registeredAtByPeer.get(peerId);
    const effStart = regMs !== undefined && Number.isFinite(regMs)
      ? Math.max(rangeStart, Math.min(rangeEnd, Math.trunc(regMs)))
      : rangeStart;
    const effDurationMs = Math.max(0, rangeEnd - effStart);
    const buckets = emptyBuckets();
    if (effDurationMs <= 0) return computeHonestMetrics(0, buckets);

    for (const span of spansByPeer.get(peerId) ?? []) {
      const spanEnd = span.ended_at_ms === null ? nowMs : span.ended_at_ms;
      const overlapStart = Math.max(span.started_at_ms, effStart);
      const overlapEnd = Math.min(spanEnd, rangeEnd);
      if (overlapEnd > overlapStart) {
        addToBucket(buckets, span.state, overlapEnd - overlapStart);
      }
    }

    // Fold rolled-up daily buckets only if their KST day lies within [effStart, rangeEnd].
    for (const dayRow of dailyByPeer.get(peerId) ?? []) {
      const dStart = kstDayStartMs(dayRow.day_kst);
      const dEnd = dStart + DAY_MS;
      const overlapStart = Math.max(dStart, effStart);
      const overlapEnd = Math.min(dEnd, rangeEnd);
      if (overlapEnd > overlapStart) {
        const share = (overlapEnd - overlapStart) / DAY_MS;
        addToBucket(buckets, dayRow.state, Math.round(dayRow.duration_ms * share));
      }
    }

    return computeHonestMetrics(effDurationMs, buckets);
  };

  const byBot: BotActivitySummary[] = [];
  const totalCurBuckets = emptyBuckets();
  const totalPriorBuckets = emptyBuckets();
  let totalCurEff = 0;
  let totalPriorEff = 0;

  interface OrgAcc {
    org_id: number | null;
    org_name: string;
    bot_count: number;
    measured_bot_count: number;
    curEff: number;
    priorEff: number;
    curBuckets: StateBuckets;
    priorBuckets: StateBuckets;
  }
  const orgAccMap = new Map<string, OrgAcc>();

  for (const peerId of uniquePeers) {
    const cur = clipPeerWindow(peerId, winStart, winEnd);
    const prior = clipPeerWindow(peerId, priorStart, priorEnd);
    const orgRef = orgByPeer.get(peerId) ?? { id: null, name: "미배정" };
    const orgKey = orgRef.id === null ? "unassigned" : `org:${orgRef.id}`;

    const deltaPp = (cur.utilization_pct !== null && prior.utilization_pct !== null)
      ? round1(cur.utilization_pct - prior.utilization_pct)
      : null;

    byBot.push({
      peer_id: peerId,
      label: peerLabels.get(peerId) ?? peerId,
      org_id: orgRef.id,
      org_name: orgRef.name,
      ...cur,
      prior_utilization_pct: prior.utilization_pct,
      utilization_delta_pp: deltaPp,
    });

    totalCurEff += cur.eff_duration_ms;
    totalCurBuckets.working += cur.working_ms;
    totalCurBuckets.waiting += cur.waiting_ms;
    totalCurBuckets.idle += cur.idle_ms;
    totalCurBuckets.offline += cur.offline_ms;

    totalPriorEff += prior.eff_duration_ms;
    totalPriorBuckets.working += prior.working_ms;
    totalPriorBuckets.waiting += prior.waiting_ms;
    totalPriorBuckets.idle += prior.idle_ms;
    totalPriorBuckets.offline += prior.offline_ms;

    let acc = orgAccMap.get(orgKey);
    if (!acc) {
      acc = {
        org_id: orgRef.id,
        org_name: orgRef.name,
        bot_count: 0,
        measured_bot_count: 0,
        curEff: 0,
        priorEff: 0,
        curBuckets: emptyBuckets(),
        priorBuckets: emptyBuckets(),
      };
      orgAccMap.set(orgKey, acc);
    }
    acc.bot_count += 1;
    if (cur.measured) acc.measured_bot_count += 1;
    acc.curEff += cur.eff_duration_ms;
    acc.curBuckets.working += cur.working_ms;
    acc.curBuckets.waiting += cur.waiting_ms;
    acc.curBuckets.idle += cur.idle_ms;
    acc.curBuckets.offline += cur.offline_ms;

    acc.priorEff += prior.eff_duration_ms;
    acc.priorBuckets.working += prior.working_ms;
    acc.priorBuckets.waiting += prior.waiting_ms;
    acc.priorBuckets.idle += prior.idle_ms;
    acc.priorBuckets.offline += prior.offline_ms;
  }

  const byOrg: OrgActivitySummary[] = [...orgAccMap.values()]
    .map((acc) => {
      const cur = computeHonestMetrics(acc.curEff, acc.curBuckets);
      const prior = computeHonestMetrics(acc.priorEff, acc.priorBuckets);
      const deltaPp = (cur.utilization_pct !== null && prior.utilization_pct !== null)
        ? round1(cur.utilization_pct - prior.utilization_pct)
        : null;
      return {
        org_id: acc.org_id,
        org_name: acc.org_name,
        bot_count: acc.bot_count,
        measured_bot_count: acc.measured_bot_count,
        eff_duration_ms: cur.eff_duration_ms,
        working_ms: cur.working_ms,
        waiting_ms: cur.waiting_ms,
        idle_ms: cur.idle_ms,
        offline_ms: cur.offline_ms,
        unknown_ms: cur.unknown_ms,
        online_observable_ms: cur.online_observable_ms,
        observable_ms: cur.observable_ms,
        coverage_pct: cur.coverage_pct,
        utilization_pct: cur.utilization_pct,
        idle_pct: cur.idle_pct,
        working_hours: cur.working_hours,
        idle_hours: cur.idle_hours,
        measured: cur.measured,
        prior_utilization_pct: prior.utilization_pct,
        utilization_delta_pp: deltaPp,
      };
    })
    .sort((a, b) => {
      if (a.org_id === null && b.org_id !== null) return 1;
      if (a.org_id !== null && b.org_id === null) return -1;
      return (b.working_ms - a.working_ms) || a.org_name.localeCompare(b.org_name);
    });

  const longIdleBots = byBot
    .filter((bot) => bot.measured && bot.idle_ms > 0)
    .sort((a, b) => b.idle_ms - a.idle_ms);

  const overallCur = computeHonestMetrics(totalCurEff, totalCurBuckets);
  const overallPrior = computeHonestMetrics(totalPriorEff, totalPriorBuckets);
  const priorAvailable = overallPrior.measured && overallPrior.utilization_pct !== null;
  const overallDeltaPp = (overallCur.utilization_pct !== null && overallPrior.utilization_pct !== null && priorAvailable)
    ? round1(overallCur.utilization_pct - overallPrior.utilization_pct)
    : null;

  // True wall-clock observed span (union of non-unknown span intervals clipped to [winStart, winEnd])
  // Strictly distinct from summed bot-hours!
  const wallIntervals: Array<[number, number]> = [];
  for (const peerId of uniquePeers) {
    const regMs = registeredAtByPeer.get(peerId);
    const effStart = regMs !== undefined && Number.isFinite(regMs)
      ? Math.max(winStart, Math.min(winEnd, Math.trunc(regMs)))
      : winStart;
    for (const span of spansByPeer.get(peerId) ?? []) {
      if (span.state === "unknown") continue;
      const spanEnd = span.ended_at_ms === null ? nowMs : span.ended_at_ms;
      const s = Math.max(span.started_at_ms, effStart);
      const e = Math.min(spanEnd, winEnd);
      if (e > s) wallIntervals.push([s, e]);
    }
  }
  let wallClockObservedMs = 0;
  if (wallIntervals.length > 0) {
    wallIntervals.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    let curS = wallIntervals[0]![0];
    let curE = wallIntervals[0]![1];
    for (let i = 1; i < wallIntervals.length; i += 1) {
      const [s, e] = wallIntervals[i]!;
      if (s <= curE) {
        if (e > curE) curE = e;
      } else {
        wallClockObservedMs += curE - curS;
        curS = s;
        curE = e;
      }
    }
    wallClockObservedMs += curE - curS;
  }

  // KST Date x 2-hour slot heatmap (last 3 KST calendar dates; unmeasured slots stay strictly unmeasured)
  const endKstDayKey = kstDayKey(winEnd);
  const endDayStartMs = kstDayStartMs(endKstDayKey);
  const kstHeatmapDays: ActivityHeatmapDay[] = [];
  for (let dayOffset = 2; dayOffset >= 0; dayOffset -= 1) {
    const dStart = endDayStartMs - dayOffset * DAY_MS;
    const dKey = kstDayKey(dStart);
    const label = `${dKey.slice(5, 7)}/${dKey.slice(8, 10)}`;
    const slots: ActivityHeatmapSlot[] = [];
    for (let slotIdx = 0; slotIdx < 12; slotIdx += 1) {
      const sStart = Math.max(winStart, dStart + slotIdx * 2 * HOUR_MS);
      const sEnd = Math.min(winEnd, dStart + (slotIdx + 1) * 2 * HOUR_MS);
      let workingMs = 0;
      let onlineObsMs = 0;
      let observableMs = 0;
      if (sEnd > sStart) {
        for (const peerId of uniquePeers) {
          for (const span of spansByPeer.get(peerId) ?? []) {
            if (span.state === "unknown") continue;
            const spanEnd = span.ended_at_ms === null ? nowMs : span.ended_at_ms;
            const os = Math.max(span.started_at_ms, sStart);
            const oe = Math.min(spanEnd, sEnd);
            if (oe <= os) continue;
            const dur = oe - os;
            observableMs += dur;
            if (span.state !== "offline") onlineObsMs += dur;
            if (span.state === "working") workingMs += dur;
          }
        }
      }
      let state: ActivityHeatmapSlot["state"] = "unmeasured";
      if (observableMs > 0) {
        if (onlineObsMs <= 0) state = "offline";
        else if (workingMs <= 0) state = "idle";
        else if (workingMs / onlineObsMs >= 0.35) state = "working_high";
        else state = "working_low";
      }
      slots.push({
        hour_start: slotIdx * 2,
        state,
        working_ms: workingMs,
        observable_ms: observableMs,
      });
    }
    kstHeatmapDays.push({ day_kst: dKey, label, slots });
  }

  return {
    window,
    range_start_iso: new Date(winStart).toISOString(),
    range_end_iso: new Date(winEnd).toISOString(),
    range_label_kst: rangeLabelKst,
    has_history: byBot.some((bot) => bot.measured),
    bot_count: uniquePeers.length,
    wall_clock_observed_hours: round1(wallClockObservedMs / HOUR_MS),
    wall_clock_observed_ms: wallClockObservedMs,
    observed_bot_hours: round1(overallCur.observable_ms / HOUR_MS),
    observed_bot_ms: overallCur.observable_ms,
    denominator_bot_hours: round1(overallCur.eff_duration_ms / HOUR_MS),
    denominator_bot_ms: overallCur.eff_duration_ms,
    coverage_pct: overallCur.coverage_pct,
    utilization_pct: overallCur.utilization_pct,
    idle_pct: overallCur.idle_pct,
    working_hours: overallCur.working_hours,
    waiting_hours: overallCur.waiting_hours,
    idle_hours: overallCur.idle_hours,
    offline_hours: overallCur.offline_hours,
    unknown_hours: overallCur.unknown_hours,
    prior_comparison_available: priorAvailable,
    prior_period: {
      available: priorAvailable,
      coverage_pct: overallPrior.coverage_pct,
      utilization_pct: priorAvailable ? overallPrior.utilization_pct : null,
      idle_pct: overallPrior.measured ? overallPrior.idle_pct : null,
      delta_utilization_pp: overallDeltaPp,
    },
    by_org: byOrg,
    by_bot: byBot,
    long_idle_bots: longIdleBots,
    kst_heatmap_days: kstHeatmapDays,
  };
}
