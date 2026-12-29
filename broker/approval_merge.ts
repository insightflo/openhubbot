/**
 * One open card for one decision.
 *
 * Bots put the same matter to the person twice: two turns run side by side, a
 * lead and the bot above it both escalate, or a routine asks again what is
 * already waiting. The person answers the newest card and the older one stays.
 *
 * A new approval request is compared with the open ones:
 *   - word for word the same from the same bot: the older one closes at once;
 *   - otherwise HubBot (Rust `/internal/same-requests`, no tools) reads them.
 *     Only a full match closes one. Any doubt, a different amount, a failure or
 *     no answer keeps every card.
 *
 * A closed card is `cancelled` with `replaced_by`, so it is neither approved
 * nor declined, and the bot that raised it hears the answer the other one got.
 *
 * Runtime dependencies are injected, so this module never imports the broker.
 * Licensed under AGPL-3.0 (see LICENSE).
 */

import type { Database } from "bun:sqlite";

const DAY_MS = 24 * 60 * 60_000;
/** Older open requests are not what a new one repeats. */
const OPEN_LOOKBACK_MS = 14 * DAY_MS;
/** For this long HubBot is told that the person settled the matter already. */
const ANSWERED_LOOKBACK_MS = DAY_MS;
const MAX_OTHERS = 8;
/** So many open requests are looked through for those worth comparing. */
const MAX_OPEN = 100;
const TITLE_MAX = 300;
const SUMMARY_MAX = 1_500;
/** Below this share of common letter pairs an answered request is not looked at. */
const ALIKE = 0.2;

export interface Row {
  id: number;
  requester_id: string;
  requester_alias: string;
  target_human_id: string;
  source_room_id: string | null;
  title: string;
  summary: string;
  options_json: string | null;
  fields_json: string | null;
  multi_select: number | null;
  allow_other: number | null;
  vault_lease_meta_json: string | null;
  status: string;
  decision_note: string | null;
  selected_option: string | null;
  created_at: string;
  decided_at: string | null;
  replaced_by: number | null;
}

export interface MergedCard {
  id: number;
  requesterId: string;
  title: string;
}

export interface AnsweredRequest {
  id: number;
  title: string;
  answer: string;
  answered_at: string;
}

export interface ApprovalMergeDeps {
  db: Database;
  /** True only while HubBot has a usable LLM. */
  isReady: () => boolean;
  /** Ids of `others` that ask exactly what `asked` asks, or null when no answer came. */
  askHubBot: (asked: Record<string, unknown>, others: Array<Record<string, unknown>>) => Promise<number[] | null>;
  /** Close a pending card in favour of another. False when it was answered, or the other one was closed, meanwhile. */
  close: (id: number, keptId: number) => boolean;
  /** What a closed card says changed: the one that stayed was answered or replaced. */
  redraw: (id: number) => void;
  /** Tell the bot behind a closed card what became of the one that stayed. */
  tellAsker: (card: MergedCard, keptId: number) => void;
  redact: (text: string) => string;
  localTime: (iso: string) => string;
  now?: () => number;
}

export function ensureApprovalMergeSchema(db: Database): void {
  const columns = new Set((db.query("PRAGMA table_info(human_approvals)").all() as Array<{ name: string }>).map((column) => column.name));
  if (!columns.has("replaced_by")) db.run("ALTER TABLE human_approvals ADD COLUMN replaced_by INTEGER");
  // Cards that were compared once; a restart must not lose the look.
  if (!columns.has("merge_checked")) db.run("ALTER TABLE human_approvals ADD COLUMN merge_checked INTEGER NOT NULL DEFAULT 0");
}

export type ApprovalMerge = ReturnType<typeof createApprovalMerge>;

export function createApprovalMerge(deps: ApprovalMergeDeps) {
  const { db } = deps;
  const now = deps.now ?? Date.now;
  /** Looks under way, by the card they are about. */
  const looks = new Map<number, Promise<void>>();
  /** Cards the person has pressed while a look was under way, with the presses that wait: these stay. */
  const pressed = new Map<number, number>();

  const read = (id: number) => db.query("SELECT * FROM human_approvals WHERE id = ?").get(id) as Row | null;

  /** Open requests older than `card`, newest first. */
  function openBefore(card: Row): Row[] {
    return db.query(
      `SELECT * FROM human_approvals WHERE status = 'pending' AND id < ? AND created_at > ? AND target_human_id = ?
        ORDER BY id DESC LIMIT ?`,
    ).all(card.id, new Date(now() - OPEN_LOOKBACK_MS).toISOString(), card.target_human_id, MAX_OPEN) as Row[];
  }

  const closedFor = (id: number) => db.query("SELECT * FROM human_approvals WHERE replaced_by = ? ORDER BY id").all(id) as Row[];

  /** Close `id` in favour of `keptId`; what `id` had taken over goes along. */
  function merge(id: number, keptId: number): boolean {
    const card = read(id);
    if (!card || id === keptId || !deps.close(id, keptId)) return false;
    const before = closedFor(id);
    db.run("UPDATE human_approvals SET replaced_by = ? WHERE replaced_by = ?", [keptId, id]);
    for (const row of before) deps.redraw(row.id);
    if (read(keptId)?.status !== "pending") for (const row of [card, ...before]) tell(row, keptId);
    return true;
  }

  function tell(row: Row, keptId: number): void {
    // The bot of the card that stayed hears the answer anyway.
    if (read(keptId)?.requester_id === row.requester_id) return;
    try {
      deps.tellAsker({ id: row.id, requesterId: row.requester_id, title: row.title }, keptId);
    } catch (error) {
      console.warn(`[approval-merge] #${row.id}: the asker was not told:`, error);
    }
  }

  async function look(card: Row): Promise<void> {
    const others = openBefore(card).filter((other) => comparable(card, other)).slice(0, MAX_OTHERS);
    if (others.length && !deps.isReady()) return;
    const same = others.length ? await deps.askHubBot(facts(card), others.map(facts)) : [];
    if (same === null) return;
    db.run("UPDATE human_approvals SET merge_checked = 1 WHERE id = ?", [card.id]);
    for (const other of others) {
      if (!same.includes(other.id)) continue;
      const [fresh, older] = [read(card.id), read(other.id)];
      if (!fresh || !older) continue;
      const open = [fresh, older].filter((row) => row.status === "pending");
      if (open.length === 2) {
        const kept = pressed.has(older.id) && !pressed.has(fresh.id) ? older : fresh;
        merge(kept === fresh ? older.id : fresh.id, kept.id);
      } else if (open.length === 1) {
        // One was answered during the look, so the other has nothing left to ask.
        // "Change it" is not an answer: the changed request comes as a new card.
        const answered = open[0] === fresh ? older : fresh;
        if (answered.status === "approved" || answered.status === "rejected") merge(open[0].id, answered.id);
      }
      if (read(card.id)?.status !== "pending") break;
    }
  }

  function startLook(card: Row): void {
    if (looks.has(card.id)) return;
    const running = look(card)
      .catch((error) => console.warn(`[approval-merge] #${card.id}: ${error instanceof Error ? error.message : String(error)}`))
      .finally(() => looks.delete(card.id));
    looks.set(card.id, running);
  }

  return {
    /** A request was just stored. Repeats of it from the same bot close at once. */
    added(id: number): void {
      const card = read(id);
      if (!card || card.status !== "pending") return;
      for (const other of openBefore(card)) if (identical(card, other)) merge(other.id, id);
      startLook(card);
    },

    /**
     * The person pressed this card. A look that is under way may finish first,
     * but the person never waits long, and the card they pressed is the one
     * that stays.
     */
    async beforeDecision(id: number, maxMs = 4_000): Promise<() => void> {
      // A look is about its card and older ones, so only these can touch this one.
      const about = [...looks].filter(([card]) => card >= id).map(([, look]) => look);
      if (about.length) {
        pressed.set(id, (pressed.get(id) ?? 0) + 1);
        let timer: ReturnType<typeof setTimeout> | undefined;
        await Promise.race([
          Promise.all(about),
          new Promise((resolve) => { timer = setTimeout(resolve, maxMs); }),
        ]);
        clearTimeout(timer);
      }
      return () => {
        if (!about.length) return;
        const left = (pressed.get(id) ?? 0) - 1;
        if (left > 0) pressed.set(id, left);
        else pressed.delete(id);
      };
    },

    /** This card was answered or withdrawn: the bots behind the closed ones hear it. */
    settled(id: number): void {
      for (const row of closedFor(id)) {
        deps.redraw(row.id);
        tell(row, id);
      }
    },

    /** Cards of the same bot that this one took over, for the answer it gets. */
    takenOver(id: number): number[] {
      return (db.query(
        `SELECT old.id FROM human_approvals old JOIN human_approvals kept ON kept.id = old.replaced_by
          WHERE kept.id = ? AND old.requester_id = kept.requester_id ORDER BY old.id`,
      ).all(id) as Array<{ id: number }>).map((row) => row.id);
    },

    /** What the person already answered to exactly this question, if they did. */
    async answeredBefore(asked: {
      title: string; summary: string; options: string[]; targetHumanId: string; roomId: string | null; multiSelect: boolean;
    }): Promise<AnsweredRequest | null> {
      if (!deps.isReady()) return null;
      const card: Row = {
        id: 0, requester_id: "", requester_alias: "", target_human_id: asked.targetHumanId, source_room_id: asked.roomId,
        title: asked.title, summary: asked.summary, options_json: JSON.stringify(asked.options), fields_json: null,
        multi_select: asked.multiSelect ? 1 : 0, allow_other: 0, vault_lease_meta_json: null, status: "pending",
        decision_note: null, selected_option: null, created_at: new Date(now()).toISOString(), decided_at: null, replaced_by: null,
      };
      const others = (db.query(
        `SELECT * FROM human_approvals WHERE status IN ('approved', 'rejected') AND decided_at > ? AND target_human_id = ?
          ORDER BY id DESC LIMIT 60`,
      ).all(new Date(now() - ANSWERED_LOOKBACK_MS).toISOString(), asked.targetHumanId) as Row[])
        .filter((other) => comparable(card, other))
        .map((other) => ({ other, score: alike(`${asked.title} ${asked.summary}`, `${other.title} ${other.summary}`) }))
        .filter(({ score }) => score >= ALIKE)
        .sort((a, b) => b.score - a.score)
        .slice(0, MAX_OTHERS)
        .map(({ other }) => other);
      if (!others.length) return null;
      const same = await deps.askHubBot(facts(card), others.map(facts)).catch(() => null);
      const found = others.filter((other) => same?.includes(other.id)).sort((a, b) => b.id - a.id)[0];
      if (!found) return null;
      return {
        id: found.id, title: deps.redact(found.title), answer: deps.redact(answerOf(found)),
        answered_at: found.decided_at ? deps.localTime(found.decided_at) : "",
      };
    },

    /** Compare what a restart left uncompared. */
    resume(): void {
      const rows = db.query(
        "SELECT * FROM human_approvals WHERE status = 'pending' AND merge_checked = 0 AND created_at > ? ORDER BY id ASC LIMIT 20",
      ).all(new Date(now() - OPEN_LOOKBACK_MS).toISOString()) as Row[];
      for (const row of rows) startLook(row);
    },

    /** For tests and shutdown: every look under way has ended. */
    async idle(): Promise<void> {
      while (looks.size) await Promise.all(looks.values());
    },
  };

  function facts(row: Row): Record<string, unknown> {
    return factsOf(row, deps.redact);
  }
}

/** What the model compares. */
export function factsOf(row: Row, redact: (text: string) => string): Record<string, unknown> {
  return {
    id: row.id,
    title: redact(row.title).slice(0, TITLE_MAX),
    ...(row.title.length > TITLE_MAX ? { title_is_cut: true } : {}),
    summary: redact(row.summary).slice(0, SUMMARY_MAX),
    ...(row.summary.length > SUMMARY_MAX ? { summary_is_cut: true } : {}),
    choices: parseOptions(row.options_json),
    ...(row.source_room_id?.startsWith("task:") ? { task: row.source_room_id.slice("task:".length) } : {}),
    asked_at: row.created_at,
  };
}

/** The answer in the person's own choice and words. */
export function answerOf(row: { status: string; selected_option: string | null; decision_note: string | null }): string {
  const verdict = row.status === "approved" ? "승인" : row.status === "rejected" ? "거절" : row.status === "revised" ? "수정 요청" : "취소";
  // The note starts with the choice when both were given.
  const words = (row.decision_note ?? row.selected_option ?? "").trim();
  return words ? `${verdict} · ${words}` : verdict;
}

function identical(a: Row, b: Row): boolean {
  // Each lease of a key is its own grant.
  if (a.vault_lease_meta_json || b.vault_lease_meta_json) return false;
  const key = (row: Row) => JSON.stringify([
    row.requester_id, row.target_human_id, row.source_room_id ?? "", row.title.trim(), row.summary.trim(),
    parseOptions(row.options_json), row.fields_json ?? "", Boolean(row.multi_select), Boolean(row.allow_other),
  ]);
  return key(a) === key(b);
}

/** Whether two requests may be the same matter at all. What a form or a key asks for is never guessed. */
export function comparable(a: Row, b: Row): boolean {
  if ([a, b].some((row) => hasFields(row) || row.vault_lease_meta_json)) return false;
  if (Boolean(a.multi_select) !== Boolean(b.multi_select)) return false;
  const [left, right] = [a.source_room_id ?? "", b.source_room_id ?? ""];
  if (left.startsWith("task:") && right.startsWith("task:") && left !== right) return false;
  return sameAmounts(`${a.title}\n${a.summary}\n${a.options_json ?? ""}`, `${b.title}\n${b.summary}\n${b.options_json ?? ""}`);
}

function hasFields(row: Row): boolean {
  return Boolean(row.fields_json) && row.fields_json !== "[]";
}

const CODES = "USD|KRW|EUR|JPY|GBP|CNY|RMB|SGD|HKD|TWD|AUD|CAD|NZD|CHF|INR|THB|VND|IDR|MYR|PHP|AED|SEK|NOK|DKK|MXN|BRL|TRY|USDT|USDC|BTC|ETH";
const BEFORE = `(?:US|SG|HK|NT|AU|CA|NZ|S|A|C|R)?\\$|[€£¥₩₹₫฿₿]|(?:${CODES})(?![A-Z])`;
const AFTER = `원|달러|불|유로|엔|위안|파운드|동(?![가-힣])|바트|루피|프랑|페소|[$€£¥₩₹₫฿₿]|(?:${CODES})(?![A-Z])`;
/** "5만", "1억 5천만", "2,000", "1.5M": digits with the words that scale them. */
const NUMBER = "\\d[\\d,]*(?:\\.\\d+)?\\s*[십백천]?[만억조]?(?:\\s?\\d[\\d,]*(?:\\.\\d+)?\\s*[십백천]?[만억조](?![가-힣]*[십백천만억조])|\\s?\\d[\\d,]*\\s*[십백천](?=\\s*(?:원|달러)))*(?:\\s?(?:[KMB]|BN|MN|MIL|MILLION|BILLION|THOUSAND)(?![A-Z]))?";
const MONEY = new RegExp(`(?<sign>(?<![\\p{L}\\p{N}])[-+])?(?<before>${BEFORE})?\\s*(?<inner>[-+])?(?<number>${NUMBER})\\s*(?<after>${AFTER})?`, "giu");
const NAMES: Record<string, string> = {
  $: "USD", US$: "USD", 달러: "USD", 불: "USD", S$: "SGD", SG$: "SGD", HK$: "HKD", NT$: "TWD", A$: "AUD", AU$: "AUD", C$: "CAD", CA$: "CAD", NZ$: "NZD", R$: "BRL",
  "€": "EUR", 유로: "EUR", "£": "GBP", 파운드: "GBP", "¥": "¥", "₩": "KRW", 원: "KRW", 엔: "JPY", 위안: "CNY", RMB: "CNY",
  "₹": "INR", 루피: "INR", "₫": "VND", 동: "VND", "฿": "THB", 바트: "THB", "₿": "BTC", 프랑: "CHF", 페소: "PHP",
};
const SCALES: Record<string, number> = {
  십: 10, 백: 100, 천: 1e3, 만: 1e4, 억: 1e8, 조: 1e12,
  K: 1e3, THOUSAND: 1e3, M: 1e6, MN: 1e6, MIL: 1e6, MILLION: 1e6, B: 1e9, BN: 1e9, BILLION: 1e9,
};

/** "1억 5천만" is 150000000. */
function valueOf(number: string): number {
  let [total, part] = [0, 0];
  for (const [, digits, small, large, latin] of number.toUpperCase().matchAll(/(\d[\d,]*(?:\.\d+)?)\s*([십백천])?([만억조])?\s*([A-Z]+)?/g)) {
    part += Number(digits.replaceAll(",", "")) * (SCALES[small] ?? 1) * (SCALES[latin] ?? 1);
    if (large) [total, part] = [total + part * SCALES[large], 0];
  }
  // Floating point must not tell 0.1 + 0.2 from 0.3.
  return Number((total + part).toPrecision(12));
}

/** The amounts a text names, each once. A sum or a multiple counts as one amount of its own. */
function amountsIn(raw: string): Set<string> {
  // Full-width signs and digits, and the minus signs of other keyboards.
  const text = raw.normalize("NFKC").replace(/[−–—﹣]/g, "-");
  const found: string[] = [];
  let end = -1;
  for (const match of text.matchAll(MONEY)) {
    const { sign, before, inner, number, after } = match.groups as Record<string, string | undefined>;
    if (!before && !after) continue;
    // "$20 SGD": the name says more than the sign.
    const names = [before, after].filter((name) => name !== undefined).map((name) => NAMES[name.toUpperCase()] ?? name.toUpperCase());
    const unit = names.length === 2 && names[0] === "USD" ? names[1] : names.join("");
    const amount = `${sign === "-" || inner === "-" ? "-" : ""}${unit}${valueOf(number ?? "")}`;
    const times = /^\s*[x×*]\s*(\d+)/i.exec(text.slice(match.index + match[0].length));
    const said = times ? `${amount}x${times[1]}` : amount;
    const added = end >= 0 && (sign === "+" ? text.slice(end, match.index).trim() === "" : /^\s*\+\s*$/.test(text.slice(end, match.index)));
    if (added) found[found.length - 1] += `+${said}`;
    else found.push(said);
    end = match.index + match[0].length + (times?.[0].length ?? 0);
  }
  return new Set(found);
}

/** Money is never a matter of wording. */
export function sameAmounts(a: string, b: string): boolean {
  const [left, right] = [amountsIn(a), amountsIn(b)];
  return left.size === right.size && [...left].every((amount) => right.has(amount));
}

function parseOptions(raw: string | null): string[] {
  try {
    const parsed: unknown = JSON.parse(raw ?? "[]");
    return Array.isArray(parsed) ? parsed.map(String) : [];
  } catch {
    return [];
  }
}

function alike(a: string, b: string): number {
  const pairs = (text: string) => {
    const letters = [...text.toLowerCase()].filter((ch) => /[\p{L}\p{N}]/u.test(ch));
    return new Set(letters.slice(1).map((ch, at) => letters[at] + ch));
  };
  const [left, right] = [pairs(a), pairs(b)];
  const smaller = Math.min(left.size, right.size);
  return smaller ? [...left].filter((pair) => right.has(pair)).length / smaller : 0;
}
