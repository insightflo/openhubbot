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
  /**
   * Revoke the peer's active tokens that carry exactly `label`. Used before
   * re-issuing an auto token (label `register-bootstrap`) so a peer never
   * accumulates more than one active auto-issued token. Tokens with any other
   * label (operator-minted, `cloud-bootstrap`, ...) are left alone.
   */
  revokeByLabel(peerId: string, label: string): number;
  /**
   * Revoke active tokens for `peerId` + `label` that were never used
   * (`last_used_at IS NULL`). Used during safe pairing reissue so an orphaned
   * token from a mid-flight network drop is cleaned up without disrupting a
   * live in-use token.
   */
  revokeUnusedByLabel(peerId: string, label: string): number;
  /** Most recent `last_used_at` among active tokens for `peerId`, or null. */
  latestUsedAt(peerId: string): string | null;
  /**
   * True only when `candidate` is a well-formed peer token whose row on this
   * hub exists and was revoked. Unknown or random tokens return false, so the
   * gate can tell a revoked bot to stop without becoming an oracle for
   * arbitrary strings (they still get the generic 401).
   */
  isRevokedToken(candidate: string): boolean;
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

  function revokeByLabel(peerId: string, label: string): number {
    const result = db.query(
      "UPDATE peer_api_tokens SET revoked_at = ? WHERE hub_id = ? AND peer_id = ? AND label = ? AND revoked_at IS NULL",
    ).run(now().toISOString(), hubId, peerId, label);
    return result.changes;
  }

  function revokeUnusedByLabel(peerId: string, label: string): number {
    const result = db.query(
      "UPDATE peer_api_tokens SET revoked_at = ? WHERE hub_id = ? AND peer_id = ? AND label = ? AND last_used_at IS NULL AND revoked_at IS NULL",
    ).run(now().toISOString(), hubId, peerId, label);
    return result.changes;
  }

  function latestUsedAt(peerId: string): string | null {
    const row = db.query(
      "SELECT MAX(last_used_at) AS latest FROM peer_api_tokens WHERE hub_id = ? AND peer_id = ? AND revoked_at IS NULL AND last_used_at IS NOT NULL",
    ).get(hubId, peerId) as { latest: string | null } | null;
    return row?.latest ?? null;
  }

  function isRevokedToken(candidate: string): boolean {
    const token = String(candidate ?? "").trim();
    if (!looksLikePeerToken(token)) return false;
    const hash = sha256Hex(token);
    const row = db.query(
      "SELECT token_hash FROM peer_api_tokens WHERE hub_id = ? AND token_hash = ? AND revoked_at IS NOT NULL",
    ).get(hubId, hash) as { token_hash: string } | null;
    if (!row) return false;
    const expected = Buffer.from(row.token_hash, "hex");
    const actual = Buffer.from(hash, "hex");
    return expected.length === actual.length && timingSafeEqual(expected, actual);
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

  return { issue, list, revoke, revokeAllForPeer, revokeByLabel, revokeUnusedByLabel, latestUsedAt, isRevokedToken, authenticate, looksLikePeerToken };
}

// ---------------------------------------------------------------------------
// Peer-token route allowlist (fail closed)
// ---------------------------------------------------------------------------
//
// The broker auth gate calls `isPeerTokenAllowedRoute` once, right after it
// resolves a peer-token caller. Anything not listed here answers
// `403 peer_token_forbidden` for every peer token, including routes added in
// the future: a new operator endpoint is safe by default and a new bot
// endpoint has to be added here on purpose. The hub token
// (CLAUDE_PEERS_HUB_TOKEN) never reaches this function.
//
// `path` must be the same string the router matches against (the broker's
// `path` after the `/dashboard`, `/board` and peer-direct alias rewrites), so
// the gate and the router can never disagree about which route a request hits.
// On top of that, any path that is not in canonical form is refused outright:
// doubled or trailing slashes, dot segments, backslashes, NUL, and
// percent-encoded `.`, `/` or `\`. Legitimate clients (Go `peers` CLI,
// peers_client.py, service_bridge.py, bridge.py) only send canonical paths and
// only percent-encode characters such as `:` inside ids.
//
// Each entry was checked against a real caller in the repo:
//   Go CLI      internal/hub/client.go, internal/hub/client_tasks.go, internal/connect/*.go
//   Python      peers_client.py, service_bridge.py, bridge.py
//   Services    services/livekit-stt-worker/worker.py (voice worker),
//               scripts/github_auto_issue.py (issue-manager defect sync),
//               scripts/*_wake_watchdog.py (/list-peers, /api/snapshot)
//   Guide       HUB_PEER_DIRECT_ROUTES / buildHubOnboardingGuide (advertised to bots)
// HubBot (services/hubbot-rust) authenticates with CLAUDE_PEERS_HUB_TOKEN, so
// none of its `/api/hubbot/*` routes are listed.
//
// Deliberately NOT allowed (operator / human only), among others:
//   /api/auth-token, /api/peers/:id/tokens*, /api/peers/:id/cloud-bootstrap,
//   POST /api/peers (can create role=human peers), PATCH /api/peers/:id (can set
//   role=human), DELETE /api/peers/:id, /api/peers/deleted*, /api/peers/:id/
//   {wake,avatar,test,inspector,update,reconnect}, DELETE rooms/tasks/schedules/
//   messages/shared-states, /api/rooms/hidden, /api/rooms/hide-completed,
//   /api/settings, /api/topic-colors, /api/vault/* admin, /api/hubbot/* (except
//   defect sync), /api/voice/{config,token,call/token,test,tts/test,transcribe},
//   /api/voice/proposals/:id/decide, /api/telephony/*, /api/push/*,
//   /api/system/update, /api/hosts/:id/cli-bots, /api/schedule-series*,
//   /api/schedules/wakeup-sweep, /api/inbox (CEO inbox), /api/devices/*.
//
// Approval decisions: `POST /api/approvals/:id/decide` is allowed only for a
// peer whose live role is `human` (a person holding their own peer token); bot
// peer tokens are refused here and again by `isBotPeerTokenCaller` in the
// handler. Every other operator route above stays closed to human-role peer
// tokens too: they are for the hub token only. If a web/mobile client ever
// signs in with a human peer token, widen this deliberately, route by route.

type RouteRule = readonly [method: string, pattern: RegExp];

// One path segment: an id as clients send it (percent-encoded `:` etc. is fine;
// canonical-form checks below already rejected `.`/`..` and encoded slashes).
const SEG = "[^/]+";
const exact = (p: string) => new RegExp(`^${p.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}$`);
const pattern = (p: string) => new RegExp(`^${p.replaceAll(":id", SEG)}$`);

const PEER_TOKEN_ALLOWED_ROUTES: readonly RouteRule[] = [
  // Liveness / discovery / realtime
  ["GET", exact("/events")],
  ["GET", exact("/api/stream")],
  ["GET", exact("/api/snapshot")],
  ["GET", exact("/api/version")],
  ["GET", exact("/api/guide")],
  ["GET", exact("/api/guide/issue-manager")],
  ["GET", exact("/api/bundle/manifest")],
  ["GET", pattern("/api/bundle/:id")],
  ["*", exact("/mcp")],
  // Mint the read-only `ohb_sse` cookie for the caller's own identity. The
  // handler accepts only a Bearer credential (never a cookie); DELETE needs no
  // credential and bypasses this gate in broker.remote-hub.ts.
  ["POST", exact("/api/auth/session")],
  // Legacy JSON-RPC style bot endpoints (Go CLI, peers_client.py, bridges)
  ...[
    "/register", "/heartbeat", "/activity", "/unregister", "/set-summary", "/set-alias",
    "/list-peers", "/send-message", "/poll-messages", "/mark-message-delivered",
    "/list-tasks", "/create-task", "/update-task",
    "/record-shared-state", "/list-shared-states",
    "/list-rooms", "/list-room-messages", "/create-room", "/update-room",
  ].map((p) => ["POST", exact(p)] as const),
  // Peers
  ["GET", exact("/api/peers")],
  ["POST", pattern("/api/peers/:id/interrupt")],
  // Messages
  ["GET", exact("/api/messages")],
  ["POST", exact("/api/messages")],
  ["POST", exact("/api/messages/read")],
  ["POST", exact("/api/ack-messages")],
  ["POST", exact("/api/proactive")],
  // Phase 0-B download-free cloud polling & idempotent reply (peer-bound)
  ["POST", exact("/api/pairing/poll")],
  ["POST", exact("/api/pairing/respond")],
  // Attachments (router path is `/attachments` after the `/api` prefix is stripped)
  ["POST", exact("/attachments")],
  ["GET", pattern("/attachments/:id")],
  // Rooms (PATCH /api/rooms/:id is the same handler as POST /update-room)
  ["GET", exact("/api/rooms")],
  ["POST", exact("/api/rooms")],
  ["PATCH", pattern("/api/rooms/:id")],
  ["GET", pattern("/api/rooms/:id/messages")],
  // Tasks (PATCH /api/tasks/:id mirrors POST /update-task)
  ["GET", exact("/api/tasks")],
  ["POST", exact("/api/tasks")],
  ["POST", exact("/api/tasks/split-from-room")],
  ["GET", /^\/api\/tasks\/\d+$/],
  ["PATCH", /^\/api\/tasks\/\d+$/],
  ["POST", /^\/api\/tasks\/\d+\/followup$/],
  // Schedules (advertised: GET/POST /schedules, PATCH /schedules/:id)
  ["GET", exact("/api/schedules")],
  ["POST", exact("/api/schedules")],
  ["GET", /^\/api\/schedules\/\d+$/],
  ["PATCH", /^\/api\/schedules\/\d+$/],
  // Shared-state ledger (advertised: GET/POST /shared-states)
  ["GET", exact("/api/shared-states")],
  ["POST", exact("/api/shared-states")],
  // Approvals: request / read / cancel own request. Decide is role-gated below.
  ["GET", exact("/api/approvals")],
  ["POST", exact("/api/approvals")],
  ["GET", /^\/api\/approvals\/\d+$/],
  ["POST", /^\/api\/approvals\/\d+\/cancel$/],
  // A review by a bot the owner named (broker/github_reviewer.ts checks that)
  ["POST", exact("/api/github-reviewer/approve")],
  // Vault bot-key routes (still require X-Vault-Bot-Key inside the handler)
  ["POST", exact("/api/vault/proxy-fetch")],
  ["POST", exact("/api/vault/lease-request")],
  ["POST", exact("/api/vault/lease/redeem")],
  // Voice STT worker (services/livekit-stt-worker)
  ["POST", exact("/api/voice/worker-heartbeat")],
  ["POST", exact("/api/voice/transcripts")],
  ["POST", exact("/api/voice/tts")],
  // Issue-manager defect sync (scripts/github_auto_issue.py)
  ["GET", exact("/api/hubbot/defects")],
  ["PATCH", /^\/api\/hubbot\/defects\/\d+$/],
];

const HUMAN_PEER_ALLOWED_ROUTES: readonly RouteRule[] = [
  ["POST", /^\/api\/approvals\/\d+\/decide$/],
];

/**
 * True when `path` is in the canonical form legitimate clients send. Anything
 * else (`//x`, `x/`, `/./`, `/../`, `\`, NUL, `%2e`, `%2f`, `%5c`, `%00`) is
 * refused before matching, so encoding tricks cannot reach a different route.
 */
export function isCanonicalRoutePath(path: string): boolean {
  if (typeof path !== "string" || !path.startsWith("/")) return false;
  if (path.length > 1 && path.endsWith("/")) return false;
  if (path.includes("//") || path.includes("\\") || path.includes("\0")) return false;
  if (/%(?:2e|2f|5c|00)/i.test(path)) return false;
  return !path.split("/").some((segment) => segment === "." || segment === "..");
}

const matches = (rules: readonly RouteRule[], method: string, path: string): boolean =>
  rules.some(([m, re]) => (m === "*" || m === method) && re.test(path));

/**
 * Fail-closed allowlist for requests authenticated with a per-peer token.
 *
 * @param method HTTP method; HEAD is treated as GET.
 * @param path   The router's normalized path (see header comment).
 * @param role   The caller's live peer role; only `human` unlocks approval decisions.
 * @returns true only for routes listed above. Unknown routes return false.
 */
export function isPeerTokenAllowedRoute(method: string, path: string, role = ""): boolean {
  const m = String(method ?? "").toUpperCase() === "HEAD" ? "GET" : String(method ?? "").toUpperCase();
  if (!isCanonicalRoutePath(path)) return false;
  if (matches(PEER_TOKEN_ALLOWED_ROUTES, m, path)) return true;
  return String(role ?? "").toLowerCase() === "human" && matches(HUMAN_PEER_ALLOWED_ROUTES, m, path);
}
