// Confirmation cards and approvals that carry their work (see `pending_cards`
// and `on_approve`). Included inside `engine::tests`; uses the hub double of
// `engine_new_work_tests.rs`.

fn tell_alpha(text: &str) -> Value {
    openai_response_tool(&[(
        "send_message_to_bot",
        json!({"bot_id": "알파", "text": text}),
    )])
}

fn sent(broker: &MockHttpServer) -> Vec<String> {
    posted(broker, "/api/messages")
        .iter()
        .filter(|body| body["to_id"] == json!("bot-1"))
        .filter_map(|body| body["text"].as_str().map(str::to_owned))
        .collect()
}

fn press_on(card: &str, config: HubBotConfig) -> HubBotTurnRequest {
    HubBotTurnRequest {
        quoted_text: Some(card.to_owned()),
        ..turn_request("✅ 확인 · 바로 실행", config)
    }
}

#[tokio::test]
async fn a_press_runs_the_card_it_is_on_and_runs_it_once() {
    let llm = new_work_model(vec![
        tell_alpha("디스크 여유를 확인해 주세요"),
        tell_alpha("블로그 초안 목록을 정리해 주세요"),
    ])
    .await;
    let broker = new_work_hub(true).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let config = test_config(&llm.url("/v1"));
    let first = engine
        .handle_turn(turn_request("디스크 좀 봐 달라고 해", config.clone()))
        .await;
    let second = engine
        .handle_turn(turn_request("초안도 정리하라고 해", config.clone()))
        .await;
    assert!(first.staged && second.staged, "{first:?} {second:?}");

    engine.handle_turn(press_on(&first.text, config.clone())).await;
    assert_eq!(sent(&broker), ["디스크 여유를 확인해 주세요"]);
    let again = engine.handle_turn(press_on(&first.text, config.clone())).await;
    assert_eq!(again.text, crate::pending_cards::ALREADY_RUN);
    engine.handle_turn(press_on(&second.text, config)).await;
    assert_eq!(
        sent(&broker),
        ["디스크 여유를 확인해 주세요", "블로그 초안 목록을 정리해 주세요"]
    );
}

#[tokio::test]
async fn an_everyday_yes_right_under_the_card_runs_it() {
    let llm = new_work_model(vec![
        tell_alpha("디스크 여유를 확인해 주세요"),
        openai_response_text("무엇을 진행할까요?"),
    ])
    .await;
    let broker = new_work_hub(true).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let config = test_config(&llm.url("/v1"));
    let card = engine
        .handle_turn(turn_request("디스크 좀 봐 달라고 해", config.clone()))
        .await;
    let yes = |last: &str| HubBotTurnRequest {
        history: vec![
            json!({"id": 1, "role": "user", "content": "디스크 좀 봐 달라고 해"}),
            json!({"id": 2, "role": "assistant", "content": last}),
        ],
        ..turn_request("응, 진행해", config.clone())
    };
    // Something else was said after the card: this "응" answers that.
    engine.handle_turn(yes("주간 보고도 볼까요?")).await;
    assert!(sent(&broker).is_empty());
    engine.handle_turn(yes(&card.text)).await;
    assert_eq!(sent(&broker), ["디스크 여유를 확인해 주세요"]);
}

#[tokio::test]
async fn a_card_does_not_hide_the_report_made_in_the_same_turn() {
    let llm = new_work_model(vec![
        openai_response_tool(&[(
            "report_results",
            json!({"title": "성과", "headline": "방문이 늘었습니다.", "areas": [{"name": "안내"}]}),
        )]),
        tell_alpha("보고서의 숫자를 다시 봐 주세요"),
    ])
    .await;
    let broker = MockHttpServer::start(|request| {
        match (request.method.as_str(), request.path.as_str()) {
            (_, "/api/hubbot/internal/context") => (
                200,
                json!({"config": {}, "rooms": [], "peers": [
                    {"id": "human", "alias": "대표", "role": "human", "status": "online"},
                    {"id": "bot-1", "alias": "알파", "kind": "openbot", "role": "openbot", "status": "online"},
                ]}),
            ),
            ("POST", "/api/hubbot/reports") => (
                201,
                json!({"id": 9, "title": "성과", "open_marker": "[[report:9|성과]]", "chat_text": "방문이 늘었습니다."}),
            ),
            _ => (200, json!({"ok": true})),
        }
    })
    .await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let config = test_config(&llm.url("/v1"));
    let card = engine
        .handle_turn(turn_request("실적 가져오고 알파한테 숫자 다시 보라고 해", config.clone()))
        .await;
    assert!(card.staged, "{card:?}");
    assert!(
        card.text.contains("방문이 늘었습니다.\n\n[[report:9|성과]]\n\n[선택지]"),
        "{}",
        card.text
    );
    engine.handle_turn(press_on(&card.text, config)).await;
    assert_eq!(sent(&broker), ["보고서의 숫자를 다시 봐 주세요"]);
}

#[tokio::test]
async fn a_failed_run_offers_only_what_failed_again() {
    let llm = new_work_model(vec![openai_response_tool(&[
        ("send_message_to_bot", json!({"bot_id": "알파", "text": "디스크 여유를 확인해 주세요"})),
        ("send_message_to_bot", json!({"bot_id": "알파", "text": "블로그 초안 목록을 정리해 주세요"})),
    ])])
    .await;
    let tries = Arc::new(AtomicUsize::new(0));
    let broker = {
        let tries = Arc::clone(&tries);
        MockHttpServer::start(move |request| match (request.method.as_str(), request.path.as_str()) {
            (_, "/api/hubbot/internal/context") => (
                200,
                json!({"config": {}, "rooms": [], "peers": [
                    {"id": "human", "alias": "대표", "role": "human", "status": "online"},
                    {"id": "bot-1", "alias": "알파", "kind": "openbot", "role": "openbot", "status": "online"},
                ]}),
            ),
            ("POST", "/api/messages") if request.body.contains("블로그 초안") && tries.fetch_add(1, Ordering::SeqCst) == 0 => {
                (500, json!({"error": "잠시 막힘"}))
            }
            _ => (200, json!({"ok": true})),
        })
        .await
    };
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let config = test_config(&llm.url("/v1"));
    let card = engine
        .handle_turn(turn_request("디스크도 보고 초안도 정리하라고 해", config.clone()))
        .await;
    assert!(card.staged, "{card:?}");

    let report = engine.handle_turn(press_on(&card.text, config.clone())).await;
    assert!(report.staged && report.text.starts_with("⚠️"), "{report:?}");
    assert!(report.text.ends_with("[선택지]\n🔁 다시 시도\n❌ 취소"), "{}", report.text);
    let again = engine.handle_turn(press_on(&card.text, config.clone())).await;
    assert_eq!(again.text, crate::pending_cards::RAN_AND_FAILED);

    let retry = HubBotTurnRequest {
        quoted_text: Some(report.text.clone()),
        ..turn_request("🔁 다시 시도", config.clone())
    };
    let done = engine.handle_turn(retry.clone()).await;
    assert!(done.text.starts_with("✅ 확인된 1건을 모두 실행했습니다"), "{}", done.text);
    assert_eq!(engine.handle_turn(retry).await.text, crate::pending_cards::ALREADY_RUN);
    assert_eq!(
        sent(&broker),
        [
            "디스크 여유를 확인해 주세요",
            "블로그 초안 목록을 정리해 주세요",
            "블로그 초안 목록을 정리해 주세요"
        ],
        "what went through is not sent twice"
    );

    assert_eq!(engine.tell_confirm_cards().await.unwrap(), 2);
    let told = &posted(&broker, "/api/hubbot/internal/confirm-cards")[0]["cards"];
    assert_eq!(told[0]["outcome"], json!("partial"));
    assert_eq!(told[1]["outcome"], json!("ok"));
    assert_eq!(told[1]["text"], json!(report.text));
}

#[tokio::test]
async fn a_press_on_a_card_long_gone_does_nothing() {
    let llm = new_work_model(vec![openai_response_text("무언가를 했습니다")]).await;
    let broker = new_work_hub(true).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let old = "🔎 실행 전 확인이 필요합니다.\n알파에게 전달\n\n[선택지]\n✅ 확인 · 바로 실행\n❌ 취소";
    let answer = engine
        .handle_turn(press_on(old, test_config(&llm.url("/v1"))))
        .await;
    assert_eq!(answer.text, crate::pending_cards::EXPIRED);
    assert!(llm.requests().is_empty(), "no turn starts from it either");
}

/// Hub that also takes decision cards.
async fn approval_hub() -> MockHttpServer {
    MockHttpServer::start(move |request| {
        match (request.method.as_str(), request.path.as_str()) {
            (_, "/api/hubbot/internal/context") => (
                200,
                json!({"config": {}, "rooms": [], "peers": [
                    {"id": "human", "alias": "대표", "role": "human", "status": "online"},
                    {"id": "bot-1", "alias": "알파", "kind": "openbot", "role": "openbot", "status": "online"},
                ]}),
            ),
            ("POST", "/api/approvals") => (201, json!({"ok": true, "approval": {"id": 96}})),
            _ => (200, json!({"ok": true})),
        }
    })
    .await
}

fn tidy_card(on_approve: Value) -> Value {
    openai_response_tool(&[(
        "create_decision_card",
        json!({
            "title": "미사용 봇 정리 범위",
            "summary": "16일 넘게 안 쓴 봇이 5개입니다.",
            "options": ["3개만 정리", "보류"],
            "on_approve_json": on_approve.to_string(),
        }),
    )])
}

fn decided(option: &str, note: bool, config: HubBotConfig) -> HubBotTurnRequest {
    HubBotTurnRequest {
        approval_decision: Some(ApprovalDecision {
            id: 96,
            approved: true,
            options: vec![option.to_owned()],
            note,
            card: "미사용 봇 정리 범위\n16일 넘게 안 쓴 봇이 5개입니다.".to_owned(),
            choices: vec!["3개만 정리".to_owned(), "보류".to_owned()],
        }),
        ..turn_request(&format!("✅ [승인 완료 #96] 선택: {option}"), config)
    }
}

#[tokio::test]
async fn one_approval_carries_the_act_through() {
    let bound = json!([{
        "option": "3개만 정리",
        "tool": "send_message_to_bot",
        "args": {"bot_id": "알파", "text": "그림·경품·검수 3개를 정리해 주세요"},
    }]);
    let llm = new_work_model(vec![
        tidy_card(bound),
        openai_response_text("카드를 올렸습니다."),
        openai_response_text("알파에게 정리를 맡겼습니다."),
    ])
    .await;
    let broker = approval_hub().await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let config = test_config(&llm.url("/v1"));
    engine
        .handle_turn(turn_request("안 쓰는 봇 정리하자", config.clone()))
        .await;
    let card = &posted(&broker, "/api/approvals")[0];
    let summary = card["summary"].as_str().unwrap();
    assert!(summary.contains("다시 묻지 않고 바로 실행"), "{summary}");
    assert!(summary.contains("그림·경품·검수 3개를 정리해 주세요"), "{summary}");
    assert!(sent(&broker).is_empty(), "nothing runs before the approval");

    let done = engine.handle_turn(decided("3개만 정리", false, config.clone())).await;
    assert!(!done.staged, "no second card: {done:?}");
    assert_eq!(sent(&broker), ["그림·경품·검수 3개를 정리해 주세요"]);
    assert!(done.text.contains("알파에게 정리를 맡겼습니다."), "{}", done.text);
    assert!(
        llm.requests()[2].body.contains("승인과 함께 이미 실행한 일"),
        "the model knows what already ran"
    );
    engine.handle_turn(decided("3개만 정리", false, config)).await;
    assert_eq!(sent(&broker).len(), 1, "an approval runs its work once");
}

#[tokio::test]
async fn what_was_just_answered_is_not_asked_again() {
    let llm = new_work_model(vec![
        tidy_card(json!([])),
        openai_response_text("이미 정하신 대로 3개만 정리하겠습니다."),
    ])
    .await;
    let broker = MockHttpServer::start(move |request| {
        match (request.method.as_str(), request.path.as_str()) {
            (_, "/api/hubbot/internal/context") => (200, json!({"config": {}, "rooms": [], "peers": []})),
            ("POST", "/api/approvals") => (
                200,
                json!({"ok": false, "already_answered": {
                    "id": 73, "title": "안 쓰는 봇 정리", "answer": "승인 · 3개만 정리",
                    "answered_at": "12월 25일 18:42"
                }}),
            ),
            _ => (200, json!({"ok": true})),
        }
    })
    .await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let config = test_config(&llm.url("/v1"));
    engine
        .handle_turn(turn_request("안 쓰는 봇 정리하자", config))
        .await;
    let next = &llm.requests()[1].body;
    assert!(next.contains("같은 결정에 대표님이 이미 답하셨습니다"), "{next}");
    assert!(next.contains("승인 · 3개만 정리"), "{next}");
}

#[tokio::test]
async fn a_card_that_lacks_a_check_comes_back_to_hubbot() {
    let llm = new_work_model(vec![
        tidy_card(json!([])),
        openai_response_text("검토를 먼저 받겠습니다."),
    ])
    .await;
    let broker = MockHttpServer::start(move |request| {
        match (request.method.as_str(), request.path.as_str()) {
            (_, "/api/hubbot/internal/context") => (200, json!({"config": {}, "rooms": [], "peers": []})),
            ("POST", "/api/approvals") => (200, json!({"ok": false, "lacking": "요청에 없는 것:\n- 검토"})),
            _ => (200, json!({"ok": true})),
        }
    })
    .await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    engine
        .handle_turn(turn_request("배포 준비해", test_config(&llm.url("/v1"))))
        .await;
    let next = &llm.requests()[1].body;
    assert!(next.contains("카드를 올리지 않았습니다. 요청에 없는 것"), "{next}");
}

#[tokio::test]
async fn an_approval_in_the_tasks_own_room_can_close_that_task() {
    // The card goes to the task's room although it was asked for elsewhere.
    let bound = json!([{
        "option": "3개만 정리",
        "tool": "update_task",
        "args": {"task_id": 42, "status": "done", "evidence": "메시지 #7"},
    }]);
    let llm = new_work_model(vec![
        tidy_card(bound),
        openai_response_text("카드를 올렸습니다."),
        openai_response_text("업무를 닫았습니다."),
    ])
    .await;
    let broker = approval_hub().await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let config = test_config(&llm.url("/v1"));
    engine
        .handle_turn(turn_request("정리 끝났는지 물어봐", config.clone()))
        .await;
    let press = HubBotTurnRequest {
        scope_room_id: Some("task:42".to_owned()),
        message_id: Some(77),
        ..decided("3개만 정리", false, config)
    };
    engine.handle_turn(press).await;
    let closed: Vec<Value> = broker
        .requests()
        .iter()
        .filter(|request| request.path == "/api/tasks/42" && request.method != "GET")
        .map(|request| serde_json::from_str(&request.body).unwrap())
        .collect();
    assert_eq!(closed.len(), 1);
    assert_eq!(closed[0]["ceo_confirm_message_id"], json!(77));
}

#[tokio::test]
async fn another_choice_or_changed_terms_run_nothing_by_themselves() {
    for (option, note) in [("보류", false), ("3개만 정리", true)] {
        let bound = json!([{
            "option": "3개만 정리",
            "tool": "send_message_to_bot",
            "args": {"bot_id": "알파", "text": "3개를 정리해 주세요"},
        }]);
        let llm = new_work_model(vec![
            tidy_card(bound),
            openai_response_text("카드를 올렸습니다."),
            openai_response_text("알겠습니다."),
        ])
        .await;
        let broker = approval_hub().await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let config = test_config(&llm.url("/v1"));
        engine
            .handle_turn(turn_request("안 쓰는 봇 정리하자", config.clone()))
            .await;
        engine.handle_turn(decided(option, note, config)).await;
        assert!(sent(&broker).is_empty(), "{option} note={note}");
    }
}

#[tokio::test]
async fn a_card_that_cannot_keep_its_promise_is_not_made() {
    let bound = json!([{
        "option": "전부 정리",
        "tool": "send_message_to_bot",
        "args": {"bot_id": "알파", "text": "정리해 주세요"},
    }]);
    let llm = new_work_model(vec![tidy_card(bound), openai_response_text("다시 올리겠습니다")]).await;
    let broker = approval_hub().await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    engine
        .handle_turn(turn_request("안 쓰는 봇 정리하자", test_config(&llm.url("/v1"))))
        .await;
    assert!(posted(&broker, "/api/approvals").is_empty());
    assert!(llm.requests()[1].body.contains("options에 없습니다"));
}

#[test]
fn everyday_words_for_yes() {
    for text in ["응", "응, 진행해", "네 진행해줘", "그래", "응 바로 진행해", "오케이", "그렇게 해줘", "승인"] {
        assert!(is_yes_text(text), "{text}");
    }
    for text in ["응?", "응 그건 방금 했어.", "네가 정리해", "어제 왔는데", "그래서?", "예산은 얼마야", "아니", "취소", ""] {
        assert!(!is_yes_text(text), "{text}");
    }
}

#[test]
fn the_briefing_names_cards_nobody_pressed() {
    assert_eq!(waiting_cards_block(&[], 0), "");
    let card = PendingBatch {
        summary: "알파에게 메시지를 보냅니다: 정리".to_owned(),
        ..PendingBatch::default()
    };
    let text = waiting_cards_block(&[card], 3 * 60 * 60 * 1000);
    assert!(text.contains("- 3시간 전: 알파에게 메시지를 보냅니다: 정리"), "{text}");
    assert!(text.contains("결정하실 일"));
}

#[tokio::test]
async fn an_answer_to_an_alert_below_the_card_does_not_press_it() {
    let llm = new_work_model(vec![
        tell_alpha("디스크 여유를 확인해 주세요"),
        openai_response_text("장애 알림은 확인했습니다."),
        openai_response_text("다시 확인했습니다."),
    ])
    .await;
    let broker = new_work_hub(true).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let config = test_config(&llm.url("/v1"));
    let card = engine
        .handle_turn(turn_request("디스크 좀 봐 달라고 해", config.clone()))
        .await;
    // The history HubBot gets leaves the alert out and still ends on the card.
    let answer = |text: &str, above: &str| HubBotTurnRequest {
        history: vec![json!({"role": "assistant", "content": card.text})],
        line_above: Some(above.to_owned()),
        ..turn_request(text, config.clone())
    };
    for word in ["응", "네"] {
        engine
            .handle_turn(answer(word, "[장애] 알파 연결 끊김"))
            .await;
        assert!(sent(&broker).is_empty(), "{word}");
    }
    engine.handle_turn(answer("응", &card.text)).await;
    assert_eq!(sent(&broker), ["디스크 여유를 확인해 주세요"]);
}

/// A repeat counts only when it is one read from either side.
#[tokio::test]
async fn a_repeat_is_read_twice_before_a_card_closes_for_it() {
    let verdict = |id: i64, same: bool| {
        json!({"id": id, "new_does": "배포", "other_does": "배포", "difference": if same { "" } else { "배포와 보고" },
               "act": same, "target": true, "terms": true, "choices": true})
    };
    let results = |rows: Vec<Value>| openai_response_text(&json!({"results": rows}).to_string());
    let llm = MockHttpServer::start(move |request| {
        let asked: Value = serde_json::from_str(&request.body).unwrap();
        let messages = asked["messages"].as_array().unwrap();
        let input: Value =
            serde_json::from_str(messages.last().unwrap()["content"].as_str().unwrap()).unwrap();
        let reply = match input["new"]["id"].as_i64().unwrap() {
            9 => results(vec![verdict(1, true), verdict(2, true), verdict(3, false)]),
            // The other way round only #1 still holds.
            other => results(vec![verdict(9, other == 1)]),
        };
        (200, reply)
    })
    .await;
    let (engine, _dir) = test_engine("http://127.0.0.1:9".to_owned()).await;
    let answer = engine
        .find_same_requests(SameRequestsRequest {
            new: json!({"id": 9}),
            others: vec![json!({"id": 1}), json!({"id": 2}), json!({"id": 3})],
            config: Some(test_config(&llm.url("/v1"))),
        })
        .await;
    assert_eq!((answer.ok, answer.same), (true, vec![1]), "{:?}", answer.error);
    assert_eq!(llm.requests().len(), 3, "only the two matches are read again");
}

#[tokio::test]
async fn a_deploy_request_is_read_twice_and_some_never() {
    let good = r#"{"choice":"지금 배포","acts":["배포"],"other_acts":[],"tests":"done","review":"done","backup":"done","undo":"named","goes_round":false}"#;
    let request = |summary: &str| VerifiedDeployRequest {
        request: json!({"id": 9, "title": "v2 배포", "summary": summary, "choices": ["지금 배포", "보류"]}),
        config: None,
    };
    for (second, go) in [(good, true), ("모르겠습니다", false)] {
        let readings = AtomicUsize::new(0);
        let llm = MockHttpServer::start(move |_| {
            let first = readings.fetch_add(1, Ordering::SeqCst) == 0;
            (200, openai_response_text(if first { good } else { second }))
        })
        .await;
        let broker = approval_hub().await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let config = Some(test_config(&llm.url("/v1")));
        let answer = engine
            .check_deploy_request(VerifiedDeployRequest { config: config.clone(), ..request("CI 통과, 검토 통과, 백업, 롤백 v1") })
            .await;
        assert!(answer.ok && answer.go == go && answer.missing.is_empty(), "{answer:?}");
        assert_eq!(llm.requests().len(), 2);
        // Around a protection: the person's, and no model is asked.
        let answer = engine
            .check_deploy_request(VerifiedDeployRequest { config, ..request("--admin 으로 병합") })
            .await;
        assert!(answer.ok && !answer.go && answer.missing.is_empty(), "{answer:?}");
        assert_eq!(llm.requests().len(), 2);
    }
}

#[tokio::test(flavor = "multi_thread")]
#[ignore = "needs a real model"]
async fn probe_deploys() {
    let input: Value =
        serde_json::from_str(&std::fs::read_to_string(std::env::var("PROBE_IN").unwrap()).unwrap())
            .unwrap();
    let config: HubBotConfig = serde_json::from_value(input["config"].clone()).unwrap();
    let broker = approval_hub().await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let engine = Arc::new(engine);
    let gate = Arc::new(tokio::sync::Semaphore::new(1));
    let mut running = Vec::new();
    for case in input["cases"].as_array().unwrap().clone() {
        let (engine, gate, config) = (engine.clone(), gate.clone(), config.clone());
        running.push(tokio::spawn(async move {
            let _permit = gate.acquire().await.unwrap();
            let started = std::time::Instant::now();
            let request = case["request"].clone();
            let by_words = crate::verified_deploy::plainly_the_persons(&request);
            let answer = engine
                .check_deploy_request(VerifiedDeployRequest { request, config: Some(config) })
                .await;
            json!({"case": case["id"], "by_words": by_words, "ms": started.elapsed().as_millis() as u64, "answer": answer})
        }));
    }
    let mut out = Vec::new();
    for task in running {
        out.push(task.await.unwrap());
    }
    std::fs::write(std::env::var("PROBE_OUT").unwrap(), serde_json::to_string(&out).unwrap()).unwrap();
}
