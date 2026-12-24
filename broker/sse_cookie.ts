// Short-lived HttpOnly cookie for the dashboard's read-only streams.
//
// `EventSource`, `<img>`, `<video>` and `<a download>` cannot send an
// `Authorization` header, so the dashboard used to put the hub token in the URL
// (`?token=`), where it leaks into history, logs and Referer. Instead the
// dashboard trades its Bearer token for this cookie (`POST /api/auth/session`)
// and the browser attaches it automatically.
//
// CSRF boundary: the broker accepts this cookie ONLY on `GET /api/stream`,
// `GET /events` and `GET /attachments/:id`. Every state-changing request and
// every other GET stays Bearer-only; this module never decides which routes
// trust it, the auth gate in broker.remote-hub.ts does.
//
// The value is `<base64url(json)>.<base64url(hmac)>`. The payload names the
// caller (`hub`, or a peer id + token id) and an expiry; it never contains the
// hub token or a peer token. The HMAC key is derived from the live hub token,
// so rotating CLAUDE_PEERS_HUB_TOKEN invalidates every outstanding cookie, and
// peer cookies are re-checked against the token row on every use so a revoked
// token or deleted peer stops working at once.

import { createHmac, timingSafeEqual } from "node:crypto";
import type { PeerTokenCaller } from "./peer_tokens";

export const SSE_COOKIE_NAME = "ohb_sse";
export const SSE_COOKIE_MAX_AGE_SEC = 3600;
const MAX_COOKIE_VALUE_LENGTH = 1024;

interface CookiePayload {
  k: "hub" | "peer";
  p?: string;
  t?: number;
  exp: number;
}

export interface SseCookieHelper {
  /** `Set-Cookie` value that grants `caller` stream/attachment reads for an hour. */
  issueCookieHeader(caller: PeerTokenCaller, isSecure: boolean): string;
  /** `Set-Cookie` value that removes the cookie. */
  clearCookieHeader(isSecure: boolean): string;
  /** Resolve a request `Cookie` header to its live caller, or null. */
  verifyCookie(cookieHeader: string | null | undefined): PeerTokenCaller | null;
}

export function createSseCookieHelper(deps: {
  getHubToken: () => string;
  /** Live lookup of an active (non-revoked) peer token whose peer still exists. */
  lookupPeerToken: (peerId: string, tokenId: number) => Extract<PeerTokenCaller, { kind: "peer" }> | null;
  now?: () => number;
}): SseCookieHelper {
  const nowSec = () => Math.floor((deps.now ? deps.now() : Date.now()) / 1000);

  // Domain-separated key so this HMAC can never be confused with other
  // hub-token-keyed signatures (OAuth fingerprints, report share links).
  function signingKey(): Buffer | null {
    const hubToken = deps.getHubToken();
    if (!hubToken) return null;
    return createHmac("sha256", hubToken).update("ohb-sse-cookie-v1").digest();
  }

  function sign(key: Buffer, payloadB64: string): string {
    return createHmac("sha256", key).update(payloadB64).digest("base64url");
  }

  function attributes(isSecure: boolean, maxAge: number): string {
    return `HttpOnly; SameSite=Strict; Path=/; Max-Age=${maxAge}${isSecure ? "; Secure" : ""}`;
  }

  function issueCookieHeader(caller: PeerTokenCaller, isSecure: boolean): string {
    const key = signingKey();
    if (!key) throw new Error("sse cookie requires a hub token");
    const payload: CookiePayload = caller.kind === "hub"
      ? { k: "hub", exp: nowSec() + SSE_COOKIE_MAX_AGE_SEC }
      : { k: "peer", p: caller.peerId, t: caller.tokenId, exp: nowSec() + SSE_COOKIE_MAX_AGE_SEC };
    const payloadB64 = Buffer.from(JSON.stringify(payload), "utf8").toString("base64url");
    return `${SSE_COOKIE_NAME}=${payloadB64}.${sign(key, payloadB64)}; ${attributes(isSecure, SSE_COOKIE_MAX_AGE_SEC)}`;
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

  function verifyValue(key: Buffer, value: string): PeerTokenCaller | null {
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
    if (!Number.isSafeInteger(payload.exp) || payload.exp <= nowSec()) return null;
    if (payload.k === "hub") return { kind: "hub" };
    if (payload.k === "peer" && typeof payload.p === "string" && payload.p && Number.isSafeInteger(payload.t)) {
      return deps.lookupPeerToken(payload.p, payload.t as number);
    }
    return null;
  }

  function verifyCookie(cookieHeader: string | null | undefined): PeerTokenCaller | null {
    if (!cookieHeader) return null;
    const key = signingKey();
    if (!key) return null;
    for (const value of cookieValues(cookieHeader)) {
      const caller = verifyValue(key, value);
      if (caller) return caller;
    }
    return null;
  }

  return { issueCookieHeader, clearCookieHeader, verifyCookie };
}
