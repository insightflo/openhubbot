//! `executive_briefing`: one read-only, bounded snapshot of executive progress.
//!
//! Inputs are the turn's [`BrokerContext`] plus two existing read-only broker
//! routes, because the slim context omits peer `client_version` and caps
//! `schedules` to a few oldest non-done rows. Either live read may fail; the
//! briefing then falls back to context data and says so. Every emitted field is
//! whitelisted so broker rows cannot leak extra data into the chat.

use super::{
    ActionExecutionResult, PeerInfo, clip_chars, fleet_health_audit_from_context, parse_peer_infos,
    room_row_id, room_row_title,
};
use crate::broker_client::{BrokerClient, BrokerContext};
use chrono::{DateTime, Duration, NaiveDate, Utc};
use chrono_tz::Tz;
use serde_json::{Map, Value, json};
use std::collections::{HashMap, HashSet};

const ROOM_CAP: usize = 20;
const SCHEDULE_CAP: usize = 30;
const LIST_CAP: usize = 10;
const TEXT_CAP: usize = 100;
const SUMMARY_CAP: usize = 600;
/// Broker row cap of `BrokerContext::schedules`; reaching it means the context
/// fallback may have dropped today's rows.
const CONTEXT_SCHEDULE_ROW_CAP: usize = 8;

const BRIEFING_SCALARS: [&str; 5] = [
    "generated_at",
    "needs_you_count",
    "summary",
    "ops_watch_count",
    "mode",
];
const BRIEFING_LISTS: [&str; 6] = [
    "pending_approvals",
    "stalled_tasks",
    "degraded_bots",
    "unanswered_rooms",
    "idle_bots",
    "due_soon_tasks",
];
const ITEM_FIELDS: [&str; 15] = [
    "id",
    "peer_id",
    "peer_name",
    "name",
    "title",
    "room_id",
    "age_minutes",
    "idle_minutes",
    "assignee_names",
    "count",
    "oldest_minutes",
    "due_at",
    "hours_remaining",
    "overdue",
    "active_tasks",
];

pub(super) async fn execute(ctx: &BrokerContext, broker: &BrokerClient) -> ActionExecutionResult {
    let now = Utc::now();
    let (peers, schedules) = tokio::join!(broker.list_peers(), async {
        // Wider than one local day in either direction; filtered by date below.
        let edge = |days| (now + Duration::days(days)).to_rfc3339();
        broker
            .list_schedules(&[
                ("from".to_owned(), edge(-2)),
                ("to".to_owned(), edge(2)),
                ("limit".to_owned(), "500".to_owned()),
            ])
            .await
    });
    let live_peers = peers
        .map(|rows| parse_peer_infos(&rows))
        .unwrap_or_default();
    let live_schedules = schedules
        .ok()
        .and_then(|body| body.get("schedules").and_then(Value::as_array).cloned());
    let data = build(ctx, &live_peers, live_schedules.as_deref(), now);
    let message = format!(
        "경영 브리핑: 결정 대기 {}건·주제방 {}개·오늘({}) 일정 {}건",
        data["briefing"]["needs_you_count"].as_i64().unwrap_or(0),
        data["room_progress_total"],
        data["today_date"].as_str().unwrap_or_default(),
        data["today_schedules_total"],
    );
    ActionExecutionResult::success(message, data)
}

/// Pure assembly. `live_schedules = None` means the live read failed.
pub(super) fn build(
    ctx: &BrokerContext,
    live_peers: &[PeerInfo],
    live_schedules: Option<&[Value]>,
    now: DateTime<Utc>,
) -> Value {
    let timezone = ctx
        .resolved_timezone
        .trim()
        .parse::<Tz>()
        .unwrap_or(chrono_tz::UTC);
    let today = now.with_timezone(&timezone).date_naive();
    let schedules = live_schedules.unwrap_or(&ctx.schedules);
    let (today_total, today_rows) = today_schedules(schedules, timezone, today);
    let (room_total, rooms, unassigned) = room_progress(ctx, schedules);
    let mut out = json!({
        "briefing": briefing_section(&ctx.briefing),
        "room_progress": rooms,
        "room_progress_total": room_total,
        "unassigned_task_count": unassigned,
        "today_date": today.to_string(),
        "timezone": timezone.name(),
        "today_schedules": today_rows,
        "today_schedules_total": today_total,
        "fleet_health": fleet_summary(&fleet_health_audit_from_context(ctx, live_peers)),
    });
    if live_schedules.is_none() && ctx.schedules.len() >= CONTEXT_SCHEDULE_ROW_CAP {
        out["today_schedules_may_be_incomplete"] = json!(true);
    }
    out
}

fn clip_value(value: &Value, max: usize) -> Value {
    match value {
        Value::String(text) => Value::String(clip_chars(text, max)),
        Value::Array(items) => items
            .iter()
            .take(LIST_CAP)
            .map(|item| clip_value(item, max))
            .collect(),
        Value::Object(_) => Value::Null,
        other => other.clone(),
    }
}

fn briefing_section(briefing: &Value) -> Value {
    let mut out = Map::new();
    for key in BRIEFING_SCALARS {
        if let Some(value) = briefing.get(key) {
            out.insert(key.to_owned(), clip_value(value, SUMMARY_CAP));
        }
    }
    for key in BRIEFING_LISTS {
        let Some(rows) = briefing.get(key).and_then(Value::as_array) else {
            continue;
        };
        let items: Vec<Value> = rows
            .iter()
            .take(LIST_CAP)
            .map(|row| {
                ITEM_FIELDS
                    .iter()
                    .filter_map(|field| {
                        row.get(*field)
                            .map(|value| ((*field).to_owned(), clip_value(value, TEXT_CAP)))
                    })
                    .collect::<Map<_, _>>()
                    .into()
            })
            .collect();
        out.insert(key.to_owned(), Value::Array(items));
        out.insert(format!("{key}_total"), json!(rows.len()));
    }
    Value::Object(out)
}

fn str_of<'a>(row: &'a Value, key: &str) -> &'a str {
    row.get(key).and_then(Value::as_str).unwrap_or_default()
}

#[derive(Default)]
struct RoomCounts {
    total: u64,
    open: u64,
    in_progress: u64,
    blocked: u64,
    done: u64,
}

/// Per `grp:*` topic room. A task belongs to a room through the room's
/// `child_task_ids` (broker `parent_room_id`), its own `parent_room_id` /
/// `room_id`, or the `task:<id>` room it reuses. The broker has no `blocked`
/// task status, so a task with a `hold` schedule also counts as blocked.
fn room_progress(ctx: &BrokerContext, schedules: &[Value]) -> (usize, Vec<Value>, u64) {
    let topics: Vec<&Value> = ctx
        .rooms
        .iter()
        .filter(|room| room_row_id(room).starts_with("grp:"))
        .collect();
    let mut index: HashMap<i64, usize> = HashMap::new();
    for (position, room) in topics.iter().enumerate() {
        let children = room.get("child_task_ids").and_then(Value::as_array);
        for id in children.into_iter().flatten().filter_map(Value::as_i64) {
            index.insert(id, position);
        }
    }
    let by_room: HashMap<&str, usize> = topics
        .iter()
        .enumerate()
        .map(|(position, room)| (room_row_id(room), position))
        .collect();
    for task in &ctx.tasks {
        let Some(id) = task.get("id").and_then(Value::as_i64) else {
            continue;
        };
        if let Some(position) = ["parent_room_id", "room_id"]
            .iter()
            .find_map(|key| by_room.get(str_of(task, key)))
        {
            index.entry(id).or_insert(*position);
        }
    }
    let held: HashSet<i64> = schedules
        .iter()
        .chain(&ctx.schedules)
        .filter(|row| str_of(row, "status") == "hold")
        .filter_map(|row| row.get("task_id").and_then(Value::as_i64))
        .collect();

    let mut counts: Vec<RoomCounts> = topics.iter().map(|_| RoomCounts::default()).collect();
    let mut unassigned = 0;
    for task in &ctx.tasks {
        let id = task.get("id").and_then(Value::as_i64).unwrap_or_default();
        let status = str_of(task, "status");
        let position = index.get(&id).copied().or_else(|| {
            let parent = str_of(task, "room_id").strip_prefix("task:")?;
            index.get(&parent.parse().ok()?).copied()
        });
        let Some(position) = position else {
            unassigned += u64::from(status != "done");
            continue;
        };
        let room = &mut counts[position];
        room.total += 1;
        if status == "done" {
            room.done += 1;
            continue;
        }
        room.open += 1;
        room.in_progress += u64::from(status == "in_progress");
        room.blocked += u64::from(status == "blocked" || held.contains(&id));
    }
    // The context ships only the newest done tasks; the room's `goal_summary`
    // carries the full done count.
    for (room, count) in topics.iter().zip(&mut counts) {
        let done = room["goal_summary"]["done"].as_u64().unwrap_or(0);
        let missing = done.saturating_sub(count.done);
        count.done += missing;
        count.total += missing;
    }

    let mut rows: Vec<(&Value, RoomCounts)> = topics.into_iter().zip(counts).collect();
    rows.sort_by(|(a_room, a), (b_room, b)| {
        (b.blocked, b.open, b.in_progress)
            .cmp(&(a.blocked, a.open, a.in_progress))
            .then_with(|| room_row_id(a_room).cmp(room_row_id(b_room)))
    });
    let total = rows.len();
    let rows = rows
        .into_iter()
        .take(ROOM_CAP)
        .map(|(room, count)| {
            json!({
                "room_id": room_row_id(room),
                "title": clip_chars(&room_row_title(room), TEXT_CAP),
                "total": count.total,
                "open": count.open,
                "in_progress": count.in_progress,
                "blocked": count.blocked,
                "done": count.done,
            })
        })
        .collect();
    (total, rows, unassigned)
}

fn today_schedules(rows: &[Value], timezone: Tz, today: NaiveDate) -> (usize, Vec<Value>) {
    let mut due: Vec<(DateTime<Utc>, &Value)> = rows
        .iter()
        .filter_map(|row| {
            let at = DateTime::parse_from_rfc3339(str_of(row, "scheduled_at")).ok()?;
            (at.with_timezone(&timezone).date_naive() == today)
                .then(|| (at.with_timezone(&Utc), row))
        })
        .collect();
    due.sort_by_key(|(at, row)| (*at, row["id"].as_i64()));
    let total = due.len();
    let items = due
        .into_iter()
        .take(SCHEDULE_CAP)
        .map(|(at, row)| {
            json!({
                "id": row["id"],
                "title": clip_chars(str_of(row, "title"), TEXT_CAP),
                "bot_id": row["bot_id"],
                "assignee": clip_chars(str_of(row, "bot_name"), TEXT_CAP),
                "task_id": row["task_id"],
                "status": row["status"],
                "scheduled_at": row["scheduled_at"],
                "local_time": at.with_timezone(&timezone).format("%H:%M").to_string(),
            })
        })
        .collect();
    (total, items)
}

/// Compact view over the `fleet_health_audit` classification.
fn fleet_summary(audit: &Value) -> Value {
    let mut out = json!({"hub_version": audit["hub_version"]});
    for (source, list, count) in [
        ("outdated_peers", "outdated", "outdated_count"),
        ("offline_bots", "offline", "offline_count"),
        ("degraded_bots", "degraded", "degraded_count"),
        (
            "stale_working_peers",
            "stale_working",
            "stale_working_count",
        ),
    ] {
        let rows = audit[source]
            .as_array()
            .map(Vec::as_slice)
            .unwrap_or_default();
        out[count] = json!(rows.len());
        out[list] = rows
            .iter()
            .take(LIST_CAP)
            .map(|row| {
                let mut item = json!({"id": row["id"], "name": row["name"]});
                if let Some(version) = row.get("client_version") {
                    item["client_version"] = version.clone();
                }
                item
            })
            .collect();
    }
    out
}
