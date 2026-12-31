// Every approval of the last days next to what the hub would have held it
// against at that moment: requests still open, and the three likeliest of
// those answered within a day before.
import { Database } from "bun:sqlite";
import { alike, comparable, factsOf, type Row } from "../broker/approval_merge";

const [path, since] = process.argv.slice(2);
const db = new Database(path, { readonly: true });
const secret = /(sk-|hf_|ghp_|xox|AIza|eyJ)[A-Za-z0-9_\-.]{8,}|[A-Za-z0-9_-]{40,}/g;
const redact = (text: string) => text.replace(secret, "[masked]");
const rows = db.query("SELECT * FROM human_approvals ORDER BY id").all() as Row[];
const answered = (row: Row) => ["approved", "rejected"].includes(row.status);
const words = (row: Row) => `${row.title} ${row.summary}`;
const cases = rows.filter((row) => row.created_at >= since).flatMap((row) => {
  const dayBefore = new Date(Date.parse(row.created_at) - 24 * 3_600_000).toISOString();
  const earlier = rows.filter((other) => other.id < row.id && other.target_human_id === row.target_human_id);
  const open = earlier.filter((other) => !other.decided_at || other.decided_at >= row.created_at)
    .filter((other) => other.created_at > dayBefore || other.status === "pending").slice(-8).reverse()
    .map((other): Row => ({ ...other, status: "pending", decided_at: null }));
  const settled = earlier.filter((other) => answered(other) && other.decided_at && other.decided_at > dayBefore && other.decided_at < row.created_at)
    .map((other) => ({ other, score: alike(words(row), words(other)) })).filter(({ score }) => score >= 0.2)
    .sort((a, b) => b.score - a.score).map(({ other }) => other);
  const others = [...open.filter((other) => comparable(row, other)), ...settled.filter((other) => comparable(row, other)).slice(0, 3)];
  const fresh: Row = { ...row, status: "pending", decided_at: null };
  return others.length ? [{ new: factsOf(fresh, redact), others: others.map((other) => factsOf(other, redact)), kept_apart: open.length + settled.length - others.length }] : [];
});
console.log(JSON.stringify(cases));
