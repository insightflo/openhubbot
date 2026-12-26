//! The human request behind a turn, a bot report, or a follow-up check.
//!
//! Bot replies, follow-up checks and confirmation cards push a question out of
//! the history window, and history never shows cards nobody pressed. The broker
//! reads the request back from the room (`broker/hubbot_request_thread.ts`);
//! this module renders it for the prompt.

use serde::{Deserialize, Serialize};

use crate::redact::SecretRedactor;
use crate::tools::format_iso_in_user_tz;

/// Where a piece of unattended work leads back to a person: the room they
/// asked in, and the HubBot message their request had produced by then.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct RequestAnchor {
    pub room_id: String,
    pub before_id: Option<i64>,
}

#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct RequestThread {
    pub asks: Vec<RequestAsk>,
    pub first_answer: Option<RequestAnswer>,
    pub last_answer: Option<RequestAnswer>,
    pub unconfirmed: Vec<UnconfirmedCard>,
    pub asked_bots: Vec<AskedBot>,
}

#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct RequestAsk {
    pub at: String,
    pub text: String,
    /// The newest real ask: what a bare "so?" refers to.
    pub current: bool,
}

#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct RequestAnswer {
    pub at: String,
    pub text: String,
}

#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct UnconfirmedCard {
    pub at: String,
    pub text: String,
    pub expired: bool,
}

#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct AskedBot {
    pub name: String,
    pub asked_at: String,
    pub replied_at: Option<String>,
}

/// Who reads the block.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RequestThreadReader {
    /// HubBot is answering the person now.
    Turn,
    /// HubBot is digesting a bot's reply to that request.
    BotReport,
    /// HubBot is checking on a bot that has not replied yet.
    FollowUp,
}

const TURN_RULE: &str = "대상 없이 결론이나 진행을 물으면('그래서?', '결론은?') '지금 이어지는 요청'을 가리킵니다. 그 사이의 자동 점검이나 다른 봇의 신호를 주제로 삼지 마세요. 그 요청에 대한 지금의 답을 첫 문장에 말하고, 끝난 일, 남은 일, 사용자가 눌러야 할 일을 구분하세요. 묻는 말에는 실행 도구를 먼저 부르지 말고 답으로 끝내세요(확인 카드를 올리면 답을 쓰기 전에 턴이 끝납니다). 누르지 않은 실행 확인은 남은 일로 알리고, 다시 올릴지 마지막에 한 번만 물으세요. 사용자가 실행을 지시했으면 그대로 실행하고, 새 주제를 꺼냈으면 그 주제를 따르세요.";
const BOT_REPORT_RULE: &str = "이 보고는 사용자가 직접 시작한 요청의 답입니다. 결정이 필요하거나 장애면 바로 공유하세요. 그 밖에는 함께 물은 봇이 모두 답했을 때 한 번만, 이 보고 하나가 아니라 '지금 이어지는 요청'에 대한 결론을 2~4문장으로 말하세요(끝난 일, 남은 일, 사용자가 눌러야 할 일). 이때는 진행 상황이라도 [SILENT]로 끝내지 마세요. 아직 답하지 않은 봇이 있거나 같은 결론을 이미 올렸으면 기록만 남기고 [SILENT]로 끝내세요.";
const FOLLOW_UP_RULE: &str = "사용자에게 올릴 때는 이 봇의 사정만 말하지 말고, 이미 답한 봇의 내용까지 묶어 '지금 이어지는 요청'에 대해 지금까지 확인된 것과 남은 것을 한 번에 말하세요. 최종 답변만 전달됩니다.";

/// Handed back for the first card a question would have been answered with.
pub const ANSWER_BEFORE_CARD_GUIDANCE: &str = "아직 실행하지 않았고 확인 카드도 올리지 않았습니다. 사용자의 마지막 말은 질문입니다. 확인 카드를 올리면 답 없이 턴이 끝나므로, 물은 것에 대한 결론을 먼저 글로 답하고 이 실행은 남은 일로 알리며 진행할지 물으세요. 마지막 말이 이 실행을 직접 지시한 것이면 같은 도구를 그대로 다시 호출하세요.";

impl RequestThread {
    /// A question asked while approved work still waits for a press gets its
    /// answer first; a fresh card on its own would not be one.
    pub fn answer_comes_before_a_new_card(&self, message: &str) -> bool {
        !self.unconfirmed.is_empty() && message.contains(['?', '？'])
    }

    /// Render the prompt block, or nothing when no request is known.
    pub fn render(
        &self,
        reader: RequestThreadReader,
        tz: &str,
        redactor: &SecretRedactor,
    ) -> String {
        if self.asks.is_empty() {
            return String::new();
        }
        let clock = |at: &str| format_iso_in_user_tz(at, tz);
        let mut lines = vec!["[이 방에서 사용자가 직접 한 요청의 흐름]".to_owned()];
        for ask in &self.asks {
            let mark = if ask.current {
                " ← 지금 이어지는 요청"
            } else {
                ""
            };
            lines.push(format!("- {} 사용자: {}{mark}", clock(&ask.at), ask.text));
            if ask.current
                && let Some(answer) = &self.first_answer
            {
                lines.push(format!("- {} 내 답: {}", clock(&answer.at), answer.text));
            }
        }
        if let Some(answer) = &self.last_answer {
            lines.push(format!(
                "- {} 내가 마지막에 올린 글: {}",
                clock(&answer.at),
                answer.text
            ));
        }
        if !self.asked_bots.is_empty() {
            let bots = self
                .asked_bots
                .iter()
                .map(|bot| match &bot.replied_at {
                    Some(at) => format!("{} {} 답함", bot.name, clock(at)),
                    None => format!(
                        "{} {}에 물었고 아직 답 없음",
                        bot.name,
                        clock(&bot.asked_at)
                    ),
                })
                .collect::<Vec<_>>();
            lines.push(format!("- 이 요청으로 물은 봇: {}", bots.join(" / ")));
        }
        for card in &self.unconfirmed {
            let state = if card.expired {
                "확인 시간이 지나 실행되지 않음, 사용자가 다시 진행하라고 하면 새 확인 카드가 필요함"
            } else {
                "사용자 확인을 기다리는 중, 아직 실행되지 않음"
            };
            lines.push(format!(
                "- {} 누르지 않은 실행 확인({state}): {}",
                clock(&card.at),
                card.text
            ));
        }
        lines.push(
            match reader {
                RequestThreadReader::Turn => TURN_RULE,
                RequestThreadReader::BotReport => BOT_REPORT_RULE,
                RequestThreadReader::FollowUp => FOLLOW_UP_RULE,
            }
            .to_owned(),
        );
        redactor.redact(&lines.join("\n"))
    }
}
