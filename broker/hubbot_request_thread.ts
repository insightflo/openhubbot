/**
 * What the human asked for in a room, for HubBot's conversational context.
 *
 * Bot replies and follow-up checks pile up after a request.
 * The history window then no longer holds the request itself, so HubBot answers
 * the last thing it sees instead of the question. This module reads the request
 * back from `messages`: the asks themselves, HubBot's first answer, and which
 * bots were asked for it. The engine adds the confirmation cards still open.
 *
 * Read-only. Licensed under AGPL-3.0 (see LICENSE).
 */

import type { Database } from "bun:sqlite";

/** Asks older than this are another conversation. */
export const REQUEST_THREAD_LOOKBACK_MS = 12 * 60 * 60_000;
/** A turn answers within minutes; later lines are news about it. */
const FIRST_ANSWER_WINDOW_MS = 10 * 60_000;
const ROW_LIMIT = 200;
const MAX_SUBSTANTIVE_ASKS = 3;
const MAX_FOLLOW_UPS = 8;
const MAX_ASKED_BOTS = 8;
const MAX_OUTREACH = 100;
const ASK_MAX_CHARS = 200;
const ANSWER_MAX_CHARS = 500;
const REPLY_MAX_CHARS = 700;

export interface RequestThreadAsk {
  id: number;
  at: string;
  text: string;
  /** The newest real ask: what a bare "so?" refers to. */
  current: boolean;
}

export interface RequestThreadBot {
  bot_id: string;
  name: string;
  asked_at: string;
  replied_at: string | null;
  /** What it answered, so nobody has to go and look. Blank until it does. */
  reply: string;
  /** Its newest message since, when that quotes no question. It may be the answer. */
  unquoted: string;
  /** It said something since, and as far as the hub knows the person has not heard it. */
  untold: boolean;
}

export interface RequestThread {
  room_id: string;
  asks: RequestThreadAsk[];
  first_answer: { at: string; text: string } | null;
  last_answer: { at: string; text: string } | null;
  asked_bots: RequestThreadBot[];
  /** The message this thread is read for only asks "??" or "so?": it names no subject of its own. */
  bare_follow_up: boolean;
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
  /** Whether the person has this bot's words up to `replyId` on the question. */
  isTold?: (questionId: number, replyId: number) => boolean;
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

/** A whole message that only asks on: "??", "왜 답이 없어", "아직이야?". */
const BARE_FOLLOW_UP_RE = new RegExp(
  "^(?:응|어|네|음|야|근데|그럼)?(?:"
  + "그래서(?:요|결론[은이]?)?|결론[은이]?(?:뭐야|뭔데)?|왜(?:요|그래|그러는데)?|뭔데|뭐야|무슨뜻이?야?|그게뭐야?"
  + "|(?:어떻게|어찌)됐(?:어|나|는데|지|어요|나요)?|(?:다)?(?:됐|끝났)(?:어|나|어요|나요)|언제(?:돼|되|끝나|와|오나|까지)?"
  + "|아직도?(?:야|이야|이에요|멀었어|안[가-힣]{1,3})?"
  + "|왜?(?:아직)?(?:도)?(?:답변?|답장|대답|회신|소식|보고|말|반응)(?:은|이|도)?(?:아직|왜|언제)?(?:도)?(?:(?:왔|안|없|와)[가-힣]{0,3})?"
  + "|so|why|andthen|well|whatsthe(?:result|conclusion)|any(?:news|update|updates|answer)"
  + ")(?:요)?$",
);

/** A lone noun ("보고", "결론") may as well be an order, so it needs its question mark. */
const ASKS_WITHOUT_MARK_RE = /왜|없|안|왔|됐|끝났|그래서|뭐|뭔|뜻|아직|^(?:so|why)/;

function isBareFollowUp(text: string): boolean {
  const value = compact(text);
  const marked = /[?？]/.test(text);
  if (!value) return marked;
  if (!marked && !ASKS_WITHOUT_MARK_RE.test(value)) return false;
  return value.length <= FOLLOW_UP_MAX_CHARS && BARE_FOLLOW_UP_RE.test(value);
}

/** Presses the card a turn staged: the same words the Rust engine accepts. */
function answersCard(text: string): boolean {
  const value = compact(text);
  return CONFIRM_TEXTS.has(value) || CANCEL_TEXTS.has(value);
}

/** An ack, a card answer or a bare "so?" continues a request instead of starting one. */
export function continuesRequest(text: string): boolean {
  const trimmed = text.trim();
  if (/^(?:✅|❌|✏️|🔁)/.test(trimmed)) return true;
  const value = compact(trimmed);
  if (!value) return true;
  if (answersCard(trimmed) || ACK_TEXTS.has(value)) return true;
  return isBareFollowUp(trimmed) || (value.length <= FOLLOW_UP_MAX_CHARS && FOLLOW_UP_RE.test(value));
}

function isConfirmationCard(text: string): boolean {
  return text.includes("실행 전 확인이 필요합니다") && text.trimStart().startsWith("🔎");
}

/**
 * Whether words that quote no question may answer one asked from `roomId`.
 * What a bot says for one room must not turn up in another: a shared room only
 * takes words stamped for it, HubBot's own room never takes a shared room's.
 */
export function mayBelongTo(roomId: string, sourceRoomId: string | null): boolean {
  const shared = (room: string) => room.startsWith("grp:") || room.startsWith("task:");
  return shared(roomId) ? sourceRoomId === roomId : !shared(sourceRoomId ?? "");
}

function clip(text: string, max: number): string {
  const line = text.replace(/\s+/g, " ").trim();
  return line.length > max ? `${line.slice(0, max - 1)}…` : line;
}

function askText(text: string): string {
  return clip(text.split("\n[응답 JSON]")[0], ASK_MAX_CHARS);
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

  // The first answer stands right after the ask, the last one near the end.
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

  const asking = input.beforeMessageId
    ? db.query("SELECT id, from_id, to_id, COALESCE(text, '') AS text, sent_at FROM messages WHERE id = ? AND room_id = ?").get(input.beforeMessageId, input.roomId) as Row | null
    : null;
  const outreach = (db.query(
    `SELECT id, to_id, sent_at FROM messages
     WHERE from_id = ? AND source_room_id = ? AND id > ? AND COALESCE(from_kind, '') != 'system'
     ORDER BY id DESC LIMIT ${MAX_OUTREACH}`,
  ).all(hubBotId, input.roomId, current.id) as Array<{ id: number; to_id: string | null; sent_at: string }>)
    .reverse().filter((row) => row.to_id && row.to_id !== hubBotId && !deps.isHuman(row.to_id));
  // Only the reply link says what a bot answered: `replied_at` is also stamped
  // when the bot sends a signal of its own or answers another question.
  const askedIds = outreach.map((row) => row.id);
  const marks = askedIds.map(() => "?").join(", ");
  const replies = outreach.length === 0 ? [] : db.query(
    `SELECT id, from_id, sent_at, reply_to_id, source_room_id, COALESCE(text, '') AS text FROM messages
     WHERE to_id = ? AND id > ? AND from_id IN (SELECT to_id FROM messages WHERE id IN (${marks}))
       AND (reply_to_id IS NULL OR reply_to_inferred = 1 OR reply_to_id IN (${marks})) ORDER BY id DESC LIMIT ${MAX_OUTREACH}`,
  ).all(hubBotId, askedIds[0]!, ...askedIds, ...askedIds) as Array<{ id: number; from_id: string; sent_at: string; reply_to_id: number | null; source_room_id: string | null; text: string }>;
  const asked = new Map<string, RequestThreadBot>();
  for (const row of outreach) {
    const botId = String(row.to_id);
    // An answer older than the latest question answered an earlier one.
    const since = replies.filter((item) => item.from_id === botId && item.id > row.id && item.text.trim());
    const quoted = since.filter((item) => askedIds.includes(item.reply_to_id ?? 0));
    const loose = since.find((item) => !quoted.includes(item) && mayBelongTo(input.roomId, item.source_room_id));
    const newest = Math.max(quoted[0]?.id ?? 0, loose?.id ?? 0);
    asked.set(botId, {
      bot_id: botId,
      name: deps.peerLabel(botId) || botId,
      asked_at: row.sent_at,
      replied_at: quoted[0]?.sent_at ?? null,
      reply: clip([...quoted].reverse().map((item) => item.text).join(" / "), REPLY_MAX_CHARS),
      untold: newest > 0 && !deps.isTold?.(row.id, newest),
      unquoted: loose ? clip(loose.text, REPLY_MAX_CHARS) : "",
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
    asked_bots: [...asked.values()].slice(-MAX_ASKED_BOTS),
    bare_follow_up: Boolean(asking && fromHuman(asking) && isBareFollowUp(asking.text)),
  };
}
