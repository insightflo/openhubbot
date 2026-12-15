use chrono::{DateTime, Utc};
use rusqlite::{Connection, Row, params};
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet, VecDeque};
use std::future::Future;
use std::panic::AssertUnwindSafe;
use std::path::Path;
use std::pin::Pin;
use std::sync::{Arc, Mutex, MutexGuard};
use thiserror::Error;
use tokio::sync::mpsc;
use tokio::task::JoinHandle;
use tokio_util::sync::CancellationToken;

const STEERING_CHANNEL_CAPACITY: usize = 64;
const INTERRUPTED_ERROR: &str = "interrupted by process restart before the job could resume";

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
    Completed,
    Failed,
    Cancelled,
}

impl HubBotJobStatus {
    fn as_str(self) -> &'static str {
        match self {
            Self::Queued => "queued",
            Self::Running => "running",
            Self::Completed => "completed",
            Self::Failed => "failed",
            Self::Cancelled => "cancelled",
        }
    }

    fn parse(value: &str) -> Result<Self, JobsError> {
        match value {
            "queued" => Ok(Self::Queued),
            "running" => Ok(Self::Running),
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

/// One user-facing report emitted by the pool. Single-job completions have
/// `batch_id == None` and one job; batch completions carry every sibling.
#[derive(Clone, Debug, PartialEq)]
pub struct HubBotJobReport {
    pub batch_id: Option<String>,
    pub jobs: Vec<HubBotJobRecord>,
    pub text: String,
}

/// Result produced by a job executor: a concise user-visible summary or an
/// operator-safe failure string.
pub type JobExecutionResult = Result<String, String>;
/// Boxed executor future stored behind the object-safe executor trait.
pub type JobExecutionFuture = Pin<Box<dyn Future<Output = JobExecutionResult> + Send + 'static>>;

/// Object-safe asynchronous job executor. The receiver is the job's live
/// mid-flight steering channel; the token is independent per job.
pub trait JobExecutor: Send + Sync + 'static {
    fn execute(
        &self,
        job: HubBotJobRecord,
        cancellation: CancellationToken,
        steering: mpsc::Receiver<String>,
    ) -> JobExecutionFuture;
}

impl<F, Fut> JobExecutor for F
where
    F: Fn(HubBotJobRecord, CancellationToken, mpsc::Receiver<String>) -> Fut
        + Send
        + Sync
        + 'static,
    Fut: Future<Output = JobExecutionResult> + Send + 'static,
{
    fn execute(
        &self,
        job: HubBotJobRecord,
        cancellation: CancellationToken,
        steering: mpsc::Receiver<String>,
    ) -> JobExecutionFuture {
        Box::pin((self)(job, cancellation, steering))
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
}

struct QueuedJob {
    id: i64,
    executor: Arc<dyn JobExecutor>,
    cancellation: CancellationToken,
    steering_tx: mpsc::Sender<String>,
    steering_rx: Option<mpsc::Receiver<String>>,
}

struct RunningJob {
    cancellation: CancellationToken,
    steering_tx: mpsc::Sender<String>,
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
                conn.execute(
                    "UPDATE hubbot_jobs SET status = ?, started_at = ? WHERE id = ? AND status = 'queued'",
                    params![HubBotJobStatus::Running.as_str(), format_time(now), id],
                )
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
            tokio::spawn(async move {
                let outcome = future.await;
                inner.finish_from_executor(id, outcome);
            });
        }
    }

    fn finish_from_executor(self: &Arc<Self>, id: i64, outcome: JobExecutionResult) {
        let token_cancelled = self
            .lock_running()
            .get(&id)
            .is_some_and(|running| running.cancellation.is_cancelled());
        let terminal = if token_cancelled {
            TerminalOutcome::Cancelled {
                reason: "job cancelled".to_owned(),
            }
        } else {
            match outcome {
                Ok(summary) => TerminalOutcome::Completed { summary },
                Err(error) => TerminalOutcome::Failed { error },
            }
        };
        if let Err(error) = self.settle_job(id, terminal) {
            tracing::error!(job_id = id, error = %error, "failed to settle HubBot job");
        }
    }

    fn settle_job(self: &Arc<Self>, id: i64, terminal: TerminalOutcome) -> Result<bool, JobsError> {
        let now = Utc::now();
        {
            let conn = self.lock_db();
            let current = query_optional_record(&conn, id)?;
            let Some(current) = current else {
                return Err(JobsError::NotFound(id));
            };
            if current.is_terminal() {
                return Ok(false);
            }
            let (status, result_summary, error) = terminal.parts();
            conn.execute(
                "UPDATE hubbot_jobs
                 SET status = ?, result_summary = ?, error = ?, finished_at = ?
                 WHERE id = ?",
                params![status.as_str(), result_summary, error, format_time(now), id],
            )?;
        }
        self.lock_running().remove(&id);

        let record = self.require_job(id)?;
        if let Some(report) = self.report_for_terminal(&record)? {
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
    Failed { error: String },
    Cancelled { reason: String },
}

impl TerminalOutcome {
    fn parts(self) -> (HubBotJobStatus, Option<String>, Option<String>) {
        match self {
            Self::Completed { summary } => (HubBotJobStatus::Completed, Some(summary), None),
            Self::Failed { error } => (HubBotJobStatus::Failed, None, Some(error)),
            Self::Cancelled { reason } => (HubBotJobStatus::Cancelled, None, Some(reason)),
        }
    }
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
    /// left active by a previous process. Since executor closures are live
    /// in-memory behavior and cannot be persisted, interrupted `queued` and
    /// `running` rows are marked `failed` rather than silently resurrected.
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
            }),
        };
        pool.recover_interrupted_jobs()?;
        Ok(pool)
    }

    /// Mark rows orphaned by a previous process as failed. Returns the number
    /// of interrupted rows recovered.
    pub fn recover_interrupted_jobs(&self) -> Result<usize, JobsError> {
        let conn = self.inner.lock_db();
        let count = conn.execute(
            "UPDATE hubbot_jobs
             SET status = 'failed', error = ?, finished_at = ?
             WHERE status IN ('queued', 'running')",
            params![INTERRUPTED_ERROR, format_time(Utc::now())],
        )?;
        Ok(count)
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
        let id = {
            let conn = self.inner.lock_db();
            insert_job_row(&conn, &input, HubBotJobStatus::Queued, false)?
        };
        let (steering_tx, steering_rx) = mpsc::channel(STEERING_CHANNEL_CAPACITY);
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
    pub fn register_detached(
        &self,
        mut input: HubBotJobInput,
        token: CancellationToken,
        handle: JoinHandle<JobExecutionResult>,
    ) -> Result<HubBotJobRecord, JobsError> {
        input.kind = HubBotJobKind::DetachedTurn;
        validate_input(&input)?;
        let id = {
            let conn = self.inner.lock_db();
            insert_job_row(&conn, &input, HubBotJobStatus::Running, true)?
        };
        let (steering_tx, steering_rx) = mpsc::channel(STEERING_CHANNEL_CAPACITY);
        drop(steering_rx);
        self.inner.lock_running().insert(
            id,
            RunningJob {
                cancellation: token,
                steering_tx,
            },
        );
        let inner = Arc::clone(&self.inner);
        tokio::spawn(async move {
            let outcome = match handle.await {
                Ok(outcome) => outcome,
                Err(error) => Err(format!("detached job join failure: {error}")),
            };
            inner.finish_from_executor(id, outcome);
        });
        self.inner.require_job(id)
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
    /// is never triggered.
    pub fn finish_sync_routine_job(
        &self,
        id: i64,
        ok: bool,
        result_summary: Option<&str>,
        error: Option<&str>,
        reply_message_id: Option<i64>,
    ) -> Result<HubBotJobRecord, JobsError> {
        let status = if ok {
            HubBotJobStatus::Completed
        } else {
            HubBotJobStatus::Failed
        };
        let finished_at = format_time(Utc::now());
        {
            let conn = self.inner.lock_db();
            let updated = conn.execute(
                "UPDATE hubbot_jobs
                 SET status = ?, progress_detail = NULL, result_summary = ?, error = ?,
                     reply_message_id = ?, finished_at = ?
                 WHERE id = ?",
                params![
                    status.as_str(),
                    result_summary,
                    error,
                    reply_message_id,
                    finished_at,
                    id,
                ],
            )?;
            if updated == 0 {
                return Err(JobsError::NotFound(id));
            }
        }
        self.inner.require_job(id)
    }

    /// Append a follow-up instruction durably and deliver it to the live job
    /// steering channel when the job is queued or running.
    pub fn steer_job(&self, id: i64, message: &str) -> Result<(), JobsError> {
        let message = message.trim();
        if message.is_empty() {
            return Err(JobsError::Validation(
                "steering message must not be empty".to_owned(),
            ));
        }
        {
            let conn = self.inner.lock_db();
            let current = query_optional_record(&conn, id)?.ok_or(JobsError::NotFound(id))?;
            if current.is_terminal() {
                return Err(JobsError::NotActive(id));
            }
            let mut notes = current.steering_notes();
            notes.push(message.to_owned());
            conn.execute(
                "UPDATE hubbot_jobs SET steering_notes_json = ? WHERE id = ?",
                params![serde_json::to_string(&notes)?, id],
            )?;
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
        sender.try_send(message.to_owned()).map_err(|error| {
            JobsError::SteeringUnavailable(match error {
                mpsc::error::TrySendError::Full(_) => format!("job {id} steering channel is full"),
                mpsc::error::TrySendError::Closed(_) => {
                    format!("job {id} steering channel is closed")
                }
            })
        })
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
            .settle_job(id, TerminalOutcome::Cancelled { reason })?;
        self.inner.require_job(id)
    }

    /// Fetch one durable job record.
    pub fn get_job(&self, id: i64) -> Result<Option<HubBotJobRecord>, JobsError> {
        let conn = self.inner.lock_db();
        query_optional_record(&conn, id)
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

    /// Compact (<= 600 chars) work-session ledger: active/queued Work
    /// Sessions plus the last `max_completed` finished ones, one line each.
    /// Empty when there is no work-session history at all.
    pub fn work_ledger_summary(&self, max_completed: usize) -> String {
        let active = self
            .list_jobs(Some(HubBotJobStatus::Running), 5)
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
        if active.is_empty() && queued.is_empty() && completed.is_empty() {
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
        );",
    )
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
            result_summary, error, reply_message_id, created_at, started_at, finished_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, '[]', NULL, NULL, NULL, ?, ?, NULL)",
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
        ],
    )?;
    Ok(conn.last_insert_rowid())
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
    result_summary, error, reply_message_id, created_at, started_at, finished_at
    FROM hubbot_jobs";

fn record_from_row(row: &Row<'_>) -> Result<HubBotJobRecord, rusqlite::Error> {
    let kind_raw: String = row.get("kind")?;
    let status_raw: String = row.get("status")?;
    let kind = HubBotJobKind::parse(&kind_raw).map_err(invalid_sql_data)?;
    let status = HubBotJobStatus::parse(&status_raw).map_err(invalid_sql_data)?;
    let created_at: String = row.get("created_at")?;
    let started_at: Option<String> = row.get("started_at")?;
    let finished_at: Option<String> = row.get("finished_at")?;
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
    })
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
        out.push_str(&format!(
            "\n- #{} [{}] {}{}",
            job.id,
            job.status.as_str(),
            clip(&job.title, 80),
            job.batch_id
                .as_ref()
                .map(|batch| format!(" (batch: {batch})"))
                .unwrap_or_default()
        ));
    }
    out.push_str("\n[/background_jobs]");
    out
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
/// answer. Explicit background jobs use the clean work-session report card
/// (`📋 [작업 완료 · 제목]` / `⚠️ [작업 중단 · 제목]`).
pub fn format_single_job_report(job: &HubBotJobRecord) -> String {
    if job.kind == HubBotJobKind::DetachedTurn {
        let detail = job
            .result_summary
            .as_deref()
            .or(job.error.as_deref())
            .unwrap_or("");
        return match job.status {
            HubBotJobStatus::Completed => {
                let text = clip(detail, 3000);
                if text.trim().is_empty() {
                    "요청을 마무리했지만 결과 텍스트가 비어 있습니다.".to_owned()
                } else {
                    text
                }
            }
            HubBotJobStatus::Failed => {
                let text = clip(detail, 3000);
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
    let heading = match job.status {
        HubBotJobStatus::Completed => format!("📋 [작업 완료 · {}]", clip(&job.title, 80)),
        HubBotJobStatus::Failed => format!("⚠️ [작업 중단 · {}]", clip(&job.title, 80)),
        HubBotJobStatus::Cancelled => format!("⏹️ [작업 취소 · {}]", clip(&job.title, 80)),
        HubBotJobStatus::Queued | HubBotJobStatus::Running => {
            format!("🔎 [작업 진행 중 · {}]", clip(&job.title, 80))
        }
    };
    let detail = job
        .result_summary
        .as_deref()
        .or(job.error.as_deref())
        .unwrap_or("세부 결과 없음");
    format!("{heading}\n{}", clip(detail, 3000))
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
    use serde_json::json;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::time::Duration;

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
        let release = Arc::new(tokio::sync::Notify::new());
        let release_executor = Arc::clone(&release);
        let started = std::time::Instant::now();
        let record = pool
            .enqueue(
                HubBotJobInput::background("slow", "prompt"),
                move |_job: HubBotJobRecord,
                      _token: tokio_util::sync::CancellationToken,
                      _rx: tokio::sync::mpsc::Receiver<String>| {
                    let release = Arc::clone(&release_executor);
                    async move {
                        release.notified().await;
                        Ok("done".to_owned())
                    }
                },
            )
            .expect("enqueue");
        assert!(started.elapsed() < Duration::from_millis(100));
        assert!(matches!(
            record.status,
            HubBotJobStatus::Queued | HubBotJobStatus::Running
        ));
        release.notify_one();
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
                          _rx: tokio::sync::mpsc::Receiver<String>| {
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
                      _rx: tokio::sync::mpsc::Receiver<String>| async move {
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
                 mut steering: tokio::sync::mpsc::Receiver<String>| async move {
                    match steering.recv().await {
                        Some(note) => Ok(format!("steered: {note}")),
                        None => Err("steering closed".to_owned()),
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
                      _rx: tokio::sync::mpsc::Receiver<String>| {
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
    fn startup_recovery_marks_interrupted_rows_failed() {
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
        assert_eq!(job.status, HubBotJobStatus::Failed);
        assert_eq!(job.error.as_deref(), Some(INTERRUPTED_ERROR));
        assert!(reports.lock().expect("reports").is_empty());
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
}
