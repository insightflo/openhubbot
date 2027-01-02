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

/** The kinds of act a rule may cover, with their name on the card: the same as
 *  `COVERABLE` and `kind_label` in Rust. */
export const ASK_RULE_KINDS: Readonly<Record<string, string>> = {
  ask_bot_status: "봇에게 상태 묻기",
  send_message_to_bot: "봇에게 메시지 보내기",
  broadcast_message: "여러 봇에게 함께 알리기",
  create_and_assign_task: "업무 만들어 맡기기",
  update_task: "업무 내용·상태 바꾸기",
  reassign_task: "업무 담당 바꾸기",
  hide_task_room: "업무방 숨기기",
  hide_done_task_rooms: "끝난 업무방 숨기기",
  reconnect_bot: "봇 다시 연결하기",
  create_room: "대화방 만들기",
  update_room: "대화방 이름·참여자 바꾸기",
  approve_request: "승인 카드 승인하기",
};

/** The kind that answers HubBot's own approval cards (broker/approval_rules.ts). Its rules name HubBot and no other bot. */
export const APPROVAL_CARDS = "approve_request";
/** What the card calls HubBot itself. */
const HUBBOT_NAMES = ["허브봇", "HubBot"];

/** More than this and nobody knows any more what HubBot does unasked. */
const MAX_ACTIVE = 30;
const WORDS_MIN = 4;
const WORDS_MAX = 160;
const BOTS_MAX = 5;
/** What the card says when a rule names no bot. */
const ANY_BOT = "정하지 않음";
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
  kind: string;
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
  /** `names`: every name HubBot may have put on the card for this peer. */
  peer: (id: string) => { id: string; name: string; names: string[]; isOwnBot: boolean } | null;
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

  const isHubBot = (id: string) => id.trim().toLowerCase() === deps.hubBotId;
  const nameOf = (id: string) => isHubBot(id) ? HUBBOT_NAMES[0] : deps.peer(id)?.name ?? id;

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
      kind: ASK_RULE_KINDS[row.tool] ?? row.tool,
      words: row.words,
      bots: ids.map((id) => ({ id, name: nameOf(id) })),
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
   * This very rule (words, kind and bots, line by line as `tools.rs` writes
   * them) must stand on a card that HubBot put in the room where the owner
   * answered, before that answer. Without it any answer of the owner could be
   * cited for a rule they never saw.
   */
  function wasShown(rule: { tool: string; words: string; botIds: string[] }, confirmMessageId: number): boolean {
    const answer = db.query("SELECT room_id, sent_at FROM messages WHERE id = ?").get(confirmMessageId) as
      { room_id: string | null; sent_at: string } | null;
    if (!answer) return false;
    const since = new Date(Date.parse(answer.sent_at) - CARD_LIFETIME_MS).toISOString();
    const cards = db.query(`
      SELECT text FROM messages
      WHERE from_id = ? AND room_id IS ? AND id < ? AND sent_at >= ? AND text LIKE '%실행 전 확인이 필요합니다%'
      ORDER BY id DESC LIMIT 200
    `).all(deps.hubBotId, answer.room_id, confirmMessageId, since) as Array<{ text: string }>;
    const bots = rule.botIds.map((id) => isHubBot(id) ? [...HUBBOT_NAMES, deps.hubBotId] : deps.peer(id)?.names ?? []);
    return cards.some((card) => {
      const lines = card.text.split("\n").map(oneLine);
      return lines.some((line, at) => {
        if (line.replace(/^\d+\. /, "") !== `앞으로 묻지 않기: ${rule.words}`) return false;
        if (lines[at + 1] !== `일의 종류: ${ASK_RULE_KINDS[rule.tool]}`) return false;
        const named = /^대상 봇: (.+)$/.exec(lines[at + 2] ?? "")?.[1];
        if (!bots.length) return named === ANY_BOT;
        const shown = named?.split(", ") ?? [];
        return shown.length === bots.length && bots.every((names) => names.some((name) => shown.includes(oneLine(name))));
      });
    });
  }

  function create(
    body: Record<string, unknown>,
    confirmation: { by: string; messageId: number },
  ): AskRule {
    const invalid = (message: string) => new AskRuleError(message, 400, "invalid_rule");
    const tool = typeof body.tool === "string" ? body.tool.trim() : "";
    if (!Object.hasOwn(ASK_RULE_KINDS, tool)) throw invalid("this kind of act always needs the owner's yes");
    const words = typeof body.words === "string" ? oneLine(body.words) : "";
    const length = Array.from(words).length;
    if (length < WORDS_MIN || length > WORDS_MAX) throw invalid(`words must be ${WORDS_MIN}..${WORDS_MAX} characters`);
    if (/[\p{Cc}\p{Cf}[\]`<>]/u.test(words)) throw invalid("words contain characters that a rule cannot hold");
    if (detectSecretOrPii(words, deps.runtimeSecrets(), deps.redact)) throw invalid("words contain a secret or personal data");
    const rawBots = Array.isArray(body.bot_ids) ? body.bot_ids : [];
    if (rawBots.length > BOTS_MAX) throw invalid(`at most ${BOTS_MAX} bots`);
    const botIds = [...new Set(rawBots.map((raw) => {
      if (tool === APPROVAL_CARDS) {
        if (typeof raw === "string" && isHubBot(raw)) return deps.hubBotId;
        throw invalid("a rule about approval cards is only for HubBot's own");
      }
      const peer = typeof raw === "string" ? deps.peer(raw.trim()) : null;
      if (!peer?.isOwnBot) throw invalid(`not a bot of this hub: ${String(raw)}`);
      return peer.id;
    }))].sort();
    if (tool === APPROVAL_CARDS && !botIds.length) throw invalid("a rule about approval cards names HubBot");
    if (!wasShown({ tool, words, botIds }, confirmation.messageId)) {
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
      // The same rule again only switches the old row back on, and that takes a
      // new answer: the old one was given before the rule was switched off.
      const same = db.query("SELECT * FROM hubbot_ask_rules WHERE tool = ? AND words = ? AND bot_ids_json = ?")
        .get(tool, words, botIdsJson) as (Row & { confirm_message_id: number }) | null;
      if (same && !same.enabled && confirmation.messageId <= same.confirm_message_id) {
        throw new AskRuleError("this answer was used already", 403, "human_only");
      }
      if (!same?.enabled) roomForOneMore();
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

  function roomForOneMore(): void {
    const { n } = db.query("SELECT COUNT(*) AS n FROM hubbot_ask_rules WHERE enabled = 1").get() as { n: number };
    if (n >= MAX_ACTIVE) throw new AskRuleError(`at most ${MAX_ACTIVE} rules can be on`, 409, "rule_limit");
  }

  function setEnabled(id: number, enabled: boolean): AskRule {
    if (!find(id).enabled && enabled) roomForOneMore();
    db.query("UPDATE hubbot_ask_rules SET enabled = ?, updated_at = ? WHERE id = ?")
      .run(enabled ? 1 : 0, new Date().toISOString(), id);
    return view(find(id));
  }

  function remove(id: number): void {
    find(id);
    db.query("DELETE FROM hubbot_ask_rules WHERE id = ?").run(id);
  }

  function used(id: number): void {
    find(id);
    db.query("UPDATE hubbot_ask_rules SET used_count = used_count + 1, last_used_at = ? WHERE id = ?")
      .run(new Date().toISOString(), id);
  }

  return { list, create, setEnabled, remove, used };
}
