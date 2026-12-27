/**
 * What would HubBot tell the person about questions already asked? Works on a
 * throwaway copy of the hub DB, asks the running engine once and prints the
 * message. It posts nothing and writes nothing to the hub.
 *
 *   HUB_TOKEN=... bun scripts/hubbot_owed_dry_run.ts <repo> <peers.db> <question id>...
 */
import { Database } from "bun:sqlite";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const [repo, source, ...ids] = process.argv.slice(2);
if (!repo || !source || ids.length === 0 || !ids.every((id) => /^\d+$/.test(id))) throw new Error("usage: <repo> <peers.db> <question id>...");
const { createOwedAnswers, ensureOwedAnswersSchema } = await import(resolve(repo, "broker/owed_answers.ts"));
const { readRequestThread } = await import(resolve(repo, "broker/hubbot_request_thread.ts"));

const dir = mkdtempSync(join(tmpdir(), "owed-dry-run-"));
try {
  const live = new Database(source, { readonly: true });
  live.run("PRAGMA busy_timeout = 5000");
  live.run("VACUUM INTO ?", [join(dir, "copy.db")]);
  live.close();
  const db = new Database(join(dir, "copy.db"));
  ensureOwedAnswersSchema(db);
  db.run("UPDATE messages SET person_waits = NULL");
  db.run(`UPDATE messages SET person_waits = 1 WHERE id IN (${ids.join(",")}) AND from_id = 'hubbot'`);
  const peer = (id: string) => db.query("SELECT role, alias FROM peers WHERE id = ?").get(id) as { role: string | null; alias: string | null } | null;
  const isHuman = (id: string) => id === "dashboard" || (peer(id)?.role ?? "").toLowerCase() === "human";
  const peerLabel = (id: string) => peer(id)?.alias || id;
  const isNoise = (_from: string, text: string) => text.startsWith("🔎 실행 전 확인");
  const engine = process.env.HUBBOT_RUST_URL ?? "http://127.0.0.1:7898";
  const owed = createOwedAnswers({
    db, isReady: () => true, isHuman, peerLabel, isNoise,
    askHubBot: async (look: unknown) => {
      const response = await fetch(`${engine}/internal/owed-answers`, {
        method: "POST", headers: { "Content-Type": "application/json", Authorization: `Bearer ${process.env.HUB_TOKEN ?? ""}` },
        body: JSON.stringify({ look, config: JSON.parse((db.query("SELECT value FROM hub_settings WHERE key = 'hubbot_config'").get() as { value: string } | null)?.value ?? "null") ?? undefined }), signal: AbortSignal.timeout(120_000),
      });
      const data = await response.json() as Record<string, any>;
      console.log(JSON.stringify({ status: response.status, ok: data.ok, busy: data.busy, questions: data.questions, error: data.error }));
      return data.busy ? "busy" : data.ok ? data : null;
    },
    isRoomOpen: () => true, isAnswering: () => false,
    requestStart: (roomId: string, before: number) =>
      readRequestThread({ db, hubBotId: "hubbot", isHuman, peerLabel, isNoise }, { roomId, beforeMessageId: before })?.asks.find((ask: any) => ask.current)?.id ?? null,
    redact: (text: string) => text, timeZone: () => process.env.TIME_ZONE ?? "Asia/Seoul",
    post: (roomId: string, text: string, ring: boolean) => console.log(`[would post in ${roomId}, ring=${ring}]\n${text}`),
    hubBotId: "hubbot",
    settings: { tickMs: 1, settleMs: 0, holdMs: 0, silentMs: 2 * 60 * 60_000, retryMs: 0 },
  });
  await owed.sweep();
  db.close();
} finally {
  rmSync(dir, { recursive: true, force: true });
}
