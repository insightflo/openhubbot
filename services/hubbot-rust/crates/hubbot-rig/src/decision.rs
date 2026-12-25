#![forbid(unsafe_code)]
//! Fast fail-open pre-turn fact-lookup classifier backed by the HubBot
//! Decision Model.
//!
//! The decision model runs as a lightweight OpenAI-compatible classifier in
//! parallel with the broker context load (`tokio::join!`). Its only job is to
//! decide whether the user's message needs current factual hub state and,
//! when it does, to name the minimal set of ledger domains. The engine then
//! injects a compact, verified snapshot of the live [`BrokerContext`] into
//! the turn's prompt so Round 1 already sees real counts and ids without
//! extra serial tool roundtrips.
//!
//! Hard guarantees:
//!
//! * **Fail-open** — every failure (mode off, missing key, non-2xx,
//!   unparseable JSON, timeout) silently returns `None` and the turn
//!   proceeds exactly as before. A turn is never delayed past the strict
//!   1500ms wall timeout.
//! * **No user-facing text** — the classifier only produces internal prompt
//!   context; it never emits canned replies.
//! * **No secret leakage** — `decision_api_key` is only ever placed in the
//!   `Authorization` header and never appears in logs, traces, or errors.

use crate::broker_client::BrokerContext;
use crate::config::{HubBotConfig, OPENCODE_DEFAULT_BASE_URL, is_opencode_provider};
use crate::engine::{
    POISON_SUSPECT_TAG, UNTRUSTED_SECTION_LABEL, row_is_poison_flagged, shared_state_is_untrusted,
    single_line,
};
use serde_json::Value;
use std::time::{Duration, Instant};
use tokio::time::timeout as wall_timeout;

/// Strict hard wall timeout for the classifier HTTP call. A turn must never
/// be delayed past this budget because of the fact prefetch.
pub const DECISION_CLASSIFIER_TIMEOUT_MS: u64 = 1_500;

/// Hard character cap for the injected `[decision-fact-snapshot]` block.
pub const DECISION_SNAPSHOT_MAX_CHARS: usize = 2_800;

/// Maximum characters of the classifier's `focus` answer kept in the plan.
pub const DECISION_FOCUS_MAX_CHARS: usize = 120;

/// The only domain names the classifier may request; everything else is
/// filtered out before the snapshot is built.
pub const DECISION_DOMAINS: [&str; 6] = [
    "tasks",
    "schedules",
    "shared_states",
    "peers",
    "rooms",
    "approvals",
];

/// OpenAI-compatible Google Gemini endpoint used for decision providers when
/// the configured base URL is a legacy native-Gemini spelling.
const GOOGLE_OPENAI_COMPAT_CHAT_URL: &str =
    "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions";

/// Compact classifier system prompt: classify factual-status intent only.
const DECISION_SYSTEM_PROMPT: &str = "You are a fast pre-turn fact-lookup classifier for a team-hub assistant. Decide whether the user's message needs CURRENT factual hub state (task counts/status, schedules, bot or peer health, shared progress ledgers, rooms, pending approvals) to answer accurately.\nReply with STRICT JSON only: {\"needs_facts\": true|false, \"needs_frontier\": true|false, \"domains\": [subset of \"tasks\",\"schedules\",\"shared_states\",\"peers\",\"rooms\",\"approvals\"], \"focus\": \"<short question focus, <=120 chars, same language as the user>\", \"confidence\": <number 0.0..1.0>}.\nRules: chit-chat, greetings, opinions, and creative requests need no facts (needs_facts=false, domains=[]). Questions about counts, status, who/what/when, progress, schedules, health, or approvals need facts; pick the minimum domain set. Set needs_frontier=true ONLY for complex planning, multi-bot orchestration or rebalancing, deep review or verification, or high-risk judgment; everyday chat, status lookups, and short confirmations are needs_frontier=false. Examples needing facts: \"지금 업무 몇 개야\", \"일정 불일치 있는지 확인해줘\", \"봇들 상태 어때\", \"대기 중 승인 있어?\". No markdown, no code fences, no extra keys.";

/// The classifier's verdict for one user message.
#[derive(Clone, Debug, PartialEq)]
pub struct DecisionFactPlan {
    /// Whether the message needs current hub facts at all.
    pub needs_facts: bool,
    /// Normalized subset of [`DECISION_DOMAINS`] the answer needs.
    pub domains: Vec<String>,
    /// Short focus of the question (<= 120 chars, classifier's language).
    pub focus: String,
    /// Whether the classifier asks to escalate the turn to the Frontier
    /// model slot (complex planning, orchestration, deep review, high-risk
    /// judgment). Defaults to `false` when the classifier omits the key.
    pub needs_frontier: bool,
    /// Classifier confidence clamped into `0.0..=1.0`.
    pub confidence: f64,
    /// Observed classifier round-trip latency in milliseconds.
    pub latency_ms: u64,
    /// The decision model that produced the plan.
    pub model: String,
}

/// Classify whether the user's message needs a pre-turn fact prefetch.
///
/// Returns `None` — silently, without logging the API key — whenever the
/// classifier is unconfigured, the message is empty, the endpoint cannot be
/// resolved, the HTTP call exceeds 1500ms, or the response is non-2xx or
/// unparseable. Callers treat `None` as "run the turn exactly as before".
pub async fn classify_fact_prefetch(
    http: &reqwest::Client,
    config: &HubBotConfig,
    user_text: &str,
    scope_room_id: Option<&str>,
) -> Option<DecisionFactPlan> {
    if !config.decision_runtime_ready() {
        return None;
    }
    let text = user_text.trim();
    if text.is_empty() {
        return None;
    }
    // Effective resolution applies the OpenCode free-tier fallback
    // (provider/model/base URL) for a blank decision section, so the
    // classifier runs keylessly against the Zen gateway when enabled.
    let model = config.effective_decision_model();
    let provider = config.effective_decision_provider();
    let base_url = config.effective_decision_base_url();
    let url = resolve_decision_chat_url(&provider, &base_url)?;
    let started = Instant::now();

    let body = serde_json::json!({
        "model": model,
        "messages": [
            {"role": "system", "content": DECISION_SYSTEM_PROMPT},
            {"role": "user", "content": decision_user_prompt(text, scope_room_id)},
        ],
        "temperature": 0.0,
        "max_tokens": 160,
        "response_format": {"type": "json_object"},
    });
    let mut request = http
        .post(&url)
        .json(&body)
        .timeout(Duration::from_millis(DECISION_CLASSIFIER_TIMEOUT_MS));
    let decision_api_key = config.effective_decision_api_key();
    let api_key = decision_api_key.trim();
    if !api_key.is_empty() {
        request = request.bearer_auth(api_key);
    }

    // The wall timeout plus the per-request timeout bound the whole call —
    // connect, headers, and body — to the strict 1500ms budget. Every error
    // path below fails open without the decision key ever reaching a log.
    let call = async {
        let response = request.send().await.ok()?;
        if !response.status().is_success() {
            tracing::debug!(
                status = response.status().as_u16(),
                "decision fact classifier returned non-2xx; failing open"
            );
            return None;
        }
        let payload: Value = response.json().await.ok()?;
        extract_content(&payload).and_then(|content| parse_decision_plan_content(content, &model))
    };
    let plan = wall_timeout(Duration::from_millis(DECISION_CLASSIFIER_TIMEOUT_MS), call)
        .await
        .ok()
        .flatten()?;
    let latency_ms = u64::try_from(started.elapsed().as_millis()).unwrap_or(u64::MAX);
    Some(DecisionFactPlan { latency_ms, ..plan })
}

/// Resolve the OpenAI-compatible chat-completions URL for a decision provider.
///
/// * A base URL already ending in `/chat/completions` is used as-is.
/// * Empty Google-family providers default to the OpenAI-compatible Gemini
///   endpoint; empty OpenCode providers default to the Zen gateway.
/// * Legacy native-Gemini Google URLs (e.g. `/v1beta/decisions` or the bare
///   host) are mapped onto the OpenAI-compatible endpoint.
/// * Otherwise `/chat/completions` is appended (including a custom OpenCode
///   base URL), inserting `/v1` only for a bare localhost/ollama host
///   without a path.
///
/// Returns `None` when no endpoint can be derived (empty base URL for a
/// non-Google, non-OpenCode provider) so the classifier fails open.
pub fn resolve_decision_chat_url(provider: &str, base_url: &str) -> Option<String> {
    let base = base_url.trim().trim_end_matches('/');
    let provider_lower = provider.trim().to_ascii_lowercase();
    let google_family = matches!(
        provider_lower.as_str(),
        "google-decision" | "google-flash-lite" | "gemini"
    );
    if base.ends_with("/chat/completions") {
        return Some(base.to_owned());
    }
    if base.is_empty() {
        if google_family {
            return Some(GOOGLE_OPENAI_COMPAT_CHAT_URL.to_owned());
        }
        if is_opencode_provider(&provider_lower) {
            return Some(format!("{OPENCODE_DEFAULT_BASE_URL}/chat/completions"));
        }
        return None;
    }
    if base.contains("generativelanguage.googleapis.com") && !base.contains("/openai") {
        return Some(GOOGLE_OPENAI_COMPAT_CHAT_URL.to_owned());
    }
    if bare_local_host(base, &provider_lower) {
        Some(format!("{base}/v1/chat/completions"))
    } else {
        Some(format!("{base}/chat/completions"))
    }
}

/// Whether `base` is a scheme-less-path local host (loopback or an
/// ollama-style provider) with no URL path component.
fn bare_local_host(base: &str, provider_lower: &str) -> bool {
    let Some((scheme, rest)) = base.split_once("://") else {
        return false;
    };
    if !matches!(scheme, "http" | "https") {
        return false;
    }
    let mut host_and_path = rest.splitn(2, '/');
    let host_port = host_and_path.next().unwrap_or_default();
    if host_port.is_empty() {
        return false;
    }
    // Only a host without any URL path counts as "bare".
    if host_and_path.next().is_some_and(|path| !path.is_empty()) {
        return false;
    }
    let host = host_port
        .rsplit_once(':')
        .map(|(host, _)| host)
        .unwrap_or(host_port)
        .trim_matches(|ch| ch == '[' || ch == ']');
    let loopback =
        host == "localhost" || host.ends_with(".localhost") || host == "127.0.0.1" || host == "::1";
    loopback || provider_lower == "ollama"
}

/// Compact classifier user payload: the message (clipped) plus the trusted
/// room scope when the turn is scoped to a topic/group room.
fn decision_user_prompt(user_text: &str, scope_room_id: Option<&str>) -> String {
    let clipped = clip_text(user_text.trim(), 600);
    match scope_room_id
        .map(str::trim)
        .filter(|room_id| !room_id.is_empty())
    {
        Some(room_id) => format!("scope_room: {room_id}\nuser_message: {clipped}"),
        None => format!("user_message: {clipped}"),
    }
}

/// Extract the assistant content string from an OpenAI-compatible response.
fn extract_content(payload: &Value) -> Option<&str> {
    payload
        .get("choices")?
        .get(0)?
        .get("message")?
        .get("content")?
        .as_str()
}

/// Parse the (possibly markdown-fenced) classifier JSON into a plan.
///
/// Domains are normalized, deduplicated, and filtered to [`DECISION_DOMAINS`];
/// confidence is clamped into `0.0..=1.0`; the focus is trimmed and clipped.
fn parse_decision_plan_content(content: &str, model: &str) -> Option<DecisionFactPlan> {
    let json_text = extract_json_object(content)?;
    let value: Value = serde_json::from_str(json_text.trim()).ok()?;
    // A response that does not carry the required boolean verdict at all is
    // treated as unparseable so the classifier fails open instead of
    // silently reporting "no facts needed" for a contract violation.
    let needs_facts = value.get("needs_facts").and_then(Value::as_bool)?;
    let mut domains: Vec<String> = Vec::new();
    if let Some(rows) = value.get("domains").and_then(Value::as_array) {
        for row in rows {
            let Some(domain) = row.as_str() else {
                continue;
            };
            let domain = domain.trim().to_ascii_lowercase();
            if DECISION_DOMAINS.contains(&domain.as_str()) && !domains.contains(&domain) {
                domains.push(domain);
            }
        }
    }
    let focus = clip_text(
        value
            .get("focus")
            .and_then(Value::as_str)
            .map(str::trim)
            .unwrap_or_default(),
        DECISION_FOCUS_MAX_CHARS,
    );
    let confidence = value
        .get("confidence")
        .and_then(|raw| {
            raw.as_f64()
                .or_else(|| raw.as_str().and_then(|text| text.trim().parse().ok()))
        })
        .unwrap_or(0.0)
        .clamp(0.0, 1.0);
    let needs_frontier = value
        .get("needs_frontier")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    Some(DecisionFactPlan {
        needs_facts,
        domains,
        focus,
        needs_frontier,
        confidence,
        latency_ms: 0,
        model: model.to_owned(),
    })
}

/// Extract the first `{...}` JSON object from text that may be wrapped in
/// markdown code fences.
fn extract_json_object(raw: &str) -> Option<&str> {
    let start = raw.find('{')?;
    let end = raw.rfind('}')?;
    (end >= start).then(|| &raw[start..=end])
}

/// Build the bounded `[decision-fact-snapshot]` block strictly from the live
/// broker context, covering only the plan's requested domains.
///
/// Returns `None` when the plan needs no facts or the domain list is empty.
/// The block is capped at [`DECISION_SNAPSHOT_MAX_CHARS`] characters.
pub fn build_decision_fact_snapshot(
    plan: &DecisionFactPlan,
    context: &BrokerContext,
) -> Option<String> {
    if !plan.needs_facts || plan.domains.is_empty() {
        return None;
    }
    let domains = plan.domains.join(", ");
    let mut out = format!(
        "[decision-fact-snapshot | verified live hub ledger prefetched via decision model (domains: {domains})]"
    );
    if !plan.focus.trim().is_empty() {
        out.push_str(&format!("\nfocus: {}", plan.focus.trim()));
    }
    out.push_str(
        "\n아래 수치·ID는 이번 턴 시작 시점 브로커 원장에서 실측한 값입니다. 더 깊은 방 메시지 원문이 필요하면 read_room_messages로 직접 확인하세요.",
    );
    for domain in &plan.domains {
        match domain.as_str() {
            "tasks" => out.push_str(&render_tasks_section(&context.tasks)),
            "schedules" => out.push_str(&render_schedules_section(&context.schedules)),
            "shared_states" => {
                out.push_str(&render_shared_states_section(&context.shared_states));
            }
            "peers" => out.push_str(&render_peers_section(&context.peers)),
            "approvals" => {
                out.push_str(&render_approvals_section(&context.pending_approvals));
            }
            "rooms" => out.push_str(&render_rooms_section(&context.rooms)),
            _ => {}
        }
    }
    Some(clip_text(&out, DECISION_SNAPSHOT_MAX_CHARS))
}

fn render_tasks_section(tasks: &[Value]) -> String {
    let status_count = |name: &str| {
        tasks
            .iter()
            .filter(|task| {
                task.get("status")
                    .and_then(Value::as_str)
                    .map(str::trim)
                    .unwrap_or_default()
                    .eq_ignore_ascii_case(name)
            })
            .count()
    };
    let mut out = format!(
        "\n[업무(tasks) · 실측] 총 {}건 · done {} · in_progress {} · queued {} · review {}",
        tasks.len(),
        status_count("done"),
        status_count("in_progress"),
        status_count("queued"),
        status_count("review"),
    );
    // Active first, then most recent rows, strictly from the live ledger.
    let mut rows: Vec<&Value> = tasks.iter().collect();
    rows.sort_by_key(|task| {
        let status = task
            .get("status")
            .and_then(Value::as_str)
            .map(str::trim)
            .unwrap_or_default()
            .to_ascii_lowercase();
        !matches!(status.as_str(), "in_progress" | "queued" | "review")
    });
    for (shown, task) in rows.into_iter().enumerate() {
        if shown >= 6 {
            let more = tasks.len().saturating_sub(6);
            out.push_str(&format!("\n- …외 {more}건"));
            break;
        }
        let id = display_id(task);
        let status = field_str(task, &["status"]).to_ascii_lowercase();
        let title = clip_text(&field_str(task, &["title", "name"]), 60);
        let assignees = assignees_label(task);
        let time = field_str(task, &["scheduled_at", "due_at"]);
        let mut line = format!("\n- {id} [{status}] {title}");
        if !assignees.is_empty() {
            line.push_str(&format!(" · 담당: {assignees}"));
        }
        if !time.is_empty() {
            line.push_str(&format!(" · 시각: {time}"));
        }
        out.push_str(&line);
    }
    out
}

fn render_schedules_section(schedules: &[Value]) -> String {
    let status_count = |name: &str| {
        schedules
            .iter()
            .filter(|schedule| {
                schedule
                    .get("status")
                    .and_then(Value::as_str)
                    .map(str::trim)
                    .unwrap_or_default()
                    .eq_ignore_ascii_case(name)
            })
            .count()
    };
    let mut out = format!(
        "\n[일정(schedules) · 실측] 총 {}건 · pending {} · hold {} · deferred {} · done {}",
        schedules.len(),
        status_count("pending"),
        status_count("hold"),
        status_count("deferred"),
        status_count("done"),
    );
    for schedule in schedules.iter().take(6) {
        let id = display_id(schedule);
        let status = field_str(schedule, &["status"]).to_ascii_lowercase();
        let bot = field_str(schedule, &["bot_name", "bot_alias", "bot_id"]);
        let task = schedule
            .get("task_id")
            .map(|value| value.to_string())
            .map(|raw| raw.trim_matches('"').to_owned())
            .filter(|raw| !raw.is_empty() && raw != "0" && raw != "null")
            .map(|raw| format!("업무#{raw}"))
            .unwrap_or_default();
        let scheduled_at = field_str(schedule, &["scheduled_at"]);
        let wakeup = schedule
            .get("wakeup_count")
            .and_then(Value::as_u64)
            .map(|count| format!(" · wakeup {count}"))
            .unwrap_or_default();
        let skip = field_str(schedule, &["last_wakeup_skip_reason"]);
        let skip_note = if skip.is_empty() {
            String::new()
        } else {
            format!(" · skip: {}", clip_text(&skip, 40))
        };
        let mut line = format!("\n- {id} [{status}]");
        if !bot.is_empty() {
            line.push_str(&format!(" bot:{bot}"));
        }
        if !task.is_empty() {
            line.push_str(&format!(" {task}"));
        }
        if !scheduled_at.is_empty() {
            line.push_str(&format!(" @{}", clip_text(&scheduled_at, 25)));
        }
        line.push_str(&wakeup);
        line.push_str(&skip_note);
        out.push_str(&line);
    }
    if schedules.len() > 6 {
        out.push_str(&format!("\n- …외 {}건", schedules.len() - 6));
    }
    out
}

fn render_shared_states_section(states: &[Value]) -> String {
    // Trusted rows first; untrusted ones are listed under their own label.
    let mut ordered = states.iter().collect::<Vec<_>>();
    ordered.sort_by_key(|state| shared_state_is_untrusted(state));
    // With no trusted row, the "confirmed" header must not introduce the list.
    let mut out = if ordered
        .first()
        .is_some_and(|state| shared_state_is_untrusted(state))
    {
        String::new()
    } else {
        format!(
            "\n[확정·공유 원장(shared_states) · 실측] 총 {}건",
            states.len()
        )
    };
    let mut labelled = false;
    for state in ordered.into_iter().take(5) {
        let id = display_id(state);
        let status = field_str(state, &["status"]).to_ascii_lowercase();
        let topic = clip_text(&field_str(state, &["topic_key", "topic"]), 50);
        let bot = field_str(state, &["bot_alias", "bot_id"]);
        let summary = clip_text(&field_str(state, &["summary"]), 80);
        let needs_ceo = state
            .get("needs_ceo_decision")
            .and_then(|raw| raw.as_bool().or_else(|| raw.as_i64().map(|v| v != 0)))
            .unwrap_or(false);
        let mut line = format!("\n- {id} [{status}] {topic}");
        if !bot.is_empty() {
            line.push_str(&format!(" · bot: {bot}"));
        }
        if !summary.is_empty() {
            line.push_str(&format!(" · 요약: {summary}"));
        }
        if needs_ceo {
            line.push_str(" · CEO 결정 필요");
        }
        if shared_state_is_untrusted(state) {
            if !labelled {
                out.push_str(&format!("\n{UNTRUSTED_SECTION_LABEL}"));
                labelled = true;
            }
            if row_is_poison_flagged(state) {
                line.push_str(&format!(" {POISON_SUSPECT_TAG}"));
            }
            line = format!("\n{}", single_line(&line));
        }
        out.push_str(&line);
    }
    if states.len() > 5 {
        // Own header so the count never reads as part of the untrusted block.
        out.push_str(&format!(
            "\n[공유 원장 표시 생략] …외 {}건",
            states.len() - 5
        ));
    }
    out
}

fn render_peers_section(peers: &[Value]) -> String {
    let online = peers
        .iter()
        .filter(|peer| {
            peer.get("status")
                .and_then(Value::as_str)
                .map(str::trim)
                .is_some_and(|status| status.eq_ignore_ascii_case("online"))
        })
        .count();
    let mut out = format!(
        "\n[봇·피어(peers) · 실측] 총 {}명 · online {} · offline {}",
        peers.len(),
        online,
        peers.len().saturating_sub(online),
    );
    for peer in peers.iter().take(8) {
        let id = field_str(peer, &["id"]);
        if id.is_empty() {
            continue;
        }
        let alias = field_str(peer, &["alias", "display_name", "agent_name", "name"]);
        let status = field_str(peer, &["status"]).to_ascii_lowercase();
        let active_tasks = peer
            .get("active_tasks")
            .and_then(Value::as_i64)
            .filter(|count| *count > 0)
            .map(|count| format!(" · 작업 {count}"))
            .unwrap_or_default();
        let activity = field_str(peer, &["activity", "backend_status", "muted", "paused"]);
        let activity_note = if activity.is_empty() {
            String::new()
        } else {
            format!(" · {}", clip_text(&activity, 30))
        };
        let label = if alias.is_empty() || alias == id {
            id.clone()
        } else {
            format!("{id}({alias})")
        };
        out.push_str(&format!(
            "\n- {label} [{status}]{active_tasks}{activity_note}"
        ));
    }
    if peers.len() > 8 {
        out.push_str(&format!("\n- …외 {}명", peers.len() - 8));
    }
    out
}

fn render_approvals_section(approvals: &[Value]) -> String {
    let pending: Vec<&Value> = approvals
        .iter()
        .filter(|entry| {
            entry
                .get("status")
                .and_then(Value::as_str)
                .unwrap_or("pending")
                .eq_ignore_ascii_case("pending")
        })
        .collect();
    let mut out = format!(
        "\n[대기 승인(approvals) · 실측] 전체 {}건 · pending {}건",
        approvals.len(),
        pending.len(),
    );
    for entry in pending.iter().take(5) {
        let id = display_id(entry);
        let title = clip_text(&field_str(entry, &["title", "card_title", "summary"]), 60);
        let status = field_str(entry, &["status"]).to_ascii_lowercase();
        out.push_str(&format!("\n- {id} [{status}] {title}"));
    }
    if pending.len() > 5 {
        out.push_str(&format!("\n- …외 {}건", pending.len() - 5));
    }
    out
}

fn render_rooms_section(rooms: &[Value]) -> String {
    let mut out = format!("\n[방(rooms) · 실측] 총 {}개", rooms.len());
    for room in rooms.iter().take(6) {
        let id = field_str(room, &["id"]);
        if id.is_empty() {
            continue;
        }
        let name = clip_text(&field_str(room, &["name", "title"]), 40);
        let kind = field_str(room, &["kind"]).to_ascii_lowercase();
        let kind_note = if kind.is_empty() {
            String::new()
        } else {
            format!(" [{kind}]")
        };
        let label = if name.is_empty() || name == id {
            id.clone()
        } else {
            format!("{id} \"{name}\"")
        };
        out.push_str(&format!("\n- {label}{kind_note}"));
    }
    if rooms.len() > 6 {
        out.push_str(&format!("\n- …외 {}개", rooms.len() - 6));
    }
    out
}

fn display_id(entry: &Value) -> String {
    let raw = entry
        .get("id")
        .map(|value| value.to_string())
        .unwrap_or_default()
        .trim_matches('"')
        .to_owned();
    if raw.is_empty() || raw == "null" {
        "(id 없음)".to_owned()
    } else {
        format!("#{raw}")
    }
}

fn field_str(entry: &Value, keys: &[&str]) -> String {
    keys.iter()
        .find_map(|key| {
            entry
                .get(*key)
                .and_then(Value::as_str)
                .map(str::trim)
                .filter(|value| !value.is_empty())
                .map(str::to_owned)
        })
        .unwrap_or_default()
}

fn assignees_label(task: &Value) -> String {
    task.get("assignees")
        .and_then(Value::as_array)
        .map(|rows| {
            rows.iter()
                .filter_map(Value::as_str)
                .map(str::trim)
                .filter(|value| !value.is_empty())
                .take(4)
                .collect::<Vec<_>>()
                .join(", ")
        })
        .filter(|label| !label.is_empty())
        .unwrap_or_default()
}

/// Clip `text` to `max_chars` Unicode characters, appending an ellipsis when
/// content was dropped.
fn clip_text(text: &str, max_chars: usize) -> String {
    let mut chars = text.chars();
    let clipped = chars.by_ref().take(max_chars).collect::<String>();
    if chars.next().is_some() {
        format!("{clipped}…")
    } else {
        clipped
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::test_support::MockHttpServer;
    use serde_json::json;
    use tokio::io::AsyncReadExt;

    fn decision_config(mode: &str, base_url: String) -> HubBotConfig {
        HubBotConfig {
            decision_mode: mode.to_owned(),
            decision_provider: "local-gateway".to_owned(),
            decision_model: "test-decision-model".to_owned(),
            decision_base_url: base_url,
            decision_api_key: "decision-test-secret".to_owned(),
            ..HubBotConfig::default()
        }
    }

    fn openai_decision_content(content: &str) -> Value {
        json!({
            "id": "chatcmpl-decision",
            "model": "test-decision-model",
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop"
            }]
        })
    }

    #[test]
    fn parse_decision_plan_reads_needs_frontier_and_defaults_false() {
        let escalated = parse_decision_plan_content(
            "{\"needs_facts\": false, \"needs_frontier\": true, \"domains\": [], \"focus\": \"재배치 계획\", \"confidence\": 0.8}",
            "m",
        )
        .expect("plan with needs_frontier");
        assert!(escalated.needs_frontier);
        assert!(!escalated.needs_facts);

        let legacy = parse_decision_plan_content(
            "{\"needs_facts\": true, \"domains\": [\"tasks\"], \"focus\": \"현황\", \"confidence\": 0.9}",
            "m",
        )
        .expect("legacy plan without needs_frontier");
        assert!(!legacy.needs_frontier, "omitted key defaults to false");

        let malformed = parse_decision_plan_content(
            "{\"needs_facts\": true, \"needs_frontier\": \"yes\", \"domains\": [], \"confidence\": 0.9}",
            "m",
        )
        .expect("non-boolean needs_frontier still parses");
        assert!(
            !malformed.needs_frontier,
            "non-boolean value never escalates"
        );
        assert!(DECISION_SYSTEM_PROMPT.contains("\"needs_frontier\": true|false"));
    }

    #[test]
    fn resolve_decision_chat_url_maps_known_shapes() {
        // Already-full OpenAI-compatible endpoint stays untouched.
        assert_eq!(
            resolve_decision_chat_url(
                "custom-openai",
                "https://gateway.example.com/v1/chat/completions"
            )
            .as_deref(),
            Some("https://gateway.example.com/v1/chat/completions")
        );
        // Plain base URLs gain /chat/completions.
        assert_eq!(
            resolve_decision_chat_url("openai-nano", "https://api.openai.com/v1").as_deref(),
            Some("https://api.openai.com/v1/chat/completions")
        );
        // Legacy native-Gemini Google spellings map onto the OpenAI-compat endpoint.
        assert_eq!(
            resolve_decision_chat_url(
                "google-decision",
                "https://generativelanguage.googleapis.com/v1beta/decisions"
            )
            .as_deref(),
            Some(GOOGLE_OPENAI_COMPAT_CHAT_URL)
        );
        assert_eq!(
            resolve_decision_chat_url("gemini", "https://generativelanguage.googleapis.com/v1beta")
                .as_deref(),
            Some(GOOGLE_OPENAI_COMPAT_CHAT_URL)
        );
        // Empty Google-family base falls back to the OpenAI-compat endpoint.
        assert_eq!(
            resolve_decision_chat_url("google-flash-lite", "").as_deref(),
            Some(GOOGLE_OPENAI_COMPAT_CHAT_URL)
        );
        // Bare localhost/ollama hosts gain /v1/chat/completions.
        assert_eq!(
            resolve_decision_chat_url("ollama", "http://127.0.0.1:11434").as_deref(),
            Some("http://127.0.0.1:11434/v1/chat/completions")
        );
        assert_eq!(
            resolve_decision_chat_url("local-ollaya", "http://localhost:11435/").as_deref(),
            Some("http://localhost:11435/v1/chat/completions")
        );
        // A localhost host WITH a path keeps its path.
        assert_eq!(
            resolve_decision_chat_url("ollama", "http://127.0.0.1:11434/v1").as_deref(),
            Some("http://127.0.0.1:11434/v1/chat/completions")
        );
        // No resolvable endpoint fails open.
        assert_eq!(resolve_decision_chat_url("openai-nano", "   "), None);
    }

    #[test]
    fn resolve_decision_chat_url_maps_opencode_to_zen_gateway() {
        // Blank OpenCode base URL resolves to the default Zen gateway.
        for provider in ["opencode", "opencode-zen", "opencode.ai", " OpenCode "] {
            assert_eq!(
                resolve_decision_chat_url(provider, "").as_deref(),
                Some("https://opencode.ai/zen/v1/chat/completions"),
                "provider={provider}"
            );
        }
        // The explicit Zen base URL gains /chat/completions.
        assert_eq!(
            resolve_decision_chat_url("opencode", "https://opencode.ai/zen/v1").as_deref(),
            Some("https://opencode.ai/zen/v1/chat/completions")
        );
        // A custom OpenCode base URL keeps its path.
        assert_eq!(
            resolve_decision_chat_url("opencode", "https://zen-mirror.example/zen/v1").as_deref(),
            Some("https://zen-mirror.example/zen/v1/chat/completions")
        );
        // A full endpoint stays untouched.
        assert_eq!(
            resolve_decision_chat_url("opencode", "https://opencode.ai/zen/v1/chat/completions")
                .as_deref(),
            Some("https://opencode.ai/zen/v1/chat/completions")
        );
    }

    #[tokio::test]
    async fn classify_fact_prefetch_opencode_fallback_runs_keyless_with_jev_model() {
        let content = "{\"needs_facts\": true, \"domains\": [\"tasks\"], \"focus\": \"현황\", \"confidence\": 0.9}";
        let server = MockHttpServer::start(move |_| (200, openai_decision_content(content))).await;
        // Blank decision provider/model with a custom base URL pointing at
        // the mock: the fallback resolves provider/model while the custom
        // base URL is preserved, and the keyless free model runs with no
        // Authorization header at all.
        let config = HubBotConfig {
            decision_mode: "on".to_owned(),
            decision_base_url: server.base_url.clone(),
            ..HubBotConfig::default()
        };
        let plan = classify_fact_prefetch(
            &reqwest::Client::new(),
            &config,
            "지금 업무 상황 알려줘",
            None,
        )
        .await
        .expect("fallback plan");
        assert!(plan.needs_facts);
        assert_eq!(plan.model, "jev-1.13-free");

        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        assert_eq!(requests[0].method, "POST");
        assert!(requests[0].path.ends_with("/chat/completions"));
        assert!(
            !requests[0].headers.contains_key("authorization"),
            "keyless free model must not send an Authorization header: {:?}",
            requests[0].headers
        );
        let body: Value = serde_json::from_str(&requests[0].body).expect("request body json");
        assert_eq!(body["model"], "jev-1.13-free");
    }

    #[tokio::test]
    async fn classify_fact_prefetch_opencode_fallback_reuses_main_opencode_key() {
        let content =
            "{\"needs_facts\": false, \"domains\": [], \"focus\": \"\", \"confidence\": 0.5}";
        let server = MockHttpServer::start(move |_| (200, openai_decision_content(content))).await;
        // The main provider is OpenCode with a key; the decision section is
        // blank, so the fallback classifier reuses the main OpenCode key.
        let config = HubBotConfig {
            provider: "opencode".to_owned(),
            api_key: "opencode-main-secret".to_owned(),
            decision_mode: "shadow".to_owned(),
            decision_base_url: server.base_url.clone(),
            ..HubBotConfig::default()
        };
        let plan = classify_fact_prefetch(&reqwest::Client::new(), &config, "안녕", None)
            .await
            .expect("fallback plan");
        assert!(!plan.needs_facts);

        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        assert_eq!(
            requests[0].headers.get("authorization").map(String::as_str),
            Some("Bearer opencode-main-secret")
        );
        let body: Value = serde_json::from_str(&requests[0].body).expect("request body json");
        assert_eq!(body["model"], "jev-1.13-free");
    }

    #[tokio::test]
    async fn classify_fact_prefetch_happy_path_parses_and_filters_domains() {
        let content = "{\"needs_facts\": true, \"domains\": [\"tasks\", \"schedules\", \"gossip\", \"tasks\"], \"focus\": \"업무 일정 불일치\", \"confidence\": 0.92}";
        let server = MockHttpServer::start(move |_| (200, openai_decision_content(content))).await;
        let config = decision_config("on", server.base_url.clone());
        let http = reqwest::Client::new();

        let plan =
            classify_fact_prefetch(&http, &config, "지금 업무랑 일정 안 맞는 거 없어?", None)
                .await
                .expect("plan");
        assert!(plan.needs_facts);
        assert_eq!(
            plan.domains,
            vec!["tasks".to_owned(), "schedules".to_owned()]
        );
        assert_eq!(plan.focus, "업무 일정 불일치");
        assert_eq!(plan.confidence, 0.92);
        assert_eq!(plan.model, "test-decision-model");
        assert!(
            plan.latency_ms < 1_500,
            "latency recorded: {}",
            plan.latency_ms
        );

        let requests = server.requests();
        assert_eq!(requests.len(), 1);
        let request = &requests[0];
        assert_eq!(request.method, "POST");
        assert!(request.path.ends_with("/chat/completions"));
        assert_eq!(
            request.headers.get("authorization").map(String::as_str),
            Some("Bearer decision-test-secret")
        );
        let body: Value = serde_json::from_str(&request.body).expect("request body json");
        assert_eq!(body["model"], "test-decision-model");
        assert_eq!(body["temperature"], 0.0);
        assert_eq!(body["max_tokens"], 160);
        assert_eq!(body["response_format"]["type"], "json_object");
        let messages = body["messages"].as_array().expect("messages");
        let user_message = messages
            .iter()
            .find(|message| message["role"] == "user")
            .expect("user message");
        assert!(
            user_message["content"]
                .as_str()
                .expect("user content")
                .contains("지금 업무랑 일정")
        );
        // The API key must never travel in the URL or body.
        assert!(!request.path.contains("decision-test-secret"));
        assert!(!request.body.contains("decision-test-secret"));
    }

    #[tokio::test]
    async fn classify_fact_prefetch_parses_markdown_fenced_json() {
        let content = "```json\n{\"needs_facts\": true, \"domains\": [\"peers\"], \"focus\": \"봇 상태\", \"confidence\": \"0.88\"}\n```";
        let server = MockHttpServer::start(move |_| (200, openai_decision_content(content))).await;
        let config = decision_config("shadow", server.base_url.clone());
        let plan =
            classify_fact_prefetch(&reqwest::Client::new(), &config, "봇들 상태 어때?", None)
                .await
                .expect("plan");
        assert_eq!(plan.domains, vec!["peers".to_owned()]);
        assert_eq!(
            plan.confidence, 0.88,
            "string confidence parsed permissively"
        );
    }

    #[tokio::test]
    async fn classify_fact_prefetch_fails_open_on_errors_and_bad_payloads() {
        for content in ["not json at all", "", "{\"unrelated\": true}"] {
            let server =
                MockHttpServer::start(move |_| (200, openai_decision_content(content))).await;
            let config = decision_config("on", server.base_url.clone());
            let plan =
                classify_fact_prefetch(&reqwest::Client::new(), &config, "업무 상황 알려줘", None)
                    .await;
            assert!(
                plan.is_none(),
                "malformed content must fail open: {content}"
            );
        }

        let server = MockHttpServer::start(|_| (500, json!({"error": {"message": "boom"}}))).await;
        let config = decision_config("on", server.base_url.clone());
        let plan =
            classify_fact_prefetch(&reqwest::Client::new(), &config, "업무 상황 알려줘", None)
                .await;
        assert!(plan.is_none(), "non-2xx must fail open");
        assert_eq!(server.requests().len(), 1, "the failing request was made");
    }

    #[tokio::test]
    async fn classify_off_mode_and_blank_text_skip_http_completely() {
        for mode in ["off", "", "maybe"] {
            let server = MockHttpServer::start(|_| (200, openai_decision_content("{}"))).await;
            let config = decision_config(mode, server.base_url.clone());
            let plan = classify_fact_prefetch(
                &reqwest::Client::new(),
                &config,
                "지금 업무 상황 알려줘",
                None,
            )
            .await;
            assert!(plan.is_none(), "mode `{mode}` must skip classification");
            assert!(
                server.requests().is_empty(),
                "mode `{mode}` must not touch the decision endpoint"
            );
        }

        // Configured-but-blank user text also skips the endpoint.
        let server = MockHttpServer::start(|_| (200, openai_decision_content("{}"))).await;
        let config = decision_config("on", server.base_url.clone());
        let plan = classify_fact_prefetch(&reqwest::Client::new(), &config, "   ", None).await;
        assert!(plan.is_none());
        assert!(server.requests().is_empty());
    }

    #[tokio::test]
    async fn classify_fact_prefetch_fails_open_within_timeout_on_unresponsive_endpoint() {
        // A listener that accepts connections but never answers simulates a
        // hung decision endpoint; the strict 1500ms budget must fail open.
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0")
            .await
            .expect("bind silent listener");
        let addr = listener.local_addr().expect("listener addr");
        tokio::spawn(async move {
            let mut held = Vec::new();
            while let Ok((mut socket, _)) = listener.accept().await {
                // Drain any bytes so the socket stays open without responding.
                let mut buf = vec![0_u8; 4096];
                while socket.read(&mut buf).await.is_ok_and(|read| read > 0) {}
                held.push(socket);
            }
        });
        let config = decision_config("on", format!("http://{addr}"));
        let started = Instant::now();
        let plan = classify_fact_prefetch(
            &reqwest::Client::new(),
            &config,
            "지금 업무 상황 알려줘",
            None,
        )
        .await;
        assert!(plan.is_none(), "unresponsive endpoint must fail open");
        assert!(
            started.elapsed() < Duration::from_secs(4),
            "classifier must respect the 1500ms budget, took {:?}",
            started.elapsed()
        );
    }

    #[test]
    fn build_decision_snapshot_renders_verified_live_counts_and_ids() {
        let context = BrokerContext {
            tasks: vec![
                json!({
                    "id": 12,
                    "title": "보고서 초안 작성",
                    "status": "in_progress",
                    "assignees": ["muse", "hunter"],
                    "due_at": "2026-12-20T09:00:00Z"
                }),
                json!({"id": 13, "title": "회의록 정리", "status": "done"}),
                json!({"id": 14, "title": "리스크 점검", "status": "queued"}),
            ],
            schedules: vec![json!({
                "id": 7,
                "bot_id": "muse",
                "bot_name": "뮤즈",
                "status": "pending",
                "task_id": 12,
                "scheduled_at": "2026-12-18T02:00:00Z",
                "wakeup_count": 3,
                "last_wakeup_skip_reason": "대기 중인 승인"
            })],
            pending_approvals: vec![json!({
                "id": 5,
                "title": "배포 승인",
                "status": "pending"
            })],
            peers: vec![json!({
                "id": "muse",
                "alias": "뮤즈",
                "status": "online",
                "active_tasks": 2
            })],
            rooms: vec![json!({"id": "topic:launch", "name": "런치 준비", "kind": "topic"})],
            shared_states: vec![json!({
                "id": 3,
                "topic": "출시 전략",
                "status": "decided",
                "bot_id": "muse",
                "summary": "12월 출시 확정",
                "needs_ceo_decision": true
            })],
            ..BrokerContext::default()
        };
        let plan = DecisionFactPlan {
            needs_facts: true,
            domains: vec![
                "tasks".to_owned(),
                "schedules".to_owned(),
                "shared_states".to_owned(),
                "peers".to_owned(),
                "approvals".to_owned(),
                "rooms".to_owned(),
            ],
            focus: "전체 현황".to_owned(),
            needs_frontier: false,
            confidence: 0.95,
            latency_ms: 42,
            model: "test-decision-model".to_owned(),
        };

        let snapshot = build_decision_fact_snapshot(&plan, &context).expect("snapshot renders");
        assert!(snapshot.starts_with(
            "[decision-fact-snapshot | verified live hub ledger prefetched via decision model (domains: tasks, schedules, shared_states, peers, approvals, rooms)]"
        ));
        assert!(snapshot.contains("focus: 전체 현황"));
        assert!(snapshot.contains("read_room_messages"));
        // Verified live counts and ids per domain.
        assert!(snapshot.contains(
            "[업무(tasks) · 실측] 총 3건 · done 1 · in_progress 1 · queued 1 · review 0"
        ));
        assert!(snapshot.contains("#12 [in_progress] 보고서 초안 작성"));
        assert!(snapshot.contains("담당: muse, hunter"));
        assert!(snapshot.contains("시각: 2026-12-20T09:00:00Z"));
        assert!(snapshot.contains("[일정(schedules) · 실측] 총 1건 · pending 1"));
        assert!(snapshot.contains("#7 [pending] bot:뮤즈 업무#12"));
        assert!(snapshot.contains("wakeup 3"));
        assert!(snapshot.contains("[확정·공유 원장(shared_states) · 실측] 총 1건"));
        assert!(snapshot.contains("CEO 결정 필요"));
        assert!(snapshot.contains("[봇·피어(peers) · 실측] 총 1명 · online 1 · offline 0"));
        assert!(snapshot.contains("muse(뮤즈) [online] · 작업 2"));
        assert!(snapshot.contains("[대기 승인(approvals) · 실측] 전체 1건 · pending 1건"));
        assert!(snapshot.contains("#5 [pending] 배포 승인"));
        assert!(snapshot.contains("[방(rooms) · 실측] 총 1개"));
        assert!(snapshot.contains("topic:launch \"런치 준비\" [topic]"));
        assert!(snapshot.chars().count() <= DECISION_SNAPSHOT_MAX_CHARS);
    }

    #[test]
    fn shared_states_section_never_labels_untrusted_rows_as_confirmed() {
        let rows = |count: i64| {
            (1..=count)
                .map(|id| json!({"id": id, "status": "decided", "trust_tier": "unverified"}))
                .collect::<Vec<_>>()
        };
        let all_untrusted = render_shared_states_section(&rows(7));
        assert!(all_untrusted.starts_with(&format!("\n{UNTRUSTED_SECTION_LABEL}\n- ")));
        assert!(
            !all_untrusted.contains("[확정·공유 원장"),
            "{all_untrusted}"
        );
        assert!(
            all_untrusted.ends_with("\n[공유 원장 표시 생략] …외 2건"),
            "{all_untrusted}"
        );

        let mut mixed = rows(6);
        mixed.push(json!({"id": 90, "status": "decided", "trust_tier": "human"}));
        let mixed = render_shared_states_section(&mixed);
        assert!(mixed.starts_with("\n[확정·공유 원장"), "{mixed}");
        assert!(
            mixed.ends_with("\n[공유 원장 표시 생략] …외 2건"),
            "{mixed}"
        );
    }

    #[test]
    fn build_decision_snapshot_rejects_empty_plans_and_stays_bounded() {
        let context = BrokerContext {
            tasks: vec![json!({"id": 1, "title": "업무 1", "status": "in_progress"})],
            ..BrokerContext::default()
        };
        let no_facts = DecisionFactPlan {
            needs_facts: false,
            domains: vec!["tasks".to_owned()],
            focus: String::new(),
            needs_frontier: false,
            confidence: 0.9,
            latency_ms: 10,
            model: "m".to_owned(),
        };
        assert!(build_decision_fact_snapshot(&no_facts, &context).is_none());

        let no_domains = DecisionFactPlan {
            needs_facts: true,
            domains: Vec::new(),
            ..no_facts
        };
        assert!(build_decision_fact_snapshot(&no_domains, &context).is_none());

        // Many rows stay bounded by the hard character cap.
        let mut tasks = Vec::new();
        for index in 0..400 {
            tasks.push(json!({
                "id": index,
                "title": format!("아주 긴 업무 제목 {index} — 추가 설명이 계속 이어지는 경우"),
                "status": "in_progress",
                "assignees": ["muse"],
                "due_at": "2026-12-20T09:00:00Z",
            }));
        }
        let big = BrokerContext {
            tasks,
            ..BrokerContext::default()
        };
        let plan = DecisionFactPlan {
            needs_facts: true,
            domains: vec!["tasks".to_owned()],
            focus: "금칙어".repeat(80),
            needs_frontier: false,
            confidence: 1.0,
            latency_ms: 10,
            model: "m".to_owned(),
        };
        let snapshot = build_decision_fact_snapshot(&plan, &big).expect("snapshot");
        assert!(snapshot.chars().count() <= DECISION_SNAPSHOT_MAX_CHARS);
        assert!(snapshot.contains("총 400건"));
    }
}
