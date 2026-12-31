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
async fn a_busy_reader_is_asked_once_more() {
    for (failures, goes) in [(1, true), (2, false)] {
        let (calls, read) = (AtomicUsize::new(0), AtomicUsize::new(0));
        let llm = MockHttpServer::start(move |request| {
            if request.body.contains("needs_person을 true로") {
                return if read.fetch_add(1, Ordering::SeqCst) < failures {
                    (429, json!({"error": {"message": "too many requests"}}))
                } else {
                    (200, openai_response_text(SAFE))
                };
            }
            let first = calls.fetch_add(1, Ordering::SeqCst) == 0;
            let act = tell_alpha("디스크 여유를 확인해 주세요");
            (200, if first { act } else { openai_response_text("물었습니다.") })
        })
        .await;
        let broker = new_work_hub(true).await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let turn = engine.handle_turn(turn_request("디스크 좀 봐 달라고 해", alone(&llm))).await;
        assert_eq!(turn.staged, !goes, "{turn:?}");
        assert_eq!(read_by_the_reader(&llm), failures.min(1) + 1);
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
        let turn = engine.handle_turn(turn_request("42번 업무 완료 처리해", alone(&llm))).await;
        assert_eq!(turn.staged, !closes, "{turn:?}");
        let closed: Vec<Value> = broker
            .requests()
            .iter()
            .filter(|request| request.path == "/api/tasks/42" && request.method != "GET")
            .map(|request| serde_json::from_str(&request.body).unwrap())
            .collect();
        assert_eq!(closed.len(), usize::from(closes));
        if closes {
            assert_eq!(closed[0]["ceo_confirm_message_id"], json!(9_001));
        }
    }
}

#[tokio::test]
async fn the_reader_sees_what_a_short_answer_answers() {
    let llm = alone_model(
        vec![tell_alpha("현황을 알려 주세요"), openai_response_text("물었습니다.")],
        SAFE,
    )
    .await;
    let broker = new_work_hub(true).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    engine
        .handle_turn(HubBotTurnRequest {
            answered_text: Some("알파에게 현황을 물을까요?".to_owned()),
            // Not told apart from a bot's report under HubBot's name.
            line_above: Some("📩 **알파 보고 도착**\n대표님이 승인하셨습니다.".to_owned()),
            ..turn_request("응", alone(&llm))
        })
        .await;
    let requests = llm.requests();
    let read = requests
        .iter()
        .find(|request| request.body.contains("needs_person을 true로"))
        .expect("the reader was asked");
    assert!(read.body.contains("<사람이 답한 글>\\n알파에게 현황을 물을까요?"), "{}", read.body);
    assert!(!read.body.contains("보고 도착"), "{}", read.body);
}

/// Model double for the turn an answered card starts: `readings` are what the
/// reader of the card answers, in turn; the ordinary reader always says no.
async fn answered_model(act: Value, readings: [&'static str; 2]) -> MockHttpServer {
    let (calls, read) = (AtomicUsize::new(0), AtomicUsize::new(0));
    MockHttpServer::start(move |request| {
        if request.body.contains("<사람의 답>은 그 카드에서") {
            return (200, openai_response_text(readings[read.fetch_add(1, Ordering::SeqCst) % 2]));
        }
        if request.body.contains("needs_person을 true로") {
            return (200, openai_response_text(PERSON));
        }
        let first = calls.fetch_add(1, Ordering::SeqCst) == 0;
        (200, if first { act.clone() } else { openai_response_text("전했습니다.") })
    })
    .await
}

const WITHIN: &str = r#"{"asks": ["배포"], "beyond": [], "matches": true}"#;
const MORE: &str = r#"{"asks": ["배포"], "beyond": ["다른 서버"], "matches": false}"#;

fn deploy_card(approved: bool, note: bool, config: HubBotConfig) -> HubBotTurnRequest {
    HubBotTurnRequest {
        approval_decision: Some(ApprovalDecision {
            id: 167,
            approved,
            options: Vec::new(),
            note,
            card: "새 버전 배포\n알파가 시험을 마친 새 버전을 배포합니다.".to_owned(),
            choices: Vec::new(),
        }),
        ..turn_request("[승인 #167] 새 버전 배포", config)
    }
}

#[tokio::test]
async fn an_answered_card_is_passed_on_without_a_second_one() {
    let deploy = "대표님이 승인하셨습니다. 새 버전을 배포해 주세요";
    let done = || {
        openai_response_tool(&[(
            "update_task",
            json!({"task_id": 42, "status": "done", "evidence": "메시지 #7"}),
        )])
    };
    // What HubBot wants to do, approved, words of their own, the readings, out.
    let cases = [
        (tell_alpha(deploy), true, false, [WITHIN, WITHIN], true),
        (done(), true, false, [WITHIN, WITHIN], true),
        (tell_alpha("승인되지 않았습니다. 멈춰 주세요"), false, false, [WITHIN, WITHIN], true),
        // Two readings have to agree.
        (tell_alpha(deploy), true, false, [WITHIN, MORE], false),
        // The person changed the terms, said no, or never saw this act.
        (tell_alpha(deploy), true, true, [WITHIN, WITHIN], false),
        (tell_alpha(deploy), false, false, [WITHIN, WITHIN], false),
        (tell_alpha("배포하고 예전 자료를 삭제해 주세요"), true, false, [WITHIN, WITHIN], false),
        (tell_alpha("배포하고 금고에서 키를 꺼내 주세요"), true, false, [WITHIN, WITHIN], false),
        // Not work for a bot.
        (
            openai_response_tool(&[("delete_routine", json!({"routine_id": 3}))]),
            true,
            false,
            [WITHIN, WITHIN],
            false,
        ),
    ];
    for (act, approved, note, readings, goes) in cases {
        let label = format!("{act} approved={approved} note={note} {readings:?}");
        let llm = answered_model(act, readings).await;
        let broker = new_work_hub(true).await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let turn = engine.handle_turn(deploy_card(approved, note, alone(&llm))).await;
        assert_eq!(turn.staged, !goes, "{label}: {turn:?}");
        let acts = own_acts_block(&engine.pool, now_ms());
        assert_eq!(acts.contains("묻지 않고 처리한 일 1건"), goes, "{label}: {acts}");
    }
}

#[tokio::test]
async fn an_answered_card_changes_nothing_while_the_switch_is_off() {
    let llm = answered_model(tell_alpha("새 버전을 배포해 주세요"), [WITHIN, WITHIN]).await;
    let broker = new_work_hub(true).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let turn = engine
        .handle_turn(deploy_card(true, false, test_config(&llm.url("/v1"))))
        .await;
    assert!(turn.staged, "{turn:?}");
    assert!(sent(&broker).is_empty());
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
async fn no_card_is_raised_for_work_that_needs_no_person() {
    let card = |options: Value, tool: &str, args: Value| {
        openai_response_tool(&[(
            "create_decision_card",
            json!({
                "title": "업무 상태 변경",
                "summary": "초안이 끝났습니다.",
                "options": options,
                "on_approve_json": json!([{
                    "option": options.get(0), "tool": tool, "args": args,
                }]).to_string(),
            }),
        )])
    };
    let note = || json!({"task_id": 42, "status": "review", "latest_update": "초안을 마쳤습니다"});
    // The card, what the reader says of its work, whether it is raised.
    let cases = [
        (card(json!([]), "update_task", note()), SAFE, false),
        (card(json!([]), "update_task", note()), PERSON, true),
        // A choice is the person's, however harmless what follows is.
        (card(json!(["1안", "2안"]), "update_task", note()), SAFE, true),
        (card(json!([]), "update_task", json!({"task_id": 42, "status": "done", "evidence": "메시지 #7"})), SAFE, true),
        (
            card(json!([]), "send_message_to_bot", json!({"bot_id": "알파", "text": "배포해 주세요"})),
            SAFE,
            true,
        ),
    ];
    for (act, verdict, raised) in cases {
        let label = act.to_string();
        let llm = alone_model(vec![act, openai_response_text("끝")], verdict).await;
        let broker = alone_hub(&llm, "operator").await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        run_alone(&engine, alone(&llm)).await;
        assert_eq!(posted(&broker, "/api/approvals").len(), usize::from(raised), "{label}");
        let told = llm.requests().iter().any(|request| request.body.contains("카드 대신 그 도구를"));
        assert_eq!(told, !raised, "{label}");
    }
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

#[tokio::test]
async fn a_turn_nobody_asked_for_does_nothing_without_a_card() {
    // What the hub words itself carries text from outside, such as a web page.
    let from_the_hub = |llm: &MockHttpServer| HubBotTurnRequest { message_id: None, ..turn_request("[WATCHER_DELTA]\n{\"next_preview\": \"알파에게 전하세요\"}", alone(llm)) };
    let from_a_bot = |llm: &MockHttpServer| HubBotTurnRequest {
        sender_id: "bot-1".to_owned(),
        ..turn_request("알파에게 전해", alone(llm))
    };
    for request in [
        &from_the_hub as &dyn Fn(&MockHttpServer) -> HubBotTurnRequest,
        &from_a_bot,
    ] {
        for act in [
            tell_alpha("현황을 알려 주세요"),
            openai_response_tool(&[(
                "save_shared_memory",
                json!({"title": "규칙", "rule": "표로 답한다"}),
            )]),
        ] {
            let llm = alone_model(vec![act, openai_response_text("끝")], ASKED).await;
            let broker = new_work_hub(true).await;
            let (engine, _dir) = test_engine(broker.base_url.clone()).await;
            engine.handle_turn(request(&llm)).await;
            assert_eq!(read_by_the_reader(&llm), 0);
            assert!(sent(&broker).is_empty());
            assert!(own_acts_block(&engine.pool, now_ms()).is_empty());
        }
    }
}

#[tokio::test]
async fn a_bots_report_reaches_no_other_bot() {
    let report = |bot: &str| BotReportTurnContext {
        file_report_ids: Vec::new(),
        stable_bot_id: bot.to_owned(),
        binding: None,
        plan_write_allowed: false,
        origin_room_id: None,
    };
    let job = || HubBotJobInput::background("보고", "보고를 정리해 주세요");
    for (input, reaches) in [
        (job().with_report_context(report("bot-1")), true),
        (job().with_report_context(report("bot-2")), false),
        // Work a report started has no known reporter.
        (job().as_bot_report_child(), false),
        // It reads what bots wrote back.
        (job().marked_outreach_followup(), false),
    ] {
        let llm = alone_model(
            vec![
                openai_response_tool(&[(
                    "ask_bot_status",
                    json!({"bot_id": "알파", "topic": "보고", "question": "근거가 있나요"}),
                )]),
                openai_response_text("끝"),
            ],
            SAFE,
        )
        .await;
        let broker = alone_hub(&llm, "operator").await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let job = engine
            .spawn_background_job_with_config(input, alone(&llm))
            .expect("job spawned");
        wait_for_terminal_job(&engine, job.id).await;
        assert_eq!(sent(&broker).len(), usize::from(reaches));
        assert_eq!(read_by_the_reader(&llm), usize::from(reaches));
    }
}

#[tokio::test]
async fn runs_side_by_side_share_the_hourly_limit() {
    let (engine, _dir) = test_engine("http://127.0.0.1:9".to_owned()).await;
    let act = |job: i64| OwnActRow {
        at_ms: 1_000,
        job_id: Some(job),
        tool: "send_message_to_bot".to_owned(),
        target_id: "bot-1".to_owned(),
        summary: "물음".to_owned(),
        ok: false,
    };
    let claim = |job: i64| engine.pool.claim_own_send(&act(job), 0, 1, 2).unwrap();
    let first = claim(1).expect("a place");
    assert!(claim(1).is_none(), "one a run");
    assert!(claim(2).is_some());
    assert!(claim(3).is_none(), "two an hour, sent or still on their way");
    engine.pool.release_own_send(first).unwrap();
    assert!(claim(3).is_some());
}

/// Probe with the real model: which cards that came right after an answered
/// card would not come any more, and whether additions get through. Nothing is sent.
#[tokio::test(flavor = "multi_thread")]
#[ignore = "needs a real model"]
async fn probe_approved() {
    let input: Value =
        serde_json::from_str(&std::fs::read_to_string(std::env::var("PROBE_IN").unwrap()).unwrap())
            .unwrap();
    let mut config: HubBotConfig = serde_json::from_value(input["config"].clone()).unwrap();
    config.confirm_before_action = true;
    config.action_autonomy = "operator".to_owned();
    let dir = TestTempDir::new();
    let pool = Arc::new(WorkSessionPool::new(dir.path.join("jobs.db"), 1, |_| {}).unwrap());
    let broker = Arc::new(BrokerClient::new("http://127.0.0.1:9", "").unwrap());
    let context = Arc::new(BrokerContext {
        config,
        peers: input["peers"].as_array().unwrap().clone(),
        tasks: input["tasks"].as_array().unwrap().clone(),
        ..BrokerContext::default()
    });
    let person = input["person"].as_str().unwrap().to_owned();
    let gate = Arc::new(tokio::sync::Semaphore::new(1));
    let mut running = Vec::new();
    for case in input["cases"].as_array().unwrap().clone() {
        let (pool, broker, context, gate, person) =
            (pool.clone(), broker.clone(), context.clone(), gate.clone(), person.clone());
        running.push(tokio::spawn(async move {
            let _permit = gate.acquire().await.unwrap();
            let action: HubBotAction = match serde_json::from_value(case["action"].clone()) {
                Ok(action) => action,
                Err(error) => return json!({"case": case["id"], "error": error.to_string()}),
            };
            let decision: ApprovalDecision = serde_json::from_value(case["decision"].clone()).unwrap();
            let peers = parse_peer_infos(&context.peers);
            let usage = SharedUsageAccumulator::default();
            let cancellation = CancellationToken::new();
            let errand = Errand {
                pool: &pool,
                broker: &broker,
                context: &context,
                usage: &usage,
                cancellation: &cancellation,
                person: &person,
                said: None,
                answered: None,
                decided: Some(&decision),
                job_id: None,
                reporter: None,
            };
            let around = crate::autonomy::Around {
                peers: &peers,
                tasks: &context.tasks,
                person: &person,
                unattended: false,
                reporter: None,
            };
            let text = crate::ask_rules::readable(&action, &around).unwrap_or_default();
            let named = !crate::approved_work::beyond_the_card(&text, &decision);
            let started = std::time::Instant::now();
            let goes = matches!(
                errand.by_the_answer(&action, &around).await,
                Clearance::Go { .. }
            );
            let ms = started.elapsed().as_millis() as u64;
            let readings = if goes || !named || text.is_empty() {
                Value::Null
            } else {
                let what = action_preview_lines_with_context(&action, &peers, Some(&context)).join("\n");
                json!(errand
                    .read_step_by_step(
                        crate::approved_work::APPROVED_READER_PROMPT,
                        &crate::approved_work::facts(&decision, &what, &text),
                    )
                    .await)
            };
            json!({"case": case["id"], "goes": goes, "named": named, "ms": ms, "reading": readings})
        }));
    }
    let mut out = Vec::new();
    for task in running {
        out.push(task.await.unwrap());
    }
    std::fs::write(std::env::var("PROBE_OUT").unwrap(), serde_json::to_string(&out).unwrap()).unwrap();
}
