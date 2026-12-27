// New work on one confirmation card: bot, room, and task (see `new_work`).
// Included inside `engine::tests`, like `engine_handoff_tests.rs`.

/// Model double that serves these tool rounds in order.
async fn new_work_model(rounds: Vec<Value>) -> MockHttpServer {
    let calls = AtomicUsize::new(0);
    MockHttpServer::start(move |_| {
        let call = calls.fetch_add(1, Ordering::SeqCst);
        (200, rounds[call.min(rounds.len() - 1)].clone())
    })
    .await
}

/// Hub with a person, one bot, and a host that can start CLI bots. The bot the
/// card adds is listed from the third look after it was requested, unless
/// `comes_up` is false.
async fn new_work_hub(comes_up: bool) -> MockHttpServer {
    let looks_after_hire = Arc::new(AtomicUsize::new(0));
    MockHttpServer::start(move |request| {
        let mut peers = vec![
            json!({"id": "human", "alias": "대표", "role": "human", "status": "online"}),
            json!({"id": "bot-1", "alias": "알파", "kind": "openbot", "role": "openbot", "status": "online"}),
            json!({"id": "host-1", "alias": "서버", "kind": "openbot-host", "status": "online",
                   "host_capabilities": {"installed_clis": [{"cli": "claude", "installed": true}]}}),
        ];
        let looks = looks_after_hire.load(Ordering::SeqCst);
        if looks > 0 && comes_up {
            if request.method == "GET" && request.path == "/api/peers" {
                looks_after_hire.store(looks + 1, Ordering::SeqCst);
            }
            if looks >= 3 {
                peers.push(json!({"id": "bot-new", "alias": "게임담당", "kind": "openbot", "role": "openbot", "status": "online"}));
            }
        }
        match (request.method.as_str(), request.path.as_str()) {
            (_, "/api/hubbot/internal/context") => {
                (200, json!({"config": {}, "peers": peers, "rooms": [
                    {"id": "grp:old", "name": "지난 방", "members": ["human", "hubbot"]}
                ]}))
            }
            ("POST", "/api/hosts/host-1/cli-bots") => {
                looks_after_hire.store(1, Ordering::SeqCst);
                (200, json!({"ok": true}))
            }
            ("GET", "/api/peers") => (200, json!({"peers": peers})),
            ("POST", "/api/rooms") => (200, json!({"id": "grp:made"})),
            ("POST", "/api/tasks") => (200, json!({"task": {"id": 7}})),
            _ => (200, json!({"ok": true})),
        }
    })
    .await
}

fn posted(broker: &MockHttpServer, path: &str) -> Vec<Value> {
    broker
        .requests()
        .iter()
        .filter(|request| request.method == "POST" && request.path == path)
        .map(|request| serde_json::from_str(&request.body).expect("json body"))
        .collect()
}

#[tokio::test]
async fn a_room_of_people_only_is_sent_back_until_work_has_an_owner() {
    // The reported turn: only a room, with only the person in it.
    let llm = new_work_model(vec![
        openai_response_tool(&[(
            "create_room",
            json!({"name": "게임 업무", "members": ["대표"], "bot_relay": true}),
        )]),
        openai_response_tool(&[
            ("create_room", json!({"name": "게임 업무", "members": ["대표"], "bot_relay": true})),
            ("create_and_assign_task", json!({"title": "공모전 조사", "bot_id": "알파"})),
        ]),
    ])
    .await;
    let broker = new_work_hub(true).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;

    let card = engine
        .handle_turn(turn_request("게임쪽도 업무 그룹을 하나 만들고 싶어", test_config(&llm.url("/v1"))))
        .await;
    assert!(card.staged, "{card:?}");
    assert!(
        llm.requests()[1].body.contains("방만 있으면 맡은 봇도 할 일도 없습니다"),
        "the model is told why the room alone was not staged"
    );
    assert!(card.text.contains("참여자: 대표, 알파, 허브봇"), "{}", card.text);
    assert!(card.text.contains("담당: 알파"), "{}", card.text);

    let done = engine
        .handle_turn(turn_request("확인", test_config(&llm.url("/v1"))))
        .await;
    assert!(done.text.contains("2건을 모두 실행했습니다"), "{}", done.text);
    let rooms = posted(&broker, "/api/rooms");
    let tasks = posted(&broker, "/api/tasks");
    assert_eq!((rooms.len(), tasks.len()), (1, 1));
    assert_eq!(rooms[0]["members"], json!(["human", "bot-1", "hubbot"]));
    assert_eq!(tasks[0]["parent_room_id"], rooms[0]["id"]);
    assert_eq!(tasks[0]["room_id"], rooms[0]["id"]);
    assert_eq!(tasks[0]["assignees"], json!(["bot-1"]));
    assert_eq!(tasks[0]["dispatch"], json!(true));
}

fn hire_round() -> Value {
    openai_response_tool(&[
        ("create_and_assign_task", json!({"title": "공모전 조사", "bot_id": "게임담당", "parent_room_id": "게임 업무"})),
        ("create_room", json!({"name": "게임 업무", "members": ["대표"]})),
        ("add_host_cli_bot", json!({"host_id": "서버", "alias": "게임담당", "cli": "claude"})),
    ])
}

#[tokio::test]
async fn one_card_adds_the_bot_and_gives_it_the_work() {
    let llm = new_work_model(vec![hire_round()]).await;
    let broker = new_work_hub(true).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;

    let card = engine
        .handle_turn(turn_request("새 담당을 세워서 맡겨", test_config(&llm.url("/v1"))))
        .await;
    assert!(card.staged, "{card:?}");
    assert!(card.text.contains("담당: 게임담당"), "{}", card.text);

    let done = engine
        .handle_turn(turn_request("확인", test_config(&llm.url("/v1"))))
        .await;
    assert!(done.text.contains("3건을 모두 실행했습니다"), "{}", done.text);
    let rooms = posted(&broker, "/api/rooms");
    let tasks = posted(&broker, "/api/tasks");
    assert_eq!(rooms[0]["members"], json!(["human", "bot-new", "hubbot"]));
    assert_eq!(tasks[0]["assignees"], json!(["bot-new"]));
    assert_eq!(tasks[0]["parent_room_id"], rooms[0]["id"]);
}

#[tokio::test]
async fn work_is_never_left_without_an_owner_when_the_new_bot_is_late() {
    let llm = new_work_model(vec![hire_round()]).await;
    let broker = new_work_hub(false).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    engine
        .handle_turn(turn_request("새 담당을 세워서 맡겨", test_config(&llm.url("/v1"))))
        .await;

    let done = engine
        .handle_turn(turn_request("확인", test_config(&llm.url("/v1"))))
        .await;
    assert!(done.text.contains("아직 연결되지 않아"), "{}", done.text);
    let rooms = posted(&broker, "/api/rooms");
    let tasks = posted(&broker, "/api/tasks");
    assert_eq!(rooms[0]["members"], json!(["human", "hubbot"]));
    assert_eq!(tasks[0]["assignees"], json!(["hubbot"]));
    assert!(
        tasks[0]["description"].as_str().unwrap_or_default().contains("담당 예정: 게임담당"),
        "{}",
        tasks[0]
    );
}

#[tokio::test]
async fn work_that_waits_for_a_new_bot_waits_even_without_confirmations() {
    // The hub asks for no confirmation, but adding a bot always does.
    let llm = new_work_model(vec![hire_round()]).await;
    let broker = new_work_hub(true).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let mut config = test_config(&llm.url("/v1"));
    config.confirm_before_action = false;

    let card = engine
        .handle_turn(turn_request("새 담당을 세워서 맡겨", config))
        .await;
    assert!(card.staged, "{card:?}");
    assert!(posted(&broker, "/api/tasks").is_empty(), "no task before its owner exists");
}

#[tokio::test]
async fn a_task_can_name_an_existing_room() {
    let llm = new_work_model(vec![openai_response_tool(&[(
        "create_and_assign_task",
        json!({"title": "공모전 조사", "bot_id": "알파", "parent_room_id": "지난 방"}),
    )])])
    .await;
    let broker = new_work_hub(true).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let card = engine
        .handle_turn(turn_request("그 방에 맡겨", test_config(&llm.url("/v1"))))
        .await;
    assert!(card.staged, "{card:?}");
    engine
        .handle_turn(turn_request("확인", test_config(&llm.url("/v1"))))
        .await;
    assert_eq!(posted(&broker, "/api/tasks")[0]["parent_room_id"], json!("grp:old"));
}

/// A round that adds the bot and leaves the work for later.
fn register_only() -> Value {
    openai_response_tool(&[(
        "add_host_cli_bot",
        json!({"host_id": "서버", "alias": "게임담당", "cli": "claude"}),
    )])
}

#[tokio::test]
async fn a_card_that_only_adds_the_bot_goes_on_to_the_work() {
    let llm = new_work_model(vec![
        register_only(),
        openai_response_tool(&[
            ("create_room", json!({"name": "게임 업무", "members": ["대표"]})),
            ("create_and_assign_task", json!({"title": "공모전 조사", "bot_id": "게임담당"})),
        ]),
    ])
    .await;
    let broker = new_work_hub(true).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let config = || test_config(&llm.url("/v1"));

    let first = engine
        .handle_turn(turn_request("게임 일을 새로 시작하고 싶어", config()))
        .await;
    assert!(first.staged, "{first:?}");
    let second = engine.handle_turn(turn_request("확인", config())).await;
    assert!(second.staged, "the turn goes on to a card for the work: {second:?}");
    assert_ne!(first.action_id, second.action_id);
    assert!(second.text.contains("담당: 게임담당"), "{}", second.text);
    let carried = &llm.requests()[1].body;
    assert!(carried.contains("게임 일을 새로 시작하고 싶어"), "the original request is kept");
    assert!(carried.contains("[방금 확인된 카드의 실행 결과]"));
    let shown = posted(&broker, "/api/hubbot/internal/post");
    assert!(
        shown.iter().any(|row| row.to_string().contains("1건을 모두 실행했습니다")),
        "the result is shown before the turn goes on: {shown:?}"
    );

    let done = engine.handle_turn(turn_request("확인", config())).await;
    assert!(done.text.contains("2건을 모두 실행했습니다"), "{}", done.text);
    assert_eq!(posted(&broker, "/api/tasks").len(), 1);
    assert_eq!(llm.requests().len(), 2, "a finished setup needs no further turn");
}

#[tokio::test]
async fn a_failed_follow_up_still_reports_the_card() {
    let llm = MockHttpServer::start({
        let calls = AtomicUsize::new(0);
        move |_| match calls.fetch_add(1, Ordering::SeqCst) {
            0 => (200, register_only()),
            _ => (400, json!({"error": {"message": "bad request"}})),
        }
    })
    .await;
    let broker = new_work_hub(true).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    engine
        .handle_turn(turn_request("게임 일을 새로 시작하고 싶어", test_config(&llm.url("/v1"))))
        .await;
    let done = engine
        .handle_turn(turn_request("확인", test_config(&llm.url("/v1"))))
        .await;
    assert!(done.text.contains("이어 가지 못했습니다"), "{}", done.text);
    let shown = posted(&broker, "/api/hubbot/internal/post");
    assert!(shown.iter().any(|row| row.to_string().contains("1건을 모두 실행했습니다")), "{shown:?}");
}

#[tokio::test]
async fn work_from_a_later_card_waits_with_hubbot_when_the_bot_never_came_up() {
    let llm = new_work_model(vec![
        register_only(),
        openai_response_tool(&[(
            "create_and_assign_task",
            json!({"title": "공모전 조사", "bot_id": "게임담당"}),
        )]),
    ])
    .await;
    let broker = new_work_hub(false).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let config = || test_config(&llm.url("/v1"));
    for text in ["게임 일을 새로 시작하고 싶어", "확인"] {
        let card = engine.handle_turn(turn_request(text, config())).await;
        assert!(card.staged, "{card:?}");
    }
    let done = engine.handle_turn(turn_request("확인", config())).await;
    assert!(done.text.contains("제가 담당으로 잡아"), "{}", done.text);
    assert_eq!(posted(&broker, "/api/tasks")[0]["assignees"], json!(["hubbot"]));
}

#[tokio::test]
async fn a_message_for_a_bot_that_did_not_come_up_is_not_called_done() {
    let llm = new_work_model(vec![openai_response_tool(&[
        ("send_message_to_bot", json!({"bot_id": "게임담당", "text": "시작해 주세요"})),
        ("add_host_cli_bot", json!({"host_id": "서버", "alias": "게임담당", "cli": "claude"})),
    ])])
    .await;
    let broker = new_work_hub(false).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    engine
        .handle_turn(turn_request("새 담당에게 시작하라고 해", test_config(&llm.url("/v1"))))
        .await;
    let done = engine
        .handle_turn(turn_request("확인", test_config(&llm.url("/v1"))))
        .await;
    assert!(done.text.contains("1건 성공 · 1건 실패"), "{}", done.text);
    assert!(done.text.contains("실행하지 않았습니다"), "{}", done.text);
    assert!(!done.text.contains("담당으로 잡아"), "{}", done.text);
}

#[test]
fn the_result_of_a_confirmed_card_is_never_lost() {
    let card = |shown| ConfirmedCard {
        output: TurnExecutionOutput {
            text: "✅ 결과".to_owned(),
            job_id: Some(3),
            ..TurnExecutionOutput::default()
        },
        shown,
    };
    let next = |text: &str| {
        Ok(TurnExecutionOutput {
            text: text.to_owned(),
            ..TurnExecutionOutput::default()
        })
    };
    let text = |result: TurnExecutionResult| result.expect("reply").text;

    assert_eq!(text(card(true).join(next("다음"))), "다음");
    assert_eq!(text(card(false).join(next("다음"))), "✅ 결과\n\n다음");
    assert_eq!(text(card(false).join(next(""))), "✅ 결과");
    let cancelled = || Err(TurnExecutionError::Cancelled);
    assert!(text(card(false).join(cancelled())).starts_with("✅ 결과"));
    assert!(matches!(
        card(true).join(cancelled()),
        Err(TurnExecutionError::Cancelled)
    ));
    // Already shown: only what is left is said.
    let failed = text(card(true).join(Err(TurnExecutionError::EmptyModelReply)));
    assert!(!failed.contains("✅ 결과") && failed.contains("이어 가지 못했습니다"));
}

#[tokio::test]
async fn work_for_a_bot_that_is_not_up_yet_waits_even_without_confirmations() {
    let llm = new_work_model(vec![
        register_only(),
        openai_response_tool(&[(
            "create_and_assign_task",
            json!({"title": "공모전 조사", "bot_id": "게임담당"}),
        )]),
    ])
    .await;
    let broker = new_work_hub(true).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let config = || {
        let mut config = test_config(&llm.url("/v1"));
        config.confirm_before_action = false;
        config
    };
    engine
        .handle_turn(turn_request("게임 일을 새로 시작하고 싶어", config()))
        .await;
    let card = engine.handle_turn(turn_request("확인", config())).await;
    assert!(card.staged, "{card:?}");
    assert!(posted(&broker, "/api/tasks").is_empty(), "no task before its owner is up");
    engine.handle_turn(turn_request("확인", config())).await;
    assert_eq!(posted(&broker, "/api/tasks")[0]["assignees"], json!(["bot-new"]));
}

/// Hub where the bot of the agent "화가" once went by "기획", and the agent that
/// is really called "기획" is not a bot until it is registered.
async fn renamed_hub(keeps_members: bool) -> MockHttpServer {
    named_hub("화가", keeps_members).await
}

/// [`renamed_hub`], with the alias that the bot of "화가" goes by now.
async fn named_hub(alias: &str, keeps_members: bool) -> MockHttpServer {
    let alias = Arc::new(Mutex::new(alias.to_owned()));
    let members = Arc::new(Mutex::new(json!(["human", "hubbot"])));
    let hired = Arc::new(AtomicBool::new(false));
    MockHttpServer::start(move |request| {
        let mut peers = vec![
            json!({"id": "human", "alias": "대표", "role": "human", "status": "online"}),
            json!({"id": "bot-1", "alias": *alias.lock().expect("alias"), "agent_name": "화가", "display_name": "화가", "alias_history": ["기획"], "kind": "openbot",
                   "role": "openbot", "status": "online", "host_id": "host-1", "agent_id": "agent-1"}),
        ];
        if hired.load(Ordering::SeqCst) {
            peers.push(json!({"id": "bot-2", "alias": "기획", "agent_name": "기획", "kind": "openbot",
                              "role": "openbot", "status": "online", "host_id": "host-1", "agent_id": "agent-2"}));
        }
        let host = |agents: Value| json!({"id": "host-1", "alias": "랩", "kind": "openbot-host", "status": "online", "agents": agents});
        let mut members = members.lock().expect("members");
        match (request.method.as_str(), request.path.as_str()) {
            // The turn context leaves the agents out.
            (_, "/api/hubbot/internal/context") => {
                peers.push(host(json!([])));
                (200, json!({"config": {}, "peers": peers, "rooms": [
                    {"id": "grp:game", "name": "게임 방", "members": members.clone(), "bot_relay": true}
                ]}))
            }
            ("GET", "/api/peers") => {
                peers.push(host(json!([
                    {"id": "agent-1", "name": "화가"}, {"id": "agent-2", "name": "기획"}
                ])));
                (200, json!({"peers": peers}))
            }
            ("POST", "/api/peers") if *alias.lock().expect("alias") == "기획" => {
                (409, json!({"error": "alias already exists"}))
            }
            ("POST", "/api/peers") => {
                hired.store(true, Ordering::SeqCst);
                (201, json!({"id": "bot-2"}))
            }
            ("PATCH", "/api/peers/bot-1") => {
                let body: Value = serde_json::from_str(&request.body).expect("json body");
                *alias.lock().expect("alias") = body["alias"].as_str().expect("alias").to_owned();
                (200, json!({"ok": true}))
            }
            ("PATCH", "/api/rooms/grp%3Agame") => {
                let body: Value = serde_json::from_str(&request.body).expect("json body");
                if keeps_members {
                    *members = body["members"].clone();
                }
                (200, json!({"id": "grp:game", "members": members.clone()}))
            }
            _ => (200, json!({"ok": true})),
        }
    })
    .await
}

fn invite(name: &str) -> (&'static str, Value) {
    ("update_room", json!({"room_id": "게임 방", "add_members": [name]}))
}

fn room_members(broker: &MockHttpServer) -> Vec<Value> {
    broker
        .requests()
        .iter()
        .filter(|request| request.method == "PATCH" && request.path.starts_with("/api/rooms/"))
        .map(|request| serde_json::from_str::<Value>(&request.body).expect("json body")["members"].clone())
        .collect()
}

#[tokio::test]
async fn an_invited_bot_is_the_one_with_that_name_and_not_one_that_had_it() {
    // The reported turn: the name leads to a bot that only used to have it.
    let llm = new_work_model(vec![
        openai_response_tool(&[invite("기획")]),
        openai_response_tool(&[
            invite("기획"),
            ("register_host_agent", json!({"host_id": "랩", "agent_id": "agent-2", "agent_name": "기획"})),
        ]),
    ])
    .await;
    let broker = renamed_hub(true).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;

    let card = engine
        .handle_turn(turn_request("기획 만들었으니 게임 방에 초대해", test_config(&llm.url("/v1"))))
        .await;
    assert!(card.staged, "{card:?}");
    assert!(
        llm.requests()[1].body.contains("agent_id agent-2"),
        "the model is told which agent has the name"
    );
    assert!(card.text.contains("하위 에이전트: 기획 (agent-2)"), "{}", card.text);
    assert!(card.text.contains("추가: 기획"), "{}", card.text);
    assert!(!card.text.contains("화가"), "{}", card.text);

    let done = engine
        .handle_turn(turn_request("확인", test_config(&llm.url("/v1"))))
        .await;
    assert_eq!(room_members(&broker), [json!(["human", "hubbot", "bot-2"])], "{}", done.text);
    assert!(done.text.contains("지금 참여자: 대표, 허브봇, 기획"), "{}", done.text);
}

#[tokio::test]
async fn a_name_nobody_has_is_not_put_on_another_agent() {
    let llm = new_work_model(vec![
        openai_response_tool(&[(
            "register_host_agent",
            json!({"host_id": "랩", "agent_id": "agent-1", "agent_name": "화가", "alias": "번역"}),
        )]),
        openai_response_text("랩에는 '번역'이라는 봇이 없습니다."),
    ])
    .await;
    let broker = renamed_hub(true).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let answer = engine
        .handle_turn(turn_request("번역 봇 등록해", test_config(&llm.url("/v1"))))
        .await;
    assert!(!answer.staged, "{answer:?}");
    assert!(llm.requests()[1].body.contains("다른 봇에 이름만 붙이지 말고"));
}

#[tokio::test]
async fn a_room_that_did_not_change_is_not_called_done() {
    let llm = new_work_model(vec![openai_response_tool(&[invite("화가")])]).await;
    let broker = renamed_hub(false).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let card = engine
        .handle_turn(turn_request("화가 초대해", test_config(&llm.url("/v1"))))
        .await;
    assert!(card.staged, "{card:?}");
    let done = engine
        .handle_turn(turn_request("확인", test_config(&llm.url("/v1"))))
        .await;
    assert!(done.text.contains("요청과 다릅니다"), "{}", done.text);
    assert!(!done.text.contains("모두 실행했습니다"), "{}", done.text);
}

#[tokio::test]
async fn the_same_invitation_is_not_put_up_twice() {
    let llm = new_work_model(vec![
        openai_response_tool(&[invite("화가")]),
        openai_response_tool(&[invite("화가")]),
        openai_response_text("이미 방에 있습니다."),
    ])
    .await;
    let broker = renamed_hub(true).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    for text in ["화가 초대해", "확인", "아니, 다른 봇을 불렀잖아"] {
        let turn = engine
            .handle_turn(turn_request(text, test_config(&llm.url("/v1"))))
            .await;
        assert_eq!(turn.staged, text == "화가 초대해", "{}", turn.text);
    }
    assert!(
        llm.requests()
            .last()
            .expect("last round")
            .body
            .contains("바뀌는 것이 없습니다")
    );
}

#[tokio::test]
async fn a_name_goes_back_to_its_own_agent_on_one_card() {
    // The bot of another agent goes by the name; the model only registers and invites.
    let llm = new_work_model(vec![
        openai_response_tool(&[
            invite("기획"),
            ("register_host_agent", json!({"host_id": "랩", "agent_id": "agent-2", "agent_name": "기획"})),
        ]),
        openai_response_text("기획을 초대했습니다."),
    ])
    .await;
    let broker = named_hub("기획", true).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let card = engine
        .handle_turn(turn_request("기획 만들었으니 게임 방에 초대해", test_config(&llm.url("/v1"))))
        .await;
    assert!(card.staged, "{card:?}");
    assert!(card.text.contains("현재 별칭 → 새 별칭: 기획 → 화가"), "{}", card.text);
    assert!(card.text.contains("추가: 기획"), "{}", card.text);

    let done = engine
        .handle_turn(turn_request("확인", test_config(&llm.url("/v1"))))
        .await;
    assert_eq!(room_members(&broker), [json!(["human", "hubbot", "bot-2"])], "{}", done.text);
    assert_eq!(done.text, "기획을 초대했습니다.");
}

#[tokio::test]
async fn an_agent_that_is_not_a_bot_yet_is_seen_by_name() {
    let peers = parse_peer_infos(&[json!({
        "id": "host-1", "alias": "랩", "kind": "openbot-host", "status": "online",
        "unregistered_agents": ["기획", "번역"],
    })]);
    let (_, hosts) = peer_prompt_lines(&peers, &SecretRedactor::default());
    assert!(hosts.contains("등록 안 된 에이전트=기획, 번역"), "{hosts}");
}
