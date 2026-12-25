    // Restart recovery and `hubbot_tool_journal` coverage. Included inside
    // `engine::tests`, so it uses the private engine helpers directly.

    /// Seed one `running` job row left behind by a "previous process".
    fn seed_orphaned_job(db: &std::path::Path, kind: &str, recovery_attempts: i64) -> i64 {
        drop(WorkSessionPool::new(db, 1, |_| {}).expect("schema"));
        let conn = rusqlite::Connection::open(db).expect("open");
        conn.execute(
            "INSERT INTO hubbot_jobs
                (title, prompt, kind, source_room_id, status, created_at, started_at,
                 recovery_attempts, allow_safe_outreach)
             VALUES ('알림 전달', '디자인봇에게 마감 알림을 보내', ?1, 'grp:ops', 'running',
                     '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', ?2, 1)",
            rusqlite::params![kind, recovery_attempts],
        )
        .expect("seed job");
        conn.last_insert_rowid()
    }

    fn resume_broker_response(request_path: &str, llm_url: &str) -> (u16, Value) {
        if request_path == "/api/hubbot/internal/context" {
            (
                200,
                json!({
                    "config": test_config(llm_url),
                    "peers": [{
                        "id": "bot-design", "alias": "디자인봇",
                        "status": "online", "kind": "bot"
                    }],
                    "recent_messages": []
                }),
            )
        } else {
            (200, json!({"ok": true, "message_id": 11}))
        }
    }

    fn resume_send_args() -> Value {
        json!({"bot_id": "bot-design", "text": "마감 알림입니다"})
    }

    async fn resume_engine(broker_url: &str, db: &std::path::Path, llm_url: &str) -> HubBotEngine {
        let broker = Arc::new(BrokerClient::new(broker_url, "hub-token").expect("broker"));
        let engine = HubBotEngine::open(broker, db, 1).expect("engine");
        engine.record_turn_config(&test_config(llm_url));
        engine
    }

    #[tokio::test]
    async fn resumed_job_never_retries_unknown_call_and_asks_ceo() {
        let dir = TestTempDir::new();
        let db = dir.path.join("jobs.db");
        let job_id = seed_orphaned_job(&db, "background", 0);
        let action = parse_tool_call("send_message_to_bot", &resume_send_args()).expect("action");
        {
            // The previous process died between `begin` and `finish`.
            let conn = rusqlite::Connection::open(&db).expect("open");
            conn.execute(
                "INSERT INTO hubbot_tool_journal
                 VALUES (?1, 1, 'send_message_to_bot', ?2, 'started', NULL, 1, 1)",
                rusqlite::params![
                    job_id,
                    crate::tool_journal::args_hash(&serde_json::to_value(&action).unwrap())
                ],
            )
            .expect("seed journal");
        }
        let llm_calls = Arc::new(AtomicUsize::new(0));
        let llm = {
            let llm_calls = Arc::clone(&llm_calls);
            MockHttpServer::start(move |_| {
                if llm_calls.fetch_add(1, Ordering::SeqCst) == 0 {
                    (
                        200,
                        openai_response_tool(&[("send_message_to_bot", resume_send_args())]),
                    )
                } else {
                    (200, openai_response_text("확인 대기 중입니다."))
                }
            })
            .await
        };
        let llm_url = llm.url("/v1");
        let broker = {
            let llm_url = llm_url.clone();
            MockHttpServer::start(move |request| resume_broker_response(&request.path, &llm_url))
                .await
        };
        let engine = resume_engine(&broker.base_url, &db, &llm_url).await;

        assert_eq!(engine.resume_recovered_jobs().expect("resume"), 1);
        let job = wait_for_terminal_job(&engine, job_id).await;

        let sends = broker
            .requests()
            .iter()
            .filter(|request| request.path == "/api/messages")
            .count();
        assert_eq!(sends, 0, "unknown-outcome send must never be retried");
        let summary = job.result_summary.clone().unwrap_or_default();
        assert!(summary.contains("확인해 주세요"), "{job:?}");
        assert!(summary.contains("send_message_to_bot"), "{job:?}");
        let requests = llm.requests();
        assert!(requests[0].body.contains("[재개된 작업 맥락]"));
        assert!(requests[1].body.contains("unknown_in_flight"));
    }

    #[tokio::test]
    async fn recovery_over_budget_fails_job_and_alerts_ceo_once() {
        let dir = TestTempDir::new();
        let db = dir.path.join("jobs.db");
        let job_id = seed_orphaned_job(
            &db,
            "background",
            crate::jobs::DEFAULT_MAX_RECOVERY_ATTEMPTS,
        );
        let broker =
            MockHttpServer::start(|request| resume_broker_response(&request.path, "")).await;
        let engine = resume_engine(&broker.base_url, &db, "http://127.0.0.1:1/v1").await;
        engine.pool().recover_interrupted_jobs().expect("recover");

        let job = engine.pool().get_job(job_id).unwrap().unwrap();
        assert_eq!(job.status, HubBotJobStatus::Failed);
        assert_eq!(
            job.error.as_deref(),
            Some(crate::jobs::RESTART_BUDGET_EXHAUSTED_ERROR)
        );
        assert_eq!(engine.resume_recovered_jobs().expect("alerts"), 0);
        for _ in 0..200 {
            if engine.pool().pending_recovery_alerts().unwrap().is_empty() {
                break;
            }
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
        assert!(engine.pool().pending_recovery_alerts().unwrap().is_empty());
        let alerts = broker
            .requests()
            .iter()
            .filter(|request| request.body.contains("복구 한도"))
            .map(|request| request.body.clone())
            .collect::<Vec<_>>();
        assert_eq!(alerts.len(), 1, "{alerts:?}");
        assert!(alerts[0].contains("grp:ops"), "{alerts:?}");
    }

    #[tokio::test]
    async fn detached_turn_is_never_requeued_after_restart() {
        let dir = TestTempDir::new();
        let db = dir.path.join("jobs.db");
        let job_id = seed_orphaned_job(&db, "detached_turn", 0);
        let pool = WorkSessionPool::new(&db, 1, |_| {}).expect("pool");

        let job = pool.get_job(job_id).unwrap().unwrap();
        assert_eq!(job.status, HubBotJobStatus::Failed);
        assert_eq!(pool.recovery_attempts(job_id).unwrap(), 0);
        assert!(pool.resumable_jobs().unwrap().is_empty());
        assert!(pool.pending_recovery_alerts().unwrap().is_empty());
    }

    #[test]
    fn journal_replays_success_allows_failed_retry_and_halts_unknown() {
        use crate::tool_journal::{JobJournal, JournalDecision};

        let dir = TestTempDir::new();
        let pool = WorkSessionPool::new(dir.path.join("jobs.db"), 1, |_| {}).expect("pool");
        let a = json!({"bot_id": "a", "text": "x"});
        let b = json!({"text": "y", "bot_id": "b"});

        let mut first = JobJournal::new(pool.clone(), 7);
        let mut begin = |args: &Value| first.begin_side_effect_call("send", args).unwrap();
        assert_eq!(begin(&a), JournalDecision::Execute { seq: 1 });
        first.finish_side_effect_call("send", &a, 1, true, "{}").unwrap();
        let mut begin = |args: &Value| first.begin_side_effect_call("send", args).unwrap();
        assert_eq!(begin(&b), JournalDecision::Execute { seq: 1 });
        first.finish_side_effect_call("send", &b, 1, false, "{}").unwrap();

        // Re-run: success replays (key order is irrelevant), failure retries,
        // and a second identical call is a new ordinal.
        let mut second = JobJournal::new(pool.clone(), 7);
        let reordered = json!({"text": "x", "bot_id": "a"});
        assert_eq!(
            second.begin_side_effect_call("send", &reordered).unwrap(),
            JournalDecision::Replay {
                seq: 1,
                result_json: Some("{}".to_owned())
            }
        );
        assert_eq!(
            second.begin_side_effect_call("send", &b).unwrap(),
            JournalDecision::Execute { seq: 1 }
        );
        // `b` is now unresolved: any further call of this tool halts, even
        // with reworded arguments.
        assert!(matches!(
            second.begin_side_effect_call("send", &a).unwrap(),
            JournalDecision::UnknownInFlight { .. }
        ));
        assert!(matches!(
            second
                .begin_side_effect_call("send", &json!({"bot_id": "b", "text": "reworded"}))
                .unwrap(),
            JournalDecision::UnknownInFlight { .. }
        ));
    }
