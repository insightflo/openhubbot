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

    #[tokio::test]
    async fn outbound_failures_retry_only_when_nothing_was_sent() {
        use crate::tool_journal::{JobJournal, JournalDecision, run_journaled};

        let dir = TestTempDir::new();
        let pool = WorkSessionPool::new(dir.path.join("jobs.db"), 1, |_| {}).expect("pool");
        let redactor = secret_redactor_for_config(&HubBotConfig::default());
        let broadcast = parse_tool_call(
            "broadcast_message",
            &json!({"text": "공지", "bot_ids": ["a", "b"]}),
        )
        .expect("action");
        let args = serde_json::to_value(&broadcast).expect("args");
        let delivered = json!([{"to_id": "a", "message_id": 1}]);
        let failed = |error: &str| json!([{"to_id": "b", "error": error}]);
        let rejected = "broker returned HTTP 400: missing recipient";
        let broker_error = json!({"error": "broker_error"});
        let cases: [(&str, Value, &str, bool); 7] = [
            (
                "partial delivery",
                json!({"deliveries": delivered, "failures": failed(rejected)}),
                "1명 전송 성공, 1명 전송 실패",
                false,
            ),
            (
                "gateway error",
                json!({"deliveries": [], "failures": failed("broker returned HTTP 502: x")}),
                "0명 전송 성공, 1명 전송 실패",
                false,
            ),
            (
                "timeout",
                broker_error.clone(),
                "전송 실행 실패: broker request failed: timed out",
                false,
            ),
            (
                "request timeout status",
                broker_error.clone(),
                "전송 실행 실패: broker returned HTTP 408: x",
                false,
            ),
            (
                "validation",
                json!({"deliveries": [], "failures": failed(rejected)}),
                "0명 전송 성공, 1명 전송 실패",
                true,
            ),
            (
                "4xx",
                broker_error,
                "전송 실행 실패: broker returned HTTP 404: peer not found",
                true,
            ),
            ("missing recipient", Value::Null, "수신 봇이 없습니다.", true),
        ];
        for (job_id, (name, data, message, retryable)) in (1..).zip(cases) {
            let mut first = JobJournal::new(pool.clone(), job_id);
            let result = ActionExecutionResult {
                ok: false,
                message: message.to_owned(),
                data,
            };
            run_journaled(Some(&mut first), &broadcast, &redactor, async { result }).await;

            let mut resumed = JobJournal::new(pool.clone(), job_id);
            let decision = resumed
                .begin_side_effect_call("broadcast_message", &args)
                .expect("begin");
            if retryable {
                assert_eq!(decision, JournalDecision::Execute { seq: 1 }, "{name}");
            } else {
                assert!(
                    matches!(decision, JournalDecision::UnknownInFlight { .. }),
                    "{name}: {decision:?}"
                );
            }
        }
    }

    #[test]
    fn unresolved_send_halts_every_outbound_messaging_tool() {
        use crate::tool_journal::{JobJournal, JournalDecision};

        let dir = TestTempDir::new();
        let pool = WorkSessionPool::new(dir.path.join("jobs.db"), 1, |_| {}).expect("pool");
        let args = json!({"bot_id": "a", "text": "x"});
        let mut first = JobJournal::new(pool.clone(), 7);
        first
            .begin_side_effect_call("send_message_to_bot", &args)
            .expect("begin");

        let mut resumed = JobJournal::new(pool, 7);
        for tool in ["broadcast_message", "ask_bot_status", "send_message_to_bot"] {
            assert!(
                matches!(
                    resumed.begin_side_effect_call(tool, &args).expect("begin"),
                    JournalDecision::UnknownInFlight { .. }
                ),
                "{tool}"
            );
        }
        assert_eq!(
            resumed
                .begin_side_effect_call("create_task", &args)
                .expect("begin"),
            JournalDecision::Execute { seq: 1 }
        );
    }

    /// Run one failing `broker_error`-shaped call, then report what a resumed
    /// run of the same call is told to do.
    async fn resumed_decision_after_broker_error(
        pool: &WorkSessionPool,
        job_id: i64,
        action: &HubBotAction,
        error: crate::broker_client::BrokerError,
    ) -> crate::tool_journal::JournalDecision {
        use crate::tool_journal::{JobJournal, run_journaled};

        let redactor = secret_redactor_for_config(&HubBotConfig::default());
        let result = ActionExecutionResult {
            ok: false,
            message: format!("도구 실행 실패: {error}"),
            data: json!({"error": crate::tools::BROKER_ERROR_RESULT_MARKER}),
        };
        let mut first = JobJournal::new(pool.clone(), job_id);
        run_journaled(Some(&mut first), action, &redactor, async { result }).await;
        JobJournal::new(pool.clone(), job_id)
            .begin_side_effect_call(
                action.tool_name(),
                &serde_json::to_value(action).expect("args"),
            )
            .expect("begin")
    }

    fn create_task_action() -> HubBotAction {
        parse_tool_call(
            "create_and_assign_task",
            &json!({"title": "보고서 작성", "bot_id": "bot-design"}),
        )
        .expect("action")
    }

    fn upsert_schedule_action() -> HubBotAction {
        parse_tool_call(
            "upsert_bot_schedule",
            &json!({
                "bot_id": "bot-design",
                "theme": "ops",
                "title": "마감 점검",
                "why": "마감 확인",
                "scheduled_at": "2026-01-02T00:00:00Z"
            }),
        )
        .expect("action")
    }

    #[tokio::test]
    async fn ambiguous_creation_failures_are_never_retried() {
        use crate::broker_client::BrokerError;
        use crate::tool_journal::JournalDecision;

        let dir = TestTempDir::new();
        let pool = WorkSessionPool::new(dir.path.join("jobs.db"), 1, |_| {}).expect("pool");
        let status = |status| BrokerError::Status {
            status,
            body: "x".to_owned(),
        };
        let create = create_task_action();
        let cases = [
            (&create, BrokerError::Transport("timed out".to_owned())),
            (&create, BrokerError::Decode("malformed".to_owned())),
            (&create, status(502)),
            (&create, status(408)),
            (&create, status(499)),
            (&upsert_schedule_action(), status(503)),
        ];
        for (job_id, (action, error)) in (1..).zip(cases) {
            let name = format!("{}: {error}", action.tool_name());
            let decision = resumed_decision_after_broker_error(&pool, job_id, action, error).await;
            assert!(
                matches!(decision, JournalDecision::UnknownInFlight { .. }),
                "{name}: {decision:?}"
            );
            assert_eq!(pool.tool_journal_entries(job_id).unwrap()[0].status, "started");
        }
    }

    #[tokio::test]
    async fn rejected_creation_stays_retryable() {
        use crate::broker_client::BrokerError;
        use crate::tool_journal::JournalDecision;

        let dir = TestTempDir::new();
        let pool = WorkSessionPool::new(dir.path.join("jobs.db"), 1, |_| {}).expect("pool");
        let rejected = BrokerError::Status {
            status: 400,
            body: "title required".to_owned(),
        };
        let action = create_task_action();
        let decision = resumed_decision_after_broker_error(&pool, 1, &action, rejected).await;
        assert_eq!(decision, JournalDecision::Execute { seq: 1 });
    }

    #[tokio::test]
    async fn unresolved_creation_does_not_halt_other_creation_tools() {
        use crate::broker_client::BrokerError;
        use crate::tool_journal::{JobJournal, JournalDecision};

        let dir = TestTempDir::new();
        let pool = WorkSessionPool::new(dir.path.join("jobs.db"), 1, |_| {}).expect("pool");
        let timeout = BrokerError::Transport("timed out".to_owned());
        let create = create_task_action();
        let decision = resumed_decision_after_broker_error(&pool, 1, &create, timeout).await;
        assert!(matches!(decision, JournalDecision::UnknownInFlight { .. }));

        let upsert = upsert_schedule_action();
        assert_eq!(
            JobJournal::new(pool, 1)
                .begin_side_effect_call(
                    upsert.tool_name(),
                    &serde_json::to_value(&upsert).expect("args"),
                )
                .expect("begin"),
            JournalDecision::Execute { seq: 1 }
        );
    }

    /// A broker that redacts credentials, like the real one.
    async fn redacting_broker() -> MockHttpServer {
        MockHttpServer::start(|request| {
            let (status, mut body) = resume_broker_response(&request.path, "http://127.0.0.1:1/v1");
            if let Some(config) = body.get_mut("config") {
                config["api_key"] = json!("");
                config["oauth_token"] = json!("");
                config["provider"] = json!("openai");
            }
            (status, body)
        })
        .await
    }

    #[tokio::test]
    async fn resume_waits_for_credentials_without_polling_or_burning_budget() {
        let dir = TestTempDir::new();
        let db = dir.path.join("jobs.db");
        let job_id = seed_orphaned_job(&db, "background", 0);
        let llm = MockHttpServer::start(|_| (200, openai_response_text("완료"))).await;
        let broker = redacting_broker().await;
        let client = Arc::new(BrokerClient::new(&broker.base_url, "hub-token").expect("broker"));
        let engine = HubBotEngine::open(client, &db, 1).expect("engine");

        assert_eq!(engine.resume_recovered_jobs().expect("resume"), 1);
        tokio::time::sleep(Duration::from_millis(2_500)).await;
        let context_calls = broker
            .requests()
            .iter()
            .filter(|request| request.path == "/api/hubbot/internal/context")
            .count();
        assert_eq!(context_calls, 1);
        assert_eq!(engine.pool().recovery_attempts(job_id).unwrap(), 0);

        engine.record_turn_config(&test_config(&llm.url("/v1")));
        wait_for_terminal_job(&engine, job_id).await;
        assert_eq!(engine.pool().recovery_attempts(job_id).unwrap(), 1);
    }

    #[test]
    fn only_local_or_free_configs_count_as_keyless() {
        let config = |provider: &str, model: &str, base_url: &str| HubBotConfig {
            provider: provider.to_owned(),
            model: model.to_owned(),
            base_url: base_url.to_owned(),
            ..HubBotConfig::default()
        };
        assert!(is_keyless_config(&config("ollama", "llama3", "")));
        assert!(is_keyless_config(&config("opencode", "big-pickle", "")));
        assert!(!is_keyless_config(&config("openai", "gpt-5", "")));
        assert!(!is_keyless_config(&config(
            "openai-compat",
            "m",
            "https://llm.example.com/v1"
        )));

        for loopback in [
            "http://localhost:11434/v1",
            "http://localhost.:11434/v1",
            "http://127.0.0.1:8080",
            "http://[::1]:11434/v1",
            "http://LOCALHOST:11434/v1",
            "http://sub.localhost:11434/v1",
        ] {
            assert!(
                is_keyless_config(&config("openai-compat", "m", loopback)),
                "expected loopback URL to be keyless: {loopback}"
            );
        }

        for non_loopback in [
            "http://localhost.attacker.example/v1",
            "https://attacker.example?ref=http://127.0.0.1",
            "https://evil.com/?next=http://localhost",
            "http://127.0.0.1.nip.io/v1",
            "http://localhost@attacker.example/v1",
            "http://127.0.0.1@attacker.example/v1",
            "http://.localhost/v1",
            "http://..localhost/v1",
            "http://[::ffff:127.0.0.1]:11434/v1",
            "file://localhost/v1",
        ] {
            assert!(
                !is_keyless_config(&config("openai-compat", "m", non_loopback)),
                "expected lookalike/remote URL to be rejected as keyless: {non_loopback}"
            );
        }
    }

    #[tokio::test]
    async fn first_run_ambiguous_send_surfaces_notice_even_on_silent_reply() {
        let dir = TestTempDir::new();
        let db = dir.path.join("jobs.db");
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
                    (200, openai_response_text("[SILENT]"))
                }
            })
            .await
        };
        let llm_url = llm.url("/v1");
        let broker = {
            let llm_url = llm_url.clone();
            MockHttpServer::start(move |request| {
                if request.path == "/api/messages" {
                    (502, json!({"error": "upstream gateway failed"}))
                } else {
                    resume_broker_response(&request.path, &llm_url)
                }
            })
            .await
        };
        let engine = resume_engine(&broker.base_url, &db, &llm_url).await;
        let input = HubBotJobInput::background("알림 전달", "디자인봇에게 마감 알림을 보내")
            .allowing_safe_outreach(true)
            .from_room("grp:ops");
        let queued = engine
            .spawn_background_job_with_config(input, test_config(&llm_url))
            .expect("enqueue");
        let job = wait_for_terminal_job(&engine, queued.id).await;

        assert_eq!(engine.pool().recovery_attempts(queued.id).unwrap(), 0);
        assert_eq!(
            engine.pool().tool_journal_entries(queued.id).unwrap()[0].status,
            "started"
        );
        let summary = job.result_summary.clone().unwrap_or_default();
        assert!(summary.contains("send_message_to_bot"), "{job:?}");
        assert!(summary.contains("확인해 주세요"), "{job:?}");
        assert!(!is_silent_digest_result(&job), "{job:?}");
    }

    #[tokio::test]
    async fn first_run_does_not_duplicate_existing_unknown_outcome_notice() {
        let dir = TestTempDir::new();
        let db = dir.path.join("jobs.db");
        let existing_notice = unknown_outcome_notice(&[crate::tool_journal::JournalEntry {
            tool_name: "send_message_to_bot".to_owned(),
            seq: 1,
            status: "started".to_owned(),
            result_json: None,
        }])
        .expect("notice");
        let reply = format!("진행 보류\n\n{existing_notice}");
        let llm_calls = Arc::new(AtomicUsize::new(0));
        let llm = {
            let llm_calls = Arc::clone(&llm_calls);
            let reply = reply.clone();
            MockHttpServer::start(move |_| {
                if llm_calls.fetch_add(1, Ordering::SeqCst) == 0 {
                    (
                        200,
                        openai_response_tool(&[("send_message_to_bot", resume_send_args())]),
                    )
                } else {
                    (200, openai_response_text(&reply))
                }
            })
            .await
        };
        let llm_url = llm.url("/v1");
        let broker = {
            let llm_url = llm_url.clone();
            MockHttpServer::start(move |request| {
                if request.path == "/api/messages" {
                    (502, json!({"error": "upstream gateway failed"}))
                } else {
                    resume_broker_response(&request.path, &llm_url)
                }
            })
            .await
        };
        let engine = resume_engine(&broker.base_url, &db, &llm_url).await;
        let input = HubBotJobInput::background("알림 전달", "디자인봇에게 마감 알림을 보내")
            .allowing_safe_outreach(true)
            .from_room("grp:ops");
        let queued = engine
            .spawn_background_job_with_config(input, test_config(&llm_url))
            .expect("enqueue");
        let job = wait_for_terminal_job(&engine, queued.id).await;

        assert_eq!(engine.pool().recovery_attempts(queued.id).unwrap(), 0);
        assert_eq!(
            engine.pool().tool_journal_entries(queued.id).unwrap()[0].status,
            "started"
        );
        let summary = job.result_summary.clone().unwrap_or_default();
        assert_eq!(summary.matches("확인 요청").count(), 1, "{summary}");
    }

    #[tokio::test]
    async fn first_run_transient_error_on_list_reports_stays_silent() {
        let dir = TestTempDir::new();
        let db = dir.path.join("jobs.db");
        let llm_calls = Arc::new(AtomicUsize::new(0));
        let llm = {
            let llm_calls = Arc::clone(&llm_calls);
            MockHttpServer::start(move |_| {
                if llm_calls.fetch_add(1, Ordering::SeqCst) == 0 {
                    (200, openai_response_tool(&[("list_reports", json!({}))]))
                } else {
                    (200, openai_response_text("[SILENT]"))
                }
            })
            .await
        };
        let llm_url = llm.url("/v1");
        let broker = {
            let llm_url = llm_url.clone();
            MockHttpServer::start(move |request| {
                if request.path.starts_with("/api/hubbot/reports") {
                    (502, json!({"error": "upstream gateway failed"}))
                } else {
                    resume_broker_response(&request.path, &llm_url)
                }
            })
            .await
        };
        let engine = resume_engine(&broker.base_url, &db, &llm_url).await;
        let input = HubBotJobInput::background("보고서 확인", "새 보고서가 없으면 조용히 종료")
            .allowing_safe_outreach(true)
            .from_room("grp:ops");
        let queued = engine
            .spawn_background_job_with_config(input, test_config(&llm_url))
            .expect("enqueue");
        let job = wait_for_terminal_job(&engine, queued.id).await;

        assert_eq!(engine.pool().recovery_attempts(queued.id).unwrap(), 0);
        assert!(
            engine
                .pool()
                .tool_journal_entries(queued.id)
                .unwrap()
                .is_empty(),
            "read-only list_reports must never be journaled"
        );
        assert_eq!(job.result_summary.as_deref(), Some("[SILENT]"));
        assert!(is_silent_digest_result(&job));
    }

    #[test]
    fn apply_unknown_outcome_notice_handles_empty_ok_and_err_without_duplication() {
        let notice = "⚠️ 확인 요청: 테스트".to_owned();
        assert_eq!(
            apply_unknown_outcome_notice(Ok(String::new()), Some(notice.clone())),
            Ok(notice.clone())
        );
        assert_eq!(
            apply_unknown_outcome_notice(Ok("   \n".to_owned()), Some(notice.clone())),
            Ok(notice.clone())
        );
        assert_eq!(
            apply_unknown_outcome_notice(Ok("[SILENT]".to_owned()), Some(notice.clone())),
            Ok(notice.clone())
        );
        assert_eq!(
            apply_unknown_outcome_notice(Err("모델 실패".to_owned()), Some(notice.clone())),
            Err(format!("모델 실패\n\n{notice}"))
        );
        let already = format!("모델 실패\n\n{notice}");
        assert_eq!(
            apply_unknown_outcome_notice(Err(already.clone()), Some(notice)),
            Err(already)
        );
    }

    #[tokio::test]
    async fn clean_first_run_silent_reply_stays_silent() {
        let dir = TestTempDir::new();
        let db = dir.path.join("jobs.db");
        let llm = MockHttpServer::start(|_| (200, openai_response_text("[SILENT]"))).await;
        let llm_url = llm.url("/v1");
        let broker = {
            let llm_url = llm_url.clone();
            MockHttpServer::start(move |request| resume_broker_response(&request.path, &llm_url))
                .await
        };
        let engine = resume_engine(&broker.base_url, &db, &llm_url).await;
        let input = HubBotJobInput::background("점검", "별일 없으면 조용히 종료")
            .allowing_safe_outreach(true)
            .from_room("grp:ops");
        let queued = engine
            .spawn_background_job_with_config(input, test_config(&llm_url))
            .expect("enqueue");
        let job = wait_for_terminal_job(&engine, queued.id).await;

        assert_eq!(engine.pool().recovery_attempts(queued.id).unwrap(), 0);
        assert!(engine.pool().tool_journal_entries(queued.id).unwrap().is_empty());
        assert_eq!(job.result_summary.as_deref(), Some("[SILENT]"));
        assert!(is_silent_digest_result(&job));
    }
