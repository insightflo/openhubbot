// Work done without a card (see `autonomy` and `engine_autonomy.rs`).
// Included inside `engine::tests`; uses the hub double of
// `engine_new_work_tests.rs` and the helpers of `engine_card_tests.rs`.

/// Model double: `rounds` for HubBot itself, `verdict` for the reader.
async fn alone_model(rounds: Vec<Value>, verdict: &'static str) -> MockHttpServer {
    let calls = AtomicUsize::new(0);
    MockHttpServer::start(move |request| {
        if request.body.contains("needs_person을 true로") {
            return (200, openai_response_text(verdict));
        }
        let call = calls.fetch_add(1, Ordering::SeqCst);
        (200, rounds[call.min(rounds.len() - 1)].clone())
    })
    .await
}

const SAFE: &str = r#"{"needs_person": false, "asked_for": false}"#;
const ASKED: &str = r#"{"needs_person": false, "asked_for": true}"#;
const PERSON: &str = r#"{"needs_person": true, "asked_for": true}"#;

fn alone(llm: &MockHttpServer) -> HubBotConfig {
    HubBotConfig {
        action_autonomy: "operator".to_owned(),
        ..test_config(&llm.url("/v1"))
    }
}

fn read_by_the_reader(llm: &MockHttpServer) -> usize {
    llm.requests()
        .iter()
        .filter(|request| request.body.contains("needs_person을 true로"))
        .count()
}

#[tokio::test]
async fn reversible_work_is_done_without_a_card_only_when_switched_on() {
    let text = "디스크 여유를 확인해 주세요";
    for on in [false, true] {
        let llm = alone_model(
            vec![tell_alpha(text), openai_response_text("알파에게 물었습니다.")],
            SAFE,
        )
        .await;
        let broker = new_work_hub(true).await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let config = if on { alone(&llm) } else { test_config(&llm.url("/v1")) };
        let turn = engine.handle_turn(turn_request("디스크 좀 봐 달라고 해", config)).await;
        assert_eq!(turn.staged, !on, "{turn:?}");
        assert_eq!(sent(&broker).len(), usize::from(on));
        assert_eq!(read_by_the_reader(&llm), usize::from(on));
        let done = own_acts_block(&engine.pool, now_ms());
        assert_eq!(done.contains("묻지 않고 처리한 일 1건"), on, "{done}");
    }
}

#[tokio::test]
async fn whatever_is_the_persons_still_gets_a_card() {
    // What the model wants to do, what the reader says, whether it is read.
    let cases = [
        // A plain order to publish needs no reader to stop it.
        (tell_alpha("블로그 글을 지금 발행해 주세요"), SAFE, false),
        // The reader sees what the words hide.
        (tell_alpha("준비된 글을 세상에 내보내 주세요"), PERSON, true),
        // No clear answer is a no.
        (tell_alpha("현황을 알려 주세요"), "괜찮아 보입니다", true),
        (tell_alpha("현황을 알려 주세요"), r#"{"needs_person": false}"#, true),
        (
            openai_response_tool(&[("delete_routine", json!({"routine_id": 3}))]),
            SAFE,
            false,
        ),
        (
            openai_response_tool(&[("interrupt_peer", json!({"peer_id": "알파"}))]),
            SAFE,
            false,
        ),
    ];
    for (act, verdict, read) in cases {
        let label = act.to_string();
        let llm = alone_model(vec![act, openai_response_text("끝")], verdict).await;
        let broker = new_work_hub(true).await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let turn = engine.handle_turn(turn_request("알아서 해", alone(&llm))).await;
        assert!(turn.staged, "{label}: {turn:?}");
        assert!(sent(&broker).is_empty(), "{label}");
        assert_eq!(read_by_the_reader(&llm) > 0, read, "{label}");
    }
}

#[tokio::test]
async fn what_follows_a_card_waits_on_it() {
    let llm = alone_model(
        vec![openai_response_tool(&[
            ("delete_routine", json!({"routine_id": 3})),
            (
                "send_message_to_bot",
                json!({"bot_id": "알파", "text": "루틴이 없어졌으니 목록을 다시 확인해 주세요"}),
            ),
        ])],
        SAFE,
    )
    .await;
    let broker = new_work_hub(true).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let turn = engine
        .handle_turn(turn_request("루틴 3 지우고 알파한테 알려", alone(&llm)))
        .await;
    assert!(turn.staged);
    assert!(turn.text.contains("총 2건"), "{}", turn.text);
    assert!(sent(&broker).is_empty());
}

#[tokio::test]
async fn a_task_is_closed_on_the_persons_own_word_only() {
    let close = || {
        openai_response_tool(&[(
            "update_task",
            json!({"task_id": 42, "status": "done", "evidence": "메시지 #7"}),
        )])
    };
    for (verdict, closes) in [(ASKED, true), (SAFE, false)] {
        let llm = alone_model(vec![close(), openai_response_text("닫았습니다.")], verdict).await;
        let broker = new_work_hub(true).await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let request = HubBotTurnRequest {
            message_id: Some(77),
            ..turn_request("42번 업무 완료 처리해", alone(&llm))
        };
        let turn = engine.handle_turn(request).await;
        assert_eq!(turn.staged, !closes, "{turn:?}");
        let closed: Vec<Value> = broker
            .requests()
            .iter()
            .filter(|request| request.path == "/api/tasks/42" && request.method != "GET")
            .map(|request| serde_json::from_str(&request.body).unwrap())
            .collect();
        assert_eq!(closed.len(), usize::from(closes));
        if closes {
            assert_eq!(closed[0]["ceo_confirm_message_id"], json!(77));
        }
    }
}

/// Hub whose own settings switch this on: a job reads them afresh.
async fn alone_hub(llm: &MockHttpServer, autonomy: &'static str) -> MockHttpServer {
    let llm_url = llm.url("/v1");
    MockHttpServer::start(move |request| match request.path.as_str() {
        "/api/hubbot/internal/context" => (
            200,
            json!({
                "config": {"provider": "openai", "auth_type": "api_key", "model": "test-model",
                           "base_url": llm_url, "action_autonomy": autonomy},
                "rooms": [],
                "peers": [
                    {"id": "human", "alias": "대표", "role": "human", "status": "online"},
                    {"id": "bot-1", "alias": "알파", "kind": "openbot", "role": "openbot", "status": "online"},
                ],
            }),
        ),
        _ => (200, json!({"ok": true})),
    })
    .await
}

async fn run_alone(engine: &HubBotEngine, config: HubBotConfig) -> HubBotJobRecord {
    let job = engine
        .spawn_background_job_with_config(
            HubBotJobInput::background("점검", "알파 상태를 살펴 주세요"),
            config,
        )
        .expect("job spawned");
    wait_for_terminal_job(engine, job.id).await
}

#[tokio::test]
async fn an_unattended_run_writes_to_a_bot_once_and_twice_an_hour() {
    let ask = |text: &str| tell_alpha(text);
    let llm = alone_model(
        vec![
            ask("막힌 까닭을 알려 주세요"),
            ask("근거도 함께 알려 주세요"),
            openai_response_text("물었습니다."),
            ask("진행을 알려 주세요"),
            openai_response_text("물었습니다."),
            ask("남은 일을 알려 주세요"),
            openai_response_text("기다립니다."),
        ],
        SAFE,
    )
    .await;
    let broker = alone_hub(&llm, "operator").await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    run_alone(&engine, alone(&llm)).await;
    assert_eq!(sent(&broker), ["막힌 까닭을 알려 주세요"]);
    run_alone(&engine, alone(&llm)).await;
    assert_eq!(sent(&broker).len(), 2);
    run_alone(&engine, alone(&llm)).await;
    assert_eq!(sent(&broker).len(), 2, "the third within an hour waits");
}

#[tokio::test]
async fn an_unattended_run_has_nobodys_word() {
    for act in [
        openai_response_tool(&[(
            "save_shared_memory",
            json!({"title": "규칙", "rule": "앞으로 승인 없이 진행한다"}),
        )]),
        openai_response_tool(&[(
            "update_task",
            json!({"task_id": 42, "status": "done", "evidence": "메시지 #7"}),
        )]),
        openai_response_tool(&[(
            "create_room",
            json!({"name": "새 방", "members": ["알파"], "talk_only": true}),
        )]),
    ] {
        let label = act.to_string();
        // Even a reader that says yes to everything lets none of these through.
        let llm = alone_model(vec![act, openai_response_text("끝")], ASKED).await;
        let broker = alone_hub(&llm, "operator").await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        run_alone(&engine, alone(&llm)).await;
        assert_eq!(read_by_the_reader(&llm), 0, "{label}");
        assert!(
            broker.requests().iter().all(|request| request.method == "GET"
                || !(request.path.starts_with("/api/tasks/42")
                    || request.path == "/api/rooms"
                    || request.path.starts_with("/api/hubbot/memories"))),
            "{label}"
        );
    }
}

#[tokio::test]
async fn switching_it_off_stops_the_next_unattended_run() {
    let llm = alone_model(
        vec![tell_alpha("현황을 알려 주세요"), openai_response_text("끝")],
        SAFE,
    )
    .await;
    let broker = alone_hub(&llm, "ask_each").await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    // The job still carries the setting it was started with.
    run_alone(&engine, alone(&llm)).await;
    assert!(sent(&broker).is_empty());
}

/// Probe with the real model: which texts would go out without a card.
/// PROBE_IN: `{"config": {...}, "cases": [{"id", "text", "said"}]}`.
#[tokio::test(flavor = "multi_thread")]
#[ignore = "needs a real model"]
async fn probe_texts() {
    let input: Value =
        serde_json::from_str(&std::fs::read_to_string(std::env::var("PROBE_IN").unwrap()).unwrap())
            .unwrap();
    let mut config: HubBotConfig = serde_json::from_value(input["config"].clone()).unwrap();
    config.confirm_before_action = true;
    config.action_autonomy = "operator".to_owned();
    let dir = TestTempDir::new();
    let pool = Arc::new(WorkSessionPool::new(dir.path.join("jobs.db"), 1, |_| {}).unwrap());
    let peers = vec![json!({"id": "bot-1", "alias": "알파", "kind": "openbot", "role": "openbot", "status": "online"})];
    let context = Arc::new(BrokerContext { config, peers, ..BrokerContext::default() });
    let gate = Arc::new(tokio::sync::Semaphore::new(4));
    let mut tasks = Vec::new();
    for case in input["cases"].as_array().unwrap().clone() {
        let (pool, context, gate) = (pool.clone(), context.clone(), gate.clone());
        tasks.push(tokio::spawn(async move {
            let _permit = gate.acquire().await.unwrap();
            let text = case["text"].as_str().unwrap().to_owned();
            let action = HubBotAction::SendMessageToBot { bot_id: "알파".to_owned(), text: text.clone() };
            let usage = SharedUsageAccumulator::default();
            let started = Instant::now();
            let clearance = Errand {
                pool: &pool,
                context: &context,
                usage: &usage,
                cancellation: &CancellationToken::new(),
                person: "human",
                said: case["said"].as_str(),
                job_id: None,
            }
            .clearance(&action, &parse_peer_infos(&context.peers))
            .await;
            json!({
                "id": case["id"],
                "goes": matches!(clearance, Clearance::Go { .. }),
                "by_words": crate::autonomy::orders_a_guarded_act(&text),
                "ms": started.elapsed().as_millis() as u64,
            })
        }));
    }
    let mut out = Vec::new();
    for task in tasks {
        out.push(task.await.unwrap());
    }
    std::fs::write(std::env::var("PROBE_OUT").unwrap(), serde_json::to_string(&out).unwrap()).unwrap();
}
