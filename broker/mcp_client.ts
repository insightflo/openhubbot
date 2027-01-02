/**
 * The hub as a client of remote MCP servers (Streamable HTTP).
 *
 * Google, Notion, Linear and others serve their tools this way, so one client
 * reaches all of them. It speaks the stateless 2026-07-28 revision first and
 * falls back to the handshake of the older ones.
 *
 *   - Every address (the server and whatever its sign-in metadata names) goes
 *     through one door: https only, the DNS answer checked and pinned, no
 *     redirects, a time limit and a size limit.
 *   - Nothing a server writes is logged here.
 *
 * Runtime dependencies are injected, so this module never imports the broker.
 * Licensed under AGPL-3.0 (see LICENSE).
 */

import { createHash } from "node:crypto";
import http from "node:http";
import https from "node:https";
import { isIP } from "node:net";
import { resolvePublicHttpTarget } from "./link_preview";
import { createPinnedLookup } from "./web_fetch";

export const MODERN = "2026-07-28";
export const LEGACY = "2025-11-25";
const META = "io.modelcontextprotocol/";
const TIMEOUT_MS = 30_000;
const MAX_BYTES = 4 * 1024 * 1024;
const MAX_PAGES = 10;
const MAX_TOOLS = 300;
const MAX_SESSIONS = 50;

export class ConnectorError extends Error {
  constructor(readonly status: number, readonly code: string, message: string) {
    super(message);
  }
}

export interface Answer {
  status: number;
  headers: Record<string, string>;
  text: string;
}

export interface Ask {
  method?: "GET" | "POST";
  headers?: Record<string, string>;
  body?: string;
  timeoutMs?: number;
  /** An event stream may stay open after the answer. True ends the reading. */
  enough?: (text: string) => boolean;
  /** Called last, with nothing to wait for between it and the sending. It throws where this may not go out any more. */
  before?: () => void;
}

export type Send = (url: string, ask?: Ask) => Promise<Answer>;

const hostOf = (url: URL) => `${url.hostname}:${url.port || (url.protocol === "https:" ? 443 : 80)}`;

/** Whether an address may be used at all. `privateHosts` is the one way around https. */
export function mayOpen(address: string, privateHosts: ReadonlySet<string> = new Set()): boolean {
  if (!URL.canParse(address)) return false;
  const url = new URL(address);
  return !url.username && !url.password && (url.protocol === "https:" || (url.protocol === "http:" && privateHosts.has(hostOf(url))));
}

/**
 * The one door out. `privateHosts` ("host:port") are addresses on the owner's
 * own network that the operator allowed in the hub's environment.
 */
export function createSend(privateHosts: ReadonlySet<string> = new Set()): Send {
  return async (rawUrl, ask = {}) => {
    if (!mayOpen(rawUrl, privateHosts)) throw new ConnectorError(400, "https_only", "https 주소만 연결할 수 있습니다.");
    const url = new URL(rawUrl);
    const secure = url.protocol === "https:";
    const allowed = privateHosts.has(hostOf(url));
    const timeoutMs = ask.timeoutMs ?? TIMEOUT_MS;
    const until = Date.now() + timeoutMs;
    const late = () => new ConnectorError(504, "service_timeout", "서비스가 제때 답하지 않았습니다.");
    let wait: ReturnType<typeof setTimeout> | undefined;
    const target = allowed
      ? null
      : await Promise.race([
        resolvePublicHttpTarget(url.toString()).catch(() => {
          throw new ConnectorError(400, "address_refused", "공개 주소가 아니거나 찾을 수 없는 주소라서 연결하지 않았습니다.");
        }),
        new Promise<never>((_, reject) => { wait = setTimeout(() => reject(late()), timeoutMs); }),
      ]).finally(() => clearTimeout(wait));
    ask.before?.();
    return await new Promise<Answer>((resolve, reject) => {
      const hostname = url.hostname.replace(/^\[|\]$/g, "");
      let settled = false;
      const finish = (act: () => void) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        act();
      };
      const unreachable = () => finish(() => reject(new ConnectorError(502, "service_unreachable", "서비스에 연결하지 못했습니다.")));
      let request: http.ClientRequest | undefined;
      const timer = setTimeout(() => {
        finish(() => reject(late()));
        request?.destroy();
      }, Math.max(1, until - Date.now()));
      try {
        request = (secure ? https : http).request({
          method: ask.method ?? "GET",
          hostname,
          port: url.port ? Number(url.port) : undefined,
          path: url.pathname + url.search,
          headers: {
            "User-Agent": "openhubbot",
            "Accept-Encoding": "identity",
            ...(ask.body === undefined ? {} : { "Content-Length": String(Buffer.byteLength(ask.body)) }),
            ...ask.headers,
          },
          agent: false,
          ...(target ? { lookup: createPinnedLookup(target.address, target.family) as never } : {}),
          ...(secure && !isIP(hostname) ? { servername: hostname } : {}),
        }, (response) => {
          const status = response.statusCode ?? 0;
          const headers: Record<string, string> = {};
          for (const [name, value] of Object.entries(response.headers)) {
            headers[name.toLowerCase()] = Array.isArray(value) ? value.join(", ") : value ?? "";
          }
          if (status >= 300 && status < 400) {
            response.resume();
            finish(() => reject(new ConnectorError(502, "redirect_refused", "서비스가 다른 주소로 넘기려고 해서 멈췄습니다.")));
            return;
          }
          const encoding = (headers["content-encoding"] ?? "").trim().toLowerCase();
          if (encoding && encoding !== "identity") {
            response.destroy();
            unreachable();
            return;
          }
          const chunks: Buffer[] = [];
          let size = 0;
          const stream = (headers["content-type"] ?? "").includes("text/event-stream");
          response.on("data", (chunk: Buffer) => {
            if (settled) return;
            size += chunk.length;
            if (size > MAX_BYTES) {
              finish(() => reject(new ConnectorError(502, "answer_too_large", "서비스의 답이 너무 큽니다. 범위를 좁혀 주세요.")));
              response.destroy();
              return;
            }
            chunks.push(chunk);
            if (stream && ask.enough) {
              const text = Buffer.concat(chunks).toString("utf8");
              if (ask.enough(text)) {
                finish(() => resolve({ status, headers, text }));
                response.destroy();
              }
            }
          });
          response.on("end", () => finish(() => resolve({ status, headers, text: Buffer.concat(chunks).toString("utf8") })));
          response.on("error", unreachable);
          response.on("close", unreachable);
        });
      } catch {
        unreachable();
        return;
      }
      request.on("error", unreachable);
      if (ask.body !== undefined) request.write(ask.body);
      request.end();
    });
  };
}

export interface RpcReply {
  result?: Record<string, any>;
  error?: { code?: number; message?: string; data?: any };
}

/** The reply to request `id`, from a JSON body or from an event stream. */
export function readReply(text: string, id: number): RpcReply | null {
  const fits = (raw: string): RpcReply | null => {
    try {
      const value: unknown = JSON.parse(raw);
      for (const one of Array.isArray(value) ? value : [value]) {
        // A server that refuses before it reads the id answers with null.
        if (one && typeof one === "object" && ("result" in one || "error" in one) && (one.id === id || one.id === null || one.id === undefined)) return one as RpcReply;
      }
    } catch { /* not this one */ }
    return null;
  };
  const whole = fits(text);
  if (whole) return whole;
  // The last event counts only once the blank line after it has come.
  const events = text.replace(/\r\n?/g, "\n").split("\n\n");
  for (const event of events) {
    const data = event.split("\n").filter((line) => line.startsWith("data:")).map((line) => line.slice(5).replace(/^ /, "")).join("\n");
    const found = data ? fits(data) : null;
    if (found) return found;
  }
  return null;
}

/** One parameter of a `WWW-Authenticate` header. */
export function challengeValue(header: string, name: string): string {
  return new RegExp(`(?:^|[\\s,])${name}\\s*=\\s*(?:"([^"]*)"|([^\\s,]+))`, "i").exec(header)?.slice(1).find(Boolean) ?? "";
}

/** The service wants a sign-in, or more rights than this one has. */
export class SignInNeeded extends ConnectorError {
  constructor(readonly challenge: string, readonly moreScope: boolean) {
    super(401, moreScope ? "more_rights_needed" : "sign_in_needed", moreScope ? "이 일에 필요한 권한이 없습니다." : "서비스에 다시 로그인해야 합니다.");
  }
}

export interface RemoteTool {
  name: string;
  description: string;
  read_only: boolean;
  destructive: boolean;
  schema: Record<string, any>;
}

export type Era = typeof MODERN | typeof LEGACY;

/** How one call goes out. `before` is looked at right before the call itself is sent, each time it is. */
export interface Rule {
  before: () => void;
  once: boolean;
}

/** A session belongs to whoever opened it. */
const sessionKey = (url: string, token: string) => `${url}\n${createHash("sha256").update(token).digest("hex")}`;

const headerText = (value: string) => /^[\x21-\x7e]+(?: [\x21-\x7e]+)*$/.test(value) && !value.startsWith("=?")
  ? value
  : `=?base64?${Buffer.from(value, "utf8").toString("base64")}?=`;

export function createMcpClient(send: Send, version: string) {
  const info = { name: "Openhubbot", version };
  const sessions = new Map<string, { id: string; version: string }>();
  let lastId = 0;

  async function post(url: string, token: string, body: Record<string, unknown>, headers: Record<string, string>, id: number, before?: () => void): Promise<{ answer: Answer; reply: RpcReply | null }> {
    const answer = await send(url, {
      method: "POST",
      body: JSON.stringify(body),
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json, text/event-stream",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...headers,
      },
      enough: (text) => readReply(text, id) !== null,
      ...(before ? { before } : {}),
    });
    const challenge = answer.headers["www-authenticate"] ?? "";
    if (answer.status === 401) throw new SignInNeeded(challenge, false);
    if (answer.status === 403 && /insufficient_scope/i.test(challenge)) throw new SignInNeeded(challenge, true);
    return { answer, reply: readReply(answer.text, id) };
  }

  function refused(answer: Answer): ConnectorError {
    if (answer.status === 429) return new ConnectorError(429, "service_busy", "서비스가 잠시 요청을 제한하고 있습니다.");
    let why: unknown;
    try {
      // Google says here that one of its APIs is still off, and where to switch it on.
      why = JSON.parse(answer.text)?.error?.message;
    } catch { /* not JSON */ }
    return new ConnectorError(502, `service_${answer.status}`, typeof why === "string" && why.trim() ? why.trim().slice(0, 600) : `서비스가 요청을 처리하지 못했습니다(${answer.status}).`);
  }

  async function modern(url: string, token: string, method: string, params: Record<string, unknown>, rule?: Rule) {
    const id = ++lastId;
    return await post(url, token, {
      jsonrpc: "2.0",
      id,
      method,
      params: { ...params, _meta: { [`${META}protocolVersion`]: MODERN, [`${META}clientInfo`]: info, [`${META}clientCapabilities`]: {} } },
    }, {
      "MCP-Protocol-Version": MODERN,
      "Mcp-Method": method,
      ...(typeof params.name === "string" ? { "Mcp-Name": headerText(params.name) } : {}),
    }, id, rule?.before);
  }

  async function handshake(url: string, token: string): Promise<{ id: string; version: string }> {
    const id = ++lastId;
    const { answer, reply } = await post(url, token, {
      jsonrpc: "2.0", id, method: "initialize", params: { protocolVersion: LEGACY, capabilities: {}, clientInfo: info },
    }, {}, id);
    const agreed = reply?.result?.protocolVersion;
    if (typeof agreed !== "string") {
      throw answer.status >= 400 ? refused(answer) : new ConnectorError(502, "not_mcp", "이 주소는 MCP 서버로 답하지 않습니다.");
    }
    const session = { id: answer.headers["mcp-session-id"] ?? "", version: agreed };
    if (sessions.size >= MAX_SESSIONS) sessions.clear();
    sessions.set(sessionKey(url, token), session);
    await post(url, token, { jsonrpc: "2.0", method: "notifications/initialized" }, sessionHeaders(session), 0);
    return session;
  }

  const sessionHeaders = (session: { id: string; version: string }) => ({
    "MCP-Protocol-Version": session.version,
    ...(session.id ? { "Mcp-Session-Id": session.id } : {}),
  });

  async function legacy(url: string, token: string, method: string, params: Record<string, unknown>, rule?: Rule) {
    // What goes out once only starts on a session of its own, not on one that may be gone.
    const known = rule?.once ? undefined : sessions.get(sessionKey(url, token));
    const ask = async (session: { id: string; version: string }) => {
      const id = ++lastId;
      return await post(url, token, { jsonrpc: "2.0", id, method, params }, sessionHeaders(session), id, rule?.before);
    };
    const first = await ask(known ?? await handshake(url, token));
    // 404 says that the session is gone and nothing was done.
    if (!known || first.answer.status !== 404) return first;
    return await ask(await handshake(url, token));
  }

  function resultOf({ answer, reply }: { answer: Answer; reply: RpcReply | null }): Record<string, any> {
    if (reply?.result) return reply.result;
    if (reply?.error) {
      if (reply.error.code === -32021) {
        throw new ConnectorError(409, "service_wants_approval", "서비스가 이 일은 본인이 직접 승인해야 한다고 답했습니다.");
      }
      throw new ConnectorError(422, "service_refused", String(reply.error.message ?? "서비스가 거절했습니다.").slice(0, 600));
    }
    throw answer.status >= 400 ? refused(answer) : new ConnectorError(502, "not_mcp", "서비스의 답을 읽지 못했습니다.");
  }

  async function call(url: string, token: string, era: Era, method: string, params: Record<string, unknown>, rule?: Rule) {
    return resultOf(await (era === MODERN ? modern : legacy)(url, token, method, params, rule));
  }

  return {
    /** Every tool of the server, and the revision it speaks. Listing changes nothing, so both revisions may be tried. */
    async tools(url: string, token: string): Promise<{ era: Era; tools: RemoteTool[] }> {
      let era: Era = MODERN;
      let page: Record<string, any>;
      try {
        page = await call(url, token, MODERN, "tools/list", {});
      } catch (error) {
        if (error instanceof SignInNeeded || (error instanceof ConnectorError && ["service_busy", "service_timeout", "service_unreachable", "address_refused", "redirect_refused", "https_only", "answer_too_large"].includes(error.code))) throw error;
        era = LEGACY;
        sessions.delete(sessionKey(url, token));
        page = await call(url, token, LEGACY, "tools/list", {});
      }
      const found: RemoteTool[] = [];
      for (let pages = 1; ; pages += 1) {
        for (const tool of Array.isArray(page.tools) ? page.tools : []) {
          if (!tool || typeof tool.name !== "string" || !tool.name || tool.name.length > 128) continue;
          found.push({
            name: tool.name,
            description: typeof tool.description === "string" ? tool.description : "",
            read_only: tool.annotations?.readOnlyHint === true,
            destructive: tool.annotations?.destructiveHint !== false && tool.annotations?.readOnlyHint !== true,
            schema: tool.inputSchema && typeof tool.inputSchema === "object" ? tool.inputSchema : {},
          });
        }
        if (typeof page.nextCursor !== "string" || !page.nextCursor || pages >= MAX_PAGES || found.length >= MAX_TOOLS) break;
        page = await call(url, token, era, "tools/list", { cursor: page.nextCursor });
      }
      return { era, tools: found.slice(0, MAX_TOOLS) };
    },

    /** One call. It is sent a second time only where the old session was gone, and never with `once`. */
    async callTool(url: string, token: string, era: Era, name: string, args: Record<string, unknown>, rule?: Rule): Promise<Record<string, any>> {
      const result = await call(url, token, era, "tools/call", { name, arguments: args }, rule);
      if (result.resultType === "input_required") {
        throw new ConnectorError(409, "service_wants_approval", "서비스가 이 일은 본인이 직접 승인해야 한다고 답했습니다.");
      }
      return result;
    },
  };
}

export type McpClient = ReturnType<typeof createMcpClient>;
