#![forbid(unsafe_code)]
//! In-task automatic handoff primitives.
//!
//! Auto-handoff is a fresh-context reset inside the *same* running turn/job.
//! These helpers keep the packet format, trigger decisions, and plan evidence
//! extraction deterministic so foreground and background loops share one
//! contract without ever enqueueing a child job or resetting safety budgets.

use crate::compaction::extract_key_entities;
use crate::jobs::WorkingPlan;
use crate::redact::SecretRedactor;

pub const HANDOFF_TRIGGER_COMPACTION_SATURATION: &str = "compaction_saturation";
pub const HANDOFF_TRIGGER_ROUND_EXHAUSTION: &str = "round_exhaustion";
pub const HANDOFF_TRIGGER_SOFT_DETACH: &str = "soft_detach";

const PACKET_ITEM_LIMIT: usize = 10;
const PACKET_GOAL_CHARS: usize = 500;
const PACKET_ITEM_CHARS: usize = 240;

fn clip_chars(value: &str, max_chars: usize) -> String {
    value.chars().take(max_chars).collect()
}

/// Structured, secret-redacted continuation packet injected as the single
/// user message of a fresh in-task handoff window.
#[derive(Clone, Debug, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub struct HandoffPacket {
    pub goal: String,
    pub completed_evidence: Vec<String>,
    pub open_steps: Vec<String>,
    pub key_entities: Vec<String>,
    pub next_immediate_action: String,
    pub handoff_depth: u32,
    pub max_handoff_depth: u32,
    pub trigger: String,
}

impl HandoffPacket {
    /// Construct a packet. Callers normally chain `.redacted(...)` before
    /// rendering or persisting it.
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        goal: impl Into<String>,
        completed_evidence: Vec<String>,
        open_steps: Vec<String>,
        key_entities: Vec<String>,
        next_immediate_action: impl Into<String>,
        handoff_depth: u32,
        max_handoff_depth: u32,
        trigger: impl Into<String>,
    ) -> Self {
        Self {
            goal: goal.into(),
            completed_evidence,
            open_steps,
            key_entities,
            next_immediate_action: next_immediate_action.into(),
            handoff_depth,
            max_handoff_depth,
            trigger: trigger.into(),
        }
    }

    /// Redact and size-cap every free-form packet field with the turn's
    /// secret redactor. Caps are part of the handoff contract: raw tool
    /// payloads must never recreate the saturated window inside the fresh one.
    pub fn redacted(mut self, redactor: &SecretRedactor) -> Self {
        self.goal = clip_chars(&redactor.redact(&self.goal), PACKET_GOAL_CHARS);
        self.completed_evidence = self
            .completed_evidence
            .iter()
            .map(|item| clip_chars(&redactor.redact(item), PACKET_ITEM_CHARS))
            .collect();
        self.open_steps = self
            .open_steps
            .iter()
            .map(|item| clip_chars(&redactor.redact(item), PACKET_ITEM_CHARS))
            .collect();
        self.key_entities = self
            .key_entities
            .iter()
            .map(|item| clip_chars(&redactor.redact(item), PACKET_ITEM_CHARS))
            .collect();
        self.next_immediate_action = clip_chars(
            &redactor.redact(&self.next_immediate_action),
            PACKET_ITEM_CHARS,
        );
        self
    }

    /// Render the packet as compact Markdown for the fresh window's single
    /// user message and for durable SQLite persistence.
    pub fn render_markdown(&self) -> String {
        fn items(values: &[String]) -> String {
            if values.is_empty() {
                return "- 없음".to_owned();
            }
            values
                .iter()
                .map(|value| format!("- {value}"))
                .collect::<Vec<_>>()
                .join("\n")
        }
        format!(
            "[HubBot Auto-Handoff Packet]\n\n## Goal\n{}\n\n## Completed Evidence\n{}\n\n## Open Steps\n{}\n\n## Key Entities\n{}\n\n## Next Immediate Action\n{}\n\n## Handoff Meta\n- depth: {}/{}\n- trigger: {}",
            self.goal,
            items(&self.completed_evidence),
            items(&self.open_steps),
            items(&self.key_entities),
            self.next_immediate_action,
            self.handoff_depth,
            self.max_handoff_depth,
            self.trigger,
        )
    }
}

/// Mutable in-turn handoff state. The depth is monotonic across the whole
/// turn; the compaction count is segment-local and resets after each handoff.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct AutoHandoffState {
    pub depth: u32,
    pub compactions_in_segment: u32,
}

impl AutoHandoffState {
    pub fn note_compaction(&mut self) {
        self.compactions_in_segment = self.compactions_in_segment.saturating_add(1);
    }

    pub fn can_handoff(&self, max_depth: u32) -> bool {
        self.depth < max_depth
    }

    /// Advance into the next fresh segment. This deliberately does not know
    /// about turn budget ledgers: callers keep those objects untouched.
    pub fn advance_segment(&mut self) {
        self.depth = self.depth.saturating_add(1);
        self.compactions_in_segment = 0;
    }

    /// Select the first valid in-task handoff trigger, or `None` when any
    /// hard guard applies. Routine turns, pending human confirmations, and a
    /// saturated depth cap are exclusions, not merely lower-priority triggers.
    pub fn select_trigger(&self, input: AutoHandoffTriggerInput<'_>) -> Option<&'static str> {
        if input.routine_scope
            || input.pending_confirmation_open
            || !self.can_handoff(input.max_depth)
        {
            return None;
        }
        if compaction_saturation_triggered(
            self.compactions_in_segment,
            input.compaction_saturation_count,
            input.last_compaction_tokens_after,
            input.compaction_trigger_threshold,
        ) {
            return Some(HANDOFF_TRIGGER_COMPACTION_SATURATION);
        }
        if round_exhaustion_triggered(input.zero_based_round, input.max_rounds, input.open_steps) {
            return Some(HANDOFF_TRIGGER_ROUND_EXHAUSTION);
        }
        None
    }
}

/// Guard and trigger inputs for one loop-local handoff decision. The caller
/// passes the current segment round, not the absolute turn round, so a reset
/// segment receives a genuinely fresh round budget without resetting the
/// monotonic `TurnBudgetLedger`.
#[derive(Clone, Copy, Debug)]
pub struct AutoHandoffTriggerInput<'a> {
    pub max_depth: u32,
    pub pending_confirmation_open: bool,
    pub routine_scope: bool,
    pub compaction_saturation_count: u32,
    pub last_compaction_tokens_after: Option<u64>,
    pub compaction_trigger_threshold: u64,
    pub zero_based_round: usize,
    pub max_rounds: usize,
    pub open_steps: &'a [String],
}

/// Whether compaction pressure has saturated the current segment. Either two
/// (configured) compactions in one segment or a post-compaction tail still
/// above 80% of the trigger threshold qualifies.
pub fn compaction_saturation_triggered(
    compactions_in_segment: u32,
    saturation_count: u32,
    tokens_after_last_compaction: Option<u64>,
    trigger_threshold: u64,
) -> bool {
    if compactions_in_segment >= saturation_count {
        return true;
    }
    let Some(tokens_after) = tokens_after_last_compaction else {
        return false;
    };
    if trigger_threshold == 0 {
        return tokens_after > 0;
    }
    tokens_after.saturating_mul(5) > trigger_threshold.saturating_mul(4)
}

/// Whether the loop is close enough to exhausting its round segment that an
/// unfinished plan should be carried into a fresh context instead of being
/// cut off mid-work. The final two rounds count as approaching exhaustion.
pub fn round_exhaustion_triggered(
    zero_based_round: usize,
    max_rounds: usize,
    open_steps: &[String],
) -> bool {
    !open_steps.is_empty() && max_rounds > 0 && zero_based_round.saturating_add(2) >= max_rounds
}

/// Open/incomplete steps in a durable working plan, rendered in positional
/// order with status prefixes so the next window can resume deterministically.
pub fn unfinished_working_plan_steps(plan: &WorkingPlan) -> Vec<String> {
    plan.steps
        .iter()
        .enumerate()
        .filter(|(_, step)| step.status != "completed")
        .map(|(index, step)| {
            let evidence = step
                .evidence
                .as_deref()
                .map(str::trim)
                .filter(|evidence| !evidence.is_empty())
                .map(|evidence| format!(" · evidence: {evidence}"))
                .unwrap_or_default();
            format!(
                "step[{index}] ({}): {}{evidence}",
                step.status, step.content
            )
        })
        .collect()
}

fn push_unique(values: &mut Vec<String>, value: impl Into<String>) {
    let value = value.into().trim().to_owned();
    if value.is_empty() || values.iter().any(|existing| existing == &value) {
        return;
    }
    if values.len() < PACKET_ITEM_LIMIT {
        values.push(value);
    }
}

/// Collect entity evidence from the current working vector, plan text, and
/// verified external outcomes without re-expanding large tool output.
pub fn collect_handoff_entities(texts: &[String]) -> Vec<String> {
    let mut entities = Vec::new();
    for text in texts {
        for entity in extract_key_entities(text) {
            push_unique(&mut entities, entity);
        }
    }
    entities
}

/// Build and redact a packet for one actual in-task reset.
#[allow(clippy::too_many_arguments)]
pub fn build_handoff_packet(
    goal: &str,
    completed_evidence: &[String],
    open_steps: Vec<String>,
    key_entities: Vec<String>,
    next_immediate_action: &str,
    handoff_depth: u32,
    max_handoff_depth: u32,
    trigger: &str,
    redactor: &SecretRedactor,
) -> HandoffPacket {
    HandoffPacket::new(
        goal,
        completed_evidence.to_vec(),
        open_steps,
        key_entities,
        next_immediate_action,
        handoff_depth,
        max_handoff_depth,
        trigger,
    )
    .redacted(redactor)
}

/// Default continuation action when no plan step is available.
pub fn default_next_action(open_steps: &[String]) -> String {
    open_steps
        .first()
        .map(|step| format!("다음 미완료 계획 단계를 즉시 계속: {step}"))
        .unwrap_or_else(|| {
            "현재 목표와 보존된 증거를 바탕으로 다음 필요한 작업을 즉시 계속".to_owned()
        })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::jobs::WorkingPlanStep;

    #[test]
    fn packet_renderer_contains_required_fields_and_redacts_secrets() {
        let secret = "sk-handoffsecret123456";
        let redactor = SecretRedactor::new([secret]);
        let packet = HandoffPacket::new(
            format!("목표 {secret}"),
            vec!["완료 증거".to_owned()],
            vec!["남은 단계".to_owned()],
            vec!["spill-abc123".to_owned()],
            "다음 행동",
            1,
            2,
            HANDOFF_TRIGGER_COMPACTION_SATURATION,
        )
        .redacted(&redactor);
        let rendered = packet.render_markdown();
        assert!(rendered.contains("[HubBot Auto-Handoff Packet]"));
        assert!(rendered.contains("## Goal"));
        assert!(rendered.contains("## Completed Evidence"));
        assert!(rendered.contains("## Open Steps"));
        assert!(rendered.contains("## Key Entities"));
        assert!(rendered.contains("## Next Immediate Action"));
        assert!(rendered.contains("depth: 1/2"));
        assert!(rendered.contains("trigger: compaction_saturation"));
        assert!(!rendered.contains(secret));
    }

    #[test]
    fn trigger_helpers_follow_saturation_and_round_exhaustion_contract() {
        assert!(compaction_saturation_triggered(2, 2, None, 100));
        assert!(!compaction_saturation_triggered(1, 2, Some(80), 100));
        assert!(compaction_saturation_triggered(1, 2, Some(81), 100));
        assert!(round_exhaustion_triggered(10, 12, &["open".to_owned()]));
        assert!(round_exhaustion_triggered(11, 12, &["open".to_owned()]));
        assert!(!round_exhaustion_triggered(9, 12, &["open".to_owned()]));
        assert!(!round_exhaustion_triggered(11, 12, &[]));
    }

    #[test]
    fn unfinished_plan_steps_skip_completed_steps() {
        let plan = WorkingPlan {
            scope_key: "job:1".to_owned(),
            instance_id: "instance".to_owned(),
            goal: "goal".to_owned(),
            phase: "active".to_owned(),
            blocked_reason: None,
            steps: vec![
                WorkingPlanStep {
                    content: "done".to_owned(),
                    status: "completed".to_owned(),
                    owner_bot_id: None,
                    evidence: None,
                },
                WorkingPlanStep {
                    content: "open".to_owned(),
                    status: "in_progress".to_owned(),
                    owner_bot_id: Some("bot-alpha".to_owned()),
                    evidence: Some("spill-abc".to_owned()),
                },
            ],
            facts: Vec::new(),
            linked_mission_id: None,
            revision: 1,
            updated_at: 0,
        };
        let steps = unfinished_working_plan_steps(&plan);
        assert_eq!(steps.len(), 1);
        assert!(steps[0].contains("step[1]"));
        assert!(steps[0].contains("open"));
        assert!(steps[0].contains("spill-abc"));
    }

    #[test]
    fn handoff_state_depth_caps_and_segment_reset_are_monotonic() {
        let mut state = AutoHandoffState::default();
        assert!(state.can_handoff(2));
        state.note_compaction();
        state.note_compaction();
        assert_eq!(state.compactions_in_segment, 2);
        state.advance_segment();
        assert_eq!(state.depth, 1);
        assert_eq!(state.compactions_in_segment, 0);
        state.advance_segment();
        assert!(!state.can_handoff(2));
    }

    fn trigger_input(open_steps: &[String]) -> AutoHandoffTriggerInput<'_> {
        AutoHandoffTriggerInput {
            max_depth: 2,
            pending_confirmation_open: false,
            routine_scope: false,
            compaction_saturation_count: 2,
            last_compaction_tokens_after: None,
            compaction_trigger_threshold: 100,
            zero_based_round: 10,
            max_rounds: 12,
            open_steps,
        }
    }

    #[test]
    fn select_trigger_applies_saturation_round_exhaustion_and_hard_guards() {
        let open_steps = vec!["open".to_owned()];
        let input = trigger_input(&open_steps);
        let mut state = AutoHandoffState::default();
        assert_eq!(
            state.select_trigger(input),
            Some(HANDOFF_TRIGGER_ROUND_EXHAUSTION)
        );

        state.note_compaction();
        state.note_compaction();
        assert_eq!(
            state.select_trigger(input),
            Some(HANDOFF_TRIGGER_COMPACTION_SATURATION),
            "compaction saturation wins because it is the stronger context-pressure signal"
        );

        let mut pending = input;
        pending.pending_confirmation_open = true;
        assert_eq!(state.select_trigger(pending), None);
        let mut routine = input;
        routine.routine_scope = true;
        assert_eq!(state.select_trigger(routine), None);
        let mut capped = input;
        capped.max_depth = 0;
        assert_eq!(state.select_trigger(capped), None);
    }

    #[test]
    fn packet_fields_are_size_capped_so_tool_payloads_do_not_reinflate_context() {
        let long = "가".repeat(1_000);
        let packet = HandoffPacket::new(
            long.clone(),
            vec![long.clone()],
            vec![long.clone()],
            vec![long.clone()],
            long,
            1,
            2,
            HANDOFF_TRIGGER_ROUND_EXHAUSTION,
        )
        .redacted(&SecretRedactor::default());
        assert_eq!(packet.goal.chars().count(), PACKET_GOAL_CHARS);
        assert_eq!(
            packet.completed_evidence[0].chars().count(),
            PACKET_ITEM_CHARS
        );
        assert_eq!(packet.open_steps[0].chars().count(), PACKET_ITEM_CHARS);
        assert_eq!(packet.key_entities[0].chars().count(), PACKET_ITEM_CHARS);
        assert_eq!(
            packet.next_immediate_action.chars().count(),
            PACKET_ITEM_CHARS
        );
    }
}
