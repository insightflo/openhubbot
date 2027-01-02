use crate::config::{
    HubBotConfig, OPENCODE_DEFAULT_BASE_URL, OPENCODE_DEFAULT_FREE_LLM_MODEL, ReasoningEffort,
    canonical_provider_id, credentials_match_target, is_opencode_free_model,
};
use crate::redact::SecretRedactor;
use futures::StreamExt;
use rig_core::completion::{CompletionRequest, CompletionResponse, FinishReason, ToolDefinition};
use rig_core::error::ProviderError;
use rig_core::message::{
    AssistantContent, AssistantMessage, CallId, Message, ToolCall, ToolFunction, ToolName,
    ToolResult, ToolResultContent,
};
use rig_core::providers::anthropic::AnthropicConfig;
use rig_core::providers::gemini::GeminiConfig;
use rig_core::providers::ollama::OllamaConfig;
use rig_core::providers::openai::wire::{Auth, OPENAI, OpenAIConfig, ZAI_CODING};
use rig_core::streaming::CompletionStream;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::collections::{BTreeMap, HashMap, VecDeque};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use thiserror::Error;
use tokio_util::sync::CancellationToken;

const DEFAULT_STREAM_IDLE_TIMEOUT: Duration = Duration::from_secs(90);
const DEFAULT_NON_STREAM_TIMEOUT: Duration = Duration::from_secs(600);
const ENV_STREAMING: &str = "HUBBOT_LLM_STREAMING";
const ENV_IDLE_TIMEOUT_SECS: &str = "HUBBOT_LLM_IDLE_TIMEOUT_SECS";
const ENV_TIMEOUT_SECS: &str = "HUBBOT_LLM_TIMEOUT_SECS";
const ENV_DEFERRED_TOOLS: &str = "HUBBOT_DEFERRED_TOOLS";
/// Default cooldown window applied to a failed failover-chain provider so the
/// next completion round inside the same engine skips the known-bad provider
/// instead of paying its timeout/failure latency again.
pub const DEFAULT_PROVIDER_FAILURE_COOLDOWN: Duration = Duration::from_secs(60);
const ANTHROPIC_DEFAULT_MAX_TOKENS: u64 = 8_192;
/// Headroom added on top of an Anthropic `thinking.budget_tokens` budget so
/// `max_tokens` always has room for the visible answer, not just the thinking.
/// Large `create_report(body_html)` JSON tool calls must never truncate after
/// the thinking block, so the room left for output stays >= the `medium`
/// budget (4096 + 12288 = 16384 total).
const ANTHROPIC_THINKING_HEADROOM_TOKENS: u64 = 12_288;
const OCX_PROXY_DEFAULT_BASE_URL: &str = "http://127.0.0.1:8080/v1";
const OLLAMA_DEFAULT_BASE_URL: &str = "http://127.0.0.1:11434";

/// Canonical endpoint table for OpenAI-compatible providers. Every base URL
/// matches the Bun provider catalog (`hubbot_auth.ts`) byte for byte so both
/// runtimes route to the same upstream when a config omits `base_url`.
const OPENAI_COMPAT_DEFAULT_BASE_URLS: &[(&str, &str)] = &[
    ("openai", "https://api.openai.com/v1"),
    ("zai", "https://api.z.ai/api/coding/paas/v4"),
    (
        "zhipu-bigmodel",
        "https://open.bigmodel.cn/api/coding/paas/v4",
    ),
    ("xai", "https://api.x.ai/v1"),
    ("deepseek", "https://api.deepseek.com"),
    ("moonshot", "https://api.moonshot.ai/v1"),
    ("kimi-coding", "https://api.kimi.com/coding/v1"),
    (
        "qwen-cloud",
        "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
    ),
    ("minimax", "https://api.minimax.io/v1"),
    ("groq", "https://api.groq.com/openai/v1"),
    ("cerebras", "https://api.cerebras.ai/v1"),
    ("openrouter", "https://openrouter.ai/api/v1"),
];

fn openai_compat_default_base_url(provider: &str) -> Option<&'static str> {
    OPENAI_COMPAT_DEFAULT_BASE_URLS
        .iter()
        .find_map(|(id, base_url)| (*id == provider).then_some(*base_url))
}

/// Role of one chat message passed into a completion turn.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum LlmRole {
    System,
    User,
    Assistant,
    Tool,
}

/// One normalized tool execution result returned to the model.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct LlmToolResult {
    pub call_id: String,
    pub tool_name: String,
    pub content: String,
    #[serde(default)]
    pub is_error: bool,
}

/// Provider-independent chat message passed into one completion turn.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct LlmMessage {
    pub role: LlmRole,
    pub content: String,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub tool_calls: Vec<LlmToolCall>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub tool_results: Vec<LlmToolResult>,
}

impl LlmMessage {
    pub fn system(content: impl Into<String>) -> Self {
        Self {
            role: LlmRole::System,
            content: content.into(),
            tool_calls: Vec::new(),
            tool_results: Vec::new(),
        }
    }

    pub fn user(content: impl Into<String>) -> Self {
        Self {
            role: LlmRole::User,
            content: content.into(),
            tool_calls: Vec::new(),
            tool_results: Vec::new(),
        }
    }

    pub fn assistant(content: impl Into<String>) -> Self {
        Self {
            role: LlmRole::Assistant,
            content: content.into(),
            tool_calls: Vec::new(),
            tool_results: Vec::new(),
        }
    }

    pub fn assistant_tool_calls(content: impl Into<String>, tool_calls: Vec<LlmToolCall>) -> Self {
        Self {
            role: LlmRole::Assistant,
            content: content.into(),
            tool_calls,
            tool_results: Vec::new(),
        }
    }

    pub fn tool_results(tool_results: Vec<LlmToolResult>) -> Self {
        Self {
            role: LlmRole::Tool,
            content: String::new(),
            tool_calls: Vec::new(),
            tool_results,
        }
    }

    fn to_rig(&self) -> Message {
        match self.role {
            LlmRole::System => Message::system(self.content.clone()),
            LlmRole::User => Message::user(self.content.clone()),
            LlmRole::Assistant => {
                if self.tool_calls.is_empty() {
                    Message::assistant(self.content.clone())
                } else {
                    let mut parts = Vec::with_capacity(self.tool_calls.len() + 1);
                    if !self.content.trim().is_empty() {
                        parts.push(AssistantContent::text(self.content.clone()));
                    }
                    for call in &self.tool_calls {
                        let name = ToolName::new(call.name.clone()).unwrap_or_else(|_| {
                            ToolName::new("unknown_tool").expect("nonempty fallback tool name")
                        });
                        let function = ToolFunction::new(name, call.arguments.clone());
                        parts.push(AssistantContent::ToolCall(ToolCall::from_wire(
                            call.id.clone(),
                            function,
                        )));
                    }
                    Message::Assistant(AssistantMessage::new(parts))
                }
            }
            LlmRole::Tool => {
                if self.tool_results.is_empty() {
                    return Message::user(self.content.clone());
                }
                let results = self
                    .tool_results
                    .iter()
                    .map(|result| {
                        let name = ToolName::new(result.tool_name.clone()).unwrap_or_else(|_| {
                            ToolName::new("unknown_tool").expect("nonempty fallback tool name")
                        });
                        ToolResult {
                            call: CallId::from_wire(result.call_id.clone()),
                            name,
                            content: vec![ToolResultContent::text(result.content.clone())],
                            is_error: result.is_error,
                        }
                    })
                    .collect::<Vec<_>>();
                Message::tool_results(results)
            }
        }
    }
}

/// Host-side tool schema offered to the model.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct LlmToolDef {
    pub name: String,
    pub description: String,
    pub parameters: Value,
}

/// One normalized tool call requested by the model.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct LlmToolCall {
    pub id: String,
    pub name: String,
    pub arguments: Value,
}

/// Normalized completion response. `tool_calls` preserves every parallel
/// call in provider order rather than collapsing the turn to one call.
#[derive(Clone, Debug, PartialEq)]
pub struct LlmTurnResponse {
    pub text: String,
    pub tool_calls: Vec<LlmToolCall>,
    pub input_tokens: Option<u64>,
    pub output_tokens: Option<u64>,
    pub total_tokens: Option<u64>,
    /// The part of `input_tokens` read from a provider-managed prompt cache
    /// (`cache_read_input_tokens` / `cached_tokens` / `cachedContentTokenCount`).
    pub cached_tokens: Option<u64>,
    pub truncated: bool,
    pub provider: String,
    pub model: String,
    pub raw: Value,
}

/// Canonical usage receipt attached to routine and job execution records.
///
/// `cost_usd` is intentionally always serialized: JSON `null` is the explicit
/// wire representation of an unknown cost, distinct from a valid free run whose
/// known cost is exactly zero dollars.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct UsageReceipt {
    pub input_tokens: Option<u64>,
    pub output_tokens: Option<u64>,
    pub total_tokens: Option<u64>,
    pub tool_calls: u32,
    pub duration_ms: u64,
    pub provider: Option<String>,
    pub model: Option<String>,
    pub cost_usd: Option<f64>,
    pub cost_status: String,
    /// Summed prompt-cache reads across rounds when every round reported one.
    /// Deliberately not a dedicated SQLite `hubbot_jobs` column: durable jobs
    /// persist it inside `trace_json` on [`TurnTrace`] instead.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cached_tokens: Option<u64>,
}

/// One provider round's raw usage facts before cross-round normalization.
/// Current providers do not supply USD cost, so normal LLM calls leave both
/// cost fields empty and therefore normalize to an explicit unknown cost.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct UsageRound {
    pub input_tokens: Option<u64>,
    pub output_tokens: Option<u64>,
    pub total_tokens: Option<u64>,
    pub cached_tokens: Option<u64>,
    pub provider: Option<String>,
    pub model: Option<String>,
    pub cost_status: Option<String>,
    pub cost_usd: Option<f64>,
}

impl UsageRound {
    pub fn from_response(response: &LlmTurnResponse) -> Self {
        Self {
            input_tokens: response.input_tokens,
            output_tokens: response.output_tokens,
            total_tokens: response.total_tokens,
            cached_tokens: response.cached_tokens,
            provider: Some(response.provider.clone()),
            model: Some(response.model.clone()),
            cost_status: None,
            cost_usd: None,
        }
    }
}

/// Normalize one supplied cost pair. A dollar amount is valid only when the
/// producer explicitly marks it `known` and the value is finite and nonnegative;
/// every missing, negative, NaN/infinite, or contradictory pair becomes the
/// explicit unknown representation.
pub fn normalize_cost_pair(
    cost_status: Option<&str>,
    cost_usd: Option<f64>,
) -> (String, Option<f64>) {
    if cost_status.map(str::trim) == Some("known")
        && cost_usd.is_some_and(|value| value.is_finite() && value >= 0.0)
    {
        ("known".to_owned(), cost_usd)
    } else {
        ("unknown".to_owned(), None)
    }
}

/// Normalize the cost pair embedded in a receipt without altering token,
/// duration, provider, model, or tool-count facts.
pub fn normalize_usage_receipt(mut receipt: UsageReceipt) -> UsageReceipt {
    let (cost_status, cost_usd) =
        normalize_cost_pair(Some(receipt.cost_status.as_str()), receipt.cost_usd);
    receipt.cost_status = cost_status;
    receipt.cost_usd = cost_usd;
    receipt
}

/// Cross-round usage accumulator. It deliberately keeps only checked exact
/// sums: if any round leaves a token component unknown, the corresponding
/// run-level total is unknown instead of an incomplete sum masquerading as a
/// complete total.
#[derive(Debug, Clone)]
pub struct UsageAccumulator {
    rounds: u64,
    input_sum: u64,
    input_seen: bool,
    input_complete: bool,
    output_sum: u64,
    output_seen: bool,
    output_complete: bool,
    total_sum: u64,
    total_seen: bool,
    total_complete: bool,
    cached_sum: u64,
    cached_seen: bool,
    cached_complete: bool,
    tool_calls: u32,
    provider: Option<String>,
    model: Option<String>,
    cost_sum: f64,
    all_costs_known: bool,
}

impl Default for UsageAccumulator {
    fn default() -> Self {
        Self {
            rounds: 0,
            input_sum: 0,
            input_seen: false,
            input_complete: true,
            output_sum: 0,
            output_seen: false,
            output_complete: true,
            total_sum: 0,
            total_seen: false,
            total_complete: true,
            cached_sum: 0,
            cached_seen: false,
            cached_complete: true,
            tool_calls: 0,
            provider: None,
            model: None,
            cost_sum: 0.0,
            all_costs_known: true,
        }
    }
}

impl UsageAccumulator {
    fn accumulate_exact(sum: &mut u64, seen: &mut bool, complete: &mut bool, value: Option<u64>) {
        if let Some(value) = value {
            *seen = true;
            if let Some(next) = sum.checked_add(value) {
                *sum = next;
            } else {
                *complete = false;
            }
        } else {
            *complete = false;
        }
    }

    /// Add one completed provider round. The provider-declared total is used
    /// verbatim (including zero); input+output is only a fallback when the
    /// provider omitted the total and both components are present.
    pub fn record_round(&mut self, round: UsageRound) {
        self.rounds = self.rounds.saturating_add(1);
        Self::accumulate_exact(
            &mut self.input_sum,
            &mut self.input_seen,
            &mut self.input_complete,
            round.input_tokens,
        );
        Self::accumulate_exact(
            &mut self.output_sum,
            &mut self.output_seen,
            &mut self.output_complete,
            round.output_tokens,
        );
        let round_total =
            round
                .total_tokens
                .or_else(|| match (round.input_tokens, round.output_tokens) {
                    (Some(input), Some(output)) => input.checked_add(output),
                    _ => None,
                });
        Self::accumulate_exact(
            &mut self.total_sum,
            &mut self.total_seen,
            &mut self.total_complete,
            round_total,
        );
        // Prompt-cache reads are an optional usage fact: rounds that omit the
        // counter keep the run-level sum unknown rather than undercounting.
        Self::accumulate_exact(
            &mut self.cached_sum,
            &mut self.cached_seen,
            &mut self.cached_complete,
            round.cached_tokens,
        );
        if let Some(provider) = round
            .provider
            .map(|value| value.trim().to_owned())
            .filter(|value| !value.is_empty())
        {
            self.provider = Some(provider);
        }
        if let Some(model) = round
            .model
            .map(|value| value.trim().to_owned())
            .filter(|value| !value.is_empty())
        {
            self.model = Some(model);
        }

        let (cost_status, cost_usd) =
            normalize_cost_pair(round.cost_status.as_deref(), round.cost_usd);
        if cost_status == "known"
            && let Some(cost) = cost_usd
        {
            self.cost_sum += cost;
        } else {
            self.all_costs_known = false;
        }
    }

    pub fn record_llm_response(&mut self, response: &LlmTurnResponse) {
        self.record_round(UsageRound::from_response(response));
    }

    /// Count individually executed tool calls. Parallel calls are therefore
    /// counted as parallel calls rather than collapsed into one tool round.
    pub fn record_tool_calls(&mut self, count: usize) {
        let count = u32::try_from(count).unwrap_or(u32::MAX);
        self.tool_calls = self.tool_calls.saturating_add(count);
    }

    /// Build the wire receipt after measuring the entire run exactly once.
    pub fn finish(&self, duration_ms: u64) -> UsageReceipt {
        let (cost_status, cost_usd) = if self.rounds > 0
            && self.all_costs_known
            && self.cost_sum.is_finite()
            && self.cost_sum >= 0.0
        {
            ("known".to_owned(), Some(self.cost_sum))
        } else {
            ("unknown".to_owned(), None)
        };
        normalize_usage_receipt(UsageReceipt {
            input_tokens: (self.input_seen && self.input_complete).then_some(self.input_sum),
            output_tokens: (self.output_seen && self.output_complete).then_some(self.output_sum),
            total_tokens: (self.total_seen && self.total_complete).then_some(self.total_sum),
            cached_tokens: (self.cached_seen && self.cached_complete).then_some(self.cached_sum),
            tool_calls: self.tool_calls,
            duration_ms,
            provider: self.provider.clone(),
            model: self.model.clone(),
            cost_usd,
            cost_status,
        })
    }
}

pub type SharedUsageAccumulator = Arc<Mutex<UsageAccumulator>>;

pub fn new_shared_usage_accumulator() -> SharedUsageAccumulator {
    Arc::new(Mutex::new(UsageAccumulator::default()))
}

pub fn lock_usage_accumulator(
    accumulator: &SharedUsageAccumulator,
) -> std::sync::MutexGuard<'_, UsageAccumulator> {
    accumulator
        .lock()
        .unwrap_or_else(|error| error.into_inner())
}

pub fn finish_shared_usage(accumulator: &SharedUsageAccumulator, duration_ms: u64) -> UsageReceipt {
    lock_usage_accumulator(accumulator).finish(duration_ms)
}

pub fn record_shared_llm_response(
    accumulator: &SharedUsageAccumulator,
    response: &LlmTurnResponse,
) {
    lock_usage_accumulator(accumulator).record_llm_response(response);
}

pub fn record_shared_tool_calls(accumulator: &SharedUsageAccumulator, count: usize) {
    lock_usage_accumulator(accumulator).record_tool_calls(count);
}

/// Hard cap on spans retained in one turn's timeline. Spans beyond the cap
/// are dropped while their kind counters still accumulate, so a very long
/// turn's `llm_calls`/`tool_calls`/`error_count` totals stay exact.
pub const TRACE_SPAN_CAP: usize = 64;
/// Char budget for a span summary (Unicode scalar values, never bytes).
const TRACE_SUMMARY_MAX_CHARS: usize = 280;
/// Char budget for optional span detail (Unicode scalar values, never bytes).
const TRACE_DETAIL_MAX_CHARS: usize = 1500;
const TRACE_GOAL_MAX_CHARS: usize = 160;
const TRACE_REASON_MAX_CHARS: usize = 140;
const TRACE_TARGET_PEER_MAX_CHARS: usize = 80;
const TRACE_SUBTASK_TITLE_MAX_CHARS: usize = 140;

/// One timeline entry in a turn's execution trace.
///
/// `kind` is `"llm"`, `"tool"`, `"wait"`, `"handoff"`, or `"error"`;
/// `status` is `"ok"`, `"running"`, or `"error"`. Clipping is char-based
/// so multi-byte Korean text is never sliced mid-codepoint.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct TraceSpan {
    pub id: String,
    pub kind: String,
    pub label: String,
    pub start_ms: u64,
    pub duration_ms: u64,
    pub status: String,
    pub summary: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub detail: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub purpose: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub reason: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub target_peer: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub subtask_title: Option<String>,
}

/// Muse-style step/waterfall trace for one HubBot turn (chat reply, routine
/// run, or background job). Serialized onto foreground turn responses, the
/// broker's internal post payload, and `hubbot_jobs.trace_json`.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct TurnTrace {
    pub version: u8,
    pub duration_ms: u64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cost_usd: Option<f64>,
    pub cost_status: String,
    pub input_tokens: u64,
    pub output_tokens: u64,
    pub total_tokens: u64,
    pub cached_tokens: u64,
    pub llm_calls: u32,
    pub tool_calls: u32,
    pub error_count: u32,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub provider: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub model: Option<String>,
    pub actor_label: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub goal: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub split_reason: Option<String>,
    pub spans: Vec<TraceSpan>,
}

impl TurnTrace {
    /// Current wire shape version.
    pub const VERSION: u8 = 1;

    /// Leave what was done and how long it took, and none of the words. For a
    /// turn that read from a connected service.
    pub(crate) fn drop_words(&mut self) {
        for span in &mut self.spans {
            span.summary.clear();
            span.detail = None;
            span.purpose = None;
            span.reason = None;
            span.subtask_title = None;
        }
        self.split_reason = None;
    }
}

/// Char-safe clip that never slices a UTF-8 multi-byte sequence.
fn clip_trace_chars(text: &str, max_chars: usize) -> String {
    if text.chars().count() <= max_chars {
        return text.to_owned();
    }
    text.chars().take(max_chars).collect()
}

fn clip_trace_inline_chars(text: &str, max_chars: usize) -> String {
    let normalized = text.split_whitespace().collect::<Vec<_>>().join(" ");
    clip_trace_chars(&normalized, max_chars)
}

fn optional_trace_inline(text: Option<&str>, max_chars: usize) -> Option<String> {
    let trimmed = text?.trim();
    (!trimmed.is_empty()).then(|| clip_trace_inline_chars(trimmed, max_chars))
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct TraceSpanEnrichment {
    pub purpose: Option<String>,
    pub reason: Option<String>,
    pub target_peer: Option<String>,
    pub subtask_title: Option<String>,
}

fn split_reason_from_spans(spans: &[TraceSpan]) -> Option<String> {
    let mut targets: Vec<String> = Vec::new();
    let mut subtask_count = 0_usize;
    for span in spans {
        if span
            .subtask_title
            .as_deref()
            .is_some_and(|value| !value.trim().is_empty())
        {
            subtask_count = subtask_count.saturating_add(1);
        }
        if let Some(target) = span
            .target_peer
            .as_deref()
            .map(str::trim)
            .filter(|value| !value.is_empty())
            && !targets.iter().any(|known| known == target)
        {
            targets.push(target.to_owned());
        }
    }
    if subtask_count == 0 && targets.is_empty() {
        return None;
    }
    let mut parts = Vec::new();
    if subtask_count == 1 {
        parts.push("1개 하위 업무 생성".to_owned());
    } else if subtask_count > 1 {
        parts.push(format!("{subtask_count}개 작업으로 분해"));
    }
    if !targets.is_empty() {
        parts.push(format!("{}에 위임", targets.join(", ")));
    }
    Some(clip_trace_inline_chars(
        &parts.join(" · "),
        TRACE_GOAL_MAX_CHARS,
    ))
}

/// Monotonic-origin span recorder for one turn.
///
/// Spans are recorded with caller-measured offsets relative to the
/// recorder's [`Instant::now()`] origin, so the timeline is immune to wall
/// clock jumps. Counters (`llm_calls`, `tool_calls`, `error_count`) count
/// every recorded span by kind/status even after the 64-span cap drops the
/// timeline entries themselves.
#[derive(Debug)]
pub struct TraceRecorder {
    origin: Instant,
    spans: Vec<TraceSpan>,
    llm_calls: u32,
    tool_calls: u32,
    error_count: u32,
    goal: Option<String>,
}

impl Default for TraceRecorder {
    fn default() -> Self {
        Self {
            origin: Instant::now(),
            spans: Vec::new(),
            llm_calls: 0,
            tool_calls: 0,
            error_count: 0,
            goal: None,
        }
    }
}

impl TraceRecorder {
    pub fn new() -> Self {
        Self::default()
    }

    /// Milliseconds elapsed since the recorder's origin.
    pub fn elapsed_ms(&self) -> u64 {
        u64::try_from(self.origin.elapsed().as_millis()).unwrap_or(u64::MAX)
    }

    pub fn set_goal(&mut self, goal: &str) {
        self.goal = optional_trace_inline(Some(goal), TRACE_GOAL_MAX_CHARS);
    }

    /// Append one span. `summary` is clipped to 280 chars and `detail` to
    /// 1500 chars using `.chars()`, so multi-byte Korean text is never
    /// byte-sliced. Spans past [`TRACE_SPAN_CAP`] are dropped while their
    /// kind counters still accumulate.
    #[allow(clippy::too_many_arguments)]
    pub fn record_span(
        &mut self,
        kind: &str,
        label: &str,
        start_ms: u64,
        duration_ms: u64,
        status: &str,
        summary: &str,
        detail: Option<&str>,
    ) {
        self.record_span_with_meta(
            kind,
            label,
            start_ms,
            duration_ms,
            status,
            summary,
            detail,
            None,
        );
    }

    #[allow(clippy::too_many_arguments)]
    pub fn record_span_with_meta(
        &mut self,
        kind: &str,
        label: &str,
        start_ms: u64,
        duration_ms: u64,
        status: &str,
        summary: &str,
        detail: Option<&str>,
        enrichment: Option<TraceSpanEnrichment>,
    ) {
        match kind {
            "llm" => self.llm_calls = self.llm_calls.saturating_add(1),
            "tool" => self.tool_calls = self.tool_calls.saturating_add(1),
            _ => {}
        }
        if status == "error" {
            self.error_count = self.error_count.saturating_add(1);
        }
        if self.spans.len() >= TRACE_SPAN_CAP {
            return;
        }
        let enrichment = enrichment.unwrap_or_default();
        let id = format!("s{}", self.spans.len() + 1);
        self.spans.push(TraceSpan {
            id,
            kind: kind.to_owned(),
            label: clip_trace_chars(label, TRACE_SUMMARY_MAX_CHARS),
            start_ms,
            duration_ms,
            status: status.to_owned(),
            summary: clip_trace_chars(summary, TRACE_SUMMARY_MAX_CHARS),
            detail: detail
                .filter(|value| !value.trim().is_empty())
                .map(|value| clip_trace_chars(value, TRACE_DETAIL_MAX_CHARS)),
            purpose: optional_trace_inline(enrichment.purpose.as_deref(), TRACE_SUMMARY_MAX_CHARS),
            reason: optional_trace_inline(enrichment.reason.as_deref(), TRACE_REASON_MAX_CHARS),
            target_peer: optional_trace_inline(
                enrichment.target_peer.as_deref(),
                TRACE_TARGET_PEER_MAX_CHARS,
            ),
            subtask_title: optional_trace_inline(
                enrichment.subtask_title.as_deref(),
                TRACE_SUBTASK_TITLE_MAX_CHARS,
            ),
        });
    }

    /// Build the wire trace. Token/cost/provider/model facts come from the
    /// usage receipt (unknown token components serialize as `0` here; the
    /// authoritative unknown marker stays on the receipt itself), while
    /// `llm_calls`, `error_count`, and (receipt-less) `tool_calls` come from
    /// the recorded span counters. Non-destructive: recording may continue
    /// afterwards.
    pub fn finish(&self, receipt: Option<&UsageReceipt>, actor_label: &str) -> TurnTrace {
        let cost_usd = receipt.and_then(|receipt| receipt.cost_usd);
        let cost_status = receipt
            .map(|receipt| receipt.cost_status.clone())
            .unwrap_or_else(|| "unknown".to_owned());
        TurnTrace {
            version: TurnTrace::VERSION,
            duration_ms: self.elapsed_ms(),
            cost_usd,
            cost_status,
            input_tokens: receipt
                .and_then(|receipt| receipt.input_tokens)
                .unwrap_or(0),
            output_tokens: receipt
                .and_then(|receipt| receipt.output_tokens)
                .unwrap_or(0),
            total_tokens: receipt
                .and_then(|receipt| receipt.total_tokens)
                .unwrap_or(0),
            cached_tokens: receipt
                .and_then(|receipt| receipt.cached_tokens)
                .unwrap_or(0),
            llm_calls: self.llm_calls,
            tool_calls: receipt
                .map(|receipt| receipt.tool_calls)
                .unwrap_or(self.tool_calls),
            error_count: self.error_count,
            provider: receipt.and_then(|receipt| receipt.provider.clone()),
            model: receipt.and_then(|receipt| receipt.model.clone()),
            actor_label: clip_trace_chars(actor_label, TRACE_SUMMARY_MAX_CHARS),
            goal: self.goal.clone(),
            split_reason: split_reason_from_spans(&self.spans),
            spans: self.spans.clone(),
        }
    }
}

/// Shared recorder handle, mirroring [`SharedUsageAccumulator`] so async
/// turn loops and concurrent tool tasks can append spans safely.
pub type SharedTraceRecorder = Arc<Mutex<TraceRecorder>>;

pub fn new_trace_recorder() -> SharedTraceRecorder {
    Arc::new(Mutex::new(TraceRecorder::new()))
}

pub fn lock_trace_recorder(
    recorder: &SharedTraceRecorder,
) -> std::sync::MutexGuard<'_, TraceRecorder> {
    recorder.lock().unwrap_or_else(|error| error.into_inner())
}

/// Milliseconds elapsed since the shared recorder's origin.
pub fn trace_elapsed_ms(recorder: &SharedTraceRecorder) -> u64 {
    lock_trace_recorder(recorder).elapsed_ms()
}

/// Finish the shared recorder into a wire trace. Non-destructive.
pub fn finish_shared_trace(
    recorder: &SharedTraceRecorder,
    receipt: Option<&UsageReceipt>,
    actor_label: &str,
) -> TurnTrace {
    lock_trace_recorder(recorder).finish(receipt, actor_label)
}

/// One automatic provider failover inside [`HubBotLlmClient::complete`].
/// Carries identifiers and the error variant only, never provider text.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct LlmFailoverEvent {
    pub from_provider: String,
    pub from_model: String,
    pub to_provider: String,
    pub to_model: String,
    pub error_kind: &'static str,
    /// `k >= 1` addresses `fallbacks[k - 1]`; see
    /// [`HubBotLlmClient::complete_single_attempt`].
    pub fallback_index: usize,
}

/// Receiver for failover events raised on the observing task.
pub type LlmFailoverObserver = Arc<dyn Fn(LlmFailoverEvent) + Send + Sync>;

tokio::task_local! {
    static LLM_FAILOVER_OBSERVER: LlmFailoverObserver;
}

/// Observe every failover raised while `future` runs. The observer is task
/// local: concurrent turns never see each other's events, and
/// [`HubBotLlmClient::complete`] keeps its signature.
pub async fn scope_failover_observer<F: std::future::Future>(
    observer: LlmFailoverObserver,
    future: F,
) -> F::Output {
    LLM_FAILOVER_OBSERVER.scope(observer, future).await
}

/// LLM construction, timeout, cancellation, transport, and decoding errors.
/// Provider/error text stored here is secret-redacted before it is exposed.
#[derive(Clone, Debug, PartialEq, Eq, Error)]
pub enum LlmError {
    #[error("unsupported HubBot LLM provider: {0}")]
    UnsupportedProvider(String),
    #[error("invalid HubBot LLM configuration: {0}")]
    InvalidConfig(String),
    #[error("at least one chat message is required")]
    EmptyMessages,
    #[error("LLM turn timed out after {milliseconds}ms")]
    Timeout { milliseconds: u64 },
    #[error("LLM turn was cancelled")]
    Cancelled,
    #[error("LLM provider error: {0}")]
    Provider(String),
}

/// Stable, secret-free error classifier for failover logging: only the
/// variant name reaches the log, never any provider message text.
fn llm_error_kind(error: &LlmError) -> &'static str {
    match error {
        LlmError::UnsupportedProvider(_) => "unsupported_provider",
        LlmError::InvalidConfig(_) => "invalid_config",
        LlmError::EmptyMessages => "empty_messages",
        LlmError::Timeout { .. } => "timeout",
        LlmError::Cancelled => "cancelled",
        LlmError::Provider(_) => "provider",
    }
}

/// Identifies one provider endpoint in the cooldown registry. All three
/// fields participate so an endpoint URL or model swap begins with a fresh
/// circuit rather than inheriting an unrelated provider's cooldown.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct ProviderCooldownKey {
    pub provider: String,
    pub model: String,
    pub base_url: String,
}

impl ProviderCooldownKey {
    pub fn new(
        provider: impl Into<String>,
        model: impl Into<String>,
        base_url: impl Into<String>,
    ) -> Self {
        Self {
            provider: provider.into(),
            model: model.into(),
            base_url: base_url.into(),
        }
    }
}

#[derive(Clone, Copy, Debug)]
struct CooldownEntry {
    until: Instant,
    error_kind: &'static str,
}

/// Engine-scoped, cheaply shareable circuit-breaker state for LLM providers.
/// The lock is never held across `.await`; each method is a short synchronous
/// map operation.
pub struct ProviderCooldownRegistry {
    duration: Duration,
    entries: Mutex<HashMap<ProviderCooldownKey, CooldownEntry>>,
}

impl ProviderCooldownRegistry {
    pub fn new(duration: Duration) -> Self {
        Self {
            duration,
            entries: Mutex::new(HashMap::new()),
        }
    }

    pub fn with_duration(duration: Duration) -> Self {
        Self::new(duration)
    }

    pub fn duration(&self) -> Duration {
        self.duration
    }

    /// Returns the recorded error kind when `key` is still cooled down at
    /// `now`, pruning an expired entry on observation.
    pub fn is_cooled_down(&self, key: &ProviderCooldownKey, now: Instant) -> Option<&'static str> {
        self.cooled_down_with_until(key, now)
            .map(|(error_kind, _)| error_kind)
    }

    pub(crate) fn cooled_down_with_until(
        &self,
        key: &ProviderCooldownKey,
        now: Instant,
    ) -> Option<(&'static str, Instant)> {
        let mut entries = self
            .entries
            .lock()
            .unwrap_or_else(|error| error.into_inner());
        match entries.get(key) {
            Some(entry) if now < entry.until => Some((entry.error_kind, entry.until)),
            Some(_) => {
                entries.remove(key);
                None
            }
            None => None,
        }
    }

    /// Records a provider failure. `Duration::ZERO` disables cooldown
    /// tracking entirely, keeping the exact legacy failover order.
    pub fn record_failure(
        &self,
        key: &ProviderCooldownKey,
        error_kind: &'static str,
        now: Instant,
    ) {
        if self.duration.is_zero() {
            return;
        }
        let until = now.checked_add(self.duration).unwrap_or(now);
        let mut entries = self
            .entries
            .lock()
            .unwrap_or_else(|error| error.into_inner());
        entries.insert(key.clone(), CooldownEntry { until, error_kind });
    }

    /// Clears cooldown for the provider that actually answered. Callers must
    /// only invoke this for the responding client, never for skipped ones.
    pub fn record_success(&self, key: &ProviderCooldownKey) {
        let mut entries = self
            .entries
            .lock()
            .unwrap_or_else(|error| error.into_inner());
        entries.remove(key);
    }
}

impl Default for ProviderCooldownRegistry {
    fn default() -> Self {
        Self::new(DEFAULT_PROVIDER_FAILURE_COOLDOWN)
    }
}

fn contains_ascii_word(haystack: &str, needle: &str) -> bool {
    if needle.is_empty() {
        return false;
    }
    haystack.match_indices(needle).any(|(start, matched)| {
        let end = start + matched.len();
        let before = haystack[..start].chars().next_back();
        let after = haystack[end..].chars().next();
        let word_char = |ch: Option<char>| {
            ch.is_some_and(|value| value.is_ascii_alphanumeric() || value == '_')
        };
        !word_char(before) && !word_char(after)
    })
}

/// Whether a provider error is a true prompt/context overflow rather than a
/// rate-limit, quota, timeout, or transport failure. HTTP 429/TPM text is
/// checked first so shared provider proxies cannot be misclassified merely
/// because their error envelope mentions the context window.
pub fn is_context_overflow_llm_error(error: &LlmError) -> bool {
    let LlmError::Provider(message) = error else {
        return false;
    };
    let lower = message.to_ascii_lowercase();
    let rate_limited = contains_ascii_word(&lower, "429")
        || lower.contains("rate limit")
        || lower.contains("rate_limit")
        || lower.contains("too many requests")
        || lower.contains("tokens per minute")
        || lower.contains("requests per minute")
        || contains_ascii_word(&lower, "tpm")
        || lower.contains("quota");
    if rate_limited {
        return false;
    }
    lower.contains("context_length_exceeded")
        || lower.contains("maximum context length")
        || lower.contains("prompt is too long")
        || lower.contains("prompt too long")
        || lower.contains("input is too long")
        || lower.contains("input token count exceeds")
        || lower.contains("context window")
        || lower.contains("context length")
        || lower.contains("http 413")
        || lower.contains("status 413")
        || lower.contains("error 413")
        || lower.contains("code: 413")
        || lower.contains("code 413")
}

fn contains_cooldown_status_code(lower: &str) -> bool {
    lower
        .split(|ch: char| !ch.is_ascii_alphanumeric())
        .any(|token| {
            if token == "408" || token == "529" {
                return true;
            }
            token.len() == 3
                && token.starts_with('5')
                && token.chars().all(|ch| ch.is_ascii_digit())
        })
}

/// Whether a failed provider attempt belongs in the cooldown circuit breaker.
/// Only provider availability/rate-limit/timeout/transport failures qualify;
/// client mistakes, prompt-specific overflow, cancellation, and unknown
/// `Provider` text must keep trying normally.
pub fn should_cooldown_error(error: &LlmError) -> bool {
    match error {
        LlmError::Timeout { .. } => true,
        LlmError::Cancelled
        | LlmError::UnsupportedProvider(_)
        | LlmError::InvalidConfig(_)
        | LlmError::EmptyMessages => false,
        LlmError::Provider(message) => should_cooldown_provider_message(message, error),
    }
}

fn should_cooldown_provider_message(message: &str, error: &LlmError) -> bool {
    let lower = message.to_ascii_lowercase();
    // Rate limits/quota win before context-overflow text so a shared proxy
    // envelope mentioning the context window on a 429 still cools down.
    let rate_limited = contains_ascii_word(&lower, "429")
        || lower.contains("rate limit")
        || lower.contains("rate_limit")
        || lower.contains("ratelimit")
        || lower.contains("too many requests")
        || lower.contains("tokens per minute")
        || lower.contains("requests per minute")
        || contains_ascii_word(&lower, "tpm")
        || contains_ascii_word(&lower, "rpm")
        || lower.contains("quota")
        || lower.contains("resource_exhausted")
        || lower.contains("resource exhausted")
        || lower.contains("throttl");
    if rate_limited {
        return true;
    }
    // Prompt/context overflow and reasoning-field rejections are request-specific
    // client errors: retrying the same request cannot heal them.
    if is_context_overflow_llm_error(error) || is_reasoning_rejection(error) {
        return false;
    }
    const AVAILABILITY_MARKERS: [&str; 26] = [
        "5xx",
        "overloaded",
        "overload",
        "capacity",
        "over capacity",
        "at capacity",
        "capacity exceeded",
        "service unavailable",
        "temporarily unavailable",
        "server unavailable",
        "internal server error",
        "server error",
        "bad gateway",
        "gateway timeout",
        "upstream timeout",
        "timed out",
        "timeout",
        "try again later",
        "retry later",
        "transport error",
        "network error",
        "connection reset",
        "connection refused",
        "connection closed",
        "connection error",
        "broken pipe",
    ];
    const TRANSPORT_MARKERS: [&str; 10] = [
        "econnreset",
        "econnrefused",
        "etimedout",
        "unexpected eof",
        "dns error",
        "dns resolution",
        "failed to connect",
        "connect error",
        "transport",
        "socket",
    ];
    contains_cooldown_status_code(&lower)
        || AVAILABILITY_MARKERS
            .iter()
            .any(|marker| lower.contains(marker))
        || TRANSPORT_MARKERS
            .iter()
            .any(|marker| lower.contains(marker))
        || lower.contains("network")
}

/// Whether a provider error looks like an HTTP 400/422-style rejection of the
/// `thinking` / `budget_tokens` / `reasoning_effort` request fields. The turn
/// path retries once without reasoning on matches so unsupported models never
/// fail hard; every other error keeps its original semantics.
pub fn is_reasoning_rejection(error: &LlmError) -> bool {
    let LlmError::Provider(message) = error else {
        return false;
    };
    let lower = message.to_ascii_lowercase();
    let mentions_reasoning = lower.contains("thinking")
        || lower.contains("budget_tokens")
        || lower.contains("reasoning_effort")
        || lower.contains("reasoning effort")
        || lower.contains("reasoning");
    if !mentions_reasoning {
        return false;
    }
    const REJECTION_MARKERS: [&str; 13] = [
        "400",
        "422",
        "bad request",
        "invalid",
        "unsupported",
        "unrecognized",
        "unknown",
        "not supported",
        "not allowed",
        "disallowed",
        "extra_forbidden",
        "extra inputs",
        "unexpected",
    ];
    REJECTION_MARKERS
        .iter()
        .any(|marker| lower.contains(marker))
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum ProviderKind {
    OpenAiCompatible,
    Anthropic,
    Gemini,
    Ollama,
}

type AnthropicReplayCache = Arc<Mutex<VecDeque<(Vec<String>, Vec<Value>)>>>;

/// Unified HubBot completion client backed by `rig-core` provider wires.
///
/// The credential is kept private, is never included in `Debug` output (this
/// type intentionally does not implement `Debug`), and is registered with a
/// [`SecretRedactor`] before any provider error is exposed.
pub struct HubBotLlmClient {
    provider: String,
    kind: ProviderKind,
    model: String,
    base_url: String,
    credential: String,
    timeout: Duration,
    streaming: bool,
    idle_timeout: Duration,
    redactor: Arc<SecretRedactor>,
    deferred_tools: Option<bool>,
    deferred_disabled: Arc<AtomicBool>,
    replay_cache: AnthropicReplayCache,
    reasoning: ReasoningEffort,
    /// Ordered automatic-failover clients (the `fallback_models` chain, or
    /// the legacy flat `fallback_*` tier), tried in order after the primary.
    fallbacks: Vec<HubBotLlmClient>,
    /// Shared provider failure cooldown state for this failover chain.
    cooldowns: Arc<ProviderCooldownRegistry>,
}

impl ReasoningEffort {
    /// Anthropic `thinking.budget_tokens` budget for this level (`None` when
    /// the level sends no explicit reasoning field). `xhigh` maps to the
    /// `max` budget because Anthropic has no extra-high tier.
    pub fn anthropic_budget_tokens(self) -> Option<u64> {
        match self {
            Self::Minimal | Self::Low => Some(1_024),
            Self::Medium => Some(4_096),
            Self::High => Some(8_192),
            Self::XHigh | Self::Max => Some(16_384),
            _ => None,
        }
    }

    /// OpenAI-compatible `reasoning_effort` wire word for this level
    /// (`None` when the level sends no explicit reasoning field). `max`
    /// clamps to `high`, the strongest effort the chat-completions wire
    /// accepts.
    pub fn openai_reasoning_effort(self) -> Option<&'static str> {
        match self {
            Self::Minimal => Some("minimal"),
            Self::Low => Some("low"),
            Self::Medium => Some("medium"),
            Self::High => Some("high"),
            Self::XHigh => Some("xhigh"),
            Self::Max => Some("high"),
            _ => None,
        }
    }

    /// Gemini `generationConfig.thinkingConfig.thinkingBudget` for this level
    /// (`None` when no `thinkingConfig` must be emitted). Flash/non-Pro models
    /// accept `off` as an explicit zero budget; Pro models omit `off` and
    /// `minimal` (mapped to the smallest 1024 budget). `auto` emits nothing.
    pub fn gemini_thinking_budget(self, model: &str) -> Option<u64> {
        let is_pro = model.to_lowercase().contains("pro");
        match self {
            Self::Auto => None,
            Self::Off if is_pro => None,
            Self::Off => Some(0),
            Self::Minimal if is_pro => Some(1_024),
            Self::Minimal => Some(512),
            Self::Low => Some(1_024),
            Self::Medium => Some(4_096),
            Self::High => Some(8_192),
            Self::XHigh | Self::Max => Some(16_384),
        }
    }
}

fn emit_failover_observer(
    from: &HubBotLlmClient,
    to: &HubBotLlmClient,
    error_kind: &'static str,
    fallback_index: usize,
) {
    let _ = LLM_FAILOVER_OBSERVER.try_with(|observer| {
        observer(LlmFailoverEvent {
            from_provider: from.provider.clone(),
            from_model: from.model.clone(),
            to_provider: to.provider.clone(),
            to_model: to.model.clone(),
            error_kind,
            fallback_index,
        })
    });
}

impl HubBotLlmClient {
    /// Construct a client from explicit provider settings.
    pub fn new(
        provider: impl AsRef<str>,
        model: impl Into<String>,
        base_url: impl Into<String>,
        credential: impl Into<String>,
        timeout: Duration,
    ) -> Result<Self, LlmError> {
        let provider = canonical_provider_id(provider.as_ref());
        let kind = match provider.as_str() {
            "openai" | "zai" | "zhipu-bigmodel" | "xai" | "deepseek" | "moonshot"
            | "kimi-coding" | "qwen-cloud" | "minimax" | "groq" | "cerebras" | "openrouter"
            | "ocx-proxy" | "codex-oauth" | "oauth-bearer" | "opencode" | "openai-compat" => {
                ProviderKind::OpenAiCompatible
            }
            "anthropic" | "anthropic-compat" => ProviderKind::Anthropic,
            "gemini" => ProviderKind::Gemini,
            "ollama" => ProviderKind::Ollama,
            "" | "none" => return Err(LlmError::UnsupportedProvider("none".to_owned())),
            _ => return Err(LlmError::UnsupportedProvider(provider)),
        };
        let mut model = model.into();
        if model.trim().is_empty() && provider == "opencode" {
            model = OPENCODE_DEFAULT_FREE_LLM_MODEL.to_owned();
        }
        if model.trim().is_empty() {
            return Err(LlmError::InvalidConfig(
                "model must not be empty".to_owned(),
            ));
        }
        let mut base_url = base_url.into().trim().trim_end_matches('/').to_owned();
        if base_url.is_empty() && provider == "ocx-proxy" {
            base_url = OCX_PROXY_DEFAULT_BASE_URL.to_owned();
        }
        if base_url.is_empty() && provider == "ollama" {
            base_url = OLLAMA_DEFAULT_BASE_URL.to_owned();
        }
        if base_url.is_empty() && provider == "opencode" {
            base_url = OPENCODE_DEFAULT_BASE_URL.to_owned();
        }
        if base_url.is_empty()
            && let Some(default_base_url) = openai_compat_default_base_url(&provider)
        {
            base_url = default_base_url.to_owned();
        }
        let credential = credential.into();
        let requires_credential = matches!(
            provider.as_str(),
            "openai"
                | "zai"
                | "zhipu-bigmodel"
                | "xai"
                | "deepseek"
                | "moonshot"
                | "kimi-coding"
                | "qwen-cloud"
                | "minimax"
                | "groq"
                | "cerebras"
                | "openrouter"
                | "anthropic"
                | "gemini"
                | "codex-oauth"
                | "oauth-bearer"
        ) || (provider == "anthropic-compat"
            && !credential.trim().is_empty())
            || (provider == "opencode" && !is_opencode_free_model(&model));
        if requires_credential && credential.trim().is_empty() {
            return Err(LlmError::InvalidConfig(format!(
                "{provider} requires a nonempty API key or OAuth token"
            )));
        }
        if provider == "codex-oauth" && base_url.is_empty() {
            return Err(LlmError::InvalidConfig(
                "codex-oauth requires an explicit custom base_url".to_owned(),
            ));
        }
        // `openai-compat` has no default endpoint: never silently fall back to
        // OpenAI's public API when the custom base_url is missing/blank.
        if provider == "openai-compat" && base_url.is_empty() {
            return Err(LlmError::InvalidConfig(
                "openai-compat requires an explicit custom base_url".to_owned(),
            ));
        }
        let redactor = Arc::new(SecretRedactor::new([credential.clone()]));
        Ok(Self {
            provider,
            kind,
            model,
            base_url,
            credential,
            timeout,
            streaming: false,
            idle_timeout: DEFAULT_STREAM_IDLE_TIMEOUT,
            redactor,
            deferred_tools: None,
            deferred_disabled: Arc::new(AtomicBool::new(false)),
            replay_cache: Arc::new(Mutex::new(VecDeque::new())),
            reasoning: ReasoningEffort::Auto,
            fallbacks: Vec::new(),
            cooldowns: Arc::new(ProviderCooldownRegistry::default()),
        })
    }

    fn shared_anthropic_http_client() -> &'static reqwest::Client {
        static CLIENT: std::sync::OnceLock<reqwest::Client> = std::sync::OnceLock::new();
        CLIENT.get_or_init(reqwest::Client::new)
    }

    /// Construct from Bun-compatible HubBot configuration.
    pub fn from_config(config: &HubBotConfig) -> Result<Self, LlmError> {
        // Warm rig-reqwest (v0.13), reqwest (v0.12), and rig-core's embedded
        // models.dev catalog OnceLock before any turn deadline starts (in
        // debug builds parsing the catalog + loading system trust stores can
        // take ~100ms on the first call). Zero network I/O; O(1) thereafter.
        let _ = rig_core::catalog::Catalog::builtin();
        let _ = AnthropicConfig::new(String::new()).client();
        let _ = Self::shared_anthropic_http_client();
        let credential = if config.auth_type.eq_ignore_ascii_case("oauth")
            || config.auth_type.eq_ignore_ascii_case("subscription")
        {
            config.oauth_token.clone()
        } else {
            config.api_key.clone()
        };
        let credential = if credential.trim().is_empty() {
            if config.api_key.trim().is_empty() {
                config.oauth_token.clone()
            } else {
                config.api_key.clone()
            }
        } else {
            credential
        };
        let primary_provider = config.canonical_provider();
        let client = Self::new(
            primary_provider.clone(),
            config.model.clone(),
            config.base_url.clone(),
            credential,
            env_secs(ENV_TIMEOUT_SECS).unwrap_or(DEFAULT_NON_STREAM_TIMEOUT),
        )?
        .with_streaming(streaming_from_env_and_endpoint(
            &primary_provider,
            &config.base_url,
        ))
        .with_idle_timeout(env_secs(ENV_IDLE_TIMEOUT_SECS).unwrap_or(DEFAULT_STREAM_IDLE_TIMEOUT))
        .with_reasoning_effort(config.effective_reasoning_effort());
        // The optional failover chain fails open: a misconfigured fallback
        // entry never blocks the primary brain or the remaining entries.
        let fallbacks = Self::fallback_clients_from_config(config, &client);
        Ok(client.with_fallbacks(fallbacks))
    }

    /// Build the ordered automatic-failover clients from
    /// [`HubBotConfig::effective_fallback_chain`] (the `fallback_models`
    /// chain, or the legacy flat `fallback_*` tier). Entries are kept in
    /// order; an entry whose canonical provider+model pair duplicates the
    /// primary or an earlier built fallback is skipped, and a misconfigured
    /// entry is skipped with a secret-free warning (fail-open) so the
    /// remaining entries still run. A blank entry key inherits the primary
    /// credential only within the same provider; a keyless OpenCode free
    /// model runs with its optional Bearer wire, so it needs no key at all.
    fn fallback_clients_from_config(config: &HubBotConfig, primary: &Self) -> Vec<Self> {
        let mut seen = vec![(primary.provider.clone(), primary.model.trim().to_owned())];
        let mut clients = Vec::new();
        for entry in config.effective_fallback_chain() {
            let fallback_provider = canonical_provider_id(&entry.provider);
            let pair = (fallback_provider.clone(), entry.model.clone());
            if seen.contains(&pair) {
                continue;
            }
            let base_url = entry
                .base_url
                .as_deref()
                .unwrap_or_default()
                .trim_end_matches('/')
                .to_owned();
            let credential = match entry.api_key {
                Some(key) => key,
                None if credentials_match_target(
                    &primary.provider,
                    &primary.base_url,
                    &fallback_provider,
                    &base_url,
                ) =>
                {
                    primary.credential.clone()
                }
                None => String::new(),
            };
            match Self::new(
                fallback_provider.clone(),
                entry.model.clone(),
                base_url.clone(),
                credential,
                primary.timeout,
            ) {
                Ok(client) => {
                    seen.push(pair);
                    clients.push(
                        client
                            .with_streaming(streaming_from_env_and_endpoint(
                                &fallback_provider,
                                &base_url,
                            ))
                            .with_idle_timeout(primary.idle_timeout)
                            .with_reasoning_effort(config.effective_reasoning_effort()),
                    );
                }
                Err(error) => {
                    tracing::warn!(
                        fallback_provider = %fallback_provider,
                        fallback_model = %entry.model,
                        error = %error,
                        "fallback LLM config entry invalid; skipping it in the failover chain"
                    );
                }
            }
        }
        clients
    }

    /// Override the per-turn (non-streaming) timeout. `Duration::ZERO`
    /// disables the wall-clock cutoff entirely (unlimited).
    pub fn with_timeout(mut self, timeout: Duration) -> Self {
        self.timeout = timeout;
        self
    }

    /// Enable or disable SSE streaming completions.
    pub fn with_streaming(mut self, streaming: bool) -> Self {
        self.streaming = streaming;
        self
    }

    /// Explicitly enable or disable Anthropic deferred tool loading. This
    /// deterministic override takes precedence over `HUBBOT_DEFERRED_TOOLS`.
    pub fn with_deferred_tools(mut self, enabled: bool) -> Self {
        self.deferred_tools = Some(enabled);
        self
    }

    /// Override the per-chunk streaming idle timeout. `Duration::ZERO`
    /// disables the idle cutoff entirely (unlimited).
    pub fn with_idle_timeout(mut self, idle_timeout: Duration) -> Self {
        self.idle_timeout = idle_timeout;
        self
    }

    /// Set the normalized reasoning effort level carried into provider
    /// requests, those of the fallbacks already in the chain included. `Auto`
    /// (the default) sends no reasoning field at all.
    pub fn with_reasoning_effort(mut self, effort: ReasoningEffort) -> Self {
        self.reasoning = effort;
        self.fallbacks = std::mem::take(&mut self.fallbacks)
            .into_iter()
            .map(|fallback| fallback.with_reasoning_effort(effort))
            .collect();
        self
    }

    /// Append one automatic-failover client to the end of the chain used by
    /// [`Self::complete`] when earlier attempts fail with a non-cancellation
    /// error. `None` leaves the chain unchanged.
    pub fn with_fallback(mut self, fallback: Option<HubBotLlmClient>) -> Self {
        self.fallbacks.extend(fallback);
        let registry = Arc::clone(&self.cooldowns);
        for fallback in &mut self.fallbacks {
            fallback.attach_cooldown_registry(&registry);
        }
        self
    }

    /// Replace the ordered automatic-failover chain used by
    /// [`Self::complete`].
    pub fn with_fallbacks(mut self, fallbacks: Vec<HubBotLlmClient>) -> Self {
        self.fallbacks = fallbacks;
        let registry = Arc::clone(&self.cooldowns);
        for fallback in &mut self.fallbacks {
            fallback.attach_cooldown_registry(&registry);
        }
        self
    }

    /// Attach a shared cooldown registry to this client and recursively to
    /// every fallback in its chain, independent of builder call order.
    pub fn with_cooldown_registry(mut self, registry: Arc<ProviderCooldownRegistry>) -> Self {
        self.attach_cooldown_registry(&registry);
        self
    }

    fn attach_cooldown_registry(&mut self, registry: &Arc<ProviderCooldownRegistry>) {
        self.cooldowns = Arc::clone(registry);
        for fallback in &mut self.fallbacks {
            fallback.attach_cooldown_registry(registry);
        }
    }

    fn cooldown_key(&self) -> ProviderCooldownKey {
        ProviderCooldownKey {
            provider: self.provider.clone(),
            model: self.model.clone(),
            base_url: self.base_url.clone(),
        }
    }

    /// Shared cooldown registry attached to this client's failover chain.
    pub fn cooldown_registry(&self) -> Arc<ProviderCooldownRegistry> {
        Arc::clone(&self.cooldowns)
    }

    /// Whether at least one automatic-failover client is configured.
    pub fn has_fallback(&self) -> bool {
        !self.fallbacks.is_empty()
    }

    /// Number of automatic-failover clients in the chain.
    pub fn fallback_count(&self) -> usize {
        self.fallbacks.len()
    }

    /// The configured reasoning effort level.
    pub fn reasoning_effort(&self) -> ReasoningEffort {
        self.reasoning
    }

    /// The canonical provider id.
    pub fn provider(&self) -> &str {
        &self.provider
    }

    /// The configured model identifier.
    pub fn model(&self) -> &str {
        &self.model
    }

    /// The resolved endpoint base URL (after provider defaults).
    pub fn base_url(&self) -> &str {
        &self.base_url
    }

    /// Run one completion turn, streaming or not depending on
    /// configuration. Streaming turns apply a per-chunk idle timeout (every
    /// received chunk resets it, so an actively thinking/streaming model is
    /// never cut off by a wall clock); non-streaming turns apply the
    /// configured total timeout, or none at all when it is zero. Dropping
    /// the provider future on cancellation aborts the underlying HTTP
    /// request; each call takes its own [`CancellationToken`], so
    /// independent work sessions never share a cancellation lifecycle
    /// accidentally.
    /// The configured model id, used for trace span labels.
    pub fn model_name(&self) -> &str {
        &self.model
    }

    pub async fn complete(
        &self,
        messages: &[LlmMessage],
        tools: &[LlmToolDef],
        max_tokens: Option<u64>,
        cancellation: CancellationToken,
    ) -> Result<LlmTurnResponse, LlmError> {
        if cancellation.is_cancelled() {
            return Err(LlmError::Cancelled);
        }
        // Single-provider clients keep their exact legacy behavior and never
        // spend time recording or querying cooldown state.
        if self.fallbacks.is_empty() {
            return match self
                .complete_once(messages, tools, max_tokens, &cancellation)
                .await
            {
                Ok(response) => Ok(response),
                // A cancelled turn is a client decision, never a provider
                // failure: it must never trigger the failover chain.
                Err(LlmError::Cancelled) => Err(LlmError::Cancelled),
                Err(error) => Err(error),
            };
        }
        let chain: Vec<&HubBotLlmClient> =
            std::iter::once(self).chain(self.fallbacks.iter()).collect();
        let now = Instant::now();
        let mut active: Vec<usize> = Vec::with_capacity(chain.len());
        let mut cooled: Vec<(Instant, usize, &'static str)> = Vec::new();
        for (index, client) in chain.iter().enumerate() {
            match self
                .cooldowns
                .cooled_down_with_until(&client.cooldown_key(), now)
            {
                Some((error_kind, until)) => cooled.push((until, index, error_kind)),
                None => active.push(index),
            }
        }
        // Half-open probes run earliest-expiry first, with chain order as the
        // deterministic tie-breaker.
        cooled.sort_by_key(|(until, index, _)| (*until, *index));
        let mut failures: Vec<Option<LlmError>> = vec![None; chain.len()];
        let mut last_failure: Option<LlmError> = None;
        let mut last_source: Option<(usize, &'static str)> = None;

        // Phase 1: active/healthy providers in chain order.
        for (position, &index) in active.iter().enumerate() {
            let client = chain[index];
            if position == 0 && index != 0 {
                let primary = chain[0];
                let recorded_kind = cooled
                    .iter()
                    .find(|(_, cooled_index, _)| *cooled_index == 0)
                    .map(|(_, _, error_kind)| *error_kind)
                    .unwrap_or("provider");
                tracing::info!(
                    provider = %primary.provider,
                    model = %primary.model,
                    fallback_provider = %client.provider,
                    fallback_model = %client.model,
                    fallback_index = index,
                    error_kind = recorded_kind,
                    "skipping cooled-down primary LLM provider; routing directly to fallback"
                );
                emit_failover_observer(primary, client, recorded_kind, index);
            } else if let Some((previous_index, previous_kind)) = last_source
                && previous_index != index
            {
                let previous = chain[previous_index];
                tracing::warn!(
                    provider = %previous.provider,
                    model = %previous.model,
                    fallback_index = index,
                    fallback_provider = %client.provider,
                    fallback_model = %client.model,
                    error_kind = previous_kind,
                    "LLM completion failed; failing over to the next fallback provider"
                );
                emit_failover_observer(previous, client, previous_kind, index);
            }
            match client
                .complete_once(messages, tools, max_tokens, &cancellation)
                .await
            {
                Ok(response) => {
                    // Only the provider that actually answered clears its own
                    // cooldown; skipped providers keep theirs untouched.
                    self.cooldowns.record_success(&client.cooldown_key());
                    return Ok(response);
                }
                Err(LlmError::Cancelled) => return Err(LlmError::Cancelled),
                Err(error) => {
                    let error_kind = llm_error_kind(&error);
                    if should_cooldown_error(&error) {
                        self.cooldowns.record_failure(
                            &client.cooldown_key(),
                            error_kind,
                            Instant::now(),
                        );
                    }
                    failures[index] = Some(error.clone());
                    last_failure = Some(error);
                    last_source = Some((index, error_kind));
                }
            }
        }

        // Phase 2: fail-open half-open probe of providers that were already
        // cooled down when this completion started. Never fail closed merely
        // because every provider in the chain is cooled down.
        for (probe_position, (_, index, recorded_kind)) in cooled.into_iter().enumerate() {
            let client = chain[index];
            match last_source {
                Some((previous_index, previous_kind)) if previous_index != index => {
                    let previous = chain[previous_index];
                    tracing::warn!(
                        provider = %previous.provider,
                        model = %previous.model,
                        fallback_index = index,
                        fallback_provider = %client.provider,
                        fallback_model = %client.model,
                        error_kind = previous_kind,
                        "LLM completion failed; probing a cooled-down provider (fail-open)"
                    );
                    emit_failover_observer(previous, client, previous_kind, index);
                }
                None => {
                    if probe_position == 0 {
                        tracing::info!(
                            provider = %client.provider,
                            model = %client.model,
                            fallback_index = index,
                            error_kind = recorded_kind,
                            "all LLM providers are cooled down; probing earliest-expiry provider (fail-open)"
                        );
                    }
                    emit_failover_observer(chain[0], client, recorded_kind, index);
                }
                Some(_) => {}
            }
            match client
                .complete_once(messages, tools, max_tokens, &cancellation)
                .await
            {
                Ok(response) => {
                    self.cooldowns.record_success(&client.cooldown_key());
                    return Ok(response);
                }
                Err(LlmError::Cancelled) => return Err(LlmError::Cancelled),
                Err(error) => {
                    let error_kind = llm_error_kind(&error);
                    if should_cooldown_error(&error) {
                        self.cooldowns.record_failure(
                            &client.cooldown_key(),
                            error_kind,
                            Instant::now(),
                        );
                    }
                    failures[index] = Some(error.clone());
                    last_failure = Some(error);
                    last_source = Some((index, error_kind));
                }
            }
        }
        Err(self.combine_failover_errors(&failures, last_failure.as_ref()))
    }

    /// Run exactly one provider attempt without tools and without walking the
    /// failover chain. Index `0` (or `None`) is the primary and `k >= 1` is
    /// `fallbacks[k - 1]`; an out-of-range index falls back to the primary.
    pub async fn complete_single_attempt(
        &self,
        messages: &[LlmMessage],
        preferred_provider_index: Option<usize>,
        cancellation: Option<&CancellationToken>,
    ) -> Result<LlmTurnResponse, LlmError> {
        let client = preferred_provider_index
            .and_then(|index| index.checked_sub(1))
            .and_then(|index| self.fallbacks.get(index))
            .unwrap_or(self);
        let cancellation = cancellation.cloned().unwrap_or_default();
        client
            .complete_once(messages, &[], None, &cancellation)
            .await
    }

    /// Combine the primary failure with every fallback failure (in chain
    /// order) after the whole failover chain failed. A timeout from the actual
    /// last failed attempt in probe order keeps its identity (callers key
    /// retry handling off it); everything else collapses into one redacted
    /// provider error that names the primary failure kind and each fallback
    /// failure in chain order. Primary may have been tried in Phase 2, so it
    /// is read from the per-chain-index slots rather than assumed first.
    fn combine_failover_errors(
        &self,
        failures: &[Option<LlmError>],
        last_failure: Option<&LlmError>,
    ) -> LlmError {
        if let Some(last @ LlmError::Timeout { .. }) = last_failure {
            return last.clone();
        }
        let primary_kind = failures
            .first()
            .and_then(|failure| failure.as_ref())
            .map(llm_error_kind)
            .unwrap_or("provider");
        let summary = failures
            .iter()
            .skip(1)
            .enumerate()
            .map(|(index, failure)| {
                let client = &self.fallbacks[index];
                let error = failure
                    .as_ref()
                    .map(ToString::to_string)
                    .unwrap_or_else(|| "not attempted".to_owned());
                format!(
                    "#{} {}/{}: {error}",
                    index + 1,
                    client.provider,
                    client.model
                )
            })
            .collect::<Vec<_>>()
            .join("; ");
        self.redacted_provider_error(format!(
            "primary LLM ({}) and all {} fallback LLM completions failed: {summary}",
            primary_kind,
            self.fallbacks.len(),
        ))
    }

    /// One primary completion attempt (streaming/deferred dispatch), with no
    /// failover. [`Self::complete`] wraps this with the fallback chain.
    async fn complete_once(
        &self,
        messages: &[LlmMessage],
        tools: &[LlmToolDef],
        max_tokens: Option<u64>,
        cancellation: &CancellationToken,
    ) -> Result<LlmTurnResponse, LlmError> {
        if cancellation.is_cancelled() {
            return Err(LlmError::Cancelled);
        }
        if self.deferred_enabled(tools.len()) {
            return self
                .complete_deferred(messages, tools, max_tokens, cancellation.clone())
                .await;
        }
        self.complete_non_deferred(messages, tools, max_tokens, cancellation)
            .await
    }

    /// One rig-wired completion attempt, streaming or not depending on
    /// configuration. Streaming turns apply a per-chunk idle timeout (every
    /// received chunk resets it, so an actively thinking/streaming model is
    /// never cut off by a wall clock); non-streaming turns apply the
    /// configured total timeout, or none at all when it is zero.
    async fn attempt_non_streaming(
        &self,
        request: CompletionRequest,
        cancellation: &CancellationToken,
    ) -> Result<LlmTurnResponse, LlmError> {
        let call = self.call_provider(request);
        if self.timeout.is_zero() {
            let outcome = tokio::select! {
                biased;
                _ = cancellation.cancelled() => Err(LlmError::Cancelled),
                outcome = call => outcome
                    .map(|response| self.convert_response(response))
                    .map_err(|error| self.provider_error(error)),
            };
            return outcome;
        }
        let timeout = self.timeout;
        let result = tokio::select! {
            biased;
            _ = cancellation.cancelled() => Err(LlmError::Cancelled),
            outcome = tokio::time::timeout(timeout, call) => {
                match outcome {
                    Err(_) => Err(LlmError::Timeout { milliseconds: timeout.as_millis() as u64 }),
                    Ok(Err(error)) => Err(self.provider_error(error)),
                    Ok(Ok(response)) => Ok(self.convert_response(response)),
                }
            }
        };
        result
    }

    /// Non-deferred completion with the graceful reasoning fallback: when the
    /// provider rejects the `thinking` / `reasoning_effort` request field
    /// (HTTP 400/422 mentioning it), the turn retries exactly once without
    /// reasoning so unsupported models never fail hard.
    async fn complete_non_deferred(
        &self,
        messages: &[LlmMessage],
        tools: &[LlmToolDef],
        max_tokens: Option<u64>,
        cancellation: &CancellationToken,
    ) -> Result<LlmTurnResponse, LlmError> {
        let request = self.build_request(messages, tools, max_tokens, true)?;
        let used_reasoning = request.additional_params.is_some();
        let outcome = if self.streaming {
            self.call_provider_streaming(request, cancellation).await
        } else {
            self.attempt_non_streaming(request, cancellation).await
        };
        match outcome {
            Ok(response) => Ok(response),
            Err(error) if used_reasoning && is_reasoning_rejection(&error) => {
                tracing::warn!(
                    provider = %self.provider,
                    model = %self.model,
                    effort = %self.reasoning,
                    "provider rejected the reasoning request field; retrying once without reasoning"
                );
                let retry = self.build_request(messages, tools, max_tokens, false)?;
                if self.streaming {
                    self.call_provider_streaming(retry, cancellation).await
                } else {
                    self.attempt_non_streaming(retry, cancellation).await
                }
            }
            Err(error) => Err(error),
        }
    }

    fn build_request(
        &self,
        messages: &[LlmMessage],
        tools: &[LlmToolDef],
        max_tokens: Option<u64>,
        include_reasoning: bool,
    ) -> Result<CompletionRequest, LlmError> {
        if messages.is_empty() {
            return Err(LlmError::EmptyMessages);
        }
        let mut converted = messages.iter().map(LlmMessage::to_rig).collect::<Vec<_>>();
        let prompt = converted.pop().expect("nonempty messages");
        let mut request = CompletionRequest::new(prompt);
        if !converted.is_empty() {
            request = request.messages(converted);
        }
        if !tools.is_empty() {
            let definitions = tools
                .iter()
                .map(|tool| {
                    let name = ToolName::new(tool.name.clone()).map_err(|_| {
                        LlmError::InvalidConfig("tool names must not be empty".to_owned())
                    })?;
                    Ok(ToolDefinition::new(
                        name,
                        tool.description.clone(),
                        tool.parameters.clone(),
                    ))
                })
                .collect::<Result<Vec<_>, LlmError>>()?;
            request = request.tools(definitions);
        }
        let effective_max_tokens = match self.kind {
            ProviderKind::Anthropic => max_tokens.or(Some(ANTHROPIC_DEFAULT_MAX_TOKENS)),
            ProviderKind::OpenAiCompatible | ProviderKind::Gemini | ProviderKind::Ollama => {
                max_tokens
            }
        };
        // Reasoning knob (broker `reasoning_effort`): normalized levels map
        // onto the provider's own wire field. `auto` sends nothing, matching
        // pre-knob requests byte for byte.
        let mut reasoning_params = serde_json::Map::new();
        let mut gemini_thinking_budget: Option<u64> = None;
        if include_reasoning {
            match self.kind {
                ProviderKind::Gemini => {
                    // Gemini is gated only on `include_reasoning` (NOT
                    // `is_active`) so `Off` reaches Flash as `thinkingBudget: 0`.
                    if let Some(budget) = self.reasoning.gemini_thinking_budget(&self.model) {
                        gemini_thinking_budget = Some(budget);
                        reasoning_params.insert(
                            "generationConfig".to_owned(),
                            json!({"thinkingConfig": {"thinkingBudget": budget}}),
                        );
                    }
                }
                ProviderKind::Anthropic if self.reasoning.is_active() => {
                    if let Some(budget) = self.reasoning.anthropic_budget_tokens() {
                        reasoning_params.insert(
                            "thinking".to_owned(),
                            json!({"type": "enabled", "budget_tokens": budget}),
                        );
                    }
                }
                // rig speaks the OpenAI chat-completions wire for both kinds,
                // so both take the same `reasoning_effort` field. Custom
                // `openai-compat` gateways have an unknown wire, so the field
                // is never emitted for them.
                ProviderKind::OpenAiCompatible | ProviderKind::Ollama
                    if self.reasoning.is_active() =>
                {
                    if self.provider != "openai-compat"
                        && let Some(effort) = self.reasoning.openai_reasoning_effort()
                    {
                        reasoning_params.insert("reasoning_effort".to_owned(), json!(effort));
                    }
                }
                ProviderKind::Anthropic | ProviderKind::OpenAiCompatible | ProviderKind::Ollama => {
                }
            }
        }
        let effective_max_tokens = match self.kind {
            ProviderKind::Anthropic if include_reasoning && self.reasoning.is_active() => {
                let budget = self.reasoning.anthropic_budget_tokens();
                effective_max_tokens.map(|tokens| {
                    tokens.max(budget.unwrap_or(0) + ANTHROPIC_THINKING_HEADROOM_TOKENS)
                })
            }
            _ => effective_max_tokens,
        };
        let effective_max_tokens = match (self.kind, gemini_thinking_budget) {
            (ProviderKind::Gemini, Some(budget)) if budget > 0 => {
                effective_max_tokens.map(|tokens| tokens + budget)
            }
            _ => effective_max_tokens,
        };
        request = request.max_tokens(effective_max_tokens);
        if !reasoning_params.is_empty() {
            request.additional_params = Some(Value::Object(reasoning_params));
        }
        Ok(request)
    }

    async fn call_provider(
        &self,
        request: CompletionRequest,
    ) -> Result<CompletionResponse, ProviderError> {
        match self.kind {
            ProviderKind::OpenAiCompatible => {
                let dialect = if self.provider == "zai" {
                    &ZAI_CODING
                } else {
                    &OPENAI
                };
                let mut config = OpenAIConfig::with_key(dialect, self.credential.clone());
                if self.provider == "opencode" || self.provider == "openai-compat" {
                    // Free-tier OpenCode models and keyless custom endpoints run
                    // with an optional key: the Bearer header is sent only when
                    // one is configured, never as an empty header.
                    config = config.with_auth(Auth::OptionalBearer);
                }
                if !self.base_url.is_empty() {
                    config = config.with_base_url(self.base_url.clone());
                }
                config.client().chat(self.model.clone()).call(request).await
            }
            ProviderKind::Anthropic => {
                let mut config = AnthropicConfig::new(self.credential.clone());
                if !self.base_url.is_empty() {
                    config = config.with_base_url(&self.base_url);
                }
                config
                    .client()
                    .completion(self.model.clone())
                    .call(request)
                    .await
            }
            ProviderKind::Gemini => {
                let mut config = GeminiConfig::new(self.credential.clone());
                if !self.base_url.is_empty() {
                    config = config.with_base_url(self.base_url.clone());
                }
                config
                    .client()
                    .completion(self.model.clone())
                    .call(request)
                    .await
            }
            ProviderKind::Ollama => {
                let mut config = OllamaConfig::new();
                if !self.base_url.is_empty() {
                    config = config.with_base_url(ollama_root_url(&self.base_url));
                }
                if !self.credential.trim().is_empty() {
                    config = config.with_api_key(self.credential.clone());
                }
                config
                    .client()
                    .completion(self.model.clone())
                    .call(request)
                    .await
            }
        }
    }

    /// Streamed completion loop: each received chunk resets the idle timer,
    /// so there is no wall-clock limit while the model is actively
    /// streaming. A stall longer than `idle_timeout` (when nonzero) fails
    /// with [`LlmError::Timeout`]; cancellation aborts mid-stream.
    async fn call_provider_streaming(
        &self,
        request: CompletionRequest,
        cancellation: &CancellationToken,
    ) -> Result<LlmTurnResponse, LlmError> {
        let mut stream = self.open_provider_stream(request)?;
        loop {
            let next = if self.idle_timeout.is_zero() {
                tokio::select! {
                    biased;
                    _ = cancellation.cancelled() => return Err(LlmError::Cancelled),
                    item = stream.next() => item,
                }
            } else {
                let idle_timeout = self.idle_timeout;
                tokio::select! {
                    biased;
                    _ = cancellation.cancelled() => return Err(LlmError::Cancelled),
                    outcome = tokio::time::timeout(idle_timeout, stream.next()) => {
                        match outcome {
                            Ok(item) => item,
                            Err(_) => {
                                return Err(LlmError::Timeout {
                                    milliseconds: idle_timeout.as_millis() as u64,
                                })
                            }
                        }
                    }
                }
            };
            match next {
                // End of stream: fold the streamed reply into a response.
                None => break,
                // Any chunk (text, reasoning, usage event, …) resets the timer
                // simply by arriving: the next loop iteration re-arms it.
                Some(Ok(_item)) => continue,
                Some(Err(error)) => return Err(self.provider_error(error)),
            }
        }
        let response = stream
            .finish()
            .await
            .map_err(|error| self.provider_error(error))?;
        Ok(self.convert_response(response))
    }

    /// Open a provider stream. `Model::stream` returns its initial error
    /// synchronously; later failures arrive in-band as the stream's last
    /// item.
    fn open_provider_stream(
        &self,
        request: CompletionRequest,
    ) -> Result<CompletionStream, LlmError> {
        match self.kind {
            ProviderKind::OpenAiCompatible => {
                let dialect = if self.provider == "zai" {
                    &ZAI_CODING
                } else {
                    &OPENAI
                };
                let mut config = OpenAIConfig::with_key(dialect, self.credential.clone());
                if self.provider == "opencode" || self.provider == "openai-compat" {
                    // Free-tier OpenCode models and keyless custom endpoints run
                    // with an optional key: the Bearer header is sent only when
                    // one is configured, never as an empty header.
                    config = config.with_auth(Auth::OptionalBearer);
                }
                if !self.base_url.is_empty() {
                    config = config.with_base_url(self.base_url.clone());
                }
                config
                    .client()
                    .chat(self.model.clone())
                    .stream(request)
                    .map_err(|error| self.provider_error(error))
            }
            ProviderKind::Anthropic => {
                let mut config = AnthropicConfig::new(self.credential.clone());
                if !self.base_url.is_empty() {
                    config = config.with_base_url(&self.base_url);
                }
                config
                    .client()
                    .completion(self.model.clone())
                    .stream(request)
                    .map_err(|error| self.provider_error(error))
            }
            ProviderKind::Gemini => {
                let mut config = GeminiConfig::new(self.credential.clone());
                if !self.base_url.is_empty() {
                    config = config.with_base_url(self.base_url.clone());
                }
                config
                    .client()
                    .completion(self.model.clone())
                    .stream(request)
                    .map_err(|error| self.provider_error(error))
            }
            ProviderKind::Ollama => {
                let mut config = OllamaConfig::new();
                if !self.base_url.is_empty() {
                    config = config.with_base_url(ollama_root_url(&self.base_url));
                }
                if !self.credential.trim().is_empty() {
                    config = config.with_api_key(self.credential.clone());
                }
                config
                    .client()
                    .completion(self.model.clone())
                    .stream(request)
                    .map_err(|error| self.provider_error(error))
            }
        }
    }

    fn deferred_enabled(&self, tool_count: usize) -> bool {
        if self.kind != ProviderKind::Anthropic
            || tool_count <= 16
            || self.deferred_disabled.load(Ordering::SeqCst)
        {
            return false;
        }
        if let Some(explicit) = self.deferred_tools {
            return explicit;
        }
        match std::env::var(ENV_DEFERRED_TOOLS)
            .unwrap_or_else(|_| "auto".to_owned())
            .trim()
            .to_ascii_lowercase()
            .as_str()
        {
            "0" | "false" | "off" => false,
            "1" | "true" | "on" => true,
            _ => {
                self.model.to_ascii_lowercase().contains("deepseek")
                    || exact_host(&self.base_url, "api.openscale.so")
            }
        }
    }

    async fn complete_deferred(
        &self,
        messages: &[LlmMessage],
        tools: &[LlmToolDef],
        max_tokens: Option<u64>,
        cancellation: CancellationToken,
    ) -> Result<LlmTurnResponse, LlmError> {
        if messages.is_empty() {
            return Err(LlmError::EmptyMessages);
        }
        let call = self.deferred_with_fallback(messages, tools, max_tokens, cancellation.clone());
        if self.streaming || self.timeout.is_zero() {
            return tokio::select! {
                biased;
                _ = cancellation.cancelled() => Err(LlmError::Cancelled),
                outcome = call => outcome,
            };
        }
        let timeout = self.timeout;
        tokio::select! {
            biased;
            _ = cancellation.cancelled() => Err(LlmError::Cancelled),
            outcome = tokio::time::timeout(timeout, call) => match outcome {
                Err(_) => Err(LlmError::Timeout { milliseconds: timeout.as_millis() as u64 }),
                Ok(result) => result,
            },
        }
    }

    async fn deferred_with_fallback(
        &self,
        messages: &[LlmMessage],
        tools: &[LlmToolDef],
        max_tokens: Option<u64>,
        cancellation: CancellationToken,
    ) -> Result<LlmTurnResponse, LlmError> {
        match self
            .deferred_with_continuations(messages, tools, max_tokens, &cancellation)
            .await
        {
            Ok(response) => Ok(response),
            Err(DeferredFailure::Capability(primary)) => {
                self.deferred_disabled.store(true, Ordering::SeqCst);
                tracing::warn!(
                    provider = %self.provider,
                    model = %self.model,
                    "Anthropic deferred tool loading unsupported; falling back to rig-core"
                );
                let request = self.build_request(messages, tools, max_tokens, true)?;
                let used_reasoning = request.additional_params.is_some();
                if self.streaming {
                    match self.call_provider_streaming(request, &cancellation).await {
                        Ok(response) => Ok(response),
                        Err(fallback) if used_reasoning && is_reasoning_rejection(&fallback) => {
                            tracing::warn!(
                                provider = %self.provider,
                                model = %self.model,
                                effort = %self.reasoning,
                                "provider rejected the reasoning request field; retrying once without reasoning"
                            );
                            let retry = self.build_request(messages, tools, max_tokens, false)?;
                            match self.call_provider_streaming(retry, &cancellation).await {
                                Ok(response) => Ok(response),
                                Err(fallback) => {
                                    Err(self.combine_fallback_error(&primary, fallback))
                                }
                            }
                        }
                        Err(fallback) => Err(self.combine_fallback_error(&primary, fallback)),
                    }
                } else {
                    match self.attempt_non_streaming(request, &cancellation).await {
                        Ok(response) => Ok(response),
                        Err(fallback) if used_reasoning && is_reasoning_rejection(&fallback) => {
                            tracing::warn!(
                                provider = %self.provider,
                                model = %self.model,
                                effort = %self.reasoning,
                                "provider rejected the reasoning request field; retrying once without reasoning"
                            );
                            let retry = self.build_request(messages, tools, max_tokens, false)?;
                            match self.attempt_non_streaming(retry, &cancellation).await {
                                Ok(response) => Ok(response),
                                Err(fallback) => {
                                    Err(self.combine_fallback_error(&primary, fallback))
                                }
                            }
                        }
                        Err(error) => Err(self.combine_fallback_error(&primary, error)),
                    }
                }
            }
            Err(DeferredFailure::Other(error)) => Err(error),
        }
    }

    async fn deferred_with_continuations(
        &self,
        messages: &[LlmMessage],
        tools: &[LlmToolDef],
        max_tokens: Option<u64>,
        cancellation: &CancellationToken,
    ) -> Result<LlmTurnResponse, DeferredFailure> {
        let (system, base_messages) = self.anthropic_messages(messages, tools);
        let tool_payload = anthropic_deferred_tools(tools);
        let max_tokens = max_tokens.unwrap_or(ANTHROPIC_DEFAULT_MAX_TOKENS);
        let mut accumulated_blocks = Vec::new();
        let mut accumulated_text = String::new();
        let mut continuations = 0_u8;
        let mut had_pause = false;
        loop {
            let mut wire_messages = base_messages.clone();
            if !accumulated_blocks.is_empty() {
                wire_messages.push(json!({
                    "role": "assistant",
                    "content": accumulated_blocks,
                }));
            }
            let outcome = match self
                .anthropic_deferred_once(
                    &wire_messages,
                    system.as_deref(),
                    &tool_payload,
                    max_tokens,
                    self.streaming,
                    cancellation,
                )
                .await
            {
                Ok(outcome) => outcome,
                Err(DeferredFailure::Capability(message)) if continuations > 0 => {
                    return Err(DeferredFailure::Other(
                        self.redacted_provider_error(message),
                    ));
                }
                Err(error) => return Err(error),
            };
            accumulated_text.push_str(&outcome.text);
            let raw_blocks = outcome.raw_blocks.clone();
            if outcome.stop_reason.as_deref() == Some("pause_turn") {
                had_pause = true;
                if continuations >= 2 {
                    return Err(DeferredFailure::Other(self.redacted_provider_error(
                        "Anthropic turn remained paused after two continuations",
                    )));
                }
                if raw_blocks.is_empty() {
                    return Err(DeferredFailure::Other(self.redacted_provider_error(
                        "Anthropic pause_turn contained no assistant content",
                    )));
                }
                accumulated_blocks.extend(raw_blocks);
                continuations += 1;
                continue;
            }
            if had_pause && raw_blocks.is_empty() && outcome.tool_calls.is_empty() {
                return Err(DeferredFailure::Other(self.redacted_provider_error(
                    "Anthropic continuation produced empty content",
                )));
            }
            accumulated_blocks.extend(raw_blocks);
            if !outcome.tool_calls.is_empty() {
                let key = outcome
                    .tool_calls
                    .iter()
                    .map(|call| call.id.clone())
                    .collect::<Vec<_>>();
                let mut cache = self
                    .replay_cache
                    .lock()
                    .unwrap_or_else(|error| error.into_inner());
                if cache.len() >= 32 {
                    cache.pop_front();
                }
                cache.push_back((key, accumulated_blocks.clone()));
            }
            let mut raw = outcome.raw;
            raw["content"] = json!(accumulated_blocks);
            return Ok(LlmTurnResponse {
                text: accumulated_text,
                tool_calls: outcome.tool_calls,
                input_tokens: outcome.input_tokens,
                output_tokens: outcome.output_tokens,
                cached_tokens: outcome.cached_tokens,
                total_tokens: match (outcome.input_tokens, outcome.output_tokens) {
                    (Some(input), Some(output)) => input.checked_add(output),
                    _ => None,
                },
                truncated: outcome.truncated,
                provider: self.provider.clone(),
                model: outcome.model.unwrap_or_else(|| self.model.clone()),
                raw,
            });
        }
    }

    async fn anthropic_deferred_once(
        &self,
        messages: &[Value],
        system: Option<&str>,
        tools: &[Value],
        max_tokens: u64,
        stream: bool,
        cancellation: &CancellationToken,
    ) -> Result<AnthropicOutcome, DeferredFailure> {
        // Reasoning knob: the deferred wire carries the same thinking budget
        // as the rig path, with max_tokens always covering budget + headroom.
        let thinking_budget = self
            .reasoning
            .anthropic_budget_tokens()
            .filter(|_| self.reasoning.is_active());
        let effective_max_tokens = thinking_budget.map_or(max_tokens, |budget| {
            max_tokens.max(budget + ANTHROPIC_THINKING_HEADROOM_TOKENS)
        });
        let outcome = self
            .anthropic_deferred_send(
                messages,
                system,
                tools,
                effective_max_tokens,
                thinking_budget,
                stream,
                cancellation,
            )
            .await;
        match outcome {
            Ok(outcome) => Ok(outcome),
            Err(DeferredFailure::Other(error))
                if thinking_budget.is_some() && is_reasoning_rejection(&error) =>
            {
                tracing::warn!(
                    provider = %self.provider,
                    model = %self.model,
                    effort = %self.reasoning,
                    "provider rejected the thinking request field; retrying deferred turn without reasoning"
                );
                self.anthropic_deferred_send(
                    messages,
                    system,
                    tools,
                    effective_max_tokens,
                    None,
                    stream,
                    cancellation,
                )
                .await
            }
            Err(error) => Err(error),
        }
    }

    /// Send one raw Anthropic Messages request for the deferred tool path.
    /// `thinking_budget` (when set) adds `thinking: {type: enabled}` and the
    /// caller already bumped `max_tokens` to cover budget + headroom.
    #[allow(clippy::too_many_arguments)]
    async fn anthropic_deferred_send(
        &self,
        messages: &[Value],
        system: Option<&str>,
        tools: &[Value],
        max_tokens: u64,
        thinking_budget: Option<u64>,
        stream: bool,
        cancellation: &CancellationToken,
    ) -> Result<AnthropicOutcome, DeferredFailure> {
        let mut body = json!({
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": messages,
            "tools": tools,
        });
        if let Some(system) = system.filter(|value| !value.is_empty()) {
            body["system"] = json!(system);
        }
        if stream {
            body["stream"] = json!(true);
        }
        if let Some(budget) = thinking_budget {
            body["thinking"] = json!({"type": "enabled", "budget_tokens": budget});
        }
        let request = Self::shared_anthropic_http_client()
            .post(anthropic_messages_endpoint(&self.base_url))
            .header("x-api-key", &self.credential)
            .header("anthropic-version", "2023-06-01")
            .header("anthropic-beta", "advanced-tool-use-2025-11-20")
            .header("content-type", "application/json")
            .body(body.to_string());
        let send = request.send();
        let response = if stream {
            wait_streaming(send, self.idle_timeout, cancellation)
                .await
                .map_err(DeferredFailure::Other)?
                .map_err(|error| {
                    DeferredFailure::Other(self.redacted_provider_error(error.to_string()))
                })?
        } else {
            send.await.map_err(|error| {
                DeferredFailure::Other(self.redacted_provider_error(error.to_string()))
            })?
        };
        let status = response.status();
        if !status.is_success() {
            let text = if stream {
                wait_streaming(response.text(), self.idle_timeout, cancellation)
                    .await
                    .map_err(DeferredFailure::Other)?
                    .unwrap_or_default()
            } else {
                response.text().await.unwrap_or_default()
            };
            let redacted = self.redactor.redact(&text);
            let message = if redacted.trim().is_empty() {
                format!("Anthropic HTTP {status}")
            } else {
                format!("Anthropic HTTP {status}: {redacted}")
            };
            if matches!(status.as_u16(), 400 | 422) && is_capability_rejection(&redacted) {
                return Err(DeferredFailure::Capability(message));
            }
            return Err(DeferredFailure::Other(
                self.redacted_provider_error(message),
            ));
        }
        if stream {
            self.fold_anthropic_sse(response, cancellation).await
        } else {
            let bytes = response.bytes().await.map_err(|error| {
                DeferredFailure::Other(self.redacted_provider_error(error.to_string()))
            })?;
            let value: Value =
                serde_json::from_slice(&bytes).map_err(|error| {
                    DeferredFailure::Other(self.redacted_provider_error(format!(
                        "malformed Anthropic JSON response: {error}"
                    )))
                })?;
            fold_anthropic_json(value)
                .map_err(|message| DeferredFailure::Other(self.redacted_provider_error(message)))
        }
    }

    async fn fold_anthropic_sse(
        &self,
        mut response: reqwest::Response,
        cancellation: &CancellationToken,
    ) -> Result<AnthropicOutcome, DeferredFailure> {
        let mut parser = SseParser::default();
        let mut fold = AnthropicStreamFold::default();
        loop {
            let next = wait_streaming(response.chunk(), self.idle_timeout, cancellation)
                .await
                .map_err(DeferredFailure::Other)?;
            let Some(chunk) = next.map_err(|error| {
                DeferredFailure::Other(self.redacted_provider_error(error.to_string()))
            })?
            else {
                break;
            };
            for event in parser
                .push(chunk.as_ref())
                .map_err(|message| DeferredFailure::Other(self.redacted_provider_error(message)))?
            {
                fold.event(event).map_err(|message| {
                    DeferredFailure::Other(self.redacted_provider_error(message))
                })?;
            }
        }
        for event in parser
            .finish()
            .map_err(|message| DeferredFailure::Other(self.redacted_provider_error(message)))?
        {
            fold.event(event)
                .map_err(|message| DeferredFailure::Other(self.redacted_provider_error(message)))?;
        }
        fold.finish()
            .map_err(|message| DeferredFailure::Other(self.redacted_provider_error(message)))
    }

    fn anthropic_messages(
        &self,
        messages: &[LlmMessage],
        tools: &[LlmToolDef],
    ) -> (Option<String>, Vec<Value>) {
        let system = messages
            .iter()
            .filter(|message| message.role == LlmRole::System)
            .map(|message| message.content.trim())
            .filter(|content| !content.is_empty())
            .collect::<Vec<_>>()
            .join("\n");
        let system = (!system.is_empty()).then_some(system);
        let mut output = Vec::new();
        let mut user_tool_results = Vec::new();
        let mut user_texts = Vec::new();
        fn flush_user(
            output: &mut Vec<Value>,
            tool_results: &mut Vec<Value>,
            texts: &mut Vec<Value>,
        ) {
            if tool_results.is_empty() && texts.is_empty() {
                return;
            }
            let mut content = Vec::new();
            content.append(tool_results);
            content.append(texts);
            output.push(json!({"role":"user","content":content}));
        }
        for message in messages
            .iter()
            .filter(|message| message.role != LlmRole::System)
        {
            match message.role {
                LlmRole::System => {}
                LlmRole::User => {
                    if !message.content.trim().is_empty() {
                        user_texts.push(json!({"type":"text","text":message.content}));
                    }
                }
                LlmRole::Tool => {
                    if message.tool_results.is_empty() {
                        if !message.content.trim().is_empty() {
                            user_texts.push(json!({"type":"text","text":message.content}));
                        }
                    } else {
                        for result in &message.tool_results {
                            user_tool_results.push(json!({
                                "type":"tool_result",
                                "tool_use_id":result.call_id,
                                "content":result.content,
                                "is_error":result.is_error,
                            }));
                        }
                        if !message.content.trim().is_empty() {
                            user_texts.push(json!({"type":"text","text":message.content}));
                        }
                    }
                }
                LlmRole::Assistant => {
                    flush_user(&mut output, &mut user_tool_results, &mut user_texts);
                    let ids = message
                        .tool_calls
                        .iter()
                        .map(|call| call.id.clone())
                        .collect::<Vec<_>>();
                    let cached = if ids.is_empty() {
                        None
                    } else {
                        self.replay_cache
                            .lock()
                            .unwrap_or_else(|error| error.into_inner())
                            .iter()
                            .find(|(cached_ids, _)| cached_ids == &ids)
                            .map(|(_, blocks)| blocks.clone())
                            .filter(|blocks| cached_tool_references_available(blocks, tools))
                    };
                    if let Some(blocks) = cached {
                        output.push(json!({"role":"assistant","content":blocks}));
                        continue;
                    }
                    let mut content = Vec::new();
                    if !message.content.trim().is_empty() {
                        content.push(json!({"type":"text","text":message.content}));
                    }
                    for call in &message.tool_calls {
                        content.push(json!({
                            "type":"tool_use",
                            "id":call.id,
                            "name":call.name,
                            "input":call.arguments,
                        }));
                    }
                    if !content.is_empty() {
                        output.push(json!({"role":"assistant","content":content}));
                    }
                }
            }
        }
        flush_user(&mut output, &mut user_tool_results, &mut user_texts);
        (system, output)
    }

    fn convert_response(&self, response: CompletionResponse) -> LlmTurnResponse {
        let mut text = String::new();
        let mut tool_calls = Vec::new();
        for part in &response.choice {
            match part {
                AssistantContent::Text(block) => text.push_str(&block.text),
                AssistantContent::ToolCall(call) => tool_calls.push(LlmToolCall {
                    id: call.id.to_string(),
                    name: call.function.name.to_string(),
                    arguments: call.function.arguments_value(),
                }),
                _ => {}
            }
        }
        let truncated = matches!(response.finish_reason(), Some(FinishReason::Length));
        let cached_tokens = response
            .usage
            .cached_input_tokens
            .or_else(|| cached_tokens_from_raw(&response.raw));
        LlmTurnResponse {
            text,
            tool_calls,
            input_tokens: response.usage.input_tokens,
            output_tokens: response.usage.output_tokens,
            total_tokens: response.usage.total_tokens,
            cached_tokens,
            truncated,
            provider: self.provider.clone(),
            model: response.model().unwrap_or(&self.model).to_owned(),
            raw: response.raw,
        }
    }

    fn redacted_provider_error(&self, message: impl AsRef<str>) -> LlmError {
        LlmError::Provider(self.redactor.redact(message.as_ref()))
    }

    fn combine_fallback_error(&self, primary: &str, fallback: LlmError) -> LlmError {
        if matches!(fallback, LlmError::Cancelled | LlmError::Timeout { .. }) {
            return fallback;
        }
        self.redacted_provider_error(format!(
            "deferred tool loading failed capability check: {primary}; standard Anthropic fallback failed: {fallback}"
        ))
    }

    fn provider_error(&self, error: ProviderError) -> LlmError {
        LlmError::Provider(self.redactor.redact(&error.to_string()))
    }
}

const ANTHROPIC_CORE_EAGER_TOOLS: [&str; 14] = [
    "list_peers",
    "list_tasks",
    "list_rooms",
    "read_room_messages",
    "list_bot_schedules",
    "list_missions",
    "list_memories",
    "send_message_to_bot",
    "create_and_assign_task",
    "upsert_bot_schedule",
    "update_bot_schedule_status",
    "todo_write",
    "read_spill",
    // Nothing else tells the model that it may see the owner's mail at all.
    "list_connections",
];

enum DeferredFailure {
    Capability(String),
    Other(LlmError),
}

struct AnthropicOutcome {
    text: String,
    tool_calls: Vec<LlmToolCall>,
    input_tokens: Option<u64>,
    output_tokens: Option<u64>,
    cached_tokens: Option<u64>,
    truncated: bool,
    model: Option<String>,
    stop_reason: Option<String>,
    raw_blocks: Vec<Value>,
    raw: Value,
}

fn anthropic_messages_endpoint(base_url: &str) -> String {
    let trimmed_input = base_url.trim();
    if trimmed_input.is_empty() {
        return "https://api.anthropic.com/v1/messages".to_owned();
    }
    let mut stripped = trimmed_input.trim_end_matches('/').to_owned();
    for suffix in ["/v1/messages", "/messages", "/v1"] {
        if stripped.ends_with(suffix) {
            stripped.truncate(stripped.len() - suffix.len());
            break;
        }
    }
    format!("{}/v1/messages", stripped.trim_end_matches('/'))
}

fn exact_host(url: &str, expected: &str) -> bool {
    let trimmed = url.trim();
    if trimmed.is_empty() {
        return false;
    }
    let without_scheme = if let Some((_, rest)) = trimmed.split_once("://") {
        rest
    } else {
        trimmed
    };
    let authority = without_scheme
        .split(['/', '?', '#'])
        .next()
        .unwrap_or_default();
    let host_port = authority.rsplit('@').next().unwrap_or(authority);
    let host = if let Some(rest) = host_port.strip_prefix('[') {
        rest.split(']').next().unwrap_or_default()
    } else {
        host_port.split(':').next().unwrap_or_default()
    };
    host.eq_ignore_ascii_case(expected)
}

fn anthropic_deferred_tools(tools: &[LlmToolDef]) -> Vec<Value> {
    let mut output = vec![json!({
        "type": "tool_search_tool_bm25_20251119",
        "name": "tool_search_tool_bm25",
    })];
    for tool in tools {
        let mut wire = json!({
            "name": tool.name,
            "description": tool.description,
            "input_schema": tool.parameters,
        });
        if !ANTHROPIC_CORE_EAGER_TOOLS.contains(&tool.name.as_str()) {
            wire["defer_loading"] = json!(true);
        }
        output.push(wire);
    }
    output
}

fn collect_tool_reference_names(value: &Value, names: &mut Vec<String>) -> bool {
    match value {
        Value::Object(map) => {
            if map.get("type").and_then(Value::as_str) == Some("tool_reference") {
                let Some(name) = map
                    .get("tool_name")
                    .and_then(Value::as_str)
                    .filter(|name| !name.is_empty())
                else {
                    return false;
                };
                names.push(name.to_owned());
            }
            map.values()
                .all(|nested| collect_tool_reference_names(nested, names))
        }
        Value::Array(items) => items
            .iter()
            .all(|nested| collect_tool_reference_names(nested, names)),
        _ => true,
    }
}

fn cached_tool_references_available(blocks: &[Value], tools: &[LlmToolDef]) -> bool {
    let available = tools
        .iter()
        .map(|tool| tool.name.as_str())
        .chain(["tool_search_tool_bm25"])
        .collect::<std::collections::HashSet<_>>();
    blocks
        .iter()
        .filter(|block| {
            block.get("type").and_then(Value::as_str) == Some("tool_search_tool_result")
        })
        .all(|block| {
            let mut references = Vec::new();
            collect_tool_reference_names(block, &mut references)
                && references
                    .iter()
                    .all(|name| available.contains(name.as_str()))
        })
}

fn capability_rejection_haystack(body: &str) -> String {
    if let Ok(value) = serde_json::from_str::<Value>(body)
        && value.get("type").and_then(Value::as_str) == Some("error")
        && let Some(message) = value
            .get("error")
            .and_then(|error| error.get("message"))
            .and_then(Value::as_str)
    {
        return message.to_owned();
    }
    body.to_owned()
}

fn is_capability_rejection(body: &str) -> bool {
    let lower = capability_rejection_haystack(body).to_ascii_lowercase();
    let names_feature = [
        "defer_loading",
        "tool_search",
        "tool_search_tool_bm25",
        "advanced-tool-use",
        "anthropic-beta",
    ]
    .iter()
    .any(|needle| lower.contains(needle));
    let rejects_feature = [
        "unsupported",
        "unrecognized",
        "unknown",
        "not supported",
        "not allowed",
        "disallowed",
        "invalid",
        "extra_forbidden",
        "extra inputs",
    ]
    .iter()
    .any(|needle| lower.contains(needle));
    names_feature && rejects_feature
}

async fn wait_streaming<F, T, E>(
    future: F,
    idle_timeout: Duration,
    cancellation: &CancellationToken,
) -> Result<Result<T, E>, LlmError>
where
    F: std::future::Future<Output = Result<T, E>>,
{
    if idle_timeout.is_zero() {
        return tokio::select! {
            biased;
            _ = cancellation.cancelled() => Err(LlmError::Cancelled),
            outcome = future => Ok(outcome),
        };
    }
    tokio::select! {
        biased;
        _ = cancellation.cancelled() => Err(LlmError::Cancelled),
        outcome = tokio::time::timeout(idle_timeout, future) => match outcome {
            Err(_) => Err(LlmError::Timeout { milliseconds: idle_timeout.as_millis() as u64 }),
            Ok(result) => Ok(result),
        },
    }
}

fn tool_call_from_block(block: &Value) -> Option<LlmToolCall> {
    if block.get("type").and_then(Value::as_str) != Some("tool_use") {
        return None;
    }
    let id = block.get("id").and_then(Value::as_str)?;
    let name = block.get("name").and_then(Value::as_str)?;
    if id.is_empty() || name.is_empty() {
        return None;
    }
    let arguments = block.get("input").cloned().unwrap_or_else(|| json!({}));
    if !arguments.is_object() {
        return None;
    }
    Some(LlmToolCall {
        id: id.to_owned(),
        name: name.to_owned(),
        arguments,
    })
}

fn drop_truncated_trailing_tool_use(raw_blocks: &mut Vec<Value>, calls: &mut Vec<LlmToolCall>) {
    while raw_blocks
        .last()
        .and_then(|block| block.get("type"))
        .and_then(Value::as_str)
        == Some("tool_use")
    {
        let removed = raw_blocks.pop();
        if let Some(id) = removed
            .as_ref()
            .and_then(|block| block.get("id"))
            .and_then(Value::as_str)
        {
            calls.retain(|call| call.id != id);
        }
    }
}

/// Extract the prompt-cache read counter from a provider wire response.
/// Checked in decreasing specificity: Anthropic
/// `usage.cache_read_input_tokens`, OpenAI
/// `usage.prompt_tokens_details.cached_tokens`, the generic
/// `usage.cached_tokens`, and Gemini `usageMetadata.cachedContentTokenCount`.
fn cached_tokens_from_raw(raw: &Value) -> Option<u64> {
    let usage = raw.get("usage");
    usage
        .and_then(|usage| usage.get("cache_read_input_tokens"))
        .and_then(Value::as_u64)
        .or_else(|| {
            usage
                .and_then(|usage| usage.get("prompt_tokens_details"))
                .and_then(|details| details.get("cached_tokens"))
                .and_then(Value::as_u64)
        })
        .or_else(|| {
            usage
                .and_then(|usage| usage.get("cached_tokens"))
                .and_then(Value::as_u64)
        })
        .or_else(|| {
            raw.get("usageMetadata")
                .and_then(|usage| usage.get("cachedContentTokenCount"))
                .and_then(Value::as_u64)
        })
}

fn fold_anthropic_json(value: Value) -> Result<AnthropicOutcome, String> {
    let content = value
        .get("content")
        .and_then(Value::as_array)
        .ok_or_else(|| "Anthropic JSON response missing content array".to_owned())?;
    let mut raw_blocks = content.clone();
    let mut text = String::new();
    let mut tool_calls = Vec::new();
    for block in &raw_blocks {
        match block.get("type").and_then(Value::as_str) {
            Some("text") => {
                if let Some(part) = block.get("text").and_then(Value::as_str) {
                    text.push_str(part);
                }
            }
            Some("tool_use") => {
                if let Some(call) = tool_call_from_block(block) {
                    tool_calls.push(call);
                }
            }
            _ => {}
        }
    }
    let stop_reason = value
        .get("stop_reason")
        .and_then(Value::as_str)
        .map(str::to_owned);
    let truncated = stop_reason.as_deref() == Some("max_tokens");
    if truncated {
        drop_truncated_trailing_tool_use(&mut raw_blocks, &mut tool_calls);
    }
    let usage = value.get("usage").cloned().unwrap_or_else(|| json!({}));
    let input_tokens = usage.get("input_tokens").and_then(Value::as_u64);
    let output_tokens = usage.get("output_tokens").and_then(Value::as_u64);
    let cached_tokens = usage.get("cache_read_input_tokens").and_then(Value::as_u64);
    let model = value
        .get("model")
        .and_then(Value::as_str)
        .map(str::to_owned);
    Ok(AnthropicOutcome {
        text,
        tool_calls,
        input_tokens,
        output_tokens,
        cached_tokens,
        truncated,
        model,
        stop_reason,
        raw_blocks,
        raw: value,
    })
}

#[derive(Debug)]
struct SseEvent {
    event: Option<String>,
    data: String,
}

#[derive(Default)]
struct SseParser {
    buffer: Vec<u8>,
}

impl SseParser {
    fn push(&mut self, chunk: &[u8]) -> Result<Vec<SseEvent>, String> {
        self.buffer.extend_from_slice(chunk);
        let mut events = Vec::new();
        while let Some((end, delimiter_len)) = find_sse_delimiter(&self.buffer) {
            let frame = self.buffer[..end].to_vec();
            self.buffer.drain(..end + delimiter_len);
            if let Some(event) = parse_sse_frame(&frame)? {
                events.push(event);
            }
        }
        Ok(events)
    }

    fn finish(&mut self) -> Result<Vec<SseEvent>, String> {
        if self.buffer.iter().all(|byte| byte.is_ascii_whitespace()) {
            self.buffer.clear();
            return Ok(Vec::new());
        }
        let frame = std::mem::take(&mut self.buffer);
        parse_sse_frame(&frame).map(|event| event.into_iter().collect())
    }
}

fn find_sse_delimiter(buffer: &[u8]) -> Option<(usize, usize)> {
    for index in 0..buffer.len() {
        if index + 4 <= buffer.len() && &buffer[index..index + 4] == b"\r\n\r\n" {
            return Some((index, 4));
        }
        if index + 2 <= buffer.len()
            && (&buffer[index..index + 2] == b"\n\n" || &buffer[index..index + 2] == b"\r\r")
        {
            return Some((index, 2));
        }
    }
    None
}

fn parse_sse_frame(frame: &[u8]) -> Result<Option<SseEvent>, String> {
    if frame.is_empty() {
        return Ok(None);
    }
    let text = String::from_utf8(frame.to_vec())
        .map_err(|_| "SSE frame was not valid UTF-8".to_owned())?;
    let normalized = text.replace("\r\n", "\n").replace('\r', "\n");
    let mut event = None;
    let mut data_lines = Vec::new();
    for line in normalized.split('\n') {
        if line.is_empty() || line.starts_with(':') {
            continue;
        }
        let (field, value) = line
            .split_once(':')
            .map(|(field, value)| (field, value.strip_prefix(' ').unwrap_or(value)))
            .unwrap_or((line, ""));
        match field {
            "event" => event = Some(value.to_owned()),
            "data" => data_lines.push(value.to_owned()),
            _ => {}
        }
    }
    if data_lines.is_empty() {
        return Ok(None);
    }
    Ok(Some(SseEvent {
        event,
        data: data_lines.join("\n"),
    }))
}

struct StreamBlock {
    raw: Value,
    partial_json: String,
    complete: bool,
    broken: bool,
}

#[derive(Default)]
struct AnthropicStreamFold {
    input_tokens: Option<u64>,
    output_tokens: Option<u64>,
    cached_tokens: Option<u64>,
    model: Option<String>,
    stop_reason: Option<String>,
    message_stop: bool,
    blocks: BTreeMap<usize, StreamBlock>,
    text: String,
}

impl AnthropicStreamFold {
    fn event(&mut self, event: SseEvent) -> Result<(), String> {
        if event.data.trim().is_empty() {
            return Ok(());
        }
        let value: Value = serde_json::from_str(&event.data)
            .map_err(|error| format!("malformed Anthropic SSE JSON: {error}"))?;
        let json_type = value.get("type").and_then(Value::as_str);
        if let (Some(expected), Some(actual)) = (event.event.as_deref(), json_type)
            && expected != actual
        {
            return Err(format!(
                "Anthropic SSE event/type mismatch: event {expected}, type {actual}"
            ));
        }
        let kind = event.event.as_deref().or(json_type).unwrap_or_default();
        if kind == "ping" {
            return Ok(());
        }
        if kind == "error" {
            return Err(format!("Anthropic SSE error event: {}", event.data));
        }
        match kind {
            "message_start" => {
                let message = value.get("message").cloned().unwrap_or_else(|| json!({}));
                let usage = message.get("usage").cloned().unwrap_or_else(|| json!({}));
                self.input_tokens = usage
                    .get("input_tokens")
                    .and_then(Value::as_u64)
                    .or(self.input_tokens);
                self.cached_tokens = usage
                    .get("cache_read_input_tokens")
                    .and_then(Value::as_u64)
                    .or(self.cached_tokens);
                self.model = message
                    .get("model")
                    .and_then(Value::as_str)
                    .map(str::to_owned)
                    .or_else(|| self.model.clone());
            }
            "content_block_start" => {
                let index = value
                    .get("index")
                    .and_then(Value::as_u64)
                    .ok_or_else(|| "content_block_start missing index".to_owned())?
                    as usize;
                let block = value
                    .get("content_block")
                    .cloned()
                    .ok_or_else(|| "content_block_start missing content_block".to_owned())?;
                self.blocks.insert(
                    index,
                    StreamBlock {
                        raw: block,
                        partial_json: String::new(),
                        complete: false,
                        broken: false,
                    },
                );
            }
            "content_block_delta" => {
                let index = value
                    .get("index")
                    .and_then(Value::as_u64)
                    .ok_or_else(|| "content_block_delta missing index".to_owned())?
                    as usize;
                let delta = value
                    .get("delta")
                    .cloned()
                    .ok_or_else(|| "content_block_delta missing delta".to_owned())?;
                let Some(block) = self.blocks.get_mut(&index) else {
                    return Err(format!("content_block_delta for unknown index {index}"));
                };
                match delta.get("type").and_then(Value::as_str) {
                    Some("text_delta") => {
                        let part = delta
                            .get("text")
                            .and_then(Value::as_str)
                            .unwrap_or_default();
                        append_json_string(&mut block.raw, "text", part);
                        self.text.push_str(part);
                    }
                    Some("thinking_delta") => {
                        let part = delta
                            .get("thinking")
                            .and_then(Value::as_str)
                            .unwrap_or_default();
                        append_json_string(&mut block.raw, "thinking", part);
                    }
                    Some("signature_delta") => {
                        let part = delta
                            .get("signature")
                            .and_then(Value::as_str)
                            .unwrap_or_default();
                        append_json_string(&mut block.raw, "signature", part);
                    }
                    Some("input_json_delta") => {
                        let part = delta
                            .get("partial_json")
                            .and_then(Value::as_str)
                            .unwrap_or_default();
                        block.partial_json.push_str(part);
                    }
                    _ => {}
                }
            }
            "content_block_stop" => {
                let index = value
                    .get("index")
                    .and_then(Value::as_u64)
                    .ok_or_else(|| "content_block_stop missing index".to_owned())?
                    as usize;
                let Some(block) = self.blocks.get_mut(&index) else {
                    return Err(format!("content_block_stop for unknown index {index}"));
                };
                if !block.partial_json.is_empty() {
                    match serde_json::from_str::<Value>(&block.partial_json) {
                        Ok(input) => block.raw["input"] = input,
                        Err(_) => block.broken = true,
                    }
                }
                block.complete = true;
            }
            "message_delta" => {
                self.stop_reason = value
                    .get("delta")
                    .and_then(|delta| delta.get("stop_reason"))
                    .and_then(Value::as_str)
                    .map(str::to_owned)
                    .or_else(|| self.stop_reason.clone());
                if let Some(usage) = value.get("usage") {
                    if let Some(output) = usage.get("output_tokens").and_then(Value::as_u64) {
                        self.output_tokens = Some(output);
                    }
                    if let Some(cached) =
                        usage.get("cache_read_input_tokens").and_then(Value::as_u64)
                    {
                        self.cached_tokens = Some(cached);
                    }
                }
            }
            "message_stop" => self.message_stop = true,
            _ => {}
        }
        Ok(())
    }

    fn finish(self) -> Result<AnthropicOutcome, String> {
        if !self.message_stop {
            return Err("Anthropic SSE ended before message_stop".to_owned());
        }
        if self.blocks.values().any(|block| !block.complete) {
            return Err("Anthropic SSE ended with an incomplete content block".to_owned());
        }
        let mut raw_blocks = Vec::new();
        let mut tool_calls = Vec::new();
        for block in self.blocks.values() {
            if block.broken {
                continue;
            }
            if let Some(call) = tool_call_from_block(&block.raw) {
                tool_calls.push(call);
            }
            raw_blocks.push(block.raw.clone());
        }
        let truncated = self.stop_reason.as_deref() == Some("max_tokens");
        if truncated {
            drop_truncated_trailing_tool_use(&mut raw_blocks, &mut tool_calls);
        }
        let raw = json!({
            "type": "message",
            "role": "assistant",
            "model": self.model,
            "content": raw_blocks,
            "stop_reason": self.stop_reason,
            "stop_sequence": Value::Null,
            "usage": {
                "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens,
                "cache_read_input_tokens": self.cached_tokens,
            },
        });
        Ok(AnthropicOutcome {
            text: self.text,
            tool_calls,
            input_tokens: self.input_tokens,
            output_tokens: self.output_tokens,
            cached_tokens: self.cached_tokens,
            truncated,
            model: self.model,
            stop_reason: self.stop_reason,
            raw_blocks,
            raw,
        })
    }
}

fn append_json_string(object: &mut Value, key: &str, part: &str) {
    if !object.is_object() {
        *object = json!({});
    }
    let existing = object
        .get(key)
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    object[key] = json!(format!("{existing}{part}"));
}

fn ollama_root_url(base_url: &str) -> String {
    let trimmed = base_url.trim().trim_end_matches('/');
    trimmed.strip_suffix("/v1").unwrap_or(trimmed).to_owned()
}

/// Whether a base URL points at a loopback (mock/local) endpoint.
fn is_loopback_endpoint(base_url: &str) -> bool {
    let trimmed = base_url.trim();
    if trimmed.is_empty() {
        // Empty means the provider default (a local ocx-proxy or Ollama).
        return true;
    }
    let host = trimmed
        .strip_prefix("https://")
        .or_else(|| trimmed.strip_prefix("http://"))
        .unwrap_or(trimmed)
        .split(['/', ':'])
        .find(|part| !part.is_empty())
        .unwrap_or_default();
    host.eq_ignore_ascii_case("localhost")
        || host == "127.0.0.1"
        || host == "[::1]"
        || host == "::1"
}

/// Streaming default for `from_config`: real remote endpoints stream;
/// loopback mock servers (and Ollama) stay non-streaming for full JSON-mock
/// compatibility, unless `HUBBOT_LLM_STREAMING=1` forces streaming on.
fn streaming_from_env_and_endpoint(provider: &str, base_url: &str) -> bool {
    if std::env::var(ENV_STREAMING)
        .map(|value| value.trim() == "1")
        .unwrap_or(false)
    {
        return true;
    }
    if provider == "ollama" {
        return false;
    }
    if provider == "opencode" && base_url.trim().trim_end_matches('/').is_empty() {
        // A blank OpenCode base URL means the remote Zen gateway default,
        // not a loopback mock, so streaming stays on.
        return true;
    }
    !is_loopback_endpoint(base_url)
}

/// Parse an unsigned-seconds env override; invalid values are ignored with a
/// warning. `0` is honored (it disables the timeout).
fn env_secs(name: &str) -> Option<Duration> {
    let raw = std::env::var(name).ok()?;
    match raw.trim().parse::<u64>() {
        Ok(secs) => Some(Duration::from_secs(secs)),
        Err(error) => {
            tracing::warn!(env = name, %error, "ignoring invalid duration override");
            None
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::test_support::MockHttpServer;
    use serde_json::json;
    use std::sync::atomic::AtomicUsize;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    use tokio::net::TcpListener;
    use tokio::task::JoinHandle;

    const API_SECRET: &str = "sk-testsecretvalue123456789";

    fn openai_tool_response() -> Value {
        json!({
            "id":"chatcmpl-test",
            "object":"chat.completion",
            "created":0,
            "model":"glm-5.3",
            "choices":[{
                "index":0,
                "message":{
                    "role":"assistant",
                    "content":"",
                    "tool_calls":[
                        {"id":"call_list","type":"function","function":{"name":"list_tasks","arguments":"{\"limit\":5}"}},
                        {"id":"call_status","type":"function","function":{"name":"bot_status","arguments":"{\"verbose\":true}"}}
                    ]
                },
                "finish_reason":"tool_calls"
            }],
            "usage":{"prompt_tokens":11,"completion_tokens":7,"total_tokens":18}
        })
    }

    fn test_tools() -> Vec<LlmToolDef> {
        vec![
            LlmToolDef {
                name: "list_tasks".to_owned(),
                description: "List tasks".to_owned(),
                parameters: json!({"type":"object","properties":{"limit":{"type":"integer"}}}),
            },
            LlmToolDef {
                name: "bot_status".to_owned(),
                description: "Read bot status".to_owned(),
                parameters: json!({"type":"object","properties":{"verbose":{"type":"boolean"}}}),
            },
        ]
    }

    #[tokio::test]
    async fn failover_observer_is_task_local_and_single_attempt_honors_the_index() {
        let failing = MockHttpServer::start(|_| (500, json!({"error": {"message": "down"}}))).await;
        let backup = MockHttpServer::start(|_| (200, openai_reply("ok"))).await;
        let client = Arc::new(
            openai_client(failing.url("/v1"), Duration::from_secs(5)).with_fallbacks(vec![
                openai_client(backup.url("/v1"), Duration::from_secs(5)),
            ]),
        );
        let run = |client: Arc<HubBotLlmClient>| {
            let seen = Arc::new(Mutex::new(Vec::new()));
            let sink = Arc::clone(&seen);
            tokio::spawn(async move {
                scope_failover_observer(
                    Arc::new(move |event| sink.lock().unwrap().push(event)),
                    client.complete(
                        &[LlmMessage::user("hi")],
                        &[],
                        None,
                        CancellationToken::new(),
                    ),
                )
                .await
                .expect("fallback answers");
                seen.lock().unwrap().clone()
            })
        };
        let (first, second) = tokio::join!(run(Arc::clone(&client)), run(Arc::clone(&client)));
        for events in [first.unwrap(), second.unwrap()] {
            assert_eq!(events.len(), 1, "no bleed across tasks: {events:?}");
            assert_eq!(events[0].from_provider, "openai");
            assert_eq!(events[0].to_provider, "openai");
            assert_eq!(events[0].error_kind, "provider");
            assert_eq!(events[0].fallback_index, 1);
            assert!(!format!("{events:?}").contains(API_SECRET));
        }

        let primary_calls = failing.requests().len();
        let messages = [LlmMessage::user("hi")];
        client
            .complete_single_attempt(&messages, Some(1), None)
            .await
            .expect("fallback index");
        assert_eq!(failing.requests().len(), primary_calls);
        let backup_calls = backup.requests().len();
        for index in [None, Some(0), Some(9)] {
            client
                .complete_single_attempt(&messages, index, None)
                .await
                .expect_err("primary only, no failover");
        }
        assert_eq!(backup.requests().len(), backup_calls);
    }

    fn openai_client(base_url: String, timeout: Duration) -> HubBotLlmClient {
        HubBotLlmClient::new("openai", "glm-5.3", base_url, API_SECRET, timeout).expect("client")
    }

    fn openai_reply(text: &str) -> Value {
        json!({
            "id":"chatcmpl-fallback",
            "object":"chat.completion",
            "created":0,
            "model":"glm-5.3",
            "choices":[{"index":0,"message":{"role":"assistant","content":text},"finish_reason":"stop"}],
            "usage":{"prompt_tokens":5,"completion_tokens":3,"total_tokens":8}
        })
    }

    #[tokio::test]
    async fn primary_provider_error_fails_over_to_fallback_client() {
        let primary = MockHttpServer::start(|_| {
            (503, json!({"error": {"message": "upstream over capacity"}}))
        })
        .await;
        let fallback = MockHttpServer::start(|_| (200, openai_reply("fallback reply"))).await;
        let client = openai_client(primary.url("/v1"), Duration::from_secs(5)).with_fallback(Some(
            openai_client(fallback.url("/v1"), Duration::from_secs(5)),
        ));
        let response = client
            .complete(
                &[LlmMessage::user("ping")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("failover completion");
        assert_eq!(response.text, "fallback reply");
        assert_eq!(primary.requests().len(), 1);
        assert_eq!(fallback.requests().len(), 1);
    }

    #[tokio::test]
    async fn primary_timeout_fails_over_to_fallback_client() {
        let (primary_url, primary_task) = start_hanging_server().await;
        let fallback =
            MockHttpServer::start(|_| (200, openai_reply("fallback after timeout"))).await;
        let client = openai_client(primary_url, Duration::from_millis(120)).with_fallback(Some(
            openai_client(fallback.url("/v1"), Duration::from_secs(5)),
        ));
        let response = client
            .complete(
                &[LlmMessage::user("ping")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("failover completion");
        assert_eq!(response.text, "fallback after timeout");
        assert_eq!(fallback.requests().len(), 1);
        primary_task.abort();
    }

    #[tokio::test]
    async fn primary_success_never_invokes_the_fallback_client() {
        let primary = MockHttpServer::start(|_| (200, openai_reply("primary reply"))).await;
        let fallback = MockHttpServer::start(|_| (200, openai_reply("fallback reply"))).await;
        let client = openai_client(primary.url("/v1"), Duration::from_secs(5)).with_fallback(Some(
            openai_client(fallback.url("/v1"), Duration::from_secs(5)),
        ));
        let response = client
            .complete(
                &[LlmMessage::user("ping")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("primary completion");
        assert_eq!(response.text, "primary reply");
        assert_eq!(fallback.requests().len(), 0);
    }

    #[tokio::test]
    async fn mid_flight_cancellation_returns_without_failover() {
        let (primary_url, primary_task) = start_hanging_server().await;
        let fallback = MockHttpServer::start(|_| (200, openai_reply("fallback reply"))).await;
        let client = openai_client(primary_url, Duration::from_secs(30)).with_fallback(Some(
            openai_client(fallback.url("/v1"), Duration::from_secs(5)),
        ));
        let token = CancellationToken::new();
        let cancel = token.clone();
        tokio::spawn(async move {
            tokio::time::sleep(Duration::from_millis(50)).await;
            cancel.cancel();
        });
        let error = client
            .complete(&[LlmMessage::user("ping")], &[], None, token)
            .await
            .expect_err("mid-flight cancellation");
        assert_eq!(error, LlmError::Cancelled);
        assert_eq!(
            fallback.requests().len(),
            0,
            "cancellation must never trigger the failover tier"
        );
        primary_task.abort();
    }

    #[test]
    fn from_config_builds_distinct_fallback_and_inherits_same_provider_key() {
        // Same provider, different model: the primary key is inherited.
        let inherit = HubBotConfig {
            provider: "zai".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "glm-5.3".to_owned(),
            base_url: "https://api.z.ai/api/coding/paas/v4".to_owned(),
            api_key: "zai-secret".to_owned(),
            fallback_provider: Some("zai".to_owned()),
            fallback_model: Some("glm-5.3-air".to_owned()),
            ..HubBotConfig::default()
        };
        let client = HubBotLlmClient::from_config(&inherit).expect("client");
        let fb = client.fallbacks.first().expect("same-provider fallback");
        assert_eq!(fb.provider, "zai");
        assert_eq!(fb.model, "glm-5.3-air");
        assert_eq!(fb.credential, "zai-secret", "must inherit the primary key");

        // A different provider with no explicit key builds a keyless client
        // (the OpenCode free tier runs with an optional Bearer header).
        let keyless = HubBotConfig {
            provider: "zai".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "glm-5.3".to_owned(),
            base_url: "https://api.z.ai/api/coding/paas/v4".to_owned(),
            api_key: "zai-secret".to_owned(),
            fallback_provider: Some("opencode".to_owned()),
            fallback_model: Some("jev-1.13-free".to_owned()),
            fallback_base_url: Some("https://opencode.ai/zen/v1".to_owned()),
            fallback_api_key: Some("  ".to_owned()),
            ..HubBotConfig::default()
        };
        let client = HubBotLlmClient::from_config(&keyless).expect("client");
        let fb = client.fallbacks.first().expect("keyless opencode fallback");
        assert_eq!(fb.provider, "opencode");
        assert_eq!(fb.model, "jev-1.13-free");
        assert_eq!(fb.base_url, "https://opencode.ai/zen/v1");
        assert!(fb.credential.is_empty());

        // An explicit fallback key wins over inheritance.
        let explicit = HubBotConfig {
            fallback_api_key: Some("explicit-fallback-key".to_owned()),
            ..keyless.clone()
        };
        let client = HubBotLlmClient::from_config(&explicit).expect("client");
        let fb = client.fallbacks.first().expect("explicit-key fallback");
        assert_eq!(fb.credential, "explicit-fallback-key");

        // A duplicate provider+model pair is not a fallback: the tier stays
        // disabled.
        let duplicate = HubBotConfig {
            fallback_provider: Some("z.ai".to_owned()),
            fallback_model: Some(" glm-5.3 ".to_owned()),
            ..keyless.clone()
        };
        let client = HubBotLlmClient::from_config(&duplicate).expect("client");
        assert!(
            client.fallbacks.is_empty(),
            "duplicate provider+model must not build a fallback"
        );

        // A misconfigured fallback fails open with the primary intact.
        let broken = HubBotConfig {
            fallback_provider: Some("totally-unknown".to_owned()),
            fallback_model: Some("m".to_owned()),
            ..keyless.clone()
        };
        let client = HubBotLlmClient::from_config(&broken).expect("client");
        assert!(
            client.fallbacks.is_empty(),
            "broken fallback config must disable the tier, not fail the primary"
        );
    }

    #[tokio::test]
    async fn from_config_failover_reaches_the_configured_fallback_endpoint() {
        let primary =
            MockHttpServer::start(|_| (503, json!({"error": {"message": "primary down"}}))).await;
        let fallback =
            MockHttpServer::start(|_| (200, openai_reply("config fallback reply"))).await;
        let config = HubBotConfig {
            provider: "openai".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "gpt-test".to_owned(),
            base_url: primary.url("/v1"),
            api_key: API_SECRET.to_owned(),
            fallback_provider: Some("opencode".to_owned()),
            fallback_model: Some("jev-1.13-free".to_owned()),
            fallback_base_url: Some(fallback.url("/v1")),
            ..HubBotConfig::default()
        };
        let client = HubBotLlmClient::from_config(&config).expect("client with fallback");
        assert_eq!(client.provider(), "openai");
        let response = client
            .complete(
                &[LlmMessage::user("ping")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("failover completion");
        assert_eq!(response.text, "config fallback reply");
        assert_eq!(primary.requests().len(), 1);
        assert_eq!(fallback.requests().len(), 1);
    }

    fn fallback_entry(
        provider: &str,
        model: &str,
        base_url: Option<String>,
        api_key: Option<&str>,
    ) -> crate::config::HubBotFallbackEntry {
        crate::config::HubBotFallbackEntry {
            provider: provider.to_owned(),
            model: model.to_owned(),
            base_url,
            api_key: api_key.map(str::to_owned),
        }
    }

    #[tokio::test]
    async fn three_entry_chain_fails_over_sequentially_until_one_succeeds() {
        let primary =
            MockHttpServer::start(|_| (429, json!({"error": {"message": "rate limited"}}))).await;
        let first =
            MockHttpServer::start(|_| (500, json!({"error": {"message": "first down"}}))).await;
        let second = MockHttpServer::start(|_| (200, openai_reply("second fallback reply"))).await;
        let client =
            openai_client(primary.url("/v1"), Duration::from_secs(5)).with_fallbacks(vec![
                openai_client(first.url("/v1"), Duration::from_secs(5)),
                openai_client(second.url("/v1"), Duration::from_secs(5)),
            ]);
        assert!(client.has_fallback());
        assert_eq!(client.fallback_count(), 2);
        let response = client
            .complete(
                &[LlmMessage::user("ping")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("second fallback completion");
        assert_eq!(response.text, "second fallback reply");
        assert_eq!(primary.requests().len(), 1);
        assert_eq!(first.requests().len(), 1);
        assert_eq!(second.requests().len(), 1);
    }

    #[tokio::test]
    async fn chain_stops_at_the_first_successful_fallback() {
        let primary =
            MockHttpServer::start(|_| (503, json!({"error": {"message": "primary down"}}))).await;
        let first = MockHttpServer::start(|_| (200, openai_reply("first fallback reply"))).await;
        let second = MockHttpServer::start(|_| (200, openai_reply("second fallback reply"))).await;
        let client =
            openai_client(primary.url("/v1"), Duration::from_secs(5)).with_fallbacks(vec![
                openai_client(first.url("/v1"), Duration::from_secs(5)),
                openai_client(second.url("/v1"), Duration::from_secs(5)),
            ]);
        let response = client
            .complete(
                &[LlmMessage::user("ping")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("first fallback completion");
        assert_eq!(response.text, "first fallback reply");
        assert_eq!(first.requests().len(), 1);
        assert_eq!(
            second.requests().len(),
            0,
            "a later fallback must not run once an earlier one succeeded"
        );
    }

    #[tokio::test]
    async fn cancellation_on_primary_or_a_fallback_aborts_the_rest_of_the_chain() {
        // Cancelled while the primary is in flight: no fallback runs.
        let (primary_url, primary_task) = start_hanging_server().await;
        let first = MockHttpServer::start(|_| (200, openai_reply("first"))).await;
        let second = MockHttpServer::start(|_| (200, openai_reply("second"))).await;
        let client = openai_client(primary_url, Duration::from_secs(30)).with_fallbacks(vec![
            openai_client(first.url("/v1"), Duration::from_secs(5)),
            openai_client(second.url("/v1"), Duration::from_secs(5)),
        ]);
        let token = CancellationToken::new();
        let cancel = token.clone();
        tokio::spawn(async move {
            tokio::time::sleep(Duration::from_millis(50)).await;
            cancel.cancel();
        });
        let error = client
            .complete(&[LlmMessage::user("ping")], &[], None, token)
            .await
            .expect_err("cancelled primary");
        assert_eq!(error, LlmError::Cancelled);
        assert_eq!(first.requests().len(), 0);
        assert_eq!(second.requests().len(), 0);
        primary_task.abort();

        // Cancelled while fallback #1 is in flight: fallback #2 never runs.
        let primary =
            MockHttpServer::start(|_| (503, json!({"error": {"message": "primary down"}}))).await;
        let (first_url, first_task) = start_hanging_server().await;
        let second = MockHttpServer::start(|_| (200, openai_reply("second"))).await;
        let client =
            openai_client(primary.url("/v1"), Duration::from_secs(5)).with_fallbacks(vec![
                openai_client(first_url, Duration::from_secs(30)),
                openai_client(second.url("/v1"), Duration::from_secs(5)),
            ]);
        let token = CancellationToken::new();
        let cancel = token.clone();
        tokio::spawn(async move {
            tokio::time::sleep(Duration::from_millis(150)).await;
            cancel.cancel();
        });
        let error = client
            .complete(&[LlmMessage::user("ping")], &[], None, token)
            .await
            .expect_err("cancelled fallback #1");
        assert_eq!(error, LlmError::Cancelled);
        assert_eq!(primary.requests().len(), 1);
        assert_eq!(
            second.requests().len(),
            0,
            "cancellation must abort the chain without trying later fallbacks"
        );
        first_task.abort();
    }

    #[tokio::test]
    async fn exhausted_chain_combines_failures_in_order_without_secrets() {
        let primary =
            MockHttpServer::start(|_| (503, json!({"error": {"message": "primary down"}}))).await;
        let first =
            MockHttpServer::start(|_| (500, json!({"error": {"message": "first broke"}}))).await;
        let second =
            MockHttpServer::start(|_| (502, json!({"error": {"message": "second broke"}}))).await;
        let client =
            openai_client(primary.url("/v1"), Duration::from_secs(5)).with_fallbacks(vec![
                openai_client(first.url("/v1"), Duration::from_secs(5)),
                openai_client(second.url("/v1"), Duration::from_secs(5)),
            ]);
        let error = client
            .complete(
                &[LlmMessage::user("ping")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect_err("whole chain fails");
        let LlmError::Provider(message) = error else {
            panic!("expected a combined provider error");
        };
        assert!(
            message.contains("all 2 fallback LLM completions failed"),
            "{message}"
        );
        let first_at = message.find("#1 ").expect("first fallback summary");
        let second_at = message.find("#2 ").expect("second fallback summary");
        assert!(
            first_at < second_at,
            "summaries must keep chain order: {message}"
        );
        assert!(!message.contains(API_SECRET), "{message}");
    }

    async fn capture_failover_events<F: std::future::Future>(
        future: F,
    ) -> (F::Output, Vec<LlmFailoverEvent>) {
        let events = Arc::new(Mutex::new(Vec::new()));
        let sink = Arc::clone(&events);
        let output = scope_failover_observer(
            Arc::new(move |event| sink.lock().unwrap().push(event)),
            future,
        )
        .await;
        let events = events.lock().unwrap().clone();
        (output, events)
    }

    #[test]
    fn should_cooldown_error_matches_only_provider_availability_failures() {
        for error in [
            LlmError::Timeout { milliseconds: 100 },
            LlmError::Provider("HTTP 503 service unavailable".to_owned()),
            LlmError::Provider("HTTP 429 rate limit exceeded".to_owned()),
            LlmError::Provider("HTTP 529 overloaded".to_owned()),
            LlmError::Provider("HTTP 408 request timeout".to_owned()),
            LlmError::Provider("rate limit: exceeded TPM".to_owned()),
            LlmError::Provider("exceeded RPM".to_owned()),
            LlmError::Provider("insufficient quota".to_owned()),
            LlmError::Provider("context window overflow on HTTP 429 rate limit".to_owned()),
            LlmError::Provider("overloaded_error".to_owned()),
            LlmError::Provider("upstream at capacity".to_owned()),
            LlmError::Provider("connection reset by peer".to_owned()),
            LlmError::Provider("transport error: unexpected eof".to_owned()),
        ] {
            assert!(
                should_cooldown_error(&error),
                "should cool down on provider availability failure: {error}"
            );
        }
        for error in [
            LlmError::Cancelled,
            LlmError::UnsupportedProvider("unknown".to_owned()),
            LlmError::InvalidConfig("bad config".to_owned()),
            LlmError::EmptyMessages,
            LlmError::Provider("HTTP 400 bad request".to_owned()),
            LlmError::Provider("HTTP 401 unauthorized".to_owned()),
            LlmError::Provider("HTTP 403 forbidden".to_owned()),
            LlmError::Provider("HTTP 404 not found".to_owned()),
            LlmError::Provider("HTTP 405 method not allowed".to_owned()),
            LlmError::Provider("HTTP 422 unprocessable entity".to_owned()),
            LlmError::Provider(
                "context_length_exceeded: maximum context length is 128000".to_owned(),
            ),
            LlmError::Provider("prompt is too long: 999 tokens".to_owned()),
            LlmError::Provider("HTTP 413 payload too large".to_owned()),
            LlmError::Provider("reasoning_effort is unsupported".to_owned()),
            LlmError::Provider("HTTP 400 reasoning effort unsupported".to_owned()),
            LlmError::Provider("something completely unknown happened".to_owned()),
            LlmError::Provider("provider error: mystery".to_owned()),
        ] {
            assert!(
                !should_cooldown_error(&error),
                "must not cool down on client/unknown error: {error}"
            );
        }
    }

    #[tokio::test]
    async fn mock_provider_statuses_classify_cooldown_eligibility() {
        for (status, message, expected) in [
            (503, "upstream over capacity", true),
            (429, "rate limit exceeded", true),
            (400, "invalid request", false),
            (
                400,
                "context_length_exceeded: maximum context length is 128000",
                false,
            ),
        ] {
            let body = json!({"error": {"message": message}});
            let server = MockHttpServer::start(move |_| (status, body.clone())).await;
            let client = openai_client(server.url("/v1"), Duration::from_secs(5));
            let error = client
                .complete(
                    &[LlmMessage::user("ping")],
                    &[],
                    None,
                    CancellationToken::new(),
                )
                .await
                .expect_err("non-2xx status must fail");
            assert_eq!(
                should_cooldown_error(&error),
                expected,
                "status {status}: {error}"
            );
        }
    }

    #[tokio::test]
    async fn round_two_skips_cooled_primary_with_zero_http_and_observer_event() {
        let primary =
            MockHttpServer::start(|_| (503, json!({"error": {"message": "primary down"}}))).await;
        let fallback = MockHttpServer::start(|_| (200, openai_reply("fallback reply"))).await;
        let primary_base = primary.url("/v1");
        let registry = Arc::new(ProviderCooldownRegistry::new(Duration::from_secs(60)));
        let client = openai_client(primary_base.clone(), Duration::from_secs(5))
            .with_fallback(Some(openai_client(
                fallback.url("/v1"),
                Duration::from_secs(5),
            )))
            .with_cooldown_registry(Arc::clone(&registry));

        let first = client
            .complete(
                &[LlmMessage::user("round one")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("round one fallback");
        assert_eq!(first.text, "fallback reply");
        assert_eq!(primary.requests().len(), 1);
        assert_eq!(fallback.requests().len(), 1);

        let (second, events) = capture_failover_events(client.complete(
            &[LlmMessage::user("round two")],
            &[],
            None,
            CancellationToken::new(),
        ))
        .await;
        assert_eq!(second.expect("round two fallback").text, "fallback reply");
        assert_eq!(
            primary.requests().len(),
            1,
            "round two must skip the cooled primary with zero HTTP requests"
        );
        assert_eq!(fallback.requests().len(), 2);
        assert_eq!(events.len(), 1, "{events:?}");
        assert_eq!(events[0].error_kind, "provider");
        assert_eq!(events[0].fallback_index, 1);
        assert_eq!(events[0].from_provider, "openai");
        assert_eq!(events[0].to_provider, "openai");
        assert!(!format!("{events:?}").contains(API_SECRET));
        assert_eq!(
            registry.is_cooled_down(
                &ProviderCooldownKey::new("openai", "glm-5.3", primary_base),
                Instant::now(),
            ),
            Some("provider"),
            "a skipped provider keeps its cooldown"
        );
    }

    #[tokio::test]
    async fn cooldown_expiry_retries_primary_and_success_clears_it() {
        let primary_calls = Arc::new(AtomicUsize::new(0));
        let counter = Arc::clone(&primary_calls);
        let primary = MockHttpServer::start(move |_| {
            if counter.fetch_add(1, std::sync::atomic::Ordering::SeqCst) == 0 {
                (
                    503,
                    json!({"error": {"message": "temporarily unavailable"}}),
                )
            } else {
                (200, openai_reply("primary recovered"))
            }
        })
        .await;
        let fallback = MockHttpServer::start(|_| (200, openai_reply("fallback reply"))).await;
        let primary_base = primary.url("/v1");
        let registry = Arc::new(ProviderCooldownRegistry::new(Duration::from_millis(200)));
        let client = openai_client(primary_base.clone(), Duration::from_secs(5))
            .with_fallback(Some(openai_client(
                fallback.url("/v1"),
                Duration::from_secs(5),
            )))
            .with_cooldown_registry(Arc::clone(&registry));

        client
            .complete(
                &[LlmMessage::user("one")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("fallback on first failure");
        client
            .complete(
                &[LlmMessage::user("two")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("cached fallback during cooldown");
        assert_eq!(primary.requests().len(), 1);
        assert_eq!(fallback.requests().len(), 2);

        tokio::time::sleep(Duration::from_millis(260)).await;
        let recovered = client
            .complete(
                &[LlmMessage::user("three")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("primary retried after expiry");
        assert_eq!(recovered.text, "primary recovered");
        assert_eq!(primary.requests().len(), 2);
        assert_eq!(fallback.requests().len(), 2);
        assert!(
            registry
                .is_cooled_down(
                    &ProviderCooldownKey::new("openai", "glm-5.3", primary_base),
                    Instant::now(),
                )
                .is_none(),
            "successful recovery must clear the primary cooldown"
        );
    }

    #[tokio::test]
    async fn multi_fallback_round_two_skips_both_cooled_primary_and_first_fallback() {
        let primary =
            MockHttpServer::start(|_| (503, json!({"error": {"message": "primary down"}}))).await;
        let first =
            MockHttpServer::start(|_| (503, json!({"error": {"message": "first down"}}))).await;
        let second = MockHttpServer::start(|_| (200, openai_reply("backup reply"))).await;
        let primary_base = primary.url("/v1");
        let first_base = first.url("/v1");
        let registry = Arc::new(ProviderCooldownRegistry::new(Duration::from_secs(60)));
        let client = HubBotLlmClient::new(
            "zai",
            "glm-5.3-flash",
            primary_base,
            API_SECRET,
            Duration::from_secs(5),
        )
        .expect("primary client")
        .with_fallbacks(vec![
            HubBotLlmClient::new(
                "zai",
                "glm-5.3",
                first.url("/v1"),
                API_SECRET,
                Duration::from_secs(5),
            )
            .expect("first fallback"),
            HubBotLlmClient::new(
                "openai",
                "gpt-backup",
                second.url("/v1"),
                API_SECRET,
                Duration::from_secs(5),
            )
            .expect("second fallback"),
        ])
        .with_cooldown_registry(Arc::clone(&registry));

        let round_one = client
            .complete(
                &[LlmMessage::user("round one")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("round one backup");
        assert_eq!(round_one.text, "backup reply");
        assert_eq!(primary.requests().len(), 1);
        assert_eq!(first.requests().len(), 1);
        assert_eq!(second.requests().len(), 1);

        let (round_two, events) = capture_failover_events(client.complete(
            &[LlmMessage::user("round two")],
            &[],
            None,
            CancellationToken::new(),
        ))
        .await;
        assert_eq!(round_two.expect("round two backup").text, "backup reply");
        assert_eq!(
            primary.requests().len(),
            1,
            "cooled primary must not be hit in round two"
        );
        assert_eq!(
            first.requests().len(),
            1,
            "cooled first fallback must not be hit in round two"
        );
        assert_eq!(second.requests().len(), 2);
        assert_eq!(events.len(), 1, "{events:?}");
        assert_eq!(events[0].from_provider, "zai");
        assert_eq!(events[0].from_model, "glm-5.3-flash");
        assert_eq!(events[0].to_provider, "openai");
        assert_eq!(events[0].to_model, "gpt-backup");
        assert_eq!(events[0].error_kind, "provider");
        assert_eq!(events[0].fallback_index, 2);
        let now = Instant::now();
        assert!(
            registry
                .is_cooled_down(&ProviderCooldownKey::new("zai", "glm-5.3", first_base), now,)
                .is_some()
        );
        assert!(
            registry
                .is_cooled_down(
                    &ProviderCooldownKey::new("openai", "gpt-backup", second.url("/v1"),),
                    now,
                )
                .is_none(),
            "the answering fallback clears its own cooldown"
        );
    }

    #[tokio::test]
    async fn fail_open_all_cooled_probes_earliest_expiry_and_recovers() {
        let primary = MockHttpServer::start(|_| (200, openai_reply("primary reply"))).await;
        let fallback = MockHttpServer::start(|_| (200, openai_reply("fallback reply"))).await;
        let primary_base = primary.url("/v1");
        let fallback_base = fallback.url("/v1");
        let registry = Arc::new(ProviderCooldownRegistry::new(Duration::from_secs(60)));
        let now = Instant::now();
        // Fallback expires first even though it is later in chain order, so a
        // fail-closed or chain-order walk would probe the primary instead.
        registry.record_failure(
            &ProviderCooldownKey::new("openai", "glm-5.3", fallback_base.clone()),
            "provider",
            now,
        );
        registry.record_failure(
            &ProviderCooldownKey::new("openai", "glm-5.3", primary_base.clone()),
            "timeout",
            now + Duration::from_millis(10),
        );
        let client = openai_client(primary_base, Duration::from_secs(5))
            .with_fallback(Some(openai_client(
                fallback_base.clone(),
                Duration::from_secs(5),
            )))
            .with_cooldown_registry(Arc::clone(&registry));

        let (response, events) = capture_failover_events(client.complete(
            &[LlmMessage::user("all cooled")],
            &[],
            None,
            CancellationToken::new(),
        ))
        .await;
        assert_eq!(response.expect("fail-open probe").text, "fallback reply");
        assert_eq!(
            primary.requests().len(),
            0,
            "earliest-expiry fallback must be probed before the cooled primary"
        );
        assert_eq!(fallback.requests().len(), 1);
        assert_eq!(events.len(), 1, "{events:?}");
        assert_eq!(events[0].fallback_index, 1);
        assert_eq!(events[0].error_kind, "provider");
        assert!(
            registry
                .is_cooled_down(
                    &ProviderCooldownKey::new("openai", "glm-5.3", fallback_base),
                    Instant::now(),
                )
                .is_none(),
            "the recovered provider clears its cooldown"
        );
        assert!(
            registry
                .is_cooled_down(
                    &ProviderCooldownKey::new("openai", "glm-5.3", primary.url("/v1")),
                    Instant::now(),
                )
                .is_some(),
            "the skipped cooled provider keeps its cooldown"
        );
    }

    #[tokio::test]
    async fn fail_open_primary_in_phase_two_preserves_last_attempt_timeout() {
        let (primary_url, primary_task) = start_hanging_server().await;
        let fallback =
            MockHttpServer::start(|_| (503, json!({"error": {"message": "service unavailable"}})))
                .await;
        let fallback_base = fallback.url("/v1");
        let registry = Arc::new(ProviderCooldownRegistry::new(Duration::from_secs(60)));
        let now = Instant::now();
        // Fallback is probed first in Phase 2, the cooled primary last.
        registry.record_failure(
            &ProviderCooldownKey::new("openai", "glm-5.3", fallback_base),
            "provider",
            now,
        );
        registry.record_failure(
            &ProviderCooldownKey::new("openai", "glm-5.3", primary_url.clone()),
            "provider",
            now + Duration::from_millis(10),
        );
        let client = openai_client(primary_url, Duration::from_millis(120))
            .with_fallback(Some(openai_client(
                fallback.url("/v1"),
                Duration::from_secs(5),
            )))
            .with_cooldown_registry(registry);
        let error = client
            .complete(
                &[LlmMessage::user("all fail")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect_err("every provider fails");
        assert!(
            matches!(error, LlmError::Timeout { .. }),
            "last failed attempt in probe order was a primary timeout: {error}"
        );
        assert_eq!(fallback.requests().len(), 1);
        primary_task.abort();
    }

    #[tokio::test]
    async fn cancelled_and_client_errors_never_cool_down_providers() {
        // Mid-flight cancellation on the primary must not record a cooldown.
        let (primary_url, primary_task) = start_hanging_server().await;
        let fallback = MockHttpServer::start(|_| (200, openai_reply("fallback reply"))).await;
        let registry = Arc::new(ProviderCooldownRegistry::new(Duration::from_secs(60)));
        let client = openai_client(primary_url.clone(), Duration::from_secs(30))
            .with_fallback(Some(openai_client(
                fallback.url("/v1"),
                Duration::from_secs(5),
            )))
            .with_cooldown_registry(Arc::clone(&registry));
        let token = CancellationToken::new();
        let cancel = token.clone();
        tokio::spawn(async move {
            tokio::time::sleep(Duration::from_millis(50)).await;
            cancel.cancel();
        });
        let cancelled = client
            .complete(&[LlmMessage::user("cancel")], &[], None, token)
            .await
            .expect_err("cancelled primary");
        assert_eq!(cancelled, LlmError::Cancelled);
        assert_eq!(fallback.requests().len(), 0);
        assert!(
            registry
                .is_cooled_down(
                    &ProviderCooldownKey::new("openai", "glm-5.3", primary_url),
                    Instant::now(),
                )
                .is_none(),
            "cancellation is not a provider failure"
        );
        primary_task.abort();

        // Plain HTTP 400 must never cool down the primary either.
        let bad_primary =
            MockHttpServer::start(|_| (400, json!({"error": {"message": "invalid request"}})))
                .await;
        let ok_fallback = MockHttpServer::start(|_| (200, openai_reply("fallback reply"))).await;
        let bad_primary_base = bad_primary.url("/v1");
        let registry = Arc::new(ProviderCooldownRegistry::new(Duration::from_secs(60)));
        let client = openai_client(bad_primary_base.clone(), Duration::from_secs(5))
            .with_fallback(Some(openai_client(
                ok_fallback.url("/v1"),
                Duration::from_secs(5),
            )))
            .with_cooldown_registry(Arc::clone(&registry));
        for _ in 0..2 {
            client
                .complete(
                    &[LlmMessage::user("bad request")],
                    &[],
                    None,
                    CancellationToken::new(),
                )
                .await
                .expect("fallback after client error");
        }
        assert_eq!(
            bad_primary.requests().len(),
            2,
            "a plain 400 must be retried on the primary every round"
        );
        assert_eq!(ok_fallback.requests().len(), 2);
        assert!(
            registry
                .is_cooled_down(
                    &ProviderCooldownKey::new("openai", "glm-5.3", bad_primary_base),
                    Instant::now(),
                )
                .is_none()
        );
    }

    #[test]
    fn cooldown_registry_propagates_recursively_regardless_of_builder_order() {
        let registry = Arc::new(ProviderCooldownRegistry::new(Duration::from_secs(60)));
        let nested_fallback = openai_client(
            "http://nested.example/v1".to_owned(),
            Duration::from_secs(5),
        );
        let fallback = openai_client(
            "http://fallback.example/v1".to_owned(),
            Duration::from_secs(5),
        )
        .with_fallback(Some(nested_fallback));
        let registry_first = openai_client(
            "http://primary.example/v1".to_owned(),
            Duration::from_secs(5),
        )
        .with_cooldown_registry(Arc::clone(&registry))
        .with_fallbacks(vec![fallback]);
        assert!(Arc::ptr_eq(&registry_first.cooldowns, &registry));
        assert!(Arc::ptr_eq(
            &registry_first.fallbacks[0].cooldowns,
            &registry
        ));
        assert!(Arc::ptr_eq(
            &registry_first.fallbacks[0].fallbacks[0].cooldowns,
            &registry
        ));

        let fallback_after = openai_client(
            "http://fallback-two.example/v1".to_owned(),
            Duration::from_secs(5),
        )
        .with_fallback(Some(openai_client(
            "http://nested-two.example/v1".to_owned(),
            Duration::from_secs(5),
        )));
        let fallback_first = openai_client(
            "http://primary-two.example/v1".to_owned(),
            Duration::from_secs(5),
        )
        .with_fallback(Some(fallback_after))
        .with_cooldown_registry(Arc::clone(&registry));
        assert!(Arc::ptr_eq(&fallback_first.cooldowns, &registry));
        assert!(Arc::ptr_eq(
            &fallback_first.fallbacks[0].cooldowns,
            &registry
        ));
        assert!(Arc::ptr_eq(
            &fallback_first.fallbacks[0].fallbacks[0].cooldowns,
            &registry
        ));
    }

    #[tokio::test]
    async fn zero_cooldown_duration_keeps_legacy_always_try_primary_order() {
        let primary =
            MockHttpServer::start(|_| (503, json!({"error": {"message": "primary down"}}))).await;
        let fallback = MockHttpServer::start(|_| (200, openai_reply("fallback reply"))).await;
        let primary_base = primary.url("/v1");
        let registry = Arc::new(ProviderCooldownRegistry::new(Duration::ZERO));
        let client = openai_client(primary_base.clone(), Duration::from_secs(5))
            .with_fallback(Some(openai_client(
                fallback.url("/v1"),
                Duration::from_secs(5),
            )))
            .with_cooldown_registry(Arc::clone(&registry));
        for _ in 0..2 {
            let response = client
                .complete(
                    &[LlmMessage::user("ping")],
                    &[],
                    None,
                    CancellationToken::new(),
                )
                .await
                .expect("fallback completion");
            assert_eq!(response.text, "fallback reply");
        }
        assert_eq!(primary.requests().len(), 2);
        assert_eq!(fallback.requests().len(), 2);
        assert!(
            registry
                .is_cooled_down(
                    &ProviderCooldownKey::new("openai", "glm-5.3", primary_base),
                    Instant::now(),
                )
                .is_none(),
            "Duration::ZERO disables cooldown tracking entirely"
        );
    }

    #[test]
    fn from_config_chain_dedupes_pairs_and_skips_broken_entries() {
        let config = HubBotConfig {
            provider: "openai".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "gpt-test".to_owned(),
            base_url: "https://api.openai.com/v1".to_owned(),
            api_key: API_SECRET.to_owned(),
            // Legacy fields are ignored once the ordered chain is present.
            fallback_provider: Some("zai".to_owned()),
            fallback_model: Some("glm-legacy".to_owned()),
            fallback_api_key: Some("legacy-key".to_owned()),
            fallback_models: vec![
                fallback_entry(
                    "opencode",
                    "jev-1.13-free",
                    Some("https://opencode.ai/zen/v1/".to_owned()),
                    None,
                ),
                fallback_entry("totally-unknown", "m", None, None),
                fallback_entry("OpenAI", " gpt-test ", None, None),
                fallback_entry("opencode-zen", "jev-1.13-free", None, None),
                fallback_entry("none", "ignored", None, None),
                fallback_entry("openai", "gpt-mini", None, Some("  ")),
                fallback_entry("zai", "glm-5.3-air", None, Some("zai-explicit")),
                fallback_entry("zai", "glm-5.3-no-key", None, None),
            ],
            ..HubBotConfig::default()
        };
        let client = HubBotLlmClient::from_config(&config).expect("client");
        let pairs = client
            .fallbacks
            .iter()
            .map(|fb| (fb.provider.as_str(), fb.model.as_str()))
            .collect::<Vec<_>>();
        assert_eq!(
            pairs,
            vec![
                ("opencode", "jev-1.13-free"),
                ("openai", "gpt-mini"),
                ("zai", "glm-5.3-air"),
            ],
            "duplicates, disabled, and broken entries are skipped in order"
        );
        assert_eq!(client.fallback_count(), 3);
        assert_eq!(client.fallbacks[0].base_url, "https://opencode.ai/zen/v1");
        assert!(
            client.fallbacks[0].credential.is_empty(),
            "keyless opencode"
        );
        assert_eq!(
            client.fallbacks[1].credential, API_SECRET,
            "same-provider entry inherits the primary key"
        );
        assert_eq!(client.fallbacks[2].credential, "zai-explicit");
    }

    #[tokio::test]
    async fn from_config_chain_fails_open_past_a_broken_middle_entry() {
        let primary =
            MockHttpServer::start(|_| (503, json!({"error": {"message": "primary down"}}))).await;
        let first =
            MockHttpServer::start(|_| (500, json!({"error": {"message": "first down"}}))).await;
        let last = MockHttpServer::start(|_| (200, openai_reply("last entry reply"))).await;
        let config = HubBotConfig {
            provider: "openai".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "gpt-test".to_owned(),
            base_url: primary.url("/v1"),
            api_key: API_SECRET.to_owned(),
            fallback_models: vec![
                fallback_entry("opencode", "jev-1.13-free", Some(first.url("/v1")), None),
                // Missing required key for a different provider: skipped.
                fallback_entry("zai", "glm-5.3", None, None),
                fallback_entry(
                    "openai",
                    "gpt-backup",
                    Some(last.url("/v1")),
                    Some("backup-key"),
                ),
            ],
            ..HubBotConfig::default()
        };
        let client = HubBotLlmClient::from_config(&config).expect("client");
        assert_eq!(client.fallback_count(), 2);
        let response = client
            .complete(
                &[LlmMessage::user("ping")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("last entry completion");
        assert_eq!(response.text, "last entry reply");
        assert_eq!(primary.requests().len(), 1);
        assert_eq!(first.requests().len(), 1);
        assert_eq!(last.requests().len(), 1);
    }

    #[test]
    fn from_config_legacy_flat_fields_build_a_single_entry_chain() {
        let config = HubBotConfig {
            provider: "zai".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "glm-5.3".to_owned(),
            api_key: "zai-secret".to_owned(),
            fallback_provider: Some("OpenCode".to_owned()),
            fallback_model: Some(" jev-1.13-free ".to_owned()),
            fallback_base_url: Some("https://opencode.ai/zen/v1".to_owned()),
            ..HubBotConfig::default()
        };
        let client = HubBotLlmClient::from_config(&config).expect("client");
        assert_eq!(client.fallback_count(), 1);
        let fb = &client.fallbacks[0];
        assert_eq!(fb.provider, "opencode");
        assert_eq!(fb.model, "jev-1.13-free");
        assert!(
            fb.credential.is_empty(),
            "never inherits a cross-provider key"
        );

        let disabled = HubBotConfig {
            fallback_provider: Some("none".to_owned()),
            ..config
        };
        let client = HubBotLlmClient::from_config(&disabled).expect("client");
        assert!(!client.has_fallback());
    }

    #[test]
    fn context_overflow_classifier_accepts_overflow_and_rejects_rate_limit() {
        for message in [
            "context_length_exceeded: maximum context length is 128000",
            "This model's maximum context length is 8192 tokens",
            "prompt is too long: 213432 tokens > 200000",
            "204291 tokens exceeds maximum context length",
            "HTTP 413 payload too large",
        ] {
            assert!(
                is_context_overflow_llm_error(&LlmError::Provider(message.to_owned())),
                "should classify overflow: {message}"
            );
        }
        for message in [
            "HTTP 429 rate limit exceeded",
            "exceeded TPM limit",
            "TPM rate limit reached, retry later",
            "204291 tokens per minute rate limit reached",
            "quota exhausted",
            "internal server error",
        ] {
            assert!(
                !is_context_overflow_llm_error(&LlmError::Provider(message.to_owned())),
                "should reject non-overflow: {message}"
            );
        }
        assert!(!is_context_overflow_llm_error(&LlmError::Timeout {
            milliseconds: 1
        }));
    }

    fn post_compaction_wire_messages() -> Vec<LlmMessage> {
        vec![
            LlmMessage::system("fresh system prompt"),
            LlmMessage::user("ORIGINAL_TASK_USER_VERBATIM"),
            LlmMessage::user(
                "[Context Compaction Summary — Pi-style]\noriginal middle turns compressed",
            ),
            LlmMessage::assistant_tool_calls(
                "",
                vec![
                    LlmToolCall {
                        id: "call_list".to_owned(),
                        name: "list_tasks".to_owned(),
                        arguments: json!({"limit": 5}),
                    },
                    LlmToolCall {
                        id: "call_status".to_owned(),
                        name: "bot_status".to_owned(),
                        arguments: json!({"verbose": true}),
                    },
                ],
            ),
            LlmMessage::tool_results(vec![
                LlmToolResult {
                    call_id: "call_list".to_owned(),
                    tool_name: "list_tasks".to_owned(),
                    content: "업무 2건".to_owned(),
                    is_error: false,
                },
                LlmToolResult {
                    call_id: "call_status".to_owned(),
                    tool_name: "bot_status".to_owned(),
                    content: "봇 3대 온라인".to_owned(),
                    is_error: false,
                },
            ]),
        ]
    }

    #[tokio::test]
    async fn openai_post_compaction_wire_preserves_order_and_tool_pairing() {
        let server = MockHttpServer::start(|_| {
            (
                200,
                json!({
                    "id":"chatcmpl-post-compaction",
                    "object":"chat.completion",
                    "created":0,
                    "model":"glm-5.3",
                    "choices":[{"index":0,"message":{"role":"assistant","content":"완료"},"finish_reason":"stop"}],
                    "usage":{"prompt_tokens":10,"completion_tokens":2,"total_tokens":12}
                }),
            )
        })
        .await;
        let client = openai_client(server.url("/v1"), Duration::from_secs(2));
        client
            .complete(
                &post_compaction_wire_messages(),
                &test_tools(),
                None,
                CancellationToken::new(),
            )
            .await
            .expect("post-compaction OpenAI completion");

        let recorded = server.requests();
        assert_eq!(recorded.len(), 1);
        let body: Value = serde_json::from_str(&recorded[0].body).expect("request json");
        let messages = body["messages"].as_array().expect("messages array");
        let text_parts = |message: &Value| {
            message["content"]
                .as_str()
                .map(|text| vec![text.to_owned()])
                .or_else(|| {
                    message["content"].as_array().map(|parts| {
                        parts
                            .iter()
                            .filter(|part| part["type"] == "text")
                            .filter_map(|part| part["text"].as_str().map(str::to_owned))
                            .collect::<Vec<_>>()
                    })
                })
                .expect("text content")
        };
        assert_eq!(messages[0]["role"], "system");
        assert_eq!(text_parts(&messages[0]), vec!["fresh system prompt"]);
        assert_eq!(messages[1]["role"], "user");
        assert_eq!(
            text_parts(&messages[1]),
            vec![
                "ORIGINAL_TASK_USER_VERBATIM",
                "[Context Compaction Summary — Pi-style]\noriginal middle turns compressed",
            ],
            "rig may merge adjacent user messages, but their text parts must remain in order: {body}"
        );
        assert_eq!(messages[2]["role"], "assistant");
        let call_ids = messages[2]["tool_calls"]
            .as_array()
            .expect("assistant tool_calls")
            .iter()
            .map(|call| call["id"].as_str().expect("call id").to_owned())
            .collect::<Vec<_>>();
        assert_eq!(call_ids, vec!["call_list", "call_status"]);
        let result_ids = messages[3..]
            .iter()
            .map(|message| {
                assert_eq!(message["role"], "tool");
                message["tool_call_id"]
                    .as_str()
                    .expect("tool_call_id")
                    .to_owned()
            })
            .collect::<Vec<_>>();
        assert_eq!(
            result_ids, call_ids,
            "every tool result must pair 1:1 with a prior tool call without orphans: {body}"
        );
    }

    #[tokio::test]
    async fn anthropic_openscale_post_compaction_wire_preserves_order_and_tool_pairing() {
        let server = MockHttpServer::start(|_| {
            (
                200,
                anthropic_json_message(json!([{"type":"text","text":"완료"}]), "end_turn"),
            )
        })
        .await;
        let client = deferred_client(server.url(""), false);
        client
            .complete(
                &post_compaction_wire_messages(),
                &deferred_tool_defs(17),
                None,
                CancellationToken::new(),
            )
            .await
            .expect("post-compaction Anthropic completion");

        let recorded = server.requests();
        assert_eq!(recorded.len(), 1);
        let body: Value = serde_json::from_str(&recorded[0].body).expect("request json");
        assert_eq!(body["system"], "fresh system prompt");
        let wire = body["messages"].as_array().expect("anthropic messages");
        assert_eq!(
            wire.len(),
            3,
            "post-compaction wire roles must alternate: {body}"
        );
        assert_eq!(wire[0]["role"], "user");
        let first_user = wire[0]["content"].as_array().expect("first user content");
        assert_eq!(first_user[0]["type"], "text");
        assert_eq!(first_user[0]["text"], "ORIGINAL_TASK_USER_VERBATIM");
        assert_eq!(first_user[1]["type"], "text");
        assert!(
            first_user[1]["text"]
                .as_str()
                .is_some_and(|content| content.contains("Context Compaction Summary")),
            "summary user text must follow the original task verbatim: {body}"
        );

        assert_eq!(wire[1]["role"], "assistant");
        let assistant = wire[1]["content"].as_array().expect("assistant content");
        let call_ids = assistant
            .iter()
            .filter(|block| block["type"] == "tool_use")
            .map(|block| block["id"].as_str().expect("tool_use id").to_owned())
            .collect::<Vec<_>>();
        assert_eq!(call_ids, vec!["call_list", "call_status"]);

        assert_eq!(wire[2]["role"], "user");
        let results = wire[2]["content"]
            .as_array()
            .expect("tool result user content");
        let result_ids = results
            .iter()
            .filter(|block| block["type"] == "tool_result")
            .map(|block| {
                block["tool_use_id"]
                    .as_str()
                    .expect("tool_use_id")
                    .to_owned()
            })
            .collect::<Vec<_>>();
        assert_eq!(
            result_ids, call_ids,
            "every tool_result must pair 1:1 with a prior tool_use without orphans: {body}"
        );
    }

    #[tokio::test]
    async fn openai_compatible_parallel_tool_calls_decode_in_order() {
        let server = MockHttpServer::start(|request| {
            assert_eq!(request.method, "POST");
            assert_eq!(request.path, "/v1/chat/completions");
            (200, openai_tool_response())
        })
        .await;
        let client = openai_client(server.url("/v1"), Duration::from_secs(2));
        let response = client
            .complete(
                &[
                    LlmMessage::system("Use tools."),
                    LlmMessage::user("Check tasks and bots"),
                ],
                &test_tools(),
                Some(512),
                CancellationToken::new(),
            )
            .await
            .expect("completion");

        assert_eq!(response.tool_calls.len(), 2);
        assert_eq!(response.tool_calls[0].id, "call_list");
        assert_eq!(response.tool_calls[0].name, "list_tasks");
        assert_eq!(response.tool_calls[0].arguments["limit"], 5);
        assert_eq!(response.tool_calls[1].id, "call_status");
        assert_eq!(response.tool_calls[1].arguments["verbose"], true);
        assert_eq!(response.input_tokens, Some(11));
        assert_eq!(response.output_tokens, Some(7));

        let recorded = server.requests();
        assert_eq!(recorded.len(), 1);
        assert_eq!(
            recorded[0].headers.get("authorization").map(String::as_str),
            Some(format!("Bearer {API_SECRET}").as_str())
        );
        let body: Value = serde_json::from_str(&recorded[0].body).expect("request body");
        assert_eq!(body["model"], "glm-5.3");
        assert_eq!(body["tools"].as_array().expect("tools").len(), 2);
        assert_eq!(body["max_tokens"], 512);
    }

    async fn start_hanging_server() -> (String, JoinHandle<()>) {
        let listener = TcpListener::bind("127.0.0.1:0").await.expect("bind");
        let addr = listener.local_addr().expect("addr");
        let task = tokio::spawn(async move {
            loop {
                let Ok((mut socket, _)) = listener.accept().await else {
                    continue;
                };
                tokio::spawn(async move {
                    let mut buf = [0_u8; 1024];
                    // Read what the client sends, then intentionally never write a response.
                    let _ = socket.read(&mut buf).await;
                    std::future::pending::<()>().await;
                });
            }
        });
        (format!("http://{addr}/v1"), task)
    }

    async fn start_hanging_error_body_server() -> (String, JoinHandle<()>) {
        let listener = TcpListener::bind("127.0.0.1:0").await.expect("bind");
        let addr = listener.local_addr().expect("addr");
        let task = tokio::spawn(async move {
            loop {
                let Ok((mut socket, _)) = listener.accept().await else {
                    continue;
                };
                tokio::spawn(async move {
                    let _request = read_recorded_request(&mut socket).await;
                    let head = "HTTP/1.1 400 Bad Request\r\ncontent-type: application/json\r\ncontent-length: 128\r\nconnection: close\r\n\r\n";
                    if socket.write_all(head.as_bytes()).await.is_err() {
                        return;
                    }
                    std::future::pending::<()>().await;
                });
            }
        });
        (format!("http://{addr}"), task)
    }

    #[tokio::test]
    async fn per_turn_timeout_aborts_waiting_call() {
        let (base_url, server_task) = start_hanging_server().await;
        let client = openai_client(base_url, Duration::from_millis(25));
        let started = std::time::Instant::now();
        let error = client
            .complete(
                &[LlmMessage::user("wait")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect_err("timeout");
        assert!(matches!(error, LlmError::Timeout { .. }));
        assert!(started.elapsed() < Duration::from_secs(2));
        server_task.abort();
    }

    #[tokio::test]
    async fn cancellation_token_aborts_waiting_call_independently() {
        let (base_url, server_task) = start_hanging_server().await;
        let client = openai_client(base_url, Duration::from_secs(30));
        let token = CancellationToken::new();
        let cancel = token.clone();
        tokio::spawn(async move {
            tokio::time::sleep(Duration::from_millis(20)).await;
            cancel.cancel();
        });
        let started = std::time::Instant::now();
        let error = client
            .complete(&[LlmMessage::user("cancel me")], &[], None, token)
            .await
            .expect_err("cancelled");
        assert_eq!(error, LlmError::Cancelled);
        assert!(started.elapsed() < Duration::from_secs(2));
        server_task.abort();
    }

    #[tokio::test]
    async fn provider_errors_are_secret_redacted() {
        let secret = API_SECRET;
        let server = MockHttpServer::start(move |_| {
            (
                401,
                json!({"error":{"message":format!("invalid Bearer {secret}"),"type":"auth"}}),
            )
        })
        .await;
        let client = openai_client(server.url("/v1"), Duration::from_secs(2));
        let error = client
            .complete(
                &[LlmMessage::user("hello")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect_err("provider error");
        let rendered = error.to_string();
        assert!(!rendered.contains(secret));
        assert!(rendered.contains("‹SECRET_1›"));
    }

    #[test]
    fn opencode_client_defaults_base_url_model_and_runs_with_or_without_key() {
        // Keyless free-tier client: defaults apply and construction succeeds.
        let keyless = HubBotLlmClient::new("opencode", "", "", "", Duration::from_secs(5))
            .expect("keyless opencode client");
        assert_eq!(keyless.provider(), "opencode");
        assert_eq!(keyless.model(), "deepseek-v4.1-flash-free");
        assert_eq!(keyless.base_url(), "https://opencode.ai/zen/v1");

        // A free-tier model with an API key also constructs.
        let keyed = HubBotLlmClient::new(
            "opencode",
            "deepseek-v4.1-flash-free",
            "",
            "sk-opencode",
            Duration::from_secs(5),
        )
        .expect("keyed opencode client");
        assert_eq!(keyed.base_url(), "https://opencode.ai/zen/v1");

        // Aliases canonicalize onto the opencode provider with defaults.
        for alias in ["opencode-zen", "opencode.ai"] {
            let client = HubBotLlmClient::new(alias, "", "", "", Duration::from_secs(5))
                .expect("aliased opencode client");
            assert_eq!(client.provider(), "opencode", "alias={alias}");
            assert_eq!(client.model(), "deepseek-v4.1-flash-free");
            assert_eq!(client.base_url(), "https://opencode.ai/zen/v1");
        }

        // An explicit model and base URL are preserved.
        let explicit = HubBotLlmClient::new(
            "opencode",
            "big-pickle",
            "https://zen-mirror.example/v1",
            "",
            Duration::from_secs(5),
        )
        .expect("explicit opencode client");
        assert_eq!(explicit.model(), "big-pickle");
        assert_eq!(explicit.base_url(), "https://zen-mirror.example/v1");

        // Non-free OpenCode models still require a credential like every
        // other remote provider.
        let error =
            match HubBotLlmClient::new("opencode", "glm-5.3", "", "", Duration::from_secs(5)) {
                Ok(_) => panic!("non-free OpenCode model without a key must error"),
                Err(error) => error,
            };
        assert!(matches!(error, LlmError::InvalidConfig(_)));
    }

    #[tokio::test]
    async fn opencode_free_model_sends_bearer_only_when_keyed() {
        let completion = json!({
            "id":"chatcmpl-opencode",
            "object":"chat.completion",
            "created":0,
            "model":"deepseek-v4.1-flash-free",
            "choices":[{"index":0,"message":{"role":"assistant","content":"무료 모델 응답"},"finish_reason":"stop"}],
            "usage":{"prompt_tokens":3,"completion_tokens":2,"total_tokens":5}
        });
        let server = MockHttpServer::start(move |_| (200, completion.clone())).await;

        // Keyless free-tier call: no Authorization header at all.
        let keyless = HubBotLlmClient::new(
            "opencode",
            "deepseek-v4.1-flash-free",
            server.url("/zen/v1"),
            "",
            Duration::from_secs(2),
        )
        .expect("keyless opencode client");
        keyless
            .complete(
                &[LlmMessage::user("안녕")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("keyless opencode completion");
        let recorded = server.requests();
        assert_eq!(recorded.len(), 1);
        assert_eq!(recorded[0].method, "POST");
        assert_eq!(recorded[0].path, "/zen/v1/chat/completions");
        assert!(
            !recorded[0].headers.contains_key("authorization"),
            "keyless free model must not send an Authorization header: {:?}",
            recorded[0].headers
        );
        let body: Value = serde_json::from_str(&recorded[0].body).expect("request body");
        assert_eq!(body["model"], "deepseek-v4.1-flash-free");

        // Keyed call on the same server sends the Bearer header.
        let keyed = HubBotLlmClient::new(
            "opencode",
            "deepseek-v4.1-flash-free",
            server.url("/zen/v1"),
            "sk-opencode",
            Duration::from_secs(2),
        )
        .expect("keyed opencode client");
        keyed
            .complete(
                &[LlmMessage::user("안녕")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("keyed opencode completion");
        let recorded = server.requests();
        assert_eq!(recorded.len(), 2);
        assert_eq!(
            recorded[1].headers.get("authorization").map(String::as_str),
            Some("Bearer sk-opencode")
        );
    }

    #[test]
    fn config_construction_selects_api_key_or_oauth_token() {
        let mut config = HubBotConfig {
            provider: "z.ai".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "glm-5.3".to_owned(),
            api_key: "api-key".to_owned(),
            base_url: "https://api.z.ai/api/coding/paas/v4".to_owned(),
            ..HubBotConfig::default()
        };
        let client = HubBotLlmClient::from_config(&config).expect("api key client");
        assert_eq!(client.provider(), "zai");
        assert_eq!(client.model(), "glm-5.3");

        config.provider = "codex-oauth".to_owned();
        config.auth_type = "subscription".to_owned();
        config.api_key.clear();
        config.oauth_token = "oauth-token".to_owned();
        config.base_url = "http://127.0.0.1:8080/v1".to_owned();
        let client = HubBotLlmClient::from_config(&config).expect("oauth client");
        assert_eq!(client.provider(), "codex-oauth");
    }

    #[test]
    fn unsupported_provider_and_empty_messages_are_errors() {
        assert!(matches!(
            HubBotLlmClient::new("unknown-provider", "m", "", "key", Duration::from_secs(1)),
            Err(LlmError::UnsupportedProvider(_))
        ));
        let client = openai_client("http://127.0.0.1:1/v1".to_owned(), Duration::from_secs(1));
        let token = CancellationToken::new();
        let result = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .expect("runtime")
            .block_on(client.complete(&[], &[], None, token));
        assert_eq!(result.expect_err("empty"), LlmError::EmptyMessages);
    }

    #[tokio::test]
    async fn openai_compatible_serializes_native_assistant_tool_calls_and_tool_results() {
        let server = MockHttpServer::start(|_| {
            (
                200,
                json!({
                    "id":"chatcmpl-followup",
                    "object":"chat.completion",
                    "created":0,
                    "model":"glm-5.3",
                    "choices":[{
                        "index":0,
                        "message":{"role":"assistant","content":"모든 봇이 정상입니다."},
                        "finish_reason":"stop"
                    }],
                    "usage":{"prompt_tokens":20,"completion_tokens":8,"total_tokens":28}
                }),
            )
        })
        .await;
        let client = openai_client(server.url("/v1"), Duration::from_secs(2));
        let response = client
            .complete(
                &[
                    LlmMessage::system("Use tools."),
                    LlmMessage::user("Check tasks and bots"),
                    LlmMessage::assistant_tool_calls(
                        "",
                        vec![
                            LlmToolCall {
                                id: "call_list".to_owned(),
                                name: "list_tasks".to_owned(),
                                arguments: json!({"limit": 5}),
                            },
                            LlmToolCall {
                                id: "call_status".to_owned(),
                                name: "bot_status".to_owned(),
                                arguments: json!({"verbose": true}),
                            },
                        ],
                    ),
                    LlmMessage::tool_results(vec![
                        LlmToolResult {
                            call_id: "call_list".to_owned(),
                            tool_name: "list_tasks".to_owned(),
                            content: "업무 2건".to_owned(),
                            is_error: false,
                        },
                        LlmToolResult {
                            call_id: "call_status".to_owned(),
                            tool_name: "bot_status".to_owned(),
                            content: "봇 3대 온라인".to_owned(),
                            is_error: false,
                        },
                    ]),
                ],
                &test_tools(),
                Some(1024),
                CancellationToken::new(),
            )
            .await
            .expect("followup completion");
        assert_eq!(response.text, "모든 봇이 정상입니다.");

        let recorded = server.requests();
        assert_eq!(recorded.len(), 1);
        let body: Value = serde_json::from_str(&recorded[0].body).expect("request body");
        let messages = body["messages"].as_array().expect("messages array");

        let assistant_msg = messages
            .iter()
            .find(|msg| msg["role"] == "assistant")
            .expect("assistant tool_calls message");
        let tool_calls = assistant_msg["tool_calls"]
            .as_array()
            .expect("assistant tool_calls array");
        assert_eq!(tool_calls.len(), 2);
        assert_eq!(tool_calls[0]["id"], "call_list");
        assert_eq!(tool_calls[0]["function"]["name"], "list_tasks");
        assert_eq!(tool_calls[1]["id"], "call_status");
        assert_eq!(tool_calls[1]["function"]["name"], "bot_status");

        let tool_msgs = messages
            .iter()
            .filter(|msg| msg["role"] == "tool")
            .collect::<Vec<_>>();
        assert_eq!(tool_msgs.len(), 2);
        assert_eq!(tool_msgs[0]["tool_call_id"], "call_list");
        assert!(
            tool_msgs[0]["content"]
                .as_str()
                .is_some_and(|c| c.contains("업무 2건"))
        );
        assert_eq!(tool_msgs[1]["tool_call_id"], "call_status");
        assert!(
            tool_msgs[1]["content"]
                .as_str()
                .is_some_and(|c| c.contains("봇 3대 온라인"))
        );
    }

    #[tokio::test]
    async fn openai_compatible_omits_max_tokens_when_none() {
        let server = MockHttpServer::start(|_| {
            (
                200,
                json!({
                    "id":"chatcmpl-no-max",
                    "object":"chat.completion",
                    "created":0,
                    "model":"glm-5.3",
                    "choices":[{
                        "index":0,
                        "message":{"role":"assistant","content":"완료했습니다."},
                        "finish_reason":"stop"
                    }],
                    "usage":{"prompt_tokens":10,"completion_tokens":4,"total_tokens":14}
                }),
            )
        })
        .await;

        for provider in ["openai", "zai"] {
            let client = HubBotLlmClient::new(
                provider,
                "glm-5.3",
                server.url("/v1"),
                API_SECRET,
                Duration::from_secs(2),
            )
            .expect("client");
            let response = client
                .complete(
                    &[LlmMessage::user("상태 확인해줘")],
                    &[],
                    None,
                    CancellationToken::new(),
                )
                .await
                .expect("completion");
            assert_eq!(response.text, "완료했습니다.");
            assert!(!response.truncated);
        }

        let recorded = server.requests();
        assert_eq!(recorded.len(), 2);
        for req in recorded {
            let body: Value = serde_json::from_str(&req.body).expect("request body");
            assert!(
                body.get("max_tokens").is_none(),
                "OpenAI-compatible request must omit max_tokens when None: {body}"
            );
            assert!(
                body.get("max_completion_tokens").is_none(),
                "OpenAI-compatible request must omit max_completion_tokens when None: {body}"
            );
        }
    }

    #[tokio::test]
    async fn anthropic_defaults_max_tokens_when_none() {
        let server = MockHttpServer::start(|request| {
            assert_eq!(request.method, "POST");
            assert_eq!(request.path, "/v1/messages");
            (
                200,
                json!({
                    "id":"msg_test",
                    "type":"message",
                    "role":"assistant",
                    "model":"claude-sonnet-4-6",
                    "content":[{"type":"text","text":"안정적으로 동작 중입니다."}],
                    "stop_reason":"end_turn",
                    "usage":{"input_tokens":12,"output_tokens":6}
                }),
            )
        })
        .await;

        let client = HubBotLlmClient::new(
            "anthropic",
            "claude-sonnet-4-6",
            server.url(""),
            API_SECRET,
            Duration::from_secs(2),
        )
        .expect("anthropic client");
        let response = client
            .complete(
                &[LlmMessage::user("상태 알려줘")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("anthropic completion");
        assert_eq!(response.text, "안정적으로 동작 중입니다.");
        assert!(!response.truncated);

        let recorded = server.requests();
        assert_eq!(recorded.len(), 1);
        let body: Value = serde_json::from_str(&recorded[0].body).expect("request body");
        assert_eq!(body["max_tokens"], ANTHROPIC_DEFAULT_MAX_TOKENS);
    }

    fn anthropic_reasoning_ok() -> Value {
        json!({
            "id":"msg_reasoning",
            "type":"message",
            "role":"assistant",
            "model":"claude-sonnet-4-6",
            "content":[{"type":"text","text":"추론 완료."}],
            "stop_reason":"end_turn",
            "usage":{"input_tokens":12,"output_tokens":6}
        })
    }

    fn openai_reasoning_ok() -> Value {
        json!({
            "id":"chatcmpl-reasoning",
            "object":"chat.completion",
            "created":0,
            "model":"glm-5.3",
            "choices":[{
                "index":0,
                "message":{"role":"assistant","content":"추론 완료."},
                "finish_reason":"stop"
            }],
            "usage":{"prompt_tokens":10,"completion_tokens":4,"total_tokens":14}
        })
    }

    #[tokio::test]
    async fn anthropic_reasoning_effort_sets_thinking_budget_and_bumps_max_tokens() {
        let server = MockHttpServer::start(|_| (200, anthropic_reasoning_ok())).await;
        let client = HubBotLlmClient::new(
            "anthropic",
            "claude-sonnet-4-6",
            server.url(""),
            API_SECRET,
            Duration::from_secs(2),
        )
        .expect("anthropic client")
        .with_reasoning_effort(ReasoningEffort::High);
        let response = client
            .complete(
                &[LlmMessage::user("깊게 생각해서 답해줘")],
                &[],
                Some(100),
                CancellationToken::new(),
            )
            .await
            .expect("anthropic completion");
        assert_eq!(response.text, "추론 완료.");

        let recorded = server.requests();
        assert_eq!(recorded.len(), 1);
        let body: Value = serde_json::from_str(&recorded[0].body).expect("request body");
        assert_eq!(
            body["thinking"],
            json!({"type": "enabled", "budget_tokens": 8_192}),
            "high effort must request an explicit thinking budget"
        );
        // max_tokens must always cover the thinking budget plus visible-answer
        // headroom, even when the caller asked for far fewer tokens.
        assert_eq!(
            body["max_tokens"],
            8_192 + ANTHROPIC_THINKING_HEADROOM_TOKENS,
            "max_tokens must cover budget + headroom"
        );
    }

    #[tokio::test]
    async fn anthropic_thinking_medium_yields_at_least_16384_max_tokens() {
        // Regression for #221: with a 4096 medium thinking budget, max_tokens
        // must still leave >= 16384 so long tool-call JSON never truncates.
        let server = MockHttpServer::start(|_| (200, anthropic_reasoning_ok())).await;
        let client = HubBotLlmClient::new(
            "anthropic",
            "claude-sonnet-4-6",
            server.url(""),
            API_SECRET,
            Duration::from_secs(2),
        )
        .expect("anthropic client")
        .with_reasoning_effort(ReasoningEffort::Medium);
        client
            .complete(
                &[LlmMessage::user("중간 깊이로 답해줘")],
                &[],
                Some(100),
                CancellationToken::new(),
            )
            .await
            .expect("anthropic completion");

        let recorded = server.requests();
        assert_eq!(recorded.len(), 1);
        let body: Value = serde_json::from_str(&recorded[0].body).expect("request body");
        assert_eq!(body["thinking"]["budget_tokens"], 4_096);
        assert_eq!(
            body["max_tokens"],
            4_096 + ANTHROPIC_THINKING_HEADROOM_TOKENS
        );
        assert!(
            body["max_tokens"].as_u64().unwrap() >= 16_384,
            "medium thinking must produce max_tokens >= 16384, got {}",
            body["max_tokens"]
        );
    }

    #[tokio::test]
    async fn anthropic_reasoning_auto_and_off_omit_thinking() {
        for effort in [ReasoningEffort::Auto, ReasoningEffort::Off] {
            let server = MockHttpServer::start(|_| (200, anthropic_reasoning_ok())).await;
            let client = HubBotLlmClient::new(
                "anthropic",
                "claude-sonnet-4-6",
                server.url(""),
                API_SECRET,
                Duration::from_secs(2),
            )
            .expect("anthropic client")
            .with_reasoning_effort(effort);
            client
                .complete(
                    &[LlmMessage::user("기본 동작으로 답해줘")],
                    &[],
                    None,
                    CancellationToken::new(),
                )
                .await
                .expect("anthropic completion");
            let recorded = server.requests();
            assert_eq!(recorded.len(), 1);
            let body: Value = serde_json::from_str(&recorded[0].body).expect("request body");
            assert!(
                body.get("thinking").is_none(),
                "{effort} must send no thinking field: {body}"
            );
            assert_eq!(body["max_tokens"], ANTHROPIC_DEFAULT_MAX_TOKENS);
        }
    }

    fn gemini_request(
        model: &str,
        effort: ReasoningEffort,
        max_tokens: Option<u64>,
        include_reasoning: bool,
    ) -> CompletionRequest {
        let client = HubBotLlmClient::new(
            "gemini",
            model,
            "https://generativelanguage.googleapis.com",
            API_SECRET,
            Duration::from_secs(2),
        )
        .expect("gemini client")
        .with_reasoning_effort(effort);
        client
            .build_request(
                &[LlmMessage::user("깊게 생각해서 답해줘")],
                &[],
                max_tokens,
                include_reasoning,
            )
            .expect("gemini request")
    }

    fn gemini_thinking_budget(request: &CompletionRequest) -> Option<u64> {
        request
            .additional_params
            .as_ref()
            .and_then(|params| params.pointer("/generationConfig/thinkingConfig/thinkingBudget"))
            .and_then(Value::as_u64)
    }

    #[test]
    fn gemini_flash_auto_omits_thinking_config() {
        let request = gemini_request("gemini-2.5-flash", ReasoningEffort::Auto, Some(100), true);
        assert!(request.additional_params.is_none());
        assert_eq!(request.max_tokens, Some(100));
    }

    #[test]
    fn gemini_flash_off_sets_zero_thinking_budget() {
        let request = gemini_request("gemini-2.5-flash", ReasoningEffort::Off, Some(100), true);
        assert_eq!(gemini_thinking_budget(&request), Some(0));
        assert_eq!(request.max_tokens, Some(100));
    }

    #[test]
    fn gemini_flash_medium_sets_budget_and_max_tokens_headroom() {
        let request = gemini_request("gemini-2.5-flash", ReasoningEffort::Medium, Some(100), true);
        assert_eq!(gemini_thinking_budget(&request), Some(4_096));
        assert_eq!(request.max_tokens, Some(100 + 4_096));
    }

    #[test]
    fn gemini_flash_budgets_cover_minimal_low_high() {
        for (effort, budget) in [
            (ReasoningEffort::Minimal, 512),
            (ReasoningEffort::Low, 1_024),
            (ReasoningEffort::High, 8_192),
        ] {
            let request = gemini_request("gemini-2.5-flash", effort, Some(100), true);
            assert_eq!(gemini_thinking_budget(&request), Some(budget), "{effort}");
            assert_eq!(request.max_tokens, Some(100 + budget), "{effort}");
        }
    }

    #[test]
    fn gemini_pro_off_omits_thinking_config() {
        let request = gemini_request("gemini-2.5-pro", ReasoningEffort::Off, Some(100), true);
        assert!(request.additional_params.is_none());
        assert_eq!(request.max_tokens, Some(100));
    }

    #[test]
    fn gemini_pro_minimal_and_low_use_smallest_budget() {
        for effort in [ReasoningEffort::Minimal, ReasoningEffort::Low] {
            let request = gemini_request("gemini-2.5-pro", effort, Some(100), true);
            assert_eq!(gemini_thinking_budget(&request), Some(1_024), "{effort}");
            assert_eq!(request.max_tokens, Some(100 + 1_024), "{effort}");
        }
    }

    #[test]
    fn gemini_disabled_reasoning_omits_thinking_config() {
        let request = gemini_request(
            "gemini-2.5-flash",
            ReasoningEffort::Medium,
            Some(100),
            false,
        );
        assert!(request.additional_params.is_none());
        assert_eq!(request.max_tokens, Some(100));
    }

    #[test]
    fn gemini_xhigh_and_max_set_strongest_budget() {
        for effort in [ReasoningEffort::XHigh, ReasoningEffort::Max] {
            let request = gemini_request("gemini-2.5-flash", effort, Some(100), true);
            assert_eq!(gemini_thinking_budget(&request), Some(16_384), "{effort}");
            assert_eq!(request.max_tokens, Some(100 + 16_384), "{effort}");
        }
    }

    #[tokio::test]
    async fn gemini_wire_body_carries_thinking_config_and_max_tokens_headroom() {
        let server = MockHttpServer::start(|_| {
            (
                200,
                json!({
                    "candidates": [{
                        "content": {"role": "model", "parts": [{"text": "추론 완료."}]},
                        "finishReason": "STOP"
                    }],
                    "usageMetadata": {
                        "promptTokenCount": 10,
                        "candidatesTokenCount": 4,
                        "totalTokenCount": 14
                    },
                    "modelVersion": "gemini-2.5-flash"
                }),
            )
        })
        .await;
        let client = HubBotLlmClient::new(
            "gemini",
            "gemini-2.5-flash",
            server.url(""),
            API_SECRET,
            Duration::from_secs(2),
        )
        .expect("gemini client")
        .with_reasoning_effort(ReasoningEffort::Medium);
        let response = client
            .complete(
                &[LlmMessage::user("깊게 생각해서 답해줘")],
                &[],
                Some(100),
                CancellationToken::new(),
            )
            .await
            .expect("gemini completion");
        assert_eq!(response.text, "추론 완료.");
        let recorded = server.requests();
        assert_eq!(recorded.len(), 1);
        let body: Value = serde_json::from_str(&recorded[0].body).expect("request body");
        assert_eq!(
            body["generationConfig"]["thinkingConfig"],
            json!({"thinkingBudget": 4_096}),
            "medium effort must land in generationConfig.thinkingConfig: {body}"
        );
        assert_eq!(
            body["generationConfig"]["maxOutputTokens"],
            json!(100 + 4_096),
            "max_tokens must gain thinkingBudget headroom: {body}"
        );
    }

    #[tokio::test]
    async fn openai_compatible_reasoning_effort_sets_wire_field() {
        for (effort, expected) in [
            (ReasoningEffort::Low, "low"),
            (ReasoningEffort::Medium, "medium"),
            (ReasoningEffort::High, "high"),
            (ReasoningEffort::XHigh, "xhigh"),
            (ReasoningEffort::Max, "high"),
            (ReasoningEffort::Minimal, "minimal"),
        ] {
            let server = MockHttpServer::start(|_| (200, openai_reasoning_ok())).await;
            let client = HubBotLlmClient::new(
                "openai",
                "glm-5.3",
                server.url("/v1"),
                API_SECRET,
                Duration::from_secs(2),
            )
            .expect("openai client")
            .with_reasoning_effort(effort);
            client
                .complete(
                    &[LlmMessage::user("추론 수준으로 답해줘")],
                    &[],
                    None,
                    CancellationToken::new(),
                )
                .await
                .expect("openai completion");
            let recorded = server.requests();
            assert_eq!(recorded.len(), 1);
            let body: Value = serde_json::from_str(&recorded[0].body).expect("request body");
            assert_eq!(
                body["reasoning_effort"],
                Value::String(expected.to_owned()),
                "{effort} must map onto the {expected} wire word"
            );
        }
    }

    #[tokio::test]
    async fn reasoning_effort_reaches_the_fallbacks_too() {
        let failing = MockHttpServer::start(|_| (500, json!({"error": {"message": "down"}}))).await;
        let standby = MockHttpServer::start(|_| (200, openai_reasoning_ok())).await;
        let client = openai_client(failing.url("/v1"), Duration::from_secs(5))
            .with_fallbacks(vec![openai_client(
                standby.url("/v1"),
                Duration::from_secs(5),
            )])
            .with_reasoning_effort(ReasoningEffort::Low);
        client
            .complete(
                &[LlmMessage::user("추론 수준으로 답해줘")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("fallback completion");
        let recorded = standby.requests();
        let body: Value = serde_json::from_str(&recorded[0].body).expect("request body");
        assert_eq!(body["reasoning_effort"], "low", "{body}");
    }

    #[tokio::test]
    async fn openai_compatible_reasoning_auto_and_off_omit_wire_field() {
        for effort in [ReasoningEffort::Auto, ReasoningEffort::Off] {
            let server = MockHttpServer::start(|_| (200, openai_reasoning_ok())).await;
            let client = HubBotLlmClient::new(
                "zai",
                "glm-5.3",
                server.url("/v1"),
                API_SECRET,
                Duration::from_secs(2),
            )
            .expect("openai-compatible client")
            .with_reasoning_effort(effort);
            client
                .complete(
                    &[LlmMessage::user("기본 동작으로 답해줘")],
                    &[],
                    None,
                    CancellationToken::new(),
                )
                .await
                .expect("openai completion");
            let recorded = server.requests();
            assert_eq!(recorded.len(), 1);
            let body: Value = serde_json::from_str(&recorded[0].body).expect("request body");
            assert!(
                body.get("reasoning_effort").is_none(),
                "{effort} must send no reasoning_effort field: {body}"
            );
        }
    }

    #[tokio::test]
    async fn reasoning_rejection_retries_once_without_reasoning() {
        let calls = std::sync::Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let server = {
            let calls = std::sync::Arc::clone(&calls);
            MockHttpServer::start(move |_| {
                let call = calls.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                if call == 0 {
                    (
                        400,
                        json!({
                            "error": {
                                "message": "Invalid request: reasoning_effort is not supported by this model",
                                "type": "invalid_request_error"
                            }
                        }),
                    )
                } else {
                    (200, openai_reasoning_ok())
                }
            })
        }
        .await;
        let client = HubBotLlmClient::new(
            "openai",
            "glm-5.3",
            server.url("/v1"),
            API_SECRET,
            Duration::from_secs(2),
        )
        .expect("openai client")
        .with_reasoning_effort(ReasoningEffort::Medium);
        let response = client
            .complete(
                &[LlmMessage::user("이 모델은 추론 필드를 모른다")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("fallback retry must succeed");
        assert_eq!(response.text, "추론 완료.");

        let recorded = server.requests();
        assert_eq!(recorded.len(), 2, "exactly one reasoning-less retry");
        let first: Value = serde_json::from_str(&recorded[0].body).expect("first body");
        assert_eq!(first["reasoning_effort"], "medium");
        let second: Value = serde_json::from_str(&recorded[1].body).expect("second body");
        assert!(
            second.get("reasoning_effort").is_none(),
            "the retry must omit the rejected reasoning field: {second}"
        );
    }

    #[tokio::test]
    async fn non_reasoning_400_keeps_original_error_without_retry() {
        let server = MockHttpServer::start(|_| {
            (
                400,
                json!({"error": {"message": "HTTP 400 bad request: invalid message payload"}}),
            )
        })
        .await;
        let client = HubBotLlmClient::new(
            "openai",
            "glm-5.3",
            server.url("/v1"),
            API_SECRET,
            Duration::from_secs(2),
        )
        .expect("openai client")
        .with_reasoning_effort(ReasoningEffort::Medium);
        let error = client
            .complete(
                &[LlmMessage::user("일반 400은 재시도 없이 그대로")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect_err("plain 400 must keep failing");
        assert!(
            matches!(&error, LlmError::Provider(message) if message.contains("invalid message payload"))
        );
        assert_eq!(server.requests().len(), 1, "no retry for unrelated 400s");
    }

    #[test]
    fn reasoning_rejection_classifier_matches_only_reasoning_400s() {
        for message in [
            "400 - thinking is not supported by this model",
            "Invalid request: budget_tokens must be less than max_tokens",
            "unrecognized request argument: reasoning_effort",
            "extra_forbidden: reasoning effort field is not allowed",
        ] {
            assert!(
                is_reasoning_rejection(&LlmError::Provider(message.to_owned())),
                "should classify reasoning rejection: {message}"
            );
        }
        for message in [
            "HTTP 429 rate limit exceeded",
            "400 - invalid message payload",
            "context_length_exceeded: maximum context length is 128000",
        ] {
            assert!(
                !is_reasoning_rejection(&LlmError::Provider(message.to_owned())),
                "should reject non-reasoning errors: {message}"
            );
        }
        assert!(!is_reasoning_rejection(&LlmError::Timeout {
            milliseconds: 1
        }));
    }

    #[tokio::test]
    async fn finish_reason_length_sets_truncated_true() {
        let calls = std::sync::Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let server = {
            let calls = std::sync::Arc::clone(&calls);
            MockHttpServer::start(move |_| {
                let call = calls.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                if call == 0 {
                    (
                        200,
                        json!({
                            "id":"chatcmpl-trunc",
                            "object":"chat.completion",
                            "created":0,
                            "model":"glm-5.3",
                            "choices":[{
                                "index":0,
                                "message":{"role":"assistant","content":"루"},
                                "finish_reason":"length"
                            }],
                            "usage":{"prompt_tokens":100,"completion_tokens":4096,"total_tokens":4196}
                        }),
                    )
                } else {
                    (
                        200,
                        json!({
                            "id":"chatcmpl-stop",
                            "object":"chat.completion",
                            "created":0,
                            "model":"glm-5.3",
                            "choices":[{
                                "index":0,
                                "message":{"role":"assistant","content":"루틴이 정상 실행되었습니다."},
                                "finish_reason":"stop"
                            }],
                            "usage":{"prompt_tokens":100,"completion_tokens":15,"total_tokens":115}
                        }),
                    )
                }
            })
            .await
        };

        let client = openai_client(server.url("/v1"), Duration::from_secs(2));
        let truncated = client
            .complete(
                &[LlmMessage::user("루틴 실행은 했어?")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("truncated response");
        assert_eq!(truncated.text, "루");
        assert!(truncated.truncated);

        let normal = client
            .complete(
                &[LlmMessage::user("루틴 실행은 했어?")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("normal response");
        assert_eq!(normal.text, "루틴이 정상 실행되었습니다.");
        assert!(!normal.truncated);
    }

    /// Raw SSE mock server: emits `data:` frames on `POST
    /// /v1/chat/completions` according to `script` — one (delay-before,
    /// frame) pair at a time — then either stalls forever (`stall = true`)
    /// or closes the connection.
    async fn start_sse_server(
        script: Vec<(Duration, String)>,
        stall: bool,
    ) -> (String, JoinHandle<()>) {
        let listener = TcpListener::bind("127.0.0.1:0").await.expect("bind");
        let addr = listener.local_addr().expect("addr");
        let task = tokio::spawn(async move {
            loop {
                let Ok((mut socket, _)) = listener.accept().await else {
                    continue;
                };
                let script = script.clone();
                tokio::spawn(async move {
                    let mut buf = [0_u8; 8192];
                    // Drain the request head + body, then stream SSE frames.
                    let _ = socket.read(&mut buf).await;
                    let head = "HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\nconnection: close\r\n\r\n";
                    if socket.write_all(head.as_bytes()).await.is_err() {
                        return;
                    }
                    for (delay, frame) in script {
                        tokio::time::sleep(delay).await;
                        let event = format!("data: {frame}\n\n");
                        if socket.write_all(event.as_bytes()).await.is_err() {
                            return;
                        }
                    }
                    if stall {
                        std::future::pending::<()>().await;
                    }
                });
            }
        });
        (format!("http://{addr}/v1"), task)
    }

    fn sse_chunk(content: &str, finish_reason: Value) -> String {
        json!({
            "id":"chatcmpl-stream",
            "object":"chat.completion.chunk",
            "created":0,
            "model":"glm-5.3",
            "choices":[{
                "index":0,
                "delta":{"content":content},
                "finish_reason":finish_reason
            }]
        })
        .to_string()
    }

    #[tokio::test]
    async fn streaming_succeeds_past_idle_timeout_while_chunks_arrive() {
        // 5 chunks spaced 120ms apart (600ms total, well past one 260ms
        // idle window): every arriving chunk must reset the idle timer, so
        // the streamed reply completes with zero wall-clock cutoff.
        let pieces = ["허", "브", "봇", " 정", "상"];
        let mut script = Vec::new();
        for (index, piece) in pieces.iter().enumerate() {
            let finish = if index + 1 == pieces.len() {
                Value::String("stop".to_owned())
            } else {
                Value::Null
            };
            script.push((Duration::from_millis(120), sse_chunk(piece, finish)));
        }
        script.push((Duration::ZERO, "[DONE]".to_owned()));
        let (base_url, server_task) = start_sse_server(script, false).await;
        let client = openai_client(base_url, Duration::from_secs(30))
            .with_streaming(true)
            .with_idle_timeout(Duration::from_millis(260));
        let response = client
            .complete(
                &[LlmMessage::user("상태 스트리밍으로 알려줘")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("streamed completion");
        assert_eq!(response.text, "허브봇 정상");
        assert!(!response.truncated);
        server_task.abort();
    }

    #[tokio::test]
    async fn streaming_aborts_on_true_idle_stall() {
        // Headers + one chunk, then a permanent stall: the 150ms idle timeout
        // must abort the call quickly with LlmError::Timeout.
        let script = vec![(Duration::from_millis(10), sse_chunk("시", Value::Null))];
        let (base_url, server_task) = start_sse_server(script, true).await;
        let client = openai_client(base_url, Duration::from_secs(30))
            .with_streaming(true)
            .with_idle_timeout(Duration::from_millis(150));
        let started = std::time::Instant::now();
        let error = client
            .complete(
                &[LlmMessage::user(" stall")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect_err("idle stall must time out");
        assert!(matches!(error, LlmError::Timeout { .. }));
        assert!(started.elapsed() < Duration::from_secs(1));
        server_task.abort();
    }

    #[tokio::test]
    async fn streaming_respects_cancellation_token() {
        // A long idle window, but the token cancels mid-stream: the call
        // must end immediately with LlmError::Cancelled.
        let script = vec![(Duration::from_millis(10), sse_chunk("가", Value::Null))];
        let (base_url, server_task) = start_sse_server(script, true).await;
        let client = openai_client(base_url, Duration::from_secs(30))
            .with_streaming(true)
            .with_idle_timeout(Duration::from_secs(30));
        let token = CancellationToken::new();
        let cancel = token.clone();
        tokio::spawn(async move {
            tokio::time::sleep(Duration::from_millis(50)).await;
            cancel.cancel();
        });
        let started = std::time::Instant::now();
        let error = client
            .complete(&[LlmMessage::user("cancel mid-stream")], &[], None, token)
            .await
            .expect_err("cancelled mid-stream");
        assert_eq!(error, LlmError::Cancelled);
        assert!(started.elapsed() < Duration::from_secs(2));
        server_task.abort();
    }

    fn deferred_tool_defs(count: usize) -> Vec<LlmToolDef> {
        let core = [
            "list_peers",
            "list_tasks",
            "list_rooms",
            "read_room_messages",
            "list_bot_schedules",
            "list_missions",
            "list_memories",
            "send_message_to_bot",
            "create_and_assign_task",
            "upsert_bot_schedule",
            "update_bot_schedule_status",
            "todo_write",
            "read_spill",
        ];
        (0..count)
            .map(|index| LlmToolDef {
                name: if index < core.len() {
                    core[index].to_owned()
                } else {
                    format!("deferred_extra_{index}")
                },
                description: format!("tool {index}"),
                parameters: json!({"type":"object","properties":{}}),
            })
            .collect()
    }

    fn deferred_client(base_url: String, streaming: bool) -> HubBotLlmClient {
        HubBotLlmClient::new(
            "anthropic",
            "claude-sonnet-4-6",
            base_url,
            API_SECRET,
            Duration::from_secs(3),
        )
        .expect("deferred client")
        .with_deferred_tools(true)
        .with_streaming(streaming)
    }

    fn anthropic_json_message(content: Value, stop_reason: &str) -> Value {
        json!({
            "id":"msg_deferred",
            "type":"message",
            "role":"assistant",
            "model":"claude-sonnet-4-6",
            "content":content,
            "stop_reason":stop_reason,
            "usage":{"input_tokens":12,"output_tokens":6}
        })
    }

    fn read_recorded_request_head(raw: &[u8]) -> Option<(usize, usize)> {
        raw.windows(4)
            .position(|window| window == b"\r\n\r\n")
            .map(|end| {
                let head = String::from_utf8_lossy(&raw[..end]);
                let len = head
                    .lines()
                    .find_map(|line| {
                        let (name, value) = line.split_once(':')?;
                        name.trim()
                            .eq_ignore_ascii_case("content-length")
                            .then(|| value.trim().parse::<usize>().unwrap_or(0))
                    })
                    .unwrap_or(0);
                (end + 4, len)
            })
    }

    async fn read_recorded_request(
        socket: &mut tokio::net::TcpStream,
    ) -> crate::test_support::RecordedRequest {
        let mut buf = [0_u8; 8192];
        let mut raw = Vec::new();
        let mut needed = None;
        for _ in 0..128 {
            let read = socket.read(&mut buf).await.expect("read raw request");
            if read == 0 {
                break;
            }
            raw.extend_from_slice(&buf[..read]);
            if needed.is_none() {
                needed = read_recorded_request_head(&raw);
            }
            if let Some((body_start, len)) = needed
                && raw.len() >= body_start + len
            {
                break;
            }
        }
        let end = raw
            .windows(4)
            .position(|window| window == b"\r\n\r\n")
            .expect("request header end");
        let head = String::from_utf8_lossy(&raw[..end]).to_string();
        let mut lines = head.lines();
        let mut parts = lines.next().unwrap_or_default().split_whitespace();
        let method = parts.next().unwrap_or_default().to_string();
        let path = parts.next().unwrap_or_default().to_string();
        let mut headers = std::collections::HashMap::new();
        for line in lines {
            if let Some((name, value)) = line.split_once(':') {
                headers.insert(name.trim().to_ascii_lowercase(), value.trim().to_string());
            }
        }
        let (body_start, len) = needed.unwrap_or((end + 4, 0));
        let body = if raw.len() >= body_start + len {
            String::from_utf8_lossy(&raw[body_start..body_start + len]).to_string()
        } else {
            String::new()
        };
        crate::test_support::RecordedRequest {
            method,
            path,
            headers,
            body,
        }
    }

    async fn start_raw_response_server(
        responses: Vec<(u16, String, String)>,
    ) -> (
        String,
        std::sync::Arc<std::sync::Mutex<Vec<crate::test_support::RecordedRequest>>>,
        JoinHandle<()>,
    ) {
        start_scripted_raw_response_server(
            responses
                .into_iter()
                .map(|(status, content_type, body)| (status, content_type, body, Duration::ZERO))
                .collect(),
        )
        .await
    }

    async fn start_scripted_raw_response_server(
        responses: Vec<(u16, String, String, Duration)>,
    ) -> (
        String,
        std::sync::Arc<std::sync::Mutex<Vec<crate::test_support::RecordedRequest>>>,
        JoinHandle<()>,
    ) {
        let listener = TcpListener::bind("127.0.0.1:0").await.expect("bind");
        let addr = listener.local_addr().expect("addr");
        let recorded = std::sync::Arc::new(std::sync::Mutex::new(Vec::new()));
        let seen = std::sync::Arc::clone(&recorded);
        let task = tokio::spawn(async move {
            let mut index = 0_usize;
            loop {
                let Ok((mut socket, _)) = listener.accept().await else {
                    continue;
                };
                let responses = responses.clone();
                let seen = std::sync::Arc::clone(&seen);
                let response_index = index;
                index += 1;
                tokio::spawn(async move {
                    let request = read_recorded_request(&mut socket).await;
                    seen.lock().expect("recorded lock").push(request);
                    let Some((status, content_type, body, delay)) =
                        responses.get(response_index).or_else(|| responses.last())
                    else {
                        return;
                    };
                    tokio::time::sleep(*delay).await;
                    let response = format!(
                        "HTTP/1.1 {status} Response\r\ncontent-type: {content_type}\r\ncontent-length: {}\r\nconnection: close\r\n\r\n{body}",
                        body.len()
                    );
                    let _ = socket.write_all(response.as_bytes()).await;
                });
            }
        });
        (format!("http://{addr}"), recorded, task)
    }

    fn sse_frame(value: Value) -> String {
        let event = value["type"].as_str().expect("sse type");
        format!("event: {event}\ndata: {}\n\n", value)
    }

    fn sse_text_stream(text: &str, stop_reason: &str, output_tokens: u64) -> String {
        let mut out = String::new();
        out.push_str(&sse_frame(json!({"type":"message_start","message":{"id":"msg_sse","type":"message","role":"assistant","model":"claude-sonnet-4-6","content":[],"usage":{"input_tokens":12,"output_tokens":1}}})));
        out.push_str(&sse_frame(json!({"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}})));
        out.push_str(&sse_frame(json!({"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":text}})));
        out.push_str(&sse_frame(json!({"type":"content_block_stop","index":0})));
        out.push_str(&sse_frame(json!({"type":"message_delta","delta":{"stop_reason":stop_reason},"usage":{"output_tokens":output_tokens}})));
        out.push_str(&sse_frame(json!({"type":"message_stop"})));
        out
    }

    fn deferred_success_body(text: &str) -> String {
        anthropic_json_message(json!([{"type":"text","text":text}]), "end_turn").to_string()
    }

    fn recorded_requests(
        recorded: &std::sync::Arc<std::sync::Mutex<Vec<crate::test_support::RecordedRequest>>>,
    ) -> Vec<crate::test_support::RecordedRequest> {
        recorded.lock().expect("recorded lock").clone()
    }

    #[test]
    fn anthropic_endpoint_normalization_matches_spec() {
        assert_eq!(
            anthropic_messages_endpoint(""),
            "https://api.anthropic.com/v1/messages"
        );
        assert_eq!(
            anthropic_messages_endpoint("https://host/anthropic"),
            "https://host/anthropic/v1/messages"
        );
        assert_eq!(
            anthropic_messages_endpoint("https://host/anthropic/v1"),
            "https://host/anthropic/v1/messages"
        );
        assert_eq!(
            anthropic_messages_endpoint("https://host/proxy/messages/"),
            "https://host/proxy/v1/messages"
        );
        assert_eq!(
            anthropic_messages_endpoint("https://host/proxy/v1/messages/"),
            "https://host/proxy/v1/messages"
        );
        assert_eq!(
            anthropic_messages_endpoint("https://host/proxy/"),
            "https://host/proxy/v1/messages"
        );
    }

    fn gate_client(model: &str, base_url: &str) -> HubBotLlmClient {
        HubBotLlmClient::new(
            "anthropic",
            model,
            base_url,
            API_SECRET,
            Duration::from_secs(1),
        )
        .expect("client")
    }

    #[test]
    fn deferred_env_mode_child() {
        if std::env::var("HUBBOT_DEFERRED_ENV_MODE_CHILD")
            .ok()
            .as_deref()
            != Some("1")
        {
            return;
        }
        let mode = std::env::var("HUBBOT_DEFERRED_ENV_MODE").expect("mode");
        match mode.as_str() {
            "auto" => {
                assert!(
                    !gate_client("claude-sonnet-4-6", "https://example.com").deferred_enabled(16)
                );
                assert!(
                    !gate_client("claude-sonnet-4-6", "https://example.com").deferred_enabled(17)
                );
                assert!(
                    gate_client("deepseek/deepseek-v4.1-flash", "https://example.com")
                        .deferred_enabled(17)
                );
                assert!(
                    !gate_client("deepseek/deepseek-v4.1-flash", "https://example.com")
                        .deferred_enabled(16)
                );
                assert!(
                    gate_client("claude-sonnet-4-6", "https://api.openscale.so/anthropic")
                        .deferred_enabled(17)
                );
                assert!(
                    gate_client("claude-sonnet-4-6", "https://APi.openscale.SO/anthropic")
                        .deferred_enabled(17)
                );
                assert!(
                    !gate_client("claude-sonnet-4-6", "https://notapi.openscale.so/anthropic")
                        .deferred_enabled(17)
                );
                assert!(
                    !gate_client(
                        "claude-sonnet-4-6",
                        "https://api.openscale.so.evil/anthropic"
                    )
                    .deferred_enabled(17)
                );

                let openai = HubBotLlmClient::new(
                    "openai",
                    "deepseek/deepseek-v4.1-flash",
                    "https://api.openscale.so/v1",
                    API_SECRET,
                    Duration::from_secs(1),
                )
                .expect("openai client");
                assert!(!openai.deferred_enabled(17));
            }
            "off" => {
                assert!(
                    !gate_client("deepseek/deepseek-v4.1-flash", "https://api.openscale.so")
                        .deferred_enabled(17)
                );
                assert!(
                    gate_client("claude-sonnet-4-6", "https://example.com")
                        .with_deferred_tools(true)
                        .deferred_enabled(17)
                );
            }
            "on" => {
                assert!(
                    gate_client("claude-sonnet-4-6", "https://example.com").deferred_enabled(17)
                );
                assert!(
                    !gate_client("deepseek/deepseek-v4.1-flash", "https://api.openscale.so")
                        .with_deferred_tools(false)
                        .deferred_enabled(17)
                );
            }
            other => panic!("unknown child env mode {other}"),
        }
    }

    #[test]
    fn deferred_env_modes_are_verified_in_subprocesses() {
        for mode in ["auto", "off", "on"] {
            let mut command =
                std::process::Command::new(std::env::current_exe().expect("test binary"));
            command
                .arg("llm::tests::deferred_env_mode_child")
                .arg("--exact")
                .env("HUBBOT_DEFERRED_ENV_MODE_CHILD", "1")
                .env("HUBBOT_DEFERRED_ENV_MODE", mode)
                .env_remove(ENV_DEFERRED_TOOLS);
            match mode {
                "off" => {
                    command.env(ENV_DEFERRED_TOOLS, "0");
                }
                "on" => {
                    command.env(ENV_DEFERRED_TOOLS, "1");
                }
                _ => {}
            }
            let output = command.output().expect("spawn child test");
            assert!(
                output.status.success(),
                "child mode {mode} failed\nstdout:\n{}\nstderr:\n{}",
                String::from_utf8_lossy(&output.stdout),
                String::from_utf8_lossy(&output.stderr)
            );
        }
    }

    #[test]
    fn anthropic_message_normalization_merges_users_tools_and_omits_blank_assistant_text() {
        let client = deferred_client("http://127.0.0.1:1".to_owned(), false);
        let (system, wire) = client.anthropic_messages(
            &[
                LlmMessage::system("first"),
                LlmMessage::system("second"),
                LlmMessage::user("before"),
                LlmMessage::tool_results(vec![LlmToolResult {
                    call_id: "call_a".to_owned(),
                    tool_name: "deferred_extra_16".to_owned(),
                    content: "result".to_owned(),
                    is_error: false,
                }]),
                LlmMessage::user("after"),
                LlmMessage::assistant_tool_calls(
                    "",
                    vec![
                        LlmToolCall {
                            id: "call_b".to_owned(),
                            name: "deferred_extra_16".to_owned(),
                            arguments: json!({"x":1}),
                        },
                        LlmToolCall {
                            id: "call_c".to_owned(),
                            name: "deferred_extra_15".to_owned(),
                            arguments: json!({"y":2}),
                        },
                    ],
                ),
                LlmMessage {
                    role: LlmRole::Tool,
                    content: "tool fallback text".to_owned(),
                    tool_calls: Vec::new(),
                    tool_results: Vec::new(),
                },
                LlmMessage::user(""),
            ],
            &deferred_tool_defs(17),
        );

        assert_eq!(system.as_deref(), Some("first\nsecond"));
        assert_eq!(wire.len(), 3);
        let first_user = wire[0]["content"].as_array().expect("first user content");
        assert_eq!(first_user[0]["type"], "tool_result");
        assert_eq!(first_user[0]["tool_use_id"], "call_a");
        assert_eq!(first_user[1]["type"], "text");
        assert_eq!(first_user[1]["text"], "before");
        assert_eq!(first_user[2]["text"], "after");

        let assistant = wire[1]["content"].as_array().expect("assistant content");
        assert_eq!(assistant.len(), 2);
        assert!(assistant.iter().all(|block| block["type"] == "tool_use"));
        assert_eq!(assistant[0]["id"], "call_b");
        assert_eq!(assistant[1]["id"], "call_c");

        let fallback_user = wire[2]["content"]
            .as_array()
            .expect("fallback user content");
        assert_eq!(fallback_user.len(), 1);
        assert_eq!(fallback_user[0]["type"], "text");
        assert_eq!(fallback_user[0]["text"], "tool fallback text");
    }

    #[tokio::test]
    async fn deferred_request_payload_headers_core_intersection_and_url_normalization() {
        let (base_url, recorded, server_task) = start_raw_response_server(vec![(
            200,
            "application/json".to_owned(),
            deferred_success_body("ok"),
        )])
        .await;
        let client = deferred_client(format!("{base_url}/proxy/messages/"), false);
        let tools = deferred_tool_defs(17);
        let response = client
            .complete(
                &[LlmMessage::system("system prompt"), LlmMessage::user("run")],
                &tools,
                None,
                CancellationToken::new(),
            )
            .await
            .expect("deferred completion");
        assert_eq!(response.text, "ok");

        let requests = recorded_requests(&recorded);
        assert_eq!(requests.len(), 1);
        let request = &requests[0];
        assert_eq!(request.method, "POST");
        assert_eq!(request.path, "/proxy/v1/messages");
        assert_eq!(
            request.headers.get("x-api-key").map(String::as_str),
            Some(API_SECRET)
        );
        assert_eq!(
            request.headers.get("anthropic-version").map(String::as_str),
            Some("2023-06-01")
        );
        assert_eq!(
            request.headers.get("anthropic-beta").map(String::as_str),
            Some("advanced-tool-use-2025-11-20")
        );
        assert!(!request.headers.contains_key("authorization"));

        let body: Value = serde_json::from_str(&request.body).expect("request json");
        assert_eq!(body["system"], "system prompt");
        assert_eq!(body["max_tokens"], ANTHROPIC_DEFAULT_MAX_TOKENS);
        assert!(body.get("stream").is_none());
        let wire_tools = body["tools"].as_array().expect("tools array");
        assert_eq!(wire_tools.len(), 18);
        assert_eq!(wire_tools[0]["type"], "tool_search_tool_bm25_20251119");
        assert_eq!(wire_tools[0]["name"], "tool_search_tool_bm25");
        assert!(wire_tools[0].get("defer_loading").is_none());
        for (index, tool) in wire_tools.iter().skip(1).enumerate() {
            if index < 13 {
                assert!(
                    tool.get("defer_loading").is_none(),
                    "core tool {} must stay eager",
                    tool["name"]
                );
            } else {
                assert_eq!(tool["defer_loading"], true, "non-core tool must defer");
            }
        }
        assert_eq!(wire_tools[1]["name"], "list_peers");
        assert_eq!(wire_tools[17]["name"], "deferred_extra_16");
        assert_eq!(wire_tools[17]["input_schema"]["type"], "object");
        server_task.abort();
    }

    #[tokio::test]
    async fn tool_count_gate_uses_standard_path_at_sixteen_and_deferred_at_seventeen() {
        let (base_url, recorded, server_task) = start_raw_response_server(vec![
            (
                200,
                "application/json".to_owned(),
                deferred_success_body("sixteen"),
            ),
            (
                200,
                "application/json".to_owned(),
                deferred_success_body("seventeen"),
            ),
        ])
        .await;
        let client = deferred_client(base_url, false);
        client
            .complete(
                &[LlmMessage::user("sixteen")],
                &deferred_tool_defs(16),
                None,
                CancellationToken::new(),
            )
            .await
            .expect("standard completion");
        client
            .complete(
                &[LlmMessage::user("seventeen")],
                &deferred_tool_defs(17),
                None,
                CancellationToken::new(),
            )
            .await
            .expect("deferred completion");

        let requests = recorded_requests(&recorded);
        assert_eq!(requests.len(), 2);
        let standard: Value = serde_json::from_str(&requests[0].body).expect("standard json");
        let deferred: Value = serde_json::from_str(&requests[1].body).expect("deferred json");
        assert_ne!(
            standard["tools"][0]["type"],
            "tool_search_tool_bm25_20251119"
        );
        assert_eq!(
            deferred["tools"][0]["type"],
            "tool_search_tool_bm25_20251119"
        );
        assert!(
            requests[1]
                .headers
                .get("anthropic-beta")
                .is_some_and(|value| value.contains("advanced-tool-use-2025-11-20"))
        );
        assert!(
            !requests[0]
                .headers
                .get("anthropic-beta")
                .is_some_and(|value| value.contains("advanced-tool-use-2025-11-20"))
        );
        server_task.abort();
    }

    #[tokio::test]
    async fn anthropic_compat_empty_key_sends_matching_empty_x_api_key() {
        let (base_url, recorded, server_task) = start_raw_response_server(vec![(
            200,
            "application/json".to_owned(),
            deferred_success_body("compat"),
        )])
        .await;
        let client = HubBotLlmClient::new(
            "anthropic-compat",
            "claude-sonnet-4-6",
            base_url,
            "",
            Duration::from_secs(2),
        )
        .expect("compat client")
        .with_deferred_tools(true);
        client
            .complete(
                &[LlmMessage::user("compat")],
                &deferred_tool_defs(17),
                None,
                CancellationToken::new(),
            )
            .await
            .expect("compat completion");
        let requests = recorded_requests(&recorded);
        assert_eq!(requests.len(), 1);
        assert_eq!(
            requests[0].headers.get("x-api-key").map(String::as_str),
            Some("")
        );
        assert!(!requests[0].headers.contains_key("authorization"));
        server_task.abort();
    }

    #[tokio::test]
    async fn pause_turn_replays_all_raw_hops_and_merges_next_round_tool_results() {
        let pause_blocks = json!([
            {"type":"thinking","thinking":"hidden chain","signature":"signed-1"},
            {"type":"server_tool_use","id":"srv_1","name":"tool_search_tool_bm25","input":{"query":"deferred_extra_16"}},
            {"type":"tool_search_tool_result","tool_use_id":"srv_1","content":[{"type":"tool_reference","tool_name":"deferred_extra_16"}]}
        ]);
        let final_blocks = json!([
            {"type":"text","text":"visible answer"},
            {"type":"tool_use","id":"call_deferred","name":"deferred_extra_16","input":{"x":1}}
        ]);
        let (base_url, recorded, server_task) = start_raw_response_server(vec![
            (
                200,
                "application/json".to_owned(),
                anthropic_json_message(pause_blocks.clone(), "pause_turn").to_string(),
            ),
            (
                200,
                "application/json".to_owned(),
                anthropic_json_message(final_blocks.clone(), "tool_use").to_string(),
            ),
            (
                200,
                "application/json".to_owned(),
                deferred_success_body("done"),
            ),
        ])
        .await;
        let client = deferred_client(base_url, false);
        let tools = deferred_tool_defs(17);
        let first = client
            .complete(
                &[LlmMessage::system("sys"), LlmMessage::user("find it")],
                &tools,
                None,
                CancellationToken::new(),
            )
            .await
            .expect("paused continuation completion");
        assert_eq!(first.text, "visible answer");
        assert!(!first.text.contains("hidden chain"));
        assert_eq!(first.tool_calls.len(), 1);
        assert_eq!(first.tool_calls[0].id, "call_deferred");
        assert!(
            first
                .tool_calls
                .iter()
                .all(|call| call.name != "tool_search_tool_bm25")
        );

        let followup_messages = vec![
            LlmMessage::system("sys"),
            LlmMessage::user("find it"),
            LlmMessage::assistant_tool_calls("", first.tool_calls.clone()),
            LlmMessage::tool_results(vec![LlmToolResult {
                call_id: "call_deferred".to_owned(),
                tool_name: "deferred_extra_16".to_owned(),
                content: "tool output".to_owned(),
                is_error: false,
            }]),
            LlmMessage::user("continue"),
        ];
        let second = client
            .complete(&followup_messages, &tools, None, CancellationToken::new())
            .await
            .expect("followup completion");
        assert_eq!(second.text, "done");

        let requests = recorded_requests(&recorded);
        assert_eq!(requests.len(), 3);
        let continuation: Value =
            serde_json::from_str(&requests[1].body).expect("continuation json");
        assert_eq!(continuation["system"], "sys");
        assert_eq!(
            continuation["tools"],
            serde_json::from_str::<Value>(&requests[0].body).expect("initial json")["tools"]
        );
        let continuation_messages = continuation["messages"]
            .as_array()
            .expect("continuation messages");
        let continuation_assistant = continuation_messages
            .last()
            .expect("continuation assistant");
        assert_eq!(continuation_assistant["role"], "assistant");
        assert_eq!(continuation_assistant["content"], pause_blocks);

        let followup: Value = serde_json::from_str(&requests[2].body).expect("followup json");
        let messages = followup["messages"].as_array().expect("followup messages");
        assert_eq!(messages.len(), 3);
        let mut expected_blocks = pause_blocks.as_array().expect("pause blocks").clone();
        expected_blocks.extend(
            final_blocks
                .as_array()
                .expect("final blocks")
                .iter()
                .cloned(),
        );
        assert_eq!(messages[1]["role"], "assistant");
        assert_eq!(messages[1]["content"], Value::Array(expected_blocks));
        let merged_user = messages[2]["content"].as_array().expect("merged user");
        assert_eq!(merged_user[0]["type"], "tool_result");
        assert_eq!(merged_user[0]["tool_use_id"], "call_deferred");
        assert_eq!(merged_user[0]["content"], "tool output");
        assert_eq!(merged_user[1]["type"], "text");
        assert_eq!(merged_user[1]["text"], "continue");
        server_task.abort();
    }

    #[tokio::test]
    async fn engine_tool_narrowing_skips_orphan_cached_tool_reference_replay() {
        let first_blocks = json!([
            {"type":"server_tool_use","id":"srvtoolu_1","name":"tool_search_tool_bm25","input":{"query":"pending approvals"}},
            {"type":"tool_search_tool_result","tool_use_id":"srvtoolu_1","content":{"type":"tool_search_tool_search_result","tool_references":[{"type":"tool_reference","tool_name":"list_pending_approvals"}]}},
            {"type":"tool_use","id":"toolu_1","name":"list_pending_approvals","input":{}}
        ]);
        let (base_url, recorded, server_task) = start_raw_response_server(vec![
            (
                200,
                "application/json".to_owned(),
                anthropic_json_message(first_blocks, "tool_use").to_string(),
            ),
            (
                200,
                "application/json".to_owned(),
                deferred_success_body("write phase ok"),
            ),
        ])
        .await;
        let client = deferred_client(base_url, false);
        let all_tools = crate::tools::hubbot_tool_definitions();
        assert_eq!(all_tools.len(), 84);
        let first = client
            .complete(
                &[
                    LlmMessage::system("sys"),
                    LlmMessage::user("승인 대기 뭐 있어?"),
                ],
                &all_tools,
                None,
                CancellationToken::new(),
            )
            .await
            .expect("round one completion");
        assert_eq!(first.tool_calls[0].id, "toolu_1");

        let narrowed = all_tools
            .iter()
            .filter(|tool| !crate::tools::is_read_only_inspection_tool(&tool.name))
            .cloned()
            .collect::<Vec<_>>();
        assert_eq!(narrowed.len(), 56);
        assert!(
            !narrowed
                .iter()
                .any(|tool| tool.name == "list_pending_approvals")
        );
        assert!(client.deferred_enabled(narrowed.len()));
        let followup = vec![
            LlmMessage::system("sys"),
            LlmMessage::user("승인 대기 뭐 있어?"),
            LlmMessage::assistant_tool_calls("", first.tool_calls.clone()),
            LlmMessage::tool_results(vec![LlmToolResult {
                call_id: "toolu_1".to_owned(),
                tool_name: "list_pending_approvals".to_owned(),
                content: "[]".to_owned(),
                is_error: false,
            }]),
            LlmMessage::user("충분한 조회 결과를 확보했습니다."),
        ];
        let second = client
            .complete(&followup, &narrowed, None, CancellationToken::new())
            .await
            .expect("narrowed round must succeed without orphan tool references");
        assert_eq!(second.text, "write phase ok");

        let requests = recorded_requests(&recorded);
        assert_eq!(requests.len(), 2);
        let followup_body: Value =
            serde_json::from_str(&requests[1].body).expect("narrowed request json");
        assert_eq!(
            followup_body["tools"].as_array().expect("tools").len(),
            57,
            "56 narrowed tools plus the server-side search tool"
        );
        let mut references = Vec::new();
        assert!(collect_tool_reference_names(
            &followup_body["messages"],
            &mut references
        ));
        assert!(
            !references
                .iter()
                .any(|name| name == "list_pending_approvals"),
            "the narrowed round must not replay an orphan tool_reference"
        );
        let assistant = followup_body["messages"]
            .as_array()
            .expect("messages")
            .iter()
            .find(|message| message["role"] == "assistant")
            .expect("assistant replay");
        let assistant_content = assistant["content"].as_array().expect("assistant content");
        assert!(
            assistant_content
                .iter()
                .all(|block| block["type"] != "tool_search_tool_result")
        );
        assert!(assistant_content.iter().any(|block| {
            block["type"] == "tool_use" && block["name"] == "list_pending_approvals"
        }));
        server_task.abort();
    }

    #[tokio::test]
    async fn pause_turn_fails_explicitly_after_two_continuations() {
        let pause = anthropic_json_message(
            json!([{"type":"server_tool_use","id":"srv","name":"tool_search_tool_bm25","input":{"query":"x"}}]),
            "pause_turn",
        )
        .to_string();
        let (base_url, recorded, server_task) = start_raw_response_server(vec![
            (200, "application/json".to_owned(), pause.clone()),
            (200, "application/json".to_owned(), pause.clone()),
            (200, "application/json".to_owned(), pause),
        ])
        .await;
        let client = deferred_client(base_url, false);
        let error = client
            .complete(
                &[LlmMessage::user("pause")],
                &deferred_tool_defs(17),
                None,
                CancellationToken::new(),
            )
            .await
            .expect_err("persistent pause_turn must fail");
        assert!(
            matches!(&error, LlmError::Provider(message) if message.contains("remained paused")),
            "unexpected error: {error}"
        );
        assert_eq!(recorded_requests(&recorded).len(), 3);
        server_task.abort();
    }

    #[tokio::test]
    async fn deferred_json_max_tokens_drops_trailing_tool_use() {
        let truncated = anthropic_json_message(
            json!([
                {"type":"text","text":"partial"},
                {"type":"tool_use","id":"call_truncated","name":"deferred_extra_16","input":{"x":1}}
            ]),
            "max_tokens",
        )
        .to_string();
        let (base_url, _recorded, server_task) =
            start_raw_response_server(vec![(200, "application/json".to_owned(), truncated)]).await;
        let client = deferred_client(base_url, false);
        let response = client
            .complete(
                &[LlmMessage::user("truncate")],
                &deferred_tool_defs(17),
                None,
                CancellationToken::new(),
            )
            .await
            .expect("truncated json completion");
        assert!(response.truncated);
        assert_eq!(response.text, "partial");
        assert!(response.tool_calls.is_empty());
        assert!(
            !response.raw["content"]
                .as_array()
                .expect("raw content")
                .iter()
                .any(|block| block["type"] == "tool_use")
        );
        server_task.abort();
    }

    fn sse_chunks(body: &str, chunk_size: usize) -> Vec<Vec<u8>> {
        body.as_bytes()
            .chunks(chunk_size)
            .map(<[u8]>::to_vec)
            .collect()
    }

    async fn start_chunked_sse_server(
        chunks: Vec<Vec<u8>>,
        stall: bool,
    ) -> (String, JoinHandle<()>) {
        let listener = TcpListener::bind("127.0.0.1:0").await.expect("bind");
        let addr = listener.local_addr().expect("addr");
        let task = tokio::spawn(async move {
            loop {
                let Ok((mut socket, _)) = listener.accept().await else {
                    continue;
                };
                let chunks = chunks.clone();
                tokio::spawn(async move {
                    let _request = read_recorded_request(&mut socket).await;
                    let head = "HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\nconnection: close\r\n\r\n";
                    if socket.write_all(head.as_bytes()).await.is_err() {
                        return;
                    }
                    for chunk in chunks {
                        if socket.write_all(&chunk).await.is_err() {
                            return;
                        }
                    }
                    if stall {
                        std::future::pending::<()>().await;
                    }
                });
            }
        });
        (format!("http://{addr}"), task)
    }

    async fn start_delayed_chunked_sse_server(
        chunks: Vec<(Duration, Vec<u8>)>,
        stall: bool,
    ) -> (String, JoinHandle<()>) {
        let listener = TcpListener::bind("127.0.0.1:0").await.expect("bind");
        let addr = listener.local_addr().expect("addr");
        let task = tokio::spawn(async move {
            loop {
                let Ok((mut socket, _)) = listener.accept().await else {
                    continue;
                };
                let chunks = chunks.clone();
                tokio::spawn(async move {
                    let _request = read_recorded_request(&mut socket).await;
                    let head = "HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\nconnection: close\r\n\r\n";
                    if socket.write_all(head.as_bytes()).await.is_err() {
                        return;
                    }
                    for (delay, chunk) in chunks {
                        tokio::time::sleep(delay).await;
                        if socket.write_all(&chunk).await.is_err() {
                            return;
                        }
                    }
                    if stall {
                        std::future::pending::<()>().await;
                    }
                });
            }
        });
        (format!("http://{addr}"), task)
    }

    async fn run_deferred_sse_body(
        body: String,
        chunk_size: usize,
        stall: bool,
    ) -> Result<LlmTurnResponse, LlmError> {
        let (base_url, server_task) =
            start_chunked_sse_server(sse_chunks(&body, chunk_size), stall).await;
        let client = deferred_client(base_url, true).with_idle_timeout(Duration::from_millis(150));
        let result = client
            .complete(
                &[LlmMessage::user("stream")],
                &deferred_tool_defs(17),
                None,
                CancellationToken::new(),
            )
            .await;
        server_task.abort();
        result
    }

    fn sse_partial_text_prefix() -> String {
        let mut body = String::new();
        body.push_str(&sse_frame(json!({"type":"message_start","message":{"id":"msg_sse","type":"message","role":"assistant","model":"claude-sonnet-4-6","content":[],"usage":{"input_tokens":12,"output_tokens":1}}})));
        body.push_str(&sse_frame(json!({"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}})));
        body.push_str(&sse_frame(json!({"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"partial"}})));
        body
    }

    #[test]
    fn sse_parser_accepts_split_utf8_crlf_multi_data_comments_and_mixed_delimiters() {
        let wire = ": comment\r\nevent: message_start\r\ndata: {\"type\":\"message_start\",\r\ndata: \"message\":{\"model\":\"모델✨\",\"usage\":{\"input_tokens\":5}}}\r\n\r\nevent: ping\ndata: {}\r\revent: future_event\ndata: {\"type\":\"future_event\",\"value\":\"한\"}\n\n";
        let mut parser = SseParser::default();
        let mut events = Vec::new();
        for byte in wire.as_bytes() {
            events.extend(parser.push(&[*byte]).expect("parse byte chunk"));
        }
        events.extend(parser.finish().expect("finish parser"));
        assert_eq!(events.len(), 3);
        assert_eq!(events[0].event.as_deref(), Some("message_start"));
        assert!(events[0].data.contains('\n'));
        let parsed: Value = serde_json::from_str(&events[0].data).expect("joined data json");
        assert_eq!(parsed["message"]["model"], "모델✨");
        assert_eq!(events[1].event.as_deref(), Some("ping"));
        assert_eq!(events[2].event.as_deref(), Some("future_event"));
    }

    #[tokio::test]
    async fn deferred_sse_folds_split_utf8_ping_unknown_and_latest_usage() {
        let mut body = ": ignored comment\r\n\r\n".to_owned();
        body.push_str("event: ping\ndata: {}\n\n");
        body.push_str(&sse_frame(json!({"type":"unknown_future","value":1})));
        body.push_str(&sse_text_stream("한글✨", "end_turn", 7));
        let response = run_deferred_sse_body(body, 1, false)
            .await
            .expect("sse completion");
        assert_eq!(response.text, "한글✨");
        assert_eq!(response.input_tokens, Some(12));
        assert_eq!(response.output_tokens, Some(7));
        assert_eq!(response.total_tokens, Some(19));
        assert_eq!(response.model, "claude-sonnet-4-6");
        assert!(!response.truncated);
    }

    #[tokio::test]
    async fn deferred_sse_folds_tool_json_and_hides_thinking_and_server_blocks() {
        let mut body = String::new();
        body.push_str(&sse_frame(json!({"type":"message_start","message":{"id":"msg_sse","type":"message","role":"assistant","model":"claude-sonnet-4-6","content":[],"usage":{"input_tokens":20,"output_tokens":1}}})));
        body.push_str(&sse_frame(json!({"type":"content_block_start","index":0,"content_block":{"type":"thinking","thinking":""}})));
        body.push_str(&sse_frame(json!({"type":"content_block_delta","index":0,"delta":{"type":"thinking_delta","thinking":"hidden"}})));
        body.push_str(&sse_frame(json!({"type":"content_block_delta","index":0,"delta":{"type":"signature_delta","signature":"signed"}})));
        body.push_str(&sse_frame(json!({"type":"content_block_stop","index":0})));
        body.push_str(&sse_frame(json!({"type":"content_block_start","index":1,"content_block":{"type":"server_tool_use","id":"srv","name":"tool_search_tool_bm25","input":{"query":"deferred_extra_16"}}})));
        body.push_str(&sse_frame(json!({"type":"content_block_stop","index":1})));
        body.push_str(&sse_frame(json!({"type":"content_block_start","index":2,"content_block":{"type":"tool_use","id":"call_sse","name":"deferred_extra_16","input":{}}})));
        body.push_str(&sse_frame(json!({"type":"content_block_delta","index":2,"delta":{"type":"input_json_delta","partial_json":"{\"x\":"}})));
        body.push_str(&sse_frame(json!({"type":"content_block_delta","index":2,"delta":{"type":"input_json_delta","partial_json":"1}"}})));
        body.push_str(&sse_frame(json!({"type":"content_block_stop","index":2})));
        body.push_str(&sse_frame(json!({"type":"content_block_start","index":3,"content_block":{"type":"text","text":""}})));
        body.push_str(&sse_frame(json!({"type":"content_block_delta","index":3,"delta":{"type":"text_delta","text":"보이는 답"}})));
        body.push_str(&sse_frame(json!({"type":"content_block_stop","index":3})));
        body.push_str(&sse_frame(json!({"type":"message_delta","delta":{"stop_reason":"tool_use"},"usage":{"output_tokens":13}})));
        body.push_str(&sse_frame(json!({"type":"message_stop"})));

        let response = run_deferred_sse_body(body, 3, false)
            .await
            .expect("rich sse completion");
        assert_eq!(response.text, "보이는 답");
        assert!(!response.text.contains("hidden"));
        assert_eq!(response.tool_calls.len(), 1);
        assert_eq!(response.tool_calls[0].id, "call_sse");
        assert_eq!(response.tool_calls[0].name, "deferred_extra_16");
        assert_eq!(response.tool_calls[0].arguments["x"], 1);
        let types = response.raw["content"]
            .as_array()
            .expect("raw content")
            .iter()
            .map(|block| block["type"].as_str().expect("block type"))
            .collect::<Vec<_>>();
        assert_eq!(types, ["thinking", "server_tool_use", "tool_use", "text"]);
    }

    #[tokio::test]
    async fn deferred_sse_fail_closed_on_mismatch_malformed_error_event_and_early_eof() {
        let prefix = sse_partial_text_prefix();
        let mismatch =
            format!("{prefix}event: content_block_delta\ndata: {{\"type\":\"message_stop\"}}\n\n");
        let malformed = format!("{prefix}data: {{not-json\n\n");
        let error_event = format!(
            "{prefix}{}",
            sse_frame(json!({"type":"error","error":{"message":"boom"}}))
        );
        let mut early_eof = prefix;
        early_eof.push_str(&sse_frame(json!({"type":"content_block_stop","index":0})));
        early_eof.push_str(&sse_frame(json!({"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":3}})));

        for (body, needle) in [
            (mismatch, "event/type mismatch"),
            (malformed, "malformed Anthropic SSE JSON"),
            (error_event, "SSE error event"),
            (early_eof, "before message_stop"),
        ] {
            let error = run_deferred_sse_body(body, 5, false)
                .await
                .expect_err("SSE failure must not become a partial success");
            assert!(
                matches!(&error, LlmError::Provider(message) if message.contains(needle)),
                "expected {needle}, got {error}"
            );
        }
    }

    #[tokio::test]
    async fn deferred_sse_error_event_secret_is_redacted() {
        let body = sse_frame(json!({
            "type":"error",
            "error":{"message":format!("upstream rejected token {API_SECRET}")}
        }));
        let error = run_deferred_sse_body(body, 5, false)
            .await
            .expect_err("SSE error event must fail the turn");
        let rendered = error.to_string();
        assert!(rendered.contains("SSE error event"));
        assert!(!rendered.contains(API_SECRET));
        assert!(rendered.contains("‹SECRET_1›"));
    }

    #[tokio::test]
    async fn deferred_sse_max_tokens_drops_broken_tool_input_without_partial_call() {
        let mut body = String::new();
        body.push_str(&sse_frame(json!({"type":"message_start","message":{"id":"msg_sse","type":"message","role":"assistant","model":"claude-sonnet-4-6","content":[],"usage":{"input_tokens":10,"output_tokens":1}}})));
        body.push_str(&sse_frame(json!({"type":"content_block_start","index":0,"content_block":{"type":"tool_use","id":"call_broken","name":"deferred_extra_16","input":{}}})));
        body.push_str(&sse_frame(json!({"type":"content_block_delta","index":0,"delta":{"type":"input_json_delta","partial_json":"{\"x\":"}})));
        body.push_str(&sse_frame(json!({"type":"content_block_stop","index":0})));
        body.push_str(&sse_frame(json!({"type":"message_delta","delta":{"stop_reason":"max_tokens"},"usage":{"output_tokens":9}})));
        body.push_str(&sse_frame(json!({"type":"message_stop"})));
        let response = run_deferred_sse_body(body, 4, false)
            .await
            .expect("max_tokens stream should fold cleanly");
        assert!(response.truncated);
        assert!(response.tool_calls.is_empty());
        assert!(
            !response.raw["content"]
                .as_array()
                .expect("raw content")
                .iter()
                .any(|block| block["type"] == "tool_use")
        );
    }

    #[tokio::test]
    async fn deferred_streaming_error_body_read_uses_idle_timeout() {
        let (base_url, server_task) = start_hanging_error_body_server().await;
        let client = deferred_client(base_url, true).with_idle_timeout(Duration::from_millis(80));
        let started = std::time::Instant::now();
        let error = client
            .complete(
                &[LlmMessage::user("stalled error body")],
                &deferred_tool_defs(17),
                None,
                CancellationToken::new(),
            )
            .await
            .expect_err("stalled error body must time out");
        assert!(matches!(error, LlmError::Timeout { .. }));
        assert!(started.elapsed() < Duration::from_secs(1));
        server_task.abort();
    }

    #[tokio::test]
    async fn deferred_sse_idle_timeout_and_cancellation_cover_headers_and_stalled_chunks() {
        let (hanging_base, hanging_task) = start_hanging_server().await;
        let client = deferred_client(hanging_base.clone(), true)
            .with_idle_timeout(Duration::from_millis(80));
        let error = client
            .complete(
                &[LlmMessage::user("stalled headers")],
                &deferred_tool_defs(17),
                None,
                CancellationToken::new(),
            )
            .await
            .expect_err("stalled headers must time out");
        assert!(matches!(error, LlmError::Timeout { .. }));

        let token = CancellationToken::new();
        let cancel = token.clone();
        tokio::spawn(async move {
            tokio::time::sleep(Duration::from_millis(30)).await;
            cancel.cancel();
        });
        let client = deferred_client(hanging_base, true).with_idle_timeout(Duration::from_secs(30));
        let error = client
            .complete(
                &[LlmMessage::user("cancel headers")],
                &deferred_tool_defs(17),
                None,
                token,
            )
            .await
            .expect_err("cancellation must win over the idle timer");
        assert_eq!(error, LlmError::Cancelled);
        hanging_task.abort();

        let error = run_deferred_sse_body(sse_partial_text_prefix(), 5, true)
            .await
            .expect_err("stalled chunks must time out");
        assert!(matches!(error, LlmError::Timeout { .. }));
    }

    #[tokio::test]
    async fn deferred_sse_idle_timer_resets_across_delayed_chunks_and_true_stall_aborts() {
        let body = sse_text_stream("slow but active", "end_turn", 9);
        let chunks = sse_chunks(&body, 160)
            .into_iter()
            .map(|chunk| (Duration::from_millis(60), chunk))
            .collect::<Vec<_>>();
        assert!(chunks.len() >= 3);
        let (base_url, server_task) = start_delayed_chunked_sse_server(chunks, false).await;
        let client = deferred_client(base_url, true).with_idle_timeout(Duration::from_millis(100));
        let started = std::time::Instant::now();
        let response = client
            .complete(
                &[LlmMessage::user("slow stream")],
                &deferred_tool_defs(17),
                None,
                CancellationToken::new(),
            )
            .await
            .expect("slow-but-active deferred SSE completion");
        assert_eq!(response.text, "slow but active");
        assert!(
            started.elapsed() >= Duration::from_millis(100),
            "the stream should last past one idle-timeout interval"
        );
        server_task.abort();

        let (base_url, server_task) = start_delayed_chunked_sse_server(
            vec![(Duration::ZERO, sse_partial_text_prefix().into_bytes())],
            true,
        )
        .await;
        let client = deferred_client(base_url, true).with_idle_timeout(Duration::from_millis(80));
        let started = std::time::Instant::now();
        let error = client
            .complete(
                &[LlmMessage::user("stall stream")],
                &deferred_tool_defs(17),
                None,
                CancellationToken::new(),
            )
            .await
            .expect_err("true idle stall must abort");
        assert!(matches!(error, LlmError::Timeout { .. }));
        assert!(started.elapsed() < Duration::from_secs(1));
        server_task.abort();
    }

    async fn assert_capability_fallback_succeeds(streaming: bool) {
        let success = if streaming {
            sse_text_stream("fallback sse", "end_turn", 5)
        } else {
            deferred_success_body("fallback json")
        };
        let content_type = if streaming {
            "text/event-stream"
        } else {
            "application/json"
        };
        let error_body = format!(
            "{{\"error\":{{\"message\":\"defer_loading unsupported by this account; token {API_SECRET}\"}}}}"
        );
        let (base_url, recorded, server_task) = start_raw_response_server(vec![
            (400, "application/json".to_owned(), error_body),
            (200, content_type.to_owned(), success),
        ])
        .await;
        let client = deferred_client(format!("{base_url}/proxy/messages/"), streaming);
        let response = client
            .complete(
                &[LlmMessage::user("fallback")],
                &deferred_tool_defs(17),
                None,
                CancellationToken::new(),
            )
            .await
            .expect("capability fallback completion");
        assert_eq!(
            response.text,
            if streaming {
                "fallback sse"
            } else {
                "fallback json"
            }
        );
        let requests = recorded_requests(&recorded);
        assert_eq!(requests.len(), 2);
        assert!(
            requests
                .iter()
                .all(|request| request.path == "/proxy/v1/messages")
        );
        let first: Value = serde_json::from_str(&requests[0].body).expect("first json");
        let second: Value = serde_json::from_str(&requests[1].body).expect("second json");
        assert_eq!(first["tools"][0]["type"], "tool_search_tool_bm25_20251119");
        assert_ne!(second["tools"][0]["type"], "tool_search_tool_bm25_20251119");
        assert!(
            requests[0]
                .headers
                .get("anthropic-beta")
                .is_some_and(|value| value.contains("advanced-tool-use-2025-11-20"))
        );
        assert!(
            !requests[1]
                .headers
                .get("anthropic-beta")
                .is_some_and(|value| value.contains("advanced-tool-use-2025-11-20"))
        );

        client
            .complete(
                &[LlmMessage::user("latched")],
                &deferred_tool_defs(17),
                None,
                CancellationToken::new(),
            )
            .await
            .expect("latched standard completion");
        let requests = recorded_requests(&recorded);
        assert_eq!(requests.len(), 3);
        let third: Value = serde_json::from_str(&requests[2].body).expect("third json");
        assert_ne!(third["tools"][0]["type"], "tool_search_tool_bm25_20251119");
        server_task.abort();
    }

    #[tokio::test]
    async fn capability_feature_rejection_400_and_422_fallback_once_and_latch_in_json_and_sse() {
        assert_capability_fallback_succeeds(false).await;
        assert_capability_fallback_succeeds(true).await;

        for streaming in [false, true] {
            let success = if streaming {
                sse_text_stream("fallback sse", "end_turn", 5)
            } else {
                deferred_success_body("fallback json")
            };
            let content_type = if streaming {
                "text/event-stream"
            } else {
                "application/json"
            };
            let error_body =
                "{\"error\":{\"message\":\"tool_search_tool_bm25 is unrecognized\"}}".to_owned();
            let (base_url, recorded, server_task) = start_raw_response_server(vec![
                (422, "application/json".to_owned(), error_body),
                (200, content_type.to_owned(), success),
            ])
            .await;
            let client = deferred_client(base_url, streaming);
            client
                .complete(
                    &[LlmMessage::user("fallback 422")],
                    &deferred_tool_defs(17),
                    None,
                    CancellationToken::new(),
                )
                .await
                .expect("422 capability fallback");
            assert_eq!(recorded_requests(&recorded).len(), 2);
            server_task.abort();
        }
    }

    #[tokio::test]
    async fn anthropic_error_envelope_message_controls_capability_latch() {
        let orphan_reference = "{\"type\":\"error\",\"error\":{\"type\":\"invalid_request_error\",\"message\":\"tool_search_tool_result block missing matching id\"}}".to_owned();
        let unsupported_feature = "{\"type\":\"error\",\"error\":{\"type\":\"invalid_request_error\",\"message\":\"defer_loading is not supported for this model\"}}".to_owned();
        assert!(!is_capability_rejection(&orphan_reference));
        assert!(is_capability_rejection(&unsupported_feature));

        assert_non_capability_error_never_falls_back(400, orphan_reference.clone(), false).await;
        assert_non_capability_error_never_falls_back(400, orphan_reference, true).await;

        let (base_url, recorded, server_task) = start_raw_response_server(vec![
            (400, "application/json".to_owned(), unsupported_feature),
            (
                200,
                "application/json".to_owned(),
                deferred_success_body("fallback envelope"),
            ),
        ])
        .await;
        let client = deferred_client(base_url, false);
        let response = client
            .complete(
                &[LlmMessage::user("capability envelope")],
                &deferred_tool_defs(17),
                None,
                CancellationToken::new(),
            )
            .await
            .expect("enveloped capability rejection must fall back");
        assert_eq!(response.text, "fallback envelope");
        let requests = recorded_requests(&recorded);
        assert_eq!(requests.len(), 2);
        let first: Value = serde_json::from_str(&requests[0].body).expect("first json");
        let second: Value = serde_json::from_str(&requests[1].body).expect("second json");
        assert_eq!(first["tools"][0]["type"], "tool_search_tool_bm25_20251119");
        assert_ne!(second["tools"][0]["type"], "tool_search_tool_bm25_20251119");

        client
            .complete(
                &[LlmMessage::user("latched envelope")],
                &deferred_tool_defs(17),
                None,
                CancellationToken::new(),
            )
            .await
            .expect("latched fallback completion");
        let requests = recorded_requests(&recorded);
        assert_eq!(requests.len(), 3);
        let third: Value = serde_json::from_str(&requests[2].body).expect("third json");
        assert_ne!(third["tools"][0]["type"], "tool_search_tool_bm25_20251119");
        server_task.abort();
    }

    #[tokio::test]
    async fn nonstream_deferred_fallback_uses_one_overall_deadline() {
        let capability = "{\"error\":{\"message\":\"defer_loading unsupported\"}}".to_owned();
        let (base_url, recorded, server_task) = start_scripted_raw_response_server(vec![
            (
                400,
                "application/json".to_owned(),
                capability,
                Duration::from_millis(150),
            ),
            (
                200,
                "application/json".to_owned(),
                deferred_success_body("fallback too late"),
                Duration::from_millis(200),
            ),
        ])
        .await;
        let client = deferred_client(base_url, false).with_timeout(Duration::from_millis(300));
        let started = std::time::Instant::now();
        let error = client
            .complete(
                &[LlmMessage::user("deadline spans fallback")],
                &deferred_tool_defs(17),
                None,
                CancellationToken::new(),
            )
            .await
            .expect_err("overall deadline must expire during fallback");
        assert!(matches!(error, LlmError::Timeout { milliseconds: 300 }));
        assert!(
            started.elapsed() < Duration::from_millis(450),
            "fallback must not restart the overall deadline"
        );
        assert_eq!(recorded_requests(&recorded).len(), 2);
        server_task.abort();
    }

    #[tokio::test]
    async fn cancellation_during_capability_fallback_aborts_promptly() {
        let capability = "{\"error\":{\"message\":\"defer_loading unsupported\"}}".to_owned();
        let (base_url, recorded, server_task) = start_scripted_raw_response_server(vec![
            (
                400,
                "application/json".to_owned(),
                capability,
                Duration::ZERO,
            ),
            (
                200,
                "application/json".to_owned(),
                deferred_success_body("fallback too slow"),
                Duration::from_millis(600),
            ),
        ])
        .await;
        let client = deferred_client(base_url, false).with_timeout(Duration::from_secs(2));
        let token = CancellationToken::new();
        let cancel = token.clone();
        let watcher_recorded = std::sync::Arc::clone(&recorded);
        tokio::spawn(async move {
            for _ in 0..100 {
                if watcher_recorded.lock().expect("recorded lock").len() >= 2 {
                    cancel.cancel();
                    return;
                }
                tokio::time::sleep(Duration::from_millis(5)).await;
            }
        });
        let started = std::time::Instant::now();
        let error = client
            .complete(
                &[LlmMessage::user("cancel during fallback")],
                &deferred_tool_defs(17),
                None,
                token,
            )
            .await
            .expect_err("cancellation during fallback must abort the turn");
        assert_eq!(error, LlmError::Cancelled);
        assert!(started.elapsed() < Duration::from_millis(550));
        assert_eq!(recorded_requests(&recorded).len(), 2);
        server_task.abort();
    }

    async fn assert_non_capability_error_never_falls_back(
        status: u16,
        error_body: String,
        streaming: bool,
    ) {
        let success = if streaming {
            sse_text_stream("deferred sse", "end_turn", 5)
        } else {
            deferred_success_body("deferred json")
        };
        let content_type = if streaming {
            "text/event-stream"
        } else {
            "application/json"
        };
        let (base_url, recorded, server_task) = start_raw_response_server(vec![
            (status, "application/json".to_owned(), error_body),
            (200, content_type.to_owned(), success),
        ])
        .await;
        let client = deferred_client(base_url, streaming);
        client
            .complete(
                &[LlmMessage::user("must fail")],
                &deferred_tool_defs(17),
                None,
                CancellationToken::new(),
            )
            .await
            .expect_err("non-capability error must fail without fallback");
        assert_eq!(recorded_requests(&recorded).len(), 1);
        assert!(client.deferred_enabled(17));

        client
            .complete(
                &[LlmMessage::user("still deferred")],
                &deferred_tool_defs(17),
                None,
                CancellationToken::new(),
            )
            .await
            .expect("next call should remain deferred and succeed");
        let requests = recorded_requests(&recorded);
        assert_eq!(requests.len(), 2);
        let second: Value = serde_json::from_str(&requests[1].body).expect("second json");
        assert_eq!(second["tools"][0]["type"], "tool_search_tool_bm25_20251119");
        server_task.abort();
    }

    #[tokio::test]
    async fn ambiguous_or_non_capability_errors_do_not_fallback_or_latch_in_json_or_sse() {
        let capability_text = "{\"error\":{\"message\":\"defer_loading unsupported\"}}".to_owned();
        let cases = [
            (
                400,
                "{\"error\":{\"message\":\"unknown field: messages.foo\"}}".to_owned(),
            ),
            (
                422,
                "{\"error\":{\"message\":\"tool_search is not the cause here\"}}".to_owned(),
            ),
            (
                400,
                "{\"error\":{\"message\":\"invalid prompt\"}}".to_owned(),
            ),
            (401, capability_text.clone()),
            (429, capability_text.clone()),
            (500, capability_text),
        ];
        for streaming in [false, true] {
            for (status, body) in cases.clone() {
                assert_non_capability_error_never_falls_back(status, body, streaming).await;
            }
        }
    }

    async fn assert_2xx_fold_failure_never_falls_back_or_latches(
        failure_body: String,
        streaming: bool,
        expected_error: &str,
    ) {
        let success = if streaming {
            sse_text_stream("recovered sse", "end_turn", 5)
        } else {
            deferred_success_body("recovered json")
        };
        let content_type = if streaming {
            "text/event-stream"
        } else {
            "application/json"
        };
        let (base_url, recorded, server_task) = start_raw_response_server(vec![
            (200, content_type.to_owned(), failure_body),
            (200, content_type.to_owned(), success),
        ])
        .await;
        let client = deferred_client(base_url, streaming);
        let error = client
            .complete(
                &[LlmMessage::user("bad 2xx")],
                &deferred_tool_defs(17),
                None,
                CancellationToken::new(),
            )
            .await
            .expect_err("2xx folding failure must not become a success");
        assert!(
            matches!(&error, LlmError::Provider(message) if message.contains(expected_error)),
            "expected {expected_error}, got {error}"
        );
        assert_eq!(
            recorded_requests(&recorded).len(),
            1,
            "2xx folding failure must not silently fall back to eager mode"
        );
        assert!(client.deferred_enabled(17));

        client
            .complete(
                &[LlmMessage::user("reuse client")],
                &deferred_tool_defs(17),
                None,
                CancellationToken::new(),
            )
            .await
            .expect("same client should still use deferred mode and recover");
        let requests = recorded_requests(&recorded);
        assert_eq!(requests.len(), 2);
        let second: Value = serde_json::from_str(&requests[1].body).expect("second request json");
        let wire_tools = second["tools"].as_array().expect("tools array");
        assert_eq!(wire_tools[0]["type"], "tool_search_tool_bm25_20251119");
        assert!(
            wire_tools.iter().any(|tool| tool["defer_loading"] == true),
            "reused client must keep sending deferred tools: {second}"
        );
        server_task.abort();
    }

    #[tokio::test]
    async fn malformed_2xx_json_never_falls_back_or_poisons_reused_deferred_client() {
        assert_2xx_fold_failure_never_falls_back_or_latches(
            "{malformed-json".to_owned(),
            false,
            "malformed Anthropic JSON",
        )
        .await;
    }

    #[tokio::test]
    async fn fail_closed_2xx_sse_never_falls_back_or_poisons_reused_deferred_client() {
        let mismatch =
            "event: content_block_delta\ndata: {\"type\":\"message_stop\"}\n\n".to_owned();
        assert_2xx_fold_failure_never_falls_back_or_latches(mismatch, true, "event/type mismatch")
            .await;
    }

    #[tokio::test]
    async fn fallback_failure_preserves_both_causes_and_redacts_credentials() {
        let primary = format!(
            "{{\"error\":{{\"message\":\"defer_loading unsupported with {API_SECRET}\"}}}}"
        );
        let fallback =
            format!("{{\"error\":{{\"message\":\"standard path failed with {API_SECRET}\"}}}}");
        let (base_url, _recorded, server_task) = start_raw_response_server(vec![
            (400, "application/json".to_owned(), primary),
            (500, "application/json".to_owned(), fallback),
        ])
        .await;
        let client = deferred_client(base_url, false);
        let error = client
            .complete(
                &[LlmMessage::user("fallback failure")],
                &deferred_tool_defs(17),
                None,
                CancellationToken::new(),
            )
            .await
            .expect_err("both attempts failed");
        let rendered = error.to_string();
        assert!(rendered.contains("capability check"));
        assert!(rendered.contains("standard Anthropic fallback failed"));
        assert!(!rendered.contains(API_SECRET));
        assert!(rendered.contains("‹SECRET_1›"));
        server_task.abort();
    }

    #[tokio::test]
    async fn zero_timeout_disables_non_streaming_cutoff() {
        // Duration::ZERO means unlimited: a normal (non-streaming) call
        // completes cleanly with no wall-clock cutoff in play at all.
        let server = MockHttpServer::start(|_| {
            (
                200,
                json!({
                    "id":"chatcmpl-zero-timeout",
                    "object":"chat.completion",
                    "created":0,
                    "model":"glm-5.3",
                    "choices":[{
                        "index":0,
                        "message":{"role":"assistant","content":"무한한 대기 후 정상 완료."},
                        "finish_reason":"stop"
                    }],
                    "usage":{"prompt_tokens":5,"completion_tokens":6,"total_tokens":11}
                }),
            )
        })
        .await;
        let client = openai_client(server.url("/v1"), Duration::ZERO);
        let response = client
            .complete(
                &[LlmMessage::user("천천히 답해도 돼")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("unlimited-timeout completion");
        assert_eq!(response.text, "무한한 대기 후 정상 완료.");
    }

    fn usage_round(
        input: Option<u64>,
        output: Option<u64>,
        total: Option<u64>,
        cost_status: Option<&str>,
        cost_usd: Option<f64>,
    ) -> UsageRound {
        UsageRound {
            input_tokens: input,
            output_tokens: output,
            total_tokens: total,
            cached_tokens: None,
            provider: Some("openai".to_owned()),
            model: Some("test-model".to_owned()),
            cost_status: cost_status.map(str::to_owned),
            cost_usd,
        }
    }

    #[test]
    fn usage_accumulator_sums_all_rounds_and_preserves_declared_and_zero_totals() {
        let mut usage = UsageAccumulator::default();
        // Declared total 20 is authoritative even though input+output is 12.
        usage.record_round(usage_round(Some(8), Some(4), Some(20), None, None));
        // Omitted total falls back to the checked input+output sum (7).
        usage.record_round(usage_round(Some(5), Some(2), None, None, None));
        // An explicit zero total is real data and must survive accumulation.
        usage.record_round(usage_round(Some(0), Some(0), Some(0), None, None));
        usage.record_tool_calls(3);

        let receipt = usage.finish(42);
        assert_eq!(receipt.input_tokens, Some(13));
        assert_eq!(receipt.output_tokens, Some(6));
        assert_eq!(receipt.total_tokens, Some(27));
        assert_eq!(receipt.tool_calls, 3);
        assert_eq!(receipt.duration_ms, 42);
        assert_eq!(receipt.provider.as_deref(), Some("openai"));
        assert_eq!(receipt.model.as_deref(), Some("test-model"));
        assert_eq!(receipt.cost_status, "unknown");
        assert_eq!(receipt.cost_usd, None);
    }

    #[test]
    fn usage_accumulator_leaves_total_unknown_when_any_round_total_is_unknown() {
        let mut usage = UsageAccumulator::default();
        usage.record_round(usage_round(Some(4), Some(3), Some(9), None, None));
        // Both components are not present, so no fallback total may be invented
        // for this round; the run-level total is therefore unknown rather than
        // an incomplete sum masquerading as a complete total.
        usage.record_round(usage_round(None, Some(2), None, None, None));
        let receipt = usage.finish(7);
        assert_eq!(receipt.total_tokens, None);
        assert_eq!(receipt.input_tokens, None);
    }

    #[test]
    fn usage_cost_matrix_preserves_valid_known_costs_and_normalizes_contradictions() {
        for (cost, expected) in [(0.0, 0.0), (1.25, 1.25)] {
            let mut usage = UsageAccumulator::default();
            usage.record_round(usage_round(
                Some(1),
                Some(1),
                Some(2),
                Some("known"),
                Some(cost),
            ));
            let receipt = usage.finish(1);
            assert_eq!(receipt.cost_status, "known");
            assert_eq!(receipt.cost_usd, Some(expected));
        }

        for (status, cost) in [
            (Some("unknown"), None),
            (Some("unknown"), Some(0.0)),
            (Some("unknown"), Some(1.5)),
            (Some("known"), None),
            (Some("known"), Some(-0.1)),
            (Some("known"), Some(f64::NAN)),
            (Some("known"), Some(f64::INFINITY)),
            (None, Some(0.0)),
            (None, None),
        ] {
            let mut usage = UsageAccumulator::default();
            usage.record_round(usage_round(Some(1), Some(1), Some(2), status, cost));
            let receipt = usage.finish(1);
            assert_eq!(receipt.cost_status, "unknown", "{status:?}/{cost:?}");
            assert_eq!(receipt.cost_usd, None, "{status:?}/{cost:?}");
        }
    }

    #[test]
    fn usage_cost_mixed_known_and_unknown_rounds_never_claims_known_total() {
        let mut usage = UsageAccumulator::default();
        usage.record_round(usage_round(
            Some(1),
            Some(1),
            Some(2),
            Some("known"),
            Some(0.0),
        ));
        usage.record_round(usage_round(Some(1), Some(1), Some(2), None, None));
        let receipt = usage.finish(1);
        assert_eq!(receipt.cost_status, "unknown");
        assert_eq!(receipt.cost_usd, None);
    }

    #[test]
    fn usage_receipt_always_serializes_cost_usd_null_when_unknown() {
        let receipt = UsageAccumulator::default().finish(3);
        let wire = serde_json::to_value(&receipt).expect("serialize receipt");
        assert!(wire.get("cost_usd").is_some());
        assert!(wire["cost_usd"].is_null());
        assert_eq!(wire["cost_status"], json!("unknown"));
    }

    #[test]
    fn cached_tokens_parse_from_anthropic_openai_and_gemini_wire_usage() {
        // Anthropic non-streaming fold: `usage.cache_read_input_tokens`.
        let anthropic = fold_anthropic_json(json!({
            "content": [{"type": "text", "text": "캐시 답"}],
            "usage": {
                "input_tokens": 100,
                "output_tokens": 20,
                "cache_read_input_tokens": 64
            },
            "model": "claude-sonnet-4-6",
            "stop_reason": "end_turn"
        }))
        .expect("anthropic fold");
        assert_eq!(anthropic.input_tokens, Some(100));
        assert_eq!(anthropic.output_tokens, Some(20));
        assert_eq!(anthropic.cached_tokens, Some(64));

        // OpenAI chat-completions: nested `prompt_tokens_details.cached_tokens`.
        let openai = json!({"usage": {
            "prompt_tokens": 50,
            "prompt_tokens_details": {"cached_tokens": 17},
            "completion_tokens": 5
        }});
        assert_eq!(cached_tokens_from_raw(&openai), Some(17));

        // Generic OpenAI-compatible `usage.cached_tokens` shape.
        let generic = json!({"usage": {"prompt_tokens": 8, "cached_tokens": 3}});
        assert_eq!(cached_tokens_from_raw(&generic), Some(3));

        // Gemini: `usageMetadata.cachedContentTokenCount`.
        let gemini =
            json!({"usageMetadata": {"promptTokenCount": 40, "cachedContentTokenCount": 9}});
        assert_eq!(cached_tokens_from_raw(&gemini), Some(9));

        // An absent counter parses to None, never to zero.
        let absent = json!({"usage": {"prompt_tokens": 11}});
        assert_eq!(cached_tokens_from_raw(&absent), None);
    }

    #[tokio::test]
    async fn deferred_sse_folds_anthropic_cache_read_input_tokens() {
        let mut body = String::new();
        body.push_str(&sse_frame(json!({
            "type": "message_start",
            "message": {
                "id": "msg_cache", "type": "message", "role": "assistant",
                "model": "claude-sonnet-4-6", "content": [],
                "usage": {"input_tokens": 12, "cache_read_input_tokens": 10}
            }
        })));
        body.push_str(&sse_frame(json!({"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}})));
        body.push_str(&sse_frame(json!({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "캐시된 답"}})));
        body.push_str(&sse_frame(
            json!({"type": "content_block_stop", "index": 0}),
        ));
        body.push_str(&sse_frame(json!({"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 7}})));
        body.push_str(&sse_frame(json!({"type": "message_stop"})));

        let response = run_deferred_sse_body(body, 7, false)
            .await
            .expect("sse completion");
        assert_eq!(response.text, "캐시된 답");
        assert_eq!(response.input_tokens, Some(12));
        assert_eq!(response.output_tokens, Some(7));
        assert_eq!(response.cached_tokens, Some(10));
        assert_eq!(response.total_tokens, Some(19));
    }

    #[test]
    fn usage_accumulator_sums_cached_tokens_only_when_every_round_reports() {
        let mut round = usage_round(Some(10), Some(4), Some(14), None, None);
        round.cached_tokens = Some(6);
        let mut usage = UsageAccumulator::default();
        usage.record_round(round.clone());
        let receipt = usage.finish(1);
        assert_eq!(receipt.cached_tokens, Some(6));

        usage.record_round(round);
        let receipt = usage.finish(2);
        assert_eq!(receipt.cached_tokens, Some(12));

        // One round omitting the counter keeps the run-level total unknown
        // rather than undercounting the prompt-cache reads.
        let mut mixed = UsageAccumulator::default();
        mixed.record_round(usage_round(Some(1), Some(1), Some(2), None, None));
        let mut missing = usage_round(Some(1), Some(1), Some(2), None, None);
        missing.cached_tokens = None;
        mixed.record_round(missing);
        let receipt = mixed.finish(1);
        assert_eq!(receipt.cached_tokens, None);
    }

    #[test]
    fn trace_recorder_clips_utf8_spans_char_safely_and_enforces_cap() {
        // 600 Hangul syllables: byte-slicing at 280 bytes would split a
        // multi-byte codepoint, char-based clipping must not.
        let korean = "한".repeat(600);
        let long_detail = "detail-한".repeat(500);
        let recorder = new_trace_recorder();
        lock_trace_recorder(&recorder).record_span(
            "llm",
            &korean,
            0,
            5,
            "ok",
            &korean,
            Some(&long_detail),
        );
        let trace = finish_shared_trace(&recorder, None, &korean);
        let span = &trace.spans[0];
        assert_eq!(span.kind, "llm");
        assert_eq!(span.label.chars().count(), 280);
        assert_eq!(span.summary.chars().count(), 280);
        assert_eq!(
            span.detail
                .as_ref()
                .expect("clipped detail")
                .chars()
                .count(),
            1500
        );
        // Every surviving character is a full Hangul syllable, so the clip
        // landed on a char boundary, never mid-codepoint.
        assert!(span.summary.chars().all(|ch| ch == '한'));
        assert_eq!(trace.llm_calls, 1);
        assert_eq!(trace.version, TurnTrace::VERSION);
        // The actor label shares the summary char budget.
        assert_eq!(trace.actor_label.chars().count(), 280);

        // Spans past the cap are dropped while their counters keep counting.
        let many = new_trace_recorder();
        for index in 0..70 {
            lock_trace_recorder(&many).record_span("tool", "t", index, 1, "ok", "s", None);
        }
        lock_trace_recorder(&many).record_span("tool", "t", 71, 1, "error", "failed", None);
        let finished = finish_shared_trace(&many, None, "job:1");
        assert_eq!(finished.spans.len(), TRACE_SPAN_CAP);
        assert_eq!(finished.tool_calls, 71);
        assert_eq!(finished.error_count, 1);
        assert_eq!(
            finished.spans.last().expect("capped span").id,
            format!("s{}", TRACE_SPAN_CAP)
        );
    }

    #[test]
    fn turn_trace_serializes_optional_fields_and_round_trips() {
        let mut recorder = TraceRecorder::new();
        recorder.record_span("tool", "send_dm", 3, 42, "ok", "전송 성공", None);
        let bare = recorder.finish(None, "chat:human");
        let wire = serde_json::to_value(&bare).expect("serialize bare trace");
        assert_eq!(wire["version"], json!(1));
        assert_eq!(wire["cost_status"], json!("unknown"));
        assert!(wire.get("cost_usd").is_none());
        assert!(wire.get("provider").is_none());
        assert!(wire.get("model").is_none());
        assert!(wire["spans"][0].get("detail").is_none());
        assert_eq!(wire["spans"][0]["id"], json!("s1"));
        assert_eq!(wire["actor_label"], json!("chat:human"));

        let receipt = UsageReceipt {
            input_tokens: Some(5),
            output_tokens: Some(2),
            total_tokens: Some(7),
            cached_tokens: Some(4),
            tool_calls: 0,
            duration_ms: 9,
            provider: Some("z.ai".to_owned()),
            model: Some("glm-5.3".to_owned()),
            cost_usd: Some(0.5),
            cost_status: "known".to_owned(),
        };
        let rich = recorder.finish(Some(&receipt), "job:9");
        let wire = serde_json::to_value(&rich).expect("serialize rich trace");
        assert_eq!(wire["cost_usd"], json!(0.5));
        assert_eq!(wire["cached_tokens"], json!(4));
        assert_eq!(wire["total_tokens"], json!(7));
        assert_eq!(wire["provider"], json!("z.ai"));
        assert_eq!(wire["model"], json!("glm-5.3"));
        let parsed: TurnTrace = serde_json::from_value(wire).expect("round trip");
        assert_eq!(parsed, rich);
    }

    async fn start_recording_sse_server() -> (String, Arc<Mutex<Vec<String>>>, JoinHandle<()>) {
        let listener = TcpListener::bind("127.0.0.1:0").await.expect("bind");
        let addr = listener.local_addr().expect("addr");
        let captured = Arc::new(Mutex::new(Vec::new()));
        let seen = Arc::clone(&captured);
        let task = tokio::spawn(async move {
            loop {
                let Ok((mut socket, _)) = listener.accept().await else {
                    continue;
                };
                let seen = Arc::clone(&seen);
                tokio::spawn(async move {
                    let mut raw = Vec::new();
                    let mut buf = [0_u8; 8192];
                    let mut header_end = None;
                    for _ in 0..64 {
                        let read = match socket.read(&mut buf).await {
                            Ok(0) | Err(_) => break,
                            Ok(read) => read,
                        };
                        raw.extend_from_slice(&buf[..read]);
                        if let Some(pos) = raw.windows(4).position(|w| w == b"\r\n\r\n") {
                            header_end = Some(pos);
                            let head = String::from_utf8_lossy(&raw[..pos]).to_string();
                            let len = head
                                .lines()
                                .find_map(|line| {
                                    let (name, value) = line.split_once(':')?;
                                    name.trim()
                                        .eq_ignore_ascii_case("content-length")
                                        .then(|| value.trim().parse::<usize>().ok())
                                        .flatten()
                                })
                                .unwrap_or(0);
                            if raw.len() >= pos + 4 + len {
                                break;
                            }
                        }
                    }
                    if let Some(pos) = header_end {
                        let head = String::from_utf8_lossy(&raw[..pos]).to_string();
                        let body_start = (pos + 4).min(raw.len());
                        let body = String::from_utf8_lossy(&raw[body_start..]).to_string();
                        seen.lock()
                            .expect("capture lock")
                            .push(format!("{head}\n\n{body}"));
                    }
                    let head = "HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\nconnection: close\r\n\r\n";
                    if socket.write_all(head.as_bytes()).await.is_err() {
                        return;
                    }
                    let chunk = sse_chunk("스트림 정상", Value::String("stop".to_owned()));
                    let _ = socket
                        .write_all(format!("data: {chunk}\n\n").as_bytes())
                        .await;
                    let _ = socket.write_all(b"data: [DONE]\n\n").await;
                });
            }
        });
        (format!("http://{addr}/v1"), captured, task)
    }

    #[test]
    fn openai_compat_alias_and_empty_base_url_rejected() {
        let compat = HubBotLlmClient::new(
            "custom-openai",
            "local-model",
            "http://127.0.0.1:9999/v1",
            "",
            Duration::from_secs(5),
        )
        .expect("openai-compat client");
        assert_eq!(compat.provider(), "openai-compat");
        assert_eq!(compat.kind, ProviderKind::OpenAiCompatible);

        // Legacy aliases still resolve to the local Ollama kind.
        for alias in ["vllm", "litellm", "custom", "ollama-compat"] {
            let ollama = HubBotLlmClient::new(alias, "llama3.1", "", "", Duration::from_secs(5))
                .expect("ollama client");
            assert_eq!(ollama.provider(), "ollama", "alias={alias}");
            assert_eq!(ollama.kind, ProviderKind::Ollama, "alias={alias}");
            assert_eq!(ollama.base_url(), OLLAMA_DEFAULT_BASE_URL);
        }

        // Blank base_url must never fall back to OpenAI's default endpoint.
        let error = match HubBotLlmClient::new(
            "openai-compat",
            "local-model",
            "   ",
            "",
            Duration::from_secs(5),
        ) {
            Ok(_) => panic!("blank base_url must be rejected"),
            Err(error) => error,
        };
        assert!(
            matches!(error, LlmError::InvalidConfig(ref message) if message.contains("base_url")),
            "unexpected error: {error:?}"
        );
    }

    #[tokio::test]
    async fn openai_compat_keyless_non_streaming_omits_authorization_and_reasoning_effort() {
        let server = MockHttpServer::start(|_| (200, openai_reply("compat ok"))).await;
        let client = HubBotLlmClient::new(
            "openai-compat",
            "local-model",
            server.url("/v1"),
            "",
            Duration::from_secs(5),
        )
        .expect("client")
        .with_reasoning_effort(ReasoningEffort::High);
        let response = client
            .complete(
                &[LlmMessage::user("ping")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("completion");
        assert_eq!(response.text, "compat ok");
        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        assert!(
            !requests[0].headers.contains_key("authorization"),
            "keyless openai-compat must not send Authorization: {:?}",
            requests[0].headers
        );
        let body: Value = serde_json::from_str(&requests[0].body).expect("json body");
        assert!(
            body.get("reasoning_effort").is_none(),
            "openai-compat must never emit reasoning_effort: {body}"
        );
        assert_eq!(body["model"], "local-model");
    }

    #[tokio::test]
    async fn openai_compat_keyless_streaming_omits_authorization_and_reasoning_effort() {
        let (base_url, captured, task) = start_recording_sse_server().await;
        let client = HubBotLlmClient::new(
            "openai-compat",
            "local-model",
            base_url,
            "",
            Duration::from_secs(10),
        )
        .expect("client")
        .with_streaming(true)
        .with_reasoning_effort(ReasoningEffort::High);
        let response = client
            .complete(
                &[LlmMessage::user("ping")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("stream completion");
        assert_eq!(response.text, "스트림 정상");
        let recorded = captured.lock().expect("capture lock").clone();
        assert_eq!(recorded.len(), 1);
        let (head, body) = recorded[0]
            .split_once("\n\n")
            .expect("request head and body");
        assert!(
            !head
                .to_ascii_lowercase()
                .lines()
                .any(|line| line.trim_start().starts_with("authorization:")),
            "keyless streaming openai-compat must not send Authorization: {head}"
        );
        let body: Value = serde_json::from_str(body).expect("json body");
        assert!(
            body.get("reasoning_effort").is_none(),
            "streaming openai-compat must never emit reasoning_effort: {body}"
        );
        task.abort();
    }

    #[tokio::test]
    async fn openai_compat_fallback_with_different_base_url_gets_no_authorization() {
        let primary =
            MockHttpServer::start(|_| (503, json!({"error": {"message": "primary down"}}))).await;
        let fallback =
            MockHttpServer::start(|_| (200, openai_reply("compat fallback reply"))).await;
        let config = HubBotConfig {
            provider: "openai-compat".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "local-model".to_owned(),
            base_url: primary.url("/v1"),
            api_key: API_SECRET.to_owned(),
            fallback_provider: Some("openai-compat".to_owned()),
            fallback_model: Some("fallback-model".to_owned()),
            fallback_base_url: Some(fallback.url("/v1")),
            ..HubBotConfig::default()
        };
        let client = HubBotLlmClient::from_config(&config).expect("client");
        let fallback_client = client.fallbacks.first().expect("fallback client");
        assert!(
            fallback_client.credential.is_empty(),
            "primary key must not be inherited by a different openai-compat fallback endpoint"
        );
        let response = client
            .complete(
                &[LlmMessage::user("ping")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("failover completion");
        assert_eq!(response.text, "compat fallback reply");
        let fallback_requests = fallback.requests();
        assert_eq!(fallback_requests.len(), 1);
        assert!(
            !fallback_requests[0].headers.contains_key("authorization"),
            "different-endpoint fallback must not send Authorization: {:?}",
            fallback_requests[0].headers
        );
    }

    #[tokio::test]
    async fn openai_compat_frontier_with_different_base_url_gets_no_authorization_or_reasoning() {
        let fast = MockHttpServer::start(|_| (200, openai_reply("fast ok"))).await;
        let frontier = MockHttpServer::start(|_| (200, openai_reply("frontier ok"))).await;
        let config = HubBotConfig {
            provider: "openai-compat".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "fast-model".to_owned(),
            base_url: fast.url("/v1"),
            api_key: API_SECRET.to_owned(),
            frontier_provider: Some("openai-compat".to_owned()),
            frontier_model: Some("frontier-model".to_owned()),
            frontier_base_url: Some(frontier.url("/v1")),
            ..HubBotConfig::default()
        };
        let frontier_config = config.effective_frontier_config().expect("frontier slot");
        let client = HubBotLlmClient::from_config(&frontier_config).expect("frontier client");
        assert_eq!(client.provider(), "openai-compat");
        assert_eq!(client.model, "frontier-model");
        assert!(
            client.credential.is_empty(),
            "primary key must not leak into a different openai-compat frontier endpoint"
        );
        assert_eq!(client.reasoning, ReasoningEffort::High);
        let response = client
            .complete(
                &[LlmMessage::user("ping")],
                &[],
                None,
                CancellationToken::new(),
            )
            .await
            .expect("frontier completion");
        assert_eq!(response.text, "frontier ok");
        let requests = frontier.requests();
        assert_eq!(requests.len(), 1);
        assert!(
            !requests[0].headers.contains_key("authorization"),
            "different-endpoint frontier must not send Authorization: {:?}",
            requests[0].headers
        );
        let body: Value = serde_json::from_str(&requests[0].body).expect("json body");
        assert!(
            body.get("reasoning_effort").is_none(),
            "frontier default high effort must never be emitted on openai-compat: {body}"
        );
    }

    #[test]
    fn new_openai_compatible_providers_route_with_canonical_defaults_and_require_keys() {
        let expected = [
            ("openrouter", "https://openrouter.ai/api/v1"),
            ("xai", "https://api.x.ai/v1"),
            ("deepseek", "https://api.deepseek.com"),
            ("moonshot", "https://api.moonshot.ai/v1"),
            ("kimi-coding", "https://api.kimi.com/coding/v1"),
            (
                "qwen-cloud",
                "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
            ),
            ("minimax", "https://api.minimax.io/v1"),
            ("groq", "https://api.groq.com/openai/v1"),
            ("cerebras", "https://api.cerebras.ai/v1"),
            (
                "zhipu-bigmodel",
                "https://open.bigmodel.cn/api/coding/paas/v4",
            ),
        ];
        for (provider, expected_base) in expected {
            let client = HubBotLlmClient::new(
                provider,
                "test-model",
                "",
                API_SECRET,
                Duration::from_secs(5),
            )
            .unwrap_or_else(|error| panic!("{provider} client: {error:?}"));
            assert_eq!(client.provider(), provider, "provider={provider}");
            assert_eq!(
                client.kind,
                ProviderKind::OpenAiCompatible,
                "provider={provider}"
            );
            assert_eq!(client.base_url(), expected_base, "provider={provider}");

            let missing_key =
                HubBotLlmClient::new(provider, "test-model", "", "", Duration::from_secs(5));
            match missing_key {
                Ok(_) => panic!("{provider} must reject a missing key"),
                Err(LlmError::InvalidConfig(ref message)) => assert!(
                    message.contains("requires a nonempty API key or OAuth token"),
                    "{provider} unexpected message: {message}"
                ),
                Err(other) => panic!("{provider} unexpected error: {other:?}"),
            }
        }
    }
}
