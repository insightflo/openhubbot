// Probe only, never shipped: the real look module on a rewound DB copy.
//   bun probe_schedule_followups.ts <copy.db> <engine url> <config.json> <at ISO> <zone> <bot ids, comma separated or "all">
// Writes only to the copy. Sends nothing.
import { Database } from "bun:sqlite";
import { resolveZonedWallClockOccurrence } from "../hubbot_routines";
import { createScheduleFollowupModule, ensureScheduleFollowupSchema, FOLLOWUP_SOURCE, type FollowupSlot } from "../broker/schedule_followups";

const [dbPath, engine, configPath, at, zone, only] = process.argv.slice(2) as [string, string, string, string, string, string];
const db = new Database(dbPath);
const config = JSON.parse(await Bun.file(configPath).text());
if (process.env.PROBE_EFFORT) config.reasoning_effort = process.env.PROBE_EFFORT;
const base = Date.parse(at);
const started = performance.now();
Date.now = () => base + Math.round(performance.now() - started);

db.run("DELETE FROM messages WHERE sent_at > ?", [at]);
db.run("UPDATE shared_states SET superseded_by = NULL WHERE superseded_by IN (SELECT id FROM shared_states WHERE created_at > ?)", [at]);
db.run("DELETE FROM shared_states WHERE created_at > ?", [at]);
db.run("DELETE FROM bot_schedules WHERE created_at > ?", [at]);
db.run("DELETE FROM tasks WHERE created_at > ?", [at]);
ensureScheduleFollowupSchema(db);
// The copy may already hold what production did after the moment looked at.
db.run("DELETE FROM schedule_followup_cursors");
db.run("DELETE FROM schedule_followups");

const peers = db.query("SELECT id, alias, role, kind FROM peers").all() as Array<{ id: string; alias: string; role: string; kind: string }>;
const bots = peers.filter((p) => p.role !== "human" && p.kind !== "openbot-host" && p.id !== "hubbot" && (only === "all" || only.split(",").includes(p.id)));
const out: Array<Record<string, unknown>> = [];
let current: Record<string, unknown> = {};
const get = (id: number) => db.query("SELECT * FROM bot_schedules WHERE id = ?").get(id) as FollowupSlot;
const module = createScheduleFollowupModule({
  db, isReady: () => true,
  askHubBot: async (bot) => {
    const asked = performance.now();
    const stop = new AbortController();
    const timer = setTimeout(() => stop.abort(), 300_000);
    let data: { ok: boolean; items: unknown[]; error?: string };
    try {
      const res = await fetch(`${engine}/internal/schedule-followups`, {
        method: "POST", headers: { "Content-Type": "application/json", Authorization: `Bearer ${process.env.PROBE_TOKEN}` },
        body: JSON.stringify({ bot, config }), signal: stop.signal,
      });
      data = await res.json() as typeof data;
    } catch (error) {
      data = { ok: false, items: [], error: `no answer: ${error}` };
    } finally {
      clearTimeout(timer);
    }
    current = { seconds: Math.round((performance.now() - asked) / 1000), bot: bot.bot, now: bot.now, effort: config.reasoning_effort ?? null, reports: (bot.reports as unknown[]).length, ledger: (bot.ledger as unknown[]).length,
      input: process.env.PROBE_INPUT ? bot : undefined, answer: data.items, error: data.error ?? null, slots: [], closed_or_moved: [], briefing: [] };
    out.push(current);
    console.error(`${bot.bot} ${data.ok ? (data.items as unknown[]).length : data.error}`);
    return data.ok ? data.items : null;
  },
  listBots: () => bots.map((p) => ({ id: p.id, name: p.alias || p.id })),
  humanIds: () => peers.filter((p) => p.role === "human").map((p) => p.id),
  timeZone: () => zone,
  toUtc: resolveZonedWallClockOccurrence,
  redact: (text) => text,
  createSlot: (body) => {
    const now = new Date(Date.now()).toISOString();
    let taskId = (body.task_id as number | undefined) ?? null;
    if (taskId === null) {
      taskId = Number(db.run("INSERT INTO tasks (title, description, status, assignees_json, created_at, updated_at, auto_created) VALUES (?, '', 'queued', ?, ?, ?, 1)",
        [String(body.title), JSON.stringify([body.bot_id]), now, now]).lastInsertRowid);
    }
    const id = Number(db.run(
      `INSERT INTO bot_schedules (bot_id, theme, title, why, details, scheduled_at, duration_min, status, task_id, source, created_by, updated_by, created_at, updated_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, 'hubbot', 'hubbot', ?, ?)`,
      [body.bot_id, body.theme, body.title, body.why, body.details, body.scheduled_at, body.duration_min, taskId, FOLLOWUP_SOURCE, now, now] as never[]).lastInsertRowid);
    (current.slots as unknown[]).push({ title: body.title, at: new Date(String(body.scheduled_at)).toLocaleString("sv-SE", { timeZone: zone }), task_id: body.task_id ?? "new", why: body.why });
    return get(id);
  },
  updateSlot: (id, body) => {
    for (const key of ["scheduled_at", "status", "details", "why"]) if (body[key] !== undefined) db.run(`UPDATE bot_schedules SET ${key} = ? WHERE id = ?`, [body[key] as string, id]);
    (current.closed_or_moved as unknown[]).push({ id, ...body });
  },
  onSlotsChanged: () => {},
  queueBriefing: (item) => { (current.briefing as unknown[]).push({ title: item.title, summary: item.summary }); },
  hubBotId: "hubbot",
  settings: { intervalMs: 1, settleMs: 0 },
});
// Stop in time with what there is; a provider at its limit must not cost the whole run.
const budget = Number(process.env.PROBE_SECONDS ?? "240") * 1000;
// A look without an answer is tried again at once, as the hub would a few minutes later.
for (let i = 0; i < 80 && performance.now() - started < budget; i += 1) {
  db.run("UPDATE schedule_followup_cursors SET next_at = ''");
  if (!(await module.sweep()).checked) break;
}
console.log(JSON.stringify(out, null, 1));
