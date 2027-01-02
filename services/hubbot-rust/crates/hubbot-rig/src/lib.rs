#![forbid(unsafe_code)]
//! Core runtime primitives for the Rust HubBot sidecar.
//!
//! This crate is additive infrastructure: it talks to the existing local Bun
//! broker, but does not replace or alter that broker by itself.

pub mod activation_gate;
pub mod approval_policy;
pub mod approval_rules;
pub(crate) mod approved_work;
pub(crate) mod ask_rules;
pub(crate) mod autonomy;
pub(crate) mod bot_identity;
pub mod broker_client;
pub mod compaction;
mod company;
pub mod config;
pub mod decision;
pub mod deferred_queue;
pub mod engine;
pub mod guidelines;
pub mod handoff;
pub mod job_progress;
pub mod jobs;
pub mod live_turn;
pub mod llm;
mod long_replies;
pub mod mention_boundary;
pub(crate) mod new_work;
pub mod on_approve;
pub mod operator_manual;
pub mod org_case;
pub mod org_review;
pub mod owed_answers;
pub(crate) mod pending_cards;
pub mod person_questions;
pub mod redact;
pub mod request_thread;
pub mod same_request;
pub mod schedule_followups;
pub mod skills;
pub mod task_status_check;
pub mod task_watch;
pub mod tool_journal;
pub mod tools;
pub mod verified_deploy;
mod working_notes;

pub use approval_rules::RuleForRequestResponse;
pub use broker_client::{BrokerClient, BrokerContext, BrokerError, LedgerSearchQuery};
pub use compaction::{
    TokenCompactionConfig, TokenCompactionOutcome, TokenCompactionPlan, adjust_safe_cut_index,
    apply_token_compaction, build_pi_compaction_summary, estimate_message_tokens,
    estimate_messages_tokens, extract_key_entities, plan_token_compaction, token_compaction_needed,
    try_llm_compaction_summary,
};
pub use config::{HubBotConfig, HubBotRuntimeEnv};
pub use decision::{DecisionFactPlan, build_decision_fact_snapshot, classify_fact_prefetch};
pub use deferred_queue::{
    DRAINED_RETENTION_MS, DeferredQueueError, DeferredReport, DeferredReportQueue,
    MAX_PENDING_PER_ROOM, format_drained_queue_message, is_urgent_report_bypass,
};
pub use engine::{
    AnsweredApprovalRequest, BotReportInput, EngineError, HubBotEngine, HubBotTurnRequest,
    HubBotTurnResponse, PendingBatch, RuleExecutionStatus, RuleForRequestRequest,
    SameRequestsRequest, ScheduleFollowupsRequest, ScopeCompactionStats, TaskStatusCheckRequest,
    VerifiedDeployRequest, WatchdogTriageRequest, WatchdogTriageResponse, is_cancel_text,
    is_confirm_text, parse_job_status, strip_trailing_choice_blocks,
};
pub use guidelines::{
    DefaultGuideline, HUBBOT_CORE_OPS_PRINCIPLES, HUBBOT_DEFAULT_GUIDELINES, PeerPromptSections,
    SystemPromptInput, build_default_operating_guidelines_prompt, build_hubbot_core_ops_prompt,
    build_system_prompt, sanitize_voice_reply,
};
pub use handoff::{
    AutoHandoffState, HandoffPacket, build_handoff_packet, compaction_saturation_triggered,
    round_exhaustion_triggered, unfinished_working_plan_steps,
};
pub use jobs::{
    HubBotCompactionInput, HubBotCompactionRecord, HubBotHandoffInput, HubBotHandoffRecord,
    HubBotJobInput, HubBotJobRecord, HubBotJobStatus, JobExecutionOutcome, JobExecutionResult,
    JobsError, PendingReportDeliveryStatus, WorkSessionPool,
};
pub use llm::{
    HubBotLlmClient, LlmMessage, LlmToolCall, LlmToolDef, LlmTurnResponse, TraceRecorder,
    TraceSpan, TurnTrace, UsageReceipt, is_context_overflow_llm_error, new_trace_recorder,
};
pub use org_case::{OrgCaseResponse, OrgCaseStep};
pub use org_review::OrgReviewResponse;
pub use redact::SecretRedactor;
pub use same_request::SameRequestsResponse;
pub use schedule_followups::{ScheduleFollowupItem, ScheduleFollowupsResponse};
pub use skills::{
    HUBBOT_BUILTIN_SKILLS, HubBotBuiltinSkill, PROMPT_SECTION_MAX_CHARS,
    render_active_skills_section,
};
pub use task_status_check::{TaskStatusAsk, TaskStatusCheckResponse, TaskStatusResult};
pub use tools::{
    ActionExecutionResult, HUBBOT_ID, HUBBOT_ROOM_ID, HubBotAction, JobActionHandler, PeerInfo,
    action_preview_lines, action_summary, action_targets_unknown_peer, approval_preflight_error,
    classify_target_peer, coalesce_actions, denial_message, evaluate_action, execute_broker_action,
    execute_broker_action_with_jobs, hubbot_tool_definitions, is_ambiguous_broker_error_result,
    is_broker_error_result,
    parse_peer_infos, parse_tool_call, resolve_peer, unknown_peer_target,
};
pub use verified_deploy::VerifiedDeployResponse;

#[cfg(test)]
pub(crate) mod test_support {
    use serde_json::Value;
    use std::collections::HashMap;
    use std::sync::Arc;
    use std::sync::Mutex;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    use tokio::net::TcpListener;
    use tokio::task::JoinHandle;

    #[derive(Clone, Debug)]
    pub(crate) struct RecordedRequest {
        pub(crate) method: String,
        pub(crate) path: String,
        pub(crate) headers: HashMap<String, String>,
        pub(crate) body: String,
    }

    pub(crate) struct MockHttpServer {
        pub(crate) base_url: String,
        requests: Arc<Mutex<Vec<RecordedRequest>>>,
        task: JoinHandle<()>,
    }

    impl MockHttpServer {
        pub(crate) async fn start<F>(handler: F) -> Self
        where
            F: Fn(&RecordedRequest) -> (u16, Value) + Send + Sync + 'static,
        {
            let listener = TcpListener::bind("127.0.0.1:0")
                .await
                .expect("bind mock listener");
            let addr = listener.local_addr().expect("mock listener addr");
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
                        let mut buf = vec![0_u8; 8192];
                        let mut raw = Vec::new();
                        let mut header_end = None;
                        for _ in 0..64 {
                            let read = socket.read(&mut buf).await.expect("read request");
                            if read == 0 {
                                break;
                            }
                            raw.extend_from_slice(&buf[..read]);
                            header_end = find_header_end(&raw);
                            if let Some(end) = header_end {
                                let headers = String::from_utf8_lossy(&raw[..end]);
                                let len = content_length(&headers);
                                if raw.len() >= end + 4 + len {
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
                                    value.trim().to_string(),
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
                        seen.lock().expect("requests lock").push(recorded.clone());
                        let (status, json) = handler(&recorded);
                        let body = serde_json::to_string(&json).expect("serialize response");
                        let reason = match status {
                            200 => "OK",
                            201 => "Created",
                            400 => "Bad Request",
                            401 => "Unauthorized",
                            404 => "Not Found",
                            500 => "Internal Server Error",
                            _ => "Response",
                        };
                        let response = format!(
                            "HTTP/1.1 {status} {reason}\r\ncontent-type: application/json\r\ncontent-length: {}\r\nconnection: close\r\n\r\n{body}",
                            body.len()
                        );
                        let _ = socket.write_all(response.as_bytes()).await;
                    });
                }
            });
            Self {
                base_url: format!("http://{addr}"),
                requests,
                task,
            }
        }

        pub(crate) fn url(&self, path: &str) -> String {
            format!(
                "{}/{}",
                self.base_url.trim_end_matches('/'),
                path.trim_start_matches('/')
            )
        }

        pub(crate) fn requests(&self) -> Vec<RecordedRequest> {
            self.requests.lock().expect("requests lock").clone()
        }
    }

    impl Drop for MockHttpServer {
        fn drop(&mut self) {
            self.task.abort();
        }
    }

    fn find_header_end(raw: &[u8]) -> Option<usize> {
        raw.windows(4).position(|window| window == b"\r\n\r\n")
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
}
