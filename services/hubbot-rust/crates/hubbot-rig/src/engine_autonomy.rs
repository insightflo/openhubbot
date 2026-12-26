//! Lets an act that needs no person go ahead without a card (see `autonomy`).

use super::*;
use crate::autonomy::{self, Around, Way};

const READER_TIMEOUT: Duration = Duration::from_secs(25);
const HOUR_MS: i64 = 60 * 60 * 1000;
/// What the daily briefing looks back on.
const DAY_MS: i64 = 24 * HOUR_MS;
const BRIEFING_LINES: usize = 12;

/// What came of asking whether an act needs the person.
#[derive(Debug, PartialEq, Eq)]
pub(super) enum Clearance {
    /// Not this module's to wave through; the ordinary gate stands.
    Person,
    Go {
        /// The person's own message asked for exactly this act.
        told: bool,
    },
    /// No person is needed, but not now either: what the model is told.
    Wait(&'static str),
}

const ALREADY_SENT: &str = "이 봇에게는 방금 전에 이미 보냈습니다. 또 보내지 말고 답을 기다리세요. 답이 와야 이어지는 일이면 그 사실만 기록하고 마치세요.";

/// One turn or job, and whose words it has.
pub(super) struct Errand<'a> {
    pub(super) pool: &'a WorkSessionPool,
    pub(super) context: &'a BrokerContext,
    pub(super) usage: &'a SharedUsageAccumulator,
    pub(super) cancellation: &'a CancellationToken,
    /// Sender of a chat turn, blank for a job.
    pub(super) person: &'a str,
    /// The person's own message, when this turn answers one.
    pub(super) said: Option<&'a str>,
    /// The job, for the limits of an unattended run.
    pub(super) job_id: Option<i64>,
}

impl Errand<'_> {
    pub(super) async fn clearance(&self, action: &HubBotAction, peers: &[PeerInfo]) -> Clearance {
        let config = &self.context.config;
        if !config.works_alone()
            || evaluate_action(action, peers, true, true, false, false) != DECISION_ALLOW
        {
            return Clearance::Person;
        }
        let way = autonomy::way(
            action,
            &Around {
                peers,
                tasks: &self.context.tasks,
                person: self.person,
                unattended: self.job_id.is_some(),
            },
        );
        let (text, told) = match &way {
            Way::Ask => return Clearance::Person,
            Way::Go => return Clearance::Go { told: false },
            Way::Told(_) if self.said.is_none_or(|said| said.trim().is_empty()) => {
                return Clearance::Person;
            }
            Way::Told(text) => (text, true),
            Way::Read(text) | Way::Note(text) => (text, false),
        };
        let redactor = secret_redactor_for_config(config);
        // A note reports what happened, so a word in it orders nothing. A
        // secret or a text too long to read in full is the person's to pass on.
        if redactor.redact(text) != *text
            || text.chars().count() > autonomy::MAX_READ_CHARS
            || (!matches!(way, Way::Note(_)) && autonomy::orders_a_guarded_act(text))
        {
            return Clearance::Person;
        }
        if self.sent_enough(action, peers) {
            return Clearance::Wait(ALREADY_SENT);
        }
        let facts = autonomy::reader_facts(
            &action_summary_with_context(action, peers, Some(self.context)),
            text,
            self.said.map(|said| redactor.redact(said)).as_deref(),
        );
        match self.read(&facts).await {
            Some(reading) if autonomy::cleared(&way, &reading) => Clearance::Go { told },
            _ => Clearance::Person,
        }
    }

    /// An unattended run writes to a bot once, and all of them together twice
    /// an hour, so two bots can never keep each other talking through HubBot.
    fn sent_enough(&self, action: &HubBotAction, peers: &[PeerInfo]) -> bool {
        let (Some(job_id), Some(bot)) = (self.job_id, autonomy::addressee(action)) else {
            return false;
        };
        let since = i64::try_from(now_ms()).unwrap_or(i64::MAX) - HOUR_MS;
        self.pool
            .count_own_sends(&resolve_peer_id(bot, peers), job_id, since)
            .map_or(true, |(in_run, in_hour)| {
                in_run >= autonomy::PER_RUN || in_hour >= autonomy::PER_HOUR
            })
    }

    async fn read(&self, facts: &str) -> Option<autonomy::Reading> {
        let mut config = self.context.config.clone();
        config.reasoning_effort = Some("auto".to_owned());
        let llm = HubBotLlmClient::from_config(&config).ok()?;
        let messages = [
            LlmMessage::system(autonomy::READER_PROMPT),
            LlmMessage::user(facts),
        ];
        let answer = tokio::time::timeout(
            READER_TIMEOUT,
            llm.complete_single_attempt(&messages, None, Some(self.cancellation)),
        )
        .await;
        match answer {
            Ok(Ok(response)) => {
                record_shared_llm_response(self.usage, &response);
                autonomy::parse_reading(&response.text)
            }
            Ok(Err(error)) => {
                tracing::warn!(error = %error, "could not judge an act; asking the person");
                None
            }
            Err(_) => {
                tracing::warn!("judging an act timed out; asking the person");
                None
            }
        }
    }

    /// Keep what was done without a card, for the limits and the briefing.
    pub(super) fn record(&self, action: &HubBotAction, peers: &[PeerInfo], ok: bool) {
        let target = autonomy::addressee(action)
            .map(|bot| resolve_peer_id(bot, peers))
            .unwrap_or_default();
        let summary = clip_chars(
            &secret_redactor_for_config(&self.context.config).redact(
                &action_summary_with_context(action, peers, Some(self.context))
                    .split_whitespace()
                    .collect::<Vec<_>>()
                    .join(" "),
            ),
            160,
        );
        if let Err(error) = self.pool.record_own_act(&OwnActRow {
            at_ms: i64::try_from(now_ms()).unwrap_or(i64::MAX),
            job_id: self.job_id,
            tool: action.tool_name().to_owned(),
            target_id: target,
            summary,
            ok,
        }) {
            tracing::warn!(error = %error, "failed to record an act done without a card");
        }
    }
}

/// What HubBot finished by itself since yesterday, for the daily briefing.
pub(super) fn own_acts_block(pool: &WorkSessionPool, now: u64) -> String {
    let since = i64::try_from(now).unwrap_or(i64::MAX) - DAY_MS;
    let acts = match pool.list_own_acts_since(since) {
        Ok(acts) => acts,
        Err(error) => {
            tracing::warn!(error = %error, "failed to read what was done without a card");
            return String::new();
        }
    };
    let done: Vec<&OwnActRow> = acts.iter().filter(|act| act.ok).collect();
    if done.is_empty() {
        return String::new();
    }
    let mut lines = vec![format!(
        "[묻지 않고 처리한 일 {}건 — 지난 하루]",
        done.len()
    )];
    lines.extend(
        done.iter()
            .rev()
            .take(BRIEFING_LINES)
            .map(|act| format!("- {}", act.summary)),
    );
    if done.len() > BRIEFING_LINES {
        lines.push(format!("- 그 밖에 {}건", done.len() - BRIEFING_LINES));
    }
    lines.push(
        "브리핑 끝에 '제가 알아서 처리한 일'로 비슷한 것끼리 묶어 짧게 알리세요. 결정이나 답은 부탁하지 마세요."
            .to_owned(),
    );
    lines.join("\n")
}
