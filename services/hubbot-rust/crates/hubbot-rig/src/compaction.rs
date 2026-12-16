#![forbid(unsafe_code)]
//! Pi-style token-budget context compaction primitives.
//!
//! The functions in this module are deliberately pure and provider-neutral:
//! they estimate token pressure, choose a wire-safe cut point, render a
//! structured deterministic summary, and rebuild the working message vector
//! without ever splitting an assistant tool-call batch from its tool results.

use crate::config::HubBotConfig;
use crate::llm::{HubBotLlmClient, LlmMessage, LlmRole};
use crate::redact::SecretRedactor;
use std::time::Duration;
use tokio_util::sync::CancellationToken;

const MESSAGE_OVERHEAD_TOKENS: u64 = 4;
const TOOL_ITEM_OVERHEAD_TOKENS: u64 = 3;
const SUMMARY_PREVIEW_CHARS: usize = 240;
const SECTION_ITEM_LIMIT: usize = 8;
const LLM_SUMMARY_CORPUS_CHARS: usize = 12_000;
const LLM_SUMMARY_TIMEOUT: Duration = Duration::from_secs(20);

/// Runtime token-compaction settings after env/config merging and clamping.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct TokenCompactionConfig {
    pub context_window_tokens: u64,
    pub reserve_tokens: u64,
    pub keep_recent_tokens: u64,
    pub llm_summary: bool,
}

impl TokenCompactionConfig {
    /// Resolve effective settings from the HubBot configuration.
    pub fn from_config(config: &HubBotConfig) -> Self {
        Self {
            context_window_tokens: config.effective_context_window_tokens(),
            reserve_tokens: config.effective_compact_reserve_tokens(),
            keep_recent_tokens: config.effective_compact_keep_recent_tokens(),
            llm_summary: config.effective_compact_llm_summary(),
        }
    }

    /// Token threshold above which Stage-2 compaction must run.
    pub fn trigger_threshold(&self) -> u64 {
        self.context_window_tokens
            .saturating_sub(self.reserve_tokens)
    }

    /// A tightened variant used by the single context-overflow retry pass.
    pub fn tightened_keep_budget(&self) -> Self {
        Self {
            keep_recent_tokens: (self.keep_recent_tokens / 2).max(1_024),
            ..*self
        }
    }
}

/// Result of one applied token compaction pass.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TokenCompactionOutcome {
    pub tokens_before: u64,
    pub tokens_after: u64,
    pub dropped_messages: usize,
    pub cut_index: usize,
    pub summary_preview: String,
}

fn estimate_text_tokens(text: &str) -> u64 {
    if text.is_empty() {
        return 0;
    }
    let mut ascii_chars = 0_u64;
    let mut non_ascii_chars = 0_u64;
    for ch in text.chars() {
        if ch.is_ascii() {
            ascii_chars = ascii_chars.saturating_add(1);
        } else {
            non_ascii_chars = non_ascii_chars.saturating_add(1);
        }
    }
    // ASCII-heavy English/JSON averages close to four characters per token,
    // while Korean and most non-ASCII UTF-8 averages closer to 1.5 characters
    // per token. Both divisions are ceiling divisions and saturating so small
    // messages never become zero-cost and huge payloads never overflow.
    let ascii_tokens = ascii_chars.saturating_add(3) / 4;
    let non_ascii_tokens = non_ascii_chars.saturating_mul(2).saturating_add(2) / 3;
    ascii_tokens.saturating_add(non_ascii_tokens).max(1)
}

fn estimate_json_tokens(value: &serde_json::Value) -> u64 {
    estimate_text_tokens(&serde_json::to_string(value).unwrap_or_default())
}

/// Estimate the provider-neutral token cost of one normalized message,
/// including tool-call ids/names/JSON arguments and tool-result payloads.
pub fn estimate_message_tokens(message: &LlmMessage) -> u64 {
    let mut tokens = MESSAGE_OVERHEAD_TOKENS.saturating_add(estimate_text_tokens(&message.content));
    for call in &message.tool_calls {
        tokens = tokens
            .saturating_add(TOOL_ITEM_OVERHEAD_TOKENS)
            .saturating_add(estimate_text_tokens(&call.id))
            .saturating_add(estimate_text_tokens(&call.name))
            .saturating_add(estimate_json_tokens(&call.arguments));
    }
    for result in &message.tool_results {
        tokens = tokens
            .saturating_add(TOOL_ITEM_OVERHEAD_TOKENS)
            .saturating_add(estimate_text_tokens(&result.call_id))
            .saturating_add(estimate_text_tokens(&result.tool_name))
            .saturating_add(estimate_text_tokens(&result.content));
    }
    tokens
}

/// Estimate the total token cost of a message vector.
pub fn estimate_messages_tokens(messages: &[LlmMessage]) -> u64 {
    messages.iter().fold(0_u64, |sum, message| {
        sum.saturating_add(estimate_message_tokens(message))
    })
}

/// Whether a vector is above the configured Stage-2 trigger threshold.
pub fn token_compaction_needed(messages: &[LlmMessage], config: &TokenCompactionConfig) -> bool {
    estimate_messages_tokens(messages) > config.trigger_threshold()
}

fn task_user_index(messages: &[LlmMessage], base_messages_len: usize) -> Option<usize> {
    let preferred = base_messages_len.saturating_sub(1);
    if preferred > 0 && preferred < messages.len() && messages[preferred].role == LlmRole::User {
        return Some(preferred);
    }
    messages
        .iter()
        .enumerate()
        .skip(1)
        .find(|(_, message)| message.role == LlmRole::User)
        .map(|(index, _)| index)
}

fn parent_tool_call_index(
    messages: &[LlmMessage],
    tool_index: usize,
    min_boundary: usize,
) -> Option<usize> {
    let mut index = tool_index;
    while index > min_boundary {
        index -= 1;
        let message = messages.get(index)?;
        match message.role {
            LlmRole::Assistant if !message.tool_calls.is_empty() => return Some(index),
            // Multiple provider tool-result envelopes may belong to one
            // assistant batch, so scanning may continue through Tool entries.
            LlmRole::Tool => continue,
            LlmRole::Assistant | LlmRole::User | LlmRole::System => return None,
        }
    }
    None
}

/// Adjust a token-derived cut index so the kept suffix never begins on a
/// tool-result envelope and never separates an assistant `tool_calls` batch
/// from its matching result messages. Safety intentionally wins over exact
/// budget adherence: when a cut lands inside a pair, the parent assistant is
/// retained as well whenever it is inside the compactable boundary.
pub fn adjust_safe_cut_index(
    messages: &[LlmMessage],
    min_boundary: usize,
    cut_index: usize,
) -> usize {
    let mut cut = cut_index.min(messages.len()).max(min_boundary);
    while cut < messages.len() && messages[cut].role == LlmRole::Tool {
        if let Some(parent) = parent_tool_call_index(messages, cut, min_boundary) {
            cut = parent;
        } else {
            cut = cut.saturating_add(1);
        }
    }
    cut.max(min_boundary).min(messages.len())
}

/// A reversible description of the middle span selected for compaction.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TokenCompactionPlan {
    pub task_user_index: usize,
    pub cut_index: usize,
    pub dropped_indices: Vec<usize>,
    pub tokens_before: u64,
}

impl TokenCompactionPlan {
    /// Copy the messages that will be replaced by the compaction summary.
    pub fn dropped_messages(&self, messages: &[LlmMessage]) -> Vec<LlmMessage> {
        self.dropped_indices
            .iter()
            .filter_map(|index| messages.get(*index).cloned())
            .collect()
    }
}

/// Choose a wire-safe compaction point. The system prompt and current task
/// user message are always outside the dropped span; recent messages are
/// retained by walking backwards until `keep_recent_tokens` is reached.
pub fn plan_token_compaction(
    messages: &[LlmMessage],
    base_messages_len: usize,
    keep_recent_tokens: u64,
) -> Option<TokenCompactionPlan> {
    if messages.len() < 2 || messages.first()?.role != LlmRole::System {
        return None;
    }
    let task_index = task_user_index(messages, base_messages_len)?;
    if task_index == 0 || task_index >= messages.len() {
        return None;
    }
    let min_boundary = task_index.saturating_add(1);
    if min_boundary > messages.len() {
        return None;
    }

    let mut kept_tokens = 0_u64;
    let mut cut = messages.len();
    for index in (min_boundary..messages.len()).rev() {
        kept_tokens = kept_tokens.saturating_add(estimate_message_tokens(&messages[index]));
        cut = index;
        if kept_tokens >= keep_recent_tokens {
            break;
        }
    }
    let cut = adjust_safe_cut_index(messages, min_boundary, cut);
    if cut <= task_index {
        return None;
    }
    let dropped_indices = (1..cut)
        .filter(|index| *index != task_index)
        .collect::<Vec<_>>();
    if dropped_indices.is_empty() {
        return None;
    }
    Some(TokenCompactionPlan {
        task_user_index: task_index,
        cut_index: cut,
        dropped_indices,
        tokens_before: estimate_messages_tokens(messages),
    })
}

fn clip_chars(value: &str, max_chars: usize) -> String {
    value.chars().take(max_chars).collect()
}

/// Apply a validated plan by replacing the dropped middle span with one
/// user-role compaction summary. Tool-call/result identities in the retained
/// suffix are cloned byte-for-byte and are never normalized or regenerated.
pub fn apply_token_compaction(
    messages: &mut Vec<LlmMessage>,
    plan: &TokenCompactionPlan,
    summary: LlmMessage,
) -> Option<TokenCompactionOutcome> {
    if messages.len() < 2
        || plan.task_user_index >= messages.len()
        || plan.cut_index > messages.len()
        || plan.cut_index <= plan.task_user_index
        || messages.first()?.role != LlmRole::System
        || summary.role != LlmRole::User
    {
        return None;
    }
    let tokens_before = estimate_messages_tokens(messages);
    let system = messages[0].clone();
    let task_user = messages[plan.task_user_index].clone();
    let suffix = messages[plan.cut_index..].to_vec();
    let dropped_messages = plan.dropped_indices.len();
    let summary_preview = clip_chars(summary.content.trim(), SUMMARY_PREVIEW_CHARS);

    let mut rebuilt = Vec::with_capacity(suffix.len().saturating_add(3));
    rebuilt.push(system);
    rebuilt.push(task_user);
    rebuilt.push(summary);
    rebuilt.extend(suffix);
    *messages = rebuilt;

    let tokens_after = estimate_messages_tokens(messages);
    Some(TokenCompactionOutcome {
        tokens_before,
        tokens_after,
        dropped_messages,
        cut_index: plan.cut_index,
        summary_preview,
    })
}

fn push_unique_limited(items: &mut Vec<String>, value: &str, max_chars: usize) {
    let value = clip_chars(value.trim(), max_chars);
    if value.is_empty() || items.iter().any(|existing| existing == &value) {
        return;
    }
    if items.len() < SECTION_ITEM_LIMIT {
        items.push(value);
    }
}

fn line_interests_constraints(line: &str) -> bool {
    let lower = line.to_ascii_lowercase();
    lower.contains("must")
        || lower.contains("never")
        || lower.contains("do not")
        || lower.contains("hard constraint")
        || lower.contains("constraint")
        || lower.contains("decision")
        || line.contains("금지")
        || line.contains("제약")
        || line.contains("결정")
        || line.contains("유지")
        || line.contains("하지 마")
}

fn line_interests_next(line: &str) -> bool {
    let lower = line.to_ascii_lowercase();
    lower.contains("next")
        || lower.contains("todo")
        || lower.contains("remaining")
        || line.contains("다음")
        || line.contains("남은")
        || line.contains("계속")
        || line.contains("이어서")
        || line.contains("해야")
}

/// Extract key durable entity evidence (spill handles, schedules, shared
/// states, and bot identifiers) from free-form redacted or unredacted text.
/// The extractor is intentionally conservative and line-oriented so exact
/// handles survive compaction without depending on a particular JSON shape.
pub fn extract_key_entities(text: &str) -> Vec<String> {
    let mut entities = Vec::new();
    for line in text.lines() {
        let tokens = line
            .split_whitespace()
            .map(|raw| {
                raw.trim_matches(|ch: char| {
                    matches!(
                        ch,
                        ',' | ';' | '.' | ')' | ']' | '}' | '(' | '[' | '{' | '"' | '\''
                    )
                })
                .to_owned()
            })
            .collect::<Vec<_>>();
        for (index, token) in tokens.iter().enumerate() {
            let lower = token.to_ascii_lowercase();
            if let Some(spill_start) = lower.find("spill-") {
                let spill = token[spill_start..]
                    .trim_matches(|ch: char| {
                        matches!(ch, ',' | ';' | '.' | ')' | ']' | '}' | '"' | '\'')
                    })
                    .to_owned();
                push_unique_limited(&mut entities, &spill, 120);
                continue;
            }
            if lower.starts_with("schedule:") {
                push_unique_limited(&mut entities, token, 120);
                continue;
            }
            if lower.starts_with("bot-") {
                push_unique_limited(&mut entities, token, 120);
                continue;
            }
            let next = tokens
                .get(index + 1)
                .map(String::as_str)
                .unwrap_or_default();
            if token == "일정" && next.starts_with('#') {
                push_unique_limited(&mut entities, &format!("일정 {next}"), 120);
                continue;
            }
            if (lower == "state" || lower == "shared_state") && next.starts_with('#') {
                push_unique_limited(&mut entities, &format!("state {next}"), 120);
            }
        }
    }
    entities
}

fn collect_progress_line(result: &crate::llm::LlmToolResult, redactor: &SecretRedactor) -> String {
    let first_line = result
        .content
        .lines()
        .map(str::trim)
        .find(|line| !line.is_empty())
        .unwrap_or("결과 없음");
    redactor.redact(&format!(
        "{}: {}",
        result.tool_name,
        clip_chars(first_line, 180)
    ))
}

/// Render the deterministic Pi-style compaction summary. Every output line is
/// passed through the redactor; handles and confirmed evidence are copied as
/// text references rather than re-expanded, keeping the summary compact.
pub fn build_pi_compaction_summary(
    dropped: &[LlmMessage],
    goal: &str,
    redactor: &SecretRedactor,
    llm_summary: Option<&str>,
) -> String {
    let mut constraints = Vec::new();
    let mut done = Vec::new();
    let mut in_progress = Vec::new();
    let mut blocked = Vec::new();
    let mut next_steps = Vec::new();
    let mut critical = Vec::new();

    for entity in extract_key_entities(goal) {
        push_unique_limited(&mut critical, &redactor.redact(&entity), 220);
    }

    for message in dropped {
        for line in message.content.lines() {
            let trimmed = line.trim();
            if trimmed.is_empty() {
                continue;
            }
            let redacted = redactor.redact(trimmed);
            if line_interests_constraints(trimmed) {
                push_unique_limited(&mut constraints, &redacted, 220);
            }
            if line_interests_next(trimmed) {
                push_unique_limited(&mut next_steps, &redacted, 220);
            }
            for entity in extract_key_entities(trimmed) {
                push_unique_limited(&mut critical, &redactor.redact(&entity), 220);
            }
        }
        for call in &message.tool_calls {
            push_unique_limited(
                &mut in_progress,
                &format!("도구 호출 요청: {}", call.name),
                180,
            );
        }
        for result in &message.tool_results {
            let progress = collect_progress_line(result, redactor);
            let lower = progress.to_ascii_lowercase();
            if result.is_error
                || lower.contains("error")
                || lower.contains("fail")
                || progress.contains("실패")
                || progress.contains("막힘")
                || progress.contains("blocked")
            {
                push_unique_limited(&mut blocked, &progress, 220);
            } else if lower.contains("pass")
                || lower.contains("complete")
                || lower.contains("success")
                || progress.contains("완료")
                || progress.contains("통과")
                || progress.contains("성공")
            {
                push_unique_limited(&mut done, &progress, 220);
            } else {
                push_unique_limited(&mut in_progress, &progress, 220);
            }
            for entity in extract_key_entities(&result.content) {
                push_unique_limited(&mut critical, &redactor.redact(&entity), 220);
            }
        }
    }

    if let Some(summary) = llm_summary
        .map(str::trim)
        .filter(|summary| !summary.is_empty())
    {
        push_unique_limited(
            &mut critical,
            &format!("LLM summary: {}", redactor.redact(summary)),
            500,
        );
    }

    if constraints.is_empty() {
        constraints.push("기존 사용자 요구와 안전 제약을 변경 없이 유지".to_owned());
    }
    if done.is_empty() && in_progress.is_empty() && blocked.is_empty() {
        in_progress.push("압축된 대화 맥락을 바탕으로 현재 작업 진행 중".to_owned());
    }
    if next_steps.is_empty() {
        next_steps.push("현재 작업의 남은 단계를 확인하고 즉시 이어서 실행".to_owned());
    }
    if critical.is_empty() {
        critical.push("추가 핵심 엔터티 없음".to_owned());
    }

    let render_items = |items: &[String]| {
        items
            .iter()
            .map(|item| format!("- {item}"))
            .collect::<Vec<_>>()
            .join("\n")
    };
    let mut progress_items = Vec::new();
    progress_items.extend(done.iter().map(|item| format!("- Done: {item}")));
    progress_items.extend(
        in_progress
            .iter()
            .map(|item| format!("- In Progress: {item}")),
    );
    progress_items.extend(blocked.iter().map(|item| format!("- Blocked: {item}")));
    let progress = progress_items.join("\n");

    let output = format!(
        "[Context Compaction Summary — Pi-style]\n\n## Goal\n- {}\n\n## Constraints & Decisions\n{}\n\n## Progress (Done / In Progress / Blocked)\n{}\n\n## Next Steps\n{}\n\n## Critical Context & Evidence\n{}",
        clip_chars(&redactor.redact(goal.trim()), 500),
        render_items(&constraints),
        progress,
        render_items(&next_steps),
        render_items(&critical),
    );
    redactor.redact(&output)
}

fn compaction_corpus(dropped: &[LlmMessage], redactor: &SecretRedactor) -> String {
    let mut corpus = String::new();
    'outer: for message in dropped {
        let role = match message.role {
            LlmRole::System => "system",
            LlmRole::User => "user",
            LlmRole::Assistant => "assistant",
            LlmRole::Tool => "tool",
        };
        if !message.content.trim().is_empty() {
            corpus.push_str(&format!("\n[{role}] {}\n", message.content));
        }
        for result in &message.tool_results {
            corpus.push_str(&format!(
                "\n[tool:{}] {}\n",
                result.tool_name,
                clip_chars(&result.content, 800)
            ));
        }
        if corpus.chars().count() > LLM_SUMMARY_CORPUS_CHARS {
            break 'outer;
        }
    }
    redactor.redact(&clip_chars(&corpus, LLM_SUMMARY_CORPUS_CHARS))
}

/// Attempt the optional model-written compaction summary. This is strictly
/// best-effort: cancellation, timeout, transport failure, provider overflow,
/// and empty output all return `None` so the deterministic extractor remains
/// the authoritative fallback.
pub async fn try_llm_compaction_summary(
    llm: &HubBotLlmClient,
    dropped: &[LlmMessage],
    redactor: &SecretRedactor,
    cancellation: &CancellationToken,
) -> Option<String> {
    if dropped.is_empty() || cancellation.is_cancelled() {
        return None;
    }
    let corpus = compaction_corpus(dropped, redactor);
    if corpus.trim().is_empty() {
        return None;
    }
    let prompt = vec![
        LlmMessage::system(
            "You compress prior agent context into factual continuation notes. Preserve exact spill_id, schedule, shared-state, bot, and job identifiers. Do not invent facts. Reply in concise Korean bullet points.",
        ),
        LlmMessage::user(format!(
            "다음 압축 대상 대화를 Pi-style 후속 작업 요약으로 압축하세요.\n\n{corpus}"
        )),
    ];
    let call = llm.complete(&prompt, &[], None, cancellation.clone());
    let outcome = tokio::time::timeout(LLM_SUMMARY_TIMEOUT, call).await;
    match outcome {
        Ok(Ok(response)) => {
            let text = response.text.trim();
            if text.is_empty() {
                None
            } else {
                Some(redactor.redact(&clip_chars(text, 1_500)))
            }
        }
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::llm::{LlmToolCall, LlmToolResult};
    use serde_json::json;

    fn tool_pair(id: &str, result: &str) -> Vec<LlmMessage> {
        vec![
            LlmMessage::assistant_tool_calls(
                "",
                vec![LlmToolCall {
                    id: id.to_owned(),
                    name: "list_tasks".to_owned(),
                    arguments: json!({"filter":"all"}),
                }],
            ),
            LlmMessage::tool_results(vec![LlmToolResult {
                call_id: id.to_owned(),
                tool_name: "list_tasks".to_owned(),
                content: result.to_owned(),
                is_error: false,
            }]),
        ]
    }

    #[test]
    fn token_estimator_counts_korean_and_tool_json_above_ascii_heuristic() {
        let korean = LlmMessage::user("한국어 컨텍스트를 정확히 추정해야 합니다");
        let ascii = LlmMessage::user("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa");
        assert!(estimate_message_tokens(&korean) > estimate_text_tokens("한") - 1);
        assert!(estimate_message_tokens(&korean) > estimate_message_tokens(&ascii) / 2);

        let with_tool = LlmMessage::assistant_tool_calls(
            "",
            vec![LlmToolCall {
                id: "call-1".to_owned(),
                name: "read_spill".to_owned(),
                arguments: json!({"spill_id":"spill-abc","한글":"값"}),
            }],
        );
        assert!(estimate_message_tokens(&with_tool) > estimate_message_tokens(&korean));
    }

    #[test]
    fn cut_point_never_splits_assistant_tool_calls_from_tool_results() {
        let mut messages = vec![
            LlmMessage::system("system"),
            LlmMessage::user("current task"),
        ];
        messages.extend(tool_pair("call-parent", "first result"));
        messages.extend(tool_pair(
            "call-tail",
            "최근 한국어 결과 ".repeat(20).as_str(),
        ));
        let plan = plan_token_compaction(&messages, 2, 12).expect("plan");
        assert_ne!(messages[plan.cut_index].role, LlmRole::Tool);
        if messages[plan.cut_index].role == LlmRole::Assistant {
            let ids = messages[plan.cut_index]
                .tool_calls
                .iter()
                .map(|call| call.id.as_str())
                .collect::<Vec<_>>();
            if !ids.is_empty() {
                let suffix = &messages[plan.cut_index..];
                for id in ids {
                    assert!(
                        suffix.iter().any(|message| {
                            message
                                .tool_results
                                .iter()
                                .any(|result| result.call_id == id)
                        }),
                        "missing tool result for {id}"
                    );
                }
            }
        }
    }

    #[test]
    fn compaction_preserves_system_current_user_and_exact_tool_call_ids() {
        let mut messages = vec![
            LlmMessage::system("system"),
            LlmMessage::user("old history"),
            LlmMessage::user("current task"),
        ];
        messages.extend(tool_pair("call-exact", "result".repeat(100).as_str()));
        messages.push(LlmMessage::assistant("recent answer"));
        let base_len = 3;
        let plan = plan_token_compaction(&messages, base_len, 8).expect("plan");
        let dropped = plan.dropped_messages(&messages);
        let redactor = SecretRedactor::default();
        let summary = LlmMessage::user(build_pi_compaction_summary(
            &dropped,
            "current task",
            &redactor,
            None,
        ));
        let outcome = apply_token_compaction(&mut messages, &plan, summary).expect("apply");
        assert_eq!(messages[0].content, "system");
        assert_eq!(messages[1].content, "current task");
        assert_eq!(messages[2].role, LlmRole::User);
        assert!(
            messages[2]
                .content
                .contains("[Context Compaction Summary — Pi-style]")
        );
        if let Some(assistant) = messages
            .iter()
            .find(|message| !message.tool_calls.is_empty())
        {
            assert_eq!(assistant.tool_calls[0].id, "call-exact");
        }
        assert!(outcome.dropped_messages >= 1);
    }

    #[test]
    fn pi_summary_has_sections_entities_and_secret_redaction() {
        let secret = "sk-compactionsecret123456";
        let redactor = SecretRedactor::new([secret]);
        let dropped = vec![
            LlmMessage::user(format!(
                "Hard constraint: never leak tokens. 일정 #42와 state #7, spill_id=spill-abc123 을 유지. 비밀 {secret}"
            )),
            LlmMessage::tool_results(vec![LlmToolResult {
                call_id: "call-1".to_owned(),
                tool_name: "read_spill".to_owned(),
                content: format!("spill_id=spill-abc123 완료 shared_state state #7 {secret}"),
                is_error: false,
            }]),
        ];
        let summary = build_pi_compaction_summary(&dropped, "목표 작업", &redactor, None);
        for section in [
            "[Context Compaction Summary — Pi-style]",
            "## Goal",
            "## Constraints & Decisions",
            "## Progress (Done / In Progress / Blocked)",
            "## Next Steps",
            "## Critical Context & Evidence",
        ] {
            assert!(summary.contains(section), "missing {section}: {summary}");
        }
        assert!(summary.contains("spill-abc123"));
        assert!(summary.contains("일정 #42"));
        assert!(summary.contains("state #7"));
        assert!(!summary.contains(secret));
        assert!(summary.contains("‹SECRET_"));
    }
}
