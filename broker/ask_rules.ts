// "Do not ask me about this again": what the owner took HubBot's card off.
//
// HubBot proposes a rule on a confirmation card and only the owner's press
// stores it. A rule names one kind of act (one tool), in the owner's words, and
// the bots it reaches. HubBot reads the words again for every act
// (services/hubbot-rust `ask_rules.rs`); this module keeps the rules, checks
// who may store one, and shows them to the clients.
//
// A bot can never store or widen a rule. Anyone may stop one: that only makes
// HubBot ask more.

import type { Database } from "bun:sqlite";

import { detectSecretOrPii } from "../hubbot_manual";

/** The kinds of act a rule may cover, the same list as `COVERABLE` in Rust. */
export const ASK_RULE_TOOLS: readonly string[] = [
  "ask_bot_status",
  "send_message_to_bot",
  "broadcast_message",
  "create_and_assign_task",
  "update_task",
  "reassign_task",
  "hide_task_room",
  "hide_done_task_rooms",
  "reconnect_bot",
  "create_room",
  "update_room",
  "create_routine",
  "update_routine",
  "run_routine_now",
  "create_watcher",
  "toggle_watcher",
  "check_watcher_now",
];

/** More than this and nobody knows any more what HubBot does unasked. */
const MAX_ACTIVE = 30;
const WORDS_MIN = 4;
const WORDS_MAX = 160;
const BOTS_MAX = 5;
/** A card can be pressed for a day (`CARD_LIFETIME_MS` in Rust). */
const CARD_LIFETIME_MS = 24 * 60 * 60_000;

export class AskRuleError extends Error {
  constructor(message: string, readonly status: number, readonly code: string) {
    super(message);
    this.name = "AskRuleError";
  }
}

export interface AskRule {
  id: number;
  tool: string;
  words: string;
  bots: Array<{ id: string; name: string }>;
  enabled: boolean;
  created_at: string;
  updated_at: string;
  used_count: number;
  last_used_at: string | null;
}

export interface AskRulesDeps {
  db: Database;
  hubBotId: string;
  peer: (id: string) => { id: string; name: string; isBot: boolean } | null;
  runtimeSecrets: () => string[];
  redact: (text: string, extra?: string[]) => string;
}

interface Row {
  id: number;
  tool: string;
  words: string;
  bot_ids_json: string;
  enabled: number;
  created_at: string;
  updated_at: string;
  used_count: number;
  last_used_at: string | null;
}

export function ensureAskRulesSchema(db: Database): void {
  db.run(`
    CREATE TABLE IF NOT EXISTS hubbot_ask_rules (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      tool TEXT NOT NULL,
      words TEXT NOT NULL,
      bot_ids_json TEXT NOT NULL DEFAULT '[]',
      enabled INTEGER NOT NULL DEFAULT 1,
      accepted_by TEXT NOT NULL,
      confirm_message_id INTEGER NOT NULL,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL,
      used_count INTEGER NOT NULL DEFAULT 0,
      last_used_at TEXT
    )
  `);
}

const oneLine = (text: string): string => text.replace(/\s+/g, " ").trim();

export function createAskRules(deps: AskRulesDeps) {
  const { db } = deps;

  function view(row: Row): AskRule {
    let ids: string[] = [];
    try {
      const parsed: unknown = JSON.parse(row.bot_ids_json);
      if (Array.isArray(parsed)) ids = parsed.filter((id): id is string => typeof id === "string");
    } catch {
      /* An unreadable list matches no bot in Rust either. */
    }
    return {
      id: row.id,
      tool: row.tool,
      words: row.words,
      bots: ids.map((id) => ({ id, name: deps.peer(id)?.name ?? id })),
      enabled: row.enabled === 1,
      created_at: row.created_at,
      updated_at: row.updated_at,
      used_count: row.used_count,
      last_used_at: row.last_used_at,
    };
  }

  function find(id: number): Row {
    const row = db.query("SELECT * FROM hubbot_ask_rules WHERE id = ?").get(id) as Row | null;
    if (!row) throw new AskRuleError(`rule ${id} not found`, 404, "not_found");
    return row;
  }

  function list(): AskRule[] {
    return (db.query("SELECT * FROM hubbot_ask_rules ORDER BY enabled DESC, id ASC").all() as Row[]).map(view);
  }

  /**
   * The words must stand on a card that HubBot put in the room where the owner
   * answered, before that answer. Without it any answer of the owner could be
   * cited for a rule they never saw.
   */
  function wasShown(words: string, confirmMessageId: number): boolean {
    const answer = db.query("SELECT room_id, sent_at FROM messages WHERE id = ?").get(confirmMessageId) as
      { room_id: string | null; sent_at: string } | null;
    if (!answer) return false;
    const since = new Date(Date.parse(answer.sent_at) - CARD_LIFETIME_MS).toISOString();
    const cards = db.query(`
      SELECT text FROM messages
      WHERE from_id = ? AND room_id IS ? AND id < ? AND sent_at >= ? AND text LIKE '%실행 전 확인이 필요합니다%'
      ORDER BY id DESC LIMIT 200
    `).all(deps.hubBotId, answer.room_id, confirmMessageId, since) as Array<{ text: string }>;
    return cards.some((card) => oneLine(card.text).includes(words));
  }

  function create(
    body: Record<string, unknown>,
    confirmation: { by: string; messageId: number },
  ): AskRule {
    const invalid = (message: string) => new AskRuleError(message, 400, "invalid_rule");
    const tool = typeof body.tool === "string" ? body.tool.trim() : "";
    if (!ASK_RULE_TOOLS.includes(tool)) throw invalid("this kind of act always needs the owner's yes");
    const words = typeof body.words === "string" ? oneLine(body.words) : "";
    const length = Array.from(words).length;
    if (length < WORDS_MIN || length > WORDS_MAX) throw invalid(`words must be ${WORDS_MIN}..${WORDS_MAX} characters`);
    if (/[\p{Cc}\p{Cf}[\]`<>]/u.test(words)) throw invalid("words contain characters that a rule cannot hold");
    if (detectSecretOrPii(words, deps.runtimeSecrets(), deps.redact)) throw invalid("words contain a secret or personal data");
    const rawBots = Array.isArray(body.bot_ids) ? body.bot_ids : [];
    if (rawBots.length > BOTS_MAX) throw invalid(`at most ${BOTS_MAX} bots`);
    const botIds = [...new Set(rawBots.map((raw) => {
      const peer = typeof raw === "string" ? deps.peer(raw.trim()) : null;
      if (!peer?.isBot) throw invalid(`unknown bot: ${String(raw)}`);
      return peer.id;
    }))].sort();
    if (!wasShown(words, confirmation.messageId)) {
      throw new AskRuleError("the owner has not seen these words on a card", 403, "human_only");
    }
    const replaces = body.replaces === undefined || body.replaces === null ? null : Number(body.replaces);
    const now = new Date().toISOString();
    const botIdsJson = JSON.stringify(botIds);
    return db.transaction(() => {
      if (replaces !== null) {
        find(replaces);
        db.query("UPDATE hubbot_ask_rules SET enabled = 0, updated_at = ? WHERE id = ?").run(now, replaces);
      }
      // The same rule again only switches the old row back on.
      const same = db.query("SELECT * FROM hubbot_ask_rules WHERE tool = ? AND words = ? AND bot_ids_json = ?")
        .get(tool, words, botIdsJson) as Row | null;
      if (!same?.enabled) {
        const { n } = db.query("SELECT COUNT(*) AS n FROM hubbot_ask_rules WHERE enabled = 1").get() as { n: number };
        if (n >= MAX_ACTIVE) throw new AskRuleError(`at most ${MAX_ACTIVE} rules can be on`, 409, "rule_limit");
      }
      if (same) {
        db.query("UPDATE hubbot_ask_rules SET enabled = 1, accepted_by = ?, confirm_message_id = ?, updated_at = ? WHERE id = ?")
          .run(confirmation.by, confirmation.messageId, now, same.id);
        return view(find(same.id));
      }
      const { lastInsertRowid } = db.query(`
        INSERT INTO hubbot_ask_rules (tool, words, bot_ids_json, accepted_by, confirm_message_id, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
      `).run(tool, words, botIdsJson, confirmation.by, confirmation.messageId, now, now);
      return view(find(Number(lastInsertRowid)));
    })();
  }

  function setEnabled(id: number, enabled: boolean): AskRule {
    find(id);
    db.query("UPDATE hubbot_ask_rules SET enabled = ?, updated_at = ? WHERE id = ?")
      .run(enabled ? 1 : 0, new Date().toISOString(), id);
    return view(find(id));
  }

  function remove(id: number): void {
    find(id);
    db.query("DELETE FROM hubbot_ask_rules WHERE id = ?").run(id);
  }

  function used(id: number): void {
    db.query("UPDATE hubbot_ask_rules SET used_count = used_count + 1, last_used_at = ? WHERE id = ?")
      .run(new Date().toISOString(), id);
  }

  return { list, create, setEnabled, remove, used };
}
