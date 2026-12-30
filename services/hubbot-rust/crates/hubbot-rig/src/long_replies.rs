//! Long answers reach the person whole.
//!
//! Two things used to end an answer in the middle of a sentence: a 3,000
//! character cap on every answer that went through a job, and a model that hit
//! its output limit, whose half answer was sent as if it were finished.

use std::time::{Duration, Instant};

use tokio_util::sync::CancellationToken;

use crate::llm::{LlmError, LlmMessage, LlmTurnResponse};

/// One budget for every answer HubBot writes. Only a runaway answer reaches it,
/// and it then ends at a line, with a notice, never inside a sentence or tag.
pub(crate) const REPLY_MAX_CHARS: usize = 24_000;

/// Appended only after an over-long reply is fully closed (element shut, fence
/// shut), so the `…` marker can never land inside a tag or an open code fence.
pub(crate) const CLIPPED_REPLY_NOTICE: &str = "\n…(응답이 길어 일부만 표시했습니다)";

/// How often an answer cut by the model's output limit is written on.
const MAX_CONTINUATIONS: usize = 4;

/// Writing on may take this long in all. The person already waited for the
/// first part.
const MAX_CONTINUATION_TIME: Duration = Duration::from_secs(120);

/// Left over before the deadline of a turn, so that what is written still goes
/// out.
const DEADLINE_RESERVE: Duration = Duration::from_secs(10);

tokio::task_local! {
    static ANSWER_DEADLINE: Instant;
}

/// Run a turn that is dropped at `deadline`. Writing on stops ahead of it.
pub(crate) async fn answering_until<F: Future>(deadline: Instant, turn: F) -> F::Output {
    ANSWER_DEADLINE.scope(deadline, turn).await
}

/// When writing on has to end, seen from `now`.
fn write_on_until(now: Instant) -> Instant {
    let own = now + MAX_CONTINUATION_TIME;
    ANSWER_DEADLINE
        .try_with(|deadline| deadline.checked_sub(DEADLINE_RESERVE).unwrap_or(now))
        .map_or(own, |deadline| deadline.min(own))
}

/// Longest repeated tail looked for when two parts are joined.
const MAX_OVERLAP_CHARS: usize = 400;
const MIN_OVERLAP_CHARS: usize = 6;

const CONTINUE_PROMPT: &str = "방금 답이 출력 길이 제한에 걸려 중간에서 멈췄습니다. 멈춘 바로 다음 글자부터 이어서 끝까지 쓰세요. 앞부분을 되풀이하거나 인사·안내 문구를 붙이지 말고, 도구를 부르지 말고, 이어지는 본문만 쓰세요.";

/// The person can ask for the rest in one word.
const UNFINISHED_REPLY_NOTICE: &str =
    "\n…(답이 길어 여기서 멈췄습니다. \"이어서\"라고 하시면 나머지를 씁니다.)";

fn fence_marker_count(text: &str) -> usize {
    text.lines()
        .filter(|line| line.trim_start().starts_with("```"))
        .count()
}

fn has_unclosed_svg_element(text: &str) -> bool {
    match text.rfind("<svg") {
        Some(open) => match text.rfind("</svg>") {
            Some(close) => close < open,
            None => true,
        },
        None => false,
    }
}

fn drop_trailing_partial_tag(text: &str) -> &str {
    // `조회 < 100` is a sentence, not a tag.
    if let Some(open) = text.rfind('<')
        && !text[open..].contains('>')
        && text[open + 1..].starts_with(|ch: char| ch.is_ascii_alphabetic() || ch == '/')
    {
        return &text[..open];
    }
    text
}

/// Clip a reply that exceeds `max_chars` without ever shipping half a line or a
/// half-truncated `<svg` tag (live incident: message `#7929` ended in
/// `fill="#1e29…`).
///
/// The cut lands on the newest line boundary at or before the cap that sits
/// outside any code fence and outside any tag. When no such boundary exists
/// (e.g. one huge fence from the very first character), the cut falls back to
/// the newest line boundary at or before the cap; a trailing partial tag is
/// dropped, an open `<svg` element is closed with `</svg>`, an open code
/// fence is closed with ` ``` `, and only then is the `…` notice appended —
/// always after the closed structures, never inside them.
fn clip_at_clean_boundary(text: &str, max_chars: usize) -> String {
    let chars: Vec<char> = text.chars().collect();
    if chars.len() <= max_chars {
        return text.to_owned();
    }
    let cap = max_chars.min(chars.len());
    let mut clean_cut: Option<usize> = None;
    let mut any_line_cut: Option<usize> = None;
    let mut last_open_tag: Option<usize> = None;
    let mut last_close_tag: Option<usize> = None;
    let mut fence_open = false;
    let mut idx = 0usize;
    while idx < chars.len() {
        if idx > 0 && idx <= cap && chars[idx - 1] == '\n' {
            any_line_cut = Some(idx);
            let inside_tag = match (last_open_tag, last_close_tag) {
                (Some(open), Some(close)) => open > close,
                (Some(_), None) => true,
                _ => false,
            };
            if !fence_open && !inside_tag {
                clean_cut = Some(idx);
            }
        }
        let line_end = chars[idx..]
            .iter()
            .position(|&ch| ch == '\n')
            .map(|offset| idx + offset)
            .unwrap_or(chars.len());
        let line: String = chars[idx..line_end].iter().collect();
        if line.trim_start().starts_with("```") {
            fence_open = !fence_open;
        }
        for (offset, &ch) in chars[idx..line_end].iter().enumerate() {
            if ch == '<' {
                last_open_tag = Some(idx + offset);
            } else if ch == '>' {
                last_close_tag = Some(idx + offset);
            }
        }
        idx = if line_end < chars.len() {
            line_end + 1
        } else {
            line_end
        };
    }
    let cut = clean_cut.or(any_line_cut).unwrap_or(cap).min(cap);
    let mut out = close_open_blocks(&chars[..cut].iter().collect::<String>());
    out.push_str(CLIPPED_REPLY_NOTICE);
    out
}

/// Drop a half-written tag and close an open `<svg` element or code fence.
fn close_open_blocks(text: &str) -> String {
    let mut out = drop_trailing_partial_tag(text).trim_end().to_owned();
    if has_unclosed_svg_element(&out) {
        out.push_str("\n</svg>");
    }
    if fence_marker_count(&out) % 2 == 1 {
        out.push_str("\n```");
    }
    out
}

/// Bound a user-facing reply. Anything within [`REPLY_MAX_CHARS`] is untouched.
pub(crate) fn clip_reply(text: &str) -> String {
    clip_at_clean_boundary(text, REPLY_MAX_CHARS)
}

/// Whether the model stopped in the middle of an answer worth finishing. A
/// scrap of a few characters has its own path: it is asked for again.
pub(crate) fn is_cut_answer(response: &LlmTurnResponse, scrap_chars: usize) -> bool {
    response.truncated
        && response.tool_calls.is_empty()
        && response.text.trim().chars().count() >= scrap_chars
}

/// The messages that ask the model to write on from where it stopped.
fn continuation_messages(messages: &[LlmMessage], so_far: &str) -> Vec<LlmMessage> {
    let mut out = messages.to_vec();
    out.push(LlmMessage::assistant(so_far.to_owned()));
    out.push(LlmMessage::user(CONTINUE_PROMPT.to_owned()));
    out
}

/// Join two parts, leaving out what the second repeats of the first.
fn join_parts(first: &str, second: &str) -> String {
    let tail: Vec<char> = first.chars().rev().take(MAX_OVERLAP_CHARS).collect();
    let tail: Vec<char> = tail.into_iter().rev().collect();
    let head: Vec<char> = second.chars().take(MAX_OVERLAP_CHARS).collect();
    let overlap = (MIN_OVERLAP_CHARS..=tail.len().min(head.len()))
        .rev()
        .find(|&size| tail[tail.len() - size..] == head[..size])
        .unwrap_or(0);
    let rest: String = second.chars().skip(overlap).collect();
    format!("{first}{rest}")
}

/// End a reply that could not be finished at its last whole line or sentence.
fn close_unfinished(text: &str) -> String {
    let text = text.trim_end();
    let last_line = text.rfind('\n').map(|at| at + 1);
    let last_sentence = ["다. ", "요. ", ". ", "? ", "! "]
        .iter()
        .filter_map(|end| text.rfind(end).map(|at| at + end.len() - 1))
        .max();
    let cut = last_line.max(last_sentence).filter(|&at| at > 0);
    let mut out = close_open_blocks(cut.map_or(text, |at| &text[..at]));
    out.push_str(UNFINISHED_REPLY_NOTICE);
    out
}

/// Write a cut answer on until the model ends it by itself. `ask` runs one
/// completion, so that the caller keeps its own accounting of usage and trace.
/// What cannot be finished ends at a whole line and says so.
pub(crate) async fn finish_cut_answer<Ask, Answer>(
    mut response: LlmTurnResponse,
    messages: &[LlmMessage],
    cancellation: &CancellationToken,
    mut ask: Ask,
) -> Result<LlmTurnResponse, LlmError>
where
    Ask: FnMut(Vec<LlmMessage>) -> Answer,
    Answer: Future<Output = Result<LlmTurnResponse, LlmError>>,
{
    let until = write_on_until(Instant::now());
    for _ in 0..MAX_CONTINUATIONS {
        if cancellation.is_cancelled() {
            return Err(LlmError::Cancelled);
        }
        if response.text.chars().count() >= REPLY_MAX_CHARS {
            break;
        }
        let left = until.saturating_duration_since(Instant::now());
        if left.is_zero() {
            break;
        }
        let asked = ask(continuation_messages(messages, &response.text));
        let part = match tokio::time::timeout(left, asked).await {
            Err(_) => {
                tracing::warn!("no time left to write on a cut answer");
                break;
            }
            Ok(Ok(part)) => part,
            Ok(Err(LlmError::Cancelled)) => return Err(LlmError::Cancelled),
            Ok(Err(error)) => {
                tracing::warn!(error = %error, "could not write on a cut answer");
                break;
            }
        };
        if part.text.trim().is_empty() {
            break;
        }
        response.text = join_parts(&response.text, &part.text);
        // It went back to work instead of writing on. That call is not run here.
        if !part.tool_calls.is_empty() {
            break;
        }
        if !part.truncated {
            response.truncated = false;
            response.text = clip_reply(&response.text);
            return Ok(response);
        }
    }
    response.text = clip_reply(&close_unfinished(&response.text));
    Ok(response)
}

#[cfg(test)]
#[path = "long_replies_tests.rs"]
mod tests;
