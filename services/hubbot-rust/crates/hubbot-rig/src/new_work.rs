//! Setting up new work on one confirmation card: the bot that owns it, the
//! room, and the first task.
//!
//! The model decides who fits and what the work is. This module only makes the
//! calls of one round fit together: a task may name a bot or a room that the
//! same card is about to create, and a room for work is not staged without one.

use std::collections::{HashMap, HashSet};

use serde_json::{Value, json};

use crate::bot_identity;
use crate::broker_client::BrokerContext;
use crate::tools::{
    HUBBOT_ID, HubBotAction, PeerInfo, is_hubbot_owner_target, peer_label_for, resolve_host_peer,
    resolve_peer,
};

/// The broker takes this many members in a room.
const ROOM_MEMBERS_MAX: usize = 64;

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
    let host = resolve_host_peer(host_id, live_peers)?;
    let offline = host
        .status
        .as_deref()
        .is_some_and(|status| status.trim().eq_ignore_ascii_case("offline"));
    let can_start = crate::tools::host_installed_clis(host).is_some_and(|clis| !clis.is_empty());
    (offline || !can_start).then_some(HOST_CANNOT_HIRE)
}

/// Aliases that change hands, then bots, then rooms, then everything that may
/// refer to them.
fn setup_rank(action: &HubBotAction) -> u8 {
    match action {
        HubBotAction::UpdatePeerProfile { alias: Some(_), .. } => 0,
        HubBotAction::RegisterHostAgent { .. } | HubBotAction::AddHostCliBot { .. } => 1,
        HubBotAction::CreateRoom { .. } => 2,
        _ => AFTER_SETUP,
    }
}

const AFTER_SETUP: u8 = 3;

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

/// Whether a call registers a bot without saying what to call it.
fn needs_alias(action: &HubBotAction) -> bool {
    matches!(action, HubBotAction::RegisterHostAgent { .. }) && hired_alias(action).is_none()
}

/// Whether this round registers an agent under a name that the bot of another
/// agent goes by.
pub(crate) fn wants_held_name<T>(calls: &[(T, HubBotAction)], peers: &[PeerInfo]) -> bool {
    calls.iter().any(|(_, action)| {
        let HubBotAction::RegisterHostAgent {
            agent_name, alias, ..
        } = action
        else {
            return false;
        };
        if alias.is_none() && agent_name.is_none() {
            // The call names no one, so any bot with a hidden name may be it.
            return peers.iter().any(|peer| {
                peer.alias
                    .as_deref()
                    .zip(peer.agent_name.as_deref())
                    .is_some_and(|(alias, own)| !bot_identity::says_name(alias, own))
            });
        }
        [alias, agent_name].into_iter().flatten().any(|name| {
            peers.iter().any(|peer| {
                goes_by(peer, name)
                    && peer
                        .agent_name
                        .as_deref()
                        .is_some_and(|own| !bot_identity::is_called(own, name))
            })
        })
    })
}

fn goes_by(peer: &PeerInfo, name: &str) -> bool {
    peer.alias
        .as_deref()
        .is_some_and(|alias| alias.trim().eq_ignore_ascii_case(name.trim()))
}

/// An agent registered under its own name gets that name, also when a bot of
/// another agent goes by it: that one takes back the name of its own agent, on
/// the same card. `live_peers` then shows who goes by which alias.
pub(crate) fn free_names<T: Default>(
    calls: &mut Vec<(T, HubBotAction)>,
    live_peers: &mut [PeerInfo],
) {
    let mut freed = Vec::new();
    for (_, action) in calls.iter() {
        let HubBotAction::RegisterHostAgent {
            host_id,
            agent_id,
            alias,
            ..
        } = action
        else {
            continue;
        };
        let Some(own) = resolve_host_peer(host_id, live_peers)
            .and_then(|host| crate::tools::host_agent_name(host, agent_id))
        else {
            continue;
        };
        let wanted = match alias.as_deref().map(str::trim) {
            Some(alias) if !alias.is_empty() => alias.to_owned(),
            _ => crate::tools::default_bot_alias(own),
        };
        let Some(holder) = live_peers.iter().position(|peer| goes_by(peer, &wanted)) else {
            continue;
        };
        let back = live_peers[holder]
            .agent_name
            .as_deref()
            .filter(|name| {
                bot_identity::is_called(own, &wanted) && !bot_identity::is_called(name, &wanted)
            })
            .map(crate::tools::default_bot_alias)
            .filter(|name| !name.is_empty());
        let Some(back) = back else {
            continue;
        };
        // The model may have settled this itself.
        let settled = calls.iter().find_map(|(_, action)| match action {
            HubBotAction::UpdatePeerProfile {
                peer_id,
                alias: Some(alias),
                ..
            } if resolve_peer(peer_id, live_peers)
                .is_some_and(|peer| peer.id == live_peers[holder].id)
                && !alias.trim().is_empty()
                && !alias.trim().eq_ignore_ascii_case(&wanted) =>
            {
                Some(alias.clone())
            }
            _ => None,
        });
        let next = settled.clone().unwrap_or_else(|| {
            let taken = |name: &str| {
                crate::tools::is_reserved_alias(name)
                    || live_peers
                        .iter()
                        .any(|peer| goes_by(peer, name) || peer.id.eq_ignore_ascii_case(name))
            };
            std::iter::once(back.clone())
                .chain((2..).map(|serial| format!("{back} {serial}")))
                .find(|name| !taken(name))
                .unwrap_or_default()
        });
        if settled.is_none() {
            freed.push((
                T::default(),
                HubBotAction::UpdatePeerProfile {
                    peer_id: live_peers[holder].id.clone(),
                    alias: Some(next.clone()),
                    role: None,
                    summary: None,
                },
            ));
        }
        live_peers[holder].alias = Some(next);
    }
    calls.extend(freed);
}

/// Whether this round registers a bot by its host's name for it while other
/// calls may already be using that name.
pub(crate) fn has_unnamed_bot<T>(calls: &[(T, HubBotAction)]) -> bool {
    calls.iter().any(|(_, action)| needs_alias(action))
        && calls.iter().any(|(_, action)| {
            matches!(
                action,
                HubBotAction::CreateRoom { .. }
                    | HubBotAction::UpdateRoom { .. }
                    | HubBotAction::CreateAndAssignTask { .. }
                    | HubBotAction::SendMessageToBot { .. }
                    | HubBotAction::UpsertBotSchedule { .. }
            )
        })
}

/// Gives every unnamed registration of this round the alias it will get, and
/// points the calls that used the agent's own name or id at that alias.
/// A registration that cannot go through stays as it is: its preflight says why.
pub(crate) fn name_new_bots<T>(calls: &mut [(T, HubBotAction)], live_peers: &[PeerInfo]) {
    let mut taken: HashSet<String> = calls
        .iter()
        .filter_map(|(_, action)| hired_alias(action))
        .chain(live_peers.iter().map(|peer| peer.id.as_str()))
        .chain(live_peers.iter().filter_map(|peer| peer.alias.as_deref()))
        .map(|name| name.trim().to_lowercase())
        .collect();
    // `None`: two new bots share this name, so it says nothing about which.
    let mut aliases = HashMap::<String, Option<String>>::new();
    for (_, action) in calls.iter_mut() {
        if !needs_alias(action) {
            continue;
        }
        let HubBotAction::RegisterHostAgent {
            host_id,
            agent_id,
            alias,
            ..
        } = action
        else {
            continue;
        };
        let Some(host) = resolve_host_peer(host_id, live_peers) else {
            continue;
        };
        let Ok(base) =
            crate::tools::live_register_host_agent_alias(host, agent_id, None, live_peers)
        else {
            continue;
        };
        let mut name = base.clone();
        for serial in 2.. {
            if taken.insert(name.to_lowercase()) {
                break;
            }
            name = format!("{base} {serial}");
        }
        for known in [
            Some(agent_id.trim()),
            crate::tools::host_agent_name(host, agent_id),
        ]
        .into_iter()
        .flatten()
        {
            // A name that a listed bot already answers to stays that bot's.
            if bot_identity::current_match(known, live_peers.iter()).is_some() {
                continue;
            }
            aliases
                .entry(known.to_lowercase())
                .and_modify(|alias| {
                    if alias.as_ref() != Some(&name) {
                        *alias = None;
                    }
                })
                .or_insert_with(|| Some(name.clone()));
        }
        *alias = Some(name);
    }
    if aliases.is_empty() {
        return;
    }
    let rename = |target: &mut String| {
        if let Some(Some(alias)) = aliases.get(&target.trim().to_lowercase()) {
            target.clone_from(alias);
        }
    };
    for (_, action) in calls.iter_mut() {
        match action {
            HubBotAction::CreateRoom { members, .. } => members.iter_mut().for_each(rename),
            HubBotAction::UpdateRoom {
                members,
                add_members,
                ..
            } => [members, add_members]
                .into_iter()
                .flatten()
                .flatten()
                .for_each(rename),
            HubBotAction::CreateAndAssignTask {
                bot_id: Some(bot_id),
                ..
            }
            | HubBotAction::SendMessageToBot { bot_id, .. }
            | HubBotAction::UpsertBotSchedule { bot_id, .. } => rename(bot_id),
            _ => {}
        }
    }
}

/// Orders one round's calls and ties its tasks to the rooms it creates.
///
/// A task finds its room by the name the model gave; with a single new work
/// room, a task that names none belongs there. The room then gets a fixed id,
/// the owners as members, the person who asked, and HubBot, so the card already
/// shows who is in it.
/// Returns the ids of the rooms that tasks of this round depend on.
pub(crate) fn arrange_round<T>(
    calls: &mut [(T, HubBotAction)],
    peers: &[PeerInfo],
    requester: &str,
    mut next_room_id: impl FnMut() -> String,
) -> HashSet<String> {
    let mut linked = HashSet::new();
    // When nothing refers to a new bot or room, the model's order stays.
    let split = if !hires_with_work(calls).is_empty()
        || calls
            .iter()
            .any(|(_, action)| matches!(action, HubBotAction::CreateAndAssignTask { .. }))
        || [0, 1]
            .iter()
            .all(|rank| calls.iter().any(|(_, action)| setup_rank(action) == *rank))
    {
        calls.sort_by_key(|(_, action)| setup_rank(action));
        calls.partition_point(|(_, action)| setup_rank(action) < AFTER_SETUP)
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
        // Whoever asked for the room is in it, unless the model named people.
        if (1..ROOM_MEMBERS_MAX).contains(&members.len())
            && is_human(requester, peers)
            && !members.iter().any(|member| is_human(member, peers))
        {
            members.insert(0, requester.to_owned());
        }
        // HubBot runs work rooms, and it is the only one left to answer in a
        // room of people. An empty list stays empty so the preflight names it.
        let has_hubbot = members.iter().any(|member| is_hubbot_owner_target(member));
        let only_people = members.iter().all(|member| is_human(member, peers));
        if (1..ROOM_MEMBERS_MAX).contains(&members.len())
            && !has_hubbot
            && (!*talk_only || only_people)
        {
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
        HubBotAction::UpdateRoom {
            members,
            add_members,
            ..
        } => [members, add_members]
            .into_iter()
            .flatten()
            .flatten()
            .any(|m| is_alias(m)),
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

/// Marks a row whose alias the same card will change.
const ALIAS_PLANNED: &str = "alias_planned";

/// Lets the rest of the round go by an alias that the same card gives a bot.
/// Returns whether the action does that.
pub(crate) fn plan_alias(action: &HubBotAction, context: &mut BrokerContext) -> bool {
    let HubBotAction::UpdatePeerProfile {
        peer_id,
        alias: Some(alias),
        ..
    } = action
    else {
        return false;
    };
    for row in &mut context.peers {
        if row.get("id").and_then(Value::as_str) == Some(peer_id.trim()) {
            row["alias"] = json!(alias.trim());
            row[ALIAS_PLANNED] = json!(true);
        }
    }
    true
}

/// Shows live rows with the aliases that this card has yet to change.
pub(crate) fn apply_planned_aliases(context: &BrokerContext, live_peers: &mut [PeerInfo]) {
    for row in &context.peers {
        if row.get(ALIAS_PLANNED).is_none() {
            continue;
        }
        let planned = PeerInfo::from_json(row);
        for peer in live_peers.iter_mut().filter(|peer| peer.id == planned.id) {
            peer.alias.clone_from(&planned.alias);
        }
    }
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
        "status": bot_identity::PLANNED,
    }));
}

/// Whether every one of these peer rows already lists the new bot.
pub(crate) fn lists_bot(rows: &[Value], alias: &str) -> bool {
    bot_identity::current_match(alias, crate::tools::parse_peer_infos(rows).iter()).is_some()
}

/// The action to run instead when the new bot did not come up in time. HubBot
/// keeps its tasks, so none is without an owner, and each says who it is for.
/// `None` when the action makes no sense without that bot.
pub(crate) fn hold_for_missing_bot(action: &HubBotAction, alias: &str) -> Option<HubBotAction> {
    let mut held = action.clone();
    match &mut held {
        HubBotAction::CreateRoom { members, .. } => {
            members.retain(|member| !member.trim().eq_ignore_ascii_case(alias.trim()));
            // Someone in the room still answers.
            if !members.iter().any(|member| is_hubbot_owner_target(member)) {
                members.push(HUBBOT_ID.to_owned());
            }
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
        HubBotAction::UpdateRoom {
            name,
            members,
            add_members,
            remove_members,
            bot_relay,
            ..
        } => {
            for list in [&mut *members, &mut *add_members] {
                if let Some(names) = list {
                    names.retain(|member| !member.trim().eq_ignore_ascii_case(alias.trim()));
                    if names.is_empty() {
                        *list = None;
                    }
                }
            }
            let nothing_left = name.is_none()
                && members.is_none()
                && add_members.is_none()
                && remove_members.is_none()
                && bot_relay.is_none();
            if nothing_left {
                return None;
            }
        }
        _ => return None,
    }
    Some(held)
}

/// What the person reads about a new bot that did not come up in time.
pub(crate) fn missing_bot_note(alias: &str, later: &[HubBotAction]) -> String {
    let holds_task = later.iter().any(|action| {
        matches!(action, HubBotAction::CreateAndAssignTask { .. }) && refers_to_bot(action, alias)
    });
    if holds_task {
        format!(
            "'{alias}'이(가) 아직 연결되지 않아, 맡길 업무는 우선 제가 담당으로 잡아 두겠습니다."
        )
    } else {
        format!("'{alias}'이(가) 아직 연결되지 않았습니다.")
    }
}

/// What an action that only that bot could take reports instead of running.
pub(crate) fn skipped_without_bot(alias: &str) -> String {
    format!("'{alias}'이(가) 아직 연결되지 않아 실행하지 않았습니다. 연결된 뒤 다시 맡겨 주세요.")
}

/// Whether a confirmed card added a bot but gave it nothing to do. The request
/// behind it is then most likely unfinished, so the turn goes on.
pub(crate) fn stops_at_hiring(actions: &[HubBotAction]) -> bool {
    actions.iter().any(|action| {
        matches!(action, HubBotAction::RegisterHostAgent { .. }) || hired_alias(action).is_some()
    }) && !actions.iter().any(|action| {
        matches!(
            action,
            HubBotAction::CreateAndAssignTask { .. }
                | HubBotAction::SendMessageToBot { .. }
                | HubBotAction::UpsertBotSchedule { .. }
        )
    })
}

/// What is left of a card that [`stops_at_hiring`].
#[derive(Clone, Debug, PartialEq)]
pub struct CarryOn {
    /// What the person asked for.
    pub request: String,
    /// The bots this card did add; once the turn goes on, those not listed yet.
    pub hired: Vec<HubBotAction>,
}

impl CarryOn {
    /// New bots that these calls count on.
    pub(crate) fn awaited_by(&self, actions: &[HubBotAction]) -> Vec<String> {
        self.hired
            .iter()
            .filter_map(hired_alias)
            .filter(|alias| actions.iter().any(|action| refers_to_bot(action, alias)))
            .map(str::to_owned)
            .collect()
    }

    /// A host brings a new bot up on its next contact. The rest of the request
    /// can name it already, as on a card that adds it.
    pub(crate) fn list_hired(&mut self, context: &mut BrokerContext) {
        self.hired.retain(|action| {
            hired_alias(action).is_some_and(|alias| !lists_bot(&context.peers, alias))
        });
        for action in &self.hired {
            plan_bot(action, context);
        }
    }
}

/// The turn that carries on after [`stops_at_hiring`].
pub(crate) fn carry_on_request(original: &str, result: &str) -> String {
    format!(
        "{}\n\n[방금 확인된 카드의 실행 결과]\n{}\n\n[이어서 할 일]\n위 요청에서 새 봇에게 맡긴 업무는 아직 없습니다. 요청에 이 봇이 할 일이 있으면 지금 create_and_assign_task로 맡기고, 그 일을 이어 갈 방이 필요하면 create_room도 같은 턴에 부르세요. 이 봇을 방에 초대하라는 요청인데 아직 방에 없으면 update_room으로 넣으세요. 실패한 단계는 이유를 고쳐 다시 부르세요. 요청이 봇 추가나 초대뿐이고 다 되었으면 도구 없이 결과를 한 문장으로 알리세요.",
        original.trim(),
        result.trim()
    )
}

/// The room this turn is held in, so "here" and "this room" mean something and
/// work agreed in it stays in it. Empty outside rooms with a member list.
pub(crate) fn current_room_block(
    context: &BrokerContext,
    room_id: &str,
    peers: &[PeerInfo],
    redact: impl Fn(&str) -> String,
) -> String {
    const MEMBERS: usize = 12;
    const TASKS: usize = 5;
    let text = |row: &Value, key: &str| {
        row.get(key)
            .and_then(Value::as_str)
            .map(|value| redact(value.trim()).replace(['\n', '\r'], " "))
            .unwrap_or_default()
    };
    let Some(room) = context
        .rooms
        .iter()
        .find(|room| room.get("id").and_then(Value::as_str) == Some(room_id))
    else {
        return String::new();
    };
    let ids = |row: &Value, key: &str| -> String {
        let all: Vec<&str> = row
            .get(key)
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .collect();
        let mut shown: Vec<String> = all
            .iter()
            .take(MEMBERS)
            .map(|id| redact(&peer_label_for(id, peers)).replace(['\n', '\r'], " "))
            .collect();
        match all.len() {
            0 => shown.push("없음".to_owned()),
            total if total > MEMBERS => shown.push(format!("외 {}", total - MEMBERS)),
            _ => {}
        }
        shown.join(", ")
    };
    let work: Vec<String> = context
        .tasks
        .iter()
        .filter(|task| {
            ["room_id", "parent_room_id"]
                .iter()
                .any(|key| task.get(*key).and_then(Value::as_str) == Some(room_id))
                && task.get("status").and_then(Value::as_str) != Some("done")
        })
        .take(TASKS)
        .map(|task| {
            format!(
                "#{} {} ({}, 담당 {})",
                task.get("id").and_then(Value::as_i64).unwrap_or_default(),
                text(task, "title").chars().take(60).collect::<String>(),
                text(task, "status"),
                ids(task, "assignees")
            )
        })
        .collect();
    let mut block = format!(
        "[지금 대화하는 방]\n이름: {} · id: {room_id}\n참여자: {}\n이 방에서 진행 중인 업무: {}",
        text(room, "name").chars().take(80).collect::<String>(),
        ids(room, "members"),
        if work.is_empty() {
            "없음".to_owned()
        } else {
            work.join(" / ")
        }
    );
    if room_id.starts_with("grp:") {
        block.push_str(
            "\n이 방에서 나온 새 일은 새 방을 만들지 말고 parent_room_id에 이 id를 넣어 업무로 만드세요.",
        );
    }
    block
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
        let linked = arrange_round(&mut calls, &peers(), "owner-1", || {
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
        let Some(HubBotAction::CreateAndAssignTask {
            bot_id,
            description,
            ..
        }) = &held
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

        // Someone still answers in the room, also when the bot was alone in it.
        for (members, left) in [
            (vec!["대표", "새담당"], vec!["대표", HUBBOT_ID]),
            (vec!["새담당"], vec![HUBBOT_ID]),
        ] {
            let held = hold_for_missing_bot(&room("방", &members, true), "새담당");
            assert_eq!(members_of(&held.expect("room")), left);
        }

        // An invitation goes on for the others; alone it is skipped.
        let invite = |names: &[&str]| HubBotAction::UpdateRoom {
            room_id: "grp:a".to_owned(),
            name: None,
            members: None,
            add_members: Some(names.iter().map(|name| (*name).to_owned()).collect()),
            remove_members: None,
            bot_relay: None,
        };
        assert_eq!(
            hold_for_missing_bot(&invite(&["알파", "새담당"]), "새담당"),
            Some(invite(&["알파"]))
        );
        assert_eq!(hold_for_missing_bot(&invite(&["새담당"]), "새담당"), None);

        let message = send("새담당");
        assert!(hold_for_missing_bot(&message, "새담당").is_none());
        // Only a held task is announced as held.
        assert!(!missing_bot_note("새담당", &[message]).contains("담당으로"));
        assert!(missing_bot_note("새담당", &[task(Some("새담당"), None)]).contains("담당으로"));
    }

    fn send(bot: &str) -> HubBotAction {
        crate::tools::parse_tool_call(
            "send_message_to_bot",
            &json!({"bot_id": bot, "text": "시작해 주세요"}),
        )
        .expect("message")
    }

    #[test]
    fn a_new_bot_comes_before_any_call_that_names_it() {
        let (actions, _) = arrange(vec![send("새담당"), hire("새담당")]);
        assert!(matches!(actions[0], HubBotAction::AddHostCliBot { .. }));
        // Nothing names this one, so the order stays.
        let (actions, _) = arrange(vec![send("알파"), hire("새담당")]);
        assert!(matches!(actions[1], HubBotAction::AddHostCliBot { .. }));
    }

    #[test]
    fn the_person_who_asked_is_in_the_new_room() {
        let (actions, _) = arrange(vec![
            room("새 일방", &["알파"], false),
            task(Some("알파"), None),
            room("봇방", &["알파"], true),
        ]);
        assert_eq!(members_of(&actions[0]), ["owner-1", "알파", HUBBOT_ID]);
        assert_eq!(members_of(&actions[1]), ["owner-1", "알파"]);
    }

    #[test]
    fn an_unnamed_registration_gets_a_usable_alias_that_the_task_follows() {
        let live = crate::tools::parse_peer_infos(&[json!({
            "id": "host-1", "alias": "서버", "kind": "openbot-host", "status": "online",
            "agents": [{"id": "agent-1", "name": "리서처(미등록)"}],
        })]);
        let register = HubBotAction::RegisterHostAgent {
            agent_name: None,
            alias_from_user: false,
            host_id: "서버".to_owned(),
            agent_id: "agent-1".to_owned(),
            alias: None,
            role: None,
            summary: None,
        };
        let mut calls = vec![
            ((), task(Some("리서처(미등록)"), None)),
            ((), task(Some("agent-1"), None)),
            ((), register),
        ];
        name_new_bots(&mut calls, &live);
        assert_eq!(hired_alias(&calls[2].1), Some("리서처 미등록"));
        assert!(refers_to_bot(&calls[0].1, "리서처 미등록"));
        assert!(refers_to_bot(&calls[1].1, "리서처 미등록"));
    }

    #[test]
    fn two_new_bots_of_one_round_never_share_an_alias() {
        let live = crate::tools::parse_peer_infos(&[
            json!({
                "id": "host-1", "alias": "서버", "kind": "openbot-host", "status": "online",
                "agents": [{"id": "a", "name": "리서처(팀)"}, {"id": "b", "name": "리서처[팀]"}, {"id": "c", "name": "리서처(팀)"}],
            }),
            json!({"id": "old", "alias": "리서처 팀 2", "kind": "openbot", "role": "openbot"}),
        ]);
        let register = |agent: &str| HubBotAction::RegisterHostAgent {
            agent_name: None,
            alias_from_user: false,
            host_id: "서버".to_owned(),
            agent_id: agent.to_owned(),
            alias: None,
            role: None,
            summary: None,
        };
        let mut calls = vec![
            ((), register("a")),
            ((), register("b")),
            ((), register("c")),
            ((), task(Some("b"), None)),
            ((), task(Some("리서처(팀)"), None)),
        ];
        name_new_bots(&mut calls, &live);
        let names: Vec<_> = calls[..3].iter().map(|(_, a)| hired_alias(a)).collect();
        assert_eq!(
            names,
            [Some("리서처 팀"), Some("리서처 팀 3"), Some("리서처 팀 4")]
        );
        assert!(refers_to_bot(&calls[3].1, "리서처 팀 3"));
        // Two of them carry this name: it is not guessed into one.
        assert!(refers_to_bot(&calls[4].1, "리서처(팀)"));
    }

    #[test]
    fn a_held_name_is_freed_once_and_without_taking_another() {
        let host = json!({"id": "host-1", "alias": "랩", "kind": "openbot-host", "status": "online", "agents": [
            {"id": "agent-1", "name": "화가"}, {"id": "agent-2", "name": "기획"}
        ]});
        let holder = |own: &str| {
            json!({"id": "bot-1", "alias": "기획", "agent_name": own, "kind": "openbot",
            "host_id": "host-1", "agent_id": "agent-1"})
        };
        let register = || HubBotAction::RegisterHostAgent {
            host_id: "랩".to_owned(),
            agent_id: "agent-2".to_owned(),
            agent_name: None,
            alias: None,
            alias_from_user: false,
            role: None,
            summary: None,
        };
        let rename = |alias: &str| HubBotAction::UpdatePeerProfile {
            peer_id: "기획".to_owned(),
            alias: Some(alias.to_owned()),
            role: None,
            summary: None,
        };
        let aliases = |rows: &[Value], extra: Vec<HubBotAction>| -> Vec<String> {
            let mut live = crate::tools::parse_peer_infos(rows);
            let mut calls: Vec<((), HubBotAction)> = extra
                .into_iter()
                .chain([register()])
                .map(|a| ((), a))
                .collect();
            assert!(
                wants_held_name(&calls, &live) || live[0].agent_name.as_deref() == Some("기획")
            );
            free_names(&mut calls, &mut live);
            calls
                .into_iter()
                .filter_map(|(_, action)| match action {
                    HubBotAction::UpdatePeerProfile { alias, .. } => alias,
                    _ => None,
                })
                .collect()
        };
        assert_eq!(aliases(&[holder("화가"), host.clone()], vec![]), ["화가"]);
        // The name it goes back to may be another bot's id.
        let other = json!({"id": "화가", "alias": "다른 봇", "kind": "openbot"});
        assert_eq!(
            aliases(&[holder("화가"), host.clone(), other], vec![]),
            ["화가 2"]
        );
        // Settled by the model, unless its call leaves the name where it is.
        assert_eq!(
            aliases(&[holder("화가"), host.clone()], vec![rename("디자이너")]),
            ["디자이너"]
        );
        assert_eq!(
            aliases(&[holder("화가"), host.clone()], vec![rename("기획")]),
            ["기획", "화가"]
        );
        // A bot that really has that name keeps it.
        assert!(aliases(&[holder("기획"), host], vec![]).is_empty());
    }

    #[test]
    fn only_a_card_that_stops_at_hiring_is_carried_on() {
        assert!(stops_at_hiring(&[hire("새담당")]));
        assert!(stops_at_hiring(&[
            hire("새담당"),
            room("방", &["대표"], true)
        ]));
        assert!(!stops_at_hiring(&[
            hire("새담당"),
            task(Some("새담당"), None)
        ]));
        assert!(!stops_at_hiring(&[hire("새담당"), send("새담당")]));
        assert!(!stops_at_hiring(&[room("방", &["대표"], true)]));
    }

    #[test]
    fn the_current_room_is_named_with_its_people_and_open_work() {
        let context = BrokerContext {
            rooms: vec![
                json!({"id": "grp:a", "name": "게임 업무", "members": ["owner-1", "hubbot"]}),
            ],
            tasks: vec![
                json!({"id": 3, "title": "조사", "status": "in_progress", "room_id": "grp:a", "assignees": ["bot-1"]}),
                json!({"id": 4, "title": "끝난 일", "status": "done", "room_id": "grp:a"}),
                json!({"id": 6, "title": "딸린 일", "status": "pending", "room_id": "task:6", "parent_room_id": "grp:a"}),
                json!({"id": 5, "title": "다른 방 일", "status": "pending", "room_id": "grp:b"}),
            ],
            ..BrokerContext::default()
        };
        let block = current_room_block(&context, "grp:a", &peers(), str::to_owned);
        assert!(block.contains("게임 업무 · id: grp:a"), "{block}");
        assert!(block.contains("참여자: 대표, 허브봇"), "{block}");
        assert!(
            block.contains("#3 조사 (in_progress, 담당 알파) / #6 딸린 일 (pending, 담당 없음)"),
            "{block}"
        );
        assert!(
            !block.contains("끝난 일") && !block.contains("다른 방 일"),
            "{block}"
        );
        assert!(current_room_block(&context, "direct:hubbot", &peers(), str::to_owned).is_empty());
    }
}
