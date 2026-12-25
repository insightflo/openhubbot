//! `handoff_peer`: move one bot's open ownership to a successor.
//!
//! Flow: parse -> live preflight (resolve both ends, read the broker's handoff
//! bundle, pin canonical ids and card counts) -> confirmation card -> execute.
//! The transfer itself is one broker transaction (`POST /api/peers/:id/handoff`);
//! the source may be soft-deleted and the successor may be `hubbot`.

use super::{
    ActionExecutionResult, HUBBOT_ID, HubBotAction, PeerInfo, TARGET_HOST, TARGET_HUMAN,
    broker_error, classify_peer_info, clip_chars, is_hubbot_owner_target, opt_bool, opt_string,
    parse_peer_infos, peer_label_for, peer_lifecycle_target,
};
use crate::broker_client::BrokerClient;
use crate::redact::SecretRedactor;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

const TOOL: &str = "handoff_peer";
const NOTE_MAX_CHARS: usize = 500;
const USER_TASK_LINES: usize = 8;
const USER_TASK_TITLE_CHARS: usize = 60;
const HUBBOT_LABEL: &str = "허브봇";
const FOOTER: &str = "진행 중인 소유권은 한 번에 모두 옮겨지거나 모두 취소됩니다. 완료된 이력은 기존 봇에 그대로 남습니다.";
const SOURCE_HUBBOT: &str = "⛔ 허브봇의 업무는 이 방식으로 인계할 수 없습니다.";
const HUMAN: &str = "⛔ 사람 계정은 인계 대상이 될 수 없습니다.";
const SAME: &str = "⛔ 같은 봇에게는 인계할 수 없습니다.";
const HOST_SUCCESSOR: &str = "⛔ 호스트는 감시·복구 대상일 뿐 업무를 맡을 수 없습니다. 작업 봇이나 허브봇(hubbot)을 선택해 주세요.";

/// Live snapshot pinned at staging so the confirmation card states what moves.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct HandoffCard {
    from_label: String,
    to_label: String,
    from_deleted: bool,
    to_muted: bool,
    tasks: i64,
    schedules: i64,
    series: i64,
    states: i64,
    evidence: i64,
    /// Open tasks a person created (`auto_created == false`): exact total.
    #[serde(default)]
    user_tasks_total: i64,
    /// `(id, title)` of the first few, for the card.
    #[serde(default)]
    user_tasks: Vec<(i64, String)>,
}

pub(super) fn parse(args: &Value) -> Result<HubBotAction, String> {
    let required = |key: &str| {
        opt_string(args, key).ok_or_else(|| format!("{TOOL}: missing or empty `{key}`"))
    };
    let note = opt_string(args, "note").map(|note| SecretRedactor::default().redact(&note));
    if note
        .as_deref()
        .is_some_and(|note| note.chars().count() > NOTE_MAX_CHARS)
    {
        return Err(format!(
            "{TOOL}: `note` must be at most {NOTE_MAX_CHARS} characters"
        ));
    }
    Ok(HubBotAction::HandoffPeer {
        from_peer_id: required("from_peer_id")?,
        to_peer_id: required("to_peer_id")?,
        note,
        notify_successor: opt_bool(args, "notify_successor").unwrap_or(true),
        card: None,
    })
}

/// Refusals that need no broker round trip. Unknown targets pass here because a
/// soft-deleted source is absent from the live peer list.
pub(super) fn error(action: &HubBotAction, peers: &[PeerInfo]) -> Option<String> {
    let HubBotAction::HandoffPeer {
        from_peer_id,
        to_peer_id,
        ..
    } = action
    else {
        return None;
    };
    let (from, to) = (from_peer_id.trim(), to_peer_id.trim());
    if is_hubbot_owner_target(from) {
        return Some(SOURCE_HUBBOT.to_owned());
    }
    if from.eq_ignore_ascii_case(to) {
        return Some(SAME.to_owned());
    }
    let is_human = |target: &str| {
        peer_lifecycle_target(target, peers).is_err()
            && peers
                .iter()
                .any(|peer| peer.matches_target(target) && classify_peer_info(peer) == TARGET_HUMAN)
    };
    (is_human(from) || is_human(to)).then(|| HUMAN.to_owned())
}

fn known(target: &str, peers: &[PeerInfo]) -> bool {
    peers
        .iter()
        .any(|peer| peer.id == target || peer.matches_target(target))
}

/// Resolve a live bot to `(id, label)` under the shared lifecycle guard.
fn live_bot(target: &str, peers: &[PeerInfo]) -> Result<(String, String), String> {
    if peers
        .iter()
        .any(|peer| peer.matches_target(target) && classify_peer_info(peer) == TARGET_HUMAN)
    {
        return Err(HUMAN.to_owned());
    }
    let peer = peer_lifecycle_target(target, peers)?;
    Ok((peer.id.clone(), peer.display_label()))
}

/// The source bot may already be deleted: match the archive by id, then by a
/// unique alias. An unmatched value is passed through for the broker to 404.
async fn deleted_source_id(target: &str, broker: &BrokerClient) -> Result<String, String> {
    let rows = broker.list_deleted_peers().await.map_err(|_| {
        "⛔ 삭제된 봇 목록을 확인하지 못했습니다. 잠시 후 다시 시도해 주세요.".to_owned()
    })?;
    if rows.iter().any(|row| row["id"] == target) {
        return Ok(target.to_owned());
    }
    let ids = rows
        .iter()
        .filter(|row| {
            row["alias"]
                .as_str()
                .is_some_and(|alias| alias.to_lowercase() == target.to_lowercase())
        })
        .filter_map(|row| row["id"].as_str())
        .collect::<Vec<_>>();
    match ids.as_slice() {
        [] => Ok(target.to_owned()),
        [id] => Ok((*id).to_owned()),
        several => Err(format!(
            "⛔ '{target}' 이름의 삭제된 봇이 여러 개입니다: {}. ID로 지정해 주세요.",
            several.join(", ")
        )),
    }
}

fn muted(row: &Value) -> bool {
    row["muted"].as_bool().unwrap_or(false) || row["muted"].as_i64().unwrap_or(0) != 0
}

/// Whether the successor (or the host serving it) is paused.
fn successor_paused(id: &str, rows: &[Value]) -> bool {
    let find = |id: &str| rows.iter().find(|row| row["id"] == id);
    find(id)
        .is_some_and(|row| muted(row) || row["host_id"].as_str().and_then(find).is_some_and(muted))
}

/// Resolve both ends against live data, then pin canonical ids and card counts.
pub(super) async fn preflight(action: &mut HubBotAction, broker: &BrokerClient) -> Option<String> {
    resolve(action, broker).await.err()
}

async fn resolve(action: &mut HubBotAction, broker: &BrokerClient) -> Result<(), String> {
    let rows = broker.list_peers().await.map_err(|_| {
        "⛔ 대상의 현재 상태를 확인하지 못했습니다. 잠시 후 다시 시도해 주세요.".to_owned()
    })?;
    let peers = parse_peer_infos(&rows);
    if let Some(reason) = error(action, &peers) {
        return Err(reason);
    }
    let HubBotAction::HandoffPeer {
        from_peer_id,
        to_peer_id,
        note,
        card,
        ..
    } = action
    else {
        return Err("⛔ 지원하지 않는 작업입니다.".to_owned());
    };
    let from_target = from_peer_id.trim().to_owned();
    let from_id = if known(&from_target, &peers) {
        live_bot(&from_target, &peers)?.0
    } else {
        deleted_source_id(&from_target, broker).await?
    };
    let to_target = to_peer_id.trim();
    let (to_id, to_label) = if is_hubbot_owner_target(to_target) {
        (HUBBOT_ID.to_owned(), HUBBOT_LABEL.to_owned())
    } else if known(to_target, &peers) {
        let successor = live_bot(to_target, &peers)?;
        if peers
            .iter()
            .any(|peer| peer.id == successor.0 && classify_peer_info(peer) == TARGET_HOST)
        {
            return Err(HOST_SUCCESSOR.to_owned());
        }
        successor
    } else {
        return Err(format!(
            "⛔ 이어받을 봇({})을(를) 찾을 수 없습니다. 삭제된 봇은 이어받을 수 없습니다.",
            clip_chars(to_target, 60)
        ));
    };
    if from_id == to_id {
        return Err(SAME.to_owned());
    }
    let bundle = broker
        .get_peer_handoff_bundle(&from_id)
        .await
        .map_err(|_| {
            format!(
                "⛔ 인계할 봇({})의 업무를 확인하지 못했습니다. 이름이나 ID를 확인해 주세요.",
                clip_chars(&from_target, 60)
            )
        })?;
    let source = &bundle["source_peer"];
    if source["role"]
        .as_str()
        .is_some_and(|role| role.eq_ignore_ascii_case("human"))
    {
        return Err(HUMAN.to_owned());
    }
    let from_deleted = source["deleted"].as_bool().unwrap_or(false);
    let from_label = if from_deleted {
        source["alias"].as_str().unwrap_or(&from_id).to_owned()
    } else {
        peer_label_for(&from_id, &peers)
    };
    let count = |key: &str| bundle["counts"][key].as_i64().unwrap_or(0);
    let user_tasks = bundle["open_tasks"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|task| task["auto_created"].as_bool() == Some(false))
        .filter_map(|task| {
            let title = broker.redact(task["title"].as_str().unwrap_or_default());
            Some((
                task["id"].as_i64()?,
                clip_chars(&title, USER_TASK_TITLE_CHARS),
            ))
        })
        .collect::<Vec<_>>();
    *card = Some(HandoffCard {
        from_label,
        to_label,
        from_deleted,
        to_muted: successor_paused(&to_id, &rows),
        tasks: count("open_tasks"),
        schedules: count("schedules"),
        series: count("schedule_series"),
        states: count("shared_states"),
        evidence: count("completion_evidence"),
        user_tasks_total: count("user_owned_open_tasks").max(user_tasks.len() as i64),
        user_tasks: user_tasks.into_iter().take(USER_TASK_LINES).collect(),
    });
    *note = note.take().map(|note| broker.redact(&note));
    *from_peer_id = from_id;
    *to_peer_id = to_id;
    Ok(())
}

fn labels(action: &HubBotAction, peers: &[PeerInfo]) -> (String, String) {
    let HubBotAction::HandoffPeer {
        from_peer_id,
        to_peer_id,
        card,
        ..
    } = action
    else {
        return Default::default();
    };
    let label = |id: &str| {
        if is_hubbot_owner_target(id) {
            HUBBOT_LABEL.to_owned()
        } else {
            peer_label_for(id, peers)
        }
    };
    let (from, to) = match card {
        Some(card) => (card.from_label.clone(), card.to_label.clone()),
        None => (label(from_peer_id), label(to_peer_id)),
    };
    (clip_chars(&from, 60), clip_chars(&to, 60))
}

pub(super) fn summary(action: &HubBotAction, peers: &[PeerInfo]) -> String {
    let (from, to) = labels(action, peers);
    format!("'{from}'의 업무·일정을 '{to}'(으)로 인계합니다")
}

/// Card detail lines below the summary.
pub(super) fn preview(action: &HubBotAction, peers: &[PeerInfo]) -> Vec<String> {
    let HubBotAction::HandoffPeer {
        to_peer_id,
        note,
        notify_successor,
        card,
        ..
    } = action
    else {
        return Vec::new();
    };
    let (from, to) = labels(action, peers);
    let to_hubbot = is_hubbot_owner_target(to_peer_id);
    let deleted = card.as_ref().is_some_and(|card| card.from_deleted);
    let paused = card.as_ref().is_some_and(|card| card.to_muted);
    let delivers = !to_hubbot && *notify_successor && !paused;
    let mut lines = vec![format!(
        "인계 대상: '{from}'{} → '{to}'",
        if deleted { " (삭제된 봇)" } else { "" }
    )];
    if let Some(card) = card {
        lines.push(format!(
            "넘길 항목: 진행 중 업무 {}건 · 예정 일정 {}건 · 반복 규칙 {}건 · 진행 기록 {}건",
            card.tasks, card.schedules, card.series, card.states
        ));
        if card.user_tasks_total > 0 {
            lines.push(format!(
                "담당이 바뀌는 대표님 업무 ({}건):",
                card.user_tasks_total
            ));
            lines.extend(
                card.user_tasks
                    .iter()
                    .map(|(id, title)| format!("- #{id} {title}")),
            );
            let hidden = card.user_tasks_total - card.user_tasks.len() as i64;
            if hidden > 0 {
                lines.push(format!("...외 {hidden}건"));
            }
        }
        lines.push(if delivers {
            format!(
                "최근 완료 근거: {}건 (새 봇의 첫 지시에 함께 첨부)",
                card.evidence
            )
        } else {
            format!("최근 완료 근거: {}건", card.evidence)
        });
    }
    if let Some(note) = note {
        lines.push(format!("인계 메모: {}", clip_chars(note, NOTE_MAX_CHARS)));
    }
    if to_hubbot {
        lines.push("허브봇이 담당을 맡으며 별도의 첫 지시는 보내지 않습니다.".to_owned());
    } else if !*notify_successor {
        lines.push("새 봇에게 첫 지시를 보내지 않습니다.".to_owned());
    } else if paused {
        lines.push(
            "⚠️ 새 봇이 일시중지 상태라 첫 지시는 전달되지 않습니다. 소유권은 그대로 옮겨집니다."
                .to_owned(),
        );
    } else {
        lines.push("확인하면 새 봇에게 인계 내용이 첫 지시로 전달됩니다.".to_owned());
    }
    lines.push(FOOTER.to_owned());
    lines
}

/// Re-resolve against live data, then run the atomic broker transfer.
pub(super) async fn execute(action: &HubBotAction, broker: &BrokerClient) -> ActionExecutionResult {
    let mut live = action.clone();
    if let Err(reason) = resolve(&mut live, broker).await {
        return ActionExecutionResult::failure(reason);
    }
    let HubBotAction::HandoffPeer {
        from_peer_id,
        to_peer_id,
        note,
        notify_successor,
        card: Some(card),
    } = &live
    else {
        return ActionExecutionResult::failure("⛔ 지원하지 않는 작업입니다.");
    };
    let mut body = json!({
        "to_peer_id": to_peer_id,
        "notify_successor": notify_successor,
        "by": HUBBOT_ID,
    });
    if let Some(note) = note {
        body["note"] = json!(note);
    }
    let done = match broker.handoff_peer(from_peer_id, &body).await {
        Ok(done) => done,
        Err(failure) => return broker_error("업무 인계", failure),
    };
    let moved = |key: &str| done["transferred"][key].as_i64().unwrap_or(0);
    let delivery = if done["notified"].as_bool() == Some(true) {
        "새 봇에게 인계 내용을 첫 지시로 보냈습니다."
    } else {
        match done["notify_reason"].as_str() {
            Some("hubbot_owner") => "허브봇이 담당을 맡았습니다.",
            Some("peer_muted") => {
                "새 봇이 일시중지 상태라 첫 지시는 보내지 않았습니다. 다시 켠 뒤 업무를 안내해 주세요."
            }
            Some("delivery_failed") => {
                "⚠️ 소유권은 옮겼지만 첫 지시 전달에 실패했습니다. 새 봇에게 직접 안내해 주세요."
            }
            _ => "첫 지시는 보내지 않았습니다.",
        }
    };
    ActionExecutionResult::success(
        format!(
            "'{}'의 업무·일정을 '{}'(으)로 인계했습니다. 옮긴 항목: 진행 중 업무 {}건 · 예정 일정 {}건 · 반복 규칙 {}건 · 진행 기록 {}건. {delivery}",
            card.from_label,
            card.to_label,
            moved("tasks"),
            moved("schedules"),
            moved("schedule_series"),
            moved("shared_states"),
        ),
        done,
    )
}
