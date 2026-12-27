use serde_json::json;

use super::*;
use crate::tools::resolve_peer;

/// A lab with two agents. The bot of "화가" went by "기획" for a while, and the
/// agent that is really called "기획" is registered only in some tests.
fn lab(with_planner: bool) -> Vec<PeerInfo> {
    let mut rows = vec![
        json!({"id": "bot-1", "alias": "화가", "agent_name": "화가", "display_name": "화가",
               "alias_history": ["기획"], "kind": "openbot", "host_id": "host-1", "agent_id": "agent-1"}),
        json!({"id": "host-1", "alias": "랩", "kind": "openbot-host", "status": "online", "agents": [
            {"id": "agent-1", "name": "화가"},
            {"id": "agent-2", "name": "기획"},
            {"id": "agent-3", "name": "조사(베타)"},
        ]}),
    ];
    if with_planner {
        rows.push(
            json!({"id": "bot-2", "alias": "기획", "agent_name": "기획", "display_name": "기획",
                         "kind": "openbot", "host_id": "host-1", "agent_id": "agent-2"}),
        );
    }
    parse_peer_infos(&rows)
}

fn found<'a>(name: &str, peers: &'a [PeerInfo]) -> Option<&'a str> {
    resolve_peer(name, peers).map(|peer| peer.id.as_str())
}

#[test]
fn a_former_alias_never_beats_the_bot_that_has_the_name_now() {
    assert_eq!(found("기획", &lab(true)), Some("bot-2"));
    // Nobody goes by it now: a renamed bot still answers to its old alias.
    assert_eq!(found("기획", &lab(false)), Some("bot-1"));
    // Two bots had it, so it says nothing about which.
    let both = parse_peer_infos(&[
        json!({"id": "a", "alias": "하나", "alias_history": ["옛이름"]}),
        json!({"id": "b", "alias": "둘", "alias_history": ["옛이름"]}),
    ]);
    assert_eq!(found("옛이름", &both), None);
    // The alias set here comes before a name another bot shows.
    let shown = parse_peer_infos(&[
        json!({"id": "a", "alias": "하나", "display_name": "조수"}),
        json!({"id": "b", "alias": "조수", "display_name": "둘"}),
    ]);
    assert_eq!(found("조수", &shown), Some("b"));
}

#[test]
fn an_alias_says_the_name_only_as_whole_words() {
    for alias in ["조사", "조사 2", "Lab-PC-조사", "조사 베타"] {
        assert!(says_name(alias, "조사"), "{alias}");
    }
    assert!(says_name("조사 베타 2", "조사(베타)"));
    for alias in ["기획", "조사관", "game-lead"] {
        assert!(!says_name(alias, "조사"), "{alias}");
    }
}

fn register(
    agent_id: &str,
    said: Option<&str>,
    alias: &str,
    from_user: bool,
    peers: &[PeerInfo],
) -> Option<String> {
    let host = peers.iter().find(|peer| peer.id == "host-1").expect("host");
    registration_error(host, agent_id, said, alias, from_user, peers)
}

#[test]
fn an_agent_is_registered_only_as_the_one_that_was_named() {
    let peers = lab(false);
    let ok = |agent: &str, said, alias, from_user| {
        assert_eq!(register(agent, said, alias, from_user, &peers), None);
    };
    ok("agent-2", Some("기획"), "기획", false);
    ok("agent-2", None, "기획 2", false);
    ok("agent-3", Some("조사(베타)"), "조사 베타", false);
    ok("agent-3", Some("조사"), "조사", false);
    // The person may call an agent by a name nobody else has.
    ok("agent-1", Some("화가"), "디자이너", true);

    // An agent whose name the host does not report is not registered on a guess.
    assert!(register("agent-9", None, "조사", false, &peers).is_some());

    // The id of one agent with the name of another, however it is put.
    for (said, alias, from_user) in [
        (Some("기획"), "화가", false),
        (None, "기획", false),
        (Some("화가"), "기획", true),
    ] {
        let error = register("agent-1", said, alias, from_user, &peers).expect("refused");
        assert!(error.contains("이름은 '화가'"), "{error}");
        assert!(error.contains("agent_id agent-2"), "{error}");
    }
    // Nobody has the name: it is not hung on some other agent.
    let error = register("agent-1", Some("화가"), "번역", false, &peers).expect("refused");
    assert!(
        error.contains("'번역'이라는 에이전트는 없습니다"),
        "{error}"
    );
}

#[test]
fn no_other_bot_takes_the_name_of_an_agent() {
    let peers = lab(false);
    let painter = &peers[0];
    assert!(alias_of_other_agent(painter, "기획", &peers).is_some());
    assert!(alias_of_other_agent(painter, "화가", &peers).is_none());
    assert!(alias_of_other_agent(painter, "디자이너", &peers).is_none());

    assert!(alias_of_waiting_agent("기획", &peers).is_some());
    assert!(alias_of_waiting_agent("화가", &peers).is_none());
    assert!(alias_of_waiting_agent("새 봇", &peers).is_none());
}

#[test]
fn a_member_is_the_bot_with_that_name_or_a_refusal() {
    let member = |name: &str, peers: &[PeerInfo]| member_id(name, &[], peers);
    assert_eq!(member("기획", &lab(true)), Ok(Some("bot-2".to_owned())));
    assert_eq!(member("화가", &lab(true)), Ok(Some("bot-1".to_owned())));
    assert_eq!(member("bot-1", &lab(true)), Ok(None));
    assert_eq!(member("허브봇", &lab(true)), Ok(None));
    assert_eq!(member("모르는 이름", &lab(true)), Ok(None));

    // The old alias of one bot is the name of an agent that is not a bot yet.
    let error = member("기획", &lab(false)).expect_err("two bots");
    assert!(error.contains("agent_id agent-2"), "{error}");
    assert!(error.contains("register_host_agent"), "{error}");

    // The alias one bot has now is the name of another bot's agent.
    let mut rows = lab(true);
    rows[0].alias = Some("기획".to_owned());
    rows[2].alias = Some("기획 2".to_owned());
    let error = member("기획", &rows).expect_err("two bots");
    assert!(error.contains("'bot-2'"), "{error}");

    // A bot the same card adds keeps its name until it is there.
    let planned = parse_peer_infos(&[json!({"id": "기획", "alias": "기획", "status": PLANNED})]);
    assert_eq!(member_id("기획", &planned, &lab(false)), Ok(None));

    let twins = parse_peer_infos(&[
        json!({"id": "a", "alias": "pc1-비서", "display_name": "비서"}),
        json!({"id": "b", "alias": "pc2-비서", "display_name": "비서"}),
    ]);
    assert!(member("비서", &twins).expect_err("twins").contains("여럿"));
}

#[test]
fn a_room_is_done_only_with_the_members_it_was_asked_for() {
    let peers = lab(true);
    let wanted = ["bot-2".to_owned(), "hubbot".to_owned()];
    let now = stored_members(&json!({"members": ["hubbot", "bot-2"]}), &wanted, &peers);
    assert_eq!(now, Ok("지금 참여자: 허브봇, 기획.".to_owned()));
    // Without another bot the broker lists HubBot, which nobody asked for.
    let alone = stored_members(
        &json!({"members": ["owner", "hubbot"]}),
        &["owner".to_owned()],
        &peers,
    );
    assert!(alone.is_ok(), "{alone:?}");
    let wrong = stored_members(&json!({"members": ["hubbot", "bot-1"]}), &wanted, &peers);
    assert!(wrong.expect_err("someone else").contains("화가"));
}
