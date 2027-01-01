    // Tool-free background watchdog triage coverage. This file is included
    // inside `engine::tests`, so it can inspect private engine helpers and the
    // exact provider wire request without going through interactive turns.

    fn watchdog_triage_request(llm_url: &str) -> WatchdogTriageRequest {
        WatchdogTriageRequest {
            prompt: "[백그라운드 허브 모니터링 신호]\n봇 alpha가 20분째 응답하지 않습니다.".to_owned(),
            history: vec![json!({
                "role": "user",
                "content": "이전에 alpha 복구를 이미 요청했습니다.",
                "room_id": HUBBOT_ROOM_ID,
            })],
            config: Some(test_config(llm_url)),
            ..WatchdogTriageRequest::default()
        }
    }

    async fn evaluate_watchdog_with_wire_response(
        status: u16,
        wire_response: Value,
    ) -> (WatchdogTriageResponse, Vec<crate::test_support::RecordedRequest>) {
        let llm = MockHttpServer::start(move |_| (status, wire_response.clone())).await;
        let (engine, _dir) = test_engine("http://127.0.0.1:9".to_owned()).await;
        let response = engine
            .evaluate_watchdog_triage(watchdog_triage_request(&llm.base_url))
            .await;
        (response, llm.requests())
    }

    #[tokio::test]
    async fn watchdog_triage_silent_markers_and_empty_replies_stay_quiet() {
        for reply in ["[SILENT]", "[무응답]", "  \n\t  "] {
            let (response, requests) =
                evaluate_watchdog_with_wire_response(200, openai_response_text(reply)).await;
            assert_eq!(requests.len(), 1, "silent case must use exactly one LLM call");
            assert!(response.ok, "silent case failed: {response:?}");
            assert!(response.silent, "silent case was not silent: {response:?}");
            assert_eq!(response.text, "");
            assert_eq!(response.error, None);
            assert_ne!(response.text, FOREGROUND_SILENT_REPLY_FALLBACK);
        }
    }

    #[tokio::test]
    async fn watchdog_triage_real_alert_prose_is_returned_without_fallback_rewrite() {
        let alert = "alpha 봇이 새로운 배포 승인 직전에 멈췄습니다. 지금 확인이 필요합니다.";
        let (response, _) =
            evaluate_watchdog_with_wire_response(200, openai_response_text(alert)).await;
        assert!(response.ok);
        assert!(!response.silent);
        assert_eq!(response.text, alert);
        assert_eq!(response.error, None);
        assert_ne!(response.text, FOREGROUND_SILENT_REPLY_FALLBACK);
    }

    #[tokio::test]
    async fn watchdog_triage_wire_request_contains_no_tools_and_uses_recent_context() {
        let (response, requests) = evaluate_watchdog_with_wire_response(
            200,
            openai_response_text("alpha 봇을 다시 확인해야 합니다."),
        )
        .await;
        assert!(response.ok);
        assert_eq!(requests.len(), 1);
        let wire: Value = serde_json::from_str(&requests[0].body).expect("wire json");
        assert!(
            wire.get("tools")
                .is_none_or(|tools| tools.as_array().is_some_and(Vec::is_empty)),
            "watchdog triage must not advertise tools: {wire}"
        );
        let messages = wire["messages"].as_array().expect("wire messages");
        assert_eq!(messages.first().and_then(|m| m["role"].as_str()), Some("system"));
        assert!(
            wire["messages"]
                .to_string()
                .contains("이전에 alpha 복구를 이미 요청했습니다."),
            "recent watchdog history missing from wire request: {wire}"
        );
        assert_eq!(
            messages.last().and_then(|m| m["role"].as_str()),
            Some("user")
        );
    }

    #[tokio::test]
    async fn watchdog_triage_llm_failure_is_fail_quiet() {
        let (response, requests) = evaluate_watchdog_with_wire_response(
            500,
            json!({"error": {"message": "upstream exploded"}}),
        )
        .await;
        assert_eq!(requests.len(), 1);
        assert!(!response.ok);
        assert!(response.silent);
        assert_eq!(response.text, "");
        assert!(
            response.error.as_deref().is_some_and(|error| !error.is_empty()),
            "missing fail-quiet error detail: {response:?}"
        );
    }

    #[tokio::test]
    async fn watchdog_triage_accepts_trigger_text_and_recent_messages_aliases() {
        let llm = MockHttpServer::start(move |_| {
            (200, openai_response_text("alpha 봇을 확인해 주세요."))
        })
        .await;
        let (engine, _dir) = test_engine("http://127.0.0.1:9".to_owned()).await;
        let mut request = watchdog_triage_request(&llm.base_url);
        request.trigger_text = request.prompt.clone();
        request.prompt.clear();
        request.recent_messages = request.history.clone();
        request.history.clear();

        let response = engine.evaluate_watchdog_triage(request).await;
        assert!(response.ok);
        assert!(!response.silent);
        assert_eq!(response.text, "alpha 봇을 확인해 주세요.");
        let wire: Value = serde_json::from_str(&llm.requests()[0].body).expect("wire json");
        assert!(
            wire["messages"].to_string().contains("이전에 alpha 복구를 이미 요청했습니다."),
            "recent_messages alias was not included: {wire}"
        );
    }

    // The task status check shares the background LLM path above.
    #[tokio::test]
    async fn task_status_check_is_tool_free_and_returns_the_judgement() {
        let reply = json!({"results": [{
            "task_id": 41, "verdict": "unclear", "reason": "마지막 보고에 결과가 없음",
            "ask": {"bot_id": "bot-qa", "question": "측정이 끝났나요?"},
        }]});
        let llm = MockHttpServer::start(move |_| (200, openai_response_text(&reply.to_string()))).await;
        let (engine, _dir) = test_engine("http://127.0.0.1:9".to_owned()).await;
        let response = engine
            .check_task_status(TaskStatusCheckRequest {
                tasks: vec![json!({
                    "task_id": 41, "title": "성능 측정",
                    "partners": [{"bot_id": "bot-qa", "does": "성능 시험"}],
                })],
                config: Some(test_config(&llm.base_url)),
            })
            .await;
        assert!(response.ok, "{response:?}");
        assert_eq!(response.results[0].verdict, "unclear");
        assert_eq!(response.results[0].ask.as_ref().map(|ask| ask.bot_id.as_str()), Some("bot-qa"));
        let wire: Value = serde_json::from_str(&llm.requests()[0].body).expect("wire json");
        assert!(wire.get("tools").is_none_or(|tools| tools.as_array().is_some_and(Vec::is_empty)));
        assert!(wire["messages"].to_string().contains("성능 시험"));
    }

    #[tokio::test]
    async fn task_status_check_failures_are_no_answer() {
        for (status, wire) in [
            (500, json!({"error": {"message": "upstream exploded"}})),
            (200, openai_response_text("[SILENT]")),
        ] {
            let llm = MockHttpServer::start(move |_| (status, wire.clone())).await;
            let (engine, _dir) = test_engine("http://127.0.0.1:9".to_owned()).await;
            let response = engine
                .check_task_status(TaskStatusCheckRequest {
                    tasks: vec![json!({"task_id": 1})],
                    config: Some(test_config(&llm.base_url)),
                })
                .await;
            assert!(!response.ok);
            assert!(response.results.is_empty());
            assert!(response.error.is_some());
        }
    }

    // So does the look for what waits on a person.
    #[tokio::test]
    async fn person_questions_are_tool_free_and_an_empty_list_is_an_answer() {
        let ask = json!({"items": [{"verdict": "ask", "title": "부스", "question": "신청할까요?"}]});
        for (reply, expected) in [(ask, 1), (json!({"items": []}), 0)] {
            let llm = MockHttpServer::start(move |_| (200, openai_response_text(&reply.to_string()))).await;
            let (engine, _dir) = test_engine("http://127.0.0.1:9".to_owned()).await;
            let response = engine
                .read_person_questions(PersonQuestionsRequest {
                    look: json!({"mode": "new", "mark": {"ref": "mark", "text": "부스 신청 여부 결정 대기"}}),
                    config: Some(test_config(&llm.base_url)),
                })
                .await;
            assert!(response.ok, "{response:?}");
            assert_eq!(response.items.len(), expected);
            let wire: Value = serde_json::from_str(&llm.requests()[0].body).expect("wire json");
            assert!(wire.get("tools").is_none_or(|tools| tools.as_array().is_some_and(Vec::is_empty)));
            assert!(wire["messages"].to_string().contains("부스 신청 여부"));
        }
    }

    // So does the look for reported checks and deadlines.
    #[tokio::test]
    async fn schedule_followups_are_tool_free_and_an_empty_list_is_an_answer() {
        let missing = json!({"items": [{
            "action": "add", "kind": "check", "ref": "report-5", "quote": "내일 10:00 점검",
            "at": "2031-01-02 10:00", "title": "측정 점검", "why": "결과 확인", "task_id": null, "slot_id": null,
        }]});
        for (reply, expected) in [(missing, 1), (json!({"items": []}), 0)] {
            let llm = MockHttpServer::start(move |_| (200, openai_response_text(&reply.to_string()))).await;
            let (engine, _dir) = test_engine("http://127.0.0.1:9".to_owned()).await;
            let response = engine
                .find_schedule_followups(ScheduleFollowupsRequest {
                    bot: json!({"bot": "측정봇", "reports": [{"ref": "report-5", "text": "내일 10:00 점검"}]}),
                    config: Some(test_config(&llm.base_url)),
                })
                .await;
            assert!(response.ok, "{response:?}");
            assert_eq!(response.items.len(), expected);
            let wire: Value = serde_json::from_str(&llm.requests()[0].body).expect("wire json");
            assert!(wire.get("tools").is_none_or(|tools| tools.as_array().is_some_and(Vec::is_empty)));
            assert!(wire["messages"].to_string().contains("내일 10:00 점검"));
        }
        let llm = MockHttpServer::start(move |_| (200, openai_response_text("[SILENT]"))).await;
        let (engine, _dir) = test_engine("http://127.0.0.1:9".to_owned()).await;
        let response = engine
            .find_schedule_followups(ScheduleFollowupsRequest {
                bot: json!({"bot": "측정봇"}),
                config: Some(test_config(&llm.base_url)),
            })
            .await;
        assert!(!response.ok && response.error.is_some());
    }

    // And the review of the organization.
    #[tokio::test]
    async fn org_review_is_tool_free_and_no_list_is_no_answer() {
        let answer = json!({"cases": [{"key": "task:4", "verdict": "fine", "summary": "잘 되고 있음"}]});
        for (reply, expected) in [(answer.to_string(), Some(1)), ("[SILENT]".to_owned(), None)] {
            let llm = MockHttpServer::start(move |_| (200, openai_response_text(&reply))).await;
            let (engine, _dir) = test_engine("http://127.0.0.1:9".to_owned()).await;
            let response = engine
                .review_organization(OrgReviewRequest {
                    look: json!({"cases": [{"key": "task:4", "seen": ["다음 단계가 없음"]}]}),
                    config: Some(test_config(&llm.base_url)),
                })
                .await;
            assert_eq!(response.ok, expected.is_some(), "{response:?}");
            assert_eq!(response.cases.len(), expected.unwrap_or(0));
            let wire: Value = serde_json::from_str(&llm.requests()[0].body).expect("wire json");
            assert!(wire.get("tools").is_none_or(|tools| tools.as_array().is_some_and(Vec::is_empty)));
            assert!(wire["messages"].to_string().contains("다음 단계가 없음"));
        }
    }

    // A case is read with tools that only read; picking has none at all.
    #[tokio::test]
    async fn a_case_offers_its_tools_and_a_failure_is_no_answer() {
        for (step, tools) in [(OrgCaseStep::Pick, 0), (OrgCaseStep::Read, 5), (OrgCaseStep::Conclude, 1), (OrgCaseStep::CompanyMeasure, 0), (OrgCaseStep::CompanyFinished, 0), (OrgCaseStep::CompanyPlanRead, 5), (OrgCaseStep::CompanyJudge, 1)] {
            let llm = MockHttpServer::start(|_| (200, openai_response_text("{\"open\":[]}"))).await;
            let (engine, _dir) = test_engine("http://127.0.0.1:9".to_owned()).await;
            let request = OrgCaseRequest { step, messages: vec![LlmMessage::user("사건 task:4")], config: Some(test_config(&llm.base_url)) };
            let response = engine.read_case(request).await;
            assert!(response.ok, "{response:?}");
            let wire: Value = serde_json::from_str(&llm.requests()[0].body).expect("wire json");
            assert_eq!(wire.get("tools").and_then(Value::as_array).map_or(0, Vec::len), tools);
            assert!(wire["messages"].to_string().contains("사건 task:4"));
        }
        let llm = MockHttpServer::start(|_| (400, json!({"error": {"message": "bad request"}}))).await;
        let (engine, _dir) = test_engine("http://127.0.0.1:9".to_owned()).await;
        let request = OrgCaseRequest { step: OrgCaseStep::Read, messages: vec![LlmMessage::user("사건")], config: Some(test_config(&llm.base_url)) };
        let response = engine.read_case(request).await;
        assert!(!response.ok && response.error.is_some());
    }

    // A correction that sets a bot to work goes through the same two readings
    // as HubBot's own unattended acts.
    #[tokio::test]
    async fn an_order_is_clear_only_when_nobody_has_to_decide() {
        let plain = "주간 수치를 정리해 표로 남겨 주세요.";
        let no_need = json!({"needs_person": false, "asked_for": false}).to_string();
        for (text, reply, alone, expected, calls) in [
            (plain, no_need.clone(), true, Some(true), 1),
            (plain, no_need.clone(), false, Some(false), 0),
            (plain, json!({"needs_person": true, "asked_for": false}).to_string(), true, Some(false), 1),
            (plain, "모르겠습니다".to_owned(), true, Some(false), 1),
            ("운영 서버에 배포해 주세요.", no_need, true, Some(false), 0),
        ] {
            let llm = MockHttpServer::start(move |_| (200, openai_response_text(&reply))).await;
            let (engine, _dir) = test_engine("http://127.0.0.1:9".to_owned()).await;
            let mut config = test_config(&llm.base_url);
            config.confirm_before_action = true;
            config.action_autonomy = if alone { "operator" } else { "ask_each" }.to_owned();
            let request = OrderCheckRequest { what: "담당 바꾸기".to_owned(), text: text.to_owned(), asks_first: false, config: Some(config) };
            assert_eq!(engine.order_is_clear(request).await, expected, "{text}");
            assert_eq!(llm.requests().len(), calls, "{text}");
        }
        // A model that fails has not said no.
        let llm = MockHttpServer::start(move |_| (400, json!({"error": {"message": "bad request"}}))).await;
        let (engine, _dir) = test_engine("http://127.0.0.1:9".to_owned()).await;
        let mut config = test_config(&llm.base_url);
        config.confirm_before_action = true;
        config.action_autonomy = "operator".to_owned();
        let request = OrderCheckRequest { what: "담당 바꾸기".to_owned(), text: plain.to_owned(), asks_first: false, config: Some(config) };
        assert_eq!(engine.order_is_clear(request).await, None);
    }

    #[tokio::test(flavor = "multi_thread")]
    #[ignore = "needs a real model"]
    async fn probe_finished_work() {
        let input: Value = serde_json::from_str(&std::fs::read_to_string(std::env::var("PROBE_IN").unwrap()).unwrap()).unwrap();
        let config: HubBotConfig = serde_json::from_value(input["config"].clone()).unwrap();
        let (engine, _dir) = test_engine("http://127.0.0.1:9".to_owned()).await;
        let mut out = Vec::new();
        for case in input["cases"].as_array().unwrap() {
            let started = std::time::Instant::now();
            let request = OrgCaseRequest { step: OrgCaseStep::CompanyFinished, messages: vec![LlmMessage::user(case["ask"].as_str().unwrap())], config: Some(config.clone()) };
            let response = engine.read_case(request).await;
            out.push(json!({"case": case["id"], "ok": response.ok, "text": response.text, "ms": u64::try_from(started.elapsed().as_millis()).unwrap()}));
        }
        std::fs::write(std::env::var("PROBE_OUT").unwrap(), serde_json::to_string(&out).unwrap()).unwrap();
    }

    // Work whose bot asks the person itself is read with its own question. What
    // is always the person's stops at the words, before any model.
    #[tokio::test]
    async fn work_that_asks_first_has_its_own_question() {
        let draft = "글 두 편의 초안을 쓰고 각각 승인 카드를 올리세요. 승인된 초안만 발행하세요.";
        let clear = json!({"needs_person": false, "asked_for": false, "why": ""}).to_string();
        for (text, asks_first, reply, expected, calls) in [
            (draft, true, clear.clone(), Some(true), 1),
            (draft, true, json!({"needs_person": true, "asked_for": false, "why": "발행하세요"}).to_string(), Some(false), 1),
            (draft, false, clear.clone(), Some(false), 0),
            ("주간 수치를 정리해 주세요.", false, clear.clone(), Some(true), 1),
            ("초안을 쓰고 바로 발행하세요. 수정은 승인을 받으세요.", true, clear.clone(), Some(false), 0),
            ("승인을 받고 볼트에서 값을 꺼내 넣으세요.", true, clear.clone(), Some(false), 0),
            ("운영 서버에 배포해 주세요.", true, clear, Some(false), 0),
        ] {
            let llm = MockHttpServer::start(move |_| (200, openai_response_text(&reply))).await;
            let (engine, _dir) = test_engine("http://127.0.0.1:9".to_owned()).await;
            let mut config = test_config(&llm.base_url);
            config.confirm_before_action = true;
            config.action_autonomy = "operator".to_owned();
            let request = OrderCheckRequest { what: "회차의 일".to_owned(), text: text.to_owned(), asks_first, config: Some(config) };
            assert_eq!(engine.order_is_clear(request).await, expected, "{text}");
            let asked = llm.requests();
            assert_eq!(asked.len(), calls, "{text}");
            if let Some(wire) = asked.first() {
                assert_eq!(wire.body.contains("맡기려는 업무 글"), asks_first);
            }
        }
    }
