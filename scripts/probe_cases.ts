// Probe only, never shipped: one past moment on a DB copy, read in three ways.
//   bun probe_cases.ts <copy.db> <engine url> <config.json> <zone> <at ISO> <T|B|N> <out.json>
//   T  today's organization review, as it runs in production
//   B  the whole board, then each picked item's records once, no tools
//   N  the whole board, then each picked item read with read-only tools
//   H  today's review first (its result file, PROBE_T_FILE). What it calls a problem is looked into before anything is done,
//      and HubBot picks from the rest of the board, which today's review never sees
//   F  the cases of PROBE_KEYS, each followed on from what HubBot noted about it last time (PROBE_BEFORE)
// Writes only to the copy. Sends nothing to any bot or person.
import { Database } from "bun:sqlite";
import { createOrgCases, ensureOrgCasesSchema } from "../broker/org_cases";
import { createOrgCorrections, ensureOrgCorrectionsSchema } from "../broker/org_corrections";
import { createOrgReviewModule, ensureOrgReviewSchema } from "../broker/org_review";

const [path, engine, configPath, zone, at, variant, outPath] = process.argv.slice(2) as string[] as [string, string, string, string, string, "A" | "R", string];
const config = JSON.parse(await Bun.file(configPath).text());
const HUB = "hubbot";
const PICKS = Number(process.env.PROBE_PICKS ?? "7");
const realNow = Date.now.bind(Date);
const base = Date.parse(at);
const started = realNow();
const db = new Database(path);

// The copy may be a little younger than the moment: take back what came later.
db.run("DELETE FROM messages WHERE sent_at > ?", [at]);
db.run("UPDATE shared_states SET superseded_by = NULL WHERE superseded_by IN (SELECT id FROM shared_states WHERE created_at > ?)", [at]);
db.run("DELETE FROM shared_states WHERE created_at > ?", [at]);
db.run("DELETE FROM bot_schedules WHERE created_at > ?", [at]);
db.run("UPDATE bot_schedules SET status = 'pending' WHERE status = 'done' AND updated_at > ?", [at]);
db.run("DELETE FROM tasks WHERE created_at > ?", [at]);
for (const task of db.query("SELECT id, updates_json, completed_at, status FROM tasks WHERE updated_at > ?").all(at) as Array<{ id: number; updates_json: string; completed_at: string | null; status: string }>) {
  const updates = (JSON.parse(task.updates_json || "[]") as Array<{ at: string }>).filter((entry) => entry.at <= at);
  const reopened = (task.status === "done" && (task.completed_at ?? "") > at) || task.status === "review";
  db.run("UPDATE tasks SET updates_json = ?, status = CASE WHEN ? THEN 'in_progress' ELSE status END WHERE id = ?", [JSON.stringify(updates), reopened ? 1 : 0, task.id]);
}
db.run("DELETE FROM human_approvals WHERE created_at > ?", [at]);
db.run("UPDATE human_approvals SET status = 'pending', selected_option = NULL, decided_at = NULL WHERE decided_at > ?", [at]);
db.run("DELETE FROM chat_rooms WHERE created_at > ?", [at]);
db.run("DELETE FROM hubbot_routine_runs WHERE started_at > ?", [base]);
db.run("DELETE FROM hub_open_incidents WHERE opened_at > ?", [at]);
db.run("UPDATE hub_open_incidents SET state = 'open' WHERE resolved_at > ?", [at]);
for (const change of JSON.parse(process.env.PROBE_SQL ?? "[]") as string[]) db.run(change);
ensureOrgReviewSchema(db);
ensureOrgCorrectionsSchema(db);
ensureOrgCasesSchema(db);
db.run("DELETE FROM org_corrections WHERE at > ?", [at]);
db.run("UPDATE org_corrections SET state = 'watching', outcome = '' WHERE checked_at > ?", [at]);
db.run("DELETE FROM org_review_cases");
db.run("DELETE FROM org_review_looks");
Date.now = () => base + (realNow() - started);

const peers = db.query("SELECT * FROM peers").all() as Array<Record<string, string>>;
const label = new Map(peers.map((peer) => [peer.id, peer.agent_name || peer.alias || peer.id]));
const humans = new Set(peers.filter((peer) => peer.role === "human").map((peer) => peer.id));
const isHuman = (id: string) => id === "dashboard" || humans.has(id);
const listBots = () => peers.filter((peer) => peer.role !== "human" && peer.kind !== "openbot-host" && peer.id !== HUB)
  .map((peer) => ({ id: peer.id!, name: label.get(peer.id!)!, does: `${peer.role} ${peer.summary}`, online: peer.status !== "offline", muted: false, working: false, outside: peer.role === "external" || peer.kind === "external" }));

async function call<T>(route: string, body: unknown, timeout: number): Promise<T | null> {
  return await fetch(`${engine}/internal/${route}`, {
    method: "POST", headers: { "Content-Type": "application/json", Authorization: `Bearer ${process.env.PROBE_TOKEN}` }, body: JSON.stringify(body), signal: AbortSignal.timeout(timeout),
  }).then((answer) => answer.json() as Promise<T>).catch((error) => { console.error(route, String(error)); return null; });
}

const out: Record<string, unknown> = { at, variant };
{
  // A: the shipped review with the shipped cases on. R: the same in "record" mode. Every way out is a stub that writes into the result.
  const sent: unknown[] = [], corrected: unknown[] = [], briefing: unknown[] = [], asked: unknown[] = [], incidents: unknown[] = [];
  const fixed = (act: string, detail: Record<string, unknown>) => { corrected.push({ act, ...detail }); return true; };
  const corrections = createOrgCorrections({
    db, mayAct: () => true, listBots, isHuman, peerLabel: (id) => label.get(id) ?? id, hubBotId: HUB,
    closeTask: (id, status, note) => fixed("close_task", { task: id, status, note }), setSlot: (id, patch) => fixed("resume_slot", { slot: id, ...patch }),
    bookSlot: (slot) => { fixed("book_check", slot); return 9_000_000; }, moveTask: (id, from, to, note) => fixed("reassign", { task: id, from, to: label.get(to), note }),
    reconnect: (id) => fixed("reconnect", { bot: label.get(id) }), sendToBot: (botId, text) => { sent.push({ to: label.get(botId), text }); return 8_000_000; },
  });
  const cases = createOrgCases({
    db, listBots, isHuman, peerLabel: (id) => label.get(id) ?? id, isNoise: () => false, redact: (text) => text, timeZone: () => zone, hubBotId: HUB,
    settings: { mode: variant === "R" ? "record" : "act", casesPerDay: 30, tokensPerDay: 3_000_000, pickGapMs: 3_600_000 },
    ask: async (step, messages, timeout) => {
      const data = await call<any>("org-case", { step, messages, config }, timeout);
      return data && { ok: data.ok === true, text: data.text ?? "", toolCalls: data.tool_calls ?? [], input: data.input_tokens ?? 0, cached: data.cached_tokens ?? 0, output: data.output_tokens ?? 0, error: data.error ?? null };
    },
  });
  const review = createOrgReviewModule({
    db, corrections, cases, listBots, isHuman, isReady: () => true, askNow: (item) => { asked.push(item); return true; },
    askHubBot: async (look) => { const data = await call<any>("org-review", { look, config }, 300_000); return data?.ok ? { cases: data.cases, inputTokens: data.input_tokens ?? null, outputTokens: data.output_tokens ?? null } : null; },
    mayGoAhead: async (what, text) => (await call<{ clear?: boolean }>("order-check", { what, text, config: { ...config, confirm_before_action: true, action_autonomy: "operator" } }, 90_000))?.clear ?? null,
    peerLabel: (id) => id === HUB ? "허브봇" : label.get(id) ?? id, isNoise: () => false, timeZone: () => zone, redact: (text) => text,
    sendToBot: (botId, text) => { sent.push({ to: label.get(botId), text }); return 9_000_000 + sent.length; },
    queueBriefing: (item) => { briefing.push(item); }, setIncident: (target, detail, open) => { incidents.push({ target, detail, open }); },
    // The next ten o'clock there, as on the real hub.
    nextBriefingAt: () => Math.ceil((base - 3_600_000) / 86_400_000) * 86_400_000 + 3_600_000,
    reportRoomIds: () => (db.query("SELECT report_room_id AS id FROM hubbot_routines WHERE report_room_id != ''").all() as Array<{ id: string }>).map((row) => row.id),
    hubBotId: HUB, settings: { tickMs: 1, gapMs: 0, stalledMs: 2 * 3_600_000 },
  });
  for (let i = 0; i < 10; i += 1) if (!(await review.sweep()).checked) break;
  Object.assign(out, { notes: db.query("SELECT * FROM org_case_notes ORDER BY id").all(), states: db.query("SELECT key, state, summary, next_at, pending FROM org_review_cases").all(),
    looks: db.query("SELECT cases, problems, messages, fixes, input_tokens, output_tokens FROM org_review_looks").all(), sent, corrected, briefing, asked, incidents });
}
out.seconds = Math.round((realNow() - started) / 1000);
await Bun.write(outPath, JSON.stringify(out, null, 1));
console.error("done", at, variant, `${out.seconds}s`);
