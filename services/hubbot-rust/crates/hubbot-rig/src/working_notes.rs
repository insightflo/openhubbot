//! An answer that is the model's own working notes.
//!
//! Some models now and then write what they think into the answer itself: which
//! tool to read next, the draft, and the draft again. The person then gets
//! pages of it. Such text names the tools HubBot works with, which an answer to
//! a person has no reason to do.

use crate::tools::TOOL_REGISTRY;

/// Below this an answer that names tools is short enough to read.
const MIN_CHARS: usize = 600;
const MIN_TOOLS: usize = 2;

pub(crate) const RETRY_PROMPT: &str = "방금 글에는 답이 아니라 작업 메모가 섞여 있어 사용자에게 보내지 않았습니다. 필요한 도구가 있으면 글로 적지 말고 지금 실제로 호출하세요. 없으면 사용자에게 보낼 답만 쓰세요. 도구 이름, 스스로에게 하는 말, 읽을 자료 계획, 초안을 고르는 과정은 쓰지 마세요.";

/// Tools a text names, outside code.
fn tools_named(text: &str) -> usize {
    let mut in_code = false;
    let prose: String = text
        .lines()
        .filter(|line| {
            let fence = line.trim_start().starts_with("```");
            in_code ^= fence;
            !fence && !in_code
        })
        .collect::<Vec<_>>()
        .join("\n");
    let words: std::collections::HashSet<&str> = prose
        .split(|ch: char| !ch.is_ascii_alphanumeric() && ch != '_')
        .filter(|word| word.contains('_'))
        .collect();
    TOOL_REGISTRY
        .iter()
        .filter(|tool| words.contains(tool.name))
        .count()
}

/// Whether `answer` to `request` is notes rather than an answer. Someone who
/// asks about the tools may read their names.
pub(crate) fn is_working_notes(answer: &str, request: &str) -> bool {
    answer.chars().count() >= MIN_CHARS
        && !request.contains("도구")
        && !request.to_lowercase().contains("tool")
        && tools_named(request) == 0
        && tools_named(answer) >= MIN_TOOLS
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_long_text_about_its_own_tools_is_notes() {
        let long =
            |text: &str| format!("{text}\n{}", "디스크 여유를 다시 봐야 합니다. ".repeat(50));
        let notes = long("먼저 read_spill을 읽고 list_rooms로 방을 찾습니다.");
        assert!(is_working_notes(&notes, "디스크가 왜 이래?"));
        assert!(!is_working_notes(&notes, "어떤 도구를 쓸 수 있어?"));
        assert!(!is_working_notes(&notes, "read_spill은 뭐야?"));
        assert!(!is_working_notes(
            "read_spill, list_rooms",
            "디스크가 왜 이래?"
        ));
        assert!(!is_working_notes(
            &long("read_spill로 확인했습니다."),
            "왜 이래?"
        ));
        let code = long("이렇게 부릅니다.\n```\nread_spill\nlist_rooms\n```");
        assert!(!is_working_notes(&code, "왜 이래?"));
    }
}
