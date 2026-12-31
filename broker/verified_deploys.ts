/**
 * Deploys the owner need not press for.
 *
 * With `deploy_autonomy: "verified"` (off by default) the owner said once: a
 * deploy that was tested, reviewed and backed up, and that can be undone, goes
 * ahead and they hear the result. Each new approval request that speaks of a
 * deploy is read by HubBot (Rust `/internal/verified-deploy`, no tools) before
 * it rings:
 *   - a plain deploy with all four on it is approved under the setting;
 *   - a plain deploy that lacks some goes back to its bot, which adds them and
 *     raises it again. The second time it goes to the person;
 *   - everything else, and any doubt, failure or late answer, goes to the
 *     person as before.
 *
 * Runtime dependencies are injected, so this module never imports the broker.
 * Licensed under AGPL-3.0 (see LICENSE).
 */

import type { Database } from "bun:sqlite";
import { type Row, alike, factsOf, saysWhyAgain } from "./approval_merge";

const DAY_MS = 24 * 60 * 60_000;
/** The person waits no longer than this for the reading. */
const MAX_MS = 90_000;
/** Of one bot within a day. More than this looks like a loop, so the person sees it. */
const MAX_A_DAY = 10;
/** From this share of common letter pairs a request is the one that went back. */
const SAME_AGAIN = 0.5;
/** HubBot waits for the answer while it makes a card. */
const BEFORE_MAX_MS = 45_000;
/** So long a reading made before the card counts for the card. */
const KEEP_MS = 5 * 60_000;
const DEPLOY = /배포|병합|머지|릴리[스즈]|재시작|롤아웃|deploy|merge|release|roll ?out|restart/iu;

export const SETTING = "verified_deploy";
export const APPROVED_NOTE = "켜 두신 설정으로 묻지 않고 승인";

const LACKS: Record<string, string> = {
  tests: "시험: 배포할 바로 그것의 자동 시험이 모두 통과했다는 결과",
  review: "검토: 만든 봇이 아닌 다른 봇이 검토했고 막을 문제가 없었다는 결과",
  backup: "백업: 올리기 전에 자료와 설정을 백업한다는 첫 단계",
  undo: "되돌리기: 문제가 생기면 돌아갈 버전이나 방법",
};

export interface DeployVerdict {
  go: boolean;
  choice: string;
  missing: string[];
}

export interface VerifiedDeploysDeps {
  db: Database;
  /** The owner's setting, and a HubBot that can read. */
  isOn: () => boolean;
  /** What HubBot reads in a request, or null when no answer came. */
  askHubBot: (request: Record<string, unknown>) => Promise<DeployVerdict | null>;
  /** Until it is clear whether this request repeats another one. */
  compared: (id: number) => Promise<void>;
  /** Approve a pending card. False when it was answered meanwhile. */
  approve: (id: number, choice: string) => boolean;
  /** Close a pending card and tell its bot. False when it was answered meanwhile. */
  giveBack: (id: number, text: string) => boolean;
  /** HubBot hears what is missing while it still makes the card (`beforeCard`), not by a message in the owner's room. */
  isHubBot: (requesterId: string) => boolean;
  redact: (text: string) => string;
  localTime: (iso: string) => string;
  now?: () => number;
}

export function ensureVerifiedDeploysSchema(db: Database): void {
  const columns = new Set((db.query("PRAGMA table_info(human_approvals)").all() as Array<{ name: string }>).map((column) => column.name));
  // Which setting of the owner answered this request or sent it back.
  if (!columns.has("by_setting")) db.run("ALTER TABLE human_approvals ADD COLUMN by_setting TEXT");
}

export type VerifiedDeploys = ReturnType<typeof createVerifiedDeploys>;

export function createVerifiedDeploys(deps: VerifiedDeploysDeps) {
  const { db } = deps;
  const now = deps.now ?? Date.now;
  const dayAgo = () => new Date(now() - DAY_MS).toISOString();
  const read = (id: number) => db.query("SELECT * FROM human_approvals WHERE id = ?").get(id) as Row | null;

  function concerns(card: Row): boolean {
    return card.status === "pending" && !card.vault_lease_meta_json && !card.multi_select
      && (!card.fields_json || card.fields_json === "[]")
      // The bot has a reason of its own to ask the person.
      && !saysWhyAgain(card.summary)
      && DEPLOY.test(`${card.title}\n${card.summary}\n${card.options_json ?? ""}`);
  }

  /** What HubBot heard before its card, and what it was told to add. */
  let before: Array<{ words: string; at: number; verdict: DeployVerdict | null; back: boolean }> = [];
  const wordsOf = (row: Row) => `${row.title} ${row.summary}`;
  const keyOf = (row: Row) => `${row.title}\n${row.summary}\n${row.options_json ?? ""}`;

  const goneToday = (bot: string) => (db.query(
    "SELECT COUNT(*) AS n FROM human_approvals WHERE by_setting = ? AND status = 'approved' AND requester_id = ? AND decided_at > ?",
  ).get(SETTING, bot, dayAgo()) as { n: number }).n;

  function wentBackBefore(card: Row): boolean {
    if (deps.isHubBot(card.requester_id)) {
      return before.some((entry) => entry.back && alike(entry.words, wordsOf(card)) >= SAME_AGAIN);
    }
    return (db.query(
      "SELECT * FROM human_approvals WHERE by_setting = ? AND status = 'cancelled' AND requester_id = ? AND decided_at > ? AND id < ?",
    ).all(SETTING, card.requester_id, dayAgo(), card.id) as Row[]).some((row) => alike(wordsOf(row), wordsOf(card)) >= SAME_AGAIN);
  }

  async function look(id: number): Promise<void> {
    await deps.compared(id);
    const card = read(id);
    if (!card || !concerns(card) || !deps.isOn() || goneToday(card.requester_id) >= MAX_A_DAY) return;
    const known = before.find((entry) => entry.words === keyOf(card) && now() - entry.at < KEEP_MS);
    const verdict = known ? known.verdict : await deps.askHubBot(factsOf(card, deps.redact));
    // The owner may have switched it off while HubBot was reading.
    if (!verdict || !deps.isOn()) return;
    if (verdict.go) {
      deps.approve(id, verdict.choice);
    } else if (verdict.missing.length && !deps.isHubBot(card.requester_id) && !wentBackBefore(card)) {
      deps.giveBack(id, backText(card, verdict.missing));
    }
  }

  return {
    /** What HubBot still has to add to a card it is about to make, or null when the card may come. */
    async beforeCard(asked: { requesterId: string; title: string; summary: string; options: string[]; multiSelect: boolean }): Promise<string | null> {
      const card = {
        id: 0, requester_id: asked.requesterId, title: asked.title, summary: asked.summary, options_json: JSON.stringify(asked.options),
        fields_json: null, multi_select: asked.multiSelect ? 1 : 0, vault_lease_meta_json: null, status: "pending", created_at: new Date(now()).toISOString(),
      } as Row;
      if (!deps.isOn() || !concerns(card) || goneToday(card.requester_id) >= MAX_A_DAY) return null;
      let timer: ReturnType<typeof setTimeout> | undefined;
      const verdict = await Promise.race([
        deps.askHubBot(factsOf(card, deps.redact)).catch(() => null),
        new Promise<null>((resolve) => { timer = setTimeout(() => resolve(null), BEFORE_MAX_MS); }),
      ]).finally(() => clearTimeout(timer));
      const back = Boolean(verdict && !verdict.go && verdict.missing.length && !wentBackBefore(card));
      before = before.filter((entry) => now() - entry.at < DAY_MS).slice(-50);
      before.push({ words: back ? wordsOf(card) : keyOf(card), at: now(), verdict, back });
      return back && verdict ? lacking(verdict.missing).join("\n") : null;
    },

    /** The reading of a request that was just stored, or null when it is none of this. It never fails and never takes long. */
    reading(id: number, maxMs = MAX_MS): Promise<void> | null {
      const card = read(id);
      if (!card || !deps.isOn() || !concerns(card)) return null;
      let timer: ReturnType<typeof setTimeout> | undefined;
      const looked = look(id).catch((error) => {
        console.warn(`[verified-deploys] #${id}: ${error instanceof Error ? error.message : String(error)}`);
      });
      return Promise.race([looked, new Promise<void>((resolve) => { timer = setTimeout(resolve, maxMs); })]).finally(() => clearTimeout(timer));
    },

    /** What went under the setting since yesterday, oldest first, for the daily briefing. */
    lately(): Array<{ id: number; title: string; bot: string; at: string }> {
      return (db.query(
        "SELECT * FROM human_approvals WHERE by_setting = ? AND status = 'approved' AND decided_at > ? ORDER BY decided_at ASC LIMIT 20",
      ).all(SETTING, dayAgo()) as Row[]).map((row) => ({
        id: row.id, title: deps.redact(row.title).slice(0, 120), bot: row.requester_alias || row.requester_id, at: deps.localTime(row.decided_at ?? ""),
      }));
    },
  };
}

function backText(card: Row, missing: string[]): string {
  return [
    `↩️ [배포 승인 요청 #${card.id}] ${card.title}`,
    ...lacking(missing),
  ].join("\n");
}

function lacking(missing: string[]): string[] {
  return [
    "사용자는 시험, 검토, 백업이 끝났고 되돌릴 수 있는 배포는 묻지 않기로 했습니다. 그래서 여쭙지 않고 돌려드립니다. 요청에 없는 것:",
    ...missing.map((name) => `- ${LACKS[name] ?? name}`),
    "실제로 확인한 결과와 근거를 적어 같은 요청을 다시 올리면 바로 승인됩니다. 아직 하지 않았으면 먼저 하세요. 하지 않은 것을 했다고 적지 마세요.",
    "갖출 수 없는 사정이 있으면 repeat_reason에 까닭을 적거나 내용에 '다시 여쭙는 까닭: …' 줄을 넣어 올리세요. 그러면 사용자에게 여쭙니다.",
  ];
}

/** What the bot reads under an approval by the setting. */
export const RUN_NOTE = "시험, 검토, 백업이 끝난 배포는 묻지 않기로 한 설정에 따른 승인입니다. 적은 범위만 하세요. 적은 것과 사정이 다르면 멈추고 다시 여쭈세요. 끝나면 버전, 상태, 문제를 허브봇에게 한 번 알리고, 문제가 생기면 되돌린 뒤 바로 알리세요.";
