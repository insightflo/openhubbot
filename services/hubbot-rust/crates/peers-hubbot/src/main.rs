#![forbid(unsafe_code)]
//! Localhost Axum sidecar exposing the Rust two-session HubBot engine.

use axum::extract::{Path, Query, Request, State};
use axum::http::{StatusCode, header};
use axum::middleware::{self, Next};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use hubbot_rig::approval_rules::RuleForRequestResponse;
use hubbot_rig::engine::{
    AnsweredApprovalRequest, CancellationToken, OrderCheckRequest, OrgCaseRequest,
    OrgReviewRequest, OwedAnswersRequest, PersonQuestionsRequest, RoutineRunRequest,
    RoutineRunResponse, RuleForRequestRequest, SameRequestsRequest, ScheduleFollowupsRequest,
    TaskStatusCheckRequest, VerifiedDeployRequest, WatchdogTriageRequest, WatchdogTriageResponse,
};
use hubbot_rig::org_case::OrgCaseResponse;
use hubbot_rig::org_review::OrgReviewResponse;
use hubbot_rig::owed_answers::OwedAnswersResponse;
use hubbot_rig::person_questions::PersonQuestionsResponse;
use hubbot_rig::same_request::SameRequestsResponse;
use hubbot_rig::schedule_followups::ScheduleFollowupsResponse;
use hubbot_rig::task_status_check::TaskStatusCheckResponse;
use hubbot_rig::verified_deploy::VerifiedDeployResponse;
use hubbot_rig::{
    BotReportInput, BrokerClient, HubBotEngine, HubBotJobInput, HubBotJobRecord, HubBotRuntimeEnv,
    HubBotTurnRequest, parse_job_status,
};
use serde::Deserialize;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::net::SocketAddr;
use std::sync::Arc;
use std::time::Duration;
use tracing_subscriber::EnvFilter;

const DEFAULT_RUST_ROUTINE_INTERVAL_MS: u64 = 30_000;
const MIN_RUST_ROUTINE_INTERVAL_MS: u64 = 1_000;
/// Strictly below the broker's 90_000ms `HUBBOT_RUST_SCHEDULER_STALE_MS` threshold
/// so a healthy Rust scheduler can never flap with Bun failover.
const MAX_RUST_ROUTINE_INTERVAL_MS: u64 = 60_000;
const DEFAULT_RUST_ROUTINE_TIMEOUT_MS: u64 = 300_000;
const MIN_RUST_ROUTINE_TIMEOUT_MS: u64 = 30_000;
const MAX_RUST_ROUTINE_TIMEOUT_MS: u64 = 600_000;
const RUST_ROUTINE_MAX_CONCURRENCY: usize = 2;

fn parse_routine_interval_ms(raw: Option<&str>) -> u64 {
    let Some(trimmed) = raw.map(str::trim).filter(|value| !value.is_empty()) else {
        return DEFAULT_RUST_ROUTINE_INTERVAL_MS;
    };
    let Ok(parsed) = trimmed.parse::<u64>() else {
        return DEFAULT_RUST_ROUTINE_INTERVAL_MS;
    };
    if parsed == 0 {
        return 0;
    }
    parsed.clamp(MIN_RUST_ROUTINE_INTERVAL_MS, MAX_RUST_ROUTINE_INTERVAL_MS)
}

fn parse_routine_timeout_ms(raw: Option<&str>) -> u64 {
    let Some(trimmed) = raw.map(str::trim).filter(|value| !value.is_empty()) else {
        return DEFAULT_RUST_ROUTINE_TIMEOUT_MS;
    };
    let Ok(parsed) = trimmed.parse::<u64>() else {
        return DEFAULT_RUST_ROUTINE_TIMEOUT_MS;
    };
    parsed.clamp(MIN_RUST_ROUTINE_TIMEOUT_MS, MAX_RUST_ROUTINE_TIMEOUT_MS)
}

fn routine_interval_ms_from_env() -> u64 {
    parse_routine_interval_ms(
        std::env::var("HUBBOT_RUST_ROUTINE_INTERVAL_MS")
            .ok()
            .as_deref(),
    )
}

fn routine_timeout_ms_from_env() -> u64 {
    parse_routine_timeout_ms(
        std::env::var("HUBBOT_RUST_ROUTINE_TIMEOUT_MS")
            .ok()
            .as_deref(),
    )
}

/// Looks again this often for cards the hub could not be told about.
const CARD_TELLER_RETRY: Duration = Duration::from_secs(30);

/// Tells the hub about answered confirmation cards as soon as they change, and
/// at start about those answered while it was away.
fn spawn_card_teller(engine: Arc<HubBotEngine>) {
    tokio::spawn(async move {
        loop {
            if let Err(error) = engine.tell_confirm_cards().await {
                tracing::warn!(%error, "the hub was not told about answered cards");
            }
            let _ = tokio::time::timeout(CARD_TELLER_RETRY, engine.confirm_card_changed()).await;
        }
    });
}

fn spawn_routine_scheduler(
    engine: Arc<HubBotEngine>,
    interval_ms: u64,
    routine_timeout_ms: u64,
    mut shutdown_rx: tokio::sync::watch::Receiver<bool>,
) -> tokio::task::JoinHandle<()> {
    tokio::spawn(async move {
        let cancellation = CancellationToken::new();
        let cancel_token = cancellation.clone();
        let cancel_watcher = tokio::spawn(async move {
            loop {
                if *shutdown_rx.borrow() {
                    cancel_token.cancel();
                    break;
                }
                if shutdown_rx.changed().await.is_err() {
                    cancel_token.cancel();
                    break;
                }
            }
        });

        // Lease renewal is independent from routine execution: a long-running
        // routine must not starve the broker heartbeat or let active claims expire.
        let heartbeat_engine = Arc::clone(&engine);
        let heartbeat_shutdown = cancellation.clone();
        let heartbeat_ms = interval_ms.clamp(1_000, 60_000);
        let heartbeat_task = tokio::spawn(async move {
            let mut ticker = tokio::time::interval(Duration::from_millis(heartbeat_ms));
            ticker.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
            loop {
                tokio::select! {
                    _ = heartbeat_shutdown.cancelled() => break,
                    _ = ticker.tick() => {
                        heartbeat_engine.send_routine_scheduler_heartbeat().await;
                    }
                }
            }
        });

        let initial_delay = Duration::from_millis(interval_ms.min(5_000));
        tokio::select! {
            _ = tokio::time::sleep(initial_delay) => {}
            _ = cancellation.cancelled() => {}
        }
        let mut ticker = tokio::time::interval(Duration::from_millis(interval_ms));
        ticker.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
        loop {
            tokio::select! {
                _ = cancellation.cancelled() => break,
                _ = ticker.tick() => {
                    if cancellation.is_cancelled() {
                        break;
                    }
                    let executed = engine
                        .run_routine_scheduler_tick_with_shutdown(
                            RUST_ROUTINE_MAX_CONCURRENCY,
                            routine_timeout_ms,
                            &cancellation,
                        )
                        .await;
                    if executed > 0 {
                        tracing::info!(executed, "rust routine scheduler tick completed");
                    }
                }
            }
        }
        heartbeat_task.abort();
        cancel_watcher.abort();
        tracing::info!("rust routine scheduler task stopped");
    })
}

/// Shared application state for the sidecar router.
#[derive(Clone)]
pub struct AppState {
    engine: Arc<HubBotEngine>,
    hub_token: Arc<str>,
}

impl AppState {
    pub fn new(engine: Arc<HubBotEngine>, hub_token: impl Into<String>) -> Self {
        Self {
            engine,
            hub_token: Arc::from(hub_token.into()),
        }
    }
}

/// Build the complete HTTP router. Integration tests bind this router to an
/// ephemeral loopback listener rather than spawning a separate process.
pub fn build_router(state: AppState) -> Router {
    let internal = Router::new()
        .route("/turn", post(handle_turn))
        .route("/config", post(handle_sync_config))
        .route("/bot-report", post(handle_bot_report))
        .route(
            "/bot-report/{report_message_id}/status",
            get(handle_bot_report_status),
        )
        .route("/routine-run", post(handle_routine_run))
        .route("/watchdog-triage", post(handle_watchdog_triage))
        .route("/task-status-check", post(handle_task_status_check))
        .route("/schedule-followups", post(handle_schedule_followups))
        .route("/person-questions", post(handle_person_questions))
        .route("/same-requests", post(handle_same_requests))
        .route("/verified-deploy", post(handle_verified_deploy))
        .route("/rule-for-request", post(handle_rule_for_request))
        .route("/approval-answered", post(handle_approval_answered))
        .route("/act-by-rule", post(handle_act_by_rule))
        .route("/org-review", post(handle_org_review))
        .route("/org-case", post(handle_org_case))
        .route("/owed-answers", post(handle_owed_answers))
        .route("/order-check", post(handle_order_check))
        .route("/outreach/clear", post(handle_clear_outreach))
        .route("/jobs", get(list_jobs).post(create_job))
        .route("/jobs/{id}/message", post(message_job))
        .route("/jobs/{id}/cancel", post(cancel_job))
        .layer(middleware::from_fn_with_state(
            state.clone(),
            require_bearer_auth,
        ));

    Router::new()
        .route("/health", get(health))
        .nest("/internal", internal)
        .with_state(state)
}

async fn require_bearer_auth(
    State(state): State<AppState>,
    request: Request,
    next: Next,
) -> Response {
    if state.hub_token.is_empty() {
        return next.run(request).await;
    }
    let valid = request
        .headers()
        .get(header::AUTHORIZATION)
        .and_then(|value| value.to_str().ok())
        .is_some_and(|value| bearer_token_matches(value, &state.hub_token));
    if valid {
        next.run(request).await
    } else {
        error_response(StatusCode::UNAUTHORIZED, "unauthorized")
    }
}

fn bearer_token_matches(header_value: &str, expected: &str) -> bool {
    let Some((scheme, provided)) = header_value.split_once(' ') else {
        return false;
    };
    if !scheme.eq_ignore_ascii_case("bearer") || provided.trim().is_empty() {
        return false;
    }
    constant_time_bytes_eq(&sha256(provided.trim()), &sha256(expected))
}

fn sha256(value: &str) -> [u8; 32] {
    let digest = Sha256::digest(value.as_bytes());
    let mut out = [0_u8; 32];
    out.copy_from_slice(&digest);
    out
}

fn constant_time_bytes_eq(left: &[u8; 32], right: &[u8; 32]) -> bool {
    let mut diff = 0_u8;
    for index in 0..32 {
        diff |= left[index] ^ right[index];
    }
    diff == 0
}

fn error_response(status: StatusCode, message: &str) -> Response {
    (status, Json(json!({"ok": false, "error": message}))).into_response()
}

async fn health(State(state): State<AppState>) -> Json<Value> {
    let jobs = state
        .engine
        .pool()
        .list_jobs(None, 1_000_000)
        .unwrap_or_default();
    let active = jobs.iter().filter(|job| !job.is_terminal()).count();
    let waiting = jobs.iter().filter(|job| job.status.is_waiting()).count();
    let chat_session =
        serde_json::to_value(state.engine.pool().chat_session_snapshot("direct:hubbot"))
            .unwrap_or(Value::Null);
    Json(json!({
        "ok": true,
        "runtime": "rust-rig",
        "version": env!("CARGO_PKG_VERSION"),
        "active_jobs": active,
        "queued_jobs": state.engine.pool().queued_len(),
        "running_jobs": state.engine.pool().running_len(),
        "waiting_jobs": waiting,
        "total_jobs": jobs.len(),
        "chat_session": chat_session,
        "chat_work_split_enabled": state.engine.chat_work_split_enabled(),
        "tool_surface": if state.engine.extended_tools() {
            "extended"
        } else {
            "core"
        },
        "chat_tool_count": hubbot_rig::tools::hubbot_chat_tool_definitions(
            state.engine.extended_tools(),
        )
        .len(),
        "routine_scheduler": state.engine.routine_scheduler_stats(),
    }))
}

async fn handle_turn(
    State(state): State<AppState>,
    Json(request): Json<HubBotTurnRequest>,
) -> Json<hubbot_rig::HubBotTurnResponse> {
    Json(state.engine.handle_turn(request).await)
}

async fn handle_act_by_rule(
    State(state): State<AppState>,
    Json(request): Json<HubBotTurnRequest>,
) -> Json<hubbot_rig::HubBotTurnResponse> {
    Json(state.engine.act_by_rule(request).await)
}

#[derive(serde::Deserialize)]
struct SyncConfigPayload {
    config: hubbot_rig::HubBotConfig,
}

async fn handle_sync_config(
    State(state): State<AppState>,
    Json(payload): Json<SyncConfigPayload>,
) -> Json<Value> {
    let usable = state.engine.apply_synced_runtime_config(&payload.config);
    Json(json!({ "ok": true, "usable": usable }))
}

async fn handle_bot_report(
    State(state): State<AppState>,
    Json(report): Json<BotReportInput>,
) -> (StatusCode, Json<Value>) {
    let ack = state.engine.handle_bot_report(report).await;
    let status = StatusCode::from_u16(ack.status_code).unwrap_or(StatusCode::OK);
    tracing::debug!(
        status = status.as_u16(),
        accepted = ack.accepted,
        digested = ack.digested,
        staged = ack.staged,
        duplicate = ack.duplicate,
        "bot-report ingress acknowledged"
    );
    (
        status,
        Json(json!({
            "ok": status.is_success(),
            "accepted": ack.accepted,
            "digested": ack.digested,
            "staged": ack.staged,
            "duplicate": ack.duplicate,
            "status": ack.status,
            "reason": ack.reason,
        })),
    )
}

async fn handle_bot_report_status(
    State(state): State<AppState>,
    Path(raw_id): Path<String>,
) -> Result<Json<Value>, Response> {
    let report_message_id = raw_id
        .trim()
        .parse::<i64>()
        .ok()
        .filter(|id| *id > 0)
        .ok_or_else(|| error_response(StatusCode::BAD_REQUEST, "invalid report_message_id"))?;
    let row = state
        .engine
        .pool()
        .lookup_pending_report_by_message_id(report_message_id)
        .map_err(|error| {
            tracing::error!(error = %error, report_message_id, "failed to look up pending bot-report status");
            error_response(StatusCode::INTERNAL_SERVER_ERROR, "bot_report_status_lookup_failed")
        })?;
    match row {
        Some(entry) => Ok(Json(json!({
            "ok": true,
            "found": true,
            "report_message_id": entry.report_message_id,
            "status": entry.status,
            "target_job_id": entry.target_job_id,
            "drain_attempts": entry.drain_attempts,
            "reason": entry.reason,
            "updated_at_ms": entry.updated_at_ms,
        }))),
        None => Ok(Json(json!({
            "ok": true,
            "found": false,
            "report_message_id": report_message_id,
            "status": "not_found",
        }))),
    }
}

async fn handle_routine_run(
    State(state): State<AppState>,
    Json(request): Json<RoutineRunRequest>,
) -> (StatusCode, Json<RoutineRunResponse>) {
    (
        StatusCode::OK,
        Json(state.engine.execute_routine_turn(request).await),
    )
}

async fn handle_watchdog_triage(
    State(state): State<AppState>,
    Json(request): Json<WatchdogTriageRequest>,
) -> (StatusCode, Json<WatchdogTriageResponse>) {
    (
        StatusCode::OK,
        Json(state.engine.evaluate_watchdog_triage(request).await),
    )
}

async fn handle_task_status_check(
    State(state): State<AppState>,
    Json(request): Json<TaskStatusCheckRequest>,
) -> Json<TaskStatusCheckResponse> {
    Json(state.engine.check_task_status(request).await)
}

async fn handle_verified_deploy(
    State(state): State<AppState>,
    Json(request): Json<VerifiedDeployRequest>,
) -> Json<VerifiedDeployResponse> {
    Json(state.engine.check_deploy_request(request).await)
}

async fn handle_rule_for_request(
    State(state): State<AppState>,
    Json(request): Json<RuleForRequestRequest>,
) -> Json<RuleForRequestResponse> {
    Json(state.engine.rule_for_request(request).await)
}

/// Answers at once: a proposal that comes of it is a card in the room.
async fn handle_approval_answered(
    State(state): State<AppState>,
    Json(request): Json<AnsweredApprovalRequest>,
) -> Json<Value> {
    state.engine.propose_after_approval(request);
    Json(json!({"ok": true}))
}

async fn handle_same_requests(
    State(state): State<AppState>,
    Json(request): Json<SameRequestsRequest>,
) -> Json<SameRequestsResponse> {
    Json(state.engine.find_same_requests(request).await)
}

async fn handle_schedule_followups(
    State(state): State<AppState>,
    Json(request): Json<ScheduleFollowupsRequest>,
) -> Json<ScheduleFollowupsResponse> {
    Json(state.engine.find_schedule_followups(request).await)
}

async fn handle_person_questions(
    State(state): State<AppState>,
    Json(request): Json<PersonQuestionsRequest>,
) -> Json<PersonQuestionsResponse> {
    Json(state.engine.read_person_questions(request).await)
}

async fn handle_org_review(
    State(state): State<AppState>,
    Json(request): Json<OrgReviewRequest>,
) -> Json<OrgReviewResponse> {
    Json(state.engine.review_organization(request).await)
}

async fn handle_org_case(
    State(state): State<AppState>,
    Json(request): Json<OrgCaseRequest>,
) -> Json<OrgCaseResponse> {
    Json(state.engine.read_case(request).await)
}

async fn handle_owed_answers(
    State(state): State<AppState>,
    Json(request): Json<OwedAnswersRequest>,
) -> Json<OwedAnswersResponse> {
    Json(state.engine.answer_owed(request).await)
}

async fn handle_order_check(
    State(state): State<AppState>,
    Json(request): Json<OrderCheckRequest>,
) -> Json<Value> {
    Json(json!({"clear": state.engine.order_is_clear(request).await}))
}

#[derive(Debug, Deserialize)]
struct ClearOutreachRequest {
    #[serde(default)]
    target_id: String,
}

async fn handle_clear_outreach(
    State(state): State<AppState>,
    Json(request): Json<ClearOutreachRequest>,
) -> (StatusCode, Json<Value>) {
    let target_id = request.target_id.trim();
    if target_id.is_empty() {
        return (
            StatusCode::BAD_REQUEST,
            Json(json!({"ok": false, "error": "target_id_required"})),
        );
    }
    state.engine.clear_recent_outreach_for_target(target_id);
    (StatusCode::OK, Json(json!({"ok": true})))
}

#[derive(Debug, Deserialize)]
struct JobsQuery {
    status: Option<String>,
    limit: Option<usize>,
    /// `card` returns the compact rows behind the job cards in chat.
    view: Option<String>,
}

async fn list_jobs(
    State(state): State<AppState>,
    Query(query): Query<JobsQuery>,
) -> Result<Json<Value>, Response> {
    let status = query
        .status
        .as_deref()
        .map(|value| {
            parse_job_status(value)
                .ok_or_else(|| error_response(StatusCode::BAD_REQUEST, "invalid job status"))
        })
        .transpose()?;
    let limit = query.limit.unwrap_or(100).clamp(1, 500);
    if query.view.as_deref() == Some("card") {
        let result = state.engine.pool().job_cards(limit).map_err(|error| {
            tracing::error!(error = %error, "failed to list HubBot job cards");
            error_response(StatusCode::INTERNAL_SERVER_ERROR, "job_list_failed")
        })?;
        return Ok(Json(json!({
            "ok": true,
            "cards": result.cards,
            "pending": result.pending,
            "active": result.active,
            "runtime": "rust-rig",
        })));
    }
    let jobs = state
        .engine
        .pool()
        .list_jobs(status, limit)
        .map_err(|error| {
            tracing::error!(error = %error, "failed to list HubBot jobs");
            error_response(StatusCode::INTERNAL_SERVER_ERROR, "job_list_failed")
        })?;
    Ok(Json(json!({
        "ok": true,
        "jobs": jobs,
        "runtime": "rust-rig",
    })))
}

#[derive(Debug, Deserialize)]
struct CreateJobRequest {
    title: String,
    prompt: String,
    batch_id: Option<String>,
    source_room_id: Option<String>,
    requested_by: Option<String>,
    #[serde(default)]
    allow_safe_outreach: bool,
}

async fn create_job(
    State(state): State<AppState>,
    Json(request): Json<CreateJobRequest>,
) -> Result<Json<Value>, Response> {
    if request.title.trim().is_empty() || request.prompt.trim().is_empty() {
        return Err(error_response(
            StatusCode::BAD_REQUEST,
            "title and prompt are required",
        ));
    }
    let mut input = HubBotJobInput::background(request.title, request.prompt)
        .allowing_safe_outreach(request.allow_safe_outreach);
    if let Some(batch_id) = request.batch_id.filter(|value| !value.trim().is_empty()) {
        input = input.in_batch(batch_id);
    }
    if let Some(room_id) = request
        .source_room_id
        .filter(|value| !value.trim().is_empty())
    {
        input = input.from_room(room_id);
    }
    if let Some(actor) = request
        .requested_by
        .filter(|value| !value.trim().is_empty())
    {
        input = input.requested_by(actor);
    }
    let job = state
        .engine
        .spawn_background_job(input)
        .await
        .map_err(|error| {
            tracing::error!(error = %error, "failed to create HubBot job");
            error_response(StatusCode::INTERNAL_SERVER_ERROR, "job_create_failed")
        })?;
    Ok(Json(json!({"ok": true, "job": job})))
}

#[derive(Debug, Deserialize)]
struct MessageJobRequest {
    message: Option<String>,
    text: Option<String>,
    /// The message says the part a direction check flagged is fine.
    #[serde(default)]
    accept_direction: bool,
}

async fn message_job(
    State(state): State<AppState>,
    Path(id): Path<String>,
    Json(request): Json<MessageJobRequest>,
) -> Result<Json<Value>, Response> {
    let id = parse_job_id(&id)?;
    let message = request
        .message
        .or(request.text)
        .unwrap_or_default()
        .trim()
        .to_owned();
    if message.is_empty() {
        return Err(error_response(
            StatusCode::BAD_REQUEST,
            "message is required",
        ));
    }
    let job = state
        .engine
        .steer_or_resume_job(id, &message)
        .await
        .map_err(|error| job_error_response(error, "job_message_failed"))?;
    if request.accept_direction {
        state
            .engine
            .pool()
            .accept_job_direction(id)
            .map_err(|error| job_error_response(error, "job_message_failed"))?;
    }
    let job = get_job_or_error(&state, job.id)?;
    Ok(Json(json!({"ok": true, "job": job})))
}

async fn cancel_job(
    State(state): State<AppState>,
    Path(id): Path<String>,
    body: axum::body::Bytes,
) -> Result<Json<Value>, Response> {
    let id = parse_job_id(&id)?;
    let reason = if body.is_empty() {
        None
    } else {
        serde_json::from_slice::<Value>(&body)
            .ok()
            .and_then(|value| {
                value
                    .get("reason")
                    .and_then(Value::as_str)
                    .map(str::to_owned)
            })
    };
    let job = state
        .engine
        .pool()
        .cancel_job(id, reason.as_deref())
        .map_err(|error| job_error_response(error, "job_cancel_failed"))?;
    Ok(Json(json!({"ok": true, "job": job})))
}

fn parse_job_id(raw: &str) -> Result<i64, Response> {
    raw.parse::<i64>()
        .ok()
        .filter(|id| *id > 0)
        .ok_or_else(|| error_response(StatusCode::BAD_REQUEST, "invalid job id"))
}

fn get_job_or_error(state: &AppState, id: i64) -> Result<HubBotJobRecord, Response> {
    state
        .engine
        .pool()
        .get_job(id)
        .map_err(|error| job_error_response(error, "job_lookup_failed"))?
        .ok_or_else(|| error_response(StatusCode::NOT_FOUND, "job_not_found"))
}

fn job_error_response(error: hubbot_rig::JobsError, fallback: &'static str) -> Response {
    let text = error.to_string();
    if text.contains("not found") {
        error_response(StatusCode::NOT_FOUND, "job_not_found")
    } else if text.contains("not active") || text.contains("must not be empty") {
        error_response(StatusCode::BAD_REQUEST, &text)
    } else if matches!(error, hubbot_rig::JobsError::SteeringUnavailable(_)) {
        // Not an outage: the broker turns any 5xx into "engine unavailable".
        tracing::warn!(error = %error, "job no longer accepts instructions");
        (
            StatusCode::CONFLICT,
            Json(json!({
                "ok": false,
                "error": "job_steering_unavailable",
                "message": "작업이 이미 마무리 중이라 추가 지시를 받을 수 없어요.",
            })),
        )
            .into_response()
    } else {
        tracing::error!(error = %error, fallback);
        error_response(StatusCode::INTERNAL_SERVER_ERROR, fallback)
    }
}

/// Period of the lightweight live pending-inbox reconciler: closes stranded
/// `queued` inbox rows and drains durably `pending` reports (including
/// `awaiting_config` rows after credential recovery) without any restart.
/// Quiet no-op when the inbox has no actionable rows.
const LIVE_RECONCILE_INTERVAL_MS: u64 = 15_000;

/// Spawn the lightweight live reconciler loop. Every tick runs
/// [`HubBotEngine::run_live_reconcile_tick`]: stranded-row reconciliation
/// plus a CAS-claimed drain of the durable pending inbox. Concurrent ticks
/// and the engine's own config-recovery drain triggers coexist safely —
/// the SQLite CAS claim guarantees disjoint claim sets.
fn spawn_live_reconciler(
    engine: Arc<HubBotEngine>,
    mut shutdown_rx: tokio::sync::watch::Receiver<bool>,
) -> tokio::task::JoinHandle<()> {
    tokio::spawn(async move {
        let mut ticker = tokio::time::interval(Duration::from_millis(LIVE_RECONCILE_INTERVAL_MS));
        ticker.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
        loop {
            tokio::select! {
                _ = shutdown_rx.changed() => {
                    if *shutdown_rx.borrow() {
                        break;
                    }
                }
                _ = ticker.tick() => {
                    engine.run_live_reconcile_tick().await;
                }
            }
        }
        tracing::info!("live pending-inbox reconciler loop stopped");
    })
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    tracing_subscriber::fmt()
        .with_env_filter(
            EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| EnvFilter::new("peers_hubbot=info,hubbot_rig=info")),
        )
        .init();

    let env = HubBotRuntimeEnv::from_env()?;
    let broker = Arc::new(BrokerClient::new(&env.broker_url, &env.hub_token)?);
    let engine = Arc::new(
        HubBotEngine::open(broker, &env.db_path, env.max_concurrent_jobs)?
            .with_extended_tools(env.extended_tools)
            .with_proposals(),
    );
    // Opening the engine already settled rows left by the previous process.
    let resumed = engine.resume_recovered_jobs()?;
    if resumed > 0 {
        tracing::warn!(resumed, "resuming interrupted HubBot jobs");
    }

    let routine_interval_ms = routine_interval_ms_from_env();
    let routine_timeout_ms = routine_timeout_ms_from_env();
    engine.configure_routine_scheduler(routine_interval_ms > 0, routine_interval_ms);

    let (shutdown_tx, shutdown_rx) = tokio::sync::watch::channel(false);
    let live_reconciler_task = spawn_live_reconciler(Arc::clone(&engine), shutdown_rx.clone());
    tracing::info!(
        interval_ms = LIVE_RECONCILE_INTERVAL_MS,
        "starting live pending-inbox reconciler loop"
    );
    let scheduler_task = if routine_interval_ms > 0 {
        tracing::info!(
            interval_ms = routine_interval_ms,
            timeout_ms = routine_timeout_ms,
            "starting rust routine scheduler loop"
        );
        Some(spawn_routine_scheduler(
            Arc::clone(&engine),
            routine_interval_ms,
            routine_timeout_ms,
            shutdown_rx,
        ))
    } else {
        tracing::info!("rust routine scheduler loop disabled (interval_ms=0)");
        None
    };

    spawn_card_teller(Arc::clone(&engine));

    let bind_addr: SocketAddr = env.bind_addr;
    let state = AppState::new(engine, env.hub_token);
    let listener = tokio::net::TcpListener::bind(bind_addr).await?;
    tracing::info!(addr = %bind_addr, "peers-hubbot rust sidecar listening");
    let serve_result = axum::serve(listener, build_router(state))
        .with_graceful_shutdown(async move {
            shutdown_signal().await;
            let _ = shutdown_tx.send(true);
        })
        .await;
    if let Some(handle) = scheduler_task {
        let _ = handle.await;
    }
    live_reconciler_task.abort();
    serve_result?;
    tracing::info!("peers-hubbot rust sidecar stopped");
    Ok(())
}

async fn shutdown_signal() {
    #[cfg(unix)]
    {
        let mut terminate =
            match tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()) {
                Ok(signal) => signal,
                Err(error) => {
                    tracing::error!(error = %error, "failed to install SIGTERM handler");
                    return;
                }
            };
        tokio::select! {
            result = tokio::signal::ctrl_c() => {
                if let Err(error) = result {
                    tracing::error!(error = %error, "failed to listen for SIGINT");
                }
            }
            _ = terminate.recv() => {}
        }
    }
    #[cfg(not(unix))]
    {
        if let Err(error) = tokio::signal::ctrl_c().await {
            tracing::error!(error = %error, "failed to listen for SIGINT");
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use hubbot_rig::jobs::HubBotJobKind;
    use serde_json::json;
    use std::collections::HashMap;
    use std::sync::atomic::{AtomicU64, Ordering};
    use std::sync::{Arc, Mutex};
    use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    use tokio::net::TcpListener;
    use tokio::task::JoinHandle;
    use tokio::time::{sleep, timeout};

    const HUB_TOKEN: &str = "router-test-secret";
    const LLM_SECRET: &str = "llm-router-test-secret";

    #[derive(Clone, Debug)]
    struct RecordedRequest {
        method: String,
        path: String,
        headers: HashMap<String, String>,
        body: String,
    }

    #[derive(Clone, Debug)]
    struct MockResponse {
        status: u16,
        body: Value,
        delay: Duration,
    }

    impl MockResponse {
        fn json(body: Value) -> Self {
            Self {
                status: 200,
                body,
                delay: Duration::ZERO,
            }
        }

        fn delayed(body: Value, delay: Duration) -> Self {
            Self {
                status: 200,
                body,
                delay,
            }
        }
    }

    struct MockHttpServer {
        base_url: String,
        requests: Arc<Mutex<Vec<RecordedRequest>>>,
        task: JoinHandle<()>,
    }

    impl MockHttpServer {
        async fn start<F>(handler: F) -> Self
        where
            F: Fn(&RecordedRequest) -> MockResponse + Send + Sync + 'static,
        {
            let listener = TcpListener::bind("127.0.0.1:0").await.expect("bind mock");
            let addr = listener.local_addr().expect("mock addr");
            let requests = Arc::new(Mutex::new(Vec::new()));
            let seen = Arc::clone(&requests);
            let handler = Arc::new(handler);
            let task = tokio::spawn(async move {
                loop {
                    let Ok((mut socket, _)) = listener.accept().await else {
                        continue;
                    };
                    let seen = Arc::clone(&seen);
                    let handler = Arc::clone(&handler);
                    tokio::spawn(async move {
                        let mut buf = vec![0_u8; 16_384];
                        let mut raw = Vec::new();
                        let mut header_end = None;
                        for _ in 0..128 {
                            let read = socket.read(&mut buf).await.expect("read mock request");
                            if read == 0 {
                                break;
                            }
                            raw.extend_from_slice(&buf[..read]);
                            header_end = raw.windows(4).position(|window| window == b"\r\n\r\n");
                            if let Some(end) = header_end {
                                let headers = String::from_utf8_lossy(&raw[..end]);
                                if raw.len() >= end + 4 + content_length(&headers) {
                                    break;
                                }
                            }
                        }
                        let Some(end) = header_end else {
                            return;
                        };
                        let head = String::from_utf8_lossy(&raw[..end]).to_string();
                        let mut lines = head.lines();
                        let request_line = lines.next().unwrap_or_default();
                        let mut parts = request_line.split_whitespace();
                        let method = parts.next().unwrap_or_default().to_string();
                        let path = parts.next().unwrap_or_default().to_string();
                        let mut headers = HashMap::new();
                        for line in lines {
                            if let Some((name, value)) = line.split_once(':') {
                                headers.insert(
                                    name.trim().to_ascii_lowercase(),
                                    value.trim().to_owned(),
                                );
                            }
                        }
                        let len = content_length(&head);
                        let body_start = end + 4;
                        let body = if raw.len() >= body_start + len {
                            String::from_utf8_lossy(&raw[body_start..body_start + len]).to_string()
                        } else {
                            String::new()
                        };
                        let recorded = RecordedRequest {
                            method,
                            path,
                            headers,
                            body,
                        };
                        seen.lock().expect("requests").push(recorded.clone());
                        let response = handler(&recorded);
                        if !response.delay.is_zero() {
                            sleep(response.delay).await;
                        }
                        let body = serde_json::to_string(&response.body).expect("json body");
                        let reason = match response.status {
                            200 => "OK",
                            201 => "Created",
                            400 => "Bad Request",
                            401 => "Unauthorized",
                            404 => "Not Found",
                            500 => "Internal Server Error",
                            _ => "Response",
                        };
                        let raw_response = format!(
                            "HTTP/1.1 {} {}\r\ncontent-type: application/json\r\ncontent-length: {}\r\nconnection: close\r\n\r\n{}",
                            response.status,
                            reason,
                            body.len(),
                            body
                        );
                        let _ = socket.write_all(raw_response.as_bytes()).await;
                    });
                }
            });
            Self {
                base_url: format!("http://{addr}"),
                requests,
                task,
            }
        }

        fn url(&self, path: &str) -> String {
            format!(
                "{}/{}",
                self.base_url.trim_end_matches('/'),
                path.trim_start_matches('/')
            )
        }

        fn requests(&self) -> Vec<RecordedRequest> {
            self.requests.lock().expect("requests").clone()
        }
    }

    impl Drop for MockHttpServer {
        fn drop(&mut self) {
            self.task.abort();
        }
    }

    fn content_length(headers: &str) -> usize {
        headers
            .lines()
            .find_map(|line| {
                let (name, value) = line.split_once(':')?;
                name.eq_ignore_ascii_case("content-length")
                    .then(|| value.trim().parse::<usize>().ok())
                    .flatten()
            })
            .unwrap_or(0)
    }

    struct TestTempDir {
        path: std::path::PathBuf,
    }

    impl TestTempDir {
        fn new() -> Self {
            static NEXT: AtomicU64 = AtomicU64::new(1);
            let unique = format!(
                "peers-hubbot-test-{}-{}-{}",
                std::process::id(),
                SystemTime::now()
                    .duration_since(UNIX_EPOCH)
                    .unwrap_or_default()
                    .as_nanos(),
                NEXT.fetch_add(1, Ordering::Relaxed)
            );
            let path = std::env::temp_dir().join(unique);
            std::fs::create_dir_all(&path).expect("create test tempdir");
            Self { path }
        }
    }

    impl Drop for TestTempDir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.path);
        }
    }

    fn openai_text(text: &str) -> Value {
        json!({
            "id":"chatcmpl-test",
            "object":"chat.completion",
            "created":0,
            "model":"router-model",
            "choices":[{"index":0,"message":{"role":"assistant","content":text},"finish_reason":"stop"}],
            "usage":{"prompt_tokens":1,"completion_tokens":1,"total_tokens":2}
        })
    }

    fn openai_tools(calls: &[(&str, Value)]) -> Value {
        let tool_calls = calls
            .iter()
            .enumerate()
            .map(|(index, (name, args))| {
                json!({
                    "id": format!("call_{index}"),
                    "type":"function",
                    "function":{"name":name,"arguments":args.to_string()}
                })
            })
            .collect::<Vec<_>>();
        json!({
            "id":"chatcmpl-test",
            "object":"chat.completion",
            "created":0,
            "model":"router-model",
            "choices":[{"index":0,"message":{"role":"assistant","content":"","tool_calls":tool_calls},"finish_reason":"tool_calls"}],
            "usage":{"prompt_tokens":1,"completion_tokens":1,"total_tokens":2}
        })
    }

    fn config_json(llm_url: &str) -> Value {
        json!({
            "provider":"openai",
            "auth_type":"api_key",
            "model":"router-model",
            "base_url":llm_url,
            "api_key":LLM_SECRET,
            "decision_mode":"off",
            "voice_call_timeout_ms":30000
        })
    }

    fn broker_context(llm_url: &str) -> Value {
        json!({
            "config": config_json(llm_url),
            "mode":"chat",
            "peers":[],
            "tasks":[],
            "rooms":[],
            "memories":[],
            "skills":[],
            "routines":[],
            "recent_messages":[]
        })
    }

    fn turn_payload(text: &str, llm_url: &str) -> Value {
        json!({
            "sender_id":"human",
            "text":text,
            "message_id":1,
            "voice_call":false,
            "config":config_json(llm_url),
            "mode":"chat",
            "history":[]
        })
    }

    async fn test_state(broker_url: String, db_path: std::path::PathBuf) -> AppState {
        let broker = Arc::new(BrokerClient::new(broker_url, HUB_TOKEN).expect("broker"));
        let engine = Arc::new(HubBotEngine::open(broker, db_path, 3).expect("engine"));
        AppState::new(engine, HUB_TOKEN)
    }

    async fn start_app(state: AppState) -> (String, JoinHandle<()>) {
        let listener = TcpListener::bind("127.0.0.1:0").await.expect("bind app");
        let addr = listener.local_addr().expect("app addr");
        let task = tokio::spawn(async move {
            axum::serve(listener, build_router(state))
                .await
                .expect("serve app");
        });
        (format!("http://{addr}"), task)
    }

    fn client() -> reqwest::Client {
        reqwest::Client::builder()
            .timeout(Duration::from_secs(10))
            .build()
            .expect("reqwest")
    }

    async fn wait_for<F>(mut condition: F, message: &str)
    where
        F: FnMut() -> bool,
    {
        timeout(Duration::from_secs(4), async move {
            loop {
                if condition() {
                    break;
                }
                sleep(Duration::from_millis(15)).await;
            }
        })
        .await
        .unwrap_or_else(|_| panic!("timed out waiting for {message}"));
    }

    #[tokio::test]
    async fn bearer_auth_protects_internal_routes_and_health_is_open() {
        let broker = MockHttpServer::start(|request| {
            if request.path == "/api/hubbot/internal/context" {
                MockResponse::json(json!({"config":{},"peers":[]}))
            } else {
                MockResponse::json(json!({"ok":true}))
            }
        })
        .await;
        let dir = TestTempDir::new();
        let state = test_state(broker.base_url.clone(), dir.path.join("jobs.db")).await;
        let (base, task) = start_app(state).await;
        let http = client();

        let health = http
            .get(format!("{base}/health"))
            .send()
            .await
            .expect("health");
        assert_eq!(health.status(), 200);
        let body: Value = health.json().await.expect("health json");
        assert_eq!(body["ok"], true);
        assert_eq!(body["runtime"], "rust-rig");

        for auth in [None, Some("wrong")] {
            let mut request = http.get(format!("{base}/internal/jobs"));
            if let Some(auth) = auth {
                request = request.bearer_auth(auth);
            }
            let response = request.send().await.expect("internal jobs");
            assert_eq!(response.status(), 401);
        }
        let authorized = http
            .get(format!("{base}/internal/jobs"))
            .bearer_auth(HUB_TOKEN)
            .send()
            .await
            .expect("authorized jobs");
        assert_eq!(authorized.status(), 200);

        let unauthorized_clear = http
            .post(format!("{base}/internal/outreach/clear"))
            .json(&json!({"target_id": "bot-1"}))
            .send()
            .await
            .expect("unauthorized outreach clear");
        assert_eq!(unauthorized_clear.status(), 401);
        let cleared = http
            .post(format!("{base}/internal/outreach/clear"))
            .bearer_auth(HUB_TOKEN)
            .json(&json!({"target_id": "bot-1"}))
            .send()
            .await
            .expect("authorized outreach clear");
        assert_eq!(cleared.status(), 200);
        let cleared_body: Value = cleared.json().await.expect("clear json");
        assert_eq!(cleared_body["ok"], true);
        task.abort();
    }

    /// AppState for the G1-B bot-report router tests: a 60s coalesce window
    /// so no RAM flush timer can fire inside the test window — every
    /// acknowledgement reflects the ingress decision alone.
    async fn bot_report_state(broker_url: String, db_path: std::path::PathBuf) -> AppState {
        let broker = Arc::new(BrokerClient::new(broker_url, HUB_TOKEN).expect("broker"));
        let engine = HubBotEngine::open(broker, db_path, 3)
            .expect("engine")
            .with_report_coalesce_ms(60_000);
        AppState::new(Arc::new(engine), HUB_TOKEN)
    }

    /// One `POST /internal/bot-report` payload. `report_message_id` absent
    /// models the legacy id-less report; `inline_config` embeds the
    /// credentials in the payload (how an authenticated turn reaches the
    /// engine).
    fn bot_report_payload(
        bot_id: &str,
        text: &str,
        report_message_id: Option<i64>,
        inline_config: Option<Value>,
    ) -> Value {
        let mut payload = json!({
            "bot_id": bot_id,
            "bot_name": format!("Bot {bot_id}"),
            "text": text,
            "origin_room_id": "direct:hubbot",
            "origin_room_resolved": true,
        });
        if let Some(report_message_id) = report_message_id {
            payload["report_message_id"] = json!(report_message_id);
        }
        if let Some(config) = inline_config {
            payload["config"] = config;
        }
        payload
    }

    /// G1-B HTTP layer — staged ingress answers 202 `digested: false`, the
    /// duplicate replay of a still-`pending` row answers 202 again, and the
    /// legacy id-less report with a usable broker config keeps the
    /// backward-compatible 200 `digested: true` — through the REAL router
    /// (bearer auth + axum routing + JSON acknowledgement shape).
    #[tokio::test]
    async fn router_bot_report_answers_202_staged_202_duplicate_and_200_legacy() {
        let llm =
            MockHttpServer::start(|_| MockResponse::json(openai_text("보고를 반영했습니다.")))
                .await;
        let llm_url = llm.url("/v1");
        // The broker serves the full digestion config: the engine cache
        // stays empty, so no config transition ever triggers the live drain
        // inside the test window (the 60s coalesce timer never fires either).
        let broker = MockHttpServer::start(move |request| {
            if request.path == "/api/hubbot/internal/context" {
                MockResponse::json(broker_context(&llm_url))
            } else {
                MockResponse::json(json!({"ok": true, "message_id": 9_801}))
            }
        })
        .await;
        let dir = TestTempDir::new();
        let state = bot_report_state(broker.base_url.clone(), dir.path.join("jobs.db")).await;
        let (base, task) = start_app(state).await;
        let http = client();
        let endpoint = format!("{base}/internal/bot-report");

        // Bearer auth still guards the ingestion route.
        let unauthorized = http
            .post(&endpoint)
            .json(&bot_report_payload(
                "bot-http",
                "인증 없는 보고",
                Some(9_101),
                None,
            ))
            .send()
            .await
            .expect("unauthorized bot report");
        assert_eq!(unauthorized.status(), 401);

        // First ingress with a trusted id: durably staged, NOT digested.
        let staged = http
            .post(&endpoint)
            .bearer_auth(HUB_TOKEN)
            .json(&bot_report_payload(
                "bot-http",
                "라우터 202 검증용 최초 보고입니다",
                Some(9_101),
                None,
            ))
            .send()
            .await
            .expect("staged bot report");
        assert_eq!(staged.status(), 202);
        let body: Value = staged.json().await.expect("staged ack json");
        assert_eq!(body["ok"], true);
        assert_eq!(body["accepted"], true);
        assert_eq!(body["staged"], true);
        assert_eq!(body["digested"], false);
        assert_eq!(body["duplicate"], false);
        assert_eq!(body["status"], "pending");

        // Duplicate replay of the still-pending row: 202, never digested.
        let replay = http
            .post(&endpoint)
            .bearer_auth(HUB_TOKEN)
            .json(&bot_report_payload(
                "bot-http",
                "라우터 202 검증용 중복 보고입니다",
                Some(9_101),
                None,
            ))
            .send()
            .await
            .expect("duplicate bot report");
        assert_eq!(replay.status(), 202);
        let replay_body: Value = replay.json().await.expect("duplicate ack json");
        assert_eq!(replay_body["ok"], true);
        assert_eq!(replay_body["accepted"], true);
        assert_eq!(replay_body["staged"], true);
        assert_eq!(replay_body["digested"], false);
        assert_eq!(replay_body["duplicate"], true);
        assert_eq!(replay_body["status"], "pending");

        // Legacy id-less report with a usable config: 200 digested: true.
        let legacy = http
            .post(&endpoint)
            .bearer_auth(HUB_TOKEN)
            .json(&bot_report_payload(
                "bot-http",
                "라우터 200 검증용 id 없는 보고입니다",
                None,
                None,
            ))
            .send()
            .await
            .expect("legacy bot report");
        assert_eq!(legacy.status(), 200);
        let legacy_body: Value = legacy.json().await.expect("legacy ack json");
        assert_eq!(legacy_body["ok"], true);
        assert_eq!(legacy_body["accepted"], true);
        assert_eq!(legacy_body["staged"], false);
        assert_eq!(legacy_body["digested"], true);
        task.abort();
    }

    /// G1-B HTTP layer — with no usable configuration anywhere: an id-less
    /// report (nothing durable to stage) is refused 503
    /// `unstageable_config_absent`, while a trusted-id report is still
    /// durably staged and answered 202 `awaiting_config`.
    #[tokio::test]
    async fn router_bot_report_answers_503_unstageable_and_202_awaiting_config() {
        let broker = MockHttpServer::start(|request| {
            if request.path == "/api/hubbot/internal/context" {
                MockResponse::json(json!({"config": {}, "peers": [], "recent_messages": []}))
            } else {
                MockResponse::json(json!({"ok": true, "message_id": 9_802}))
            }
        })
        .await;
        let dir = TestTempDir::new();
        let state = bot_report_state(broker.base_url.clone(), dir.path.join("jobs.db")).await;
        let (base, task) = start_app(state).await;
        let http = client();
        let endpoint = format!("{base}/internal/bot-report");

        let unstageable = http
            .post(&endpoint)
            .bearer_auth(HUB_TOKEN)
            .json(&bot_report_payload(
                "bot-noconf",
                "설정 없을 때 id 없는 보고입니다",
                None,
                None,
            ))
            .send()
            .await
            .expect("unstageable bot report");
        assert_eq!(unstageable.status(), 503);
        let body: Value = unstageable.json().await.expect("unstageable ack json");
        assert_eq!(body["ok"], false);
        assert_eq!(body["accepted"], false);
        assert_eq!(body["staged"], false);
        assert_eq!(body["digested"], false);
        assert_eq!(body["reason"], "unstageable_config_absent");

        let awaiting = http
            .post(&endpoint)
            .bearer_auth(HUB_TOKEN)
            .json(&bot_report_payload(
                "bot-await",
                "설정 복구 대기용 보고입니다",
                Some(9_201),
                None,
            ))
            .send()
            .await
            .expect("awaiting-config bot report");
        assert_eq!(awaiting.status(), 202);
        let awaiting_body: Value = awaiting.json().await.expect("awaiting ack json");
        assert_eq!(awaiting_body["ok"], true);
        assert_eq!(awaiting_body["accepted"], true);
        assert_eq!(awaiting_body["staged"], true);
        assert_eq!(awaiting_body["digested"], false);
        assert_eq!(awaiting_body["status"], "pending");
        assert_eq!(awaiting_body["reason"], "awaiting_config");
        task.abort();
    }

    /// G1-B HTTP layer — coalesce capacity overflow is an explicit 503
    /// backpressure refusal (never a false `accepted: true`), checked BEFORE
    /// staging so the refused report leaves no durable row.
    #[tokio::test]
    async fn router_bot_report_answers_503_backpressure_on_capacity_overflow() {
        let llm =
            MockHttpServer::start(|_| MockResponse::json(openai_text("보고를 반영했습니다.")))
                .await;
        let llm_url = llm.url("/v1");
        let broker = MockHttpServer::start(move |request| {
            if request.path == "/api/hubbot/internal/context" {
                MockResponse::json(broker_context(&llm_url))
            } else {
                MockResponse::json(json!({"ok": true, "message_id": 9_803}))
            }
        })
        .await;
        let dir = TestTempDir::new();
        let state = bot_report_state(broker.base_url.clone(), dir.path.join("jobs.db")).await;
        let (base, task) = start_app(state).await;
        let http = client();
        let endpoint = format!("{base}/internal/bot-report");

        // Ten distinct trusted ids fill MAX_BUFFERED_PER_BOT for one bot.
        for idx in 1..=10 {
            let buffered = http
                .post(&endpoint)
                .bearer_auth(HUB_TOKEN)
                .json(&bot_report_payload(
                    "bot-load",
                    &format!("라우터 용량 확인 보고 #{idx}"),
                    Some(9_300 + idx),
                    None,
                ))
                .send()
                .await
                .expect("buffered bot report");
            assert_eq!(buffered.status(), 202, "buffered report #{idx}");
        }
        // The eleventh overflows: real 503, nothing staged, nothing accepted.
        let overflow = http
            .post(&endpoint)
            .bearer_auth(HUB_TOKEN)
            .json(&bot_report_payload(
                "bot-load",
                "라우터 용량 초과 보고 #11",
                Some(9_311),
                None,
            ))
            .send()
            .await
            .expect("overflow bot report");
        assert_eq!(overflow.status(), 503);
        let body: Value = overflow.json().await.expect("overflow ack json");
        assert_eq!(body["ok"], false);
        assert_eq!(body["accepted"], false);
        assert_eq!(body["staged"], false);
        assert_eq!(body["digested"], false);
        assert_eq!(body["reason"], "backpressure_capacity");
        task.abort();
    }

    #[tokio::test]
    async fn router_multi_routine_batch_confirmation_creates_both_routines() {
        let llm = MockHttpServer::start(|_| {
            MockResponse::json(openai_tools(&[
                (
                    "create_routine",
                    json!({"title":"아침 점검","prompt":"상태 점검","schedule_kind":"interval","interval_minutes":60}),
                ),
                (
                    "create_routine",
                    json!({"title":"저녁 점검","prompt":"결과 점검","schedule_kind":"interval","interval_minutes":120}),
                ),
            ]))
        })
        .await;
        let llm_url = llm.url("/v1");
        let broker = {
            let llm_url = llm_url.clone();
            MockHttpServer::start(move |request| {
                if request.path == "/api/hubbot/internal/context" {
                    MockResponse::json(broker_context(&llm_url))
                } else if request.method == "POST" && request.path == "/api/hubbot/routines" {
                    MockResponse::json(json!({"ok":true,"id":1}))
                } else {
                    MockResponse::json(json!({"ok":true}))
                }
            })
            .await
        };
        let dir = TestTempDir::new();
        let state = test_state(broker.base_url.clone(), dir.path.join("jobs.db")).await;
        let (base, task) = start_app(state).await;
        let http = client();

        let first = http
            .post(format!("{base}/internal/turn"))
            .bearer_auth(HUB_TOKEN)
            .json(&turn_payload("루틴 두 개를 만들어줘", &llm_url))
            .send()
            .await
            .expect("first turn");
        assert_eq!(first.status(), 200);
        let first_body: Value = first.json().await.expect("first json");
        assert_eq!(first_body["staged"], true);
        assert!(
            first_body["text"]
                .as_str()
                .unwrap_or_default()
                .contains("총 2건 일괄 실행")
        );

        let confirm = http
            .post(format!("{base}/internal/turn"))
            .bearer_auth(HUB_TOKEN)
            .json(&turn_payload("✅ 확인 · 바로 실행", &llm_url))
            .send()
            .await
            .expect("confirm turn");
        assert_eq!(confirm.status(), 200);
        let confirm_body: Value = confirm.json().await.expect("confirm json");
        assert!(
            confirm_body["text"]
                .as_str()
                .unwrap_or_default()
                .contains("실행했습니다. (성공 2건)")
        );
        let requests = broker.requests();
        let routine_posts = requests
            .iter()
            .filter(|request| request.method == "POST" && request.path == "/api/hubbot/routines")
            .count();
        assert_eq!(routine_posts, 2);
        let context_request = requests
            .iter()
            .find(|request| request.path == "/api/hubbot/internal/context")
            .expect("context request recorded");
        assert_eq!(
            context_request.headers.get("authorization"),
            Some(&format!("Bearer {HUB_TOKEN}"))
        );
        task.abort();
    }

    #[tokio::test]
    async fn router_background_job_posts_completion_report() {
        // Far longer than a turn takes, also on a busy machine.
        let job_takes = Duration::from_secs(2);
        let llm = MockHttpServer::start(move |request| {
            if request.body.contains("UNIQUE_BACKGROUND_PROMPT") {
                MockResponse::delayed(openai_text("조사 완료 결과"), job_takes)
            } else if request.body.contains("도구 실행 결과") {
                MockResponse::json(openai_text("백그라운드에 맡겼습니다"))
            } else {
                MockResponse::json(openai_tools(&[(
                    "start_background_job",
                    json!({"title":"백그라운드 조사","prompt":"UNIQUE_BACKGROUND_PROMPT"}),
                )]))
            }
        })
        .await;
        let llm_url = llm.url("/v1");
        let broker = {
            let llm_url = llm_url.clone();
            MockHttpServer::start(move |request| {
                if request.path == "/api/hubbot/internal/context" {
                    MockResponse::json(broker_context(&llm_url))
                } else if request.path == "/api/hubbot/internal/post" {
                    MockResponse::json(json!({"ok":true,"message_id":42}))
                } else {
                    MockResponse::json(json!({"ok":true}))
                }
            })
            .await
        };
        let dir = TestTempDir::new();
        let state = test_state(broker.base_url.clone(), dir.path.join("jobs.db")).await;
        let (base, task) = start_app(state).await;
        let http = client();
        let started = Instant::now();
        let response = http
            .post(format!("{base}/internal/turn"))
            .bearer_auth(HUB_TOKEN)
            .json(&turn_payload(
                "오래 걸리는 조사를 백그라운드로 해줘",
                &llm_url,
            ))
            .send()
            .await
            .expect("turn response");
        assert_eq!(response.status(), 200);
        // The turn does not wait for the job.
        assert!(started.elapsed() < job_takes);
        let body: Value = response.json().await.expect("turn json");
        assert!(body["job_id"].as_i64().unwrap_or_default() > 0);

        wait_for(
            || {
                broker.requests().iter().any(|request| {
                    request.method == "POST"
                        && request.path == "/api/hubbot/internal/post"
                        && request.body.contains("조사 완료 결과")
                })
            },
            "background completion report",
        )
        .await;
        task.abort();
    }

    #[tokio::test]
    async fn refused_steering_is_a_conflict_not_an_engine_outage() {
        let response = job_error_response(
            hubbot_rig::JobsError::SteeringUnavailable("job 1 steering channel is closed".into()),
            "job_message_failed",
        );
        assert_eq!(response.status(), StatusCode::CONFLICT);
        let body = axum::body::to_bytes(response.into_body(), 4096)
            .await
            .expect("body");
        let body: Value = serde_json::from_slice(&body).expect("json");
        assert_eq!(body["error"], "job_steering_unavailable");
        assert!(
            body["message"]
                .as_str()
                .is_some_and(|text| !text.is_empty())
        );
    }

    #[tokio::test]
    async fn router_batch_report_steering_and_cancel_job() {
        let llm = MockHttpServer::start(|request| {
            if request.body.contains("cancel me") {
                return MockResponse::delayed(
                    openai_text("절대 늦게 끝남"),
                    Duration::from_secs(5),
                );
            }
            if request.body.contains("steerable work") {
                if request.body.contains("작업 중 추가 지시")
                    && request.body.contains("도구 실행 결과")
                {
                    return MockResponse::json(openai_text("조향 반영 완료"));
                }
                return MockResponse::delayed(
                    openai_tools(&[("list_background_jobs", json!({"limit":5}))]),
                    Duration::from_millis(120),
                );
            }
            if request.body.contains("batch one") {
                return MockResponse::json(openai_text("batch one done"));
            }
            if request.body.contains("batch two") {
                return MockResponse::json(openai_text("batch two done"));
            }
            MockResponse::json(openai_text("done"))
        })
        .await;
        let llm_url = llm.url("/v1");
        let broker = {
            let llm_url = llm_url.clone();
            MockHttpServer::start(move |request| {
                if request.path == "/api/hubbot/internal/context" {
                    MockResponse::json(broker_context(&llm_url))
                } else if request.path == "/api/hubbot/internal/post" {
                    MockResponse::json(json!({"ok":true,"message_id":77}))
                } else {
                    MockResponse::json(json!({"ok":true}))
                }
            })
            .await
        };
        let dir = TestTempDir::new();
        let state = test_state(broker.base_url.clone(), dir.path.join("jobs.db")).await;
        let (base, task) = start_app(state).await;
        let http = client();

        for prompt in ["batch one", "batch two"] {
            let response = http
                .post(format!("{base}/internal/jobs"))
                .bearer_auth(HUB_TOKEN)
                .json(&json!({"title":prompt,"prompt":prompt,"batch_id":"batch-it"}))
                .send()
                .await
                .expect("create batch job");
            assert_eq!(response.status(), 200);
        }
        wait_for(
            || {
                broker
                    .requests()
                    .iter()
                    .filter(|request| {
                        request.method == "POST"
                            && request.path == "/api/hubbot/internal/post"
                            && request.body.contains("배치 작업 보고")
                    })
                    .count()
                    == 1
            },
            "coalesced batch report",
        )
        .await;

        let steer = http
            .post(format!("{base}/internal/jobs"))
            .bearer_auth(HUB_TOKEN)
            .json(&json!({"title":"steerable","prompt":"steerable work"}))
            .send()
            .await
            .expect("create steer job");
        let steer_body: Value = steer.json().await.expect("steer job json");
        let steer_id = steer_body["job"]["id"].as_i64().expect("steer id");
        let message = http
            .post(format!("{base}/internal/jobs/{steer_id}/message"))
            .bearer_auth(HUB_TOKEN)
            .json(&json!({"message":"방향을 바꿔주세요"}))
            .send()
            .await
            .expect("steer response");
        assert_eq!(message.status(), 200);
        wait_for(
            || {
                llm.requests().iter().any(|request| {
                    request.body.contains("작업 중 추가 지시")
                        && request.body.contains("방향을 바꿔주세요")
                })
            },
            "steering injection",
        )
        .await;

        let cancel_create = http
            .post(format!("{base}/internal/jobs"))
            .bearer_auth(HUB_TOKEN)
            .json(&json!({"title":"cancel","prompt":"cancel me"}))
            .send()
            .await
            .expect("create cancel job");
        let cancel_body: Value = cancel_create.json().await.expect("cancel job json");
        let cancel_id = cancel_body["job"]["id"].as_i64().expect("cancel id");
        let cancel = http
            .post(format!("{base}/internal/jobs/{cancel_id}/cancel"))
            .bearer_auth(HUB_TOKEN)
            .json(&json!({"reason":"test cancel"}))
            .send()
            .await
            .expect("cancel response");
        assert_eq!(cancel.status(), 200);
        let cancel_json: Value = cancel.json().await.expect("cancel json");
        assert_eq!(cancel_json["job"]["status"], "cancelled");
        task.abort();
    }

    #[tokio::test]
    async fn router_cancels_slow_read_only_turn_and_answers_new_message() {
        let llm = MockHttpServer::start(|request| {
            if request.body.contains("두 번째 질문") {
                MockResponse::json(openai_text("두 번째 즉시 답변"))
            } else if request.body.contains("첫 느린 작업")
                && request.body.contains("도구 실행 결과")
            {
                MockResponse::json(openai_text("첫 작업 완료"))
            } else if request.body.contains("첫 느린 작업") {
                MockResponse::json(openai_tools(&[("list_tasks", json!({"limit":5}))]))
            } else {
                MockResponse::json(openai_text("기본 응답"))
            }
        })
        .await;
        let llm_url = llm.url("/v1");
        let broker = {
            let llm_url = llm_url.clone();
            MockHttpServer::start(move |request| {
                if request.path == "/api/hubbot/internal/context" {
                    MockResponse::json(broker_context(&llm_url))
                } else if request.method == "GET"
                    && request.path.split('?').next() == Some("/api/tasks")
                {
                    MockResponse::delayed(
                        json!({"tasks":[],"counts":{},"auto_task_enabled":false}),
                        Duration::from_millis(700),
                    )
                } else if request.path == "/api/hubbot/internal/post" {
                    MockResponse::json(json!({"ok":true,"message_id":88}))
                } else {
                    MockResponse::json(json!({"ok":true}))
                }
            })
            .await
        };
        let dir = TestTempDir::new();
        let state = test_state(broker.base_url.clone(), dir.path.join("jobs.db")).await;
        let engine = Arc::clone(&state.engine);
        let (base, task) = start_app(state).await;
        let http = client();

        let first_http = http.clone();
        let first_base = base.clone();
        let first_llm_url = llm_url.clone();
        let first_task = tokio::spawn(async move {
            first_http
                .post(format!("{first_base}/internal/turn"))
                .bearer_auth(HUB_TOKEN)
                .json(&turn_payload("첫 느린 작업", &first_llm_url))
                .send()
                .await
        });

        wait_for(
            || {
                broker.requests().iter().any(|request| {
                    request.method == "GET" && request.path.split('?').next() == Some("/api/tasks")
                })
            },
            "first turn to enter tool execution",
        )
        .await;

        let started = Instant::now();
        let second = http
            .post(format!("{base}/internal/turn"))
            .bearer_auth(HUB_TOKEN)
            .json(&turn_payload("두 번째 질문", &llm_url))
            .send()
            .await
            .expect("second response");
        let elapsed = started.elapsed();
        assert_eq!(second.status(), 200);
        let second_body: Value = second.json().await.expect("second json");
        assert_eq!(second_body["text"], "두 번째 즉시 답변");
        assert!(
            elapsed < Duration::from_millis(650),
            "second turn blocked for {elapsed:?}"
        );

        // A slow read-only lookup never enters the work phase, so the rapid
        // follow-up must cancel the first turn cleanly: no detached job, no
        // competing background completion report.
        let first = first_task
            .await
            .expect("first join")
            .expect("first response");
        assert_eq!(first.status(), 200);
        let first_body: Value = first.json().await.expect("first json");
        assert_eq!(first_body["ok"], true, "cancelled turn ack: {first_body}");
        assert_eq!(
            first_body["detached"], false,
            "read-only turn must be cancelled, not detached: {first_body}"
        );
        // Give the cancelled 700ms tool call ample time to wrongly finish.
        sleep(Duration::from_millis(900)).await;
        assert!(
            !broker.requests().iter().any(|request| {
                request.method == "POST"
                    && request.path == "/api/hubbot/internal/post"
                    && request.body.contains("첫 작업 완료")
            }),
            "cancelled read-only turn must not post a completion report"
        );
        let detached_jobs = engine
            .pool()
            .list_jobs(None, 100)
            .expect("list jobs")
            .into_iter()
            .filter(|job| job.kind == HubBotJobKind::DetachedTurn)
            .count();
        assert_eq!(
            detached_jobs, 0,
            "rapid follow-up must not detach a read-only turn"
        );
        task.abort();
    }

    #[tokio::test]
    async fn router_routine_run_requires_auth_executes_and_tracks_job() {
        let llm =
            MockHttpServer::start(|_| MockResponse::json(openai_text("라우터 루틴 보고 완료.")))
                .await;
        let llm_url = llm.url("/v1");
        let broker = {
            let llm_url = llm_url.clone();
            MockHttpServer::start(move |request| {
                if request.path == "/api/hubbot/internal/context" {
                    MockResponse::json(broker_context(&llm_url))
                } else if request.path == "/api/hubbot/internal/post" {
                    MockResponse::json(json!({"ok": true, "message_id": 912}))
                } else {
                    MockResponse::json(json!({"ok": true}))
                }
            })
            .await
        };
        let dir = TestTempDir::new();
        let state = test_state(broker.base_url.clone(), dir.path.join("jobs.db")).await;
        let (base, task) = start_app(state).await;
        let http = client();

        let payload = json!({
            "routine": {
                "id": 11,
                "title": "아침 점검",
                "prompt": "현재 상태 보고",
                "notify_policy": "changes_only",
                "allow_bot_outreach": false
            },
            "trigger": "manual",
            "config": {
                "provider": "openai",
                "auth_type": "api_key",
                "model": "test-model",
                "base_url": llm_url,
                "api_key": "test-secret",
                "decision_mode": "off"
            },
            "timeout_ms": 60000
        });

        let unauth = http
            .post(format!("{base}/internal/routine-run"))
            .json(&payload)
            .send()
            .await
            .expect("unauth routine-run");
        assert_eq!(unauth.status(), 401);

        let response = http
            .post(format!("{base}/internal/routine-run"))
            .bearer_auth(HUB_TOKEN)
            .json(&payload)
            .send()
            .await
            .expect("routine-run");
        assert_eq!(response.status(), 200);
        let body: Value = response.json().await.expect("routine-run json");
        assert_eq!(body["ok"], true, "{body}");
        assert_eq!(body["started"], true, "{body}");
        assert_eq!(body["posted"], true, "{body}");
        assert_eq!(body["notified"], true, "{body}");
        assert_eq!(body["status"], "ok", "{body}");
        let job_id = body["job_id"].as_i64().expect("job_id");

        let jobs_resp = http
            .get(format!("{base}/internal/jobs"))
            .bearer_auth(HUB_TOKEN)
            .send()
            .await
            .expect("list jobs");
        assert_eq!(jobs_resp.status(), 200);
        let jobs_body: Value = jobs_resp.json().await.expect("jobs json");
        let routine_job = jobs_body["jobs"]
            .as_array()
            .expect("jobs array")
            .iter()
            .find(|job| job["id"].as_i64() == Some(job_id))
            .expect("routine job in /internal/jobs");
        assert_eq!(routine_job["kind"], "routine");
        assert_eq!(routine_job["status"], "completed");
        assert_eq!(routine_job["reply_message_id"], 912);
        task.abort();
    }

    #[test]
    fn routine_scheduler_env_parsers_clamp_safely() {
        assert_eq!(parse_routine_interval_ms(None), 30_000);
        assert_eq!(parse_routine_interval_ms(Some("")), 30_000);
        assert_eq!(parse_routine_interval_ms(Some("invalid")), 30_000);
        assert_eq!(parse_routine_interval_ms(Some("0")), 0);
        assert_eq!(parse_routine_interval_ms(Some("250")), 1_000);
        assert_eq!(parse_routine_interval_ms(Some("15000")), 15_000);
        // Gate 1 r1 Fix #2: max interval clamped to 60_000ms (< 90_000ms stale threshold).
        assert_eq!(parse_routine_interval_ms(Some("120000")), 60_000);
        assert_eq!(parse_routine_interval_ms(Some("3600000")), 60_000);

        assert_eq!(parse_routine_timeout_ms(None), 300_000);
        assert_eq!(parse_routine_timeout_ms(Some("5000")), 30_000);
        assert_eq!(parse_routine_timeout_ms(Some("120000")), 120_000);
        assert_eq!(parse_routine_timeout_ms(Some("999999")), 600_000);
    }

    #[tokio::test]
    async fn health_reports_routine_scheduler_stats_after_tick() {
        let llm =
            MockHttpServer::start(|_| MockResponse::json(openai_text("정기 점검 보고"))).await;
        let llm_url = llm.url("/v1");
        let broker_llm_url = llm_url.clone();
        let claim_seq = Arc::new(AtomicU64::new(0));
        let broker_claim_seq = Arc::clone(&claim_seq);
        let broker = MockHttpServer::start(move |request| {
            match (request.method.as_str(), request.path.as_str()) {
                ("POST", "/api/hubbot/internal/routines/claim-due") => {
                    let first_claim = broker_claim_seq.fetch_add(1, Ordering::Relaxed) == 0;
                    let routines = if first_claim {
                        json!([{
                            "id": 31,
                            "title": "헬스 스케줄 루틴",
                            "prompt": "점검",
                            "notify_policy": "changes_only",
                            "allow_bot_outreach": false
                        }])
                    } else {
                        json!([])
                    };
                    let claim_tokens = if first_claim {
                        json!({"31": "claim-token-31"})
                    } else {
                        json!({})
                    };
                    MockResponse::json(json!({
                        "ok": true,
                        "mode": "autonomous",
                        "routines": routines,
                        "claim_tokens": claim_tokens,
                        "config": config_json(&broker_llm_url),
                    }))
                }
                ("GET", "/api/hubbot/internal/context") => {
                    MockResponse::json(broker_context(&broker_llm_url))
                }
                ("POST", "/api/hubbot/internal/post") => {
                    MockResponse::json(json!({"ok": true, "message_id": 991}))
                }
                ("POST", "/api/hubbot/internal/routines/31/record-run") => MockResponse::json(
                    json!({"ok": true, "routine": {"id": 31}, "run": {"status": "ok"}}),
                ),
                _ => MockResponse::json(json!({"ok": true})),
            }
        })
        .await;

        let dir = TestTempDir::new();
        let state = test_state(broker.base_url.clone(), dir.path.join("jobs.db")).await;
        state.engine.configure_routine_scheduler(true, 30_000);
        let executed = state.engine.run_routine_scheduler_tick(2, 60_000).await;
        assert_eq!(executed, 1);

        let (base, task) = start_app(state).await;
        let http = client();
        let health: Value = http
            .get(format!("{base}/health"))
            .send()
            .await
            .expect("health")
            .json()
            .await
            .expect("health json");
        assert_eq!(health["routine_scheduler"]["enabled"], true);
        assert_eq!(health["routine_scheduler"]["interval_ms"], 30_000);
        assert_eq!(health["routine_scheduler"]["ticks"], 1);
        assert_eq!(health["routine_scheduler"]["runs_executed"], 1);
        assert!(health["routine_scheduler"]["last_tick_at"].is_string());
        assert!(health["routine_scheduler"]["last_error"].is_null());
        task.abort();
    }

    #[tokio::test(flavor = "multi_thread", worker_threads = 4)]
    async fn spawn_routine_scheduler_renews_leases_independently_while_routine_runs() {
        let llm = MockHttpServer::start(|_| MockResponse::json(openai_text("긴 루틴 완료"))).await;
        let llm_url = llm.url("/v1");
        let heartbeat_count = Arc::new(AtomicU64::new(0));
        let context_count = Arc::new(AtomicU64::new(0));
        let claim_count = Arc::new(AtomicU64::new(0));
        let record_run_count = Arc::new(AtomicU64::new(0));
        let records_before_shutdown = Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let records_after_shutdown = Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let shutdown_signaled = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let renew_tokens_seen = Arc::new(std::sync::Mutex::new(Vec::<String>::new()));
        let (context_release_tx, context_release_rx) = tokio::sync::watch::channel(false);
        let broker = {
            let llm_url = llm_url.clone();
            let heartbeat_count = Arc::clone(&heartbeat_count);
            let context_count = Arc::clone(&context_count);
            let claim_count = Arc::clone(&claim_count);
            let record_run_count = Arc::clone(&record_run_count);
            let records_before_shutdown = Arc::clone(&records_before_shutdown);
            let records_after_shutdown = Arc::clone(&records_after_shutdown);
            let shutdown_signaled = Arc::clone(&shutdown_signaled);
            let renew_tokens_seen = Arc::clone(&renew_tokens_seen);
            let context_release_rx = context_release_rx.clone();
            MockHttpServer::start(move |request| {
                match (request.method.as_str(), request.path.as_str()) {
                    ("POST", "/api/hubbot/internal/routines/claim-due") => {
                        let body: Value =
                            serde_json::from_str(&request.body).unwrap_or_else(|_| json!({}));
                        if body["max_concurrency"].as_u64() == Some(0) {
                            heartbeat_count.fetch_add(1, Ordering::Relaxed);
                            if let Some(tokens) = body["renew_claim_tokens"].as_array() {
                                let mut seen = renew_tokens_seen.lock().expect("renew tokens lock");
                                for token in tokens {
                                    if let Some(token) = token.as_str() {
                                        seen.push(token.to_string());
                                    }
                                }
                            }
                            return MockResponse::json(json!({
                                "ok": true,
                                "mode": "autonomous",
                                "routines": [],
                                "claim_tokens": {},
                                "config": config_json(&llm_url),
                            }));
                        }
                        let first = claim_count.fetch_add(1, Ordering::Relaxed) == 0;
                        let routines = if first {
                            json!([{
                                "id": 61,
                                "title": "장기 실행 루틴",
                                "prompt": "천천히 점검",
                                "notify_policy": "changes_only",
                                "allow_bot_outreach": false
                            }])
                        } else {
                            json!([])
                        };
                        let claim_tokens = if first {
                            json!({"61": "claim-token-61"})
                        } else {
                            json!({})
                        };
                        MockResponse::json(json!({
                            "ok": true,
                            "mode": "autonomous",
                            "routines": routines,
                            "claim_tokens": claim_tokens,
                            "config": config_json(&llm_url),
                        }))
                    }
                    ("GET", "/api/hubbot/internal/context") => {
                        context_count.fetch_add(1, Ordering::Relaxed);
                        let mut release_rx = context_release_rx.clone();
                        tokio::task::block_in_place(|| {
                            tokio::runtime::Handle::current().block_on(async {
                                while !*release_rx.borrow() {
                                    if release_rx.changed().await.is_err() {
                                        break;
                                    }
                                }
                            });
                        });
                        MockResponse::json(broker_context(&llm_url))
                    }
                    ("POST", "/api/hubbot/internal/post") => {
                        MockResponse::json(json!({"ok": true, "message_id": 961}))
                    }
                    ("POST", "/api/hubbot/internal/routines/61/record-run") => {
                        record_run_count.fetch_add(1, Ordering::Relaxed);
                        if shutdown_signaled.load(Ordering::SeqCst) {
                            records_after_shutdown.fetch_add(1, Ordering::SeqCst);
                        } else {
                            records_before_shutdown.fetch_add(1, Ordering::SeqCst);
                        }
                        MockResponse::json(
                            json!({"ok": true, "routine": {"id": 61}, "run": {"status": "ok"}}),
                        )
                    }
                    _ => MockResponse::json(json!({"ok": true})),
                }
            })
            .await
        };
        let dir = TestTempDir::new();
        let state = test_state(broker.base_url.clone(), dir.path.join("jobs.db")).await;
        let (shutdown_tx, shutdown_rx) = tokio::sync::watch::channel(false);
        let handle = spawn_routine_scheduler(Arc::clone(&state.engine), 1_000, 60_000, shutdown_rx);

        wait_for(
            || {
                context_count.load(Ordering::Relaxed) >= 1
                    && renew_tokens_seen
                        .lock()
                        .expect("renew tokens lock")
                        .iter()
                        .any(|token| token == "claim-token-61")
            },
            "mock context gate to be entered and renewal heartbeat to carry claim-token-61",
        )
        .await;
        assert_eq!(
            record_run_count.load(Ordering::Relaxed),
            0,
            "routine 61 must still be blocked on the mock context gate"
        );

        let _ = shutdown_tx.send(true);
        timeout(Duration::from_secs(5), shutdown_tx.closed())
            .await
            .expect("shutdown watcher should drop receiver after cancel()");
        assert_eq!(
            record_run_count.load(Ordering::Relaxed),
            0,
            "routine 61 must remain blocked until cancellation is acknowledged"
        );
        shutdown_signaled.store(true, Ordering::SeqCst);
        context_release_tx
            .send(true)
            .expect("mock context gate receiver is alive");

        timeout(Duration::from_secs(6), handle)
            .await
            .expect("scheduler shuts down after in-flight routine records cleanly")
            .expect("scheduler task joins");

        assert!(
            heartbeat_count.load(Ordering::Relaxed) >= 2,
            "lease heartbeat must not be starved by a running routine"
        );
        assert_eq!(
            records_before_shutdown.load(Ordering::SeqCst),
            0,
            "no record-run may arrive before shutdown is signaled"
        );
        assert_eq!(
            records_after_shutdown.load(Ordering::SeqCst),
            1,
            "exactly one record-run must arrive after shutdown is signaled"
        );
        assert_eq!(
            record_run_count.load(Ordering::Relaxed),
            1,
            "exactly one record-run must occur for routine 61"
        );
        assert_eq!(
            claim_count.load(Ordering::Relaxed),
            1,
            "shutdown must prevent claiming another routine after the in-flight one"
        );
        let seen_tokens = renew_tokens_seen.lock().expect("renew tokens lock");
        assert!(
            seen_tokens.iter().any(|token| token == "claim-token-61"),
            "a renewal heartbeat must carry routine 61's claim token while it executes: {seen_tokens:?}"
        );
    }

    #[tokio::test]
    async fn internal_config_sync_requires_bearer_and_enforces_revocation_fence() {
        let dir = TestTempDir::new();
        let state = test_state("http://127.0.0.1:9".to_owned(), dir.path.join("jobs.db")).await;
        let (base, task) = start_app(state).await;
        let http = client();

        let payload = json!({
            "config": {
                "provider": "openai",
                "model": "gpt-4o-mini",
                "base_url": "http://127.0.0.1:9999/v1",
                "api_key": "sk-push-sync-test"
            }
        });

        let unauth = http
            .post(format!("{base}/internal/config"))
            .json(&payload)
            .send()
            .await
            .expect("unauth request");
        assert_eq!(unauth.status(), reqwest::StatusCode::UNAUTHORIZED);

        let authed = http
            .post(format!("{base}/internal/config"))
            .bearer_auth(HUB_TOKEN)
            .json(&payload)
            .send()
            .await
            .expect("authed request");
        assert_eq!(authed.status(), reqwest::StatusCode::OK);
        let body: Value = authed.json().await.expect("authed json");
        assert_eq!(body["ok"], json!(true));
        assert_eq!(body["usable"], json!(true));

        let revoked_payload = json!({
            "config": {
                "provider": "none",
                "model": "",
                "base_url": "",
                "api_key": ""
            }
        });
        let revoked = http
            .post(format!("{base}/internal/config"))
            .bearer_auth(HUB_TOKEN)
            .json(&revoked_payload)
            .send()
            .await
            .expect("revoked request");
        assert_eq!(revoked.status(), reqwest::StatusCode::OK);
        let revoked_body: Value = revoked.json().await.expect("revoked json");
        assert_eq!(revoked_body["ok"], json!(true));
        assert_eq!(revoked_body["usable"], json!(false));
        task.abort();
    }

    #[tokio::test]
    async fn internal_bot_report_status_requires_bearer_and_reports_found_vs_not_found() {
        let dir = TestTempDir::new();
        let state = test_state("http://127.0.0.1:9".to_owned(), dir.path.join("jobs.db")).await;
        let (base, task) = start_app(state).await;
        let http = client();

        // Unauthenticated status probe must be rejected (401).
        let unauth = http
            .get(format!("{base}/internal/bot-report/4242/status"))
            .send()
            .await
            .expect("unauth status request");
        assert_eq!(unauth.status(), reqwest::StatusCode::UNAUTHORIZED);

        // Unknown message id -> confirmed not_found (found: false).
        let missing = http
            .get(format!("{base}/internal/bot-report/4242/status"))
            .bearer_auth(HUB_TOKEN)
            .send()
            .await
            .expect("missing status request");
        assert_eq!(missing.status(), reqwest::StatusCode::OK);
        let missing_body: Value = missing.json().await.expect("missing json");
        assert_eq!(missing_body["ok"], json!(true));
        assert_eq!(missing_body["found"], json!(false));
        assert_eq!(missing_body["status"], json!("not_found"));

        // Stage a report via POST /internal/bot-report (no LLM configured -> pending),
        // then confirm GET /internal/bot-report/4242/status reports found=true, status=pending.
        let stage = http
            .post(format!("{base}/internal/bot-report"))
            .bearer_auth(HUB_TOKEN)
            .json(&json!({
                "bot_id": "bot-status-probe",
                "bot_name": "StatusBot",
                "text": "probe durable status",
                "attachments": [],
                "report_message_id": 4242,
                "room_id": "direct:bot-status-probe"
            }))
            .send()
            .await
            .expect("stage report");
        assert_eq!(stage.status(), reqwest::StatusCode::ACCEPTED);

        let found = http
            .get(format!("{base}/internal/bot-report/4242/status"))
            .bearer_auth(HUB_TOKEN)
            .send()
            .await
            .expect("found status request");
        assert_eq!(found.status(), reqwest::StatusCode::OK);
        let found_body: Value = found.json().await.expect("found json");
        assert_eq!(found_body["ok"], json!(true));
        assert_eq!(found_body["found"], json!(true));
        assert_eq!(found_body["report_message_id"], json!(4242));
        assert_eq!(found_body["status"], json!("pending"));
        task.abort();
    }

    #[tokio::test]
    async fn internal_act_by_rule_returns_structured_rule_execution_status() {
        let dir = TestTempDir::new();
        let broker = MockHttpServer::start(|request| match (request.method.as_str(), request.path.as_str()) {
            ("GET", "/api/hubbot/internal/context") => MockResponse::json(json!({
                "config": {},
                "rooms": [],
                "ask_rules": [],
                "peers": [
                    {"id": "human", "alias": "대표", "role": "human", "status": "online"},
                    {"id": "bot-1", "alias": "알파", "kind": "openbot", "role": "openbot", "status": "online"},
                ],
            })),
            _ => MockResponse::json(json!({"ok": true})),
        })
        .await;
        let state = test_state(broker.base_url.clone(), dir.path.join("jobs.db")).await;
        let (base, task) = start_app(state).await;
        let http = client();

        // 1. Missing/invalid approval_decision -> ok:false + rule_execution_status:not_run.
        let invalid = http
            .post(format!("{base}/internal/act-by-rule"))
            .bearer_auth(HUB_TOKEN)
            .json(&json!({
                "sender_id": "dashboard",
                "text": "✅ [승인 완료 #1]",
                "mode": "chat",
                "scope_room_id": "direct:hubbot"
            }))
            .send()
            .await
            .expect("invalid act-by-rule");
        assert_eq!(invalid.status(), reqwest::StatusCode::OK);
        let invalid_body: Value = invalid.json().await.expect("invalid json");
        assert_eq!(invalid_body["ok"], json!(false));
        assert_eq!(invalid_body["rule_execution_status"], json!("not_run"));

        // 2. Disabled rule / missing binding (`still_stands` fails) -> ok:true + rule_execution_status:not_run.
        let not_standing = http
            .post(format!("{base}/internal/act-by-rule"))
            .bearer_auth(HUB_TOKEN)
            .json(&json!({
                "sender_id": "dashboard",
                "text": "✅ [승인 완료 #99]",
                "mode": "chat",
                "scope_room_id": "direct:hubbot",
                "approval_decision": {
                    "id": 99,
                    "approved": true,
                    "by_rule": 5,
                    "options": []
                }
            }))
            .send()
            .await
            .expect("still_stands fail act-by-rule");
        assert_eq!(not_standing.status(), reqwest::StatusCode::OK);
        let body: Value = not_standing.json().await.expect("not_standing json");
        assert_eq!(body["ok"], json!(true));
        assert_eq!(body["rule_execution_status"], json!("not_run"));
        task.abort();
    }
}
