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
import { createOrgCases, type CaseResult, type Round } from "../broker/org_cases";
import { createOrgCorrections, ensureOrgCorrectionsSchema } from "../broker/org_corrections";
import { createOrgReviewModule, ensureOrgReviewSchema } from "../broker/org_review";

const [path, engine, configPath, zone, at, variant, outPath] = process.argv.slice(2) as string[] as [string, string, string, string, string, "T" | "B" | "N" | "F" | "H", string];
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
if (variant === "T") {
  const looks: Array<Record<string, any>> = [];
  let current: Record<string, any> = {};
  let order = 0;
  const fixed = (act: string, detail: Record<string, unknown>) => { current.corrections.push({ act, ...detail }); return true; };
  const corrections = createOrgCorrections({
    db, mayAct: () => true, listBots, isHuman, peerLabel: (id) => label.get(id) ?? id, hubBotId: HUB,
    closeTask: (id, status, note) => fixed("close_task", { task: id, status, note }), setSlot: (id, patch) => fixed("resume_slot", { slot: id, ...patch }),
    bookSlot: (slot) => { fixed("book_check", slot); return 9_000_000; }, moveTask: (id, from, to, note) => fixed("reassign", { task: id, from, to: label.get(to), note }),
    reconnect: (id) => fixed("reconnect", { bot: label.get(id) }), sendToBot: (botId, text) => { current.sent.push({ to: label.get(botId), text }); return 8_000_000; },
  });
  const review = createOrgReviewModule({
    db, corrections, listBots, isHuman, isReady: () => true,
    askHubBot: async (look) => {
      const from = realNow();
      const data = await call<{ ok: boolean; cases: any[]; input_tokens?: number; output_tokens?: number; error?: string }>("org-review", { look, config }, 300_000);
      current = { seconds: Math.round((realNow() - from) / 1000), ok: data?.ok ?? false, error: data?.error ?? null, input: data?.input_tokens ?? 0, output: data?.output_tokens ?? 0,
        cases: (look.cases as any[]).map((item) => ({ key: item.key, title: item.title, seen: item.seen, answer: data?.cases?.find((row) => row.key === item.key) ?? null })), sent: [], briefing: [], incidents: [], corrections: [] };
      looks.push(current);
      return data?.ok ? { cases: data.cases, inputTokens: data.input_tokens ?? null, outputTokens: data.output_tokens ?? null } : null;
    },
    mayGoAhead: async (what, text) => { order += 1; return (await call<{ clear?: boolean }>("order-check", { what, text, config: { ...config, confirm_before_action: true, action_autonomy: "operator" } }, 90_000))?.clear ?? null; },
    peerLabel: (id) => id === HUB ? "허브봇" : label.get(id) ?? id, isNoise: () => false, timeZone: () => zone, redact: (text) => text,
    sendToBot: (botId, text) => { current.sent.push({ to: label.get(botId), text }); return 9_000_000 + looks.length * 10 + current.sent.length; },
    queueBriefing: (item) => { current.briefing.push(item); }, setIncident: (target, detail, open) => { current.incidents.push({ target, detail, open }); },
    nextBriefingAt: () => null, reportRoomIds: () => (db.query("SELECT report_room_id AS id FROM hubbot_routines WHERE report_room_id != ''").all() as Array<{ id: string }>).map((row) => row.id),
    hubBotId: HUB, settings: { tickMs: 1, gapMs: 0, stalledMs: 2 * 3_600_000 },
  });
  out.signals = review.due(review.collect(base), base).map((item) => item.signal.key);
  for (let i = 0; i < 12; i += 1) if (!(await review.sweep()).checked) break;
  Object.assign(out, { looks, order_checks: order, input: looks.reduce((sum, look) => sum + look.input, 0), output: looks.reduce((sum, look) => sum + look.output, 0) });
} else {
  const cases = createOrgCases({
    db, listBots, isHuman, peerLabel: (id) => label.get(id) ?? id, redact: (text) => text, timeZone: () => zone, now: () => base, hubBotId: HUB,
    ask: async (messages, tools): Promise<Round> => {
      const send = () => call<any>("case-round", { messages, tools, config }, 300_000);
      const data = await send().then((first) => first?.ok ? first : send());
      return { ok: data?.ok ?? false, text: data?.text ?? "", toolCalls: data?.tool_calls ?? [], input: data?.input_tokens ?? 0, cached: data?.cached_tokens ?? 0, output: data?.output_tokens ?? 0, error: data?.error ?? (data ? null : "no answer") };
    },
  });
  const view = cases.board();
  const earlier: CaseResult[] = process.env.PROBE_BEFORE ? JSON.parse(await Bun.file(process.env.PROBE_BEFORE).text()).results : [];
  const wasAt = process.env.PROBE_BEFORE ? JSON.parse(await Bun.file(process.env.PROBE_BEFORE).text()).at : "";
  const noted = (key: string): string | undefined => {
    const last = earlier.find((row) => row.key === key)?.conclusion;
    return last ? [`본 때: ${new Date(Date.parse(wasAt) + 9 * 3_600_000).toISOString().slice(5, 16).replace("T", " ")}`, `판단: ${last.verdict}. ${last.cause}`, `하기로 한 일: ${last.act}${last.bot_id ? ` (${label.get(last.bot_id) ?? last.bot_id})` : ""}${last.message ? ` “${last.message}”` : ""}. 실제로 했는지는 기록에서 확인할 것`,
      `끝난 기준: ${last.done_when}`, `찾아본 것: ${last.checked}`, last.missing ? `아직 모르는 것: ${last.missing}` : ""].filter(Boolean).join("\n") : undefined;
  };
  // B and N look at the same picks, so that only the way of reading differs.
  const picksPath = process.env.PROBE_PICKS_FILE;
  const today = variant === "H" ? JSON.parse(await Bun.file(process.env.PROBE_T_FILE!).text()) as { signals: string[]; looks: Array<{ cases: Array<{ key: string; answer: Record<string, any> | null }> }> } : null;
  // A case may be read in more than one look: the last answer stands.
  const found = [...new Map((today?.looks ?? []).flatMap((look) => look.cases).filter((item) => item.answer).map((item) => [item.key, item])).values()].filter((item) => item.answer?.verdict === "problem")
    // Asking a bot to tidy its own old notes harms nothing, so it needs no second look.
    .filter((item) => !item.key.startsWith("ledger:"))
    .map((item) => ({ key: item.key, what: `한 번 훑어본 허브봇의 짐작: ${item.answer!.summary} (하려는 일: ${item.answer!.act}). 짐작이 맞는지, 그 일이 맞는 방법인지 확인`, from: "today" }));
  const rest = today ? await cases.pick(4, view, new Set(today.looks.flatMap((look) => look.cases.map((item) => item.key)))) : null;
  const picked = rest ? { ...rest, open: [...found, ...rest.open.map((item) => ({ ...item, from: "board" }))] } : variant === "F" ? { open: (process.env.PROBE_KEYS ?? "").split(",").filter((key) => view.lines.some((row) => row.key === key)).map((key) => ({ key, what: "맡은 일을 이어서 봅니다. 끝난 기준이 이루어졌는지, 아니면 다음에 무엇을 할지" })), use: { input: 0, cached: 0, output: 0 } } : picksPath && await Bun.file(picksPath).exists() ? JSON.parse(await Bun.file(picksPath).text()) : await cases.pick(PICKS, view);
  if (picksPath && variant !== "F" && variant !== "H") await Bun.write(picksPath, JSON.stringify(picked));
  const results: CaseResult[] = [];
  for (const item of picked.open) {
    const from = realNow();
    const result = await cases.investigate(item, { tools: variant !== "B", bots: view.bots, before: noted(item.key) });
    results.push(result);
    console.error(at, variant, item.key, result.conclusion?.verdict ?? result.error, `${result.rounds}r ${Math.round((realNow() - from) / 1000)}s`);
  }
  Object.assign(out, { board: view.lines, bots: view.bots, picked, results,
    input: picked.use.input + results.reduce((sum, row) => sum + row.input, 0), cached: picked.use.cached + results.reduce((sum, row) => sum + row.cached, 0), output: picked.use.output + results.reduce((sum, row) => sum + row.output, 0) });
}
out.seconds = Math.round((realNow() - started) / 1000);
await Bun.write(outPath, JSON.stringify(out, null, 1));
console.error("done", at, variant, `${out.seconds}s`);
