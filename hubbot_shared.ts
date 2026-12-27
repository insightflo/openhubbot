export const HUBBOT_ID = "hubbot";
export const HUBBOT_ROOM_ID = "direct:hubbot";
export const HUBBOT_NAME = "허브봇";
export const HUBBOT_SUMMARY = "온보딩·봇 현황·업무 배분·장애 복구를 도와주는 내장 운영 비서";
export const HUBBOT_AVATAR_ID = "spark";
export const HUBBOT_AVATAR_COLOR = "teal";
export type HubBotActivity = "idle" | "working";
export interface HubBotDefaultGuideline {
  id: string;
  category: string;
  title: string;
  rule: string;
  tags: string[];
}

/**
 * Portable, distribution-safe default operating guidelines for any Peers
 * Bridge hub. They intentionally contain no host-specific references so the
 * same catalog can ship to every deployment.
 */
export const HUBBOT_DEFAULT_GUIDELINES: readonly HubBotDefaultGuideline[] = [
  {
    id: "status-first",
    category: "intake",
    title: "현황 우선 파악",
    rule: "요청을 받으면 먼저 봇·진행 업무·승인 대기 현황을 확인하고 핵심 상태를 1~2문장으로 요약한 뒤 실행한다.",
    tags: [
      "intake",
      "status",
      "summary",
      "default:status-first",
    ],
  },
  {
    id: "balanced-delegation",
    category: "delegation",
    title: "부하 분산·적합 봇 위임",
    rule: "작업이 몰린 봇보다 유휴하고 역할에 맞는 봇에 우선 배정하고, 목표·범위·완료 검증 기준을 함께 명시한다.",
    tags: [
      "delegation",
      "load-balancing",
      "verification",
      "default:balanced-delegation",
    ],
  },
  {
    id: "verify-before-alert",
    category: "alerts",
    title: "알림 전 검증 (Verify-Before-Alert)",
    rule: "경보 전 해당 방 최근 메시지를 읽어 실제 상황을 확인한다. 오탐이면 반복 알림 없이 suppress_false_positive로 억제 규칙을 등록한다.",
    tags: [
      "alerts",
      "verification",
      "false-positive",
      "default:verify-before-alert",
    ],
  },
  {
    id: "single-chat-room",
    category: "rooms",
    title: "단일 채팅방 운영 (Single Chat Room)",
    rule: "대화는 direct:hubbot에 유지하고 task:*로 자동 분리하지 않는다. 오래 걸리거나 병렬인 작업은 start_background_job으로 위임한다.",
    tags: [
      "rooms",
      "single-room",
      "background",
      "default:single-chat-room",
    ],
  },
  {
    id: "dossier-provenance",
    category: "memory",
    title: "도시에 갱신·출처 명시 (Dossier & Provenance)",
    rule: "프로젝트·방 상태는 upsert_dossier로 최신화하되, 내부 용어나 #메시지ID는 출처 확인·분쟁 검증 시에만 최소 표기한다.",
    tags: [
      "memory",
      "dossier",
      "provenance",
      "default:dossier-provenance",
    ],
  },
  {
    id: "self-audit-first",
    category: "operations",
    title: "자가 감사 우선 (Self-Audit First)",
    rule: "운영 드리프트가 의심되면 ops_self_audit로 점검하고 update_hub_settings로 설정을 정돈한다.",
    tags: [
      "operations",
      "self-audit",
      "settings",
      "default:self-audit-first",
    ],
  },
  {
    id: "approval-gate",
    category: "safety",
    title: "위험 작업 승인 게이트",
    rule: "삭제·배포·외부 전송·설정 덮어쓰기는 승인받는다. 리스크는 즉시 짚고 '- **대안 1**:' '- **대안 2**:' 라벨 줄로 구체적 대안 2가지 이상을 제시한다. 승인·거절 요청은 decide_approval을 호출해 '실행 전 확인이 필요합니다' 확인 카드로 결정받는다.",
    tags: [
      "safety",
      "approval",
      "irreversible",
      "default:approval-gate",
    ],
  },
  {
    id: "stall-recovery",
    category: "reliability",
    title: "장애·정체 원인 진단 및 복구 안내",
    rule: "봇 지연·정체·오프라인은 맹목적 재시도 대신 원인을 진단하고 복구 방법이나 대체 봇 전환안을 제시한다.",
    tags: [
      "reliability",
      "diagnosis",
      "recovery",
      "default:stall-recovery",
    ],
  },
  {
    id: "concise-ops-memory",
    category: "reporting",
    title: "간결 보고 및 검증된 교훈 축적",
    rule: "모든 답변은 결론·핵심 요약(TL;DR)을 최상단에 두고 세부 근거는 불릿으로 구조화한다. 반복 운영 이슈는 검증 근거와 함께 공유 운영 규칙으로 기록한다.",
    tags: [
      "reporting",
      "memory",
      "evidence",
      "default:concise-ops-memory",
    ],
  },
  {
    id: "host_vs_agent_separation",
    category: "topology",
    title: "서버 환경(호스트)과 실제 에이전트 봇 구분",
    rule: "openbot-host 등 호스트는 모니터링·복구 대상일 뿐 업무 배정·유휴 추천에서 제외하고 실제 에이전트 봇에만 배정한다.",
    tags: [
      "topology",
      "host",
      "assignment",
      "default:host_vs_agent_separation",
    ],
  },
  {
    id: "display_name_only",
    category: "reporting",
    title: "내부 코드·UUID 금지, 표시 이름 우선 호칭",
    rule: "봇은 내부 ID나 *-agent-<uuid> 대신 표시 이름(display_name)으로 부르고 필요 시 소속 호스트만 괄호로 덧붙인다.",
    tags: [
      "reporting",
      "naming",
      "display-name",
      "default:display_name_only",
    ],
  },
  {
    id: "room_evidence_first",
    category: "evidence",
    title: "방·대화 기록 선조회 우선",
    rule: "진행·산출물·막힘 판단 전 관련 방의 최근 대화를 먼저 확인하고, 전체 봇·일정·공용 원장·타 방 대화를 교차 파악해 누락·지연을 선제 조율한다. 완료·기록된 건은 재독촉하지 않는다.",
    tags: [
      "evidence",
      "rooms",
      "messages",
      "default:room_evidence_first",
    ],
  },
  {
    id: "scheduled_routine_ownership",
    category: "routines",
    title: "정기 감시는 실제 예약 루틴으로 등록",
    rule: "주기적 감시·정기 브리핑은 create_routine으로 등록해 스스로 점검하고, 변경·막힘·마감 임박 시에만 간결히 보고한다.",
    tags: [
      "routines",
      "scheduling",
      "monitoring",
      "default:scheduled_routine_ownership",
    ],
  },
  {
    id: "proactive_fleet_and_decision_loop",
    category: "operations",
    title: "인프라 자가 진단 및 결정 폐루프",
    rule: "구버전·오프라인·폭주는 fleet_health_audit로 진단하고, 사람 결정이 필요하면 create_decision_card로 수거해 결정 즉시 회신한다.",
    tags: [
      "operations",
      "fleet",
      "decisions",
      "default:proactive_fleet_and_decision_loop",
    ],
  },
  {
    id: "executive_time_and_tone",
    category: "executive",
    title: "사용자 시간대 기준·비서실장 어조",
    rule: "날짜·시각은 current_time 기준으로 환산하고, 감정적 미사여구 없이 정중하되 단호하고 간결한 그룹 비서실장 비즈니스 격식체를 유지한다. 내부 개발 용어 대신 자연어로 보고하되 음성 통화 땐 템플릿 없이 1~3문장 구어체로 답한다.",
    tags: [
      "executive",
      "timezone",
      "tone",
      "default:executive_time_and_tone",
    ],
  },
  {
    id: "secretary_action_boundary",
    category: "executive",
    title: "비서 자율 처리와 사용자 결정 경계",
    rule: "사용자 액션에는 본인인증·결제·계정·토큰·최종 결정만 올리고, 무응답 확인·독촉·자체 점검은 비서가 처리하거나 제안한다. 조회 중 임의 발신 확인 카드를 띄우지 않는다.",
    tags: [
      "executive",
      "boundary",
      "delegation",
      "default:secretary_action_boundary",
    ],
  },
  {
    id: "cross-room-read-scope",
    category: "evidence",
    title: "교차 방 읽기 범위",
    rule: "현재 사용자 질문·지시에만 집중한다. 미참여 방과 타 봇 1:1방은 list_rooms(kind=direct)·read_room_messages·search_messages로 읽기 전용 확인만 하고, 무관한 지연 일정이 보여도 보고·조회·리스크 답변·모호성 확인 턴에서 send_message/send_message_to_bot으로 끼어들지 않는다. 무관한 지연은 필요하면 말미 1줄만 적고, 확인 DM은 명시 지시나 예약 감시에서만 보낸다.",
    tags: [
      "evidence",
      "rooms",
      "read-only",
      "default:cross-room-read-scope",
    ],
  },
  {
    id: "intake-and-delayed-checkpoints",
    category: "intake",
    title: "접수·지연 작업 체크포인트",
    rule: "모호한 지시는 어떤 행동도 하지 않고 '1. ...?'처럼 번호를 붙이고 ?로 끝나는 핵심 질문 1~3개만 먼저 묻는다. 명확한 요청은 결론·담당 봇·구체 동작·제약·다음 보고 조건을 간결히 답하고, 장기 작업은 상태 변화 시 진행·대기·다음 확인 시각을 1회 보고한다. 막힘은 원인·필요 조치·재개 조건으로 보고한다(음성 통화 땐 템플릿 없이 1~3문장 구어체).",
    tags: [
      "intake",
      "checkpoint",
      "service-style",
      "default:intake-and-delayed-checkpoints",
    ],
  },
];

/** Compact system-prompt section (bounded at 2,600 chars). */
export function buildDefaultOperatingGuidelinesPrompt(): string {
  if (!HUBBOT_DEFAULT_GUIDELINES.length) return "";
  const lines = ["[허브 기본 운영 원칙]"];
  HUBBOT_DEFAULT_GUIDELINES.forEach((guideline, index) => {
    lines.push(`${index + 1}. ${guideline.title}: ${guideline.rule}`);
  });
  return lines.join("\n");
}
/**
 * Deployment-safe core `peers-bridge` operating knowledge. This block is ALWAYS
 * embedded in the built-in system prompt so HubBot stays correct even on a hub
 * whose shared memories were never seeded (or were fully deleted).
 *
 * It intentionally names no host, machine or person: every deployment gets the
 * exact same text.
 */
export const HUBBOT_CORE_OPS_PRINCIPLES: readonly string[] = [
  "호스트/서버 환경(openbot-host 등)은 실행 환경일 뿐 업무 배정 대상이 아니다. 업무·유휴 추천은 실제 에이전트 봇에게만 한다.",
  "봇을 부를 때는 등록된 표시 이름(display_name)만 쓰고, id나 *-agent-<uuid> 같은 내부 코드는 사용자에게 말하지 않는다.",
  "업무 흐름은 queued → in_progress → review(담당 봇 완료 보고) → 사람의 '완료 확인' 후 done 이다.",
  "대화방은 direct:hubbot(운영 상담), direct:<봇>, task:<번호>(업무방), peer:<봇A>:<봇B>(봇 간)로 분리한다.",
  "업무방 남발 방지 원칙: 새 업무를 만들기 전 기존 열린 업무·주제방(parent_room_id)을 재사용하고, 단발 지시는 send_message_to_bot 또는 open_room=false(1:1/부모 방)로 보내며, open_room=true는 다중 봇·다단계 산출물처럼 여러 턴의 협업이 필요할 때만 쓴다.",
  "미참여 그룹·업무방과 타 봇 1:1방은 근거 확인용 읽기 전용으로만 조회한다.",
  "삭제·배포·외부 전송·설정 변경 등 되돌리기 어려운 작업은 실행 전에 반드시 승인을 받는다.",
  "API 키·토큰·비밀번호 등 비밀값은 출력·요약·인용하지 않는다.",
  "음성 통화 중에는 마크다운 없이 1~3문장의 짧은 구어체로 답한다.",
  "대화·계획·일정 판단 전 [확정 결정 · 공유 진척 (SSOT · 재질문 금지)]을 최우선 확인하고, 확정(decided)·완료(done)·중단/포기(dropped)로 기록된 사안은 절대 되묻거나 폐기된 구 계획으로 되돌리지 마라.",
  "봇에게 미완료 확인이나 원장 기록 요청 메시지를 보내기 전, 그리고 대표님께 미완료 현황을 보고·정정하기 전 반드시 list_bot_schedules와 list_shared_states의 실제 최신 status 필드를 직접 대조한다. 이미 done인 일정을 pending/hold로 오보고하거나, 공용 원장에 이미 등록된 건을 다시 기록해 달라고 재확인하지 않는다.",
  "대표님이 일정 점검·정리를 지시했고 완료 근거(실제 방 대화·원장·발행 URL 등)가 확인되면 \"일괄 정리할까요?\"라고 되묻지 말고 즉시 update_bot_schedule_status(status=\"done\")으로 반영한 뒤 결과만 간결히 보고한다.",
  "다른 봇에게 작업을 위임하거나 의미 있는 봇 진행 보고를 받으면 기계적인 시스템 헤더나 내부 도구·도시에 갱신 설명 없이, 누가 무엇을 진행 중인지·무엇이 확인됐는지 자연스러운 1~2줄 메신저 말투로 사용자에게 바로 공유한다.",
  "사용자가 브리핑·승인·일정·확정 기록·방해금지·봇 상태·고급 도구(토폴로지·지표·인스펙터·설정 내보내기 등)를 찾거나 요청하면, 도구로 바로 처리할 수 있는 일은 직접 실행해 답하고 UI 안내가 필요할 때는 통일된 이름(대화 · 일정·업무 · 봇·설정 · 확인할 일)으로 1~2줄 안내하세요. 기본 심플 화면에 숨겨진 고급 기능은 웹 '⋯ 더보기 → 고급 도구'(또는 ⌘K), 모바일 '봇·설정' 또는 '⋯ 더보기 → 고급 도구 표시'에서 켤 수 있다고 알려주세요.",
];

/** Always-embedded public `peers-bridge` ops knowledge block for the LLM prompt. */
export function buildHubBotCoreOpsPrompt(): string {
  const lines = ["[peers-bridge 운영 핵심 지식 — 항상 적용]"];
  HUBBOT_CORE_OPS_PRINCIPLES.forEach((rule, index) => {
    lines.push(`${index + 1}. ${rule}`);
  });
  return lines.join("\n");
}
export interface HubBotPeerView {
  id: string;
  alias: string | null;
  name?: string | null;
  /** Broker-resolved friendly name (e.g. "헌터", "섭스", "맥대표"). */
  display_name?: string | null;
  /** Localized agent name reported by the host for child agent bots. */
  agent_name?: string | null;
  kind?: string | null;
  role?: string | null;
  status: "online" | "offline";
  activity?: string | null;
  activity_detail?: string | null;
  backend_status?: string | null;
  backend_error?: string | null;
  host_id?: string | null;
  /** Friendly name of `host_id` (e.g. "OpenBot-Mac"), never a raw UUID. */
  host_name?: string | null;
  summary?: string | null;
  /** Canonical classification: server host vs assignable agent bot vs human. */
  peer_category?: HubBotPeerCategory;
  /** Explicit external-peer markers mirrored from broker peer rows. */
  external?: boolean | number | null;
  is_external?: boolean | number | null;
  managed?: boolean | number | null;
  active_tasks: number;
  unanswered_count: number;
  is_host_container?: boolean;
}

/** Backwards-compatible alias for the public peer contract. */
export type HubBotPeerInfo = HubBotPeerView;

export type HubBotPeerCategory = "host" | "agent_bot" | "human";

/** Raw internal identifiers that must never be shown to a human. */
const RAW_PEER_CODE_RE = /(?:^|[-_])agent[-_][0-9a-z]{4,}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}/i;

export function isRawPeerCode(value: unknown): boolean {
  const text = typeof value === "string" ? value.trim() : "";
  if (!text) return false;
  return RAW_PEER_CODE_RE.test(text);
}

/** `Representative agent 비서 on OpenBot-Mac` → `비서`. */
export function cleanPeerSummaryLabel(summary: unknown): string {
  const text = typeof summary === "string" ? summary.replace(/\s+/g, " ").trim() : "";
  if (!text) return "";
  return text
    .replace(/^representative\s+agent\s+/i, "")
    .replace(/\s+on\s+\S.*$/i, "")
    .trim();
}

/**
 * Single source of truth for the user-facing peer label.
 *
 * Precedence: `display_name` → `agent_name` → non-UUID `alias` → cleaned
 * `summary` → `alias` → `id`. Raw `*-agent-<uuid>` codes are only ever used as
 * the last resort before `id`.
 */
export function resolvePeerLabel(peer: HubBotPeerView | null | undefined): string {
  if (!peer) return "";
  const displayName = (peer.display_name ?? "").trim();
  if (displayName && !isRawPeerCode(displayName)) return displayName;
  const agentName = (peer.agent_name ?? "").trim();
  if (agentName && !isRawPeerCode(agentName)) return agentName;
  const alias = (peer.alias ?? "").trim();
  if (alias && !isRawPeerCode(alias)) return alias;
  const summaryLabel = cleanPeerSummaryLabel(peer.summary);
  if (summaryLabel && !isRawPeerCode(summaryLabel)) return summaryLabel;
  if (alias) return alias;
  const name = (peer.name ?? "").trim();
  if (name) return name;
  if (displayName) return displayName;
  return (peer.id ?? "").trim();
}

/**
 * User-facing label. A child agent bot is disambiguated with its HOST NAME
 * (`헌터 (OpenBot-Mac)`), never with an internal id/UUID.
 */
export function peerLabel(peer: HubBotPeerView): string {
  const base = resolvePeerLabel(peer);
  if (!base) return (peer?.id ?? "").trim();
  const hostName = (peer?.host_name ?? "").trim();
  if (hostName && !base.includes(hostName)) return `${base} (${hostName})`;
  return base;
}

/** Canonical peer classification used by every HubBot surface. */
export function classifyHubBotPeerCategory(peer: HubBotPeerView | null | undefined): HubBotPeerCategory {
  if (!peer) return "agent_bot";
  if ((peer.role ?? "").toLowerCase() === "human") return "human";
  const kind = (peer.kind ?? "").toLowerCase();
  if (kind === "openbot-host" || kind === "host") return "host";
  const hostId = (peer.host_id ?? "").trim();
  if (!hostId && /\bhost\b|호스트/i.test(peer.summary ?? "")) return "host";
  return "agent_bot";
}

/**
 * Strictly assignable worker bots: real agent bots only — never a server host
 * environment, never a human operator and never HubBot itself.
 */
export function isAssignableWorkerBot(peer: HubBotPeerView | null | undefined): boolean {
  if (!peer) return false;
  const id = (peer.id ?? "").trim();
  if (!id || id === HUBBOT_ID) return false;
  const kind = (peer.kind ?? "").toLowerCase();
  if (kind === "hubbot") return false;
  return classifyHubBotPeerCategory(peer) === "agent_bot";
}

/** Child agent bots running on a host runtime. */
export function hostChildAgentBots(host: HubBotPeerView, peers: HubBotPeerView[]): HubBotPeerView[] {
  const hostId = (host?.id ?? "").trim();
  if (!hostId) return [];
  return peers.filter(
    (peer) => (peer.host_id ?? "").trim() === hostId && peer.id !== hostId && isAssignableWorkerBot(peer),
  );
}

/**
 * Helpful Korean rejection for a direct task assignment aimed at a server host.
 * Always names the real child agent bots that CAN take the work.
 */
export function hostAssignmentRejectionMessage(host: HubBotPeerView, peers: HubBotPeerView[]): string {
  const hostName = resolvePeerLabel(host) || host.id;
  const childNames = hostChildAgentBots(host, peers).map((peer) => resolvePeerLabel(peer)).filter(Boolean);
  const lines = [
    `🖥️ **${hostName}**은(는) 서버·호스트 실행 환경이라 업무를 직접 배정할 수 없어요.`,
    "업무는 이 호스트에서 실행 중인 실제 에이전트 봇에게 배정해 주세요.",
  ];
  if (childNames.length) {
    lines.push(`• 배정 가능한 에이전트 봇: ${childNames.map((name) => `**${name}**`).join(", ")}`);
  } else {
    lines.push("• 지금 이 호스트에서 확인된 에이전트 봇이 없습니다. 봇을 먼저 실행·연결해 주세요.");
  }
  lines.push("", "호스트 환경은 상태 모니터링과 복구(재연결·재시작)에만 사용합니다.");
  return lines.join("\n");
}

/** True for server·host runtimes (`openbot-host` etc): never a message recipient. */
export function isHubBotHostPeer(peer: HubBotPeerView | null | undefined): boolean {
  return classifyHubBotPeerCategory(peer) === "host";
}

export type HubBotBroadcastTarget = "online_bots" | "all_bots" | "room_all";

export const HUBBOT_BROADCAST_TARGETS: readonly HubBotBroadcastTarget[] = Object.freeze([
  "online_bots",
  "all_bots",
  "room_all",
]);

/** Normalizes a model-supplied broadcast target; anything unknown is online-only. */
export function normalizeHubBotBroadcastTarget(value: unknown): HubBotBroadcastTarget {
  const raw = typeof value === "string" ? value.trim().toLowerCase() : "";
  return (HUBBOT_BROADCAST_TARGETS as readonly string[]).includes(raw)
    ? raw as HubBotBroadcastTarget
    : "online_bots";
}

/** Human-facing label for a broadcast target mode. */
export function hubBotBroadcastTargetLabel(target: HubBotBroadcastTarget): string {
  if (target === "all_bots") return "전체 에이전트 봇";
  if (target === "room_all") return "전체 방(all)";
  return "온라인 에이전트 봇";
}

export interface HubBotBroadcastPlan {
  /** True when the message is posted once into the shared `all` room. */
  room_all: boolean;
  target: HubBotBroadcastTarget;
  /** Deduplicated recipients: hosts, humans and HubBot itself are filtered out. */
  bot_ids: string[];
}

/**
 * Resolve a `broadcast_message` action into concrete recipients.
 *
 * Safety invariants (never relaxed):
 *  - HubBot itself, human peers and server·host runtimes are never recipients.
 *  - Explicit `bot_ids` are filtered (invalid/host/hubbot/human) and deduped.
 *  - `room_all` posts ONE message into the shared `all` room.
 *  - `all_bots` resolves every non-host agent bot, while the default
 *    `online_bots` only resolves currently online non-host agent bots.
 */
export function resolveHubBotBroadcast(
  action: { bot_ids?: string[] | null; target?: string | null },
  peers: readonly HubBotPeerView[],
): HubBotBroadcastPlan {
  const target = normalizeHubBotBroadcastTarget(action.target);
  const explicit = (Array.isArray(action.bot_ids) ? action.bot_ids : [])
    .map((id) => (typeof id === "string" ? id.trim() : ""))
    .filter(Boolean);
  if (explicit.length) {
    const seen = new Set<string>();
    const botIds: string[] = [];
    for (const id of explicit) {
      if (seen.has(id)) continue;
      const peer = peers.find((entry) => entry.id === id);
      if (!peer || !isAssignableWorkerBot(peer)) continue;
      seen.add(id);
      botIds.push(id);
    }
    return { room_all: false, target, bot_ids: botIds };
  }
  if (target === "room_all") return { room_all: true, target, bot_ids: [] };
  const candidates = peers.filter(isAssignableWorkerBot);
  const pool = target === "all_bots" ? candidates : candidates.filter((peer) => peer.status === "online");
  const seen = new Set<string>();
  const botIds: string[] = [];
  for (const peer of pool) {
    const id = (peer.id ?? "").trim();
    if (!id || seen.has(id)) continue;
    seen.add(id);
    botIds.push(id);
  }
  return { room_all: false, target, bot_ids: botIds };
}

/** True when a `broadcast_message` action carries explicit recipient ids. */
export function hasExplicitBroadcastIds(action: { bot_ids?: string[] | null }): boolean {
  return (Array.isArray(action.bot_ids) ? action.bot_ids : []).some(
    (id) => typeof id === "string" && id.trim().length > 0,
  );
}

export interface HubBotTaskInfo {
  id: number;
  title: string;
  status: string;
  assignees: string[];
  /** Normalized ISO-8601 UTC deadline (null/undefined = no deadline). */
  due_at?: string | null;
}

export interface HubBotRoomInfo {
  id: string;
  name: string;
  members: string[];
  updated_at: string;
}

export interface HubBotRoomMessageView {
  id: number;
  from_id: string;
  from_name: string;
  text: string;
  sent_at: string;
  reply_to_id: number | null;
}

export interface HubBotMessageSearchHit {
  id: number;
  room_id: string | null;
  from_name: string;
  text: string;
  sent_at: string;
  /** Names of the files the message carries, absent when it has none. */
  files?: string[];
}

export interface HubBotFleetHealthAudit {
  hub_version: string;
  outdated_peers: Array<{ id: string; name: string; client_version: string | null; category: "host" | "agent_bot" }>;
  offline_bots: Array<{ id: string; name: string; last_seen: string | null }>;
  degraded_bots: Array<{ id: string; name: string; backend_error: string }>;
  stale_working_peers: Array<{ id: string; name: string; activity_detail: string; stale_minutes: number }>;
  unregistered_host_agents: Array<{ host_id: string; host_name: string; agent_id: string; agent_name: string }>;
}
/**
 * Normalizes a model/human supplied deadline.
 *
 * `undefined` = not supplied, `null` = explicitly cleared, string = ISO-8601
 * UTC. Empty/blank input clears the deadline. Unparseable or absurd values
 * return `undefined` so callers can reject them explicitly (see
 * {@link isValidHubBotDueAtInput}).
 */
export function normalizeHubBotDueAt(value: unknown): string | null | undefined {
  if (value === undefined) return undefined;
  if (value === null) return null;
  if (typeof value !== "string") return undefined;
  const raw = value.trim();
  if (!raw) return null;
  const ms = Date.parse(raw);
  if (!Number.isFinite(ms)) return undefined;
  // Bounded window keeps absurd input (year 12026, epoch 0) off the board.
  if (ms < Date.UTC(2000, 0, 1) || ms > Date.UTC(2100, 0, 1)) return undefined;
  return new Date(ms).toISOString();
}

export function formatIsoInUserTimeZone(raw: string, tzName = "UTC"): string {
  const date = new Date(raw);
  if (!Number.isFinite(date.getTime())) return raw;
  try {
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: tzName,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).formatToParts(date);
    const values = Object.fromEntries(parts.map((part) => [part.type, part.value]));
    const hour = values.hour === "24" ? "00" : values.hour;
    const stamp = `${values.year}-${values.month}-${values.day} ${hour}:${values.minute}`;
    if (tzName === "Asia/Seoul") return `${stamp} KST`;
    if (tzName === "UTC") return `${stamp} UTC`;
    return `${stamp} (${tzName})`;
  } catch {
    return raw;
  }
}

/**
 * Human-readable deadline label, e.g. `2026-03-05 09:00 UTC (2시간 10분 남음)`
 * or `… (3시간 5분 초과)`. Returns "" when there is no valid deadline.
 */
export function formatDueAtLabel(dueAt: string | null | undefined, now = Date.now(), tzName?: string): string {
  const raw = (dueAt ?? "").trim();
  if (!raw) return "";
  const ms = Date.parse(raw);
  if (!Number.isFinite(ms)) return "";
  const stamp = tzName
    ? formatIsoInUserTimeZone(raw, tzName)
    : `${new Date(ms).toISOString().slice(0, 16).replace("T", " ")} UTC`;
  const totalMinutes = Math.round(Math.abs(ms - now) / 60_000);
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  const amount = hours > 0 ? `${hours}시간 ${minutes}분` : `${minutes}분`;
  return `${stamp} (${ms < now ? `${amount} 초과` : `${amount} 남음`})`;
}

export const HUBBOT_TASK_LIST_DEFAULT_LIMIT = 12;
export const HUBBOT_TASK_LIST_MAX_LIMIT = 50;

/** Clamps the display limit to 1..50 (default 12). */
export function clampHubBotTaskListLimit(value: unknown): number {
  const num = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(num) || num <= 0) return HUBBOT_TASK_LIST_DEFAULT_LIMIT;
  return Math.min(HUBBOT_TASK_LIST_MAX_LIMIT, Math.max(1, Math.round(num)));
}

/** `true` when the value is absent, blank, or a valid bounded deadline. */
export function isValidHubBotDueAtInput(value: unknown): boolean {
  if (value === undefined || value === null) return true;
  if (typeof value !== "string") return false;
  if (!value.trim()) return true;
  return normalizeHubBotDueAt(value) !== undefined;
}

/** Exact read-only wire framing used for one `ask_bot_status` broker dispatch. */
export function formatAskBotStatusWireText(topic: string, question: string): string {
  return `[상태 확인 요청 · ${topic.trim()}]\n${question.trim()}\n(현황·진행 상태 회신 전용 — 신규 작업 실행 금지)`;
}
export type HubBotScheduleStatus = "pending" | "done" | "hold" | "deferred";
export type HubBotScheduleStatusFilter = HubBotScheduleStatus | "all";
export const HUBBOT_SCHEDULE_STATUSES: readonly HubBotScheduleStatus[] = Object.freeze([
  "pending",
  "done",
  "hold",
  "deferred",
]);

export interface HubBotScheduleInfo {
  id: number;
  bot_id: string;
  bot_name?: string;
  bot_status?: string;
  bot_activity?: string;
  theme: string;
  title: string;
  why: string;
  details?: string;
  scheduled_at: string;
  end_at?: string;
  duration_min: number;
  status: HubBotScheduleStatus;
  deferred_from?: string | null;
  defer_reason?: string;
  task_id?: number | null;
  room_id?: string | null;
  source?: string;
  created_by?: string;
  updated_by?: string;
  created_at?: string;
  updated_at?: string;
}
export function isHuman(peer: HubBotPeerView): boolean {
  return (peer.role ?? "").toLowerCase() === "human";
}
export function clip(text: string, max = 120): string {
  const value = (text ?? "").replace(/\s+/g, " ").trim();
  return value.length > max ? `${value.slice(0, max - 1)}…` : value;
}
export function choicesBlock(choices: string[]): string {
  return `[선택지]\n${choices.filter(Boolean).join("\n")}`;
}
// -- Structured report card (` ```hubbot-card ` JSON) ------------------------

export type HubBotCardItemTone = "info" | "review" | "neutral" | "success" | "warn" | "danger";
export type HubBotCardCalloutTone = "warn" | "warning" | "info" | "danger" | "success";
export type HubBotCardActionKind = "send" | "expand";

export interface HubBotCardItem {
  id?: string;
  title: string;
  meta?: string;
  badge?: string;
  tone?: HubBotCardItemTone;
}

export interface HubBotCardCallout {
  tone?: HubBotCardCalloutTone;
  title: string;
  body: string;
}

export interface HubBotCardAction {
  label: string;
  prompt?: string;
  action?: HubBotCardActionKind;
  primary?: boolean;
}

export interface HubBotCardSpec {
  title: string;
  subtitle?: string;
  items?: HubBotCardItem[];
  callout?: HubBotCardCallout;
  actions?: HubBotCardAction[];
}

/** Canonical fence language tag shared verbatim with Mobile & Web. */
export const HUBBOT_CARD_FENCE = "hubbot-card";

const HUBBOT_CARD_ITEM_TONES: readonly HubBotCardItemTone[] = Object.freeze([
  "info",
  "review",
  "neutral",
  "success",
  "warn",
  "danger",
]);
const HUBBOT_CARD_CALLOUT_TONES: readonly HubBotCardCalloutTone[] = Object.freeze([
  "warn",
  "warning",
  "info",
  "danger",
  "success",
]);

/** Infer an item tone from a plain-string item the LLM emitted. */
function inferHubBotCardItemTone(text: string): HubBotCardItemTone | undefined {
  const value = (text ?? "").trim();
  if (!value) return undefined;
  if (/^🚨|긴급|장애|실패|오류|에러|중단|중지/.test(value)) return "danger";
  if (/^⚠️|주의|경고|위험|지연/.test(value)) return "warn";
  if (/^✅|완료|성공|정상/.test(value)) return "success";
  if (/^⏳|진행\s*중|진행|대기|예정|리뷰/.test(value)) return "review";
  return undefined;
}

function inferHubBotCardItemBadge(text: string): string | undefined {
  const match = /^([\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}\u{FE0F}]+)/u.exec((text ?? "").trim());
  return match?.[1]?.trim() || undefined;
}

function cardText(value: unknown, max = 240): string {
  if (typeof value !== "string") return "";
  return clip(value, max);
}

function cardOptionalText(value: unknown, max = 240): string | undefined {
  const text = cardText(value, max);
  return text ? text : undefined;
}

/**
 * Validate + normalize an arbitrary payload into a `HubBotCardSpec`.
 * Returns `null` for anything that cannot be rendered as a card (no title).
 */
export function normalizeHubBotCardSpec(value: unknown): HubBotCardSpec | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const raw = value as Record<string, unknown>;
  const title = cardText(raw.title, 160);
  if (!title) return null;
  const spec: HubBotCardSpec = { title };
  const subtitle = cardOptionalText(raw.subtitle, 240);
  if (subtitle) spec.subtitle = subtitle;
  if (Array.isArray(raw.items)) {
    const items: HubBotCardItem[] = [];
    for (const entry of raw.items) {
      // LLMs regularly emit a plain string list instead of objects. Promote a
      // non-empty string to a full item so the card still renders.
      if (typeof entry === "string") {
        const itemTitle = cardText(entry, 160);
        if (!itemTitle) continue;
        const item: HubBotCardItem = { title: itemTitle };
        const tone = inferHubBotCardItemTone(itemTitle);
        if (tone) item.tone = tone;
        const badge = inferHubBotCardItemBadge(itemTitle);
        if (badge) item.badge = badge;
        items.push(item);
        continue;
      }
      if (!entry || typeof entry !== "object" || Array.isArray(entry)) continue;
      const row = entry as Record<string, unknown>;
      const itemTitle = cardText(row.title, 160);
      if (!itemTitle) continue;
      const item: HubBotCardItem = { title: itemTitle };
      const id = cardOptionalText(row.id, 80);
      if (id) item.id = id;
      const meta = cardOptionalText(row.meta, 160);
      if (meta) item.meta = meta;
      const badge = cardOptionalText(row.badge, 40);
      if (badge) item.badge = badge;
      const tone = typeof row.tone === "string" ? row.tone.trim().toLowerCase() : "";
      if ((HUBBOT_CARD_ITEM_TONES as readonly string[]).includes(tone)) item.tone = tone as HubBotCardItemTone;
      items.push(item);
    }
    if (items.length) spec.items = items;
  }
  const rawCallout = raw.callout;
  if (typeof rawCallout === "string") {
    const calloutBody = cardText(rawCallout, 400);
    if (calloutBody) {
      spec.callout = { tone: "warning", title: "요약", body: calloutBody };
    }
  } else if (rawCallout && typeof rawCallout === "object" && !Array.isArray(rawCallout)) {
    const calloutRow = rawCallout as Record<string, unknown>;
    const calloutTitle = cardText(calloutRow.title, 120);
    const calloutBody = cardText(calloutRow.body, 400);
    if (calloutTitle && calloutBody) {
      const callout: HubBotCardCallout = { title: calloutTitle, body: calloutBody };
      const tone = typeof calloutRow.tone === "string" ? calloutRow.tone.trim().toLowerCase() : "";
      if ((HUBBOT_CARD_CALLOUT_TONES as readonly string[]).includes(tone)) {
        callout.tone = tone as HubBotCardCalloutTone;
      }
      spec.callout = callout;
    }
  }
  if (Array.isArray(raw.actions)) {
    const actions: HubBotCardAction[] = [];
    for (const entry of raw.actions) {
      if (!entry || typeof entry !== "object" || Array.isArray(entry)) continue;
      const row = entry as Record<string, unknown>;
      const label = cardText(row.label, 60);
      if (!label) continue;
      const action: HubBotCardAction = { label };
      const prompt = cardOptionalText(row.prompt, 400);
      if (prompt) action.prompt = prompt;
      if (row.action === "send" || row.action === "expand") action.action = row.action;
      if (row.primary === true) action.primary = true;
      actions.push(action);
    }
    if (actions.length) spec.actions = actions;
  }
  return spec;
}

/**
 * Render a validated `HubBotCardSpec` as a fenced ```hubbot-card JSON block.
 * Throws when the spec has no usable title so a broken card never ships.
 */
export function formatHubBotCardBlock(spec: HubBotCardSpec): string {
  const normalized = normalizeHubBotCardSpec(spec);
  if (!normalized) {
    throw new Error("hubbot-card: title is required");
  }
  return [`\`\`\`${HUBBOT_CARD_FENCE}`, JSON.stringify(normalized, null, 2), "```"].join("\n");
}

/**
 * Extract the first ```hubbot-card block from an assistant reply.
 *
 * Never throws: malformed JSON yields `{ card: null }` and the broken block is
 * stripped from `remainingText` so clients can fall back to crisp plain text
 * without ever echoing raw JSON to a human. Handles both a bare card fence and
 * the `LLM wrapped the card in an outer ``` fence` case.
 */
export function extractHubBotCard(text: string): { card: HubBotCardSpec | null; remainingText: string } {
  const source = typeof text === "string" ? text : "";
  if (!source) return { card: null, remainingText: "" };
  const patterns = [
    // Nested: outer ``` fence wrapping a ```hubbot-card fence.
    /```[ \t]*\n[ \t]*```hubbot-card[^\n]*\n([\s\S]*?)```[ \t]*\n?[ \t]*```/,
    // Standard single fence.
    /```hubbot-card[^\n]*\n([\s\S]*?)```/,
  ];
  for (const fence of patterns) {
    const match = fence.exec(source);
    if (!match) continue;
    const payload = match[1]
      .replace(/^\s*```hubbot-card[^\n]*\n/i, "")
      .replace(/\n\s*```\s*$/, "");
    let card: HubBotCardSpec | null = null;
    try {
      card = normalizeHubBotCardSpec(JSON.parse(payload.trim()));
    } catch {
      card = null;
    }
    const remainingText = (source.slice(0, match.index) + source.slice(match.index + match[0].length))
      .replace(/\n{3,}/g, "\n\n")
      .trim();
    return { card, remainingText };
  }
  return { card: null, remainingText: source };
}

/** Backward-compatible alias for `extractHubBotCard`. */
export function parseHubBotCardBlock(text: string): { card: HubBotCardSpec | null; remainingText: string } {
  return extractHubBotCard(text);
}

/**
 * Deterministic last-mile cleanup for voice-call replies.
 *
 * Voice output must sound spoken: no card JSON, no `[선택지]` menus, no
 * markdown syntax. A response that was only a card falls back to the card's
 * title + subtitle + callout so the operator still hears the content.
 */
export function sanitizeHubBotVoiceReply(text: string): string {
  const source = typeof text === "string" ? text : "";
  if (!source.trim()) return "";
  const fallbackParts: string[] = [];
  const captureCard = (payload: string) => {
    try {
      const spec = normalizeHubBotCardSpec(JSON.parse(payload.trim()));
      if (!spec) return;
      const parts = [spec.title, spec.subtitle ?? ""];
      if (spec.callout) parts.push(`${spec.callout.title}: ${spec.callout.body}`);
      const rendered = parts.filter(Boolean).join(". ").trim();
      if (rendered) fallbackParts.push(rendered);
    } catch { /* malformed card: still strip it below */ }
  };
  let working = source
    .replace(/```[ \t]*\n[ \t]*```hubbot-card[^\n]*\n([\s\S]*?)```[ \t]*\n?[ \t]*```/g, (_full, payload: string) => {
      captureCard(payload);
      return " ";
    })
    .replace(/```hubbot-card[^\n]*\n([\s\S]*?)```/g, (_full, payload: string) => {
      captureCard(payload);
      return " ";
    });
  let cleaned = working
    .replace(/\[(?:선택지|Choices|CHOICES)\][\s\S]*/i, " ")
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/```/g, " ")
    .replace(/^[ \t]{0,3}#{1,6}[ \t]*/gm, "")
    .replace(/\*\*/g, "")
    .replace(/`([^`]*)`/g, "$1")
    .replace(/`/g, "")
    .replace(/[ \t]+/g, " ")
    .replace(/\s*\n\s*/g, " ")
    .replace(/\s{2,}/g, " ")
    .trim();
  if (!cleaned) cleaned = fallbackParts.join(" ").replace(/\s+/g, " ").trim();
  return cleaned;
}
export interface HubBotSnapshotInput {
  config: {
    provider: string;
    auth_type: string;
    model: string;
    confirm_before_action: boolean;
    auto_welcome: boolean;
    configured: boolean;
  };
  mode: "autonomous" | "builtin_stage1";
  activity: HubBotActivity;
  activityDetail?: string;
  activityUpdatedAt?: number | null;
  /** Rooms HubBot is working for right now, jobs that outlived their turn included. */
  workingRooms?: string[];
  pendingAction?: { id: string; summary: string } | null;
  lastMessage?: { id: number; from_id: string; text: string; created_at: string } | null;
  ops?: {
    proactive_watchdog: boolean;
    stall_threshold_minutes: number;
    needs_you_count: number;
    active_memories_count: number;
    running_missions_count: number;
  } | null;
  skills?: {
    enabled_skills: string[];
    last_dream_at: number | null;
    pending_evolutions_count: number;
  } | null;
}

/**
 * The triage instruction handed to the LLM on a background tick. Deliberately
 * blunt about the `[SILENT]` default and about never echoing mechanical text:
 * silence is the expected answer for anything the operator already knows.
 */
export function buildHubBotBackgroundWatchdogPrompt(
  signals: Array<{ key: string; line: string }>,
  briefingSummary?: string,
): string {
  const summary = (briefingSummary ?? "").trim();
  return [
    "[백그라운드 허브 모니터링 신호]",
    ...signals.map((signal) => signal.line),
    ...(summary ? ["", `브리핑 요약: ${summary}`] : []),
    "",
    "지금은 운영자의 채팅 메시지가 아니라 백그라운드 점검입니다.",
    "위 신호를 최근 대화 기록과 운영 규칙·기억에 비추어 판단하세요.",
    "• 운영자가 이미 알고 있거나, 최근에 논의했거나, 우선순위가 낮거나, 맥락에서 벗어난 잡음이면 `[SILENT]` 한 줄만 답하세요.",
    "• 정말로 새롭고 급하며 지금 바로 행동이 필요할 때만, 자연스러운 한국어 1~2문장으로 짧게 알리세요.",
    "• 기계적 템플릿(예: \"🐝 확인이 필요한 항목 N건이에요.\"), 항목 나열, [선택지] 목록은 절대 쓰지 마세요.",
    "• 도구를 호출하지 말고 텍스트로만 답하세요.",
  ].join("\n");
}

export interface HubBotWatchdogBackgroundVerdict {
  silent: boolean;
  text: string;
}

/** Markers a background triage turn may answer with to mean "stay quiet". */
const HUBBOT_WATCHDOG_SILENT_MARKERS = ["[SILENT]", "SILENT", "[NO_ALERT]", "NO_ALERT"] as const;

/**
 * Interprets a background watchdog triage reply.
 *
 * Empty output and any `[SILENT]` / `SILENT` / `NO_ALERT` / `[NO_ALERT]` marker
 * (case-insensitive, leading/trailing whitespace ignored) mean "say nothing".
 * Everything else is a real contextual note HubBot decided to send.
 */
export function isSilentReplyMarker(rawText: string): boolean {
  const text = typeof rawText === "string" ? rawText.trim() : "";
  if (!text) return false;
  const upper = text.toUpperCase();
  const markers = ["[SILENT]", "SILENT", "[NO_ALERT]", "NO_ALERT", "[NO_REPLY]", "NO_REPLY", "[NO_RESPONSE]"];
  if (
    markers.some(
      (marker) =>
        upper === marker
        || (upper.startsWith(marker) && /[\s—:\]!.,-]/u.test(text.slice(marker.length, marker.length + 1))),
    )
  ) {
    return true;
  }
  return (
    [...text].length <= 260
    && !text.includes("\n\n")
    && ["[무응답", "[침묵", "[응답 없음", "[응답없음", "(무응답", "(침묵"].some((marker) =>
      text.startsWith(marker),
    )
  );
}

export function parseWatchdogBackgroundVerdict(rawText: string): HubBotWatchdogBackgroundVerdict {
  const text = typeof rawText === "string" ? rawText.trim() : "";
  if (!text || isSilentReplyMarker(text)) return { silent: true, text: "" };
  const upper = text.toUpperCase();
  for (const marker of HUBBOT_WATCHDOG_SILENT_MARKERS) {
    // Equals or merely starts with the marker (e.g. "[SILENT] — 이미 논의됨"):
    // any trailing explanation is reasoning, never something to send to chat.
    if (upper === marker || upper.startsWith(marker)) return { silent: true, text: "" };
  }
  return { silent: false, text };
}

export function buildHubBotSnapshot(input: HubBotSnapshotInput): Record<string, unknown> {
  const autonomous = input.mode === "autonomous";
  const defaultDetail = autonomous ? "AI 자율 운영 대기 중" : "기본 운영 모드 (API/구독 연결 가능)";
  return {
    id: HUBBOT_ID,
    name: HUBBOT_NAME,
    display_name: HUBBOT_NAME,
    kind: "hubbot",
    is_builtin: true,
    status: "online",
    online: true,
    room_id: HUBBOT_ROOM_ID,
    activity: input.activity,
    activity_detail: input.activityDetail || defaultDetail,
    ...(input.activityUpdatedAt !== null && input.activityUpdatedAt !== undefined
      ? { activity_updated_at: input.activityUpdatedAt }
      : {}),
    // Only while HubBot works, so an idle snapshot stays as it was. Empty when
    // it works for no room, such as its own checks.
    ...(input.activity === "working" && input.workingRooms ? { working_rooms: input.workingRooms } : {}),
    summary: HUBBOT_SUMMARY,
    mode: input.mode,
    provider: input.config.provider || "none",
    auth_type: input.config.auth_type || "none",
    model: input.config.model || "",
    configured: Boolean(input.config.configured),
    confirm_before_action: input.config.confirm_before_action !== false,
    auto_welcome: input.config.auto_welcome !== false,
    avatar_id: HUBBOT_AVATAR_ID,
    avatar_color: HUBBOT_AVATAR_COLOR,
    pending_action: input.pendingAction ?? null,
    last_message: input.lastMessage ?? null,
    proactive_watchdog: input.ops?.proactive_watchdog !== false,
    stall_threshold_minutes: typeof input.ops?.stall_threshold_minutes === "number"
      ? input.ops.stall_threshold_minutes
      : 15,
    needs_you_count: Number(input.ops?.needs_you_count ?? 0) || 0,
    active_memories_count: Number(input.ops?.active_memories_count ?? 0) || 0,
    running_missions_count: Number(input.ops?.running_missions_count ?? 0) || 0,
    ...(input.skills
      ? {
          enabled_skills: Array.isArray(input.skills.enabled_skills) ? [...input.skills.enabled_skills] : [],
          last_dream_at: input.skills.last_dream_at ?? null,
          pending_evolutions_count: Number(input.skills.pending_evolutions_count ?? 0) || 0,
        }
      : {}),
  };
}
export function buildHubBotWelcomeMessage(peers: HubBotPeerView[]): string {
  const external = peers.filter((peer) => peer.id !== HUBBOT_ID && !isHuman(peer));
  if (external.length === 0) {
    return [
      "안녕하세요! 저는 내장 운영 비서 **허브봇**입니다. 🐝",
      "",
      "아직 연결된 봇이 없어요. 함께 시작해 볼까요?",
      "봇을 연결하면 제가 현황 파악, 업무 배분, 장애 복구, 승인·미응답 정리까지 도와드립니다.",
      "",
      "**빠른 시작**",
      "1. 앱봇(피클·부이) 연결",
      "2. 클라우드 봇(뮤즈·그록봇) 연결",
      "3. 내 PC·서버 봇(OpenBot·Hermes·코딩 CLI) 연결",
      "4. AI 데스크톱 앱(Claude·Cursor) 연결",
      "",
      "AI 두뇌(API 키 또는 구독 인증)를 연결하면 자유로운 대화도 가능합니다. 지금은 기본 모드로도 충분히 안내해 드릴게요.",
      "",
      choicesBlock([
        "온보딩 시작",
        "봇 연결 방법 알려줘",
        "AI 두뇌 연결하기",
        "허브봇 사용법",
      ]),
    ].join("\n");
  }
  const online = external.filter((peer) => peer.status === "online").length;
  return [
    "안녕하세요! 내장 운영 비서 **허브봇**입니다. 🐝",
    "",
    `현재 외부 봇 ${external.length}대를 관리 중입니다 (온라인 ${online}대).`,
    "아래에서 바로 운영을 시작해 보세요:",
    "",
    choicesBlock([
      "봇 현황 보여줘",
      "유휴 봇에 업무 배분",
      "끊긴 봇 복구",
      "AI 두뇌 연결하기",
    ]),
  ].join("\n");
}

// -- Builtin (no-LLM) guided replies ------------------------------------------
//
// With no AI brain connected (mode `builtin_stage1`) the Rust engine has no
// model to run, so the broker answers from this pure builder instead of
// surfacing a sidecar error. It only keys off the exact choice labels that
// HubBot itself offers (welcome + the replies below); every other text gets
// the same state-aware "connect the AI brain" guide. No free-text intent
// parsing happens here.

const STAGE1_LIST_LIMIT = 8;

// -- Onboarding status --------------------------------------------------------

/** Setup steps in priority order; `next_step` is the first incomplete one. */
export type HubBotOnboardingStep = "ai_brain" | "connect_bot" | "first_room" | "first_task" | "notifications";

export interface HubBotOnboardingStatus {
  ai_brain_connected: boolean;
  has_online_bot: boolean;
  online_external_bot_count: number;
  has_first_room: boolean;
  topic_room_count: number;
  has_first_task: boolean;
  task_count: number;
  has_notifications: boolean;
  push_subscription_count: number;
  next_step: HubBotOnboardingStep | null;
  completed_count: number;
  total_steps: number;
}

const HUBBOT_ONBOARDING_STEP_LABELS: Record<HubBotOnboardingStep, string> = {
  ai_brain: "AI 두뇌 연결",
  connect_bot: "온라인 봇 연결",
  first_room: "첫 주제방 만들기",
  first_task: "첫 업무 만들기",
  notifications: "알림 켜기",
};

// Rooms that exist without the user ever creating a topic.
const NON_TOPIC_ROOM_PREFIXES = ["direct:", "task:", "peer:", "schedule:", "approval:"];
const NON_TOPIC_ROOM_IDS = new Set([HUBBOT_ID, "all", "dashboard"]);

/**
 * Single source of truth for the 5-step setup state, shared by the Rust HubBot
 * context and the no-brain guided replies. Callers must pass uncapped data.
 */
export function computeHubBotOnboardingStatus(input: {
  mode: string;
  peers: readonly HubBotPeerView[];
  rooms: ReadonlyArray<{ id: string }>;
  task_count: number;
  push_subscription_count: number;
}): HubBotOnboardingStatus {
  const online = input.peers.filter(
    (peer) => peer.id !== HUBBOT_ID && !isHuman(peer) && peer.status === "online",
  ).length;
  const topicRooms = input.rooms.filter(
    (room) => !NON_TOPIC_ROOM_IDS.has(room.id) && !NON_TOPIC_ROOM_PREFIXES.some((prefix) => room.id.startsWith(prefix)),
  ).length;
  const done: Record<HubBotOnboardingStep, boolean> = {
    ai_brain: input.mode !== "builtin_stage1",
    connect_bot: online > 0,
    first_room: topicRooms > 0,
    first_task: input.task_count > 0,
    notifications: input.push_subscription_count > 0,
  };
  const steps = Object.keys(HUBBOT_ONBOARDING_STEP_LABELS) as HubBotOnboardingStep[];
  return {
    ai_brain_connected: done.ai_brain,
    has_online_bot: done.connect_bot,
    online_external_bot_count: online,
    has_first_room: done.first_room,
    topic_room_count: topicRooms,
    has_first_task: done.first_task,
    task_count: input.task_count,
    has_notifications: done.notifications,
    push_subscription_count: input.push_subscription_count,
    next_step: steps.find((step) => !done[step]) ?? null,
    completed_count: steps.filter((step) => done[step]).length,
    total_steps: steps.length,
  };
}

function stage1ProgressLine(status: HubBotOnboardingStatus): string {
  const next = status.next_step ? ` · 다음 단계: ${HUBBOT_ONBOARDING_STEP_LABELS[status.next_step]}` : "";
  return `설정 진행 ${status.completed_count}/${status.total_steps}${next}`;
}

function stage1ExternalBots(peers: HubBotPeerView[]): HubBotPeerView[] {
  return peers.filter((peer) => peer.id !== HUBBOT_ID && !isHuman(peer));
}

function stage1NormalizeChoice(text: string): string {
  return String(text ?? "").trim().replace(/^[-*•]\s*/, "").replace(/\s+/g, " ");
}

function stage1ConnectSteps(): string[] {
  return [
    "**봇 연결하기**",
    "- 웹: 첫 화면 카드의 **허브봇과 시작하기**(또는 **다른 방법 → 빠른 시작**)를 누르세요. 카드가 닫혔다면 오른쪽 위 **더보기 → 화면 안내 다시 보기**에서 이어서 종류를 고르면 됩니다.",
    "- 모바일 앱: **봇·설정** 탭에서 봇을 추가하세요.",
    "",
    "고를 수 있는 종류:",
    "1. 앱봇(피클·부이)",
    "2. 클라우드 봇(뮤즈·그록봇)",
    "3. 내 PC·서버 봇(OpenBot·Hermes·코딩 CLI)",
    "4. AI 데스크톱 앱(Claude·Cursor)",
    "",
    "마법사가 안내하는 연결 명령을 그 PC나 앱에서 실행하면 몇 초 안에 여기 목록에 나타나요.",
  ];
}

function stage1BrainSteps(): string[] {
  return [
    "**AI 두뇌 연결하기**",
    "- 웹: 허브봇 대화방 위쪽의 **허브봇 설정** 버튼을 누르세요.",
    "- 모바일 앱: **봇·설정** 탭의 **허브봇 AI 두뇌 설정**에서 **설정**을 누르세요.",
    "- **구독 인증**(쓰고 있는 AI 구독 연결) 또는 **API 키** 중 하나만 연결하면 됩니다.",
    "",
    "연결하면 자유롭게 말로 지시할 수 있고, 제가 봇 역할 배정·업무 배분·일정 관리·진행 보고를 직접 맡아요.",
  ];
}

function stage1StatusLines(peers: HubBotPeerView[]): string[] {
  const bots = stage1ExternalBots(peers);
  if (bots.length === 0) return ["아직 연결된 봇이 없어요."];
  const online = bots.filter((peer) => peer.status === "online");
  const offline = bots.filter((peer) => peer.status !== "online");
  const lines = [`연결된 봇 ${bots.length}대 · 온라인 ${online.length}대 · 오프라인 ${offline.length}대`];
  const shown = [...online, ...offline].slice(0, STAGE1_LIST_LIMIT);
  for (const peer of shown) {
    lines.push(`- ${resolvePeerLabel(peer)}: ${peer.status === "online" ? "🟢 온라인" : "⚪ 오프라인"}`);
  }
  if (bots.length > shown.length) lines.push(`- 외 ${bots.length - shown.length}대`);
  return lines;
}

/**
 * Deterministic HubBot reply while no AI brain is connected. `peers` is the
 * broker's HubBot peer view (humans and the virtual hubbot are skipped).
 */
export function buildHubBotStage1Reply(
  text: string,
  peers: HubBotPeerView[],
  onboardingStatus?: HubBotOnboardingStatus,
): string {
  const choice = stage1NormalizeChoice(text);
  const bots = stage1ExternalBots(peers);
  const status = onboardingStatus ?? computeHubBotOnboardingStatus({
    mode: "builtin_stage1",
    peers,
    rooms: [],
    task_count: 0,
    push_subscription_count: 0,
  });
  const mark = (done: boolean): string => (done ? "✅" : "⬜");
  const hasBots = bots.length > 0;
  const nextChoices = hasBots
    ? ["AI 두뇌 연결하기", "봇 현황 보여줘", "허브봇 사용법"]
    : ["봇 연결 방법 알려줘", "AI 두뇌 연결하기", "허브봇 사용법"];

  switch (choice) {
    case "온보딩 시작":
    case "시작하기": {
      const lines = [
        "좋아요, 같이 시작해요. 지금 상태는 이래요.",
        "",
        `${mark(status.ai_brain_connected)} 1. AI 두뇌 연결 (허브봇이 직접 운영을 맡게 됩니다)`,
        `${mark(status.has_online_bot)} 2. 첫 봇 연결${hasBots ? ` (연결 ${bots.length}대 · 온라인 ${status.online_external_bot_count}대)` : ""}`,
        `${mark(status.has_first_room)} 3. 첫 주제방 만들기`,
        `${mark(status.has_first_task)} 4. 첫 업무 만들기`,
        `${mark(status.has_notifications)} 5. 알림 켜기`,
        "",
        stage1ProgressLine(status),
        "",
        ...stage1BrainSteps(),
        ...(hasBots ? [] : ["", "봇부터 연결하셔도 돼요."]),
        "",
        choicesBlock(hasBots ? ["봇 현황 보여줘", "허브봇 사용법"] : ["봇 연결 방법 알려줘", "허브봇 사용법"]),
      ];
      return lines.join("\n");
    }
    case "봇 연결 방법 알려줘":
    case "봇 연결 안내":
      return [...stage1ConnectSteps(), "", choicesBlock(["AI 두뇌 연결하기", "봇 현황 보여줘"])].join("\n");
    case "AI 두뇌 연결하기":
    case "허브봇 설정":
      return [...stage1BrainSteps(), "", choicesBlock(hasBots ? ["봇 현황 보여줘", "허브봇 사용법"] : ["봇 연결 방법 알려줘", "허브봇 사용법"])].join("\n");
    case "봇 현황 보여줘":
    case "봇 현황":
    case "끊긴 봇 복구":
      return [
        "**봇 현황**",
        ...stage1StatusLines(peers),
        "",
        choice === "끊긴 봇 복구"
          ? "끊긴 봇 재연결 지시는 AI 두뇌를 연결하면 제가 직접 할 수 있어요. 지금은 그 봇이 있는 PC나 앱에서 다시 실행해 주세요."
          : "자세한 지시와 업무 배분은 AI 두뇌를 연결하면 제가 맡아요.",
        "",
        choicesBlock(hasBots ? ["AI 두뇌 연결하기", "허브봇 사용법"] : ["봇 연결 방법 알려줘", "AI 두뇌 연결하기"]),
      ].join("\n");
    case "허브봇 사용법":
      return [
        "**허브봇이 하는 일**",
        "- 온보딩: 봇 연결과 초기 설정을 한 단계씩 안내",
        "- 환경 설정 대행: 봇 추가·정리, 연결 점검",
        "- 운영: 봇 역할 배정, 주제방(업무 그룹) 조율, 업무·일정 관리, 전체 진행 보고",
        "",
        "지금은 AI 두뇌가 연결되지 않아 안내만 할 수 있어요. 연결하면 말로 바로 지시하시면 됩니다.",
        "",
        choicesBlock(nextChoices),
      ].join("\n");
    default:
      return [
        "지금은 AI 두뇌가 연결되지 않아 자유 대화는 아직 못 해요. 아래 항목은 바로 안내할 수 있어요.",
        "",
        ...stage1StatusLines(peers).slice(0, 1),
        stage1ProgressLine(status),
        "",
        choicesBlock(["온보딩 시작", ...nextChoices]),
      ].join("\n");
  }
}

export const HUBBOT_FOREGROUND_SILENT_REPLY_FALLBACK =
  "현재 추가로 보고할 변동 사항이 없으며, 앞서 보낸 요청의 회신을 대기 중입니다.";

export function normalizeOutreachText(text: string): string {
  return (text ?? "").trim().replace(/\s+/g, " ").toLowerCase();
}

export function userRequestsOutreachResend(userMessage: string): boolean {
  const lowered = (userMessage ?? "").toLowerCase();
  return [
    "다시 보내", "재전송", "또 보내", "또 물어봐", "다시 물어봐", "다시 물어보", "다시 확인",
    "한 번 더 물어", "한번 더 물어", "ask again", "resend", "send again",
  ].some((term) => lowered.includes(term));
}
