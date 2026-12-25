//! `add_external_bot`: provision one non-host bot through `POST /api/peers`.
//!
//! Flow: parse (unknown/secret fields refused) -> preflight against live peers
//! -> confirmation card -> execute. It never calls cloud bootstrap or token
//! endpoints, and returns only a whitelist of broker fields so secrets cannot
//! reach the chat. Host agents and host CLI bots belong to
//! `register_host_agent` / `add_host_cli_bot`. Field rules mirror
//! `createManagedPeer` / `normalizeServiceConfig` in the broker; keep them in
//! sync. The next-step labels mirror the dashboard and mobile UI.

use super::{
    ActionExecutionResult, HubBotAction, PeerInfo, broker_error, clip_chars,
    has_forbidden_skill_chars, opt_string, parse_peer_infos, reserved_peer_alias,
};
use crate::broker_client::BrokerClient;
use serde_json::{Map, Value, json};

const TOOL: &str = "add_external_bot";
const DEFAULT_ROLE: &str = "assistant";
const NOT_CONNECTED: &str = "아직 연결 전";
const FIELDS: [&str; 7] = [
    "alias", "bot_kind", "role", "summary", "endpoint", "model", "provider",
];

/// Parse tool arguments, refusing anything outside [`FIELDS`] rather than
/// silently dropping it. Error text names the key only, never its value.
pub(super) fn parse(args: &Value) -> Result<HubBotAction, String> {
    for (key, value) in args.as_object().into_iter().flatten() {
        if value.is_null() || FIELDS.contains(&key.as_str()) {
            continue;
        }
        if matches!(key.as_str(), "host_id" | "host" | "agent_id" | "cli") {
            return Err(format!(
                "{TOOL}: `{key}` is not supported. For a host sub-agent use register_host_agent; for a host CLI bot use add_host_cli_bot."
            ));
        }
        return Err(format!(
            "{TOOL}: unsupported field `{}`. API keys, tokens and headers are never accepted in chat; finish secret entry in the dashboard UI.",
            clip_chars(key, 40)
        ));
    }
    let required = |key: &str| {
        opt_string(args, key).ok_or_else(|| format!("{TOOL}: missing or empty `{key}`"))
    };
    Ok(HubBotAction::AddExternalBot {
        alias: required("alias")?,
        bot_kind: required("bot_kind")?.trim().to_ascii_lowercase(),
        role: opt_string(args, "role"),
        summary: opt_string(args, "summary"),
        endpoint: opt_string(args, "endpoint"),
        model: opt_string(args, "model"),
        provider: opt_string(args, "provider"),
    })
}

fn kind_label(bot_kind: &str) -> &'static str {
    match bot_kind {
        "api" => "API 봇",
        "webhook" => "웹훅 봇",
        "web" => "웹/앱 봇",
        "mcp" => "MCP 봇",
        _ => "일반 외부 봇",
    }
}

fn trimmed(value: &Option<String>) -> Option<&str> {
    value.as_deref().map(str::trim).filter(|v| !v.is_empty())
}

/// Mirrors the broker alias rule `^[\p{L}\p{N}][\p{L}\p{N}._@ -]{0,63}$`.
fn alias_error(alias: &str, peers: &[PeerInfo]) -> Option<String> {
    if alias.is_empty() || alias.chars().count() > 64 {
        return Some("⛔ 봇 별칭은 1~64자로 지정해 주세요.".to_owned());
    }
    if has_forbidden_skill_chars(alias, false) {
        return Some("⛔ 봇 별칭에는 줄바꿈 같은 제어 문자를 쓸 수 없습니다.".to_owned());
    }
    if reserved_peer_alias(alias)
        || ["human", "dashboard", "direct:hubbot"]
            .iter()
            .any(|name| alias.eq_ignore_ascii_case(name))
    {
        return Some(format!(
            "⛔ '{alias}'은(는) 예약된 이름이라 별칭으로 쓸 수 없습니다."
        ));
    }
    let mut chars = alias.chars();
    if !chars.next().is_some_and(char::is_alphanumeric)
        || !chars.all(|ch| ch.is_alphanumeric() || "._@ -".contains(ch))
    {
        return Some(
            "⛔ 봇 별칭은 글자·숫자로 시작하고 글자·숫자·공백·._@- 만 쓸 수 있습니다.".to_owned(),
        );
    }
    let lowered = alias.to_lowercase();
    if peers.iter().any(|peer| {
        peer.id.to_lowercase() == lowered
            || peer
                .alias
                .as_deref()
                .is_some_and(|used| used.to_lowercase() == lowered)
    }) {
        return Some(format!(
            "⛔ 별칭 '{alias}'은(는) 이미 다른 피어가 사용 중입니다. 다른 별칭을 지정해 주세요."
        ));
    }
    None
}

fn secret_query_key(key: &str) -> bool {
    let key = key.to_ascii_lowercase();
    [
        "token",
        "key",
        "secret",
        "password",
        "passwd",
        "auth",
        "sig",
        "credential",
    ]
    .iter()
    .any(|needle| key.contains(needle))
}

fn endpoint_error(raw: &str) -> Option<&'static str> {
    let Ok(url) = reqwest::Url::parse(raw) else {
        return Some("⛔ endpoint는 올바른 http(s) URL이어야 합니다.");
    };
    if !matches!(url.scheme(), "http" | "https") {
        return Some("⛔ endpoint는 http 또는 https URL만 사용할 수 있습니다.");
    }
    if !url.username().is_empty() || url.password().is_some() {
        return Some(
            "⛔ URL에 사용자 이름·비밀번호를 넣을 수 없습니다. 인증 정보는 채팅 말고 UI에서 입력해 주세요.",
        );
    }
    if url.query_pairs().any(|(key, _)| secret_query_key(&key)) {
        return Some(
            "⛔ URL 쿼리에 토큰·키로 보이는 값이 있습니다. 비밀값은 채팅 말고 UI에서 입력해 주세요.",
        );
    }
    if matches!(
        url.host_str(),
        Some("169.254.169.254" | "metadata.google.internal")
    ) {
        return Some("⛔ 차단된 endpoint 호스트입니다.");
    }
    None
}

/// The exact `POST /api/peers` body, or the reason it must not be sent.
/// Shared by preflight and execution so both apply the same rules.
fn payload(action: &HubBotAction, peers: &[PeerInfo]) -> Result<Value, String> {
    let HubBotAction::AddExternalBot {
        alias,
        bot_kind,
        role,
        summary,
        endpoint,
        model,
        provider,
    } = action
    else {
        return Err("⛔ 지원하지 않는 작업입니다.".to_owned());
    };
    let alias = alias.trim();
    if let Some(error) = alias_error(alias, peers) {
        return Err(error);
    }
    if !matches!(
        bot_kind.as_str(),
        "api" | "webhook" | "web" | "mcp" | "peer"
    ) {
        return Err("⛔ bot_kind는 api, webhook, web, mcp, peer 중 하나여야 합니다.".to_owned());
    }
    let (role, summary) = (trimmed(role), trimmed(summary));
    let (endpoint, model, provider) = (trimmed(endpoint), trimmed(model), trimmed(provider));
    for (label, value, max_chars) in [
        ("역할", role, 64),
        ("소개", summary, 500),
        ("endpoint", endpoint, 2000),
        ("model", model, 128),
        ("provider", provider, 64),
    ] {
        let Some(value) = value else { continue };
        if has_forbidden_skill_chars(value, false) {
            return Err(format!(
                "⛔ {label}에는 줄바꿈 같은 제어 문자를 쓸 수 없습니다."
            ));
        }
        if value.chars().count() > max_chars {
            return Err(format!(
                "⛔ {label}은(는) 최대 {max_chars}자까지 지정할 수 있습니다."
            ));
        }
    }
    let role = role.or(provider).unwrap_or(DEFAULT_ROLE);
    if role.eq_ignore_ascii_case("human") {
        return Err("⛔ 봇의 역할을 human(사람)으로 지정할 수 없습니다.".to_owned());
    }
    if matches!(bot_kind.as_str(), "api" | "webhook" | "web") && endpoint.is_none() {
        return Err(format!(
            "⛔ {} 등록에는 endpoint URL이 필요합니다.",
            kind_label(bot_kind)
        ));
    }
    if bot_kind == "api" && model.is_none() {
        return Err("⛔ API 봇 등록에는 model 이름이 필요합니다.".to_owned());
    }
    if bot_kind == "peer" && (endpoint.is_some() || model.is_some() || provider.is_some()) {
        return Err(
            "⛔ 일반 외부 봇(peer)은 endpoint·model·provider를 저장하지 않습니다. 해당 값이 필요하면 bot_kind를 api/webhook/web/mcp로 지정해 주세요."
                .to_owned(),
        );
    }
    if let Some(error) = endpoint.and_then(endpoint_error) {
        return Err(error.to_owned());
    }

    let mut body = Map::new();
    body.insert("alias".to_owned(), json!(alias));
    body.insert("role".to_owned(), json!(role));
    if let Some(summary) = summary {
        body.insert("summary".to_owned(), json!(summary));
    }
    if bot_kind == "peer" {
        body.insert("kind".to_owned(), json!("peer"));
    } else {
        let mut config = Map::new();
        config.insert("adapter".to_owned(), json!(bot_kind));
        for (key, value) in [
            ("endpoint", endpoint),
            ("model", model),
            ("provider", provider),
        ] {
            if let Some(value) = value {
                config.insert(key.to_owned(), json!(value));
            }
        }
        body.insert("kind".to_owned(), json!("service"));
        body.insert("service_config".to_owned(), Value::Object(config));
    }
    Ok(Value::Object(body))
}

/// Pre-card and pre-dispatch guard. Also refuses the hub's own runtime token
/// pasted into any field.
pub(super) fn error(
    action: &HubBotAction,
    peers: &[PeerInfo],
    broker: Option<&BrokerClient>,
) -> Option<String> {
    let body = match payload(action, peers) {
        Ok(body) => body,
        Err(error) => return Some(error),
    };
    if broker.is_some_and(|broker| broker.contains_runtime_secret(&body.to_string())) {
        return Some("⛔ 허브 런타임 비밀값이 포함되어 등록할 수 없습니다.".to_owned());
    }
    None
}

pub(super) fn summary(action: &HubBotAction) -> String {
    let HubBotAction::AddExternalBot {
        alias, bot_kind, ..
    } = action
    else {
        return String::new();
    };
    format!(
        "{} '{}'을(를) 새로 등록합니다",
        kind_label(bot_kind),
        clip_chars(alias.trim(), 64)
    )
}

/// URL without userinfo, query or fragment.
fn display_endpoint(raw: &str) -> String {
    let Ok(mut url) = reqwest::Url::parse(raw) else {
        return "(올바르지 않은 URL)".to_owned();
    };
    let _ = url.set_username("");
    let _ = url.set_password(None);
    url.set_query(None);
    url.set_fragment(None);
    clip_chars(url.as_str(), 200)
}

/// Confirmation-card detail lines.
pub(super) fn preview(action: &HubBotAction) -> Vec<String> {
    let HubBotAction::AddExternalBot {
        alias,
        bot_kind,
        role,
        endpoint,
        model,
        provider,
        ..
    } = action
    else {
        return Vec::new();
    };
    let role = trimmed(role)
        .or_else(|| trimmed(provider))
        .unwrap_or(DEFAULT_ROLE);
    let mut lines = vec![
        format!("별칭: {}", clip_chars(alias.trim(), 64)),
        format!("종류: {}", kind_label(bot_kind)),
        format!("역할: {}", clip_chars(role, 64)),
    ];
    if let Some(endpoint) = trimmed(endpoint) {
        lines.push(format!("endpoint: {}", display_endpoint(endpoint)));
    }
    if let Some(model) = trimmed(model) {
        lines.push(format!("model: {}", clip_chars(model, 128)));
    }
    if let Some(provider) = trimmed(provider) {
        lines.push(format!("provider: {}", clip_chars(provider, 64)));
    }
    lines.push(format!(
        "'{NOT_CONNECTED}' 상태로 등록됩니다. 토큰·연결 명령은 채팅에 노출되지 않으며 UI 마법사에서 마무리합니다."
    ));
    lines
}

/// One line naming the real screen where the connection gets finished.
fn next_step(alias: &str, bot_kind: &str, is_host: bool) -> String {
    let web = format!("웹 '봇 관리 → 봇 목록 → {alias}'");
    // Hosts have no mobile connection guide.
    let mobile = if is_host {
        String::new()
    } else {
        format!(" (모바일: '봇·설정 탭 → {alias} → 연결 방식 · 재연결 가이드')")
    };
    match bot_kind {
        "api" | "webhook" => format!(
            "다음: {web}에서 필요한 'API 키 / 토큰'을 입력해 '변경사항 저장' 후 '연결 테스트'를 누르세요."
        ),
        "web" => {
            format!("다음: {web}에서 '연결 프롬프트'를 열어 봇 대화창에 붙여넣으세요{mobile}.")
        }
        "mcp" => format!("다음: {web}에서 '연결 방법 보기'를 따라 마무리하세요{mobile}."),
        _ => format!("다음: {web}에서 '앱 연결 방법'을 따라 마무리하세요{mobile}."),
    }
}

/// Re-validate against live peers, then create the bot.
pub(super) async fn execute(action: &HubBotAction, broker: &BrokerClient) -> ActionExecutionResult {
    let peers = match broker.list_peers().await {
        Ok(rows) => parse_peer_infos(&rows),
        Err(failure) => return broker_error("외부 봇 등록", failure),
    };
    if let Some(reason) = error(action, &peers, Some(broker)) {
        return ActionExecutionResult::failure(reason);
    }
    let body = match payload(action, &peers) {
        Ok(body) => body,
        Err(reason) => return ActionExecutionResult::failure(reason),
    };
    let HubBotAction::AddExternalBot { bot_kind, .. } = action else {
        return ActionExecutionResult::failure("⛔ 지원하지 않는 작업입니다.");
    };
    let created = match broker.create_peer(&body).await {
        Ok(created) => created,
        Err(failure) => return broker_error("외부 봇 등록", failure),
    };
    let alias = body["alias"].as_str().unwrap_or_default();
    let status = created["status"].as_str().unwrap_or("offline");
    let status_note = if status == "online" {
        " 목록에 online으로 보여도 실제 응답은 아직 확인되지 않았습니다."
    } else {
        ""
    };
    let next = next_step(alias, bot_kind, created["kind"] == "openbot-host");
    let label = kind_label(bot_kind);
    // Whitelist: the broker row carries service_config, which must not leak.
    let data = json!({
        "id": created["id"],
        "alias": alias,
        "bot_kind": bot_kind,
        "kind": created["kind"],
        "status": status,
        "connection": NOT_CONNECTED,
        "next_step": next,
    });
    ActionExecutionResult::success(
        format!(
            "{label} '{alias}' 등록 완료({NOT_CONNECTED} — 인증/연결 설정을 마무리해야 응답합니다).{status_note}\n{next}"
        ),
        data,
    )
}
