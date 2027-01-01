/**
 * Approval requests under a rule of the owner ("do not ask me about this again").
 *
 * Most of what the owner presses are approval cards. So:
 *   - every answer to one goes to HubBot with what the same bot asked lately
 *     (Rust `/internal/approval-answered`). When the same kind of request was
 *     approved again and again, HubBot offers a rule on a card of its own;
 *   - once the owner accepted such a rule (`approve_request` in ask_rules.ts), a
 *     new request of that bot is read against it before it rings (Rust
 *     `/internal/rule-for-request`, no tools, two readings). A clear match is
 *     approved under the rule. Everything else, and any doubt, failure or late
 *     answer, goes to the owner as before.
 *
 * Money, deletion, publishing, deploys, accounts and secrets never go by a rule;
 * HubBot checks that (`approval_rules.rs`). Forms, keys, choices of several and
 * a round of the company's plan are not even read.
 *
 * Runtime dependencies are injected, so this module never imports the broker.
 * Licensed under AGPL-3.0 (see LICENSE).
 */

import type { Database } from "bun:sqlite";
import { type Row, factsOf, saysWhyAgain } from "./approval_merge";

const DAY_MS = 24 * 60 * 60_000;
/** The owner waits no longer than this for the reading. */
const MAX_MS = 90_000;
/** Of one bot within a day. More than this looks like a loop, so the owner sees it. */
const MAX_A_DAY = 10;
/** How far back an answer counts for a habit, and how many go along. */
const HABIT_MS = 14 * DAY_MS;
const MAX_EARLIER = 12;

const SETTING = "ask_rule:";
export const ruleOf = (bySetting: string | null | undefined): number | null =>
  bySetting?.startsWith(SETTING) ? Number(bySetting.slice(SETTING.length)) || null : null;

export interface ApprovalRulesDeps {
  db: Database;
  /** A HubBot that can read. */
  isReady: () => boolean;
  /** The rules that are on for the requests of this bot. */
  rulesFor: (requesterId: string) => Array<{ id: number; words: string }>;
  used: (ruleId: number) => void;
  askHubBot: (request: Record<string, unknown>, rules: Array<{ id: number; words: string }>, own: boolean) => Promise<{ rule: number; choice: string } | null>;
  tellHubBot: (answered: { person: string; bot: string; request: Record<string, unknown>; earlier: Array<Record<string, unknown>> }) => Promise<void>;
  /** Until it is clear whether this request repeats another one. */
  compared: (id: number) => Promise<void>;
  /** Approve a pending card. False when it was answered meanwhile. */
  approve: (id: number, choice: string, bySetting: string, note: string) => boolean;
  /** HubBot itself or a bot of the owner's, not one at an outside provider. */
  isOwnBot: (requesterId: string) => boolean;
  isHubBot: (requesterId: string) => boolean;
  redact: (text: string) => string;
  localTime: (iso: string) => string;
  now?: () => number;
}

export type ApprovalRules = ReturnType<typeof createApprovalRules>;

export function createApprovalRules(deps: ApprovalRulesDeps) {
  const { db } = deps;
  const now = deps.now ?? Date.now;
  const ago = (ms: number) => new Date(now() - ms).toISOString();
  const read = (id: number) => db.query("SELECT * FROM human_approvals WHERE id = ?").get(id) as Row | null;

  /** What a rule could be about at all. */
  const isPlain = (card: Row) => !card.vault_lease_meta_json && !card.multi_select && (!card.fields_json || card.fields_json === "[]")
    && deps.isOwnBot(card.requester_id) && !isPlanOfARound(card.id);

  /** Goals and plans are the owner's to decide every time (broker/company.ts). */
  function isPlanOfARound(id: number): boolean {
    return db.query("SELECT 1 FROM company_cycles WHERE card_json <> '' AND json_extract(card_json, '$.id') = ? LIMIT 1").get(id) !== null;
  }

  const wentToday = (bot: string) => (db.query(
    "SELECT COUNT(*) AS n FROM human_approvals WHERE by_setting GLOB ? AND status = 'approved' AND requester_id = ? AND decided_at > ?",
  ).get(`${SETTING}*`, bot, ago(DAY_MS)) as { n: number }).n;

  // The bot that says why it asks again has a reason to ask the person.
  const concerns = (card: Row) => card.status === "pending" && isPlain(card) && !saysWhyAgain(card.summary) && deps.rulesFor(card.requester_id).length > 0;

  async function look(id: number, isLate: () => boolean): Promise<void> {
    await deps.compared(id);
    const card = read(id);
    if (!card || !concerns(card) || !deps.isReady() || wentToday(card.requester_id) >= MAX_A_DAY) return;
    const verdict = await deps.askHubBot(factsOf(card, deps.redact), deps.rulesFor(card.requester_id), deps.isHubBot(card.requester_id));
    // While HubBot was reading, the owner may have switched the rule off, and a
    // plan learns the number of its card only after the card was made.
    const rule = verdict && deps.rulesFor(card.requester_id).find(({ id: known }) => known === verdict.rule);
    // By then the owner may also hold the card, and others may have gone.
    if (!verdict || !rule || isLate() || !deps.isReady() || !isPlain(card) || wentToday(card.requester_id) >= MAX_A_DAY) return;
    if (deps.approve(id, verdict.choice, `${SETTING}${rule.id}`, noteFor(rule))) deps.used(rule.id);
  }

  /** An answered request, with whether it was a plain yes. */
  function answered(row: Row): Record<string, unknown> {
    const picked = row.selected_option ?? "";
    const note = (row.decision_note ?? "").trim();
    return { ...factsOf(row, deps.redact), yes: row.status === "approved" && (!note || note === picked.trim()), picked: deps.redact(picked) };
  }

  return {
    /** The reading of a request that was just stored, or null when no rule is about it. It never fails and never takes long. */
    reading(id: number, maxMs = MAX_MS): Promise<void> | null {
      const card = read(id);
      if (!card || !concerns(card) || !deps.isReady()) return null;
      let timer: ReturnType<typeof setTimeout> | undefined;
      let late = false;
      const looked = look(id, () => late).catch((error) => {
        console.warn(`[approval-rules] #${id}: ${error instanceof Error ? error.message : String(error)}`);
      });
      return Promise.race([looked, new Promise<void>((resolve) => { timer = setTimeout(() => { late = true; resolve(); }, maxMs); })]).finally(() => clearTimeout(timer));
    },

    /** The owner answered this card: HubBot looks whether that has become a habit. */
    decided(id: number): void {
      const card = read(id);
      if (!card || card.status !== "approved" || (card as { by_setting?: string | null }).by_setting || !card.decided_at || !deps.isReady() || !isPlain(card)) return;
      const earlier = (db.query(
        `SELECT * FROM human_approvals WHERE requester_id = ? AND target_human_id = ? AND id <> ? AND decided_at > ?
          AND status IN ('approved', 'rejected', 'revised') AND by_setting IS NULL AND replaced_by IS NULL ORDER BY decided_at DESC, id DESC LIMIT 60`,
      ).all(card.requester_id, card.target_human_id, card.id, ago(HABIT_MS)) as Row[]).filter(isPlain).slice(0, MAX_EARLIER);
      if (!earlier.length) return;
      // The web board presses as "dashboard", but the owner's cards are in their own name.
      const pressed = (card as { decided_by?: string | null }).decided_by;
      const person = pressed && pressed !== "dashboard" ? pressed : card.target_human_id;
      deps.tellHubBot({ person, bot: card.requester_id, request: answered(card), earlier: earlier.map(answered) }).catch((error) => {
        console.warn(`[approval-rules] #${id}: HubBot was not told: ${error instanceof Error ? error.message : String(error)}`);
      });
    },

    /** What went by a rule since yesterday, oldest first, for the daily briefing. */
    lately(): Array<{ id: number; title: string; bot: string; at: string; rule: number | null }> {
      return (db.query(
        "SELECT * FROM human_approvals WHERE by_setting GLOB ? AND status = 'approved' AND decided_at > ? ORDER BY decided_at ASC LIMIT 20",
      ).all(`${SETTING}*`, ago(DAY_MS)) as Array<Row & { by_setting: string }>).map((row) => ({
        id: row.id, title: deps.redact(row.title).slice(0, 120), bot: row.requester_alias || row.requester_id,
        at: deps.localTime(row.decided_at ?? ""), rule: ruleOf(row.by_setting),
      }));
    },
  };
}

/** What the bot reads under an approval by a rule. */
function noteFor(rule: { id: number; words: string }): string {
  return `사용자가 수락한 '앞으로 묻지 않기' 규칙 ${rule.id}번(${rule.words})에 따른 승인입니다. 요청에 적은 그 일만 한 번 하세요. 적은 것과 사정이 다르면 멈추고 다시 여쭈세요. 문제가 생기면 허브봇에게 바로 알리세요.`;
}
