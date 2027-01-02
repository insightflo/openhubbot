// Unified Executive Company Dashboard v4 Overview SSOT (`GET /api/executive-overview`)
// & Paginated Drilldown Tasks (`GET /api/executive-overview/tasks`).
//
// Both endpoints share a single pure classification pipeline
// (`computeExecutiveClassification`) over batched authoritative SQLite reads
// (zero N+1), guaranteeing 100% ID-set parity between summary counts and
// drilldown drawers across all 5 scopes:
//   - `org` (explicit `org_unit_id` first, else unique display-org role, window-scoped done)
//   - `business` (explicit `business_unit_id` or `company_cycles.bets_json[].task_id`)
//   - `matrix_cell` (strictly dual-verified active tasks)
//   - `matrix_unlinked` (active tasks missing org, business, or both; disjoint from matrix cells)
//   - `kpi_tasks` (exact server status, overdue, and window-scoped done classification)

import type { Database } from "bun:sqlite";
import type { CanonicalDecisionsSummary } from "./ceo_decisions";
import {
  classifyQueueAgeBucket,
  QUEUE_AGE_BUCKETS,
  type QueueAgeBucketKey,
} from "./message_queues";
import {
  formatRangeLabelKst,
  normalizeActivityWindow,
  summarizePeerActivityWindow,
  windowDurationMs,
  type ActivityWindowKey,
  type PeerActivityOrgRef,
} from "./peer_activity_spans";

const HOUR_MS = 3_600_000;
const DAY_MS = 24 * HOUR_MS;
const KST_OFFSET_MS = 9 * HOUR_MS;
const round1 = (value: number): number => Math.round(value * 10) / 10;

function formatKstDateKey(epochMs: number): string {
  const shifted = new Date(epochMs + KST_OFFSET_MS);
  const y = shifted.getUTCFullYear();
  const m = String(shifted.getUTCMonth() + 1).padStart(2, "0");
  const d = String(shifted.getUTCDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function kstDateStartMs(dateKey: string): number {
  const [y, m, d] = dateKey.split("-").map(Number);
  return Date.UTC(y, m - 1, d) - KST_OFFSET_MS;
}

function formatKstHourKey(epochMs: number): string {
  const shifted = new Date(epochMs + KST_OFFSET_MS);
  const y = shifted.getUTCFullYear();
  const m = String(shifted.getUTCMonth() + 1).padStart(2, "0");
  const d = String(shifted.getUTCDate()).padStart(2, "0");
  const h = String(shifted.getUTCHours()).padStart(2, "0");
  return `${y}-${m}-${d} ${h}:00`;
}

function kstHourFloorMs(epochMs: number): number {
  const shifted = epochMs + KST_OFFSET_MS;
  return Math.floor(shifted / HOUR_MS) * HOUR_MS - KST_OFFSET_MS;
}

type OrgLinkSource = "explicit" | "unique_role" | "none";
type BusinessLinkSource = "explicit" | "cycle_bet" | "none";
type DrilldownScope = "org" | "business" | "matrix_cell" | "matrix_unlinked" | "kpi_tasks";
type DrilldownTaskFilter =
  | "all"
  | "open"
  | "in_progress"
  | "review"
  | "queued"
  | "overdue"
  | "done_window"
  | "done_all";
type UnlinkedCategory = "all" | "missing_business" | "missing_org" | "missing_both";

const VALID_SCOPES = new Set<DrilldownScope>([
  "org",
  "business",
  "matrix_cell",
  "matrix_unlinked",
  "kpi_tasks",
]);

const VALID_TASK_FILTERS = new Set<DrilldownTaskFilter>([
  "all",
  "open",
  "in_progress",
  "review",
  "queued",
  "overdue",
  "done_window",
  "done_all",
]);

const VALID_UNLINKED_CATEGORIES = new Set<UnlinkedCategory>([
  "all",
  "missing_business",
  "missing_org",
  "missing_both",
]);

interface CompanyUnitView {
  id: number;
  parent_id: number | null;
  name: string;
  unit_kind?: string;
  goal: string;
  room_id: string | null;
  status: string;
  review_days: number;
  roles: Array<{ role: string; bot_id: string; bot: string }>;
  measures: Array<{
    id: number;
    name: string;
    unit: string;
    unit_label: string;
    kind: string;
    better: string;
    window: string;
    source: string;
    reader_bot_id: string;
    target: number | null;
    target_by: string;
    target_state: string;
    reached: boolean;
    self_read: boolean;
    now: { value: number | null; at: string };
    readings: Array<{ value: number | null; note: string; read_at: string; source_ref: string }>;
  }>;
  cycle: {
    id: number;
    no: number;
    state: string;
    started_at: string;
    review_at: string;
    bets: Array<{ task_id?: number; bot_id?: string; title?: string; outcome?: string }>;
  } | null;
  draft: { id: number; no: number; state: string; started_at: string; review_at: string } | null;
  past: Array<{
    id: number;
    no: number;
    state: string;
    done_at: string;
    verdict: string;
    bets: Array<{ task_id?: number; outcome?: string }>;
  }>;
}

interface CompanyViewSnapshot {
  mode: string;
  tokens_7d: number;
  units: CompanyUnitView[];
}

export interface ExecutivePeerView {
  id: string;
  alias?: string | null;
  display_name?: string;
  role?: string;
  kind?: string;
  status: string;
  activity?: string;
  activity_detail?: string;
  registered_at: string;
  last_seen: string;
  offline_since?: string | null;
  backend_status?: string | null;
  backend_error?: string | null;
  muted?: boolean | number;
}

export interface ExecutiveOverviewDeps {
  db: Database;
  hubBotId: string;
  timeZone: () => string;
  companyView: () => CompanyViewSnapshot;
  companyTokensBudget7d: () => number;
  dashboardPeers: () => ExecutivePeerView[];
  getHumanUnreadSummary: () => {
    total: number;
    action_count: number;
    info_count: number;
    silent_routine_count?: number;
    actionable_total?: number;
    oldest_action_at?: string | null;
    oldest_action_item?: {
      message_id: number;
      room_id: string | null;
      raw_room_id?: string | null;
      from_id: string;
      from_label: string;
      to_id?: string;
      sent_at: string;
      preview: string;
    } | null;
    human_peer_id: string | null;
  };
  getBotDeliverySummary: () => {
    total: number;
    online_bot_stuck_total: number;
    offline_bot_queued_total: number;
    oldest_online_stuck_at?: string | null;
    oldest_online_stuck_item?: {
      message_id: number;
      room_id: string | null;
      raw_room_id?: string | null;
      from_id: string;
      from_label: string;
      to_id?: string;
      to_label?: string;
      sent_at: string;
      preview: string;
    } | null;
    reconciliation?: {
      read_only: true;
      fresh_grace_sec: number;
      counts: {
        actionable_pending: number;
        offline_waiting: number;
        delivery_ack_unknown: number;
        resolved_or_informational: number;
      };
      ids_by_class: {
        actionable_pending: number[];
        offline_waiting: number[];
        delivery_ack_unknown: number[];
        resolved_or_informational: number[];
      };
    };
    orphan_total: number;
  };
  getCanonicalDecisionsSummary?: () => CanonicalDecisionsSummary;
  RequestValidationError: new (message: string) => Error;
}

interface TaskRowLite {
  id: number;
  title: string;
  status: string;
  priority: string;
  assignees_json: string;
  room_id: string | null;
  due_at: string | null;
  org_unit_id: number | null;
  business_unit_id: number | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

interface ClassifiedTask extends TaskRowLite {
  assignees: string[];
  isOverdue: boolean;
  isDoneInWindow: boolean;
  effectiveCompletedAt: string | null;
  hasCompletedAt: boolean;
  displayOrgId: number | null;
  displayOrgSource: OrgLinkSource;
  matrixOrgId: number | null;
  matrixOrgSource: OrgLinkSource;
  matrixBizId: number | null;
  matrixBizSource: BusinessLinkSource;
  resolvedBizId: number | null;
  resolvedBizSource: BusinessLinkSource;
}

interface CompletionSeriesBucket {
  key: string;
  label: string;
  short_label: string;
  date_kst: string;
  range_start_iso: string;
  range_end_iso: string;
  count: number;
  task_ids: number[];
  is_partial: boolean;
  measured: true;
  has_completed_at: boolean;
  _startMs: number;
  _endMs: number;
}

function buildCompletionSeries(
  windowKey: ActivityWindowKey,
  winStartMs: number,
  winEndMs: number,
  doneWindowTasks: ClassifiedTask[],
) {
  const rawBuckets: CompletionSeriesBucket[] = [];

  if (windowKey === "24h") {
    const startFloor = kstHourFloorMs(winStartMs);
    const endFloor = kstHourFloorMs(winEndMs);
    const lastSlotStart = winEndMs === endFloor && endFloor > startFloor ? endFloor - HOUR_MS : endFloor;
    for (let slotStart = startFloor; slotStart <= lastSlotStart; slotStart += HOUR_MS) {
      const slotEnd = slotStart + HOUR_MS;
      const bStart = Math.max(winStartMs, slotStart);
      const bEnd = Math.min(winEndMs, slotEnd);
      const isPartial = bStart > slotStart || bEnd < slotEnd;
      const key = formatKstHourKey(slotStart);
      const hourNum = key.slice(11, 13);
      rawBuckets.push({
        key,
        label: `${hourNum}시${isPartial ? "*" : ""}`,
        short_label: `${key.slice(5, 10)} ${hourNum}:00${isPartial ? "*" : ""}`,
        date_kst: key.slice(0, 10),
        range_start_iso: new Date(bStart).toISOString(),
        range_end_iso: new Date(bEnd).toISOString(),
        count: 0,
        task_ids: [],
        is_partial: isPartial,
        measured: true,
        has_completed_at: true,
        _startMs: bStart,
        _endMs: bEnd,
      });
    }
  } else {
    const startKey = formatKstDateKey(winStartMs);
    const endKey = formatKstDateKey(winEndMs);
    const startDayMs = kstDateStartMs(startKey);
    const endDayMs = kstDateStartMs(endKey);
    for (let dayStart = startDayMs; dayStart <= endDayMs; dayStart += DAY_MS) {
      const dayEnd = dayStart + DAY_MS;
      const bStart = Math.max(winStartMs, dayStart);
      const bEnd = Math.min(winEndMs, dayEnd);
      const isPartial = bStart > dayStart || bEnd < dayEnd;
      const dKey = formatKstDateKey(dayStart);
      const mNum = Number(dKey.slice(5, 7));
      const dNum = Number(dKey.slice(8, 10));
      rawBuckets.push({
        key: dKey,
        label: `${dNum}${isPartial ? "*" : ""}`,
        short_label: `${mNum}/${dNum}${isPartial ? "*" : ""}`,
        date_kst: dKey,
        range_start_iso: new Date(bStart).toISOString(),
        range_end_iso: new Date(bEnd).toISOString(),
        count: 0,
        task_ids: [],
        is_partial: isPartial,
        measured: true,
        has_completed_at: true,
        _startMs: bStart,
        _endMs: bEnd,
      });
    }
  }

  let verifiedTotal = 0;
  const unconfirmedTaskIds: number[] = [];

  for (const task of doneWindowTasks) {
    if (!task.hasCompletedAt || !task.completed_at) {
      unconfirmedTaskIds.push(task.id);
      continue;
    }
    const tsMs = Date.parse(task.completed_at);
    if (!Number.isFinite(tsMs)) {
      unconfirmedTaskIds.push(task.id);
      continue;
    }
    if (rawBuckets.length === 0) continue;
    // Place strictly inside matching [start, end) (or [start, end] for final bucket).
    // NEVER clamp out-of-range timestamps into bucket 0 or the final bucket.
    for (let i = 0; i < rawBuckets.length; i += 1) {
      const b = rawBuckets[i]!;
      const isLast = i === rawBuckets.length - 1;
      if (tsMs >= b._startMs && (isLast ? tsMs <= b._endMs : tsMs < b._endMs)) {
        b.count += 1;
        b.task_ids.push(task.id);
        verifiedTotal += 1;
        break;
      }
    }
  }

  unconfirmedTaskIds.sort((a, b) => a - b);
  for (const b of rawBuckets) {
    b.task_ids.sort((a, b) => a - b);
  }

  const kpiDoneTotal = doneWindowTasks.length;
  const unconfirmedCount = unconfirmedTaskIds.length;
  return {
    granularity: windowKey === "24h" ? ("hour_kst" as const) : ("day_kst" as const),
    time_zone: "Asia/Seoul",
    kpi_done_total: kpiDoneTotal,
    total_in_window: kpiDoneTotal,
    verified_total: verifiedTotal,
    completed_at_count: verifiedTotal,
    unconfirmed_count: unconfirmedCount,
    unconfirmed_task_ids: unconfirmedTaskIds,
    fallback_updated_at_count: unconfirmedCount,
    completed_at_coverage_pct: kpiDoneTotal > 0 ? round1((verifiedTotal / kpiDoneTotal) * 100) : 100,
    has_completed_at: unconfirmedCount === 0,
    buckets: rawBuckets.map(({ _startMs: _s, _endMs: _e, ...rest }) => rest),
  };
}

interface OrgTaskBucket {
  windowPlanned: ClassifiedTask[];
  open: ClassifiedTask[];
  windowDone: ClassifiedTask[];
  inProgress: ClassifiedTask[];
  review: ClassifiedTask[];
  queued: ClassifiedTask[];
  overdue: ClassifiedTask[];
  doneAll: ClassifiedTask[];
}

interface BusinessTaskBucket {
  all: ClassifiedTask[];
  open: ClassifiedTask[];
  doneAll: ClassifiedTask[];
  doneWindow: ClassifiedTask[];
  inProgress: ClassifiedTask[];
  review: ClassifiedTask[];
  queued: ClassifiedTask[];
  overdue: ClassifiedTask[];
}

interface DecisionItem {
  id: string;
  source_kind: "approval" | "person_question" | "org_case" | "task_review" | "business_review" | "incident" | "bot_degraded";
  source_id: string | number;
  category: "approval" | "blocked" | "business_impact" | "ops_failure" | "review_due";
  category_label: string;
  severity_rank: number;
  title: string;
  detail: string;
  question?: string;
  situation?: string;
  raised?: string;
  options?: string[];
  recommend?: string;
  reason?: string;
  source?: string;
  approval_id?: number | null;
  shown_message_id?: number | null;
  created_at?: string | null;
  state?: string;
  is_expired?: boolean;
  anchor_status?: "exact_message" | "exact_room" | "none";
  has_context_gap?: boolean;
  due_at: string | null;
  room_id: string | null;
  task_id: number | null;
  bot_id: string | null;
  unit_id: number | null;
  action_label: string;
  action_target: string;
}

function parseAssignees(raw: string | null | undefined): string[] {
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.map((v) => String(v ?? "").trim()).filter(Boolean) : [];
  } catch {
    return [];
  }
}

function parseBoundedInt(
  raw: string | null,
  fallback: number,
  min: number,
  max: number,
  name: string,
  ValidationError: new (message: string) => Error,
): number {
  if (raw === null || raw.trim() === "") return fallback;
  const trimmed = raw.trim();
  if (!/^-?\d+$/.test(trimmed)) {
    throw new ValidationError(`${name} must be an integer`);
  }
  const n = Number(trimmed);
  if (!Number.isSafeInteger(n) || n < min || n > max) {
    throw new ValidationError(`${name} must be between ${min} and ${max}`);
  }
  return n;
}

function parsePositiveId(
  raw: string | null,
  name: string,
  ValidationError: new (message: string) => Error,
): number {
  if (raw === null || raw.trim() === "") {
    throw new ValidationError(`${name} is required`);
  }
  const trimmed = raw.trim();
  if (!/^\d+$/.test(trimmed)) {
    throw new ValidationError(`${name} must be a positive integer`);
  }
  const n = Number(trimmed);
  if (!Number.isSafeInteger(n) || n <= 0) {
    throw new ValidationError(`${name} must be a positive integer`);
  }
  return n;
}

function filterTasksByMode(tasks: ClassifiedTask[], mode: DrilldownTaskFilter): ClassifiedTask[] {
  switch (mode) {
    case "all":
      return tasks;
    case "open":
      return tasks.filter((t) => t.status !== "done");
    case "in_progress":
      return tasks.filter((t) => t.status === "in_progress");
    case "review":
      return tasks.filter((t) => t.status === "review");
    case "queued":
      return tasks.filter((t) => t.status !== "done" && t.status !== "in_progress" && t.status !== "review");
    case "overdue":
      return tasks.filter((t) => t.isOverdue);
    case "done_window":
      return tasks.filter((t) => t.isDoneInWindow);
    case "done_all":
      return tasks.filter((t) => t.status === "done");
  }
}

export function createExecutiveOverviewModule(deps: ExecutiveOverviewDeps) {
  const { db, RequestValidationError } = deps;

  function computeExecutiveClassification(rawWindow: string | null | undefined, nowMs: number = Date.now()) {
    let windowKey: ActivityWindowKey;
    try {
      windowKey = normalizeActivityWindow(rawWindow);
    } catch (err) {
      throw new RequestValidationError(err instanceof Error ? err.message : "Invalid window");
    }

    const durMs = windowDurationMs(windowKey);
    const winEndMs = Math.trunc(nowMs);
    const winStartMs = winEndMs - durMs;
    const rangeStartIso = new Date(winStartMs).toISOString();
    const rangeEndIso = new Date(winEndMs).toISOString();
    const snapshotAtIso = rangeEndIso;
    const timeZone = deps.timeZone() || "Asia/Seoul";
    const rangeLabelKst = formatRangeLabelKst(winStartMs, winEndMs, windowKey, timeZone);

    // 1. Batched authoritative reads (zero N+1)
    const compView = deps.companyView();
    const allUnits = compView.units ?? [];
    const allPeers = deps.dashboardPeers();
    const workerPeers = allPeers.filter(
      (p) => (p.role ?? "").toLowerCase() !== "human" && p.kind !== "openbot-host",
    );
    const peerLabelMap = new Map<string, string>();
    for (const p of allPeers) {
      peerLabelMap.set(p.id, (p.display_name || p.alias || p.id).trim());
    }

    const allTasks = db.query(
      `SELECT id, title, status, priority, assignees_json, room_id, due_at,
              org_unit_id, business_unit_id, created_at, updated_at, completed_at
       FROM tasks
       ORDER BY id ASC`,
    ).all() as TaskRowLite[];

    // 2. Partition company_units cleanly by unit_kind (never overwriting or guessing)
    const explicitOrgs = allUnits.filter((u) => (u.unit_kind ?? "unit") === "org");
    const explicitBusinesses = allUnits.filter((u) => (u.unit_kind ?? "unit") === "business");
    const unclassifiedUnits = allUnits.filter((u) => (u.unit_kind ?? "unit") === "unit");

    const explicitOrgIdSet = new Set(explicitOrgs.map((u) => u.id));
    const explicitBizIdSet = new Set(explicitBusinesses.map((u) => u.id));

    const orgUnitsToDisplay = explicitOrgs.length > 0 ? explicitOrgs : unclassifiedUnits;
    const displayOrgIdSet = new Set(orgUnitsToDisplay.map((u) => u.id));

    const bizUnitsToDisplay = [
      ...explicitBusinesses,
      ...unclassifiedUnits.filter((u) => (u.measures ?? []).some((m) => m.kind === "result")),
    ];
    const displayBizIdSet = new Set(bizUnitsToDisplay.map((u) => u.id));

    // Deterministic unique org membership per bot (explicit orgs vs display orgs)
    const botToExplicitOrgIds = new Map<string, Set<number>>();
    for (const org of explicitOrgs) {
      for (const role of org.roles ?? []) {
        if (!role.bot_id || role.bot_id === deps.hubBotId) continue;
        let set = botToExplicitOrgIds.get(role.bot_id);
        if (!set) botToExplicitOrgIds.set(role.bot_id, set = new Set());
        set.add(org.id);
      }
    }

    const botToDisplayOrgIds = new Map<string, Set<number>>();
    for (const org of orgUnitsToDisplay) {
      for (const role of org.roles ?? []) {
        if (!role.bot_id || role.bot_id === deps.hubBotId) continue;
        let set = botToDisplayOrgIds.get(role.bot_id);
        if (!set) botToDisplayOrgIds.set(role.bot_id, set = new Set());
        set.add(org.id);
      }
    }

    // Map cycle bets -> business unit IDs (from company_cycles)
    const cycleBizByTaskId = new Map<number, number>();
    const cycleDisplayBizByTaskId = new Map<number, number>();
    const cycleTaskIdsByUnitId = new Map<number, Set<number>>();
    for (const unit of allUnits) {
      const taskSet = new Set<number>();
      const cyclesToScan = [
        ...(unit.cycle ? [unit.cycle] : []),
        ...(unit.past ?? []),
      ];
      for (const cycle of cyclesToScan) {
        for (const bet of cycle.bets ?? []) {
          if (typeof bet.task_id === "number" && bet.task_id > 0) {
            taskSet.add(bet.task_id);
            if ((unit.unit_kind ?? "unit") === "business" && !cycleBizByTaskId.has(bet.task_id)) {
              cycleBizByTaskId.set(bet.task_id, unit.id);
            }
            if (displayBizIdSet.has(unit.id) && !cycleDisplayBizByTaskId.has(bet.task_id)) {
              cycleDisplayBizByTaskId.set(bet.task_id, unit.id);
            }
          }
        }
      }
      cycleTaskIdsByUnitId.set(unit.id, taskSet);
    }

    // 3. Single-pass deterministic classification of every task
    const resolveOrgLink = (
      orgUnitId: number | null,
      assignees: string[],
      validOrgIds: Set<number>,
      botOrgMap: Map<string, Set<number>>,
    ): { id: number | null; source: OrgLinkSource } => {
      if (orgUnitId !== null && validOrgIds.has(orgUnitId)) {
        return { id: orgUnitId, source: "explicit" };
      }
      const matched = new Set<number>();
      for (const assignee of assignees) {
        if (assignee === deps.hubBotId) continue;
        const orgIds = botOrgMap.get(assignee);
        if (orgIds) {
          for (const oid of orgIds) matched.add(oid);
        }
      }
      if (matched.size === 1) {
        return { id: [...matched][0]!, source: "unique_role" };
      }
      return { id: null, source: "none" };
    };

    const parsedTasks: ClassifiedTask[] = allTasks.map((t) => {
      const assignees = parseAssignees(t.assignees_json);
      const isOverdue = t.status !== "done" && Boolean(t.due_at && Date.parse(t.due_at) < winEndMs);
      const completedMs = t.completed_at ? Date.parse(t.completed_at) : NaN;
      const hasCompletedAt = Number.isFinite(completedMs);
      const effectiveCompletedAt = t.status === "done" ? (hasCompletedAt ? t.completed_at : (t.updated_at || null)) : null;
      const effectiveMs = effectiveCompletedAt ? Date.parse(effectiveCompletedAt) : NaN;
      const isDoneInWindow =
        t.status === "done" &&
        Number.isFinite(effectiveMs) &&
        effectiveMs >= winStartMs &&
        effectiveMs <= winEndMs;

      const displayOrg = resolveOrgLink(t.org_unit_id, assignees, displayOrgIdSet, botToDisplayOrgIds);
      const matrixOrg = resolveOrgLink(t.org_unit_id, assignees, explicitOrgIdSet, botToExplicitOrgIds);

      let matrixBizId: number | null = null;
      let matrixBizSource: BusinessLinkSource = "none";
      if (t.business_unit_id !== null && explicitBizIdSet.has(t.business_unit_id)) {
        matrixBizId = t.business_unit_id;
        matrixBizSource = "explicit";
      } else {
        const fromCycle = cycleBizByTaskId.get(t.id);
        if (fromCycle !== undefined && explicitBizIdSet.has(fromCycle)) {
          matrixBizId = fromCycle;
          matrixBizSource = "cycle_bet";
        }
      }

      let resolvedBizId: number | null = null;
      let resolvedBizSource: BusinessLinkSource = "none";
      if (t.business_unit_id !== null && displayBizIdSet.has(t.business_unit_id)) {
        resolvedBizId = t.business_unit_id;
        resolvedBizSource = "explicit";
      } else {
        const fromDisplayCycle = cycleDisplayBizByTaskId.get(t.id);
        if (fromDisplayCycle !== undefined && displayBizIdSet.has(fromDisplayCycle)) {
          resolvedBizId = fromDisplayCycle;
          resolvedBizSource = "cycle_bet";
        }
      }

      return {
        ...t,
        assignees,
        isOverdue,
        isDoneInWindow,
        effectiveCompletedAt,
        hasCompletedAt,
        displayOrgId: displayOrg.id,
        displayOrgSource: displayOrg.source,
        matrixOrgId: matrixOrg.id,
        matrixOrgSource: matrixOrg.source,
        matrixBizId,
        matrixBizSource,
        resolvedBizId,
        resolvedBizSource,
      };
    });

    // 4. Org buckets (SSOT for orgs[] AND scope=org)
    const emptyOrgBucket = (): OrgTaskBucket => ({
      windowPlanned: [],
      open: [],
      windowDone: [],
      inProgress: [],
      review: [],
      queued: [],
      overdue: [],
      doneAll: [],
    });

    const orgBuckets = new Map<number | null, OrgTaskBucket>();
    for (const unit of orgUnitsToDisplay) {
      orgBuckets.set(unit.id, emptyOrgBucket());
    }
    orgBuckets.set(null, emptyOrgBucket());

    for (const task of parsedTasks) {
      let bucket = orgBuckets.get(task.displayOrgId);
      if (!bucket) {
        bucket = emptyOrgBucket();
        orgBuckets.set(task.displayOrgId, bucket);
      }
      if (task.status === "done") {
        bucket.doneAll.push(task);
        if (task.isDoneInWindow) {
          bucket.windowDone.push(task);
          bucket.windowPlanned.push(task);
        }
      } else {
        bucket.open.push(task);
        bucket.windowPlanned.push(task);
        if (task.status === "in_progress") bucket.inProgress.push(task);
        else if (task.status === "review") bucket.review.push(task);
        else bucket.queued.push(task);
        if (task.isOverdue) bucket.overdue.push(task);
      }
    }

    // 5. Business buckets (SSOT for businesses[] AND scope=business)
    const businessBuckets = new Map<number, BusinessTaskBucket>();
    for (const unit of bizUnitsToDisplay) {
      const cycleIds = cycleTaskIdsByUnitId.get(unit.id);
      const bucket: BusinessTaskBucket = {
        all: [],
        open: [],
        doneAll: [],
        doneWindow: [],
        inProgress: [],
        review: [],
        queued: [],
        overdue: [],
      };
      for (const task of parsedTasks) {
        const linked =
          task.business_unit_id === unit.id ||
          Boolean(cycleIds && cycleIds.has(task.id));
        if (!linked) continue;
        bucket.all.push(task);
        if (task.status === "done") {
          bucket.doneAll.push(task);
          if (task.isDoneInWindow) bucket.doneWindow.push(task);
        } else {
          bucket.open.push(task);
          if (task.status === "in_progress") bucket.inProgress.push(task);
          else if (task.status === "review") bucket.review.push(task);
          else bucket.queued.push(task);
          if (task.isOverdue) bucket.overdue.push(task);
        }
      }
      businessBuckets.set(unit.id, bucket);
    }

    // 6. Dual-link Org × Business Matrix & Unlinked buckets (strictly disjoint partition of open tasks!)
    const matrixCellTasks = new Map<string, ClassifiedTask[]>();
    for (const org of explicitOrgs) {
      for (const biz of explicitBusinesses) {
        matrixCellTasks.set(`${org.id}:${biz.id}`, []);
      }
    }

    const unlinkedTasks: Record<UnlinkedCategory, ClassifiedTask[]> = {
      all: [],
      missing_business: [],
      missing_org: [],
      missing_both: [],
    };

    for (const task of parsedTasks) {
      if (task.status === "done") continue;
      if (task.matrixOrgId !== null && task.matrixBizId !== null) {
        const cellList = matrixCellTasks.get(`${task.matrixOrgId}:${task.matrixBizId}`);
        if (cellList) {
          cellList.push(task);
          continue;
        }
      }
      unlinkedTasks.all.push(task);
      if (task.matrixBizId === null && task.matrixOrgId === null) {
        unlinkedTasks.missing_both.push(task);
      } else if (task.matrixBizId === null) {
        unlinkedTasks.missing_business.push(task);
      } else {
        unlinkedTasks.missing_org.push(task);
      }
    }

    // 7. Global KPI task buckets (SSOT for kpis.tasks AND scope=kpi_tasks)
    const kpiTaskBuckets: Record<DrilldownTaskFilter, ClassifiedTask[]> = {
      all: [],
      open: [],
      in_progress: [],
      review: [],
      queued: [],
      overdue: [],
      done_window: [],
      done_all: [],
    };
    for (const task of parsedTasks) {
      if (task.status === "done") {
        kpiTaskBuckets.done_all.push(task);
        if (task.isDoneInWindow) {
          kpiTaskBuckets.done_window.push(task);
          kpiTaskBuckets.all.push(task);
        }
      } else {
        kpiTaskBuckets.open.push(task);
        kpiTaskBuckets.all.push(task);
        if (task.status === "in_progress") kpiTaskBuckets.in_progress.push(task);
        else if (task.status === "review") kpiTaskBuckets.review.push(task);
        else kpiTaskBuckets.queued.push(task);
        if (task.isOverdue) kpiTaskBuckets.overdue.push(task);
      }
    }

    return {
      windowKey,
      winStartMs,
      winEndMs,
      rangeStartIso,
      rangeEndIso,
      snapshotAtIso,
      timeZone,
      rangeLabelKst,
      compView,
      allUnits,
      allPeers,
      workerPeers,
      peerLabelMap,
      parsedTasks,
      explicitOrgs,
      explicitBusinesses,
      unclassifiedUnits,
      orgUnitsToDisplay,
      bizUnitsToDisplay,
      botToDisplayOrgIds,
      orgBuckets,
      businessBuckets,
      matrixCellTasks,
      unlinkedTasks,
      kpiTaskBuckets,
    };
  }

  function buildExecutiveOverview(rawWindow: string | null | undefined, nowMs: number = Date.now()) {
    const cls = computeExecutiveClassification(rawWindow, nowMs);
    const {
      windowKey,
      winEndMs,
      rangeStartIso,
      rangeEndIso,
      snapshotAtIso,
      timeZone,
      rangeLabelKst,
      compView,
      workerPeers,
      peerLabelMap,
      parsedTasks,
      explicitOrgs,
      explicitBusinesses,
      unclassifiedUnits,
      orgUnitsToDisplay,
      bizUnitsToDisplay,
      botToDisplayOrgIds,
      orgBuckets,
      businessBuckets,
      matrixCellTasks,
      unlinkedTasks,
      kpiTaskBuckets,
    } = cls;

    const humanQueue = deps.getHumanUnreadSummary();
    const botQueue = deps.getBotDeliverySummary();

    const pendingApprovals = db.query(
      `SELECT id, requester_id, title, summary, source_room_id AS room_id, created_at
       FROM human_approvals
       WHERE status = 'pending'
       ORDER BY id ASC`,
    ).all() as Array<{
      id: number;
      requester_id: string;
      title: string;
      summary: string;
      room_id: string | null;
      created_at: string;
    }>;

    let openQuestions: Array<{
      id: number;
      bot_id: string;
      task_id: number | null;
      title: string;
      question: string;
      situation: string;
      raised: string;
      options_json: string;
      recommend: string;
      reason: string;
      due_at: string;
      source: string;
      key: string;
      approval_id: number | null;
      shown_message_id: number | null;
      created_at: string;
      state: string;
      outcome: string;
    }> = [];
    try {
      openQuestions = db.query(
        `SELECT id, bot_id, task_id, title, question, situation, raised, options_json,
                recommend, reason, due_at, source, key, approval_id, shown_message_id,
                created_at, state, outcome
         FROM person_questions
         WHERE hub_id = 'default' AND state IN ('new', 'open')
         ORDER BY id ASC`,
      ).all() as typeof openQuestions;
    } catch {
      openQuestions = [];
    }

    let openOrgCases: Array<{
      key: string;
      area: string;
      title: string;
      state: string;
      summary: string;
      bot_id: string;
      decision: number;
      opened_at: string;
    }> = [];
    try {
      openOrgCases = db.query(
        `SELECT key, area, title, state, summary, bot_id, decision, opened_at
         FROM org_review_cases
         WHERE state IN ('problem', 'person')
         ORDER BY opened_at DESC`,
      ).all() as typeof openOrgCases;
    } catch {
      openOrgCases = [];
    }

    let openIncidents: Array<{
      target_key: string;
      title: string;
      opened_at: string;
      opened_by: string;
    }> = [];
    try {
      openIncidents = db.query(
        `SELECT target_key, title, opened_at, opened_by
         FROM hub_open_incidents
         WHERE state = 'open'
         ORDER BY opened_at DESC`,
      ).all() as typeof openIncidents;
    } catch {
      openIncidents = [];
    }

    // Bot -> display org mapping for activity_time (unique membership only)
    const assignedBotIds = new Set<string>();
    const orgByPeerForActivity = new Map<string, PeerActivityOrgRef>();
    for (const bot of workerPeers) {
      const orgIds = botToDisplayOrgIds.get(bot.id);
      if (orgIds && orgIds.size === 1) {
        const onlyOrgId = [...orgIds][0]!;
        const orgUnit = orgUnitsToDisplay.find((u) => u.id === onlyOrgId);
        assignedBotIds.add(bot.id);
        orgByPeerForActivity.set(bot.id, { id: onlyOrgId, name: orgUnit?.name ?? `org:${onlyOrgId}` });
      } else if (orgIds && orgIds.size > 1) {
        assignedBotIds.add(bot.id);
        orgByPeerForActivity.set(bot.id, { id: null, name: "복수 조직" });
      } else {
        orgByPeerForActivity.set(bot.id, { id: null, name: "미배정" });
      }
    }

    const blockedCaseBots = new Set(openOrgCases.map((c) => c.bot_id).filter(Boolean));
    const degradedBotIds = new Set(
      workerPeers.filter((p) => p.backend_status === "degraded").map((p) => p.id),
    );

    const buildOrgRow = (
      id: number | null,
      name: string,
      unitKind: string,
      leadSummary: string,
      botIds: string[],
      roomId: string | null,
      reviewDays: number | null,
      bucket: OrgTaskBucket,
    ) => {
      const taskIds = bucket.windowPlanned.map((t) => t.id);
      const openTaskIds = bucket.open.map((t) => t.id);
      const windowDoneTaskIds = bucket.windowDone.map((t) => t.id);
      const inProgressTaskIds = bucket.inProgress.map((t) => t.id);
      const reviewTaskIds = bucket.review.map((t) => t.id);
      const queuedTaskIds = bucket.queued.map((t) => t.id);
      const overdueTaskIds = bucket.overdue.map((t) => t.id);
      const displayTotal = windowDoneTaskIds.length + openTaskIds.length;

      const blockedBotIds = botIds.filter((bid) => blockedCaseBots.has(bid) || degradedBotIds.has(bid));
      const blocked = blockedBotIds.length;
      const statusBadge = id === null
        ? "unassigned"
        : blocked > 0
          ? "blocked"
          : overdueTaskIds.length > 0
            ? "delayed"
            : reviewTaskIds.length > 0
              ? "waiting"
              : "normal";

      return {
        id,
        name,
        unit_kind: unitKind,
        lead_summary: leadSummary,
        bot_ids: botIds,
        bot_count: botIds.length,
        window_done: windowDoneTaskIds.length,
        window_planned: taskIds.length,
        open_count: openTaskIds.length,
        display_total: displayTotal,
        display_total_label: "기간 완료 + 현재 열린 (표시 합계)",
        in_progress: inProgressTaskIds.length,
        review: reviewTaskIds.length,
        queued: queuedTaskIds.length,
        overdue: overdueTaskIds.length,
        blocked,
        blocked_bot_ids: blockedBotIds,
        status_badge: statusBadge,
        room_id: roomId,
        review_days: reviewDays,
        task_ids: taskIds,
        open_task_ids: openTaskIds,
        window_done_task_ids: windowDoneTaskIds,
        in_progress_task_ids: inProgressTaskIds,
        review_task_ids: reviewTaskIds,
        queued_task_ids: queuedTaskIds,
        overdue_task_ids: overdueTaskIds,
      };
    };

    const orgRows = orgUnitsToDisplay.map((unit) => {
      const botIds = [...new Set((unit.roles ?? []).map((r) => r.bot_id).filter((id) => id && id !== deps.hubBotId))];
      const leadRole = (unit.roles ?? []).find((r) => r.role === "lead") ?? (unit.roles ?? [])[0];
      const leadSummary = leadRole ? `${leadRole.bot} (${leadRole.role})` : "담당 리드 미지정";
      return buildOrgRow(
        unit.id,
        unit.name,
        unit.unit_kind ?? "unit",
        leadSummary,
        botIds,
        unit.room_id,
        unit.review_days,
        orgBuckets.get(unit.id)!,
      );
    });

    const unassignedBots = workerPeers.filter((b) => !assignedBotIds.has(b.id)).map((b) => b.id);
    const unassignedBucket = orgBuckets.get(null)!;
    if (unassignedBots.length > 0 || unassignedBucket.open.length > 0) {
      orgRows.push(
        buildOrgRow(
          null,
          "미배정",
          "unassigned",
          "조직에 연결되지 않은 봇/업무",
          unassignedBots,
          null,
          null,
          unassignedBucket,
        ),
      );
    }

    // 4. Build Businesses list (preserving each measure's OWN native window!)
    // Batched numeric reading count query (zero N+1) for Phase 2 >=3 readings Line gate.
    const measureReadingCountMap = new Map<number, number>();
    try {
      const countRows = db.query(
        "SELECT measure_id, COUNT(*) AS n FROM company_readings WHERE value IS NOT NULL GROUP BY measure_id",
      ).all() as Array<{ measure_id: number; n: number }>;
      for (const row of countRows) {
        measureReadingCountMap.set(Number(row.measure_id), Number(row.n) || 0);
      }
    } catch {
      /* company_readings may not exist in minimal schemas */
    }

    let missingReviewsCount = 0;
    let missingMeasuresCount = 0;
    let bizOnTrack = 0;
    let bizWarning = 0;
    let bizUnmeasured = 0;

    const serializeMeasure = (m: CompanyUnitView["measures"][number]) => {
      const better: "up" | "down" = m.better === "down" ? "down" : "up";
      const numericReadings = (m.readings ?? [])
        .filter((r) => r.value !== null && Number.isFinite(Number(r.value)))
        .map((r) => ({ value: Number(r.value), read_at: r.read_at }))
        .sort((a, b) => a.read_at.localeCompare(b.read_at));
      const readingCount = Math.max(numericReadings.length, measureReadingCountMap.get(m.id) ?? 0);
      const recentReadings = readingCount >= 3 ? numericReadings.slice(-12) : [];
      return {
        id: m.id,
        name: m.name,
        window: m.window,
        source: m.source,
        unit_label: m.unit_label,
        better,
        current_value: m.now?.value ?? null,
        target_value: m.target,
        target_by: m.target_by || null,
        target_state: m.target_state,
        target_confirmed: m.target !== null && m.target_state === "confirmed",
        read_at: m.now?.at || null,
        self_read: m.self_read,
        reading_count: readingCount,
        recent_readings: recentReadings,
      };
    };

    const businessRows = bizUnitsToDisplay.map((unit) => {
      const resultMeasures = (unit.measures ?? []).filter((m) => m.kind === "result");
      const serializedMeasures = resultMeasures.map(serializeMeasure);
      const primary = resultMeasures[0] ?? null;
      const primarySer = serializedMeasures[0] ?? null;
      const latestReading = primary?.readings?.at(-1) ?? null;
      const currentValue = primary?.now?.value ?? null;
      const readAt = primary?.now?.at || latestReading?.read_at || null;
      const unmeasuredReason = primary === null
        ? "결과 지표 미등록"
        : currentValue === null
          ? (latestReading?.note || "아직 측정 기록이 없습니다")
          : null;

      const bucket = businessBuckets.get(unit.id)!;
      const linkedTaskIds = bucket.all.map((t) => t.id);
      const doneTaskIds = bucket.doneAll.map((t) => t.id);
      const openTaskIds = bucket.open.map((t) => t.id);
      const taskSteps = linkedTaskIds.length > 0
        ? {
            linked: true,
            done: doneTaskIds.length,
            total: linkedTaskIds.length,
            linked_task_ids: linkedTaskIds,
            done_task_ids: doneTaskIds,
            open_task_ids: openTaskIds,
          }
        : {
            linked: false,
            done: null,
            total: null,
            linked_task_ids: [] as number[],
            done_task_ids: [] as number[],
            open_task_ids: [] as number[],
          };

      const cycleState = unit.cycle
        ? "running"
        : unit.draft
          ? "draft"
          : (unit.past?.length ?? 0) > 0
            ? "done"
            : "none";
      const reviewAt = unit.cycle?.review_at ?? unit.draft?.review_at ?? null;
      const reviewOverdue = Boolean(unit.cycle?.review_at && Date.parse(unit.cycle.review_at) < winEndMs);
      if (reviewOverdue) missingReviewsCount += 1;
      if (!primary || currentValue === null) missingMeasuresCount += 1;

      let status: "on_track" | "warning" | "unmeasured" | "draft";
      let statusReason = "";
      if (!primary || currentValue === null) {
        status = cycleState === "draft" ? "draft" : "unmeasured";
        statusReason = unmeasuredReason || (cycleState === "draft" ? "초안 회차 준비 중" : "측정 기록이 없어 판단 보류");
        bizUnmeasured += 1;
      } else if (primary.reached) {
        status = "on_track";
        statusReason = "목표 수치 도달";
        bizOnTrack += 1;
      } else if (reviewOverdue || (primary.target_by && Date.parse(primary.target_by) < winEndMs)) {
        status = "warning";
        statusReason = reviewOverdue ? "회차 평가 기한 경과" : "목표 기한 경과";
        bizWarning += 1;
      } else if (unit.past?.[0] && (unit.past[0].verdict === "stop" || unit.past[0].verdict === "change")) {
        status = "warning";
        statusReason = `직전 회차 판정: ${unit.past[0].verdict}`;
        bizWarning += 1;
      } else {
        status = "on_track";
        statusReason = "목표 기한 내 정상 추적 중";
        bizOnTrack += 1;
      }

      return {
        id: unit.id,
        name: unit.name,
        unit_kind: unit.unit_kind ?? "unit",
        goal: unit.goal,
        measure_id: primary?.id ?? null,
        measure_name: primary?.name ?? null,
        measure_source: primary?.source ?? null,
        // Preserves this measure's OWN native window (never overwritten by top-level ?window=!)
        measure_window: primary?.window ?? null,
        better: primarySer?.better ?? "up",
        current_value: currentValue,
        target_value: primary?.target ?? null,
        unit_label: primary?.unit_label ?? null,
        target_by: primary?.target_by || null,
        target_state: primary?.target_state ?? null,
        target_confirmed: primarySer?.target_confirmed ?? false,
        reading_count: primarySer?.reading_count ?? 0,
        recent_readings: primarySer?.recent_readings ?? [],
        read_at: readAt,
        unmeasured_reason: unmeasuredReason,
        self_read: primary?.self_read ?? false,
        measures: serializedMeasures,
        task_steps: taskSteps,
        review_at: reviewAt,
        status,
        status_reason: statusReason,
        cycle_state: cycleState,
      };
    });

    const financial_summary = {
      revenue_cost_profit: { status: "unlinked" as const },
      customer_funnel: { status: "by_goal_measure" as const, count: businessRows.length },
    };

    // 5. Dual-link Org × Business Matrix (STRICT: both sides independently verified!)
    const matrixBusinesses = explicitBusinesses.map((b) => ({ id: b.id, name: b.name }));
    const missingBusinessTaskIds = unlinkedTasks.missing_business.map((t) => t.id);
    const missingOrgTaskIds = unlinkedTasks.missing_org.map((t) => t.id);
    const missingBothTaskIds = unlinkedTasks.missing_both.map((t) => t.id);
    const totalUnlinkedTaskIds = unlinkedTasks.all.map((t) => t.id);

    const matrix = {
      businesses: matrixBusinesses,
      rows: explicitOrgs.map((org) => ({
        org_id: org.id,
        org_name: org.name,
        cells: explicitBusinesses.map((biz) => {
          const cellTasks = matrixCellTasks.get(`${org.id}:${biz.id}`) ?? [];
          const hasBlocked = cellTasks.some(
            (task) => task.isOverdue || task.assignees.some((a) => blockedCaseBots.has(a) || degradedBotIds.has(a)),
          );
          return {
            business_id: biz.id,
            active_tasks: cellTasks.length,
            has_blocked: hasBlocked,
            task_ids: cellTasks.map((t) => t.id),
          };
        }),
      })),
      unlinked_summary: {
        missing_business_count: missingBusinessTaskIds.length,
        missing_org_count: missingOrgTaskIds.length,
        missing_both_count: missingBothTaskIds.length,
        total_unlinked_active: totalUnlinkedTaskIds.length,
        missing_business_task_ids: missingBusinessTaskIds,
        missing_org_task_ids: missingOrgTaskIds,
        missing_both_task_ids: missingBothTaskIds,
        total_unlinked_task_ids: totalUnlinkedTaskIds,
      },
      unlinked_tasks_count: totalUnlinkedTaskIds.length,
    };

    // 6. Operations: strictly separate live snapshot vs rolling 24h
    const last24hIso = new Date(winEndMs - DAY_MS).toISOString();
    const last7dIso = new Date(winEndMs - 7 * DAY_MS).toISOString();

    let workingNowBots = 0;
    let waitingNowBots = 0;
    let idleNowBots = 0;
    let offlineBots = 0;
    const workingBotIds: string[] = [];
    for (const bot of workerPeers) {
      if (bot.status !== "online") {
        offlineBots += 1;
      } else if (bot.activity === "working") {
        workingNowBots += 1;
        workingBotIds.push(bot.id);
      } else if (bot.activity === "waiting") {
        waitingNowBots += 1;
      } else {
        idleNowBots += 1;
      }
    }

    const nextSchedulesRow = db.query(
      `SELECT COUNT(*) AS n FROM bot_schedules
       WHERE status = 'pending' AND scheduled_at >= ?`,
    ).get(snapshotAtIso) as { n: number } | null;
    const nextSchedulesCount = Number(nextSchedulesRow?.n ?? 0) || 0;

    const delayedFailedSchedRow = db.query(
      `SELECT COUNT(*) AS n FROM bot_schedules
       WHERE updated_at >= ?
         AND (
           status IN ('hold', 'deferred')
           OR (last_wakeup_skip_reason IS NOT NULL AND last_wakeup_skip_reason != '')
           OR (status = 'pending' AND scheduled_at < ?)
         )`,
    ).get(last24hIso, snapshotAtIso) as { n: number } | null;
    const delayedOrFailedCount = Number(delayedFailedSchedRow?.n ?? 0) || 0;

    let delayedOrFailedItems: Array<{
      id: number;
      title: string;
      status: string;
      scheduled_at: string | null;
      bot_id: string | null;
      bot_label: string;
      last_wakeup_skip_reason: string | null;
    }> = [];
    try {
      const schedRows = db.query(
        `SELECT id, title, status, scheduled_at, bot_id, last_wakeup_skip_reason
         FROM bot_schedules
         WHERE updated_at >= ?
           AND (
             status IN ('hold', 'deferred')
             OR (last_wakeup_skip_reason IS NOT NULL AND last_wakeup_skip_reason != '')
             OR (status = 'pending' AND scheduled_at < ?)
           )
         ORDER BY scheduled_at ASC, id ASC
         LIMIT 50`,
      ).all(last24hIso, snapshotAtIso) as Array<{
        id: number;
        title: string | null;
        status: string | null;
        scheduled_at: string | null;
        bot_id: string | null;
        last_wakeup_skip_reason: string | null;
      }>;
      delayedOrFailedItems = schedRows.map((s) => ({
        id: Number(s.id),
        title: String(s.title ?? `일정 #${s.id}`),
        status: String(s.status ?? "pending"),
        scheduled_at: s.scheduled_at ?? null,
        bot_id: s.bot_id ?? null,
        bot_label: s.bot_id ? (peerLabelMap.get(s.bot_id) ?? s.bot_id) : "",
        last_wakeup_skip_reason: s.last_wakeup_skip_reason ?? null,
      }));
    } catch {
      delayedOrFailedItems = [];
    }

    const degradedBotList = workerPeers
      .filter((p) => p.backend_status === "degraded")
      .map((p) => ({
        id: p.id,
        label: peerLabelMap.get(p.id) ?? p.id,
        status: p.status,
        backend_status: p.backend_status ?? "degraded",
        backend_error: p.backend_error ?? null,
      }));
    const adapterErrorCount = degradedBotList.length;

    const hasDeliveryStateCol = (() => {
      try {
        const cols = db.query("PRAGMA table_info(messages)").all() as Array<{ name: string }>;
        return cols.some((c) => c.name === "delivery_state");
      } catch {
        return false;
      }
    })();

    const realDeliveredExpr = hasDeliveryStateCol
      ? "delivered = 1 AND COALESCE(delivery_state, '') != 'dismissed'"
      : "delivered = 1";

    const delivery24hRow = db.query(
      `SELECT COUNT(*) AS total,
              COALESCE(SUM(CASE WHEN ${realDeliveredExpr} THEN 1 ELSE 0 END), 0) AS delivered
       FROM messages
       WHERE sent_at >= ?
         AND to_id IN (SELECT id FROM peers WHERE LOWER(COALESCE(role, '')) != 'human')`,
    ).get(last24hIso) as { total: number; delivered: number } | null;
    const deliveryTotal24h = Number(delivery24hRow?.total ?? 0) || 0;
    const deliveryDelivered24h = Number(delivery24hRow?.delivered ?? 0) || 0;
    const deliveryRatePct = deliveryTotal24h > 0 ? round1((deliveryDelivered24h / deliveryTotal24h) * 100) : null;

    const cycles7dRow = db.query(
      `SELECT COUNT(*) AS total,
              COALESCE(SUM(CASE WHEN state = 'done' THEN 1 ELSE 0 END), 0) AS completed
       FROM company_cycles
       WHERE hub_id = 'default' AND state != 'draft'
         AND (started_at >= ? OR (done_at != '' AND done_at >= ?))`,
    ).get(last7dIso, last7dIso) as { total: number; completed: number } | null;

    const canonicalSummary = deps.getCanonicalDecisionsSummary?.() ?? null;

    interface OldestWaitCandidate {
      source: "approval" | "decision" | "bot_stuck" | "human_action";
      source_kind: string;
      source_id: string;
      decision_id: string | null;
      approval_id: number | null;
      task_id: number | null;
      room_id: string | null;
      message_id: number | null;
      bot_id: string | null;
      title: string;
      at: string;
      ms: number;
      wait_ms: number;
    }

    const waitCandidates: OldestWaitCandidate[] = [];
    const seenDecisionWaitKeys = new Set<string>();
    if (canonicalSummary && Array.isArray(canonicalSummary.ceo_items)) {
      for (const item of canonicalSummary.ceo_items) {
        const at = String(item.created_at ?? "").trim();
        const ms = Date.parse(at);
        if (!Number.isFinite(ms)) continue;
        const sk = String(item.source_kind ?? "decision");
        const sid = String(item.source_id ?? item.id ?? "");
        const dedupKey = `${sk}:${sid}`;
        if (seenDecisionWaitKeys.has(dedupKey)) continue;
        seenDecisionWaitKeys.add(dedupKey);
        const approvalId = sk === "approval"
          ? Number(item.source_id) || null
          : (item.linked_approval_id != null ? Number(item.linked_approval_id) || null : null);
        const taskId = sk === "task_review"
          ? Number(item.source_id) || null
          : (item.task_id != null ? Number(item.task_id) || null : null);
        waitCandidates.push({
          source: sk === "approval" ? "approval" : "decision",
          source_kind: sk,
          source_id: sid,
          decision_id: String(item.id || dedupKey),
          approval_id: approvalId,
          task_id: taskId,
          room_id: item.room_id ?? null,
          message_id: item.shown_message_id != null ? Number(item.shown_message_id) || null : null,
          bot_id: item.bot_id ?? null,
          title: String(item.title ?? ""),
          at,
          ms,
          wait_ms: Math.max(0, winEndMs - ms),
        });
      }
    } else {
      for (const appr of pendingApprovals) {
        const ms = Date.parse(appr.created_at);
        if (Number.isFinite(ms)) {
          waitCandidates.push({
            source: "approval",
            source_kind: "approval",
            source_id: String(appr.id),
            decision_id: `approval:${appr.id}`,
            approval_id: Number(appr.id),
            task_id: null,
            room_id: appr.room_id ?? null,
            message_id: null,
            bot_id: appr.requester_id ?? null,
            title: String(appr.title ?? ""),
            at: appr.created_at,
            ms,
            wait_ms: Math.max(0, winEndMs - ms),
          });
        }
      }
    }
    if (botQueue.online_bot_stuck_total > 0 && botQueue.oldest_online_stuck_at) {
      const item = botQueue.oldest_online_stuck_item ?? null;
      const at = item?.sent_at || botQueue.oldest_online_stuck_at;
      const ms = Date.parse(at);
      if (Number.isFinite(ms)) {
        waitCandidates.push({
          source: "bot_stuck",
          source_kind: "bot_delivery",
          source_id: item ? String(item.message_id) : at,
          decision_id: null,
          approval_id: null,
          task_id: null,
          room_id: item?.room_id ?? (item?.to_id ? `direct:${item.to_id}` : null),
          message_id: item ? Number(item.message_id) : null,
          bot_id: item?.to_id ?? null,
          title: item?.preview ?? "",
          at,
          ms,
          wait_ms: Math.max(0, winEndMs - ms),
        });
      }
    }
    if (humanQueue.action_count > 0 && humanQueue.oldest_action_at) {
      const item = humanQueue.oldest_action_item ?? null;
      const at = item?.sent_at || humanQueue.oldest_action_at;
      const ms = Date.parse(at);
      if (Number.isFinite(ms)) {
        waitCandidates.push({
          source: "human_action",
          source_kind: "human_unread",
          source_id: item ? String(item.message_id) : at,
          decision_id: null,
          approval_id: null,
          task_id: null,
          room_id: item?.room_id ?? (item?.from_id ? `direct:${item.from_id}` : null),
          message_id: item ? Number(item.message_id) : null,
          bot_id: item?.from_id ?? null,
          title: item?.preview ?? "",
          at,
          ms,
          wait_ms: Math.max(0, winEndMs - ms),
        });
      }
    }
    // Deterministic tie-breaker: longest wait first (earliest ms), then source_kind ASC, then source_id ASC.
    waitCandidates.sort((a, b) =>
      (b.wait_ms - a.wait_ms)
      || (a.ms - b.ms)
      || a.source_kind.localeCompare(b.source_kind)
      || String(a.source_id).localeCompare(String(b.source_id)),
    );
    const oldestWait = waitCandidates[0] ?? null;
    const oldestPendingWaitMin = oldestWait ? Math.max(0, Math.floor((winEndMs - oldestWait.ms) / 60_000)) : 0;
    const botReconCounts = botQueue.reconciliation?.counts ?? {
      actionable_pending: botQueue.online_bot_stuck_total,
      offline_waiting: botQueue.offline_bot_queued_total,
      delivery_ack_unknown: 0,
      resolved_or_informational: Math.max(0, botQueue.total - botQueue.online_bot_stuck_total - botQueue.offline_bot_queued_total),
    };
    const botReconIds = botQueue.reconciliation?.ids_by_class ?? {
      actionable_pending: [],
      offline_waiting: [],
      delivery_ack_unknown: [],
      resolved_or_informational: [],
    };
    const humanSilentTotal = Number(humanQueue.silent_routine_count ?? 0) || 0;
    const humanActionableTotal = humanQueue.actionable_total ?? Math.max(0, humanQueue.total - humanSilentTotal);

    // Current-snapshot age(sent_at) 5-bucket histogram from live `messages WHERE delivered = 0`
    // strictly separated into human / bot (with online/offline counts) / orphan.
    const queueAgeHistogram = (() => {
      const peerRows = db.query("SELECT id, role, status FROM peers").all() as Array<{
        id: string;
        role: string | null;
        status: string;
      }>;
      const peerById = new Map<string, { role: string | null; status: string }>();
      const humanPeerIds = new Set<string>();
      for (const p of peerRows) {
        peerById.set(p.id, { role: p.role, status: p.status });
        if ((p.role ?? "").toLowerCase() === "human") humanPeerIds.add(p.id);
      }
      const undelivRows = db.query(
        hasDeliveryStateCol
          ? "SELECT id, to_id, sent_at FROM messages WHERE delivered = 0 AND COALESCE(delivery_state, '') NOT IN ('quarantined_expired', 'quarantined_overflow', 'dismissed')"
          : "SELECT id, to_id, sent_at FROM messages WHERE delivered = 0",
      ).all() as Array<{ id: number; to_id: string; sent_at: string }>;

      const initCounts = () =>
        Object.fromEntries(QUEUE_AGE_BUCKETS.map((b) => [b.key, 0])) as Record<QueueAgeBucketKey, number>;
      const humanCounts = initCounts();
      const botCounts = initCounts();
      const botOnlineCounts = initCounts();
      const botOfflineCounts = initCounts();
      const orphanCounts = initCounts();
      let hTotal = 0;
      let bTotal = 0;
      let bOnline = 0;
      let bOffline = 0;
      let oTotal = 0;

      for (const row of undelivRows) {
        const sentMs = Date.parse(row.sent_at);
        const ageSec = Number.isFinite(sentMs) ? Math.max(0, Math.floor((winEndMs - sentMs) / 1000)) : 0;
        const bKey = classifyQueueAgeBucket(ageSec);
        if (humanPeerIds.has(row.to_id)) {
          hTotal += 1;
          humanCounts[bKey] += 1;
        } else {
          const peer = peerById.get(row.to_id);
          if (!peer) {
            oTotal += 1;
            orphanCounts[bKey] += 1;
          } else {
            bTotal += 1;
            botCounts[bKey] += 1;
            if (peer.status === "online") {
              bOnline += 1;
              botOnlineCounts[bKey] += 1;
            } else {
              bOffline += 1;
              botOfflineCounts[bKey] += 1;
            }
          }
        }
      }

      return {
        snapshot_at: snapshotAtIso,
        as_of_iso: snapshotAtIso,
        total_undelivered: hTotal + bTotal + oTotal,
        bucket_defs: QUEUE_AGE_BUCKETS.map((b) => ({ key: b.key, label: b.label })),
        human: {
          total: hTotal,
          buckets: QUEUE_AGE_BUCKETS.map((b) => ({ key: b.key, label: b.label, count: humanCounts[b.key] })),
        },
        bot: {
          total: bTotal,
          online_count: bOnline,
          offline_count: bOffline,
          actionable_pending_count: botReconCounts.actionable_pending,
          offline_waiting_count: botReconCounts.offline_waiting,
          delivery_ack_unknown_count: botReconCounts.delivery_ack_unknown,
          resolved_or_informational_count: botReconCounts.resolved_or_informational,
          buckets: QUEUE_AGE_BUCKETS.map((b) => ({
            key: b.key,
            label: b.label,
            count: botCounts[b.key],
            online_count: botOnlineCounts[b.key],
            offline_count: botOfflineCounts[b.key],
          })),
        },
        orphan: {
          total: oTotal,
          buckets: QUEUE_AGE_BUCKETS.map((b) => ({ key: b.key, label: b.label, count: orphanCounts[b.key] })),
        },
      };
    })();

    const operations = {
      snapshot: {
        at: snapshotAtIso,
        working_now_bots: workingNowBots,
        working_bot_ids: workingBotIds,
        waiting_now_bots: waitingNowBots,
        idle_now_bots: idleNowBots,
        offline_bots: offlineBots,
        degraded_bot_ids: [...degradedBotIds],
        degraded_bots: degradedBotList,
        human_unread_total: humanQueue.total,
        human_action_total: humanQueue.action_count,
        human_silent_routine_total: humanSilentTotal,
        human_actionable_total: humanActionableTotal,
        bot_delivery_total: botQueue.total,
        bot_online_stuck_total: botQueue.online_bot_stuck_total,
        bot_actionable_pending_total: botReconCounts.actionable_pending,
        bot_offline_waiting_total: botReconCounts.offline_waiting,
        bot_delivery_ack_unknown_total: botReconCounts.delivery_ack_unknown,
        bot_resolved_or_informational_total: botReconCounts.resolved_or_informational,
        bot_reconciliation_counts: botReconCounts,
        bot_reconciliation_ids: botReconIds,
        orphan_total: botQueue.orphan_total,
        oldest_pending_wait_min: oldestPendingWaitMin,
        oldest_pending_wait_source: oldestWait?.source ?? null,
        oldest_pending_wait_at: oldestWait?.at ?? null,
        oldest_wait: oldestWait ? {
          source: oldestWait.source,
          source_kind: oldestWait.source_kind,
          source_id: oldestWait.source_id,
          decision_id: oldestWait.decision_id,
          approval_id: oldestWait.approval_id,
          task_id: oldestWait.task_id,
          room_id: oldestWait.room_id,
          message_id: oldestWait.message_id,
          bot_id: oldestWait.bot_id,
          label: oldestWait.title,
          title: oldestWait.title,
          at: oldestWait.at,
          ms: oldestWait.ms,
          wait_min: oldestPendingWaitMin,
        } : null,
        next_schedules_count: nextSchedulesCount,
        company_mode: compView.mode,
        missing_reviews_count: missingReviewsCount,
        missing_measures_count: missingMeasuresCount,
        open_incidents_count: openIncidents.length,
        open_incidents: openIncidents.slice(0, 50),
      },
      last_24h: {
        window_hours: 24,
        delayed_or_failed_count: delayedOrFailedCount,
        delayed_or_failed_items: delayedOrFailedItems,
        adapter_error_count: adapterErrorCount,
        degraded_bot_ids: [...degradedBotIds],
        degraded_bots: degradedBotList,
        open_incidents: openIncidents.slice(0, 50),
        delivery_rate_pct: deliveryRatePct,
        delivery_total_24h: deliveryTotal24h,
        delivery_delivered_24h: deliveryDelivered24h,
        company_tokens_7d: compView.tokens_7d,
        company_tokens_budget_7d: deps.companyTokensBudget7d(),
        cost_budget: { status: "unmeasured" as const },
        verified_cycles_7d: {
          completed: Number(cycles7dRow?.completed ?? 0) || 0,
          total: Number(cycles7dRow?.total ?? 0) || 0,
        },
      },
      queue_age_histogram: queueAgeHistogram,
    };

    // 7. Prioritized CEO Decisions (Canonical SSOT from ceo_decisions matching kpis.ceo_decisions 1:1!)
    let decisions: Array<Omit<DecisionItem, "severity_rank"> & {
      owner_lane?: "ceo_decision" | "ops_issue";
      linked_ids?: string[];
      linked_resolved?: boolean;
    }>;

    if (canonicalSummary) {
      decisions = canonicalSummary.ceo_items.map((item) => ({
        id: item.id,
        source_kind: item.source_kind,
        source_id: item.source_id,
        owner_lane: item.owner_lane,
        category: item.category,
        category_label: item.category_label,
        title: item.title,
        detail: item.detail || item.situation_preview,
        question: item.question,
        situation: item.situation,
        raised: item.raised,
        options: item.options,
        recommend: item.recommend,
        reason: item.reason,
        source: item.source,
        approval_id: item.linked_approval_id,
        shown_message_id: item.shown_message_id,
        created_at: item.created_at,
        state: item.state,
        is_expired: item.is_expired,
        anchor_status: item.anchor_status,
        has_context_gap: item.has_context_gap,
        linked_ids: item.linked_ids,
        linked_resolved: item.linked_resolved,
        due_at: item.due_at,
        room_id: item.room_id,
        task_id: item.linked_task_id,
        bot_id: item.requester_id,
        unit_id: null,
        action_label: item.action_label,
        action_target: item.action_target,
      }));
    } else {
      const decisionsRaw: DecisionItem[] = [];

      for (const appr of pendingApprovals) {
        decisionsRaw.push({
          id: `approval:${appr.id}`,
          source_kind: "approval",
          source_id: appr.id,
          category: "approval",
          category_label: "승인 대기",
          severity_rank: 1,
          title: appr.title,
          detail: (appr.summary || "").slice(0, 240),
          due_at: null,
          room_id: appr.room_id,
          task_id: null,
          bot_id: appr.requester_id,
          unit_id: null,
          action_label: "승인 검토",
          action_target: `/api/approvals/${appr.id}`,
        });
      }

      for (const q of openQuestions) {
        let opts: string[] = [];
        try {
          const parsedOpts = JSON.parse(q.options_json || "[]");
          if (Array.isArray(parsedOpts)) {
            opts = parsedOpts.map((v) => String(v ?? "").trim()).filter(Boolean);
          }
        } catch {
          opts = [];
        }
        const dueMs = q.due_at ? Date.parse(q.due_at) : NaN;
        const isExpired = Number.isFinite(dueMs) && dueMs < winEndMs;
        const sit = String(q.situation || "").trim();
        const qText = String(q.question || "").trim();
        const summaryParts = [sit || String(q.raised || "").trim(), qText].filter((s, idx, arr) => s && arr.indexOf(s) === idx);
        const richDetail = summaryParts.join(" · ").slice(0, 320);
        const anchorStatus: "exact_message" | "exact_room" | "none" = q.shown_message_id
          ? "exact_message"
          : (q.task_id ? "exact_room" : "none");
        decisionsRaw.push({
          id: `question:${q.id}`,
          source_kind: "person_question",
          source_id: q.id,
          category: "blocked",
          category_label: "대표 확인 필요",
          severity_rank: 2,
          title: q.title || qText.slice(0, 80) || "확인 질문",
          detail: richDetail,
          question: qText,
          situation: sit,
          raised: String(q.raised || ""),
          options: opts,
          recommend: String(q.recommend || ""),
          reason: String(q.reason || ""),
          source: q.source || "",
          approval_id: q.approval_id ?? null,
          shown_message_id: q.shown_message_id ?? null,
          created_at: q.created_at || null,
          state: q.state || "open",
          is_expired: isExpired,
          anchor_status: anchorStatus,
          has_context_gap: opts.length === 0 || (!sit && !String(q.raised || "").trim()) || anchorStatus === "none",
          due_at: q.due_at || null,
          room_id: null,
          task_id: q.task_id,
          bot_id: q.bot_id || null,
          unit_id: null,
          action_label: opts.length > 0 ? "상세 · 답변" : "상세 · 보완",
          action_target: `/api/executive-overview/decisions/question:${q.id}`,
        });
      }

      for (const oc of openOrgCases) {
        if (!oc.decision) continue;
        decisionsRaw.push({
          id: `org_case:${oc.key}`,
          source_kind: "org_case",
          source_id: oc.key,
          category: "business_impact",
          category_label: "조직 결정 필요",
          severity_rank: 2,
          title: oc.title || oc.key,
          detail: (oc.summary || "").slice(0, 320),
          situation: oc.summary || "",
          created_at: oc.opened_at || null,
          state: oc.state || "person",
          anchor_status: oc.key.startsWith("room:") ? "exact_room" : "none",
          room_id: oc.key.startsWith("room:") ? oc.key.slice("room:".length) : null,
          due_at: null,
          task_id: null,
          bot_id: oc.bot_id || null,
          unit_id: null,
          action_label: "상세 확인",
          action_target: `/api/executive-overview/decisions/org_case:${encodeURIComponent(oc.key)}`,
        });
      }

      for (const task of parsedTasks) {
        if (task.status === "review") {
          decisionsRaw.push({
            id: `task_review:${task.id}`,
            source_kind: "task_review",
            source_id: task.id,
            category: "review_due",
            category_label: "완료 검토",
            severity_rank: 4,
            title: task.title,
            detail: task.due_at ? `마감: ${task.due_at}` : "완료 승인 대기 중",
            due_at: task.due_at,
            room_id: task.room_id,
            task_id: task.id,
            bot_id: task.assignees[0] ?? null,
            unit_id: task.business_unit_id ?? task.org_unit_id ?? null,
            action_label: "업무 검토",
            action_target: `/api/tasks/${task.id}`,
          });
        }
      }

      decisionsRaw.sort((a, b) => {
        if (a.severity_rank !== b.severity_rank) return a.severity_rank - b.severity_rank;
        if (a.due_at && b.due_at) return a.due_at.localeCompare(b.due_at);
        if (a.due_at) return -1;
        if (b.due_at) return 1;
        return a.id.localeCompare(b.id);
      });

      decisions = decisionsRaw.map(({ severity_rank: _rank, ...rest }) => rest);
    }

    // 8. Activity Time Window Summary (true spans only!)
    const registeredAtByPeer = new Map<string, number>();
    for (const bot of workerPeers) {
      const regMs = Date.parse(bot.registered_at);
      if (Number.isFinite(regMs)) registeredAtByPeer.set(bot.id, regMs);
    }

    const activity_time = summarizePeerActivityWindow({
      db,
      window: windowKey,
      nowMs: winEndMs,
      peerIds: workerPeers.map((b) => b.id),
      peerLabels: peerLabelMap,
      registeredAtByPeer,
      orgByPeer: orgByPeerForActivity,
      timeZone,
      hubId: "default",
    });

    // 9. Top-level KPIs (SSOT directly from kpiTaskBuckets)
    const openTaskIds = kpiTaskBuckets.open.map((t) => t.id);
    const inProgressTaskIds = kpiTaskBuckets.in_progress.map((t) => t.id);
    const reviewTaskIds = kpiTaskBuckets.review.map((t) => t.id);
    const queuedTaskIds = kpiTaskBuckets.queued.map((t) => t.id);
    const overdueTaskIds = kpiTaskBuckets.overdue.map((t) => t.id);
    const doneInWindowTaskIds = kpiTaskBuckets.done_window.map((t) => t.id);
    const doneConfirmedTaskIds = kpiTaskBuckets.done_window.filter((t) => t.hasCompletedAt).map((t) => t.id);
    const doneTotal = kpiTaskBuckets.done_all.length;

    const completionDenom = doneInWindowTaskIds.length + openTaskIds.length;
    const completionRatePct = completionDenom > 0 ? round1((doneInWindowTaskIds.length / completionDenom) * 100) : null;
    const completionSeries = buildCompletionSeries(
      windowKey,
      cls.winStartMs,
      winEndMs,
      kpiTaskBuckets.done_window,
    );

    const kpis = {
      orgs: {
        total: orgUnitsToDisplay.length,
        active: orgUnitsToDisplay.filter((u) => u.status === "active").length,
        paused: orgUnitsToDisplay.filter((u) => u.status === "paused").length,
        has_unassigned_bots: unassignedBots.length > 0,
      },
      businesses: {
        total: businessRows.length,
        on_track: bizOnTrack,
        warning: bizWarning,
        unmeasured: bizUnmeasured,
        unclassified_count: unclassifiedUnits.length,
      },
      tasks: {
        open: openTaskIds.length,
        in_progress: inProgressTaskIds.length,
        review: reviewTaskIds.length,
        queued: queuedTaskIds.length,
        overdue: overdueTaskIds.length,
        done_total: doneTotal,
        done_in_window: doneInWindowTaskIds.length,
        completion_rate_pct: completionRatePct,
        open_task_ids: openTaskIds,
        in_progress_task_ids: inProgressTaskIds,
        review_task_ids: reviewTaskIds,
        queued_task_ids: queuedTaskIds,
        overdue_task_ids: overdueTaskIds,
        done_in_window_task_ids: doneInWindowTaskIds,
        done_confirmed_task_ids: doneConfirmedTaskIds,
        completion_series: completionSeries,
      },
      ceo_decisions: canonicalSummary
        ? {
            total: canonicalSummary.canonical_ceo_total,
            approvals_pending: canonicalSummary.formal_approvals_pending,
            questions_open: Math.max(0, canonicalSummary.canonical_ceo_total - canonicalSummary.formal_approvals_pending),
            org_problems: canonicalSummary.ceo_items.filter((d) =>
              d.source_kind === "org_case" || d.source_kind === "task_review" || d.source_kind === "business_review",
            ).length,
            operational_alerts: canonicalSummary.canonical_ops_total,
            first_ops_decision_id: canonicalSummary.ops_items[0]?.id ?? null,
            raw_total: canonicalSummary.raw_total,
            duplicates_collapsed: canonicalSummary.duplicates_collapsed,
            linked_resolved_excluded: canonicalSummary.linked_resolved_excluded,
            decisions_revision: canonicalSummary.decisions_revision,
          }
        : {
            total: decisions.length,
            approvals_pending: decisions.filter((d) => d.source_kind === "approval").length,
            questions_open: Math.max(0, decisions.length - decisions.filter((d) => d.source_kind === "approval").length),
            org_problems: decisions.filter((d) =>
              d.source_kind === "org_case" || d.source_kind === "task_review" || d.source_kind === "business_review",
            ).length,
            operational_alerts: openIncidents.length + openOrgCases.filter((c) => !c.decision).length,
            first_ops_decision_id: openIncidents[0]
              ? `incident:${openIncidents[0].target_key}`
              : (openOrgCases.find((c) => !c.decision) ? `org_case:${openOrgCases.find((c) => !c.decision)!.key}` : null),
            raw_total: decisions.length + openIncidents.length + openOrgCases.filter((c) => !c.decision).length,
            duplicates_collapsed: 0,
            linked_resolved_excluded: 0,
            decisions_revision: "",
          },
      bots: {
        online: workingNowBots + waitingNowBots + idleNowBots,
        total: workerPeers.length,
        offline: offlineBots,
        working_now: workingNowBots,
        waiting_now: waitingNowBots,
        idle_now: idleNowBots,
      },
      queues: {
        human_unread_total: humanQueue.total,
        human_action_total: humanQueue.action_count,
        human_silent_routine_total: humanSilentTotal,
        human_actionable_total: humanActionableTotal,
        bot_delivery_total: botQueue.total,
        bot_online_stuck_total: botQueue.online_bot_stuck_total,
        bot_actionable_pending_total: botReconCounts.actionable_pending,
        bot_offline_waiting_total: botReconCounts.offline_waiting,
        bot_delivery_ack_unknown_total: botReconCounts.delivery_ack_unknown,
        bot_resolved_or_informational_total: botReconCounts.resolved_or_informational,
        bot_reconciliation_counts: botReconCounts,
        bot_reconciliation_ids: botReconIds,
        orphan_total: botQueue.orphan_total,
      },
    };

    return {
      ok: true,
      window: windowKey,
      range_start_iso: rangeStartIso,
      range_end_iso: rangeEndIso,
      range_label_kst: rangeLabelKst,
      snapshot_at: snapshotAtIso,
      prior_comparison_available: activity_time.prior_comparison_available,
      kpis,
      orgs: orgRows,
      businesses: businessRows,
      financial_summary,
      operations,
      matrix,
      decisions,
      activity_time,
    };
  }

  function listExecutiveDrilldownTasks(searchParams: URLSearchParams, nowMs: number = Date.now()) {
    const rawScope = (searchParams.get("scope") ?? "").trim().toLowerCase() as DrilldownScope;
    if (!VALID_SCOPES.has(rawScope)) {
      throw new RequestValidationError(
        "scope must be one of org, business, matrix_cell, matrix_unlinked, kpi_tasks",
      );
    }

    const defaultFilter: DrilldownTaskFilter = rawScope === "kpi_tasks" ? "open" : "all";
    const rawFilter = (searchParams.get("task_filter") ?? "").trim().toLowerCase();
    const taskFilter = (rawFilter || defaultFilter) as DrilldownTaskFilter;
    if (!VALID_TASK_FILTERS.has(taskFilter)) {
      throw new RequestValidationError(
        "task_filter must be one of all, open, in_progress, review, queued, overdue, done_window, done_all",
      );
    }

    const limit = parseBoundedInt(searchParams.get("limit"), 100, 1, 500, "limit", RequestValidationError);
    const offset = parseBoundedInt(searchParams.get("offset"), 0, 0, 100_000, "offset", RequestValidationError);

    let targetOrgKey: number | null = null;
    let targetBizId: number | null = null;
    let unlinkedCategory: UnlinkedCategory = "all";

    if (rawScope === "org") {
      const rawOrg = (searchParams.get("org_id") ?? "").trim().toLowerCase();
      if (!rawOrg) {
        throw new RequestValidationError("org_id is required for scope=org");
      }
      targetOrgKey = rawOrg === "unassigned"
        ? null
        : parsePositiveId(rawOrg, "org_id", RequestValidationError);
    } else if (rawScope === "business") {
      targetBizId = parsePositiveId(searchParams.get("business_id"), "business_id", RequestValidationError);
    } else if (rawScope === "matrix_cell") {
      targetOrgKey = parsePositiveId(searchParams.get("org_id"), "org_id", RequestValidationError);
      targetBizId = parsePositiveId(searchParams.get("business_id"), "business_id", RequestValidationError);
    } else if (rawScope === "matrix_unlinked") {
      const rawCat = (searchParams.get("unlinked_category") ?? "").trim().toLowerCase();
      unlinkedCategory = (rawCat || "all") as UnlinkedCategory;
      if (!VALID_UNLINKED_CATEGORIES.has(unlinkedCategory)) {
        throw new RequestValidationError(
          "unlinked_category must be one of all, missing_business, missing_org, missing_both",
        );
      }
    }

    const rawBucketStart = (searchParams.get("bucket_start") ?? "").trim();
    const rawBucketEnd = (searchParams.get("bucket_end") ?? "").trim();
    const rawDateKst = (searchParams.get("date_kst") ?? "").trim();
    const rawUnconfirmed = (searchParams.get("unconfirmed_completed_at") ?? "").trim().toLowerCase();
    const unconfirmedOnly = rawUnconfirmed === "1" || rawUnconfirmed === "true";
    const rawConfirmed = (searchParams.get("confirmed_completed_at") ?? "").trim().toLowerCase();
    const confirmedOnly = rawConfirmed === "1" || rawConfirmed === "true";
    let bucketStartMs: number | null = null;
    let bucketEndMs: number | null = null;
    if (rawDateKst) {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(rawDateKst)) {
        throw new RequestValidationError("date_kst must be in YYYY-MM-DD format");
      }
      const dStart = kstDateStartMs(rawDateKst);
      if (!Number.isFinite(dStart)) {
        throw new RequestValidationError("date_kst must be a valid calendar date");
      }
      bucketStartMs = dStart;
      bucketEndMs = dStart + DAY_MS;
    }
    if (rawBucketStart) {
      const parsed = Date.parse(rawBucketStart);
      if (!Number.isFinite(parsed)) {
        throw new RequestValidationError("bucket_start must be a valid ISO timestamp");
      }
      bucketStartMs = parsed;
    }
    if (rawBucketEnd) {
      const parsed = Date.parse(rawBucketEnd);
      if (!Number.isFinite(parsed)) {
        throw new RequestValidationError("bucket_end must be a valid ISO timestamp");
      }
      bucketEndMs = parsed;
    }
    if (bucketStartMs !== null && bucketEndMs !== null && bucketEndMs < bucketStartMs) {
      throw new RequestValidationError("bucket_end must be >= bucket_start");
    }

    const cls = computeExecutiveClassification(searchParams.get("window"), nowMs);

    let matchedTasks: ClassifiedTask[] = [];
    if (rawScope === "org") {
      const bucket = cls.orgBuckets.get(targetOrgKey);
      if (bucket) {
        switch (taskFilter) {
          case "all":
            matchedTasks = bucket.windowPlanned;
            break;
          case "open":
            matchedTasks = bucket.open;
            break;
          case "in_progress":
            matchedTasks = bucket.inProgress;
            break;
          case "review":
            matchedTasks = bucket.review;
            break;
          case "queued":
            matchedTasks = bucket.queued;
            break;
          case "overdue":
            matchedTasks = bucket.overdue;
            break;
          case "done_window":
            matchedTasks = bucket.windowDone;
            break;
          case "done_all":
            matchedTasks = bucket.doneAll;
            break;
        }
      }
    } else if (rawScope === "business") {
      const bucket = targetBizId !== null ? cls.businessBuckets.get(targetBizId) : undefined;
      if (bucket) {
        switch (taskFilter) {
          case "all":
            matchedTasks = bucket.all;
            break;
          case "open":
            matchedTasks = bucket.open;
            break;
          case "in_progress":
            matchedTasks = bucket.inProgress;
            break;
          case "review":
            matchedTasks = bucket.review;
            break;
          case "queued":
            matchedTasks = bucket.queued;
            break;
          case "overdue":
            matchedTasks = bucket.overdue;
            break;
          case "done_window":
            matchedTasks = bucket.doneWindow;
            break;
          case "done_all":
            matchedTasks = bucket.doneAll;
            break;
        }
      }
    } else if (rawScope === "matrix_cell") {
      const cellList = cls.matrixCellTasks.get(`${targetOrgKey}:${targetBizId}`) ?? [];
      matchedTasks = taskFilter === "all" || taskFilter === "open"
        ? cellList
        : filterTasksByMode(cellList, taskFilter);
    } else if (rawScope === "matrix_unlinked") {
      const unlinkedList = cls.unlinkedTasks[unlinkedCategory] ?? [];
      matchedTasks = taskFilter === "all" || taskFilter === "open"
        ? unlinkedList
        : filterTasksByMode(unlinkedList, taskFilter);
    } else {
      matchedTasks = cls.kpiTaskBuckets[taskFilter] ?? [];
    }

    if (unconfirmedOnly) {
      matchedTasks = matchedTasks.filter((t) => !t.hasCompletedAt);
    } else if (confirmedOnly) {
      matchedTasks = matchedTasks.filter((t) => t.hasCompletedAt);
    } else if (bucketStartMs !== null || bucketEndMs !== null) {
      const effStart = bucketStartMs !== null ? Math.max(cls.winStartMs, bucketStartMs) : cls.winStartMs;
      const effEnd = bucketEndMs !== null ? Math.min(cls.winEndMs, bucketEndMs) : cls.winEndMs;
      const inclusiveEnd = effEnd >= cls.winEndMs || effEnd === effStart;
      matchedTasks = matchedTasks.filter((t) => {
        // Bucket drilldown strictly requires confirmed completed_at (ZERO updated_at fallback rows).
        if (!t.hasCompletedAt || !t.completed_at) return false;
        const tsMs = Date.parse(t.completed_at);
        if (!Number.isFinite(tsMs)) return false;
        return tsMs >= effStart && (inclusiveEnd ? tsMs <= effEnd : tsMs < effEnd);
      });
    }

    const useMatrixResolution = rawScope === "matrix_cell" || rawScope === "matrix_unlinked";
    const taskIds = matchedTasks.map((t) => t.id);
    const pageSlice = matchedTasks.slice(offset, offset + limit);
    const items = pageSlice.map((t) => {
      const resolvedOrgId = useMatrixResolution ? t.matrixOrgId : t.displayOrgId;
      const orgLinkSource: OrgLinkSource = useMatrixResolution ? t.matrixOrgSource : t.displayOrgSource;
      let resolvedBizId = useMatrixResolution ? t.matrixBizId : t.resolvedBizId;
      let bizLinkSource: BusinessLinkSource = useMatrixResolution ? t.matrixBizSource : t.resolvedBizSource;
      if (rawScope === "business" && targetBizId !== null) {
        resolvedBizId = targetBizId;
        bizLinkSource = t.business_unit_id === targetBizId ? "explicit" : "cycle_bet";
      }
      return {
        id: t.id,
        title: t.title,
        status: t.status,
        priority: t.priority,
        assignees: t.assignees,
        assignee_labels: t.assignees.map((a) => cls.peerLabelMap.get(a) ?? a),
        room_id: t.room_id,
        due_at: t.due_at,
        completed_at: t.completed_at,
        is_overdue: t.isOverdue,
        org_unit_id: t.org_unit_id,
        business_unit_id: t.business_unit_id,
        resolved_org_id: resolvedOrgId,
        resolved_business_id: resolvedBizId,
        org_link_source: orgLinkSource,
        business_link_source: bizLinkSource,
      };
    });

    return {
      ok: true,
      window: cls.windowKey,
      range_start_iso: cls.rangeStartIso,
      range_end_iso: cls.rangeEndIso,
      range_label_kst: cls.rangeLabelKst,
      scope: rawScope,
      bucket_start: bucketStartMs !== null ? new Date(bucketStartMs).toISOString() : null,
      bucket_end: bucketEndMs !== null ? new Date(bucketEndMs).toISOString() : null,
      date_kst: rawDateKst || null,
      unconfirmed_completed_at: unconfirmedOnly,
      total: matchedTasks.length,
      offset,
      limit,
      has_more: offset + items.length < matchedTasks.length,
      task_ids: taskIds,
      items,
    };
  }

  return { buildExecutiveOverview, listExecutiveDrilldownTasks };
}
