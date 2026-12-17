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
            decision_mode: "off".to_owned(),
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
