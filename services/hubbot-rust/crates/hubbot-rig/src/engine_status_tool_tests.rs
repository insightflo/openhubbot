    // Deterministic structural coverage for the first-class read-only
    // `ask_bot_status` tool. This file is included inside `engine::tests`, so
    // it intentionally uses the private turn-loop and mock helpers of
    // `engine.rs`.

    fn ask_status_call(bot_id: &str, topic: &str, question: &str) -> (&'static str, Value) {
        (
            "ask_bot_status",
            json!({"bot_id": bot_id, "topic": topic, "question": question}),
        )
    }

    fn status_ask_response(bot_ids: &[&str]) -> Value {
        let calls = bot_ids
            .iter()
            .map(|bot_id| {
                ask_status_call(bot_id, "릴리스", "현재 진행 상태와 막힌 점을 알려주세요")
            })
            .collect::<Vec<_>>();
        openai_response_tool(&calls)
    }

    fn status_internal_peers(count: usize) -> Value {
        let mut peers = vec![json!({"id": "human", "role": "human", "status": "online"})];
        for idx in 1..=count {
            peers.push(json!({
                "id": format!("bot-{idx}"),
                "alias": format!("봇{idx}"),
                "kind": "agent",
                "status": "online"
            }));
        }
        Value::Array(peers)
    }

    fn status_context_json(peers: Value) -> Value {
        json!({
            "config": {"confirm_before_action": true},
            "peers": peers,
            "tasks": [{"id": 7, "title": "배포 점검", "status": "queued"}],
            "recent_messages": []
        })
    }

    async fn start_status_broker(peers: Value) -> MockHttpServer {
        let context = status_context_json(peers);
        MockHttpServer::start(move |request| {
            if request.path == "/api/hubbot/internal/context" {
                (200, context.clone())
            } else if request.method == "POST" && request.path == "/api/messages" {
                (200, json!({"ok": true, "message_id": 910}))
            } else if request.method == "GET" && request.path.starts_with("/api/schedules") {
                (200, json!({"schedules": []}))
            } else {
                (200, json!({"ok": true}))
            }
        })
        .await
    }

    fn status_message_payloads(broker: &MockHttpServer) -> Vec<Value> {
        broker
            .requests()
            .iter()
            .filter(|request| request.method == "POST" && request.path == "/api/messages")
            .map(|request| serde_json::from_str::<Value>(&request.body).expect("message body json"))
            .collect()
    }

    fn status_framed_text(topic: &str, question: &str) -> String {
        format!(
            "[상태 확인 요청 · {}]\n{}\n(현황·진행 상태 회신 전용 — 신규 작업 실행 금지)",
            topic, question
        )
    }

    fn assert_status_wire_framing(payloads: &[Value], expected_count: usize) {
        assert_eq!(payloads.len(), expected_count);
        let expected = status_framed_text("릴리스", "현재 진행 상태와 막힌 점을 알려주세요");
        assert!(
            payloads
                .iter()
                .all(|payload| payload["text"] == json!(expected)),
            "every ask_bot_status delivery must use the read-only wire frame: {payloads:?}"
        );
    }

    #[test]
    fn ask_bot_status_actions_are_never_coalesced_into_broadcast() {
        let actions = vec![
            HubBotAction::AskBotStatus {
                bot_id: "bot-1".to_owned(),
                topic: "릴리스".to_owned(),
                question: "현재 상태를 알려주세요".to_owned(),
            },
            HubBotAction::AskBotStatus {
                bot_id: "bot-2".to_owned(),
                topic: "릴리스".to_owned(),
                question: "현재 상태를 알려주세요".to_owned(),
            },
        ];
        let coalesced = crate::tools::coalesce_actions(actions.clone());
        assert_eq!(coalesced, actions);
        assert!(
            !coalesced
                .iter()
                .any(|action| matches!(action, HubBotAction::BroadcastMessage { .. }))
        );
    }

    #[tokio::test]
    async fn ask_bot_status_single_round_five_distinct_internal_bots_execute_without_confirmation()
     {
        let llm_calls = Arc::new(AtomicUsize::new(0));
        let llm = {
            let llm_calls = Arc::clone(&llm_calls);
            MockHttpServer::start(move |_| {
                let call = llm_calls.fetch_add(1, Ordering::SeqCst);
                match call {
                    0 => (
                        200,
                        status_ask_response(&["bot-1", "bot-2", "bot-3", "bot-4", "bot-5"]),
                    ),
                    _ => (200, openai_response_text("다섯 봇에 상태 확인 요청을 보냈습니다.")),
                }
            })
            .await
        };
        let broker = start_status_broker(status_internal_peers(5)).await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let mut cfg = test_config(&llm.url("/v1"));
        cfg.confirm_before_action = true;

        let response = engine
            .handle_turn(turn_request("봇1부터 봇5까지 상태를 확인해줘", cfg))
            .await;
        assert!(response.ok && !response.staged, "{response:?}");
        assert_eq!(llm.requests().len(), 2);
        let payloads = status_message_payloads(&broker);
        assert_status_wire_framing(&payloads, 5);
        let recipients = payloads
            .iter()
            .filter_map(|payload| payload["to_id"].as_str())
            .collect::<std::collections::HashSet<_>>();
        assert_eq!(recipients.len(), 5);
        for idx in 1..=5 {
            assert!(recipients.contains(format!("bot-{idx}").as_str()));
        }
    }

    #[tokio::test]
    async fn ask_bot_status_multi_round_two_plus_three_execute_without_confirmation() {
        let llm_calls = Arc::new(AtomicUsize::new(0));
        let llm = {
            let llm_calls = Arc::clone(&llm_calls);
            MockHttpServer::start(move |_| {
                let call = llm_calls.fetch_add(1, Ordering::SeqCst);
                match call {
                    0 => (200, status_ask_response(&["bot-1", "bot-2"])),
                    1 => (200, status_ask_response(&["bot-3", "bot-4", "bot-5"])),
                    _ => (200, openai_response_text("다섯 봇의 상태 확인을 모두 요청했습니다.")),
                }
            })
            .await
        };
        let broker = start_status_broker(status_internal_peers(5)).await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let mut cfg = test_config(&llm.url("/v1"));
        cfg.confirm_before_action = true;

        let response = engine
            .handle_turn(turn_request("봇 다섯 대 상태를 차례로 확인해줘", cfg))
            .await;
        assert!(response.ok && !response.staged, "{response:?}");
        assert_eq!(llm.requests().len(), 3);
        let payloads = status_message_payloads(&broker);
        assert_status_wire_framing(&payloads, 5);
        let recipients = payloads
            .iter()
            .filter_map(|payload| payload["to_id"].as_str())
            .collect::<std::collections::HashSet<_>>();
        assert_eq!(recipients.len(), 5);
    }

    #[tokio::test]
    async fn ask_bot_status_single_round_sixth_distinct_bot_stages_confirmation() {
        let llm_calls = Arc::new(AtomicUsize::new(0));
        let llm = {
            let llm_calls = Arc::clone(&llm_calls);
            MockHttpServer::start(move |_| {
                let call = llm_calls.fetch_add(1, Ordering::SeqCst);
                match call {
                    0 => (
                        200,
                        status_ask_response(&[
                            "bot-1", "bot-2", "bot-3", "bot-4", "bot-5", "bot-6",
                        ]),
                    ),
                    _ => (200, openai_response_text("확인이 필요합니다.")),
                }
            })
            .await
        };
        let broker = start_status_broker(status_internal_peers(6)).await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let mut cfg = test_config(&llm.url("/v1"));
        cfg.confirm_before_action = true;

        let response = engine
            .handle_turn(turn_request("봇 여섯 대 상태를 확인해줘", cfg))
            .await;
        assert!(
            response.staged,
            "the sixth distinct target in one round must force confirmation: {response:?}"
        );
        assert_eq!(llm.requests().len(), 1);
        assert!(
            status_message_payloads(&broker).is_empty(),
            "no all-or-nothing batch member may execute before confirmation"
        );
    }

    #[tokio::test]
    async fn ask_bot_status_cross_round_three_plus_three_stages_confirmation() {
        let llm_calls = Arc::new(AtomicUsize::new(0));
        let llm = {
            let llm_calls = Arc::clone(&llm_calls);
            MockHttpServer::start(move |_| {
                let call = llm_calls.fetch_add(1, Ordering::SeqCst);
                match call {
                    0 => (200, status_ask_response(&["bot-1", "bot-2", "bot-3"])),
                    _ => (200, status_ask_response(&["bot-4", "bot-5", "bot-6"])),
                }
            })
            .await
        };
        let broker = start_status_broker(status_internal_peers(6)).await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let mut cfg = test_config(&llm.url("/v1"));
        cfg.confirm_before_action = true;

        let response = engine
            .handle_turn(turn_request("봇 여섯 대 상태를 두 차례로 확인해줘", cfg))
            .await;
        assert!(
            response.staged,
            "cross-round target count 3+3 must exceed the five-bot turn budget: {response:?}"
        );
        assert_eq!(llm.requests().len(), 2);
        let payloads = status_message_payloads(&broker);
        assert_eq!(payloads.len(), 3);
        let recipients = payloads
            .iter()
            .filter_map(|payload| payload["to_id"].as_str())
            .collect::<std::collections::HashSet<_>>();
        assert!(recipients.contains("bot-1"));
        assert!(recipients.contains("bot-2"));
        assert!(recipients.contains("bot-3"));
        assert!(!recipients.contains("bot-4"));
    }

    #[tokio::test]
    async fn ask_bot_status_duplicate_alias_and_canonical_target_stages_without_sending() {
        let llm_calls = Arc::new(AtomicUsize::new(0));
        let llm = {
            let llm_calls = Arc::clone(&llm_calls);
            MockHttpServer::start(move |_| {
                let call = llm_calls.fetch_add(1, Ordering::SeqCst);
                match call {
                    0 => (
                        200,
                        openai_response_tool(&[
                            ask_status_call("헌터", "릴리스", "진행 상태를 알려주세요"),
                            ask_status_call("bot-hunter", "릴리스", "진행 상태를 알려주세요"),
                        ]),
                    ),
                    _ => (200, openai_response_text("중복 대상은 확인이 필요합니다.")),
                }
            })
            .await
        };
        let broker = start_status_broker(json!([
            {"id": "human", "role": "human", "status": "online"},
            {"id": "bot-hunter", "alias": "헌터", "kind": "agent", "status": "online"}
        ]))
        .await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let mut cfg = test_config(&llm.url("/v1"));
        cfg.confirm_before_action = true;

        let response = engine
            .handle_turn(turn_request("헌터 상태를 확인해줘", cfg))
            .await;
        assert!(
            response.staged,
            "alias and canonical id resolving to the same peer must stage: {response:?}"
        );
        assert!(
            status_message_payloads(&broker).is_empty(),
            "duplicate canonical target must send zero messages"
        );
    }

    #[tokio::test]
    async fn ask_bot_status_denies_explicit_external_human_host_and_hubbot_targets_upfront() {
        const TARGETS: [&str; 5] = ["ext-bool", "ext-kind", "human", "host-1", "hubbot"];
        let llm_calls = Arc::new(AtomicUsize::new(0));
        let llm = {
            let llm_calls = Arc::clone(&llm_calls);
            MockHttpServer::start(move |_| {
                let call = llm_calls.fetch_add(1, Ordering::SeqCst);
                let turn = call / 2;
                if call.is_multiple_of(2) && turn < TARGETS.len() {
                    (
                        200,
                        openai_response_tool(&[ask_status_call(
                            TARGETS[turn],
                            "외부 협업",
                            "진행 상태를 알려주세요",
                        )]),
                    )
                } else {
                    (200, openai_response_text("대상은 상태 확인 대상이 아닙니다."))
                }
            })
            .await
        };
        let broker = start_status_broker(json!([
            {"id": "human", "role": "human", "status": "online"},
            {"id": "ext-bool", "alias": "외부불", "kind": "agent", "external": true, "status": "online"},
            {"id": "ext-kind", "alias": "외부종", "kind": "external", "role": "agent", "status": "online"},
            {"id": "host-1", "alias": "호스트", "kind": "host", "status": "online"},
            {"id": "hubbot", "kind": "hubbot", "status": "online"}
        ]))
        .await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let mut cfg = test_config(&llm.url("/v1"));
        cfg.confirm_before_action = true;

        for target in TARGETS {
            let response = engine
                .handle_turn(turn_request(
                    &format!("{target} 상태를 확인해줘"),
                    cfg.clone(),
                ))
                .await;
            assert!(
                response.ok && !response.staged,
                "invalid ask_bot_status target must be denied before staging: {target}: {response:?}"
            );
        }
        assert_eq!(llm.requests().len(), TARGETS.len() * 2);
        assert!(
            status_message_payloads(&broker).is_empty(),
            "external/human/host/hubbot denial must send zero messages"
        );
    }

    #[tokio::test]
    async fn send_message_to_bot_always_stages_even_for_short_status_looking_text() {
        let llm_calls = Arc::new(AtomicUsize::new(0));
        let llm = {
            let llm_calls = Arc::clone(&llm_calls);
            MockHttpServer::start(move |_| {
                let call = llm_calls.fetch_add(1, Ordering::SeqCst);
                match call {
                    0 => (
                        200,
                        openai_response_tool(&[(
                            "send_message_to_bot",
                            json!({"bot_id": "bot-1", "text": "상태 확인"}),
                        )]),
                    ),
                    _ => (200, openai_response_text("확인이 필요합니다.")),
                }
            })
            .await
        };
        let broker = start_status_broker(status_internal_peers(1)).await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let mut cfg = test_config(&llm.url("/v1"));
        cfg.confirm_before_action = true;

        let response = engine
            .handle_turn(turn_request("봇1한테 상태 확인하라고 보내줘", cfg.clone()))
            .await;
        assert!(
            response.staged,
            "send_message_to_bot has no natural-language inquiry bypass: {response:?}"
        );
        assert!(status_message_payloads(&broker).is_empty());
        let _ = engine.handle_turn(turn_request("취소", cfg)).await;
    }

    #[tokio::test]
    async fn ask_bot_status_mixed_with_send_message_stages_all_or_nothing() {
        let llm_calls = Arc::new(AtomicUsize::new(0));
        let llm = {
            let llm_calls = Arc::clone(&llm_calls);
            MockHttpServer::start(move |_| {
                let call = llm_calls.fetch_add(1, Ordering::SeqCst);
                match call {
                    0 => (
                        200,
                        openai_response_tool(&[
                            ask_status_call("bot-1", "릴리스", "진행 상태를 알려주세요"),
                            (
                                "send_message_to_bot",
                                json!({"bot_id": "bot-1", "text": "배포 절차를 시작해주세요"}),
                            ),
                        ]),
                    ),
                    _ => (200, openai_response_text("확인이 필요합니다.")),
                }
            })
            .await
        };
        let broker = start_status_broker(status_internal_peers(1)).await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let mut cfg = test_config(&llm.url("/v1"));
        cfg.confirm_before_action = true;

        let response = engine
            .handle_turn(turn_request("봇1 상태 확인하고 배포를 지시해줘", cfg))
            .await;
        assert!(
            response.staged,
            "mixing ask_bot_status with a mutating outreach tool must stage the entire round: {response:?}"
        );
        assert!(
            status_message_payloads(&broker).is_empty(),
            "the otherwise valid ask must not execute before the mixed batch is confirmed"
        );
    }

    #[tokio::test]
    async fn ask_bot_status_can_mix_with_read_only_schedule_lookup_and_execute() {
        let llm_calls = Arc::new(AtomicUsize::new(0));
        let llm = {
            let llm_calls = Arc::clone(&llm_calls);
            MockHttpServer::start(move |_| {
                let call = llm_calls.fetch_add(1, Ordering::SeqCst);
                match call {
                    0 => (
                        200,
                        openai_response_tool(&[
                            ask_status_call("bot-1", "릴리스", "진행 상태를 알려주세요"),
                            ("list_bot_schedules", json!({"bot_id": "bot-1"})),
                        ]),
                    ),
                    _ => (200, openai_response_text("일정을 보고 상태 확인 요청을 보냈습니다.")),
                }
            })
            .await
        };
        let broker = start_status_broker(status_internal_peers(1)).await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let mut cfg = test_config(&llm.url("/v1"));
        cfg.confirm_before_action = true;

        let response = engine
            .handle_turn(turn_request("봇1 일정을 보고 상태도 확인해줘", cfg))
            .await;
        assert!(response.ok && !response.staged, "{response:?}");
        assert_eq!(status_message_payloads(&broker).len(), 1);
        assert!(
            broker
                .requests()
                .iter()
                .any(|request| request.method == "GET"
                    && request.path.starts_with("/api/schedules")),
            "the read-only schedule lookup must execute in the same round"
        );
    }

    #[tokio::test]
    async fn recent_outreach_dedup_suppresses_repeat_ask_bot_status_within_cooldown() {
        let llm_calls = Arc::new(AtomicUsize::new(0));
        let llm = {
            let llm_calls = Arc::clone(&llm_calls);
            MockHttpServer::start(move |_| {
                let call = llm_calls.fetch_add(1, Ordering::SeqCst);
                match call {
                    0 => (
                        200,
                        openai_response_tool(&[ask_status_call(
                            "bot-1",
                            "릴리스",
                            "현재 진행 상태를 알려주세요",
                        )]),
                    ),
                    1 => (200, openai_response_text("상태 확인 요청을 보냈습니다.")),
                    2 => (
                        200,
                        openai_response_tool(&[ask_status_call(
                            "bot-1",
                            "릴리스",
                            "업데이트된 진행 상태를 알려주세요",
                        )]),
                    ),
                    _ => (200, openai_response_text("방금 보낸 요청의 회신을 기다리고 있습니다.")),
                }
            })
            .await
        };
        let broker = start_status_broker(status_internal_peers(1)).await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let mut cfg = test_config(&llm.url("/v1"));
        cfg.confirm_before_action = true;

        let first = engine
            .handle_turn(turn_request("봇1 상태를 확인해줘", cfg.clone()))
            .await;
        assert!(first.ok && !first.staged, "{first:?}");
        assert_eq!(status_message_payloads(&broker).len(), 1);

        let second = engine
            .handle_turn(turn_request("봇1 상태를 추가로 확인해줘", cfg))
            .await;
        assert!(second.ok && !second.staged, "{second:?}");
        assert_eq!(
            status_message_payloads(&broker).len(),
            1,
            "repeat ask_bot_status to the same canonical peer must be suppressed in cooldown"
        );
        assert!(
            llm.requests()
                .iter()
                .any(|request| request.body.contains("already_sent_recently")),
            "the model must receive already_sent_recently feedback"
        );
    }

    #[tokio::test]
    async fn ask_bot_status_unconditionally_skips_done_schedule_nudge_for_schedule_68() {
        let broker = MockHttpServer::start(|request| {
            if request.method == "GET" && request.path.starts_with("/api/schedules") {
                (
                    200,
                    json!({"schedules": [
                        {"id": 68, "bot_id": "bot-1", "status": "done", "title": "완료된 배포 점검"}
                    ]}),
                )
            } else if request.method == "POST" && request.path == "/api/messages" {
                (200, json!({"ok": true, "message_id": 68}))
            } else {
                (200, json!({"ok": true}))
            }
        })
        .await;
        let client = BrokerClient::new(broker.base_url.clone(), "hub-token").expect("broker client");
        let ctx = BrokerContext {
            peers: vec![
                json!({"id": "human", "role": "human", "status": "online"}),
                json!({"id": "bot-1", "alias": "봇1", "kind": "agent", "status": "online"}),
            ],
            ..Default::default()
        };
        let action = HubBotAction::AskBotStatus {
            bot_id: "bot-1".to_owned(),
            topic: "일정 #68".to_owned(),
            question: "현재 진행 상태를 알려주세요".to_owned(),
        };

        let result = crate::tools::execute_broker_action(&action, &client, &ctx, "human").await;
        assert!(result.ok, "{result:?}");
        assert_eq!(result.data["skipped"], json!(true));
        assert_eq!(
            result.data["reason"],
            json!("referenced_schedules_closed")
        );
        assert!(result.message.contains("#68"), "{}", result.message);
        assert_eq!(
            broker
                .requests()
                .iter()
                .filter(|request| request.method == "GET"
                    && request.path.starts_with("/api/schedules"))
                .count(),
            1,
            "ask_bot_status must query live schedule state even without a pending-status marker"
        );
        assert!(
            broker
                .requests()
                .iter()
                .all(|request| !(request.method == "POST" && request.path == "/api/messages")),
            "done schedule #68 must not be nudged"
        );
    }
