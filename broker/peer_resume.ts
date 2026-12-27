// Lets a restarted `peers connect` bot come back as the same bot.
//
// A temporary bot (kind `peer`, managed = 0) loses its row when it stops, so a
// restart used to create a new id: an empty chat room, and schedules and tasks
// left with a bot that no longer exists.
//
// A bot that asks for it gets a random resume key at registration. Coming back
// as the same id needs both that id and its key. A name is never enough, so two
// bots that share a name are never merged and nobody can take over a bot by
// calling themselves the same. Only a SHA-256 of the key is stored.

import { createHash, randomBytes, timingSafeEqual } from "node:crypto";
import type { Database } from "bun:sqlite";

export const RESUME_KEY_PREFIX = "ohb_rk_";
const RESUME_KEY_PATTERN = /^ohb_rk_[A-Za-z0-9_-]{43}$/;
const UNUSED_TTL_MS = 180 * 24 * 60 * 60_000;

/** What a person or the hub set on the bot, kept while it is stopped. */
const PROFILE_COLUMNS = [
  "alias", "alias_custom", "alias_history", "role", "registered_at", "notify_mode", "notify_muted", "muted",
  "voice_id", "voice_label", "voice_provider", "avatar_character", "avatar_shape", "avatar_color",
] as const;

export type PeerProfile = Partial<Record<(typeof PROFILE_COLUMNS)[number], string | number | null>>;

export interface PeerResumeModule {
  /** New key for `peerId`, replacing an earlier one. Returned in plain text once. */
  issue(peerId: string): string;
  /** The peer id when `id` and `key` belong together, else null. */
  verify(id: unknown, key: unknown): string | null;
  /** Keep the settings of a bot whose row is about to be removed. */
  remember(peerId: string): void;
  profile(peerId: string): PeerProfile;
  /** Put the kept settings, except the name, back on a re-created row. */
  restoreSettings(peerId: string): void;
  /** The bot was deleted on purpose: it may not come back with its old key. */
  forget(peerId: string): void;
}

export function createPeerResumeModule(deps: { db: Database; hubId: string; now?: () => Date }): PeerResumeModule {
  const { db, hubId } = deps;
  const now = deps.now ?? (() => new Date());

  db.run(`
    CREATE TABLE IF NOT EXISTS peer_resume_keys (
      hub_id TEXT NOT NULL DEFAULT 'default',
      peer_id TEXT NOT NULL,
      key_hash TEXT NOT NULL,
      profile_json TEXT NOT NULL DEFAULT '{}',
      created_at TEXT NOT NULL,
      last_used_at TEXT NOT NULL,
      PRIMARY KEY (hub_id, peer_id)
    )
  `);

  const digest = (value: string): Buffer => createHash("sha256").update(value, "utf8").digest();

  function issue(peerId: string): string {
    const at = now();
    db.query("DELETE FROM peer_resume_keys WHERE hub_id = ? AND last_used_at < ? AND peer_id NOT IN (SELECT id FROM peers)")
      .run(hubId, new Date(at.getTime() - UNUSED_TTL_MS).toISOString());
    const key = `${RESUME_KEY_PREFIX}${randomBytes(32).toString("base64url")}`;
    db.query(
      `INSERT OR REPLACE INTO peer_resume_keys (hub_id, peer_id, key_hash, profile_json, created_at, last_used_at)
       VALUES (?, ?, ?, '{}', ?, ?)`,
    ).run(hubId, peerId, digest(key).toString("hex"), at.toISOString(), at.toISOString());
    return key;
  }

  function verify(id: unknown, key: unknown): string | null {
    if (typeof id !== "string" || typeof key !== "string" || !RESUME_KEY_PATTERN.test(key)) return null;
    const row = db.query("SELECT peer_id, key_hash FROM peer_resume_keys WHERE hub_id = ? AND peer_id = ?")
      .get(hubId, id.trim()) as { peer_id: string; key_hash: string } | null;
    if (!row) return null;
    const expected = Buffer.from(row.key_hash, "hex");
    const actual = digest(key);
    if (expected.length !== actual.length || !timingSafeEqual(expected, actual)) return null;
    db.query("UPDATE peer_resume_keys SET last_used_at = ? WHERE hub_id = ? AND peer_id = ?")
      .run(now().toISOString(), hubId, row.peer_id);
    return row.peer_id;
  }

  function remember(peerId: string): void {
    const row = db.query(`SELECT ${PROFILE_COLUMNS.join(", ")} FROM peers WHERE id = ?`).get(peerId) as PeerProfile | null;
    if (!row) return;
    db.query("UPDATE peer_resume_keys SET profile_json = ?, last_used_at = ? WHERE hub_id = ? AND peer_id = ?")
      .run(JSON.stringify(row), now().toISOString(), hubId, peerId);
  }

  function profile(peerId: string): PeerProfile {
    const row = db.query("SELECT profile_json FROM peer_resume_keys WHERE hub_id = ? AND peer_id = ?")
      .get(hubId, peerId) as { profile_json: string } | null;
    try {
      const parsed = JSON.parse(row?.profile_json ?? "{}");
      return parsed && typeof parsed === "object" ? parsed as PeerProfile : {};
    } catch {
      return {};
    }
  }

  function restoreSettings(peerId: string): void {
    const saved = profile(peerId);
    const columns = PROFILE_COLUMNS.filter((column) => column !== "alias" && saved[column] !== undefined);
    if (!columns.length) return;
    db.query(`UPDATE peers SET ${columns.map((column) => `${column} = ?`).join(", ")} WHERE id = ?`)
      .run(...columns.map((column) => saved[column] ?? null), peerId);
  }

  function forget(peerId: string): void {
    db.query("DELETE FROM peer_resume_keys WHERE hub_id = ? AND peer_id = ?").run(hubId, peerId);
  }

  return { issue, verify, remember, profile, restoreSettings, forget };
}
