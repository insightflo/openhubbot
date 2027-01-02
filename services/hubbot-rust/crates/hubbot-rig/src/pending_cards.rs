//! Confirmation cards that wait for the person.
//!
//! A card used to live in memory for ten minutes, one per person: a newer card
//! silently took its place, a restart dropped it, and a press on an old card
//! ran whichever card was newest. Now every card is stored, a press runs the
//! card it was made on, each card runs once, and one that nobody pressed is
//! still there for the next briefing.

use std::collections::HashSet;

use crate::engine::PendingBatch;
use crate::jobs::{ConfirmCardRow, JobsError, WorkSessionPool};
use crate::tools::HubBotAction;

/// How long a card can be pressed.
pub(crate) const CARD_LIFETIME_MS: u64 = 24 * 60 * 60 * 1000;
/// A bare "네" this soon after a card means that card.
pub(crate) const FRESH_MS: u64 = 10 * 60 * 1000;
/// Closed cards are kept this long, so a late press gets a true answer.
const KEEP_MS: u64 = 7 * CARD_LIFETIME_MS;
/// What became of a card that a rule answered: no yes of the person.
pub(crate) const BY_RULE: &str = "by_rule";
/// Below this share of common letter pairs two texts are about different things.
const SAME_TEXT: f64 = 0.45;
/// What a card says before its buttons.
const CARD_MARK: &str = "실행 전 확인이 필요합니다";
/// What the report of a failed run says before the button that tries it again.
const RETRY_MARK: &str = "실패한 일은 아래에서 다시 시도할 수 있습니다.";

const OPEN: &str = "open";
const DONE: &str = "done";
const CANCELLED: &str = "cancelled";

pub(crate) const ALREADY_RUN: &str = "이 카드는 이미 실행했습니다. 다시 실행하지 않았습니다.";
pub(crate) const RUNNING_NOW: &str = "이 카드는 지금 실행하고 있습니다. 다시 실행하지 않았습니다.";
pub(crate) const RAN_AND_FAILED: &str = "이 카드는 이미 실행했고 실패한 일이 있습니다. 다시 실행하지 않았습니다. 다시 하시려면 결과 글의 '다시 시도'를 눌러 주세요.";
pub(crate) const EXPIRED: &str = "이 카드는 하루가 지나 실행하지 않았습니다. 아직 필요한 일이면 말씀해 주세요. 새로 확인해 올리겠습니다.";
pub(crate) const ALREADY_CANCELLED: &str = "이 카드는 이미 취소했습니다. 실행하지 않았습니다.";
pub(crate) const REPLACED_OPEN: &str =
    "같은 일을 고쳐 올린 더 새 카드가 있어 이 카드는 실행하지 않았습니다. 새 카드에서 눌러 주세요.";
pub(crate) const REPLACED_DONE: &str =
    "같은 일을 고쳐 올린 새 카드로 이미 처리했습니다. 다시 실행하지 않았습니다.";

pub(crate) const NOT_YOURS: &str = "이 카드는 요청한 사람만 누를 수 있습니다. 실행하지 않았습니다.";

/// What a message does to the cards.
#[derive(Debug, PartialEq)]
pub(crate) enum Press {
    /// Run this card; it is closed already, so nothing else can run it.
    Run(Box<PendingBatch>),
    /// The pressed card has nothing left to run.
    Settled(&'static str),
    /// Not about a card.
    None,
}

/// The line right above an answer, when HubBot wrote it.
#[derive(Clone, Copy, Debug)]
pub(crate) enum Above<'a> {
    /// As the room holds it; `None`: someone else wrote it.
    Line(Option<&'a str>),
    /// From the chat history, which leaves alerts and progress notes out. An
    /// answer may be about one of those, so this counts only for a while.
    Guess(Option<&'a str>),
}

/// A short answer that may be meant for a card.
#[derive(Clone, Copy, Debug)]
pub(crate) struct Answer<'a> {
    pub(crate) sender: &'a str,
    pub(crate) room: &'a str,
    /// The exact words of the button. Any other yes counts only right under
    /// its card.
    pub(crate) plain: bool,
    /// The words on the buttons in full, not just a "네".
    pub(crate) button: bool,
    /// The words of the retry button, which only a retry card has.
    pub(crate) retry: bool,
    /// The message it was pressed on.
    pub(crate) quoted: Option<&'a str>,
    pub(crate) above: Above<'a>,
    pub(crate) now: u64,
}

/// The cards of one engine, kept in its job database.
#[derive(Clone, Copy)]
pub(crate) struct Cards<'a>(pub &'a WorkSessionPool);

struct Stored {
    row: ConfirmCardRow,
    batch: PendingBatch,
}

impl Cards<'_> {
    fn all(&self) -> Vec<Stored> {
        let rows = self.0.list_confirm_cards().unwrap_or_else(|error| {
            tracing::error!(%error, "stored confirmation cards could not be read");
            Vec::new()
        });
        rows.into_iter()
            .filter_map(|row| {
                let batch = serde_json::from_str(&row.payload_json).ok()?;
                Some(Stored { row, batch })
            })
            .collect()
    }

    /// Store a new card. Open cards of this person about the same matter are
    /// replaced by it; cards about anything else stay as they are.
    pub(crate) fn stage(&self, batch: &PendingBatch) -> Result<(), JobsError> {
        let replaced: Vec<String> = self
            .all()
            .into_iter()
            .filter(|card| {
                card.row.state == OPEN
                    && card.row.sender_id == batch.sender_id
                    && card.batch.room_id == batch.room_id
                    && card.row.approval_id.is_none()
                    && same_matter(&card.batch.actions, &batch.actions)
            })
            .map(|card| card.row.id)
            .collect();
        self.0.stage_confirm_card(
            &row(batch, None)?,
            &replaced,
            batch.created_at_ms.saturating_sub(KEEP_MS) as i64,
        )
    }

    /// Store what the choices of a decision card run when it is approved.
    pub(crate) fn bind(&self, approval_id: i64, batches: &[PendingBatch]) -> Result<(), JobsError> {
        batches
            .iter()
            .try_for_each(|batch| self.0.insert_confirm_card(&row(batch, Some(approval_id))?))
    }

    /// What this very card says, whatever became of it.
    pub(crate) fn preview(&self, id: &str) -> Option<String> {
        self.all()
            .into_iter()
            .find(|card| card.row.id == id)
            .map(|card| card.batch.preview)
    }

    fn claim(&self, id: &str, state: &str) -> bool {
        self.0
            .close_confirm_card(id, state)
            .unwrap_or_else(|error| {
                tracing::error!(%error, "confirmation card could not be claimed");
                false
            })
    }

    pub(crate) fn confirm(&self, answer: Answer<'_>) -> Press {
        self.press(answer, DONE)
    }

    pub(crate) fn cancel(&self, answer: Answer<'_>) -> Press {
        self.press(answer, CANCELLED)
    }

    /// Record what became of a card that was run.
    pub(crate) fn finish(&self, id: &str, outcome: &str) {
        if let Err(error) = self.0.finish_confirm_card(id, outcome) {
            tracing::error!(%error, "the outcome of a card could not be stored");
        }
    }

    /// Give a card back whose run stopped before its first action.
    pub(crate) fn reopen(&self, id: &str) {
        if let Err(error) = self.0.reopen_confirm_card(id) {
            tracing::error!(%error, "a card that did not run could not be given back");
        }
    }

    fn press(&self, answer: Answer<'_>, to: &str) -> Press {
        let Answer { now, .. } = answer;
        let has_button = |card: &Stored| !answer.retry || card.batch.preview.contains(RETRY_MARK);
        let (mut cards, others): (Vec<Stored>, Vec<Stored>) = self
            .all()
            .into_iter()
            .filter(|card| card.row.approval_id.is_none() && card.batch.room_id == answer.room)
            .partition(|card| card.row.sender_id == answer.sender);
        let quoted = answer.quoted.filter(|text| is_card(text));
        let Some(quoted) = quoted else {
            // Only the newest card: a second "네" must not reach an older one.
            let Some(card) = cards
                .pop()
                .filter(|card| card.row.state == OPEN && has_button(card))
                .filter(|card| answer.button || !card.batch.button_only)
            else {
                return Press::None;
            };
            let age = now.saturating_sub(card.batch.created_at_ms);
            let is_it =
                |line: Option<&str>| line.is_some_and(|line| shows(line, &card.batch.preview));
            let meant = match answer.above {
                // Under any other line, whoever wrote it, a "네" is about that.
                Above::Line(line) => is_it(line) && age < CARD_LIFETIME_MS,
                Above::Guess(line) => (answer.plain || is_it(line)) && age < FRESH_MS,
            };
            return if meant && self.claim(&card.row.id, to) {
                Press::Run(Box::new(card.batch))
            } else {
                Press::None
            };
        };
        let mut shown: Vec<Stored> = Vec::new();
        let mut rest: Vec<Stored> = Vec::new();
        for card in cards {
            if shows(quoted, &card.batch.preview) {
                shown.push(card);
            } else {
                rest.push(card);
            }
        }
        // The same words can stand on two cards; the open one is meant.
        let open = shown.iter().rposition(|card| card.row.state == OPEN);
        let Some(card) = open
            .map(|index| shown.remove(index))
            .or_else(|| shown.pop())
        else {
            return Press::Settled(
                if others.iter().any(|card| shows(quoted, &card.batch.preview)) {
                    NOT_YOURS
                } else {
                    // Closed cards are kept for a week, so this one is older.
                    EXPIRED
                },
            );
        };
        if now.saturating_sub(card.batch.created_at_ms) >= CARD_LIFETIME_MS
            && card.row.state == OPEN
        {
            return Press::Settled(EXPIRED);
        }
        if card.row.state == OPEN && !has_button(&card) {
            return Press::None;
        }
        match card.row.state.as_str() {
            OPEN if self.claim(&card.row.id, to) => Press::Run(Box::new(card.batch)),
            OPEN | DONE => Press::Settled(match card.row.outcome.as_deref() {
                Some("running") => RUNNING_NOW,
                Some("failed" | "partial") => RAN_AND_FAILED,
                _ => ALREADY_RUN,
            }),
            CANCELLED => Press::Settled(ALREADY_CANCELLED),
            _ => {
                let newer_open = card.row.replaced_by.as_deref().is_some_and(|id| {
                    rest.iter()
                        .chain(&shown)
                        .any(|other| other.row.id == id && other.row.state == OPEN)
                });
                Press::Settled(if newer_open {
                    REPLACED_OPEN
                } else {
                    REPLACED_DONE
                })
            }
        }
    }

    /// The actions bound to the approved choices of a decision card, each set
    /// at most once. `run` is false when the person changed the terms: then the
    /// bound actions are dropped and nothing runs by itself.
    pub(crate) fn approve(
        &self,
        approval_id: i64,
        chosen: &[String],
        run: bool,
    ) -> Vec<PendingBatch> {
        let chosen: HashSet<&str> = chosen.iter().map(|option| option.trim()).collect();
        let mut approved = Vec::new();
        for card in self.all() {
            if card.row.approval_id != Some(approval_id) || card.row.state != OPEN {
                continue;
            }
            let picked = card
                .batch
                .option
                .as_deref()
                .is_none_or(|option| chosen.contains(option.trim()));
            if run && picked {
                if self.claim(&card.row.id, DONE) {
                    approved.push(card.batch);
                }
            } else {
                self.claim(&card.row.id, CANCELLED);
            }
        }
        approved
    }

    /// What this person answered on cards that are still kept, oldest first,
    /// and whether it was a yes. On a decision card only a choice that ran
    /// counts: one that was not picked says nothing about its kind of act.
    pub(crate) fn answered(&self, sender: &str) -> Vec<(PendingBatch, bool)> {
        self.all()
            .into_iter()
            .filter(|card| card.row.approval_id.is_some() || card.row.sender_id == sender)
            .filter(|card| card.row.outcome.as_deref() != Some(BY_RULE))
            // A rule is proposed in the words of earlier cards.
            .filter(|card| !card.batch.read_outside)
            .filter_map(
                |card| match (card.row.state.as_str(), card.row.approval_id) {
                    (DONE, _) => Some((card.batch, true)),
                    (CANCELLED, None) => Some((card.batch, false)),
                    _ => None,
                },
            )
            .collect()
    }

    /// What approving this decision card runs, or ran.
    pub(crate) fn bound(&self, approval_id: i64) -> Vec<PendingBatch> {
        self.all()
            .into_iter()
            .filter(|card| card.row.approval_id == Some(approval_id))
            .map(|card| card.batch)
            .collect()
    }

    /// Close a card that never reached the person.
    pub(crate) fn withdraw(&self, id: &str) {
        self.claim(id, CANCELLED);
    }

    /// Open cards that have waited at least `min_age` and can still be pressed.
    pub(crate) fn waiting(&self, now: u64, min_age: u64) -> Vec<PendingBatch> {
        self.all()
            .into_iter()
            .filter(|card| card.row.state == OPEN && card.row.approval_id.is_none())
            .filter(|card| {
                (min_age..CARD_LIFETIME_MS).contains(&now.saturating_sub(card.batch.created_at_ms))
            })
            .map(|card| card.batch)
            .collect()
    }
}

fn row(batch: &PendingBatch, approval_id: Option<i64>) -> Result<ConfirmCardRow, JobsError> {
    Ok(ConfirmCardRow {
        id: batch.id.clone(),
        sender_id: batch.sender_id.clone(),
        approval_id,
        state: OPEN.to_owned(),
        replaced_by: None,
        payload_json: serde_json::to_string(batch)
            .map_err(|error| JobsError::Validation(error.to_string()))?,
        created_at_ms: batch.created_at_ms as i64,
        answered_at_ms: None,
        outcome: None,
    })
}

/// What the hub needs to show a card as answered. The text finds its message,
/// unless it holds what was read elsewhere: then the message names the card.
pub(crate) fn for_hub(row: &ConfirmCardRow) -> serde_json::Value {
    let batch: Option<PendingBatch> = serde_json::from_str(&row.payload_json).ok();
    serde_json::json!({
        "id": row.id,
        "room_id": batch.as_ref().map(|batch| batch.room_id.as_str()),
        "text": batch.as_ref().filter(|batch| !batch.read_outside).map(|batch| batch.preview.as_str()),
        "state": row.state,
        "outcome": row.outcome,
        "replaced_by": row.replaced_by,
        "created_at_ms": row.created_at_ms,
        "answered_at_ms": row.answered_at_ms,
    })
}

/// Whether `text` is one of our confirmation cards.
pub(crate) fn is_card(text: &str) -> bool {
    text.trim_start().starts_with("🔎") && text.contains(CARD_MARK) || text.contains(RETRY_MARK)
}

/// The report of a run that failed, as a card that tries the failed part again.
pub(crate) fn retry_card(report: &str) -> String {
    format!("{report}\n\n{RETRY_MARK}\n\n[선택지]\n🔁 다시 시도\n❌ 취소")
}

/// A card's text without its buttons, on one line.
fn card_body(text: &str) -> String {
    text.split("[선택지]")
        .next()
        .unwrap_or_default()
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

/// Whether `line` is the message that shows `preview`. A long card is cut when
/// a detached turn posts it, so a cut line still counts.
fn shows(line: &str, preview: &str) -> bool {
    if !is_card(line) {
        return false;
    }
    let (line, preview) = (card_body(line), card_body(preview));
    line == preview || {
        let cut = line.trim_end_matches('…').trim_end();
        cut.chars().count() >= 400 && preview.starts_with(cut)
    }
}

/// Whether a new card takes over an old one: every action of the old card has
/// one with the same tool, the same target and, when it carries text, much the
/// same text. A card that also does something else stays.
fn same_matter(old: &[HubBotAction], new: &[HubBotAction]) -> bool {
    !old.is_empty()
        && old
            .iter()
            .all(|left| new.iter().any(|right| same_action(left, right)))
}

fn same_action(left: &HubBotAction, right: &HubBotAction) -> bool {
    if left == right {
        return true;
    }
    if left.tool_name() != right.tool_name() {
        return false;
    }
    let (left, right) = (parts(left), parts(right));
    left.0 == right.0 && (left.1.is_empty() && right.1.is_empty() || alike(&left.1, &right.1))
}

/// An action split into what it points at (ids, short names) and what it says.
fn parts(action: &HubBotAction) -> (Vec<(String, String)>, String) {
    const TARGETS: [&str; 14] = [
        "task_id",
        "bot_id",
        "bot_ids",
        "peer_id",
        "from_peer_id",
        "host_id",
        "agent_id",
        "room_id",
        "routine_id",
        "approval_id",
        "mission_id",
        "id",
        "id_or_slug",
        "slug",
    ];
    const TEXTS: [&str; 6] = ["text", "title", "name", "rule", "prompt", "question"];
    let value = serde_json::to_value(action).unwrap_or_default();
    let mut targets = Vec::new();
    let mut says = String::new();
    for (key, field) in value.as_object().into_iter().flatten() {
        if TARGETS.contains(&key.as_str()) && !field.is_null() {
            targets.push((key.clone(), field.to_string().to_lowercase()));
        } else if TEXTS.contains(&key.as_str())
            && let Some(text) = field.as_str()
        {
            says.push_str(text);
            says.push(' ');
        }
    }
    (targets, says)
}

fn alike(left: &str, right: &str) -> bool {
    let pairs = |text: &str| -> HashSet<(char, char)> {
        let letters: Vec<char> = text
            .to_lowercase()
            .chars()
            .filter(|ch| ch.is_alphanumeric())
            .collect();
        letters.windows(2).map(|pair| (pair[0], pair[1])).collect()
    };
    let (left, right) = (pairs(left), pairs(right));
    let smaller = left.len().min(right.len());
    smaller > 0 && left.intersection(&right).count() as f64 / smaller as f64 >= SAME_TEXT
}

#[cfg(test)]
mod tests {
    use super::*;

    fn pool() -> WorkSessionPool {
        static NEXT: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let dir = std::env::temp_dir().join(format!(
            "hubbot-cards-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, std::sync::atomic::Ordering::Relaxed)
        ));
        std::fs::create_dir_all(&dir).unwrap();
        WorkSessionPool::new(dir.join("jobs.db"), 1, |_| {}).unwrap()
    }

    fn message(bot: &str, text: &str) -> HubBotAction {
        HubBotAction::SendMessageToBot {
            file_message_id: None,
            bot_id: bot.to_owned(),
            text: text.to_owned(),
        }
    }

    fn done(task_id: i64) -> HubBotAction {
        serde_json::from_value(
            serde_json::json!({"type": "update_task", "task_id": task_id, "status": "done"}),
        )
        .unwrap()
    }

    fn card(id: &str, at: u64, action: HubBotAction) -> PendingBatch {
        PendingBatch {
            id: id.to_owned(),
            sender_id: "ceo".to_owned(),
            room_id: "direct:hubbot".to_owned(),
            preview: format!(
                "🔎 {CARD_MARK}.\n{}\n\n[선택지]\n✅ 확인 · 바로 실행\n❌ 취소",
                serde_json::to_string(&action).unwrap()
            ),
            actions: vec![action],
            created_at_ms: at,
            ..PendingBatch::default()
        }
    }

    fn ran(press: Press) -> String {
        match press {
            Press::Run(batch) => batch.id,
            other => panic!("nothing ran: {other:?}"),
        }
    }

    fn said<'a>(
        sender: &'a str,
        plain: bool,
        quoted: Option<&'a str>,
        above: Above<'a>,
        now: u64,
    ) -> Answer<'a> {
        Answer {
            sender,
            room: "direct:hubbot",
            plain,
            button: plain,
            retry: false,
            quoted,
            above,
            now,
        }
    }

    const HOUR: u64 = 60 * 60 * 1000;

    #[test]
    fn the_pressed_card_runs_not_the_newest_one() {
        let pool = pool();
        let cards = Cards(&pool);
        let first = card("a", 1, message("헌터", "디스크 여유를 확인해 줘"));
        let second = card("b", 2, message("맥대표", "블로그 초안을 정리해 줘"));
        cards.stage(&first).unwrap();
        cards.stage(&second).unwrap();
        assert_eq!(
            ran(cards.confirm(said(
                "ceo",
                true,
                Some(&first.preview),
                Above::Guess(None),
                5 * HOUR
            ))),
            "a"
        );
        let again = said(
            "ceo",
            true,
            Some(&first.preview),
            Above::Guess(None),
            5 * HOUR,
        );
        assert_eq!(cards.confirm(again), Press::Settled(RUNNING_NOW));
        cards.finish("a", "failed");
        assert_eq!(cards.confirm(again), Press::Settled(RAN_AND_FAILED));
        cards.finish("a", "ok");
        assert_eq!(
            cards.confirm(said(
                "ceo",
                true,
                Some(&first.preview),
                Above::Guess(None),
                5 * HOUR
            )),
            Press::Settled(ALREADY_RUN)
        );
        assert_eq!(
            ran(cards.confirm(said(
                "ceo",
                true,
                Some(&second.preview),
                Above::Guess(None),
                6 * HOUR
            ))),
            "b"
        );
    }

    #[test]
    fn a_reworded_card_replaces_the_one_before_it() {
        let pool = pool();
        let cards = Cards(&pool);
        let old = card(
            "a",
            1,
            message("맥대표", "스튜디오 심층 지표 수집 지시, 최근 28일"),
        );
        let new = card(
            "b",
            2,
            message(
                "맥대표",
                "스튜디오 심층 지표 수집 지시, 최근 28일과 표 하나",
            ),
        );
        let other = card("c", 3, message("맥대표", "디스크 정리 후보를 찾아 줘"));
        for item in [&old, &new, &other] {
            cards.stage(item).unwrap();
        }
        let press = |item: &PendingBatch| {
            cards.confirm(said(
                "ceo",
                true,
                Some(&item.preview),
                Above::Guess(None),
                9,
            ))
        };
        assert_eq!(press(&old), Press::Settled(REPLACED_OPEN));
        assert_eq!(ran(press(&new)), "b");
        assert_eq!(press(&old), Press::Settled(REPLACED_DONE));
        assert_eq!(ran(press(&other)), "c");
    }

    #[test]
    fn a_bare_yes_reaches_only_the_newest_card_right_after_it() {
        let pool = pool();
        let cards = Cards(&pool);
        cards.stage(&card("a", 1, done(7))).unwrap();
        let newest = card("b", 2, done(8));
        cards.stage(&newest).unwrap();
        let yes = |plain, last, now| cards.confirm(said("ceo", plain, None, last, now));
        let line = |text| Above::Line(Some(text));
        // An alert or someone else's line came in between: a yes, in any
        // words, is about that.
        for plain in [true, false] {
            assert_eq!(yes(plain, line("[장애] 허브 연결"), 9), Press::None);
            assert_eq!(yes(plain, Above::Line(None), 9), Press::None);
        }
        // Without the room's own line a card counts only while it is fresh.
        assert_eq!(
            yes(false, Above::Guess(Some(&newest.preview)), HOUR),
            Press::None
        );
        assert_eq!(
            cards.confirm(said("other", true, None, Above::Guess(None), 9)),
            Press::None
        );
        assert_eq!(ran(yes(false, line(&newest.preview), HOUR)), "b");
        // The older card is still open, but this "yes" was not about it.
        assert_eq!(yes(true, Above::Line(None), 9), Press::None);
        assert_eq!(cards.waiting(HOUR, 0).len(), 1);
    }

    #[test]
    fn try_again_runs_only_a_card_that_offers_it() {
        let pool = pool();
        let cards = Cards(&pool);
        let plain = card("a", 1, done(7));
        cards.stage(&plain).unwrap();
        let again = |quoted, above| {
            cards.confirm(Answer {
                retry: true,
                ..said("ceo", true, quoted, above, 9)
            })
        };
        // An everyday "다시 시도" next to an unrelated card, however it stands.
        let shown = Some(plain.preview.as_str());
        assert_eq!(again(None, Above::Guess(None)), Press::None);
        assert_eq!(again(None, Above::Line(shown)), Press::None);
        assert_eq!(again(shown, Above::Line(None)), Press::None);
        assert_eq!(cards.waiting(9, 0).len(), 1);

        let mut offered = card("b", 2, done(8));
        offered.preview = retry_card("❌ 1건 실행에 실패했습니다.");
        cards.stage(&offered).unwrap();
        assert_eq!(ran(again(Some(&offered.preview), Above::Line(None))), "b");
    }

    #[test]
    fn a_card_belongs_to_its_person_and_its_room() {
        let pool = pool();
        let cards = Cards(&pool);
        let here = card("a", 1, done(7));
        let mut there = card("b", 2, done(7));
        there.room_id = "grp:other".to_owned();
        cards.stage(&here).unwrap();
        cards.stage(&there).unwrap();
        let quoted = Some(here.preview.as_str());
        assert_eq!(
            cards.confirm(said("other", true, quoted, Above::Line(None), 9)),
            Press::Settled(NOT_YOURS)
        );
        // The newer card in the other room neither replaces nor hides it.
        assert_eq!(
            ran(cards.confirm(said("ceo", true, None, Above::Line(quoted), 9))),
            "a"
        );
        cards.reopen("a");
        assert_eq!(
            ran(cards.confirm(said("ceo", true, quoted, Above::Line(None), 9))),
            "a"
        );
    }

    #[test]
    fn a_card_that_also_does_something_else_stays() {
        let pool = pool();
        let cards = Cards(&pool);
        let mut two = card("a", 1, done(7));
        two.actions.push(done(8));
        cards.stage(&two).unwrap();
        cards.stage(&card("b", 2, done(7))).unwrap();
        assert_eq!(cards.waiting(9, 0).len(), 2);
    }

    #[test]
    fn cards_survive_a_restart_and_go_after_a_day() {
        let dir = std::env::temp_dir().join(format!("hubbot-cards-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("jobs.db");
        let item = card("a", 1, done(7));
        Cards(&WorkSessionPool::new(&path, 1, |_| {}).unwrap())
            .stage(&item)
            .unwrap();
        let pool = WorkSessionPool::new(&path, 1, |_| {}).unwrap();
        let cards = Cards(&pool);
        assert!(matches!(
            cards.confirm(said(
                "ceo",
                true,
                Some(&item.preview),
                Above::Guess(None),
                25 * HOUR
            )),
            Press::Settled(EXPIRED)
        ));
        assert_eq!(
            ran(cards.confirm(said(
                "ceo",
                true,
                Some(&item.preview),
                Above::Guess(None),
                23 * HOUR
            ))),
            "a"
        );
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn the_hub_is_told_once_about_every_change() {
        let pool = pool();
        let cards = Cards(&pool);
        let news = || {
            let rows = pool.untold_confirm_cards(100).unwrap();
            pool.mark_confirm_cards_told(&rows).unwrap();
            let word = |value: &serde_json::Value| value.as_str().unwrap_or("-").to_owned();
            rows.iter()
                .map(for_hub)
                .map(|card| {
                    assert!(is_card(card["text"].as_str().unwrap()));
                    assert_eq!(card["room_id"], "direct:hubbot");
                    format!(
                        "{} {} {}",
                        word(&card["id"]),
                        word(&card["state"]),
                        word(&card["outcome"])
                    )
                })
                .collect::<Vec<_>>()
        };
        let item = card("a", 1, done(7));
        cards.stage(&item).unwrap();
        // What an approval runs is no card of its own.
        cards.bind(5, &[card("bound", 1, done(9))]).unwrap();
        cards.approve(5, &[], true);
        assert!(news().is_empty(), "a card nobody touched is no news");
        let press = said("ceo", true, Some(&item.preview), Above::Guess(None), 2);
        ran(cards.confirm(press));
        assert_eq!(news(), ["a done running"]);
        cards.reopen("a");
        assert_eq!(news(), ["a open -"], "it can be pressed again");
        ran(cards.confirm(press));
        cards.finish("a", "ok");
        assert_eq!(news(), ["a done ok"]);
        assert!(news().is_empty());
        cards.stage(&card("b", 3, done(8))).unwrap();
        cards.stage(&card("c", 4, done(8))).unwrap();
        assert_eq!(news(), ["b replaced -"]);
    }

    #[test]
    fn a_run_cut_short_by_a_restart_is_not_running() {
        let dir = std::env::temp_dir().join(format!("hubbot-cards-cut-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("jobs.db");
        let item = card("a", 1, done(7));
        {
            let pool = WorkSessionPool::new(&path, 1, |_| {}).unwrap();
            Cards(&pool).stage(&item).unwrap();
            ran(Cards(&pool).confirm(said(
                "ceo",
                true,
                Some(&item.preview),
                Above::Guess(None),
                2,
            )));
        }
        let pool = WorkSessionPool::new(&path, 1, |_| {}).unwrap();
        let rows = pool.untold_confirm_cards(100).unwrap();
        assert_eq!(rows[0].outcome.as_deref(), Some("unknown"));
        assert!(rows[0].answered_at_ms.is_some());
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn an_approval_runs_only_what_its_choice_says_and_only_once() {
        let pool = pool();
        let cards = Cards(&pool);
        for (id, option) in [("a", "정리"), ("b", "보류")] {
            let mut item = card(id, 1, message("헌터", id));
            item.option = Some(option.to_owned());
            cards.bind(96, &[item]).unwrap();
        }
        // A bound set is not a card anyone can press or that waits for a press.
        assert_eq!(
            cards.confirm(said("ceo", true, None, Above::Guess(None), 2)),
            Press::None
        );
        assert!(cards.waiting(HOUR, 0).is_empty());
        let picked = vec!["정리".to_owned()];
        assert!(cards.approve(95, &picked, true).is_empty());
        let ids: Vec<String> = cards
            .approve(96, &picked, true)
            .into_iter()
            .map(|batch| batch.id)
            .collect();
        assert_eq!(ids, ["a"]);
        assert!(cards.approve(96, &picked, true).is_empty());
        assert!(cards.approve(96, &["보류".to_owned()], true).is_empty());
    }

    #[test]
    fn changed_terms_run_nothing() {
        let pool = pool();
        let cards = Cards(&pool);
        cards.bind(5, &[card("a", 1, done(7))]).unwrap();
        assert!(cards.approve(5, &[], false).is_empty());
        assert!(cards.approve(5, &[], true).is_empty());
    }

    #[test]
    fn a_cut_card_still_counts_and_a_look_alike_does_not() {
        let long = card("a", 1, message("헌터", &"가나다라마바사 ".repeat(120)));
        let cut: String = long.preview.chars().take(600).collect::<String>() + "…";
        assert!(shows(&cut, &long.preview));
        assert!(!shows("실행 전 확인이 필요합니다", &long.preview));
        assert!(!shows(&card("b", 1, done(1)).preview, &long.preview));
    }
}
