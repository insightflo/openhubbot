/**
 * Answers HubBot owes the person who asked.
 *
 * When a person's request makes HubBot ask a bot, the bot may answer hours
 * later, in one bundle for several questions, or without quoting any of them.
 * Digesting that report keeps the records straight, but nothing made sure the
 * person heard the answer. This module does: it follows every such question
 * (`messages.person_waits`) until the person has the answer in the room they
 * asked in, or knows that none came.
 *
 * HubBot (Rust `/internal/owed-answers`, no tools) reads the questions, the
 * replies and what the person was already told, and words one message. This
 * module decides when to look and what an answer may do:
 *   - a reply is looked at once it has settled, and never while HubBot is
 *     answering in that room. The report's digestion runs beside it and leaves
 *     the answer to this module;
 *   - bots asked only minutes ago get a short wait, so one message covers all;
 *   - no reply for hours is said once;
 *   - when no usable answer comes from the model, the reply itself is posted.
 *
 * Runtime dependencies are injected, so this module never imports the broker.
 * Licensed under AGPL-3.0 (see LICENSE).
 */

import type { Database } from "bun:sqlite";
import { mayBelongTo } from "./hubbot_request_thread";
import { localTime } from "./schedule_followups";

const LOOKBACK_MS = 72 * 60 * 60_000;
const MAX_ATTEMPTS = 3;
/** A long turn may answer too. Past this the look no longer waits for it. */
const BUSY_MAX_MS = 10 * 60_000;
/** Messages that quote nothing may still be the answer, but each costs a look. */
const MAX_LOOSE_LOOKS = 3;
const MAX_BOTS = 12;
const MAX_WORDS = 6;
const CONVERSATION_ROWS = 24;
const QUESTION_MAX = 500;
const WORD_MAX = 3_000;
const LINE_MAX = 600;
const MESSAGE_MAX = 2_000;
const FALLBACK_MAX = 900;

type State = "answered" | "told" | "none" | "waiting";

interface QuestionRow {
  id: number;
  bot_id: string;
  room_id: string;
  text: string;
  sent_at: string;
  seen_id: number;
  silence_told_at: string;
  loose_looks: number;
  outcome: string;
}

interface WordRow {
  id: number;
  from_id: string;
  text: string;
  sent_at: string;
  reply_to_id: number | null;
  room_id: string | null;
}

interface Waiting {
  botId: string;
  questions: QuestionRow[];
  words: WordRow[];
  /** Words no look has covered yet. */
  fresh: WordRow[];
}

export interface OwedAnswersDeps {
  db: Database;
  /** True only while HubBot has a usable LLM. */
  isReady: () => boolean;
  /** The parsed reply, `busy` while a turn in that room still runs, or null when no answer came. */
  askHubBot: (look: Record<string, unknown>) => Promise<{ questions: unknown[]; message: string } | "busy" | null>;
  isHuman: (peerId: string) => boolean;
  /** Progress fillers and relayed cards that are not HubBot's own answer. */
  isNoise: (fromId: string, text: string) => boolean;
  /** False once the room is gone. */
  isRoomOpen: (roomId: string) => boolean;
  isAnswering: (roomId: string) => boolean;
  /** Where the person's request behind this question starts, null when unknown. */
  requestStart: (roomId: string, questionId: number) => number | null;
  peerLabel: (peerId: string) => string;
  redact: (text: string) => string;
  /** The person reads the times HubBot writes, so they go in on that clock. */
  timeZone: () => string;
  post: (roomId: string, text: string, ring: boolean) => void;
  hubBotId: string;
  settings: { tickMs: number; settleMs: number; holdMs: number; silentMs: number; retryMs: number };
}

export function ensureOwedAnswersSchema(db: Database): void {
  const columns = db.query("PRAGMA table_info(messages)").all() as Array<{ name: string }>;
  if (!columns.some((column) => column.name === "person_waits")) {
    db.run("ALTER TABLE messages ADD COLUMN person_waits INTEGER");
  }
  db.run("CREATE INDEX IF NOT EXISTS idx_messages_person_waits ON messages (id) WHERE person_waits = 1");
  db.run(`CREATE TABLE IF NOT EXISTS hubbot_owed_answers (
    question_id INTEGER PRIMARY KEY,
    outcome TEXT NOT NULL DEFAULT '',
    seen_id INTEGER NOT NULL DEFAULT 0,
    loose_looks INTEGER NOT NULL DEFAULT 0,
    silence_told_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT ''
  )`);
}

function clip(text: string, max: number): string {
  const value = text.trim();
  return value.length > max ? `${value.slice(0, max - 1)}…` : value;
}

export function createOwedAnswers(deps: OwedAnswersDeps) {
  const { db, settings, hubBotId } = deps;
  let timer: ReturnType<typeof setInterval> | null = null;
  let running = false;
  /** Per room. Lost on restart, which only means one look sooner. */
  const attempts = new Map<string, { count: number; notBefore: number }>();
  const busySince = new Map<string, number>();

  function enabled(): boolean {
    return settings.tickMs > 0 && deps.isReady();
  }

  /** Questions without an outcome, and settled ones the bot has since said more about. */
  function openQuestions(nowMs: number): QuestionRow[] {
    return db.query(
      `SELECT m.id, m.to_id AS bot_id, m.source_room_id AS room_id, COALESCE(m.text, '') AS text, m.sent_at,
              COALESCE(o.seen_id, 0) AS seen_id, COALESCE(o.silence_told_at, '') AS silence_told_at, COALESCE(o.loose_looks, 0) AS loose_looks,
              COALESCE(o.outcome, '') AS outcome
       FROM messages m LEFT JOIN hubbot_owed_answers o ON o.question_id = m.id
       WHERE m.person_waits = 1 AND m.source_room_id IS NOT NULL AND m.to_id IS NOT NULL AND m.sent_at >= ?
         AND (COALESCE(o.outcome, '') = ''
           OR EXISTS (SELECT 1 FROM messages r WHERE r.reply_to_id = m.id AND r.from_id = m.to_id AND r.id > o.seen_id AND TRIM(COALESCE(r.text, '')) != ''))
       ORDER BY m.id`,
    ).all(new Date(nowMs - LOOKBACK_MS).toISOString()) as QuestionRow[];
  }

  /** What the bot said since the first open question: its replies, and messages that quote nothing. */
  function wordsOf(botId: string, roomId: string, questions: QuestionRow[]): WordRow[] {
    const ids = new Set(questions.map((question) => question.id));
    // In a shared room the bot may answer right there, in front of the person.
    // A link the broker guessed (`reply_to_inferred`) to another message counts as none.
    const rows = db.query(
      `SELECT id, from_id, COALESCE(text, '') AS text, sent_at, reply_to_id, reply_to_inferred, room_id, source_room_id FROM messages
       WHERE from_id = ? AND id > ? AND (to_id = ? OR room_id = ?) ORDER BY id DESC LIMIT 40`,
    ).all(botId, questions[0]!.id, hubBotId, roomId) as Array<WordRow & { reply_to_inferred: number | null; source_room_id: string | null }>;
    return rows.reverse()
      .map((row) => (row.reply_to_inferred === 1 && !ids.has(row.reply_to_id ?? 0) ? { ...row, reply_to_id: null } : row))
      .filter((row) => row.text.trim() && (row.reply_to_id === null
        ? row.room_id === roomId || mayBelongTo(roomId, row.source_room_id)
        : ids.has(row.reply_to_id)))
      .slice(-MAX_WORDS);
  }

  function waitingIn(roomId: string, questions: QuestionRow[]): Waiting[] {
    const byBot = new Map<string, QuestionRow[]>();
    for (const question of questions) {
      if (question.room_id !== roomId || deps.isHuman(question.bot_id) || question.bot_id === hubBotId) continue;
      byBot.set(question.bot_id, [...(byBot.get(question.bot_id) ?? []), question]);
    }
    return [...byBot].map(([botId, own]) => {
      const words = wordsOf(botId, roomId, own);
      const seen = Math.max(...own.map((question) => question.seen_id));
      return { botId, questions: own, words, fresh: words.filter((word) => word.id > seen) };
    });
  }

  function save(question: QuestionRow, change: { outcome?: string; seenId?: number; loose?: boolean; silenceToldAt?: string }): void {
    db.run(
      `INSERT INTO hubbot_owed_answers (question_id, outcome, seen_id, loose_looks, silence_told_at, updated_at)
       VALUES (?1, ?2, ?3, ?4, ?5, ?6)
       ON CONFLICT(question_id) DO UPDATE SET outcome = excluded.outcome, seen_id = excluded.seen_id,
         loose_looks = excluded.loose_looks, silence_told_at = excluded.silence_told_at, updated_at = excluded.updated_at`,
      [
        question.id, change.outcome ?? question.outcome, Math.max(question.seen_id, change.seenId ?? 0),
        question.loose_looks + (change.loose ? 1 : 0), change.silenceToldAt ?? question.silence_told_at, new Date().toISOString(),
      ],
    );
  }

  function isLinked(item: Waiting, word: WordRow): boolean {
    return item.questions.some((question) => question.id === word.reply_to_id);
  }

  /** The bots whose words are new enough to look at now, or null while the room should wait. */
  function plan(items: Waiting[], nowMs: number): { answered: Waiting[]; silent: Waiting[] } | null {
    const age = (iso: string) => nowMs - (Date.parse(iso) || 0);
    const lastAsked = (item: Waiting) => item.questions.at(-1)!.sent_at;
    const answered = items.filter((item) => item.fresh.some((word) => isLinked(item, word))
      || (item.fresh.length > 0 && item.questions.some((question) => question.loose_looks < MAX_LOOSE_LOOKS)));
    // Counted from the first question, or from the bot's last word on it ("I'll look into it").
    // Once the person knows, a nudge does not start the wait again; a question asked much later does.
    const silent = items.filter((item) => {
      if (answered.includes(item)) return false;
      const told = Math.max(0, ...item.questions.map((question) => Date.parse(question.silence_told_at) || 0));
      const open = item.questions.find((question) => !question.silence_told_at && !question.outcome
        && Date.parse(question.sent_at) >= told + (told ? settings.silentMs : 0));
      const last = item.words.filter((word) => isLinked(item, word)).at(-1);
      return open !== undefined && age(open.sent_at) >= settings.silentMs && (!last || age(last.sent_at) >= settings.silentMs);
    });
    if (answered.length === 0) return silent.length > 0 ? { answered, silent } : null;
    if (answered.some((item) => item.fresh.some((word) => age(word.sent_at) < settings.settleMs))) return null;
    // One message for bots asked together, but no answer waits longer than this.
    const firstNews = Math.max(...answered.map((item) => age(item.fresh[0]!.sent_at)));
    const stillFresh = items.some((item) => item.words.length === 0 && age(lastAsked(item)) < settings.holdMs);
    return stillFresh && firstNews < settings.holdMs ? null : { answered, silent };
  }

  function conversation(roomId: string, fromId: number, zone: string): Array<Record<string, unknown>> {
    const rows = db.query(
      `SELECT id, from_id, COALESCE(text, '') AS text, sent_at, reply_to_id, room_id FROM messages
       WHERE room_id = ? AND id >= ? ORDER BY id DESC LIMIT 120`,
    ).all(roomId, fromId) as WordRow[];
    const kept = rows.reverse().filter((row) => row.text.trim() && !(row.from_id === hubBotId && deps.isNoise(row.from_id, row.text)));
    // The request itself and the newest lines matter most.
    return (kept.length > CONVERSATION_ROWS ? [kept[0]!, ...kept.slice(1 - CONVERSATION_ROWS)] : kept)
      .map((row) => ({
        at: localTime(row.sent_at, zone),
        who: row.from_id === hubBotId ? "hubbot" : deps.isHuman(row.from_id) ? "person" : deps.peerLabel(row.from_id),
        text: clip(deps.redact(row.text), LINE_MAX),
      }));
  }

  function newestLine(roomId: string): number {
    return (db.query("SELECT MAX(id) AS id FROM messages WHERE room_id = ?").get(roomId) as { id: number | null }).id ?? 0;
  }

  function lookOf(roomId: string, items: Waiting[], silent: Waiting[], nowMs: number): Record<string, unknown> {
    const first = Math.min(...items.flatMap((item) => item.questions.map((question) => question.id)));
    const zone = deps.timeZone();
    return {
      now: localTime(new Date(nowMs).toISOString(), zone),
      time_zone: zone,
      conversation: conversation(roomId, deps.requestStart(roomId, first) ?? first, zone),
      bots: items.map((item) => ({
        bot_id: item.botId,
        name: deps.peerLabel(item.botId) || item.botId,
        questions: item.questions.map((question) => ({
          id: question.id, at: localTime(question.sent_at, zone), text: clip(deps.redact(question.text), QUESTION_MAX),
        })),
        replies: item.words.map((word) => ({
          at: localTime(word.sent_at, zone),
          to_question: isLinked(item, word) ? word.reply_to_id : null,
          // The person reads this room, so they have seen it.
          said_in_front_of_person: word.room_id === roomId,
          text: clip(deps.redact(word.text), WORD_MAX),
        })),
        silent_too_long: silent.includes(item),
      })),
    };
  }

  function fallbackText(next: { answered: Waiting[]; silent: Waiting[] }): string {
    const name = (item: Waiting) => deps.peerLabel(item.botId) || item.botId;
    const answers = next.answered.map((item) => {
      const words = item.fresh.filter((word) => isLinked(item, word) && word.room_id !== item.questions[0]!.room_id);
      if (words.length === 0) return "";
      return `**${name(item)}의 답입니다.**\n${clip(deps.redact(words.map((word) => word.text.trim()).join("\n\n")), FALLBACK_MAX)}`;
    });
    if (next.silent.length > 0) answers.push(`아직 답이 없는 봇: ${next.silent.map(name).join(", ")}`);
    return answers.filter(Boolean).join("\n\n");
  }

  async function lookAt(roomId: string, items: Waiting[], nowMs: number): Promise<void> {
    const hold = attempts.get(roomId);
    if (hold && nowMs < hold.notBefore) return;
    const next = plan(items, nowMs);
    if (!next || deps.isAnswering(roomId)) return;
    // The bots with news first, then the others asked for the same person. The rest wait for the next look.
    next.answered = next.answered.slice(0, MAX_BOTS);
    const others = items.filter((item) => !next.answered.includes(item)).sort((a, b) => Number(next.silent.includes(b)) - Number(next.silent.includes(a)));
    const shown = [...next.answered, ...others].slice(0, MAX_BOTS);
    next.silent = next.silent.filter((item) => shown.includes(item));
    const waits = Date.now() - (busySince.get(roomId) ?? Date.now()) < BUSY_MAX_MS;
    const lastLine = newestLine(roomId);
    const answer = await deps.askHubBot({
      ...lookOf(roomId, shown, next.silent, nowMs),
      turn_in: waits ? roomId : null,
    });
    if (answer === "busy") {
      if (!busySince.has(roomId)) busySince.set(roomId, Date.now());
      return;
    }
    busySince.delete(roomId);
    // Something was said meanwhile, and it may have been this answer. Look again.
    if (deps.isAnswering(roomId) || newestLine(roomId) !== lastLine) return;

    const states = new Map<number, State>();
    for (const row of (answer?.questions ?? []) as Array<{ id?: unknown; state?: unknown }>) {
      if (typeof row?.id === "number" && ["answered", "told", "none", "waiting"].includes(String(row.state))) states.set(row.id, row.state as State);
    }
    const message = clip(answer?.message ?? "", MESSAGE_MAX);
    const hasNews = [...states.values()].includes("answered");
    const complete = next.answered.every((item) => item.questions.every((question) => states.has(question.id)));
    if (!answer || (next.answered.length > 0 && !complete) || (hasNews && !message)) {
      const count = (hold?.count ?? 0) + 1;
      if (count < MAX_ATTEMPTS) {
        attempts.set(roomId, { count, notBefore: Date.now() + settings.retryMs * count });
        return;
      }
      // Better a bot's own words than silence.
      attempts.delete(roomId);
      const text = fallbackText(next);
      if (text) deps.post(roomId, text, next.answered.length > 0);
      settle(next, shown, new Map(), Boolean(text), nowMs);
      return;
    }
    attempts.delete(roomId);
    // Only an answer or a silence worth telling makes a message. Progress stays quiet.
    const speaks = Boolean(message) && (hasNews || next.silent.length > 0);
    if (speaks) deps.post(roomId, message, hasNews);
    settle(next, shown, states, false, nowMs);
  }

  function settle(next: { answered: Waiting[]; silent: Waiting[] }, shown: Waiting[], states: Map<number, State>, relayed: boolean, nowMs: number): void {
    db.transaction(() => {
      for (const item of shown) {
        const news = next.answered.includes(item);
        const linkedNews = item.fresh.some((word) => isLinked(item, word));
        for (const question of item.questions) {
          const state = states.get(question.id);
          // A question left without a verdict stays open, except when the reply itself was just posted.
          const outcome = relayed && news && linkedNews ? "relayed" : state && state !== "waiting" && item.words.length > 0 ? state : undefined;
          save(question, {
            outcome,
            seenId: item.words.at(-1)?.id,
            loose: news && !linkedNews,
            silenceToldAt: next.silent.includes(item) ? new Date(nowMs).toISOString() : undefined,
          });
        }
      }
    })();
  }

  async function sweep(nowMs = Date.now()): Promise<void> {
    if (running || !enabled()) return;
    running = true;
    try {
      const questions = openQuestions(nowMs);
      for (const roomId of new Set(questions.map((question) => question.room_id))) {
        if (!deps.isRoomOpen(roomId)) continue;
        await lookAt(roomId, waitingIn(roomId, questions), nowMs);
      }
    } finally {
      running = false;
    }
  }

  /** True for a question asked because a person wanted to know. */
  function isForPerson(questionId: number): boolean {
    return Number.isSafeInteger(questionId) && questionId > 0
      && db.query("SELECT 1 FROM messages WHERE id = ? AND from_id = ? AND person_waits = 1").get(questionId, hubBotId) !== null;
  }

  /** True once the person has heard what the bot said on this question, up to `replyId`. */
  function isTold(questionId: number, replyId: number): boolean {
    if (db.query("SELECT 1 FROM hubbot_owed_answers WHERE question_id = ? AND outcome != '' AND seen_id >= ?").get(questionId, replyId)) return true;
    if (isForPerson(questionId)) return false;
    // Asked before questions were followed: a later word from HubBot in the room is the best sign there is.
    const later = db.query(
      `SELECT from_id, COALESCE(text, '') AS text FROM messages
       WHERE room_id = (SELECT source_room_id FROM messages WHERE id = ?) AND from_id = ? AND id > ? ORDER BY id LIMIT 20`,
    ).all(questionId, hubBotId, replyId) as Array<{ from_id: string; text: string }>;
    return later.some((row) => row.text.trim() && !deps.isNoise(row.from_id, row.text));
  }

  /** True when the answer to this question reaches the person from here, so its report needs no message of its own. */
  function tellsAnswerOf(questionId: number): boolean {
    return enabled() && isForPerson(questionId);
  }

  function start(): void {
    if (timer || settings.tickMs <= 0) return;
    timer = setInterval(() => {
      void sweep().catch((error) => console.warn(`[owed-answers] ${error instanceof Error ? error.message : String(error)}`));
    }, settings.tickMs);
    timer.unref?.();
  }

  function stop(): void {
    if (timer) clearInterval(timer);
    timer = null;
  }

  return { sweep, isForPerson, isTold, tellsAnswerOf, start, stop };
}
