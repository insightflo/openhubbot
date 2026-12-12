use crate::config::{HubBotConfig, clamp_decision_threshold};
use crate::redact::SecretRedactor;
use rig_typesafeai::{Choice, Evaluate, JevConfig, Query};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::Duration;
use tokio::time::timeout;

const TYPESAFE_SYSTEMONE_ENDPOINT: &str = "https://api.typesafe.ai/v1/systemone";
const TYPESAFE_JEV_MODEL: &str = "jev-1.13.0";
const OLLAYA_SYSTEMONE_ENDPOINT: &str = "http://127.0.0.1:11435/v1/systemone";
const OLLAYA_MODEL: &str = "laya:multilingual";
const LOCAL_SYSTEMONE_PLACEHOLDER_TOKEN: &str = "local-systemone";
const DEFAULT_DECISION_TIMEOUT: Duration = Duration::from_secs(8);

/// High-level route selected by the typed System-One decision model.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SystemOneRoute {
    FastStatus,
    TaskOps,
    RoomIntel,
    FleetInfra,
    RoutineOps,
    FullAgent,
}

impl SystemOneRoute {
    fn description(self) -> &'static str {
        match self {
            Self::FastStatus => {
                "quick bot, job, or fleet status lookup with a small deterministic context"
            }
            Self::TaskOps => "task listing, creation, update, or task-room operation",
            Self::RoomIntel => {
                "room history, room search, or participant-aware conversation intelligence"
            }
            Self::FleetInfra => {
                "peer infrastructure, bot health, updates, interruption, or recovery"
            }
            Self::RoutineOps => "routine, memory, watchdog, or scheduled automation operation",
            Self::FullAgent => {
                "ambiguous, mutating, sensitive, or otherwise unsafe to compress; use the full agent context"
            }
        }
    }

    fn all() -> [Self; 6] {
        [
            Self::FastStatus,
            Self::TaskOps,
            Self::RoomIntel,
            Self::FleetInfra,
            Self::RoutineOps,
            Self::FullAgent,
        ]
    }
}

/// Deterministic zero-token Tier-0 intents.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Tier0Intent {
    BotStatus,
    ListTasks,
    ListRoutines,
    ListJobs,
    Greeting,
    Ack,
}

impl Tier0Intent {
    fn route(self) -> SystemOneRoute {
        match self {
            Self::BotStatus | Self::Greeting | Self::Ack | Self::ListJobs => {
                SystemOneRoute::FastStatus
            }
            Self::ListTasks => SystemOneRoute::TaskOps,
            Self::ListRoutines => SystemOneRoute::RoutineOps,
        }
    }
}

/// Which layer produced a decision outcome.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum DecisionTier {
    Disabled,
    Tier0,
    Tier1,
    Fallback,
}

/// One routing decision. Raw user text is never stored here; `input_hash` is
/// the only user-derived telemetry value.
#[derive(Clone, Debug, PartialEq)]
pub struct DecisionOutcome {
    pub tier: DecisionTier,
    pub intent: Option<Tier0Intent>,
    pub route: SystemOneRoute,
    pub confidence: f64,
    pub probabilities: BTreeMap<SystemOneRoute, f64>,
    pub input_hash: String,
    /// Whether the caller should apply this route. This is false in `off` and
    /// `shadow` modes, on low confidence, and on every safe fallback.
    pub apply: bool,
    pub shadow: bool,
    pub error: Option<String>,
}

impl DecisionOutcome {
    fn disabled(input_hash: String) -> Self {
        Self {
            tier: DecisionTier::Disabled,
            intent: None,
            route: SystemOneRoute::FullAgent,
            confidence: 0.0,
            probabilities: BTreeMap::new(),
            input_hash,
            apply: false,
            shadow: false,
            error: None,
        }
    }
}

/// Aggregate privacy-safe decision telemetry.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct DecisionTelemetry {
    pub total_calls: u64,
    pub tier0_skips: u64,
    pub tier1_calls: u64,
    pub shadow_calls: u64,
    pub on_calls: u64,
    pub errors: u64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub last_input_hash: Option<String>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum DecisionMode {
    Off,
    Shadow,
    On,
}

impl DecisionMode {
    fn parse(value: &str) -> Self {
        match value.trim().to_ascii_lowercase().as_str() {
            "shadow" => Self::Shadow,
            "on" | "auto" | "enabled" => Self::On,
            _ => Self::Off,
        }
    }
}

/// Two-tier decision engine: deterministic Tier-0 fast path followed by a
/// typed `rig-typesafeai` System-One choice evaluation.
pub struct DecisionEngine {
    mode: DecisionMode,
    endpoint: String,
    model: String,
    token: String,
    threshold: f64,
    timeout: Duration,
    telemetry: Mutex<DecisionTelemetry>,
    redactor: Arc<SecretRedactor>,
}

impl DecisionEngine {
    /// Build an engine from explicit System-One settings. `endpoint` is the
    /// complete `/v1/systemone` URL.
    pub fn new(
        mode: impl AsRef<str>,
        endpoint: impl Into<String>,
        model: impl Into<String>,
        token: impl Into<String>,
        threshold: f64,
    ) -> Self {
        let token = token.into();
        let effective_token = if token.trim().is_empty() {
            LOCAL_SYSTEMONE_PLACEHOLDER_TOKEN.to_owned()
        } else {
            token
        };
        Self {
            mode: DecisionMode::parse(mode.as_ref()),
            endpoint: endpoint.into(),
            model: model.into(),
            token: effective_token.clone(),
            threshold: clamp_decision_threshold(threshold),
            timeout: DEFAULT_DECISION_TIMEOUT,
            telemetry: Mutex::new(DecisionTelemetry::default()),
            redactor: Arc::new(SecretRedactor::new([effective_token])),
        }
    }

    /// Build from Bun-compatible HubBot configuration. Half-configured remote
    /// providers fail closed to `off`, matching the Bun decision engine.
    pub fn from_config(config: &HubBotConfig) -> Self {
        let provider = canonical_decision_provider(&config.decision_provider);
        let local = matches!(provider.as_str(), "local-ollaya" | "local-ollama");
        let endpoint = if config.decision_base_url.trim().is_empty() {
            if local {
                OLLAYA_SYSTEMONE_ENDPOINT.to_owned()
            } else {
                TYPESAFE_SYSTEMONE_ENDPOINT.to_owned()
            }
        } else {
            systemone_endpoint(&config.decision_base_url)
        };
        let model = if config.decision_model.trim().is_empty() {
            if local {
                OLLAYA_MODEL
            } else {
                TYPESAFE_JEV_MODEL
            }
            .to_owned()
        } else {
            config.decision_model.trim().to_owned()
        };
        let requires_key = !local
            && matches!(
                provider.as_str(),
                "jev-typesafe" | "typesafe" | "jev-direct"
            );
        let configured = !provider.is_empty()
            && provider != "none"
            && (!requires_key || !config.decision_api_key.trim().is_empty());
        let requested_mode = DecisionMode::parse(&config.decision_mode);
        let effective_mode = if configured {
            match requested_mode {
                DecisionMode::Off => "off",
                DecisionMode::Shadow => "shadow",
                DecisionMode::On => "on",
            }
        } else {
            "off"
        };
        Self::new(
            effective_mode,
            endpoint,
            model,
            config.decision_api_key.clone(),
            config.effective_decision_threshold(),
        )
    }

    /// Override the per-call timeout (primarily for tests and local runtimes).
    pub fn with_timeout(mut self, timeout: Duration) -> Self {
        self.timeout = timeout;
        self
    }

    /// Evaluate one user message. The method never throws provider errors
    /// across the API boundary: `on` mode always falls back safely to
    /// `FullAgent`, while telemetry records the failure count.
    pub async fn evaluate(&self, input: &str) -> DecisionOutcome {
        let input_hash = sha256_hex(input);
        {
            let mut telemetry = self.telemetry();
            telemetry.total_calls = telemetry.total_calls.saturating_add(1);
            telemetry.last_input_hash = Some(input_hash.clone());
        }

        if self.mode == DecisionMode::Off {
            return DecisionOutcome::disabled(input_hash);
        }
        match self.mode {
            DecisionMode::Shadow => self.telemetry().shadow_calls += 1,
            DecisionMode::On => self.telemetry().on_calls += 1,
            DecisionMode::Off => {}
        }

        if let Some(intent) = classify_tier0(input) {
            self.telemetry().tier0_skips += 1;
            return DecisionOutcome {
                tier: DecisionTier::Tier0,
                intent: Some(intent),
                route: intent.route(),
                confidence: 1.0,
                probabilities: BTreeMap::new(),
                input_hash,
                apply: self.mode == DecisionMode::On,
                shadow: self.mode == DecisionMode::Shadow,
                error: None,
            };
        }

        self.telemetry().tier1_calls += 1;
        match self.evaluate_tier1(input).await {
            Ok(answer) => {
                let applies = self.mode == DecisionMode::On && answer.confidence >= self.threshold;
                DecisionOutcome {
                    tier: DecisionTier::Tier1,
                    intent: None,
                    route: answer.choice,
                    confidence: answer.confidence,
                    probabilities: answer.probabilities,
                    input_hash,
                    apply: applies,
                    shadow: self.mode == DecisionMode::Shadow,
                    error: None,
                }
            }
            Err(error) => {
                self.telemetry().errors += 1;
                DecisionOutcome {
                    tier: DecisionTier::Fallback,
                    intent: None,
                    route: SystemOneRoute::FullAgent,
                    confidence: 0.0,
                    probabilities: BTreeMap::new(),
                    input_hash,
                    apply: false,
                    shadow: self.mode == DecisionMode::Shadow,
                    error: Some(error),
                }
            }
        }
    }

    /// Current aggregate telemetry. It contains counters and a SHA-256 hash
    /// only, never the raw user message.
    pub fn telemetry_snapshot(&self) -> DecisionTelemetry {
        self.telemetry().clone()
    }

    /// SHA-256 hex of an input, exposed for tests and for callers persisting
    /// privacy-safe decision events.
    pub fn hash_input(input: &str) -> String {
        sha256_hex(input)
    }

    async fn evaluate_tier1(
        &self,
        input: &str,
    ) -> Result<rig_typesafeai::ChoiceAnswer<SystemOneRoute>, String> {
        let alternatives = SystemOneRoute::all().map(|route| (route, route.description()));
        let query = Choice::new(
            "Route this HubBot user message to the smallest safe operational context. Choose full_agent whenever the request is ambiguous, destructive, sensitive, or names a mutating action.",
            alternatives,
        )
        .map_err(|error| self.redact_error(error, input))?
        .named("route")
        .map_err(|error| self.redact_error(error, input))?;
        let evaluation = JevConfig::new(self.token.clone())
            .model(self.model.clone())
            .with_endpoint(self.endpoint.clone())
            .client()
            .evaluation();
        let state = serde_json::json!({
            "task": "hubbot_system_one_route",
            "message": input,
        });
        let evaluated = timeout(self.timeout, evaluation.evaluate(&state, query)).await;
        match evaluated {
            Ok(Ok(result)) => Ok(result.answers),
            Ok(Err(error)) => Err(self.redact_error(error, input)),
            Err(_) => Err(format!(
                "systemone evaluation timed out after {}ms",
                self.timeout.as_millis()
            )),
        }
    }

    fn redact_error(&self, error: impl std::fmt::Display, input: &str) -> String {
        let raw = error.to_string();
        let without_input = if input.is_empty() {
            raw
        } else {
            raw.replace(input, "<input>")
        };
        self.redactor.redact(&without_input)
    }

    fn telemetry(&self) -> MutexGuard<'_, DecisionTelemetry> {
        self.telemetry
            .lock()
            .unwrap_or_else(|error| error.into_inner())
    }
}

fn canonical_decision_provider(value: &str) -> String {
    match value.trim().to_ascii_lowercase().as_str() {
        "typesafe" | "typesafe-jev" | "systemone" | "jev-direct" | "jev" => {
            "jev-typesafe".to_owned()
        }
        "ollaya" | "laya" | "local-laya" | "decima" | "largha" | "local-decision" => {
            "local-ollaya".to_owned()
        }
        "ollama" => "local-ollama".to_owned(),
        other => other.to_owned(),
    }
}

fn systemone_endpoint(base: &str) -> String {
    let trimmed = base.trim().trim_end_matches('/');
    if trimmed.ends_with("/v1/systemone") {
        trimmed.to_owned()
    } else {
        format!("{trimmed}/v1/systemone")
    }
}

fn sha256_hex(input: &str) -> String {
    let digest = Sha256::digest(input.as_bytes());
    let mut out = String::with_capacity(digest.len() * 2);
    for byte in digest {
        out.push_str(&format!("{byte:02x}"));
    }
    out
}

/// Deterministic zero-token fast-path classifier. It deliberately requires a
/// short, unambiguous request; anything longer or mixed falls through to the
/// typed Tier-1 model.
pub fn classify_tier0(input: &str) -> Option<Tier0Intent> {
    let normalized = normalize_quick_input(input);
    if normalized.is_empty() || normalized.len() > 80 {
        return None;
    }
    let words: Vec<&str> = normalized.split_whitespace().collect();
    if words.len() > 8 {
        return None;
    }
    let text = words.join(" ");
    let exact_or_polite = |phrases: &[&str]| {
        phrases.iter().any(|phrase| {
            text == *phrase
                || text == format!("{phrase} please")
                || text == format!("{phrase} 줘")
                || text == format!("{phrase}해줘")
        })
    };

    if exact_or_polite(&[
        "hi",
        "hello",
        "hey",
        "안녕",
        "안녕하세요",
        "하이",
        "반가워",
        "좋은 아침",
    ]) {
        return Some(Tier0Intent::Greeting);
    }
    if exact_or_polite(&[
        "ok",
        "okay",
        "thanks",
        "thank you",
        "thx",
        "yes",
        "응",
        "ㅇㅇ",
        "고마워",
        "감사",
        "감사합니다",
        "알겠어",
    ]) {
        return Some(Tier0Intent::Ack);
    }
    if exact_or_polite(&[
        "bot status",
        "status bots",
        "fleet status",
        "봇 상태",
        "봇상태",
        "봇 상태 알려줘",
        "상태 알려줘",
    ]) || text.starts_with("bot status ")
    {
        return Some(Tier0Intent::BotStatus);
    }
    if exact_or_polite(&[
        "list tasks",
        "task list",
        "show tasks",
        "tasks",
        "작업 목록",
        "업무 목록",
        "할 일 목록",
        "업무 보여줘",
    ]) {
        return Some(Tier0Intent::ListTasks);
    }
    if exact_or_polite(&[
        "list routines",
        "routine list",
        "show routines",
        "routines",
        "루틴 목록",
        "루틴 보여줘",
    ]) {
        return Some(Tier0Intent::ListRoutines);
    }
    if exact_or_polite(&[
        "list jobs",
        "job list",
        "show jobs",
        "jobs",
        "잡 목록",
        "백그라운드 작업 목록",
        "세션 목록",
    ]) {
        return Some(Tier0Intent::ListJobs);
    }
    None
}

fn normalize_quick_input(input: &str) -> String {
    input
        .trim()
        .to_ascii_lowercase()
        .chars()
        .map(|ch| {
            if ch.is_ascii_alphanumeric()
                || ch.is_whitespace()
                || ('\u{ac00}'..='\u{d7a3}').contains(&ch)
            {
                ch
            } else {
                ' '
            }
        })
        .collect::<String>()
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::test_support::MockHttpServer;
    use serde_json::json;

    fn engine(mode: &str, endpoint: String) -> DecisionEngine {
        DecisionEngine::new(mode, endpoint, "jev-test", "secret-decision-token", 0.7)
            .with_timeout(Duration::from_secs(2))
    }

    #[test]
    fn tier0_classifies_quick_korean_and_english_intents() {
        assert_eq!(
            classify_tier0("봇 상태 알려줘"),
            Some(Tier0Intent::BotStatus)
        );
        assert_eq!(classify_tier0("list tasks"), Some(Tier0Intent::ListTasks));
        assert_eq!(classify_tier0("루틴 목록"), Some(Tier0Intent::ListRoutines));
        assert_eq!(classify_tier0("list jobs"), Some(Tier0Intent::ListJobs));
        assert_eq!(classify_tier0("안녕하세요!"), Some(Tier0Intent::Greeting));
        assert_eq!(classify_tier0("감사합니다"), Some(Tier0Intent::Ack));
        assert_eq!(classify_tier0("작업 목록 보고 삭제해줘"), None);
    }

    #[tokio::test]
    async fn off_mode_never_calls_tier1_or_applies_tier0() {
        let server = MockHttpServer::start(|_| (500, json!({"error":"must not be called"}))).await;
        let engine = engine("off", server.url("/v1/systemone"));
        let outcome = engine.evaluate("list tasks").await;
        assert_eq!(outcome.tier, DecisionTier::Disabled);
        assert_eq!(outcome.route, SystemOneRoute::FullAgent);
        assert!(!outcome.apply);
        assert!(server.requests().is_empty());
        let telemetry = engine.telemetry_snapshot();
        assert_eq!(telemetry.total_calls, 1);
        assert_eq!(telemetry.tier0_skips, 0);
        assert_eq!(telemetry.tier1_calls, 0);
    }

    #[tokio::test]
    async fn on_mode_tier0_fast_path_skips_http() {
        let server = MockHttpServer::start(|_| (500, json!({"error":"must not be called"}))).await;
        let engine = engine("on", server.url("/v1/systemone"));
        let outcome = engine.evaluate("list tasks").await;
        assert_eq!(outcome.tier, DecisionTier::Tier0);
        assert_eq!(outcome.intent, Some(Tier0Intent::ListTasks));
        assert_eq!(outcome.route, SystemOneRoute::TaskOps);
        assert!(outcome.apply);
        assert!(server.requests().is_empty());
        let telemetry = engine.telemetry_snapshot();
        assert_eq!(telemetry.tier0_skips, 1);
        assert_eq!(telemetry.on_calls, 1);
        assert_eq!(telemetry.tier1_calls, 0);
    }

    #[tokio::test]
    async fn tier1_decodes_mocked_systemone_choice_response() {
        let server = MockHttpServer::start(|request| {
            assert_eq!(request.method, "POST");
            assert_eq!(request.path, "/v1/systemone");
            (
                200,
                json!({
                    "model":"jev-test",
                    "answers":{
                        "route":{
                            "type":"choice",
                            "choice":"task_ops",
                            "confidence":0.86,
                            "probabilities":{
                                "fast_status":0.02,
                                "task_ops":0.86,
                                "room_intel":0.03,
                                "fleet_infra":0.02,
                                "routine_ops":0.02,
                                "full_agent":0.05
                            }
                        }
                    },
                    "usage":{"input_tokens":10,"output_tokens":0}
                }),
            )
        })
        .await;
        let engine = engine("on", server.url("/v1/systemone"));
        let outcome = engine
            .evaluate("이 업무를 정리해서 담당 봇에게 맡겨줘")
            .await;
        assert_eq!(outcome.tier, DecisionTier::Tier1);
        assert_eq!(outcome.route, SystemOneRoute::TaskOps);
        assert_eq!(outcome.confidence, 0.86);
        assert!(outcome.apply);
        assert_eq!(
            outcome.probabilities.get(&SystemOneRoute::TaskOps),
            Some(&0.86)
        );
        let telemetry = engine.telemetry_snapshot();
        assert_eq!(telemetry.tier1_calls, 1);
        assert_eq!(telemetry.errors, 0);
        let body: serde_json::Value =
            serde_json::from_str(&server.requests()[0].body).expect("request json");
        assert_eq!(body["model"], "jev-test");
        assert!(body["questions"]["route"]["type"].as_str().is_some());
    }

    #[tokio::test]
    async fn shadow_mode_evaluates_but_never_applies_route() {
        let server = MockHttpServer::start(|_| {
            (
                200,
                json!({
                    "model":"jev-test",
                    "answers":{"route":{"type":"choice","choice":"fast_status","confidence":0.99,"probabilities":{"fast_status":0.99,"task_ops":0.0,"room_intel":0.0,"fleet_infra":0.0,"routine_ops":0.0,"full_agent":0.01}}},
                    "usage":{}
                }),
            )
        })
        .await;
        let engine = engine("shadow", server.url("/v1/systemone"));
        let outcome = engine.evaluate("간단한 현황을 분석해줘").await;
        assert_eq!(outcome.route, SystemOneRoute::FastStatus);
        assert!(!outcome.apply);
        assert!(outcome.shadow);
        assert_eq!(server.requests().len(), 1);
        assert_eq!(engine.telemetry_snapshot().shadow_calls, 1);
    }

    #[tokio::test]
    async fn errors_fall_back_safely_and_redact_secret() {
        let secret = "secret-decision-token";
        let server =
            MockHttpServer::start(move |_| (500, json!({"error": format!("bad Bearer {secret}")})))
                .await;
        let engine = engine("on", server.url("/v1/systemone"));
        let outcome = engine.evaluate("복잡한 변경을 안전하게 진행해줘").await;
        assert_eq!(outcome.tier, DecisionTier::Fallback);
        assert_eq!(outcome.route, SystemOneRoute::FullAgent);
        assert!(!outcome.apply);
        let error = outcome.error.expect("error");
        assert!(!error.contains(secret));
        assert_eq!(engine.telemetry_snapshot().errors, 1);
    }

    #[tokio::test]
    async fn telemetry_hashes_input_without_storing_raw_text() {
        let engine = engine("off", "http://127.0.0.1:1/v1/systemone".to_string());
        let secretish_input = "원시 사용자 메시지 abc123";
        let outcome = engine.evaluate(secretish_input).await;
        assert_eq!(
            outcome.input_hash,
            DecisionEngine::hash_input(secretish_input)
        );
        assert_eq!(outcome.input_hash.len(), 64);
        let serialized =
            serde_json::to_string(&engine.telemetry_snapshot()).expect("telemetry json");
        assert!(!serialized.contains(secretish_input));
        assert!(serialized.contains(&outcome.input_hash));
    }
}
