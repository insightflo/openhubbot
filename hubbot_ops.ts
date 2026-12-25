/**
 * HubBot operations: proactive "needs you" briefing, stall watchdog,
 * vendor-agnostic shared decision memory and conductor missions.
 *
 * This module is a clean-room implementation. It only depends on Bun's
 * built-in SQLite driver plus the small host adapter the broker passes in, so
 * the broker stays the single owner of transport, rooms and peer state.
 *
 * Licensed under AGPL-3.0 (see LICENSE).
 */

import type { Database } from "bun:sqlite";
import {
  HUBBOT_ID,
  HUBBOT_NAME,
  HUBBOT_ROOM_ID,
  classifyHubBotPeerCategory,
  hostAssignmentRejectionMessage,
  isAssignableWorkerBot,
  peerLabel,
  type HubBotPeerView,
  type HubBotTaskInfo,
  type HubBotDefaultGuideline,
} from "./hubbot_shared.ts";

// ---------------------------------------------------------------------------
// Shared shapes
// ---------------------------------------------------------------------------

export interface HubBotOpsApproval {
  id: number;
  title: string;
  status: string;
  requester_alias?: string;
  requester_id?: string;
  room_id?: string | null;
  created_at?: string | null;
}

export interface HubBotOpsTaskInfo extends HubBotTaskInfo {
  room_id?: string | null;
  latest_update?: string | null;
  updated_at?: string | null;
  /** Kind of the newest task update entry (`reply` | `followup` | `note` | `status`). */
  last_update_kind?: string | null;
  /** Peer id that wrote the newest task update entry. */
  last_update_by?: string | null;
  /** Assignees that already replied to the task (human-owned completion). */
  responded?: string[];
  /** True when the task room currently holds a human message nobody answered. */
  has_unanswered_human_message?: boolean;
}

export interface HubBotOpsUnansweredRoom {
  peer_id: string;
  room_id: string;
  count: number;
  oldest_at: string | null;
}

export interface HubBotOpsMessage {
  id: number;
  from_id: string;
  text: string;
  created_at: string;
}

export interface HubBotWatchdogSettings {
  proactive_watchdog: boolean;
  stall_threshold_minutes: number;
  watchdog_cooldown_minutes: number;
  /** Global quiet window between two proactive watchdog posts (0 disables). */
  watchdog_global_cooldown_minutes?: number;
}

export interface HubBotOpsHost {
  listPeers(): HubBotPeerView[];
  listTasks(): HubBotOpsTaskInfo[];
  listPendingApprovals(limit?: number): HubBotOpsApproval[];
  listUnansweredRooms(): HubBotOpsUnansweredRoom[];
  /** Task ids whose every open schedule is a `pending` slot after `now`. */
  listFutureScheduledTaskIds?(now: number): Set<number>;
  postToHubChat(text: string, opts?: { deferNotifications?: boolean }): HubBotOpsMessage & { flushNotifications?: () => void };
  broadcastSnapshot(): void;
  getWatchdogConfig(): HubBotWatchdogSettings;
  createMissionTask(input: { title: string; description: string; assignee_id: string; deferNotifications?: boolean }): {
    task_id: number;
    room_id: string;
    flushNotifications?: () => void;
  };
  /**
   * Optional durable watchdog state (broker wires it to `hub_settings`), so the
   * 4-hour per-alert / 30-minute global cooldowns survive broker restarts and a
   * restart never re-spams already-seen alerts into the chat room.
   */
  getWatchdogState?(): HubBotWatchdogState | null;
  saveWatchdogState?(state: HubBotWatchdogState): void;
  /** Optional autonomy flag: when true the briefing isolates human-only approvals. */
  isAutonomousMode?(): boolean;
}

export interface HubBotWatchdogState {
  /** `alert key -> epoch ms of the last post/handled stamp`. */
  cooldowns: Record<string, number>;
  /** Epoch ms of the last proactive watchdog chat post (0 = never). */
  last_post_at: number;
}

/** Persisted cooldown entries older than this are pruned on every save. */
export const HUBBOT_WATCHDOG_COOLDOWN_RETENTION_MS = 24 * 60 * 60_000;

export interface HubBotWatchdogAlert {
  key: string;
  line: string;
}

export class HubBotOpsError extends Error {
  constructor(
    message: string,
    readonly status: number = 400,
    readonly code: string = "invalid_request",
  ) {
    super(message);
    this.name = "HubBotOpsError";
  }
}

// ---------------------------------------------------------------------------
// Briefing shapes
// ---------------------------------------------------------------------------

export interface HubBotBriefingApproval {
  id: number;
  peer_id: string;
  peer_name: string;
  title: string;
  room_id: string;
  age_minutes: number;
}

export interface HubBotBriefingStalledTask {
  id: number;
  title: string;
  room_id: string;
  assignees: string[];
  assignee_names: string[];
  idle_minutes: number;
}

export interface HubBotBriefingDegradedBot {
  id: string;
  name: string;
  backend_error: string;
}

export interface HubBotBriefingUnansweredRoom {
  peer_id: string;
  peer_name: string;
  room_id: string;
  count: number;
  oldest_minutes: number;
}

export interface HubBotBriefingIdleBot {
  id: string;
  name: string;
  active_tasks: number;
}

export interface HubBotBriefingDueSoonTask {
  id: number;
  title: string;
  room_id: string;
  assignees: string[];
  assignee_names: string[];
  /** Normalized ISO-8601 UTC deadline. */
  due_at: string;
  /** Negative = overdue, positive = hours left. */
  hours_remaining: number;
  overdue: boolean;
}

export interface HubBotBriefing {
  generated_at: number;
  needs_you_count: number;
  summary: string;
  pending_approvals: HubBotBriefingApproval[];
  stalled_tasks: HubBotBriefingStalledTask[];
  degraded_bots: HubBotBriefingDegradedBot[];
  unanswered_rooms: HubBotBriefingUnansweredRoom[];
  idle_bots: HubBotBriefingIdleBot[];
  /**
   * Additive: non-done tasks whose deadline is overdue or within 24 hours.
   * Tasks without `due_at` never appear here, so `needs_you_count` (and every
   * legacy briefing assertion) stays untouched on a deadline-free hub.
   */
  due_soon_tasks?: HubBotBriefingDueSoonTask[];
  /**
   * Additive: how many false-positive signals active `suppression` memories
   * removed from `unanswered_rooms` / `stalled_tasks` / `degraded_bots`.
   */
  suppressed_count?: number;
  /** Operational watch signals (stalled + degraded + unanswered), always after suppression. */
  ops_watch_count?: number;
  /** "autonomous" = needs_you_count counts human approvals only; "builtin_stage1" = legacy sum. */
  mode?: "autonomous" | "builtin_stage1";
}

/** A task counts as "due soon" from this many hours before its deadline. */
export const HUBBOT_DUE_SOON_WINDOW_HOURS = 24;

export interface HubBotWatchdogScanInput {
  post_to_chat?: boolean;
  force?: boolean;
  /**
   * Stamp the fresh alerts' cooldowns even though no chat post happened.
   * Defaults to `true` exactly when the scan would have posted (post_to_chat is
   * not false, nothing is held by the global quiet window and the watchdog is
   * enabled); a held/disabled alert is therefore never silently consumed.
   */
  record_cooldowns?: boolean;
}

export interface HubBotWatchdogScanResult {
  ok: true;
  posted: boolean;
  new_alerts_count: number;
  briefing: HubBotBriefing;
  message: HubBotOpsMessage | null;
  /**
   * Additive: the fresh (never-posted, not-cooling-down) signals of this scan.
   * Autonomous mode hands these to the LLM in the background instead of ever
   * posting the mechanical `🐝 확인이 필요한 항목 N건이에요.` template.
   */
  fresh_alerts: HubBotWatchdogAlert[];
}

// ---------------------------------------------------------------------------
// Shared decision memory shapes
// ---------------------------------------------------------------------------

/**
 * Memory tiers: `rule`/`canon`/`mistake` are the classic shared decision
 * cards; `suppression` silences false-positive briefing alerts, and
 * `dossier`/`fact` carry long-lived per-subject reference knowledge.
 */
export type HubBotMemoryKind = "rule" | "canon" | "guideline" | "mistake" | "suppression" | "dossier" | "fact";

export interface SharedMemoryCard {
  id: number;
  title: string;
  rule: string;
  scope: string;
  tags: string[];
  source_bot: string;
  active: boolean;
  created_at: number;
  updated_at: number;
  kind?: HubBotMemoryKind;
  evidence?: string;
  verified?: boolean;
  superseded_by?: number | null;
  coupled_tags?: string[];
  /** Message that produced this memory (provenance), when known. */
  source_message_id?: number | null;
  /** Epoch ms after which the memory stops participating (TTL), when set. */
  expires_at?: number | null;
  /** Times `searchMemories` surfaced this memory. */
  hit_count?: number;
  /** Epoch ms of the last `searchMemories` hit. */
  last_used_at?: number | null;
}

export interface MemoryTargetPeer {
  id?: string | null;
  alias?: string | null;
  label?: string | null;
}

export interface MemoryDeliveryFilterOptions {
  forPeerDelivery?: boolean;
  targetPeer?: MemoryTargetPeer | null;
}

export interface HubBotSeedDefaultGuidelinesOptions {
  /**
   * Legacy-catalog startup migration mode: every v5/v6 default existed once, so
   * a missing `default:<id>` row means the operator deliberately deleted it and
   * startup must not resurrect it. The explicit on-demand restore endpoint
   * leaves this false and may recreate missing rows.
   */
  preserveMissingLegacyDefaults?: boolean;
}

export interface HubBotSeedDefaultGuidelinesResult {
  created: SharedMemoryCard[];
  updated: SharedMemoryCard[];
  skipped: number;
  memories: SharedMemoryCard[];
}

/**
 * Rule text of the previous v5 built-in catalog. The live v6 catalog cannot be
 * used to detect user edits during migration, so this immutable snapshot is the
 * comparison baseline required by the v5 → v6 upgrade contract.
 */
const HUBBOT_V5_DEFAULT_GUIDELINE_RULES: Readonly<Record<string, string>> = {
  "status-first": "요청을 받으면 먼저 연결된 봇·진행 중 업무·승인 대기 현황을 확인하고 핵심 상태를 1~2문장으로 요약한 뒤 실행한다.",
  "balanced-delegation": "작업이 몰린 봇보다 유휴 상태이면서 역할에 맞는 봇에 우선 배정하고, 위임 시 목표·범위·완료 검증 기준을 함께 명시한다.",
  "verify-before-alert": "경보를 올리기 전에 반드시 해당 방의 최근 메시지를 먼저 읽어 실제 상황을 확인한다. 오탐으로 판명되면 사용자를 반복해서 괴롭히지 말고 suppress_false_positive로 억제 규칙을 등록한다.",
  "single-chat-room": "대화는 direct:hubbot 한 곳에서 유지하고 task:* 업무방으로 자동 분리하지 않는다. 오래 걸리거나 병렬인 작업은 start_background_job으로 위임한다.",
  "dossier-provenance": "프로젝트·방 상태는 upsert_dossier로 최신 브리프를 유지하되, 사용자에게는 '도시에·scope' 같은 내부 용어나 #메시지ID를 남발하지 않고 출처 확인 요청이나 분쟁 검증 시에만 최소 표기한다.",
  "self-audit-first": "운영 드리프트가 의심되면 먼저 ops_self_audit로 허브 상태를 점검하고 update_hub_settings로 설정을 정돈한다.",
  "approval-gate": "삭제·배포·외부 전송·설정 덮어쓰기 등 되돌리기 어려운 변경은 실행 전에 반드시 사용자 승인을 요청하며 영향 범위와 대안을 간결히 제시한다.",
  "stall-recovery": "봇 응답 지연·정체·오프라인이 감지되면 맹목적 재시도 대신 원인을 먼저 진단하고 복구 방법 또는 대체 봇 전환안을 제시한다.",
  "concise-ops-memory": "보고는 핵심 결론·변경 사항·남은 액션 순으로 간결히 작성하고, 반복되는 운영 이슈는 검증된 근거와 함께 공유 운영 규칙으로 기록한다.",
  "host_vs_agent_separation": "openbot-host 등 서버·실행 환경 호스트는 상태 모니터링·복구 대상일 뿐 업무 배정·유휴 추천 대상에서 제외하고, 실제 에이전트 봇에만 업무를 배정한다.",
  "display_name_only": "봇을 안내할 때 내부 ID나 *-agent-<uuid> 코드 대신 등록된 표시 이름(display_name)으로 말하고, 필요 시 소속 호스트만 괄호로 보조 표기한다.",
  "room_evidence_first": "봇의 진행 여부·산출물·막힘을 판단하기 전에 업무 목록만 보지 말고 관련 그룹방·업무방·봇 1:1방의 최근 메시지(list_rooms·read_room_messages·search_messages)를 먼저 확인해 실제 진행 흔적을 정확히 파악한다.",
  "scheduled_routine_ownership": "주기적 감시·정기 브리핑·지속 추진 요청은 정적 메모에만 두지 말고 예약 루틴(create_routine)으로 등록해 스스로 깨어나 점검하며, 변경·막힘·마감 임박 시에만 간결히 보고한다.",
  "proactive_fleet_and_decision_loop": "구버전 호스트·오프라인·폭주 봇은 인프라 감사(fleet_health_audit)로 먼저 확인해 업데이트·중단·재연결을 제안하고, 봇 보고에 사람 결정이 필요하면 승인·결정 카드(create_decision_card)로 수거해 결정 즉시 해당 봇과 방에 회신한다.",
  "executive_time_and_tone": "모든 날짜·시각과 '오늘/내일'은 사용자 설정 시간대(current_time) 기준으로 환산하고, 도시에·scope·폐루프·probe 같은 내부 개발 용어 대신 자연스러운 비서 한국어로 마감 임박과 추천안을 먼저 보고한다.",
  "secretary_action_boundary": "사용자 액션에는 본인인증·결제·계정·토큰·최종 결정만 올리고, 봇 무응답 확인·보고 독촉·자체 점검은 비서가 맡아 처리하거나 제안한다. 조회·브리핑 요청 중 임의로 발신 확인 카드를 띄우지 않는다.",
  "cross-room-read-scope": "미참여 그룹·업무방과 타 봇 1:1방(direct:<봇>)은 list_rooms(kind=direct)·read_room_messages·search_messages로 근거 확인용 읽기 전용 조회만 하고, 원문 인용·타 방 전달을 최소화하며 요청 없이 타 봇 방에 발신하지 않는다.",
  "intake-and-delayed-checkpoints": "요청 접수 시 결론·담당 봇·구체 동작·제약·다음 보고 조건을 1~2문장 ~해요체로 답하고, 확인/미확인 근거를 구분하며 모호하면 질문 1개만 묻는다(직접 [선택지] 금지). 장기 작업은 '아직 진행·대기 대상·알림 트리거·다음 확인 시각'을 상태 변화 시 1회 보고하고, 막힘은 '⚠️ 막힘: 원인 / 필요한 조치 / 재개 조건'으로 보고·해소 시 정정한다(음성 통화 땐 템플릿 없이 1~3문장 구어체).",
};

/**
 * Immutable rule text of the v6 built-in catalog. Rows upgraded in place from
 * v5 to v6 legitimately have `updated_at > created_at`, so the v6 snapshot (not
 * the live v7 catalog) is required to distinguish untouched defaults from real
 * operator edits during the v6 → v7 migration.
 */
const HUBBOT_V6_DEFAULT_GUIDELINE_RULES: Readonly<Record<string, string>> = {
  "status-first": "요청을 받으면 먼저 봇·진행 업무·승인 대기 현황을 확인하고 핵심 상태를 1~2문장으로 요약한 뒤 실행한다.",
  "balanced-delegation": "작업이 몰린 봇보다 유휴하고 역할에 맞는 봇에 우선 배정하고, 목표·범위·완료 검증 기준을 함께 명시한다.",
  "verify-before-alert": "경보 전 해당 방 최근 메시지를 읽어 실제 상황을 확인한다. 오탐이면 반복 알림 없이 suppress_false_positive로 억제 규칙을 등록한다.",
  "single-chat-room": "대화는 direct:hubbot에 유지하고 task:*로 자동 분리하지 않는다. 오래 걸리거나 병렬인 작업은 start_background_job으로 위임한다.",
  "dossier-provenance": "프로젝트·방 상태는 upsert_dossier로 최신화하되, 내부 용어나 #메시지ID는 출처 확인·분쟁 검증 시에만 최소 표기한다.",
  "self-audit-first": "운영 드리프트가 의심되면 ops_self_audit로 점검하고 update_hub_settings로 설정을 정돈한다.",
  "approval-gate": "삭제·배포·외부 전송·설정 덮어쓰기는 승인받는다. 지시의 맹점·비효율·일정 충돌·기술/비즈니스 리스크는 즉시 짚고 구체적 대안 2가지 이상을 제시한다.",
  "stall-recovery": "봇 지연·정체·오프라인은 맹목적 재시도 대신 원인을 진단하고 복구 방법이나 대체 봇 전환안을 제시한다.",
  "concise-ops-memory": "모든 답변은 결론·핵심 요약(TL;DR)을 최상단에 두고 세부 근거는 불릿으로 구조화한다. 반복 운영 이슈는 검증 근거와 함께 공유 운영 규칙으로 기록한다.",
  "host_vs_agent_separation": "openbot-host 등 호스트는 모니터링·복구 대상일 뿐 업무 배정·유휴 추천에서 제외하고 실제 에이전트 봇에만 배정한다.",
  "display_name_only": "봇은 내부 ID나 *-agent-<uuid> 대신 표시 이름(display_name)으로 부르고 필요 시 소속 호스트만 괄호로 덧붙인다.",
  "room_evidence_first": "진행·산출물·막힘 판단 전 관련 방의 최근 대화를 먼저 확인하고, 전체 봇·일정·공용 원장·타 방 대화를 교차 파악해 누락·지연을 선제 조율한다. 완료·기록된 건은 재독촉하지 않는다.",
  "scheduled_routine_ownership": "주기적 감시·정기 브리핑은 create_routine으로 등록해 스스로 점검하고, 변경·막힘·마감 임박 시에만 간결히 보고한다.",
  "proactive_fleet_and_decision_loop": "구버전·오프라인·폭주는 fleet_health_audit로 진단하고, 사람 결정이 필요하면 create_decision_card로 수거해 결정 즉시 회신한다.",
  "executive_time_and_tone": "날짜·시각은 current_time 기준으로 환산하고, 감정적 미사여구 없이 정중하되 단호하고 간결한 그룹 비서실장 비즈니스 격식체를 유지한다. 내부 개발 용어 대신 자연어로 보고하되 음성 통화 땐 템플릿 없이 1~3문장 구어체로 답한다.",
  "secretary_action_boundary": "사용자 액션에는 본인인증·결제·계정·토큰·최종 결정만 올리고, 무응답 확인·독촉·자체 점검은 비서가 처리하거나 제안한다. 조회 중 임의 발신 확인 카드를 띄우지 않는다.",
  "cross-room-read-scope": "미참여 방과 타 봇 1:1방은 list_rooms(kind=direct)·read_room_messages·search_messages로 읽기 전용 확인만 하고, 요청 없이 타 봇 방에 발신하지 않는다.",
  "intake-and-delayed-checkpoints": "모호한 지시는 추측해 진행하지 말고 의사결정 핵심 질문 최대 3가지만 먼저 확인한다. 명확한 요청은 결론·담당 봇·구체 동작·제약·다음 보고 조건을 간결히 답하고, 장기 작업은 상태 변화 시 진행·대기·다음 확인 시각을 1회 보고한다. 막힘은 원인·필요 조치·재개 조건으로 보고한다(음성 통화 땐 템플릿 없이 1~3문장 구어체).",
};

export interface SharedMemoryInput {
  title: string;
  rule: string;
  scope?: string;
  tags?: string[];
  source_bot?: string;
  active?: boolean;
  kind?: HubBotMemoryKind;
  evidence?: string;
  verified?: boolean;
  coupled_tags?: string[];
  /** Provenance: id of the message this memory was distilled from. */
  source_message_id?: number | null;
  /** Absolute TTL: epoch ms after which the memory is considered expired. */
  expires_at?: number | null;
  /** Relative TTL: `expires_at = now + ttl_hours * 3_600_000` (ignored when `expires_at` is set). */
  ttl_hours?: number;
  /** Single prior memory to deactivate (`active = 0, superseded_by = newId`). */
  supersedes_id?: number | null;
  /** When true (with a non-empty scope), deactivate every prior ACTIVE memory with the same `(kind, scope)`. */
  upsert_by_scope?: boolean;
}

/** LLM-free ranked memory search options. */
export interface HubBotMemorySearchOptions {
  q?: string;
  kind?: string;
  scope?: string;
  limit?: number;
}

/** Compact memory-hygiene snapshot for the self-audit endpoint. */
export interface HubBotMemoryHygiene {
  total_active: number;
  expired_count: number;
  duplicate_titles: number;
  dossier_count: number;
  suppression_count: number;
}

/**
 * Narrow bridge the broker wires to `HubBotSkillsManager` so ops can use the
 * MISTOLOGY compact preflight without importing the whole skill pack.
 */
export interface HubBotOpsSkillsBridge {
  isSkillEnabled(id: string): boolean;
  buildMistologyPreflight(queryText: string, limit?: number, options?: MemoryDeliveryFilterOptions): string;
}

// ---------------------------------------------------------------------------
// Mission shapes
// ---------------------------------------------------------------------------

export type HubBotMissionStepStatus = "pending" | "in_progress" | "done" | "blocked" | "cancelled";
export type HubBotMissionStatus = "draft" | "running" | "completed" | "cancelled";

export interface HubBotMissionStep {
  index: number;
  title: string;
  instruction: string;
  assignee_id: string;
  assignee_name: string;
  task_id: number | null;
  room_id: string;
  status: HubBotMissionStepStatus;
  latest_update: string;
  /** 1-based step numbers that must be done before this step may dispatch. */
  depends_on: number[];
  /** Durable dispatch-attempt counter; 0 means never launched. */
  attempt: number;
  /** Bounded completion evidence copied from the finished upstream task. */
  evidence: string;
  // Optional guardrail / stall fields: absent on legacy missions.
  /** Required deliverable; when set, a bare "완료" cannot finish the step. */
  expected_output?: string;
  /** Dispatch attempts allowed before a rejected step is escalated (1..5, default 2). */
  max_attempts?: number;
  /** Stall windows counted for the current attempt. */
  stall_count?: number;
  /** Stall windows allowed before the step is blocked (1..5, default 2). */
  max_stalls?: number;
  last_guardrail_reason?: string;
  /** Epoch ms of the last counted stall; makes counting once-per-window. */
  last_stall_checked_at?: number;
  /** Set when the step is escalated; cleared by a retry or an accepted completion. */
  replan_required?: boolean;
}

export interface HubBotMission {
  id: number;
  title: string;
  goal: string;
  status: HubBotMissionStatus;
  steps: HubBotMissionStep[];
  summary: string;
  created_at: number;
  updated_at: number;
  version: number;
}

export interface HubBotMissionProgress {
  total: number;
  done: number;
  in_progress: number;
  pending: number;
}

export interface HubBotMissionView extends HubBotMission {
  progress: HubBotMissionProgress;
}

export interface HubBotMissionEffect {
  id: number;
  mission_id: number;
  step_index: number;
  attempt: number;
  effect_type: string;
  idempotency_key: string;
  task_id: number | null;
  status: string;
  evidence_summary: string;
  created_at: string;
}

// ---------------------------------------------------------------------------
// Small helpers
// ---------------------------------------------------------------------------

const MEMORY_TITLE_MAX = 120;
const MEMORY_RULE_MAX = 1000;
const MEMORY_SCOPE_MAX = 60;
const MISSION_TITLE_MAX = 120;
const MISSION_GOAL_MAX = 2000;
const MISSION_STEP_TITLE_MAX = 140;
const MISSION_STEP_INSTRUCTION_MAX = 2000;
const MAX_MISSION_STEPS = 12;
const MISSION_EXPECTED_OUTPUT_MAX = 300;
const MISSION_DEFAULT_MAX_ATTEMPTS = 2;
const MISSION_DEFAULT_MAX_STALLS = 2;
const MISSION_LIMIT_CEILING = 5;
const MISSION_MIN_OUTPUT_CHARS = 6;
/** Completion texts that carry no deliverable (compared without spaces/punctuation). */
const MISSION_BARE_COMPLETIONS: ReadonlySet<string> = new Set([
  "완료", "완료했습니다", "완료하였습니다", "완료되었습니다", "작업완료", "작업완료했습니다",
  "done", "ok", "okay", "끝", "completed", "finished", "taskcompleted", "허브봇미션단계실행",
]);

function hasSubstantiveOutput(update: string): boolean {
  const text = update.trim();
  const bare = text.toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
  return text.length >= MISSION_MIN_OUTPUT_CHARS && bare.length > 0 && !MISSION_BARE_COMPLETIONS.has(bare);
}

function isMissionLimit(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 1 && value <= MISSION_LIMIT_CEILING;
}

function asString(value: unknown, max = 4000): string {
  return typeof value === "string" ? value.trim().slice(0, max) : "";
}

function clip(value: string, max: number): string {
  const clean = (value ?? "").replace(/\s+/g, " ").trim();
  return clean.length > max ? `${clean.slice(0, Math.max(1, max - 1))}…` : clean;
}

function formatUnansweredRoomLabel(roomId: string): string {
  const trimmed = (roomId ?? "").trim();
  if (!trimmed || trimmed.startsWith("direct:")) return "1:1 대화";
  if (trimmed.startsWith("task:")) return `업무 #${trimmed.slice("task:".length)}`;
  if (trimmed.startsWith("grp:")) return `그룹방 ${trimmed.slice("grp:".length)}`;
  if (trimmed.startsWith("room:")) return `채팅방 ${trimmed.slice("room:".length)}`;
  if (trimmed.startsWith("peer:")) return "봇 1:1 대화";
  return trimmed;
}

function parseStringArray(raw: unknown): string[] {
  if (!Array.isArray(raw)) return [];
  const out: string[] = [];
  for (const item of raw) {
    if (typeof item !== "string") continue;
    // Default-guideline marker tags (`default:<id>`) can exceed 40 chars;
    // truncating them breaks idempotent seeding. Keep the cap small but large
    // enough for stable machine-readable tags.
    const value = item.trim().slice(0, 64);
    if (value && !out.includes(value)) out.push(value);
    if (out.length >= 12) break;
  }
  return out;
}

function parseTagsJson(raw: string | null | undefined): string[] {
  if (!raw) return [];
  try {
    return parseStringArray(JSON.parse(raw));
  } catch {
    return [];
  }
}

export const MEMORY_KINDS: ReadonlySet<string> = new Set(["rule", "canon", "guideline", "mistake", "suppression", "dossier", "fact"]);

export function parseMemoryKind(raw: unknown): HubBotMemoryKind {
  const value = typeof raw === "string" ? raw.trim().toLowerCase() : "";
  return MEMORY_KINDS.has(value) ? (value as HubBotMemoryKind) : "rule";
}

/** Positive integer or `null` (never throws on junk input). */
function normalizePositiveInt(raw: unknown): number | null {
  const value = Number(raw);
  return Number.isFinite(value) && Number.isInteger(value) && value > 0 ? value : null;
}

/** Resolves `expires_at` / `ttl_hours` into one absolute epoch-ms TTL. */
function resolveMemoryExpiresAt(input: SharedMemoryInput, now = Date.now()): number | null {
  const explicit = Number(input.expires_at);
  if (Number.isFinite(explicit) && explicit > 0) return Math.round(explicit);
  const ttlHours = Number(input.ttl_hours);
  if (Number.isFinite(ttlHours) && ttlHours > 0) return Math.round(now + ttlHours * 3_600_000);
  return null;
}

function parseStepsJson(raw: string | null | undefined): HubBotMissionStep[] {
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.map((item, idx) => normalizeStoredStep(item, idx));
  } catch {
    return [];
  }
}

function normalizeStoredStep(raw: unknown, idx: number): HubBotMissionStep {
  const obj = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const status = asString(obj.status, 20) as HubBotMissionStepStatus;
  const validStatus: HubBotMissionStepStatus[] = ["pending", "in_progress", "done", "blocked", "cancelled"];
  const taskId = typeof obj.task_id === "number" && Number.isInteger(obj.task_id) && obj.task_id > 0
    ? Number(obj.task_id)
    : null;
  return {
    index: typeof obj.index === "number" && Number.isInteger(obj.index) ? Number(obj.index) : idx + 1,
    title: asString(obj.title, MISSION_STEP_TITLE_MAX),
    instruction: asString(obj.instruction, MISSION_STEP_INSTRUCTION_MAX),
    assignee_id: asString(obj.assignee_id, 120),
    assignee_name: asString(obj.assignee_name, 120),
    task_id: taskId,
    room_id: asString(obj.room_id, 160),
    status: validStatus.includes(status) ? status : "pending",
    latest_update: asString(obj.latest_update, 500),
    depends_on: Array.isArray(obj.depends_on)
      ? obj.depends_on.filter((dep): dep is number => typeof dep === "number" && Number.isInteger(dep) && dep > 0)
      : [],
    attempt: typeof obj.attempt === "number" && Number.isInteger(obj.attempt) && obj.attempt >= 0 ? Number(obj.attempt) : 0,
    evidence: asString(obj.evidence, 500),
    ...(asString(obj.expected_output) ? { expected_output: asString(obj.expected_output, MISSION_EXPECTED_OUTPUT_MAX) } : {}),
    ...(isMissionLimit(obj.max_attempts) ? { max_attempts: obj.max_attempts } : {}),
    ...(isMissionLimit(obj.max_stalls) ? { max_stalls: obj.max_stalls } : {}),
    ...(typeof obj.stall_count === "number" && Number.isInteger(obj.stall_count) && obj.stall_count > 0
      ? { stall_count: obj.stall_count }
      : {}),
    ...(asString(obj.last_guardrail_reason) ? { last_guardrail_reason: asString(obj.last_guardrail_reason, 500) } : {}),
    ...(typeof obj.last_stall_checked_at === "number" && Number.isFinite(obj.last_stall_checked_at)
      ? { last_stall_checked_at: obj.last_stall_checked_at }
      : {}),
    ...(obj.replan_required === true ? { replan_required: true } : {}),
  };
}

function peerLabelOf(peer: HubBotPeerView | undefined): string {
  if (!peer) return "";
  return peerLabel(peer) || peer.id;
}

/**
 * Idle bots that can actually take work. Server host runtimes
 * (`kind: "openbot-host"`) are monitoring targets only and MUST never appear.
 */
export function listIdleBots(
  peers: readonly HubBotPeerView[],
  activeTaskCounts?: Map<string, number>,
): HubBotPeerView[] {
  return peers
    .filter(isAssignableWorkerBot)
    .filter((peer) => peer.status === "online" && !isDegradedPeer(peer))
    .filter((peer) => (activeTaskCounts ? (activeTaskCounts.get(peer.id) ?? 0) : (peer.active_tasks ?? 0)) === 0)
    .sort((a, b) => peerLabelOf(a).localeCompare(peerLabelOf(b)));
}

/**
 * Single recommendation target for "유휴 봇에 업무 배분". Never returns a
 * server host environment and never returns a human or HubBot itself.
 */
export function recommendIdleBot(
  peers: readonly HubBotPeerView[],
  activeTaskCounts?: Map<string, number>,
): HubBotPeerView | null {
  return listIdleBots(peers, activeTaskCounts)[0] ?? null;
}

/** One planned mission step (before it becomes a real task). */
export interface HubBotMissionPlanStep {
  title: string;
  assignee_id: string;
  assignee_name: string;
}

/**
 * Deterministic mission planning: split the goal into clauses and distribute
 * them round-robin across ASSIGNABLE agent bots only. Hosts are never planned.
 */
export function autoPlanMission(
  goal: string,
  available: readonly HubBotPeerView[],
  maxSteps = MAX_MISSION_STEPS,
): HubBotMissionPlanStep[] {
  const clauses = splitMissionGoalClauses(goal).slice(0, Math.max(1, maxSteps));
  const bots = available.filter(isAssignableWorkerBot);
  return clauses.map((clause, idx) => {
    const bot = bots.length ? bots[idx % bots.length] : undefined;
    return {
      title: clip(clause, MISSION_STEP_TITLE_MAX),
      assignee_id: bot?.id ?? "",
      assignee_name: bot ? peerLabelOf(bot) : "",
    };
  });
}

/** Throws a helpful Korean error when a mutation targets a server host. */
export function assertAssignableTarget(assigneeId: string | null | undefined, peers: readonly HubBotPeerView[]): void {
  const id = (assigneeId ?? "").trim();
  if (!id) return;
  const peer = peers.find((entry) => entry.id === id);
  if (!peer) return;
  if (classifyHubBotPeerCategory(peer) !== "host") return;
  throw new HubBotOpsError(
    hostAssignmentRejectionMessage(peer, [...peers]),
    400,
    "host_not_assignable",
  );
}

/**
 * Builds a single id → display-label lookup so briefing/mission code can
 * resolve peer names without re-walking the peer list (N+1 elimination).
 */
export function buildPeerLabelMap(peers: HubBotPeerView[]): Map<string, string> {
  const map = new Map<string, string>();
  for (const peer of peers) {
    const id = (peer.id ?? "").trim();
    if (!id) continue;
    map.set(id, peerLabelOf(peer) || id);
  }
  return map;
}

function isHumanPeer(peer: HubBotPeerView): boolean {
  return (peer.role ?? "").toLowerCase() === "human";
}

function isExternalBot(peer: HubBotPeerView): boolean {
  return peer.id !== HUBBOT_ID && !isHumanPeer(peer);
}

function isDegradedPeer(peer: HubBotPeerView): boolean {
  return (peer.backend_status ?? "").toLowerCase() === "degraded";
}

/** Additive heartbeat fields the broker attaches to peer views (optional). */
type HubBotPeerHeartbeat = HubBotPeerView & {
  last_seen?: string | null;
  activity_updated_at?: string | null;
};

/**
 * True when the peer is actively `working` with a heartbeat newer than the
 * stall threshold. `activity_updated_at` wins; a working peer without it falls
 * back to `last_seen` so an actively running long task never looks stalled.
 */
function isFreshlyWorkingPeer(peer: HubBotPeerView | undefined, now: number, thresholdMinutes: number): boolean {
  if (!peer) return false;
  if ((peer.status ?? "online") === "offline") return false;
  if ((peer.activity ?? "").toLowerCase() !== "working") return false;
  const heartbeat = peer as HubBotPeerHeartbeat;
  const stamp = (heartbeat.activity_updated_at ?? "").trim() || (heartbeat.last_seen ?? "").trim();
  if (!stamp) return false;
  const parsed = Date.parse(stamp);
  if (!Number.isFinite(parsed)) return false;
  return now - parsed <= Math.max(1, thresholdMinutes) * 60_000;
}

function minutesSince(iso: string | null | undefined, now: number): number {
  if (!iso) return 0;
  const parsed = Date.parse(iso);
  if (!Number.isFinite(parsed)) return 0;
  return Math.max(0, Math.floor((now - parsed) / 60_000));
}

export function isDefaultSharedMemory(memory: SharedMemoryCard): boolean {
  return memory.source_bot.trim().toLowerCase() === "hubbot-default"
    || memory.tags.some((tag) => tag.trim().toLowerCase().startsWith("default:"));
}

const OPERATIONAL_RULE_MEMORY_KINDS: ReadonlySet<string> = new Set(["rule", "canon", "guideline"]);

export function isOperationalRuleMemory(memory: SharedMemoryCard, nowMs = Date.now()): boolean {
  const kind = String(memory.kind ?? "rule").trim().toLowerCase();
  if (!memory.active || !memory.title.trim() || !memory.rule.trim()) return false;
  if (!OPERATIONAL_RULE_MEMORY_KINDS.has(kind) || isDefaultSharedMemory(memory)) return false;
  if (memory.superseded_by != null && Number(memory.superseded_by) > 0) return false;
  const rawExpiry: unknown = memory.expires_at;
  if (rawExpiry == null || rawExpiry === "") return true;
  const numericExpiry = Number(rawExpiry);
  if (Number.isFinite(numericExpiry)) return numericExpiry <= 0 || numericExpiry > nowMs;
  const parsedExpiry = Date.parse(String(rawExpiry));
  return Number.isFinite(parsedExpiry) && parsedExpiry > nowMs;
}

const HUBBOT_INTERNAL_MEMORY_TAGS: ReadonlySet<string> = new Set([
  "허브봇",
  "권한경계",
  "루틴",
  "보고형식",
  "자율처리",
  "확인질문금지",
  "hubbot-internal",
  "executive",
  "chief-of-staff",
  "비서실장",
]);

const HUBBOT_INTERNAL_MEMORY_PHRASES: readonly string[] = [
  "허브봇 권한 경계",
  "허브봇은 오케스트레이션",
  "허브봇 자신의",
  "매시간 일정표 확인",
  "일정·루틴 처리 시",
  "CEO 일정표 중심 운영",
  "비서실장",
  "허브봇 보고",
  "허브봇 응답",
  "허브봇 내부",
  "대표님께 보고",
];

export function isMemoryEligibleForPeerDelivery(
  memory: SharedMemoryCard,
  targetPeer?: MemoryTargetPeer | null,
): boolean {
  const scope = (memory.scope ?? "").trim().toLowerCase();
  if (scope === "hubbot" || scope === "hubbot-internal") return false;
  if ((memory.tags ?? []).some((tag) => HUBBOT_INTERNAL_MEMORY_TAGS.has((tag ?? "").trim().toLowerCase()))) return false;
  const titleAndRule = `${memory.title ?? ""}\n${memory.rule ?? ""}`;
  if (HUBBOT_INTERNAL_MEMORY_PHRASES.some((phrase) => titleAndRule.includes(phrase))) return false;
  if (scope === "" || scope === "global" || scope === "all" || scope === "*") return true;
  if (!targetPeer) return false;
  const candidates = [targetPeer.id, targetPeer.alias, targetPeer.label]
    .map((value) => (value ?? "").trim().toLowerCase())
    .filter((value) => value.length > 0);
  return candidates.some((candidate) =>
    scope === candidate || scope.includes(candidate) || (scope.length >= 2 && candidate.includes(scope))
  );
}

export function formatActiveSharedMemoriesBlock(
  memories: SharedMemoryCard[],
  maxItems = 8,
  maxChars = 1200,
  options: MemoryDeliveryFilterOptions = {},
): string {
  const active = memories
    .filter((memory) => isOperationalRuleMemory(memory))
    .filter((memory) => options.forPeerDelivery === true
      ? isMemoryEligibleForPeerDelivery(memory, options.targetPeer ?? null)
      : true)
    .sort((a, b) => Number(isDefaultSharedMemory(a)) - Number(isDefaultSharedMemory(b)))
    .slice(0, Math.max(1, maxItems));
  if (!active.length) return "";
  const lines: string[] = ["[공유 운영 규칙]"];
  let used = lines[0].length + 1;
  for (const memory of active) {
    const line = `- ${memory.title.trim()}: ${memory.rule.trim()}`;
    if (used + line.length + 1 > maxChars) break;
    lines.push(line);
    used += line.length + 1;
  }
  return lines.length > 1 ? lines.join("\n") : "";
}

export function stripSharedMemoriesBlock(text: string): string {
  const value = text ?? "";
  const marker = "[공유 운영 규칙]";
  const markerIndex = value.lastIndexOf(marker);
  if (markerIndex < 0) return value;
  if (markerIndex !== 0 && value.slice(Math.max(0, markerIndex - 2), markerIndex) !== "\n\n") return value;
  return value.slice(0, markerIndex).trimEnd();
}

export function appendSharedMemoriesBlock(text: string, block: string): string {
  const base = (text ?? "").trim();
  if (!block.trim()) return base;
  if (base.includes("[공유 운영 규칙]")) return base;
  return base ? `${base}\n\n${block}` : block;
}

/**
 * Splits a free-form mission goal into deterministic step clauses.
 * Bullets/numbered lines win; otherwise commas/semicolons separate clauses;
 * if the goal is a single clause we synthesize a 3-step execution plan.
 */
export function splitMissionGoalClauses(goal: string): string[] {
  const lines = (goal ?? "")
    .split(/\r?\n/)
    .map((line) => line.replace(/^\s*(?:[-*•·]|\d{1,2}[.)])\s*/, "").trim())
    .filter(Boolean);
  let clauses = lines;
  if (clauses.length < 2) {
    const single = lines[0] ?? (goal ?? "").trim();
    const parts = single
      .split(/\s*(?:,|;|·|그리고|및)\s*/)
      .map((part) => part.trim())
      .filter(Boolean);
    clauses = parts.length >= 2 ? parts : [];
  }
  if (!clauses.length) {
    const base = (goal ?? "").trim();
    clauses = [`요구사항 정리: ${base}`, `실행: ${base}`, `검증·보고: ${base}`];
  }
  return clauses.slice(0, 8).map((clause) => clip(clause, MISSION_STEP_TITLE_MAX)).filter(Boolean);
}

function mapTaskStatusToStepStatus(taskStatus: string): HubBotMissionStepStatus | null {
  switch ((taskStatus ?? "").toLowerCase()) {
    case "done": return "done";
    case "in_progress": return "in_progress";
    case "review": return "in_progress";
    case "queued": return "pending";
    case "blocked": return "blocked";
    case "cancelled": return "cancelled";
    default: return null;
  }
}

function invalidDependencyGraph(message: string): HubBotOpsError {
  return new HubBotOpsError(message, 400, "invalid_dependency_graph");
}

class HubBotMissionDispatchExecutionError extends Error {
  constructor(readonly failureMessage: string, readonly attempt = 0) {
    super(failureMessage);
    this.name = "HubBotMissionDispatchExecutionError";
  }
}

class HubBotMissionEffectReservationConflict extends Error {
  constructor(readonly key: string) {
    super(`mission effect reservation conflict: ${key}`);
    this.name = "HubBotMissionEffectReservationConflict";
  }
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error ?? "unknown error");
}

export type HubBotMemberFailureKind = "timeout" | "auth" | "offline" | "conflict" | "dispatch_failed";

const HTTP_STATUS_PREFIX = String.raw`\b(?:http(?:\/\d(?:\.\d)?)?|status(?:[_ ]?code)?|error)(?:[:=]\s*|\s+)`;
const AUTH_STATUS_RE = new RegExp(`${HTTP_STATUS_PREFIX}40[13]\\b`);
const OFFLINE_STATUS_RE = new RegExp(`${HTTP_STATUS_PREFIX}50[234]\\b`);
const CONFLICT_STATUS_RE = new RegExp(`${HTTP_STATUS_PREFIX}409\\b`);

/** Buckets a raw dispatch error; only the bucket may reach missions, chat or API callers. */
export function classifyMemberFailureKind(error: unknown): HubBotMemberFailureKind {
  const raw = errorMessage(error).toLowerCase();
  if (/timeout|timed out|aborted|deadline/.test(raw)) return "timeout";
  if (
    AUTH_STATUS_RE.test(raw)
    || /\b40[13](?::\s*|\s+)(?:unauthorized|forbidden)\b/.test(raw)
    || /(?<![a-z])(?:auth|token|unauthorized|(?:un)?authenticat(?:ed|ion))(?![a-z])/.test(raw)
  ) {
    return "auth";
  }
  if (
    /econnrefused|offline|unreachable/.test(raw)
    || OFFLINE_STATUS_RE.test(raw)
    || /\b50[234](?::\s*|\s+)(?:bad\s+gateway|service\s+unavailable|gateway\s+timeout)\b/.test(raw)
  ) {
    return "offline";
  }
  if (
    /conflict/.test(raw)
    || CONFLICT_STATUS_RE.test(raw)
    || /\b409(?::\s*|\s+)conflict\b/.test(raw)
  ) {
    return "conflict";
  }
  return "dispatch_failed";
}

const MEMBER_FAILURE_MESSAGES: Record<HubBotMemberFailureKind, string> = {
  timeout: "담당 봇 응답 시간 초과 (자동 재시도 보류)",
  auth: "인증 오류로 발송 실패 (토큰/권한 확인 필요)",
  offline: "담당 봇 연결 불가로 발송 실패 (상태 확인 필요)",
  conflict: "동시 실행 충돌로 발송 실패 (재시도 필요)",
  dispatch_failed: "담당 봇 발송 실패 (내부 로그 확인 필요)",
};

export function formatFixedMemberFailureMessage(kind: HubBotMemberFailureKind): string {
  return MEMBER_FAILURE_MESSAGES[kind];
}

function memberFailureMessage(error: unknown): string {
  return formatFixedMemberFailureMessage(classifyMemberFailureKind(error));
}

/** Operator-only diagnostic line: keeps the cause, masks credentials and URLs. */
function redactedDiagnostic(error: unknown): string {
  return clip(
    errorMessage(error)
      .replace(/\b[a-z][a-z0-9+.-]*:\/\/\S+/gi, "[url]")
      .replace(
        /("(?:api[_-]?key|access[_-]?token|refresh[_-]?token|id[_-]?token|client[_-]?secret|token|authorization|secret|password)"\s*:\s*)"(?:[^"\\]|\\(?:.|$))*(?:"|$)/gi,
        '$1"[secret]"',
      )
      .replace(/\b(authorization\s*=\s*)"(?:[^"\\]|\\(?:.|$))*(?:"|$)/gi, '$1"[secret]"')
      .replace(/\b(authorization\s*[:=]\s*(?:(?:basic|bearer|token)\s+)?)(?!"\[secret\]")[^\s&;,)}\]]+/gi, "$1[secret]")
      .replace(/\b(bearer\s+)\S+/gi, "$1[secret]")
      .replace(/\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+/g, "[secret]")
      .replace(/\bsk-[A-Za-z0-9_-]+/g, "[secret]")
      .replace(
        /\b((?:access[_-]?token|refresh[_-]?token|id[_-]?token|client[_-]?secret|api[_-]?key|token|secret|password)\s*[=:]\s*)[^\s&;,)}\]]+/gi,
        "$1[secret]",
      ),
    600,
  );
}

function flushPostCommit(flush: (() => void) | undefined): void {
  if (!flush) return;
  try {
    flush();
  } catch (error) {
    console.warn(`[hubbot] post-commit notification flush failed: ${errorMessage(error)}`);
  }
}

function safeBroadcastSnapshot(host: HubBotOpsHost, operation: string): void {
  try {
    host.broadcastSnapshot();
  } catch (error) {
    console.warn(`[hubbot] post-commit snapshot broadcast failed during ${operation}: ${errorMessage(error)}`);
  }
}

function assertValidMissionStepGraph(steps: readonly HubBotMissionStep[]): void {
  const indexes = new Set<number>();
  for (const step of steps) {
    if (!Number.isInteger(step.index) || step.index <= 0) {
      throw invalidDependencyGraph("mission step indexes must be positive integers");
    }
    if (indexes.has(step.index)) {
      throw invalidDependencyGraph("mission step indexes must be unique");
    }
    indexes.add(step.index);
  }
  const outgoing = new Map<number, number[]>();
  const indegree = new Map<number, number>();
  for (const index of indexes) {
    outgoing.set(index, []);
    indegree.set(index, 0);
  }
  for (const step of steps) {
    if (!Array.isArray(step.depends_on)) {
      throw invalidDependencyGraph(`step ${step.index} depends_on must be an array`);
    }
    const seen = new Set<number>();
    for (const dep of step.depends_on) {
      if (typeof dep !== "number" || !Number.isInteger(dep) || dep <= 0) {
        throw invalidDependencyGraph(`step ${step.index} depends_on entries must be positive integers`);
      }
      if (dep === step.index) {
        throw invalidDependencyGraph(`step ${step.index} cannot depend on itself`);
      }
      if (!indexes.has(dep)) {
        throw invalidDependencyGraph(`step ${step.index} depends on an unknown step`);
      }
      if (seen.has(dep)) {
        throw invalidDependencyGraph(`step ${step.index} has duplicate dependencies`);
      }
      seen.add(dep);
      outgoing.get(dep)!.push(step.index);
      indegree.set(step.index, (indegree.get(step.index) ?? 0) + 1);
    }
  }
  const queue = [...indexes].filter((index) => (indegree.get(index) ?? 0) === 0).sort((a, b) => a - b);
  let visited = 0;
  while (queue.length) {
    const index = queue.shift()!;
    visited += 1;
    for (const next of outgoing.get(index) ?? []) {
      const remaining = (indegree.get(next) ?? 0) - 1;
      indegree.set(next, remaining);
      if (remaining === 0) {
        queue.push(next);
        queue.sort((a, b) => a - b);
      }
    }
  }
  if (visited !== indexes.size) {
    throw invalidDependencyGraph("mission step dependencies must be acyclic");
  }
}

// ---------------------------------------------------------------------------
// Schema
// ---------------------------------------------------------------------------

export function ensureHubBotOpsSchema(db: Database): void {
  db.run(`
    CREATE TABLE IF NOT EXISTS hubbot_memories (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      title TEXT NOT NULL,
      rule TEXT NOT NULL,
      scope TEXT NOT NULL DEFAULT 'global',
      tags_json TEXT NOT NULL DEFAULT '[]',
      source_bot TEXT NOT NULL DEFAULT '',
      active INTEGER NOT NULL DEFAULT 1,
      created_at INTEGER NOT NULL,
      updated_at INTEGER NOT NULL
    )
  `);
  // Additive MISTOLOGY columns (safe for existing databases).
  const memoryColumns = new Set(
    (db.query("PRAGMA table_info(hubbot_memories)").all() as Array<{ name: string }>).map((column) => column.name),
  );
  for (const [column, definition] of [
    ["kind", "TEXT NOT NULL DEFAULT 'rule'"],
    ["evidence", "TEXT NOT NULL DEFAULT ''"],
    ["verified", "INTEGER NOT NULL DEFAULT 0"],
    ["superseded_by", "INTEGER"],
    ["coupled_tags_json", "TEXT NOT NULL DEFAULT '[]'"],
    // 3-tier memory (provenance + TTL + suppression) columns; purely additive.
    ["source_message_id", "INTEGER"],
    ["expires_at", "INTEGER"],
    ["hit_count", "INTEGER NOT NULL DEFAULT 0"],
    ["last_used_at", "INTEGER"],
  ] as const) {
    if (!memoryColumns.has(column)) db.run(`ALTER TABLE hubbot_memories ADD COLUMN ${column} ${definition}`);
  }
  db.run(`
    CREATE TABLE IF NOT EXISTS hubbot_missions (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      title TEXT NOT NULL,
      goal TEXT NOT NULL,
      status TEXT NOT NULL DEFAULT 'draft',
      steps_json TEXT NOT NULL DEFAULT '[]',
      summary TEXT NOT NULL DEFAULT '',
      created_at INTEGER NOT NULL,
      updated_at INTEGER NOT NULL
    )
  `);
  const missionColumns = new Set(
    (db.query("PRAGMA table_info(hubbot_missions)").all() as Array<{ name: string }>).map((column) => column.name),
  );
  if (!missionColumns.has("version")) {
    db.run("ALTER TABLE hubbot_missions ADD COLUMN version INTEGER NOT NULL DEFAULT 1");
  }
  db.run(`
    CREATE TABLE IF NOT EXISTS hubbot_mission_effects (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      mission_id INTEGER NOT NULL,
      step_index INTEGER NOT NULL,
      attempt INTEGER NOT NULL DEFAULT 1,
      effect_type TEXT NOT NULL,
      idempotency_key TEXT NOT NULL UNIQUE,
      task_id INTEGER,
      status TEXT NOT NULL DEFAULT 'reserved',
      evidence_summary TEXT NOT NULL DEFAULT '',
      created_at TEXT NOT NULL
    )
  `);
  db.run("CREATE INDEX IF NOT EXISTS idx_hubbot_mission_effects_mission ON hubbot_mission_effects(mission_id, id)");
  db.run("CREATE INDEX IF NOT EXISTS idx_hubbot_memories_active ON hubbot_memories(active, updated_at)");
  db.run("CREATE INDEX IF NOT EXISTS idx_hubbot_missions_status ON hubbot_missions(status, updated_at)");
  // Scoped upserts and kind-filtered reads (dossiers, suppressions).
  db.run("CREATE INDEX IF NOT EXISTS idx_hubbot_memories_scope ON hubbot_memories(kind, scope, active)");
}

// ---------------------------------------------------------------------------
// Ops service
// ---------------------------------------------------------------------------

export class HubBotOps {
  private alertCooldowns = new Map<string, number>();
  // Timestamp of the last proactive watchdog chat post. Used for the global
  // quiet window so a stream of *brand-new* signals still cannot page the CEO
  // more often than `watchdog_global_cooldown_minutes`.
  private lastWatchdogPostAt = 0;
  // Persisted state is hydrated at most once per instance; missing/broken state
  // must never break a watchdog scan.
  private watchdogStateHydrated = false;

  constructor(private readonly db: Database, private readonly host: HubBotOpsHost) {}

  private tx<T>(fn: () => T): T {
    this.db.run("BEGIN IMMEDIATE");
    try {
      const result = fn();
      this.db.run("COMMIT");
      return result;
    } catch (error) {
      try {
        this.db.run("ROLLBACK");
      } catch {
        /* Preserve the original failure. */
      }
      throw error;
    }
  }

  // -- persisted watchdog cooldowns --------------------------------------

  private hydrateWatchdogState(): void {
    if (this.watchdogStateHydrated) return;
    this.watchdogStateHydrated = true;
    let state: HubBotWatchdogState | null = null;
    try {
      state = this.host.getWatchdogState?.() ?? null;
    } catch {
      state = null;
    }
    if (!state || typeof state !== "object") return;
    const cooldowns = state.cooldowns && typeof state.cooldowns === "object" ? state.cooldowns : {};
    for (const [key, value] of Object.entries(cooldowns)) {
      const stamp = Number(value);
      if (!key || !Number.isFinite(stamp) || stamp <= 0) continue;
      this.alertCooldowns.set(key, stamp);
    }
    const lastPostAt = Number(state.last_post_at ?? 0);
    if (Number.isFinite(lastPostAt) && lastPostAt > 0) this.lastWatchdogPostAt = lastPostAt;
  }

  /**
   * Writes the cooldown map back to the host store, pruning entries older than
   * 24h so the persisted JSON stays tiny. Host/serialization failures are
   * swallowed: a watchdog tick must never crash the broker.
   */
  private persistWatchdogState(now = Date.now()): void {
    const cutoff = now - HUBBOT_WATCHDOG_COOLDOWN_RETENTION_MS;
    const cooldowns: Record<string, number> = {};
    for (const [key, stamp] of this.alertCooldowns) {
      if (!Number.isFinite(stamp) || stamp < cutoff) {
        this.alertCooldowns.delete(key);
        continue;
      }
      cooldowns[key] = stamp;
    }
    try {
      this.host.saveWatchdogState?.({ cooldowns, last_post_at: this.lastWatchdogPostAt });
    } catch {
      /* Persistence is best-effort; in-memory cooldowns still hold this process. */
    }
  }

  /**
   * Stamps `keys` as handled WITHOUT posting anything to chat. Autonomous mode
   * uses it after handing the fresh signals to the LLM so the same signal is not
   * re-triaged (or re-posted) on every background tick, even after a restart.
   */
  markWatchdogAlertsHandled(keys: string[], now = Date.now()): number {
    this.hydrateWatchdogState();
    const stamp = Number.isFinite(now) ? now : Date.now();
    let updated = 0;
    for (const raw of keys ?? []) {
      const key = (raw ?? "").trim();
      if (!key) continue;
      this.alertCooldowns.set(key, stamp);
      updated += 1;
    }
    if (updated > 0) this.persistWatchdogState(stamp);
    return updated;
  }

  // -- peers -------------------------------------------------------------

  private allPeers(): HubBotPeerView[] {
    return this.host.listPeers();
  }

  private externalBots(): HubBotPeerView[] {
    return this.allPeers().filter(isExternalBot);
  }

  private labelFor(id: string): string {
    const peer = this.allPeers().find((entry) => entry.id === id);
    return peerLabelOf(peer) || id;
  }

  private static availableBotsFrom(peers: HubBotPeerView[]): HubBotPeerView[] {
    return peers
      .filter(isAssignableWorkerBot)
      .filter((peer) => peer.status === "online" && !isDegradedPeer(peer))
      .sort((a, b) => {
        if ((a.active_tasks ?? 0) !== (b.active_tasks ?? 0)) return (a.active_tasks ?? 0) - (b.active_tasks ?? 0);
        return peerLabelOf(a).localeCompare(peerLabelOf(b));
      });
  }

  private availableBots(): HubBotPeerView[] {
    return HubBotOps.availableBotsFrom(this.allPeers());
  }

  // -- briefing ----------------------------------------------------------

  computeBriefing(now = Date.now(), precomputedPeers?: HubBotPeerView[]): HubBotBriefing {
    const settings = this.host.getWatchdogConfig();
    const threshold = Math.max(1, Math.round(settings.stall_threshold_minutes || 15));
    // Fetch the peer list EXACTLY once per briefing even when the caller could
    // not precompute it: every label lookup below uses the map, not allPeers().
    const allPeers = precomputedPeers ?? this.allPeers();
    const peerLabelById = buildPeerLabelMap(allPeers);
    const labelOf = (id: string): string => peerLabelById.get((id ?? "").trim()) || id;
    const external = allPeers.filter(isExternalBot);
    const externalIds = new Set(external.map((peer) => peer.id));

    const pendingApprovals: HubBotBriefingApproval[] = this.host
      .listPendingApprovals(50)
      .filter((approval) => (approval.status ?? "").toLowerCase() === "pending")
      .map((approval) => {
        const peerId = (approval.requester_id ?? "").trim();
        return {
          id: approval.id,
          peer_id: peerId,
          peer_name: (approval.requester_alias ?? "").trim() || labelOf(peerId) || peerId,
          title: clip(approval.title ?? "", 160),
          room_id: (approval.room_id ?? "").trim(),
          age_minutes: minutesSince(approval.created_at, now),
        };
      })
      .sort((a, b) => b.age_minutes - a.age_minutes || a.id - b.id);

    const peersById = new Map<string, HubBotPeerView>();
    for (const peer of allPeers) peersById.set(peer.id, peer);

    const futureScheduled = this.host.listFutureScheduledTaskIds?.(now) ?? new Set<number>();
    const stalledTasks: HubBotBriefingStalledTask[] = [];
    for (const task of this.host.listTasks()) {
      if ((task.status ?? "").toLowerCase() !== "in_progress") continue;
      const idle = minutesSince(task.updated_at, now);
      if (idle < threshold) continue;
      const assignees = task.assignees ?? [];
      // A bot that is still `working` with a fresh heartbeat is NOT stalled —
      // long-running tasks must not trigger a false-positive 멈춤 알림.
      const workingAssignee = assignees.some((id) => {
        const peerId = (id ?? "").trim();
        if (!peerId || !externalIds.has(peerId)) return false;
        return isFreshlyWorkingPeer(peersById.get(peerId), now, threshold);
      });
      if (workingAssignee) continue;
      // A bot that is `working` but whose heartbeat is already older than the
      // stall threshold is genuinely hung mid-turn: that ALWAYS stays stalled,
      // even when it replied earlier in the same task.
      const staleWorkingAssignee = assignees.some((id) => {
        const peerId = (id ?? "").trim();
        if (!peerId || !externalIds.has(peerId)) return false;
        const peer = peersById.get(peerId);
        if (!peer || (peer.activity ?? "").toLowerCase() !== "working") return false;
        return !isFreshlyWorkingPeer(peer, now, threshold);
      });
      // Ongoing tasks intentionally stay `in_progress` until the human closes
      // them. Once the assigned bot replied (and no human message is waiting for
      // an answer), the task is answered-and-quiet — NOT 멈춤 의심.
      const lastKind = (task.last_update_kind ?? "").trim().toLowerCase();
      const lastBy = (task.last_update_by ?? "").trim();
      const assigneeSet = new Set(assignees.map((id) => (id ?? "").trim()).filter(Boolean));
      const responded = (task.responded ?? []).map((id) => (id ?? "").trim()).filter(Boolean);
      const botRepliedLast = lastKind === "reply"
        && (assigneeSet.size === 0 || !lastBy || assigneeSet.has(lastBy) || externalIds.has(lastBy));
      const adminNoteAfterReply = lastKind === "note"
        && responded.some((id) => assigneeSet.size === 0 || assigneeSet.has(id));
      const answeredAndQuiet = (botRepliedLast || adminNoteAfterReply)
        && task.has_unanswered_human_message !== true
        && !staleWorkingAssignee;
      if (answeredAndQuiet) continue;
      // Waiting for a future slot is not a stall, unless a bot is hung mid-turn
      // or a human is still waiting for an answer.
      if (
        futureScheduled.has(task.id)
        && task.has_unanswered_human_message !== true
        && !staleWorkingAssignee
      ) continue;
      stalledTasks.push({
        id: task.id,
        title: clip(task.title ?? "", 140),
        room_id: (task.room_id ?? "").trim() || `task:${task.id}`,
        assignees,
        assignee_names: assignees.map((id) => labelOf(id)),
        idle_minutes: idle,
      });
    }
    stalledTasks.sort((a, b) => b.idle_minutes - a.idle_minutes || a.id - b.id);

    const degradedBots: HubBotBriefingDegradedBot[] = external
      .filter(isDegradedPeer)
      .map((peer) => ({
        id: peer.id,
        name: peerLabelOf(peer) || peer.id,
        backend_error: clip(peer.backend_error ?? "", 200),
      }))
      .sort((a, b) => a.name.localeCompare(b.name));

    const unansweredRooms: HubBotBriefingUnansweredRoom[] = this.host
      .listUnansweredRooms()
      .filter((room) => room.count > 0 && externalIds.has(room.peer_id))
      .map((room) => ({
        peer_id: room.peer_id,
        peer_name: labelOf(room.peer_id),
        room_id: room.room_id || `direct:${room.peer_id}`,
        count: Number(room.count) || 0,
        oldest_minutes: minutesSince(room.oldest_at, now),
      }))
      .sort((a, b) => b.oldest_minutes - a.oldest_minutes || a.peer_id.localeCompare(b.peer_id));

    const idleBots: HubBotBriefingIdleBot[] = external
      .filter(isAssignableWorkerBot)
      .filter((peer) => peer.status === "online" && !isDegradedPeer(peer) && (peer.active_tasks ?? 0) === 0)
      .map((peer) => ({ id: peer.id, name: peerLabelOf(peer) || peer.id, active_tasks: 0 }))
      .sort((a, b) => a.name.localeCompare(b.name));

    // Deadlines: only tasks that actually carry a `due_at` can ever show up here,
    // so a deadline-free hub keeps `due_soon_tasks: []` and the legacy
    // `needs_you_count` arithmetic stays byte-identical.
    const dueSoonTasks: HubBotBriefingDueSoonTask[] = [];
    for (const task of this.host.listTasks()) {
      if ((task.status ?? "").toLowerCase() === "done") continue;
      const dueAtRaw = (task.due_at ?? "").trim();
      if (!dueAtRaw) continue;
      const dueMs = Date.parse(dueAtRaw);
      if (!Number.isFinite(dueMs)) continue;
      const hoursRemaining = (dueMs - now) / 3_600_000;
      if (hoursRemaining > HUBBOT_DUE_SOON_WINDOW_HOURS) continue;
      const assignees = task.assignees ?? [];
      dueSoonTasks.push({
        id: task.id,
        title: clip(task.title ?? "", 140),
        room_id: (task.room_id ?? "").trim() || `task:${task.id}`,
        assignees,
        assignee_names: assignees.map((id) => labelOf(id)),
        due_at: new Date(dueMs).toISOString(),
        hours_remaining: Math.round(hoursRemaining * 10) / 10,
        overdue: hoursRemaining < 0,
      });
    }
    dueSoonTasks.sort((a, b) => a.hours_remaining - b.hours_remaining || a.id - b.id);

    // False-positive suppression: active, non-expired `kind='suppression'`
    // memories silence matching briefing alerts. Tokens live in the memory
    // scope (whitespace/comma separated) and/or its tags, and address a signal
    // as `room:<room_id>`, `peer:<peer_id>` or `task:<task_id>`.
    const suppressionTokens = this.loadActiveSuppressionTokens(now);
    let suppressedCount = 0;
    if (suppressionTokens.size) {
      const isSuppressed = (...candidates: string[]): boolean =>
        candidates.some((candidate) => Boolean(candidate) && suppressionTokens.has(candidate.toLowerCase()));
      const filteredUnanswered = unansweredRooms.filter((room) => {
        if (isSuppressed(`room:${room.room_id}`, `peer:${room.peer_id}`)) {
          suppressedCount += 1;
          return false;
        }
        return true;
      });
      const filteredStalled = stalledTasks.filter((task) => {
        if (isSuppressed(`task:${task.id}`, `room:${task.room_id}`)) {
          suppressedCount += 1;
          return false;
        }
        return true;
      });
      const filteredDegraded = degradedBots.filter((bot) => {
        if (isSuppressed(`peer:${bot.id}`)) {
          suppressedCount += 1;
          return false;
        }
        return true;
      });
      unansweredRooms.length = 0;
      unansweredRooms.push(...filteredUnanswered);
      stalledTasks.length = 0;
      stalledTasks.push(...filteredStalled);
      degradedBots.length = 0;
      degradedBots.push(...filteredDegraded);
    }

    const unansweredTotal = unansweredRooms.reduce((sum, room) => sum + room.count, 0);
    // Operational watch signals AFTER suppression: what HubBot monitors by itself.
    const opsWatchCount = stalledTasks.length + degradedBots.length + unansweredTotal;
    const autonomous = Boolean(this.host.isAutonomousMode?.());

    let needsYouCount: number;
    let baseSummary: string;
    if (autonomous) {
      // Autonomous mode: `needs_you_count` is reserved STRICTLY for items that
      // require a human decision. Stalled tasks, degraded bots and unanswered
      // rooms stay in `ops_watch_count` for HubBot's own watchdog to triage.
      needsYouCount = pendingApprovals.length;
      const opsParts: string[] = [];
      if (stalledTasks.length) opsParts.push(`멈춤 의심 업무 ${stalledTasks.length}건`);
      if (degradedBots.length) opsParts.push(`API 끊김 ${degradedBots.length}대`);
      if (unansweredTotal) opsParts.push(`미응답 메시지 ${unansweredTotal}건`);
      if (pendingApprovals.length > 0) {
        baseSummary = `지금 확인 필요 ${pendingApprovals.length}건 — 승인 대기 ${pendingApprovals.length}건`
          + (opsWatchCount > 0 ? ` · 허브봇 감시 ${opsWatchCount}건` : "");
      } else if (opsWatchCount > 0) {
        baseSummary = `지금 사람이 확인할 승인 건은 없습니다. (허브봇 자율 감시: ${opsParts.join(", ")})`;
      } else {
        baseSummary = "지금은 사람이 확인할 긴급 항목이 없습니다.";
      }
    } else {
      // Stage-1 (no LLM brain): keep the legacy formula and summary strings
      // byte-identical so every existing stage-1 assertion stays green.
      needsYouCount = pendingApprovals.length + opsWatchCount;
      const summaryParts: string[] = [];
      if (pendingApprovals.length) summaryParts.push(`승인 대기 ${pendingApprovals.length}건`);
      if (stalledTasks.length) summaryParts.push(`멈춤 의심 업무 ${stalledTasks.length}건`);
      if (degradedBots.length) summaryParts.push(`API 끊김 ${degradedBots.length}대`);
      if (unansweredTotal) summaryParts.push(`미응답 메시지 ${unansweredTotal}건`);
      baseSummary = needsYouCount > 0
        ? `지금 확인 필요 ${needsYouCount}건 — ${summaryParts.join(", ")}`
        : "지금은 사람이 확인할 긴급 항목이 없습니다.";
    }
    // Deadlines are surfaced as an ADDITIVE hint: they never inflate
    // `needs_you_count` (the existing briefing arithmetic stays untouched).
    const overdueCount = dueSoonTasks.filter((task) => task.overdue).length;
    const dueSuffix = dueSoonTasks.length
      ? ` · 마감 임박 업무 ${dueSoonTasks.length - overdueCount}건${overdueCount ? ` · 마감 초과 ${overdueCount}건` : ""}`
      : "";
    const summary = `${baseSummary}${dueSuffix}`;

    return {
      generated_at: now,
      needs_you_count: needsYouCount,
      summary,
      pending_approvals: pendingApprovals,
      stalled_tasks: stalledTasks,
      degraded_bots: degradedBots,
      unanswered_rooms: unansweredRooms,
      idle_bots: idleBots,
      due_soon_tasks: dueSoonTasks,
      suppressed_count: suppressedCount,
      ops_watch_count: opsWatchCount,
      mode: autonomous ? "autonomous" : "builtin_stage1",
    };
  }

  needsYouCount(precomputedPeers?: HubBotPeerView[]): number {
    return this.computeBriefing(Date.now(), precomputedPeers).needs_you_count;
  }

  /** Lower-cased suppression tokens (`room:*`, `peer:*`, `task:*`) active at `now`. */
  private loadActiveSuppressionTokens(now: number): Set<string> {
    const tokens = new Set<string>();
    try {
      const rows = this.db.query(
        `SELECT scope, tags_json FROM hubbot_memories
         WHERE active = 1 AND kind = 'suppression' AND (expires_at IS NULL OR expires_at > ?)`,
      ).all(now) as Array<{ scope: string | null; tags_json: string | null }>;
      for (const row of rows) {
        const scopeTokens = String(row.scope ?? "")
          .split(/[\s,;]+/)
          .map((token) => token.trim())
          .filter(Boolean);
        for (const token of [...scopeTokens, ...parseTagsJson(row.tags_json)]) {
          tokens.add(token.toLowerCase());
        }
      }
    } catch {
      /* Suppression is additive: a broken store must never break the briefing. */
    }
    return tokens;
  }

  // -- watchdog ----------------------------------------------------------

  private collectAlertKeys(briefing: HubBotBriefing): HubBotWatchdogAlert[] {
    const alerts: HubBotWatchdogAlert[] = [];
    for (const approval of briefing.pending_approvals) {
      alerts.push({
        key: `approval:${approval.id}`,
        line: `• 승인 대기 #${approval.id} ${clip(approval.title, 80)} — ${approval.peer_name || "요청자"} · ${approval.age_minutes}분`,
      });
    }
    for (const task of briefing.stalled_tasks) {
      alerts.push({
        key: `stalled:${task.id}`,
        line: `• 멈춤 의심 #${task.id} ${clip(task.title, 80)} — ${task.assignee_names.join(", ") || "담당 없음"} · ${task.idle_minutes}분 무응답`,
      });
    }
    for (const bot of briefing.degraded_bots) {
      alerts.push({
        key: `degraded:${bot.id}`,
        line: `• API 끊김 ${bot.name} — ${clip(bot.backend_error || "backend degraded", 100)}`,
      });
    }
    for (const room of briefing.unanswered_rooms) {
      const roomLabel = formatUnansweredRoomLabel(room.room_id);
      alerts.push({
        key: `unanswered:${room.peer_id}:${room.room_id}`,
        line: `• 미응답 ${room.peer_name} · ${roomLabel} ${room.count}건 (${room.oldest_minutes}분 경과)`,
      });
    }
    return alerts;
  }

  runWatchdogScan(input: HubBotWatchdogScanInput = {}): HubBotWatchdogScanResult {
    this.hydrateWatchdogState();
    const now = Date.now();
    const settings = this.host.getWatchdogConfig();
    const briefing = this.computeBriefing(now);
    try {
      this.recordStalledMissionSteps(briefing.stalled_tasks, now);
    } catch {
      /* Mission bookkeeping must never break the watchdog scan. */
    }
    const alerts = this.collectAlertKeys(briefing);
    const cooldownMs = Math.max(1, Math.round(settings.watchdog_cooldown_minutes || 240)) * 60_000;
    const force = input.force === true;
    const fresh = alerts.filter((alert) => {
      const last = this.alertCooldowns.get(alert.key);
      return force || last === undefined || now - last >= cooldownMs;
    });

    // Global quiet window: independent of which alert fired, two proactive
    // posts can never be closer than this. `0` disables it, `force` bypasses it.
    const globalCooldownMin = settings.watchdog_global_cooldown_minutes === undefined
      ? 30
      : settings.watchdog_global_cooldown_minutes;
    const globalCooldownMs = Math.max(0, Math.round(globalCooldownMin)) * 60_000;
    const inGlobalQuiet = !force
      && globalCooldownMs > 0
      && this.lastWatchdogPostAt > 0
      && (now - this.lastWatchdogPostAt) < globalCooldownMs;

    // A suppressed post must NOT stamp `alertCooldowns`: the signal has to stay
    // fresh so it is still reported once the quiet window elapses.
    const shouldPost = input.post_to_chat !== false
      && fresh.length > 0
      && !inGlobalQuiet
      && (settings.proactive_watchdog || force);

    // Default mirrors "what a post would have stamped": a *suppressed* alert is
    // never consumed. An explicit `record_cooldowns: true` stamps even when the
    // caller deliberately does not post (e.g. autonomous background triage).
    const recordCooldowns = input.record_cooldowns === undefined
      ? (input.post_to_chat !== false && shouldPost)
      : input.record_cooldowns === true;

    let message: HubBotOpsMessage | null = null;
    if (shouldPost) {
      // Header count must ALWAYS match the bullets below it: cooled-down or
      // otherwise omitted signals must never inflate the displayed number.
      // `briefing.needs_you_count` stays untouched for snapshot/briefing callers.
      const lines = [
        `🐝 확인이 필요한 항목 ${fresh.length}건이에요.`,
        "",
        ...fresh.slice(0, 12).map((alert) => alert.line),
      ];
      const hidden = fresh.length - Math.min(12, fresh.length);
      if (hidden > 0) lines.push(`• 그 외 ${hidden}건`);
      lines.push("", "[선택지]", "끊긴 봇 복구", "멈춤 업무 재배치", "승인·미응답 정리", "봇 현황 보여줘");
      message = this.host.postToHubChat(lines.join("\n"));
      const stamp = Date.now();
      for (const alert of fresh) this.alertCooldowns.set(alert.key, stamp);
      this.lastWatchdogPostAt = stamp;
      this.persistWatchdogState(stamp);
      this.host.broadcastSnapshot();
    } else if (recordCooldowns && fresh.length > 0) {
      const stamp = Date.now();
      for (const alert of fresh) this.alertCooldowns.set(alert.key, stamp);
      this.persistWatchdogState(stamp);
    }

    return {
      ok: true,
      posted: Boolean(message),
      new_alerts_count: fresh.length,
      briefing,
      message,
      fresh_alerts: fresh.map((alert) => ({ key: alert.key, line: alert.line })),
    };
  }

  // -- shared decision memory -------------------------------------------

  private skillsBridge: HubBotOpsSkillsBridge | null = null;

  setSkillsManager(skills: HubBotOpsSkillsBridge | null): void {
    this.skillsBridge = skills;
  }

  private rowToMemory(row: Record<string, unknown>): SharedMemoryCard {
    const supersededBy = Number(row.superseded_by ?? 0);
    const sourceMessageId = Number(row.source_message_id ?? 0);
    const expiresAt = Number(row.expires_at ?? 0);
    const hitCount = Number(row.hit_count ?? 0);
    const lastUsedAt = Number(row.last_used_at ?? 0);
    return {
      id: Number(row.id),
      title: String(row.title ?? ""),
      rule: String(row.rule ?? ""),
      scope: String(row.scope ?? "global"),
      tags: parseTagsJson(row.tags_json as string | null),
      source_bot: String(row.source_bot ?? ""),
      active: Number(row.active ?? 1) !== 0,
      created_at: Number(row.created_at ?? 0),
      updated_at: Number(row.updated_at ?? 0),
      kind: parseMemoryKind(row.kind),
      evidence: String(row.evidence ?? ""),
      verified: Number(row.verified ?? 0) !== 0,
      superseded_by: Number.isFinite(supersededBy) && supersededBy > 0 ? supersededBy : null,
      coupled_tags: parseTagsJson(row.coupled_tags_json as string | null),
      source_message_id: Number.isFinite(sourceMessageId) && sourceMessageId > 0 ? sourceMessageId : null,
      expires_at: Number.isFinite(expiresAt) && expiresAt > 0 ? expiresAt : null,
      hit_count: Number.isFinite(hitCount) && hitCount >= 0 ? Math.round(hitCount) : 0,
      last_used_at: Number.isFinite(lastUsedAt) && lastUsedAt > 0 ? lastUsedAt : null,
    };
  }

  /** True when the memory row is expired at `now` (missing TTL = never). */
  private static isExpiredAt(expiresAt: number | null | undefined, now: number): boolean {
    return typeof expiresAt === "number" && Number.isFinite(expiresAt) && expiresAt > 0 && expiresAt <= now;
  }

  listMemories(activeOnly = false): SharedMemoryCard[] {
    // The active view also drops expired rows: an expired TTL behaves exactly
    // like a deactivated memory everywhere consumers read "live" rules.
    const where = activeOnly ? "WHERE active = 1 AND (expires_at IS NULL OR expires_at > ?)" : "";
    const params = activeOnly ? [Date.now()] : [];
    const rows = this.db.query(
      `SELECT * FROM hubbot_memories ${where} ORDER BY active DESC, updated_at DESC, id DESC`,
    ).all(...params) as Array<Record<string, unknown>>;
    return rows.map((row) => this.rowToMemory(row));
  }

  getMemory(id: number): SharedMemoryCard | null {
    const row = this.db.query("SELECT * FROM hubbot_memories WHERE id = ?").get(id) as Record<string, unknown> | null;
    return row ? this.rowToMemory(row) : null;
  }

  activeMemoriesBlock(): string {
    return formatActiveSharedMemoriesBlock(this.listMemories(true));
  }

  /**
   * Idempotently seeds the built-in public operating guidelines as shared canon
   * memories and performs the v5/v6 → v7 in-place catalog migration.
   *
   * Existing default rows are matched by marker tag, current title, or exact
   * legacy v5/v6 rule text. A default row counts as untouched when
   * `updated_at === created_at` OR its rule still exactly matches one immutable
   * legacy baseline; only those rows have title/rule/tags updated in place.
   * Row `id`, `active` and every operator-edited or user-created memory are
   * preserved. The manual legacy `default:long-task-isolation` row is never
   * modified.
   */
  seedDefaultGuidelines(
    guidelines: readonly HubBotDefaultGuideline[],
    options: HubBotSeedDefaultGuidelinesOptions = {},
  ): HubBotSeedDefaultGuidelinesResult {
    const existing = this.listMemories(false);
    const existingTitles = new Set(
      existing.map((memory) => memory.title.trim().toLowerCase()).filter(Boolean),
    );
    const existingTags = new Set(
      existing.flatMap((memory) => memory.tags.map((tag) => tag.trim().toLowerCase()).filter(Boolean)),
    );
    const consumedMemoryIds = new Set<number>();
    const created: SharedMemoryCard[] = [];
    const updated: SharedMemoryCard[] = [];
    let skipped = 0;

    for (const guideline of guidelines) {
      const key = guideline.title.trim().toLowerCase();
      const marker = `default:${guideline.id}`.toLowerCase();
      const legacyRules = [
        HUBBOT_V5_DEFAULT_GUIDELINE_RULES[guideline.id] ?? "",
        HUBBOT_V6_DEFAULT_GUIDELINE_RULES[guideline.id] ?? "",
      ].filter((rule) => rule.trim());
      const matchesLegacyRule = (rule: string) => legacyRules.some((legacyRule) => rule.trim() === legacyRule.trim());
      const desiredTags = Array.from(new Set([...guideline.tags, `default:${guideline.id}`])).slice(0, 12);
      const candidates = existing.filter((memory) => {
        if (consumedMemoryIds.has(memory.id)) return false;
        const memoryTags = memory.tags.map((tag) => tag.trim().toLowerCase());
        if (memoryTags.includes(marker)) return true;
        if (memory.title.trim().toLowerCase() === key) return true;
        return matchesLegacyRule(memory.rule);
      });
      for (const memory of candidates) consumedMemoryIds.add(memory.id);

      for (const memory of candidates) {
        if ((memory.source_bot ?? "").trim().toLowerCase() !== "hubbot-default") continue;
        if (memory.tags.some((tag) => tag.trim().toLowerCase() === "default:long-task-isolation")) continue;
        const untouched = memory.updated_at === memory.created_at || matchesLegacyRule(memory.rule);
        if (!untouched) continue;
        const alreadyCurrent = memory.title === guideline.title
          && memory.rule === guideline.rule
          && JSON.stringify(memory.tags) === JSON.stringify(desiredTags);
        if (alreadyCurrent) continue;
        const now = Date.now();
        this.db.run(
          "UPDATE hubbot_memories SET title = ?, rule = ?, tags_json = ?, updated_at = ? WHERE id = ?",
          [guideline.title, guideline.rule, JSON.stringify(desiredTags), now, memory.id],
        );
        const row = this.db.query("SELECT * FROM hubbot_memories WHERE id = ?").get(memory.id) as Record<string, unknown> | null;
        if (row) updated.push(this.rowToMemory(row));
      }

      const alreadyPresent = candidates.length > 0 || existingTitles.has(key) || existingTags.has(marker);
      if (!key || alreadyPresent || options.preserveMissingLegacyDefaults === true) {
        skipped += 1;
        continue;
      }
      const memory = this.createMemory({
        title: guideline.title,
        rule: guideline.rule,
        scope: "global",
        tags: desiredTags,
        source_bot: "hubbot-default",
        active: true,
        kind: "canon",
        evidence: "Built-in default hub operating guideline",
        verified: true,
      });
      existingTitles.add(key);
      for (const tag of desiredTags) existingTags.add(tag.trim().toLowerCase());
      created.push(memory);
    }
    return { created, updated, skipped, memories: this.listMemories(false) };
  }

  injectIntoText(text: string, targetPeer?: MemoryTargetPeer | null): string {
    try {
      const deliveryOptions: MemoryDeliveryFilterOptions = { forPeerDelivery: true, targetPeer: targetPeer ?? null };
      if (this.skillsBridge?.isSkillEnabled("mistology")) {
        return appendSharedMemoriesBlock(
          text ?? "",
          this.skillsBridge.buildMistologyPreflight(text ?? "", undefined, deliveryOptions),
        );
      }
      return appendSharedMemoriesBlock(
        text ?? "",
        formatActiveSharedMemoriesBlock(this.listMemories(true), 8, 1200, deliveryOptions),
      );
    } catch {
      return (text ?? "").trim();
    }
  }

  createMemory(input: SharedMemoryInput): SharedMemoryCard {
    const title = asString(input.title, MEMORY_TITLE_MAX + 1);
    if (!title) throw new HubBotOpsError("title must be a non-empty string");
    if (title.length > MEMORY_TITLE_MAX) throw new HubBotOpsError(`title must be at most ${MEMORY_TITLE_MAX} characters`);
    const rule = asString(input.rule, MEMORY_RULE_MAX + 1);
    if (!rule) throw new HubBotOpsError("rule must be a non-empty string");
    if (rule.length > MEMORY_RULE_MAX) throw new HubBotOpsError(`rule must be at most ${MEMORY_RULE_MAX} characters`);
    const scope = asString(input.scope, MEMORY_SCOPE_MAX) || "global";
    const tags = parseStringArray(input.tags);
    const sourceBot = asString(input.source_bot, 120);
    const active = input.active === false ? 0 : 1;
    const kind = parseMemoryKind(input.kind);
    const evidence = asString(input.evidence, 2000);
    const verified = input.verified === true ? 1 : 0;
    const coupledTags = parseStringArray(input.coupled_tags);
    const sourceMessageId = normalizePositiveInt(input.source_message_id);
    const expiresAt = resolveMemoryExpiresAt(input);
    const supersedesId = normalizePositiveInt(input.supersedes_id);
    const upsertByScope = input.upsert_by_scope === true;
    const now = Date.now();
    this.db.run(
      `INSERT INTO hubbot_memories
         (title, rule, scope, tags_json, source_bot, active, created_at, updated_at, kind, evidence, verified, superseded_by, coupled_tags_json, source_message_id, expires_at, hit_count, last_used_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, 0, NULL)`,
      [title, rule, scope, JSON.stringify(tags), sourceBot, active, now, now, kind, evidence, verified, JSON.stringify(coupledTags), sourceMessageId, expiresAt],
    );
    const row = this.db.query("SELECT * FROM hubbot_memories ORDER BY id DESC LIMIT 1").get() as Record<string, unknown>;
    const created = this.rowToMemory(row);
    // Scoped upsert: prior ACTIVE memories of the same (kind, scope) are
    // superseded so exactly one revision stays live for that subject.
    if (upsertByScope && scope) {
      this.db.run(
        `UPDATE hubbot_memories SET active = 0, superseded_by = ?, updated_at = ?
         WHERE kind = ? AND scope = ? AND active = 1 AND id != ?`,
        [created.id, now, kind, scope, created.id],
      );
    }
    // Dossier-only same-title superseding: an active `dossier` with the same
    // trimmed lowercase title is superseded regardless of scope, so exactly
    // one live revision exists per dossier subject. Fact/canon/mistake/
    // suppression rows are never touched here.
    if (upsertByScope && kind === "dossier" && active === 1) {
      const normTitle = title.trim().toLowerCase();
      if (normTitle) {
        this.db.run(
          `UPDATE hubbot_memories SET active = 0, superseded_by = ?, updated_at = ?
           WHERE kind = 'dossier' AND active = 1 AND id != ?
             AND LOWER(TRIM(title)) = ?`,
          [created.id, now, created.id, normTitle],
        );
      }
    }
    // Explicit single-row supersede (provenance chain without a scope match).
    if (supersedesId && supersedesId !== created.id) {
      this.db.run(
        `UPDATE hubbot_memories SET active = 0, superseded_by = ?, updated_at = ?
         WHERE id = ? AND id != ?`,
        [created.id, now, supersedesId, created.id],
      );
    }
    return this.getMemory(created.id) ?? created;
  }

  patchMemory(id: number, patch: Record<string, unknown>): SharedMemoryCard {
    const existing = this.getMemory(id);
    if (!existing) throw new HubBotOpsError(`memory ${id} not found`, 404, "not_found");
    let title = existing.title;
    if ("title" in patch) {
      title = asString(patch.title, MEMORY_TITLE_MAX + 1);
      if (!title) throw new HubBotOpsError("title must be a non-empty string");
      if (title.length > MEMORY_TITLE_MAX) throw new HubBotOpsError(`title must be at most ${MEMORY_TITLE_MAX} characters`);
    }
    let rule = existing.rule;
    if ("rule" in patch) {
      rule = asString(patch.rule, MEMORY_RULE_MAX + 1);
      if (!rule) throw new HubBotOpsError("rule must be a non-empty string");
      if (rule.length > MEMORY_RULE_MAX) throw new HubBotOpsError(`rule must be at most ${MEMORY_RULE_MAX} characters`);
    }
    const scope = "scope" in patch ? (asString(patch.scope, MEMORY_SCOPE_MAX) || "global") : existing.scope;
    const tags = "tags" in patch ? parseStringArray(patch.tags) : existing.tags;
    const active = typeof patch.active === "boolean" ? (patch.active ? 1 : 0) : (existing.active ? 1 : 0);
    const sourceBot = "source_bot" in patch ? asString(patch.source_bot, 120) : existing.source_bot;
    const kind = "kind" in patch ? parseMemoryKind(patch.kind) : (existing.kind ?? "rule");
    const evidence = "evidence" in patch ? asString(patch.evidence, 2000) : (existing.evidence ?? "");
    const verified = "verified" in patch ? (patch.verified === true ? 1 : 0) : (existing.verified ? 1 : 0);
    const coupledTags = "coupled_tags" in patch ? parseStringArray(patch.coupled_tags) : (existing.coupled_tags ?? []);
    const now = Date.now();
    this.db.run(
      `UPDATE hubbot_memories SET title = ?, rule = ?, scope = ?, tags_json = ?, source_bot = ?, active = ?, updated_at = ?,
         kind = ?, evidence = ?, verified = ?, coupled_tags_json = ?
       WHERE id = ?`,
      [
        title, rule, scope, JSON.stringify(tags), sourceBot, active, now,
        kind, evidence, verified, JSON.stringify(coupledTags), id,
      ],
    );
    return this.getMemory(id)!;
  }

  deleteMemory(id: number): void {
    const existing = this.getMemory(id);
    if (!existing) throw new HubBotOpsError(`memory ${id} not found`, 404, "not_found");
    this.db.run("DELETE FROM hubbot_memories WHERE id = ?", [id]);
  }

  activeMemoryCount(): number {
    const row = this.db.query("SELECT COUNT(*) AS n FROM hubbot_memories WHERE active = 1 AND (expires_at IS NULL OR expires_at > ?)").get(Date.now()) as { n: number } | null;
    return Number(row?.n ?? 0) || 0;
  }

  /**
   * LLM-free ranked memory search. Scoring: title hit (+4/token) > tag hit
   * (+3/token) > rule hit (+2/token) > scope hit (+1/token), plus a `verified`
   * boost (+1) and a small recency boost (up to +1, decaying over 30 days).
   * Inactive, superseded and expired rows never participate.
   */
  searchMemories(opts: HubBotMemorySearchOptions = {}): SharedMemoryCard[] {
    const limit = Math.min(50, Math.max(1, Math.round(Number(opts.limit) || 20)));
    const kind = typeof opts.kind === "string" ? opts.kind.trim().toLowerCase() : "";
    const scope = typeof opts.scope === "string" ? opts.scope.trim() : "";
    const q = typeof opts.q === "string" ? opts.q.trim().toLowerCase() : "";
    const tokens = q ? q.split(/\s+/).map((token) => token.trim()).filter(Boolean) : [];
    const now = Date.now();
    const clauses = ["active = 1", "(expires_at IS NULL OR expires_at > ?)"];
    const params: Array<string | number> = [now];
    if (kind && MEMORY_KINDS.has(kind)) {
      clauses.push("kind = ?");
      params.push(kind);
    }
    if (scope) {
      clauses.push("scope = ?");
      params.push(scope);
    }
    const rows = this.db.query(
      `SELECT * FROM hubbot_memories WHERE ${clauses.join(" AND ")} ORDER BY updated_at DESC, id DESC`,
    ).all(...params) as Array<Record<string, unknown>>;
    const scored: Array<{ memory: SharedMemoryCard; score: number }> = [];
    for (const row of rows) {
      const memory = this.rowToMemory(row);
      let score = 0;
      if (tokens.length) {
        const title = memory.title.toLowerCase();
        const ruleText = memory.rule.toLowerCase();
        const tags = memory.tags.map((tag) => tag.toLowerCase());
        const scopeLower = memory.scope.toLowerCase();
        for (const token of tokens) {
          if (title.includes(token)) score += 4;
          if (ruleText.includes(token)) score += 2;
          if (tags.some((tag) => tag.includes(token))) score += 3;
          if (scopeLower.includes(token)) score += 1;
        }
        if (!score) continue; // a keyword search only returns actual matches
      }
      if (memory.verified) score += 1;
      const ageHours = Math.max(0, (now - memory.updated_at) / 3_600_000);
      score += Math.max(0, 1 - ageHours / 720);
      scored.push({ memory, score });
    }
    scored.sort((a, b) => b.score - a.score || b.memory.updated_at - a.memory.updated_at || b.memory.id - a.memory.id);
    const top = scored.slice(0, limit).map((entry) => entry.memory);
    // Usage telemetry for the hygiene report (keyword searches only).
    if (q) {
      for (const memory of top) {
        memory.hit_count = (memory.hit_count ?? 0) + 1;
        memory.last_used_at = now;
        try {
          this.db.run("UPDATE hubbot_memories SET hit_count = hit_count + 1, last_used_at = ? WHERE id = ?", [now, memory.id]);
        } catch {
          /* Telemetry is best-effort. */
        }
      }
    }
    return top;
  }

  /** Active, non-expired `dossier`/`fact` memories (long-lived reference knowledge). */
  listDossierMemories(limit = 20): SharedMemoryCard[] {
    const now = Date.now();
    const safeLimit = Math.min(50, Math.max(1, Math.round(limit)));
    const rows = this.db.query(
      `SELECT * FROM hubbot_memories
       WHERE active = 1 AND kind IN ('dossier', 'fact') AND (expires_at IS NULL OR expires_at > ?)
       ORDER BY updated_at DESC, id DESC LIMIT ?`,
    ).all(now, safeLimit) as Array<Record<string, unknown>>;
    return rows.map((row) => this.rowToMemory(row));
  }

  /** Memory-hygiene snapshot for the self-audit endpoint. */
  getMemoryHygiene(): HubBotMemoryHygiene {
    const now = Date.now();
    const countOf = (where: string, params: Array<string | number> = []): number => {
      const row = this.db.query(`SELECT COUNT(*) AS n FROM hubbot_memories WHERE ${where}`).get(...params) as { n: number } | null;
      return Number(row?.n ?? 0) || 0;
    };
    const activeTitles = (this.db.query("SELECT title FROM hubbot_memories WHERE active = 1").all() as Array<{ title: string | null }>)
      .map((row) => (row.title ?? "").trim().toLowerCase())
      .filter(Boolean);
    const titleCounts = new Map<string, number>();
    for (const title of activeTitles) titleCounts.set(title, (titleCounts.get(title) ?? 0) + 1);
    let duplicateTitles = 0;
    for (const occurrences of titleCounts.values()) {
      if (occurrences > 1) duplicateTitles += occurrences - 1;
    }
    return {
      total_active: countOf("active = 1"),
      expired_count: countOf("expires_at IS NOT NULL AND expires_at <= ?", [now]),
      duplicate_titles: duplicateTitles,
      dossier_count: countOf("active = 1 AND (expires_at IS NULL OR expires_at > ?) AND kind IN ('dossier', 'fact')", [now]),
      suppression_count: countOf("active = 1 AND (expires_at IS NULL OR expires_at > ?) AND kind = 'suppression'", [now]),
    };
  }

  /** All-or-nothing bundle import. Imported rows are never trusted as verified. */
  importMemoriesTransactional(inputs: SharedMemoryInput[]): SharedMemoryCard[] {
    return this.db.transaction(() => inputs.map((input) => this.createMemory({ ...input, verified: false })))();
  }

  // -- missions ----------------------------------------------------------

  private rowToMission(row: Record<string, unknown>): HubBotMission {
    const status = String(row.status ?? "draft") as HubBotMissionStatus;
    const valid: HubBotMissionStatus[] = ["draft", "running", "completed", "cancelled"];
    const version = Number(row.version);
    return {
      id: Number(row.id),
      title: String(row.title ?? ""),
      goal: String(row.goal ?? ""),
      status: valid.includes(status) ? status : "draft",
      steps: parseStepsJson(row.steps_json as string | null),
      summary: String(row.summary ?? ""),
      created_at: Number(row.created_at ?? 0),
      updated_at: Number(row.updated_at ?? 0),
      version: Number.isInteger(version) && version > 0 ? version : 1,
    };
  }

  private missionView(mission: HubBotMission): HubBotMissionView {
    const progress: HubBotMissionProgress = { total: mission.steps.length, done: 0, in_progress: 0, pending: 0 };
    for (const step of mission.steps) {
      if (step.status === "done") progress.done += 1;
      else if (step.status === "in_progress") progress.in_progress += 1;
      else if (step.status === "pending") progress.pending += 1;
    }
    return { ...mission, progress };
  }

  private loadMission(id: number): HubBotMission | null {
    const row = this.db.query("SELECT * FROM hubbot_missions WHERE id = ?").get(id) as Record<string, unknown> | null;
    return row ? this.rowToMission(row) : null;
  }

  listMissions(): HubBotMissionView[] {
    this.drainPendingCompletionReports();
    const rows = this.db.query(
      "SELECT * FROM hubbot_missions ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'draft' THEN 1 ELSE 2 END, updated_at DESC, id DESC",
    ).all() as Array<Record<string, unknown>>;
    return rows.map((row) => this.missionView(this.rowToMission(row)));
  }

  getMission(id: number): HubBotMissionView | null {
    const mission = this.loadMission(id);
    return mission ? this.missionView(mission) : null;
  }

  runningMissionCount(): number {
    const row = this.db.query("SELECT COUNT(*) AS n FROM hubbot_missions WHERE status = 'running'").get() as { n: number } | null;
    return Number(row?.n ?? 0) || 0;
  }

  private saveMission(mission: HubBotMission): void {
    const expected = Number.isInteger(mission.version) && mission.version > 0 ? mission.version : 1;
    const result = this.db.run(
      `UPDATE hubbot_missions
       SET title = ?, goal = ?, status = ?, steps_json = ?, summary = ?, updated_at = ?, version = version + 1
       WHERE id = ? AND version = ?`,
      [mission.title, mission.goal, mission.status, JSON.stringify(mission.steps), mission.summary, mission.updated_at, mission.id, expected],
    );
    if (Number(result.changes) === 1) {
      mission.version = expected + 1;
      return;
    }
    const exists = this.db.query("SELECT id FROM hubbot_missions WHERE id = ?").get(mission.id) as { id: number } | null;
    if (!exists) throw new HubBotOpsError(`mission ${mission.id} not found`, 404, "not_found");
    throw new HubBotOpsError(`mission ${mission.id} version conflict`, 409, "mission_version_conflict");
  }

  private assertStoredMissionGraph(mission: HubBotMission): void {
    assertValidMissionStepGraph(mission.steps);
  }

  private dependenciesDone(mission: HubBotMission, step: HubBotMissionStep): boolean {
    if (!step.depends_on.length) return true;
    const byIndex = new Map(mission.steps.map((entry) => [entry.index, entry]));
    return step.depends_on.every((dep) => byIndex.get(dep)?.status === "done");
  }

  private initiallyDispatchable(mission: HubBotMission, step: HubBotMissionStep): boolean {
    return step.status === "pending"
      && step.task_id == null
      && step.attempt === 0
      && this.dependenciesDone(mission, step);
  }

  private buildPlanSteps(
    goal: string,
    available: HubBotPeerView[],
    assigneeHint?: string,
    labels?: Map<string, string>,
  ): HubBotMissionStep[] {
    const labelOf = (id: string): string => labels ? (labels.get(id) || id) : this.labelFor(id);
    const plan = autoPlanMission(goal, available);
    return plan.map((step, idx) => {
      const assigneeId = assigneeHint && plan.length === 1 ? assigneeHint : step.assignee_id;
      const assigneeName = assigneeId
        ? (peerLabelOf(available.find((peer) => peer.id === assigneeId)) || labelOf(assigneeId))
        : "";
      return {
        index: idx + 1,
        title: step.title,
        instruction: `미션 목표: ${goal}\n이번 단계: ${step.title}`,
        assignee_id: assigneeId,
        assignee_name: assigneeName,
        task_id: null,
        room_id: "",
        status: "pending",
        latest_update: "",
        depends_on: [],
        attempt: 0,
        evidence: "",
      };
    });
  }

  private normalizeProvidedSteps(
    rawSteps: unknown[],
    available: HubBotPeerView[] = this.availableBots(),
    labels?: Map<string, string>,
  ): HubBotMissionStep[] {
    const labelOf = (id: string): string => labels ? (labels.get(id) || id) : this.labelFor(id);
    if (rawSteps.length > MAX_MISSION_STEPS) {
      throw invalidDependencyGraph(`explicit mission steps must not exceed ${MAX_MISSION_STEPS}`);
    }
    const steps: HubBotMissionStep[] = [];
    for (let idx = 0; idx < rawSteps.length; idx += 1) {
      const item = rawSteps[idx];
      if (!item || typeof item !== "object" || Array.isArray(item)) {
        throw new HubBotOpsError("each mission step must be an object");
      }
      const obj = item as Record<string, unknown>;
      if (Object.prototype.hasOwnProperty.call(obj, "index") && obj.index !== idx + 1) {
        throw invalidDependencyGraph(`step ${idx + 1} index conflicts with its submission position`);
      }
      const title = asString(obj.title, MISSION_STEP_TITLE_MAX + 1) || clip(asString(obj.instruction, 300), MISSION_STEP_TITLE_MAX);
      if (!title) throw new HubBotOpsError("each mission step needs a title or instruction");
      if (title.length > MISSION_STEP_TITLE_MAX) throw new HubBotOpsError(`step title must be at most ${MISSION_STEP_TITLE_MAX} characters`);
      const instruction = asString(obj.instruction, MISSION_STEP_INSTRUCTION_MAX + 1) || title;
      if (instruction.length > MISSION_STEP_INSTRUCTION_MAX) {
        throw new HubBotOpsError(`step instruction must be at most ${MISSION_STEP_INSTRUCTION_MAX} characters`);
      }
      let dependsOn: number[] = [];
      if (Object.prototype.hasOwnProperty.call(obj, "depends_on")) {
        if (!Array.isArray(obj.depends_on)) {
          throw invalidDependencyGraph(`step ${idx + 1} depends_on must be an array`);
        }
        dependsOn = obj.depends_on.map((dep) => {
          if (typeof dep !== "number" || !Number.isInteger(dep)) {
            throw invalidDependencyGraph(`step ${idx + 1} depends_on entries must be integers`);
          }
          return dep;
        });
      }
      const guardrail: Pick<HubBotMissionStep, "expected_output" | "max_attempts" | "max_stalls"> = {};
      if (obj.expected_output !== undefined && obj.expected_output !== null) {
        if (typeof obj.expected_output !== "string") throw new HubBotOpsError("expected_output must be a string");
        const expected = obj.expected_output.trim();
        if (expected.length > MISSION_EXPECTED_OUTPUT_MAX) {
          throw new HubBotOpsError(`expected_output must be at most ${MISSION_EXPECTED_OUTPUT_MAX} characters`);
        }
        if (expected) guardrail.expected_output = expected;
      }
      for (const field of ["max_attempts", "max_stalls"] as const) {
        const value = obj[field];
        if (value === undefined || value === null) continue;
        if (!isMissionLimit(value)) {
          throw new HubBotOpsError(`${field} must be an integer between 1 and ${MISSION_LIMIT_CEILING}`);
        }
        guardrail[field] = value;
      }
      const hinted = asString(obj.assignee_id, 120);
      const hintedPeer = hinted
        ? available.find((peer) => peer.id === hinted) ?? available.find((peer) => peerLabelOf(peer) === hinted)
        : undefined;
      const bot = hintedPeer
        ?? (hinted ? undefined : available[steps.length % Math.max(1, available.length)]);
      steps.push({
        index: idx + 1,
        title,
        instruction,
        assignee_id: bot?.id ?? hinted,
        assignee_name: bot ? peerLabelOf(bot) : (hinted ? labelOf(hinted) : ""),
        task_id: null,
        room_id: "",
        status: "pending",
        latest_update: "",
        depends_on: dependsOn,
        attempt: 0,
        evidence: "",
        ...guardrail,
      });
    }
    if (!steps.length) throw new HubBotOpsError("at least one mission step is required");
    assertValidMissionStepGraph(steps);
    return steps;
  }

  createMission(input: { title?: unknown; goal?: unknown; steps?: unknown; auto_plan?: unknown }): HubBotMissionView {
    const goal = asString(input.goal, MISSION_GOAL_MAX + 1);
    if (!goal) throw new HubBotOpsError("goal must be a non-empty string");
    if (goal.length > MISSION_GOAL_MAX) throw new HubBotOpsError(`goal must be at most ${MISSION_GOAL_MAX} characters`);
    const rawTitle = asString(input.title, MISSION_TITLE_MAX + 1);
    if (rawTitle.length > MISSION_TITLE_MAX) throw new HubBotOpsError(`title must be at most ${MISSION_TITLE_MAX} characters`);
    const title = rawTitle || clip(goal, 60);
    const stepList = Array.isArray(input.steps) ? input.steps : [];
    if (input.auto_plan === true) {
      for (const item of stepList) {
        if (item && typeof item === "object" && !Array.isArray(item)
          && Object.prototype.hasOwnProperty.call(item as Record<string, unknown>, "depends_on")) {
          throw invalidDependencyGraph("auto_plan cannot be combined with explicit depends_on edges");
        }
      }
    }
    const autoPlan = input.auto_plan === true || stepList.length === 0;
    const allPeers = this.allPeers();
    const labels = buildPeerLabelMap(allPeers);
    const available = HubBotOps.availableBotsFrom(allPeers);
    const steps = autoPlan
      ? this.buildPlanSteps(goal, available, undefined, labels)
      : this.normalizeProvidedSteps(stepList, available, labels);
    for (const step of steps) assertAssignableTarget(step.assignee_id, allPeers);
    const now = Date.now();
    const inserted = this.db.run(
      `INSERT INTO hubbot_missions (title, goal, status, steps_json, summary, created_at, updated_at)
       VALUES (?, ?, 'draft', ?, '', ?, ?)`,
      [title, goal, JSON.stringify(steps), now, now],
    );
    const row = this.db.query("SELECT * FROM hubbot_missions WHERE id = ?").get(Number(inserted.lastInsertRowid)) as Record<string, unknown>;
    return this.missionView(this.rowToMission(row));
  }

  private resolveStepAssignee(
    mission: HubBotMission,
    step: HubBotMissionStep,
    available: HubBotPeerView[],
    allPeers: HubBotPeerView[],
    labels: Map<string, string>,
    position = 0,
    explicitAssignee?: string,
  ): { id: string; name: string } {
    let assigneeId = (explicitAssignee ?? step.assignee_id ?? "").trim();
    if (assigneeId) {
      const peer = allPeers.find((entry) => entry.id === assigneeId)
        ?? allPeers.find((entry) => peerLabelOf(entry) === assigneeId);
      if (peer) assigneeId = peer.id;
    } else {
      const bot = available[position % Math.max(1, available.length)];
      assigneeId = bot?.id ?? "";
    }
    if (!assigneeId) throw new HubBotOpsError("no online bot is available to launch this mission");
    assertAssignableTarget(assigneeId, allPeers);
    const peer = allPeers.find((entry) => entry.id === assigneeId);
    return { id: assigneeId, name: peerLabelOf(peer) || labels.get(assigneeId) || step.assignee_name || assigneeId };
  }

  private effectKey(missionId: number, stepIndex: number, attempt: number): string {
    return `mission:${missionId}:step:${stepIndex}:attempt:${attempt}`;
  }

  private rowToEffect(row: Record<string, unknown>): HubBotMissionEffect {
    const taskId = Number(row.task_id);
    return {
      id: Number(row.id),
      mission_id: Number(row.mission_id),
      step_index: Number(row.step_index),
      attempt: Number(row.attempt),
      effect_type: String(row.effect_type ?? ""),
      idempotency_key: String(row.idempotency_key ?? ""),
      task_id: Number.isInteger(taskId) && taskId > 0 ? taskId : null,
      status: String(row.status ?? ""),
      evidence_summary: String(row.evidence_summary ?? ""),
      created_at: String(row.created_at ?? ""),
    };
  }

  private getEffectByKey(key: string): HubBotMissionEffect | null {
    const row = this.db.query("SELECT * FROM hubbot_mission_effects WHERE idempotency_key = ?").get(key) as Record<string, unknown> | null;
    return row ? this.rowToEffect(row) : null;
  }

  private insertEffect(input: {
    mission_id: number;
    step_index: number;
    attempt: number;
    effect_type: string;
    idempotency_key: string;
    status: string;
    task_id?: number | null;
    evidence_summary?: string;
  }): void {
    this.db.run(
      `INSERT INTO hubbot_mission_effects
       (mission_id, step_index, attempt, effect_type, idempotency_key, task_id, status, evidence_summary, created_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      [
        input.mission_id,
        input.step_index,
        input.attempt,
        input.effect_type,
        input.idempotency_key,
        input.task_id ?? null,
        input.status,
        input.evidence_summary ?? "",
        new Date().toISOString(),
      ],
    );
  }

  private insertReservedEffect(input: {
    mission_id: number;
    step_index: number;
    attempt: number;
    effect_type: string;
    idempotency_key: string;
  }): { id: number } | null {
    return this.db.query(
      `INSERT INTO hubbot_mission_effects
       (mission_id, step_index, attempt, effect_type, idempotency_key, task_id, status, evidence_summary, created_at)
       VALUES (?, ?, ?, ?, ?, NULL, 'reserved', '', ?)
       ON CONFLICT(idempotency_key) DO NOTHING RETURNING id`,
    ).get(
      input.mission_id,
      input.step_index,
      input.attempt,
      input.effect_type,
      input.idempotency_key,
      new Date().toISOString(),
    ) as { id: number } | null;
  }

  private hasOpenReservedEffect(missionId: number, stepIndex: number): boolean {
    const row = this.db.query(
      "SELECT id FROM hubbot_mission_effects WHERE mission_id = ? AND step_index = ? AND status = 'reserved' AND effect_type != 'escalate' LIMIT 1",
    ).get(missionId, stepIndex) as { id: number } | null;
    return Boolean(row);
  }

  listMissionEffects(missionId: number): HubBotMissionEffect[] {
    if (!this.loadMission(missionId)) throw new HubBotOpsError(`mission ${missionId} not found`, 404, "not_found");
    const rows = this.db.query(
      "SELECT * FROM hubbot_mission_effects WHERE mission_id = ? ORDER BY id ASC",
    ).all(missionId) as Array<Record<string, unknown>>;
    return rows.map((row) => this.rowToEffect(row));
  }

  private dispatchStepAttempt(
    missionId: number,
    stepIndex: number,
    effectType: "launch" | "handoff" | "retry",
    input: { assigneeId: string; assigneeName: string; description: string },
    recovering = false,
  ): { mission: HubBotMission; attempt: number } {
    let flushNotifications: (() => void) | undefined;
    let committed: HubBotMission | null = null;
    let committedAttempt = 0;
    let claimedAttempt = 0;
    let rebindingAttempt = 0;
    try {
      const dispatchWork = () => {
        const mission = this.loadMission(missionId);
        if (!mission) throw new HubBotOpsError(`mission ${missionId} not found`, 404, "not_found");
        if (mission.status === "cancelled" || mission.status === "completed") {
          throw new HubBotOpsError(`mission ${missionId} is not running`, 400, "invalid_request");
        }
        this.assertStoredMissionGraph(mission);
        const step = mission.steps.find((entry) => entry.index === stepIndex);
        if (!step) throw new HubBotOpsError(`mission step ${stepIndex} not found`, 400, "invalid_request");
        if (effectType === "retry") {
          if ((step.status !== "blocked" && step.status !== "cancelled")
            || !this.dependenciesDone(mission, step)
            || this.hasOpenReservedEffect(mission.id, step.index)) {
            throw new HubBotOpsError(`mission step ${stepIndex} is not retryable`, 400, "invalid_request");
          }
        } else if (!this.initiallyDispatchable(mission, step)) {
          throw new HubBotOpsError(`mission step ${stepIndex} is not ready for dispatch`, 400, "invalid_request");
        }
        const nextAttempt = step.attempt + 1;
        committedAttempt = nextAttempt;
        const key = this.effectKey(mission.id, step.index, nextAttempt);
        const existing = this.getEffectByKey(key);
        if (existing) {
          if (existing.status === "committed" && existing.task_id != null) {
            if (step.task_id == null) {
              step.task_id = existing.task_id;
              step.room_id = step.room_id || `task:${existing.task_id}`;
              step.status = "in_progress";
              step.attempt = existing.attempt;
              step.evidence = "";
              step.latest_update = "업무 생성·발송됨";
              mission.status = "running";
              mission.updated_at = Date.now();
              rebindingAttempt = existing.attempt;
              this.saveMission(mission);
            }
            committed = mission;
            return;
          }
          throw new HubBotOpsError(`mission step ${stepIndex} dispatch is already claimed`, 409, "mission_effect_conflict");
        }
        claimedAttempt = nextAttempt;
        const insertedRow = this.insertReservedEffect({
          mission_id: mission.id,
          step_index: step.index,
          attempt: nextAttempt,
          effect_type: effectType,
          idempotency_key: key,
        });
        if (!insertedRow) {
          const competing = this.getEffectByKey(key);
          if (competing) throw new HubBotMissionEffectReservationConflict(key);
          throw new HubBotMissionDispatchExecutionError(`mission step ${stepIndex} reservation insert failed`, nextAttempt);
        }
        let created: { task_id: number; room_id: string; flushNotifications?: () => void };
        try {
          created = this.host.createMissionTask({
            title: step.title,
            description: input.description,
            assignee_id: input.assigneeId,
            deferNotifications: true,
          });
        } catch (error) {
          throw new HubBotMissionDispatchExecutionError(errorMessage(error), nextAttempt);
        }
        step.assignee_id = input.assigneeId;
        step.assignee_name = input.assigneeName;
        step.task_id = created.task_id;
        step.room_id = created.room_id;
        step.status = "in_progress";
        step.attempt = nextAttempt;
        step.evidence = "";
        step.latest_update = "업무 생성·발송됨";
        delete step.stall_count;
        delete step.last_stall_checked_at;
        delete step.replan_required;
        mission.status = "running";
        mission.updated_at = Date.now();
        this.saveMission(mission);
        this.db.run(
          "UPDATE hubbot_mission_effects SET status = 'committed', task_id = ? WHERE id = ? AND status = 'reserved'",
          [created.task_id, insertedRow.id],
        );
        flushNotifications = created.flushNotifications;
        committed = mission;
      };
      this.tx(dispatchWork);
    } catch (error) {
      if (!recovering && error instanceof HubBotMissionEffectReservationConflict) {
        return this.dispatchStepAttempt(missionId, stepIndex, effectType, input, true);
      }
      if (rebindingAttempt > 0 && !(error instanceof HubBotMissionDispatchExecutionError)) {
        throw new HubBotMissionDispatchExecutionError(errorMessage(error), rebindingAttempt);
      }
      if (claimedAttempt > 0 && !(error instanceof HubBotMissionDispatchExecutionError)) {
        throw new HubBotMissionDispatchExecutionError(errorMessage(error), claimedAttempt);
      }
      throw error;
    }
    flushPostCommit(flushNotifications);
    if (!committed) throw new HubBotOpsError(`mission ${missionId} dispatch failed`, 500, "mission_dispatch_failed");
    return { mission: committed, attempt: committedAttempt };
  }

  private recordFailedAttempt(
    missionId: number,
    stepIndex: number,
    attempt: number,
    effectType: "launch" | "handoff" | "retry",
    error: unknown,
  ): boolean {
    const message = memberFailureMessage(error);
    console.warn(`[hubbot] mission ${missionId} step ${stepIndex} ${effectType} attempt ${attempt} failed: ${redactedDiagnostic(error)}`);
    let changed = false;
    try {
      const recordWork = () => {
        const mission = this.loadMission(missionId);
        if (!mission) return;
        if (mission.status !== "draft" && mission.status !== "running") return;
        const step = mission.steps.find((entry) => entry.index === stepIndex);
        if (!step) return;
        if (step.task_id != null || step.attempt !== attempt - 1) return;
        const key = this.effectKey(mission.id, step.index, attempt);
        if (this.getEffectByKey(key)) return;
        this.insertEffect({
          mission_id: mission.id,
          step_index: step.index,
          attempt,
          effect_type: effectType,
          idempotency_key: key,
          status: "failed",
          evidence_summary: message,
        });
        step.status = "blocked";
        step.task_id = null;
        step.room_id = "";
        step.attempt = attempt;
        step.evidence = "";
        step.latest_update = message;
        mission.status = "running";
        mission.updated_at = Date.now();
        this.saveMission(mission);
        changed = true;
      };
      this.tx(recordWork);
    } catch {
      return false;
    }
    return changed;
  }

  private buildStepDispatchDescription(mission: HubBotMission, step: HubBotMissionStep): string {
    const extra = [
      step.expected_output ? `\n[기대 산출물] ${step.expected_output}` : "",
      step.last_guardrail_reason ? `\n[이전 반려 사유] ${clip(step.last_guardrail_reason, 300)}` : "",
    ].join("");
    const base = `${step.instruction}${extra}`;
    if (!step.depends_on.length) return base;
    const byIndex = new Map(mission.steps.map((entry) => [entry.index, entry]));
    const deps = step.depends_on
      .map((dep) => byIndex.get(dep))
      .filter((entry): entry is HubBotMissionStep => Boolean(entry));
    if (!deps.length) return base;
    const cappedBase = `${step.instruction.slice(0, MISSION_STEP_INSTRUCTION_MAX)}${extra}`;
    const header = "\n[선행 단계 결과]";
    const labels = deps.map((dep) => `\n- ${dep.index}. ${clip(dep.title, 80)}: `);
    const fixedOverhead = cappedBase.length + header.length + labels.reduce((sum, label) => sum + label.length, 0);
    const evidenceBudget = Math.max(1, Math.floor((3900 - fixedOverhead) / deps.length));
    const sections = deps.map((dep, index) => {
      const evidence = (dep.evidence || dep.latest_update || "완료").replace(/\s+/g, " ").trim().slice(0, evidenceBudget);
      return `${labels[index]}${evidence || "완료"}`;
    });
    const combined = `${cappedBase}${header}${sections.join("")}`;
    return combined.length > 3900 ? `${combined.slice(0, 3899)}…` : combined;
  }

  launchMission(id: number): HubBotMissionView {
    const mission = this.loadMission(id);
    if (!mission) throw new HubBotOpsError(`mission ${id} not found`, 404, "not_found");
    if (mission.status === "completed") throw new HubBotOpsError("mission is already completed");
    if (mission.status === "cancelled") throw new HubBotOpsError("mission was cancelled");
    this.assertStoredMissionGraph(mission);
    const allPeers = this.allPeers();
    const labels = buildPeerLabelMap(allPeers);
    const available = HubBotOps.availableBotsFrom(allPeers);
    const readySteps = mission.steps.filter((step) => this.initiallyDispatchable(mission, step));
    if (!readySteps.length && mission.status === "draft") {
      throw new HubBotOpsError("mission has no pending step to launch");
    }
    const resolved = new Map<number, { id: string; name: string }>();
    readySteps.forEach((step, position) => {
      resolved.set(step.index, this.resolveStepAssignee(mission, step, available, allPeers, labels, position));
    });
    let launched = 0;
    let firstFailure: HubBotMissionDispatchExecutionError | null = null;
    for (const step of readySteps) {
      const assignee = resolved.get(step.index)!;
      try {
        this.dispatchStepAttempt(mission.id, step.index, "launch", {
          assigneeId: assignee.id,
          assigneeName: assignee.name,
          description: this.buildStepDispatchDescription(mission, step),
        });
        launched += 1;
      } catch (error) {
        if (!(error instanceof HubBotMissionDispatchExecutionError)) throw error;
        this.recordFailedAttempt(mission.id, step.index, error.attempt || step.attempt + 1, "launch", error);
        if (!firstFailure) firstFailure = error;
      }
    }
    if (firstFailure) {
      safeBroadcastSnapshot(this.host, "launchMission");
      throw new HubBotOpsError(`mission partially failed to launch: ${memberFailureMessage(firstFailure)}`, 500, "mission_partial_launch_failed");
    }
    if (launched === 0 && mission.status === "draft") {
      throw new HubBotOpsError("mission has no pending step to launch");
    }
    safeBroadcastSnapshot(this.host, "launchMission");
    const current = this.getMission(id);
    if (!current) throw new HubBotOpsError(`mission ${id} not found`, 404, "not_found");
    return current;
  }

  cancelMission(id: number): HubBotMissionView {
    const mission = this.loadMission(id);
    if (!mission) throw new HubBotOpsError(`mission ${id} not found`, 404, "not_found");
    if (mission.status === "completed") throw new HubBotOpsError("mission is already completed");
    mission.status = "cancelled";
    mission.updated_at = Date.now();
    for (const step of mission.steps) {
      if (step.status === "pending" || step.status === "in_progress" || step.status === "blocked") {
        step.status = "cancelled";
        if (!step.latest_update) step.latest_update = "미션 취소";
      }
    }
    this.saveMission(mission);
    safeBroadcastSnapshot(this.host, "cancelMission");
    return this.missionView(mission);
  }

  retryMissionStep(
    missionId: number,
    opts: { step_index?: unknown; assignee_id?: unknown } = {},
  ): HubBotMissionView {
    const mission = this.loadMission(missionId);
    if (!mission) throw new HubBotOpsError(`mission ${missionId} not found`, 404, "not_found");
    if (mission.status !== "running") throw new HubBotOpsError("only a running mission step can be retried", 400, "invalid_request");
    this.assertStoredMissionGraph(mission);
    let target: HubBotMissionStep | undefined;
    if (opts.step_index !== undefined) {
      const raw = opts.step_index;
      if (typeof raw !== "number" || !Number.isInteger(raw) || raw < 1 || raw > mission.steps.length) {
        throw new HubBotOpsError("step_index must be a positive integer step number", 400, "invalid_request");
      }
      target = mission.steps.find((step) => step.index === raw);
      if (!target) throw new HubBotOpsError(`mission step ${raw} not found`, 400, "invalid_request");
    } else {
      target = mission.steps.find((step) =>
        (step.status === "blocked" || step.status === "cancelled")
        && this.dependenciesDone(mission, step)
        && !this.hasOpenReservedEffect(mission.id, step.index));
      if (!target) throw new HubBotOpsError("mission has no retryable blocked step", 400, "invalid_request");
    }
    if (target.status !== "blocked" && target.status !== "cancelled") {
      throw new HubBotOpsError("only blocked or cancelled mission steps can be retried", 400, "invalid_request");
    }
    if (!this.dependenciesDone(mission, target)) {
      throw new HubBotOpsError("mission step dependencies are not complete", 400, "invalid_request");
    }
    if (this.hasOpenReservedEffect(mission.id, target.index)) {
      throw new HubBotOpsError("mission step dispatch is already claimed", 400, "invalid_request");
    }
    const allPeers = this.allPeers();
    const labels = buildPeerLabelMap(allPeers);
    const available = HubBotOps.availableBotsFrom(allPeers);
    let explicit: string | undefined;
    if (opts.assignee_id !== undefined && opts.assignee_id !== null) {
      if (typeof opts.assignee_id !== "string" || !opts.assignee_id.trim()) {
        throw new HubBotOpsError("assignee_id must be a non-empty string", 400, "invalid_request");
      }
      explicit = opts.assignee_id.trim();
    }
    const assignee = this.resolveStepAssignee(mission, target, available, allPeers, labels, 0, explicit);
    try {
      this.dispatchStepAttempt(mission.id, target.index, "retry", {
        assigneeId: assignee.id,
        assigneeName: assignee.name,
        description: this.buildStepDispatchDescription(mission, target),
      });
    } catch (error) {
      if (!(error instanceof HubBotMissionDispatchExecutionError)) throw error;
      this.recordFailedAttempt(mission.id, target.index, error.attempt || target.attempt + 1, "retry", error);
      safeBroadcastSnapshot(this.host, "retryMissionStep");
      throw new HubBotOpsError(`mission step retry failed: ${memberFailureMessage(error)}`, 500, "mission_retry_failed");
    }
    safeBroadcastSnapshot(this.host, "retryMissionStep");
    const current = this.getMission(missionId);
    if (!current) throw new HubBotOpsError(`mission ${missionId} not found`, 404, "not_found");
    return current;
  }

  private buildCompletionSummary(mission: HubBotMission): string {
    const done = mission.steps.filter((step) => step.status === "done").length;
    return `미션 완료 · ${done}/${mission.steps.length} 단계 · ${mission.title}`;
  }

  private buildCompletionReport(mission: HubBotMission): string {
    const lines = [
      `🎯 미션 완료 — **${mission.title}**`,
      `목표: ${clip(mission.goal, 200)}`,
      "",
    ];
    for (const step of mission.steps) {
      const who = step.assignee_name || step.assignee_id || "미지정";
      const update = clip(step.latest_update || "완료", 120);
      lines.push(`${step.index}. ${step.title} — ${who} · ${update}`);
    }
    const done = mission.steps.filter((step) => step.status === "done").length;
    lines.push("", `요약: ${done}/${mission.steps.length} 단계 완료`);
    lines.push("", "[선택지]", "미션 현황", "봇 현황 보여줘", "승인·미응답 확인", "유휴 봇에 업무 배분");
    return lines.join("\n");
  }

  private completeMissionIfAllDone(missionId: number): HubBotMission | null {
    let completed: HubBotMission | null = null;
    try {
      const completeWork = () => {
        const mission = this.loadMission(missionId);
        if (!mission || mission.status !== "running") return;
        if (!mission.steps.length || !mission.steps.every((step) => step.status === "done")) return;
        const key = `mission:${mission.id}:complete`;
        if (!this.getEffectByKey(key)) {
          this.insertEffect({
            mission_id: mission.id,
            step_index: 0,
            attempt: 1,
            effect_type: "complete",
            idempotency_key: key,
            status: "reserved",
          });
        }
        mission.status = "completed";
        mission.summary = this.buildCompletionSummary(mission);
        mission.updated_at = Date.now();
        this.saveMission(mission);
        completed = mission;
      };
      this.tx(completeWork);
    } catch {
      return null;
    }
    return completed;
  }

  private buildEscalationReport(mission: HubBotMission, stepIndex: number, reason: string): string {
    const step = mission.steps.find((entry) => entry.index === stepIndex);
    const who = step?.assignee_name || step?.assignee_id || "미지정";
    return [
      `⚠️ 미션 단계 막힘 · 재계획 필요 — **${mission.title}**`,
      `${stepIndex}. ${step?.title ?? ""} — ${who}`,
      `사유: ${reason}`,
      ...(step?.expected_output ? [`미충족 기대 산출물: ${step.expected_output}`] : []),
      "",
      "[선택지]",
      "미션 현황",
      "봇 현황 보여줘",
      "유휴 봇에 업무 배분",
    ].join("\n");
  }

  /** Reserves one CEO report per step attempt; call inside the mission-save transaction. */
  private queueEscalation(missionId: number, step: HubBotMissionStep, reason: string): void {
    const key = `${this.effectKey(missionId, step.index, step.attempt)}:escalate`;
    if (this.getEffectByKey(key)) return;
    this.insertEffect({
      mission_id: missionId,
      step_index: step.index,
      attempt: step.attempt,
      effect_type: "escalate",
      idempotency_key: key,
      status: "reserved",
      evidence_summary: reason,
    });
  }

  /** Posts queued completion and escalation reports (outbox drain). */
  drainPendingCompletionReports(): number {
    const rows = this.db.query(
      "SELECT id, mission_id FROM hubbot_mission_effects WHERE effect_type IN ('complete', 'escalate') AND status = 'reserved' ORDER BY id ASC",
    ).all() as Array<{ id: number; mission_id: number }>;
    let drained = 0;
    for (const row of rows) {
      let flushNotifications: (() => void) | undefined;
      let committed = false;
      try {
        const drainWork = () => {
          const effect = this.db.query(
            "SELECT * FROM hubbot_mission_effects WHERE id = ? AND status = 'reserved'",
          ).get(row.id) as Record<string, unknown> | null;
          if (!effect) return;
          const mission = this.loadMission(row.mission_id);
          // Nothing to report for a missing mission, nor to replan once the CEO
          // has cancelled it: close the row so it is not re-drained forever.
          if (!mission || (effect.effect_type === "escalate" && mission.status === "cancelled")) {
            this.db.run(
              "UPDATE hubbot_mission_effects SET status = 'cancelled' WHERE id = ? AND status = 'reserved'",
              [row.id],
            );
            return;
          }
          const report = effect.effect_type === "escalate"
            ? this.buildEscalationReport(mission, Number(effect.step_index), String(effect.evidence_summary ?? ""))
            : this.buildCompletionReport(mission);
          const posted = this.host.postToHubChat(report, { deferNotifications: true });
          this.db.run(
            "UPDATE hubbot_mission_effects SET status = 'committed' WHERE id = ? AND status = 'reserved'",
            [row.id],
          );
          flushNotifications = posted.flushNotifications;
          committed = true;
        };
        this.tx(drainWork);
      } catch {
        continue;
      }
      if (committed) {
        flushPostCommit(flushNotifications);
        drained += 1;
      }
    }
    return drained;
  }

  /**
   * Counts one stall window against an in-progress step. Repeated calls inside
   * `windowMs` are no-ops; reaching `max_stalls` blocks the step, flags replan
   * and queues a CEO report.
   */
  recordMissionStall(
    missionId: number,
    stepIndex: number,
    reason: string,
    opts: { now?: number; windowMs?: number } = {},
  ): { counted: boolean; blocked: boolean; stall_count: number } {
    const now = opts.now ?? Date.now();
    const windowMs = opts.windowMs
      ?? Math.max(1, Math.round(this.host.getWatchdogConfig().stall_threshold_minutes || 15)) * 60_000;
    let result = { counted: false, blocked: false, stall_count: 0 };
    try {
      this.tx(() => {
        const mission = this.loadMission(missionId);
        if (!mission || mission.status !== "running") return;
        const step = mission.steps.find((entry) => entry.index === stepIndex);
        if (!step) return;
        const count = step.stall_count ?? 0;
        result = { counted: false, blocked: step.status === "blocked", stall_count: count };
        if (step.status !== "in_progress") return;
        if (step.last_stall_checked_at !== undefined && now - step.last_stall_checked_at < windowMs) return;
        const next = count + 1;
        const limit = step.max_stalls ?? MISSION_DEFAULT_MAX_STALLS;
        const why = clip(reason || "진행 없음", 300);
        step.stall_count = next;
        step.last_stall_checked_at = now;
        step.last_guardrail_reason = why;
        if (next >= limit) {
          step.status = "blocked";
          step.replan_required = true;
          step.latest_update = clip(`멈춤 ${next}/${limit} · 재계획 필요: ${why}`, 500);
          mission.summary = `재계획 필요 · ${step.index}단계 ${step.title}`;
          this.queueEscalation(mission.id, step, `멈춤 ${next}회: ${why}`);
        } else {
          step.latest_update = clip(`멈춤 감지 ${next}/${limit}: ${why}`, 500);
        }
        mission.updated_at = now;
        this.saveMission(mission);
        result = { counted: true, blocked: next >= limit, stall_count: next };
      });
    } catch {
      // Rolled back (e.g. version conflict): the next watchdog tick recounts.
      return { counted: false, blocked: false, stall_count: 0 };
    }
    if (result.counted && result.blocked) this.drainPendingCompletionReports();
    return result;
  }

  /** Feeds briefing stall signals into the mission steps bound to those tasks. */
  private recordStalledMissionSteps(stalled: readonly HubBotBriefingStalledTask[], now: number): void {
    if (!stalled.length) return;
    const idleByTask = new Map(stalled.map((task) => [task.id, task.idle_minutes]));
    const rows = this.db.query("SELECT * FROM hubbot_missions WHERE status = 'running'").all() as Array<Record<string, unknown>>;
    let changed = false;
    for (const mission of rows.map((row) => this.rowToMission(row))) {
      for (const step of mission.steps) {
        if (step.status !== "in_progress" || step.task_id == null) continue;
        const idle = idleByTask.get(step.task_id);
        if (idle === undefined) continue;
        const outcome = this.recordMissionStall(mission.id, step.index, `업무 #${step.task_id} ${idle}분 무응답`, { now });
        changed = changed || outcome.counted;
      }
    }
    if (changed) safeBroadcastSnapshot(this.host, "recordStalledMissionSteps");
  }

  private applyUpstreamTaskTransition(
    missionId: number,
    taskId: number,
    taskStatus: string,
    latestUpdate: string,
    byHuman = false,
    previousStatus?: string,
  ): { touched: boolean; changed: boolean; retrySteps: number[] } {
    for (let casAttempt = 0; casAttempt < 3; casAttempt += 1) {
      const mission = this.loadMission(missionId);
      if (!mission || mission.status !== "running") return { touched: false, changed: false, retrySteps: [] };
      let touched = false;
      let changed = false;
      const retrySteps: number[] = [];
      const escalations: Array<{ step: HubBotMissionStep; reason: string }> = [];
      for (const step of mission.steps) {
        if (step.task_id == null || step.task_id !== taskId) continue;
        touched = true;
        if (step.status === "done") continue;
        const mapped = mapTaskStatusToStepStatus(taskStatus);
        const update = (latestUpdate ?? "").trim();
        // A human's verdict is authoritative: the guardrail only polices bot
        // reports. `review` counts too, since bots cannot `done` user-owned tasks.
        const enteringReview = taskStatus.toLowerCase() === "review" && previousStatus?.toLowerCase() !== "review";
        const submitted = mapped === "done" || enteringReview;
        if (!byHuman && submitted && step.expected_output && !hasSubstantiveOutput(update)) {
          const reason = clip(`기대 산출물 미충족(${step.expected_output}) — 완료 보고에 결과 내용이 없습니다: "${clip(update, 40)}"`, 500);
          step.status = "blocked";
          step.evidence = "";
          step.last_guardrail_reason = reason;
          step.latest_update = reason;
          if (step.attempt < (step.max_attempts ?? MISSION_DEFAULT_MAX_ATTEMPTS)) {
            // Unbind the rejected task so only the new attempt can finish the step.
            step.task_id = null;
            step.room_id = "";
            retrySteps.push(step.index);
          } else {
            step.replan_required = true;
            escalations.push({ step, reason });
          }
          changed = true;
          continue;
        }
        // An escalated step stays blocked until retried or completed with output.
        const held = step.replan_required === true && (mapped === "in_progress" || mapped === "pending");
        if (mapped && !held) step.status = mapped;
        if (mapped === "blocked") step.evidence = "";
        if (update) step.latest_update = clip(update, 500);
        if (mapped === "done") {
          delete step.replan_required;
          delete step.last_guardrail_reason;
          const evidence = !update || update === "허브봇 미션 단계 실행" ? "완료" : update;
          if (!step.evidence) step.evidence = clip(evidence, 500);
          if (!step.latest_update || step.latest_update === "허브봇 미션 단계 실행") {
            step.latest_update = clip(evidence, 500);
          }
        }
        changed = true;
      }
      if (!touched) return { touched: false, changed: false, retrySteps: [] };
      if (!changed) return { touched: true, changed: false, retrySteps: [] };
      mission.updated_at = Date.now();
      try {
        // A transaction only when a report must commit together with the block.
        if (escalations.length) {
          this.tx(() => {
            this.saveMission(mission);
            for (const entry of escalations) this.queueEscalation(mission.id, entry.step, entry.reason);
          });
        } else {
          this.saveMission(mission);
        }
        return { touched: true, changed: true, retrySteps };
      } catch (error) {
        if (!(error instanceof HubBotOpsError) || error.code !== "mission_version_conflict" || casAttempt === 2) {
          return { touched: true, changed: false, retrySteps: [] };
        }
      }
    }
    return { touched: true, changed: false, retrySteps: [] };
  }

  /** Redispatches a guardrail-rejected step; a failed redispatch is escalated. */
  private retryRejectedStep(
    missionId: number,
    stepIndex: number,
    available: HubBotPeerView[],
    allPeers: HubBotPeerView[],
    labels: Map<string, string>,
  ): void {
    const mission = this.loadMission(missionId);
    const step = mission?.steps.find((entry) => entry.index === stepIndex);
    // A cancel that lands after the rejection must not spawn a new task.
    if (!mission || !step || mission.status !== "running") return;
    try {
      this.assertStoredMissionGraph(mission);
      const assignee = this.resolveStepAssignee(mission, step, available, allPeers, labels);
      this.dispatchStepAttempt(mission.id, step.index, "retry", {
        assigneeId: assignee.id,
        assigneeName: assignee.name,
        description: this.buildStepDispatchDescription(mission, step),
      });
    } catch (error) {
      const attempt = error instanceof HubBotMissionDispatchExecutionError && error.attempt ? error.attempt : step.attempt + 1;
      this.recordFailedAttempt(mission.id, step.index, attempt, "retry", error);
      this.tx(() => {
        const current = this.loadMission(missionId);
        const target = current?.steps.find((entry) => entry.index === stepIndex);
        if (!current || current.status !== "running" || !target || target.status !== "blocked") return;
        target.replan_required = true;
        current.updated_at = Date.now();
        this.saveMission(current);
        this.queueEscalation(current.id, target, `재발송 실패: ${memberFailureMessage(error)}`);
      });
    }
  }

  /**
   * Called whenever a task changes. Updates every running mission step bound
   * to the task and consolidates the mission once all steps are done.
   * `byHuman` marks a human-made change, which skips the output guardrail.
   */
  syncForTask(
    taskId: number,
    taskStatus: string,
    latestUpdate: string,
    { byHuman = false, previousStatus }: { byHuman?: boolean; previousStatus?: string } = {},
  ): HubBotMission[] {
    const running = (this.db.query("SELECT * FROM hubbot_missions WHERE status = 'running'").all() as Array<Record<string, unknown>>)
      .map((row) => this.rowToMission(row));
    const newlyCompleted: HubBotMission[] = [];
    let anyChanged = false;
    const allPeers = this.allPeers();
    const labels = buildPeerLabelMap(allPeers);
    const available = HubBotOps.availableBotsFrom(allPeers);
    for (const missionRow of running) {
      const upstream = this.applyUpstreamTaskTransition(missionRow.id, taskId, taskStatus, latestUpdate, byHuman, previousStatus);
      if (!upstream.touched) continue;
      anyChanged = anyChanged || upstream.changed;
      for (const stepIndex of upstream.retrySteps) {
        try {
          this.retryRejectedStep(missionRow.id, stepIndex, available, allPeers, labels);
        } catch {
          /* The step is already blocked with its reason; manual retry remains. */
        }
      }
      let mission = this.loadMission(missionRow.id);
      if (!mission || mission.status !== "running") continue;
      try {
        this.assertStoredMissionGraph(mission);
        const readySteps = mission.steps.filter((step) => this.initiallyDispatchable(mission!, step));
        readySteps.forEach((step, position) => {
          try {
            const currentMission = mission!;
            const assignee = this.resolveStepAssignee(currentMission, step, available, allPeers, labels, position);
            this.dispatchStepAttempt(currentMission.id, step.index, "handoff", {
              assigneeId: assignee.id,
              assigneeName: assignee.name,
              description: this.buildStepDispatchDescription(currentMission, step),
            });
            anyChanged = true;
          } catch (error) {
            const recorded = this.recordFailedAttempt(mission!.id, step.index, error instanceof HubBotMissionDispatchExecutionError && error.attempt ? error.attempt : step.attempt + 1, "handoff", error);
            anyChanged = anyChanged || recorded;
          }
        });
      } catch {
        /* A corrupt mission graph must never fail the caller's task update. */
      }
      mission = this.loadMission(missionRow.id);
      if (mission && mission.status === "running") {
        const completed = this.completeMissionIfAllDone(mission.id);
        if (completed) {
          newlyCompleted.push(completed);
          anyChanged = true;
        }
      }
    }
    try {
      if (this.drainPendingCompletionReports() > 0) anyChanged = true;
    } catch {
      /* Replay is nonfatal to task synchronization. */
    }
    if (anyChanged) safeBroadcastSnapshot(this.host, "syncForTask");
    return newlyCompleted;
  }

}

export const HUBBOT_OPS_ROOM_ID = HUBBOT_ROOM_ID;
export const HUBBOT_OPS_BOT_ID = HUBBOT_ID;
export const HUBBOT_OPS_BOT_NAME = HUBBOT_NAME;
