//! Zero-dependency policy primitives for HubBot safety and operational gates.
//!
//! This crate intentionally exposes only scalar constants and pure `const fn` logic so the
//! policy core remains suitable for `no_std` consumers, deterministic audits, and later formal
//! specification work. It performs no allocation, I/O, platform-dependent branching, or unsafe
//! operations.

#![cfg_attr(not(test), no_std)]
#![forbid(unsafe_code)]
#![deny(missing_docs)]

/// Maximum number of actions HubBot may stage in one batch.
///
/// The value is exactly `10`. Batch sizing requests are bounded with [`clamp_staged_batch`].
pub const HUBBOT_MAX_STAGED_BATCH: u32 = 10;

/// Maximum number of bot replies accepted for one matching outreach.
///
/// The value is exactly `2`. Reply admission is evaluated with [`can_accept_bot_reply`].
pub const HUBBOT_MAX_BOT_REPLIES_PER_OUTREACH: u32 = 2;

/// Maximum number of concurrent HubBot jobs.
///
/// The value is exactly `8`. Configuration values are bounded with [`clamp_concurrent_jobs`].
pub const HUBBOT_MAX_CONCURRENT_JOBS: u32 = 8;

/// Default number of concurrent HubBot jobs when no override is configured.
///
/// The value is exactly `3`, which is within the inclusive range `1..=HUBBOT_MAX_CONCURRENT_JOBS`.
pub const HUBBOT_DEFAULT_CONCURRENT_JOBS: u32 = 3;

/// Number of minutes in one day.
///
/// The value is exactly `1_440`. Quiet-hours inputs greater than or equal to this value are
/// invalid and make [`is_in_quiet_hours`] return `false`.
pub const MINUTES_PER_DAY: u16 = 1_440;

/// Target class for an assignable agent bot.
///
/// The stable wire value is exactly `0`.
pub const TARGET_AGENT_BOT: u8 = 0;

/// Target class for a server host controlled by the operator.
///
/// The stable wire value is exactly `1`.
pub const TARGET_HOST: u8 = 1;

/// Target class for a human participant.
///
/// The stable wire value is exactly `2`.
pub const TARGET_HUMAN: u8 = 2;

/// Target class for HubBot itself.
///
/// The stable wire value is exactly `3`.
pub const TARGET_HUBBOT: u8 = 3;

/// Explicit target class for an unrecognized target.
///
/// The stable wire value is exactly `4`. Numeric values outside all defined target classes are
/// also treated as unrecognized by the classifier functions.
pub const TARGET_UNKNOWN: u8 = 4;

/// Action kind for read-only inspection.
///
/// The stable wire value is exactly `0`.
pub const ACTION_READ: u8 = 0;

/// Action kind for safe outreach to an assignable agent bot.
///
/// The stable wire value is exactly `1`.
pub const ACTION_SAFE_OUTREACH: u8 = 1;

/// Action kind for mutating an agent bot's task state.
///
/// The stable wire value is exactly `2`.
pub const ACTION_TASK_MUTATION: u8 = 2;

/// Action kind for controlling peer infrastructure.
///
/// The stable wire value is exactly `3`.
pub const ACTION_PEER_INFRA: u8 = 3;

/// Action kind for room or routine management.
///
/// The stable wire value is exactly `4`.
pub const ACTION_ROOM_OR_ROUTINE: u8 = 4;

/// Action kind for approval management.
///
/// The stable wire value is exactly `5`.
pub const ACTION_APPROVAL: u8 = 5;

/// Action kind for destructive operations.
///
/// The stable wire value is exactly `6`.
pub const ACTION_DESTRUCTIVE: u8 = 6;

/// Decision permitting an action to proceed.
///
/// The stable wire value is exactly `0`.
pub const DECISION_ALLOW: u8 = 0;

/// Decision requiring explicit confirmation before an action may proceed.
///
/// The stable wire value is exactly `1`.
pub const DECISION_REQUIRE_CONFIRMATION: u8 = 1;

/// Decision denying an action.
///
/// The stable wire value is exactly `2`.
pub const DECISION_DENY: u8 = 2;

/// Returns whether a target class denotes an assignable agent bot.
///
/// # Preconditions
///
/// * `target_class` may be any `u8`; callers are not required to validate it first.
///
/// # Postconditions
///
/// * Returns `true` if and only if `target_class == TARGET_AGENT_BOT`.
/// * Returns `false` for hosts, humans, HubBot, `TARGET_UNKNOWN`, and every undefined numeric
///   target class.
/// * Never panics, mutates state, or performs I/O.
pub const fn is_assignable_agent(target_class: u8) -> bool {
    target_class == TARGET_AGENT_BOT
}

/// Returns whether a target class denotes infrastructure HubBot may control.
///
/// # Preconditions
///
/// * `target_class` may be any `u8`; callers are not required to validate it first.
///
/// # Postconditions
///
/// * Returns `true` if and only if `target_class` is `TARGET_AGENT_BOT` or `TARGET_HOST`.
/// * Returns `false` for humans, HubBot, `TARGET_UNKNOWN`, and every undefined numeric target
///   class.
/// * Never panics, mutates state, or performs I/O.
pub const fn is_infra_controllable(target_class: u8) -> bool {
    target_class == TARGET_AGENT_BOT || target_class == TARGET_HOST
}

/// Evaluates the policy gate for one action against one target.
///
/// # Preconditions
///
/// * `action_kind` and `target_class` may be any `u8`; undefined numeric values are accepted as
///   input and do not cause panics.
/// * `confirm_before_action` indicates whether the caller's policy requires confirmation for an
///   interactive action.
/// * `is_confirmed` indicates whether that required confirmation has already been supplied.
/// * `is_unattended_routine` indicates execution from an unattended routine rather than an
///   interactive chat.
/// * `allow_safe_outreach` indicates whether unattended routines may perform safe outreach.
///
/// # Postconditions
///
/// The result is exactly one of `DECISION_ALLOW`, `DECISION_REQUIRE_CONFIRMATION`, or
/// `DECISION_DENY`, selected by these rules in order:
///
/// * Every `action_kind` greater than `ACTION_DESTRUCTIVE` is denied.
/// * `ACTION_READ` is always allowed.
/// * `ACTION_DESTRUCTIVE` is denied for unattended routines. Interactively, it requires
///   confirmation when `confirm_before_action && !is_confirmed`; otherwise it is allowed.
/// * `ACTION_SAFE_OUTREACH` is denied unless the target is an assignable agent bot. For an
///   unattended routine it is allowed only when `allow_safe_outreach` is true. Interactively,
///   it requires confirmation when `confirm_before_action && !is_confirmed`; otherwise it is
///   allowed.
/// * `ACTION_TASK_MUTATION` is denied unless the target is an assignable agent bot, and it is
///   always denied for unattended routines. Interactively, it requires confirmation when
///   `confirm_before_action && !is_confirmed`; otherwise it is allowed.
/// * `ACTION_PEER_INFRA` is denied unless the target is controllable infrastructure, and it is
///   always denied for unattended routines. Interactively, it requires confirmation when
///   `confirm_before_action && !is_confirmed`; otherwise it is allowed.
/// * `ACTION_ROOM_OR_ROUTINE` and `ACTION_APPROVAL` are denied for unattended routines.
///   Interactively, they require confirmation when `confirm_before_action && !is_confirmed`;
///   otherwise they are allowed.
///
/// Target eligibility is evaluated before routine or confirmation eligibility. The function never
/// panics, mutates state, performs I/O, or depends on ambient time or configuration.
pub const fn evaluate_action_gate(
    action_kind: u8,
    target_class: u8,
    confirm_before_action: bool,
    is_confirmed: bool,
    is_unattended_routine: bool,
    allow_safe_outreach: bool,
) -> u8 {
    match action_kind {
        ACTION_READ => DECISION_ALLOW,
        ACTION_DESTRUCTIVE => {
            if is_unattended_routine {
                DECISION_DENY
            } else if confirm_before_action && !is_confirmed {
                DECISION_REQUIRE_CONFIRMATION
            } else {
                DECISION_ALLOW
            }
        }
        ACTION_SAFE_OUTREACH => {
            if !is_assignable_agent(target_class) {
                DECISION_DENY
            } else if is_unattended_routine {
                if allow_safe_outreach {
                    DECISION_ALLOW
                } else {
                    DECISION_DENY
                }
            } else if confirm_before_action && !is_confirmed {
                DECISION_REQUIRE_CONFIRMATION
            } else {
                DECISION_ALLOW
            }
        }
        ACTION_TASK_MUTATION => {
            if !is_assignable_agent(target_class) || is_unattended_routine {
                DECISION_DENY
            } else if confirm_before_action && !is_confirmed {
                DECISION_REQUIRE_CONFIRMATION
            } else {
                DECISION_ALLOW
            }
        }
        ACTION_PEER_INFRA => {
            if !is_infra_controllable(target_class) || is_unattended_routine {
                DECISION_DENY
            } else if confirm_before_action && !is_confirmed {
                DECISION_REQUIRE_CONFIRMATION
            } else {
                DECISION_ALLOW
            }
        }
        ACTION_ROOM_OR_ROUTINE | ACTION_APPROVAL => {
            if is_unattended_routine {
                DECISION_DENY
            } else if confirm_before_action && !is_confirmed {
                DECISION_REQUIRE_CONFIRMATION
            } else {
                DECISION_ALLOW
            }
        }
        _ => DECISION_DENY,
    }
}

/// Clamps a requested staged-batch size to the HubBot maximum.
///
/// # Preconditions
///
/// * `requested` may be any `u32`, including zero and `u32::MAX`.
///
/// # Postconditions
///
/// * Returns `requested` when `requested <= HUBBOT_MAX_STAGED_BATCH`.
/// * Returns `HUBBOT_MAX_STAGED_BATCH` when `requested > HUBBOT_MAX_STAGED_BATCH`.
/// * Never panics or overflows.
pub const fn clamp_staged_batch(requested: u32) -> u32 {
    if requested > HUBBOT_MAX_STAGED_BATCH {
        HUBBOT_MAX_STAGED_BATCH
    } else {
        requested
    }
}

/// Clamps a requested concurrent-job count to the inclusive range `1..=8`.
///
/// # Preconditions
///
/// * `requested` may be any `u32`, including zero and `u32::MAX`.
///
/// # Postconditions
///
/// * Returns `1` when `requested == 0`.
/// * Returns `HUBBOT_MAX_CONCURRENT_JOBS` when `requested > HUBBOT_MAX_CONCURRENT_JOBS`.
/// * Otherwise returns `requested`.
/// * The result is always in the inclusive range `1..=HUBBOT_MAX_CONCURRENT_JOBS`.
/// * Never panics or overflows.
pub const fn clamp_concurrent_jobs(requested: u32) -> u32 {
    if requested == 0 {
        1
    } else if requested > HUBBOT_MAX_CONCURRENT_JOBS {
        HUBBOT_MAX_CONCURRENT_JOBS
    } else {
        requested
    }
}

/// Returns whether another bot reply may be accepted for an outreach.
///
/// # Preconditions
///
/// * `replies_so_far` may be any `u32` count of replies already accepted.
/// * `has_matching_outreach` must be true only when the reply corresponds to an existing outreach.
///
/// # Postconditions
///
/// * Returns `true` if and only if `has_matching_outreach` is true and
///   `replies_so_far < HUBBOT_MAX_BOT_REPLIES_PER_OUTREACH`.
/// * Returns `false` when there is no matching outreach or the reply bound has been reached.
/// * Never panics, mutates state, or performs I/O.
pub const fn can_accept_bot_reply(replies_so_far: u32, has_matching_outreach: bool) -> bool {
    has_matching_outreach && replies_so_far < HUBBOT_MAX_BOT_REPLIES_PER_OUTREACH
}

/// Returns whether a minute of day lies inside a quiet-hours window.
///
/// # Preconditions
///
/// * `minute_of_day`, `quiet_start_min`, and `quiet_end_min` are minute offsets from midnight.
/// * Values less than `MINUTES_PER_DAY` are valid. Any value greater than or equal to
///   `MINUTES_PER_DAY` is invalid input rather than a panic condition.
///
/// # Postconditions
///
/// * Returns `false` if any argument is greater than or equal to `MINUTES_PER_DAY`.
/// * Returns `false` when `quiet_start_min == quiet_end_min`; an empty window disables quiet
///   hours.
/// * For a same-day window (`quiet_start_min < quiet_end_min`), returns `true` exactly when
///   `minute_of_day >= quiet_start_min && minute_of_day < quiet_end_min`.
/// * For an overnight wrapping window (`quiet_start_min > quiet_end_min`), returns `true`
///   exactly when `minute_of_day >= quiet_start_min || minute_of_day < quiet_end_min`.
/// * The start boundary is inclusive and the end boundary is exclusive.
/// * Never panics, mutates state, or performs I/O.
pub const fn is_in_quiet_hours(
    minute_of_day: u16,
    quiet_start_min: u16,
    quiet_end_min: u16,
) -> bool {
    if minute_of_day >= MINUTES_PER_DAY
        || quiet_start_min >= MINUTES_PER_DAY
        || quiet_end_min >= MINUTES_PER_DAY
        || quiet_start_min == quiet_end_min
    {
        false
    } else if quiet_start_min < quiet_end_min {
        minute_of_day >= quiet_start_min && minute_of_day < quiet_end_min
    } else {
        minute_of_day >= quiet_start_min || minute_of_day < quiet_end_min
    }
}

/// Computes the next run timestamp for an interval in milliseconds with saturation.
///
/// # Preconditions
///
/// * `now_ms` may be any `u64` timestamp, including `u64::MAX`.
/// * `interval_minutes` may be any `u32`; it is normalized before use and therefore cannot cause
///   an overflow.
///
/// # Postconditions
///
/// * `interval_minutes` is clamped to the inclusive range `1..=10_080` (one minute through seven
///   days).
/// * The clamped interval is converted to milliseconds as an exact `u64` value.
/// * Returns `now_ms + delta_ms` when that sum is representable as a `u64`.
/// * Returns `u64::MAX` when addition would exceed `u64::MAX`; the result never wraps.
/// * Never panics or overflows.
pub const fn next_interval_run_ms(now_ms: u64, interval_minutes: u32) -> u64 {
    let clamped_minutes = if interval_minutes == 0 {
        1
    } else if interval_minutes > 10_080 {
        10_080
    } else {
        interval_minutes
    };
    let delta_ms = (clamped_minutes as u64).saturating_mul(60_000);
    now_ms.saturating_add(delta_ms)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn reference_action_decision(
        action_kind: u8,
        target_class: u8,
        confirm_before_action: bool,
        is_confirmed: bool,
        is_unattended_routine: bool,
        allow_safe_outreach: bool,
    ) -> u8 {
        match action_kind {
            ACTION_READ => DECISION_ALLOW,
            ACTION_DESTRUCTIVE => {
                if is_unattended_routine {
                    DECISION_DENY
                } else if confirm_before_action && !is_confirmed {
                    DECISION_REQUIRE_CONFIRMATION
                } else {
                    DECISION_ALLOW
                }
            }
            ACTION_SAFE_OUTREACH => {
                if target_class != TARGET_AGENT_BOT {
                    DECISION_DENY
                } else if is_unattended_routine {
                    if allow_safe_outreach {
                        DECISION_ALLOW
                    } else {
                        DECISION_DENY
                    }
                } else if confirm_before_action && !is_confirmed {
                    DECISION_REQUIRE_CONFIRMATION
                } else {
                    DECISION_ALLOW
                }
            }
            ACTION_TASK_MUTATION => {
                if target_class != TARGET_AGENT_BOT || is_unattended_routine {
                    DECISION_DENY
                } else if confirm_before_action && !is_confirmed {
                    DECISION_REQUIRE_CONFIRMATION
                } else {
                    DECISION_ALLOW
                }
            }
            ACTION_PEER_INFRA => {
                if (target_class != TARGET_AGENT_BOT && target_class != TARGET_HOST)
                    || is_unattended_routine
                {
                    DECISION_DENY
                } else if confirm_before_action && !is_confirmed {
                    DECISION_REQUIRE_CONFIRMATION
                } else {
                    DECISION_ALLOW
                }
            }
            ACTION_ROOM_OR_ROUTINE | ACTION_APPROVAL => {
                if is_unattended_routine {
                    DECISION_DENY
                } else if confirm_before_action && !is_confirmed {
                    DECISION_REQUIRE_CONFIRMATION
                } else {
                    DECISION_ALLOW
                }
            }
            _ => DECISION_DENY,
        }
    }

    #[test]
    fn public_constants_have_the_specified_values() {
        assert_eq!(HUBBOT_MAX_STAGED_BATCH, 10);
        assert_eq!(HUBBOT_MAX_BOT_REPLIES_PER_OUTREACH, 2);
        assert_eq!(HUBBOT_MAX_CONCURRENT_JOBS, 8);
        assert_eq!(HUBBOT_DEFAULT_CONCURRENT_JOBS, 3);
        assert_eq!(MINUTES_PER_DAY, 1_440);

        assert_eq!(TARGET_AGENT_BOT, 0);
        assert_eq!(TARGET_HOST, 1);
        assert_eq!(TARGET_HUMAN, 2);
        assert_eq!(TARGET_HUBBOT, 3);
        assert_eq!(TARGET_UNKNOWN, 4);

        assert_eq!(ACTION_READ, 0);
        assert_eq!(ACTION_SAFE_OUTREACH, 1);
        assert_eq!(ACTION_TASK_MUTATION, 2);
        assert_eq!(ACTION_PEER_INFRA, 3);
        assert_eq!(ACTION_ROOM_OR_ROUTINE, 4);
        assert_eq!(ACTION_APPROVAL, 5);
        assert_eq!(ACTION_DESTRUCTIVE, 6);

        assert_eq!(DECISION_ALLOW, 0);
        assert_eq!(DECISION_REQUIRE_CONFIRMATION, 1);
        assert_eq!(DECISION_DENY, 2);
    }

    #[test]
    fn target_classifiers_cover_every_u8_value() {
        for target_class in u8::MIN..=u8::MAX {
            assert_eq!(
                is_assignable_agent(target_class),
                target_class == TARGET_AGENT_BOT
            );
            assert_eq!(
                is_infra_controllable(target_class),
                target_class == TARGET_AGENT_BOT || target_class == TARGET_HOST
            );
        }
    }

    #[test]
    fn action_gate_matches_reference_for_every_u8_and_boolean_combination() {
        let mut cases = 0_u32;

        for action_kind in u8::MIN..=u8::MAX {
            for target_class in u8::MIN..=u8::MAX {
                for confirm_before_action in [false, true] {
                    for is_confirmed in [false, true] {
                        for is_unattended_routine in [false, true] {
                            for allow_safe_outreach in [false, true] {
                                let actual = evaluate_action_gate(
                                    action_kind,
                                    target_class,
                                    confirm_before_action,
                                    is_confirmed,
                                    is_unattended_routine,
                                    allow_safe_outreach,
                                );
                                let expected = reference_action_decision(
                                    action_kind,
                                    target_class,
                                    confirm_before_action,
                                    is_confirmed,
                                    is_unattended_routine,
                                    allow_safe_outreach,
                                );
                                assert_eq!(
                                    actual, expected,
                                    "action_kind={action_kind}, target_class={target_class}, \
                                     confirm_before_action={confirm_before_action}, \
                                     is_confirmed={is_confirmed}, \
                                     is_unattended_routine={is_unattended_routine}, \
                                     allow_safe_outreach={allow_safe_outreach}"
                                );
                                cases += 1;
                            }
                        }
                    }
                }
            }
        }

        assert_eq!(cases, 1_048_576);
    }

    #[test]
    fn quiet_hours_reject_invalid_arguments_and_empty_windows() {
        for invalid_minute in [MINUTES_PER_DAY, MINUTES_PER_DAY + 1, u16::MAX] {
            assert!(!is_in_quiet_hours(invalid_minute, 0, 1));
            assert!(!is_in_quiet_hours(0, invalid_minute, 1));
            assert!(!is_in_quiet_hours(0, 0, invalid_minute));
        }

        for minute_of_day in 0..MINUTES_PER_DAY {
            assert!(!is_in_quiet_hours(minute_of_day, 0, 0));
            assert!(!is_in_quiet_hours(minute_of_day, 600, 600));
            assert!(!is_in_quiet_hours(minute_of_day, 1_439, 1_439));
        }
    }

    #[test]
    fn quiet_hours_same_day_boundaries_are_start_inclusive_and_end_exclusive() {
        assert!(!is_in_quiet_hours(599, 600, 900));
        assert!(is_in_quiet_hours(600, 600, 900));
        assert!(is_in_quiet_hours(899, 600, 900));
        assert!(!is_in_quiet_hours(900, 600, 900));

        assert!(is_in_quiet_hours(0, 0, 1));
        assert!(!is_in_quiet_hours(1, 0, 1));
        assert!(is_in_quiet_hours(1_438, 0, 1_439));
        assert!(!is_in_quiet_hours(1_439, 0, 1_439));
    }

    #[test]
    fn quiet_hours_overnight_windows_wrap_across_midnight() {
        assert!(!is_in_quiet_hours(1_379, 1_380, 420));
        assert!(is_in_quiet_hours(1_380, 1_380, 420));
        assert!(is_in_quiet_hours(1_439, 1_380, 420));
        assert!(is_in_quiet_hours(0, 1_380, 420));
        assert!(is_in_quiet_hours(419, 1_380, 420));
        assert!(!is_in_quiet_hours(420, 1_380, 420));

        assert!(is_in_quiet_hours(1_439, 1_439, 0));
        assert!(!is_in_quiet_hours(0, 1_439, 0));
        assert!(!is_in_quiet_hours(1_438, 1_439, 0));
    }

    #[test]
    fn staged_batch_clamping_preserves_values_up_to_the_maximum() {
        assert_eq!(clamp_staged_batch(0), 0);
        assert_eq!(clamp_staged_batch(1), 1);
        assert_eq!(clamp_staged_batch(9), 9);
        assert_eq!(clamp_staged_batch(10), 10);
        assert_eq!(clamp_staged_batch(11), HUBBOT_MAX_STAGED_BATCH);
        assert_eq!(clamp_staged_batch(u32::MAX), HUBBOT_MAX_STAGED_BATCH);
    }

    #[test]
    fn concurrent_jobs_clamping_enforces_lower_and_upper_bounds() {
        assert_eq!(clamp_concurrent_jobs(0), 1);
        assert_eq!(clamp_concurrent_jobs(1), 1);
        assert_eq!(clamp_concurrent_jobs(2), 2);
        assert_eq!(clamp_concurrent_jobs(8), 8);
        assert_eq!(clamp_concurrent_jobs(9), HUBBOT_MAX_CONCURRENT_JOBS);
        assert_eq!(clamp_concurrent_jobs(u32::MAX), HUBBOT_MAX_CONCURRENT_JOBS);
        assert_eq!(
            clamp_concurrent_jobs(HUBBOT_DEFAULT_CONCURRENT_JOBS),
            HUBBOT_DEFAULT_CONCURRENT_JOBS
        );
    }

    #[test]
    fn bot_replies_require_matching_outreach_and_respect_the_bound() {
        for replies_so_far in 0..=3_u32 {
            assert!(!can_accept_bot_reply(replies_so_far, false));
            assert_eq!(
                can_accept_bot_reply(replies_so_far, true),
                replies_so_far < HUBBOT_MAX_BOT_REPLIES_PER_OUTREACH
            );
        }

        assert!(can_accept_bot_reply(0, true));
        assert!(can_accept_bot_reply(1, true));
        assert!(!can_accept_bot_reply(2, true));
        assert!(!can_accept_bot_reply(u32::MAX, true));
    }

    #[test]
    fn interval_boundaries_clamp_to_one_minute_and_seven_days() {
        assert_eq!(next_interval_run_ms(0, 0), 60_000);
        assert_eq!(next_interval_run_ms(1_000, 1), 61_000);
        assert_eq!(next_interval_run_ms(0, 10_080), 604_800_000);
        assert_eq!(next_interval_run_ms(0, 10_081), 604_800_000);
        assert_eq!(next_interval_run_ms(5_000, 10_081), 604_805_000);
    }

    #[test]
    fn interval_addition_saturates_at_u64_max_instead_of_wrapping() {
        assert_eq!(next_interval_run_ms(u64::MAX, 1), u64::MAX);
        assert_eq!(next_interval_run_ms(u64::MAX, 10_080), u64::MAX);
        assert_eq!(next_interval_run_ms(u64::MAX, 10_081), u64::MAX);
        assert_eq!(next_interval_run_ms(u64::MAX - 30_000, 1), u64::MAX);
    }
}
