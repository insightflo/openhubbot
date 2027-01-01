    // Deterministic coverage for routine deadline-aware Anthropic-safe final
    // synthesis and in-turn read-only tool call deduplication + mutation
    // invalidation. Included inside `engine::tests`.

    async fn start_delayed_llm_server(
        responses: Vec<(Duration, Value)>,
    ) -> (
        String,
        Arc<Mutex<Vec<Value>>>,
        tokio::task::JoinHandle<()>,
    ) {
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        use tokio::net::TcpListener;

        let listener = TcpListener::bind("127.0.0.1:0")
            .await
            .expect("bind delayed llm listener");
        let addr = listener.local_addr().expect("delayed llm addr");
        let recorded = Arc::new(Mutex::new(Vec::<Value>::new()));
        let recorded_server = Arc::clone(&recorded);
        let responses = Arc::new(responses);
        let index = Arc::new(AtomicUsize::new(0));

        let task = tokio::spawn(async move {
            loop {
                let Ok((mut socket, _)) = listener.accept().await else {
                    continue;
                };
                let recorded_conn = Arc::clone(&recorded_server);
                let responses_conn = Arc::clone(&responses);
                let index_conn = Arc::clone(&index);
                tokio::spawn(async move {
                    let mut raw = Vec::<u8>::new();
                    let mut buf = [0_u8; 8192];
                    let body_bytes = loop {
                        let read = socket.read(&mut buf).await.unwrap_or(0);
                        if read == 0 {
                            return;
                        }
                        raw.extend_from_slice(&buf[..read]);
                        let Some(end) = raw.windows(4).position(|window| window == b"\r\n\r\n")
                        else {
                            continue;
                        };
                        let head = String::from_utf8_lossy(&raw[..end]);
                        let content_length = head
                            .lines()
                            .find_map(|line| {
                                let (name, value) = line.split_once(':')?;
                                name.trim()
                                    .eq_ignore_ascii_case("content-length")
                                    .then(|| value.trim().parse::<usize>().unwrap_or(0))
                            })
                            .unwrap_or(0);
                        if raw.len() >= end + 4 + content_length {
                            break raw[end + 4..end + 4 + content_length].to_vec();
                        }
                    };
                    if let Ok(parsed) = serde_json::from_slice::<Value>(&body_bytes) {
                        recorded_conn
                            .lock()
                            .unwrap_or_else(|error| error.into_inner())
                            .push(parsed);
                    }
                    let step = index_conn.fetch_add(1, Ordering::SeqCst);
                    let (delay, payload) = responses_conn
                        .get(step)
                        .or_else(|| responses_conn.last())
                        .cloned()
                        .unwrap_or_else(|| (Duration::ZERO, json!({})));
                    if !delay.is_zero() {
                        sleep(delay).await;
                    }
                    let body = serde_json::to_string(&payload).expect("serialize mock llm body");
                    let wire = format!(
                        "HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ncontent-length: {}\r\nconnection: close\r\n\r\n{}",
                        body.len(),
                        body
                    );
                    let _ = socket.write_all(wire.as_bytes()).await;
                    let _ = socket.shutdown().await;
                });
            }
        });

        (format!("http://{addr}"), recorded, task)
    }

    fn anthropic_mock_response(content: Value, stop_reason: &str) -> Value {
        json!({
            "id": "msg_routine_deadline",
            "type": "message",
            "role": "assistant",
            "model": "claude-sonnet-4-6",
            "content": content,
            "stop_reason": stop_reason,
            "usage": {"input_tokens": 12, "output_tokens": 6}
        })
    }

    fn assert_anthropic_wire_has_no_tool_blocks(payload: &Value) {
        assert!(
            payload.get("tools").is_none()
                || payload["tools"].as_array().is_some_and(Vec::is_empty),
            "synthesis round must omit/empty tools: {payload}"
        );
        let messages = payload["messages"]
            .as_array()
            .expect("anthropic request messages array");
        for message in messages {
            assert_ne!(
                message["role"].as_str(),
                Some("tool"),
                "wire messages must not contain tool role: {payload}"
            );
            assert!(
                message.get("tool_calls").is_none(),
                "wire messages must not contain tool_calls: {payload}"
            );
            if let Some(blocks) = message["content"].as_array() {
                for block in blocks {
                    let block_type = block["type"].as_str().unwrap_or("");
                    assert_ne!(
                        block_type, "tool_use",
                        "Anthropic synthesis request must contain zero tool_use blocks: {payload}"
                    );
                    assert_ne!(
                        block_type, "tool_result",
                        "Anthropic synthesis request must contain zero tool_result blocks: {payload}"
                    );
                }
            }
        }
    }

    #[test]
    fn routine_synthesis_reserve_scaling_and_evidence_truncation_contract() {
        assert_eq!(routine_synthesis_reserve_ms(290_000), 65_000);
        assert_eq!(routine_synthesis_reserve_ms(400_000), 65_000);
        assert_eq!(routine_synthesis_reserve_ms(120), 30);
        assert_eq!(routine_synthesis_reserve_ms(600), 150);

        let base = vec![
            LlmMessage::system("system instructions"),
            LlmMessage::user("morning briefing"),
            LlmMessage::assistant_tool_calls(
                "stray",
                vec![LlmToolCall {
                    id: "call_1".to_owned(),
                    name: "list_tasks".to_owned(),
                    arguments: json!({}),
                }],
            ),
            LlmMessage::tool_results(vec![LlmToolResult {
                call_id: "call_1".to_owned(),
                tool_name: "list_tasks".to_owned(),
                content: "stray tool result".to_owned(),
                is_error: false,
            }]),
        ];
        let huge_evidence: Vec<RoutineToolEvidence> = (0..10)
            .map(|idx| RoutineToolEvidence {
                tool_name: format!("list_tasks_{idx}"),
                is_error: false,
                content: "가".repeat(5_000),
            })
            .collect();

        let synth = build_routine_synthesis_messages(
            &base,
            &huge_evidence,
            ROUTINE_DEADLINE_WRAP_UP_INSTRUCTION,
        );
        assert_eq!(synth.len(), 3, "system + user + flattened evidence user");
        for message in &synth {
            assert!(matches!(message.role, LlmRole::System | LlmRole::User));
            assert!(message.tool_calls.is_empty());
            assert!(message.tool_results.is_empty());
        }
        let final_user = &synth[2].content;
        assert!(final_user.contains("list_tasks_0"));
        assert!(final_user.contains(ROUTINE_DEADLINE_WRAP_UP_INSTRUCTION));
        assert!(final_user.contains("생략됨"));
        assert!(
            final_user.chars().count() <= ROUTINE_SYNTHESIS_EVIDENCE_MAX_CHARS + 512,
            "evidence payload must stay bounded: {} chars",
            final_user.chars().count()
        );
    }

    #[tokio::test]
    async fn routine_enters_synthesis_only_mode_before_deadline_and_omits_tool_blocks() {
        // Budget = 600ms -> synthesis_reserve_ms = 150ms.
        // Round 0 sleeps 480ms and returns an Anthropic `tool_use` block for
        // `list_tasks`, leaving ~120ms <= 150ms when round 1 starts.
        // Round 1 must enter deadline-aware synthesis-only mode with empty
        // `tools` and ZERO `tool_use` / `tool_result` blocks on `/v1/messages`.
        let (llm_base, recorded_requests, llm_task) = start_delayed_llm_server(vec![
            (
                Duration::from_millis(480),
                anthropic_mock_response(
                    json!([{
                        "type": "tool_use",
                        "id": "toolu_deadline_01",
                        "name": "list_tasks",
                        "input": {}
                    }]),
                    "tool_use",
                ),
            ),
            (
                Duration::ZERO,
                anthropic_mock_response(
                    json!([{
                        "type": "text",
                        "text": "아침 비서 브리핑: 진행 중 업무 1건(배포 점검) 정상 확인."
                    }]),
                    "end_turn",
                ),
            ),
        ])
        .await;

        let broker = MockHttpServer::start(|request| {
            if request.path == "/api/hubbot/internal/context" {
                (200, json!({"config": {}, "peers": [], "tasks": []}))
            } else if request.method == "GET" && request.path.starts_with("/api/tasks") {
                (
                    200,
                    json!({
                        "tasks": [{"id": 101, "title": "배포 점검", "status": "in_progress"}],
                        "counts": {"in_progress": 1}
                    }),
                )
            } else if request.path == "/api/hubbot/internal/post" {
                (200, json!({"ok": true, "message_id": 9301}))
            } else {
                (200, json!({"ok": true}))
            }
        })
        .await;

        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let anthropic_cfg = HubBotConfig {
            provider: "anthropic".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "claude-sonnet-4-6".to_owned(),
            base_url: llm_base,
            api_key: TEST_SECRET.to_owned(),
            ..HubBotConfig::default()
        };

        let resp = engine
            .execute_routine_turn_with_budget(
                RoutineRunRequest {
                    routine: routine_fixture(
                        3,
                        "아침 비서 브리핑 (08:30)",
                        "오늘 업무와 일정을 요약해줘",
                        "always",
                        false,
                    ),
                    trigger: "schedule".to_owned(),
                    config: Some(anthropic_cfg),
                    timeout_ms: Some(300_000),
                },
                Duration::from_millis(600),
            )
            .await;
        llm_task.abort();

        assert!(
            resp.ok,
            "routine must complete via deadline-aware synthesis instead of timing out: {resp:?}"
        );
        assert_eq!(resp.status, "ok");
        assert!(resp.posted);
        assert!(
            resp.summary.contains("아침 비서 브리핑"),
            "final briefing text must be preserved: {resp:?}"
        );
        assert_eq!(resp.actions, vec!["list_tasks".to_owned()]);

        let llm_reqs = recorded_requests
            .lock()
            .unwrap_or_else(|error| error.into_inner())
            .clone();
        assert_eq!(
            llm_reqs.len(),
            2,
            "expected round 0 tool call + round 1 synthesis-only call"
        );
        assert!(
            llm_reqs[0]["tools"]
                .as_array()
                .is_some_and(|tools| !tools.is_empty()),
            "round 0 should still provide routine tools"
        );
        assert_anthropic_wire_has_no_tool_blocks(&llm_reqs[1]);
        let round1_wire = llm_reqs[1].to_string();
        assert!(
            round1_wire.contains("배포 점검"),
            "synthesis prompt must include gathered tool output: {round1_wire}"
        );
        assert!(
            round1_wire.contains(ROUTINE_DEADLINE_WRAP_UP_INSTRUCTION),
            "synthesis prompt must include deadline wrap-up instruction: {round1_wire}"
        );
    }

    #[tokio::test]
    async fn routine_enters_synthesis_only_mode_before_deadline_openai_wire() {
        let (llm_base, recorded_requests, llm_task) = start_delayed_llm_server(vec![
            (
                Duration::from_millis(480),
                openai_response_tool(&[("list_tasks", json!({}))]),
            ),
            (
                Duration::ZERO,
                openai_response_text("오픈AI 마감 전 최종 요약 완료."),
            ),
        ])
        .await;

        let broker = MockHttpServer::start(|request| {
            if request.path == "/api/hubbot/internal/context" {
                (200, json!({"config": {}, "peers": [], "tasks": []}))
            } else if request.method == "GET" && request.path.starts_with("/api/tasks") {
                (
                    200,
                    json!({
                        "tasks": [{"id": 102, "title": "릴리스 체크", "status": "queued"}],
                        "counts": {"queued": 1}
                    }),
                )
            } else if request.path == "/api/hubbot/internal/post" {
                (200, json!({"ok": true, "message_id": 9302}))
            } else {
                (200, json!({"ok": true}))
            }
        })
        .await;

        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let resp = engine
            .execute_routine_turn_with_budget(
                RoutineRunRequest {
                    routine: routine_fixture(
                        33,
                        "오픈AI 마감 합성 테스트",
                        "업무를 확인해줘",
                        "changes_only",
                        false,
                    ),
                    trigger: "schedule".to_owned(),
                    config: Some(test_config(&format!("{llm_base}/v1"))),
                    timeout_ms: Some(300_000),
                },
                Duration::from_millis(600),
            )
            .await;
        llm_task.abort();

        assert!(resp.ok, "{resp:?}");
        assert_eq!(resp.status, "ok");
        assert!(resp.summary.contains("오픈AI 마감 전 최종 요약 완료."));

        let llm_reqs = recorded_requests
            .lock()
            .unwrap_or_else(|error| error.into_inner())
            .clone();
        assert_eq!(llm_reqs.len(), 2);
        assert_anthropic_wire_has_no_tool_blocks(&llm_reqs[1]);
        let round1_wire = llm_reqs[1].to_string();
        assert!(round1_wire.contains("릴리스 체크"));
        assert!(round1_wire.contains(ROUTINE_DEADLINE_WRAP_UP_INSTRUCTION));
    }

    #[tokio::test]
    async fn routine_readonly_tool_cache_dedups_and_invalidates_on_mutation() {
        let llm_step = Arc::new(AtomicUsize::new(0));
        let llm_counter = Arc::clone(&llm_step);
        let llm = MockHttpServer::start(move |_| {
            let step = llm_counter.fetch_add(1, Ordering::SeqCst);
            match step {
                // Round 0: call `list_bot_schedules` twice with canonically identical args.
                0 => (
                    200,
                    openai_response_tool(&[
                        ("list_bot_schedules", json!({})),
                        ("list_bot_schedules", json!({"status": null})),
                    ]),
                ),
                // Round 1: repeat identical read (still cached!), then mutate with
                // `upsert_bot_schedule` (must invalidate cache!), then read again
                // (must hit broker fresh!).
                1 => (
                    200,
                    openai_response_tool(&[
                        ("list_bot_schedules", json!({})),
                        (
                            "upsert_bot_schedule",
                            json!({
                                "bot_id": "bot-1",
                                "theme": "점검",
                                "title": "신규 일정 등록",
                                "why": "캐시 무효화 검증",
                                "scheduled_at": "2026-12-18T09:00:00+09:00"
                            }),
                        ),
                        ("list_bot_schedules", json!({})),
                    ]),
                ),
                _ => (200, openai_response_text("일정 조회 및 갱신 완료.")),
            }
        })
        .await;

        let schedule_gets = Arc::new(AtomicUsize::new(0));
        let broker_schedule_gets = Arc::clone(&schedule_gets);
        let broker = MockHttpServer::start(move |request| {
            match (request.method.as_str(), request.path.as_str()) {
                ("GET", "/api/hubbot/internal/context") => (
                    200,
                    json!({
                        "config": {},
                        "peers": [{"id": "bot-1", "name": "Alpha", "kind": "agent", "status": "online"}],
                        "schedules": []
                    }),
                ),
                ("GET", path) if path.starts_with("/api/schedules") => {
                    let count = broker_schedule_gets.fetch_add(1, Ordering::SeqCst) + 1;
                    if count == 1 {
                        (
                            200,
                            json!({
                                "ok": true,
                                "schedules": [{"id": 1, "title": "초기 일정"}]
                            }),
                        )
                    } else {
                        (
                            200,
                            json!({
                                "ok": true,
                                "schedules": [
                                    {"id": 1, "title": "초기 일정"},
                                    {"id": 2, "title": "신규 일정 등록"}
                                ]
                            }),
                        )
                    }
                }
                ("POST", "/api/schedules") => (
                    200,
                    json!({
                        "ok": true,
                        "schedule": {"id": 2, "title": "신규 일정 등록"}
                    }),
                ),
                ("POST", "/api/hubbot/internal/post") => {
                    (200, json!({"ok": true, "message_id": 9303}))
                }
                _ => (200, json!({"ok": true})),
            }
        })
        .await;

        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let resp = engine
            .execute_routine_turn(RoutineRunRequest {
                routine: routine_fixture(
                    34,
                    "읽기 캐시 및 무효화 테스트",
                    "일정 확인 후 필요 시 등록",
                    "changes_only",
                    true,
                ),
                trigger: "manual".to_owned(),
                config: Some(test_config(&llm.url("/v1"))),
                timeout_ms: Some(60_000),
            })
            .await;

        assert!(resp.ok, "{resp:?}");
        assert_eq!(resp.status, "ok");
        assert_eq!(
            schedule_gets.load(Ordering::SeqCst),
            2,
            "4 identical list_bot_schedules calls (2 cached before mutation, 1 fresh after mutation) must hit broker exactly twice"
        );

        let llm_reqs = llm.requests();
        assert_eq!(llm_reqs.len(), 3);
        let round1_body: Value = serde_json::from_str(&llm_reqs[1].body).expect("round1 json");
        let round1_tool_msgs: Vec<&Value> = round1_body["messages"]
            .as_array()
            .expect("round1 messages")
            .iter()
            .filter(|msg| msg["role"] == "tool")
            .collect();
        assert_eq!(round1_tool_msgs.len(), 2);
        let first_tool_content = round1_tool_msgs[0]["content"].as_str().unwrap_or("");
        let second_tool_content = round1_tool_msgs[1]["content"].as_str().unwrap_or("");
        assert!(
            !first_tool_content.contains("[캐시 재사용]"),
            "first call must be a real broker read: {first_tool_content}"
        );
        assert!(
            second_tool_content.starts_with(ROUTINE_READONLY_CACHE_HINT),
            "second duplicate call must return cached output with reuse hint: {second_tool_content}"
        );
        assert!(second_tool_content.contains("초기 일정"));

        let round2_body: Value = serde_json::from_str(&llm_reqs[2].body).expect("round2 json");
        let round2_tool_msgs: Vec<&Value> = round2_body["messages"]
            .as_array()
            .expect("round2 messages")
            .iter()
            .filter(|msg| msg["role"] == "tool")
            .collect();
        assert_eq!(round2_tool_msgs.len(), 5, "2 from round 0 + 3 from round 1");
        let pre_mutation_cached = round2_tool_msgs[2]["content"].as_str().unwrap_or("");
        assert!(
            pre_mutation_cached.starts_with(ROUTINE_READONLY_CACHE_HINT),
            "cross-round duplicate before mutation must hit cache: {pre_mutation_cached}"
        );
        let post_mutation_fresh = round2_tool_msgs[4]["content"].as_str().unwrap_or("");
        assert!(
            !post_mutation_fresh.contains("[캐시 재사용]"),
            "post-mutation read must bypass cleared cache: {post_mutation_fresh}"
        );
        assert!(
            post_mutation_fresh.contains("신규 일정 등록"),
            "post-mutation read must reflect fresh broker state: {post_mutation_fresh}"
        );
    }

    #[tokio::test]
    async fn routine_mid_loop_hung_llm_cut_off_by_per_call_timeout_and_synthesizes() {
        // Reproduces real A1 Job #1907 on reduced time scale:
        // Budget = 900ms, synthesis_reserve = 225ms, max_single_call = 220ms.
        // Round 0 returns `list_tasks` immediately; round 1 hangs for 3000ms
        // and MUST be cut off at ~220ms BEFORE eating into synthesis_reserve,
        // then cleanly complete synthesis within budget with partial_result=true.
        let (llm_base, recorded_requests, llm_task) = start_delayed_llm_server(vec![
            (
                Duration::ZERO,
                openai_response_tool(&[("list_tasks", json!({}))]),
            ),
            (
                Duration::from_millis(3_000),
                openai_response_tool(&[("list_tasks", json!({}))]),
            ),
            (
                Duration::ZERO,
                openai_response_text("부분 수집 근거(배포 점검 1건)로 즉시 요약 완료."),
            ),
        ])
        .await;

        let broker = MockHttpServer::start(|request| {
            if request.path == "/api/hubbot/internal/context" {
                (200, json!({"config": {}, "peers": [], "tasks": []}))
            } else if request.method == "GET" && request.path.starts_with("/api/tasks") {
                (
                    200,
                    json!({
                        "tasks": [{"id": 201, "title": "승인카드 점검", "status": "in_progress"}],
                        "counts": {"in_progress": 1}
                    }),
                )
            } else if request.path == "/api/hubbot/internal/post" {
                (200, json!({"ok": true, "message_id": 9401}))
            } else {
                (200, json!({"ok": true}))
            }
        })
        .await;

        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let started = std::time::Instant::now();
        let resp = engine
            .execute_routine_turn_with_limits(
                RoutineRunRequest {
                    routine: routine_fixture(
                        10,
                        "승인카드 수거 점검",
                        "승인 대기 카드를 점검해줘",
                        "always",
                        false,
                    ),
                    trigger: "schedule".to_owned(),
                    config: Some(test_config(&format!("{llm_base}/v1"))),
                    timeout_ms: Some(300_000),
                },
                Duration::from_millis(900),
                220,
            )
            .await;
        let elapsed = started.elapsed();
        llm_task.abort();

        assert!(
            elapsed < Duration::from_millis(850),
            "per-call timeout must cut off hung round before outer deadline, took {elapsed:?}"
        );
        assert!(resp.ok, "synthesis after mid-loop cutoff must succeed: {resp:?}");
        assert_eq!(resp.status, "ok");
        assert!(resp.posted);
        assert!(resp.partial_result, "mid-loop cutoff must mark partial_result: {resp:?}");
        assert!(!resp.timed_out, "completed synthesis must not mark timed_out: {resp:?}");
        assert!(!resp.has_side_effects);
        assert!(resp.side_effect_actions.is_empty());
        assert!(resp.summary.contains("부분 수집 근거"), "{resp:?}");

        let llm_reqs = recorded_requests
            .lock()
            .unwrap_or_else(|error| error.into_inner())
            .clone();
        assert_eq!(
            llm_reqs.len(),
            3,
            "expected round 0 + timed-out round 1 + synthesis call"
        );
        assert_anthropic_wire_has_no_tool_blocks(&llm_reqs[2]);
        let synth_wire = llm_reqs[2].to_string();
        assert!(synth_wire.contains("승인카드 점검"), "{synth_wire}");
        assert!(synth_wire.contains(ROUTINE_DEADLINE_WRAP_UP_INSTRUCTION), "{synth_wire}");

        let job = engine
            .pool()
            .get_job(resp.job_id.expect("routine job id"))
            .expect("get job")
            .expect("job row");
        let trace = job.trace.expect("job trace");
        assert!(
            trace
                .spans
                .iter()
                .any(|span| span.label == "routine-tool-round-timeout" && span.status == "warning"),
            "non-fatal round timeout warning span must be recorded: {trace:?}"
        );
    }

    #[tokio::test]
    async fn routine_multi_round_latency_stops_before_synthesis_reserve_and_completes() {
        // Reproduces real A1 Job #1928 on reduced time scale:
        // Budget = 1000ms, synthesis_reserve = 250ms, min_tool_call_window = 66ms.
        // Rounds 0, 1, 2 accumulate ~700ms so < (synthesis_reserve + min_tool_call_window)
        // remains. Round 3 MUST NOT start another tool round and MUST synthesize
        // cleanly using the full synthesis reserve.
        let (llm_base, recorded_requests, llm_task) = start_delayed_llm_server(vec![
            (
                Duration::from_millis(230),
                openai_response_tool(&[("list_tasks", json!({}))]),
            ),
            (
                Duration::from_millis(230),
                openai_response_tool(&[("list_bot_schedules", json!({}))]),
            ),
            (
                Duration::from_millis(240),
                openai_response_tool(&[("list_tasks", json!({"status": "review"}))]),
            ),
            (
                Duration::from_millis(40),
                openai_response_text("다중 라운드 누적 지연 후 예약 합성 완료."),
            ),
        ])
        .await;

        let broker = MockHttpServer::start(|request| {
            if request.path == "/api/hubbot/internal/context" {
                (200, json!({"config": {}, "peers": [], "tasks": []}))
            } else if request.method == "GET" && request.path.starts_with("/api/tasks") {
                (
                    200,
                    json!({
                        "tasks": [{"id": 202, "title": "리뷰 대기 태스크", "status": "review"}],
                        "counts": {"review": 1}
                    }),
                )
            } else if request.method == "GET" && request.path.starts_with("/api/schedules") {
                (200, json!({"ok": true, "schedules": []}))
            } else if request.path == "/api/hubbot/internal/post" {
                (200, json!({"ok": true, "message_id": 9402}))
            } else {
                (200, json!({"ok": true}))
            }
        })
        .await;

        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let resp = engine
            .execute_routine_turn_with_limits(
                RoutineRunRequest {
                    routine: routine_fixture(
                        11,
                        "다중 라운드 누적 점검",
                        "태스크와 일정을 점검해줘",
                        "always",
                        false,
                    ),
                    trigger: "schedule".to_owned(),
                    config: Some(test_config(&format!("{llm_base}/v1"))),
                    timeout_ms: Some(300_000),
                },
                Duration::from_millis(1_000),
                500,
            )
            .await;
        llm_task.abort();

        assert!(resp.ok, "{resp:?}");
        assert_eq!(resp.status, "ok");
        assert!(resp.posted);
        assert!(resp.partial_result, "deadline wrap-up must set partial_result: {resp:?}");
        assert!(!resp.timed_out);
        assert!(!resp.has_side_effects);
        assert!(resp.summary.contains("다중 라운드 누적 지연 후 예약 합성 완료."), "{resp:?}");

        let llm_reqs = recorded_requests
            .lock()
            .unwrap_or_else(|error| error.into_inner())
            .clone();
        assert_eq!(llm_reqs.len(), 4, "3 tool rounds + 1 synthesis-only round");
        assert_anthropic_wire_has_no_tool_blocks(&llm_reqs[3]);
        assert!(llm_reqs[3].to_string().contains(ROUTINE_DEADLINE_WRAP_UP_INSTRUCTION));
    }

    #[tokio::test]
    async fn routine_synthesis_timeout_and_round0_timeout_return_explicit_error_without_posting() {
        // Case A: Round 0 hangs past per-call cap with 0 evidence.
        let (llm_base_a, _reqs_a, llm_task_a) = start_delayed_llm_server(vec![(
            Duration::from_millis(3_000),
            openai_response_text("never returned"),
        )])
        .await;
        let broker_a = MockHttpServer::start(|request| {
            if request.path == "/api/hubbot/internal/context" {
                (200, json!({"config": {}, "peers": []}))
            } else {
                (200, json!({"ok": true, "message_id": 9403}))
            }
        })
        .await;
        let (engine_a, _dir_a) = test_engine(broker_a.base_url.clone()).await;
        let resp_a = engine_a
            .execute_routine_turn_with_limits(
                RoutineRunRequest {
                    routine: routine_fixture(12, "라운드0 타임아웃", "점검", "always", false),
                    trigger: "schedule".to_owned(),
                    config: Some(test_config(&format!("{llm_base_a}/v1"))),
                    timeout_ms: Some(300_000),
                },
                Duration::from_millis(450),
                120,
            )
            .await;
        llm_task_a.abort();

        assert!(!resp_a.ok, "{resp_a:?}");
        assert_eq!(resp_a.status, "error");
        assert!(resp_a.timed_out, "{resp_a:?}");
        assert!(!resp_a.partial_result, "{resp_a:?}");
        assert!(!resp_a.posted);
        assert!(!resp_a.notified);
        assert!(!resp_a.has_side_effects);
        assert!(resp_a.summary.contains("deadline exceeded"), "{resp_a:?}");
        assert!(
            !broker_a
                .requests()
                .iter()
                .any(|req| req.path == "/api/hubbot/internal/post"),
            "round-0 timeout must never post a normal chat message"
        );

        // Case B: Round 0 gathers read-only evidence, round 1 hangs (cut off),
        // then final synthesis itself hangs past remaining budget - save reserve.
        let (llm_base_b, _reqs_b, llm_task_b) = start_delayed_llm_server(vec![
            (
                Duration::ZERO,
                openai_response_tool(&[("list_tasks", json!({}))]),
            ),
            (
                Duration::from_millis(3_000),
                openai_response_tool(&[("list_tasks", json!({}))]),
            ),
            (
                Duration::from_millis(3_000),
                openai_response_text("never finishes synthesis"),
            ),
        ])
        .await;
        let broker_b = MockHttpServer::start(|request| {
            if request.path == "/api/hubbot/internal/context" {
                (200, json!({"config": {}, "peers": []}))
            } else if request.method == "GET" && request.path.starts_with("/api/tasks") {
                (200, json!({"tasks": [{"id": 203, "title": "점검 항목", "status": "queued"}]}))
            } else {
                (200, json!({"ok": true, "message_id": 9404}))
            }
        })
        .await;
        let (engine_b, _dir_b) = test_engine(broker_b.base_url.clone()).await;
        let resp_b = engine_b
            .execute_routine_turn_with_limits(
                RoutineRunRequest {
                    routine: routine_fixture(13, "합성 타임아웃", "점검", "always", false),
                    trigger: "schedule".to_owned(),
                    config: Some(test_config(&format!("{llm_base_b}/v1"))),
                    timeout_ms: Some(300_000),
                },
                Duration::from_millis(500),
                140,
            )
            .await;
        llm_task_b.abort();

        assert!(!resp_b.ok, "{resp_b:?}");
        assert_eq!(resp_b.status, "error");
        assert!(resp_b.timed_out, "{resp_b:?}");
        assert!(resp_b.partial_result, "gathered evidence must set partial_result=true: {resp_b:?}");
        assert!(!resp_b.posted);
        assert!(!resp_b.notified);
        assert!(!resp_b.has_side_effects);
        assert!(resp_b.summary.contains("deadline exceeded"), "{resp_b:?}");
        assert!(resp_b.summary.contains("synthesis_llm_timeout"), "{resp_b:?}");
        assert!(
            !broker_b
                .requests()
                .iter()
                .any(|req| req.path == "/api/hubbot/internal/post"),
            "synthesis timeout must never post a normal chat message"
        );
    }

    #[tokio::test]
    async fn routine_side_effect_tracking_separates_readonly_vs_mutating_even_on_timeout() {
        // Case A: Read-only tool -> has_side_effects=false, side_effect_actions=[].
        let (llm_ro_base, _ro_reqs, llm_ro_task) = start_delayed_llm_server(vec![
            (
                Duration::ZERO,
                openai_response_tool(&[("list_tasks", json!({}))]),
            ),
            (Duration::ZERO, openai_response_text("읽기 전용 점검 완료.")),
        ])
        .await;
        let broker_ro = MockHttpServer::start(|request| {
            if request.path == "/api/hubbot/internal/context" {
                (200, json!({"config": {}, "peers": []}))
            } else if request.method == "GET" && request.path.starts_with("/api/tasks") {
                (200, json!({"tasks": []}))
            } else {
                (200, json!({"ok": true, "message_id": 9405}))
            }
        })
        .await;
        let (engine_ro, _dir_ro) = test_engine(broker_ro.base_url.clone()).await;
        let resp_ro = engine_ro
            .execute_routine_turn_with_budget(
                RoutineRunRequest {
                    routine: routine_fixture(14, "읽기 전용 점검", "점검", "always", false),
                    trigger: "schedule".to_owned(),
                    config: Some(test_config(&format!("{llm_ro_base}/v1"))),
                    timeout_ms: Some(30_000),
                },
                Duration::from_secs(5),
            )
            .await;
        llm_ro_task.abort();

        assert!(resp_ro.ok, "{resp_ro:?}");
        assert!(!resp_ro.has_side_effects);
        assert!(resp_ro.side_effect_actions.is_empty());
        assert!(!resp_ro.timed_out);
        assert!(!resp_ro.partial_result);

        // Case B: Mutating tool (`upsert_bot_schedule`) followed by timeout ->
        // has_side_effects=true and side_effect_actions=["upsert_bot_schedule"]
        // MUST be preserved on the timeout response so broker never auto-retries.
        let (llm_mut_base, _mut_reqs, llm_mut_task) = start_delayed_llm_server(vec![
            (
                Duration::ZERO,
                openai_response_tool(&[(
                    "upsert_bot_schedule",
                    json!({
                        "bot_id": "bot-1",
                        "theme": "점검",
                        "title": "부작용 추적 테스트 일정",
                        "why": "부작용 기록 검증",
                        "scheduled_at": "2026-12-18T09:00:00+09:00"
                    }),
                )]),
            ),
            (
                Duration::from_millis(3_000),
                openai_response_tool(&[("list_tasks", json!({}))]),
            ),
            (
                Duration::from_millis(3_000),
                openai_response_text("never finishes"),
            ),
        ])
        .await;
        let broker_mut = MockHttpServer::start(|request| {
            match (request.method.as_str(), request.path.as_str()) {
                ("GET", "/api/hubbot/internal/context") => (
                    200,
                    json!({
                        "config": {},
                        "peers": [{"id": "bot-1", "name": "Alpha", "kind": "agent", "status": "online"}],
                        "schedules": []
                    }),
                ),
                ("POST", "/api/schedules") => (
                    200,
                    json!({"ok": true, "schedule": {"id": 99, "title": "부작용 추적 테스트 일정"}}),
                ),
                _ => (200, json!({"ok": true})),
            }
        })
        .await;
        let (engine_mut, _dir_mut) = test_engine(broker_mut.base_url.clone()).await;
        let resp_mut = engine_mut
            .execute_routine_turn_with_limits(
                RoutineRunRequest {
                    routine: routine_fixture(15, "부작용 후 타임아웃", "일정 등록", "always", true),
                    trigger: "schedule".to_owned(),
                    config: Some(test_config(&format!("{llm_mut_base}/v1"))),
                    timeout_ms: Some(300_000),
                },
                Duration::from_millis(500),
                140,
            )
            .await;
        llm_mut_task.abort();

        assert!(!resp_mut.ok, "{resp_mut:?}");
        assert_eq!(resp_mut.status, "error");
        assert!(resp_mut.timed_out, "{resp_mut:?}");
        assert!(resp_mut.partial_result, "{resp_mut:?}");
        assert!(resp_mut.has_side_effects, "{resp_mut:?}");
        assert_eq!(resp_mut.side_effect_actions.len(), 1, "{resp_mut:?}");
        assert!(
            resp_mut.side_effect_actions[0].starts_with("upsert_bot_schedule"),
            "{resp_mut:?}"
        );
        assert!(resp_mut.summary.contains("side_effects=1"), "{resp_mut:?}");
    }
