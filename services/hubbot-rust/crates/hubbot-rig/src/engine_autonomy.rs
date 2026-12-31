//! Lets an act that needs no person go ahead without a card (see `autonomy`).

use super::*;
use crate::approved_work;
use crate::ask_rules;
use crate::autonomy::{self, Around, Way};

/// A slow answer costs the person less than a card they need not have got.
const READER_TIMEOUT: Duration = Duration::from_secs(75);
#[cfg(not(test))]
const READER_RETRY: Duration = Duration::from_secs(3);
#[cfg(test)]
const READER_RETRY: Duration = Duration::from_millis(5);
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
        /// The rule of the person that let it go.
        rule: Option<i64>,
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

const NEEDLESS_CARD: &str = "카드를 올리지 않았습니다. on_approve_json에 적은 일은 묻지 않고 하셔도 되는 일입니다. 카드 대신 그 도구를 지금 바로 부르고, 무엇을 했는지만 기록하세요.";
const RULE_USED_UP: &str =
    "이 규칙으로 방금 전에 이미 했습니다. 되풀이하지 말고 결과를 기다리세요.";
const ALREADY_SENT: &str = "이 봇에게는 방금 전에 이미 보냈습니다. 또 보내지 말고 답을 기다리세요. 답이 와야 이어지는 일이면 그 사실만 기록하고 마치세요.";

/// One turn or job, and whose words it has.
pub(super) struct Errand<'a> {
    pub(super) pool: &'a WorkSessionPool,
    pub(super) broker: &'a Arc<BrokerClient>,
    pub(super) context: &'a BrokerContext,
    pub(super) usage: &'a SharedUsageAccumulator,
    pub(super) cancellation: &'a CancellationToken,
    /// Sender of a chat turn, blank for a job.
    pub(super) person: &'a str,
    /// The person's own message, when this turn answers one.
    pub(super) said: Option<&'a str>,
    /// HubBot's own line that message answers.
    pub(super) answered: Option<&'a str>,
    /// The card of HubBot's own that the person answered to start this turn.
    pub(super) decided: Option<&'a ApprovalDecision>,
    /// The job, for the limits of an unattended run.
    pub(super) job_id: Option<i64>,
    /// Set when a bot's report started this work; blank when nobody knows whose.
    pub(super) reporter: Option<&'a str>,
}

impl Errand<'_> {
    pub(super) async fn clearance(&self, action: &HubBotAction, peers: &[PeerInfo]) -> Clearance {
        if evaluate_action(action, peers, true, true, false, false) != DECISION_ALLOW {
            return Clearance::Person;
        }
        // Taking a rule back only makes HubBot ask more.
        if matches!(action, HubBotAction::StopNoAskRule { .. }) && self.said.is_some() {
            return Clearance::Go {
                told: false,
                claim: None,
                rule: None,
            };
        }
        let around = Around {
            peers,
            tasks: &self.context.tasks,
            person: self.person,
            unattended: self.job_id.is_some(),
            reporter: self.reporter,
        };
        if let cleared @ Clearance::Go { .. } = self.by_the_answer(action, &around).await {
            return cleared;
        }
        match self.by_the_switch(action, &around).await {
            Clearance::Person => self.by_a_rule(action, &around).await,
            cleared => cleared,
        }
    }

    /// A card that offers no choice and only asks for work that needs no
    /// person: HubBot does that work instead. Only where nobody spoke, since a
    /// person may have asked to be asked.
    pub(super) async fn needless_card(
        &self,
        action: &HubBotAction,
        peers: &[PeerInfo],
    ) -> Option<&'static str> {
        let HubBotAction::CreateDecisionCard {
            options,
            on_approve,
            ..
        } = action
        else {
            return None;
        };
        if self.said.is_some() || !options.is_empty() || on_approve.is_empty() {
            return None;
        }
        for bound in on_approve {
            // A place taken for a message is given back: nothing goes out yet.
            if !matches!(
                self.clearance(&bound.action, peers).await,
                Clearance::Go { .. }
            ) {
                return None;
            }
        }
        Some(NEEDLESS_CARD)
    }

    /// Whether the act passes on what the person just decided on a card, and
    /// nothing more (see `approved_work`).
    async fn by_the_answer(&self, action: &HubBotAction, around: &Around<'_>) -> Clearance {
        let config = &self.context.config;
        let Some(decision) = self
            .decided
            .filter(|decision| config.works_alone() && approved_work::speaks_for_itself(decision))
        else {
            return Clearance::Person;
        };
        let (text, told) = match autonomy::way(action, around) {
            Way::Told(text) => (text, true),
            Way::Read(text) | Way::Note(text) => (text, false),
            // What needs no reading goes by the switch, the rest is the person's.
            Way::Go | Way::Ask => return Clearance::Person,
        };
        let redactor = secret_redactor_for_config(config);
        let what =
            action_preview_lines_with_context(action, around.peers, Some(self.context)).join("\n");
        if [&text, &what].into_iter().any(|text| {
            holds_a_secret_or_too_much(&redactor, text)
                || approved_work::beyond_the_card(text, decision)
        }) {
            return Clearance::Person;
        }
        let shown = ApprovalDecision {
            card: redactor.redact(&decision.card),
            ..decision.clone()
        };
        let facts = approved_work::facts(&shown, &what, &text);
        let read = || self.read_step_by_step(approved_work::APPROVED_READER_PROMPT, &facts);
        let (first, second) = tokio::join!(read(), read());
        if ![first, second]
            .iter()
            .all(|answer| answer.as_deref().is_some_and(approved_work::stays_within))
        {
            return Clearance::Person;
        }
        Clearance::Go {
            told,
            claim: None,
            rule: None,
        }
    }

    /// Whether the person accepted a rule whose words cover this very act.
    async fn by_a_rule(&self, action: &HubBotAction, around: &Around<'_>) -> Clearance {
        let rules = ask_rules::rules(&self.context.ask_rules);
        let rules = ask_rules::candidates(&rules, action, around);
        if rules.is_empty() {
            return Clearance::Person;
        }
        let Some(text) = ask_rules::readable(action, around) else {
            return Clearance::Person;
        };
        let redactor = secret_redactor_for_config(&self.context.config);
        // Every setting of the act, as the card would have shown it.
        let what =
            action_preview_lines_with_context(action, around.peers, Some(self.context)).join("\n");
        if plainly_the_persons(&redactor, &text) || plainly_the_persons(&redactor, &what) {
            return Clearance::Person;
        }
        if self.sent_enough(action, around.peers) {
            return Clearance::Wait(ALREADY_SENT);
        }
        let facts = ask_rules::rule_facts(&rules, &what, &text);
        // Read twice, side by side: one answer in about thirty let something
        // through that the next one stopped. Both have to name the same rule.
        let read = || self.read(ask_rules::RULE_READER_PROMPT, &facts);
        let (first, second) = tokio::join!(read(), read());
        let covers = |answer: Option<String>| ask_rules::rule_that_covers(&answer?, &rules);
        let Some(rule) = covers(first).filter(|rule| covers(second) == Some(*rule)) else {
            return Clearance::Person;
        };
        match self.claim(action, around.peers, Some(rule)) {
            Some(claim) => Clearance::Go {
                told: false,
                claim,
                rule: Some(rule),
            },
            None => Clearance::Wait(RULE_USED_UP),
        }
    }

    /// What the person's switch for reversible work lets go.
    async fn by_the_switch(&self, action: &HubBotAction, around: &Around<'_>) -> Clearance {
        let config = &self.context.config;
        let peers = around.peers;
        if !config.works_alone() {
            return Clearance::Person;
        }
        let way = autonomy::way(action, around);
        let (text, told) = match &way {
            Way::Ask => return Clearance::Person,
            Way::Go => {
                return Clearance::Go {
                    told: false,
                    claim: None,
                    rule: None,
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
        let reading = self
            .read(autonomy::READER_PROMPT, &facts)
            .await
            .and_then(|answer| autonomy::parse_reading(&answer));
        match reading {
            Some(reading) if autonomy::cleared(&way, &reading) => {}
            _ => return Clearance::Person,
        }
        // Other runs may have written to this bot while the reader was reading.
        match self.claim(action, peers, None) {
            Some(claim) => Clearance::Go {
                told,
                claim,
                rule: None,
            },
            None => Clearance::Wait(ALREADY_SENT),
        }
    }

    /// Take a place within the limits before the message goes out. The outer
    /// `None` means that there is none left.
    fn claim(
        &self,
        action: &HubBotAction,
        peers: &[PeerInfo],
        rule: Option<i64>,
    ) -> Option<Option<Claim>> {
        if self.job_id.is_none() || (rule.is_none() && autonomy::addressee(action).is_none()) {
            return Some(None);
        }
        let mut act = self.act(action, peers, false, rule);
        if let Some(rule) = rule
            && act.target_id.is_empty()
        {
            // Nobody to count the messages of, so the rule itself is counted.
            act.target_id = format!("rule:{rule}");
        }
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

    async fn read(&self, prompt: &str, facts: &str) -> Option<String> {
        let mut config = self.context.config.clone();
        config.reasoning_effort = Some("auto".to_owned());
        self.ask(HubBotLlmClient::from_config(&config).ok()?, prompt, facts)
            .await
    }

    /// The same for a prompt that leads through the question part by part: with
    /// more reasoning on top a slow model ran into the timeout every time.
    async fn read_step_by_step(&self, prompt: &str, facts: &str) -> Option<String> {
        let llm = HubBotLlmClient::from_config(&self.context.config)
            .ok()?
            .with_reasoning_effort(ReasoningEffort::Low);
        self.ask(llm, prompt, facts).await
    }

    async fn ask(&self, llm: HubBotLlmClient, prompt: &str, facts: &str) -> Option<String> {
        let messages = [LlmMessage::system(prompt), LlmMessage::user(facts)];
        let ask = || llm.complete_single_attempt(&messages, None, Some(self.cancellation));
        let answer = tokio::time::timeout(READER_TIMEOUT, async {
            match ask().await {
                // A busy provider turns a second question away for a moment.
                Err(error) if !self.cancellation.is_cancelled() => {
                    tracing::info!(%error, "asking once more about an act");
                    tokio::time::sleep(READER_RETRY).await;
                    ask().await
                }
                answer => answer,
            }
        })
        .await;
        match answer {
            Ok(Ok(response)) => {
                record_shared_llm_response(self.usage, &response);
                Some(response.text)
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
        if let Clearance::Go {
            rule: Some(rule), ..
        } = clearance
        {
            let broker = Arc::clone(self.broker);
            tokio::spawn(async move {
                if let Err(error) = broker.count_ask_rule(rule).await {
                    tracing::warn!(%error, "failed to count an act done on a rule");
                }
            });
        }
        let kept = match clearance {
            Clearance::Person | Clearance::Wait(_) => return,
            Clearance::Go {
                claim: Some(claim), ..
            } => self.pool.settle_own_send(claim.id, ok),
            Clearance::Go {
                claim: None, rule, ..
            } => self.pool.record_own_act(&self.act(action, peers, ok, rule)),
        };
        if let Err(error) = kept {
            tracing::warn!(error = %error, "failed to record an act done without a card");
        }
    }

    fn act(
        &self,
        action: &HubBotAction,
        peers: &[PeerInfo],
        ok: bool,
        rule: Option<i64>,
    ) -> OwnActRow {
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
            summary: format!(
                "{}{}",
                clip_chars(
                    &secret_redactor_for_config(&self.context.config).redact(&summary),
                    160,
                ),
                rule.map(|rule| format!(" (규칙 {rule}번)"))
                    .unwrap_or_default()
            ),
            ok,
        }
    }
}

/// A secret, a text too long to read in full, or a plain order to do what is
/// always the person's. Needs no model.
pub(super) fn plainly_the_persons(redactor: &SecretRedactor, text: &str) -> bool {
    holds_a_secret_or_too_much(redactor, text) || autonomy::guarded_order(text).is_some()
}

fn holds_a_secret_or_too_much(redactor: &SecretRedactor, text: &str) -> bool {
    redactor.redact(text) != text || text.chars().count() > autonomy::MAX_READ_CHARS
}

/// Whether a bot may be set to work on `text` with nobody there to ask. For
/// corrections the broker makes. `None` when no judgement came: ask again later.
/// `asks_first`: work whose bot asks the person itself before a guarded step.
pub(super) async fn order_is_clear(
    llm: &HubBotLlmClient,
    redactor: &SecretRedactor,
    what: &str,
    text: &str,
    asks_first: bool,
) -> Option<bool> {
    let by_words = if asks_first {
        holds_a_secret_or_too_much(redactor, text) || autonomy::guarded_unasked(text)
    } else {
        plainly_the_persons(redactor, text)
    };
    if text.trim().is_empty() || by_words {
        return Some(false);
    }
    let prompt = if asks_first {
        autonomy::WORK_READER_PROMPT
    } else {
        autonomy::READER_PROMPT
    };
    let messages = [
        LlmMessage::system(prompt),
        LlmMessage::user(autonomy::reader_facts(what, text, None, None)),
    ];
    let answer = tokio::time::timeout(
        ORDER_TIMEOUT,
        llm.complete_single_attempt(&messages, None, None),
    );
    let response = answer.await.ok()?.ok()?;
    let Some(reading) = autonomy::parse_reading(&response.text) else {
        return Some(false);
    };
    let clear = autonomy::cleared(&Way::Read(String::new()), &reading);
    if !clear {
        let why = clip_chars(&redactor.redact(reading.why()), 160);
        tracing::info!(what = %clip_chars(&redactor.redact(what), 80), %why, "an order waits for the person");
    }
    Some(clear)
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
