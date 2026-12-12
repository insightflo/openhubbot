#![forbid(unsafe_code)]
//! Two-session HubBot engine: an immediate foreground chat session and a
//! durable background work-session pool.
//!
//! The engine deliberately keeps policy decisions in `hubbot-policy-core` and
//! broker/tool execution in this crate's existing modules. This file only
//! orchestrates those primitives into the foreground/background lifecycle.

use crate::broker_client::{BrokerClient, BrokerContext};
use crate::config::HubBotConfig;
use crate::decision::{DecisionEngine, DecisionMode, DecisionTelemetry, Tier0Intent};
use crate::guidelines::{SystemPromptInput, build_system_prompt, sanitize_voice_reply};
use crate::jobs::{
    HubBotJobInput, HubBotJobRecord, HubBotJobStatus, JobsError, WorkSessionPool,
    format_job_start_ack, format_jobs_context_block,
};
use crate::llm::{HubBotLlmClient, LlmError, LlmMessage};
use crate::skills::render_active_skills_section;
use crate::tools::{
    HUBBOT_ROOM_ID, HubBotAction, JobActionHandler, PeerInfo, action_preview_lines, action_summary,
    coalesce_actions, denial_message, evaluate_action, execute_broker_action_with_jobs,
    hubbot_tool_definitions, parse_peer_infos, parse_tool_call,
};
use hubbot_policy_core::{
    DECISION_ALLOW, DECISION_DENY, DECISION_REQUIRE_CONFIRMATION, clamp_staged_batch,
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::collections::{HashMap, VecDeque};
use std::path::Path;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use thiserror::Error;
use tokio::sync::{mpsc, oneshot};
use tokio::task::JoinHandle;
use tokio_util::sync::CancellationToken;

const MAX_TOOL_ROUNDS: usize = 5;
const MAX_PENDING_BATCH_AGE_MS: u64 = 10 * 60 * 1000;
const MAX_BOT_REPORTS: usize = 20;
const FOREGROUND_SLOT_KEY: &str = HUBBOT_ROOM_ID;
const VOICE_BUDGET_MS: u64 = 30_000;
const DETACHED_JOB_PREFIX: &str = "foreground-turn";

/// Engine construction and lifecycle errors.
#[derive(Debug, Error)]
pub enum EngineError {
    #[error("job pool error: {0}")]
    Jobs(#[from] JobsError),
    #[error("broker error: {0}")]
    Broker(#[from] crate::broker_client::BrokerError),
    #[error("LLM error: {0}")]
    Llm(#[from] crate::llm::LlmError),
    #[error("invalid engine input: {0}")]
    InvalidInput(String),
}

/// One pending multi-action confirmation batch.
#[derive(Clone, Debug, PartialEq)]
pub struct PendingBatch {
    pub id: String,
    pub sender_id: String,
    pub actions: Vec<HubBotAction>,
    pub summary: String,
    pub preview: String,
    pub created_at_ms: u64,
    pub expires_at_ms: u64,
}

impl PendingBatch {
    fn expired(&self, now_ms: u64) -> bool {
        now_ms >= self.expires_at_ms
    }
}

/// Foreground turn payload proxied by the Bun broker.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct HubBotTurnRequest {
    pub sender_id: String,
    pub text: String,
    pub message_id: Option<i64>,
    pub voice_call: bool,
    pub config: HubBotConfig,
    pub mode: String,
    pub history: Vec<Value>,
}

/// Immediate response returned to the broker for one foreground turn.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct HubBotTurnResponse {
    pub ok: bool,
    pub text: String,
    pub staged: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub action_id: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub job_id: Option<i64>,
    pub detached: bool,
}

impl HubBotTurnResponse {
    fn text(text: impl Into<String>) -> Self {
        Self {
            ok: true,
            text: text.into(),
            staged: false,
            action_id: None,
            job_id: None,
            detached: false,
        }
    }

    fn accepted_without_text(detached: bool) -> Self {
        Self {
            ok: true,
            text: String::new(),
            staged: false,
            action_id: None,
            job_id: None,
            detached,
        }
    }

    fn fallback() -> Self {
        Self {
            ok: false,
            text: String::new(),
            staged: false,
            action_id: None,
            job_id: None,
            detached: false,
        }
    }
}

/// Report intake payload sent whenever another bot reports back to HubBot.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct BotReportInput {
    pub bot_id: String,
    pub bot_name: String,
    pub text: String,
    pub report_message_id: Option<i64>,
}

#[derive(Clone, Debug, Default)]
struct TurnExecutionOutput {
    text: String,
    staged: bool,
    action_id: Option<String>,
    job_id: Option<i64>,
}

#[derive(Debug)]
enum TurnExecutionError {
    Cancelled,
    Engine(EngineError),
    Message(String),
}

impl TurnExecutionError {
    fn display_message(&self) -> String {
        match self {
            Self::Cancelled => "cancelled".to_owned(),
            Self::Engine(EngineError::Llm(error)) => error.to_string(),
            Self::Engine(error) => error.to_string(),
            Self::Message(message) => message.clone(),
        }
    }

    fn should_fallback_to_bun(&self) -> bool {
        matches!(
            self,
            Self::Engine(EngineError::Llm(
                LlmError::UnsupportedProvider(_) | LlmError::InvalidConfig(_)
            ))
        )
    }
}

type TurnExecutionResult = Result<TurnExecutionOutput, TurnExecutionError>;

struct ForegroundSlot {
    turn_id: u64,
    token: CancellationToken,
    entered_work_phase: Arc<AtomicBool>,
    completed: Arc<AtomicBool>,
    handle: Arc<Mutex<Option<JoinHandle<crate::jobs::JobExecutionResult>>>>,
    sender_id: String,
    text: String,
}

/// Parse a wire job-status string into the durable status enum.
pub fn parse_job_status(value: &str) -> Option<HubBotJobStatus> {
    match value.trim().to_ascii_lowercase().as_str() {
        "queued" => Some(HubBotJobStatus::Queued),
        "running" => Some(HubBotJobStatus::Running),
        "completed" => Some(HubBotJobStatus::Completed),
        "failed" => Some(HubBotJobStatus::Failed),
        "cancelled" | "canceled" => Some(HubBotJobStatus::Cancelled),
        _ => None,
    }
}

fn compact_control_text(text: &str) -> String {
    text.trim()
        .to_ascii_lowercase()
        .chars()
        .filter(|ch| ch.is_alphanumeric() || ('\u{ac00}'..='\u{d7a3}').contains(ch) || *ch == 'ㅇ')
        .collect()
}

/// Whether the user reply is an affirmative confirmation for a staged batch.
pub fn is_confirm_text(text: &str) -> bool {
    let compact = compact_control_text(text);
    matches!(
        compact.as_str(),
        "확인바로실행"
            | "확인"
            | "실행"
            | "진행"
            | "진행해"
            | "진행해줘"
            | "확인해"
            | "확인해줘"
            | "yes"
            | "ok"
            | "okay"
            | "ㅇㅇ"
            | "네"
            | "좋아"
            | "go"
    )
}

/// Whether the user reply cancels a staged batch.
pub fn is_cancel_text(text: &str) -> bool {
    let compact = compact_control_text(text);
    matches!(
        compact.as_str(),
        "취소" | "cancel" | "아니오" | "아니" | "no" | "그만" | "중단"
    )
}

fn now_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64
}

fn lock_mutex<'a, T>(mutex: &'a Mutex<T>) -> MutexGuard<'a, T> {
    mutex.lock().unwrap_or_else(|error| error.into_inner())
}

fn clip_chars(text: &str, max_chars: usize) -> String {
    let mut chars = text.chars();
    let clipped = chars.by_ref().take(max_chars).collect::<String>();
    if chars.next().is_some() {
        format!("{clipped}…")
    } else {
        clipped
    }
}

/// Remove trailing `[선택지]` blocks. Execution messages occasionally embed a
/// single-action menu; batch output owns the only menu so duplicates do not
/// accumulate at the bottom.
pub fn strip_trailing_choice_blocks(text: &str) -> String {
    let mut current = text.trim_end().to_owned();
    loop {
        if let Some(position) = current.rfind("\n[선택지]") {
            current.truncate(position);
            current = current.trim_end().to_owned();
            continue;
        }
        if current.starts_with("[선택지]") {
            let remainder = current
                .lines()
                .skip_while(|line| {
                    line.trim() == "[선택지]"
                        || line.trim().starts_with("✅")
                        || line.trim().starts_with("❌")
                        || line.trim().is_empty()
                })
                .collect::<Vec<_>>()
                .join("\n");
            return remainder.trim().to_owned();
        }
        return current;
    }
}

fn action_identity(action: &HubBotAction) -> String {
    serde_json::to_string(action).unwrap_or_else(|_| action.tool_name().to_owned())
}

fn extract_job_id(data: &Value) -> Option<i64> {
    data.get("job_id").and_then(Value::as_i64).or_else(|| {
        data.get("job")
            .and_then(|job| job.get("id"))
            .and_then(Value::as_i64)
    })
}

#[derive(Clone)]
struct BackgroundRuntime {
    broker: Arc<BrokerClient>,
    pool: WorkSessionPool,
    config: HubBotConfig,
}

/// Synchronous adapter exposed to `tools.rs` for job actions.
struct EngineJobActionHandler {
    runtime: BackgroundRuntime,
    batch_id: Option<String>,
    source_room_id: Option<String>,
    requested_by: Option<String>,
}

impl EngineJobActionHandler {
    fn job_input(&self, title: &str, prompt: &str, allow_safe_outreach: bool) -> HubBotJobInput {
        let mut input =
            HubBotJobInput::background(title, prompt).allowing_safe_outreach(allow_safe_outreach);
        if let Some(batch_id) = &self.batch_id {
            input = input.in_batch(batch_id.clone());
        }
        if let Some(room_id) = &self.source_room_id {
            input = input.from_room(room_id.clone());
        }
        if let Some(actor) = &self.requested_by {
            input = input.requested_by(actor.clone());
        }
        input
    }
}

impl JobActionHandler for EngineJobActionHandler {
    fn list_background_jobs(&self, status: Option<&str>, limit: usize) -> Result<Value, String> {
        let status = status.and_then(parse_job_status);
        let jobs = self
            .runtime
            .pool
            .list_jobs(status, limit)
            .map_err(|error| format!("백그라운드 작업 조회 실패: {error}"))?;
        Ok(json!({
            "jobs": jobs,
            "count": jobs.len(),
            "runtime": "rust-rig",
        }))
    }

    fn start_background_job(
        &self,
        title: &str,
        prompt: &str,
        allow_safe_outreach: bool,
    ) -> Result<Value, String> {
        let input = self.job_input(title, prompt, allow_safe_outreach);
        let job = spawn_background_job_with_runtime(&self.runtime, input)
            .map_err(|error| format!("백그라운드 작업 접수 실패: {error}"))?;
        Ok(json!({
            "job": job,
            "job_id": job.id,
            "ack": format_job_start_ack(&job),
        }))
    }

    fn message_background_job(&self, job_id: i64, message: &str) -> Result<Value, String> {
        self.runtime
            .pool
            .steer_job(job_id, message)
            .map_err(|error| format!("백그라운드 작업 후속 지시 실패: {error}"))?;
        let job = self
            .runtime
            .pool
            .get_job(job_id)
            .map_err(|error| format!("백그라운드 작업 조회 실패: {error}"))?
            .ok_or_else(|| format!("백그라운드 작업 #{job_id}을(를) 찾을 수 없습니다."))?;
        Ok(json!({"job": job, "job_id": job_id}))
    }

    fn cancel_background_job(&self, job_id: i64, reason: Option<&str>) -> Result<Value, String> {
        let job = self
            .runtime
            .pool
            .cancel_job(job_id, reason)
            .map_err(|error| format!("백그라운드 작업 취소 실패: {error}"))?;
        Ok(json!({"job": job, "job_id": job_id}))
    }
}

/// Two-session HubBot engine. Clones are cheap handles over shared state.
#[derive(Clone)]
pub struct HubBotEngine {
    broker: Arc<BrokerClient>,
    pool: WorkSessionPool,
    foreground: Arc<Mutex<HashMap<String, ForegroundSlot>>>,
    pending_batches: Arc<Mutex<HashMap<String, PendingBatch>>>,
    bot_reports: Arc<Mutex<VecDeque<BotReportInput>>>,
    turn_counter: Arc<AtomicU64>,
    batch_counter: Arc<AtomicU64>,
    decision_stats: Arc<Mutex<DecisionTelemetry>>,
    last_auth_config: Arc<Mutex<Option<HubBotConfig>>>,
}

impl HubBotEngine {
    /// Open an engine and its SQLite-backed work pool. Completion reports are
    /// posted back to HubBot's direct room through the broker asynchronously.
    pub fn open(
        broker: Arc<BrokerClient>,
        db_path: impl AsRef<Path>,
        max_concurrent_jobs: usize,
    ) -> Result<Self, EngineError> {
        let report_broker = Arc::clone(&broker);
        let pool = WorkSessionPool::new(db_path, max_concurrent_jobs, move |report| {
            let broker = Arc::clone(&report_broker);
            tokio::spawn(async move {
                if let Err(error) = broker
                    .post_hubbot_message(&report.text, Some(HUBBOT_ROOM_ID), None, None)
                    .await
                {
                    tracing::warn!(error = %error, "failed to post HubBot job report");
                }
            });
        })?;
        Ok(Self::new(broker, pool))
    }

    /// Build an engine around an already configured work pool.
    pub fn new(broker: Arc<BrokerClient>, pool: WorkSessionPool) -> Self {
        Self {
            broker,
            pool,
            foreground: Arc::new(Mutex::new(HashMap::new())),
            pending_batches: Arc::new(Mutex::new(HashMap::new())),
            bot_reports: Arc::new(Mutex::new(VecDeque::new())),
            turn_counter: Arc::new(AtomicU64::new(1)),
            batch_counter: Arc::new(AtomicU64::new(1)),
            decision_stats: Arc::new(Mutex::new(DecisionTelemetry::default())),
            last_auth_config: Arc::new(Mutex::new(None)),
        }
    }

    fn record_turn_config(&self, cfg: &HubBotConfig) {
        let mut guard = lock_mutex(&self.last_auth_config);
        let provider = cfg.canonical_provider();
        if provider == "none" {
            *guard = None;
            return;
        }
        let has_credentials = !cfg.api_key.trim().is_empty()
            || !cfg.oauth_token.trim().is_empty()
            || !cfg.decision_api_key.trim().is_empty();
        if has_credentials {
            *guard = Some(cfg.clone());
        } else if guard
            .as_ref()
            .is_some_and(|cached| cached.canonical_provider() != provider)
        {
            *guard = None;
        }
    }

    fn clear_cached_auth_config(&self) {
        *lock_mutex(&self.last_auth_config) = None;
    }

    fn cached_auth_config(&self) -> Option<HubBotConfig> {
        lock_mutex(&self.last_auth_config).clone()
    }

    /// The durable background work-session pool.
    pub fn pool(&self) -> &WorkSessionPool {
        &self.pool
    }

    /// Aggregate privacy-safe decision telemetry.
    pub fn decision_stats(&self) -> DecisionTelemetry {
        lock_mutex(&self.decision_stats).clone()
    }

    /// Number of currently retained bot report context entries.
    pub fn bot_report_len(&self) -> usize {
        lock_mutex(&self.bot_reports).len()
    }

    /// Store one bounded bot report for immediate foreground context.
    pub fn handle_bot_report(&self, input: BotReportInput) -> bool {
        if input.text.trim().is_empty() {
            return false;
        }
        let mut reports = lock_mutex(&self.bot_reports);
        if reports.len() >= MAX_BOT_REPORTS {
            reports.pop_front();
        }
        reports.push_back(input);
        true
    }

    /// Enqueue one background job using a fresh broker context when possible.
    pub async fn spawn_background_job(
        &self,
        input: HubBotJobInput,
    ) -> Result<HubBotJobRecord, EngineError> {
        let mut context = self.broker.fetch_context().await.unwrap_or_default();
        if context.config.canonical_provider() == "none" {
            self.clear_cached_auth_config();
        } else if let Some(cached) = self.cached_auth_config() {
            context.config = context.config.overlay_cached_credentials(&cached);
        }
        self.spawn_background_job_with_config(input, context.config)
    }

    /// Enqueue one background job with an explicit configuration snapshot.
    pub fn spawn_background_job_with_config(
        &self,
        input: HubBotJobInput,
        config: HubBotConfig,
    ) -> Result<HubBotJobRecord, EngineError> {
        let runtime = BackgroundRuntime {
            broker: Arc::clone(&self.broker),
            pool: self.pool.clone(),
            config,
        };
        Ok(spawn_background_job_with_runtime(&runtime, input)?)
    }

    /// Handle one foreground user turn. This function never blocks the new
    /// turn behind an older work-phase turn: older pre-tool turns are cancelled,
    /// while older work-phase turns are adopted by the durable pool.
    pub async fn handle_turn(&self, request: HubBotTurnRequest) -> HubBotTurnResponse {
        let _foreground_guard = self.pool.enter_foreground_turn();
        self.prune_expired_batches();

        if request.sender_id.trim().is_empty() || request.text.trim().is_empty() {
            return HubBotTurnResponse::text("보내실 내용을 입력해 주세요.");
        }

        self.record_turn_config(&request.config);
        if request.mode.trim().eq_ignore_ascii_case("builtin_stage1") {
            return HubBotTurnResponse::fallback();
        }

        self.detach_or_cancel_previous(&request);

        let turn_id = self.turn_counter.fetch_add(1, Ordering::Relaxed);
        let token = CancellationToken::new();
        let entered_work_phase = Arc::new(AtomicBool::new(false));
        let completed = Arc::new(AtomicBool::new(false));
        let (result_tx, result_rx) = oneshot::channel::<TurnExecutionResult>();

        let engine = self.clone();
        let worker_request = request.clone();
        let worker_token = token.clone();
        let worker_entered = Arc::clone(&entered_work_phase);
        let worker_completed = Arc::clone(&completed);
        let handle = tokio::spawn(async move {
            let outcome = engine
                .execute_turn_request(worker_request, worker_token, worker_entered)
                .await;
            worker_completed.store(true, Ordering::SeqCst);
            let job_outcome = match &outcome {
                Ok(output) => Ok(if output.text.trim().is_empty() {
                    "foreground turn completed without immediate text".to_owned()
                } else {
                    clip_chars(&output.text, 3000)
                }),
                Err(error) => Err(error.display_message()),
            };
            let _ = result_tx.send(outcome);
            job_outcome
        });

        let slot = ForegroundSlot {
            turn_id,
            token,
            entered_work_phase,
            completed,
            handle: Arc::new(Mutex::new(Some(handle))),
            sender_id: request.sender_id.clone(),
            text: request.text.clone(),
        };
        lock_mutex(&self.foreground).insert(FOREGROUND_SLOT_KEY.to_owned(), slot);

        let response = match result_rx.await {
            Ok(Ok(output)) => HubBotTurnResponse {
                ok: true,
                text: output.text,
                staged: output.staged,
                action_id: output.action_id,
                job_id: output.job_id,
                detached: false,
            },
            Ok(Err(error)) => match error {
                TurnExecutionError::Cancelled => HubBotTurnResponse::accepted_without_text(true),
                other if other.should_fallback_to_bun() => HubBotTurnResponse::fallback(),
                other => HubBotTurnResponse::text(format!(
                    "⚠️ 요청 처리 중 오류가 발생했습니다: {}",
                    clip_chars(&other.display_message(), 500)
                )),
            },
            Err(_) => HubBotTurnResponse::accepted_without_text(true),
        };

        self.cleanup_finished_slot(turn_id);
        response
    }

    fn detach_or_cancel_previous(&self, request: &HubBotTurnRequest) {
        let previous = lock_mutex(&self.foreground).remove(FOREGROUND_SLOT_KEY);
        let Some(previous) = previous else {
            return;
        };
        if previous.completed.load(Ordering::SeqCst) {
            return;
        }
        if !previous.entered_work_phase.load(Ordering::SeqCst) {
            previous.token.cancel();
            return;
        }

        let handle = lock_mutex(&previous.handle).take();
        let Some(handle) = handle else {
            return;
        };
        let title = format!(
            "{DETACHED_JOB_PREFIX} #{}: {}",
            previous.turn_id,
            clip_chars(&previous.text, 80)
        );
        let input = HubBotJobInput::background(title, previous.text.clone())
            .from_room(HUBBOT_ROOM_ID)
            .requested_by(previous.sender_id.clone());
        match self
            .pool
            .register_detached(input, previous.token.clone(), handle)
        {
            Ok(job) => {
                tracing::info!(
                    job_id = job.id,
                    turn_id = previous.turn_id,
                    sender = %request.sender_id,
                    "foreground turn auto-detached into work pool"
                );
            }
            Err(error) => {
                tracing::error!(error = %error, "failed to register detached foreground turn");
            }
        }
    }

    fn cleanup_finished_slot(&self, turn_id: u64) {
        let mut slots = lock_mutex(&self.foreground);
        if slots
            .get(FOREGROUND_SLOT_KEY)
            .is_some_and(|slot| slot.turn_id == turn_id)
        {
            slots.remove(FOREGROUND_SLOT_KEY);
        }
    }

    fn prune_expired_batches(&self) {
        let now = now_ms();
        lock_mutex(&self.pending_batches).retain(|_, batch| !batch.expired(now));
    }

    fn merge_decision_stats(&self, snapshot: &DecisionTelemetry) {
        let mut stats = lock_mutex(&self.decision_stats);
        stats.total_calls = stats.total_calls.saturating_add(snapshot.total_calls);
        stats.tier0_skips = stats.tier0_skips.saturating_add(snapshot.tier0_skips);
        stats.tier1_calls = stats.tier1_calls.saturating_add(snapshot.tier1_calls);
        stats.shadow_calls = stats.shadow_calls.saturating_add(snapshot.shadow_calls);
        stats.on_calls = stats.on_calls.saturating_add(snapshot.on_calls);
        stats.errors = stats.errors.saturating_add(snapshot.errors);
        if snapshot.last_input_hash.is_some() {
            stats.last_input_hash = snapshot.last_input_hash.clone();
        }
    }

    async fn execute_turn_request(
        &self,
        request: HubBotTurnRequest,
        cancellation: CancellationToken,
        entered_work_phase: Arc<AtomicBool>,
    ) -> TurnExecutionResult {
        let budget_ms = if request.voice_call {
            request
                .config
                .voice_call_timeout_ms
                .clamp(1, VOICE_BUDGET_MS)
        } else {
            0
        };
        let result = if request.voice_call {
            match tokio::time::timeout(
                Duration::from_millis(budget_ms),
                self.execute_turn_inner(request.clone(), cancellation, entered_work_phase),
            )
            .await
            {
                Ok(result) => result,
                Err(_) => Err(TurnExecutionError::Message(
                    "voice turn exceeded the 30 second budget".to_owned(),
                )),
            }
        } else {
            self.execute_turn_inner(request.clone(), cancellation, entered_work_phase)
                .await
        };
        result.map(|mut output| {
            if request.voice_call {
                output.text = sanitize_voice_reply(&output.text);
                if output.staged {
                    // Voice calls never speak card menus; the staged batch remains
                    // available for the next text confirmation, but the spoken
                    // reply only states that confirmation is needed.
                    output.text = sanitize_voice_reply(
                        "실행 전 확인이 필요합니다. 화면의 확인 버튼이나 '확인'이라고 답해 주세요.",
                    );
                }
            }
            output
        })
    }

    async fn execute_turn_inner(
        &self,
        request: HubBotTurnRequest,
        cancellation: CancellationToken,
        entered_work_phase: Arc<AtomicBool>,
    ) -> TurnExecutionResult {
        if cancellation.is_cancelled() {
            return Err(TurnExecutionError::Cancelled);
        }

        if is_cancel_text(&request.text) {
            let cancelled = self.cancel_pending_batch(&request.sender_id);
            return Ok(TurnExecutionOutput {
                text: cancelled,
                ..TurnExecutionOutput::default()
            });
        }
        if is_confirm_text(&request.text) {
            if let Some(output) = self
                .confirm_pending_batch(&request, cancellation.clone(), entered_work_phase)
                .await?
            {
                return Ok(output);
            }
            return Ok(TurnExecutionOutput {
                text: "현재 확인 대기 중인 작업이 없습니다.".to_owned(),
                ..TurnExecutionOutput::default()
            });
        }

        let mut context = self.load_context(&request).await;
        if let Some(fast_answer) = self.try_decision_fast_path(&request.text, &context).await {
            return Ok(TurnExecutionOutput {
                text: fast_answer,
                ..TurnExecutionOutput::default()
            });
        }

        self.run_foreground_agent_loop(
            &request,
            &mut context,
            cancellation,
            entered_work_phase,
            false,
        )
        .await
    }

    async fn load_context(&self, request: &HubBotTurnRequest) -> BrokerContext {
        self.record_turn_config(&request.config);
        match self.broker.fetch_context().await {
            Ok(mut context) => {
                if request.config.canonical_provider() == "none"
                    && context.config.canonical_provider() == "none"
                {
                    self.clear_cached_auth_config();
                } else {
                    context.config = context.config.merge_authenticated(&request.config);
                }
                if context.mode.trim().is_empty() {
                    context.mode = request.mode.clone();
                }
                if context.recent_messages.is_empty() {
                    context.recent_messages = request.history.clone();
                }
                context
            }
            Err(error) => {
                tracing::debug!(error = %error, "broker context unavailable; using turn payload");
                BrokerContext {
                    config: request.config.clone(),
                    mode: request.mode.clone(),
                    recent_messages: request.history.clone(),
                    ..BrokerContext::default()
                }
            }
        }
    }

    async fn try_decision_fast_path(&self, input: &str, context: &BrokerContext) -> Option<String> {
        let engine = DecisionEngine::from_config(&context.config);
        let mode = engine.mode();
        if mode == DecisionMode::Off {
            return None;
        }
        let timeout = engine.recommended_fast_path_timeout();
        let engine = engine.with_timeout(timeout);
        let outcome = engine.evaluate(input).await;
        self.merge_decision_stats(&engine.telemetry_snapshot());
        if mode != DecisionMode::On
            || !outcome.apply
            || outcome.confidence < context.config.effective_decision_threshold().max(0.85)
        {
            return None;
        }
        match outcome.intent? {
            Tier0Intent::BotStatus => Some(self.answer_bot_status(context)),
            Tier0Intent::ListRoutines => Some(self.answer_list_routines(context).await),
            Tier0Intent::ListJobs => Some(self.answer_list_jobs()),
            Tier0Intent::ListTasks => Some(self.answer_list_tasks(context).await),
            Tier0Intent::Greeting | Tier0Intent::Ack => None,
        }
    }

    fn answer_bot_status(&self, context: &BrokerContext) -> String {
        let peers = parse_peer_infos(&context.peers);
        let online = peers
            .iter()
            .filter(|peer| {
                peer.status
                    .as_deref()
                    .is_some_and(|status| status.eq_ignore_ascii_case("online"))
            })
            .count();
        let working = peers
            .iter()
            .filter(|peer| {
                peer.activity
                    .as_deref()
                    .is_some_and(|activity| activity.eq_ignore_ascii_case("working"))
            })
            .count();
        let mut lines = format!(
            "봇 상태입니다. 전체 {}대 · 온라인 {}대 · 작업 중 {}대",
            peers.len(),
            online,
            working
        );
        for peer in peers.iter().take(8) {
            lines.push_str(&format!(
                "\n- {}: {}{}",
                peer.display_label(),
                peer.status.as_deref().unwrap_or("unknown"),
                peer.activity_detail
                    .as_deref()
                    .map(str::trim)
                    .filter(|detail| !detail.is_empty())
                    .map(|detail| format!(" · {}", clip_chars(detail, 60)))
                    .unwrap_or_default()
            ));
        }
        lines
    }

    async fn answer_list_routines(&self, context: &BrokerContext) -> String {
        let routines = match self.broker.list_routines().await {
            Ok(routines) => routines,
            Err(_) => context.routines.clone(),
        };
        if routines.is_empty() {
            return "등록된 예약 루틴이 없습니다.".to_owned();
        }
        let mut out = format!("예약 루틴 {}개가 있습니다.", routines.len());
        for routine in routines.iter().take(10) {
            out.push_str(&format!(
                "\n- #{} {} ({})",
                routine
                    .get("id")
                    .and_then(Value::as_i64)
                    .unwrap_or_default(),
                routine
                    .get("title")
                    .and_then(Value::as_str)
                    .unwrap_or("제목 없음"),
                routine
                    .get("schedule_kind")
                    .and_then(Value::as_str)
                    .unwrap_or("schedule")
            ));
        }
        out
    }

    fn answer_list_jobs(&self) -> String {
        let jobs = self.pool.list_jobs(None, 20).unwrap_or_default();
        if jobs.is_empty() {
            return "진행 중이거나 최근에 완료된 백그라운드 작업이 없습니다.".to_owned();
        }
        let active = jobs.iter().filter(|job| !job.is_terminal()).count();
        format!(
            "백그라운드 작업 {}건 중 활성 {}건입니다.\n{}",
            jobs.len(),
            active,
            format_jobs_context_block(&jobs)
        )
    }

    async fn answer_list_tasks(&self, context: &BrokerContext) -> String {
        let tasks = match self.broker.list_tasks(Some(20), None, None).await {
            Ok(page) => page.tasks,
            Err(_) => context.tasks.clone(),
        };
        if tasks.is_empty() {
            return "현재 등록된 업무가 없습니다.".to_owned();
        }
        let mut out = format!("업무 {}건을 확인했습니다.", tasks.len());
        for task in tasks.iter().take(10) {
            out.push_str(&format!(
                "\n- #{} {} [{}]",
                task.get("id").and_then(Value::as_i64).unwrap_or_default(),
                task.get("title")
                    .and_then(Value::as_str)
                    .unwrap_or("제목 없음"),
                task.get("status")
                    .and_then(Value::as_str)
                    .unwrap_or("unknown")
            ));
        }
        out
    }

    async fn run_foreground_agent_loop(
        &self,
        request: &HubBotTurnRequest,
        context: &mut BrokerContext,
        cancellation: CancellationToken,
        entered_work_phase: Arc<AtomicBool>,
        is_unattended_routine: bool,
    ) -> TurnExecutionResult {
        let peers = parse_peer_infos(&context.peers);
        let llm = self
            .build_llm_client(&context.config, request.voice_call)
            .map_err(|error| TurnExecutionError::Engine(EngineError::Llm(error)))?;
        let tools = hubbot_tool_definitions();
        let system_prompt = self.build_prompt(context, &peers, request.voice_call);
        let mut messages = vec![LlmMessage::system(system_prompt)];
        messages.extend(history_messages(&context.recent_messages));
        messages.push(LlmMessage::user(request.text.clone()));

        let mut pending_confirmation = Vec::<HubBotAction>::new();
        let mut denied_count = 0_usize;
        let mut overflow_count = 0_usize;
        let mut last_text = String::new();
        let mut last_job_id = None;

        for round in 0..MAX_TOOL_ROUNDS {
            if cancellation.is_cancelled() {
                return Err(TurnExecutionError::Cancelled);
            }
            let response = llm
                .complete(&messages, &tools, Some(1_800), cancellation.clone())
                .await
                .map_err(|error| match error {
                    LlmError::Cancelled => TurnExecutionError::Cancelled,
                    other => TurnExecutionError::Engine(EngineError::Llm(other)),
                })?;
            if !response.text.trim().is_empty() {
                last_text = response.text.clone();
            }
            if response.tool_calls.is_empty() {
                break;
            }

            entered_work_phase.store(true, Ordering::SeqCst);
            let mut parsed = Vec::new();
            let mut parse_errors = Vec::new();
            for call in &response.tool_calls {
                match parse_tool_call(&call.name, &call.arguments) {
                    Ok(action) => parsed.push(action),
                    Err(error) => parse_errors.push(error),
                }
            }
            let actions = coalesce_actions(parsed);
            let start_job_count = actions
                .iter()
                .filter(|action| matches!(action, HubBotAction::StartBackgroundJob { .. }))
                .count();
            let batch_id = (start_job_count >= 2).then(|| self.next_batch_id("jobs"));
            let handler = EngineJobActionHandler {
                runtime: BackgroundRuntime {
                    broker: Arc::clone(&self.broker),
                    pool: self.pool.clone(),
                    config: context.config.clone(),
                },
                batch_id,
                source_room_id: Some(HUBBOT_ROOM_ID.to_owned()),
                requested_by: Some(request.sender_id.clone()),
            };

            let mut result_blocks = parse_errors
                .into_iter()
                .map(|error| format!("도구 인자 오류: {error}"))
                .collect::<Vec<_>>();
            for action in actions {
                let decision = evaluate_action(
                    &action,
                    &peers,
                    context.config.confirm_before_action,
                    false,
                    is_unattended_routine,
                    false,
                );
                match decision {
                    DECISION_ALLOW => {
                        let result = execute_broker_action_with_jobs(
                            &action,
                            &self.broker,
                            context,
                            Some(&handler),
                        )
                        .await;
                        if let HubBotAction::StartBackgroundJob { .. } = action {
                            last_job_id = extract_job_id(&result.data).or(last_job_id);
                        }
                        result_blocks.push(format!("[{}]\n{}", action.tool_name(), result.message));
                    }
                    DECISION_REQUIRE_CONFIRMATION => {
                        if !pending_confirmation
                            .iter()
                            .any(|existing| action_identity(existing) == action_identity(&action))
                        {
                            pending_confirmation.push(action);
                        }
                    }
                    DECISION_DENY => {
                        denied_count = denied_count.saturating_add(1);
                        result_blocks.push(denial_message(&action, &peers));
                    }
                    _ => {
                        denied_count = denied_count.saturating_add(1);
                        result_blocks
                            .push("⛔ 알 수 없는 정책 판정이라 실행을 중단했습니다.".to_owned());
                    }
                }
            }

            if result_blocks.is_empty() {
                break;
            }
            messages.push(LlmMessage::assistant(if response.text.trim().is_empty() {
                "도구 실행을 요청했습니다.".to_owned()
            } else {
                response.text.clone()
            }));
            messages.push(LlmMessage::user(format!(
                "[도구 실행 결과 — round {}]\n{}",
                round + 1,
                result_blocks.join("\n\n")
            )));
        }

        if !pending_confirmation.is_empty() {
            let max = clamp_staged_batch(pending_confirmation.len() as u32) as usize;
            if pending_confirmation.len() > max {
                overflow_count = pending_confirmation.len() - max;
                pending_confirmation.truncate(max);
            }
            let output = self.stage_pending_batch(
                &request.sender_id,
                pending_confirmation,
                &peers,
                denied_count,
                overflow_count,
            );
            return Ok(output);
        }

        let text = if last_text.trim().is_empty() {
            "요청을 처리했습니다.".to_owned()
        } else {
            strip_trailing_choice_blocks(&last_text)
        };
        Ok(TurnExecutionOutput {
            text,
            job_id: last_job_id,
            ..TurnExecutionOutput::default()
        })
    }

    fn build_llm_client(
        &self,
        config: &HubBotConfig,
        voice_call: bool,
    ) -> Result<HubBotLlmClient, LlmError> {
        let client = HubBotLlmClient::from_config(config)?;
        if voice_call {
            Ok(client.with_timeout(Duration::from_millis(
                config.voice_call_timeout_ms.clamp(1, VOICE_BUDGET_MS),
            )))
        } else {
            Ok(client)
        }
    }

    fn build_prompt(
        &self,
        context: &BrokerContext,
        peers: &[PeerInfo],
        voice_call: bool,
    ) -> String {
        let jobs = self.pool.list_jobs(None, 20).unwrap_or_default();
        let skill_ids = context
            .skills
            .iter()
            .filter_map(|skill| {
                if let Some(id) = skill.as_str() {
                    return Some(id.to_owned());
                }
                let enabled = skill
                    .get("enabled")
                    .and_then(Value::as_bool)
                    .unwrap_or(true);
                enabled.then(|| {
                    skill
                        .get("id")
                        .or_else(|| skill.get("skill_id"))
                        .and_then(Value::as_str)
                        .unwrap_or_default()
                        .to_owned()
                })
            })
            .filter(|id| !id.trim().is_empty())
            .collect::<Vec<_>>();
        let bot_report_context = {
            let reports = lock_mutex(&self.bot_reports);
            if reports.is_empty() {
                String::new()
            } else {
                let mut out = String::from("[최근 봇 보고]");
                for report in reports.iter().rev().take(5) {
                    let name = if report.bot_name.trim().is_empty() {
                        report.bot_id.trim()
                    } else {
                        report.bot_name.trim()
                    };
                    out.push_str(&format!("\n- {}: {}", name, clip_chars(&report.text, 300)));
                }
                out
            }
        };
        let mut extra = context.config.system_prompt_extra.clone();
        if !bot_report_context.is_empty() {
            if !extra.trim().is_empty() {
                extra.push_str("\n\n");
            }
            extra.push_str(&bot_report_context);
        }
        let (agent_lines, host_lines) = peer_prompt_lines(peers);
        build_system_prompt(&SystemPromptInput {
            voice_call,
            fleet_summary: fleet_summary(peers),
            peer_sections: Some(crate::guidelines::PeerPromptSections {
                agent_bots: agent_lines,
                hosts: host_lines,
            }),
            decision_context: None,
            active_memories: render_memories(&context.memories),
            skill_section: render_active_skills_section(&skill_ids),
            system_prompt_extra: extra,
            jobs_context_block: format_jobs_context_block(&jobs),
        })
    }

    fn next_batch_id(&self, prefix: &str) -> String {
        let serial = self.batch_counter.fetch_add(1, Ordering::Relaxed);
        format!("{prefix}-{}-{serial}", now_ms())
    }

    fn stage_pending_batch(
        &self,
        sender_id: &str,
        actions: Vec<HubBotAction>,
        peers: &[PeerInfo],
        denied_count: usize,
        overflow_count: usize,
    ) -> TurnExecutionOutput {
        let id = self.next_batch_id("confirm");
        let created_at_ms = now_ms();
        let expires_at_ms = created_at_ms.saturating_add(MAX_PENDING_BATCH_AGE_MS);
        let summaries = actions
            .iter()
            .map(|action| action_summary(action, peers))
            .collect::<Vec<_>>();
        let summary = summaries.join("; ");
        let preview = render_confirmation_preview(&actions, peers, denied_count, overflow_count);
        let batch = PendingBatch {
            id: id.clone(),
            sender_id: sender_id.to_owned(),
            actions,
            summary,
            preview: preview.clone(),
            created_at_ms,
            expires_at_ms,
        };
        lock_mutex(&self.pending_batches).insert(sender_id.to_owned(), batch);
        TurnExecutionOutput {
            text: preview,
            staged: true,
            action_id: Some(id),
            job_id: None,
        }
    }

    fn cancel_pending_batch(&self, sender_id: &str) -> String {
        if lock_mutex(&self.pending_batches)
            .remove(sender_id)
            .is_some()
        {
            "❌ 취소했습니다. 준비된 작업은 실행되지 않았습니다.".to_owned()
        } else {
            "취소할 확인 대기 작업이 없습니다.".to_owned()
        }
    }

    async fn confirm_pending_batch(
        &self,
        request: &HubBotTurnRequest,
        cancellation: CancellationToken,
        entered_work_phase: Arc<AtomicBool>,
    ) -> Result<Option<TurnExecutionOutput>, TurnExecutionError> {
        self.prune_expired_batches();
        let Some(batch) = lock_mutex(&self.pending_batches).remove(&request.sender_id) else {
            return Ok(None);
        };
        entered_work_phase.store(true, Ordering::SeqCst);
        if cancellation.is_cancelled() {
            return Err(TurnExecutionError::Cancelled);
        }
        let context = self.load_context(request).await;
        let peers = parse_peer_infos(&context.peers);
        let handler = EngineJobActionHandler {
            runtime: BackgroundRuntime {
                broker: Arc::clone(&self.broker),
                pool: self.pool.clone(),
                config: context.config.clone(),
            },
            batch_id: None,
            source_room_id: Some(HUBBOT_ROOM_ID.to_owned()),
            requested_by: Some(request.sender_id.clone()),
        };

        let total = batch.actions.len();
        let mut succeeded = 0_usize;
        let mut failed = 0_usize;
        let mut sections = Vec::new();
        let mut last_job_id = None;
        for (index, action) in batch.actions.iter().enumerate() {
            if cancellation.is_cancelled() {
                return Err(TurnExecutionError::Cancelled);
            }
            let decision = evaluate_action(
                action,
                &peers,
                context.config.confirm_before_action,
                true,
                false,
                false,
            );
            let (ok, message) = if decision == DECISION_ALLOW {
                let result =
                    execute_broker_action_with_jobs(action, &self.broker, &context, Some(&handler))
                        .await;
                if let HubBotAction::StartBackgroundJob { .. } = action {
                    last_job_id = extract_job_id(&result.data).or(last_job_id);
                }
                (result.ok, result.message)
            } else {
                (false, denial_message(action, &peers))
            };
            if ok {
                succeeded = succeeded.saturating_add(1);
            } else {
                failed = failed.saturating_add(1);
            }
            sections.push(format!(
                "{}. {}\n{}",
                index + 1,
                action_summary(action, &peers),
                strip_trailing_choice_blocks(&message)
            ));
        }
        let mut text = if failed == 0 {
            format!("✅ 확인된 {total}건을 모두 실행했습니다.")
        } else {
            format!("✅ 확인된 {total}건을 실행했습니다. 성공 {succeeded}건 · 실패 {failed}건")
        };
        text.push_str("\n\n");
        text.push_str(&sections.join("\n\n"));
        Ok(Some(TurnExecutionOutput {
            text,
            staged: false,
            action_id: Some(batch.id),
            job_id: last_job_id,
        }))
    }
}

fn spawn_background_job_with_runtime(
    runtime: &BackgroundRuntime,
    input: HubBotJobInput,
) -> Result<HubBotJobRecord, JobsError> {
    let job_runtime = runtime.clone();
    runtime
        .pool
        .enqueue(input, move |job, cancellation, steering| {
            let runtime = job_runtime.clone();
            async move { run_background_job(runtime, job, cancellation, steering).await }
        })
}

async fn run_background_job(
    runtime: BackgroundRuntime,
    job: HubBotJobRecord,
    cancellation: CancellationToken,
    mut steering: mpsc::Receiver<String>,
) -> crate::jobs::JobExecutionResult {
    if cancellation.is_cancelled() {
        return Err("cancelled".to_owned());
    }
    let context = match runtime.broker.fetch_context().await {
        Ok(mut context) => {
            if context.config.canonical_provider() != "none" {
                context.config = context.config.overlay_cached_credentials(&runtime.config);
            }
            context
        }
        Err(_) => BrokerContext {
            config: runtime.config.clone(),
            ..BrokerContext::default()
        },
    };
    let peers = parse_peer_infos(&context.peers);
    let llm = match HubBotLlmClient::from_config(&context.config) {
        Ok(client) => client,
        Err(error) => return Err(error.to_string()),
    };
    let mut system_extra = context.config.system_prompt_extra.clone();
    if !system_extra.trim().is_empty() {
        system_extra.push_str("\n\n");
    }
    system_extra.push_str(
        "지금은 무인 백그라운드 작업 세션입니다. 읽기 도구와 create_decision_card를 우선 사용하고, 정책상 허용된 안전 outreach만 수행하세요. 사람 확인 없이 destructive mutation을 시도하지 마세요.",
    );
    let prompt_config = HubBotConfig {
        system_prompt_extra: system_extra,
        ..context.config.clone()
    };
    let prompt_context = BrokerContext {
        config: prompt_config,
        ..context.clone()
    };
    let prompt_engine = HubBotEngine::new(runtime.broker.clone(), runtime.pool.clone());
    let system_prompt = prompt_engine.build_prompt(&prompt_context, &peers, false);
    let mut messages = vec![
        LlmMessage::system(system_prompt),
        LlmMessage::user(format!(
            "백그라운드 작업 #{}\n제목: {}\n\n{}",
            job.id, job.title, job.prompt
        )),
    ];
    let tools = hubbot_tool_definitions();
    let mut final_text = String::new();

    for round in 0..MAX_TOOL_ROUNDS {
        if cancellation.is_cancelled() {
            return Err("cancelled".to_owned());
        }
        let mut steering_notes = Vec::new();
        while let Ok(note) = steering.try_recv() {
            if !note.trim().is_empty() {
                steering_notes.push(note);
            }
        }
        if !steering_notes.is_empty() {
            messages.push(LlmMessage::user(format!(
                "[작업 중 추가 지시]\n{}",
                steering_notes.join("\n")
            )));
        }

        let response = match llm
            .complete(&messages, &tools, Some(1_800), cancellation.clone())
            .await
        {
            Ok(response) => response,
            Err(error) => return Err(error.to_string()),
        };
        if !response.text.trim().is_empty() {
            final_text = response.text.clone();
        }
        if response.tool_calls.is_empty() {
            break;
        }

        let mut parsed = Vec::new();
        let mut errors = Vec::new();
        for call in &response.tool_calls {
            match parse_tool_call(&call.name, &call.arguments) {
                Ok(action) => parsed.push(action),
                Err(error) => errors.push(format!("도구 인자 오류: {error}")),
            }
        }
        let actions = coalesce_actions(parsed);
        let handler = EngineJobActionHandler {
            runtime: runtime.clone(),
            batch_id: job.batch_id.clone(),
            source_room_id: job.source_room_id.clone(),
            requested_by: job.requested_by.clone(),
        };
        let mut result_blocks = errors;
        for action in actions {
            let decision = evaluate_action(
                &action,
                &peers,
                context.config.confirm_before_action,
                true,
                true,
                job.allow_safe_outreach,
            );
            if decision == DECISION_ALLOW {
                let result = execute_broker_action_with_jobs(
                    &action,
                    &runtime.broker,
                    &context,
                    Some(&handler),
                )
                .await;
                result_blocks.push(format!("[{}]\n{}", action.tool_name(), result.message));
            } else {
                result_blocks.push(denial_message(&action, &peers));
            }
        }
        if result_blocks.is_empty() {
            break;
        }
        messages.push(LlmMessage::assistant(if response.text.trim().is_empty() {
            "백그라운드 작업 도구를 실행했습니다.".to_owned()
        } else {
            response.text.clone()
        }));
        messages.push(LlmMessage::user(format!(
            "[도구 실행 결과 — background round {}]\n{}",
            round + 1,
            result_blocks.join("\n\n")
        )));
    }

    let final_text = strip_trailing_choice_blocks(&final_text);
    if final_text.trim().is_empty() {
        Ok(format!(
            "백그라운드 작업 '{}'이(가) 완료되었습니다.",
            job.title
        ))
    } else {
        Ok(clip_chars(&final_text, 3000))
    }
}

fn render_confirmation_preview(
    actions: &[HubBotAction],
    peers: &[PeerInfo],
    denied_count: usize,
    overflow_count: usize,
) -> String {
    let mut out = if actions.len() == 1 && denied_count == 0 && overflow_count == 0 {
        "🔎 실행 전 확인이 필요합니다.".to_owned()
    } else {
        format!(
            "🔎 실행 전 확인이 필요합니다. (총 {}건 일괄 실행)",
            actions.len()
        )
    };
    if denied_count > 0 {
        out.push_str(&format!(
            "\n⚠️ 정책상 제외된 작업 {denied_count}건은 실행하지 않습니다."
        ));
    }
    if overflow_count > 0 {
        out.push_str(&format!(
            "\n⚠️ 한 번에 최대 10건까지 준비할 수 있어 나머지 {overflow_count}건은 제외했습니다."
        ));
    }
    if actions.len() == 1 {
        for line in action_preview_lines(&actions[0], peers) {
            out.push_str(&format!("\n{}", strip_trailing_choice_blocks(&line)));
        }
    } else {
        for (index, action) in actions.iter().enumerate() {
            let lines = action_preview_lines(action, peers);
            out.push_str(&format!(
                "\n{}. {}",
                index + 1,
                strip_trailing_choice_blocks(&lines.join("\n"))
            ));
        }
    }
    out.push_str("\n\n[선택지]\n✅ 확인 · 바로 실행\n❌ 취소");
    out
}

fn render_memories(memories: &[Value]) -> String {
    if memories.is_empty() {
        return String::new();
    }
    let mut lines = vec!["[활성 기억]".to_owned()];
    for memory in memories.iter().take(12) {
        let title = memory
            .get("title")
            .and_then(Value::as_str)
            .unwrap_or("메모리");
        let rule = memory
            .get("rule")
            .or_else(|| memory.get("text"))
            .or_else(|| memory.get("content"))
            .and_then(Value::as_str)
            .unwrap_or_default();
        if !rule.trim().is_empty() {
            lines.push(format!("- {title}: {}", clip_chars(rule, 180)));
        }
    }
    if lines.len() > 1 {
        lines.join("\n")
    } else {
        String::new()
    }
}

fn fleet_summary(peers: &[PeerInfo]) -> String {
    if peers.is_empty() {
        return String::new();
    }
    let online = peers
        .iter()
        .filter(|peer| {
            peer.status
                .as_deref()
                .is_some_and(|status| status.eq_ignore_ascii_case("online"))
        })
        .count();
    format!("피어 전체 {}대 · 온라인 {}대", peers.len(), online)
}

fn peer_prompt_lines(peers: &[PeerInfo]) -> (String, String) {
    let mut agents = Vec::new();
    let mut hosts = Vec::new();
    for peer in peers {
        let line = format!(
            "- {}: status={} activity={} tasks={}",
            peer.display_label(),
            peer.status.as_deref().unwrap_or("unknown"),
            peer.activity.as_deref().unwrap_or("unknown"),
            peer.active_tasks
        );
        let category = format!(
            "{} {} {}",
            peer.kind.as_deref().unwrap_or_default(),
            peer.role.as_deref().unwrap_or_default(),
            peer.peer_category.as_deref().unwrap_or_default()
        )
        .to_ascii_lowercase();
        if category.contains("host") {
            hosts.push(line);
        } else {
            agents.push(line);
        }
    }
    let agent_text = if agents.is_empty() {
        String::new()
    } else {
        format!("[에이전트 봇]\n{}", agents.join("\n"))
    };
    let host_text = if hosts.is_empty() {
        String::new()
    } else {
        format!("[실행 환경 호스트]\n{}", hosts.join("\n"))
    };
    (agent_text, host_text)
}

fn history_messages(rows: &[Value]) -> Vec<LlmMessage> {
    rows.iter()
        .rev()
        .take(16)
        .rev()
        .filter_map(|row| {
            let text = row
                .get("text")
                .or_else(|| row.get("body"))
                .or_else(|| row.get("content"))
                .and_then(Value::as_str)?
                .trim()
                .to_owned();
            if text.is_empty() {
                return None;
            }
            let from = row
                .get("from_id")
                .or_else(|| row.get("sender_id"))
                .or_else(|| row.get("author_id"))
                .and_then(Value::as_str)
                .unwrap_or_default();
            if from == crate::tools::HUBBOT_ID {
                Some(LlmMessage::assistant(clip_chars(&text, 1_500)))
            } else {
                Some(LlmMessage::user(clip_chars(&text, 1_500)))
            }
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::test_support::MockHttpServer;
    use serde_json::json;
    use std::sync::atomic::AtomicUsize;
    use tokio::time::{Duration, sleep, timeout};

    const TEST_SECRET: &str = "engine-test-secret";

    fn openai_response_text(text: &str) -> Value {
        json!({
            "id":"chatcmpl-test",
            "object":"chat.completion",
            "created":0,
            "model":"test-model",
            "choices":[{"index":0,"message":{"role":"assistant","content":text},"finish_reason":"stop"}],
            "usage":{"prompt_tokens":1,"completion_tokens":1,"total_tokens":2}
        })
    }

    fn openai_response_tool(calls: &[(&str, Value)]) -> Value {
        let tool_calls = calls
            .iter()
            .enumerate()
            .map(|(index, (name, args))| {
                json!({
                    "id": format!("call_{index}"),
                    "type": "function",
                    "function": {"name": name, "arguments": args.to_string()}
                })
            })
            .collect::<Vec<_>>();
        json!({
            "id":"chatcmpl-test",
            "object":"chat.completion",
            "created":0,
            "model":"test-model",
            "choices":[{"index":0,"message":{"role":"assistant","content":"","tool_calls":tool_calls},"finish_reason":"tool_calls"}],
            "usage":{"prompt_tokens":1,"completion_tokens":1,"total_tokens":2}
        })
    }

    fn test_config(llm_url: &str) -> HubBotConfig {
        HubBotConfig {
            provider: "openai".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "test-model".to_owned(),
            base_url: llm_url.to_owned(),
            api_key: TEST_SECRET.to_owned(),
            decision_mode: "off".to_owned(),
            ..HubBotConfig::default()
        }
    }

    struct TestTempDir {
        path: std::path::PathBuf,
    }

    impl TestTempDir {
        fn new() -> Self {
            static NEXT: AtomicUsize = AtomicUsize::new(1);
            let unique = format!(
                "hubbot-rig-engine-test-{}-{}-{}",
                std::process::id(),
                SystemTime::now()
                    .duration_since(UNIX_EPOCH)
                    .unwrap_or_default()
                    .as_nanos(),
                NEXT.fetch_add(1, Ordering::Relaxed)
            );
            let path = std::env::temp_dir().join(unique);
            std::fs::create_dir_all(&path).expect("create test tempdir");
            Self { path }
        }
    }

    impl Drop for TestTempDir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.path);
        }
    }

    async fn test_engine(broker_url: String) -> (HubBotEngine, TestTempDir) {
        let dir = TestTempDir::new();
        let broker = Arc::new(BrokerClient::new(broker_url, "hub-token").expect("broker"));
        let pool = WorkSessionPool::new(dir.path.join("jobs.db"), 2, |_| {}).expect("pool");
        (HubBotEngine::new(broker, pool), dir)
    }

    fn turn_request(text: &str, config: HubBotConfig) -> HubBotTurnRequest {
        HubBotTurnRequest {
            sender_id: "human".to_owned(),
            text: text.to_owned(),
            message_id: Some(1),
            voice_call: false,
            config,
            mode: "chat".to_owned(),
            history: Vec::new(),
        }
    }

    #[test]
    fn confirm_and_cancel_text_matching() {
        for text in [
            "✅ 확인 · 바로 실행",
            "확인",
            "실행",
            "진행",
            "yes",
            "ok",
            "ㅇㅇ",
        ] {
            assert!(is_confirm_text(text), "{text}");
        }
        for text in ["❌ 취소", "취소", "cancel", "아니오", "no"] {
            assert!(is_cancel_text(text), "{text}");
        }
        assert!(!is_confirm_text("취소"));
        assert!(!is_cancel_text("확인"));
    }

    #[test]
    fn strips_only_trailing_choice_blocks() {
        let input = "실행 결과\n\n[선택지]\n✅ 확인 · 바로 실행\n❌ 취소";
        assert_eq!(strip_trailing_choice_blocks(input), "실행 결과");
        let nested = "결과\n[선택지]\n✅ 확인\n❌ 취소\n\n[선택지]\n✅ 확인\n❌ 취소";
        assert_eq!(strip_trailing_choice_blocks(nested), "결과");
    }

    #[tokio::test]
    async fn multi_action_confirmation_executes_all_actions() {
        let llm_calls = Arc::new(AtomicUsize::new(0));
        let llm = {
            let llm_calls = Arc::clone(&llm_calls);
            MockHttpServer::start(move |_| {
                let call = llm_calls.fetch_add(1, Ordering::SeqCst);
                if call == 0 {
                    (200, openai_response_tool(&[
                        ("create_routine", json!({"title":"아침 점검","prompt":"상태 점검","schedule_kind":"interval","interval_minutes":60})),
                        ("create_routine", json!({"title":"저녁 점검","prompt":"결과 점검","schedule_kind":"interval","interval_minutes":120})),
                    ]))
                } else {
                    (200, openai_response_text("준비했습니다"))
                }
            }).await
        };
        let llm_url = llm.url("/v1");
        let broker = MockHttpServer::start(move |request| {
            if request.path == "/api/hubbot/internal/context" {
                (200, json!({"config":{},"mode":"chat","peers":[],"tasks":[],"rooms":[],"memories":[],"skills":[],"routines":[],"recent_messages":[]}))
            } else if request.path == "/api/hubbot/routines" && request.method == "POST" {
                (200, json!({"ok":true,"id":1}))
            } else {
                (200, json!({"ok":true}))
            }
        }).await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let config = test_config(&llm_url);
        let first = engine
            .handle_turn(turn_request("루틴 둘 만들어", config.clone()))
            .await;
        assert!(first.staged);
        assert!(first.text.contains("총 2건 일괄 실행"));
        assert!(first.text.contains("1. "));
        assert!(first.text.contains("2. "));
        assert_eq!(first.text.matches("[선택지]").count(), 1);

        let confirm = engine
            .handle_turn(turn_request("✅ 확인 · 바로 실행", config))
            .await;
        assert!(!confirm.staged);
        assert!(confirm.text.contains("모두 실행했습니다"));
        let routine_posts = broker
            .requests()
            .into_iter()
            .filter(|request| request.method == "POST" && request.path == "/api/hubbot/routines")
            .count();
        assert_eq!(routine_posts, 2);
    }

    #[tokio::test]
    async fn cancel_clears_pending_batch() {
        let llm = MockHttpServer::start(move |_| {
            (200, openai_response_tool(&[
                ("create_routine", json!({"title":"아침 점검","prompt":"상태 점검","schedule_kind":"interval","interval_minutes":60})),
            ]))
        }).await;
        let broker = MockHttpServer::start(|request| {
            if request.path == "/api/hubbot/internal/context" {
                (200, json!({"config":{},"peers":[]}))
            } else {
                (200, json!({"ok":true}))
            }
        })
        .await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let config = test_config(&llm.url("/v1"));
        let first = engine
            .handle_turn(turn_request("루틴 만들어", config.clone()))
            .await;
        assert!(first.staged);
        let cancel = engine.handle_turn(turn_request("취소", config)).await;
        assert!(cancel.text.contains("취소했습니다"));
        let routine_posts = broker
            .requests()
            .into_iter()
            .filter(|request| request.method == "POST" && request.path == "/api/hubbot/routines")
            .count();
        assert_eq!(routine_posts, 0);
    }

    #[tokio::test]
    async fn background_job_reports_are_posted_to_broker() {
        let llm_calls = Arc::new(AtomicUsize::new(0));
        let llm = {
            let llm_calls = Arc::clone(&llm_calls);
            MockHttpServer::start(move |request| {
                let call = llm_calls.fetch_add(1, Ordering::SeqCst);
                if request.body.contains("백그라운드 조사") || call >= 2 {
                    (200, openai_response_text("조사 완료 결과"))
                } else if call == 0 {
                    (
                        200,
                        openai_response_tool(&[(
                            "start_background_job",
                            json!({"title":"백그라운드 조사","prompt":"백그라운드 조사를 수행"}),
                        )]),
                    )
                } else {
                    (200, openai_response_text("작업을 맡겼습니다"))
                }
            })
            .await
        };
        let llm_url = llm.url("/v1");
        let broker_llm_url = llm_url.clone();
        let broker = MockHttpServer::start(move |request| {
            if request.path == "/api/hubbot/internal/context" {
                (
                    200,
                    json!({
                        "config":{
                            "provider":"openai",
                            "auth_type":"api_key",
                            "model":"test-model",
                            "base_url":broker_llm_url,
                            "api_key":""
                        },
                        "mode":"chat",
                        "peers":[],
                        "recent_messages":[]
                    }),
                )
            } else if request.path == "/api/hubbot/internal/post" {
                (200, json!({"ok":true,"message_id":99}))
            } else {
                (200, json!({"ok":true}))
            }
        })
        .await;
        let dir = TestTempDir::new();
        let broker_client =
            Arc::new(BrokerClient::new(broker.base_url.clone(), "hub-token").expect("broker"));
        let engine =
            HubBotEngine::open(broker_client, dir.path.join("jobs.db"), 2).expect("engine");
        let config = test_config(&llm_url);
        let response = engine
            .handle_turn(turn_request("오래 걸리는 조사를 해줘", config))
            .await;
        assert!(response.job_id.is_some());
        let job_id = response.job_id.expect("job id");
        timeout(Duration::from_secs(3), async {
            loop {
                if broker.requests().iter().any(|request| {
                    request.method == "POST"
                        && request.path == "/api/hubbot/internal/post"
                        && request.body.contains("조사 완료 결과")
                }) {
                    break;
                }
                sleep(Duration::from_millis(20)).await;
            }
        })
        .await
        .expect("background report");
        let job = engine
            .pool()
            .get_job(job_id)
            .expect("job lookup")
            .expect("job");
        assert_eq!(job.status, HubBotJobStatus::Completed);
    }

    #[tokio::test]
    async fn voice_reply_is_sanitized() {
        let llm = MockHttpServer::start(move |_| {
            (200, openai_response_text("```hubbot-card\n{\"x\":1}\n```\n핵심만 말합니다.\n\n[선택지]\n✅ 확인\n❌ 취소"))
        }).await;
        let broker = MockHttpServer::start(|request| {
            if request.path == "/api/hubbot/internal/context" {
                (200, json!({"config":{},"peers":[]}))
            } else {
                (200, json!({"ok":true}))
            }
        })
        .await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let mut request = turn_request("음성 질문", test_config(&llm.url("/v1")));
        request.voice_call = true;
        let response = engine.handle_turn(request).await;
        assert!(response.text.contains("핵심만 말합니다"));
        assert!(!response.text.contains("hubbot-card"));
        assert!(!response.text.contains("[선택지]"));
    }

    #[tokio::test]
    async fn redacted_broker_context_preserves_turn_credentials() {
        let llm = MockHttpServer::start(|request| {
            if request.headers.get("authorization").map(String::as_str)
                == Some("Bearer real-secret")
            {
                (200, openai_response_text("인증된 zai 응답"))
            } else {
                (401, json!({"error": {"message": "unauthorized"}}))
            }
        })
        .await;
        let llm_url = llm.url("/v1");
        let broker_llm_url = llm_url.clone();
        let broker = MockHttpServer::start(move |request| {
            if request.path == "/api/hubbot/internal/context" {
                (
                    200,
                    json!({
                        "config": {
                            "provider": "zai",
                            "auth_type": "api_key",
                            "model": "glm-5.3",
                            "base_url": broker_llm_url,
                            "api_key": "",
                            "system_prompt_extra": "broker extra"
                        },
                        "mode": "autonomous",
                        "peers": [],
                        "tasks": [],
                        "rooms": [],
                        "memories": [],
                        "skills": [],
                        "routines": [],
                        "recent_messages": []
                    }),
                )
            } else {
                (200, json!({"ok": true}))
            }
        })
        .await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let turn_cfg = HubBotConfig {
            provider: "zai".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "glm-5.3".to_owned(),
            base_url: llm_url,
            api_key: "real-secret".to_owned(),
            decision_mode: "off".to_owned(),
            ..HubBotConfig::default()
        };

        let response = engine
            .handle_turn(turn_request("상태 알려줘", turn_cfg))
            .await;
        assert!(response.ok, "unexpected response: {response:?}");
        assert!(response.text.contains("인증된 zai 응답"));
        assert!(llm.requests().iter().any(|request| {
            request.headers.get("authorization").map(String::as_str) == Some("Bearer real-secret")
        }));
    }

    #[tokio::test]
    async fn background_job_inherits_cached_credentials_until_provider_cleared() {
        let llm = MockHttpServer::start(|request| {
            if request.headers.get("authorization").map(String::as_str)
                != Some("Bearer real-secret")
            {
                return (401, json!({"error": {"message": "unauthorized"}}));
            }
            if request.body.contains("캐시 검증 작업") {
                (200, openai_response_text("캐시 백그라운드 완료"))
            } else {
                (200, openai_response_text("워밍업 완료"))
            }
        })
        .await;
        let llm_url = llm.url("/v1");
        let broker_llm_url = llm_url.clone();
        let broker = MockHttpServer::start(move |request| {
            if request.path == "/api/hubbot/internal/context" {
                (
                    200,
                    json!({
                        "config": {
                            "provider": "zai",
                            "auth_type": "api_key",
                            "model": "glm-5.3",
                            "base_url": broker_llm_url,
                            "api_key": ""
                        },
                        "mode": "autonomous",
                        "peers": [],
                        "recent_messages": []
                    }),
                )
            } else {
                (200, json!({"ok": true}))
            }
        })
        .await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let zai_cfg = HubBotConfig {
            provider: "zai".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "glm-5.3".to_owned(),
            base_url: llm_url,
            api_key: "real-secret".to_owned(),
            decision_mode: "off".to_owned(),
            ..HubBotConfig::default()
        };

        let warm = engine.handle_turn(turn_request("워밍업", zai_cfg)).await;
        assert!(warm.ok, "unexpected warmup response: {warm:?}");
        assert!(engine.cached_auth_config().is_some());

        let job1 = engine
            .spawn_background_job(HubBotJobInput::background("cached job", "캐시 검증 작업"))
            .await
            .expect("spawn job 1");
        timeout(Duration::from_secs(3), async {
            loop {
                if let Some(record) = engine.pool().get_job(job1.id).expect("job1 lookup")
                    && record.is_terminal()
                {
                    assert_eq!(record.status, HubBotJobStatus::Completed);
                    break;
                }
                sleep(Duration::from_millis(20)).await;
            }
        })
        .await
        .expect("job 1 completion");
        assert!(llm.requests().iter().any(|request| {
            request.body.contains("캐시 검증 작업")
                && request.headers.get("authorization").map(String::as_str)
                    == Some("Bearer real-secret")
        }));

        // Clearing config with a provider="none" turn invalidates the in-memory cache.
        let cleared_turn = engine
            .handle_turn(turn_request("설정 초기화 확인", HubBotConfig::default()))
            .await;
        assert!(!cleared_turn.ok);
        assert!(engine.cached_auth_config().is_none());

        let job2 = engine
            .spawn_background_job(HubBotJobInput::background(
                "after clear",
                "초기화 이후 작업",
            ))
            .await
            .expect("spawn job 2");
        timeout(Duration::from_secs(3), async {
            loop {
                if let Some(record) = engine.pool().get_job(job2.id).expect("job2 lookup")
                    && record.is_terminal()
                {
                    assert_eq!(record.status, HubBotJobStatus::Failed);
                    break;
                }
                sleep(Duration::from_millis(20)).await;
            }
        })
        .await
        .expect("job 2 failure");
        assert!(
            !llm.requests()
                .iter()
                .any(|request| request.body.contains("초기화 이후 작업")),
            "cleared credentials must not be resurrected for subsequent background jobs"
        );
    }

    #[tokio::test]
    async fn builtin_stage1_and_none_provider_return_fallback_ok_false() {
        let broker = MockHttpServer::start(|request| {
            if request.path == "/api/hubbot/internal/context" {
                (
                    200,
                    json!({
                        "config": {"provider": "none"},
                        "mode": "builtin_stage1",
                        "peers": []
                    }),
                )
            } else {
                (200, json!({"ok": true}))
            }
        })
        .await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;

        let mut stage1_req = turn_request("안녕", HubBotConfig::default());
        stage1_req.mode = "builtin_stage1".to_owned();
        let stage1_resp = engine.handle_turn(stage1_req).await;
        assert!(!stage1_resp.ok);
        assert!(stage1_resp.text.is_empty());
        assert!(!stage1_resp.staged);
        assert!(!stage1_resp.detached);

        let mut none_req = turn_request("안녕", HubBotConfig::default());
        none_req.mode = "autonomous".to_owned();
        let none_resp = engine.handle_turn(none_req).await;
        assert!(!none_resp.ok);
        assert!(none_resp.text.is_empty());

        let mut missing_key_req = turn_request(
            "안녕",
            HubBotConfig {
                provider: "zai".to_owned(),
                auth_type: "api_key".to_owned(),
                model: "glm-5.3".to_owned(),
                api_key: String::new(),
                ..HubBotConfig::default()
            },
        );
        missing_key_req.mode = "autonomous".to_owned();
        let missing_key_resp = engine.handle_turn(missing_key_req).await;
        assert!(!missing_key_resp.ok);
        assert!(missing_key_resp.text.is_empty());
    }

    struct DelayedSystemOneServer {
        base_url: String,
        requests: Arc<AtomicUsize>,
        task: JoinHandle<()>,
    }

    impl DelayedSystemOneServer {
        async fn start(delay: Duration, response_json: Value) -> Self {
            use tokio::io::{AsyncReadExt, AsyncWriteExt};
            use tokio::net::TcpListener;

            let listener = TcpListener::bind("127.0.0.1:0")
                .await
                .expect("bind delayed systemone listener");
            let addr = listener.local_addr().expect("delayed systemone addr");
            let requests = Arc::new(AtomicUsize::new(0));
            let seen = Arc::clone(&requests);
            let body = serde_json::to_string(&response_json).expect("serialize response");
            let task = tokio::spawn(async move {
                loop {
                    let Ok((mut socket, _)) = listener.accept().await else {
                        continue;
                    };
                    let seen = Arc::clone(&seen);
                    let body = body.clone();
                    tokio::spawn(async move {
                        let mut buf = [0_u8; 4096];
                        let mut raw = Vec::new();
                        let mut header_end = None;
                        for _ in 0..64 {
                            let Ok(read) = socket.read(&mut buf).await else {
                                return;
                            };
                            if read == 0 {
                                break;
                            }
                            raw.extend_from_slice(&buf[..read]);
                            if header_end.is_none() {
                                header_end = raw.windows(4).position(|w| w == b"\r\n\r\n");
                            }
                            if let Some(end) = header_end {
                                let head = String::from_utf8_lossy(&raw[..end]);
                                let content_len = head
                                    .lines()
                                    .find_map(|line| {
                                        let (name, value) = line.split_once(':')?;
                                        name.eq_ignore_ascii_case("content-length")
                                            .then(|| value.trim().parse::<usize>().ok())
                                            .flatten()
                                    })
                                    .unwrap_or(0);
                                if raw.len() >= end + 4 + content_len {
                                    break;
                                }
                            }
                        }
                        if header_end.is_none() {
                            return;
                        }
                        seen.fetch_add(1, Ordering::SeqCst);
                        sleep(delay).await;
                        let response = format!(
                            "HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ncontent-length: {}\r\nconnection: close\r\n\r\n{body}",
                            body.len()
                        );
                        let _ = socket.write_all(response.as_bytes()).await;
                    });
                }
            });
            Self {
                base_url: format!("http://{addr}"),
                requests,
                task,
            }
        }

        fn request_count(&self) -> usize {
            self.requests.load(Ordering::SeqCst)
        }
    }

    impl Drop for DelayedSystemOneServer {
        fn drop(&mut self) {
            self.task.abort();
        }
    }

    #[tokio::test]
    async fn remote_systemone_350ms_latency_succeeds_in_on_mode() {
        let systemone = DelayedSystemOneServer::start(
            Duration::from_millis(350),
            json!({
                "model": "jev-test",
                "answers": {
                    "route": {
                        "type": "choice",
                        "choice": "task_ops",
                        "confidence": 0.92,
                        "probabilities": {
                            "fast_status": 0.01,
                            "task_ops": 0.92,
                            "room_intel": 0.02,
                            "fleet_infra": 0.02,
                            "routine_ops": 0.01,
                            "full_agent": 0.02
                        }
                    }
                },
                "usage": {"input_tokens": 10, "output_tokens": 0}
            }),
        )
        .await;
        let llm =
            MockHttpServer::start(|_| (200, openai_response_text("메인 에이전트 응답"))).await;
        let broker = MockHttpServer::start(|request| {
            if request.path == "/api/hubbot/internal/context" {
                (200, json!({"config": {}, "peers": []}))
            } else {
                (200, json!({"ok": true}))
            }
        })
        .await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let mut config = test_config(&llm.url("/v1"));
        config.decision_mode = "on".to_owned();
        config.decision_provider = "jev-typesafe".to_owned();
        config.decision_model = "jev-test".to_owned();
        config.decision_base_url = systemone.base_url.clone();
        config.decision_api_key = "ts-test-key".to_owned();

        let response = engine
            .handle_turn(turn_request("배포 일정과 담당자를 정리해줘", config))
            .await;
        assert!(response.ok, "unexpected response: {response:?}");
        assert!(response.text.contains("메인 에이전트 응답"));
        assert_eq!(systemone.request_count(), 1);
        let stats = engine.decision_stats();
        assert_eq!(stats.errors, 0, "350ms remote System-1 must not time out");
        assert!(stats.tier1_calls >= 1);
        assert_eq!(stats.on_calls, 1);
    }

    #[tokio::test]
    async fn shadow_mode_records_telemetry_and_falls_through_to_foreground_loop() {
        let systemone = MockHttpServer::start(|_| {
            (
                200,
                json!({
                    "model": "jev-test",
                    "answers": {
                        "route": {
                            "type": "choice",
                            "choice": "fast_status",
                            "confidence": 0.99,
                            "probabilities": {
                                "fast_status": 0.99,
                                "task_ops": 0.0,
                                "room_intel": 0.0,
                                "fleet_infra": 0.0,
                                "routine_ops": 0.0,
                                "full_agent": 0.01
                            }
                        }
                    },
                    "usage": {"input_tokens": 8, "output_tokens": 0}
                }),
            )
        })
        .await;
        let llm =
            MockHttpServer::start(|_| (200, openai_response_text("포그라운드 LLM 응답"))).await;
        let broker = MockHttpServer::start(|request| {
            if request.path == "/api/hubbot/internal/context" {
                (
                    200,
                    json!({
                        "config": {},
                        "peers": [{"id": "bot-1", "alias": "헌터", "status": "online"}]
                    }),
                )
            } else {
                (200, json!({"ok": true}))
            }
        })
        .await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let mut config = test_config(&llm.url("/v1"));
        config.decision_mode = "shadow".to_owned();
        config.decision_provider = "jev-typesafe".to_owned();
        config.decision_model = "jev-test".to_owned();
        config.decision_base_url = systemone.base_url.clone();
        config.decision_api_key = "ts-test-key".to_owned();

        // Tier-1 input in shadow mode records shadow + tier1 telemetry and falls through.
        let tier1_resp = engine
            .handle_turn(turn_request(
                "이번 주 배포 현황을 종합 분석해줘",
                config.clone(),
            ))
            .await;
        assert!(tier1_resp.ok, "unexpected response: {tier1_resp:?}");
        assert!(tier1_resp.text.contains("포그라운드 LLM 응답"));
        assert_eq!(systemone.requests().len(), 1);
        let stats_after_tier1 = engine.decision_stats();
        assert!(stats_after_tier1.shadow_calls >= 1);
        assert_eq!(stats_after_tier1.tier1_calls, 1);
        assert_eq!(stats_after_tier1.errors, 0);

        // Even a deterministic Tier-0 input must never short-circuit in shadow mode.
        let tier0_resp = engine
            .handle_turn(turn_request("봇 상태 알려줘", config))
            .await;
        assert!(tier0_resp.ok, "unexpected response: {tier0_resp:?}");
        assert!(tier0_resp.text.contains("포그라운드 LLM 응답"));
        let stats_after_tier0 = engine.decision_stats();
        assert_eq!(stats_after_tier0.shadow_calls, 2);
        assert_eq!(stats_after_tier0.tier0_skips, 1);
        assert_eq!(stats_after_tier0.errors, 0);
        assert_eq!(llm.requests().len(), 2);
    }
}
