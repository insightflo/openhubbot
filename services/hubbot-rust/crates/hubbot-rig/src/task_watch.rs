//! Pure staged TaskWatch stall classifier.
//!
//! The classifier looks at one supervised task observation (its stage, how
//! long it has been in that stage, and how many nudges were already sent)
//! and decides the next watchdog action. It is deliberately pure: no clocks,
//! no I/O, and no database access, so callers supply elapsed time and nudge
//! counts and remain in full control of effects.

/// Observed stage of a supervised task at classification time.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TaskWatchStage {
    /// Executor reports a fresh heartbeat and active work.
    Running,
    /// The target bot process is not reachable.
    BotOffline,
    /// A request was sent but no delivery receipt arrived.
    NotDelivered,
    /// The request was delivered but no reply arrived and the task idles.
    IdleNoReply,
    /// The task cannot start because of authentication or quota errors.
    CannotStartAuthOrQuota,
    /// The task finished without ever producing a reply for the user.
    GivenNoReply,
}

/// Next watchdog action chosen by the classifier.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TaskWatchAction {
    /// Keep waiting quietly; active work is never nagged.
    Silent,
    /// Send exactly one nudge; later observations must not nudge again.
    NudgeOnce,
    /// Stop the task; a nudge was already sent without effect.
    EscalateStopped,
    /// Escalate the task as stalled to the operator.
    EscalateStalled,
    /// Escalate immediately without any waiting period.
    ImmediateEscalate,
}

/// Stage dwell thresholds in milliseconds. Defaults follow the hubbot
/// watchdog policy: 10 minutes for offline, not-delivered, and idle stalls,
/// 30 minutes for tasks that finished without a reply, and a 120 minute
/// informational mark for long-running-but-healthy work.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct TaskWatchThresholds {
    /// BotOffline dwell before escalating as stalled.
    pub offline_ms: i64,
    /// NotDelivered dwell before escalating as stalled.
    pub not_delivered_ms: i64,
    /// IdleNoReply dwell before the first (and only) nudge.
    pub idle_no_reply_ms: i64,
    /// GivenNoReply dwell before escalating as stalled.
    pub given_no_reply_ms: i64,
    /// Running dwell that flips the informational marker while staying
    /// silent; active work is never nagged regardless of this value.
    pub running_info_ms: i64,
}

impl Default for TaskWatchThresholds {
    fn default() -> Self {
        const TEN_MINUTES_MS: i64 = 10 * 60 * 1000;
        const THIRTY_MINUTES_MS: i64 = 30 * 60 * 1000;
        const TWO_HOURS_MS: i64 = 120 * 60 * 1000;
        Self {
            offline_ms: TEN_MINUTES_MS,
            not_delivered_ms: TEN_MINUTES_MS,
            idle_no_reply_ms: TEN_MINUTES_MS,
            given_no_reply_ms: THIRTY_MINUTES_MS,
            running_info_ms: TWO_HOURS_MS,
        }
    }
}

/// One observation handed to the classifier.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct TaskWatchInput {
    /// Stage the task was observed in.
    pub stage: TaskWatchStage,
    /// Milliseconds spent in the observed stage so far.
    pub elapsed_ms: i64,
    /// Nudges already sent for this task in this stage (or overall).
    pub nudge_count: i64,
}

/// Classifier verdict for one observation.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct TaskWatchDecision {
    /// Stage the verdict belongs to.
    pub stage: TaskWatchStage,
    /// Action the watchdog should take now.
    pub action: TaskWatchAction,
    /// Stable informational code for healthy-but-notable states, such as
    /// long-running work with a fresh heartbeat. `None` otherwise.
    pub info: Option<&'static str>,
}

/// Stable informational code emitted once Running work passes the
/// informational threshold while its heartbeat stays fresh.
const RUNNING_INFO_CODE: &str = "running_info";

/// Classify one task observation into the next watchdog action.
///
/// Rules:
/// - `CannotStartAuthOrQuota` escalates immediately at zero wait.
/// - `Running` stays silent forever; past the informational threshold it
///   additionally carries the `running_info` marker.
/// - `IdleNoReply` nudges exactly once at its threshold, then escalates as
///   stopped once a nudge already went out.
/// - `BotOffline`, `NotDelivered`, and `GivenNoReply` escalate as stalled
///   once they pass their own thresholds.
/// - Everything under its threshold stays silent.
pub fn classify_task_stall(
    input: &TaskWatchInput,
    thresholds: &TaskWatchThresholds,
) -> TaskWatchDecision {
    let stage = input.stage;
    match stage {
        TaskWatchStage::CannotStartAuthOrQuota => TaskWatchDecision {
            stage,
            action: TaskWatchAction::ImmediateEscalate,
            info: None,
        },
        TaskWatchStage::Running => {
            let notable = input.elapsed_ms >= thresholds.running_info_ms;
            TaskWatchDecision {
                stage,
                action: TaskWatchAction::Silent,
                info: notable.then_some(RUNNING_INFO_CODE),
            }
        }
        TaskWatchStage::BotOffline => threshold_gate(
            stage,
            input.elapsed_ms,
            thresholds.offline_ms,
            TaskWatchAction::EscalateStalled,
        ),
        TaskWatchStage::NotDelivered => threshold_gate(
            stage,
            input.elapsed_ms,
            thresholds.not_delivered_ms,
            TaskWatchAction::EscalateStalled,
        ),
        TaskWatchStage::GivenNoReply => threshold_gate(
            stage,
            input.elapsed_ms,
            thresholds.given_no_reply_ms,
            TaskWatchAction::EscalateStalled,
        ),
        TaskWatchStage::IdleNoReply => {
            if input.elapsed_ms < thresholds.idle_no_reply_ms {
                TaskWatchDecision {
                    stage,
                    action: TaskWatchAction::Silent,
                    info: None,
                }
            } else if input.nudge_count == 0 {
                TaskWatchDecision {
                    stage,
                    action: TaskWatchAction::NudgeOnce,
                    info: None,
                }
            } else {
                TaskWatchDecision {
                    stage,
                    action: TaskWatchAction::EscalateStopped,
                    info: None,
                }
            }
        }
    }
}

/// Gate a dwell-threshold stage: silent below the threshold, otherwise the
/// given escalation action. Reaching the threshold counts as past it.
fn threshold_gate(
    stage: TaskWatchStage,
    elapsed_ms: i64,
    threshold_ms: i64,
    past_threshold: TaskWatchAction,
) -> TaskWatchDecision {
    let action = if elapsed_ms >= threshold_ms {
        past_threshold
    } else {
        TaskWatchAction::Silent
    };
    TaskWatchDecision {
        stage,
        action,
        info: None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const MS: i64 = 1;
    const SEC: i64 = 1000 * MS;
    const MIN: i64 = 60 * SEC;

    fn input(stage: TaskWatchStage, elapsed_ms: i64, nudge_count: i64) -> TaskWatchInput {
        TaskWatchInput {
            stage,
            elapsed_ms,
            nudge_count,
        }
    }

    fn decision(stage: TaskWatchStage, elapsed_ms: i64, nudge_count: i64) -> TaskWatchDecision {
        classify_task_stall(
            &input(stage, elapsed_ms, nudge_count),
            &TaskWatchThresholds::default(),
        )
    }

    #[test]
    fn running_with_fresh_heartbeat_is_never_nagged() {
        assert_eq!(
            decision(TaskWatchStage::Running, 0, 0).action,
            TaskWatchAction::Silent
        );
        assert_eq!(
            decision(TaskWatchStage::Running, 30 * MIN, 2).action,
            TaskWatchAction::Silent
        );
    }

    #[test]
    fn running_past_info_threshold_stays_silent_but_sets_info_marker() {
        let fresh = decision(TaskWatchStage::Running, 119 * MIN, 0);
        assert_eq!(fresh.action, TaskWatchAction::Silent);
        assert_eq!(fresh.info, None);

        let marked = decision(TaskWatchStage::Running, 120 * MIN, 0);
        assert_eq!(marked.action, TaskWatchAction::Silent);
        assert_eq!(marked.info, Some(RUNNING_INFO_CODE));

        let long = decision(TaskWatchStage::Running, 5 * 60 * MIN, 0);
        assert_eq!(long.action, TaskWatchAction::Silent);
        assert_eq!(long.info, Some(RUNNING_INFO_CODE));
    }

    #[test]
    fn cannot_start_auth_or_quota_escalates_immediately_at_zero_wait() {
        let verdict = decision(TaskWatchStage::CannotStartAuthOrQuota, 0, 0);
        assert_eq!(verdict.action, TaskWatchAction::ImmediateEscalate);
        assert_eq!(verdict.info, None);

        let verdict_later = decision(TaskWatchStage::CannotStartAuthOrQuota, 45 * MIN, 1);
        assert_eq!(verdict_later.action, TaskWatchAction::ImmediateEscalate);
    }

    #[test]
    fn bot_offline_escalates_stalled_only_past_threshold() {
        assert_eq!(
            decision(TaskWatchStage::BotOffline, 10 * MIN - MS, 0).action,
            TaskWatchAction::Silent
        );
        assert_eq!(
            decision(TaskWatchStage::BotOffline, 10 * MIN, 0).action,
            TaskWatchAction::EscalateStalled
        );
        assert_eq!(
            decision(TaskWatchStage::BotOffline, 40 * MIN, 0).action,
            TaskWatchAction::EscalateStalled
        );
    }

    #[test]
    fn not_delivered_escalates_stalled_only_past_threshold() {
        assert_eq!(
            decision(TaskWatchStage::NotDelivered, 9 * MIN, 0).action,
            TaskWatchAction::Silent
        );
        assert_eq!(
            decision(TaskWatchStage::NotDelivered, 10 * MIN, 0).action,
            TaskWatchAction::EscalateStalled
        );
    }

    #[test]
    fn given_no_reply_escalates_stalled_only_past_threshold() {
        assert_eq!(
            decision(TaskWatchStage::GivenNoReply, 30 * MIN - MS, 0).action,
            TaskWatchAction::Silent
        );
        assert_eq!(
            decision(TaskWatchStage::GivenNoReply, 30 * MIN, 0).action,
            TaskWatchAction::EscalateStalled
        );
        assert_eq!(
            decision(TaskWatchStage::GivenNoReply, 90 * MIN, 0).action,
            TaskWatchAction::EscalateStalled
        );
    }

    #[test]
    fn idle_no_reply_stays_silent_below_threshold() {
        let verdict = decision(TaskWatchStage::IdleNoReply, 10 * MIN - MS, 0);
        assert_eq!(verdict.action, TaskWatchAction::Silent);
    }

    #[test]
    fn idle_no_reply_nudges_exactly_once_on_first_breach() {
        let first = decision(TaskWatchStage::IdleNoReply, 10 * MIN, 0);
        assert_eq!(first.action, TaskWatchAction::NudgeOnce);
        assert_eq!(
            decision(TaskWatchStage::IdleNoReply, 11 * MIN, 0).action,
            TaskWatchAction::NudgeOnce
        );
    }

    #[test]
    fn idle_no_reply_escalates_stopped_after_a_nudge_was_sent() {
        let after_one = decision(TaskWatchStage::IdleNoReply, 10 * MIN, 1);
        assert_eq!(after_one.action, TaskWatchAction::EscalateStopped);
        let after_many = decision(TaskWatchStage::IdleNoReply, 60 * MIN, 3);
        assert_eq!(after_many.action, TaskWatchAction::EscalateStopped);
    }

    #[test]
    fn custom_thresholds_are_respected_for_every_stage() {
        let thresholds = TaskWatchThresholds {
            offline_ms: 5 * SEC,
            not_delivered_ms: 8 * SEC,
            idle_no_reply_ms: 3 * SEC,
            given_no_reply_ms: 20 * SEC,
            running_info_ms: 50 * SEC,
        };
        assert_eq!(
            classify_task_stall(&input(TaskWatchStage::BotOffline, 4_999, 0), &thresholds).action,
            TaskWatchAction::Silent
        );
        assert_eq!(
            classify_task_stall(&input(TaskWatchStage::BotOffline, 5_000, 0), &thresholds).action,
            TaskWatchAction::EscalateStalled
        );
        assert_eq!(
            classify_task_stall(&input(TaskWatchStage::NotDelivered, 7_999, 0), &thresholds).action,
            TaskWatchAction::Silent
        );
        assert_eq!(
            classify_task_stall(&input(TaskWatchStage::NotDelivered, 8_000, 0), &thresholds).action,
            TaskWatchAction::EscalateStalled
        );
        assert_eq!(
            classify_task_stall(&input(TaskWatchStage::IdleNoReply, 3_000, 0), &thresholds).action,
            TaskWatchAction::NudgeOnce
        );
        assert_eq!(
            classify_task_stall(&input(TaskWatchStage::GivenNoReply, 19_999, 0), &thresholds)
                .action,
            TaskWatchAction::Silent
        );
        assert_eq!(
            classify_task_stall(&input(TaskWatchStage::GivenNoReply, 20_000, 0), &thresholds)
                .action,
            TaskWatchAction::EscalateStalled
        );
        let marked = classify_task_stall(&input(TaskWatchStage::Running, 50_000, 0), &thresholds);
        assert_eq!(marked.action, TaskWatchAction::Silent);
        assert_eq!(marked.info, Some(RUNNING_INFO_CODE));
        let unmarked = classify_task_stall(&input(TaskWatchStage::Running, 49_999, 0), &thresholds);
        assert_eq!(unmarked.info, None);
    }

    #[test]
    fn every_stage_returns_a_decision_tagged_with_its_stage() {
        let stages = [
            TaskWatchStage::Running,
            TaskWatchStage::BotOffline,
            TaskWatchStage::NotDelivered,
            TaskWatchStage::IdleNoReply,
            TaskWatchStage::CannotStartAuthOrQuota,
            TaskWatchStage::GivenNoReply,
        ];
        for stage in stages {
            let verdict = decision(stage, 10_000 * MIN, 5);
            assert_eq!(verdict.stage, stage);
        }
    }

    #[test]
    fn defaults_match_the_watchdog_policy() {
        let thresholds = TaskWatchThresholds::default();
        assert_eq!(thresholds.offline_ms, 10 * MIN);
        assert_eq!(thresholds.not_delivered_ms, 10 * MIN);
        assert_eq!(thresholds.idle_no_reply_ms, 10 * MIN);
        assert_eq!(thresholds.given_no_reply_ms, 30 * MIN);
        assert_eq!(thresholds.running_info_ms, 120 * MIN);
    }
}
