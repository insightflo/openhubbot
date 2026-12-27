// Probe only, never shipped: the real review module on DB copies rewound to past moments.
//   bun probe_org_review.ts <pristine copy.db> <work dir> <engine url> <config.json> <zone> <at ISO,at ISO,...>
// Writes only to the copies. Sends nothing.
import { Database } from "bun:sqlite";
import { copyFileSync } from "node:fs";
import { createOrgCorrections, ensureOrgCorrectionsSchema } from "../broker/org_corrections";
import { createOrgReviewModule, ensureOrgReviewSchema } from "../broker/org_review";

const [pristine, dir, engine, configPath, zone, times] = process.argv.slice(2) as [string, string, string, string, string, string];
const config = JSON.parse(await Bun.file(configPath).text());
const realNow = Date.now.bind(Date);
const SWEEPS = Number(process.env.PROBE_SWEEPS ?? "6");
const HUB = "hubbot";
const out: Array<Record<string, unknown>> = [];
let carried: Array<Record<string, unknown>> = [];

function rewind(db: Database, at: string): void {
  const ms = Date.parse(at);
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
  db.run("DELETE FROM hubbot_routine_runs WHERE started_at > ?", [ms]);
  try { db.run("DELETE FROM org_review_looks WHERE at > ?", [at]); } catch { /* an older copy */ }
  // Owners are not kept over time: PROBE_OWNERS='{"12":["bot id"]}' puts back who had a task then.
  for (const [id, owners] of Object.entries(JSON.parse(process.env.PROBE_OWNERS ?? "{}"))) db.run("UPDATE tasks SET assignees_json = ? WHERE id = ?", [JSON.stringify(owners), Number(id)]);
  db.run("DELETE FROM hub_open_incidents WHERE opened_at > ?", [at]);
  db.run("UPDATE hub_open_incidents SET state = 'open' WHERE resolved_at > ?", [at]);
}

for (const at of times.split(",")) {
  const path = `${dir}/at-${Date.parse(at)}.db`;
  copyFileSync(pristine, path);
  const db = new Database(path);
  rewind(db, at);
  ensureOrgReviewSchema(db);
  ensureOrgCorrectionsSchema(db);
  db.run("DELETE FROM org_review_cases");
  for (const row of carried) {
    const keys = Object.keys(row);
    db.run(`INSERT INTO org_review_cases (${keys.join(",")}) VALUES (${keys.map(() => "?").join(",")})`, keys.map((key) => row[key]) as never[]);
  }
  const base = Date.parse(at);
  const started = realNow();
  Date.now = () => base + (realNow() - started);
  const peers = db.query("SELECT id, alias, role, kind, status, summary FROM peers").all() as Array<Record<string, string>>;
  const label = new Map(peers.map((peer) => [peer.id, peer.alias || peer.id]));
  const humans = new Set(peers.filter((peer) => peer.role === "human").map((peer) => peer.id));
  const reports = (db.query("SELECT report_room_id AS id FROM hubbot_routines WHERE report_room_id != ''").all() as Array<{ id: string }>).map((row) => row.id);
  let current: Record<string, unknown> = {};
  const listBots = () => peers.filter((peer) => peer.role !== "human" && peer.kind !== "openbot-host" && peer.id !== HUB)
    .map((peer) => ({ id: peer.id, name: label.get(peer.id)!, does: `${peer.role} ${peer.summary}`, online: peer.status !== "offline", muted: false, working: false, outside: peer.role === "external" || peer.kind === "external" }));
  const fixed = (act: string, detail: Record<string, unknown>) => { (current.corrections as unknown[]).push({ act, ...detail }); };
  const corrections = createOrgCorrections({
    db, mayAct: () => true, listBots, isHuman: (id) => id === "dashboard" || humans.has(id), peerLabel: (id) => label.get(id) ?? id, hubBotId: HUB,
    closeTask: (id, status, note) => {
      const slots = db.query("SELECT id, status, scheduled_at FROM bot_schedules WHERE task_id = ? AND status != 'done'").all(id);
      fixed("close_task", { task: id, status, slots, note });
      db.run("UPDATE bot_schedules SET status = 'done' WHERE task_id = ?", [id]);
      db.run("UPDATE tasks SET status = ? WHERE id = ?", [status, id]);
      return true;
    },
    setSlot: (id, patch) => { fixed("resume_slot", { slot: id, ...patch }); db.run("UPDATE bot_schedules SET status = 'pending', scheduled_at = ? WHERE id = ?", [patch.scheduled_at, id]); return true; },
    bookSlot: (slot) => {
      fixed("book_check", slot);
      return Number(db.run("INSERT INTO bot_schedules (bot_id, theme, title, why, details, scheduled_at, duration_min, status, task_id, source, created_by, updated_by, created_at, updated_at) VALUES (?, 'x', ?, ?, '', ?, 30, 'pending', ?, 'org_review', ?, ?, ?, ?)",
        [slot.botId, slot.title, slot.why, slot.at, slot.taskId, HUB, HUB, new Date().toISOString(), new Date().toISOString()]).lastInsertRowid);
    },
    moveTask: (id, from, to, note) => { fixed("reassign", { task: id, from: from.map((bot) => label.get(bot)), to: label.get(to), note }); db.run("UPDATE tasks SET assignees_json = ? WHERE id = ?", [JSON.stringify([HUB, to]), id]); return true; },
    reconnect: (id) => { fixed("reconnect", { bot: label.get(id) }); return true; },
    sendToBot: (botId, text) => { (current.sent as unknown[]).push({ to: label.get(botId), text }); return 8_000_000; },
  });
  const module = createOrgReviewModule({
    db, isReady: () => true,
    askHubBot: async (look) => {
      const asked = realNow();
      let data: { ok: boolean; cases: unknown[]; input_tokens?: number; output_tokens?: number; error?: string };
      try {
        const res = await fetch(`${engine}/internal/org-review`, {
          method: "POST", headers: { "Content-Type": "application/json", Authorization: `Bearer ${process.env.PROBE_TOKEN}` },
          body: JSON.stringify({ look, config }), signal: AbortSignal.timeout(300_000),
        });
        data = await res.json() as typeof data;
      } catch (error) {
        data = { ok: false, cases: [], error: String(error) };
      }
      const cases = look.cases as Array<Record<string, unknown>>;
      current = {
        at, seconds: Math.round((realNow() - asked) / 1000), chars: JSON.stringify(look).length, ok: data.ok, error: data.error ?? null,
        input_tokens: data.input_tokens ?? null, output_tokens: data.output_tokens ?? null,
        cases: cases.map((item) => ({
          key: item.key, title: item.title, seen: item.seen, input: process.env.PROBE_INPUT ? item : undefined,
          answer: (data.cases as Array<Record<string, unknown>>).find((row) => row.key === item.key) ?? null,
        })),
        sent: [], briefing: [], incidents: [], corrections: [], judged: [],
      };
      out.push(current);
      console.error(at, data.ok ? `${cases.length} cases ${current.seconds}s` : data.error);
      return data.ok ? { cases: data.cases, inputTokens: data.input_tokens ?? null, outputTokens: data.output_tokens ?? null } : null;
    },
    listBots,
    corrections,
    mayGoAhead: async (what, text) => {
      const res = await fetch(`${engine}/internal/order-check`, {
        method: "POST", headers: { "Content-Type": "application/json", Authorization: `Bearer ${process.env.PROBE_TOKEN}` },
        body: JSON.stringify({ what, text, config: { ...config, confirm_before_action: true, action_autonomy: "operator" } }), signal: AbortSignal.timeout(90_000),
      }).then((answer) => answer.json() as Promise<{ clear?: boolean }>).catch(() => ({ clear: false }));
      (current.judged as unknown[]).push({ what, clear: res.clear === true });
      return res.clear === true;
    },
    isHuman: (id) => id === "dashboard" || humans.has(id),
    peerLabel: (id) => id === HUB ? "허브봇" : label.get(id) ?? id,
    isNoise: () => false,
    timeZone: () => zone, redact: (text) => text,
    sendToBot: (botId, text) => { (current.sent as unknown[]).push({ to: label.get(botId), text }); return 9_000_000 + out.length * 10 + (current.sent as unknown[]).length; },
    queueBriefing: (item) => { (current.briefing as unknown[] | undefined)?.push(item); },
    setIncident: (target, detail, open) => { (current.incidents as unknown[]).push({ target, detail, open }); },
    nextBriefingAt: () => null, reportRoomIds: () => reports, hubBotId: HUB,
    settings: { tickMs: 1, gapMs: 0, stalledMs: 2 * 3_600_000 },
  });
  const waiting = module.due(module.collect(base), base);
  const signals = waiting.map((item) => item.signal.key);
  out.push({ at, signals });
  for (let i = 0; i < SWEEPS; i += 1) if (!(await module.sweep()).checked) break;
  // Nothing was really sent, so nobody could answer: leave what was asked alone.
  carried = (db.query("SELECT * FROM org_review_cases").all() as Array<Record<string, unknown>>)
    .map((row) => row.message_id ? { ...row, next_at: "9999", message_id: null } : row);
  Date.now = realNow;
  db.close();
  await Bun.file(path).delete?.();
}
console.log(JSON.stringify(out, null, 1));
