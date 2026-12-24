// Per-peer API tokens.
//
// The hub historically had one shared credential (CLAUDE_PEERS_HUB_TOKEN) that
// the dashboard, phones and every bot all presented. Anyone holding it could do
// anything a human operator can, including deciding human-only approval cards
// (the "human only" check trusted a self-declared `decided_by`/`X-Peers-Id`).
//
// A peer token is bound to one peer row. It is accepted wherever the hub token
// is accepted for ordinary bot traffic, but the broker resolves who is calling
// from the token itself, so human-only actions can refuse a bot even if the
// request claims to come from the dashboard. Only a SHA-256 of each token is
// stored; the plaintext is returned once, at creation.

import { createHash, randomBytes, timingSafeEqual } from "node:crypto";
import type { Database } from "bun:sqlite";

export const PEER_TOKEN_PREFIX = "ohb_pt_";
const PEER_TOKEN_PATTERN = /^ohb_pt_[A-Za-z0-9_-]{43}$/;
const LAST_USED_WRITE_INTERVAL_MS = 60_000;

export type PeerTokenCaller =
  | { kind: "hub" }
  | { kind: "peer"; peerId: string; tokenId: number; role: string };

export interface PeerTokenPublic {
  id: number;
  peer_id: string;
  label: string;
  token_prefix: string;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
}

interface PeerTokenRow extends PeerTokenPublic {
  hub_id: string;
  token_hash: string;
}

export interface PeerTokensModule {
  /** Mint a token for `peerId`. Returns the plaintext once. */
  issue(peerId: string, label: string): { token: string; record: PeerTokenPublic };
  list(peerId: string): PeerTokenPublic[];
  revoke(peerId: string, tokenId: number): boolean;
  /** Revoke every active token of a peer (e.g. when the peer is deleted). */
  revokeAllForPeer(peerId: string): number;
  /** Resolve an active peer token to its caller, or null. */
  authenticate(candidate: string): Extract<PeerTokenCaller, { kind: "peer" }> | null;
  looksLikePeerToken(candidate: string): boolean;
}

export function createPeerTokensModule(deps: {
  db: Database;
  hubId: string;
  /** Live role lookup so a role change applies to existing tokens at once. */
  getPeerRole: (peerId: string) => string | null;
  now?: () => Date;
}): PeerTokensModule {
  const { db, hubId, getPeerRole } = deps;
  const now = deps.now ?? (() => new Date());
  const lastUsedWrites = new Map<number, number>();

  db.run(`
    CREATE TABLE IF NOT EXISTS peer_api_tokens (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      hub_id TEXT NOT NULL DEFAULT 'default',
      peer_id TEXT NOT NULL,
      label TEXT NOT NULL,
      token_prefix TEXT NOT NULL,
      token_hash TEXT NOT NULL UNIQUE,
      created_at TEXT NOT NULL,
      last_used_at TEXT,
      revoked_at TEXT
    )
  `);
  db.run("CREATE INDEX IF NOT EXISTS idx_peer_api_tokens_peer ON peer_api_tokens(hub_id, peer_id, id DESC)");

  const sha256Hex = (value: string): string => createHash("sha256").update(value, "utf8").digest("hex");

  const toPublic = (row: PeerTokenRow): PeerTokenPublic => ({
    id: row.id,
    peer_id: row.peer_id,
    label: row.label,
    token_prefix: row.token_prefix,
    created_at: row.created_at,
    last_used_at: row.last_used_at,
    revoked_at: row.revoked_at,
  });

  function looksLikePeerToken(candidate: string): boolean {
    return PEER_TOKEN_PATTERN.test(candidate);
  }

  function issue(peerId: string, label: string) {
    const token = `${PEER_TOKEN_PREFIX}${randomBytes(32).toString("base64url")}`;
    const createdAt = now().toISOString();
    const cleanLabel = String(label ?? "").replace(/[\r\n\t]/g, " ").trim().slice(0, 80) || "default";
    const result = db.query(
      `INSERT INTO peer_api_tokens (hub_id, peer_id, label, token_prefix, token_hash, created_at)
       VALUES (?, ?, ?, ?, ?, ?)`,
    ).run(hubId, peerId, cleanLabel, token.slice(0, PEER_TOKEN_PREFIX.length + 6), sha256Hex(token), createdAt);
    const row = db.query("SELECT * FROM peer_api_tokens WHERE id = ?").get(Number(result.lastInsertRowid)) as PeerTokenRow;
    return { token, record: toPublic(row) };
  }

  function list(peerId: string): PeerTokenPublic[] {
    const rows = db.query(
      "SELECT * FROM peer_api_tokens WHERE hub_id = ? AND peer_id = ? ORDER BY id DESC LIMIT 200",
    ).all(hubId, peerId) as PeerTokenRow[];
    return rows.map(toPublic);
  }

  function revoke(peerId: string, tokenId: number): boolean {
    const result = db.query(
      "UPDATE peer_api_tokens SET revoked_at = ? WHERE hub_id = ? AND peer_id = ? AND id = ? AND revoked_at IS NULL",
    ).run(now().toISOString(), hubId, peerId, tokenId);
    return result.changes > 0;
  }

  function revokeAllForPeer(peerId: string): number {
    const result = db.query(
      "UPDATE peer_api_tokens SET revoked_at = ? WHERE hub_id = ? AND peer_id = ? AND revoked_at IS NULL",
    ).run(now().toISOString(), hubId, peerId);
    return result.changes;
  }

  function authenticate(candidate: string) {
    const token = String(candidate ?? "").trim();
    if (!looksLikePeerToken(token)) return null;
    const hash = sha256Hex(token);
    const row = db.query(
      "SELECT * FROM peer_api_tokens WHERE hub_id = ? AND token_hash = ? AND revoked_at IS NULL",
    ).get(hubId, hash) as PeerTokenRow | null;
    if (!row) return null;
    // Defence in depth: the lookup is by hash, but compare again in constant time.
    const expected = Buffer.from(row.token_hash, "hex");
    const actual = Buffer.from(hash, "hex");
    if (expected.length !== actual.length || !timingSafeEqual(expected, actual)) return null;
    // A deleted peer's tokens stop working even before they are revoked.
    const role = getPeerRole(row.peer_id);
    if (role === null) return null;
    const nowMs = now().getTime();
    const lastWrite = lastUsedWrites.get(row.id) ?? 0;
    if (nowMs - lastWrite >= LAST_USED_WRITE_INTERVAL_MS) {
      lastUsedWrites.set(row.id, nowMs);
      db.query("UPDATE peer_api_tokens SET last_used_at = ? WHERE id = ?").run(new Date(nowMs).toISOString(), row.id);
    }
    return { kind: "peer" as const, peerId: row.peer_id, tokenId: row.id, role: role.toLowerCase() };
  }

  return { issue, list, revoke, revokeAllForPeer, authenticate, looksLikePeerToken };
}
