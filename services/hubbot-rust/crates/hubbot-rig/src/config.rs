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
}
