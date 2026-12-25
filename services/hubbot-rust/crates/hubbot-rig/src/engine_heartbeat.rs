//! Progress heartbeat watchdog for long HubBot turns and jobs (Issue #254).
//!
//! When the room has heard nothing for a while, one tool-free LLM call writes
//! a progress line from the live telemetry. The runtime never writes a line of
//! its own: an error, a timeout, an empty answer, or a silent marker posts
//! nothing. Attempts are bounded in count and spacing so a provider outage
//! cannot turn into a retry storm.

use super::*;
use tokio_util::sync::DropGuard;

/// Ceiling for one heartbeat generation call.
const HEARTBEAT_LLM_TIMEOUT: Duration = Duration::from_secs(8);
const HEARTBEAT_MAX_TICK_MS: u64 = 5_000;
const HEARTBEAT_MIN_TICK_MS: u64 = 10;
/// A first answer still missing after this long earns one status check.
const HEARTBEAT_QUIET_FIRST_WAIT: Duration = Duration::from_secs(90);
/// Shorter jobs finish before a direction check could help.
const DIRECTION_CHECK_AFTER_MS: u64 = 45_000;

const HEARTBEAT_SYSTEM_PROMPT: &str = "당신은 HubBot입니다. 지금 아래 요청을 처리하는 중인데 사용자가 한동안 아무 소식도 받지 못했습니다. \
아래 실시간 상태에 있는 사실만 근거로, 지금 무엇을 하고 있고 무엇 때문에 시간이 걸리는지 자연스러운 한국어 메신저 말투 한 문장으로 알려 주세요. \
상태에 없는 결과나 완료 예상 시각을 지어내지 말고, 직전에 보낸 말을 반복하지 마세요. 내부 식별자, 도구 이름 원문, 대괄호는 쓰지 마세요. \
\"라운드\", \"AI 모델\", \"응답 대기\", \"spill\" 같은 내부 처리 용어는 절대 쓰지 마세요. \
알릴 만한 내용이 없으면 정확히 [SILENT]만 출력하세요.";

/// Heartbeat timing. `initial_ms == 0` or `max_count == 0` disables it.
#[derive(Clone, Copy, Debug)]
pub(super) struct HeartbeatSettings {
    pub(super) progress_heartbeat_initial_ms: u64,
    pub(super) progress_heartbeat_interval_ms: u64,
    pub(super) progress_heartbeat_max_count: u64,
    /// Age at which a watched job's steps start being checked.
    pub(super) direction_check_after_ms: u64,
}

impl HeartbeatSettings {
    pub(super) fn from_env() -> Self {
        Self {
            progress_heartbeat_initial_ms: progress_heartbeat_initial_ms_from_env(),
            progress_heartbeat_interval_ms: progress_heartbeat_interval_ms_from_env(),
            progress_heartbeat_max_count: progress_heartbeat_max_count_from_env(),
            direction_check_after_ms: DIRECTION_CHECK_AFTER_MS,
        }
    }

    pub(super) fn direction_check_after(&self) -> Duration {
        Duration::from_millis(self.direction_check_after_ms)
    }
}

/// What a lifecycle is working on, for the eligibility decision.
pub(super) enum HeartbeatSubject<'a> {
    Turn {
        voice_call: bool,
    },
    Job {
        job: &'a HubBotJobRecord,
        bot_report: bool,
        outreach_followup: bool,
    },
}

/// Only work a person is visibly waiting for may speak unprompted.
pub(super) fn should_enable_progress_heartbeat(
    subject: HeartbeatSubject<'_>,
    progress_room_id: &str,
) -> bool {
    let waited_for = match subject {
        HeartbeatSubject::Turn { voice_call } => !voice_call,
        HeartbeatSubject::Job {
            job,
            bot_report,
            outreach_followup,
        } => {
            job.kind == HubBotJobKind::Background
                && !bot_report
                && !outreach_followup
                && !is_system_or_routine_job(job)
        }
    };
    waited_for && !is_other_bot_dm_room(progress_room_id)
}

pub(super) fn is_system_or_routine_job(job: &HubBotJobRecord) -> bool {
    crate::job_progress::is_system_requester(job.requested_by.as_deref())
}

/// Start the watchdog for one lifecycle. The returned guard stops it when the
/// worker returns or panics; the turn's own token is never touched.
pub(super) fn spawn_progress_watchdog(
    settings: HeartbeatSettings,
    progress: &ProgressNotificationContext,
    broker: Arc<BrokerClient>,
    usage: SharedUsageAccumulator,
    request_text: &str,
    cancellation: &CancellationToken,
) -> Option<DropGuard> {
    let initial_ms = settings.progress_heartbeat_initial_ms;
    let max_count = settings.progress_heartbeat_max_count;
    if initial_ms == 0 || max_count == 0 {
        return None;
    }
    let initial = Duration::from_millis(initial_ms);
    let interval = Duration::from_millis(settings.progress_heartbeat_interval_ms);
    let tick =
        Duration::from_millis((initial_ms / 2).clamp(HEARTBEAT_MIN_TICK_MS, HEARTBEAT_MAX_TICK_MS));
    let token = cancellation.child_token();
    progress.install_watchdog(token.clone());
    let guard = token.clone().drop_guard();
    let progress = progress.clone();
    let request_text = clip_chars(request_text, 300);
    tokio::spawn(async move {
        let mut attempts = 0_u64;
        let mut last_attempt_at: Option<Instant> = None;
        let mut idle_wait_checked = false;
        while attempts < max_count {
            tokio::select! {
                biased;
                _ = token.cancelled() => break,
                _ = tokio::time::sleep(tick) => {}
            }
            let snapshot = progress.telemetry().snapshot();
            let due = match last_attempt_at {
                None => snapshot.last_user_visible_at.elapsed() >= initial,
                Some(at) => at.max(snapshot.last_user_visible_at).elapsed() >= interval,
            };
            let elapsed = snapshot.started_at.elapsed();
            if !due
                || token.is_cancelled()
                || is_suppressed_idle_wait(&snapshot, elapsed, idle_wait_checked)
            {
                continue;
            }
            // Before the loop has resolved its LLM settings there is nothing
            // to attempt with, so no attempt is spent.
            let Some(config) = progress.telemetry().heartbeat_config() else {
                continue;
            };
            attempts += 1;
            idle_wait_checked |= is_idle_initial_wait(&snapshot);
            let started = Instant::now();
            attempt_heartbeat(
                &progress,
                &broker,
                &usage,
                config,
                snapshot,
                &request_text,
                &token,
                attempts,
            )
            .await;
            // Spacing is measured from the end of the attempt, whatever its
            // outcome, so a slow or failing call never re-fires at once.
            last_attempt_at = Some(Instant::now());
            tracing::debug!(
                attempts,
                elapsed_ms = started.elapsed().as_millis() as u64,
                "progress heartbeat attempt finished"
            );
        }
    });
    Some(guard)
}

/// Still waiting on the very first model answer: nothing a person can use yet.
/// A failover or retry is an outage worth reporting, so it is not idle.
fn is_idle_initial_wait(snapshot: &TurnLiveSnapshot) -> bool {
    snapshot.round <= 1
        && snapshot.current_tool.is_none()
        && snapshot.last_tool.is_none()
        && snapshot.waiting_on_bot.is_none()
        && snapshot.last_failover.is_none()
        && snapshot.retry_count == 0
}

/// An idle first wait stays quiet, except for a single check once it runs
/// very long, so a hung first call does not leave the person with nothing.
fn is_suppressed_idle_wait(
    snapshot: &TurnLiveSnapshot,
    elapsed: Duration,
    already_checked: bool,
) -> bool {
    is_idle_initial_wait(snapshot) && (already_checked || elapsed < HEARTBEAT_QUIET_FIRST_WAIT)
}

#[allow(clippy::too_many_arguments)]
async fn attempt_heartbeat(
    progress: &ProgressNotificationContext,
    broker: &BrokerClient,
    usage: &SharedUsageAccumulator,
    mut config: HubBotConfig,
    snapshot: TurnLiveSnapshot,
    request_text: &str,
    token: &CancellationToken,
    attempt: u64,
) {
    let generated_since = Instant::now();
    let redactor = secret_redactor_for_config(&config);
    // A one-line status needs no reasoning budget inside an 8s ceiling.
    config.reasoning_effort = Some("auto".to_owned());
    let llm = match HubBotLlmClient::from_config(&config) {
        Ok(llm) => llm,
        Err(error) => {
            tracing::debug!(attempt, error = %error, "heartbeat LLM client unavailable");
            return;
        }
    };
    // Go straight to the provider that answered after a failover instead of
    // waiting on the slow or failing primary again.
    let preferred = snapshot
        .last_failover
        .as_ref()
        .map(|event| event.fallback_index);
    let messages = vec![
        LlmMessage::system(HEARTBEAT_SYSTEM_PROMPT),
        LlmMessage::user(redactor.redact(&heartbeat_facts(
            &snapshot.redacted(&redactor),
            request_text,
        ))),
    ];
    let response = match tokio::time::timeout(
        HEARTBEAT_LLM_TIMEOUT,
        llm.complete_single_attempt(&messages, preferred, Some(token)),
    )
    .await
    {
        Ok(Ok(response)) => response,
        Ok(Err(error)) => {
            tracing::warn!(attempt, error = %redactor.redact(&error.to_string()), "heartbeat generation failed; posting nothing");
            return;
        }
        Err(_) => {
            tracing::warn!(attempt, "heartbeat generation timed out; posting nothing");
            return;
        }
    };
    record_shared_llm_response(usage, &response);
    let sanitized = strip_runtime_meter_mentions(&sanitize_llm_intermediate_text(&response.text));
    let line = redactor
        .redact(&sanitized)
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ");
    if line.is_empty()
        || is_silent_reply_marker(&line)
        || is_suspicious_truncated_fragment(&line, response.truncated)
    {
        tracing::debug!(attempt, "heartbeat had nothing to say");
        return;
    }
    // The work may have ended after the response arrived but before `close()`.
    if token.is_cancelled() {
        return;
    }
    progress
        .post_heartbeat_text(&line, broker, generated_since)
        .await;
}

fn heartbeat_facts(snapshot: &TurnLiveSnapshot, request_text: &str) -> String {
    let mut facts = format!(
        "사용자 요청: {request_text}\n실시간 상태:\n- 경과 시간: {}초",
        snapshot.started_at.elapsed().as_secs()
    );
    if let Some(tool) = &snapshot.current_tool {
        facts.push_str(&format!("\n- 지금 단계: {}", tool_phase_label(tool)));
    }
    if let Some(tool) = &snapshot.last_tool {
        let outcome = if snapshot.last_tool_ok == Some(false) {
            "실패"
        } else {
            "완료"
        };
        facts.push_str(&format!(
            "\n- 직전 단계: {} ({outcome})",
            tool_phase_label(tool)
        ));
    }
    if let Some(failover) = &snapshot.last_failover {
        facts.push_str(&format!(
            "\n- 오류로 예비 연결로 전환함: {} -> {} ({})",
            failover.from_provider, failover.to_provider, failover.error_kind
        ));
    }
    if snapshot.retry_count > 0 {
        facts.push_str(&format!("\n- 일시 오류 재시도: {}회", snapshot.retry_count));
    }
    if let Some(waiting) = &snapshot.waiting_on_bot {
        facts.push_str(&format!(
            "\n- 회신 대기 중인 봇: {} ({}초째) — 문의: {}",
            waiting.display_name,
            waiting.since.elapsed().as_secs(),
            clip_chars(&waiting.topic, 120)
        ));
    }
    if let Some(previous) = &snapshot.last_progress_text {
        facts.push_str(&format!(
            "\n- 직전에 사용자에게 보낸 말: {}",
            clip_chars(previous, 200)
        ));
    }
    facts
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn heartbeat_prompt_and_facts_carry_no_meta_status() {
        for term in ["\"라운드\"", "\"AI 모델\"", "\"응답 대기\"", "\"spill\""] {
            assert!(HEARTBEAT_SYSTEM_PROMPT.contains(term), "{term}");
        }
        let telemetry = TurnLiveTelemetry::new("direct:hubbot", None);
        telemetry.set_round(3, 12);
        telemetry.set_llm_in_flight(true);
        let facts = heartbeat_facts(&telemetry.snapshot(), "확인");
        assert!(!facts.contains("라운드"), "{facts}");
        assert!(!facts.contains("응답 대기"), "{facts}");

        telemetry.record_failover(crate::llm::LlmFailoverEvent {
            from_provider: "openai".to_owned(),
            from_model: "test-model".to_owned(),
            to_provider: "backup".to_owned(),
            to_model: "backup-model".to_owned(),
            error_kind: "server",
            fallback_index: 1,
        });
        let facts = heartbeat_facts(&telemetry.snapshot(), "확인");
        assert!(facts.contains("예비 연결로 전환함"), "{facts}");
        assert!(!facts.contains("AI 모델"), "{facts}");
    }

    #[test]
    fn round_one_retry_is_not_an_idle_wait() {
        let telemetry = TurnLiveTelemetry::new("direct:hubbot", None);
        telemetry.set_round(1, 12);
        assert!(is_idle_initial_wait(&telemetry.snapshot()));
        telemetry.record_retry();
        assert!(!is_idle_initial_wait(&telemetry.snapshot()));
    }

    #[test]
    fn idle_first_wait_gets_one_check_after_ninety_seconds() {
        let telemetry = TurnLiveTelemetry::new("direct:hubbot", None);
        telemetry.set_round(1, 12);
        let snapshot = telemetry.snapshot();
        let at = Duration::from_secs;
        assert!(is_suppressed_idle_wait(&snapshot, at(89), false));
        assert!(!is_suppressed_idle_wait(&snapshot, at(90), false));
        assert!(is_suppressed_idle_wait(&snapshot, at(600), true));
    }
}
