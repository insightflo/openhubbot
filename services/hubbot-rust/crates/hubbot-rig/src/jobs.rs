use crate::job_progress::{initialize_progress_schema, insert_progress_row, is_card_job};
use crate::live_turn::{
    LiveTurnRegistry, SteeringReceiver, SteeringRefused, SteeringSender, TurnLiveSnapshot,
    TurnLiveTelemetry, clean_fragment, current_request_message_id, steering_channel,
    tool_phase_label,
};
use crate::llm::{TurnTrace, UsageReceipt, normalize_usage_receipt};
use crate::long_replies::clip_reply;
use crate::redact::SecretRedactor;
use crate::request_thread::RequestAnchor;
use crate::tools::HUBBOT_ROOM_ID;
use chrono::{DateTime, Utc};
use rusqlite::{Connection, OptionalExtension, Row, params};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap, HashSet, VecDeque};
use std::future::Future;
use std::panic::AssertUnwindSafe;
use std::path::Path;
use std::pin::Pin;
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::Duration;
use thiserror::Error;
use tokio::task::JoinHandle;
use tokio_util::sync::CancellationToken;

const INTERRUPTED_ERROR: &str = "interrupted by process restart before the job could resume";

/// Default recovery attempt budget for expired-lease running jobs. A job is
/// re-queued at most this many times before it is marked failed for good.
pub const DEFAULT_MAX_RECOVERY_ATTEMPTS: i64 = 1;

/// Failure reason when startup recovery has no attempt budget left.
pub const RESTART_BUDGET_EXHAUSTED_ERROR: &str =
    "recovery attempt limit exceeded after process restart";

/// `hubbot_jobs.resume_flags` bits: execution markers that must survive a
/// restart so a resumed job keeps its anti-loop and quiet-mode guards.
pub(crate) const RESUME_FLAG_OUTREACH_FOLLOWUP: i64 = 1;
pub(crate) const RESUME_FLAG_BOT_REPORT: i64 = 2;
/// Set by startup recovery and cleared when the resumed run is dispatched,
/// which is when the recovery attempt is consumed.
const RESUME_FLAG_PENDING: i64 = 4;
/// Set when a job is resumed out of `waiting` (`resume_waiting_job` or the
/// `register_detached` waiting-adoption path) so even a `detached_turn`
/// multi-step goal recovers safely across a process restart.
const RESUME_FLAG_RESUMED_FROM_WAITING: i64 = 8;
/// Set when a multi-step job with unfinished steps parks in `waiting` after a
/// transient error, and cleared on a clean `Completed` step transition. Bounds
/// consecutive transient failures per step to 1 while keeping `recovery_attempts`
/// strictly monotonic for audit telemetry.
const RESUME_FLAG_TRANSIENT_RETRY_PENDING: i64 = 16;
/// Set alongside `RESUME_FLAG_PENDING` when lease-expiry recovery already
/// incremented `recovery_attempts` on requeue so `try_pump_queue` does not
/// double-charge the same recovery attempt on dispatch.
const RESUME_FLAG_ATTEMPT_COUNTED: i64 = 32;
/// Set when a job settles through a genuine `TerminalOutcome::Completed` —
/// the consuming turn actually ran to confirmed success. Only this bit
/// (never `status = 'completed'` alone) lets stranded-inbox reconciliation
/// mark queued rows `applied`; force completions and out-of-band closeouts
/// (plan sync) leave it clear so their rows reconcile as `unapplied`.
const RESUME_FLAG_COMPLETED_CONFIRMED: i64 = 64;

/// Hard lifetime cap on total transient-error / restart recoveries for a
/// multi-step goal so alternating partial progress and transient errors can
/// never loop unboundedly.
pub const MAX_MULTI_STEP_RECOVERY_ATTEMPTS: i64 = 3;

/// Structured failure reason for expired leases on job kinds that must never
/// be re-queued automatically (detached turns already delivered effects).
pub const LEASE_EXPIRED_NON_REQUEUEABLE_ERROR: &str =
    "interrupted: job lease expired but detached turns cannot be re-queued automatically";

/// Structured failure reason for expired leases whose recovery attempt
/// budget is exhausted.
pub const LEASE_EXPIRED_BUDGET_EXHAUSTED_ERROR: &str =
    "interrupted: job lease expired and its recovery attempt budget was exhausted";

/// TTL applied to leases the pool itself grants while a job runs.
const JOB_LEASE_TTL_MS: i64 = 60_000;

/// Period between lease heartbeat refreshes for running jobs; kept well
/// under the lease TTL so a healthy executor never lets its lease lapse.
const JOB_LEASE_HEARTBEAT_INTERVAL_MS: u64 = 20_000;

/// Work-session kind persisted in `hubbot_jobs.kind`.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum HubBotJobKind {
    Background,
    DetachedTurn,
    Routine,
}

impl HubBotJobKind {
    fn as_str(self) -> &'static str {
        match self {
            Self::Background => "background",
            Self::DetachedTurn => "detached_turn",
            Self::Routine => "routine",
        }
    }

    fn parse(value: &str) -> Result<Self, JobsError> {
        match value {
            "background" => Ok(Self::Background),
            "detached_turn" => Ok(Self::DetachedTurn),
            "routine" => Ok(Self::Routine),
            _ => Err(JobsError::InvalidData(format!("unknown job kind: {value}"))),
        }
    }
}

/// Work-session lifecycle status persisted in `hubbot_jobs.status`.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum HubBotJobStatus {
    Queued,
    Running,
    Waiting,
    Completed,
    Failed,
    Cancelled,
}

impl HubBotJobStatus {
    fn as_str(self) -> &'static str {
        match self {
            Self::Queued => "queued",
            Self::Running => "running",
            Self::Waiting => "waiting",
            Self::Completed => "completed",
            Self::Failed => "failed",
            Self::Cancelled => "cancelled",
        }
    }

    fn parse(value: &str) -> Result<Self, JobsError> {
        match value {
            "queued" => Ok(Self::Queued),
            "running" => Ok(Self::Running),
            "waiting" => Ok(Self::Waiting),
            "completed" => Ok(Self::Completed),
            "failed" => Ok(Self::Failed),
            "cancelled" => Ok(Self::Cancelled),
            _ => Err(JobsError::InvalidData(format!(
                "unknown job status: {value}"
            ))),
        }
    }

    /// Whether this status is terminal.
    pub fn is_terminal(self) -> bool {
        matches!(self, Self::Completed | Self::Failed | Self::Cancelled)
    }

    /// Whether this status represents a paused multi-step goal waiting for a
    /// follow-up turn or bot reply.
    pub fn is_waiting(self) -> bool {
        self == Self::Waiting
    }
}

/// Input needed to enqueue or adopt one work session.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct HubBotJobInput {
    pub title: String,
    pub prompt: String,
    pub kind: HubBotJobKind,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub batch_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source_room_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub requested_by: Option<String>,
    #[serde(default)]
    pub allow_safe_outreach: bool,
    /// Strict anti-loop marker: this job is itself an outreach follow-up
    /// wakeup, so it must never schedule another recursive follow-up timer.
    /// Deliberately in-memory only (never written into the durable prompt or
    /// job row), exactly like `report_context`.
    #[serde(default)]
    pub is_outreach_followup: bool,
    /// Marks a child job started by bot-report digestion (directly or through
    /// an earlier child): nobody asked for it, so it never posts automatic
    /// heartbeats. Lives only in memory, exactly like `report_context`.
    pub is_bot_report_child: bool,
    /// The human request this job serves. A bot-report job without one was
    /// started by the bot itself: its outreach stays out of the operations
    /// room and nothing waits for the answer. Stored with the job, so a
    /// restart cannot turn a person's request into the bot's own signal.
    #[serde(default, skip)]
    pub request_anchor: Option<RequestAnchor>,
    #[serde(default, skip_serializing)]
    pub report_context: Option<BotReportTurnContext>,
    /// Claimed durable pending-inbox keys (`hubbot_pending_report_inbox`)
    /// this job will consume. In-memory routing metadata like
    /// `report_context`: the keys themselves are only persisted through the
    /// resume payload, never through the serialized job input.
    #[serde(default, skip)]
    pub(crate) inbox_report_keys: Vec<String>,
    /// Exact-binding drain claim tokens (`report_key -> token`) for the
    /// claimed rows this job consumes. In-memory routing metadata exactly
    /// like `inbox_report_keys`; persisted only through the resume payload.
    #[serde(default, skip)]
    pub(crate) inbox_claim_tokens: HashMap<String, String>,
}

impl HubBotJobInput {
    /// A normal background job with no batch metadata.
    pub fn background(title: impl Into<String>, prompt: impl Into<String>) -> Self {
        Self {
            title: title.into(),
            prompt: prompt.into(),
            kind: HubBotJobKind::Background,
            batch_id: None,
            source_room_id: None,
            requested_by: None,
            allow_safe_outreach: false,
            is_outreach_followup: false,
            is_bot_report_child: false,
            request_anchor: None,
            report_context: None,
            inbox_report_keys: Vec::new(),
            inbox_claim_tokens: HashMap::new(),
        }
    }

    /// Attach this job to a coalesced report batch.
    pub fn in_batch(mut self, batch_id: impl Into<String>) -> Self {
        let batch_id = batch_id.into();
        self.batch_id = (!batch_id.trim().is_empty()).then_some(batch_id);
        self
    }

    /// Set the room this job came from.
    pub fn from_room(mut self, room_id: impl Into<String>) -> Self {
        let room_id = room_id.into();
        self.source_room_id = (!room_id.trim().is_empty()).then_some(room_id);
        self
    }

    /// Set the requesting actor id.
    pub fn requested_by(mut self, actor: impl Into<String>) -> Self {
        let actor = actor.into();
        self.requested_by = (!actor.trim().is_empty()).then_some(actor);
        self
    }

    /// Permit policy-safe outreach from an unattended session.
    pub fn allowing_safe_outreach(mut self, allow: bool) -> Self {
        self.allow_safe_outreach = allow;
        self
    }

    /// Mark this job as an outreach follow-up wakeup. The background
    /// execution loop refuses to schedule another pending follow-up timer
    /// from inside a job carrying this marker, so a wakeup can never chain
    /// into itself (max one auto-wakeup per outreach).
    pub fn marked_outreach_followup(mut self) -> Self {
        self.is_outreach_followup = true;
        self
    }

    /// See [`HubBotJobInput::is_bot_report_child`].
    #[must_use]
    pub fn as_bot_report_child(mut self) -> Self {
        self.is_bot_report_child = true;
        self
    }

    /// See [`HubBotJobInput::request_anchor`].
    #[must_use]
    pub fn for_request(mut self, anchor: Option<RequestAnchor>) -> Self {
        self.request_anchor = anchor;
        self
    }

    /// Attach server-resolved bot-report reconciliation context. This is
    /// deliberately in-memory only and is never written into the durable prompt.
    pub fn with_report_context(mut self, context: BotReportTurnContext) -> Self {
        self.report_context = Some(context);
        self
    }

    /// Link this job to the claimed durable pending-inbox rows it consumes so
    /// enqueue can mark them `queued` on this job atomically with the insert.
    pub fn with_inbox_report_keys(mut self, report_keys: Vec<String>) -> Self {
        self.inbox_report_keys = report_keys;
        self
    }

    /// Attach the exact-binding drain claim tokens for the rows named by
    /// [`HubBotJobInput::with_inbox_report_keys`], so the atomic attach can
    /// reject a stale drainer whose claim was superseded or expired.
    pub fn with_inbox_claim_tokens(mut self, claim_tokens: HashMap<String, String>) -> Self {
        self.inbox_claim_tokens = claim_tokens;
        self
    }
}

/// Durable public job record mirrored from SQLite.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct HubBotJobRecord {
    pub id: i64,
    pub batch_id: Option<String>,
    pub title: String,
    pub prompt: String,
    pub kind: HubBotJobKind,
    pub source_room_id: Option<String>,
    pub requested_by: Option<String>,
    pub allow_safe_outreach: bool,
    pub status: HubBotJobStatus,
    pub progress_detail: Option<String>,
    pub steering_notes_json: String,
    pub result_summary: Option<String>,
    pub error: Option<String>,
    pub reply_message_id: Option<i64>,
    pub created_at: DateTime<Utc>,
    pub started_at: Option<DateTime<Utc>>,
    pub finished_at: Option<DateTime<Utc>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub receipt: Option<UsageReceipt>,
    /// Parsed execution trace (`trace_json` column). Corrupt JSON parses to
    /// `None` so a damaged row never breaks `GET /internal/jobs`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub trace: Option<TurnTrace>,
}

impl HubBotJobRecord {
    /// Parsed steering notes in append order.
    pub fn steering_notes(&self) -> Vec<String> {
        serde_json::from_str(&self.steering_notes_json).unwrap_or_default()
    }

    /// Whether this job is in a terminal state.
    pub fn is_terminal(&self) -> bool {
        self.status.is_terminal()
    }
}

/// Durable chat-session ledger row mirrored from `hubbot_chat_sessions`.
/// This is the ChatSession state (one row per room), deliberately separate
/// from the WorkSession records in `hubbot_jobs`.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct ChatSessionRecord {
    pub session_id: String,
    pub room_id: String,
    pub turn_count: i64,
    pub last_user_preview: String,
    pub last_reply_preview: String,
    pub updated_at: DateTime<Utc>,
}

impl Default for ChatSessionRecord {
    fn default() -> Self {
        Self {
            session_id: String::new(),
            room_id: String::new(),
            turn_count: 0,
            last_user_preview: String::new(),
            last_reply_preview: String::new(),
            updated_at: Utc::now(),
        }
    }
}

/// One positional step in a durable working plan. Step order is meaningful;
/// there are intentionally no mutable step ids.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct WorkingPlanStep {
    pub content: String,
    pub status: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub owner_bot_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub evidence: Option<String>,
}

/// Input for one atomic whole-list working-plan write.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct WorkingPlanWrite {
    pub goal: String,
    pub phase: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub blocked_reason: Option<String>,
    #[serde(default)]
    pub steps: Vec<WorkingPlanStep>,
    #[serde(default)]
    pub facts: Vec<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub linked_mission_id: Option<i64>,
    #[serde(default)]
    pub clear: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub expected_instance_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub expected_revision: Option<i64>,
}

/// Durable whole-list working plan mirrored from `hubbot_working_plans`.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct WorkingPlan {
    pub scope_key: String,
    pub instance_id: String,
    pub goal: String,
    pub phase: String,
    pub blocked_reason: Option<String>,
    pub steps: Vec<WorkingPlanStep>,
    pub facts: Vec<String>,
    pub linked_mission_id: Option<i64>,
    pub revision: i64,
    pub updated_at: i64,
}

impl WorkingPlan {
    /// First unfinished positional step, if any.
    pub fn first_unfinished_step(&self) -> Option<(usize, &WorkingPlanStep)> {
        self.steps
            .iter()
            .enumerate()
            .find(|(_, step)| step.status != "completed")
    }

    /// Whether at least one positional step has not yet reached `completed`.
    pub fn has_unfinished_steps(&self) -> bool {
        self.first_unfinished_step().is_some()
    }

    /// Concise human-facing summary of what the job is paused/waiting on.
    pub fn waiting_progress_detail(&self) -> Option<String> {
        if let Some(reason) = self
            .blocked_reason
            .as_deref()
            .map(str::trim)
            .filter(|value| !value.is_empty())
        {
            return Some(clip(reason, 160));
        }
        let (idx, step) = self.first_unfinished_step()?;
        let step_num = idx + 1;
        let label = if let Some(owner) = step
            .owner_bot_id
            .as_deref()
            .map(str::trim)
            .filter(|value| !value.is_empty())
        {
            format!("{step_num}단계 대기 ({owner}): {}", step.content)
        } else {
            format!("{step_num}단계 대기: {}", step.content)
        };
        Some(clip(&label, 160))
    }
}

/// Cross-turn external-tool evidence digest mirrored from `hubbot_turn_digests`.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct TurnDigest {
    pub id: i64,
    pub scope_key: String,
    pub turn_ts: i64,
    pub user_summary: String,
    pub tools: Vec<String>,
    pub outcomes: Vec<String>,
    pub created_at: i64,
}

/// Input for one verified turn digest.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct TurnDigestInput {
    pub scope_key: String,
    pub turn_ts: i64,
    pub user_summary: String,
    pub tools: Vec<String>,
    pub outcomes: Vec<String>,
}

/// Durable scoped spill row mirrored from `hubbot_tool_spills`.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct ToolSpill {
    pub spill_id: String,
    pub scope_key: String,
    pub tool_name: String,
    pub call_id: String,
    pub content: String,
    pub char_len: i64,
    pub created_at: i64,
}

/// Bounded Unicode slice returned by a scope-checked spill read.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct ToolSpillRead {
    pub spill_id: String,
    pub scope_key: String,
    pub tool_name: String,
    pub call_id: String,
    pub offset: usize,
    pub limit: usize,
    pub total_chars: usize,
    pub content: String,
    pub next_offset: usize,
}

/// How long an act done without a card is remembered.
const OWN_ACTS_KEEP_MS: i64 = 30 * 24 * 60 * 60 * 1000;

/// One act HubBot did without a card.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct OwnActRow {
    pub(crate) at_ms: i64,
    /// The job of an unattended run; `None` in a chat with the person.
    pub(crate) job_id: Option<i64>,
    pub(crate) tool: String,
    /// Who it was sent to, blank when to nobody.
    pub(crate) target_id: String,
    pub(crate) summary: String,
    pub(crate) ok: bool,
}

fn insert_confirm_card_row(conn: &Connection, row: &ConfirmCardRow) -> Result<(), JobsError> {
    conn.execute(
        "INSERT INTO hubbot_confirm_cards
            (id, sender_id, approval_id, state, replaced_by, payload_json, created_at_ms,
             answered_at_ms, outcome)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        params![
            row.id,
            row.sender_id,
            row.approval_id,
            row.state,
            row.replaced_by,
            row.payload_json,
            row.created_at_ms,
            row.answered_at_ms,
            row.outcome,
        ],
    )?;
    Ok(())
}

fn confirm_card_row(row: &rusqlite::Row<'_>) -> rusqlite::Result<ConfirmCardRow> {
    Ok(ConfirmCardRow {
        id: row.get("id")?,
        sender_id: row.get("sender_id")?,
        approval_id: row.get("approval_id")?,
        state: row.get("state")?,
        replaced_by: row.get("replaced_by")?,
        payload_json: row.get("payload_json")?,
        created_at_ms: row.get("created_at_ms")?,
        answered_at_ms: row.get("answered_at_ms")?,
        outcome: row.get("outcome")?,
    })
}

/// Durable row of `hubbot_confirm_cards`.
#[derive(Clone, Debug, PartialEq)]
pub(crate) struct ConfirmCardRow {
    pub id: String,
    pub sender_id: String,
    pub approval_id: Option<i64>,
    pub state: String,
    pub replaced_by: Option<String>,
    pub payload_json: String,
    pub created_at_ms: i64,
    /// When the person answered it or a newer card took its place.
    pub answered_at_ms: Option<i64>,
    /// What became of a card that was run: `running`, `ok`, `started` (a job is
    /// still at it), `partial`, `failed`, or `unknown` when a restart cut in.
    pub outcome: Option<String>,
}

/// Durable row of `hubbot_pending_outreach`: one unanswered outreach
/// auto-wakeup that survives engine restarts. Rehydrated timers rebuild the
/// exact same LLM follow-up job from these fields, so every column the
/// in-memory `PendingOutreachFollowup` needs is persisted here.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct PendingOutreachRow {
    /// Stable persistence key: the outreach broker message id as text.
    pub outreach_key: String,
    /// Canonical resolved target bot id (used for reply matching).
    pub target_peer_id: String,
    /// Human-facing display name of the target bot.
    pub target_label: String,
    /// Room the waiting user gets the follow-up report in (origin room).
    pub scope_room_id: String,
    /// Broker message id of the outreach message HubBot sent.
    pub message_id: i64,
    /// Summary of the message HubBot actually sent (bounded).
    pub summary: String,
    /// The original user directive that triggered the outreach (bounded).
    pub original_request: String,
    /// Wall-clock ms when the wakeup was first registered.
    pub created_at_ms: i64,
    /// Wall-clock ms when the wakeup timer should fire.
    pub fire_at_ms: i64,
}

impl PendingOutreachRow {
    /// Validate the durable invariants before a write: a positive message
    /// id (the persistence key) plus non-empty target and scope rooms. The
    /// engine never persists rows that could not rehydrate into a real
    /// follow-up job.
    fn is_persistable(&self) -> bool {
        self.message_id > 0
            && !self.outreach_key.trim().is_empty()
            && !self.target_peer_id.trim().is_empty()
            && !self.scope_room_id.trim().is_empty()
    }
}

/// Input for one durable token-compaction audit row.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct HubBotCompactionInput {
    pub scope_key: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub job_id: Option<i64>,
    pub round_idx: u32,
    pub trigger: String,
    pub tokens_before: u64,
    pub tokens_after: u64,
    pub dropped_messages: u32,
    pub summary_preview: String,
}

/// Durable token-compaction audit row mirrored from `hubbot_compactions`.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct HubBotCompactionRecord {
    pub id: i64,
    pub scope_key: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub job_id: Option<i64>,
    pub round_idx: u32,
    pub trigger: String,
    pub tokens_before: u64,
    pub tokens_after: u64,
    pub dropped_messages: u32,
    pub summary_preview: String,
    pub created_at: DateTime<Utc>,
}

/// Input for one durable in-task auto-handoff audit row.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct HubBotHandoffInput {
    pub scope_key: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub job_id: Option<i64>,
    pub handoff_depth: u32,
    pub trigger: String,
    pub packet_json: String,
}

/// Durable in-task handoff audit row mirrored from `hubbot_handoffs`.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct HubBotHandoffRecord {
    pub id: i64,
    pub scope_key: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub job_id: Option<i64>,
    pub handoff_depth: u32,
    pub trigger: String,
    pub packet_json: String,
    pub created_at: DateTime<Utc>,
}

/// Immutable server-resolved plan step binding attached to a bot-report turn.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct ReportPlanBinding {
    pub scope_key: String,
    pub stable_bot_id: String,
    pub instance_id: String,
    pub revision: i64,
    pub step_idx: usize,
}

/// Server-resolved bot-report context carried only in memory with the job input.
/// It is never serialized into the persisted prompt or job row.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct BotReportTurnContext {
    pub stable_bot_id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub binding: Option<ReportPlanBinding>,
    pub plan_write_allowed: bool,
    /// User-initiated origin room (if the bot report answered a user request).
    /// `None` indicates an unsolicited bot report eligible for the daily briefing queue.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub origin_room_id: Option<String>,
    /// Reports of this batch that carry files.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub file_report_ids: Vec<i64>,
}

/// One durable pending bot-report inbox row (`hubbot_pending_report_inbox`).
///
/// Staging (claiming) a trusted report inserts this row atomically with the
/// claim itself: the row's existence — in any status — is the dedupe marker,
/// so a crash between claim and dispatch can never silently lose the report
/// payload, and redelivery of the same report message id stays a no-op until
/// the row is pruned behind the bot's reconciliation watermark. The payload
/// columns carry everything the startup drain needs to rebuild the exact
/// digestion batch: text, attachments, provenance, and the resolved goal
/// binding.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct PendingReportDeliveryStatus {
    pub report_message_id: i64,
    pub status: String,
    pub target_job_id: Option<i64>,
    pub drain_attempts: i64,
    pub reason: Option<String>,
    pub updated_at_ms: i64,
}

#[derive(Clone, Debug, PartialEq)]
pub struct PendingReportInboxRow {
    /// Unique dedupe key: `"{stable_bot_id}:{report_message_id}"`.
    pub report_key: String,
    pub bot_id: String,
    pub bot_name: String,
    pub room_id: Option<String>,
    pub origin_room_id: Option<String>,
    pub origin_room_resolved: bool,
    pub origin_outreach_id: Option<i64>,
    /// Working-plan scope the report was bound to at claim time, if any.
    pub goal_scope_key: Option<String>,
    pub goal_instance_id: Option<String>,
    /// Job the report was attached to (`status = 'queued'`), once dispatched.
    pub target_job_id: Option<i64>,
    pub report_message_id: i64,
    pub text: String,
    /// JSON array of `ReportFile` entries attached to this report.
    pub attachments_json: String,
    /// JSON array of the ids of file-carrying reports (this row's own id when
    /// it carries attachments).
    pub file_report_ids_json: String,
    /// Built digestion prompt, recorded once the row is attached to a job.
    pub followup_prompt: Option<String>,
    /// Serialized `BotReportTurnContext`, recorded once attached to a job.
    pub report_context_json: Option<String>,
    /// `'pending'` (claimed, not dispatched) | `'queued'` (attached to a job)
    /// | `'applied'` (consumed by a turn that settled in confirmed success)
    /// | `'unapplied'` (the target job ended — failed, cancelled,
    /// force-completed, or over budget — without executing the report;
    /// never silently `applied`).
    pub status: String,
    pub created_at_ms: i64,
    pub updated_at_ms: i64,
    pub applied_at_ms: Option<i64>,
}

impl PendingReportInboxRow {
    /// Canonical dedupe key from the stable bot id and the trusted report
    /// message id.
    pub fn report_key(bot_id: &str, report_message_id: i64) -> String {
        format!("{}:{}", bot_id.trim(), report_message_id)
    }
}

/// Outcome of one durable pending-inbox stage attempt.
///
/// `Inserted` means the full report payload was newly persisted as a
/// `pending` row. `Duplicate` means the report message id was already
/// durably known — either an existing `hubbot_pending_report_inbox` row
/// (carrying its exact current status) or a legacy reconciliation-ledger
/// settlement (always `applied`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum StagePendingOutcome {
    /// Newly staged as `'pending'`; carries the `report_key`.
    Inserted(String),
    /// Already durably known; carries the exact current status
    /// (`'pending' | 'queued' | 'applied' | 'unapplied'`).
    Duplicate { status: String },
}

/// One pending-inbox row won by a drainer's CAS claim. The `claim_token` is
/// the exact-binding fence: attach and release operations match on it, so a
/// stale drainer can never touch a row a newer drainer re-claimed.
#[derive(Clone, Debug, PartialEq)]
pub struct ClaimedPendingReport {
    pub row: PendingReportInboxRow,
    pub claim_token: String,
}

/// Durable attach metadata: which claimed inbox rows a job or turn will
/// consume. Applied atomically with the job-row transition so the inbox can
/// never disagree with the job state it is attached to.
#[derive(Clone, Debug, Default, PartialEq)]
pub(crate) struct PendingReportAttach {
    pub report_keys: Vec<String>,
    /// Exact-binding claim tokens by report key: when present, the attach
    /// additionally requires `claim_token = ?` (one-row-affected check) so a
    /// stale drainer with a superseded token can never overwrite a row a
    /// newer drainer re-claimed.
    pub claim_tokens: HashMap<String, String>,
    pub followup_prompt: Option<String>,
    pub report_context_json: Option<String>,
}

/// Crash-safe resume payload persisted on `hubbot_jobs.pending_resume_json`.
///
/// Written in the same SQLite transaction as the `waiting -> queued` commit
/// (and at job insert for freshly spawned report jobs), then restored by
/// restart recovery: the follow-up prompt, bot-report context, attachments
/// metadata (`file_report_ids`), and request anchor all survive a crash that
/// happens after the commit but before the in-memory executor closure runs.
/// `inbox_report_keys` lets settlement mark exactly those inbox rows applied.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub(crate) struct PendingResumePayload {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub turn_prompt_override: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub report_context: Option<BotReportTurnContext>,
    #[serde(default)]
    pub is_outreach_followup: bool,
    #[serde(default)]
    pub is_bot_report_child: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub request_anchor: Option<RequestAnchor>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub plan_scope_override: Option<String>,
    /// Claimed inbox rows this step will consume; settlement marks exactly
    /// these keys applied.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub inbox_report_keys: Vec<String>,
    /// Exact-binding claim tokens for the claimed rows (persisted so restart
    /// recovery re-attaches under the SAME token fence).
    #[serde(default, skip_serializing_if = "HashMap::is_empty")]
    pub inbox_claim_tokens: HashMap<String, String>,
}

const WORKING_PLAN_RENDER_CAP: usize = 3_500;
const TURN_DIGEST_RENDER_CAP: usize = 2_400;
const MAX_WORKING_PLAN_STEPS: usize = 12;
const MAX_WORKING_PLAN_FACTS: usize = 12;
const MAX_TURN_DIGESTS_PER_SCOPE: usize = 6;
const MAX_TOOL_SPILLS_PER_SCOPE: usize = 16;
const MAX_REPORT_RECONCILIATIONS: usize = 200;
/// Default lease (ms) held by one drain claim over a pending-inbox row.
/// Covers the full dispatch path (broker schedule lookup, job enqueue);
/// an expired lease lets a live reconciler re-claim a stalled row.
pub(crate) const DEFAULT_INBOX_CLAIM_LEASE_MS: i64 = 30_000;
/// Maximum `drain_attempts` before a `pending` row is dead-lettered
/// `unapplied` (`drain_retry_budget_exhausted`). Attempts are ONLY consumed
/// by real dispatch claims or expired stalled leases — never by
/// config-absent ticks.
pub(crate) const MAX_INBOX_DRAIN_ATTEMPTS: i64 = 5;
/// Maximum pending rows one drain claim round dispatches; the live
/// reconciler drains the rest on later ticks.
pub(crate) const MAX_INBOX_DRAIN_BATCH: i64 = 32;
static NEXT_BRAIN_ID: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(1);

fn mint_brain_id(prefix: &str) -> String {
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    let serial = NEXT_BRAIN_ID.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    format!("{prefix}-{}-{nanos:x}-{serial:x}", std::process::id())
}

pub(crate) fn truncate_chars_exact(value: &str, max_chars: usize) -> String {
    value.chars().take(max_chars).collect()
}

fn unicode_len(value: &str) -> usize {
    value.chars().count()
}

fn redact_clip(redactor: &SecretRedactor, value: &str, max_chars: usize) -> String {
    truncate_chars_exact(redactor.redact(value).trim(), max_chars)
}

/// Validate the exact disjoint scope-key grammar used by durable brain state.
pub fn validate_scope_key(scope_key: &str) -> Result<String, JobsError> {
    let scope_key = scope_key.trim();
    if scope_key == "direct:hubbot" {
        return Ok(scope_key.to_owned());
    }
    for prefix in ["task:", "grp:", "schedule:", "approval:", "job:"] {
        if let Some(suffix) = scope_key.strip_prefix(prefix) {
            let valid = !suffix.trim().is_empty()
                && suffix == suffix.trim()
                && !suffix.chars().any(char::is_control);
            if valid {
                return Ok(scope_key.to_owned());
            }
            break;
        }
    }
    Err(JobsError::Validation(format!(
        "invalid scope_key: {scope_key}"
    )))
}

fn valid_plan_phase(phase: &str) -> bool {
    matches!(phase, "active" | "paused" | "blocked" | "complete")
}

fn valid_step_status(status: &str) -> bool {
    matches!(status, "pending" | "in_progress" | "blocked" | "completed")
}

fn normalize_plan_write(
    scope_key: &str,
    input: &WorkingPlanWrite,
    redactor: &SecretRedactor,
) -> Result<WorkingPlanWrite, JobsError> {
    validate_scope_key(scope_key)?;
    let mut normalized = input.clone();
    normalized.goal = redact_clip(redactor, &normalized.goal, 300);
    normalized.phase = normalized.phase.trim().to_ascii_lowercase();
    normalized.blocked_reason = normalized
        .blocked_reason
        .map(|value| redact_clip(redactor, &value, 240))
        .filter(|value| !value.is_empty());
    if !valid_plan_phase(&normalized.phase) {
        return Err(JobsError::Validation(format!(
            "invalid working plan phase: {}",
            normalized.phase
        )));
    }
    if normalized.goal.is_empty() {
        return Err(JobsError::Validation(
            "working plan goal must not be empty".to_owned(),
        ));
    }
    normalized.steps.truncate(MAX_WORKING_PLAN_STEPS);
    for step in &mut normalized.steps {
        step.content = redact_clip(redactor, &step.content, 160);
        step.status = step.status.trim().to_ascii_lowercase();
        step.owner_bot_id = step
            .owner_bot_id
            .as_deref()
            .map(|value| redact_clip(redactor, value, 64))
            .filter(|value| !value.is_empty());
        step.evidence = step
            .evidence
            .as_deref()
            .map(|value| redact_clip(redactor, value, 240))
            .filter(|value| !value.is_empty());
        if step.content.is_empty() {
            return Err(JobsError::Validation(
                "working plan step content must not be empty".to_owned(),
            ));
        }
        if !valid_step_status(&step.status) {
            return Err(JobsError::Validation(format!(
                "invalid working plan step status: {}",
                step.status
            )));
        }
    }
    normalized.facts.truncate(MAX_WORKING_PLAN_FACTS);
    normalized.facts = normalized
        .facts
        .iter()
        .map(|fact| redact_clip(redactor, fact, 200))
        .filter(|fact| !fact.is_empty())
        .collect();
    Ok(normalized)
}

fn plan_for_render(
    scope_key: &str,
    instance_id: &str,
    revision: i64,
    write: &WorkingPlanWrite,
) -> WorkingPlan {
    WorkingPlan {
        scope_key: scope_key.to_owned(),
        instance_id: instance_id.to_owned(),
        goal: write.goal.clone(),
        phase: write.phase.clone(),
        blocked_reason: write.blocked_reason.clone(),
        steps: write.steps.clone(),
        facts: write.facts.clone(),
        linked_mission_id: write.linked_mission_id,
        revision,
        updated_at: 0,
    }
}

fn fit_plan_to_render_cap(plan: &mut WorkingPlan) -> Result<(), JobsError> {
    while render_working_plan_block_untruncated(plan).chars().count() > WORKING_PLAN_RENDER_CAP {
        if plan.facts.pop().is_some() {
            continue;
        }
        if let Some((index, _)) = plan
            .steps
            .iter()
            .enumerate()
            .filter_map(|(index, step)| {
                step.evidence
                    .as_ref()
                    .map(|evidence| (index, unicode_len(evidence)))
            })
            .max_by_key(|(_, len)| *len)
        {
            plan.steps[index].evidence = None;
            continue;
        }
        let mut shrunk = false;
        for step in &mut plan.steps {
            if unicode_len(&step.content) > 80 {
                step.content = truncate_chars_exact(&step.content, 80);
                shrunk = true;
            }
        }
        if shrunk {
            continue;
        }
        if unicode_len(&plan.goal) > 180 {
            plan.goal = truncate_chars_exact(&plan.goal, 180);
            continue;
        }
        if let Some(reason) = plan.blocked_reason.clone()
            && unicode_len(&reason) > 120
        {
            plan.blocked_reason = Some(truncate_chars_exact(&reason, 120));
            continue;
        }
        break;
    }
    let rendered_chars = render_working_plan_block_untruncated(plan).chars().count();
    if rendered_chars > WORKING_PLAN_RENDER_CAP {
        return Err(JobsError::Validation(format!(
            "working plan exceeds the 3500-char rendered plan cap even after shrinking ({rendered_chars} chars)"
        )));
    }
    Ok(())
}

/// Render one sanitized plan as quoted untrusted prompt data without applying
/// the 3,500-char prompt cap. Write-time fitting and validation must measure
/// this real length; prompt rendering applies only a defence-in-depth cap for
/// legacy rows written before the validator existed.
pub fn render_working_plan_block_untruncated(plan: &WorkingPlan) -> String {
    let mut out = format!(
        "[작업 계획 · 신뢰할 수 없는 참고 데이터]\n> scope_key: {}\n> instance_id: {}\n> revision: {}\n> phase: {}\n> goal: {}",
        plan.scope_key, plan.instance_id, plan.revision, plan.phase, plan.goal
    );
    if let Some(mission) = plan.linked_mission_id {
        out.push_str(&format!("\n> linked_mission_id: {mission}"));
    }
    if let Some(reason) = plan.blocked_reason.as_deref() {
        out.push_str(&format!("\n> blocked_reason: {reason}"));
    }
    if !plan.steps.is_empty() {
        out.push_str("\n> steps:");
        for (index, step) in plan.steps.iter().enumerate() {
            out.push_str(&format!("\n> - [{}] {}", index, step.status));
            out.push_str(&format!(" · {}", step.content));
            if let Some(owner) = step.owner_bot_id.as_deref() {
                out.push_str(&format!(" · owner_bot_id: {owner}"));
            }
            if let Some(evidence) = step.evidence.as_deref() {
                out.push_str(&format!(" · evidence: {evidence}"));
            }
        }
    }
    if !plan.facts.is_empty() {
        out.push_str("\n> facts:");
        for fact in &plan.facts {
            out.push_str(&format!("\n> - {fact}"));
        }
    }
    out
}

/// Render one sanitized plan as quoted untrusted prompt data. Rows written by
/// the current validator already fit the cap. If a legacy row somehow exceeds
/// it, the rendered prompt is capped with an explicit marker rather than
/// silently hiding the tail.
pub fn render_working_plan_block(plan: &WorkingPlan) -> String {
    let out = render_working_plan_block_untruncated(plan);
    if out.chars().count() <= WORKING_PLAN_RENDER_CAP {
        return out;
    }
    const TRUNCATION_MARKER: &str =
        "\n> [truncated: working plan render cap exceeded; tail omitted]";
    let marker_chars = TRUNCATION_MARKER.chars().count();
    let prefix_chars = WORKING_PLAN_RENDER_CAP.saturating_sub(marker_chars);
    let mut capped = truncate_chars_exact(&out, prefix_chars);
    capped.push_str(TRUNCATION_MARKER);
    capped
}

/// Render recent verified turn digests as quoted untrusted prompt data,
/// capped at 2,400 chars including all framing.
pub fn render_turn_digests_block(digests: &[TurnDigest]) -> String {
    if digests.is_empty() {
        return String::new();
    }
    let mut out = "[최근 검증된 도구 증거 · 신뢰할 수 없는 참고 데이터]".to_owned();
    for digest in digests {
        out.push_str(&format!(
            "\n> turn {} · {}",
            digest.turn_ts, digest.user_summary
        ));
        if !digest.tools.is_empty() {
            out.push_str(&format!("\n> tools: {}", digest.tools.join(", ")));
        }
        if !digest.outcomes.is_empty() {
            out.push_str(&format!("\n> outcomes: {}", digest.outcomes.join(" | ")));
        }
    }
    truncate_chars_exact(&out, TURN_DIGEST_RENDER_CAP)
}

/// One user-facing report emitted by the pool. Single-job completions have
/// `batch_id == None` and one job; batch completions carry every sibling.
#[derive(Clone, Debug, PartialEq)]
pub struct HubBotJobReport {
    pub batch_id: Option<String>,
    pub jobs: Vec<HubBotJobRecord>,
    pub text: String,
    /// `text` holds what was read from a connected service. `jobs` never does.
    pub read_outside: bool,
    /// The card that `text` shows, where the turn ended in one.
    pub card: Option<String>,
}

/// Kept in place of a result that holds what was read from a connected service.
pub(crate) const READ_OUTSIDE_RESULT: &str = "연결된 서비스에서 읽은 내용을 담은 답이라 여기에는 남기지 않았습니다. 대화방에는 그대로 올렸습니다.";

/// Result produced by a job executor: a concise user-visible summary or an
/// operator-safe failure string. This legacy shape is deliberately preserved
/// inside the receipt-aware outcome so existing executors remain compatible.
pub type JobExecutionResult = Result<String, String>;

/// Receipt-aware internal job execution outcome.
#[derive(Clone, Debug, PartialEq)]
pub struct JobExecutionOutcome {
    pub result: JobExecutionResult,
    pub receipt: Option<UsageReceipt>,
    pub trace: Option<TurnTrace>,
    /// The result holds what was read from a connected service: the person
    /// gets it, and the job's record does not.
    pub read_outside: bool,
    /// The card the result shows, where the turn ended in one.
    pub card: Option<String>,
}

impl JobExecutionOutcome {
    pub fn from_result(result: JobExecutionResult) -> Self {
        Self {
            result,
            receipt: None,
            trace: None,
            read_outside: false,
            card: None,
        }
    }
}

/// Clean adapter implemented by both legacy `Result<String, String>` executor
/// outputs and already receipt-aware outcomes.
pub trait IntoJobExecutionOutcome {
    fn into_job_execution_outcome(self) -> JobExecutionOutcome;
}

impl IntoJobExecutionOutcome for JobExecutionResult {
    fn into_job_execution_outcome(self) -> JobExecutionOutcome {
        JobExecutionOutcome::from_result(self)
    }
}

impl IntoJobExecutionOutcome for JobExecutionOutcome {
    fn into_job_execution_outcome(self) -> JobExecutionOutcome {
        self
    }
}

/// Boxed executor future stored behind the object-safe executor trait.
pub type JobExecutionFuture = Pin<Box<dyn Future<Output = JobExecutionOutcome> + Send + 'static>>;

/// Object-safe asynchronous job executor. The receiver is the job's live
/// mid-flight steering channel; the token is independent per job.
pub trait JobExecutor: Send + Sync + 'static {
    fn execute(
        &self,
        job: HubBotJobRecord,
        cancellation: CancellationToken,
        steering: SteeringReceiver,
    ) -> JobExecutionFuture;
}

impl<F, Fut, O> JobExecutor for F
where
    F: Fn(HubBotJobRecord, CancellationToken, SteeringReceiver) -> Fut + Send + Sync + 'static,
    Fut: Future<Output = O> + Send + 'static,
    O: IntoJobExecutionOutcome + Send + 'static,
{
    fn execute(
        &self,
        job: HubBotJobRecord,
        cancellation: CancellationToken,
        steering: SteeringReceiver,
    ) -> JobExecutionFuture {
        let future = (self)(job, cancellation, steering);
        Box::pin(async move { future.await.into_job_execution_outcome() })
    }
}

/// SQLite, validation, lifecycle, and steering errors.
#[derive(Debug, Error)]
pub enum JobsError {
    #[error("sqlite error: {0}")]
    Sqlite(#[from] rusqlite::Error),
    #[error("json error: {0}")]
    Json(#[from] serde_json::Error),
    #[error("invalid job data: {0}")]
    InvalidData(String),
    #[error("job validation failed: {0}")]
    Validation(String),
    #[error("job not found: {0}")]
    NotFound(i64),
    #[error("job is not active: {0}")]
    NotActive(i64),
    #[error("job steering channel is unavailable: {0}")]
    SteeringUnavailable(String),
    #[error("stale_revision: {0}")]
    StaleRevision(String),
    #[error("not_found: {0}")]
    MissingData(String),
    #[error("stale inbox claim token: {0}")]
    StaleInboxClaimToken(String),
}

struct QueuedJob {
    id: i64,
    executor: Arc<dyn JobExecutor>,
    cancellation: CancellationToken,
    steering_tx: SteeringSender,
    steering_rx: Option<SteeringReceiver>,
}

struct RunningJob {
    cancellation: CancellationToken,
    steering_tx: SteeringSender,
}

type ReportCallback = Arc<dyn Fn(HubBotJobReport) + Send + Sync + 'static>;

struct PoolInner {
    db: Mutex<Connection>,
    max_concurrent_jobs: usize,
    queue: Mutex<VecDeque<QueuedJob>>,
    running: Mutex<HashMap<i64, RunningJob>>,
    foreground_depth: Mutex<usize>,
    deferred_reports: Mutex<Vec<HubBotJobReport>>,
    emitted_batches: Mutex<HashSet<String>>,
    on_report: ReportCallback,
    /// Lease identity granted to every job this pool runs. Recovery sweeps
    /// use it to tell a live executor's lease from a dead process's lease.
    lease_owner: String,
    /// Running turns and jobs, shared by every engine using this pool.
    live_turns: LiveTurnRegistry,
    /// Rows this process already re-queued, so a repeated recovery call
    /// never consumes a second attempt.
    recovered: Mutex<HashSet<i64>>,
    /// Woken when a confirmation card was staged, answered or finished.
    cards_changed: tokio::sync::Notify,
    /// Woken whenever any job changes lifecycle status (settled, waiting,
    /// cancelled, or closed out-of-band by plan sync) so waiters never poll.
    job_state_changed: tokio::sync::Notify,
}

impl PoolInner {
    fn lock_db(&self) -> MutexGuard<'_, Connection> {
        self.db.lock().unwrap_or_else(|error| error.into_inner())
    }

    fn lock_queue(&self) -> MutexGuard<'_, VecDeque<QueuedJob>> {
        self.queue.lock().unwrap_or_else(|error| error.into_inner())
    }

    fn lock_running(&self) -> MutexGuard<'_, HashMap<i64, RunningJob>> {
        self.running
            .lock()
            .unwrap_or_else(|error| error.into_inner())
    }

    fn pump_queue(self: &Arc<Self>) {
        if let Err(error) = self.try_pump_queue() {
            tracing::error!(error = %error, "failed to drain HubBot job queue");
        }
    }

    fn try_pump_queue(self: &Arc<Self>) -> Result<(), JobsError> {
        loop {
            if self.lock_running().len() >= self.max_concurrent_jobs {
                return Ok(());
            }
            let Some(mut queued) = self.lock_queue().pop_front() else {
                return Ok(());
            };
            let id = queued.id;
            let now = Utc::now();
            let updated = {
                let conn = self.lock_db();
                let marked = conn.execute(
                    "UPDATE hubbot_jobs
                     SET status = ?1, started_at = ?2,
                         recovery_attempts = recovery_attempts + ((resume_flags & ?4 != 0) AND (resume_flags & ?5 = 0)),
                         resume_flags = resume_flags & ~(?4 | ?5)
                     WHERE id = ?3 AND status = 'queued'",
                    params![
                        HubBotJobStatus::Running.as_str(),
                        format_time(now),
                        id,
                        RESUME_FLAG_PENDING,
                        RESUME_FLAG_ATTEMPT_COUNTED,
                    ],
                )?;
                if marked > 0
                    && let Err(error) = acquire_job_lease(
                        &conn,
                        id,
                        &self.lease_owner,
                        JOB_LEASE_TTL_MS,
                        now.timestamp_millis(),
                    )
                {
                    tracing::warn!(
                        job_id = id,
                        error = %error,
                        "failed to acquire job lease; continuing without one"
                    );
                }
                Ok::<usize, rusqlite::Error>(marked)
            };
            match updated {
                Ok(0) => continue,
                Ok(_) => {}
                Err(error) => {
                    self.lock_queue().push_front(queued);
                    return Err(error.into());
                }
            }
            let record = match self.require_job(id) {
                Ok(record) => record,
                Err(error) => {
                    return Err(error);
                }
            };
            let Some(steering_rx) = queued.steering_rx.take() else {
                return Err(JobsError::InvalidData(format!(
                    "job {id} lost its steering receiver"
                )));
            };
            self.lock_running().insert(
                id,
                RunningJob {
                    cancellation: queued.cancellation.clone(),
                    steering_tx: queued.steering_tx.clone(),
                },
            );
            let future = queued
                .executor
                .execute(record, queued.cancellation.clone(), steering_rx);
            let inner = Arc::clone(self);
            inner.spawn_lease_heartbeat(id);
            tokio::spawn(async move {
                let outcome = future.await;
                inner.finish_from_executor(id, outcome);
            });
        }
    }

    fn finish_from_executor(self: &Arc<Self>, id: i64, outcome: JobExecutionOutcome) {
        let token_cancelled = self
            .lock_running()
            .get(&id)
            .is_some_and(|running| running.cancellation.is_cancelled());
        let JobExecutionOutcome {
            mut result,
            receipt,
            trace,
            read_outside,
            card,
        } = outcome;
        let words = match &mut result {
            Ok(summary) if read_outside => Some((
                std::mem::replace(summary, READ_OUTSIDE_RESULT.to_owned()),
                card,
            )),
            _ => None,
        };
        let terminal = if token_cancelled {
            TerminalOutcome::Cancelled {
                reason: "job cancelled".to_owned(),
            }
        } else {
            match result {
                Ok(summary) => TerminalOutcome::Completed { summary },
                Err(error) => TerminalOutcome::Failed { error },
            }
        };
        if let Err(error) = self.settle_job(id, terminal, receipt, trace, words) {
            tracing::error!(job_id = id, error = %error, "failed to settle HubBot job");
        }
    }

    /// Keep one running job's lease alive until its executor settles or pauses.
    /// The loop refreshes the heartbeat periodically and exits once the row is
    /// no longer `running`; lease clearing itself happens in `settle_job`.
    fn spawn_lease_heartbeat(self: &Arc<Self>, job_id: i64) {
        let inner = Arc::clone(self);
        let owner = self.lease_owner.clone();
        tokio::spawn(async move {
            let mut interval =
                tokio::time::interval(Duration::from_millis(JOB_LEASE_HEARTBEAT_INTERVAL_MS));
            interval.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
            interval.tick().await;
            loop {
                interval.tick().await;
                let still_running = {
                    let conn = inner.lock_db();
                    if let Err(error) = touch_job_heartbeat(
                        &conn,
                        job_id,
                        &owner,
                        JOB_LEASE_TTL_MS,
                        Utc::now().timestamp_millis(),
                    ) {
                        tracing::warn!(
                            job_id,
                            error = %error,
                            "job lease heartbeat refresh failed"
                        );
                    }
                    job_status_is_running(&conn, job_id)
                };
                if !still_running {
                    break;
                }
            }
        });
    }

    fn settle_job(
        self: &Arc<Self>,
        id: i64,
        terminal: TerminalOutcome,
        receipt: Option<UsageReceipt>,
        trace: Option<TurnTrace>,
        // The result in full and the card it shows, when the record may not hold them.
        words: Option<(String, Option<String>)>,
    ) -> Result<bool, JobsError> {
        let now = Utc::now();
        {
            // ONE guard, ONE SQLite transaction: the `hubbot_jobs` status
            // transition, the linked-plan bookkeeping, and the pending-inbox
            // settlement below all commit atomically. No helper called in
            // this scope may re-acquire `lock_db()` — the guard is already
            // held here, so a recursive acquisition would self-deadlock the
            // whole pool (PR #505).
            let mut conn = self.lock_db();
            let tx = conn.transaction()?;
            let current = query_optional_record(&tx, id)?;
            let Some(current) = current else {
                return Err(JobsError::NotFound(id));
            };
            if current.is_terminal() {
                return Ok(false);
            }
            let (current_recovery_attempts, current_resume_flags): (i64, i64) = tx.query_row(
                "SELECT recovery_attempts, resume_flags FROM hubbot_jobs WHERE id = ?",
                params![id],
                |row| Ok((row.get(0)?, row.get(1)?)),
            )?;
            let (
                status,
                result_summary,
                error,
                progress_detail,
                finished_at,
                next_recovery_attempts,
                next_resume_flags,
                recovery_alert_pending,
            ) = match terminal {
                TerminalOutcome::Completed { ref summary } => {
                    let linked_plan = linked_working_plan_for_job(&tx, &current)?;
                    if let Some(plan) = linked_plan
                        .as_ref()
                        .filter(|plan| plan.has_unfinished_steps())
                    {
                        (
                            HubBotJobStatus::Waiting,
                            Some(summary.clone()),
                            None,
                            plan.waiting_progress_detail(),
                            None,
                            // Keep recovery_attempts strictly monotonic for audit
                            // telemetry; clear only the per-step transient retry
                            // latch because this step succeeded cleanly. The
                            // confirmed-completion bit records that this turn
                            // genuinely ran to success — reconciliation may
                            // trust it (and only it) to mark inbox rows applied.
                            current_recovery_attempts,
                            (current_resume_flags & !RESUME_FLAG_TRANSIENT_RETRY_PENDING)
                                | RESUME_FLAG_COMPLETED_CONFIRMED,
                            false,
                        )
                    } else {
                        (
                            HubBotJobStatus::Completed,
                            Some(summary.clone()),
                            None,
                            None,
                            Some(format_time(now)),
                            current_recovery_attempts,
                            (current_resume_flags & !RESUME_FLAG_TRANSIENT_RETRY_PENDING)
                                | RESUME_FLAG_COMPLETED_CONFIRMED,
                            false,
                        )
                    }
                }
                TerminalOutcome::ForceCompleted { ref summary } => (
                    HubBotJobStatus::Completed,
                    summary.clone(),
                    None,
                    None,
                    Some(format_time(now)),
                    current_recovery_attempts,
                    // A force completion never executed the consuming turn,
                    // so it can never confirm one.
                    current_resume_flags
                        & !(RESUME_FLAG_TRANSIENT_RETRY_PENDING | RESUME_FLAG_COMPLETED_CONFIRMED),
                    false,
                ),
                TerminalOutcome::Failed { ref error } => {
                    let linked_plan = linked_working_plan_for_job(&tx, &current)?;
                    if let Some(plan) = linked_plan
                        .as_ref()
                        .filter(|plan| plan.has_unfinished_steps())
                    {
                        let step_retry_unused =
                            current_resume_flags & RESUME_FLAG_TRANSIENT_RETRY_PENDING == 0;
                        let lifetime_budget_left =
                            current_recovery_attempts < MAX_MULTI_STEP_RECOVERY_ATTEMPTS;
                        if is_transient_job_error(error)
                            && step_retry_unused
                            && lifetime_budget_left
                        {
                            (
                                HubBotJobStatus::Waiting,
                                None,
                                Some(error.clone()),
                                Some(transient_waiting_progress_detail(plan, error)),
                                None,
                                current_recovery_attempts.saturating_add(1),
                                // A transient retry parks the turn — it did
                                // NOT run to success, so the confirmed bit
                                // must stay clear for reconciliation.
                                (current_resume_flags | RESUME_FLAG_TRANSIENT_RETRY_PENDING)
                                    & !RESUME_FLAG_COMPLETED_CONFIRMED,
                                false,
                            )
                        } else {
                            (
                                HubBotJobStatus::Failed,
                                None,
                                Some(error.clone()),
                                None,
                                Some(format_time(now)),
                                current_recovery_attempts,
                                current_resume_flags & !RESUME_FLAG_COMPLETED_CONFIRMED,
                                true,
                            )
                        }
                    } else {
                        (
                            HubBotJobStatus::Failed,
                            None,
                            Some(error.clone()),
                            None,
                            Some(format_time(now)),
                            current_recovery_attempts,
                            current_resume_flags & !RESUME_FLAG_COMPLETED_CONFIRMED,
                            false,
                        )
                    }
                }
                TerminalOutcome::Cancelled { ref reason } => {
                    if let Some(plan) = linked_working_plan_for_job(&tx, &current)? {
                        let _ = tx.execute(
                            "DELETE FROM hubbot_working_plans
                             WHERE scope_key = ? AND instance_id = ?",
                            params![plan.scope_key, plan.instance_id],
                        );
                    }
                    (
                        HubBotJobStatus::Cancelled,
                        None,
                        Some(reason.clone()),
                        None,
                        Some(format_time(now)),
                        current_recovery_attempts,
                        current_resume_flags
                            & !(RESUME_FLAG_TRANSIENT_RETRY_PENDING
                                | RESUME_FLAG_COMPLETED_CONFIRMED),
                        false,
                    )
                }
            };
            let merged_receipt = merge_usage_receipts(current.receipt.as_ref(), receipt);
            let receipt_values = receipt_sql_values(merged_receipt.as_ref());
            let effective_trace = trace.as_ref().or(current.trace.as_ref());
            let trace_json = effective_trace.and_then(|trace| serde_json::to_string(trace).ok());
            // A settle that leaves the job waiting for a transient retry keeps
            // the resume payload: the retry still needs the follow-up prompt
            // and report context that drove the failed step. Every other
            // settle consumed that step, so the payload is cleared, and the
            // inbox rows attached to this job settle with it in the SAME
            // transaction below — never at claim time, and `applied` only
            // for a turn that ran to confirmed success.
            let keep_pending_resume = next_resume_flags & RESUME_FLAG_TRANSIENT_RETRY_PENDING != 0;
            // Strict applied semantics (PR #505): ONLY a genuine
            // `TerminalOutcome::Completed` marks the consumed rows `applied`.
            // A transient failure parks them back in `pending` so the retry
            // (or the next reopen's drain) re-applies them exactly once;
            // every other terminal outcome — Failed, Cancelled,
            // ForceCompleted, exhausted recovery budget — marks them
            // explicitly `unapplied` so an unprocessed report is NEVER
            // silently recorded as applied.
            let inbox_settlement = match &terminal {
                TerminalOutcome::Completed { .. } => PendingReportSettlement::Applied,
                TerminalOutcome::ForceCompleted { .. } => PendingReportSettlement::Unapplied(
                    "job force-completed without executing the report turn".to_owned(),
                ),
                TerminalOutcome::Cancelled { reason } => PendingReportSettlement::Unapplied(
                    format!("job cancelled before consuming the report: {reason}"),
                ),
                TerminalOutcome::Failed { error } => {
                    if keep_pending_resume {
                        PendingReportSettlement::RetryPending
                    } else {
                        PendingReportSettlement::Unapplied(format!(
                            "job failed before consuming the report: {error}"
                        ))
                    }
                }
            };
            let updated = tx.execute(
                "UPDATE hubbot_jobs
                 SET status = ?, progress_detail = ?, result_summary = ?, error = ?, finished_at = ?,
                     recovery_attempts = ?, resume_flags = ?, recovery_alert_pending = ?,
                     input_tokens = ?, output_tokens = ?, total_tokens = ?,
                     tool_calls = ?, duration_ms = ?, provider = ?, model = ?,
                     cost_usd = ?, cost_status = ?, trace_json = ?,
                     lease_owner = NULL, lease_expires_at_ms = NULL,
                     heartbeat_at_ms = NULL,
                     pending_resume_json = CASE WHEN ? THEN pending_resume_json ELSE NULL END
                 WHERE id = ? AND status IN ('queued','running','waiting')",
                params![
                    status.as_str(),
                    progress_detail,
                    result_summary,
                    error,
                    finished_at,
                    next_recovery_attempts,
                    next_resume_flags,
                    recovery_alert_pending,
                    receipt_values.input_tokens,
                    receipt_values.output_tokens,
                    receipt_values.total_tokens,
                    receipt_values.tool_calls,
                    receipt_values.duration_ms,
                    receipt_values.provider,
                    receipt_values.model,
                    receipt_values.cost_usd,
                    receipt_values.cost_status,
                    trace_json,
                    keep_pending_resume,
                    id,
                ],
            )?;
            if updated == 0 {
                return Ok(false);
            }
            // Same transaction as the status transition above: the job row
            // and its inbox rows can never disagree, and a crash between the
            // two is impossible — there is no "in between" left to crash in.
            settle_pending_reports_tx(&tx, id, inbox_settlement)?;
            tx.commit()?;
        }
        self.lock_running().remove(&id);
        self.job_state_changed.notify_waiters();

        let record = self.require_job(id)?;
        if let Some(mut report) = self.report_for_terminal(&record)? {
            if record.result_summary.as_deref() == Some(READ_OUTSIDE_RESULT)
                && report.batch_id.is_none()
                && let Some((words, card)) = words
            {
                report.text = format_single_job_report(&HubBotJobRecord {
                    result_summary: Some(words),
                    ..record
                });
                report.read_outside = true;
                report.card = card;
            }
            self.emit_or_defer(report);
        }
        self.pump_queue();
        Ok(true)
    }

    fn require_job(&self, id: i64) -> Result<HubBotJobRecord, JobsError> {
        let conn = self.lock_db();
        query_optional_record(&conn, id)?.ok_or(JobsError::NotFound(id))
    }

    fn report_for_terminal(
        &self,
        record: &HubBotJobRecord,
    ) -> Result<Option<HubBotJobReport>, JobsError> {
        let Some(batch_id) = record
            .batch_id
            .clone()
            .filter(|value| !value.trim().is_empty())
        else {
            return Ok(Some(HubBotJobReport {
                batch_id: None,
                jobs: vec![record.clone()],
                text: format_single_job_report(record),
                read_outside: false,
                card: None,
            }));
        };
        let jobs = {
            let conn = self.lock_db();
            query_batch_records(&conn, &batch_id)?
        };
        if jobs.iter().any(|job| !job.is_terminal()) {
            return Ok(None);
        }
        {
            let mut emitted = self
                .emitted_batches
                .lock()
                .unwrap_or_else(|error| error.into_inner());
            if !emitted.insert(batch_id.clone()) {
                return Ok(None);
            }
        }
        Ok(Some(HubBotJobReport {
            batch_id: Some(batch_id.clone()),
            text: format_batch_jobs_report(&batch_id, &jobs),
            jobs,
            read_outside: false,
            card: None,
        }))
    }

    fn emit_or_defer(&self, report: HubBotJobReport) {
        let defer = {
            let depth = self
                .foreground_depth
                .lock()
                .unwrap_or_else(|error| error.into_inner());
            *depth > 0
        };
        if defer {
            self.deferred_reports
                .lock()
                .unwrap_or_else(|error| error.into_inner())
                .push(report);
        } else {
            self.deliver_report(report);
        }
    }

    fn deliver_report(&self, report: HubBotJobReport) {
        let callback = Arc::clone(&self.on_report);
        let _ = std::panic::catch_unwind(AssertUnwindSafe(|| callback(report)));
    }

    fn enter_foreground(&self) {
        let mut depth = self
            .foreground_depth
            .lock()
            .unwrap_or_else(|error| error.into_inner());
        *depth = depth.saturating_add(1);
    }

    fn exit_foreground(&self) {
        let reports = {
            let mut depth = self
                .foreground_depth
                .lock()
                .unwrap_or_else(|error| error.into_inner());
            if *depth == 0 {
                return;
            }
            *depth -= 1;
            if *depth == 0 {
                self.deferred_reports
                    .lock()
                    .unwrap_or_else(|error| error.into_inner())
                    .drain(..)
                    .collect::<Vec<_>>()
            } else {
                Vec::new()
            }
        };
        for report in reports {
            self.deliver_report(report);
        }
    }
}

#[derive(Clone, Debug)]
enum TerminalOutcome {
    Completed { summary: String },
    ForceCompleted { summary: Option<String> },
    Failed { error: String },
    Cancelled { reason: String },
}

/// RAII guard for an active foreground chat turn. While any guard is alive,
/// completion reports are queued; dropping/exiting the last guard flushes
/// them in arrival order.
pub struct ForegroundTurnGuard {
    inner: Option<Arc<PoolInner>>,
}

impl ForegroundTurnGuard {
    /// Explicitly end this foreground turn. Equivalent to dropping the guard.
    pub fn exit_foreground_turn(mut self) {
        self.finish();
    }

    fn finish(&mut self) {
        if let Some(inner) = self.inner.take() {
            inner.exit_foreground();
        }
    }
}

impl Drop for ForegroundTurnGuard {
    fn drop(&mut self) {
        self.finish();
    }
}

/// FIFO, bounded, SQLite-backed two-session work pool.
#[derive(Clone)]
pub struct WorkSessionPool {
    inner: Arc<PoolInner>,
}

impl WorkSessionPool {
    /// Open or create the job database, install indexes, and recover rows
    /// left active by a previous process (see
    /// [`Self::recover_interrupted_jobs`]). Executors are in-memory, so
    /// re-queued rows wait for [`Self::resume_job`] to attach a new one.
    pub fn new<F>(
        db_path: impl AsRef<Path>,
        max_concurrent_jobs: usize,
        on_report: F,
    ) -> Result<Self, JobsError>
    where
        F: Fn(HubBotJobReport) + Send + Sync + 'static,
    {
        let conn = Connection::open(db_path)?;
        initialize_schema(&conn)?;
        // A fresh pool open means the previous process is gone: release its
        // still-`pending` drain claims so the startup drain never waits out
        // a dead holder's lease. `queued` rows keep their tokens — the job
        // that owns them is recovered separately below.
        release_stale_pending_report_claims(&conn)?;
        let requested = u32::try_from(max_concurrent_jobs).unwrap_or(u32::MAX);
        let pool = Self {
            inner: Arc::new(PoolInner {
                db: Mutex::new(conn),
                max_concurrent_jobs: hubbot_policy_core::clamp_concurrent_jobs(requested) as usize,
                queue: Mutex::new(VecDeque::new()),
                running: Mutex::new(HashMap::new()),
                foreground_depth: Mutex::new(0),
                deferred_reports: Mutex::new(Vec::new()),
                emitted_batches: Mutex::new(HashSet::new()),
                on_report: Arc::new(on_report),
                lease_owner: format!("hubbot-rig-pool-{}", std::process::id()),
                live_turns: LiveTurnRegistry::default(),
                recovered: Mutex::new(HashSet::new()),
                cards_changed: tokio::sync::Notify::new(),
                job_state_changed: tokio::sync::Notify::new(),
            }),
        };
        pool.recover_interrupted_jobs()?;
        Ok(pool)
    }

    /// Wait until any job changes lifecycle status. Callers should pin and
    /// enable the returned future BEFORE inspecting SQLite state so no
    /// transition can be missed.
    pub(crate) fn job_state_notified(&self) -> tokio::sync::futures::Notified<'_> {
        self.inner.job_state_changed.notified()
    }

    /// Live execution telemetry registry (in memory only).
    pub fn live_turns(&self) -> LiveTurnRegistry {
        self.inner.live_turns.clone()
    }

    /// Settle rows orphaned by a previous process. `background` / `routine`
    /// rows — plus `detached_turn` rows that were resumed from `waiting` or
    /// carry an unfinished linked working plan — go back to `queued` when
    /// recovery budget remains; over budget they fail and are flagged for a
    /// CEO alert. Plain one-shot `detached_turn` rows fail immediately without
    /// re-queueing (their effects were already delivered live). Returns the
    /// number of rows changed.
    pub fn recover_interrupted_jobs(&self) -> Result<usize, JobsError> {
        let mut live: HashSet<i64> = self.inner.lock_running().keys().copied().collect();
        live.extend(self.inner.lock_queue().iter().map(|queued| queued.id));
        let mut recovered = self
            .inner
            .recovered
            .lock()
            .unwrap_or_else(|error| error.into_inner());
        live.extend(recovered.iter().copied());

        let mut conn = self.inner.lock_db();
        let tx = conn.transaction()?;
        let rows = {
            let mut statement = tx.prepare(
                "SELECT id, kind, status, recovery_attempts, resume_flags FROM hubbot_jobs
                 WHERE status IN ('queued', 'running') ORDER BY id",
            )?;
            let rows = statement.query_map([], |row| {
                Ok((
                    row.get::<_, i64>(0)?,
                    row.get::<_, String>(1)?,
                    row.get::<_, String>(2)?,
                    row.get::<_, i64>(3)?,
                    row.get::<_, i64>(4)?,
                ))
            })?;
            rows.collect::<Result<Vec<_>, _>>()?
        };
        let finished_at = format_time(Utc::now());
        let mut changed = 0;
        let mut requeued = Vec::new();
        for (id, kind, status, attempts, resume_flags) in rows {
            if live.contains(&id) {
                continue;
            }
            let resumable = is_job_resumable_on_restart(&tx, id, &kind, resume_flags)?;
            let already_requeued_for_dispatch = status == "queued"
                && (resume_flags & (RESUME_FLAG_PENDING | RESUME_FLAG_ATTEMPT_COUNTED))
                    == (RESUME_FLAG_PENDING | RESUME_FLAG_ATTEMPT_COUNTED);
            if resumable && already_requeued_for_dispatch {
                // Lease recovery already queued and charged this row before
                // the restart; preserve it ready for `resumable_jobs()` without
                // consuming another attempt or failing it prematurely.
                requeued.push(id);
                continue;
            }
            let max_attempts =
                effective_recovery_budget(&tx, id, resume_flags, DEFAULT_MAX_RECOVERY_ATTEMPTS)?;
            changed += if resumable && attempts < max_attempts {
                requeued.push(id);
                tx.execute(
                    "UPDATE hubbot_jobs
                     SET status = 'queued', resume_flags = (resume_flags | ?) & ~?,
                         error = NULL, progress_detail = NULL,
                         lease_owner = NULL, lease_expires_at_ms = NULL, heartbeat_at_ms = NULL
                     WHERE id = ?",
                    params![RESUME_FLAG_PENDING, RESUME_FLAG_ATTEMPT_COUNTED, id],
                )?
            } else {
                let error = if resumable {
                    RESTART_BUDGET_EXHAUSTED_ERROR
                } else {
                    INTERRUPTED_ERROR
                };
                tx.execute(
                    "UPDATE hubbot_jobs
                     SET status = 'failed', error = ?, finished_at = ?,
                         recovery_alert_pending = ?,
                         lease_owner = NULL, lease_expires_at_ms = NULL, heartbeat_at_ms = NULL
                     WHERE id = ?",
                    params![error, finished_at, resumable, id],
                )?
            };
        }
        tx.commit()?;
        recovered.extend(requeued);
        Ok(changed)
    }

    /// Re-queued rows that still have no executor in this process.
    pub fn resumable_jobs(&self) -> Result<Vec<HubBotJobRecord>, JobsError> {
        let queued: HashSet<i64> = self.inner.lock_queue().iter().map(|job| job.id).collect();
        let conn = self.inner.lock_db();
        let mut statement = conn.prepare(&format!(
            "SELECT id, kind, resume_flags FROM hubbot_jobs
             WHERE status = 'queued' AND resume_flags & {RESUME_FLAG_PENDING} != 0
             ORDER BY id"
        ))?;
        let rows = statement
            .query_map([], |row| {
                Ok((
                    row.get::<_, i64>(0)?,
                    row.get::<_, String>(1)?,
                    row.get::<_, i64>(2)?,
                ))
            })?
            .collect::<Result<Vec<_>, _>>()?;
        let mut resumable = Vec::new();
        for (id, kind, resume_flags) in rows {
            if queued.contains(&id) {
                continue;
            }
            if is_job_resumable_on_restart(&conn, id, &kind, resume_flags)?
                && let Some(record) = query_optional_record(&conn, id)?
            {
                resumable.push(record);
            }
        }
        Ok(resumable)
    }

    /// Attach a fresh executor to a re-queued row and schedule it.
    pub fn resume_job<E>(&self, id: i64, executor: E)
    where
        E: JobExecutor,
    {
        let (steering_tx, steering_rx) = steering_channel();
        {
            let mut queue = self.inner.lock_queue();
            if queue.iter().any(|queued| queued.id == id)
                || self.inner.lock_running().contains_key(&id)
            {
                return;
            }
            queue.push_back(QueuedJob {
                id,
                executor: Arc::new(executor),
                cancellation: CancellationToken::new(),
                steering_tx,
                steering_rx: Some(steering_rx),
            });
        }
        self.inner.pump_queue();
    }

    /// Jobs failed over the recovery budget whose CEO alert is not yet posted.
    pub fn pending_recovery_alerts(&self) -> Result<Vec<HubBotJobRecord>, JobsError> {
        self.select_job_ids(
            "SELECT id FROM hubbot_jobs WHERE recovery_alert_pending = 1 ORDER BY id",
        )?
        .into_iter()
        .map(|id| self.inner.require_job(id))
        .collect()
    }

    pub fn clear_recovery_alert(&self, id: i64) -> Result<(), JobsError> {
        self.inner.lock_db().execute(
            "UPDATE hubbot_jobs SET recovery_alert_pending = 0 WHERE id = ?",
            params![id],
        )?;
        Ok(())
    }

    /// How many resumed runs of this job were dispatched after a restart.
    pub fn recovery_attempts(&self, id: i64) -> Result<i64, JobsError> {
        self.job_integer("SELECT recovery_attempts FROM hubbot_jobs WHERE id = ?", id)
    }

    pub(crate) fn resume_flags(&self, id: i64) -> Result<i64, JobsError> {
        self.job_integer("SELECT resume_flags FROM hubbot_jobs WHERE id = ?", id)
    }

    /// The human request a job serves, as stored when it was queued.
    pub(crate) fn request_anchor(&self, id: i64) -> Option<RequestAnchor> {
        let stored = self.inner.lock_db().query_row(
            "SELECT request_anchor FROM hubbot_jobs WHERE id = ?",
            params![id],
            |row| row.get::<_, Option<String>>(0),
        );
        serde_json::from_str(&stored.ok()??).ok()
    }

    fn job_integer(&self, sql: &str, id: i64) -> Result<i64, JobsError> {
        Ok(self
            .inner
            .lock_db()
            .query_row(sql, params![id], |row| row.get(0))?)
    }

    fn select_job_ids(&self, sql: &str) -> Result<Vec<i64>, JobsError> {
        let conn = self.inner.lock_db();
        let mut statement = conn.prepare(sql)?;
        let ids = statement.query_map([], |row| row.get::<_, i64>(0))?;
        Ok(ids.collect::<Result<Vec<_>, _>>()?)
    }

    pub(crate) fn lock_db(&self) -> MutexGuard<'_, Connection> {
        self.inner.lock_db()
    }

    /// Enqueue a job and return its durable record immediately. The executor
    /// is only moved into the FIFO queue; no part of its future is awaited on
    /// the caller's foreground path.
    pub fn enqueue<E>(
        &self,
        input: HubBotJobInput,
        executor: E,
    ) -> Result<HubBotJobRecord, JobsError>
    where
        E: JobExecutor,
    {
        validate_input(&input)?;
        // Read before the database lock: a turn's lock always comes first.
        let request_message_id = current_request_message_id();
        let id = {
            let mut conn = self.inner.lock_db();
            let tx = conn.transaction()?;
            let id = insert_job_row(&tx, &input, HubBotJobStatus::Queued, false)?;
            if is_card_job(&input) {
                insert_progress_row(&tx, id, request_message_id)?;
            }
            // Same transaction as the insert: the claimed inbox rows become
            // `queued` on this job, and the resume payload names them, so a
            // crash between commit and executor start re-attaches the exact
            // report batch instead of double-digesting it.
            attach_pending_reports_tx(
                &tx,
                id,
                &PendingReportAttach {
                    report_keys: input.inbox_report_keys.clone(),
                    claim_tokens: input.inbox_claim_tokens.clone(),
                    followup_prompt: Some(input.prompt.clone()),
                    report_context_json: input
                        .report_context
                        .as_ref()
                        .and_then(|context| serde_json::to_string(context).ok()),
                },
            )?;
            tx.commit()?;
            id
        };
        let (steering_tx, steering_rx) = steering_channel();
        self.inner.lock_queue().push_back(QueuedJob {
            id,
            executor: Arc::new(executor),
            cancellation: CancellationToken::new(),
            steering_tx,
            steering_rx: Some(steering_rx),
        });
        self.inner.pump_queue();
        self.inner.require_job(id)
    }

    /// Adopt an already detached foreground work turn. The supplied token
    /// remains the turn's independent cancellation handle; the join handle is
    /// monitored so normal reporting, batching, and crash recovery still work.
    ///
    /// When a watched turn detaches in a room that already holds an open
    /// `waiting` job for the active goal/working plan, that same job row is
    /// resumed (`waiting` -> `running`) instead of creating a fragmented
    /// duplicate card.
    pub fn register_detached<O>(
        &self,
        mut input: HubBotJobInput,
        token: CancellationToken,
        telemetry: &TurnLiveTelemetry,
        handle: JoinHandle<O>,
    ) -> Result<HubBotJobRecord, JobsError>
    where
        O: IntoJobExecutionOutcome + Send + 'static,
    {
        input.kind = HubBotJobKind::DetachedTurn;
        validate_input(&input)?;
        // Read before the database lock: a turn's lock always comes first.
        let request_message_id = telemetry.request_message_id();
        let watched = is_card_job(&input);
        let now = Utc::now();
        let (id, resumed_existing) = {
            let conn = self.inner.lock_db();
            let waiting_match = if watched {
                input.source_room_id.as_deref().and_then(|room_id| {
                    find_waiting_job_for_room_conn(&conn, room_id)
                        .ok()
                        .flatten()
                })
            } else {
                None
            };
            if let Some(waiting) = waiting_match {
                let updated = conn.execute(
                    "UPDATE hubbot_jobs
                     SET status = 'running', finished_at = NULL, progress_detail = NULL,
                         error = NULL, resume_flags = resume_flags | ?
                     WHERE id = ? AND status = 'waiting'",
                    params![RESUME_FLAG_RESUMED_FROM_WAITING, waiting.id],
                )?;
                if updated == 1 {
                    if let Err(error) = acquire_job_lease(
                        &conn,
                        waiting.id,
                        &self.inner.lease_owner,
                        JOB_LEASE_TTL_MS,
                        now.timestamp_millis(),
                    ) {
                        tracing::warn!(
                            job_id = waiting.id,
                            error = %error,
                            "failed to acquire lease while resuming waiting detached job"
                        );
                    }
                    (waiting.id, true)
                } else {
                    let id = insert_job_row(&conn, &input, HubBotJobStatus::Running, true)?;
                    if watched {
                        insert_progress_row(&conn, id, request_message_id)?;
                    }
                    (id, false)
                }
            } else {
                let id = insert_job_row(&conn, &input, HubBotJobStatus::Running, true)?;
                if watched {
                    insert_progress_row(&conn, id, request_message_id)?;
                }
                (id, false)
            }
        };
        telemetry.set_watched(watched);
        // The turn may have written its steps before it became a job.
        telemetry.set_job_id(id);
        if let Some(plan) = telemetry.job_plan() {
            self.save_job_plan(id, &plan)?;
        }
        let (steering_tx, steering_rx) = steering_channel();
        telemetry.attach_steering(steering_rx);
        self.inner.lock_running().insert(
            id,
            RunningJob {
                cancellation: token,
                steering_tx,
            },
        );
        if resumed_existing {
            self.inner.spawn_lease_heartbeat(id);
        }
        let inner = Arc::clone(&self.inner);
        tokio::spawn(async move {
            let outcome = match handle.await {
                Ok(outcome) => outcome.into_job_execution_outcome(),
                Err(error) => JobExecutionOutcome::from_result(Err(format!(
                    "detached job join failure: {error}"
                ))),
            };
            inner.finish_from_executor(id, outcome);
        });
        self.inner.require_job(id)
    }

    /// Resume an existing `waiting` job in place (`waiting` -> `queued` ->
    /// `running`) so follow-up turns and bot reports advance the same goal-unit
    /// job card instead of spawning fragmented duplicate jobs.
    pub fn resume_waiting_job<E>(
        &self,
        id: i64,
        steering_note: Option<&str>,
        executor: E,
    ) -> Result<HubBotJobRecord, JobsError>
    where
        E: JobExecutor,
    {
        self.resume_waiting_job_with_payload(id, steering_note, None, executor)
    }

    /// Resume a `waiting` job while persisting the crash-safe resume intent
    /// (`hubbot_jobs.pending_resume_json`) and the claimed inbox-row attach
    /// in the SAME SQLite transaction as the `waiting -> queued` commit.
    ///
    /// A crash after that commit but before the in-memory executor closure
    /// runs leaves the job `queued` with the full resume payload on disk:
    /// restart recovery ([`crate::engine`]) restores the follow-up prompt,
    /// bot-report context, attachments metadata, and request anchor instead
    /// of falling back to the job's original prompt, and settlement marks
    /// exactly the attached inbox rows `applied`. `pending_resume` of `None`
    /// keeps any previously persisted resume intent untouched.
    pub(crate) fn resume_waiting_job_with_payload<E>(
        &self,
        id: i64,
        steering_note: Option<&str>,
        pending_resume: Option<&PendingResumePayload>,
        executor: E,
    ) -> Result<HubBotJobRecord, JobsError>
    where
        E: JobExecutor,
    {
        {
            let mut conn = self.inner.lock_db();
            let tx = conn.transaction()?;
            let current = query_optional_record(&tx, id)?.ok_or(JobsError::NotFound(id))?;
            if current.status != HubBotJobStatus::Waiting {
                return Err(JobsError::NotActive(id));
            }
            let note = steering_note
                .map(str::trim)
                .filter(|value| !value.is_empty());
            let notes_json = if let Some(note) = note {
                let mut notes = current.steering_notes();
                notes.push(note.to_owned());
                serde_json::to_string(&notes)?
            } else {
                current.steering_notes_json.clone()
            };
            let pending_resume_json = match pending_resume {
                Some(payload) => serde_json::to_string(payload)?,
                // `NULL` keeps any previously persisted resume intent intact
                // (see the `COALESCE` below) — a plain resume never wipes a
                // durable follow-up a crash left queued.
                None => String::new(),
            };
            let updated = tx.execute(
                "UPDATE hubbot_jobs
                     SET status = 'queued', finished_at = NULL, progress_detail = NULL,
                         error = NULL, steering_notes_json = ?,
                         pending_resume_json = COALESCE(NULLIF(?, ''), pending_resume_json),
                         resume_flags = resume_flags | ?
                     WHERE id = ? AND status = 'waiting'",
                params![
                    notes_json,
                    pending_resume_json,
                    RESUME_FLAG_RESUMED_FROM_WAITING,
                    id
                ],
            )?;
            if updated == 0 {
                return Err(JobsError::NotActive(id));
            }
            if let Some(payload) = pending_resume {
                attach_pending_reports_tx(
                    &tx,
                    id,
                    &PendingReportAttach {
                        report_keys: payload.inbox_report_keys.clone(),
                        claim_tokens: payload.inbox_claim_tokens.clone(),
                        followup_prompt: payload.turn_prompt_override.clone(),
                        report_context_json: payload
                            .report_context
                            .as_ref()
                            .and_then(|context| serde_json::to_string(context).ok()),
                    },
                )?;
            }
            tx.commit()?;
        }
        let (steering_tx, steering_rx) = steering_channel();
        self.inner.lock_queue().push_back(QueuedJob {
            id,
            executor: Arc::new(executor),
            cancellation: CancellationToken::new(),
            steering_tx,
            steering_rx: Some(steering_rx),
        });
        self.inner.pump_queue();
        self.inner.require_job(id)
    }

    /// Explicitly finalize an open `waiting` job as `completed` (e.g. operator
    /// or system closeout).
    pub fn complete_waiting_job(
        &self,
        id: i64,
        summary: Option<&str>,
    ) -> Result<HubBotJobRecord, JobsError> {
        let current = self.inner.require_job(id)?;
        if current.is_terminal() {
            return Ok(current);
        }
        if current.status != HubBotJobStatus::Waiting {
            return Err(JobsError::NotActive(id));
        }
        let summary = summary
            .map(str::trim)
            .filter(|value| !value.is_empty())
            .map(str::to_owned)
            .or(current.result_summary);
        self.inner.settle_job(
            id,
            TerminalOutcome::ForceCompleted { summary },
            None,
            None,
            None,
        )?;
        self.inner.require_job(id)
    }

    /// Return the live `WorkingPlan` linked to `job_id`, if any.
    pub fn linked_working_plan(&self, job_id: i64) -> Result<Option<WorkingPlan>, JobsError> {
        let conn = self.inner.lock_db();
        let Some(job) = query_optional_record(&conn, job_id)? else {
            return Ok(None);
        };
        linked_working_plan_for_job(&conn, &job)
    }

    /// Find the newest `waiting` job linked to `(scope_key, instance_id)`.
    pub fn find_waiting_job_for_plan(
        &self,
        scope_key: &str,
        instance_id: Option<&str>,
    ) -> Result<Option<HubBotJobRecord>, JobsError> {
        let scope_key = validate_scope_key(scope_key)?;
        let conn = self.inner.lock_db();
        find_waiting_job_for_plan_conn(&conn, &scope_key, instance_id)
    }

    /// Find the newest open (`waiting`, `running`, or `queued`) job linked to
    /// `(scope_key, instance_id)`. Prefers `waiting` when present so callers
    /// can resume directly, otherwise returns an active `running`/`queued` job
    /// so concurrent bot reports steer or sequence onto the same goal card.
    pub fn find_open_job_for_plan(
        &self,
        scope_key: &str,
        instance_id: Option<&str>,
    ) -> Result<Option<HubBotJobRecord>, JobsError> {
        let scope_key = validate_scope_key(scope_key)?;
        let conn = self.inner.lock_db();
        find_open_job_for_plan_conn(&conn, &scope_key, instance_id)
    }

    /// Find the newest `waiting` job in `room_id` whose linked working plan is
    /// still open with unfinished steps.
    pub fn find_waiting_job_for_room(
        &self,
        room_id: &str,
    ) -> Result<Option<HubBotJobRecord>, JobsError> {
        let conn = self.inner.lock_db();
        find_waiting_job_for_room_conn(&conn, room_id)
    }

    /// Begin a synchronous tracked routine job directly in `running` state.
    ///
    /// Unlike [`Self::enqueue`] and [`Self::register_detached`], this records
    /// the lifecycle row in `hubbot_jobs` (`kind = 'routine'`) without
    /// spawning a background executor or wiring the pool's completion report
    /// sink (`📋 [작업 완료]`), because routines own their single `⏰ [루틴]`
    /// chat post (or `[SILENT]` suppression).
    pub fn begin_sync_routine_job(
        &self,
        mut input: HubBotJobInput,
    ) -> Result<HubBotJobRecord, JobsError> {
        input.kind = HubBotJobKind::Routine;
        validate_input(&input)?;
        let id = {
            let conn = self.inner.lock_db();
            insert_job_row(&conn, &input, HubBotJobStatus::Running, true)?
        };
        self.inner.require_job(id)
    }

    /// Finish a synchronous tracked routine job directly in SQLite without
    /// calling `settle_job` so the pool's `on_report` chat auto-post callback
    /// is never triggered. This legacy entry point has no usage receipt or
    /// trace.
    pub fn finish_sync_routine_job(
        &self,
        id: i64,
        ok: bool,
        result_summary: Option<&str>,
        error: Option<&str>,
        reply_message_id: Option<i64>,
    ) -> Result<HubBotJobRecord, JobsError> {
        self.finish_sync_routine_job_with_receipt(
            id,
            ok,
            result_summary,
            error,
            reply_message_id,
            None,
            None,
        )
    }

    /// Receipt-aware synchronous routine settlement. The terminal update is
    /// deliberately guarded by the active-status predicate so a late finish or
    /// drop cleanup can never overwrite a row that was already settled or
    /// cancelled. Terminal rows are returned unchanged; only a genuinely
    /// missing id is `NotFound`.
    #[allow(clippy::too_many_arguments)]
    pub fn finish_sync_routine_job_with_receipt(
        &self,
        id: i64,
        ok: bool,
        result_summary: Option<&str>,
        error: Option<&str>,
        reply_message_id: Option<i64>,
        receipt: Option<UsageReceipt>,
        trace: Option<TurnTrace>,
    ) -> Result<HubBotJobRecord, JobsError> {
        let status = if ok {
            HubBotJobStatus::Completed
        } else {
            HubBotJobStatus::Failed
        };
        let finished_at = format_time(Utc::now());
        {
            let conn = self.inner.lock_db();
            let receipt = receipt.map(normalize_usage_receipt);
            let receipt_values = receipt_sql_values(receipt.as_ref());
            let trace_json = trace
                .as_ref()
                .and_then(|trace| serde_json::to_string(trace).ok());
            let updated = conn.execute(
                "UPDATE hubbot_jobs
                 SET status = ?, progress_detail = NULL, result_summary = ?, error = ?,
                     reply_message_id = ?, finished_at = ?,
                     input_tokens = ?, output_tokens = ?, total_tokens = ?,
                     tool_calls = ?, duration_ms = ?, provider = ?, model = ?,
                     cost_usd = ?, cost_status = ?, trace_json = ?
                 WHERE id = ? AND status IN ('queued','running')",
                params![
                    status.as_str(),
                    result_summary,
                    error,
                    reply_message_id,
                    finished_at,
                    receipt_values.input_tokens,
                    receipt_values.output_tokens,
                    receipt_values.total_tokens,
                    receipt_values.tool_calls,
                    receipt_values.duration_ms,
                    receipt_values.provider,
                    receipt_values.model,
                    receipt_values.cost_usd,
                    receipt_values.cost_status,
                    trace_json,
                    id,
                ],
            )?;
            if updated == 0 {
                drop(conn);
                return self.inner.require_job(id);
            }
        }
        self.inner.job_state_changed.notify_waiters();
        self.inner.require_job(id)
    }

    /// Deliver a follow-up instruction to the live job steering channel, then
    /// record it durably. An instruction the job can no longer take is refused
    /// and never recorded, so the row lists only what the job received.
    pub fn steer_job(&self, id: i64, message: &str) -> Result<(), JobsError> {
        let message = message.trim();
        if message.is_empty() {
            return Err(JobsError::Validation(
                "steering message must not be empty".to_owned(),
            ));
        }
        if self.inner.require_job(id)?.is_terminal() {
            return Err(JobsError::NotActive(id));
        }

        let sender = self
            .inner
            .lock_running()
            .get(&id)
            .map(|running| running.steering_tx.clone())
            .or_else(|| {
                self.inner
                    .lock_queue()
                    .iter()
                    .find(|queued| queued.id == id)
                    .map(|queued| queued.steering_tx.clone())
            });
        let Some(sender) = sender else {
            return Err(JobsError::SteeringUnavailable(format!(
                "job {id} has no live steering channel"
            )));
        };
        sender.send(message).map_err(|refused| {
            JobsError::SteeringUnavailable(match refused {
                SteeringRefused::Full => format!("job {id} has too many waiting instructions"),
                SteeringRefused::Closed => format!("job {id} no longer takes instructions"),
            })
        })?;

        let conn = self.inner.lock_db();
        let current = query_optional_record(&conn, id)?.ok_or(JobsError::NotFound(id))?;
        let mut notes = current.steering_notes();
        notes.push(message.to_owned());
        conn.execute(
            "UPDATE hubbot_jobs SET steering_notes_json = ? WHERE id = ?",
            params![serde_json::to_string(&notes)?, id],
        )?;
        Ok(())
    }

    /// Steer a live job AND atomically attach the claimed inbox rows this
    /// dispatch still holds: the steering note is recorded and the rows
    /// transition `pending -> queued` bound to `id` in ONE transaction
    /// ([`attach_pending_reports_tx`] runs inside the same commit as the
    /// note append), so steered rows settle with exactly this job and the
    /// periodic live reconciler can never re-claim and re-dispatch them
    /// after the steer.
    ///
    /// The live steering channel is verified first (it must exist and
    /// still accept instructions), then the note append and the inbox
    /// attach commit atomically, and only the committed note is handed to
    /// the live channel. Ordering the transaction BEFORE the send means a
    /// stale claim token fails closed with
    /// [`JobsError::StaleInboxClaimToken`] and rolls the whole transaction
    /// back WITHOUT ever delivering a spurious steering note to the
    /// running job — the newer claimant keeps the row. A channel that
    /// closes in the narrow window between the pre-flight check and the
    /// send fails after the commit: the durable note and the attached
    /// rows simply ride the job's next settle/resume instead of the live
    /// turn.
    pub(crate) fn steer_job_with_pending_reports(
        &self,
        id: i64,
        message: &str,
        attach: &PendingReportAttach,
    ) -> Result<(), JobsError> {
        if attach.report_keys.is_empty() {
            return self.steer_job(id, message);
        }
        let message = message.trim();
        if message.is_empty() {
            return Err(JobsError::Validation(
                "steering message must not be empty".to_owned(),
            ));
        }
        if self.inner.require_job(id)?.is_terminal() {
            return Err(JobsError::NotActive(id));
        }

        let sender = self
            .inner
            .lock_running()
            .get(&id)
            .map(|running| running.steering_tx.clone())
            .or_else(|| {
                self.inner
                    .lock_queue()
                    .iter()
                    .find(|queued| queued.id == id)
                    .map(|queued| queued.steering_tx.clone())
            });
        let Some(sender) = sender else {
            return Err(JobsError::SteeringUnavailable(format!(
                "job {id} has no live steering channel"
            )));
        };
        // Pre-flight: refuse early (nothing recorded, nothing attached)
        // when the live end is already gone, preserving the guarantee that
        // an instruction the job can no longer take is never recorded.
        sender.can_accept().map_err(|refused| {
            JobsError::SteeringUnavailable(match refused {
                SteeringRefused::Full => format!("job {id} has too many waiting instructions"),
                SteeringRefused::Closed => format!("job {id} no longer takes instructions"),
            })
        })?;

        // ONE transaction, BEFORE the live send: the durable steering note
        // and the `pending -> queued` inbox attach (bound to this job)
        // commit together, or not at all — a stale claim token rolls both
        // back and the running job never sees the note.
        let mut conn = self.inner.lock_db();
        let tx = conn.transaction()?;
        let current = query_optional_record(&tx, id)?.ok_or(JobsError::NotFound(id))?;
        let mut notes = current.steering_notes();
        notes.push(message.to_owned());
        tx.execute(
            "UPDATE hubbot_jobs SET steering_notes_json = ? WHERE id = ?",
            params![serde_json::to_string(&notes)?, id],
        )?;
        attach_pending_reports_tx(&tx, id, attach)?;
        tx.commit()?;
        drop(conn);

        // The committed note reaches the live turn last: a channel that
        // raced closed here keeps the durable note and the attached rows
        // bound to the job (settling with its next resume), and the caller
        // falls back to the event-driven wait path.
        sender.send(message).map_err(|refused| {
            JobsError::SteeringUnavailable(match refused {
                SteeringRefused::Full => format!("job {id} has too many waiting instructions"),
                SteeringRefused::Closed => format!("job {id} no longer takes instructions"),
            })
        })?;
        Ok(())
    }

    /// Cancel a queued or running job. Queued jobs are removed from the FIFO;
    /// running jobs receive their independent token cancellation and are then
    /// marked cancelled so a later executor completion cannot overwrite the
    /// operator's decision.
    pub fn cancel_job(&self, id: i64, reason: Option<&str>) -> Result<HubBotJobRecord, JobsError> {
        let current = self.inner.require_job(id)?;
        if current.is_terminal() {
            return Ok(current);
        }
        if current.status == HubBotJobStatus::Queued {
            let mut queue = self.inner.lock_queue();
            if let Some(position) = queue.iter().position(|queued| queued.id == id) {
                queue.remove(position);
            }
        }
        if current.status == HubBotJobStatus::Running
            && let Some(running) = self.inner.lock_running().get(&id)
        {
            running.cancellation.cancel();
        }
        let reason = reason
            .map(str::trim)
            .filter(|value| !value.is_empty())
            .unwrap_or("cancelled by operator")
            .to_owned();
        self.inner
            .settle_job(id, TerminalOutcome::Cancelled { reason }, None, None, None)?;
        self.inner.require_job(id)
    }

    /// Fetch one durable job record.
    pub fn get_job(&self, id: i64) -> Result<Option<HubBotJobRecord>, JobsError> {
        let conn = self.inner.lock_db();
        query_optional_record(&conn, id)
    }

    /// Update the user-visible progress detail for one durable job row.
    /// Blank details clear the column; no schema migration is required because
    /// `progress_detail` already exists on `hubbot_jobs`.
    pub fn set_progress_detail(&self, job_id: i64, detail: Option<&str>) -> Result<(), JobsError> {
        let detail = detail.map(str::trim).filter(|value| !value.is_empty());
        let conn = self.inner.lock_db();
        let updated = conn.execute(
            "UPDATE hubbot_jobs SET progress_detail = ? WHERE id = ?",
            params![detail, job_id],
        )?;
        if updated == 0 {
            return Err(JobsError::NotFound(job_id));
        }
        Ok(())
    }

    /// List durable jobs, newest first, optionally filtered by status.
    pub fn list_jobs(
        &self,
        status: Option<HubBotJobStatus>,
        limit: usize,
    ) -> Result<Vec<HubBotJobRecord>, JobsError> {
        let conn = self.inner.lock_db();
        query_records(&conn, status, limit)
    }

    /// Current in-memory FIFO depth.
    pub fn queued_len(&self) -> usize {
        self.inner.lock_queue().len()
    }

    /// Current in-memory running count.
    pub fn running_len(&self) -> usize {
        self.inner.lock_running().len()
    }

    /// The policy-clamped concurrency cap.
    pub fn max_concurrent_jobs(&self) -> usize {
        self.inner.max_concurrent_jobs
    }

    /// Begin a foreground turn and return its RAII guard.
    pub fn enter_foreground_turn(&self) -> ForegroundTurnGuard {
        self.inner.enter_foreground();
        ForegroundTurnGuard {
            inner: Some(Arc::clone(&self.inner)),
        }
    }

    /// Manually end one foreground turn. Prefer the RAII guard returned by
    /// [`Self::enter_foreground_turn`]; this method exists for integration
    /// boundaries that cannot hold the guard type.
    pub fn exit_foreground_turn(&self) {
        self.inner.exit_foreground();
    }

    /// Record one completed chat-session turn for a room (upsert).
    /// Previews are clipped by the caller; this only persists them.
    pub fn record_chat_turn(
        &self,
        room_id: &str,
        user_preview: &str,
        reply_preview: &str,
    ) -> Result<ChatSessionRecord, JobsError> {
        let room_id = room_id.trim();
        if room_id.is_empty() {
            return Err(JobsError::Validation(
                "chat session room_id must not be empty".to_owned(),
            ));
        }
        let now_ms = Utc::now().timestamp_millis();
        let session_id = room_id.to_owned();
        let user_preview = clip(user_preview, 300);
        let reply_preview = clip(reply_preview, 600);
        {
            let conn = self.inner.lock_db();
            conn.execute(
                "INSERT INTO hubbot_chat_sessions (
                    session_id, room_id, turn_count, last_user_preview,
                    last_reply_preview, updated_at
                ) VALUES (?, ?, 1, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    turn_count = turn_count + 1,
                    last_user_preview = excluded.last_user_preview,
                    last_reply_preview = excluded.last_reply_preview,
                    updated_at = excluded.updated_at",
                params![session_id, room_id, user_preview, reply_preview, now_ms],
            )?;
        }
        self.get_chat_session(room_id)?.ok_or_else(|| {
            JobsError::InvalidData("chat session row vanished after upsert".to_owned())
        })
    }

    /// Fetch the durable chat-session record for one room.
    pub fn get_chat_session(&self, room_id: &str) -> Result<Option<ChatSessionRecord>, JobsError> {
        let conn = self.inner.lock_db();
        let mut statement = conn.prepare(
            "SELECT session_id, room_id, turn_count, last_user_preview,
                last_reply_preview, updated_at
             FROM hubbot_chat_sessions WHERE session_id = ?",
        )?;
        let mut rows = statement.query(params![room_id.trim()])?;
        if let Some(row) = rows.next()? {
            Ok(Some(ChatSessionRecord {
                session_id: row.get("session_id")?,
                room_id: row.get("room_id")?,
                turn_count: row.get("turn_count")?,
                last_user_preview: row.get("last_user_preview")?,
                last_reply_preview: row.get("last_reply_preview")?,
                updated_at: parse_time_millis(row.get("updated_at")?),
            }))
        } else {
            Ok(None)
        }
    }

    /// Chat-session snapshot for observability endpoints. Returns a default
    /// (turn_count 0) record when the room has never chatted.
    pub fn chat_session_snapshot(&self, room_id: &str) -> ChatSessionRecord {
        self.get_chat_session(room_id)
            .unwrap_or_default()
            .unwrap_or_default()
    }

    /// Compact (<= 600 chars) work-session ledger: active/waiting/queued Work
    /// Sessions plus the last `max_completed` finished ones, one line each.
    /// Empty when there is no work-session history at all.
    pub fn work_ledger_summary(&self, max_completed: usize) -> String {
        let active = self
            .list_jobs(Some(HubBotJobStatus::Running), 5)
            .unwrap_or_default();
        let waiting = self
            .list_jobs(Some(HubBotJobStatus::Waiting), 5)
            .unwrap_or_default();
        let queued = self
            .list_jobs(Some(HubBotJobStatus::Queued), 5)
            .unwrap_or_default();
        let completed = if max_completed > 0 {
            let mut finished = self.list_jobs(None, 50).unwrap_or_default();
            finished.retain(|job| job.is_terminal());
            finished.truncate(max_completed);
            finished
        } else {
            Vec::new()
        };
        if active.is_empty() && waiting.is_empty() && queued.is_empty() && completed.is_empty() {
            return String::new();
        }
        let mut out = String::new();
        let append_line = |out: &mut String, status: &str, job: &HubBotJobRecord| {
            if !out.is_empty() {
                out.push('\n');
            }
            out.push_str(&format!(
                "- #{} [{}] {}",
                job.id,
                status,
                clip(&job.title, 80)
            ));
        };
        for job in &active {
            append_line(&mut out, "실행 중", job);
            let progress = job
                .progress_detail
                .as_deref()
                .map(str::trim)
                .filter(|value| !value.is_empty())
                .map(|detail| format!(" (진행: {})", clip(detail, 60)))
                .unwrap_or_default();
            out.push_str(&progress);
        }
        for job in &waiting {
            append_line(&mut out, "진행 대기", job);
            let progress = job
                .progress_detail
                .as_deref()
                .map(str::trim)
                .filter(|value| !value.is_empty())
                .map(|detail| format!(" (진행: {})", clip(detail, 60)))
                .unwrap_or_default();
            out.push_str(&progress);
        }
        for job in &queued {
            append_line(&mut out, "대기 중", job);
        }
        for job in &completed {
            let label = match job.status {
                HubBotJobStatus::Completed => "완료",
                HubBotJobStatus::Failed => "실패",
                _ => "취소",
            };
            append_line(&mut out, label, job);
        }
        clip(&out, 600)
    }

    /// Fetch the current working plan for one exact validated scope.
    pub fn read_working_plan(&self, scope_key: &str) -> Result<Option<WorkingPlan>, JobsError> {
        let scope_key = validate_scope_key(scope_key)?;
        let conn = self.inner.lock_db();
        query_working_plan(&conn, &scope_key)
    }

    /// Render the current scope's plan as capped, quoted untrusted prompt data.
    pub fn render_working_plan_context(&self, scope_key: &str) -> Result<String, JobsError> {
        Ok(self
            .read_working_plan(scope_key)?
            .map(|plan| render_working_plan_block(&plan))
            .unwrap_or_default())
    }

    /// Atomically create, replace, or clear the whole-list working plan for
    /// one scope. Writes are compare-and-swap guarded by the server-pinned
    /// `(instance_id, revision)` pair; there is no blind overwrite path.
    pub fn write_working_plan(
        &self,
        scope_key: &str,
        input: &WorkingPlanWrite,
        redactor: &SecretRedactor,
    ) -> Result<Option<WorkingPlan>, JobsError> {
        let scope_key = validate_scope_key(scope_key)?;
        let now = Utc::now().timestamp_millis();
        let mut conn = self.inner.lock_db();
        let tx = conn.transaction()?;
        let existing = query_working_plan(&tx, &scope_key)?;

        if input.clear {
            let Some(existing) = existing else {
                return Err(JobsError::StaleRevision(format!(
                    "clear target is absent for {scope_key}"
                )));
            };
            if input.expected_instance_id.as_deref() != Some(existing.instance_id.as_str())
                || input.expected_revision != Some(existing.revision)
            {
                return Err(JobsError::StaleRevision(format!(
                    "clear target mismatch for {scope_key}"
                )));
            }
            tx.execute(
                "DELETE FROM hubbot_working_plans
                 WHERE scope_key = ? AND instance_id = ? AND revision = ?",
                params![scope_key, existing.instance_id, existing.revision],
            )?;
            let completed_waiting_ids = sync_waiting_jobs_for_plan_tx(
                &tx,
                &scope_key,
                Some(existing.instance_id.as_str()),
                None,
                &format_time(Utc::now()),
            )?;
            tx.commit()?;
            drop(conn);
            self.emit_batch_reports_for_completed_jobs(&completed_waiting_ids);
            return Ok(None);
        }

        let normalized = normalize_plan_write(&scope_key, input, redactor)?;
        let prev_instance_id = existing.as_ref().map(|plan| plan.instance_id.clone());
        let (instance_id, revision) = if let Some(existing) = existing {
            if input.expected_instance_id.as_deref() != Some(existing.instance_id.as_str())
                || input.expected_revision != Some(existing.revision)
            {
                return Err(JobsError::StaleRevision(format!(
                    "working plan mismatch for {scope_key}: expected instance/revision does not match revision {}",
                    existing.revision
                )));
            }
            (existing.instance_id, existing.revision.saturating_add(1))
        } else {
            if input.expected_instance_id.is_some() || input.expected_revision.is_some() {
                return Err(JobsError::StaleRevision(format!(
                    "cannot create a new working plan for {scope_key} with stale expected version"
                )));
            }
            (mint_brain_id("wp"), 1)
        };
        let mut plan = plan_for_render(&scope_key, &instance_id, revision, &normalized);
        plan.updated_at = now;
        fit_plan_to_render_cap(&mut plan)?;
        let steps_json = serde_json::to_string(&plan.steps)?;
        let facts_json = serde_json::to_string(&plan.facts)?;
        tx.execute(
            "INSERT INTO hubbot_working_plans (
                scope_key, instance_id, goal, phase, blocked_reason, steps_json,
                facts_json, linked_mission_id, revision, updated_at
             ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
             ON CONFLICT(scope_key) DO UPDATE SET
                instance_id = excluded.instance_id,
                goal = excluded.goal,
                phase = excluded.phase,
                blocked_reason = excluded.blocked_reason,
                steps_json = excluded.steps_json,
                facts_json = excluded.facts_json,
                linked_mission_id = excluded.linked_mission_id,
                revision = excluded.revision,
                updated_at = excluded.updated_at",
            params![
                scope_key,
                plan.instance_id,
                plan.goal,
                plan.phase,
                plan.blocked_reason,
                steps_json,
                facts_json,
                plan.linked_mission_id,
                plan.revision,
                plan.updated_at,
            ],
        )?;
        let completed_waiting_ids = sync_waiting_jobs_for_plan_tx(
            &tx,
            &scope_key,
            prev_instance_id
                .as_deref()
                .or(Some(plan.instance_id.as_str())),
            Some(&plan),
            &format_time(Utc::now()),
        )?;
        tx.commit()?;
        drop(conn);
        self.emit_batch_reports_for_completed_jobs(&completed_waiting_ids);
        Ok(Some(plan))
    }

    /// Bot-report-only constrained plan write. The immutable binding is
    /// re-verified inside the same SQLite transaction, sibling steps and plan
    /// metadata must be byte-for-byte unchanged, and facts may only append.
    pub fn write_report_bound_plan(
        &self,
        binding: &ReportPlanBinding,
        input: &WorkingPlanWrite,
        redactor: &SecretRedactor,
    ) -> Result<WorkingPlan, JobsError> {
        if input.clear {
            return Err(JobsError::Validation(
                "clear is forbidden in bot-report plan writes".to_owned(),
            ));
        }
        let scope_key = validate_scope_key(&binding.scope_key)?;
        let normalized = normalize_plan_write(&scope_key, input, redactor)?;
        let now = Utc::now().timestamp_millis();
        let mut conn = self.inner.lock_db();
        let tx = conn.transaction()?;
        let current = query_working_plan(&tx, &scope_key)?.ok_or_else(|| {
            JobsError::StaleRevision(format!("bound plan is absent for {scope_key}"))
        })?;
        if current.instance_id != binding.instance_id || current.revision != binding.revision {
            return Err(JobsError::StaleRevision(format!(
                "bound plan version changed for {scope_key}"
            )));
        }
        let Some(bound_current) = current.steps.get(binding.step_idx) else {
            return Err(JobsError::Validation(
                "bound step index no longer exists".to_owned(),
            ));
        };
        if bound_current.owner_bot_id.as_deref() != Some(binding.stable_bot_id.as_str()) {
            return Err(JobsError::Validation(
                "bound step owner no longer matches the reporting bot".to_owned(),
            ));
        }
        if normalized.goal != current.goal
            || normalized.phase != current.phase
            || normalized.blocked_reason != current.blocked_reason
            || normalized.linked_mission_id != current.linked_mission_id
        {
            return Err(JobsError::Validation(
                "bot-report plan write may not alter plan metadata".to_owned(),
            ));
        }
        if normalized.steps.len() != current.steps.len() {
            return Err(JobsError::Validation(
                "bot-report plan write may not add, remove, or reorder steps".to_owned(),
            ));
        }
        for (index, (proposed, existing)) in normalized
            .steps
            .iter()
            .zip(current.steps.iter())
            .enumerate()
        {
            if index == binding.step_idx {
                if proposed.content != existing.content
                    || proposed.owner_bot_id != existing.owner_bot_id
                {
                    return Err(JobsError::Validation(
                        "bot-report plan write may not edit bound step identity".to_owned(),
                    ));
                }
            } else if proposed != existing {
                return Err(JobsError::Validation(format!(
                    "bot-report plan write may not edit sibling step {index}"
                )));
            }
        }
        if normalized.facts.len() < current.facts.len()
            || !normalized
                .facts
                .iter()
                .zip(current.facts.iter())
                .all(|(proposed, existing)| proposed == existing)
        {
            return Err(JobsError::Validation(
                "bot-report plan write may only append verified facts".to_owned(),
            ));
        }
        let revision = current.revision.saturating_add(1);
        let mut plan = plan_for_render(&scope_key, &current.instance_id, revision, &normalized);
        plan.updated_at = now;
        if render_working_plan_block_untruncated(&plan).chars().count() > WORKING_PLAN_RENDER_CAP {
            return Err(JobsError::Validation(
                "bot-report plan write exceeds the 3500-char rendered plan cap".to_owned(),
            ));
        }
        tx.execute(
            "UPDATE hubbot_working_plans
             SET goal = ?, phase = ?, blocked_reason = ?, steps_json = ?, facts_json = ?,
                 linked_mission_id = ?, revision = ?, updated_at = ?
             WHERE scope_key = ? AND instance_id = ? AND revision = ?",
            params![
                plan.goal,
                plan.phase,
                plan.blocked_reason,
                serde_json::to_string(&plan.steps)?,
                serde_json::to_string(&plan.facts)?,
                plan.linked_mission_id,
                plan.revision,
                plan.updated_at,
                scope_key,
                binding.instance_id,
                binding.revision,
            ],
        )?;
        let completed_waiting_ids = sync_waiting_jobs_for_plan_tx(
            &tx,
            &scope_key,
            Some(binding.instance_id.as_str()),
            Some(&plan),
            &format_time(Utc::now()),
        )?;
        tx.commit()?;
        drop(conn);
        self.emit_batch_reports_for_completed_jobs(&completed_waiting_ids);
        Ok(plan)
    }

    /// Emit consolidated batch reports for any batched `waiting` jobs that were
    /// closed out-of-band by a working-plan completion or clear so batches
    /// never get stuck waiting on a silently completed member.
    fn emit_batch_reports_for_completed_jobs(&self, completed_ids: &[i64]) {
        if !completed_ids.is_empty() {
            self.inner.job_state_changed.notify_waiters();
        }
        for &job_id in completed_ids {
            let Ok(record) = self.inner.require_job(job_id) else {
                continue;
            };
            if record
                .batch_id
                .as_deref()
                .is_some_and(|batch| !batch.trim().is_empty())
                && let Ok(Some(report)) = self.inner.report_for_terminal(&record)
            {
                self.inner.emit_or_defer(report);
            }
        }
    }

    /// Find every active/blocked unfinished plan step owned by one stable bot id.
    /// Callers expose a binding only when this vector has exactly one entry.
    pub fn matching_report_plan_bindings(
        &self,
        stable_bot_id: &str,
    ) -> Result<Vec<ReportPlanBinding>, JobsError> {
        let stable_bot_id = stable_bot_id.trim();
        if stable_bot_id.is_empty() {
            return Ok(Vec::new());
        }
        let conn = self.inner.lock_db();
        let mut statement = conn.prepare(
            "SELECT scope_key, instance_id, goal, phase, blocked_reason, steps_json,
                    facts_json, linked_mission_id, revision, updated_at
             FROM hubbot_working_plans
             WHERE phase IN ('active', 'blocked')",
        )?;
        let rows = statement.query_map([], working_plan_from_row)?;
        let mut matches = Vec::new();
        for row in rows {
            let plan = row?;
            for (step_idx, step) in plan.steps.iter().enumerate() {
                if step.owner_bot_id.as_deref() == Some(stable_bot_id) && step.status != "completed"
                {
                    matches.push(ReportPlanBinding {
                        scope_key: plan.scope_key.clone(),
                        stable_bot_id: stable_bot_id.to_owned(),
                        instance_id: plan.instance_id.clone(),
                        revision: plan.revision,
                        step_idx,
                    });
                }
            }
        }
        Ok(matches)
    }

    /// Insert one verified external-evidence digest and prune the same scope
    /// to the newest six rows in one SQLite transaction.
    pub fn record_turn_digest(
        &self,
        input: &TurnDigestInput,
        redactor: &SecretRedactor,
    ) -> Result<TurnDigest, JobsError> {
        let scope_key = validate_scope_key(&input.scope_key)?;
        let user_summary = redact_clip(redactor, &input.user_summary, 160);
        if user_summary.is_empty() {
            return Err(JobsError::Validation(
                "turn digest user_summary must not be empty".to_owned(),
            ));
        }
        let mut tools = input
            .tools
            .iter()
            .take(10)
            .map(|tool| redact_clip(redactor, tool, 80))
            .filter(|tool| !tool.is_empty())
            .collect::<Vec<_>>();
        tools.dedup();
        let outcomes = input
            .outcomes
            .iter()
            .take(6)
            .map(|outcome| redact_clip(redactor, outcome, 160))
            .filter(|outcome| !outcome.is_empty())
            .collect::<Vec<_>>();
        let now = Utc::now().timestamp_millis();
        let turn_ts = if input.turn_ts > 0 {
            input.turn_ts
        } else {
            now
        };
        let mut conn = self.inner.lock_db();
        let tx = conn.transaction()?;
        tx.execute(
            "INSERT INTO hubbot_turn_digests (
                scope_key, turn_ts, user_summary, tools_json, outcomes_json, created_at
             ) VALUES (?, ?, ?, ?, ?, ?)",
            params![
                scope_key,
                turn_ts,
                user_summary,
                serde_json::to_string(&tools)?,
                serde_json::to_string(&outcomes)?,
                now,
            ],
        )?;
        let id = tx.last_insert_rowid();
        tx.execute(
            "DELETE FROM hubbot_turn_digests
             WHERE scope_key = ? AND id NOT IN (
                SELECT id FROM hubbot_turn_digests
                WHERE scope_key = ? ORDER BY id DESC LIMIT ?
             )",
            params![scope_key, scope_key, MAX_TURN_DIGESTS_PER_SCOPE as i64],
        )?;
        tx.commit()?;
        Ok(TurnDigest {
            id,
            scope_key,
            turn_ts,
            user_summary,
            tools,
            outcomes,
            created_at: now,
        })
    }

    /// Recent digests for one scope, newest first, capped at six.
    pub fn recent_turn_digests(&self, scope_key: &str) -> Result<Vec<TurnDigest>, JobsError> {
        let scope_key = validate_scope_key(scope_key)?;
        let conn = self.inner.lock_db();
        let mut statement = conn.prepare(
            "SELECT id, scope_key, turn_ts, user_summary, tools_json, outcomes_json, created_at
             FROM hubbot_turn_digests
             WHERE scope_key = ? ORDER BY id DESC LIMIT ?",
        )?;
        let rows = statement.query_map(
            params![scope_key, MAX_TURN_DIGESTS_PER_SCOPE as i64],
            turn_digest_from_row,
        )?;
        rows.collect::<Result<Vec<_>, _>>().map_err(Into::into)
    }

    /// Render recent digests as capped, quoted untrusted prompt data.
    pub fn render_turn_digests_context(&self, scope_key: &str) -> Result<String, JobsError> {
        Ok(render_turn_digests_block(
            &self.recent_turn_digests(scope_key)?,
        ))
    }

    /// Persist one token-compaction audit row. The lock is held only for the
    /// synchronous SQLite insert and is never carried across an await point.
    pub fn record_token_compaction(
        &self,
        input: &HubBotCompactionInput,
        redactor: &SecretRedactor,
    ) -> Result<HubBotCompactionRecord, JobsError> {
        let scope_key = validate_scope_key(&input.scope_key)?;
        let trigger = redact_clip(redactor, &input.trigger, 80);
        let summary_preview = redact_clip(redactor, &input.summary_preview, 240);
        if trigger.is_empty() || summary_preview.is_empty() {
            return Err(JobsError::Validation(
                "compaction trigger and summary_preview must not be empty".to_owned(),
            ));
        }
        if let Some(job_id) = input.job_id
            && job_id <= 0
        {
            return Err(JobsError::Validation(
                "compaction job_id must be positive when present".to_owned(),
            ));
        }
        let created = Utc::now();
        let conn = self.inner.lock_db();
        conn.execute(
            "INSERT INTO hubbot_compactions (
                scope_key, job_id, round_idx, trigger, tokens_before, tokens_after,
                dropped_messages, summary_preview, created_at
             ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            params![
                scope_key,
                input.job_id,
                i64::from(input.round_idx),
                trigger,
                i64::try_from(input.tokens_before).unwrap_or(i64::MAX),
                i64::try_from(input.tokens_after).unwrap_or(i64::MAX),
                i64::from(input.dropped_messages),
                summary_preview,
                format_time(created),
            ],
        )?;
        let id = conn.last_insert_rowid();
        drop(conn);
        Ok(HubBotCompactionRecord {
            id,
            scope_key,
            job_id: input.job_id,
            round_idx: input.round_idx,
            trigger,
            tokens_before: input.tokens_before,
            tokens_after: input.tokens_after,
            dropped_messages: input.dropped_messages,
            summary_preview,
            created_at: created,
        })
    }

    /// Persist one in-task auto-handoff audit row. `packet_json` must already
    /// be valid JSON; it is redacted defensively before storage.
    pub fn record_handoff(
        &self,
        input: &HubBotHandoffInput,
        redactor: &SecretRedactor,
    ) -> Result<HubBotHandoffRecord, JobsError> {
        let scope_key = validate_scope_key(&input.scope_key)?;
        let trigger = redact_clip(redactor, &input.trigger, 80);
        if !matches!(
            trigger.as_str(),
            "compaction_saturation" | "round_exhaustion" | "soft_detach"
        ) {
            return Err(JobsError::Validation(
                "handoff trigger must be compaction_saturation, round_exhaustion, or soft_detach"
                    .to_owned(),
            ));
        }
        if let Some(job_id) = input.job_id
            && job_id <= 0
        {
            return Err(JobsError::Validation(
                "handoff job_id must be positive when present".to_owned(),
            ));
        }
        let packet_json = redactor.redact(&input.packet_json);
        serde_json::from_str::<serde_json::Value>(&packet_json).map_err(|error| {
            JobsError::Validation(format!("handoff packet_json must be valid JSON: {error}"))
        })?;
        let created = Utc::now();
        let conn = self.inner.lock_db();
        conn.execute(
            "INSERT INTO hubbot_handoffs (
                scope_key, job_id, handoff_depth, trigger, packet_json, created_at
             ) VALUES (?, ?, ?, ?, ?, ?)",
            params![
                scope_key,
                input.job_id,
                i64::from(input.handoff_depth),
                trigger,
                packet_json,
                format_time(created),
            ],
        )?;
        let id = conn.last_insert_rowid();
        drop(conn);
        Ok(HubBotHandoffRecord {
            id,
            scope_key,
            job_id: input.job_id,
            handoff_depth: input.handoff_depth,
            trigger,
            packet_json,
            created_at: created,
        })
    }

    /// Recent handoff audit rows for one scope, newest first.
    pub fn recent_handoffs(
        &self,
        scope_key: &str,
        limit: usize,
    ) -> Result<Vec<HubBotHandoffRecord>, JobsError> {
        let scope_key = validate_scope_key(scope_key)?;
        let conn = self.inner.lock_db();
        let mut statement = conn.prepare(
            "SELECT id, scope_key, job_id, handoff_depth, trigger, packet_json, created_at
             FROM hubbot_handoffs
             WHERE scope_key = ? ORDER BY id DESC LIMIT ?",
        )?;
        let rows = statement.query_map(
            params![scope_key, i64::try_from(limit).unwrap_or(8)],
            handoff_record_from_row,
        )?;
        rows.collect::<Result<Vec<_>, _>>().map_err(Into::into)
    }

    /// Recent token-compaction audit rows for one scope, newest first.
    pub fn recent_token_compactions(
        &self,
        scope_key: &str,
        limit: usize,
    ) -> Result<Vec<HubBotCompactionRecord>, JobsError> {
        let scope_key = validate_scope_key(scope_key)?;
        let conn = self.inner.lock_db();
        let mut statement = conn.prepare(
            "SELECT id, scope_key, job_id, round_idx, trigger, tokens_before,
                    tokens_after, dropped_messages, summary_preview, created_at
             FROM hubbot_compactions
             WHERE scope_key = ? ORDER BY id DESC LIMIT ?",
        )?;
        let rows = statement.query_map(
            params![scope_key, i64::try_from(limit).unwrap_or(8)],
            compaction_record_from_row,
        )?;
        rows.collect::<Result<Vec<_>, _>>().map_err(Into::into)
    }

    /// Save one full redacted tool output spill and prune this scope to the
    /// newest sixteen rows atomically.
    pub fn save_tool_spill(
        &self,
        scope_key: &str,
        tool_name: &str,
        call_id: &str,
        content: &str,
        redactor: &SecretRedactor,
    ) -> Result<ToolSpill, JobsError> {
        let scope_key = validate_scope_key(scope_key)?;
        let tool_name = redact_clip(redactor, tool_name, 120);
        let call_id = redact_clip(redactor, call_id, 160);
        if tool_name.is_empty() || call_id.is_empty() {
            return Err(JobsError::Validation(
                "spill tool_name and call_id must not be empty".to_owned(),
            ));
        }
        let redacted = redactor.redact(content);
        let total_chars = unicode_len(&redacted);
        let content = truncate_chars_exact(&redacted, 200_000);
        let now = Utc::now().timestamp_millis();
        let mut conn = self.inner.lock_db();
        let tx = conn.transaction()?;
        let mut spill_id = mint_brain_id("spill");
        let mut inserted = 0_usize;
        for _ in 0..8 {
            inserted = tx.execute(
                "INSERT OR IGNORE INTO hubbot_tool_spills (
                    spill_id, scope_key, tool_name, call_id, content, char_len, created_at
                 ) VALUES (?, ?, ?, ?, ?, ?, ?)",
                params![
                    spill_id,
                    scope_key,
                    tool_name,
                    call_id,
                    content,
                    total_chars as i64,
                    now,
                ],
            )?;
            if inserted == 1 {
                break;
            }
            spill_id = mint_brain_id("spill");
        }
        if inserted != 1 {
            return Err(JobsError::Validation(
                "failed to mint a unique spill id".to_owned(),
            ));
        }
        tx.execute(
            "DELETE FROM hubbot_tool_spills
             WHERE scope_key = ? AND spill_id NOT IN (
                SELECT spill_id FROM hubbot_tool_spills
                WHERE scope_key = ? ORDER BY created_at DESC, spill_id DESC LIMIT ?
             )",
            params![scope_key, scope_key, MAX_TOOL_SPILLS_PER_SCOPE as i64],
        )?;
        tx.commit()?;
        Ok(ToolSpill {
            spill_id,
            scope_key,
            tool_name,
            call_id,
            content,
            char_len: total_chars as i64,
            created_at: now,
        })
    }

    /// Read a bounded Unicode slice of a spill only when both its id and the
    /// caller's exact scope match. Cross-scope rows are indistinguishable from
    /// missing rows to prevent disclosure.
    pub fn read_tool_spill(
        &self,
        scope_key: &str,
        spill_id: &str,
        offset: usize,
        limit: usize,
    ) -> Result<ToolSpillRead, JobsError> {
        let scope_key = validate_scope_key(scope_key)?;
        let spill_id = spill_id.trim();
        if spill_id.is_empty() {
            return Err(JobsError::Validation(
                "spill_id must not be empty".to_owned(),
            ));
        }
        let limit = limit.clamp(1, 4_000);
        let conn = self.inner.lock_db();
        let row = conn
            .query_row(
                "SELECT spill_id, scope_key, tool_name, call_id, content, char_len, created_at
                 FROM hubbot_tool_spills WHERE spill_id = ? AND scope_key = ?",
                params![spill_id, scope_key],
                tool_spill_from_row,
            )
            .optional()?;
        let Some(spill) = row else {
            return Err(JobsError::MissingData(format!(
                "spill {spill_id} not found in scope {scope_key}"
            )));
        };
        let chars = spill.content.chars().skip(offset);
        let content = chars.take(limit).collect::<String>();
        let consumed = unicode_len(&content);
        Ok(ToolSpillRead {
            spill_id: spill.spill_id,
            scope_key: spill.scope_key,
            tool_name: spill.tool_name,
            call_id: spill.call_id,
            offset,
            limit,
            total_chars: usize::try_from(spill.char_len).unwrap_or(usize::MAX),
            next_offset: offset.saturating_add(consumed),
            content,
        })
    }

    /// Atomically claim one trusted numeric report id for its stable bot id.
    /// Duplicate rows, non-positive ids, and ids at or below the bot's pruning
    /// watermark are rejected. Old-row pruning advances each evicted owner's
    /// watermark in the same transaction before deletion.
    pub fn claim_report_reconciliation(
        &self,
        report_id: i64,
        stable_bot_id: &str,
        scope_key: &str,
    ) -> Result<bool, JobsError> {
        if report_id <= 0 {
            return Ok(false);
        }
        let stable_bot_id = stable_bot_id.trim();
        if stable_bot_id.is_empty() {
            return Ok(false);
        }
        let scope_key = validate_scope_key(scope_key)?;
        let now = Utc::now().timestamp_millis();
        let mut conn = self.inner.lock_db();
        let tx = conn.transaction()?;
        let watermark = tx
            .query_row(
                "SELECT min_retained_report_id FROM hubbot_report_watermarks WHERE bot_id = ?",
                params![stable_bot_id],
                |row| row.get::<_, i64>(0),
            )
            .optional()?
            .unwrap_or(0);
        if report_id <= watermark {
            tx.commit()?;
            return Ok(false);
        }
        let inserted = tx.execute(
            "INSERT OR IGNORE INTO hubbot_report_reconciliations (
                report_id, bot_id, scope_key, processed_at
             ) VALUES (?, ?, ?, ?)",
            params![report_id, stable_bot_id, scope_key, now],
        )?;
        if inserted == 0 {
            tx.commit()?;
            return Ok(false);
        }

        prune_report_reconciliations(&tx)?;
        tx.commit()?;
        Ok(true)
    }

    /// Stage (claim) one trusted bot report into the durable pending inbox.
    ///
    /// Unlike [`Self::claim_report_reconciliation`], which only records the
    /// dedupe ledger, this atomically persists the full report payload —
    /// text, attachments, provenance, and the goal binding resolved at claim
    /// time — as a `pending` inbox row in the SAME transaction as the
    /// reconciliation claim. The row's existence in ANY status is the dedupe
    /// marker (together with the legacy reconciliation row), so:
    ///
    /// * a crash between claim and dispatch never silently drops the report —
    ///   startup/live drains `pending` rows and apply them exactly once;
    /// * redelivery of the same report message id stays a no-op in every
    ///   state (`pending`, `queued`, `applied`, `unapplied`, or legacy
    ///   reconciled) — reported back as the exact duplicate status;
    /// * the row only becomes `applied` when the job that consumed it
    ///   settles in confirmed success (never at claim time); a transient
    ///   failure keeps it `pending` for retry, and a terminal
    ///   failure/cancellation/force-completion marks it `unapplied`.
    ///
    /// Returns a typed [`StagePendingOutcome`]: `Inserted(report_key)` for a
    /// newly staged row, or `Duplicate { status }` carrying the existing
    /// row's exact current status (legacy reconciliation settlements are
    /// `applied`).
    pub fn stage_pending_report(
        &self,
        row: &PendingReportInboxRow,
    ) -> Result<StagePendingOutcome, JobsError> {
        let bot_id = row.bot_id.trim();
        if row.report_message_id <= 0 || bot_id.is_empty() {
            return Ok(StagePendingOutcome::Duplicate {
                status: "unapplied".to_owned(),
            });
        }
        let expected_key = PendingReportInboxRow::report_key(bot_id, row.report_message_id);
        if row.report_key != expected_key {
            return Err(JobsError::Validation(format!(
                "pending report inbox key mismatch: {} != {}",
                row.report_key, expected_key
            )));
        }
        let claim_scope = match row.goal_scope_key.as_deref() {
            Some(scope) => validate_scope_key(scope)?,
            None => HUBBOT_ROOM_ID.to_owned(),
        };
        let now = Utc::now().timestamp_millis();
        let mut conn = self.inner.lock_db();
        let tx = conn.transaction()?;
        // Exact-status dedupe FIRST: when the durable inbox row exists, its
        // current status is the authoritative replay answer (`pending` /
        // `queued` rows must never be reported as `applied` via the legacy
        // ledger row that was inserted together with it). Only when no
        // inbox row exists do the legacy reconciliation ledger and the
        // watermark apply (both mean already applied).
        let inbox_status: Option<String> = tx
            .query_row(
                "SELECT status FROM hubbot_pending_report_inbox WHERE report_key = ?",
                params![row.report_key],
                |row| row.get::<_, String>(0),
            )
            .optional()?;
        if let Some(status) = inbox_status {
            tx.commit()?;
            return Ok(StagePendingOutcome::Duplicate { status });
        }
        let watermark = tx
            .query_row(
                "SELECT min_retained_report_id FROM hubbot_report_watermarks WHERE bot_id = ?",
                params![bot_id],
                |row| row.get::<_, i64>(0),
            )
            .optional()?
            .unwrap_or(0);
        if row.report_message_id <= watermark {
            tx.commit()?;
            // Behind the watermark the id was already settled and pruned.
            return Ok(StagePendingOutcome::Duplicate {
                status: "applied".to_owned(),
            });
        }
        // Dedupe against the legacy reconciliation ledger (rows without an
        // inbox counterpart are treated as already applied).
        let legacy_claimed = tx
            .query_row(
                "SELECT 1 FROM hubbot_report_reconciliations WHERE report_id = ?",
                params![row.report_message_id],
                |_| Ok(()),
            )
            .optional()?;
        if legacy_claimed.is_some() {
            tx.commit()?;
            return Ok(StagePendingOutcome::Duplicate {
                status: "applied".to_owned(),
            });
        }
        tx.execute(
            "INSERT INTO hubbot_report_reconciliations (
                report_id, bot_id, scope_key, processed_at
             ) VALUES (?, ?, ?, ?)",
            params![row.report_message_id, bot_id, claim_scope, now],
        )?;
        tx.execute(
            "INSERT INTO hubbot_pending_report_inbox (
                report_key, bot_id, bot_name, room_id, origin_room_id,
                origin_room_resolved, origin_outreach_id, goal_scope_key,
                goal_instance_id, target_job_id, report_message_id, text,
                attachments_json, file_report_ids_json, followup_prompt,
                report_context_json, status, created_at_ms, updated_at_ms,
                applied_at_ms
             ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, NULL, NULL, 'pending', ?, ?, NULL)",
            params![
                row.report_key,
                bot_id,
                if row.bot_name.trim().is_empty() {
                    bot_id
                } else {
                    row.bot_name.trim()
                },
                row.room_id,
                row.origin_room_id,
                row.origin_room_resolved,
                row.origin_outreach_id,
                row.goal_scope_key,
                row.goal_instance_id,
                row.report_message_id,
                row.text,
                row.attachments_json,
                row.file_report_ids_json,
                now,
                now,
            ],
        )?;
        prune_report_reconciliations(&tx)?;
        // Applied inbox rows behind this bot's watermark can no longer be
        // redelivered (the claim above rejects them), so prune them with the
        // same bounds the reconciliation ledger uses. `pending`/`queued`
        // rows are never deleted: they are still awaiting application.
        tx.execute(
            "DELETE FROM hubbot_pending_report_inbox
             WHERE bot_id = ? AND status = 'applied' AND report_message_id <= ?",
            params![bot_id, watermark],
        )?;
        tx.commit()?;
        Ok(StagePendingOutcome::Inserted(row.report_key.clone()))
    }

    /// Durable pending-inbox rows still awaiting application, oldest first.
    /// `pending` rows were claimed but never dispatched (crash between claim
    /// and dispatch, or a dispatch that gave up after bounded retries); they
    /// drain on every engine reopen.
    pub fn drainable_pending_reports(&self) -> Result<Vec<PendingReportInboxRow>, JobsError> {
        let conn = self.inner.lock_db();
        let mut statement = conn.prepare(
            "SELECT report_key, bot_id, bot_name, room_id, origin_room_id,
                    origin_room_resolved, origin_outreach_id, goal_scope_key,
                    goal_instance_id, target_job_id, report_message_id, text,
                    attachments_json, file_report_ids_json, followup_prompt,
                    report_context_json, status, created_at_ms, updated_at_ms,
                    applied_at_ms
             FROM hubbot_pending_report_inbox
             WHERE status = 'pending'
             ORDER BY created_at_ms, report_key",
        )?;
        let rows = statement
            .query_map([], pending_report_inbox_from_row)?
            .collect::<Result<Vec<_>, _>>()?;
        Ok(rows)
    }

    /// Whether any `'pending'` inbox row exists at all — the live
    /// reconciler's quiet-tick fast path (no config fetch, no claim) when
    /// there is nothing actionable.
    pub fn has_pending_inbox_rows(&self) -> Result<bool, JobsError> {
        let conn = self.inner.lock_db();
        let exists: i64 = conn.query_row(
            "SELECT EXISTS(
                SELECT 1 FROM hubbot_pending_report_inbox WHERE status = 'pending'
             )",
            [],
            |row| row.get(0),
        )?;
        Ok(exists != 0)
    }

    /// Atomically claim up to `limit` drainable `'pending'` rows for a
    /// background drainer, in ONE transaction:
    ///
    /// 1. any `'pending'` row whose `drain_attempts` already reached
    ///    [`MAX_INBOX_DRAIN_ATTEMPTS`] (and whose lease is free) is first
    ///    dead-lettered `'unapplied'` with
    ///    `unapplied_reason = "drain_retry_budget_exhausted: ..."`;
    /// 2. the oldest claimable rows (free or expired lease) each get a fresh
    ///    unique `claim_token`, `claim_lease_until_ms = now_ms + lease_ms`,
    ///    and `drain_attempts + 1`, and ONLY those claimed rows are
    ///    returned.
    ///
    /// The CAS predicate (`status = 'pending' AND (lease IS NULL OR
    /// lease <= now_ms)`) makes concurrent drainers claim disjoint sets,
    /// so two live drains can never dispatch the same report.
    ///
    /// Callers MUST verify a usable digestion configuration exists BEFORE
    /// calling this: a config-absent tick must never claim rows nor consume
    /// `drain_attempts`.
    pub fn claim_pending_reports_for_drain(
        &self,
        limit: i64,
        lease_ms: i64,
        now_ms: i64,
    ) -> Result<Vec<ClaimedPendingReport>, JobsError> {
        let limit = limit.clamp(1, MAX_INBOX_DRAIN_BATCH);
        let lease_ms = lease_ms.max(1);
        let mut conn = self.inner.lock_db();
        let tx = conn.transaction()?;
        let exhausted_reason =
            format!("drain_retry_budget_exhausted: drain_attempts >= {MAX_INBOX_DRAIN_ATTEMPTS}");
        let dead_lettered = tx.execute(
            "UPDATE hubbot_pending_report_inbox
             SET status = 'unapplied', applied_at_ms = NULL,
                 unapplied_reason = ?, updated_at_ms = ?,
                 claim_token = NULL, claim_lease_until_ms = NULL
             WHERE status = 'pending' AND drain_attempts >= ?
               AND (claim_lease_until_ms IS NULL OR claim_lease_until_ms <= ?)",
            params![exhausted_reason, now_ms, MAX_INBOX_DRAIN_ATTEMPTS, now_ms],
        )?;
        if dead_lettered > 0 {
            tracing::warn!(
                rows = dead_lettered,
                "pending report inbox rows dead-lettered: drain retry budget exhausted"
            );
        }
        let mut claimed = Vec::new();
        {
            let keys: Vec<String> = {
                let mut statement = tx.prepare(
                    "SELECT report_key FROM hubbot_pending_report_inbox
                     WHERE status = 'pending'
                       AND (claim_lease_until_ms IS NULL OR claim_lease_until_ms <= ?)
                     ORDER BY created_at_ms, report_key
                     LIMIT ?",
                )?;
                let rows = statement
                    .query_map(params![now_ms, limit], |row| row.get::<_, String>(0))?
                    .collect::<Result<Vec<_>, _>>()?;
                drop(statement);
                rows
            };
            for key in keys {
                let token = mint_brain_id("inbox-drain");
                let updated = tx.execute(
                    "UPDATE hubbot_pending_report_inbox
                     SET claim_token = ?, claim_lease_until_ms = ?,
                         drain_attempts = drain_attempts + 1, updated_at_ms = ?
                     WHERE report_key = ? AND status = 'pending'
                       AND (claim_lease_until_ms IS NULL OR claim_lease_until_ms <= ?)",
                    params![token, now_ms + lease_ms, now_ms, key, now_ms],
                )?;
                if updated == 0 {
                    continue;
                }
                let row = tx
                    .query_row(
                        "SELECT report_key, bot_id, bot_name, room_id, origin_room_id,
                                origin_room_resolved, origin_outreach_id, goal_scope_key,
                                goal_instance_id, target_job_id, report_message_id, text,
                                attachments_json, file_report_ids_json, followup_prompt,
                                report_context_json, status, created_at_ms, updated_at_ms,
                                applied_at_ms
                         FROM hubbot_pending_report_inbox WHERE report_key = ?",
                        params![key],
                        pending_report_inbox_from_row,
                    )
                    .optional()?;
                if let Some(row) = row {
                    claimed.push(ClaimedPendingReport {
                        row,
                        claim_token: token,
                    });
                }
            }
        }
        tx.commit()?;
        Ok(claimed)
    }

    /// Claim a SPECIFIC set of `'pending'` rows for an ingress flush, with
    /// the same bounded-lease CAS predicate as
    /// [`Self::claim_pending_reports_for_drain`]. Returns ONLY the subset
    /// this flusher actually won: rows already claimed by a background live
    /// drainer (active lease) or already attached (`queued`) / settled are
    /// silently skipped, so ingress-flush and background drain can never
    /// both dispatch the same report.
    pub fn claim_specific_pending_reports(
        &self,
        report_keys: &[String],
        lease_ms: i64,
        now_ms: i64,
    ) -> Result<Vec<ClaimedPendingReport>, JobsError> {
        if report_keys.is_empty() {
            return Ok(Vec::new());
        }
        let lease_ms = lease_ms.max(1);
        let mut conn = self.inner.lock_db();
        let tx = conn.transaction()?;
        let mut claimed = Vec::with_capacity(report_keys.len());
        for key in report_keys {
            let token = mint_brain_id("inbox-flush");
            let updated = tx.execute(
                "UPDATE hubbot_pending_report_inbox
                 SET claim_token = ?, claim_lease_until_ms = ?,
                     drain_attempts = drain_attempts + 1, updated_at_ms = ?
                 WHERE report_key = ? AND status = 'pending'
                   AND (claim_lease_until_ms IS NULL OR claim_lease_until_ms <= ?)",
                params![token, now_ms + lease_ms, now_ms, key, now_ms],
            )?;
            if updated == 0 {
                continue;
            }
            let row = tx
                .query_row(
                    "SELECT report_key, bot_id, bot_name, room_id, origin_room_id,
                            origin_room_resolved, origin_outreach_id, goal_scope_key,
                            goal_instance_id, target_job_id, report_message_id, text,
                            attachments_json, file_report_ids_json, followup_prompt,
                            report_context_json, status, created_at_ms, updated_at_ms,
                            applied_at_ms
                     FROM hubbot_pending_report_inbox WHERE report_key = ?",
                    params![key],
                    pending_report_inbox_from_row,
                )
                .optional()?;
            if let Some(row) = row {
                claimed.push(ClaimedPendingReport {
                    row,
                    claim_token: token,
                });
            }
        }
        tx.commit()?;
        Ok(claimed)
    }

    /// Release drain claims this drainer still holds on `'pending'` rows
    /// (for example a dispatch that failed before any job consumed them).
    /// Each `(report_key, claim_token)` pair must match exactly
    /// (`WHERE status = 'pending' AND claim_token = ?`), so a stale token
    /// can never release a row a newer drainer re-claimed. The claim fields
    /// are cleared; `last_error` records the release reason.
    ///
    /// `consume_attempt` keeps `drain_attempts` as-is (a real dispatch
    /// attempt was consumed — including expired stalled leases).
    /// `consume_attempt = false` (config vanished between the check and the
    /// dispatch) ROLLS the budget back: `drain_attempts = MAX(0,
    /// drain_attempts - 1)`, so `awaiting_config` rows can never be
    /// dead-lettered by config-absent ticks.
    pub fn release_pending_report_claim(
        &self,
        claims: &[(String, String)],
        last_error: Option<&str>,
        consume_attempt: bool,
    ) -> Result<usize, JobsError> {
        if claims.is_empty() {
            return Ok(0);
        }
        let now = Utc::now().timestamp_millis();
        let mut conn = self.inner.lock_db();
        let tx = conn.transaction()?;
        let mut released = 0;
        for (report_key, claim_token) in claims {
            released += tx.execute(
                "UPDATE hubbot_pending_report_inbox
                 SET claim_token = NULL, claim_lease_until_ms = NULL,
                     last_error = ?, updated_at_ms = ?,
                     drain_attempts = CASE WHEN ? THEN drain_attempts
                                           ELSE MAX(0, drain_attempts - 1) END
                 WHERE report_key = ? AND status = 'pending' AND claim_token = ?",
                params![last_error, now, consume_attempt, report_key, claim_token],
            )?;
        }
        tx.commit()?;
        Ok(released)
    }

    /// Renew the drain leases of claims a dispatcher still holds on
    /// `'pending'` rows — the guard for an unbounded open-job wait
    /// (`dispatch_bot_report_for_open_job` can loop on a running LLM turn
    /// far past the 30s default lease). Each `(report_key, claim_token)`
    /// pair must match exactly (`WHERE status = 'pending' AND
    /// claim_token = ?`), so:
    ///
    /// * a row still owned by this dispatcher gets
    ///   `claim_lease_until_ms = now_ms + lease_ms` (the periodic live
    ///   reconciler can never re-claim and double-dispatch it);
    /// * a row settled, attached, or re-claimed under a newer token is NOT
    ///   renewed — the returned count stays below `claims.len()` and the
    ///   caller must abort the dispatch instead of double-dispatching.
    ///
    /// Returns how many claims were actually renewed. Zero claims renews
    /// zero rows (the legacy id-less dispatch path carries no lease).
    pub fn renew_pending_report_lease(
        &self,
        claims: &[(String, String)],
        lease_ms: i64,
        now_ms: i64,
    ) -> Result<usize, JobsError> {
        if claims.is_empty() {
            return Ok(0);
        }
        let lease_ms = lease_ms.max(1);
        let conn = self.inner.lock_db();
        let mut renewed = 0;
        for (report_key, claim_token) in claims {
            renewed += conn.execute(
                "UPDATE hubbot_pending_report_inbox
                 SET claim_lease_until_ms = ?1, updated_at_ms = ?2
                 WHERE report_key = ?3 AND status = 'pending' AND claim_token = ?4",
                params![now_ms + lease_ms, now_ms, report_key, claim_token],
            )?;
        }
        Ok(renewed)
    }

    /// Read-only current status of one durable inbox row — the ingress
    /// duplicate-replay fast path. NEVER claims and NEVER writes: a known
    /// row's current status is the authoritative replay answer
    /// (`pending`/`queued` → 202 not digested, `applied` → 200 digested,
    /// `unapplied` → 200 not accepted) even while the RAM coalesce buffer
    /// is at capacity, because a duplicate never enters the buffer.
    pub fn lookup_pending_report_status(
        &self,
        report_key: &str,
    ) -> Result<Option<String>, JobsError> {
        let conn = self.inner.lock_db();
        let status: Option<String> = conn
            .query_row(
                "SELECT status FROM hubbot_pending_report_inbox WHERE report_key = ?",
                params![report_key],
                |row| row.get(0),
            )
            .optional()?;
        Ok(status)
    }

    /// Read-only status lookup by broker `report_message_id` for the
    /// cross-process unknown-delivery reconciler (`GET /internal/bot-report/:id/status`).
    pub fn lookup_pending_report_by_message_id(
        &self,
        report_message_id: i64,
    ) -> Result<Option<PendingReportDeliveryStatus>, JobsError> {
        let conn = self.inner.lock_db();
        let row = conn
            .query_row(
                "SELECT report_message_id, status, target_job_id, drain_attempts, unapplied_reason, updated_at_ms
                 FROM hubbot_pending_report_inbox
                 WHERE report_message_id = ?
                 ORDER BY updated_at_ms DESC
                 LIMIT 1",
                params![report_message_id],
                |row| {
                    Ok(PendingReportDeliveryStatus {
                        report_message_id: row.get(0)?,
                        status: row.get(1)?,
                        target_job_id: row.get(2)?,
                        drain_attempts: row.get(3)?,
                        reason: row.get(4)?,
                        updated_at_ms: row.get(5)?,
                    })
                },
            )
            .optional()?;
        Ok(row)
    }

    /// Close `queued` inbox rows whose target job can no longer consume
    /// them — WITHOUT ever trusting `job.status` alone for `applied` (PR
    /// #505). Per target-job outcome:
    ///
    /// * `waiting` → the row returns to `pending` so the reopen drain
    ///   re-dispatches and executes it cleanly (the stale-attempt fence in
    ///   `attach_pending_reports_tx` prevents double execution of an
    ///   already-applied report);
    /// * `completed` → `applied` ONLY when the job's settlement itself
    ///   recorded confirmed completion (`RESUME_FLAG_COMPLETED_CONFIRMED`);
    ///   a force completion or out-of-band closeout never confirms
    ///   execution, so its rows become `unapplied`;
    /// * `failed` / `cancelled` / missing row → explicitly `unapplied`
    ///   (NEVER `applied`), preserving the reason for CEO inspection.
    ///
    /// `queued`/`running` targets keep their rows: the attached turn may
    /// still run and settle them.
    pub(crate) fn reconcile_stranded_queued_reports(&self) -> Result<usize, JobsError> {
        let now = Utc::now().timestamp_millis();
        let mut conn = self.inner.lock_db();
        let tx = conn.transaction()?;
        let stranded: Vec<(String, Option<i64>)> = {
            let mut statement = tx.prepare(
                "SELECT report_key, target_job_id FROM hubbot_pending_report_inbox
                 WHERE status = 'queued'",
            )?;
            statement
                .query_map([], |row| Ok((row.get(0)?, row.get(1)?)))?
                .collect::<Result<Vec<_>, _>>()?
        };
        let mut updated = 0;
        for (report_key, target_job_id) in stranded {
            let Some(target) = target_job_id else {
                // A queued row that was never actually attached to a job is a
                // torn attach, not a consumed report: it goes back to
                // `pending` so the drain dispatches it.
                updated += tx.execute(
                    "UPDATE hubbot_pending_report_inbox
                     SET status = 'pending', updated_at_ms = ?
                     WHERE report_key = ? AND status = 'queued'",
                    params![now, report_key],
                )?;
                continue;
            };
            let target_state: Option<(String, i64, Option<String>)> = tx
                .query_row(
                    "SELECT status, resume_flags, error FROM hubbot_jobs WHERE id = ?",
                    params![target],
                    |row| {
                        Ok((
                            row.get::<_, String>(0)?,
                            row.get::<_, i64>(1)?,
                            row.get::<_, Option<String>>(2)?,
                        ))
                    },
                )
                .optional()?;
            let Some((status, flags, target_error)) = target_state else {
                updated += close_stranded_row_tx(
                    &tx,
                    &report_key,
                    now,
                    format!("target job {target} no longer exists"),
                )?;
                continue;
            };
            if matches!(status.as_str(), "queued" | "running") {
                // Active target: the attached turn may still run and settle.
                continue;
            }
            if status == "waiting" {
                // The consuming turn never completed (for example a transient
                // failure from the pre-transactional build, or a torn settle):
                // hand the report back to the drain instead of guessing.
                updated += tx.execute(
                    "UPDATE hubbot_pending_report_inbox
                     SET status = 'pending', updated_at_ms = ?
                     WHERE report_key = ? AND status = 'queued'",
                    params![now, report_key],
                )?;
                continue;
            }
            let confirmed_completion =
                status == "completed" && (flags & RESUME_FLAG_COMPLETED_CONFIRMED) != 0;
            if confirmed_completion {
                // The settling turn ran to confirmed success but the row was
                // left behind by the pre-transactional build's crash gap:
                // apply it — the only path besides settlement itself that
                // may ever write `applied`.
                updated += tx.execute(
                    "UPDATE hubbot_pending_report_inbox
                     SET status = 'applied', applied_at_ms = ?, updated_at_ms = ?,
                         unapplied_reason = NULL
                     WHERE report_key = ? AND status = 'queued'",
                    params![now, now, report_key],
                )?;
            } else {
                let reason = match status.as_str() {
                    "completed" => "target job completed without confirmed execution \
                         (force completion or out-of-band closeout)"
                        .to_owned(),
                    "failed" => format!(
                        "target job {target} failed: {}",
                        target_error.as_deref().unwrap_or("unknown error")
                    ),
                    "cancelled" => format!(
                        "target job {target} cancelled: {}",
                        target_error.as_deref().unwrap_or("unknown reason")
                    ),
                    other => format!("target job {target} is {other}"),
                };
                updated += close_stranded_row_tx(&tx, &report_key, now, reason)?;
            }
        }
        tx.commit()?;
        Ok(updated)
    }

    /// Parsed crash-safe resume payload stored on `hubbot_jobs`.
    pub(crate) fn pending_resume_payload(
        &self,
        id: i64,
    ) -> Result<Option<PendingResumePayload>, JobsError> {
        let raw: Option<String> = self
            .inner
            .lock_db()
            .query_row(
                "SELECT pending_resume_json FROM hubbot_jobs WHERE id = ?",
                params![id],
                |row| row.get(0),
            )
            .optional()?
            .flatten();
        match raw {
            None => Ok(None),
            Some(json) => Ok(serde_json::from_str(&json)?),
        }
    }

    /// Upsert one pending outreach follow-up row (idempotent by outreach
    /// key). The in-memory wakeup map and the durable ledger stay in sync:
    /// a row is written when a timer is armed and removed when the entry is
    /// cancelled or consumed, so a restart re-arms exactly the wakeups that
    /// were still pending.
    pub fn upsert_pending_outreach(&self, row: &PendingOutreachRow) -> Result<(), JobsError> {
        if !row.is_persistable() {
            return Err(JobsError::Validation(
                "pending outreach row must carry a positive message id, target, and scope room"
                    .to_owned(),
            ));
        }
        let conn = self.inner.lock_db();
        conn.execute(
            "INSERT INTO hubbot_pending_outreach (
                outreach_key, target_peer_id, target_label, scope_room_id,
                message_id, summary, original_request, created_at_ms, fire_at_ms
             ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
             ON CONFLICT(outreach_key) DO UPDATE SET
                target_peer_id = excluded.target_peer_id,
                target_label = excluded.target_label,
                scope_room_id = excluded.scope_room_id,
                message_id = excluded.message_id,
                summary = excluded.summary,
                original_request = excluded.original_request,
                created_at_ms = excluded.created_at_ms,
                fire_at_ms = excluded.fire_at_ms",
            params![
                row.outreach_key.trim(),
                row.target_peer_id.trim(),
                row.target_label.trim(),
                row.scope_room_id.trim(),
                row.message_id,
                row.summary,
                row.original_request,
                row.created_at_ms,
                row.fire_at_ms,
            ],
        )?;
        Ok(())
    }

    /// Load every persisted pending outreach row, oldest first. The table is
    /// bounded by the in-memory wakeup cap, so a full scan is cheap.
    pub fn load_pending_outreach(&self) -> Result<Vec<PendingOutreachRow>, JobsError> {
        let conn = self.inner.lock_db();
        let mut statement = conn.prepare(
            "SELECT outreach_key, target_peer_id, target_label, scope_room_id,
                    message_id, summary, original_request, created_at_ms, fire_at_ms
             FROM hubbot_pending_outreach
             ORDER BY created_at_ms ASC, message_id ASC",
        )?;
        let rows = statement
            .query_map([], pending_outreach_row_from_sql)?
            .collect::<Result<Vec<_>, _>>()?;
        Ok(rows)
    }

    /// Delete rows by exact outreach keys and return how many were removed.
    pub fn delete_pending_outreach(&self, keys: &[&str]) -> Result<usize, JobsError> {
        let keys: Vec<&str> = keys
            .iter()
            .map(|key| key.trim())
            .filter(|key| !key.is_empty())
            .collect();
        if keys.is_empty() {
            return Ok(0);
        }
        let conn = self.inner.lock_db();
        let mut removed = 0;
        for key in keys {
            removed += conn.execute(
                "DELETE FROM hubbot_pending_outreach WHERE outreach_key = ?",
                params![key],
            )?;
        }
        Ok(removed)
    }

    /// Store one confirmation card (see `pending_cards`).
    pub(crate) fn insert_confirm_card(&self, row: &ConfirmCardRow) -> Result<(), JobsError> {
        insert_confirm_card_row(&self.inner.lock_db(), row)
    }

    /// Store a card, close the ones it takes over and forget those made before
    /// `cutoff_ms`, all or nothing.
    pub(crate) fn stage_confirm_card(
        &self,
        row: &ConfirmCardRow,
        replaced: &[String],
        cutoff_ms: i64,
    ) -> Result<(), JobsError> {
        let mut conn = self.inner.lock_db();
        let tx = conn.transaction()?;
        tx.execute(
            "DELETE FROM hubbot_confirm_cards WHERE created_at_ms < ?",
            params![cutoff_ms],
        )?;
        for id in replaced {
            tx.execute(
                "UPDATE hubbot_confirm_cards
                 SET state = 'replaced', replaced_by = ?, answered_at_ms = ?
                 WHERE id = ? AND state = 'open'",
                params![row.id, row.created_at_ms, id],
            )?;
        }
        insert_confirm_card_row(&tx, row)?;
        tx.commit()?;
        drop(conn);
        self.inner.cards_changed.notify_one();
        Ok(())
    }

    /// Open a card again that was claimed but ran nothing.
    pub(crate) fn reopen_confirm_card(&self, id: &str) -> Result<(), JobsError> {
        self.inner.lock_db().execute(
            "UPDATE hubbot_confirm_cards SET state = 'open', answered_at_ms = NULL, outcome = NULL
             WHERE id = ? AND state = 'done'",
            params![id],
        )?;
        self.inner.cards_changed.notify_one();
        Ok(())
    }

    /// Every stored confirmation card, oldest first.
    pub(crate) fn list_confirm_cards(&self) -> Result<Vec<ConfirmCardRow>, JobsError> {
        let conn = self.inner.lock_db();
        let mut statement = conn
            .prepare("SELECT * FROM hubbot_confirm_cards ORDER BY created_at_ms ASC, rowid ASC")?;
        let rows = statement
            .query_map([], confirm_card_row)?
            .collect::<Result<Vec<_>, _>>()?;
        Ok(rows)
    }

    /// Move an open card to `state`. `false`: it was no longer open, so exactly
    /// one press ever gets to run a card.
    pub(crate) fn close_confirm_card(&self, id: &str, state: &str) -> Result<bool, JobsError> {
        let changed = self.inner.lock_db().execute(
            "UPDATE hubbot_confirm_cards
             SET state = ?1, answered_at_ms = ?2,
                 outcome = CASE WHEN ?1 = 'done' THEN 'running' END
             WHERE id = ?3 AND state = 'open'",
            params![state, Utc::now().timestamp_millis(), id],
        )?;
        self.inner.cards_changed.notify_one();
        Ok(changed == 1)
    }

    /// Record what became of a card that was run.
    pub(crate) fn finish_confirm_card(&self, id: &str, outcome: &str) -> Result<(), JobsError> {
        self.inner.lock_db().execute(
            "UPDATE hubbot_confirm_cards SET outcome = ? WHERE id = ? AND state = 'done'",
            params![outcome, id],
        )?;
        self.inner.cards_changed.notify_one();
        Ok(())
    }

    /// Returns when a confirmation card may have changed.
    pub(crate) async fn confirm_card_changed(&self) {
        self.inner.cards_changed.notified().await;
    }

    /// Cards whose state the hub has not been told yet, oldest first. A card
    /// nobody touched is not news; one that was given back is.
    pub(crate) fn untold_confirm_cards(
        &self,
        limit: usize,
    ) -> Result<Vec<ConfirmCardRow>, JobsError> {
        let conn = self.inner.lock_db();
        let mut statement = conn.prepare(
            "SELECT * FROM hubbot_confirm_cards
             WHERE approval_id IS NULL
               AND COALESCE(told, 'open|') <> state || '|' || COALESCE(outcome, '')
             ORDER BY created_at_ms ASC, rowid ASC LIMIT ?",
        )?;
        let rows = statement
            .query_map([limit as i64], confirm_card_row)?
            .collect::<Result<Vec<_>, _>>()?;
        Ok(rows)
    }

    /// The hub knows these cards as they are in `rows`; a later change is news.
    pub(crate) fn mark_confirm_cards_told(&self, rows: &[ConfirmCardRow]) -> Result<(), JobsError> {
        let conn = self.inner.lock_db();
        for row in rows {
            conn.execute(
                "UPDATE hubbot_confirm_cards SET told = ? WHERE id = ?",
                params![
                    format!("{}|{}", row.state, row.outcome.as_deref().unwrap_or("")),
                    row.id
                ],
            )?;
        }
        Ok(())
    }

    /// Keep one act HubBot did without a card; older ones are forgotten.
    pub(crate) fn record_own_act(&self, act: &OwnActRow) -> Result<(), JobsError> {
        let conn = self.inner.lock_db();
        conn.execute(
            "INSERT INTO hubbot_own_acts (at_ms, job_id, tool, target_id, summary, ok)
             VALUES (?, ?, ?, ?, ?, ?)",
            params![
                act.at_ms,
                act.job_id,
                act.tool,
                act.target_id,
                act.summary,
                act.ok
            ],
        )?;
        conn.execute(
            "DELETE FROM hubbot_own_acts WHERE at_ms < ?",
            params![act.at_ms - OWN_ACTS_KEEP_MS],
        )?;
        Ok(())
    }

    /// Take a place for one message to a bot, unless `per_run` or `per_hour`
    /// is used up. Counting and taking are one step, so runs side by side can
    /// never share a place.
    pub(crate) fn claim_own_send(
        &self,
        act: &OwnActRow,
        since_ms: i64,
        per_run: usize,
        per_hour: usize,
    ) -> Result<Option<i64>, JobsError> {
        let conn = self.inner.lock_db();
        let taken = conn.execute(
            "INSERT INTO hubbot_own_acts (at_ms, job_id, tool, target_id, summary, ok)
             SELECT ?1, ?2, ?3, ?4, ?5, 0
             WHERE (SELECT COUNT(*) FROM hubbot_own_acts
                    WHERE target_id = ?4 AND job_id = ?2) < ?6
               AND (SELECT COUNT(*) FROM hubbot_own_acts
                    WHERE target_id = ?4 AND job_id IS NOT NULL AND at_ms >= ?7) < ?8",
            params![
                act.at_ms,
                act.job_id,
                act.tool,
                act.target_id,
                act.summary,
                per_run,
                since_ms,
                per_hour
            ],
        )?;
        Ok((taken > 0).then(|| conn.last_insert_rowid()))
    }

    pub(crate) fn settle_own_send(&self, id: i64, ok: bool) -> Result<(), JobsError> {
        self.inner.lock_db().execute(
            "UPDATE hubbot_own_acts SET ok = ? WHERE id = ?",
            params![ok, id],
        )?;
        Ok(())
    }

    pub(crate) fn release_own_send(&self, id: i64) -> Result<(), JobsError> {
        self.inner.lock_db().execute(
            "DELETE FROM hubbot_own_acts WHERE id = ? AND ok = 0",
            params![id],
        )?;
        Ok(())
    }

    /// Acts done without a card since `since_ms`, oldest first.
    pub(crate) fn list_own_acts_since(&self, since_ms: i64) -> Result<Vec<OwnActRow>, JobsError> {
        let conn = self.inner.lock_db();
        let mut statement = conn.prepare(
            "SELECT at_ms, job_id, tool, target_id, summary, ok
             FROM hubbot_own_acts WHERE at_ms >= ? ORDER BY at_ms ASC, id ASC",
        )?;
        let rows = statement
            .query_map(params![since_ms], |row| {
                Ok(OwnActRow {
                    at_ms: row.get("at_ms")?,
                    job_id: row.get("job_id")?,
                    tool: row.get("tool")?,
                    target_id: row.get("target_id")?,
                    summary: row.get("summary")?,
                    ok: row.get("ok")?,
                })
            })?
            .collect::<Result<Vec<_>, _>>()?;
        Ok(rows)
    }

    /// What unattended runs already sent to one bot: in this run, and in all
    /// of them since `since_ms`. A failed send counts, it may have arrived.
    pub(crate) fn count_own_sends(
        &self,
        target_id: &str,
        job_id: i64,
        since_ms: i64,
    ) -> Result<(usize, usize), JobsError> {
        Ok(self.inner.lock_db().query_row(
            "SELECT COALESCE(SUM(job_id = ?2), 0), COALESCE(SUM(at_ms >= ?3), 0)
             FROM hubbot_own_acts WHERE target_id = ?1 AND job_id IS NOT NULL",
            params![target_id, job_id, since_ms],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )?)
    }

    /// Add to a counter that is no offer, such as the turns since the last look
    /// back, and return where it stands.
    pub(crate) fn count_offer(&self, key: &str, by: i64) -> Result<i64, JobsError> {
        Ok(self.inner.lock_db().query_row(
            "INSERT INTO hubbot_offers (key, at_ms, count, label) VALUES (?1, 0, ?2, '')
             ON CONFLICT(key) DO UPDATE SET count = count + ?2
             RETURNING count",
            params![key, by],
            |row| row.get(0),
        )?)
    }

    /// Remember what HubBot proposed by itself, for good.
    pub(crate) fn record_offer(&self, key: &str, at_ms: i64, label: &str) -> Result<(), JobsError> {
        self.inner.lock_db().execute(
            "INSERT OR REPLACE INTO hubbot_offers (key, at_ms, count, label) VALUES (?, ?, 1, ?)",
            params![key, at_ms, label],
        )?;
        Ok(())
    }

    /// `since_ms` 0: ever.
    pub(crate) fn was_offered(&self, key: &str, since_ms: i64) -> Result<bool, JobsError> {
        Ok(self.inner.lock_db().query_row(
            "SELECT EXISTS (SELECT 1 FROM hubbot_offers WHERE key = ? AND at_ms > ?)",
            params![key, since_ms],
            |row| row.get(0),
        )?)
    }

    pub(crate) fn offers_since(&self, since_ms: i64) -> Result<usize, JobsError> {
        Ok(self.inner.lock_db().query_row(
            "SELECT COUNT(*) FROM hubbot_offers WHERE at_ms >= ? AND at_ms > 0",
            params![since_ms],
            |row| row.get(0),
        )?)
    }

    /// What was proposed under keys with this beginning, newest first.
    pub(crate) fn offered_labels(
        &self,
        prefix: &str,
        limit: usize,
    ) -> Result<Vec<String>, JobsError> {
        let conn = self.inner.lock_db();
        let mut statement = conn.prepare(
            "SELECT label FROM hubbot_offers
             WHERE at_ms > 0 AND substr(key, 1, length(?1)) = ?1
             ORDER BY at_ms DESC LIMIT ?2",
        )?;
        let labels = statement
            .query_map(params![prefix, limit], |row| row.get(0))?
            .collect::<Result<Vec<_>, _>>()?;
        Ok(labels)
    }

    /// Remove and return every durable pending outreach row that this bot
    /// report answers: rows whose outreach message the report replies to, or
    /// rows targeting the reporting bot itself (ASCII case-insensitive, the
    /// same predicate the in-memory cancel uses). The removed rows are
    /// returned so the caller can resolve the originating conversation room.
    pub fn take_pending_outreach_for_reply(
        &self,
        reply_to_message_id: Option<i64>,
        target_peer_id: &str,
    ) -> Result<Vec<PendingOutreachRow>, JobsError> {
        let reply_id = reply_to_message_id.filter(|id| *id > 0);
        let target_peer_id = target_peer_id.trim();
        if reply_id.is_none() && target_peer_id.is_empty() {
            return Ok(Vec::new());
        }
        let matched: Vec<PendingOutreachRow> = self
            .load_pending_outreach()?
            .into_iter()
            .filter(|row| {
                reply_id.is_some_and(|id| id == row.message_id)
                    || (!target_peer_id.is_empty()
                        && row.target_peer_id.eq_ignore_ascii_case(target_peer_id))
            })
            .collect();
        if matched.is_empty() {
            return Ok(matched);
        }
        let keys: Vec<String> = matched.iter().map(|row| row.outreach_key.clone()).collect();
        self.delete_pending_outreach(&keys.iter().map(String::as_str).collect::<Vec<_>>())?;
        Ok(matched)
    }
}

fn query_working_plan(
    conn: &Connection,
    scope_key: &str,
) -> Result<Option<WorkingPlan>, JobsError> {
    conn.query_row(
        "SELECT scope_key, instance_id, goal, phase, blocked_reason, steps_json,
                facts_json, linked_mission_id, revision, updated_at
         FROM hubbot_working_plans WHERE scope_key = ?",
        params![scope_key],
        working_plan_from_row,
    )
    .optional()
    .map_err(Into::into)
}

fn working_plan_from_row(row: &Row<'_>) -> rusqlite::Result<WorkingPlan> {
    let steps_json: String = row.get("steps_json")?;
    let facts_json: String = row.get("facts_json")?;
    Ok(WorkingPlan {
        scope_key: row.get("scope_key")?,
        instance_id: row.get("instance_id")?,
        goal: row.get("goal")?,
        phase: row.get("phase")?,
        blocked_reason: row.get("blocked_reason")?,
        steps: serde_json::from_str(&steps_json).unwrap_or_default(),
        facts: serde_json::from_str(&facts_json).unwrap_or_default(),
        linked_mission_id: row.get("linked_mission_id")?,
        revision: row.get("revision")?,
        updated_at: row.get("updated_at")?,
    })
}

fn turn_digest_from_row(row: &Row<'_>) -> rusqlite::Result<TurnDigest> {
    let tools_json: String = row.get("tools_json")?;
    let outcomes_json: String = row.get("outcomes_json")?;
    Ok(TurnDigest {
        id: row.get("id")?,
        scope_key: row.get("scope_key")?,
        turn_ts: row.get("turn_ts")?,
        user_summary: row.get("user_summary")?,
        tools: serde_json::from_str(&tools_json).unwrap_or_default(),
        outcomes: serde_json::from_str(&outcomes_json).unwrap_or_default(),
        created_at: row.get("created_at")?,
    })
}

fn tool_spill_from_row(row: &Row<'_>) -> rusqlite::Result<ToolSpill> {
    Ok(ToolSpill {
        spill_id: row.get("spill_id")?,
        scope_key: row.get("scope_key")?,
        tool_name: row.get("tool_name")?,
        call_id: row.get("call_id")?,
        content: row.get("content")?,
        char_len: row.get("char_len")?,
        created_at: row.get("created_at")?,
    })
}

fn pending_report_inbox_from_row(row: &Row<'_>) -> rusqlite::Result<PendingReportInboxRow> {
    Ok(PendingReportInboxRow {
        report_key: row.get("report_key")?,
        bot_id: row.get("bot_id")?,
        bot_name: row.get("bot_name")?,
        room_id: row.get("room_id")?,
        origin_room_id: row.get("origin_room_id")?,
        origin_room_resolved: row.get::<_, i64>("origin_room_resolved")? != 0,
        origin_outreach_id: row.get("origin_outreach_id")?,
        goal_scope_key: row.get("goal_scope_key")?,
        goal_instance_id: row.get("goal_instance_id")?,
        target_job_id: row.get("target_job_id")?,
        report_message_id: row.get("report_message_id")?,
        text: row.get("text")?,
        attachments_json: row.get("attachments_json")?,
        file_report_ids_json: row.get("file_report_ids_json")?,
        followup_prompt: row.get("followup_prompt")?,
        report_context_json: row.get("report_context_json")?,
        status: row.get("status")?,
        created_at_ms: row.get("created_at_ms")?,
        updated_at_ms: row.get("updated_at_ms")?,
        applied_at_ms: row.get("applied_at_ms")?,
    })
}

/// Bound the reconciliation ledger to [`MAX_REPORT_RECONCILIATIONS`] newest
/// rows, advancing each evicted owner's watermark in the same transaction
/// before deletion. Shared by the legacy claim and the durable inbox stage
/// paths so both dedupe ledgers prune identically.
fn prune_report_reconciliations(tx: &Connection) -> Result<(), JobsError> {
    let mut statement = tx.prepare(
        "SELECT report_id, bot_id FROM hubbot_report_reconciliations ORDER BY report_id DESC",
    )?;
    let rows = statement
        .query_map([], |row| {
            Ok((row.get::<_, i64>(0)?, row.get::<_, String>(1)?))
        })?
        .collect::<Result<Vec<_>, _>>()?;
    drop(statement);
    if rows.len() > MAX_REPORT_RECONCILIATIONS {
        let evicted = &rows[MAX_REPORT_RECONCILIATIONS..];
        let mut by_bot: HashMap<String, i64> = HashMap::new();
        for (evicted_id, bot_id) in evicted {
            by_bot
                .entry(bot_id.clone())
                .and_modify(|current| *current = (*current).max(*evicted_id))
                .or_insert(*evicted_id);
        }
        for (bot_id, max_evicted) in by_bot {
            tx.execute(
                "INSERT INTO hubbot_report_watermarks (bot_id, min_retained_report_id)
                 VALUES (?, ?)
                 ON CONFLICT(bot_id) DO UPDATE SET
                    min_retained_report_id = MAX(min_retained_report_id, excluded.min_retained_report_id)",
                params![bot_id, max_evicted],
            )?;
        }
        for (evicted_id, _) in evicted {
            tx.execute(
                "DELETE FROM hubbot_report_reconciliations WHERE report_id = ?",
                params![evicted_id],
            )?;
        }
    }
    Ok(())
}

fn pending_outreach_row_from_sql(row: &Row<'_>) -> rusqlite::Result<PendingOutreachRow> {
    Ok(PendingOutreachRow {
        outreach_key: row.get("outreach_key")?,
        target_peer_id: row.get("target_peer_id")?,
        target_label: row.get("target_label")?,
        scope_room_id: row.get("scope_room_id")?,
        message_id: row.get("message_id")?,
        summary: row.get("summary")?,
        original_request: row.get("original_request")?,
        created_at_ms: row.get("created_at_ms")?,
        fire_at_ms: row.get("fire_at_ms")?,
    })
}

fn compaction_record_from_row(row: &Row<'_>) -> rusqlite::Result<HubBotCompactionRecord> {
    let created_at: String = row.get("created_at")?;
    let round_idx: i64 = row.get("round_idx")?;
    let tokens_before: i64 = row.get("tokens_before")?;
    let tokens_after: i64 = row.get("tokens_after")?;
    let dropped_messages: i64 = row.get("dropped_messages")?;
    Ok(HubBotCompactionRecord {
        id: row.get("id")?,
        scope_key: row.get("scope_key")?,
        job_id: row.get("job_id")?,
        round_idx: u32::try_from(round_idx).map_err(|_| {
            rusqlite::Error::FromSqlConversionFailure(
                0,
                rusqlite::types::Type::Integer,
                format!("invalid compaction round index: {round_idx}").into(),
            )
        })?,
        trigger: row.get("trigger")?,
        tokens_before: u64::try_from(tokens_before).map_err(|_| {
            rusqlite::Error::FromSqlConversionFailure(
                0,
                rusqlite::types::Type::Integer,
                format!("invalid compaction token count: {tokens_before}").into(),
            )
        })?,
        tokens_after: u64::try_from(tokens_after).map_err(|_| {
            rusqlite::Error::FromSqlConversionFailure(
                0,
                rusqlite::types::Type::Integer,
                format!("invalid compaction token count: {tokens_after}").into(),
            )
        })?,
        dropped_messages: u32::try_from(dropped_messages).map_err(|_| {
            rusqlite::Error::FromSqlConversionFailure(
                0,
                rusqlite::types::Type::Integer,
                format!("invalid compaction dropped count: {dropped_messages}").into(),
            )
        })?,
        summary_preview: row.get("summary_preview")?,
        created_at: parse_time(&created_at).map_err(invalid_sql_data)?,
    })
}

fn handoff_record_from_row(row: &Row<'_>) -> rusqlite::Result<HubBotHandoffRecord> {
    let created_at: String = row.get("created_at")?;
    let handoff_depth: i64 = row.get("handoff_depth")?;
    Ok(HubBotHandoffRecord {
        id: row.get("id")?,
        scope_key: row.get("scope_key")?,
        job_id: row.get("job_id")?,
        handoff_depth: u32::try_from(handoff_depth).map_err(|_| {
            rusqlite::Error::FromSqlConversionFailure(
                0,
                rusqlite::types::Type::Integer,
                format!("invalid handoff depth: {handoff_depth}").into(),
            )
        })?,
        trigger: row.get("trigger")?,
        packet_json: row.get("packet_json")?,
        created_at: parse_time(&created_at).map_err(invalid_sql_data)?,
    })
}

#[derive(Default)]
struct ReceiptSqlValues {
    input_tokens: Option<i64>,
    output_tokens: Option<i64>,
    total_tokens: Option<i64>,
    tool_calls: Option<i64>,
    duration_ms: Option<i64>,
    provider: Option<String>,
    model: Option<String>,
    cost_usd: Option<f64>,
    cost_status: Option<String>,
}

fn sqlite_u64(value: Option<u64>) -> Option<i64> {
    value.map(|value| i64::try_from(value).unwrap_or(i64::MAX))
}

fn sqlite_u32(value: Option<u32>) -> Option<i64> {
    value.map(i64::from)
}

fn merge_usage_receipts(
    prior: Option<&UsageReceipt>,
    latest: Option<UsageReceipt>,
) -> Option<UsageReceipt> {
    match (prior, latest) {
        (None, None) => None,
        (Some(prior), None) => Some(prior.clone()),
        (None, Some(latest)) => Some(normalize_usage_receipt(latest)),
        (Some(prior), Some(latest)) => {
            let latest = normalize_usage_receipt(latest);
            let sum_opt_u64 = |a: Option<u64>, b: Option<u64>| match (a, b) {
                (Some(lhs), Some(rhs)) => Some(lhs.saturating_add(rhs)),
                (lhs, rhs) => lhs.or(rhs),
            };
            let cost_usd = match (prior.cost_usd, latest.cost_usd) {
                (Some(lhs), Some(rhs)) => Some(lhs + rhs),
                (lhs, rhs) => lhs.or(rhs),
            };
            let cost_status = if latest.cost_usd.is_some() || prior.cost_usd.is_none() {
                latest.cost_status
            } else {
                prior.cost_status.clone()
            };
            Some(normalize_usage_receipt(UsageReceipt {
                input_tokens: sum_opt_u64(prior.input_tokens, latest.input_tokens),
                output_tokens: sum_opt_u64(prior.output_tokens, latest.output_tokens),
                total_tokens: sum_opt_u64(prior.total_tokens, latest.total_tokens),
                tool_calls: prior.tool_calls.saturating_add(latest.tool_calls),
                duration_ms: prior.duration_ms.saturating_add(latest.duration_ms),
                provider: latest.provider.or_else(|| prior.provider.clone()),
                model: latest.model.or_else(|| prior.model.clone()),
                cost_usd,
                cost_status,
                cached_tokens: sum_opt_u64(prior.cached_tokens, latest.cached_tokens),
            }))
        }
    }
}

fn receipt_sql_values(receipt: Option<&UsageReceipt>) -> ReceiptSqlValues {
    let Some(receipt) = receipt else {
        return ReceiptSqlValues::default();
    };
    ReceiptSqlValues {
        input_tokens: sqlite_u64(receipt.input_tokens),
        output_tokens: sqlite_u64(receipt.output_tokens),
        total_tokens: sqlite_u64(receipt.total_tokens),
        tool_calls: sqlite_u32(Some(receipt.tool_calls)),
        duration_ms: sqlite_u64(Some(receipt.duration_ms)),
        provider: receipt.provider.clone(),
        model: receipt.model.clone(),
        cost_usd: receipt.cost_usd,
        cost_status: Some(receipt.cost_status.clone()),
    }
}

fn ensure_usage_receipt_columns(conn: &Connection) -> Result<(), rusqlite::Error> {
    let mut statement = conn.prepare("PRAGMA table_info(hubbot_jobs)")?;
    let existing = statement
        .query_map([], |row| row.get::<_, String>(1))?
        .collect::<Result<HashSet<_>, _>>()?;
    const COLUMNS: [(&str, &str); 10] = [
        ("input_tokens", "input_tokens INTEGER"),
        ("output_tokens", "output_tokens INTEGER"),
        ("total_tokens", "total_tokens INTEGER"),
        ("tool_calls", "tool_calls INTEGER"),
        ("duration_ms", "duration_ms INTEGER"),
        ("provider", "provider TEXT"),
        ("model", "model TEXT"),
        ("cost_usd", "cost_usd REAL"),
        ("cost_status", "cost_status TEXT"),
        // Full TurnTrace timeline. Cached tokens, llm_calls, and error_count
        // live here rather than as extra usage-receipt columns so
        // `all_usage_columns_null` keeps its exact nine-column contract.
        ("trace_json", "trace_json TEXT"),
    ];
    for (name, definition) in COLUMNS {
        if !existing.contains(name) {
            conn.execute_batch(&format!("ALTER TABLE hubbot_jobs ADD COLUMN {definition}"))?;
        }
    }
    Ok(())
}

fn ensure_compaction_columns(conn: &Connection) -> Result<(), rusqlite::Error> {
    let mut statement = conn.prepare("PRAGMA table_info(hubbot_compactions)")?;
    let existing = statement
        .query_map([], |row| row.get::<_, String>(1))?
        .collect::<Result<HashSet<_>, _>>()?;
    if !existing.contains("dropped_messages") {
        conn.execute_batch(
            "ALTER TABLE hubbot_compactions ADD COLUMN dropped_messages INTEGER NOT NULL DEFAULT 0",
        )?;
    }
    Ok(())
}

fn ensure_lease_columns(conn: &Connection) -> Result<(), rusqlite::Error> {
    let mut statement = conn.prepare("PRAGMA table_info(hubbot_jobs)")?;
    let existing = statement
        .query_map([], |row| row.get::<_, String>(1))?
        .collect::<Result<HashSet<_>, _>>()?;
    const COLUMNS: [(&str, &str); 7] = [
        ("lease_owner", "lease_owner TEXT"),
        ("lease_expires_at_ms", "lease_expires_at_ms INTEGER"),
        ("heartbeat_at_ms", "heartbeat_at_ms INTEGER"),
        (
            "recovery_attempts",
            "recovery_attempts INTEGER NOT NULL DEFAULT 0",
        ),
        (
            "recovery_alert_pending",
            "recovery_alert_pending INTEGER NOT NULL DEFAULT 0",
        ),
        ("resume_flags", "resume_flags INTEGER NOT NULL DEFAULT 0"),
        ("request_anchor", "request_anchor TEXT"),
    ];
    for (name, definition) in COLUMNS {
        if !existing.contains(name) {
            conn.execute_batch(&format!("ALTER TABLE hubbot_jobs ADD COLUMN {definition}"))?;
        }
    }
    Ok(())
}

/// Install the durable pending-report inbox and the crash-safe resume intent
/// column on `hubbot_jobs`.
///
/// Legacy compatibility is conservative: existing
/// `hubbot_report_reconciliations` rows have no inbox counterpart and are
/// therefore treated as already `applied` — they are never re-drained, and a
/// redelivery of their report ids keeps hitting the reconciliation dedupe.
/// Clear pending-inbox drain claims left behind by a previous process.
///
/// Claims belong to one engine instance; on a fresh pool open the previous
/// holder is gone and its `'pending'` claims would otherwise block the
/// startup drain for a full lease. The retry budget charged by the dead
/// process stays counted (the claim was consumed). `'queued'` rows are
/// untouched: their target job is recovered by [`WorkSessionPool::new`]'s
/// interrupted-job sweep.
fn release_stale_pending_report_claims(conn: &Connection) -> Result<usize, rusqlite::Error> {
    conn.execute(
        "UPDATE hubbot_pending_report_inbox
         SET claim_token = NULL, claim_lease_until_ms = NULL
         WHERE status = 'pending' AND claim_token IS NOT NULL",
        [],
    )
}

fn ensure_pending_report_inbox_schema(conn: &Connection) -> Result<(), rusqlite::Error> {
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS hubbot_pending_report_inbox (
            report_key TEXT PRIMARY KEY,
            bot_id TEXT NOT NULL,
            bot_name TEXT NOT NULL,
            room_id TEXT,
            origin_room_id TEXT,
            origin_room_resolved INTEGER NOT NULL DEFAULT 0,
            origin_outreach_id INTEGER,
            goal_scope_key TEXT,
            goal_instance_id TEXT,
            target_job_id INTEGER,
            report_message_id INTEGER NOT NULL,
            text TEXT NOT NULL,
            attachments_json TEXT NOT NULL DEFAULT '[]',
            file_report_ids_json TEXT NOT NULL DEFAULT '[]',
            followup_prompt TEXT,
            report_context_json TEXT,
            status TEXT NOT NULL CHECK (status IN ('pending', 'queued', 'applied', 'unapplied')),
            created_at_ms INTEGER NOT NULL,
            updated_at_ms INTEGER NOT NULL,
            applied_at_ms INTEGER,
            unapplied_reason TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_hubbot_pending_report_inbox_status
            ON hubbot_pending_report_inbox(status, created_at_ms);
        CREATE INDEX IF NOT EXISTS idx_hubbot_pending_report_inbox_target
            ON hubbot_pending_report_inbox(target_job_id);",
    )?;
    // `unapplied` is a new status (PR #505 strict applied semantics): a job
    // that ended without executing its report turn marks the row
    // `unapplied` instead of silently `applied`. Fresh databases get the
    // four-value CHECK above; existing tables get the new nullable reason
    // column via ALTER (SQLite cannot rewrite a table's CHECK without a
    // full rebuild, and every writer of the column is this module, so the
    // stale CHECK on upgraded tables is acceptable).
    //
    // G1-B additive claim columns (idempotent ALTERs on existing databases):
    // `claim_token` + `claim_lease_until_ms` implement the bounded-lease CAS
    // drain claim, `drain_attempts` the retry budget, and `last_error` the
    // last release reason.
    let mut statement = conn.prepare("PRAGMA table_info(hubbot_pending_report_inbox)")?;
    let inbox_columns = statement
        .query_map([], |row| row.get::<_, String>(1))?
        .collect::<Result<HashSet<_>, _>>()?;
    drop(statement);
    for (name, definition) in [
        (
            "unapplied_reason",
            "ALTER TABLE hubbot_pending_report_inbox ADD COLUMN unapplied_reason TEXT",
        ),
        (
            "claim_token",
            "ALTER TABLE hubbot_pending_report_inbox ADD COLUMN claim_token TEXT",
        ),
        (
            "claim_lease_until_ms",
            "ALTER TABLE hubbot_pending_report_inbox ADD COLUMN claim_lease_until_ms INTEGER",
        ),
        (
            "drain_attempts",
            "ALTER TABLE hubbot_pending_report_inbox ADD COLUMN drain_attempts INTEGER NOT NULL DEFAULT 0",
        ),
        (
            "last_error",
            "ALTER TABLE hubbot_pending_report_inbox ADD COLUMN last_error TEXT",
        ),
    ] {
        if !inbox_columns.contains(name) {
            conn.execute_batch(definition)?;
        }
    }
    let mut statement = conn.prepare("PRAGMA table_info(hubbot_jobs)")?;
    let existing = statement
        .query_map([], |row| row.get::<_, String>(1))?
        .collect::<Result<HashSet<_>, _>>()?;
    if !existing.contains("pending_resume_json") {
        conn.execute_batch("ALTER TABLE hubbot_jobs ADD COLUMN pending_resume_json TEXT")?;
    }
    Ok(())
}

/// What a card's press led to. A run that a restart cut short is not running
/// any more, and whether it finished is not known.
fn ensure_confirm_card_columns(conn: &Connection) -> Result<(), rusqlite::Error> {
    let mut statement = conn.prepare("PRAGMA table_info(hubbot_confirm_cards)")?;
    let existing = statement
        .query_map([], |row| row.get::<_, String>(1))?
        .collect::<Result<HashSet<_>, _>>()?;
    for (name, definition) in [
        ("answered_at_ms", "answered_at_ms INTEGER"),
        ("outcome", "outcome TEXT"),
        ("told", "told TEXT"),
    ] {
        if !existing.contains(name) {
            conn.execute_batch(&format!(
                "ALTER TABLE hubbot_confirm_cards ADD COLUMN {definition}"
            ))?;
        }
    }
    conn.execute(
        "UPDATE hubbot_confirm_cards SET outcome = 'unknown' WHERE outcome = 'running'",
        [],
    )?;
    Ok(())
}

/// Outcome of one expired-lease recovery sweep over running jobs.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct LeaseRecoveryOutcome {
    /// Jobs safely re-queued for another execution attempt.
    pub requeued_job_ids: Vec<i64>,
    /// Jobs marked failed because they exceeded the recovery budget or
    /// their kind must never be re-queued.
    pub failed_job_ids: Vec<i64>,
}

/// Acquire a running-job lease for `owner` until `now_ms + ttl_ms`.
///
/// Succeeds only while the row is `running` and its lease is free, already
/// owned by `owner`, or expired; a live lease held by another owner is
/// never stolen. Returns whether the lease is now held by `owner`.
pub fn acquire_job_lease(
    conn: &Connection,
    job_id: i64,
    owner: &str,
    ttl_ms: i64,
    now_ms: i64,
) -> Result<bool, JobsError> {
    let updated = conn.execute(
        "UPDATE hubbot_jobs
         SET lease_owner = ?2, lease_expires_at_ms = ?3 + ?4
         WHERE id = ?1 AND status = 'running'
           AND (lease_owner IS NULL
                OR lease_owner = ?2
                OR lease_expires_at_ms IS NULL
                OR lease_expires_at_ms <= ?3)",
        params![job_id, owner, now_ms, ttl_ms],
    )?;
    Ok(updated > 0)
}

/// Refresh the heartbeat and lease expiry of one running job for `owner`.
///
/// Succeeds only while the row is still `running` and still leased to
/// `owner`; terminal rows and foreign leases are left untouched. Returns
/// whether the refresh applied.
pub fn touch_job_heartbeat(
    conn: &Connection,
    job_id: i64,
    owner: &str,
    ttl_ms: i64,
    now_ms: i64,
) -> Result<bool, JobsError> {
    let updated = conn.execute(
        "UPDATE hubbot_jobs
         SET lease_expires_at_ms = ?3 + ?4, heartbeat_at_ms = ?3
         WHERE id = ?1 AND status = 'running' AND lease_owner = ?2",
        params![job_id, owner, now_ms, ttl_ms],
    )?;
    Ok(updated > 0)
}

/// Recover running jobs whose lease already expired at `now_ms`.
///
/// Re-queue-eligible kinds (`background`, `routine`) under the recovery
/// attempt budget go back to `queued` with their lease cleared and one
/// attempt consumed. Everything else still running on an expired lease
/// (detached turns, budget-exhausted jobs) is marked `failed` with a
/// structured interrupted error. Rows without any lease (legacy rows
/// written before leasing existed) are left untouched here; startup
/// recovery keeps its existing contract of failing those at pool open.
pub fn recover_expired_running_jobs(
    conn: &Connection,
    now_ms: i64,
    max_recovery_attempts: i64,
) -> Result<LeaseRecoveryOutcome, JobsError> {
    let mut outcome = LeaseRecoveryOutcome::default();

    let expired_rows: Vec<(i64, String, i64, i64)> = {
        let mut statement = conn.prepare(
            "SELECT id, kind, recovery_attempts, resume_flags FROM hubbot_jobs
             WHERE status = 'running'
               AND lease_expires_at_ms IS NOT NULL AND lease_expires_at_ms <= ?1
             ORDER BY id ASC",
        )?;
        let rows = statement.query_map(params![now_ms], |row| {
            Ok((
                row.get::<_, i64>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, i64>(2)?,
                row.get::<_, i64>(3)?,
            ))
        })?;
        rows.collect::<Result<Vec<_>, _>>()?
    };
    let finished_at = format_time(parse_time_millis(now_ms));
    for (id, kind, attempts, resume_flags) in expired_rows {
        let resumable = is_job_resumable_on_restart(conn, id, &kind, resume_flags)?;
        let effective_max =
            effective_recovery_budget(conn, id, resume_flags, max_recovery_attempts)?;
        if resumable && attempts < effective_max {
            let updated = conn.execute(
                "UPDATE hubbot_jobs
                 SET status = 'queued', recovery_attempts = recovery_attempts + 1,
                     resume_flags = resume_flags | ?4 | ?5,
                     lease_owner = NULL, lease_expires_at_ms = NULL, heartbeat_at_ms = NULL,
                     error = NULL
                 WHERE id = ?1 AND status = 'running'
                   AND recovery_attempts < ?2
                   AND lease_expires_at_ms IS NOT NULL AND lease_expires_at_ms <= ?3",
                params![
                    id,
                    effective_max,
                    now_ms,
                    RESUME_FLAG_PENDING,
                    RESUME_FLAG_ATTEMPT_COUNTED,
                ],
            )?;
            if updated > 0 {
                outcome.requeued_job_ids.push(id);
            }
        } else {
            let error = if resumable {
                LEASE_EXPIRED_BUDGET_EXHAUSTED_ERROR
            } else {
                LEASE_EXPIRED_NON_REQUEUEABLE_ERROR
            };
            let updated = conn.execute(
                "UPDATE hubbot_jobs
                 SET status = 'failed',
                     error = ?2,
                     finished_at = ?3,
                     recovery_alert_pending = CASE WHEN ?5 THEN 1 ELSE recovery_alert_pending END,
                     lease_owner = NULL, lease_expires_at_ms = NULL,
                     heartbeat_at_ms = NULL
                 WHERE id = ?1 AND status = 'running'
                   AND lease_expires_at_ms IS NOT NULL AND lease_expires_at_ms <= ?4",
                params![id, error, finished_at, now_ms, resumable],
            )?;
            if updated > 0 {
                outcome.failed_job_ids.push(id);
            }
        }
    }
    Ok(outcome)
}

/// Whether a job belongs to a multi-step goal (either already resumed out of
/// `waiting` or carrying an unfinished linked working plan).
fn is_multi_step_job(conn: &Connection, id: i64, resume_flags: i64) -> Result<bool, JobsError> {
    if resume_flags & RESUME_FLAG_RESUMED_FROM_WAITING != 0 {
        return Ok(true);
    }
    let Some(record) = query_optional_record(conn, id)? else {
        return Ok(false);
    };
    Ok(linked_working_plan_for_job(conn, &record)?.is_some_and(|plan| plan.has_unfinished_steps()))
}

/// Multi-step goals get `MAX_MULTI_STEP_RECOVERY_ATTEMPTS` so an earlier
/// transient failure on step N never starves a subsequent process restart on
/// step N+1, while single-step background/routine jobs keep `base_limit`.
fn effective_recovery_budget(
    conn: &Connection,
    id: i64,
    resume_flags: i64,
    base_limit: i64,
) -> Result<i64, JobsError> {
    if is_multi_step_job(conn, id, resume_flags)? {
        Ok(base_limit.max(MAX_MULTI_STEP_RECOVERY_ATTEMPTS))
    } else {
        Ok(base_limit)
    }
}

/// Whether an interrupted `running`/`queued` job is safe to recover across a
/// process restart or expired lease. `background` and `routine` jobs are
/// always eligible; `detached_turn` rows are eligible ONLY when they were
/// resumed out of `waiting` (`RESUME_FLAG_RESUMED_FROM_WAITING`) or still
/// hold an unfinished linked working plan. Plain one-shot detached turns stay
/// non-requeueable because their live effects may already have been delivered.
fn is_job_resumable_on_restart(
    conn: &Connection,
    id: i64,
    kind: &str,
    resume_flags: i64,
) -> Result<bool, JobsError> {
    if kind != HubBotJobKind::DetachedTurn.as_str() {
        return Ok(true);
    }
    is_multi_step_job(conn, id, resume_flags)
}

fn contains_status_code(text: &str, code: &str) -> bool {
    let bytes = text.as_bytes();
    let needle = code.as_bytes();
    if needle.is_empty() || bytes.len() < needle.len() {
        return false;
    }
    let mut start = 0;
    while let Some(pos) = text[start..].find(code) {
        let idx = start + pos;
        let before_ok = idx == 0 || !bytes[idx - 1].is_ascii_digit();
        let after = idx + needle.len();
        let after_ok = after == bytes.len() || !bytes[after].is_ascii_digit();
        if before_ok && after_ok {
            return true;
        }
        start = idx + 1;
    }
    false
}

/// Conservative classifier for job execution errors that are safe to park in
/// `waiting` (bounded by `DEFAULT_MAX_RECOVERY_ATTEMPTS`) when a multi-step
/// working plan still has unfinished steps.
///
/// Cancellation, hard auth/config rejections, and 4xx client errors are never
/// transient and always fail terminally.
pub(crate) fn is_transient_job_error(error: &str) -> bool {
    let trimmed = error.trim();
    if trimmed.is_empty() {
        return false;
    }
    let lower = trimmed.to_ascii_lowercase();

    const NON_TRANSIENT_MARKERS: [&str; 17] = [
        "cancelled",
        "canceled",
        "취소",
        "unsupported hubbot llm provider",
        "invalid hubbot llm configuration",
        "llm config unavailable",
        "at least one chat message is required",
        "unauthorized",
        "forbidden",
        "invalid_api_key",
        "invalid api key",
        "authentication failed",
        "bad request",
        "unprocessable",
        "model not found",
        "permission denied",
        "access denied",
    ];
    if NON_TRANSIENT_MARKERS
        .iter()
        .any(|marker| lower.contains(marker))
        || ["400", "401", "403", "404", "422"]
            .iter()
            .any(|code| contains_status_code(&lower, code))
    {
        return false;
    }

    const TRANSIENT_MARKERS: [&str; 24] = [
        "rate limit",
        "rate_limit",
        "too many requests",
        "overloaded",
        "overload",
        "service unavailable",
        "temporarily unavailable",
        "bad gateway",
        "gateway timeout",
        "internal server error",
        "timed out",
        "timeout",
        "deadline elapsed",
        "connection refused",
        "connection reset",
        "connection closed",
        "connection error",
        "reset by peer",
        "broken pipe",
        "unexpected eof",
        "dns error",
        "failed to connect",
        "connect error",
        "broker request failed",
    ];
    TRANSIENT_MARKERS
        .iter()
        .any(|marker| lower.contains(marker))
        || ["408", "429", "500", "502", "503", "504", "529"]
            .iter()
            .any(|code| contains_status_code(&lower, code))
}

fn transient_waiting_progress_detail(plan: &WorkingPlan, error: &str) -> String {
    let next = plan
        .waiting_progress_detail()
        .unwrap_or_else(|| "남은 단계 진행 대기".to_owned());
    clip(
        &format!(
            "일시적 오류로 대기 전환 (재시도 가능) · {next} · 사유: {}",
            error.trim()
        ),
        160,
    )
}

/// Whether the row is still actively running. Waiting, queued, terminal, or
/// missing rows stop the lease heartbeat loop immediately.
fn job_status_is_running(conn: &Connection, job_id: i64) -> bool {
    conn.query_row(
        "SELECT status FROM hubbot_jobs WHERE id = ?",
        params![job_id],
        |row| row.get::<_, String>(0),
    )
    .map(|status| status == "running")
    .unwrap_or(false)
}

fn linked_working_plan_for_job(
    conn: &Connection,
    job: &HubBotJobRecord,
) -> Result<Option<WorkingPlan>, JobsError> {
    if job.kind == HubBotJobKind::Routine {
        return Ok(None);
    }
    let card_plan: Option<WorkingPlan> = conn
        .query_row(
            "SELECT plan_json FROM hubbot_job_progress WHERE job_id = ?",
            params![job.id],
            |row| row.get::<_, Option<String>>(0),
        )
        .optional()?
        .flatten()
        .and_then(|raw| serde_json::from_str::<WorkingPlan>(&raw).ok());
    if let Some(card_plan) = card_plan {
        let live = query_working_plan(conn, &card_plan.scope_key)?;
        return match live {
            Some(live_plan) if live_plan.instance_id == card_plan.instance_id => {
                if live_plan.revision != card_plan.revision
                    && let Ok(json) = serde_json::to_string(&live_plan)
                {
                    let _ = conn.execute(
                        "UPDATE hubbot_job_progress SET plan_json = ? WHERE job_id = ?",
                        params![json, job.id],
                    );
                }
                Ok(Some(live_plan))
            }
            _ => Ok(None),
        };
    }
    if matches!(
        job.kind,
        HubBotJobKind::Background | HubBotJobKind::DetachedTurn
    ) {
        return query_working_plan(conn, &format!("job:{}", job.id));
    }
    Ok(None)
}

fn find_waiting_job_for_plan_conn(
    conn: &Connection,
    scope_key: &str,
    instance_id: Option<&str>,
) -> Result<Option<HubBotJobRecord>, JobsError> {
    let waiting = query_records(conn, Some(HubBotJobStatus::Waiting), 100)?;
    for job in waiting {
        if let Some(plan) = linked_working_plan_for_job(conn, &job)?
            && plan.scope_key == scope_key
            && instance_id.is_none_or(|expected| plan.instance_id == expected)
        {
            return Ok(Some(job));
        }
    }
    if let Some(job_id) = scope_key
        .strip_prefix("job:")
        .and_then(|raw| raw.parse::<i64>().ok())
        && let Some(job) = query_optional_record(conn, job_id)?
        && job.status == HubBotJobStatus::Waiting
    {
        return Ok(Some(job));
    }
    Ok(None)
}

fn find_open_job_for_plan_conn(
    conn: &Connection,
    scope_key: &str,
    instance_id: Option<&str>,
) -> Result<Option<HubBotJobRecord>, JobsError> {
    if let Some(waiting) = find_waiting_job_for_plan_conn(conn, scope_key, instance_id)? {
        return Ok(Some(waiting));
    }
    for status in [HubBotJobStatus::Running, HubBotJobStatus::Queued] {
        let jobs = query_records(conn, Some(status), 100)?;
        for job in jobs {
            if let Some(plan) = linked_working_plan_for_job(conn, &job)?
                && plan.scope_key == scope_key
                && instance_id.is_none_or(|expected| plan.instance_id == expected)
            {
                return Ok(Some(job));
            }
        }
    }
    if let Some(job_id) = scope_key
        .strip_prefix("job:")
        .and_then(|raw| raw.parse::<i64>().ok())
        && let Some(job) = query_optional_record(conn, job_id)?
        && matches!(
            job.status,
            HubBotJobStatus::Waiting | HubBotJobStatus::Running | HubBotJobStatus::Queued
        )
    {
        return Ok(Some(job));
    }
    Ok(None)
}

fn find_waiting_job_for_room_conn(
    conn: &Connection,
    room_id: &str,
) -> Result<Option<HubBotJobRecord>, JobsError> {
    let room_id = room_id.trim();
    if room_id.is_empty() {
        return Ok(None);
    }
    if let Ok(scope_key) = validate_scope_key(room_id)
        && let Some(plan) = query_working_plan(conn, &scope_key)?
        && plan.has_unfinished_steps()
        && let Some(job) =
            find_waiting_job_for_plan_conn(conn, &scope_key, Some(plan.instance_id.as_str()))?
    {
        return Ok(Some(job));
    }
    let waiting = query_records(conn, Some(HubBotJobStatus::Waiting), 100)?;
    for job in waiting {
        if job.source_room_id.as_deref().map(str::trim) == Some(room_id)
            && linked_working_plan_for_job(conn, &job)?
                .is_some_and(|plan| plan.has_unfinished_steps())
        {
            return Ok(Some(job));
        }
    }
    Ok(None)
}

fn sync_waiting_jobs_for_plan_tx(
    conn: &Connection,
    scope_key: &str,
    match_instance_id: Option<&str>,
    new_plan: Option<&WorkingPlan>,
    finished_at_rfc3339: &str,
) -> Result<Vec<i64>, JobsError> {
    let mut matched_ids = Vec::new();
    {
        let mut statement = conn.prepare(
            "SELECT j.id, p.plan_json
             FROM hubbot_jobs j
             LEFT JOIN hubbot_job_progress p ON p.job_id = j.id
             WHERE j.status = 'waiting'
             ORDER BY j.id DESC",
        )?;
        let rows = statement.query_map([], |row| {
            Ok((row.get::<_, i64>(0)?, row.get::<_, Option<String>>(1)?))
        })?;
        for row in rows {
            let (job_id, plan_json) = row?;
            let matches_job_scope = scope_key == format!("job:{job_id}");
            let matches_progress = plan_json
                .as_deref()
                .and_then(|raw| serde_json::from_str::<WorkingPlan>(raw).ok())
                .is_some_and(|stored| {
                    stored.scope_key == scope_key
                        && match_instance_id.is_none_or(|expected| stored.instance_id == expected)
                });
            if matches_job_scope || matches_progress {
                matched_ids.push(job_id);
            }
        }
    }
    let new_plan_json = new_plan.map(serde_json::to_string).transpose()?;
    let mut completed_ids = Vec::new();
    for job_id in matched_ids {
        if let Some(ref json) = new_plan_json {
            conn.execute(
                "UPDATE hubbot_job_progress SET plan_json = ? WHERE job_id = ?",
                params![json, job_id],
            )?;
        }
        match new_plan {
            Some(plan) if plan.has_unfinished_steps() => {
                conn.execute(
                    "UPDATE hubbot_jobs SET progress_detail = ? WHERE id = ? AND status = 'waiting'",
                    params![plan.waiting_progress_detail(), job_id],
                )?;
            }
            _ => {
                let updated = conn.execute(
                    "UPDATE hubbot_jobs
                     SET status = 'completed', progress_detail = NULL, error = NULL, finished_at = ?
                     WHERE id = ? AND status = 'waiting'",
                    params![finished_at_rfc3339, job_id],
                )?;
                if updated > 0 {
                    completed_ids.push(job_id);
                }
            }
        }
    }
    Ok(completed_ids)
}

/// Idempotently migrate legacy `hubbot_jobs` tables whose SQLite `CHECK`
/// constraint predates the `'waiting'` status. Runs inside a single atomic
/// transaction preserving every column, row, index, and `sqlite_sequence`
/// high-water mark with zero data loss.
fn ensure_waiting_status_constraint(conn: &Connection) -> Result<(), rusqlite::Error> {
    let ddl: Option<String> = conn
        .query_row(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'hubbot_jobs'",
            [],
            |row| row.get(0),
        )
        .optional()?;
    let Some(ddl) = ddl else {
        return Ok(());
    };
    if ddl.contains("'waiting'") {
        return Ok(());
    }
    let existing_cols: Vec<String> = {
        let mut statement = conn.prepare("PRAGMA table_info(hubbot_jobs)")?;
        let rows = statement.query_map([], |row| row.get::<_, String>(1))?;
        rows.collect::<Result<Vec<_>, _>>()?
    };

    const CANONICAL_COLS: &[&str] = &[
        "id",
        "batch_id",
        "title",
        "prompt",
        "kind",
        "source_room_id",
        "requested_by",
        "allow_safe_outreach",
        "status",
        "progress_detail",
        "steering_notes_json",
        "result_summary",
        "error",
        "reply_message_id",
        "created_at",
        "started_at",
        "finished_at",
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "tool_calls",
        "duration_ms",
        "provider",
        "model",
        "cost_usd",
        "cost_status",
        "trace_json",
        "lease_owner",
        "lease_expires_at_ms",
        "heartbeat_at_ms",
        "recovery_attempts",
        "recovery_alert_pending",
        "resume_flags",
        "request_anchor",
        "pending_resume_json",
    ];
    let copy_cols: Vec<&str> = CANONICAL_COLS
        .iter()
        .copied()
        .filter(|col| existing_cols.iter().any(|existing| existing == col))
        .collect();
    let col_list = copy_cols.join(", ");

    let tx = conn.unchecked_transaction()?;
    let old_seq: Option<i64> = tx
        .query_row(
            "SELECT seq FROM sqlite_sequence WHERE name = 'hubbot_jobs'",
            [],
            |row| row.get(0),
        )
        .optional()
        .unwrap_or(None);

    tx.execute_batch(
        "DROP TABLE IF EXISTS hubbot_jobs_waiting_mig;
        CREATE TABLE hubbot_jobs_waiting_mig (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id TEXT,
            title TEXT NOT NULL,
            prompt TEXT NOT NULL,
            kind TEXT NOT NULL CHECK(kind IN ('background','detached_turn','routine')),
            source_room_id TEXT,
            requested_by TEXT,
            allow_safe_outreach INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL CHECK(status IN ('queued','running','waiting','completed','failed','cancelled')),
            progress_detail TEXT,
            steering_notes_json TEXT NOT NULL DEFAULT '[]',
            result_summary TEXT,
            error TEXT,
            reply_message_id INTEGER,
            created_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT,
            input_tokens INTEGER,
            output_tokens INTEGER,
            total_tokens INTEGER,
            tool_calls INTEGER,
            duration_ms INTEGER,
            provider TEXT,
            model TEXT,
            cost_usd REAL,
            cost_status TEXT,
            trace_json TEXT,
            lease_owner TEXT,
            lease_expires_at_ms INTEGER,
            heartbeat_at_ms INTEGER,
            recovery_attempts INTEGER NOT NULL DEFAULT 0,
            recovery_alert_pending INTEGER NOT NULL DEFAULT 0,
            resume_flags INTEGER NOT NULL DEFAULT 0,
            request_anchor TEXT,
            pending_resume_json TEXT
        );",
    )?;
    tx.execute_batch(&format!(
        "INSERT INTO hubbot_jobs_waiting_mig ({col_list}) SELECT {col_list} FROM hubbot_jobs;
        DROP TABLE hubbot_jobs;
        ALTER TABLE hubbot_jobs_waiting_mig RENAME TO hubbot_jobs;
        CREATE INDEX IF NOT EXISTS idx_hubbot_jobs_status_id ON hubbot_jobs(status, id);
        CREATE INDEX IF NOT EXISTS idx_hubbot_jobs_batch_id ON hubbot_jobs(batch_id, id);
        CREATE INDEX IF NOT EXISTS idx_hubbot_jobs_created_at ON hubbot_jobs(created_at);"
    ))?;
    if let Some(seq) = old_seq {
        let updated = tx
            .execute(
                "UPDATE sqlite_sequence SET seq = MAX(seq, ?1) WHERE name = 'hubbot_jobs'",
                params![seq],
            )
            .unwrap_or(0);
        if updated == 0 {
            let _ = tx.execute(
                "INSERT INTO sqlite_sequence (name, seq) VALUES ('hubbot_jobs', ?1)",
                params![seq],
            );
        }
    }
    tx.commit()?;
    Ok(())
}

fn initialize_schema(conn: &Connection) -> Result<(), rusqlite::Error> {
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS hubbot_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id TEXT,
            title TEXT NOT NULL,
            prompt TEXT NOT NULL,
            kind TEXT NOT NULL CHECK(kind IN ('background','detached_turn','routine')),
            source_room_id TEXT,
            requested_by TEXT,
            allow_safe_outreach INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL CHECK(status IN ('queued','running','waiting','completed','failed','cancelled')),
            progress_detail TEXT,
            steering_notes_json TEXT NOT NULL DEFAULT '[]',
            result_summary TEXT,
            error TEXT,
            reply_message_id INTEGER,
            created_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_hubbot_jobs_status_id ON hubbot_jobs(status, id);
        CREATE INDEX IF NOT EXISTS idx_hubbot_jobs_batch_id ON hubbot_jobs(batch_id, id);
        CREATE INDEX IF NOT EXISTS idx_hubbot_jobs_created_at ON hubbot_jobs(created_at);
        CREATE TABLE IF NOT EXISTS hubbot_chat_sessions (
            session_id TEXT PRIMARY KEY,
            room_id TEXT NOT NULL,
            turn_count INTEGER NOT NULL DEFAULT 0,
            last_user_preview TEXT NOT NULL DEFAULT '',
            last_reply_preview TEXT NOT NULL DEFAULT '',
            updated_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS hubbot_working_plans (
            scope_key TEXT PRIMARY KEY,
            instance_id TEXT NOT NULL,
            goal TEXT NOT NULL,
            phase TEXT NOT NULL CHECK(phase IN ('active','paused','blocked','complete')),
            blocked_reason TEXT,
            steps_json TEXT NOT NULL,
            facts_json TEXT NOT NULL,
            linked_mission_id INTEGER,
            revision INTEGER NOT NULL DEFAULT 1,
            updated_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_hubbot_working_plans_phase ON hubbot_working_plans(phase);
        CREATE TABLE IF NOT EXISTS hubbot_turn_digests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scope_key TEXT NOT NULL,
            turn_ts INTEGER NOT NULL,
            user_summary TEXT NOT NULL,
            tools_json TEXT NOT NULL,
            outcomes_json TEXT NOT NULL,
            created_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_hubbot_turn_digests_scope_id
            ON hubbot_turn_digests(scope_key, id DESC);
        CREATE TABLE IF NOT EXISTS hubbot_tool_spills (
            spill_id TEXT PRIMARY KEY,
            scope_key TEXT NOT NULL,
            tool_name TEXT NOT NULL,
            call_id TEXT NOT NULL,
            content TEXT NOT NULL,
            char_len INTEGER NOT NULL,
            created_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_hubbot_tool_spills_scope_created
            ON hubbot_tool_spills(scope_key, created_at DESC);
        CREATE TABLE IF NOT EXISTS hubbot_report_reconciliations (
            report_id INTEGER PRIMARY KEY,
            bot_id TEXT NOT NULL,
            scope_key TEXT NOT NULL,
            processed_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_hubbot_report_reconciliations_bot
            ON hubbot_report_reconciliations(bot_id, report_id);
        CREATE TABLE IF NOT EXISTS hubbot_report_watermarks (
            bot_id TEXT PRIMARY KEY,
            min_retained_report_id INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS hubbot_pending_outreach (
            outreach_key TEXT PRIMARY KEY,
            target_peer_id TEXT NOT NULL,
            target_label TEXT NOT NULL,
            scope_room_id TEXT NOT NULL,
            message_id INTEGER NOT NULL,
            summary TEXT NOT NULL,
            original_request TEXT NOT NULL,
            created_at_ms INTEGER NOT NULL,
            fire_at_ms INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_hubbot_pending_outreach_target
            ON hubbot_pending_outreach(target_peer_id);
        CREATE TABLE IF NOT EXISTS hubbot_confirm_cards (
            id TEXT PRIMARY KEY,
            sender_id TEXT NOT NULL,
            approval_id INTEGER,
            state TEXT NOT NULL,
            replaced_by TEXT,
            payload_json TEXT NOT NULL,
            created_at_ms INTEGER NOT NULL,
            answered_at_ms INTEGER,
            outcome TEXT,
            told TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_hubbot_confirm_cards_approval
            ON hubbot_confirm_cards(approval_id);
        CREATE TABLE IF NOT EXISTS hubbot_own_acts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            at_ms INTEGER NOT NULL,
            job_id INTEGER,
            tool TEXT NOT NULL,
            target_id TEXT NOT NULL,
            summary TEXT NOT NULL,
            ok INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_hubbot_own_acts_target
            ON hubbot_own_acts(target_id, at_ms);
        CREATE TABLE IF NOT EXISTS hubbot_offers (
            key TEXT PRIMARY KEY,
            at_ms INTEGER NOT NULL,
            count INTEGER NOT NULL,
            label TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS hubbot_compactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scope_key TEXT NOT NULL,
            job_id INTEGER,
            round_idx INTEGER NOT NULL,
            trigger TEXT NOT NULL,
            tokens_before INTEGER NOT NULL,
            tokens_after INTEGER NOT NULL,
            dropped_messages INTEGER NOT NULL,
            summary_preview TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_hubbot_compactions_scope_id
            ON hubbot_compactions(scope_key, id DESC);
        CREATE TABLE IF NOT EXISTS hubbot_handoffs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scope_key TEXT NOT NULL,
            job_id INTEGER,
            handoff_depth INTEGER NOT NULL,
            trigger TEXT NOT NULL,
            packet_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_hubbot_handoffs_scope_id
            ON hubbot_handoffs(scope_key, id DESC);
        CREATE TABLE IF NOT EXISTS hubbot_tool_journal (
            job_id INTEGER NOT NULL,
            seq INTEGER NOT NULL,
            tool_name TEXT NOT NULL,
            args_hash TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('started', 'succeeded', 'failed')),
            result_json TEXT,
            created_at_ms INTEGER NOT NULL,
            updated_at_ms INTEGER NOT NULL,
            PRIMARY KEY (job_id, tool_name, args_hash, seq)
        );",
    )?;
    ensure_usage_receipt_columns(conn)?;
    ensure_lease_columns(conn)?;
    ensure_waiting_status_constraint(conn)?;
    ensure_compaction_columns(conn)?;
    ensure_confirm_card_columns(conn)?;
    ensure_pending_report_inbox_schema(conn)?;
    initialize_progress_schema(conn)
}

fn validate_input(input: &HubBotJobInput) -> Result<(), JobsError> {
    if input.title.trim().is_empty() {
        return Err(JobsError::Validation("title must not be empty".to_owned()));
    }
    if input.prompt.trim().is_empty() {
        return Err(JobsError::Validation("prompt must not be empty".to_owned()));
    }
    Ok(())
}

fn insert_job_row(
    conn: &Connection,
    input: &HubBotJobInput,
    status: HubBotJobStatus,
    started: bool,
) -> Result<i64, JobsError> {
    let now = Utc::now();
    conn.execute(
        "INSERT INTO hubbot_jobs (
            batch_id, title, prompt, kind, source_room_id, requested_by,
            allow_safe_outreach, status, progress_detail, steering_notes_json,
            result_summary, error, reply_message_id, created_at, started_at, finished_at,
            resume_flags, request_anchor, pending_resume_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, '[]', NULL, NULL, NULL, ?, ?, NULL, ?, ?, ?)",
        params![
            input
                .batch_id
                .as_deref()
                .filter(|value| !value.trim().is_empty()),
            input.title.trim(),
            input.prompt,
            input.kind.as_str(),
            input
                .source_room_id
                .as_deref()
                .filter(|value| !value.trim().is_empty()),
            input
                .requested_by
                .as_deref()
                .filter(|value| !value.trim().is_empty()),
            input.allow_safe_outreach,
            status.as_str(),
            format_time(now),
            started.then(|| format_time(now)),
            if input.is_outreach_followup {
                RESUME_FLAG_OUTREACH_FOLLOWUP
            } else {
                0
            } | if input.is_bot_report_child || input.report_context.is_some() {
                RESUME_FLAG_BOT_REPORT
            } else {
                0
            },
            input
                .request_anchor
                .as_ref()
                .and_then(|anchor| serde_json::to_string(anchor).ok()),
            pending_resume_json_for_input(input),
        ],
    )?;
    Ok(conn.last_insert_rowid())
}

/// Durable crash-safe resume intent for a freshly inserted job: the
/// bot-report turn context and claimed inbox keys, so a crash between the
/// job insert and the in-memory executor start still restores the exact
/// digestion binding (never just the original prompt).
fn pending_resume_json_for_input(input: &HubBotJobInput) -> Option<String> {
    if input.report_context.is_none() && input.inbox_report_keys.is_empty() {
        return None;
    }
    let payload = PendingResumePayload {
        turn_prompt_override: None,
        report_context: input.report_context.clone(),
        is_outreach_followup: input.is_outreach_followup,
        is_bot_report_child: input.is_bot_report_child || input.report_context.is_some(),
        // The durable `request_anchor` column already carries the anchor for
        // freshly inserted rows; recovery falls back to it.
        request_anchor: None,
        plan_scope_override: None,
        inbox_report_keys: input.inbox_report_keys.clone(),
        inbox_claim_tokens: input.inbox_claim_tokens.clone(),
    };
    serde_json::to_string(&payload).ok()
}

/// What settlement means for the `queued` inbox rows attached to the settled
/// turn. Strict applied semantics (PR #505): only a turn that actually ran
/// to completion may mark its consumed rows `applied`.
#[derive(Clone, Debug, PartialEq, Eq)]
enum PendingReportSettlement {
    /// The turn ran to confirmed success — the rows were applied.
    Applied,
    /// The turn failed transiently and the job parks for retry — the rows go
    /// back to `pending` (still linked to their target job) so the retry or
    /// the next reopen's drain re-applies them exactly once. The report is
    /// never lost and never silently recorded as applied.
    RetryPending,
    /// The job ended without executing the report turn — the rows are marked
    /// explicitly `unapplied` (NEVER `applied`), preserving the reason for
    /// CEO inspection, and no fake processed marker is written.
    Unapplied(String),
}

/// Atomically settle the `queued` inbox rows attached to `job_id`, inside the
/// SAME SQLite transaction as the `hubbot_jobs` status transition so the two
/// can never disagree.
///
/// Takes the open transaction directly and must NEVER acquire `lock_db()`
/// itself: settlement already holds the database guard when it calls this,
/// and the guard is a non-reentrant mutex — a re-acquisition would
/// self-deadlock the whole pool (the PR #505 regression).
fn settle_pending_reports_tx(
    tx: &Connection,
    job_id: i64,
    settlement: PendingReportSettlement,
) -> Result<(), JobsError> {
    let now = Utc::now().timestamp_millis();
    match settlement {
        PendingReportSettlement::Applied => {
            tx.execute(
                "UPDATE hubbot_pending_report_inbox
                 SET status = 'applied', applied_at_ms = ?, updated_at_ms = ?,
                     unapplied_reason = NULL
                 WHERE target_job_id = ? AND status = 'queued'",
                params![now, now, job_id],
            )?;
        }
        PendingReportSettlement::RetryPending => {
            tx.execute(
                "UPDATE hubbot_pending_report_inbox
                 SET status = 'pending', applied_at_ms = NULL, updated_at_ms = ?
                 WHERE target_job_id = ? AND status = 'queued'",
                params![now, job_id],
            )?;
        }
        PendingReportSettlement::Unapplied(reason) => {
            tx.execute(
                "UPDATE hubbot_pending_report_inbox
                 SET status = 'unapplied', applied_at_ms = NULL,
                     unapplied_reason = ?, updated_at_ms = ?
                 WHERE target_job_id = ? AND status = 'queued'",
                params![reason, now, job_id],
            )?;
        }
    }
    Ok(())
}

/// Mark one stranded inbox row explicitly `unapplied` (NEVER `applied`),
/// preserving the reason for CEO inspection. Runs inside the reconciliation
/// transaction.
fn close_stranded_row_tx(
    tx: &Connection,
    report_key: &str,
    now: i64,
    reason: String,
) -> Result<usize, JobsError> {
    Ok(tx.execute(
        "UPDATE hubbot_pending_report_inbox
         SET status = 'unapplied', applied_at_ms = NULL,
             unapplied_reason = ?, updated_at_ms = ?
         WHERE report_key = ? AND status = 'queued'",
        params![reason, now, report_key],
    )?)
}

/// Mark the claimed inbox rows `queued` on `job_id` (atomically with the job
/// transition that consumes them) so settlement can later mark exactly these
/// rows `applied`, and a crash before execution still recovers them through
/// the job's `pending_resume_json`.
///
/// Exact binding (G1-B): when `attach.claim_tokens` carries a token for a
/// key, the update additionally requires `AND claim_token = ?` — so a stale
/// drainer whose claim expired and was re-claimed by a newer drainer can
/// NEVER overwrite the row. The lease deadline is cleared on the transition
/// to `queued` (the claim token itself is kept so the idempotent re-attach
/// on resume still binds).
///
/// Fail-closed (G1-B verdict): when an expected token no longer owns the
/// row (`rows_affected == 0` — the row is missing, settled, or re-claimed
/// under a newer token) this returns
/// [`JobsError::StaleInboxClaimToken`] instead of a warning, so the
/// enclosing enqueue/resume/steer transaction ROLLS BACK and can never
/// commit a job whose inbox rows belong to a newer claimant. Token-less
/// attaches (legacy resume payloads) keep the benign skip-and-warn path.
fn attach_pending_reports_tx(
    tx: &Connection,
    job_id: i64,
    attach: &PendingReportAttach,
) -> Result<(), JobsError> {
    if attach.report_keys.is_empty() {
        return Ok(());
    }
    let now = Utc::now().timestamp_millis();
    for key in &attach.report_keys {
        let updated = match attach.claim_tokens.get(key) {
            Some(token) => tx.execute(
                "UPDATE hubbot_pending_report_inbox
                 SET status = 'queued', target_job_id = ?1, followup_prompt = ?2,
                     report_context_json = ?3, updated_at_ms = ?4,
                     claim_lease_until_ms = NULL
                 WHERE report_key = ?5 AND status IN ('pending', 'queued')
                   AND claim_token = ?6",
                params![
                    job_id,
                    attach.followup_prompt,
                    attach.report_context_json,
                    now,
                    key,
                    token
                ],
            )?,
            None => tx.execute(
                "UPDATE hubbot_pending_report_inbox
                 SET status = 'queued', target_job_id = ?1, followup_prompt = ?2,
                     report_context_json = ?3, updated_at_ms = ?4,
                     claim_lease_until_ms = NULL
                 WHERE report_key = ?5 AND status IN ('pending', 'queued')",
                params![
                    job_id,
                    attach.followup_prompt,
                    attach.report_context_json,
                    now,
                    key
                ],
            )?,
        };
        if updated == 0 {
            if let Some(token) = attach.claim_tokens.get(key) {
                // Fail closed: the whole enclosing transaction rolls back, so
                // a stale drainer can never commit a job (enqueue/resume/
                // steer) whose inbox rows belong to a newer claimant.
                return Err(JobsError::StaleInboxClaimToken(format!(
                    "report {key} is no longer owned by claim token {token}"
                )));
            }
            tracing::warn!(
                job_id,
                report_key = %key,
                "pending report inbox attach skipped: row missing or settled"
            );
        }
    }
    Ok(())
}

fn query_optional_record(conn: &Connection, id: i64) -> Result<Option<HubBotJobRecord>, JobsError> {
    let mut statement = conn.prepare(&format!("{JOB_SELECT} WHERE id = ?"))?;
    let mut rows = statement.query(params![id])?;
    if let Some(row) = rows.next()? {
        Ok(Some(record_from_row(row)?))
    } else {
        Ok(None)
    }
}

/// Newest jobs that get a card in chat, plus older ones that still run or wait.
pub(crate) fn query_card_jobs(
    conn: &Connection,
    limit: usize,
) -> Result<Vec<HubBotJobRecord>, JobsError> {
    let mut statement = conn.prepare(&format!(
        "{JOB_SELECT} WHERE id IN (
            SELECT job_id FROM hubbot_job_progress ORDER BY job_id DESC LIMIT ?
        ) OR (status IN ('queued', 'running', 'waiting') AND id IN (
            SELECT job_id FROM hubbot_job_progress
        )) ORDER BY id DESC"
    ))?;
    let limit = i64::try_from(limit).unwrap_or(i64::MAX);
    let rows = statement.query_map(params![limit], record_from_row)?;
    rows.collect::<Result<_, _>>().map_err(Into::into)
}

fn query_batch_records(
    conn: &Connection,
    batch_id: &str,
) -> Result<Vec<HubBotJobRecord>, JobsError> {
    let mut statement =
        conn.prepare(&format!("{JOB_SELECT} WHERE batch_id = ? ORDER BY id ASC"))?;
    let rows = statement.query_map(params![batch_id], record_from_row)?;
    rows.collect::<Result<Vec<_>, _>>().map_err(Into::into)
}

fn query_records(
    conn: &Connection,
    status: Option<HubBotJobStatus>,
    limit: usize,
) -> Result<Vec<HubBotJobRecord>, JobsError> {
    let limit = i64::try_from(limit.clamp(1, 1000)).unwrap_or(1000);
    if let Some(status) = status {
        let mut statement = conn.prepare(&format!(
            "{JOB_SELECT} WHERE status = ? ORDER BY id DESC LIMIT ?"
        ))?;
        let rows = statement.query_map(params![status.as_str(), limit], record_from_row)?;
        rows.collect::<Result<Vec<_>, _>>().map_err(Into::into)
    } else {
        let mut statement = conn.prepare(&format!("{JOB_SELECT} ORDER BY id DESC LIMIT ?"))?;
        let rows = statement.query_map(params![limit], record_from_row)?;
        rows.collect::<Result<Vec<_>, _>>().map_err(Into::into)
    }
}

const JOB_SELECT: &str = "SELECT id, batch_id, title, prompt, kind, source_room_id,
    requested_by, allow_safe_outreach, status, progress_detail, steering_notes_json,
    result_summary, error, reply_message_id, created_at, started_at, finished_at,
    input_tokens, output_tokens, total_tokens, tool_calls, duration_ms,
    provider, model, cost_usd, cost_status, trace_json
    FROM hubbot_jobs";

fn record_from_row(row: &Row<'_>) -> Result<HubBotJobRecord, rusqlite::Error> {
    let kind_raw: String = row.get("kind")?;
    let status_raw: String = row.get("status")?;
    let kind = HubBotJobKind::parse(&kind_raw).map_err(invalid_sql_data)?;
    let status = HubBotJobStatus::parse(&status_raw).map_err(invalid_sql_data)?;
    let created_at: String = row.get("created_at")?;
    let started_at: Option<String> = row.get("started_at")?;
    let finished_at: Option<String> = row.get("finished_at")?;
    let input_tokens_raw: Option<i64> = row.get("input_tokens")?;
    let output_tokens_raw: Option<i64> = row.get("output_tokens")?;
    let total_tokens_raw: Option<i64> = row.get("total_tokens")?;
    let tool_calls_raw: Option<i64> = row.get("tool_calls")?;
    let duration_ms_raw: Option<i64> = row.get("duration_ms")?;
    let provider: Option<String> = row.get("provider")?;
    let model: Option<String> = row.get("model")?;
    let cost_usd: Option<f64> = row.get("cost_usd")?;
    let cost_status: Option<String> = row.get("cost_status")?;
    let all_usage_columns_null = input_tokens_raw.is_none()
        && output_tokens_raw.is_none()
        && total_tokens_raw.is_none()
        && tool_calls_raw.is_none()
        && duration_ms_raw.is_none()
        && provider.is_none()
        && model.is_none()
        && cost_usd.is_none()
        && cost_status.is_none();
    let receipt = if all_usage_columns_null {
        None
    } else {
        Some(normalize_usage_receipt(UsageReceipt {
            input_tokens: sql_u64(input_tokens_raw)?,
            output_tokens: sql_u64(output_tokens_raw)?,
            total_tokens: sql_u64(total_tokens_raw)?,
            tool_calls: sql_u32(tool_calls_raw)?.unwrap_or(0),
            duration_ms: sql_u64(duration_ms_raw)?.unwrap_or(0),
            provider,
            model,
            cost_usd,
            cost_status: cost_status.unwrap_or_else(|| "unknown".to_owned()),
            // Prompt-cache reads are persisted inside `trace_json` on the
            // TurnTrace, never as a dedicated receipt column.
            cached_tokens: None,
        }))
    };
    Ok(HubBotJobRecord {
        id: row.get("id")?,
        batch_id: row.get("batch_id")?,
        title: row.get("title")?,
        prompt: row.get("prompt")?,
        kind,
        source_room_id: row.get("source_room_id")?,
        requested_by: row.get("requested_by")?,
        allow_safe_outreach: row.get("allow_safe_outreach")?,
        status,
        progress_detail: row.get("progress_detail")?,
        steering_notes_json: row.get("steering_notes_json")?,
        result_summary: row.get("result_summary")?,
        error: row.get("error")?,
        reply_message_id: row.get("reply_message_id")?,
        created_at: parse_time(&created_at).map_err(invalid_sql_data)?,
        started_at: started_at
            .map(|value| parse_time(&value))
            .transpose()
            .map_err(invalid_sql_data)?,
        finished_at: finished_at
            .map(|value| parse_time(&value))
            .transpose()
            .map_err(invalid_sql_data)?,
        receipt,
        trace: row
            .get::<_, Option<String>>("trace_json")?
            .and_then(|raw| serde_json::from_str(&raw).ok()),
    })
}

fn sql_u64(value: Option<i64>) -> Result<Option<u64>, rusqlite::Error> {
    value
        .map(|value| {
            u64::try_from(value).map_err(|_| {
                rusqlite::Error::FromSqlConversionFailure(
                    0,
                    rusqlite::types::Type::Integer,
                    format!("negative SQLite usage counter: {value}").into(),
                )
            })
        })
        .transpose()
}

fn sql_u32(value: Option<i64>) -> Result<Option<u32>, rusqlite::Error> {
    value
        .map(|value| {
            u32::try_from(value).map_err(|_| {
                rusqlite::Error::FromSqlConversionFailure(
                    0,
                    rusqlite::types::Type::Integer,
                    format!("invalid SQLite tool-call counter: {value}").into(),
                )
            })
        })
        .transpose()
}

fn invalid_sql_data(error: JobsError) -> rusqlite::Error {
    rusqlite::Error::FromSqlConversionFailure(0, rusqlite::types::Type::Text, Box::new(error))
}

fn format_time(time: DateTime<Utc>) -> String {
    time.to_rfc3339()
}

fn parse_time(raw: &str) -> Result<DateTime<Utc>, JobsError> {
    DateTime::parse_from_rfc3339(raw)
        .map(|time| time.with_timezone(&Utc))
        .map_err(|error| {
            JobsError::InvalidData(format!("invalid RFC3339 timestamp {raw:?}: {error}"))
        })
}

fn parse_time_millis(raw: i64) -> DateTime<Utc> {
    DateTime::from_timestamp_millis(raw).unwrap_or_else(Utc::now)
}

/// Compact context block for the foreground chat session.
pub fn format_jobs_context_block(jobs: &[HubBotJobRecord]) -> String {
    if jobs.is_empty() {
        return "[background_jobs]\n진행 중이거나 대기 중인 백그라운드 작업이 없습니다.\n[/background_jobs]".to_owned();
    }
    let mut out = String::from("[background_jobs]");
    for job in jobs {
        out.push_str(&job_context_line(job));
    }
    out.push_str("\n[/background_jobs]");
    out
}

const LIVE_BLOCK_MAX_JOBS: usize = 5;
const LIVE_BLOCK_MAX_OUTREACH: usize = 3;
/// Ceiling on everything added on top of the baseline jobs block, so live
/// telemetry can never push the prompt budget into dropping it.
const LIVE_BLOCK_MAX_CHARS: usize = 1_200;

fn live_snapshot_line(snapshot: &TurnLiveSnapshot) -> String {
    let mut parts = vec![format!(
        "elapsed {}s",
        snapshot.started_at.elapsed().as_secs()
    )];
    if snapshot.round > 0 {
        parts.push(format!("round {}/{}", snapshot.round, snapshot.max_rounds));
    }
    if let Some(tool) = &snapshot.current_tool {
        parts.push(format!("step: {}", tool_phase_label(tool)));
    } else if snapshot.llm_in_flight {
        parts.push("step: 모델 응답 대기".to_owned());
    } else if let Some(tool) = &snapshot.last_tool {
        parts.push(format!("step: {} 완료", tool_phase_label(tool)));
    }
    if let Some(event) = &snapshot.last_failover {
        parts.push(format!(
            "failover: {}->{}({})",
            clean_fragment(&event.from_provider, 24),
            clean_fragment(&event.to_provider, 24),
            event.error_kind
        ));
    }
    if let Some(waiting) = &snapshot.waiting_on_bot {
        parts.push(format!(
            "waiting_bot: {} {}s",
            clean_fragment(&waiting.display_name, 40),
            waiting.since.elapsed().as_secs()
        ));
    }
    if let Some(last) = &snapshot.last_progress_text {
        parts.push(format!("last: {}", clean_fragment(last, 100)));
    }
    parts.join(" | ")
}

/// [`format_jobs_context_block`] enriched with live telemetry so a nudge turn
/// can answer with what is really happening. Callers pass only snapshots and
/// outreach rows the current turn is allowed to see. With nothing live to add,
/// the output is identical to the baseline block.
pub fn format_jobs_context_block_with_live(
    jobs: &[HubBotJobRecord],
    live_snapshots: &[TurnLiveSnapshot],
    room_pending_outreach: &[PendingOutreachRow],
) -> String {
    let mut remaining = LIVE_BLOCK_MAX_CHARS;
    let mut take = |line: String| -> Option<String> {
        let cost = line.chars().count();
        (cost <= remaining).then(|| {
            remaining -= cost;
            line
        })
    };
    let mut enriched = 0;
    let mut job_lines = BTreeMap::new();
    for job in jobs {
        if enriched >= LIVE_BLOCK_MAX_JOBS {
            break;
        }
        if !matches!(
            job.status,
            HubBotJobStatus::Running | HubBotJobStatus::Queued
        ) {
            continue;
        }
        let Some(snapshot) = live_snapshots
            .iter()
            .find(|snapshot| snapshot.job_id == Some(job.id))
        else {
            continue;
        };
        if let Some(line) = take(format!("\n  live: {}", live_snapshot_line(snapshot))) {
            job_lines.insert(job.id, line);
            enriched += 1;
        }
    }
    let mut extra_lines = String::new();
    for snapshot in live_snapshots
        .iter()
        .filter(|snapshot| snapshot.job_id.is_none())
    {
        if enriched >= LIVE_BLOCK_MAX_JOBS {
            break;
        }
        if let Some(line) = take(format!(
            "\n- 현재 방 진행 중 요청: {} | {}",
            clean_fragment(&snapshot.title, 80),
            live_snapshot_line(snapshot)
        )) {
            extra_lines.push_str(&line);
            enriched += 1;
        }
    }
    let now_ms = Utc::now().timestamp_millis();
    for row in room_pending_outreach.iter().take(LIVE_BLOCK_MAX_OUTREACH) {
        if let Some(line) = take(format!(
            "\n- pending_outreach: {} | waiting {}s | sent: {}",
            clean_fragment(&row.target_label, 40),
            now_ms.saturating_sub(row.created_at_ms).max(0) / 1_000,
            clean_fragment(&row.summary, 100)
        )) {
            extra_lines.push_str(&line);
        }
    }
    if job_lines.is_empty() && extra_lines.is_empty() {
        return format_jobs_context_block(jobs);
    }
    let mut out = String::from("[background_jobs]");
    for job in jobs {
        out.push_str(&job_context_line(job));
        if let Some(line) = job_lines.get(&job.id) {
            out.push_str(line);
        }
    }
    out.push_str(&extra_lines);
    out.push_str("\n[/background_jobs]");
    out
}

fn job_context_line(job: &HubBotJobRecord) -> String {
    format!(
        "\n- #{} [{}] {}{}",
        job.id,
        job.status.as_str(),
        clip(&job.title, 80),
        job.batch_id
            .as_ref()
            .map(|batch| format!(" (batch: {batch})"))
            .unwrap_or_default()
    )
}

/// Immediate acknowledgement for a newly accepted background job.
pub fn format_job_start_ack(job: &HubBotJobRecord) -> String {
    format!(
        "백그라운드 작업 #{}를 접수했습니다: {}\n완료되면 이 대화로 결과를 보고드릴게요.",
        job.id,
        clip(&job.title, 120)
    )
}

/// User-facing single-job completion report.
///
/// Detached foreground turns are invisible plumbing: a completed report is
/// just the model's final answer (no `✅ 백그라운드 작업 #N` chrome, no
/// `제목:` header) so a soft-detached reply reads like a normal HubBot
/// answer. Completed bot-report digestion jobs (`봇 보고 통합 분석` /
/// `봇 보고 분석`) and outreach follow-up wakeup jobs (`외부 봇 회신 확인`)
/// also return their trimmed natural-language summary prose directly
/// without a mechanical `📋 [작업 완료 · ...]` banner. Regular
/// background jobs and non-completed states keep the clean work-session
/// report card (`📋 [작업 완료 · 제목]` / `⚠️ [작업 중단 · 제목]`).
pub fn format_single_job_report(job: &HubBotJobRecord) -> String {
    let primary_detail = if job.status == HubBotJobStatus::Waiting && job.result_summary.is_none() {
        job.progress_detail.as_deref().or(job.error.as_deref())
    } else {
        job.result_summary.as_deref().or(job.error.as_deref())
    };
    if job.kind == HubBotJobKind::DetachedTurn {
        let detail = primary_detail.unwrap_or("");
        return match job.status {
            HubBotJobStatus::Completed | HubBotJobStatus::Waiting => {
                let text = clip_reply(detail);
                if text.trim().is_empty() {
                    if job.status == HubBotJobStatus::Waiting {
                        "현재 단계를 마치고 다음 단계 진행을 기다리고 있습니다.".to_owned()
                    } else {
                        "요청을 마무리했지만 결과 텍스트가 비어 있습니다.".to_owned()
                    }
                } else {
                    text
                }
            }
            HubBotJobStatus::Failed => {
                let text = clip_reply(detail);
                if text.trim().is_empty() {
                    "요청을 확인하는 중 문제가 발생해 마무리하지 못했습니다. 잠시 후 다시 요청해 주세요."
                        .to_owned()
                } else {
                    text
                }
            }
            HubBotJobStatus::Cancelled => {
                "이전 요청이 새 요청으로 대체되어 취소되었습니다.".to_owned()
            }
            HubBotJobStatus::Queued | HubBotJobStatus::Running => {
                "이전 요청을 이어서 확인하고 있습니다.".to_owned()
            }
        };
    }
    if job.kind == HubBotJobKind::Background
        && matches!(
            job.status,
            HubBotJobStatus::Completed | HubBotJobStatus::Waiting
        )
        && (job.title.starts_with("봇 보고 통합 분석")
            || job.title.starts_with("봇 보고 분석")
            || job.title.starts_with("외부 봇 회신 확인"))
    {
        let detail = primary_detail.unwrap_or("").trim();
        return if detail.is_empty() {
            "세부 결과 없음".to_owned()
        } else {
            clip_reply(detail)
        };
    }
    let heading = match job.status {
        HubBotJobStatus::Completed => format!("📋 [작업 완료 · {}]", clip(&job.title, 80)),
        HubBotJobStatus::Waiting => format!("⏳ [작업 진행 대기 · {}]", clip(&job.title, 80)),
        HubBotJobStatus::Failed => format!("⚠️ [작업 중단 · {}]", clip(&job.title, 80)),
        HubBotJobStatus::Cancelled => format!("⏹️ [작업 취소 · {}]", clip(&job.title, 80)),
        HubBotJobStatus::Queued | HubBotJobStatus::Running => {
            format!("🔎 [작업 진행 중 · {}]", clip(&job.title, 80))
        }
    };
    let detail = primary_detail.unwrap_or("세부 결과 없음");
    format!("{heading}\n{}", clip_reply(detail))
}

/// User-facing consolidated report for every settled job in one batch.
pub fn format_batch_jobs_report(batch_id: &str, jobs: &[HubBotJobRecord]) -> String {
    let completed = jobs
        .iter()
        .filter(|job| job.status == HubBotJobStatus::Completed)
        .count();
    let failed = jobs
        .iter()
        .filter(|job| job.status == HubBotJobStatus::Failed)
        .count();
    let cancelled = jobs
        .iter()
        .filter(|job| job.status == HubBotJobStatus::Cancelled)
        .count();
    let mut out = format!(
        "📦 배치 작업 보고 ({batch_id})\n총 {}건 · 완료 {completed} · 실패 {failed} · 취소 {cancelled}",
        jobs.len()
    );
    for job in jobs {
        let detail = job
            .result_summary
            .as_deref()
            .or(job.error.as_deref())
            .unwrap_or("세부 결과 없음");
        out.push_str(&format!(
            "\n\n{}. #{} [{}] {}\n{}",
            job.id,
            job.id,
            job.status.as_str(),
            clip(&job.title, 100),
            clip(detail, 1200)
        ));
    }
    out
}

fn clip(value: &str, max_chars: usize) -> String {
    let mut chars = value.chars();
    let clipped = chars.by_ref().take(max_chars).collect::<String>();
    if chars.next().is_some() {
        format!("{clipped}…")
    } else {
        clipped
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::llm::TraceSpan;
    use crate::long_replies::REPLY_MAX_CHARS;
    use serde_json::json;
    use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
    use std::time::Duration;
    use tokio::sync::Notify;

    static NEXT_TEST_DB: AtomicUsize = AtomicUsize::new(0);

    struct TestDb {
        path: std::path::PathBuf,
    }

    impl TestDb {
        fn new() -> Self {
            let id = NEXT_TEST_DB.fetch_add(1, Ordering::SeqCst);
            let nanos = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .expect("time")
                .as_nanos();
            Self {
                path: std::env::temp_dir().join(format!(
                    "hubbot-rig-jobs-test-{}-{nanos}-{id}.db",
                    std::process::id()
                )),
            }
        }
    }

    impl Drop for TestDb {
        fn drop(&mut self) {
            let _ = std::fs::remove_file(&self.path);
        }
    }

    fn report_capture() -> (
        Arc<Mutex<Vec<HubBotJobReport>>>,
        impl Fn(HubBotJobReport) + Send + Sync + 'static,
    ) {
        let reports = Arc::new(Mutex::new(Vec::new()));
        let seen = Arc::clone(&reports);
        (reports, move |report| {
            seen.lock().expect("reports").push(report);
        })
    }

    fn pool_with_reports(
        db: &TestDb,
        max: usize,
    ) -> (WorkSessionPool, Arc<Mutex<Vec<HubBotJobReport>>>) {
        let (reports, callback) = report_capture();
        let pool = WorkSessionPool::new(&db.path, max, callback).expect("pool");
        (pool, reports)
    }

    fn reports(reports: &Arc<Mutex<Vec<HubBotJobReport>>>) -> Vec<HubBotJobReport> {
        reports.lock().expect("reports").clone()
    }

    async fn wait_until(mut condition: impl FnMut() -> bool) {
        for _ in 0..200 {
            if condition() {
                return;
            }
            tokio::time::sleep(Duration::from_millis(5)).await;
        }
        panic!("condition was not met in time");
    }

    #[tokio::test]
    async fn enqueue_returns_immediately_without_waiting_for_executor() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);
        // The executor parks on `release` until this test explicitly fires it,
        // so a caller that awaits the executor future can never return. The
        // deterministic non-blocking proof is therefore pure ordering, with
        // no wall-clock budget: `enqueue` must return while the executor is
        // still parked, even under heavy parallel-test CPU contention.
        let release = Arc::new(tokio::sync::Notify::new());
        let release_executor = Arc::clone(&release);
        let executor_finished = Arc::new(AtomicBool::new(false));
        let finished = Arc::clone(&executor_finished);
        let record = pool
            .enqueue(
                HubBotJobInput::background("slow", "prompt"),
                move |_job: HubBotJobRecord,
                      _token: tokio_util::sync::CancellationToken,
                      _rx: SteeringReceiver| {
                    let release = Arc::clone(&release_executor);
                    let finished = Arc::clone(&finished);
                    async move {
                        release.notified().await;
                        finished.store(true, Ordering::SeqCst);
                        Ok("done".to_owned())
                    }
                },
            )
            .expect("enqueue");
        assert!(matches!(
            record.status,
            HubBotJobStatus::Queued | HubBotJobStatus::Running
        ));
        // `enqueue` has already returned, and the executor cannot have
        // finished: nothing has fired `release` yet.
        assert!(!executor_finished.load(Ordering::SeqCst));
        release.notify_one();
        let job_id = record.id;
        wait_until(|| {
            pool.get_job(job_id)
                .expect("job lookup")
                .is_some_and(|job| job.is_terminal())
        })
        .await;
    }

    #[tokio::test]
    async fn concurrency_cap_and_fifo_drain_are_enforced() {
        let db = TestDb::new();
        let (pool, captured) = pool_with_reports(&db, 2);
        let started_order = Arc::new(Mutex::new(Vec::new()));
        let (gate_tx, _) = tokio::sync::watch::channel(false);
        let mut ids = Vec::new();
        for index in 0..3 {
            let started_order = Arc::clone(&started_order);
            let gate_tx = gate_tx.clone();
            let record = pool
                .enqueue(
                    HubBotJobInput::background(format!("job {index}"), "prompt"),
                    move |job: HubBotJobRecord,
                          _token: tokio_util::sync::CancellationToken,
                          _rx: SteeringReceiver| {
                        let started_order = Arc::clone(&started_order);
                        let gate_tx = gate_tx.clone();
                        async move {
                            started_order.lock().expect("order").push(job.id);
                            let mut gate_rx = gate_tx.subscribe();
                            loop {
                                if *gate_rx.borrow() {
                                    break;
                                }
                                if gate_rx.changed().await.is_err() {
                                    break;
                                }
                            }
                            Ok(format!("done {}", job.id))
                        }
                    },
                )
                .expect("enqueue");
            ids.push(record.id);
        }
        wait_until(|| pool.running_len() == 2).await;
        wait_until(|| started_order.lock().expect("order").len() == 2).await;
        assert_eq!(pool.queued_len(), 1);
        assert_eq!(started_order.lock().expect("order").clone(), ids[..2]);
        gate_tx.send(true).expect("gate send");
        wait_until(|| reports(&captured).len() == 3).await;
        assert_eq!(started_order.lock().expect("order").clone(), ids);
    }

    #[tokio::test]
    async fn batch_reports_are_coalesced_to_one_callback() {
        let db = TestDb::new();
        let (pool, captured) = pool_with_reports(&db, 2);
        for index in 0..2 {
            pool.enqueue(
                HubBotJobInput::background(format!("batch job {index}"), "prompt")
                    .in_batch("batch-1"),
                move |job: HubBotJobRecord,
                      _token: tokio_util::sync::CancellationToken,
                      _rx: SteeringReceiver| async move {
                    Ok(format!("done {}", job.id))
                },
            )
            .expect("enqueue");
        }
        wait_until(|| !reports(&captured).is_empty()).await;
        let captured = reports(&captured);
        assert_eq!(captured.len(), 1);
        assert_eq!(captured[0].batch_id.as_deref(), Some("batch-1"));
        assert_eq!(captured[0].jobs.len(), 2);
        assert!(captured[0].text.contains("총 2건"));
    }

    #[tokio::test]
    async fn foreground_turn_defers_and_exit_flushes_reports() {
        let db = TestDb::new();
        let (pool, captured) = pool_with_reports(&db, 1);
        let guard = pool.enter_foreground_turn();
        pool.enqueue(
            HubBotJobInput::background("quick", "prompt"),
            |_job, _token, _rx| async { Ok("done".to_owned()) },
        )
        .expect("enqueue");
        wait_until(|| {
            pool.get_job(1)
                .expect("job")
                .expect("present")
                .is_terminal()
        })
        .await;
        assert!(reports(&captured).is_empty());
        guard.exit_foreground_turn();
        wait_until(|| !reports(&captured).is_empty()).await;
        assert_eq!(reports(&captured).len(), 1);
    }

    #[tokio::test]
    async fn steer_job_persists_note_and_reaches_running_executor() {
        let db = TestDb::new();
        let (pool, captured) = pool_with_reports(&db, 1);
        let record = pool
            .enqueue(
                HubBotJobInput::background("steerable", "prompt"),
                |_job: HubBotJobRecord,
                 _token: tokio_util::sync::CancellationToken,
                 steering: SteeringReceiver| async move {
                    loop {
                        if let Some(note) = steering.take().pop() {
                            return Ok::<_, String>(format!("steered: {note}"));
                        }
                        tokio::time::sleep(Duration::from_millis(5)).await;
                    }
                },
            )
            .expect("enqueue");
        wait_until(|| pool.running_len() == 1).await;
        pool.steer_job(record.id, "우선순위를 바꿔줘")
            .expect("steer");
        wait_until(|| !reports(&captured).is_empty()).await;
        let job = pool.get_job(record.id).expect("get").expect("present");
        assert_eq!(job.steering_notes(), vec!["우선순위를 바꿔줘"]);
        assert!(
            job.result_summary
                .expect("summary")
                .contains("우선순위를 바꿔줘")
        );
    }

    #[test]
    fn live_jobs_block_keeps_the_baseline_and_bounds_enrichment() {
        let jobs = (1..=8)
            .map(|id| {
                let mut job = visual_report_job(HubBotJobKind::Background, String::new());
                job.id = id;
                job.status = HubBotJobStatus::Running;
                job
            })
            .collect::<Vec<_>>();
        let baseline = format_jobs_context_block(&jobs);
        assert_eq!(
            format_jobs_context_block_with_live(&jobs, &[], &[]),
            baseline
        );

        let live = jobs
            .iter()
            .map(|job| {
                let telemetry = crate::live_turn::TurnLiveTelemetry::new("grp:a", Some(job.id));
                telemetry.mark_user_visible(&"긴 [진행] 설명 ".repeat(100));
                telemetry.snapshot()
            })
            .collect::<Vec<_>>();
        let block = format_jobs_context_block_with_live(&jobs, &live, &[]);
        assert!(block.starts_with("[background_jobs]\n- #1 "));
        assert!(block.ends_with("\n[/background_jobs]"));
        assert_eq!(block.matches('[').count(), baseline.matches('[').count());
        assert!(block.matches("  live: ").count() <= 5);
        assert!(block.chars().count() <= baseline.chars().count() + 1_200);
    }

    #[tokio::test]
    async fn register_detached_adopts_join_handle_and_reports() {
        let db = TestDb::new();
        let (pool, captured) = pool_with_reports(&db, 1);
        let token = CancellationToken::new();
        let handle = tokio::spawn(async {
            tokio::time::sleep(Duration::from_millis(10)).await;
            Ok("detached done".to_owned())
        });
        let record = pool
            .register_detached(
                HubBotJobInput::background("foreground work", "prompt"),
                token,
                &TurnLiveTelemetry::new("direct:hubbot", None),
                handle,
            )
            .expect("register");
        assert_eq!(record.kind, HubBotJobKind::DetachedTurn);
        assert_eq!(record.status, HubBotJobStatus::Running);
        wait_until(|| !reports(&captured).is_empty()).await;
        let finished = pool.get_job(record.id).expect("get").expect("present");
        assert_eq!(finished.status, HubBotJobStatus::Completed);
        assert_eq!(finished.result_summary.as_deref(), Some("detached done"));
    }

    #[tokio::test]
    async fn cancel_job_cancels_running_token_and_marks_cancelled() {
        let db = TestDb::new();
        let (pool, captured) = pool_with_reports(&db, 1);
        let saw_cancel = Arc::new(Mutex::new(false));
        let saw_cancel_executor = Arc::clone(&saw_cancel);
        let record = pool
            .enqueue(
                HubBotJobInput::background("cancellable", "prompt"),
                move |_job: HubBotJobRecord,
                      token: tokio_util::sync::CancellationToken,
                      _rx: SteeringReceiver| {
                    let saw_cancel = Arc::clone(&saw_cancel_executor);
                    async move {
                        token.cancelled().await;
                        *saw_cancel.lock().expect("cancel flag") = true;
                        Err("executor observed cancellation".to_owned())
                    }
                },
            )
            .expect("enqueue");
        wait_until(|| pool.running_len() == 1).await;
        let cancelled = pool
            .cancel_job(record.id, Some("사용자 중단"))
            .expect("cancel");
        assert_eq!(cancelled.status, HubBotJobStatus::Cancelled);
        assert_eq!(cancelled.error.as_deref(), Some("사용자 중단"));
        wait_until(|| *saw_cancel.lock().expect("cancel flag")).await;
        wait_until(|| !reports(&captured).is_empty()).await;
        assert_eq!(reports(&captured).len(), 1);
    }

    #[tokio::test]
    async fn cancel_job_drops_queued_job_from_fifo() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);
        let gate = Arc::new(Mutex::new(false));
        let notify = Arc::new(tokio::sync::Notify::new());
        let gate_executor = Arc::clone(&gate);
        let notify_executor = Arc::clone(&notify);
        pool.enqueue(
            HubBotJobInput::background("blocking", "prompt"),
            move |_job, _token, _rx| {
                let gate = Arc::clone(&gate_executor);
                let notify = Arc::clone(&notify_executor);
                async move {
                    while !*gate.lock().expect("gate") {
                        notify.notified().await;
                    }
                    Ok("done".to_owned())
                }
            },
        )
        .expect("first");
        wait_until(|| pool.running_len() == 1).await;
        let second = pool
            .enqueue(
                HubBotJobInput::background("queued", "prompt"),
                |_job, _token, _rx| async { Ok("queued done".to_owned()) },
            )
            .expect("second");
        assert_eq!(pool.queued_len(), 1);
        let cancelled = pool.cancel_job(second.id, None).expect("cancel queued");
        assert_eq!(cancelled.status, HubBotJobStatus::Cancelled);
        assert_eq!(pool.queued_len(), 0);
        *gate.lock().expect("gate") = true;
        notify.notify_waiters();
    }

    #[test]
    fn startup_recovery_requeues_background_rows_once() {
        let db = TestDb::new();
        {
            let conn = Connection::open(&db.path).expect("open");
            initialize_schema(&conn).expect("schema");
            conn.execute(
                "INSERT INTO hubbot_jobs (
                    batch_id, title, prompt, kind, source_room_id, requested_by,
                    allow_safe_outreach, status, progress_detail, steering_notes_json,
                    result_summary, error, reply_message_id, created_at, started_at, finished_at
                ) VALUES (NULL, 'orphaned', 'prompt', 'background', NULL, NULL, 0, 'running', NULL, '[]', NULL, NULL, NULL, ?, ?, NULL)",
                params![format_time(Utc::now()), format_time(Utc::now())],
            )
            .expect("insert");
        }
        let (reports, callback) = report_capture();
        let pool = WorkSessionPool::new(&db.path, 1, callback).expect("pool");
        let job = pool.get_job(1).expect("get").expect("present");
        assert_eq!(job.status, HubBotJobStatus::Queued);
        // Waiting for a resume costs nothing, in this process or the next.
        assert_eq!(pool.recovery_attempts(1).expect("attempts"), 0);
        assert_eq!(pool.recover_interrupted_jobs().expect("again"), 0);
        assert!(reports.lock().expect("reports").is_empty());
        drop(pool);
        let (_, callback) = report_capture();
        let pool = WorkSessionPool::new(&db.path, 1, callback).expect("second restart");
        assert_eq!(pool.recovery_attempts(1).expect("attempts"), 0);
        assert_eq!(pool.resumable_jobs().expect("resumable").len(), 1);
    }

    /// Insert one raw job row with full lease control for recovery tests.
    #[allow(clippy::too_many_arguments)]
    fn insert_raw_job(
        conn: &Connection,
        title: &str,
        kind: &str,
        status: &str,
        error: Option<&str>,
        lease_owner: Option<&str>,
        lease_expires_at_ms: Option<i64>,
        heartbeat_at_ms: Option<i64>,
        recovery_attempts: i64,
    ) -> i64 {
        conn.execute(
            "INSERT INTO hubbot_jobs (
                batch_id, title, prompt, kind, source_room_id, requested_by,
                allow_safe_outreach, status, progress_detail, steering_notes_json,
                result_summary, error, reply_message_id, created_at, started_at, finished_at,
                lease_owner, lease_expires_at_ms, heartbeat_at_ms, recovery_attempts
            ) VALUES (
                NULL, ?, 'prompt', ?, NULL, NULL, 0, ?, NULL, '[]', NULL, ?,
                NULL, ?, ?, NULL, ?, ?, ?, ?
            )",
            params![
                title,
                kind,
                status,
                error,
                format_time(Utc::now()),
                status
                    .eq_ignore_ascii_case("running")
                    .then(|| format_time(Utc::now())),
                lease_owner,
                lease_expires_at_ms,
                heartbeat_at_ms,
                recovery_attempts,
            ],
        )
        .expect("insert raw job");
        conn.last_insert_rowid()
    }

    fn lease_columns(conn: &Connection, id: i64) -> LeaseRow {
        conn.query_row(
            "SELECT lease_owner, lease_expires_at_ms, heartbeat_at_ms, recovery_attempts,
                    status, error FROM hubbot_jobs WHERE id = ?",
            params![id],
            |row| {
                Ok(LeaseRow {
                    lease_owner: row.get(0)?,
                    lease_expires_at_ms: row.get(1)?,
                    heartbeat_at_ms: row.get(2)?,
                    recovery_attempts: row.get(3)?,
                    status: row.get(4)?,
                    error: row.get(5)?,
                })
            },
        )
        .expect("lease row")
    }

    #[derive(Debug)]
    struct LeaseRow {
        lease_owner: Option<String>,
        lease_expires_at_ms: Option<i64>,
        heartbeat_at_ms: Option<i64>,
        recovery_attempts: i64,
        status: String,
        error: Option<String>,
    }

    #[tokio::test]
    async fn lease_columns_are_added_idempotently_with_defaults() {
        let db = TestDb::new();
        {
            let conn = Connection::open(&db.path).expect("open");
            initialize_schema(&conn).expect("first pass");
            initialize_schema(&conn).expect("second pass must not fail");
            let mut statement = conn
                .prepare("PRAGMA table_info(hubbot_jobs)")
                .expect("pragma");
            let names = statement
                .query_map([], |row| row.get::<_, String>(1))
                .expect("map")
                .collect::<Result<Vec<String>, _>>()
                .expect("columns");
            for expected in [
                "lease_owner",
                "lease_expires_at_ms",
                "heartbeat_at_ms",
                "recovery_attempts",
            ] {
                assert!(
                    names.iter().any(|name| name == expected),
                    "missing lease column {expected}"
                );
            }
        }
        let (_reports, callback) = report_capture();
        let pool = WorkSessionPool::new(&db.path, 1, callback).expect("pool");
        let job = pool
            .enqueue(
                HubBotJobInput::background("leased", "prompt"),
                |_job, _token, _rx| async { Ok("done".to_owned()) },
            )
            .expect("enqueue");
        wait_until(|| {
            pool.get_job(job.id)
                .expect("get")
                .is_some_and(|record| record.is_terminal())
        })
        .await;
        let conn = Connection::open(&db.path).expect("reopen");
        let row = lease_columns(&conn, job.id);
        assert_eq!(
            row.recovery_attempts, 0,
            "fresh rows start with zero attempts"
        );
    }

    #[test]
    fn acquire_job_lease_sets_owner_and_expiry_on_running_row() {
        let db = TestDb::new();
        let conn = Connection::open(&db.path).expect("open");
        initialize_schema(&conn).expect("schema");
        let id = insert_raw_job(
            &conn,
            "leased",
            "background",
            "running",
            None,
            None,
            None,
            None,
            0,
        );
        let now = 1_000_000;
        assert!(acquire_job_lease(&conn, id, "worker-a", 5_000, now).expect("acquire"));
        let row = lease_columns(&conn, id);
        assert_eq!(row.lease_owner.as_deref(), Some("worker-a"));
        assert_eq!(row.lease_expires_at_ms, Some(now + 5_000));
        assert!(
            row.heartbeat_at_ms.is_none(),
            "acquire must not fake a heartbeat"
        );

        // A live foreign lease is never stolen.
        assert!(!acquire_job_lease(&conn, id, "worker-b", 5_000, now + 1).expect("steal"));
        let row = lease_columns(&conn, id);
        assert_eq!(row.lease_owner.as_deref(), Some("worker-a"));

        // The current owner may refresh its own lease.
        assert!(acquire_job_lease(&conn, id, "worker-a", 9_000, now + 2).expect("refresh"));
        let row = lease_columns(&conn, id);
        assert_eq!(row.lease_expires_at_ms, Some(now + 2 + 9_000));

        // An expired foreign lease may be taken over.
        assert!(
            acquire_job_lease(&conn, id, "worker-b", 4_000, now + 2 + 9_000).expect("takeover")
        );
        let row = lease_columns(&conn, id);
        assert_eq!(row.lease_owner.as_deref(), Some("worker-b"));
        assert_eq!(row.lease_expires_at_ms, Some(now + 2 + 9_000 + 4_000));
    }

    #[test]
    fn acquire_job_lease_rejects_non_running_rows() {
        let db = TestDb::new();
        let conn = Connection::open(&db.path).expect("open");
        initialize_schema(&conn).expect("schema");
        let queued = insert_raw_job(
            &conn,
            "queued",
            "background",
            "queued",
            None,
            None,
            None,
            None,
            0,
        );
        let completed = insert_raw_job(
            &conn,
            "completed",
            "background",
            "completed",
            None,
            None,
            None,
            None,
            0,
        );
        assert!(!acquire_job_lease(&conn, queued, "worker-a", 5_000, 1_000).expect("acquire"));
        assert!(!acquire_job_lease(&conn, completed, "worker-a", 5_000, 1_000).expect("acquire"));
        let row = lease_columns(&conn, queued);
        assert!(row.lease_owner.is_none());
    }

    #[test]
    fn touch_job_heartbeat_refreshes_only_the_lease_owner() {
        let db = TestDb::new();
        let conn = Connection::open(&db.path).expect("open");
        initialize_schema(&conn).expect("schema");
        let id = insert_raw_job(
            &conn,
            "heartbeat",
            "background",
            "running",
            None,
            Some("worker-a"),
            Some(10_000),
            Some(9_000),
            0,
        );
        assert!(
            !touch_job_heartbeat(&conn, id, "worker-b", 5_000, 11_000).expect("touch"),
            "a foreign touch must report that nothing was refreshed"
        );
        let row = lease_columns(&conn, id);
        assert_eq!(
            row.lease_expires_at_ms,
            Some(10_000),
            "foreign touch is a no-op"
        );
        assert_eq!(row.heartbeat_at_ms, Some(9_000));

        assert!(touch_job_heartbeat(&conn, id, "worker-a", 5_000, 11_000).expect("touch"));
        let row = lease_columns(&conn, id);
        assert_eq!(row.lease_expires_at_ms, Some(16_000));
        assert_eq!(row.heartbeat_at_ms, Some(11_000));

        conn.execute(
            "UPDATE hubbot_jobs SET status = 'failed' WHERE id = ?",
            params![id],
        )
        .expect("fail row");
        assert!(!touch_job_heartbeat(&conn, id, "worker-a", 5_000, 12_000).expect("touch"));
        let row = lease_columns(&conn, id);
        assert_eq!(
            row.heartbeat_at_ms,
            Some(11_000),
            "terminal rows are never refreshed"
        );
    }

    #[test]
    fn recover_requeues_expired_background_job_once_then_fails_on_budget() {
        let db = TestDb::new();
        let conn = Connection::open(&db.path).expect("open");
        initialize_schema(&conn).expect("schema");
        let id = insert_raw_job(
            &conn,
            "stalled",
            "background",
            "running",
            None,
            Some("dead-worker"),
            Some(1_000),
            Some(900),
            0,
        );

        let outcome = recover_expired_running_jobs(&conn, 2_000, DEFAULT_MAX_RECOVERY_ATTEMPTS)
            .expect("recover");
        assert_eq!(outcome.requeued_job_ids, vec![id]);
        assert!(outcome.failed_job_ids.is_empty());
        let row = lease_columns(&conn, id);
        assert_eq!(row.status, "queued");
        assert_eq!(row.recovery_attempts, 1);
        assert_eq!(row.lease_owner, None);
        assert_eq!(row.lease_expires_at_ms, None);
        assert_eq!(row.heartbeat_at_ms, None);
        assert_eq!(row.error, None, "requeue must clear stale errors");

        // The same job running again on a fresh lease that expires a second
        // time has exhausted its budget and must fail with a structured error.
        conn.execute(
            "UPDATE hubbot_jobs SET status = 'running' WHERE id = ?",
            params![id],
        )
        .expect("re-run as running");
        assert!(
            acquire_job_lease(&conn, id, "worker-b", 5_000, 3_000).expect("re-lease"),
            "the re-run worker must hold the fresh lease"
        );
        let outcome = recover_expired_running_jobs(&conn, 9_000, DEFAULT_MAX_RECOVERY_ATTEMPTS)
            .expect("recover again");
        assert_eq!(outcome.failed_job_ids, vec![id]);
        assert!(outcome.requeued_job_ids.is_empty());
        let row = lease_columns(&conn, id);
        assert_eq!(row.status, "failed");
        assert_eq!(
            row.recovery_attempts, 1,
            "failures never consume more budget"
        );
        assert_eq!(row.lease_owner, None);
        assert_eq!(row.lease_expires_at_ms, None);
        assert_eq!(
            row.error.as_deref(),
            Some(LEASE_EXPIRED_BUDGET_EXHAUSTED_ERROR)
        );
    }

    #[test]
    fn recover_fails_detached_turns_immediately_without_requeue() {
        let db = TestDb::new();
        let conn = Connection::open(&db.path).expect("open");
        initialize_schema(&conn).expect("schema");
        let id = insert_raw_job(
            &conn,
            "detached",
            "detached_turn",
            "running",
            None,
            Some("dead-worker"),
            Some(1_000),
            Some(900),
            0,
        );
        let outcome = recover_expired_running_jobs(&conn, 2_000, DEFAULT_MAX_RECOVERY_ATTEMPTS)
            .expect("recover");
        assert_eq!(outcome.failed_job_ids, vec![id]);
        assert!(outcome.requeued_job_ids.is_empty());
        let row = lease_columns(&conn, id);
        assert_eq!(row.status, "failed");
        assert_eq!(row.recovery_attempts, 0);
        assert_eq!(
            row.error.as_deref(),
            Some(LEASE_EXPIRED_NON_REQUEUEABLE_ERROR)
        );
    }

    #[test]
    fn recover_leaves_legacy_unleased_rows_and_fresh_leases_alone() {
        let db = TestDb::new();
        let conn = Connection::open(&db.path).expect("open");
        initialize_schema(&conn).expect("schema");
        let legacy = insert_raw_job(
            &conn,
            "legacy",
            "background",
            "running",
            None,
            None,
            None,
            None,
            0,
        );
        let fresh = insert_raw_job(
            &conn,
            "fresh",
            "background",
            "running",
            None,
            Some("live-worker"),
            Some(10_000),
            Some(9_000),
            0,
        );
        let terminal = insert_raw_job(
            &conn,
            "terminal",
            "background",
            "completed",
            None,
            Some("stale-worker"),
            Some(1_000),
            Some(900),
            0,
        );
        let outcome = recover_expired_running_jobs(&conn, 2_000, DEFAULT_MAX_RECOVERY_ATTEMPTS)
            .expect("recover");
        assert!(outcome.requeued_job_ids.is_empty());
        assert!(outcome.failed_job_ids.is_empty());
        let legacy_row = lease_columns(&conn, legacy);
        assert_eq!(
            legacy_row.status, "running",
            "legacy unleased rows stay untouched"
        );
        let fresh_row = lease_columns(&conn, fresh);
        assert_eq!(fresh_row.status, "running");
        assert_eq!(fresh_row.lease_owner.as_deref(), Some("live-worker"));
        let terminal_row = lease_columns(&conn, terminal);
        assert_eq!(terminal_row.status, "completed");
    }

    #[test]
    fn recover_with_higher_budget_requeues_background_and_keeps_detached_failed() {
        let db = TestDb::new();
        let conn = Connection::open(&db.path).expect("open");
        initialize_schema(&conn).expect("schema");
        let background = insert_raw_job(
            &conn,
            "bg",
            "background",
            "running",
            None,
            Some("dead"),
            Some(1_000),
            Some(900),
            1,
        );
        let routine = insert_raw_job(
            &conn,
            "rt",
            "routine",
            "running",
            None,
            Some("dead"),
            Some(1_000),
            Some(900),
            2,
        );
        let outcome = recover_expired_running_jobs(&conn, 2_000, 3).expect("recover");
        assert!(outcome.requeued_job_ids.contains(&background));
        assert!(outcome.requeued_job_ids.contains(&routine));
        let row = lease_columns(&conn, routine);
        assert_eq!(row.recovery_attempts, 3);
    }

    #[test]
    fn startup_recovery_also_clears_stale_lease_columns() {
        let db = TestDb::new();
        {
            let conn = Connection::open(&db.path).expect("open");
            initialize_schema(&conn).expect("schema");
            insert_raw_job(
                &conn,
                "orphaned-leased",
                "background",
                "running",
                None,
                Some("dead-process"),
                Some(1_000),
                Some(900),
                1,
            );
        }
        let (_reports, callback) = report_capture();
        let pool = WorkSessionPool::new(&db.path, 1, callback).expect("pool");
        let job = pool.get_job(1).expect("get").expect("present");
        assert_eq!(job.status, HubBotJobStatus::Failed);
        assert_eq!(job.error.as_deref(), Some(RESTART_BUDGET_EXHAUSTED_ERROR));
        let conn = Connection::open(&db.path).expect("reopen");
        let row = lease_columns(&conn, 1);
        assert_eq!(row.lease_owner, None);
        assert_eq!(row.lease_expires_at_ms, None);
        assert_eq!(row.heartbeat_at_ms, None);
    }

    #[tokio::test]
    async fn running_job_holds_lease_until_terminal_settlement() {
        let db = TestDb::new();
        let (pool, _reports) = pool_with_reports(&db, 1);
        let gate = Arc::new(AtomicBool::new(false));
        let notify = Arc::new(Notify::new());
        let job_gate = Arc::clone(&gate);
        let job_notify = Arc::clone(&notify);
        let job = pool
            .enqueue(
                HubBotJobInput::background("leased run", "prompt"),
                move |_job, _token, _rx| {
                    let gate = Arc::clone(&job_gate);
                    let notify = Arc::clone(&job_notify);
                    async move {
                        while !gate.load(Ordering::SeqCst) {
                            tokio::select! {
                                _ = notify.notified() => {}
                                _ = tokio::time::sleep(Duration::from_millis(5)) => {}
                            }
                        }
                        Ok("leased done".to_owned())
                    }
                },
            )
            .expect("enqueue");
        wait_until(|| pool.running_len() == 1).await;
        {
            let conn = Connection::open(&db.path).expect("open while running");
            let row = lease_columns(&conn, job.id);
            assert!(row.lease_owner.is_some(), "running jobs must hold a lease");
            assert!(row.lease_expires_at_ms.is_some());
            assert_eq!(row.recovery_attempts, 0);
        }
        gate.store(true, Ordering::SeqCst);
        notify.notify_waiters();
        wait_until(|| {
            pool.get_job(job.id)
                .expect("get")
                .is_some_and(|record| record.is_terminal())
        })
        .await;
        let conn = Connection::open(&db.path).expect("reopen");
        let row = lease_columns(&conn, job.id);
        assert_eq!(row.lease_owner, None, "terminal jobs must not keep a lease");
        assert_eq!(row.lease_expires_at_ms, None);
        assert_eq!(row.heartbeat_at_ms, None);
    }

    #[test]
    fn formatters_include_job_and_batch_facts() {
        let now = Utc::now();
        let job = HubBotJobRecord {
            id: 7,
            batch_id: Some("batch".to_owned()),
            title: "제목".to_owned(),
            prompt: "prompt".to_owned(),
            kind: HubBotJobKind::Background,
            source_room_id: None,
            requested_by: None,
            allow_safe_outreach: false,
            status: HubBotJobStatus::Completed,
            progress_detail: None,
            steering_notes_json: json!([]).to_string(),
            result_summary: Some("결과".to_owned()),
            error: None,
            reply_message_id: None,
            created_at: now,
            started_at: Some(now),
            finished_at: Some(now),
            receipt: None,
            trace: None,
        };
        assert!(format_jobs_context_block(std::slice::from_ref(&job)).contains("#7"));
        assert!(format_job_start_ack(&job).contains("#7"));
        assert!(format_single_job_report(&job).contains("결과"));
        assert!(format_batch_jobs_report("batch", &[job]).contains("총 1건"));
    }
    #[test]
    fn detached_turn_report_is_clean_reply_text_without_job_chrome() {
        let now = Utc::now();
        let base = |kind, status, summary: Option<String>, error: Option<String>| HubBotJobRecord {
            id: 9,
            batch_id: None,
            title: "이어서 확인: 질문".to_owned(),
            prompt: "prompt".to_owned(),
            kind,
            source_room_id: None,
            requested_by: None,
            allow_safe_outreach: false,
            status,
            progress_detail: None,
            steering_notes_json: json!([]).to_string(),
            result_summary: summary,
            error,
            reply_message_id: None,
            created_at: now,
            started_at: Some(now),
            finished_at: Some(now),
            receipt: None,
            trace: None,
        };
        let completed = base(
            HubBotJobKind::DetachedTurn,
            HubBotJobStatus::Completed,
            Some("소프트 분리된 턴의 최종 답변입니다.".to_owned()),
            None,
        );
        let text = format_single_job_report(&completed);
        assert_eq!(text, "소프트 분리된 턴의 최종 답변입니다.");
        assert!(!text.contains("✅ 백그라운드 작업 #"));
        assert!(!text.contains("제목:"));
        assert!(!text.contains("이어서 확인"));

        let failed = base(
            HubBotJobKind::DetachedTurn,
            HubBotJobStatus::Failed,
            None,
            Some(
                "요청을 확인하는 중 응답 모델 지연으로 시간 내에 마무리하지 못했습니다.".to_owned(),
            ),
        );
        let failed_text = format_single_job_report(&failed);
        assert!(failed_text.contains("응답 모델 지연"));
        assert!(!failed_text.contains("⚠️ 백그라운드 작업 #"));
        assert!(!failed_text.contains("제목:"));

        let cancelled = base(
            HubBotJobKind::DetachedTurn,
            HubBotJobStatus::Cancelled,
            None,
            None,
        );
        assert!(format_single_job_report(&cancelled).contains("취소"));

        // Explicit background jobs use the clean work-session card format.
        let background = base(
            HubBotJobKind::Background,
            HubBotJobStatus::Completed,
            Some("조사 결과".to_owned()),
            None,
        );
        let background_text = format_single_job_report(&background);
        assert!(background_text.contains("📋 [작업 완료 · 이어서 확인: 질문]"));
        assert!(background_text.contains("조사 결과"));
        assert!(!background_text.contains("✅ 백그라운드 작업 #"));
        assert!(!background_text.contains("제목:"));

        let failed_background = base(
            HubBotJobKind::Background,
            HubBotJobStatus::Failed,
            None,
            Some("일시적 오류".to_owned()),
        );
        let failed_card = format_single_job_report(&failed_background);
        assert!(failed_card.contains("⚠️ [작업 중단 · 이어서 확인: 질문]"));
        assert!(failed_card.contains("일시적 오류"));
        assert!(!failed_card.contains("⚠️ 백그라운드 작업 #"));
    }

    fn visual_svg_reply_summary(group_count: usize) -> String {
        let groups: String = (0..group_count)
            .map(|index| {
                format!(
                    "  <g id=\"group-{index}\">\n    <rect x=\"{x}\" y=\"{y}\" width=\"120\" height=\"56\" rx=\"8\" fill=\"#1e293b\" />\n    <text x=\"{x}\" y=\"{text_y}\" font-size=\"12\">그룹 {index} · 담당 봇 {index}번 · 진행률 {index}0% · 상태 정상</text>\n  </g>\n",
                    x = index * 24,
                    y = (index % 8) * 64,
                    text_y = (index % 8) * 64 + 34,
                )
            })
            .collect();
        format!(
            "주간 허브 현황을 도식으로 정리해 드립니다.\n\n```svg\n<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 960 512\" width=\"960\" height=\"512\" role=\"img\">\n<title>주간 진행 현황</title>\n{groups}</svg>\n```\n\n위 도식처럼 각 그룹의 진행 상태를 시각적으로 확인하실 수 있습니다."
        )
    }

    fn visual_report_job(kind: HubBotJobKind, summary: String) -> HubBotJobRecord {
        let now = Utc::now();
        HubBotJobRecord {
            id: 30,
            batch_id: None,
            title: "이어서 확인: 주간 현황 도식".to_owned(),
            prompt: "prompt".to_owned(),
            kind,
            source_room_id: None,
            requested_by: None,
            allow_safe_outreach: false,
            status: HubBotJobStatus::Completed,
            progress_detail: None,
            steering_notes_json: json!([]).to_string(),
            result_summary: Some(summary),
            error: None,
            reply_message_id: None,
            created_at: now,
            started_at: Some(now),
            finished_at: Some(now),
            receipt: None,
            trace: None,
        }
    }

    #[test]
    fn single_job_report_preserves_5000_char_svg_reply_intact() {
        // Regression for live incident #7929: a detached-turn reply carrying
        // a multi-group fenced SVG block was clipped at 3,001 chars ending
        // mid-tag (`fill=\"#1e29…`). It must now ship 100% intact — `</svg>`
        // and the closing fence included, zero `…` truncation.
        let mut reply = visual_svg_reply_summary(24);
        let shortfall = 5_000usize.saturating_sub(reply.chars().count());
        reply.push_str(&"다".repeat(shortfall));
        assert_eq!(reply.chars().count(), 5_000);
        assert!(
            reply.matches("<g ").count() >= 20,
            "fixture must be multi-group"
        );

        let job = visual_report_job(HubBotJobKind::DetachedTurn, reply.clone());
        let text = format_single_job_report(&job);
        assert_eq!(text, reply, "5k-char visual reply must ship 100% intact");
        assert!(text.contains("</svg>\n```"));
        assert!(!text.contains('…'));

        // Regular background job cards keep the same visual budget.
        let background_job = visual_report_job(HubBotJobKind::Background, reply.clone());
        let card = format_single_job_report(&background_job);
        assert!(card.contains("📋 [작업 완료 · 이어서 확인: 주간 현황 도식]"));
        assert!(card.contains("</svg>\n```"));
        assert!(!card.contains('…'));
    }

    #[test]
    fn single_job_report_keeps_a_long_written_report_whole() {
        let report = "■ 방문: 120회, 목표 400회.\n".repeat(300);
        let job = visual_report_job(HubBotJobKind::DetachedTurn, report.clone());
        assert_eq!(format_single_job_report(&job), report);
    }

    #[test]
    fn single_job_report_clips_over_limit_visual_reply_at_clean_boundary() {
        let reply = visual_svg_reply_summary(220);
        assert!(reply.chars().count() > REPLY_MAX_CHARS);
        let job = visual_report_job(HubBotJobKind::DetachedTurn, reply);
        let text = format_single_job_report(&job);
        assert!(text.chars().count() <= REPLY_MAX_CHARS + 96);
        // The `…` marker never sits inside an `<svg` tag or an open fence; it
        // only ever starts its own trailing notice line.
        for (offset, ch) in text.char_indices() {
            if ch == '…' {
                assert!(
                    offset == 0 || text[..offset].ends_with('\n'),
                    "ellipsis must only start a notice line: {text:?}"
                );
            }
        }
        if text.contains("<svg") {
            assert!(text.contains("</svg>"), "open element must be closed");
        }
        let fence_lines = text
            .lines()
            .filter(|line| line.trim_start().starts_with("```"))
            .count();
        assert_eq!(fence_lines % 2, 0, "code fences must be closed in pairs");
        assert!(text.contains("…(응답이 길어"));
    }

    #[test]
    fn completed_bot_report_digestion_omits_mechanical_completion_banner() {
        let now = Utc::now();
        let make_job = |title: &str,
                        status: HubBotJobStatus,
                        summary: Option<&str>,
                        error: Option<&str>| HubBotJobRecord {
            id: 19,
            batch_id: None,
            title: title.to_owned(),
            prompt: "prompt".to_owned(),
            kind: HubBotJobKind::Background,
            source_room_id: Some("direct:hubbot".to_owned()),
            requested_by: Some("bot-hackathon".to_owned()),
            allow_safe_outreach: true,
            status,
            progress_detail: None,
            steering_notes_json: json!([]).to_string(),
            result_summary: summary.map(str::to_owned),
            error: error.map(str::to_owned),
            reply_message_id: None,
            created_at: now,
            started_at: Some(now),
            finished_at: Some(now),
            receipt: None,
            trace: None,
        };

        let digest_completed = make_job(
            "봇 보고 통합 분석: 해커톤",
            HubBotJobStatus::Completed,
            Some("  해커톤이 작업을 마쳤다고 전해왔습니다. 별도 조치할 건은 없습니다.\n"),
            None,
        );
        let digest_text = format_single_job_report(&digest_completed);
        assert_eq!(
            digest_text,
            "해커톤이 작업을 마쳤다고 전해왔습니다. 별도 조치할 건은 없습니다."
        );
        assert!(!digest_text.contains("📋 [작업 완료"));
        assert!(!digest_text.contains("봇 보고 통합 분석"));

        let short_prefix_completed = make_job(
            "봇 보고 분석: 뮤즈2",
            HubBotJobStatus::Completed,
            Some("뮤즈2가 발행을 마쳤다고 합니다. 별도 조치할 건은 없습니다."),
            None,
        );
        let short_prefix_text = format_single_job_report(&short_prefix_completed);
        assert_eq!(
            short_prefix_text,
            "뮤즈2가 발행을 마쳤다고 합니다. 별도 조치할 건은 없습니다."
        );
        assert!(!short_prefix_text.contains("📋 [작업 완료"));

        let regular_background = make_job(
            "이어서 확인: 질문",
            HubBotJobStatus::Completed,
            Some("조사 결과"),
            None,
        );
        let regular_text = format_single_job_report(&regular_background);
        assert!(regular_text.contains("📋 [작업 완료 · 이어서 확인: 질문]"));
        assert!(regular_text.contains("조사 결과"));

        let failed_digest = make_job(
            "봇 보고 통합 분석: 해커톤",
            HubBotJobStatus::Failed,
            None,
            Some("일시적 오류"),
        );
        let failed_text = format_single_job_report(&failed_digest);
        assert!(failed_text.contains("⚠️ [작업 중단 · 봇 보고 통합 분석: 해커톤]"));
        assert!(failed_text.contains("일시적 오류"));

        let cancelled_digest = make_job(
            "봇 보고 통합 분석: 해커톤",
            HubBotJobStatus::Cancelled,
            None,
            Some("사용자 취소"),
        );
        let cancelled_text = format_single_job_report(&cancelled_digest);
        assert!(cancelled_text.contains("⏹️ [작업 취소 · 봇 보고 통합 분석: 해커톤]"));
    }

    #[test]
    fn chat_session_recording_and_snapshot_are_durable() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);
        assert!(
            pool.get_chat_session("direct:hubbot")
                .expect("get")
                .is_none()
        );
        let snapshot = pool.chat_session_snapshot("direct:hubbot");
        assert_eq!(snapshot.turn_count, 0);

        let first = pool
            .record_chat_turn("direct:hubbot", "전체 상황 알려줘", "정상 답변입니다")
            .expect("record");
        assert_eq!(first.turn_count, 1);
        assert_eq!(first.room_id, "direct:hubbot");
        assert_eq!(first.last_user_preview, "전체 상황 알려줘");
        assert_eq!(first.last_reply_preview, "정상 답변입니다");

        let second = pool
            .record_chat_turn("direct:hubbot", "두 번째 질문", "두 번째 답변")
            .expect("record");
        assert_eq!(second.turn_count, 2);
        assert_eq!(second.last_user_preview, "두 번째 질문");
        assert_eq!(second.last_reply_preview, "두 번째 답변");

        let snapshot = pool.chat_session_snapshot("direct:hubbot");
        assert_eq!(snapshot.turn_count, 2);
        assert_eq!(snapshot.session_id, "direct:hubbot");

        // A separate room keeps its own chat-session row.
        assert!(pool.get_chat_session("grp:ops").expect("get").is_none());

        // Empty room ids are rejected instead of creating junk rows.
        assert!(pool.record_chat_turn("  ", "u", "r").is_err());
    }

    #[tokio::test]
    async fn work_ledger_summary_lists_active_and_recent_completed() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);
        let release = Arc::new(tokio::sync::Notify::new());
        let release_executor = Arc::clone(&release);
        pool.enqueue(
            HubBotJobInput::background("전체 봇 상태 점검", "prompt"),
            move |_job, _token, _rx| {
                let release = Arc::clone(&release_executor);
                async move {
                    release.notified().await;
                    Ok("완료".to_owned())
                }
            },
        )
        .expect("running job");
        pool.enqueue(
            HubBotJobInput::background("대기 중 작업", "prompt"),
            |_job, _token, _rx| async { Ok("완료".to_owned()) },
        )
        .expect("queued job");
        wait_until(|| pool.running_len() == 1).await;

        let ledger = pool.work_ledger_summary(3);
        assert!(ledger.contains("[실행 중] 전체 봇 상태 점검"), "{ledger}");
        assert!(ledger.contains("[대기 중]"), "{ledger}");
        assert!(ledger.chars().count() <= 600, "{ledger}");
        assert!(!ledger.contains("[완료]"), "no terminal jobs yet: {ledger}");

        release.notify_one();
        wait_until(|| {
            pool.list_jobs(None, 10)
                .expect("jobs")
                .iter()
                .filter(|job| job.is_terminal())
                .count()
                >= 1
        })
        .await;
        let settled = pool.work_ledger_summary(3);
        assert!(settled.contains("[완료]"), "{settled}");
        assert!(settled.chars().count() <= 600, "{settled}");
    }

    #[test]
    fn sync_routine_job_persists_lifecycle_without_firing_report_sink() {
        let db = TestDb::new();
        let (pool, reports) = pool_with_reports(&db, 2);

        let started = pool
            .begin_sync_routine_job(
                HubBotJobInput::background("루틴 · 일일 점검", "함대 상태 점검")
                    .from_room("direct:hubbot")
                    .requested_by("routine:schedule"),
            )
            .expect("begin sync routine job");
        assert_eq!(started.kind, HubBotJobKind::Routine);
        assert_eq!(started.status, HubBotJobStatus::Running);
        assert!(started.started_at.is_some());
        assert!(started.finished_at.is_none());

        let running_list = pool
            .list_jobs(Some(HubBotJobStatus::Running), 10)
            .expect("list running");
        assert_eq!(running_list.len(), 1);
        assert_eq!(running_list[0].id, started.id);
        assert_eq!(running_list[0].kind, HubBotJobKind::Routine);

        let completed = pool
            .finish_sync_routine_job(started.id, true, Some("정상 완료"), None, Some(321))
            .expect("finish completed");
        assert_eq!(completed.kind, HubBotJobKind::Routine);
        assert_eq!(completed.status, HubBotJobStatus::Completed);
        assert_eq!(completed.result_summary.as_deref(), Some("정상 완료"));
        assert_eq!(completed.error, None);
        assert_eq!(completed.reply_message_id, Some(321));
        assert!(completed.finished_at.is_some());

        let failed_start = pool
            .begin_sync_routine_job(HubBotJobInput::background(
                "루틴 · 실패 케이스",
                "실패 테스트",
            ))
            .expect("begin second routine job");
        let failed = pool
            .finish_sync_routine_job(failed_start.id, false, None, Some("LLM timeout"), None)
            .expect("finish failed");
        assert_eq!(failed.kind, HubBotJobKind::Routine);
        assert_eq!(failed.status, HubBotJobStatus::Failed);
        assert_eq!(failed.error.as_deref(), Some("LLM timeout"));
        assert_eq!(failed.reply_message_id, None);
        assert!(failed.finished_at.is_some());

        let all_jobs = pool.list_jobs(None, 10).expect("list all");
        assert_eq!(all_jobs.len(), 2);
        assert!(
            all_jobs
                .iter()
                .all(|job| job.kind == HubBotJobKind::Routine)
        );

        assert!(
            matches!(
                pool.finish_sync_routine_job(999_999, true, None, None, None),
                Err(JobsError::NotFound(999_999))
            ),
            "unknown id must return NotFound"
        );

        assert!(
            reports.lock().expect("reports").is_empty(),
            "sync routine jobs must never trigger report_sink auto-posts"
        );
    }

    const BRAIN_TEST_SECRET: &str = "opaque-brain-test-secret-7f42c9";

    fn brain_redactor() -> SecretRedactor {
        SecretRedactor::new([BRAIN_TEST_SECRET])
    }

    fn brain_step(content: &str, status: &str, owner_bot_id: Option<&str>) -> WorkingPlanStep {
        WorkingPlanStep {
            content: content.to_owned(),
            status: status.to_owned(),
            owner_bot_id: owner_bot_id.map(str::to_owned),
            evidence: None,
        }
    }

    fn brain_plan_input(goal: &str, steps: Vec<WorkingPlanStep>) -> WorkingPlanWrite {
        WorkingPlanWrite {
            goal: goal.to_owned(),
            phase: "active".to_owned(),
            blocked_reason: None,
            steps,
            facts: Vec::new(),
            linked_mission_id: None,
            clear: false,
            expected_instance_id: None,
            expected_revision: None,
        }
    }

    fn versioned(mut input: WorkingPlanWrite, plan: &WorkingPlan) -> WorkingPlanWrite {
        input.expected_instance_id = Some(plan.instance_id.clone());
        input.expected_revision = Some(plan.revision);
        input
    }

    fn exact_chars(prefix: &str, total_chars: usize) -> String {
        let mut out = prefix.to_owned();
        while out.chars().count() < total_chars {
            out.push('가');
        }
        out.chars().take(total_chars).collect()
    }

    fn assert_stored_plan_has_no_hidden_tail(plan: &WorkingPlan) {
        let rendered = render_working_plan_block(plan);
        assert!(
            rendered.chars().count() <= WORKING_PLAN_RENDER_CAP,
            "stored plan render must fit the prompt cap"
        );
        assert!(
            !rendered.contains("[truncated:"),
            "stored plan must never rely on the legacy-row truncation marker"
        );
        for (index, step) in plan.steps.iter().enumerate() {
            assert!(
                rendered.contains(&step.content),
                "stored step {index} content is hidden from the rendered plan"
            );
            if let Some(evidence) = step.evidence.as_deref() {
                assert!(
                    rendered.contains(evidence),
                    "stored step {index} evidence is hidden from the rendered plan"
                );
            }
        }
        for (index, fact) in plan.facts.iter().enumerate() {
            assert!(
                rendered.contains(fact),
                "stored fact {index} is hidden from the rendered plan"
            );
        }
    }

    #[test]
    fn brain_schema_double_initialize_and_file_reopen_preserves_state() {
        let db = TestDb::new();
        {
            let conn = Connection::open(&db.path).expect("open schema db");
            initialize_schema(&conn).expect("first schema initialization");
            initialize_schema(&conn).expect("second schema initialization is idempotent");
        }

        let (pool, _) = pool_with_reports(&db, 1);
        let redactor = brain_redactor();
        let input = brain_plan_input(
            "재시작 후에도 유지할 계획",
            vec![brain_step("영속성 확인", "in_progress", Some("bot-alpha"))],
        );
        let plan = pool
            .write_working_plan("grp:ops", &input, &redactor)
            .expect("write plan")
            .expect("plan row");
        pool.record_turn_digest(
            &TurnDigestInput {
                scope_key: "grp:ops".to_owned(),
                turn_ts: 42,
                user_summary: "재시작 전 검증 완료".to_owned(),
                tools: vec!["list_rooms".to_owned()],
                outcomes: vec!["ok:list_rooms".to_owned()],
            },
            &redactor,
        )
        .expect("record digest");
        let spill = pool
            .save_tool_spill(
                "grp:ops",
                "read_room_messages",
                "call-persist",
                " persistent spill ",
                &redactor,
            )
            .expect("save spill");
        drop(pool);

        let (reopened, _) = pool_with_reports(&db, 1);
        let reread = reopened
            .read_working_plan("grp:ops")
            .expect("read reopened plan")
            .expect("plan survives reopen");
        assert_eq!(reread.instance_id, plan.instance_id);
        assert_eq!(reread.revision, 1);
        assert_eq!(reread.steps[0].owner_bot_id.as_deref(), Some("bot-alpha"));
        let digests = reopened.recent_turn_digests("grp:ops").expect("digests");
        assert_eq!(digests.len(), 1);
        assert_eq!(digests[0].turn_ts, 42);
        let slice = reopened
            .read_tool_spill("grp:ops", &spill.spill_id, 0, 100)
            .expect("read reopened spill");
        assert_eq!(slice.content, " persistent spill ");
    }

    #[test]
    fn brain_memory_pool_clones_share_one_connection() {
        let (reports, callback) = report_capture();
        let pool = WorkSessionPool::new(":memory:", 1, callback).expect("memory pool");
        let clone = pool.clone();
        let redactor = brain_redactor();
        let input = brain_plan_input(
            "메모리 연결 공유",
            vec![brain_step("확인", "pending", None)],
        );
        let plan = clone
            .write_working_plan("direct:hubbot", &input, &redactor)
            .expect("write through clone")
            .expect("plan row");
        let reread = pool
            .read_working_plan("direct:hubbot")
            .expect("read through original")
            .expect("shared in-memory row");
        assert_eq!(reread.instance_id, plan.instance_id);
        assert!(reports.lock().expect("reports").is_empty());
    }

    #[test]
    fn working_plan_cas_create_update_clear_and_recreate_regressions() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);
        let redactor = brain_redactor();
        let scope = "task:42";
        let base = brain_plan_input(
            "CAS 계획",
            vec![brain_step("1단계", "in_progress", Some("bot-alpha"))],
        );

        let mut invalid_create = base.clone();
        invalid_create.expected_revision = Some(1);
        assert!(matches!(
            pool.write_working_plan(scope, &invalid_create, &redactor),
            Err(JobsError::StaleRevision(_))
        ));

        let created = pool
            .write_working_plan(scope, &base, &redactor)
            .expect("create")
            .expect("created plan");
        assert_eq!(created.revision, 1);
        assert!(!created.instance_id.is_empty());

        assert!(matches!(
            pool.write_working_plan(scope, &base, &redactor),
            Err(JobsError::StaleRevision(_))
        ));
        let mut stale_update = brain_plan_input(
            "덮어쓰기 시도",
            vec![brain_step("악의적 교체", "pending", None)],
        );
        stale_update.expected_instance_id = Some(created.instance_id.clone());
        stale_update.expected_revision = Some(99);
        assert!(matches!(
            pool.write_working_plan(scope, &stale_update, &redactor),
            Err(JobsError::StaleRevision(_))
        ));
        let unchanged = pool.read_working_plan(scope).expect("read").expect("plan");
        assert_eq!(unchanged.goal, "CAS 계획");
        assert_eq!(unchanged.revision, 1);

        let mut update = brain_plan_input(
            "CAS 계획 갱신",
            vec![brain_step("1단계 완료", "completed", Some("bot-alpha"))],
        );
        update.facts.push("검증됨".to_owned());
        let update = versioned(update, &created);
        let updated = pool
            .write_working_plan(scope, &update, &redactor)
            .expect("CAS update")
            .expect("updated plan");
        assert_eq!(updated.instance_id, created.instance_id);
        assert_eq!(updated.revision, 2);
        assert_eq!(updated.facts, vec!["검증됨"]);

        let mut stale_clear = WorkingPlanWrite {
            clear: true,
            expected_instance_id: Some(created.instance_id.clone()),
            expected_revision: Some(1),
            ..WorkingPlanWrite::default()
        };
        assert!(matches!(
            pool.write_working_plan(scope, &stale_clear, &redactor),
            Err(JobsError::StaleRevision(_))
        ));
        let correct_clear = WorkingPlanWrite {
            clear: true,
            expected_instance_id: Some(updated.instance_id.clone()),
            expected_revision: Some(updated.revision),
            ..WorkingPlanWrite::default()
        };
        assert!(
            pool.write_working_plan(scope, &correct_clear, &redactor)
                .expect("clear")
                .is_none()
        );
        assert!(pool.read_working_plan(scope).expect("read").is_none());

        let recreated = pool
            .write_working_plan(scope, &base, &redactor)
            .expect("recreate")
            .expect("recreated plan");
        assert_eq!(recreated.revision, 1);
        assert_ne!(recreated.instance_id, created.instance_id);

        stale_clear.expected_instance_id = Some(created.instance_id.clone());
        stale_clear.expected_revision = Some(2);
        assert!(matches!(
            pool.write_working_plan(scope, &stale_clear, &redactor),
            Err(JobsError::StaleRevision(_))
        ));
        let surviving = pool
            .read_working_plan(scope)
            .expect("read")
            .expect("new plan survives");
        assert_eq!(surviving.instance_id, recreated.instance_id);
        assert_eq!(surviving.revision, 1);
    }

    #[test]
    fn working_plan_validation_clipping_and_secret_redaction_reach_raw_sqlite_bytes() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);
        let redactor = brain_redactor();
        let long_goal = format!("목표 {BRAIN_TEST_SECRET} {}", "가".repeat(400));
        let long_step = format!("단계 {BRAIN_TEST_SECRET} {}", "나".repeat(220));
        let input = WorkingPlanWrite {
            goal: long_goal,
            phase: "blocked".to_owned(),
            blocked_reason: Some(format!("막힘 {BRAIN_TEST_SECRET}")),
            steps: vec![WorkingPlanStep {
                content: long_step,
                status: "blocked".to_owned(),
                owner_bot_id: Some("bot-alpha".to_owned()),
                evidence: Some(format!("근거 {BRAIN_TEST_SECRET}")),
            }],
            facts: vec![format!("사실 {BRAIN_TEST_SECRET}")],
            linked_mission_id: Some(77),
            clear: false,
            expected_instance_id: None,
            expected_revision: None,
        };
        let plan = pool
            .write_working_plan("approval:9", &input, &redactor)
            .expect("write redacted plan")
            .expect("plan row");
        assert!(plan.goal.chars().count() <= 300);
        assert!(plan.steps[0].content.chars().count() <= 160);
        assert!(!plan.goal.contains(BRAIN_TEST_SECRET));
        assert!(!plan.steps[0].content.contains(BRAIN_TEST_SECRET));
        assert!(
            !plan.steps[0]
                .evidence
                .as_deref()
                .unwrap_or_default()
                .contains(BRAIN_TEST_SECRET)
        );
        assert!(!plan.facts[0].contains(BRAIN_TEST_SECRET));
        assert!(plan.goal.contains("‹SECRET_"));
        drop(pool);

        let raw = std::fs::read(&db.path).expect("raw sqlite bytes");
        assert!(
            !raw.windows(BRAIN_TEST_SECRET.len())
                .any(|window| window == BRAIN_TEST_SECRET.as_bytes()),
            "raw SQLite bytes must not contain the opaque secret"
        );
        assert!(
            raw.windows("‹SECRET_".len())
                .any(|window| window == "‹SECRET_".as_bytes()),
            "redaction placeholder should be visible in persisted bytes"
        );

        let (pool, _) = pool_with_reports(&db, 1);
        let mut bad = brain_plan_input("bad", vec![brain_step("bad", "waiting", None)]);
        bad.phase = "bogus".to_owned();
        assert!(matches!(
            pool.write_working_plan("approval:9", &bad, &redactor),
            Err(JobsError::Validation(_))
        ));
    }

    #[test]
    fn working_plan_field_max_write_is_fitted_or_cleanly_rejected_without_hidden_tail() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);
        let redactor = brain_redactor();
        let steps = (0..MAX_WORKING_PLAN_STEPS)
            .map(|index| WorkingPlanStep {
                content: exact_chars(&format!("필드최대단계{index}-"), 160),
                status: "pending".to_owned(),
                owner_bot_id: Some(format!("bot-field-{index}")),
                evidence: Some(exact_chars(&format!("필드최대근거{index}-"), 240)),
            })
            .collect::<Vec<_>>();
        let mut input = brain_plan_input("placeholder", steps);
        input.goal = exact_chars("필드최대목표-", 300);
        input.blocked_reason = Some(exact_chars("필드최대차단사유-", 240));
        input.facts = (0..MAX_WORKING_PLAN_FACTS)
            .map(|index| exact_chars(&format!("필드최대사실{index}-"), 200))
            .collect();

        match pool.write_working_plan("grp:field-max", &input, &redactor) {
            Ok(Some(plan)) => {
                assert_eq!(plan.steps.len(), MAX_WORKING_PLAN_STEPS);
                assert!(
                    render_working_plan_block_untruncated(&plan).chars().count()
                        <= WORKING_PLAN_RENDER_CAP,
                    "the stored plan itself must fit before prompt rendering"
                );
                assert_stored_plan_has_no_hidden_tail(&plan);
            }
            Err(JobsError::Validation(error)) => {
                assert!(
                    error.contains("3500-char rendered plan cap"),
                    "rejection must be an explicit render-cap validation error: {error}"
                );
            }
            other => panic!("field-max plan write must either fit or fail validation: {other:?}"),
        }
    }

    #[test]
    fn realistic_ten_step_plan_with_facts_has_no_hidden_tail_after_write_fit() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);
        let redactor = brain_redactor();
        let steps = (0..10)
            .map(|index| WorkingPlanStep {
                content: exact_chars(&format!("현실적실행단계{index}-"), 140),
                status: if index == 0 { "in_progress" } else { "pending" }.to_owned(),
                owner_bot_id: Some(format!("bot-real-{index}")),
                evidence: Some(exact_chars(&format!("현실적근거{index}-"), 60)),
            })
            .collect::<Vec<_>>();
        let mut input = brain_plan_input(&exact_chars("현실적목표-", 120), steps);
        input.facts = (0..10)
            .map(|index| exact_chars(&format!("현실적사실{index}-"), 90))
            .collect();
        assert!(
            render_working_plan_block_untruncated(&plan_for_render(
                "grp:realistic-plan",
                "wp-realistic-fixture-instance-id",
                1,
                &input,
            ))
            .chars()
            .count()
                > WORKING_PLAN_RENDER_CAP,
            "fixture must exercise the previously silent render truncation path"
        );

        let plan = pool
            .write_working_plan("grp:realistic-plan", &input, &redactor)
            .expect("realistic plan must fit or this test must expose the validation failure")
            .expect("non-clear write returns a plan");
        assert_eq!(plan.steps.len(), 10);
        assert!(
            !plan.facts.is_empty(),
            "the realistic fixture should retain at least one fact after deterministic fitting"
        );
        assert!(
            render_working_plan_block_untruncated(&plan).chars().count() <= WORKING_PLAN_RENDER_CAP
        );
        assert_stored_plan_has_no_hidden_tail(&plan);
    }

    #[test]
    fn report_bound_plan_write_over_render_cap_is_cleanly_rejected() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);
        let redactor = brain_redactor();
        let scope = "grp:report-cap";
        let steps = (0..MAX_WORKING_PLAN_STEPS)
            .map(|index| WorkingPlanStep {
                content: exact_chars(&format!("보고초기단계{index}-"), 160),
                status: if index == 0 { "in_progress" } else { "pending" }.to_owned(),
                owner_bot_id: Some(if index == 0 {
                    "bot-alpha".to_owned()
                } else {
                    format!("bot-sibling-{index}")
                }),
                evidence: Some(exact_chars(&format!("보고초기근거{index}-"), 240)),
            })
            .collect::<Vec<_>>();
        let input = brain_plan_input(&exact_chars("보고초기목표-", 300), steps);
        let plan = pool
            .write_working_plan(scope, &input, &redactor)
            .expect("seed plan")
            .expect("seed plan row");
        let binding = pool
            .matching_report_plan_bindings("bot-alpha")
            .expect("bindings")
            .into_iter()
            .find(|binding| binding.scope_key == scope)
            .expect("unique alpha binding");

        let mut over_cap = brain_plan_input(&plan.goal, plan.steps.clone());
        over_cap.phase = plan.phase.clone();
        over_cap.blocked_reason = plan.blocked_reason.clone();
        over_cap.linked_mission_id = plan.linked_mission_id;
        over_cap.facts = plan
            .facts
            .iter()
            .cloned()
            .chain(
                (0..MAX_WORKING_PLAN_FACTS)
                    .map(|index| exact_chars(&format!("보고추가사실{index}-"), 200)),
            )
            .collect();
        assert!(
            render_working_plan_block_untruncated(&plan_for_render(
                scope,
                &plan.instance_id,
                plan.revision + 1,
                &over_cap,
            ))
            .chars()
            .count()
                > WORKING_PLAN_RENDER_CAP,
            "fixture must exceed the real untruncated render cap"
        );

        let error = pool
            .write_report_bound_plan(&binding, &over_cap, &redactor)
            .expect_err("over-cap report-bound write must be rejected");
        assert!(
            matches!(error, JobsError::Validation(ref message) if message.contains("3500-char rendered plan cap")),
            "expected clean render-cap validation error, got {error:?}"
        );
        let unchanged = pool
            .read_working_plan(scope)
            .expect("read unchanged plan")
            .expect("plan row");
        assert_eq!(unchanged.revision, plan.revision);
        assert_eq!(unchanged.facts, plan.facts);
    }

    #[test]
    fn report_bound_plan_write_is_step_scoped_and_rejects_sibling_metadata_or_clear() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);
        let redactor = brain_redactor();
        let scope = "grp:reconcile";
        let steps = vec![
            brain_step("알파 단계", "in_progress", Some("bot-alpha")),
            brain_step("베타 단계", "pending", Some("bot-beta")),
        ];
        let input = brain_plan_input("원자적 협업 계획", steps);
        let plan = pool
            .write_working_plan(scope, &input, &redactor)
            .expect("create")
            .expect("plan");
        let bindings = pool
            .matching_report_plan_bindings("bot-alpha")
            .expect("bindings");
        assert_eq!(bindings.len(), 1);
        let binding = bindings[0].clone();
        assert_eq!(binding.scope_key, scope);
        assert_eq!(binding.instance_id, plan.instance_id);
        assert_eq!(binding.revision, 1);
        assert_eq!(binding.step_idx, 0);

        let mut sibling_edit = brain_plan_input(&plan.goal, plan.steps.clone());
        sibling_edit.steps[1].status = "completed".to_owned();
        assert!(matches!(
            pool.write_report_bound_plan(&binding, &sibling_edit, &redactor),
            Err(JobsError::Validation(_))
        ));
        let mut metadata_edit = brain_plan_input("다른 목표", plan.steps.clone());
        assert!(matches!(
            pool.write_report_bound_plan(&binding, &metadata_edit, &redactor),
            Err(JobsError::Validation(_))
        ));
        metadata_edit.goal = plan.goal.clone();
        metadata_edit.clear = true;
        assert!(matches!(
            pool.write_report_bound_plan(&binding, &metadata_edit, &redactor),
            Err(JobsError::Validation(_))
        ));

        let mut allowed = brain_plan_input(&plan.goal, plan.steps.clone());
        allowed.steps[0].status = "completed".to_owned();
        allowed.steps[0].evidence = Some("보고 #501 확인".to_owned());
        allowed.facts = vec!["알파 단계가 보고 근거와 함께 완료됨".to_owned()];
        let written = pool
            .write_report_bound_plan(&binding, &allowed, &redactor)
            .expect("bound write");
        assert_eq!(written.revision, 2);
        assert_eq!(written.steps[0].status, "completed");
        assert_eq!(written.steps[0].evidence.as_deref(), Some("보고 #501 확인"));
        assert_eq!(
            written.steps[1], plan.steps[1],
            "sibling step must remain byte-identical"
        );
        assert_eq!(written.goal, plan.goal);

        assert!(matches!(
            pool.write_report_bound_plan(&binding, &allowed, &redactor),
            Err(JobsError::StaleRevision(_))
        ));
    }

    #[test]
    fn matching_report_plan_bindings_exposes_only_unique_unfinished_active_or_blocked_steps() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);
        let redactor = brain_redactor();
        for scope in ["grp:one", "grp:two"] {
            let input = brain_plan_input(
                "다중 방 계획",
                vec![brain_step("같은 봇 단계", "pending", Some("bot-alpha"))],
            );
            pool.write_working_plan(scope, &input, &redactor)
                .expect("write scope plan");
        }
        assert_eq!(
            pool.matching_report_plan_bindings("bot-alpha")
                .expect("bindings")
                .len(),
            2
        );

        let one = pool
            .read_working_plan("grp:one")
            .expect("read")
            .expect("plan one");
        let mut complete = brain_plan_input(&one.goal, one.steps.clone());
        complete.steps[0].status = "completed".to_owned();
        let complete = versioned(complete, &one);
        pool.write_working_plan("grp:one", &complete, &redactor)
            .expect("complete one");
        let remaining = pool
            .matching_report_plan_bindings("bot-alpha")
            .expect("remaining bindings");
        assert_eq!(remaining.len(), 1);
        assert_eq!(remaining[0].scope_key, "grp:two");

        let paused = brain_plan_input(
            "paused 계획",
            vec![brain_step("pause 단계", "pending", Some("bot-alpha"))],
        );
        let mut paused = paused;
        paused.phase = "paused".to_owned();
        pool.write_working_plan("grp:paused", &paused, &redactor)
            .expect("write paused");
        assert_eq!(
            pool.matching_report_plan_bindings("bot-alpha")
                .expect("bindings")
                .len(),
            1
        );
    }

    #[test]
    fn turn_digest_ring_buffer_is_bounded_scoped_ordered_and_redacted() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);
        let redactor = brain_redactor();
        for index in 0..8_i64 {
            pool.record_turn_digest(
                &TurnDigestInput {
                    scope_key: "grp:digest".to_owned(),
                    turn_ts: index + 1,
                    user_summary: format!("턴 {} {BRAIN_TEST_SECRET}", index + 1),
                    tools: vec![
                        format!("tool-{index}"),
                        format!("tool-{index}"),
                        format!("secret-{BRAIN_TEST_SECRET}"),
                    ],
                    outcomes: vec![
                        format!("ok:tool-{index}"),
                        format!("err:tool-{index} {BRAIN_TEST_SECRET}"),
                    ],
                },
                &redactor,
            )
            .expect("record digest");
        }
        for index in 0..2_i64 {
            pool.record_turn_digest(
                &TurnDigestInput {
                    scope_key: "grp:other".to_owned(),
                    turn_ts: 100 + index,
                    user_summary: format!("다른 방 {index}"),
                    tools: vec!["list_peers".to_owned()],
                    outcomes: vec!["ok:list_peers".to_owned()],
                },
                &redactor,
            )
            .expect("other digest");
        }

        let digests = pool.recent_turn_digests("grp:digest").expect("digests");
        assert_eq!(digests.len(), 6, "ring buffer must prune to six rows");
        assert_eq!(digests[0].turn_ts, 8, "newest digest first");
        assert_eq!(digests[5].turn_ts, 3, "oldest retained digest is turn 3");
        assert!(digests.windows(2).all(|pair| pair[0].id > pair[1].id));
        assert!(
            digests
                .iter()
                .all(|digest| !digest.user_summary.contains(BRAIN_TEST_SECRET))
        );
        assert!(digests.iter().all(|digest| {
            digest
                .outcomes
                .iter()
                .all(|outcome| !outcome.contains(BRAIN_TEST_SECRET))
        }));
        assert!(digests.iter().any(|digest| {
            digest
                .outcomes
                .iter()
                .any(|outcome| outcome.starts_with("err:"))
        }));
        assert!(digests.iter().any(|digest| {
            digest
                .outcomes
                .iter()
                .any(|outcome| outcome.starts_with("ok:"))
        }));
        assert_eq!(
            pool.recent_turn_digests("grp:other").expect("other").len(),
            2
        );
        let rendered = pool
            .render_turn_digests_context("grp:digest")
            .expect("render");
        assert!(rendered.chars().count() <= 2_400);
        assert!(rendered.contains("[최근 검증된 도구 증거"));
    }

    #[test]
    fn tool_spill_paging_pruning_scope_isolation_and_redaction_are_enforced() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);
        let redactor = brain_redactor();
        let large = format!("{}{}", "가".repeat(6_100), "TAILMARK");
        let spill = pool
            .save_tool_spill(
                "grp:spill",
                "read_room_messages",
                "call-large",
                &format!("{large} {BRAIN_TEST_SECRET}"),
                &redactor,
            )
            .expect("save spill");
        assert!(!spill.content.contains(BRAIN_TEST_SECRET));
        assert_eq!(spill.char_len as usize, spill.content.chars().count());

        let slice = pool
            .read_tool_spill("grp:spill", &spill.spill_id, 6_000, 1_000)
            .expect("paged read");
        assert!(slice.content.contains("TAILMARK"));
        assert_eq!(slice.next_offset, spill.char_len as usize);
        assert!(slice.content.chars().count() <= 1_000);
        let clamped = pool
            .read_tool_spill("grp:spill", &spill.spill_id, 0, 9_999)
            .expect("clamped read");
        assert_eq!(clamped.limit, 4_000);
        assert_eq!(clamped.content.chars().count(), 4_000);
        assert!(matches!(
            pool.read_tool_spill("grp:other", &spill.spill_id, 0, 100),
            Err(JobsError::MissingData(_))
        ));

        for index in 0..18 {
            pool.save_tool_spill(
                "grp:spill",
                "list_rooms",
                &format!("call-{index}"),
                &format!("small {index}"),
                &redactor,
            )
            .expect("save small spill");
        }
        pool.save_tool_spill("grp:other", "list_rooms", "other-call", "other", &redactor)
            .expect("save other scope");
        let count: i64 = {
            let conn = pool.inner.lock_db();
            conn.query_row(
                "SELECT COUNT(*) FROM hubbot_tool_spills WHERE scope_key = 'grp:spill'",
                [],
                |row| row.get(0),
            )
            .expect("count spills")
        };
        assert_eq!(count, 16, "each scope retains at most sixteen spills");
        let other_count: i64 = {
            let conn = pool.inner.lock_db();
            conn.query_row(
                "SELECT COUNT(*) FROM hubbot_tool_spills WHERE scope_key = 'grp:other'",
                [],
                |row| row.get(0),
            )
            .expect("count other spills")
        };
        assert_eq!(
            other_count, 1,
            "pruning one scope must not delete another scope"
        );
    }

    #[test]
    fn report_reconciliation_replay_is_idempotent_and_watermarks_survive_cross_bot_pruning() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);
        assert!(
            !pool
                .claim_report_reconciliation(0, "bot-alpha", "grp:reports")
                .expect("non-positive id")
        );
        assert!(
            !pool
                .claim_report_reconciliation(1, "  ", "grp:reports")
                .expect("blank bot")
        );
        assert!(
            pool.claim_report_reconciliation(1, "bot-alpha", "grp:reports")
                .expect("first claim")
        );
        assert!(
            !pool
                .claim_report_reconciliation(1, "bot-alpha", "grp:reports")
                .expect("same replay rejected")
        );
        assert!(
            !pool
                .claim_report_reconciliation(1, "bot-beta", "grp:reports")
                .expect("same report id cannot be reclaimed by another bot")
        );

        for report_id in 2..=202_i64 {
            assert!(
                pool.claim_report_reconciliation(report_id, "bot-beta", "grp:reports")
                    .expect("claim beta batch"),
                "new report id {report_id} should be claimed"
            );
        }
        assert!(
            !pool
                .claim_report_reconciliation(1, "bot-alpha", "grp:reports")
                .expect("evicted alpha replay must still be rejected")
        );
        assert!(
            !pool
                .claim_report_reconciliation(2, "bot-beta", "grp:reports")
                .expect("evicted beta replay must still be rejected")
        );
        assert!(
            pool.claim_report_reconciliation(203, "bot-alpha", "grp:reports")
                .expect("new alpha report after watermark remains claimable")
        );

        let conn = pool.inner.lock_db();
        let count: i64 = conn
            .query_row(
                "SELECT COUNT(*) FROM hubbot_report_reconciliations",
                [],
                |row| row.get(0),
            )
            .expect("count reconciliation rows");
        assert_eq!(count, 200, "retained reconciliation rows are bounded");
        let alpha_watermark: i64 = conn
            .query_row(
                "SELECT min_retained_report_id FROM hubbot_report_watermarks WHERE bot_id = 'bot-alpha'",
                [],
                |row| row.get(0),
            )
            .expect("alpha watermark");
        let beta_watermark: i64 = conn
            .query_row(
                "SELECT min_retained_report_id FROM hubbot_report_watermarks WHERE bot_id = 'bot-beta'",
                [],
                |row| row.get(0),
            )
            .expect("beta watermark");
        assert_eq!(alpha_watermark, 1);
        assert_eq!(beta_watermark, 3);
    }

    fn sample_usage_receipt() -> UsageReceipt {
        UsageReceipt {
            input_tokens: Some(11),
            output_tokens: Some(7),
            total_tokens: Some(18),
            tool_calls: 2,
            duration_ms: 321,
            provider: Some("openai".to_owned()),
            model: Some("test-model".to_owned()),
            cost_usd: None,
            cost_status: "unknown".to_owned(),
            cached_tokens: None,
        }
    }

    fn usage_column_names(conn: &Connection) -> HashSet<String> {
        let mut statement = conn
            .prepare("PRAGMA table_info(hubbot_jobs)")
            .expect("prepare table info");
        statement
            .query_map([], |row| row.get::<_, String>(1))
            .expect("query table info")
            .collect::<Result<HashSet<_>, _>>()
            .expect("collect table info")
    }

    fn assert_usage_columns_present(conn: &Connection) {
        let columns = usage_column_names(conn);
        for column in [
            "input_tokens",
            "output_tokens",
            "total_tokens",
            "tool_calls",
            "duration_ms",
            "provider",
            "model",
            "cost_usd",
            "cost_status",
        ] {
            assert!(columns.contains(column), "missing column {column}");
        }
    }

    fn create_populated_pre_s6_db(path: &std::path::Path, partial_columns: bool) -> i64 {
        let conn = Connection::open(path).expect("open pre-S6 db");
        conn.execute_batch(
            "CREATE TABLE hubbot_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id TEXT,
                title TEXT NOT NULL,
                prompt TEXT NOT NULL,
                kind TEXT NOT NULL CHECK(kind IN ('background','detached_turn','routine')),
                source_room_id TEXT,
                requested_by TEXT,
                allow_safe_outreach INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL CHECK(status IN ('queued','running','completed','failed','cancelled')),
                progress_detail TEXT,
                steering_notes_json TEXT NOT NULL DEFAULT '[]',
                result_summary TEXT,
                error TEXT,
                reply_message_id INTEGER,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT
            );
            CREATE INDEX idx_hubbot_jobs_status_id ON hubbot_jobs(status, id);
            CREATE INDEX idx_hubbot_jobs_batch_id ON hubbot_jobs(batch_id, id);
            CREATE INDEX idx_hubbot_jobs_created_at ON hubbot_jobs(created_at);",
        )
        .expect("create pre-S6 schema");
        if partial_columns {
            // Simulate an interrupted earlier upgrade: two of the nine receipt
            // columns exist, while the remaining seven still need individual
            // ADD COLUMN statements.
            conn.execute_batch(
                "ALTER TABLE hubbot_jobs ADD COLUMN input_tokens INTEGER;
                 ALTER TABLE hubbot_jobs ADD COLUMN cost_status TEXT;",
            )
            .expect("create partial upgrade state");
        }
        let now = format_time(Utc::now());
        conn.execute(
            "INSERT INTO hubbot_jobs (
                batch_id, title, prompt, kind, source_room_id, requested_by,
                allow_safe_outreach, status, progress_detail, steering_notes_json,
                result_summary, error, reply_message_id, created_at, started_at, finished_at
             ) VALUES (NULL, 'legacy job', 'legacy prompt', 'background', NULL, NULL,
                       0, 'completed', NULL, '[]', 'legacy result', NULL, NULL, ?, ?, ?)",
            params![now, now, now],
        )
        .expect("insert pre-S6 row");
        conn.last_insert_rowid()
    }

    fn assert_job_indexes_exist(conn: &Connection) {
        for index in [
            "idx_hubbot_jobs_status_id",
            "idx_hubbot_jobs_batch_id",
            "idx_hubbot_jobs_created_at",
        ] {
            let count: i64 = conn
                .query_row(
                    "SELECT COUNT(*) FROM sqlite_master WHERE type = 'index' AND name = ?",
                    params![index],
                    |row| row.get(0),
                )
                .expect("count index");
            assert_eq!(count, 1, "missing index {index}");
        }
    }

    #[test]
    fn compaction_and_handoff_persistence_round_trip() {
        let db = TestDb::new();
        let compaction_input = HubBotCompactionInput {
            scope_key: "job:77".to_owned(),
            job_id: Some(77),
            round_idx: 3,
            trigger: "overflow_retry".to_owned(),
            tokens_before: 12_000,
            tokens_after: 4_200,
            dropped_messages: 9,
            summary_preview: "요약 미리보기".to_owned(),
        };
        let handoff_input = HubBotHandoffInput {
            scope_key: "job:77".to_owned(),
            job_id: Some(77),
            handoff_depth: 1,
            trigger: "compaction_saturation".to_owned(),
            packet_json: json!({
                "goal": "원래 목표",
                "handoff_depth": 1,
                "trigger": "compaction_saturation"
            })
            .to_string(),
        };
        let (compaction_id, handoff_id) = {
            let (pool, _) = pool_with_reports(&db, 1);
            let redactor = SecretRedactor::default();
            let compaction = pool
                .record_token_compaction(&compaction_input, &redactor)
                .expect("insert compaction");
            let handoff = pool
                .record_handoff(&handoff_input, &redactor)
                .expect("insert handoff");
            assert_eq!(compaction.scope_key, "job:77");
            assert_eq!(compaction.job_id, Some(77));
            assert_eq!(compaction.round_idx, 3);
            assert_eq!(compaction.trigger, "overflow_retry");
            assert_eq!(compaction.tokens_before, 12_000);
            assert_eq!(compaction.tokens_after, 4_200);
            assert_eq!(compaction.dropped_messages, 9);
            assert_eq!(handoff.scope_key, "job:77");
            assert_eq!(handoff.job_id, Some(77));
            assert_eq!(handoff.handoff_depth, 1);
            assert_eq!(handoff.trigger, "compaction_saturation");
            (compaction.id, handoff.id)
        };

        let (reopened, _) = pool_with_reports(&db, 1);
        let compactions = reopened
            .recent_token_compactions("job:77", 10)
            .expect("query compactions");
        assert_eq!(compactions.len(), 1);
        assert_eq!(compactions[0].id, compaction_id);
        assert_eq!(compactions[0].summary_preview, "요약 미리보기");
        let handoffs = reopened
            .recent_handoffs("job:77", 10)
            .expect("query handoffs");
        assert_eq!(handoffs.len(), 1);
        assert_eq!(handoffs[0].id, handoff_id);
        let packet: serde_json::Value =
            serde_json::from_str(&handoffs[0].packet_json).expect("packet json");
        assert_eq!(packet["goal"], "원래 목표");
        assert_eq!(packet["trigger"], "compaction_saturation");
    }

    #[test]
    fn legacy_sqlite_upgrade_adds_compaction_and_handoff_tables_without_losing_jobs() {
        let db = TestDb::new();
        let legacy_id = create_populated_pre_s6_db(&db.path, false);
        {
            let conn = Connection::open(&db.path).expect("open legacy db");
            conn.execute_batch(
                "CREATE TABLE hubbot_compactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scope_key TEXT NOT NULL,
                    job_id INTEGER,
                    round_idx INTEGER NOT NULL,
                    trigger TEXT NOT NULL,
                    tokens_before INTEGER NOT NULL,
                    tokens_after INTEGER NOT NULL,
                    summary_preview TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );",
            )
            .expect("create pre-upgrade compaction table without dropped_messages");
        }

        let (pool, _) = pool_with_reports(&db, 1);
        let legacy = pool
            .get_job(legacy_id)
            .expect("read legacy job")
            .expect("legacy job present");
        assert_eq!(legacy.title, "legacy job");
        assert_eq!(legacy.result_summary.as_deref(), Some("legacy result"));

        {
            let conn = pool.inner.lock_db();
            for table in ["hubbot_compactions", "hubbot_handoffs"] {
                let count: i64 = conn
                    .query_row(
                        "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = ?",
                        params![table],
                        |row| row.get(0),
                    )
                    .expect("count table");
                assert_eq!(count, 1, "missing upgraded table {table}");
            }
            let columns = usage_column_names(&conn);
            assert!(columns.contains("cost_status"));
            let mut statement = conn
                .prepare("PRAGMA table_info(hubbot_compactions)")
                .expect("compaction table info");
            let compaction_columns = statement
                .query_map([], |row| row.get::<_, String>(1))
                .expect("compaction columns")
                .collect::<Result<HashSet<_>, _>>()
                .expect("collect compaction columns");
            assert!(compaction_columns.contains("dropped_messages"));
        }

        let redactor = SecretRedactor::default();
        pool.record_token_compaction(
            &HubBotCompactionInput {
                scope_key: "job:1".to_owned(),
                job_id: Some(legacy_id),
                round_idx: 0,
                trigger: "token_budget".to_owned(),
                tokens_before: 100,
                tokens_after: 50,
                dropped_messages: 2,
                summary_preview: "legacy upgrade summary".to_owned(),
            },
            &redactor,
        )
        .expect("compaction insert after upgrade");
        pool.record_handoff(
            &HubBotHandoffInput {
                scope_key: "job:1".to_owned(),
                job_id: Some(legacy_id),
                handoff_depth: 1,
                trigger: "round_exhaustion".to_owned(),
                packet_json: json!({"goal":"legacy upgrade handoff"}).to_string(),
            },
            &redactor,
        )
        .expect("handoff insert after upgrade");
        assert_eq!(
            pool.recent_token_compactions("job:1", 10)
                .expect("query upgraded compactions")
                .len(),
            1
        );
        assert_eq!(
            pool.recent_handoffs("job:1", 10)
                .expect("query upgraded handoffs")
                .len(),
            1
        );
    }

    #[test]
    fn sqlite_upgrade_gate_fresh_db_double_init_and_receipt_roundtrip() {
        let db = TestDb::new();
        {
            let (pool, _) = pool_with_reports(&db, 1);
            let conn = pool.inner.lock_db();
            assert_usage_columns_present(&conn);
            assert_job_indexes_exist(&conn);
        }

        let receipt = sample_usage_receipt();
        let job_id = {
            let (pool, _) = pool_with_reports(&db, 1);
            {
                let conn = pool.inner.lock_db();
                assert_usage_columns_present(&conn);
            }
            let job = pool
                .begin_sync_routine_job(HubBotJobInput::background("receipt", "prompt"))
                .expect("begin sync routine");
            let finished = pool
                .finish_sync_routine_job_with_receipt(
                    job.id,
                    true,
                    Some("done"),
                    None,
                    None,
                    Some(receipt.clone()),
                    None,
                )
                .expect("finish with receipt");
            assert_eq!(finished.receipt, Some(receipt.clone()));
            job.id
        };

        let (reopened, _) = pool_with_reports(&db, 1);
        let persisted = reopened
            .get_job(job_id)
            .expect("get reopened job")
            .expect("persisted job");
        assert_eq!(persisted.receipt, Some(receipt));
        let conn = reopened.inner.lock_db();
        assert_usage_columns_present(&conn);
        assert_job_indexes_exist(&conn);
    }

    fn sample_turn_trace() -> TurnTrace {
        TurnTrace {
            version: TurnTrace::VERSION,
            duration_ms: 42,
            cost_usd: Some(0.25),
            cost_status: "known".to_owned(),
            input_tokens: 100,
            output_tokens: 20,
            total_tokens: 120,
            cached_tokens: 64,
            llm_calls: 2,
            tool_calls: 3,
            error_count: 1,
            provider: Some("z.ai".to_owned()),
            model: Some("glm-5.3".to_owned()),
            actor_label: "job:9".to_owned(),
            goal: None,
            split_reason: None,
            spans: vec![TraceSpan {
                id: "s1".to_owned(),
                kind: "llm".to_owned(),
                label: "glm-5.3 · background · round 1".to_owned(),
                start_ms: 0,
                duration_ms: 12,
                status: "ok".to_owned(),
                summary: "in=100 out=20 cached=64".to_owned(),
                detail: Some("한국어 상세 로그".to_owned()),
                purpose: None,
                reason: None,
                target_peer: None,
                subtask_title: None,
            }],
        }
    }

    #[test]
    fn trace_json_persists_and_reads_back_through_finish_and_reopen() {
        let db = TestDb::new();
        let trace = sample_turn_trace();
        let job_id = {
            let (pool, _) = pool_with_reports(&db, 1);
            let job = pool
                .begin_sync_routine_job(HubBotJobInput::background("trace", "prompt"))
                .expect("begin sync routine");
            let finished = pool
                .finish_sync_routine_job_with_receipt(
                    job.id,
                    true,
                    Some("done with trace"),
                    None,
                    None,
                    Some(sample_usage_receipt()),
                    Some(trace.clone()),
                )
                .expect("finish with trace");
            assert_eq!(finished.trace, Some(trace.clone()));
            job.id
        };

        // The settled row reads back with the parsed trace after reopen.
        let (reopened, _) = pool_with_reports(&db, 1);
        let persisted = reopened
            .get_job(job_id)
            .expect("get reopened job")
            .expect("persisted job");
        assert_eq!(persisted.trace, Some(trace));

        // A job settled without a trace keeps the column NULL and the field
        // absent from the serialized record.
        let plain = reopened
            .begin_sync_routine_job(HubBotJobInput::background("no trace", "prompt"))
            .expect("begin plain job");
        let settled = reopened
            .finish_sync_routine_job_with_receipt(
                plain.id,
                true,
                Some("done"),
                None,
                None,
                None,
                None,
            )
            .expect("finish plain job");
        assert_eq!(settled.trace, None);
        let wire = serde_json::to_value(&settled).expect("serialize settled record");
        assert!(wire.get("trace").is_none());

        // Corrupt trace_json parses to None so GET /internal/jobs never breaks.
        {
            let conn = Connection::open(&db.path).expect("open corrupt db");
            conn.execute(
                "UPDATE hubbot_jobs SET trace_json = ? WHERE id = ?",
                params!["{not-json", job_id],
            )
            .expect("corrupt trace_json");
        }
        let damaged = reopened
            .get_job(job_id)
            .expect("get damaged job")
            .expect("damaged job");
        assert_eq!(damaged.trace, None);
        assert_eq!(damaged.result_summary.as_deref(), Some("done with trace"));
    }

    #[tokio::test]
    async fn settled_jobs_persist_executor_trace_json_on_success_and_failure() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);
        let success_trace = sample_turn_trace();
        let success_receipt = sample_usage_receipt();
        let failure_trace = sample_turn_trace();
        let failure_receipt = sample_usage_receipt();

        let success = pool
            .enqueue(
                HubBotJobInput::background("success", "prompt"),
                move |_job, _token, _rx| {
                    let trace = success_trace.clone();
                    let receipt = success_receipt.clone();
                    async move {
                        JobExecutionOutcome {
                            result: Ok("completed".to_owned()),
                            receipt: Some(receipt),
                            trace: Some(trace),
                            read_outside: false,
                            card: None,
                        }
                    }
                },
            )
            .expect("enqueue success");
        let failure = pool
            .enqueue(
                HubBotJobInput::background("failure", "prompt"),
                move |_job, _token, _rx| {
                    let trace = failure_trace.clone();
                    let receipt = failure_receipt.clone();
                    async move {
                        JobExecutionOutcome {
                            result: Err("failed after one billed round".to_owned()),
                            receipt: Some(receipt),
                            trace: Some(trace),
                            read_outside: false,
                            card: None,
                        }
                    }
                },
            )
            .expect("enqueue failure");

        wait_until(|| {
            pool.get_job(success.id)
                .ok()
                .flatten()
                .is_some_and(|job| job.status.is_terminal())
                && pool
                    .get_job(failure.id)
                    .ok()
                    .flatten()
                    .is_some_and(|job| job.status.is_terminal())
        })
        .await;

        // Both terminal paths persist the executor-supplied trace through
        // settle_job's trace_json column write.
        let success_row = pool
            .get_job(success.id)
            .expect("success row query")
            .expect("success row");
        assert_eq!(success_row.status, HubBotJobStatus::Completed);
        assert_eq!(success_row.trace, Some(sample_turn_trace()));
        let failure_row = pool
            .get_job(failure.id)
            .expect("failure row query")
            .expect("failure row");
        assert_eq!(failure_row.status, HubBotJobStatus::Failed);
        assert_eq!(failure_row.trace, Some(sample_turn_trace()));
    }

    #[test]
    fn sqlite_upgrade_gate_populated_pre_s6_db_preserves_legacy_rows_and_indexes() {
        let db = TestDb::new();
        let legacy_id = create_populated_pre_s6_db(&db.path, false);

        {
            let (pool, _) = pool_with_reports(&db, 1);
            let legacy = pool
                .get_job(legacy_id)
                .expect("read legacy")
                .expect("legacy row");
            assert_eq!(legacy.title, "legacy job");
            assert_eq!(legacy.result_summary.as_deref(), Some("legacy result"));
            assert_eq!(
                legacy.receipt, None,
                "all-NULL pre-S6 usage columns must never become fabricated zeros"
            );
            let conn = pool.inner.lock_db();
            assert_usage_columns_present(&conn);
            assert_job_indexes_exist(&conn);
        }

        // A second initialization must be a no-op rather than failing on an
        // already-existing column or disturbing the pre-S6 row.
        let (reopened, _) = pool_with_reports(&db, 1);
        let legacy = reopened
            .get_job(legacy_id)
            .expect("read legacy after double init")
            .expect("legacy row");
        assert_eq!(legacy.receipt, None);
        assert_eq!(legacy.status, HubBotJobStatus::Completed);

        let receipt = sample_usage_receipt();
        let new_job = reopened
            .begin_sync_routine_job(HubBotJobInput::background("new receipt", "prompt"))
            .expect("begin new job");
        reopened
            .finish_sync_routine_job_with_receipt(
                new_job.id,
                false,
                None,
                Some("partial failure"),
                None,
                Some(receipt.clone()),
                None,
            )
            .expect("finish new job");
        drop(reopened);

        let (final_pool, _) = pool_with_reports(&db, 1);
        let new_row = final_pool
            .get_job(new_job.id)
            .expect("read new row")
            .expect("new row");
        assert_eq!(new_row.receipt, Some(receipt));
        assert_eq!(new_row.status, HubBotJobStatus::Failed);
        let legacy_after_reopen = final_pool
            .get_job(legacy_id)
            .expect("read legacy after reopen")
            .expect("legacy row");
        assert_eq!(legacy_after_reopen.receipt, None);
    }

    #[test]
    fn sqlite_upgrade_gate_partially_upgraded_db_adds_only_missing_columns() {
        let db = TestDb::new();
        let legacy_id = create_populated_pre_s6_db(&db.path, true);

        {
            let (pool, _) = pool_with_reports(&db, 1);
            let conn = pool.inner.lock_db();
            assert_usage_columns_present(&conn);
        }
        let (reopened, _) = pool_with_reports(&db, 1);
        let legacy = reopened
            .get_job(legacy_id)
            .expect("read partial legacy")
            .expect("legacy row");
        assert_eq!(legacy.receipt, None);
        let conn = reopened.inner.lock_db();
        assert_usage_columns_present(&conn);
        assert_job_indexes_exist(&conn);
    }

    #[test]
    fn sync_routine_terminal_rows_are_never_overwritten_by_late_finish() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);
        let first_receipt = sample_usage_receipt();
        let mut second_receipt = sample_usage_receipt();
        second_receipt.total_tokens = Some(999);

        let job = pool
            .begin_sync_routine_job(HubBotJobInput::background("terminal", "prompt"))
            .expect("begin");
        let completed = pool
            .finish_sync_routine_job_with_receipt(
                job.id,
                true,
                Some("first terminal summary"),
                None,
                None,
                Some(first_receipt.clone()),
                None,
            )
            .expect("first finish");
        let late = pool
            .finish_sync_routine_job_with_receipt(
                job.id,
                false,
                None,
                Some("late failure must not overwrite"),
                None,
                Some(second_receipt),
                None,
            )
            .expect("late finish returns terminal row");
        assert_eq!(late.status, HubBotJobStatus::Completed);
        assert_eq!(
            late.result_summary.as_deref(),
            Some("first terminal summary")
        );
        assert_eq!(late.error, None);
        assert_eq!(late.receipt, Some(first_receipt));
        assert_eq!(late.finished_at, completed.finished_at);
    }

    #[test]
    fn sync_routine_cancelled_rows_keep_precedence_and_emit_no_second_report() {
        let db = TestDb::new();
        let (pool, captured) = pool_with_reports(&db, 1);
        let job = pool
            .begin_sync_routine_job(HubBotJobInput::background("cancelled", "prompt"))
            .expect("begin");
        let cancelled = pool
            .cancel_job(job.id, Some("operator cancellation"))
            .expect("cancel");
        assert_eq!(cancelled.status, HubBotJobStatus::Cancelled);
        let report_count_after_cancel = reports(&captured).len();

        let late = pool
            .finish_sync_routine_job_with_receipt(
                job.id,
                false,
                None,
                Some("late routine failure"),
                None,
                Some(sample_usage_receipt()),
                None,
            )
            .expect("late finish");
        assert_eq!(late.status, HubBotJobStatus::Cancelled);
        assert_eq!(late.error.as_deref(), Some("operator cancellation"));
        assert_eq!(
            late.receipt, None,
            "late receipt must not overwrite cancelled terminal row"
        );
        assert_eq!(
            reports(&captured).len(),
            report_count_after_cancel,
            "late synchronous finish must not emit a second chat report"
        );
    }

    #[test]
    fn sync_routine_receipt_cost_matrix_survives_persistence_normalized() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);

        for (status, cost, expected_cost) in [
            ("known", Some(0.0), Some(0.0)),
            ("known", Some(1.25), Some(1.25)),
            ("unknown", None, None),
            ("unknown", Some(0.0), None),
            ("unknown", Some(1.25), None),
            ("known", None, None),
        ] {
            let mut receipt = sample_usage_receipt();
            receipt.cost_status = status.to_owned();
            receipt.cost_usd = cost;
            let job = pool
                .begin_sync_routine_job(HubBotJobInput::background("cost matrix", "prompt"))
                .expect("begin cost matrix job");
            let finished = pool
                .finish_sync_routine_job_with_receipt(
                    job.id,
                    true,
                    Some("done"),
                    None,
                    None,
                    Some(receipt),
                    None,
                )
                .expect("finish cost matrix job");
            let persisted = finished.receipt.expect("persisted receipt");
            if let Some(expected) = expected_cost {
                assert_eq!(persisted.cost_status, "known");
                assert_eq!(persisted.cost_usd, Some(expected));
            } else {
                assert_eq!(persisted.cost_status, "unknown", "{status}/{cost:?}");
                assert_eq!(persisted.cost_usd, None, "{status}/{cost:?}");
            }
        }
    }

    #[tokio::test]
    async fn receipt_aware_executor_outcomes_persist_success_and_partial_failure_usage() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 2);
        let success_receipt = sample_usage_receipt();
        let success_receipt_executor = success_receipt.clone();
        let success = pool
            .enqueue(
                HubBotJobInput::background("receipt success", "prompt"),
                move |_job, _token, _rx| {
                    let receipt = success_receipt_executor.clone();
                    async move {
                        JobExecutionOutcome {
                            result: Ok("completed".to_owned()),
                            receipt: Some(receipt),
                            trace: None,
                            read_outside: false,
                            card: None,
                        }
                    }
                },
            )
            .expect("enqueue success");

        let mut failure_receipt = sample_usage_receipt();
        failure_receipt.total_tokens = Some(5);
        failure_receipt.tool_calls = 1;
        let failure_receipt_executor = failure_receipt.clone();
        let failure = pool
            .enqueue(
                HubBotJobInput::background("receipt failure", "prompt"),
                move |_job, _token, _rx| {
                    let receipt = failure_receipt_executor.clone();
                    async move {
                        JobExecutionOutcome {
                            result: Err("failed after one billed round".to_owned()),
                            receipt: Some(receipt),
                            trace: None,
                            read_outside: false,
                            card: None,
                        }
                    }
                },
            )
            .expect("enqueue failure");

        wait_until(|| {
            pool.get_job(success.id)
                .ok()
                .flatten()
                .is_some_and(|job| job.status.is_terminal())
                && pool
                    .get_job(failure.id)
                    .ok()
                    .flatten()
                    .is_some_and(|job| job.status.is_terminal())
        })
        .await;

        let success_row = pool
            .get_job(success.id)
            .expect("success row query")
            .expect("success row");
        assert_eq!(success_row.status, HubBotJobStatus::Completed);
        assert_eq!(success_row.receipt, Some(success_receipt));
        let failure_row = pool
            .get_job(failure.id)
            .expect("failure row query")
            .expect("failure row");
        assert_eq!(failure_row.status, HubBotJobStatus::Failed);
        assert_eq!(failure_row.receipt, Some(failure_receipt));
    }

    #[test]
    fn legacy_five_state_hubbot_jobs_migrates_to_allow_waiting_without_data_loss() {
        let db = TestDb::new();
        {
            let conn = Connection::open(&db.path).expect("open raw legacy db");
            conn.execute_batch(
                "CREATE TABLE hubbot_jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    batch_id TEXT,
                    title TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    kind TEXT NOT NULL CHECK(kind IN ('background','detached_turn','routine')),
                    source_room_id TEXT,
                    requested_by TEXT,
                    allow_safe_outreach INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL CHECK(status IN ('queued','running','completed','failed','cancelled')),
                    progress_detail TEXT,
                    steering_notes_json TEXT NOT NULL DEFAULT '[]',
                    result_summary TEXT,
                    error TEXT,
                    reply_message_id INTEGER,
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT
                );
                INSERT INTO hubbot_jobs (
                    id, title, prompt, kind, source_room_id, requested_by,
                    status, result_summary, created_at, started_at, finished_at
                ) VALUES (
                    42, 'legacy done', 'legacy prompt', 'background', 'direct:hubbot', 'human',
                    'completed', 'all done', '2026-12-20T09:00:00Z', '2026-12-20T09:00:01Z', '2026-12-20T09:01:00Z'
                );
                INSERT INTO hubbot_jobs (
                    id, title, prompt, kind, source_room_id, requested_by,
                    status, error, created_at, started_at, finished_at
                ) VALUES (
                    45, 'legacy failed', 'legacy prompt 2', 'detached_turn', 'grp:ops', 'human',
                    'failed', 'boom', '2026-12-20T10:00:00Z', '2026-12-20T10:00:01Z', '2026-12-20T10:02:00Z'
                );",
            )
            .expect("seed legacy schema and rows");
            // Legacy CHECK constraint rejects `'waiting'` before migration.
            assert!(
                conn.execute(
                    "UPDATE hubbot_jobs SET status = 'waiting' WHERE id = 42",
                    [],
                )
                .is_err()
            );
        }

        // First open migrates the table in place; second open is idempotent.
        let (pool, _) = pool_with_reports(&db, 2);
        let row42 = pool.get_job(42).expect("get 42").expect("row 42 preserved");
        assert_eq!(row42.title, "legacy done");
        assert_eq!(row42.status, HubBotJobStatus::Completed);
        assert_eq!(row42.result_summary.as_deref(), Some("all done"));

        let row45 = pool.get_job(45).expect("get 45").expect("row 45 preserved");
        assert_eq!(row45.title, "legacy failed");
        assert_eq!(row45.status, HubBotJobStatus::Failed);
        assert_eq!(row45.error.as_deref(), Some("boom"));

        // Migrated table accepts `'waiting'` and preserves AUTOINCREMENT sequence (> 45).
        {
            let conn = pool.lock_db();
            conn.execute(
                "INSERT INTO hubbot_jobs (
                    title, prompt, kind, source_room_id, requested_by,
                    status, created_at
                ) VALUES (
                    'waiting job', 'p', 'background', 'direct:hubbot', 'human',
                    'waiting', '2026-12-30T10:00:00Z'
                )",
                [],
            )
            .expect("migrated CHECK constraint accepts waiting");
            let new_id = conn.last_insert_rowid();
            assert!(
                new_id > 45,
                "AUTOINCREMENT sequence preserved: got {new_id}"
            );
        }
        drop(pool);

        let (pool_again, _) = pool_with_reports(&db, 2);
        let waiting = pool_again
            .list_jobs(Some(HubBotJobStatus::Waiting), 10)
            .expect("list waiting");
        assert_eq!(waiting.len(), 1);
        assert_eq!(waiting[0].title, "waiting job");
    }

    #[tokio::test]
    async fn unfinished_working_plan_transitions_job_to_waiting_and_resumes_same_row() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);
        let pool_turn1 = pool.clone();

        // Turn 1: writes a 5-step WorkingPlan with only step 1 completed, then returns Ok.
        let job = pool
            .enqueue(
                HubBotJobInput::background("5단계 목표", "5단계 작업 실행")
                    .from_room("direct:hubbot")
                    .requested_by("human"),
                move |job: HubBotJobRecord, _token: CancellationToken, _rx: SteeringReceiver| {
                    let pool = pool_turn1.clone();
                    async move {
                        let redactor = SecretRedactor::default();
                        let scope = format!("job:{}", job.id);
                        let plan = pool
                            .write_working_plan(
                                &scope,
                                &WorkingPlanWrite {
                                    goal: "5단계 목표".to_owned(),
                                    phase: "active".to_owned(),
                                    steps: vec![
                                        WorkingPlanStep {
                                            content: "1단계 수집".to_owned(),
                                            status: "completed".to_owned(),
                                            owner_bot_id: None,
                                            evidence: Some("수집 완료".to_owned()),
                                        },
                                        WorkingPlanStep {
                                            content: "2단계 초안".to_owned(),
                                            status: "in_progress".to_owned(),
                                            owner_bot_id: Some("bot-writer".to_owned()),
                                            evidence: None,
                                        },
                                        WorkingPlanStep {
                                            content: "3단계 검토".to_owned(),
                                            status: "pending".to_owned(),
                                            owner_bot_id: None,
                                            evidence: None,
                                        },
                                        WorkingPlanStep {
                                            content: "4단계 수정".to_owned(),
                                            status: "pending".to_owned(),
                                            owner_bot_id: None,
                                            evidence: None,
                                        },
                                        WorkingPlanStep {
                                            content: "5단계 배포".to_owned(),
                                            status: "pending".to_owned(),
                                            owner_bot_id: None,
                                            evidence: None,
                                        },
                                    ],
                                    ..WorkingPlanWrite::default()
                                },
                                &redactor,
                            )
                            .expect("write 5-step plan")
                            .expect("plan created");
                        pool.save_job_plan(job.id, &plan).expect("save card plan");
                        Ok("1단계를 끝내고 bot-writer에게 2단계를 요청했습니다.".to_owned())
                    }
                },
            )
            .expect("enqueue turn 1");

        wait_until(|| {
            pool.get_job(job.id)
                .ok()
                .flatten()
                .is_some_and(|row| row.status == HubBotJobStatus::Waiting)
        })
        .await;

        let paused = pool.get_job(job.id).expect("get").expect("row");
        assert_eq!(paused.status, HubBotJobStatus::Waiting);
        assert!(
            paused.finished_at.is_none(),
            "waiting job must not have finished_at"
        );
        assert!(
            paused.progress_detail.as_deref().is_some_and(
                |detail| detail.contains("2단계 대기") && detail.contains("bot-writer")
            ),
            "unexpected progress_detail: {:?}",
            paused.progress_detail
        );
        assert_eq!(
            pool.running_len(),
            0,
            "waiting job must release execution slot"
        );
        assert!(
            pool.work_ledger_summary(3).contains("[진행 대기]"),
            "work ledger should surface waiting jobs: {}",
            pool.work_ledger_summary(3)
        );

        // Concurrency slot is genuinely free (max_concurrent_jobs == 1): an unrelated job completes immediately.
        let other = pool
            .enqueue(
                HubBotJobInput::background("다른 방 작업", "단발 확인").from_room("grp:other"),
                |_job: HubBotJobRecord, _token: CancellationToken, _rx: SteeringReceiver| async {
                    Ok("완료".to_owned())
                },
            )
            .expect("enqueue unrelated job");
        wait_until(|| {
            pool.get_job(other.id)
                .ok()
                .flatten()
                .is_some_and(|row| row.status == HubBotJobStatus::Completed)
        })
        .await;

        // Restart recovery preserves `waiting` jobs untouched (never failed/re-queued).
        assert_eq!(pool.recover_interrupted_jobs().expect("recover"), 0);
        assert_eq!(
            pool.get_job(job.id).expect("get").expect("row").status,
            HubBotJobStatus::Waiting
        );

        // Turn 2: resumes the SAME job row, completes steps 2..4 (step 5 still pending) -> returns to Waiting.
        let pool_turn2 = pool.clone();
        pool.resume_waiting_job(
            job.id,
            Some("2~4단계 진행"),
            move |job: HubBotJobRecord, _token: CancellationToken, _rx: SteeringReceiver| {
                let pool = pool_turn2.clone();
                async move {
                    let redactor = SecretRedactor::default();
                    let scope = format!("job:{}", job.id);
                    let current = pool.read_working_plan(&scope).expect("read").expect("plan");
                    let mut steps = current.steps.clone();
                    for step in steps.iter_mut().take(4) {
                        step.status = "completed".to_owned();
                    }
                    let updated = pool
                        .write_working_plan(
                            &scope,
                            &WorkingPlanWrite {
                                goal: current.goal,
                                phase: "active".to_owned(),
                                steps,
                                expected_instance_id: Some(current.instance_id),
                                expected_revision: Some(current.revision),
                                ..WorkingPlanWrite::default()
                            },
                            &redactor,
                        )
                        .expect("update plan")
                        .expect("plan");
                    pool.save_job_plan(job.id, &updated)
                        .expect("save card plan");
                    Ok("2~4단계 완료, 5단계 배포 대기".to_owned())
                }
            },
        )
        .expect("resume turn 2");

        wait_until(|| {
            pool.get_job(job.id).ok().flatten().is_some_and(|row| {
                row.status == HubBotJobStatus::Waiting
                    && row
                        .progress_detail
                        .as_deref()
                        .is_some_and(|detail| detail.contains("5단계 대기"))
            })
        })
        .await;

        // Turn 3: resumes the SAME job row and completes step 5 -> now transitions to Completed!
        let pool_turn3 = pool.clone();
        pool.resume_waiting_job(
            job.id,
            Some("5단계 마무리"),
            move |job: HubBotJobRecord, _token: CancellationToken, _rx: SteeringReceiver| {
                let pool = pool_turn3.clone();
                async move {
                    let redactor = SecretRedactor::default();
                    let scope = format!("job:{}", job.id);
                    let current = pool.read_working_plan(&scope).expect("read").expect("plan");
                    let mut steps = current.steps.clone();
                    for step in &mut steps {
                        step.status = "completed".to_owned();
                    }
                    let updated = pool
                        .write_working_plan(
                            &scope,
                            &WorkingPlanWrite {
                                goal: current.goal,
                                phase: "complete".to_owned(),
                                steps,
                                expected_instance_id: Some(current.instance_id),
                                expected_revision: Some(current.revision),
                                ..WorkingPlanWrite::default()
                            },
                            &redactor,
                        )
                        .expect("complete plan")
                        .expect("plan");
                    pool.save_job_plan(job.id, &updated)
                        .expect("save card plan");
                    Ok("5단계 모두 완료했습니다.".to_owned())
                }
            },
        )
        .expect("resume turn 3");

        wait_until(|| {
            pool.get_job(job.id)
                .ok()
                .flatten()
                .is_some_and(|row| row.status == HubBotJobStatus::Completed)
        })
        .await;

        let done = pool.get_job(job.id).expect("get").expect("row");
        assert_eq!(done.id, job.id);
        assert_eq!(done.status, HubBotJobStatus::Completed);
        assert!(done.finished_at.is_some());
        assert_eq!(
            done.result_summary.as_deref(),
            Some("5단계 모두 완료했습니다.")
        );
        assert_eq!(done.steering_notes(), vec!["2~4단계 진행", "5단계 마무리"]);
    }

    #[test]
    fn transient_job_error_classifier_distinguishes_retryable_from_hard_failures() {
        for retryable in [
            "LLM provider error: HTTP 429 Too Many Requests",
            "LLM provider error: rate_limit_exceeded",
            "LLM turn timed out after 30000ms",
            "LLM provider error: HTTP 500 Internal Server Error",
            "LLM provider error: HTTP 502 Bad Gateway",
            "LLM provider error: HTTP 503 Service Unavailable",
            "LLM provider error: HTTP 504 Gateway Timeout",
            "LLM provider error: HTTP 529 overloaded",
            "broker returned HTTP 502: upstream gateway error",
            "broker request failed: connection refused",
            "connection reset by peer",
            "HTTP 408 Request Timeout",
        ] {
            assert!(
                is_transient_job_error(retryable),
                "expected transient error: {retryable}"
            );
        }

        for terminal in [
            "",
            "job cancelled",
            "LLM turn was cancelled",
            "작업이 취소되었습니다",
            "unsupported HubBot LLM provider: unknown",
            "invalid HubBot LLM configuration: missing api_key",
            "LLM config unavailable",
            "LLM provider error: HTTP 401 Unauthorized: invalid_api_key",
            "LLM provider error: HTTP 403 Forbidden",
            "LLM provider error: HTTP 400 Bad Request",
            "LLM provider error: HTTP 404 Not Found: model not found",
            "LLM provider error: HTTP 422 Unprocessable Entity",
            "unexpected internal logic bug",
            "job 15032 failed validation",
        ] {
            assert!(
                !is_transient_job_error(terminal),
                "expected non-transient error: {terminal}"
            );
        }
    }

    #[tokio::test]
    async fn transient_failure_on_unfinished_plan_preserves_waiting_until_cap_then_fails_terminally()
     {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);
        let pool_turn1 = pool.clone();

        // Turn 1 writes a 3-step plan (step 1 done, 2..3 pending) then hits a transient 503 error.
        let job = pool
            .enqueue(
                HubBotJobInput::background("다단계 점검", "3단계 점검 실행")
                    .from_room("direct:hubbot")
                    .requested_by("human"),
                move |job: HubBotJobRecord, _token: CancellationToken, _rx: SteeringReceiver| {
                    let pool = pool_turn1.clone();
                    async move {
                        let redactor = SecretRedactor::default();
                        let scope = format!("job:{}", job.id);
                        let plan = pool
                            .write_working_plan(
                                &scope,
                                &WorkingPlanWrite {
                                    goal: "3단계 점검".to_owned(),
                                    phase: "active".to_owned(),
                                    steps: vec![
                                        WorkingPlanStep {
                                            content: "1단계 완료".to_owned(),
                                            status: "completed".to_owned(),
                                            owner_bot_id: None,
                                            evidence: Some("ok".to_owned()),
                                        },
                                        WorkingPlanStep {
                                            content: "2단계 분석".to_owned(),
                                            status: "in_progress".to_owned(),
                                            owner_bot_id: None,
                                            evidence: None,
                                        },
                                        WorkingPlanStep {
                                            content: "3단계 보고".to_owned(),
                                            status: "pending".to_owned(),
                                            owner_bot_id: None,
                                            evidence: None,
                                        },
                                    ],
                                    ..WorkingPlanWrite::default()
                                },
                                &redactor,
                            )
                            .expect("write plan")
                            .expect("plan");
                        pool.save_job_plan(job.id, &plan).expect("save card plan");
                        Err("LLM provider error: HTTP 503 Service Unavailable".to_owned())
                    }
                },
            )
            .expect("enqueue");

        wait_until(|| {
            pool.get_job(job.id)
                .ok()
                .flatten()
                .is_some_and(|row| row.status == HubBotJobStatus::Waiting)
        })
        .await;

        let paused = pool.get_job(job.id).expect("get").expect("row");
        assert_eq!(paused.status, HubBotJobStatus::Waiting);
        assert!(paused.finished_at.is_none());
        assert_eq!(
            paused.error.as_deref(),
            Some("LLM provider error: HTTP 503 Service Unavailable")
        );
        assert!(
            paused.progress_detail.as_deref().is_some_and(
                |detail| detail.contains("일시적 오류") && detail.contains("2단계 대기")
            ),
            "unexpected progress_detail: {:?}",
            paused.progress_detail
        );
        assert_eq!(pool.recovery_attempts(job.id).expect("attempts"), 1);
        assert!(pool.pending_recovery_alerts().expect("alerts").is_empty());

        // Turn 2 resumes the SAME job_id and hits another transient error -> budget exhausted -> terminal Failed + alert!
        pool.resume_waiting_job(
            job.id,
            Some("재시도"),
            |_job: HubBotJobRecord, _token: CancellationToken, _rx: SteeringReceiver| async {
                Err("LLM turn timed out after 30000ms".to_owned())
            },
        )
        .expect("resume");

        wait_until(|| {
            pool.get_job(job.id)
                .ok()
                .flatten()
                .is_some_and(|row| row.status == HubBotJobStatus::Failed)
        })
        .await;

        let failed = pool.get_job(job.id).expect("get").expect("row");
        assert_eq!(failed.status, HubBotJobStatus::Failed);
        assert!(failed.finished_at.is_some());
        assert_eq!(
            failed.error.as_deref(),
            Some("LLM turn timed out after 30000ms")
        );
        let alerts = pool.pending_recovery_alerts().expect("alerts");
        assert_eq!(alerts.len(), 1);
        assert_eq!(alerts[0].id, job.id);
    }

    #[tokio::test]
    async fn non_transient_failure_on_unfinished_plan_fails_terminally_immediately() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);
        let pool_turn = pool.clone();

        let job = pool
            .enqueue(
                HubBotJobInput::background("인증 오류 테스트", "다단계 작업")
                    .from_room("direct:hubbot")
                    .requested_by("human"),
                move |job: HubBotJobRecord, _token: CancellationToken, _rx: SteeringReceiver| {
                    let pool = pool_turn.clone();
                    async move {
                        let redactor = SecretRedactor::default();
                        let scope = format!("job:{}", job.id);
                        let plan = pool
                            .write_working_plan(
                                &scope,
                                &WorkingPlanWrite {
                                    goal: "인증 테스트".to_owned(),
                                    phase: "active".to_owned(),
                                    steps: vec![WorkingPlanStep {
                                        content: "1단계 대기".to_owned(),
                                        status: "in_progress".to_owned(),
                                        owner_bot_id: None,
                                        evidence: None,
                                    }],
                                    ..WorkingPlanWrite::default()
                                },
                                &redactor,
                            )
                            .expect("write plan")
                            .expect("plan");
                        pool.save_job_plan(job.id, &plan).expect("save card plan");
                        Err("LLM provider error: HTTP 401 Unauthorized: invalid_api_key".to_owned())
                    }
                },
            )
            .expect("enqueue");

        wait_until(|| {
            pool.get_job(job.id)
                .ok()
                .flatten()
                .is_some_and(|row| row.status == HubBotJobStatus::Failed)
        })
        .await;

        let failed = pool.get_job(job.id).expect("get").expect("row");
        assert_eq!(failed.status, HubBotJobStatus::Failed);
        assert!(failed.finished_at.is_some());
        assert_eq!(pool.recovery_attempts(job.id).expect("attempts"), 0);
        let alerts = pool.pending_recovery_alerts().expect("alerts");
        assert_eq!(alerts.len(), 1);
        assert_eq!(alerts[0].id, job.id);
    }

    #[tokio::test]
    async fn detached_turn_with_unfinished_plan_or_resumed_flag_recovers_on_restart() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);
        let redactor = SecretRedactor::default();

        let (plain_id, plan_id, resumed_id, over_budget_id) = {
            let conn = pool.lock_db();
            let plain_id = insert_raw_job(
                &conn,
                "plain detached",
                "detached_turn",
                "running",
                None,
                Some("dead"),
                Some(1_000),
                Some(900),
                0,
            );
            let plan_id = insert_raw_job(
                &conn,
                "planned detached",
                "detached_turn",
                "running",
                None,
                Some("dead"),
                Some(1_000),
                Some(900),
                0,
            );
            let resumed_id = insert_raw_job(
                &conn,
                "resumed detached",
                "detached_turn",
                "running",
                None,
                Some("dead"),
                Some(1_000),
                Some(900),
                0,
            );
            conn.execute(
                "UPDATE hubbot_jobs SET resume_flags = ? WHERE id = ?",
                params![RESUME_FLAG_RESUMED_FROM_WAITING, resumed_id],
            )
            .expect("flag resumed");
            let over_budget_id = insert_raw_job(
                &conn,
                "over budget detached",
                "detached_turn",
                "running",
                None,
                Some("dead"),
                Some(1_000),
                Some(900),
                MAX_MULTI_STEP_RECOVERY_ATTEMPTS,
            );
            conn.execute(
                "UPDATE hubbot_jobs SET resume_flags = ? WHERE id = ?",
                params![RESUME_FLAG_RESUMED_FROM_WAITING, over_budget_id],
            )
            .expect("flag over_budget");
            insert_progress_row(&conn, plan_id, None).expect("progress row");
            (plain_id, plan_id, resumed_id, over_budget_id)
        };

        let plan = pool
            .write_working_plan(
                "task:212",
                &WorkingPlanWrite {
                    goal: "장기 목표".to_owned(),
                    phase: "active".to_owned(),
                    steps: vec![
                        WorkingPlanStep {
                            content: "1단계 완료".to_owned(),
                            status: "completed".to_owned(),
                            owner_bot_id: None,
                            evidence: None,
                        },
                        WorkingPlanStep {
                            content: "2단계 진행 중".to_owned(),
                            status: "in_progress".to_owned(),
                            owner_bot_id: None,
                            evidence: None,
                        },
                    ],
                    ..WorkingPlanWrite::default()
                },
                &redactor,
            )
            .expect("write plan")
            .expect("plan");
        pool.save_job_plan(plan_id, &plan).expect("save plan");
        drop(pool);

        // Simulated process restart: re-open pool on the same DB.
        let (restarted, _) = pool_with_reports(&db, 1);

        // Plain detached_turn still fails immediately without alert.
        let plain = restarted.get_job(plain_id).expect("get").expect("row");
        assert_eq!(plain.status, HubBotJobStatus::Failed);
        assert_eq!(plain.error.as_deref(), Some(INTERRUPTED_ERROR));

        // Detached turns with unfinished working plan OR RESUME_FLAG_RESUMED_FROM_WAITING are re-queued!
        let resumable_ids: Vec<i64> = restarted
            .resumable_jobs()
            .expect("resumable")
            .into_iter()
            .map(|job| job.id)
            .collect();
        assert_eq!(resumable_ids, vec![plan_id, resumed_id]);

        // Resumed detached_turn over budget fails terminally AND flags CEO recovery alert.
        let over = restarted
            .get_job(over_budget_id)
            .expect("get")
            .expect("row");
        assert_eq!(over.status, HubBotJobStatus::Failed);
        assert_eq!(over.error.as_deref(), Some(RESTART_BUDGET_EXHAUSTED_ERROR));
        let alert_ids: Vec<i64> = restarted
            .pending_recovery_alerts()
            .expect("alerts")
            .into_iter()
            .map(|job| job.id)
            .collect();
        assert_eq!(alert_ids, vec![over_budget_id]);
    }

    #[test]
    fn recover_expired_running_jobs_requeues_resumed_or_planned_detached_turn() {
        let db = TestDb::new();
        let conn = Connection::open(&db.path).expect("open");
        initialize_schema(&conn).expect("schema");
        let plain_id = insert_raw_job(
            &conn,
            "plain detached",
            "detached_turn",
            "running",
            None,
            Some("dead-worker"),
            Some(1_000),
            Some(900),
            0,
        );
        let resumed_id = insert_raw_job(
            &conn,
            "resumed detached",
            "detached_turn",
            "running",
            None,
            Some("dead-worker"),
            Some(1_000),
            Some(900),
            0,
        );
        conn.execute(
            "UPDATE hubbot_jobs SET resume_flags = ? WHERE id = ?",
            params![RESUME_FLAG_RESUMED_FROM_WAITING, resumed_id],
        )
        .expect("set resumed flag");
        let over_budget_id = insert_raw_job(
            &conn,
            "resumed over budget",
            "detached_turn",
            "running",
            None,
            Some("dead-worker"),
            Some(1_000),
            Some(900),
            MAX_MULTI_STEP_RECOVERY_ATTEMPTS,
        );
        conn.execute(
            "UPDATE hubbot_jobs SET resume_flags = ? WHERE id = ?",
            params![RESUME_FLAG_RESUMED_FROM_WAITING, over_budget_id],
        )
        .expect("set over-budget resumed flag");

        let outcome = recover_expired_running_jobs(&conn, 2_000, DEFAULT_MAX_RECOVERY_ATTEMPTS)
            .expect("recover expired");
        assert_eq!(outcome.requeued_job_ids, vec![resumed_id]);
        assert_eq!(outcome.failed_job_ids, vec![plain_id, over_budget_id]);

        assert_eq!(
            lease_columns(&conn, plain_id).error.as_deref(),
            Some(LEASE_EXPIRED_NON_REQUEUEABLE_ERROR)
        );
        let resumed_row = lease_columns(&conn, resumed_id);
        assert_eq!(resumed_row.status, "queued");
        assert_eq!(resumed_row.recovery_attempts, 1);
        assert_eq!(
            lease_columns(&conn, over_budget_id).error.as_deref(),
            Some(LEASE_EXPIRED_BUDGET_EXHAUSTED_ERROR)
        );
    }

    #[tokio::test]
    async fn completing_plan_out_of_band_flushes_waiting_batch_report() {
        let db = TestDb::new();
        let (pool, reports) = pool_with_reports(&db, 2);
        let pool_for_job = pool.clone();

        let job = pool
            .enqueue(
                HubBotJobInput::background("배치 다단계", "2단계 작업")
                    .in_batch("batch-plan-sync")
                    .from_room("direct:hubbot")
                    .requested_by("human"),
                move |job: HubBotJobRecord, _token: CancellationToken, _rx: SteeringReceiver| {
                    let pool = pool_for_job.clone();
                    async move {
                        let redactor = SecretRedactor::default();
                        let scope = format!("job:{}", job.id);
                        let plan = pool
                            .write_working_plan(
                                &scope,
                                &WorkingPlanWrite {
                                    goal: "배치 목표".to_owned(),
                                    phase: "active".to_owned(),
                                    steps: vec![
                                        WorkingPlanStep {
                                            content: "1단계".to_owned(),
                                            status: "completed".to_owned(),
                                            owner_bot_id: None,
                                            evidence: None,
                                        },
                                        WorkingPlanStep {
                                            content: "2단계".to_owned(),
                                            status: "pending".to_owned(),
                                            owner_bot_id: None,
                                            evidence: None,
                                        },
                                    ],
                                    ..WorkingPlanWrite::default()
                                },
                                &redactor,
                            )
                            .expect("write")
                            .expect("plan");
                        pool.save_job_plan(job.id, &plan).expect("save");
                        Ok("1단계 완료".to_owned())
                    }
                },
            )
            .expect("enqueue");

        wait_until(|| {
            pool.get_job(job.id)
                .ok()
                .flatten()
                .is_some_and(|row| row.status == HubBotJobStatus::Waiting)
        })
        .await;
        // Waiting batched job must NEVER emit a premature batch report.
        assert!(reports.lock().unwrap().is_empty());

        // Completing the linked plan out-of-band closes the waiting job AND flushes its batch report!
        let scope = format!("job:{}", job.id);
        let plan = pool.read_working_plan(&scope).expect("read").expect("plan");
        pool.write_working_plan(
            &scope,
            &WorkingPlanWrite {
                goal: plan.goal,
                phase: "complete".to_owned(),
                steps: plan
                    .steps
                    .into_iter()
                    .map(|mut step| {
                        step.status = "completed".to_owned();
                        step
                    })
                    .collect(),
                expected_instance_id: Some(plan.instance_id),
                expected_revision: Some(plan.revision),
                ..WorkingPlanWrite::default()
            },
            &SecretRedactor::default(),
        )
        .expect("complete plan");

        let finished = pool.get_job(job.id).expect("get").expect("row");
        assert_eq!(finished.status, HubBotJobStatus::Completed);
        assert!(finished.finished_at.is_some());
        let emitted = reports.lock().unwrap();
        assert_eq!(emitted.len(), 1);
        assert_eq!(emitted[0].batch_id.as_deref(), Some("batch-plan-sync"));
    }

    #[tokio::test]
    async fn recover_expired_running_jobs_is_picked_up_by_resumable_jobs_without_double_charging() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);

        let job_id = {
            let conn = pool.lock_db();
            let id = insert_raw_job(
                &conn,
                "lease-expired resumed detached",
                "detached_turn",
                "running",
                None,
                Some("dead-worker"),
                Some(1_000),
                Some(900),
                0,
            );
            conn.execute(
                "UPDATE hubbot_jobs SET resume_flags = ? WHERE id = ?",
                params![RESUME_FLAG_RESUMED_FROM_WAITING, id],
            )
            .expect("flag resumed");
            let outcome = recover_expired_running_jobs(&conn, 2_000, DEFAULT_MAX_RECOVERY_ATTEMPTS)
                .expect("recover expired");
            assert_eq!(outcome.requeued_job_ids, vec![id]);
            id
        };

        // P505-B2: lease-expired job MUST appear in `resumable_jobs()` immediately!
        let resumable_ids: Vec<i64> = pool
            .resumable_jobs()
            .expect("resumable")
            .into_iter()
            .map(|job| job.id)
            .collect();
        assert_eq!(resumable_ids, vec![job_id]);
        assert_eq!(pool.recovery_attempts(job_id).expect("attempts"), 1);

        // Even if a process restart happens before dispatch, `recover_interrupted_jobs`
        // preserves the already-charged queued row without double-charging or killing it.
        drop(pool);
        let (restarted, _) = pool_with_reports(&db, 1);
        assert_eq!(
            restarted
                .resumable_jobs()
                .expect("resumable after restart")
                .into_iter()
                .map(|job| job.id)
                .collect::<Vec<_>>(),
            vec![job_id]
        );
        assert_eq!(restarted.recovery_attempts(job_id).expect("attempts"), 1);

        // Dispatching the recovered job runs it to completion without double-charging `recovery_attempts`!
        restarted.resume_job(
            job_id,
            |_job: HubBotJobRecord, _token: CancellationToken, _rx: SteeringReceiver| async {
                Ok("복구 후 완료".to_owned())
            },
        );
        wait_until(|| {
            restarted
                .get_job(job_id)
                .ok()
                .flatten()
                .is_some_and(|row| row.status == HubBotJobStatus::Completed)
        })
        .await;
        assert_eq!(
            restarted.recovery_attempts(job_id).expect("attempts"),
            1,
            "dispatching a lease-recovered job must NOT double-charge recovery_attempts"
        );
    }

    #[tokio::test]
    async fn multi_step_resume_accumulates_usage_receipts_across_steps() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);
        let pool_step1 = pool.clone();

        let job = pool
            .enqueue(
                HubBotJobInput::background("누적 사용량", "2단계 작업")
                    .from_room("direct:hubbot")
                    .requested_by("human"),
                move |job: HubBotJobRecord, _token: CancellationToken, _rx: SteeringReceiver| {
                    let pool = pool_step1.clone();
                    async move {
                        let redactor = SecretRedactor::default();
                        let scope = format!("job:{}", job.id);
                        let plan = pool
                            .write_working_plan(
                                &scope,
                                &WorkingPlanWrite {
                                    goal: "누적 사용량".to_owned(),
                                    phase: "active".to_owned(),
                                    steps: vec![
                                        WorkingPlanStep {
                                            content: "1단계".to_owned(),
                                            status: "completed".to_owned(),
                                            owner_bot_id: None,
                                            evidence: None,
                                        },
                                        WorkingPlanStep {
                                            content: "2단계".to_owned(),
                                            status: "pending".to_owned(),
                                            owner_bot_id: None,
                                            evidence: None,
                                        },
                                    ],
                                    ..WorkingPlanWrite::default()
                                },
                                &redactor,
                            )
                            .expect("write")
                            .expect("plan");
                        pool.save_job_plan(job.id, &plan).expect("save");
                        JobExecutionOutcome {
                            result: Ok("1단계 완료".to_owned()),
                            receipt: Some(UsageReceipt {
                                input_tokens: Some(100),
                                output_tokens: Some(40),
                                total_tokens: Some(140),
                                tool_calls: 2,
                                duration_ms: 500,
                                provider: Some("openai".to_owned()),
                                model: Some("gpt-5".to_owned()),
                                cost_usd: Some(0.01),
                                cost_status: "known".to_owned(),
                                cached_tokens: None,
                            }),
                            trace: None,
                            read_outside: false,
                            card: None,
                        }
                    }
                },
            )
            .expect("enqueue");

        wait_until(|| {
            pool.get_job(job.id)
                .ok()
                .flatten()
                .is_some_and(|row| row.status == HubBotJobStatus::Waiting)
        })
        .await;

        let pool_step2 = pool.clone();
        pool.resume_waiting_job(
            job.id,
            Some("2단계 마무리"),
            move |job: HubBotJobRecord, _token: CancellationToken, _rx: SteeringReceiver| {
                let pool = pool_step2.clone();
                async move {
                    let redactor = SecretRedactor::default();
                    let scope = format!("job:{}", job.id);
                    let current = pool.read_working_plan(&scope).expect("read").expect("plan");
                    let steps = current
                        .steps
                        .into_iter()
                        .map(|mut step| {
                            step.status = "completed".to_owned();
                            step
                        })
                        .collect();
                    let updated = pool
                        .write_working_plan(
                            &scope,
                            &WorkingPlanWrite {
                                goal: current.goal,
                                phase: "complete".to_owned(),
                                steps,
                                expected_instance_id: Some(current.instance_id),
                                expected_revision: Some(current.revision),
                                ..WorkingPlanWrite::default()
                            },
                            &redactor,
                        )
                        .expect("complete")
                        .expect("plan");
                    pool.save_job_plan(job.id, &updated).expect("save");
                    JobExecutionOutcome {
                        result: Ok("2단계 완료".to_owned()),
                        receipt: Some(UsageReceipt {
                            input_tokens: Some(250),
                            output_tokens: Some(60),
                            total_tokens: Some(310),
                            tool_calls: 3,
                            duration_ms: 800,
                            provider: Some("openai".to_owned()),
                            model: Some("gpt-5".to_owned()),
                            cost_usd: Some(0.025),
                            cost_status: "known".to_owned(),
                            cached_tokens: None,
                        }),
                        trace: None,
                        read_outside: false,
                        card: None,
                    }
                }
            },
        )
        .expect("resume");

        wait_until(|| {
            pool.get_job(job.id)
                .ok()
                .flatten()
                .is_some_and(|row| row.status == HubBotJobStatus::Completed)
        })
        .await;

        let done = pool.get_job(job.id).expect("get").expect("row");
        let receipt = done.receipt.expect("accumulated receipt");
        assert_eq!(receipt.input_tokens, Some(350));
        assert_eq!(receipt.output_tokens, Some(100));
        assert_eq!(receipt.total_tokens, Some(450));
        assert_eq!(receipt.tool_calls, 5);
        assert_eq!(receipt.duration_ms, 1300);
        assert!((receipt.cost_usd.unwrap() - 0.035).abs() < 1e-9);
    }

    /// Durable pending-inbox lifecycle at the pool level (PR #505 fix):
    /// staging is idempotent against redelivery, the `waiting -> queued`
    /// attach lands atomically with the resume payload, rows only become
    /// `applied` AFTER the consuming turn settles, the resume intent is
    /// cleared on settle, and stranded `queued` rows close on reconcile.
    #[tokio::test]
    async fn pending_report_inbox_stages_once_attaches_atomically_and_applies_after_settlement() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 2);

        // Turn 1: a 2-step plan with step 1 done settles the job into waiting.
        let pool_turn1 = pool.clone();
        let job = pool
            .enqueue(
                HubBotJobInput::background("수명 주기 목표", "수명 주기 작업 실행")
                    .from_room("direct:hubbot")
                    .requested_by("human"),
                move |job: HubBotJobRecord, _token: CancellationToken, _rx: SteeringReceiver| {
                    let pool = pool_turn1.clone();
                    async move {
                        let redactor = SecretRedactor::default();
                        let scope = format!("job:{}", job.id);
                        let plan = pool
                            .write_working_plan(
                                &scope,
                                &WorkingPlanWrite {
                                    goal: "수명 주기 목표".to_owned(),
                                    phase: "active".to_owned(),
                                    steps: vec![
                                        WorkingPlanStep {
                                            content: "1단계 수집".to_owned(),
                                            status: "completed".to_owned(),
                                            owner_bot_id: None,
                                            evidence: Some("수집 완료".to_owned()),
                                        },
                                        WorkingPlanStep {
                                            content: "2단계 초안".to_owned(),
                                            status: "in_progress".to_owned(),
                                            owner_bot_id: Some("bot-writer".to_owned()),
                                            evidence: None,
                                        },
                                    ],
                                    ..WorkingPlanWrite::default()
                                },
                                &redactor,
                            )
                            .expect("write plan")
                            .expect("plan created");
                        pool.save_job_plan(job.id, &plan).expect("link plan");
                        Ok("1단계 완료, bot-writer 보고 대기".to_owned())
                    }
                },
            )
            .expect("enqueue turn 1");
        wait_until(|| {
            pool.get_job(job.id)
                .ok()
                .flatten()
                .is_some_and(|row| row.status == HubBotJobStatus::Waiting)
        })
        .await;

        // Durable claim: first stage persists the payload, redelivery of the
        // same report key is a dedupe no-op, and the row stays drainable.
        let attachments = serde_json::to_string(&[serde_json::json!({
            "name": "report.md",
            "mime": "text/markdown",
            "size": 12_u64,
        })])
        .expect("serialize attachments");
        let row = PendingReportInboxRow {
            report_key: PendingReportInboxRow::report_key("bot-writer", 701),
            bot_id: "bot-writer".to_owned(),
            bot_name: "Bot Writer".to_owned(),
            room_id: Some("direct:bot-writer".to_owned()),
            origin_room_id: Some("direct:hubbot".to_owned()),
            origin_room_resolved: true,
            origin_outreach_id: None,
            goal_scope_key: Some("direct:hubbot".to_owned()),
            goal_instance_id: None,
            target_job_id: None,
            report_message_id: 701,
            text: "2단계 초안을 보냅니다".to_owned(),
            attachments_json: attachments,
            file_report_ids_json: "[701]".to_owned(),
            followup_prompt: None,
            report_context_json: None,
            status: "pending".to_owned(),
            created_at_ms: 1,
            updated_at_ms: 1,
            applied_at_ms: None,
        };
        assert_eq!(
            pool.stage_pending_report(&row).expect("stage"),
            StagePendingOutcome::Inserted(row.report_key.clone()),
            "first claim must persist the report payload"
        );
        assert_eq!(
            pool.stage_pending_report(&row).expect("re-stage"),
            StagePendingOutcome::Duplicate {
                status: "pending".to_owned()
            },
            "redelivery of the same report key must be a no-op"
        );
        let drainable = pool.drainable_pending_reports().expect("drainable");
        assert_eq!(drainable.len(), 1);
        assert_eq!(drainable[0].report_key, row.report_key);
        assert!(drainable[0].attachments_json.contains("report.md"));
        assert_eq!(drainable[0].file_report_ids_json, "[701]");

        // The waiting -> queued transition attaches the claimed row and the
        // follow-up prompt atomically with the resume payload.
        let payload = PendingResumePayload {
            turn_prompt_override: Some("[봇 보고 통합 분석] 2단계 초안".to_owned()),
            is_bot_report_child: true,
            inbox_report_keys: vec![row.report_key.clone()],
            ..PendingResumePayload::default()
        };
        let pool_turn2 = pool.clone();
        let job_id = job.id;
        pool.resume_waiting_job_with_payload(
            job.id,
            Some("보고 반영"),
            Some(&payload),
            move |job: HubBotJobRecord, _token: CancellationToken, _rx: SteeringReceiver| {
                let pool = pool_turn2.clone();
                async move {
                    let redactor = SecretRedactor::default();
                    let scope = format!("job:{}", job.id);
                    let current = pool.read_working_plan(&scope).expect("read").expect("plan");
                    let steps = current
                        .steps
                        .into_iter()
                        .map(|mut step| {
                            step.status = "completed".to_owned();
                            step
                        })
                        .collect();
                    let updated = pool
                        .write_working_plan(
                            &scope,
                            &WorkingPlanWrite {
                                goal: current.goal,
                                phase: "complete".to_owned(),
                                steps,
                                expected_instance_id: Some(current.instance_id),
                                expected_revision: Some(current.revision),
                                ..WorkingPlanWrite::default()
                            },
                            &redactor,
                        )
                        .expect("complete plan")
                        .expect("plan");
                    pool.save_job_plan(job.id, &updated).expect("save");
                    Ok("보고 반영 완료".to_owned())
                }
            },
        )
        .expect("resume with payload");
        {
            let conn = pool.lock_db();
            let (status, target, followup): (String, Option<i64>, Option<String>) = conn
                .query_row(
                    "SELECT status, target_job_id, followup_prompt
                     FROM hubbot_pending_report_inbox WHERE report_key = ?",
                    params![row.report_key],
                    |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
                )
                .expect("attached inbox row");
            assert_eq!(status, "queued", "attach lands with the queued transition");
            assert_eq!(target, Some(job_id));
            assert!(
                followup
                    .as_deref()
                    .is_some_and(|prompt| prompt.contains("봇 보고")),
                "follow-up prompt persisted with the attach: {followup:?}"
            );
        }
        wait_until(|| {
            pool.get_job(job.id)
                .ok()
                .flatten()
                .is_some_and(|row| row.status == HubBotJobStatus::Completed)
        })
        .await;

        // Applied strictly AFTER settlement; the resume intent is cleared.
        {
            let conn = pool.lock_db();
            let (status, applied_at): (String, Option<i64>) = conn
                .query_row(
                    "SELECT status, applied_at_ms FROM hubbot_pending_report_inbox
                     WHERE report_key = ?",
                    params![row.report_key],
                    |row| Ok((row.get(0)?, row.get(1)?)),
                )
                .expect("applied inbox row");
            assert_eq!(status, "applied");
            assert!(applied_at.is_some(), "applied_at recorded at settlement");
            let resume_json: Option<String> = conn
                .query_row(
                    "SELECT pending_resume_json FROM hubbot_jobs WHERE id = ?",
                    params![job.id],
                    |row| row.get(0),
                )
                .expect("read resume payload");
            assert!(
                resume_json.is_none(),
                "settled turn clears the durable resume intent"
            );
        }

        // Stranded queued rows never close as `applied` from job status
        // alone: a target job that no longer exists cannot confirm
        // execution, so the row closes explicitly `unapplied` (PR #505).
        {
            let conn = pool.lock_db();
            conn.execute(
                "UPDATE hubbot_pending_report_inbox
                 SET status = 'queued', target_job_id = 999, updated_at_ms = 2
                 WHERE report_key = ?",
                params![row.report_key],
            )
            .expect("strand the row");
        }
        assert_eq!(
            pool.reconcile_stranded_queued_reports().expect("reconcile"),
            1,
            "stranded queued row closes"
        );
        {
            let conn = pool.lock_db();
            let (status, applied_at, reason): (String, Option<i64>, Option<String>) = conn
                .query_row(
                    "SELECT status, applied_at_ms, unapplied_reason
                     FROM hubbot_pending_report_inbox WHERE report_key = ?",
                    params![row.report_key],
                    |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
                )
                .expect("reconciled inbox row");
            assert_eq!(status, "unapplied");
            assert!(applied_at.is_none());
            assert!(
                reason
                    .as_deref()
                    .is_some_and(|reason| reason.contains("999")),
                "missing-target reason preserved for inspection: {reason:?}"
            );
        }
    }

    // ---- PR #505 strict applied/unapplied settlement regression tests ----

    /// A minimal staged pending-inbox row for one bot report.
    fn staged_inbox_row(bot_id: &str, report_message_id: i64) -> PendingReportInboxRow {
        PendingReportInboxRow {
            report_key: PendingReportInboxRow::report_key(bot_id, report_message_id),
            bot_id: bot_id.to_owned(),
            bot_name: format!("Bot {bot_id}"),
            room_id: Some(format!("direct:{bot_id}")),
            origin_room_id: Some("direct:hubbot".to_owned()),
            origin_room_resolved: true,
            origin_outreach_id: None,
            goal_scope_key: Some("direct:hubbot".to_owned()),
            goal_instance_id: None,
            target_job_id: None,
            report_message_id,
            text: format!("{report_message_id}번 보고 내용"),
            attachments_json: "[]".to_owned(),
            file_report_ids_json: "[]".to_owned(),
            followup_prompt: None,
            report_context_json: None,
            status: "pending".to_owned(),
            created_at_ms: 1,
            updated_at_ms: 1,
            applied_at_ms: None,
        }
    }

    /// A background-job input claiming one staged inbox row for consumption.
    fn background_input_claiming(title: &str, prompt: &str, report_key: &str) -> HubBotJobInput {
        let mut input = HubBotJobInput::background(title, prompt)
            .from_room("direct:hubbot")
            .requested_by("human");
        input.inbox_report_keys = vec![report_key.to_owned()];
        input
    }

    /// `(status, applied_at_ms, unapplied_reason)` of one inbox row.
    fn inbox_row_state(
        conn: &Connection,
        report_key: &str,
    ) -> (String, Option<i64>, Option<String>) {
        conn.query_row(
            "SELECT status, applied_at_ms, unapplied_reason
             FROM hubbot_pending_report_inbox WHERE report_key = ?",
            params![report_key],
            |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
        )
        .expect("inbox row exists")
    }

    /// The pending-report claim ledger row count: `stage_pending_report`
    /// claims exactly once, and settlement itself never inserts a new row.
    fn reconciliation_ledger_count(conn: &Connection) -> i64 {
        conn.query_row(
            "SELECT COUNT(*) FROM hubbot_report_reconciliations",
            [],
            |row| row.get(0),
        )
        .expect("reconciliation ledger count")
    }

    /// Write and link a 2-step plan with one unfinished step so the job
    /// settles into `waiting` instead of a terminal state.
    fn plan_with_unfinished_step(pool: &WorkSessionPool, job_id: i64, goal: &str) {
        let redactor = SecretRedactor::default();
        let scope = format!("job:{job_id}");
        let plan = pool
            .write_working_plan(
                &scope,
                &WorkingPlanWrite {
                    goal: goal.to_owned(),
                    phase: "active".to_owned(),
                    steps: vec![
                        WorkingPlanStep {
                            content: "1단계 완료".to_owned(),
                            status: "completed".to_owned(),
                            owner_bot_id: None,
                            evidence: Some("ok".to_owned()),
                        },
                        WorkingPlanStep {
                            content: "2단계 진행 중".to_owned(),
                            status: "in_progress".to_owned(),
                            owner_bot_id: None,
                            evidence: None,
                        },
                    ],
                    ..WorkingPlanWrite::default()
                },
                &redactor,
            )
            .expect("write plan")
            .expect("plan created");
        pool.save_job_plan(job_id, &plan).expect("link plan");
    }

    /// Mark every step of the job's linked plan completed so a resumed turn
    /// settles the job terminally in confirmed success.
    fn complete_linked_plan(pool: &WorkSessionPool, job_id: i64) {
        let redactor = SecretRedactor::default();
        let scope = format!("job:{job_id}");
        let current = pool.read_working_plan(&scope).expect("read").expect("plan");
        let steps = current
            .steps
            .into_iter()
            .map(|mut step| {
                step.status = "completed".to_owned();
                step
            })
            .collect();
        let updated = pool
            .write_working_plan(
                &scope,
                &WorkingPlanWrite {
                    goal: current.goal,
                    phase: "complete".to_owned(),
                    steps,
                    expected_instance_id: Some(current.instance_id),
                    expected_revision: Some(current.revision),
                    ..WorkingPlanWrite::default()
                },
                &redactor,
            )
            .expect("complete plan")
            .expect("plan");
        pool.save_job_plan(job_id, &updated).expect("save plan");
    }

    /// Re-strand one inbox row as `queued` on `target_job_id` — the crash-gap
    /// state `reconcile_stranded_queued_reports` drains.
    fn strand_inbox_row_as_queued(pool: &WorkSessionPool, report_key: &str, target_job_id: i64) {
        pool.lock_db()
            .execute(
                "UPDATE hubbot_pending_report_inbox
                 SET status = 'queued', target_job_id = ?, updated_at_ms = 2
                 WHERE report_key = ?",
                params![target_job_id, report_key],
            )
            .expect("strand inbox row");
    }

    /// Attach a staged inbox row to a job through the REAL attach path (the
    /// same code the `waiting -> queued` resume transition runs), reproducing
    /// the torn attach state a crash between attach and execution leaves.
    fn attach_inbox_row_to_job(pool: &WorkSessionPool, report_key: &str, job_id: i64) {
        let mut conn = pool.lock_db();
        let tx = conn.transaction().expect("attach transaction");
        attach_pending_reports_tx(
            &tx,
            job_id,
            &PendingReportAttach {
                report_keys: vec![report_key.to_owned()],
                claim_tokens: HashMap::new(),
                followup_prompt: Some("[봇 보고 통합] 2단계 처리".to_owned()),
                report_context_json: None,
            },
        )
        .expect("attach inbox row");
        tx.commit().expect("commit attach");
    }

    /// `TerminalOutcome::Failed` with a permanent (non-transient) error
    /// settles the attached inbox row explicitly `unapplied` — NEVER
    /// `applied` — preserving the failure reason for CEO inspection and
    /// writing no new processed row into the reconciliation ledger (PR
    /// #505 strict applied semantics).
    #[tokio::test]
    async fn terminal_failure_settles_attached_report_unapplied_not_applied() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 2);

        let row = staged_inbox_row("bot-writer", 901);
        assert!(matches!(
            pool.stage_pending_report(&row).expect("stage"),
            StagePendingOutcome::Inserted(_)
        ));
        let ledger_before = {
            let conn = pool.lock_db();
            reconciliation_ledger_count(&conn)
        };

        let job = pool
            .enqueue(
                background_input_claiming("인증 오류 목표", "보고 반영 실행", &row.report_key),
                move |_job: HubBotJobRecord,
                      _token: CancellationToken,
                      _rx: SteeringReceiver| async move {
                    Err("LLM provider error: HTTP 401 Unauthorized".to_owned())
                },
            )
            .expect("enqueue");
        wait_until(|| {
            pool.get_job(job.id)
                .ok()
                .flatten()
                .is_some_and(|record| record.status == HubBotJobStatus::Failed)
        })
        .await;

        let failed = pool.get_job(job.id).expect("get").expect("row");
        assert_eq!(failed.status, HubBotJobStatus::Failed);
        assert_eq!(
            failed.error.as_deref(),
            Some("LLM provider error: HTTP 401 Unauthorized")
        );
        let (status, applied_at, reason) = {
            let conn = pool.lock_db();
            inbox_row_state(&conn, &row.report_key)
        };
        assert_eq!(
            status, "unapplied",
            "terminal failure must never mark the report applied"
        );
        assert!(
            applied_at.is_none(),
            "unapplied rows never record an applied timestamp"
        );
        assert!(
            reason
                .as_deref()
                .is_some_and(|reason| reason.contains("401 Unauthorized")),
            "failure reason preserved for CEO inspection: {reason:?}"
        );
        let ledger_after = {
            let conn = pool.lock_db();
            reconciliation_ledger_count(&conn)
        };
        assert_eq!(
            ledger_before, ledger_after,
            "settlement never inserts a processed reconciliation row"
        );
    }

    /// `TerminalOutcome::Cancelled` settles the attached row `unapplied`
    /// (never `applied`) with the operator reason preserved, and a late
    /// executor completion cannot overwrite the decision afterwards.
    #[tokio::test]
    async fn cancelled_settlement_marks_attached_report_unapplied() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);

        let row = staged_inbox_row("bot-writer", 902);
        assert!(matches!(
            pool.stage_pending_report(&row).expect("stage"),
            StagePendingOutcome::Inserted(_)
        ));

        let saw_cancel = Arc::new(AtomicBool::new(false));
        let saw_cancel_executor = Arc::clone(&saw_cancel);
        let job = pool
            .enqueue(
                background_input_claiming("중단 목표", "보고 반영 실행", &row.report_key),
                move |_job: HubBotJobRecord, token: CancellationToken, _rx: SteeringReceiver| {
                    let saw_cancel = Arc::clone(&saw_cancel_executor);
                    async move {
                        token.cancelled().await;
                        saw_cancel.store(true, Ordering::SeqCst);
                        Err("executor observed cancellation".to_owned())
                    }
                },
            )
            .expect("enqueue");
        wait_until(|| pool.running_len() == 1).await;
        {
            let conn = pool.lock_db();
            let (status, ..) = inbox_row_state(&conn, &row.report_key);
            assert_eq!(
                status, "queued",
                "claim attaches the row to the running job"
            );
        }

        let cancelled = pool
            .cancel_job(job.id, Some("사용자 중단"))
            .expect("cancel");
        assert_eq!(cancelled.status, HubBotJobStatus::Cancelled);

        let (status, applied_at, reason) = {
            let conn = pool.lock_db();
            inbox_row_state(&conn, &row.report_key)
        };
        assert_eq!(
            status, "unapplied",
            "cancellation must never mark the report applied"
        );
        assert!(applied_at.is_none());
        assert!(
            reason
                .as_deref()
                .is_some_and(|reason| reason.contains("사용자 중단")),
            "cancellation reason preserved for inspection: {reason:?}"
        );

        // The cancelled executor still finishes; its late settle must not
        // resurrect the row or flip it to any other status.
        wait_until(|| saw_cancel.load(Ordering::SeqCst)).await;
        let (status_late, applied_at_late, _) = {
            let conn = pool.lock_db();
            inbox_row_state(&conn, &row.report_key)
        };
        assert_eq!(
            status_late, "unapplied",
            "late completion cannot resurrect the row"
        );
        assert!(applied_at_late.is_none());
    }

    /// `TerminalOutcome::ForceCompleted` (operator closeout through
    /// `complete_waiting_job`) never confirms execution of the report turn:
    /// the attached row settles `unapplied` (never `applied`) and the
    /// confirmed-completion bit stays clear.
    #[tokio::test]
    async fn force_completed_settlement_marks_attached_report_unapplied() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);

        let pool_turn1 = pool.clone();
        let job = pool
            .enqueue(
                HubBotJobInput::background("강제 완료 목표", "다단계 작업")
                    .from_room("direct:hubbot")
                    .requested_by("human"),
                move |job: HubBotJobRecord, _token: CancellationToken, _rx: SteeringReceiver| {
                    let pool = pool_turn1.clone();
                    async move {
                        plan_with_unfinished_step(&pool, job.id, "강제 완료 목표");
                        Ok("1단계 완료, 보고 대기".to_owned())
                    }
                },
            )
            .expect("enqueue");
        wait_until(|| {
            pool.get_job(job.id)
                .ok()
                .flatten()
                .is_some_and(|record| record.status == HubBotJobStatus::Waiting)
        })
        .await;

        let row = staged_inbox_row("bot-writer", 903);
        assert!(matches!(
            pool.stage_pending_report(&row).expect("stage"),
            StagePendingOutcome::Inserted(_)
        ));
        let ledger_before = {
            let conn = pool.lock_db();
            reconciliation_ledger_count(&conn)
        };
        attach_inbox_row_to_job(&pool, &row.report_key, job.id);
        {
            let conn = pool.lock_db();
            let (status, ..) = inbox_row_state(&conn, &row.report_key);
            assert_eq!(status, "queued", "torn attach leaves the row queued");
        }

        let completed = pool
            .complete_waiting_job(job.id, Some("관리자 강제 완료"))
            .expect("force complete");
        assert_eq!(completed.status, HubBotJobStatus::Completed);

        let (status, applied_at, reason) = {
            let conn = pool.lock_db();
            inbox_row_state(&conn, &row.report_key)
        };
        assert_eq!(
            status, "unapplied",
            "force completion must never mark the report applied"
        );
        assert!(applied_at.is_none());
        assert!(
            reason
                .as_deref()
                .is_some_and(|reason| reason.contains("force-completed")),
            "force-completion reason preserved for inspection: {reason:?}"
        );
        {
            let conn = pool.lock_db();
            let flags: i64 = conn
                .query_row(
                    "SELECT resume_flags FROM hubbot_jobs WHERE id = ?",
                    params![job.id],
                    |row| row.get(0),
                )
                .expect("resume flags");
            assert_eq!(
                flags & RESUME_FLAG_COMPLETED_CONFIRMED,
                0,
                "a force completion never records confirmed execution"
            );
        }
        let ledger_after = {
            let conn = pool.lock_db();
            reconciliation_ledger_count(&conn)
        };
        assert_eq!(
            ledger_before, ledger_after,
            "force completion never inserts a processed reconciliation row"
        );
    }

    /// A transient failure on an unfinished working plan (retry budget
    /// unused) parks the job in `waiting` and keeps the attached row
    /// retryable at `pending` — NOT `applied`, NOT `unapplied` — still
    /// linked to its target job; the successful retry then settles the row
    /// `applied` exactly once.
    #[tokio::test]
    async fn transient_failure_keeps_report_pending_until_successful_retry_applies_it() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);

        let row = staged_inbox_row("bot-writer", 904);
        assert!(matches!(
            pool.stage_pending_report(&row).expect("stage"),
            StagePendingOutcome::Inserted(_)
        ));
        let ledger_before = {
            let conn = pool.lock_db();
            reconciliation_ledger_count(&conn)
        };

        let pool_turn1 = pool.clone();
        let job = pool
            .enqueue(
                background_input_claiming("일시적 오류 목표", "보고 반영 실행", &row.report_key),
                move |job: HubBotJobRecord, _token: CancellationToken, _rx: SteeringReceiver| {
                    let pool = pool_turn1.clone();
                    async move {
                        plan_with_unfinished_step(&pool, job.id, "일시적 오류 목표");
                        Err("LLM provider error: HTTP 503 Service Unavailable".to_owned())
                    }
                },
            )
            .expect("enqueue");
        wait_until(|| {
            pool.get_job(job.id)
                .ok()
                .flatten()
                .is_some_and(|record| record.status == HubBotJobStatus::Waiting)
        })
        .await;
        assert_eq!(pool.recovery_attempts(job.id).expect("attempts"), 1);

        let (status, applied_at, reason) = {
            let conn = pool.lock_db();
            inbox_row_state(&conn, &row.report_key)
        };
        let target: Option<i64> = {
            let conn = pool.lock_db();
            conn.query_row(
                "SELECT target_job_id FROM hubbot_pending_report_inbox
                 WHERE report_key = ?",
                params![row.report_key],
                |row| row.get(0),
            )
            .expect("target job")
        };
        assert_eq!(
            status, "pending",
            "a transient failure keeps the row retryable, never applied or unapplied"
        );
        assert!(applied_at.is_none());
        assert!(reason.is_none(), "retryable rows carry no unapplied reason");
        assert_eq!(
            target,
            Some(job.id),
            "the retryable row stays linked to its target job"
        );

        // Retry: the resume re-attaches the exact row through the real
        // `waiting -> queued` path and completes every remaining step.
        let payload = PendingResumePayload {
            turn_prompt_override: Some("[봇 보고 통합] 2단계 처리".to_owned()),
            is_bot_report_child: true,
            inbox_report_keys: vec![row.report_key.clone()],
            ..PendingResumePayload::default()
        };
        let pool_retry = pool.clone();
        pool.resume_waiting_job_with_payload(
            job.id,
            Some("재시도"),
            Some(&payload),
            move |job: HubBotJobRecord, _token: CancellationToken, _rx: SteeringReceiver| {
                let pool = pool_retry.clone();
                async move {
                    complete_linked_plan(&pool, job.id);
                    Ok("보고 반영 완료".to_owned())
                }
            },
        )
        .expect("resume");
        wait_until(|| {
            pool.get_job(job.id)
                .ok()
                .flatten()
                .is_some_and(|record| record.status == HubBotJobStatus::Completed)
        })
        .await;

        let (status, applied_at, reason) = {
            let conn = pool.lock_db();
            inbox_row_state(&conn, &row.report_key)
        };
        assert_eq!(
            status, "applied",
            "the successful retry applies the row exactly once"
        );
        assert!(applied_at.is_some(), "applied_at recorded at settlement");
        assert!(reason.is_none());
        let ledger_after = {
            let conn = pool.lock_db();
            reconciliation_ledger_count(&conn)
        };
        assert_eq!(
            ledger_before, ledger_after,
            "applying on retry never inserts a new reconciliation row"
        );
    }

    /// An exhausted multi-step recovery budget turns the next transient
    /// failure into a terminal `Failed` settle: the attached row goes
    /// `unapplied` (never `applied`) and the CEO recovery alert fires.
    #[tokio::test]
    async fn exhausted_recovery_budget_fails_terminally_and_marks_report_unapplied() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);

        // Turn 1 completes one step cleanly and parks the job waiting with
        // the per-step transient retry latch unused.
        let pool_turn1 = pool.clone();
        let job = pool
            .enqueue(
                HubBotJobInput::background("예산 소진 목표", "다단계 작업")
                    .from_room("direct:hubbot")
                    .requested_by("human"),
                move |job: HubBotJobRecord, _token: CancellationToken, _rx: SteeringReceiver| {
                    let pool = pool_turn1.clone();
                    async move {
                        plan_with_unfinished_step(&pool, job.id, "예산 소진 목표");
                        Ok("1단계 완료, 보고 대기".to_owned())
                    }
                },
            )
            .expect("enqueue");
        wait_until(|| {
            pool.get_job(job.id)
                .ok()
                .flatten()
                .is_some_and(|record| record.status == HubBotJobStatus::Waiting)
        })
        .await;

        // Lifetime recovery budget consumed by earlier lease-expiry
        // recoveries (the same seeded state the restart tests use).
        pool.lock_db()
            .execute(
                "UPDATE hubbot_jobs SET recovery_attempts = ? WHERE id = ?",
                params![MAX_MULTI_STEP_RECOVERY_ATTEMPTS, job.id],
            )
            .expect("seed exhausted budget");

        let row = staged_inbox_row("bot-writer", 905);
        assert!(matches!(
            pool.stage_pending_report(&row).expect("stage"),
            StagePendingOutcome::Inserted(_)
        ));
        let ledger_before = {
            let conn = pool.lock_db();
            reconciliation_ledger_count(&conn)
        };

        // The retry attaches the row, then transiently fails: no budget
        // left, so settlement is terminally Failed, never another park.
        let payload = PendingResumePayload {
            is_bot_report_child: true,
            inbox_report_keys: vec![row.report_key.clone()],
            ..PendingResumePayload::default()
        };
        pool.resume_waiting_job_with_payload(
            job.id,
            Some("재시도"),
            Some(&payload),
            move |_job: HubBotJobRecord,
                  _token: CancellationToken,
                  _rx: SteeringReceiver| async move {
                Err("LLM provider error: HTTP 503 Service Unavailable".to_owned())
            },
        )
        .expect("resume");
        wait_until(|| {
            pool.get_job(job.id)
                .ok()
                .flatten()
                .is_some_and(|record| record.status == HubBotJobStatus::Failed)
        })
        .await;

        let failed = pool.get_job(job.id).expect("get").expect("row");
        assert_eq!(failed.status, HubBotJobStatus::Failed);
        assert_eq!(
            failed.error.as_deref(),
            Some("LLM provider error: HTTP 503 Service Unavailable")
        );
        assert_eq!(
            pool.recovery_attempts(job.id).expect("attempts"),
            MAX_MULTI_STEP_RECOVERY_ATTEMPTS
        );
        assert!(
            pool.pending_recovery_alerts()
                .expect("alerts")
                .iter()
                .any(|record| record.id == job.id),
            "budget exhaustion flags the CEO recovery alert"
        );

        let (status, applied_at, reason) = {
            let conn = pool.lock_db();
            inbox_row_state(&conn, &row.report_key)
        };
        assert_eq!(
            status, "unapplied",
            "exhausted-budget failure must never mark the report applied"
        );
        assert!(applied_at.is_none());
        assert!(
            reason
                .as_deref()
                .is_some_and(|reason| reason.contains("503 Service Unavailable")),
            "failure reason preserved for inspection: {reason:?}"
        );
        let ledger_after = {
            let conn = pool.lock_db();
            reconciliation_ledger_count(&conn)
        };
        assert_eq!(
            ledger_before, ledger_after,
            "budget-exhausted settlement never inserts a processed row"
        );
    }

    /// `reconcile_stranded_queued_reports()` covers all four outcome
    /// branches for stranded `queued` rows: confirmed completion applies;
    /// completion without the confirmed bit (force completion) closes
    /// `unapplied`; `failed`/`cancelled` targets close `unapplied` with the
    /// target error preserved; a still-`waiting` target hands the row back
    /// to the drain as `pending`.
    #[tokio::test]
    async fn reconcile_stranded_queued_reports_covers_all_outcome_branches() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);

        // Branch 1: a genuine completion records the confirmed bit.
        let confirmed = pool
            .enqueue(
                HubBotJobInput::background("정상 완료 목표", "실행")
                    .from_room("direct:hubbot")
                    .requested_by("human"),
                move |_job: HubBotJobRecord,
                      _token: CancellationToken,
                      _rx: SteeringReceiver| async move { Ok("완료".to_owned()) },
            )
            .expect("enqueue");
        wait_until(|| {
            pool.get_job(confirmed.id)
                .ok()
                .flatten()
                .is_some_and(|record| record.status == HubBotJobStatus::Completed)
        })
        .await;

        // Branch 2: a force completion leaves the confirmed bit clear.
        let pool_force = pool.clone();
        let forced = pool
            .enqueue(
                HubBotJobInput::background("강제 완료 목표", "다단계 작업")
                    .from_room("direct:hubbot")
                    .requested_by("human"),
                move |job: HubBotJobRecord, _token: CancellationToken, _rx: SteeringReceiver| {
                    let pool = pool_force.clone();
                    async move {
                        plan_with_unfinished_step(&pool, job.id, "강제 완료 목표");
                        Ok("1단계 완료, 보고 대기".to_owned())
                    }
                },
            )
            .expect("enqueue");
        wait_until(|| {
            pool.get_job(forced.id)
                .ok()
                .flatten()
                .is_some_and(|record| record.status == HubBotJobStatus::Waiting)
        })
        .await;
        let forced_done = pool
            .complete_waiting_job(forced.id, Some("관리자 완료"))
            .expect("force complete");
        assert_eq!(forced_done.status, HubBotJobStatus::Completed);

        // Branch 3a: a failed target preserves its error in the reason.
        let failed = pool
            .enqueue(
                HubBotJobInput::background("실패 목표", "실행")
                    .from_room("direct:hubbot")
                    .requested_by("human"),
                move |_job: HubBotJobRecord,
                      _token: CancellationToken,
                      _rx: SteeringReceiver| async move {
                    Err("LLM provider error: HTTP 401 Unauthorized".to_owned())
                },
            )
            .expect("enqueue");
        wait_until(|| {
            pool.get_job(failed.id)
                .ok()
                .flatten()
                .is_some_and(|record| record.status == HubBotJobStatus::Failed)
        })
        .await;

        // Branch 3b: a cancelled target preserves its reason.
        let saw_cancel = Arc::new(AtomicBool::new(false));
        let saw_cancel_executor = Arc::clone(&saw_cancel);
        let cancelled = pool
            .enqueue(
                HubBotJobInput::background("중단 목표", "실행")
                    .from_room("direct:hubbot")
                    .requested_by("human"),
                move |_job: HubBotJobRecord, token: CancellationToken, _rx: SteeringReceiver| {
                    let saw_cancel = Arc::clone(&saw_cancel_executor);
                    async move {
                        token.cancelled().await;
                        saw_cancel.store(true, Ordering::SeqCst);
                        Err("executor observed cancellation".to_owned())
                    }
                },
            )
            .expect("enqueue");
        wait_until(|| pool.running_len() == 1).await;
        let cancelled_row = pool
            .cancel_job(cancelled.id, Some("사용자 중단"))
            .expect("cancel");
        assert_eq!(cancelled_row.status, HubBotJobStatus::Cancelled);
        wait_until(|| saw_cancel.load(Ordering::SeqCst)).await;

        // Branch 4: a still-waiting target hands the row back to the drain.
        let pool_waiting = pool.clone();
        let waiting = pool
            .enqueue(
                HubBotJobInput::background("대기 목표", "다단계 작업")
                    .from_room("direct:hubbot")
                    .requested_by("human"),
                move |job: HubBotJobRecord, _token: CancellationToken, _rx: SteeringReceiver| {
                    let pool = pool_waiting.clone();
                    async move {
                        plan_with_unfinished_step(&pool, job.id, "대기 목표");
                        Ok("1단계 완료, 보고 대기".to_owned())
                    }
                },
            )
            .expect("enqueue");
        wait_until(|| {
            pool.get_job(waiting.id)
                .ok()
                .flatten()
                .is_some_and(|record| record.status == HubBotJobStatus::Waiting)
        })
        .await;

        // One stranded queued row per target (the crash-gap state).
        let stranded: Vec<(PendingReportInboxRow, i64)> = vec![
            (staged_inbox_row("bot-writer", 911), confirmed.id),
            (staged_inbox_row("bot-writer", 912), forced.id),
            (staged_inbox_row("bot-writer", 913), failed.id),
            (staged_inbox_row("bot-writer", 914), cancelled.id),
            (staged_inbox_row("bot-writer", 915), waiting.id),
        ];
        for (row, target) in &stranded {
            assert!(matches!(
                pool.stage_pending_report(row).expect("stage"),
                StagePendingOutcome::Inserted(_)
            ));
            strand_inbox_row_as_queued(&pool, &row.report_key, *target);
        }
        let ledger_before = {
            let conn = pool.lock_db();
            reconciliation_ledger_count(&conn)
        };

        // The branch selectors themselves: only the genuine completion
        // recorded confirmed execution.
        {
            let conn = pool.lock_db();
            let confirmed_flags: i64 = conn
                .query_row(
                    "SELECT resume_flags FROM hubbot_jobs WHERE id = ?",
                    params![confirmed.id],
                    |row| row.get(0),
                )
                .expect("confirmed flags");
            let forced_flags: i64 = conn
                .query_row(
                    "SELECT resume_flags FROM hubbot_jobs WHERE id = ?",
                    params![forced.id],
                    |row| row.get(0),
                )
                .expect("forced flags");
            assert_ne!(
                confirmed_flags & RESUME_FLAG_COMPLETED_CONFIRMED,
                0,
                "genuine completion records the confirmed bit"
            );
            assert_eq!(
                forced_flags & RESUME_FLAG_COMPLETED_CONFIRMED,
                0,
                "force completion leaves the confirmed bit clear"
            );
        }

        assert_eq!(
            pool.reconcile_stranded_queued_reports().expect("reconcile"),
            stranded.len(),
            "every stranded row closes on exactly one branch"
        );

        {
            let conn = pool.lock_db();
            let (status, applied_at, reason) = inbox_row_state(&conn, &stranded[0].0.report_key);
            assert_eq!(
                status, "applied",
                "completed + confirmed applies the stranded row"
            );
            assert!(applied_at.is_some());
            assert!(reason.is_none());

            let (status, applied_at, reason) = inbox_row_state(&conn, &stranded[1].0.report_key);
            assert_eq!(
                status, "unapplied",
                "completion without the confirmed bit never applies"
            );
            assert!(applied_at.is_none());
            assert!(
                reason
                    .as_deref()
                    .is_some_and(|reason| reason.contains("force completion")),
                "unconfirmed-completion reason preserved: {reason:?}"
            );

            let (status, applied_at, reason) = inbox_row_state(&conn, &stranded[2].0.report_key);
            assert_eq!(status, "unapplied", "a failed target closes unapplied");
            assert!(applied_at.is_none());
            assert!(
                reason.as_deref().is_some_and(|reason| {
                    reason.contains("failed") && reason.contains("401 Unauthorized")
                }),
                "target failure error preserved in the reason: {reason:?}"
            );

            let (status, applied_at, reason) = inbox_row_state(&conn, &stranded[3].0.report_key);
            assert_eq!(status, "unapplied", "a cancelled target closes unapplied");
            assert!(applied_at.is_none());
            assert!(
                reason
                    .as_deref()
                    .is_some_and(|reason| reason.contains("cancelled")),
                "target cancellation reason preserved: {reason:?}"
            );

            let (status, applied_at, reason) = inbox_row_state(&conn, &stranded[4].0.report_key);
            assert_eq!(
                status, "pending",
                "a waiting target hands the row back to the drain"
            );
            assert!(applied_at.is_none());
            assert!(reason.is_none());
        }
        assert!(
            pool.drainable_pending_reports()
                .expect("drainable")
                .iter()
                .any(|row| row.report_key == stranded[4].0.report_key),
            "the waiting branch's row is drainable again"
        );
        let ledger_after = {
            let conn = pool.lock_db();
            reconciliation_ledger_count(&conn)
        };
        assert_eq!(
            ledger_before, ledger_after,
            "reconciliation never inserts processed rows"
        );
    }

    /// `settle_job` with an attached pending report must never self-deadlock
    /// (settlement re-acquiring the non-reentrant `lock_db()` guard inside
    /// its own transaction was the PR #505 regression) and must commit the
    /// `hubbot_jobs` transition together with the inbox settlement in ONE
    /// transaction — an outside reader never observes a terminal job with
    /// an unsettled row. Runs under a tight 2s wall-clock budget.
    #[tokio::test]
    async fn settle_job_with_attached_pending_report_never_deadlocks_and_commits_atomically() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 1);

        let row = staged_inbox_row("bot-writer", 916);
        assert!(matches!(
            pool.stage_pending_report(&row).expect("stage"),
            StagePendingOutcome::Inserted(_)
        ));

        // Outside reader on its own connection: every observation is a
        // single JOIN snapshot, so a torn (terminal job, unsettled row)
        // pair can only exist if settlement split its commit. SQLITE_BUSY
        // (writer mid-commit) is skipped and retried on the next tick.
        let db_path = db.path.clone();
        let report_key = row.report_key.clone();
        let torn = Arc::new(Mutex::new(Vec::<(String, String)>::new()));
        let stop = Arc::new(AtomicBool::new(false));
        let watcher_torn = Arc::clone(&torn);
        let watcher_stop = Arc::clone(&stop);
        let watcher = tokio::spawn(async move {
            let conn = Connection::open(&db_path).expect("watcher connection");
            while !watcher_stop.load(Ordering::SeqCst) {
                let observed: Option<(String, String)> = conn
                    .query_row(
                        "SELECT j.status, i.status
                         FROM hubbot_jobs j
                         JOIN hubbot_pending_report_inbox i ON i.target_job_id = j.id
                         WHERE i.report_key = ?",
                        params![report_key.as_str()],
                        |row| Ok((row.get(0)?, row.get(1)?)),
                    )
                    .ok();
                if let Some((job_status, row_status)) = observed
                    && matches!(job_status.as_str(), "completed" | "failed" | "cancelled")
                    && row_status != "applied"
                {
                    watcher_torn
                        .lock()
                        .expect("torn observations")
                        .push((job_status, row_status));
                }
                tokio::time::sleep(Duration::from_millis(1)).await;
            }
        });

        let job = pool
            .enqueue(
                background_input_claiming("원자성 목표", "보고 반영 실행", &row.report_key),
                move |_job: HubBotJobRecord,
                      _token: CancellationToken,
                      _rx: SteeringReceiver| async move { Ok("보고 반영 완료".to_owned()) },
            )
            .expect("enqueue");

        // Tight wall-clock budget: poll on a SEPARATE connection so a
        // deadlocked settle (which would hold `lock_db()` forever) still
        // lets this deadline fire instead of blocking the poll itself.
        let deadline = std::time::Instant::now() + Duration::from_secs(2);
        let poll = Connection::open(&db.path).expect("poll connection");
        let job_id = job.id;
        loop {
            let settled: Option<String> = poll
                .query_row(
                    "SELECT status FROM hubbot_jobs WHERE id = ?",
                    params![job_id],
                    |row| row.get(0),
                )
                .ok();
            if settled.as_deref() == Some("completed") {
                break;
            }
            assert!(
                std::time::Instant::now() < deadline,
                "settle_job with an attached pending report deadlocked or \
                 stalled past the 2s budget"
            );
            tokio::time::sleep(Duration::from_millis(5)).await;
        }

        // One snapshot sees one coherent state: the job transition and the
        // inbox settlement committed together.
        {
            let conn = pool.lock_db();
            let (job_status, row_status, applied_at): (String, String, Option<i64>) = conn
                .query_row(
                    "SELECT j.status, i.status, i.applied_at_ms
                     FROM hubbot_jobs j
                     JOIN hubbot_pending_report_inbox i ON i.target_job_id = j.id
                     WHERE i.report_key = ?",
                    params![row.report_key],
                    |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
                )
                .expect("joined settle state");
            assert_eq!(job_status, "completed");
            assert_eq!(row_status, "applied");
            assert!(applied_at.is_some());
            assert_eq!(
                reconciliation_ledger_count(&conn),
                1,
                "the claim ledger row only; settlement adds no processed row"
            );
        }

        stop.store(true, Ordering::SeqCst);
        tokio::time::timeout(Duration::from_millis(500), watcher)
            .await
            .expect("watcher stops promptly")
            .expect("watcher task finishes");
        let torn = torn.lock().expect("torn observations").clone();
        assert!(
            torn.is_empty(),
            "settlement must commit atomically: torn (job, inbox) observations: {torn:?}"
        );
    }

    // ---- G1-B bounded-lease CAS drain claim regression tests ----

    /// `(status, drain_attempts, claim_token, claim_lease_until_ms,
    /// last_error)` of one inbox row, read straight from SQLite.
    fn inbox_claim_state(
        pool: &WorkSessionPool,
        report_key: &str,
    ) -> (String, i64, Option<String>, Option<i64>, Option<String>) {
        pool.lock_db()
            .query_row(
                "SELECT status, drain_attempts, claim_token, claim_lease_until_ms, last_error
                 FROM hubbot_pending_report_inbox WHERE report_key = ?",
                params![report_key],
                |row| {
                    Ok((
                        row.get(0)?,
                        row.get(1)?,
                        row.get(2)?,
                        row.get(3)?,
                        row.get(4)?,
                    ))
                },
            )
            .expect("inbox row exists")
    }

    /// Attach one claimed inbox row to a job through the REAL attach path
    /// with an exact-binding claim token. Returns the attach result so
    /// tests can assert the fail-closed `StaleInboxClaimToken` error (the
    /// transaction must roll back — nothing is committed).
    fn attach_inbox_row_with_token(
        pool: &WorkSessionPool,
        report_key: &str,
        job_id: i64,
        claim_token: &str,
    ) -> Result<(), JobsError> {
        let mut conn = pool.lock_db();
        let tx = conn.transaction().expect("attach transaction");
        let result = attach_pending_reports_tx(
            &tx,
            job_id,
            &PendingReportAttach {
                report_keys: vec![report_key.to_owned()],
                claim_tokens: HashMap::from([(report_key.to_owned(), claim_token.to_owned())]),
                followup_prompt: None,
                report_context_json: None,
            },
        );
        match result {
            Ok(()) => tx.commit().expect("commit attach"),
            Err(error) => {
                // Roll back so the failed attach leaves NOTHING behind.
                tx.rollback().expect("rollback failed attach");
                return Err(error);
            }
        }
        Ok(())
    }

    /// Count of `hubbot_jobs` rows — the duplicate-job guard for the
    /// fail-closed attach regression tests.
    fn jobs_row_count(pool: &WorkSessionPool) -> i64 {
        pool.lock_db()
            .query_row("SELECT COUNT(*) FROM hubbot_jobs", [], |row| row.get(0))
            .expect("count jobs")
    }

    /// A permanently parked background job to attach claimed rows to.
    fn parked_job(pool: &WorkSessionPool, title: &str) -> HubBotJobRecord {
        pool.enqueue(
            HubBotJobInput::background(title, title),
            |_job: HubBotJobRecord, _token: CancellationToken, _rx: SteeringReceiver| {
                std::future::pending::<JobExecutionResult>()
            },
        )
        .expect("enqueue parked job")
    }

    /// G1-B Test 4 (pool level) — concurrent CAS claims are disjoint and a
    /// stale `claim_token` can NEVER attach after lease expiration and
    /// reclaim by a newer drainer.
    #[tokio::test]
    async fn claim_cas_disjoint_sets_and_stale_token_cannot_attach_after_reclaim() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 2);
        for id in [9811_i64, 9812] {
            let row = staged_inbox_row("bot-cas", id);
            assert!(matches!(
                pool.stage_pending_report(&row).expect("stage"),
                StagePendingOutcome::Inserted(_)
            ));
        }
        let now = 5_000_000_i64;
        // Two limited claim rounds take disjoint rows (each report claimed
        // exactly once); while both leases are active, nothing else is
        // claimable — not the batch drainer, not a specific-key flusher.
        let first = pool
            .claim_pending_reports_for_drain(1, 30_000, now)
            .expect("first claim");
        let second = pool
            .claim_pending_reports_for_drain(1, 30_000, now)
            .expect("second claim");
        assert_eq!(first.len(), 1);
        assert_eq!(second.len(), 1);
        assert_ne!(
            first[0].row.report_key, second[0].row.report_key,
            "concurrent claims must hand out disjoint rows"
        );
        assert!(
            pool.claim_pending_reports_for_drain(32, 30_000, now)
                .expect("batch claim")
                .is_empty(),
            "active leases block every other drainer"
        );
        let keys = vec![
            first[0].row.report_key.clone(),
            second[0].row.report_key.clone(),
        ];
        assert!(
            pool.claim_specific_pending_reports(&keys, 30_000, now)
                .expect("specific claim")
                .is_empty(),
            "a flush cannot steal a live drainer's claim"
        );

        // Lease expiry + reclaim: the newer drainer supersedes the token.
        let stale_key = first[0].row.report_key.clone();
        let stale_token = first[0].claim_token.clone();
        let reclaimed = pool
            .claim_pending_reports_for_drain(1, 30_000, now + 31_000)
            .expect("reclaim after lease expiry");
        assert_eq!(reclaimed.len(), 1);
        assert_eq!(reclaimed[0].row.report_key, stale_key);
        let fresh_token = reclaimed[0].claim_token.clone();
        assert_ne!(stale_token, fresh_token);

        let job = parked_job(&pool, "stale-token attach");
        let jobs_before = jobs_row_count(&pool);
        // The STALE drainer's attach must FAIL CLOSED: the error is
        // `StaleInboxClaimToken`, the transaction rolls back, the row keeps
        // its `pending` status owned by the newer token, and zero duplicate
        // job rows were inserted.
        let stale_error = attach_inbox_row_with_token(&pool, &stale_key, job.id, &stale_token)
            .expect_err("stale claim token attach must fail closed");
        assert!(
            matches!(&stale_error, JobsError::StaleInboxClaimToken(reason) if reason.contains(&stale_key)),
            "stale attach must fail with StaleInboxClaimToken naming the row: {stale_error}"
        );
        let (status, _, token, lease, _) = inbox_claim_state(&pool, &stale_key);
        assert_eq!(
            status, "pending",
            "a stale claim token must never attach the row"
        );
        assert_eq!(token.as_deref(), Some(fresh_token.as_str()));
        assert!(lease.is_some());
        assert_eq!(
            jobs_row_count(&pool),
            jobs_before,
            "the rolled-back attach must not insert any duplicate job row"
        );
        // The NEWER drainer's attach binds exactly: `queued`, lease cleared.
        attach_inbox_row_with_token(&pool, &stale_key, job.id, &fresh_token)
            .expect("fresh token attaches");
        let (status, _, token, lease, _) = inbox_claim_state(&pool, &stale_key);
        assert_eq!(status, "queued");
        assert_eq!(token.as_deref(), Some(fresh_token.as_str()));
        assert!(
            lease.is_none(),
            "the lease deadline is cleared on the queued transition"
        );
    }

    /// G1-B — a stale `claim_token` fails closed through the REAL enqueue
    /// path too: `enqueue` returns `StaleInboxClaimToken`, the whole insert
    /// transaction rolls back, and ZERO duplicate `hubbot_jobs` rows are
    /// committed for the superseded report.
    #[tokio::test]
    async fn stale_claim_token_enqueue_fails_closed_without_duplicate_job_row() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 2);
        let row = staged_inbox_row("bot-stale-enqueue", 9821);
        assert!(matches!(
            pool.stage_pending_report(&row).expect("stage"),
            StagePendingOutcome::Inserted(_)
        ));
        let key = row.report_key.clone();

        // The stale drainer claims, then a newer drainer re-claims after the
        // lease expires — the stale token is permanently superseded.
        let t0 = 7_000_000_i64;
        let stale = pool
            .claim_pending_reports_for_drain(32, 100, t0)
            .expect("stale claim");
        assert_eq!(stale.len(), 1);
        let stale_token = stale[0].claim_token.clone();
        let reclaimed = pool
            .claim_pending_reports_for_drain(32, 30_000, t0 + 1_000)
            .expect("reclaim");
        assert_eq!(reclaimed.len(), 1);
        let fresh_token = reclaimed[0].claim_token.clone();
        assert_ne!(stale_token, fresh_token);
        let jobs_before = jobs_row_count(&pool);

        // The stale drainer tries to spawn a digestion job for the row it no
        // longer owns: enqueue must fail closed and roll the insert back.
        let error = pool
            .enqueue(
                background_input_claiming("stale enqueue", "prompt", &key)
                    .with_inbox_claim_tokens(HashMap::from([(key.clone(), stale_token.clone())])),
                |_job: HubBotJobRecord, _token: CancellationToken, _rx: SteeringReceiver| async {
                    Ok("done".to_owned())
                },
            )
            .expect_err("stale claim token enqueue must fail closed");
        assert!(
            matches!(&error, JobsError::StaleInboxClaimToken(reason) if reason.contains(&key)),
            "enqueue must fail with StaleInboxClaimToken naming the row: {error}"
        );
        assert_eq!(
            jobs_row_count(&pool),
            jobs_before,
            "the rolled-back enqueue must commit ZERO duplicate job rows"
        );
        let (status, _, token, _, _) = inbox_claim_state(&pool, &key);
        assert_eq!(
            status, "pending",
            "the superseded row stays pending for the newer claimant's dispatch"
        );
        assert_eq!(token.as_deref(), Some(fresh_token.as_str()));
    }

    /// G1-B — lease renewal: `renew_pending_report_lease` extends only the
    /// claims the dispatcher still owns. A renewed lease blocks the live
    /// reconciler's re-claim (no double dispatch during an unbounded
    /// open-job wait), while a superseded or settled row renews ZERO rows
    /// so the caller aborts the dispatch.
    #[test]
    fn renew_pending_report_lease_extends_owned_claims_and_rejects_superseded_ones() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 2);
        let row = staged_inbox_row("bot-renew", 9831);
        assert!(matches!(
            pool.stage_pending_report(&row).expect("stage"),
            StagePendingOutcome::Inserted(_)
        ));
        let key = row.report_key.clone();
        let t0 = 8_000_000_i64;

        // Short (500ms) lease, then renewal with the 30s default.
        let claimed = pool
            .claim_specific_pending_reports(std::slice::from_ref(&key), 500, t0)
            .expect("claim");
        assert_eq!(claimed.len(), 1);
        let token = claimed[0].claim_token.clone();
        let now = t0 + 400;
        assert_eq!(
            pool.renew_pending_report_lease(&[(key.clone(), token.clone())], 30_000, now)
                .expect("renew"),
            1,
            "the still-owned claim renews exactly one row"
        );
        let (_, _, _, lease, _) = inbox_claim_state(&pool, &key);
        assert_eq!(lease, Some(now + 30_000), "the lease deadline is extended");
        // The original (expired-at t0+500) lease no longer exists: the live
        // reconciler CANNOT re-claim the row during the renewed window.
        assert!(
            pool.claim_pending_reports_for_drain(32, 30_000, t0 + 600)
                .expect("reconciler claim")
                .is_empty(),
            "a renewed lease blocks the reconciler's re-claim"
        );

        // Superseded token: renewal returns 0 (the caller must abort).
        assert_eq!(
            pool.renew_pending_report_lease(&[(key.clone(), "superseded".to_owned())], 30_000, now)
                .expect("superseded renew"),
            0,
            "a superseded claim token renews nothing"
        );
        // Empty claim list is an explicit no-op (legacy id-less dispatch).
        assert_eq!(
            pool.renew_pending_report_lease(&[], 30_000, now)
                .expect("empty renew"),
            0
        );
    }

    /// G1-B — `steer_job_with_pending_reports` commits the steering note and
    /// the `pending -> queued` inbox attach in ONE transaction: the row binds
    /// to the steered job (settlement then owns it), and a stale claim token
    /// rolls BOTH back — the steering note is never recorded without its
    /// rows.
    #[tokio::test]
    async fn steer_with_pending_reports_attaches_rows_and_rolls_back_together() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 2);
        let row = staged_inbox_row("bot-steer", 9841);
        assert!(matches!(
            pool.stage_pending_report(&row).expect("stage"),
            StagePendingOutcome::Inserted(_)
        ));
        let key = row.report_key.clone();
        let t0 = 9_000_000_i64;
        let claimed = pool
            .claim_specific_pending_reports(std::slice::from_ref(&key), 30_000, t0)
            .expect("claim");
        assert_eq!(claimed.len(), 1);
        let token = claimed[0].claim_token.clone();

        // A running job whose executor polls the steering channel.
        let record = pool
            .enqueue(
                HubBotJobInput::background("steerable report turn", "prompt"),
                |_job: HubBotJobRecord,
                 _token: CancellationToken,
                 steering: SteeringReceiver| async move {
                    loop {
                        if let Some(note) = steering.take().pop() {
                            return Ok(format!("steered: {note}"));
                        }
                        tokio::time::sleep(Duration::from_millis(5)).await;
                    }
                },
            )
            .expect("enqueue steerable job");
        wait_until(|| pool.running_len() == 1).await;

        // Steer WITH the claimed row: note recorded + row queued, atomically.
        pool.steer_job_with_pending_reports(
            record.id,
            "스티어 보고 반영 지시",
            &PendingReportAttach {
                report_keys: vec![key.clone()],
                claim_tokens: HashMap::from([(key.clone(), token.clone())]),
                followup_prompt: None,
                report_context_json: None,
            },
        )
        .expect("steer with pending reports");
        let (status, _, _, lease, _) = inbox_claim_state(&pool, &key);
        let target = pool
            .lock_db()
            .query_row(
                "SELECT target_job_id FROM hubbot_pending_report_inbox WHERE report_key = ?",
                params![&key],
                |row| row.get::<_, Option<i64>>(0),
            )
            .expect("target job");
        assert_eq!(status, "queued");
        assert_eq!(target, Some(record.id));
        assert!(lease.is_none(), "the lease clears on the queued transition");
        let job = pool.get_job(record.id).expect("get").expect("present");
        assert_eq!(
            job.steering_notes(),
            vec!["스티어 보고 반영 지시".to_owned()],
            "the steering note is recorded with the attach"
        );

        // The job settles from the steering note: the attached row settles
        // `applied` WITH the steered job in the same commit.
        wait_until(|| {
            pool.get_job(record.id)
                .expect("get")
                .expect("present")
                .is_terminal()
        })
        .await;
        let (status, applied_at, _) = {
            let conn = pool.lock_db();
            inbox_row_state(&conn, &key)
        };
        assert_eq!(status, "applied");
        assert!(applied_at.is_some());

        // Stale token steer: the note AND the attach roll back together.
        let second = staged_inbox_row("bot-steer", 9842);
        assert!(matches!(
            pool.stage_pending_report(&second).expect("stage"),
            StagePendingOutcome::Inserted(_)
        ));
        let second_key = second.report_key.clone();
        let second_claim = pool
            .claim_specific_pending_reports(std::slice::from_ref(&second_key), 100, t0)
            .expect("second claim");
        assert_eq!(second_claim.len(), 1);
        let stale_token = second_claim[0].claim_token.clone();
        // A newer drainer supersedes it after the short lease expires.
        let reclaimed = pool
            .claim_pending_reports_for_drain(32, 30_000, t0 + 1_000)
            .expect("reclaim");
        assert_eq!(reclaimed.len(), 1);
        let fresh_token = reclaimed[0].claim_token.clone();

        let steerable = pool
            .enqueue(
                HubBotJobInput::background("steerable two", "prompt"),
                |_job: HubBotJobRecord,
                 _token: CancellationToken,
                 steering: SteeringReceiver| async move {
                    loop {
                        if let Some(note) = steering.take().pop() {
                            return Ok(format!("steered: {note}"));
                        }
                        tokio::time::sleep(Duration::from_millis(5)).await;
                    }
                },
            )
            .expect("enqueue second steerable");
        wait_until(|| pool.running_len() == 1).await;
        let notes_before = pool
            .get_job(steerable.id)
            .expect("get")
            .expect("present")
            .steering_notes();
        let error = pool
            .steer_job_with_pending_reports(
                steerable.id,
                "스테일 토큰 스티어",
                &PendingReportAttach {
                    report_keys: vec![second_key.clone()],
                    claim_tokens: HashMap::from([(second_key.clone(), stale_token)]),
                    followup_prompt: None,
                    report_context_json: None,
                },
            )
            .expect_err("stale token steer must fail closed");
        assert!(
            matches!(&error, JobsError::StaleInboxClaimToken(reason) if reason.contains(&second_key)),
            "steer must fail with StaleInboxClaimToken: {error}"
        );
        // The rollback removed BOTH sides: no note recorded, no attach.
        assert_eq!(
            pool.get_job(steerable.id)
                .expect("get")
                .expect("present")
                .steering_notes(),
            notes_before,
            "the steering note rolled back with the failed attach"
        );
        let (status, _, token, _, _) = inbox_claim_state(&pool, &second_key);
        assert_eq!(status, "pending");
        assert_eq!(token.as_deref(), Some(fresh_token.as_str()));
        let _ = pool.cancel_job(steerable.id, None);
    }

    /// G1-B Test 5 — expired leases are reclaimed once and the bounded
    /// retry budget dead-letters over-budget rows explicitly `unapplied`
    /// (`drain_retry_budget_exhausted`), while a config-absent release
    /// (`consume_attempt = false`) rolls the budget back so
    /// `awaiting_config` rows can never be dead-lettered by config-absent
    /// ticks.
    #[test]
    fn expired_lease_reclaimed_and_retry_budget_exhaustion_dead_letters_unapplied() {
        let db = TestDb::new();
        let (pool, _) = pool_with_reports(&db, 2);
        let row = staged_inbox_row("bot-budget", 9901);
        assert!(matches!(
            pool.stage_pending_report(&row).expect("stage"),
            StagePendingOutcome::Inserted(_)
        ));
        let key = row.report_key.clone();
        let t0 = 6_000_000_i64;

        // First claim: attempts 1, lease 100ms.
        let first = pool
            .claim_pending_reports_for_drain(32, 100, t0)
            .expect("first claim");
        assert_eq!(first.len(), 1);
        let token = first[0].claim_token.clone();
        // While the lease is active the stalled row is not claimable.
        assert!(
            pool.claim_pending_reports_for_drain(32, 100, t0 + 50)
                .expect("active lease claim")
                .is_empty()
        );

        // A release with a WRONG token is a no-op (exact binding).
        assert_eq!(
            pool.release_pending_report_claim(
                &[(key.clone(), "not-the-token".to_owned())],
                Some("wrong token"),
                false
            )
            .expect("wrong-token release"),
            0,
            "a wrong claim token must release nothing"
        );

        // Config vanished between the check and the dispatch: the release
        // rolls the consumed attempt back and clears the claim fields, so an
        // awaiting_config row never burns budget on config-absent ticks.
        assert_eq!(
            pool.release_pending_report_claim(
                &[(key.clone(), token.clone())],
                Some("config vanished before dispatch"),
                false
            )
            .expect("rollback release"),
            1
        );
        let (status, attempts, claim_token, lease, last_error) = inbox_claim_state(&pool, &key);
        assert_eq!(status, "pending");
        assert_eq!(attempts, 0, "consume_attempt=false rolls the budget back");
        assert!(claim_token.is_none() && lease.is_none());
        assert_eq!(
            last_error.as_deref(),
            Some("config vanished before dispatch")
        );

        // Consume the full retry budget through expired-lease reclaims.
        let mut now = t0 + 1_000;
        for attempt in 1..=MAX_INBOX_DRAIN_ATTEMPTS {
            let claimed = pool
                .claim_pending_reports_for_drain(32, 100, now)
                .expect("budget claim");
            assert_eq!(
                claimed.len(),
                1,
                "claim #{attempt} reclaims the expired lease"
            );
            now += 1_000;
        }
        let (_, attempts, _, _, _) = inbox_claim_state(&pool, &key);
        assert_eq!(attempts, MAX_INBOX_DRAIN_ATTEMPTS);

        // The next claim round dead-letters the over-budget row instead of
        // returning it: explicitly `unapplied` with the budget reason.
        let dead = pool
            .claim_pending_reports_for_drain(32, 100, now)
            .expect("dead-letter claim");
        assert!(
            dead.is_empty(),
            "a budget-exhausted row must no longer be claimable"
        );
        let (status, applied_at, reason) = {
            let conn = pool.lock_db();
            inbox_row_state(&conn, &key)
        };
        assert_eq!(status, "unapplied");
        assert!(applied_at.is_none());
        assert!(
            reason
                .as_deref()
                .is_some_and(|reason| reason.starts_with("drain_retry_budget_exhausted")),
            "budget exhaustion reason preserved for inspection: {reason:?}"
        );
        let (_, attempts, claim_token, lease, _) = inbox_claim_state(&pool, &key);
        assert_eq!(attempts, MAX_INBOX_DRAIN_ATTEMPTS);
        assert!(claim_token.is_none() && lease.is_none());
    }
}
