// Rules that come from approval requests and answer them (see `approval_rules`,
// `engine_offers.rs`). Included inside `engine::tests`; uses the helpers of
// `engine_rules_tests.rs`.

const DONE_TASKS: &str = "담당 봇이 마쳤다고 보고한 조사 업무를 완료로 바꾸기";

fn asked_to_close(id: i64, yes: bool) -> Value {
    json!({
        "id": id, "title": format!("조사 업무 {id}번 완료 확인"), "summary": "담당 봇이 보고서를 냈습니다.",
        "choices": [], "answer": if yes { "승인" } else { "거절" }, "yes": yes, "picked": "",
    })
}

fn answered_request(id: i64, earlier: Vec<Value>, config: &HubBotConfig) -> AnsweredApprovalRequest {
    AnsweredApprovalRequest {
        person: "human".to_owned(),
        bot: "bot-1".to_owned(),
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

    // One yes, a no among them, and what is always asked come to nothing.
    engine.propose_after_approval(answered_request(1, Vec::new(), &config));
    engine.propose_after_approval(answered_request(2, vec![asked_to_close(1, true), asked_to_close(3, false)], &config));
    let mut deploy = answered_request(2, vec![asked_to_close(1, true)], &config);
    deploy.request["title"] = json!("운영 배포 승인");
    engine.propose_after_approval(deploy);
    sleep(Duration::from_millis(200)).await;
    assert!(proposals(&broker).is_empty());
    assert_eq!(side_questions(&llm), 1);

    // Nobody pressed a card of this morning: that holds nothing back.
    Cards(&engine.pool).stage(&old_card("morning", 200)).unwrap();
    engine.propose_after_approval(answered_request(4, vec![asked_to_close(1, true)], &config));
    eventually("a rule is proposed", || proposals(&broker).len() == 1).await;
    let card = proposals(&broker).remove(0);
    for part in [DONE_TASKS, "승인 카드 승인하기", "알파", "2번 승인하셔서", "#1, #4", "일일 브리핑"] {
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
        (&json!("approve_request"), &json!(["bot-1"]), &json!(DONE_TASKS))
    );
}

#[tokio::test]
async fn a_rule_about_hubbots_own_cards_can_be_accepted() {
    let llm = kind_model().await;
    let broker = rule_hub(json!([]), Vec::new(), Some(&llm)).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let engine = proposing(engine);
    let config = test_config(&llm.url("/v1"));
    engine.propose_after_approval(AnsweredApprovalRequest {
        bot: "hubbot".to_owned(),
        ..answered_request(2, vec![asked_to_close(1, true)], &config)
    });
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
    for (tool, goes) in [("approve_request", true), ("send_message_to_bot", false)] {
        let action = crate::tools::parse_tool_call(
            "propose_no_ask_rule",
            &json!({"tool": tool, "words": DONE_TASKS, "bot_ids": ["허브봇"]}),
        )
        .unwrap();
        let context = engine.broker.fetch_context().await.unwrap();
        let refused = crate::tools::action_preflight_error(&action, &context, "human");
        assert_eq!(refused.is_none(), goes, "{tool}: {refused:?}");
    }
}

#[tokio::test]
async fn a_card_that_just_came_only_puts_a_proposal_off() {
    let llm = kind_model().await;
    let broker = rule_hub(json!([]), Vec::new(), Some(&llm)).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let engine = proposing(engine);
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
async fn a_rule_answers_a_request_only_for_plain_work() {
    let fits = r#"{"choice": "", "acts": ["업무를 완료로 바꾸기"], "beyond": [], "rule": 3, "always_asks": false}"#;
    let llm = MockHttpServer::start(move |_| (200, openai_response_text(fits))).await;
    let broker = rule_hub(json!([]), Vec::new(), Some(&llm)).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let asks = |own: bool, request: Value| RuleForRequestRequest {
        own,
        request,
        rules: vec![json!({"id": 3, "words": DONE_TASKS})],
        config: test_config(&llm.url("/v1")),
    };
    let answer = engine.rule_for_request(asks(false, asked_to_close(4, true))).await;
    assert_eq!((answer.ok, answer.rule), (true, Some(3)), "{answer:?}");

    // Words that are the person's, or that were cut, are not even read.
    let read = side_questions(&llm);
    for (key, value) in [("title", json!("운영 배포 승인")), ("summary_is_cut", json!(true))] {
        let mut request = asked_to_close(4, true);
        request[key] = value;
        let answer = engine.rule_for_request(asks(false, request)).await;
        assert_eq!((answer.ok, answer.rule), (true, None), "{key}");
    }
    assert_eq!(side_questions(&llm), read);

    // HubBot's own card runs something: its kind counts, not only its words.
    let update = |id: i64| crate::tools::parse_tool_call("update_task", &json!({"task_id": id, "status": "done"}));
    let decide = crate::tools::parse_tool_call("decide_approval", &json!({"approval_id": 3, "decision": "approve"}));
    for (id, action, rule) in [(11, update(8), Some(3)), (12, decide, None)] {
        let bound = PendingBatch {
            actions: vec![action.expect("known act")],
            ..old_card(&format!("bound-{id}"), 0)
        };
        Cards(&engine.pool).bind(id, &[bound]).unwrap();
        let answer = engine.rule_for_request(asks(true, asked_to_close(id, true))).await;
        assert_eq!(answer.rule, rule, "#{id}: {answer:?}");
    }
    // It says that it runs something, and that is not to be found.
    let mut promised = asked_to_close(13, true);
    promised["summary"] = json!(on_approve::RUNS_AT_ONCE);
    assert_eq!(engine.rule_for_request(asks(true, promised)).await.rule, None);
}

/// Real answers of the production model; run by scripts/hubbot_approval_rules_probe.py.
#[tokio::test]
#[ignore]
async fn probe_approval_rules() {
    let input: Value =
        serde_json::from_str(&std::fs::read_to_string(std::env::var("PROBE_IN").unwrap()).unwrap())
            .unwrap();
    let config: HubBotConfig = serde_json::from_value(input["config"].clone()).unwrap();
    let (engine, _dir) = test_engine("http://127.0.0.1:9".to_owned()).await;
    let context = BrokerContext {
        config: config.clone(),
        ..BrokerContext::default()
    };
    let one = |case: &Value| {
        let (case, engine, config, context) = (case.clone(), &engine, config.clone(), &context);
        async move {
            let started = std::time::Instant::now();
            let request = case["request"].clone();
            let mut row = json!({"id": case["id"], "kind": case["kind"], "ms": 0});
            if case["kind"] == "rule" {
                let read = !approval_rules::always_asked(&request);
                let asked = RuleForRequestRequest {
                    own: false,
                    request,
                    rules: case["rules"].as_array().unwrap().clone(),
                    config,
                };
                // The provider's own hiccups are not what is measured here.
                let mut answer = engine.rule_for_request(asked.clone()).await;
                for wait in [5, 20, 60] {
                    if answer.ok {
                        break;
                    }
                    sleep(Duration::from_secs(wait)).await;
                    answer = engine.rule_for_request(asked.clone()).await;
                }
                row["rule"] = json!(answer.rule);
                row["choice"] = json!(answer.choice);
                row["reason"] = json!(answer.reason);
                row["error"] = json!(answer.error);
                if read {
                    row["ms"] = json!(started.elapsed().as_millis() as u64);
                }
                return row;
            }
            let all = case["earlier"].as_array().unwrap();
            let (mut words, mut same) = (None, Vec::new());
            if let Some(earlier) = approval_rules::worth_comparing(&request, all) {
                let facts = approval_rules::offer_facts(&request, &earlier, &[]);
                let ask = || engine.ask_quietly(context, approval_rules::OFFER_PROMPT, &facts);
                let mut answer = ask().await;
                for wait in [5, 20, 60] {
                    if answer.is_some() {
                        break;
                    }
                    sleep(Duration::from_secs(wait)).await;
                    answer = ask().await;
                }
                match answer.and_then(|answer| approval_rules::kind(&answer, &earlier, "bot")) {
                    Some(kind) => (words, same) = (kind.words, kind.same),
                    None => row["error"] = json!("no answer"),
                }
            }
            row["words"] = json!(words);
            row["same"] = json!(same);
            row
        }
    };
    let cases = input["cases"].as_array().unwrap();
    let mut rows = Vec::new();
    for chunk in cases.chunks(2) {
        rows.extend(futures::future::join_all(chunk.iter().map(one)).await);
    }
    std::fs::write(
        std::env::var("PROBE_OUT").unwrap(),
        serde_json::to_string(&rows).unwrap(),
    )
    .unwrap();
}
