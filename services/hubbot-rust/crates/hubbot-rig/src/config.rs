use hubbot_policy_core::clamp_concurrent_jobs;
use serde::{Deserialize, Serialize};
use std::net::SocketAddr;
use std::path::PathBuf;
use thiserror::Error;

fn default_provider() -> String {
    "none".to_owned()
}

fn default_none() -> String {
    "none".to_owned()
}

fn default_true() -> bool {
    true
}

fn default_stall_threshold_minutes() -> u32 {
    15
}

fn default_decision_mode() -> String {
    "off".to_owned()
}

fn default_decision_threshold() -> f64 {
    0.7
}

fn default_voice_call_timeout_ms() -> u64 {
    30_000
}

/// Default soft progress-detach threshold for voice turns. A voice turn still
/// running after this long returns interim guidance and keeps running in the
/// background instead of being aborted. The chat session must never block on
/// slow tool work, so this stays tight (12s).
pub const DEFAULT_VOICE_SOFT_DETACH_MS: u64 = 12_000;

/// Default soft progress-detach threshold for text turns. A text turn still
/// running after this long returns interim guidance and keeps running in the
/// background instead of being aborted (35s; long enough for ordinary tool
/// rounds while still preventing the chat session from blocking indefinitely).
pub const DEFAULT_TEXT_SOFT_DETACH_MS: u64 = 35_000;

/// Lower bound for any configured soft-detach threshold (keeps tests able to
/// use e.g. 100ms while blocking zero/absurdly small production values).
pub const MIN_SOFT_DETACH_MS: u64 = 50;

/// Upper bound for any configured soft-detach threshold.
pub const MAX_SOFT_DETACH_MS: u64 = 60_000;

/// Default model context window used by token-budget compaction.
pub const DEFAULT_CONTEXT_WINDOW_TOKENS: u64 = 128_000;
/// Default response/workspace reserve subtracted from the context window.
pub const DEFAULT_COMPACT_RESERVE_TOKENS: u64 = 16_384;
/// Default token budget retained for the newest uncompressed conversation tail.
pub const DEFAULT_COMPACT_KEEP_RECENT_TOKENS: u64 = 20_000;
/// Default maximum depth for in-task automatic handoff resets.
pub const DEFAULT_MAX_AUTO_HANDOFF_DEPTH: u32 = 2;
/// Default number of compactions in one segment that saturates the segment.
pub const DEFAULT_HANDOFF_COMPACT_SATURATION_COUNT: u32 = 2;

pub const MIN_CONTEXT_WINDOW_TOKENS: u64 = 8_000;
pub const MAX_CONTEXT_WINDOW_TOKENS: u64 = 1_000_000;
pub const MIN_COMPACT_RESERVE_TOKENS: u64 = 1_024;
pub const MAX_COMPACT_RESERVE_TOKENS: u64 = 200_000;
pub const MIN_COMPACT_KEEP_RECENT_TOKENS: u64 = 1_024;
pub const MAX_COMPACT_KEEP_RECENT_TOKENS: u64 = 200_000;
pub const MAX_AUTO_HANDOFF_DEPTH_LIMIT: u32 = 3;
pub const MIN_HANDOFF_COMPACT_SATURATION_COUNT: u32 = 1;
pub const MAX_HANDOFF_COMPACT_SATURATION_COUNT: u32 = 5;

/// Clamp the configured model context window into the supported range.
pub fn clamp_context_window_tokens(value: u64) -> u64 {
    value.clamp(MIN_CONTEXT_WINDOW_TOKENS, MAX_CONTEXT_WINDOW_TOKENS)
}

/// Clamp the completion/workspace reserve into the supported range.
pub fn clamp_compact_reserve_tokens(value: u64) -> u64 {
    value.clamp(MIN_COMPACT_RESERVE_TOKENS, MAX_COMPACT_RESERVE_TOKENS)
}

/// Clamp the retained recent-context token budget into the supported range.
pub fn clamp_compact_keep_recent_tokens(value: u64) -> u64 {
    value.clamp(
        MIN_COMPACT_KEEP_RECENT_TOKENS,
        MAX_COMPACT_KEEP_RECENT_TOKENS,
    )
}

/// Clamp the automatic handoff depth into the supported range.
pub fn clamp_max_auto_handoff_depth(value: u32) -> u32 {
    value.min(MAX_AUTO_HANDOFF_DEPTH_LIMIT)
}

/// Clamp the compaction-saturation handoff threshold into the supported range.
pub fn clamp_handoff_compact_saturation_count(value: u32) -> u32 {
    value.clamp(
        MIN_HANDOFF_COMPACT_SATURATION_COUNT,
        MAX_HANDOFF_COMPACT_SATURATION_COUNT,
    )
}

fn clamped_u64_from_lookup(
    get: &impl Fn(&str) -> Option<String>,
    name: &str,
    default: u64,
    clamp: fn(u64) -> u64,
) -> u64 {
    get(name)
        .and_then(|value| value.trim().parse::<u64>().ok())
        .map(clamp)
        .unwrap_or(default)
}

fn bool_from_lookup(get: &impl Fn(&str) -> Option<String>, name: &str) -> Option<bool> {
    get(name).map(|value| {
        matches!(
            value.trim().to_ascii_lowercase().as_str(),
            "1" | "true" | "on" | "yes"
        )
    })
}

/// Read `HUBBOT_CONTEXT_WINDOW_TOKENS` from a lookup function with clamping.
pub fn context_window_tokens_from_lookup(get: impl Fn(&str) -> Option<String>) -> u64 {
    clamped_u64_from_lookup(
        &get,
        "HUBBOT_CONTEXT_WINDOW_TOKENS",
        DEFAULT_CONTEXT_WINDOW_TOKENS,
        clamp_context_window_tokens,
    )
}

/// Read `HUBBOT_COMPACT_RESERVE_TOKENS` from a lookup function with clamping.
pub fn compact_reserve_tokens_from_lookup(get: impl Fn(&str) -> Option<String>) -> u64 {
    clamped_u64_from_lookup(
        &get,
        "HUBBOT_COMPACT_RESERVE_TOKENS",
        DEFAULT_COMPACT_RESERVE_TOKENS,
        clamp_compact_reserve_tokens,
    )
}

/// Read `HUBBOT_COMPACT_KEEP_RECENT_TOKENS` from a lookup function with clamping.
pub fn compact_keep_recent_tokens_from_lookup(get: impl Fn(&str) -> Option<String>) -> u64 {
    clamped_u64_from_lookup(
        &get,
        "HUBBOT_COMPACT_KEEP_RECENT_TOKENS",
        DEFAULT_COMPACT_KEEP_RECENT_TOKENS,
        clamp_compact_keep_recent_tokens,
    )
}

/// Read `HUBBOT_COMPACT_LLM_SUMMARY` from a lookup function. The deterministic
/// extractor remains the default; only explicit truthy values enable the
/// optional model-written summary pass.
pub fn compact_llm_summary_from_lookup(get: impl Fn(&str) -> Option<String>) -> bool {
    bool_from_lookup(&get, "HUBBOT_COMPACT_LLM_SUMMARY").unwrap_or(false)
}

/// Read `HUBBOT_MAX_AUTO_HANDOFF_DEPTH` from a lookup function with clamping.
pub fn max_auto_handoff_depth_from_lookup(get: impl Fn(&str) -> Option<String>) -> u32 {
    let value = clamped_u64_from_lookup(
        &get,
        "HUBBOT_MAX_AUTO_HANDOFF_DEPTH",
        u64::from(DEFAULT_MAX_AUTO_HANDOFF_DEPTH),
        |value| value.min(u64::from(MAX_AUTO_HANDOFF_DEPTH_LIMIT)),
    );
    u32::try_from(value).unwrap_or(DEFAULT_MAX_AUTO_HANDOFF_DEPTH)
}

/// Read `HUBBOT_HANDOFF_COMPACT_SATURATION_COUNT` from a lookup function.
pub fn handoff_compact_saturation_count_from_lookup(get: impl Fn(&str) -> Option<String>) -> u32 {
    let value = clamped_u64_from_lookup(
        &get,
        "HUBBOT_HANDOFF_COMPACT_SATURATION_COUNT",
        u64::from(DEFAULT_HANDOFF_COMPACT_SATURATION_COUNT),
        |value| {
            value.clamp(
                u64::from(MIN_HANDOFF_COMPACT_SATURATION_COUNT),
                u64::from(MAX_HANDOFF_COMPACT_SATURATION_COUNT),
            )
        },
    );
    u32::try_from(value).unwrap_or(DEFAULT_HANDOFF_COMPACT_SATURATION_COUNT)
}

fn default_context_window_tokens() -> u64 {
    context_window_tokens_from_lookup(|name| std::env::var(name).ok())
}

fn default_compact_reserve_tokens() -> u64 {
    compact_reserve_tokens_from_lookup(|name| std::env::var(name).ok())
}

fn default_compact_keep_recent_tokens() -> u64 {
    compact_keep_recent_tokens_from_lookup(|name| std::env::var(name).ok())
}

fn default_compact_llm_summary() -> bool {
    compact_llm_summary_from_lookup(|name| std::env::var(name).ok())
}

fn default_max_auto_handoff_depth() -> u32 {
    max_auto_handoff_depth_from_lookup(|name| std::env::var(name).ok())
}

fn default_handoff_compact_saturation_count() -> u32 {
    handoff_compact_saturation_count_from_lookup(|name| std::env::var(name).ok())
}

/// Generous per-LLM-request HTTP timeout for voice calls. A slow reasoning
/// or tool round must never be severed mid-flight by the old 30s clamp.
pub const DEFAULT_VOICE_LLM_HTTP_TIMEOUT_MS: u64 = 90_000;

/// Clamp a configured soft-detach threshold into the supported range.
pub fn clamp_soft_detach_ms(value: u64) -> u64 {
    value.clamp(MIN_SOFT_DETACH_MS, MAX_SOFT_DETACH_MS)
}

/// Read a soft-detach env override. Returns `Some(0)` when the variable is
/// set to `0` (explicitly disabled), `None` when unset or unparsable.
fn soft_detach_env_override(get: &impl Fn(&str) -> Option<String>, name: &str) -> Option<u64> {
    get(name).and_then(|value| value.trim().parse::<u64>().ok())
}

/// Read `HUBBOT_VOICE_SOFT_DETACH_MS` (0 disables) from a lookup function.
pub fn voice_soft_detach_ms_from_lookup(get: impl Fn(&str) -> Option<String>) -> Option<u64> {
    soft_detach_env_override(&get, "HUBBOT_VOICE_SOFT_DETACH_MS")
}

/// Read `HUBBOT_TEXT_SOFT_DETACH_MS` (0 disables) from a lookup function.
pub fn text_soft_detach_ms_from_lookup(get: impl Fn(&str) -> Option<String>) -> Option<u64> {
    soft_detach_env_override(&get, "HUBBOT_TEXT_SOFT_DETACH_MS")
}

/// Read `HUBBOT_VOICE_SOFT_DETACH_MS` (0 disables) from the process env.
pub fn voice_soft_detach_ms_from_env() -> Option<u64> {
    voice_soft_detach_ms_from_lookup(|name| std::env::var(name).ok())
}

/// Read `HUBBOT_TEXT_SOFT_DETACH_MS` (0 disables) from the process env.
pub fn text_soft_detach_ms_from_env() -> Option<u64> {
    text_soft_detach_ms_from_lookup(|name| std::env::var(name).ok())
}

/// Whether the chat/work session split (immediate work-session offload for
/// explicit background delegation or fleet-wide campaign requests) is
/// enabled. Enabled by default; a falsy `HUBBOT_CHAT_WORK_SPLIT` value
/// (`0`, `false`, `off`, case-insensitive) disables the offload.
pub fn chat_work_split_from_lookup(get: impl Fn(&str) -> Option<String>) -> bool {
    get("HUBBOT_CHAT_WORK_SPLIT")
        .map(|value| {
            !matches!(
                value.trim().to_ascii_lowercase().as_str(),
                "0" | "false" | "off" | "no"
            )
        })
        .unwrap_or(true)
}

/// Read `HUBBOT_CHAT_WORK_SPLIT` from the process env.
pub fn chat_work_split_from_env() -> bool {
    chat_work_split_from_lookup(|name| std::env::var(name).ok())
}

/// Default bot-report coalescing window before one digestion flush.
pub const DEFAULT_REPORT_COALESCE_MS: u64 = 4_000;

/// Upper bound for any configured bot-report coalescing window.
pub const MAX_REPORT_COALESCE_MS: u64 = 600_000;

/// Read the bot-report coalescing window (`HUBBOT_REPORT_COALESCE_MS`) from
/// the process environment.
///
/// The default is 4 seconds; `0` flushes immediately (used by tests). Values
/// above ten minutes are clamped.
pub fn report_coalesce_ms_from_env() -> u64 {
    report_coalesce_ms_from_lookup(|name| std::env::var(name).ok())
}

/// Read the bot-report coalescing window from a lookup function. Keeping this
/// pure makes the parsing and clamping rules testable without mutating the
/// process-wide environment.
pub fn report_coalesce_ms_from_lookup(get: impl Fn(&str) -> Option<String>) -> u64 {
    get("HUBBOT_REPORT_COALESCE_MS")
        .and_then(|value| value.trim().parse::<u64>().ok())
        .map(clamp_report_coalesce_ms)
        .unwrap_or(DEFAULT_REPORT_COALESCE_MS)
}

/// Clamp a requested coalescing window into the supported range (0 is valid
/// and means immediate flush).
pub fn clamp_report_coalesce_ms(value: u64) -> u64 {
    value.min(MAX_REPORT_COALESCE_MS)
}

/// HubBot's persisted model and decision-model configuration.
///
/// The field names intentionally mirror the Bun broker's JSON payload. A few
/// additive compatibility fields (`watchdog_enabled`, `decision_threshold`)
/// are retained so older Rust/Bun handoff documents deserialize without loss;
/// every field has a serde default so missing and future payloads remain
/// forward/backward compatible.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct HubBotConfig {
    #[serde(default = "default_provider")]
    pub provider: String,
    #[serde(default = "default_none")]
    pub auth_type: String,
    #[serde(default)]
    pub model: String,
    #[serde(default)]
    pub base_url: String,
    #[serde(default)]
    pub api_key: String,
    #[serde(default)]
    pub oauth_token: String,
    #[serde(default)]
    pub oauth_refresh_token: String,
    #[serde(default)]
    pub oauth_refresh_url: String,
    #[serde(default = "default_true")]
    pub confirm_before_action: bool,
    #[serde(default = "default_true")]
    pub auto_welcome: bool,
    #[serde(default = "default_true")]
    pub proactive_watchdog: bool,
    #[serde(default = "default_true")]
    pub watchdog_enabled: bool,
    #[serde(default = "default_stall_threshold_minutes")]
    pub stall_threshold_minutes: u32,
    #[serde(default)]
    pub system_prompt_extra: String,
    #[serde(default = "default_decision_mode")]
    pub decision_mode: String,
    #[serde(default = "default_none")]
    pub decision_provider: String,
    #[serde(default)]
    pub decision_model: String,
    #[serde(default)]
    pub decision_base_url: String,
    #[serde(default)]
    pub decision_api_key: String,
    #[serde(default = "default_decision_threshold")]
    pub decision_confidence_threshold: f64,
    #[serde(default = "default_decision_threshold")]
    pub decision_threshold: f64,
    #[serde(default = "default_context_window_tokens")]
    pub context_window_tokens: u64,
    #[serde(default = "default_compact_reserve_tokens")]
    pub compact_reserve_tokens: u64,
    #[serde(default = "default_compact_keep_recent_tokens")]
    pub compact_keep_recent_tokens: u64,
    #[serde(default = "default_compact_llm_summary")]
    pub compact_llm_summary: bool,
    #[serde(default = "default_max_auto_handoff_depth")]
    pub max_auto_handoff_depth: u32,
    #[serde(default = "default_handoff_compact_saturation_count")]
    pub handoff_compact_saturation_count: u32,
    #[serde(default = "default_voice_call_timeout_ms")]
    pub voice_call_timeout_ms: u64,
}

impl Default for HubBotConfig {
    fn default() -> Self {
        serde_json::from_value(serde_json::json!({})).expect("default HubBotConfig")
    }
}

impl HubBotConfig {
    /// The canonical provider id, applying the alias table used by the Bun
    /// implementation for legacy config files.
    pub fn canonical_provider(&self) -> String {
        canonical_provider_id(&self.provider)
    }

    /// The effective decision threshold, clamped to the canonical Bun band.
    pub fn effective_decision_threshold(&self) -> f64 {
        let selected =
            if (self.decision_threshold - default_decision_threshold()).abs() > f64::EPSILON {
                self.decision_threshold
            } else {
                self.decision_confidence_threshold
            };
        clamp_decision_threshold(selected)
    }

    /// Whether the watchdog is enabled after considering both field names.
    pub fn effective_watchdog_enabled(&self) -> bool {
        self.watchdog_enabled && self.proactive_watchdog
    }

    /// Effective context window after environment override and safety clamping.
    pub fn effective_context_window_tokens(&self) -> u64 {
        std::env::var("HUBBOT_CONTEXT_WINDOW_TOKENS")
            .ok()
            .and_then(|value| value.trim().parse::<u64>().ok())
            .unwrap_or(self.context_window_tokens)
            .clamp(MIN_CONTEXT_WINDOW_TOKENS, MAX_CONTEXT_WINDOW_TOKENS)
    }

    /// Effective reserve token budget after environment override and clamping.
    pub fn effective_compact_reserve_tokens(&self) -> u64 {
        std::env::var("HUBBOT_COMPACT_RESERVE_TOKENS")
            .ok()
            .and_then(|value| value.trim().parse::<u64>().ok())
            .unwrap_or(self.compact_reserve_tokens)
            .clamp(MIN_COMPACT_RESERVE_TOKENS, MAX_COMPACT_RESERVE_TOKENS)
    }

    /// Effective retained-tail budget after environment override and clamping.
    pub fn effective_compact_keep_recent_tokens(&self) -> u64 {
        std::env::var("HUBBOT_COMPACT_KEEP_RECENT_TOKENS")
            .ok()
            .and_then(|value| value.trim().parse::<u64>().ok())
            .unwrap_or(self.compact_keep_recent_tokens)
            .clamp(
                MIN_COMPACT_KEEP_RECENT_TOKENS,
                MAX_COMPACT_KEEP_RECENT_TOKENS,
            )
    }

    /// Whether the optional LLM-written compaction summary is enabled.
    pub fn effective_compact_llm_summary(&self) -> bool {
        std::env::var("HUBBOT_COMPACT_LLM_SUMMARY")
            .ok()
            .map(|value| {
                matches!(
                    value.trim().to_ascii_lowercase().as_str(),
                    "1" | "true" | "on" | "yes"
                )
            })
            .unwrap_or(self.compact_llm_summary)
    }

    /// Effective maximum automatic handoff depth after environment override.
    pub fn effective_max_auto_handoff_depth(&self) -> u32 {
        let value = std::env::var("HUBBOT_MAX_AUTO_HANDOFF_DEPTH")
            .ok()
            .and_then(|value| value.trim().parse::<u32>().ok())
            .unwrap_or(self.max_auto_handoff_depth);
        clamp_max_auto_handoff_depth(value)
    }

    /// Effective compaction-saturation threshold after environment override.
    pub fn effective_handoff_compact_saturation_count(&self) -> u32 {
        let value = std::env::var("HUBBOT_HANDOFF_COMPACT_SATURATION_COUNT")
            .ok()
            .and_then(|value| value.trim().parse::<u32>().ok())
            .unwrap_or(self.handoff_compact_saturation_count);
        clamp_handoff_compact_saturation_count(value)
    }

    /// Merge an authenticated turn configuration onto this (potentially
    /// broker-redacted) configuration with strict clear and provider-match
    /// semantics so stale credentials are never resurrected or mixed across
    /// providers.
    pub fn merge_authenticated(&self, auth: &HubBotConfig) -> HubBotConfig {
        let auth_provider = auth.canonical_provider();
        if auth_provider == "none" {
            return self.clone();
        }
        let self_provider = self.canonical_provider();
        if self_provider == "none" || self_provider != auth_provider {
            return auth.clone();
        }

        let mut merged = auth.clone();
        if merged.model.trim().is_empty() && !self.model.trim().is_empty() {
            merged.model = self.model.clone();
        }
        if merged.base_url.trim().is_empty() && !self.base_url.trim().is_empty() {
            merged.base_url = self.base_url.clone();
        }
        if merged.system_prompt_extra.trim().is_empty()
            && !self.system_prompt_extra.trim().is_empty()
        {
            merged.system_prompt_extra = self.system_prompt_extra.clone();
        }
        let merged_decision_provider = canonical_provider_id(&merged.decision_provider);
        let self_decision_provider = canonical_provider_id(&self.decision_provider);
        if merged_decision_provider == "none" && self_decision_provider != "none" {
            merged.decision_provider = self.decision_provider.clone();
        }
        if merged.decision_model.trim().is_empty() && !self.decision_model.trim().is_empty() {
            merged.decision_model = self.decision_model.clone();
        }
        if merged.decision_base_url.trim().is_empty() && !self.decision_base_url.trim().is_empty() {
            merged.decision_base_url = self.decision_base_url.clone();
        }
        merged
    }

    /// Overlay cached credentials onto a freshly fetched (redacted) broker
    /// configuration for background jobs without resurrecting cleared configs
    /// or leaking credentials across providers.
    pub fn overlay_cached_credentials(&self, cached: &HubBotConfig) -> HubBotConfig {
        let self_provider = self.canonical_provider();
        if self_provider == "none" || self_provider != cached.canonical_provider() {
            return self.clone();
        }

        let mut merged = self.clone();
        if merged.api_key.trim().is_empty() && !cached.api_key.trim().is_empty() {
            merged.api_key = cached.api_key.clone();
        }
        if merged.oauth_token.trim().is_empty() && !cached.oauth_token.trim().is_empty() {
            merged.oauth_token = cached.oauth_token.clone();
        }
        if merged.oauth_refresh_token.trim().is_empty()
            && !cached.oauth_refresh_token.trim().is_empty()
        {
            merged.oauth_refresh_token = cached.oauth_refresh_token.clone();
        }
        let self_decision_provider = canonical_provider_id(&self.decision_provider);
        let cached_decision_provider = canonical_provider_id(&cached.decision_provider);
        if merged.decision_api_key.trim().is_empty()
            && !cached.decision_api_key.trim().is_empty()
            && self_decision_provider != "none"
            && self_decision_provider == cached_decision_provider
        {
            merged.decision_api_key = cached.decision_api_key.clone();
        }
        merged
    }
}

/// Canonical provider-id normalization shared by config, decision routing,
/// and LLM construction.
pub fn canonical_provider_id(id: &str) -> String {
    let lower = id.trim().to_ascii_lowercase();
    let aliased = match lower.as_str() {
        "openai-compat" | "ollama-compat" | "custom" | "custom-openai" | "litellm" | "vllm" => {
            "ollama"
        }
        "custom-anthropic" => "anthropic-compat",
        "z.ai" | "glm" | "glm-coding" => "zai",
        "grok" => "xai",
        "kimi" => "kimi-coding",
        "qwen" | "dashscope" => "qwen-cloud",
        "ocx" | "opencodex" => "ocx-proxy",
        _ => lower.as_str(),
    };
    if aliased.is_empty() {
        "none".to_owned()
    } else {
        aliased.to_owned()
    }
}

/// Clamp a decision confidence threshold into Bun's canonical 0.40..0.95 band.
pub fn clamp_decision_threshold(value: f64) -> f64 {
    if !value.is_finite() {
        return default_decision_threshold();
    }
    let rounded = (value * 100.0).round() / 100.0;
    rounded.clamp(0.4, 0.95)
}

/// Runtime environment for the sidecar process.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct HubBotRuntimeEnv {
    pub broker_url: String,
    pub bind_addr: SocketAddr,
    pub hub_token: String,
    pub db_path: PathBuf,
    pub max_concurrent_jobs: usize,
}

/// Runtime environment configuration error.
#[derive(Clone, Debug, PartialEq, Eq, Error)]
pub enum ConfigError {
    #[error("broker URL must use http or https")]
    InvalidBrokerScheme,
    #[error("broker URL must resolve to a loopback host")]
    NonLoopbackBrokerUrl,
    #[error("broker URL is invalid: {0}")]
    InvalidBrokerUrl(String),
    #[error("HUBBOT_BIND_ADDR is invalid: {0}")]
    InvalidBindAddr(String),
}

impl HubBotRuntimeEnv {
    /// Read the process environment.
    pub fn from_env() -> Result<Self, ConfigError> {
        Self::from_lookup(|name| std::env::var(name).ok())
    }

    /// Read configuration from a lookup function. Keeping this pure makes the
    /// parsing and loopback rules testable without mutating process-wide env.
    pub fn from_lookup(get: impl Fn(&str) -> Option<String>) -> Result<Self, ConfigError> {
        let broker_url = get("HUBBOT_BROKER_URL")
            .filter(|value| !value.trim().is_empty())
            .unwrap_or_else(|| "http://127.0.0.1:7899".to_owned());
        validate_loopback_broker_url(&broker_url)?;

        let bind_raw = get("HUBBOT_BIND_ADDR")
            .filter(|value| !value.trim().is_empty())
            .unwrap_or_else(|| "127.0.0.1:7898".to_owned());
        let bind_addr = bind_raw
            .parse::<SocketAddr>()
            .map_err(|_| ConfigError::InvalidBindAddr(bind_raw.clone()))?;

        let hub_token = get("CLAUDE_PEERS_HUB_TOKEN")
            .or_else(|| get("HUBBOT_TOKEN"))
            .unwrap_or_default();

        let db_path = get("HUBBOT_DB_PATH")
            .filter(|value| !value.trim().is_empty())
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from("/var/lib/claude-peers/hubbot-rust.db"));

        let requested_jobs = get("HUBBOT_MAX_CONCURRENT_JOBS")
            .and_then(|value| value.parse::<u32>().ok())
            .unwrap_or(hubbot_policy_core::HUBBOT_DEFAULT_CONCURRENT_JOBS);

        Ok(Self {
            broker_url: broker_url.trim_end_matches('/').to_owned(),
            bind_addr,
            hub_token,
            db_path,
            max_concurrent_jobs: clamp_concurrent_jobs(requested_jobs) as usize,
        })
    }

    /// A test runtime rooted at a temporary database path.
    pub fn for_test(db_path: PathBuf) -> Self {
        Self {
            broker_url: "http://127.0.0.1:7899".to_owned(),
            bind_addr: "127.0.0.1:7898".parse().expect("loopback bind addr"),
            hub_token: "test-token".to_owned(),
            db_path,
            max_concurrent_jobs: hubbot_policy_core::HUBBOT_DEFAULT_CONCURRENT_JOBS as usize,
        }
    }
}

fn validate_loopback_broker_url(raw: &str) -> Result<(), ConfigError> {
    let url = reqwest::Url::parse(raw)
        .map_err(|error| ConfigError::InvalidBrokerUrl(error.to_string()))?;
    if !matches!(url.scheme(), "http" | "https") {
        return Err(ConfigError::InvalidBrokerScheme);
    }
    let host = url.host_str().unwrap_or_default();
    let loopback = host == "localhost"
        || host.ends_with(".localhost")
        || host == "::1"
        || host
            .parse::<std::net::Ipv4Addr>()
            .is_ok_and(|ip| ip.is_loopback());
    if loopback {
        Ok(())
    } else {
        Err(ConfigError::NonLoopbackBrokerUrl)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn soft_detach_env_overrides_parse_disable_and_clamp() {
        assert_eq!(
            voice_soft_detach_ms_from_lookup(|_| None),
            None,
            "unset env must not override"
        );
        assert_eq!(
            voice_soft_detach_ms_from_lookup(|name| {
                (name == "HUBBOT_VOICE_SOFT_DETACH_MS").then(|| "0".to_owned())
            }),
            Some(0)
        );
        assert_eq!(
            voice_soft_detach_ms_from_lookup(|name| {
                (name == "HUBBOT_VOICE_SOFT_DETACH_MS").then(|| " 2500 ".to_owned())
            }),
            Some(2_500)
        );
        assert_eq!(
            voice_soft_detach_ms_from_lookup(|name| {
                (name == "HUBBOT_VOICE_SOFT_DETACH_MS").then(|| "not-a-number".to_owned())
            }),
            None
        );
        assert_eq!(
            text_soft_detach_ms_from_lookup(|name| {
                (name == "HUBBOT_TEXT_SOFT_DETACH_MS").then(|| "0".to_owned())
            }),
            Some(0)
        );
        assert_eq!(clamp_soft_detach_ms(1), MIN_SOFT_DETACH_MS);
        assert_eq!(clamp_soft_detach_ms(100), 100);
        assert_eq!(clamp_soft_detach_ms(u64::MAX), MAX_SOFT_DETACH_MS);
    }

    #[test]
    fn soft_detach_defaults_are_tight_and_clamped() {
        assert_eq!(DEFAULT_TEXT_SOFT_DETACH_MS, 35_000);
        assert_eq!(DEFAULT_VOICE_SOFT_DETACH_MS, 12_000);
        const {
            assert!(DEFAULT_TEXT_SOFT_DETACH_MS <= MAX_SOFT_DETACH_MS);
            assert!(DEFAULT_VOICE_SOFT_DETACH_MS <= MAX_SOFT_DETACH_MS);
        }
    }

    #[test]
    fn chat_work_split_env_default_true_and_falsy_values_disable() {
        assert!(chat_work_split_from_lookup(|_| None));
        assert!(chat_work_split_from_lookup(|name| {
            (name == "HUBBOT_CHAT_WORK_SPLIT").then(|| "1".to_owned())
        }));
        assert!(chat_work_split_from_lookup(|name| {
            (name == "HUBBOT_CHAT_WORK_SPLIT").then(|| "true".to_owned())
        }));
        for falsy in ["0", "false", "off", "no", "OFF", " False "] {
            assert!(
                !chat_work_split_from_lookup(|name| {
                    (name == "HUBBOT_CHAT_WORK_SPLIT").then(|| falsy.to_owned())
                }),
                "{falsy} must disable the chat/work split"
            );
        }
    }

    #[test]
    fn report_coalesce_ms_defaults_clamps_and_allows_zero() {
        assert_eq!(
            report_coalesce_ms_from_lookup(|_| None),
            DEFAULT_REPORT_COALESCE_MS
        );
        assert_eq!(
            report_coalesce_ms_from_lookup(|name| {
                (name == "HUBBOT_REPORT_COALESCE_MS").then(|| "0".to_owned())
            }),
            0
        );
        assert_eq!(
            report_coalesce_ms_from_lookup(|name| {
                (name == "HUBBOT_REPORT_COALESCE_MS").then(|| "  250 ".to_owned())
            }),
            250
        );
        assert_eq!(
            report_coalesce_ms_from_lookup(|name| {
                (name == "HUBBOT_REPORT_COALESCE_MS").then(|| u64::MAX.to_string())
            }),
            MAX_REPORT_COALESCE_MS
        );
        assert_eq!(
            report_coalesce_ms_from_lookup(|name| {
                (name == "HUBBOT_REPORT_COALESCE_MS").then(|| "not-a-number".to_owned())
            }),
            DEFAULT_REPORT_COALESCE_MS
        );
    }

    #[test]
    fn config_deserializes_empty_and_extra_fields() {
        let config: HubBotConfig = serde_json::from_str(r#"{"future_field": 1}"#).expect("parse");
        assert_eq!(config.provider, "none");
        assert_eq!(config.auth_type, "none");
        assert!(config.confirm_before_action);
        assert!(config.auto_welcome);
        assert!(config.proactive_watchdog);
        assert!(config.watchdog_enabled);
        assert_eq!(config.stall_threshold_minutes, 15);
        assert_eq!(config.decision_mode, "off");
        assert_eq!(config.effective_decision_threshold(), 0.7);
        assert_eq!(config.voice_call_timeout_ms, 30_000);
    }

    #[test]
    fn config_matches_bun_shape_and_aliases() {
        let raw = r#"{
            "provider":"z.ai",
            "auth_type":"api_key",
            "model":"glm-5.3",
            "base_url":"https://api.z.ai/api/coding/paas/v4",
            "api_key":"secret",
            "oauth_token":"",
            "oauth_refresh_token":"",
            "oauth_refresh_url":"",
            "confirm_before_action":false,
            "auto_welcome":false,
            "proactive_watchdog":false,
            "stall_threshold_minutes":30,
            "system_prompt_extra":"extra",
            "decision_mode":"shadow",
            "decision_provider":"local-ollaya",
            "decision_model":"laya:multilingual",
            "decision_base_url":"http://127.0.0.1:11435",
            "decision_api_key":"",
            "decision_confidence_threshold":0.81
        }"#;
        let config: HubBotConfig = serde_json::from_str(raw).expect("parse");
        assert_eq!(config.canonical_provider(), "zai");
        assert!(!config.confirm_before_action);
        assert!(!config.effective_watchdog_enabled());
        assert_eq!(config.effective_decision_threshold(), 0.81);
    }

    #[test]
    fn decision_threshold_compatibility_field_wins_when_set() {
        let config: HubBotConfig = serde_json::from_str(
            r#"{"decision_confidence_threshold":0.5,"decision_threshold":0.9}"#,
        )
        .expect("parse");
        assert_eq!(config.effective_decision_threshold(), 0.9);
    }

    #[test]
    fn runtime_env_defaults_and_policy_clamp() {
        let env = HubBotRuntimeEnv::from_lookup(|name| {
            (name == "HUBBOT_MAX_CONCURRENT_JOBS").then(|| "99".to_owned())
        })
        .expect("env");
        assert_eq!(env.broker_url, "http://127.0.0.1:7899");
        assert_eq!(env.bind_addr.to_string(), "127.0.0.1:7898");
        assert_eq!(
            env.db_path,
            PathBuf::from("/var/lib/claude-peers/hubbot-rust.db")
        );
        assert_eq!(
            env.max_concurrent_jobs,
            hubbot_policy_core::HUBBOT_MAX_CONCURRENT_JOBS as usize
        );
    }

    #[test]
    fn runtime_env_reads_hub_token_and_zero_clamps_to_one() {
        let env = HubBotRuntimeEnv::from_lookup(|name| match name {
            "CLAUDE_PEERS_HUB_TOKEN" => Some("hub-secret".to_owned()),
            "HUBBOT_MAX_CONCURRENT_JOBS" => Some("0".to_owned()),
            _ => None,
        })
        .expect("env");
        assert_eq!(env.hub_token, "hub-secret");
        assert_eq!(env.max_concurrent_jobs, 1);
    }

    #[test]
    fn broker_url_must_be_loopback() {
        assert!(
            HubBotRuntimeEnv::from_lookup(|name| {
                (name == "HUBBOT_BROKER_URL").then(|| "https://example.com".to_owned())
            })
            .is_err()
        );
        assert!(
            HubBotRuntimeEnv::from_lookup(|name| {
                (name == "HUBBOT_BROKER_URL").then(|| "ftp://127.0.0.1".to_owned())
            })
            .is_err()
        );
        assert!(
            HubBotRuntimeEnv::from_lookup(|name| {
                (name == "HUBBOT_BROKER_URL").then(|| "http://localhost:7899".to_owned())
            })
            .is_ok()
        );
    }

    #[test]
    fn merge_authenticated_preserves_same_provider_credentials_and_backfills_blank_fields() {
        let redacted = HubBotConfig {
            provider: "z.ai".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "glm-5.3".to_owned(),
            base_url: "https://api.z.ai/api/coding/paas/v4".to_owned(),
            api_key: String::new(),
            oauth_token: String::new(),
            oauth_refresh_token: String::new(),
            system_prompt_extra: "broker prompt extra".to_owned(),
            decision_provider: "openai".to_owned(),
            decision_model: "gpt-4o-mini".to_owned(),
            decision_base_url: "https://api.openai.com/v1".to_owned(),
            decision_api_key: String::new(),
            ..HubBotConfig::default()
        };
        let auth = HubBotConfig {
            provider: "zai".to_owned(),
            auth_type: "api_key".to_owned(),
            model: String::new(),
            base_url: String::new(),
            api_key: "zai-real-key".to_owned(),
            oauth_token: "zai-oauth".to_owned(),
            oauth_refresh_token: "zai-refresh".to_owned(),
            system_prompt_extra: String::new(),
            decision_provider: "none".to_owned(),
            decision_model: String::new(),
            decision_base_url: String::new(),
            decision_api_key: "decision-real-key".to_owned(),
            ..HubBotConfig::default()
        };

        let merged = redacted.merge_authenticated(&auth);
        assert_eq!(merged.canonical_provider(), "zai");
        assert_eq!(merged.api_key, "zai-real-key");
        assert_eq!(merged.oauth_token, "zai-oauth");
        assert_eq!(merged.oauth_refresh_token, "zai-refresh");
        assert_eq!(merged.decision_api_key, "decision-real-key");
        assert_eq!(merged.model, "glm-5.3");
        assert_eq!(merged.base_url, "https://api.z.ai/api/coding/paas/v4");
        assert_eq!(merged.system_prompt_extra, "broker prompt extra");
        assert_eq!(merged.decision_provider, "openai");
        assert_eq!(merged.decision_model, "gpt-4o-mini");
        assert_eq!(merged.decision_base_url, "https://api.openai.com/v1");

        // When auth is cleared ("none"), merge_authenticated never backfills from auth.
        let cleared_auth = HubBotConfig {
            provider: "none".to_owned(),
            api_key: "must-not-copy".to_owned(),
            ..HubBotConfig::default()
        };
        assert_eq!(redacted.merge_authenticated(&cleared_auth), redacted);

        // When providers differ, prefer the live authenticated turn config without mixing.
        let different_context = HubBotConfig {
            provider: "openai".to_owned(),
            model: "gpt-4o".to_owned(),
            base_url: "https://api.openai.com/v1".to_owned(),
            ..HubBotConfig::default()
        };
        assert_eq!(different_context.merge_authenticated(&auth), auth);
    }

    #[test]
    fn overlay_cached_credentials_does_not_resurrect_cleared_none_config() {
        let cleared = HubBotConfig::default();
        let cached = HubBotConfig {
            provider: "zai".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "glm-5.3".to_owned(),
            api_key: "cached-zai-secret".to_owned(),
            oauth_token: "cached-oauth".to_owned(),
            oauth_refresh_token: "cached-refresh".to_owned(),
            decision_provider: "openai".to_owned(),
            decision_api_key: "cached-decision-secret".to_owned(),
            ..HubBotConfig::default()
        };

        let overlaid = cleared.overlay_cached_credentials(&cached);
        assert_eq!(overlaid.canonical_provider(), "none");
        assert!(overlaid.api_key.is_empty());
        assert!(overlaid.oauth_token.is_empty());
        assert!(overlaid.oauth_refresh_token.is_empty());
        assert!(overlaid.decision_api_key.is_empty());
    }

    #[test]
    fn overlay_cached_credentials_does_not_leak_across_switched_providers() {
        let cached = HubBotConfig {
            provider: "zai".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "glm-5.3".to_owned(),
            api_key: "cached-zai-secret".to_owned(),
            oauth_token: "cached-oauth".to_owned(),
            oauth_refresh_token: "cached-refresh".to_owned(),
            decision_provider: "openai".to_owned(),
            decision_api_key: "cached-decision-secret".to_owned(),
            ..HubBotConfig::default()
        };

        let switched = HubBotConfig {
            provider: "openai".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "gpt-4o-mini".to_owned(),
            decision_provider: "openai".to_owned(),
            ..HubBotConfig::default()
        };
        let overlaid_switched = switched.overlay_cached_credentials(&cached);
        assert_eq!(overlaid_switched, switched);
        assert!(overlaid_switched.api_key.is_empty());
        assert!(overlaid_switched.oauth_token.is_empty());
        assert!(overlaid_switched.oauth_refresh_token.is_empty());
        assert!(overlaid_switched.decision_api_key.is_empty());

        // Same provider overlays main credentials, and overlays decision_api_key only
        // when decision_provider matches and is neither blank nor "none".
        let same_different_decision = HubBotConfig {
            provider: "zai".to_owned(),
            model: "glm-5.3".to_owned(),
            decision_provider: "anthropic".to_owned(),
            ..HubBotConfig::default()
        };
        let overlaid_diff_dec = same_different_decision.overlay_cached_credentials(&cached);
        assert_eq!(overlaid_diff_dec.api_key, "cached-zai-secret");
        assert_eq!(overlaid_diff_dec.oauth_token, "cached-oauth");
        assert_eq!(overlaid_diff_dec.oauth_refresh_token, "cached-refresh");
        assert!(overlaid_diff_dec.decision_api_key.is_empty());

        let same_matching_decision = HubBotConfig {
            provider: "z.ai".to_owned(),
            model: "glm-5.3".to_owned(),
            decision_provider: "openai".to_owned(),
            ..HubBotConfig::default()
        };
        let overlaid_match_dec = same_matching_decision.overlay_cached_credentials(&cached);
        assert_eq!(overlaid_match_dec.api_key, "cached-zai-secret");
        assert_eq!(
            overlaid_match_dec.decision_api_key,
            "cached-decision-secret"
        );
    }
}
