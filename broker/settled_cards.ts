/**
 * Cards that were answered lose their buttons.
 *
 * Every client draws a card's buttons from the `[선택지]` block of its message.
 * The stored text stays as it was, because HubBot reads it. What clients get
 * for a card that has an answer, was replaced or ran out is the same text with
 * one line in place of the block: what was chosen, when, and what came of it.
 * So the buttons are gone in every client, also after a reload and in old
 * history, without the client knowing about cards.
 *
 *   - Approval requests: read from `human_approvals`.
 *   - HubBot's confirmation cards: HubBot (Rust) tells what became of each
 *     (`/api/hubbot/internal/confirm-cards`); `hubbot_card_states` keeps it.
 *
 * Runtime dependencies are injected, so this module never imports the broker.
 * Licensed under AGPL-3.0 (see LICENSE).
 */

import type { Database } from "bun:sqlite";
import { ruleOf } from "./approval_rules";
import { answerOf } from "./approval_merge";
import { ensureOutsideWordsSchema } from "./outside_words";

/** As `CARD_LIFETIME_MS` in `pending_cards.rs`: a card can be pressed this long. */
const CARD_LIFETIME_MS = 24 * 60 * 60_000;
/** No run takes longer; past this nobody knows how it ended. */
const RUN_MAX_MS = 30 * 60_000;
/** The line that opens a block of buttons, as every client reads it. */
const CHOICES_LINE = /^\s*(?:\*\*|__)?\s*\[\s*(?:선택지|choices?|options?)\s*\]\s*(?:\*\*|__)?\s*[:：]?\s*$/i;
/** Hints an approval request puts right above its choices. */
const CHOICES_HINT = /^\s*(?:\[복수 선택\]|\(직접 입력 가능\))?\s*$/;
/** The marks of `is_card` in `pending_cards.rs`. */
const CARD_MARK = "실행 전 확인이 필요합니다";
const RETRY_MARK = "실패한 일은 아래에서 다시 시도할 수 있습니다.";
const APPROVAL_TITLE = /^\[승인요청 #(\d+)\]/;

interface StateRow {
  card_id: string;
  message_id: number | null;
  state: string;
  outcome: string | null;
  answered_at_ms: number | null;
}

/** What finds the message of a card. */
interface Unplaced {
  room_id: string;
  text: string;
  created_at_ms: number;
}

interface ApprovalRow {
  id: number;
  status: string;
  selected_option: string | null;
  decision_note: string | null;
  decided_at: string | null;
  replaced_by: number | null;
  /** The owner's setting that answered it instead of a press. */
  by_setting: string | null;
}

export interface CardMessage {
  id: number;
  from_id: string;
  text: string;
  sent_at: string;
  /** Of a message that holds what was read elsewhere: the card it shows, or null. Its words find none. */
  card?: string | null;
}

export interface SettledCardsDeps {
  db: Database;
  hubBotId: string;
  timeZone: () => string;
  isHuman: (id: string) => boolean;
  now?: () => number;
}

export function ensureSettledCardsSchema(db: Database): void {
  ensureOutsideWordsSchema(db);
  db.run(`
    CREATE TABLE IF NOT EXISTS hubbot_card_states (
      card_id TEXT PRIMARY KEY,
      message_id INTEGER,
      state TEXT NOT NULL,
      outcome TEXT,
      answered_at_ms INTEGER,
      unplaced_json TEXT
    )
  `);
  db.run("CREATE UNIQUE INDEX IF NOT EXISTS idx_hubbot_card_states_message ON hubbot_card_states(message_id) WHERE message_id IS NOT NULL");
  db.run("CREATE INDEX IF NOT EXISTS idx_hubbot_card_states_unplaced ON hubbot_card_states(card_id) WHERE unplaced_json IS NOT NULL");
  db.run("CREATE INDEX IF NOT EXISTS idx_messages_reply_to ON messages(reply_to_id) WHERE reply_to_id IS NOT NULL");
}

export type SettledCards = ReturnType<typeof createSettledCards>;

export function createSettledCards(deps: SettledCardsDeps) {
  const { db } = deps;
  const now = deps.now ?? Date.now;

  /** Keep what HubBot says about its cards. Returns the messages that look different now. */
  function tell(cards: unknown): number[] {
    const changed: number[] = [];
    // A card that never reached a room has no message to wait for.
    db.run("UPDATE hubbot_card_states SET unplaced_json = NULL WHERE unplaced_json IS NOT NULL AND json_extract(unplaced_json, '$.created_at_ms') < ?",
      [now() - 2 * CARD_LIFETIME_MS]);
    for (const raw of Array.isArray(cards) ? cards.slice(0, 200) : []) {
      const card = raw as Record<string, unknown> | null;
      const id = typeof card?.id === "string" ? card.id : "";
      const state = typeof card?.state === "string" ? card.state : "";
      if (!card || !id || !["open", "done", "cancelled", "replaced"].includes(state)) continue;
      const outcome = typeof card.outcome === "string" ? card.outcome : null;
      const answeredAt = Number.isFinite(card.answered_at_ms) && card.answered_at_ms !== null ? Number(card.answered_at_ms) : null;
      const known = db.query("SELECT * FROM hubbot_card_states WHERE card_id = ?").get(id) as StateRow | null;
      const place = placeOf(card);
      const outside = db.query("SELECT message_id FROM hubbot_outside_words WHERE card = ?").get(id) as { message_id: number } | null;
      const messageId = known?.message_id ?? outside?.message_id ?? (place ? findMessage(place) : null);
      // A message that is not there yet is found when it is shown (`cardLine`).
      const unplaced = messageId === null && place ? JSON.stringify(place) : null;
      db.run(
        `INSERT INTO hubbot_card_states (card_id, message_id, state, outcome, answered_at_ms, unplaced_json) VALUES (?, ?, ?, ?, ?, ?)
         ON CONFLICT(card_id) DO UPDATE SET message_id = excluded.message_id, state = excluded.state,
           outcome = excluded.outcome, answered_at_ms = excluded.answered_at_ms,
           unplaced_json = CASE WHEN excluded.message_id IS NULL THEN COALESCE(excluded.unplaced_json, unplaced_json) END`,
        [id, messageId, state, outcome, answeredAt, unplaced],
      );
      if (messageId !== null) changed.push(messageId);
    }
    return changed;
  }

  /** The first message after the card was made that shows its text and belongs to no other card. */
  function findMessage(card: Unplaced): number | null {
    const madeAt = card.created_at_ms;
    const rows = db.query(
      `SELECT m.id, m.text FROM messages m
        WHERE m.from_id = ? AND m.room_id = ? AND m.sent_at BETWEEN ? AND ?
          AND (instr(m.text, ?) > 0 OR instr(m.text, ?) > 0)
          AND NOT EXISTS (SELECT 1 FROM hubbot_card_states s WHERE s.message_id = m.id)
        ORDER BY m.id ASC LIMIT 500`,
    ).all(
      deps.hubBotId, card.room_id, new Date(madeAt - 1_000).toISOString(), new Date(madeAt + CARD_LIFETIME_MS).toISOString(),
      CARD_MARK, RETRY_MARK,
    ) as Array<{ id: number; text: string }>;
    return rows.find((row) => shows(body(row.text), card.text))?.id ?? null;
  }

  /** HubBot says that this message shows its card. Nothing has to be found by its words. */
  function place(cardId: string, messageId: number): void {
    db.run("UPDATE hubbot_card_states SET message_id = ?, unplaced_json = NULL WHERE card_id = ?", [messageId, cardId]);
  }

  /** The state of the card this message shows, also when the card was answered before its message was stored. */
  function stateOf(message: CardMessage): StateRow | null {
    const placed = db.query("SELECT * FROM hubbot_card_states WHERE message_id = ?").get(message.id) as StateRow | null;
    if (placed || message.card !== undefined) return placed;
    const rows = db.query("SELECT * FROM hubbot_card_states WHERE unplaced_json IS NOT NULL ORDER BY json_extract(unplaced_json, '$.created_at_ms'), rowid").all() as
      Array<StateRow & { unplaced_json: string }>;
    const [shown, sentAt] = [body(message.text), Date.parse(message.sent_at)];
    const row = rows.find((candidate) => {
      const place = JSON.parse(candidate.unplaced_json) as Unplaced;
      const wait = sentAt - place.created_at_ms;
      return wait >= -1_000 && wait <= CARD_LIFETIME_MS && shows(shown, place.text) && findMessage(place) === message.id;
    });
    if (!row) return null;
    db.run("UPDATE hubbot_card_states SET message_id = ?, unplaced_json = NULL WHERE card_id = ?", [message.id, row.card_id]);
    return row;
  }

  /** The text clients get, or null when the message stays as it is. */
  function view(message: CardMessage): string | null {
    const { text } = message;
    const asked = APPROVAL_TITLE.exec(text);
    if (!asked && choicesAt(text) < 0) return null;
    const approval = approvalOf(message, asked ? Number(asked[1]) : null);
    const line = approval ? approvalLine(approval) : cardLine(message);
    return line === null ? null : `${withoutChoices(text)}\n\n${line}`;
  }

  function approvalOf(message: CardMessage, askedId: number | null): ApprovalRow | null {
    const row = (db.query("SELECT * FROM human_approvals WHERE relay_message_id = ? ORDER BY id DESC LIMIT 1").get(message.id)
      ?? (askedId === null ? null : db.query("SELECT * FROM human_approvals WHERE id = ? AND relay_message_id IS NULL").get(askedId))) as ApprovalRow | null;
    return row;
  }

  function approvalLine(approval: ApprovalRow): string | null {
    if (approval.status === "pending") return null;
    if (approval.replaced_by) {
      const kept = db.query("SELECT * FROM human_approvals WHERE id = ?").get(approval.replaced_by) as ApprovalRow | null;
      const answered = kept && ["approved", "rejected", "revised"].includes(kept.status);
      return `🔁 같은 요청이라 #${approval.replaced_by}(으)로 합쳤어요.${answered ? ` 거기서 답하셨어요: ${answerOf(kept)}` : ""}`;
    }
    const at = approval.decided_at ? `${when(Date.parse(approval.decided_at))}에 ` : "";
    const words = (approval.decision_note ?? approval.selected_option ?? "").trim();
    const tail = words ? `: ${words}` : "";
    const rule = ruleOf(approval.by_setting);
    if (rule && approval.status === "approved") return `✅ ${at}묻지 않고 승인했어요. 수락하신 '앞으로 묻지 않기' 규칙 ${rule}번이에요.`;
    if (approval.by_setting && approval.status === "approved") return `✅ ${at}묻지 않고 승인했어요. 켜 두신 '확인이 끝난 배포는 묻지 않기' 설정이에요.`;
    if (approval.by_setting && approval.status === "cancelled") return `↩️ ${at}봇에게 돌려보냈어요. 시험, 검토, 백업 가운데 빠진 것을 채워 다시 올려요.`;
    if (approval.status === "approved") return `✅ ${at}승인하셨어요${tail || "."}`;
    if (approval.status === "rejected") return `❌ ${at}거절하셨어요${tail || "."}`;
    if (approval.status === "revised") return `💬 ${at}수정을 요청하셨어요${tail || "."}`;
    return `🚫 ${at}취소된 요청이에요.`;
  }

  function cardLine(message: CardMessage): string | null {
    if (message.from_id !== deps.hubBotId || message.card === null || !isCard(message.text)) return null;
    const row = stateOf(message);
    if (row && row.state !== "open") return stateLine(row);
    const sentAt = Date.parse(message.sent_at);
    if (!Number.isFinite(sentAt) || now() - sentAt < CARD_LIFETIME_MS) return null;
    // From before HubBot kept its cards: the person's press tells what they chose.
    const press = (db.query("SELECT from_id, text, sent_at FROM messages WHERE reply_to_id = ? ORDER BY id ASC LIMIT 50").all(message.id) as
      Array<{ from_id: string; text: string; sent_at: string }>)
      .find((reply) => (reply.from_id === "dashboard" || deps.isHuman(reply.from_id)) && /^(?:✅\s*확인|❌\s*취소|🔁\s*다시 시도)/u.test(reply.text.trim()));
    if (!press || Date.parse(press.sent_at) - sentAt >= CARD_LIFETIME_MS) return "⌛ 하루가 지나 닫혔어요. 실행하지 않았어요.";
    const at = when(Date.parse(press.sent_at));
    return press.text.trim().startsWith("❌") ? `🚫 ${at}에 취소하셨어요.` : `✅ ${at}에 확인하셨어요.`;
  }

  function stateLine(row: StateRow): string {
    const at = row.answered_at_ms === null ? "" : `${when(row.answered_at_ms)}에 `;
    if (row.state === "cancelled") return `🚫 ${at}취소하셨어요. 실행하지 않았어요.`;
    if (row.state === "replaced") return "🔁 같은 일의 새 카드로 바뀌었어요. 이 카드는 실행하지 않았어요.";
    const cutShort = row.outcome === "running" && now() - (row.answered_at_ms ?? 0) > RUN_MAX_MS;
    switch (cutShort ? "unknown" : row.outcome) {
      case "running": return `⏳ ${at}확인하셨어요. 지금 실행하고 있어요.`;
      case "ok": return `✅ ${at}확인하셔서 실행했어요.`;
      case "started": return `✅ ${at}확인하셔서 시작했어요. 끝나면 결과를 알려 드려요.`;
      case "partial": return `⚠️ ${at}확인하셨지만 일부가 실패했어요. 결과 글에서 다시 시도하실 수 있어요.`;
      case "failed": return `❌ ${at}확인하셨지만 실행하지 못했어요. 결과 글에서 다시 시도하실 수 있어요.`;
      case "unknown": return `⚠️ ${at}확인하셨지만 도중에 멈춰 결과를 모릅니다. 허브봇에게 물어봐 주세요.`;
      default: return `✅ ${at}확인하셨어요.`;
    }
  }

  /** "12월 29일 12:31" in the owner's time zone. */
  function when(ms: number): string {
    const parts = new Intl.DateTimeFormat("en-US", {
      timeZone: deps.timeZone(), month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    }).formatToParts(new Date(ms));
    const part = (type: string) => parts.find((item) => item.type === type)?.value ?? "";
    return `${part("month")}월 ${part("day")}일 ${part("hour")}:${part("minute")}`;
  }

  return { tell, place, view };
}

function placeOf(card: Record<string, unknown>): Unplaced | null {
  const text = typeof card.text === "string" ? body(card.text) : "";
  const madeAt = Number(card.created_at_ms);
  return text && typeof card.room_id === "string" && Number.isFinite(madeAt) ? { room_id: card.room_id, text, created_at_ms: madeAt } : null;
}

function isCard(text: string): boolean {
  return (text.trimStart().startsWith("🔎") && text.includes(CARD_MARK)) || text.includes(RETRY_MARK);
}

function choicesAt(text: string): number {
  return text.split("\n").findLastIndex((line) => CHOICES_LINE.test(line));
}

/** The text without its buttons and without the offer they made. */
function withoutChoices(text: string): string {
  const lines = text.split("\n");
  let end = choicesAt(text);
  if (end < 0) return text.trimEnd();
  while (end > 0 && CHOICES_HINT.test(lines[end - 1])) end -= 1;
  const kept = lines.slice(0, end).join("\n").trimEnd();
  return kept.endsWith(RETRY_MARK) ? kept.slice(0, -RETRY_MARK.length).trimEnd() : kept;
}

/** As `card_body` in `pending_cards.rs`. */
function body(text: string): string {
  return text.split("[선택지]")[0].split(/\s+/).filter(Boolean).join(" ");
}

/** As `shows` in `pending_cards.rs`: a detached turn posts a long card cut. */
function shows(line: string, preview: string): boolean {
  if (line === preview) return true;
  const cut = line.replace(/…+$/, "").trimEnd();
  return [...cut].length >= 400 && preview.startsWith(cut);
}
