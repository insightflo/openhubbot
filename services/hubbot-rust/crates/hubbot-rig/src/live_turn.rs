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
use crate::jobs::WorkingPlan;
use crate::llm::{LlmFailoverEvent, scope_failover_observer};
use crate::redact::SecretRedactor;
use std::future::Future;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, Weak};
use std::time::{Duration, Instant};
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

/// Instructions a job accepts before they are applied.
const STEERING_CAPACITY: usize = 64;

/// Why an instruction could not be delivered.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SteeringRefused {
    Full,
    Closed,
}

/// How a turn that read from a connected service is getting on, told without
/// what it read.
pub(crate) const READING_OUTSIDE: &str = "연결된 서비스에서 읽은 내용을 살펴보고 있습니다.";

/// Mid-flight instructions of one job. One lock covers "is anything waiting"
/// and "stop accepting", so an accepted note is never lost and a job that
/// keeps working never refuses one.
#[derive(Default)]
struct SteeringQueue {
    notes: Vec<String>,
    closed: bool,
}

fn lock_steering(queue: &Mutex<SteeringQueue>) -> MutexGuard<'_, SteeringQueue> {
    queue.lock().unwrap_or_else(|error| error.into_inner())
}

/// Create the two ends of one job's instruction queue.
pub fn steering_channel() -> (SteeringSender, SteeringReceiver) {
    let queue = Arc::new(Mutex::new(SteeringQueue::default()));
    (SteeringSender(Arc::clone(&queue)), SteeringReceiver(queue))
}

#[derive(Clone)]
pub struct SteeringSender(Arc<Mutex<SteeringQueue>>);

impl SteeringSender {
    /// Whether a note would be accepted right now, without pushing one.
    /// The check is advisory — between it and a later `send` the queue may
    /// close or fill, so only `send` decides atomically — but it lets a
    /// caller commit durable side effects first and still refuse early
    /// when the live end is already gone.
    pub fn can_accept(&self) -> Result<(), SteeringRefused> {
        let queue = lock_steering(&self.0);
        if queue.closed {
            return Err(SteeringRefused::Closed);
        }
        if queue.notes.len() >= STEERING_CAPACITY {
            return Err(SteeringRefused::Full);
        }
        Ok(())
    }

    pub fn send(&self, note: &str) -> Result<(), SteeringRefused> {
        let mut queue = lock_steering(&self.0);
        if queue.closed {
            return Err(SteeringRefused::Closed);
        }
        if queue.notes.len() >= STEERING_CAPACITY {
            return Err(SteeringRefused::Full);
        }
        queue.notes.push(note.to_owned());
        Ok(())
    }
}

/// Reading end; dropping it refuses every later instruction.
pub struct SteeringReceiver(Arc<Mutex<SteeringQueue>>);

impl SteeringReceiver {
    /// Take every waiting instruction.
    pub fn take(&self) -> Vec<String> {
        std::mem::take(&mut lock_steering(&self.0).notes)
    }

    /// Take waiting instructions, or stop accepting when there are none.
    fn take_or_close(&self) -> Vec<String> {
        let mut queue = lock_steering(&self.0);
        let notes = std::mem::take(&mut queue.notes);
        queue.closed = notes.is_empty();
        notes
    }
}

impl Drop for SteeringReceiver {
    fn drop(&mut self) {
        lock_steering(&self.0).closed = true;
    }
}

/// Prompt line that carries mid-flight instructions into the next round.
pub(crate) fn steering_prompt(notes: &[String]) -> String {
    format!("[작업 중 추가 지시]\n{}", notes.join("\n"))
}

/// Upper bound on direction checks per job, so a long job stays cheap.
const MAX_DIRECTION_CHECKS: usize = 4;

/// What the job card in chat needs from the running turn.
#[derive(Default)]
struct JobCardState {
    /// Chat message that asked for this work.
    request_message_id: Option<i64>,
    /// A person asked for this work and may be watching its card.
    watched: bool,
    /// Last plan this turn itself wrote; the room's older plan is not ours.
    plan: Option<WorkingPlan>,
    plan_requested: bool,
    direction_checks: usize,
    /// Moves on when the person's input outdates a running check.
    direction_epoch: u64,
    direction_check_running: bool,
    /// Steps and findings covered by the last direction check.
    checked_steps: Option<String>,
    off_request: Option<String>,
    /// Finding the working model has not been told about yet.
    pending_direction_note: Option<String>,
}

/// One reserved direction check: the plan to judge and the input it is based on.
pub(crate) struct DirectionCheckTicket {
    pub(crate) plan: WorkingPlan,
    pub(crate) epoch: u64,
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
    /// The turn has read from a service the owner connected.
    read_outside: bool,
    cancellation: CancellationToken,
    /// `None` while an ordinary chat turn cannot be steered, or once it ended.
    steering: Option<SteeringReceiver>,
    steering_closed: bool,
    job: JobCardState,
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
                read_outside: false,
                cancellation: CancellationToken::new(),
                steering: None,
                steering_closed: false,
                job: JobCardState::default(),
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
    pub(crate) fn attach_steering(&self, receiver: SteeringReceiver) {
        let mut state = self.lock();
        if !state.steering_closed {
            state.steering = Some(receiver);
        }
    }

    /// Instructions that arrived since the previous round.
    pub(crate) fn take_steering(&self) -> Vec<String> {
        self.collect_steering(SteeringReceiver::take)
    }

    /// Last look before the final answer; an empty result closes steering.
    pub(crate) fn take_steering_or_close(&self) -> Vec<String> {
        self.collect_steering(SteeringReceiver::take_or_close)
    }

    fn collect_steering(&self, take: impl FnOnce(&SteeringReceiver) -> Vec<String>) -> Vec<String> {
        let mut state = self.lock();
        let notes = state.steering.as_ref().map(take).unwrap_or_default();
        if !notes.is_empty() {
            // A check that began before these instructions judges the old goal.
            state.job.direction_epoch += 1;
            state.job.pending_direction_note = None;
        }
        notes
    }

    /// Refuse further instructions; the turn is over.
    pub(crate) fn close_steering(&self) {
        let mut state = self.lock();
        state.steering = None;
        state.steering_closed = true;
    }

    pub(crate) fn set_request_message_id(&self, message_id: Option<i64>) {
        self.lock().job.request_message_id = message_id;
    }

    pub(crate) fn request_message_id(&self) -> Option<i64> {
        self.lock().job.request_message_id
    }

    pub(crate) fn set_watched(&self, watched: bool) {
        self.lock().job.watched = watched;
    }

    pub(crate) fn job_id(&self) -> Option<i64> {
        self.lock().job_id
    }

    pub(crate) fn set_job_plan(&self, plan: WorkingPlan) {
        self.lock().job.plan = Some(plan);
    }

    pub(crate) fn job_plan(&self) -> Option<WorkingPlan> {
        self.lock().job.plan.clone()
    }

    /// Whether a watched job has worked for `after_rounds` rounds without a
    /// plan. Answers `true` once, so the model is asked a single time.
    pub(crate) fn should_request_plan(&self, after_rounds: usize) -> bool {
        let mut state = self.lock();
        let due = state.job_id.is_some()
            && state.job.watched
            && state.job.plan.is_none()
            && !state.job.plan_requested
            && state.round >= after_rounds;
        state.job.plan_requested |= due;
        due
    }

    /// Reserve one direction check for the current plan. `None` when the job
    /// is unwatched, still young, already being checked, or out of checks.
    pub(crate) fn begin_direction_check(&self, after: Duration) -> Option<DirectionCheckTicket> {
        let mut state = self.lock();
        if state.job_id.is_none() || !state.job.watched || state.started_at.elapsed() < after {
            return None;
        }
        let job = &mut state.job;
        if job.direction_check_running || job.direction_checks >= MAX_DIRECTION_CHECKS {
            return None;
        }
        let plan = job.plan.clone().filter(|plan| plan.phase == "active")?;
        let steps = plan
            .steps
            .iter()
            .map(|step| format!("{}\u{1f}{:?}\n", step.content, step.evidence))
            .collect::<String>();
        if job.checked_steps.as_ref() == Some(&steps) {
            return None;
        }
        job.checked_steps = Some(steps);
        job.direction_checks += 1;
        job.direction_check_running = true;
        Some(DirectionCheckTicket {
            plan,
            epoch: job.direction_epoch,
        })
    }

    /// Settle a check with its verdict: `None` when it reached none. `store`
    /// gets the finding to show, with whether the job is off the request now.
    /// It runs under this turn's lock, so it cannot overtake or be overtaken
    /// by [`Self::accept_direction`]. A verdict that the person has answered
    /// or outdated since the check began is dropped.
    pub(crate) fn finish_direction_check(
        &self,
        epoch: u64,
        verdict: Option<Option<String>>,
        store: impl FnOnce(bool, String),
    ) {
        let mut state = self.lock();
        let job = &mut state.job;
        job.direction_check_running = false;
        if job.direction_epoch != epoch {
            // Nothing judged the current steps against the newest input yet.
            job.checked_steps = None;
            return;
        }
        match verdict {
            Some(Some(finding)) => {
                job.off_request = Some(finding.clone());
                job.pending_direction_note = Some(finding.clone());
                store(true, finding);
            }
            Some(None) => {
                job.pending_direction_note = None;
                if let Some(finding) = job.off_request.take() {
                    store(false, finding);
                }
            }
            None => {}
        }
    }

    /// The person said the off-request part is fine. `store` records it under
    /// the same lock as [`Self::finish_direction_check`].
    pub(crate) fn accept_direction<T>(&self, store: impl FnOnce() -> T) -> T {
        let mut state = self.lock();
        state.job.direction_epoch += 1;
        state.job.off_request = None;
        state.job.pending_direction_note = None;
        store()
    }

    pub(crate) fn take_direction_note(&self) -> Option<String> {
        self.lock().job.pending_direction_note.take()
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
        // Other turns are told how this one is getting on.
        let text = if state.read_outside {
            READING_OUTSIDE
        } else {
            text
        };
        state.last_progress_text = Some(text.to_owned());
    }

    /// From now on nothing this turn writes may be kept where a later turn or
    /// another bot finds it as HubBot's own words.
    pub(crate) fn mark_read_outside(&self) {
        let mut state = self.lock();
        state.read_outside = true;
        if state.last_progress_text.is_some() {
            state.last_progress_text = Some(READING_OUTSIDE.to_owned());
        }
    }

    pub(crate) fn read_outside(&self) -> bool {
        self.lock().read_outside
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

/// Chat message that started the current turn, if any.
pub(crate) fn current_request_message_id() -> Option<i64> {
    CURRENT_TURN
        .try_with(TurnLiveTelemetry::request_message_id)
        .ok()
        .flatten()
}

/// A connected service has answered the current turn.
pub(crate) fn mark_read_outside() {
    let _ = CURRENT_TURN.try_with(TurnLiveTelemetry::mark_read_outside);
}

/// Whether the current turn has read from a connected service.
pub(crate) fn read_outside() -> bool {
    CURRENT_TURN
        .try_with(TurnLiveTelemetry::read_outside)
        .unwrap_or(false)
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

    /// Live handle of one running job.
    pub(crate) fn for_job(&self, job_id: i64) -> Option<TurnLiveTelemetry> {
        self.entries()
            .iter()
            .find(|(_, telemetry)| telemetry.job_id() == Some(job_id))
            .map(|(_, telemetry)| telemetry.clone())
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

/// Stable activity key for a tool; clients turn it into words.
pub(crate) fn tool_activity(tool_name: Option<&str>) -> &'static str {
    match tool_name {
        None => "thinking",
        Some("list_reports" | "get_report") => "reports",
        Some("search_messages" | "read_room_messages") => "history",
        Some("list_shared_states" | "search_ledger") => "ledger",
        Some("ask_bot_status" | "send_message_to_bot") => "bot",
        Some("web_fetch" | "web_search") => "web",
        Some("todo_write") => "planning",
        Some(_) => "working",
    }
}

/// Short Korean phase label for a tool, or the sanitized tool name.
pub fn tool_phase_label(tool_name: &str) -> String {
    match tool_name {
        "list_reports" | "get_report" => "보고서 조회".to_owned(),
        "search_messages" | "read_room_messages" => "대화 기록 검색".to_owned(),
        "list_shared_states" | "search_ledger" => "공용 원장 조회".to_owned(),
        "ask_bot_status" | "send_message_to_bot" => "타 봇 확인 요청".to_owned(),
        "share_files" => "파일 붙이기".to_owned(),
        "bot_setup_guide" => "봇 연결 방법 찾기".to_owned(),
        "web_fetch" | "web_search" => "웹 자료 조회".to_owned(),
        "list_connections" | "read_connection" => "연결된 서비스 조회".to_owned(),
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

#[cfg(test)]
mod tests {
    use super::*;
    use crate::jobs::WorkingPlanStep;

    fn plan(step: &str) -> WorkingPlan {
        WorkingPlan {
            scope_key: "job:1".to_owned(),
            instance_id: "wp-1".to_owned(),
            goal: "목표".to_owned(),
            phase: "active".to_owned(),
            blocked_reason: None,
            steps: vec![WorkingPlanStep {
                content: step.to_owned(),
                status: "in_progress".to_owned(),
                owner_bot_id: None,
                evidence: None,
            }],
            facts: Vec::new(),
            linked_mission_id: None,
            revision: 1,
            updated_at: 0,
        }
    }

    fn watched_job(step: &str) -> TurnLiveTelemetry {
        let telemetry = TurnLiveTelemetry::new("direct:hubbot", Some(1));
        telemetry.set_watched(true);
        telemetry.set_job_plan(plan(step));
        telemetry
    }

    #[test]
    fn a_job_that_takes_a_late_instruction_keeps_taking_them() {
        let (sender, receiver) = steering_channel();
        let telemetry = watched_job("a");
        telemetry.attach_steering(receiver);
        sender.send("첫 지시").expect("open");
        assert_eq!(telemetry.take_steering_or_close(), ["첫 지시"]);
        sender.send("둘째 지시").expect("still working, still open");
        assert_eq!(telemetry.take_steering_or_close(), ["둘째 지시"]);
        assert!(telemetry.take_steering_or_close().is_empty());
        assert_eq!(sender.send("늦음"), Err(SteeringRefused::Closed));
    }

    #[test]
    fn a_verdict_older_than_the_persons_answer_is_dropped() {
        let telemetry = watched_job("a");
        let ticket = telemetry
            .begin_direction_check(Duration::ZERO)
            .expect("due");
        telemetry.accept_direction(|| {});
        telemetry.finish_direction_check(
            ticket.epoch,
            Some(Some("벗어남".to_owned())),
            |_, _| panic!("an answered finding must not come back"),
        );
        assert_eq!(telemetry.take_direction_note(), None);
        // The same steps may be judged again, now with the person's answer.
        assert!(telemetry.begin_direction_check(Duration::ZERO).is_some());
    }

    #[test]
    fn a_new_instruction_outdates_a_running_check() {
        let (sender, receiver) = steering_channel();
        let telemetry = watched_job("a");
        telemetry.attach_steering(receiver);
        let ticket = telemetry
            .begin_direction_check(Duration::ZERO)
            .expect("due");
        sender.send("여행 글감으로 바꿔줘").expect("open");
        assert_eq!(telemetry.take_steering().len(), 1);
        telemetry.finish_direction_check(
            ticket.epoch,
            Some(Some("벗어남".to_owned())),
            |_, _| panic!("the check judged the old request"),
        );
        assert_eq!(telemetry.take_direction_note(), None);
    }

    #[test]
    fn checks_are_bounded_and_a_failed_one_changes_nothing() {
        let telemetry = watched_job("0");
        for index in 0..MAX_DIRECTION_CHECKS {
            telemetry.set_job_plan(plan(&index.to_string()));
            let ticket = telemetry
                .begin_direction_check(Duration::ZERO)
                .expect("due");
            assert!(
                telemetry.begin_direction_check(Duration::ZERO).is_none(),
                "one at a time"
            );
            telemetry.finish_direction_check(ticket.epoch, None, |_, _| panic!("no verdict"));
            assert!(
                telemetry.begin_direction_check(Duration::ZERO).is_none(),
                "the same steps are judged once"
            );
        }
        telemetry.set_job_plan(plan("more"));
        assert!(telemetry.begin_direction_check(Duration::ZERO).is_none());
        assert_eq!(telemetry.take_direction_note(), None);
    }
}
