//! Per-job side-effect tool journal (`hubbot_tool_journal`).
//!
//! A `background` / `routine` job can be re-run after a process restart. Every
//! mutating tool call made inside such a job is recorded here before it runs,
//! so the resumed run never repeats a call that already succeeded and never
//! blindly retries one whose outcome is unknown.
//!
//! Only a SHA-256 of the canonical arguments is stored (never the arguments),
//! and stored results are secret-redacted.

use crate::jobs::{JobsError, WorkSessionPool};
use crate::redact::SecretRedactor;
use crate::tools::{ActionExecutionResult, BROKER_ERROR_RESULT_MARKER, HubBotAction};
use chrono::Utc;
use rusqlite::{OptionalExtension, params};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, HashMap};
use std::future::Future;

/// What the caller must do with one side-effect call.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum JournalDecision {
    /// Run the tool, then call [`JobJournal::finish_side_effect_call`].
    Execute { seq: i64 },
    /// Already succeeded before; return the stored result without running.
    Replay {
        seq: i64,
        result_json: Option<String>,
    },
    /// A call of this tool (or of its conflict group) has no known outcome.
    /// Do not run it.
    UnknownInFlight { seq: i64 },
}

/// One journal row, as shown to a resumed job.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct JournalEntry {
    pub tool_name: String,
    pub seq: i64,
    pub status: String,
    pub result_json: Option<String>,
}

/// Journal cursor for one execution of one job. `seq` counts identical
/// `(tool_name, args_hash)` calls within this execution, so a re-run lines its
/// calls up with the rows written by the previous run.
pub struct JobJournal {
    pool: WorkSessionPool,
    job_id: i64,
    calls: HashMap<(String, String), i64>,
}

/// Tools that all post through `BrokerClient::send_message`.
const OUTBOUND_MESSAGING_TOOLS: &[&str] =
    &["send_message_to_bot", "broadcast_message", "ask_bot_status"];

/// Tools that share one unknown-outcome gate: an unresolved call of any member
/// halts all of them, so a model cannot resend through a sibling tool.
fn conflict_group_tools<'a>(tool_name: &'a &'a str) -> &'a [&'a str] {
    if OUTBOUND_MESSAGING_TOOLS.contains(tool_name) {
        OUTBOUND_MESSAGING_TOOLS
    } else {
        std::slice::from_ref(tool_name)
    }
}

/// A send error that shows the broker never accepted the message: a 4xx
/// rejection or a body that was never encoded. Timeouts, connection errors,
/// 5xx and undecodable replies may all follow a broker commit.
fn is_pre_commit_rejection(error: &str) -> bool {
    if error.starts_with("broker request body encode failed") {
        return true;
    }
    error
        .strip_prefix("broker returned HTTP ")
        .and_then(|rest| rest.split(':').next())
        .and_then(|status| status.trim().parse::<u16>().ok())
        .is_some_and(|status| (400..500).contains(&status) && status != 408)
}

/// Whether a failed call may safely be retried. `false` leaves the row
/// `started` so it is never sent again without a human check.
fn is_retryable_failure(tool_name: &str, result: &ActionExecutionResult) -> bool {
    if !OUTBOUND_MESSAGING_TOOLS.contains(&tool_name) {
        return true;
    }
    let items = |key: &str| {
        result
            .data
            .get(key)
            .and_then(Value::as_array)
            .filter(|items| !items.is_empty())
    };
    if items("deliveries").is_some() {
        return false;
    }
    if let Some(failures) = items("failures") {
        return failures.iter().all(|failure| {
            failure["error"]
                .as_str()
                .is_some_and(is_pre_commit_rejection)
        });
    }
    if result.data["error"] == BROKER_ERROR_RESULT_MARKER {
        return result
            .message
            .split_once("실행 실패: ")
            .is_some_and(|(_, error)| is_pre_commit_rejection(error));
    }
    // Local validation refused the call before anything was sent.
    true
}

fn canonicalize(value: &Value) -> Value {
    match value {
        Value::Object(map) => {
            let sorted: BTreeMap<&String, Value> =
                map.iter().map(|(k, v)| (k, canonicalize(v))).collect();
            json!(sorted)
        }
        Value::Array(items) => Value::Array(items.iter().map(canonicalize).collect()),
        other => other.clone(),
    }
}

/// SHA-256 hex of the key-sorted JSON form of `args`.
pub fn args_hash(args: &Value) -> String {
    let digest = Sha256::digest(canonicalize(args).to_string().as_bytes());
    digest.iter().map(|byte| format!("{byte:02x}")).collect()
}

impl JobJournal {
    pub fn new(pool: WorkSessionPool, job_id: i64) -> Self {
        Self {
            pool,
            job_id,
            calls: HashMap::new(),
        }
    }

    pub fn begin_side_effect_call(
        &mut self,
        tool_name: &str,
        args: &Value,
    ) -> Result<JournalDecision, JobsError> {
        let hash = args_hash(args);
        let counter = self
            .calls
            .entry((tool_name.to_owned(), hash.clone()))
            .or_insert(0);
        *counter += 1;
        let seq = *counter;
        let conn = self.pool.lock_db();
        // Any unresolved call in the conflict group halts it for the whole
        // job: a resumed model may reword the arguments or switch to a sibling
        // tool, which would slip past a per-hash or per-tool check.
        for tool in conflict_group_tools(&tool_name) {
            let unresolved: Option<i64> = conn
                .query_row(
                    "SELECT seq FROM hubbot_tool_journal
                     WHERE job_id = ?1 AND tool_name = ?2 AND status = 'started'
                     LIMIT 1",
                    params![self.job_id, tool],
                    |row| row.get(0),
                )
                .optional()?;
            if let Some(seq) = unresolved {
                return Ok(JournalDecision::UnknownInFlight { seq });
            }
        }
        let prior: Option<(String, Option<String>)> = conn
            .query_row(
                "SELECT status, result_json FROM hubbot_tool_journal
                 WHERE job_id = ?1 AND tool_name = ?2 AND args_hash = ?3 AND seq = ?4",
                params![self.job_id, tool_name, hash, seq],
                |row| Ok((row.get(0)?, row.get(1)?)),
            )
            .optional()?;
        if let Some((status, result_json)) = prior
            && status == "succeeded"
        {
            return Ok(JournalDecision::Replay { seq, result_json });
        }
        // No row, or a confirmed `failed` one that may be retried.
        let now = Utc::now().timestamp_millis();
        conn.execute(
            "INSERT INTO hubbot_tool_journal
                (job_id, seq, tool_name, args_hash, status, result_json, created_at_ms, updated_at_ms)
             VALUES (?1, ?2, ?3, ?4, 'started', NULL, ?5, ?5)
             ON CONFLICT(job_id, tool_name, args_hash, seq)
             DO UPDATE SET status = 'started', result_json = NULL, updated_at_ms = ?5",
            params![self.job_id, seq, tool_name, hash, now],
        )?;
        Ok(JournalDecision::Execute { seq })
    }

    pub fn finish_side_effect_call(
        &self,
        tool_name: &str,
        args: &Value,
        seq: i64,
        ok: bool,
        result_json: &str,
    ) -> Result<(), JobsError> {
        self.pool.lock_db().execute(
            "UPDATE hubbot_tool_journal
             SET status = ?1, result_json = ?2, updated_at_ms = ?3
             WHERE job_id = ?4 AND tool_name = ?5 AND args_hash = ?6 AND seq = ?7",
            params![
                if ok { "succeeded" } else { "failed" },
                result_json,
                Utc::now().timestamp_millis(),
                self.job_id,
                tool_name,
                args_hash(args),
                seq,
            ],
        )?;
        Ok(())
    }
}

impl WorkSessionPool {
    /// Journal rows of one job in the order they were first attempted.
    pub fn tool_journal_entries(&self, job_id: i64) -> Result<Vec<JournalEntry>, JobsError> {
        let conn = self.lock_db();
        let mut statement = conn.prepare(
            "SELECT tool_name, seq, status, result_json FROM hubbot_tool_journal
             WHERE job_id = ?1 ORDER BY created_at_ms, rowid",
        )?;
        let rows = statement.query_map(params![job_id], |row| {
            Ok(JournalEntry {
                tool_name: row.get(0)?,
                seq: row.get(1)?,
                status: row.get(2)?,
                result_json: row.get(3)?,
            })
        })?;
        Ok(rows.collect::<Result<Vec<_>, _>>()?)
    }
}

/// CEO-facing request to verify calls whose outcome is unknown, if any.
pub fn unknown_outcome_notice(entries: &[JournalEntry]) -> Option<String> {
    let mut tools: BTreeMap<&str, usize> = BTreeMap::new();
    for entry in entries.iter().filter(|entry| entry.status == "started") {
        *tools.entry(entry.tool_name.as_str()).or_default() += 1;
    }
    if tools.is_empty() {
        return None;
    }
    let list = tools
        .iter()
        .map(|(tool, count)| format!("`{tool}` {count}건"))
        .collect::<Vec<_>>()
        .join(", ");
    Some(format!(
        "⚠️ 확인 요청: 앞서 시작한 {list}의 실행 여부를 알 수 없어 다시 실행하지 않았습니다. 실제로 처리됐는지 확인해 주세요."
    ))
}

/// Run one job tool call through the journal. Returns the result and whether
/// the tool was *not* executed this time (replayed or halted). Read-only
/// actions bypass the journal. `execute` is only polled when the call may run.
pub(crate) async fn run_journaled<F>(
    journal: Option<&mut JobJournal>,
    action: &HubBotAction,
    redactor: &SecretRedactor,
    execute: F,
) -> (ActionExecutionResult, bool)
where
    F: Future<Output = ActionExecutionResult>,
{
    let Some(journal) = journal.filter(|_| !crate::engine::is_read_only_action(action)) else {
        return (execute.await, false);
    };
    let tool = action.tool_name();
    let refuse = |message: String, reason: &str| ActionExecutionResult {
        ok: false,
        message,
        data: json!({"ok": false, "error": reason}),
    };
    let args = match serde_json::to_value(action) {
        Ok(args) => args,
        Err(error) => {
            let message = format!("도구 기록 실패로 실행하지 않았습니다: {error}");
            return (refuse(message, "journal_unavailable"), true);
        }
    };
    match journal.begin_side_effect_call(tool, &args) {
        Err(error) => {
            // Fail closed: an unrecorded side effect could be repeated.
            tracing::warn!(error = %error, tool, "tool journal unavailable; call not executed");
            let message = format!("도구 기록 실패로 실행하지 않았습니다: {error}");
            (refuse(message, "journal_unavailable"), true)
        }
        Ok(JournalDecision::UnknownInFlight { .. }) => {
            let message = format!(
                "unknown_in_flight: 앞서 시작한 {tool} 또는 같은 계열 발송 호출의 결과를 알 수 없습니다. 다시 실행하지 말고, 대표님께 실제 처리 여부를 확인해 달라고 요청하세요."
            );
            (refuse(message, "unknown_in_flight"), true)
        }
        Ok(JournalDecision::Replay { result_json, .. }) => {
            let mut result = result_json
                .and_then(|raw| serde_json::from_str::<ActionExecutionResult>(&raw).ok())
                .unwrap_or_else(|| ActionExecutionResult {
                    ok: true,
                    message: format!("{tool} 실행 완료"),
                    data: Value::Null,
                });
            result.message = format!(
                "재시작 전에 이미 성공한 호출이라 다시 실행하지 않았습니다. 이전 결과: {}",
                result.message
            );
            (result, true)
        }
        Ok(JournalDecision::Execute { seq }) => {
            let result = execute.await;
            let stored = serde_json::to_string(&result)
                .map(|raw| redactor.redact(&raw))
                .unwrap_or_default();
            if !result.ok && !is_retryable_failure(tool, &result) {
                // Partial or ambiguous delivery: the row stays `started`.
                tracing::warn!(tool, "send outcome unknown; call will not be retried");
            } else if let Err(error) =
                journal.finish_side_effect_call(tool, &args, seq, result.ok, &stored)
            {
                // The row stays `started`, so a re-run will not repeat it.
                tracing::warn!(error = %error, tool, "failed to finish tool journal row");
            }
            (result, false)
        }
    }
}
