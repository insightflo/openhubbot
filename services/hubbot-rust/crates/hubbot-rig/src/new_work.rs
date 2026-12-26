//! Setting up new work on one confirmation card: the bot that owns it, the
//! room, and the first task.
//!
//! The model decides who fits and what the work is. This module only makes the
//! calls of one round fit together: a task may name a bot or a room that the
//! same card is about to create, and a room for work is not staged without one.

use std::collections::HashSet;

use serde_json::{Value, json};

use crate::broker_client::BrokerContext;
use crate::tools::{HUBBOT_ID, HubBotAction, PeerInfo, is_hubbot_owner_target, resolve_peer};

/// Tool result for a room that would be left without a task.
pub(crate) const ROOM_WITHOUT_WORK: &str = "방을 만들지 않았습니다. 방만 있으면 맡은 봇도 할 일도 없습니다. 새 일을 시작할 방이면 create_room과 create_and_assign_task를 같은 턴에 함께 부르세요. 담당은 에이전트 봇 목록의 담당=·역할·진행 업무 수(tasks=)를 보고 고르고, 맞는 봇이 없으면 list_host_capabilities로 확인해 register_host_agent나 add_host_cli_bot도 같은 턴에 부르고 그 새 별칭을 bot_id에 넣으세요. 첫 할 일을 정할 수 없으면 담당 후보를 들어 그 한 가지만 물으세요. 업무 없이 대화만 할 방이면 talk_only=true로 다시 부르세요.";

/// Tool result for a task whose room was refused in the same round.
pub(crate) const ROOM_NOT_READY: &str =
    "이 업무를 둘 방을 만들지 못해 업무도 만들지 않았습니다. 방 오류를 고쳐 함께 다시 부르세요.";

/// Tool result for a new owner that its host could not bring up now.
const HOST_CANNOT_HIRE: &str = "이 호스트에는 지금 허브가 새 봇을 띄울 수 없어(꺼져 있거나 설치된 CLI를 알려 오지 않음) 새 봇이 일을 받지 못합니다. list_host_capabilities로 다시 고르세요. ① 등록 안 된 하위 에이전트가 있으면 register_host_agent ② 없으면 지금 있는 봇 중 일에 가장 가까운 봇에게 맡기고, 새 봇이 꼭 필요하면 어느 PC에서 만들어야 하는지 사용자에게 알리세요. 업무는 어느 쪽이든 함께 만드세요.";

/// Alias of the bot this action adds and that can own work once it is listed.
pub(crate) fn hired_alias(action: &HubBotAction) -> Option<&str> {
    match action {
        HubBotAction::RegisterHostAgent { alias, .. } => alias.as_deref(),
        HubBotAction::AddHostCliBot { alias, enabled, .. } if *enabled != Some(false) => {
            Some(alias.as_str())
        }
        _ => None,
    }
    .map(str::trim)
    .filter(|alias| !alias.is_empty())
}

/// New bots of this round that the rest of it already counts on.
pub(crate) fn hires_with_work<T>(calls: &[(T, HubBotAction)]) -> HashSet<String> {
    calls
        .iter()
        .filter_map(|(_, action)| hired_alias(action))
        .filter(|alias| calls.iter().any(|(_, action)| refers_to_bot(action, alias)))
        .map(str::to_owned)
        .collect()
}

/// Whether work on this card counts on a CLI bot that its host must start.
pub(crate) fn needs_host_start(action: &HubBotAction, waiting: &HashSet<String>) -> bool {
    matches!(action, HubBotAction::AddHostCliBot { alias, .. } if waiting.contains(alias.trim()))
}

/// Why this host cannot start the new bot now. Judged on live rows: a host that
/// can start CLI bots says so by reporting what it has installed.
pub(crate) fn host_refusal(action: &HubBotAction, live_peers: &[PeerInfo]) -> Option<&'static str> {
    let HubBotAction::AddHostCliBot { host_id, .. } = action else {
        return None;
    };
    // An unknown host gets its own message from the live preflight.
    let host = resolve_peer(host_id, live_peers)?;
    let offline = host
        .status
        .as_deref()
        .is_some_and(|status| status.trim().eq_ignore_ascii_case("offline"));
    let can_start = crate::tools::host_installed_clis(host).is_some_and(|clis| !clis.is_empty());
    (offline || !can_start).then_some(HOST_CANNOT_HIRE)
}

/// Bots, then rooms, then everything that may refer to them.
fn setup_rank(action: &HubBotAction) -> u8 {
    match action {
        HubBotAction::RegisterHostAgent { .. } | HubBotAction::AddHostCliBot { .. } => 0,
        HubBotAction::CreateRoom { .. } => 1,
        _ => 2,
    }
}

fn is_human(target: &str, peers: &[PeerInfo]) -> bool {
    crate::tools::classify_target_peer(target, peers) == hubbot_policy_core::TARGET_HUMAN
}

fn same_target(left: &str, right: &str, peers: &[PeerInfo]) -> bool {
    let (left, right) = (left.trim(), right.trim());
    left.eq_ignore_ascii_case(right)
        || matches!(
            (resolve_peer(left, peers), resolve_peer(right, peers)),
            (Some(a), Some(b)) if a.id == b.id
        )
}

/// Orders one round's calls and ties its tasks to the rooms it creates.
///
/// A task finds its room by the name the model gave; with a single new work
/// room, a task that names none belongs there. The room then gets a fixed id,
/// the owners as members, and HubBot, so the card already shows who is in it.
/// Returns the ids of the rooms that tasks of this round depend on.
pub(crate) fn arrange_round<T>(
    calls: &mut [(T, HubBotAction)],
    peers: &[PeerInfo],
    mut next_room_id: impl FnMut() -> String,
) -> HashSet<String> {
    let mut linked = HashSet::new();
    // Without a task nothing refers to a new bot or room, so the order stays.
    let split = if calls
        .iter()
        .any(|(_, action)| matches!(action, HubBotAction::CreateAndAssignTask { .. }))
    {
        calls.sort_by_key(|(_, action)| setup_rank(action));
        calls.partition_point(|(_, action)| setup_rank(action) < 2)
    } else {
        calls.len()
    };
    let (setup, rest) = calls.split_at_mut(split);
    let only_work_room = setup
        .iter()
        .filter(|(_, action)| {
            matches!(
                action,
                HubBotAction::CreateRoom {
                    talk_only: false,
                    ..
                }
            )
        })
        .count()
        == 1;

    for (_, action) in setup.iter_mut() {
        let HubBotAction::CreateRoom {
            name,
            members,
            id,
            talk_only,
            ..
        } = action
        else {
            continue;
        };
        for (_, task) in rest.iter_mut() {
            let HubBotAction::CreateAndAssignTask {
                bot_id,
                parent_room_id,
                open_room,
                ..
            } = task
            else {
                continue;
            };
            let wanted = parent_room_id.as_deref().map(str::trim).unwrap_or_default();
            let belongs = if wanted.is_empty() {
                only_work_room && !*talk_only
            } else {
                wanted.eq_ignore_ascii_case(name.trim())
                    || id.as_deref().is_some_and(|id| id.trim() == wanted)
            };
            if !belongs {
                continue;
            }
            let room_id = id.get_or_insert_with(&mut next_room_id).clone();
            *parent_room_id = Some(room_id.clone());
            // The new room is where this work happens; no second one per task.
            *open_room = false;
            linked.insert(room_id);
            if let Some(owner) = bot_id
                .as_deref()
                .map(str::trim)
                .filter(|owner| !owner.is_empty() && !is_hubbot_owner_target(owner))
                && !members
                    .iter()
                    .any(|member| same_target(member, owner, peers))
            {
                members.push(owner.to_owned());
            }
        }
        // HubBot runs work rooms, and it is the only one left to answer in a
        // room of people. An empty list stays empty so the preflight names it.
        let has_hubbot = members.iter().any(|member| is_hubbot_owner_target(member));
        let only_people = members.iter().all(|member| is_human(member, peers));
        if !members.is_empty() && !has_hubbot && (!*talk_only || only_people) {
            members.push(HUBBOT_ID.to_owned());
        }
    }
    linked
}

/// Whether this round gives the room a task (see [`arrange_round`]).
pub(crate) fn room_has_work(action: &HubBotAction, linked: &HashSet<String>) -> bool {
    match action {
        HubBotAction::CreateRoom { talk_only, id, .. } => {
            *talk_only || id.as_ref().is_some_and(|id| linked.contains(id))
        }
        _ => true,
    }
}

/// The new room a task of this round belongs to.
pub(crate) fn linked_room<'a>(
    action: &HubBotAction,
    linked: &'a HashSet<String>,
) -> Option<&'a String> {
    let HubBotAction::CreateAndAssignTask {
        parent_room_id: Some(room),
        ..
    } = action
    else {
        return None;
    };
    linked.get(room)
}

/// Whether an action refers to the bot with this alias.
pub(crate) fn refers_to_bot(action: &HubBotAction, alias: &str) -> bool {
    let is_alias = |target: &str| target.trim().eq_ignore_ascii_case(alias.trim());
    match action {
        HubBotAction::CreateRoom { members, .. } => members.iter().any(|m| is_alias(m)),
        HubBotAction::CreateAndAssignTask { bot_id, .. } => bot_id.as_deref().is_some_and(is_alias),
        HubBotAction::SendMessageToBot { bot_id, .. }
        | HubBotAction::UpsertBotSchedule { bot_id, .. } => is_alias(bot_id),
        _ => false,
    }
}

/// The room this action creates.
pub(crate) fn room_id(action: &HubBotAction) -> Option<String> {
    match action {
        HubBotAction::CreateRoom { id, .. } => id.clone(),
        _ => None,
    }
}

/// Whether the action needs a bot or room that is still on the staged card.
pub(crate) fn waits_for(action: &HubBotAction, staged: &[HubBotAction]) -> bool {
    let parent = match action {
        HubBotAction::CreateAndAssignTask { parent_room_id, .. } => parent_room_id.as_deref(),
        _ => None,
    };
    staged.iter().any(|earlier| {
        hired_alias(earlier).is_some_and(|alias| refers_to_bot(action, alias))
            || parent.is_some_and(|parent| room_id(earlier).as_deref() == Some(parent))
    })
}

/// Lets the rest of the round name a bot that the same card will add.
pub(crate) fn plan_bot(action: &HubBotAction, context: &mut BrokerContext) {
    let Some(alias) = hired_alias(action) else {
        return;
    };
    let role = match action {
        HubBotAction::RegisterHostAgent { role, .. } => role.as_deref(),
        _ => None,
    };
    context.peers.push(json!({
        "id": alias,
        "alias": alias,
        "display_name": alias,
        "kind": "openbot",
        "peer_category": "agent_bot",
        "role": role.unwrap_or("openbot"),
        "status": "pending",
    }));
}

/// Whether every one of these peer rows already lists the new bot.
pub(crate) fn lists_bot(rows: &[Value], alias: &str) -> bool {
    resolve_peer(alias, &crate::tools::parse_peer_infos(rows)).is_some()
}

/// What the card does when the new bot did not come up in time: HubBot keeps
/// the task, so it is never without an owner, and the task says who it is for.
pub(crate) fn hold_for_missing_bot(action: &HubBotAction, alias: &str) -> HubBotAction {
    let mut held = action.clone();
    match &mut held {
        HubBotAction::CreateRoom { members, .. } => {
            members.retain(|member| !member.trim().eq_ignore_ascii_case(alias.trim()));
        }
        HubBotAction::CreateAndAssignTask {
            bot_id,
            description,
            ..
        } => {
            *bot_id = Some(HUBBOT_ID.to_owned());
            let note = format!("담당 예정: {} (새 봇, 아직 연결 전)", alias.trim());
            *description = Some(match description.take() {
                Some(text) if !text.trim().is_empty() => format!("{}\n\n{note}", text.trim_end()),
                _ => note,
            });
        }
        _ => {}
    }
    held
}

#[cfg(test)]
mod tests {
    use super::*;

    fn peers() -> Vec<PeerInfo> {
        crate::tools::parse_peer_infos(&[
            json!({"id": "owner-1", "alias": "대표", "role": "human", "kind": "peer"}),
            json!({"id": "bot-1", "alias": "알파", "role": "openbot", "kind": "openbot"}),
        ])
    }

    fn room(name: &str, members: &[&str], talk_only: bool) -> HubBotAction {
        HubBotAction::CreateRoom {
            name: name.to_owned(),
            members: members.iter().map(|m| (*m).to_owned()).collect(),
            id: None,
            bot_relay: false,
            talk_only,
        }
    }

    fn task(bot: Option<&str>, room: Option<&str>) -> HubBotAction {
        HubBotAction::CreateAndAssignTask {
            title: "첫 업무".to_owned(),
            description: None,
            bot_id: bot.map(str::to_owned),
            due_at: None,
            scheduled_at: None,
            duration_min: None,
            theme: None,
            open_room: true,
            parent_room_id: room.map(str::to_owned),
        }
    }

    fn hire(alias: &str) -> HubBotAction {
        HubBotAction::AddHostCliBot {
            host_id: "host-1".to_owned(),
            alias: alias.to_owned(),
            cli: "claude".to_owned(),
            cwd: None,
            agent_id: None,
            auto_approve: None,
            enabled: None,
        }
    }

    fn arrange(actions: Vec<HubBotAction>) -> (Vec<HubBotAction>, HashSet<String>) {
        let mut serial = 0;
        let mut calls: Vec<((), HubBotAction)> = actions.into_iter().map(|a| ((), a)).collect();
        let linked = arrange_round(&mut calls, &peers(), || {
            serial += 1;
            format!("grp:new-{serial}")
        });
        (calls.into_iter().map(|(_, a)| a).collect(), linked)
    }

    fn members_of(action: &HubBotAction) -> Vec<&str> {
        let HubBotAction::CreateRoom { members, .. } = action else {
            panic!("room expected: {action:?}");
        };
        members.iter().map(String::as_str).collect()
    }

    #[test]
    fn a_new_bot_room_and_tasks_become_one_ordered_setup() {
        let (actions, linked) = arrange(vec![
            task(Some("새담당"), Some("새 일방")),
            task(Some("알파"), None),
            room("새 일방", &["대표"], false),
            hire("새담당"),
        ]);
        assert!(matches!(actions[0], HubBotAction::AddHostCliBot { .. }));
        assert_eq!(
            members_of(&actions[1]),
            ["대표", "새담당", "알파", HUBBOT_ID]
        );
        assert_eq!(linked, HashSet::from(["grp:new-1".to_owned()]));
        for action in &actions[2..] {
            let HubBotAction::CreateAndAssignTask {
                parent_room_id,
                open_room,
                ..
            } = action
            else {
                panic!("task expected: {action:?}");
            };
            assert_eq!(parent_room_id.as_deref(), Some("grp:new-1"));
            assert!(!open_room);
        }
        assert!(room_has_work(&actions[1], &linked));
    }

    #[test]
    fn a_work_room_without_a_task_is_not_ready_but_a_talk_room_is() {
        let (actions, linked) = arrange(vec![room("새 일방", &["대표"], false)]);
        assert!(!room_has_work(&actions[0], &linked));

        // A room of people only still gets someone who answers.
        let (actions, linked) = arrange(vec![room("수다방", &["대표"], true)]);
        assert!(room_has_work(&actions[0], &linked));
        assert_eq!(members_of(&actions[0]), ["대표", HUBBOT_ID]);

        let (actions, _) = arrange(vec![room("봇방", &["대표", "bot-1"], true)]);
        assert_eq!(members_of(&actions[0]), ["대표", "bot-1"]);
    }

    #[test]
    fn a_task_for_another_room_is_left_alone() {
        let (actions, linked) = arrange(vec![
            room("새 일방", &["대표"], false),
            task(Some("알파"), Some("grp:other")),
        ]);
        assert!(linked.is_empty());
        assert!(matches!(
            &actions[1],
            HubBotAction::CreateAndAssignTask { parent_room_id: Some(id), open_room: true, .. } if id == "grp:other"
        ));

        // Two new rooms: a task that names none is not guessed into one.
        let (_, linked) = arrange(vec![
            room("하나", &["대표"], false),
            room("둘", &["대표"], false),
            task(Some("알파"), None),
        ]);
        assert!(linked.is_empty());
    }

    #[test]
    fn the_owner_already_in_the_room_is_not_listed_twice() {
        let (actions, _) = arrange(vec![
            room("새 일방", &["대표", "bot-1", "허브봇"], false),
            task(Some("알파"), None),
        ]);
        assert_eq!(members_of(&actions[0]), ["대표", "bot-1", "허브봇"]);
    }

    #[test]
    fn a_host_that_cannot_start_a_bot_is_refused_only_for_waiting_work() {
        let calls = [((), hire("새담당")), ((), task(Some("새담당"), None))];
        let waiting = hires_with_work(&calls);
        assert!(needs_host_start(&calls[0].1, &waiting));
        assert!(!needs_host_start(
            &calls[0].1,
            &hires_with_work(&calls[..1])
        ));

        let host = |status: &str, capabilities: Value| {
            crate::tools::parse_peer_infos(&[json!({
                "id": "host-1", "kind": "openbot-host", "status": status,
                "host_capabilities": capabilities,
            })])
        };
        let installed = json!({"installed_clis": [{"cli": "claude", "installed": true}]});
        assert!(host_refusal(&calls[0].1, &host("online", installed.clone())).is_none());
        assert!(host_refusal(&calls[0].1, &host("offline", installed)).is_some());
        assert!(host_refusal(&calls[0].1, &host("online", json!({}))).is_some());
    }

    #[test]
    fn work_waits_with_hubbot_when_the_new_bot_does_not_come_up() {
        let held = hold_for_missing_bot(&task(Some("새담당"), None), "새담당");
        let HubBotAction::CreateAndAssignTask {
            bot_id,
            description,
            ..
        } = &held
        else {
            panic!("task expected");
        };
        assert_eq!(bot_id.as_deref(), Some(HUBBOT_ID));
        assert!(
            description
                .as_deref()
                .unwrap_or_default()
                .contains("담당 예정: 새담당")
        );

        let held = hold_for_missing_bot(&room("방", &["대표", "새담당"], false), "새담당");
        assert_eq!(members_of(&held), ["대표"]);
    }
}
