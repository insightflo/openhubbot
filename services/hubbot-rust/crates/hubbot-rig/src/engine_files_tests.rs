// Files a bot made reach the person who asked, in the room they asked in.
// Included inside `engine::tests`, after `engine_request_thread_tests.rs`.

fn report_with_files(origin_room_id: Option<&str>) -> BotReportInput {
    BotReportInput {
        text: "음성 샘플 6개를 첨부했습니다.".to_owned(),
        attachments: vec![ReportFile {
            name: "sample_1.mp3".to_owned(),
            mime: "audio/mpeg".to_owned(),
            size: 104_950,
        }],
        ..bot_report(origin_room_id, Some(42))
    }
}

fn paths_and_bodies(broker: &MockHttpServer, path: &str) -> Vec<(usize, Value)> {
    broker
        .requests()
        .iter()
        .enumerate()
        .filter(|(_, req)| req.method == "POST" && req.path == path)
        .map(|(index, req)| (index, serde_json::from_str(&req.body).expect("body")))
        .collect()
}

async fn wait_for_posts(broker: &MockHttpServer) {
    timeout(Duration::from_secs(3), async {
        while posted_to_people(broker).is_empty() {
            sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .expect("the answer is posted");
}

#[tokio::test]
async fn the_files_a_bot_sends_back_arrive_with_the_answer() {
    let llm =
        MockHttpServer::start(|_| (200, openai_response_text("부탁하신 음성 샘플입니다."))).await;
    let (_engine, broker, _dir) =
        digest_report(report_with_files(Some(HUBBOT_ROOM_ID)), &llm).await;
    wait_for_posts(&broker).await;

    let shared = paths_and_bodies(&broker, "/api/hubbot/internal/share-files");
    assert_eq!(shared.len(), 1, "{shared:?}");
    assert_eq!(
        shared[0].1,
        json!({"message_ids": [700], "room_id": HUBBOT_ROOM_ID, "report": true})
    );
    let posts = paths_and_bodies(&broker, "/api/hubbot/internal/post");
    assert!(shared[0].0 < posts[0].0, "the files come before the words");
    let prompt = llm.requests()[0].body.clone();
    assert!(prompt.contains("sample_1.mp3"), "{prompt}");
    assert!(prompt.contains("[파일 전달]"), "{prompt}");
}

#[tokio::test]
async fn files_the_person_waits_for_do_not_queue_behind_the_conversation() {
    let llm =
        MockHttpServer::start(|_| (200, openai_response_text("부탁하신 음성 샘플입니다."))).await;
    let broker = request_thread_broker(llm.url("/v1")).await;
    let dir = TestTempDir::new();
    let client = Arc::new(BrokerClient::new(broker.base_url.clone(), "hub-token").expect("broker"));
    let engine = HubBotEngine::open(client, dir.path.join("jobs.db"), 2)
        .expect("engine")
        .with_report_coalesce_ms(0);
    engine.record_turn_config(&test_config(&llm.url("/v1")));
    engine
        .last_human_direct_activity_ms
        .store(now_ms() as i64, Ordering::SeqCst);
    let report = report_with_files(Some(HUBBOT_ROOM_ID));
    assert!(engine.handle_bot_report(report).await.digested);
    wait_for_posts(&broker).await;
    assert_eq!(
        paths_and_bodies(&broker, "/api/hubbot/internal/share-files").len(),
        1
    );
}

#[tokio::test]
async fn files_nobody_asked_for_stay_in_the_bots_room() {
    let llm = MockHttpServer::start(|_| (200, openai_response_text("[장애] 저장소\n멈췄습니다."))).await;
    let (_engine, broker, _dir) = digest_report(report_with_files(None), &llm).await;
    wait_for_posts(&broker).await;
    assert!(paths_and_bodies(&broker, "/api/hubbot/internal/share-files").is_empty());
    assert!(!llm.requests()[0].body.contains("[파일 전달]"));
}

#[tokio::test]
async fn a_person_asking_for_a_file_gets_it_in_that_room() {
    let calls = AtomicUsize::new(0);
    let llm = MockHttpServer::start(move |_| match calls.fetch_add(1, Ordering::SeqCst) {
        0 => (
            200,
            openai_response_tool(&[(
                "share_files",
                json!({"message_ids": ["#15432", 15434], "caption": "음성 비교 샘플"}),
            )]),
        ),
        _ => (200, openai_response_text("여기 있습니다.")),
    })
    .await;
    let broker = request_thread_broker(llm.url("/v1")).await;
    let (engine, _dir) = test_engine(broker.base_url.clone()).await;
    let response = engine
        .handle_turn(turn_request("그 음성 파일 여기에 가져다줘", test_config(&llm.url("/v1"))))
        .await;
    assert!(response.ok && !response.staged, "no card for this: {response:?}");
    let shared = paths_and_bodies(&broker, "/api/hubbot/internal/share-files");
    assert_eq!(shared.len(), 1);
    let body = &shared[0].1;
    assert_eq!(body["message_ids"], json!([15432, 15434]));
    assert_eq!(body["room_id"], json!(HUBBOT_ROOM_ID));
    assert_eq!(body["caption"], json!("음성 비교 샘플"));
    assert_eq!(body["report"], Value::Null);
    let sender = turn_request("x", test_config("")).sender_id;
    assert_eq!(body["requester_id"], json!(sender), "the broker decides on who asked");
}

#[tokio::test]
async fn a_refusal_reaches_the_model_in_words_it_can_pass_on() {
    let broker = MockHttpServer::start(|_| {
        (
            410,
            json!({"ok": false, "error": "expired", "message": "보관 기간이 지나 지워진 파일입니다: a.mp3.", "room_id": "direct:Hunter"}),
        )
    })
    .await;
    let client = BrokerClient::new(broker.base_url.clone(), "hub-token").expect("broker");
    let context = BrokerContext::default();
    for action in [
        HubBotAction::ShareFiles {
            message_ids: vec![7],
            file_names: Vec::new(),
            caption: None,
        },
        HubBotAction::SendMessageToBot {
            bot_id: "Hunter".to_owned(),
            text: "첨부한 표를 정리해 주세요.".to_owned(),
            file_message_id: Some(7),
        },
    ] {
        let result =
            crate::tools::execute_broker_action(&action, &client, &context, "human").await;
        assert!(!result.ok);
        assert!(result.message.contains("지워진 파일"), "{}", result.message);
        assert_eq!(result.data["original_room_id"], json!("direct:Hunter"));
        assert_eq!(result.data["error"], Value::Null, "a refusal is no fault to report");
    }
    let sent = paths_and_bodies(&broker, "/api/messages");
    assert_eq!(sent[0].1["file_message_id"], json!(7));
    assert_eq!(sent[0].1["file_requester_id"], json!("human"));
}
