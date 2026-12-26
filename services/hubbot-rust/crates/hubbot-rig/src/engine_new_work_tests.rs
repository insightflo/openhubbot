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
            ("GET", "/api/peers") => {
                if looks_after_hire.load(Ordering::SeqCst) > 0
                    && looks_after_hire.fetch_add(1, Ordering::SeqCst) >= 3
                    && comes_up
                {
                    peers.push(json!({"id": "bot-new", "alias": "게임담당", "kind": "openbot", "role": "openbot", "status": "online"}));
                }
                (200, json!({"peers": peers}))
            }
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
