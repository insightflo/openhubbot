// Test preload: makes `db.run().changes` count the rows triggers wrote as well,
// the way Bun before 1.4 does (it subtracts sqlite3_total_changes).
import { Database } from "bun:sqlite";

const run = Database.prototype.run;
const total = (db: Database): number => (db.query("SELECT total_changes() AS n").get() as { n: number }).n;

Database.prototype.run = function (this: Database, ...args: Parameters<typeof run>) {
  const before = total(this);
  const result = run.apply(this, args);
  return { ...result, changes: total(this) - before };
} as typeof run;
