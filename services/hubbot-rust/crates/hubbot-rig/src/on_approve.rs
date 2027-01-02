//! What a decision card runs by itself once the person approves it.
//!
//! A choice used to come back as words, and the tool call it led to then asked
//! for a second card. Now the card carries the exact calls: the person sees
//! them before deciding, and approving runs those and nothing else.

use hubbot_policy_core::{
    ACTION_PEER_INFRA, ACTION_ROOM_OR_ROUTINE, ACTION_SAFE_OUTREACH, ACTION_TASK_MUTATION,
    DECISION_ALLOW, HUBBOT_MAX_STAGED_BATCH,
};
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::broker_client::BrokerContext;
use crate::engine::PendingBatch;
use crate::tools::{
    HubBotAction, PeerInfo, action_preview_lines_with_context, denial_message, evaluate_action,
    parse_tool_call,
};

/// Stands on every card that runs work as soon as it is approved.
pub(crate) const RUNS_AT_ONCE: &str = "승인하시면 다시 묻지 않고 바로 실행합니다.";
/// The broker takes this many characters in a card's summary.
const SUMMARY_MAX_CHARS: usize = 2_000;

pub(crate) const SCHEMA_HINT: &str = "승인되면 바로 실행할 도구 호출을 담은 JSON 배열 문자열. 승인 뒤 할 일이 정해져 있으면 꼭 넣는다: 카드에 그대로 보이고, 승인 한 번으로 실행되어 확인 카드를 또 올리지 않는다. 예: [{\"option\":\"3개만 정리\",\"tool\":\"send_message_to_bot\",\"args\":{\"bot_id\":\"...\",\"text\":\"...\"}}]. option은 options 중 하나를 글자 그대로(선택지가 없는 카드면 생략). 아무것도 하지 않는 선택지는 넣지 않는다. fields_json과 함께 쓸 수 없다";

/// One call bound to a choice of the card; `None` binds it to any approval.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct OnApprove {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub option: Option<String>,
    pub action: HubBotAction,
}

/// Whether approving a card may stand for the confirmation of this action.
/// Texts that need a full read, such as skills, keep their own card.
pub(crate) fn can_be_bound(action: &HubBotAction) -> bool {
    matches!(
        action,
        HubBotAction::UpsertBotSchedule { .. } | HubBotAction::UpdateBotScheduleStatus { .. }
    ) || matches!(
        action.action_kind(),
        ACTION_SAFE_OUTREACH | ACTION_TASK_MUTATION | ACTION_PEER_INFRA | ACTION_ROOM_OR_ROUTINE
    ) && !matches!(
        action,
        HubBotAction::CreateCustomSkill { .. }
            | HubBotAction::UpdateCustomSkill { .. }
            | HubBotAction::UpdateOperatorManualNote { .. }
            | HubBotAction::ChangeConnection { .. }
    )
}

pub(crate) fn parse(items: &[Value]) -> Result<Vec<OnApprove>, String> {
    if items.len() > HUBBOT_MAX_STAGED_BATCH as usize {
        return Err(format!(
            "on_approve_json은 최대 {HUBBOT_MAX_STAGED_BATCH}건입니다."
        ));
    }
    items
        .iter()
        .enumerate()
        .map(|(index, item)| {
            let at = index + 1;
            let tool = item.get("tool").and_then(Value::as_str).unwrap_or_default();
            let args = item.get("args").cloned().unwrap_or_default();
            // Checked by name first: a card inside a card would nest without end.
            if tool.trim() == "create_decision_card" {
                return Err(format!(
                    "on_approve_json {at}번째에는 결정 카드를 넣을 수 없습니다."
                ));
            }
            let action = parse_tool_call(tool, &args)
                .map_err(|error| format!("on_approve_json {at}번째 호출 오류: {error}"))?;
            if !can_be_bound(&action) {
                return Err(format!(
                    "on_approve_json {at}번째 도구 '{}'은(는) 승인 카드에 묶을 수 없습니다.",
                    action.tool_name()
                ));
            }
            Ok(OnApprove {
                option: item
                    .get("option")
                    .and_then(Value::as_str)
                    .map(str::trim)
                    .filter(|option| !option.is_empty())
                    .map(str::to_owned),
                action,
            })
        })
        .collect()
}

/// The card's summary with everything an approval runs, or why it cannot be
/// bound. `other_card` is a card whose answer does not come back to HubBot as a
/// plain choice.
pub(crate) fn card_summary(
    bound: &[OnApprove],
    summary: &str,
    options: &[String],
    other_card: bool,
    peers: &[PeerInfo],
    context: &BrokerContext,
) -> Result<String, String> {
    if other_card {
        return Err("on_approve_json은 입력 칸이 없는 허브봇 자신의 카드에서만 쓸 수 있습니다. 빼고 다시 부르세요.".to_owned());
    }
    let mut lines = vec![RUNS_AT_ONCE.to_owned()];
    for item in bound {
        match &item.option {
            Some(option) if !options.iter().any(|known| known.trim() == option) => {
                return Err(format!(
                    "on_approve_json의 option '{option}'이(가) options에 없습니다. 글자 그대로 맞춰 다시 부르세요."
                ));
            }
            None if !options.is_empty() => {
                return Err(
                    "선택지가 있는 카드는 on_approve_json마다 option을 적어야 합니다.".to_owned(),
                );
            }
            _ => {}
        }
        if evaluate_action(&item.action, peers, true, true, false, false) != DECISION_ALLOW {
            return Err(denial_message(&item.action, peers));
        }
        let preview =
            action_preview_lines_with_context(&item.action, peers, Some(context)).join("\n  ");
        lines.push(match &item.option {
            Some(option) => format!("- '{option}' → {preview}"),
            None => format!("- {preview}"),
        });
    }
    let text = format!("{}\n\n{}", summary.trim(), lines.join("\n"))
        .trim()
        .to_owned();
    // The broker counts UTF-16 units, as JavaScript does.
    if text.encode_utf16().count() > SUMMARY_MAX_CHARS {
        return Err(format!(
            "카드 글이 {SUMMARY_MAX_CHARS}자를 넘습니다. summary를 줄이거나 할 일을 나눠 다시 부르세요."
        ));
    }
    Ok(text)
}

/// One stored batch per choice, in the order of the card.
pub(crate) fn batches(
    approval_id: i64,
    request: &str,
    room_id: &str,
    bound: &[OnApprove],
    now: u64,
) -> Vec<PendingBatch> {
    let mut out: Vec<PendingBatch> = Vec::new();
    for item in bound {
        if let Some(batch) = out.iter_mut().find(|batch| batch.option == item.option) {
            batch.actions.push(item.action.clone());
            continue;
        }
        out.push(PendingBatch {
            id: format!("approve-{approval_id}-{now}-{}", out.len()),
            room_id: room_id.to_owned(),
            actions: vec![item.action.clone()],
            request_text: request.to_owned(),
            created_at_ms: now,
            option: item.option.clone(),
            ..PendingBatch::default()
        });
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn peers() -> Vec<PeerInfo> {
        crate::tools::parse_peer_infos(&[
            json!({"id": "bot1", "display_name": "헌터", "kind": "openbot", "role": "openbot", "status": "online"}),
            json!({"id": "ceo", "display_name": "대표", "kind": "peer", "role": "human"}),
        ])
    }

    fn tell(option: Option<&str>, bot: &str) -> Value {
        json!({"option": option, "tool": "send_message_to_bot", "args": {"bot_id": bot, "text": "미사용 3개를 정리해 주세요"}})
    }

    #[test]
    fn the_card_shows_what_each_choice_runs() {
        let options = vec!["3개 정리".to_owned(), "보류".to_owned()];
        let bound = parse(&[tell(Some("3개 정리"), "헌터")]).unwrap();
        let text = card_summary(
            &bound,
            "16일 이상 안 쓴 봇입니다.",
            &options,
            false,
            &peers(),
            &BrokerContext::default(),
        )
        .unwrap();
        assert!(text.starts_with("16일 이상 안 쓴 봇입니다."));
        assert!(text.contains("바로 실행합니다"));
        assert!(
            text.contains("'3개 정리' → 헌터에게 메시지를 보냅니다"),
            "{text}"
        );
        assert!(text.contains("미사용 3개를 정리해 주세요"));
        let stored = batches(96, "정리", "direct:hubbot", &bound, 5);
        assert_eq!(stored.len(), 1);
        assert_eq!(stored[0].option.as_deref(), Some("3개 정리"));
    }

    #[test]
    fn what_cannot_be_trusted_to_one_press_is_refused() {
        let check = |item: Value, options: &[&str], other: bool| {
            let options: Vec<String> = options.iter().map(|text| text.to_string()).collect();
            parse(&[item]).and_then(|bound| {
                card_summary(
                    &bound,
                    "",
                    &options,
                    other,
                    &peers(),
                    &BrokerContext::default(),
                )
            })
        };
        assert!(check(tell(None, "헌터"), &[], false).is_ok());
        // Another bot's card, or one with input fields.
        assert!(check(tell(None, "헌터"), &[], true).is_err());
        // A choice the card does not have, or none on a card with choices.
        assert!(check(tell(Some("정리"), "헌터"), &["보류", "진행"], false).is_err());
        assert!(check(tell(None, "헌터"), &["보류", "진행"], false).is_err());
        // Not one of our bots.
        assert!(check(tell(None, "대표"), &[], false).is_err());
        assert!(check(tell(None, "없는봇"), &[], false).is_err());
        for (tool, args) in [
            ("create_decision_card", json!({"title": "또 묻기"})),
            (
                "decide_approval",
                json!({"approval_id": 3, "decision": "approve"}),
            ),
            ("list_peers", json!({})),
            ("start_background_job", json!({"title": "a", "prompt": "b"})),
            (
                "create_custom_skill",
                json!({"slug": "abc-def", "name": "이름", "prompt": "지침"}),
            ),
        ] {
            assert!(
                parse(&[json!({"tool": tool, "args": args})]).is_err(),
                "{tool} must not be bound"
            );
        }
    }

    #[test]
    fn a_card_too_long_to_read_is_refused() {
        let bound = parse(&[tell(None, "헌터")]).unwrap();
        let long = "가".repeat(1_990);
        let result = card_summary(
            &bound,
            &long,
            &[],
            false,
            &peers(),
            &BrokerContext::default(),
        );
        assert!(result.is_err());
    }
}
