//! HubBot COO tool schemas, policy-aware action parsing, previews, and broker execution.
//!
//! Safety policy is deliberately not reimplemented here. Target eligibility and
//! interaction/routine gates are delegated to `hubbot-policy-core`; this module
//! only supplies typed actions, input validation, peer classification, and the
//! broker transport needed to execute an already approved action.

use crate::broker_client::{BrokerClient, BrokerContext, BrokerError};
use crate::llm::LlmToolDef;
use chrono::{DateTime, Utc};
use hubbot_policy_core::{
    ACTION_APPROVAL, ACTION_PEER_INFRA, ACTION_READ, ACTION_ROOM_OR_ROUTINE, ACTION_SAFE_OUTREACH,
    ACTION_TASK_MUTATION, DECISION_ALLOW, DECISION_DENY, TARGET_AGENT_BOT, TARGET_HOST,
    TARGET_HUBBOT, TARGET_HUMAN, TARGET_UNKNOWN, evaluate_action_gate, is_assignable_agent,
};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use std::collections::{HashMap, HashSet};

/// Built-in HubBot peer id. HubBot is never a valid action target.
pub const HUBBOT_ID: &str = "hubbot";
/// HubBot's fixed 1:1 operations room.
pub const HUBBOT_ROOM_ID: &str = "direct:hubbot";

/// Clean, typed view of one broker peer row.
///
/// Broker rows stay JSON at the context boundary; this struct is parsed from
/// those rows locally so tool policy and summaries never depend on loosely
/// indexed stringly typed fields.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct PeerInfo {
    pub id: String,
    pub alias: Option<String>,
    pub display_name: Option<String>,
    pub agent_name: Option<String>,
    pub name: Option<String>,
    pub kind: Option<String>,
    pub role: Option<String>,
    pub peer_category: Option<String>,
    pub host_id: Option<String>,
    pub host_name: Option<String>,
    pub status: Option<String>,
    pub activity: Option<String>,
    pub activity_detail: Option<String>,
    pub backend_status: Option<String>,
    pub backend_error: Option<String>,
    pub last_seen: Option<String>,
    pub activity_updated_at: Option<String>,
    pub client_version: Option<String>,
    pub summary: Option<String>,
    pub active_tasks: i64,
    pub unanswered_count: i64,
    pub agents: Vec<Value>,
}

impl PeerInfo {
    /// Parse one broker peer JSON row. Malformed rows become an empty peer and
    /// therefore classify as unknown rather than accidentally becoming agents.
    pub fn from_json(value: &Value) -> Self {
        serde_json::from_value(value.clone()).unwrap_or_default()
    }

    fn identity_values(&self) -> Vec<&str> {
        [
            Some(self.id.as_str()),
            self.alias.as_deref(),
            self.display_name.as_deref(),
            self.agent_name.as_deref(),
            self.name.as_deref(),
        ]
        .into_iter()
        .flatten()
        .filter(|value| !value.trim().is_empty())
        .collect()
    }

    /// Whether this row exactly matches an id, alias, display name, or agent name.
    pub fn matches_target(&self, target: &str) -> bool {
        let needle = target.trim();
        if needle.is_empty() {
            return false;
        }
        self.identity_values()
            .into_iter()
            .any(|value| value.eq_ignore_ascii_case(needle))
    }

    /// User-facing label. Internal identifiers are only a last-resort fallback.
    pub fn display_label(&self) -> String {
        for value in [
            self.display_name.as_deref(),
            self.agent_name.as_deref(),
            self.alias.as_deref(),
            self.name.as_deref(),
        ]
        .into_iter()
        .flatten()
        {
            let trimmed = value.trim();
            if !trimmed.is_empty() && !looks_like_internal_peer_code(trimmed) {
                if let Some(host_name) = self
                    .host_name
                    .as_deref()
                    .map(str::trim)
                    .filter(|host| !host.is_empty())
                    && self.host_id.is_some()
                {
                    return format!("{trimmed} ({host_name})");
                }
                return trimmed.to_owned();
            }
        }
        if !self.id.trim().is_empty() {
            self.id.trim().to_owned()
        } else {
            "unknown".to_owned()
        }
    }
}

/// Parse broker context peers into typed peer views.
pub fn parse_peer_infos(rows: &[Value]) -> Vec<PeerInfo> {
    rows.iter().map(PeerInfo::from_json).collect()
}

fn looks_like_internal_peer_code(value: &str) -> bool {
    let lower = value.to_ascii_lowercase();
    lower.contains("-agent-")
        || lower
            .chars()
            .filter(|ch| ch.is_ascii_hexdigit() || *ch == '-')
            .count()
            >= 32
            && lower.chars().filter(|ch| ch.is_ascii_hexdigit()).count() >= 24
}

/// Resolve one exact peer target by id, alias, display name, or agent name.
pub fn resolve_peer<'a>(target: &str, peers: &'a [PeerInfo]) -> Option<&'a PeerInfo> {
    peers.iter().find(|peer| peer.matches_target(target))
}

fn classify_peer_info(peer: &PeerInfo) -> u8 {
    let id = peer.id.trim().to_ascii_lowercase();
    let kind = peer
        .kind
        .as_deref()
        .unwrap_or_default()
        .trim()
        .to_ascii_lowercase();
    let role = peer
        .role
        .as_deref()
        .unwrap_or_default()
        .trim()
        .to_ascii_lowercase();
    let category = peer
        .peer_category
        .as_deref()
        .unwrap_or_default()
        .trim()
        .to_ascii_lowercase();

    if id == HUBBOT_ID || kind == HUBBOT_ID || category == HUBBOT_ID {
        return TARGET_HUBBOT;
    }
    if id == "human" || role == "human" || category == "human" {
        return TARGET_HUMAN;
    }
    if kind == "openbot-host" || kind == "host" || category == "host" {
        return TARGET_HOST;
    }
    if category == "agent_bot" || role == "bot" || role == "agent" || !peer.id.trim().is_empty() {
        return TARGET_AGENT_BOT;
    }
    TARGET_UNKNOWN
}

/// Classify a user/model supplied peer target using the exact policy constants.
///
/// Matching is deliberately exact across id, alias, display name, and agent
/// name. Unknown or empty targets never fall through to an assignable class.
pub fn classify_target_peer(target: &str, peers: &[PeerInfo]) -> u8 {
    let needle = target.trim();
    if needle.is_empty() {
        return TARGET_UNKNOWN;
    }
    let lower = needle.to_ascii_lowercase();
    if lower == HUBBOT_ID || lower == HUBBOT_ROOM_ID {
        return TARGET_HUBBOT;
    }
    if lower == "human" || lower == "dashboard" {
        return TARGET_HUMAN;
    }
    peers
        .iter()
        .find(|peer| peer.matches_target(needle))
        .map(classify_peer_info)
        .unwrap_or(TARGET_UNKNOWN)
}

/// Typed form of every HubBot COO tool action.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum HubBotAction {
    ListPeers,
    ListRooms {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        kind: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        q: Option<String>,
    },
    ReadRoomMessages {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        room_id: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        peer: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        limit: Option<u32>,
    },
    SearchMessages {
        query: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        room_id: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        from_id: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        since_hours: Option<u32>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        limit: Option<u32>,
    },
    FleetHealthAudit,
    ListTasks {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        bot_id: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        status: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        limit: Option<u32>,
    },
    ListRoutines,
    ListMemories,
    ListPendingApprovals,
    ListBackgroundJobs {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        status: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        limit: Option<u32>,
    },
    StartBackgroundJob {
        title: String,
        prompt: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        allow_safe_outreach: Option<bool>,
    },
    MessageBackgroundJob {
        job_id: i64,
        message: String,
    },
    CancelBackgroundJob {
        job_id: i64,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        reason: Option<String>,
    },
    CreateDecisionCard {
        title: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        summary: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        peer_id: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        room_id: Option<String>,
    },
    SendMessageToBot {
        bot_id: String,
        text: String,
    },
    BroadcastMessage {
        text: String,
        target: String,
        #[serde(default, skip_serializing_if = "Vec::is_empty")]
        bot_ids: Vec<String>,
    },
    CreateAndAssignTask {
        title: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        description: Option<String>,
        bot_id: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        due_at: Option<String>,
    },
    UpdateTask {
        task_id: i64,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        title: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        status: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        priority: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        due_at: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        latest_update: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        assignees: Option<Vec<String>>,
    },
    ReassignTask {
        task_id: i64,
        bot_id: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        from_bot_id: Option<String>,
    },
    HideTaskRoom {
        task_id: i64,
    },
    HideDoneTaskRooms,
    UpdatePeer {
        peer_id: String,
    },
    InterruptPeer {
        peer_id: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        reason: Option<String>,
    },
    ReconnectBot {
        bot_id: String,
        mode: String,
    },
    CreateRoom {
        name: String,
        members: Vec<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        id: Option<String>,
        #[serde(default)]
        bot_relay: bool,
    },
    CreateRoutine {
        title: String,
        prompt: String,
        schedule_kind: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        interval_minutes: Option<u32>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        time_of_day: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        days_of_week: Option<Vec<u8>>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        timezone: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        notify_policy: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        allow_bot_outreach: Option<bool>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        quiet_hours_start: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        quiet_hours_end: Option<String>,
    },
    UpdateRoutine {
        routine_id: i64,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        title: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        prompt: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        schedule_kind: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        interval_minutes: Option<u32>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        time_of_day: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        days_of_week: Option<Vec<u8>>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        timezone: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        notify_policy: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        allow_bot_outreach: Option<bool>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        quiet_hours_start: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        quiet_hours_end: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        enabled: Option<bool>,
    },
    DeleteRoutine {
        routine_id: i64,
    },
    RunRoutineNow {
        routine_id: i64,
    },
    CancelMission {
        mission_id: i64,
    },
    SaveSharedMemory {
        title: String,
        rule: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        scope: Option<String>,
        #[serde(default, skip_serializing_if = "Vec::is_empty")]
        tags: Vec<String>,
    },
    OpsSelfAudit,
    UpsertDossier {
        scope: String,
        title: String,
        summary: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        source_message_id: Option<i64>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        ttl: Option<u32>,
    },
    SuppressFalsePositive {
        scope: String,
        title: String,
        reason: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        source_message_id: Option<i64>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        ttl: Option<u32>,
    },
    UpdateHubSettings {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        auto_task_enabled: Option<bool>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        auto_split_task_enabled: Option<bool>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        auto_hide_completed: Option<bool>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        hide_completed_rooms: Option<bool>,
    },
    DecideApproval {
        approval_id: i64,
        decision: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        note: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        selected_option: Option<String>,
    },
}

impl HubBotAction {
    /// Stable snake_case tool name used on the LLM wire.
    pub fn tool_name(&self) -> &'static str {
        match self {
            Self::ListPeers => "list_peers",
            Self::ListRooms { .. } => "list_rooms",
            Self::ReadRoomMessages { .. } => "read_room_messages",
            Self::SearchMessages { .. } => "search_messages",
            Self::FleetHealthAudit => "fleet_health_audit",
            Self::ListTasks { .. } => "list_tasks",
            Self::ListRoutines => "list_routines",
            Self::ListMemories => "list_memories",
            Self::ListPendingApprovals => "list_pending_approvals",
            Self::ListBackgroundJobs { .. } => "list_background_jobs",
            Self::StartBackgroundJob { .. } => "start_background_job",
            Self::MessageBackgroundJob { .. } => "message_background_job",
            Self::CancelBackgroundJob { .. } => "cancel_background_job",
            Self::CreateDecisionCard { .. } => "create_decision_card",
            Self::SendMessageToBot { .. } => "send_message_to_bot",
            Self::BroadcastMessage { .. } => "broadcast_message",
            Self::CreateAndAssignTask { .. } => "create_and_assign_task",
            Self::UpdateTask { .. } => "update_task",
            Self::ReassignTask { .. } => "reassign_task",
            Self::HideTaskRoom { .. } => "hide_task_room",
            Self::HideDoneTaskRooms => "hide_done_task_rooms",
            Self::UpdatePeer { .. } => "update_peer",
            Self::InterruptPeer { .. } => "interrupt_peer",
            Self::ReconnectBot { .. } => "reconnect_bot",
            Self::CreateRoom { .. } => "create_room",
            Self::CreateRoutine { .. } => "create_routine",
            Self::UpdateRoutine { .. } => "update_routine",
            Self::DeleteRoutine { .. } => "delete_routine",
            Self::RunRoutineNow { .. } => "run_routine_now",
            Self::CancelMission { .. } => "cancel_mission",
            Self::SaveSharedMemory { .. } => "save_shared_memory",
            Self::OpsSelfAudit => "ops_self_audit",
            Self::UpsertDossier { .. } => "upsert_dossier",
            Self::SuppressFalsePositive { .. } => "suppress_false_positive",
            Self::UpdateHubSettings { .. } => "update_hub_settings",
            Self::DecideApproval { .. } => "decide_approval",
        }
    }

    /// Policy action kind delegated to `hubbot-policy-core`.
    pub fn action_kind(&self) -> u8 {
        match self {
            Self::ListPeers
            | Self::ListRooms { .. }
            | Self::ReadRoomMessages { .. }
            | Self::SearchMessages { .. }
            | Self::FleetHealthAudit
            | Self::ListTasks { .. }
            | Self::ListRoutines
            | Self::ListMemories
            | Self::ListPendingApprovals
            | Self::ListBackgroundJobs { .. }
            | Self::StartBackgroundJob { .. }
            | Self::MessageBackgroundJob { .. }
            | Self::CancelBackgroundJob { .. }
            | Self::CreateDecisionCard { .. }
            | Self::OpsSelfAudit
            | Self::UpsertDossier { .. }
            | Self::SuppressFalsePositive { .. }
            | Self::UpdateHubSettings { .. } => ACTION_READ,
            Self::SendMessageToBot { .. } | Self::BroadcastMessage { .. } => ACTION_SAFE_OUTREACH,
            Self::CreateAndAssignTask { .. }
            | Self::UpdateTask { .. }
            | Self::ReassignTask { .. }
            | Self::HideTaskRoom { .. }
            | Self::HideDoneTaskRooms => ACTION_TASK_MUTATION,
            Self::UpdatePeer { .. } | Self::InterruptPeer { .. } | Self::ReconnectBot { .. } => {
                ACTION_PEER_INFRA
            }
            Self::CreateRoom { .. }
            | Self::CreateRoutine { .. }
            | Self::UpdateRoutine { .. }
            | Self::DeleteRoutine { .. }
            | Self::RunRoutineNow { .. }
            | Self::CancelMission { .. }
            | Self::SaveSharedMemory { .. } => ACTION_ROOM_OR_ROUTINE,
            Self::DecideApproval { .. } => ACTION_APPROVAL,
        }
    }

    fn primary_target(&self) -> Option<&str> {
        match self {
            Self::SendMessageToBot { bot_id, .. }
            | Self::CreateAndAssignTask { bot_id, .. }
            | Self::ReassignTask { bot_id, .. }
            | Self::ReconnectBot { bot_id, .. } => Some(bot_id),
            Self::UpdatePeer { peer_id } | Self::InterruptPeer { peer_id, .. } => Some(peer_id),
            _ => None,
        }
    }
}

fn schema_object(properties: Value, required: &[&str]) -> Value {
    json!({
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": false,
    })
}

fn str_schema(description: &str) -> Value {
    json!({"type": "string", "description": description})
}

fn opt_str_schema(description: &str) -> Value {
    json!({"type": ["string", "null"], "description": description})
}

fn int_schema(description: &str) -> Value {
    json!({"type": "integer", "description": description})
}

fn bool_schema(description: &str) -> Value {
    json!({"type": "boolean", "description": description})
}

fn str_array_schema(description: &str) -> Value {
    json!({"type": "array", "items": {"type": "string"}, "description": description})
}

fn tool_def(name: &str, description: &str, parameters: Value) -> LlmToolDef {
    LlmToolDef {
        name: name.to_owned(),
        description: description.to_owned(),
        parameters,
    }
}

/// LLM tool definitions for the complete COO tool surface.
pub fn hubbot_tool_definitions() -> Vec<LlmToolDef> {
    vec![
        tool_def(
            "list_peers",
            "연결된 피어(에이전트 봇/호스트/사람) 상태를 조회합니다.",
            schema_object(json!({}), &[]),
        ),
        tool_def(
            "list_rooms",
            "현재 채팅방 목록을 조회합니다. 진행 흔적을 찾을 때 업무 목록보다 먼저 사용하세요.",
            schema_object(
                json!({
                    "kind": opt_str_schema("방 종류 필터(예: task, grp, direct)"),
                    "q": opt_str_schema("방 이름 검색어"),
                }),
                &[],
            ),
        ),
        tool_def(
            "read_room_messages",
            "특정 방 또는 봇 1:1방의 최근 메시지를 읽습니다.",
            schema_object(
                json!({
                    "room_id": opt_str_schema("방 ID(grp:*, task:*, direct:*, peer:*, all)"),
                    "peer": opt_str_schema("봇 id/표시 이름. room_id 대신 1:1방을 읽을 때 사용"),
                    "limit": int_schema("읽을 메시지 수(1-40, 기본 15)"),
                }),
                &[],
            ),
        ),
        tool_def(
            "search_messages",
            "서버 FTS5 인덱스로 전체 메시지를 검색합니다. 진행 흔적·근거 메시지를 찾을 때 사용하세요.",
            schema_object(
                json!({
                    "query": str_schema("검색할 텍스트"),
                    "room_id": opt_str_schema("검색 범위를 제한할 방 ID"),
                    "from_id": opt_str_schema("특정 발신자(봇/사람 id)로 제한"),
                    "since_hours": int_schema("최근 N시간 이내 메시지로 제한"),
                    "limit": int_schema("최대 결과 수(1-40, 기본 15)"),
                }),
                &["query"],
            ),
        ),
        tool_def(
            "fleet_health_audit",
            "구버전·오프라인·API degraded·정체 봇과 미등록 호스트 에이전트를 감사합니다.",
            schema_object(json!({}), &[]),
        ),
        tool_def(
            "list_tasks",
            "업무 목록과 상태별 개수를 조회합니다.",
            schema_object(
                json!({
                    "bot_id": opt_str_schema("특정 담당 봇 id/표시 이름"),
                    "status": opt_str_schema("queued, in_progress, review, done, all 중 하나"),
                    "limit": int_schema("최대 업무 수(1-500, 기본 200)"),
                }),
                &[],
            ),
        ),
        tool_def(
            "list_routines",
            "예약된 허브봇 루틴 목록을 조회합니다.",
            schema_object(json!({}), &[]),
        ),
        tool_def(
            "list_memories",
            "공유 운영 메모리 목록을 조회합니다.",
            schema_object(json!({}), &[]),
        ),
        tool_def(
            "list_pending_approvals",
            "사람 승인이 필요한 대기 중 결정 카드 목록(제목·요청자·요약·선택지)을 조회합니다.",
            schema_object(json!({}), &[]),
        ),
        tool_def(
            "list_background_jobs",
            "백그라운드 작업 목록과 상태를 조회합니다.",
            schema_object(
                json!({
                    "status": opt_str_schema("queued, running, completed, failed, cancelled 중 하나"),
                    "limit": int_schema("최대 작업 수(기본 20)"),
                }),
                &[],
            ),
        ),
        tool_def(
            "start_background_job",
            "다단계 조사·장시간 검증·여러 봇 조율 작업을 백그라운드 작업으로 시작합니다.",
            schema_object(
                json!({
                    "title": str_schema("사용자에게 보여줄 짧은 작업 제목"),
                    "prompt": str_schema("백그라운드 작업이 수행할 완전한 지시"),
                    "allow_safe_outreach": bool_schema("봇에게 안전한 확인 메시지를 보낼 수 있는지 여부"),
                }),
                &["title", "prompt"],
            ),
        ),
        tool_def(
            "message_background_job",
            "실행 중인 백그라운드 작업에 후속 지시를 전달합니다.",
            schema_object(
                json!({
                    "job_id": int_schema("백그라운드 작업 ID"),
                    "message": str_schema("작업에 전달할 후속 지시"),
                }),
                &["job_id", "message"],
            ),
        ),
        tool_def(
            "cancel_background_job",
            "대기 중이거나 실행 중인 백그라운드 작업을 취소합니다.",
            schema_object(
                json!({
                    "job_id": int_schema("백그라운드 작업 ID"),
                    "reason": opt_str_schema("취소 사유"),
                }),
                &["job_id"],
            ),
        ),
        tool_def(
            "create_decision_card",
            "사람 승인이 필요한 결정 카드를 만들어 대상 방에 올립니다.",
            schema_object(
                json!({
                    "title": str_schema("결정 카드 제목"),
                    "summary": opt_str_schema("결정에 필요한 요약"),
                    "peer_id": opt_str_schema("카드를 요청한 봇(없으면 허브봇)"),
                    "room_id": opt_str_schema("카드를 올릴 방 ID"),
                }),
                &["title"],
            ),
        ),
        tool_def(
            "send_message_to_bot",
            "지정한 실제 에이전트 봇에게만 메시지를 보냅니다. 호스트·사람·허브봇은 불가합니다.",
            schema_object(
                json!({
                    "bot_id": str_schema("실제 에이전트 봇 id/표시 이름"),
                    "text": str_schema("보낼 메시지"),
                }),
                &["bot_id", "text"],
            ),
        ),
        tool_def(
            "broadcast_message",
            "여러 실제 에이전트 봇에게 같은 메시지를 보냅니다. 호스트·사람은 자동 제외됩니다.",
            schema_object(
                json!({
                    "text": str_schema("전체/복수 봇에게 보낼 메시지"),
                    "target": str_schema("online_bots, all_bots, room_all 중 하나(기본 online_bots)"),
                    "bot_ids": str_array_schema("명시적 수신 봇 id/표시 이름 목록(있으면 target보다 우선)"),
                }),
                &["text"],
            ),
        ),
        tool_def(
            "create_and_assign_task",
            "업무를 만들고 실제 에이전트 봇 한 명에게 배정합니다.",
            schema_object(
                json!({
                    "title": str_schema("업무 제목"),
                    "description": opt_str_schema("업무 설명과 완료 기준"),
                    "bot_id": str_schema("배정할 실제 에이전트 봇 id/표시 이름"),
                    "due_at": opt_str_schema("ISO/RFC3339 마감 시각"),
                }),
                &["title", "bot_id"],
            ),
        ),
        tool_def(
            "update_task",
            "업무 제목·상태·우선순위·마감·최신 진행 내용·담당자를 수정합니다.",
            schema_object(
                json!({
                    "task_id": int_schema("업무 ID"),
                    "title": opt_str_schema("새 업무 제목"),
                    "status": opt_str_schema("queued, in_progress, review, done, cancelled 중 하나"),
                    "priority": opt_str_schema("low, normal, high, urgent 중 하나"),
                    "due_at": opt_str_schema("새 마감 시각. 빈 문자열은 마감 해제"),
                    "latest_update": opt_str_schema("최신 진행 메모"),
                    "assignees": str_array_schema("새 담당 에이전트 봇 목록"),
                }),
                &["task_id"],
            ),
        ),
        tool_def(
            "reassign_task",
            "기존 업무를 다른 실제 에이전트 봇에게 재배정합니다.",
            schema_object(
                json!({
                    "task_id": int_schema("업무 ID"),
                    "bot_id": str_schema("새 담당 실제 에이전트 봇 id/표시 이름"),
                    "from_bot_id": opt_str_schema("기존 담당 봇 id/표시 이름(선택)"),
                }),
                &["task_id", "bot_id"],
            ),
        ),
        tool_def(
            "hide_task_room",
            "완료된 업무방 하나를 목록에서 숨깁니다.",
            schema_object(
                json!({"task_id": int_schema("완료된 업무 ID")}),
                &["task_id"],
            ),
        ),
        tool_def(
            "hide_done_task_rooms",
            "완료된 업무방을 모두 숨깁니다.",
            schema_object(json!({}), &[]),
        ),
        tool_def(
            "update_peer",
            "호스트 또는 실제 에이전트 봇에 원격 업데이트를 요청합니다.",
            schema_object(
                json!({"peer_id": str_schema("업데이트할 호스트/봇 id 또는 표시 이름")}),
                &["peer_id"],
            ),
        ),
        tool_def(
            "interrupt_peer",
            "폭주하거나 멈춘 호스트/봇의 현재 실행을 중단시킵니다.",
            schema_object(
                json!({
                    "peer_id": str_schema("중단할 호스트/봇 id 또는 표시 이름"),
                    "reason": opt_str_schema("중단 사유"),
                }),
                &["peer_id"],
            ),
        ),
        tool_def(
            "reconnect_bot",
            "봇 연결을 재시작하거나 프로브합니다. 호스트도 인프라 대상으로 허용됩니다.",
            schema_object(
                json!({
                    "bot_id": str_schema("재연결할 호스트/봇 id 또는 표시 이름"),
                    "mode": str_schema("restart 또는 probe(기본 restart)"),
                }),
                &["bot_id"],
            ),
        ),
        tool_def(
            "create_room",
            "봇들과 사람이 함께 보는 새 그룹방을 만듭니다.",
            schema_object(
                json!({
                    "name": str_schema("방 이름"),
                    "members": str_array_schema("초기 참여자 id/표시 이름 목록"),
                    "id": opt_str_schema("명시적 방 ID(선택)"),
                    "bot_relay": bool_schema("봇 릴레이 허용 여부"),
                }),
                &["name", "members"],
            ),
        ),
        tool_def(
            "create_routine",
            "정기 감시·반복 보고를 실제 예약 루틴으로 등록합니다.",
            schema_object(
                json!({
                    "title": str_schema("루틴 제목"),
                    "prompt": str_schema("실행 시 허브봇에게 전달할 완전한 지시"),
                    "schedule_kind": str_schema("interval, daily, weekly 중 하나"),
                    "interval_minutes": int_schema("interval 루틴 간격(분)"),
                    "time_of_day": opt_str_schema("daily/weekly 실행 시각 HH:MM"),
                    "days_of_week": str_array_schema("weekly 실행 요일(mon-sun, 0-6, 일-토)"),
                    "timezone": opt_str_schema("IANA 시간대"),
                    "notify_policy": opt_str_schema("always, changes, errors 중 하나"),
                    "allow_bot_outreach": bool_schema("루틴이 봇에게 안전한 확인 메시지를 보낼 수 있는지"),
                    "quiet_hours_start": opt_str_schema("조용 시간 시작 HH:MM"),
                    "quiet_hours_end": opt_str_schema("조용 시간 종료 HH:MM"),
                }),
                &["title", "prompt", "schedule_kind"],
            ),
        ),
        tool_def(
            "update_routine",
            "기존 예약 루틴의 일정·지시·알림 정책·활성 상태를 수정합니다.",
            schema_object(
                json!({
                    "routine_id": int_schema("루틴 ID"),
                    "title": opt_str_schema("새 제목"),
                    "prompt": opt_str_schema("새 지시"),
                    "schedule_kind": opt_str_schema("interval, daily, weekly 중 하나"),
                    "interval_minutes": int_schema("새 간격(분)"),
                    "time_of_day": opt_str_schema("새 실행 시각 HH:MM"),
                    "days_of_week": str_array_schema("새 실행 요일"),
                    "timezone": opt_str_schema("새 시간대"),
                    "notify_policy": opt_str_schema("always, changes, errors 중 하나"),
                    "allow_bot_outreach": bool_schema("봇 안전 outreach 허용 여부"),
                    "quiet_hours_start": opt_str_schema("조용 시간 시작 HH:MM"),
                    "quiet_hours_end": opt_str_schema("조용 시간 종료 HH:MM"),
                    "enabled": bool_schema("활성 여부"),
                }),
                &["routine_id"],
            ),
        ),
        tool_def(
            "delete_routine",
            "예약 루틴을 삭제합니다.",
            schema_object(
                json!({"routine_id": int_schema("삭제할 루틴 ID")}),
                &["routine_id"],
            ),
        ),
        tool_def(
            "run_routine_now",
            "예약 루틴을 즉시 한 번 실행합니다.",
            schema_object(
                json!({"routine_id": int_schema("즉시 실행할 루틴 ID")}),
                &["routine_id"],
            ),
        ),
        tool_def(
            "cancel_mission",
            "진행 중인 미션과 남은 단계를 취소합니다.",
            schema_object(
                json!({"mission_id": int_schema("취소할 미션 ID")}),
                &["mission_id"],
            ),
        ),
        tool_def(
            "save_shared_memory",
            "검증된 운영 규칙을 공유 메모리에 저장합니다.",
            schema_object(
                json!({
                    "title": str_schema("메모리 제목"),
                    "rule": str_schema("재사용할 규칙 본문"),
                    "scope": opt_str_schema("적용 범위(기본 global)"),
                    "tags": str_array_schema("검색 태그"),
                }),
                &["title", "rule"],
            ),
        ),
        tool_def(
            "ops_self_audit",
            "허브봇 자체 운영 상태(설정·기억·작업 드리프트)를 읽기 전용으로 감사합니다. 운영 이상을 의심하면 먼저 호출하세요.",
            schema_object(json!({}), &[]),
        ),
        tool_def(
            "upsert_dossier",
            "프로젝트·방 상태 브리프(도시에)를 최신화합니다. 같은 scope는 덮어쓰고 출처 메시지를 남깁니다.",
            schema_object(
                json!({
                    "scope": str_schema("도시에 범위(봇 id·프로젝트·방 식별자)"),
                    "title": str_schema("브리프 제목"),
                    "summary": str_schema("현재 상태 요약: 완료·진행 중·막힘·다음 액션"),
                    "source_message_id": int_schema("근거가 된 메시지 ID"),
                    "ttl": int_schema("유효 시간(시간, 기본 48)"),
                }),
                &["scope", "title", "summary"],
            ),
        ),
        tool_def(
            "suppress_false_positive",
            "반복되는 오탐·거짓 경보를 일정 시간 억제하는 규칙을 등록합니다. 오탐으로 확인된 경보는 CEO에게 반복 보고하지 않게 됩니다.",
            schema_object(
                json!({
                    "scope": str_schema("억제 범위(봇·방·경보 조건 식별자)"),
                    "title": str_schema("억제 규칙 제목"),
                    "reason": str_schema("오탐으로 판단한 근거"),
                    "source_message_id": int_schema("근거가 된 메시지 ID"),
                    "ttl": int_schema("억제 유지 시간(시간, 기본 24)"),
                }),
                &["scope", "title", "reason"],
            ),
        ),
        tool_def(
            "update_hub_settings",
            "허브 운영 설정(자동 업무 생성·자동 업무방 분리·완료 업무방 숨김)을 변경합니다. 최소 하나의 설정을 지정하세요.",
            schema_object(
                json!({
                    "auto_task_enabled": bool_schema("자동 업무 생성 사용 여부"),
                    "auto_split_task_enabled": bool_schema("자동 업무방 분리 사용 여부"),
                    "auto_hide_completed": bool_schema("완료 업무방 자동 숨김 여부"),
                    "hide_completed_rooms": bool_schema("완료 업무방 숨김 여부"),
                }),
                &[],
            ),
        ),
        tool_def(
            "decide_approval",
            "대기 중인 사람 승인 카드를 승인·거절·수정 지시로 결정합니다.",
            schema_object(
                json!({
                    "approval_id": int_schema("승인 카드 ID"),
                    "decision": str_schema("approve, reject, revise 중 하나"),
                    "note": opt_str_schema("결정 메모. revise에는 필수"),
                    "selected_option": opt_str_schema("다중 선택 승인 카드에서 선택한 항목"),
                }),
                &["approval_id", "decision"],
            ),
        ),
    ]
}

fn value_to_trimmed_string(value: &Value) -> Option<String> {
    match value {
        Value::String(text) => {
            let trimmed = text.trim();
            (!trimmed.is_empty()).then(|| trimmed.to_owned())
        }
        Value::Number(number) => Some(number.to_string()),
        Value::Bool(flag) => Some(flag.to_string()),
        _ => None,
    }
}

fn opt_string(args: &Value, key: &str) -> Option<String> {
    args.get(key).and_then(value_to_trimmed_string)
}

fn opt_string_any(args: &Value, keys: &[&str]) -> Option<String> {
    keys.iter().find_map(|key| opt_string(args, key))
}

fn req_string(args: &Value, key: &str, tool: &str) -> Result<String, String> {
    opt_string(args, key).ok_or_else(|| format!("{tool}: missing or empty `{key}`"))
}

fn value_to_i64(value: &Value) -> Option<i64> {
    match value {
        Value::Number(number) => number.as_i64(),
        Value::String(text) => text.trim().parse::<i64>().ok(),
        _ => None,
    }
}

fn opt_i64(args: &Value, key: &str) -> Option<i64> {
    args.get(key).and_then(value_to_i64)
}

fn req_i64(args: &Value, key: &str, tool: &str) -> Result<i64, String> {
    opt_i64(args, key).ok_or_else(|| format!("{tool}: missing or invalid `{key}`"))
}

fn opt_u32(args: &Value, key: &str) -> Option<u32> {
    opt_i64(args, key).and_then(|value| u32::try_from(value).ok())
}

fn opt_bool(args: &Value, key: &str) -> Option<bool> {
    match args.get(key) {
        Some(Value::Bool(flag)) => Some(*flag),
        Some(Value::String(text)) => match text.trim().to_ascii_lowercase().as_str() {
            "true" | "yes" | "1" => Some(true),
            "false" | "no" | "0" => Some(false),
            _ => None,
        },
        _ => None,
    }
}

fn string_list_value(value: Option<&Value>) -> Vec<String> {
    match value {
        Some(Value::Array(items)) => items
            .iter()
            .filter_map(value_to_trimmed_string)
            .collect::<Vec<_>>(),
        Some(single) => value_to_trimmed_string(single).into_iter().collect(),
        None => Vec::new(),
    }
}

fn opt_string_list(args: &Value, key: &str) -> Option<Vec<String>> {
    args.get(key).map(|_| string_list_value(args.get(key)))
}

fn normalize_broadcast_target(raw: Option<String>) -> String {
    match raw.as_deref().map(str::trim).unwrap_or_default() {
        "all_bots" | "room_all" | "online_bots" => raw.unwrap_or_default(),
        "" => "online_bots".to_owned(),
        _ => "online_bots".to_owned(),
    }
}

fn normalize_reconnect_mode(raw: Option<String>) -> String {
    match raw.as_deref().map(str::trim).unwrap_or_default() {
        "probe" => "probe".to_owned(),
        _ => "restart".to_owned(),
    }
}

fn normalize_decision(raw: String) -> String {
    match raw.trim().to_ascii_lowercase().as_str() {
        "approve" | "approved" => "approve".to_owned(),
        "reject" | "rejected" => "reject".to_owned(),
        "revise" | "revised" => "revise".to_owned(),
        other => other.to_owned(),
    }
}

fn parse_day(value: &Value) -> Option<u8> {
    match value {
        Value::Number(number) => number
            .as_u64()
            .and_then(|day| u8::try_from(day).ok())
            .filter(|day| *day <= 6),
        Value::String(text) => match text.trim().to_ascii_lowercase().as_str() {
            "sun" | "sunday" | "일" | "일요일" | "0" => Some(0),
            "mon" | "monday" | "월" | "월요일" | "1" => Some(1),
            "tue" | "tuesday" | "화" | "화요일" | "2" => Some(2),
            "wed" | "wednesday" | "수" | "수요일" | "3" => Some(3),
            "thu" | "thursday" | "목" | "목요일" | "4" => Some(4),
            "fri" | "friday" | "금" | "금요일" | "5" => Some(5),
            "sat" | "saturday" | "토" | "토요일" | "6" => Some(6),
            _ => None,
        },
        _ => None,
    }
}

fn parse_days(args: &Value, key: &str) -> Option<Vec<u8>> {
    args.get(key).and_then(|value| match value {
        Value::Array(items) => {
            let mut days = items.iter().filter_map(parse_day).collect::<Vec<_>>();
            days.sort_unstable();
            days.dedup();
            Some(days)
        }
        single => parse_day(single).map(|day| vec![day]),
    })
}

/// Parse one LLM tool call into a typed action. Unknown tools and missing
/// required fields fail closed with a plain validation error.
pub fn parse_tool_call(name: &str, args: &Value) -> Result<HubBotAction, String> {
    if !args.is_object() {
        return Err(format!("{name}: arguments must be a JSON object"));
    }
    match name {
        "list_peers" => Ok(HubBotAction::ListPeers),
        "list_rooms" => Ok(HubBotAction::ListRooms {
            kind: opt_string(args, "kind"),
            q: opt_string(args, "q"),
        }),
        "read_room_messages" => Ok(HubBotAction::ReadRoomMessages {
            room_id: opt_string(args, "room_id"),
            peer: opt_string_any(args, &["peer", "bot_id", "peer_id"]),
            limit: opt_u32(args, "limit"),
        }),
        "search_messages" => Ok(HubBotAction::SearchMessages {
            query: req_string(args, "query", name)?,
            room_id: opt_string(args, "room_id"),
            from_id: opt_string_any(args, &["from_id", "from"]),
            since_hours: opt_u32(args, "since_hours"),
            limit: opt_u32(args, "limit"),
        }),
        "fleet_health_audit" => Ok(HubBotAction::FleetHealthAudit),
        "list_tasks" => Ok(HubBotAction::ListTasks {
            bot_id: opt_string_any(args, &["bot_id", "peer_id", "assignee"]),
            status: opt_string(args, "status"),
            limit: opt_u32(args, "limit"),
        }),
        "list_routines" => Ok(HubBotAction::ListRoutines),
        "list_memories" => Ok(HubBotAction::ListMemories),
        "list_pending_approvals" => Ok(HubBotAction::ListPendingApprovals),
        "list_background_jobs" => Ok(HubBotAction::ListBackgroundJobs {
            status: opt_string(args, "status"),
            limit: opt_u32(args, "limit"),
        }),
        "start_background_job" => Ok(HubBotAction::StartBackgroundJob {
            title: req_string(args, "title", name)?,
            prompt: req_string(args, "prompt", name)?,
            allow_safe_outreach: opt_bool(args, "allow_safe_outreach"),
        }),
        "message_background_job" => Ok(HubBotAction::MessageBackgroundJob {
            job_id: req_i64(args, "job_id", name)?,
            message: opt_string_any(args, &["message", "text"])
                .ok_or_else(|| format!("{name}: missing or empty `message`"))?,
        }),
        "cancel_background_job" => Ok(HubBotAction::CancelBackgroundJob {
            job_id: req_i64(args, "job_id", name)?,
            reason: opt_string(args, "reason"),
        }),
        "create_decision_card" => Ok(HubBotAction::CreateDecisionCard {
            title: req_string(args, "title", name)?,
            summary: opt_string(args, "summary"),
            peer_id: opt_string_any(args, &["peer_id", "bot_id"]),
            room_id: opt_string(args, "room_id"),
        }),
        "send_message_to_bot" => Ok(HubBotAction::SendMessageToBot {
            bot_id: req_string(args, "bot_id", name)?,
            text: req_string(args, "text", name)?,
        }),
        "broadcast_message" => Ok(HubBotAction::BroadcastMessage {
            text: req_string(args, "text", name)?,
            target: normalize_broadcast_target(opt_string(args, "target")),
            bot_ids: string_list_value(args.get("bot_ids")),
        }),
        "create_and_assign_task" => Ok(HubBotAction::CreateAndAssignTask {
            title: req_string(args, "title", name)?,
            description: opt_string_any(args, &["description", "details"]),
            bot_id: req_string(args, "bot_id", name)?,
            due_at: opt_string(args, "due_at"),
        }),
        "update_task" => Ok(HubBotAction::UpdateTask {
            task_id: req_i64(args, "task_id", name)?,
            title: opt_string(args, "title"),
            status: opt_string(args, "status").map(|status| status.to_ascii_lowercase()),
            priority: opt_string(args, "priority").map(|priority| priority.to_ascii_lowercase()),
            due_at: opt_string(args, "due_at"),
            latest_update: opt_string(args, "latest_update"),
            assignees: opt_string_list(args, "assignees"),
        }),
        "reassign_task" => Ok(HubBotAction::ReassignTask {
            task_id: req_i64(args, "task_id", name)?,
            bot_id: req_string(args, "bot_id", name)?,
            from_bot_id: opt_string(args, "from_bot_id"),
        }),
        "hide_task_room" => Ok(HubBotAction::HideTaskRoom {
            task_id: req_i64(args, "task_id", name)?,
        }),
        "hide_done_task_rooms" => Ok(HubBotAction::HideDoneTaskRooms),
        "update_peer" => Ok(HubBotAction::UpdatePeer {
            peer_id: opt_string_any(args, &["peer_id", "bot_id"])
                .ok_or_else(|| format!("{name}: missing or empty `peer_id`"))?,
        }),
        "interrupt_peer" => Ok(HubBotAction::InterruptPeer {
            peer_id: opt_string_any(args, &["peer_id", "bot_id"])
                .ok_or_else(|| format!("{name}: missing or empty `peer_id`"))?,
            reason: opt_string(args, "reason"),
        }),
        "reconnect_bot" => Ok(HubBotAction::ReconnectBot {
            bot_id: opt_string_any(args, &["bot_id", "peer_id"])
                .ok_or_else(|| format!("{name}: missing or empty `bot_id`"))?,
            mode: normalize_reconnect_mode(opt_string(args, "mode")),
        }),
        "create_room" => Ok(HubBotAction::CreateRoom {
            name: req_string(args, "name", name)?,
            members: string_list_value(args.get("members")),
            id: opt_string(args, "id"),
            bot_relay: opt_bool(args, "bot_relay").unwrap_or(false),
        }),
        "create_routine" => Ok(HubBotAction::CreateRoutine {
            title: req_string(args, "title", name)?,
            prompt: req_string(args, "prompt", name)?,
            schedule_kind: opt_string(args, "schedule_kind")
                .unwrap_or_else(|| "interval".to_owned())
                .to_ascii_lowercase(),
            interval_minutes: opt_u32(args, "interval_minutes"),
            time_of_day: opt_string(args, "time_of_day"),
            days_of_week: parse_days(args, "days_of_week"),
            timezone: opt_string(args, "timezone"),
            notify_policy: opt_string(args, "notify_policy")
                .map(|value| value.to_ascii_lowercase()),
            allow_bot_outreach: opt_bool(args, "allow_bot_outreach"),
            quiet_hours_start: opt_string(args, "quiet_hours_start"),
            quiet_hours_end: opt_string(args, "quiet_hours_end"),
        }),
        "update_routine" => Ok(HubBotAction::UpdateRoutine {
            routine_id: req_i64(args, "routine_id", name)?,
            title: opt_string(args, "title"),
            prompt: opt_string(args, "prompt"),
            schedule_kind: opt_string(args, "schedule_kind")
                .map(|value| value.to_ascii_lowercase()),
            interval_minutes: opt_u32(args, "interval_minutes"),
            time_of_day: opt_string(args, "time_of_day"),
            days_of_week: parse_days(args, "days_of_week"),
            timezone: opt_string(args, "timezone"),
            notify_policy: opt_string(args, "notify_policy")
                .map(|value| value.to_ascii_lowercase()),
            allow_bot_outreach: opt_bool(args, "allow_bot_outreach"),
            quiet_hours_start: opt_string(args, "quiet_hours_start"),
            quiet_hours_end: opt_string(args, "quiet_hours_end"),
            enabled: opt_bool(args, "enabled"),
        }),
        "delete_routine" => Ok(HubBotAction::DeleteRoutine {
            routine_id: req_i64(args, "routine_id", name)?,
        }),
        "run_routine_now" => Ok(HubBotAction::RunRoutineNow {
            routine_id: req_i64(args, "routine_id", name)?,
        }),
        "cancel_mission" => Ok(HubBotAction::CancelMission {
            mission_id: req_i64(args, "mission_id", name)?,
        }),
        "save_shared_memory" => Ok(HubBotAction::SaveSharedMemory {
            title: req_string(args, "title", name)?,
            rule: req_string(args, "rule", name)?,
            scope: opt_string(args, "scope"),
            tags: string_list_value(args.get("tags")),
        }),
        "ops_self_audit" => Ok(HubBotAction::OpsSelfAudit),
        "upsert_dossier" => Ok(HubBotAction::UpsertDossier {
            scope: req_string(args, "scope", name)?,
            title: req_string(args, "title", name)?,
            summary: opt_string_any(args, &["summary", "rule", "text"])
                .ok_or_else(|| format!("{name}: missing or empty `summary`"))?,
            source_message_id: opt_i64(args, "source_message_id"),
            ttl: opt_u32(args, "ttl").or_else(|| opt_u32(args, "ttl_hours")),
        }),
        "suppress_false_positive" => Ok(HubBotAction::SuppressFalsePositive {
            scope: req_string(args, "scope", name)?,
            title: req_string(args, "title", name)?,
            reason: opt_string_any(args, &["reason", "rule", "text"])
                .ok_or_else(|| format!("{name}: missing or empty `reason`"))?,
            source_message_id: opt_i64(args, "source_message_id"),
            ttl: opt_u32(args, "ttl").or_else(|| opt_u32(args, "ttl_hours")),
        }),
        "update_hub_settings" => Ok(HubBotAction::UpdateHubSettings {
            auto_task_enabled: opt_bool(args, "auto_task_enabled"),
            auto_split_task_enabled: opt_bool(args, "auto_split_task_enabled"),
            auto_hide_completed: opt_bool(args, "auto_hide_completed"),
            hide_completed_rooms: opt_bool(args, "hide_completed_rooms"),
        }),
        "decide_approval" => Ok(HubBotAction::DecideApproval {
            approval_id: req_i64(args, "approval_id", name)?,
            decision: normalize_decision(req_string(args, "decision", name)?),
            note: opt_string(args, "note"),
            selected_option: opt_string(args, "selected_option"),
        }),
        _ => Err(format!("unknown HubBot tool: {name}")),
    }
}

fn valid_task_status(status: &str) -> bool {
    matches!(
        status,
        "queued" | "in_progress" | "review" | "done" | "cancelled" | "all"
    )
}

fn valid_task_priority(priority: &str) -> bool {
    matches!(priority, "low" | "normal" | "high" | "urgent")
}

fn valid_schedule_kind(kind: &str) -> bool {
    matches!(kind, "interval" | "daily" | "weekly")
}

fn valid_notify_policy(policy: &str) -> bool {
    matches!(policy, "always" | "changes" | "errors")
}

fn valid_time_of_day(value: &str) -> bool {
    let Some((hour, minute)) = value.split_once(':') else {
        return false;
    };
    hour.len() == 2
        && minute.len() == 2
        && hour.bytes().all(|byte| byte.is_ascii_digit())
        && minute.bytes().all(|byte| byte.is_ascii_digit())
        && hour.parse::<u8>().is_ok_and(|hour| hour < 24)
        && minute.parse::<u8>().is_ok_and(|minute| minute < 60)
}

fn valid_due_at(value: Option<&String>) -> bool {
    let Some(value) = value else {
        return true;
    };
    let trimmed = value.trim();
    trimmed.is_empty() || DateTime::parse_from_rfc3339(trimmed).is_ok()
}

fn positive_id(value: i64) -> bool {
    value > 0
}

fn nonblank(value: &str) -> bool {
    !value.trim().is_empty()
}

fn valid_routine_shape(
    schedule_kind: &str,
    time_of_day: Option<&String>,
    quiet_start: Option<&String>,
    quiet_end: Option<&String>,
    notify_policy: Option<&String>,
) -> bool {
    valid_schedule_kind(schedule_kind)
        && time_of_day.is_none_or(|value| valid_time_of_day(value))
        && quiet_start.is_none_or(|value| valid_time_of_day(value))
        && quiet_end.is_none_or(|value| valid_time_of_day(value))
        && notify_policy.is_none_or(|value| valid_notify_policy(value))
}

fn action_shape_valid(action: &HubBotAction) -> bool {
    match action {
        HubBotAction::SearchMessages { query, .. } => nonblank(query),
        HubBotAction::StartBackgroundJob { title, prompt, .. } => {
            nonblank(title) && nonblank(prompt)
        }
        HubBotAction::MessageBackgroundJob { job_id, message } => {
            positive_id(*job_id) && nonblank(message)
        }
        HubBotAction::CancelBackgroundJob { job_id, .. } => positive_id(*job_id),
        HubBotAction::CreateDecisionCard { title, .. } => nonblank(title),
        HubBotAction::SendMessageToBot { bot_id, text } => nonblank(bot_id) && nonblank(text),
        HubBotAction::BroadcastMessage { text, .. } => nonblank(text),
        HubBotAction::CreateAndAssignTask {
            title,
            bot_id,
            due_at,
            ..
        } => nonblank(title) && nonblank(bot_id) && valid_due_at(due_at.as_ref()),
        HubBotAction::UpdateTask {
            task_id,
            status,
            priority,
            due_at,
            ..
        } => {
            positive_id(*task_id)
                && status.as_deref().is_none_or(valid_task_status)
                && priority.as_deref().is_none_or(valid_task_priority)
                && valid_due_at(due_at.as_ref())
        }
        HubBotAction::ReassignTask {
            task_id, bot_id, ..
        } => positive_id(*task_id) && nonblank(bot_id),
        HubBotAction::HideTaskRoom { task_id } => positive_id(*task_id),
        HubBotAction::UpdatePeer { peer_id } | HubBotAction::InterruptPeer { peer_id, .. } => {
            nonblank(peer_id)
        }
        HubBotAction::ReconnectBot { bot_id, mode } => {
            nonblank(bot_id) && matches!(mode.as_str(), "restart" | "probe")
        }
        HubBotAction::CreateRoom { name, members, .. } => {
            nonblank(name) && members.iter().any(|member| nonblank(member))
        }
        HubBotAction::CreateRoutine {
            title,
            prompt,
            schedule_kind,
            time_of_day,
            notify_policy,
            quiet_hours_start,
            quiet_hours_end,
            ..
        } => {
            nonblank(title)
                && nonblank(prompt)
                && valid_routine_shape(
                    schedule_kind,
                    time_of_day.as_ref(),
                    quiet_hours_start.as_ref(),
                    quiet_hours_end.as_ref(),
                    notify_policy.as_ref(),
                )
        }
        HubBotAction::UpdateRoutine {
            routine_id,
            schedule_kind,
            time_of_day,
            notify_policy,
            quiet_hours_start,
            quiet_hours_end,
            ..
        } => {
            positive_id(*routine_id)
                && schedule_kind.as_deref().is_none_or(valid_schedule_kind)
                && valid_routine_shape(
                    schedule_kind.as_deref().unwrap_or("interval"),
                    time_of_day.as_ref(),
                    quiet_hours_start.as_ref(),
                    quiet_hours_end.as_ref(),
                    notify_policy.as_ref(),
                )
        }
        HubBotAction::DeleteRoutine { routine_id } | HubBotAction::RunRoutineNow { routine_id } => {
            positive_id(*routine_id)
        }
        HubBotAction::CancelMission { mission_id } => positive_id(*mission_id),
        HubBotAction::SaveSharedMemory { title, rule, .. } => nonblank(title) && nonblank(rule),
        HubBotAction::UpsertDossier {
            scope,
            title,
            summary,
            ttl,
            ..
        } => {
            nonblank(scope)
                && nonblank(title)
                && nonblank(summary)
                && ttl.is_none_or(|hours| hours > 0)
        }
        HubBotAction::SuppressFalsePositive {
            scope,
            title,
            reason,
            ttl,
            ..
        } => {
            nonblank(scope)
                && nonblank(title)
                && nonblank(reason)
                && ttl.is_none_or(|hours| hours > 0)
        }
        HubBotAction::UpdateHubSettings {
            auto_task_enabled,
            auto_split_task_enabled,
            auto_hide_completed,
            hide_completed_rooms,
        } => {
            auto_task_enabled.is_some()
                || auto_split_task_enabled.is_some()
                || auto_hide_completed.is_some()
                || hide_completed_rooms.is_some()
        }
        HubBotAction::OpsSelfAudit => true,
        HubBotAction::DecideApproval {
            approval_id,
            decision,
            note,
            selected_option,
        } => {
            positive_id(*approval_id)
                && matches!(decision.as_str(), "approve" | "reject" | "revise")
                && (decision != "revise"
                    || note.as_deref().is_some_and(|note| !note.trim().is_empty()))
                && selected_option
                    .as_deref()
                    .is_none_or(|option| !option.trim().is_empty())
        }
        _ => true,
    }
}

#[derive(Clone, Copy)]
struct GateFlags {
    confirm_before_action: bool,
    is_confirmed: bool,
    is_unattended_routine: bool,
    allow_safe_outreach: bool,
}

fn evaluate_with_gate(action: &HubBotAction, target_class: u8, gate: GateFlags) -> u8 {
    evaluate_action_gate(
        action.action_kind(),
        target_class,
        gate.confirm_before_action,
        gate.is_confirmed,
        gate.is_unattended_routine,
        gate.allow_safe_outreach,
    )
}

fn evaluate_broadcast(
    text: &str,
    target: &str,
    bot_ids: &[String],
    peers: &[PeerInfo],
    gate: GateFlags,
) -> u8 {
    if text.trim().is_empty() {
        return DECISION_DENY;
    }
    let dummy = HubBotAction::BroadcastMessage {
        text: text.to_owned(),
        target: target.to_owned(),
        bot_ids: bot_ids.to_vec(),
    };
    if !bot_ids.is_empty() {
        let mut saw_valid_agent = false;
        for target_id in bot_ids {
            let target_class = classify_target_peer(target_id, peers);
            let decision = evaluate_with_gate(&dummy, target_class, gate);
            if decision == DECISION_DENY {
                return DECISION_DENY;
            }
            saw_valid_agent |= is_assignable_agent(target_class);
        }
        if !saw_valid_agent {
            return DECISION_DENY;
        }
        return evaluate_with_gate(&dummy, TARGET_AGENT_BOT, gate);
    }
    if target != "room_all" {
        let online_only = target == "online_bots";
        let any_agent = peers.iter().any(|peer| {
            is_assignable_agent(classify_peer_info(peer))
                && (!online_only
                    || peer
                        .status
                        .as_deref()
                        .unwrap_or("online")
                        .eq_ignore_ascii_case("online"))
        });
        if !any_agent {
            return DECISION_DENY;
        }
    }
    evaluate_with_gate(&dummy, TARGET_AGENT_BOT, gate)
}

/// Evaluate one action through the shared policy gate.
///
/// The only local checks are input-shape validation and resolution of the
/// typed peer target. Eligibility, confirmation, and unattended-routine policy
/// all come directly from `hubbot_policy_core::evaluate_action_gate`.
pub fn evaluate_action(
    action: &HubBotAction,
    peers: &[PeerInfo],
    confirm_before_action: bool,
    is_confirmed: bool,
    is_unattended_routine: bool,
    allow_safe_outreach: bool,
) -> u8 {
    if !action_shape_valid(action) {
        return DECISION_DENY;
    }
    let gate = GateFlags {
        confirm_before_action,
        is_confirmed,
        is_unattended_routine,
        allow_safe_outreach,
    };
    if let HubBotAction::BroadcastMessage {
        text,
        target,
        bot_ids,
    } = action
    {
        return evaluate_broadcast(text, target, bot_ids, peers, gate);
    }
    if let HubBotAction::UpdateTask {
        assignees: Some(assignees),
        ..
    } = action
        && !assignees.is_empty()
    {
        for assignee in assignees {
            let target_class = classify_target_peer(assignee, peers);
            let decision = evaluate_with_gate(action, target_class, gate);
            if decision != DECISION_ALLOW {
                return decision;
            }
        }
    }
    let target_class = action
        .primary_target()
        .map(|target| classify_target_peer(target, peers))
        .unwrap_or(TARGET_AGENT_BOT);
    evaluate_with_gate(action, target_class, gate)
}

/// Coalesce identical bot-directed messages into one broadcast action.
///
/// The first occurrence of a repeated exact text becomes the single broadcast;
/// recipient ids are deduplicated in first-seen order. Different texts and all
/// non-message actions preserve their original positions.
pub fn coalesce_actions(actions: Vec<HubBotAction>) -> Vec<HubBotAction> {
    let mut ids_by_text: HashMap<String, Vec<String>> = HashMap::new();
    let mut repeated_texts = HashSet::new();
    for action in &actions {
        if let HubBotAction::SendMessageToBot { bot_id, text } = action {
            let normalized = text.trim().to_owned();
            if normalized.is_empty() || bot_id.trim().is_empty() {
                continue;
            }
            let recipients = ids_by_text.entry(normalized.clone()).or_default();
            if !recipients
                .iter()
                .any(|recipient| recipient.eq_ignore_ascii_case(bot_id.trim()))
            {
                recipients.push(bot_id.trim().to_owned());
            }
            if recipients.len() >= 2 {
                repeated_texts.insert(normalized);
            }
        }
    }

    let mut emitted_texts = HashSet::new();
    let mut output = Vec::new();
    for action in actions {
        if let HubBotAction::SendMessageToBot { bot_id: _, text } = &action {
            let normalized = text.trim().to_owned();
            if repeated_texts.contains(&normalized) {
                if emitted_texts.insert(normalized.clone()) {
                    output.push(HubBotAction::BroadcastMessage {
                        text: normalized.clone(),
                        target: "online_bots".to_owned(),
                        bot_ids: ids_by_text.get(&normalized).cloned().unwrap_or_default(),
                    });
                }
                continue;
            }
        }
        output.push(action);
    }
    output
}

fn clip_chars(text: &str, max_chars: usize) -> String {
    let normalized = text.split_whitespace().collect::<Vec<_>>().join(" ");
    if normalized.chars().count() <= max_chars {
        return normalized;
    }
    let mut clipped = normalized
        .chars()
        .take(max_chars.saturating_sub(1))
        .collect::<String>();
    clipped.push('…');
    clipped
}

fn peer_label_for(target: &str, peers: &[PeerInfo]) -> String {
    resolve_peer(target, peers)
        .map(PeerInfo::display_label)
        .unwrap_or_else(|| target.trim().to_owned())
}

fn joined_labels(targets: &[String], peers: &[PeerInfo]) -> String {
    targets
        .iter()
        .map(|target| peer_label_for(target, peers))
        .collect::<Vec<_>>()
        .join(", ")
}

/// Korean label for a `decide_approval` decision token.
pub fn decision_label_kr(decision: &str) -> String {
    match decision {
        "approve" => "승인".to_owned(),
        "reject" => "거절".to_owned(),
        "revise" => "수정 요청".to_owned(),
        other => other.to_owned(),
    }
}

/// Resolve a raw internal requester id against known peers, preferring the
/// human-readable display name or alias so user-facing previews never print
/// raw peer ids when a readable name exists.
pub(crate) fn resolve_requester_display_label(raw_id: &str, peers: &[PeerInfo]) -> Option<String> {
    let raw_id = raw_id.trim();
    if raw_id.is_empty() {
        return None;
    }
    peers
        .iter()
        .find(|peer| peer.id == raw_id)
        .and_then(|peer| {
            [&peer.display_name, &peer.alias, &peer.name]
                .into_iter()
                .flatten()
                .map(|value| value.trim())
                .find(|value| !value.is_empty())
                .map(str::to_owned)
        })
}

/// Resolve a raw room id against the broker's room rows, preferring the
/// room's name/title/label. `direct:`/`peer:` references never leak: they
/// degrade to a generic 1:1 label even when no matching room row exists.
pub(crate) fn resolve_room_display_label(raw_id: &str, rooms: &[Value]) -> String {
    let raw = raw_id.trim();
    if raw.is_empty() {
        return String::new();
    }
    if raw.starts_with("direct:") || raw.starts_with("peer:") {
        return "1:1 대화방".to_owned();
    }
    rooms
        .iter()
        .find(|room| {
            room.get("id")
                .and_then(Value::as_str)
                .map(str::trim)
                .is_some_and(|id| id == raw)
        })
        .and_then(|room| {
            ["name", "title", "label"].into_iter().find_map(|key| {
                room.get(key)
                    .and_then(Value::as_str)
                    .map(str::trim)
                    .filter(|value| !value.is_empty())
                    .map(str::to_owned)
            })
        })
        .unwrap_or_else(|| raw.to_owned())
}

/// Sanitized human-readable fields of one pending-approval entry.
///
/// Never exposes a raw `direct:<id>` room reference: a label/name is used
/// when present, and a bare `direct:`/`peer:` id degrades to a generic label.
fn pending_approval_view(entry: &Value, peers: &[PeerInfo], rooms: &[Value]) -> Value {
    fn str_field(entry: &Value, keys: &[&str]) -> Option<String> {
        keys.iter().find_map(|key| {
            entry
                .get(*key)
                .and_then(Value::as_str)
                .map(str::trim)
                .filter(|value| !value.is_empty())
                .map(str::to_owned)
        })
    }
    let title = str_field(entry, &["title", "card_title"]).unwrap_or_default();
    let requester = str_field(
        entry,
        &[
            "requester_alias",
            "requester_name",
            "requester_display_name",
        ],
    )
    .or_else(|| {
        str_field(entry, &["requester_id"])
            .and_then(|raw| resolve_requester_display_label(&raw, peers))
    })
    .or_else(|| str_field(entry, &["requester_id"]))
    .unwrap_or_default();
    let room = match str_field(entry, &["source_room_label", "source_room_name"]) {
        Some(label) => label,
        None => str_field(entry, &["source_room_id", "room_id"])
            .map(|raw| resolve_room_display_label(&raw, rooms))
            .unwrap_or_default(),
    };
    let summary = str_field(entry, &["summary"]).unwrap_or_default();
    let options: Vec<String> = entry
        .get("options")
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(|item| {
                    item.as_str().map(str::to_owned).or_else(|| {
                        item.get("label")
                            .or_else(|| item.get("text"))
                            .and_then(Value::as_str)
                            .map(str::to_owned)
                    })
                })
                .collect()
        })
        .unwrap_or_default();
    let status = str_field(entry, &["status"]).unwrap_or_else(|| "pending".to_owned());
    let mut map = Map::new();
    map.insert(
        "id".to_owned(),
        entry.get("id").cloned().unwrap_or(Value::Null),
    );
    map.insert("title".to_owned(), Value::String(title));
    map.insert("requester".to_owned(), Value::String(requester));
    map.insert("source_room".to_owned(), Value::String(room));
    map.insert("summary".to_owned(), Value::String(summary));
    map.insert(
        "options".to_owned(),
        Value::Array(options.into_iter().map(Value::String).collect()),
    );
    map.insert("status".to_owned(), Value::String(status));
    Value::Object(map)
}

/// Pending-approval entries that are still undecided.
fn pending_approval_entries(ctx: Option<&BrokerContext>) -> Vec<Value> {
    ctx.map(|ctx| {
        ctx.pending_approvals
            .iter()
            .filter(|entry| {
                entry
                    .get("status")
                    .and_then(Value::as_str)
                    .unwrap_or("pending")
                    .eq_ignore_ascii_case("pending")
            })
            .cloned()
            .collect()
    })
    .unwrap_or_default()
}

fn pending_approval_by_id(
    ctx: Option<&BrokerContext>,
    approval_id: i64,
    peers: &[PeerInfo],
    rooms: &[Value],
) -> Option<Value> {
    pending_approval_entries(ctx)
        .into_iter()
        .map(|entry| pending_approval_view(&entry, peers, rooms))
        .find(|entry| {
            entry
                .get("id")
                .and_then(Value::as_i64)
                .is_some_and(|id| id == approval_id)
        })
}

/// Human-readable one-line summary for a staged action.
pub fn action_summary(action: &HubBotAction, peers: &[PeerInfo]) -> String {
    action_summary_with_context(action, peers, None)
}

/// Context-aware summary: `DecideApproval` gains the pending card's title
/// and a Korean decision label when the card is visible in `ctx`.
pub fn action_summary_with_context(
    action: &HubBotAction,
    peers: &[PeerInfo],
    ctx: Option<&BrokerContext>,
) -> String {
    if let HubBotAction::DecideApproval {
        approval_id,
        decision,
        ..
    } = action
    {
        let kr_decision = decision_label_kr(decision);
        let rooms: &[Value] = ctx.map(|ctx| ctx.rooms.as_slice()).unwrap_or(&[]);
        let title = pending_approval_by_id(ctx, *approval_id, peers, rooms).and_then(|entry| {
            entry
                .get("title")
                .and_then(Value::as_str)
                .filter(|value| !value.trim().is_empty())
                .map(|value| clip_chars(value, 60))
        });
        return match title {
            Some(title) => {
                format!("승인 카드 #{approval_id} 「{title}」을(를) {kr_decision}합니다")
            }
            None => format!("승인 카드 #{approval_id}을(를) {kr_decision}합니다"),
        };
    }
    action_summary_plain(action, peers)
}

fn action_summary_plain(action: &HubBotAction, peers: &[PeerInfo]) -> String {
    match action {
        HubBotAction::ListPeers => "피어 상태를 조회합니다".to_owned(),
        HubBotAction::ListRooms { .. } => "채팅방 목록을 조회합니다".to_owned(),
        HubBotAction::ReadRoomMessages { room_id, peer, .. } => {
            let target = room_id.as_deref().or(peer.as_deref()).unwrap_or("현재 방");
            format!("{}의 최근 메시지를 읽습니다", peer_label_for(target, peers))
        }
        HubBotAction::SearchMessages { query, .. } => {
            format!("메시지에서 '{}'을(를) 검색합니다", clip_chars(query, 40))
        }
        HubBotAction::FleetHealthAudit => "호스트·봇 인프라 건강을 감사합니다".to_owned(),
        HubBotAction::ListTasks { .. } => "업무 목록을 조회합니다".to_owned(),
        HubBotAction::ListRoutines => "예약 루틴 목록을 조회합니다".to_owned(),
        HubBotAction::ListMemories => "공유 운영 메모리를 조회합니다".to_owned(),
        HubBotAction::ListPendingApprovals => "대기 중인 승인 카드 목록을 조회합니다".to_owned(),
        HubBotAction::ListBackgroundJobs { .. } => "백그라운드 작업 목록을 조회합니다".to_owned(),
        HubBotAction::StartBackgroundJob { title, .. } => {
            format!(
                "백그라운드 작업 '{}'을(를) 시작합니다",
                clip_chars(title, 60)
            )
        }
        HubBotAction::MessageBackgroundJob { job_id, .. } => {
            format!("백그라운드 작업 #{job_id}에 후속 지시를 보냅니다")
        }
        HubBotAction::CancelBackgroundJob { job_id, .. } => {
            format!("백그라운드 작업 #{job_id}을(를) 취소합니다")
        }
        HubBotAction::CreateDecisionCard { title, .. } => {
            format!("결정 카드 '{}'을(를) 올립니다", clip_chars(title, 60))
        }
        HubBotAction::SendMessageToBot { bot_id, text } => format!(
            "{}에게 메시지를 보냅니다: {}",
            peer_label_for(bot_id, peers),
            clip_chars(text, 80)
        ),
        HubBotAction::BroadcastMessage {
            text,
            target,
            bot_ids,
        } => {
            let audience = if bot_ids.is_empty() {
                match target.as_str() {
                    "room_all" => "전체 공용방".to_owned(),
                    "all_bots" => "전체 에이전트 봇".to_owned(),
                    _ => "온라인 에이전트 봇".to_owned(),
                }
            } else {
                format!("{}명의 에이전트 봇", bot_ids.len())
            };
            format!(
                "{audience}에게 같은 메시지를 보냅니다: {}",
                clip_chars(text, 80)
            )
        }
        HubBotAction::CreateAndAssignTask {
            title,
            bot_id,
            due_at,
            ..
        } => {
            let mut summary = format!(
                "업무 '{}'을(를) {}에게 배정합니다",
                clip_chars(title, 60),
                peer_label_for(bot_id, peers)
            );
            if let Some(due_at) = due_at.as_deref().filter(|value| !value.trim().is_empty()) {
                summary.push_str(&format!(" (마감 {due_at})"));
            }
            summary
        }
        HubBotAction::UpdateTask { task_id, .. } => format!("업무 #{task_id}을(를) 수정합니다"),
        HubBotAction::ReassignTask {
            task_id, bot_id, ..
        } => format!(
            "업무 #{task_id}을(를) {}에게 재배정합니다",
            peer_label_for(bot_id, peers)
        ),
        HubBotAction::HideTaskRoom { task_id } => {
            format!("완료된 업무방 #{task_id}을(를) 숨깁니다")
        }
        HubBotAction::HideDoneTaskRooms => "완료된 업무방을 모두 숨깁니다".to_owned(),
        HubBotAction::UpdatePeer { peer_id } => format!(
            "{}의 원격 업데이트를 요청합니다",
            peer_label_for(peer_id, peers)
        ),
        HubBotAction::InterruptPeer { peer_id, .. } => format!(
            "{}의 현재 실행을 중단합니다",
            peer_label_for(peer_id, peers)
        ),
        HubBotAction::ReconnectBot { bot_id, mode } => format!(
            "{}의 연결을 {}합니다",
            peer_label_for(bot_id, peers),
            if mode == "probe" {
                "점검"
            } else {
                "재시작"
            }
        ),
        HubBotAction::CreateRoom { name, members, .. } => format!(
            "그룹방 '{}'을(를) 만들고 {}명을 초대합니다",
            clip_chars(name, 50),
            members.len()
        ),
        HubBotAction::CreateRoutine {
            title,
            schedule_kind,
            ..
        } => {
            format!(
                "{} 루틴 '{}'을(를) 예약합니다",
                schedule_kind,
                clip_chars(title, 60)
            )
        }
        HubBotAction::UpdateRoutine { routine_id, .. } => {
            format!("루틴 #{routine_id}을(를) 수정합니다")
        }
        HubBotAction::DeleteRoutine { routine_id } => {
            format!("루틴 #{routine_id}을(를) 삭제합니다")
        }
        HubBotAction::RunRoutineNow { routine_id } => {
            format!("루틴 #{routine_id}을(를) 즉시 실행합니다")
        }
        HubBotAction::CancelMission { mission_id } => {
            format!("미션 #{mission_id}을(를) 취소합니다")
        }
        HubBotAction::SaveSharedMemory { title, .. } => {
            format!(
                "공유 운영 규칙 '{}'을(를) 저장합니다",
                clip_chars(title, 60)
            )
        }
        HubBotAction::OpsSelfAudit => "오퍼레이션 자가 감사를 실행합니다".to_owned(),
        HubBotAction::UpsertDossier { scope, title, .. } => {
            format!(
                "프로젝트 브리프 '{}'({})을(를) 갱신합니다",
                clip_chars(title, 60),
                clip_chars(scope, 40)
            )
        }
        HubBotAction::SuppressFalsePositive { scope, title, .. } => {
            format!(
                "오탐 억제 규칙 '{}'({})을(를) 등록합니다",
                clip_chars(title, 60),
                clip_chars(scope, 40)
            )
        }
        HubBotAction::UpdateHubSettings { .. } => "허브 운영 설정을 변경합니다".to_owned(),
        HubBotAction::DecideApproval {
            approval_id,
            decision,
            ..
        } => format!("승인 카드 #{approval_id}을(를) {decision} 결정합니다"),
    }
}
/// Detailed confirmation preview lines for one action.
pub fn action_preview_lines(action: &HubBotAction, peers: &[PeerInfo]) -> Vec<String> {
    action_preview_lines_with_context(action, peers, None)
}

/// Context-aware confirmation preview: a `DecideApproval` on a known pending
/// card renders the full card (title, requester, room label, summary,
/// options) plus the Korean decision label, never a raw `direct:<id>`.
pub fn action_preview_lines_with_context(
    action: &HubBotAction,
    peers: &[PeerInfo],
    ctx: Option<&BrokerContext>,
) -> Vec<String> {
    if let HubBotAction::DecideApproval {
        approval_id,
        decision,
        note,
        selected_option,
    } = action
    {
        let kr_decision = decision_label_kr(decision);
        let rooms: &[Value] = ctx.map(|ctx| ctx.rooms.as_slice()).unwrap_or(&[]);
        let mut lines = vec![action_summary_with_context(action, peers, ctx)];
        if let Some(entry) = pending_approval_by_id(ctx, *approval_id, peers, rooms) {
            for (key, label) in [
                ("title", "카드 제목"),
                ("requester", "요청자"),
                ("source_room", "관련 방"),
                ("summary", "요약"),
            ] {
                if let Some(value) = entry
                    .get(key)
                    .and_then(Value::as_str)
                    .filter(|value| !value.trim().is_empty())
                {
                    lines.push(format!("{label}: {}", clip_chars(value, 180)));
                }
            }
            if let Some(options) = entry.get("options").and_then(Value::as_array) {
                let joined = options
                    .iter()
                    .filter_map(Value::as_str)
                    .filter(|value| !value.trim().is_empty())
                    .map(str::to_owned)
                    .collect::<Vec<_>>()
                    .join(" / ");
                if !joined.is_empty() {
                    lines.push(format!("선택지: {joined}"));
                }
            }
        }
        lines.push(format!("결정: {kr_decision}"));
        if let Some(option) = selected_option
            .as_deref()
            .filter(|value| !value.trim().is_empty())
        {
            lines.push(format!("선택 항목: {}", clip_chars(option, 120)));
        }
        if let Some(note) = note.as_deref().filter(|value| !value.trim().is_empty()) {
            lines.push(format!("메모: {}", clip_chars(note, 120)));
        }
        return lines;
    }
    let lines = vec![action_summary_with_context(action, peers, ctx)];
    action_preview_lines_plain(action, peers, lines)
}

fn action_preview_lines_plain(
    action: &HubBotAction,
    peers: &[PeerInfo],
    mut lines: Vec<String>,
) -> Vec<String> {
    match action {
        HubBotAction::SendMessageToBot { bot_id, .. } => {
            lines.push(format!("대상: {}", peer_label_for(bot_id, peers)));
        }
        HubBotAction::BroadcastMessage { bot_ids, .. } if !bot_ids.is_empty() => {
            lines.push(format!("수신 봇: {}", joined_labels(bot_ids, peers)));
        }
        HubBotAction::CreateAndAssignTask {
            bot_id,
            description,
            ..
        } => {
            lines.push(format!("담당: {}", peer_label_for(bot_id, peers)));
            if let Some(description) = description
                .as_deref()
                .filter(|value| !value.trim().is_empty())
            {
                lines.push(format!("완료 기준: {}", clip_chars(description, 120)));
            }
        }
        HubBotAction::UpdateTask {
            status,
            priority,
            due_at,
            assignees,
            ..
        } => {
            if let Some(status) = status {
                lines.push(format!("상태: {status}"));
            }
            if let Some(priority) = priority {
                lines.push(format!("우선순위: {priority}"));
            }
            if let Some(due_at) = due_at {
                lines.push(format!(
                    "마감: {}",
                    if due_at.trim().is_empty() {
                        "해제"
                    } else {
                        due_at
                    }
                ));
            }
            if let Some(assignees) = assignees {
                lines.push(format!("담당: {}", joined_labels(assignees, peers)));
            }
        }
        HubBotAction::ReassignTask { bot_id, .. } => {
            lines.push(format!("새 담당: {}", peer_label_for(bot_id, peers)));
        }
        HubBotAction::CreateRoutine {
            prompt,
            schedule_kind,
            interval_minutes,
            time_of_day,
            ..
        } => {
            lines.push(format!("주기: {schedule_kind}"));
            if let Some(interval) = interval_minutes {
                lines.push(format!("간격: {interval}분"));
            }
            if let Some(time) = time_of_day {
                lines.push(format!("시각: {time}"));
            }
            lines.push(format!("지시: {}", clip_chars(prompt, 120)));
        }
        HubBotAction::DecideApproval { .. } => {}
        HubBotAction::UpsertDossier {
            summary,
            source_message_id,
            ttl,
            ..
        } => {
            lines.push(format!("요약: {}", clip_chars(summary, 120)));
            if let Some(id) = source_message_id {
                lines.push(format!("출처 메시지: #{id}"));
            }
            lines.push(format!("유효 시간: {}시간", ttl.unwrap_or(48)));
        }
        HubBotAction::SuppressFalsePositive {
            reason,
            source_message_id,
            ttl,
            ..
        } => {
            lines.push(format!("근거: {}", clip_chars(reason, 120)));
            if let Some(id) = source_message_id {
                lines.push(format!("출처 메시지: #{id}"));
            }
            lines.push(format!("억제 유지: {}시간", ttl.unwrap_or(24)));
        }
        HubBotAction::UpdateHubSettings {
            auto_task_enabled,
            auto_split_task_enabled,
            auto_hide_completed,
            hide_completed_rooms,
        } => {
            let mut changes = Vec::new();
            if let Some(value) = auto_task_enabled {
                changes.push(format!("자동 업무 생성={value}"));
            }
            if let Some(value) = auto_split_task_enabled {
                changes.push(format!("자동 업무방 분리={value}"));
            }
            if let Some(value) = auto_hide_completed {
                changes.push(format!("완료 업무방 자동 숨김={value}"));
            }
            if let Some(value) = hide_completed_rooms {
                changes.push(format!("완료 업무방 숨김={value}"));
            }
            lines.push(format!("변경: {}", changes.join(" · ")));
        }
        _ => {}
    }
    lines
}

fn host_children_labels(host: &PeerInfo, peers: &[PeerInfo]) -> Vec<String> {
    peers
        .iter()
        .filter(|peer| {
            peer.host_id
                .as_deref()
                .is_some_and(|host_id| host_id == host.id)
                && is_assignable_agent(classify_peer_info(peer))
        })
        .map(PeerInfo::display_label)
        .collect()
}

/// Explain a policy denial without exposing internal identifiers.
pub fn denial_message(action: &HubBotAction, peers: &[PeerInfo]) -> String {
    if let Some(target) = action.primary_target() {
        let target_class = classify_target_peer(target, peers);
        let label = peer_label_for(target, peers);
        if target_class == TARGET_HOST
            && matches!(
                action,
                HubBotAction::SendMessageToBot { .. }
                    | HubBotAction::CreateAndAssignTask { .. }
                    | HubBotAction::ReassignTask { .. }
            )
        {
            let children = resolve_peer(target, peers)
                .map(|host| host_children_labels(host, peers))
                .unwrap_or_default();
            let child_hint = if children.is_empty() {
                String::new()
            } else {
                format!(
                    " 대신 아래 에이전트 봇을 사용하세요: {}.",
                    children.join(", ")
                )
            };
            return format!(
                "⛔ {label}은(는) 서버·실행 환경 호스트라 업무 배정·대화 대상이 아닙니다.{child_hint}"
            );
        }
        if target_class == TARGET_HUMAN {
            return format!("⛔ {label}은(는) 사람 계정이라 자동 제어 대상이 아닙니다.");
        }
        if target_class == TARGET_HUBBOT {
            return "⛔ 허브봇 자신은 작업 대상이 아닙니다.".to_owned();
        }
        if target_class == TARGET_UNKNOWN {
            return format!("⛔ 대상({target})을(를) 찾을 수 없습니다.");
        }
    }
    if let HubBotAction::BroadcastMessage { .. } = action {
        return "⛔ 메시지를 받을 수 있는 실제 에이전트 봇이 없습니다.".to_owned();
    }
    if let HubBotAction::DecideApproval { decision, note, .. } = action
        && decision == "revise"
        && note.as_deref().unwrap_or_default().trim().is_empty()
    {
        return "⛔ 수정 지시(revise)에는 어떤 점을 고칠지 메모(note)가 필요합니다.".to_owned();
    }
    "⛔ 이 작업은 현재 운영 정책상 허용되지 않습니다.".to_owned()
}

/// Structured result returned by every broker/job execution.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct ActionExecutionResult {
    pub ok: bool,
    pub message: String,
    pub data: Value,
}

impl ActionExecutionResult {
    fn success(message: impl Into<String>, data: Value) -> Self {
        Self {
            ok: true,
            message: message.into(),
            data,
        }
    }

    fn failure(message: impl Into<String>) -> Self {
        Self {
            ok: false,
            message: message.into(),
            data: Value::Null,
        }
    }

    fn failure_with_data(message: impl Into<String>, data: Value) -> Self {
        Self {
            ok: false,
            message: message.into(),
            data,
        }
    }
}

/// Future engine integration seam for background-job actions.
///
/// `WorkSessionPool` is synchronous and durable, so this trait is intentionally
/// object-safe and synchronous. `engine.rs` can adapt the pool without changing
/// this module or its public execution function.
pub trait JobActionHandler: Send + Sync {
    fn list_background_jobs(&self, status: Option<&str>, limit: usize) -> Result<Value, String>;
    fn start_background_job(
        &self,
        title: &str,
        prompt: &str,
        allow_safe_outreach: bool,
    ) -> Result<Value, String>;
    fn message_background_job(&self, job_id: i64, message: &str) -> Result<Value, String>;
    fn cancel_background_job(&self, job_id: i64, reason: Option<&str>) -> Result<Value, String>;
}

fn broker_error(action: &str, error: BrokerError) -> ActionExecutionResult {
    ActionExecutionResult::failure(format!("{action} 실행 실패: {error}"))
}

fn unavailable(action: &str) -> ActionExecutionResult {
    ActionExecutionResult::failure(format!(
        "{action}은(는) 현재 Rust 브로커 클라이언트 표면에 아직 연결되지 않았습니다."
    ))
}

fn clamp_limit(value: Option<u32>, default: u32, max: u32) -> u32 {
    value.unwrap_or(default).clamp(1, max)
}

fn put_opt_string(map: &mut Map<String, Value>, key: &str, value: Option<&String>) {
    if let Some(value) = value {
        map.insert(key.to_owned(), Value::String(value.clone()));
    }
}

fn put_opt_u32(map: &mut Map<String, Value>, key: &str, value: Option<u32>) {
    if let Some(value) = value {
        map.insert(key.to_owned(), json!(value));
    }
}

fn put_opt_bool(map: &mut Map<String, Value>, key: &str, value: Option<bool>) {
    if let Some(value) = value {
        map.insert(key.to_owned(), Value::Bool(value));
    }
}

fn put_string_list(map: &mut Map<String, Value>, key: &str, values: &[String]) {
    map.insert(
        key.to_owned(),
        Value::Array(values.iter().cloned().map(Value::String).collect()),
    );
}

fn message_id_from_response(response: &Value) -> Value {
    response
        .get("message_id")
        .or_else(|| response.get("id"))
        .cloned()
        .unwrap_or(Value::Null)
}

fn resolve_room_target(
    room_id: Option<&String>,
    peer: Option<&String>,
    peers: &[PeerInfo],
) -> Option<String> {
    if let Some(room_id) = room_id
        .map(|value| value.trim())
        .filter(|value| !value.is_empty())
    {
        return Some(room_id.to_owned());
    }
    let target = peer?.trim();
    if target.is_empty() {
        return None;
    }
    let lower = target.to_ascii_lowercase();
    if lower == "all"
        || lower.starts_with("grp:")
        || lower.starts_with("task:")
        || lower.starts_with("direct:")
        || lower.starts_with("peer:")
    {
        return Some(target.to_owned());
    }
    if lower == HUBBOT_ID || lower == HUBBOT_ROOM_ID {
        return Some(HUBBOT_ROOM_ID.to_owned());
    }
    resolve_peer(target, peers).map(|peer| format!("direct:{}", peer.id))
}

fn resolve_peer_id(target: &str, peers: &[PeerInfo]) -> String {
    resolve_peer(target, peers)
        .map(|peer| peer.id.clone())
        .unwrap_or_else(|| target.trim().to_owned())
}

fn message_hit(message: &Value, peers: &[PeerInfo]) -> Value {
    let from_id = message
        .get("from_id")
        .and_then(Value::as_str)
        .unwrap_or_default();
    let from_name = resolve_peer(from_id, peers)
        .map(PeerInfo::display_label)
        .or_else(|| {
            message
                .get("from_alias")
                .and_then(Value::as_str)
                .map(str::to_owned)
        })
        .unwrap_or_else(|| from_id.to_owned());
    json!({
        "id": message.get("id").and_then(Value::as_i64).unwrap_or_default(),
        "room_id": message.get("room_id").cloned().unwrap_or(Value::Null),
        "from_id": from_id,
        "from_name": from_name,
        "text": message.get("text").and_then(Value::as_str).unwrap_or_default(),
        "sent_at": message.get("sent_at").and_then(Value::as_str).unwrap_or_default(),
    })
}

fn search_messages_in_context(
    query: &str,
    room_id: Option<&str>,
    from_id: Option<&str>,
    since_hours: Option<u32>,
    limit: u32,
    ctx: &BrokerContext,
) -> Vec<Value> {
    let needle = query.trim().to_lowercase();
    if needle.is_empty() {
        return Vec::new();
    }
    let peers = parse_peer_infos(&ctx.peers);
    ctx.recent_messages
        .iter()
        .filter(|message| {
            room_id.is_none_or(|room| {
                message
                    .get("room_id")
                    .and_then(Value::as_str)
                    .is_some_and(|value| value == room)
            })
        })
        .filter(|message| {
            from_id.is_none_or(|from| {
                message
                    .get("from_id")
                    .and_then(Value::as_str)
                    .is_some_and(|value| value == from)
            })
        })
        .filter(|message| {
            since_hours.is_none_or(|hours| {
                message
                    .get("sent_at")
                    .and_then(Value::as_str)
                    .and_then(|sent_at| DateTime::parse_from_rfc3339(sent_at).ok())
                    .map(|sent_at| {
                        (Utc::now() - sent_at.with_timezone(&Utc)).num_hours() <= i64::from(hours)
                    })
                    .unwrap_or(true)
            })
        })
        .filter(|message| {
            message
                .get("text")
                .and_then(Value::as_str)
                .is_some_and(|text| text.to_lowercase().contains(&needle))
        })
        .take(limit as usize)
        .map(|message| message_hit(message, &peers))
        .collect()
}

/// Whether a broker search failure means the server-side FTS5 route is
/// unavailable (old broker without the route, or a transport-level failure)
/// and the local in-context fallback should be used instead.
fn broker_search_unavailable(error: &BrokerError) -> bool {
    match error {
        BrokerError::Transport(_) => true,
        BrokerError::Status { status, .. } => matches!(*status, 404 | 405 | 501 | 503),
        _ => false,
    }
}

fn compare_semver(left: &str, right: &str) -> i32 {
    fn parts(value: &str) -> Vec<u64> {
        value
            .trim()
            .trim_start_matches('v')
            .split('+')
            .next()
            .unwrap_or_default()
            .split('-')
            .next()
            .unwrap_or_default()
            .split('.')
            .map(|part| part.parse::<u64>().unwrap_or(0))
            .collect()
    }
    let left_parts = parts(left);
    let right_parts = parts(right);
    for index in 0..3 {
        let left = left_parts.get(index).copied().unwrap_or(0);
        let right = right_parts.get(index).copied().unwrap_or(0);
        if left > right {
            return 1;
        }
        if left < right {
            return -1;
        }
    }
    0
}

fn parse_time(value: Option<&str>) -> Option<DateTime<Utc>> {
    value
        .and_then(|value| DateTime::parse_from_rfc3339(value).ok())
        .map(|time| time.with_timezone(&Utc))
}

fn fleet_health_audit_from_context(ctx: &BrokerContext) -> Value {
    let peers = parse_peer_infos(&ctx.peers);
    let hub_version = ctx
        .briefing
        .get("hub_version")
        .or_else(|| ctx.briefing.get("version"))
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    let mut outdated = Vec::new();
    let mut offline = Vec::new();
    let mut degraded = Vec::new();
    let mut stale_working = Vec::new();
    let now = Utc::now();
    let stall_minutes = i64::from(ctx.config.stall_threshold_minutes.max(1));
    for peer in &peers {
        let class = classify_peer_info(peer);
        if peer.id.is_empty()
            || class == TARGET_HUBBOT
            || class == TARGET_HUMAN
            || peer.id == "dashboard"
        {
            continue;
        }
        let label = peer.display_label();
        if let Some(version) = peer
            .client_version
            .as_deref()
            .filter(|value| !value.trim().is_empty())
            && !hub_version.is_empty()
            && compare_semver(&hub_version, version) > 0
        {
            outdated.push(json!({
                "id": peer.id,
                "name": label,
                "client_version": version,
                "category": if class == TARGET_HOST { "host" } else { "agent_bot" },
            }));
        }
        if peer.status.as_deref().unwrap_or("online") == "offline" {
            offline.push(json!({
                "id": peer.id,
                "name": label,
                "last_seen": peer.last_seen,
            }));
            continue;
        }
        if peer
            .backend_status
            .as_deref()
            .unwrap_or_default()
            .eq_ignore_ascii_case("degraded")
        {
            degraded.push(json!({
                "id": peer.id,
                "name": label,
                "backend_error": peer.backend_error,
            }));
        }
        let activity = peer
            .activity
            .as_deref()
            .unwrap_or("idle")
            .to_ascii_lowercase();
        if matches!(activity.as_str(), "working" | "waiting") {
            let stamp = parse_time(peer.activity_updated_at.as_deref())
                .or_else(|| parse_time(peer.last_seen.as_deref()));
            if let Some(stamp) = stamp {
                let stale_minutes = (now - stamp).num_minutes();
                if stale_minutes > stall_minutes {
                    stale_working.push(json!({
                        "id": peer.id,
                        "name": label,
                        "activity_detail": peer.activity_detail,
                        "stale_minutes": stale_minutes,
                    }));
                }
            }
        }
    }
    let unregistered_hosts = Vec::<Value>::new();
    json!({
        "hub_version": hub_version,
        "outdated_peers": outdated,
        "offline_bots": offline,
        "degraded_bots": degraded,
        "stale_working_peers": stale_working,
        "unregistered_host_agents": unregistered_hosts,
    })
}

fn primary_human_id(peers: &[PeerInfo]) -> String {
    peers
        .iter()
        .find(|peer| classify_peer_info(peer) == TARGET_HUMAN && !peer.id.is_empty())
        .map(|peer| peer.id.clone())
        .unwrap_or_else(|| "dashboard".to_owned())
}

fn resolve_broadcast_recipients(
    target: &str,
    bot_ids: &[String],
    peers: &[PeerInfo],
) -> Vec<String> {
    let mut recipients = Vec::new();
    let mut push_unique = |id: String| {
        if !id.is_empty() && !recipients.iter().any(|existing| existing == &id) {
            recipients.push(id);
        }
    };
    if !bot_ids.is_empty() {
        for target_id in bot_ids {
            if let Some(peer) = resolve_peer(target_id, peers)
                && is_assignable_agent(classify_peer_info(peer))
            {
                push_unique(peer.id.clone());
            }
        }
        return recipients;
    }
    let online_only = target != "all_bots";
    for peer in peers {
        if !is_assignable_agent(classify_peer_info(peer)) {
            continue;
        }
        if online_only && peer.status.as_deref().unwrap_or("online") != "online" {
            continue;
        }
        push_unique(peer.id.clone());
    }
    recipients
}

struct RoutinePayloadFields<'a> {
    title: Option<&'a String>,
    prompt: Option<&'a String>,
    schedule_kind: Option<&'a String>,
    interval_minutes: Option<u32>,
    time_of_day: Option<&'a String>,
    days_of_week: Option<&'a [u8]>,
    timezone: Option<&'a String>,
    notify_policy: Option<&'a String>,
    allow_bot_outreach: Option<bool>,
    quiet_hours_start: Option<&'a String>,
    quiet_hours_end: Option<&'a String>,
    enabled: Option<bool>,
}

fn routine_payload(fields: RoutinePayloadFields<'_>) -> Value {
    let mut map = Map::new();
    put_opt_string(&mut map, "title", fields.title);
    put_opt_string(&mut map, "prompt", fields.prompt);
    put_opt_string(&mut map, "schedule_kind", fields.schedule_kind);
    put_opt_u32(&mut map, "interval_minutes", fields.interval_minutes);
    put_opt_string(&mut map, "time_of_day", fields.time_of_day);
    if let Some(days) = fields.days_of_week {
        map.insert(
            "days_of_week".to_owned(),
            Value::Array(days.iter().map(|day| json!(day)).collect()),
        );
    }
    put_opt_string(&mut map, "timezone", fields.timezone);
    put_opt_string(&mut map, "notify_policy", fields.notify_policy);
    put_opt_bool(&mut map, "allow_bot_outreach", fields.allow_bot_outreach);
    put_opt_string(&mut map, "quiet_hours_start", fields.quiet_hours_start);
    put_opt_string(&mut map, "quiet_hours_end", fields.quiet_hours_end);
    put_opt_bool(&mut map, "enabled", fields.enabled);
    Value::Object(map)
}

/// Pre-staging pre-flight validation for human approval decisions.
///
/// The engine calls this at the staging layer *before* asking the user
/// "실행 전 확인이 필요합니다" so an action that is guaranteed to fail the
/// broker's `human_only` guard (HTTP 403) never reaches the confirmation
/// card. Returning `Some(reason)` means: refuse upfront with this Korean
/// explanation. `None` means the action may proceed to staging/execution.
///
/// Compatibility rule: when `ctx.pending_approvals` is empty (e.g. a unit
/// test's `BrokerContext::default()`), the approval-id membership check is
/// skipped so existing callers keep working; only a non-positive id is
/// rejected regardless.
pub fn approval_preflight_error(
    action: &HubBotAction,
    ctx: &BrokerContext,
    actor_id: &str,
) -> Option<String> {
    let HubBotAction::DecideApproval {
        approval_id,
        decision,
        note,
        selected_option: _,
    } = action
    else {
        return None;
    };

    // 1. Only a verified human operator may decide approvals. The broker
    //    rejects everything else with 403 human_only, so refuse before staging
    //    instead of asking for a confirmation that can never succeed.
    let actor = actor_id.trim();
    let is_human = !actor.is_empty()
        && (actor.eq_ignore_ascii_case("dashboard")
            || parse_peer_infos(&ctx.peers).iter().any(|peer| {
                peer.id.eq_ignore_ascii_case(actor)
                    && peer
                        .role
                        .as_deref()
                        .is_some_and(|role| role.eq_ignore_ascii_case("human"))
            }));
    if !is_human {
        return Some(format!(
            "⛔ 승인 결정은 사람 운영자만 할 수 있습니다. 현재 요청자({actor})는 사람 계정이 아니어서 승인 카드 #{approval_id} 결정을 실행하지 않았습니다."
        ));
    }

    // 2. A revise decision without a concrete note is refused upfront.
    if decision == "revise" && note.as_deref().unwrap_or_default().trim().is_empty() {
        return Some(
            "⛔ 수정 요청(revise)은 구체적인 수정 사유(note)가 필요합니다. 어떤 점을 고칠지 메모와 함께 다시 요청해 주세요."
                .to_owned(),
        );
    }

    // 3. Approval id sanity against the broker's pending list (when known).
    if *approval_id <= 0 {
        return Some("⛔ 승인 카드 ID는 1 이상의 유효한 숫자여야 합니다.".to_owned());
    }
    if !ctx.pending_approvals.is_empty() {
        let matches = |entry: &Value| {
            entry
                .get("id")
                .and_then(Value::as_i64)
                .is_some_and(|id| id == *approval_id)
        };
        if let Some(entry) = ctx.pending_approvals.iter().find(|entry| matches(entry)) {
            let status = entry
                .get("status")
                .and_then(Value::as_str)
                .unwrap_or("pending")
                .to_ascii_lowercase();
            if status != "pending" {
                return Some(format!(
                    "⛔ 승인 카드 #{approval_id}은(는) 이미 {status} 상태라 더 이상 결정할 수 없습니다."
                ));
            }
        } else {
            return Some(format!(
                "⛔ 승인 카드 #{approval_id}은(는) 현재 대기 중인 승인 목록에 없습니다. 승인 카드 ID를 확인해 주세요."
            ));
        }
    }
    None
}

/// Execute an already approved broker-backed action without a job handler.
/// `actor_id` is the verified human operator id threaded from the turn
/// sender; it is only used for human-approval decisions.
pub async fn execute_broker_action(
    action: &HubBotAction,
    broker: &BrokerClient,
    ctx: &BrokerContext,
    actor_id: &str,
) -> ActionExecutionResult {
    execute_broker_action_with_jobs(action, broker, ctx, actor_id, None).await
}

/// Execute an already approved broker-backed action.
///
/// This function assumes policy evaluation and human confirmation happened in
/// the caller. It never asks the model to execute hidden policy itself.
/// `actor_id` is the verified human operator id threaded from the turn
/// sender; it is only used for human-approval decisions.
pub async fn execute_broker_action_with_jobs(
    action: &HubBotAction,
    broker: &BrokerClient,
    ctx: &BrokerContext,
    actor_id: &str,
    job_handler: Option<&dyn JobActionHandler>,
) -> ActionExecutionResult {
    let peers = parse_peer_infos(&ctx.peers);
    match action {
        HubBotAction::ListPeers => ActionExecutionResult::success(
            format!("연결된 피어 {}개를 확인했습니다.", peers.len()),
            json!({"peers": ctx.peers.clone(), "count": peers.len()}),
        ),
        HubBotAction::ListRooms { kind, q } => {
            match broker.list_rooms(kind.as_deref(), q.as_deref()).await {
                Ok(rooms) => ActionExecutionResult::success(
                    format!("채팅방 {}개를 찾았습니다.", rooms.len()),
                    json!({"rooms": rooms, "count": rooms.len()}),
                ),
                Err(error) => broker_error("채팅방 조회", error),
            }
        }
        HubBotAction::ReadRoomMessages {
            room_id,
            peer,
            limit,
        } => {
            let Some(room) = resolve_room_target(room_id.as_ref(), peer.as_ref(), &peers) else {
                return ActionExecutionResult::failure("읽을 방 또는 봇을 찾을 수 없습니다.");
            };
            let safe_limit = clamp_limit(*limit, 15, 40);
            match broker.read_room_messages(&room, Some(safe_limit)).await {
                Ok(page) => ActionExecutionResult::success(
                    format!("{}의 메시지 {}건을 읽었습니다.", room, page.messages.len()),
                    json!({
                        "room_id": room,
                        "messages": page.messages,
                        "has_more": page.has_more,
                        "next_before_id": page.next_before_id,
                    }),
                ),
                Err(error) => broker_error("방 메시지 조회", error),
            }
        }
        HubBotAction::SearchMessages {
            query,
            room_id,
            from_id,
            since_hours,
            limit,
        } => {
            let safe_limit = clamp_limit(*limit, 15, 40);
            match broker
                .search_messages(
                    query,
                    room_id.as_deref(),
                    from_id.as_deref(),
                    *since_hours,
                    Some(safe_limit),
                )
                .await
            {
                Ok(hits) => ActionExecutionResult::success(
                    format!("메시지 검색 결과 {}건을 찾았습니다.", hits.len()),
                    json!({"hits": hits, "count": hits.len(), "source": "broker_fts5"}),
                ),
                Err(error) if broker_search_unavailable(&error) => {
                    // Broker FTS5 unavailable (old broker or offline test):
                    // fall back to the local recent-context search.
                    let hits = search_messages_in_context(
                        query,
                        room_id.as_deref(),
                        from_id.as_deref(),
                        *since_hours,
                        safe_limit,
                        ctx,
                    );
                    ActionExecutionResult::success(
                        format!("메시지 검색 결과 {}건을 찾았습니다.", hits.len()),
                        json!({
                            "hits": hits,
                            "count": hits.len(),
                            "source": "context_fallback"
                        }),
                    )
                }
                Err(error) => broker_error("메시지 검색", error),
            }
        }
        HubBotAction::FleetHealthAudit => {
            let audit = fleet_health_audit_from_context(ctx);
            let counts = [
                audit["outdated_peers"].as_array().map_or(0, Vec::len),
                audit["offline_bots"].as_array().map_or(0, Vec::len),
                audit["degraded_bots"].as_array().map_or(0, Vec::len),
                audit["stale_working_peers"].as_array().map_or(0, Vec::len),
            ];
            ActionExecutionResult::success(
                format!(
                    "인프라 감사 완료: 구버전 {}·오프라인 {}·degraded {}·정체 {}",
                    counts[0], counts[1], counts[2], counts[3]
                ),
                json!({"audit": audit}),
            )
        }
        HubBotAction::ListTasks {
            bot_id,
            status,
            limit,
        } => {
            match broker
                .list_tasks(
                    Some(clamp_limit(*limit, 200, 500)),
                    status.as_deref(),
                    bot_id.as_deref(),
                )
                .await
            {
                Ok(list) => ActionExecutionResult::success(
                    format!("업무 {}건을 확인했습니다.", list.tasks.len()),
                    json!({
                        "tasks": list.tasks,
                        "counts": list.counts,
                        "auto_task_enabled": list.auto_task_enabled,
                    }),
                ),
                Err(error) => broker_error("업무 조회", error),
            }
        }
        HubBotAction::ListRoutines => match broker.list_routines().await {
            Ok(routines) => ActionExecutionResult::success(
                format!("예약 루틴 {}개를 확인했습니다.", routines.len()),
                json!({"routines": routines, "count": routines.len()}),
            ),
            Err(error) => broker_error("루틴 조회", error),
        },
        HubBotAction::ListMemories => match broker.list_memories().await {
            Ok(memories) => ActionExecutionResult::success(
                format!("공유 메모리 {}개를 확인했습니다.", memories.len()),
                json!({"memories": memories, "count": memories.len()}),
            ),
            Err(error) => broker_error("메모리 조회", error),
        },
        HubBotAction::ListPendingApprovals => {
            let approvals = pending_approval_entries(Some(ctx))
                .iter()
                .map(|entry| pending_approval_view(entry, &peers, &ctx.rooms))
                .collect::<Vec<_>>();
            let count = approvals.len();
            ActionExecutionResult::success(
                if count == 0 {
                    "대기 중인 승인 카드가 없습니다.".to_owned()
                } else {
                    format!("대기 중인 승인 카드 {count}개를 확인했습니다.")
                },
                json!({"approvals": approvals, "count": count}),
            )
        }
        HubBotAction::ListBackgroundJobs { status, limit } => {
            let Some(handler) = job_handler else {
                return ActionExecutionResult::failure(
                    "백그라운드 작업 실행기가 아직 연결되지 않았습니다.",
                );
            };
            match handler
                .list_background_jobs(status.as_deref(), clamp_limit(*limit, 20, 100) as usize)
            {
                Ok(data) => ActionExecutionResult::success("백그라운드 작업을 확인했습니다.", data),
                Err(message) => ActionExecutionResult::failure(message),
            }
        }
        HubBotAction::StartBackgroundJob {
            title,
            prompt,
            allow_safe_outreach,
        } => {
            let Some(handler) = job_handler else {
                return ActionExecutionResult::failure(
                    "백그라운드 작업 실행기가 아직 연결되지 않았습니다.",
                );
            };
            match handler.start_background_job(title, prompt, allow_safe_outreach.unwrap_or(false))
            {
                Ok(data) => ActionExecutionResult::success(
                    format!(
                        "백그라운드 작업 '{}'을(를) 시작했습니다.",
                        clip_chars(title, 60)
                    ),
                    data,
                ),
                Err(message) => ActionExecutionResult::failure(message),
            }
        }
        HubBotAction::MessageBackgroundJob { job_id, message } => {
            let Some(handler) = job_handler else {
                return ActionExecutionResult::failure(
                    "백그라운드 작업 실행기가 아직 연결되지 않았습니다.",
                );
            };
            match handler.message_background_job(*job_id, message) {
                Ok(data) => ActionExecutionResult::success(
                    format!("백그라운드 작업 #{job_id}에 후속 지시를 전달했습니다."),
                    data,
                ),
                Err(message) => ActionExecutionResult::failure(message),
            }
        }
        HubBotAction::CancelBackgroundJob { job_id, reason } => {
            let Some(handler) = job_handler else {
                return ActionExecutionResult::failure(
                    "백그라운드 작업 실행기가 아직 연결되지 않았습니다.",
                );
            };
            match handler.cancel_background_job(*job_id, reason.as_deref()) {
                Ok(data) => ActionExecutionResult::success(
                    format!("백그라운드 작업 #{job_id}을(를) 취소했습니다."),
                    data,
                ),
                Err(message) => ActionExecutionResult::failure(message),
            }
        }
        HubBotAction::CreateDecisionCard {
            title,
            summary,
            peer_id,
            room_id,
        } => {
            let requester = peer_id
                .as_deref()
                .map(|target| resolve_peer_id(target, &peers))
                .filter(|id| !id.is_empty())
                .unwrap_or_else(|| HUBBOT_ID.to_owned());
            let mut payload = Map::new();
            payload.insert("requester_id".to_owned(), json!(requester));
            payload.insert(
                "target_human_id".to_owned(),
                json!(primary_human_id(&peers)),
            );
            payload.insert("title".to_owned(), json!(title));
            put_opt_string(&mut payload, "summary", summary.as_ref());
            put_opt_string(&mut payload, "source_room_id", room_id.as_ref());
            match broker.create_approval(&Value::Object(payload)).await {
                Ok(value) => ActionExecutionResult::success(
                    format!("결정 카드 '{}'을(를) 올렸습니다.", clip_chars(title, 60)),
                    value,
                ),
                Err(error) => broker_error("결정 카드 생성", error),
            }
        }
        HubBotAction::SendMessageToBot { bot_id, text } => {
            let target = resolve_peer_id(bot_id, &peers);
            match broker.send_message(&target, text, None).await {
                Ok(response) => {
                    let message_id = message_id_from_response(&response);
                    ActionExecutionResult::success(
                        format!(
                            "{}에게 메시지를 보냈습니다.",
                            peer_label_for(bot_id, &peers)
                        ),
                        json!({"message_id": message_id, "to_id": target, "response": response}),
                    )
                }
                Err(error) => broker_error("봇 메시지 전송", error),
            }
        }
        HubBotAction::BroadcastMessage {
            text,
            target,
            bot_ids,
        } => {
            if target == "room_all" && bot_ids.is_empty() {
                return match broker.send_message("all", text, Some("all")).await {
                    Ok(response) => {
                        let message_id = message_id_from_response(&response);
                        ActionExecutionResult::success(
                            "전체 공용방에 메시지를 보냈습니다.",
                            json!({"message_id": message_id, "target": "room_all", "response": response}),
                        )
                    }
                    Err(error) => broker_error("전체 공용방 메시지 전송", error),
                };
            }
            let recipients = resolve_broadcast_recipients(target, bot_ids, &peers);
            if recipients.is_empty() {
                return ActionExecutionResult::failure(
                    "메시지를 받을 수 있는 실제 에이전트 봇이 없습니다.",
                );
            }
            let mut deliveries = Vec::new();
            let mut failures = Vec::new();
            for recipient in &recipients {
                match broker.send_message(recipient, text, None).await {
                    Ok(response) => deliveries.push(json!({
                        "to_id": recipient,
                        "message_id": message_id_from_response(&response),
                    })),
                    Err(error) => failures.push(json!({
                        "to_id": recipient,
                        "error": error.to_string(),
                    })),
                }
            }
            if failures.is_empty() {
                ActionExecutionResult::success(
                    format!(
                        "{}명의 에이전트 봇에게 메시지를 보냈습니다.",
                        deliveries.len()
                    ),
                    json!({"deliveries": deliveries, "count": deliveries.len()}),
                )
            } else {
                ActionExecutionResult::failure_with_data(
                    format!(
                        "{}명 전송 성공, {}명 전송 실패",
                        deliveries.len(),
                        failures.len()
                    ),
                    json!({"deliveries": deliveries, "failures": failures}),
                )
            }
        }
        HubBotAction::CreateAndAssignTask {
            title,
            description,
            bot_id,
            due_at,
        } => {
            let assignee = resolve_peer_id(bot_id, &peers);
            let mut payload = Map::new();
            payload.insert("title".to_owned(), json!(title));
            put_opt_string(&mut payload, "description", description.as_ref());
            payload.insert("assignees".to_owned(), json!([assignee]));
            payload.insert("created_by".to_owned(), json!(HUBBOT_ID));
            put_opt_string(&mut payload, "due_at", due_at.as_ref());
            match broker.create_task(&Value::Object(payload)).await {
                Ok(value) => ActionExecutionResult::success(
                    format!(
                        "업무 '{}'을(를) 생성하고 배정했습니다.",
                        clip_chars(title, 60)
                    ),
                    value,
                ),
                Err(error) => broker_error("업무 생성", error),
            }
        }
        HubBotAction::UpdateTask {
            task_id,
            title,
            status,
            priority,
            due_at,
            latest_update,
            assignees,
        } => {
            let mut payload = Map::new();
            payload.insert("by".to_owned(), json!(HUBBOT_ID));
            put_opt_string(&mut payload, "title", title.as_ref());
            put_opt_string(&mut payload, "status", status.as_ref());
            put_opt_string(&mut payload, "priority", priority.as_ref());
            put_opt_string(&mut payload, "due_at", due_at.as_ref());
            put_opt_string(&mut payload, "latest_update", latest_update.as_ref());
            if let Some(assignees) = assignees {
                let resolved = assignees
                    .iter()
                    .map(|target| resolve_peer_id(target, &peers))
                    .collect::<Vec<_>>();
                put_string_list(&mut payload, "assignees", &resolved);
            }
            match broker.update_task(*task_id, &Value::Object(payload)).await {
                Ok(value) => ActionExecutionResult::success(
                    format!("업무 #{task_id}을(를) 수정했습니다."),
                    value,
                ),
                Err(error) => broker_error("업무 수정", error),
            }
        }
        HubBotAction::ReassignTask {
            task_id,
            bot_id,
            from_bot_id,
        } => {
            let assignee = resolve_peer_id(bot_id, &peers);
            let mut payload = Map::new();
            payload.insert("by".to_owned(), json!(HUBBOT_ID));
            payload.insert("assignees".to_owned(), json!([assignee]));
            if let Some(from) = from_bot_id {
                payload.insert(
                    "from_bot_id".to_owned(),
                    json!(resolve_peer_id(from, &peers)),
                );
            }
            match broker.update_task(*task_id, &Value::Object(payload)).await {
                Ok(value) => ActionExecutionResult::success(
                    format!("업무 #{task_id}을(를) 재배정했습니다."),
                    value,
                ),
                Err(error) => broker_error("업무 재배정", error),
            }
        }
        HubBotAction::HideTaskRoom { .. } | HubBotAction::HideDoneTaskRooms => {
            unavailable("업무방 숨기기")
        }
        HubBotAction::UpdatePeer { peer_id } => {
            let target = resolve_peer_id(peer_id, &peers);
            match broker.update_peer(&target).await {
                Ok(value) => ActionExecutionResult::success(
                    format!(
                        "{}의 원격 업데이트를 요청했습니다.",
                        peer_label_for(peer_id, &peers)
                    ),
                    value,
                ),
                Err(error) => broker_error("피어 업데이트", error),
            }
        }
        HubBotAction::InterruptPeer { peer_id, reason } => {
            let target = resolve_peer_id(peer_id, &peers);
            match broker.interrupt_peer(&target, reason.as_deref()).await {
                Ok(value) => ActionExecutionResult::success(
                    format!(
                        "{}의 실행 중단을 요청했습니다.",
                        peer_label_for(peer_id, &peers)
                    ),
                    value,
                ),
                Err(error) => broker_error("피어 중단", error),
            }
        }
        HubBotAction::ReconnectBot { .. } => unavailable("봇 재연결"),
        HubBotAction::CreateRoom {
            name,
            members,
            id,
            bot_relay,
        } => {
            let resolved_members = members
                .iter()
                .map(|target| resolve_peer_id(target, &peers))
                .collect::<Vec<_>>();
            let mut payload = Map::new();
            payload.insert("name".to_owned(), json!(name));
            put_string_list(&mut payload, "members", &resolved_members);
            put_opt_string(&mut payload, "id", id.as_ref());
            payload.insert("bot_relay".to_owned(), json!(bot_relay));
            match broker.create_room(&Value::Object(payload)).await {
                Ok(value) => ActionExecutionResult::success(
                    format!("그룹방 '{}'을(를) 만들었습니다.", clip_chars(name, 50)),
                    value,
                ),
                Err(error) => broker_error("방 생성", error),
            }
        }
        HubBotAction::CreateRoutine {
            title,
            prompt,
            schedule_kind,
            interval_minutes,
            time_of_day,
            days_of_week,
            timezone,
            notify_policy,
            allow_bot_outreach,
            quiet_hours_start,
            quiet_hours_end,
        } => {
            let payload = routine_payload(RoutinePayloadFields {
                title: Some(title),
                prompt: Some(prompt),
                schedule_kind: Some(schedule_kind),
                interval_minutes: *interval_minutes,
                time_of_day: time_of_day.as_ref(),
                days_of_week: days_of_week.as_deref(),
                timezone: timezone.as_ref(),
                notify_policy: notify_policy.as_ref(),
                allow_bot_outreach: *allow_bot_outreach,
                quiet_hours_start: quiet_hours_start.as_ref(),
                quiet_hours_end: quiet_hours_end.as_ref(),
                enabled: None,
            });
            match broker.create_routine(&payload).await {
                Ok(value) => ActionExecutionResult::success(
                    format!("루틴 '{}'을(를) 등록했습니다.", clip_chars(title, 60)),
                    value,
                ),
                Err(error) => broker_error("루틴 생성", error),
            }
        }
        HubBotAction::UpdateRoutine {
            routine_id,
            title,
            prompt,
            schedule_kind,
            interval_minutes,
            time_of_day,
            days_of_week,
            timezone,
            notify_policy,
            allow_bot_outreach,
            quiet_hours_start,
            quiet_hours_end,
            enabled,
        } => {
            let payload = routine_payload(RoutinePayloadFields {
                title: title.as_ref(),
                prompt: prompt.as_ref(),
                schedule_kind: schedule_kind.as_ref(),
                interval_minutes: *interval_minutes,
                time_of_day: time_of_day.as_ref(),
                days_of_week: days_of_week.as_deref(),
                timezone: timezone.as_ref(),
                notify_policy: notify_policy.as_ref(),
                allow_bot_outreach: *allow_bot_outreach,
                quiet_hours_start: quiet_hours_start.as_ref(),
                quiet_hours_end: quiet_hours_end.as_ref(),
                enabled: *enabled,
            });
            match broker.update_routine(*routine_id, &payload).await {
                Ok(value) => ActionExecutionResult::success(
                    format!("루틴 #{routine_id}을(를) 수정했습니다."),
                    value,
                ),
                Err(error) => broker_error("루틴 수정", error),
            }
        }
        HubBotAction::DeleteRoutine { routine_id } => {
            match broker.delete_routine(*routine_id).await {
                Ok(value) => ActionExecutionResult::success(
                    format!("루틴 #{routine_id}을(를) 삭제했습니다."),
                    value,
                ),
                Err(error) => broker_error("루틴 삭제", error),
            }
        }
        HubBotAction::RunRoutineNow { routine_id } => {
            match broker.run_routine_now(*routine_id).await {
                Ok(value) => ActionExecutionResult::success(
                    format!("루틴 #{routine_id}을(를) 즉시 실행했습니다."),
                    value,
                ),
                Err(error) => broker_error("루틴 즉시 실행", error),
            }
        }
        HubBotAction::CancelMission { .. } => unavailable("미션 취소"),
        HubBotAction::SaveSharedMemory {
            title,
            rule,
            scope,
            tags,
        } => {
            let mut payload = Map::new();
            payload.insert("title".to_owned(), json!(title));
            payload.insert("rule".to_owned(), json!(rule));
            payload.insert(
                "scope".to_owned(),
                json!(scope.as_deref().unwrap_or("global")),
            );
            put_string_list(&mut payload, "tags", tags);
            match broker.save_memory(&Value::Object(payload)).await {
                Ok(value) => ActionExecutionResult::success(
                    format!(
                        "공유 운영 규칙 '{}'을(를) 저장했습니다.",
                        clip_chars(title, 60)
                    ),
                    value,
                ),
                Err(error) => broker_error("공유 메모리 저장", error),
            }
        }
        HubBotAction::OpsSelfAudit => match broker.self_audit().await {
            Ok(audit) => {
                ActionExecutionResult::success("오퍼레이션 자가 감사를 완료했습니다.", audit)
            }
            Err(error) => broker_error("오퍼레이션 자가 감사", error),
        },
        HubBotAction::UpsertDossier {
            scope,
            title,
            summary,
            source_message_id,
            ttl,
        } => {
            let mut payload = Map::new();
            payload.insert("kind".to_owned(), json!("dossier"));
            payload.insert("scope".to_owned(), json!(scope));
            payload.insert("title".to_owned(), json!(title));
            payload.insert("rule".to_owned(), json!(summary));
            if let Some(source_message_id) = source_message_id {
                payload.insert("source_message_id".to_owned(), json!(source_message_id));
            }
            payload.insert("ttl_hours".to_owned(), json!(ttl.unwrap_or(48)));
            payload.insert("upsert_by_scope".to_owned(), json!(true));
            match broker.save_memory(&Value::Object(payload)).await {
                Ok(value) => ActionExecutionResult::success(
                    format!(
                        "프로젝트 브리프 '{}'({})을(를) 갱신했습니다.",
                        clip_chars(title, 60),
                        clip_chars(scope, 40)
                    ),
                    value,
                ),
                Err(error) => broker_error("도시에 갱신", error),
            }
        }
        HubBotAction::SuppressFalsePositive {
            scope,
            title,
            reason,
            source_message_id,
            ttl,
        } => {
            let mut payload = Map::new();
            payload.insert("kind".to_owned(), json!("suppression"));
            payload.insert("scope".to_owned(), json!(scope));
            payload.insert("title".to_owned(), json!(title));
            payload.insert("rule".to_owned(), json!(reason));
            if let Some(source_message_id) = source_message_id {
                payload.insert("source_message_id".to_owned(), json!(source_message_id));
            }
            payload.insert("ttl_hours".to_owned(), json!(ttl.unwrap_or(24)));
            payload.insert("upsert_by_scope".to_owned(), json!(true));
            match broker.save_memory(&Value::Object(payload)).await {
                Ok(value) => ActionExecutionResult::success(
                    format!(
                        "오탐 억제 규칙 '{}'({})을(를) 등록했습니다.",
                        clip_chars(title, 60),
                        clip_chars(scope, 40)
                    ),
                    value,
                ),
                Err(error) => broker_error("오탐 억제 등록", error),
            }
        }
        HubBotAction::UpdateHubSettings {
            auto_task_enabled,
            auto_split_task_enabled,
            auto_hide_completed,
            hide_completed_rooms,
        } => {
            let mut payload = Map::new();
            put_opt_bool(&mut payload, "auto_task_enabled", *auto_task_enabled);
            put_opt_bool(
                &mut payload,
                "auto_split_task_enabled",
                *auto_split_task_enabled,
            );
            put_opt_bool(&mut payload, "auto_hide_completed", *auto_hide_completed);
            put_opt_bool(&mut payload, "hide_completed_rooms", *hide_completed_rooms);
            match broker.update_hub_settings(&Value::Object(payload)).await {
                Ok(value) => {
                    ActionExecutionResult::success("허브 운영 설정을 변경했습니다.", value)
                }
                Err(error) => broker_error("허브 설정 변경", error),
            }
        }
        HubBotAction::DecideApproval {
            approval_id,
            decision,
            note,
            selected_option,
        } => {
            let broker_decision = match decision.as_str() {
                "approve" => "approved",
                "reject" => "rejected",
                _ => "revised",
            };
            let actor = if actor_id.trim().is_empty() {
                // The engine layer pre-flights human identity before staging,
                // so an empty actor here means an unattended/background path
                // that policy already denies; keep the broker's human_only
                // guard authoritative by sending the bot identity as-is.
                "hubbot"
            } else {
                actor_id.trim()
            };
            match broker
                .decide_approval(
                    *approval_id,
                    broker_decision,
                    note.as_deref(),
                    actor,
                    selected_option.as_deref(),
                )
                .await
            {
                Ok(value) => ActionExecutionResult::success(
                    format!("승인 카드 #{approval_id} 결정을 기록했습니다."),
                    value,
                ),
                Err(error) => broker_error("승인 결정", error),
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{
        HubBotAction, PeerInfo, action_preview_lines, action_preview_lines_with_context,
        action_summary, action_summary_with_context, approval_preflight_error,
        classify_target_peer, coalesce_actions, denial_message, evaluate_action,
        execute_broker_action, parse_peer_infos, parse_tool_call,
    };
    use crate::broker_client::{BrokerClient, BrokerContext};
    use crate::hubbot_tool_definitions;
    use crate::test_support::{MockHttpServer, RecordedRequest};
    use chrono::Utc;
    use hubbot_policy_core::{
        DECISION_ALLOW, DECISION_DENY, DECISION_REQUIRE_CONFIRMATION, TARGET_AGENT_BOT,
        TARGET_HOST, TARGET_HUBBOT, TARGET_HUMAN, TARGET_UNKNOWN,
    };
    use serde_json::{Value, json};

    const TOKEN: &str = "tools-test-secret-token";

    fn peer_rows() -> Vec<Value> {
        vec![
            json!({
                "id": "host-1",
                "alias": "OpenBot-Host",
                "display_name": "맥 호스트",
                "kind": "openbot-host",
                "role": "host",
                "status": "online",
                "client_version": "2.0.0"
            }),
            json!({
                "id": "bot-1",
                "alias": "Hunter",
                "display_name": "헌터",
                "agent_name": "헌터",
                "kind": "openbot",
                "role": "bot",
                "peer_category": "agent_bot",
                "status": "online",
                "host_id": "host-1",
                "host_name": "맥 호스트",
                "client_version": "2.0.0"
            }),
            json!({
                "id": "bot-2",
                "alias": "Subs",
                "display_name": "섭스",
                "agent_name": "섭스",
                "kind": "openbot",
                "role": "bot",
                "peer_category": "agent_bot",
                "status": "offline",
                "host_id": "host-1",
                "host_name": "맥 호스트",
                "client_version": "2.0.0"
            }),
            json!({
                "id": "human",
                "alias": "CEO",
                "display_name": "대표",
                "role": "human",
                "peer_category": "human",
                "status": "online"
            }),
            json!({
                "id": "hubbot",
                "alias": "HubBot",
                "display_name": "허브봇",
                "kind": "hubbot",
                "status": "online"
            }),
        ]
    }

    fn peers() -> Vec<PeerInfo> {
        parse_peer_infos(&peer_rows())
    }

    fn context() -> BrokerContext {
        BrokerContext {
            peers: peer_rows(),
            briefing: json!({"hub_version": "2.0.0"}),
            ..BrokerContext::default()
        }
    }

    async fn client_and_server<F>(handler: F) -> (BrokerClient, MockHttpServer)
    where
        F: Fn(&RecordedRequest) -> (u16, Value) + Send + Sync + 'static,
    {
        let server = MockHttpServer::start(handler).await;
        let client = BrokerClient::new(&server.base_url, TOKEN).expect("client");
        (client, server)
    }

    fn send_action(target: &str, text: &str) -> HubBotAction {
        HubBotAction::SendMessageToBot {
            bot_id: target.to_owned(),
            text: text.to_owned(),
        }
    }

    fn assign_action(target: &str) -> HubBotAction {
        HubBotAction::CreateAndAssignTask {
            title: "배정 업무".to_owned(),
            description: None,
            bot_id: target.to_owned(),
            due_at: None,
        }
    }

    fn update_peer_action(target: &str) -> HubBotAction {
        HubBotAction::UpdatePeer {
            peer_id: target.to_owned(),
        }
    }

    fn interrupt_action(target: &str) -> HubBotAction {
        HubBotAction::InterruptPeer {
            peer_id: target.to_owned(),
            reason: None,
        }
    }

    fn create_routine_action(title: &str) -> HubBotAction {
        HubBotAction::CreateRoutine {
            title: title.to_owned(),
            prompt: "정기적으로 상태를 점검합니다".to_owned(),
            schedule_kind: "interval".to_owned(),
            interval_minutes: Some(30),
            time_of_day: None,
            days_of_week: None,
            timezone: None,
            notify_policy: None,
            allow_bot_outreach: None,
            quiet_hours_start: None,
            quiet_hours_end: None,
        }
    }

    fn evaluate_interactive(
        action: &HubBotAction,
        peers: &[PeerInfo],
        confirm_before_action: bool,
        is_confirmed: bool,
    ) -> u8 {
        evaluate_action(
            action,
            peers,
            confirm_before_action,
            is_confirmed,
            false,
            false,
        )
    }

    fn assert_interactive_confirmation_ladder(action: &HubBotAction, peers: &[PeerInfo]) {
        assert_eq!(
            DECISION_ALLOW,
            evaluate_interactive(action, peers, false, false),
            "{} should be allowed when confirmation is disabled",
            action.tool_name()
        );
        assert_eq!(
            DECISION_REQUIRE_CONFIRMATION,
            evaluate_interactive(action, peers, true, false),
            "{} should require confirmation before execution",
            action.tool_name()
        );
        assert_eq!(
            DECISION_ALLOW,
            evaluate_interactive(action, peers, true, true),
            "{} should be allowed after confirmation",
            action.tool_name()
        );
    }

    fn evaluate_unattended(
        action: &HubBotAction,
        peers: &[PeerInfo],
        allow_safe_outreach: bool,
    ) -> u8 {
        evaluate_action(action, peers, false, false, true, allow_safe_outreach)
    }

    #[test]
    fn target_classification_covers_all_classes_and_identity_fields() {
        let peers = peers();
        let cases = [
            ("host-1", TARGET_HOST),
            ("OpenBot-Host", TARGET_HOST),
            ("openbot-host", TARGET_HOST),
            ("맥 호스트", TARGET_HOST),
            ("bot-1", TARGET_AGENT_BOT),
            ("Hunter", TARGET_AGENT_BOT),
            ("헌터", TARGET_AGENT_BOT),
            ("human", TARGET_HUMAN),
            ("CEO", TARGET_HUMAN),
            ("대표", TARGET_HUMAN),
            ("hubbot", TARGET_HUBBOT),
            ("HubBot", TARGET_HUBBOT),
            ("direct:hubbot", TARGET_HUBBOT),
            ("missing-bot", TARGET_UNKNOWN),
            ("", TARGET_UNKNOWN),
        ];
        for (target, expected) in cases {
            assert_eq!(
                classify_target_peer(target, &peers),
                expected,
                "target {target}"
            );
        }
    }

    #[test]
    fn outreach_and_task_assignment_are_denied_on_hosts_but_gated_on_agents() {
        let peers = peers();
        for action in [
            send_action("openbot-host", "상태를 확인해 주세요"),
            assign_action("openbot-host"),
        ] {
            assert_eq!(
                DECISION_DENY,
                evaluate_interactive(&action, &peers, false, false),
                "{} must stay denied on a host",
                action.tool_name()
            );
            assert_eq!(
                DECISION_DENY,
                evaluate_interactive(&action, &peers, true, true),
                "{} must stay denied on a host even after confirmation",
                action.tool_name()
            );
        }

        for action in [
            send_action("헌터", "상태를 확인해 주세요"),
            assign_action("Hunter"),
        ] {
            assert_interactive_confirmation_ladder(&action, &peers);
        }
    }

    #[test]
    fn peer_infra_policy_allows_hosts_and_agents_but_denies_other_targets() {
        let peers = peers();
        for target in ["openbot-host", "헌터"] {
            assert_interactive_confirmation_ladder(&update_peer_action(target), &peers);
            assert_interactive_confirmation_ladder(&interrupt_action(target), &peers);
        }

        for target in ["human", "대표", "CEO", "hubbot", "HubBot", "missing-bot"] {
            for action in [update_peer_action(target), interrupt_action(target)] {
                assert_eq!(
                    DECISION_DENY,
                    evaluate_interactive(&action, &peers, true, true),
                    "{} must be denied for {target}",
                    action.tool_name()
                );
            }
        }
    }

    #[test]
    fn denial_messages_resolve_display_names_aliases_and_unknown_targets() {
        let peers = peers();
        let host_display_message = denial_message(&send_action("맥 호스트", "ping"), &peers);
        assert!(host_display_message.contains("맥 호스트"));
        assert!(host_display_message.contains("헌터"));
        assert!(host_display_message.contains("섭스"));
        assert!(host_display_message.contains("서버·실행 환경 호스트"));

        let host_alias_message = denial_message(&send_action("OpenBot-Host", "ping"), &peers);
        assert_eq!(
            host_display_message, host_alias_message,
            "alias addressing should resolve to the same user-facing host denial"
        );

        let human_display_message = denial_message(&update_peer_action("대표"), &peers);
        assert!(human_display_message.contains("대표"));
        assert!(human_display_message.contains("사람 계정"));
        let human_alias_message = denial_message(&interrupt_action("CEO"), &peers);
        assert_eq!(
            human_display_message, human_alias_message,
            "alias addressing should resolve to the same human denial"
        );

        let hubbot_message = denial_message(&update_peer_action("HubBot"), &peers);
        assert!(hubbot_message.contains("허브봇 자신"));

        let unknown_message = denial_message(&interrupt_action("missing-bot"), &peers);
        assert!(unknown_message.contains("missing-bot"));
        assert!(unknown_message.contains("찾을 수 없습니다"));
    }

    #[test]
    fn unattended_routine_allows_reads_decision_cards_and_only_preapproved_outreach() {
        let peers = peers();
        let read_actions = [
            HubBotAction::ListPeers,
            HubBotAction::ReadRoomMessages {
                room_id: Some("grp:ops".to_owned()),
                peer: None,
                limit: Some(5),
            },
            HubBotAction::CreateDecisionCard {
                title: "승인이 필요합니다".to_owned(),
                summary: None,
                peer_id: None,
                room_id: None,
            },
        ];
        for action in read_actions {
            assert_eq!(
                DECISION_ALLOW,
                evaluate_unattended(&action, &peers, false),
                "{} should remain allowed for unattended routines",
                action.tool_name()
            );
        }

        let outreach = send_action("bot-1", "루틴 확인 메시지");
        assert_eq!(
            DECISION_ALLOW,
            evaluate_unattended(&outreach, &peers, true),
            "pre-approved safe outreach should be allowed"
        );
        assert_eq!(
            DECISION_DENY,
            evaluate_unattended(&outreach, &peers, false),
            "unapproved safe outreach should stay denied"
        );
    }

    #[test]
    fn unattended_routine_blocks_task_room_infra_routine_and_approval_mutations() {
        let peers = peers();
        let blocked_actions = vec![
            assign_action("bot-1"),
            HubBotAction::UpdateTask {
                task_id: 7,
                title: None,
                status: Some("done".to_owned()),
                priority: None,
                due_at: None,
                latest_update: None,
                assignees: None,
            },
            HubBotAction::CreateRoom {
                name: "운영방".to_owned(),
                members: vec!["bot-1".to_owned()],
                id: None,
                bot_relay: false,
            },
            create_routine_action("차단되어야 할 루틴"),
            HubBotAction::UpdateRoutine {
                routine_id: 3,
                title: None,
                prompt: None,
                schedule_kind: Some("daily".to_owned()),
                interval_minutes: None,
                time_of_day: Some("09:00".to_owned()),
                days_of_week: None,
                timezone: None,
                notify_policy: None,
                allow_bot_outreach: None,
                quiet_hours_start: None,
                quiet_hours_end: None,
                enabled: Some(true),
            },
            HubBotAction::DeleteRoutine { routine_id: 3 },
            HubBotAction::RunRoutineNow { routine_id: 3 },
            HubBotAction::CancelMission { mission_id: 2 },
            HubBotAction::SaveSharedMemory {
                title: "운영 규칙".to_owned(),
                rule: "검증된 규칙".to_owned(),
                scope: None,
                tags: vec![],
            },
            update_peer_action("bot-1"),
            interrupt_action("bot-1"),
            HubBotAction::DecideApproval {
                approval_id: 8,
                decision: "approve".to_owned(),
                note: None,
                selected_option: None,
            },
        ];

        for action in blocked_actions {
            assert_eq!(
                DECISION_DENY,
                evaluate_unattended(&action, &peers, true),
                "{} must be blocked for unattended routines",
                action.tool_name()
            );
        }
    }

    #[test]
    fn coalescing_merges_identical_messages_into_one_broadcast_in_first_position() {
        let routine = create_routine_action("보존되어야 할 루틴");
        let coalesced = coalesce_actions(vec![
            send_action("bot-1", "같은 지시"),
            routine.clone(),
            send_action("bot-2", "같은 지시"),
            send_action("bot-1", "다른 지시"),
        ]);

        assert_eq!(coalesced.len(), 3);
        match &coalesced[0] {
            HubBotAction::BroadcastMessage {
                text,
                target,
                bot_ids,
            } => {
                assert_eq!(text, "같은 지시");
                assert_eq!(target, "online_bots");
                assert_eq!(bot_ids, &vec!["bot-1".to_owned(), "bot-2".to_owned()]);
            }
            other => panic!("expected broadcast, got {other:?}"),
        }
        assert_eq!(coalesced[1], routine);
        assert_eq!(
            coalesced[2],
            send_action("bot-1", "다른 지시"),
            "distinct message text must not be coalesced"
        );
    }

    #[test]
    fn coalescing_preserves_distinct_create_routine_actions() {
        let first = create_routine_action("첫 번째 루틴");
        let second = HubBotAction::CreateRoutine {
            title: "두 번째 루틴".to_owned(),
            prompt: "다른 지시".to_owned(),
            schedule_kind: "daily".to_owned(),
            interval_minutes: None,
            time_of_day: Some("09:00".to_owned()),
            days_of_week: None,
            timezone: Some("Asia/Seoul".to_owned()),
            notify_policy: Some("errors".to_owned()),
            allow_bot_outreach: Some(false),
            quiet_hours_start: None,
            quiet_hours_end: None,
        };
        let coalesced = coalesce_actions(vec![first.clone(), second.clone()]);
        assert_eq!(coalesced, vec![first, second]);
    }

    #[test]
    fn parse_tool_call_round_trips_key_coo_tools() {
        let cases: Vec<(&str, Value, HubBotAction)> = vec![
            ("list_peers", json!({}), HubBotAction::ListPeers),
            (
                "list_rooms",
                json!({"kind": "task", "q": "ops"}),
                HubBotAction::ListRooms {
                    kind: Some("task".to_owned()),
                    q: Some("ops".to_owned()),
                },
            ),
            (
                "read_room_messages",
                json!({"room_id": "grp:ops", "limit": 12}),
                HubBotAction::ReadRoomMessages {
                    room_id: Some("grp:ops".to_owned()),
                    peer: None,
                    limit: Some(12),
                },
            ),
            (
                "search_messages",
                json!({"query": "배포", "room_id": "grp:ops", "from_id": "bot-1", "since_hours": 48, "limit": 5}),
                HubBotAction::SearchMessages {
                    query: "배포".to_owned(),
                    room_id: Some("grp:ops".to_owned()),
                    from_id: Some("bot-1".to_owned()),
                    since_hours: Some(48),
                    limit: Some(5),
                },
            ),
            (
                "start_background_job",
                json!({"title": "조사", "prompt": "전체 단계를 조사", "allow_safe_outreach": true}),
                HubBotAction::StartBackgroundJob {
                    title: "조사".to_owned(),
                    prompt: "전체 단계를 조사".to_owned(),
                    allow_safe_outreach: Some(true),
                },
            ),
            (
                "create_decision_card",
                json!({"title": "배포 승인", "summary": "근거", "bot_id": "Hunter", "room_id": "task:7"}),
                HubBotAction::CreateDecisionCard {
                    title: "배포 승인".to_owned(),
                    summary: Some("근거".to_owned()),
                    peer_id: Some("Hunter".to_owned()),
                    room_id: Some("task:7".to_owned()),
                },
            ),
            (
                "send_message_to_bot",
                json!({"bot_id": "헌터", "text": "진행 상황을 알려주세요"}),
                send_action("헌터", "진행 상황을 알려주세요"),
            ),
            (
                "broadcast_message",
                json!({"text": "전체 공지", "bot_ids": ["bot-1", "bot-2"]}),
                HubBotAction::BroadcastMessage {
                    text: "전체 공지".to_owned(),
                    target: "online_bots".to_owned(),
                    bot_ids: vec!["bot-1".to_owned(), "bot-2".to_owned()],
                },
            ),
            (
                "create_and_assign_task",
                json!({"title": "검증", "details": "테스트까지", "bot_id": "Hunter", "due_at": "2026-01-01T00:00:00Z"}),
                HubBotAction::CreateAndAssignTask {
                    title: "검증".to_owned(),
                    description: Some("테스트까지".to_owned()),
                    bot_id: "Hunter".to_owned(),
                    due_at: Some("2026-01-01T00:00:00Z".to_owned()),
                },
            ),
            (
                "update_task",
                json!({"task_id": "42", "status": "IN_PROGRESS", "priority": "HIGH", "assignees": ["bot-1", "헌터"], "due_at": "2026-01-01T00:00:00Z"}),
                HubBotAction::UpdateTask {
                    task_id: 42,
                    title: None,
                    status: Some("in_progress".to_owned()),
                    priority: Some("high".to_owned()),
                    due_at: Some("2026-01-01T00:00:00Z".to_owned()),
                    latest_update: None,
                    assignees: Some(vec!["bot-1".to_owned(), "헌터".to_owned()]),
                },
            ),
            (
                "update_peer",
                json!({"bot_id": "OpenBot-Host"}),
                update_peer_action("OpenBot-Host"),
            ),
            (
                "interrupt_peer",
                json!({"peer_id": "헌터", "reason": "정체"}),
                HubBotAction::InterruptPeer {
                    peer_id: "헌터".to_owned(),
                    reason: Some("정체".to_owned()),
                },
            ),
            (
                "create_room",
                json!({"name": "운영방", "members": ["bot-1", "human"], "id": "grp:ops", "bot_relay": true}),
                HubBotAction::CreateRoom {
                    name: "운영방".to_owned(),
                    members: vec!["bot-1".to_owned(), "human".to_owned()],
                    id: Some("grp:ops".to_owned()),
                    bot_relay: true,
                },
            ),
            (
                "create_routine",
                json!({"title": "주간 점검", "prompt": "상태를 점검", "schedule_kind": "weekly", "days_of_week": ["mon", "금"], "time_of_day": "09:30", "timezone": "Asia/Seoul", "notify_policy": "CHANGES", "allow_bot_outreach": true}),
                HubBotAction::CreateRoutine {
                    title: "주간 점검".to_owned(),
                    prompt: "상태를 점검".to_owned(),
                    schedule_kind: "weekly".to_owned(),
                    interval_minutes: None,
                    time_of_day: Some("09:30".to_owned()),
                    days_of_week: Some(vec![1, 5]),
                    timezone: Some("Asia/Seoul".to_owned()),
                    notify_policy: Some("changes".to_owned()),
                    allow_bot_outreach: Some(true),
                    quiet_hours_start: None,
                    quiet_hours_end: None,
                },
            ),
            (
                "update_routine",
                json!({"routine_id": 9, "enabled": false, "schedule_kind": "daily", "time_of_day": "08:00"}),
                HubBotAction::UpdateRoutine {
                    routine_id: 9,
                    title: None,
                    prompt: None,
                    schedule_kind: Some("daily".to_owned()),
                    interval_minutes: None,
                    time_of_day: Some("08:00".to_owned()),
                    days_of_week: None,
                    timezone: None,
                    notify_policy: None,
                    allow_bot_outreach: None,
                    quiet_hours_start: None,
                    quiet_hours_end: None,
                    enabled: Some(false),
                },
            ),
            (
                "decide_approval",
                json!({"approval_id": 44, "decision": "approved", "note": "진행", "selected_option": "옵션 A"}),
                HubBotAction::DecideApproval {
                    approval_id: 44,
                    decision: "approve".to_owned(),
                    note: Some("진행".to_owned()),
                    selected_option: Some("옵션 A".to_owned()),
                },
            ),
            ("ops_self_audit", json!({}), HubBotAction::OpsSelfAudit),
            (
                "upsert_dossier",
                json!({"scope": "payments", "title": "결제 시스템 현황", "summary": "마이그레이션 80% 완료", "source_message_id": 3928, "ttl": 72}),
                HubBotAction::UpsertDossier {
                    scope: "payments".to_owned(),
                    title: "결제 시스템 현황".to_owned(),
                    summary: "마이그레이션 80% 완료".to_owned(),
                    source_message_id: Some(3928),
                    ttl: Some(72),
                },
            ),
            (
                "suppress_false_positive",
                json!({"scope": "bot-a", "title": "센서A 오탐", "reason": "재시작 중 노이즈", "source_message_id": 3926}),
                HubBotAction::SuppressFalsePositive {
                    scope: "bot-a".to_owned(),
                    title: "센서A 오탐".to_owned(),
                    reason: "재시작 중 노이즈".to_owned(),
                    source_message_id: Some(3926),
                    ttl: None,
                },
            ),
            (
                "update_hub_settings",
                json!({"auto_task_enabled": true, "hide_completed_rooms": false}),
                HubBotAction::UpdateHubSettings {
                    auto_task_enabled: Some(true),
                    auto_split_task_enabled: None,
                    auto_hide_completed: None,
                    hide_completed_rooms: Some(false),
                },
            ),
        ];

        for (name, args, expected) in cases {
            let parsed = parse_tool_call(name, &args).expect("tool call should parse");
            assert_eq!(parsed, expected, "parsed action for {name}");
            assert_eq!(parsed.tool_name(), name);
            let serialized = serde_json::to_value(&parsed).expect("action should serialize");
            let decoded: HubBotAction =
                serde_json::from_value(serialized).expect("action should deserialize");
            assert_eq!(decoded, parsed, "serde round-trip for {name}");
        }
    }

    #[test]
    fn parse_tool_call_rejects_non_objects_missing_fields_bad_ids_and_unknown_tools() {
        let cases = [
            (
                "send_message_to_bot",
                json!([]),
                "arguments must be a JSON object",
            ),
            (
                "send_message_to_bot",
                json!({"bot_id": "bot-1"}),
                "missing or empty `text`",
            ),
            (
                "update_task",
                json!({"task_id": "not-a-number"}),
                "missing or invalid `task_id`",
            ),
            ("not_a_tool", json!({}), "unknown HubBot tool"),
        ];
        for (name, args, expected) in cases {
            let error = parse_tool_call(name, &args).expect_err("tool call should fail");
            assert!(
                error.contains(expected),
                "error {error:?} should contain {expected:?}"
            );
        }
    }

    #[test]
    fn evaluate_action_rejects_invalid_shapes_even_when_parse_succeeds() {
        let peers = peers();
        let zero_task = parse_tool_call("update_task", &json!({"task_id": 0}))
            .expect("zero id parses before policy validation");
        assert_eq!(
            DECISION_DENY,
            evaluate_interactive(&zero_task, &peers, false, false)
        );

        let revise_without_note = parse_tool_call(
            "decide_approval",
            &json!({"approval_id": 4, "decision": "revise"}),
        )
        .expect("missing revise note parses before policy validation");
        assert_eq!(
            DECISION_DENY,
            evaluate_interactive(&revise_without_note, &peers, false, false)
        );

        let bad_routine_time = parse_tool_call(
            "create_routine",
            &json!({"title": "점검", "prompt": "지시", "schedule_kind": "daily", "time_of_day": "25:00"}),
        )
        .expect("invalid time parses before policy validation");
        assert_eq!(
            DECISION_DENY,
            evaluate_interactive(&bad_routine_time, &peers, false, false)
        );
    }

    #[tokio::test]
    async fn executes_read_room_messages_through_broker_and_resolves_room_targets() {
        let (client, server) = client_and_server(|request| {
            let messages = if request.path.contains("grp%3Aops") {
                json!([
                    {"id": 1, "room_id": "grp:ops", "from_id": "human", "text": "시작", "sent_at": "2026-01-01T00:00:00Z"},
                    {"id": 2, "room_id": "grp:ops", "from_id": "bot-1", "text": "완료", "sent_at": "2026-01-01T00:01:00Z"}
                ])
            } else {
                json!([
                    {"id": 3, "room_id": "direct:bot-1", "from_id": "bot-1", "text": "직접 보고", "sent_at": "2026-01-01T00:02:00Z"}
                ])
            };
            (
                200,
                json!({"messages": messages, "has_more": false, "next_before_id": null}),
            )
        })
        .await;
        let ctx = context();

        let room_result = execute_broker_action(
            &HubBotAction::ReadRoomMessages {
                room_id: Some("grp:ops".to_owned()),
                peer: None,
                limit: Some(7),
            },
            &client,
            &ctx,
            "human",
        )
        .await;
        assert!(room_result.ok, "{}", room_result.message);
        assert_eq!(room_result.data["room_id"], "grp:ops");
        assert_eq!(
            room_result.data["messages"]
                .as_array()
                .expect("messages array")
                .len(),
            2
        );

        let peer_result = execute_broker_action(
            &HubBotAction::ReadRoomMessages {
                room_id: None,
                peer: Some("헌터".to_owned()),
                limit: None,
            },
            &client,
            &ctx,
            "human",
        )
        .await;
        assert!(peer_result.ok, "{}", peer_result.message);
        assert_eq!(peer_result.data["room_id"], "direct:bot-1");

        let requests = server.requests();
        assert_eq!(requests.len(), 2);
        assert_eq!(requests[0].method, "GET");
        assert_eq!(requests[0].path, "/api/rooms/grp%3Aops/messages?limit=7");
        assert_eq!(
            requests[1].path,
            "/api/rooms/direct%3Abot-1/messages?limit=15"
        );
    }

    #[tokio::test]
    async fn executes_fleet_health_audit_from_context_without_network() {
        let (client, server) = client_and_server(|_| (500, json!({"error": "unexpected"}))).await;
        let mut ctx = context();
        ctx.briefing = json!({"hub_version": "2.0.0"});
        ctx.peers = vec![
            json!({
                "id": "host-1",
                "display_name": "맥 호스트",
                "kind": "openbot-host",
                "status": "online",
                "client_version": "1.4.0"
            }),
            json!({
                "id": "bot-off",
                "display_name": "오프라인 봇",
                "role": "bot",
                "status": "offline",
                "last_seen": "2026-01-01T00:00:00Z"
            }),
            json!({
                "id": "bot-degraded",
                "display_name": "저하 봇",
                "role": "bot",
                "status": "online",
                "backend_status": "degraded",
                "backend_error": "api quota"
            }),
            json!({
                "id": "bot-stale",
                "display_name": "정체 봇",
                "role": "bot",
                "status": "online",
                "activity": "working",
                "activity_updated_at": "2000-01-01T00:00:00Z"
            }),
            json!({"id": "human", "role": "human", "status": "online"}),
            json!({"id": "hubbot", "kind": "hubbot", "status": "online"}),
        ];

        let result =
            execute_broker_action(&HubBotAction::FleetHealthAudit, &client, &ctx, "human").await;
        assert!(result.ok, "{}", result.message);
        let audit = &result.data["audit"];
        assert_eq!(
            audit["outdated_peers"]
                .as_array()
                .expect("outdated peers")
                .len(),
            1
        );
        assert_eq!(audit["outdated_peers"][0]["category"], "host");
        assert_eq!(
            audit["offline_bots"]
                .as_array()
                .expect("offline bots")
                .len(),
            1
        );
        assert_eq!(
            audit["degraded_bots"]
                .as_array()
                .expect("degraded bots")
                .len(),
            1
        );
        assert_eq!(
            audit["stale_working_peers"]
                .as_array()
                .expect("stale peers")
                .len(),
            1
        );
        assert!(
            server.requests().is_empty(),
            "fleet audit is context-local and must not hit the broker"
        );
    }

    #[tokio::test]
    async fn executes_update_peer_with_display_name_resolution() {
        let (client, server) =
            client_and_server(|_| (200, json!({"ok": true, "requested": "host-1"}))).await;
        let result = execute_broker_action(
            &update_peer_action("맥 호스트"),
            &client,
            &context(),
            "human",
        )
        .await;

        assert!(result.ok, "{}", result.message);
        assert_eq!(result.data["requested"], "host-1");
        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        assert_eq!(requests[0].method, "POST");
        assert_eq!(requests[0].path, "/api/peers/host-1/update");
        assert_eq!(requests[0].body, "{}");
    }

    #[tokio::test]
    async fn executes_create_decision_card_with_resolved_requester_and_human_target() {
        let (client, server) = client_and_server(|_| (201, json!({"ok": true, "id": 12}))).await;
        let action = HubBotAction::CreateDecisionCard {
            title: "배포 승인".to_owned(),
            summary: Some("검증 근거를 검토해 주세요".to_owned()),
            peer_id: Some("Hunter".to_owned()),
            room_id: Some("task:42".to_owned()),
        };
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(result.ok, "{}", result.message);
        assert_eq!(result.data["id"], 12);
        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        assert_eq!(requests[0].method, "POST");
        assert_eq!(requests[0].path, "/api/approvals");
        let body: Value = serde_json::from_str(&requests[0].body).expect("approval body");
        assert_eq!(body["requester_id"], "bot-1");
        assert_eq!(body["target_human_id"], "human");
        assert_eq!(body["title"], "배포 승인");
        assert_eq!(body["summary"], "검증 근거를 검토해 주세요");
        assert_eq!(body["source_room_id"], "task:42");
    }

    fn decide_action(approval_id: i64, decision: &str, note: Option<&str>) -> HubBotAction {
        HubBotAction::DecideApproval {
            approval_id,
            decision: decision.to_owned(),
            note: note.map(str::to_owned),
            selected_option: None,
        }
    }

    #[test]
    fn preflight_accepts_verified_human_actors_before_staging() {
        let ctx = context();
        // A peer listed with role "human" passes the human-identity check.
        assert!(
            approval_preflight_error(&decide_action(7, "approve", None), &ctx, "human").is_none()
        );
        // The dashboard operator id is a verified human surface.
        assert!(
            approval_preflight_error(&decide_action(7, "reject", None), &ctx, "DASHBOARD")
                .is_none()
        );
        // An empty pending list never blocks a positive approval id
        // (keeps BrokerContext::default() callers compatible).
        assert!(
            approval_preflight_error(&decide_action(9, "approve", None), &ctx, "human").is_none()
        );
    }

    #[test]
    fn preflight_refuses_non_human_senders_before_staging() {
        let ctx = context();
        for actor in ["bot-1", "hubbot", "missing-peer", ""] {
            let refusal = approval_preflight_error(&decide_action(7, "approve", None), &ctx, actor)
                .unwrap_or_else(|| panic!("actor {actor:?} must be refused"));
            assert!(
                refusal.contains("사람 운영자만"),
                "refusal must explain the human_only rule: {refusal}"
            );
        }
    }

    #[test]
    fn preflight_refuses_empty_revise_note_and_invalid_ids_upfront() {
        let ctx = context();
        let revise = approval_preflight_error(&decide_action(7, "revise", None), &ctx, "human")
            .expect("empty revise note must be refused");
        assert!(revise.contains("수정 사유"));
        assert!(revise.contains("note"));

        let zero_id = approval_preflight_error(&decide_action(0, "approve", None), &ctx, "human")
            .expect("non-positive approval id must be refused");
        assert!(zero_id.contains("1 이상"));
    }

    #[test]
    fn preflight_checks_approval_membership_only_when_pending_list_is_known() {
        let human_actor = "human";
        let mut pending = context();
        pending.pending_approvals = vec![json!({"id": 7, "status": "pending"})];
        assert!(
            approval_preflight_error(&decide_action(7, "approve", None), &pending, human_actor)
                .is_none()
        );
        let missing =
            approval_preflight_error(&decide_action(8, "approve", None), &pending, human_actor)
                .expect("unknown card id must be refused");
        assert!(missing.contains("대기 중인 승인 목록에 없습니다"));

        let mut decided = context();
        decided.pending_approvals = vec![json!({"id": 7, "status": "approved"})];
        let already =
            approval_preflight_error(&decide_action(7, "approve", None), &decided, human_actor)
                .expect("already-decided card must be refused");
        assert!(already.contains("approved"));
    }

    #[tokio::test]
    async fn executes_decide_approval_with_broker_decision_mapping() {
        let (client, server) =
            client_and_server(|_| (200, json!({"ok": true, "status": "approved"}))).await;
        let action = HubBotAction::DecideApproval {
            approval_id: 44,
            decision: "approve".to_owned(),
            note: Some("진행하세요".to_owned()),
            selected_option: Some("옵션 B".to_owned()),
        };
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(result.ok, "{}", result.message);
        assert_eq!(result.data["status"], "approved");
        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        assert_eq!(requests[0].method, "POST");
        assert_eq!(requests[0].path, "/api/approvals/44/decide");
        assert_eq!(
            requests[0].headers.get("x-peer-id").map(String::as_str),
            Some("human")
        );
        let body: Value = serde_json::from_str(&requests[0].body).expect("decision body");
        assert_eq!(body["decision"], "approved");
        assert_eq!(body["note"], "진행하세요");
        assert_eq!(body["decided_by"], "human");
        assert_eq!(body["selected_option"], "옵션 B");
    }

    #[tokio::test]
    async fn executes_create_routine_with_complete_schedule_payload() {
        let (client, server) =
            client_and_server(|_| (201, json!({"ok": true, "routine": {"id": 9}}))).await;
        let action = parse_tool_call(
            "create_routine",
            &json!({
                "title": "주간 함대 점검",
                "prompt": "함대 상태를 점검하고 변화만 보고",
                "schedule_kind": "weekly",
                "days_of_week": ["mon", "금"],
                "time_of_day": "09:30",
                "timezone": "Asia/Seoul",
                "notify_policy": "changes",
                "allow_bot_outreach": true,
                "quiet_hours_start": "22:00",
                "quiet_hours_end": "07:00"
            }),
        )
        .expect("routine action");
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(result.ok, "{}", result.message);
        assert_eq!(result.data["routine"]["id"], 9);
        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        assert_eq!(requests[0].method, "POST");
        assert_eq!(requests[0].path, "/api/hubbot/routines");
        let body: Value = serde_json::from_str(&requests[0].body).expect("routine body");
        assert_eq!(body["title"], "주간 함대 점검");
        assert_eq!(body["prompt"], "함대 상태를 점검하고 변화만 보고");
        assert_eq!(body["schedule_kind"], "weekly");
        assert_eq!(body["days_of_week"], json!([1, 5]));
        assert_eq!(body["time_of_day"], "09:30");
        assert_eq!(body["timezone"], "Asia/Seoul");
        assert_eq!(body["notify_policy"], "changes");
        assert_eq!(body["allow_bot_outreach"], true);
        assert_eq!(body["quiet_hours_start"], "22:00");
        assert_eq!(body["quiet_hours_end"], "07:00");
        assert!(body.get("interval_minutes").is_none());
    }

    #[tokio::test]
    async fn executes_update_task_with_resolved_assignees() {
        let (client, server) =
            client_and_server(|_| (200, json!({"ok": true, "task": {"id": 42}}))).await;
        let action = HubBotAction::UpdateTask {
            task_id: 42,
            title: Some("검증 완료".to_owned()),
            status: Some("review".to_owned()),
            priority: Some("high".to_owned()),
            due_at: Some("2026-01-01T00:00:00Z".to_owned()),
            latest_update: Some("테스트 통과".to_owned()),
            assignees: Some(vec!["Hunter".to_owned(), "섭스".to_owned()]),
        };
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(result.ok, "{}", result.message);
        assert_eq!(result.data["task"]["id"], 42);
        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        assert_eq!(requests[0].method, "PATCH");
        assert_eq!(requests[0].path, "/api/tasks/42");
        let body: Value = serde_json::from_str(&requests[0].body).expect("task body");
        assert_eq!(body["by"], "hubbot");
        assert_eq!(body["title"], "검증 완료");
        assert_eq!(body["status"], "review");
        assert_eq!(body["priority"], "high");
        assert_eq!(body["due_at"], "2026-01-01T00:00:00Z");
        assert_eq!(body["latest_update"], "테스트 통과");
        assert_eq!(body["assignees"], json!(["bot-1", "bot-2"]));
    }

    #[test]
    fn tool_definitions_expose_new_mighty_ops_tools_and_search_filters() {
        let definitions = hubbot_tool_definitions();
        let names = definitions
            .iter()
            .map(|definition| definition.name.as_str())
            .collect::<Vec<_>>();
        for expected in [
            "search_messages",
            "ops_self_audit",
            "upsert_dossier",
            "suppress_false_positive",
            "update_hub_settings",
        ] {
            assert!(names.contains(&expected), "missing tool: {expected}");
        }
        let search = definitions
            .iter()
            .find(|definition| definition.name == "search_messages")
            .expect("search definition");
        let params = &search.parameters;
        for field in ["query", "room_id", "from_id", "since_hours", "limit"] {
            assert!(
                params["properties"].get(field).is_some(),
                "search schema missing field: {field}"
            );
        }
        assert_eq!(params["required"], json!(["query"]));
    }

    #[tokio::test]
    async fn executes_search_messages_through_broker_fts5() {
        let (client, server) = client_and_server(|request| {
            assert!(request.path.starts_with("/api/hubbot/rooms/search?"));
            (
                200,
                json!({
                    "ok": true,
                    "hits": [
                        {"id": 3928, "room_id": "direct:hubbot", "from_name": "헌터", "text": "마이그레이션 80% 완료", "sent_at": "2026-01-01T00:00:00Z"}
                    ]
                }),
            )
        })
        .await;
        let ctx = context();
        let result = execute_broker_action(
            &HubBotAction::SearchMessages {
                query: "마이그레이션".to_owned(),
                room_id: Some("direct:hubbot".to_owned()),
                from_id: None,
                since_hours: None,
                limit: None,
            },
            &client,
            &ctx,
            "human",
        )
        .await;
        assert!(result.ok, "{}", result.message);
        assert_eq!(result.data["source"], "broker_fts5");
        assert_eq!(result.data["count"], 1);
        assert_eq!(result.data["hits"][0]["id"], 3928);
        assert_eq!(result.data["hits"][0]["from_name"], "헌터");
        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        assert_eq!(requests[0].method, "GET");
        assert!(requests[0].path.contains("q="));
        assert!(requests[0].path.contains("room_id=direct%3Ahubbot"));
        assert!(requests[0].path.contains("limit=15"));
    }

    #[tokio::test]
    async fn search_messages_falls_back_to_context_when_broker_route_missing() {
        let (client, server) = client_and_server(|request| {
            if request.path.starts_with("/api/hubbot/rooms/search") {
                (404, json!({"error": "not_found"}))
            } else {
                (200, json!({"ok": true}))
            }
        })
        .await;
        let mut ctx = context();
        let recent_sent_at =
            |hours_ago: i64| (Utc::now() - chrono::Duration::hours(hours_ago)).to_rfc3339();
        ctx.recent_messages = vec![
            json!({
                "id": 3926,
                "room_id": "direct:hubbot",
                "from_id": "bot-1",
                "text": "배포 마이그레이션 시작",
                "sent_at": recent_sent_at(1)
            }),
            json!({
                "id": 3928,
                "room_id": "direct:hubbot",
                "from_id": "bot-1",
                "text": "배포 마이그레이션 80% 완료",
                "sent_at": recent_sent_at(0)
            }),
            json!({
                "id": 3930,
                "room_id": "direct:hubbot",
                "from_id": "bot-1",
                "text": "배포 아주 오래된 마이그레이션 메모",
                "sent_at": recent_sent_at(24 * 400)
            }),
            json!({
                "id": 3931,
                "room_id": "peer:bot-1:bot-2",
                "from_id": "bot-1",
                "text": "다른 방 마이그레이션",
                "sent_at": recent_sent_at(0)
            }),
        ];
        let result = execute_broker_action(
            &HubBotAction::SearchMessages {
                query: "마이그레이션".to_owned(),
                room_id: Some("direct:hubbot".to_owned()),
                from_id: Some("bot-1".to_owned()),
                since_hours: Some(48),
                limit: None,
            },
            &client,
            &ctx,
            "human",
        )
        .await;
        assert!(result.ok, "{}", result.message);
        assert_eq!(result.data["source"], "context_fallback");
        assert_eq!(result.data["count"], 2);
        assert!(result.message.contains("2건"));
        let hit_ids: Vec<i64> = result.data["hits"]
            .as_array()
            .expect("hits array")
            .iter()
            .map(|hit| hit["id"].as_i64().unwrap_or_default())
            .collect();
        assert!(hit_ids.contains(&3926));
        assert!(hit_ids.contains(&3928));
        assert!(!hit_ids.contains(&3930), "ancient message must be filtered");
        assert!(
            !hit_ids.contains(&3931),
            "other-room message must be filtered"
        );
        // The search route was attempted before falling back.
        assert!(
            server
                .requests()
                .iter()
                .any(|request| request.path.starts_with("/api/hubbot/rooms/search?"))
        );
    }

    #[tokio::test]
    async fn executes_ops_self_audit_through_broker() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "GET");
            assert_eq!(request.path, "/api/hubbot/internal/self-audit");
            (
                200,
                json!({"ok": true, "drift": [{"kind": "stale_dossier", "count": 3}]}),
            )
        })
        .await;
        let result =
            execute_broker_action(&HubBotAction::OpsSelfAudit, &client, &context(), "human").await;
        assert!(result.ok, "{}", result.message);
        assert_eq!(result.data["drift"][0]["kind"], "stale_dossier");
        assert_eq!(server.requests().len(), 1);
    }

    #[tokio::test]
    async fn executes_upsert_dossier_with_dossier_memory_payload() {
        let (client, server) =
            client_and_server(|_| (201, json!({"ok": true, "memory": {"id": 55}}))).await;
        let action = HubBotAction::UpsertDossier {
            scope: "payments".to_owned(),
            title: "결제 시스템 현황".to_owned(),
            summary: "마이그레이션 80% 완료, 검증 대기".to_owned(),
            source_message_id: Some(3928),
            ttl: None,
        };
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(result.ok, "{}", result.message);
        assert!(result.message.contains("갱신했습니다"));
        assert_eq!(result.data["memory"]["id"], 55);
        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        assert_eq!(requests[0].method, "POST");
        assert_eq!(requests[0].path, "/api/hubbot/memories");
        let body: Value = serde_json::from_str(&requests[0].body).expect("dossier body");
        assert_eq!(body["kind"], "dossier");
        assert_eq!(body["scope"], "payments");
        assert_eq!(body["title"], "결제 시스템 현황");
        assert_eq!(body["rule"], "마이그레이션 80% 완료, 검증 대기");
        assert_eq!(body["source_message_id"], 3928);
        assert_eq!(body["ttl_hours"], 48);
        assert_eq!(body["upsert_by_scope"], true);
    }

    #[tokio::test]
    async fn executes_suppress_false_positive_with_suppression_payload() {
        let (client, server) =
            client_and_server(|_| (201, json!({"ok": true, "memory": {"id": 56}}))).await;
        let action = HubBotAction::SuppressFalsePositive {
            scope: "bot-a".to_owned(),
            title: "센서A 오탐".to_owned(),
            reason: "재시작 중 노이즈로 확인".to_owned(),
            source_message_id: Some(3926),
            ttl: Some(12),
        };
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(result.ok, "{}", result.message);
        assert!(result.message.contains("등록했습니다"));
        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        assert_eq!(requests[0].method, "POST");
        assert_eq!(requests[0].path, "/api/hubbot/memories");
        let body: Value = serde_json::from_str(&requests[0].body).expect("suppression body");
        assert_eq!(body["kind"], "suppression");
        assert_eq!(body["scope"], "bot-a");
        assert_eq!(body["title"], "센서A 오탐");
        assert_eq!(body["rule"], "재시작 중 노이즈로 확인");
        assert_eq!(body["source_message_id"], 3926);
        assert_eq!(body["ttl_hours"], 12);
        assert_eq!(body["upsert_by_scope"], true);
    }

    #[tokio::test]
    async fn executes_update_hub_settings_with_partial_payload() {
        let (client, server) =
            client_and_server(|_| (200, json!({"ok": true, "auto_split_task_enabled": false})))
                .await;
        let action = HubBotAction::UpdateHubSettings {
            auto_task_enabled: None,
            auto_split_task_enabled: Some(false),
            auto_hide_completed: Some(true),
            hide_completed_rooms: None,
        };
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(result.ok, "{}", result.message);
        assert_eq!(result.data["auto_split_task_enabled"], false);
        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        assert_eq!(requests[0].method, "POST");
        assert_eq!(requests[0].path, "/api/hubbot/internal/settings");
        let body: Value = serde_json::from_str(&requests[0].body).expect("settings body");
        assert_eq!(body["auto_split_task_enabled"], false);
        assert_eq!(body["auto_hide_completed"], true);
        assert!(body.get("auto_task_enabled").is_none());
        assert!(body.get("hide_completed_rooms").is_none());
    }

    #[test]
    fn mighty_ops_actions_are_safe_and_reject_blank_or_empty_shapes() {
        let peers = peers();
        let read_actions = [
            HubBotAction::OpsSelfAudit,
            HubBotAction::UpsertDossier {
                scope: "payments".to_owned(),
                title: "결제 현황".to_owned(),
                summary: "요약".to_owned(),
                source_message_id: Some(3928),
                ttl: Some(48),
            },
            HubBotAction::SuppressFalsePositive {
                scope: "bot-a".to_owned(),
                title: "오탐".to_owned(),
                reason: "근거".to_owned(),
                source_message_id: None,
                ttl: None,
            },
            HubBotAction::UpdateHubSettings {
                auto_task_enabled: Some(true),
                auto_split_task_enabled: None,
                auto_hide_completed: None,
                hide_completed_rooms: None,
            },
        ];
        for action in read_actions {
            // Safe auto-exec: allowed interactively, after confirmation prompts, and unattended.
            assert_eq!(
                evaluate_action(&action, &peers, false, false, false, false),
                DECISION_ALLOW,
                "{} must auto-execute",
                action.tool_name()
            );
            assert_eq!(
                evaluate_action(&action, &peers, true, false, true, false),
                DECISION_ALLOW,
                "{} must stay allowed unattended",
                action.tool_name()
            );
        }

        // A blank `scope` is rejected at the parse layer (req_string trims),
        // which already denies the call before policy evaluation.
        let blank_dossier = parse_tool_call(
            "upsert_dossier",
            &json!({"scope": "  ", "title": "t", "summary": "s"}),
        );
        assert!(
            blank_dossier.is_err(),
            "blank scope must be rejected before policy validation"
        );

        let empty_settings = HubBotAction::UpdateHubSettings {
            auto_task_enabled: None,
            auto_split_task_enabled: None,
            auto_hide_completed: None,
            hide_completed_rooms: None,
        };
        assert_eq!(
            evaluate_action(&empty_settings, &peers, false, false, false, false),
            DECISION_DENY
        );
    }
    fn preview_ctx() -> BrokerContext {
        BrokerContext {
            pending_approvals: vec![json!({
                "id": 7,
                "status": "pending",
                "title": "배포 승인",
                "requester_alias": "헌터",
                "source_room_id": "direct:abc-123",
                "summary": "프로덕션 배포를 승인해 주세요.",
                "options": ["지금 배포", "내일 배포"]
            })],
            ..BrokerContext::default()
        }
    }

    #[test]
    fn decide_approval_preview_renders_full_sanitized_card_with_kr_decision() {
        let peers: Vec<PeerInfo> = Vec::new();
        let ctx = preview_ctx();
        let lines = action_preview_lines_with_context(
            &decide_action(7, "reject", None),
            &peers,
            Some(&ctx),
        );
        let joined = lines.join("\n");
        assert!(joined.contains("카드 제목: 배포 승인"), "lines: {joined}");
        assert!(joined.contains("요청자: 헌터"), "lines: {joined}");
        assert!(joined.contains("관련 방: 1:1 대화방"), "lines: {joined}");
        assert!(
            !joined.contains("direct:"),
            "raw room id must not leak: {joined}"
        );
        assert!(joined.contains("요약: 프로덕션 배포를 승인해 주세요."));
        assert!(joined.contains("선택지: 지금 배포 / 내일 배포"));
        assert!(joined.contains("결정: 거절"));

        let summary =
            action_summary_with_context(&decide_action(7, "approve", None), &peers, Some(&ctx));
        assert!(
            summary.contains("승인 카드 #7 「배포 승인」"),
            "summary: {summary}"
        );
        assert!(summary.contains("승인합니다"));

        // Legacy two-argument wrappers stay backward compatible.
        let legacy = action_preview_lines(&decide_action(7, "revise", None), &peers);
        assert!(legacy.join("\n").contains("결정: 수정 요청"));
        assert_eq!(
            action_summary(&decide_action(7, "approve", None), &peers),
            action_summary_with_context(&decide_action(7, "approve", None), &peers, None)
        );
    }

    #[test]
    fn decide_approval_preview_resolves_requester_and_room_from_peers_and_rooms() {
        let peers = vec![PeerInfo {
            id: "uztadmnp".to_owned(),
            display_name: Some("OpenBot-Mac-해커톤".to_owned()),
            ..PeerInfo::default()
        }];
        let ctx = BrokerContext {
            peers: vec![json!({"id": "uztadmnp", "display_name": "OpenBot-Mac-해커톤"})],
            rooms: vec![json!({"id": "grp:hackathon", "name": "해커톤 진행방"})],
            pending_approvals: vec![json!({
                "id": 9,
                "status": "pending",
                "title": "해커톤 결산 보고",
                "requester_id": "uztadmnp",
                "source_room_id": "grp:hackathon",
                "summary": "해커톤 결과를 정리해 보고합니다.",
                "options": ["승인"]
            })],
            ..BrokerContext::default()
        };
        let lines = action_preview_lines_with_context(
            &decide_action(9, "approve", None),
            &peers,
            Some(&ctx),
        );
        let joined = lines.join("\n");
        assert!(
            joined.contains("요청자: OpenBot-Mac-해커톤"),
            "preview: {joined}"
        );
        assert!(
            joined.contains("관련 방: 해커톤 진행방"),
            "preview: {joined}"
        );
        assert!(!joined.contains("uztadmnp"), "raw peer id leaked: {joined}");
        assert!(
            !joined.contains("grp:hackathon"),
            "raw room id leaked: {joined}"
        );
    }

    #[tokio::test]
    async fn list_pending_approvals_resolves_requester_and_room_names() {
        let (client, _server) = client_and_server(|_| (200, json!({"ok": true}))).await;
        let ctx = BrokerContext {
            peers: vec![json!({"id": "uztadmnp", "display_name": "OpenBot-Mac-해커톤"})],
            rooms: vec![json!({"id": "grp:hackathon", "name": "해커톤 진행방"})],
            pending_approvals: vec![json!({
                "id": 9,
                "status": "pending",
                "title": "해커톤 결산 보고",
                "requester_id": "uztadmnp",
                "source_room_id": "grp:hackathon"
            })],
            ..BrokerContext::default()
        };
        let action = HubBotAction::ListPendingApprovals;
        let result = execute_broker_action(&action, &client, &ctx, "human").await;
        assert!(result.ok, "{}", result.message);
        assert_eq!(
            result.data["approvals"][0]["requester"],
            json!("OpenBot-Mac-해커톤")
        );
        assert_eq!(
            result.data["approvals"][0]["source_room"],
            json!("해커톤 진행방")
        );
    }

    #[tokio::test]
    async fn list_pending_approvals_returns_sanitized_pending_cards() {
        let (client, _server) = client_and_server(|_| (200, json!({"ok": true}))).await;
        let ctx = preview_ctx();
        let action = HubBotAction::ListPendingApprovals;
        let result = execute_broker_action(&action, &client, &ctx, "human").await;
        assert!(result.ok, "{}", result.message);
        assert_eq!(result.data["count"], 1);
        assert_eq!(result.data["approvals"][0]["title"], "배포 승인");
        assert_eq!(result.data["approvals"][0]["requester"], "헌터");
        assert_eq!(result.data["approvals"][0]["source_room"], "1:1 대화방");
        assert_eq!(
            result.data["approvals"][0]["options"],
            json!(["지금 배포", "내일 배포"])
        );

        let empty = BrokerContext::default();
        let none = execute_broker_action(&action, &client, &empty, "human").await;
        assert!(none.ok);
        assert_eq!(none.data["count"], 0);
    }
}
