use super::*;
use std::cell::RefCell;
use std::collections::VecDeque;

fn part(text: &str, truncated: bool) -> LlmTurnResponse {
    LlmTurnResponse {
        text: text.to_owned(),
        tool_calls: Vec::new(),
        input_tokens: None,
        output_tokens: None,
        total_tokens: None,
        cached_tokens: None,
        truncated,
        provider: "test".to_owned(),
        model: "test".to_owned(),
        raw: serde_json::Value::Null,
    }
}

async fn finish(
    first: &str,
    parts: Vec<Result<LlmTurnResponse, LlmError>>,
) -> (LlmTurnResponse, usize) {
    let left = RefCell::new(VecDeque::from(parts));
    let asked = RefCell::new(0);
    let done = finish_cut_answer(
        part(first, true),
        &[LlmMessage::user("실적 가져와")],
        &CancellationToken::new(),
        |messages| {
            *asked.borrow_mut() += 1;
            assert_eq!(messages.len(), 3, "question, answer so far, write on");
            let next = left.borrow_mut().pop_front().expect("one more part");
            async move { next }
        },
    )
    .await
    .expect("finished");
    let asked = *asked.borrow();
    (done, asked)
}

#[tokio::test]
async fn a_cut_answer_is_written_on_to_its_end() {
    let (done, asked) = finish(
        "방문은 120회이고 목표는 4",
        vec![
            Ok(part("00회입니다. 신청은 5", true)),
            Ok(part("건, 취소 0건입니다.", false)),
        ],
    )
    .await;
    assert_eq!(
        done.text,
        "방문은 120회이고 목표는 400회입니다. 신청은 5건, 취소 0건입니다."
    );
    assert!(!done.truncated);
    assert_eq!(asked, 2);
}

#[tokio::test]
async fn a_repeated_tail_is_joined_once() {
    let (done, _) = finish(
        "누적 방문은 1,200회이고",
        vec![Ok(part("1,200회이고 하루 10회 늘었습니다.", false))],
    )
    .await;
    assert_eq!(done.text, "누적 방문은 1,200회이고 하루 10회 늘었습니다.");
}

#[tokio::test]
async fn an_answer_that_cannot_be_finished_ends_at_a_whole_line() {
    let (done, asked) = finish(
        "■ 방문: 120회\n■ 신청: 5건\n■ 문의: 답",
        vec![Err(LlmError::Provider("status 500".to_owned()))],
    )
    .await;
    assert_eq!(asked, 1);
    assert_eq!(
        done.text,
        format!("■ 방문: 120회\n■ 신청: 5건{UNFINISHED_REPLY_NOTICE}")
    );
}

#[tokio::test]
async fn writing_on_stops_after_a_few_parts() {
    let endless = (0..MAX_CONTINUATIONS)
        .map(|at| Ok(part(&format!("줄 {at}은 끝났습니다.\n그리고"), true)))
        .collect();
    let (done, asked) = finish("첫 줄은 끝났습니다.\n그리고", endless).await;
    assert_eq!(asked, MAX_CONTINUATIONS);
    assert!(done.text.ends_with(UNFINISHED_REPLY_NOTICE));
}

#[tokio::test]
async fn an_answer_that_went_back_to_work_ends_at_a_whole_line() {
    let mut worked = part("건\n", false);
    worked.tool_calls = vec![crate::llm::LlmToolCall {
        id: "1".to_owned(),
        name: "read_control".to_owned(),
        arguments: serde_json::json!({}),
    }];
    let (done, asked) = finish("■ 방문: 120회\n■ 신청: 5", vec![Ok(worked)]).await;
    assert_eq!(asked, 1);
    assert_eq!(done.text, format!("■ 방문: 120회{UNFINISHED_REPLY_NOTICE}"));
}

#[tokio::test]
async fn an_answer_written_on_past_the_budget_is_clipped() {
    let long = "방문이 하루 10회 늘었습니다.\n".repeat(REPLY_MAX_CHARS / 10);
    let (done, _) = finish("■ 방문: 12", vec![Ok(part(&long, false))]).await;
    assert!(done.text.ends_with(CLIPPED_REPLY_NOTICE));
    assert!(done.text.chars().count() <= REPLY_MAX_CHARS + CLIPPED_REPLY_NOTICE.chars().count());
}

async fn finish_slowly(deadline: Duration) -> (Duration, String) {
    let start = Instant::now();
    let running = CancellationToken::new();
    let slow = finish_cut_answer(
        part("■ 방문: 120회\n■ 신청: 5", true),
        &[],
        &running,
        |_| std::future::pending::<Result<LlmTurnResponse, LlmError>>(),
    );
    let done = answering_until(start + deadline, slow).await;
    (start.elapsed(), done.expect("finished").text)
}

#[tokio::test]
async fn what_was_written_goes_out_before_the_turn_is_dropped() {
    let whole_lines = format!("■ 방문: 120회{UNFINISHED_REPLY_NOTICE}");
    let deadline = DEADLINE_RESERVE + Duration::from_millis(50);
    let (took, text) = finish_slowly(deadline).await;
    assert!(took < deadline);
    assert_eq!(text, whole_lines);

    let (_, text) = finish_slowly(Duration::ZERO).await;
    assert_eq!(text, whole_lines);
}

#[test]
fn writing_on_has_its_own_limit_without_a_deadline() {
    let now = Instant::now();
    assert_eq!(write_on_until(now), now + MAX_CONTINUATION_TIME);
}

#[tokio::test]
async fn a_cancelled_turn_stays_cancelled() {
    let cancelled = CancellationToken::new();
    cancelled.cancel();
    let result = finish_cut_answer(part("방문은", true), &[], &cancelled, |_| async {
        panic!("nothing is asked after a cancel")
    })
    .await;
    assert!(matches!(result, Err(LlmError::Cancelled)));
}

#[test]
fn only_a_real_answer_is_written_on() {
    let long = "가".repeat(24);
    assert!(is_cut_answer(&part(&long, true), 24));
    assert!(!is_cut_answer(&part(&long, false), 24));
    assert!(!is_cut_answer(&part("루", true), 24));
}

#[test]
fn a_smaller_than_sign_is_not_a_half_written_tag() {
    assert_eq!(
        close_open_blocks("조회 < 100이면 미달"),
        "조회 < 100이면 미달"
    );
    assert_eq!(
        close_open_blocks("표입니다. <rect fill=\"#1e29"),
        "표입니다."
    );
}
