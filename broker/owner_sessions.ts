/**
 * Proof that the owner sits at this browser, for a hub with no sign-in in
 * front of it.
 *
 * The hub's own token is no such proof: bots and scripts hold it, and it buys
 * the web session (`ohb_sse`) as well as a token in a person's name. The
 * vault's admin key is one, since only the owner has it. Whoever unlocked the
 * vault with it gets this cookie, and what belongs to the owner alone, HubBot's
 * connected services, asks for it.
 *
 * The cookie is a random number; the hub keeps its hash. It ends after 30
 * days, when the person signs out, and for everyone when the admin key changes.
 *
 * Runtime dependencies are injected, so this module never imports the broker.
 * Licensed under AGPL-3.0 (see LICENSE).
 */

import type { Database } from "bun:sqlite";
import { createHash, randomBytes } from "node:crypto";

const OWNER_COOKIE = "ohb_owner";
const MAX_AGE_SEC = 30 * 86_400;

export interface OwnerSessionsDeps {
  db: Database;
  /** Stands for the admin key as it is now. Blank where there is none. */
  adminMark: () => string;
  now?: () => number;
}

const sha256 = (text: string) => createHash("sha256").update(text).digest("hex");

export function createOwnerSessions({ db, adminMark, now = Date.now }: OwnerSessionsDeps) {
  db.run(`
    CREATE TABLE IF NOT EXISTS hubbot_owner_sessions (
      hash TEXT PRIMARY KEY,
      admin_mark TEXT NOT NULL,
      until_ms INTEGER NOT NULL
    )
  `);
  const given = (cookies: string | null) => new RegExp(`(?:^|;\\s*)${OWNER_COOKIE}=([A-Za-z0-9_-]{43})(?:;|$)`).exec(cookies ?? "")?.[1] ?? "";
  const header = (value: string, maxAge: number, secure: boolean) =>
    `${OWNER_COOKIE}=${value}; HttpOnly; SameSite=Strict; Path=/; Max-Age=${maxAge}${secure ? "; Secure" : ""}`;
  return {
    /** `Set-Cookie` for a browser whose person just gave the admin key. */
    issue(secure: boolean): string {
      const secret = randomBytes(32).toString("base64url");
      db.run("DELETE FROM hubbot_owner_sessions WHERE until_ms <= ?", [now()]);
      db.run("INSERT INTO hubbot_owner_sessions (hash, admin_mark, until_ms) VALUES (?, ?, ?)", [sha256(secret), adminMark(), now() + MAX_AGE_SEC * 1_000]);
      return header(secret, MAX_AGE_SEC, secure);
    },
    holds(cookies: string | null): boolean {
      const secret = given(cookies);
      if (!secret) return false;
      const mark = adminMark();
      return mark !== "" && db.query("SELECT 1 FROM hubbot_owner_sessions WHERE hash = ? AND admin_mark = ? AND until_ms > ?").get(sha256(secret), mark, now()) !== null;
    },
    /** Ends this browser's session. Returns the `Set-Cookie` that removes the cookie. */
    end(cookies: string | null, secure: boolean): string {
      const secret = given(cookies);
      if (secret) db.run("DELETE FROM hubbot_owner_sessions WHERE hash = ?", [sha256(secret)]);
      return header("", 0, secure);
    },
  };
}
