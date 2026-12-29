//! What HubBot puts to the person by itself after a turn: a rule about an act
//! they keep saying yes to, or a skill they taught it (see `ask_rules`).
//!
//! Nothing here acts. A proposal is an ordinary confirmation card, at most two
//! a day, never while another card waits, and never twice about the same thing.

use super::*;
use crate::ask_rules;
use crate::autonomy::Around;

/// Lets the answer of the turn land in the room first.
pub(super) const AFTER_TURN: Duration = Duration::from_secs(4);
const ANSWER_TIMEOUT: Duration = Duration::from_secs(90);
/// This many yeses to the same kind of act make a rule worth proposing.
const YESES: usize = 2;
const OFFERS_PER_DAY: usize = 2;
const DAY_MS: i64 = 24 * 60 * 60 * 1000;
/// A skill that HubBot wanted to change is left alone this long.
const SKILL_REST_MS: i64 = 30 * DAY_MS;
/// The cards a rule is worded from.
const CARDS_READ: usize = 5;
const MESSAGES_READ: u32 = 60;
const MESSAGE_CHARS: usize = 600;

/// `HUBBOT_PROPOSALS=0` keeps HubBot from proposing anything by itself.
pub(super) fn after_turn_from_env() -> Option<Duration> {
    let off = std::env::var("HUBBOT_PROPOSALS")
        .is_ok_and(|value| matches!(value.trim(), "0" | "false" | "off"));
    (!off).then_some(AFTER_TURN)
}

fn epoch_ms() -> i64 {
    i64::try_from(now_ms()).unwrap_or(i64::MAX)
}

fn rule_key(tool: &str, bots: &[String]) -> String {
    format!("rule:{tool}:{}", bots.join(","))
}

/// Whether an answer leaves the person with a question.
fn asks_something(answer: &str) -> bool {
    let last = answer.trim_end().lines().last().unwrap_or_default();
    answer.contains("[선택지]") || last.contains(['?', '？'])
}

impl HubBotEngine {
    /// Propose something after a turn of the person that is over. Runs beside
    /// the answer and never holds it up.
    pub(super) fn propose_after(&self, request: &HubBotTurnRequest, output: &TurnExecutionOutput) {
        let Some(delay) = self.propose_after_turn else {
            return;
        };
        if request.voice_call || !request.message_id.is_some_and(|id| id > 0) {
            return;
        }
        // A press on a card has run when its answer is no card itself.
        let ran = (!output.staged).then(|| output.action_id.clone()).flatten();
        // A "네" to HubBot's own question must not land on a proposal below it.
        let waits = output.staged || asks_something(&output.text);
        let (engine, request) = (self.clone(), request.clone());
        tokio::spawn(async move {
            tokio::time::sleep(delay).await;
            if let Err(error) = engine.propose(&request, ran.as_deref(), waits).await {
                tracing::warn!(%error, "nothing could be proposed after a turn");
            }
        });
    }

    async fn propose(
        &self,
        request: &HubBotTurnRequest,
        ran: Option<&str>,
        waits: bool,
    ) -> Result<(), EngineError> {
        let room = request.reply_room_id().to_owned();
        let turns = match ran {
            // A press on a card is an answer, not a talk.
            Some(_) => 0,
            None => self.pool.count_offer(&format!("turns:{room}"), 1)?,
        };
        let due = turns >= ask_rules::TURNS_PER_LOOK;
        if waits || (ran.is_none() && !due) {
            return Ok(());
        }
        // One at a time: the limits below are looked at before and after a
        // model answer that can take a while.
        let Ok(_alone) = self.proposing.try_lock() else {
            return Ok(());
        };
        if !self.may_propose(&room)? {
            return Ok(());
        }
        let context = self.load_context(request).await;
        let peers = parse_peer_infos(&context.peers);
        if !a_person_is_here(request, &peers) {
            return Ok(());
        }
        let proposal = match ran {
            Some(card) => {
                self.rule_to_propose(request, card, &context, &peers)
                    .await?
            }
            None => {
                self.pool.count_offer(&format!("turns:{room}"), -turns)?;
                self.skill_to_propose(&room, &context, &peers).await?
            }
        };
        let Some((key, action, why)) = proposal else {
            return Ok(());
        };
        let preview = render_confirmation_preview(
            std::slice::from_ref(&action),
            &peers,
            Some(&context),
            0,
            0,
        );
        let preview = preview.replacen("\n\n[선택지]", &format!("\n{why}\n\n[선택지]"), 1);
        let batch = PendingBatch {
            id: self.next_batch_id("offer"),
            sender_id: request.sender_id.clone(),
            room_id: room.clone(),
            summary: action_summary_with_context(&action, &peers, Some(&context)),
            actions: vec![action],
            request_text: request.text.clone(),
            preview: preview.clone(),
            created_at_ms: now_ms(),
            ..PendingBatch::default()
        };
        // A card may have come up while the model was thinking.
        if !self.may_propose(&room)? {
            return Ok(());
        }
        let cards = Cards(&self.pool);
        cards.stage(&batch)?;
        let posted = self
            .broker
            .post_hubbot_message_with_options(
                &preview,
                Some(&room),
                Some(&request.sender_id),
                None,
                None,
                HubBotPostOptions {
                    decision_needed: true,
                    ..HubBotPostOptions::default()
                },
            )
            .await;
        if let Err(error) = posted {
            // Nobody has seen it, so no "네" may run it.
            cards.withdraw(&batch.id);
            tracing::warn!(%error, "a proposal could not be posted");
            return Ok(());
        }
        // Kept even when the card is refused or left alone: once is enough.
        self.pool.record_offer(&key, epoch_ms(), &batch.summary)?;
        Ok(())
    }

    /// Not too many today, and no other card waiting in this room.
    fn may_propose(&self, room: &str) -> Result<bool, EngineError> {
        Ok(
            self.pool.offers_since(epoch_ms() - DAY_MS)? < OFFERS_PER_DAY
                && !Cards(&self.pool)
                    .waiting(now_ms(), 0)
                    .iter()
                    .any(|card| card.room_id == room),
        )
    }

    /// A rule the person accepted, however it came up, is never proposed again:
    /// when it is gone from the list, they switched it off or deleted it.
    pub(super) fn remember_rule(
        &self,
        tool: &str,
        bots: &[String],
        words: &str,
        peers: &[PeerInfo],
    ) {
        let mut bots: Vec<String> = bots.iter().map(|bot| resolve_peer_id(bot, peers)).collect();
        bots.sort();
        bots.dedup();
        let key = rule_key(tool, &bots);
        let label = format!("앞으로 묻지 않기: {words}");
        // Noted as long ago, so it takes no place from today's proposals.
        let noted = self.pool.was_offered(&key, 0).and_then(|known| {
            if known {
                return Ok(());
            }
            self.pool.record_offer(&key, 1, &label)
        });
        if let Err(error) = noted {
            tracing::warn!(%error, "could not note an accepted rule");
        }
    }

    /// A rule about what this card did, when the person has now said yes to the
    /// same kind of act often enough and never no.
    async fn rule_to_propose(
        &self,
        request: &HubBotTurnRequest,
        card: &str,
        context: &BrokerContext,
        peers: &[PeerInfo],
    ) -> Result<Option<(String, HubBotAction, String)>, EngineError> {
        let answered = Cards(&self.pool).answered(&request.sender_id);
        let Some(ran) = answered.iter().find(|(batch, _)| batch.id == card) else {
            return Ok(None);
        };
        let kind_of = |action: &HubBotAction| {
            let bots = ask_rules::bots_of(action, &context.tasks, peers);
            (action.tool_name(), bots)
        };
        let around = Around {
            peers,
            tasks: &context.tasks,
            person: &request.sender_id,
            unattended: false,
            reporter: None,
        };
        let redactor = secret_redactor_for_config(&context.config);
        // A rule that would not have spared this card is none to propose.
        let spares = |action: &HubBotAction| {
            ask_rules::readable(action, &around)
                .is_some_and(|text| !alone::plainly_the_persons(&redactor, &text))
        };
        let rules = ask_rules::rules(&context.ask_rules);
        for action in &ran.0.actions {
            let (tool, bots) = kind_of(action);
            let key = rule_key(tool, &bots);
            if ask_rules::refusal(tool, "같은 일 되풀이", &bots).is_some()
                || rules
                    .iter()
                    .any(|rule| rule.tool == tool && rule.bot_ids == bots)
                || self.pool.was_offered(&key, 0)?
            {
                continue;
            }
            let same: Vec<(&PendingBatch, bool, &HubBotAction)> = answered
                .iter()
                .flat_map(|(batch, yes)| batch.actions.iter().map(move |act| (batch, *yes, act)))
                .filter(|(_, _, act)| kind_of(act) == (tool, bots.clone()))
                .collect();
            if same.len() < YESES || !same.iter().all(|(_, yes, act)| *yes && spares(act)) {
                continue;
            }
            let listed = same
                .iter()
                .rev()
                .take(CARDS_READ)
                .map(|(batch, _, act)| {
                    let what = action_preview_lines_with_context(act, peers, Some(context));
                    format!(
                        "- 사람의 말: {}\n  한 일: {}",
                        clip_chars(&batch.request_text, MESSAGE_CHARS),
                        clip_chars(&what.join(" / "), MESSAGE_CHARS)
                    )
                })
                .collect::<Vec<_>>()
                .join("\n");
            let facts = format!(
                "일의 종류: {}\n대상 봇: {}\n<승인한 카드>\n{}\n</승인한 카드>",
                ask_rules::kind_label(tool),
                ask_rules::bot_names(&bots, peers),
                redactor
                    .redact(&listed)
                    .replace('<', "〈")
                    .replace('>', "〉"),
            );
            let Some(answer) = self
                .ask_quietly(context, ask_rules::RULE_OFFER_PROMPT, &facts)
                .await
            else {
                return Ok(None);
            };
            let Ok(Some(words)) = ask_rules::offered_words(&answer) else {
                continue;
            };
            if ask_rules::refusal(tool, &words, &bots).is_some() || redactor.redact(&words) != words
            {
                continue;
            }
            let why = format!(
                "같은 일을 {}번 승인하셔서 여쭙습니다. 취소하시면 다시 권하지 않습니다.",
                same.len()
            );
            let action = HubBotAction::ProposeNoAskRule {
                tool: tool.to_owned(),
                words,
                bot_ids: bots,
                replaces: None,
            };
            return Ok(Some((key, action, why)));
        }
        Ok(None)
    }

    /// A skill worth adding or changing after the last turns in this room.
    async fn skill_to_propose(
        &self,
        room: &str,
        context: &BrokerContext,
        peers: &[PeerInfo],
    ) -> Result<Option<(String, HubBotAction, String)>, EngineError> {
        let redactor = secret_redactor_for_config(&context.config);
        let page = self
            .broker
            .read_room_messages(room, Some(MESSAGES_READ), None)
            .await?;
        let mut said = Vec::new();
        let mut talk = Vec::new();
        for row in &page.messages {
            let from = row["from_id"].as_str().unwrap_or_default();
            let text = redactor.redact(row["text"].as_str().unwrap_or_default().trim());
            let text = clip_chars(&text, MESSAGE_CHARS);
            if text.is_empty() {
                continue;
            }
            let person = from == "dashboard"
                || resolve_peer(from, peers)
                    .is_some_and(|peer| classify_peer_info(peer) == TARGET_HUMAN);
            let who = if person {
                "사람"
            } else if from == HUBBOT_ID {
                "허브봇"
            } else {
                "봇"
            };
            // One line each, so no text can pretend to be another speaker.
            let line = text.split_whitespace().collect::<Vec<_>>().join(" ");
            talk.push(format!("{who}: {line}"));
            if person {
                said.push(text);
            }
        }
        // The whole text of every skill: a change starts from what it says now.
        let skills = self.broker.list_hubbot_skills().await?;
        let custom = skills["custom_skills"]
            .as_array()
            .cloned()
            .unwrap_or_default();
        let field = |row: &Value, name: &str| row[name].as_str().unwrap_or_default().to_owned();
        let slugs: Vec<String> = custom.iter().map(|row| field(row, "slug")).collect();
        let listed = custom
            .iter()
            .map(|row| {
                format!(
                    "[{}] {}\n{}",
                    field(row, "slug"),
                    field(row, "name"),
                    field(row, "prompt")
                )
            })
            .collect::<Vec<_>>()
            .join("\n---\n");
        let facts = |text: &str| text.replace('<', "〈").replace('>', "〉");
        let facts = format!(
            "<대화>\n{}\n</대화>\n<지금 스킬>\n{}\n</지금 스킬>\n<이미 제안한 것>\n{}\n</이미 제안한 것>",
            facts(&talk.join("\n")),
            facts(&redactor.redact(&listed)),
            facts(&self.pool.offered_labels("skill:", 20)?.join("\n")),
        );
        let Some(answer) = self
            .ask_quietly(context, ask_rules::LOOK_BACK_PROMPT, &facts)
            .await
        else {
            return Ok(None);
        };
        let Some(idea) = ask_rules::skill_idea(&answer, &said, &slugs) else {
            return Ok(None);
        };
        // The same new skill comes once; a change to one may come again later.
        let since = match &idea.action {
            HubBotAction::CreateCustomSkill { .. } => 0,
            _ => epoch_ms() - SKILL_REST_MS,
        };
        let key = format!("skill:{}", idea.slug);
        if self.pool.was_offered(&key, since)? {
            return Ok(None);
        }
        let why = format!("왜 권하는지: {}", strip_trailing_choice_blocks(&idea.why));
        Ok(Some((key, idea.action, why)))
    }

    /// One tool-free answer that nobody waits for.
    async fn ask_quietly(
        &self,
        context: &BrokerContext,
        prompt: &str,
        facts: &str,
    ) -> Option<String> {
        let mut config = context.config.clone();
        config.reasoning_effort = Some("auto".to_owned());
        let llm = HubBotLlmClient::from_config(&config).ok()?;
        let messages = [LlmMessage::system(prompt), LlmMessage::user(facts)];
        match tokio::time::timeout(
            ANSWER_TIMEOUT,
            llm.complete_single_attempt(&messages, None, None),
        )
        .await
        {
            Ok(Ok(response)) => Some(response.text),
            Ok(Err(error)) => {
                tracing::warn!(%error, "looking back at a turn failed");
                None
            }
            Err(_) => None,
        }
    }
}
