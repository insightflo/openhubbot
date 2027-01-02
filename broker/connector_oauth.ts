/**
 * Signing HubBot in to a service (OAuth 2.1 as the MCP specification uses it).
 *
 * The service says where its sign-in server is; the hub registers there by
 * itself where that is possible, sends the owner's browser to the service's own
 * page, and trades the code that comes back. PKCE is always S256, and every
 * address goes through the same guarded door as the service itself.
 *
 * Licensed under AGPL-3.0 (see LICENSE).
 */

import { createHash, randomBytes } from "node:crypto";
import { type Answer, ConnectorError, type Send, SignInNeeded, challengeValue } from "./mcp_client";

const METADATA_TIMEOUT_MS = 15_000;
const SUPPORTED_AUTH = ["none", "client_secret_post", "client_secret_basic"] as const;
type ClientAuth = (typeof SUPPORTED_AUTH)[number];

/** What is kept about a sign-in server. Nothing here is a secret. */
export interface SignIn {
  issuer: string;
  authorize: string;
  token: string;
  revoke: string;
  /** The server promises to name itself when it sends the browser back. */
  names_itself: boolean;
  client_id: string;
  client_auth: ClientAuth;
  /** The server this sign-in is for, left out where one sign-in serves several. */
  resource: string;
  scope: string;
  /** The service gives no refresh token: what lies in the vault is the access token itself. */
  access_only?: boolean;
}

export interface Tokens {
  access: string;
  refresh: string;
  /** Milliseconds since 1970, or 0 when the service did not say. */
  until: number;
  scope: string;
  account: string;
}

export interface Found {
  offered: string[];
  /** The rights the service itself asked for. */
  wanted: string[];
  resource: string;
  server: Record<string, any>;
}

const words = (value: unknown): string[] => (typeof value === "string" ? value.split(/\s+/).filter(Boolean) : []);
const list = (value: unknown): string[] => (Array.isArray(value) ? value.filter((one): one is string => typeof one === "string") : []);
const same = (a: string, b: string) => a.replace(/\/+$/, "") === b.replace(/\/+$/, "");
const text = (value: unknown) => (typeof value === "string" ? value : "");

function json(answer: Answer): Record<string, any> | null {
  try {
    const value: unknown = JSON.parse(answer.text);
    return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, any>) : null;
  } catch {
    return null;
  }
}

/** `.well-known` addresses of a page, the more exact one first. */
function wellKnown(address: string, name: string): string[] {
  const { origin, pathname } = new URL(address);
  const path = pathname.replace(/\/+$/, "");
  return [...(path ? [`${origin}/.well-known/${name}${path}`] : []), `${origin}/.well-known/${name}`];
}

export function createSignIns(send: Send) {
  async function metadata(address: string): Promise<Record<string, any> | null> {
    try {
      const answer = await send(address, { headers: { Accept: "application/json" }, timeoutMs: METADATA_TIMEOUT_MS });
      return answer.status === 200 ? json(answer) : null;
    } catch (error) {
      // An address the door refuses is no answer; a slow or silent service is the owner's to know.
      if (error instanceof ConnectorError && (error.code === "service_timeout" || error.code === "service_unreachable")) throw error;
      return null;
    }
  }

  async function signInServer(issuer: string): Promise<Record<string, any> | null> {
    const { origin, pathname } = new URL(issuer);
    const path = pathname.replace(/\/+$/, "");
    const places = [
      `${origin}/.well-known/oauth-authorization-server${path}`,
      `${origin}/.well-known/openid-configuration${path}`,
      ...(path ? [`${origin}${path}/.well-known/openid-configuration`] : []),
    ];
    for (const place of places) {
      const found = await metadata(place);
      if (found && same(text(found.issuer), issuer) && text(found.authorization_endpoint) && text(found.token_endpoint)) return found;
    }
    return null;
  }

  async function tokenRequest(signIn: SignIn, secret: string, body: Record<string, string>): Promise<Record<string, any>> {
    const form = new URLSearchParams(body);
    const headers: Record<string, string> = { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" };
    if (signIn.client_auth === "client_secret_basic") {
      headers.Authorization = `Basic ${Buffer.from(`${encodeURIComponent(signIn.client_id)}:${encodeURIComponent(secret)}`).toString("base64")}`;
    } else {
      form.set("client_id", signIn.client_id);
      if (signIn.client_auth === "client_secret_post") form.set("client_secret", secret);
    }
    if (signIn.resource) form.set("resource", signIn.resource);
    const answer = await send(signIn.token, { method: "POST", headers, body: form.toString() });
    const value = json(answer);
    const error = text(value?.error);
    if (error === "invalid_grant") throw new SignInNeeded("", false);
    if (error === "invalid_client" || error === "unauthorized_client") {
      throw new ConnectorError(422, "client_refused", "서비스가 클라이언트 ID나 보안 비밀을 받아 주지 않았습니다.");
    }
    if (answer.status >= 400 || !value || !text(value.access_token)) {
      throw new ConnectorError(502, "sign_in_failed", `서비스가 로그인을 마치지 못했습니다(${/^[a-z_]{1,40}$/.test(error) ? error : answer.status}).`);
    }
    return value;
  }

  function tokens(value: Record<string, any>, before: Pick<Tokens, "refresh" | "scope" | "account">, now: number): Tokens {
    const seconds = Number(value.expires_in);
    let account = before.account;
    try {
      // Straight from the token endpoint over TLS, so it is the server's own word.
      const claims = JSON.parse(Buffer.from(text(value.id_token).split(".")[1] ?? "", "base64url").toString("utf8"));
      if (typeof claims.email === "string" && claims.email.length <= 254) account = claims.email;
    } catch { /* most services send none */ }
    return {
      access: value.access_token,
      refresh: text(value.refresh_token) || before.refresh,
      until: Number.isFinite(seconds) && seconds > 0 ? now + seconds * 1000 : 0,
      scope: text(value.scope) || before.scope,
      account,
    };
  }

  return {
    /** Where to sign in for this server, or null when it has no sign-in of its own. */
    async find(url: string, challenge: string): Promise<Found | null> {
      const named = challengeValue(challenge, "resource_metadata");
      let about: Record<string, any> | null = null;
      for (const place of [...(named ? [named] : []), ...wellKnown(url, "oauth-protected-resource")]) {
        about = await metadata(place);
        if (about) break;
      }
      const resource = text(about?.resource);
      if (resource && (!URL.canParse(resource) || new URL(resource).origin !== new URL(url).origin)) {
        throw new ConnectorError(502, "wrong_resource", "서비스가 알려 준 주소가 연결하려는 주소와 달라서 멈췄습니다.");
      }
      const issuer = list(about?.authorization_servers)[0] ?? new URL(url).origin;
      if (!URL.canParse(issuer)) return null;
      const server = await signInServer(issuer);
      if (!server) return null;
      if (!list(server.code_challenge_methods_supported).includes("S256")) {
        throw new ConnectorError(422, "no_pkce", "이 서비스의 로그인은 필요한 보안 방식(PKCE S256)을 지원하지 않습니다.");
      }
      return {
        offered: list(about?.scopes_supported ?? server.scopes_supported),
        wanted: words(challengeValue(challenge, "scope")),
        resource: resource || url,
        server,
      };
    },

    /** The hub's own client at that server: the owner's, or one that the hub registers by itself. */
    async client(server: Record<string, any>, redirect: string, own?: { id: string; secret: string }): Promise<{ id: string; secret: string; auth: ClientAuth }> {
      const offered = list(server.token_endpoint_auth_methods_supported);
      const can = SUPPORTED_AUTH.filter((way) => (offered.length ? offered : ["client_secret_basic"]).includes(way));
      if (own) {
        const auth = own.secret ? can.find((way) => way !== "none") ?? "client_secret_post" : "none";
        return { ...own, auth };
      }
      const place = text(server.registration_endpoint);
      if (!place) throw new ConnectorError(409, "own_client_needed", "이 서비스는 먼저 그쪽에서 만든 클라이언트 ID가 필요합니다.");
      const answer = await send(place, {
        method: "POST",
        timeoutMs: METADATA_TIMEOUT_MS,
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({
          client_name: "Openhubbot",
          redirect_uris: [redirect],
          grant_types: ["authorization_code", "refresh_token"],
          response_types: ["code"],
          token_endpoint_auth_method: can[0] ?? "none",
          application_type: redirect.startsWith("https:") ? "web" : "native",
        }),
      });
      const made = json(answer);
      if (answer.status >= 400 || !made || !text(made.client_id)) {
        throw new ConnectorError(502, "registration_refused", `서비스가 이 허브의 등록을 받아 주지 않았습니다(${answer.status}).`);
      }
      const secret = text(made.client_secret);
      const told = text(made.token_endpoint_auth_method) as ClientAuth;
      const auth = SUPPORTED_AUTH.includes(told) ? told : secret ? "client_secret_post" : "none";
      return { id: made.client_id, secret, auth };
    },

    /** The service's own page for the owner, and what has to be remembered until they come back. */
    page(signIn: SignIn, redirect: string, more: Record<string, string> = {}): { address: string; state: string; verifier: string } {
      const state = randomBytes(32).toString("base64url");
      const verifier = randomBytes(48).toString("base64url");
      const address = new URL(signIn.authorize);
      const query: Record<string, string> = {
        ...more,
        response_type: "code",
        client_id: signIn.client_id,
        redirect_uri: redirect,
        state,
        code_challenge: createHash("sha256").update(verifier).digest("base64url"),
        code_challenge_method: "S256",
        ...(signIn.scope ? { scope: signIn.scope } : {}),
        ...(signIn.resource ? { resource: signIn.resource } : {}),
      };
      for (const [name, value] of Object.entries(query)) address.searchParams.set(name, value);
      return { address: address.toString(), state, verifier };
    },

    async trade(signIn: SignIn, secret: string, code: string, verifier: string, redirect: string, now: number): Promise<Tokens> {
      const value = await tokenRequest(signIn, secret, { grant_type: "authorization_code", code, redirect_uri: redirect, code_verifier: verifier });
      return tokens(value, { refresh: "", scope: signIn.scope, account: "" }, now);
    },

    async renew(signIn: SignIn, secret: string, refresh: string, now: number): Promise<Tokens> {
      const value = await tokenRequest(signIn, secret, { grant_type: "refresh_token", refresh_token: refresh });
      return tokens(value, { refresh, scope: signIn.scope, account: "" }, now);
    },

    /** Best effort: the service may be down, and the hub forgets the sign-in either way. */
    async revoke(signIn: SignIn, secret: string, token: string): Promise<boolean> {
      if (!signIn.revoke || !token) return false;
      const form = new URLSearchParams({ token, client_id: signIn.client_id, ...(secret ? { client_secret: secret } : {}) });
      try {
        const answer = await send(signIn.revoke, {
          method: "POST",
          timeoutMs: METADATA_TIMEOUT_MS,
          headers: { "Content-Type": "application/x-www-form-urlencoded" },
          body: form.toString(),
        });
        return answer.status < 300;
      } catch {
        return false;
      }
    },
  };
}

export type SignIns = ReturnType<typeof createSignIns>;
