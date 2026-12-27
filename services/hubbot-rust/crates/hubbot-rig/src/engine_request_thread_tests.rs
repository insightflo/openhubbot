// Keeping the person's question in view while bot traffic piles up behind it.
// Included inside `engine::tests`, like `engine_handoff_tests.rs`.

const QUESTION: &str = "전체 잘 돌아가고 있어?";
const SIGNAL: &str = "정기 확인 루틴 종료 예정, 연속 빈 응답 19회";

fn request_thread_fixture() -> Value {
    json!({
        "room_id": HUBBOT_ROOM_ID,
        "asks": [
            {"id": 10, "at": "2026-01-05T07:35:00.000Z", "text": QUESTION, "current": true},
            {"id": 14, "at": "2026-01-05T07:56:00.000Z", "text": "응", "current": false}
        ],
        "first_answer": {"at": "2026-01-05T07:37:00.000Z", "text": "정상 가동 중이고 구버전 봇 정리가 남았습니다."},
        "last_answer": null,
        "asked_bots": [
            {"bot_id": "b1", "name": "Hunter", "asked_at": "2026-01-05T08:01:00.000Z", "replied_at": "2026-01-05T08:07:00.000Z"},
            {"bot_id": "b2", "name": "Scout", "asked_at": "2026-01-05T08:01:00.000Z", "replied_at": null}
        ]
    })
}

/// A card the person never pressed.
fn leave_open_card(engine: &HubBotEngine) {
    let action = HubBotAction::HideTaskRoom { task_id: 4 };
    let card = PendingBatch {
        id: "left".to_owned(),
        sender_id: "human".to_owned(),
        room_id: HUBBOT_ROOM_ID.to_owned(),
        actions: vec![action],
        summary: "새 봇 4개를 등록합니다".to_owned(),
        created_at_ms: now_ms(),
        ..PendingBatch::default()
    };
    Cards(engine.pool()).stage(&card).expect("card");
}

/// Broker double serving one bot roster and, when asked, the request thread.
async fn request_thread_broker(llm_url: String) -> MockHttpServer {
    MockHttpServer::start(move |request| {
        if request.path == "/api/hubbot/internal/context" {
            (
                200,
                json!({
                    "config": {
                        "provider": "openai", "auth_type": "api_key", "model": "test-model",
                        "base_url": llm_url, "api_key": ""
                    },
                    "mode": "chat",
                    "peers": outreach_followup_test_peers(),
                    "rooms": [],
                    "recent_messages": [],
                    "user_timezone": "Asia/Seoul"
                }),
            )
        } else if request
            .path
            .starts_with("/api/hubbot/internal/request-thread")
        {
            (200, json!({"ok": true, "thread": request_thread_fixture()}))
        } else if request.method == "POST" && request.path == "/api/messages" {
            (200, json!({"ok": true, "message_id": 501}))
        } else if request.method == "GET" && request.path.starts_with("/api/rooms/") {
            (200, json!({"messages": [], "has_more": false}))
        } else {
            (200, json!({"ok": true, "message_id": 99}))
        }
    })
    .await
}

/// LLM double: writes a sentence next to its tool call, then ends in silence.
async fn chatty_silent_llm() -> MockHttpServer {
    let calls = AtomicUsize::new(0);
    MockHttpServer::start(move |_| match calls.fetch_add(1, Ordering::SeqCst) {
        0 => (
            200,
            openai_response_tool_with_text(
                "봇에게 답하고 상태를 확인하겠습니다.",
                &[(
                    "send_message_to_bot",
                    json!({"bot_id": "Hunter", "text": "빈 응답은 정상이니 계속 진행해 주세요."}),
                )],
            ),
        ),
        1 => (
            200,
            openai_response_tool_with_text(
                "이제 진행 상황을 알리겠습니다.",
                &[(
                    "notify_user_progress",
                    json!({"message": "봇의 답을 기다리는 중입니다."}),
                )],
            ),
        ),
        _ => (200, openai_response_text("[SILENT]")),
    })
    .await
}

fn bot_report(origin_room_id: Option<&str>, origin_outreach_id: Option<i64>) -> BotReportInput {
    BotReportInput {
        attachments: Vec::new(),
        bot_id: "Hunter".to_owned(),
        bot_name: "Hunter".to_owned(),
        text: SIGNAL.to_owned(),
        report_message_id: Some(700),
        room_id: Some("direct:Hunter".to_owned()),
        origin_room_id: origin_room_id.map(str::to_owned),
        origin_room_resolved: true,
        origin_outreach_id,
        config: None,
    }
}

/// Run one report through digestion and hand back the finished engine.
async fn digest_report(
    report: BotReportInput,
    llm: &MockHttpServer,
) -> (HubBotEngine, MockHttpServer, TestTempDir) {
    let broker = request_thread_broker(llm.url("/v1")).await;
    let dir = TestTempDir::new();
    let client = Arc::new(BrokerClient::new(broker.base_url.clone(), "hub-token").expect("broker"));
    let engine = HubBotEngine::open(client, dir.path.join("jobs.db"), 2)
        .expect("engine")
        .with_report_coalesce_ms(0)
        .with_outreach_followup_ms(60_000);
    leave_open_card(&engine);
    engine.record_turn_config(&test_config(&llm.url("/v1")));
    assert!(engine.handle_bot_report(report).await.digested);
    let job_id = timeout(Duration::from_secs(3), async {
        loop {
            if let Some(job) = engine.pool().list_jobs(None, 5).expect("jobs").first() {
                break job.id;
            }
            sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .expect("digestion job");
    wait_for_terminal_job(&engine, job_id).await;
    (engine, broker, dir)
}

#[tokio::test]
async fn a_restart_keeps_the_request_a_queued_report_answers() {
    let dir = TestTempDir::new();
    let pool = WorkSessionPool::new(dir.path.join("jobs.db"), 1, |_| {}).expect("pool");
    let anchor = RequestAnchor {
        room_id: HUBBOT_ROOM_ID.to_owned(),
        before_id: Some(42),
    };
    let done = |_, _, _| async { Ok::<String, String>("ok".to_owned()) };
    let asked = pool
        .enqueue(
            HubBotJobInput::background("봇 보고 통합 분석: Hunter", "보고 분석")
                .as_bot_report_child()
                .for_request(Some(anchor.clone())),
            done,
        )
        .expect("asked job");
    let own_signal = pool
        .enqueue(
            HubBotJobInput::background("봇 보고 통합 분석: Scout", "보고 분석")
                .as_bot_report_child(),
            done,
        )
        .expect("signal job");
    assert_eq!(pool.request_anchor(asked.id), Some(anchor));
    assert_eq!(pool.request_anchor(own_signal.id), None);
}

fn sent_to_bots(broker: &MockHttpServer) -> Vec<Value> {
    broker
        .requests()
        .iter()
        .filter(|req| req.method == "POST" && req.path == "/api/messages")
        .map(|req| serde_json::from_str(&req.body).expect("message body"))
        .collect()
}

fn posted_to_people(broker: &MockHttpServer) -> Vec<String> {
    broker
        .requests()
        .into_iter()
        .filter(|req| req.method == "POST" && req.path == "/api/hubbot/internal/post")
        .map(|req| req.body)
        .collect()
}

#[tokio::test]
async fn a_bots_own_signal_leaves_no_trace_in_the_persons_conversation() {
    let llm = chatty_silent_llm().await;
    let (engine, broker, _dir) = digest_report(bot_report(None, None), &llm).await;

    let sent = sent_to_bots(&broker);
    assert_eq!(sent.len(), 1, "the bot still gets its answer: {sent:?}");
    assert_eq!(
        sent[0].get("source_room_id"),
        None,
        "nobody asked, so the bot's reply must not count as the answer to a request"
    );
    assert_eq!(
        engine.pending_outreach_followup_len(),
        0,
        "nobody waits for this bot, so no follow-up check may start"
    );
    assert_eq!(posted_to_people(&broker), Vec::<String>::new());
    assert!(
        !broker.requests().iter().any(|req| req.path.contains("request-thread")),
        "an unrequested report has no request to read back"
    );
}

#[tokio::test]
async fn a_reply_to_a_request_is_digested_with_the_question_and_its_open_ends() {
    let llm = chatty_silent_llm().await;
    let (engine, broker, _dir) =
        digest_report(bot_report(Some(HUBBOT_ROOM_ID), Some(42)), &llm).await;

    let lookup = broker
        .requests()
        .into_iter()
        .find(|req| req.path.contains("request-thread"))
        .expect("request thread lookup");
    assert!(lookup.path.contains("before_id=42"), "{}", lookup.path);
    let prompt = llm.requests()[0].body.clone();
    for expected in [
        QUESTION,
        "← 지금 이어지는 요청",
        "2026-01-05 16:35 KST",
        "Hunter 2026-01-05 17:07 KST 답함",
        "아직 답 없음",
        "누르지 않은 확인 카드",
        "함께 물은 봇이 모두 답했을 때 한 번만",
    ] {
        assert!(prompt.contains(expected), "missing {expected}: {prompt}");
    }
    assert_eq!(
        sent_to_bots(&broker)[0]["source_room_id"],
        json!(HUBBOT_ROOM_ID),
        "a follow-up question for the person's request keeps its origin"
    );
    assert_eq!(engine.pending_outreach_followup_len(), 1);
    assert_eq!(posted_to_people(&broker), Vec::<String>::new());
}

#[tokio::test]
async fn a_silent_follow_up_check_posts_nothing_on_its_way() {
    let calls = AtomicUsize::new(0);
    let llm = MockHttpServer::start(move |_| match calls.fetch_add(1, Ordering::SeqCst) {
        0 => (
            200,
            openai_response_tool(&[(
                "send_message_to_bot",
                json!({"bot_id": "Hunter", "text": "상태 알려 주세요."}),
            )]),
        ),
        1 => (200, openai_response_text("Hunter에게 물어봤어요.")),
        2 => (
            200,
            openai_response_tool_with_text(
                "무응답 건을 접수했습니다. 상태를 먼저 확인하겠습니다.",
                &[(
                    "read_room_messages",
                    json!({"room_id": "direct:Hunter", "limit": 20}),
                )],
            ),
        ),
        _ => (200, openai_response_text("[SILENT]")),
    })
    .await;
    let broker = request_thread_broker(llm.url("/v1")).await;
    let dir = TestTempDir::new();
    let client = Arc::new(BrokerClient::new(broker.base_url.clone(), "hub-token").expect("broker"));
    let engine = HubBotEngine::open(client, dir.path.join("jobs.db"), 2)
        .expect("engine")
        .with_outreach_followup_ms(80);
    let mut config = test_config(&llm.url("/v1"));
    config.confirm_before_action = false;
    let response = engine.handle_turn(turn_request("Hunter 상태 확인해 줘", config)).await;
    assert!(response.ok, "{response:?}");

    timeout(Duration::from_secs(3), async {
        while llm.requests().len() < 4 {
            sleep(Duration::from_millis(20)).await;
        }
    })
    .await
    .expect("follow-up check runs to its silent end");
    sleep(Duration::from_millis(150)).await;
    let posts = posted_to_people(&broker);
    assert!(
        !posts.iter().any(|body| body.contains("무응답 건")),
        "a check that ends in silence must not leave a line behind: {posts:?}"
    );
    let prompt = llm.requests()[2].body.clone();
    assert!(prompt.contains(QUESTION), "{prompt}");
    assert!(prompt.contains("이미 답한 봇의 내용까지 묶어"), "{prompt}");
}

#[tokio::test]
async fn a_bare_so_reaches_the_model_with_the_question_that_left_the_history() {
    let llm = MockHttpServer::start(|_| (200, openai_response_text("정상입니다."))).await;
    let broker = request_thread_broker(llm.url("/v1")).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    leave_open_card(&engine);
    let mut request = turn_request("그래서 결론이?", test_config(&llm.url("/v1")));
    request.message_id = Some(60);
    // Two dozen newer lines pushed the question out of the window.
    request.history = (30..54)
        .map(|id| json!({"id": id, "role": "assistant", "content": format!("봇 소식 {id}")}))
        .collect();
    let response = engine.handle_turn(request).await;
    assert!(response.ok, "{response:?}");

    let lookup = broker
        .requests()
        .into_iter()
        .find(|req| req.path.contains("request-thread"))
        .expect("request thread lookup");
    assert!(lookup.path.contains("before_id=60"), "{}", lookup.path);
    let prompt = llm.requests()[0].body.clone();
    for expected in [
        QUESTION,
        "정상 가동 중이고 구버전 봇 정리가 남았습니다.",
        "새 봇 4개를 등록합니다",
        "바로 실행됨",
        "다른 봇의 신호를 주제로 삼지 마세요",
    ] {
        assert!(prompt.contains(expected), "missing {expected}: {prompt}");
    }
}

/// Ask over an unpressed card; the model goes for the tool every time it can.
async fn ask_over_an_unpressed_card(text: &str, then: Vec<Value>) -> (HubBotTurnResponse, Vec<String>, MockHttpServer) {
    let calls = AtomicUsize::new(0);
    let llm = MockHttpServer::start(move |_| {
        let call = calls.fetch_add(1, Ordering::SeqCst);
        (200, then[call.min(then.len() - 1)].clone())
    })
    .await;
    let broker = request_thread_broker(llm.url("/v1")).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    leave_open_card(&engine);
    let mut request = turn_request(text, test_config(&llm.url("/v1")));
    request.message_id = Some(60);
    let response = engine.handle_turn(request).await;
    let posted = broker
        .requests()
        .into_iter()
        .filter(|req| req.method == "POST")
        .map(|req| req.body)
        .collect();
    (response, posted, llm)
}

fn goes_for_the_card() -> Value {
    openai_response_tool_with_text(
        "새 확인 카드를 지금 올리겠습니다.",
        &[(
            "send_message_to_bot",
            json!({"bot_id": "Hunter", "text": "승인된 3개를 정리해 주세요."}),
        )],
    )
}

#[tokio::test]
async fn a_question_over_an_unpressed_card_gets_its_answer_before_a_new_card() {
    let answer = "결론: 전체는 정상이고, 승인하신 등록 1건이 아직 실행되지 않았습니다. 다시 진행할까요?";
    let (response, posted, llm) = ask_over_an_unpressed_card(
        "그래서 결론이?",
        vec![goes_for_the_card(), openai_response_text(answer)],
    )
    .await;
    assert_eq!(response.text, answer);
    assert_eq!(response.action_id, None, "no card may stand in for the answer");
    assert!(
        !posted.iter().any(|body| body.contains("지금 올리겠습니다")),
        "work that was held back must not be announced: {posted:?}"
    );
    assert!(llm.requests()[1].body.contains("결론을 먼저 글로 답하고"));
}

#[tokio::test]
async fn an_order_over_an_unpressed_card_still_gets_its_card() {
    let (response, _, llm) =
        ask_over_an_unpressed_card("승인한 등록 다시 진행해 줘", vec![goes_for_the_card()]).await;
    assert!(response.action_id.is_some(), "{response:?}");
    assert_eq!(llm.requests().len(), 1, "an order costs no extra round");

    // An order worded as a question is held back once, never blocked.
    let (response, _, llm) =
        ask_over_an_unpressed_card("등록 다시 진행해 줄래?", vec![goes_for_the_card()]).await;
    assert!(response.action_id.is_some(), "{response:?}");
    assert_eq!(llm.requests().len(), 2);
}
