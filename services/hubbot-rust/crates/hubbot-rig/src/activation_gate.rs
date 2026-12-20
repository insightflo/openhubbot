//! Unanswered-input ledger for foreground human turns (activation sources).
//!
//! Every foreground human prompt opens one `hubbot_activation_sources` row so
//! a turn that silently drops the request is observable and recoverable: the
//! turn-exit gate in [`crate::engine`] requires either a real reply or an
//! explicit handoff before the entry is closed. The ledger is strictly
//! bounded (24h stale prune, max 64 open entries) and the retry budget is a
//! single LLM-native self-correction nudge, never a canned user-facing reply.
//!
//! This module also hosts the pure [`RunawayTracker`]: it watches consecutive
//! tool rounds inside one turn and stops identical-result loops or repeated
//! unsettled empty rounds early instead of burning the full round budget.

use crate::llm::{LlmToolCall, LlmToolResult};
use rusqlite::{Connection, params};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::time::{SystemTime, UNIX_EPOCH};

/// Rows older than this are pruned from the ledger (24h cap).
pub const ACTIVATION_SOURCE_MAX_AGE_MS: i64 = 24 * 60 * 60 * 1000;
/// At most this many `open` entries are kept; older overflow is closed as
/// `declined` so the ledger can never grow unbounded.
pub const ACTIVATION_SOURCE_MAX_OPEN_ENTRIES: usize = 64;
/// Prompt previews are clipped to this many characters.
pub const ACTIVATION_SOURCE_PROMPT_PREVIEW_MAX_CHARS: usize = 240;

/// Row state: freshly opened unanswered input.
pub const ACTIVATION_STATE_OPEN: &str = "open";
/// Row state: the turn answered, handed off, or the system declined tracking.
pub const ACTIVATION_STATE_CLOSED: &str = "closed";

/// Close reason: the turn produced a real reply to the human prompt.
pub const ACTIVATION_CLOSE_ANSWERED: &str = "answered";
/// Close reason: the turn delegated the work (task, outreach, staged batch).
pub const ACTIVATION_CLOSE_HANDED_OFF: &str = "handed_off";
/// Close reason: the ledger cap displaced the entry; nothing was answered.
pub const ACTIVATION_CLOSE_DECLINED: &str = "declined";

const ACTIVATION_SOURCES_TABLE_SQL: &str = "CREATE TABLE IF NOT EXISTS hubbot_activation_sources (
    source_id TEXT PRIMARY KEY,
    room_id TEXT NOT NULL,
    message_id INTEGER,
    sender_id TEXT NOT NULL,
    prompt_preview TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'open',
    closed_reason TEXT,
    created_at_ms INTEGER NOT NULL,
    closed_at_ms INTEGER
)";

const ACTIVATION_SOURCES_INDEX_SQL: &str =
    "CREATE INDEX IF NOT EXISTS idx_hubbot_activation_sources_room_state
    ON hubbot_activation_sources(room_id, state)";

/// One unanswered-input ledger row.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ActivationSource {
    pub source_id: String,
    pub room_id: String,
    pub message_id: Option<i64>,
    pub sender_id: String,
    pub prompt_preview: String,
    pub state: String,
    pub closed_reason: Option<String>,
    pub created_at_ms: i64,
    pub closed_at_ms: Option<i64>,
}

/// Bounded input describing a foreground human prompt to ledger.
#[derive(Clone, Debug)]
pub struct ActivationSourceInput {
    pub room_id: String,
    pub message_id: Option<i64>,
    pub sender_id: String,
    pub prompt: String,
    pub now_ms: i64,
}

/// Decision returned by [`RunawayTracker`] after each observed round.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum RunawayVerdict {
    /// Keep the agent loop running.
    Continue,
    /// Terminate the loop cleanly; `reason` is for logs and trace spans only.
    Stop { reason: String },
}

/// Pure guard tracking consecutive unsettled/identical tool rounds in one
/// agent loop. Stops after [`RunawayTracker::IDENTICAL_TOOL_RESULT_STOP_THRESHOLD`]
/// identical tool-result rounds or
/// [`RunawayTracker::UNSETTLED_EMPTY_STOP_THRESHOLD`] consecutive unsettled
/// empty rounds.
#[derive(Debug, Default)]
pub struct RunawayTracker {
    last_tool_fingerprint: Option<String>,
    identical_tool_round_streak: usize,
    unsettled_empty_streak: usize,
}

impl RunawayTracker {
    /// Identical tool-result rounds tolerated before the loop is stopped.
    pub const IDENTICAL_TOOL_RESULT_STOP_THRESHOLD: usize = 5;
    /// Consecutive unsettled empty rounds tolerated before the loop stops.
    pub const UNSETTLED_EMPTY_STOP_THRESHOLD: usize = 2;

    pub fn new() -> Self {
        Self::default()
    }

    pub fn record_tool_round(&mut self, fingerprint: &str) -> RunawayVerdict {
        self.unsettled_empty_streak = 0;
        if self.last_tool_fingerprint.as_deref() == Some(fingerprint) {
            self.identical_tool_round_streak = self.identical_tool_round_streak.saturating_add(1);
        } else {
            self.last_tool_fingerprint = Some(fingerprint.to_owned());
            self.identical_tool_round_streak = 1;
        }
        if self.identical_tool_round_streak >= Self::IDENTICAL_TOOL_RESULT_STOP_THRESHOLD {
            return RunawayVerdict::Stop {
                reason: format!(
                    "identical tool results repeated {} consecutive rounds",
                    Self::IDENTICAL_TOOL_RESULT_STOP_THRESHOLD
                ),
            };
        }
        RunawayVerdict::Continue
    }

    /// Record one round that called no tools and produced no reply text.
    pub fn record_unsettled_empty_round(&mut self) -> RunawayVerdict {
        self.unsettled_empty_streak = self.unsettled_empty_streak.saturating_add(1);
        if self.unsettled_empty_streak >= Self::UNSETTLED_EMPTY_STOP_THRESHOLD {
            return RunawayVerdict::Stop {
                reason: format!(
                    "{} consecutive unsettled empty rounds",
                    Self::UNSETTLED_EMPTY_STOP_THRESHOLD
                ),
            };
        }
        RunawayVerdict::Continue
    }

    /// Record a round that made real progress (tools returned new outcomes
    /// or the model settled a reply), resetting every streak.
    pub fn record_settled_round(&mut self) {
        self.last_tool_fingerprint = None;
        self.identical_tool_round_streak = 0;
        self.unsettled_empty_streak = 0;
    }
}

/// Stable digest over one round's tool activity: what was called (tool names
/// and canonicalized arguments) and what came back (tool names and result
/// contents). Call ids are deliberately excluded: two rounds that repeat the
/// exact same calls and receive the same outcomes are exactly the loop the
/// runaway guard exists to stop, while a round that probes different filters
/// is a new round even when the underlying records have not changed yet.
pub fn tool_round_fingerprint(calls: &[LlmToolCall], results: &[LlmToolResult]) -> String {
    let mut hasher = Sha256::new();
    for call in calls {
        hasher.update(b"c");
        hasher.update(call.name.as_bytes());
        hasher.update([0x1f]);
        hasher.update(canonical_json(&call.arguments));
        hasher.update([0x1e]);
    }
    for result in results {
        hasher.update(b"r");
        hasher.update(result.tool_name.as_bytes());
        hasher.update([0x1f]);
        hasher.update(result.content.as_bytes());
        hasher.update([0x1e]);
    }
    format!("{:x}", hasher.finalize())
}

/// Canonical byte encoding of one JSON value: `serde_json`'s default map is
/// a sorted `BTreeMap`, so identical objects serialize to identical bytes.
fn canonical_json(value: &Value) -> Vec<u8> {
    value.to_string().into_bytes()
}

/// Current wall-clock milliseconds since the Unix epoch (0 if the clock is
/// before the epoch).
pub fn now_ms() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|duration| duration.as_millis() as i64)
        .unwrap_or(0)
}

/// Deterministic ledger key for one foreground human prompt: the same room,
/// sender, broker message id, and prompt text dedupe to one row.
pub fn activation_source_id(
    room_id: &str,
    message_id: Option<i64>,
    sender_id: &str,
    prompt: &str,
) -> String {
    let mut hasher = Sha256::new();
    hasher.update(room_id.trim().as_bytes());
    hasher.update([0x1f]);
    hasher.update(sender_id.trim().as_bytes());
    hasher.update([0x1f]);
    match message_id {
        Some(id) => hasher.update(id.to_le_bytes()),
        None => hasher.update([0x00, 0xff]),
    }
    hasher.update([0x1f]);
    hasher.update(prompt.as_bytes());
    let digest = hasher.finalize();
    format!("act:{}", hex_prefix(&digest, 16))
}

fn hex_prefix(digest: &[u8], len: usize) -> String {
    digest
        .iter()
        .take(len.div_ceil(2))
        .map(|byte| format!("{byte:02x}"))
        .collect::<String>()[..len]
        .to_owned()
}

/// Clip a prompt to the bounded preview length (character-safe).
pub fn clip_prompt_preview(prompt: &str) -> String {
    prompt
        .chars()
        .take(ACTIVATION_SOURCE_PROMPT_PREVIEW_MAX_CHARS)
        .collect()
}

/// Create the ledger table and its lookup index. Idempotent: calling it on
/// an already-initialized connection is a no-op.
pub fn ensure_activation_sources_table(conn: &Connection) -> rusqlite::Result<()> {
    conn.execute_batch(&format!(
        "{};{}",
        ACTIVATION_SOURCES_TABLE_SQL, ACTIVATION_SOURCES_INDEX_SQL
    ))
}

/// Open one activation-source row. Returns `Ok(false)` when an identical
/// source id already exists (idempotent re-intake). Enforces the open-entry
/// cap by closing the oldest overflow as `declined`.
pub fn open_activation_source(
    conn: &Connection,
    input: &ActivationSourceInput,
) -> Result<bool, rusqlite::Error> {
    let room_id = input.room_id.trim();
    let sender_id = input.sender_id.trim();
    if room_id.is_empty() || sender_id.is_empty() {
        return Err(rusqlite::Error::InvalidParameterName(
            "activation source requires non-empty room_id and sender_id".to_owned(),
        ));
    }
    let inserted = conn.execute(
        "INSERT OR IGNORE INTO hubbot_activation_sources
         (source_id, room_id, message_id, sender_id, prompt_preview, state, created_at_ms)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
        params![
            activation_source_id(room_id, input.message_id, sender_id, &input.prompt),
            room_id,
            input.message_id,
            sender_id,
            clip_prompt_preview(&input.prompt),
            ACTIVATION_STATE_OPEN,
            input.now_ms,
        ],
    )?;
    if inserted > 0 {
        enforce_open_entry_cap(conn, input.now_ms)?;
    }
    Ok(inserted > 0)
}

/// Close every open ledger row for `room_id` with `reason`
/// (`answered` | `handed_off` | `declined`). Returns the number of rows
/// closed.
pub fn close_activation_sources_for_room(
    conn: &Connection,
    room_id: &str,
    reason: &str,
) -> Result<usize, rusqlite::Error> {
    validate_close_reason(reason)?;
    let room_id = room_id.trim();
    if room_id.is_empty() {
        return Ok(0);
    }
    conn.execute(
        "UPDATE hubbot_activation_sources
         SET state = ?1, closed_reason = ?2, closed_at_ms = ?3
         WHERE room_id = ?4 AND state = ?5",
        params![
            ACTIVATION_STATE_CLOSED,
            reason,
            now_ms(),
            room_id,
            ACTIVATION_STATE_OPEN,
        ],
    )
}

/// List every currently open ledger row, oldest first, optionally scoped to
/// one room. Bounded to the open-entry cap.
pub fn list_open_activation_sources(
    conn: &Connection,
    room_id: Option<&str>,
) -> Result<Vec<ActivationSource>, rusqlite::Error> {
    let mut statement = conn.prepare(
        "SELECT source_id, room_id, message_id, sender_id, prompt_preview,
                state, closed_reason, created_at_ms, closed_at_ms
         FROM hubbot_activation_sources
         WHERE state = ?1 AND (?2 IS NULL OR room_id = ?2)
         ORDER BY created_at_ms ASC, rowid ASC
         LIMIT ?3",
    )?;
    let rows = statement.query_map(
        params![
            ACTIVATION_STATE_OPEN,
            room_id.map(str::trim).filter(|room| !room.is_empty()),
            ACTIVATION_SOURCE_MAX_OPEN_ENTRIES as i64,
        ],
        activation_source_from_row,
    )?;
    rows.collect()
}

/// List every ledger row for one room (any state), oldest first. Test and
/// observability helper; production gates use [`list_open_activation_sources`].
pub fn list_activation_sources_for_room(
    conn: &Connection,
    room_id: &str,
) -> Result<Vec<ActivationSource>, rusqlite::Error> {
    let mut statement = conn.prepare(
        "SELECT source_id, room_id, message_id, sender_id, prompt_preview,
                state, closed_reason, created_at_ms, closed_at_ms
         FROM hubbot_activation_sources
         WHERE room_id = ?1
         ORDER BY created_at_ms ASC, rowid ASC",
    )?;
    let rows = statement.query_map(params![room_id.trim()], activation_source_from_row)?;
    rows.collect()
}

/// Count currently open ledger rows.
pub fn count_open_activation_sources(conn: &Connection) -> Result<usize, rusqlite::Error> {
    conn.query_row(
        "SELECT COUNT(*) FROM hubbot_activation_sources WHERE state = ?1",
        params![ACTIVATION_STATE_OPEN],
        |row| row.get::<_, i64>(0),
    )
    .map(|count| usize::try_from(count).unwrap_or(0))
}

/// Delete ledger rows created more than `max_age_ms` ago (any state).
/// Returns the number of rows removed.
pub fn prune_stale_activation_sources(
    conn: &Connection,
    max_age_ms: i64,
) -> Result<usize, rusqlite::Error> {
    let cutoff = now_ms().saturating_sub(max_age_ms.max(0));
    conn.execute(
        "DELETE FROM hubbot_activation_sources WHERE created_at_ms < ?1",
        params![cutoff],
    )
}

fn activation_source_from_row(row: &rusqlite::Row<'_>) -> rusqlite::Result<ActivationSource> {
    Ok(ActivationSource {
        source_id: row.get(0)?,
        room_id: row.get(1)?,
        message_id: row.get(2)?,
        sender_id: row.get(3)?,
        prompt_preview: row.get(4)?,
        state: row.get(5)?,
        closed_reason: row.get(6)?,
        created_at_ms: row.get(7)?,
        closed_at_ms: row.get(8)?,
    })
}

fn validate_close_reason(reason: &str) -> Result<(), rusqlite::Error> {
    if matches!(
        reason,
        ACTIVATION_CLOSE_ANSWERED | ACTIVATION_CLOSE_HANDED_OFF | ACTIVATION_CLOSE_DECLINED
    ) {
        Ok(())
    } else {
        Err(rusqlite::Error::InvalidParameterName(format!(
            "unknown activation close reason: {reason}"
        )))
    }
}

/// Keep at most [`ACTIVATION_SOURCE_MAX_OPEN_ENTRIES`] rows open after a
/// fresh insert: any older overflow is closed as `declined` (deterministically
/// oldest first) so the ledger stays a bounded window over recent unanswered
/// input.
fn enforce_open_entry_cap(conn: &Connection, now: i64) -> Result<(), rusqlite::Error> {
    let open = count_open_activation_sources(conn)?;
    let cap = ACTIVATION_SOURCE_MAX_OPEN_ENTRIES;
    let overflow = open.checked_sub(cap).filter(|overflow| *overflow > 0);
    let Some(overflow) = overflow else {
        return Ok(());
    };
    conn.execute(
        "UPDATE hubbot_activation_sources
         SET state = ?1, closed_reason = ?2, closed_at_ms = ?3
         WHERE state = ?4
           AND source_id IN (
               SELECT source_id FROM hubbot_activation_sources
               WHERE state = ?4
               ORDER BY created_at_ms ASC, rowid ASC
               LIMIT ?5
           )",
        params![
            ACTIVATION_STATE_CLOSED,
            ACTIVATION_CLOSE_DECLINED,
            now,
            ACTIVATION_STATE_OPEN,
            overflow as i64,
        ],
    )?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::llm::LlmToolResult;
    use serde_json::json;

    fn memory_conn() -> Connection {
        let conn = Connection::open_in_memory().expect("open in-memory sqlite");
        ensure_activation_sources_table(&conn).expect("ensure schema");
        conn
    }

    fn input(
        room: &str,
        message_id: Option<i64>,
        sender: &str,
        prompt: &str,
        now: i64,
    ) -> ActivationSourceInput {
        ActivationSourceInput {
            room_id: room.to_owned(),
            message_id,
            sender_id: sender.to_owned(),
            prompt: prompt.to_owned(),
            now_ms: now,
        }
    }

    fn fingerprint_for_calls(calls: &[(&str, Value)]) -> String {
        let calls = calls
            .iter()
            .map(|(name, arguments)| LlmToolCall {
                id: "call_x".to_owned(),
                name: (*name).to_owned(),
                arguments: arguments.clone(),
            })
            .collect::<Vec<_>>();
        let results = calls
            .iter()
            .map(|call| LlmToolResult {
                call_id: call.id.clone(),
                tool_name: call.name.clone(),
                content: "[]".to_owned(),
                is_error: false,
            })
            .collect::<Vec<_>>();
        tool_round_fingerprint(&calls, &results)
    }

    fn fingerprint_for(tool: &str, content: &str) -> String {
        let calls = [LlmToolCall {
            id: "call_x".to_owned(),
            name: tool.to_owned(),
            arguments: Value::Null,
        }];
        let results = [LlmToolResult {
            call_id: "call_x".to_owned(),
            tool_name: tool.to_owned(),
            content: content.to_owned(),
            is_error: false,
        }];
        tool_round_fingerprint(&calls, &results)
    }

    #[test]
    fn ensure_table_is_idempotent() {
        let conn = Connection::open_in_memory().expect("open in-memory sqlite");
        ensure_activation_sources_table(&conn).expect("first ensure");
        ensure_activation_sources_table(&conn).expect("second ensure");
        let opened =
            open_activation_source(&conn, &input("room:a", Some(1), "human", "안녕", 1_000))
                .expect("open after repeated ensure");
        assert!(opened);
    }

    #[test]
    fn open_and_list_roundtrip_preserves_fields() {
        let conn = memory_conn();
        let opened = open_activation_source(
            &conn,
            &input("room:a", Some(42), "human", "이번 주 실적 정리해줘", 5_000),
        )
        .expect("open");
        assert!(opened);
        let rows = list_activation_sources_for_room(&conn, "room:a").expect("list");
        assert_eq!(rows.len(), 1);
        let row = &rows[0];
        assert_eq!(row.room_id, "room:a");
        assert_eq!(row.message_id, Some(42));
        assert_eq!(row.sender_id, "human");
        assert_eq!(row.prompt_preview, "이번 주 실적 정리해줘");
        assert_eq!(row.state, ACTIVATION_STATE_OPEN);
        assert_eq!(row.closed_reason, None);
        assert_eq!(row.created_at_ms, 5_000);
        assert_eq!(row.closed_at_ms, None);
    }

    #[test]
    fn prompt_preview_is_clipped() {
        let long = "가".repeat(600);
        let preview = clip_prompt_preview(&long);
        assert_eq!(
            preview.chars().count(),
            ACTIVATION_SOURCE_PROMPT_PREVIEW_MAX_CHARS
        );
        assert!(preview.chars().all(|ch| ch == '가'));
    }

    #[test]
    fn open_is_idempotent_for_duplicate_source_id() {
        let conn = memory_conn();
        let first = open_activation_source(
            &conn,
            &input("room:a", Some(7), "human", "같은 요청", 1_000),
        )
        .expect("first open");
        let second = open_activation_source(
            &conn,
            &input("room:a", Some(7), "human", "같은 요청", 2_000),
        )
        .expect("duplicate open");
        assert!(first);
        assert!(!second, "duplicate intake must not open a second row");
        let rows = list_activation_sources_for_room(&conn, "room:a").expect("list");
        assert_eq!(rows.len(), 1);
        assert_eq!(rows[0].created_at_ms, 1_000);
    }

    #[test]
    fn source_id_is_deterministic_and_separates_distinct_turns() {
        let base = activation_source_id("room:a", Some(7), "human", "요청");
        assert_eq!(
            base,
            activation_source_id("room:a", Some(7), "human", "요청")
        );
        assert_ne!(
            base,
            activation_source_id("room:a", Some(8), "human", "요청")
        );
        assert_ne!(
            base,
            activation_source_id("room:b", Some(7), "human", "요청")
        );
        assert_ne!(
            base,
            activation_source_id("room:a", Some(7), "human", "다른 요청")
        );
        assert_ne!(
            base,
            activation_source_id("room:a", None, "human", "요청"),
            "missing message id must not collide with a known one"
        );
    }

    #[test]
    fn open_rejects_blank_room_or_sender() {
        let conn = memory_conn();
        assert!(
            open_activation_source(&conn, &input("  ", Some(1), "human", "프롬프트", 1_000))
                .is_err()
        );
        assert!(
            open_activation_source(&conn, &input("room:a", Some(1), "  ", "프롬프트", 1_000))
                .is_err()
        );
    }

    #[test]
    fn close_marks_reason_and_timestamp_and_is_not_repeated() {
        let conn = memory_conn();
        open_activation_source(&conn, &input("room:a", Some(1), "human", "질문", 1_000))
            .expect("open");
        open_activation_source(&conn, &input("room:a", Some(2), "human", "질문2", 2_000))
            .expect("open");
        let closed = close_activation_sources_for_room(&conn, "room:a", ACTIVATION_CLOSE_ANSWERED)
            .expect("close");
        assert_eq!(closed, 2);
        for row in list_activation_sources_for_room(&conn, "room:a").expect("list") {
            assert_eq!(row.state, ACTIVATION_STATE_CLOSED);
            assert_eq!(
                row.closed_reason.as_deref(),
                Some(ACTIVATION_CLOSE_ANSWERED)
            );
            assert!(row.closed_at_ms.is_some_and(|at| at >= row.created_at_ms));
        }
        let again = close_activation_sources_for_room(&conn, "room:a", ACTIVATION_CLOSE_ANSWERED)
            .expect("second close");
        assert_eq!(again, 0, "already-closed rows must not be re-closed");
        assert_eq!(count_open_activation_sources(&conn).expect("count"), 0);
    }

    #[test]
    fn close_rejects_unknown_reason() {
        let conn = memory_conn();
        assert!(
            close_activation_sources_for_room(&conn, "room:a", "mysterious").is_err(),
            "only answered/handed_off/declined are valid close reasons"
        );
    }

    #[test]
    fn close_only_touches_requested_room() {
        let conn = memory_conn();
        open_activation_source(&conn, &input("room:a", Some(1), "human", "a", 1_000))
            .expect("open a");
        open_activation_source(&conn, &input("room:b", Some(2), "human", "b", 2_000))
            .expect("open b");
        let closed =
            close_activation_sources_for_room(&conn, "room:a", ACTIVATION_CLOSE_HANDED_OFF)
                .expect("close a");
        assert_eq!(closed, 1);
        assert_eq!(count_open_activation_sources(&conn).expect("count"), 1);
        let open_b = list_open_activation_sources(&conn, Some("room:b")).expect("list b");
        assert_eq!(open_b.len(), 1);
    }

    #[test]
    fn list_open_scopes_by_room_and_state() {
        let conn = memory_conn();
        open_activation_source(&conn, &input("room:a", Some(1), "human", "a", 1_000))
            .expect("open a");
        open_activation_source(&conn, &input("room:b", Some(2), "human", "b", 2_000))
            .expect("open b");
        close_activation_sources_for_room(&conn, "room:b", ACTIVATION_CLOSE_ANSWERED)
            .expect("close b");
        let open_a = list_open_activation_sources(&conn, Some("room:a")).expect("list a");
        assert_eq!(open_a.len(), 1);
        let open_all = list_open_activation_sources(&conn, None).expect("list all");
        assert_eq!(open_all.len(), 1, "closed rows are never listed as open");
        assert_eq!(open_all[0].room_id, "room:a");
    }

    #[test]
    fn prune_stale_deletes_only_rows_older_than_cap() {
        let conn = memory_conn();
        let now = now_ms();
        open_activation_source(
            &conn,
            &input(
                "room:a",
                Some(1),
                "human",
                "하루 전",
                now - ACTIVATION_SOURCE_MAX_AGE_MS - 1,
            ),
        )
        .expect("open stale");
        open_activation_source(
            &conn,
            &input("room:a", Some(2), "human", "방금", now - 1_000),
        )
        .expect("open fresh");
        let pruned =
            prune_stale_activation_sources(&conn, ACTIVATION_SOURCE_MAX_AGE_MS).expect("prune");
        assert_eq!(pruned, 1);
        let rows = list_activation_sources_for_room(&conn, "room:a").expect("list");
        assert_eq!(rows.len(), 1);
        assert_eq!(rows[0].prompt_preview, "방금");
    }

    #[test]
    fn cap_bounds_open_entries_to_sixty_four() {
        let conn = memory_conn();
        for index in 0..70_i64 {
            let opened = open_activation_source(
                &conn,
                &input(
                    "room:a",
                    Some(index),
                    "human",
                    &format!("프롬프트 {index}"),
                    1_000 + index,
                ),
            )
            .expect("open");
            assert!(opened, "insert {index} must open a fresh row");
        }
        let open = count_open_activation_sources(&conn).expect("count");
        assert_eq!(
            open, ACTIVATION_SOURCE_MAX_OPEN_ENTRIES,
            "cap must keep at most 64 open entries"
        );
        let rows = list_activation_sources_for_room(&conn, "room:a").expect("list");
        let declined: Vec<_> = rows
            .iter()
            .filter(|row| row.closed_reason.as_deref() == Some(ACTIVATION_CLOSE_DECLINED))
            .collect();
        assert_eq!(declined.len(), 6, "oldest overflow rows close as declined");
        for row in &declined {
            assert_eq!(row.state, ACTIVATION_STATE_CLOSED);
            assert!(row.closed_at_ms.is_some());
        }
        let survivors: Vec<_> = rows
            .iter()
            .filter(|row| row.state == ACTIVATION_STATE_OPEN)
            .map(|row| row.message_id)
            .collect();
        assert_eq!(
            survivors,
            (6..70).map(Some).collect::<Vec<_>>(),
            "newest 64 survive"
        );
    }

    #[test]
    fn runaway_stops_after_five_identical_tool_rounds() {
        let mut tracker = RunawayTracker::new();
        for round in 0..4 {
            assert_eq!(
                tracker.record_tool_round(&fingerprint_for("list_tasks", "[]")),
                RunawayVerdict::Continue,
                "round {round} must continue"
            );
        }
        assert_eq!(
            tracker.record_tool_round(&fingerprint_for("list_tasks", "[]")),
            RunawayVerdict::Stop {
                reason: "identical tool results repeated 5 consecutive rounds".to_owned()
            },
            "the 5th identical round must stop the loop"
        );
    }

    #[test]
    fn runaway_resets_when_tool_results_change() {
        let mut tracker = RunawayTracker::new();
        for _ in 0..4 {
            tracker.record_tool_round(&fingerprint_for("list_tasks", "[]"));
        }
        assert_eq!(
            tracker.record_tool_round(&fingerprint_for("list_tasks", "[{\"id\":1}]")),
            RunawayVerdict::Continue,
            "a changed outcome must reset the identical streak"
        );
        for _ in 0..4 {
            tracker.record_tool_round(&fingerprint_for("list_tasks", "[{\"id\":1}]"));
        }
        assert_eq!(
            tracker.record_tool_round(&fingerprint_for("list_tasks", "[{\"id\":1}]")),
            RunawayVerdict::Stop {
                reason: "identical tool results repeated 5 consecutive rounds".to_owned()
            }
        );
    }

    #[test]
    fn runaway_fingerprint_ignores_call_ids_but_binds_calls_and_outcomes() {
        let round = |call_id: &str| {
            tool_round_fingerprint(
                &[LlmToolCall {
                    id: call_id.to_owned(),
                    name: "list_tasks".to_owned(),
                    arguments: json!({"status": "queued"}),
                }],
                &[LlmToolResult {
                    call_id: call_id.to_owned(),
                    tool_name: "list_tasks".to_owned(),
                    content: "[]".to_owned(),
                    is_error: false,
                }],
            )
        };
        assert_eq!(
            round("call_1"),
            round("call_totally_different"),
            "round ids must not affect the fingerprint"
        );
        let different_arguments = tool_round_fingerprint(
            &[LlmToolCall {
                id: "call_1".to_owned(),
                name: "list_tasks".to_owned(),
                arguments: json!({"status": "done"}),
            }],
            &[LlmToolResult {
                call_id: "call_1".to_owned(),
                tool_name: "list_tasks".to_owned(),
                content: "[]".to_owned(),
                is_error: false,
            }],
        );
        assert_ne!(
            round("call_1"),
            different_arguments,
            "different filters are a new round even with unchanged records"
        );
        let different_tool = tool_round_fingerprint(
            &[LlmToolCall {
                id: "call_1".to_owned(),
                name: "list_schedules".to_owned(),
                arguments: json!({"status": "queued"}),
            }],
            &[LlmToolResult {
                call_id: "call_1".to_owned(),
                tool_name: "list_schedules".to_owned(),
                content: "[]".to_owned(),
                is_error: false,
            }],
        );
        assert_ne!(
            round("call_1"),
            different_tool,
            "different tools must not share a fingerprint"
        );
        let more_calls = tool_round_fingerprint(
            &[
                LlmToolCall {
                    id: "call_1".to_owned(),
                    name: "list_tasks".to_owned(),
                    arguments: json!({"status": "queued"}),
                },
                LlmToolCall {
                    id: "call_2".to_owned(),
                    name: "list_schedules".to_owned(),
                    arguments: Value::Null,
                },
            ],
            &[
                LlmToolResult {
                    call_id: "call_1".to_owned(),
                    tool_name: "list_tasks".to_owned(),
                    content: "[]".to_owned(),
                    is_error: false,
                },
                LlmToolResult {
                    call_id: "call_2".to_owned(),
                    tool_name: "list_schedules".to_owned(),
                    content: "[]".to_owned(),
                    is_error: false,
                },
            ],
        );
        assert_ne!(
            round("call_1"),
            more_calls,
            "more tool calls must change the fingerprint"
        );
        let changed_outcome = tool_round_fingerprint(
            &[LlmToolCall {
                id: "call_1".to_owned(),
                name: "list_tasks".to_owned(),
                arguments: json!({"status": "queued"}),
            }],
            &[LlmToolResult {
                call_id: "call_1".to_owned(),
                tool_name: "list_tasks".to_owned(),
                content: "[{\"id\":1}]".to_owned(),
                is_error: false,
            }],
        );
        assert_ne!(
            round("call_1"),
            changed_outcome,
            "a changed outcome must produce a new fingerprint"
        );
        assert_eq!(
            fingerprint_for_calls(&[("list_tasks", json!({"limit": 3}))]),
            fingerprint_for_calls(&[("list_tasks", json!({"limit": 3}))]),
            "identical calls and outcomes must hash identically"
        );
    }

    #[test]
    fn runaway_stops_after_two_consecutive_unsettled_empty_rounds() {
        let mut tracker = RunawayTracker::new();
        assert_eq!(
            tracker.record_unsettled_empty_round(),
            RunawayVerdict::Continue,
            "the first unsettled empty round may still retry"
        );
        assert_eq!(
            tracker.record_unsettled_empty_round(),
            RunawayVerdict::Stop {
                reason: "2 consecutive unsettled empty rounds".to_owned()
            },
            "the second consecutive unsettled empty round must stop the loop"
        );
    }

    #[test]
    fn runaway_unsettled_streak_requires_consecutive_rounds() {
        let mut tracker = RunawayTracker::new();
        tracker.record_unsettled_empty_round();
        tracker.record_tool_round(&fingerprint_for("list_tasks", "[]"));
        assert_eq!(
            tracker.record_unsettled_empty_round(),
            RunawayVerdict::Continue,
            "an interleaved tool round breaks the consecutive unsettled streak"
        );
    }

    #[test]
    fn runaway_settled_round_resets_every_streak() {
        let mut tracker = RunawayTracker::new();
        tracker.record_unsettled_empty_round();
        for _ in 0..4 {
            tracker.record_tool_round(&fingerprint_for("list_tasks", "[]"));
        }
        tracker.record_settled_round();
        assert_eq!(
            tracker.record_unsettled_empty_round(),
            RunawayVerdict::Continue,
            "settled progress must reset the unsettled streak"
        );
        for _ in 0..4 {
            tracker.record_tool_round(&fingerprint_for("list_tasks", "[]"));
        }
        assert_eq!(
            tracker.record_tool_round(&fingerprint_for("list_tasks", "[]")),
            RunawayVerdict::Stop {
                reason: "identical tool results repeated 5 consecutive rounds".to_owned()
            },
            "settled progress must reset the identical streak too"
        );
    }
}
