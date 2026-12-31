// Clean-room Phase 0-B hardened pairing bootstrap & download-free cloud polling.
//
// Builds directly on OpenHubBot's existing primitives:
//   - broker/peer_tokens.ts (scoped `ohb_pt_` tokens, SHA-256 hash at rest,
//     per-peer revocation, unused-token cleanup, `isRevokedToken`)
//   - broker.remote-hub.ts (`BOOTSTRAP_TTL_MS`, `handlePollMessages`,
//     `handleSendMessage`, `markMessagesDeliveredByIds`)
//
// Security & operational invariants:
//   1. GET/HEAD `/pairing/:code` is STRICTLY read-only (never consumes the code,
//      never mints a token) so link previewers, unfurlers, and crawlers cannot
//      prematurely burn a code or capture credentials.
//   2. Token exchange happens ONLY via `POST /api/pairing/claim` with the
//      pairing code in the JSON body (never URL path/query), stored as a
//      SHA-256 hash only in SQLite (`hub_id`-scoped), consumed atomically in an
//      immediate transaction.
//   3. Plaintext tokens are returned once on claim and never re-emitted. Safe
//      operator reissue atomically revokes prior unclaimed codes and unused
//      (`last_used_at IS NULL`) `pairing-bootstrap` tokens; replacing a recently
//      active peer requires explicit `reconnect: true`.
//   4. Download-free `POST /api/pairing/poll` is quiet-on-empty (`idle: true`,
//      peek-first by default) and updates `last_poll_at` / `last_delivery_at`
//      separately from `last_response_at` (delivery != reply proof).
//   5. `POST /api/pairing/respond` preserves `room_id` / `reply_to_id`, enforces
//      per-peer `idempotency_key` deduplication, and scopes `ack_message_ids`
//      strictly to messages owned by the calling peer (zero IDOR).

import { createHash, randomBytes, timingSafeEqual } from "node:crypto";
import type { Database } from "bun:sqlite";
import type { PeerTokensModule } from "./peer_tokens";

export const PAIRING_CODE_PREFIX = "ohb_pair_";
const PAIRING_CODE_PATTERN = /^ohb_pair_[A-Za-z0-9_-]{32,64}$/;
export const PAIRING_TOKEN_LABEL = "pairing-bootstrap";
export const PAIRING_DEFAULT_TTL_MS = 30 * 60_000;
const PAIRING_MIN_TTL_MS = 60_000;
const PAIRING_MAX_TTL_MS = 60 * 60_000;
export const CHALLENGE_DEFAULT_TTL_MS = 5 * 60_000;
const CHALLENGE_MIN_TTL_MS = 1_000;
const CHALLENGE_MAX_TTL_MS = 30 * 60_000;
export const ACTIVE_PEER_RECLAIM_GUARD_MS = 15 * 60_000;
const CLAIM_RATE_WINDOW_MS = 60_000;
const CLAIM_RATE_MAX_PER_IP = 30;
const MAX_CHECKIN_MINUTES = 1440;

export const VALID_ADAPTER_KINDS = new Set([
  "http_poll",
  "cli_sse",
  "mcp_oauth",
  "webhook",
]);

export type AdapterKind = "http_poll" | "cli_sse" | "mcp_oauth" | "webhook";

export interface PairingRecordPublic {
  id: number;
  peer_id: string;
  code_prefix: string;
  adapter_kind: string;
  scope: string;
  reconnect: boolean;
  created_at: string;
  expires_at: string;
  claimed_at: string | null;
  revoked_at: string | null;
  issued_token_id: number | null;
  status: "ready" | "claimed" | "revoked" | "expired";
}

interface PairingCodeRow {
  id: number;
  hub_id: string;
  peer_id: string;
  code_prefix: string;
  code_hash: string;
  adapter_kind: string;
  origin: string;
  scope: string;
  reconnect: number;
  created_at: string;
  expires_at: string;
  claimed_at: string | null;
  revoked_at: string | null;
  issued_token_id: number | null;
  claim_nonce_hash: string | null;
}

export interface PeerAdapterStatePublic {
  peer_id: string;
  adapter_kind: string;
  checkin_every_minutes: number | null;
  expected_reply_latency_sec: { avg_sec: number; max_sec: number } | null;
  last_poll_at: string | null;
  last_delivery_at: string | null;
  last_response_at: string | null;
  last_verified_at: string | null;
  updated_at: string;
}

interface PeerAdapterStateRow {
  hub_id: string;
  peer_id: string;
  adapter_kind: string;
  checkin_every_minutes: number | null;
  last_poll_at: string | null;
  last_delivery_at: string | null;
  last_response_at: string | null;
  last_verified_at: string | null;
  updated_at: string;
}

interface IdempotencyRow {
  message_id: number;
  room_id: string | null;
  reply_to_id: number | null;
}

export interface PairingPeerSummary {
  id: string;
  alias: string | null;
  role: string | null;
  status: string;
  last_seen: string | null;
}

export interface PairingMessageOwnershipRow {
  id: number;
  from_id: string;
  to_id: string;
  room_id: string | null;
}

export interface PairingBootstrapDeps {
  db: Database;
  hubId: string;
  peerTokens: PeerTokensModule;
  hasHubToken: () => boolean;
  getPeer: (peerId: string) => PairingPeerSummary | null;
  isPeerRevoked: (peerId: string) => boolean;
  resolveChallengeSenderId: (preferredFromId?: string) => string | null;
  pollMessages: (input: {
    id: string;
    after_id?: number;
    limit?: number;
    mark_delivered?: boolean;
    bridge_mode?: string;
  }) => {
    messages: Array<Record<string, unknown> & { id: number }>;
    has_more?: boolean;
    next_after_id?: number | null;
  };
  sendMessage: (input: {
    from_id: string;
    to_id: string;
    room_id?: string;
    reply_to_id?: number;
    text: string;
    bridge_mode?: string;
  }) => {
    ok: boolean;
    error?: string;
    message_id?: number;
    to_id?: string;
    to_alias?: string | null;
    room_id?: string | null;
  };
  filterOwnedUndeliveredIds: (peerId: string, candidateIds: number[]) => number[];
  markMessagesDelivered: (ids: number[]) => void;
  getMessageById: (messageId: number) => PairingMessageOwnershipRow | null;
  isPeerMemberOfRoom: (peerId: string, roomId: string) => boolean;
  runWithDeferredSideEffects: <T>(fn: () => T) => T;
  now?: () => Date;
}

class TxAbortError extends Error {
  status: number;
  errorCode: string;
  constructor(status: number, errorCode: string) {
    super(errorCode);
    this.status = status;
    this.errorCode = errorCode;
  }
}

const NO_STORE_HEADERS = {
  "Cache-Control": "no-store",
  "Referrer-Policy": "no-referrer",
  "X-Robots-Tag": "noindex, nofollow",
} as const;

function sha256Hex(value: string): string {
  return createHash("sha256").update(value, "utf8").digest("hex");
}

function timingSafeHexEqual(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  const bufA = Buffer.from(a, "hex");
  const bufB = Buffer.from(b, "hex");
  return bufA.length === bufB.length && timingSafeEqual(bufA, bufB);
}

function timingSafeStringEqual(a: string, b: string): boolean {
  const bufA = Buffer.from(a, "utf8");
  const bufB = Buffer.from(b, "utf8");
  if (bufA.length !== bufB.length) return false;
  return timingSafeEqual(bufA, bufB);
}

function textContainsExactToken(text: string, token: string): boolean {
  if (!token) return false;
  let idx = text.indexOf(token);
  while (idx !== -1) {
    const before = idx > 0 ? text[idx - 1]! : "";
    const after = idx + token.length < text.length ? text[idx + token.length]! : "";
    const beforeOk = !before || !/[A-Za-z0-9_-]/.test(before);
    const afterOk = !after || !/[A-Za-z0-9_-]/.test(after);
    if (beforeOk && afterOk) return true;
    idx = text.indexOf(token, idx + 1);
  }
  return false;
}

function normalizeAdapterKind(raw: unknown, fallback: AdapterKind = "http_poll"): AdapterKind {
  const s = typeof raw === "string" ? raw.trim().toLowerCase() : "";
  if (VALID_ADAPTER_KINDS.has(s)) return s as AdapterKind;
  return fallback;
}

function parseCheckinMinutes(raw: unknown): number | null {
  if (raw === undefined || raw === null || raw === "") return null;
  const n = typeof raw === "number" ? raw : Number(raw);
  if (!Number.isInteger(n) || n < 1 || n > MAX_CHECKIN_MINUTES) return null;
  return n;
}

function computeExpectedLatency(
  adapterKind: string,
  checkinMinutes: number | null,
): { avg_sec: number; max_sec: number } | null {
  if (adapterKind !== "http_poll" || checkinMinutes === null) return null;
  return {
    avg_sec: Math.round(checkinMinutes * 30),
    max_sec: checkinMinutes * 60,
  };
}

export function createPairingBootstrapModule(deps: PairingBootstrapDeps) {
  const { db, hubId, peerTokens } = deps;
  const now = deps.now ?? (() => new Date());
  const claimRateByIp = new Map<string, number[]>();

  db.run(`
    CREATE TABLE IF NOT EXISTS pairing_bootstrap_codes (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      hub_id TEXT NOT NULL DEFAULT 'default',
      peer_id TEXT NOT NULL,
      code_prefix TEXT NOT NULL,
      code_hash TEXT NOT NULL UNIQUE,
      adapter_kind TEXT NOT NULL DEFAULT 'http_poll',
      origin TEXT NOT NULL,
      scope TEXT NOT NULL DEFAULT 'peer:standard',
      reconnect INTEGER NOT NULL DEFAULT 0,
      created_at TEXT NOT NULL,
      expires_at TEXT NOT NULL,
      claimed_at TEXT,
      revoked_at TEXT,
      issued_token_id INTEGER,
      claim_nonce_hash TEXT
    )
  `);
  db.run(
    "CREATE INDEX IF NOT EXISTS idx_pairing_bootstrap_peer ON pairing_bootstrap_codes(hub_id, peer_id, id DESC)",
  );

  db.run(`
    CREATE TABLE IF NOT EXISTS peer_adapter_state (
      hub_id TEXT NOT NULL DEFAULT 'default',
      peer_id TEXT NOT NULL,
      adapter_kind TEXT NOT NULL DEFAULT 'http_poll',
      checkin_every_minutes INTEGER,
      last_poll_at TEXT,
      last_delivery_at TEXT,
      last_response_at TEXT,
      last_verified_at TEXT,
      updated_at TEXT NOT NULL,
      PRIMARY KEY (hub_id, peer_id)
    )
  `);

  db.run(`
    CREATE TABLE IF NOT EXISTS pairing_respond_idempotency (
      hub_id TEXT NOT NULL DEFAULT 'default',
      peer_id TEXT NOT NULL,
      idempotency_key TEXT NOT NULL,
      message_id INTEGER NOT NULL,
      room_id TEXT,
      reply_to_id INTEGER,
      created_at TEXT NOT NULL,
      PRIMARY KEY (hub_id, peer_id, idempotency_key)
    )
  `);

  db.run(`
    CREATE TABLE IF NOT EXISTS pairing_verification_challenges (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      hub_id TEXT NOT NULL DEFAULT 'default',
      peer_id TEXT NOT NULL,
      challenge_id TEXT NOT NULL UNIQUE,
      nonce TEXT NOT NULL,
      room_id TEXT NOT NULL,
      message_id INTEGER NOT NULL,
      issued_at TEXT NOT NULL,
      expires_at TEXT NOT NULL,
      polled_at TEXT,
      verified_at TEXT
    )
  `);
  db.run(
    "CREATE INDEX IF NOT EXISTS idx_pairing_challenges_peer_msg ON pairing_verification_challenges(hub_id, peer_id, message_id)",
  );
  db.run(
    "CREATE INDEX IF NOT EXISTS idx_pairing_challenges_lookup ON pairing_verification_challenges(hub_id, peer_id, room_id, message_id)",
  );

  function checkClaimRateLimit(ip: string): boolean {
    const key = ip || "unknown";
    const nowMs = now().getTime();
    const cutoff = nowMs - CLAIM_RATE_WINDOW_MS;
    const prev = (claimRateByIp.get(key) ?? []).filter((t) => t > cutoff);
    if (prev.length >= CLAIM_RATE_MAX_PER_IP) {
      claimRateByIp.set(key, prev);
      return false;
    }
    prev.push(nowMs);
    claimRateByIp.set(key, prev);
    if (claimRateByIp.size > 500) {
      for (const [k, list] of claimRateByIp.entries()) {
        if (list.every((t) => t <= cutoff)) claimRateByIp.delete(k);
      }
    }
    return true;
  }

  function toPublicPairing(row: PairingCodeRow): PairingRecordPublic {
    const nowMs = now().getTime();
    const expMs = Date.parse(row.expires_at);
    let status: PairingRecordPublic["status"] = "ready";
    if (row.revoked_at) status = "revoked";
    else if (row.claimed_at) status = "claimed";
    else if (!Number.isFinite(expMs) || expMs <= nowMs) status = "expired";
    return {
      id: row.id,
      peer_id: row.peer_id,
      code_prefix: row.code_prefix,
      adapter_kind: row.adapter_kind,
      scope: row.scope,
      reconnect: row.reconnect === 1,
      created_at: row.created_at,
      expires_at: row.expires_at,
      claimed_at: row.claimed_at,
      revoked_at: row.revoked_at,
      issued_token_id: row.issued_token_id,
      status,
    };
  }

  function toPublicAdapterState(row: PeerAdapterStateRow): PeerAdapterStatePublic {
    return {
      peer_id: row.peer_id,
      adapter_kind: row.adapter_kind,
      checkin_every_minutes: row.checkin_every_minutes,
      expected_reply_latency_sec: computeExpectedLatency(row.adapter_kind, row.checkin_every_minutes),
      last_poll_at: row.last_poll_at,
      last_delivery_at: row.last_delivery_at,
      last_response_at: row.last_response_at,
      last_verified_at: row.last_verified_at,
      updated_at: row.updated_at,
    };
  }

  function getAdapterState(peerId: string): PeerAdapterStatePublic | null {
    const row = db.query(
      "SELECT * FROM peer_adapter_state WHERE hub_id = ? AND peer_id = ?",
    ).get(hubId, peerId) as PeerAdapterStateRow | null;
    return row ? toPublicAdapterState(row) : null;
  }

  function upsertAdapterState(
    peerId: string,
    patch: {
      adapter_kind?: AdapterKind;
      checkin_every_minutes?: number | null;
      last_poll_at?: string;
      last_delivery_at?: string;
      last_response_at?: string;
      last_verified_at?: string;
    },
  ): PeerAdapterStatePublic {
    const nowIso = now().toISOString();
    const existing = db.query(
      "SELECT * FROM peer_adapter_state WHERE hub_id = ? AND peer_id = ?",
    ).get(hubId, peerId) as PeerAdapterStateRow | null;
    const adapterKind = patch.adapter_kind ?? (existing?.adapter_kind as AdapterKind | undefined) ?? "http_poll";
    const checkin = patch.checkin_every_minutes !== undefined
      ? patch.checkin_every_minutes
      : (existing?.checkin_every_minutes ?? null);
    const lastPollAt = patch.last_poll_at ?? existing?.last_poll_at ?? null;
    const lastDeliveryAt = patch.last_delivery_at ?? existing?.last_delivery_at ?? null;
    const lastResponseAt = patch.last_response_at ?? existing?.last_response_at ?? null;
    const lastVerifiedAt = patch.last_verified_at ?? existing?.last_verified_at ?? null;
    db.query(
      `INSERT INTO peer_adapter_state
         (hub_id, peer_id, adapter_kind, checkin_every_minutes, last_poll_at, last_delivery_at, last_response_at, last_verified_at, updated_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
       ON CONFLICT(hub_id, peer_id) DO UPDATE SET
         adapter_kind = excluded.adapter_kind,
         checkin_every_minutes = excluded.checkin_every_minutes,
         last_poll_at = excluded.last_poll_at,
         last_delivery_at = excluded.last_delivery_at,
         last_response_at = excluded.last_response_at,
         last_verified_at = excluded.last_verified_at,
         updated_at = excluded.updated_at`,
    ).run(hubId, peerId, adapterKind, checkin, lastPollAt, lastDeliveryAt, lastResponseAt, lastVerifiedAt, nowIso);
    return getAdapterState(peerId)!;
  }

  function recentActivityTimestamp(peerId: string): string | null {
    const nowMs = now().getTime();
    const candidates: string[] = [];
    const tokenUsed = peerTokens.latestUsedAt(peerId);
    if (tokenUsed) candidates.push(tokenUsed);
    const state = getAdapterState(peerId);
    if (state?.last_poll_at) candidates.push(state.last_poll_at);
    if (state?.last_response_at) candidates.push(state.last_response_at);
    let latestMs = -1;
    let latestIso: string | null = null;
    for (const iso of candidates) {
      const ms = Date.parse(iso);
      if (Number.isFinite(ms) && nowMs - ms <= ACTIVE_PEER_RECLAIM_GUARD_MS && ms > latestMs) {
        latestMs = ms;
        latestIso = iso;
      }
    }
    return latestIso;
  }

  function createPairing(peerId: string, origin: string, body: Record<string, unknown>): Response {
    if (!deps.hasHubToken()) {
      return Response.json(
        {
          ok: false,
          error: "hub_token_required",
          message: "Pairing requires CLAUDE_PEERS_HUB_TOKEN to be configured so scoped per-peer tokens can be issued.",
        },
        { status: 409, headers: NO_STORE_HEADERS },
      );
    }
    const peer = deps.getPeer(peerId);
    if (!peer || deps.isPeerRevoked(peerId)) {
      return Response.json({ ok: false, error: "peer_not_found" }, { status: 404, headers: NO_STORE_HEADERS });
    }
    const reconnect = body.reconnect === true;
    const activeSince = recentActivityTimestamp(peer.id);
    if (activeSince && !reconnect) {
      return Response.json(
        {
          ok: false,
          error: "peer_active_reconnect_required",
          message: "This peer was recently active. Pass reconnect: true to issue a replacement pairing code.",
          active_last_seen_at: activeSince,
        },
        { status: 409, headers: NO_STORE_HEADERS },
      );
    }

    const adapterKind = normalizeAdapterKind(body.adapter_kind, "http_poll");
    const rawTtlSec = typeof body.ttl_sec === "number" ? body.ttl_sec : Math.round(PAIRING_DEFAULT_TTL_MS / 1000);
    const ttlMs = Math.min(
      PAIRING_MAX_TTL_MS,
      Math.max(PAIRING_MIN_TTL_MS, Math.round(rawTtlSec) * 1000),
    );
    const scope = typeof body.scope === "string" && body.scope.trim()
      ? body.scope.trim().slice(0, 64)
      : "peer:standard";
    const code = `${PAIRING_CODE_PREFIX}${randomBytes(24).toString("base64url")}`;
    const codePrefix = code.slice(0, PAIRING_CODE_PREFIX.length + 6);
    const codeHash = sha256Hex(code);
    const createdAt = now().toISOString();
    const expiresAt = new Date(now().getTime() + ttlMs).toISOString();

    const txResult = db.transaction(() => {
      db.query(
        `UPDATE pairing_bootstrap_codes
            SET revoked_at = ?
          WHERE hub_id = ? AND peer_id = ? AND claimed_at IS NULL AND revoked_at IS NULL`,
      ).run(createdAt, hubId, peer.id);
      const revokedUnusedTokens = peerTokens.revokeUnusedByLabel(peer.id, PAIRING_TOKEN_LABEL);
      const ins = db.query(
        `INSERT INTO pairing_bootstrap_codes
           (hub_id, peer_id, code_prefix, code_hash, adapter_kind, origin, scope, reconnect, created_at, expires_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      ).run(hubId, peer.id, codePrefix, codeHash, adapterKind, origin, scope, reconnect ? 1 : 0, createdAt, expiresAt);
      const row = db.query("SELECT * FROM pairing_bootstrap_codes WHERE id = ?").get(Number(ins.lastInsertRowid)) as PairingCodeRow;
      return { row, revokedUnusedTokens };
    }).immediate();

    return Response.json(
      {
        ok: true,
        peer_id: peer.id,
        alias: peer.alias || peer.id,
        code,
        pairing_url: `${origin}/pairing/${code}`,
        claim_url: `${origin}/api/pairing/claim`,
        claim_method: "POST",
        get_consumes_code: false,
        expires_at: expiresAt,
        expires_in_sec: Math.round(ttlMs / 1000),
        revoked_unused_tokens: txResult.revokedUnusedTokens,
        record: toPublicPairing(txResult.row),
      },
      { status: 201, headers: NO_STORE_HEADERS },
    );
  }

  function listPairings(peerId: string): Response {
    const peer = deps.getPeer(peerId);
    if (!peer) {
      return Response.json({ ok: false, error: "peer_not_found" }, { status: 404, headers: NO_STORE_HEADERS });
    }
    const rows = db.query(
      "SELECT * FROM pairing_bootstrap_codes WHERE hub_id = ? AND peer_id = ? ORDER BY id DESC LIMIT 50",
    ).all(hubId, peer.id) as PairingCodeRow[];
    return Response.json(
      {
        ok: true,
        peer_id: peer.id,
        pairings: rows.map(toPublicPairing),
        adapter_state: getAdapterState(peer.id),
      },
      { headers: NO_STORE_HEADERS },
    );
  }

  function revokePairing(peerId: string, codeId: number): Response {
    if (!Number.isInteger(codeId) || codeId <= 0) {
      return Response.json({ ok: false, error: "invalid_pairing_id" }, { status: 400, headers: NO_STORE_HEADERS });
    }
    const res = db.query(
      `UPDATE pairing_bootstrap_codes
          SET revoked_at = ?
        WHERE hub_id = ? AND peer_id = ? AND id = ? AND claimed_at IS NULL AND revoked_at IS NULL`,
    ).run(now().toISOString(), hubId, peerId, codeId);
    if (res.changes === 0) {
      return Response.json({ ok: false, error: "not_found" }, { status: 404, headers: NO_STORE_HEADERS });
    }
    return Response.json({ ok: true, peer_id: peerId, revoked_id: codeId }, { headers: NO_STORE_HEADERS });
  }

  function revokeAllForPeer(peerId: string): void {
    db.query(
      `UPDATE pairing_bootstrap_codes
          SET revoked_at = ?
        WHERE hub_id = ? AND peer_id = ? AND claimed_at IS NULL AND revoked_at IS NULL`,
    ).run(now().toISOString(), hubId, peerId);
  }

  function lookupActiveCode(rawCode: string): PairingCodeRow | null {
    const code = String(rawCode ?? "").trim();
    if (!PAIRING_CODE_PATTERN.test(code)) return null;
    const hash = sha256Hex(code);
    const row = db.query(
      "SELECT * FROM pairing_bootstrap_codes WHERE hub_id = ? AND code_hash = ?",
    ).get(hubId, hash) as PairingCodeRow | null;
    if (!row || !timingSafeHexEqual(row.code_hash, hash)) return null;
    if (row.revoked_at || row.claimed_at) return null;
    const expMs = Date.parse(row.expires_at);
    if (!Number.isFinite(expMs) || expMs <= now().getTime()) return null;
    return row;
  }

  // Strictly read-only preview: safe against link unfurlers, crawlers, and prefetchers.
  function previewPairing(rawCode: string): Response {
    const row = lookupActiveCode(rawCode);
    if (!row) {
      return Response.json(
        { ok: false, error: "pairing_expired_or_used" },
        { status: 410, headers: NO_STORE_HEADERS },
      );
    }
    const peer = deps.getPeer(row.peer_id);
    if (!peer || deps.isPeerRevoked(row.peer_id)) {
      return Response.json(
        { ok: false, error: "pairing_expired_or_used" },
        { status: 410, headers: NO_STORE_HEADERS },
      );
    }
    return Response.json(
      {
        ok: true,
        status: "ready",
        get_consumes_code: false,
        peer_id: peer.id,
        alias: peer.alias || peer.id,
        adapter_kind: row.adapter_kind,
        scope: row.scope,
        expires_at: row.expires_at,
        claim_method: "POST",
        claim_url: `${row.origin}/api/pairing/claim`,
      },
      { status: 200, headers: NO_STORE_HEADERS },
    );
  }

  function claimPairing(body: Record<string, unknown>, clientIp: string): Response {
    if (!checkClaimRateLimit(clientIp)) {
      return Response.json(
        { ok: false, error: "rate_limited", message: "Too many pairing claim attempts. Retry shortly." },
        { status: 429, headers: NO_STORE_HEADERS },
      );
    }
    if (!deps.hasHubToken()) {
      return Response.json(
        { ok: false, error: "hub_token_required" },
        { status: 409, headers: NO_STORE_HEADERS },
      );
    }
    const rawCode = typeof body.code === "string" ? body.code.trim() : "";
    if (!PAIRING_CODE_PATTERN.test(rawCode)) {
      return Response.json(
        { ok: false, error: "pairing_expired_or_used" },
        { status: 410, headers: NO_STORE_HEADERS },
      );
    }
    const claimNonce = typeof body.claim_nonce === "string" && body.claim_nonce.trim()
      ? body.claim_nonce.trim().slice(0, 128)
      : null;
    const requestedCheckin = parseCheckinMinutes(body.checkin_every_minutes);
    if (body.checkin_every_minutes !== undefined && body.checkin_every_minutes !== null && requestedCheckin === null) {
      return Response.json(
        { ok: false, error: "invalid_checkin_every_minutes", message: `checkin_every_minutes must be an integer 1..${MAX_CHECKIN_MINUTES}` },
        { status: 400, headers: NO_STORE_HEADERS },
      );
    }

    const codeHash = sha256Hex(rawCode);
    const nowIso = now().toISOString();

    const outcome = db.transaction(() => {
      const row = db.query(
        "SELECT * FROM pairing_bootstrap_codes WHERE hub_id = ? AND code_hash = ?",
      ).get(hubId, codeHash) as PairingCodeRow | null;
      if (!row || !timingSafeHexEqual(row.code_hash, codeHash)) {
        return { ok: false as const, error: "pairing_expired_or_used", status: 410 };
      }
      if (row.revoked_at || row.claimed_at) {
        return { ok: false as const, error: "pairing_expired_or_used", status: 410 };
      }
      const expMs = Date.parse(row.expires_at);
      if (!Number.isFinite(expMs) || expMs <= now().getTime()) {
        return { ok: false as const, error: "pairing_expired_or_used", status: 410 };
      }
      const peer = deps.getPeer(row.peer_id);
      if (!peer || deps.isPeerRevoked(row.peer_id)) {
        return { ok: false as const, error: "pairing_expired_or_used", status: 410 };
      }
      if (row.reconnect === 1) {
        peerTokens.revokeByLabel(peer.id, PAIRING_TOKEN_LABEL);
      }
      const issued = peerTokens.issue(peer.id, PAIRING_TOKEN_LABEL);
      const upd = db.query(
        `UPDATE pairing_bootstrap_codes
            SET claimed_at = ?, issued_token_id = ?, claim_nonce_hash = ?
          WHERE id = ? AND claimed_at IS NULL AND revoked_at IS NULL`,
      ).run(nowIso, issued.record.id, claimNonce ? sha256Hex(claimNonce) : null, row.id);
      if (upd.changes !== 1) {
        throw new Error("pairing_claim_race");
      }
      const adapterKind = normalizeAdapterKind(body.adapter_kind, normalizeAdapterKind(row.adapter_kind, "http_poll"));
      const state = upsertAdapterState(peer.id, {
        adapter_kind: adapterKind,
        ...(requestedCheckin !== null ? { checkin_every_minutes: requestedCheckin } : {}),
      });
      return {
        ok: true as const,
        peer,
        row,
        issued,
        adapterKind,
        state,
      };
    }).immediate();

    if (!outcome.ok) {
      return Response.json(
        { ok: false, error: outcome.error },
        { status: outcome.status, headers: NO_STORE_HEADERS },
      );
    }

    return Response.json(
      {
        ok: true,
        peer_id: outcome.peer.id,
        alias: outcome.peer.alias || outcome.peer.id,
        broker_url: outcome.row.origin,
        broker_auth: outcome.issued.token,
        token_id: outcome.issued.record.id,
        token_prefix: outcome.issued.record.token_prefix,
        adapter_kind: outcome.adapterKind,
        checkin_every_minutes: outcome.state.checkin_every_minutes,
        expected_reply_latency_sec: outcome.state.expected_reply_latency_sec,
        stop_on_401: true,
        endpoints: {
          poll: "/api/pairing/poll",
          respond: "/api/pairing/respond",
          heartbeat: "/heartbeat",
        },
      },
      { status: 200, headers: NO_STORE_HEADERS },
    );
  }

  function handleCloudPoll(peerId: string, body: Record<string, unknown>): Response {
    const peer = deps.getPeer(peerId);
    if (!peer || deps.isPeerRevoked(peerId)) {
      return Response.json({ ok: false, error: "peer_not_found" }, { status: 404, headers: NO_STORE_HEADERS });
    }
    const checkin = parseCheckinMinutes(body.checkin_every_minutes);
    if (body.checkin_every_minutes !== undefined && body.checkin_every_minutes !== null && checkin === null) {
      return Response.json(
        { ok: false, error: "invalid_checkin_every_minutes", message: `checkin_every_minutes must be an integer 1..${MAX_CHECKIN_MINUTES}` },
        { status: 400, headers: NO_STORE_HEADERS },
      );
    }

    // Optional atomic ack of previously handled message IDs (strictly scoped to this peer).
    let ackedIds: number[] = [];
    if (Array.isArray(body.ack_ids) && body.ack_ids.length > 0) {
      const cleanIds = body.ack_ids
        .map((v) => Number(v))
        .filter((n) => Number.isInteger(n) && n > 0)
        .slice(0, 100);
      if (cleanIds.length > 0) {
        ackedIds = deps.filterOwnedUndeliveredIds(peer.id, cleanIds);
        if (ackedIds.length > 0) deps.markMessagesDelivered(ackedIds);
      }
    }

    const rawLimit = body.limit !== undefined && body.limit !== null ? Number(body.limit) : 20;
    const limit = Number.isInteger(rawLimit) && rawLimit > 0 ? Math.min(rawLimit, 100) : 20;
    const rawAfter = body.after_id !== undefined && body.after_id !== null ? Number(body.after_id) : undefined;
    const afterId = rawAfter !== undefined && Number.isInteger(rawAfter) && rawAfter >= 0 ? rawAfter : undefined;

    const polled = deps.pollMessages({
      id: peer.id,
      after_id: afterId,
      limit,
      // Peek-first by default so a crash before replying never drops a message.
      mark_delivered: body.mark_delivered === true,
      bridge_mode: "cloud",
    });

    const nowIso = now().toISOString();
    const returnedIds = polled.messages
      .map((m) => Number(m.id))
      .filter((id) => Number.isInteger(id) && id > 0);
    const state = db.transaction(() => {
      if (returnedIds.length > 0) {
        const ph = returnedIds.map(() => "?").join(", ");
        db.query(
          `UPDATE pairing_verification_challenges
              SET polled_at = ?
            WHERE hub_id = ? AND peer_id = ? AND message_id IN (${ph}) AND polled_at IS NULL`,
        ).run(nowIso, hubId, peer.id, ...returnedIds);
      }
      return upsertAdapterState(peer.id, {
        adapter_kind: "http_poll",
        ...(checkin !== null ? { checkin_every_minutes: checkin } : {}),
        last_poll_at: nowIso,
        ...(polled.messages.length > 0 ? { last_delivery_at: nowIso } : {}),
      });
    }).immediate();

    if (polled.messages.length === 0) {
      return Response.json(
        {
          ok: true,
          idle: true,
          peer_id: peer.id,
          next_after_id: polled.next_after_id ?? (afterId ?? null),
          checkin_every_minutes: state.checkin_every_minutes,
          expected_reply_latency_sec: state.expected_reply_latency_sec,
          ...(ackedIds.length > 0 ? { acked_ids: ackedIds } : {}),
          messages: [],
        },
        { status: 200, headers: NO_STORE_HEADERS },
      );
    }

    const compactMessages = polled.messages.map((m) => ({
      id: m.id,
      from_id: m.from_id,
      from_alias: m.from_alias ?? null,
      room_id: m.room_id ?? null,
      reply_to_id: m.reply_to_id ?? null,
      text: m.text,
      created_at: m.created_at,
    }));

    return Response.json(
      {
        ok: true,
        idle: false,
        peer_id: peer.id,
        messages: compactMessages,
        has_more: polled.has_more === true,
        next_after_id: polled.next_after_id ?? compactMessages[compactMessages.length - 1]!.id,
        checkin_every_minutes: state.checkin_every_minutes,
        expected_reply_latency_sec: state.expected_reply_latency_sec,
        ...(ackedIds.length > 0 ? { acked_ids: ackedIds } : {}),
      },
      { status: 200, headers: NO_STORE_HEADERS },
    );
  }

  function createChallenge(body: Record<string, unknown>): Response {
    const rawPeerId = typeof body.peer_id === "string" ? body.peer_id.trim() : "";
    if (!rawPeerId) {
      return Response.json(
        { ok: false, error: "peer_id_required" },
        { status: 400, headers: NO_STORE_HEADERS },
      );
    }
    const peer = deps.getPeer(rawPeerId);
    if (!peer || deps.isPeerRevoked(rawPeerId)) {
      return Response.json(
        { ok: false, error: "peer_not_found" },
        { status: 404, headers: NO_STORE_HEADERS },
      );
    }
    const preferredFromId = typeof body.from_id === "string" && body.from_id.trim()
      ? body.from_id.trim()
      : undefined;
    const fromId = deps.resolveChallengeSenderId(preferredFromId);
    if (!fromId || fromId === peer.id) {
      return Response.json(
        { ok: false, error: "invalid_challenge_sender" },
        { status: 400, headers: NO_STORE_HEADERS },
      );
    }
    const rawTtlSec = typeof body.ttl_sec === "number" && Number.isFinite(body.ttl_sec)
      ? body.ttl_sec
      : Math.round(CHALLENGE_DEFAULT_TTL_MS / 1000);
    const ttlMs = Math.min(
      CHALLENGE_MAX_TTL_MS,
      Math.max(CHALLENGE_MIN_TTL_MS, Math.round(rawTtlSec) * 1000),
    );
    const challengeId = `chg_${randomBytes(12).toString("hex")}`;
    const nonce = randomBytes(16).toString("hex");
    const roomId = `direct:${peer.id}`;
    const customText = typeof body.text === "string" && body.text.trim() ? body.text.trim() : "";
    const text = customText || `Pairing verification challenge [${challengeId}] nonce=${nonce}`;
    const nowDate = now();
    const issuedAt = nowDate.toISOString();
    const expiresAt = new Date(nowDate.getTime() + ttlMs).toISOString();

    let messageId: number;
    try {
      messageId = deps.runWithDeferredSideEffects(() =>
        db.transaction(() => {
          const sent = deps.sendMessage({
            from_id: fromId,
            to_id: peer.id,
            room_id: roomId,
            text,
            bridge_mode: "cloud",
          });
          if (!sent.ok || !sent.message_id) {
            throw new TxAbortError(400, sent.error ?? "send_failed");
          }
          db.query(
            `INSERT INTO pairing_verification_challenges
               (hub_id, peer_id, challenge_id, nonce, room_id, message_id, issued_at, expires_at, polled_at, verified_at)
             VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)`,
          ).run(hubId, peer.id, challengeId, nonce, roomId, sent.message_id, issuedAt, expiresAt);
          return sent.message_id;
        }).immediate(),
      );
    } catch (err) {
      if (err instanceof TxAbortError) {
        return Response.json(
          { ok: false, error: err.errorCode },
          { status: err.status, headers: NO_STORE_HEADERS },
        );
      }
      throw err;
    }

    return Response.json(
      {
        ok: true,
        challenge_id: challengeId,
        nonce,
        peer_id: peer.id,
        room_id: roomId,
        message_id: messageId,
        issued_at: issuedAt,
        expires_at: expiresAt,
      },
      { status: 201, headers: NO_STORE_HEADERS },
    );
  }

  function handleCloudRespond(peerId: string, body: Record<string, unknown>): Response {
    const peer = deps.getPeer(peerId);
    if (!peer || deps.isPeerRevoked(peerId)) {
      return Response.json({ ok: false, error: "peer_not_found" }, { status: 404, headers: NO_STORE_HEADERS });
    }
    const text = typeof body.text === "string" ? body.text : "";
    if (!text.trim()) {
      return Response.json({ ok: false, error: "text_required" }, { status: 400, headers: NO_STORE_HEADERS });
    }
    const rawKey = typeof body.idempotency_key === "string" ? body.idempotency_key.trim() : "";
    if (body.idempotency_key !== undefined && body.idempotency_key !== null && (!rawKey || rawKey.length > 128)) {
      return Response.json(
        { ok: false, error: "invalid_idempotency_key", message: "idempotency_key must be 1..128 chars" },
        { status: 400, headers: NO_STORE_HEADERS },
      );
    }

    const rawTo = typeof body.to_id === "string" ? body.to_id.trim() : "";
    const roomId = typeof body.room_id === "string" && body.room_id.trim() ? body.room_id.trim() : undefined;
    let replyToId: number | undefined;
    if (body.reply_to_id !== undefined && body.reply_to_id !== null && body.reply_to_id !== "") {
      const n = Number(body.reply_to_id);
      if (!Number.isInteger(n) || n <= 0) {
        return Response.json(
          { ok: false, error: "invalid_reply_to_id" },
          { status: 400, headers: NO_STORE_HEADERS },
        );
      }
      replyToId = n;
    }

    const hasExplicitChallengeId = body.challenge_id !== undefined && body.challenge_id !== null;
    const reqChallengeId = typeof body.challenge_id === "string" && body.challenge_id.trim()
      ? body.challenge_id.trim()
      : null;
    const hasExplicitNonce = body.nonce !== undefined && body.nonce !== null;
    const reqNonce = typeof body.nonce === "string" && body.nonce.trim()
      ? body.nonce.trim()
      : null;

    const ackCandidates: number[] = [];
    if (Array.isArray(body.ack_message_ids)) {
      for (const v of body.ack_message_ids.slice(0, 100)) {
        const n = Number(v);
        if (Number.isInteger(n) && n > 0) ackCandidates.push(n);
      }
    }
    if (replyToId !== undefined && body.ack_reply_target !== false) {
      ackCandidates.push(replyToId);
    }

    const isHumanCaller = (peer.role ?? "").toLowerCase() === "human";

    if (roomId) {
      if (roomId.startsWith("direct:")) {
        const directOwner = roomId.slice("direct:".length).trim();
        if (!directOwner || (!isHumanCaller && directOwner !== peer.id && directOwner !== "hubbot")) {
          return Response.json(
            { ok: false, error: "foreign_room_or_message_forbidden" },
            { status: 403, headers: NO_STORE_HEADERS },
          );
        }
      } else if (roomId.startsWith("peer:")) {
        if (!isHumanCaller && !deps.isPeerMemberOfRoom(peer.id, roomId)) {
          return Response.json(
            { ok: false, error: "foreign_room_or_message_forbidden" },
            { status: 403, headers: NO_STORE_HEADERS },
          );
        }
      }
    }

    type TxOutcome =
      | { duplicate: true; existing: IdempotencyRow }
      | {
          duplicate: false;
          messageId: number;
          toId: string | null;
          roomId: string | null;
          ackedIds: number[];
          verifiedCorrelation: boolean;
          state: PeerAdapterStatePublic;
        };

    let outcome: TxOutcome;
    try {
      outcome = deps.runWithDeferredSideEffects(() =>
        db.transaction((): TxOutcome => {
          // 1. Strict reply ownership & exact non-null room check.
          let replyParent: PairingMessageOwnershipRow | null = null;
          if (replyToId !== undefined) {
            replyParent = deps.getMessageById(replyToId);
            if (!replyParent) {
              throw new TxAbortError(403, "foreign_room_or_message_forbidden");
            }
            const parentRoom = typeof replyParent.room_id === "string" && replyParent.room_id.trim()
              ? replyParent.room_id.trim()
              : null;
            if (!parentRoom) {
              throw new TxAbortError(403, "foreign_room_or_message_forbidden");
            }
            if (roomId && parentRoom !== roomId) {
              throw new TxAbortError(403, "foreign_room_or_message_forbidden");
            }
            if (parentRoom.startsWith("direct:")) {
              const directOwner = parentRoom.slice("direct:".length).trim();
              if (!isHumanCaller && directOwner !== peer.id && directOwner !== "hubbot") {
                throw new TxAbortError(403, "foreign_room_or_message_forbidden");
              }
            }
            const isDirectParticipant = replyParent.to_id === peer.id || replyParent.from_id === peer.id;
            const isGroupParticipant = !isDirectParticipant
              && (parentRoom.startsWith("grp:") || parentRoom.startsWith("task:"))
              && deps.isPeerMemberOfRoom(peer.id, parentRoom);
            if (!isDirectParticipant && !isGroupParticipant) {
              throw new TxAbortError(403, "foreign_room_or_message_forbidden");
            }
          }

          // 2. Atomic idempotency check inside the SAME immediate transaction.
          if (rawKey) {
            const existing = db.query(
              `SELECT message_id, room_id, reply_to_id
                 FROM pairing_respond_idempotency
                WHERE hub_id = ? AND peer_id = ? AND idempotency_key = ?`,
            ).get(hubId, peer.id, rawKey) as IdempotencyRow | null;
            if (existing) {
              return { duplicate: true, existing };
            }
          }

          // Snapshot owned undelivered IDs BEFORE sendMessage (which may auto-settle
          // reply_to_id), then mark any remaining owned IDs delivered inside this tx.
          const ownedAckIds = ackCandidates.length > 0
            ? deps.filterOwnedUndeliveredIds(peer.id, ackCandidates)
            : [];

          // 3. Insert message row (external notify/broadcast deferred until commit).
          const sent = deps.sendMessage({
            from_id: peer.id,
            to_id: rawTo,
            ...(roomId ? { room_id: roomId } : {}),
            ...(replyToId !== undefined ? { reply_to_id: replyToId } : {}),
            text,
            bridge_mode: "cloud",
          });
          if (!sent.ok || !sent.message_id) {
            throw new TxAbortError(400, sent.error ?? "send_failed");
          }

          const nowDate = now();
          const nowIso = nowDate.toISOString();
          const nowMs = nowDate.getTime();

          // 4. Mark remaining owned undelivered IDs delivered inside the same tx.
          if (ownedAckIds.length > 0) {
            deps.markMessagesDelivered(ownedAckIds);
          }

          // 5. Strict challenge-backed verified_correlation proof.
          let matchedChallengeRowId: number | null = null;
          const sentRoomId = typeof sent.room_id === "string" && sent.room_id.trim()
            ? sent.room_id.trim()
            : null;
          if (
            replyToId !== undefined
            && replyParent !== null
            && replyParent.to_id === peer.id
            && replyParent.room_id !== null
            && sentRoomId !== null
            && sentRoomId === replyParent.room_id.trim()
            && (!hasExplicitChallengeId || reqChallengeId !== null)
            && (!hasExplicitNonce || reqNonce !== null)
          ) {
            const candidates = db.query(
              `SELECT id, challenge_id, nonce, expires_at
                 FROM pairing_verification_challenges
                WHERE hub_id = ?
                  AND peer_id = ?
                  AND room_id = ?
                  AND message_id = ?
                  AND polled_at IS NOT NULL
                  AND verified_at IS NULL
                ORDER BY id DESC`,
            ).all(hubId, peer.id, sentRoomId, replyToId) as Array<{
              id: number;
              challenge_id: string;
              nonce: string;
              expires_at: string;
            }>;

            for (const ch of candidates) {
              const expMs = Date.parse(ch.expires_at);
              if (!Number.isFinite(expMs) || expMs <= nowMs) continue;
              if (hasExplicitChallengeId && (!reqChallengeId || !timingSafeStringEqual(reqChallengeId, ch.challenge_id))) {
                continue;
              }
              const nonceMatched = hasExplicitNonce
                ? (reqNonce !== null && timingSafeStringEqual(reqNonce, ch.nonce))
                : textContainsExactToken(text, ch.nonce);
              if (!nonceMatched) continue;

              const consume = db.query(
                `UPDATE pairing_verification_challenges
                    SET verified_at = ?
                  WHERE id = ? AND verified_at IS NULL`,
              ).run(nowIso, ch.id);
              if (consume.changes === 1) {
                matchedChallengeRowId = ch.id;
                break;
              }
            }
          }

          const verifiedCorrelation = matchedChallengeRowId !== null;

          // 6. Persist idempotency reservation inside the SAME transaction (zero crash window).
          if (rawKey) {
            db.query(
              `INSERT INTO pairing_respond_idempotency
                 (hub_id, peer_id, idempotency_key, message_id, room_id, reply_to_id, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)`,
            ).run(hubId, peer.id, rawKey, sent.message_id, sent.room_id ?? null, replyToId ?? null, nowIso);
          }

          // 7. Update adapter state inside the SAME transaction.
          const state = upsertAdapterState(peer.id, {
            adapter_kind: "http_poll",
            last_response_at: nowIso,
            ...(verifiedCorrelation ? { last_verified_at: nowIso } : {}),
          });

          return {
            duplicate: false,
            messageId: sent.message_id,
            toId: sent.to_id ?? null,
            roomId: sent.room_id ?? null,
            ackedIds: ownedAckIds,
            verifiedCorrelation,
            state,
          };
        }).immediate(),
      );
    } catch (err) {
      if (err instanceof TxAbortError) {
        return Response.json(
          { ok: false, error: err.errorCode },
          { status: err.status, headers: NO_STORE_HEADERS },
        );
      }
      throw err;
    }

    if (outcome.duplicate) {
      return Response.json(
        {
          ok: true,
          duplicate: true,
          message_id: outcome.existing.message_id,
          room_id: outcome.existing.room_id,
          reply_to_id: outcome.existing.reply_to_id,
        },
        { status: 200, headers: NO_STORE_HEADERS },
      );
    }

    return Response.json(
      {
        ok: true,
        duplicate: false,
        message_id: outcome.messageId,
        to_id: outcome.toId,
        room_id: outcome.roomId,
        reply_to_id: replyToId ?? null,
        acked_ids: outcome.ackedIds,
        verified_correlation: outcome.verifiedCorrelation,
        last_response_at: outcome.state.last_response_at,
        last_verified_at: outcome.state.last_verified_at,
      },
      { status: 201, headers: NO_STORE_HEADERS },
    );
  }

  return {
    createPairing,
    listPairings,
    revokePairing,
    revokeAllForPeer,
    previewPairing,
    claimPairing,
    createChallenge,
    handleCloudPoll,
    handleCloudRespond,
    getAdapterState,
  };
}
