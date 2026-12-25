// Integration coverage for what a running job shows on its chat card.
// Included inside `engine::tests`, like `engine_handoff_tests.rs`.

const REQUEST: &str = "1월 블로그 글감 10개 골라줘. 연말정산 위주로";
const OFF_REQUEST_NOTE: &str = "모은 후보가 대부분 여행 글감이에요.";

fn plan_call(topic: &str, expected: Option<(&str, i64)>) -> Value {
    let mut args = json!({
        "goal": "블로그 글감 고르기",
        "phase": "active",
        "steps": [
            {"content": "지난 글 살펴보기", "status": "completed", "evidence": "3편을 봤어요."},
            {"content": format!("{topic} 후보 모으기"), "status": "in_progress"}
        ],
        "facts": []
    });
    if let Some((instance, revision)) = expected {
        args["expected_instance_id"] = json!(instance);
        args["expected_revision"] = json!(revision);
    }
    openai_response_tool(&[("todo_write", args)])
}

/// Model double that tells the direction check apart from the job's own calls.
struct CardModel {
    server: MockHttpServer,
    work_calls: Arc<AtomicUsize>,
}

impl CardModel {
    /// `paced` holds each answer after a plan until its check was served.
    async fn start(
        paced: bool,
        check: impl Fn(&str) -> Value + Send + Sync + 'static,
        work: impl Fn(usize, &str) -> Value + Send + Sync + 'static,
    ) -> Self {
        let work_calls = Arc::new(AtomicUsize::new(0));
        let calls = Arc::clone(&work_calls);
        let checks = AtomicUsize::new(0);
        let plans = AtomicUsize::new(0);
        let server = MockHttpServer::start(move |request| {
            if request.body.contains("부탁받은 방향으로 가는지") {
                let verdict = check(&request.body);
                checks.fetch_add(1, Ordering::SeqCst);
                return (200, verdict);
            }
            // The check runs beside the job. Hold the next answer until it was
            // served, plus a moment for the engine to store it.
            let waited = Instant::now();
            while paced
                && checks.load(Ordering::SeqCst) < plans.load(Ordering::SeqCst)
                && waited.elapsed() < Duration::from_secs(3)
            {
                std::thread::sleep(Duration::from_millis(5));
            }
            std::thread::sleep(Duration::from_millis(150));
            let answer = work(calls.fetch_add(1, Ordering::SeqCst), &request.body);
            if answer.to_string().contains("todo_write") {
                plans.fetch_add(1, Ordering::SeqCst);
            }
            (200, answer)
        })
        .await;
        Self { server, work_calls }
    }

    fn bodies(&self) -> Vec<String> {
        self.server
            .requests()
            .into_iter()
            .map(|request| request.body)
            .collect()
    }
}

/// `(instance id, revision)` of the plan quoted in a request body.
fn quoted_plan_version(result_body: &str) -> (String, i64) {
    let instance = result_body
        .split("wp-")
        .nth(1)
        .map(|rest| {
            rest.chars()
                .take_while(|ch| ch.is_ascii_alphanumeric() || *ch == '-')
                .collect::<String>()
        })
        .expect("the plan write result names its instance");
    (format!("wp-{instance}"), 1)
}

async fn job_card_engine(model_url: &str) -> (HubBotEngine, MockHttpServer, TestTempDir) {
    let config_url = model_url.to_owned();
    let broker = MockHttpServer::start(move |request| {
        if request.path == "/api/hubbot/internal/context" {
            (200, json!({"config": test_config(&config_url), "peers": []}))
        } else {
            (200, json!({"ok": true, "message_id": 913}))
        }
    })
    .await;
    let dir = TestTempDir::new();
    let client = Arc::new(BrokerClient::new(broker.base_url.clone(), "hub-token").expect("broker"));
    let engine = HubBotEngine::open(client, dir.path.join("jobs.db"), 2)
        .expect("engine")
        .with_direction_check_after(0);
    engine.record_turn_config(&test_config(model_url));
    (engine, broker, dir)
}

fn person_job() -> HubBotJobInput {
    HubBotJobInput::background("글감 고르기", REQUEST)
        .from_room("direct:hubbot")
        .requested_by("human")
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_job_that_leaves_the_request_is_flagged_and_told_to_return() {
    let model = CardModel::start(
        true,
        |body| {
            let verdict = if body.contains("여행 후보") {
                format!("{{\"off_request\": true, \"note\": \"{OFF_REQUEST_NOTE}\"}}")
            } else {
                "{\"off_request\": false}".to_owned()
            };
            openai_response_text(&verdict)
        },
        |call, body| match call {
            0 => plan_call("여행", None),
            1 | 3 => openai_response_tool(&[("list_tasks", json!({"status": "all", "limit": call}))]),
            2 => {
                let (instance, revision) = quoted_plan_version(body);
                plan_call("연말정산", Some((&instance, revision)))
            }
            _ => openai_response_text("연말정산 글감 10개를 골랐어요."),
        },
    )
    .await;
    let (engine, broker, _dir) = job_card_engine(&model.server.base_url).await;
    let job = engine.spawn_background_job(person_job()).await.expect("spawn");

    let mut seen = Vec::new();
    timeout(Duration::from_secs(10), async {
        loop {
            let cards = engine.pool().job_cards(10).expect("cards").cards;
            if let Some(state) = cards
                .first()
                .and_then(|card| card["direction"]["state"].as_str().map(str::to_owned))
                && seen.last() != Some(&state)
            {
                seen.push(state);
            }
            if engine.pool().get_job(job.id).unwrap().unwrap().is_terminal() {
                break;
            }
            sleep(Duration::from_millis(5)).await;
        }
    })
    .await
    .expect("job ends");
    assert_eq!(seen, ["off_request", "back_on_track"]);

    let work_bodies = model
        .bodies()
        .into_iter()
        .filter(|body| !body.contains("부탁받은 방향으로 가는지"))
        .collect::<Vec<_>>();
    assert_eq!(model.work_calls.load(Ordering::SeqCst), 5);
    assert!(!work_bodies[0].contains(OFF_REQUEST_NOTE));
    assert!(work_bodies[2].contains(OFF_REQUEST_NOTE), "{}", work_bodies[2]);

    let card = engine.pool().job_cards(10).expect("cards").cards.remove(0);
    assert_eq!(card["direction"]["note"], OFF_REQUEST_NOTE);
    assert_eq!(card["request"], REQUEST);
    assert_eq!(card["steps"][0]["detail"], "3편을 봤어요.");
    assert_eq!(card["steps"][1]["title"], "연말정산 후보 모으기");
    assert!(card["live"].is_null(), "a finished job has no live state");

    // The finding stays on the card: only the final report is posted.
    let posts = broker
        .requests()
        .into_iter()
        .filter(|request| request.path == "/api/hubbot/internal/post")
        .collect::<Vec<_>>();
    assert!(posts.iter().all(|post| !post.body.contains(OFF_REQUEST_NOTE)), "{posts:?}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_accepted_direction_is_no_longer_a_problem() {
    let model = CardModel::start(
        false,
        |_| {
            openai_response_text(&format!(
                "{{\"off_request\": true, \"note\": \"{OFF_REQUEST_NOTE}\"}}"
            ))
        },
        |call, _| match call {
            0 => plan_call("여행", None),
            1..=8 => openai_response_tool(&[("list_tasks", json!({"status": "all", "limit": call}))]),
            _ => openai_response_text("골랐어요."),
        },
    )
    .await;
    let (engine, _broker, _dir) = job_card_engine(&model.server.base_url).await;
    let job = engine.spawn_background_job(person_job()).await.expect("spawn");
    let state = || {
        engine.pool().job_cards(10).expect("cards").cards.first().and_then(|card| {
            card["direction"]["state"].as_str().map(str::to_owned)
        })
    };
    timeout(Duration::from_secs(5), async {
        while state().is_none() {
            sleep(Duration::from_millis(5)).await;
        }
    })
    .await
    .expect("flagged");
    engine.pool().accept_job_direction(job.id).expect("accept");
    assert_eq!(state().as_deref(), Some("accepted"));
    wait_for_terminal_job(&engine, job.id).await;
    assert_eq!(state().as_deref(), Some("accepted"));
    // A verdict that lands after the end describes nothing the job can fix.
    engine
        .pool()
        .save_job_direction(
            job.id,
            &crate::job_progress::JobDirection::new(
                crate::job_progress::DirectionState::OffRequest,
                "늦은 판정",
            ),
        )
        .expect("late write is ignored");
    assert_eq!(state().as_deref(), Some("accepted"));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_long_job_without_steps_is_asked_for_them_once() {
    let model = CardModel::start(
        false,
        |_| openai_response_text("{\"off_request\": false}"),
        |call, _| match call {
            0..=5 => openai_response_tool(&[("list_tasks", json!({"status": "all", "limit": call + 1}))]),
            _ => openai_response_text("끝났어요."),
        },
    )
    .await;
    let (engine, _broker, _dir) = job_card_engine(&model.server.base_url).await;
    let job = engine.spawn_background_job(person_job()).await.expect("spawn");
    wait_for_terminal_job(&engine, job.id).await;
    let bodies = model.bodies();
    let asked = |index: usize| bodies[index].matches("작업 단계 요청").count();
    assert_eq!((asked(2), asked(3), asked(6)), (0, 1, 1));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn work_nobody_asked_for_gets_no_card_and_no_extra_model_calls() {
    let model = CardModel::start(
        false,
        |_| panic!("an unwatched job must not be checked"),
        |call, _| match call {
            0 => plan_call("여행", None),
            _ => openai_response_text("끝났어요."),
        },
    )
    .await;
    let (engine, _broker, _dir) = job_card_engine(&model.server.base_url).await;
    let job = engine
        .spawn_background_job(HubBotJobInput::background("점검", "점검").requested_by("watcher"))
        .await
        .expect("spawn");
    wait_for_terminal_job(&engine, job.id).await;
    let cards = engine.pool().job_cards(10).expect("cards");
    assert!(cards.cards.is_empty());
    assert_eq!(cards.pending, 0);
    assert_eq!(model.bodies().len(), 2);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_detached_turn_card_points_at_the_message_that_asked() {
    let model = CardModel::start(
        false,
        |_| openai_response_text("{\"off_request\": false}"),
        |call, _| match call {
            0 => plan_call("연말정산", None),
            1 | 2 => openai_response_tool(&[("list_tasks", json!({"status": "all", "limit": call}))]),
            _ => openai_response_text("끝났어요."),
        },
    )
    .await;
    let (mut engine, _broker, _dir) = job_card_engine(&model.server.base_url).await;
    engine.text_soft_detach_env = Some(200);
    let mut request = turn_request(REQUEST, test_config(&model.server.base_url));
    request.message_id = Some(4321);
    let response = engine.handle_turn(request).await;
    let job_id = response.job_id.expect("detached");
    wait_for_terminal_job(&engine, job_id).await;
    let card = engine.pool().job_cards(10).expect("cards").cards.remove(0);
    assert_eq!(card["request_message_id"], 4321);
    assert_eq!(card["title"], REQUEST);
    assert!(engine.pool().job_cards(10).expect("cards").active.is_empty());
    assert_eq!(card["steps"][1]["title"], "연말정산 후보 모으기");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_quick_job_without_steps_shows_no_card() {
    let model = CardModel::start(
        false,
        |_| openai_response_text("{\"off_request\": false}"),
        |_, _| openai_response_text("바로 끝났어요."),
    )
    .await;
    let (engine, _broker, _dir) = job_card_engine(&model.server.base_url).await;
    let job = engine.spawn_background_job(person_job()).await.expect("spawn");
    let running = engine.pool().job_cards(10).expect("cards");
    assert_eq!(running.pending, 1);
    assert_eq!(running.active[0]["id"], job.id);
    assert_eq!(running.active[0]["room_id"], "direct:hubbot");
    let past_the_limit = engine.pool().job_cards(0).expect("cards");
    assert_eq!(past_the_limit.active.len(), 1, "a running job is never cut");
    wait_for_terminal_job(&engine, job.id).await;
    let cards = engine.pool().job_cards(10).expect("cards");
    assert!(cards.cards.is_empty());
    assert_eq!(cards.pending, 0);
}
