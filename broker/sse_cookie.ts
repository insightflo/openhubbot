// HttpOnly session cookie for the dashboard.
//
// The dashboard trades its Bearer token for this cookie
// (`POST /api/auth/session`, Bearer-only) and the browser attaches it
// automatically, including on `EventSource`, `<img>` and `<a download>`, which
// cannot send an `Authorization` header.
//
// Two scopes:
//   - `api` (hub token): the dashboard-facing `/api/*` surface plus streams and
//     downloads. 7 day sliding lifetime, capped 30 days after first issue.
//   - `stream` (peer token): read-only SSE streams and attachment GETs, 1 hour.
// This module never decides which routes trust a cookie, and does no CSRF
// checking; the auth gate in broker.remote-hub.ts does both.
//
// The value is `<base64url(json)>.<base64url(hmac)>`. The payload names the
// caller (`hub`, or a peer id + token id), scope and expiry; it never contains
// the hub token or a peer token. The HMAC key is derived from the live hub
// token, so rotating CLAUDE_PEERS_HUB_TOKEN invalidates every outstanding
// cookie, and peer cookies are re-checked against the token row on every use so
// a revoked token or deleted peer stops working at once.

import { createHmac, timingSafeEqual } from "node:crypto";
import type { PeerTokenCaller } from "./peer_tokens";

export const SSE_COOKIE_NAME = "ohb_sse";
export const SSE_COOKIE_MAX_AGE_SEC = 3600;
export const HUB_SESSION_MAX_AGE_SEC = 7 * 86400;
export const HUB_SESSION_ABS_MAX_AGE_SEC = 30 * 86400;
const MAX_COOKIE_VALUE_LENGTH = 1024;

export type CookieScope = "api" | "stream";

interface CookiePayload {
  k: "hub" | "peer";
  s: CookieScope;
  p?: string;
  t?: number;
  iat?: number;
  exp: number;
  max_exp?: number;
}

export interface VerifiedCookie {
  caller: PeerTokenCaller;
  scope: CookieScope;
  exp: number;
  iat: number | null;
  maxExp: number | null;
}

export interface SseCookieHelper {
  /** `Set-Cookie` value for a fresh session: `api` scope for the hub, `stream` for a peer. */
  issueCookieHeader(caller: PeerTokenCaller, isSecure: boolean): string;
  /** `Set-Cookie` value that removes the cookie. */
  clearCookieHeader(isSecure: boolean): string;
  /** Resolve a request `Cookie` header to its live session, or null. */
  verifyCookie(cookieHeader: string | null | undefined): VerifiedCookie | null;
  /**
   * Sliding refresh for a hub `api` session past half its lifetime: the new
   * `Set-Cookie` value and expiry, or null. Never extends past `maxExp`.
   */
  maybeRefreshHubCookieHeader(session: VerifiedCookie, isSecure: boolean): { header: string; exp: number } | null;
}

export function createSseCookieHelper(deps: {
  getHubToken: () => string;
  /** Live lookup of an active (non-revoked) peer token whose peer still exists. */
  lookupPeerToken: (peerId: string, tokenId: number) => Extract<PeerTokenCaller, { kind: "peer" }> | null;
  now?: () => number;
}): SseCookieHelper {
  const nowSec = () => Math.floor((deps.now ? deps.now() : Date.now()) / 1000);

  // Domain-separated key so this HMAC can never be confused with other
  // hub-token-keyed signatures (OAuth fingerprints, report share links). The
  // v2 label also voids older SSE-only cookies, so they never gain API access.
  function signingKey(): Buffer | null {
    const hubToken = deps.getHubToken();
    if (!hubToken) return null;
    return createHmac("sha256", hubToken).update("ohb-session-cookie-v2").digest();
  }

  function sign(key: Buffer, payloadB64: string): string {
    return createHmac("sha256", key).update(payloadB64).digest("base64url");
  }

  function attributes(isSecure: boolean, maxAge: number): string {
    return `HttpOnly; SameSite=Strict; Path=/; Max-Age=${maxAge}${isSecure ? "; Secure" : ""}`;
  }

  function serialize(payload: CookiePayload, isSecure: boolean): string {
    const key = signingKey();
    if (!key) throw new Error("sse cookie requires a hub token");
    const payloadB64 = Buffer.from(JSON.stringify(payload), "utf8").toString("base64url");
    const maxAge = Math.max(0, payload.exp - nowSec());
    return `${SSE_COOKIE_NAME}=${payloadB64}.${sign(key, payloadB64)}; ${attributes(isSecure, maxAge)}`;
  }

  function issueCookieHeader(caller: PeerTokenCaller, isSecure: boolean): string {
    const iat = nowSec();
    if (caller.kind === "hub") {
      return serialize({
        k: "hub", s: "api", iat,
        exp: iat + HUB_SESSION_MAX_AGE_SEC,
        max_exp: iat + HUB_SESSION_ABS_MAX_AGE_SEC,
      }, isSecure);
    }
    return serialize({
      k: "peer", s: "stream", p: caller.peerId, t: caller.tokenId, iat, exp: iat + SSE_COOKIE_MAX_AGE_SEC,
    }, isSecure);
  }

  function maybeRefreshHubCookieHeader(session: VerifiedCookie, isSecure: boolean): { header: string; exp: number } | null {
    const { caller, scope, iat, maxExp, exp } = session;
    if (caller.kind !== "hub" || scope !== "api" || iat === null || maxExp === null) return null;
    const now = nowSec();
    if (now >= maxExp || exp - now >= HUB_SESSION_MAX_AGE_SEC / 2) return null;
    const nextExp = Math.min(now + HUB_SESSION_MAX_AGE_SEC, maxExp);
    if (nextExp <= exp) return null;
    return { header: serialize({ k: "hub", s: "api", iat, exp: nextExp, max_exp: maxExp }, isSecure), exp: nextExp };
  }

  function clearCookieHeader(isSecure: boolean): string {
    return `${SSE_COOKIE_NAME}=; ${attributes(isSecure, 0)}`;
  }

  function cookieValues(header: string): string[] {
    const values: string[] = [];
    for (const part of header.split(";")) {
      const eq = part.indexOf("=");
      if (eq < 0) continue;
      if (part.slice(0, eq).trim() !== SSE_COOKIE_NAME) continue;
      values.push(part.slice(eq + 1).trim());
    }
    return values;
  }

  function verifyValue(key: Buffer, value: string): VerifiedCookie | null {
    if (!value || value.length > MAX_COOKIE_VALUE_LENGTH) return null;
    const parts = value.split(".");
    if (parts.length !== 2 || !parts[0] || !parts[1]) return null;
    const [payloadB64, sigB64] = parts;
    const expected = Buffer.from(sign(key, payloadB64), "utf8");
    const actual = Buffer.from(sigB64, "utf8");
    if (expected.length !== actual.length || !timingSafeEqual(expected, actual)) return null;
    let payload: CookiePayload;
    try {
      payload = JSON.parse(Buffer.from(payloadB64, "base64url").toString("utf8"));
    } catch {
      return null;
    }
    if (!payload || typeof payload !== "object") return null;
    const now = nowSec();
    if (!Number.isSafeInteger(payload.exp) || payload.exp <= now) return null;
    if (payload.s !== "api" && payload.s !== "stream") return null;
    const iat = Number.isSafeInteger(payload.iat) ? payload.iat as number : null;
    const maxExp = Number.isSafeInteger(payload.max_exp) ? payload.max_exp as number : null;
    if (maxExp !== null && maxExp <= now) return null;
    const session = { scope: payload.s, exp: payload.exp, iat, maxExp };
    if (payload.k === "hub") return { caller: { kind: "hub" }, ...session };
    if (payload.k === "peer" && payload.s === "stream"
        && typeof payload.p === "string" && payload.p && Number.isSafeInteger(payload.t)) {
      const caller = deps.lookupPeerToken(payload.p, payload.t as number);
      return caller ? { caller, ...session } : null;
    }
    return null;
  }

  function verifyCookie(cookieHeader: string | null | undefined): VerifiedCookie | null {
    if (!cookieHeader) return null;
    const key = signingKey();
    if (!key) return null;
    for (const value of cookieValues(cookieHeader)) {
      const session = verifyValue(key, value);
      if (session) return session;
    }
    return null;
  }

  return { issueCookieHeader, clearCookieHeader, verifyCookie, maybeRefreshHubCookieHeader };
}
