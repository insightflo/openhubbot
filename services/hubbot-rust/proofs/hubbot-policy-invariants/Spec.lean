module
prelude
public import Trusted.MirSemantics

@[expose] public section

namespace Spec

open Trusted.MirAst Trusted.MirSemantics

/-- Functional and safety contract for
`hubbot_policy_invariants::clamp_concurrent_jobs` (mirroring
`crates/hubbot-policy-core/src/lib.rs::clamp_concurrent_jobs`).

For every `requested : u64` across the entire 64-bit unsigned integer domain:
- execution is UB-free, panic-free, and always terminates normally;
- the returned `u64` always lies in `[1, 8]`;
- zero maps to the minimum count `1`;
- requests already inside `[1, 8]` are returned unchanged;
- requests above `8` map to the maximum count `8`. -/
noncomputable def clampConcurrentJobsContract : FnContract :=
  { safetyPre := fun _ => True
    behaviorPre := fun _ => True
    postReturn := fun q out =>
      match q.args, out.ret with
      | [.scalar requested], .scalar ret =>
        let r := scalarAsInt ret
        let x := scalarAsInt requested
        1 ≤ r ∧ r ≤ 8 ∧
        (x = 0 → r = 1) ∧
        (1 ≤ x ∧ x ≤ 8 → r = x) ∧
        (8 < x → r = 8)
      | _, _ => False
    postUnwind := fun _ _ => False
    effects := EffectMask.totalNormal }

noncomputable def clampConcurrentJobsEntry : ContractEntry :=
  { identity := "rust-path-v1::clamp_concurrent_jobs"
    contract := clampConcurrentJobsContract
    signature := some
      { isUnsafe := false
        params := [.int .i64 false]
        ret := .int .i64 false }
    requireInhabited := true }

/-- Functional and safety contract for
`hubbot_policy_invariants::clamp_staged_batch` (mirroring
`crates/hubbot-policy-core/src/lib.rs::clamp_staged_batch`).

For every `requested : u64` across the entire 64-bit unsigned integer domain:
- execution is UB-free, panic-free, and always terminates normally;
- requests at or below `10` are returned unchanged;
- requests above `10` map to the maximum batch size `10`. -/
noncomputable def clampStagedBatchContract : FnContract :=
  { safetyPre := fun _ => True
    behaviorPre := fun _ => True
    postReturn := fun q out =>
      match q.args, out.ret with
      | [.scalar requested], .scalar ret =>
        let r := scalarAsInt ret
        let x := scalarAsInt requested
        r ≤ 10 ∧
        (x ≤ 10 → r = x) ∧
        (10 < x → r = 10)
      | _, _ => False
    postUnwind := fun _ _ => False
    effects := EffectMask.totalNormal }

noncomputable def clampStagedBatchEntry : ContractEntry :=
  { identity := "rust-path-v1::clamp_staged_batch"
    contract := clampStagedBatchContract
    signature := some
      { isUnsafe := false
        params := [.int .i64 false]
        ret := .int .i64 false }
    requireInhabited := true }

/-- Functional and safety contract for
`hubbot_policy_invariants::should_reject_bot_reply` (mirroring the HubBot
bot-reply admission policy in `crates/hubbot-policy-core/src/lib.rs`).

For every `(has_matching_outreach : bool, target_is_host : bool,
replies_so_far : u64)`:
- execution is UB-free, panic-free, and always terminates normally;
- the returned `bool` is `true` if and only if there is no matching outreach,
  the target is a host, or the two-reply bound has already been reached. -/
noncomputable def shouldRejectBotReplyContract : FnContract :=
  { safetyPre := fun _ => True
    behaviorPre := fun _ => True
    postReturn := fun q out =>
      match q.args, out.ret with
      | [.bool hasMatchingOutreach, .bool targetIsHost, .scalar repliesSoFar],
        .bool ret =>
        (ret = true) ↔
          (hasMatchingOutreach = false ∨
           targetIsHost = true ∨
           2 ≤ scalarAsInt repliesSoFar)
      | _, _ => False
    postUnwind := fun _ _ => False
    effects := EffectMask.totalNormal }

noncomputable def shouldRejectBotReplyEntry : ContractEntry :=
  { identity := "rust-path-v1::should_reject_bot_reply"
    contract := shouldRejectBotReplyContract
    signature := some
      { isUnsafe := false
        params := [.bool, .bool, .int .i64 false]
        ret := .bool }
    requireInhabited := true }

/-- Crate-level specification bundle binding all kernel contracts by exact
canonical Rust item identity and MIR signature. -/
noncomputable def specs : Specs :=
  ContractSpecs
    [ clampConcurrentJobsEntry
    , clampStagedBatchEntry
    , shouldRejectBotReplyEntry ]

end Spec

end
