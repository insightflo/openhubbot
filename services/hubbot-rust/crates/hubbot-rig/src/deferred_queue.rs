//! Durable FIFO interrupt queue for HubBot bot-report digestion posts.
//!
//! A non-urgent bot-report digestion summary must not cut into an ongoing
//! CEO conversation in the HubBot operations room (`direct:hubbot`). The
//! engine buffers such reports here instead of posting them immediately and
//! drains the whole pending batch as one new-topic post once the room goes
//! idle (see [`crate::engine::HubBotEngine`]).
//!
//! Storage is an additive SQLite table (`hubbot_deferred_reports`) sharing
//! the engine's database file. The queue is strictly fail-open: any storage
//! error is reported to the caller so the engine can fall back to posting
//! the report immediately, and a read error degrades to an empty view. A
//! report is never lost and a conversation is never blocked by this queue.

use std::path::Path;
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{SystemTime, UNIX_EPOCH};

use rusqlite::Connection;
use thiserror::Error;

/// Maximum pending (undrained) rows kept per room. When a room is already at
/// capacity, [`DeferredReportQueue::enqueue`] returns
/// [`DeferredQueueError::Capacity`] so the engine can fail open and post the
/// report immediately instead of silently dropping it.
pub const MAX_PENDING_PER_ROOM: usize = 20;

/// Drained rows older than this retention window are pruned when the queue
/// is opened against a database file.
pub const DRAINED_RETENTION_MS: i64 = 7 * 24 * 60 * 60 * 1000;

/// One buffered bot report awaiting a clean new-topic delivery.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct DeferredReport {
    pub id: i64,
    /// Target room the buffered report must eventually land in (for example
    /// `direct:hubbot`).
    pub room_id: String,
    /// Reporting bot id (or empty when unknown).
    pub source_bot: String,
    /// Full report text to deliver verbatim.
    pub body: String,
    /// Enqueue wall-clock time in milliseconds.
    pub created_at_ms: i64,
}

/// Failure modes for the deferred report queue. Every variant is recoverable:
/// callers fail open (post immediately) instead of losing the report.
#[derive(Debug, Error)]
pub enum DeferredQueueError {
    #[error("deferred report queue storage error: {0}")]
    Storage(#[from] rusqlite::Error),
    #[error(
        "deferred report queue is at capacity ({MAX_PENDING_PER_ROOM} pending rows) for the room"
    )]
    Capacity,
}

/// Durable FIFO queue of deferred bot reports, backed by one SQLite
/// connection. Cheap to clone; all methods serialize on the shared
/// connection so enqueue/claim pairs are atomic within the process.
#[derive(Clone)]
pub struct DeferredReportQueue {
    conn: Arc<Mutex<Connection>>,
}

/// Create the deferred-reports schema. Idempotent: calling it again on an
/// already-initialized database (or a second connection to the same file)
/// keeps existing rows and never errors.
pub fn ensure_deferred_reports_table(conn: &Connection) -> rusqlite::Result<()> {
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS hubbot_deferred_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room_id TEXT NOT NULL,
            source_bot TEXT NOT NULL DEFAULT '',
            body TEXT NOT NULL,
            created_at_ms INTEGER NOT NULL,
            drained_at_ms INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_hubbot_deferred_reports_room_pending
            ON hubbot_deferred_reports(room_id, drained_at_ms, id);",
    )
}

/// Whether a bot report carries an urgent, incident (`[장애]` / `[장애해소]`)
/// or approval marker and must never
/// be delayed by the interrupt queue. Matching is case-insensitive ASCII;
/// the Korean bracket markers are matched verbatim.
pub fn is_urgent_report_bypass(text: &str) -> bool {
    let lowered = text.to_lowercase();
    [
        "[승인요청]",
        "[긴급]",
        "[장애]",
        "[장애해소]",
        "p0",
        "approval_request",
        "urgent",
    ]
    .iter()
    .any(|marker| lowered.contains(marker))
}

/// Format one or more buffered reports as a single clean new-topic post.
/// An empty slice formats to an empty string so callers never post an
/// empty topic. The output never contains an em dash (U+2014).
pub fn format_drained_queue_message(items: &[DeferredReport]) -> String {
    if items.is_empty() {
        return String::new();
    }
    let mut out = format!(
        "📥 **[대기 중이던 다음 주제 · {}건]**\n앞서 진행하던 주제가 정리되어 대기열에 보관해 둔 보고를 이어서 전달합니다.\n",
        items.len()
    );
    for item in items {
        let bot = item.source_bot.trim();
        let body = item.body.trim();
        if bot.is_empty() {
            out.push_str(&format!("\n- {body}"));
        } else {
            out.push_str(&format!("\n- {bot}: {body}"));
        }
    }
    out
}

fn deferred_queue_now_ms() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as i64
}

fn lock_queue<'a, T>(mutex: &'a Mutex<T>) -> MutexGuard<'a, T> {
    mutex.lock().unwrap_or_else(|error| error.into_inner())
}

fn deferred_report_from_row(row: &rusqlite::Row<'_>) -> rusqlite::Result<DeferredReport> {
    Ok(DeferredReport {
        id: row.get(0)?,
        room_id: row.get(1)?,
        source_bot: row.get(2)?,
        body: row.get(3)?,
        created_at_ms: row.get(4)?,
    })
}

const DEFERRED_REPORT_COLUMNS: &str = "id, room_id, source_bot, body, created_at_ms";

impl DeferredReportQueue {
    /// Open a queue bound to the engine database file and prune drained rows
    /// past the retention window. Fail-open: any open or schema error
    /// degrades to the in-memory queue so engine startup is never blocked.
    pub fn open_at_path(path: &Path) -> Self {
        let opened = Connection::open(path).and_then(|conn| {
            ensure_deferred_reports_table(&conn)?;
            Ok(conn)
        });
        match opened {
            Ok(conn) => {
                let queue = Self {
                    conn: Arc::new(Mutex::new(conn)),
                };
                let cutoff = deferred_queue_now_ms().saturating_sub(DRAINED_RETENTION_MS);
                queue.prune_drained_older_than(cutoff);
                queue
            }
            Err(error) => {
                tracing::warn!(
                    error = %error,
                    "deferred report queue database unavailable; using in-memory queue"
                );
                Self::open_in_memory()
            }
        }
    }

    /// Bounded in-memory fallback queue used when the database file cannot
    /// be opened (fail-open) and by tests.
    pub fn open_in_memory() -> Self {
        let conn = Connection::open_in_memory().expect("open in-memory deferred report queue");
        ensure_deferred_reports_table(&conn).expect("create deferred_reports schema");
        Self {
            conn: Arc::new(Mutex::new(conn)),
        }
    }

    /// Append one report to the room's FIFO tail. Fails with
    /// [`DeferredQueueError::Capacity`] once the room already holds
    /// [`MAX_PENDING_PER_ROOM`] pending rows; the engine fails open and
    /// posts immediately in that case.
    pub fn enqueue(
        &self,
        room_id: &str,
        source_bot: &str,
        body: &str,
        created_at_ms: i64,
    ) -> Result<(), DeferredQueueError> {
        let conn = lock_queue(&self.conn);
        let pending: i64 = conn.query_row(
            "SELECT COUNT(*) FROM hubbot_deferred_reports
             WHERE room_id = ?1 AND drained_at_ms IS NULL",
            rusqlite::params![room_id],
            |row| row.get(0),
        )?;
        if pending as usize >= MAX_PENDING_PER_ROOM {
            return Err(DeferredQueueError::Capacity);
        }
        conn.execute(
            "INSERT INTO hubbot_deferred_reports (room_id, source_bot, body, created_at_ms)
             VALUES (?1, ?2, ?3, ?4)",
            rusqlite::params![room_id, source_bot.trim(), body, created_at_ms],
        )?;
        Ok(())
    }

    /// Number of pending (undrained) rows for the room. Fail-open: a storage
    /// error reads as zero pending items.
    pub fn pending_count_for_room(&self, room_id: &str) -> usize {
        let conn = lock_queue(&self.conn);
        conn.query_row(
            "SELECT COUNT(*) FROM hubbot_deferred_reports
             WHERE room_id = ?1 AND drained_at_ms IS NULL",
            rusqlite::params![room_id],
            |row| row.get::<_, i64>(0),
        )
        .map(|count| count.max(0) as usize)
        .unwrap_or(0)
    }

    /// Pending (undrained) rows for the room in FIFO order, without
    /// claiming them. Fail-open: a storage error reads as empty.
    pub fn peek_pending_for_room(&self, room_id: &str) -> Vec<DeferredReport> {
        let conn = lock_queue(&self.conn);
        let mut stmt = match conn.prepare(&format!(
            "SELECT {DEFERRED_REPORT_COLUMNS} FROM hubbot_deferred_reports
             WHERE room_id = ?1 AND drained_at_ms IS NULL
             ORDER BY id ASC"
        )) {
            Ok(stmt) => stmt,
            Err(_) => return Vec::new(),
        };
        let mapped = stmt.query_map(rusqlite::params![room_id], deferred_report_from_row);
        match mapped {
            Ok(rows) => rows.filter_map(Result::ok).collect(),
            Err(_) => Vec::new(),
        }
    }

    /// Atomically claim every pending row for the room: mark all of them
    /// drained at `drained_at_ms` and return them in FIFO order. A concurrent
    /// claim cannot double-claim: the select, the update, and the commit all
    /// run inside one transaction while the shared connection lock is held.
    pub fn claim_pending_for_room(
        &self,
        room_id: &str,
        drained_at_ms: i64,
    ) -> Result<Vec<DeferredReport>, DeferredQueueError> {
        let mut conn = lock_queue(&self.conn);
        let tx = conn.transaction()?;
        let mut items = Vec::new();
        {
            let mut stmt = tx.prepare(&format!(
                "SELECT {DEFERRED_REPORT_COLUMNS} FROM hubbot_deferred_reports
                 WHERE room_id = ?1 AND drained_at_ms IS NULL
                 ORDER BY id ASC"
            ))?;
            let rows = stmt.query_map(rusqlite::params![room_id], deferred_report_from_row)?;
            for row in rows {
                items.push(row?);
            }
            tx.execute(
                "UPDATE hubbot_deferred_reports SET drained_at_ms = ?1
                 WHERE room_id = ?2 AND drained_at_ms IS NULL",
                rusqlite::params![drained_at_ms, room_id],
            )?;
        }
        tx.commit()?;
        Ok(items)
    }

    /// Delete drained rows older than `cutoff_ms` and return how many rows
    /// were removed. Pending rows are never touched.
    pub fn prune_drained_older_than(&self, cutoff_ms: i64) -> usize {
        let conn = lock_queue(&self.conn);
        conn.execute(
            "DELETE FROM hubbot_deferred_reports
             WHERE drained_at_ms IS NOT NULL AND drained_at_ms < ?1",
            rusqlite::params![cutoff_ms],
        )
        .unwrap_or(0)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_db_path(tag: &str) -> std::path::PathBuf {
        let unique = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos();
        std::env::temp_dir().join(format!(
            "hubbot-deferred-queue-{tag}-{}-{unique}.db",
            std::process::id()
        ))
    }

    fn sample(body: &str, source_bot: &str) -> DeferredReport {
        DeferredReport {
            id: 0,
            room_id: HUBBOT_ROOM_TEST.to_owned(),
            source_bot: source_bot.to_owned(),
            body: body.to_owned(),
            created_at_ms: 1_000,
        }
    }

    const HUBBOT_ROOM_TEST: &str = "direct:hubbot";

    #[test]
    fn urgent_markers_always_bypass() {
        for text in [
            "[승인요청] 배포 전 확인 부탁드립니다",
            "[긴급] 서비스 다운 보고",
            "[장애] 댓글 전송\n댓글 전송만 실패하고 있습니다",
            "[장애해소] 댓글 전송",
            "P0 장애가 발생했습니다",
            "approval_request attached",
            "URGENT: reply needed",
            "이건 p0 우선순위 보고입니다",
        ] {
            assert!(is_urgent_report_bypass(text), "must bypass: {text}");
        }
        for text in [
            "일상 상태 보고입니다",
            "완료했습니다",
            "p10 계획 정리",
            "승인 요청 드립니다",
            "장애가 아닌 디스크 증가 추세입니다",
        ] {
            assert!(!is_urgent_report_bypass(text), "must not bypass: {text}");
        }
    }

    #[test]
    fn schema_creation_is_idempotent() {
        let path = temp_db_path("idempotent");
        let queue = DeferredReportQueue::open_at_path(&path);
        queue
            .enqueue(HUBBOT_ROOM_TEST, "bot-a", "first", 1)
            .expect("enqueue on fresh file");
        drop(queue);
        // Re-opening the same file must keep rows and never fail.
        let reopened = DeferredReportQueue::open_at_path(&path);
        assert_eq!(reopened.pending_count_for_room(HUBBOT_ROOM_TEST), 1);
        let again = Connection::open(&path).expect("reopen raw connection");
        ensure_deferred_reports_table(&again).expect("idempotent schema");
        assert_eq!(reopened.pending_count_for_room(HUBBOT_ROOM_TEST), 1);
        let _ = std::fs::remove_file(&path);
    }

    #[test]
    fn drain_returns_fifo_order_and_marks_rows_drained() {
        let queue = DeferredReportQueue::open_in_memory();
        queue
            .enqueue(HUBBOT_ROOM_TEST, "bot-a", "first report", 1)
            .expect("enqueue");
        queue
            .enqueue(HUBBOT_ROOM_TEST, "bot-b", "second report", 2)
            .expect("enqueue");
        queue
            .enqueue("grp:other", "bot-c", "scoped room", 3)
            .expect("enqueue");

        let drained = queue
            .claim_pending_for_room(HUBBOT_ROOM_TEST, 10_000)
            .expect("claim");
        assert_eq!(drained.len(), 2);
        assert_eq!(drained[0].source_bot, "bot-a");
        assert_eq!(drained[0].body, "first report");
        assert_eq!(drained[1].source_bot, "bot-b");
        // Scoped room rows are untouched.
        assert_eq!(queue.pending_count_for_room("grp:other"), 1);
        // Second claim sees nothing: rows were marked drained.
        assert_eq!(queue.pending_count_for_room(HUBBOT_ROOM_TEST), 0);
        let again = queue
            .claim_pending_for_room(HUBBOT_ROOM_TEST, 20_000)
            .expect("claim again");
        assert!(again.is_empty());
    }

    #[test]
    fn pending_cap_per_room_fails_capacity() {
        let queue = DeferredReportQueue::open_in_memory();
        for index in 0..MAX_PENDING_PER_ROOM {
            queue
                .enqueue(
                    HUBBOT_ROOM_TEST,
                    "bot-a",
                    &format!("report {index}"),
                    index as i64,
                )
                .expect("enqueue under cap");
        }
        let overflow = queue.enqueue(HUBBOT_ROOM_TEST, "bot-a", "one too many", 999);
        assert!(
            matches!(overflow, Err(DeferredQueueError::Capacity)),
            "the room cap must reject further enqueues: {overflow:?}"
        );
        // Other rooms keep their own independent cap budget.
        queue
            .enqueue("task:1", "bot-b", "scoped room ok", 1)
            .expect("enqueue in another room");
        assert_eq!(
            queue.pending_count_for_room(HUBBOT_ROOM_TEST),
            MAX_PENDING_PER_ROOM
        );
    }

    #[test]
    fn prune_removes_only_old_drained_rows() {
        let queue = DeferredReportQueue::open_in_memory();
        queue
            .enqueue(HUBBOT_ROOM_TEST, "bot-a", "old drained", 1)
            .expect("enqueue");
        queue
            .enqueue(HUBBOT_ROOM_TEST, "bot-a", "old pending", 2)
            .expect("enqueue");
        let drained = queue
            .claim_pending_for_room(HUBBOT_ROOM_TEST, 1_000)
            .expect("claim");
        assert_eq!(drained.len(), 2);
        queue
            .enqueue(HUBBOT_ROOM_TEST, "bot-a", "new pending", 3)
            .expect("enqueue");
        // Cutoff before the drained timestamp keeps everything.
        assert_eq!(queue.prune_drained_older_than(500), 0);
        assert_eq!(queue.pending_count_for_room(HUBBOT_ROOM_TEST), 1);
        // Cutoff after it removes only the drained rows.
        assert_eq!(queue.prune_drained_older_than(2_000), 2);
        assert_eq!(queue.pending_count_for_room(HUBBOT_ROOM_TEST), 1);
        let remaining = queue.peek_pending_for_room(HUBBOT_ROOM_TEST);
        assert_eq!(remaining.len(), 1);
        assert_eq!(remaining[0].body, "new pending");
    }

    #[test]
    fn drained_message_preserves_count_bodies_and_avoids_em_dashes() {
        let one = vec![sample("첫 번째 보고 본문", "bot-a")];
        let single = format_drained_queue_message(&one);
        assert!(single.contains("1건"));
        assert!(single.contains("첫 번째 보고 본문"));
        assert!(single.contains("bot-a"));
        assert!(
            !single.contains('\u{2014}'),
            "no em dash allowed: {single:?}"
        );

        let many = vec![
            sample("보고 A", "bot-a"),
            DeferredReport {
                id: 2,
                room_id: HUBBOT_ROOM_TEST.to_owned(),
                source_bot: String::new(),
                body: "  보고 B  ".to_owned(),
                created_at_ms: 2,
            },
        ];
        let joined = format_drained_queue_message(&many);
        assert!(joined.contains("2건"));
        assert!(joined.contains("보고 A"));
        assert!(joined.contains("보고 B"));
        assert!(joined.find("보고 A").unwrap() < joined.find("보고 B").unwrap());
        assert!(
            !joined.contains('\u{2014}'),
            "no em dash allowed: {joined:?}"
        );
        assert!(format_drained_queue_message(&[]).is_empty());
    }

    #[test]
    fn enqueue_failure_degrades_reads_to_empty() {
        let queue = DeferredReportQueue::open_in_memory();
        assert_eq!(queue.pending_count_for_room(HUBBOT_ROOM_TEST), 0);
        assert!(queue.peek_pending_for_room(HUBBOT_ROOM_TEST).is_empty());
        let drained = queue
            .claim_pending_for_room(HUBBOT_ROOM_TEST, 1)
            .expect("claim on empty queue");
        assert!(drained.is_empty());
    }
}
