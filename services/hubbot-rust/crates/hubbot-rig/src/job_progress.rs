//! What a job shows on its card in chat: the plan it wrote, whether it left
//! the request, and what it is doing right now.
//!
//! The rows live beside `hubbot_jobs`, keyed by job id. A chat turn keeps its
//! working plan under its room, so the job needs its own copy: otherwise the
//! next request in that room would rewrite a finished job's card.

use crate::jobs::{
    HubBotJobInput, HubBotJobKind, HubBotJobRecord, HubBotJobStatus, JobsError, WorkSessionPool,
    WorkingPlan, query_card_jobs, truncate_chars_exact,
};
use crate::live_turn::{TurnLiveSnapshot, tool_activity};
use chrono::Utc;
use rusqlite::{Connection, OptionalExtension, params};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::collections::HashMap;

/// Work that ends sooner only needs its answer, not a card.
const CARD_MIN_SECONDS: i64 = 60;
const MAX_REQUEST_CHARS: usize = 600;
const MAX_STEP_DETAIL_CHARS: usize = 200;
const MAX_RESULT_CHARS: usize = 400;

/// Prefix of auto-generated titles; the card shows the request itself.
pub(crate) const DETACHED_JOB_PREFIX: &str = "이어서 확인";

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum DirectionState {
    OffRequest,
    BackOnTrack,
    /// The person said the off-request part is fine.
    Accepted,
}

/// Latest finding of a job's direction check.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct JobDirection {
    pub state: DirectionState,
    pub note: String,
    pub at: String,
}

impl JobDirection {
    pub fn new(state: DirectionState, note: impl Into<String>) -> Self {
        Self {
            state,
            note: note.into(),
            at: Utc::now().to_rfc3339(),
        }
    }
}

#[derive(Default)]
struct StoredProgress {
    request_message_id: Option<i64>,
    plan: Option<WorkingPlan>,
    direction: Option<JobDirection>,
}

pub(crate) fn initialize_progress_schema(conn: &Connection) -> Result<(), rusqlite::Error> {
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS hubbot_job_progress (
            job_id INTEGER PRIMARY KEY,
            request_message_id INTEGER,
            plan_json TEXT,
            direction_json TEXT
        );",
    )
}

/// Whether no human asked for this job (system, watcher, or routine origin).
pub(crate) fn is_system_requester(requested_by: Option<&str>) -> bool {
    let requester = requested_by
        .map(|value| value.trim().to_ascii_lowercase())
        .unwrap_or_default();
    matches!(requester.as_str(), "" | "hubbot" | "watcher" | "system")
        || ["routine:", "watcher:", "system:"]
            .iter()
            .any(|prefix| requester.starts_with(prefix))
}

/// Only work a person asked for gets a card.
pub(crate) fn is_card_job(input: &HubBotJobInput) -> bool {
    input.kind != HubBotJobKind::Routine
        && !input.is_bot_report_child
        && !input.is_outreach_followup
        && input.report_context.is_none()
        && !is_system_requester(input.requested_by.as_deref())
}

/// Register a job that gets a card. A job without a row never shows one.
pub(crate) fn insert_progress_row(
    conn: &Connection,
    job_id: i64,
    request_message_id: Option<i64>,
) -> Result<(), rusqlite::Error> {
    conn.execute(
        "INSERT OR IGNORE INTO hubbot_job_progress (job_id, request_message_id) VALUES (?, ?)",
        params![job_id, request_message_id],
    )?;
    Ok(())
}

/// Card rows plus how many watched jobs run without a card yet.
#[derive(Clone, Debug, Default)]
pub struct JobCards {
    pub cards: Vec<Value>,
    pub pending: usize,
    /// Every watched job that has not ended, with or without a card. The hub
    /// shows HubBot as working in these rooms.
    pub active: Vec<Value>,
}

impl WorkSessionPool {
    pub(crate) fn is_watched_job(&self, job_id: i64) -> bool {
        self.lock_db()
            .query_row(
                "SELECT 1 FROM hubbot_job_progress WHERE job_id = ?",
                params![job_id],
                |_| Ok(()),
            )
            .optional()
            .is_ok_and(|row| row.is_some())
    }

    pub(crate) fn save_job_plan(&self, job_id: i64, plan: &WorkingPlan) -> Result<(), JobsError> {
        self.lock_db().execute(
            "UPDATE hubbot_job_progress SET plan_json = ? WHERE job_id = ?",
            params![serde_json::to_string(plan)?, job_id],
        )?;
        Ok(())
    }

    /// Store a direction finding while the job is still open. A verdict that
    /// arrives after the end no longer describes anything the job can fix.
    pub(crate) fn save_job_direction(
        &self,
        job_id: i64,
        direction: &JobDirection,
    ) -> Result<(), JobsError> {
        self.lock_db().execute(
            "UPDATE hubbot_job_progress SET direction_json = ?
             WHERE job_id = ? AND EXISTS (
                SELECT 1 FROM hubbot_jobs WHERE id = ? AND status IN ('queued', 'running', 'waiting')
             )",
            params![serde_json::to_string(direction)?, job_id, job_id],
        )?;
        Ok(())
    }

    /// Record that the person is fine with the off-request part.
    pub fn accept_job_direction(&self, job_id: i64) -> Result<(), JobsError> {
        let record = || {
            let direction = stored_progress(&self.lock_db(), job_id, 1)?
                .remove(&job_id)
                .and_then(|progress| progress.direction)
                .filter(|direction| direction.state == DirectionState::OffRequest);
            match direction {
                Some(direction) => self.save_job_direction(
                    job_id,
                    &JobDirection::new(DirectionState::Accepted, direction.note),
                ),
                None => Ok(()),
            }
        };
        match self.live_turns().for_job(job_id) {
            Some(telemetry) => telemetry.accept_direction(record),
            None => record(),
        }
    }

    /// Newest cards first.
    pub fn job_cards(&self, limit: usize) -> Result<JobCards, JobsError> {
        let (jobs, mut stored) = {
            let conn = self.lock_db();
            let jobs = query_card_jobs(&conn, limit)?;
            let mut stored = stored_progress(&conn, i64::MAX, limit)?;
            for job in jobs.iter().skip(limit) {
                stored.extend(stored_progress(&conn, job.id, 1)?);
            }
            (jobs, stored)
        };
        let live = self.live_turns();
        let mut result = JobCards::default();
        for job in &jobs {
            let progress = stored.remove(&job.id).unwrap_or_default();
            let actively_executing = matches!(
                job.status,
                HubBotJobStatus::Queued | HubBotJobStatus::Running
            );
            if actively_executing {
                result.active.push(json!({
                    "id": job.id,
                    "room_id": job.source_room_id,
                    "title": card_title(job),
                    "started_at": job.started_at.unwrap_or(job.created_at),
                }));
            }
            if !shows_card(job, &progress) {
                result.pending += usize::from(actively_executing);
                continue;
            }
            let snapshot = live.for_job(job.id).map(|telemetry| telemetry.snapshot());
            result.cards.push(card_json(job, &progress, snapshot));
        }
        Ok(result)
    }
}

/// Progress of the newest `limit` jobs up to `newest_id`.
fn stored_progress(
    conn: &Connection,
    newest_id: i64,
    limit: usize,
) -> Result<HashMap<i64, StoredProgress>, JobsError> {
    let mut statement = conn.prepare(
        "SELECT job_id, request_message_id, plan_json, direction_json
         FROM hubbot_job_progress WHERE job_id <= ? ORDER BY job_id DESC LIMIT ?",
    )?;
    let limit = i64::try_from(limit).unwrap_or(i64::MAX);
    let rows = statement.query_map(params![newest_id, limit], |row| {
        Ok((
            row.get(0)?,
            StoredProgress {
                request_message_id: row.get(1)?,
                plan: parse_column(row.get(2)?),
                direction: parse_column(row.get(3)?),
            },
        ))
    })?;
    rows.collect::<Result<_, _>>().map_err(Into::into)
}

/// A damaged column hides that part of the card, never the whole list.
fn parse_column<T: serde::de::DeserializeOwned>(raw: Option<String>) -> Option<T> {
    raw.and_then(|raw| serde_json::from_str(&raw).ok())
}

fn shows_card(job: &HubBotJobRecord, progress: &StoredProgress) -> bool {
    let started = job.started_at.unwrap_or(job.created_at);
    let ended = job.finished_at.unwrap_or_else(Utc::now);
    progress.plan.is_some() || (ended - started).num_seconds() >= CARD_MIN_SECONDS
}

fn card_title(job: &HubBotJobRecord) -> String {
    let title = job
        .title
        .strip_prefix(DETACHED_JOB_PREFIX)
        .map(|rest| rest.trim_start_matches(':'))
        .unwrap_or(&job.title);
    truncate_chars_exact(title.trim(), 120)
}

fn card_json(
    job: &HubBotJobRecord,
    progress: &StoredProgress,
    live: Option<TurnLiveSnapshot>,
) -> Value {
    let clip = |value: &str, max: usize| truncate_chars_exact(value.trim(), max);
    let steps = progress
        .plan
        .iter()
        .flat_map(|plan| &plan.steps)
        .map(|step| {
            json!({
                "title": step.content,
                "status": step.status,
                "detail": step.evidence.as_deref().map(|text| clip(text, MAX_STEP_DETAIL_CHARS)),
            })
        })
        .collect::<Vec<_>>();
    let live = live
        .filter(|_| job.status == HubBotJobStatus::Running)
        .map(|live| {
            json!({
                "activity": tool_activity(live.current_tool.as_deref()),
                "waiting_on": live.waiting_on_bot.map(|waiting| json!({
                    "name": waiting.display_name,
                    "seconds": waiting.since.elapsed().as_secs(),
                })),
            })
        });
    json!({
        "id": job.id,
        "kind": job.kind,
        "status": job.status,
        "title": card_title(job),
        "request": clip(&job.prompt, MAX_REQUEST_CHARS),
        "request_message_id": progress.request_message_id,
        "room_id": job.source_room_id,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
        "steps": steps,
        "blocked_reason": progress.plan.as_ref().and_then(|plan| plan.blocked_reason.clone()),
        "progress_detail": job.progress_detail,
        "steering_notes": job.steering_notes(),
        "direction": progress.direction,
        "live": live,
        "reply_message_id": job.reply_message_id,
        "result_summary": job.result_summary.as_deref().map(|text| clip(text, MAX_RESULT_CHARS)),
        "error": job.error.as_deref().map(|text| clip(text, MAX_RESULT_CHARS)),
    })
}
