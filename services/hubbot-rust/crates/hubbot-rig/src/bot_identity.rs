//! Which bot a name means, and whether it is the bot that was asked for.
//!
//! A bot goes by three kinds of name: the one its host gives the agent, the
//! alias the hub gives the bot, and aliases it had before. When they point at
//! different bots, quietly picking one gives the person another bot than the
//! one they named. So the checks here refuse and say who is who.

use std::collections::BTreeSet;

use hubbot_policy_core::TARGET_HOST;
use serde_json::Value;

use crate::broker_client::{BrokerClient, BrokerContext};
use crate::tools::{
    HUBBOT_ID, HubBotAction, PeerInfo, classify_peer_info, default_bot_alias,
    is_hubbot_owner_target, parse_peer_infos, peer_label_for, resolve_group_room_row,
    room_row_members,
};

/// Status of a bot that the same card is about to add.
pub(crate) const PLANNED: &str = "pending";

/// An agent's name without a note in brackets: "조사(베타)" is "조사".
fn without_note(name: &str) -> &str {
    match name.split(['(', '[', '（', '［']).next().map(str::trim) {
        Some(short) if !short.is_empty() => short,
        _ => name.trim(),
    }
}

/// Whether this is what the agent is called, with or without its note.
pub(crate) fn is_called(agent: &str, name: &str) -> bool {
    let key = |name: &str| default_bot_alias(name).to_lowercase();
    !key(name).is_empty() && [agent, without_note(agent)].map(key).contains(&key(name))
}

fn words(name: &str) -> Vec<String> {
    name.to_lowercase()
        .split(|ch: char| !ch.is_alphanumeric())
        .filter(|word| !word.is_empty())
        .map(str::to_owned)
        .collect()
}

/// Whether an alias still tells which agent it is: "랩-조사 2" does for "조사".
pub(crate) fn says_name(alias: &str, name: &str) -> bool {
    let (alias, name) = (words(alias), words(without_note(name)));
    name.is_empty() || alias.windows(name.len()).any(|part| part == name)
}

/// The bot that goes by this name now: by id, then by alias, then by the names
/// it shows.
pub(crate) fn current_match<'a>(
    target: &str,
    peers: impl Iterator<Item = &'a PeerInfo> + Clone,
) -> Option<&'a PeerInfo> {
    let needle = target.trim();
    if needle.is_empty() {
        return None;
    }
    let is = |value: &str| value.trim().eq_ignore_ascii_case(needle);
    let first = |matches: &dyn Fn(&PeerInfo) -> bool| peers.clone().find(|peer| matches(peer));
    first(&|peer| is(&peer.id))
        .or_else(|| first(&|peer| peer.alias.as_deref().is_some_and(is)))
        .or_else(|| first(&|peer| peer.current_names().into_iter().any(is)))
}

/// The bot a name means. An alias a bot used to have counts only when no bot
/// goes by that name now and a single one had it.
pub(crate) fn best_match<'a>(
    target: &str,
    peers: impl Iterator<Item = &'a PeerInfo> + Clone,
) -> Option<&'a PeerInfo> {
    current_match(target, peers.clone()).or_else(|| {
        let needle = target.trim();
        let mut former = peers.filter(|peer| {
            peer.alias_history
                .iter()
                .any(|alias| !needle.is_empty() && alias.trim().eq_ignore_ascii_case(needle))
        });
        former.next().filter(|_| former.next().is_none())
    })
}

/// One agent as its host reports it.
#[derive(Clone, Copy)]
struct HostAgent<'a> {
    host: &'a PeerInfo,
    id: &'a str,
    name: &'a str,
}

impl HostAgent<'_> {
    fn runs(&self, bot: &PeerInfo) -> bool {
        bot.host_id.as_deref() == Some(self.host.id.as_str())
            && bot.agent_id.as_deref().map(str::trim) == Some(self.id)
    }

    fn label(&self) -> String {
        format!(
            "'{}' (host_id {}, agent_id {})",
            self.name, self.host.id, self.id
        )
    }
}

/// Every agent the hosts report. Needs live rows: the turn context leaves the
/// agents out.
fn host_agents(peers: &[PeerInfo]) -> impl Iterator<Item = HostAgent<'_>> {
    peers
        .iter()
        .filter(|peer| classify_peer_info(peer) == TARGET_HOST)
        .flat_map(|host| {
            host.agents.iter().filter_map(move |agent| {
                let text = |key: &str| {
                    agent
                        .get(key)
                        .and_then(Value::as_str)
                        .map(str::trim)
                        .filter(|value| !value.is_empty())
                };
                Some(HostAgent {
                    host,
                    id: text("id")?,
                    name: text("name")?,
                })
            })
        })
}

/// Another agent whose own name this is, when the one meant goes by a
/// different name on its host.
fn owner_of_name<'a>(
    name: &str,
    is_meant: impl Fn(&HostAgent<'_>) -> bool,
    live_peers: &'a [PeerInfo],
) -> Option<HostAgent<'a>> {
    let mut owner = None;
    for agent in host_agents(live_peers).filter(|agent| is_called(agent.name, name)) {
        if is_meant(&agent) {
            return None;
        }
        owner.get_or_insert(agent);
    }
    owner
}

/// Why a bot may not take this alias: it is the name of another agent.
pub(crate) fn alias_of_other_agent(
    bot: &PeerInfo,
    alias: &str,
    live_peers: &[PeerInfo],
) -> Option<String> {
    let owner = owner_of_name(alias, |agent| agent.runs(bot), live_peers)?;
    Some(format!(
        "⛔ '{}'은(는) 다른 에이전트 {}의 이름이라 {}의 별칭으로 쓸 수 없습니다. 사용자가 말한 봇이 그 에이전트이면 그쪽을 쓰세요.",
        alias.trim(),
        owner.label(),
        bot.display_label()
    ))
}

/// Why a new bot of another kind may not take this alias: an agent that is not
/// registered yet has that name, so it would stand in for that one.
pub(crate) fn alias_of_waiting_agent(alias: &str, live_peers: &[PeerInfo]) -> Option<String> {
    let waiting = owner_of_name(
        alias,
        |agent| {
            live_peers.iter().any(|peer| agent.runs(peer))
                || agent.host.desired_cli_bots.iter().flatten().any(|bot| {
                    bot.get("alias")
                        .and_then(Value::as_str)
                        .is_some_and(|alias| is_called(agent.name, alias))
                })
        },
        live_peers,
    )?;
    Some(format!(
        "⛔ '{}'은(는) 이미 있는 에이전트 {}의 이름입니다. 사용자가 그 봇을 말했으면 새로 만들지 말고 register_host_agent로 등록하세요. 다른 봇이면 겹치지 않는 별칭을 쓰세요.",
        alias.trim(),
        waiting.label()
    ))
}

/// Why registering this agent would not give the bot that was asked for.
/// `alias` is the name the bot would get and `said` the name the caller
/// believes the agent has.
pub(crate) fn registration_error(
    host: &PeerInfo,
    agent_id: &str,
    said: Option<&str>,
    alias: &str,
    named_by_user: bool,
    live_peers: &[PeerInfo],
) -> Option<String> {
    let agent_id = agent_id.trim();
    let is_meant = |agent: &HostAgent<'_>| agent.host.id == host.id && agent.id == agent_id;
    let Some(own) = host_agents(live_peers)
        .find(&is_meant)
        .map(|agent| agent.name)
    else {
        // Without its name nothing shows that it is the one that was meant.
        return (!named_by_user).then(|| format!(
            "⛔ 호스트 '{}'의 실시간 목록에서 agent_id '{agent_id}'의 이름을 확인할 수 없어 등록하지 않았습니다. 사용자가 부를 이름을 정했으면 alias_from_user=true로 그 별칭(alias)을 지정해 주세요.",
            host.display_label()
        ));
    };
    let said = said.map(str::trim).filter(|name| !name.is_empty());
    let wrong = said
        .filter(|name| !is_called(own, name))
        .or_else(|| (!named_by_user && !says_name(alias, own)).then_some(alias.trim()))
        .or_else(|| owner_of_name(alias, is_meant, live_peers).map(|_| alias.trim()))?;
    let next = match owner_of_name(wrong, is_meant, live_peers) {
        Some(owner) => format!(
            "'{wrong}'은(는) 따로 있는 에이전트 {}입니다. 사용자가 그 봇을 말했으면 그 agent_id로 다시 부르세요.",
            owner.label()
        ),
        None => format!(
            "연결된 호스트에 '{wrong}'이라는 에이전트는 없습니다. 사용자가 그 이름의 봇을 찾았으면 다른 봇에 이름만 붙이지 말고, 없다는 것과 어느 PC에서 만들면 되는지를 알리세요. 이 에이전트에게 맡길 일이면 alias를 비우고 role·summary에 적으세요. 사용자가 이 에이전트를 직접 그 이름으로 부르자고 했을 때만 alias_from_user=true로 다시 부르세요."
        ),
    };
    Some(format!(
        "⛔ agent_id '{agent_id}'의 이름은 '{own}'이라 '{wrong}'(으)로 등록하지 않았습니다. {next}"
    ))
}

/// Who a room member's name means, as an id. `None` leaves the name as it is:
/// it is not a bot's, or the bot is on this same card.
fn member_id(
    name: &str,
    planned: &[PeerInfo],
    live_peers: &[PeerInfo],
) -> Result<Option<String>, String> {
    let name = name.trim();
    if name.is_empty()
        || is_hubbot_owner_target(name)
        || best_match(name, planned.iter()).is_some()
        || live_peers.iter().any(|peer| peer.id == name)
    {
        return Ok(None);
    }
    let bot = best_match(name, live_peers.iter());
    let owner = owner_of_name(
        name,
        |agent| bot.is_some_and(|bot| agent.runs(bot)),
        live_peers,
    );
    let Some(bot) = bot else {
        return match owner {
            Some(owner) => Err(format!(
                "'{name}'은(는) 아직 허브에 등록되지 않은 에이전트 {}입니다. register_host_agent로 등록하면서 같은 턴에 이 방에도 넣으세요.",
                owner.label()
            )),
            // People and labels of the room are not bots; the caller decides.
            None => Ok(None),
        };
    };
    if let Some(owner) = owner {
        let owner_bot = live_peers.iter().find(|peer| owner.runs(peer));
        return Err(format!(
            "'{name}'이(가) 두 봇을 가리킵니다. {} (id {})은(는) '{name}'을(를) 별칭으로만 쓰거나 썼고, 이름이 '{name}'인 에이전트는 {}입니다. {}",
            bot.display_label(),
            bot.id,
            owner.label(),
            match owner_bot {
                Some(bot) => format!("사용자가 말한 봇이 맞으면 id '{}'을(를) 넣으세요.", bot.id),
                None =>
                    "사용자가 말한 봇이 이쪽이면 register_host_agent로 먼저 등록하세요.".to_owned(),
            }
        ));
    }
    let by_alias = bot
        .alias
        .as_deref()
        .is_some_and(|alias| alias.trim().eq_ignore_ascii_case(name));
    let namesakes: Vec<String> = live_peers
        .iter()
        .filter(|peer| {
            peer.current_names()
                .into_iter()
                .any(|own| own.trim().eq_ignore_ascii_case(name))
        })
        .map(|peer| format!("{} (id {})", peer.display_label(), peer.id))
        .collect();
    if !by_alias && namesakes.len() > 1 {
        return Err(format!(
            "'{name}'이라는 봇이 여럿입니다: {}. 누구인지 확인해 id로 넣으세요.",
            namesakes.join(", ")
        ));
    }
    Ok(Some(bot.id.clone()))
}

/// Turns the bot names of a room call into ids, so that the card, the call and
/// the result are all about the same bots, or explains why a name does not say
/// who is meant.
pub(crate) async fn pin_room_members(
    action: &mut HubBotAction,
    ctx: &BrokerContext,
    broker: &BrokerClient,
) -> Option<String> {
    let mut here = Vec::new();
    if let HubBotAction::UpdateRoom { room_id, .. } = &*action
        && let Ok(room) = resolve_group_room_row(room_id, &ctx.rooms)
    {
        here = room_row_members(room);
    }
    let (joining, leaving) = match action {
        HubBotAction::CreateRoom { members, .. } => (Some(members), None),
        HubBotAction::UpdateRoom {
            members,
            add_members,
            remove_members,
            ..
        } => (
            members.as_mut().or(add_members.as_mut()),
            remove_members.as_mut(),
        ),
        _ => return None,
    };
    let known = parse_peer_infos(&ctx.peers);
    let is_id = |name: &String| {
        is_hubbot_owner_target(name) || known.iter().any(|peer| peer.id == name.trim())
    };
    if joining.iter().flat_map(|names| names.iter()).all(is_id)
        && leaving.iter().flat_map(|names| names.iter()).all(is_id)
    {
        return None;
    }
    let Ok(rows) = broker.list_peers().await else {
        return Some(
            "⛔ 봇 목록을 확인하지 못해 누구를 말하는지 확정하지 못했습니다. 잠시 후 다시 시도해 주세요."
                .to_owned(),
        );
    };
    let live_peers = parse_peer_infos(&rows);
    let planned: Vec<PeerInfo> = known
        .into_iter()
        .filter(|peer| peer.status.as_deref() == Some(PLANNED))
        .collect();
    for name in joining.into_iter().flatten() {
        match member_id(name, &planned, &live_peers) {
            Ok(Some(id)) => *name = id,
            Ok(None) => {}
            Err(error) => return Some(format!("⛔ {error}")),
        }
    }
    // Whoever leaves is one of those in the room.
    for name in leaving.into_iter().flatten() {
        let inside = live_peers.iter().filter(|peer| here.contains(&peer.id));
        if let Some(bot) = best_match(name, inside).or_else(|| best_match(name, live_peers.iter()))
        {
            name.clone_from(&bot.id);
        }
    }
    None
}

fn members_in(room: &Value) -> Option<Vec<String>> {
    let room = room.get("room").unwrap_or(room);
    Some(
        room.get("members")?
            .as_array()?
            .iter()
            .filter_map(Value::as_str)
            .map(str::to_owned)
            .collect(),
    )
}

/// Who is in the room now, read from what the broker stored. `Err` when that is
/// not who was asked for.
pub(crate) fn stored_members(
    stored: &Value,
    wanted: &[String],
    peers: &[PeerInfo],
) -> Result<String, String> {
    let Some(members) = members_in(stored) else {
        return Ok("지금 참여자는 다시 읽지 못했습니다.".to_owned());
    };
    let labels = members
        .iter()
        .map(|id| peer_label_for(id, peers))
        .collect::<Vec<_>>()
        .join(", ");
    let set = |ids: &[String]| -> BTreeSet<String> {
        ids.iter().map(|id| id.trim().to_lowercase()).collect()
    };
    // The broker shows HubBot in a room that has no other bot to answer.
    let mut now = set(&members);
    if !set(wanted).contains(HUBBOT_ID) {
        now.remove(HUBBOT_ID);
    }
    if now == set(wanted) {
        Ok(format!("지금 참여자: {labels}."))
    } else {
        Err(format!(
            "방에 저장된 참여자가 요청과 다릅니다. 지금 참여자: {labels}."
        ))
    }
}

#[cfg(test)]
#[path = "bot_identity_tests.rs"]
mod tests;
