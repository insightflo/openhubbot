//! Zero-dependency scalar policy invariant kernels extracted from
//! `crates/hubbot-policy-core` for formal verification with Google Anneal
//! (`cargo anneal verify`, Profile v1).
//!
//! Each function mirrors an exact policy boundary in `hubbot-policy-core`
//! without external crate dependencies or helper calls so Anneal can capture
//! and formally prove total correctness (UB-freedom, termination, and
//! mathematical postconditions) over the entire machine-integer domain in
//! Lean 4.

#![cfg_attr(not(test), no_std)]
#![forbid(unsafe_code)]

/// Mirrors `crates/hubbot-policy-core/src/lib.rs` (`clamp_concurrent_jobs`).
///
/// Clamps a requested concurrent-job count into `[1, 8]`:
/// - When `requested == 0`, returns the minimum count `1`.
/// - When `requested > 8`, returns the maximum count `8`.
/// - Otherwise returns `requested`.
pub fn clamp_concurrent_jobs(requested: u64) -> u64 {
    if requested == 0 {
        1
    } else if requested > 8 {
        8
    } else {
        requested
    }
}

/// Mirrors `crates/hubbot-policy-core/src/lib.rs` (`clamp_staged_batch`).
///
/// Clamps a requested staged-batch size to the HubBot maximum of `10` while
/// preserving every request at or below that maximum, including zero.
pub fn clamp_staged_batch(requested: u64) -> u64 {
    if requested > 10 {
        10
    } else {
        requested
    }
}

/// Mirrors the HubBot bot-reply rejection gate derived from
/// `crates/hubbot-policy-core/src/lib.rs` reply admission policy.
///
/// Returns `true` exactly when a reply must be rejected: there is no matching
/// outreach, the target is a host, or two or more replies have already been
/// accepted for the outreach.
pub fn should_reject_bot_reply(
    has_matching_outreach: bool,
    target_is_host: bool,
    replies_so_far: u64,
) -> bool {
    !has_matching_outreach || target_is_host || replies_so_far >= 2
}

#[cfg(test)]
mod tests {
    use super::*;

    const BOUNDARY_SAMPLES: [u64; 10] = [0, 1, 2, 7, 8, 9, 10, 11, u32::MAX as u64, u64::MAX];

    #[test]
    fn clamp_concurrent_jobs_matches_literal_policy_bounds() {
        assert_eq!(clamp_concurrent_jobs(0), 1);
        assert_eq!(clamp_concurrent_jobs(1), 1);
        assert_eq!(clamp_concurrent_jobs(2), 2);
        assert_eq!(clamp_concurrent_jobs(7), 7);
        assert_eq!(clamp_concurrent_jobs(8), 8);
        assert_eq!(clamp_concurrent_jobs(9), 8);
        assert_eq!(clamp_concurrent_jobs(10), 8);
        assert_eq!(clamp_concurrent_jobs(11), 8);
        assert_eq!(clamp_concurrent_jobs(u32::MAX as u64), 8);
        assert_eq!(clamp_concurrent_jobs(u64::MAX), 8);

        for sample in BOUNDARY_SAMPLES {
            assert!((1..=8).contains(&clamp_concurrent_jobs(sample)));
        }
    }

    #[test]
    fn clamp_staged_batch_matches_literal_policy_bound() {
        assert_eq!(clamp_staged_batch(0), 0);
        assert_eq!(clamp_staged_batch(1), 1);
        assert_eq!(clamp_staged_batch(2), 2);
        assert_eq!(clamp_staged_batch(7), 7);
        assert_eq!(clamp_staged_batch(8), 8);
        assert_eq!(clamp_staged_batch(9), 9);
        assert_eq!(clamp_staged_batch(10), 10);
        assert_eq!(clamp_staged_batch(11), 10);
        assert_eq!(clamp_staged_batch(u32::MAX as u64), 10);
        assert_eq!(clamp_staged_batch(u64::MAX), 10);

        for sample in BOUNDARY_SAMPLES {
            assert!(clamp_staged_batch(sample) <= 10);
        }
    }

    #[test]
    fn should_reject_bot_reply_matches_literal_reply_bound() {
        assert!(!should_reject_bot_reply(true, false, 0));
        assert!(!should_reject_bot_reply(true, false, 1));
        assert!(should_reject_bot_reply(true, false, 2));
        assert!(should_reject_bot_reply(true, false, u64::MAX));
        assert!(should_reject_bot_reply(false, false, 0));
        assert!(should_reject_bot_reply(true, true, 0));

        for has_matching_outreach in [false, true] {
            for target_is_host in [false, true] {
                for replies_so_far in BOUNDARY_SAMPLES {
                    assert_eq!(
                        should_reject_bot_reply(
                            has_matching_outreach,
                            target_is_host,
                            replies_so_far,
                        ),
                        !has_matching_outreach || target_is_host || replies_so_far >= 2,
                    );
                }
            }
        }
    }
}
