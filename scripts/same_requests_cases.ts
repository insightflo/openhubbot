// Every approval of the last days next to the ones raised up to a day before it.
import { Database } from "bun:sqlite";
import { comparable, factsOf, type Row } from "../broker/approval_merge";

const [path, since] = process.argv.slice(2);
const db = new Database(path, { readonly: true });
const secret = /(sk-|hf_|ghp_|xox|AIza|eyJ)[A-Za-z0-9_\-.]{8,}|[A-Za-z0-9_-]{40,}/g;
const redact = (text: string) => text.replace(secret, "[masked]");
const rows = db.query("SELECT * FROM human_approvals WHERE created_at >= ? ORDER BY id").all(since) as Row[];
const cases = rows.flatMap((row) => {
  const from = new Date(Date.parse(row.created_at) - 24 * 3_600_000).toISOString();
  const before = rows.filter((other) => other.id < row.id && other.created_at > from).slice(-8).reverse();
  const others = before.filter((other) => comparable(row, other));
  // An answer that came after the newer request was raised is not known yet then.
  const asOf = (other: Row): Row => ["approved", "rejected"].includes(other.status) && other.decided_at && other.decided_at < row.created_at
    ? other : { ...other, status: "pending", decided_at: null };
  return others.length ? [{ new: factsOf(asOf(row), redact), others: others.map((other) => factsOf(asOf(other), redact)), kept_apart: before.length - others.length }] : [];
});
console.log(JSON.stringify(cases));
