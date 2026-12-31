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

