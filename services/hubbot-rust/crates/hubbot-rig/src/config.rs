use hubbot_policy_core::clamp_concurrent_jobs;
use serde::{Deserialize, Serialize};
use std::fmt;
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
/// background instead of being aborted (8s; fast enough that the user gets an
/// immediate natural acknowledgement instead of silent waiting, while quick
/// single-turn answers still complete fully in the foreground).
pub const DEFAULT_TEXT_SOFT_DETACH_MS: u64 = 8_000;

/// Lower bound for any configured soft-detach threshold (keeps tests able to
/// use e.g. 100ms while blocking zero/absurdly small production values).
pub const MIN_SOFT_DETACH_MS: u64 = 50;

/// Upper bound for any configured soft-detach threshold.
pub const MAX_SOFT_DETACH_MS: u64 = 60_000;

/// Default confidence gate for the decision-model fact prefetch: only
/// classifier results at or above this confidence inject the pre-turn fact
/// snapshot.
pub const DEFAULT_DECISION_CONFIDENCE_THRESHOLD: f64 = 0.65;

/// Canonical OpenCode Zen gateway base URL (OpenAI-compatible chat
/// completions endpoint root).
pub const OPENCODE_DEFAULT_BASE_URL: &str = "https://opencode.ai/zen/v1";

/// Default free-tier chat model served by the OpenCode Zen gateway.
pub const OPENCODE_DEFAULT_FREE_LLM_MODEL: &str = "deepseek-v4.1-flash-free";

/// Default OpenCode free-tier decision classifier model used when the
/// decision mode is enabled but no decision provider/model is configured.
pub const OPENCODE_DEFAULT_DECISION_MODEL: &str = "jev-1.13-free";

/// Whether `provider` is any accepted spelling of the OpenCode Zen gateway
/// (`opencode`, `opencode-zen`, `opencode.ai`).
pub fn is_opencode_provider(provider: &str) -> bool {
    matches!(
        provider.trim().to_ascii_lowercase().as_str(),
        "opencode" | "opencode-zen" | "opencode.ai"
    )
}

/// Whether an OpenCode Zen model id runs on the keyless free tier:
/// `-free`-suffixed models and `big-pickle`.
pub fn is_opencode_free_model(model: &str) -> bool {
    let model = model.trim().to_ascii_lowercase();
    model == "big-pickle" || model.ends_with("-free")
}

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

/// Silence before the first automatic progress heartbeat (Issue #254).
pub const DEFAULT_PROGRESS_HEARTBEAT_INITIAL_MS: u64 = 30_000;
/// Minimum gap between later heartbeat attempts.
pub const DEFAULT_PROGRESS_HEARTBEAT_INTERVAL_MS: u64 = 45_000;
/// Heartbeat attempts allowed per turn or job.
pub const DEFAULT_PROGRESS_HEARTBEAT_MAX_COUNT: u64 = 4;

fn u64_env_or(name: &str, default: u64) -> u64 {
    std::env::var(name)
        .ok()
        .and_then(|value| value.trim().parse().ok())
        .unwrap_or(default)
}

/// Read `HUBBOT_PROGRESS_HEARTBEAT_INITIAL_MS` (0 disables).
pub fn progress_heartbeat_initial_ms_from_env() -> u64 {
    u64_env_or(
        "HUBBOT_PROGRESS_HEARTBEAT_INITIAL_MS",
        DEFAULT_PROGRESS_HEARTBEAT_INITIAL_MS,
    )
}

/// Read `HUBBOT_PROGRESS_HEARTBEAT_INTERVAL_MS`.
pub fn progress_heartbeat_interval_ms_from_env() -> u64 {
    u64_env_or(
        "HUBBOT_PROGRESS_HEARTBEAT_INTERVAL_MS",
        DEFAULT_PROGRESS_HEARTBEAT_INTERVAL_MS,
    )
}

/// Read `HUBBOT_PROGRESS_HEARTBEAT_MAX_COUNT`.
pub fn progress_heartbeat_max_count_from_env() -> u64 {
    u64_env_or(
        "HUBBOT_PROGRESS_HEARTBEAT_MAX_COUNT",
        DEFAULT_PROGRESS_HEARTBEAT_MAX_COUNT,
    )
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

/// Read `HUBBOT_EXTENDED_TOOLS` from a lookup function.
///
/// Defaults to `false` (27-tool Core surface); `"1"`, `"true"`, or `"yes"`
/// (case-insensitive) enables the full 54-tool Extended surface.
pub fn extended_tools_from_lookup(get: impl Fn(&str) -> Option<String>) -> bool {
    get("HUBBOT_EXTENDED_TOOLS")
        .map(|value| {
            matches!(
                value.trim().to_ascii_lowercase().as_str(),
                "1" | "true" | "yes"
            )
        })
        .unwrap_or(false)
}

/// Read `HUBBOT_EXTENDED_TOOLS` from the process env.
pub fn extended_tools_from_env() -> bool {
    extended_tools_from_lookup(|name| std::env::var(name).ok())
}

/// Default bot-report coalescing window before one digestion flush.
pub const DEFAULT_REPORT_COALESCE_MS: u64 = 4_000;

/// Upper bound for any configured bot-report coalescing window.
pub const MAX_REPORT_COALESCE_MS: u64 = 600_000;

/// Default bounded wait before HubBot auto-wakes to re-verify an unanswered
/// outreach (`send_message` / `ask_bot_status`) instead of waiting silently
/// forever (2 minutes).
pub const DEFAULT_OUTREACH_FOLLOWUP_MS: u64 = 120_000;

/// Upper bound for any configured outreach follow-up wait.
pub const MAX_OUTREACH_FOLLOWUP_MS: u64 = 600_000;

/// Lower bound for any non-zero outreach follow-up wait so unit tests can
/// run the wakeup loop in tens of milliseconds.
pub const MIN_OUTREACH_FOLLOWUP_MS: u64 = 50;

/// Clamp a requested outreach follow-up wait into the supported range.
/// `0` is valid and disables the automatic wakeup timers; any non-zero
/// value is clamped into `50..=600_000` ms.
pub fn clamp_outreach_followup_ms(value: u64) -> u64 {
    if value == 0 {
        0
    } else {
        value.clamp(MIN_OUTREACH_FOLLOWUP_MS, MAX_OUTREACH_FOLLOWUP_MS)
    }
}

/// Read the bounded outreach follow-up wait (`HUBBOT_OUTREACH_FOLLOWUP_MS`)
/// from a lookup function. Keeping this pure makes the parsing and clamping
/// rules testable without mutating the process-wide environment.
pub fn outreach_followup_ms_from_lookup(get: impl Fn(&str) -> Option<String>) -> u64 {
    get("HUBBOT_OUTREACH_FOLLOWUP_MS")
        .and_then(|value| value.trim().parse::<u64>().ok())
        .map(clamp_outreach_followup_ms)
        .unwrap_or(DEFAULT_OUTREACH_FOLLOWUP_MS)
}

/// Read the bounded outreach follow-up wait from the process environment.
pub fn outreach_followup_ms_from_env() -> u64 {
    outreach_followup_ms_from_lookup(|name| std::env::var(name).ok())
}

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

/// Upper bound on active entries in the ordered multi-fallback chain.
pub const MAX_FALLBACK_MODELS: usize = 6;

/// One entry of the ordered automatic-failover chain
/// ([`HubBotConfig::fallback_models`]). Field names mirror the Bun broker's
/// JSON payload; every field has a serde default. The manual `Debug`
/// implementation redacts `api_key`.
#[derive(Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct HubBotFallbackEntry {
    #[serde(default)]
    pub provider: String,
    #[serde(default)]
    pub model: String,
    #[serde(default)]
    pub base_url: Option<String>,
    #[serde(default)]
    pub api_key: Option<String>,
}

impl fmt::Debug for HubBotFallbackEntry {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("HubBotFallbackEntry")
            .field("provider", &self.provider)
            .field("model", &self.model)
            .field("base_url", &self.base_url)
            .field(
                "api_key",
                &redacted_secret_field(self.api_key.as_deref().unwrap_or("")),
            )
            .finish()
    }
}

fn option_is_blank(value: &Option<String>) -> bool {
    value.as_deref().unwrap_or_default().trim().is_empty()
}

/// URIs-normalized endpoint key used for `(provider, base_url)` credential
/// scoping: trim whitespace, strip trailing `/`, lowercase scheme + host.
fn normalize_endpoint_base_url(raw: &str) -> String {
    let trimmed = raw.trim().trim_end_matches('/');
    if trimmed.is_empty() {
        return String::new();
    }
    if let Some(index) = trimmed.find("://") {
        let scheme = trimmed[..index].to_ascii_lowercase();
        let rest = &trimmed[index + 3..];
        let (authority, path) = match rest.find('/') {
            Some(slash) => (&rest[..slash], &rest[slash..]),
            None => (rest, ""),
        };
        return format!(
            "{}://{}{}",
            scheme,
            authority.to_ascii_lowercase(),
            path.trim_end_matches('/')
        );
    }
    trimmed.to_ascii_lowercase()
}

/// Whether a credential saved for `(src_provider, src_base_url)` may be reused
/// for `(dst_provider, dst_base_url)`. Canonical provider ids must match; for
/// `openai-compat` both base URLs must additionally be non-empty and equal
/// after normalization, so a saved key never crosses custom endpoints.
pub fn credentials_match_target(
    src_provider: &str,
    src_base_url: &str,
    dst_provider: &str,
    dst_base_url: &str,
) -> bool {
    let src = canonical_provider_id(src_provider);
    let dst = canonical_provider_id(dst_provider);
    if src != dst {
        return false;
    }
    if src != "openai-compat" {
        return true;
    }
    let src_url = normalize_endpoint_base_url(src_base_url);
    let dst_url = normalize_endpoint_base_url(dst_base_url);
    !src_url.is_empty() && src_url == dst_url
}

/// Fill blank `api_key`s on `entries` from `donors`, only across the same
/// canonical provider and compatible endpoint (an exact model match is
/// preferred), so a key never leaks to a different provider or custom URL.
fn inherit_fallback_entry_keys(
    entries: &mut [HubBotFallbackEntry],
    donors: &[HubBotFallbackEntry],
) {
    for entry in entries
        .iter_mut()
        .filter(|entry| option_is_blank(&entry.api_key))
    {
        let provider = canonical_provider_id(&entry.provider);
        let entry_base_url = entry.base_url.clone().unwrap_or_default();
        let same_provider = |donor: &&HubBotFallbackEntry| {
            !option_is_blank(&donor.api_key)
                && credentials_match_target(
                    &donor.provider,
                    donor.base_url.as_deref().unwrap_or_default(),
                    &provider,
                    &entry_base_url,
                )
        };
        let donor = donors
            .iter()
            .filter(same_provider)
            .find(|donor| donor.model.trim() == entry.model.trim())
            .or_else(|| donors.iter().find(same_provider));
        if let Some(donor) = donor {
            entry.api_key = donor.api_key.clone();
        }
    }
}

/// HubBot's persisted model configuration.
///
/// The field names intentionally mirror the Bun broker's JSON payload. An
/// additive compatibility field (`watchdog_enabled`) is retained so older
/// Rust/Bun handoff documents deserialize without loss; every field has a
/// serde default so missing and future payloads remain forward/backward
/// compatible.
///
/// The manual `Debug` implementation redacts every credential field
/// (`api_key`, OAuth tokens, `decision_api_key`) so a config logged through
/// `{:?}`/tracing never leaks secrets.
#[derive(Clone, PartialEq, Serialize, Deserialize)]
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
    /// `"operator"`: HubBot finishes reversible work inside the hub without a
    /// card (see `autonomy`). Anything else asks about every act.
    #[serde(default)]
    pub action_autonomy: String,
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
    /// Normalized reasoning effort knob for the main brain: `"auto" | "off" |
    /// "minimal" | "low" | "medium" | "high" | "xhigh" | "max"`. Empty,
    /// missing, or unknown values normalize to `"auto"` (provider default
    /// behavior: no explicit reasoning field reaches the wire).
    #[serde(default)]
    pub reasoning_effort: Option<String>,
    /// Decision-model pre-turn fact-lookup classifier mode: `"off"` |
    /// `"shadow"` (observe only, never inject) | `"on"` (inject the
    /// verified fact snapshot). Empty falls back to the legacy
    /// `decision_enabled` boolean, then to `"off"`.
    #[serde(default)]
    pub decision_mode: String,
    /// Legacy boolean spelling of `decision_mode`: `Some(true)` resolves an
    /// empty `decision_mode` to `"on"`. Older settings sheets and broker
    /// payloads still send this shape.
    #[serde(default)]
    pub decision_enabled: Option<bool>,
    /// Decision-model provider id (any OpenAI-compatible id; the Bun catalog
    /// includes `google-flash-lite`, `google-decision`, `openai-nano`, and
    /// local `ollama`-style gateways). Empty or `"none"` disables the
    /// classifier.
    #[serde(default)]
    pub decision_provider: String,
    /// Decision-model id (e.g. `gemini-2.5-flash-lite`).
    #[serde(default)]
    pub decision_model: String,
    /// OpenAI-compatible decision endpoint base URL.
    #[serde(default)]
    pub decision_base_url: String,
    /// Decision-model API key. Redacted by the `Debug` implementation and
    /// preserved by the credential merges exactly like `api_key`.
    #[serde(default)]
    pub decision_api_key: String,
    /// Confidence gate (`0.0..=1.0`) for injecting the fact snapshot;
    /// defaults to 0.65 when unset.
    #[serde(default)]
    pub decision_confidence_threshold: Option<f64>,
    /// Optional automatic-failover provider id. `"none"`/empty (or a missing
    /// field, via the serde default) disables the tier. Any
    /// OpenAI-compatible id is accepted, mirroring the Bun broker's
    /// permissive fallback provider slug.
    #[serde(default)]
    pub fallback_provider: Option<String>,
    /// Optional failover model id (e.g. `jev-1.13-free`).
    #[serde(default)]
    pub fallback_model: Option<String>,
    /// Optional failover endpoint base URL (SSRF-validated by the broker
    /// before it is ever persisted or forwarded).
    #[serde(default)]
    pub fallback_base_url: Option<String>,
    /// Failover API key. Redacted by the `Debug` implementation and preserved
    /// by the credential merges only when the fallback provider matches,
    /// exactly like `decision_api_key`.
    #[serde(default)]
    pub fallback_api_key: Option<String>,
    /// Ordered automatic-failover chain tried after the primary, in order.
    /// When non-empty it is authoritative over the legacy flat `fallback_*`
    /// fields; see [`HubBotConfig::effective_fallback_chain`].
    #[serde(default)]
    pub fallback_models: Vec<HubBotFallbackEntry>,
    /// Optional Frontier-slot provider id for escalated foreground turns.
    /// `"none"`/empty (or a missing field) disables the slot so every turn
    /// stays on the Fast (primary) model; see
    /// [`HubBotConfig::effective_frontier_config`].
    #[serde(default)]
    pub frontier_provider: Option<String>,
    /// Optional Frontier-slot model id.
    #[serde(default)]
    pub frontier_model: Option<String>,
    /// Optional Frontier-slot endpoint base URL.
    #[serde(default)]
    pub frontier_base_url: Option<String>,
    /// Frontier-slot API key. Redacted by the `Debug` implementation and
    /// preserved by the credential merges only when the frontier provider
    /// matches, exactly like `fallback_api_key`.
    #[serde(default)]
    pub frontier_api_key: Option<String>,
    /// Frontier-slot reasoning effort; blank resolves to `"high"`.
    #[serde(default)]
    pub frontier_reasoning_effort: Option<String>,
}

fn redacted_secret_field(value: &str) -> &str {
    if value.trim().is_empty() {
        ""
    } else {
        "\u{2039}redacted\u{203a}"
    }
}

impl fmt::Debug for HubBotConfig {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("HubBotConfig")
            .field("provider", &self.provider)
            .field("auth_type", &self.auth_type)
            .field("model", &self.model)
            .field("base_url", &self.base_url)
            .field("api_key", &redacted_secret_field(&self.api_key))
            .field("oauth_token", &redacted_secret_field(&self.oauth_token))
            .field(
                "oauth_refresh_token",
                &redacted_secret_field(&self.oauth_refresh_token),
            )
            .field("oauth_refresh_url", &self.oauth_refresh_url)
            .field("confirm_before_action", &self.confirm_before_action)
            .field("action_autonomy", &self.action_autonomy)
            .field("auto_welcome", &self.auto_welcome)
            .field("proactive_watchdog", &self.proactive_watchdog)
            .field("watchdog_enabled", &self.watchdog_enabled)
            .field("stall_threshold_minutes", &self.stall_threshold_minutes)
            .field("system_prompt_extra", &self.system_prompt_extra)
            .field("context_window_tokens", &self.context_window_tokens)
            .field("compact_reserve_tokens", &self.compact_reserve_tokens)
            .field(
                "compact_keep_recent_tokens",
                &self.compact_keep_recent_tokens,
            )
            .field("compact_llm_summary", &self.compact_llm_summary)
            .field("max_auto_handoff_depth", &self.max_auto_handoff_depth)
            .field(
                "handoff_compact_saturation_count",
                &self.handoff_compact_saturation_count,
            )
            .field("voice_call_timeout_ms", &self.voice_call_timeout_ms)
            .field("reasoning_effort", &self.reasoning_effort)
            .field("decision_mode", &self.decision_mode)
            .field("decision_enabled", &self.decision_enabled)
            .field("decision_provider", &self.decision_provider)
            .field("decision_model", &self.decision_model)
            .field("decision_base_url", &self.decision_base_url)
            .field(
                "decision_api_key",
                &redacted_secret_field(&self.decision_api_key),
            )
            .field(
                "decision_confidence_threshold",
                &self.decision_confidence_threshold,
            )
            .field("fallback_provider", &self.fallback_provider)
            .field("fallback_model", &self.fallback_model)
            .field("fallback_base_url", &self.fallback_base_url)
            .field(
                "fallback_api_key",
                &redacted_secret_field(self.fallback_api_key.as_deref().unwrap_or("")),
            )
            .field("fallback_models", &self.fallback_models)
            .field("frontier_provider", &self.frontier_provider)
            .field("frontier_model", &self.frontier_model)
            .field("frontier_base_url", &self.frontier_base_url)
            .field(
                "frontier_api_key",
                &redacted_secret_field(self.frontier_api_key.as_deref().unwrap_or("")),
            )
            .field("frontier_reasoning_effort", &self.frontier_reasoning_effort)
            .finish()
    }
}

impl Default for HubBotConfig {
    fn default() -> Self {
        serde_json::from_value(serde_json::json!({})).expect("default HubBotConfig")
    }
}

impl HubBotConfig {
    /// Canonical provider id, applying the alias table used by the Bun
    /// implementation for legacy config files.
    pub fn canonical_provider(&self) -> String {
        canonical_provider_id(&self.provider)
    }

    /// Normalized reasoning effort for the main brain (unknown spellings fall
    /// back to [`ReasoningEffort::Auto`], which sends no reasoning field).
    pub fn effective_reasoning_effort(&self) -> ReasoningEffort {
        ReasoningEffort::parse(self.reasoning_effort.as_deref())
    }

    /// Whether HubBot finishes reversible work inside the hub without a card.
    /// Off unless the owner chose it, and moot where nothing asks at all.
    pub fn works_alone(&self) -> bool {
        self.confirm_before_action && self.action_autonomy.trim() == crate::autonomy::OPERATOR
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

    /// Normalized decision-model classifier mode: `"off"` | `"shadow"` |
    /// `"on"`. An empty `decision_mode` falls back to the legacy
    /// `decision_enabled == Some(true)` spelling; unknown values fail open
    /// to `"off"`.
    pub fn decision_mode_normalized(&self) -> &'static str {
        match self.decision_mode.trim().to_ascii_lowercase().as_str() {
            "on" => "on",
            "shadow" => "shadow",
            "" if self.decision_enabled == Some(true) => "on",
            _ => "off",
        }
    }

    /// Effective decision-model confidence gate clamped into `0.0..=1.0`,
    /// defaulting to 0.65 when unset.
    pub fn decision_confidence_threshold_or_default(&self) -> f64 {
        self.decision_confidence_threshold
            .unwrap_or(DEFAULT_DECISION_CONFIDENCE_THRESHOLD)
            .clamp(0.0, 1.0)
    }

    /// Whether the fail-open pre-turn decision classifier may run at all:
    /// mode enabled, provider and model configured (after the OpenCode
    /// free-tier fallback for a blank decision section), and either an API
    /// key, a keyless OpenCode free-tier model, or a local (loopback /
    /// ollama-style) decision endpoint. Remote providers without a key stay
    /// off so the key is never required to be present in redacted broker
    /// overlays.
    pub fn decision_runtime_ready(&self) -> bool {
        if self.decision_mode_normalized() == "off" {
            return false;
        }
        let provider = self.effective_decision_provider();
        if provider.is_empty() || provider == "none" {
            return false;
        }
        let model = self.effective_decision_model();
        if model.is_empty() {
            return false;
        }
        let base_url = self.effective_decision_base_url().to_ascii_lowercase();
        let local_endpoint = provider.contains("ollama")
            || provider.starts_with("local")
            || base_url.contains("127.0.0.1")
            || base_url.contains("localhost")
            || base_url.contains("::1");
        // OpenCode free-tier models (the default `jev-1.13-free` decision
        // classifier) run keylessly, so they are runtime-ready without a key.
        let opencode_keyless = is_opencode_provider(&provider) && is_opencode_free_model(&model);
        !self.effective_decision_api_key().trim().is_empty() || opencode_keyless || local_endpoint
    }

    /// Whether the OpenCode free-tier decision fallback applies: the decision
    /// mode is enabled (`on`/`shadow`, including the legacy
    /// `decision_enabled = true` spelling) and the decision provider AND
    /// model are both blank, a decision section that was never configured.
    /// Explicit `decision_mode = "off"` and partially configured sections
    /// never fall back.
    fn decision_opencode_fallback_active(&self) -> bool {
        self.decision_mode_normalized() != "off"
            && self.decision_provider.trim().is_empty()
            && self.decision_model.trim().is_empty()
    }

    /// Effective decision-model provider id after the OpenCode free-tier
    /// fallback: an enabled mode with a fully blank decision section
    /// resolves to `opencode`; an explicit provider (including the disabling
    /// `"none"`) passes through trimmed and lowercased.
    pub fn effective_decision_provider(&self) -> String {
        let provider = self.decision_provider.trim().to_ascii_lowercase();
        if provider.is_empty() && self.decision_opencode_fallback_active() {
            return "opencode".to_owned();
        }
        provider
    }

    /// Effective decision model after the OpenCode free-tier default: an
    /// OpenCode decision provider (explicit or resolved via fallback) with a
    /// blank model and an enabled mode resolves to `jev-1.13-free`.
    pub fn effective_decision_model(&self) -> String {
        let model = self.decision_model.trim();
        if model.is_empty()
            && self.decision_mode_normalized() != "off"
            && is_opencode_provider(&self.effective_decision_provider())
        {
            return OPENCODE_DEFAULT_DECISION_MODEL.to_owned();
        }
        model.to_owned()
    }

    /// Effective decision endpoint base URL after the OpenCode default: an
    /// OpenCode decision provider with a blank base URL resolves to the
    /// remote Zen gateway; a custom base URL is always preserved.
    pub fn effective_decision_base_url(&self) -> String {
        let base_url = self
            .decision_base_url
            .trim()
            .trim_end_matches('/')
            .to_owned();
        if base_url.is_empty()
            && self.decision_mode_normalized() != "off"
            && is_opencode_provider(&self.effective_decision_provider())
        {
            return OPENCODE_DEFAULT_BASE_URL.to_owned();
        }
        base_url
    }

    /// Effective decision API key: `decision_api_key` when set; otherwise the
    /// main `api_key` when it is an OpenCode key (both the decision provider
    /// (explicit or fallback) and the main provider are OpenCode). The
    /// OpenCode free tier runs without any key, so blank stays blank.
    pub fn effective_decision_api_key(&self) -> String {
        if !self.decision_api_key.trim().is_empty() {
            return self.decision_api_key.clone();
        }
        if is_opencode_provider(&self.effective_decision_provider())
            && self.canonical_provider() == "opencode"
            && !self.api_key.trim().is_empty()
        {
            return self.api_key.clone();
        }
        String::new()
    }

    /// Copy non-empty decision-model fields from `source` onto blank fields
    /// of `self`. Shared by [`HubBotConfig::merge_authenticated`] and
    /// [`HubBotConfig::overlay_cached_credentials`] so decision settings and
    /// the decision API key survive broker redaction. Blank-only backfill
    /// never resurrects cleared values, and the decision API key additionally
    /// never crosses decision providers.
    fn backfill_decision_fields(&mut self, source: &HubBotConfig) {
        fn backfill_str(target: &mut String, source: &str) {
            if target.trim().is_empty() && !source.trim().is_empty() {
                *target = source.to_owned();
            }
        }
        backfill_str(&mut self.decision_mode, &source.decision_mode);
        backfill_str(&mut self.decision_provider, &source.decision_provider);
        backfill_str(&mut self.decision_model, &source.decision_model);
        backfill_str(&mut self.decision_base_url, &source.decision_base_url);
        if self.decision_enabled.is_none() {
            self.decision_enabled = source.decision_enabled;
        }
        if self.decision_confidence_threshold.is_none() {
            self.decision_confidence_threshold = source.decision_confidence_threshold;
        }
        let same_decision_provider = self
            .decision_provider
            .trim()
            .eq_ignore_ascii_case(source.decision_provider.trim());
        if same_decision_provider
            && self.decision_api_key.trim().is_empty()
            && !source.decision_api_key.trim().is_empty()
        {
            self.decision_api_key = source.decision_api_key.clone();
        }
    }

    /// Normalized fallback provider id: trimmed and lowercased, with the
    /// disabling `"none"`/empty/missing spellings mapped to `"none"`.
    pub fn effective_fallback_provider(&self) -> String {
        let provider = self
            .fallback_provider
            .as_deref()
            .unwrap_or_default()
            .trim()
            .to_ascii_lowercase();
        if provider.is_empty() {
            "none".to_owned()
        } else {
            provider
        }
    }

    /// The legacy flat fallback tier as a raw entry (provider normalized,
    /// other fields untouched), or `None` when the tier is disabled.
    fn legacy_fallback_entry(&self) -> Option<HubBotFallbackEntry> {
        let provider = self.effective_fallback_provider();
        (provider != "none").then(|| HubBotFallbackEntry {
            provider,
            model: self.fallback_model.clone().unwrap_or_default(),
            base_url: self.fallback_base_url.clone(),
            api_key: self.fallback_api_key.clone(),
        })
    }

    /// Every fallback entry that may donate a same-provider API key.
    fn fallback_key_donors(&self) -> Vec<HubBotFallbackEntry> {
        let mut donors = self.fallback_models.clone();
        donors.extend(self.legacy_fallback_entry());
        donors
    }

    /// Normalized, ordered automatic-failover chain. A non-empty
    /// `fallback_models` list is authoritative: its active entries (non-blank,
    /// non-`"none"` provider and non-blank model) are returned trimmed, with
    /// lowercased providers and blank optional fields mapped to `None`, capped
    /// at [`MAX_FALLBACK_MODELS`]. Otherwise the legacy flat `fallback_*`
    /// fields synthesize a one-entry chain for backward compatibility.
    pub fn effective_fallback_chain(&self) -> Vec<HubBotFallbackEntry> {
        fn normalized(entry: &HubBotFallbackEntry) -> Option<HubBotFallbackEntry> {
            let provider = entry.provider.trim().to_ascii_lowercase();
            let model = entry.model.trim();
            if provider.is_empty() || provider == "none" || model.is_empty() {
                return None;
            }
            let trimmed = |value: &Option<String>| {
                value
                    .as_deref()
                    .map(str::trim)
                    .filter(|value| !value.is_empty())
                    .map(str::to_owned)
            };
            Some(HubBotFallbackEntry {
                provider,
                model: model.to_owned(),
                base_url: trimmed(&entry.base_url),
                api_key: trimmed(&entry.api_key),
            })
        }
        if !self.fallback_models.is_empty() {
            return self
                .fallback_models
                .iter()
                .filter_map(normalized)
                .take(MAX_FALLBACK_MODELS)
                .collect();
        }
        self.legacy_fallback_entry()
            .as_ref()
            .and_then(normalized)
            .into_iter()
            .collect()
    }

    /// Copy non-empty fallback-tier fields from `source` onto blank fields
    /// of `self`. Shared by [`HubBotConfig::merge_authenticated`] and
    /// [`HubBotConfig::overlay_cached_credentials`] so the failover tier and
    /// its API key survive broker redaction. Blank-only backfill never
    /// resurrects cleared values, and the fallback API key additionally
    /// never crosses fallback providers.
    fn backfill_fallback_fields(&mut self, source: &HubBotConfig) {
        fn backfill_str(target: &mut Option<String>, source: Option<&str>) {
            let source = source.unwrap_or_default().trim();
            let target_blank = target.as_deref().unwrap_or_default().trim().is_empty();
            if target_blank && !source.is_empty() {
                *target = Some(source.to_owned());
            }
        }
        backfill_str(
            &mut self.fallback_provider,
            source.fallback_provider.as_deref(),
        );
        backfill_str(&mut self.fallback_model, source.fallback_model.as_deref());
        backfill_str(
            &mut self.fallback_base_url,
            source.fallback_base_url.as_deref(),
        );
        let same_fallback_provider = credentials_match_target(
            &self.effective_fallback_provider(),
            self.fallback_base_url.as_deref().unwrap_or_default(),
            &source.effective_fallback_provider(),
            source.fallback_base_url.as_deref().unwrap_or_default(),
        );
        if same_fallback_provider
            && self
                .fallback_api_key
                .as_deref()
                .unwrap_or_default()
                .trim()
                .is_empty()
            && !source
                .fallback_api_key
                .as_deref()
                .unwrap_or_default()
                .trim()
                .is_empty()
        {
            self.fallback_api_key = source.fallback_api_key.clone();
        }
        // The ordered chain itself is never adopted from `source` (the stored
        // side stays authoritative, so a cleared chain is never resurrected);
        // only blank entry keys inherit, and only from a same-provider entry.
        inherit_fallback_entry_keys(&mut self.fallback_models, &source.fallback_key_donors());
    }

    /// Reconcile a conflicting fallback-tier intent onto `self`. The stored
    /// broker configuration is the authority on which fallback tier is
    /// active: when its declared tier differs from the tier the traveling
    /// key was declared for (provider switched or disabled), the key was
    /// scoped to a tier that is no longer active and must be voided. This
    /// is the Rust mirror of the broker's save-time rule that a fallback
    /// provider switch never forwards the previous tier's key. The stored
    /// tier's own (consistent) key, when present, replaces it.
    ///
    /// The stored `fallback_models` chain is likewise authoritative: it
    /// replaces the traveling chain, and its blank (redacted) keys inherit
    /// only from a same-provider traveling entry.
    fn reconcile_fallback_tier(&mut self, stored: &HubBotConfig) {
        let traveling_donors = self.fallback_key_donors();
        self.fallback_models = stored.fallback_models.clone();
        inherit_fallback_entry_keys(&mut self.fallback_models, &traveling_donors);
        let stored_tier = stored.effective_fallback_provider();
        if stored_tier.eq_ignore_ascii_case(&self.effective_fallback_provider()) {
            return;
        }
        self.fallback_provider = stored.fallback_provider.clone();
        self.fallback_model = stored.fallback_model.clone();
        self.fallback_base_url = stored.fallback_base_url.clone();
        self.fallback_api_key = stored
            .fallback_api_key
            .clone()
            .filter(|key| !key.trim().is_empty());
    }

    /// Trimmed Frontier-slot provider id, or `None` when the slot is disabled
    /// (missing, blank, or `"none"`).
    pub fn effective_frontier_provider(&self) -> Option<&str> {
        self.frontier_provider
            .as_deref()
            .map(str::trim)
            .filter(|provider| !provider.is_empty() && !provider.eq_ignore_ascii_case("none"))
    }

    /// The credential the LLM client builds the primary slot with: the OAuth
    /// token for OAuth/subscription auth, else the API key, each falling back
    /// to the other when blank.
    fn primary_credential(&self) -> String {
        let oauth = self.auth_type.eq_ignore_ascii_case("oauth")
            || self.auth_type.eq_ignore_ascii_case("subscription");
        let (first, second) = if oauth {
            (&self.oauth_token, &self.api_key)
        } else {
            (&self.api_key, &self.oauth_token)
        };
        if first.trim().is_empty() {
            second.clone()
        } else {
            first.clone()
        }
    }

    /// The Frontier-slot configuration for escalated foreground turns, or
    /// `None` when the slot is disabled or has no model.
    ///
    /// The returned config is a clone of `self` with the primary
    /// provider/model/base URL/reasoning effort swapped to the frontier slot
    /// (effort defaults to `"high"`). Its API key is the explicit
    /// `frontier_api_key`, else the primary credential only when the
    /// frontier provider matches the primary provider, else blank (keyless
    /// providers such as the OpenCode free tier), so a key never crosses
    /// providers. The failover chain is preserved and the Fast primary model
    /// is appended as a last-resort entry (when distinct and within
    /// [`MAX_FALLBACK_MODELS`]) so a frontier outage still degrades to the
    /// working Fast model.
    pub fn effective_frontier_config(&self) -> Option<HubBotConfig> {
        let provider = self.effective_frontier_provider()?.to_ascii_lowercase();
        let model = self
            .frontier_model
            .as_deref()
            .map(str::trim)
            .filter(|model| !model.is_empty())?
            .to_owned();
        let non_blank = |value: &Option<String>| {
            value
                .as_deref()
                .map(str::trim)
                .filter(|value| !value.is_empty())
                .map(str::to_owned)
        };
        let fast_provider = self.canonical_provider();
        let same_provider = canonical_provider_id(&provider) == fast_provider;
        let explicit_key = non_blank(&self.frontier_api_key);
        let frontier_base_url = match non_blank(&self.frontier_base_url) {
            Some(url) => url,
            None if same_provider => self.base_url.clone(),
            None => String::new(),
        };
        // The primary credential may only flow into the frontier slot when the
        // frontier target is the same provider AND, for `openai-compat`, the
        // same endpoint.
        let credentials_inherit = credentials_match_target(
            &self.provider,
            &self.base_url,
            &provider,
            &frontier_base_url,
        );

        let fast_credential = self.primary_credential();
        let fast_entry = HubBotFallbackEntry {
            provider: self.provider.trim().to_ascii_lowercase(),
            model: self.model.trim().to_owned(),
            base_url: Some(self.base_url.trim().to_owned()).filter(|url| !url.is_empty()),
            api_key: Some(fast_credential).filter(|key| !key.trim().is_empty()),
        };
        let mut chain = self.effective_fallback_chain();
        // Blank entry keys that the Fast slot used to supply (same provider
        // as the Fast primary) keep inheriting it once the frontier model
        // becomes the primary.
        inherit_fallback_entry_keys(&mut chain, std::slice::from_ref(&fast_entry));
        let fast_is_distinct = fast_provider != "none"
            && !fast_entry.model.is_empty()
            && !(same_provider && fast_entry.model == model)
            && !chain.iter().any(|entry| {
                canonical_provider_id(&entry.provider) == fast_provider
                    && entry.model == fast_entry.model
            });
        if fast_is_distinct && chain.len() < MAX_FALLBACK_MODELS {
            chain.push(fast_entry);
        }

        let mut frontier = self.clone();
        frontier.base_url = frontier_base_url;
        frontier.provider = provider;
        frontier.model = model;
        frontier.reasoning_effort =
            Some(non_blank(&self.frontier_reasoning_effort).unwrap_or_else(|| "high".to_owned()));
        if explicit_key.is_some() || !credentials_inherit {
            frontier.auth_type = "api_key".to_owned();
            frontier.api_key = explicit_key.unwrap_or_default();
            frontier.oauth_token = String::new();
            frontier.oauth_refresh_token = String::new();
            frontier.oauth_refresh_url = String::new();
        }
        // The normalized chain (legacy flat tier folded in) becomes the
        // authoritative ordered list for the frontier slot.
        frontier.fallback_models = chain;
        frontier.fallback_provider = None;
        frontier.fallback_model = None;
        frontier.fallback_base_url = None;
        frontier.fallback_api_key = None;
        Some(frontier)
    }

    /// Copy non-empty frontier-slot fields from `source` onto blank fields of
    /// `self`, mirroring [`HubBotConfig::backfill_fallback_fields`]: blank-only
    /// backfill never resurrects cleared values, and the frontier API key
    /// never crosses frontier providers.
    fn backfill_frontier_fields(&mut self, source: &HubBotConfig) {
        fn backfill_str(target: &mut Option<String>, source: Option<&str>) {
            let source = source.unwrap_or_default().trim();
            if option_is_blank(target) && !source.is_empty() {
                *target = Some(source.to_owned());
            }
        }
        backfill_str(
            &mut self.frontier_provider,
            source.frontier_provider.as_deref(),
        );
        backfill_str(&mut self.frontier_model, source.frontier_model.as_deref());
        backfill_str(
            &mut self.frontier_base_url,
            source.frontier_base_url.as_deref(),
        );
        backfill_str(
            &mut self.frontier_reasoning_effort,
            source.frontier_reasoning_effort.as_deref(),
        );
        if let (Some(target), Some(origin)) = (
            self.effective_frontier_provider(),
            source.effective_frontier_provider(),
        ) && credentials_match_target(
            target,
            self.frontier_base_url.as_deref().unwrap_or_default(),
            origin,
            source.frontier_base_url.as_deref().unwrap_or_default(),
        ) && option_is_blank(&self.frontier_api_key)
            && !option_is_blank(&source.frontier_api_key)
        {
            self.frontier_api_key = source.frontier_api_key.clone();
        }
    }

    /// Reconcile a conflicting frontier-slot intent onto `self`, mirroring
    /// [`HubBotConfig::reconcile_fallback_tier`]: the stored broker
    /// configuration is the authority on which frontier slot is active, so a
    /// traveling key declared for a different (or disabled) frontier
    /// provider is voided and the stored slot replaces it.
    fn reconcile_frontier_tier(&mut self, stored: &HubBotConfig) {
        let stored_slot = stored
            .effective_frontier_provider()
            .map(canonical_provider_id);
        let traveling_slot = self
            .effective_frontier_provider()
            .map(canonical_provider_id);
        if stored_slot == traveling_slot {
            return;
        }
        self.frontier_provider = stored.frontier_provider.clone();
        self.frontier_model = stored.frontier_model.clone();
        self.frontier_base_url = stored.frontier_base_url.clone();
        self.frontier_reasoning_effort = stored.frontier_reasoning_effort.clone();
        self.frontier_api_key = stored
            .frontier_api_key
            .clone()
            .filter(|key| !key.trim().is_empty());
    }

    /// Merge an authenticated turn configuration onto this (potentially
    /// broker-redacted) configuration with strict clear and provider-match
    /// semantics so stale credentials are never resurrected or mixed across
    /// providers.
    pub fn merge_authenticated(&self, auth: &HubBotConfig) -> HubBotConfig {
        let auth_provider = auth.canonical_provider();
        if auth_provider == "none" {
            // The broker context still owns its decision-model settings; only
            // blank decision fields fall back to the authenticated payload so
            // the fail-open classifier keeps its configuration.
            let mut merged = self.clone();
            merged.backfill_decision_fields(auth);
            merged.backfill_fallback_fields(auth);
            merged.backfill_frontier_fields(auth);
            return merged;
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
        // Decision-model fields (including the API key when the provider
        // matches) survive the broker overlay instead of being dropped with
        // the redacted main credentials. The optional failover tier follows
        // the same blank-only, same-provider rules, and a conflicting stored
        // tier intent voids the traveling key. The frontier slot obeys the
        // same rules.
        merged.backfill_decision_fields(self);
        merged.backfill_fallback_fields(self);
        merged.reconcile_fallback_tier(self);
        merged.backfill_frontier_fields(self);
        merged.reconcile_frontier_tier(self);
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
        // Cached main credentials are reused only when provider AND endpoint
        // match, so changing an `openai-compat` base_url never resurrects the
        // old endpoint's key or OAuth token.
        let credentials_match = credentials_match_target(
            &self.provider,
            &self.base_url,
            &cached.provider,
            &cached.base_url,
        );

        let mut merged = self.clone();
        if credentials_match
            && merged.api_key.trim().is_empty()
            && !cached.api_key.trim().is_empty()
        {
            merged.api_key = cached.api_key.clone();
        }
        if credentials_match
            && merged.oauth_token.trim().is_empty()
            && !cached.oauth_token.trim().is_empty()
        {
            merged.oauth_token = cached.oauth_token.clone();
        }
        if credentials_match
            && merged.oauth_refresh_token.trim().is_empty()
            && !cached.oauth_refresh_token.trim().is_empty()
        {
            merged.oauth_refresh_token = cached.oauth_refresh_token.clone();
        }
        // Decision-model credentials (same blank-only, same-provider rules)
        // survive the fresh broker fetch exactly like the main credentials.
        // The fallback tier and the frontier slot follow the same rules.
        merged.backfill_decision_fields(cached);
        merged.backfill_fallback_fields(cached);
        merged.backfill_frontier_fields(cached);
        merged
    }
}

/// Canonical provider-id normalization shared by config and LLM construction.
pub fn canonical_provider_id(id: &str) -> String {
    let lower = id.trim().to_ascii_lowercase();
    let aliased = match lower.as_str() {
        "openai-compat" | "custom-openai" => "openai-compat",
        "ollama-compat" | "custom" | "litellm" | "vllm" => "ollama",
        "custom-anthropic" => "anthropic-compat",
        "z.ai" | "glm" | "glm-coding" => "zai",
        "grok" => "xai",
        "kimi" => "kimi-coding",
        "qwen" | "dashscope" => "qwen-cloud",
        "ocx" | "opencodex" => "ocx-proxy",
        "opencode" | "opencode-zen" | "opencode.ai" => "opencode",
        _ => lower.as_str(),
    };
    if aliased.is_empty() {
        "none".to_owned()
    } else {
        aliased.to_owned()
    }
}

/// Normalized reasoning effort level shared by the broker config payload and
/// the LLM wire builders. The broker advertises these exact levels in
/// `GET /api/hubbot/config` (`reasoning_capabilities.levels`).
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Hash)]
pub enum ReasoningEffort {
    /// Provider default behavior: no explicit reasoning field is sent.
    #[default]
    Auto,
    /// Reasoning explicitly disabled where the provider supports it.
    Off,
    Minimal,
    Low,
    Medium,
    High,
    /// Extra-high effort (OpenAI-style wires); Anthropic maps it to `max`.
    XHigh,
    /// The strongest reasoning the model family offers.
    Max,
}

impl ReasoningEffort {
    /// Parse one raw config value; unknown, empty, or missing spellings
    /// normalize to [`ReasoningEffort::Auto`] so a corrupted config can never
    /// produce a bogus wire field.
    pub fn parse(raw: Option<&str>) -> Self {
        let normalized = raw
            .map(str::trim)
            .filter(|value| !value.is_empty())
            .map(str::to_ascii_lowercase);
        match normalized.as_deref() {
            Some("auto") => Self::Auto,
            Some("off") => Self::Off,
            Some("minimal") => Self::Minimal,
            Some("low") => Self::Low,
            Some("medium") => Self::Medium,
            Some("high") => Self::High,
            Some("xhigh") => Self::XHigh,
            Some("max") => Self::Max,
            _ => Self::Auto,
        }
    }

    /// The canonical lowercase config word for this level.
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Auto => "auto",
            Self::Off => "off",
            Self::Minimal => "minimal",
            Self::Low => "low",
            Self::Medium => "medium",
            Self::High => "high",
            Self::XHigh => "xhigh",
            Self::Max => "max",
        }
    }

    /// Whether an explicit reasoning field must reach the provider wire.
    pub fn is_active(self) -> bool {
        !matches!(self, Self::Auto | Self::Off)
    }
}

impl fmt::Display for ReasoningEffort {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

/// Runtime environment for the sidecar process.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct HubBotRuntimeEnv {
    pub broker_url: String,
    pub bind_addr: SocketAddr,
    pub hub_token: String,
    pub db_path: PathBuf,
    pub max_concurrent_jobs: usize,
    pub extended_tools: bool,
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

        let extended_tools = extended_tools_from_lookup(&get);

        Ok(Self {
            broker_url: broker_url.trim_end_matches('/').to_owned(),
            bind_addr,
            hub_token,
            db_path,
            max_concurrent_jobs: clamp_concurrent_jobs(requested_jobs) as usize,
            extended_tools,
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
            extended_tools: false,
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
        assert_eq!(DEFAULT_TEXT_SOFT_DETACH_MS, 8_000);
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
    fn outreach_followup_ms_defaults_clamps_and_allows_zero() {
        assert_eq!(
            outreach_followup_ms_from_lookup(|_| None),
            DEFAULT_OUTREACH_FOLLOWUP_MS
        );
        assert_eq!(DEFAULT_OUTREACH_FOLLOWUP_MS, 120_000);
        assert_eq!(
            outreach_followup_ms_from_lookup(|name| {
                (name == "HUBBOT_OUTREACH_FOLLOWUP_MS").then(|| "0".to_owned())
            }),
            0,
            "0 must disable the outreach follow-up timers"
        );
        assert_eq!(
            outreach_followup_ms_from_lookup(|name| {
                (name == "HUBBOT_OUTREACH_FOLLOWUP_MS").then(|| "  80 ".to_owned())
            }),
            80
        );
        assert_eq!(
            outreach_followup_ms_from_lookup(|name| {
                (name == "HUBBOT_OUTREACH_FOLLOWUP_MS").then(|| "1".to_owned())
            }),
            MIN_OUTREACH_FOLLOWUP_MS,
            "non-zero values below the floor clamp up to 50ms"
        );
        assert_eq!(
            outreach_followup_ms_from_lookup(|name| {
                (name == "HUBBOT_OUTREACH_FOLLOWUP_MS").then(|| u64::MAX.to_string())
            }),
            MAX_OUTREACH_FOLLOWUP_MS
        );
        assert_eq!(
            outreach_followup_ms_from_lookup(|name| {
                (name == "HUBBOT_OUTREACH_FOLLOWUP_MS").then(|| "not-a-number".to_owned())
            }),
            DEFAULT_OUTREACH_FOLLOWUP_MS
        );
        assert_eq!(clamp_outreach_followup_ms(0), 0);
        assert_eq!(clamp_outreach_followup_ms(90_000), 90_000);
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
        assert_eq!(config.voice_call_timeout_ms, 30_000);
        // The additive reasoning knob defaults to auto (no wire field).
        assert_eq!(config.reasoning_effort, None);
        assert_eq!(config.effective_reasoning_effort(), ReasoningEffort::Auto);
    }

    #[test]
    fn reasoning_effort_parsing_normalizes_unknown_to_auto() {
        for (raw, expected) in [
            (None, ReasoningEffort::Auto),
            (Some(""), ReasoningEffort::Auto),
            (Some("   "), ReasoningEffort::Auto),
            (Some("turbo"), ReasoningEffort::Auto),
            (Some("HIGH"), ReasoningEffort::High),
            (Some("  Medium "), ReasoningEffort::Medium),
            (Some("xhigh"), ReasoningEffort::XHigh),
            (Some("max"), ReasoningEffort::Max),
            (Some("minimal"), ReasoningEffort::Minimal),
            (Some("off"), ReasoningEffort::Off),
            (Some("auto"), ReasoningEffort::Auto),
        ] {
            let config: HubBotConfig = serde_json::from_value(serde_json::json!({
                "reasoning_effort": raw,
            }))
            .expect("parse");
            assert_eq!(config.effective_reasoning_effort(), expected, "raw={raw:?}");
        }
        assert_eq!(ReasoningEffort::High.as_str(), "high");
        assert!(ReasoningEffort::Max.is_active());
        assert!(!ReasoningEffort::Auto.is_active());
        assert!(!ReasoningEffort::Off.is_active());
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
        assert_eq!(config.decision_mode_normalized(), "shadow");
        assert_eq!(config.decision_provider, "local-ollaya");
        assert_eq!(config.decision_model, "laya:multilingual");
        assert_eq!(config.decision_base_url, "http://127.0.0.1:11435");
        assert_eq!(config.decision_confidence_threshold, Some(0.81));
        assert!(
            config.decision_runtime_ready(),
            "local decision endpoint needs no key"
        );
    }

    #[test]
    fn decision_fields_default_off_and_normalize_modes() {
        let config: HubBotConfig = serde_json::from_str("{}").expect("parse");
        assert_eq!(config.decision_mode, "");
        assert_eq!(config.decision_enabled, None);
        assert_eq!(config.decision_mode_normalized(), "off");
        assert!(!config.decision_runtime_ready());
        assert_eq!(
            config.decision_confidence_threshold_or_default(),
            DEFAULT_DECISION_CONFIDENCE_THRESHOLD
        );

        for (raw, expected) in [("on", "on"), (" shadow ", "shadow"), ("OFF", "off")] {
            let config: HubBotConfig =
                serde_json::from_value(serde_json::json!({"decision_mode": raw})).expect("parse");
            assert_eq!(config.decision_mode_normalized(), expected, "raw={raw}");
        }
        // Unknown mode spellings fail open to "off".
        let config: HubBotConfig =
            serde_json::from_value(serde_json::json!({"decision_mode": "maybe"})).expect("parse");
        assert_eq!(config.decision_mode_normalized(), "off");
    }

    #[test]
    fn decision_enabled_legacy_bool_enables_when_mode_empty() {
        let config: HubBotConfig =
            serde_json::from_value(serde_json::json!({"decision_enabled": true})).expect("parse");
        assert_eq!(config.decision_mode_normalized(), "on");

        let config: HubBotConfig =
            serde_json::from_value(serde_json::json!({"decision_enabled": false})).expect("parse");
        assert_eq!(config.decision_mode_normalized(), "off");

        // An explicit mode always wins over the legacy boolean.
        let config: HubBotConfig = serde_json::from_value(
            serde_json::json!({"decision_mode": "off", "decision_enabled": true}),
        )
        .expect("parse");
        assert_eq!(config.decision_mode_normalized(), "off");
    }

    #[test]
    fn decision_confidence_threshold_clamps_into_unit_range() {
        let config: HubBotConfig =
            serde_json::from_value(serde_json::json!({"decision_confidence_threshold": 7.5}))
                .expect("parse");
        assert_eq!(config.decision_confidence_threshold_or_default(), 1.0);
        let config: HubBotConfig =
            serde_json::from_value(serde_json::json!({"decision_confidence_threshold": -3.0}))
                .expect("parse");
        assert_eq!(config.decision_confidence_threshold_or_default(), 0.0);
        let config: HubBotConfig =
            serde_json::from_value(serde_json::json!({"decision_confidence_threshold": 0.5}))
                .expect("parse");
        assert_eq!(config.decision_confidence_threshold_or_default(), 0.5);
    }

    #[test]
    fn canonical_provider_id_maps_opencode_aliases() {
        for alias in ["opencode", "opencode-zen", "opencode.ai", " OpenCode-Zen "] {
            assert_eq!(canonical_provider_id(alias), "opencode", "alias={alias}");
        }
        // Unrelated aliases keep their existing mappings.
        assert_eq!(canonical_provider_id("ocx"), "ocx-proxy");
        assert_eq!(canonical_provider_id("z.ai"), "zai");
        assert_eq!(canonical_provider_id("opencodex"), "ocx-proxy");
    }

    #[test]
    fn opencode_free_model_detection_covers_free_suffix_and_big_pickle() {
        for model in [
            "jev-1.13-free",
            "deepseek-v4.1-flash-free",
            "big-pickle",
            " Big-Pickle ",
            "some-model-FREE",
        ] {
            assert!(is_opencode_free_model(model), "model={model}");
        }
        for model in ["", "free", "glm-5.3", "gpt-5", "freedom"] {
            assert!(!is_opencode_free_model(model), "model={model}");
        }
    }

    #[test]
    fn blank_decision_section_falls_back_to_opencode_free_classifier() {
        for mode in ["on", "shadow"] {
            let config = HubBotConfig {
                decision_mode: mode.to_owned(),
                ..HubBotConfig::default()
            };
            assert_eq!(
                config.effective_decision_provider(),
                "opencode",
                "mode={mode}"
            );
            assert_eq!(
                config.effective_decision_model(),
                "jev-1.13-free",
                "mode={mode}"
            );
            assert_eq!(
                config.effective_decision_base_url(),
                "https://opencode.ai/zen/v1",
                "mode={mode}"
            );
            assert!(
                config.decision_runtime_ready(),
                "mode={mode}: keyless OpenCode free model is runtime-ready"
            );
        }

        // The legacy `decision_enabled = true` spelling with a blank mode
        // resolves to "on" and fires the same fallback.
        let legacy = HubBotConfig {
            decision_enabled: Some(true),
            ..HubBotConfig::default()
        };
        assert!(legacy.decision_runtime_ready());
        assert_eq!(legacy.effective_decision_model(), "jev-1.13-free");

        // A custom decision base URL is preserved; provider/model still fall
        // back to the OpenCode defaults.
        let custom = HubBotConfig {
            decision_mode: "on".to_owned(),
            decision_base_url: "https://zen-mirror.example/v1".to_owned(),
            ..HubBotConfig::default()
        };
        assert_eq!(custom.effective_decision_provider(), "opencode");
        assert_eq!(custom.effective_decision_model(), "jev-1.13-free");
        assert_eq!(
            custom.effective_decision_base_url(),
            "https://zen-mirror.example/v1"
        );
        assert!(custom.decision_runtime_ready());

        // A configured decision key stays the effective key and ready.
        let keyed = HubBotConfig {
            decision_mode: "on".to_owned(),
            decision_api_key: "opencode-decision-key".to_owned(),
            ..HubBotConfig::default()
        };
        assert_eq!(keyed.effective_decision_api_key(), "opencode-decision-key");
        assert!(keyed.decision_runtime_ready());
    }

    #[test]
    fn explicit_decision_off_and_partial_configs_never_fire_opencode_fallback() {
        // An explicit `off` mode never fires, even alongside the legacy
        // boolean (the explicit mode always wins).
        let off = HubBotConfig {
            decision_mode: "off".to_owned(),
            decision_enabled: Some(true),
            ..HubBotConfig::default()
        };
        assert_eq!(off.decision_mode_normalized(), "off");
        assert_eq!(off.effective_decision_provider(), "");
        assert_eq!(off.effective_decision_model(), "");
        assert_eq!(off.effective_decision_base_url(), "");
        assert!(!off.decision_runtime_ready());

        // A partially configured section (model set, provider blank) never
        // falls back: the blank provider keeps the classifier off.
        let partial = HubBotConfig {
            decision_mode: "on".to_owned(),
            decision_model: "tev1:0.8b".to_owned(),
            ..HubBotConfig::default()
        };
        assert_eq!(partial.effective_decision_provider(), "");
        assert!(!partial.decision_runtime_ready());

        // An explicit `none` provider stays a disable, not a fallback.
        let none = HubBotConfig {
            decision_mode: "on".to_owned(),
            decision_provider: "none".to_owned(),
            ..HubBotConfig::default()
        };
        assert_eq!(none.effective_decision_provider(), "none");
        assert!(!none.decision_runtime_ready());
    }

    #[test]
    fn effective_decision_api_key_reuses_only_opencode_main_key() {
        // Main OpenCode key is reused for the fallback decision classifier.
        let opencode_main = HubBotConfig {
            provider: "opencode".to_owned(),
            api_key: "opencode-main-key".to_owned(),
            decision_mode: "on".to_owned(),
            ..HubBotConfig::default()
        };
        assert_eq!(
            opencode_main.effective_decision_api_key(),
            "opencode-main-key"
        );

        // Main key of a different provider is never forwarded to OpenCode.
        let zai_main = HubBotConfig {
            provider: "zai".to_owned(),
            api_key: "zai-main-key".to_owned(),
            decision_mode: "on".to_owned(),
            ..HubBotConfig::default()
        };
        assert_eq!(zai_main.effective_decision_api_key(), "");
        // The keyless free model is still runtime-ready without any key.
        assert!(zai_main.decision_runtime_ready());

        // An explicit decision key always wins over the main key.
        let both = HubBotConfig {
            provider: "opencode".to_owned(),
            api_key: "opencode-main-key".to_owned(),
            decision_mode: "on".to_owned(),
            decision_api_key: "explicit-decision-key".to_owned(),
            ..HubBotConfig::default()
        };
        assert_eq!(both.effective_decision_api_key(), "explicit-decision-key");
    }

    #[test]
    fn decision_runtime_ready_requires_provider_model_and_key_or_local_endpoint() {
        let remote = HubBotConfig {
            decision_mode: "on".to_owned(),
            decision_provider: "google-flash-lite".to_owned(),
            decision_model: "gemini-2.5-flash-lite".to_owned(),
            decision_base_url: "https://generativelanguage.googleapis.com/v1beta/openai".to_owned(),
            ..HubBotConfig::default()
        };
        assert!(
            !remote.decision_runtime_ready(),
            "remote provider needs a key"
        );

        let with_key = HubBotConfig {
            decision_api_key: "decision-secret".to_owned(),
            ..remote.clone()
        };
        assert!(with_key.decision_runtime_ready());

        let local = HubBotConfig {
            decision_mode: "on".to_owned(),
            decision_provider: "ollama".to_owned(),
            decision_model: "tev1:0.8b".to_owned(),
            decision_base_url: "http://127.0.0.1:11434".to_owned(),
            ..HubBotConfig::default()
        };
        assert!(
            local.decision_runtime_ready(),
            "local endpoint needs no key"
        );

        for broken in [
            HubBotConfig {
                decision_mode: "off".to_owned(),
                ..local.clone()
            },
            HubBotConfig {
                decision_provider: String::new(),
                ..local.clone()
            },
            HubBotConfig {
                decision_provider: "none".to_owned(),
                ..local.clone()
            },
            HubBotConfig {
                decision_model: "  ".to_owned(),
                ..local
            },
        ] {
            assert!(!broken.decision_runtime_ready());
        }
    }

    #[test]
    fn config_debug_never_leaks_credentials() {
        let config = HubBotConfig {
            api_key: "main-secret".to_owned(),
            oauth_token: "oauth-secret".to_owned(),
            oauth_refresh_token: "refresh-secret".to_owned(),
            decision_api_key: "decision-secret".to_owned(),
            decision_mode: "on".to_owned(),
            ..HubBotConfig::default()
        };
        let rendered = format!("{config:?}");
        assert!(rendered.contains("decision_mode: \"on\""));
        for secret in [
            "main-secret",
            "oauth-secret",
            "refresh-secret",
            "decision-secret",
        ] {
            assert!(
                !rendered.contains(secret),
                "Debug leaked {secret}: {rendered}"
            );
        }
        assert!(rendered.contains("decision_api_key: \"\u{2039}redacted\u{203a}\""));
    }

    #[test]
    fn merge_authenticated_preserves_decision_credentials() {
        let broker = HubBotConfig {
            provider: "zai".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "glm-5.3".to_owned(),
            base_url: "https://api.z.ai/api/coding/paas/v4".to_owned(),
            decision_mode: "on".to_owned(),
            decision_provider: "google-flash-lite".to_owned(),
            decision_model: "gemini-2.5-flash-lite".to_owned(),
            decision_base_url: "https://generativelanguage.googleapis.com/v1beta/openai".to_owned(),
            decision_confidence_threshold: Some(0.7),
            // The broker overlay strips the decision key like the main key.
            decision_api_key: String::new(),
            ..HubBotConfig::default()
        };
        let request = HubBotConfig {
            provider: "z.ai".to_owned(),
            auth_type: "api_key".to_owned(),
            api_key: "zai-real-key".to_owned(),
            decision_provider: "google-flash-lite".to_owned(),
            decision_api_key: "decision-real-key".to_owned(),
            ..HubBotConfig::default()
        };

        let merged = broker.merge_authenticated(&request);
        assert_eq!(merged.decision_mode, "on");
        assert_eq!(merged.decision_provider, "google-flash-lite");
        assert_eq!(merged.decision_model, "gemini-2.5-flash-lite");
        assert_eq!(
            merged.decision_base_url,
            "https://generativelanguage.googleapis.com/v1beta/openai"
        );
        assert_eq!(merged.decision_confidence_threshold, Some(0.7));
        assert_eq!(merged.decision_api_key, "decision-real-key");
        assert_eq!(merged.api_key, "zai-real-key");

        // A cleared decision key on the authenticated side is never
        // resurrected from the (redacted) broker overlay.
        let cleared_request = HubBotConfig {
            decision_provider: "google-flash-lite".to_owned(),
            decision_api_key: String::new(),
            ..request.clone()
        };
        let merged = broker.merge_authenticated(&cleared_request);
        assert!(merged.decision_api_key.is_empty());

        // The decision key never crosses decision providers, even when the
        // broker overlay would otherwise backfill it.
        let other_provider = HubBotConfig {
            provider: "z.ai".to_owned(),
            decision_provider: "openai-nano".to_owned(),
            decision_api_key: String::new(),
            ..request
        };
        let merged = broker.merge_authenticated(&other_provider);
        assert!(merged.decision_api_key.is_empty());
    }

    #[test]
    fn overlay_cached_credentials_restores_decision_key_for_same_provider() {
        let cached = HubBotConfig {
            provider: "zai".to_owned(),
            decision_provider: "google-flash-lite".to_owned(),
            decision_api_key: "cached-decision-secret".to_owned(),
            ..HubBotConfig::default()
        };
        let fresh = HubBotConfig {
            provider: "z.ai".to_owned(),
            decision_mode: "on".to_owned(),
            decision_provider: "google-flash-lite".to_owned(),
            decision_model: "gemini-2.5-flash-lite".to_owned(),
            decision_base_url: "https://generativelanguage.googleapis.com/v1beta/openai".to_owned(),
            ..HubBotConfig::default()
        };
        let overlaid = fresh.overlay_cached_credentials(&cached);
        assert_eq!(overlaid.decision_api_key, "cached-decision-secret");
        assert_eq!(overlaid.decision_mode, "on");

        // Cross-provider cached decision keys are never forwarded.
        let switched = HubBotConfig {
            provider: "z.ai".to_owned(),
            decision_provider: "openai-nano".to_owned(),
            ..fresh
        };
        let overlaid = switched.overlay_cached_credentials(&cached);
        assert!(overlaid.decision_api_key.is_empty());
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
        assert!(!env.extended_tools, "extended_tools must default to false");
    }

    #[test]
    fn runtime_env_extended_tools_parses_truthy_values() {
        for truthy in ["1", "true", "TRUE", "yes", " Yes "] {
            let env = HubBotRuntimeEnv::from_lookup(|name| {
                (name == "HUBBOT_EXTENDED_TOOLS").then(|| truthy.to_owned())
            })
            .expect("env");
            assert!(env.extended_tools, "expected true for `{truthy}`");
        }
        for falsy in ["", "0", "false", "no", "off", "maybe"] {
            let env = HubBotRuntimeEnv::from_lookup(|name| {
                (name == "HUBBOT_EXTENDED_TOOLS").then(|| falsy.to_owned())
            })
            .expect("env");
            assert!(!env.extended_tools, "expected false for `{falsy}`");
        }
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
            ..HubBotConfig::default()
        };

        let merged = redacted.merge_authenticated(&auth);
        assert_eq!(merged.canonical_provider(), "zai");
        assert_eq!(merged.api_key, "zai-real-key");
        assert_eq!(merged.oauth_token, "zai-oauth");
        assert_eq!(merged.oauth_refresh_token, "zai-refresh");
        assert_eq!(merged.model, "glm-5.3");
        assert_eq!(merged.base_url, "https://api.z.ai/api/coding/paas/v4");
        assert_eq!(merged.system_prompt_extra, "broker prompt extra");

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
            ..HubBotConfig::default()
        };

        let overlaid = cleared.overlay_cached_credentials(&cached);
        assert_eq!(overlaid.canonical_provider(), "none");
        assert!(overlaid.api_key.is_empty());
        assert!(overlaid.oauth_token.is_empty());
        assert!(overlaid.oauth_refresh_token.is_empty());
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
            ..HubBotConfig::default()
        };

        let switched = HubBotConfig {
            provider: "openai".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "gpt-4o-mini".to_owned(),
            ..HubBotConfig::default()
        };
        let overlaid_switched = switched.overlay_cached_credentials(&cached);
        assert_eq!(overlaid_switched, switched);
        assert!(overlaid_switched.api_key.is_empty());
        assert!(overlaid_switched.oauth_token.is_empty());
        assert!(overlaid_switched.oauth_refresh_token.is_empty());

        // Same provider (including alias normalization) overlays main credentials.
        let same_provider = HubBotConfig {
            provider: "z.ai".to_owned(),
            model: "glm-5.3".to_owned(),
            ..HubBotConfig::default()
        };
        let overlaid_same = same_provider.overlay_cached_credentials(&cached);
        assert_eq!(overlaid_same.api_key, "cached-zai-secret");
        assert_eq!(overlaid_same.oauth_token, "cached-oauth");
        assert_eq!(overlaid_same.oauth_refresh_token, "cached-refresh");
    }

    #[test]
    fn fallback_fields_parse_with_defaults_and_debug_redacts_key() {
        // A missing fallback section defaults to a fully disabled tier.
        let config: HubBotConfig = serde_json::from_str("{}").expect("parse");
        assert_eq!(config.fallback_provider, None);
        assert_eq!(config.fallback_model, None);
        assert_eq!(config.fallback_base_url, None);
        assert_eq!(config.fallback_api_key, None);
        assert_eq!(config.effective_fallback_provider(), "none");

        // The broker payload shape parses into the additive fields.
        let config: HubBotConfig = serde_json::from_value(serde_json::json!({
            "fallback_provider": "OpenCode-Zen",
            "fallback_model": " jev-1.13-free ",
            "fallback_base_url": "https://opencode.ai/zen/v1",
            "fallback_api_key": "sk-fallback-secret"
        }))
        .expect("parse");
        assert_eq!(config.effective_fallback_provider(), "opencode-zen");
        assert_eq!(config.fallback_model.as_deref(), Some(" jev-1.13-free "));
        assert_eq!(
            config.fallback_base_url.as_deref(),
            Some("https://opencode.ai/zen/v1")
        );
        assert_eq!(
            config.fallback_api_key.as_deref(),
            Some("sk-fallback-secret")
        );

        // `{:?}` must never carry the raw failover key.
        let debug = format!("{config:?}");
        assert!(
            !debug.contains("sk-fallback-secret"),
            "debug leaked key: {debug}"
        );
        assert!(
            debug.contains("fallback_api_key"),
            "debug missing field label: {debug}"
        );

        // The disabling spellings all normalize to "none".
        for raw in ["", "none", "  "] {
            let config: HubBotConfig =
                serde_json::from_value(serde_json::json!({"fallback_provider": raw}))
                    .expect("parse");
            assert_eq!(config.effective_fallback_provider(), "none", "raw={raw:?}");
        }
    }

    #[test]
    fn fallback_fields_backfill_blank_only_and_never_cross_providers() {
        let redacted = HubBotConfig {
            provider: "zai".to_owned(),
            model: "glm-5.3".to_owned(),
            fallback_provider: Some("opencode".to_owned()),
            fallback_model: Some("jev-1.13-free".to_owned()),
            fallback_base_url: Some("https://opencode.ai/zen/v1".to_owned()),
            // The broker context redacts the failover key to blank.
            fallback_api_key: Some(String::new()),
            ..HubBotConfig::default()
        };
        let turn_auth = HubBotConfig {
            provider: "zai".to_owned(),
            model: "glm-5.3".to_owned(),
            api_key: "live-zai-key".to_owned(),
            // The broker serializes the full stored config into the turn
            // request, so the live fallback key always travels together with
            // the fallback provider it was declared for.
            fallback_provider: Some("opencode".to_owned()),
            fallback_api_key: Some("live-fallback-key".to_owned()),
            ..HubBotConfig::default()
        };

        let merged = redacted.merge_authenticated(&turn_auth);
        assert_eq!(merged.fallback_provider.as_deref(), Some("opencode"));
        assert_eq!(merged.fallback_model.as_deref(), Some("jev-1.13-free"));
        assert_eq!(
            merged.fallback_base_url.as_deref(),
            Some("https://opencode.ai/zen/v1")
        );
        assert_eq!(
            merged.fallback_api_key.as_deref(),
            Some("live-fallback-key")
        );

        // A different fallback provider never inherits the old key: the
        // stored tier intent ("openai") wins over the traveling tier, and
        // the key scoped to the previous tier ("opencode") is voided.
        let switched_fallback = HubBotConfig {
            fallback_provider: Some("openai".to_owned()),
            fallback_api_key: Some(String::new()),
            ..redacted.clone()
        };
        let merged_switched = switched_fallback.merge_authenticated(&turn_auth);
        assert_eq!(merged_switched.fallback_provider.as_deref(), Some("openai"));
        assert_eq!(merged_switched.fallback_api_key.as_deref(), None);

        // Blank-only backfill: a set target key survives an overlay whose
        // cached source key is blank.
        let keyed = HubBotConfig {
            provider: "zai".to_owned(),
            fallback_provider: Some("opencode".to_owned()),
            fallback_model: Some("jev-1.13-free".to_owned()),
            fallback_api_key: Some("kept-fallback-key".to_owned()),
            ..HubBotConfig::default()
        };
        let merged_kept = keyed.overlay_cached_credentials(&redacted);
        assert_eq!(
            merged_kept.fallback_api_key.as_deref(),
            Some("kept-fallback-key")
        );
    }

    fn entry(provider: &str, model: &str, api_key: Option<&str>) -> HubBotFallbackEntry {
        HubBotFallbackEntry {
            provider: provider.to_owned(),
            model: model.to_owned(),
            base_url: None,
            api_key: api_key.map(str::to_owned),
        }
    }

    #[test]
    fn fallback_models_parse_and_debug_redacts_entry_keys() {
        assert!(HubBotConfig::default().fallback_models.is_empty());
        let config: HubBotConfig = serde_json::from_value(serde_json::json!({
            "fallback_models": [
                {"provider": "opencode", "model": "jev-1.13-free"},
                {"provider": "zai", "model": "glm-5.3-air",
                 "base_url": "https://api.z.ai/v4", "api_key": "sk-chain-secret"}
            ]
        }))
        .expect("config");
        assert_eq!(config.fallback_models.len(), 2);
        assert_eq!(config.fallback_models[0].base_url, None);
        assert_eq!(config.fallback_models[0].api_key, None);
        assert_eq!(
            config.fallback_models[1].api_key.as_deref(),
            Some("sk-chain-secret")
        );
        let debug = format!("{config:?}");
        assert!(!debug.contains("sk-chain-secret"), "{debug}");
        assert!(debug.contains("glm-5.3-air"), "{debug}");
    }

    #[test]
    fn effective_fallback_chain_normalizes_skips_inactive_and_caps() {
        let mut models = vec![
            HubBotFallbackEntry {
                provider: " OpenCode ".to_owned(),
                model: " jev-1.13-free ".to_owned(),
                base_url: Some("  ".to_owned()),
                api_key: Some(" key-a ".to_owned()),
            },
            entry("", "m", None),
            entry("none", "m", None),
            entry("zai", "  ", None),
        ];
        models.extend((0..8).map(|index| entry("openai", &format!("model-{index}"), None)));
        let config = HubBotConfig {
            // Legacy fields never mix into an explicit chain.
            fallback_provider: Some("zai".to_owned()),
            fallback_model: Some("legacy".to_owned()),
            fallback_models: models,
            ..HubBotConfig::default()
        };
        let chain = config.effective_fallback_chain();
        assert_eq!(chain.len(), MAX_FALLBACK_MODELS);
        assert_eq!(
            chain[0],
            HubBotFallbackEntry {
                provider: "opencode".to_owned(),
                model: "jev-1.13-free".to_owned(),
                base_url: None,
                api_key: Some("key-a".to_owned()),
            }
        );
        assert_eq!(chain[1].model, "model-0");
        assert_eq!(chain[5].model, "model-4");

        // A non-empty list with no active entries disables failover entirely.
        let all_inactive = HubBotConfig {
            fallback_provider: Some("zai".to_owned()),
            fallback_model: Some("legacy".to_owned()),
            fallback_models: vec![entry("none", "m", None)],
            ..HubBotConfig::default()
        };
        assert!(all_inactive.effective_fallback_chain().is_empty());
    }

    #[test]
    fn effective_fallback_chain_synthesizes_legacy_flat_tier() {
        let legacy = HubBotConfig {
            fallback_provider: Some("OpenCode-Zen".to_owned()),
            fallback_model: Some(" jev-1.13-free ".to_owned()),
            fallback_base_url: Some("https://opencode.ai/zen/v1".to_owned()),
            fallback_api_key: Some("sk-legacy".to_owned()),
            ..HubBotConfig::default()
        };
        assert_eq!(
            legacy.effective_fallback_chain(),
            vec![HubBotFallbackEntry {
                provider: "opencode-zen".to_owned(),
                model: "jev-1.13-free".to_owned(),
                base_url: Some("https://opencode.ai/zen/v1".to_owned()),
                api_key: Some("sk-legacy".to_owned()),
            }]
        );
        let blank_model = HubBotConfig {
            fallback_model: Some(" ".to_owned()),
            ..legacy.clone()
        };
        assert!(blank_model.effective_fallback_chain().is_empty());
        let disabled = HubBotConfig {
            fallback_provider: Some("none".to_owned()),
            ..legacy
        };
        assert!(disabled.effective_fallback_chain().is_empty());
        assert!(
            HubBotConfig::default()
                .effective_fallback_chain()
                .is_empty()
        );
    }

    #[test]
    fn fallback_models_merges_keep_stored_chain_and_never_cross_providers() {
        // Stored (broker-redacted) chain: authoritative order, blank keys.
        let stored = HubBotConfig {
            provider: "zai".to_owned(),
            model: "glm-5.3".to_owned(),
            fallback_models: vec![
                entry("opencode-zen", "jev-1.13-free", None),
                entry("openai", "gpt-mini", Some("")),
                entry("zai", "glm-5.3-air", Some("stored-zai-key")),
            ],
            ..HubBotConfig::default()
        };
        // Authenticated turn chain carries live keys in a different order and
        // an entry the stored chain no longer declares.
        let turn_auth = HubBotConfig {
            provider: "zai".to_owned(),
            api_key: "live-zai".to_owned(),
            fallback_models: vec![
                entry("anthropic", "claude-x", Some("anthropic-key")),
                entry("opencode", "jev-1.13-free", Some("live-opencode-key")),
                entry("zai", "glm-5.3-air", Some("live-zai-air-key")),
            ],
            ..HubBotConfig::default()
        };
        let merged = stored.merge_authenticated(&turn_auth);
        assert_eq!(
            merged.fallback_models,
            vec![
                entry("opencode-zen", "jev-1.13-free", Some("live-opencode-key")),
                // No same-provider donor: the anthropic key never leaks here.
                entry("openai", "gpt-mini", Some("")),
                // The stored entry's own key stays authoritative.
                entry("zai", "glm-5.3-air", Some("stored-zai-key")),
            ]
        );

        // A stored chain that was cleared is never resurrected by the turn.
        let cleared = HubBotConfig {
            fallback_models: Vec::new(),
            ..stored.clone()
        };
        assert!(
            cleared
                .merge_authenticated(&turn_auth)
                .fallback_models
                .is_empty()
        );

        // The legacy flat key donates only within its own provider.
        let legacy_auth = HubBotConfig {
            provider: "zai".to_owned(),
            fallback_provider: Some("openai".to_owned()),
            fallback_model: Some("gpt-legacy".to_owned()),
            fallback_api_key: Some("legacy-openai-key".to_owned()),
            ..HubBotConfig::default()
        };
        let merged_legacy = stored.merge_authenticated(&legacy_auth);
        assert_eq!(
            merged_legacy.fallback_models[1].api_key.as_deref(),
            Some("legacy-openai-key")
        );
        assert_eq!(merged_legacy.fallback_models[0].api_key, None);
    }

    #[test]
    fn fallback_models_overlay_inherits_same_provider_keys_only() {
        let fresh = HubBotConfig {
            provider: "zai".to_owned(),
            model: "glm-5.3".to_owned(),
            fallback_models: vec![
                entry("opencode", "jev-1.13-free", None),
                entry("openai", "gpt-mini", None),
            ],
            ..HubBotConfig::default()
        };
        let cached = HubBotConfig {
            provider: "zai".to_owned(),
            api_key: "cached-zai".to_owned(),
            fallback_models: vec![
                entry("opencode", "other-free", Some("cached-opencode-key")),
                entry("anthropic", "claude-x", Some("cached-anthropic-key")),
            ],
            ..HubBotConfig::default()
        };
        let overlaid = fresh.overlay_cached_credentials(&cached);
        assert_eq!(
            overlaid.fallback_models,
            vec![
                entry("opencode", "jev-1.13-free", Some("cached-opencode-key")),
                entry("openai", "gpt-mini", None),
            ]
        );

        // A fresh (stored) empty chain stays empty: the cached chain is
        // never resurrected.
        let fresh_empty = HubBotConfig {
            fallback_models: Vec::new(),
            ..fresh
        };
        assert!(
            fresh_empty
                .overlay_cached_credentials(&cached)
                .fallback_models
                .is_empty()
        );
    }

    fn frontier_base() -> HubBotConfig {
        HubBotConfig {
            provider: "zai".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "glm-5.3-air".to_owned(),
            base_url: "https://api.z.ai/api/coding/paas/v4".to_owned(),
            api_key: "zai-fast-secret".to_owned(),
            reasoning_effort: Some("low".to_owned()),
            ..HubBotConfig::default()
        }
    }

    #[test]
    fn effective_frontier_config_is_none_when_disabled_or_modelless() {
        let base = frontier_base();
        assert!(base.effective_frontier_config().is_none());
        for provider in ["", "  ", "none", " NONE "] {
            let disabled = HubBotConfig {
                frontier_provider: Some(provider.to_owned()),
                frontier_model: Some("glm-5.3".to_owned()),
                ..base.clone()
            };
            assert_eq!(disabled.effective_frontier_provider(), None);
            assert!(
                disabled.effective_frontier_config().is_none(),
                "{provider:?}"
            );
        }
        let modelless = HubBotConfig {
            frontier_provider: Some("zai".to_owned()),
            frontier_model: Some("   ".to_owned()),
            ..base
        };
        assert_eq!(modelless.effective_frontier_provider(), Some("zai"));
        assert!(modelless.effective_frontier_config().is_none());
    }

    #[test]
    fn effective_frontier_config_swaps_slot_and_inherits_same_provider_key() {
        let config = HubBotConfig {
            frontier_provider: Some(" ZAI ".to_owned()),
            frontier_model: Some(" glm-5.3 ".to_owned()),
            ..frontier_base()
        };
        let frontier = config.effective_frontier_config().expect("frontier slot");
        assert_eq!(frontier.provider, "zai");
        assert_eq!(frontier.model, "glm-5.3");
        assert_eq!(
            frontier.base_url, config.base_url,
            "same provider keeps base URL"
        );
        assert_eq!(frontier.reasoning_effort.as_deref(), Some("high"));
        assert_eq!(frontier.api_key, "zai-fast-secret");
        // The Fast primary model is the last-resort fallback.
        let last = frontier.fallback_models.last().expect("fast fallback");
        assert_eq!(last.provider, "zai");
        assert_eq!(last.model, "glm-5.3-air");

        // Explicit frontier settings win.
        let explicit = HubBotConfig {
            frontier_base_url: Some("https://frontier.example/v4".to_owned()),
            frontier_api_key: Some("zai-frontier-secret".to_owned()),
            frontier_reasoning_effort: Some("max".to_owned()),
            ..config
        };
        let frontier = explicit.effective_frontier_config().expect("frontier slot");
        assert_eq!(frontier.base_url, "https://frontier.example/v4");
        assert_eq!(frontier.api_key, "zai-frontier-secret");
        assert_eq!(frontier.reasoning_effort.as_deref(), Some("max"));
    }

    #[test]
    fn effective_frontier_config_never_leaks_key_across_providers() {
        let oauth_fast = HubBotConfig {
            auth_type: "oauth".to_owned(),
            oauth_token: "zai-oauth-secret".to_owned(),
            oauth_refresh_token: "zai-refresh-secret".to_owned(),
            frontier_provider: Some("opencode".to_owned()),
            frontier_model: Some("jev-1.13-free".to_owned()),
            ..frontier_base()
        };
        let frontier = oauth_fast
            .effective_frontier_config()
            .expect("frontier slot");
        assert_eq!(frontier.provider, "opencode");
        assert_eq!(frontier.model, "jev-1.13-free");
        assert!(
            frontier.base_url.is_empty(),
            "cross-provider base URL dropped"
        );
        assert!(frontier.api_key.is_empty(), "keyless cross-provider slot");
        assert!(frontier.oauth_token.is_empty());
        assert!(frontier.oauth_refresh_token.is_empty());
        assert_eq!(frontier.auth_type, "api_key");
        let rendered = format!("{:?}", frontier.effective_fallback_chain());
        assert!(!rendered.contains("secret"), "{rendered}");
        // The Fast fallback keeps only its own (same-provider) credential.
        let fast = frontier
            .effective_fallback_chain()
            .into_iter()
            .find(|entry| entry.provider == "zai")
            .expect("fast fallback");
        assert_eq!(fast.api_key.as_deref(), Some("zai-oauth-secret"));
    }

    #[test]
    fn effective_frontier_config_preserves_fallback_chain() {
        let entry = |provider: &str, model: &str| HubBotFallbackEntry {
            provider: provider.to_owned(),
            model: model.to_owned(),
            ..HubBotFallbackEntry::default()
        };
        let chained = HubBotConfig {
            frontier_provider: Some("anthropic".to_owned()),
            frontier_model: Some("claude-frontier".to_owned()),
            frontier_api_key: Some("anthropic-secret".to_owned()),
            fallback_models: vec![entry("opencode", "jev-1.13-free"), entry("zai", "glm-4.6")],
            ..frontier_base()
        };
        let frontier = chained.effective_frontier_config().expect("frontier slot");
        let chain = frontier.effective_fallback_chain();
        let pairs: Vec<(&str, &str)> = chain
            .iter()
            .map(|entry| (entry.provider.as_str(), entry.model.as_str()))
            .collect();
        assert_eq!(
            pairs,
            vec![
                ("opencode", "jev-1.13-free"),
                ("zai", "glm-4.6"),
                ("zai", "glm-5.3-air"),
            ]
        );
        assert_eq!(chain[0].api_key, None, "cross-provider entry stays keyless");
        assert_eq!(chain[1].api_key.as_deref(), Some("zai-fast-secret"));

        // The legacy flat tier is folded into the frontier chain.
        let legacy = HubBotConfig {
            fallback_models: Vec::new(),
            fallback_provider: Some("opencode".to_owned()),
            fallback_model: Some("jev-1.13-free".to_owned()),
            ..chained
        };
        let frontier = legacy.effective_frontier_config().expect("frontier slot");
        let models: Vec<String> = frontier
            .effective_fallback_chain()
            .into_iter()
            .map(|entry| entry.model)
            .collect();
        assert_eq!(models, vec!["jev-1.13-free", "glm-5.3-air"]);
    }

    #[test]
    fn credential_merges_scope_frontier_key_to_same_provider() {
        let stored = HubBotConfig {
            frontier_provider: Some("anthropic".to_owned()),
            frontier_model: Some("claude-frontier".to_owned()),
            frontier_api_key: None,
            ..frontier_base()
        };
        let traveling = HubBotConfig {
            frontier_api_key: Some("anthropic-secret".to_owned()),
            ..stored.clone()
        };
        let merged = stored.merge_authenticated(&traveling);
        assert_eq!(merged.frontier_api_key.as_deref(), Some("anthropic-secret"));

        // Stored slot switched provider: the traveling key is voided.
        let switched = HubBotConfig {
            frontier_provider: Some("openai".to_owned()),
            frontier_model: Some("gpt-frontier".to_owned()),
            ..stored.clone()
        };
        let merged = switched.merge_authenticated(&traveling);
        assert_eq!(merged.frontier_provider.as_deref(), Some("openai"));
        assert_eq!(merged.frontier_api_key, None);

        // Cached overlay restores only a same-provider frontier key.
        let overlaid = stored.overlay_cached_credentials(&traveling);
        assert_eq!(
            overlaid.frontier_api_key.as_deref(),
            Some("anthropic-secret")
        );
        assert_eq!(
            switched
                .overlay_cached_credentials(&traveling)
                .frontier_api_key,
            None
        );

        let rendered = format!("{traveling:?}");
        assert!(!rendered.contains("anthropic-secret"), "{rendered}");
    }

    #[test]
    fn openai_compat_provider_alias_is_distinct_from_ollama() {
        assert_eq!(canonical_provider_id("openai-compat"), "openai-compat");
        assert_eq!(canonical_provider_id("custom-openai"), "openai-compat");
        assert_eq!(canonical_provider_id(" Openai-Compat "), "openai-compat");
        for alias in ["ollama-compat", "custom", "litellm", "vllm", "ollama"] {
            assert_eq!(canonical_provider_id(alias), "ollama", "alias={alias}");
        }
        // Legacy provider ids stay backward compatible.
        assert_eq!(
            canonical_provider_id("custom-anthropic"),
            "anthropic-compat"
        );
    }

    #[test]
    fn credentials_match_target_requires_endpoint_equality_for_openai_compat() {
        assert!(credentials_match_target(
            "openai-compat",
            "  HTTP://Api.Example.test:8080/v1/ ",
            "custom-openai",
            "http://api.example.test:8080/v1",
        ));
        assert!(!credentials_match_target(
            "openai-compat",
            "http://api.example.test:8080/v1",
            "openai-compat",
            "http://api.example.test:8080/v2",
        ));
        assert!(!credentials_match_target(
            "openai-compat",
            "",
            "openai-compat",
            "",
        ));
        assert!(!credentials_match_target(
            "openai-compat",
            "http://127.0.0.1:8000/v1",
            "openai",
            "http://127.0.0.1:8000/v1",
        ));
        // Non-custom providers keep provider-only matching.
        assert!(credentials_match_target(
            "zai",
            "https://api.z.ai/a",
            "z.ai",
            "https://api.z.ai/b",
        ));
    }

    #[test]
    fn overlay_cached_credentials_never_restores_openai_compat_credentials_across_base_urls() {
        let cached = HubBotConfig {
            provider: "openai-compat".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "local-model".to_owned(),
            base_url: "http://127.0.0.1:8000/v1".to_owned(),
            api_key: "old-endpoint-key".to_owned(),
            oauth_token: "old-endpoint-oauth".to_owned(),
            fallback_provider: Some("openai-compat".to_owned()),
            fallback_model: Some("fallback-model".to_owned()),
            fallback_base_url: Some("http://127.0.0.1:8000/v1".to_owned()),
            fallback_api_key: Some("old-fallback-key".to_owned()),
            frontier_provider: Some("openai-compat".to_owned()),
            frontier_model: Some("frontier-model".to_owned()),
            frontier_base_url: Some("http://127.0.0.1:8000/v1".to_owned()),
            frontier_api_key: Some("old-frontier-key".to_owned()),
            ..HubBotConfig::default()
        };
        let fresh = HubBotConfig {
            provider: "openai-compat".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "local-model".to_owned(),
            base_url: "http://127.0.0.1:9000/v1".to_owned(),
            fallback_provider: Some("openai-compat".to_owned()),
            fallback_model: Some("fallback-model".to_owned()),
            fallback_base_url: Some("http://127.0.0.1:9000/v1".to_owned()),
            frontier_provider: Some("openai-compat".to_owned()),
            frontier_model: Some("frontier-model".to_owned()),
            frontier_base_url: Some("http://127.0.0.1:9000/v1".to_owned()),
            ..HubBotConfig::default()
        };
        let overlaid = fresh.overlay_cached_credentials(&cached);
        assert!(
            overlaid.api_key.is_empty(),
            "stale custom endpoint key leaked: {}",
            overlaid.api_key
        );
        assert!(overlaid.oauth_token.is_empty());
        assert!(
            overlaid
                .fallback_api_key
                .as_deref()
                .unwrap_or_default()
                .is_empty()
        );
        assert!(
            overlaid
                .frontier_api_key
                .as_deref()
                .unwrap_or_default()
                .is_empty()
        );

        // Same endpoint (scheme case / trailing slash insensitive) restores keys.
        let same_endpoint = HubBotConfig {
            base_url: "HTTP://127.0.0.1:8000/v1/".to_owned(),
            fallback_base_url: Some("http://127.0.0.1:8000/v1/".to_owned()),
            frontier_base_url: Some("http://127.0.0.1:8000/v1/".to_owned()),
            ..fresh
        };
        let restored = same_endpoint.overlay_cached_credentials(&cached);
        assert_eq!(restored.api_key, "old-endpoint-key");
        assert_eq!(restored.oauth_token, "old-endpoint-oauth");
        assert_eq!(
            restored.fallback_api_key.as_deref(),
            Some("old-fallback-key")
        );
        assert_eq!(
            restored.frontier_api_key.as_deref(),
            Some("old-frontier-key")
        );
    }

    #[test]
    fn effective_frontier_config_requires_same_base_url_for_openai_compat_key() {
        let config = HubBotConfig {
            provider: "openai-compat".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "fast-model".to_owned(),
            base_url: "http://127.0.0.1:9100/v1".to_owned(),
            api_key: "primary-custom-key".to_owned(),
            frontier_provider: Some("openai-compat".to_owned()),
            frontier_model: Some("frontier-model".to_owned()),
            frontier_base_url: Some("http://127.0.0.1:9101/v1".to_owned()),
            ..HubBotConfig::default()
        };
        let frontier = config.effective_frontier_config().expect("frontier slot");
        assert_eq!(frontier.base_url, "http://127.0.0.1:9101/v1");
        assert!(
            frontier.api_key.is_empty(),
            "primary key must not leak to a different openai-compat endpoint"
        );
        assert!(frontier.oauth_token.is_empty());

        let same_url = HubBotConfig {
            frontier_base_url: Some("http://127.0.0.1:9100/v1/".to_owned()),
            ..config.clone()
        };
        let frontier = same_url.effective_frontier_config().expect("frontier slot");
        assert_eq!(frontier.api_key, "primary-custom-key");
    }

    #[test]
    fn fallback_entry_keys_never_cross_openai_compat_base_urls() {
        let stored = HubBotConfig {
            provider: "openai-compat".to_owned(),
            auth_type: "api_key".to_owned(),
            model: "fast-model".to_owned(),
            base_url: "http://127.0.0.1:9200/v1".to_owned(),
            api_key: "primary-key".to_owned(),
            fallback_models: vec![HubBotFallbackEntry {
                provider: "openai-compat".to_owned(),
                model: "shared-model".to_owned(),
                base_url: Some("http://127.0.0.1:9201/v1".to_owned()),
                api_key: None,
            }],
            ..HubBotConfig::default()
        };
        let traveling = HubBotConfig {
            fallback_models: vec![HubBotFallbackEntry {
                provider: "openai-compat".to_owned(),
                model: "shared-model".to_owned(),
                base_url: Some("http://127.0.0.1:9200/v1".to_owned()),
                api_key: Some("same-endpoint-key".to_owned()),
            }],
            ..stored.clone()
        };
        // Different base_url: the donor key must not land on the stored entry.
        let merged = stored.merge_authenticated(&traveling);
        assert!(
            merged.fallback_models[0].api_key.is_none(),
            "fallback entry key leaked across base_url: {:?}",
            merged.fallback_models[0].api_key
        );

        // Same endpoint (normalized): the donor key is inherited as before.
        let same_endpoint = HubBotConfig {
            fallback_models: vec![HubBotFallbackEntry {
                provider: "openai-compat".to_owned(),
                model: "shared-model".to_owned(),
                base_url: Some("HTTP://127.0.0.1:9201/v1/".to_owned()),
                api_key: None,
            }],
            ..stored.clone()
        };
        let traveling_same = HubBotConfig {
            fallback_models: vec![HubBotFallbackEntry {
                provider: "custom-openai".to_owned(),
                model: "shared-model".to_owned(),
                base_url: Some("http://127.0.0.1:9201/v1".to_owned()),
                api_key: Some("same-endpoint-key".to_owned()),
            }],
            ..same_endpoint.clone()
        };
        let merged = same_endpoint.merge_authenticated(&traveling_same);
        assert_eq!(
            merged.fallback_models[0].api_key.as_deref(),
            Some("same-endpoint-key")
        );
    }
}
