//! HubBot COO tool schemas, policy-aware action parsing, previews, and broker execution.
//!
//! Safety policy is deliberately not reimplemented here. Target eligibility and
//! interaction/routine gates are delegated to `hubbot-policy-core`; this module
//! only supplies typed actions, input validation, peer classification, and the
//! broker transport needed to execute an already approved action.

use crate::broker_client::{BrokerClient, BrokerContext, BrokerError};
use crate::jobs::WorkingPlanStep;
use crate::llm::LlmToolDef;
use chrono::{DateTime, Utc};
use chrono_tz::Tz;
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
    #[serde(default)]
    pub agent_id: Option<String>,
    pub role: Option<String>,
    pub peer_category: Option<String>,
    pub external: Option<bool>,
    pub is_external: Option<bool>,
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
    #[serde(default)]
    pub host_capabilities: Option<Value>,
    #[serde(default)]
    pub desired_cli_bots: Option<Vec<Value>>,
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

    /// Whether broker metadata explicitly marks this peer as outside the
    /// internal agent fleet. External-contact rows may still carry bot-like
    /// fallback fields, so this check is deliberately independent of target
    /// classification.
    pub fn is_explicit_external(&self) -> bool {
        if self.external == Some(true) || self.is_external == Some(true) {
            return true;
        }
        [
            self.kind.as_deref(),
            self.role.as_deref(),
            self.peer_category.as_deref(),
        ]
        .into_iter()
        .flatten()
        .any(|value| value.trim().eq_ignore_ascii_case("external"))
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

/// Resolve a target only when it is an internal, non-external agent bot.
///
/// This is the structural target contract for read-only status inquiries:
/// aliases resolve to the canonical broker peer id, while humans, hosts,
/// HubBot, unknown rows, and explicitly external contacts all fail closed.
pub fn resolve_internal_agent_peer<'a>(
    target: &str,
    peers: &'a [PeerInfo],
) -> Option<&'a PeerInfo> {
    let peer = resolve_peer(target, peers)?;
    (classify_peer_info(peer) == TARGET_AGENT_BOT && !peer.is_explicit_external()).then_some(peer)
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
    ListBotSchedules {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        bot_id: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        status: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        theme: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        from: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        to: Option<String>,
    },
    UpsertBotSchedule {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        id: Option<i64>,
        bot_id: String,
        theme: String,
        title: String,
        why: String,
        scheduled_at: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        duration_min: Option<i64>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        status: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        details: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        task_id: Option<i64>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        room_id: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        deferred_from: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        defer_reason: Option<String>,
    },
    UpdateBotScheduleStatus {
        id: i64,
        status: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        scheduled_at: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        defer_reason: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        details: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        why: Option<String>,
    },
    DeleteBotSchedule {
        id: i64,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        reason: Option<String>,
    },
    ListSharedStates {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        active_only: Option<bool>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        bot_id: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        status: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        topic: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        needs_ceo_decision: Option<bool>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        q: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        limit: Option<u32>,
    },
    RecordSharedState {
        topic: String,
        summary: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        status: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        next_action: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        needs_ceo_decision: Option<bool>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        bot_id: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        schedule_id: Option<i64>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        scheduled_at: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        duration_min: Option<i64>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        theme: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        supersedes_id: Option<i64>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        task_id: Option<i64>,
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
    AskBotStatus {
        bot_id: String,
        topic: String,
        question: String,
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
    ListMissions,
    DiagnoseStuckTask {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        task_id: Option<i64>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        bot_id: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        query: Option<String>,
    },
    PlanMission {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        title: Option<String>,
        goal: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        steps: Option<Vec<Value>>,
        #[serde(default)]
        auto_plan: bool,
    },
    LaunchMission {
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
    ListHostCapabilities {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        host_id: Option<String>,
    },
    RegisterHostAgent {
        host_id: String,
        agent_id: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        alias: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        role: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        summary: Option<String>,
    },
    AddHostCliBot {
        host_id: String,
        alias: String,
        cli: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        cwd: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        agent_id: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        auto_approve: Option<bool>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        enabled: Option<bool>,
    },
    UpdateRoom {
        room_id: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        name: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        members: Option<Vec<String>>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        add_members: Option<Vec<String>>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        remove_members: Option<Vec<String>>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        bot_relay: Option<bool>,
    },
    DeleteRoom {
        room_id: String,
    },
    TodoWrite {
        goal: String,
        phase: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        blocked_reason: Option<String>,
        #[serde(default)]
        steps: Vec<WorkingPlanStep>,
        #[serde(default)]
        facts: Vec<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        linked_mission_id: Option<i64>,
        #[serde(default)]
        clear: bool,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        expected_instance_id: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        expected_revision: Option<i64>,
    },
    ReadSpill {
        spill_id: String,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        offset: Option<u32>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        limit: Option<u32>,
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
            Self::ListBotSchedules { .. } => "list_bot_schedules",
            Self::UpsertBotSchedule { .. } => "upsert_bot_schedule",
            Self::UpdateBotScheduleStatus { .. } => "update_bot_schedule_status",
            Self::DeleteBotSchedule { .. } => "delete_bot_schedule",
            Self::ListSharedStates { .. } => "list_shared_states",
            Self::RecordSharedState { .. } => "record_shared_state",
            Self::ListRoutines => "list_routines",
            Self::ListMemories => "list_memories",
            Self::ListPendingApprovals => "list_pending_approvals",
            Self::ListBackgroundJobs { .. } => "list_background_jobs",
            Self::StartBackgroundJob { .. } => "start_background_job",
            Self::MessageBackgroundJob { .. } => "message_background_job",
            Self::CancelBackgroundJob { .. } => "cancel_background_job",
            Self::CreateDecisionCard { .. } => "create_decision_card",
            Self::AskBotStatus { .. } => "ask_bot_status",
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
            Self::ListMissions => "list_missions",
            Self::DiagnoseStuckTask { .. } => "diagnose_stuck_task",
            Self::PlanMission { .. } => "plan_mission",
            Self::LaunchMission { .. } => "launch_mission",
            Self::SaveSharedMemory { .. } => "save_shared_memory",
            Self::OpsSelfAudit => "ops_self_audit",
            Self::UpsertDossier { .. } => "upsert_dossier",
            Self::SuppressFalsePositive { .. } => "suppress_false_positive",
            Self::UpdateHubSettings { .. } => "update_hub_settings",
            Self::ListHostCapabilities { .. } => "list_host_capabilities",
            Self::RegisterHostAgent { .. } => "register_host_agent",
            Self::AddHostCliBot { .. } => "add_host_cli_bot",
            Self::UpdateRoom { .. } => "update_room",
            Self::DeleteRoom { .. } => "delete_room",
            Self::TodoWrite { .. } => "todo_write",
            Self::ReadSpill { .. } => "read_spill",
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
            | Self::ListBotSchedules { .. }
            | Self::UpsertBotSchedule { .. }
            | Self::UpdateBotScheduleStatus { .. }
            | Self::ListSharedStates { .. }
            | Self::RecordSharedState { .. }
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
            | Self::UpdateHubSettings { .. }
            | Self::ListHostCapabilities { .. }
            | Self::ListMissions
            | Self::DiagnoseStuckTask { .. }
            | Self::TodoWrite { .. }
            | Self::ReadSpill { .. }
            | Self::PlanMission { .. } => ACTION_READ,
            Self::AskBotStatus { .. }
            | Self::SendMessageToBot { .. }
            | Self::BroadcastMessage { .. } => ACTION_SAFE_OUTREACH,
            Self::CreateAndAssignTask { .. }
            | Self::UpdateTask { .. }
            | Self::ReassignTask { .. }
            | Self::HideTaskRoom { .. }
            | Self::HideDoneTaskRooms => ACTION_TASK_MUTATION,
            Self::UpdatePeer { .. }
            | Self::InterruptPeer { .. }
            | Self::ReconnectBot { .. }
            | Self::RegisterHostAgent { .. }
            | Self::AddHostCliBot { .. } => ACTION_PEER_INFRA,
            Self::CreateRoom { .. }
            | Self::CreateRoutine { .. }
            | Self::UpdateRoutine { .. }
            | Self::DeleteRoutine { .. }
            | Self::RunRoutineNow { .. }
            | Self::CancelMission { .. }
            | Self::LaunchMission { .. }
            | Self::SaveSharedMemory { .. }
            | Self::UpdateRoom { .. }
            | Self::DeleteRoom { .. }
            | Self::DeleteBotSchedule { .. } => ACTION_ROOM_OR_ROUTINE,
            Self::DecideApproval { .. } => ACTION_APPROVAL,
        }
    }

    fn primary_target(&self) -> Option<&str> {
        match self {
            Self::AskBotStatus { bot_id, .. }
            | Self::SendMessageToBot { bot_id, .. }
            | Self::CreateAndAssignTask { bot_id, .. }
            | Self::ReassignTask { bot_id, .. }
            | Self::ReconnectBot { bot_id, .. } => Some(bot_id),
            Self::UpdatePeer { peer_id } | Self::InterruptPeer { peer_id, .. } => Some(peer_id),
            Self::RegisterHostAgent { host_id, .. } | Self::AddHostCliBot { host_id, .. } => {
                Some(host_id)
            }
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

/// Exposure tier for one HubBot tool on LLM chat/background turns.
///
/// `Core` tools (27) are advertised by default on foreground chat and
/// background turns. `Extended` tools (27) remain fully registered for
/// dispatch and unattended routine allowlists, and are advertised on chat
/// turns when `HUBBOT_EXTENDED_TOOLS=1`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ToolSurface {
    Core,
    Extended,
}

/// Policy-coupled static metadata for one HubBot tool.
///
/// `action_kind` is the exact `hubbot-policy-core` class mirrored by
/// [`HubBotAction::action_kind`]. The registry is the single source for the
/// inspection set, routine allowlists, budget weights, and the two special
/// capped slots (bot outreach and draft mission planning).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ToolSpec {
    pub name: &'static str,
    pub surface: ToolSurface,
    pub is_read_only_inspection: bool,
    pub action_kind: u8,
    pub routine_base_allowed: bool,
    pub routine_outreach_opt_in: bool,
    pub budget_weight: u32,
    pub counts_as_outreach: bool,
    pub counts_as_plan_mission: bool,
}

const fn inspection(
    name: &'static str,
    surface: ToolSurface,
    routine_base_allowed: bool,
) -> ToolSpec {
    ToolSpec {
        name,
        surface,
        is_read_only_inspection: true,
        action_kind: ACTION_READ,
        routine_base_allowed,
        routine_outreach_opt_in: false,
        budget_weight: 1,
        counts_as_outreach: false,
        counts_as_plan_mission: false,
    }
}

const fn read_control(
    name: &'static str,
    surface: ToolSurface,
    routine_base_allowed: bool,
    routine_outreach_opt_in: bool,
    counts_as_plan_mission: bool,
) -> ToolSpec {
    ToolSpec {
        name,
        surface,
        is_read_only_inspection: false,
        action_kind: ACTION_READ,
        routine_base_allowed,
        routine_outreach_opt_in,
        budget_weight: 2,
        counts_as_outreach: false,
        counts_as_plan_mission,
    }
}

const fn local_brain(name: &'static str, surface: ToolSurface, budget_weight: u32) -> ToolSpec {
    ToolSpec {
        name,
        surface,
        is_read_only_inspection: false,
        action_kind: ACTION_READ,
        routine_base_allowed: false,
        routine_outreach_opt_in: false,
        budget_weight,
        counts_as_outreach: false,
        counts_as_plan_mission: false,
    }
}

const fn mutation(
    name: &'static str,
    surface: ToolSurface,
    action_kind: u8,
    counts_as_outreach: bool,
) -> ToolSpec {
    ToolSpec {
        name,
        surface,
        is_read_only_inspection: false,
        action_kind,
        routine_base_allowed: false,
        routine_outreach_opt_in: false,
        budget_weight: 3,
        counts_as_outreach,
        counts_as_plan_mission: false,
    }
}

const fn outreach_opt_in(name: &'static str, surface: ToolSurface) -> ToolSpec {
    ToolSpec {
        name,
        surface,
        is_read_only_inspection: false,
        action_kind: ACTION_SAFE_OUTREACH,
        routine_base_allowed: false,
        routine_outreach_opt_in: true,
        budget_weight: 3,
        counts_as_outreach: true,
        counts_as_plan_mission: false,
    }
}

/// The complete 54-tool HubBot surface, in the same order as
/// [`hubbot_tool_definitions`]. Keep this table policy-exact; engine and
/// tests derive allowlists and inspection checks from it rather than
/// maintaining parallel hardcoded arrays.
pub const TOOL_REGISTRY: &[ToolSpec] = &[
    inspection("list_peers", ToolSurface::Core, true),
    inspection("list_rooms", ToolSurface::Core, true),
    inspection("read_room_messages", ToolSurface::Core, true),
    inspection("search_messages", ToolSurface::Core, true),
    local_brain("todo_write", ToolSurface::Core, 2),
    local_brain("read_spill", ToolSurface::Core, 1),
    inspection("fleet_health_audit", ToolSurface::Core, true),
    inspection("list_tasks", ToolSurface::Core, true),
    inspection("list_bot_schedules", ToolSurface::Core, true),
    read_control("upsert_bot_schedule", ToolSurface::Core, false, true, false),
    read_control(
        "update_bot_schedule_status",
        ToolSurface::Core,
        false,
        true,
        false,
    ),
    mutation(
        "delete_bot_schedule",
        ToolSurface::Core,
        ACTION_ROOM_OR_ROUTINE,
        false,
    ),
    inspection("list_shared_states", ToolSurface::Core, true),
    read_control("record_shared_state", ToolSurface::Core, true, false, false),
    inspection("list_routines", ToolSurface::Core, true),
    inspection("list_memories", ToolSurface::Core, true),
    inspection("list_pending_approvals", ToolSurface::Core, true),
    inspection("list_background_jobs", ToolSurface::Extended, false),
    read_control(
        "start_background_job",
        ToolSurface::Extended,
        false,
        false,
        false,
    ),
    read_control(
        "message_background_job",
        ToolSurface::Extended,
        false,
        false,
        false,
    ),
    read_control(
        "cancel_background_job",
        ToolSurface::Extended,
        false,
        false,
        false,
    ),
    read_control(
        "create_decision_card",
        ToolSurface::Core,
        true,
        false,
        false,
    ),
    outreach_opt_in("ask_bot_status", ToolSurface::Core),
    outreach_opt_in("send_message_to_bot", ToolSurface::Core),
    mutation(
        "broadcast_message",
        ToolSurface::Extended,
        ACTION_SAFE_OUTREACH,
        true,
    ),
    mutation(
        "create_and_assign_task",
        ToolSurface::Core,
        ACTION_TASK_MUTATION,
        false,
    ),
    mutation(
        "update_task",
        ToolSurface::Core,
        ACTION_TASK_MUTATION,
        false,
    ),
    mutation(
        "reassign_task",
        ToolSurface::Extended,
        ACTION_TASK_MUTATION,
        false,
    ),
    mutation(
        "hide_task_room",
        ToolSurface::Extended,
        ACTION_TASK_MUTATION,
        false,
    ),
    mutation(
        "hide_done_task_rooms",
        ToolSurface::Extended,
        ACTION_TASK_MUTATION,
        false,
    ),
    mutation(
        "update_peer",
        ToolSurface::Extended,
        ACTION_PEER_INFRA,
        false,
    ),
    mutation(
        "interrupt_peer",
        ToolSurface::Extended,
        ACTION_PEER_INFRA,
        false,
    ),
    mutation(
        "reconnect_bot",
        ToolSurface::Extended,
        ACTION_PEER_INFRA,
        false,
    ),
    mutation(
        "create_room",
        ToolSurface::Extended,
        ACTION_ROOM_OR_ROUTINE,
        false,
    ),
    mutation(
        "create_routine",
        ToolSurface::Extended,
        ACTION_ROOM_OR_ROUTINE,
        false,
    ),
    mutation(
        "update_routine",
        ToolSurface::Extended,
        ACTION_ROOM_OR_ROUTINE,
        false,
    ),
    mutation(
        "delete_routine",
        ToolSurface::Extended,
        ACTION_ROOM_OR_ROUTINE,
        false,
    ),
    mutation(
        "run_routine_now",
        ToolSurface::Extended,
        ACTION_ROOM_OR_ROUTINE,
        false,
    ),
    mutation(
        "cancel_mission",
        ToolSurface::Extended,
        ACTION_ROOM_OR_ROUTINE,
        false,
    ),
    inspection("list_missions", ToolSurface::Extended, true),
    inspection("diagnose_stuck_task", ToolSurface::Core, true),
    read_control("plan_mission", ToolSurface::Extended, false, true, true),
    mutation(
        "launch_mission",
        ToolSurface::Extended,
        ACTION_ROOM_OR_ROUTINE,
        false,
    ),
    mutation(
        "save_shared_memory",
        ToolSurface::Core,
        ACTION_ROOM_OR_ROUTINE,
        false,
    ),
    inspection("ops_self_audit", ToolSurface::Core, true),
    read_control("upsert_dossier", ToolSurface::Core, false, false, false),
    read_control(
        "suppress_false_positive",
        ToolSurface::Extended,
        false,
        false,
        false,
    ),
    read_control(
        "update_hub_settings",
        ToolSurface::Extended,
        false,
        false,
        false,
    ),
    inspection("list_host_capabilities", ToolSurface::Extended, false),
    mutation(
        "register_host_agent",
        ToolSurface::Extended,
        ACTION_PEER_INFRA,
        false,
    ),
    mutation(
        "add_host_cli_bot",
        ToolSurface::Extended,
        ACTION_PEER_INFRA,
        false,
    ),
    mutation(
        "update_room",
        ToolSurface::Extended,
        ACTION_ROOM_OR_ROUTINE,
        false,
    ),
    mutation(
        "delete_room",
        ToolSurface::Extended,
        ACTION_ROOM_OR_ROUTINE,
        false,
    ),
    mutation("decide_approval", ToolSurface::Core, ACTION_APPROVAL, false),
];

/// Static metadata for one exact tool name.
pub fn tool_spec(name: &str) -> Option<&'static ToolSpec> {
    TOOL_REGISTRY.iter().find(|spec| spec.name == name)
}

/// Routine base allowlist derived from the registry: the sixteen read and
/// draft/inspection tools available even when bot outreach is disabled.
pub fn routine_base_tool_names() -> Vec<&'static str> {
    TOOL_REGISTRY
        .iter()
        .filter(|spec| spec.routine_base_allowed)
        .map(|spec| spec.name)
        .collect()
}

/// Routine outreach opt-in allowlist derived from the registry.
pub fn routine_outreach_opt_in_tool_names() -> Vec<&'static str> {
    TOOL_REGISTRY
        .iter()
        .filter(|spec| spec.routine_outreach_opt_in)
        .map(|spec| spec.name)
        .collect()
}

/// Whether one tool is available to an unattended routine.
pub fn routine_tool_allowed(name: &str, allow_bot_outreach: bool) -> bool {
    tool_spec(name).is_some_and(|spec| {
        spec.routine_base_allowed || (allow_bot_outreach && spec.routine_outreach_opt_in)
    })
}

/// The exact set of pure read/inspection tool names whose availability is
/// dropped after the foreground read-only round budget so the final
/// action-or-answer round can still call write/coordination tools. This is
/// derived directly from [`TOOL_REGISTRY`]; parity tests in both modules keep
/// it locked to `HubBotAction` and the tool definitions.
pub fn is_read_only_inspection_tool(name: &str) -> bool {
    tool_spec(name).is_some_and(|spec| spec.is_read_only_inspection)
}

/// LLM tool definitions for the default 27-tool Core surface, preserving
/// [`TOOL_REGISTRY`] order.
pub fn hubbot_core_tool_definitions() -> Vec<LlmToolDef> {
    hubbot_tool_definitions()
        .into_iter()
        .filter(|def| tool_spec(&def.name).is_some_and(|spec| spec.surface == ToolSurface::Core))
        .collect()
}

/// LLM tool definitions exposed on HubBot foreground chat and background turns:
/// the 27-tool Core surface when `extended_tools` is `false`, or all 54 tools
/// when `extended_tools` is `true`.
pub fn hubbot_chat_tool_definitions(extended_tools: bool) -> Vec<LlmToolDef> {
    if extended_tools {
        hubbot_tool_definitions()
    } else {
        hubbot_core_tool_definitions()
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
            "허브의 활성 채팅방(grp:*·task:*)과 필요 시 타 봇 1:1방(direct:<봇>) 목록을 조회합니다. kind(all/grp/task/direct)와 q로 좁히고, 미참여 방·타 봇 1:1방은 읽기 전용 근거 확인에만 사용합니다.",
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
            "특정 방의 최근 대화를 읽습니다. room_id(grp:*·task:*·direct:*·peer:*·all) 또는 봇 id/표시 이름을 주면 그 봇의 1:1방을 읽습니다. 미참여 그룹·업무방과 타 봇 1:1방도 읽기 전용 근거 확인용으로 조회할 수 있습니다.",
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
            "최근 메시지에서 키워드로 검색합니다. room_id를 주면 그 방 안에서만 찾습니다. 미참여 그룹·업무방과 타 봇 1:1방(direct:<봇>)에서도 읽기 전용 근거 확인용으로 과거 대화·산출물·막힘 언급을 찾을 때 사용하세요.",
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
            "todo_write",
            "현재 작업 범위의 영구 작업 계획을 전체 목록 단위로 원자적으로 저장·갱신·삭제합니다. 기존 계획 갱신/삭제에는 서버가 제시한 expected_instance_id와 expected_revision이 필요합니다.",
            schema_object(
                json!({
                    "goal": str_schema("작업 목표(300자 이내)"),
                    "phase": str_schema("active, paused, blocked, complete 중 하나"),
                    "blocked_reason": opt_str_schema("blocked 상태의 사유"),
                    "steps": json!({
                        "type": "array",
                        "maxItems": 12,
                        "items": {
                            "type": "object",
                            "properties": {
                                "content": str_schema("단계 내용(160자 이내)"),
                                "status": str_schema("pending, in_progress, blocked, completed 중 하나"),
                                "owner_bot_id": opt_str_schema("담당 봇의 안정적인 peer id"),
                                "evidence": opt_str_schema("검증된 근거(240자 이내)"),
                            },
                            "required": ["content", "status"],
                            "additionalProperties": false,
                        },
                        "description": "전체 단계 목록. positional index가 유지되어야 합니다."
                    }),
                    "facts": str_array_schema("검증된 사실 목록(최대 12개, 각 200자 이내)"),
                    "linked_mission_id": {"type": ["integer", "null"], "description": "연결된 미션 ID"},
                    "clear": bool_schema("true면 계획 삭제. bot-report 정합성 턴에서는 금지"),
                    "expected_instance_id": opt_str_schema("갱신/삭제할 서버 고정 instance_id"),
                    "expected_revision": {"type": ["integer", "null"], "description": "갱신/삭제할 서버 고정 revision"},
                }),
                &["goal", "phase", "steps", "facts"],
            ),
        ),
        tool_def(
            "read_spill",
            "현재 작업 범위에 저장된 큰 도구 출력의 일부를 읽습니다. spill_id는 반드시 현재 범위 소유여야 하며 한 번에 최대 4,000자를 읽습니다.",
            schema_object(
                json!({
                    "spill_id": str_schema("읽을 spill 핸들 ID"),
                    "offset": int_schema("읽기 시작할 Unicode 문자 오프셋(기본 0)"),
                    "limit": int_schema("읽을 문자 수(1-4000, 기본 4000)"),
                }),
                &["spill_id"],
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
            "list_bot_schedules",
            "봇 일정표를 조회합니다. 봇·상태·메인 주제·기간으로 필터링할 수 있습니다.",
            schema_object(
                json!({
                    "bot_id": opt_str_schema("특정 봇 id/표시 이름"),
                    "status": opt_str_schema("pending, done, hold, deferred 중 하나"),
                    "theme": opt_str_schema("메인 주제 필터"),
                    "from": opt_str_schema("조회 시작 ISO-8601 시각"),
                    "to": opt_str_schema("조회 종료 ISO-8601 시각"),
                }),
                &[],
            ),
        ),
        tool_def(
            "upsert_bot_schedule",
            "봇의 시간별 할 일을 일정표에 등록하거나 갱신합니다. 메인 주제(theme), 짧은 할 일(title), 왜 하는지(why), 실행 시각(scheduled_at)이 필수입니다.",
            schema_object(
                json!({
                    "id": int_schema("기존 일정 ID(갱신 시)"),
                    "bot_id": str_schema("일정을 수행할 실제 에이전트 봇 id/표시 이름"),
                    "theme": str_schema("메인 주제"),
                    "title": str_schema("짧은 할 일 제목"),
                    "why": str_schema("왜 하는지(배경·목적)"),
                    "scheduled_at": str_schema("실행 예정 ISO-8601 시각"),
                    "duration_min": int_schema("예상 소요 시간(분)"),
                    "status": opt_str_schema("pending, done, hold, deferred 중 하나(기본 pending)"),
                    "details": opt_str_schema("추가 세부 사항"),
                    "task_id": int_schema("연결된 업무 ID"),
                    "room_id": opt_str_schema("연결된 방 ID"),
                    "deferred_from": opt_str_schema("이연된 원래 시각"),
                    "defer_reason": opt_str_schema("이연 사유"),
                }),
                &["bot_id", "theme", "title", "why", "scheduled_at"],
            ),
        ),
        tool_def(
            "update_bot_schedule_status",
            "봇 일정의 상태(완료·미완료·보류·이연)와 필요한 메모를 갱신합니다.",
            schema_object(
                json!({
                    "id": int_schema("일정 ID"),
                    "status": str_schema("pending, done, hold, deferred 중 하나"),
                    "scheduled_at": opt_str_schema("변경할 실행 예정 ISO-8601 시각"),
                    "defer_reason": opt_str_schema("이연·보류 사유"),
                    "details": opt_str_schema("추가 세부 사항"),
                    "why": opt_str_schema("왜 하는지(배경·목적)"),
                }),
                &["id", "status"],
            ),
        ),
        tool_def(
            "delete_bot_schedule",
            "봇 일정표에서 일정을 삭제합니다. 삭제는 확인이 필요합니다.",
            schema_object(
                json!({
                    "id": int_schema("삭제할 일정 ID"),
                    "reason": opt_str_schema("삭제 사유"),
                }),
                &["id"],
            ),
        ),
        tool_def(
            "list_shared_states",
            "확정 결정·공유 진척 원장(shared_states SSOT)을 조회합니다. 기본값은 활성(active_only=true) 항목만 반환합니다.",
            schema_object(
                json!({
                    "active_only": bool_schema("활성 항목만 조회 여부(기본 true, false면 대체된 과거 이력 포함)"),
                    "bot_id": opt_str_schema("특정 봇 id/표시 이름"),
                    "status": opt_str_schema("in_progress, decided, blocked, done, dropped 중 하나"),
                    "topic": opt_str_schema("주제(topic) 부분 검색어"),
                    "needs_ceo_decision": bool_schema("CEO 결정 필요 항목만 필터링"),
                    "q": opt_str_schema("주제·요약·다음 행동·봇 이름 통합 검색어"),
                    "limit": int_schema("최대 조회 건수(1~50)"),
                }),
                &[],
            ),
        ),
        tool_def(
            "record_shared_state",
            "확정 결정·공유 진척·막힘·완료·중단 사안을 공용 원장(shared_states SSOT)에 기록합니다. scheduled_at을 지정하면 해당 봇 일정표에도 자동 연동됩니다.",
            schema_object(
                json!({
                    "topic": str_schema("사안 주제(1~120자)"),
                    "summary": str_schema("현재 확정·진척 요약(1~600자)"),
                    "status": opt_str_schema("in_progress, decided, blocked, done, dropped 중 하나(기본 decided)"),
                    "next_action": opt_str_schema("다음 행동(최대 240자)"),
                    "needs_ceo_decision": bool_schema("대표님/CEO 결정이 필요한지 여부"),
                    "bot_id": opt_str_schema("관련 에이전트 봇 id/표시 이름(scheduled_at 신규 일정 연동 시 필수)"),
                    "schedule_id": int_schema("연결할 기존 봇 일정 ID(>0)"),
                    "scheduled_at": opt_str_schema("봇 일정표 자동 연동 시 실행 예정 ISO-8601 시각"),
                    "duration_min": int_schema("예상 소요 시간(분, 15~1440)"),
                    "theme": opt_str_schema("연동 일정의 메인 주제(생략 시 topic 사용)"),
                    "supersedes_id": int_schema("명시적으로 대체할 기존 원장 항목 ID(>0)"),
                    "task_id": int_schema("연결할 업무 ID(>0)"),
                }),
                &["topic", "summary"],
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
            "ask_bot_status",
            "Ask an internal agent bot for a read-only status/progress update or report (no confirmation card needed in interactive turns, up to 5 distinct bots/turn; NEVER use for work directives or edits — use send_message_to_bot for those).",
            schema_object(
                json!({
                    "bot_id": str_schema("internal agent bot id/display name"),
                    "topic": str_schema("status topic or report subject"),
                    "question": str_schema("read-only status/progress question"),
                }),
                &["bot_id", "topic", "question"],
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
            "list_missions",
            "등록된 멀티스텝 미션 목록과 진행 상태를 조회합니다.",
            schema_object(json!({}), &[]),
        ),
        tool_def(
            "diagnose_stuck_task",
            "막히거나 응답이 없는 업무의 원인(담당 봇 오프라인·승인 대기·최근 응답 없음·미배정·작업 중)을 진단합니다.",
            schema_object(
                json!({
                    "task_id": int_schema("진단할 특정 업무 ID(선택)"),
                    "bot_id": opt_str_schema("특정 담당 봇 id/표시 이름(선택)"),
                    "query": opt_str_schema("업무 제목·설명·증상 검색어(선택)"),
                }),
                &[],
            ),
        ),
        tool_def(
            "plan_mission",
            "멀티스텝 미션 드래프트(계획안)만 생성합니다. 실제 업무 배정·실행은 하지 않으며, 실행하려면 별도 launch_mission이 필요합니다.",
            schema_object(
                json!({
                    "title": opt_str_schema("미션 제목(선택, 생략 시 goal에서 자동 생성)"),
                    "goal": str_schema("미션 목표"),
                    "steps": json!({
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "depends_on": {
                                    "type": "array",
                                    "items": {"type": "integer", "minimum": 1},
                                    "uniqueItems": true,
                                    "maxItems": 12,
                                    "description": "선행 단계 번호(1-based step index) 배열. auto_plan=false 또는 생략 상태의 explicit steps에서만 사용"
                                }
                            }
                        },
                        "description": "단계 목록(선택, 비어 있으면 auto_plan=true로 자동 계획). 각 단계 depends_on은 1-based 고유 정수 배열"
                    }),
                    "auto_plan": bool_schema("단계 자동 계획 여부(명시한 boolean을 우선 honor; 생략 시 steps가 없거나 비어 있으면 true, non-empty steps면 false)"),
                }),
                &["goal"],
            ),
        ),
        tool_def(
            "launch_mission",
            "드래프트 상태의 미션을 실제로 실행해 각 단계 업무를 담당 봇에게 배정·발송합니다.",
            schema_object(
                json!({"mission_id": int_schema("실행할 미션 ID")}),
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
            "대기 중인 사람 승인 카드를 승인·거절·수정 지시로 결정합니다. revise는 수정 사유(note)가 필수이며, 사용자가 사유를 주지 않았거나 '메모 없이'를 명시한 경우 note를 지어내지 말고 사용자에게 수정 사유를 요청하세요.",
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
        tool_def(
            "list_host_capabilities",
            "각 호스트의 등록된 봇, 미등록 하위 에이전트, 설치된 CLI, 관리 중 CLI 봇 목록을 조회합니다. 봇 추가 전에 먼저 확인하세요.",
            schema_object(
                json!({
                    "host_id": opt_str_schema("특정 호스트 id/별칭(선택, 없으면 전체 호스트)"),
                }),
                &[],
            ),
        ),
        tool_def(
            "register_host_agent",
            "온라인 호스트에 있는 미등록 하위 에이전트를 허브 봇으로 새로 등록합니다. 먼저 list_host_capabilities로 확인하세요.",
            schema_object(
                json!({
                    "host_id": str_schema("호스트 id/표시 이름"),
                    "agent_id": str_schema("호스트에 보고된 하위 에이전트 id"),
                    "alias": opt_str_schema("새 봇 별칭(기본: 에이전트 이름)"),
                    "role": opt_str_schema("역할 태그"),
                    "summary": opt_str_schema("한 줄 소개"),
                }),
                &["host_id", "agent_id"],
            ),
        ),
        tool_def(
            "add_host_cli_bot",
            "호스트에 설치된 CLI(claude/codex/agy/pi/gemini/opencode)로 새 CLI 봇을 추가합니다. 호스트가 오프라인이면 다음 연결 때 자동 반영됩니다.",
            schema_object(
                json!({
                    "host_id": str_schema("호스트 id/표시 이름"),
                    "alias": str_schema("새 CLI 봇 별칭"),
                    "cli": str_schema("claude, codex, agy, pi, gemini, opencode 중 하나"),
                    "cwd": opt_str_schema("작업 경로"),
                    "agent_id": opt_str_schema("연결할 하위 에이전트 id"),
                    "auto_approve": bool_schema("호스트에서 자동 승인 여부"),
                    "enabled": bool_schema("활성 여부"),
                }),
                &["host_id", "alias", "cli"],
            ),
        ),
        tool_def(
            "update_room",
            "그룹 대화방의 이름·참여자·봇 릴레이 설정을 수정합니다.",
            schema_object(
                json!({
                    "room_id": str_schema("그룹방 id 또는 이름"),
                    "name": opt_str_schema("새 방 이름"),
                    "members": opt_str_schema("참여자 전체 교체 목록"),
                    "add_members": str_array_schema("추가할 참여자 목록"),
                    "remove_members": str_array_schema("제외할 참여자 목록"),
                    "bot_relay": bool_schema("봇 릴레이 허용 여부"),
                }),
                &["room_id"],
            ),
        ),
        tool_def(
            "delete_room",
            "그룹 대화방을 삭제(목록에서 숨김)합니다. 기존 메시지는 보존됩니다. 업무방(task:*)은 hide_task_room을 사용하세요.",
            schema_object(
                json!({"room_id": str_schema("삭제할 그룹방 id 또는 이름")}),
                &["room_id"],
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
        "todo_write" => {
            let steps_value = args.get("steps").cloned().unwrap_or_else(|| json!([]));
            let steps: Vec<WorkingPlanStep> = serde_json::from_value(steps_value)
                .map_err(|error| format!("{name}: invalid `steps`: {error}"))?;
            Ok(HubBotAction::TodoWrite {
                goal: req_string(args, "goal", name)?,
                phase: req_string(args, "phase", name)?,
                blocked_reason: opt_string(args, "blocked_reason"),
                steps,
                facts: string_list_value(args.get("facts")),
                linked_mission_id: opt_i64(args, "linked_mission_id"),
                clear: opt_bool(args, "clear").unwrap_or(false),
                expected_instance_id: opt_string(args, "expected_instance_id"),
                expected_revision: opt_i64(args, "expected_revision"),
            })
        }
        "read_spill" => Ok(HubBotAction::ReadSpill {
            spill_id: req_string(args, "spill_id", name)?,
            offset: opt_u32(args, "offset"),
            limit: opt_u32(args, "limit"),
        }),
        "fleet_health_audit" => Ok(HubBotAction::FleetHealthAudit),
        "list_tasks" => Ok(HubBotAction::ListTasks {
            bot_id: opt_string_any(args, &["bot_id", "peer_id", "assignee"]),
            status: opt_string(args, "status"),
            limit: opt_u32(args, "limit"),
        }),
        "list_bot_schedules" => Ok(HubBotAction::ListBotSchedules {
            bot_id: opt_string_any(args, &["bot_id", "peer_id", "assignee"]),
            status: opt_string(args, "status").map(|value| value.to_ascii_lowercase()),
            theme: opt_string(args, "theme"),
            from: opt_string_any(args, &["from", "scheduled_from"]),
            to: opt_string_any(args, &["to", "scheduled_to"]),
        }),
        "list_shared_states" => Ok(HubBotAction::ListSharedStates {
            active_only: opt_bool(args, "active_only"),
            bot_id: opt_string_any(args, &["bot_id", "peer_id"]),
            status: opt_string(args, "status").map(|value| value.to_ascii_lowercase()),
            topic: opt_string(args, "topic"),
            needs_ceo_decision: opt_bool(args, "needs_ceo_decision"),
            q: opt_string(args, "q"),
            limit: opt_u32(args, "limit").map(|value| value.clamp(1, 50)),
        }),
        "record_shared_state" => Ok(HubBotAction::RecordSharedState {
            topic: req_string(args, "topic", name)?,
            summary: req_string(args, "summary", name)?,
            status: opt_string(args, "status").map(|value| value.to_ascii_lowercase()),
            next_action: opt_string(args, "next_action"),
            needs_ceo_decision: opt_bool(args, "needs_ceo_decision"),
            bot_id: opt_string_any(args, &["bot_id", "peer_id"]),
            schedule_id: opt_i64(args, "schedule_id"),
            scheduled_at: opt_string(args, "scheduled_at"),
            duration_min: opt_i64(args, "duration_min"),
            theme: opt_string(args, "theme"),
            supersedes_id: opt_i64(args, "supersedes_id"),
            task_id: opt_i64(args, "task_id"),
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
        "ask_bot_status" => Ok(HubBotAction::AskBotStatus {
            bot_id: req_string(args, "bot_id", name)?,
            topic: req_string(args, "topic", name)?,
            question: req_string(args, "question", name)?,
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
        "list_missions" => Ok(HubBotAction::ListMissions),
        "diagnose_stuck_task" => Ok(HubBotAction::DiagnoseStuckTask {
            task_id: opt_i64(args, "task_id"),
            bot_id: opt_string_any(args, &["bot_id", "peer_id", "assignee"]),
            query: opt_string(args, "query"),
        }),
        "plan_mission" => {
            let steps = args.get("steps").and_then(Value::as_array).cloned();
            // Contract: an explicit boolean is always honored. When omitted,
            // empty/missing steps request automatic planning, while explicit
            // non-empty steps are preserved by disabling auto_plan.
            let auto_plan = opt_bool(args, "auto_plan")
                .unwrap_or_else(|| steps.as_ref().map(Vec::is_empty).unwrap_or(true));
            Ok(HubBotAction::PlanMission {
                title: opt_string(args, "title"),
                goal: req_string(args, "goal", name)?,
                steps,
                auto_plan,
            })
        }
        "launch_mission" => Ok(HubBotAction::LaunchMission {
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
        "upsert_bot_schedule" => Ok(HubBotAction::UpsertBotSchedule {
            id: opt_i64(args, "id"),
            bot_id: req_string(args, "bot_id", name)?,
            theme: req_string(args, "theme", name)?,
            title: req_string(args, "title", name)?,
            why: req_string(args, "why", name)?,
            scheduled_at: req_string(args, "scheduled_at", name)?,
            duration_min: opt_i64(args, "duration_min"),
            status: opt_string(args, "status").map(|value| value.to_ascii_lowercase()),
            details: opt_string_any(args, &["details", "description", "notes"]),
            task_id: opt_i64(args, "task_id"),
            room_id: opt_string(args, "room_id"),
            deferred_from: opt_string(args, "deferred_from"),
            defer_reason: opt_string(args, "defer_reason"),
        }),
        "update_bot_schedule_status" => Ok(HubBotAction::UpdateBotScheduleStatus {
            id: req_i64(args, "id", name)?,
            status: req_string(args, "status", name)?.to_ascii_lowercase(),
            scheduled_at: opt_string(args, "scheduled_at"),
            defer_reason: opt_string(args, "defer_reason"),
            details: opt_string_any(args, &["details", "description", "notes"]),
            why: opt_string(args, "why"),
        }),
        "delete_bot_schedule" => Ok(HubBotAction::DeleteBotSchedule {
            id: req_i64(args, "id", name)?,
            reason: opt_string(args, "reason"),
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
        "list_host_capabilities" => Ok(HubBotAction::ListHostCapabilities {
            host_id: opt_string_any(args, &["host_id", "host", "peer_id"]),
        }),
        "register_host_agent" => Ok(HubBotAction::RegisterHostAgent {
            host_id: opt_string_any(args, &["host_id", "host"])
                .ok_or_else(|| format!("{name}: missing or empty `host_id`"))?,
            agent_id: req_string(args, "agent_id", name)?,
            alias: opt_string(args, "alias"),
            role: opt_string(args, "role"),
            summary: opt_string(args, "summary"),
        }),
        "add_host_cli_bot" => Ok(HubBotAction::AddHostCliBot {
            host_id: opt_string_any(args, &["host_id", "host"])
                .ok_or_else(|| format!("{name}: missing or empty `host_id`"))?,
            alias: req_string(args, "alias", name)?,
            cli: req_string(args, "cli", name)?.to_ascii_lowercase(),
            cwd: opt_string(args, "cwd"),
            agent_id: opt_string(args, "agent_id"),
            auto_approve: opt_bool(args, "auto_approve"),
            enabled: opt_bool(args, "enabled"),
        }),
        "update_room" => Ok(HubBotAction::UpdateRoom {
            room_id: opt_string_any(args, &["room_id", "room"])
                .ok_or_else(|| format!("{name}: missing or empty `room_id`"))?,
            name: opt_string(args, "name"),
            members: opt_string_list(args, "members"),
            add_members: opt_string_list(args, "add_members"),
            remove_members: opt_string_list(args, "remove_members"),
            bot_relay: opt_bool(args, "bot_relay"),
        }),
        "delete_room" => Ok(HubBotAction::DeleteRoom {
            room_id: opt_string_any(args, &["room_id", "room"])
                .ok_or_else(|| format!("{name}: missing or empty `room_id`"))?,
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

fn valid_bot_schedule_status(status: &str) -> bool {
    matches!(status, "pending" | "done" | "hold" | "deferred")
}

fn valid_shared_state_status(status: &str) -> bool {
    matches!(
        status,
        "in_progress" | "decided" | "blocked" | "done" | "dropped"
    )
}

fn valid_schedule_timestamp(value: &str) -> bool {
    DateTime::parse_from_rfc3339(value.trim()).is_ok()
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

/// CLI kinds the broker accepts for host CLI-bot provisioning.
fn valid_cli(cli: &str) -> bool {
    matches!(
        cli,
        "claude" | "codex" | "agy" | "pi" | "gemini" | "opencode"
    )
}

/// Broker `agent_id` contract: `^[a-z0-9][a-z0-9_-]{0,63}$` (trimmed lowercase).
fn valid_agent_id_format(raw: &str) -> bool {
    let value = raw.trim().to_ascii_lowercase();
    let mut chars = value.chars();
    match chars.next() {
        Some(first) if first.is_ascii_lowercase() || first.is_ascii_digit() => {}
        _ => return false,
    }
    value.len() <= 64
        && chars.all(|ch| ch.is_ascii_alphanumeric() || ch == '_' || ch == '-')
        && !value.is_empty()
}

/// Aliases the broker reserves for the built-in HubBot peer.
fn reserved_peer_alias(alias: &str) -> bool {
    let lowered = alias.trim().to_ascii_lowercase();
    lowered == "hubbot" || lowered == "허브봇"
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
        HubBotAction::AskBotStatus {
            bot_id,
            topic,
            question,
        } => nonblank(bot_id) && nonblank(topic) && nonblank(question),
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
        HubBotAction::CancelMission { mission_id } | HubBotAction::LaunchMission { mission_id } => {
            positive_id(*mission_id)
        }
        HubBotAction::ListMissions => true,
        HubBotAction::DiagnoseStuckTask { task_id, .. } => task_id.is_none_or(positive_id),
        HubBotAction::PlanMission { goal, .. } => nonblank(goal),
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
        HubBotAction::ListBotSchedules { .. } => true,
        HubBotAction::UpsertBotSchedule {
            id,
            bot_id,
            theme,
            title,
            why,
            scheduled_at,
            duration_min,
            status,
            task_id,
            ..
        } => {
            id.is_none_or(positive_id)
                && nonblank(bot_id)
                && nonblank(theme)
                && nonblank(title)
                && nonblank(why)
                && nonblank(scheduled_at)
                && valid_schedule_timestamp(scheduled_at)
                && duration_min.is_none_or(|minutes| minutes > 0)
                && status.as_deref().is_none_or(valid_bot_schedule_status)
                && task_id.is_none_or(positive_id)
        }
        HubBotAction::UpdateBotScheduleStatus {
            id,
            status,
            scheduled_at,
            ..
        } => {
            positive_id(*id)
                && valid_bot_schedule_status(status)
                && scheduled_at.as_deref().is_none_or(valid_schedule_timestamp)
        }
        HubBotAction::DeleteBotSchedule { id, .. } => positive_id(*id),
        HubBotAction::ListSharedStates { status, .. } => {
            status.as_deref().is_none_or(valid_shared_state_status)
        }
        HubBotAction::RecordSharedState {
            topic,
            summary,
            status,
            next_action,
            schedule_id,
            scheduled_at,
            duration_min,
            supersedes_id,
            task_id,
            ..
        } => {
            let topic_len = topic.trim().chars().count();
            let summary_len = summary.trim().chars().count();
            (1..=120).contains(&topic_len)
                && (1..=600).contains(&summary_len)
                && next_action
                    .as_deref()
                    .is_none_or(|value| value.trim().chars().count() <= 240)
                && status.as_deref().is_none_or(valid_shared_state_status)
                && scheduled_at.as_deref().is_none_or(valid_schedule_timestamp)
                && duration_min.is_none_or(|minutes| (15..=1440).contains(&minutes))
                && schedule_id.is_none_or(positive_id)
                && supersedes_id.is_none_or(positive_id)
                && task_id.is_none_or(positive_id)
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
        HubBotAction::TodoWrite {
            goal, phase, steps, ..
        } => {
            nonblank(goal)
                && matches!(phase.as_str(), "active" | "paused" | "blocked" | "complete")
                && steps.iter().all(|step| {
                    nonblank(&step.content)
                        && matches!(
                            step.status.as_str(),
                            "pending" | "in_progress" | "blocked" | "completed"
                        )
                })
        }
        HubBotAction::ReadSpill {
            spill_id, limit, ..
        } => nonblank(spill_id) && limit.is_none_or(|value| value > 0 && value <= 4_000),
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
        HubBotAction::ListHostCapabilities { .. } => true,
        HubBotAction::RegisterHostAgent {
            host_id,
            agent_id,
            alias,
            ..
        } => {
            nonblank(host_id)
                && nonblank(agent_id)
                && valid_agent_id_format(agent_id)
                && alias
                    .as_deref()
                    .is_none_or(|alias| nonblank(alias) && alias.trim().len() <= 64)
        }
        HubBotAction::AddHostCliBot {
            host_id,
            alias,
            cli,
            agent_id,
            ..
        } => {
            nonblank(host_id)
                && nonblank(alias)
                && valid_cli(cli)
                && agent_id.as_deref().is_none_or(valid_agent_id_format)
        }
        HubBotAction::UpdateRoom {
            room_id,
            name,
            members,
            add_members,
            remove_members,
            bot_relay,
        } => {
            nonblank(room_id)
                && name.as_deref().is_none_or(nonblank)
                && (name.is_some()
                    || members.is_some()
                    || add_members.is_some()
                    || remove_members.is_some()
                    || bot_relay.is_some())
                && !(members.is_some() && (add_members.is_some() || remove_members.is_some()))
                && members.as_ref().is_none_or(|members| !members.is_empty())
        }
        HubBotAction::DeleteRoom { room_id } => nonblank(room_id),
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
    if let HubBotAction::AskBotStatus { bot_id, .. } = action {
        let valid_internal_target = resolve_peer(bot_id, peers).is_some_and(|peer| {
            classify_peer_info(peer) == TARGET_AGENT_BOT && !peer.is_explicit_external()
        });
        if !valid_internal_target {
            return DECISION_DENY;
        }
    }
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

/// Raw id of one broker room row ("" when absent).
fn room_row_id(room: &Value) -> &str {
    room.get("id").and_then(Value::as_str).unwrap_or_default()
}

/// User-facing title of one broker room row: `name`/`title`/`label` when set,
/// falling back to the raw id.
fn room_row_title(room: &Value) -> String {
    ["name", "title", "label"]
        .into_iter()
        .find_map(|key| {
            room.get(key)
                .and_then(Value::as_str)
                .map(str::trim)
                .filter(|value| !value.is_empty())
        })
        .unwrap_or_else(|| room_row_id(room))
        .to_owned()
}

/// Current member ids of one broker room row.
fn room_row_members(room: &Value) -> Vec<String> {
    room.get("members")
        .and_then(Value::as_array)
        .map(|members| {
            members
                .iter()
                .filter_map(|member| {
                    member
                        .as_str()
                        .map(str::trim)
                        .filter(|value| !value.is_empty())
                        .map(str::to_owned)
                })
                .collect()
        })
        .unwrap_or_default()
}

/// Resolve one group room by exact id, or by exact case-insensitive name
/// among `grp:*` rooms. Several same-named `grp:*` rooms are an ambiguity
/// error listing their ids instead of a silent pick.
fn resolve_group_room_row<'a>(raw: &str, rooms: &'a [Value]) -> Result<&'a Value, String> {
    let needle = raw.trim();
    if needle.is_empty() {
        return Err("방을 지정해 주세요.".to_owned());
    }
    if let Some(room) = rooms.iter().find(|room| room_row_id(room) == needle) {
        return Ok(room);
    }
    let named: Vec<&Value> = rooms
        .iter()
        .filter(|room| {
            room_row_id(room).starts_with("grp:")
                && !room_row_title(room).is_empty()
                && room_row_title(room).eq_ignore_ascii_case(needle)
        })
        .collect();
    match named.len() {
        0 => Err(format!(
            "'{needle}'에 해당하는 그룹 대화방을 찾을 수 없습니다."
        )),
        1 => Ok(named[0]),
        _ => {
            let ids = named
                .iter()
                .map(|room| room_row_id(room))
                .collect::<Vec<_>>()
                .join(", ");
            Err(format!(
                "'{needle}' 이름의 그룹 대화방이 여러 개({ids})라 자동으로 고를 수 없습니다. 방을 지정해 주세요."
            ))
        }
    }
}

/// Resolve one room-member target to a canonical peer id. Server hosts are
/// never valid room members; virtual `dashboard`/`human` labels pass only
/// when they are already listed in the room's existing members.
fn resolve_room_member(
    raw: &str,
    peers: &[PeerInfo],
    existing_members: &[String],
) -> Result<String, String> {
    let needle = raw.trim();
    if needle.is_empty() {
        return Err("빈 참여자 이름은 사용할 수 없습니다.".to_owned());
    }
    if let Some(peer) = resolve_peer(needle, peers) {
        if classify_peer_info(peer) == TARGET_HOST {
            return Err(format!(
                "서버 호스트({})은(는) 실행 환경이라 대화방 참여자가 될 수 없습니다.",
                peer.display_label()
            ));
        }
        return Ok(peer.id.clone());
    }
    if existing_members
        .iter()
        .any(|member| member.eq_ignore_ascii_case(needle))
    {
        return Ok(needle.to_ascii_lowercase());
    }
    Err(format!("찾을 수 없는 참여자: {needle}"))
}

/// Compute the final member id list for an `update_room` call: an explicit
/// `members` replacement, or the room's current members plus additions and
/// then removals (additions first, removals last, deduplicated).
fn merged_room_members(
    room: Option<&Value>,
    members: Option<&Vec<String>>,
    add_members: Option<&Vec<String>>,
    remove_members: Option<&Vec<String>>,
    peers: &[PeerInfo],
) -> Result<Vec<String>, String> {
    let current = room.map(room_row_members).unwrap_or_default();
    let push_unique = |list: &mut Vec<String>, id: String| {
        if !id.is_empty() && !list.iter().any(|existing| existing == &id) {
            list.push(id);
        }
    };
    let mut resolved = Vec::new();
    if let Some(members) = members {
        for member in members {
            let id = resolve_room_member(member, peers, &current)?;
            push_unique(&mut resolved, id);
        }
    } else {
        for member in &current {
            push_unique(&mut resolved, member.clone());
        }
        for member in add_members.iter().flat_map(|members| members.iter()) {
            let id = resolve_room_member(member, peers, &current)?;
            push_unique(&mut resolved, id);
        }
    }
    for member in remove_members.iter().flat_map(|members| members.iter()) {
        let id = resolve_room_member(member, peers, &current)?;
        resolved.retain(|existing| !existing.eq_ignore_ascii_case(&id));
    }
    if resolved.is_empty() {
        return Err("그룹 대화방에는 참여자가 1명 이상 남아야 합니다.".to_owned());
    }
    if resolved.len() > 64 {
        return Err("참여자는 최대 64명까지 지정할 수 있습니다.".to_owned());
    }
    Ok(resolved)
}

/// Resolve an `openbot-host` peer target by id/alias/display/agent name.
fn resolve_host_peer<'a>(target: &str, peers: &'a [PeerInfo]) -> Option<&'a PeerInfo> {
    peers
        .iter()
        .find(|peer| peer.matches_target(target) && classify_peer_info(peer) == TARGET_HOST)
}

/// Effective alias for registering a host sub-agent: trimmed explicit alias,
/// falling back to the matching host-reported agent name, then the agent id.
fn effective_register_alias(host: &PeerInfo, agent_id: &str, explicit: Option<&String>) -> String {
    if let Some(alias) = explicit
        .map(|alias| alias.trim())
        .filter(|alias| !alias.is_empty())
    {
        return alias.to_owned();
    }
    host.agents
        .iter()
        .find(|agent| {
            agent
                .get("id")
                .and_then(Value::as_str)
                .is_some_and(|id| id == agent_id)
        })
        .and_then(|agent| {
            agent
                .get("name")
                .and_then(Value::as_str)
                .map(str::trim)
                .filter(|name| !name.is_empty())
        })
        .map(str::to_owned)
        .unwrap_or_else(|| agent_id.trim().to_owned())
}

/// Installed CLI names a host reports, strictly filtered by
/// `installed != false`. `None` means the host reported no capability block
/// (unknown), which must never false-block provisioning.
fn host_installed_clis(host: &PeerInfo) -> Option<Vec<String>> {
    let raw = host
        .host_capabilities
        .as_ref()?
        .get("installed_clis")?
        .as_array()?;
    Some(
        raw.iter()
            .filter_map(|entry| {
                let installed = entry.get("installed").and_then(Value::as_bool);
                (installed != Some(false))
                    .then(|| entry.get("cli").and_then(Value::as_str))
                    .flatten()
                    .map(str::to_owned)
            })
            .collect(),
    )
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
    let peers = ctx.map(|ctx| parse_peer_infos(&ctx.peers));
    match action {
        HubBotAction::CreateRoom { name, .. } => {
            // The participant roster is already rendered on a dedicated
            // preview line right below ("참여자: …"), so the summary line
            // stays clean.
            return format!("그룹방 '{}'을(를) 만듭니다", clip_chars(name, 60));
        }
        HubBotAction::ListHostCapabilities { host_id } => {
            return match host_id {
                Some(host) => {
                    let label = peers
                        .as_deref()
                        .and_then(|peers| resolve_host_peer(host, peers))
                        .map(PeerInfo::display_label)
                        .unwrap_or_else(|| host.trim().to_owned());
                    format!("호스트 '{label}'의 설치 CLI와 봇 구성을 조회합니다")
                }
                None => "호스트별 설치 CLI와 봇 구성을 조회합니다".to_owned(),
            };
        }
        HubBotAction::RegisterHostAgent {
            host_id,
            agent_id,
            alias,
            ..
        } => {
            let host_label = peers
                .as_deref()
                .and_then(|peers| resolve_host_peer(host_id, peers))
                .map(|host| {
                    let alias = effective_register_alias(host, agent_id, alias.as_ref());
                    (host.display_label(), alias)
                });
            return match host_label {
                Some((host_name, effective_alias)) => format!(
                    "호스트 '{host_name}'의 하위 에이전트 '{agent_id}'을(를) 새 봇 '{effective_alias}'(으)로 등록합니다"
                ),
                None => format!("호스트 하위 에이전트 '{agent_id}'을(를) 새 봇으로 등록합니다"),
            };
        }
        HubBotAction::AddHostCliBot {
            host_id,
            alias,
            cli,
            cwd,
            ..
        } => {
            let host = peers
                .as_deref()
                .and_then(|peers| resolve_host_peer(host_id, peers));
            let host_name = host.map(PeerInfo::display_label);
            let offline_note = host
                .filter(|host| {
                    host.status
                        .as_deref()
                        .unwrap_or_default()
                        .eq_ignore_ascii_case("offline")
                })
                .map(|_| " (현재 오프라인이므로 연결 시 자동 반영)")
                .unwrap_or("");
            let cwd_note = cwd
                .as_deref()
                .map(|cwd| format!(" (작업 경로: {cwd})"))
                .unwrap_or_default();
            return match host_name {
                Some(host_name) => format!(
                    "호스트 '{host_name}'에 {cli} CLI 봇 '{alias}'을(를) 추가합니다{cwd_note}{offline_note}"
                ),
                None => format!("{cli} CLI 봇 '{alias}'을(를) 추가합니다{cwd_note}"),
            };
        }
        HubBotAction::UpdateRoom { room_id, .. } => {
            if let Some(rooms) = ctx.map(|ctx| ctx.rooms.as_slice())
                && let Ok(room) = resolve_group_room_row(room_id, rooms)
            {
                return format!(
                    "그룹 대화방 '{}'을(를) 수정합니다",
                    clip_chars(&room_row_title(room), 60)
                );
            }
        }
        HubBotAction::DeleteRoom { room_id } => {
            if let Some(rooms) = ctx.map(|ctx| ctx.rooms.as_slice())
                && let Ok(room) = resolve_group_room_row(room_id, rooms)
            {
                return format!(
                    "그룹 대화방 '{}'을(를) 삭제(목록에서 숨김)합니다 (기존 메시지는 보존됩니다)",
                    clip_chars(&room_row_title(room), 60)
                );
            }
        }
        _ => {}
    }
    let user_tz = ctx.and_then(BrokerContext::effective_user_timezone);
    action_summary_plain(action, peers.as_deref().unwrap_or(&[]), user_tz.as_deref())
}

pub(crate) fn format_iso_in_user_tz(raw: &str, tz_name: &str) -> String {
    let Ok(parsed) = DateTime::parse_from_rfc3339(raw) else {
        return raw.to_owned();
    };
    let timezone = tz_name.parse::<Tz>().unwrap_or(chrono_tz::UTC);
    let local = parsed.with_timezone(&timezone);
    if tz_name == "Asia/Seoul" {
        local.format("%Y-%m-%d %H:%M KST").to_string()
    } else if timezone == chrono_tz::UTC {
        local.format("%Y-%m-%d %H:%M UTC").to_string()
    } else {
        format!(
            "{} (UTC{})",
            local.format("%Y-%m-%d %H:%M"),
            local.format("%:z")
        )
    }
}

fn action_summary_plain(
    action: &HubBotAction,
    peers: &[PeerInfo],
    user_tz: Option<&str>,
) -> String {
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
        HubBotAction::ListBotSchedules { .. } => "봇 일정표를 조회합니다".to_owned(),
        HubBotAction::UpsertBotSchedule {
            bot_id,
            theme,
            title,
            ..
        } => format!(
            "{}의 일정 '{}'({})을(를) 일정표에 저장합니다",
            peer_label_for(bot_id, peers),
            clip_chars(title, 60),
            clip_chars(theme, 40)
        ),
        HubBotAction::UpdateBotScheduleStatus { id, status, .. } => {
            format!("봇 일정 #{id} 상태를 '{status}'(으)로 변경합니다")
        }
        HubBotAction::DeleteBotSchedule { id, .. } => {
            format!("봇 일정 #{id}을(를) 일정표에서 삭제합니다")
        }
        HubBotAction::ListSharedStates { .. } => {
            "공용 원장(확정 결정·진척)을 조회합니다".to_owned()
        }
        HubBotAction::RecordSharedState { topic, status, .. } => {
            let status_label = status.as_deref().unwrap_or("decided");
            format!(
                "공용 원장에 '{}' 상태를 '{}'로 기록합니다",
                clip_chars(topic, 60),
                status_label
            )
        }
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
        HubBotAction::AskBotStatus {
            bot_id,
            topic,
            question,
        } => format!(
            "{}에게 '{}' 현황을 확인합니다: {}",
            peer_label_for(bot_id, peers),
            clip_chars(topic, 50),
            clip_chars(question, 80)
        ),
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
                let display_due = user_tz
                    .map(|tz| format_iso_in_user_tz(due_at, tz))
                    .unwrap_or_else(|| due_at.to_owned());
                summary.push_str(&format!(" (마감 {display_due})"));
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
        HubBotAction::CreateRoom { name, .. } => {
            format!("그룹방 '{}'을(를) 만듭니다", clip_chars(name, 60))
        }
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
        HubBotAction::ListMissions => "미션 목록을 조회합니다".to_owned(),
        HubBotAction::DiagnoseStuckTask {
            task_id,
            bot_id,
            query,
        } => {
            if let Some(id) = task_id {
                format!("업무 #{id}의 정체 원인을 진단합니다")
            } else if let Some(bot) = bot_id {
                format!("{}의 막힌 업무를 진단합니다", peer_label_for(bot, peers))
            } else if let Some(q) = query {
                format!("'{}' 관련 막힌 업무를 진단합니다", clip_chars(q, 40))
            } else {
                "진행 중·막힌 업무의 원인을 진단합니다".to_owned()
            }
        }
        HubBotAction::PlanMission { title, goal, .. } => {
            let label = title
                .as_deref()
                .map(str::trim)
                .filter(|value| !value.is_empty())
                .unwrap_or(goal);
            format!("미션 드래프트 '{}'을(를) 계획합니다", clip_chars(label, 60))
        }
        HubBotAction::LaunchMission { mission_id } => {
            format!("미션 #{mission_id}을(를) 시작합니다")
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
        HubBotAction::ListHostCapabilities { host_id } => match host_id {
            Some(host) => format!("호스트 '{}'의 설치 CLI와 봇 구성을 조회합니다", host.trim()),
            None => "호스트별 설치 CLI와 봇 구성을 조회합니다".to_owned(),
        },
        HubBotAction::RegisterHostAgent {
            host_id,
            agent_id,
            alias,
            ..
        } => {
            let host_label = peer_label_for(host_id, peers);
            let alias_label = alias
                .as_deref()
                .map(str::trim)
                .filter(|alias| !alias.is_empty())
                .unwrap_or(agent_id.trim());
            format!(
                "호스트 '{host_label}'의 하위 에이전트 '{agent_id}'을(를) 새 봇 '{alias_label}'(으)로 등록합니다"
            )
        }
        HubBotAction::AddHostCliBot {
            host_id,
            alias,
            cli,
            cwd,
            ..
        } => {
            let cwd_note = cwd
                .as_deref()
                .map(|cwd| format!(" (작업 경로: {cwd})"))
                .unwrap_or_default();
            format!(
                "호스트 '{}'에 {cli} CLI 봇 '{alias}'을(를) 추가합니다{cwd_note}",
                peer_label_for(host_id, peers)
            )
        }
        HubBotAction::UpdateRoom { room_id, .. } => {
            format!("그룹 대화방 '{}'을(를) 수정합니다", room_id.trim())
        }
        HubBotAction::DeleteRoom { room_id } => format!(
            "그룹 대화방 '{}'을(를) 삭제(목록에서 숨김)합니다 (기존 메시지는 보존됩니다)",
            room_id.trim()
        ),
        HubBotAction::TodoWrite { goal, clear, .. } => {
            if *clear {
                "현재 작업 범위의 작업 계획을 삭제합니다".to_owned()
            } else {
                format!(
                    "현재 작업 범위의 작업 계획 '{}'을(를) 저장합니다",
                    clip_chars(goal, 60)
                )
            }
        }
        HubBotAction::ReadSpill { spill_id, .. } => {
            format!(
                "큰 도구 출력 '{}'의 일부를 읽습니다",
                clip_chars(spill_id, 40)
            )
        }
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
    match ctx {
        Some(ctx) => action_preview_lines_with_room_context(action, peers, ctx, lines),
        None => action_preview_lines_plain(action, peers, lines, None),
    }
}

/// Context-aware detail lines for the COO room/host actions: resolved peer
/// display names and room titles instead of raw ids and room slugs.
fn action_preview_lines_with_room_context(
    action: &HubBotAction,
    peers: &[PeerInfo],
    ctx: &BrokerContext,
    mut lines: Vec<String>,
) -> Vec<String> {
    let ctx_peers = parse_peer_infos(&ctx.peers);
    let member_labels = |ids: &[String]| -> String {
        ids.iter()
            .map(|id| peer_label_for(id, &ctx_peers))
            .collect::<Vec<_>>()
            .join(", ")
    };
    match action {
        HubBotAction::CreateRoom {
            members, bot_relay, ..
        } => {
            lines.push(format!("참여자: {}", joined_labels(members, peers)));
            lines.push(format!(
                "봇 릴레이: {}",
                if *bot_relay { "허용" } else { "차단" }
            ));
        }
        HubBotAction::ListHostCapabilities { .. } => {}
        HubBotAction::RegisterHostAgent {
            host_id,
            agent_id,
            alias,
            role,
            summary,
        } => {
            if let Some(host) = resolve_host_peer(host_id, &ctx_peers) {
                lines.push(format!("호스트: {}", host.display_label()));
            }
            lines.push(format!("하위 에이전트: {agent_id}"));
            if let Some(alias) = alias
                .as_deref()
                .map(str::trim)
                .filter(|alias| !alias.is_empty())
            {
                lines.push(format!("새 봇 별칭: {alias}"));
            }
            if let Some(role) = role
                .as_deref()
                .map(str::trim)
                .filter(|role| !role.is_empty())
            {
                lines.push(format!("역할: {role}"));
            }
            if let Some(summary) = summary
                .as_deref()
                .map(str::trim)
                .filter(|summary| !summary.is_empty())
            {
                lines.push(format!("소개: {}", clip_chars(summary, 120)));
            }
        }
        HubBotAction::AddHostCliBot {
            host_id,
            alias,
            cli,
            cwd,
            agent_id,
            auto_approve,
            enabled,
        } => {
            if let Some(host) = resolve_host_peer(host_id, &ctx_peers) {
                lines.push(format!("호스트: {}", host.display_label()));
            }
            lines.push(format!("CLI: {cli}"));
            lines.push(format!("별칭: {alias}"));
            if let Some(cwd) = cwd.as_deref().map(str::trim).filter(|cwd| !cwd.is_empty()) {
                lines.push(format!("작업 경로: {cwd}"));
            }
            if let Some(agent_id) = agent_id
                .as_deref()
                .map(str::trim)
                .filter(|agent_id| !agent_id.is_empty())
            {
                lines.push(format!("연결 하위 에이전트: {agent_id}"));
            }
            lines.push(format!(
                "자동 승인: {}",
                if auto_approve.unwrap_or(false) {
                    "허용"
                } else {
                    "차단"
                }
            ));
            lines.push(format!(
                "활성: {}",
                if enabled.unwrap_or(true) {
                    "예"
                } else {
                    "아니오"
                }
            ));
        }
        HubBotAction::UpdateRoom {
            room_id,
            name,
            members,
            add_members,
            remove_members,
            bot_relay,
        } => {
            if let Ok(room) = resolve_group_room_row(room_id, &ctx.rooms) {
                let current = room_row_members(room);
                if !current.is_empty() {
                    lines.push(format!("현재 참여자: {}", member_labels(&current)));
                }
            }
            if let Some(name) = name
                .as_deref()
                .map(str::trim)
                .filter(|name| !name.is_empty())
            {
                lines.push(format!("새 이름: {}", clip_chars(name, 60)));
            }
            if let Some(members) = members {
                lines.push(format!(
                    "참여자 전체 교체: {}",
                    joined_labels(members, peers)
                ));
            }
            if let Some(add) = add_members {
                lines.push(format!("추가: {}", joined_labels(add, peers)));
            }
            if let Some(remove) = remove_members {
                lines.push(format!("제외: {}", joined_labels(remove, peers)));
            }
            if let Some(bot_relay) = bot_relay {
                lines.push(format!(
                    "봇 릴레이: {}",
                    if *bot_relay { "허용" } else { "차단" }
                ));
            }
        }
        HubBotAction::DeleteRoom { .. } => {}
        _ => {
            let user_tz = ctx.effective_user_timezone();
            return action_preview_lines_plain(action, peers, lines, user_tz.as_deref());
        }
    }
    lines
}

fn action_preview_lines_plain(
    action: &HubBotAction,
    peers: &[PeerInfo],
    mut lines: Vec<String>,
    user_tz: Option<&str>,
) -> Vec<String> {
    match action {
        HubBotAction::AskBotStatus {
            bot_id,
            topic,
            question,
        } => {
            lines.push(format!("대상: {}", peer_label_for(bot_id, peers)));
            lines.push(format!("확인 주제: {}", clip_chars(topic, 80)));
            lines.push(format!("확인 질문: {}", clip_chars(question, 120)));
        }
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
                let display_due = if due_at.trim().is_empty() {
                    "해제".to_owned()
                } else {
                    user_tz
                        .map(|tz| format_iso_in_user_tz(due_at, tz))
                        .unwrap_or_else(|| due_at.clone())
                };
                lines.push(format!("마감: {display_due}"));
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
        HubBotAction::CreateRoom {
            members, bot_relay, ..
        } => {
            lines.push(format!("참여자: {}", joined_labels(members, peers)));
            lines.push(format!(
                "봇 릴레이: {}",
                if *bot_relay { "허용" } else { "차단" }
            ));
        }
        HubBotAction::RegisterHostAgent {
            host_id,
            agent_id,
            alias,
            role,
            summary,
        } => {
            lines.push(format!("호스트: {}", peer_label_for(host_id, peers)));
            lines.push(format!("하위 에이전트: {agent_id}"));
            if let Some(alias) = alias
                .as_deref()
                .map(str::trim)
                .filter(|alias| !alias.is_empty())
            {
                lines.push(format!("새 봇 별칭: {alias}"));
            }
            if let Some(role) = role.as_deref().map(str::trim).filter(|r| !r.is_empty()) {
                lines.push(format!("역할: {role}"));
            }
            if let Some(summary) = summary.as_deref().map(str::trim).filter(|s| !s.is_empty()) {
                lines.push(format!("소개: {}", clip_chars(summary, 120)));
            }
        }
        HubBotAction::AddHostCliBot {
            host_id,
            alias,
            cli,
            cwd,
            agent_id,
            auto_approve,
            enabled,
        } => {
            lines.push(format!("호스트: {}", peer_label_for(host_id, peers)));
            lines.push(format!("CLI: {cli}"));
            lines.push(format!("별칭: {alias}"));
            if let Some(cwd) = cwd.as_deref().map(str::trim).filter(|c| !c.is_empty()) {
                lines.push(format!("작업 경로: {cwd}"));
            }
            if let Some(agent_id) = agent_id.as_deref().map(str::trim).filter(|a| !a.is_empty()) {
                lines.push(format!("연결 하위 에이전트: {agent_id}"));
            }
            lines.push(format!(
                "자동 승인: {}",
                if auto_approve.unwrap_or(false) {
                    "허용"
                } else {
                    "차단"
                }
            ));
            lines.push(format!(
                "활성: {}",
                if enabled.unwrap_or(true) {
                    "예"
                } else {
                    "아니오"
                }
            ));
        }
        HubBotAction::UpdateRoom {
            room_id,
            name,
            members,
            add_members,
            remove_members,
            bot_relay,
        } => {
            lines.push(format!("대상 방: {}", room_id.trim()));
            if let Some(name) = name.as_deref().map(str::trim).filter(|n| !n.is_empty()) {
                lines.push(format!("새 이름: {}", clip_chars(name, 60)));
            }
            if let Some(members) = members {
                lines.push(format!(
                    "참여자 전체 교체: {}",
                    joined_labels(members, peers)
                ));
            }
            if let Some(add) = add_members {
                lines.push(format!("추가: {}", joined_labels(add, peers)));
            }
            if let Some(remove) = remove_members {
                lines.push(format!("제외: {}", joined_labels(remove, peers)));
            }
            if let Some(bot_relay) = bot_relay {
                lines.push(format!(
                    "봇 릴레이: {}",
                    if *bot_relay { "허용" } else { "차단" }
                ));
            }
        }
        HubBotAction::DeleteRoom { room_id } => {
            lines.push(format!("대상 방: {}", room_id.trim()));
            lines.push("삭제 후 기존 메시지는 보존됩니다".to_owned());
        }
        HubBotAction::DecideApproval { .. } => {}
        HubBotAction::ListBotSchedules {
            bot_id,
            status,
            theme,
            from,
            to,
        } => {
            if let Some(bot_id) = bot_id {
                lines.push(format!("봇: {}", peer_label_for(bot_id, peers)));
            }
            if let Some(status) = status {
                lines.push(format!("상태: {status}"));
            }
            if let Some(theme) = theme {
                lines.push(format!("주제: {}", clip_chars(theme, 80)));
            }
            if let Some(from) = from {
                lines.push(format!("시작: {from}"));
            }
            if let Some(to) = to {
                lines.push(format!("종료: {to}"));
            }
        }
        HubBotAction::ListSharedStates {
            active_only,
            bot_id,
            status,
            topic,
            needs_ceo_decision,
            q,
            limit,
        } => {
            if let Some(active_only) = active_only {
                lines.push(format!(
                    "범위: {}",
                    if *active_only {
                        "활성 항목만"
                    } else {
                        "이력 포함"
                    }
                ));
            }
            if let Some(bot_id) = bot_id {
                lines.push(format!("봇: {}", peer_label_for(bot_id, peers)));
            }
            if let Some(status) = status {
                lines.push(format!("상태: {status}"));
            }
            if let Some(topic) = topic {
                lines.push(format!("주제: {}", clip_chars(topic, 80)));
            }
            if let Some(needs) = needs_ceo_decision {
                lines.push(format!(
                    "CEO 결정 필요: {}",
                    if *needs { "예" } else { "아니오" }
                ));
            }
            if let Some(q) = q {
                lines.push(format!("검색어: {}", clip_chars(q, 80)));
            }
            if let Some(limit) = limit {
                lines.push(format!("최대 건수: {limit}"));
            }
        }
        HubBotAction::RecordSharedState {
            topic,
            summary,
            status,
            next_action,
            needs_ceo_decision,
            bot_id,
            schedule_id,
            scheduled_at,
            duration_min,
            theme,
            supersedes_id,
            task_id,
        } => {
            lines.push(format!("주제: {}", clip_chars(topic, 80)));
            lines.push(format!("상태: {}", status.as_deref().unwrap_or("decided")));
            lines.push(format!("요약: {}", clip_chars(summary, 120)));
            if let Some(next_action) = next_action {
                lines.push(format!("다음 행동: {}", clip_chars(next_action, 100)));
            }
            if let Some(bot_id) = bot_id {
                lines.push(format!("봇: {}", peer_label_for(bot_id, peers)));
            }
            if *needs_ceo_decision == Some(true) {
                lines.push("CEO 결정 필요: 예".to_owned());
            }
            if let Some(schedule_id) = schedule_id {
                lines.push(format!("연결 일정: #{schedule_id}"));
            }
            if let Some(scheduled_at) = scheduled_at {
                let display_scheduled = user_tz
                    .map(|tz| format_iso_in_user_tz(scheduled_at, tz))
                    .unwrap_or_else(|| scheduled_at.clone());
                lines.push(format!("예정 시각: {display_scheduled}"));
            }
            if let Some(duration_min) = duration_min {
                lines.push(format!("예상 소요: {duration_min}분"));
            }
            if let Some(theme) = theme {
                lines.push(format!("메인 주제: {}", clip_chars(theme, 80)));
            }
            if let Some(supersedes_id) = supersedes_id {
                lines.push(format!("대체 대상: #{supersedes_id}"));
            }
            if let Some(task_id) = task_id {
                lines.push(format!("연결 업무: #{task_id}"));
            }
        }
        HubBotAction::UpsertBotSchedule {
            bot_id,
            theme,
            title,
            why,
            scheduled_at,
            duration_min,
            status,
            details,
            task_id,
            room_id,
            deferred_from,
            defer_reason,
            ..
        } => {
            lines.push(format!("봇: {}", peer_label_for(bot_id, peers)));
            lines.push(format!("주제: {}", clip_chars(theme, 80)));
            lines.push(format!("할 일: {}", clip_chars(title, 100)));
            lines.push(format!("이유: {}", clip_chars(why, 120)));
            let display_scheduled = user_tz
                .map(|tz| format_iso_in_user_tz(scheduled_at, tz))
                .unwrap_or_else(|| scheduled_at.clone());
            lines.push(format!("예정 시각: {display_scheduled}"));
            if let Some(duration_min) = duration_min {
                lines.push(format!("예상 소요: {duration_min}분"));
            }
            if let Some(status) = status {
                lines.push(format!("상태: {status}"));
            }
            if let Some(details) = details {
                lines.push(format!("세부 사항: {}", clip_chars(details, 120)));
            }
            if let Some(task_id) = task_id {
                lines.push(format!("연결 업무: #{task_id}"));
            }
            if let Some(room_id) = room_id {
                lines.push(format!("연결 방: {room_id}"));
            }
            if let Some(deferred_from) = deferred_from {
                lines.push(format!("이연 원래 시각: {deferred_from}"));
            }
            if let Some(defer_reason) = defer_reason {
                lines.push(format!("이연 사유: {}", clip_chars(defer_reason, 120)));
            }
        }
        HubBotAction::UpdateBotScheduleStatus {
            id,
            status,
            scheduled_at,
            defer_reason,
            details,
            why,
        } => {
            lines.push(format!("일정: #{id}"));
            lines.push(format!("상태: {status}"));
            if let Some(scheduled_at) = scheduled_at {
                let display_scheduled = user_tz
                    .map(|tz| format_iso_in_user_tz(scheduled_at, tz))
                    .unwrap_or_else(|| scheduled_at.clone());
                lines.push(format!("예정 시각: {display_scheduled}"));
            }
            if let Some(defer_reason) = defer_reason {
                lines.push(format!("이연·보류 사유: {}", clip_chars(defer_reason, 120)));
            }
            if let Some(details) = details {
                lines.push(format!("세부 사항: {}", clip_chars(details, 120)));
            }
            if let Some(why) = why {
                lines.push(format!("이유: {}", clip_chars(why, 120)));
            }
        }
        HubBotAction::DeleteBotSchedule { id, reason } => {
            lines.push(format!("일정: #{id}"));
            if let Some(reason) = reason {
                lines.push(format!("삭제 사유: {}", clip_chars(reason, 120)));
            }
        }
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
        HubBotAction::PlanMission {
            goal,
            steps,
            auto_plan,
            ..
        } => {
            lines.push(format!("목표: {}", clip_chars(goal, 120)));
            if let Some(steps) = steps.as_ref().filter(|items| !items.is_empty()) {
                lines.push(format!("단계 수: {}단계", steps.len()));
            } else if *auto_plan {
                lines.push("단계: 자동 계획(드래프트)".to_owned());
            }
        }
        HubBotAction::LaunchMission { mission_id } => {
            lines.push(format!("대상 미션: #{mission_id}"));
            lines.push("드래프트 단계를 실제 봇 업무로 배정·발송합니다".to_owned());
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
                HubBotAction::AskBotStatus { .. }
                    | HubBotAction::SendMessageToBot { .. }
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
        if resolve_peer(target, peers).is_some_and(PeerInfo::is_explicit_external) {
            return format!(
                "⛔ {label}은(는) 외부 연락처로 명시되어 있어 내부 상태 확인 도구 대상이 아닙니다."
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

fn char_pattern_end(chars: &[char], start: usize, pattern: &str) -> Option<usize> {
    let mut cursor = start;
    for expected in pattern.chars() {
        if cursor >= chars.len() || !chars[cursor].eq_ignore_ascii_case(&expected) {
            return None;
        }
        cursor += 1;
    }
    Some(cursor)
}

fn skip_whitespace_chars(chars: &[char], mut cursor: usize) -> usize {
    while cursor < chars.len() && chars[cursor].is_whitespace() {
        cursor += 1;
    }
    cursor
}

fn parse_schedule_id_digits(chars: &[char], mut cursor: usize) -> Option<(i64, usize)> {
    let start = cursor;
    let mut value = 0_i64;
    while cursor < chars.len() {
        let Some(digit) = chars[cursor].to_digit(10) else {
            break;
        };
        value = value.checked_mul(10)?.checked_add(i64::from(digit))?;
        cursor += 1;
    }
    if cursor == start {
        None
    } else {
        Some((value, cursor))
    }
}

fn parse_positive_schedule_id(chars: &[char], cursor: usize) -> Option<(i64, usize)> {
    let (id, end) = parse_schedule_id_digits(chars, cursor)?;
    if id <= 0 {
        return None;
    }
    if end < chars.len() && (chars[end] == ':' || chars[end].is_ascii_alphanumeric()) {
        return None;
    }
    Some((id, end))
}

fn schedule_prefix_end(chars: &[char], start: usize) -> Option<usize> {
    if let Some(end) = char_pattern_end(chars, start, "일정") {
        return Some(end);
    }
    let end = char_pattern_end(chars, start, "schedule")?;
    if start > 0 && chars[start - 1].is_ascii_alphanumeric() {
        return None;
    }
    if end < chars.len() && chars[end].eq_ignore_ascii_case(&'s') {
        Some(end + 1)
    } else {
        Some(end)
    }
}

fn parse_initial_schedule_reference(chars: &[char], start: usize) -> Option<(i64, usize)> {
    let mut cursor = skip_whitespace_chars(chars, schedule_prefix_end(chars, start)?);
    let mut has_delimiter = false;
    if cursor < chars.len() && chars[cursor] == ':' {
        cursor = skip_whitespace_chars(chars, cursor + 1);
        has_delimiter = true;
    }
    if cursor < chars.len() && chars[cursor] == '#' {
        cursor += 1;
        has_delimiter = true;
    }
    if !has_delimiter {
        return None;
    }
    parse_positive_schedule_id(chars, cursor)
}

fn schedule_chain_separator_end(chars: &[char], cursor: usize) -> Option<usize> {
    if cursor >= chars.len() {
        return None;
    }
    if matches!(chars[cursor], ',' | '/' | '·' | '&' | '+') {
        return Some(cursor + 1);
    }
    ["및", "와", "과"]
        .iter()
        .find_map(|separator| char_pattern_end(chars, cursor, separator))
}

fn parse_chained_schedule_reference(chars: &[char], start: usize) -> Option<(i64, usize)> {
    let separator_cursor = skip_whitespace_chars(chars, start);
    let cursor = skip_whitespace_chars(
        chars,
        schedule_chain_separator_end(chars, separator_cursor)?,
    );
    if cursor >= chars.len() || chars[cursor] != '#' {
        return None;
    }
    parse_positive_schedule_id(chars, cursor + 1)
}

fn extract_referenced_schedule_ids(text: &str) -> Vec<i64> {
    let chars: Vec<char> = text.chars().collect();
    let mut ids = Vec::new();
    let mut cursor = 0;
    while cursor < chars.len() {
        if let Some((id, end)) = parse_initial_schedule_reference(&chars, cursor) {
            if !ids.contains(&id) {
                ids.push(id);
            }
            let mut chain_end = end;
            while let Some((chained_id, chained_end)) =
                parse_chained_schedule_reference(&chars, chain_end)
            {
                if !ids.contains(&chained_id) {
                    ids.push(chained_id);
                }
                chain_end = chained_end;
            }
            cursor = chain_end;
        } else {
            cursor += 1;
        }
    }
    ids
}

fn contains_ascii_word(text: &str, needle: &str) -> bool {
    let haystack = text.as_bytes();
    let needle = needle.as_bytes();
    if needle.is_empty() || haystack.len() < needle.len() {
        return false;
    }
    (0..=haystack.len() - needle.len()).any(|start| {
        let end = start + needle.len();
        let before_ok = start == 0 || !haystack[start - 1].is_ascii_alphanumeric();
        let after_ok = end == haystack.len() || !haystack[end].is_ascii_alphanumeric();
        &haystack[start..end] == needle && before_ok && after_ok
    })
}

fn has_pending_status_check_marker(text: &str) -> bool {
    let lower = text.to_lowercase();
    let has_korean_marker = [
        "미완료",
        "남아 있",
        "남아있",
        "끝난 건인지",
        "아직 미완료",
        "아직 진행",
        "아직 대기",
        "아직 안",
        "미처리",
        "지연 중",
        "지연돼",
        "지연되",
        "보류 중",
        "보류 상태",
        "미이행",
    ]
    .iter()
    .any(|marker| lower.contains(marker));
    has_korean_marker
        || ["pending", "deferred", "hold"]
            .iter()
            .any(|marker| contains_ascii_word(&lower, marker))
}

fn schedule_rows(value: &Value) -> Vec<&Value> {
    if let Some(rows) = value.get("schedules").and_then(Value::as_array) {
        return rows.iter().collect();
    }
    value
        .as_array()
        .map(|rows| rows.iter().collect())
        .unwrap_or_default()
}

fn schedule_row_id(row: &Value) -> Option<i64> {
    let id = row.get("id")?;
    if let Some(number) = id.as_i64() {
        return Some(number);
    }
    id.as_str()?.trim().parse::<i64>().ok()
}

fn schedule_row_status(row: &Value) -> Option<&str> {
    row.get("status")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|status| !status.is_empty())
}

fn schedule_row_closed_status(row: &Value) -> Option<&str> {
    let status = schedule_row_status(row)?;
    (status.eq_ignore_ascii_case("done")
        || status.eq_ignore_ascii_case("cancelled")
        || status.eq_ignore_ascii_case("dropped"))
    .then_some(status)
}

async fn closed_schedule_nudge_skip_result(
    broker: &BrokerClient,
    text: &str,
    target_id: &str,
    require_pending_status_marker: bool,
) -> Option<ActionExecutionResult> {
    let referenced_ids = extract_referenced_schedule_ids(text);
    if referenced_ids.is_empty()
        || (require_pending_status_marker && !has_pending_status_check_marker(text))
    {
        return None;
    }
    let query = [("bot_id".to_owned(), target_id.to_owned())];
    let value = broker.list_schedules(&query).await.ok()?;
    let rows = schedule_rows(&value);
    let mut closed_references = Vec::new();
    for id in referenced_ids {
        let row = rows
            .iter()
            .copied()
            .find(|row| schedule_row_id(row) == Some(id))?;
        let status = schedule_row_closed_status(row)?;
        closed_references.push((id, status.to_ascii_lowercase()));
    }

    let labels = closed_references
        .iter()
        .map(|(id, status)| format!("#{id}({status})"))
        .collect::<Vec<_>>()
        .join(", ");
    let schedule_ids = closed_references
        .iter()
        .map(|(id, _)| *id)
        .collect::<Vec<_>>();
    let schedule_statuses = closed_references
        .iter()
        .map(|(id, status)| json!({"id": id, "status": status}))
        .collect::<Vec<_>>();
    Some(ActionExecutionResult::success(
        format!(
            "일정 {}은(는) 이미 완료(done)·취소(cancelled)·중단(dropped) 상태여서 중복 확인 메시지 발송을 생략했습니다.",
            labels
        ),
        json!({
            "skipped": true,
            "reason": "referenced_schedules_closed",
            "schedule_ids": schedule_ids,
            "schedule_statuses": schedule_statuses,
        }),
    ))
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

/// Resolve the host target for a bot-provisioning action, producing a clean
/// Korean refusal when the target is missing or not an `openbot-host` peer.
fn host_target_preflight_error<'a>(
    host_id: &str,
    peers: &'a [PeerInfo],
) -> Result<&'a PeerInfo, String> {
    let needle = host_id.trim();
    if needle.is_empty() {
        return Err("호스트를 지정해 주세요.".to_owned());
    }
    match resolve_peer(needle, peers) {
        Some(host) if classify_peer_info(host) == TARGET_HOST => Ok(host),
        Some(peer) => Err(format!(
            "⛔ {}은(는) 서버 호스트(openbot-host)가 아니라 하위 에이전트 등록·CLI 봇 추가 대상이 될 수 없습니다.",
            peer.display_label()
        )),
        None => Err(format!("⛔ 호스트({needle})을(를) 찾을 수 없습니다.")),
    }
}

fn alias_preflight_error(alias: &str) -> Option<String> {
    let trimmed = alias.trim();
    if trimmed.is_empty() {
        return Some("⛔ 봇 별칭을 1자 이상 지정해 주세요.".to_owned());
    }
    if trimmed.chars().count() > 64 {
        return Some("⛔ 봇 별칭은 최대 64자까지 지정할 수 있습니다.".to_owned());
    }
    if reserved_peer_alias(trimmed) {
        return Some(
            "⛔ 'hubbot'/'허브봇'은 예약된 이름이라 봇 별칭으로 사용할 수 없습니다.".to_owned(),
        );
    }
    None
}

fn schedule_bot_target_error(target: &str, peers: &[PeerInfo]) -> Option<String> {
    let needle = target.trim();
    if needle.is_empty() {
        return Some("일정을 등록할 실제 에이전트 봇을 지정해 주세요.".to_owned());
    }
    if needle.eq_ignore_ascii_case("openbot-host") {
        return Some(
            "서버·실행 환경 호스트(openbot-host)는 봇 일정표 대상이 아닙니다. 실제 에이전트 봇을 지정해 주세요."
                .to_owned(),
        );
    }
    if needle.eq_ignore_ascii_case("human") || needle.eq_ignore_ascii_case("dashboard") {
        return Some(
            "사람 계정은 봇 일정표 대상이 아닙니다. 실제 에이전트 봇을 지정해 주세요.".to_owned(),
        );
    }
    let Some(peer) = resolve_peer(needle, peers) else {
        return Some(format!(
            "일정표에 등록할 실제 에이전트 봇 '{needle}'을(를) 찾을 수 없습니다."
        ));
    };
    match classify_peer_info(peer) {
        TARGET_HOST => Some(format!(
            "서버·실행 환경 호스트({})는 봇 일정표 대상이 아닙니다. 실제 에이전트 봇을 지정해 주세요.",
            peer.display_label()
        )),
        TARGET_HUMAN => Some(format!(
            "사람 계정({})은(는) 봇 일정표 대상이 아닙니다. 실제 에이전트 봇을 지정해 주세요.",
            peer.display_label()
        )),
        TARGET_HUBBOT => Some(
            "허브봇 자신은 봇 일정표 대상이 아닙니다. 실제 에이전트 봇을 지정해 주세요.".to_owned(),
        ),
        TARGET_AGENT_BOT => None,
        _ => Some(format!(
            "'{needle}'은(는) 일정표에 등록할 수 있는 실제 에이전트 봇이 아닙니다."
        )),
    }
}

fn resolve_schedule_bot_id(target: &str, peers: &[PeerInfo]) -> Result<String, String> {
    if let Some(error) = schedule_bot_target_error(target, peers) {
        return Err(error);
    }
    resolve_peer(target, peers)
        .map(|peer| peer.id.clone())
        .ok_or_else(|| {
            format!(
                "일정표에 등록할 봇 '{}'을(를) 찾을 수 없습니다.",
                target.trim()
            )
        })
}

fn create_room_preflight_error(members: &[String], peers: &[PeerInfo]) -> Option<String> {
    if members.is_empty() {
        return Some("⛔ 그룹방 참여자를 1명 이상 지정해 주세요.".to_owned());
    }
    if members.len() > 64 {
        return Some("⛔ 그룹방 참여자는 최대 64명까지 지정할 수 있습니다.".to_owned());
    }
    for member in members {
        if let Err(error) = resolve_room_member(member, peers, &[]) {
            return Some(format!("⛔ {error}"));
        }
    }
    None
}

#[allow(clippy::too_many_arguments)]
fn update_room_preflight_error(
    room_id: &str,
    name: Option<&String>,
    members: Option<&Vec<String>>,
    add_members: Option<&Vec<String>>,
    remove_members: Option<&Vec<String>>,
    bot_relay: Option<bool>,
    ctx: &BrokerContext,
    peers: &[PeerInfo],
) -> Option<String> {
    if members.is_some() && (add_members.is_some() || remove_members.is_some()) {
        return Some(
            "⛔ members 전체 교체와 add_members/remove_members 증감은 함께 지정할 수 없습니다."
                .to_owned(),
        );
    }
    if name.is_none()
        && members.is_none()
        && add_members.is_none()
        && remove_members.is_none()
        && bot_relay.is_none()
    {
        return Some("⛔ 변경할 항목(이름·참여자·봇 릴레이)을 하나 이상 지정해 주세요.".to_owned());
    }
    let room = match resolve_group_room_row(room_id, &ctx.rooms) {
        Ok(room) => room,
        Err(error) => return Some(format!("⛔ {error}")),
    };
    let room_id = room_row_id(room);
    if room_id.starts_with("task:") {
        return Some(
            "⛔ 업무방(task:*)은 이름·참여자 수정 대상이 아닙니다. 업무방 정리는 hide_task_room을 사용해 주세요."
                .to_owned(),
        );
    }
    if !room_id.starts_with("grp:") {
        return Some(
            "⛔ 그룹 대화방(grp:*)만 수정할 수 있습니다. 1:1 대화방은 개별 피어와 직접 대화하세요."
                .to_owned(),
        );
    }
    if let Some(name) = name.map(|name| name.trim()).filter(|name| !name.is_empty())
        && name.chars().count() > 64
    {
        return Some("⛔ 방 이름은 최대 64자까지 지정할 수 있습니다.".to_owned());
    }
    if let Err(error) = merged_room_members(Some(room), members, add_members, remove_members, peers)
    {
        return Some(format!("⛔ {error}"));
    }
    None
}

fn delete_room_preflight_error(room_id: &str, rooms: &[Value]) -> Option<String> {
    let room = match resolve_group_room_row(room_id, rooms) {
        Ok(room) => room,
        Err(error) => return Some(format!("⛔ {error}")),
    };
    let resolved_id = room_row_id(room);
    if resolved_id.starts_with("task:") {
        return Some(
            "⛔ 업무방(task:*)은 삭제할 수 없습니다. 업무방은 기록 보존을 위해 hide_task_room으로 목록에서 숨겨 주세요."
                .to_owned(),
        );
    }
    if !resolved_id.starts_with("grp:") {
        return Some(
            "⛔ 그룹 대화방(grp:*)만 삭제할 수 있습니다. 1:1 대화방·전체 공용방은 삭제 대상이 아닙니다."
                .to_owned(),
        );
    }
    None
}

fn ask_bot_status_target_error(target: &str, peers: &[PeerInfo]) -> Option<String> {
    let needle = target.trim();
    if needle.is_empty() {
        return Some("⛔ 상태를 확인할 내부 에이전트 봇을 지정해 주세요.".to_owned());
    }
    let Some(peer) = resolve_peer(needle, peers) else {
        return Some(format!(
            "⛔ 상태를 확인할 내부 에이전트 봇 '{needle}'을(를) 찾을 수 없습니다."
        ));
    };
    if peer.is_explicit_external() {
        return Some(format!(
            "⛔ {}은(는) 외부 연락처로 명시되어 있어 내부 상태 확인 도구 대상이 아닙니다.",
            peer.display_label()
        ));
    }
    match classify_peer_info(peer) {
        TARGET_AGENT_BOT => None,
        TARGET_HOST => Some(format!(
            "⛔ {}은(는) 서버·실행 환경 호스트라 상태 확인 대상이 아닙니다.",
            peer.display_label()
        )),
        TARGET_HUMAN => Some(format!(
            "⛔ {}은(는) 사람 계정이라 상태 확인 도구 대상이 아닙니다.",
            peer.display_label()
        )),
        TARGET_HUBBOT => Some("⛔ 허브봇 자신은 상태 확인 도구 대상이 아닙니다.".to_owned()),
        _ => Some(format!(
            "⛔ '{needle}'은(는) 내부 에이전트 봇이 아니라 상태 확인 도구 대상이 아닙니다."
        )),
    }
}

/// Upfront (pre-staging) validation against the current broker context.
///
/// Runs the approval preflight first, then refuses actions that are
/// guaranteed to fail at the broker (bad room, bad host, ambiguous member
/// merge) BEFORE a confirmation card is ever staged. `None` means the action
/// may proceed toward staging/execution.
pub fn action_preflight_error(
    action: &HubBotAction,
    ctx: &BrokerContext,
    sender_id: &str,
) -> Option<String> {
    if let Some(error) = approval_preflight_error(action, ctx, sender_id) {
        return Some(error);
    }
    let peers = parse_peer_infos(&ctx.peers);
    match action {
        HubBotAction::AskBotStatus { bot_id, .. } => ask_bot_status_target_error(bot_id, &peers),
        HubBotAction::CreateRoom { members, .. } => create_room_preflight_error(members, &peers),
        HubBotAction::UpsertBotSchedule { bot_id, .. } => {
            schedule_bot_target_error(bot_id, &peers).map(|error| format!("⛔ {error}"))
        }
        HubBotAction::RecordSharedState {
            bot_id,
            schedule_id,
            scheduled_at,
            ..
        } => {
            if scheduled_at.is_some() && schedule_id.is_none() {
                match bot_id
                    .as_deref()
                    .map(str::trim)
                    .filter(|value| !value.is_empty())
                {
                    Some(target) => {
                        schedule_bot_target_error(target, &peers).map(|error| format!("⛔ {error}"))
                    }
                    None => Some(
                        "⛔ scheduled_at으로 새 일정을 자동 연동하려면 실제 에이전트 봇(bot_id)을 지정해 주세요."
                            .to_owned(),
                    ),
                }
            } else {
                None
            }
        }
        HubBotAction::RegisterHostAgent {
            host_id,
            agent_id,
            alias,
            ..
        } => {
            let host = match host_target_preflight_error(host_id, &peers) {
                Ok(host) => host,
                Err(error) => return Some(error),
            };
            if let Some(error) =
                alias_preflight_error(&effective_register_alias(host, agent_id, alias.as_ref()))
            {
                return Some(error);
            }
            // Alias conflict: the broker compares against existing peers'
            // `alias` and `id` only (aliasKey), case-insensitively.
            let effective_alias = effective_register_alias(host, agent_id, alias.as_ref());
            if peers.iter().any(|peer| {
                peer.id.eq_ignore_ascii_case(effective_alias.trim())
                    || peer
                        .alias
                        .as_deref()
                        .is_some_and(|alias| alias.eq_ignore_ascii_case(effective_alias.trim()))
            }) {
                return Some(format!(
                    "⛔ 봇 별칭 '{}'은(는) 이미 등록된 피어가 사용 중입니다. 다른 별칭을 지정해 주세요.",
                    effective_alias
                ));
            }
            // Context-level agent membership: a host that already reported
            // its agent list must contain this agent id.
            if !host.agents.is_empty()
                && !host.agents.iter().any(|agent| {
                    agent
                        .get("id")
                        .and_then(Value::as_str)
                        .is_some_and(|id| id == agent_id.trim())
                })
            {
                return Some(format!(
                    "⛔ 호스트 '{}'에 하위 에이전트 '{}'이(가) 없습니다. list_host_capabilities로 등록 가능한 에이전트를 확인해 주세요.",
                    host.display_label(),
                    agent_id
                ));
            }
            None
        }
        HubBotAction::AddHostCliBot {
            host_id,
            alias,
            cli,
            agent_id,
            ..
        } => {
            if let Some(error) = host_target_preflight_error(host_id, &peers).err() {
                return Some(error);
            }
            if let Some(error) = alias_preflight_error(alias) {
                return Some(error);
            }
            if !valid_cli(cli) {
                return Some(format!(
                    "⛔ CLI는 claude, codex, agy, pi, gemini, opencode 중 하나여야 합니다. (지정: {cli})"
                ));
            }
            if let Some(agent_id) = agent_id
                .as_deref()
                .map(str::trim)
                .filter(|agent_id| !agent_id.is_empty())
                && !valid_agent_id_format(agent_id)
            {
                return Some(format!(
                    "⛔ 하위 에이전트 id는 소문자·숫자로 시작하고 a-z0-9_-만 쓰는 64자 이내 형식이어야 합니다. (지정: {agent_id})"
                ));
            }
            None
        }
        HubBotAction::UpdateRoom {
            room_id,
            name,
            members,
            add_members,
            remove_members,
            bot_relay,
        } => update_room_preflight_error(
            room_id,
            name.as_ref(),
            members.as_ref(),
            add_members.as_ref(),
            remove_members.as_ref(),
            *bot_relay,
            ctx,
            &peers,
        ),
        HubBotAction::DeleteRoom { room_id } => delete_room_preflight_error(room_id, &ctx.rooms),
        _ => None,
    }
}

/// Live pre-staging validation: runs [`action_preflight_error`] first, then
/// (only for bot provisioning) re-reads the broker's live peer list so an
/// offline host, missing agent, or uninstalled CLI is refused cleanly before
/// a confirmation card is staged.
pub async fn action_live_preflight_error(
    action: &HubBotAction,
    ctx: &BrokerContext,
    broker: &BrokerClient,
    sender_id: &str,
) -> Option<String> {
    if let Some(error) = action_preflight_error(action, ctx, sender_id) {
        return Some(error);
    }
    // Real broker snapshots carry a mode/hub_settings/briefing marker. On
    // those, an empty `pending_approvals` is authoritative (zero pending
    // cards), so refuse decide_approval upfront instead of staging a card
    // that can only fail with a 404 at the broker. Bare unit-test contexts
    // keep the sync "unknown" semantics above.
    if let HubBotAction::DecideApproval { approval_id, .. } = action
        && ctx.pending_approvals.is_empty()
        && (!ctx.mode.is_empty() || !ctx.hub_settings.is_null() || !ctx.briefing.is_null())
    {
        return Some(format!(
            "⛔ 현재 대기 중인 승인 카드가 없어 승인 카드 #{approval_id}을(를) 처리할 수 없습니다. 추가 조회 없이 지금 바로 사용자에게 실행 불가 사유를 간결하게 안내해 주세요."
        ));
    }
    let host_target = match action {
        HubBotAction::RegisterHostAgent { host_id, .. }
        | HubBotAction::AddHostCliBot { host_id, .. } => host_id,
        _ => return None,
    };
    let live_rows = match broker.list_peers().await {
        Ok(rows) => rows,
        Err(_) => {
            return Some(
                "⛔ 호스트 상태를 확인하지 못했습니다. 잠시 후 다시 시도해 주세요.".to_owned(),
            );
        }
    };
    let live_peers = parse_peer_infos(&live_rows);
    let host = match resolve_host_peer(host_target, &live_peers) {
        Some(host) => host,
        None => {
            return Some(format!(
                "⛔ 호스트({})을(를) 현재 호스트 목록에서 찾을 수 없습니다.",
                host_target.trim()
            ));
        }
    };
    match action {
        HubBotAction::RegisterHostAgent { agent_id, .. } => {
            if !host
                .status
                .as_deref()
                .unwrap_or_default()
                .eq_ignore_ascii_case("online")
            {
                return Some(format!(
                    "⛔ 호스트 '{}'이(가) 현재 오프라인이라 하위 에이전트를 등록할 수 없습니다. 호스트를 먼저 연결해 주세요.",
                    host.display_label()
                ));
            }
            if !host.agents.is_empty()
                && !host.agents.iter().any(|agent| {
                    agent
                        .get("id")
                        .and_then(Value::as_str)
                        .is_some_and(|id| id == agent_id.trim())
                })
            {
                return Some(format!(
                    "⛔ 호스트 '{}'에 하위 에이전트 '{}'이(가) 없습니다.",
                    host.display_label(),
                    agent_id
                ));
            }
            let already_registered = live_peers.iter().any(|peer| {
                peer.host_id
                    .as_deref()
                    .is_some_and(|host_id| host_id == host.id)
                    && peer
                        .agent_id
                        .as_deref()
                        .is_some_and(|peer_agent| peer_agent == agent_id.trim())
            });
            if already_registered {
                return Some(format!(
                    "⛔ 호스트 '{}'의 하위 에이전트 '{}'은(는) 이미 봇으로 등록되어 있습니다.",
                    host.display_label(),
                    agent_id
                ));
            }
            None
        }
        HubBotAction::AddHostCliBot { cli, .. } => {
            // `installed_clis` entries carry `installed: false` for missing
            // CLIs; an absent/empty capability block is unknown, not a block.
            if let Some(installed) = host_installed_clis(host)
                && !installed.is_empty()
                && !installed
                    .iter()
                    .any(|entry| entry.eq_ignore_ascii_case(cli))
            {
                return Some(format!(
                    "⛔ 호스트 '{}'에 {} CLI가 설치되어 있지 않습니다. 설치된 CLI: {}",
                    host.display_label(),
                    cli,
                    installed.join(", ")
                ));
            }
            None
        }
        _ => None,
    }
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
        HubBotAction::ListBotSchedules {
            bot_id,
            status,
            theme,
            from,
            to,
        } => {
            let mut query = Vec::new();
            if let Some(target) = bot_id
                .as_deref()
                .map(str::trim)
                .filter(|value| !value.is_empty())
            {
                let resolved = resolve_peer(target, &peers)
                    .map(|peer| peer.id.clone())
                    .unwrap_or_else(|| target.to_owned());
                query.push(("bot_id".to_owned(), resolved));
            }
            for (key, value) in [
                ("status", status.as_ref()),
                ("theme", theme.as_ref()),
                ("from", from.as_ref()),
                ("to", to.as_ref()),
            ] {
                if let Some(value) = value
                    .map(|value| value.trim())
                    .filter(|value| !value.is_empty())
                {
                    query.push((key.to_owned(), value.to_owned()));
                }
            }
            match broker.list_schedules(&query).await {
                Ok(value) => {
                    let count = value
                        .get("schedules")
                        .and_then(Value::as_array)
                        .map(Vec::len)
                        .or_else(|| value.as_array().map(Vec::len))
                        .unwrap_or(0);
                    ActionExecutionResult::success(
                        format!("봇 일정 {count}건을 확인했습니다."),
                        value,
                    )
                }
                Err(error) => broker_error("봇 일정 조회", error),
            }
        }
        HubBotAction::ListSharedStates {
            active_only,
            bot_id,
            status,
            topic,
            needs_ceo_decision,
            q,
            limit,
        } => {
            let mut query = Vec::new();
            query.push((
                "active_only".to_owned(),
                if active_only.unwrap_or(true) {
                    "1".to_owned()
                } else {
                    "0".to_owned()
                },
            ));
            if let Some(target) = bot_id
                .as_deref()
                .map(str::trim)
                .filter(|value| !value.is_empty())
            {
                query.push(("bot_id".to_owned(), resolve_peer_id(target, &peers)));
            }
            for (key, value) in [
                ("status", status.as_ref()),
                ("topic", topic.as_ref()),
                ("q", q.as_ref()),
            ] {
                if let Some(value) = value
                    .map(|value| value.trim())
                    .filter(|value| !value.is_empty())
                {
                    query.push((key.to_owned(), value.to_owned()));
                }
            }
            if let Some(needs) = needs_ceo_decision {
                query.push((
                    "needs_ceo_decision".to_owned(),
                    if *needs {
                        "1".to_owned()
                    } else {
                        "0".to_owned()
                    },
                ));
            }
            if let Some(limit) = limit {
                query.push(("limit".to_owned(), (*limit).clamp(1, 50).to_string()));
            }
            match broker.list_shared_states(&query).await {
                Ok(value) => {
                    let count = value
                        .get("states")
                        .and_then(Value::as_array)
                        .map(Vec::len)
                        .or_else(|| {
                            value
                                .get("count")
                                .and_then(Value::as_u64)
                                .map(|count| count as usize)
                        })
                        .unwrap_or(0);
                    ActionExecutionResult::success(
                        format!("공용 원장(확정 결정·진척) {count}건을 확인했습니다."),
                        value,
                    )
                }
                Err(error) => broker_error("공용 원장 조회", error),
            }
        }
        HubBotAction::RecordSharedState {
            topic,
            summary,
            status,
            next_action,
            needs_ceo_decision,
            bot_id,
            schedule_id,
            scheduled_at,
            duration_min,
            theme,
            supersedes_id,
            task_id,
        } => {
            let mut payload = Map::new();
            payload.insert("topic".to_owned(), json!(topic.trim()));
            payload.insert("summary".to_owned(), json!(summary.trim()));
            let effective_status = status
                .as_deref()
                .map(str::trim)
                .filter(|value| !value.is_empty())
                .map(str::to_ascii_lowercase)
                .unwrap_or_else(|| "decided".to_owned());
            payload.insert("status".to_owned(), json!(effective_status));
            put_opt_string(&mut payload, "next_action", next_action.as_ref());
            if let Some(needs) = needs_ceo_decision {
                payload.insert("needs_ceo_decision".to_owned(), json!(needs));
            }
            if scheduled_at.is_some() && schedule_id.is_none() {
                let Some(target) = bot_id
                    .as_deref()
                    .map(str::trim)
                    .filter(|value| !value.is_empty())
                else {
                    return ActionExecutionResult::failure(
                        "scheduled_at으로 새 일정을 자동 연동하려면 실제 에이전트 봇(bot_id)을 지정해 주세요."
                            .to_owned(),
                    );
                };
                let resolved = match resolve_schedule_bot_id(target, &peers) {
                    Ok(id) => id,
                    Err(error) => return ActionExecutionResult::failure(error),
                };
                payload.insert("bot_id".to_owned(), json!(resolved));
            } else if let Some(target) = bot_id
                .as_deref()
                .map(str::trim)
                .filter(|value| !value.is_empty())
            {
                payload.insert("bot_id".to_owned(), json!(resolve_peer_id(target, &peers)));
            }
            if let Some(schedule_id) = schedule_id {
                payload.insert("schedule_id".to_owned(), json!(schedule_id));
            }
            put_opt_string(&mut payload, "scheduled_at", scheduled_at.as_ref());
            if let Some(duration_min) = duration_min {
                payload.insert("duration_min".to_owned(), json!(duration_min));
            }
            put_opt_string(&mut payload, "theme", theme.as_ref());
            if let Some(supersedes_id) = supersedes_id {
                payload.insert("supersedes_id".to_owned(), json!(supersedes_id));
            }
            if let Some(task_id) = task_id {
                payload.insert("task_id".to_owned(), json!(task_id));
            }
            match broker.record_shared_state(&Value::Object(payload)).await {
                Ok(value) => ActionExecutionResult::success(
                    format!(
                        "공용 원장에 '{}' 상태를 기록했습니다.",
                        clip_chars(topic, 60)
                    ),
                    value,
                ),
                Err(error) => broker_error("공용 원장 기록", error),
            }
        }
        HubBotAction::UpsertBotSchedule {
            id,
            bot_id,
            theme,
            title,
            why,
            scheduled_at,
            duration_min,
            status,
            details,
            task_id,
            room_id,
            deferred_from,
            defer_reason,
        } => {
            let resolved_bot = match resolve_schedule_bot_id(bot_id, &peers) {
                Ok(resolved) => resolved,
                Err(error) => return ActionExecutionResult::failure(error),
            };
            let mut payload = Map::new();
            if let Some(id) = id {
                payload.insert("id".to_owned(), json!(id));
            }
            payload.insert("bot_id".to_owned(), json!(resolved_bot));
            payload.insert("theme".to_owned(), json!(theme));
            payload.insert("title".to_owned(), json!(title));
            payload.insert("why".to_owned(), json!(why));
            payload.insert("scheduled_at".to_owned(), json!(scheduled_at));
            if let Some(duration_min) = duration_min {
                payload.insert("duration_min".to_owned(), json!(duration_min));
            }
            if let Some(status) = status {
                payload.insert("status".to_owned(), json!(status.to_ascii_lowercase()));
            }
            put_opt_string(&mut payload, "details", details.as_ref());
            if let Some(task_id) = task_id {
                payload.insert("task_id".to_owned(), json!(task_id));
            }
            put_opt_string(&mut payload, "room_id", room_id.as_ref());
            put_opt_string(&mut payload, "deferred_from", deferred_from.as_ref());
            put_opt_string(&mut payload, "defer_reason", defer_reason.as_ref());
            match broker.upsert_schedule(&Value::Object(payload)).await {
                Ok(value) => ActionExecutionResult::success(
                    format!(
                        "{}의 일정 '{}'을(를) 일정표에 저장했습니다.",
                        peer_label_for(bot_id, &peers),
                        clip_chars(title, 60)
                    ),
                    value,
                ),
                Err(error) => broker_error("봇 일정 저장", error),
            }
        }
        HubBotAction::UpdateBotScheduleStatus {
            id,
            status,
            scheduled_at,
            defer_reason,
            details,
            why,
        } => {
            let mut payload = Map::new();
            payload.insert("status".to_owned(), json!(status.to_ascii_lowercase()));
            put_opt_string(&mut payload, "scheduled_at", scheduled_at.as_ref());
            put_opt_string(&mut payload, "defer_reason", defer_reason.as_ref());
            put_opt_string(&mut payload, "details", details.as_ref());
            put_opt_string(&mut payload, "why", why.as_ref());
            match broker.update_schedule(*id, &Value::Object(payload)).await {
                Ok(value) => ActionExecutionResult::success(
                    format!("봇 일정 #{id} 상태를 '{status}'(으)로 변경했습니다."),
                    value,
                ),
                Err(error) => broker_error("봇 일정 상태 변경", error),
            }
        }
        HubBotAction::DeleteBotSchedule { id, .. } => match broker.delete_schedule(*id).await {
            Ok(value) => ActionExecutionResult::success(
                format!("봇 일정 #{id}을(를) 일정표에서 삭제했습니다."),
                value,
            ),
            Err(error) => broker_error("봇 일정 삭제", error),
        },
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
        HubBotAction::AskBotStatus {
            bot_id,
            topic,
            question,
        } => {
            let target = resolve_peer_id(bot_id, &peers);
            let freshness_text = format!("{}\n{}", topic.trim(), question.trim());
            if let Some(skip_result) =
                closed_schedule_nudge_skip_result(broker, &freshness_text, &target, false).await
            {
                return skip_result;
            }
            let outbound = format!(
                "[상태 확인 요청 · {}]\n{}\n(현황·진행 상태 회신 전용 — 신규 작업 실행 금지)",
                topic.trim(),
                question.trim()
            );
            match broker.send_message(&target, &outbound, None).await {
                Ok(response) => {
                    let message_id = message_id_from_response(&response);
                    ActionExecutionResult::success(
                        format!(
                            "{}에게 상태 확인 요청을 보냈습니다.",
                            peer_label_for(bot_id, &peers)
                        ),
                        json!({
                            "message_id": message_id,
                            "to_id": target,
                            "topic": topic.trim(),
                            "question": question.trim(),
                            "read_only_status_inquiry": true,
                            "response": response,
                        }),
                    )
                }
                Err(error) => broker_error("봇 상태 확인 요청 전송", error),
            }
        }
        HubBotAction::SendMessageToBot { bot_id, text } => {
            let target = resolve_peer_id(bot_id, &peers);
            if let Some(skip_result) =
                closed_schedule_nudge_skip_result(broker, text, &target, true).await
            {
                return skip_result;
            }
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
                // `resolveRecipient('all')` 404s on the broker, so the room
                // broadcast goes to the dashboard recipient scoped to the
                // `all` public room instead of a nonexistent `all` peer.
                return match broker.send_message("dashboard", text, Some("all")).await {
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
            // Legacy Bun host object parity (broker.remote-hub.ts ~L2327):
            // dispatching on task creation inserts the kickoff message into
            // `task:<id>` and wakes the assigned bot via notifyMessage.
            payload.insert("dispatch".to_owned(), json!(true));
            payload.insert("from_id".to_owned(), json!(HUBBOT_ID));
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
        HubBotAction::HideTaskRoom { task_id } => {
            let room_id = format!("task:{task_id}");
            let current = match broker.get_hidden_task_rooms().await {
                Ok(value) => value,
                Err(error) => return broker_error("업무방 숨기기", error),
            };
            let mut hidden: Vec<String> = current
                .get("hidden_room_ids")
                .and_then(Value::as_array)
                .map(|ids| {
                    ids.iter()
                        .filter_map(Value::as_str)
                        .map(str::to_owned)
                        .collect()
                })
                .unwrap_or_default();
            let already_hidden = hidden.iter().any(|id| id == &room_id);
            if !already_hidden {
                hidden.push(room_id.clone());
            }
            match broker
                .set_hidden_task_rooms(&json!({ "hidden_room_ids": hidden }))
                .await
            {
                Ok(value) => ActionExecutionResult::success(
                    if already_hidden {
                        format!("완료된 업무방 #{task_id}은(는) 이미 숨겨져 있습니다.")
                    } else {
                        format!("완료된 업무방 #{task_id}을(를) 숨겼습니다.")
                    },
                    json!({
                        "task_id": task_id,
                        "room_id": room_id,
                        "added_count": if already_hidden { 0 } else { 1 },
                        "hidden_room_ids": hidden,
                        "response": value,
                    }),
                ),
                Err(error) => broker_error("업무방 숨기기", error),
            }
        }
        HubBotAction::HideDoneTaskRooms => match broker.hide_completed_task_rooms().await {
            Ok(value) => {
                let added_count = value
                    .get("added_count")
                    .and_then(Value::as_i64)
                    .unwrap_or_default();
                let total = value
                    .get("hidden_room_ids")
                    .and_then(Value::as_array)
                    .map(Vec::len)
                    .unwrap_or_default();
                ActionExecutionResult::success(
                    format!(
                        "완료된 업무방 {}개를 숨겼습니다. (현재 숨김 총 {}개)",
                        added_count, total
                    ),
                    value,
                )
            }
            Err(error) => broker_error("완료 업무방 일괄 숨김", error),
        },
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
        HubBotAction::ListHostCapabilities { host_id } => {
            let rows = match broker.list_peers().await {
                Ok(rows) => rows,
                Err(error) => return broker_error("호스트 구성 조회", error),
            };
            let infos = parse_peer_infos(&rows);
            let hosts: Vec<&PeerInfo> = infos
                .iter()
                .filter(|peer| classify_peer_info(peer) == TARGET_HOST)
                .filter(|peer| {
                    host_id
                        .as_deref()
                        .map(str::trim)
                        .filter(|value| !value.is_empty())
                        .is_none_or(|needle| {
                            peer.id.eq_ignore_ascii_case(needle) || peer.matches_target(needle)
                        })
                })
                .collect();
            if let Some(host_id) = host_id
                .as_deref()
                .map(str::trim)
                .filter(|value| !value.is_empty())
                && hosts.is_empty()
            {
                return ActionExecutionResult::failure(format!(
                    "호스트({host_id})을(를) 찾을 수 없습니다."
                ));
            }
            let mut total_unregistered = 0_usize;
            let mut total_installed = 0_usize;
            let mut entries = Vec::with_capacity(hosts.len());
            for host in &hosts {
                let registered: Vec<&PeerInfo> = infos
                    .iter()
                    .filter(|peer| {
                        peer.host_id
                            .as_deref()
                            .is_some_and(|host_id| host_id == host.id)
                            && is_assignable_agent(classify_peer_info(peer))
                    })
                    .collect();
                let registered_agent_ids: Vec<&str> = registered
                    .iter()
                    .filter_map(|peer| peer.agent_id.as_deref())
                    .map(str::trim)
                    .filter(|id| !id.is_empty())
                    .collect();
                let unregistered_agents: Vec<Value> = host
                    .agents
                    .iter()
                    .filter(|agent| {
                        let id = agent
                            .get("id")
                            .and_then(Value::as_str)
                            .map(str::trim)
                            .unwrap_or_default();
                        !id.is_empty() && !registered_agent_ids.contains(&id)
                    })
                    .map(|agent| {
                        json!({
                            "id": agent.get("id").cloned().unwrap_or(Value::Null),
                            "name": agent.get("name").cloned().unwrap_or(Value::Null),
                        })
                    })
                    .collect();
                // Only CLIs reported with `installed != false` count as
                // installed; hosts reporting `installed: false` entries are
                // filtered out here.
                let installed_clis = host_installed_clis(host).unwrap_or_default();
                let managed_cli_bots = host
                    .desired_cli_bots
                    .clone()
                    .unwrap_or_default()
                    .iter()
                    .map(|bot| {
                        json!({
                            "alias": bot.get("alias").cloned().unwrap_or(Value::Null),
                            "cli": bot.get("cli").cloned().unwrap_or(Value::Null),
                            "enabled": bot.get("enabled").cloned().unwrap_or(Value::Null),
                        })
                    })
                    .collect::<Vec<_>>();
                total_unregistered += unregistered_agents.len();
                total_installed += installed_clis.len();
                entries.push(json!({
                    "host_id": host.id,
                    "host_name": host.display_label(),
                    "status": host.status.clone().unwrap_or_default(),
                    "registered_bots": registered.iter().map(|peer| json!({
                        "id": peer.id,
                        "name": peer.display_label(),
                    })).collect::<Vec<_>>(),
                    "unregistered_agents": unregistered_agents,
                    "installed_clis": installed_clis,
                    "managed_cli_bots": managed_cli_bots,
                }));
            }
            ActionExecutionResult::success(
                if host_id.is_some() && entries.len() == 1 {
                    format!(
                        "호스트 '{}'의 구성을 확인했습니다: 미등록 하위 에이전트 {}개, 설치 CLI {}종.",
                        entries[0]["host_name"].as_str().unwrap_or_default(),
                        total_unregistered,
                        total_installed
                    )
                } else {
                    format!(
                        "호스트 {}개를 확인했습니다: 미등록 하위 에이전트 {}개, 설치 CLI {}종.",
                        entries.len(),
                        total_unregistered,
                        total_installed
                    )
                },
                json!({ "hosts": entries, "count": hosts.len() }),
            )
        }
        HubBotAction::RegisterHostAgent {
            host_id,
            agent_id,
            alias,
            role,
            summary,
        } => {
            let Some(host) = resolve_host_peer(host_id, &peers) else {
                return ActionExecutionResult::failure(format!(
                    "호스트({})을(를) 찾을 수 없습니다.",
                    host_id.trim()
                ));
            };
            let effective_alias = effective_register_alias(host, agent_id, alias.as_ref());
            let mut payload = Map::new();
            payload.insert("alias".to_owned(), json!(effective_alias));
            payload.insert("kind".to_owned(), json!("openbot"));
            payload.insert("host_id".to_owned(), json!(host.id));
            payload.insert("agent_id".to_owned(), json!(agent_id.trim()));
            put_opt_string(&mut payload, "role", role.as_ref());
            put_opt_string(&mut payload, "summary", summary.as_ref());
            match broker.create_peer(&Value::Object(payload)).await {
                Ok(value) => ActionExecutionResult::success(
                    format!(
                        "호스트 '{}'의 하위 에이전트 '{}'을(를) 봇 '{}'(으)로 등록했습니다.",
                        host.display_label(),
                        agent_id,
                        effective_alias
                    ),
                    value,
                ),
                Err(error) => broker_error("하위 에이전트 등록", error),
            }
        }
        HubBotAction::AddHostCliBot {
            host_id,
            alias,
            cli,
            cwd,
            agent_id,
            auto_approve,
            enabled,
        } => {
            let Some(host) = resolve_host_peer(host_id, &peers) else {
                return ActionExecutionResult::failure(format!(
                    "호스트({})을(를) 찾을 수 없습니다.",
                    host_id.trim()
                ));
            };
            let mut bot = Map::new();
            bot.insert("alias".to_owned(), json!(alias));
            bot.insert("cli".to_owned(), json!(cli));
            put_opt_string(&mut bot, "cwd", cwd.as_ref());
            put_opt_string(&mut bot, "agent_id", agent_id.as_ref());
            bot.insert(
                "auto_approve".to_owned(),
                json!(auto_approve.unwrap_or(false)),
            );
            bot.insert("enabled".to_owned(), json!(enabled.unwrap_or(true)));
            let body = json!({ "action": "upsert", "bot": Value::Object(bot) });
            match broker.upsert_host_cli_bot(&host.id, &body).await {
                Ok(value) => {
                    let offline_note = if host
                        .status
                        .as_deref()
                        .unwrap_or_default()
                        .eq_ignore_ascii_case("offline")
                    {
                        " (현재 오프라인이므로 연결 시 자동 반영)"
                    } else {
                        ""
                    };
                    ActionExecutionResult::success(
                        format!(
                            "호스트 '{}'에 {} CLI 봇 '{}'을(를) 추가했습니다.{offline_note}",
                            host.display_label(),
                            cli,
                            alias
                        ),
                        value,
                    )
                }
                Err(error) => broker_error("CLI 봇 추가", error),
            }
        }
        HubBotAction::UpdateRoom {
            room_id,
            name,
            members,
            add_members,
            remove_members,
            bot_relay,
        } => {
            let room = match resolve_group_room_row(room_id, &ctx.rooms) {
                Ok(room) => room,
                Err(error) => {
                    return ActionExecutionResult::failure(format!(
                        "그룹 대화방을 찾지 못했습니다: {error}"
                    ));
                }
            };
            let title = room_row_title(room);
            let resolved_id = room_row_id(room).to_owned();
            let member_change_requested =
                members.is_some() || add_members.is_some() || remove_members.is_some();
            let mut payload = Map::new();
            put_opt_string(&mut payload, "name", name.as_ref());
            if member_change_requested {
                match merged_room_members(
                    Some(room),
                    members.as_ref(),
                    add_members.as_ref(),
                    remove_members.as_ref(),
                    &peers,
                ) {
                    Ok(resolved) => {
                        put_string_list(&mut payload, "members", &resolved);
                    }
                    Err(error) => {
                        return ActionExecutionResult::failure(format!(
                            "참여자 목록을 확정하지 못했습니다: {error}"
                        ));
                    }
                }
            }
            put_opt_bool(&mut payload, "bot_relay", *bot_relay);
            match broker
                .update_room(&resolved_id, &Value::Object(payload))
                .await
            {
                Ok(value) => ActionExecutionResult::success(
                    format!(
                        "그룹 대화방 '{}'을(를) 수정했습니다.",
                        clip_chars(&title, 60)
                    ),
                    value,
                ),
                Err(error) => broker_error("방 수정", error),
            }
        }
        HubBotAction::DeleteRoom { room_id } => {
            let room = match resolve_group_room_row(room_id, &ctx.rooms) {
                Ok(room) => room,
                Err(error) => {
                    return ActionExecutionResult::failure(format!(
                        "그룹 대화방을 찾지 못했습니다: {error}"
                    ));
                }
            };
            let title = room_row_title(room);
            let resolved_id = room_row_id(room).to_owned();
            match broker.delete_room(&resolved_id).await {
                Ok(value) => ActionExecutionResult::success(
                    format!(
                        "그룹 대화방 '{}'을(를) 삭제(목록에서 숨김)했습니다. 기존 메시지는 보존됩니다.",
                        clip_chars(&title, 60)
                    ),
                    value,
                ),
                Err(error) => broker_error("방 삭제", error),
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
            // Timezone resolution: an explicit non-empty arg wins; otherwise
            // fall back to the user's effective timezone from the broker
            // context. When neither exists the field is omitted entirely so
            // the broker applies its own hub/user default — never a
            // hardcoded region.
            let effective_timezone = timezone
                .as_deref()
                .map(str::trim)
                .filter(|tz| !tz.is_empty())
                .map(str::to_owned)
                .or_else(|| ctx.effective_user_timezone());
            let payload = routine_payload(RoutinePayloadFields {
                title: Some(title),
                prompt: Some(prompt),
                schedule_kind: Some(schedule_kind),
                interval_minutes: *interval_minutes,
                time_of_day: time_of_day.as_ref(),
                days_of_week: days_of_week.as_deref(),
                timezone: effective_timezone.as_ref(),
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
                Ok(value) => {
                    let message = if value
                        .get("queued")
                        .and_then(Value::as_bool)
                        .unwrap_or(false)
                    {
                        let id = value
                            .get("routine_id")
                            .and_then(Value::as_i64)
                            .unwrap_or(*routine_id);
                        let title = value
                            .get("title")
                            .and_then(Value::as_str)
                            .map(str::trim)
                            .filter(|title| !title.is_empty());
                        match title {
                            Some(title) => format!(
                                "루틴 #{id} ({title}) 실행을 백그라운드에서 시작했습니다. 완료 결과는 루틴 실행 기록(및 알림 정책에 따라 대화방)에서 확인할 수 있습니다."
                            ),
                            None => format!(
                                "루틴 #{id} 실행을 백그라운드에서 시작했습니다. 완료 결과는 루틴 실행 기록(및 알림 정책에 따라 대화방)에서 확인할 수 있습니다."
                            ),
                        }
                    } else {
                        format!("루틴 #{routine_id}을(를) 즉시 실행했습니다.")
                    };
                    ActionExecutionResult::success(message, value)
                }
                Err(error) => broker_error("루틴 즉시 실행", error),
            }
        }
        HubBotAction::CancelMission { mission_id } => {
            match broker.cancel_mission(*mission_id).await {
                Ok(value) => {
                    let mission = value.get("mission").unwrap_or(&value);
                    let title = mission
                        .get("title")
                        .and_then(Value::as_str)
                        .map(str::trim)
                        .filter(|v| !v.is_empty());
                    let msg = match title {
                        Some(title) => format!(
                            "미션 #{mission_id} '{}'을(를) 취소했습니다.",
                            clip_chars(title, 60)
                        ),
                        None => format!("미션 #{mission_id}을(를) 취소했습니다."),
                    };
                    ActionExecutionResult::success(msg, value)
                }
                Err(error) => broker_error("미션 취소", error),
            }
        }
        HubBotAction::ListMissions => match broker.list_missions().await {
            Ok(value) => {
                let missions = value
                    .get("missions")
                    .and_then(Value::as_array)
                    .or_else(|| value.as_array());
                let count = missions.map_or(0, Vec::len);
                let message = if count == 0 {
                    "등록된 미션이 없습니다.".to_owned()
                } else {
                    let preview = missions
                        .unwrap()
                        .iter()
                        .take(5)
                        .map(|mission| {
                            let id = mission
                                .get("id")
                                .and_then(Value::as_i64)
                                .unwrap_or_default();
                            let title = mission
                                .get("title")
                                .and_then(Value::as_str)
                                .unwrap_or("미션");
                            let status = mission
                                .get("status")
                                .and_then(Value::as_str)
                                .unwrap_or("unknown");
                            format!("#{id} {}({status})", clip_chars(title, 30))
                        })
                        .collect::<Vec<_>>()
                        .join(", ");
                    format!("미션 {count}건을 확인했습니다: {preview}")
                };
                ActionExecutionResult::success(message, value)
            }
            Err(error) => broker_error("미션 목록 조회", error),
        },
        HubBotAction::DiagnoseStuckTask {
            task_id,
            bot_id,
            query,
        } => {
            execute_diagnose_stuck_task(
                *task_id,
                bot_id.as_deref(),
                query.as_deref(),
                broker,
                ctx,
                &peers,
            )
            .await
        }
        HubBotAction::PlanMission {
            title,
            goal,
            steps,
            auto_plan,
        } => {
            let mut payload = Map::new();
            if let Some(title) = title.as_deref().map(str::trim).filter(|v| !v.is_empty()) {
                payload.insert("title".to_owned(), json!(title));
            }
            payload.insert("goal".to_owned(), json!(goal));
            if let Some(steps) = steps.as_ref().filter(|items| !items.is_empty()) {
                payload.insert("steps".to_owned(), Value::Array(steps.clone()));
            }
            payload.insert("auto_plan".to_owned(), json!(*auto_plan));
            match broker.create_mission(&Value::Object(payload)).await {
                Ok(value) => {
                    let mission = value.get("mission").unwrap_or(&value);
                    let id = mission.get("id").and_then(Value::as_i64);
                    let resolved_title = mission
                        .get("title")
                        .and_then(Value::as_str)
                        .filter(|v| !v.trim().is_empty())
                        .or_else(|| title.as_deref().filter(|v| !v.trim().is_empty()))
                        .unwrap_or(goal);
                    let step_count = mission
                        .get("steps")
                        .and_then(Value::as_array)
                        .map_or(0, Vec::len);
                    let id_label = id.map(|n| format!(" #{n}")).unwrap_or_default();
                    ActionExecutionResult::success(
                        format!(
                            "미션 드래프트{id_label} '{}'({step_count}단계)을(를) 생성했습니다.",
                            clip_chars(resolved_title, 60)
                        ),
                        value,
                    )
                }
                Err(error) => broker_error("미션 드래프트 생성", error),
            }
        }
        HubBotAction::LaunchMission { mission_id } => {
            match broker.launch_mission(*mission_id).await {
                Ok(value) => {
                    let mission = value.get("mission").unwrap_or(&value);
                    let title = mission
                        .get("title")
                        .and_then(Value::as_str)
                        .map(str::trim)
                        .filter(|v| !v.is_empty());
                    let msg = match title {
                        Some(title) => format!(
                            "미션 #{mission_id} '{}'을(를) 시작했습니다.",
                            clip_chars(title, 60)
                        ),
                        None => format!("미션 #{mission_id}을(를) 시작했습니다."),
                    };
                    ActionExecutionResult::success(msg, value)
                }
                Err(error) => broker_error("미션 실행", error),
            }
        }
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
        HubBotAction::TodoWrite { .. } | HubBotAction::ReadSpill { .. } => {
            ActionExecutionResult::failure("로컬 두뇌 도구는 브로커로 실행할 수 없습니다.")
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

fn task_assignee_ids(task: &Value) -> Vec<String> {
    let mut ids = Vec::new();
    if let Some(arr) = task.get("assignees").and_then(Value::as_array) {
        for item in arr {
            if let Some(id) = item
                .as_str()
                .or_else(|| item.get("id").and_then(Value::as_str))
                .map(str::trim)
                .filter(|value| !value.is_empty())
                && !ids
                    .iter()
                    .any(|existing: &String| existing.eq_ignore_ascii_case(id))
            {
                ids.push(id.to_owned());
            }
        }
    }
    for key in ["assignee_id", "assignee", "bot_id"] {
        if let Some(id) = task
            .get(key)
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|value| !value.is_empty())
            && !ids
                .iter()
                .any(|existing: &String| existing.eq_ignore_ascii_case(id))
        {
            ids.push(id.to_owned());
        }
    }
    ids
}

fn stuck_cause_label_kr(cause: &str) -> &'static str {
    match cause {
        "unassigned" => "담당 봇 미배정",
        "assignee_offline" => "담당 봇 오프라인",
        "pending_approval" => "사람 승인 대기",
        "no_recent_reply" => "최근 응답 없음",
        "active_working" => "정상 작업 중",
        "on_track" => "정상 진행 중",
        _ => "확인 필요",
    }
}

async fn execute_diagnose_stuck_task(
    task_id: Option<i64>,
    bot_id: Option<&str>,
    query: Option<&str>,
    broker: &BrokerClient,
    ctx: &BrokerContext,
    peers: &[PeerInfo],
) -> ActionExecutionResult {
    let task_list = match broker.list_tasks(Some(200), None, None).await {
        Ok(list) => list,
        Err(error) => return broker_error("막힌 업무 진단", error),
    };

    let bot_needle = bot_id.map(str::trim).filter(|value| !value.is_empty());
    let resolved_bot_id =
        bot_needle.and_then(|needle| resolve_peer(needle, peers).map(|p| p.id.as_str()));
    let query_needle = query
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .map(str::to_lowercase);

    let matched_tasks: Vec<&Value> = if let Some(target_id) = task_id {
        task_list
            .tasks
            .iter()
            .filter(|task| task.get("id").and_then(Value::as_i64) == Some(target_id))
            .collect()
    } else {
        task_list
            .tasks
            .iter()
            .filter(|task| {
                let status = task
                    .get("status")
                    .and_then(Value::as_str)
                    .unwrap_or("queued")
                    .to_ascii_lowercase();
                !matches!(status.as_str(), "done" | "cancelled" | "completed")
            })
            .filter(|task| {
                let Some(raw_bot) = bot_needle else {
                    return true;
                };
                let assignees = task_assignee_ids(task);
                assignees.iter().any(|assignee| {
                    assignee.eq_ignore_ascii_case(raw_bot)
                        || resolved_bot_id.is_some_and(|id| assignee.eq_ignore_ascii_case(id))
                        || resolve_peer(assignee, peers)
                            .is_some_and(|peer| peer.matches_target(raw_bot))
                })
            })
            .filter(|task| {
                let Some(needle) = query_needle.as_deref() else {
                    return true;
                };
                ["title", "description", "latest_update", "room_id"]
                    .iter()
                    .any(|field| {
                        task.get(*field)
                            .and_then(Value::as_str)
                            .is_some_and(|value| value.to_lowercase().contains(needle))
                    })
            })
            .take(5)
            .collect()
    };

    if matched_tasks.is_empty() {
        let msg = if let Some(target_id) = task_id {
            format!("업무 #{target_id}을(를) 찾을 수 없습니다.")
        } else {
            "조건에 맞는 진행 중/막힌 업무가 없습니다.".to_owned()
        };
        return ActionExecutionResult::success(
            msg,
            json!({
                "diagnoses": [],
                "count": 0,
                "task_id": task_id,
                "bot_id": bot_id,
                "query": query,
            }),
        );
    }

    let pending_approvals = pending_approval_entries(Some(ctx));
    let now = Utc::now();
    let stall_minutes = i64::from(ctx.config.stall_threshold_minutes.max(1));
    let mut diagnoses = Vec::with_capacity(matched_tasks.len());
    let mut summary_items = Vec::with_capacity(matched_tasks.len());

    for task in matched_tasks {
        let id = task.get("id").and_then(Value::as_i64).unwrap_or_default();
        let title = task
            .get("title")
            .and_then(Value::as_str)
            .unwrap_or("업무")
            .trim()
            .to_owned();
        let status = task
            .get("status")
            .and_then(Value::as_str)
            .unwrap_or("queued")
            .to_owned();
        let room_id = task
            .get("room_id")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|value| !value.is_empty())
            .map(str::to_owned)
            .unwrap_or_else(|| format!("task:{id}"));
        let assignees = task_assignee_ids(task);

        let mut any_offline = false;
        let mut any_active_working = false;
        let mut assignee_views = Vec::with_capacity(assignees.len());
        for assignee_id in &assignees {
            if let Some(peer) = resolve_peer(assignee_id, peers) {
                let peer_status = peer.status.as_deref().unwrap_or("online");
                let peer_activity = peer.activity.as_deref().unwrap_or("idle");
                let offline = peer_status.eq_ignore_ascii_case("offline");
                if offline {
                    any_offline = true;
                } else if peer_activity.eq_ignore_ascii_case("working") {
                    any_active_working = true;
                }
                assignee_views.push(json!({
                    "id": peer.id,
                    "name": peer.display_label(),
                    "status": peer_status,
                    "activity": peer_activity,
                    "activity_detail": peer.activity_detail,
                    "backend_status": peer.backend_status,
                    "last_seen": peer.last_seen,
                }));
            } else {
                assignee_views.push(json!({
                    "id": assignee_id,
                    "name": assignee_id,
                    "status": "unknown",
                    "activity": "unknown",
                }));
            }
        }

        let messages = if id > 0 {
            broker
                .read_room_messages(&room_id, Some(12))
                .await
                .map(|page| page.messages)
                .unwrap_or_default()
        } else {
            Vec::new()
        };

        let task_tag = format!("#{id}");
        let linked_approvals: Vec<Value> = pending_approvals
            .iter()
            .filter(|entry| {
                let source_room = entry
                    .get("source_room_id")
                    .or_else(|| entry.get("room_id"))
                    .and_then(Value::as_str)
                    .unwrap_or_default();
                let requester = entry
                    .get("requester_id")
                    .and_then(Value::as_str)
                    .unwrap_or_default();
                let card_title = entry
                    .get("title")
                    .and_then(Value::as_str)
                    .unwrap_or_default();
                let card_summary = entry
                    .get("summary")
                    .and_then(Value::as_str)
                    .unwrap_or_default();
                source_room.eq_ignore_ascii_case(&room_id)
                    || assignees
                        .iter()
                        .any(|assignee| assignee.eq_ignore_ascii_case(requester))
                    || (id > 0
                        && (card_title.contains(&task_tag) || card_summary.contains(&task_tag)))
            })
            .map(|entry| pending_approval_view(entry, peers, &ctx.rooms))
            .collect();

        let last_message = messages.last();
        let message_is_from_assignee = |msg: &Value| {
            msg.get("from_id")
                .and_then(Value::as_str)
                .is_some_and(|from_id| {
                    assignees
                        .iter()
                        .any(|assignee| assignee.eq_ignore_ascii_case(from_id))
                })
        };
        let last_from_assignee = last_message.is_some_and(&message_is_from_assignee);
        let message_age_minutes = |msg: &Value| {
            msg.get("sent_at")
                .or_else(|| msg.get("created_at"))
                .and_then(Value::as_str)
                .and_then(|ts| parse_time(Some(ts)))
                .map(|ts| (now - ts).num_minutes())
        };
        let last_msg_age_minutes = last_message.and_then(message_age_minutes);
        let latest_assignee_age_minutes = messages
            .iter()
            .rev()
            .find(|msg| message_is_from_assignee(msg))
            .and_then(message_age_minutes);
        let has_fresh_assignee_activity =
            latest_assignee_age_minutes.is_some_and(|minutes| minutes < 30);
        let unanswered_request_is_stale = !last_from_assignee
            && last_msg_age_minutes.is_some_and(|minutes| minutes >= stall_minutes);
        let no_recent_reply = messages.is_empty()
            || (!has_fresh_assignee_activity
                && (last_from_assignee
                    || unanswered_request_is_stale
                    || last_msg_age_minutes.is_none()));
        let healthy_on_track = !assignees.is_empty()
            && !any_offline
            && linked_approvals.is_empty()
            && has_fresh_assignee_activity;

        let mut causes: Vec<&'static str> = Vec::new();
        if assignees.is_empty() {
            causes.push("unassigned");
        }
        if any_offline {
            causes.push("assignee_offline");
        }
        if !linked_approvals.is_empty() {
            causes.push("pending_approval");
        }
        if any_active_working {
            causes.push("active_working");
        } else if !assignees.is_empty() && no_recent_reply {
            causes.push("no_recent_reply");
        } else if healthy_on_track {
            causes.push("on_track");
        }
        if causes.is_empty() {
            causes.push(if no_recent_reply {
                "no_recent_reply"
            } else {
                "on_track"
            });
        }
        let primary_cause = causes[0];

        summary_items.push(format!(
            "#{id} {} ({})",
            clip_chars(&title, 30),
            stuck_cause_label_kr(primary_cause)
        ));
        diagnoses.push(json!({
            "task_id": id,
            "title": title,
            "status": status,
            "room_id": room_id,
            "assignees": assignee_views,
            "recent_message_count": messages.len(),
            "last_message": last_message.map(|msg| message_hit(msg, peers)),
            "last_message_age_minutes": last_msg_age_minutes,
            "pending_approvals": linked_approvals,
            "causes": causes,
            "primary_cause": primary_cause,
        }));
    }

    ActionExecutionResult::success(
        format!(
            "업무 {}건 진단 완료: {}",
            diagnoses.len(),
            summary_items.join(", ")
        ),
        json!({
            "diagnoses": diagnoses,
            "count": diagnoses.len(),
            "task_id": task_id,
            "bot_id": bot_id,
            "query": query,
        }),
    )
}

/// Minimal shape-valid arguments for every registry tool, used by parity
/// tests in both `tools.rs` and `engine.rs` to round-trip parse all 49 tools.
#[cfg(test)]
pub(crate) fn minimal_valid_tool_args(name: &str) -> Value {
    match name {
        "search_messages" => json!({"query": "q"}),
        "todo_write" => json!({"goal": "g", "phase": "active", "steps": [], "facts": []}),
        "read_spill" => json!({"spill_id": "spill-1"}),
        "start_background_job" => json!({"title": "t", "prompt": "p"}),
        "message_background_job" => json!({"job_id": 1, "message": "m"}),
        "cancel_background_job" => json!({"job_id": 1}),
        "create_decision_card" => json!({"title": "t"}),
        "ask_bot_status" => json!({"bot_id": "bot-1", "topic": "t", "question": "q"}),
        "send_message_to_bot" => json!({"bot_id": "bot-1", "text": "t"}),
        "broadcast_message" => json!({"text": "t"}),
        "create_and_assign_task" => json!({"title": "t", "bot_id": "bot-1"}),
        "update_task" => json!({"task_id": 1}),
        "reassign_task" => json!({"task_id": 1, "bot_id": "bot-1"}),
        "hide_task_room" => json!({"task_id": 1}),
        "update_peer" => json!({"peer_id": "bot-1"}),
        "interrupt_peer" => json!({"peer_id": "bot-1"}),
        "reconnect_bot" => json!({"bot_id": "bot-1"}),
        "create_room" => json!({"name": "n"}),
        "create_routine" => json!({"title": "t", "prompt": "p"}),
        "update_routine" => json!({"routine_id": 1}),
        "delete_routine" => json!({"routine_id": 1}),
        "run_routine_now" => json!({"routine_id": 1}),
        "cancel_mission" => json!({"mission_id": 1}),
        "plan_mission" => json!({"goal": "g"}),
        "launch_mission" => json!({"mission_id": 1}),
        "save_shared_memory" => json!({"title": "t", "rule": "r"}),
        "upsert_dossier" => json!({"scope": "s", "title": "t", "summary": "x"}),
        "suppress_false_positive" => json!({"scope": "s", "title": "t", "reason": "x"}),
        "upsert_bot_schedule" => json!({
            "bot_id": "bot-1",
            "theme": "theme",
            "title": "t",
            "why": "w",
            "scheduled_at": "2026-12-16T09:00:00+09:00"
        }),
        "update_bot_schedule_status" => json!({"id": 1, "status": "done"}),
        "delete_bot_schedule" => json!({"id": 1}),
        "record_shared_state" => json!({"topic": "t", "summary": "s"}),
        "decide_approval" => json!({"approval_id": 1, "decision": "approve"}),
        "register_host_agent" => json!({"host_id": "host-1", "agent_id": "agent-1"}),
        "add_host_cli_bot" => json!({"host_id": "host-1", "alias": "a", "cli": "claude"}),
        "update_room" => json!({"room_id": "room-1"}),
        "delete_room" => json!({"room_id": "room-1"}),
        _ => json!({}),
    }
}

#[cfg(test)]
mod tests {
    use super::hubbot_chat_tool_definitions;
    use super::hubbot_core_tool_definitions;
    use super::{
        HubBotAction, PeerInfo, action_live_preflight_error, action_preflight_error,
        action_preview_lines, action_preview_lines_with_context, action_summary,
        action_summary_with_context, approval_preflight_error, classify_target_peer,
        coalesce_actions, denial_message, evaluate_action, execute_broker_action, parse_peer_infos,
        parse_tool_call,
    };
    use super::{
        TOOL_REGISTRY, ToolSurface, minimal_valid_tool_args, routine_base_tool_names,
        routine_outreach_opt_in_tool_names, routine_tool_allowed,
    };
    use crate::broker_client::{BrokerClient, BrokerContext};
    use crate::hubbot_tool_definitions;
    use crate::test_support::{MockHttpServer, RecordedRequest};
    use chrono::Utc;
    use hubbot_policy_core::{
        ACTION_APPROVAL, ACTION_PEER_INFRA, ACTION_READ, ACTION_ROOM_OR_ROUTINE,
        ACTION_SAFE_OUTREACH, ACTION_TASK_MUTATION,
    };
    use hubbot_policy_core::{
        DECISION_ALLOW, DECISION_DENY, DECISION_REQUIRE_CONFIRMATION, TARGET_AGENT_BOT,
        TARGET_HOST, TARGET_HUBBOT, TARGET_HUMAN, TARGET_UNKNOWN,
    };
    use serde_json::{Value, json};
    use std::collections::HashSet as StdHashSet;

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

    async fn freshness_client_and_server(
        rows: Vec<Value>,
        schedule_status: u16,
    ) -> (BrokerClient, MockHttpServer) {
        client_and_server(
            move |request| match (request.method.as_str(), request.path.as_str()) {
                ("GET", path) if path.starts_with("/api/schedules") && schedule_status == 200 => {
                    (200, json!({"schedules": rows.clone()}))
                }
                ("GET", path) if path.starts_with("/api/schedules") => {
                    (schedule_status, json!({"error": "boom"}))
                }
                ("POST", "/api/messages") => (200, json!({"message_id": 42})),
                _ => (404, json!({"error": "unexpected request"})),
            },
        )
        .await
    }

    fn request_count(server: &MockHttpServer, method: &str, path: &str) -> usize {
        let query_prefix = format!("{path}?");
        server
            .requests()
            .iter()
            .filter(|request| {
                request.method == method
                    && (request.path == path || request.path.starts_with(&query_prefix))
            })
            .count()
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
    async fn create_routine_timezone_falls_back_to_context_and_is_omitted_without_one() {
        let routine_action = || {
            parse_tool_call(
                "create_routine",
                &json!({
                    "title": "아침 점검",
                    "prompt": "상태 점검",
                    "schedule_kind": "daily",
                    "time_of_day": "09:00"
                }),
            )
            .expect("routine action")
        };

        // No explicit arg and no context timezone: the field is omitted so
        // the broker applies its own default — never a hardcoded region.
        let (client, server) =
            client_and_server(|_| (201, json!({"ok": true, "routine": {"id": 1}}))).await;
        let result = execute_broker_action(&routine_action(), &client, &context(), "human").await;
        assert!(result.ok, "{}", result.message);
        let body: Value = serde_json::from_str(&server.requests()[0].body).expect("body");
        assert!(body.get("timezone").is_none());

        // No explicit arg, but the context knows the user's timezone.
        let (client, server) =
            client_and_server(|_| (201, json!({"ok": true, "routine": {"id": 2}}))).await;
        let mut ctx = context();
        ctx.user_timezone = "America/New_York".to_owned();
        let result = execute_broker_action(&routine_action(), &client, &ctx, "human").await;
        assert!(result.ok, "{}", result.message);
        let body: Value = serde_json::from_str(&server.requests()[0].body).expect("body");
        assert_eq!(body["timezone"], "America/New_York");

        // An explicit arg always wins over the context timezone.
        let action = parse_tool_call(
            "create_routine",
            &json!({
                "title": "저녁 점검",
                "prompt": "상태 점검",
                "schedule_kind": "daily",
                "time_of_day": "20:00",
                "timezone": "Europe/Berlin"
            }),
        )
        .expect("routine action");
        let (client, server) =
            client_and_server(|_| (201, json!({"ok": true, "routine": {"id": 3}}))).await;
        let result = execute_broker_action(&action, &client, &ctx, "human").await;
        assert!(result.ok, "{}", result.message);
        let body: Value = serde_json::from_str(&server.requests()[0].body).expect("body");
        assert_eq!(body["timezone"], "Europe/Berlin");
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

    #[tokio::test]
    async fn executes_create_and_assign_task_with_dispatch_parity() {
        let (client, server) =
            client_and_server(|_| (201, json!({"ok": true, "task": {"id": 77}}))).await;
        let action = HubBotAction::CreateAndAssignTask {
            title: "배포 준비".to_owned(),
            description: Some("릴리스 노트 작성".to_owned()),
            bot_id: "Hunter".to_owned(),
            due_at: None,
        };
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(result.ok, "{}", result.message);
        assert_eq!(result.data["task"]["id"], 77);
        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        assert_eq!(requests[0].method, "POST");
        assert_eq!(requests[0].path, "/api/tasks");
        let body: Value = serde_json::from_str(&requests[0].body).expect("task body");
        assert_eq!(body["title"], "배포 준비");
        assert_eq!(body["description"], "릴리스 노트 작성");
        assert_eq!(body["assignees"], json!(["bot-1"]));
        assert_eq!(body["created_by"], "hubbot");
        // Legacy Bun parity: dispatching on creation wakes the assigned bot.
        assert_eq!(body["dispatch"], true);
        assert_eq!(body["from_id"], "hubbot");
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

    fn schedule_upsert_action(bot_id: &str) -> HubBotAction {
        HubBotAction::UpsertBotSchedule {
            id: None,
            bot_id: bot_id.to_owned(),
            theme: "관제".to_owned(),
            title: "시간별 상태 점검".to_owned(),
            why: "정시 보고 누락을 막기 위해".to_owned(),
            scheduled_at: "2026-03-01T10:00:00Z".to_owned(),
            duration_min: Some(30),
            status: None,
            details: None,
            task_id: None,
            room_id: None,
            deferred_from: None,
            defer_reason: None,
        }
    }

    #[test]
    fn schedule_tools_parse_round_trip_and_definitions_are_exposed() {
        let list = parse_tool_call(
            "list_bot_schedules",
            &json!({"bot_id": "헌터", "status": "PENDING", "theme": "관제", "from": "2026-03-01T00:00:00Z", "to": "2026-03-02T00:00:00Z"}),
        )
        .expect("list parse");
        match list {
            HubBotAction::ListBotSchedules {
                bot_id,
                status,
                theme,
                from,
                to,
            } => {
                assert_eq!(bot_id.as_deref(), Some("헌터"));
                assert_eq!(status.as_deref(), Some("pending"));
                assert_eq!(theme.as_deref(), Some("관제"));
                assert_eq!(from.as_deref(), Some("2026-03-01T00:00:00Z"));
                assert_eq!(to.as_deref(), Some("2026-03-02T00:00:00Z"));
            }
            other => panic!("unexpected action: {}", other.tool_name()),
        }

        let upsert = parse_tool_call(
            "upsert_bot_schedule",
            &json!({
                "bot_id": "헌터",
                "theme": "관제",
                "title": "정시 상태 점검",
                "why": "보고 누락 방지",
                "scheduled_at": "2026-03-01T10:00:00Z",
                "duration_min": 45,
                "status": "HOLD",
                "details": "세부",
                "task_id": 7,
                "room_id": "room-1",
                "deferred_from": "2026-03-01T09:00:00Z",
                "defer_reason": "선행 작업 지연"
            }),
        )
        .expect("upsert parse");
        match upsert {
            HubBotAction::UpsertBotSchedule {
                bot_id,
                status,
                duration_min,
                task_id,
                defer_reason,
                ..
            } => {
                assert_eq!(bot_id, "헌터");
                assert_eq!(status.as_deref(), Some("hold"));
                assert_eq!(duration_min, Some(45));
                assert_eq!(task_id, Some(7));
                assert_eq!(defer_reason.as_deref(), Some("선행 작업 지연"));
            }
            other => panic!("unexpected action: {}", other.tool_name()),
        }

        let update = parse_tool_call(
            "update_bot_schedule_status",
            &json!({"id": 12, "status": "DEFERRED", "defer_reason": "의존 작업 지연", "scheduled_at": "2026-03-01T12:00:00Z"}),
        )
        .expect("update parse");
        match update {
            HubBotAction::UpdateBotScheduleStatus {
                id,
                status,
                defer_reason,
                ..
            } => {
                assert_eq!(id, 12);
                assert_eq!(status, "deferred");
                assert_eq!(defer_reason.as_deref(), Some("의존 작업 지연"));
            }
            other => panic!("unexpected action: {}", other.tool_name()),
        }

        let delete = parse_tool_call(
            "delete_bot_schedule",
            &json!({"id": 12, "reason": "중복 등록"}),
        )
        .expect("delete parse");
        match delete {
            HubBotAction::DeleteBotSchedule { id, reason } => {
                assert_eq!(id, 12);
                assert_eq!(reason.as_deref(), Some("중복 등록"));
            }
            other => panic!("unexpected action: {}", other.tool_name()),
        }

        // Serde tagged round-trips keep the snake_case type tags stable.
        for action in [
            schedule_upsert_action("bot-1"),
            HubBotAction::ListBotSchedules {
                bot_id: None,
                status: None,
                theme: None,
                from: None,
                to: None,
            },
            HubBotAction::UpdateBotScheduleStatus {
                id: 3,
                status: "done".to_owned(),
                scheduled_at: None,
                defer_reason: None,
                details: None,
                why: None,
            },
            HubBotAction::DeleteBotSchedule {
                id: 3,
                reason: None,
            },
        ] {
            let value = serde_json::to_value(&action).expect("serialize");
            let round: HubBotAction = serde_json::from_value(value).expect("deserialize");
            assert_eq!(round.tool_name(), action.tool_name());
        }

        let defs = hubbot_tool_definitions();
        for (name, required) in [
            ("list_bot_schedules", vec![]),
            (
                "upsert_bot_schedule",
                vec!["bot_id", "theme", "title", "why", "scheduled_at"],
            ),
            ("update_bot_schedule_status", vec!["id", "status"]),
            ("delete_bot_schedule", vec!["id"]),
        ] {
            let def = defs
                .iter()
                .find(|def| def.name == name)
                .unwrap_or_else(|| panic!("missing tool def {name}"));
            let required_json: Vec<&str> = def.parameters["required"]
                .as_array()
                .expect("required array")
                .iter()
                .filter_map(Value::as_str)
                .collect();
            assert_eq!(required_json, required, "{name} required");
        }
    }

    #[test]
    fn upsert_bot_schedule_rejects_missing_why_invalid_status_and_bad_timestamp() {
        let missing_why = parse_tool_call(
            "upsert_bot_schedule",
            &json!({
                "bot_id": "헌터",
                "theme": "관제",
                "title": "점검",
                "scheduled_at": "2026-03-01T10:00:00Z"
            }),
        );
        assert!(missing_why.is_err(), "missing why must fail parsing");

        for bad_status in ["blocked", "완료", ""] {
            let mut action = schedule_upsert_action("bot-1");
            if let HubBotAction::UpsertBotSchedule { status, .. } = &mut action {
                *status = Some(bad_status.to_owned());
            }
            assert_eq!(
                evaluate_interactive(&action, &peers(), false, false),
                DECISION_DENY,
                "invalid upsert status {bad_status:?} must be denied"
            );
            let update = HubBotAction::UpdateBotScheduleStatus {
                id: 3,
                status: bad_status.to_owned(),
                scheduled_at: None,
                defer_reason: None,
                details: None,
                why: None,
            };
            assert_eq!(
                evaluate_interactive(&update, &peers(), false, false),
                DECISION_DENY,
                "invalid update status {bad_status:?} must be denied"
            );
        }

        let mut bad_time = schedule_upsert_action("bot-1");
        if let HubBotAction::UpsertBotSchedule { scheduled_at, .. } = &mut bad_time {
            *scheduled_at = "내일 아침".to_owned();
        }
        assert_eq!(
            evaluate_interactive(&bad_time, &peers(), false, false),
            DECISION_DENY,
            "non ISO-8601 scheduled_at must be denied"
        );

        let mut blank_why = schedule_upsert_action("bot-1");
        if let HubBotAction::UpsertBotSchedule { why, .. } = &mut blank_why {
            *why = "   ".to_owned();
        }
        assert_eq!(
            evaluate_interactive(&blank_why, &peers(), false, false),
            DECISION_DENY,
            "blank why must be denied"
        );
    }

    #[test]
    fn upsert_bot_schedule_preflight_refuses_host_human_hubbot_and_unknown_targets() {
        let ctx = context();
        for (target, needle) in [
            ("openbot-host", "호스트"),
            ("맥 호스트", "호스트"),
            ("human", "사람 계정"),
            ("대표", "사람 계정"),
            ("hubbot", "허브봇 자신"),
            ("missing-bot", "찾을 수 없습니다"),
        ] {
            let action = schedule_upsert_action(target);
            let error = action_preflight_error(&action, &ctx, "human")
                .unwrap_or_else(|| panic!("target {target} must be refused"));
            assert!(
                error.contains(needle),
                "target {target} refusal should mention {needle}: {error}"
            );
        }
        for target in ["bot-1", "헌터", "Hunter", "bot-2"] {
            let action = schedule_upsert_action(target);
            assert!(
                action_preflight_error(&action, &ctx, "human").is_none(),
                "valid bot target {target} must pass preflight"
            );
        }
    }

    #[test]
    fn schedule_actions_follow_safe_autoexec_and_delete_confirmation_policy() {
        let peers = peers();
        for action in [
            schedule_upsert_action("bot-1"),
            HubBotAction::UpdateBotScheduleStatus {
                id: 3,
                status: "done".to_owned(),
                scheduled_at: None,
                defer_reason: None,
                details: None,
                why: None,
            },
        ] {
            assert_eq!(
                evaluate_interactive(&action, &peers, true, false),
                DECISION_ALLOW,
                "{} must auto-execute without confirmation",
                action.tool_name()
            );
            assert_eq!(
                evaluate_unattended(&action, &peers, false),
                DECISION_ALLOW,
                "{} must stay allowed unattended",
                action.tool_name()
            );
        }
        assert_eq!(
            evaluate_interactive(
                &HubBotAction::ListBotSchedules {
                    bot_id: None,
                    status: None,
                    theme: None,
                    from: None,
                    to: None,
                },
                &peers,
                true,
                false
            ),
            DECISION_ALLOW
        );

        let delete = HubBotAction::DeleteBotSchedule {
            id: 3,
            reason: Some("중복 등록".to_owned()),
        };
        assert_interactive_confirmation_ladder(&delete, &peers);
        assert_eq!(
            evaluate_unattended(&delete, &peers, false),
            DECISION_DENY,
            "delete must be denied in unattended routines"
        );
    }

    #[tokio::test]
    async fn executes_list_bot_schedules_with_filters() {
        let (client, server) = client_and_server(|_| {
            (
                200,
                json!({"schedules": [{"id": 9, "title": "정시 점검"}], "count": 1}),
            )
        })
        .await;
        let action = HubBotAction::ListBotSchedules {
            bot_id: Some("bot-1".to_owned()),
            status: Some("pending".to_owned()),
            theme: Some("관제".to_owned()),
            from: Some("2026-03-01T00:00:00Z".to_owned()),
            to: Some("2026-03-02T00:00:00Z".to_owned()),
        };
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(result.ok, "{}", result.message);
        assert!(result.message.contains("1건"));
        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        assert_eq!(requests[0].method, "GET");
        assert!(requests[0].path.starts_with("/api/schedules?"));
        for needle in [
            "bot_id=bot-1",
            "status=pending",
            "theme=",
            "from=2026-03-01",
            "to=2026-03-02",
        ] {
            assert!(
                requests[0].path.contains(needle),
                "query missing {needle}: {}",
                requests[0].path
            );
        }
    }

    #[tokio::test]
    async fn executes_upsert_bot_schedule_resolving_display_name() {
        let (client, server) =
            client_and_server(|_| (201, json!({"ok": true, "schedule": {"id": 21}}))).await;
        let action = HubBotAction::UpsertBotSchedule {
            id: None,
            bot_id: "헌터".to_owned(),
            theme: "관제".to_owned(),
            title: "정시 상태 점검".to_owned(),
            why: "보고 누락 방지".to_owned(),
            scheduled_at: "2026-03-01T10:00:00Z".to_owned(),
            duration_min: Some(45),
            status: Some("pending".to_owned()),
            details: Some("브리핑 포함".to_owned()),
            task_id: Some(7),
            room_id: Some("room-1".to_owned()),
            deferred_from: None,
            defer_reason: None,
        };
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(result.ok, "{}", result.message);
        assert!(result.message.contains("일정표에 저장했습니다"));
        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        assert_eq!(requests[0].method, "POST");
        assert_eq!(requests[0].path, "/api/schedules");
        let body: Value = serde_json::from_str(&requests[0].body).expect("upsert body");
        assert_eq!(
            body["bot_id"], "bot-1",
            "display name must resolve to peer id"
        );
        assert_eq!(body["theme"], "관제");
        assert_eq!(body["title"], "정시 상태 점검");
        assert_eq!(body["why"], "보고 누락 방지");
        assert_eq!(body["scheduled_at"], "2026-03-01T10:00:00Z");
        assert_eq!(body["duration_min"], 45);
        assert_eq!(body["status"], "pending");
        assert_eq!(body["details"], "브리핑 포함");
        assert_eq!(body["task_id"], 7);
        assert_eq!(body["room_id"], "room-1");
    }

    #[tokio::test]
    async fn executes_upsert_bot_schedule_refuses_host_target_before_http() {
        let (client, server) = client_and_server(|_| (201, json!({"ok": true}))).await;
        let action = schedule_upsert_action("openbot-host");
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(!result.ok, "host target must fail before any HTTP call");
        assert!(result.message.contains("호스트"));
        assert!(
            server.requests().is_empty(),
            "no HTTP request may be issued for a refused target"
        );
    }

    #[tokio::test]
    async fn executes_update_bot_schedule_status_with_defer_reason() {
        let (client, server) = client_and_server(|_| {
            (
                200,
                json!({"ok": true, "schedule": {"id": 12, "status": "deferred"}}),
            )
        })
        .await;
        let action = HubBotAction::UpdateBotScheduleStatus {
            id: 12,
            status: "deferred".to_owned(),
            scheduled_at: Some("2026-03-01T12:00:00Z".to_owned()),
            defer_reason: Some("선행 작업 지연".to_owned()),
            details: Some("오후로 이동".to_owned()),
            why: None,
        };
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(result.ok, "{}", result.message);
        assert!(result.message.contains("deferred"));
        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        assert_eq!(requests[0].method, "PATCH");
        assert_eq!(requests[0].path, "/api/schedules/12");
        let body: Value = serde_json::from_str(&requests[0].body).expect("update body");
        assert_eq!(body["status"], "deferred");
        assert_eq!(body["scheduled_at"], "2026-03-01T12:00:00Z");
        assert_eq!(body["defer_reason"], "선행 작업 지연");
        assert_eq!(body["details"], "오후로 이동");
        assert!(body.get("why").is_none());
    }

    #[tokio::test]
    async fn executes_delete_bot_schedule_with_delete_method() {
        let (client, server) =
            client_and_server(|_| (200, json!({"ok": true, "deleted": 1}))).await;
        let action = HubBotAction::DeleteBotSchedule {
            id: 12,
            reason: Some("중복 등록".to_owned()),
        };
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(result.ok, "{}", result.message);
        assert!(result.message.contains("삭제했습니다"));
        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        assert_eq!(requests[0].method, "DELETE");
        assert_eq!(requests[0].path, "/api/schedules/12");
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

    // ---------------------------------------------------------------------------
    // COO bot-provisioning & room-management tools
    // ---------------------------------------------------------------------------

    fn coo_peer_rows() -> Vec<Value> {
        vec![
            json!({
                "id": "host-9",
                "alias": "Lab-Host",
                "display_name": "랩 호스트",
                "kind": "openbot-host",
                "role": "host",
                "status": "online",
                "agents": [
                    {"id": "agent-1", "name": "리서처"},
                    {"id": "agent-2", "name": "분석가"}
                ],
                "host_capabilities": {
                    "installed_clis": [
                        {"cli": "claude", "installed": true, "version": "2.1.0"},
                        {"cli": "codex", "installed": false},
                        {"cli": "pi", "installed": true}
                    ]
                },
                "desired_cli_bots": [
                    {"alias": "lab-claude", "cli": "claude", "enabled": true}
                ]
            }),
            json!({
                "id": "bot-11",
                "alias": "Researcher",
                "display_name": "리서처봇",
                "kind": "openbot",
                "role": "bot",
                "peer_category": "agent_bot",
                "status": "online",
                "host_id": "host-9",
                "agent_id": "agent-1"
            }),
            json!({
                "id": "bot-12",
                "alias": "MacBot",
                "display_name": "맥대표",
                "kind": "openbot",
                "role": "bot",
                "peer_category": "agent_bot",
                "status": "online",
                "host_id": "host-9"
            }),
            json!({
                "id": "human",
                "alias": "CEO",
                "display_name": "대표",
                "role": "human",
                "status": "online"
            }),
        ]
    }

    fn coo_context() -> BrokerContext {
        BrokerContext {
            peers: coo_peer_rows(),
            rooms: vec![
                json!({"id": "grp:ops", "name": "운영방", "members": ["bot-11", "human"]}),
                json!({"id": "grp:dup-a", "name": "중복방", "members": ["bot-11"]}),
                json!({"id": "grp:dup-b", "name": "중복방", "members": ["human"]}),
                json!({"id": "task:9", "name": "업무방 9", "members": ["bot-11", "human"]}),
            ],
            ..BrokerContext::default()
        }
    }

    fn register_action(host: &str, agent: &str) -> HubBotAction {
        HubBotAction::RegisterHostAgent {
            host_id: host.to_owned(),
            agent_id: agent.to_owned(),
            alias: None,
            role: None,
            summary: None,
        }
    }

    fn add_cli_action(host: &str, cli: &str) -> HubBotAction {
        HubBotAction::AddHostCliBot {
            host_id: host.to_owned(),
            alias: format!("lab-{cli}"),
            cli: cli.to_owned(),
            cwd: None,
            agent_id: None,
            auto_approve: None,
            enabled: None,
        }
    }

    fn update_room_action(room: &str) -> HubBotAction {
        HubBotAction::UpdateRoom {
            room_id: room.to_owned(),
            name: None,
            members: None,
            add_members: None,
            remove_members: None,
            bot_relay: Some(true),
        }
    }

    #[test]
    fn coo_tools_parse_round_trip_and_definitions_are_exposed() {
        let cases: Vec<(&str, Value, HubBotAction)> = vec![
            (
                "list_host_capabilities",
                json!({"host_id": "랩 호스트"}),
                HubBotAction::ListHostCapabilities {
                    host_id: Some("랩 호스트".to_owned()),
                },
            ),
            (
                "register_host_agent",
                json!({"host_id": "랩 호스트", "agent_id": "agent-2", "alias": "분석가", "role": "research", "summary": "조사 담당"}),
                HubBotAction::RegisterHostAgent {
                    host_id: "랩 호스트".to_owned(),
                    agent_id: "agent-2".to_owned(),
                    alias: Some("분석가".to_owned()),
                    role: Some("research".to_owned()),
                    summary: Some("조사 담당".to_owned()),
                },
            ),
            (
                "add_host_cli_bot",
                json!({"host_id": "랩 호스트", "alias": "lab-pi", "cli": "PI", "cwd": "/tmp/lab", "agent_id": "agent-2", "auto_approve": true, "enabled": false}),
                HubBotAction::AddHostCliBot {
                    host_id: "랩 호스트".to_owned(),
                    alias: "lab-pi".to_owned(),
                    cli: "pi".to_owned(),
                    cwd: Some("/tmp/lab".to_owned()),
                    agent_id: Some("agent-2".to_owned()),
                    auto_approve: Some(true),
                    enabled: Some(false),
                },
            ),
            (
                "update_room",
                json!({"room_id": "운영방", "name": "신규 운영방", "add_members": ["맥대표"], "remove_members": ["리서처봇"], "bot_relay": true}),
                HubBotAction::UpdateRoom {
                    room_id: "운영방".to_owned(),
                    name: Some("신규 운영방".to_owned()),
                    members: None,
                    add_members: Some(vec!["맥대표".to_owned()]),
                    remove_members: Some(vec!["리서처봇".to_owned()]),
                    bot_relay: Some(true),
                },
            ),
            (
                "delete_room",
                json!({"room_id": "grp:ops"}),
                HubBotAction::DeleteRoom {
                    room_id: "grp:ops".to_owned(),
                },
            ),
        ];

        for (name, args, expected) in cases {
            let parsed = parse_tool_call(name, &args).expect("coo tool should parse");
            assert_eq!(parsed, expected, "parsed action for {name}");
            assert_eq!(parsed.tool_name(), name);
            let serialized = serde_json::to_value(&parsed).expect("serialize");
            let decoded: HubBotAction = serde_json::from_value(serialized).expect("deserialize");
            assert_eq!(decoded, parsed, "serde round-trip for {name}");
        }

        let definitions = hubbot_tool_definitions();
        let names = definitions
            .iter()
            .map(|definition| definition.name.as_str())
            .collect::<Vec<_>>();
        for expected in [
            "list_host_capabilities",
            "register_host_agent",
            "add_host_cli_bot",
            "update_room",
            "delete_room",
        ] {
            assert!(names.contains(&expected), "missing tool: {expected}");
        }
    }

    #[test]
    fn coo_policy_gates_provisioning_and_room_management() {
        let peers = parse_peer_infos(&coo_peer_rows());

        // Read-only capability listing auto-executes everywhere.
        let list = HubBotAction::ListHostCapabilities {
            host_id: Some("랩 호스트".to_owned()),
        };
        assert_eq!(
            evaluate_interactive(&list, &peers, false, false),
            DECISION_ALLOW
        );
        assert_eq!(evaluate_unattended(&list, &peers, false), DECISION_ALLOW);

        // Host provisioning is confirm-gated interactively and denied in
        // autonomous routines.
        for action in [
            register_action("랩 호스트", "agent-2"),
            add_cli_action("랩 호스트", "pi"),
        ] {
            assert_interactive_confirmation_ladder(&action, &peers);
            assert_eq!(
                evaluate_unattended(&action, &peers, true),
                DECISION_DENY,
                "{} must be denied unattended",
                action.tool_name()
            );
        }

        // Human/hubbot/unknown targets never pass policy.
        for target in ["human", "대표", "hubbot", "missing-host"] {
            for action in [
                register_action(target, "agent-2"),
                add_cli_action(target, "pi"),
            ] {
                assert_eq!(
                    evaluate_interactive(&action, &peers, true, true),
                    DECISION_DENY,
                    "{} must be denied for {target}",
                    action.tool_name()
                );
            }
        }

        // Room management is confirm-gated interactively, denied unattended.
        for action in [
            update_room_action("운영방"),
            HubBotAction::DeleteRoom {
                room_id: "grp:ops".to_owned(),
            },
        ] {
            assert_interactive_confirmation_ladder(&action, &peers);
            assert_eq!(evaluate_unattended(&action, &peers, false), DECISION_DENY);
        }
    }

    #[test]
    fn coo_shape_validation_rejects_bad_cli_and_bad_agent_ids() {
        let peers = parse_peer_infos(&coo_peer_rows());
        let bad_cli = HubBotAction::AddHostCliBot {
            host_id: "랩 호스트".to_owned(),
            alias: "lab-x".to_owned(),
            cli: "cursor".to_owned(),
            cwd: None,
            agent_id: None,
            auto_approve: None,
            enabled: None,
        };
        assert_eq!(
            evaluate_interactive(&bad_cli, &peers, false, false),
            DECISION_DENY,
            "invalid CLI must be denied before policy"
        );

        let bad_agent_id = HubBotAction::RegisterHostAgent {
            host_id: "랩 호스트".to_owned(),
            agent_id: "Bad Agent!".to_owned(),
            alias: None,
            role: None,
            summary: None,
        };
        assert_eq!(
            evaluate_interactive(&bad_agent_id, &peers, false, false),
            DECISION_DENY
        );

        let empty_update = HubBotAction::UpdateRoom {
            room_id: "grp:ops".to_owned(),
            name: None,
            members: None,
            add_members: None,
            remove_members: None,
            bot_relay: None,
        };
        assert_eq!(
            evaluate_interactive(&empty_update, &peers, false, false),
            DECISION_DENY,
            "update_room without any mutation field must be denied"
        );

        let ambiguous = HubBotAction::UpdateRoom {
            room_id: "grp:ops".to_owned(),
            name: None,
            members: Some(vec!["bot-11".to_owned()]),
            add_members: Some(vec!["bot-12".to_owned()]),
            remove_members: None,
            bot_relay: None,
        };
        assert_eq!(
            evaluate_interactive(&ambiguous, &peers, false, false),
            DECISION_DENY
        );
    }

    #[test]
    fn coo_previews_are_human_readable_without_raw_ids() {
        let ctx = coo_context();
        let peers = parse_peer_infos(&ctx.peers);

        let register = register_action("랩 호스트", "agent-2");
        let summary = action_summary_with_context(&register, &peers, Some(&ctx));
        assert!(summary.contains("랩 호스트"), "summary: {summary}");
        assert!(summary.contains("agent-2"));
        assert!(summary.contains("분석가"), "default alias from agent name");
        assert!(!summary.contains("host-9"), "raw host id must not leak");
        let lines = action_preview_lines_with_context(&register, &peers, Some(&ctx));
        let joined = lines.join("\n");
        assert!(joined.contains("호스트: 랩 호스트"), "preview: {joined}");
        assert!(joined.contains("하위 에이전트: agent-2"));
        assert!(!joined.contains("host-9"));

        let add = HubBotAction::AddHostCliBot {
            host_id: "랩 호스트".to_owned(),
            alias: "lab-pi".to_owned(),
            cli: "pi".to_owned(),
            cwd: Some("/tmp/lab".to_owned()),
            agent_id: None,
            auto_approve: None,
            enabled: None,
        };
        let add_summary = action_summary_with_context(&add, &peers, Some(&ctx));
        assert!(add_summary.contains("랩 호스트"));
        assert!(add_summary.contains("pi CLI 봇 'lab-pi'"));
        assert!(add_summary.contains("작업 경로: /tmp/lab"));
        assert!(!add_summary.contains("host-9"));

        let update = HubBotAction::UpdateRoom {
            room_id: "운영방".to_owned(),
            name: None,
            members: None,
            add_members: Some(vec!["맥대표".to_owned()]),
            remove_members: Some(vec!["리서처봇".to_owned()]),
            bot_relay: Some(true),
        };
        let update_summary = action_summary_with_context(&update, &peers, Some(&ctx));
        assert!(
            update_summary.contains("운영방"),
            "summary: {update_summary}"
        );
        assert!(
            !update_summary.contains("grp:ops"),
            "raw room id must not leak"
        );
        let update_lines = action_preview_lines_with_context(&update, &peers, Some(&ctx));
        let joined = update_lines.join("\n");
        assert!(
            joined.contains("현재 참여자: 리서처봇, 대표"),
            "preview: {joined}"
        );
        assert!(joined.contains("추가: 맥대표"));
        assert!(joined.contains("제외: 리서처봇"));
        assert!(joined.contains("봇 릴레이: 허용"));
        assert!(!joined.contains("grp:ops"));

        let delete = HubBotAction::DeleteRoom {
            room_id: "grp:ops".to_owned(),
        };
        let delete_summary = action_summary_with_context(&delete, &peers, Some(&ctx));
        assert!(delete_summary.contains("운영방"));
        assert!(delete_summary.contains("기존 메시지는 보존"));
        assert!(!delete_summary.contains("grp:ops"));

        let create = HubBotAction::CreateRoom {
            name: "전략방".to_owned(),
            members: vec!["리서처봇".to_owned(), "대표".to_owned()],
            id: None,
            bot_relay: false,
        };
        let create_summary = action_summary_with_context(&create, &peers, Some(&ctx));
        assert!(
            create_summary.contains("그룹방 '전략방'을(를) 만듭니다"),
            "summary: {create_summary}"
        );
        let create_lines = action_preview_lines_with_context(&create, &peers, Some(&ctx));
        assert!(create_lines.join("\n").contains("참여자: 리서처봇, 대표"));
    }

    #[test]
    fn add_host_cli_bot_preview_notes_offline_hosts() {
        let mut ctx = coo_context();
        ctx.peers[0]["status"] = json!("offline");
        let peers = parse_peer_infos(&ctx.peers);
        let action = add_cli_action("랩 호스트", "pi");
        let summary = action_summary_with_context(&action, &peers, Some(&ctx));
        assert!(
            summary.contains("현재 오프라인이므로 연결 시 자동 반영"),
            "summary: {summary}"
        );
    }

    #[test]
    fn sync_preflight_refuses_room_and_member_violations_upfront() {
        let ctx = coo_context();

        // Ambiguous full-replace plus delta.
        let ambiguous = HubBotAction::UpdateRoom {
            room_id: "grp:ops".to_owned(),
            name: None,
            members: Some(vec!["bot-11".to_owned()]),
            add_members: Some(vec!["bot-12".to_owned()]),
            remove_members: None,
            bot_relay: None,
        };
        let error = action_preflight_error(&ambiguous, &ctx, "human").expect("ambiguous");
        assert!(error.contains("함께 지정할 수 없습니다"), "error: {error}");

        // Unknown room.
        let unknown = update_room_action("없는 방");
        let error = action_preflight_error(&unknown, &ctx, "human").expect("unknown room");
        assert!(error.contains("찾을 수 없습니다"), "error: {error}");

        // Ambiguous duplicate room names.
        let duplicate = update_room_action("중복방");
        let error = action_preflight_error(&duplicate, &ctx, "human").expect("duplicate");
        assert!(error.contains("여러 개"), "error: {error}");
        assert!(error.contains("grp:dup-a"), "error: {error}");

        // Non-group rooms.
        let task_update = update_room_action("task:9");
        let error = action_preflight_error(&task_update, &ctx, "human").expect("task update");
        assert!(error.contains("task:"), "error: {error}");
        let task_delete = HubBotAction::DeleteRoom {
            room_id: "task:9".to_owned(),
        };
        let error = action_preflight_error(&task_delete, &ctx, "human").expect("task delete");
        assert!(error.contains("hide_task_room"), "error: {error}");

        // Hosts cannot be room members; unknown members are rejected; removing
        // everyone empties the room.
        let host_member = HubBotAction::UpdateRoom {
            room_id: "grp:ops".to_owned(),
            name: None,
            members: None,
            add_members: Some(vec!["랩 호스트".to_owned()]),
            remove_members: None,
            bot_relay: None,
        };
        let error = action_preflight_error(&host_member, &ctx, "human").expect("host member");
        assert!(error.contains("참여자가 될 수 없습니다"), "error: {error}");

        let unknown_member = HubBotAction::UpdateRoom {
            room_id: "grp:ops".to_owned(),
            name: None,
            members: None,
            add_members: Some(vec!["모르는봇".to_owned()]),
            remove_members: None,
            bot_relay: None,
        };
        let error = action_preflight_error(&unknown_member, &ctx, "human").expect("unknown member");
        assert!(error.contains("찾을 수 없는 참여자"), "error: {error}");

        let empty_room = HubBotAction::UpdateRoom {
            room_id: "grp:ops".to_owned(),
            name: None,
            members: None,
            add_members: None,
            remove_members: Some(vec!["리서처봇".to_owned(), "대표".to_owned()]),
            bot_relay: None,
        };
        let error = action_preflight_error(&empty_room, &ctx, "human").expect("empty room");
        assert!(error.contains("1명 이상"), "error: {error}");

        // CreateRoom preflight: empty, host, unknown.
        let empty_create = HubBotAction::CreateRoom {
            name: "방".to_owned(),
            members: vec![],
            id: None,
            bot_relay: false,
        };
        let error = action_preflight_error(&empty_create, &ctx, "human").expect("empty create");
        assert!(error.contains("1명 이상"), "error: {error}");
        let host_create = HubBotAction::CreateRoom {
            name: "방".to_owned(),
            members: vec!["랩 호스트".to_owned()],
            id: None,
            bot_relay: false,
        };
        let error = action_preflight_error(&host_create, &ctx, "human").expect("host create");
        assert!(error.contains("참여자가 될 수 없습니다"), "error: {error}");

        // Valid update passes preflight.
        let valid = HubBotAction::UpdateRoom {
            room_id: "grp:ops".to_owned(),
            name: None,
            members: None,
            add_members: Some(vec!["맥대표".to_owned()]),
            remove_members: Some(vec!["리서처봇".to_owned()]),
            bot_relay: None,
        };
        assert!(action_preflight_error(&valid, &ctx, "human").is_none());
    }

    #[test]
    fn sync_preflight_refuses_bad_host_provisioning_shapes() {
        let ctx = coo_context();

        // Non-host target.
        let not_host = register_action("리서처봇", "agent-2");
        let error = action_preflight_error(&not_host, &ctx, "human").expect("not a host");
        assert!(error.contains("서버 호스트"), "error: {error}");

        // Missing host.
        let missing = add_cli_action("없는호스트", "pi");
        let error = action_preflight_error(&missing, &ctx, "human").expect("missing host");
        assert!(error.contains("찾을 수 없습니다"), "error: {error}");

        // Reserved alias.
        let reserved = HubBotAction::AddHostCliBot {
            host_id: "랩 호스트".to_owned(),
            alias: "HubBot".to_owned(),
            cli: "pi".to_owned(),
            cwd: None,
            agent_id: None,
            auto_approve: None,
            enabled: None,
        };
        let error = action_preflight_error(&reserved, &ctx, "human").expect("reserved alias");
        assert!(error.contains("예약된"), "error: {error}");

        // Conflicting registered alias (alias and id only).
        let conflict = HubBotAction::RegisterHostAgent {
            host_id: "랩 호스트".to_owned(),
            agent_id: "agent-2".to_owned(),
            alias: Some("researcher".to_owned()),
            role: None,
            summary: None,
        };
        let error = action_preflight_error(&conflict, &ctx, "human").expect("alias conflict");
        assert!(error.contains("이미 등록된 피어"), "error: {error}");

        // Agent not reported by the context host.
        let unknown_agent = register_action("랩 호스트", "agent-99");
        let error = action_preflight_error(&unknown_agent, &ctx, "human").expect("bad agent");
        assert!(error.contains("하위 에이전트 'agent-99'"), "error: {error}");

        // Invalid CLI.
        let bad_cli = HubBotAction::AddHostCliBot {
            host_id: "랩 호스트".to_owned(),
            alias: "lab-x".to_owned(),
            cli: "cursor".to_owned(),
            cwd: None,
            agent_id: None,
            auto_approve: None,
            enabled: None,
        };
        let error = action_preflight_error(&bad_cli, &ctx, "human").expect("bad cli");
        assert!(error.contains("opencode"), "error: {error}");

        // Invalid agent_id format.
        let bad_agent_id = HubBotAction::AddHostCliBot {
            host_id: "랩 호스트".to_owned(),
            alias: "lab-x".to_owned(),
            cli: "pi".to_owned(),
            cwd: None,
            agent_id: Some("Bad Agent!".to_owned()),
            auto_approve: None,
            enabled: None,
        };
        let error = action_preflight_error(&bad_agent_id, &ctx, "human").expect("bad agent id");
        assert!(error.contains("하위 에이전트 id"), "error: {error}");

        // Valid provisioning passes.
        assert!(
            action_preflight_error(&register_action("랩 호스트", "agent-2"), &ctx, "human")
                .is_none()
        );
        assert!(
            action_preflight_error(&add_cli_action("랩 호스트", "pi"), &ctx, "human").is_none()
        );
    }

    #[tokio::test]
    async fn live_preflight_verifies_host_agents_and_installed_clis() {
        let (client, server) = client_and_server(|request| {
            assert!(request.path == "/api/peers", "path: {}", request.path);
            (200, json!({"peers": coo_peer_rows()}))
        })
        .await;
        let ctx = coo_context();

        // Uninstalled CLI (codex reports installed: false) is refused upfront
        // listing only the actually installed CLIs.
        let codex = add_cli_action("랩 호스트", "codex");
        let error = action_live_preflight_error(&codex, &ctx, &client, "human")
            .await
            .expect("uninstalled cli must be refused");
        assert!(error.contains("설치되어 있지 않습니다"), "error: {error}");
        assert!(error.contains("claude, pi"), "error: {error}");
        assert!(!error.contains("codex,"), "error: {error}");

        // Installed CLI passes.
        assert!(
            action_live_preflight_error(&add_cli_action("랩 호스트", "pi"), &ctx, &client, "human")
                .await
                .is_none()
        );

        // Already-registered agent is refused.
        let duplicate_agent = register_action("랩 호스트", "agent-1");
        let error = action_live_preflight_error(&duplicate_agent, &ctx, &client, "human")
            .await
            .expect("duplicate agent must be refused");
        assert!(error.contains("이미 봇으로 등록"), "error: {error}");

        // Unregistered agent passes.
        assert!(
            action_live_preflight_error(
                &register_action("랩 호스트", "agent-2"),
                &ctx,
                &client,
                "human"
            )
            .await
            .is_none()
        );

        // Non-provisioning actions never hit the live peer list.
        let before = server.requests().len();
        assert!(
            action_live_preflight_error(&update_room_action("grp:ops"), &ctx, &client, "human")
                .await
                .is_none()
        );
        assert!(
            action_live_preflight_error(&HubBotAction::ListPeers, &ctx, &client, "human")
                .await
                .is_none()
        );
        assert_eq!(server.requests().len(), before);
    }

    #[tokio::test]
    async fn live_preflight_refuses_offline_hosts_and_broker_failures_cleanly() {
        let mut offline_rows = coo_peer_rows();
        offline_rows[0]["status"] = json!("offline");
        let (client, _server) = client_and_server(move |request| {
            assert!(request.path == "/api/peers");
            (200, json!({"peers": offline_rows.clone()}))
        })
        .await;
        let ctx = coo_context();
        let offline = register_action("랩 호스트", "agent-2");
        let error = action_live_preflight_error(&offline, &ctx, &client, "human")
            .await
            .expect("offline host must be refused");
        assert!(error.contains("오프라인"), "error: {error}");

        // Broker failure produces a clean Korean refusal, never silent staging.
        let (failing, _server) = client_and_server(|_| (500, json!({"error": "boom"}))).await;
        let error = action_live_preflight_error(
            &add_cli_action("랩 호스트", "pi"),
            &ctx,
            &failing,
            "human",
        )
        .await
        .expect("broker failure must be refused");
        assert!(
            error.contains("호스트 상태를 확인하지 못했습니다"),
            "error: {error}"
        );
    }

    #[tokio::test]
    async fn live_preflight_refuses_decide_approval_when_real_broker_has_zero_pending_approvals() {
        let (client, server) = client_and_server(|_| (200, json!({"ok": true}))).await;
        let decide = HubBotAction::DecideApproval {
            approval_id: 6,
            decision: "approve".to_owned(),
            note: None,
            selected_option: None,
        };
        // A real broker snapshot (mode="chat") with zero pending approvals
        // must refuse decide_approval before staging — approval #6 cannot
        // exist, so a staged card could only fail at the broker.
        let mut real_ctx = coo_context();
        real_ctx.mode = "chat".to_owned();
        real_ctx.pending_approvals = Vec::new();
        let error = action_live_preflight_error(&decide, &real_ctx, &client, "dashboard")
            .await
            .expect("zero pending approvals on a real broker must be refused");
        assert!(error.contains("대기 중인 승인 카드가 없"), "error: {error}");
        assert!(error.contains("#6"), "error: {error}");

        // Bare unit-test contexts (no mode/hub_settings/briefing marker)
        // keep the sync "unknown" semantics and never hit the broker.
        let before = server.requests().len();
        assert!(
            action_live_preflight_error(&decide, &coo_context(), &client, "dashboard")
                .await
                .is_none(),
            "backward compatibility: bare contexts keep unknown semantics"
        );
        assert_eq!(server.requests().len(), before);
    }

    #[test]
    fn extracts_prefixed_and_chained_schedule_ids_without_bare_hashes() {
        for (text, expected) in [
            ("일정 #68, #61", vec![68, 61]),
            ("일정 #68/#61", vec![68, 61]),
            ("일정 #68·#61", vec![68, 61]),
            ("schedule:#68, #61", vec![68, 61]),
            ("schedule: #68", vec![68]),
            ("schedule:#68", vec![68]),
            ("schedule:68", vec![68]),
            ("schedule #68", vec![68]),
            ("schedule :#68", vec![68]),
            ("schedules #68", vec![68]),
            ("일정:#68", vec![68]),
            ("일정: #68", vec![68]),
            ("일정: 68", vec![68]),
            ("일정 #68 및 #61", vec![68, 61]),
            ("일정 #68와 #61", vec![68, 61]),
            ("일정 #68과 #61", vec![68, 61]),
            ("일정 #68 + #61", vec![68, 61]),
            ("일정 #68&61", vec![68]),
            ("업무 #68", Vec::new()),
            ("PR #494", Vec::new()),
        ] {
            assert_eq!(
                super::extract_referenced_schedule_ids(text),
                expected,
                "unexpected schedule ids for {text}"
            );
        }
    }

    #[test]
    fn schedule_references_reject_counts_times_and_embedded_keywords() {
        for text in [
            "오늘 일정 2건이 아직 미완료",
            "일정 13:00 배포가 아직 대기 중",
            "reschedule: 2 items pending",
            "일정 1건(#68)",
            "schedule 2 items",
            "xschedule:#68",
            "일정 #0",
            "일정 #68x",
            "일정 #13:00",
        ] {
            assert_eq!(
                super::extract_referenced_schedule_ids(text),
                Vec::<i64>::new(),
                "unexpected schedule ids for {text}"
            );
        }
    }

    #[test]
    fn chained_schedule_references_require_hash_prefixed_ids() {
        for (text, expected) in [
            ("일정 #68, 13:00 예정 건이 아직 pending", vec![68]),
            ("일정 #68과 2차 배포가 아직 진행 중", vec![68]),
            ("일정 #68, #61", vec![68, 61]),
            ("일정 #68/#61", vec![68, 61]),
            ("일정 #68·#61", vec![68, 61]),
            ("schedule:#68, #61", vec![68, 61]),
            ("일정 #68, #0, #61", vec![68]),
            ("일정 #68, #61x", vec![68]),
            ("일정 #68&61", vec![68]),
        ] {
            assert_eq!(
                super::extract_referenced_schedule_ids(text),
                expected,
                "unexpected schedule ids for {text}"
            );
        }
    }

    #[test]
    fn incomplete_status_markers_use_precise_words_and_boundaries() {
        for text in [
            "placeholder",
            "threshold",
            "stakeholder",
            "uphold",
            "확인 요청",
            "아직",
            "지연",
        ] {
            assert!(
                !super::has_pending_status_check_marker(text),
                "{text} must not be treated as an incomplete-status marker"
            );
        }
        for text in [
            "pending",
            "deferred",
            "hold",
            "pending으로 남아 있음",
            "미완료",
            "아직 진행",
            "지연 중",
            "보류 상태",
            "미이행",
        ] {
            assert!(
                super::has_pending_status_check_marker(text),
                "{text} must be treated as an incomplete-status marker"
            );
        }
    }

    #[tokio::test]
    async fn send_message_skips_colon_schedule_references_when_closed() {
        for (text, status) in [
            ("[HubBot check] schedule:#68 is still pending.", "done"),
            (
                "[HubBot check] schedule: #68 is still pending.",
                "cancelled",
            ),
        ] {
            let (client, server) =
                freshness_client_and_server(vec![json!({"id": 68, "status": status})], 200).await;
            let action = send_action("Hunter", text);
            let result = execute_broker_action(&action, &client, &context(), "human").await;

            assert!(result.ok, "{}", result.message);
            assert_eq!(result.data["skipped"], json!(true), "{result:?}");
            assert!(
                result.message.contains(&format!("#68({status})")),
                "{}",
                result.message
            );
            assert_eq!(request_count(&server, "POST", "/api/messages"), 0);
            assert_eq!(request_count(&server, "GET", "/api/schedules"), 1);
        }
    }

    #[tokio::test]
    async fn send_message_sends_when_chained_schedule_is_still_open() {
        let (client, server) = freshness_client_and_server(
            vec![
                json!({"id": 68, "status": "done"}),
                json!({"id": 61, "status": "pending"}),
            ],
            200,
        )
        .await;
        let action = send_action(
            "Hunter",
            "일정 #68, #61이 아직 pending으로 남아 있어 확인 요청합니다.",
        );
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(result.ok, "{}", result.message);
        assert_eq!(request_count(&server, "POST", "/api/messages"), 1);
        assert_eq!(request_count(&server, "GET", "/api/schedules"), 1);
    }

    #[tokio::test]
    async fn send_message_fails_open_when_any_chained_schedule_is_missing() {
        let (client, server) =
            freshness_client_and_server(vec![json!({"id": 68, "status": "done"})], 200).await;
        let action = send_action(
            "Hunter",
            "일정 #68, #205가 pending으로 남아 있어 확인 요청합니다.",
        );
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(result.ok, "{}", result.message);
        assert_eq!(request_count(&server, "POST", "/api/messages"), 1);
        assert_eq!(request_count(&server, "GET", "/api/schedules"), 1);
    }

    #[tokio::test]
    async fn send_message_sends_follow_up_without_incomplete_status_marker() {
        for text in [
            "일정 #68 placeholder 반영 후 배포 전 확인 요청합니다",
            "일정 #68 완료본 배포 전 확인 요청합니다",
        ] {
            let (client, server) =
                freshness_client_and_server(vec![json!({"id": 68, "status": "done"})], 200).await;
            let action = send_action("Hunter", text);
            let result = execute_broker_action(&action, &client, &context(), "human").await;

            assert!(result.ok, "{}", result.message);
            assert_eq!(request_count(&server, "POST", "/api/messages"), 1);
            assert_eq!(request_count(&server, "GET", "/api/schedules"), 0);
        }
    }

    #[tokio::test]
    async fn send_message_scopes_live_schedule_lookup_to_target_bot() {
        let (client, server) =
            freshness_client_and_server(vec![json!({"id": 68, "status": "done"})], 200).await;
        let action = send_action("Hunter", "[HubBot check] schedule:#68 is still pending.");
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(result.ok, "{}", result.message);
        let schedule_paths = server
            .requests()
            .into_iter()
            .filter(|request| {
                request.method == "GET" && request.path.starts_with("/api/schedules?")
            })
            .map(|request| request.path)
            .collect::<Vec<_>>();
        assert_eq!(schedule_paths.len(), 1);
        assert!(
            schedule_paths[0].contains("bot_id=bot-1"),
            "schedule lookup must be scoped to the resolved target bot: {}",
            schedule_paths[0]
        );
    }

    #[tokio::test]
    async fn send_message_skips_status_nudge_when_referenced_schedule_is_done() {
        let (client, server) =
            freshness_client_and_server(vec![json!({"id": 68, "status": "done"})], 200).await;
        let action = send_action(
            "Hunter",
            "[허브봇 확인] 일정 #68(13:00 KST 예정)이 아직 pending으로 남아 있어 확인 요청합니다.",
        );
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(result.ok, "{}", result.message);
        assert!(result.message.contains("#68"), "{}", result.message);
        assert!(result.message.contains("done"), "{}", result.message);
        assert!(result.message.contains("생략"), "{}", result.message);
        assert_eq!(request_count(&server, "POST", "/api/messages"), 0);
        assert_eq!(request_count(&server, "GET", "/api/schedules"), 1);
    }

    #[tokio::test]
    async fn send_message_sends_status_nudge_when_referenced_schedule_is_pending() {
        let (client, server) =
            freshness_client_and_server(vec![json!({"id": 68, "status": "pending"})], 200).await;
        let action = send_action(
            "Hunter",
            "[허브봇 확인] 일정 #68(13:00 KST 예정)이 아직 pending으로 남아 있어 확인 요청합니다.",
        );
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(result.ok, "{}", result.message);
        assert!(
            result.message.contains("메시지를 보냈습니다"),
            "{}",
            result.message
        );
        assert_eq!(request_count(&server, "POST", "/api/messages"), 1);
        assert_eq!(request_count(&server, "GET", "/api/schedules"), 1);
    }

    #[tokio::test]
    async fn send_message_sends_completion_report_without_status_check_marker() {
        let (client, server) =
            freshness_client_and_server(vec![json!({"id": 68, "status": "done"})], 200).await;
        let action = send_action(
            "Hunter",
            "일정 #68 완료 확인했습니다. 다음 작업 진행해 주세요.",
        );
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(result.ok, "{}", result.message);
        assert_eq!(request_count(&server, "POST", "/api/messages"), 1);
        assert_eq!(
            request_count(&server, "GET", "/api/schedules"),
            0,
            "completion reports must not pay the freshness-check round trip"
        );
    }

    #[tokio::test]
    async fn send_message_sends_when_any_referenced_schedule_is_still_open() {
        let (client, server) = freshness_client_and_server(
            vec![
                json!({"id": 68, "status": "done"}),
                json!({"id": 61, "status": "pending"}),
            ],
            200,
        )
        .await;
        let action = send_action(
            "Hunter",
            "[허브봇 확인] 일정 #68과 일정 #61이 아직 pending으로 남아 있어 확인 요청합니다.",
        );
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(result.ok, "{}", result.message);
        assert_eq!(request_count(&server, "POST", "/api/messages"), 1);
        assert_eq!(request_count(&server, "GET", "/api/schedules"), 1);
    }

    #[tokio::test]
    async fn send_message_skips_case_insensitive_english_reference_when_cancelled() {
        let (client, server) =
            freshness_client_and_server(vec![json!({"id": 68, "status": "CANCELLED"})], 200).await;
        let action = send_action(
            "Hunter",
            "[HubBot check] Schedule: 68 is still pending and needs confirmation.",
        );
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(result.ok, "{}", result.message);
        assert!(result.message.contains("#68"), "{}", result.message);
        assert!(result.message.contains("cancelled"), "{}", result.message);
        assert_eq!(request_count(&server, "POST", "/api/messages"), 0);
        assert_eq!(request_count(&server, "GET", "/api/schedules"), 1);
    }

    #[tokio::test]
    async fn send_message_fails_open_when_live_schedule_fetch_errors() {
        let (client, server) = freshness_client_and_server(Vec::new(), 500).await;
        let action = send_action(
            "Hunter",
            "[허브봇 확인] 일정 #68(13:00 KST 예정)이 아직 pending으로 남아 있어 확인 요청합니다.",
        );
        let result = execute_broker_action(&action, &client, &context(), "human").await;

        assert!(result.ok, "{}", result.message);
        assert_eq!(request_count(&server, "POST", "/api/messages"), 1);
        assert_eq!(request_count(&server, "GET", "/api/schedules"), 1);
    }

    #[tokio::test]
    async fn broadcast_room_all_targets_dashboard_recipient_in_all_room() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "POST");
            assert_eq!(request.path, "/api/messages");
            (200, json!({"message_id": 42}))
        })
        .await;
        let action = HubBotAction::BroadcastMessage {
            text: "전체 공지".to_owned(),
            target: "room_all".to_owned(),
            bot_ids: Vec::new(),
        };
        let result = execute_broker_action(&action, &client, &coo_context(), "human").await;
        assert!(result.ok, "result: {:?}", result);
        let body = &server.requests()[0].body;
        assert!(
            body.contains("\"to_id\":\"dashboard\""),
            "must target the dashboard recipient, not a 404-ing 'all' peer: {body}"
        );
        assert!(
            body.contains("\"room_id\":\"all\""),
            "must scope the message to the 'all' public room: {body}"
        );
        assert!(!body.contains("\"to_id\":\"all\""), "body: {body}");
    }

    #[tokio::test]
    async fn live_preflight_treats_null_capabilities_as_unknown() {
        let mut rows = coo_peer_rows();
        rows[0].as_object_mut().unwrap().remove("host_capabilities");
        let (client, _server) =
            client_and_server(move |_| (200, json!({"peers": rows.clone()}))).await;
        let ctx = coo_context();
        assert!(
            action_live_preflight_error(
                &add_cli_action("랩 호스트", "gemini"),
                &ctx,
                &client,
                "human"
            )
            .await
            .is_none(),
            "null host_capabilities must not false-block"
        );
    }

    #[tokio::test]
    async fn executes_list_host_capabilities_with_installed_filtering() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "GET");
            assert_eq!(request.path, "/api/peers");
            (200, json!({"peers": coo_peer_rows()}))
        })
        .await;
        let result = execute_broker_action(
            &HubBotAction::ListHostCapabilities {
                host_id: Some("랩 호스트".to_owned()),
            },
            &client,
            &coo_context(),
            "human",
        )
        .await;
        assert!(result.ok, "{}", result.message);
        assert!(
            result.message.contains("미등록 하위 에이전트 1개"),
            "message: {}",
            result.message
        );
        assert!(
            result.message.contains("설치 CLI 2종"),
            "message: {}",
            result.message
        );
        let hosts = result.data["hosts"].as_array().expect("hosts").clone();
        assert_eq!(hosts.len(), 1);
        assert_eq!(hosts[0]["host_name"], "랩 호스트");
        assert_eq!(hosts[0]["installed_clis"], json!(["claude", "pi"]));
        let unregistered = hosts[0]["unregistered_agents"].as_array().unwrap().clone();
        assert_eq!(unregistered.len(), 1);
        assert_eq!(unregistered[0]["id"], "agent-2");
        assert_eq!(unregistered[0]["name"], "분석가");
        let registered = hosts[0]["registered_bots"].as_array().unwrap().clone();
        assert_eq!(registered.len(), 2);
        assert_eq!(hosts[0]["managed_cli_bots"][0]["alias"], "lab-claude");
        assert_eq!(server.requests().len(), 1);
    }

    #[tokio::test]
    async fn executes_register_host_agent_with_derived_alias() {
        let (client, server) =
            client_and_server(|_| (201, json!({"ok": true, "id": "bot-13"}))).await;
        let action = HubBotAction::RegisterHostAgent {
            host_id: "랩 호스트".to_owned(),
            agent_id: "agent-2".to_owned(),
            alias: None,
            role: Some("research".to_owned()),
            summary: Some("조사 담당".to_owned()),
        };
        let result = execute_broker_action(&action, &client, &coo_context(), "human").await;
        assert!(result.ok, "{}", result.message);
        assert!(
            result.message.contains("분석가"),
            "message: {}",
            result.message
        );
        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        assert_eq!(requests[0].method, "POST");
        assert_eq!(requests[0].path, "/api/peers");
        let body: Value = serde_json::from_str(&requests[0].body).expect("peer body");
        assert_eq!(body["alias"], "분석가");
        assert_eq!(body["kind"], "openbot");
        assert_eq!(body["host_id"], "host-9");
        assert_eq!(body["agent_id"], "agent-2");
        assert_eq!(body["role"], "research");
        assert_eq!(body["summary"], "조사 담당");
    }

    #[tokio::test]
    async fn executes_add_host_cli_bot_with_upsert_payload_and_defaults() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "POST");
            assert_eq!(request.path, "/api/hosts/host-9/cli-bots");
            (
                200,
                json!({"ok": true, "host_id": "host-9", "desired_cli_bots": []}),
            )
        })
        .await;
        let action = HubBotAction::AddHostCliBot {
            host_id: "랩 호스트".to_owned(),
            alias: "lab-pi".to_owned(),
            cli: "pi".to_owned(),
            cwd: Some("/tmp/lab".to_owned()),
            agent_id: Some("agent-2".to_owned()),
            auto_approve: None,
            enabled: None,
        };
        let result = execute_broker_action(&action, &client, &coo_context(), "human").await;
        assert!(result.ok, "{}", result.message);
        assert!(result.message.contains("pi CLI 봇 'lab-pi'"));
        let body: Value = serde_json::from_str(&server.requests()[0].body).expect("cli bot body");
        assert_eq!(body["action"], "upsert");
        assert_eq!(body["bot"]["alias"], "lab-pi");
        assert_eq!(body["bot"]["cli"], "pi");
        assert_eq!(body["bot"]["cwd"], "/tmp/lab");
        assert_eq!(body["bot"]["agent_id"], "agent-2");
        assert_eq!(body["bot"]["auto_approve"], false);
        assert_eq!(body["bot"]["enabled"], true);
    }

    #[tokio::test]
    async fn executes_update_room_with_resolved_member_merging() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "PATCH");
            assert_eq!(request.path, "/api/rooms/grp%3Aops");
            (
                200,
                json!({"id": "grp:ops", "name": "운영방", "members": ["human", "bot-12"]}),
            )
        })
        .await;
        let action = HubBotAction::UpdateRoom {
            room_id: "운영방".to_owned(),
            name: None,
            members: None,
            add_members: Some(vec!["맥대표".to_owned()]),
            remove_members: Some(vec!["리서처봇".to_owned()]),
            bot_relay: Some(true),
        };
        let result = execute_broker_action(&action, &client, &coo_context(), "human").await;
        assert!(result.ok, "{}", result.message);
        assert!(result.message.contains("운영방"));
        let body: Value = serde_json::from_str(&server.requests()[0].body).expect("patch body");
        assert_eq!(body["members"], json!(["human", "bot-12"]));
        assert_eq!(body["bot_relay"], true);
        assert!(body.get("name").is_none());
    }

    #[tokio::test]
    async fn executes_delete_room_resolving_group_room_names() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "DELETE");
            assert_eq!(request.path, "/api/rooms/grp%3Aops");
            (200, json!({"ok": true, "id": "grp:ops"}))
        })
        .await;
        let action = HubBotAction::DeleteRoom {
            room_id: "운영방".to_owned(),
        };
        let result = execute_broker_action(&action, &client, &coo_context(), "human").await;
        assert!(result.ok, "{}", result.message);
        assert!(result.message.contains("운영방"));
        assert!(result.message.contains("보존"));
        assert_eq!(server.requests().len(), 1);
    }

    #[tokio::test]
    async fn executes_hide_task_room_through_hidden_preference_routes() {
        let (client, server) = client_and_server(|request| {
            let response = match (request.method.as_str(), request.path.as_str()) {
                ("GET", "/api/rooms/hidden") => {
                    json!({"ok": true, "hidden_room_ids": ["task:7"], "auto_hide_completed": false})
                }
                ("PUT", "/api/rooms/hidden") => json!({"ok": true}),
                _ => json!({"ok": false}),
            };
            (200, response)
        })
        .await;
        let result = execute_broker_action(
            &HubBotAction::HideTaskRoom { task_id: 9 },
            &client,
            &coo_context(),
            "human",
        )
        .await;
        assert!(result.ok, "{}", result.message);
        assert!(result.message.contains("#9"), "message: {}", result.message);
        assert_eq!(result.data["added_count"], 1);
        let put: Value = serde_json::from_str(
            &server
                .requests()
                .iter()
                .find(|request| request.method == "PUT")
                .expect("put request")
                .body,
        )
        .expect("put body");
        assert_eq!(put["hidden_room_ids"], json!(["task:7", "task:9"]));
    }

    #[tokio::test]
    async fn executes_hide_task_room_deduplicates_already_hidden_rooms() {
        let (client, server) = client_and_server(|request| {
            let response = match (request.method.as_str(), request.path.as_str()) {
                ("GET", "/api/rooms/hidden") => {
                    json!({"ok": true, "hidden_room_ids": ["task:9"]})
                }
                ("PUT", "/api/rooms/hidden") => json!({"ok": true}),
                _ => json!({"ok": false}),
            };
            (200, response)
        })
        .await;
        let result = execute_broker_action(
            &HubBotAction::HideTaskRoom { task_id: 9 },
            &client,
            &coo_context(),
            "human",
        )
        .await;
        assert!(result.ok, "{}", result.message);
        assert!(
            result.message.contains("이미 숨겨져"),
            "message: {}",
            result.message
        );
        assert_eq!(result.data["added_count"], 0);
        let put: Value = serde_json::from_str(
            &server
                .requests()
                .iter()
                .find(|request| request.method == "PUT")
                .expect("put request")
                .body,
        )
        .expect("put body");
        assert_eq!(put["hidden_room_ids"], json!(["task:9"]));
    }

    #[tokio::test]
    async fn executes_hide_done_task_rooms_with_counts() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "POST");
            assert_eq!(request.path, "/api/rooms/hide-completed");
            (200, json!({"ok": true, "added_count": 3, "hidden_room_ids": ["task:1", "task:2", "task:3"]}))
        })
        .await;
        let result = execute_broker_action(
            &HubBotAction::HideDoneTaskRooms,
            &client,
            &coo_context(),
            "human",
        )
        .await;
        assert!(result.ok, "{}", result.message);
        assert!(
            result.message.contains("3개를 숨겼습니다"),
            "message: {}",
            result.message
        );
        assert!(
            result.message.contains("총 3개"),
            "message: {}",
            result.message
        );
        assert_eq!(server.requests()[0].body, "{}");
    }

    #[tokio::test]
    async fn executes_run_routine_now_formats_queued_202_responses() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "POST");
            assert_eq!(request.path, "/api/hubbot/routines/4/run");
            let body: Value = serde_json::from_str(&request.body).expect("async body");
            assert_eq!(body, json!({"async": true}));
            (
                202,
                json!({
                    "ok": true,
                    "queued": true,
                    "routine_id": 4,
                    "title": "아침 브리핑",
                }),
            )
        })
        .await;
        let result = execute_broker_action(
            &HubBotAction::RunRoutineNow { routine_id: 4 },
            &client,
            &coo_context(),
            "human",
        )
        .await;
        assert!(result.ok, "{}", result.message);
        assert_eq!(
            result.message,
            "루틴 #4 (아침 브리핑) 실행을 백그라운드에서 시작했습니다. 완료 결과는 루틴 실행 기록(및 알림 정책에 따라 대화방)에서 확인할 수 있습니다."
        );
        assert_eq!(server.requests().len(), 1);

        let (client_no_title, _server_no_title) = client_and_server(|_| {
            (
                202,
                json!({
                    "ok": true,
                    "queued": true,
                    "routine_id": 4,
                    "title": "   ",
                }),
            )
        })
        .await;
        let result_no_title = execute_broker_action(
            &HubBotAction::RunRoutineNow { routine_id: 4 },
            &client_no_title,
            &coo_context(),
            "human",
        )
        .await;
        assert!(result_no_title.ok, "{}", result_no_title.message);
        assert_eq!(
            result_no_title.message,
            "루틴 #4 실행을 백그라운드에서 시작했습니다. 완료 결과는 루틴 실행 기록(및 알림 정책에 따라 대화방)에서 확인할 수 있습니다."
        );
    }

    #[tokio::test]
    async fn executes_run_routine_now_preserves_legacy_sync_response_formatting() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "POST");
            assert_eq!(request.path, "/api/hubbot/routines/4/run");
            (
                200,
                json!({
                    "ok": true,
                    "routine": {"id": 4, "title": "아침 브리핑"},
                    "run": {"status": "ok"},
                }),
            )
        })
        .await;
        let result = execute_broker_action(
            &HubBotAction::RunRoutineNow { routine_id: 4 },
            &client,
            &coo_context(),
            "human",
        )
        .await;
        assert!(result.ok, "{}", result.message);
        assert_eq!(result.message, "루틴 #4을(를) 즉시 실행했습니다.");
        assert_eq!(server.requests().len(), 1);
    }

    #[test]
    fn mission_and_diagnose_tools_parse_and_enforce_policy() {
        let defs = hubbot_tool_definitions();
        for required in [
            "list_missions",
            "plan_mission",
            "launch_mission",
            "diagnose_stuck_task",
        ] {
            assert!(
                defs.iter().any(|def| def.name == required),
                "missing tool definition: {required}"
            );
        }

        let list = parse_tool_call("list_missions", &json!({})).expect("list_missions");
        assert_eq!(list.action_kind(), hubbot_policy_core::ACTION_READ);
        assert!(super::is_read_only_inspection_tool("list_missions"));

        let diag = parse_tool_call(
            "diagnose_stuck_task",
            &json!({"task_id": 12, "bot_id": "bot-1", "query": "배포"}),
        )
        .expect("diagnose_stuck_task");
        assert_eq!(diag.action_kind(), hubbot_policy_core::ACTION_READ);
        assert!(super::is_read_only_inspection_tool("diagnose_stuck_task"));

        // Optional title: only goal is required; auto_plan defaults to true when steps omitted/empty.
        let plan_no_title =
            parse_tool_call("plan_mission", &json!({"goal": "서비스 배포 점검"})).expect("plan");
        assert_eq!(plan_no_title.action_kind(), hubbot_policy_core::ACTION_READ);
        assert!(!super::is_read_only_inspection_tool("plan_mission"));
        assert_eq!(
            plan_no_title,
            HubBotAction::PlanMission {
                title: None,
                goal: "서비스 배포 점검".to_owned(),
                steps: None,
                auto_plan: true,
            }
        );

        let plan_with_steps = parse_tool_call(
            "plan_mission",
            &json!({
                "title": "배포 미션",
                "goal": "릴리스 검증",
                "steps": [{"title": "헬스 체크", "instruction": "확인"}]
            }),
        )
        .expect("plan with steps");
        assert_eq!(
            plan_with_steps,
            HubBotAction::PlanMission {
                title: Some("배포 미션".to_owned()),
                goal: "릴리스 검증".to_owned(),
                steps: Some(vec![json!({"title": "헬스 체크", "instruction": "확인"})]),
                auto_plan: false,
            }
        );

        let plan_empty_steps = parse_tool_call(
            "plan_mission",
            &json!({"goal": "빈 단계 미션", "steps": []}),
        )
        .expect("plan with empty steps");
        assert_eq!(
            plan_empty_steps,
            HubBotAction::PlanMission {
                title: None,
                goal: "빈 단계 미션".to_owned(),
                steps: Some(vec![]),
                auto_plan: true,
            }
        );

        let plan_explicit_auto_with_steps = parse_tool_call(
            "plan_mission",
            &json!({
                "goal": "명시 단계 + 자동 계획",
                "steps": [{"title": "1단계"}],
                "auto_plan": true
            }),
        )
        .expect("explicit auto_plan with steps");
        assert_eq!(
            plan_explicit_auto_with_steps,
            HubBotAction::PlanMission {
                title: None,
                goal: "명시 단계 + 자동 계획".to_owned(),
                steps: Some(vec![json!({"title": "1단계"})]),
                auto_plan: true,
            }
        );

        let plan_explicit_false_empty_steps = parse_tool_call(
            "plan_mission",
            &json!({"goal": "명시 false", "steps": [], "auto_plan": false}),
        )
        .expect("explicit false auto_plan");
        assert_eq!(
            plan_explicit_false_empty_steps,
            HubBotAction::PlanMission {
                title: None,
                goal: "명시 false".to_owned(),
                steps: Some(vec![]),
                auto_plan: false,
            }
        );

        let launch =
            parse_tool_call("launch_mission", &json!({"mission_id": 9})).expect("launch_mission");
        assert_eq!(
            launch.action_kind(),
            hubbot_policy_core::ACTION_ROOM_OR_ROUTINE
        );

        let peers = peers();
        // LaunchMission is strictly DENIED in unattended routines (even with allow_safe_outreach=true)
        // and requires confirmation interactively when confirm_before_action=true.
        assert_eq!(
            evaluate_action(&launch, &peers, false, true, true, true),
            DECISION_DENY
        );
        assert_eq!(
            evaluate_action(&launch, &peers, true, false, false, true),
            DECISION_REQUIRE_CONFIRMATION
        );
        assert_eq!(
            evaluate_action(&launch, &peers, true, true, false, true),
            DECISION_ALLOW
        );

        // Read/draft mission tools are allowed under policy.
        for action in [&list, &diag, &plan_no_title] {
            assert_eq!(
                evaluate_action(action, &peers, false, true, true, true),
                DECISION_ALLOW,
                "{} must be allowed by policy",
                action.tool_name()
            );
        }
    }

    #[tokio::test]
    async fn executes_list_plan_and_launch_mission_against_broker() {
        let (client, server) =
            client_and_server(
                |request| match (request.method.as_str(), request.path.as_str()) {
                    ("GET", "/api/hubbot/missions") => (
                        200,
                        json!({
                            "ok": true,
                            "missions": [
                                {"id": 3, "title": "릴리스 점검", "status": "draft"}
                            ]
                        }),
                    ),
                    ("POST", "/api/hubbot/missions") => {
                        let body: Value = serde_json::from_str(&request.body).expect("json body");
                        assert!(
                            body.get("title").is_none(),
                            "title must be omitted when None so broker clips goal: {body}"
                        );
                        assert_eq!(body["goal"], json!("전체 봇 헬스 체크"));
                        assert_eq!(body["auto_plan"], json!(true));
                        (
                            201,
                            json!({
                                "ok": true,
                                "mission": {
                                    "id": 14,
                                    "title": "전체 봇 헬스 체크",
                                    "status": "draft",
                                    "steps": [{"index": 1, "title": "점검"}]
                                }
                            }),
                        )
                    }
                    ("POST", "/api/hubbot/missions/14/launch") => {
                        let body: Value = serde_json::from_str(&request.body).expect("launch body");
                        assert_eq!(body, json!({}));
                        (
                            200,
                            json!({
                                "ok": true,
                                "mission": {
                                    "id": 14,
                                    "title": "전체 봇 헬스 체크",
                                    "status": "running"
                                }
                            }),
                        )
                    }
                    _ => (404, json!({"ok": false})),
                },
            )
            .await;

        let ctx = BrokerContext {
            peers: peer_rows(),
            ..BrokerContext::default()
        };

        let listed =
            execute_broker_action(&HubBotAction::ListMissions, &client, &ctx, "human").await;
        assert!(listed.ok, "{}", listed.message);
        assert!(listed.message.contains("미션 1건"));
        assert!(listed.message.contains("#3"));

        let planned = execute_broker_action(
            &HubBotAction::PlanMission {
                title: None,
                goal: "전체 봇 헬스 체크".to_owned(),
                steps: None,
                auto_plan: true,
            },
            &client,
            &ctx,
            "human",
        )
        .await;
        assert!(planned.ok, "{}", planned.message);
        assert!(planned.message.contains("#14"));
        assert!(planned.message.contains("1단계"));

        let launched = execute_broker_action(
            &HubBotAction::LaunchMission { mission_id: 14 },
            &client,
            &ctx,
            "human",
        )
        .await;
        assert!(launched.ok, "{}", launched.message);
        assert!(launched.message.contains("미션 #14"));
        assert_eq!(server.requests().len(), 3);
    }

    #[tokio::test]
    async fn executes_cancel_mission_success_against_broker() {
        let (client, server) =
            client_and_server(
                |request| match (request.method.as_str(), request.path.as_str()) {
                    ("POST", "/api/hubbot/missions/8/cancel") => {
                        let body: Value = serde_json::from_str(&request.body).expect("cancel body");
                        assert_eq!(body, json!({}));
                        (
                            200,
                            json!({
                                "ok": true,
                                "mission": {"id": 8, "title": "배포 검증", "status": "cancelled"}
                            }),
                        )
                    }
                    _ => (404, json!({"ok": false, "error": "not_found"})),
                },
            )
            .await;
        let ctx = context();

        let result = execute_broker_action(
            &HubBotAction::CancelMission { mission_id: 8 },
            &client,
            &ctx,
            "human",
        )
        .await;

        assert!(result.ok, "{}", result.message);
        assert!(result.message.contains("미션 #8"), "{}", result.message);
        assert!(result.message.contains("배포 검증"), "{}", result.message);
        assert_eq!(result.data["mission"]["status"], json!("cancelled"));
        assert_eq!(server.requests().len(), 1);
    }

    #[tokio::test]
    async fn cancel_mission_http_500_is_execution_failure() {
        let (client, server) =
            client_and_server(
                |request| match (request.method.as_str(), request.path.as_str()) {
                    ("POST", "/api/hubbot/missions/8/cancel") => {
                        (500, json!({"ok": false, "error": "broker_failed"}))
                    }
                    _ => (404, json!({"ok": false, "error": "not_found"})),
                },
            )
            .await;
        let ctx = context();

        let result = execute_broker_action(
            &HubBotAction::CancelMission { mission_id: 8 },
            &client,
            &ctx,
            "human",
        )
        .await;

        assert!(!result.ok, "unexpected success: {}", result.message);
        assert!(
            result.message.contains("미션 취소 실행 실패"),
            "{}",
            result.message
        );
        assert!(result.message.contains("500"), "{}", result.message);
        assert_eq!(server.requests().len(), 1);
    }

    #[test]
    fn cancel_mission_is_denied_for_unattended_routines() {
        let cancel = HubBotAction::CancelMission { mission_id: 8 };
        assert_eq!(
            evaluate_unattended(&cancel, &peers(), true),
            DECISION_DENY,
            "cancel_mission must remain denied in unattended routines"
        );
    }

    #[tokio::test]
    async fn plan_mission_transmits_exact_depends_on_and_auto_plan_false() {
        let steps = vec![
            json!({"title": "준비", "instruction": "준비한다"}),
            json!({"title": "실행", "instruction": "실행한다"}),
            json!({"title": "결합", "instruction": "결과를 합친다", "depends_on": [1, 2]}),
        ];
        let expected_steps = Value::Array(steps.clone());
        let (client, server) = client_and_server(move |request| {
            match (request.method.as_str(), request.path.as_str()) {
                ("POST", "/api/hubbot/missions") => {
                    let body: Value = serde_json::from_str(&request.body).expect("plan body");
                    assert_eq!(body["goal"], json!("3단계 배포"));
                    assert_eq!(body["steps"], expected_steps);
                    assert_eq!(body["steps"][2]["depends_on"], json!([1, 2]));
                    assert_eq!(body["auto_plan"], json!(false));
                    (
                        201,
                        json!({
                            "ok": true,
                            "mission": {
                                "id": 21,
                                "title": "3단계 배포",
                                "status": "draft",
                                "steps": [1, 2, 3]
                            }
                        }),
                    )
                }
                _ => (404, json!({"ok": false, "error": "not_found"})),
            }
        })
        .await;
        let ctx = context();

        let result = execute_broker_action(
            &HubBotAction::PlanMission {
                title: Some("3단계 배포".to_owned()),
                goal: "3단계 배포".to_owned(),
                steps: Some(steps),
                auto_plan: false,
            },
            &client,
            &ctx,
            "human",
        )
        .await;

        assert!(result.ok, "{}", result.message);
        assert!(result.message.contains("#21"), "{}", result.message);
        assert_eq!(server.requests().len(), 1);
    }

    #[tokio::test]
    async fn executes_diagnose_stuck_task_classifies_causes_and_caps_at_five() {
        let (client, _server) = client_and_server(|request| {
            if request.method == "GET" && request.path.starts_with("/api/tasks") {
                (
                    200,
                    json!({
                        "tasks": [
                            {"id": 1, "title": "오프라인 담당 업무", "status": "in_progress", "assignees": ["bot-off"]},
                            {"id": 2, "title": "승인 대기 업무", "status": "in_progress", "assignees": ["bot-idle"]},
                            {"id": 3, "title": "응답 없는 업무", "status": "in_progress", "assignees": ["bot-idle"]},
                            {"id": 4, "title": "미배정 업무", "status": "queued", "assignees": []},
                            {"id": 5, "title": "정상 작업 업무", "status": "in_progress", "assignees": ["bot-work"]},
                            {"id": 6, "title": "초과 6번째 업무", "status": "queued", "assignees": []},
                            {"id": 7, "title": "완료 업무", "status": "done", "assignees": ["bot-off"]}
                        ],
                        "counts": {},
                        "auto_task_enabled": true
                    }),
                )
            } else if request.method == "GET" && request.path.starts_with("/api/rooms/task%3A") {
                (
                    200,
                    json!({
                        "messages": [
                            {
                                "id": 100,
                                "room_id": "task:3",
                                "from_id": "hubbot",
                                "text": "진행 상황 알려주세요",
                                "sent_at": "2026-01-01T00:00:00Z"
                            }
                        ],
                        "has_more": false
                    }),
                )
            } else {
                (404, json!({"ok": false}))
            }
        })
        .await;

        let ctx = BrokerContext {
            peers: vec![
                json!({"id": "bot-off", "display_name": "오프봇", "kind": "openbot", "role": "bot", "status": "offline", "activity": "idle"}),
                json!({"id": "bot-idle", "display_name": "아이들봇", "kind": "openbot", "role": "bot", "status": "online", "activity": "idle"}),
                json!({"id": "bot-work", "display_name": "워킹봇", "kind": "openbot", "role": "bot", "status": "online", "activity": "working"}),
            ],
            pending_approvals: vec![json!({
                "id": 99,
                "title": "배포 승인",
                "source_room_id": "task:2",
                "status": "pending"
            })],
            ..BrokerContext::default()
        };

        let result = execute_broker_action(
            &HubBotAction::DiagnoseStuckTask {
                task_id: None,
                bot_id: None,
                query: None,
            },
            &client,
            &ctx,
            "human",
        )
        .await;
        assert!(result.ok, "{}", result.message);
        let diagnoses = result.data["diagnoses"]
            .as_array()
            .expect("diagnoses array");
        // Capped at top 5 open tasks (task #6 capped out, task #7 done excluded).
        assert_eq!(diagnoses.len(), 5);
        assert_eq!(diagnoses[0]["primary_cause"], json!("assignee_offline"));
        assert_eq!(diagnoses[1]["primary_cause"], json!("pending_approval"));
        assert_eq!(diagnoses[2]["primary_cause"], json!("no_recent_reply"));
        assert_eq!(diagnoses[3]["primary_cause"], json!("unassigned"));
        assert_eq!(diagnoses[4]["primary_cause"], json!("active_working"));
    }

    #[tokio::test]
    async fn diagnose_stuck_task_marks_online_idle_assignee_with_fresh_reply_on_track() {
        let fresh_reply_at = (Utc::now() - chrono::Duration::minutes(5)).to_rfc3339();
        let (client, _server) = client_and_server(move |request| {
            if request.method == "GET" && request.path.starts_with("/api/tasks") {
                (
                    200,
                    json!({
                        "tasks": [
                            {"id": 8, "title": "정상 진행 업무", "status": "in_progress", "assignees": ["bot-fresh"]}
                        ],
                        "counts": {},
                        "auto_task_enabled": true
                    }),
                )
            } else if request.method == "GET" && request.path.starts_with("/api/rooms/task%3A8") {
                (
                    200,
                    json!({
                        "messages": [
                            {
                                "id": 801,
                                "room_id": "task:8",
                                "from_id": "bot-fresh",
                                "text": "방금 배포 로그를 확인했고 후속 작업 중입니다.",
                                "sent_at": fresh_reply_at,
                            }
                        ],
                        "has_more": false
                    }),
                )
            } else {
                (404, json!({"ok": false}))
            }
        })
        .await;

        let ctx = BrokerContext {
            peers: vec![json!({
                "id": "bot-fresh",
                "display_name": "프레시봇",
                "kind": "openbot",
                "role": "bot",
                "status": "online",
                "activity": "idle"
            })],
            pending_approvals: vec![],
            ..BrokerContext::default()
        };
        let result = execute_broker_action(
            &HubBotAction::DiagnoseStuckTask {
                task_id: Some(8),
                bot_id: None,
                query: None,
            },
            &client,
            &ctx,
            "human",
        )
        .await;
        assert!(result.ok, "{}", result.message);
        assert_eq!(
            result.data["diagnoses"][0]["primary_cause"],
            json!("on_track")
        );
        assert_eq!(
            result.data["diagnoses"][0]["causes"],
            json!(["on_track"]),
            "fresh assignee activity must not be misclassified as no_recent_reply: {}",
            result.data
        );
    }

    #[test]
    fn tool_registry_covers_exactly_54_unique_tools_matching_definitions() {
        assert_eq!(
            TOOL_REGISTRY.len(),
            54,
            "TOOL_REGISTRY must cover exactly 54 tools"
        );
        let mut seen = StdHashSet::new();
        for spec in TOOL_REGISTRY {
            assert!(seen.insert(spec.name), "duplicate tool: {}", spec.name);
            assert!(
                spec.budget_weight > 0,
                "{} weight must be positive",
                spec.name
            );
        }
        let definitions = hubbot_tool_definitions();
        assert_eq!(
            definitions.len(),
            54,
            "tool definitions must expose 54 tools"
        );
        let def_names: StdHashSet<&str> = definitions.iter().map(|def| def.name.as_str()).collect();
        let registry_names: StdHashSet<&str> = TOOL_REGISTRY.iter().map(|spec| spec.name).collect();
        assert_eq!(
            def_names, registry_names,
            "registry and hubbot_tool_definitions drifted"
        );
    }

    #[test]
    fn tool_registry_action_kind_matches_parsed_action_for_all_51_tools() {
        for spec in TOOL_REGISTRY {
            let args = minimal_valid_tool_args(spec.name);
            let action = parse_tool_call(spec.name, &args)
                .unwrap_or_else(|err| panic!("{} must parse with minimal args: {err}", spec.name));
            assert_eq!(
                action.tool_name(),
                spec.name,
                "parse round-trip drifted for {}",
                spec.name
            );
            assert_eq!(
                action.action_kind(),
                spec.action_kind,
                "action_kind drifted for {}",
                spec.name
            );
        }
    }

    #[test]
    fn tool_registry_exact_policy_class_counts() {
        let count = |kind: u8| {
            TOOL_REGISTRY
                .iter()
                .filter(|s| s.action_kind == kind)
                .count()
        };
        assert_eq!(count(ACTION_READ), 29, "ACTION_READ must cover exactly 29");
        assert_eq!(count(ACTION_SAFE_OUTREACH), 3);
        assert_eq!(count(ACTION_TASK_MUTATION), 5);
        assert_eq!(count(ACTION_PEER_INFRA), 5);
        assert_eq!(count(ACTION_ROOM_OR_ROUTINE), 11);
        assert_eq!(count(ACTION_APPROVAL), 1);
        assert_eq!(
            count(hubbot_policy_core::ACTION_DESTRUCTIVE),
            0,
            "deletes must never be reclassified as ACTION_DESTRUCTIVE"
        );
        let inspections = TOOL_REGISTRY
            .iter()
            .filter(|spec| spec.is_read_only_inspection)
            .count();
        assert_eq!(inspections, 16, "exactly 16 read-only inspections");
    }

    #[test]
    fn tool_registry_routine_allowlists_are_exact() {
        let base: StdHashSet<&str> = routine_base_tool_names().into_iter().collect();
        let expected_base: StdHashSet<&str> = [
            "list_peers",
            "list_rooms",
            "read_room_messages",
            "search_messages",
            "fleet_health_audit",
            "list_tasks",
            "list_bot_schedules",
            "list_shared_states",
            "record_shared_state",
            "list_routines",
            "list_memories",
            "list_pending_approvals",
            "ops_self_audit",
            "list_missions",
            "diagnose_stuck_task",
            "create_decision_card",
        ]
        .into_iter()
        .collect();
        assert_eq!(
            base, expected_base,
            "routine base allowlist must be exact 16"
        );
        assert!(!base.contains("list_background_jobs"));
        assert!(!base.contains("list_host_capabilities"));

        let opt_in: StdHashSet<&str> = routine_outreach_opt_in_tool_names().into_iter().collect();
        let expected_opt_in: StdHashSet<&str> = [
            "ask_bot_status",
            "send_message_to_bot",
            "upsert_bot_schedule",
            "update_bot_schedule_status",
            "plan_mission",
        ]
        .into_iter()
        .collect();
        assert_eq!(
            opt_in, expected_opt_in,
            "routine outreach opt-in must be exact 5"
        );
        assert!(
            !routine_tool_allowed("broadcast_message", true),
            "broadcast_message is never routine-allowed"
        );
        assert!(routine_tool_allowed("list_tasks", false));
        assert!(!routine_tool_allowed("send_message_to_bot", false));
        assert!(routine_tool_allowed("send_message_to_bot", true));
    }

    #[test]
    fn action_summary_and_preview_localize_timestamps_only_with_context() {
        let peers = vec![PeerInfo {
            id: "openbot-mac-1".to_owned(),
            alias: Some("맥대표".to_owned()),
            kind: Some("agent".to_owned()),
            status: Some("online".to_owned()),
            ..PeerInfo::default()
        }];
        let ctx = BrokerContext {
            user_timezone: "Asia/Seoul".to_owned(),
            peers: vec![json!({
                "id": "openbot-mac-1",
                "alias": "맥대표",
                "kind": "agent",
                "status": "online"
            })],
            ..BrokerContext::default()
        };

        let iso = "2026-12-16T00:22:20Z".to_owned();
        let create_task = HubBotAction::CreateAndAssignTask {
            title: "오전 점검".to_owned(),
            bot_id: "openbot-mac-1".to_owned(),
            description: None,
            due_at: Some(iso.clone()),
        };
        assert!(
            action_summary_with_context(&create_task, &peers, None).contains(&iso),
            "context-less summary must keep raw ISO"
        );
        assert!(
            action_summary_with_context(&create_task, &peers, Some(&ctx))
                .contains("2026-12-16 09:22 KST"),
            "context-aware summary must localize to KST"
        );

        let update_task = HubBotAction::UpdateTask {
            task_id: 7,
            title: None,
            status: None,
            priority: None,
            due_at: Some(iso.clone()),
            assignees: None,
            latest_update: None,
        };
        let plain_update = action_preview_lines_with_context(&update_task, &peers, None).join("\n");
        let kst_update =
            action_preview_lines_with_context(&update_task, &peers, Some(&ctx)).join("\n");
        assert!(plain_update.contains(&iso));
        assert!(kst_update.contains("2026-12-16 09:22 KST"));

        let upsert_schedule = HubBotAction::UpsertBotSchedule {
            id: None,
            bot_id: "openbot-mac-1".to_owned(),
            theme: "배포".to_owned(),
            title: "오전 점검".to_owned(),
            why: "일정 확인".to_owned(),
            scheduled_at: iso.clone(),
            duration_min: Some(30),
            status: None,
            details: None,
            task_id: None,
            room_id: None,
            deferred_from: None,
            defer_reason: None,
        };
        let plain_sched =
            action_preview_lines_with_context(&upsert_schedule, &peers, None).join("\n");
        let kst_sched =
            action_preview_lines_with_context(&upsert_schedule, &peers, Some(&ctx)).join("\n");
        assert!(plain_sched.contains(&iso));
        assert!(kst_sched.contains("2026-12-16 09:22 KST"));

        let update_status = HubBotAction::UpdateBotScheduleStatus {
            id: 12,
            status: "deferred".to_owned(),
            scheduled_at: Some(iso.clone()),
            defer_reason: None,
            details: None,
            why: None,
        };
        let plain_status =
            action_preview_lines_with_context(&update_status, &peers, None).join("\n");
        let kst_status =
            action_preview_lines_with_context(&update_status, &peers, Some(&ctx)).join("\n");
        assert!(plain_status.contains(&iso));
        assert!(kst_status.contains("2026-12-16 09:22 KST"));

        let record_state = HubBotAction::RecordSharedState {
            topic: "릴리즈".to_owned(),
            summary: "일정 확정".to_owned(),
            status: Some("decided".to_owned()),
            next_action: None,
            needs_ceo_decision: None,
            bot_id: Some("openbot-mac-1".to_owned()),
            schedule_id: None,
            scheduled_at: Some(iso.clone()),
            duration_min: Some(60),
            theme: None,
            supersedes_id: None,
            task_id: None,
        };
        let plain_ss = action_preview_lines_with_context(&record_state, &peers, None).join("\n");
        let kst_ss =
            action_preview_lines_with_context(&record_state, &peers, Some(&ctx)).join("\n");
        assert!(plain_ss.contains(&iso));
        assert!(kst_ss.contains("2026-12-16 09:22 KST"));
    }

    #[test]
    fn shared_state_tools_parse_validate_policy_and_preflight() {
        let defs = hubbot_tool_definitions();
        let list_def = defs
            .iter()
            .find(|def| def.name == "list_shared_states")
            .expect("list_shared_states def");
        assert_eq!(list_def.parameters["required"], json!([]));
        let record_def = defs
            .iter()
            .find(|def| def.name == "record_shared_state")
            .expect("record_shared_state def");
        assert_eq!(
            record_def.parameters["required"],
            json!(["topic", "summary"])
        );

        let parsed_list = parse_tool_call(
            "list_shared_states",
            &json!({
                "active_only": false,
                "status": "DECIDED",
                "limit": 200
            }),
        )
        .expect("parse list_shared_states");
        assert_eq!(
            parsed_list,
            HubBotAction::ListSharedStates {
                active_only: Some(false),
                bot_id: None,
                status: Some("decided".to_owned()),
                topic: None,
                needs_ceo_decision: None,
                q: None,
                limit: Some(50),
            }
        );
        let clamped_low =
            parse_tool_call("list_shared_states", &json!({"limit": 0})).expect("clamp low limit");
        if let HubBotAction::ListSharedStates { limit, .. } = clamped_low {
            assert_eq!(limit, Some(1));
        } else {
            panic!("expected ListSharedStates");
        }

        let peers = peers();
        assert_eq!(
            evaluate_action(&parsed_list, &peers, false, false, false, false),
            DECISION_ALLOW
        );
        assert_eq!(
            evaluate_action(&parsed_list, &peers, true, false, false, false),
            DECISION_ALLOW
        );
        assert!(routine_tool_allowed("list_shared_states", false));
        assert!(routine_tool_allowed("record_shared_state", false));

        let bad_list_status = HubBotAction::ListSharedStates {
            active_only: None,
            bot_id: None,
            status: Some("invalid".to_owned()),
            topic: None,
            needs_ceo_decision: None,
            q: None,
            limit: None,
        };
        assert_eq!(
            evaluate_action(&bad_list_status, &peers, false, false, false, false),
            DECISION_DENY
        );

        let valid_record = parse_tool_call(
            "record_shared_state",
            &json!({
                "topic": "인프라 결정",
                "summary": "A1 단독 배포 확정",
                "next_action": "검증 실행",
                "needs_ceo_decision": false
            }),
        )
        .expect("parse record_shared_state");
        assert_eq!(valid_record.primary_target(), None);
        assert_eq!(
            evaluate_action(&valid_record, &peers, false, false, false, false),
            DECISION_ALLOW
        );
        assert_eq!(
            evaluate_action(&valid_record, &peers, true, false, false, false),
            DECISION_ALLOW
        );

        let invalid_cases = vec![
            json!({"topic": "a".repeat(121), "summary": "ok"}),
            json!({"topic": "ok", "summary": "b".repeat(601)}),
            json!({"topic": "ok", "summary": "ok", "next_action": "c".repeat(241)}),
            json!({"topic": "ok", "summary": "ok", "status": "bogus"}),
            json!({"topic": "ok", "summary": "ok", "scheduled_at": "not-a-timestamp"}),
            json!({"topic": "ok", "summary": "ok", "duration_min": 10}),
            json!({"topic": "ok", "summary": "ok", "duration_min": 1441}),
            json!({"topic": "ok", "summary": "ok", "schedule_id": 0}),
            json!({"topic": "ok", "summary": "ok", "supersedes_id": -1}),
            json!({"topic": "ok", "summary": "ok", "task_id": 0}),
        ];
        for case in invalid_cases {
            let action = parse_tool_call("record_shared_state", &case).expect("parses shape");
            assert_eq!(
                evaluate_action(&action, &peers, false, false, false, false),
                DECISION_DENY,
                "expected deny for {case}"
            );
        }

        let ctx = context();
        let sched_missing_bot = parse_tool_call(
            "record_shared_state",
            &json!({
                "topic": "배포",
                "summary": "일정 연동",
                "scheduled_at": "2026-12-16T10:00:00+09:00"
            }),
        )
        .expect("parse missing bot");
        assert!(action_preflight_error(&sched_missing_bot, &ctx, "human").is_some());

        for bad_target in ["host-1", "human", "hubbot", "unknown-bot"] {
            let sched_bad_bot = parse_tool_call(
                "record_shared_state",
                &json!({
                    "topic": "배포",
                    "summary": "일정 연동",
                    "bot_id": bad_target,
                    "scheduled_at": "2026-12-16T10:00:00+09:00"
                }),
            )
            .expect("parse bad target bot");
            assert!(
                action_preflight_error(&sched_bad_bot, &ctx, "human").is_some(),
                "expected preflight refusal for {bad_target}"
            );
        }

        let sched_valid_bot = parse_tool_call(
            "record_shared_state",
            &json!({
                "topic": "배포",
                "summary": "일정 연동",
                "bot_id": "헌터",
                "scheduled_at": "2026-12-16T10:00:00+09:00"
            }),
        )
        .expect("parse valid display_name bot");
        assert!(action_preflight_error(&sched_valid_bot, &ctx, "human").is_none());

        let sched_existing_id = parse_tool_call(
            "record_shared_state",
            &json!({
                "topic": "배포",
                "summary": "기존 일정 연동",
                "schedule_id": 5,
                "scheduled_at": "2026-12-16T10:00:00+09:00"
            }),
        )
        .expect("parse existing schedule_id");
        assert!(action_preflight_error(&sched_existing_id, &ctx, "human").is_none());
    }

    #[tokio::test]
    async fn executes_list_and_record_shared_states_with_default_status_and_bot_resolution() {
        let (client, server) =
            client_and_server(
                |request| match (request.method.as_str(), request.path.as_str()) {
                    ("GET", path) if path.starts_with("/api/shared-states") => (
                        200,
                        json!({
                            "states": [{"id": 1, "topic": "배포", "status": "decided"}],
                            "count": 1
                        }),
                    ),
                    ("POST", "/api/shared-states") => (
                        201,
                        json!({
                            "state": {"id": 2, "topic": "배포", "status": "decided"},
                            "superseded_count": 0
                        }),
                    ),
                    _ => (404, json!({"ok": false})),
                },
            )
            .await;
        let ctx = context();

        let list_res = execute_broker_action(
            &HubBotAction::ListSharedStates {
                active_only: None,
                bot_id: Some("헌터".to_owned()),
                status: Some("decided".to_owned()),
                topic: Some("배포".to_owned()),
                needs_ceo_decision: Some(true),
                q: Some("v0.9".to_owned()),
                limit: Some(120),
            },
            &client,
            &ctx,
            "human",
        )
        .await;
        assert!(list_res.ok, "{}", list_res.message);

        let record_default_status = execute_broker_action(
            &HubBotAction::RecordSharedState {
                topic: "배포".to_owned(),
                summary: "v0.9.42 확정".to_owned(),
                status: None,
                next_action: Some("모니터링".to_owned()),
                needs_ceo_decision: Some(false),
                bot_id: Some("헌터".to_owned()),
                schedule_id: None,
                scheduled_at: None,
                duration_min: None,
                theme: None,
                supersedes_id: None,
                task_id: None,
            },
            &client,
            &ctx,
            "human",
        )
        .await;
        assert!(
            record_default_status.ok,
            "{}",
            record_default_status.message
        );

        let blocked_host = execute_broker_action(
            &HubBotAction::RecordSharedState {
                topic: "배포".to_owned(),
                summary: "호스트 일정 차단".to_owned(),
                status: Some("in_progress".to_owned()),
                next_action: None,
                needs_ceo_decision: None,
                bot_id: Some("host-1".to_owned()),
                schedule_id: None,
                scheduled_at: Some("2026-12-16T10:00:00+09:00".to_owned()),
                duration_min: Some(30),
                theme: None,
                supersedes_id: None,
                task_id: None,
            },
            &client,
            &ctx,
            "human",
        )
        .await;
        assert!(!blocked_host.ok);

        let reqs = server.requests();
        assert_eq!(reqs.len(), 2, "blocked host must not issue HTTP");
        assert!(reqs[0].path.contains("active_only=1"), "{}", reqs[0].path);
        assert!(reqs[0].path.contains("bot_id=bot-1"), "{}", reqs[0].path);
        assert!(reqs[0].path.contains("status=decided"), "{}", reqs[0].path);
        assert!(
            reqs[0].path.contains("needs_ceo_decision=1"),
            "{}",
            reqs[0].path
        );
        assert!(reqs[0].path.contains("limit=50"), "{}", reqs[0].path);

        let post_body: Value = serde_json::from_str(&reqs[1].body).expect("post body");
        assert_eq!(post_body["status"], json!("decided"));
        assert_eq!(post_body["bot_id"], json!("bot-1"));
        assert_eq!(post_body["topic"], json!("배포"));
        assert_eq!(post_body["summary"], json!("v0.9.42 확정"));
        assert_eq!(post_body["next_action"], json!("모니터링"));
    }

    #[test]
    fn core_and_chat_tool_definitions_expose_exact_27_core_and_54_extended_surfaces() {
        let core_defs = hubbot_core_tool_definitions();
        assert_eq!(
            core_defs.len(),
            27,
            "hubbot_core_tool_definitions must expose exactly 27 Core tools"
        );
        let core_names: Vec<&str> = core_defs.iter().map(|def| def.name.as_str()).collect();
        let expected_registry_core_order: Vec<&str> = TOOL_REGISTRY
            .iter()
            .filter(|spec| spec.surface == ToolSurface::Core)
            .map(|spec| spec.name)
            .collect();
        assert_eq!(
            core_names, expected_registry_core_order,
            "hubbot_core_tool_definitions must follow TOOL_REGISTRY order"
        );

        let core_set: StdHashSet<&str> = core_names.iter().copied().collect();
        let expected_core_set: StdHashSet<&str> = [
            // Inspection/Read & Local Brain (15)
            "list_peers",
            "list_rooms",
            "read_room_messages",
            "search_messages",
            "list_tasks",
            "list_bot_schedules",
            "list_shared_states",
            "list_pending_approvals",
            "list_routines",
            "list_memories",
            "fleet_health_audit",
            "ops_self_audit",
            "diagnose_stuck_task",
            "read_spill",
            "todo_write",
            // Outreach/Approval (4)
            "ask_bot_status",
            "send_message_to_bot",
            "create_decision_card",
            "decide_approval",
            // Schedule/Ledger/Task/Memory mutations (8)
            "upsert_bot_schedule",
            "update_bot_schedule_status",
            "delete_bot_schedule",
            "record_shared_state",
            "create_and_assign_task",
            "update_task",
            "upsert_dossier",
            "save_shared_memory",
        ]
        .into_iter()
        .collect();
        assert_eq!(core_set, expected_core_set, "Core tool set must match spec");
        assert!(core_set.contains("todo_write"));

        let chat_default = hubbot_chat_tool_definitions(false);
        assert_eq!(chat_default.len(), 27);
        let chat_default_set: StdHashSet<&str> =
            chat_default.iter().map(|def| def.name.as_str()).collect();
        for excluded in [
            "plan_mission",
            "launch_mission",
            "register_host_agent",
            "add_host_cli_bot",
            "suppress_false_positive",
        ] {
            assert!(
                !chat_default_set.contains(excluded),
                "Extended-only tool `{excluded}` must be excluded when extended_tools=false"
            );
        }

        let chat_extended = hubbot_chat_tool_definitions(true);
        assert_eq!(chat_extended.len(), 54);
        let chat_extended_set: StdHashSet<&str> =
            chat_extended.iter().map(|def| def.name.as_str()).collect();
        for extended in [
            "plan_mission",
            "launch_mission",
            "register_host_agent",
            "add_host_cli_bot",
            "suppress_false_positive",
        ] {
            assert!(
                chat_extended_set.contains(extended),
                "Extended tool `{extended}` must be exposed when extended_tools=true"
            );
        }
    }
}
