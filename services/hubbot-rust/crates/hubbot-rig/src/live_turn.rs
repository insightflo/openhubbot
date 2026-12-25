//! Live, in-memory execution telemetry for running HubBot turns and jobs
//! (Issue #254).
//!
//! Purpose: a long turn must be able to say what it is doing right now. The
//! engine records round, tool, LLM failover/retry, and waiting-bot facts here;
//! the runtime meter, the progress watchdog, and later nudge turns read them.
//! Nothing here is persisted and nothing here ever posts a message.
//!
//! Caution: the state sits behind a synchronous mutex. Every accessor locks,
//! copies, and releases; a guard is never held across `.await`.

use crate::config::HubBotConfig;
use crate::llm::{LlmFailoverEvent, scope_failover_observer};
use crate::redact::SecretRedactor;
use std::future::Future;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, Weak};
use std::time::{Duration, Instant};
use tokio::sync::mpsc;
use tokio_util::sync::CancellationToken;

/// A failover older than this no longer describes the current provider health,
/// so it is neither shown nor used to pick the heartbeat provider.
const FAILOVER_RELEVANCE_WINDOW: Duration = Duration::from_secs(180);

/// The bot a turn is currently waiting on after a successful outreach.
#[derive(Clone, Debug)]
pub struct WaitingBotState {
    pub bot_id: String,
    pub display_name: String,
    pub topic: String,
    pub since: Instant,
}

/// Mid-flight instructions for a turn that was adopted by the job pool.
enum TurnSteering {
    /// Still an ordinary chat turn: nobody can steer it yet.
    Detached,
    Attached(mpsc::Receiver<String>),
    /// The turn has settled on its final answer and takes no more input.
    Closed,
}

/// Take every waiting instruction; blank ones are dropped.
pub(crate) fn drain_steering(receiver: &mut mpsc::Receiver<String>) -> Vec<String> {
    std::iter::from_fn(|| receiver.try_recv().ok())
        .filter(|note| !note.trim().is_empty())
        .collect()
}

/// Take waiting instructions before a turn ends. With none waiting the channel
/// closes, so a later sender gets an error instead of a silently lost note.
pub(crate) fn drain_steering_or_close(receiver: &mut mpsc::Receiver<String>) -> Vec<String> {
    let notes = drain_steering(receiver);
    if !notes.is_empty() {
        return notes;
    }
    receiver.close();
    // A note sent between the drain and the close still has to be honoured.
    drain_steering(receiver)
}

/// Prompt line that carries mid-flight instructions into the next round.
pub(crate) fn steering_prompt(notes: &[String]) -> String {
    format!("[작업 중 추가 지시]\n{}", notes.join("\n"))
}

struct TurnLiveState {
    turn_id: Option<u64>,
    job_id: Option<i64>,
    room_id: String,
    title: String,
    started_at: Instant,
    round: usize,
    max_rounds: usize,
    current_tool: Option<String>,
    last_tool: Option<String>,
    last_tool_ok: Option<bool>,
    llm_in_flight: bool,
    last_failover: Option<(LlmFailoverEvent, Instant)>,
    retry_count: usize,
    waiting_on_bot: Option<WaitingBotState>,
    last_user_visible_at: Instant,
    last_progress_text: Option<String>,
    cancellation: CancellationToken,
    steering: TurnSteering,
    /// LLM settings of the running loop, so the watchdog can build a client.
    /// Holds credentials: this struct intentionally implements no `Debug`.
    heartbeat_config: Option<HubBotConfig>,
}

/// Owned copy of the live state, safe to keep across `.await`.
#[derive(Clone, Debug)]
pub struct TurnLiveSnapshot {
    pub turn_id: Option<u64>,
    pub job_id: Option<i64>,
    pub room_id: String,
    pub title: String,
    pub started_at: Instant,
    pub round: usize,
    pub max_rounds: usize,
    pub current_tool: Option<String>,
    pub last_tool: Option<String>,
    pub last_tool_ok: Option<bool>,
    pub llm_in_flight: bool,
    pub last_failover: Option<LlmFailoverEvent>,
    pub retry_count: usize,
    pub waiting_on_bot: Option<WaitingBotState>,
    pub last_user_visible_at: Instant,
    pub last_progress_text: Option<String>,
    pub cancelled: bool,
}

impl TurnLiveSnapshot {
    /// Redact every free-text field before it reaches a prompt or a room.
    pub fn redacted(mut self, redactor: &SecretRedactor) -> Self {
        let redact = |value: &mut String| *value = redactor.redact(value);
        redact(&mut self.title);
        for value in [
            &mut self.current_tool,
            &mut self.last_tool,
            &mut self.last_progress_text,
        ]
        .into_iter()
        .flatten()
        {
            redact(value);
        }
        if let Some(waiting) = self.waiting_on_bot.as_mut() {
            redact(&mut waiting.display_name);
            redact(&mut waiting.topic);
        }
        self
    }
}

/// Shared handle on one turn's live state.
#[derive(Clone)]
pub struct TurnLiveTelemetry {
    state: Arc<Mutex<TurnLiveState>>,
}

impl TurnLiveTelemetry {
    pub fn new(room_id: impl Into<String>, job_id: Option<i64>) -> Self {
        let now = Instant::now();
        Self {
            state: Arc::new(Mutex::new(TurnLiveState {
                turn_id: None,
                job_id,
                room_id: room_id.into(),
                title: String::new(),
                started_at: now,
                round: 0,
                max_rounds: 0,
                current_tool: None,
                last_tool: None,
                last_tool_ok: None,
                llm_in_flight: false,
                last_failover: None,
                retry_count: 0,
                waiting_on_bot: None,
                last_user_visible_at: now,
                last_progress_text: None,
                cancellation: CancellationToken::new(),
                steering: TurnSteering::Detached,
                heartbeat_config: None,
            })),
        }
    }

    fn lock(&self) -> MutexGuard<'_, TurnLiveState> {
        self.state.lock().unwrap_or_else(|error| error.into_inner())
    }

    pub fn snapshot(&self) -> TurnLiveSnapshot {
        let state = self.lock();
        TurnLiveSnapshot {
            turn_id: state.turn_id,
            job_id: state.job_id,
            room_id: state.room_id.clone(),
            title: state.title.clone(),
            started_at: state.started_at,
            round: state.round,
            max_rounds: state.max_rounds,
            current_tool: state.current_tool.clone(),
            last_tool: state.last_tool.clone(),
            last_tool_ok: state.last_tool_ok,
            llm_in_flight: state.llm_in_flight,
            last_failover: state
                .last_failover
                .as_ref()
                .filter(|(_, at)| at.elapsed() < FAILOVER_RELEVANCE_WINDOW)
                .map(|(event, _)| event.clone()),
            retry_count: state.retry_count,
            waiting_on_bot: state.waiting_on_bot.clone(),
            last_user_visible_at: state.last_user_visible_at,
            last_progress_text: state.last_progress_text.clone(),
            cancelled: state.cancellation.is_cancelled(),
        }
    }

    /// Identify the turn or job this state describes.
    pub fn describe(&self, turn_id: Option<u64>, title: &str, cancellation: &CancellationToken) {
        let mut state = self.lock();
        state.turn_id = turn_id;
        state.title = title.to_owned();
        state.cancellation = cancellation.clone();
    }

    pub fn set_job_id(&self, job_id: i64) {
        self.lock().job_id = Some(job_id);
    }

    /// Let the job pool deliver mid-flight instructions to this turn.
    pub(crate) fn attach_steering(&self, receiver: mpsc::Receiver<String>) {
        let mut state = self.lock();
        if matches!(state.steering, TurnSteering::Detached) {
            state.steering = TurnSteering::Attached(receiver);
        }
    }

    /// Instructions that arrived since the previous round.
    pub(crate) fn take_steering(&self) -> Vec<String> {
        match &mut self.lock().steering {
            TurnSteering::Attached(receiver) => drain_steering(receiver),
            TurnSteering::Detached | TurnSteering::Closed => Vec::new(),
        }
    }

    /// Last look before the final answer; an empty result closes steering.
    pub(crate) fn take_steering_or_close(&self) -> Vec<String> {
        let mut state = self.lock();
        let notes = match &mut state.steering {
            TurnSteering::Attached(receiver) => drain_steering_or_close(receiver),
            TurnSteering::Detached | TurnSteering::Closed => Vec::new(),
        };
        if notes.is_empty() {
            state.steering = TurnSteering::Closed;
        }
        notes
    }

    /// Refuse further instructions; the turn is over.
    pub(crate) fn close_steering(&self) {
        self.lock().steering = TurnSteering::Closed;
    }

    pub fn set_round(&self, round: usize, max_rounds: usize) {
        let mut state = self.lock();
        state.round = round;
        state.max_rounds = max_rounds;
    }

    pub fn set_llm_in_flight(&self, in_flight: bool) {
        self.lock().llm_in_flight = in_flight;
    }

    pub fn tool_started(&self, tool_name: &str) {
        self.lock().current_tool = Some(tool_name.to_owned());
    }

    pub fn tool_finished(&self, tool_name: &str, ok: bool) {
        let mut state = self.lock();
        state.current_tool = None;
        state.last_tool = Some(tool_name.to_owned());
        state.last_tool_ok = Some(ok);
    }

    pub fn record_failover(&self, event: LlmFailoverEvent) {
        self.lock().last_failover = Some((event, Instant::now()));
    }

    pub fn record_retry(&self) {
        let mut state = self.lock();
        state.retry_count = state.retry_count.saturating_add(1);
    }

    pub fn set_waiting_on_bot(&self, bot_id: &str, display_name: &str, topic: &str) {
        self.lock().waiting_on_bot = Some(WaitingBotState {
            bot_id: bot_id.to_owned(),
            display_name: display_name.to_owned(),
            topic: topic.to_owned(),
            since: Instant::now(),
        });
    }

    /// Clear the wait once `bot_id` has replied.
    pub fn clear_waiting_on_bot(&self, bot_id: &str) {
        let mut state = self.lock();
        if state
            .waiting_on_bot
            .as_ref()
            .is_some_and(|waiting| waiting.bot_id.eq_ignore_ascii_case(bot_id.trim()))
        {
            state.waiting_on_bot = None;
        }
    }

    /// Record that the user just saw `text` in the room.
    pub fn mark_user_visible(&self, text: &str) {
        let mut state = self.lock();
        state.last_user_visible_at = Instant::now();
        state.last_progress_text = Some(text.to_owned());
    }

    pub fn set_heartbeat_config(&self, config: HubBotConfig) {
        self.lock().heartbeat_config = Some(config);
    }

    pub fn heartbeat_config(&self) -> Option<HubBotConfig> {
        self.lock().heartbeat_config.clone()
    }
}

tokio::task_local! {
    static CURRENT_TURN: TurnLiveTelemetry;
}

/// Run one whole worker future with `telemetry` as the current turn, so every
/// LLM call inside it (rounds, retries, compaction) reports failovers here.
pub async fn scope_turn<F: Future>(telemetry: TurnLiveTelemetry, future: F) -> F::Output {
    let sink = telemetry.clone();
    CURRENT_TURN
        .scope(
            telemetry,
            scope_failover_observer(Arc::new(move |event| sink.record_failover(event)), future),
        )
        .await
}

/// Count a transient LLM retry against the current turn, if any.
pub(crate) fn note_retry() {
    let _ = CURRENT_TURN.try_with(TurnLiveTelemetry::record_retry);
}

/// Whether `telemetry` belongs to the turn running on this task.
fn is_current_turn(telemetry: &TurnLiveTelemetry) -> bool {
    CURRENT_TURN
        .try_with(|current| Arc::ptr_eq(&current.state, &telemetry.state))
        .unwrap_or(false)
}

#[derive(Default)]
struct RegistryInner {
    next_key: AtomicU64,
    entries: Mutex<Vec<(u64, TurnLiveTelemetry)>>,
}

/// Process-wide list of running turns and jobs.
#[derive(Clone, Default)]
pub struct LiveTurnRegistry {
    inner: Arc<RegistryInner>,
}

impl LiveTurnRegistry {
    fn entries(&self) -> MutexGuard<'_, Vec<(u64, TurnLiveTelemetry)>> {
        self.inner
            .entries
            .lock()
            .unwrap_or_else(|error| error.into_inner())
    }

    /// Register a running turn; the returned guard removes it on drop.
    #[must_use]
    pub fn register(&self, telemetry: TurnLiveTelemetry) -> LiveTurnGuard {
        let key = self.inner.next_key.fetch_add(1, Ordering::Relaxed);
        self.entries().push((key, telemetry));
        LiveTurnGuard {
            registry: Arc::downgrade(&self.inner),
            key,
        }
    }

    /// Snapshots of every other running turn (the caller's own is excluded).
    pub fn snapshots(&self) -> Vec<TurnLiveSnapshot> {
        let handles = self
            .entries()
            .iter()
            .map(|(_, telemetry)| telemetry.clone())
            .collect::<Vec<_>>();
        handles
            .iter()
            .filter(|telemetry| !is_current_turn(telemetry))
            .map(TurnLiveTelemetry::snapshot)
            .collect()
    }

    pub fn clear_waiting_on_bot(&self, bot_id: &str) {
        for (_, telemetry) in self.entries().iter() {
            telemetry.clear_waiting_on_bot(bot_id);
        }
    }
}

/// RAII registration handle; dropping it (including on panic) unregisters.
pub struct LiveTurnGuard {
    registry: Weak<RegistryInner>,
    key: u64,
}

impl Drop for LiveTurnGuard {
    fn drop(&mut self) {
        if let Some(inner) = self.registry.upgrade() {
            inner
                .entries
                .lock()
                .unwrap_or_else(|error| error.into_inner())
                .retain(|(key, _)| *key != self.key);
        }
    }
}

/// Short Korean phase label for a tool, or the sanitized tool name.
pub fn tool_phase_label(tool_name: &str) -> String {
    match tool_name {
        "list_reports" | "get_report" => "보고서 조회".to_owned(),
        "search_messages" | "read_room_messages" => "대화 기록 검색".to_owned(),
        "list_shared_states" | "search_ledger" => "공용 원장 조회".to_owned(),
        "ask_bot_status" | "send_message_to_bot" => "타 봇 확인 요청".to_owned(),
        "web_fetch" | "web_search" => "웹 자료 조회".to_owned(),
        other => clean_fragment(other, 40),
    }
}

/// One-line, bracket-free, bounded form of a dynamic value. Brackets are
/// removed so a value can never terminate a `[runtime meter: ...]` or
/// `[background_jobs]` wrapper early.
pub fn clean_fragment(value: &str, max_chars: usize) -> String {
    value
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .chars()
        .filter(|ch| !matches!(ch, '[' | ']'))
        .take(max_chars)
        .collect()
}
