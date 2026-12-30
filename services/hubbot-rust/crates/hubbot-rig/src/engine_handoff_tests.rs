    // Integration coverage for token compaction and in-task auto-handoff.
    // This file is included inside `engine::tests`, so it intentionally uses
    // the private helpers and orchestration entry points of `engine.rs`.

    fn handoff_wire_messages(body: &str) -> Vec<(String, String)> {
        let body: Value = serde_json::from_str(body).expect("wire request json");
        body["messages"]
            .as_array()
            .expect("wire messages array")
            .iter()
            .map(|message| {
                let role = message["role"].as_str().unwrap_or_default().to_owned();
                let text = message["content"]
                    .as_str()
                    .map(str::to_owned)
                    .or_else(|| {
                        message["content"].as_array().map(|parts| {
                            parts
                                .iter()
                                .filter(|part| part["type"] == "text")
                                .filter_map(|part| part["text"].as_str())
                                .collect::<Vec<_>>()
                                .join("\n")
                        })
                    })
                    .unwrap_or_default();
                (role, text)
            })
            .collect()
    }

    fn handoff_plan_response() -> Value {
        openai_response_tool_with_ids(&[(
            "call_handoff_plan",
            "todo_write",
            json!({
                "goal": "인계 통합 테스트",
                "phase": "active",
                "steps": [{
                    "content": "남은 인계 검증 단계",
                    "status": "in_progress"
                }],
                "facts": []
            }),
        )])
    }

    fn handoff_list_tasks_response(call: usize, count: usize) -> Value {
        let statuses = ["queued", "in_progress", "review", "done", "all"];
        let calls = (0..count)
            .map(|index| {
                (
                    "list_tasks",
                    json!({
                        "status": statuses[(call + index) % statuses.len()],
                        "limit": call.saturating_mul(17).saturating_add(index + 1)
                    }),
                )
            })
            .collect::<Vec<_>>();
        openai_response_tool(&calls)
    }

    fn handoff_test_pool(dir: &TestTempDir) -> WorkSessionPool {
        WorkSessionPool::new(dir.path.join("jobs.db"), 2, |_| {}).expect("pool")
    }

    fn append_handoff_tool_pair(messages: &mut Vec<LlmMessage>, index: usize, chars: usize) {
        let call_id = format!("call_handoff_{index}");
        messages.push(LlmMessage::assistant_tool_calls(
            "",
            vec![LlmToolCall {
                id: call_id.clone(),
                name: "list_tasks".to_owned(),
                arguments: json!({"round": index}),
            }],
        ));
        messages.push(LlmMessage::tool_results(vec![LlmToolResult {
            call_id,
            tool_name: "list_tasks".to_owned(),
            content: format!("result-{index}-{}", "x".repeat(chars)),
            is_error: false,
        }]));
    }

    fn overflow_prone_messages() -> Vec<LlmMessage> {
        let mut messages = vec![
            LlmMessage::system("SYSTEM_FOR_OVERFLOW_RETRY"),
            LlmMessage::user("ORIGINAL_TASK_USER_FOR_OVERFLOW"),
            LlmMessage::user("older compactable user context"),
        ];
        for index in 0..8 {
            append_handoff_tool_pair(&mut messages, index, 900);
        }
        messages
    }

    fn overflow_compaction_config() -> TokenCompactionConfig {
        TokenCompactionConfig {
            context_window_tokens: 8_000,
            reserve_tokens: 1_024,
            keep_recent_tokens: 2_048,
            llm_summary: false,
        }
    }

    #[tokio::test]
    async fn overflow_retry_compacts_once_recovers_and_caps_retry_at_one() {
        // Case A: the first provider call overflows, one forced compaction runs,
        // and the single retry succeeds.
        let recovered_calls = Arc::new(AtomicUsize::new(0));
        let recovered_server = {
            let recovered_calls = Arc::clone(&recovered_calls);
            MockHttpServer::start(move |_| {
                let call = recovered_calls.fetch_add(1, Ordering::SeqCst);
                if call == 0 {
                    (
                        400,
                        json!({"error": {"message": "maximum context length exceeded: 204291 tokens"}}),
                    )
                } else {
                    (200, openai_response_text("recovered"))
                }
            })
            .await
        };
        let recovered_dir = TestTempDir::new();
        let recovered_pool = handoff_test_pool(&recovered_dir);
        let recovered_llm = HubBotLlmClient::from_config(&test_config(&recovered_server.url("/v1")))
            .expect("recovered llm client");
        let mut recovered_messages = overflow_prone_messages();
        let mut recovered_base_len = 2_usize;
        let recovered = complete_tool_round_with_overflow_retry(
            &recovered_llm,
            &mut recovered_messages,
            &mut recovered_base_len,
            &[],
            &CancellationToken::new(),
            "overflow-recovery-test",
            None,
            &recovered_pool,
            Some("overflow-recovery-test"),
            None,
            0,
            &overflow_compaction_config(),
            &SecretRedactor::default(),
            "ORIGINAL_TASK_USER_FOR_OVERFLOW",
            None,
        )
        .await;
        let recovered = match recovered {
            Ok(completion) => completion,
            Err(error) => panic!("overflow retry should recover: {error}"),
        };
        assert_eq!(recovered.response.text, "recovered");
        assert!(
            recovered.overflow_compaction.is_some(),
            "overflow retry must run exactly one forced compaction"
        );
        assert_eq!(recovered_server.requests().len(), 2);
        assert_eq!(recovered_base_len, 2);
        assert_eq!(recovered_messages[0].role, LlmRole::System);
        assert_eq!(recovered_messages[0].content, "SYSTEM_FOR_OVERFLOW_RETRY");
        assert_eq!(
            recovered_messages[1].content,
            "ORIGINAL_TASK_USER_FOR_OVERFLOW"
        );
        assert_eq!(recovered_messages[2].role, LlmRole::User);
        assert!(
            recovered_messages[2]
                .content
                .contains("[Context Compaction Summary — Pi-style]"),
            "messages[2] must be the compaction summary: {:?}",
            recovered_messages[2]
        );

        // Case B: when the one retry also overflows, the error is returned after
        // exactly two provider requests; there is no nested second retry.
        let failed_calls = Arc::new(AtomicUsize::new(0));
        let failed_server = {
            let failed_calls = Arc::clone(&failed_calls);
            MockHttpServer::start(move |_| {
                failed_calls.fetch_add(1, Ordering::SeqCst);
                (
                    400,
                    json!({"error": {"message": "maximum context length exceeded: 204291 tokens"}}),
                )
            })
            .await
        };
        let failed_dir = TestTempDir::new();
        let failed_pool = handoff_test_pool(&failed_dir);
        let failed_llm = HubBotLlmClient::from_config(&test_config(&failed_server.url("/v1")))
            .expect("failed llm client");
        let mut failed_messages = overflow_prone_messages();
        let mut failed_base_len = 2_usize;
        let failed = complete_tool_round_with_overflow_retry(
            &failed_llm,
            &mut failed_messages,
            &mut failed_base_len,
            &[],
            &CancellationToken::new(),
            "overflow-failure-test",
            None,
            &failed_pool,
            Some("overflow-failure-test"),
            None,
            0,
            &overflow_compaction_config(),
            &SecretRedactor::default(),
            "ORIGINAL_TASK_USER_FOR_OVERFLOW",
            None,
        )
        .await;
        let Err(error) = failed else {
            panic!("second context overflow must be returned after the single retry");
        };
        assert!(
            error.to_string().contains("maximum context length"),
            "unexpected overflow error: {error}"
        );
        assert_eq!(failed_server.requests().len(), 2);
        assert_eq!(failed_base_len, 2);
    }

    #[tokio::test]
    async fn repeated_compaction_with_initial_history_preserves_original_task_user() {
        let llm_server = MockHttpServer::start(|_| (200, openai_response_text("unused"))).await;
        let llm = HubBotLlmClient::from_config(&test_config(&llm_server.url("/v1")))
            .expect("compaction llm client");
        let dir = TestTempDir::new();
        let pool = handoff_test_pool(&dir);
        let redactor = SecretRedactor::default();
        let cancellation = CancellationToken::new();
        let config = TokenCompactionConfig {
            context_window_tokens: 2_000,
            reserve_tokens: 100,
            keep_recent_tokens: 20,
            llm_summary: false,
        };
        let original_task_user = "ORIGINAL_TASK_USER_VERBATIM repeated compaction";
        let mut messages = vec![
            LlmMessage::system("SYSTEM_REPEATED_COMPACTION"),
            LlmMessage::user("old_user history"),
            LlmMessage::assistant("old_asst history"),
            LlmMessage::user(original_task_user),
        ];
        append_handoff_tool_pair(&mut messages, 1, 120);
        append_handoff_tool_pair(&mut messages, 2, 120);
        assert_eq!(messages.len(), 8);
        let mut base_messages_len = 4_usize;

        let first = compact_messages_for_token_budget(
            &llm,
            &mut messages,
            &mut base_messages_len,
            &config,
            &cancellation,
            &pool,
            Some("repeated-compaction-test"),
            None,
            0,
            "test_first",
            true,
            &redactor,
            original_task_user,
            None,
        )
        .await
        .expect("first forced compaction");
        assert!(first.dropped_messages > 0);
        assert_eq!(base_messages_len, 2);
        assert_eq!(messages[0].role, LlmRole::System);
        assert_eq!(messages[0].content, "SYSTEM_REPEATED_COMPACTION");
        assert_eq!(messages[1].content, original_task_user);
        assert_eq!(messages[2].role, LlmRole::User);
        assert!(
            messages[2]
                .content
                .contains("[Context Compaction Summary — Pi-style]"),
            "first compaction summary missing: {:?}",
            messages[2]
        );

        append_handoff_tool_pair(&mut messages, 3, 120);
        append_handoff_tool_pair(&mut messages, 4, 120);
        let second = compact_messages_for_token_budget(
            &llm,
            &mut messages,
            &mut base_messages_len,
            &config,
            &cancellation,
            &pool,
            Some("repeated-compaction-test"),
            None,
            1,
            "test_second",
            true,
            &redactor,
            original_task_user,
            None,
        )
        .await
        .expect("second forced compaction");
        assert!(second.dropped_messages > 0);
        assert_eq!(base_messages_len, 2);
        assert_eq!(
            messages[1].content, original_task_user,
            "the original task user message must survive repeated compaction verbatim"
        );
        assert_eq!(messages[2].role, LlmRole::User);
        assert!(
            messages[2]
                .content
                .contains("[Context Compaction Summary — Pi-style]"),
            "second compaction summary missing: {:?}",
            messages[2]
        );
    }

    #[tokio::test]
    async fn foreground_auto_handoff_resets_window_cleanly_preserves_ledger_and_caps_depth() {
        let stale_token = "STALE_PRE_HANDOFF_HISTORY_TOKEN";
        let llm_calls = Arc::new(AtomicUsize::new(0));
        let llm = {
            let llm_calls = Arc::clone(&llm_calls);
            MockHttpServer::start(move |_| {
                let call = llm_calls.fetch_add(1, Ordering::SeqCst);
                match call {
                    0 => (200, handoff_plan_response()),
                    1..=9 => (200, handoff_list_tasks_response(call, 7)),
                    10 => (
                        200,
                        openai_response_tool(&[("list_tasks", json!({"status":"queued","limit":1}))]),
                    ),
                    _ => (200, openai_response_text("인계 후 마무리")),
                }
            })
            .await
        };
        let broker = MockHttpServer::start(move |request| {
            if request.path == "/api/hubbot/internal/context" {
                (
                    200,
                    json!({
                        "config": {},
                        "peers": [],
                        "recent_messages": [{
                            "id": 1,
                            "room_id": HUBBOT_ROOM_ID,
                            "from_id": "human",
                            "text": stale_token
                        }]
                    }),
                )
            } else if request.method == "GET" && request.path.starts_with("/api/tasks") {
                (
                    200,
                    json!({
                        "tasks": [{"id": 1, "title": "인계 점검", "status": "queued"}],
                        "counts": {"open": 1},
                        "auto_task_enabled": false
                    }),
                )
            } else {
                (200, json!({"ok": true}))
            }
        })
        .await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let mut config = test_config(&llm.url("/v1"));
        config.max_auto_handoff_depth = 1;
        config.handoff_compact_saturation_count = 2;

        let response = engine
            .handle_turn(turn_request("현재 업무를 점검해줘", config))
            .await;
        assert!(response.ok, "{response:?}");
        assert_eq!(response.text, "인계 후 마무리");
        assert!(!response.detached, "turn must remain in-task: {response:?}");
        assert!(response.job_id.is_none(), "no child job may be enqueued");

        let requests = llm.requests();
        assert_eq!(
            requests.len(),
            12,
            "ten pre-handoff rounds plus handoff probe and final answer: {}",
            requests
                .iter()
                .map(|request| request.body.as_str())
                .collect::<Vec<_>>()
                .join("\n---\n")
        );
        assert!(
            requests[0].body.contains(stale_token),
            "sanity: stale broker history must exist before the handoff"
        );
        let handoff_body = &requests[10].body;
        assert!(
            handoff_body.contains("[HubBot Auto-Handoff Packet]"),
            "post-handoff request must carry the packet: {handoff_body}"
        );
        assert!(
            !handoff_body.contains(stale_token),
            "post-handoff window must not resurrect stale broker history: {handoff_body}"
        );
        let wire_messages = handoff_wire_messages(handoff_body);
        assert_eq!(wire_messages.len(), 2, "fresh handoff window: {wire_messages:?}");
        assert_eq!(wire_messages[0].0, "system");
        assert!(!wire_messages[0].1.trim().is_empty());
        assert_eq!(wire_messages[1].0, "user");
        assert!(wire_messages[1].1.contains("[HubBot Auto-Handoff Packet]"));
        assert!(
            requests[11].body.contains("budget_exhausted"),
            "the monotonic turn budget ledger must survive the handoff: {}",
            requests[11].body
        );

        let handoffs = engine
            .pool()
            .recent_handoffs(HUBBOT_ROOM_ID, 10)
            .expect("handoff audit rows");
        assert_eq!(handoffs.len(), 1, "max depth 1 must cap repeated handoffs");
        assert_eq!(handoffs[0].scope_key, HUBBOT_ROOM_ID);
        assert_eq!(handoffs[0].job_id, None);
        assert_eq!(handoffs[0].handoff_depth, 1);
        assert_eq!(
            handoffs[0].trigger,
            crate::handoff::HANDOFF_TRIGGER_ROUND_EXHAUSTION
        );
        assert!(
            engine
                .pool()
                .list_jobs(None, 10)
                .expect("job list")
                .is_empty(),
            "in-task handoff must never enqueue a child job"
        );
    }

    #[test]
    fn auto_handoff_skips_pending_confirmation_and_excludes_routine_scope() {
        let open_steps = vec!["step[0] (in_progress): 남은 단계".to_owned()];
        let input = AutoHandoffTriggerInput {
            max_depth: 2,
            pending_confirmation_open: false,
            routine_scope: false,
            compaction_saturation_count: 2,
            last_compaction_tokens_after: None,
            compaction_trigger_threshold: 100,
            zero_based_round: 10,
            max_rounds: 12,
            open_steps: &open_steps,
        };
        let state = AutoHandoffState::default();
        assert_eq!(
            state.select_trigger(input),
            Some(crate::handoff::HANDOFF_TRIGGER_ROUND_EXHAUSTION)
        );

        let mut pending = input;
        pending.pending_confirmation_open = true;
        assert_eq!(
            state.select_trigger(pending),
            None,
            "an open human confirmation is a hard exclusion"
        );

        let mut routine = input;
        routine.routine_scope = true;
        assert_eq!(
            state.select_trigger(routine),
            None,
            "routine scope is excluded from in-task auto-handoff"
        );
        assert!(matches!(
            TurnScope::Routine { routine_id: 7 },
            TurnScope::Routine { .. }
        ));

        let mut capped_state = AutoHandoffState::default();
        capped_state.advance_segment();
        capped_state.advance_segment();
        assert_eq!(
            capped_state.select_trigger(input),
            None,
            "depth at the configured maximum is a hard cap"
        );
    }

    #[tokio::test]
    async fn background_auto_handoff_preserves_steering_notes_and_job_identity() {
        assert_background_handoff_preserves_steering(13).await;
    }

    /// The handoff rebuilds the prompt from the original request, so an
    /// instruction applied many rounds earlier must be carried over as well.
    #[tokio::test]
    async fn background_auto_handoff_preserves_steering_from_an_earlier_round() {
        assert_background_handoff_preserves_steering(3).await;
    }

    async fn assert_background_handoff_preserves_steering(steer_during_call: usize) {
        let steering_text = "STEERING_SAME_ROUND_인계 직전 추가 지시";
        let llm_calls = Arc::new(AtomicUsize::new(0));
        let steering_pool_slot = Arc::new(Mutex::new(None::<WorkSessionPool>));
        let steering_job_id = Arc::new(AtomicU64::new(0));
        let steering_injected = Arc::new(AtomicBool::new(false));
        let llm = {
            let llm_calls = Arc::clone(&llm_calls);
            let steering_pool_slot = Arc::clone(&steering_pool_slot);
            let steering_job_id = Arc::clone(&steering_job_id);
            let steering_injected = Arc::clone(&steering_injected);
            MockHttpServer::start(move |req| {
                let call = llm_calls.fetch_add(1, Ordering::SeqCst);
                if call == steer_during_call && !steering_injected.load(Ordering::SeqCst) {
                    for _ in 0..200 {
                        let job_id = steering_job_id.load(Ordering::SeqCst);
                        let pool = steering_pool_slot
                            .lock()
                            .expect("steering pool slot lock")
                            .clone();
                        if job_id != 0
                            && let Some(pool) = pool
                            && pool
                                .steer_job(i64::try_from(job_id).expect("job id"), steering_text)
                                .is_ok()
                        {
                            steering_injected.store(true, Ordering::SeqCst);
                            break;
                        }
                        std::thread::sleep(Duration::from_millis(5));
                    }
                }
                match call {
                    0 => (200, handoff_plan_response()),
                    1..=13 => (200, handoff_list_tasks_response(call, 1)),
                    14 => {
                        let instance = req
                            .body
                            .split("wp-")
                            .nth(1)
                            .map(|rest| {
                                format!(
                                    "wp-{}",
                                    rest.chars()
                                        .take_while(|ch| ch.is_ascii_alphanumeric() || *ch == '-')
                                        .collect::<String>()
                                )
                            })
                            .expect("handoff body quotes working plan instance_id");
                        (
                            200,
                            openai_response_tool_with_ids(&[(
                                "call_handoff_plan_done",
                                "todo_write",
                                json!({
                                    "goal": "인계 통합 테스트",
                                    "phase": "complete",
                                    "expected_instance_id": instance,
                                    "expected_revision": 1,
                                    "steps": [{
                                        "content": "남은 인계 검증 단계",
                                        "status": "completed",
                                        "evidence": "검증 완료"
                                    }],
                                    "facts": []
                                }),
                            )]),
                        )
                    }
                    _ => (200, openai_response_text("백그라운드 인계 후 완료")),
                }
            })
            .await
        };
        let broker_llm_url = llm.url("/v1");
        let broker = MockHttpServer::start(move |request| {
            if request.path == "/api/hubbot/internal/context" {
                (
                    200,
                    json!({
                        "config": {
                            "provider": "openai",
                            "auth_type": "api_key",
                            "model": "test-model",
                            "base_url": broker_llm_url,
                            "api_key": ""
                        },
                        "peers": [],
                        "recent_messages": []
                    }),
                )
            } else if request.method == "GET" && request.path.starts_with("/api/tasks") {
                (
                    200,
                    json!({
                        "tasks": [{"id": 1, "title": "백그라운드 인계 점검", "status": "queued"}],
                        "counts": {"open": 1},
                        "auto_task_enabled": false
                    }),
                )
            } else {
                (200, json!({"ok": true}))
            }
        })
        .await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        steering_pool_slot
            .lock()
            .expect("steering pool slot lock")
            .replace(engine.pool().clone());
        let mut config = test_config(&llm.url("/v1"));
        config.max_auto_handoff_depth = 1;
        config.handoff_compact_saturation_count = 2;

        let job = engine
            .spawn_background_job_with_config(
                HubBotJobInput::background("인계 보존 점검", "백그라운드 인계 보존 검증"),
                config,
            )
            .expect("spawn background handoff job");
        steering_job_id.store(
            u64::try_from(job.id).expect("positive job id"),
            Ordering::SeqCst,
        );
        let record = wait_for_terminal_job(&engine, job.id).await;
        assert_eq!(record.status, HubBotJobStatus::Completed, "{record:?}");
        assert_eq!(record.id, job.id, "handoff must preserve job identity");
        assert_eq!(record.result_summary.as_deref(), Some("백그라운드 인계 후 완료"));
        assert!(
            steering_injected.load(Ordering::SeqCst),
            "same-round steering note must be injected through the live channel"
        );
        assert!(
            record.steering_notes().iter().any(|note| note == steering_text),
            "steering note must remain durable: {record:?}"
        );

        let requests = llm.requests();
        assert_eq!(
            requests.len(),
            16,
            "fourteen pre-handoff rounds plus plan completion and final handoff answer"
        );
        let handoff_body = &requests[14].body;
        assert!(
            handoff_body.contains(&format!("백그라운드 작업 #{} 자동 인계", job.id)),
            "handoff request must preserve the same job id: {handoff_body}"
        );
        assert!(
            handoff_body.contains("[인계 경계에서 보존된 작업 중 추가 지시]"),
            "handoff carryover heading missing: {handoff_body}"
        );
        assert!(
            handoff_body.contains(steering_text),
            "exact steering text missing from handoff window: {handoff_body}"
        );
        let wire_messages = handoff_wire_messages(handoff_body);
        assert_eq!(wire_messages.len(), 2, "fresh background handoff window: {wire_messages:?}");
        assert_eq!(wire_messages[0].0, "system");
        assert_eq!(wire_messages[1].0, "user");
        assert!(wire_messages[1].1.contains("[HubBot Auto-Handoff Packet]"));
        assert!(wire_messages[1].1.contains(steering_text));

        let scope_key = format!("job:{}", job.id);
        let handoffs = engine
            .pool()
            .recent_handoffs(&scope_key, 10)
            .expect("background handoff audit rows");
        assert_eq!(handoffs.len(), 1);
        assert_eq!(handoffs[0].scope_key, scope_key);
        assert_eq!(handoffs[0].job_id, Some(job.id));
        assert_eq!(handoffs[0].handoff_depth, 1);
        let jobs = engine.pool().list_jobs(None, 10).expect("job list");
        assert_eq!(jobs.len(), 1, "no child job may be enqueued");
        assert_eq!(jobs[0].id, job.id);

        let receipt = record.receipt.expect("background usage receipt");
        assert_eq!(receipt.input_tokens, Some(16));
        assert_eq!(receipt.output_tokens, Some(16));
        assert_eq!(receipt.total_tokens, Some(32));
        assert_eq!(
            receipt.tool_calls, 15,
            "usage/tool accounting must accumulate across the handoff boundary"
        );
    }
