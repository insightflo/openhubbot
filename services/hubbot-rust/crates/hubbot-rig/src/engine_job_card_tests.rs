// Integration coverage for what a running job shows on its chat card.
// Included inside `engine::tests`, like `engine_handoff_tests.rs`.

const REQUEST: &str = "1월 블로그 글감 10개 골라줘. 연말정산 위주로";
const OFF_REQUEST_NOTE: &str = "모은 후보가 대부분 여행 글감이에요.";

fn plan_call(topic: &str, expected: Option<(&str, i64)>) -> Value {
    plan_call_with_step_status(topic, "in_progress", expected)
}

fn plan_call_completed(topic: &str, expected: Option<(&str, i64)>) -> Value {
    plan_call_with_step_status(topic, "completed", expected)
}

fn plan_call_with_step_status(
    topic: &str,
    second_step_status: &str,
    expected: Option<(&str, i64)>,
) -> Value {
    let mut args = json!({
        "goal": "블로그 글감 고르기",
        "phase": "active",
        "steps": [
            {"content": "지난 글 살펴보기", "status": "completed", "evidence": "3편을 봤어요."},
            {"content": format!("{topic} 후보 모으기"), "status": second_step_status}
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
                plan_call_completed("연말정산", Some((&instance, revision)))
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
        |call, body| match call {
            0 => plan_call("여행", None),
            1..=7 => openai_response_tool(&[("list_tasks", json!({"status": "all", "limit": call}))]),
            8 => {
                let (instance, revision) = quoted_plan_version(body);
                plan_call_completed("여행", Some((&instance, revision)))
            }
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
            0 => plan_call_completed("여행", None),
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
        |call, body| match call {
            0 => plan_call("연말정산", None),
            1 => openai_response_tool(&[("list_tasks", json!({"status": "all", "limit": call}))]),
            2 => {
                let (instance, revision) = quoted_plan_version(body);
                plan_call_completed("연말정산", Some((&instance, revision)))
            }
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

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn multi_step_goal_enters_waiting_and_resumes_same_job_through_bot_report_and_followup() {
    let model = CardModel::start(
        false,
        |_| openai_response_text("{\"off_request\": false}"),
        |call, body| match call {
            // Turn 1 (soft-detached foreground turn): creates 5-step plan with only step 1 done.
            0 => openai_response_tool(&[(
                "todo_write",
                json!({
                    "goal": "5단계 출시 점검",
                    "phase": "active",
                    "steps": [
                        {"content": "1단계 요구사항 정리", "status": "completed", "evidence": "정리 끝"},
                        {"content": "2단계 초안 작성", "status": "in_progress", "owner_bot_id": "worker-a"},
                        {"content": "3단계 QA 검증", "status": "pending"},
                        {"content": "4단계 문서 보완", "status": "pending"},
                        {"content": "5단계 배포 확인", "status": "pending"}
                    ],
                    "facts": []
                }),
            )]),
            1 => openai_response_tool(&[("list_tasks", json!({"status": "all", "limit": 1}))]),
            2 => openai_response_text("1단계를 마쳤고 worker-a의 2단계 결과를 기다리고 있어요."),
            // Turn 2 (bound bot report from worker-a): completes step 2 only, steps 3..5 stay pending.
            3 => {
                let (instance, revision) = quoted_plan_version(body);
                openai_response_tool(&[(
                    "todo_write",
                    json!({
                        "goal": "5단계 출시 점검",
                        "phase": "active",
                        "expected_instance_id": instance,
                        "expected_revision": revision,
                        "steps": [
                            {"content": "1단계 요구사항 정리", "status": "completed", "evidence": "정리 끝"},
                            {"content": "2단계 초안 작성", "status": "completed", "owner_bot_id": "worker-a", "evidence": "초안 수신"},
                            {"content": "3단계 QA 검증", "status": "pending"},
                            {"content": "4단계 문서 보완", "status": "pending"},
                            {"content": "5단계 배포 확인", "status": "pending"}
                        ],
                        "facts": ["worker-a 초안 도착"]
                    }),
                )])
            }
            4 => openai_response_text("worker-a 초안을 반영했고 3단계 진행을 기다리고 있어요."),
            // Turn 3 (operator follow-up via steer_or_resume_job): completes steps 3..5.
            5 => {
                let (instance, _) = quoted_plan_version(body);
                openai_response_tool(&[(
                    "todo_write",
                    json!({
                        "goal": "5단계 출시 점검",
                        "phase": "complete",
                        "expected_instance_id": instance,
                        "expected_revision": 2,
                        "steps": [
                            {"content": "1단계 요구사항 정리", "status": "completed", "evidence": "정리 끝"},
                            {"content": "2단계 초안 작성", "status": "completed", "owner_bot_id": "worker-a", "evidence": "초안 수신"},
                            {"content": "3단계 QA 검증", "status": "completed", "evidence": "통과"},
                            {"content": "4단계 문서 보완", "status": "completed", "evidence": "완료"},
                            {"content": "5단계 배포 확인", "status": "completed", "evidence": "정상"}
                        ],
                        "facts": ["worker-a 초안 도착"]
                    }),
                )])
            }
            _ => openai_response_text("5단계 출시 점검을 모두 완료했습니다."),
        },
    )
    .await;
    let (mut engine, _broker, _dir) = job_card_engine(&model.server.base_url).await;
    engine.text_soft_detach_env = Some(100);
    engine.report_coalesce_ms = 10;

    let mut request = turn_request("5단계 출시 점검 진행해줘", test_config(&model.server.base_url));
    request.message_id = Some(5501);
    let response = engine.handle_turn(request).await;
    let job_id = response.job_id.expect("turn 1 soft-detached");

    // Turn 1 finishes -> job MUST enter Waiting (NOT Completed) with finished_at = None.
    timeout(Duration::from_secs(10), async {
        loop {
            if engine
                .pool()
                .get_job(job_id)
                .unwrap()
                .is_some_and(|job| job.status == HubBotJobStatus::Waiting)
            {
                break;
            }
            sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .expect("job transitions to waiting after step 1");

    let waiting_row = engine.pool().get_job(job_id).unwrap().unwrap();
    assert_eq!(waiting_row.status, HubBotJobStatus::Waiting);
    assert!(waiting_row.finished_at.is_none());
    let cards = engine.pool().job_cards(10).expect("cards");
    assert_eq!(cards.cards.len(), 1);
    assert_eq!(cards.cards[0]["id"], job_id);
    assert_eq!(cards.cards[0]["status"], "waiting");
    assert!(cards.cards[0]["finished_at"].is_null());
    assert!(cards.active.is_empty(), "waiting job must not hold active typing indicator");

    // Bound bot report arrives -> resumes the SAME job_id (no duplicate job rows!).
    engine
        .handle_bot_report(BotReportInput {
            bot_id: "worker-a".to_owned(),
            bot_name: "Worker A".to_owned(),
            text: "2단계 초안 작성 완료했습니다.".to_owned(),
            report_message_id: Some(7701),
            attachments: Vec::new(),
            room_id: Some("direct:worker-a".to_owned()),
            origin_room_id: Some("direct:hubbot".to_owned()),
            origin_room_resolved: true,
            origin_outreach_id: None,
            config: Some(test_config(&model.server.base_url)),
        })
        .await;

    timeout(Duration::from_secs(10), async {
        loop {
            let plan = engine
                .pool()
                .read_working_plan("direct:hubbot")
                .unwrap()
                .unwrap();
            let job = engine.pool().get_job(job_id).unwrap().unwrap();
            if plan.revision >= 2 && job.status == HubBotJobStatus::Waiting {
                break;
            }
            sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .expect("bound bot report advances step 2 and keeps job waiting");

    assert_eq!(
        engine.pool().list_jobs(None, 20).unwrap().len(),
        1,
        "bound bot report must resume the SAME job row rather than fragmenting"
    );
    let after_bot = engine.pool().job_cards(10).expect("cards").cards.remove(0);
    assert_eq!(after_bot["id"], job_id);
    assert_eq!(after_bot["status"], "waiting");
    assert_eq!(after_bot["steps"][1]["status"], "completed");
    assert_eq!(after_bot["steps"][2]["status"], "pending");

    // Follow-up instruction resumes the SAME job row and finishes steps 3..5 -> Completed!
    let resumed = engine
        .steer_or_resume_job(job_id, "남은 3~5단계 끝까지 마무리해 줘")
        .await
        .expect("resume waiting job");
    assert_eq!(resumed.id, job_id);

    let finished = wait_for_terminal_job(&engine, job_id).await;
    assert_eq!(finished.id, job_id);
    assert_eq!(finished.status, HubBotJobStatus::Completed);
    assert!(finished.finished_at.is_some());
    assert_eq!(
        engine.pool().list_jobs(None, 20).unwrap().len(),
        1,
        "entire multi-step goal must stay in a single job row"
    );
    let final_card = engine.pool().job_cards(10).expect("cards").cards.remove(0);
    assert_eq!(final_card["id"], job_id);
    assert_eq!(final_card["status"], "completed");
    assert!(final_card["steps"].as_array().unwrap().iter().all(|s| s["status"] == "completed"));
}
