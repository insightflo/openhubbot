//! Lets an act that needs no person go ahead without a card (see `autonomy`).

use super::*;
use crate::autonomy::{self, Around, Way};

/// A slow answer costs the person less than a card they need not have got.
const READER_TIMEOUT: Duration = Duration::from_secs(75);
const HOUR_MS: i64 = 60 * 60 * 1000;
/// Nobody waits for a correction, so a slow model gets its time.
const ORDER_TIMEOUT: Duration = Duration::from_secs(120);
/// What the daily briefing looks back on.
const DAY_MS: i64 = 24 * HOUR_MS;
const BRIEFING_LINES: usize = 12;

/// What came of asking whether an act needs the person.
pub(super) enum Clearance {
    /// Not this module's to wave through; the ordinary gate stands.
    Person,
    Go {
        /// The person's own message asked for exactly this act.
        told: bool,
        /// The place an unattended message took within its limits.
        claim: Option<Claim>,
    },
    /// No person is needed, but not now either: what the model is told.
    Wait(&'static str),
}

/// A place taken within the limits of unattended messages. It is free again
/// when the message never goes out; a failed send keeps it, it may have arrived.
pub(super) struct Claim {
    pool: WorkSessionPool,
    id: i64,
    sent: bool,
}

impl Drop for Claim {
    fn drop(&mut self) {
        if !self.sent
            && let Err(error) = self.pool.release_own_send(self.id)
        {
            tracing::warn!(error = %error, "failed to release a message to a bot");
        }
    }
}

impl Clearance {
    /// The act is about to go out; from here on its place stays taken.
    pub(super) fn going(&mut self) {
        if let Self::Go {
            claim: Some(claim), ..
        } = self
        {
            claim.sent = true;
        }
    }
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
    /// HubBot's own line that message answers.
    pub(super) answered: Option<&'a str>,
    /// The job, for the limits of an unattended run.
    pub(super) job_id: Option<i64>,
    /// Set when a bot's report started this work; blank when nobody knows whose.
    pub(super) reporter: Option<&'a str>,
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
                reporter: self.reporter,
            },
        );
        let (text, told) = match &way {
            Way::Ask => return Clearance::Person,
            Way::Go => {
                return Clearance::Go {
                    told: false,
                    claim: None,
                };
            }
            Way::Told(_) if self.said.is_none_or(|said| said.trim().is_empty()) => {
                return Clearance::Person;
            }
            Way::Told(text) => (text, true),
            Way::Read(text) | Way::Note(text) => (text, false),
        };
        let redactor = secret_redactor_for_config(config);
        if plainly_the_persons(&redactor, text) {
            return Clearance::Person;
        }
        if self.sent_enough(action, peers) {
            return Clearance::Wait(ALREADY_SENT);
        }
        let facts = autonomy::reader_facts(
            &action_summary_with_context(action, peers, Some(self.context)),
            text,
            self.said.map(|said| redactor.redact(said)).as_deref(),
            self.answered.map(|line| redactor.redact(line)).as_deref(),
        );
        match self.read(&facts).await {
            Some(reading) if autonomy::cleared(&way, &reading) => {}
            _ => return Clearance::Person,
        }
        // Other runs may have written to this bot while the reader was reading.
        match self.claim(action, peers) {
            Some(claim) => Clearance::Go { told, claim },
            None => Clearance::Wait(ALREADY_SENT),
        }
    }

    /// Take a place within the limits before the message goes out. The outer
    /// `None` means that there is none left.
    fn claim(&self, action: &HubBotAction, peers: &[PeerInfo]) -> Option<Option<Claim>> {
        if self.job_id.is_none() || autonomy::addressee(action).is_none() {
            return Some(None);
        }
        let act = self.act(action, peers, false);
        self.pool
            .claim_own_send(
                &act,
                act.at_ms - HOUR_MS,
                autonomy::PER_RUN,
                autonomy::PER_HOUR,
            )
            .unwrap_or_else(|error| {
                tracing::warn!(error = %error, "failed to claim a message to a bot");
                None
            })
            .map(|id| {
                Some(Claim {
                    pool: self.pool.clone(),
                    id,
                    sent: false,
                })
            })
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
    pub(super) fn record(
        &self,
        action: &HubBotAction,
        peers: &[PeerInfo],
        ok: bool,
        clearance: Clearance,
    ) {
        let kept = match clearance {
            Clearance::Person | Clearance::Wait(_) => return,
            Clearance::Go {
                claim: Some(claim), ..
            } => self.pool.settle_own_send(claim.id, ok),
            Clearance::Go { claim: None, .. } => {
                self.pool.record_own_act(&self.act(action, peers, ok))
            }
        };
        if let Err(error) = kept {
            tracing::warn!(error = %error, "failed to record an act done without a card");
        }
    }

    fn act(&self, action: &HubBotAction, peers: &[PeerInfo], ok: bool) -> OwnActRow {
        let summary = action_summary_with_context(action, peers, Some(self.context))
            .split_whitespace()
            .collect::<Vec<_>>()
            .join(" ");
        OwnActRow {
            at_ms: i64::try_from(now_ms()).unwrap_or(i64::MAX),
            job_id: self.job_id,
            tool: action.tool_name().to_owned(),
            target_id: autonomy::addressee(action)
                .map(|bot| resolve_peer_id(bot, peers))
                .unwrap_or_default(),
            summary: clip_chars(
                &secret_redactor_for_config(&self.context.config).redact(&summary),
                160,
            ),
            ok,
        }
    }
}

/// A secret, a text too long to read in full, or a plain order to do what is
/// always the person's. Needs no model.
fn plainly_the_persons(redactor: &SecretRedactor, text: &str) -> bool {
    redactor.redact(text) != text
        || text.chars().count() > autonomy::MAX_READ_CHARS
        || autonomy::guarded_order(text).is_some()
}

/// Whether a bot may be set to work on `text` with nobody there to ask. For
/// corrections the broker makes. `None` when no judgement came: ask again later.
pub(super) async fn order_is_clear(
    llm: &HubBotLlmClient,
    redactor: &SecretRedactor,
    what: &str,
    text: &str,
) -> Option<bool> {
    if text.trim().is_empty() || plainly_the_persons(redactor, text) {
        return Some(false);
    }
    let messages = [
        LlmMessage::system(autonomy::READER_PROMPT),
        LlmMessage::user(autonomy::reader_facts(what, text, None, None)),
    ];
    let answer = tokio::time::timeout(
        ORDER_TIMEOUT,
        llm.complete_single_attempt(&messages, None, None),
    );
    let response = answer.await.ok()?.ok()?;
    Some(
        autonomy::parse_reading(&response.text)
            .is_some_and(|reading| autonomy::cleared(&Way::Read(String::new()), &reading)),
    )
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
