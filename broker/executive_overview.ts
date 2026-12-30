// Unified Executive Company Dashboard v4 Overview SSOT (`GET /api/executive-overview`).
//
// Aggregates strictly from authoritative server SQLite tables in batched queries
// (zero N+1):
//   - Top-level KPIs (orgs, businesses, tasks, ceo_decisions, bots, queues)
//   - Org rows (`unit_kind='org'` or transparent existing units + explicit `unassigned`)
//   - Business rows (preserving each measure's OWN native window!) + financial_summary
//   - Operations (strictly separating live snapshot vs rolling last_24h)
//   - Dual-link Org × Business Matrix (NEVER inferring both sides from one link!)
//   - Prioritized CEO Decisions matching kpis.ceo_decisions
//   - True state-transition activity time summary (`peer_activity_spans.ts`)

import type { Database } from "bun:sqlite";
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
const round1 = (value: number): number => Math.round(value * 10) / 10;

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
  getHumanUnreadSummary: () => { total: number; action_count: number; info_count: number; human_peer_id: string | null };
  getBotDeliverySummary: () => {
    total: number;
    online_bot_stuck_total: number;
    offline_bot_queued_total: number;
    orphan_total: number;
  };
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

interface DecisionItem {
  id: string;
  source_kind: "approval" | "person_question" | "org_case" | "task_review" | "business_review" | "incident" | "bot_degraded";
  source_id: string | number;
  category: "approval" | "blocked" | "business_impact" | "ops_failure" | "review_due";
  category_label: string;
  severity_rank: number;
  title: string;
  detail: string;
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

export function createExecutiveOverviewModule(deps: ExecutiveOverviewDeps) {
  const { db, RequestValidationError } = deps;

  function buildExecutiveOverview(rawWindow: string | null | undefined, nowMs: number = Date.now()) {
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
       FROM tasks`,
    ).all() as TaskRowLite[];

    const parsedTasks = allTasks.map((t) => ({
      ...t,
      assignees: parseAssignees(t.assignees_json),
      isOverdue: t.status !== "done" && Boolean(t.due_at && Date.parse(t.due_at) < winEndMs),
    }));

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
      due_at: string;
    }> = [];
    try {
      openQuestions = db.query(
        `SELECT id, bot_id, task_id, title, question, situation, due_at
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

    // 2. Partition company_units cleanly by unit_kind (never overwriting or guessing)
    const explicitOrgs = allUnits.filter((u) => (u.unit_kind ?? "unit") === "org");
    const explicitBusinesses = allUnits.filter((u) => (u.unit_kind ?? "unit") === "business");
    const unclassifiedUnits = allUnits.filter((u) => (u.unit_kind ?? "unit") === "unit");

    const explicitOrgIdSet = new Set(explicitOrgs.map((u) => u.id));
    const explicitBizIdSet = new Set(explicitBusinesses.map((u) => u.id));

    // Deterministic unique org membership per bot (ONLY from explicit unit_kind='org' units!)
    const botToExplicitOrgIds = new Map<string, Set<number>>();
    for (const org of explicitOrgs) {
      for (const role of org.roles ?? []) {
        if (!role.bot_id || role.bot_id === deps.hubBotId) continue;
        let set = botToExplicitOrgIds.get(role.bot_id);
        if (!set) botToExplicitOrgIds.set(role.bot_id, set = new Set());
        set.add(org.id);
      }
    }

    // Map cycle bets -> business unit IDs (from company_cycles for business units)
    const cycleBizByTaskId = new Map<number, number>();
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
          }
        }
      }
      cycleTaskIdsByUnitId.set(unit.id, taskSet);
    }

    // 3. Build Orgs list (explicit orgs, or fallback to unclassified units transparently + unassigned row)
    const orgUnitsToDisplay = explicitOrgs.length > 0 ? explicitOrgs : unclassifiedUnits;
    const displayOrgIdSet = new Set(orgUnitsToDisplay.map((u) => u.id));

    // Bot -> display org mapping for org table & activity_time (unique membership only)
    const botToDisplayOrgIds = new Map<string, Set<number>>();
    for (const org of orgUnitsToDisplay) {
      for (const role of org.roles ?? []) {
        if (!role.bot_id || role.bot_id === deps.hubBotId) continue;
        let set = botToDisplayOrgIds.get(role.bot_id);
        if (!set) botToDisplayOrgIds.set(role.bot_id, set = new Set());
        set.add(org.id);
      }
    }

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

    const resolveTaskDisplayOrgId = (task: (typeof parsedTasks)[number]): number | null => {
      if (task.org_unit_id !== null && displayOrgIdSet.has(task.org_unit_id)) {
        return task.org_unit_id;
      }
      const matched = new Set<number>();
      for (const assignee of task.assignees) {
        if (assignee === deps.hubBotId) continue;
        const orgIds = botToDisplayOrgIds.get(assignee);
        if (orgIds) for (const oid of orgIds) matched.add(oid);
      }
      return matched.size === 1 ? [...matched][0]! : null;
    };

    const tasksByDisplayOrg = new Map<number | null, typeof parsedTasks>();
    for (const task of parsedTasks) {
      const oid = resolveTaskDisplayOrgId(task);
      let arr = tasksByDisplayOrg.get(oid);
      if (!arr) tasksByDisplayOrg.set(oid, arr = []);
      arr.push(task);
    }

    const buildOrgRow = (
      id: number | null,
      name: string,
      unitKind: string,
      leadSummary: string,
      botIds: string[],
      roomId: string | null,
      reviewDays: number | null,
      orgTasks: typeof parsedTasks,
    ) => {
      let windowDone = 0;
      let windowPlanned = 0;
      let inProgress = 0;
      let review = 0;
      let overdue = 0;
      for (const t of orgTasks) {
        if (t.status === "done") {
          if (t.completed_at && t.completed_at >= rangeStartIso && t.completed_at <= rangeEndIso) {
            windowDone += 1;
            windowPlanned += 1;
          }
        } else {
          windowPlanned += 1;
          if (t.status === "in_progress") inProgress += 1;
          if (t.status === "review") review += 1;
          if (t.isOverdue) overdue += 1;
        }
      }
      const blocked = botIds.filter((bid) => blockedCaseBots.has(bid) || degradedBotIds.has(bid)).length;
      const statusBadge = id === null
        ? "unassigned"
        : blocked > 0
          ? "blocked"
          : overdue > 0
            ? "delayed"
            : review > 0
              ? "waiting"
              : "normal";

      return {
        id,
        name,
        unit_kind: unitKind,
        lead_summary: leadSummary,
        bot_ids: botIds,
        bot_count: botIds.length,
        window_done: windowDone,
        window_planned: windowPlanned,
        in_progress: inProgress,
        review,
        overdue,
        blocked,
        status_badge: statusBadge,
        room_id: roomId,
        review_days: reviewDays,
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
        tasksByDisplayOrg.get(unit.id) ?? [],
      );
    });

    const unassignedBots = workerPeers.filter((b) => !assignedBotIds.has(b.id)).map((b) => b.id);
    const unassignedTasks = tasksByDisplayOrg.get(null) ?? [];
    if (unassignedBots.length > 0 || unassignedTasks.some((t) => t.status !== "done")) {
      orgRows.push(
        buildOrgRow(
          null,
          "미배정",
          "unassigned",
          "조직에 연결되지 않은 봇/업무",
          unassignedBots,
          null,
          null,
          unassignedTasks,
        ),
      );
    }

    // 4. Build Businesses list (preserving each measure's OWN native window!)
    const bizUnitsToDisplay = [
      ...explicitBusinesses,
      ...unclassifiedUnits.filter((u) => (u.measures ?? []).some((m) => m.kind === "result")),
    ];

    const tasksByBizUnit = new Map<number, typeof parsedTasks>();
    for (const task of parsedTasks) {
      const bizId = task.business_unit_id ?? cycleBizByTaskId.get(task.id) ?? null;
      if (bizId !== null) {
        let arr = tasksByBizUnit.get(bizId);
        if (!arr) tasksByBizUnit.set(bizId, arr = []);
        arr.push(task);
      }
    }

    let missingReviewsCount = 0;
    let missingMeasuresCount = 0;
    let bizOnTrack = 0;
    let bizWarning = 0;
    let bizUnmeasured = 0;

    const businessRows = bizUnitsToDisplay.map((unit) => {
      const resultMeasures = (unit.measures ?? []).filter((m) => m.kind === "result");
      const primary = resultMeasures[0] ?? null;
      const latestReading = primary?.readings?.at(-1) ?? null;
      const currentValue = primary?.now?.value ?? null;
      const readAt = primary?.now?.at || latestReading?.read_at || null;
      const unmeasuredReason = primary === null
        ? "결과 지표 미등록"
        : currentValue === null
          ? (latestReading?.note || "아직 측정 기록이 없습니다")
          : null;

      // Linked tasks: ONLY explicit tasks.business_unit_id OR explicit company_cycles.bets_json[].task_id
      const linkedSet = new Set<number>();
      for (const t of tasksByBizUnit.get(unit.id) ?? []) linkedSet.add(t.id);
      for (const tid of cycleTaskIdsByUnitId.get(unit.id) ?? []) linkedSet.add(tid);
      const linkedTaskIds = [...linkedSet].sort((a, b) => a - b);
      const linkedTasks = parsedTasks.filter((t) => linkedSet.has(t.id));
      const taskSteps = linkedTaskIds.length > 0
        ? {
            linked: true,
            done: linkedTasks.filter((t) => t.status === "done").length,
            total: linkedTasks.length,
            linked_task_ids: linkedTaskIds,
          }
        : {
            linked: false,
            done: null,
            total: null,
            linked_task_ids: [],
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
      if (!primary || currentValue === null) {
        status = cycleState === "draft" ? "draft" : "unmeasured";
        bizUnmeasured += 1;
      } else if (primary.reached) {
        status = "on_track";
        bizOnTrack += 1;
      } else if (reviewOverdue || (primary.target_by && Date.parse(primary.target_by) < winEndMs)) {
        status = "warning";
        bizWarning += 1;
      } else if (unit.past?.[0] && (unit.past[0].verdict === "stop" || unit.past[0].verdict === "change")) {
        status = "warning";
        bizWarning += 1;
      } else {
        status = "on_track";
        bizOnTrack += 1;
      }

      return {
        id: unit.id,
        name: unit.name,
        unit_kind: unit.unit_kind ?? "unit",
        goal: unit.goal,
        measure_id: primary?.id ?? null,
        measure_name: primary?.name ?? null,
        // Preserves this measure's OWN native window (never overwritten by top-level ?window=!)
        measure_window: primary?.window ?? null,
        current_value: currentValue,
        target_value: primary?.target ?? null,
        unit_label: primary?.unit_label ?? null,
        target_by: primary?.target_by || null,
        target_state: primary?.target_state ?? null,
        read_at: readAt,
        unmeasured_reason: unmeasuredReason,
        self_read: primary?.self_read ?? false,
        measures: resultMeasures.map((m) => ({
          id: m.id,
          name: m.name,
          window: m.window,
          unit_label: m.unit_label,
          current_value: m.now?.value ?? null,
          target_value: m.target,
          target_by: m.target_by || null,
          target_state: m.target_state,
          read_at: m.now?.at || null,
          self_read: m.self_read,
        })),
        task_steps: taskSteps,
        review_at: reviewAt,
        status,
        cycle_state: cycleState,
      };
    });

    const financial_summary = {
      revenue_cost_profit: { status: "unlinked" as const },
      customer_funnel: { status: "by_goal_measure" as const, count: businessRows.length },
    };

    // 5. Dual-link Org × Business Matrix (STRICT: both sides independently verified!)
    const matrixBusinesses = explicitBusinesses.map((b) => ({ id: b.id, name: b.name }));
    const matrixCellMap = new Map<string, { active_tasks: number; has_blocked: boolean; task_ids: number[] }>();
    for (const org of explicitOrgs) {
      for (const biz of explicitBusinesses) {
        matrixCellMap.set(`${org.id}:${biz.id}`, { active_tasks: 0, has_blocked: false, task_ids: [] });
      }
    }

    let missingBusinessCount = 0;
    let missingOrgCount = 0;
    let missingBothCount = 0;

    for (const task of parsedTasks) {
      if (task.status === "done") continue;

      // Verified business link: explicit tasks.business_unit_id OR explicit company_cycles.bets_json[].task_id on a unit_kind='business' unit
      let verifiedBizId: number | null = null;
      if (task.business_unit_id !== null && explicitBizIdSet.has(task.business_unit_id)) {
        verifiedBizId = task.business_unit_id;
      } else {
        const fromCycle = cycleBizByTaskId.get(task.id);
        if (fromCycle !== undefined && explicitBizIdSet.has(fromCycle)) {
          verifiedBizId = fromCycle;
        }
      }

      // Verified org link: explicit tasks.org_unit_id OR deterministic UNIQUE roles_json membership in exactly ONE unit_kind='org' unit
      let verifiedOrgId: number | null = null;
      if (task.org_unit_id !== null && explicitOrgIdSet.has(task.org_unit_id)) {
        verifiedOrgId = task.org_unit_id;
      } else {
        const matchedOrgs = new Set<number>();
        for (const assignee of task.assignees) {
          if (assignee === deps.hubBotId) continue;
          const orgIds = botToExplicitOrgIds.get(assignee);
          if (orgIds) {
            for (const oid of orgIds) matchedOrgs.add(oid);
          }
        }
        if (matchedOrgs.size === 1) {
          verifiedOrgId = [...matchedOrgs][0]!;
        }
      }

      if (verifiedOrgId !== null && verifiedBizId !== null) {
        const cell = matrixCellMap.get(`${verifiedOrgId}:${verifiedBizId}`);
        if (cell) {
          cell.active_tasks += 1;
          cell.task_ids.push(task.id);
          const taskHasBlockedBot = task.assignees.some((a) => blockedCaseBots.has(a) || degradedBotIds.has(a));
          if (task.isOverdue || taskHasBlockedBot) cell.has_blocked = true;
        }
      } else if (verifiedBizId === null && verifiedOrgId === null) {
        missingBothCount += 1;
      } else if (verifiedBizId === null) {
        missingBusinessCount += 1;
      } else {
        missingOrgCount += 1;
      }
    }

    const totalUnlinkedActive = missingBusinessCount + missingOrgCount + missingBothCount;
    const matrix = {
      businesses: matrixBusinesses,
      rows: explicitOrgs.map((org) => ({
        org_id: org.id,
        org_name: org.name,
        cells: explicitBusinesses.map((biz) => {
          const cell = matrixCellMap.get(`${org.id}:${biz.id}`)!;
          return {
            business_id: biz.id,
            active_tasks: cell.active_tasks,
            has_blocked: cell.has_blocked,
            task_ids: cell.task_ids,
          };
        }),
      })),
      unlinked_summary: {
        missing_business_count: missingBusinessCount,
        missing_org_count: missingOrgCount,
        missing_both_count: missingBothCount,
        total_unlinked_active: totalUnlinkedActive,
      },
      unlinked_tasks_count: totalUnlinkedActive,
    };

    // 6. Operations: strictly separate live snapshot vs rolling 24h
    const last24hIso = new Date(winEndMs - DAY_MS).toISOString();
    const last7dIso = new Date(winEndMs - 7 * DAY_MS).toISOString();

    let workingNowBots = 0;
    let waitingNowBots = 0;
    let idleNowBots = 0;
    let offlineBots = 0;
    for (const bot of workerPeers) {
      if (bot.status !== "online") {
        offlineBots += 1;
      } else if (bot.activity === "working") {
        workingNowBots += 1;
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

    const adapterErrorCount = workerPeers.filter((p) => p.backend_status === "degraded").length;

    const delivery24hRow = db.query(
      `SELECT COUNT(*) AS total,
              COALESCE(SUM(CASE WHEN delivered = 1 THEN 1 ELSE 0 END), 0) AS delivered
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

    const operations = {
      snapshot: {
        at: snapshotAtIso,
        working_now_bots: workingNowBots,
        waiting_now_bots: waitingNowBots,
        idle_now_bots: idleNowBots,
        offline_bots: offlineBots,
        human_unread_total: humanQueue.total,
        bot_delivery_total: botQueue.total,
        bot_online_stuck_total: botQueue.online_bot_stuck_total,
        orphan_total: botQueue.orphan_total,
        next_schedules_count: nextSchedulesCount,
        company_mode: compView.mode,
        missing_reviews_count: missingReviewsCount,
        missing_measures_count: missingMeasuresCount,
        open_incidents_count: openIncidents.length,
      },
      last_24h: {
        window_hours: 24,
        delayed_or_failed_count: delayedOrFailedCount,
        adapter_error_count: adapterErrorCount,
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
    };

    // 7. Prioritized CEO Decisions (SSOT matching kpis.ceo_decisions!)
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
      decisionsRaw.push({
        id: `question:${q.id}`,
        source_kind: "person_question",
        source_id: q.id,
        category: "blocked",
        category_label: "대표 확인 필요",
        severity_rank: 2,
        title: q.title || q.question.slice(0, 80) || "확인 질문",
        detail: (q.question || q.situation || "").slice(0, 240),
        due_at: q.due_at || null,
        room_id: null,
        task_id: q.task_id,
        bot_id: q.bot_id || null,
        unit_id: null,
        action_label: "답변하기",
        action_target: q.bot_id ? `direct:${q.bot_id}` : `direct:${deps.hubBotId}`,
      });
    }

    for (const oc of openOrgCases) {
      decisionsRaw.push({
        id: `org_case:${oc.key}`,
        source_kind: "org_case",
        source_id: oc.key,
        category: oc.decision ? "business_impact" : "blocked",
        category_label: oc.decision ? "조직 결정 필요" : "조직 이슈",
        severity_rank: 2,
        title: oc.title || oc.key,
        detail: (oc.summary || "").slice(0, 240),
        due_at: null,
        room_id: oc.bot_id ? `direct:${oc.bot_id}` : null,
        task_id: null,
        bot_id: oc.bot_id || null,
        unit_id: null,
        action_label: "이슈 확인",
        action_target: oc.bot_id ? `direct:${oc.bot_id}` : `direct:${deps.hubBotId}`,
      });
    }

    for (const inc of openIncidents) {
      decisionsRaw.push({
        id: `incident:${inc.target_key}`,
        source_kind: "incident",
        source_id: inc.target_key,
        category: "ops_failure",
        category_label: "운영 장애",
        severity_rank: 3,
        title: inc.title,
        detail: `감지 시각: ${inc.opened_at} (${inc.opened_by})`,
        due_at: null,
        room_id: `direct:${deps.hubBotId}`,
        task_id: null,
        bot_id: inc.opened_by || null,
        unit_id: null,
        action_label: "장애 확인",
        action_target: "/api/incidents",
      });
    }

    for (const bot of workerPeers) {
      if (bot.backend_status === "degraded") {
        decisionsRaw.push({
          id: `bot_degraded:${bot.id}`,
          source_kind: "bot_degraded",
          source_id: bot.id,
          category: "ops_failure",
          category_label: "어댑터 이상",
          severity_rank: 3,
          title: `${peerLabelMap.get(bot.id) ?? bot.id} 백엔드 저하`,
          detail: (bot.backend_error || "backend_status=degraded").slice(0, 240),
          due_at: null,
          room_id: `direct:${bot.id}`,
          task_id: null,
          bot_id: bot.id,
          unit_id: null,
          action_label: "봇 점검",
          action_target: `/api/peers/${bot.id}/inspector`,
        });
      }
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

    for (const biz of businessRows) {
      if (biz.review_at && Date.parse(biz.review_at) < winEndMs) {
        decisionsRaw.push({
          id: `business_review:${biz.id}`,
          source_kind: "business_review",
          source_id: biz.id,
          category: "review_due",
          category_label: "평가 기한 도래",
          severity_rank: 4,
          title: `${biz.name} 회차 평가 필요`,
          detail: `평가 예정일: ${biz.review_at}`,
          due_at: biz.review_at,
          room_id: null,
          task_id: null,
          bot_id: null,
          unit_id: biz.id,
          action_label: "사업 보기",
          action_target: "/api/hubbot/company",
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

    const decisions = decisionsRaw.map(({ severity_rank: _rank, ...rest }) => rest);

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

    // 9. Top-level KPIs (SSOT)
    let openTasks = 0;
    let inProgressTasks = 0;
    let reviewTasks = 0;
    let queuedTasks = 0;
    let overdueTasks = 0;
    let doneTotal = 0;
    let doneInWindow = 0;

    for (const t of parsedTasks) {
      if (t.status === "done") {
        doneTotal += 1;
        if (t.completed_at && t.completed_at >= rangeStartIso && t.completed_at <= rangeEndIso) {
          doneInWindow += 1;
        }
      } else {
        openTasks += 1;
        if (t.status === "in_progress") inProgressTasks += 1;
        else if (t.status === "review") reviewTasks += 1;
        else queuedTasks += 1;
        if (t.isOverdue) overdueTasks += 1;
      }
    }

    const completionDenom = doneInWindow + openTasks;
    const completionRatePct = completionDenom > 0 ? round1((doneInWindow / completionDenom) * 100) : null;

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
        open: openTasks,
        in_progress: inProgressTasks,
        review: reviewTasks,
        queued: queuedTasks,
        overdue: overdueTasks,
        done_total: doneTotal,
        done_in_window: doneInWindow,
        completion_rate_pct: completionRatePct,
      },
      ceo_decisions: {
        total: decisions.length,
        approvals_pending: decisions.filter((d) => d.source_kind === "approval").length,
        questions_open: decisions.filter((d) => d.source_kind === "person_question").length,
        org_problems: decisions.filter((d) =>
          d.source_kind === "org_case" || d.source_kind === "task_review" || d.source_kind === "business_review",
        ).length,
        operational_alerts: decisions.filter((d) =>
          d.source_kind === "incident" || d.source_kind === "bot_degraded",
        ).length,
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
        bot_delivery_total: botQueue.total,
        bot_online_stuck_total: botQueue.online_bot_stuck_total,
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

  return { buildExecutiveOverview };
}
