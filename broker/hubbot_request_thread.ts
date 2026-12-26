/**
 * What the human asked for in a room, for HubBot's conversational context.
 *
 * Bot replies, follow-up checks and confirmation cards pile up after a request.
 * The history window then no longer holds the request itself, so HubBot answers
 * the last thing it sees instead of the question. This module reads the request
 * back from `messages`: the asks themselves, HubBot's first answer, the
 * confirmation cards nobody pressed, and which bots were asked for it.
 *
 * Read-only. Licensed under AGPL-3.0 (see LICENSE).
 */

import type { Database } from "bun:sqlite";

/** Asks older than this are another conversation. */
export const REQUEST_THREAD_LOOKBACK_MS = 12 * 60 * 60_000;
/** Same lifetime as a staged batch in the Rust engine (`MAX_PENDING_BATCH_AGE_MS`). */
export const CONFIRMATION_TTL_MS = 10 * 60_000;
/** A turn answers within minutes; later lines are news about it. */
const FIRST_ANSWER_WINDOW_MS = 10 * 60_000;
const ROW_LIMIT = 200;
const MAX_SUBSTANTIVE_ASKS = 3;
const MAX_FOLLOW_UPS = 8;
const MAX_UNCONFIRMED = 4;
const MAX_ASKED_BOTS = 8;
const MAX_OUTREACH = 100;
const ASK_MAX_CHARS = 200;
const ANSWER_MAX_CHARS = 500;
const CARD_ACTION_MAX_CHARS = 110;
const CARD_MAX_CHARS = 460;

export interface RequestThreadAsk {
  id: number;
  at: string;
  text: string;
  /** The newest real ask: what a bare "so?" refers to. */
  current: boolean;
}

export interface RequestThreadCard {
  id: number;
  at: string;
  text: string;
  expired: boolean;
}

export interface RequestThreadBot {
  bot_id: string;
  name: string;
  asked_at: string;
  replied_at: string | null;
}

export interface RequestThread {
  room_id: string;
  asks: RequestThreadAsk[];
  first_answer: { at: string; text: string } | null;
  last_answer: { at: string; text: string } | null;
  unconfirmed: RequestThreadCard[];
  asked_bots: RequestThreadBot[];
}

export interface RequestThreadInput {
  roomId: string;
  /** Only asks before this message count (the current turn's own row, or the outreach a bot replied to). */
  beforeMessageId?: number | null;
  nowMs?: number;
}

export interface RequestThreadDeps {
  db: Database;
  hubBotId: string;
  isHuman: (peerId: string) => boolean;
  peerLabel: (peerId: string) => string;
  /** Progress fillers and relayed cards that are not HubBot's own answer. */
  isNoise: (fromId: string, text: string) => boolean;
}

type Row = { id: number; from_id: string; to_id: string | null; text: string; sent_at: string };

function compact(text: string): string {
  return text.toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
}

const CONFIRM_TEXTS = new Set([
  "확인바로실행", "확인", "실행", "진행", "진행해", "진행해줘", "확인해", "확인해줘", "yes", "ok", "okay", "ㅇㅇ", "네", "좋아", "go",
]);
const CANCEL_TEXTS = new Set(["취소", "cancel", "아니오", "아니", "no", "그만", "중단"]);
const ACK_TEXTS = new Set([
  "응", "어", "예", "넵", "넹", "그래", "그래요", "알겠어", "알겠습니다", "고마워", "감사합니다", "승인", "거절", "해줘", "그렇게해", "그렇게해줘",
  "yeah", "yep", "sure", "thanks", "approve", "reject",
]);
const FOLLOW_UP_RE = /^(?:응|어|네|음)?(?:그래서|결론|왜|뭔데|뭐야|무슨뜻|그게뭐|어떻게됐|어찌됐|됐어|끝났어|다됐|so|why|andthen|whatsthe(?:result|conclusion))/;
const FOLLOW_UP_MAX_CHARS = 14;

/** Presses the card a turn staged: the same words the Rust engine accepts. */
function answersCard(text: string): boolean {
  const value = compact(text);
  return CONFIRM_TEXTS.has(value) || CANCEL_TEXTS.has(value);
}

/** An ack, a card answer or a bare "so?" continues a request instead of starting one. */
export function continuesRequest(text: string): boolean {
  const trimmed = text.trim();
  if (/^(?:✅|❌|✏️)/.test(trimmed)) return true;
  const value = compact(trimmed);
  if (!value) return true;
  if (answersCard(trimmed) || ACK_TEXTS.has(value)) return true;
  return value.length <= FOLLOW_UP_MAX_CHARS && FOLLOW_UP_RE.test(value);
}

function isConfirmationCard(text: string): boolean {
  return text.includes("실행 전 확인이 필요합니다") && text.trimStart().startsWith("🔎");
}

function clip(text: string, max: number): string {
  const line = text.replace(/\s+/g, " ").trim();
  return line.length > max ? `${line.slice(0, max - 1)}…` : line;
}

function askText(text: string): string {
  return clip(text.split("\n[응답 JSON]")[0], ASK_MAX_CHARS);
}

/** The actions a card would run: its numbered lines, or its first line, without details and buttons. */
function cardActions(text: string): string[] {
  const lines = text.split("[선택지]")[0].split("\n").slice(1).map((line) => line.trim())
    .filter((line) => line && !line.startsWith("⚠️"));
  const numbered = lines.filter((line) => /^\d+\. /.test(line));
  return (numbered.length ? numbered : lines.slice(0, 1)).map((line) => clip(line, CARD_ACTION_MAX_CHARS));
}

export function readRequestThread(deps: RequestThreadDeps, input: RequestThreadInput): RequestThread | null {
  const { db, hubBotId } = deps;
  const nowMs = input.nowMs ?? Date.now();
  const cutoff = new Date(nowMs - REQUEST_THREAD_LOOKBACK_MS).toISOString();
  const before = Number(input.beforeMessageId ?? 0) > 0 ? Number(input.beforeMessageId) : Number.MAX_SAFE_INTEGER;
  const select = "SELECT id, from_id, to_id, COALESCE(text, '') AS text, sent_at FROM messages WHERE room_id = ?";
  const human = new Map<string, boolean>();
  const fromHuman = (row: Row): boolean => {
    let known = human.get(row.from_id);
    if (known === undefined) {
      known = row.from_id !== hubBotId && deps.isHuman(row.from_id);
      human.set(row.from_id, known);
    }
    return known;
  };

  const asks = (db.query(`${select} AND sent_at >= ? AND id < ? ORDER BY id DESC LIMIT ${ROW_LIMIT}`)
    .all(input.roomId, cutoff, before) as Row[]).reverse().filter((row) => row.text.trim() && fromHuman(row));
  const substantive = asks.filter((row) => !continuesRequest(row.text)).slice(-MAX_SUBSTANTIVE_ASKS);
  const current = substantive.at(-1);
  if (!current) return null;
  const followUps = asks.filter((row) => row.id > current.id).slice(-MAX_FOLLOW_UPS);

  // The first answer stands right after the ask, the open cards near the end.
  const since = `${select} AND id > ? ORDER BY id`;
  const byId = new Map<number, Row>();
  for (const row of db.query(`${since} ASC LIMIT ${ROW_LIMIT}`).all(input.roomId, current.id) as Row[]) byId.set(row.id, row);
  for (const row of db.query(`${since} DESC LIMIT ${ROW_LIMIT}`).all(input.roomId, current.id) as Row[]) byId.set(row.id, row);
  const rows = [...byId.values()].sort((a, b) => a.id - b.id);
  const own = rows.filter((row) => row.from_id === hubBotId && row.text.trim());
  const answers = own.filter((row) =>
    !isConfirmationCard(row.text) && !/^\[승인요청 #\d+\]/.test(row.text.trim()) && !deps.isNoise(row.from_id, row.text));
  // One-line progress notes come before the answer and bot news after it: the answer is the longest of them.
  const nextAskId = rows.find(fromHuman)?.id ?? Number.MAX_SAFE_INTEGER;
  const answerBy = Date.parse(current.sent_at) + FIRST_ANSWER_WINDOW_MS;
  const beforeNextAsk = answers.filter((row) => row.id < nextAskId);
  const firstAnswer = beforeNextAsk
    .filter((row) => Date.parse(row.sent_at) <= answerBy)
    .reduce<Row | null>((best, row) => (best && best.text.length >= row.text.length ? best : row), null)
    ?? beforeNextAsk[0] ?? null;
  const lastAnswer = answers.at(-1) ?? null;
  const answer = (row: Row | null) => row ? { at: row.sent_at, text: clip(row.text, ANSWER_MAX_CHARS) } : null;

  const cards = own.filter((row) => isConfirmationCard(row.text));
  const unconfirmed = new Map<string, RequestThreadCard>();
  cards.forEach((card, index) => {
    const end = Date.parse(card.sent_at) + CONFIRMATION_TTL_MS;
    // The engine stages one batch per person: only that person can press the
    // card, and their next card replaces it.
    const replacedBy = cards.slice(index + 1).find((next) => next.to_id === card.to_id)?.id ?? Number.MAX_SAFE_INTEGER;
    const pressed = rows.some((row) => row.id > card.id && row.id < replacedBy && row.from_id === card.to_id
      && Date.parse(row.sent_at) <= end && fromHuman(row) && answersCard(row.text));
    const actions = cardActions(card.text);
    const text = clip(actions.join(" "), CARD_MAX_CHARS);
    if (!text) return;
    const key = compact(actions.map((action) => action.replace(/^\d+\. /, "")).join("|"));
    // Staged again with other wording: only the newest attempt counts.
    unconfirmed.delete(key);
    if (!pressed) unconfirmed.set(key, { id: card.id, at: card.sent_at, text, expired: end <= nowMs });
  });

  const outreach = (db.query(
    `SELECT id, to_id, sent_at FROM messages
     WHERE from_id = ? AND source_room_id = ? AND id > ? AND COALESCE(from_kind, '') != 'system'
     ORDER BY id DESC LIMIT ${MAX_OUTREACH}`,
  ).all(hubBotId, input.roomId, current.id) as Array<{ id: number; to_id: string | null; sent_at: string }>)
    .reverse().filter((row) => row.to_id && row.to_id !== hubBotId && !deps.isHuman(row.to_id));
  // Only the reply link says what a bot answered: `replied_at` is also stamped
  // when the bot sends a signal of its own or answers another question.
  const replies = outreach.length === 0 ? [] : db.query(
    `SELECT from_id, MAX(id) AS id, MAX(sent_at) AS sent_at FROM messages
     WHERE to_id = ? AND reply_to_id IN (${outreach.map(() => "?").join(", ")}) GROUP BY from_id`,
  ).all(hubBotId, ...outreach.map((row) => row.id)) as Array<{ from_id: string; id: number; sent_at: string }>;
  const asked = new Map<string, RequestThreadBot>();
  for (const row of outreach) {
    const botId = String(row.to_id);
    const reply = replies.find((item) => item.from_id === botId);
    asked.set(botId, {
      bot_id: botId,
      name: deps.peerLabel(botId) || botId,
      asked_at: row.sent_at,
      // An answer older than the latest question answered an earlier one.
      replied_at: reply && reply.id > row.id ? reply.sent_at : null,
    });
  }

  return {
    room_id: input.roomId,
    asks: [...substantive, ...followUps].map((row) => ({
      id: row.id,
      at: row.sent_at,
      text: askText(row.text),
      current: row.id === current.id,
    })),
    first_answer: answer(firstAnswer),
    last_answer: lastAnswer && lastAnswer.id !== firstAnswer?.id ? answer(lastAnswer) : null,
    unconfirmed: [...unconfirmed.values()].slice(-MAX_UNCONFIRMED),
    asked_bots: [...asked.values()].slice(-MAX_ASKED_BOTS),
  };
}
