use crate::config::{HubBotConfig, canonical_provider_id};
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
use rig_core::providers::openai::wire::{OPENAI, OpenAIConfig, ZAI_CODING};
use rig_core::streaming::CompletionStream;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::sync::Arc;
use std::time::Duration;
use thiserror::Error;
use tokio_util::sync::CancellationToken;

const DEFAULT_STREAM_IDLE_TIMEOUT: Duration = Duration::from_secs(90);
const DEFAULT_NON_STREAM_TIMEOUT: Duration = Duration::from_secs(600);
const ENV_STREAMING: &str = "HUBBOT_LLM_STREAMING";
const ENV_IDLE_TIMEOUT_SECS: &str = "HUBBOT_LLM_IDLE_TIMEOUT_SECS";
const ENV_TIMEOUT_SECS: &str = "HUBBOT_LLM_TIMEOUT_SECS";
const ANTHROPIC_DEFAULT_MAX_TOKENS: u64 = 4_096;
const OCX_PROXY_DEFAULT_BASE_URL: &str = "http://127.0.0.1:8080/v1";
const OLLAMA_DEFAULT_BASE_URL: &str = "http://127.0.0.1:11434";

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
    pub truncated: bool,
    pub provider: String,
    pub model: String,
    pub raw: Value,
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

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum ProviderKind {
    OpenAiCompatible,
    Anthropic,
    Gemini,
    Ollama,
}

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
            "openai" | "zai" | "ocx-proxy" | "codex-oauth" | "oauth-bearer" => {
                ProviderKind::OpenAiCompatible
            }
            "anthropic" | "anthropic-compat" => ProviderKind::Anthropic,
            "gemini" => ProviderKind::Gemini,
            "ollama" => ProviderKind::Ollama,
            "" | "none" => return Err(LlmError::UnsupportedProvider("none".to_owned())),
            _ => return Err(LlmError::UnsupportedProvider(provider)),
        };
        let model = model.into();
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
        let credential = credential.into();
        let requires_credential = matches!(
            provider.as_str(),
            "openai" | "zai" | "anthropic" | "gemini" | "codex-oauth" | "oauth-bearer"
        ) || (provider == "anthropic-compat"
            && !credential.trim().is_empty());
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
        })
    }

    /// Construct from Bun-compatible HubBot configuration.
    pub fn from_config(config: &HubBotConfig) -> Result<Self, LlmError> {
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
        Ok(Self::new(
            config.canonical_provider(),
            config.model.clone(),
            config.base_url.clone(),
            credential,
            env_secs(ENV_TIMEOUT_SECS).unwrap_or(DEFAULT_NON_STREAM_TIMEOUT),
        )?
        .with_streaming(streaming_from_env_and_endpoint(
            &config.canonical_provider(),
            &config.base_url,
        ))
        .with_idle_timeout(env_secs(ENV_IDLE_TIMEOUT_SECS).unwrap_or(DEFAULT_STREAM_IDLE_TIMEOUT)))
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

    /// Override the per-chunk streaming idle timeout. `Duration::ZERO`
    /// disables the idle cutoff entirely (unlimited).
    pub fn with_idle_timeout(mut self, idle_timeout: Duration) -> Self {
        self.idle_timeout = idle_timeout;
        self
    }

    /// The canonical provider id.
    pub fn provider(&self) -> &str {
        &self.provider
    }

    /// The configured model identifier.
    pub fn model(&self) -> &str {
        &self.model
    }

    /// Run one non-streaming completion turn. Dropping the provider future on
    /// cancellation aborts the underlying HTTP request; each call takes its
    /// own [`CancellationToken`], so independent work sessions never share a
    /// cancellation lifecycle accidentally.
    /// Run one completion turn, streaming or not depending on
    /// configuration. Streaming turns apply a per-chunk idle timeout (every
    /// received chunk resets it, so an actively thinking/streaming model is
    /// never cut off by a wall clock); non-streaming turns apply the
    /// configured total timeout, or none at all when it is zero.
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
        let request = self.build_request(messages, tools, max_tokens)?;
        if self.streaming {
            return self.call_provider_streaming(request, &cancellation).await;
        }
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

    fn build_request(
        &self,
        messages: &[LlmMessage],
        tools: &[LlmToolDef],
        max_tokens: Option<u64>,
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
        request = request.max_tokens(effective_max_tokens);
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
        LlmTurnResponse {
            text,
            tool_calls,
            input_tokens: response.usage.input_tokens,
            output_tokens: response.usage.output_tokens,
            total_tokens: response.usage.total_tokens,
            truncated,
            provider: self.provider.clone(),
            model: response.model().unwrap_or(&self.model).to_owned(),
            raw: response.raw,
        }
    }

    fn provider_error(&self, error: ProviderError) -> LlmError {
        LlmError::Provider(self.redactor.redact(&error.to_string()))
    }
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

    fn openai_client(base_url: String, timeout: Duration) -> HubBotLlmClient {
        HubBotLlmClient::new("openai", "glm-5.3", base_url, API_SECRET, timeout).expect("client")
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
}
