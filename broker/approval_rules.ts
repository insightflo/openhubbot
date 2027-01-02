/**
 * Approval requests under a rule of the owner ("do not ask me about this again").
 *
 * HubBot raises approval cards that run one act by themselves once approved.
 *   - every answer to one goes to HubBot with what it asked lately (Rust
 *     `/internal/approval-answered`). When the same kind of request was approved
 *     again and again, HubBot offers a rule on a card of its own;
 *   - once the owner accepted such a rule (`approve_request` in ask_rules.ts), a
 *     new card is read against it before it rings (Rust
 *     `/internal/rule-for-request`, no tools, two readings, and the stored act
 *     has to be of a plain kind). A clear match is approved under the rule.
 *     Everything else, and any doubt, failure or late answer, goes to the owner.
 *
 * Approval requests of other bots always ask: what they do after a yes is not on
 * record here. Money, deletion, publishing, deploys, accounts and secrets never
 * go by a rule; HubBot checks that (`approval_rules.rs`). Forms, keys, choices of
 * several and a round of the company's plan are not even read.
 *
 * Runtime dependencies are injected, so this module never imports the broker.
 * Licensed under AGPL-3.0 (see LICENSE).
 */

import type { Database } from "bun:sqlite";
import { type Row, factsOf, saysWhyAgain } from "./approval_merge";

const DAY_MS = 24 * 60 * 60_000;
/** The owner waits no longer than this for the reading. */
const MAX_MS = 90_000;
/** Within a day. More than this looks like a loop, so the owner sees it. */
const MAX_A_DAY = 10;
/** How far back an answer counts for a habit, and how many go along. */
const HABIT_MS = 14 * DAY_MS;
const MAX_EARLIER = 12;

const SETTING = "ask_rule:";
export const ruleOf = (bySetting: string | null | undefined): number | null =>
  bySetting?.startsWith(SETTING) ? Number(bySetting.slice(SETTING.length)) || null : null;

export type RuleExecutionStatus = "pending" | "confirmed" | "not_run" | "unheard";
const RULE_EXECUTION_STATUSES = new Set<string>(["pending", "confirmed", "not_run", "unheard"]);

export function normalizeRuleExecutionStatus(raw: unknown): RuleExecutionStatus | null {
  return typeof raw === "string" && RULE_EXECUTION_STATUSES.has(raw) ? (raw as RuleExecutionStatus) : null;
}

export function ensureApprovalRulesSchema(db: Database): void {
  const columns = new Set(
    (db.query("PRAGMA table_info(human_approvals)").all() as Array<{ name: string }>).map((column) => column.name),
  );
  if (columns.size === 0) return;
  if (!columns.has("rule_execution_status")) {
    db.run("ALTER TABLE human_approvals ADD COLUMN rule_execution_status TEXT");
  }
}

export interface ApprovalRulesDeps {
  db: Database;
  /** A HubBot that can read. */
  isReady: () => boolean;
  /** The rules about these cards that are on. */
  rules: () => Array<{ id: number; words: string }>;
  used: (ruleId: number) => void;
  askHubBot: (request: Record<string, unknown>, rules: Array<{ id: number; words: string }>) => Promise<{ rule: number; choice: string } | null>;
  tellHubBot: (answered: { person: string; bot: string; request: Record<string, unknown>; earlier: Array<Record<string, unknown>> }) => Promise<void>;
  /** Until it is clear whether this request repeats another one. */
  compared: (id: number) => Promise<void>;
  /** Approve a pending card. False when it was answered meanwhile. */
  approve: (id: number, choice: string, bySetting: string, note: string) => boolean;
  isHubBot: (requesterId: string) => boolean;
  redact: (text: string) => string;
  localTime: (iso: string) => string;
  now?: () => number;
}

export type ApprovalRules = ReturnType<typeof createApprovalRules>;

export function createApprovalRules(deps: ApprovalRulesDeps) {
  const { db } = deps;
  ensureApprovalRulesSchema(db);
  const now = deps.now ?? Date.now;
  const ago = (ms: number) => new Date(now() - ms).toISOString();
  const read = (id: number) => db.query("SELECT * FROM human_approvals WHERE id = ?").get(id) as Row | null;

  /** What a rule could be about at all. */
  const isPlain = (card: Row) => !card.vault_lease_meta_json && !card.multi_select && (!card.fields_json || card.fields_json === "[]")
    && deps.isHubBot(card.requester_id) && !isPlanOfARound(card.id);

  /** Goals and plans are the owner's to decide every time (broker/company.ts). */
  function isPlanOfARound(id: number): boolean {
    return db.query("SELECT 1 FROM company_cycles WHERE card_json <> '' AND json_extract(card_json, '$.id') = ? LIMIT 1").get(id) !== null;
  }

  const wentToday = () => (db.query(
    "SELECT COUNT(*) AS n FROM human_approvals WHERE by_setting GLOB ? AND status = 'approved' AND decided_at > ?",
  ).get(`${SETTING}*`, ago(DAY_MS)) as { n: number }).n;

  // The bot that says why it asks again has a reason to ask the person.
  const concerns = (card: Row) => card.status === "pending" && isPlain(card) && !saysWhyAgain(card.summary) && deps.rules().length > 0;

  async function look(id: number, isLate: () => boolean): Promise<void> {
    await deps.compared(id);
    const card = read(id);
    if (!card || !concerns(card) || !deps.isReady() || wentToday() >= MAX_A_DAY) return;
    const verdict = await deps.askHubBot(factsOf(card, deps.redact), deps.rules());
    // While HubBot was reading, the owner may have switched the rule off, and a
    // plan learns the number of its card only after the card was made.
    const rule = verdict && deps.rules().find(({ id: known }) => known === verdict.rule);
    // By then the owner may also hold the card, and others may have gone.
    if (!verdict || !rule || isLate() || !deps.isReady() || !isPlain(card) || wentToday() >= MAX_A_DAY) return;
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

    /**
     * Cards a rule answered whose outcome nobody heard: the hub stopped while
     * HubBot ran the act, or before it asked. `note` is the hub's line about the
     * answer. A card that is gone from its room was cleared away by the owner.
     *
     * Keyset-paginated by `afterId` (no age expiration cutoff) so callers can
     * drain every unresolved row in bounded batches regardless of age or count.
     */
    unheard(afterId = 0): Array<{ id: number; rule: number; note: number | null; room: string | null }> {
      return (db.query(
        `SELECT a.id, a.by_setting, card.room_id AS card_room, note.id AS note, note.room_id AS note_room FROM human_approvals a
          JOIN messages card ON card.id = a.relay_message_id
          LEFT JOIN messages note ON note.from_id = 'dashboard' AND note.id > card.id AND note.text GLOB '✅ [[]승인 완료 #' || a.id || ']*'
          WHERE a.id > ? AND a.by_setting GLOB ? AND a.status = 'approved'
            AND (a.rule_execution_status IS NULL OR a.rule_execution_status = 'pending')
            AND NOT EXISTS (SELECT 1 FROM messages heard WHERE heard.from_id = a.requester_id AND heard.id > card.id
              AND (heard.reply_to_id = note.id OR heard.text LIKE '%승인 카드 #' || a.id || '을 승인했지만%'))
          GROUP BY a.id ORDER BY a.id ASC LIMIT 20`,
      ).all(afterId, `${SETTING}*`) as Array<{ id: number; by_setting: string; card_room: string | null; note: number | null; note_room: string | null }>)
        .map((row) => ({ id: row.id, rule: ruleOf(row.by_setting) ?? 0, note: row.note, room: row.note_room ?? row.card_room }));
    },

    /** One-way transition from unresolved (`NULL`/`pending`) to a terminal execution outcome for an `ask_rule:*` card. */
    markExecutionStatus(id: number, status: RuleExecutionStatus): boolean {
      const updated = db.run(
        `UPDATE human_approvals
         SET rule_execution_status = ?
         WHERE id = ? AND by_setting GLOB ? AND status = 'approved'
           AND (rule_execution_status IS NULL OR rule_execution_status = 'pending')`,
        [status, id, `${SETTING}*`],
      );
      return (Number(updated.changes) || 0) === 1;
    },

    /** What went by a rule since yesterday, oldest first, for the daily briefing. */
    lately(): Array<{ id: number; title: string; bot: string; at: string; rule: number | null; rule_execution_status: RuleExecutionStatus | null }> {
      return (db.query(
        "SELECT * FROM human_approvals WHERE by_setting GLOB ? AND status = 'approved' AND decided_at > ? ORDER BY decided_at ASC LIMIT 20",
      ).all(`${SETTING}*`, ago(DAY_MS)) as Array<Row & { by_setting: string; rule_execution_status?: string | null }>).map((row) => ({
        id: row.id, title: deps.redact(row.title).slice(0, 120), bot: row.requester_alias || row.requester_id,
        at: deps.localTime(row.decided_at ?? ""), rule: ruleOf(row.by_setting),
        rule_execution_status: normalizeRuleExecutionStatus(row.rule_execution_status),
      }));
    },
  };
}

/** What the bot reads under an approval by a rule. */
function noteFor(rule: { id: number; words: string }): string {
  return `사용자가 수락한 '앞으로 묻지 않기' 규칙 ${rule.id}번(${rule.words})에 따른 승인입니다. 요청에 적은 그 일만 한 번 하세요. 적은 것과 사정이 다르면 멈추고 다시 여쭈세요. 문제가 생기면 허브봇에게 바로 알리세요.`;
}
