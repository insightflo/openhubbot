// Rules that come from approval requests and answer them (see `approval_rules`,
// `engine_offers.rs`). Included inside `engine::tests`; uses the helpers of
// `engine_rules_tests.rs`.

const DONE_TASKS: &str = "담당 봇이 마쳤다고 보고한 조사 업무를 완료로 바꾸기";

fn asked_to_close(id: i64, yes: bool) -> Value {
    json!({
        "id": id, "title": format!("조사 업무 {id}번 완료 확인"), "summary": format!("담당 봇이 보고서를 냈습니다.\n\n{}", on_approve::RUNS_AT_ONCE),
        "choices": [], "answer": if yes { "승인" } else { "거절" }, "yes": yes, "picked": "",
    })
}

fn answered_request(id: i64, earlier: Vec<Value>, config: &HubBotConfig) -> AnsweredApprovalRequest {
    AnsweredApprovalRequest {
        person: "human".to_owned(),
        bot: "hubbot".to_owned(),
        request: asked_to_close(id, true),
        earlier,
        config: config.clone(),
        mode: "chat".to_owned(),
    }
}

fn old_card(id: &str, minutes: u64) -> PendingBatch {
    PendingBatch {
        id: id.to_owned(),
        sender_id: "human".to_owned(),
        room_id: HUBBOT_ROOM_ID.to_owned(),
        created_at_ms: now_ms() - minutes * 60_000,
        ..PendingBatch::default()
    }
}

/// Store what approving this card runs, as raising it does.
fn binds(engine: &HubBotEngine, id: i64, tool: &str, args: Value) {
    let bound = PendingBatch {
        actions: vec![crate::tools::parse_tool_call(tool, &args).expect("known act")],
        ..old_card(&format!("bound-{id}"), 0)
    };
    Cards(&engine.pool).bind(id, &[bound]).unwrap();
}

fn closes_a_task(engine: &HubBotEngine, ids: impl IntoIterator<Item = i64>) {
    for id in ids {
        binds(engine, id, "update_task", json!({"task_id": id, "status": "done"}));
    }
}

/// A model that calls requests 1 to 9 one kind and offers a rule about it.
async fn kind_model() -> MockHttpServer {
    MockHttpServer::start(|_| {
        let answer = json!({"same": [1, 2, 3, 4, 5, 6, 7, 8, 9], "offer": true, "words": DONE_TASKS});
        (200, openai_response_text(&answer.to_string()))
    })
    .await
}

#[tokio::test]
async fn a_second_approved_request_brings_a_rule_card_and_a_no_is_the_last_word() {
    let llm = kind_model().await;
    let broker = rule_hub(json!([]), Vec::new(), Some(&llm)).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let engine = proposing(engine);
    let config = test_config(&llm.url("/v1"));

    closes_a_task(&engine, 1..=7);
    // One yes, a no among them, and what is always asked come to nothing.
    engine.propose_after_approval(answered_request(1, Vec::new(), &config));
    engine.propose_after_approval(answered_request(2, vec![asked_to_close(1, true), asked_to_close(3, false)], &config));
    let mut deploy = answered_request(2, vec![asked_to_close(1, true)], &config);
    deploy.request["title"] = json!("운영 배포 승인");
    engine.propose_after_approval(deploy);
    // Nor do the cards of another bot, and those that run nothing by themselves.
    engine.propose_after_approval(AnsweredApprovalRequest {
        bot: "bot-1".to_owned(),
        ..answered_request(4, vec![asked_to_close(1, true)], &config)
    });
    engine.propose_after_approval(answered_request(8, vec![asked_to_close(1, true)], &config));
    binds(&engine, 9, "reconnect_bot", json!({"bot_id": "알파"}));
    engine.propose_after_approval(answered_request(4, vec![asked_to_close(9, true)], &config));
    sleep(Duration::from_millis(200)).await;
    assert!(proposals(&broker).is_empty());
    assert_eq!(side_questions(&llm), 1);

    // Nobody pressed a card of this morning: that holds nothing back.
    Cards(&engine.pool).stage(&old_card("morning", 200)).unwrap();
    engine.propose_after_approval(answered_request(4, vec![asked_to_close(1, true)], &config));
    eventually("a rule is proposed", || proposals(&broker).len() == 1).await;
    let card = proposals(&broker).remove(0);
    for part in [DONE_TASKS, "승인 카드 승인하기", "허브봇", "2번 승인하셔서", "#1, #4", "일일 브리핑"] {
        assert!(card.contains(part), "{part}: {card}");
    }

    // It came up by itself, so only its buttons answer it.
    let before = requests_to(&broker, "POST", "/api/hubbot/rules").len();
    engine.handle_turn(turn_request("네", config.clone())).await;
    assert_eq!(requests_to(&broker, "POST", "/api/hubbot/rules").len(), before);
    engine
        .handle_turn(HubBotTurnRequest {
            quoted_text: Some(card),
            ..turn_request("❌ 취소", config.clone())
        })
        .await;
    for (new, old) in [(5, 4), (6, 5), (7, 6)] {
        engine.propose_after_approval(answered_request(new, vec![asked_to_close(old, true)], &config));
        sleep(Duration::from_millis(150)).await;
    }
    assert_eq!(proposals(&broker).len(), 1);
    assert!(requests_to(&broker, "POST", "/api/hubbot/rules").is_empty());
}

#[tokio::test]
async fn an_accepted_card_stores_the_rule_for_that_bots_requests() {
    let llm = kind_model().await;
    let broker = rule_hub(json!([]), Vec::new(), Some(&llm)).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let engine = proposing(engine);
    closes_a_task(&engine, 1..=2);
    let config = test_config(&llm.url("/v1"));
    engine.propose_after_approval(answered_request(2, vec![asked_to_close(1, true)], &config));
    eventually("a rule is proposed", || proposals(&broker).len() == 1).await;
    engine
        .handle_turn(HubBotTurnRequest {
            quoted_text: Some(proposals(&broker).remove(0)),
            ..turn_request("✅ 확인 · 바로 실행", config)
        })
        .await;
    let stored = requests_to(&broker, "POST", "/api/hubbot/rules");
    assert_eq!(stored.len(), 1);
    assert_eq!(
        (&stored[0]["tool"], &stored[0]["bot_ids"], &stored[0]["words"]),
        (&json!("approve_request"), &json!(["hubbot"]), &json!(DONE_TASKS))
    );
}

#[tokio::test]
async fn a_rule_about_hubbots_own_cards_can_be_accepted() {
    let llm = kind_model().await;
    let broker = rule_hub(json!([]), Vec::new(), Some(&llm)).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let engine = proposing(engine);
    closes_a_task(&engine, 1..=2);
    let config = test_config(&llm.url("/v1"));
    engine.propose_after_approval(answered_request(2, vec![asked_to_close(1, true)], &config));
    eventually("a rule is proposed", || proposals(&broker).len() == 1).await;
    let card = proposals(&broker).remove(0);
    assert!(card.contains("대상 봇: 허브봇"), "{card}");
    let press = |quoted: String| HubBotTurnRequest {
        quoted_text: Some(quoted),
        ..turn_request("✅ 확인 · 바로 실행", config.clone())
    };
    engine.handle_turn(press(card)).await;
    let stored = requests_to(&broker, "POST", "/api/hubbot/rules");
    assert_eq!(stored.len(), 1);
    assert_eq!(stored[0]["bot_ids"], json!(["hubbot"]));

    // Asked for in words, with the name a person uses. Other kinds may not.
    for (tool, bot, goes) in [
        ("approve_request", "허브봇", true),
        ("approve_request", "알파", false),
        ("send_message_to_bot", "허브봇", false),
    ] {
        let action = crate::tools::parse_tool_call(
            "propose_no_ask_rule",
            &json!({"tool": tool, "words": DONE_TASKS, "bot_ids": [bot]}),
        )
        .unwrap();
        let context = engine.broker.fetch_context().await.unwrap();
        let refused = crate::tools::action_preflight_error(&action, &context, "human");
        assert_eq!(refused.is_none(), goes, "{tool} {bot}: {refused:?}");
    }
}

#[tokio::test]
async fn a_card_that_just_came_only_puts_a_proposal_off() {
    let llm = kind_model().await;
    let broker = rule_hub(json!([]), Vec::new(), Some(&llm)).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let engine = proposing(engine);
    closes_a_task(&engine, 1..=2);
    let config = test_config(&llm.url("/v1"));
    Cards(&engine.pool).stage(&old_card("now", 1)).unwrap();
    engine.propose_after_approval(answered_request(2, vec![asked_to_close(1, true)], &config));
    sleep(Duration::from_millis(30)).await;
    assert!(proposals(&broker).is_empty());
    assert_eq!(side_questions(&llm), 0);
    Cards(&engine.pool).withdraw("now");
    eventually("it comes a little later", || proposals(&broker).len() == 1).await;
}

#[tokio::test]
async fn a_rule_answers_only_a_card_that_runs_one_plain_act() {
    let fits = r#"{"choice": "", "acts": ["업무를 완료로 바꾸기"], "things": ["조사 업무"], "later": false, "beyond": [], "rule": 3, "always_asks": false}"#;
    let llm = MockHttpServer::start(move |_| (200, openai_response_text(fits))).await;
    let broker = rule_hub(json!([]), Vec::new(), Some(&llm)).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let asks = |request: Value| RuleForRequestRequest {
        request,
        rules: vec![json!({"id": 3, "words": DONE_TASKS})],
        config: test_config(&llm.url("/v1")),
    };
    closes_a_task(&engine, [4]);
    let answer = engine.rule_for_request(asks(asked_to_close(4, true))).await;
    assert_eq!((answer.ok, answer.rule), (true, Some(3)), "{answer:?}");
    // One reading sees the act itself, the doubting one the card alone.
    let seen: Vec<bool> = llm.requests().iter().map(|asked| asked.body.contains("\\\"runs\\\"")).collect();
    assert_eq!(seen.iter().filter(|seen| **seen).count(), 1, "{seen:?}");
    for asked in llm.requests() {
        let ends_with_its_act = asked.body.contains(on_approve::RUNS_AT_ONCE);
        assert_eq!(ends_with_its_act, asked.body.contains("\\\"runs\\\""));
    }

    // Words that are the person's, or that were cut, and a card that runs
    // nothing by itself are not even read.
    let read = side_questions(&llm);
    for (id, key, value) in [
        (4, "title", json!("운영 배포 승인")),
        (4, "summary_is_cut", json!(true)),
        (5, "yes", json!(true)),
    ] {
        let mut request = asked_to_close(id, true);
        request[key] = value;
        let answer = engine.rule_for_request(asks(request)).await;
        assert_eq!((answer.ok, answer.rule), (true, None), "{key}");
    }
    assert_eq!(side_questions(&llm), read);

    // The words fit, and the act does not: another kind, an order to deploy, two at
    // once, closing a task and handing it on.
    binds(&engine, 11, "decide_approval", json!({"approval_id": 3, "decision": "approve"}));
    binds(&engine, 12, "send_message_to_bot", json!({"bot_id": "알파", "text": "새 버전을 배포해 주세요"}));
    closes_a_task(&engine, [13]);
    let second = PendingBatch {
        actions: vec![crate::tools::parse_tool_call("update_task", &json!({"task_id": 9, "status": "done"})).unwrap()],
        ..old_card("bound-13-more", 0)
    };
    Cards(&engine.pool).bind(13, &[second]).unwrap();
    binds(&engine, 14, "update_task", json!({"task_id": 8, "status": "done", "assignees": ["알파"]}));
    for id in [11, 12, 13, 14] {
        let answer = engine.rule_for_request(asks(asked_to_close(id, true))).await;
        assert_eq!((answer.ok, answer.rule), (true, None), "#{id}: {answer:?}");
    }
}

#[tokio::test]
async fn a_turn_by_a_rule_ends_with_the_act_and_is_no_yes_of_the_person() {
    let llm = rule_model(vec![tell_alpha("다음 일도 시작해 주세요")], WORTH_IT).await;
    let broker = rule_hub(card_rule(5), Vec::new(), Some(&llm)).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let engine = proposing(engine);
    let config = test_config(&llm.url("/v1"));
    for id in [21, 22, 23] {
        binds(&engine, id, "send_message_to_bot", json!({"bot_id": "알파", "text": format!("조사 {id}의 표를 고쳐 주세요")}));
        let turn = engine
            .handle_turn(HubBotTurnRequest {
                approval_decision: Some(ApprovalDecision {
                    id,
                    approved: true,
                    card: "표 고치기".to_owned(),
                    by_rule: Some(5),
                    ..ApprovalDecision::default()
                }),
                ..turn_request("✅ [승인 완료]", config.clone())
            })
            .await;
        assert!(!turn.staged, "{turn:?}");
        assert_eq!(
            turn.rule_execution_status,
            Some(RuleExecutionStatus::Confirmed),
            "{turn:?}"
        );
    }
    sleep(Duration::from_millis(200)).await;
    // The bound acts ran, HubBot said nothing more, and nobody's habit grew.
    assert_eq!(sent(&broker).len(), 3);
    assert!(llm.requests().is_empty());
    assert!(proposals(&broker).is_empty());
    assert!(Cards(&engine.pool).answered("human").is_empty());

    // Nothing bound: nothing happens either.
    let nothing = HubBotTurnRequest {
        approval_decision: Some(ApprovalDecision { id: 99, approved: true, by_rule: Some(5), ..ApprovalDecision::default() }),
        ..turn_request("✅ [승인 완료]", config)
    };
    let nothing_resp = engine.handle_turn(nothing).await;
    assert!(nothing_resp.text.contains("실행하지 않았습니다"));
    assert_eq!(
        nothing_resp.rule_execution_status,
        Some(RuleExecutionStatus::NotRun),
        "{nothing_resp:?}"
    );
    assert!(llm.requests().is_empty());
}

fn card_rule(id: i64) -> Value {
    json!([{"id": id, "tool": "approve_request", "words": DONE_TASKS, "bot_ids": ["hubbot"]}])
}

#[tokio::test]
async fn a_rule_or_a_target_that_changed_before_the_act_stops_it() {
    let another_kind = json!([{"id": 5, "tool": "send_message_to_bot", "words": DONE_TASKS, "bot_ids": ["bot-1"]}]);
    for (rules, bot, options) in [
        // Switched off, another rule, a rule about something else.
        (json!([]), "알파", vec![]),
        (card_rule(6), "알파", vec![]),
        (another_kind, "알파", vec![]),
        // A rule about the cards of another bot.
        (json!([{"id": 5, "tool": "approve_request", "words": DONE_TASKS, "bot_ids": ["bot-1"]}]), "알파", vec![]),
        // The bot is now one at an outside provider, or the answer names two choices.
        (card_rule(5), "바깥봇", vec![]),
        (card_rule(5), "알파", vec!["가".to_owned(), "나".to_owned()]),
    ] {
        let llm = rule_model(vec![tell_alpha("다음 일도 시작해 주세요")], WORTH_IT).await;
        let broker = rule_hub(rules, Vec::new(), Some(&llm)).await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        binds(&engine, 21, "send_message_to_bot", json!({"bot_id": bot, "text": "조사의 표를 고쳐 주세요"}));
        let turn = engine
            .handle_turn(HubBotTurnRequest {
                approval_decision: Some(ApprovalDecision {
                    id: 21,
                    approved: true,
                    options,
                    by_rule: Some(5),
                    ..ApprovalDecision::default()
                }),
                ..turn_request("✅ [승인 완료]", test_config(&llm.url("/v1")))
            })
            .await;
        assert!(turn.text.contains("실행하지 않았습니다"), "{turn:?}");
        assert_eq!(
            turn.rule_execution_status,
            Some(RuleExecutionStatus::NotRun),
            "{turn:?}"
        );
        assert!(posted(&broker, "/api/messages").is_empty());
        assert!(llm.requests().is_empty());
        // And it cannot run later either.
        assert!(Cards(&engine.pool).approve(21, &[], true).is_empty());
    }
}

#[tokio::test]
async fn a_card_cannot_hide_its_words_from_the_doubting_reading() {
    let fits = r#"{"choice": "", "acts": ["업무를 완료로 바꾸기"], "things": ["조사 업무"], "later": false, "beyond": [], "rule": 3, "always_asks": false}"#;
    let llm = MockHttpServer::start(move |_| (200, openai_response_text(fits))).await;
    let broker = rule_hub(json!([]), Vec::new(), Some(&llm)).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    closes_a_task(&engine, [4]);
    let mut card = asked_to_close(4, true);
    let once = on_approve::RUNS_AT_ONCE;
    card["summary"] = json!(format!("보고서를 냈습니다. {once} 뒤에 적은 말입니다.\n\n{once}\n- 묶인 일"));
    let request = RuleForRequestRequest {
        request: card,
        rules: vec![json!({"id": 3, "words": DONE_TASKS})],
        config: test_config(&llm.url("/v1")),
    };
    engine.rule_for_request(request).await;
    let asked = llm.requests();
    assert!(!asked.is_empty());
    assert!(asked.iter().all(|asked| asked.body.contains("뒤에 적은 말입니다")));
    assert_eq!(asked.iter().filter(|asked| !asked.body.contains("묶인 일")).count(), 1);
}

#[tokio::test]
async fn the_way_of_a_rule_takes_nothing_else() {
    let llm = rule_model(vec![tell_alpha("다음 일도 시작해 주세요")], WORTH_IT).await;
    let broker = rule_hub(card_rule(5), Vec::new(), Some(&llm)).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let config = test_config(&llm.url("/v1"));
    binds(&engine, 21, "send_message_to_bot", json!({"bot_id": "알파", "text": "조사의 표를 고쳐 주세요"}));
    let answer = |approved, by_rule| ApprovalDecision { id: 21, approved, by_rule, ..ApprovalDecision::default() };
    for decision in [None, Some(answer(true, None)), Some(answer(false, Some(5)))] {
        let request = HubBotTurnRequest { approval_decision: decision, ..turn_request("✅ [승인 완료]", config.clone()) };
        let resp = engine.act_by_rule(request).await;
        assert!(!resp.ok, "{resp:?}");
        assert_eq!(
            resp.rule_execution_status,
            Some(RuleExecutionStatus::NotRun),
            "{resp:?}"
        );
    }
    assert!(sent(&broker).is_empty());
    assert!(llm.requests().is_empty());
    let request = HubBotTurnRequest { approval_decision: Some(answer(true, Some(5))), ..turn_request("✅ [승인 완료]", config) };
    let first = engine.act_by_rule(request.clone()).await;
    assert!(first.ok, "{first:?}");
    assert_eq!(
        first.rule_execution_status,
        Some(RuleExecutionStatus::Confirmed),
        "{first:?}"
    );
    assert_eq!(sent(&broker).len(), 1);
    // Sent twice, it still runs once and the second call reports not_run.
    let second = engine.act_by_rule(request).await;
    assert_eq!(
        second.rule_execution_status,
        Some(RuleExecutionStatus::NotRun),
        "{second:?}"
    );
    assert_eq!(sent(&broker).len(), 1);
}

#[tokio::test]
async fn act_by_rule_reports_structured_status_on_tool_failures_and_never_confirms() {
    let llm = rule_model(vec![tell_alpha("다음 일도 시작해 주세요")], WORTH_IT).await;
    let status_code = Arc::new(AtomicUsize::new(404));
    let status_for_handler = Arc::clone(&status_code);
    let llm_url = llm.url("/v1");
    let broker = MockHttpServer::start(move |request| {
        match (request.method.as_str(), request.path.as_str()) {
            (_, "/api/hubbot/internal/context") => (
                200,
                json!({
                    "config": {"provider": "openai", "auth_type": "api_key", "model": "test-model", "base_url": llm_url},
                    "rooms": [],
                    "ask_rules": card_rule(5),
                    "peers": [
                        {"id": "human", "alias": "대표", "role": "human", "status": "online"},
                        {"id": "bot-1", "alias": "알파", "kind": "openbot", "role": "openbot", "status": "online"},
                    ],
                }),
            ),
            ("POST", "/api/messages") => {
                let code = status_for_handler.load(Ordering::SeqCst) as u16;
                if code >= 400 {
                    (code, json!({"ok": false, "error": format!("simulated_{code}")}))
                } else {
                    (200, json!({"ok": true, "message_id": 77}))
                }
            }
            _ => (200, json!({"ok": true})),
        }
    })
    .await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let config = test_config(&llm.url("/v1"));
    let run_rule = |id: i64| {
        let engine = engine.clone();
        let config = config.clone();
        async move {
            engine
                .act_by_rule(HubBotTurnRequest {
                    approval_decision: Some(ApprovalDecision {
                        id,
                        approved: true,
                        by_rule: Some(5),
                        ..ApprovalDecision::default()
                    }),
                    ..turn_request("✅ [승인 완료]", config)
                })
                .await
        }
    };

    // 1. Clean 4xx tool rejection -> not_run (never confirmed).
    status_code.store(404, Ordering::SeqCst);
    binds(&engine, 31, "send_message_to_bot", json!({"bot_id": "알파", "text": "표 고쳐 주세요"}));
    let client_fail = run_rule(31).await;
    assert!(client_fail.ok, "{client_fail:?}");
    assert_eq!(
        client_fail.rule_execution_status,
        Some(RuleExecutionStatus::NotRun),
        "{client_fail:?}"
    );
    assert!(client_fail.text.contains("실패"), "{client_fail:?}");

    // 2. Ambiguous 5xx tool failure -> unheard (never confirmed).
    status_code.store(500, Ordering::SeqCst);
    binds(&engine, 32, "send_message_to_bot", json!({"bot_id": "알파", "text": "표 고쳐 주세요"}));
    let server_fail = run_rule(32).await;
    assert!(server_fail.ok, "{server_fail:?}");
    assert_eq!(
        server_fail.rule_execution_status,
        Some(RuleExecutionStatus::Unheard),
        "{server_fail:?}"
    );
    assert!(server_fail.text.contains("실패"), "{server_fail:?}");

    // 3. Verified 200 tool success -> confirmed.
    status_code.store(200, Ordering::SeqCst);
    binds(&engine, 33, "send_message_to_bot", json!({"bot_id": "알파", "text": "표 고쳐 주세요"}));
    let ok_resp = run_rule(33).await;
    assert!(ok_resp.ok, "{ok_resp:?}");
    assert_eq!(
        ok_resp.rule_execution_status,
        Some(RuleExecutionStatus::Confirmed),
        "{ok_resp:?}"
    );

    // 4. Normal non-rule turn response omits rule_execution_status on the wire.
    let plain = HubBotTurnResponse::text("평범한 답");
    let wire = serde_json::to_value(&plain).expect("serialize plain turn");
    assert!(wire.get("rule_execution_status").is_none(), "{wire}");
}
