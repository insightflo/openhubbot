use crate::config::HubBotConfig;
use crate::llm::TurnTrace;
use crate::redact::SecretRedactor;
use crate::request_thread::{RequestAnchor, RequestThread};
use crate::tools::HUBBOT_ROOM_ID;
use reqwest::{Method, RequestBuilder};
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::{Map, Value};
use std::collections::HashSet;
use std::sync::Arc;
use std::time::Duration;
use thiserror::Error;
use tokio_util::sync::CancellationToken;

/// Current wall-clock context reported by the broker for the signed-in user.
///
/// All fields are additive and default-empty so older broker payloads keep
/// deserializing; the engine falls back to UTC when `formatted` is missing.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct CurrentTimeContext {
    #[serde(default)]
    pub iso_utc: String,
    #[serde(default)]
    pub timezone: String,
    #[serde(default)]
    pub local_date: String,
    #[serde(default)]
    pub local_time: String,
    #[serde(default)]
    pub weekday: String,
    #[serde(default)]
    pub utc_offset: String,
    #[serde(default)]
    pub formatted: String,
}

/// One pending human approval card as returned by the broker context or
/// `/api/approvals`. Every field is additive and defaults cleanly so older
/// broker payloads keep deserializing without the newer structured-input
/// metadata.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct PendingApproval {
    pub id: i64,
    pub status: String,
    pub title: String,
    pub summary: String,
    pub requester_id: String,
    pub requester_alias: String,
    pub target_human_id: String,
    pub source_room_id: Option<String>,
    #[serde(default)]
    pub relay_room_id: Option<String>,
    pub options: Vec<String>,
    pub selected_option: Option<String>,
    pub multi_select: bool,
    pub allow_other: bool,
    pub requires_input: bool,
    pub options_omitted: bool,
    pub fields: Vec<Value>,
    pub answers: Option<Value>,
    /// Vault lease metadata for human-only lease approval cards. Preserved
    /// even under Tier 3 context compaction so HubBot can still recognize
    /// and refuse these cards instead of treating them as ordinary approvals.
    #[serde(default)]
    pub vault_lease: Option<serde_json::Value>,
    /// True when the broker marks this card as a restricted vault lease
    /// decision that only a human operator may make.
    #[serde(default)]
    pub vault_lease_restricted: bool,
}

/// Compatibility alias for the compact pending-approval summary shape.
pub type ApprovalSummary = PendingApproval;

fn is_false(value: &bool) -> bool {
    !*value
}

fn is_none_or_empty_vec<T>(value: &Option<Vec<T>>) -> bool {
    value.as_ref().is_none_or(Vec::is_empty)
}

/// Wire payload for creating a human approval / decision card.
///
/// Empty options, false flags, and absent fields are omitted so legacy
/// payloads stay byte-compatible with older brokers.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct CreateDecisionCardRequest {
    pub requester_id: String,
    pub target_human_id: String,
    pub title: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub summary: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub source_room_id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub task_id: Option<i64>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub options: Vec<String>,
    #[serde(skip_serializing_if = "is_false")]
    pub multi_select: bool,
    #[serde(skip_serializing_if = "is_false")]
    pub allow_other: bool,
    #[serde(skip_serializing_if = "is_none_or_empty_vec")]
    pub fields: Option<Vec<Value>>,
    /// Why it is asked again although the person answered it a short while ago.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub repeat_reason: Option<String>,
}

/// Wire payload for posting one human approval decision.
///
/// The legacy `decision`, `selected_option`, and `note`/`decision_note` fields
/// stay intact; structured multi-select and form-answer fields are omitted
/// when absent.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct DecideApprovalRequest {
    pub decision: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub selected_option: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub note: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub decision_note: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub decided_by: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub selected_options: Option<Vec<String>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub other_text: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub answers: Option<Map<String, Value>>,
}

const DEFAULT_BROKER_TIMEOUT: Duration = Duration::from_secs(10);
const ROUTINE_RUN_BROKER_TIMEOUT: Duration = Duration::from_secs(300);
/// Before the hub makes a card it may look, for up to 45 seconds, whether the
/// person answered that question already. Giving up earlier would leave a card
/// that HubBot knows nothing of: what it promises to run on approval is lost,
/// and HubBot asks the same thing again.
const DECISION_CARD_BROKER_TIMEOUT: Duration = Duration::from_secs(60);
/// Defect reports are strictly fail-quiet telemetry: even a slow or wedged
/// broker must never be allowed to hold (or delay) a user turn behind this
/// call, so it carries its own short request timeout.
const DEFECT_REPORT_BROKER_TIMEOUT: Duration = Duration::from_secs(3);

/// Typed context bundle exposed by the Bun broker for HubBot's internal use.
///
/// Resource rows intentionally remain JSON values: the Bun broker is the
/// authoritative schema owner and evolves those row shapes independently.
/// The top-level contract itself is fixed and typed. `user_timezone` and
/// `resolved_timezone` are lifted out of the broker's nested `config` object
/// at deserialization time so they survive without re-schemaing
/// [`HubBotConfig`].
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct BrokerContext {
    #[serde(default)]
    pub config: HubBotConfig,
    #[serde(default)]
    pub mode: String,
    #[serde(default)]
    pub peers: Vec<Value>,
    #[serde(default)]
    pub tasks: Vec<Value>,
    #[serde(default)]
    pub schedules: Vec<Value>,
    #[serde(default)]
    pub rooms: Vec<Value>,
    #[serde(default)]
    pub direct_rooms: Vec<Value>,
    #[serde(default)]
    pub shared_states: Vec<Value>,
    /// Recently completed timeline slots (absent on older brokers).
    #[serde(default)]
    pub recent_done_schedules: Vec<Value>,
    /// Today's completed/open ledger rows in the user's timezone
    /// (`Null` on older brokers).
    #[serde(default)]
    pub today_summary: Value,
    #[serde(default)]
    pub memories: Vec<Value>,
    #[serde(default)]
    pub skills: Vec<Value>,
    #[serde(default)]
    pub custom_skills: Vec<Value>,
    /// What the person no longer wants to be asked about (see `ask_rules`).
    pub ask_rules: Vec<Value>,
    /// Deploys of the last day that went under the owner's setting (see `verified_deploy`).
    pub verified_deploys: Vec<Value>,
    /// The goals of each department with their numbers, one line each (see `company`).
    pub company: Vec<String>,
    #[serde(default)]
    pub routines: Vec<Value>,
    #[serde(default)]
    pub briefing: Value,
    #[serde(default)]
    pub recent_messages: Vec<Value>,
    /// Sanitized, labelled recent activity from other rooms (last 2h), fed as
    /// read-only reference data only in `direct:hubbot` (non-voice) and routines.
    #[serde(default)]
    pub recent_cross_room_activity: Vec<Value>,
    #[serde(default)]
    pub pending_approvals: Vec<Value>,
    #[serde(default)]
    pub hub_settings: Value,
    #[serde(default)]
    pub dossiers: Vec<Value>,
    #[serde(default)]
    pub current_time: Option<CurrentTimeContext>,
    #[serde(default)]
    pub user_timezone: String,
    #[serde(default)]
    pub resolved_timezone: String,
    #[serde(default)]
    pub hub_version: Option<String>,
    #[serde(default)]
    pub hub_capabilities: Option<Value>,
    /// Broker-computed 5-step setup state (absent on older brokers).
    #[serde(default)]
    pub onboarding_status: Option<Value>,
    /// Trusted room id of the active turn/job (e.g. `task:187`, `grp:alpha`,
    /// or `direct:hubbot`). Populated by the engine on every execution path
    /// (foreground chat, confirmed execution, routine, background) and used
    /// as durable `source_room_id` provenance on HubBot outbound messages
    /// and decision cards (Issue #239).
    #[serde(default)]
    pub turn_room_id: Option<String>,
    /// Set for work a bot started on its own, with no person waiting for it.
    /// Its messages to bots must not name the operations room as their origin,
    /// or the reply would be delivered there as the answer to a request.
    #[serde(skip)]
    pub unrequested: bool,
    /// This turn or job works on a person's own request.
    #[serde(skip)]
    pub person_waits: bool,
    /// The earlier HubBot message this job goes on from: a bot answered it, or
    /// did not. Its questions are for a person when that message was.
    #[serde(skip)]
    pub on_behalf_of: Option<i64>,
    /// The human request behind this turn, read back from the room.
    #[serde(skip)]
    pub request_thread: Option<RequestThread>,
}

/// One persisted, HubBot-authored living-manual field note.
///
/// Field notes are additive to the shipped baseline manual: they are stored
/// per canonical topic slug and guarded by optimistic concurrency
/// (`revision_ms`).
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct ManualFieldNote {
    #[serde(default)]
    pub id: Value,
    #[serde(default)]
    pub topic: String,
    #[serde(default)]
    pub note: String,
    #[serde(default)]
    pub evidence: String,
    #[serde(default)]
    pub hub_version: String,
    #[serde(default)]
    pub revision_ms: i64,
    /// Numeric millisecond timestamps mirroring the broker's
    /// `hubbot_manual_notes` row shape (`INTEGER NOT NULL`).
    #[serde(default)]
    pub created_at: i64,
    #[serde(default)]
    pub updated_at: i64,
}

/// Live fetch result for one topic: broker hub version plus optional note.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct ManualNoteFetchResult {
    pub hub_version: String,
    pub note: Option<ManualFieldNote>,
}

/// Outcome of one manual-note write/delete call.
///
/// `Conflict` and `Rejected` are expected model-retry outcomes rather than
/// broker errors, so they map to `Ok(...)` and never trigger defect telemetry.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ManualNoteWriteOutcome {
    Ok(ManualFieldNote),
    Conflict(Option<ManualFieldNote>),
    Rejected(String),
    Deactivated,
}

/// Known broker-side web-fetch rejection codes. Every one of these is an
/// expected, model-retry outcome (never a public GitHub defect issue), so the
/// client maps them to [`WebFetchOutcome::Rejected`] instead of
/// [`BrokerError`].
pub const WEB_FETCH_ERROR_CODES: [&str; 11] = [
    "invalid_url",
    "private_address_blocked",
    "url_contains_secret_or_pii",
    "unsupported_content_type",
    "unsupported_content_encoding",
    "empty_content",
    "response_too_large",
    "too_many_redirects",
    "upstream_http_error",
    "upstream_timeout",
    "upstream_fetch_failed",
];

/// One successful `POST /api/hubbot/internal/web-fetch` payload.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct WebFetchResult {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub url: String,
    #[serde(default)]
    pub final_url: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub content: String,
    #[serde(default)]
    pub provider: String,
    #[serde(default)]
    pub content_type: String,
    #[serde(default)]
    pub offset: usize,
    #[serde(default)]
    pub total_chars: usize,
    #[serde(default)]
    pub has_more: bool,
    #[serde(default)]
    pub next_offset: usize,
}

/// Result of one broker web fetch: either page content or a known,
/// non-defect rejection (blocked URL, unsupported type, upstream failure).
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum WebFetchOutcome {
    Ok(WebFetchResult),
    Rejected { code: String, message: String },
}

/// Known broker-side isolated web-observe rejection codes. Every one of these
/// is an expected policy/feature/runtime outcome (never a public GitHub defect
/// issue), so the client maps them to [`WebObserveOutcome::Rejected`] instead
/// of [`BrokerError`].
pub const WEB_OBSERVE_ERROR_CODES: [&str; 11] = [
    "web_browser_disabled",
    "invalid_url",
    "private_address_blocked",
    "origin_not_allowed",
    "url_contains_secret_or_pii",
    "mode_not_allowed",
    "worker_timeout",
    "worker_unavailable",
    "worker_busy",
    "response_too_large",
    "cancelled",
];

/// One sanitized hyperlink returned by `web_observe` (`mode = "extract_links"`).
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct WebObserveLink {
    #[serde(default)]
    pub text: String,
    #[serde(default)]
    pub href: String,
}

/// One successful `POST /api/hubbot/internal/web-observe` payload.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct WebObserveResult {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub job_id: String,
    #[serde(default)]
    pub owner_actor_id: String,
    #[serde(default)]
    pub url: String,
    #[serde(default)]
    pub final_url: String,
    #[serde(default)]
    pub mode: String,
    #[serde(default)]
    pub engine: String,
    #[serde(default)]
    pub observed_at: String,
    #[serde(default)]
    pub session_id: String,
    #[serde(default)]
    pub untrusted_fence: String,
    #[serde(default)]
    pub boundary_note: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub content: String,
    #[serde(default)]
    pub links: Vec<WebObserveLink>,
    #[serde(default)]
    pub screenshot_base64: String,
    #[serde(default)]
    pub screenshot_bytes: usize,
    #[serde(default)]
    pub total_chars: usize,
    #[serde(default)]
    pub truncated: bool,
}

/// Result of one broker isolated web observation: either bounded untrusted
/// observation data or a known, non-defect rejection.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum WebObserveOutcome {
    Ok(Box<WebObserveResult>),
    Rejected { code: String, message: String },
}

/// Known broker custom-skill client rejections (validation, critic screen,
/// duplicate slug, quota, or missing target). These are model-guidance
/// outcomes, never broker defects.
pub const CUSTOM_SKILL_REJECTION_CODES: [&str; 5] = [
    "critic_rejected",
    "duplicate_skill_slug",
    "custom_skill_limit",
    "invalid_custom_skill",
    "not_found",
];

/// Result of one custom-skill create/update request.
#[derive(Clone, Debug, PartialEq)]
pub enum CustomSkillWriteOutcome {
    Ok(Value),
    Rejected {
        status: u16,
        code: String,
        message: String,
    },
}

/// Typed view of one `custom_skills` row from the broker context or skill
/// list. `prompt_chars` / `prompt_truncated` are additive and default cleanly
/// for older brokers that only sent `prompt`.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct BrokerCustomSkill {
    #[serde(default)]
    pub id: Value,
    #[serde(default)]
    pub slug: String,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub category: String,
    #[serde(default)]
    pub enabled: Option<bool>,
    #[serde(default)]
    pub version: Option<i64>,
    #[serde(default)]
    pub prompt: String,
    #[serde(default)]
    pub prompt_chars: Option<usize>,
    #[serde(default)]
    pub prompt_truncated: Option<bool>,
}

#[derive(Deserialize)]
struct ManualNotesGetResponse {
    #[serde(default)]
    hub_version: String,
    #[serde(default)]
    notes: Vec<ManualFieldNote>,
}

#[derive(Deserialize)]
struct ManualNotePutResponse {
    note: ManualFieldNote,
}

#[derive(Deserialize)]
struct ManualNoteConflictResponse {
    #[serde(default)]
    existing: Option<ManualFieldNote>,
}

/// Deserialization shadow capturing the nested `config.user_timezone` /
/// `config.resolved_timezone` strings before the config object is typed.
#[derive(Default, Deserialize)]
#[serde(default)]
struct RawBrokerContext {
    config: Value,
    mode: String,
    peers: Vec<Value>,
    tasks: Vec<Value>,
    schedules: Vec<Value>,
    rooms: Vec<Value>,
    direct_rooms: Vec<Value>,
    shared_states: Vec<Value>,
    #[serde(default)]
    recent_done_schedules: Vec<Value>,
    today_summary: Value,
    memories: Vec<Value>,
    skills: Vec<Value>,
    #[serde(default)]
    custom_skills: Vec<Value>,
    #[serde(default)]
    ask_rules: Vec<Value>,
    #[serde(default)]
    verified_deploys: Vec<Value>,
    #[serde(default)]
    company: Vec<String>,
    routines: Vec<Value>,
    briefing: Value,
    recent_messages: Vec<Value>,
    recent_cross_room_activity: Vec<Value>,
    pending_approvals: Vec<Value>,
    hub_settings: Value,
    dossiers: Vec<Value>,
    current_time: Option<CurrentTimeContext>,
    user_timezone: String,
    resolved_timezone: String,
    hub_version: Option<String>,
    hub_capabilities: Option<Value>,
    onboarding_status: Option<Value>,
    turn_room_id: Option<String>,
}

fn config_timezone(config: &Value, key: &str) -> Option<String> {
    config
        .get(key)
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .map(str::to_owned)
}

impl<'de> Deserialize<'de> for BrokerContext {
    fn deserialize<D>(deserializer: D) -> Result<Self, D::Error>
    where
        D: serde::Deserializer<'de>,
    {
        let raw = RawBrokerContext::deserialize(deserializer)?;
        let config = serde_json::from_value::<HubBotConfig>(raw.config.clone())
            .map_err(serde::de::Error::custom)?;
        let user_timezone = if raw.user_timezone.trim().is_empty() {
            config_timezone(&raw.config, "user_timezone").unwrap_or_default()
        } else {
            raw.user_timezone
        };
        let resolved_timezone = if raw.resolved_timezone.trim().is_empty() {
            config_timezone(&raw.config, "resolved_timezone").unwrap_or_default()
        } else {
            raw.resolved_timezone
        };
        Ok(Self {
            config,
            mode: raw.mode,
            peers: raw.peers,
            tasks: raw.tasks,
            schedules: raw.schedules,
            rooms: raw.rooms,
            direct_rooms: raw.direct_rooms,
            shared_states: raw.shared_states,
            recent_done_schedules: raw.recent_done_schedules,
            today_summary: raw.today_summary,
            memories: raw.memories,
            skills: raw.skills,
            custom_skills: raw.custom_skills,
            ask_rules: raw.ask_rules,
            verified_deploys: raw.verified_deploys,
            company: raw.company,
            routines: raw.routines,
            briefing: raw.briefing,
            recent_messages: raw.recent_messages,
            recent_cross_room_activity: raw.recent_cross_room_activity,
            pending_approvals: raw.pending_approvals,
            hub_settings: raw.hub_settings,
            dossiers: raw.dossiers,
            current_time: raw.current_time,
            user_timezone,
            resolved_timezone,
            hub_version: raw.hub_version,
            hub_capabilities: raw.hub_capabilities,
            onboarding_status: raw.onboarding_status,
            turn_room_id: raw.turn_room_id,
            unrequested: false,
            person_waits: false,
            on_behalf_of: None,
            request_thread: None,
        })
    }
}

impl Default for BrokerContext {
    fn default() -> Self {
        Self {
            config: HubBotConfig::default(),
            mode: String::new(),
            peers: Vec::new(),
            tasks: Vec::new(),
            schedules: Vec::new(),
            rooms: Vec::new(),
            direct_rooms: Vec::new(),
            shared_states: Vec::new(),
            recent_done_schedules: Vec::new(),
            today_summary: Value::Null,
            memories: Vec::new(),
            skills: Vec::new(),
            custom_skills: Vec::new(),
            ask_rules: Vec::new(),
            verified_deploys: Vec::new(),
            company: Vec::new(),
            routines: Vec::new(),
            briefing: Value::Null,
            recent_messages: Vec::new(),
            recent_cross_room_activity: Vec::new(),
            pending_approvals: Vec::new(),
            hub_settings: Value::Null,
            dossiers: Vec::new(),
            current_time: None,
            user_timezone: String::new(),
            resolved_timezone: String::new(),
            hub_version: None,
            hub_capabilities: None,
            onboarding_status: None,
            turn_room_id: None,
            unrequested: false,
            person_waits: false,
            on_behalf_of: None,
            request_thread: None,
        }
    }
}

/// Which conversation a message to a bot came from, and whether somebody there
/// waits for the answer.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct OutreachOrigin<'a> {
    pub room: Option<&'a str>,
    pub person_waits: bool,
    pub on_behalf_of: Option<i64>,
}

impl OutreachOrigin<'_> {
    fn stamp(self, body: &mut Value) {
        let Some(room) = self.room.filter(|room| !room.trim().is_empty()) else {
            return;
        };
        body["source_room_id"] = Value::String(room.to_owned());
        if self.person_waits {
            body["person_waits"] = Value::Bool(true);
        } else if let Some(id) = self.on_behalf_of {
            body["on_behalf_of"] = Value::from(id);
        }
    }
}

impl BrokerContext {
    /// Origin room stamped on messages to bots (`source_room_id`).
    pub fn outreach_source_room(&self) -> Option<&str> {
        self.turn_room_id
            .as_deref()
            .filter(|room| !(self.unrequested && room.trim() == HUBBOT_ROOM_ID))
    }

    /// Provenance of a message this work sends to a bot.
    pub fn outreach_origin(&self) -> OutreachOrigin<'_> {
        OutreachOrigin {
            room: self.outreach_source_room(),
            person_waits: self.person_waits,
            on_behalf_of: self.on_behalf_of,
        }
    }

    /// Prompt block anchoring every date/time interpretation on the user's
    /// current local time. Prefers the broker's formatted current-time
    /// string; otherwise falls back to a clean UTC timestamp so no
    /// region-specific assumption is ever hardcoded.
    pub fn formatted_current_time_block(&self) -> String {
        if let Some(ct) = &self.current_time
            && !ct.formatted.trim().is_empty()
        {
            return format!(
                "[현재 기준 시각] {} — 모든 UTC 기록과 과거 메모의 '오늘/내일'은 반드시 이 사용자 기준 시각·날짜로 환산해 해석·보고하세요. 이미 KST 또는 현지 시간대로 표시된 시각에는 +9시간 등 시간대 변환을 다시 적용하지 마세요.",
                ct.formatted.trim()
            );
        }
        let utc_str = chrono::Utc::now().format("%Y-%m-%d (%a) %H:%M UTC (+00:00)");
        format!(
            "[현재 기준 시각] {utc_str} — 모든 기록과 상대 날짜('오늘/내일')는 이 기준 시각으로 환산해 해석·보고하세요."
        )
    }

    /// The most specific non-empty user timezone available: the broker's
    /// current-time timezone, the resolved config timezone, then the raw
    /// user-configured timezone. `None` when nothing is known.
    pub fn effective_user_timezone(&self) -> Option<String> {
        [
            self.current_time
                .as_ref()
                .map(|ct| ct.timezone.as_str())
                .unwrap_or_default(),
            self.resolved_timezone.as_str(),
            self.user_timezone.as_str(),
        ]
        .into_iter()
        .map(str::trim)
        .find(|timezone| !timezone.is_empty())
        .map(str::to_owned)
    }
}

/// Result of posting a HubBot-authored message through the broker.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct BrokerPostMessageResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub message_id: i64,
}

/// Optional notification/routing flags for `POST /api/hubbot/internal/post`.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct HubBotPostOptions {
    pub daily_briefing: bool,
    pub decision_needed: bool,
    pub notify: bool,
}

/// One pending item returned from `GET /api/hubbot/internal/briefing-items`.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct BriefingItem {
    pub id: i64,
    #[serde(default)]
    pub hub_id: String,
    #[serde(default)]
    pub bot_id: Option<String>,
    #[serde(default)]
    pub source_room_id: Option<String>,
    #[serde(default)]
    pub source_message_id: Option<i64>,
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub priority: i64,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub summary: String,
    #[serde(default)]
    pub dedup_key: String,
    #[serde(default)]
    pub created_at: i64,
    #[serde(default)]
    pub expires_at: Option<i64>,
}

/// Payload for `POST /api/hubbot/internal/briefing-items`.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct BriefingItemEnqueueInput {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub bot_id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub source_room_id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub source_message_id: Option<i64>,
    pub kind: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub priority: Option<i64>,
    pub title: String,
    pub summary: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub dedup_key: Option<String>,
}

/// Response for `GET /api/hubbot/internal/briefing-items`.
#[derive(Clone, Debug, Default, PartialEq, Eq, Deserialize)]
pub struct BriefingItemsListResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub items: Vec<BriefingItem>,
    #[serde(default)]
    pub overflow_count: i64,
    #[serde(default)]
    pub total_pending: i64,
}

/// Response for `POST /api/hubbot/internal/briefing-items/ack`.
#[derive(Clone, Debug, Default, PartialEq, Eq, Deserialize)]
pub struct BriefingAckResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub acked: i64,
}

/// Paginated room-message response shared by the broker's room APIs.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct BrokerRoomMessagesPage {
    #[serde(default)]
    pub messages: Vec<Value>,
    #[serde(default)]
    pub has_more: bool,
    #[serde(default)]
    pub next_before_id: Option<i64>,
    /// Forward-delta cursor returned when the request carried `since_id`.
    #[serde(default)]
    pub next_since_id: Option<i64>,
    /// Broker-wide latest message id at read time (delta/liveness hint).
    #[serde(default)]
    pub latest_id: Option<i64>,
}

/// Broker task list plus queue metadata.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct BrokerTaskList {
    #[serde(default)]
    pub tasks: Vec<Value>,
    #[serde(default)]
    pub counts: Value,
    #[serde(default)]
    pub auto_task_enabled: bool,
}

/// Typed query bundle for [`BrokerClient::search_ledger`], mirroring the
/// broker's `GET /api/ledger/search` contract.
///
/// All fields are optional; the broker client applies the client-side
/// defaults (`scope=all`, `compact=true`, `limit=20` clamped to 1..=100) and
/// normalizes `ids` exactly like the broker does.
#[derive(Clone, Copy, Debug, Default)]
pub struct LedgerSearchQuery<'a> {
    /// `all` | `schedules` | `tasks` | `shared_states` (defaults to `all`).
    pub scope: Option<&'a str>,
    /// Exact ledger ids (`46, 47, 48, 86`); deduplicated positive ids capped
    /// at 100 and serialized as the comma-separated `ids` query parameter.
    pub ids: Option<&'a [i64]>,
    /// Free-text keyword, sent as the `q` query parameter.
    pub query: Option<&'a str>,
    /// Assignee/owner bot id. Callers resolve display names and aliases to
    /// the canonical peer id before building the query.
    pub bot_id: Option<&'a str>,
    pub status: Option<&'a str>,
    pub theme: Option<&'a str>,
    pub active_only: Option<bool>,
    pub needs_ceo_decision: Option<bool>,
    /// Compact row rendering (defaults to `true`).
    pub compact: Option<bool>,
    /// Result cap, clamped to 1..=100 (defaults to 20).
    pub limit: Option<usize>,
}

/// Normalize exact ledger ids for the `ids` query parameter: keep positive
/// ids, deduplicate preserving first-seen order, cap at 100, and serialize as
/// `46,47,48,86`. Returns `None` when nothing survives normalization so the
/// parameter is omitted entirely.
pub(crate) fn ledger_ids_param(ids: &[i64]) -> Option<String> {
    let mut seen: HashSet<i64> = HashSet::new();
    let mut normalized: Vec<i64> = Vec::with_capacity(ids.len().min(100));
    for id in ids.iter().copied() {
        if id > 0 && seen.insert(id) {
            normalized.push(id);
        }
    }
    normalized.truncate(100);
    (!normalized.is_empty()).then(|| {
        normalized
            .iter()
            .map(|id| id.to_string())
            .collect::<Vec<_>>()
            .join(",")
    })
}

/// Response from `POST /api/hubbot/internal/routines/claim-due`.
///
/// Does not derive `Eq` because [`HubBotConfig`] contains `f64` fields.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct ClaimDueRoutinesResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub mode: String,
    #[serde(default)]
    pub routines: Vec<Value>,
    #[serde(default)]
    pub claim_tokens: std::collections::HashMap<String, String>,
    #[serde(default)]
    pub config: Option<HubBotConfig>,
}

/// Broker transport, HTTP-status, and JSON decoding failures.
///
/// All text stored in this error type has already passed through the client's
/// [`SecretRedactor`]. API keys and bearer tokens are never wrapped directly.
#[derive(Clone, Debug, PartialEq, Eq, Error)]
pub enum BrokerError {
    #[error("broker base URL is invalid: {0}")]
    InvalidBaseUrl(String),
    #[error("broker base URL must resolve to a loopback host")]
    NonLoopbackBaseUrl,
    #[error("broker request failed: {0}")]
    Transport(String),
    #[error("broker returned HTTP {status}: {body}")]
    Status { status: u16, body: String },
    #[error("broker response decode failed: {0}")]
    Decode(String),
    #[error("broker request body encode failed: {0}")]
    Encode(String),
}

/// Async typed client for the local Bun peers broker.
///
/// The client intentionally accepts only loopback base URLs because every
/// request carries the hub bearer token.
pub struct BrokerClient {
    http: reqwest::Client,
    base_url: String,
    token: String,
    redactor: Arc<SecretRedactor>,
    routine_run_timeout: Duration,
}

impl BrokerClient {
    /// Build a client with a default ten-second request timeout.
    pub fn new(base_url: impl AsRef<str>, token: impl Into<String>) -> Result<Self, BrokerError> {
        let token = token.into();
        let http = reqwest::Client::builder()
            .timeout(DEFAULT_BROKER_TIMEOUT)
            .build()
            .map_err(|error| BrokerError::Transport(error.to_string()))?;
        Self::with_client(base_url, token, http)
    }

    /// Build a client from a caller-configured `reqwest::Client`.
    pub fn with_client(
        base_url: impl AsRef<str>,
        token: impl Into<String>,
        http: reqwest::Client,
    ) -> Result<Self, BrokerError> {
        let token = token.into();
        let base_url = base_url.as_ref().trim().trim_end_matches('/').to_owned();
        validate_loopback_base_url(&base_url)?;
        let redactor = Arc::new(SecretRedactor::new([token.clone()]));
        Ok(Self {
            http,
            base_url,
            token,
            redactor,
            routine_run_timeout: ROUTINE_RUN_BROKER_TIMEOUT,
        })
    }

    #[cfg(test)]
    pub(crate) fn with_routine_run_timeout(mut self, timeout: Duration) -> Self {
        self.routine_run_timeout = timeout;
        self
    }

    /// The configured loopback broker base URL.
    pub fn base_url(&self) -> &str {
        &self.base_url
    }

    /// Fetch the full internal HubBot context bundle (public masked config).
    pub async fn fetch_context(&self) -> Result<BrokerContext, BrokerError> {
        self.send_json::<BrokerContext>(self.request(Method::GET, "/api/hubbot/internal/context"))
            .await
    }

    /// Fetch the authoritative unmasked runtime LLM config over the trusted
    /// HUB_TOKEN Bearer-only sidecar endpoint.
    ///
    /// Returns `Ok(None)` when talking to an older broker that returns `404`
    /// so callers can cleanly fall back to `fetch_context()`.
    pub async fn fetch_runtime_config(&self) -> Result<Option<HubBotConfig>, BrokerError> {
        #[derive(serde::Deserialize)]
        struct RuntimeConfigEnvelope {
            config: HubBotConfig,
        }

        let response = self
            .request(Method::GET, "/api/hubbot/internal/runtime-config")
            .send()
            .await
            .map_err(|error| BrokerError::Transport(self.redact(&error.to_string())))?;
        let status = response.status().as_u16();
        let bytes = response
            .bytes()
            .await
            .map_err(|error| BrokerError::Transport(self.redact(&error.to_string())))?;
        if status == 404 {
            return Ok(None);
        }
        if !(200..300).contains(&status) {
            return Err(BrokerError::Status {
                status,
                body: "runtime_config_request_failed".to_owned(),
            });
        }
        let decoded: RuntimeConfigEnvelope = serde_json::from_slice(&bytes)
            .map_err(|_| BrokerError::Decode("runtime_config_response_malformed".to_owned()))?;
        Ok(Some(decoded.config))
    }

    /// Fetch the live field note for one canonical manual topic.
    ///
    /// A `404` from an older broker is a clean "no note" result; transport,
    /// 5xx, and malformed response bodies surface as errors so callers can
    /// choose fail-quiet (read path) or fail-closed (write preflight).
    pub async fn get_manual_note(&self, topic: &str) -> Result<ManualNoteFetchResult, BrokerError> {
        let encoded = percent_encode_path_segment(topic);
        let path = format!("/api/hubbot/internal/manual-notes?topic={encoded}");
        let response = self
            .request(Method::GET, &path)
            .timeout(Duration::from_secs(2))
            .send()
            .await
            .map_err(|error| BrokerError::Transport(self.redact(&error.to_string())))?;
        let status = response.status().as_u16();
        let bytes = response
            .bytes()
            .await
            .map_err(|error| BrokerError::Transport(self.redact(&error.to_string())))?;
        if status == 404 {
            return Ok(ManualNoteFetchResult {
                hub_version: String::new(),
                note: None,
            });
        }
        if !(200..300).contains(&status) {
            return Err(BrokerError::Status {
                status,
                body: "manual_note_request_failed".to_owned(),
            });
        }
        let decoded: ManualNotesGetResponse = serde_json::from_slice(&bytes)
            .map_err(|_| BrokerError::Decode("manual_note_response_malformed".to_owned()))?;
        // Exact (case-insensitive) topic match only: a different topic's
        // note must NEVER be returned as a fallback.
        let note = decoded
            .notes
            .into_iter()
            .find(|candidate| candidate.topic.eq_ignore_ascii_case(topic.trim()));
        Ok(ManualNoteFetchResult {
            hub_version: decoded.hub_version,
            note,
        })
    }

    /// Upsert one topic's field note with optional optimistic concurrency.
    ///
    /// Error strings never include the raw request/response note text.
    pub async fn put_manual_note(
        &self,
        topic: &str,
        note: &str,
        evidence: &str,
        expected_revision_ms: Option<i64>,
    ) -> Result<ManualNoteWriteOutcome, BrokerError> {
        let mut body = serde_json::Map::new();
        body.insert("topic".to_owned(), Value::String(topic.to_owned()));
        body.insert("note".to_owned(), Value::String(note.to_owned()));
        body.insert("evidence".to_owned(), Value::String(evidence.to_owned()));
        if let Some(expected_revision_ms) = expected_revision_ms {
            body.insert(
                "expected_revision_ms".to_owned(),
                Value::Number(serde_json::Number::from(expected_revision_ms)),
            );
        }
        let response = self
            .request(Method::PUT, "/api/hubbot/internal/manual-notes")
            .json(&Value::Object(body))
            .send()
            .await
            .map_err(|error| BrokerError::Transport(self.redact(&error.to_string())))?;
        let status = response.status().as_u16();
        let bytes = response
            .bytes()
            .await
            .map_err(|error| BrokerError::Transport(self.redact(&error.to_string())))?;
        match status {
            200 => {
                let decoded: ManualNotePutResponse =
                    serde_json::from_slice(&bytes).map_err(|_| {
                        BrokerError::Decode("manual_note_response_malformed".to_owned())
                    })?;
                Ok(ManualNoteWriteOutcome::Ok(decoded.note))
            }
            409 => {
                let existing = serde_json::from_slice::<ManualNoteConflictResponse>(&bytes)
                    .ok()
                    .and_then(|response| response.existing);
                Ok(ManualNoteWriteOutcome::Conflict(existing))
            }
            422 => Ok(ManualNoteWriteOutcome::Rejected(
                "note_contains_secret_or_pii".to_owned(),
            )),
            400 => Err(BrokerError::Status {
                status,
                body: "manual_note_invalid_request".to_owned(),
            }),
            _ => Err(BrokerError::Status {
                status,
                body: "manual_note_request_failed".to_owned(),
            }),
        }
    }

    /// Deactivate one topic's field note, guarded by its exact revision.
    pub async fn delete_manual_note(
        &self,
        topic: &str,
        expected_revision_ms: i64,
    ) -> Result<ManualNoteWriteOutcome, BrokerError> {
        let encoded = percent_encode_path_segment(topic);
        let path = format!(
            "/api/hubbot/internal/manual-notes?topic={encoded}&expected_revision_ms={expected_revision_ms}"
        );
        let response = self
            .request(Method::DELETE, &path)
            .send()
            .await
            .map_err(|error| BrokerError::Transport(self.redact(&error.to_string())))?;
        let status = response.status().as_u16();
        let bytes = response
            .bytes()
            .await
            .map_err(|error| BrokerError::Transport(self.redact(&error.to_string())))?;
        match status {
            200 => Ok(ManualNoteWriteOutcome::Deactivated),
            409 => {
                let existing = serde_json::from_slice::<ManualNoteConflictResponse>(&bytes)
                    .ok()
                    .and_then(|response| response.existing);
                Ok(ManualNoteWriteOutcome::Conflict(existing))
            }
            400 => Err(BrokerError::Status {
                status,
                body: "manual_note_invalid_request".to_owned(),
            }),
            _ => Err(BrokerError::Status {
                status,
                body: "manual_note_request_failed".to_owned(),
            }),
        }
    }

    /// Post a HubBot-authored user-facing message. When `trace` is supplied
    /// the serialized [`TurnTrace`] (span timeline, token/cached-token
    /// totals, call counts) rides along on the internal post payload so
    /// detached, background, and routine replies carry their execution trace.
    #[allow(clippy::too_many_arguments)]
    pub async fn post_hubbot_message(
        &self,
        text: &str,
        room_id: Option<&str>,
        to_id: Option<&str>,
        reply_to_id: Option<i64>,
        trace: Option<&TurnTrace>,
    ) -> Result<BrokerPostMessageResponse, BrokerError> {
        self.post_hubbot_message_with_options(
            text,
            room_id,
            to_id,
            reply_to_id,
            trace,
            HubBotPostOptions::default(),
        )
        .await
    }

    /// Post a HubBot-authored message with explicit briefing/decision flags.
    #[allow(clippy::too_many_arguments)]
    pub async fn post_hubbot_message_with_options(
        &self,
        text: &str,
        room_id: Option<&str>,
        to_id: Option<&str>,
        reply_to_id: Option<i64>,
        trace: Option<&TurnTrace>,
        options: HubBotPostOptions,
    ) -> Result<BrokerPostMessageResponse, BrokerError> {
        let mut body = serde_json::Map::new();
        body.insert("text".to_owned(), Value::String(text.to_owned()));
        if let Some(room_id) = room_id.filter(|value| !value.trim().is_empty()) {
            body.insert("room_id".to_owned(), Value::String(room_id.to_owned()));
        }
        if let Some(to_id) = to_id.filter(|value| !value.trim().is_empty()) {
            body.insert("to_id".to_owned(), Value::String(to_id.to_owned()));
        }
        if let Some(reply_to_id) = reply_to_id {
            body.insert(
                "reply_to_id".to_owned(),
                Value::Number(serde_json::Number::from(reply_to_id)),
            );
        }
        if let Some(trace) = trace {
            let trace_value = serde_json::to_value(trace)
                .map_err(|error| BrokerError::Encode(error.to_string()))?;
            body.insert("trace".to_owned(), trace_value);
        }
        if options.daily_briefing {
            body.insert("daily_briefing".to_owned(), Value::Bool(true));
        }
        if options.decision_needed {
            body.insert("decision_needed".to_owned(), Value::Bool(true));
        }
        if options.notify {
            body.insert("notify".to_owned(), Value::Bool(true));
        }
        self.send_json::<BrokerPostMessageResponse>(
            self.request(Method::POST, "/api/hubbot/internal/post")
                .json(&Value::Object(body)),
        )
        .await
    }

    /// Tell the hub which confirmation cards were answered (see `pending_cards`).
    pub async fn tell_confirm_cards(&self, cards: &[Value]) -> Result<Value, BrokerError> {
        self.post_serialized(
            "/api/hubbot/internal/confirm-cards",
            &serde_json::json!({ "cards": cards }),
        )
        .await
    }

    /// Enqueue one item into `hubbot_briefing_items`.
    pub async fn enqueue_briefing_item(
        &self,
        item: &BriefingItemEnqueueInput,
    ) -> Result<Value, BrokerError> {
        self.send_json(
            self.request(Method::POST, "/api/hubbot/internal/briefing-items")
                .json(item),
        )
        .await
    }

    /// List pending items for the daily briefing that is being written now
    /// (`prepare`: the broker first puts today's questions to the person in).
    pub async fn list_briefing_items(
        &self,
        limit: usize,
    ) -> Result<BriefingItemsListResponse, BrokerError> {
        let clamped = limit.clamp(1, 100);
        self.send_json(self.request(
            Method::GET,
            &format!("/api/hubbot/internal/briefing-items?limit={clamped}&prepare=1"),
        ))
        .await
    }

    /// Acknowledge pending briefing items ONLY after a post returned `message_id > 0`.
    pub async fn ack_briefing_items(
        &self,
        ids: &[i64],
        routine_run_id: Option<i64>,
        message_id: i64,
    ) -> Result<BriefingAckResponse, BrokerError> {
        if message_id <= 0 {
            return Err(BrokerError::Encode(
                "ack_briefing_items requires a positive posted message_id".to_owned(),
            ));
        }
        let mut body = serde_json::Map::new();
        body.insert("ids".to_owned(), serde_json::json!(ids));
        body.insert("message_id".to_owned(), serde_json::json!(message_id));
        if let Some(run_id) = routine_run_id.filter(|id| *id > 0) {
            body.insert("routine_run_id".to_owned(), serde_json::json!(run_id));
        }
        self.send_json(
            self.request(Method::POST, "/api/hubbot/internal/briefing-items/ack")
                .json(&Value::Object(body)),
        )
        .await
    }

    /// Report one HubBot runtime defect to the broker's internal defect
    /// intake (`POST /api/hubbot/internal/report-defect`). Defects are
    /// strictly internal telemetry (the broker turns them into automatic
    /// GitHub improvement issues); no user-facing chat copy is ever derived
    /// from this path.
    ///
    /// Fail-quiet by contract: call sites must ignore the returned error so
    /// an older broker that lacks the endpoint (HTTP 404), an unreachable
    /// broker, or a wedged response never breaks or delays a user turn. Only
    /// a success status maps to `Ok(())`; the response body is not parsed.
    pub async fn report_hubbot_defect(
        &self,
        source: &str,
        tool_name: &str,
        summary: &str,
        detail: &str,
    ) -> Result<(), String> {
        let body = serde_json::json!({
            "source": source,
            "tool_name": tool_name,
            "summary": summary,
            "detail": detail,
        });
        let response = self
            .request(Method::POST, "/api/hubbot/internal/report-defect")
            .timeout(DEFECT_REPORT_BROKER_TIMEOUT)
            .json(&body)
            .send()
            .await
            .map_err(|error| self.redact(&error.to_string()))?;
        let status = response.status();
        if status.is_success() {
            return Ok(());
        }
        let body_text = response
            .bytes()
            .await
            .map(|bytes| String::from_utf8_lossy(&bytes).into_owned())
            .unwrap_or_default();
        Err(format!(
            "report-defect rejected with HTTP {}: {}",
            status.as_u16(),
            self.redact(body_text.trim())
        ))
    }

    /// Fetch one external web page through the broker's internal web-fetch
    /// proxy (`POST /api/hubbot/internal/web-fetch`).
    ///
    /// Known broker rejection codes map to [`WebFetchOutcome::Rejected`] so
    /// expected URL/content rejections never become broker-defect telemetry.
    /// Error strings never echo the raw request URL.
    pub async fn web_fetch(
        &self,
        url: &str,
        max_chars: Option<usize>,
        offset: Option<usize>,
    ) -> Result<WebFetchOutcome, BrokerError> {
        let mut body = serde_json::Map::new();
        body.insert("url".to_owned(), Value::String(url.to_owned()));
        if let Some(max_chars) = max_chars {
            body.insert(
                "max_chars".to_owned(),
                Value::Number(serde_json::Number::from(max_chars)),
            );
        }
        if let Some(offset) = offset {
            body.insert(
                "offset".to_owned(),
                Value::Number(serde_json::Number::from(offset)),
            );
        }
        let response = self
            .request(Method::POST, "/api/hubbot/internal/web-fetch")
            .timeout(Duration::from_secs(20))
            .json(&Value::Object(body))
            .send()
            .await
            .map_err(|error| BrokerError::Transport(self.redact(&error.to_string())))?;
        let status = response.status().as_u16();
        let bytes = response
            .bytes()
            .await
            .map_err(|error| BrokerError::Transport(self.redact(&error.to_string())))?;
        let parsed = serde_json::from_slice::<Value>(&bytes).ok();
        if let Some(value) = parsed.as_ref() {
            let ok_false = value.get("ok").and_then(Value::as_bool) == Some(false);
            if ok_false && let Some(code) = value.get("error").and_then(Value::as_str) {
                if WEB_FETCH_ERROR_CODES.contains(&code) {
                    let message = value
                        .get("message")
                        .and_then(Value::as_str)
                        .unwrap_or_default();
                    return Ok(WebFetchOutcome::Rejected {
                        code: code.to_owned(),
                        message: sanitize_web_fetch_message(message, url, &self.redactor),
                    });
                }
                if !(200..300).contains(&status) {
                    return Err(BrokerError::Status {
                        status,
                        body: "web_fetch_rejected".to_owned(),
                    });
                }
                return Err(BrokerError::Decode(
                    "web_fetch_unknown_error_code".to_owned(),
                ));
            }
        }
        if !(200..300).contains(&status) {
            return Err(BrokerError::Status {
                status,
                body: "web_fetch_request_failed".to_owned(),
            });
        }
        let value =
            parsed.ok_or_else(|| BrokerError::Decode("web_fetch_response_malformed".to_owned()))?;
        let result: WebFetchResult = serde_json::from_value(value)
            .map_err(|_| BrokerError::Decode("web_fetch_response_malformed".to_owned()))?;
        Ok(WebFetchOutcome::Ok(result))
    }

    /// Observe one public web page through the broker's isolated web-observe
    /// adapter (`POST /api/hubbot/internal/web-observe`).
    ///
    /// Actively cancels the in-flight HTTP request when `cancellation` fires
    /// via `tokio::select!`, returning a non-defect [`WebObserveOutcome::Rejected`]
    /// with `code = "cancelled"` so cancelled turns abort worker work cleanly.
    pub async fn web_observe(
        &self,
        url: &str,
        mode: &str,
        max_chars: Option<usize>,
        timeout_ms: Option<u64>,
        cancellation: Option<&CancellationToken>,
    ) -> Result<WebObserveOutcome, BrokerError> {
        if cancellation.is_some_and(CancellationToken::is_cancelled) {
            return Ok(WebObserveOutcome::Rejected {
                code: "cancelled".to_owned(),
                message: "요청이 취소되어 웹 관측을 중단했습니다.".to_owned(),
            });
        }
        let mut body = serde_json::Map::new();
        body.insert("url".to_owned(), Value::String(url.to_owned()));
        body.insert("mode".to_owned(), Value::String(mode.to_owned()));
        if let Some(max_chars) = max_chars {
            body.insert(
                "max_chars".to_owned(),
                Value::Number(serde_json::Number::from(max_chars)),
            );
        }
        if let Some(timeout_ms) = timeout_ms {
            body.insert(
                "timeout_ms".to_owned(),
                Value::Number(serde_json::Number::from(timeout_ms)),
            );
        }

        let send_fut = self
            .request(Method::POST, "/api/hubbot/internal/web-observe")
            .timeout(Duration::from_secs(28))
            .json(&Value::Object(body))
            .send();

        let response = match cancellation {
            Some(token) => {
                tokio::select! {
                    biased;
                    _ = token.cancelled() => {
                        return Ok(WebObserveOutcome::Rejected {
                            code: "cancelled".to_owned(),
                            message: "요청이 취소되어 웹 관측을 중단했습니다.".to_owned(),
                        });
                    }
                    res = send_fut => res
                        .map_err(|error| {
                            BrokerError::Transport(sanitize_web_observe_message(
                                &error.to_string(),
                                url,
                                &self.redactor,
                            ))
                        })?,
                }
            }
            None => send_fut
                .await
                .map_err(|error| {
                    BrokerError::Transport(sanitize_web_observe_message(
                        &error.to_string(),
                        url,
                        &self.redactor,
                    ))
                })?,
        };

        let status = response.status().as_u16();
        let bytes = match cancellation {
            Some(token) => {
                tokio::select! {
                    biased;
                    _ = token.cancelled() => {
                        return Ok(WebObserveOutcome::Rejected {
                            code: "cancelled".to_owned(),
                            message: "요청이 취소되어 웹 관측을 중단했습니다.".to_owned(),
                        });
                    }
                    res = response.bytes() => res
                        .map_err(|error| {
                            BrokerError::Transport(sanitize_web_observe_message(
                                &error.to_string(),
                                url,
                                &self.redactor,
                            ))
                        })?,
                }
            }
            None => response
                .bytes()
                .await
                .map_err(|error| {
                    BrokerError::Transport(sanitize_web_observe_message(
                        &error.to_string(),
                        url,
                        &self.redactor,
                    ))
                })?,
        };

        let parsed = serde_json::from_slice::<Value>(&bytes).ok();
        if let Some(value) = parsed.as_ref() {
            let ok_false = value.get("ok").and_then(Value::as_bool) == Some(false);
            if ok_false && let Some(code) = value.get("error").and_then(Value::as_str) {
                if WEB_OBSERVE_ERROR_CODES.contains(&code) {
                    let message = value
                        .get("message")
                        .and_then(Value::as_str)
                        .unwrap_or_default();
                    return Ok(WebObserveOutcome::Rejected {
                        code: code.to_owned(),
                        message: sanitize_web_observe_message(message, url, &self.redactor),
                    });
                }
                if !(200..300).contains(&status) {
                    return Err(BrokerError::Status {
                        status,
                        body: "web_observe_rejected".to_owned(),
                    });
                }
                return Err(BrokerError::Decode(
                    "web_observe_unknown_error_code".to_owned(),
                ));
            }
        }
        if !(200..300).contains(&status) {
            return Err(BrokerError::Status {
                status,
                body: "web_observe_request_failed".to_owned(),
            });
        }
        let value = parsed
            .ok_or_else(|| BrokerError::Decode("web_observe_response_malformed".to_owned()))?;
        let result: WebObserveResult = serde_json::from_value(value)
            .map_err(|_| BrokerError::Decode("web_observe_response_malformed".to_owned()))?;
        Ok(WebObserveOutcome::Ok(Box::new(result)))
    }

    /// List chat rooms, optionally filtering by room kind and search text.
    pub async fn list_rooms(
        &self,
        kind: Option<&str>,
        q: Option<&str>,
    ) -> Result<Vec<Value>, BrokerError> {
        let mut query = Vec::new();
        if let Some(kind) = kind.filter(|value| !value.trim().is_empty()) {
            query.push(("kind", kind));
        }
        if let Some(q) = q.filter(|value| !value.trim().is_empty()) {
            query.push(("q", q));
        }
        #[derive(Deserialize)]
        struct RoomsEnvelope {
            #[serde(default)]
            rooms: Vec<Value>,
        }
        let envelope: RoomsEnvelope = self
            .send_json(self.request(Method::GET, "/api/rooms").query(&query))
            .await?;
        Ok(envelope.rooms)
    }

    /// Create or upsert a chat room. `input` follows the Bun broker's room
    /// creation JSON contract (`name`, `members`, optional `id`, `bot_relay`).
    pub async fn create_room(&self, input: impl Serialize) -> Result<Value, BrokerError> {
        self.post_serialized("/api/rooms", &input).await
    }

    /// Read one page of room messages.
    pub async fn read_room_messages(
        &self,
        room_id: &str,
        limit: Option<u32>,
        since_id: Option<i64>,
    ) -> Result<BrokerRoomMessagesPage, BrokerError> {
        let encoded = percent_encode_path_segment(room_id);
        let limit = limit.unwrap_or(40).clamp(1, 1000);
        let mut query = vec![("limit", limit.to_string())];
        if let Some(since_id) = since_id {
            query.push(("since_id", since_id.to_string()));
        }
        self.send_json::<BrokerRoomMessagesPage>(
            self.request(Method::GET, &format!("/api/rooms/{encoded}/messages"))
                .query(&query),
        )
        .await
    }

    /// Send a HubBot-authored message to any peer using the broker's general
    /// message endpoint. Unlike [`Self::post_hubbot_message`], this is for
    /// bot-to-bot work traffic rather than user-facing HubBot replies.
    ///
    /// `room_id` controls the message's destination room (kept `None` for
    /// outreach so it lands in `direct:<bot>`); `origin` is durable
    /// provenance for the conversation that initiated the outreach (Issue #239).
    pub async fn send_message(
        &self,
        to_id: &str,
        text: &str,
        room_id: Option<&str>,
        origin: OutreachOrigin<'_>,
    ) -> Result<Value, BrokerError> {
        let mut body = serde_json::json!({
            "from_id": "hubbot",
            "to_id": to_id,
            "text": text,
        });
        if let Some(room_id) = room_id.filter(|value| !value.trim().is_empty()) {
            body["room_id"] = Value::String(room_id.to_owned());
        }
        origin.stamp(&mut body);
        self.post_serialized("/api/messages", &body).await
    }

    /// [`Self::send_message`] carrying the files of `file_message_id`, a message
    /// the person who asked has in the origin room. The broker checks that.
    pub async fn send_message_with_files(
        &self,
        to_id: &str,
        text: &str,
        origin: OutreachOrigin<'_>,
        file_message_id: i64,
        requester_id: &str,
    ) -> Result<Value, BrokerError> {
        let mut body = serde_json::json!({
            "from_id": "hubbot",
            "to_id": to_id,
            "text": text,
            "file_message_id": file_message_id,
            "file_requester_id": requester_id,
        });
        origin.stamp(&mut body);
        self.post_serialized("/api/messages", &body).await
    }

    /// Put files that already sit in the hub into a room as HubBot.
    pub async fn share_files(&self, input: &Value) -> Result<Value, BrokerError> {
        self.post_serialized("/api/hubbot/internal/share-files", input)
            .await
    }

    /// Create a broker task from the broker's unified task/schedule JSON contract
    /// (`scheduled_at`, `duration_min`, and `theme` are optional schedule-link fields).
    pub async fn create_task(&self, input: impl Serialize) -> Result<Value, BrokerError> {
        self.post_serialized("/api/tasks", &input).await
    }

    /// Patch one broker task by numeric id.
    pub async fn update_task(
        &self,
        task_id: i64,
        patch: impl Serialize,
    ) -> Result<Value, BrokerError> {
        // Identify HubBot so the broker's completion guard never reads this
        // mutation as a human/CEO call.
        self.send_json(
            self.request(Method::PATCH, &format!("/api/tasks/{task_id}"))
                .header("X-Peer-Id", "hubbot")
                .json(&self.body_value(&patch)?),
        )
        .await
    }

    /// List tasks with optional limit, status, assignee, keyword (`q`), and
    /// exact-id (`ids`) filters.
    ///
    /// `ids` are deduplicated positive ids capped at 100 and serialized as the
    /// comma-separated `ids` query parameter (`ids=46,47,48,86`), matching the
    /// broker-side ledger contract.
    pub async fn list_tasks(
        &self,
        limit: Option<u32>,
        status: Option<&str>,
        assignee: Option<&str>,
        query: Option<&str>,
        ids: Option<&[i64]>,
    ) -> Result<BrokerTaskList, BrokerError> {
        let mut params = Vec::new();
        if let Some(limit) = limit {
            params.push(("limit", limit.to_string()));
        }
        if let Some(status) = status.filter(|value| !value.trim().is_empty()) {
            params.push(("status", status.to_owned()));
        }
        if let Some(assignee) = assignee.filter(|value| !value.trim().is_empty()) {
            params.push(("assignee", assignee.to_owned()));
        }
        if let Some(query) = query.map(str::trim).filter(|value| !value.is_empty()) {
            params.push(("q", query.to_owned()));
        }
        if let Some(ids) = ids.and_then(ledger_ids_param) {
            params.push(("ids", ids));
        }
        self.send_json::<BrokerTaskList>(self.request(Method::GET, "/api/tasks").query(&params))
            .await
    }

    /// List bot schedule rows using the broker's schedule query contract.
    ///
    /// `query` is passed through as URL query pairs (`from`, `to`, `bot_id`,
    /// `status`, `theme`, `q`, `limit`) so the broker remains the schema owner.
    pub async fn list_schedules(&self, query: &[(String, String)]) -> Result<Value, BrokerError> {
        self.send_json(self.request(Method::GET, "/api/schedules").query(query))
            .await
    }

    /// Create or upsert one bot schedule row.
    pub async fn upsert_schedule(&self, payload: &Value) -> Result<Value, BrokerError> {
        // Same identity as `update_task`: without it the broker's completion
        // guard reads a HubBot schedule write as a human/CEO call.
        self.send_json(
            self.request(Method::POST, "/api/schedules")
                .header("X-Peer-Id", "hubbot")
                .json(&self.body_value(payload)?),
        )
        .await
    }

    /// Patch one bot schedule row by numeric id.
    pub async fn update_schedule(&self, id: i64, payload: &Value) -> Result<Value, BrokerError> {
        self.send_json(
            self.request(Method::PATCH, &format!("/api/schedules/{id}"))
                .header("X-Peer-Id", "hubbot")
                .json(payload),
        )
        .await
    }

    /// Delete one bot schedule row by numeric id.
    pub async fn delete_schedule(&self, id: i64) -> Result<Value, BrokerError> {
        self.send_json(self.request(Method::DELETE, &format!("/api/schedules/{id}")))
            .await
    }

    /// List shared-state SSOT ledger entries using the broker's query contract.
    ///
    /// `query` is passed through as URL-encoded query pairs (`active_only`,
    /// `bot_id`, `status`, `topic`, `needs_ceo_decision`, `q`, `limit`).
    pub async fn list_shared_states(
        &self,
        query: &[(String, String)],
    ) -> Result<Value, BrokerError> {
        self.send_json(self.request(Method::GET, "/api/shared-states").query(query))
            .await
    }

    /// Record one shared-state SSOT ledger entry (`POST /api/shared-states`).
    pub async fn record_shared_state(&self, payload: &Value) -> Result<Value, BrokerError> {
        self.post_serialized("/api/shared-states", payload).await
    }

    /// Search the compact unified ledger (tasks + bot_schedules +
    /// shared_states) through `GET /api/ledger/search`.
    ///
    /// `scope` defaults to `all`, `compact` defaults to `true`, and `limit`
    /// defaults to 20 clamped to 1..=100. `ids` is normalized (positive,
    /// deduplicated, capped at 100) and serialized as `ids=46,47,48,86`.
    /// Returns the broker's raw JSON response so the broker stays the schema
    /// owner for row rendering.
    pub async fn search_ledger(&self, query: &LedgerSearchQuery<'_>) -> Result<Value, BrokerError> {
        let mut params: Vec<(&str, String)> = Vec::with_capacity(10);
        let scope = query
            .scope
            .map(str::trim)
            .filter(|value| !value.is_empty())
            .unwrap_or("all");
        params.push(("scope", scope.to_owned()));
        if let Some(ids) = query.ids.and_then(ledger_ids_param) {
            params.push(("ids", ids));
        }
        if let Some(keyword) = query.query.map(str::trim).filter(|value| !value.is_empty()) {
            params.push(("q", keyword.to_owned()));
        }
        if let Some(bot_id) = query
            .bot_id
            .map(str::trim)
            .filter(|value| !value.is_empty())
        {
            params.push(("bot_id", bot_id.to_owned()));
        }
        for (key, value) in [("status", query.status), ("theme", query.theme)] {
            if let Some(value) = value.map(str::trim).filter(|value| !value.is_empty()) {
                params.push((key, value.to_owned()));
            }
        }
        if let Some(active_only) = query.active_only {
            params.push(("active_only", active_only.to_string()));
        }
        if let Some(needs_ceo_decision) = query.needs_ceo_decision {
            params.push(("needs_ceo_decision", needs_ceo_decision.to_string()));
        }
        params.push(("compact", query.compact.unwrap_or(true).to_string()));
        params.push(("limit", query.limit.unwrap_or(20).clamp(1, 100).to_string()));
        self.send_json(
            self.request(Method::GET, "/api/ledger/search")
                .query(&params),
        )
        .await
    }

    /// Search the public web through the broker proxy
    /// (`POST /api/hubbot/search`). The broker owns the provider keys
    /// (Firecrawl by default, Tavily as secondary/fallback), so HubBot only
    /// forwards the query shape and never sees raw API keys. Optional fields
    /// are omitted from the JSON body when unset.
    pub async fn web_search(
        &self,
        query: &str,
        limit: Option<u32>,
        topic: Option<&str>,
        provider: Option<&str>,
    ) -> Result<Value, BrokerError> {
        let mut payload = serde_json::Map::new();
        payload.insert("query".to_owned(), Value::String(query.trim().to_owned()));
        if let Some(limit) = limit {
            payload.insert("limit".to_owned(), Value::from(limit));
        }
        for (key, value) in [("topic", topic), ("provider", provider)] {
            if let Some(value) = value.map(str::trim).filter(|value| !value.is_empty()) {
                payload.insert(key.to_owned(), Value::String(value.to_owned()));
            }
        }
        let payload = Value::Object(payload);
        self.send_json(
            self.request(Method::POST, "/api/hubbot/search")
                .json(&payload),
        )
        .await
    }

    /// Ask the broker to update/reconnect one peer installation.
    pub async fn update_peer(&self, peer_id: &str) -> Result<Value, BrokerError> {
        self.post_empty(&format!(
            "/api/peers/{}/update",
            percent_encode_path_segment(peer_id)
        ))
        .await
    }

    /// Ask the broker to interrupt a peer, optionally with operator-visible
    /// reason text.
    pub async fn interrupt_peer(
        &self,
        peer_id: &str,
        reason: Option<&str>,
    ) -> Result<Value, BrokerError> {
        let body = serde_json::json!({ "reason": reason.unwrap_or("") });
        self.send_json(
            self.request(
                Method::POST,
                &format!(
                    "/api/peers/{}/interrupt",
                    percent_encode_path_segment(peer_id)
                ),
            )
            .json(&body),
        )
        .await
    }

    /// Create a human approval card.
    pub async fn create_approval(&self, input: impl Serialize) -> Result<Value, BrokerError> {
        self.post_serialized("/api/approvals", &input).await
    }

    /// Create a structured human decision card from the typed request wire
    /// shape, omitting legacy empty/false/None fields.
    pub async fn create_decision_card(
        &self,
        request: &CreateDecisionCardRequest,
    ) -> Result<Value, BrokerError> {
        let body = self.body_value(request)?;
        self.send_json(
            self.request(Method::POST, "/api/approvals")
                .json(&body)
                .timeout(DECISION_CARD_BROKER_TIMEOUT),
        )
        .await
    }

    /// Record a structured approval decision from the typed wire payload.
    ///
    /// `decided_by` is the verified human operator id: the broker's
    /// `human_only` guard requires it in both the JSON body and the
    /// `X-Peer-Id` header, otherwise a human's own confirmation is rejected
    /// with HTTP 403.
    pub async fn decide_approval_request(
        &self,
        approval_id: i64,
        request: &DecideApprovalRequest,
    ) -> Result<Value, BrokerError> {
        let decided_by = request.decided_by.as_deref().unwrap_or_default();
        self.send_json(
            self.request(
                Method::POST,
                &format!("/api/approvals/{approval_id}/decide"),
            )
            .header("X-Peer-Id", decided_by)
            .json(request),
        )
        .await
    }

    /// Record an approval decision (`approve`/`reject`/`revise` as defined
    /// by the broker). `decided_by` is the verified human operator id: the
    /// broker's `human_only` guard requires it in both the JSON body and the
    /// `X-Peer-Id` header, otherwise a human's own confirmation is rejected
    /// with HTTP 403.
    #[allow(clippy::too_many_arguments)]
    pub async fn decide_approval(
        &self,
        approval_id: i64,
        decision: &str,
        note: Option<&str>,
        decided_by: &str,
        selected_option: Option<&str>,
    ) -> Result<Value, BrokerError> {
        let normalized_note = note
            .filter(|value| !value.trim().is_empty())
            .map(str::to_owned);
        let request = DecideApprovalRequest {
            decision: decision.to_owned(),
            note: normalized_note.clone(),
            decision_note: normalized_note,
            decided_by: Some(decided_by.to_owned()),
            selected_option: selected_option
                .filter(|value| !value.trim().is_empty())
                .map(str::to_owned),
            ..DecideApprovalRequest::default()
        };
        self.decide_approval_request(approval_id, &request).await
    }

    /// Search room messages through the broker's server-side FTS5 index.
    ///
    /// `room_id`, `from_id`, and `since_hours` narrow the search when the
    /// broker supports those filters; `limit` is clamped to 1..=40.
    pub async fn search_messages(
        &self,
        query: &str,
        room_id: Option<&str>,
        from_id: Option<&str>,
        since_hours: Option<u32>,
        limit: Option<u32>,
    ) -> Result<Vec<Value>, BrokerError> {
        #[derive(Deserialize)]
        struct SearchEnvelope {
            #[serde(default)]
            hits: Vec<Value>,
        }
        let limit = limit.unwrap_or(15).clamp(1, 40);
        let mut params: Vec<(&str, String)> = Vec::with_capacity(5);
        params.push(("q", query.to_owned()));
        if let Some(room_id) = room_id.map(str::trim).filter(|value| !value.is_empty()) {
            params.push(("room_id", room_id.to_owned()));
        }
        if let Some(from_id) = from_id.map(str::trim).filter(|value| !value.is_empty()) {
            params.push(("from_id", from_id.to_owned()));
        }
        if let Some(since_hours) = since_hours {
            params.push(("since_hours", since_hours.to_string()));
        }
        params.push(("limit", limit.to_string()));
        let envelope: SearchEnvelope = self
            .send_json(
                self.request(Method::GET, "/api/hubbot/rooms/search")
                    .query(&params),
            )
            .await?;
        Ok(envelope.hits)
    }

    /// Read the human request behind `anchor` back from its room. `None` when
    /// the room holds no recent request.
    pub async fn request_thread(
        &self,
        anchor: &RequestAnchor,
    ) -> Result<Option<RequestThread>, BrokerError> {
        #[derive(Deserialize)]
        struct Envelope {
            #[serde(default)]
            thread: Option<RequestThread>,
        }
        let envelope: Envelope = self
            .send_json(
                self.request(Method::GET, "/api/hubbot/internal/request-thread")
                    .query(&[
                        ("room_id", anchor.room_id.clone()),
                        ("before_id", anchor.before_id.unwrap_or(0).to_string()),
                    ]),
            )
            .await?;
        Ok(envelope.thread)
    }

    /// List the full peer roster as raw broker JSON rows.
    ///
    /// Rows intentionally stay JSON: `openbot-host` peers carry evolving
    /// `host_capabilities` / `desired_cli_bots` sub-objects that this client
    /// does not re-schema.
    pub async fn list_peers(&self) -> Result<Vec<Value>, BrokerError> {
        #[derive(Deserialize)]
        struct PeersEnvelope {
            #[serde(default)]
            peers: Vec<Value>,
        }
        let envelope: PeersEnvelope = self
            .send_json(self.request(Method::GET, "/api/peers"))
            .await?;
        Ok(envelope.peers)
    }

    /// Create a managed peer (HTTP 201). Used both for standalone peers and
    /// for registering a host sub-agent (`kind: "openbot"` with `host_id` +
    /// `agent_id`).
    pub async fn create_peer(&self, body: &Value) -> Result<Value, BrokerError> {
        self.post_serialized("/api/peers", body).await
    }

    /// Upsert one desired CLI bot on an OpenBot host (`POST
    /// /api/hosts/:hostId/cli-bots`). Works even while the host is offline:
    /// the broker queues the desired bot for the next connect.
    pub async fn upsert_host_cli_bot(
        &self,
        host_id: &str,
        body: &Value,
    ) -> Result<Value, BrokerError> {
        self.post_serialized(
            &format!(
                "/api/hosts/{}/cli-bots",
                percent_encode_path_segment(host_id)
            ),
            body,
        )
        .await
    }

    /// Soft-delete one peer (`DELETE /api/peers/:id`). `force` is required by
    /// the broker while the peer is online.
    pub async fn delete_peer(&self, peer_id: &str, force: bool) -> Result<Value, BrokerError> {
        let encoded = peer_path_segment(peer_id)?;
        let query = if force { "?force=1" } else { "" };
        self.send_json(self.request(Method::DELETE, &format!("/api/peers/{encoded}{query}")))
            .await
    }

    /// Patch one peer's metadata (`PATCH /api/peers/:id`).
    pub async fn patch_peer(&self, peer_id: &str, body: &Value) -> Result<Value, BrokerError> {
        let encoded = peer_path_segment(peer_id)?;
        self.send_json(
            self.request(Method::PATCH, &format!("/api/peers/{encoded}"))
                .json(body),
        )
        .await
    }

    /// Soft-deleted peers (`GET /api/peers/deleted`), newest first.
    pub async fn list_deleted_peers(&self) -> Result<Vec<Value>, BrokerError> {
        let body: Value = self
            .send_json(self.request(Method::GET, "/api/peers/deleted"))
            .await?;
        Ok(body["deleted_peers"]
            .as_array()
            .cloned()
            .unwrap_or_default())
    }

    /// Bounded, redacted snapshot of what one bot owns (hub token only).
    pub async fn get_peer_handoff_bundle(&self, peer_id: &str) -> Result<Value, BrokerError> {
        let encoded = peer_path_segment(peer_id)?;
        self.send_json(self.request(Method::GET, &format!("/api/peers/{encoded}/handoff-bundle")))
            .await
    }

    /// Atomically move one bot's open ownership to a successor.
    pub async fn handoff_peer(
        &self,
        from_peer_id: &str,
        body: &Value,
    ) -> Result<Value, BrokerError> {
        let encoded = peer_path_segment(from_peer_id)?;
        self.send_json(
            self.request(Method::POST, &format!("/api/peers/{encoded}/handoff"))
                .header("X-Peer-Id", "hubbot")
                .json(body),
        )
        .await
    }

    /// Patch one chat room (`name`, `members`, `bot_relay`).
    pub async fn update_room(&self, room_id: &str, body: &Value) -> Result<Value, BrokerError> {
        let encoded = percent_encode_path_segment(room_id);
        self.send_json(
            self.request(Method::PATCH, &format!("/api/rooms/{encoded}"))
                .json(body),
        )
        .await
    }

    /// Soft-delete one chat room (tombstone; existing messages are kept).
    pub async fn delete_room(&self, room_id: &str) -> Result<Value, BrokerError> {
        let encoded = percent_encode_path_segment(room_id);
        self.send_json(self.request(Method::DELETE, &format!("/api/rooms/{encoded}")))
            .await
    }

    /// Read the hidden task-room preference list (`hidden_room_ids`,
    /// `auto_hide_completed`).
    pub async fn get_hidden_task_rooms(&self) -> Result<Value, BrokerError> {
        self.send_json(self.request(Method::GET, "/api/rooms/hidden"))
            .await
    }

    /// Replace the hidden task-room preference list.
    pub async fn set_hidden_task_rooms(&self, body: &Value) -> Result<Value, BrokerError> {
        let body = self.body_value(body)?;
        self.send_json(self.request(Method::PUT, "/api/rooms/hidden").json(&body))
            .await
    }

    /// Hide every completed task room in one call.
    pub async fn hide_completed_task_rooms(&self) -> Result<Value, BrokerError> {
        self.post_empty("/api/rooms/hide-completed").await
    }

    /// Run the broker's read-only Mighty Ops self-audit.
    pub async fn self_audit(&self) -> Result<Value, BrokerError> {
        self.send_json(self.request(Method::GET, "/api/hubbot/internal/self-audit"))
            .await
    }

    /// Update hub operations settings such as auto task creation, automatic
    /// task-room splitting, and completed-room hiding.
    pub async fn update_hub_settings(&self, input: impl Serialize) -> Result<Value, BrokerError> {
        self.post_serialized("/api/hubbot/internal/settings", &input)
            .await
    }

    /// List HubBot routines including recent runs.
    pub async fn list_routines(&self) -> Result<Vec<Value>, BrokerError> {
        #[derive(Deserialize)]
        struct RoutinesEnvelope {
            #[serde(default)]
            routines: Vec<Value>,
        }
        let envelope: RoutinesEnvelope = self
            .send_json(self.request(Method::GET, "/api/hubbot/routines"))
            .await?;
        Ok(envelope.routines)
    }

    /// Create a routine using the broker's routine JSON contract.
    pub async fn create_routine(&self, input: impl Serialize) -> Result<Value, BrokerError> {
        self.post_serialized("/api/hubbot/routines", &input).await
    }

    /// Patch one routine by numeric id.
    pub async fn update_routine(
        &self,
        routine_id: i64,
        patch: impl Serialize,
    ) -> Result<Value, BrokerError> {
        self.send_json(
            self.request(Method::PATCH, &format!("/api/hubbot/routines/{routine_id}"))
                .json(&self.body_value(&patch)?),
        )
        .await
    }

    /// Delete one routine by numeric id.
    pub async fn delete_routine(&self, routine_id: i64) -> Result<Value, BrokerError> {
        self.send_json(self.request(
            Method::DELETE,
            &format!("/api/hubbot/routines/{routine_id}"),
        ))
        .await
    }

    /// Execute one routine immediately.
    ///
    /// Requests opt-in async execution (`{"async": true}`) so modern brokers
    /// acknowledge immediately with HTTP 202 and run the LLM turn in the
    /// background, while also applying a 300s per-request timeout override as
    /// defense-in-depth when talking to older brokers that run synchronously.
    pub async fn run_routine_now(&self, routine_id: i64) -> Result<Value, BrokerError> {
        self.send_json(
            self.request(
                Method::POST,
                &format!("/api/hubbot/routines/{routine_id}/run"),
            )
            .json(&serde_json::json!({ "async": true }))
            .timeout(self.routine_run_timeout),
        )
        .await
    }

    /// List HubBot missions (`GET /api/hubbot/missions`).
    pub async fn list_missions(&self) -> Result<Value, BrokerError> {
        self.send_json(self.request(Method::GET, "/api/hubbot/missions"))
            .await
    }

    /// Create a draft HubBot mission (`POST /api/hubbot/missions`).
    pub async fn create_mission(&self, body: &Value) -> Result<Value, BrokerError> {
        self.send_json(
            self.request(Method::POST, "/api/hubbot/missions")
                .json(body),
        )
        .await
    }

    /// Launch a draft HubBot mission (`POST /api/hubbot/missions/{mission_id}/launch`).
    pub async fn launch_mission(&self, mission_id: i64) -> Result<Value, BrokerError> {
        self.send_json(
            self.request(
                Method::POST,
                &format!("/api/hubbot/missions/{mission_id}/launch"),
            )
            .json(&serde_json::json!({})),
        )
        .await
    }

    /// Cancel a running HubBot mission (`POST /api/hubbot/missions/{mission_id}/cancel`).
    pub async fn cancel_mission(&self, mission_id: i64) -> Result<Value, BrokerError> {
        self.send_json(
            self.request(
                Method::POST,
                &format!("/api/hubbot/missions/{mission_id}/cancel"),
            )
            .json(&serde_json::json!({})),
        )
        .await
    }

    /// Atomically claim due scheduled routines from the broker
    /// (`POST /api/hubbot/internal/routines/claim-due`).
    pub async fn claim_due_routines(
        &self,
        max_concurrency: usize,
        renew_claim_tokens: &[String],
    ) -> Result<ClaimDueRoutinesResponse, BrokerError> {
        self.send_json::<ClaimDueRoutinesResponse>(
            self.request(Method::POST, "/api/hubbot/internal/routines/claim-due")
                .json(&serde_json::json!({
                    "max_concurrency": max_concurrency,
                    "renew_claim_tokens": renew_claim_tokens,
                })),
        )
        .await
    }

    /// Record the outcome of a Rust-executed scheduled routine run
    /// (`POST /api/hubbot/internal/routines/{routine_id}/record-run`).
    pub async fn record_routine_run(
        &self,
        routine_id: i64,
        body: &Value,
    ) -> Result<Value, BrokerError> {
        self.send_json(
            self.request(
                Method::POST,
                &format!("/api/hubbot/internal/routines/{routine_id}/record-run"),
            )
            .json(body),
        )
        .await
    }

    /// Save one shared memory/guideline card.
    pub async fn save_memory(&self, input: impl Serialize) -> Result<Value, BrokerError> {
        self.post_serialized("/api/hubbot/memories", &input).await
    }

    /// Store a rule the person accepted on its card.
    pub async fn save_ask_rule(&self, input: impl Serialize) -> Result<Value, BrokerError> {
        self.post_serialized("/api/hubbot/rules", &input).await
    }

    pub async fn stop_ask_rule(&self, id: i64) -> Result<Value, BrokerError> {
        self.send_json(
            self.request(Method::PATCH, &format!("/api/hubbot/rules/{id}"))
                .json(&serde_json::json!({"actor": "hubbot", "enabled": false})),
        )
        .await
    }

    /// Count one act that went out on a rule.
    pub async fn count_ask_rule(&self, id: i64) -> Result<Value, BrokerError> {
        self.post_serialized(
            &format!("/api/hubbot/rules/{id}/used"),
            &serde_json::json!({}),
        )
        .await
    }

    /// List shared memories/guideline cards.
    pub async fn list_memories(&self) -> Result<Vec<Value>, BrokerError> {
        #[derive(Deserialize)]
        struct MemoriesEnvelope {
            #[serde(default)]
            memories: Vec<Value>,
        }
        let envelope: MemoriesEnvelope = self
            .send_json(self.request(Method::GET, "/api/hubbot/memories"))
            .await?;
        Ok(envelope.memories)
    }

    /// Create one formatted report document (`POST /api/hubbot/reports`).
    ///
    /// The broker owns the report schema and returns the created row,
    /// including the `open_marker` chat link the model echoes back to the
    /// user. `room_id` may be omitted by the caller when the broker should
    /// apply its own room default.
    pub async fn create_report(&self, payload: &Value) -> Result<Value, BrokerError> {
        self.post_serialized("/api/hubbot/reports", payload).await
    }

    /// List formatted reports (`GET /api/hubbot/reports`) with optional
    /// keyword (`q`), `category`, `room_id`, `status`, and `limit` filters.
    ///
    /// Empty filter strings are dropped so the broker stays the schema
    /// owner for every reported envelope shape.
    pub async fn list_reports(
        &self,
        q: Option<&str>,
        category: Option<&str>,
        room_id: Option<&str>,
        status: Option<&str>,
        limit: Option<usize>,
    ) -> Result<Value, BrokerError> {
        let mut params: Vec<(&str, String)> = Vec::with_capacity(5);
        if let Some(keyword) = q.map(str::trim).filter(|value| !value.is_empty()) {
            params.push(("q", keyword.to_owned()));
        }
        for (key, value) in [
            ("category", category),
            ("room_id", room_id),
            ("status", status),
        ] {
            if let Some(value) = value.map(str::trim).filter(|value| !value.is_empty()) {
                params.push((key, value.to_owned()));
            }
        }
        if let Some(limit) = limit {
            params.push(("limit", limit.to_string()));
        }
        self.send_json(
            self.request(Method::GET, "/api/hubbot/reports")
                .query(&params),
        )
        .await
    }

    /// Fetch one formatted report by numeric id
    /// (`GET /api/hubbot/reports/{id}`).
    pub async fn get_report(&self, id: i64) -> Result<Value, BrokerError> {
        self.send_json(self.request(Method::GET, &format!("/api/hubbot/reports/{id}")))
            .await
    }

    /// Create one Zero-Token Watcher (`POST /api/hubbot/watchers`).
    ///
    /// The broker owns the watcher schema (`name`, `url`, optional `kind`,
    /// `json_path`, `interval_sec`, `instruction`, `room_id`), polls the
    /// target silently, and returns the created row. No LLM tokens are
    /// spent until the watched content actually changes.
    pub async fn create_watcher(&self, payload: &Value) -> Result<Value, BrokerError> {
        self.post_serialized("/api/hubbot/watchers", payload).await
    }

    /// List Zero-Token Watchers (`GET /api/hubbot/watchers`), optionally
    /// filtering to enabled or disabled watchers. Returns the broker's raw
    /// JSON envelope so the broker stays the schema owner for row shapes.
    pub async fn list_watchers(&self, enabled: Option<bool>) -> Result<Value, BrokerError> {
        let mut params: Vec<(&str, String)> = Vec::with_capacity(1);
        if let Some(enabled) = enabled {
            params.push(("enabled", enabled.to_string()));
        }
        self.send_json(
            self.request(Method::GET, "/api/hubbot/watchers")
                .query(&params),
        )
        .await
    }

    /// Patch one Zero-Token Watcher by numeric id
    /// (`PATCH /api/hubbot/watchers/{id}`).
    pub async fn update_watcher(&self, id: i64, payload: &Value) -> Result<Value, BrokerError> {
        self.send_json(
            self.request(Method::PATCH, &format!("/api/hubbot/watchers/{id}"))
                .json(payload),
        )
        .await
    }

    /// Delete one Zero-Token Watcher by numeric id
    /// (`DELETE /api/hubbot/watchers/{id}`).
    pub async fn delete_watcher(&self, id: i64) -> Result<Value, BrokerError> {
        self.send_json(self.request(Method::DELETE, &format!("/api/hubbot/watchers/{id}")))
            .await
    }

    /// Trigger one immediate Zero-Token Watcher check
    /// (`POST /api/hubbot/watchers/{id}/check`). The broker performs the
    /// fetch and diff now instead of waiting for the next interval tick.
    pub async fn check_watcher_now(&self, id: i64) -> Result<Value, BrokerError> {
        self.send_json(
            self.request(Method::POST, &format!("/api/hubbot/watchers/{id}/check"))
                .json(&serde_json::json!({})),
        )
        .await
    }

    /// List built-in and hub-authored custom skills (`GET /api/hubbot/skills`).
    pub async fn list_hubbot_skills(&self) -> Result<Value, BrokerError> {
        self.send_json(self.request(Method::GET, "/api/hubbot/skills"))
            .await
    }

    /// Create one custom skill (`POST /api/hubbot/skills/custom`). The broker
    /// owns slug/length validation, the critic screen, and versioning.
    pub async fn create_custom_skill(
        &self,
        slug: &str,
        name: &str,
        category: Option<&str>,
        prompt: &str,
        enabled: Option<bool>,
    ) -> Result<CustomSkillWriteOutcome, BrokerError> {
        let mut body = serde_json::Map::new();
        body.insert("slug".to_owned(), Value::from(slug));
        body.insert("name".to_owned(), Value::from(name));
        if let Some(category) = category {
            body.insert("category".to_owned(), Value::from(category));
        }
        body.insert("prompt".to_owned(), Value::from(prompt));
        if let Some(enabled) = enabled {
            body.insert("enabled".to_owned(), Value::from(enabled));
        }
        self.send_custom_skill_write(
            self.request(Method::POST, "/api/hubbot/skills/custom")
                .json(&Value::Object(body)),
        )
        .await
    }

    /// Patch one custom skill by numeric id or slug
    /// (`PUT /api/hubbot/skills/custom/{id_or_slug}`). The identifier comes
    /// from LLM tool arguments, so it is percent-encoded as a single path
    /// segment to keep `/`, `?`, and `#` from escaping the route. Empty and
    /// all-dot identifiers are rejected up front because URL normalization
    /// would resolve `.`/`..` (even percent-encoded) to a parent route.
    pub async fn update_custom_skill(
        &self,
        id_or_slug: &str,
        name: Option<&str>,
        category: Option<&str>,
        prompt: Option<&str>,
        enabled: Option<bool>,
    ) -> Result<CustomSkillWriteOutcome, BrokerError> {
        let id_or_slug = id_or_slug.trim();
        if id_or_slug.chars().all(|ch| ch == '.') {
            return Err(BrokerError::Encode(
                "custom skill id_or_slug must not be empty or a dot segment".to_owned(),
            ));
        }
        let mut body = serde_json::Map::new();
        if let Some(name) = name {
            body.insert("name".to_owned(), Value::from(name));
        }
        if let Some(category) = category {
            body.insert("category".to_owned(), Value::from(category));
        }
        if let Some(prompt) = prompt {
            body.insert("prompt".to_owned(), Value::from(prompt));
        }
        if let Some(enabled) = enabled {
            body.insert("enabled".to_owned(), Value::from(enabled));
        }
        let path = format!(
            "/api/hubbot/skills/custom/{}",
            percent_encode_path_segment(id_or_slug)
        );
        self.send_custom_skill_write(self.request(Method::PUT, &path).json(&Value::Object(body)))
            .await
    }

    async fn send_custom_skill_write(
        &self,
        builder: RequestBuilder,
    ) -> Result<CustomSkillWriteOutcome, BrokerError> {
        let response = builder
            .send()
            .await
            .map_err(|error| BrokerError::Transport(self.redact(&error.to_string())))?;
        let status = response.status().as_u16();
        let bytes = response
            .bytes()
            .await
            .map_err(|error| BrokerError::Transport(self.redact(&error.to_string())))?;
        let parsed = serde_json::from_slice::<Value>(&bytes).ok();
        if let Some(value) = parsed.as_ref()
            && value.get("ok").and_then(Value::as_bool) == Some(false)
            && let Some(code) = value.get("error").and_then(Value::as_str)
            && CUSTOM_SKILL_REJECTION_CODES.contains(&code)
        {
            let message = value
                .get("message")
                .and_then(Value::as_str)
                .unwrap_or_default();
            return Ok(CustomSkillWriteOutcome::Rejected {
                status,
                code: code.to_owned(),
                message: self.redact(message),
            });
        }
        if !(200..300).contains(&status) {
            return Err(BrokerError::Status {
                status,
                body: "custom_skill_request_failed".to_owned(),
            });
        }
        let value = parsed
            .ok_or_else(|| BrokerError::Decode("custom_skill_response_malformed".to_owned()))?;
        Ok(CustomSkillWriteOutcome::Ok(value))
    }

    async fn post_empty(&self, path: &str) -> Result<Value, BrokerError> {
        self.send_json(
            self.request(Method::POST, path)
                .json(&serde_json::json!({})),
        )
        .await
    }

    async fn post_serialized(
        &self,
        path: &str,
        input: &impl Serialize,
    ) -> Result<Value, BrokerError> {
        let body = self.body_value(input)?;
        self.send_json(self.request(Method::POST, path).json(&body))
            .await
    }

    fn body_value(&self, input: &impl Serialize) -> Result<Value, BrokerError> {
        serde_json::to_value(input)
            .map_err(|error| BrokerError::Encode(self.redact(&error.to_string())))
    }

    fn request(&self, method: Method, path: &str) -> RequestBuilder {
        let url = format!("{}/{}", self.base_url, path.trim_start_matches('/'));
        let builder = self.http.request(method, url);
        if self.token.is_empty() {
            builder
        } else {
            builder.bearer_auth(&self.token)
        }
    }

    async fn send_json<T: DeserializeOwned>(
        &self,
        builder: RequestBuilder,
    ) -> Result<T, BrokerError> {
        let response = builder
            .send()
            .await
            .map_err(|error| BrokerError::Transport(self.redact(&error.to_string())))?;
        let status = response.status();
        let bytes = response
            .bytes()
            .await
            .map_err(|error| BrokerError::Transport(self.redact(&error.to_string())))?;
        if !status.is_success() {
            let body = String::from_utf8_lossy(&bytes);
            return Err(BrokerError::Status {
                status: status.as_u16(),
                body: self.redact(&body),
            });
        }
        serde_json::from_slice(&bytes)
            .map_err(|error| BrokerError::Decode(self.redact(&error.to_string())))
    }

    /// Whether `input` contains the broker's configured runtime auth token.
    ///
    /// Empty tokens never count as present. Used by write preflights so the
    /// live hub token is rejected before any confirmation card is emitted.
    pub fn contains_runtime_secret(&self, input: &str) -> bool {
        let token = self.token.trim();
        !token.is_empty() && input.contains(token)
    }

    pub(crate) fn redact(&self, input: &str) -> String {
        self.redactor.redact(input)
    }
}

fn sanitize_web_fetch_message(
    message: &str,
    request_url: &str,
    redactor: &SecretRedactor,
) -> String {
    let redacted = redactor.redact(message);
    let trimmed_url = request_url.trim();
    let without_url = if trimmed_url.is_empty() {
        redacted
    } else {
        redacted.replace(trimmed_url, "[URL]")
    };
    without_url.trim().to_owned()
}

/// Sanitize `web_observe` error messages so neither the full URL nor any raw
/// path segments (e.g. `/invite/SECRET`) or query strings (`?token=SECRET`)
/// can ever appear in returned error strings or logs.
fn sanitize_web_observe_message(
    message: &str,
    request_url: &str,
    redactor: &SecretRedactor,
) -> String {
    let mut cleaned = sanitize_web_fetch_message(message, request_url, redactor);
    if let Ok(parsed) = reqwest::Url::parse(request_url.trim()) {
        let path = parsed.path();
        if let Some(query) = parsed.query()
            && !query.is_empty()
        {
            if !path.is_empty() && path != "/" {
                cleaned = cleaned.replace(&format!("{path}?{query}"), "[PATH]");
            }
            cleaned = cleaned.replace(&format!("?{query}"), "[QUERY]");
            cleaned = cleaned.replace(query, "[QUERY]");
        }
        if !path.is_empty() && path != "/" {
            cleaned = cleaned.replace(path, "[PATH]");
        }
    }
    cleaned.trim().to_owned()
}

fn validate_loopback_base_url(raw: &str) -> Result<(), BrokerError> {
    let url =
        reqwest::Url::parse(raw).map_err(|error| BrokerError::InvalidBaseUrl(error.to_string()))?;
    if !matches!(url.scheme(), "http" | "https") {
        return Err(BrokerError::InvalidBaseUrl(
            "URL scheme must be http or https".to_owned(),
        ));
    }
    let host = url.host_str().unwrap_or_default();
    let loopback = host == "localhost"
        || host.ends_with(".localhost")
        || host == "::1"
        || host
            .parse::<std::net::Ipv4Addr>()
            .is_ok_and(|ip| ip.is_loopback());
    if loopback {
        Ok(())
    } else {
        Err(BrokerError::NonLoopbackBaseUrl)
    }
}

/// Encode a peer id for a path, refusing values that URL normalization would
/// turn into a different route (dot segments survive percent-encoding).
fn peer_path_segment(peer_id: &str) -> Result<String, BrokerError> {
    if matches!(peer_id.trim(), "" | "." | "..") {
        return Err(BrokerError::Encode("invalid peer id".to_owned()));
    }
    Ok(percent_encode_path_segment(peer_id))
}

fn percent_encode_path_segment(input: &str) -> String {
    let mut encoded = String::with_capacity(input.len());
    for byte in input.bytes() {
        if byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'.' | b'_' | b'~') {
            encoded.push(char::from(byte));
        } else {
            encoded.push_str(&format!("%{byte:02X}"));
        }
    }
    encoded
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::llm::TraceRecorder;
    use crate::test_support::MockHttpServer;
    use serde_json::json;

    const TOKEN: &str = "hub-test-secret-token";

    async fn client_and_server<F>(handler: F) -> (BrokerClient, MockHttpServer)
    where
        F: Fn(&crate::test_support::RecordedRequest) -> (u16, Value) + Send + Sync + 'static,
    {
        let server = MockHttpServer::start(handler).await;
        let client = BrokerClient::new(&server.base_url, TOKEN).expect("client");
        (client, server)
    }

    #[tokio::test]
    async fn fetch_context_sends_bearer_and_decodes_typed_context() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "GET");
            assert_eq!(request.path, "/api/hubbot/internal/context");
            (
                200,
                json!({
                    "config": {"provider":"z.ai","model":"glm-5.3"},
                    "mode":"autonomous",
                    "peers":[{"id":"bot-1"}],
                    "tasks":[{"id":1}],
                    "schedules":[{"id":7,"bot_id":"bot-1","theme":"해커톤"}],
                    "rooms":[{"id":"all"}],
                    "memories":[{"id":2}],
                    "skills":[{"id":"skill"}],
                    "routines":[{"id":3}],
                    "briefing":{"summary":"ok"},
                    "recent_messages":[{"id":9}]
                }),
            )
        })
        .await;

        let context = client.fetch_context().await.expect("context");
        assert_eq!(context.mode, "autonomous");
        assert_eq!(context.config.canonical_provider(), "zai");
        assert_eq!(context.peers.len(), 1);
        assert_eq!(context.schedules.len(), 1);
        assert_eq!(context.schedules[0]["theme"], "해커톤");
        assert_eq!(context.briefing["summary"], "ok");
        let recorded = server.requests();
        assert_eq!(recorded.len(), 1);
        assert_eq!(
            recorded[0].headers.get("authorization").map(String::as_str),
            Some(format!("Bearer {TOKEN}").as_str())
        );
    }

    #[tokio::test]
    async fn decide_approval_sends_human_identity_and_selected_option() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "POST");
            assert!(
                request.path == "/api/approvals/44/decide"
                    || request.path == "/api/approvals/45/decide"
            );
            (200, json!({"ok": true, "status": "approved"}))
        })
        .await;

        let value = client
            .decide_approval(44, "approved", Some("진행"), "c3ibh36n", Some("옵션 B"))
            .await
            .expect("decide");
        assert_eq!(value["status"], "approved");
        assert_eq!(
            server.requests()[0]
                .headers
                .get("x-peer-id")
                .map(String::as_str),
            Some("c3ibh36n")
        );
        let body: Value = serde_json::from_str(&server.requests()[0].body).expect("body");
        assert_eq!(body["decision"], "approved");
        assert_eq!(body["note"], "진행");
        assert_eq!(body["decided_by"], "c3ibh36n");
        assert_eq!(body["selected_option"], "옵션 B");

        // An empty selected_option must be omitted from the payload entirely.
        let value = client
            .decide_approval(45, "rejected", None, "dashboard", Some("  "))
            .await
            .expect("decide without option");
        assert!(value["ok"].as_bool().unwrap_or(false));
        let body: Value = serde_json::from_str(&server.requests()[1].body).expect("body");
        assert_eq!(body["decided_by"], "dashboard");
        assert!(body.get("selected_option").is_none());
    }

    #[test]
    fn pending_approval_deserializes_structured_metadata_and_legacy_defaults() {
        let structured: PendingApproval = serde_json::from_value(json!({
            "id": 7,
            "status": "pending",
            "title": "배포 승인",
            "summary": "검토해 주세요",
            "requester_id": "hubbot",
            "options": ["지금 배포", "내일 배포"],
            "multi_select": true,
            "allow_other": true,
            "requires_input": true,
            "options_omitted": true,
            "fields": [{
                "id": "email",
                "label": "이메일",
                "type": "text",
                "required": true
            }],
            "answers": {"email": "ops@example.com"}
        }))
        .expect("structured pending approval");
        assert_eq!(structured.id, 7);
        assert!(structured.multi_select);
        assert!(structured.allow_other);
        assert!(structured.requires_input);
        assert!(structured.options_omitted);
        assert_eq!(structured.fields.len(), 1);
        assert_eq!(structured.fields[0]["label"], "이메일");
        assert_eq!(
            structured
                .answers
                .as_ref()
                .and_then(|value| value.get("email")),
            Some(&json!("ops@example.com"))
        );

        // Legacy broker rows omit every new field; serde defaults must keep
        // deserializing them as a plain single-choice approval card.
        let legacy: ApprovalSummary = serde_json::from_value(json!({
            "id": 8,
            "status": "pending",
            "title": "레거시 승인"
        }))
        .expect("legacy pending approval");
        assert_eq!(legacy.id, 8);
        assert!(!legacy.multi_select);
        assert!(!legacy.allow_other);
        assert!(!legacy.requires_input);
        assert!(!legacy.options_omitted);
        assert!(legacy.fields.is_empty());
        assert!(legacy.answers.is_none());
        assert!(legacy.vault_lease.is_none());
        assert!(!legacy.vault_lease_restricted);

        let vault_card: PendingApproval = serde_json::from_value(json!({
            "id": 9,
            "status": "pending",
            "title": "Vault 리스 승인",
            "vault_lease": {"vault_name": "prod-openai", "scope": "read"},
            "vault_lease_restricted": true
        }))
        .expect("vault lease pending approval");
        assert_eq!(
            vault_card
                .vault_lease
                .as_ref()
                .and_then(|value| value.get("vault_name")),
            Some(&json!("prod-openai"))
        );
        assert!(vault_card.vault_lease_restricted);
    }

    #[test]
    fn create_decision_card_request_skips_empty_false_and_none_fields() {
        let legacy = CreateDecisionCardRequest {
            requester_id: "hubbot".to_owned(),
            target_human_id: "human".to_owned(),
            title: "배포 승인".to_owned(),
            ..CreateDecisionCardRequest::default()
        };
        let legacy_body = serde_json::to_value(&legacy).expect("legacy request");
        assert_eq!(legacy_body["title"], "배포 승인");
        assert!(legacy_body.get("options").is_none());
        assert!(legacy_body.get("multi_select").is_none());
        assert!(legacy_body.get("allow_other").is_none());
        assert!(legacy_body.get("fields").is_none());

        let structured = CreateDecisionCardRequest {
            requester_id: "hubbot".to_owned(),
            target_human_id: "human".to_owned(),
            title: "배포 승인".to_owned(),
            options: vec!["지금 배포".to_owned(), "내일 배포".to_owned()],
            multi_select: true,
            allow_other: true,
            fields: Some(vec![json!({
                "id": "email",
                "label": "이메일",
                "type": "text",
                "required": true
            })]),
            ..CreateDecisionCardRequest::default()
        };
        let body = serde_json::to_value(&structured).expect("structured request");
        assert_eq!(body["options"], json!(["지금 배포", "내일 배포"]));
        assert_eq!(body["multi_select"], true);
        assert_eq!(body["allow_other"], true);
        assert_eq!(body["fields"][0]["label"], "이메일");
    }

    #[tokio::test]
    async fn create_decision_card_and_structured_decide_use_typed_wire_payloads() {
        let (client, server) = client_and_server(|request| {
            if request.path == "/api/approvals" {
                (201, json!({"ok": true, "id": 71}))
            } else {
                (200, json!({"ok": true, "status": "approved"}))
            }
        })
        .await;

        let card = CreateDecisionCardRequest {
            requester_id: "hubbot".to_owned(),
            target_human_id: "human".to_owned(),
            title: "배포 승인".to_owned(),
            options: vec!["지금 배포".to_owned(), "내일 배포".to_owned()],
            multi_select: true,
            allow_other: true,
            fields: Some(vec![json!({"id": "email", "label": "이메일"})]),
            ..CreateDecisionCardRequest::default()
        };
        let created = client
            .create_decision_card(&card)
            .await
            .expect("create decision card");
        assert_eq!(created["id"], 71);
        let create_body: Value =
            serde_json::from_str(&server.requests()[0].body).expect("create body");
        assert_eq!(create_body["options"], json!(["지금 배포", "내일 배포"]));
        assert_eq!(create_body["multi_select"], true);
        assert_eq!(create_body["allow_other"], true);
        assert_eq!(create_body["fields"][0]["label"], "이메일");

        let mut answers = Map::new();
        answers.insert("email".to_owned(), json!("ops@example.com"));
        let decide = DecideApprovalRequest {
            decision: "approved".to_owned(),
            selected_option: Some("지금 배포".to_owned()),
            note: Some("진행".to_owned()),
            decision_note: Some("진행".to_owned()),
            decided_by: Some("dashboard".to_owned()),
            selected_options: Some(vec!["지금 배포".to_owned(), "내일 배포".to_owned()]),
            other_text: Some("추가 메모".to_owned()),
            answers: Some(answers),
        };
        let decided = client
            .decide_approval_request(71, &decide)
            .await
            .expect("structured decide");
        assert_eq!(decided["status"], "approved");
        let decide_request = &server.requests()[1];
        assert_eq!(decide_request.path, "/api/approvals/71/decide");
        assert_eq!(
            decide_request.headers.get("x-peer-id").map(String::as_str),
            Some("dashboard")
        );
        let decide_body: Value = serde_json::from_str(&decide_request.body).expect("decide body");
        assert_eq!(decide_body["decision"], "approved");
        assert_eq!(decide_body["selected_option"], "지금 배포");
        assert_eq!(decide_body["decision_note"], "진행");
        assert_eq!(decide_body["note"], "진행");
        assert_eq!(
            decide_body["selected_options"],
            json!(["지금 배포", "내일 배포"])
        );
        assert_eq!(decide_body["other_text"], "추가 메모");
        assert_eq!(decide_body["answers"]["email"], "ops@example.com");
    }

    #[tokio::test]
    async fn post_hubbot_message_serializes_optional_fields() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "POST");
            assert_eq!(request.path, "/api/hubbot/internal/post");
            (200, json!({"ok": true, "message_id": 42}))
        })
        .await;

        let response = client
            .post_hubbot_message(
                "완료했습니다",
                Some("direct:hubbot"),
                Some("human"),
                Some(7),
                None,
            )
            .await
            .expect("post");
        assert!(response.ok);
        assert_eq!(response.message_id, 42);
        let body: Value = serde_json::from_str(&server.requests()[0].body).expect("json body");
        assert_eq!(body["text"], "완료했습니다");
        assert_eq!(body["room_id"], "direct:hubbot");
        assert_eq!(body["to_id"], "human");
        assert_eq!(body["reply_to_id"], 7);
        assert!(body.get("trace").is_none());
    }

    #[tokio::test]
    async fn post_hubbot_message_carries_turn_trace_payload() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "POST");
            assert_eq!(request.path, "/api/hubbot/internal/post");
            (200, json!({"ok": true, "message_id": 43}))
        })
        .await;

        let mut recorder = TraceRecorder::new();
        recorder.record_span(
            "llm",
            "glm-5.3 · background · round 1",
            0,
            12,
            "ok",
            "in=5 out=2 cached=1",
            None,
        );
        let trace = recorder.finish(None, "chat:human");
        let response = client
            .post_hubbot_message(
                "백그라운드 작업을 마쳤습니다",
                Some("direct:hubbot"),
                Some("human"),
                None,
                Some(&trace),
            )
            .await
            .expect("post with trace");
        assert!(response.ok);
        assert_eq!(response.message_id, 43);
        let body: Value = serde_json::from_str(&server.requests()[0].body).expect("json body");
        assert_eq!(body["text"], "백그라운드 작업을 마쳤습니다");
        assert_eq!(body["trace"]["version"], 1);
        assert_eq!(body["trace"]["actor_label"], "chat:human");
        assert_eq!(body["trace"]["llm_calls"], 1);
        assert_eq!(body["trace"]["spans"][0]["kind"], "llm");
        // The serialized trace round-trips through the wire payload intact.
        let parsed: TurnTrace =
            serde_json::from_value(body["trace"].clone()).expect("trace round trip");
        assert_eq!(parsed, trace);
    }

    #[tokio::test]
    async fn room_task_peer_routine_and_memory_methods_use_expected_routes() {
        let (client, server) = client_and_server(|request| {
            let response = match (request.method.as_str(), request.path.as_str()) {
                ("GET", path) if path.starts_with("/api/rooms?") => json!({"rooms":[{"id":"all"}]}),
                ("GET", path) if path.starts_with("/api/rooms/task%3A1/messages") => {
                    json!({"messages":[{"id":1}],"has_more":false,"next_before_id":null})
                }
                ("GET", path) if path.starts_with("/api/tasks?") => {
                    json!({"tasks":[{"id":1}],"counts":{"queued":1},"auto_task_enabled":true})
                }
                ("POST", "/api/peers/bot-1/update") => json!({"ok":true}),
                ("POST", "/api/peers/bot-1/interrupt") => json!({"ok":true}),
                ("GET", "/api/hubbot/routines") => json!({"routines":[{"id":4}]}),
                ("POST", "/api/hubbot/routines/4/run") => json!({"ok":true}),
                ("GET", "/api/hubbot/memories") => json!({"memories":[{"id":5}]}),
                _ => json!({"ok":true}),
            };
            (200, response)
        })
        .await;

        assert_eq!(
            client
                .list_rooms(Some("group"), Some("ops"))
                .await
                .expect("rooms")
                .len(),
            1
        );
        let page = client
            .read_room_messages("task:1", Some(10), None)
            .await
            .expect("messages");
        assert_eq!(page.messages.len(), 1);
        let tasks = client
            .list_tasks(
                Some(5),
                Some("queued"),
                Some("bot-1"),
                Some("release"),
                Some(&[46, 47]),
            )
            .await
            .expect("tasks");
        assert_eq!(tasks.tasks.len(), 1);
        assert!(tasks.auto_task_enabled);
        client.update_peer("bot-1").await.expect("update peer");
        client
            .interrupt_peer("bot-1", Some("stop"))
            .await
            .expect("interrupt");
        assert_eq!(client.list_routines().await.expect("routines").len(), 1);
        client.run_routine_now(4).await.expect("run routine");
        assert_eq!(client.list_memories().await.expect("memories").len(), 1);

        let requests = server.requests();
        let paths = requests
            .iter()
            .map(|request| request.path.as_str())
            .collect::<Vec<_>>();
        assert!(paths.iter().any(|path| path.contains("kind=group")));
        assert!(paths.iter().any(|path| path.contains("status=queued")));
        assert!(
            paths.iter().any(|path| path.contains("q=release")),
            "list_tasks must pass the keyword filter as q"
        );
        assert!(
            paths.iter().any(|path| path.contains("ids=46%2C47")),
            "list_tasks must pass exact ids as a comma list: {:?}",
            paths
        );
        let interrupt = server
            .requests()
            .into_iter()
            .find(|request| request.path == "/api/peers/bot-1/interrupt")
            .expect("interrupt request");
        let body: Value = serde_json::from_str(&interrupt.body).expect("interrupt body");
        assert_eq!(body["reason"], "stop");
    }

    #[tokio::test]
    async fn mutation_methods_post_json_bodies() {
        let (client, server) = client_and_server(|_| (201, json!({"ok":true}))).await;
        client
            .create_room(json!({"name":"ops","members":["bot-1"]}))
            .await
            .expect("room");
        client
            .create_task(json!({
                "title":"task",
                "assignees":["bot-1"],
                "scheduled_at":"2026-12-19T09:00:00+09:00",
                "duration_min":45,
                "theme":"Shipmas 해커톤"
            }))
            .await
            .expect("task");
        client
            .update_task(3, json!({"status":"done"}))
            .await
            .expect("update task");
        client
            .create_approval(json!({"title":"approve"}))
            .await
            .expect("approval");
        client
            .decide_approval(2, "approve", Some("go"), "dashboard", Some("option-b"))
            .await
            .expect("decide");
        client
            .create_routine(json!({"name":"routine"}))
            .await
            .expect("routine");
        client
            .update_routine(4, json!({"enabled":false}))
            .await
            .expect("update routine");
        client.delete_routine(4).await.expect("delete routine");
        client
            .save_memory(json!({"title":"memory","rule":"rule"}))
            .await
            .expect("memory");

        let requests = server.requests();
        assert_eq!(requests.len(), 9);
        let patch = requests
            .iter()
            .find(|request| request.method == "PATCH" && request.path == "/api/tasks/3")
            .expect("task patch");
        assert_eq!(
            patch.headers.get("x-peer-id").map(String::as_str),
            Some("hubbot")
        );
        assert!(
            requests
                .iter()
                .all(|request| !request.body.is_empty() || request.method == "DELETE")
        );
        let create_task_body: Value =
            serde_json::from_str(&requests[1].body).expect("create task body");
        assert_eq!(
            create_task_body["scheduled_at"],
            "2026-12-19T09:00:00+09:00"
        );
        assert_eq!(create_task_body["duration_min"], json!(45));
        assert_eq!(create_task_body["theme"], "Shipmas 해커톤");
        assert_eq!(requests[2].method, "PATCH");
        assert_eq!(requests[2].path, "/api/tasks/3");
        assert_eq!(requests[7].method, "DELETE");
        assert_eq!(requests[7].path, "/api/hubbot/routines/4");
    }

    #[tokio::test]
    async fn list_schedules_sends_filters_as_query_pairs() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "GET");
            (
                200,
                json!({"ok": true, "schedules": [{"id": 7, "title": "API Key 수령"}]}),
            )
        })
        .await;

        let list = client
            .list_schedules(&[
                ("bot_id".to_owned(), "bot-1".to_owned()),
                ("status".to_owned(), "pending".to_owned()),
                ("theme".to_owned(), "Shipmas 해커톤".to_owned()),
                ("from".to_owned(), "2026-12-14T00:00:00Z".to_owned()),
                ("to".to_owned(), "2026-12-15T00:00:00Z".to_owned()),
            ])
            .await
            .expect("list schedules");
        assert_eq!(list["schedules"][0]["id"], 7);

        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        assert!(requests[0].path.starts_with("/api/schedules?"));
        for needle in [
            "bot_id=bot-1",
            "status=pending",
            "theme=Shipmas",
            "from=2026-12-14T00%3A00%3A00Z",
            "to=2026-12-15T00%3A00%3A00Z",
        ] {
            assert!(
                requests[0].path.contains(needle),
                "query missing {needle}: {}",
                requests[0].path
            );
        }
    }

    #[tokio::test]
    async fn search_ledger_sends_compact_query_params_and_defaults() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "GET");
            assert!(request.path.starts_with("/api/ledger/search"));
            (
                200,
                json!({"results": [{"id": 46}, {"id": 47}], "count": 2}),
            )
        })
        .await;

        let value = client
            .search_ledger(&LedgerSearchQuery {
                ids: Some(&[46, 47, 48, 86]),
                query: Some("release"),
                bot_id: Some("bot-1"),
                ..LedgerSearchQuery::default()
            })
            .await
            .expect("search ledger");
        assert_eq!(value["count"], 2);

        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        let path = requests[0].path.as_str();
        for needle in [
            "scope=all",
            "ids=46%2C47%2C48%2C86",
            "q=release",
            "bot_id=bot-1",
            "compact=true",
            "limit=20",
        ] {
            assert!(path.contains(needle), "query missing {needle}: {path}");
        }
    }

    #[tokio::test]
    async fn web_search_posts_query_shape_and_omits_unset_fields() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "POST");
            assert_eq!(request.path, "/api/hubbot/search");
            (
                200,
                json!({
                    "ok": true,
                    "provider": "firecrawl",
                    "fallback_used": false,
                    "query": "openhubbot",
                    "results": [{"title": "t", "url": "https://example.com", "snippet": "s"}]
                }),
            )
        })
        .await;

        let value = client
            .web_search(" openhubbot ", Some(3), Some("news"), Some("tavily"))
            .await
            .expect("web search");
        assert_eq!(value["provider"], "firecrawl");
        let minimal = client
            .web_search("openhubbot", None, None, None)
            .await
            .expect("minimal web search");
        assert_eq!(minimal["ok"], true);

        let requests = server.requests();
        assert_eq!(requests.len(), 2);
        let full: Value = serde_json::from_str(&requests[0].body).expect("full body");
        assert_eq!(
            full,
            json!({"query": "openhubbot", "limit": 3, "topic": "news", "provider": "tavily"})
        );
        let bare: Value = serde_json::from_str(&requests[1].body).expect("bare body");
        assert_eq!(bare, json!({"query": "openhubbot"}));
    }

    #[tokio::test]
    async fn search_ledger_normalizes_ids_scope_and_flags() {
        let (client, server) =
            client_and_server(|_| (200, json!({"results": [], "count": 0}))).await;

        // Duplicates, non-positive ids, and over-cap lists collapse to the
        // deduplicated positive prefix capped at 100.
        let mut ids: Vec<i64> = Vec::new();
        ids.extend([46_i64, 47, 47, -1, 0, 48, 86]);
        ids.extend(1..=150);
        let value = client
            .search_ledger(&LedgerSearchQuery {
                scope: Some("schedules"),
                ids: Some(&ids),
                active_only: Some(false),
                needs_ceo_decision: Some(true),
                compact: Some(false),
                limit: Some(500),
                ..LedgerSearchQuery::default()
            })
            .await
            .expect("search ledger with explicit flags");
        assert_eq!(value["count"], 0);

        let requests = server.requests();
        let path = requests[0].path.as_str();
        assert!(path.contains("scope=schedules"), "{path}");
        assert!(path.contains("compact=false"), "{path}");
        assert!(path.contains("active_only=false"), "{path}");
        assert!(path.contains("needs_ceo_decision=true"), "{path}");
        assert!(path.contains("limit=100"), "limit clamps to 100: {path}");
        let ids_param = path
            .split("ids=")
            .nth(1)
            .and_then(|rest| rest.split('&').next())
            .unwrap_or_default();
        let id_count = ids_param.split("%2C").count();
        assert_eq!(id_count, 100, "ids cap at 100: {ids_param}");
        assert!(
            ids_param.starts_with("46%2C47%2C48%2C86%2C1%2C"),
            "ids keep first-seen order after dedup: {ids_param}"
        );

        // Empty after normalization: the ids parameter is omitted entirely.
        let value = client
            .search_ledger(&LedgerSearchQuery {
                ids: Some(&[-1, 0]),
                ..LedgerSearchQuery::default()
            })
            .await
            .expect("search ledger without usable ids");
        assert_eq!(value["count"], 0);
        let requests = server.requests();
        assert!(!requests[1].path.contains("ids="), "{}", requests[1].path);
    }

    #[tokio::test]
    async fn upsert_schedule_posts_payload_to_collection_route() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "POST");
            assert_eq!(request.path, "/api/schedules");
            (
                200,
                json!({"ok": true, "schedule": {"id": 7, "title": "API Key 수령"}}),
            )
        })
        .await;

        let create = json!({
            "bot_id": "bot-1",
            "theme": "Shipmas 해커톤",
            "title": "API Key 수령",
            "why": "제출 파이프라인 추론 호출에 필요",
            "scheduled_at": "2026-12-14T06:00:00.000Z"
        });
        let upserted = client
            .upsert_schedule(&create)
            .await
            .expect("upsert schedule");
        assert_eq!(upserted["schedule"]["id"], 7);

        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        let post_body: Value = serde_json::from_str(&requests[0].body).expect("post body");
        assert_eq!(post_body, create);
        assert_eq!(
            requests[0].headers.get("x-peer-id").map(String::as_str),
            Some("hubbot")
        );
    }

    #[tokio::test]
    async fn update_schedule_patches_payload_to_id_route() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "PATCH");
            assert_eq!(request.path, "/api/schedules/7");
            (
                200,
                json!({"ok": true, "schedule": {"id": 7, "status": "deferred"}}),
            )
        })
        .await;

        let patch = json!({"status": "deferred", "defer_reason": "키 발급 지연"});
        let updated = client
            .update_schedule(7, &patch)
            .await
            .expect("update schedule");
        assert_eq!(updated["schedule"]["status"], "deferred");

        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        let patch_body: Value = serde_json::from_str(&requests[0].body).expect("patch body");
        assert_eq!(patch_body, patch);
        assert_eq!(
            requests[0].headers.get("x-peer-id").map(String::as_str),
            Some("hubbot")
        );
    }

    #[tokio::test]
    async fn delete_schedule_uses_delete_method_on_id_route() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "DELETE");
            assert_eq!(request.path, "/api/schedules/7");
            (200, json!({"ok": true, "deleted_id": 7}))
        })
        .await;

        let deleted = client.delete_schedule(7).await.expect("delete schedule");
        assert_eq!(deleted["deleted_id"], 7);

        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        assert_eq!(requests[0].body, "");
    }

    #[tokio::test]
    async fn status_errors_are_redacted() {
        let secret = TOKEN;
        let (client, _server) = client_and_server(move |_| {
            (
                500,
                json!({"error": format!("broker rejected Bearer {secret}")}),
            )
        })
        .await;
        let error = client.fetch_context().await.expect_err("status error");
        let rendered = error.to_string();
        assert!(!rendered.contains(secret));
        assert!(rendered.contains("‹SECRET_1›"));
    }

    #[tokio::test]
    async fn context_decodes_new_optional_fields_and_stays_backward_compatible() {
        let (client, server) = client_and_server(|_| {
            (
                200,
                json!({
                    "config": {"provider":"none"},
                    "mode": "autonomous",
                    "pending_approvals": [{"id": 7, "title": "배포 승인"}],
                    "hub_settings": {"auto_task_enabled": false},
                    "dossiers": [{"id": 12, "kind": "dossier", "scope": "payments"}],
                    "schedules": [{"id": 7, "bot_id": "bot-1", "theme": "Shipmas 해커톤"}],
                    "memories": [{"id": 2, "kind": "suppression"}],
                    "shared_states": [{"id": 4, "status": "decided"}],
                }),
            )
        })
        .await;

        let context = client.fetch_context().await.expect("context");
        assert_eq!(context.pending_approvals.len(), 1);
        assert_eq!(context.pending_approvals[0]["title"], "배포 승인");
        assert_eq!(context.hub_settings["auto_task_enabled"], false);
        assert_eq!(context.dossiers.len(), 1);
        assert_eq!(context.dossiers[0]["scope"], "payments");
        assert_eq!(context.schedules.len(), 1);
        assert_eq!(context.schedules[0]["theme"], "Shipmas 해커톤");
        assert_eq!(context.memories[0]["kind"], "suppression");
        assert_eq!(context.shared_states[0]["status"], "decided");
        assert_eq!(server.requests().len(), 1);

        // Older broker payloads without the new fields still deserialize.
        let (legacy, _server) =
            client_and_server(|_| (200, json!({"config": {}, "mode": "chat", "memories": []})))
                .await;
        let legacy_context = legacy.fetch_context().await.expect("legacy context");
        assert!(legacy_context.pending_approvals.is_empty());
        assert!(legacy_context.shared_states.is_empty());
        assert_eq!(legacy_context.hub_settings, Value::Null);
        assert!(legacy_context.dossiers.is_empty());
        assert!(legacy_context.schedules.is_empty());
    }

    #[tokio::test]
    async fn context_decodes_recent_cross_room_activity_and_defaults_when_absent() {
        let (client, _server) = client_and_server(|_| {
            (
                200,
                json!({
                    "config": {},
                    "mode": "chat",
                    "recent_cross_room_activity": [{
                        "id": 3,
                        "room_id": "direct:bot-1",
                        "room_label": "리서처",
                        "from_label": "사용자",
                        "text": "진행 공유",
                        "sent_at": "2026-01-01T00:00:00Z"
                    }]
                }),
            )
        })
        .await;
        let context = client.fetch_context().await.expect("context");
        assert_eq!(context.recent_cross_room_activity.len(), 1);
        assert_eq!(
            context.recent_cross_room_activity[0]["room_label"],
            "리서처"
        );

        let legacy: BrokerContext = serde_json::from_value(json!({"config": {}, "mode": "chat"}))
            .expect("legacy payload deserializes");
        assert!(legacy.recent_cross_room_activity.is_empty());
        assert!(
            BrokerContext::default()
                .recent_cross_room_activity
                .is_empty()
        );
    }

    #[tokio::test]
    async fn read_room_messages_delta_cursor_keeps_legacy_url_and_appends_since_id() {
        let (client, server) = client_and_server(|_| {
            (
                200,
                json!({
                    "messages": [{"id": 42, "room_id": "direct:bot-1"}],
                    "has_more": false,
                    "next_before_id": null,
                    "next_since_id": 42,
                    "latest_id": 50
                }),
            )
        })
        .await;

        let page = client
            .read_room_messages("direct:bot-1", Some(15), None)
            .await
            .expect("legacy page");
        assert_eq!(page.next_since_id, Some(42));
        assert_eq!(page.latest_id, Some(50));

        let delta = client
            .read_room_messages("direct:bot-1", Some(15), Some(41))
            .await
            .expect("delta page");
        assert_eq!(delta.next_since_id, Some(42));
        assert_eq!(delta.latest_id, Some(50));

        let paths: Vec<String> = server
            .requests()
            .into_iter()
            .map(|request| request.path)
            .collect();
        assert_eq!(
            paths,
            vec![
                "/api/rooms/direct%3Abot-1/messages?limit=15".to_owned(),
                "/api/rooms/direct%3Abot-1/messages?limit=15&since_id=41".to_owned()
            ]
        );
    }

    #[tokio::test]
    async fn search_messages_hits_broker_fts5_route_with_query_params() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "GET");
            assert!(request.path.starts_with("/api/hubbot/rooms/search?"),
                "unexpected path: {}", request.path);
            (
                200,
                json!({
                    "ok": true,
                    "hits": [
                        {"id": 3928, "room_id": "direct:hubbot", "from_name": "헌터", "text": "마이그레이션 80% 완료", "sent_at": "2026-01-01T00:00:00Z"},
                        {"id": 3926, "room_id": "direct:hubbot", "from_name": "헌터", "text": "마이그레이션 시작", "sent_at": "2025-12-31T00:00:00Z"}
                    ]
                }),
            )
        })
        .await;

        let hits = client
            .search_messages(
                "마이그레이션",
                Some("direct:hubbot"),
                Some("bot-1"),
                Some(48),
                Some(5),
            )
            .await
            .expect("search hits");
        assert_eq!(hits.len(), 2);
        assert_eq!(hits[0]["id"], 3928);
        assert_eq!(hits[0]["from_name"], "헌터");
        assert_eq!(hits[1]["text"], "마이그레이션 시작");

        let path = &server.requests()[0].path;
        assert!(
            path.contains("q=%EB%A7%88%EC%9D%B4%EA%B7%B8%EB%A0%88%EC%9D%B4%EC%85%98"),
            "path: {path}"
        );
        assert!(path.contains("room_id=direct%3Ahubbot"), "path: {path}");
        assert!(path.contains("from_id=bot-1"), "path: {path}");
        assert!(path.contains("since_hours=48"), "path: {path}");
        assert!(path.contains("limit=5"), "path: {path}");
    }

    #[tokio::test]
    async fn self_audit_and_update_hub_settings_use_expected_routes() {
        let (client, server) =
            client_and_server(
                |request| match (request.method.as_str(), request.path.as_str()) {
                    ("GET", "/api/hubbot/internal/self-audit") => (
                        200,
                        json!({"ok": true, "drift": [{"kind": "stale_dossier", "count": 3}]}),
                    ),
                    ("POST", "/api/hubbot/internal/settings") => {
                        let body: Value =
                            serde_json::from_str(&request.body).expect("settings body");
                        assert_eq!(body["auto_task_enabled"], true);
                        assert_eq!(body["hide_completed_rooms"], false);
                        (200, json!({"ok": true, "auto_task_enabled": true}))
                    }
                    _ => (404, json!({"ok": false})),
                },
            )
            .await;

        let audit = client.self_audit().await.expect("self audit");
        assert_eq!(audit["drift"][0]["kind"], "stale_dossier");

        let settings = client
            .update_hub_settings(json!({"auto_task_enabled": true, "hide_completed_rooms": false}))
            .await
            .expect("update settings");
        assert_eq!(settings["auto_task_enabled"], true);

        let requests = server.requests();
        assert_eq!(requests.len(), 2);
        assert_eq!(requests[0].method, "GET");
        assert_eq!(requests[0].path, "/api/hubbot/internal/self-audit");
        assert_eq!(requests[1].method, "POST");
        assert_eq!(requests[1].path, "/api/hubbot/internal/settings");
    }

    #[tokio::test]
    async fn coo_room_and_host_routes_use_expected_methods_paths_and_bodies() {
        let (client, server) = client_and_server(|request| {
            let response = match (request.method.as_str(), request.path.as_str()) {
                ("GET", "/api/peers") => json!({
                    "peers": [
                        {"id": "host-1", "kind": "openbot-host", "status": "online", "agents": []}
                    ]
                }),
                ("POST", "/api/peers") => json!({"id": "bot-3", "ok": true}),
                ("POST", "/api/hosts/host%201/cli-bots") => {
                    json!({"ok": true, "host_id": "host 1", "desired_cli_bots": []})
                }
                ("PATCH", "/api/rooms/grp%3Aops") => {
                    json!({"id": "grp:ops", "name": "신규 오퍼스", "members": ["bot-1"]})
                }
                ("DELETE", "/api/rooms/grp%3Aold") => json!({"ok": true, "id": "grp:old"}),
                _ => json!({"ok": true}),
            };
            (
                if response["ok"].as_bool().unwrap_or(true) {
                    200
                } else {
                    500
                },
                response,
            )
        })
        .await;

        let peers = client.list_peers().await.expect("list peers");
        assert_eq!(peers.len(), 1);
        assert_eq!(peers[0]["kind"], "openbot-host");

        let body = json!({
            "alias": "researcher",
            "kind": "openbot",
            "host_id": "host 1",
            "agent_id": "agent-7"
        });
        let created = client.create_peer(&body).await.expect("create peer");
        assert_eq!(created["id"], "bot-3");

        let cli_bot = json!({
            "action": "upsert",
            "bot": {"alias": "researcher", "cli": "claude"}
        });
        let upserted = client
            .upsert_host_cli_bot("host 1", &cli_bot)
            .await
            .expect("upsert cli bot");
        assert_eq!(upserted["host_id"], "host 1");

        let patch = json!({"name": "신규 오퍼스", "members": ["bot-1"]});
        let patched = client
            .update_room("grp:ops", &patch)
            .await
            .expect("patch room");
        assert_eq!(patched["name"], "신규 오퍼스");

        let deleted = client.delete_room("grp:old").await.expect("delete room");
        assert_eq!(deleted["id"], "grp:old");

        let requests = server.requests();
        let routes: Vec<(&str, &str)> = requests
            .iter()
            .map(|request| (request.method.as_str(), request.path.as_str()))
            .collect();
        assert_eq!(
            routes,
            vec![
                ("GET", "/api/peers"),
                ("POST", "/api/peers"),
                ("POST", "/api/hosts/host%201/cli-bots"),
                ("PATCH", "/api/rooms/grp%3Aops"),
                ("DELETE", "/api/rooms/grp%3Aold"),
            ]
        );
        let peer_body: Value = serde_json::from_str(&requests[1].body).expect("peer body");
        assert_eq!(peer_body, body);
        let cli_body: Value = serde_json::from_str(&requests[2].body).expect("cli bot body");
        assert_eq!(cli_body, cli_bot);
        let patch_body: Value = serde_json::from_str(&requests[3].body).expect("patch body");
        assert_eq!(patch_body, patch);
        assert_eq!(requests[4].body, "");
    }

    #[tokio::test]
    async fn hidden_task_room_routes_round_trip_the_preference_payload() {
        let (client, server) = client_and_server(|request| {
            let response = match (request.method.as_str(), request.path.as_str()) {
                ("GET", "/api/rooms/hidden") => {
                    json!({"ok": true, "hidden_room_ids": ["task:7"], "auto_hide_completed": false})
                }
                ("PUT", "/api/rooms/hidden") => json!({
                    "ok": true,
                    "hidden_room_ids": ["task:7", "task:8"],
                    "auto_hide_completed": false,
                }),
                ("POST", "/api/rooms/hide-completed") => json!({
                    "ok": true,
                    "added_count": 2,
                    "hidden_room_ids": ["task:7", "task:8"],
                    "auto_hide_completed": false,
                }),
                _ => json!({"ok": false}),
            };
            (200, response)
        })
        .await;

        let current = client.get_hidden_task_rooms().await.expect("get hidden");
        assert_eq!(current["hidden_room_ids"], json!(["task:7"]));

        let next = json!({"hidden_room_ids": ["task:7", "task:8"]});
        let updated = client
            .set_hidden_task_rooms(&next)
            .await
            .expect("set hidden");
        assert_eq!(updated["hidden_room_ids"], json!(["task:7", "task:8"]));

        let hidden = client
            .hide_completed_task_rooms()
            .await
            .expect("hide completed");
        assert_eq!(hidden["added_count"], 2);

        let requests = server.requests();
        assert_eq!(
            requests
                .iter()
                .map(|request| (request.method.as_str(), request.path.as_str()))
                .collect::<Vec<_>>(),
            vec![
                ("GET", "/api/rooms/hidden"),
                ("PUT", "/api/rooms/hidden"),
                ("POST", "/api/rooms/hide-completed"),
            ]
        );
        let put_body: Value = serde_json::from_str(&requests[1].body).expect("put body");
        assert_eq!(put_body, next);
        assert_eq!(requests[2].body, "{}");
    }

    #[tokio::test]
    async fn probe_paths() {
        let (client, server) = client_and_server(|_| (200, serde_json::json!({"ok": true}))).await;
        client
            .update_room("grp:ops", &serde_json::json!({}))
            .await
            .unwrap();
        client.delete_room("grp:ops").await.unwrap();
        for r in server.requests() {
            println!("PATH: {} {}", r.method, r.path);
        }
    }
    #[test]
    fn rejects_non_loopback_base_urls() {
        assert!(matches!(
            BrokerClient::new("https://example.com", TOKEN),
            Err(BrokerError::NonLoopbackBaseUrl)
        ));
    }

    #[test]
    fn current_time_block_prefers_broker_formatted_time_and_falls_back_to_utc() {
        let with_time = serde_json::from_value::<BrokerContext>(json!({
            "config": {},
            "current_time": {
                "iso_utc": "2026-02-03T01:02:03Z",
                "timezone": "America/New_York",
                "formatted": "2026-02-02 (Mon) 20:02 EST (-05:00)"
            }
        }))
        .expect("context with current_time");
        let block = with_time.formatted_current_time_block();
        assert!(block.starts_with("[현재 기준 시각] 2026-02-02 (Mon) 20:02 EST (-05:00)"));
        assert!(block.contains("사용자 기준 시각"));

        let without_time =
            serde_json::from_value::<BrokerContext>(json!({"config": {}})).expect("context");
        let fallback = without_time.formatted_current_time_block();
        assert!(fallback.starts_with("[현재 기준 시각] "));
        assert!(fallback.contains(" UTC (+00:00) "));
        assert!(!fallback.contains("Asia/Seoul"));
        assert!(!fallback.contains("사용자 기준 시각·날짜"));
    }

    #[test]
    fn effective_user_timezone_prefers_current_time_then_resolved_then_user() {
        let from_current_time = serde_json::from_value::<BrokerContext>(json!({
            "config": {"user_timezone": "Europe/Berlin", "resolved_timezone": "Europe/Berlin"},
            "current_time": {"timezone": "America/New_York", "formatted": "now"}
        }))
        .expect("context");
        assert_eq!(
            from_current_time.effective_user_timezone(),
            Some("America/New_York".to_owned())
        );

        let from_config = serde_json::from_value::<BrokerContext>(json!({
            "config": {"user_timezone": "Europe/Berlin", "resolved_timezone": "Europe/Paris"}
        }))
        .expect("context");
        assert_eq!(
            from_config.effective_user_timezone(),
            Some("Europe/Paris".to_owned())
        );

        let user_only = serde_json::from_value::<BrokerContext>(json!({
            "config": {"user_timezone": "Europe/Berlin"}
        }))
        .expect("context");
        assert_eq!(
            user_only.effective_user_timezone(),
            Some("Europe/Berlin".to_owned())
        );

        let empty = BrokerContext::default();
        assert_eq!(empty.effective_user_timezone(), None);
    }

    #[tokio::test]
    async fn run_routine_now_overrides_short_client_timeout_and_handles_202_and_200() {
        use std::sync::Mutex;
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        use tokio::net::TcpListener;

        let listener = TcpListener::bind("127.0.0.1:0")
            .await
            .expect("bind delayed listener");
        let addr = listener.local_addr().expect("delayed listener addr");
        let recorded_bodies = Arc::new(Mutex::new(Vec::<(String, String, String)>::new()));
        let seen = Arc::clone(&recorded_bodies);
        let run_calls = Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let calls = Arc::clone(&run_calls);

        let server_task = tokio::spawn(async move {
            loop {
                let Ok((mut socket, _)) = listener.accept().await else {
                    continue;
                };
                let seen = Arc::clone(&seen);
                let calls = Arc::clone(&calls);
                tokio::spawn(async move {
                    let mut buf = vec![0_u8; 4096];
                    let mut raw = Vec::new();
                    let mut header_end = None;
                    for _ in 0..32 {
                        let Ok(read) = socket.read(&mut buf).await else {
                            return;
                        };
                        if read == 0 {
                            break;
                        }
                        raw.extend_from_slice(&buf[..read]);
                        header_end = raw.windows(4).position(|window| window == b"\r\n\r\n");
                        if let Some(end) = header_end {
                            let head = String::from_utf8_lossy(&raw[..end]);
                            let content_len = head
                                .lines()
                                .find_map(|line| {
                                    let (k, v) = line.split_once(':')?;
                                    k.eq_ignore_ascii_case("content-length")
                                        .then(|| v.trim().parse::<usize>().ok())
                                        .flatten()
                                })
                                .unwrap_or(0);
                            if raw.len() >= end + 4 + content_len {
                                break;
                            }
                        }
                    }
                    let Some(end) = header_end else {
                        return;
                    };
                    let head = String::from_utf8_lossy(&raw[..end]).to_string();
                    let mut parts = head.lines().next().unwrap_or_default().split_whitespace();
                    let method = parts.next().unwrap_or_default().to_owned();
                    let path = parts.next().unwrap_or_default().to_owned();
                    let body = String::from_utf8_lossy(&raw[end + 4..]).to_string();
                    seen.lock()
                        .expect("recorded lock")
                        .push((method.clone(), path.clone(), body));

                    // Delay longer than the 50ms client default timeout.
                    tokio::time::sleep(Duration::from_millis(150)).await;

                    let (status, reason, payload) = if path == "/api/hubbot/routines/4/run" {
                        let attempt = calls.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                        if attempt == 0 {
                            (
                                202,
                                "Accepted",
                                json!({
                                    "ok": true,
                                    "queued": true,
                                    "routine_id": 4,
                                    "title": "아침 브리핑",
                                }),
                            )
                        } else {
                            (
                                200,
                                "OK",
                                json!({
                                    "ok": true,
                                    "routine": {"id": 4, "title": "아침 브리핑"},
                                    "run": {"status": "ok"},
                                }),
                            )
                        }
                    } else {
                        (200, "OK", json!({"routines": []}))
                    };
                    let body_str = serde_json::to_string(&payload).expect("serialize");
                    let response = format!(
                        "HTTP/1.1 {status} {reason}\r\ncontent-type: application/json\r\ncontent-length: {}\r\nconnection: close\r\n\r\n{body_str}",
                        body_str.len()
                    );
                    let _ = socket.write_all(response.as_bytes()).await;
                });
            }
        });

        let short_http = reqwest::Client::builder()
            .timeout(Duration::from_millis(50))
            .build()
            .expect("short client");
        let client = BrokerClient::with_client(format!("http://{addr}"), TOKEN, short_http)
            .expect("broker client")
            .with_routine_run_timeout(Duration::from_secs(2));

        // Regular calls inherit the 50ms default timeout and fail against the 150ms server.
        assert!(matches!(
            client.list_routines().await,
            Err(BrokerError::Transport(_))
        ));

        // Making a decision card waits for the hub's look at earlier answers.
        client
            .create_decision_card(&CreateDecisionCardRequest::default())
            .await
            .expect("a slow answer still counts");

        // run_routine_now overrides the client default timeout, sends {"async": true},
        // and accepts both 202 queued and 200 legacy synchronous responses.
        let queued = client
            .run_routine_now(4)
            .await
            .expect("202 queued run should succeed past 50ms client default");
        assert_eq!(queued["ok"], json!(true));
        assert_eq!(queued["queued"], json!(true));
        assert_eq!(queued["routine_id"], json!(4));
        assert_eq!(queued["title"], json!("아침 브리핑"));

        let legacy_sync = client
            .run_routine_now(4)
            .await
            .expect("200 sync run should succeed past 50ms client default");
        assert_eq!(legacy_sync["ok"], json!(true));
        assert_eq!(legacy_sync["run"]["status"], json!("ok"));

        let run_requests: Vec<Value> = recorded_bodies
            .lock()
            .expect("recorded lock")
            .iter()
            .filter(|(method, path, _)| method == "POST" && path == "/api/hubbot/routines/4/run")
            .map(|(_, _, body)| serde_json::from_str(body).expect("run body json"))
            .collect();
        assert_eq!(run_requests.len(), 2);
        for req_body in run_requests {
            assert_eq!(req_body, json!({"async": true}));
        }

        server_task.abort();
    }

    #[tokio::test]
    async fn mission_and_scheduler_endpoints_send_json_bodies_and_decode_responses() {
        let server = MockHttpServer::start(|request| {
            match (request.method.as_str(), request.path.as_str()) {
                ("GET", "/api/hubbot/missions") => (
                    200,
                    json!({
                        "ok": true,
                        "missions": [{"id": 7, "title": "배포 점검", "status": "draft"}]
                    }),
                ),
                ("POST", "/api/hubbot/missions") => (
                    201,
                    json!({
                        "ok": true,
                        "mission": {"id": 8, "title": "새 미션", "status": "draft", "steps": []}
                    }),
                ),
                ("POST", "/api/hubbot/missions/8/launch") => (
                    200,
                    json!({
                        "ok": true,
                        "mission": {"id": 8, "title": "새 미션", "status": "running"}
                    }),
                ),
                ("POST", "/api/hubbot/internal/routines/claim-due") => (
                    200,
                    json!({
                        "ok": true,
                        "mode": "autonomous",
                        "routines": [{"id": 11, "title": "정기 점검"}],
                        "claim_tokens": {"11": "claim-token-11"},
                        "config": {"provider": "openai", "model": "gpt-test", "temperature": 0.2}
                    }),
                ),
                ("POST", "/api/hubbot/internal/routines/11/record-run") => (
                    200,
                    json!({
                        "ok": true,
                        "routine": {"id": 11, "run_count": 1},
                        "run": {"status": "ok", "notified": true}
                    }),
                ),
                _ => (404, json!({"ok": false, "error": "not_found"})),
            }
        })
        .await;

        let client = BrokerClient::new(&server.base_url, TOKEN).expect("broker client");

        let listed = client.list_missions().await.expect("list_missions");
        assert_eq!(listed["missions"][0]["id"], json!(7));

        let created = client
            .create_mission(&json!({"goal": "서비스 점검", "auto_plan": true}))
            .await
            .expect("create_mission");
        assert_eq!(created["mission"]["id"], json!(8));

        let launched = client.launch_mission(8).await.expect("launch_mission");
        assert_eq!(launched["mission"]["status"], json!("running"));

        let claimed = client
            .claim_due_routines(2, &["renew-token".to_owned()])
            .await
            .expect("claim_due_routines");
        assert!(claimed.ok);
        assert_eq!(claimed.mode, "autonomous");
        assert_eq!(claimed.routines.len(), 1);
        assert_eq!(claimed.routines[0]["id"], json!(11));
        assert_eq!(
            claimed.claim_tokens.get("11").map(String::as_str),
            Some("claim-token-11")
        );
        assert_eq!(
            claimed.config.as_ref().map(|c| c.model.as_str()),
            Some("gpt-test")
        );

        let recorded = client
            .record_routine_run(
                11,
                &json!({
                    "trigger": "schedule",
                    "status": "ok",
                    "notified": true,
                    "actions": ["list_missions"],
                    "summary": "완료",
                    "started_at": 1000,
                    "finished_at": 2000
                }),
            )
            .await
            .expect("record_routine_run");
        assert_eq!(recorded["ok"], json!(true));
        assert_eq!(recorded["run"]["status"], json!("ok"));

        let reqs = server.requests();
        assert_eq!(reqs.len(), 5);
        for post_req in &reqs[1..] {
            assert_eq!(post_req.method, "POST");
            assert!(
                post_req
                    .headers
                    .get("content-type")
                    .is_some_and(|ct| ct.contains("application/json")),
                "expected application/json header on {}: {:?}",
                post_req.path,
                post_req.headers
            );
            assert!(
                serde_json::from_str::<Value>(&post_req.body).is_ok(),
                "expected valid JSON body on {}: {}",
                post_req.path,
                post_req.body
            );
        }
        assert_eq!(
            serde_json::from_str::<Value>(&reqs[2].body).expect("launch json"),
            json!({})
        );
        assert_eq!(
            serde_json::from_str::<Value>(&reqs[3].body).expect("claim json"),
            json!({"max_concurrency": 2, "renew_claim_tokens": ["renew-token"]})
        );
    }
    #[tokio::test]
    async fn cancel_mission_sends_empty_json_and_decode_response() {
        let server = MockHttpServer::start(|request| {
            match (request.method.as_str(), request.path.as_str()) {
                ("POST", "/api/hubbot/missions/8/cancel") => (
                    200,
                    json!({
                        "ok": true,
                        "mission": {"id": 8, "title": "새 미션", "status": "cancelled"}
                    }),
                ),
                _ => (404, json!({"ok": false, "error": "not_found"})),
            }
        })
        .await;
        let client = BrokerClient::new(&server.base_url, TOKEN).expect("broker client");

        let cancelled = client.cancel_mission(8).await.expect("cancel_mission");
        assert_eq!(cancelled["mission"]["status"], json!("cancelled"));
        let reqs = server.requests();
        assert_eq!(reqs.len(), 1);
        assert_eq!(reqs[0].method, "POST");
        assert_eq!(reqs[0].path, "/api/hubbot/missions/8/cancel");
        assert_eq!(
            serde_json::from_str::<Value>(&reqs[0].body).expect("cancel json"),
            json!({})
        );
    }

    #[tokio::test]
    async fn cancel_mission_surfaces_http_failure() {
        let server = MockHttpServer::start(|request| {
            match (request.method.as_str(), request.path.as_str()) {
                ("POST", "/api/hubbot/missions/8/cancel") => {
                    (500, json!({"ok": false, "error": "broker_failed"}))
                }
                _ => (404, json!({"ok": false, "error": "not_found"})),
            }
        })
        .await;
        let client = BrokerClient::new(&server.base_url, TOKEN).expect("broker client");

        let error = client
            .cancel_mission(8)
            .await
            .expect_err("cancel_mission failure");
        assert!(error.to_string().contains("500"), "{error}");
    }

    #[test]
    fn broker_context_deserializes_with_and_without_hub_version_and_capabilities() {
        let legacy: BrokerContext = serde_json::from_value(json!({
            "config": {"provider": "z.ai", "model": "glm-5.3"},
            "mode": "autonomous"
        }))
        .expect("legacy broker context");
        assert_eq!(legacy.hub_version, None);
        assert_eq!(legacy.hub_capabilities, None);
        assert_eq!(BrokerContext::default().hub_version, None);
        assert_eq!(BrokerContext::default().hub_capabilities, None);

        let modern: BrokerContext = serde_json::from_value(json!({
            "config": {"provider": "z.ai", "model": "glm-5.3"},
            "mode": "autonomous",
            "hub_version": "0.9.42",
            "hub_capabilities": {
                "direct_peer_routes": ["GET /shared-states", "POST /shared-states"],
                "features": ["shared_states_ssot", "unified_schedule_sync"]
            }
        }))
        .expect("modern broker context");
        assert_eq!(modern.hub_version.as_deref(), Some("0.9.42"));
        assert_eq!(
            modern
                .hub_capabilities
                .as_ref()
                .and_then(|caps| caps.get("features"))
                .and_then(Value::as_array)
                .map(Vec::len),
            Some(2)
        );
    }

    #[test]
    fn broker_context_deserializes_onboarding_status_and_defaults_when_omitted() {
        let legacy: BrokerContext =
            serde_json::from_value(json!({"config": {}, "mode": "autonomous"}))
                .expect("legacy broker context");
        assert_eq!(legacy.onboarding_status, None);
        assert_eq!(BrokerContext::default().onboarding_status, None);

        let modern: BrokerContext = serde_json::from_value(json!({
            "config": {},
            "mode": "autonomous",
            "onboarding_status": {"next_step": "first_room", "completed_count": 2, "total_steps": 5}
        }))
        .expect("modern broker context");
        assert_eq!(
            modern
                .onboarding_status
                .as_ref()
                .and_then(|status| status.get("next_step"))
                .and_then(Value::as_str),
            Some("first_room")
        );
    }

    #[tokio::test]
    async fn shared_states_client_lists_with_encoded_query_and_records_payload() {
        let (client, server) =
            client_and_server(
                |request| match (request.method.as_str(), request.path.as_str()) {
                    ("GET", path) if path.starts_with("/api/shared-states") => (
                        200,
                        json!({
                            "states": [{"id": 11, "topic": "배포", "status": "decided"}],
                            "count": 1
                        }),
                    ),
                    ("POST", "/api/shared-states") => (
                        201,
                        json!({
                            "state": {"id": 12, "topic": "배포", "status": "decided"},
                            "superseded_count": 1
                        }),
                    ),
                    _ => (404, json!({"ok": false})),
                },
            )
            .await;

        let listed = client
            .list_shared_states(&[
                ("active_only".to_owned(), "1".to_owned()),
                ("topic".to_owned(), "배포 계획".to_owned()),
                ("limit".to_owned(), "10".to_owned()),
            ])
            .await
            .expect("list_shared_states");
        assert_eq!(listed["count"], json!(1));

        let recorded = client
            .record_shared_state(&json!({
                "topic": "배포",
                "summary": "v0.9.42 확정",
                "status": "decided"
            }))
            .await
            .expect("record_shared_state");
        assert_eq!(recorded["state"]["id"], json!(12));

        let reqs = server.requests();
        assert_eq!(reqs.len(), 2);
        assert_eq!(reqs[0].method, "GET");
        assert!(
            reqs[0].path.starts_with("/api/shared-states?"),
            "{}",
            reqs[0].path
        );
        assert!(reqs[0].path.contains("active_only=1"), "{}", reqs[0].path);
        assert!(reqs[0].path.contains("limit=10"), "{}", reqs[0].path);
        assert!(
            reqs[0].path.contains("topic=%EB%B0%B0%ED%8F%AC"),
            "query must be URL-encoded: {}",
            reqs[0].path
        );
        assert_eq!(reqs[1].method, "POST");
        assert_eq!(reqs[1].path, "/api/shared-states");
        assert_eq!(
            serde_json::from_str::<Value>(&reqs[1].body).expect("post body"),
            json!({
                "topic": "배포",
                "summary": "v0.9.42 확정",
                "status": "decided"
            })
        );
    }

    #[tokio::test]
    async fn report_hubbot_defect_posts_payload_with_bearer_auth() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "POST");
            assert_eq!(request.path, "/api/hubbot/internal/report-defect");
            (201, json!({"ok": true, "issue": 4431}))
        })
        .await;

        client
            .report_hubbot_defect(
                "hubbot-tool-error",
                "upsert_bot_schedule",
                "upsert_bot_schedule rejected invalid task_id",
                "broker returned HTTP 422: task_id 443 does not exist",
            )
            .await
            .expect("defect report accepted");

        let recorded = server.requests();
        assert_eq!(recorded.len(), 1);
        assert_eq!(
            recorded[0].headers.get("authorization").map(String::as_str),
            Some(format!("Bearer {TOKEN}").as_str())
        );
        let body: Value = serde_json::from_str(&recorded[0].body).expect("defect body");
        assert_eq!(
            body,
            json!({
                "source": "hubbot-tool-error",
                "tool_name": "upsert_bot_schedule",
                "summary": "upsert_bot_schedule rejected invalid task_id",
                "detail": "broker returned HTTP 422: task_id 443 does not exist",
            })
        );
    }

    #[tokio::test]
    async fn report_hubbot_defect_fails_quietly_on_404_from_older_broker() {
        let (client, server) =
            client_and_server(|_| (404, json!({"error": "unknown endpoint"}))).await;

        let result = client
            .report_hubbot_defect(
                "hubbot-target-unknown",
                "send_message_to_bot",
                "target bot missing from roster",
                "detail",
            )
            .await;

        // Fail-quiet contract: the error is returned (not panicked, not
        // retried) so the call site can simply drop it and keep the user
        // turn alive. An older broker without the endpoint answers 404.
        let error = result.expect_err("404 must surface as a plain Err");
        assert!(error.contains("404"), "unexpected error text: {error}");
        assert!(
            !error.contains(TOKEN),
            "error must not leak the bearer token"
        );
        assert_eq!(server.requests().len(), 1);
    }

    #[tokio::test]
    async fn create_report_posts_payload_to_reports_route() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "POST");
            assert_eq!(request.path, "/api/hubbot/reports");
            (
                201,
                json!({
                    "id": 7,
                    "title": "주간 인프라 감사",
                    "open_marker": "[[report:7|주간 인프라 감사]]"
                }),
            )
        })
        .await;

        let payload = json!({
            "title": "주간 인프라 감사",
            "summary": "구버전 1대, 오프라인 0대",
            "body_md": "# 주간 인프라 감사\n- 구버전 1대",
            "category": "감사",
            "room_id": "direct:hubbot",
            "task_id": 46
        });
        let response = client
            .create_report(&payload)
            .await
            .expect("report created");

        assert_eq!(response["id"], 7);
        assert_eq!(response["open_marker"], "[[report:7|주간 인프라 감사]]");
        let recorded = server.requests();
        assert_eq!(recorded.len(), 1);
        assert_eq!(
            recorded[0].headers.get("authorization").map(String::as_str),
            Some(format!("Bearer {TOKEN}").as_str())
        );
        let body: Value = serde_json::from_str(&recorded[0].body).expect("report body");
        assert_eq!(body, payload);
    }

    #[tokio::test]
    async fn list_reports_sends_only_non_empty_filters() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "GET");
            assert!(request.path.starts_with("/api/hubbot/reports"));
            (200, json!({"reports": [], "count": 0}))
        })
        .await;

        let response = client
            .list_reports(
                Some("audit"),
                Some("   "),
                Some("direct:hubbot"),
                None,
                Some(20),
            )
            .await
            .expect("report list");
        assert_eq!(response["count"], 0);

        let recorded = server.requests();
        assert_eq!(recorded.len(), 1);
        assert!(recorded[0].path.starts_with("/api/hubbot/reports?"));
        assert!(recorded[0].path.contains("q=audit"));
        assert!(recorded[0].path.contains("room_id=direct%3Ahubbot"));
        assert!(recorded[0].path.contains("limit=20"));
        // Blank and absent filters must never reach the wire.
        assert!(!recorded[0].path.contains("category="));
        assert!(!recorded[0].path.contains("status="));
    }

    #[tokio::test]
    async fn get_report_hits_id_route_and_surfaces_http_failure() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "GET");
            assert_eq!(request.path, "/api/hubbot/reports/9");
            (
                200,
                json!({"id": 9, "title": "장애 회고", "body_md": "# 장애 회고"}),
            )
        })
        .await;

        let response = client.get_report(9).await.expect("report fetch");
        assert_eq!(response["id"], 9);
        assert_eq!(response["title"], "장애 회고");
        assert_eq!(server.requests().len(), 1);

        let (client, server) =
            client_and_server(|_| (404, json!({"error": "report not found"}))).await;
        let error = client
            .get_report(999)
            .await
            .expect_err("missing report must error")
            .to_string();
        assert!(error.contains("404"), "unexpected error text: {error}");
        assert_eq!(server.requests().len(), 1);
    }

    #[tokio::test]
    async fn watcher_methods_use_expected_routes_methods_and_payloads() {
        let (client, server) =
            client_and_server(
                |request| match (request.method.as_str(), request.path.as_str()) {
                    ("POST", "/api/hubbot/watchers") => (
                        201,
                        json!({
                            "id": 7,
                            "name": "릴리스 감시",
                            "url": "https://example.com/releases.json",
                            "enabled": true
                        }),
                    ),
                    ("GET", path) if path.starts_with("/api/hubbot/watchers") => (
                        200,
                        json!({
                            "watchers": [
                                {"id": 7, "name": "릴리스 감시", "enabled": true}
                            ],
                            "count": 1
                        }),
                    ),
                    ("PATCH", "/api/hubbot/watchers/7") => {
                        let body: Value =
                            serde_json::from_str(&request.body).expect("patch watcher body");
                        assert_eq!(body, json!({"enabled": false}));
                        (
                            200,
                            json!({"id": 7, "name": "릴리스 감시", "enabled": false}),
                        )
                    }
                    ("POST", "/api/hubbot/watchers/7/check") => (
                        202,
                        json!({
                            "ok": true,
                            "watcher_id": 7,
                            "changed": false,
                            "checked_at": "2026-12-24T01:02:03Z",
                        }),
                    ),
                    ("DELETE", "/api/hubbot/watchers/7") => {
                        assert_eq!(request.body, "");
                        (200, json!({"ok": true, "deleted_id": 7}))
                    }
                    _ => (404, json!({"ok": false, "error": "not_found"})),
                },
            )
            .await;

        let payload = json!({
            "name": "릴리스 감시",
            "url": "https://example.com/releases.json",
            "kind": "json",
            "json_path": "version",
            "interval_sec": 600,
            "instruction": "새 버전이 보이면 요약해 보고하세요",
            "room_id": "direct:hubbot"
        });
        let created = client
            .create_watcher(&payload)
            .await
            .expect("create watcher");
        assert_eq!(created["id"], 7);

        // Unfiltered list: no `enabled` query parameter on the wire.
        let listed = client.list_watchers(None).await.expect("list watchers");
        assert_eq!(listed["count"], 1);

        let toggled = client
            .update_watcher(7, &json!({ "enabled": false }))
            .await
            .expect("toggle watcher");
        assert_eq!(toggled["enabled"], false);

        let checked = client
            .check_watcher_now(7)
            .await
            .expect("check watcher now");
        assert_eq!(checked["watcher_id"], 7);
        assert_eq!(checked["changed"], false);

        let deleted = client.delete_watcher(7).await.expect("delete watcher");
        assert_eq!(deleted["deleted_id"], 7);

        let requests = server.requests();
        assert_eq!(
            requests
                .iter()
                .map(|request| (request.method.as_str(), request.path.as_str()))
                .collect::<Vec<_>>(),
            vec![
                ("POST", "/api/hubbot/watchers"),
                ("GET", "/api/hubbot/watchers"),
                ("PATCH", "/api/hubbot/watchers/7"),
                ("POST", "/api/hubbot/watchers/7/check"),
                ("DELETE", "/api/hubbot/watchers/7"),
            ]
        );
        let create_body: Value =
            serde_json::from_str(&requests[0].body).expect("create watcher body");
        assert_eq!(create_body, payload);
        let check_body: Value =
            serde_json::from_str(&requests[3].body).expect("check watcher body");
        assert_eq!(check_body, json!({}));
    }

    #[tokio::test]
    async fn list_watchers_sends_enabled_filter_only_when_given() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "GET");
            (200, json!({"watchers": [], "count": 0}))
        })
        .await;

        let listed = client
            .list_watchers(Some(true))
            .await
            .expect("list enabled watchers");
        assert_eq!(listed["count"], 0);
        let listed = client
            .list_watchers(Some(false))
            .await
            .expect("list disabled watchers");
        assert_eq!(listed["count"], 0);

        let requests = server.requests();
        assert_eq!(requests.len(), 2);
        assert!(
            requests[0].path.contains("enabled=true"),
            "path: {}",
            requests[0].path
        );
        assert!(
            requests[1].path.contains("enabled=false"),
            "path: {}",
            requests[1].path
        );
    }

    #[test]
    fn broker_context_deserializes_custom_skills_and_defaults_to_empty() {
        let context = serde_json::from_value::<BrokerContext>(json!({
            "config": {},
            "skills": ["pstack"],
            "custom_skills": [
                {"id": 3, "slug": "weekly-wrap", "name": "주간 정리", "prompt": "p", "enabled": true}
            ]
        }))
        .expect("context with custom skills");
        assert_eq!(context.skills, vec![json!("pstack")]);
        assert_eq!(context.custom_skills.len(), 1);
        assert_eq!(context.custom_skills[0]["slug"], "weekly-wrap");

        let legacy =
            serde_json::from_value::<BrokerContext>(json!({"config": {}})).expect("legacy");
        assert!(legacy.custom_skills.is_empty());
        assert!(BrokerContext::default().custom_skills.is_empty());
    }

    #[tokio::test]
    async fn custom_skill_methods_use_expected_routes_and_payloads() {
        let (client, server) = client_and_server(|request| {
            match (request.method.as_str(), request.path.as_str()) {
                ("GET", "/api/hubbot/skills") => (
                    200,
                    json!({"ok": true, "skills": [], "enabled_skills": [], "custom_skills": []}),
                ),
                ("POST", "/api/hubbot/skills/custom") => (
                    201,
                    json!({"ok": true, "skill": {"id": 4, "slug": "weekly-wrap", "version": 1}}),
                ),
                ("PUT", "/api/hubbot/skills/custom/weekly-wrap") => (
                    200,
                    json!({"ok": true, "skill": {"id": 4, "slug": "weekly-wrap", "version": 2}}),
                ),
                _ => (404, json!({"ok": false, "error": "not_found"})),
            }
        })
        .await;

        let listed = client.list_hubbot_skills().await.expect("list skills");
        assert_eq!(listed["ok"], true);
        let created = client
            .create_custom_skill(
                "weekly-wrap",
                "주간 정리",
                None,
                "금요일 정리 절차",
                Some(true),
            )
            .await
            .expect("create custom skill");
        let CustomSkillWriteOutcome::Ok(created) = created else {
            panic!("expected created skill payload");
        };
        assert_eq!(created["skill"]["version"], 1);
        let updated = client
            .update_custom_skill("weekly-wrap", None, Some("ops"), Some("개선된 절차"), None)
            .await
            .expect("update custom skill");
        let CustomSkillWriteOutcome::Ok(updated) = updated else {
            panic!("expected updated skill payload");
        };
        assert_eq!(updated["skill"]["version"], 2);

        let requests = server.requests();
        assert_eq!(requests.len(), 3);
        let create_body: Value = serde_json::from_str(&requests[1].body).expect("create body");
        assert_eq!(
            create_body,
            json!({"slug": "weekly-wrap", "name": "주간 정리", "prompt": "금요일 정리 절차", "enabled": true})
        );
        let update_body: Value = serde_json::from_str(&requests[2].body).expect("update body");
        assert_eq!(
            update_body,
            json!({"category": "ops", "prompt": "개선된 절차"})
        );
    }

    #[tokio::test]
    async fn update_custom_skill_percent_encodes_untrusted_identifier() {
        let (client, server) = client_and_server(|_| (200, json!({"ok": true}))).await;
        client
            .update_custom_skill(
                "../../internal/settings?x=1#y",
                None,
                None,
                None,
                Some(false),
            )
            .await
            .expect("update with hostile id");
        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        assert_eq!(requests[0].method, "PUT");
        assert_eq!(
            requests[0].path,
            "/api/hubbot/skills/custom/..%2F..%2Finternal%2Fsettings%3Fx%3D1%23y"
        );
        for hostile in ["", "  ", ".", ".."] {
            let error = client
                .update_custom_skill(hostile, Some("n"), None, None, None)
                .await
                .expect_err("dot or empty identifiers must be rejected locally");
            assert!(
                matches!(error, BrokerError::Encode(_)),
                "{hostile:?}: {error}"
            );
        }
        assert_eq!(
            server.requests().len(),
            1,
            "rejected ids never hit the wire"
        );
    }

    #[tokio::test]
    async fn get_manual_note_decodes_numeric_timestamps_and_never_crosses_topics() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "GET");
            if request.path.contains("topic=cli") {
                (
                    200,
                    json!({
                        "hub_version": "0.9.0",
                        "notes": [{
                            "id": 1,
                            "topic": "overview",
                            "note": "wrong topic note",
                            "evidence": "wrong topic evidence",
                            "hub_version": "0.9.0",
                            "revision_ms": 1000,
                            "created_at": 900,
                            "updated_at": 1000
                        }]
                    }),
                )
            } else if request.path.contains("topic=herdr") {
                (
                    200,
                    json!({
                        "hub_version": "0.9.0",
                        "notes": [{
                            "id": 2,
                            "topic": "Herdr",
                            "note": "right topic note",
                            "evidence": "verified evidence",
                            "hub_version": "0.9.0",
                            "revision_ms": 1700000000123_i64,
                            "created_at": 1700000000000_i64,
                            "updated_at": 1700000000123_i64
                        }]
                    }),
                )
            } else {
                (404, json!({"error": "not_found"}))
            }
        })
        .await;

        let cli = client.get_manual_note("cli").await.expect("cli fetch");
        assert_eq!(cli.hub_version, "0.9.0");
        assert!(
            cli.note.is_none(),
            "a note from another topic must never be returned as a fallback"
        );

        let herdr = client.get_manual_note("herdr").await.expect("herdr fetch");
        let note = herdr.note.expect("matching note");
        assert_eq!(note.topic, "Herdr");
        assert_eq!(note.revision_ms, 1_700_000_000_123);
        assert_eq!(note.created_at, 1_700_000_000_000);
        assert_eq!(note.updated_at, 1_700_000_000_123);

        let missing = client
            .get_manual_note("troubleshooting")
            .await
            .expect("404 is a clean no-note result");
        assert!(missing.hub_version.is_empty());
        assert!(missing.note.is_none());
        assert_eq!(server.requests().len(), 3);
    }

    #[tokio::test]
    async fn put_manual_note_decodes_numeric_ok_conflict_and_rejected() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "PUT");
            let body: Value = serde_json::from_str(&request.body).expect("put body");
            let note = body["note"].as_str().unwrap_or_default();
            if note == "create-ok" {
                (
                    200,
                    json!({
                        "note": {
                            "id": 10,
                            "topic": "cli",
                            "note": "create-ok",
                            "evidence": "verified evidence",
                            "hub_version": "0.9.0",
                            "revision_ms": 1700000000200_i64,
                            "created_at": 1700000000200_i64,
                            "updated_at": 1700000000200_i64
                        }
                    }),
                )
            } else if note == "conflict" {
                (
                    409,
                    json!({
                        "error": "manual_note_conflict",
                        "existing": {
                            "id": 9,
                            "topic": "cli",
                            "note": "stale note",
                            "evidence": "stale evidence",
                            "hub_version": "0.9.0",
                            "revision_ms": 1700000000100_i64,
                            "created_at": 1700000000000_i64,
                            "updated_at": 1700000000100_i64
                        }
                    }),
                )
            } else {
                (
                    422,
                    json!({"error": "note_contains_secret_or_pii", "message": "rejected"}),
                )
            }
        })
        .await;

        let outcome = client
            .put_manual_note("cli", "create-ok", "verified evidence", None)
            .await
            .expect("put ok");
        match outcome {
            ManualNoteWriteOutcome::Ok(note) => {
                assert_eq!(note.id, json!(10));
                assert_eq!(note.revision_ms, 1_700_000_000_200);
                assert_eq!(note.created_at, 1_700_000_000_200);
                assert_eq!(note.updated_at, 1_700_000_000_200);
            }
            other => panic!("expected Ok, got {other:?}"),
        }

        let outcome = client
            .put_manual_note(
                "cli",
                "conflict",
                "verified evidence",
                Some(1_700_000_000_050),
            )
            .await
            .expect("409 is an expected outcome");
        match outcome {
            ManualNoteWriteOutcome::Conflict(Some(existing)) => {
                assert_eq!(existing.note, "stale note");
                assert_eq!(existing.revision_ms, 1_700_000_000_100);
                assert_eq!(existing.created_at, 1_700_000_000_000);
                assert_eq!(existing.updated_at, 1_700_000_000_100);
            }
            other => panic!("expected Conflict(Some), got {other:?}"),
        }

        let outcome = client
            .put_manual_note("cli", "rejected", "verified evidence", None)
            .await
            .expect("422 is an expected outcome");
        assert_eq!(
            outcome,
            ManualNoteWriteOutcome::Rejected("note_contains_secret_or_pii".to_owned())
        );

        let recorded = server.requests();
        assert_eq!(recorded.len(), 3);
        let conflict_body: Value = serde_json::from_str(&recorded[1].body).expect("body");
        assert_eq!(
            conflict_body["expected_revision_ms"],
            json!(1_700_000_000_050_i64)
        );
    }

    #[tokio::test]
    async fn delete_manual_note_decodes_numeric_deactivated_and_conflict() {
        let (client, server) = client_and_server(|request| {
            assert_eq!(request.method, "DELETE");
            if request.path.contains("expected_revision_ms=42") {
                (
                    200,
                    json!({"ok": true, "deactivated": true, "topic": "cli"}),
                )
            } else {
                (
                    409,
                    json!({
                        "error": "manual_note_conflict",
                        "existing": {
                            "id": 7,
                            "topic": "cli",
                            "note": "current note",
                            "evidence": "current evidence",
                            "hub_version": "0.9.0",
                            "revision_ms": 42,
                            "created_at": 40,
                            "updated_at": 42
                        }
                    }),
                )
            }
        })
        .await;

        let outcome = client
            .delete_manual_note("cli", 42)
            .await
            .expect("delete ok");
        assert_eq!(outcome, ManualNoteWriteOutcome::Deactivated);

        let outcome = client
            .delete_manual_note("cli", 43)
            .await
            .expect("delete conflict");
        match outcome {
            ManualNoteWriteOutcome::Conflict(Some(existing)) => {
                assert_eq!(existing.revision_ms, 42);
                assert_eq!(existing.created_at, 40);
                assert_eq!(existing.updated_at, 42);
            }
            other => panic!("expected Conflict(Some), got {other:?}"),
        }
        assert_eq!(server.requests().len(), 2);
    }

    #[test]
    fn contains_runtime_secret_matches_only_the_configured_non_empty_token() {
        let client = BrokerClient::new("http://127.0.0.1:1", "hub-runtime-secret").expect("client");
        assert!(client.contains_runtime_secret("prefix hub-runtime-secret suffix"));
        assert!(!client.contains_runtime_secret("no credential here"));

        let empty = BrokerClient::new("http://127.0.0.1:1", "   ").expect("client");
        assert!(!empty.contains_runtime_secret("anything"));
    }

    #[tokio::test]
    async fn web_fetch_maps_every_known_rejection_code_and_marks_message() {
        for code in WEB_FETCH_ERROR_CODES {
            let expected_code = code.to_owned();
            let server_code = expected_code.clone();
            let (client, server) = client_and_server(move |request| {
                assert_eq!(request.method, "POST");
                assert_eq!(request.path, "/api/hubbot/internal/web-fetch");
                (
                    422,
                    json!({
                        "ok": false,
                        "error": server_code.clone(),
                        "message": format!("blocked https://example.com/private?token=abc with token {TOKEN}"),
                    }),
                )
            })
            .await;
            let url = "https://example.com/private?token=abc";
            let outcome = client.web_fetch(url, None, None).await.expect("outcome");
            match outcome {
                WebFetchOutcome::Rejected { code: got, message } => {
                    assert!(
                        expected_code == got,
                        "code mismatch: {expected_code} vs {got}"
                    );
                    assert!(!message.contains(url), "raw URL leaked: {message}");
                    assert!(!message.contains(TOKEN), "token leaked: {message}");
                    assert!(
                        message.contains("[URL]"),
                        "sanitized marker missing: {message}"
                    );
                }
                other => panic!("expected rejection, got {other:?}"),
            }
            assert_eq!(server.requests().len(), 1);
        }
    }

    #[tokio::test]
    async fn web_fetch_unknown_code_and_http_502_return_broker_error() {
        let (client, _server) = client_and_server(|_| {
            (
                502,
                json!({"ok": false, "error": "some_new_code", "message": "defect"}),
            )
        })
        .await;
        let error = client
            .web_fetch("https://example.com", None, None)
            .await
            .expect_err("unknown code with 502 is a broker error");
        assert!(
            matches!(error, BrokerError::Status { status: 502, .. }),
            "{error}"
        );

        let (client, _server) = client_and_server(|_| {
            (
                200,
                json!({"ok": false, "error": "some_new_code", "message": "defect"}),
            )
        })
        .await;
        let error = client
            .web_fetch("https://example.com", None, None)
            .await
            .expect_err("unknown code with 200 is a decode error");
        assert!(matches!(error, BrokerError::Decode(_)), "{error}");

        let (client, _server) = client_and_server(|_| (502, json!("not an object"))).await;
        let error = client
            .web_fetch("https://example.com", None, None)
            .await
            .expect_err("non-object 502 is a broker error");
        assert!(
            matches!(error, BrokerError::Status { status: 502, .. }),
            "{error}"
        );
    }

    #[tokio::test]
    async fn web_fetch_non_json_502_returns_broker_error() {
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0")
            .await
            .expect("bind raw server");
        let addr = listener.local_addr().expect("raw server addr");
        let task = tokio::spawn(async move {
            let (mut socket, _) = listener.accept().await.expect("accept");
            let mut buf = [0_u8; 4096];
            let _ = socket.read(&mut buf).await;
            let body = "bad gateway";
            let response = format!(
                "HTTP/1.1 502 Bad Gateway\r\ncontent-type: text/plain\r\ncontent-length: {}\r\nconnection: close\r\n\r\n{body}",
                body.len()
            );
            let _ = socket.write_all(response.as_bytes()).await;
        });
        let client = BrokerClient::new(format!("http://{addr}"), TOKEN).expect("client");
        let error = client
            .web_fetch("https://example.com", None, None)
            .await
            .expect_err("non-JSON 502 is a broker error");
        assert!(
            matches!(error, BrokerError::Status { status: 502, .. }),
            "{error}"
        );
        task.await.expect("raw server task");
    }

    #[tokio::test]
    async fn custom_skill_write_rejects_known_errors_without_broker_error() {
        for (status, code) in [
            (400_u16, "invalid_custom_skill"),
            (400, "critic_rejected"),
            (404, "not_found"),
            (409, "duplicate_skill_slug"),
            (409, "custom_skill_limit"),
        ] {
            let (client, server) = client_and_server(move |_| {
                (
                    status,
                    json!({"ok": false, "error": code, "message": "broker said no"}),
                )
            })
            .await;
            let created = client
                .create_custom_skill("weekly-wrap", "주간 정리", None, "지침", None)
                .await
                .expect("create outcome");
            match created {
                CustomSkillWriteOutcome::Rejected {
                    status: got_status,
                    code: got_code,
                    message,
                } => {
                    assert_eq!(got_status, status);
                    assert_eq!(got_code, code);
                    assert_eq!(message, "broker said no");
                }
                other => panic!("expected rejection for {code}, got {other:?}"),
            }
            let updated = client
                .update_custom_skill("weekly-wrap", None, None, Some("지침"), None)
                .await
                .expect("update outcome");
            match updated {
                CustomSkillWriteOutcome::Rejected { code: got_code, .. } => {
                    assert_eq!(got_code, code)
                }
                other => panic!("expected update rejection for {code}, got {other:?}"),
            }
            assert_eq!(server.requests().len(), 2);
        }
    }
}
