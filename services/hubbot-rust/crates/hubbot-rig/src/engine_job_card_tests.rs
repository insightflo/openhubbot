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

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn multi_step_detached_goal_survives_waiting_restart_running_restart_and_transient_error() {
    let model_calls = Arc::new(AtomicUsize::new(0));
    let calls = Arc::clone(&model_calls);
    let llm = MockHttpServer::start(move |request| {
        if request.body.contains("부탁받은 방향으로 가는지") {
            return (200, openai_response_text("{\"off_request\": false}"));
        }
        std::thread::sleep(Duration::from_millis(80));
        let call = calls.fetch_add(1, Ordering::SeqCst);
        match call {
            // Turn 1 (soft-detached foreground turn): completes step 1 of 5, leaves steps 2..5 open.
            0 => (
                200,
                openai_response_tool(&[(
                    "todo_write",
                    json!({
                        "goal": "연속성 검증 5단계",
                        "phase": "active",
                        "steps": [
                            {"content": "1단계 범위 정리", "status": "completed", "evidence": "정리 완료"},
                            {"content": "2단계 초안 작성", "status": "in_progress", "owner_bot_id": "worker-a"},
                            {"content": "3단계 재시작 복구 점검", "status": "pending"},
                            {"content": "4단계 일시 오류 복구", "status": "pending"},
                            {"content": "5단계 최종 마감", "status": "pending"}
                        ],
                        "facts": []
                    }),
                )]),
            ),
            1 => (
                200,
                openai_response_tool(&[("list_tasks", json!({"status": "all", "limit": 1}))]),
            ),
            2 => (
                200,
                openai_response_text("1단계 완료, worker-a 2단계 보고를 기다리고 있어요."),
            ),
            // Turn 2 (bound bot report AFTER Restart #1): completes step 2 (revision 1 -> 2).
            3 => {
                let (instance, _) = quoted_plan_version(&request.body);
                (
                    200,
                    openai_response_tool(&[(
                        "todo_write",
                        json!({
                            "goal": "연속성 검증 5단계",
                            "phase": "active",
                            "expected_instance_id": instance,
                            "expected_revision": 1,
                            "steps": [
                                {"content": "1단계 범위 정리", "status": "completed", "evidence": "정리 완료"},
                                {"content": "2단계 초안 작성", "status": "completed", "owner_bot_id": "worker-a", "evidence": "초안 도착"},
                                {"content": "3단계 재시작 복구 점검", "status": "pending"},
                                {"content": "4단계 일시 오류 복구", "status": "pending"},
                                {"content": "5단계 최종 마감", "status": "pending"}
                            ],
                            "facts": ["worker-a 초안 반영"]
                        }),
                    )]),
                )
            }
            4 => (
                200,
                openai_response_text("2단계 반영 완료, 3단계 진행 대기 중입니다."),
            ),
            // Turn 3 (recovered resumed detached_turn AFTER Restart #2): completes step 3 (revision 2 -> 3).
            5 => {
                let (instance, _) = quoted_plan_version(&request.body);
                (
                    200,
                    openai_response_tool(&[(
                        "todo_write",
                        json!({
                            "goal": "연속성 검증 5단계",
                            "phase": "active",
                            "expected_instance_id": instance,
                            "expected_revision": 2,
                            "steps": [
                                {"content": "1단계 범위 정리", "status": "completed", "evidence": "정리 완료"},
                                {"content": "2단계 초안 작성", "status": "completed", "owner_bot_id": "worker-a", "evidence": "초안 도착"},
                                {"content": "3단계 재시작 복구 점검", "status": "completed", "evidence": "재시작 복구 확인"},
                                {"content": "4단계 일시 오류 복구", "status": "in_progress"},
                                {"content": "5단계 최종 마감", "status": "pending"}
                            ],
                            "facts": ["worker-a 초안 반영"]
                        }),
                    )]),
                )
            }
            6 => (
                200,
                openai_response_text("재시작 복구 후 3단계까지 마쳤고 4단계 진행을 기다립니다."),
            ),
            // Turn 4 (transient 503 failure on step 4 — 2 calls because complete_with_transient_retry retries once).
            7 | 8 => (
                503,
                json!({"error": {"message": "HTTP 503 Service Unavailable"}}),
            ),
            // Turn 5 (retry follow-up on SAME job_id): completes steps 4..5 (revision 3 -> 4).
            9 => {
                let (instance, _) = quoted_plan_version(&request.body);
                (
                    200,
                    openai_response_tool(&[(
                        "todo_write",
                        json!({
                            "goal": "연속성 검증 5단계",
                            "phase": "complete",
                            "expected_instance_id": instance,
                            "expected_revision": 3,
                            "steps": [
                                {"content": "1단계 범위 정리", "status": "completed", "evidence": "정리 완료"},
                                {"content": "2단계 초안 작성", "status": "completed", "owner_bot_id": "worker-a", "evidence": "초안 도착"},
                                {"content": "3단계 재시작 복구 점검", "status": "completed", "evidence": "재시작 복구 확인"},
                                {"content": "4단계 일시 오류 복구", "status": "completed", "evidence": "재시도 성공"},
                                {"content": "5단계 최종 마감", "status": "completed", "evidence": "최종 확인"}
                            ],
                            "facts": ["worker-a 초안 반영"]
                        }),
                    )]),
                )
            }
            _ => (200, openai_response_text("5단계 연속성 점검을 모두 완료했습니다.")),
        }
    })
    .await;

    let llm_url = llm.base_url.clone();
    let broker_llm_url = llm_url.clone();
    let broker = MockHttpServer::start(move |request| {
        if request.path == "/api/hubbot/internal/context" {
            (200, json!({"config": test_config(&broker_llm_url), "peers": []}))
        } else {
            (200, json!({"ok": true, "message_id": 914}))
        }
    })
    .await;

    let dir = TestTempDir::new();
    let db_path = dir.path.join("continuity.db");
    let open_engine = || {
        let client =
            Arc::new(BrokerClient::new(broker.base_url.clone(), "hub-token").expect("broker"));
        let mut engine = HubBotEngine::open(client, &db_path, 2)
            .expect("open engine")
            .with_direction_check_after(0);
        engine.text_soft_detach_env = Some(100);
        engine.report_coalesce_ms = 10;
        engine.record_turn_config(&test_config(&llm_url));
        engine
    };

    // Phase 1: Step 1 finishes -> detached_turn enters Waiting.
    let engine1 = open_engine();
    let mut request = turn_request("연속성 검증 5단계 진행해줘", test_config(&llm_url));
    request.message_id = Some(6601);
    let response = engine1.handle_turn(request).await;
    let job_id = response.job_id.expect("turn 1 soft-detached");
    timeout(Duration::from_secs(10), async {
        loop {
            if engine1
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
    .expect("phase 1 enters waiting");
    assert_eq!(
        engine1.pool().get_job(job_id).unwrap().unwrap().kind,
        HubBotJobKind::DetachedTurn
    );
    assert!(engine1.pool().get_job(job_id).unwrap().unwrap().finished_at.is_none());
    assert_eq!(engine1.pool().list_jobs(None, 20).unwrap().len(), 1);
    drop(engine1);

    // Phase 2: Simulated Process Restart #1 while `waiting`.
    let engine2 = open_engine();
    assert_eq!(
        engine2.resume_recovered_jobs().expect("no restart work for waiting"),
        0
    );
    let after_restart1 = engine2.pool().get_job(job_id).unwrap().unwrap();
    assert_eq!(after_restart1.status, HubBotJobStatus::Waiting);
    assert!(after_restart1.finished_at.is_none());
    assert_eq!(engine2.pool().list_jobs(None, 20).unwrap().len(), 1);
    assert_eq!(
        engine2
            .pool()
            .read_working_plan("direct:hubbot")
            .unwrap()
            .unwrap()
            .revision,
        1
    );

    // Phase 3: Bound bot report AFTER Restart #1 -> resumes SAME job_id (sets RESUME_FLAG_RESUMED_FROM_WAITING).
    engine2
        .handle_bot_report(BotReportInput {
            bot_id: "worker-a".to_owned(),
            bot_name: "Worker A".to_owned(),
            text: "2단계 초안 작성 완료했습니다.".to_owned(),
            report_message_id: Some(8801),
            attachments: Vec::new(),
            room_id: Some("direct:worker-a".to_owned()),
            origin_room_id: Some("direct:hubbot".to_owned()),
            origin_room_resolved: true,
            origin_outreach_id: None,
            config: Some(test_config(&llm_url)),
        })
        .await;
    timeout(Duration::from_secs(10), async {
        loop {
            let plan = engine2
                .pool()
                .read_working_plan("direct:hubbot")
                .unwrap()
                .unwrap();
            let job = engine2.pool().get_job(job_id).unwrap().unwrap();
            if plan.revision >= 2 && job.status == HubBotJobStatus::Waiting {
                break;
            }
            sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .expect("phase 3 bot report advances step 2 on same job");
    assert_eq!(engine2.pool().list_jobs(None, 20).unwrap().len(), 1);
    drop(engine2);

    // Phase 4: Simulated Process Restart #2 while resumed `detached_turn` is `running`.
    {
        let conn = rusqlite::Connection::open(&db_path).expect("open db");
        conn.execute(
            "UPDATE hubbot_jobs SET status = 'running', lease_owner = 'crashed-proc' WHERE id = ?",
            rusqlite::params![job_id],
        )
        .expect("simulate mid-run crash");
    }
    let engine3 = open_engine();
    let resumable = engine3.pool().resumable_jobs().expect("resumable");
    assert_eq!(
        resumable.iter().map(|j| j.id).collect::<Vec<_>>(),
        vec![job_id],
        "resumed detached_turn MUST be recovered on restart instead of silently failing"
    );
    assert_eq!(engine3.resume_recovered_jobs().expect("resume recovered"), 1);
    timeout(Duration::from_secs(10), async {
        loop {
            let plan = engine3
                .pool()
                .read_working_plan("direct:hubbot")
                .unwrap()
                .unwrap();
            let job = engine3.pool().get_job(job_id).unwrap().unwrap();
            if plan.revision >= 3 && job.status == HubBotJobStatus::Waiting {
                break;
            }
            sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .expect("phase 4 recovered detached_turn advances step 3 and returns to waiting");
    assert_eq!(engine3.pool().list_jobs(None, 20).unwrap().len(), 1);
    assert_eq!(
        engine3.pool().recovery_attempts(job_id).unwrap(),
        1,
        "recovery_attempts stays strictly monotonic for audit telemetry after restart recovery"
    );

    // Phase 5: Transient 503 failure on step 4 -> preserves Waiting on SAME job_id (not Failed!).
    let resumed_for_step4 = engine3
        .steer_or_resume_job(job_id, "4단계 진행해줘")
        .await
        .expect("resume for step 4");
    assert_eq!(resumed_for_step4.id, job_id);
    timeout(Duration::from_secs(10), async {
        loop {
            let job = engine3.pool().get_job(job_id).unwrap().unwrap();
            if job.status == HubBotJobStatus::Waiting && job.error.is_some() {
                break;
            }
            sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .expect("phase 5 transient error parks job in waiting");
    let after_transient = engine3.pool().get_job(job_id).unwrap().unwrap();
    assert_eq!(after_transient.status, HubBotJobStatus::Waiting);
    assert!(after_transient.finished_at.is_none());
    assert!(
        after_transient
            .progress_detail
            .as_deref()
            .is_some_and(|detail| detail.contains("일시적 오류")),
        "expected Korean transient waiting progress_detail: {:?}",
        after_transient.progress_detail
    );
    assert_eq!(engine3.pool().recovery_attempts(job_id).unwrap(), 2);
    assert_eq!(engine3.pool().list_jobs(None, 20).unwrap().len(), 1);

    // Phase 6: Retry follow-up resumes SAME job_id and completes steps 4..5 -> Completed!
    let retried = engine3
        .steer_or_resume_job(job_id, "다시 이어서 4~5단계 마무리해줘")
        .await
        .expect("retry after transient error");
    assert_eq!(retried.id, job_id);
    let finished = wait_for_terminal_job(&engine3, job_id).await;
    assert_eq!(finished.id, job_id);
    assert_eq!(finished.status, HubBotJobStatus::Completed);
    assert!(finished.finished_at.is_some());
    assert_eq!(
        engine3.pool().recovery_attempts(job_id).unwrap(),
        2,
        "final job row preserves full recovery_attempts telemetry (1 restart + 1 transient retry)"
    );
    assert_eq!(
        engine3.pool().list_jobs(None, 20).unwrap().len(),
        1,
        "entire lifecycle across 2 restarts + transient error must remain 1 job row"
    );
    let final_card = engine3.pool().job_cards(10).expect("cards").cards.remove(0);
    assert_eq!(final_card["id"], job_id);
    assert_eq!(final_card["status"], "completed");
    assert!(
        final_card["steps"]
            .as_array()
            .unwrap()
            .iter()
            .all(|step| step["status"] == "completed")
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn concurrent_bot_reports_for_same_goal_stay_on_single_job_card() {
    let model = CardModel::start(
        false,
        |_| openai_response_text("{\"off_request\": false}"),
        |call, body| match call {
            // Turn 1: creates 4-step plan with worker-a on step 2 and worker-b on step 3.
            0 => openai_response_tool(&[(
                "todo_write",
                json!({
                    "goal": "병렬 봇 보고 통합",
                    "phase": "active",
                    "steps": [
                        {"content": "1단계 착수", "status": "completed", "evidence": "착수 완료"},
                        {"content": "2단계 디자인 시안", "status": "in_progress", "owner_bot_id": "worker-a"},
                        {"content": "3단계 백엔드 점검", "status": "in_progress", "owner_bot_id": "worker-b"},
                        {"content": "4단계 최종 확인", "status": "pending"}
                    ],
                    "facts": []
                }),
            )]),
            1 => openai_response_tool(&[("list_tasks", json!({"status": "all", "limit": 1}))]),
            2 => openai_response_text("worker-a와 worker-b의 보고를 기다립니다."),
            // Turn 2 & Turn 3: whichever bot runs first gets revision 1, the second gets revision 2!
            _ => {
                if body.contains("stable_bot_id: worker-a")
                    && !body.contains("[todo_write]")
                    && body.contains("revision: 1")
                {
                    let (instance, _) = quoted_plan_version(body);
                    openai_response_tool(&[(
                        "todo_write",
                        json!({
                            "goal": "병렬 봇 보고 통합",
                            "phase": "active",
                            "expected_instance_id": instance,
                            "expected_revision": 1,
                            "steps": [
                                {"content": "1단계 착수", "status": "completed", "evidence": "착수 완료"},
                                {"content": "2단계 디자인 시안", "status": "completed", "owner_bot_id": "worker-a", "evidence": "시안 완료"},
                                {"content": "3단계 백엔드 점검", "status": "in_progress", "owner_bot_id": "worker-b"},
                                {"content": "4단계 최종 확인", "status": "pending"}
                            ],
                            "facts": ["worker-a 완료"]
                        }),
                    )])
                } else if body.contains("stable_bot_id: worker-b")
                    && !body.contains("[todo_write]")
                    && body.contains("revision: 1")
                {
                    let (instance, _) = quoted_plan_version(body);
                    openai_response_tool(&[(
                        "todo_write",
                        json!({
                            "goal": "병렬 봇 보고 통합",
                            "phase": "active",
                            "expected_instance_id": instance,
                            "expected_revision": 1,
                            "steps": [
                                {"content": "1단계 착수", "status": "completed", "evidence": "착수 완료"},
                                {"content": "2단계 디자인 시안", "status": "in_progress", "owner_bot_id": "worker-a"},
                                {"content": "3단계 백엔드 점검", "status": "completed", "owner_bot_id": "worker-b", "evidence": "점검 완료"},
                                {"content": "4단계 최종 확인", "status": "pending"}
                            ],
                            "facts": ["worker-b 완료"]
                        }),
                    )])
                } else if body.contains("stable_bot_id: worker-a")
                    && !body.contains("[todo_write]")
                    && body.contains("revision: 2")
                {
                    let (instance, _) = quoted_plan_version(body);
                    openai_response_tool(&[(
                        "todo_write",
                        json!({
                            "goal": "병렬 봇 보고 통합",
                            "phase": "active",
                            "expected_instance_id": instance,
                            "expected_revision": 2,
                            "steps": [
                                {"content": "1단계 착수", "status": "completed", "evidence": "착수 완료"},
                                {"content": "2단계 디자인 시안", "status": "completed", "owner_bot_id": "worker-a", "evidence": "시안 완료"},
                                {"content": "3단계 백엔드 점검", "status": "completed", "owner_bot_id": "worker-b", "evidence": "점검 완료"},
                                {"content": "4단계 최종 확인", "status": "pending"}
                            ],
                            "facts": ["worker-b 완료", "worker-a 완료"]
                        }),
                    )])
                } else if body.contains("stable_bot_id: worker-b")
                    && !body.contains("[todo_write]")
                    && body.contains("revision: 2")
                {
                    let (instance, _) = quoted_plan_version(body);
                    openai_response_tool(&[(
                        "todo_write",
                        json!({
                            "goal": "병렬 봇 보고 통합",
                            "phase": "active",
                            "expected_instance_id": instance,
                            "expected_revision": 2,
                            "steps": [
                                {"content": "1단계 착수", "status": "completed", "evidence": "착수 완료"},
                                {"content": "2단계 디자인 시안", "status": "completed", "owner_bot_id": "worker-a", "evidence": "시안 완료"},
                                {"content": "3단계 백엔드 점검", "status": "completed", "owner_bot_id": "worker-b", "evidence": "점검 완료"},
                                {"content": "4단계 최종 확인", "status": "pending"}
                            ],
                            "facts": ["worker-a 완료", "worker-b 완료"]
                        }),
                    )])
                } else {
                    openai_response_text("보고를 반영했고 4단계 확인을 기다립니다.")
                }
            }
        },
    )
    .await;

    let (mut engine, _broker, _dir) = job_card_engine(&model.server.base_url).await;
    engine.text_soft_detach_env = Some(100);
    engine.report_coalesce_ms = 10;

    let mut request = turn_request("병렬 봇 보고 통합 작업 시작해줘", test_config(&model.server.base_url));
    request.message_id = Some(6701);
    let response = engine.handle_turn(request).await;
    let job_id = response.job_id.expect("soft-detached");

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
    .expect("job enters waiting");

    // Fire BOTH worker-a and worker-b reports concurrently!
    let report_a = BotReportInput {
        bot_id: "worker-a".to_owned(),
        bot_name: "Worker A".to_owned(),
        text: "디자인 시안 완료했습니다.".to_owned(),
        report_message_id: Some(9101),
        attachments: Vec::new(),
        room_id: Some("direct:worker-a".to_owned()),
        origin_room_id: Some("direct:hubbot".to_owned()),
        origin_room_resolved: true,
        origin_outreach_id: None,
        config: Some(test_config(&model.server.base_url)),
    };
    let report_b = BotReportInput {
        bot_id: "worker-b".to_owned(),
        bot_name: "Worker B".to_owned(),
        text: "백엔드 점검 완료했습니다.".to_owned(),
        report_message_id: Some(9102),
        attachments: Vec::new(),
        room_id: Some("direct:worker-b".to_owned()),
        origin_room_id: Some("direct:hubbot".to_owned()),
        origin_room_resolved: true,
        origin_outreach_id: None,
        config: Some(test_config(&model.server.base_url)),
    };
    tokio::join!(
        engine.handle_bot_report(report_a),
        engine.handle_bot_report(report_b),
    );

    timeout(Duration::from_secs(15), async {
        loop {
            let plan = engine
                .pool()
                .read_working_plan("direct:hubbot")
                .unwrap()
                .unwrap();
            let job = engine.pool().get_job(job_id).unwrap().unwrap();
            if plan.revision >= 3 && job.status == HubBotJobStatus::Waiting {
                break;
            }
            sleep(Duration::from_millis(15)).await;
        }
    })
    .await
    .expect("both concurrent bot reports advance plan cleanly");

    assert_eq!(
        engine.pool().list_jobs(None, 20).unwrap().len(),
        1,
        "concurrent bot reports must never spawn duplicate job rows"
    );
    let plan = engine
        .pool()
        .read_working_plan("direct:hubbot")
        .unwrap()
        .unwrap();
    assert_eq!(plan.steps[1].status, "completed");
    assert_eq!(plan.steps[2].status, "completed");
    assert_eq!(plan.steps[3].status, "pending");
    let card = engine.pool().job_cards(10).expect("cards").cards.remove(0);
    assert_eq!(card["id"], job_id);
    assert_eq!(card["status"], "waiting");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn multi_step_goal_survives_transient_error_then_subsequent_process_restart() {
    let model_calls = Arc::new(AtomicUsize::new(0));
    let calls = Arc::clone(&model_calls);
    let llm = MockHttpServer::start(move |request| {
        if request.body.contains("부탁받은 방향으로 가는지") {
            return (200, openai_response_text("{\"off_request\": false}"));
        }
        std::thread::sleep(Duration::from_millis(60));
        let call = calls.fetch_add(1, Ordering::SeqCst);
        match call {
            // Turn 1: completes step 1 of 5, enters waiting.
            0 => (
                200,
                openai_response_tool(&[(
                    "todo_write",
                    json!({
                        "goal": "역순 장애 복구 5단계",
                        "phase": "active",
                        "steps": [
                            {"content": "1단계 초기화", "status": "completed", "evidence": "초기화 끝"},
                            {"content": "2단계 일시 오류 테스트", "status": "in_progress"},
                            {"content": "3단계 재시작 복구 테스트", "status": "pending"},
                            {"content": "4단계 검증", "status": "pending"},
                            {"content": "5단계 완료", "status": "pending"}
                        ],
                        "facts": []
                    }),
                )]),
            ),
            1 => (
                200,
                openai_response_tool(&[("list_tasks", json!({"status": "all", "limit": 1}))]),
            ),
            2 => (200, openai_response_text("1단계 완료, 2단계 대기 중입니다.")),
            // Turn 2 (step 2): hits transient 503 (2 calls due to single internal transient retry).
            3 | 4 => (
                503,
                json!({"error": {"message": "HTTP 503 Service Unavailable"}}),
            ),
            // Turn 3 (step 2 retry): succeeds cleanly on step 2 (revision 1 -> 2), returns to waiting.
            5 => {
                let (instance, _) = quoted_plan_version(&request.body);
                (
                    200,
                    openai_response_tool(&[(
                        "todo_write",
                        json!({
                            "goal": "역순 장애 복구 5단계",
                            "phase": "active",
                            "expected_instance_id": instance,
                            "expected_revision": 1,
                            "steps": [
                                {"content": "1단계 초기화", "status": "completed", "evidence": "초기화 끝"},
                                {"content": "2단계 일시 오류 테스트", "status": "completed", "evidence": "재시도 성공"},
                                {"content": "3단계 재시작 복구 테스트", "status": "in_progress"},
                                {"content": "4단계 검증", "status": "pending"},
                                {"content": "5단계 완료", "status": "pending"}
                            ],
                            "facts": []
                        }),
                    )]),
                )
            }
            6 => (200, openai_response_text("2단계 재시도 완료, 3단계 진행 대기 중.")),
            // Turn 4 (after process restart on step 3): completes steps 3..5 (revision 2 -> 3)!
            7 => {
                let (instance, _) = quoted_plan_version(&request.body);
                (
                    200,
                    openai_response_tool(&[(
                        "todo_write",
                        json!({
                            "goal": "역순 장애 복구 5단계",
                            "phase": "complete",
                            "expected_instance_id": instance,
                            "expected_revision": 2,
                            "steps": [
                                {"content": "1단계 초기화", "status": "completed", "evidence": "초기화 끝"},
                                {"content": "2단계 일시 오류 테스트", "status": "completed", "evidence": "재시도 성공"},
                                {"content": "3단계 재시작 복구 테스트", "status": "completed", "evidence": "재시작 후 복구"},
                                {"content": "4단계 검증", "status": "completed", "evidence": "통과"},
                                {"content": "5단계 완료", "status": "completed", "evidence": "마감"}
                            ],
                            "facts": []
                        }),
                    )]),
                )
            }
            _ => (200, openai_response_text("5단계 역순 장애 복구 완료!")),
        }
    })
    .await;

    let llm_url = llm.base_url.clone();
    let broker_llm_url = llm_url.clone();
    let broker = MockHttpServer::start(move |request| {
        if request.path == "/api/hubbot/internal/context" {
            (200, json!({"config": test_config(&broker_llm_url), "peers": []}))
        } else {
            (200, json!({"ok": true, "message_id": 915}))
        }
    })
    .await;

    let dir = TestTempDir::new();
    let db_path = dir.path.join("reverse_fault.db");
    let open_engine = || {
        let client =
            Arc::new(BrokerClient::new(broker.base_url.clone(), "hub-token").expect("broker"));
        let mut engine = HubBotEngine::open(client, &db_path, 2)
            .expect("open")
            .with_direction_check_after(0);
        engine.text_soft_detach_env = Some(100);
        engine.record_turn_config(&test_config(&llm_url));
        engine
    };

    // Step 1 -> waiting.
    let engine1 = open_engine();
    let mut request = turn_request("역순 장애 복구 5단계 진행해줘", test_config(&llm_url));
    request.message_id = Some(6801);
    let job_id = engine1.handle_turn(request).await.job_id.expect("detached");
    timeout(Duration::from_secs(10), async {
        loop {
            if engine1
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
    .expect("step 1 waiting");

    // Step 2 -> transient 503 -> waiting with recovery_attempts == 1.
    engine1
        .steer_or_resume_job(job_id, "2단계 진행해줘")
        .await
        .expect("resume step 2");
    timeout(Duration::from_secs(10), async {
        loop {
            let job = engine1.pool().get_job(job_id).unwrap().unwrap();
            if job.status == HubBotJobStatus::Waiting && job.error.is_some() {
                break;
            }
            sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .expect("step 2 transient waiting");
    assert_eq!(engine1.pool().recovery_attempts(job_id).unwrap(), 1);

    // Step 2 retry -> succeeds cleanly -> waiting with recovery_attempts still 1.
    engine1
        .steer_or_resume_job(job_id, "2단계 다시 시도해줘")
        .await
        .expect("retry step 2");
    timeout(Duration::from_secs(10), async {
        loop {
            let plan = engine1
                .pool()
                .read_working_plan("direct:hubbot")
                .unwrap()
                .unwrap();
            let job = engine1.pool().get_job(job_id).unwrap().unwrap();
            if plan.revision >= 2 && job.status == HubBotJobStatus::Waiting {
                break;
            }
            sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .expect("step 2 succeeded");
    assert_eq!(engine1.pool().recovery_attempts(job_id).unwrap(), 1);
    drop(engine1);

    // Step 3 -> simulated process restart mid-run (while recovery_attempts == 1!).
    {
        let conn = rusqlite::Connection::open(&db_path).expect("open db");
        conn.execute(
            "UPDATE hubbot_jobs SET status = 'running', lease_owner = 'crashed-proc' WHERE id = ?",
            rusqlite::params![job_id],
        )
        .expect("simulate step 3 mid-run crash");
    }
    let engine2 = open_engine();
    assert_eq!(
        engine2
            .pool()
            .resumable_jobs()
            .unwrap()
            .iter()
            .map(|j| j.id)
            .collect::<Vec<_>>(),
        vec![job_id],
        "P505-B1: earlier transient error must NOT starve a subsequent restart recovery"
    );
    assert_eq!(engine2.resume_recovered_jobs().expect("resume"), 1);

    let finished = wait_for_terminal_job(&engine2, job_id).await;
    assert_eq!(finished.id, job_id);
    assert_eq!(finished.status, HubBotJobStatus::Completed);
    assert!(finished.finished_at.is_some());
    assert_eq!(engine2.pool().recovery_attempts(job_id).unwrap(), 2);
    assert_eq!(engine2.pool().list_jobs(None, 20).unwrap().len(), 1);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn lease_expired_resumed_detached_turn_is_picked_up_by_resume_recovered_jobs_without_double_charge() {
    let model_calls = Arc::new(AtomicUsize::new(0));
    let calls = Arc::clone(&model_calls);
    let llm = MockHttpServer::start(move |request| {
        if request.body.contains("부탁받은 방향으로 가는지") {
            return (200, openai_response_text("{\"off_request\": false}"));
        }
        std::thread::sleep(Duration::from_millis(60));
        let call = calls.fetch_add(1, Ordering::SeqCst);
        match call {
            0 => (
                200,
                openai_response_tool(&[(
                    "todo_write",
                    json!({
                        "goal": "리스 만료 복구 검증",
                        "phase": "active",
                        "steps": [
                            {"content": "1단계 완료", "status": "completed", "evidence": "ok"},
                            {"content": "2단계 대기", "status": "pending"}
                        ],
                        "facts": []
                    }),
                )]),
            ),
            1 => (
                200,
                openai_response_tool(&[("list_tasks", json!({"status": "all", "limit": 1}))]),
            ),
            2 => (200, openai_response_text("1단계 완료, 2단계 대기 중")),
            3 => {
                let (instance, _) = quoted_plan_version(&request.body);
                (
                    200,
                    openai_response_tool(&[(
                        "todo_write",
                        json!({
                            "goal": "리스 만료 복구 검증",
                            "phase": "complete",
                            "expected_instance_id": instance,
                            "expected_revision": 1,
                            "steps": [
                                {"content": "1단계 완료", "status": "completed", "evidence": "ok"},
                                {"content": "2단계 대기", "status": "completed", "evidence": "리스 복구 완료"}
                            ],
                            "facts": []
                        }),
                    )]),
                )
            }
            _ => (200, openai_response_text("리스 만료 후 정상 복구 완료!")),
        }
    })
    .await;

    let llm_url = llm.base_url.clone();
    let broker_llm_url = llm_url.clone();
    let broker = MockHttpServer::start(move |request| {
        if request.path == "/api/hubbot/internal/context" {
            (200, json!({"config": test_config(&broker_llm_url), "peers": []}))
        } else {
            (200, json!({"ok": true, "message_id": 916}))
        }
    })
    .await;

    let dir = TestTempDir::new();
    let db_path = dir.path.join("lease_recovery.db");
    let client =
        Arc::new(BrokerClient::new(broker.base_url.clone(), "hub-token").expect("broker"));
    let mut engine = HubBotEngine::open(client, &db_path, 2)
        .expect("open")
        .with_direction_check_after(0);
    engine.text_soft_detach_env = Some(100);
    engine.record_turn_config(&test_config(&llm_url));

    let mut request = turn_request("리스 만료 복구 검증해줘", test_config(&llm_url));
    request.message_id = Some(6901);
    let job_id = engine.handle_turn(request).await.job_id.expect("detached");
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
    .expect("waiting");

    // Simulate a resumed detached_turn whose lease expired in SQLite.
    {
        let conn = engine.pool().lock_db();
        conn.execute(
            "UPDATE hubbot_jobs
             SET status = 'running', lease_owner = 'dead-worker',
                 lease_expires_at_ms = 1000, heartbeat_at_ms = 900,
                 resume_flags = resume_flags | 8
             WHERE id = ?",
            rusqlite::params![job_id],
        )
        .expect("simulate expired lease");
        let outcome = crate::jobs::recover_expired_running_jobs(
            &conn,
            2_000,
            crate::jobs::DEFAULT_MAX_RECOVERY_ATTEMPTS,
        )
        .expect("recover expired");
        assert_eq!(outcome.requeued_job_ids, vec![job_id]);
    }

    // P505-B2: resumable_jobs() returns the lease-recovered job AND resume_recovered_jobs() completes it with recovery_attempts == 1!
    assert_eq!(
        engine
            .pool()
            .resumable_jobs()
            .unwrap()
            .iter()
            .map(|j| j.id)
            .collect::<Vec<_>>(),
        vec![job_id]
    );
    assert_eq!(engine.resume_recovered_jobs().expect("resume recovered"), 1);

    let finished = wait_for_terminal_job(&engine, job_id).await;
    assert_eq!(finished.id, job_id);
    assert_eq!(finished.status, HubBotJobStatus::Completed);
    assert_eq!(
        engine.pool().recovery_attempts(job_id).unwrap(),
        1,
        "lease recovery + dispatch must charge recovery_attempts exactly once"
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn late_and_duplicate_bot_reports_after_completion_never_resurrect_or_duplicate_card() {
    let model = CardModel::start(
        false,
        |_| openai_response_text("{\"off_request\": false}"),
        |call, body| match call {
            0 => openai_response_tool(&[(
                "todo_write",
                json!({
                    "goal": "완료 후 지연 보고 방어",
                    "phase": "active",
                    "steps": [
                        {"content": "1단계 완료", "status": "completed", "evidence": "ok"},
                        {"content": "2단계 봇 보고", "status": "in_progress", "owner_bot_id": "worker-a"}
                    ],
                    "facts": []
                }),
            )]),
            1 => openai_response_tool(&[("list_tasks", json!({"status": "all", "limit": 1}))]),
            2 => openai_response_text("worker-a 보고 대기 중"),
            3 => {
                let (instance, _) = quoted_plan_version(body);
                openai_response_tool(&[(
                    "todo_write",
                    json!({
                        "goal": "완료 후 지연 보고 방어",
                        "phase": "active",
                        "expected_instance_id": instance,
                        "expected_revision": 1,
                        "steps": [
                            {"content": "1단계 완료", "status": "completed", "evidence": "ok"},
                            {"content": "2단계 봇 보고", "status": "completed", "owner_bot_id": "worker-a", "evidence": "수신"}
                        ],
                        "facts": ["worker-a 완료"]
                    }),
                )])
            }
            _ => openai_response_text("최종 완료되었습니다."),
        },
    )
    .await;

    let (mut engine, _broker, _dir) = job_card_engine(&model.server.base_url).await;
    engine.text_soft_detach_env = Some(100);
    engine.report_coalesce_ms = 10;

    let mut request = turn_request("완료 후 지연 보고 방어 테스트", test_config(&model.server.base_url));
    request.message_id = Some(7001);
    let job_id = engine.handle_turn(request).await.job_id.expect("detached");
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
    .expect("waiting");

    // Primary report completes the goal.
    engine
        .handle_bot_report(BotReportInput {
            bot_id: "worker-a".to_owned(),
            bot_name: "Worker A".to_owned(),
            text: "2단계 완료했습니다.".to_owned(),
            report_message_id: Some(9201),
            attachments: Vec::new(),
            room_id: Some("direct:worker-a".to_owned()),
            origin_room_id: Some("direct:hubbot".to_owned()),
            origin_room_resolved: true,
            origin_outreach_id: None,
            config: Some(test_config(&model.server.base_url)),
        })
        .await;
    let completed = wait_for_terminal_job(&engine, job_id).await;
    assert_eq!(completed.status, HubBotJobStatus::Completed);
    let completed_at = completed.finished_at;
    assert!(completed_at.is_some());

    // Duplicate replay (same report_message_id) + late out-of-order report arrive AFTER completion.
    engine
        .handle_bot_report(BotReportInput {
            bot_id: "worker-a".to_owned(),
            bot_name: "Worker A".to_owned(),
            text: "2단계 완료했습니다. (중복 재전송)".to_owned(),
            report_message_id: Some(9201),
            attachments: Vec::new(),
            room_id: Some("direct:worker-a".to_owned()),
            origin_room_id: Some("direct:hubbot".to_owned()),
            origin_room_resolved: true,
            origin_outreach_id: None,
            config: Some(test_config(&model.server.base_url)),
        })
        .await;
    engine
        .handle_bot_report(BotReportInput {
            bot_id: "worker-a".to_owned(),
            bot_name: "Worker A".to_owned(),
            text: "늦게 도착한 추가 메모입니다.".to_owned(),
            report_message_id: Some(9202),
            attachments: Vec::new(),
            room_id: Some("direct:worker-a".to_owned()),
            origin_room_id: Some("direct:hubbot".to_owned()),
            origin_room_resolved: true,
            origin_outreach_id: None,
            config: Some(test_config(&model.server.base_url)),
        })
        .await;
    sleep(Duration::from_millis(350)).await;

    // Original goal job MUST remain Completed with unchanged finished_at and exactly 1 user job card!
    let after = engine.pool().get_job(job_id).unwrap().unwrap();
    assert_eq!(after.status, HubBotJobStatus::Completed);
    assert_eq!(after.finished_at, completed_at);
    let cards = engine.pool().job_cards(10).expect("cards");
    assert_eq!(
        cards.cards.len(),
        1,
        "late/duplicate reports after completion must NEVER create duplicate goal cards"
    );
    assert_eq!(cards.cards[0]["id"], job_id);
    assert_eq!(cards.cards[0]["status"], "completed");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mid_flight_cancel_during_waiting_blocks_late_bot_report_resurrection() {
    let model = CardModel::start(
        false,
        |_| openai_response_text("{\"off_request\": false}"),
        |call, _| match call {
            0 => openai_response_tool(&[(
                "todo_write",
                json!({
                    "goal": "취소 후 지연 보고 방어",
                    "phase": "active",
                    "steps": [
                        {"content": "1단계 완료", "status": "completed", "evidence": "ok"},
                        {"content": "2단계 봇 보고", "status": "in_progress", "owner_bot_id": "worker-a"}
                    ],
                    "facts": []
                }),
            )]),
            1 => openai_response_tool(&[("list_tasks", json!({"status": "all", "limit": 1}))]),
            _ => openai_response_text("확인했습니다."),
        },
    )
    .await;

    let (mut engine, _broker, _dir) = job_card_engine(&model.server.base_url).await;
    engine.text_soft_detach_env = Some(100);
    engine.report_coalesce_ms = 10;

    let mut request = turn_request("취소 후 지연 보고 방어 테스트", test_config(&model.server.base_url));
    request.message_id = Some(7101);
    let job_id = engine.handle_turn(request).await.job_id.expect("detached");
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
    .expect("waiting");

    // Operator cancels the waiting job mid-flight.
    let cancelled = engine
        .pool()
        .cancel_job(job_id, Some("대표님 취소"))
        .expect("cancel");
    assert_eq!(cancelled.status, HubBotJobStatus::Cancelled);
    assert!(cancelled.finished_at.is_some());
    assert!(
        engine
            .pool()
            .read_working_plan("direct:hubbot")
            .unwrap()
            .is_none(),
        "cancelling a multi-step job must clear its live working plan so late reports cannot bind to it"
    );

    // Late bot report arrives AFTER cancel.
    engine
        .handle_bot_report(BotReportInput {
            bot_id: "worker-a".to_owned(),
            bot_name: "Worker A".to_owned(),
            text: "취소된 줄 모르고 보낸 늦은 보고입니다.".to_owned(),
            report_message_id: Some(9301),
            attachments: Vec::new(),
            room_id: Some("direct:worker-a".to_owned()),
            origin_room_id: Some("direct:hubbot".to_owned()),
            origin_room_resolved: true,
            origin_outreach_id: None,
            config: Some(test_config(&model.server.base_url)),
        })
        .await;
    sleep(Duration::from_millis(350)).await;

    let after = engine.pool().get_job(job_id).unwrap().unwrap();
    assert_eq!(
        after.status,
        HubBotJobStatus::Cancelled,
        "late bot report must NEVER resurrect a cancelled job"
    );
    assert_eq!(after.finished_at, cancelled.finished_at);
    let cards = engine.pool().job_cards(10).expect("cards");
    assert_eq!(
        cards.cards.len(),
        1,
        "late bot report after cancel must NEVER spawn a duplicate goal card"
    );
    assert_eq!(cards.cards[0]["id"], job_id);
    assert_eq!(cards.cards[0]["status"], "cancelled");
}
