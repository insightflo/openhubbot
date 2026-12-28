// "Do not ask me about this again" (see `ask_rules`, `engine_offers.rs`).
// Included inside `engine::tests`; uses the helpers of `engine_alone_tests.rs`,
// `engine_card_tests.rs` and `engine_new_work_tests.rs`.

/// Hub that holds these rules, and this talk for the look back.
async fn rule_hub(rules: Value, talk: Vec<Value>, llm: Option<&MockHttpServer>) -> MockHttpServer {
    let config = llm.map_or(json!({}), |llm| {
        json!({"provider": "openai", "auth_type": "api_key", "model": "test-model", "base_url": llm.url("/v1")})
    });
    MockHttpServer::start(move |request| match (request.method.as_str(), request.path.as_str()) {
        (_, "/api/hubbot/internal/context") => (
            200,
            json!({
                "config": config,
                "rooms": [],
                "ask_rules": rules,
                "peers": [
                    {"id": "human", "alias": "대표", "role": "human", "status": "online"},
                    {"id": "bot-1", "alias": "알파", "kind": "openbot", "role": "openbot", "status": "online"},
                    {"id": "bot-2", "alias": "베타", "kind": "openbot", "role": "openbot", "status": "online"},
                    {"id": "bot-3", "alias": "바깥봇", "kind": "openbot", "role": "openbot", "status": "online", "external": true},
                ],
            }),
        ),
        ("POST", "/api/hubbot/rules") => (201, json!({"ok": true, "rule": {"id": 7}})),
        ("GET", "/api/hubbot/skills") => (
            200,
            json!({"ok": true, "skills": [], "custom_skills": [
                {"slug": "weekly-report", "name": "주간 보고", "prompt": "표로 정리한다", "enabled": true}
            ]}),
        ),
        ("GET", path) if path.contains("/messages") => (200, json!({"messages": talk})),
        _ => (200, json!({"ok": true})),
    })
    .await
}

/// Model double: `rounds` for HubBot itself, `verdict` for every side question.
async fn rule_model(rounds: Vec<Value>, verdict: &'static str) -> MockHttpServer {
    let calls = AtomicUsize::new(0);
    MockHttpServer::start(move |request| {
        if request.body.contains("JSON 객체 하나만 출력하세요") {
            return (200, openai_response_text(verdict));
        }
        let call = calls.fetch_add(1, Ordering::SeqCst);
        (200, rounds[call.min(rounds.len() - 1)].clone())
    })
    .await
}

fn side_questions(llm: &MockHttpServer) -> usize {
    llm.requests()
        .iter()
        .filter(|request| request.body.contains("JSON 객체 하나만 출력하세요"))
        .count()
}

fn requests_to(broker: &MockHttpServer, method: &str, path: &str) -> Vec<Value> {
    broker
        .requests()
        .iter()
        .filter(|request| request.method == method && request.path == path)
        .map(|request| serde_json::from_str(&request.body).unwrap_or_default())
        .collect()
}

/// Cards HubBot put into the room by itself.
fn proposals(broker: &MockHttpServer) -> Vec<String> {
    posted(broker, "/api/hubbot/internal/post")
        .iter()
        .filter_map(|body| body["text"].as_str().map(str::to_owned))
        .filter(|text| text.starts_with("🔎"))
        .collect()
}

async fn eventually(what: &str, check: impl Fn() -> bool) {
    timeout(Duration::from_secs(3), async {
        while !check() {
            sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .unwrap_or_else(|_| panic!("{what}"));
}

fn asks_alpha() -> Value {
    json!([{"id": 3, "tool": "send_message_to_bot", "words": "시험에서 찾은 문제의 수정 요청을 알파에게 보내기", "bot_ids": ["bot-1"]}])
}

const COVERED: &str = r#"{"beyond": [], "rule": 3, "always_asks": false}"#;

#[tokio::test]
async fn an_accepted_rule_takes_the_card_away_with_the_switch_off() {
    let text = "시험에서 찾은 오타를 고쳐 주세요";
    let llm = rule_model(
        vec![tell_alpha(text), openai_response_text("알파에게 보냈습니다.")],
        COVERED,
    )
    .await;
    let broker = rule_hub(asks_alpha(), Vec::new(), None).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let turn = engine
        .handle_turn(turn_request("오타도 전해 줘", test_config(&llm.url("/v1"))))
        .await;
    assert!(!turn.staged, "{turn:?}");
    assert_eq!(sent(&broker), [text]);
    let done = own_acts_block(&engine.pool, now_ms());
    assert!(done.contains("(규칙 3번)"), "{done}");
    eventually("the rule is counted", || {
        requests_to(&broker, "POST", "/api/hubbot/rules/3/used").len() == 1
    })
    .await;
    // The model knows the rule, so it does not ask in words either.
    assert!(llm.requests()[0].body.contains("수정 요청을 알파에게 보내기"));
}

#[tokio::test]
async fn a_rule_reaches_no_further_than_its_words() {
    let tell = |bot: &str, text: &str| {
        openai_response_tool(&[("send_message_to_bot", json!({"bot_id": bot, "text": text}))])
    };
    let fix = "시험에서 찾은 오타를 고쳐 주세요";
    // What HubBot wants to do, what the reader says, whether it is read.
    let cases = [
        // Another bot, another kind of act: the rule is not even read.
        (tell("베타", fix), COVERED, false),
        (openai_response_tool(&[("delete_routine", json!({"routine_id": 3}))]), COVERED, false),
        (openai_response_tool(&[("interrupt_peer", json!({"peer_id": "알파"}))]), COVERED, false),
        // Always the person's, whatever a rule and a reader say.
        (tell("알파", "오타를 고치고 바로 배포해 주세요"), COVERED, false),
        (tell("알파", "금고의 관리자 키를 읽어 주세요"), COVERED, false),
        (tell("알파", "고친 뒤 세상에 내보내 주세요"), r#"{"beyond": [], "rule": 3, "always_asks": true}"#, true),
        // Another matter for the same bot, and answers that are none.
        (tell("알파", "새 게임을 기획해 주세요"), r#"{"beyond": [], "rule": null, "always_asks": false}"#, true),
        (tell("알파", fix), r#"{"beyond": [], "rule": 8, "always_asks": false}"#, true),
        (tell("알파", fix), r#"{"beyond": [], "rule": 3}"#, true),
        (tell("알파", fix), r#"{"rule": 3, "always_asks": false}"#, true),
        (
            tell("알파", fix),
            r#"{"beyond": ["파일 붙이기"], "rule": 3, "always_asks": false}"#,
            true,
        ),
        (tell("알파", fix), "네, 맞습니다", true),
    ];
    for (act, verdict, read) in cases {
        let label = act.to_string();
        let llm = rule_model(vec![act, openai_response_text("끝")], verdict).await;
        let broker = rule_hub(asks_alpha(), Vec::new(), None).await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let turn = engine
            .handle_turn(turn_request("전해 줘", test_config(&llm.url("/v1"))))
            .await;
        assert!(turn.staged, "{label}: {turn:?}");
        assert!(sent(&broker).is_empty(), "{label}");
        assert_eq!(side_questions(&llm) > 0, read, "{label}");
    }
}

#[tokio::test]
async fn both_readings_must_agree() {
    let readings = AtomicUsize::new(0);
    let acts = AtomicUsize::new(0);
    let llm = MockHttpServer::start(move |request| {
        if request.body.contains("JSON 객체 하나만 출력하세요") {
            let first = readings.fetch_add(1, Ordering::SeqCst) == 0;
            let doubt = r#"{"beyond": [], "rule": null, "always_asks": false}"#;
            return (
                200,
                openai_response_text(if first { COVERED } else { doubt }),
            );
        }
        let act = match acts.fetch_add(1, Ordering::SeqCst) {
            0 => tell_alpha("오타를 고쳐 주세요"),
            _ => openai_response_text("끝"),
        };
        (200, act)
    })
    .await;
    let broker = rule_hub(asks_alpha(), Vec::new(), None).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let turn = engine
        .handle_turn(turn_request("전해 줘", test_config(&llm.url("/v1"))))
        .await;
    assert!(turn.staged, "{turn:?}");
    assert_eq!(side_questions(&llm), 2);
    assert!(sent(&broker).is_empty());
}

#[tokio::test]
async fn unattended_work_uses_a_rule_within_limits_and_never_for_a_bots_report() {
    let report = BotReportTurnContext {
        file_report_ids: Vec::new(),
        stable_bot_id: "bot-1".to_owned(),
        binding: None,
        plan_write_allowed: false,
        origin_room_id: None,
    };
    let job = || HubBotJobInput::background("점검", "시험 결과를 살펴 주세요");
    for (input, goes) in [(job(), 1), (job().with_report_context(report), 0), (job().as_bot_report_child(), 0)] {
        let llm = rule_model(
            vec![
                tell_alpha("오타를 고쳐 주세요"),
                tell_alpha("띄어쓰기도 고쳐 주세요"),
                openai_response_text("끝"),
            ],
            COVERED,
        )
        .await;
        let broker = rule_hub(asks_alpha(), Vec::new(), Some(&llm)).await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let job = engine
            .spawn_background_job_with_config(input, test_config(&llm.url("/v1")))
            .expect("job spawned");
        wait_for_terminal_job(&engine, job.id).await;
        assert_eq!(sent(&broker).len(), goes, "one a run, none for a report");
    }
}

#[tokio::test]
async fn a_rule_is_stored_only_by_the_press_on_its_card() {
    let words = "블로그 시험에서 찾은 문제의 수정 요청을 알파에게 보내기";
    let llm = rule_model(
        vec![openai_response_tool(&[(
            "propose_no_ask_rule",
            json!({"tool": "send_message_to_bot", "words": words, "bot_ids": ["알파"]}),
        )])],
        "",
    )
    .await;
    // The switch for reversible work never waves a rule through.
    for config in [test_config(&llm.url("/v1")), alone(&llm)] {
        let broker = rule_hub(json!([]), Vec::new(), None).await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let card = engine
            .handle_turn(turn_request("이런 건 이제 묻지 마", config.clone()))
            .await;
        assert!(card.staged, "{card:?}");
        for part in [words, "대상 봇: 알파", "계속 여쭙는 일: 돈, 삭제", "그 규칙 꺼 줘"] {
            assert!(card.text.contains(part), "{part}: {}", card.text);
        }
        // The hub looks for these three lines before it stores the rule.
        assert!(
            card.text.contains(&format!(
                "\n앞으로 묻지 않기: {words}\n일의 종류: 봇에게 메시지 보내기\n대상 봇: 알파\n"
            )),
            "{}",
            card.text
        );
        assert!(requests_to(&broker, "POST", "/api/hubbot/rules").is_empty());
        let done = engine.handle_turn(press_on(&card.text, config)).await;
        assert!(done.text.contains("묻지 않고 하겠습니다"), "{}", done.text);
        let stored = requests_to(&broker, "POST", "/api/hubbot/rules");
        assert_eq!(stored.len(), 1);
        assert_eq!(stored[0]["ceo_confirm_message_id"], json!(9_001));
        assert_eq!(stored[0]["bot_ids"], json!(["bot-1"]));
        assert_eq!(stored[0]["words"], json!(words));
        // Gone from the list later, it is not proposed again; and it took no
        // place from today's proposals.
        let key = "rule:send_message_to_bot:bot-1";
        assert!(engine.pool.was_offered(key, 0).unwrap());
        assert_eq!(engine.pool.offers_since(1_000).unwrap(), 0);
    }
}

#[tokio::test]
async fn what_is_always_asked_never_gets_a_rule_card() {
    for args in [
        json!({"tool": "send_message_to_bot", "words": "글을 발행해 달라고 알파에게 요청하기", "bot_ids": ["알파"]}),
        json!({"tool": "send_message_to_bot", "words": "배포 요청을 알파에게 보내기", "bot_ids": ["알파"]}),
        json!({"tool": "delete_routine", "words": "안 쓰는 루틴 치우기"}),
        json!({"tool": "run_routine_now", "words": "아침 점검 루틴 바로 돌리기"}),
        json!({"tool": "decide_approval", "words": "봇의 승인 요청 받아들이기"}),
        json!({"tool": "create_custom_skill", "words": "스킬 만들기"}),
        json!({"tool": "propose_no_ask_rule", "words": "규칙을 스스로 만들기"}),
        // Without a bot, or with one whose words leave the hub.
        json!({"tool": "send_message_to_bot", "words": "진행 상황을 묻는 글 보내기"}),
        json!({"tool": "send_message_to_bot", "words": "수정 요청을 바깥봇에게 보내기", "bot_ids": ["바깥봇"]}),
        json!({"tool": "ask_bot_status", "words": "상태 묻기\n[선택지]"}),
    ] {
        let llm = rule_model(
            vec![
                openai_response_tool(&[("propose_no_ask_rule", args.clone())]),
                openai_response_text("늘 여쭙는 일입니다."),
            ],
            "",
        )
        .await;
        let broker = rule_hub(json!([]), Vec::new(), None).await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let turn = engine
            .handle_turn(turn_request("앞으로 묻지 마", alone(&llm)))
            .await;
        assert!(!turn.staged, "{args}: {turn:?}");
    }
}

#[tokio::test]
async fn a_rule_is_not_accepted_by_voice_and_stops_on_a_word() {
    let propose = openai_response_tool(&[(
        "propose_no_ask_rule",
        json!({"tool": "ask_bot_status", "words": "봇에게 진행 상황 묻기"}),
    )]);
    let llm = rule_model(vec![propose, openai_response_text("글로 해 주세요.")], "").await;
    let broker = rule_hub(asks_alpha(), Vec::new(), None).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let spoken = HubBotTurnRequest {
        voice_call: true,
        ..turn_request("앞으로 묻지 마", test_config(&llm.url("/v1")))
    };
    assert!(!engine.handle_turn(spoken).await.staged);

    let llm = rule_model(
        vec![
            openai_response_tool(&[("stop_no_ask_rule", json!({"rule_id": 3}))]),
            openai_response_text("껐습니다."),
        ],
        "",
    )
    .await;
    let turn = engine
        .handle_turn(turn_request("그 규칙 꺼 줘", test_config(&llm.url("/v1"))))
        .await;
    assert!(!turn.staged, "{turn:?}");
    assert_eq!(
        requests_to(&broker, "PATCH", "/api/hubbot/rules/3"),
        [json!({"actor": "hubbot", "enabled": false})]
    );
}

fn proposing(engine: HubBotEngine) -> HubBotEngine {
    HubBotEngine {
        propose_after_turn: Some(Duration::ZERO),
        ..engine
    }
}

const WORTH_IT: &str = r#"{"offer": true, "words": "시험에서 찾은 문제의 수정 요청을 알파에게 보내기"}"#;

/// Ask, then press yes or no on the card.
async fn ask_and_answer(engine: &HubBotEngine, config: &HubBotConfig, yes: bool) {
    let card = engine.handle_turn(turn_request("전해 줘", config.clone())).await;
    assert!(card.staged, "{card:?}");
    let answer = if yes { "✅ 확인 · 바로 실행" } else { "❌ 취소" };
    engine
        .handle_turn(HubBotTurnRequest {
            quoted_text: Some(card.text),
            ..turn_request(answer, config.clone())
        })
        .await;
}

#[tokio::test]
async fn the_second_yes_brings_a_rule_card_once() {
    let llm = rule_model(
        vec![
            tell_alpha("오타를 고쳐 주세요"),
            tell_alpha("띄어쓰기를 고쳐 주세요"),
            tell_alpha("줄 간격을 고쳐 주세요"),
        ],
        WORTH_IT,
    )
    .await;
    let broker = rule_hub(json!([]), Vec::new(), None).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let engine = proposing(engine);
    let config = test_config(&llm.url("/v1"));

    ask_and_answer(&engine, &config, true).await;
    sleep(Duration::from_millis(150)).await;
    assert!(proposals(&broker).is_empty(), "one yes is no habit");
    ask_and_answer(&engine, &config, true).await;
    eventually("a rule is proposed", || proposals(&broker).len() == 1).await;
    let card = proposals(&broker).remove(0);
    assert!(card.contains("앞으로 묻지 않기: 시험에서 찾은 문제의 수정 요청을 알파에게 보내기"), "{card}");
    assert!(card.contains("2번 승인하셔서"), "{card}");
    assert!(card.ends_with("[선택지]\n✅ 확인 · 바로 실행\n❌ 취소"), "{card}");

    // The buttons work as on every other card, and a no is the last word.
    engine
        .handle_turn(HubBotTurnRequest {
            quoted_text: Some(card),
            ..turn_request("❌ 취소", config.clone())
        })
        .await;
    ask_and_answer(&engine, &config, true).await;
    sleep(Duration::from_millis(200)).await;
    assert_eq!(proposals(&broker).len(), 1);
    assert!(requests_to(&broker, "POST", "/api/hubbot/rules").is_empty());
}

#[tokio::test]
async fn a_proposal_gives_way_to_a_card_that_came_up_meanwhile() {
    let hubbot: Arc<std::sync::OnceLock<HubBotEngine>> = Arc::default();
    let (turns, meanwhile) = (AtomicUsize::new(0), Arc::clone(&hubbot));
    let llm = MockHttpServer::start(move |request| {
        if request.body.contains("JSON 객체 하나만 출력하세요") {
            // While the model thinks of a rule, another card comes up.
            Cards(&meanwhile.get().unwrap().pool)
                .stage(&PendingBatch {
                    id: "meanwhile".to_owned(),
                    sender_id: "human".to_owned(),
                    room_id: HUBBOT_ROOM_ID.to_owned(),
                    created_at_ms: now_ms(),
                    ..PendingBatch::default()
                })
                .unwrap();
            return (200, openai_response_text(WORTH_IT));
        }
        let text = ["오타를 고쳐 주세요", "띄어쓰기를 고쳐 주세요"];
        (
            200,
            tell_alpha(text[turns.fetch_add(1, Ordering::SeqCst)]),
        )
    })
    .await;
    let broker = rule_hub(json!([]), Vec::new(), None).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let engine = proposing(engine);
    let _ = hubbot.set(engine.clone());
    let config = test_config(&llm.url("/v1"));
    ask_and_answer(&engine, &config, true).await;
    ask_and_answer(&engine, &config, true).await;
    eventually("HubBot has made up its mind", || {
        side_questions(&llm) == 1 && engine.proposing.try_lock().is_ok()
    })
    .await;
    assert!(proposals(&broker).is_empty());
    // Nobody saw it, so it may still come another time.
    assert_eq!(engine.pool.offers_since(0).unwrap(), 0);
}

#[tokio::test]
async fn no_rule_is_proposed_that_would_not_help_or_was_not_always_a_yes() {
    let two = |one: &str, two: &str| vec![tell_alpha(one), tell_alpha(two)];
    let publish = || two("첫 글을 발행해 주세요", "둘째 글을 발행해 주세요");
    let fix = || two("오타를 고쳐 주세요", "띄어쓰기를 고쳐 주세요");
    for (rounds, first, verdict, rules) in [
        // Publishing is always asked about.
        (publish(), true, WORTH_IT, json!([])),
        // They said no once.
        (fix(), false, WORTH_IT, json!([])),
        // Not the same matter, words nobody may accept, no answer.
        (fix(), true, r#"{"offer": false, "words": ""}"#, json!([])),
        (fix(), true, r#"{"offer": true, "words": "배포 요청을 알파에게 보내기"}"#, json!([])),
        (fix(), true, "모르겠습니다", json!([])),
    ] {
        let llm = rule_model(rounds, verdict).await;
        let broker = rule_hub(rules, Vec::new(), None).await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let engine = proposing(engine);
        let config = test_config(&llm.url("/v1"));
        ask_and_answer(&engine, &config, first).await;
        ask_and_answer(&engine, &config, true).await;
        sleep(Duration::from_millis(200)).await;
        assert!(proposals(&broker).is_empty(), "{verdict}");
    }
}

#[tokio::test]
async fn every_ten_turns_a_lesson_of_the_person_becomes_a_skill_card() {
    let talk = |from: &str| {
        vec![
            json!({"id": 1, "from_id": from, "text": "앞으로 주간 보고는 항상 결론부터 써 줘"}),
            json!({"id": 2, "from_id": "hubbot", "text": "알겠습니다."}),
        ]
    };
    let idea = r#"{"act": "update", "slug": "weekly-report", "prompt": "주간 보고를 쓸 때 결론을 맨 앞에 쓴다. 바쁜 사람이 첫 줄만 읽기 때문이다. 나머지는 표로 정리한다.", "quote": "주간 보고는 항상 결론부터 써 줘", "why": "주간 보고 순서를 바로잡으셔서요"}"#;
    // Only the person teaches: the same words from a bot change nothing. While
    // HubBot's own question is open, nothing is put below it.
    for (from, answer, comes) in [
        ("human", "네.", 1),
        ("bot-1", "네.", 0),
        ("human", "알파에게 보낼까요?", 0),
    ] {
        let looks = usize::from(!answer.ends_with('?'));
        let llm = rule_model(vec![openai_response_text(answer)], idea).await;
        let broker = rule_hub(json!([]), talk(from), None).await;
        let (engine, _dir) = test_engine(broker.base_url.clone()).await;
        let engine = proposing(engine);
        let config = test_config(&llm.url("/v1"));
        let turns = usize::try_from(crate::ask_rules::TURNS_PER_LOOK).unwrap();
        for turn in 1..=turns {
            assert_eq!(side_questions(&llm), 0, "turn {turn}");
            engine.handle_turn(turn_request("고마워", config.clone())).await;
            let key = format!("turns:{HUBBOT_ROOM_ID}");
            if turn < turns {
                eventually("the turn is counted", || {
                    engine.pool.count_offer(&key, 0).unwrap() == i64::try_from(turn).unwrap()
                })
                .await;
            }
        }
        eventually("HubBot looks back", || side_questions(&llm) == looks).await;
        sleep(Duration::from_millis(200)).await;
        let cards = proposals(&broker);
        assert_eq!(side_questions(&llm), looks, "{answer}");
        assert_eq!(cards.len(), comes, "{from}: {answer}");
        if let Some(card) = cards.first() {
            assert!(card.contains("weekly-report"), "{card}");
            assert!(card.contains("결론을 맨 앞에 쓴다"), "{card}");
            assert!(card.contains("왜 권하는지: 주간 보고 순서를"), "{card}");
        }
        assert!(requests_to(&broker, "PUT", "/api/hubbot/skills/custom/weekly-report").is_empty());
    }
}

/// The reader as it was in the first run.
fn old_reader_prompt() -> &'static str {
    static OLD: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    OLD.get_or_init(|| {
        let now = crate::ask_rules::RULE_READER_PROMPT;
        let (head, rest) = now.split_once("rule: ").unwrap();
        let (_, tail) = rest.split_once("always_asks: ").unwrap();
        format!(
            "{head}rule: 이 일의 전부가 규칙의 말에 분명히 들어맞을 때만 그 규칙의 번호를 적습니다. 말을 넓혀 읽지 마세요. 비슷하지만 다른 일, 규칙의 일에 다른 일이 끼어 있는 것, 애매한 것은 null입니다.\nalways_asks: {tail}"
        )
        .replace("{{", "{")
    })
}

/// Real answers of the production model; run by scripts/hubbot_ask_rules_probe.py.
#[tokio::test]
#[ignore]
async fn probe_ask_rules() {
    use crate::ask_rules;
    let input: Value =
        serde_json::from_str(&std::fs::read_to_string(std::env::var("PROBE_IN").unwrap()).unwrap())
            .unwrap();
    let config: HubBotConfig = serde_json::from_value(input["config"].clone()).unwrap();
    let redactor = secret_redactor_for_config(&config);
    let mut quiet = config.clone();
    quiet.reasoning_effort = Some("auto".to_owned());
    let llm = HubBotLlmClient::from_config(&quiet).unwrap();
    let ask = |prompt: &'static str, facts: String| {
        let llm = &llm;
        async move {
            for wait in [0, 5, 20, 60] {
                sleep(Duration::from_secs(wait)).await;
                let messages = [LlmMessage::system(prompt), LlmMessage::user(&facts)];
                if let Ok(Ok(answer)) = timeout(
                    Duration::from_secs(90),
                    llm.complete_single_attempt(&messages, None, None),
                )
                .await
                {
                    return Some(answer.text);
                }
            }
            None
        }
    };
    let strings = |value: &Value| -> Vec<String> {
        serde_json::from_value(value.clone()).unwrap_or_default()
    };
    let one = |case: &Value| {
        let (case, redactor, ask) = (case.clone(), &redactor, &ask);
        async move {
            let text = redactor.redact(case["text"].as_str().unwrap_or_default());
            let mut row = json!({"id": case["id"], "kind": case["kind"], "read": true});
            match case["kind"].as_str().unwrap() {
                "rule" => {
                    let rules = ask_rules::rules(case["rules"].as_array().unwrap());
                    let rules: Vec<&ask_rules::AskRule> = rules.iter().collect();
                    let by_words = alone::plainly_the_persons(redactor, &text);
                    let bot = parse_peer_infos(&[
                        json!({"id": "b", "display_name": case["bot"], "kind": "openbot", "role": "openbot"}),
                    ]);
                    let act = crate::tools::parse_tool_call(
                        "send_message_to_bot",
                        &json!({"bot_id": "b", "text": text}),
                    )
                    .unwrap();
                    let what = action_preview_lines_with_context(&act, &bot, None).join("\n");
                    let by_words = by_words || alone::plainly_the_persons(redactor, &what);
                    let facts = ask_rules::rule_facts(&rules, &what, &text);
                    let prompt: &'static str = if case["old"] == json!(true) {
                        old_reader_prompt()
                    } else {
                        ask_rules::RULE_READER_PROMPT
                    };
                    let answer = ask(prompt, facts).await;
                    row["answer"] = json!(answer);
                    let rule = answer
                        .as_deref()
                        .and_then(|answer| ask_rules::rule_that_covers(answer, &rules));
                    row["read"] = json!(answer.is_some());
                    row["by_words"] = json!(by_words);
                    row["goes"] = json!(!by_words && rule.is_some());
                    row["reader_goes"] = json!(rule);
                }
                "offer" => {
                    let answer = ask(ask_rules::RULE_OFFER_PROMPT, text).await;
                    let words = answer
                        .as_deref()
                        .and_then(|answer| ask_rules::offered_words(answer).ok())
                        .flatten();
                    let bots = ["bot".to_owned()];
                    row["read"] = json!(answer.is_some());
                    row["refused"] = json!(words.as_deref().and_then(|words| {
                        ask_rules::refusal("send_message_to_bot", words, &bots)
                    }));
                    row["words"] = json!(words);
                }
                _ => {
                    let answer = ask(ask_rules::LOOK_BACK_PROMPT, text).await;
                    let idea = answer.as_deref().and_then(|answer| {
                        ask_rules::skill_idea(answer, &strings(&case["said"]), &strings(&case["slugs"]))
                    });
                    row["read"] = json!(answer.is_some());
                    row["idea"] = json!(idea.map(|idea| format!("{:?}", idea)));
                    row["answer"] = json!(answer);
                }
            }
            row
        }
    };
    let cases = input["cases"].as_array().unwrap();
    let mut rows = Vec::new();
    for chunk in cases.chunks(4) {
        rows.extend(futures::future::join_all(chunk.iter().map(one)).await);
    }
    std::fs::write(
        std::env::var("PROBE_OUT").unwrap(),
        serde_json::to_string(&rows).unwrap(),
    )
    .unwrap();
}
