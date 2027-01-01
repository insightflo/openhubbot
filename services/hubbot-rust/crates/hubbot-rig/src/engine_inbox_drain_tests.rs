// G1-B regression coverage: durable pre-ACK staging, explicit 503
// backpressure, config-absent durable stage with automatic live recovery
// drain (no restart), and concurrent CAS drain safety.
// Included inside `engine::tests`, like `engine_job_card_tests.rs`.

/// LLM + broker + shared SQLite file for the G1-B ingress/drain tests.
/// Reopening through [`InboxDrainFixture::open_engine`] on the same
/// `db_path` is the simulated process restart.
///
/// The broker's digestion config is switchable: while
/// [`InboxDrainFixture::config_available`] is false the context route serves
/// a none-config (no usable digestion configuration anywhere); flipping it
/// models credential/config recovery at the broker (for example
/// `PUT /internal/config`), after which the context route serves the full
/// LLM configuration the background digestion jobs resolve.
struct InboxDrainFixture {
    llm: MockHttpServer,
    broker: MockHttpServer,
    config_available: Arc<std::sync::atomic::AtomicBool>,
    db_path: std::path::PathBuf,
    _dir: TestTempDir,
}

impl InboxDrainFixture {
    async fn start() -> Self {
        let llm = MockHttpServer::start(|_| (200, openai_response_text("보고를 반영했습니다.")))
            .await;
        let llm_url = llm.url("/v1");
        let config_available = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let broker = {
            let config_available = Arc::clone(&config_available);
            MockHttpServer::start(move |request| {
                if request.path == "/api/hubbot/internal/context" {
                    if config_available.load(std::sync::atomic::Ordering::SeqCst) {
                        (
                            200,
                            json!({
                                "config": {
                                    "provider": "openai",
                                    "auth_type": "api_key",
                                    "model": "test-model",
                                    "base_url": llm_url,
                                    "api_key": TEST_SECRET
                                },
                                "peers": [],
                                "recent_messages": []
                            }),
                        )
                    } else {
                        (200, json!({"config": {}, "peers": [], "recent_messages": []}))
                    }
                } else {
                    (200, json!({"ok": true, "message_id": 8_801}))
                }
            })
            .await
        };
        let dir = TestTempDir::new();
        let db_path = dir.path.join("inbox-drain.db");
        Self {
            llm,
            broker,
            config_available,
            db_path,
            _dir: dir,
        }
    }

    /// Serve a usable digestion configuration from the broker context —
    /// the simulated config/credential recovery.
    fn recover_config(&self) {
        self.config_available
            .store(true, std::sync::atomic::Ordering::SeqCst);
    }

    /// Open the engine on the shared SQLite file. `coalesce_ms` keeps the
    /// RAM flush timer from firing so tests control the flush point.
    fn open_engine(&self, coalesce_ms: u64) -> HubBotEngine {
        let client = Arc::new(
            BrokerClient::new(self.broker.base_url.clone(), "hub-token").expect("broker client"),
        );
        HubBotEngine::open(client, &self.db_path, 2)
            .expect("open engine")
            .with_report_coalesce_ms(coalesce_ms)
    }

    fn bodies(&self) -> Vec<String> {
        self.llm
            .requests()
            .into_iter()
            .map(|request| request.body)
            .collect()
    }
}

/// `(status, drain_attempts, claim_token, claim_lease_until_ms)` of one
/// durable inbox row, read straight from SQLite.
fn inbox_claim_state(
    db_path: &std::path::Path,
    report_key: &str,
) -> (String, i64, Option<String>, Option<i64>) {
    let conn = rusqlite::Connection::open(db_path).expect("open inbox db");
    conn.query_row(
        "SELECT status, drain_attempts, claim_token, claim_lease_until_ms
         FROM hubbot_pending_report_inbox WHERE report_key = ?",
        rusqlite::params![report_key],
        |row| {
            Ok((
                row.get(0)?,
                row.get(1)?,
                row.get(2)?,
                row.get(3)?,
            ))
        },
    )
    .expect("pending report inbox row exists")
}

/// Whether an inbox row exists for the key at all (negative assertions for
/// capacity-refused ids that must never be staged).
fn inbox_row_exists(db_path: &std::path::Path, report_key: &str) -> bool {
    let conn = rusqlite::Connection::open(db_path).expect("open inbox db");
    conn.query_row(
        "SELECT EXISTS(SELECT 1 FROM hubbot_pending_report_inbox WHERE report_key = ?)",
        rusqlite::params![report_key],
        |row| row.get::<_, i64>(0),
    )
    .map(|exists| exists != 0)
    .expect("inbox row existence lookup")
}

/// Total row count of the durable inbox table (duplicate-replay proof:
/// replays must never add rows).
fn inbox_row_count(db_path: &std::path::Path) -> i64 {
    let conn = rusqlite::Connection::open(db_path).expect("open inbox db");
    conn.query_row(
        "SELECT COUNT(*) FROM hubbot_pending_report_inbox",
        [],
        |row| row.get(0),
    )
    .expect("inbox row count")
}

/// Poll until the inbox row reaches the wanted status.
async fn wait_for_inbox_status(
    db_path: &std::path::Path,
    report_key: &str,
    wanted: &str,
    message: &str,
) {
    timeout(Duration::from_secs(10), async {
        loop {
            if inbox_claim_state(db_path, report_key).0 == wanted {
                break;
            }
            sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .unwrap_or_else(|_| panic!("timed out waiting for {message}"));
}

/// Trusted bot-report intake used by the G1-B tests.
fn inbox_report_input(bot_id: &str, text: &str, message_id: i64) -> BotReportInput {
    BotReportInput {
        bot_id: bot_id.to_owned(),
        bot_name: format!("Bot {bot_id}"),
        text: text.to_owned(),
        report_message_id: Some(message_id),
        attachments: Vec::new(),
        room_id: Some(format!("direct:{bot_id}")),
        origin_room_id: Some("direct:hubbot".to_owned()),
        origin_room_resolved: true,
        origin_outreach_id: None,
        config: None,
    }
}

/// G1-B Test 1 — Pre-ACK durable stage crash window.
///
/// `handle_bot_report()` acknowledges `accepted: true, staged: true` with a
/// coalesce delay large enough that the RAM flush has NOT run, then the
/// process "crashes" (the engine is dropped without flushing). Reopening a
/// fresh engine on the same SQLite file drains the durably staged row and
/// applies the report exactly once — zero loss across the pre-ACK crash
/// window.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn pre_ack_crash_window_drains_and_applies_exactly_once_on_reopen() {
    const REPORT_TEXT: &str = "사전 ACK 크래시 창구 복구용 1단계 보고입니다";
    const REPORT_MESSAGE_ID: i64 = 8101;
    // Engine 1: 60s coalesce window so no RAM flush can run. The usable
    // config is served by the BROKER only — the engine-side cache stays
    // empty, so no None→Some transition ever triggers the live drain and
    // the crash window between ACK and flush holds a staged, unclaimed row.
    let fixture = InboxDrainFixture::start().await;
    fixture.recover_config();
    let report_key =
        crate::jobs::PendingReportInboxRow::report_key("worker-g1b", REPORT_MESSAGE_ID);
    let engine1 = fixture.open_engine(60_000);
    let ack = engine1
        .handle_bot_report(inbox_report_input(
            "worker-g1b",
            REPORT_TEXT,
            REPORT_MESSAGE_ID,
        ))
        .await;
    assert!(
        ack.accepted && ack.staged && !ack.digested,
        "pre-ACK staged ingress must acknowledge accepted/staged, never digested: {ack:?}"
    );
    assert_eq!(ack.status_code, 202);
    assert_eq!(ack.status.as_deref(), Some("pending"));
    assert!(!ack.duplicate);
    // The report is durably staged BEFORE the acknowledgement returned: the
    // crash window between the ACK and the flush timer holds a SQLite row.
    let (status, attempts, claim_token, lease) =
        inbox_claim_state(&fixture.db_path, &report_key);
    assert_eq!(status, "pending");
    assert_eq!(attempts, 0, "ingress staging never consumes drain_attempts");
    assert!(claim_token.is_none() && lease.is_none());
    drop(engine1); // simulated process crash BEFORE flush_bot_reports ran

    // Reopen a fresh engine: the startup drain (spawned by
    // resume_recovered_jobs, resolving the broker-served config) and the
    // cache-transition live drain (record_turn_config) may race — the CAS
    // claim guarantees the two dispatch the row exactly once between them.
    let engine2 = fixture.open_engine(60_000);
    assert_eq!(engine2.resume_recovered_jobs().expect("resume"), 0);
    engine2.record_turn_config(&test_config(&fixture.llm.url("/v1")));
    wait_for_inbox_status(&fixture.db_path, &report_key, "applied", "drained report applied")
        .await;

    let bodies = fixture.bodies();
    let report_bodies = fresh_conversation_bodies_containing(&bodies, REPORT_TEXT);
    assert_eq!(
        report_bodies.len(),
        1,
        "the crashed-window report must be digested exactly once"
    );
    let (status, _, _, _) = inbox_claim_state(&fixture.db_path, &report_key);
    assert_eq!(status, "applied");

    // Redelivery of the same report message id after the recovery is a
    // duplicate no-op: exact duplicate-replay semantics.
    let replay = engine2
        .handle_bot_report(inbox_report_input(
            "worker-g1b",
            "사전 ACK 크래시 창구 중복 재전송입니다",
            REPORT_MESSAGE_ID,
        ))
        .await;
    assert!(replay.duplicate && replay.staged);
    assert_eq!(replay.status_code, 200);
    assert!(replay.accepted && replay.digested);
    assert_eq!(replay.status.as_deref(), Some("applied"));
    sleep(Duration::from_millis(200)).await;
    assert_eq!(
        fresh_conversation_bodies_containing(&fixture.bodies(), REPORT_TEXT).len(),
        1,
        "duplicate replay must not issue a second digestion turn"
    );
}

/// G1-B Test 2 — Backpressure 503.
///
/// Exceeding `MAX_BUFFERED_PER_BOT` (and `MAX_COALESCE_BOTS`) refuses the
/// ingress with a real 503 semantics (`accepted: false, digested: false,
/// reason: "backpressure_capacity"`), checked BEFORE staging so the refused
/// report leaves no inbox row and is never falsely acknowledged.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn coalesce_capacity_overflow_returns_503_backpressure_without_false_ack() {
    let fixture = InboxDrainFixture::start().await;
    let engine = fixture.open_engine(60_000);
    engine.record_turn_config(&test_config(&fixture.llm.url("/v1")));

    // Per-bot capacity: MAX_BUFFERED_PER_BOT distinct reports buffer fine…
    for idx in 1..=10 {
        let ack = engine
            .handle_bot_report(inbox_report_input(
                "worker-cap",
                &format!("용량 확인 보고 #{idx}"),
                9_000 + idx,
            ))
            .await;
        assert!(ack.accepted && !ack.digested, "buffered report #{idx}: {ack:?}");
        assert_eq!(ack.status_code, 202);
    }
    // …the next one from the same bot overflows the buffer.
    let overflow = engine
        .handle_bot_report(inbox_report_input(
            "worker-cap",
            "용량 초과 보고 #11",
            9_011,
        ))
        .await;
    assert!(
        !overflow.accepted && !overflow.digested && !overflow.staged,
        "backpressure must never falsely accept: {overflow:?}"
    );
    assert_eq!(overflow.status_code, 503);
    assert_eq!(
        overflow.reason.as_deref(),
        Some("backpressure_capacity"),
        "{overflow:?}"
    );
    // Capacity is checked BEFORE staging: the refused id left no inbox row.
    assert!(
        !inbox_row_exists(&fixture.db_path, "worker-cap:9011"),
        "the 11th report id must never be staged"
    );
    assert_eq!(
        engine.pool().drainable_pending_reports().unwrap().len(),
        10,
        "exactly the ten buffered reports are staged"
    );

    // Global capacity: 31 more distinct bots fill MAX_COALESCE_BOTS keys.
    // Each carries its own trusted report id (the legacy reconciliation
    // ledger dedupes by report id globally).
    for idx in 1..=31 {
        let ack = engine
            .handle_bot_report(inbox_report_input(
                &format!("bot-fill-{idx:02}"),
                "전역 용량 확인 보고",
                9_500 + idx,
            ))
            .await;
        assert!(ack.accepted && !ack.digested, "distinct bot #{idx}: {ack:?}");
    }
    // A brand-new 33rd bot key overflows the global buffer.
    let global_overflow = engine
        .handle_bot_report(inbox_report_input(
            "bot-new-33",
            "전역 용량 초과 보고",
            9_600,
        ))
        .await;
    assert!(
        !global_overflow.accepted && !global_overflow.digested,
        "global backpressure must never falsely accept: {global_overflow:?}"
    );
    assert_eq!(global_overflow.status_code, 503);
    assert_eq!(global_overflow.reason.as_deref(), Some("backpressure_capacity"));
    assert!(
        !inbox_row_exists(&fixture.db_path, "bot-new-33:9600"),
        "the 33rd bot's report must never be staged"
    );
}

/// G1-B Test 3 — Config-absent durable stage + live recovery drain WITHOUT
/// restart.
///
/// With no usable LLM configuration the ingress still durably stages a
/// trusted report and answers `202 accepted:true digested:false staged:true
/// reason:"awaiting_config"`. A live reconciler tick while the config stays
/// absent never consumes `drain_attempts`. When the configuration later
/// becomes available IN-PROCESS (credential recovery via
/// `record_turn_config`), the automatic live drain claims and applies the
/// row exactly once — no reopen, no restart.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn config_absent_stage_202_recovers_via_live_drain_without_restart() {
    const REPORT_TEXT: &str = "설정 복구 후 자동 배출용 대기 보고입니다";
    const REPORT_MESSAGE_ID: i64 = 8201;
    let fixture = InboxDrainFixture::start().await;
    let report_key =
        crate::jobs::PendingReportInboxRow::report_key("worker-await", REPORT_MESSAGE_ID);

    // No recorded config + none-config broker context: unstageable ingress
    // would be refused, but a trusted id is durably staged and answered 202.
    let engine = fixture.open_engine(60_000);
    let unstageable = engine
        .handle_bot_report(inbox_report_input(
            "worker-noid",
            "신뢰할 수 없는 id 없는 보고",
            0,
        ))
        .await;
    assert!(
        !unstageable.accepted && !unstageable.digested && !unstageable.staged,
        "config-absent id-less ingress must fail closed: {unstageable:?}"
    );
    assert_eq!(unstageable.status_code, 503);
    assert_eq!(
        unstageable.reason.as_deref(),
        Some("unstageable_config_absent")
    );

    let ack = engine
        .handle_bot_report(inbox_report_input(
            "worker-await",
            REPORT_TEXT,
            REPORT_MESSAGE_ID,
        ))
        .await;
    assert!(ack.accepted && ack.staged && !ack.digested, "{ack:?}");
    assert_eq!(ack.status_code, 202);
    assert_eq!(ack.status.as_deref(), Some("pending"));
    assert_eq!(ack.reason.as_deref(), Some("awaiting_config"));
    assert_eq!(inbox_claim_state(&fixture.db_path, &report_key).0, "pending");

    // A config-absent reconciler tick stays a quiet no-op: it must never
    // claim the row nor consume drain_attempts.
    engine.run_live_reconcile_tick().await;
    sleep(Duration::from_millis(100)).await;
    let (status, attempts, claim_token, _) = inbox_claim_state(&fixture.db_path, &report_key);
    assert_eq!(status, "pending");
    assert_eq!(
        attempts, 0,
        "awaiting_config rows never consume drain_attempts while config is absent"
    );
    assert!(claim_token.is_none());

    // Credential recovery in-process: the broker starts serving a usable
    // digestion configuration and the engine-side cache transition triggers
    // the automatic live drain — no reopen, no restart.
    fixture.recover_config();
    engine.record_turn_config(&test_config(&fixture.llm.url("/v1")));
    wait_for_inbox_status(&fixture.db_path, &report_key, "applied", "live drain on recovery")
        .await;
    let bodies = fixture.bodies();
    let report_bodies = fresh_conversation_bodies_containing(&bodies, REPORT_TEXT);
    assert_eq!(report_bodies.len(), 1, "live drain digested the report once");
    let (status, attempts, _, _) = inbox_claim_state(&fixture.db_path, &report_key);
    assert_eq!(status, "applied");
    assert_eq!(attempts, 1, "the successful dispatch claim consumed exactly one attempt");
}

/// G1-B Test 4 (engine level) — Concurrent drain CAS.
///
/// Two `drain_pending_report_inbox()` invocations running concurrently on
/// the same pending reports dispatch each report EXACTLY ONCE: the
/// single-transaction CAS claim hands every row to exactly one drainer.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn concurrent_drains_dispatch_each_pending_report_exactly_once() {
    const REPORT_A: &str = "동시 배출 정확성 검증 보고 A";
    const REPORT_B: &str = "동시 배출 정확성 검증 보고 B";
    let fixture = InboxDrainFixture::start().await;
    fixture.recover_config();
    let engine = fixture.open_engine(60_000);
    engine.record_turn_config(&test_config(&fixture.llm.url("/v1")));

    for (text, message_id) in [(REPORT_A, 8301_i64), (REPORT_B, 8302)] {
        let row = pending_report_inbox_row("worker-cas", &inbox_report_input("worker-cas", text, message_id), None);
        assert!(matches!(
            engine.pool().stage_pending_report(&row).expect("stage"),
            crate::jobs::StagePendingOutcome::Inserted(_)
        ));
    }

    // Two drains race on the same rows: the CAS claim must give every row to
    // exactly one drainer (disjoint sets), so zero duplicate dispatch.
    let (drain_a, drain_b) = {
        let left = engine.drain_pending_report_inbox();
        let right = engine.drain_pending_report_inbox();
        tokio::join!(left, right)
    };
    let _ = (drain_a, drain_b);
    wait_for_inbox_status(&fixture.db_path, "worker-cas:8301", "applied", "report A applied")
        .await;
    wait_for_inbox_status(&fixture.db_path, "worker-cas:8302", "applied", "report B applied")
        .await;

    let bodies = fixture.bodies();
    assert_eq!(
        fresh_conversation_bodies_containing(&bodies, REPORT_A).len(),
        1,
        "concurrent drains must digest report A exactly once"
    );
    assert_eq!(
        fresh_conversation_bodies_containing(&bodies, REPORT_B).len(),
        1,
        "concurrent drains must digest report B exactly once"
    );
}

/// Force one durable inbox row into an exact status (deterministic fixture
/// for the duplicate-replay contract: the row's current status is the
/// authoritative replay answer).
fn set_inbox_status(db_path: &std::path::Path, report_key: &str, status: &str) {
    let conn = rusqlite::Connection::open(db_path).expect("open inbox db");
    conn.execute(
        "UPDATE hubbot_pending_report_inbox SET status = ?2 WHERE report_key = ?1",
        rusqlite::params![report_key, status],
    )
    .expect("set inbox status");
}

/// G1-B — duplicate redelivery across ALL FOUR inbox statuses answers the
/// exact ACK contract (never a false `digested: true`):
///
/// * `pending`  → HTTP 202 `accepted: true, staged: true, digested: false`;
/// * `queued`   → HTTP 202 `accepted: true, staged: true, digested: false`;
/// * `applied`  → HTTP 200 `accepted: true, digested: true` (the ONLY
///   `digested: true` duplicate);
/// * `unapplied`→ HTTP 200 `accepted: false, digested: false` (terminal
///   dead-letter, NOT accepted for digestion).
///
/// A duplicate is never re-enqueued into the RAM coalesce buffer in any
/// state. The engine runs without a usable configuration so every replay
/// exercises the pure durable-status path.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn duplicate_replays_answer_exact_ack_semantics_for_all_four_inbox_statuses() {
    const REPORT_MESSAGE_ID: i64 = 8401;
    let fixture = InboxDrainFixture::start().await;
    let report_key =
        crate::jobs::PendingReportInboxRow::report_key("worker-dup", REPORT_MESSAGE_ID);
    let engine = fixture.open_engine(60_000);
    let replay = |text: &str| {
        inbox_report_input("worker-dup", text, REPORT_MESSAGE_ID)
    };

    // Fresh ingress with the config absent: 202, durably staged `pending`.
    let first = engine
        .handle_bot_report(replay("상태별 중복 재전송 계약 검증용 최초 보고입니다"))
        .await;
    assert!(first.accepted && first.staged && !first.digested && !first.duplicate);
    assert_eq!(first.status_code, 202);
    assert_eq!(first.reason.as_deref(), Some("awaiting_config"));

    // Duplicate `pending`: already durably staged, awaiting dispatch.
    let pending = engine
        .handle_bot_report(replay("pending 상태 재전송"))
        .await;
    assert!(pending.accepted && pending.staged, "{pending:?}");
    assert!(!pending.digested && pending.duplicate, "{pending:?}");
    assert_eq!(pending.status_code, 202);
    assert_eq!(pending.status.as_deref(), Some("pending"));

    // Duplicate `queued`: a job is consuming the row right now.
    set_inbox_status(&fixture.db_path, &report_key, "queued");
    let queued = engine.handle_bot_report(replay("queued 상태 재전송")).await;
    assert!(queued.accepted && queued.staged, "{queued:?}");
    assert!(!queued.digested && queued.duplicate, "{queued:?}");
    assert_eq!(queued.status_code, 202);
    assert_eq!(queued.status.as_deref(), Some("queued"));

    // Duplicate `applied`: the ONLY duplicate that answers digested: true.
    set_inbox_status(&fixture.db_path, &report_key, "applied");
    let applied = engine.handle_bot_report(replay("applied 상태 재전송")).await;
    assert!(applied.accepted && applied.staged, "{applied:?}");
    assert!(applied.digested && applied.duplicate, "{applied:?}");
    assert_eq!(applied.status_code, 200);
    assert_eq!(applied.status.as_deref(), Some("applied"));

    // Duplicate `unapplied`: terminal dead-letter — NOT accepted.
    set_inbox_status(&fixture.db_path, &report_key, "unapplied");
    let unapplied = engine.handle_bot_report(replay("unapplied 상태 재전송")).await;
    assert!(!unapplied.accepted && !unapplied.digested, "{unapplied:?}");
    assert!(unapplied.staged && unapplied.duplicate, "{unapplied:?}");
    assert_eq!(unapplied.status_code, 200);
    assert_eq!(unapplied.status.as_deref(), Some("unapplied"));

    // No replay ever re-enqueued work: without a usable config nothing was
    // dispatched at all, and the row kept the forced terminal status.
    assert_eq!(
        inbox_claim_state(&fixture.db_path, &report_key).0,
        "unapplied"
    );
    assert!(fixture.bodies().is_empty(), "no LLM call may happen for duplicates");
}


/// `target_job_id` of one durable inbox row, read straight from SQLite.
fn inbox_row_target(db_path: &std::path::Path, report_key: &str) -> Option<i64> {
    let conn = rusqlite::Connection::open(db_path).expect("open inbox db");
    conn.query_row(
        "SELECT target_job_id FROM hubbot_pending_report_inbox WHERE report_key = ?",
        rusqlite::params![report_key],
        |row| row.get(0),
    )
    .expect("inbox row target lookup")
}

/// A one-shot release gate the mock LLM can block on: `Mutex<bool>` +
/// `Condvar` (both `Sync`, so the mock handler can hold them across
/// threads). Deterministic control over when a running job's turn is
/// allowed to finish.
fn new_release_gate() -> (
    Arc<(std::sync::Mutex<bool>, std::sync::Condvar)>,
    Arc<AtomicBool>,
) {
    let gate = Arc::new((std::sync::Mutex::new(false), std::sync::Condvar::new()));
    let entered = Arc::new(AtomicBool::new(false));
    (gate, entered)
}

/// Block the mock handler until the gate is released (30s safety bound so
/// a failing test still unwinds).
///
/// The mock handler runs inside a per-connection task on the test's
/// multi-thread runtime. Parking that worker thread on the condvar
/// directly starves the runtime's timer driver — every `sleep(10ms)` poll
/// in the test froze for the full 30s gate timeout — so the wait is
/// wrapped in `block_in_place`, handing the worker back to the runtime
/// (which spawns a replacement) while this task stays parked.
fn wait_for_gate_release(gate: &(std::sync::Mutex<bool>, std::sync::Condvar)) {
    let on_multi_thread = tokio::runtime::Handle::try_current()
        .map(|handle| handle.runtime_flavor() == tokio::runtime::RuntimeFlavor::MultiThread)
        .unwrap_or(false);
    let wait_blocking = || {
        let (lock, cvar) = gate;
        let mut released = lock.lock().unwrap_or_else(|error| error.into_inner());
        while !*released {
            let (next, timeout) = cvar
                .wait_timeout(released, Duration::from_secs(30))
                .unwrap_or_else(|error| error.into_inner());
            if timeout.timed_out() {
                break;
            }
            released = next;
        }
    };
    if on_multi_thread {
        tokio::task::block_in_place(wait_blocking);
    } else {
        wait_blocking();
    }
}

/// Release every waiter blocked on the gate.
fn release_gate(gate: &(std::sync::Mutex<bool>, std::sync::Condvar)) {
    let (lock, cvar) = gate;
    let mut released = lock.lock().unwrap_or_else(|error| error.into_inner());
    *released = true;
    cvar.notify_all();
}

/// G1-B verdict fix 1 (steer path) — a concurrent report from the SAME bot
/// steered into the running report turn attaches its claimed inbox row in
/// the SAME transaction as the steering note: the row goes `queued` bound
/// to the steered job, settles `applied` with it, and the 15s live
/// reconciler can never re-claim it (the old steer path left the row
/// `pending` under a 30s lease, so the reconciler re-dispatched it after
/// expiry — duplicate digestion). Zero duplicate job rows at every step.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn steered_concurrent_report_attaches_settles_with_job_and_never_redispatches() {
    const REPORT1_TEXT: &str = "스티어 검증 1차 보고: 2단계 초안 완료";
    const REPORT2_TEXT: &str = "스티어 검증 2차 보고: 2단계 초안 최종본";
    const REPORT1_ID: i64 = 9_701;
    const REPORT2_ID: i64 = 9_702;
    let report_turn_calls = Arc::new(AtomicUsize::new(0));
    let work_calls = Arc::new(AtomicUsize::new(0));
    let (gate, report_turn_in_flight) = new_release_gate();
    let report_calls = Arc::clone(&report_turn_calls);
    let calls = Arc::clone(&work_calls);
    let gate_for_handler = Arc::clone(&gate);
    let in_flight = Arc::clone(&report_turn_in_flight);
    let llm = MockHttpServer::start(move |request| {
        if request.body.contains("부탁받은 방향으로 가는지") {
            return (200, openai_response_text("{\"off_request\": false}"));
        }
        // The resumed report turn's conversation carries REPORT1_TEXT.
        if request.body.contains(REPORT1_TEXT) {
            let call = report_calls.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
            if call == 0 {
                // Hold the first report turn mid-LLM so the second report
                // arrives while the job is genuinely RUNNING.
                in_flight.store(true, std::sync::atomic::Ordering::SeqCst);
                wait_for_gate_release(&gate_for_handler);
                let (instance, _) = quoted_plan_version(&request.body);
                return (
                    200,
                    openai_response_tool(&[(
                        "todo_write",
                        json!({
                            "goal": "스티어 검증 5단계",
                            "phase": "active",
                            "expected_instance_id": instance,
                            "expected_revision": 1,
                            "steps": [
                                {"content": "1단계 요구사항", "status": "completed", "evidence": "정리 완료"},
                                {"content": "2단계 초안 작성", "status": "completed", "owner_bot_id": "worker-steer", "evidence": "초안 완료"},
                                {"content": "3단계 QA", "status": "pending"},
                                {"content": "4단계 문서", "status": "pending"},
                                {"content": "5단계 마감", "status": "pending"}
                            ],
                            "facts": ["worker-steer 초안 도착"]
                        }),
                    )]),
                );
            }
            return (
                200,
                openai_response_text("보고된 2단계까지 반영했습니다. 3단계를 기다립니다."),
            );
        }
        let call = calls.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
        match call {
            // Turn 1's plan call must outlast the 100ms text soft-detach
            // threshold (150ms sleep, the same pacing trick as
            // `job_card_tests`) so the job deterministically detaches into
            // Waiting instead of settling the whole turn inline.
            0 => {
                std::thread::sleep(Duration::from_millis(150));
                (
                    200,
                    openai_response_tool(&[(
                        "todo_write",
                        json!({
                            "goal": "스티어 검증 5단계",
                            "phase": "active",
                            "steps": [
                                {"content": "1단계 요구사항", "status": "completed", "evidence": "정리 완료"},
                                {"content": "2단계 초안 작성", "status": "in_progress", "owner_bot_id": "worker-steer"},
                                {"content": "3단계 QA", "status": "pending"},
                                {"content": "4단계 문서", "status": "pending"},
                                {"content": "5단계 마감", "status": "pending"}
                            ],
                            "facts": []
                        }),
                    )]),
                )
            }
            _ => (200, openai_response_text("1단계 완료, worker-steer 보고를 기다립니다.")),
        }
    })
    .await;

    let (mut engine, _broker, dir) = job_card_engine(&llm.base_url).await;
    engine.text_soft_detach_env = Some(100);
    engine.report_coalesce_ms = 10;
    let db_path = dir.path.join("jobs.db");
    let report_key = |id: i64| crate::jobs::PendingReportInboxRow::report_key("worker-steer", id);

    // Turn 1: the 5-step plan (step 2 owned by worker-steer), job -> Waiting.
    let mut request = turn_request(
        "스티어 검증 5단계 작업 시작해줘",
        test_config(&llm.base_url),
    );
    request.message_id = Some(5901);
    let response = engine.handle_turn(request).await;
    let job_id = response.job_id.expect("turn 1 soft-detached");
    timeout(Duration::from_secs(10), async {
        loop {
            if engine
                .pool()
                .get_job(job_id)
                .unwrap()
                .is_some_and(|job| job.status == HubBotJobStatus::Waiting)
            {
                break;
            }
            sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .expect("job enters waiting after turn 1");

    // Report 1 resumes the SAME job; its turn blocks mid-LLM.
    let ack1 = engine
        .handle_bot_report(inbox_report_input(
            "worker-steer",
            REPORT1_TEXT,
            REPORT1_ID,
        ))
        .await;
    assert!(
        ack1.accepted && ack1.staged && !ack1.digested && !ack1.duplicate,
        "{ack1:?}"
    );
    assert_eq!(ack1.status_code, 202);
    timeout(Duration::from_secs(10), async {
        loop {
            if inbox_claim_state(&db_path, &report_key(REPORT1_ID)).0 == "queued"
                && report_turn_in_flight.load(std::sync::atomic::Ordering::SeqCst)
            {
                break;
            }
            sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .expect("report 1 attached to the waiting job and its turn is mid-flight");
    assert_eq!(inbox_row_target(&db_path, &report_key(REPORT1_ID)), Some(job_id));
    let job = engine.pool().get_job(job_id).unwrap().unwrap();
    assert!(matches!(job.status, HubBotJobStatus::Queued | HubBotJobStatus::Running));

    // Report 2 from the SAME bot while the turn runs: steer + attach.
    let ack2 = engine
        .handle_bot_report(inbox_report_input(
            "worker-steer",
            REPORT2_TEXT,
            REPORT2_ID,
        ))
        .await;
    assert!(
        ack2.accepted && ack2.staged && !ack2.digested && !ack2.duplicate,
        "{ack2:?}"
    );
    assert_eq!(ack2.status_code, 202);
    timeout(Duration::from_secs(10), async {
        loop {
            let s2 = inbox_claim_state(&db_path, &report_key(REPORT2_ID)).0;
            let t2 = inbox_row_target(&db_path, &report_key(REPORT2_ID));
            if s2 == "queued" && t2 == Some(job_id) {
                break;
            }
            sleep(Duration::from_millis(200)).await;
        }
    })
    .await
    .expect("steered report attaches `queued` bound to the SAME running job");
    let job = engine.pool().get_job(job_id).unwrap().unwrap();
    assert!(
        job.steering_notes()
            .iter()
            .any(|note| note.contains("봇 보고 추가 수신") && note.contains("worker-steer")),
        "the steering note is durable with the attach: {:?}",
        job.steering_notes()
    );

    // A live reconciler tick mid-wait: the steered row is `queued` (NOT
    // pending), so the 15s reconciler has nothing to re-claim — the old
    // double-dispatch hole (rows left pending after the steer) is closed.
    engine.run_live_reconcile_tick().await;
    sleep(Duration::from_millis(200)).await;
    assert_eq!(inbox_claim_state(&db_path, &report_key(REPORT2_ID)).0, "queued");
    assert_eq!(inbox_row_target(&db_path, &report_key(REPORT2_ID)), Some(job_id));
    assert_eq!(
        engine.pool().list_jobs(None, 20).unwrap().len(),
        1,
        "the steered report never fragments into a second job row"
    );

    // Release the report turn: it completes step 2 and settles — BOTH
    // attached rows go `applied` with the steered job in the same commit.
    release_gate(&gate);
    timeout(Duration::from_secs(10), async {
        loop {
            if inbox_claim_state(&db_path, &report_key(REPORT1_ID)).0 == "applied"
                && inbox_claim_state(&db_path, &report_key(REPORT2_ID)).0 == "applied"
            {
                break;
            }
            sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .expect("both steered rows settle applied with the job");
    let settled = engine.pool().get_job(job_id).unwrap().unwrap();
    assert_eq!(settled.status, HubBotJobStatus::Waiting);
    assert_eq!(
        engine.pool().list_jobs(None, 20).unwrap().len(),
        1,
        "entire steer flow stays on a single job row"
    );

    let bodies: Vec<String> = llm.requests().into_iter().map(|r| r.body).collect();
    assert_eq!(
        fresh_conversation_bodies_containing(&bodies, REPORT1_TEXT).len(),
        1,
        "the first report was digested exactly once (fresh conversation)"
    );
    assert_eq!(
        fresh_conversation_bodies_containing(&bodies, REPORT2_TEXT).len(),
        0,
        "the steered report rode the live turn's steering note — never a fresh duplicate job"
    );
    assert!(
        bodies
            .iter()
            .filter(|body| body.contains(REPORT2_TEXT))
            .count()
            >= 1,
        "the steering note carrying report 2 reached the running turn"
    );

    // Post-settle live tick: both rows are terminal `applied`, so nothing
    // re-dispatches and no new LLM conversation appears.
    let body_count_before = bodies.len();
    engine.run_live_reconcile_tick().await;
    sleep(Duration::from_millis(300)).await;
    assert_eq!(inbox_claim_state(&db_path, &report_key(REPORT1_ID)).0, "applied");
    assert_eq!(inbox_claim_state(&db_path, &report_key(REPORT2_ID)).0, "applied");
    assert_eq!(
        engine.pool().list_jobs(None, 20).unwrap().len(),
        1,
        "the live reconciler never re-dispatches a settled steer"
    );
    assert_eq!(llm.requests().len(), body_count_before, "no new LLM calls");
}

/// Shared fixture for the open-job-wait lease tests: one engine whose goal
/// job's own LLM turn blocks on a gate (so the job stays genuinely RUNNING
/// while a claimed report's dispatch waits on it), and a `job:{id}` working
/// plan whose unfinished step binds the reporting bot to that job.
struct OpenJobWaitFixture {
    engine: HubBotEngine,
    llm: MockHttpServer,
    db_path: std::path::PathBuf,
    _dir: TestTempDir,
    gate: Arc<(std::sync::Mutex<bool>, std::sync::Condvar)>,
    turn_in_flight: Arc<AtomicBool>,
}

impl OpenJobWaitFixture {
    /// `report_text` is the one report the mock answers immediately; every
    /// other work call (the goal job's own turn) blocks on the gate.
    async fn start(report_text: &'static str) -> Self {
        let (gate, turn_in_flight) = new_release_gate();
        let gate_for_handler = Arc::clone(&gate);
        let in_flight = Arc::clone(&turn_in_flight);
        let llm = MockHttpServer::start(move |request| {
            if request.body.contains("부탁받은 방향으로 가는지") {
                return (200, openai_response_text("{\"off_request\": false}"));
            }
            if request.body.contains(report_text) {
                return (200, openai_response_text("보고를 반영했습니다."));
            }
            in_flight.store(true, std::sync::atomic::Ordering::SeqCst);
            wait_for_gate_release(&gate_for_handler);
            (200, openai_response_text("목표 작업 1차 완료, 후속 보고 대기"))
        })
        .await;
        let llm_url = llm.url("/v1");
        let broker = MockHttpServer::start(move |request| {
            if request.path == "/api/hubbot/internal/context" {
                (
                    200,
                    json!({"config": test_config(&llm_url), "peers": []}),
                )
            } else {
                (200, json!({"ok": true, "message_id": 8_602}))
            }
        })
        .await;
        let dir = TestTempDir::new();
        let db_path = dir.path.join("open-job-wait.db");
        let client =
            Arc::new(BrokerClient::new(broker.base_url.clone(), "hub-token").expect("broker"));
        let mut engine = HubBotEngine::open(client, db_path.clone(), 2)
            .expect("open engine")
            .with_report_coalesce_ms(60_000);
        engine.record_turn_config(&test_config(&llm.base_url));
        // Fast wait polls: the renewal regression needs no wall-clock 5s
        // cycles (the production default stays 5s).
        engine.report_open_job_wait_ms = 150;
        Self {
            engine,
            llm,
            db_path,
            _dir: dir,
            gate,
            turn_in_flight,
        }
    }

    /// Whether the goal job's turn is blocked mid-LLM on the gate.
    fn turn_in_flight(&self) -> bool {
        self.turn_in_flight.load(std::sync::atomic::Ordering::SeqCst)
    }

    /// Release the goal job's blocked turn (and any other gate waiter).
    fn release_goal_turn(&self) {
        release_gate(&self.gate);
    }

    /// Spawn the goal job and wait until its turn is blocked mid-LLM, so
    /// the job row is genuinely RUNNING for the whole wait window.
    async fn spawn_running_goal_job(&self) -> HubBotJobRecord {
        let job = self
            .engine
            .spawn_background_job_with_config(
                HubBotJobInput::background(
                    "장기 목표",
                    "장기 실행 목표: 리스 갱신 검증 절차를 정리해줘",
                )
                .from_room("direct:hubbot")
                .requested_by("human"),
                test_config(&self.llm.base_url),
            )
            .expect("spawn goal job");
        timeout(Duration::from_secs(10), async {
            loop {
                if self.turn_in_flight() {
                    break;
                }
                sleep(Duration::from_millis(10)).await;
            }
        })
        .await
        .expect("goal job turn is blocked mid-LLM");
        job
    }

    /// Write the `job:{id}` plan binding `bot_id`'s unfinished step to the
    /// goal job, returning the plan (scope + instance) for dispatch.
    fn bind_plan_to_job(&self, job_id: i64, bot_id: &str) -> crate::jobs::WorkingPlan {
        let scope_key = format!("job:{job_id}");
        self.engine
            .pool()
            .write_working_plan(
                &scope_key,
                &WorkingPlanWrite {
                    goal: "리스 갱신 검증".to_owned(),
                    phase: "active".to_owned(),
                    blocked_reason: None,
                    steps: vec![
                        crate::jobs::WorkingPlanStep {
                            content: "1단계 절차 정리".to_owned(),
                            status: "completed".to_owned(),
                            owner_bot_id: None,
                            evidence: Some("정리 완료".to_owned()),
                        },
                        crate::jobs::WorkingPlanStep {
                            content: "2단계 리스 확인".to_owned(),
                            status: "in_progress".to_owned(),
                            owner_bot_id: Some(bot_id.to_owned()),
                            evidence: None,
                        },
                        crate::jobs::WorkingPlanStep {
                            content: "3단계 최종 마감".to_owned(),
                            status: "pending".to_owned(),
                            owner_bot_id: None,
                            evidence: None,
                        },
                    ],
                    facts: Vec::new(),
                    linked_mission_id: None,
                    clear: false,
                    expected_instance_id: None,
                    expected_revision: None,
                },
                &SecretRedactor::default(),
            )
            .expect("write binding plan")
            .expect("plan persisted")
    }

    /// Stage + manually claim one report row with a custom lease, returning
    /// (report input, report key, claim token, claim wall time in ms).
    fn stage_and_claim(
        &self,
        bot_id: &str,
        report_text: &str,
        report_message_id: i64,
        lease_ms: i64,
    ) -> (BotReportInput, String, String, i64) {
        let report = inbox_report_input(bot_id, report_text, report_message_id);
        let row = pending_report_inbox_row(bot_id, &report, None);
        assert!(matches!(
            self.engine
                .pool()
                .stage_pending_report(&row)
                .expect("stage report"),
            crate::jobs::StagePendingOutcome::Inserted(_)
        ));
        let now = chrono::Utc::now().timestamp_millis();
        let claimed = self
            .engine
            .pool()
            .claim_specific_pending_reports(std::slice::from_ref(&row.report_key), lease_ms, now)
            .expect("claim report");
        assert_eq!(claimed.len(), 1);
        (
            report,
            row.report_key.clone(),
            claimed[0].claim_token.clone(),
            now,
        )
    }

    fn llm_bodies(&self) -> Vec<String> {
        self.llm
            .requests()
            .into_iter()
            .map(|request| request.body)
            .collect()
    }
}

/// G1-B verdict fix 2 (lease renewal) — a dispatch waiting on a running
/// goal job RENEWS its claim lease on every wait cycle, so a lease whose
/// original TTL has long expired still blocks the 15s live reconciler from
/// re-claiming (and double-dispatching) the row. The report is applied
/// exactly once, on the SAME job, with no duplicate job rows.
#[tokio::test(flavor = "multi_thread", worker_threads = 12)]
async fn open_job_wait_renews_claim_lease_past_expiry_and_applies_exactly_once() {
    const REPORT_TEXT: &str = "리스 갱신 검증용 보고입니다";
    const REPORT_MESSAGE_ID: i64 = 8_601;
    let fixture = OpenJobWaitFixture::start(REPORT_TEXT).await;
    let goal = fixture.spawn_running_goal_job().await;
    let plan = fixture.bind_plan_to_job(goal.id, "worker-lease");
    // A 500ms claim lease: without renewal the reconciler would re-claim the
    // row well inside the wait window.
    let (report, report_key, claim_token, claimed_at_ms) = fixture
        .stage_and_claim("worker-lease", REPORT_TEXT, REPORT_MESSAGE_ID, 500);

    let mut input =
        bot_report_digestion_job_input("worker-lease", std::slice::from_ref(&report));
    input = input
        .with_inbox_report_keys(vec![report_key.clone()])
        .with_inbox_claim_tokens(HashMap::from([(
            report_key.clone(),
            claim_token.clone(),
        )]));
    let dispatch_engine = fixture.engine.clone();
    let scope_key = format!("job:{}", goal.id);
    let instance_id = plan.instance_id.clone();
    let reports = vec![report];
    let config = test_config(&fixture.llm.base_url);
    let dispatch = tokio::spawn(async move {
        dispatch_engine
            .dispatch_bot_report_for_open_job(
                goal.id,
                "worker-lease",
                &scope_key,
                &instance_id,
                0,
                &reports,
                input,
                config,
            )
            .await
    });

    // The lease is renewed past the ORIGINAL 500ms TTL: while the dispatch
    // waits, the row's lease deadline stays ~30s ahead.
    timeout(Duration::from_secs(5), async {
        loop {
            let (_, _, _, lease) = inbox_claim_state(&fixture.db_path, &report_key);
            if lease.is_some_and(|until| {
                until - chrono::Utc::now().timestamp_millis() > 20_000
            }) {
                break;
            }
            sleep(Duration::from_millis(20)).await;
        }
    })
    .await
    .expect("claim lease renewed past the original TTL");
    // Renewal ~20ms after the claim is not yet proof: sleep past the
    // ORIGINAL 500ms TTL (the 600ms guard from the claim) BEFORE probing
    // the reconciler, so only the RENEWED lease — never the stale original
    // claim — can still own the row when the live reconciler looks.
    while chrono::Utc::now().timestamp_millis() - claimed_at_ms <= 600 {
        sleep(Duration::from_millis(5)).await;
    }
    let observed_at = chrono::Utc::now().timestamp_millis();
    assert!(
        observed_at - claimed_at_ms > 600,
        "the original 500ms lease is long expired, so only renewal keeps the row owned"
    );
    // The 15s live reconciler CANNOT re-claim the row during the wait — the
    // exact double-dispatch hole from the verdict.
    assert!(
        fixture
            .engine
            .pool()
            .claim_pending_reports_for_drain(32, 30_000, observed_at)
            .expect("reconciler claim")
            .is_empty(),
        "the renewed lease must block the live reconciler's re-claim"
    );

    // Release the goal job: its turn settles, the dispatch's wait loop wakes
    // and the report is consumed by the SAME job — applied exactly once.
    fixture.release_goal_turn();
    let (dispatched_job, attached) = dispatch
        .await
        .expect("dispatch task joins")
        .expect("dispatch succeeds after the wait");
    assert!(attached, "the report resumed the SAME goal job");
    assert_eq!(dispatched_job.id, goal.id);
    wait_for_inbox_status(&fixture.db_path, &report_key, "applied", "report applied once")
        .await;
    assert_eq!(inbox_row_target(&fixture.db_path, &report_key), Some(goal.id));
    assert_eq!(
        fixture.engine.pool().list_jobs(None, 20).unwrap().len(),
        1,
        "the waited report never fragments into a duplicate job row"
    );
    assert_eq!(
        fresh_conversation_bodies_containing(&fixture.llm_bodies(), REPORT_TEXT).len(),
        1,
        "the report was digested exactly once across the whole wait"
    );
}

/// G1-B verdict fix 2 (lost lease abort) — when the claim is superseded
/// while the dispatch waits on the open job (renewal returns 0), the
/// dispatch aborts cleanly: no duplicate job is spawned, the newer
/// claimant's row is never released or retried by this dispatcher, and the
/// caller's exact-token release is a no-op on someone else's claim.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn lost_lease_during_open_job_wait_aborts_dispatch_without_duplicate_job() {
    const REPORT_TEXT: &str = "리스 상실 중단 검증용 보고입니다";
    const REPORT_MESSAGE_ID: i64 = 8_611;
    let fixture = OpenJobWaitFixture::start(REPORT_TEXT).await;
    let goal = fixture.spawn_running_goal_job().await;
    fixture.bind_plan_to_job(goal.id, "worker-lost");
    let (report, report_key, stale_token, _) = fixture
        .stage_and_claim("worker-lost", REPORT_TEXT, REPORT_MESSAGE_ID, 30_000);

    // Supersede the claim exactly like a newer live drainer would: the row
    // is re-claimed under a different token while our dispatch still holds
    // the stale one.
    {
        let conn = rusqlite::Connection::open(&fixture.db_path).expect("open db");
        conn.execute(
            "UPDATE hubbot_pending_report_inbox
             SET claim_token = 'newer-drainer-token', claim_lease_until_ms = ?,
                 updated_at_ms = ?
             WHERE report_key = ?",
            rusqlite::params![
                chrono::Utc::now().timestamp_millis() + 30_000,
                chrono::Utc::now().timestamp_millis(),
                report_key
            ],
        )
        .expect("supersede the claim token");
    }

    // The FULL dispatch path: renewal notices the lost lease and aborts.
    let failure = fixture
        .engine
        .dispatch_claimed_bot_reports(
            "worker-lost",
            vec![report],
            vec![InboxDispatchClaim {
                report_key: report_key.clone(),
                claim_token: stale_token.clone(),
            }],
            0,
            test_config(&fixture.llm.base_url),
        )
        .await
        .expect_err("a lost lease must abort the dispatch");
    assert!(
        failure.error.contains("stale inbox claim token"),
        "the abort must name the stale claim: {failure:?}"
    );

    // The caller's exact-token release is a benign no-op: the newer
    // claimant's row is untouched (never released, never retried here).
    fixture.engine.release_failed_dispatch_claims(failure, true);
    let (status, attempts, token, lease) = inbox_claim_state(&fixture.db_path, &report_key);
    assert_eq!(status, "pending");
    assert_eq!(token.as_deref(), Some("newer-drainer-token"));
    assert!(lease.is_some(), "the newer claimant's lease is untouched");
    assert_eq!(attempts, 1, "the superseded dispatch consumed no extra budget");
    assert_eq!(
        fixture.engine.pool().list_jobs(None, 20).unwrap().len(),
        1,
        "the aborted dispatch spawned ZERO duplicate job rows"
    );

    // Cleanup: release the blocked goal turn so the test's runtime winds down.
    fixture.release_goal_turn();
    timeout(Duration::from_secs(10), async {
        loop {
            if fixture
                .engine
                .pool()
                .get_job(goal.id)
                .unwrap()
                .is_some_and(|job| !matches!(job.status, HubBotJobStatus::Queued | HubBotJobStatus::Running))
            {
                break;
            }
            sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .expect("goal job settles after cleanup release");
}

/// G1-B verdict fix 4 — duplicate replays answer their EXACT status ACK
/// even when the coalesce buffer is completely full: the read-only durable
/// lookup runs BEFORE the capacity check, so an already-staged or settled
/// report can never be refused with a false 503 backpressure (which would
/// make the broker fall back to its raw relay and duplicate the answer).
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn duplicate_replays_answer_exact_status_even_with_full_coalesce_buffer() {
    const BASE_ID: i64 = 9_410;
    let fixture = InboxDrainFixture::start().await;
    fixture.recover_config();
    let engine = fixture.open_engine(60_000);
    engine.record_turn_config(&test_config(&fixture.llm.url("/v1")));
    let report_key = |id: i64| {
        crate::jobs::PendingReportInboxRow::report_key("worker-dupfull", id)
    };

    // Fill the per-bot buffer to exactly MAX_BUFFERED_PER_BOT.
    for idx in 1..=10 {
        let ack = engine
            .handle_bot_report(inbox_report_input(
                "worker-dupfull",
                &format!("가득 찬 버퍼 중복 검증 보고 #{idx}"),
                BASE_ID + idx,
            ))
            .await;
        assert!(ack.accepted && !ack.digested, "#{idx}: {ack:?}");
        assert_eq!(ack.status_code, 202);
    }

    // Replaying one of the ALREADY-STAGED ids under the full buffer: the
    // exact duplicate ACK (202 pending), never a 503.
    let pending = engine
        .handle_bot_report(inbox_report_input(
            "worker-dupfull",
            "중복 재전송 (pending 상태)",
            BASE_ID + 5,
        ))
        .await;
    assert!(
        pending.accepted && pending.staged && pending.duplicate && !pending.digested,
        "{pending:?}"
    );
    assert_eq!(pending.status_code, 202);
    assert_eq!(pending.status.as_deref(), Some("pending"));
    assert!(
        pending.reason.is_none(),
        "a duplicate replay is never backpressure: {pending:?}"
    );

    // A row already settled `applied`: 200 digested:true, still never 503.
    set_inbox_status(&fixture.db_path, &report_key(BASE_ID + 6), "applied");
    let applied = engine
        .handle_bot_report(inbox_report_input(
            "worker-dupfull",
            "중복 재전송 (applied 상태)",
            BASE_ID + 6,
        ))
        .await;
    assert!(
        applied.accepted && applied.staged && applied.duplicate && applied.digested,
        "{applied:?}"
    );
    assert_eq!(applied.status_code, 200);
    assert_eq!(applied.status.as_deref(), Some("applied"));

    // A row being consumed right now (`queued`): 202, not digested.
    set_inbox_status(&fixture.db_path, &report_key(BASE_ID + 7), "queued");
    let queued = engine
        .handle_bot_report(inbox_report_input(
            "worker-dupfull",
            "중복 재전송 (queued 상태)",
            BASE_ID + 7,
        ))
        .await;
    assert!(
        queued.accepted && queued.staged && queued.duplicate && !queued.digested,
        "{queued:?}"
    );
    assert_eq!(queued.status_code, 202);
    assert_eq!(queued.status.as_deref(), Some("queued"));

    // The replays never entered the RAM buffer (cap intact) and never
    // staged new rows or dispatched anything.
    {
        let buffers = lock_mutex(&engine.bot_report_coalesce);
        let state = buffers
            .get(&(
                "worker-dupfull".to_owned(),
                Some("direct:hubbot".to_owned()),
            ))
            .expect("buffered bot");
        assert_eq!(
            state.reports.len(),
            MAX_BUFFERED_PER_BOT,
            "duplicates must never grow the buffer past the cap"
        );
    }
    assert_eq!(
        engine.pool().drainable_pending_reports().unwrap().len(),
        8,
        "only the 8 still-`pending` rows are drainable (one `applied`, one `queued`)"
    );
    assert_eq!(
        inbox_row_count(&fixture.db_path),
        10,
        "duplicate replays stage nothing new: the 10 original rows are all still there"
    );
    assert!(fixture.bodies().is_empty(), "duplicates never dispatch LLM calls");
}

/// G1-B verdict fix 5 (hard coalesce bound) — the capacity re-check under
/// the SAME lock in `buffer_staged_report` makes MAX_BUFFERED_PER_BOT a hard
/// invariant: a report that passed the ingress check but lost the TOCTOU
/// race to a concurrent ingress does NOT push past the cap. The durably
/// staged row is deferred to the live drainer (202
/// `coalesce_deferred_to_drain`) and applied exactly once; the id-less
/// unstageable variant stays a fail-closed 503.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn coalesce_buffer_hard_cap_defers_staged_row_to_live_drain() {
    const BASE_ID: i64 = 9_450;
    const DEFERRED_TEXT: &str = "하드 캡 우회 검증 보고";
    let fixture = InboxDrainFixture::start().await;
    fixture.recover_config();
    let engine = fixture.open_engine(60_000);
    engine.record_turn_config(&test_config(&fixture.llm.url("/v1")));
    let coalesce_key = (
        "worker-toc".to_owned(),
        Some("direct:hubbot".to_owned()),
    );

    // Ten distinct trusted ids fill MAX_BUFFERED_PER_BOT for the bot.
    for idx in 1..=10 {
        let ack = engine
            .handle_bot_report(inbox_report_input(
                "worker-toc",
                &format!("하드 캡 검증 보고 #{idx}"),
                BASE_ID + idx,
            ))
            .await;
        assert!(ack.accepted && !ack.digested, "#{idx}: {ack:?}");
        assert_eq!(ack.status_code, 202);
    }

    // Simulate the TOCTOU race deterministically: this report already passed
    // the ingress capacity check and is durably staged, but the buffer is
    // now full — buffer_staged_report must NOT push past the cap.
    let report = inbox_report_input("worker-toc", DEFERRED_TEXT, BASE_ID + 11);
    let row = pending_report_inbox_row("worker-toc", &report, None);
    assert!(matches!(
        engine.pool().stage_pending_report(&row).expect("stage"),
        crate::jobs::StagePendingOutcome::Inserted(_)
    ));
    let ack = engine
        .buffer_staged_report(report, coalesce_key.clone(), Some(row.report_key.clone()))
        .await;
    assert!(
        ack.accepted && ack.staged && !ack.digested && !ack.duplicate,
        "{ack:?}"
    );
    assert_eq!(ack.status_code, 202);
    assert_eq!(ack.status.as_deref(), Some("pending"));
    assert_eq!(
        ack.reason.as_deref(),
        Some("coalesce_deferred_to_drain"),
        "the deferred row explains itself: {ack:?}"
    );
    {
        let buffers = lock_mutex(&engine.bot_report_coalesce);
        let state = buffers.get(&coalesce_key).expect("buffered bot");
        assert_eq!(
            state.reports.len(),
            MAX_BUFFERED_PER_BOT,
            "the hard buffer cap is never exceeded"
        );
    }

    // The id-less (unstageable) variant hitting the full buffer stays a
    // fail-closed 503: nothing durable backs it, so a false accepted:true
    // must never be acknowledged.
    let idless = BotReportInput {
        bot_id: "worker-toc".to_owned(),
        bot_name: "Bot worker-toc".to_owned(),
        text: "id 없는 하드 캡 우회 보고".to_owned(),
        report_message_id: None,
        attachments: Vec::new(),
        room_id: Some("direct:worker-toc".to_owned()),
        origin_room_id: Some("direct:hubbot".to_owned()),
        origin_room_resolved: true,
        origin_outreach_id: None,
        config: None,
    };
    let refused = engine
        .buffer_staged_report(idless, coalesce_key, None)
        .await;
    assert!(
        !refused.accepted && !refused.digested && !refused.staged,
        "{refused:?}"
    );
    assert_eq!(refused.status_code, 503);
    assert_eq!(refused.reason.as_deref(), Some("backpressure_capacity"));

    // The durably staged deferred row is picked up by the live drainer
    // (the deferral triggers it; the 15s reconciler is the safety net) and
    // applied exactly once.
    wait_for_inbox_status(
        &fixture.db_path,
        &row.report_key,
        "applied",
        "deferred row drains and applies",
    )
    .await;
    assert_eq!(
        fresh_conversation_bodies_containing(&fixture.bodies(), DEFERRED_TEXT).len(),
        1,
        "the deferred report was digested exactly once through the live drain"
    );
}


