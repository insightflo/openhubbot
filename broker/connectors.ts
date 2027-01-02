/**
 * Services HubBot itself is connected to: Google, Notion, Linear, or any
 * other MCP server the owner gives the address of.
 *
 *   - Only the owner connects, changes and disconnects (the routes check that).
 *   - Keys and refresh tokens lie in the vault as entries of the hub's own.
 *     No bot, no page and no log ever gets one, and HubBot's model does not
 *     either: it names a tool, and the hub makes the call.
 *   - A tool counts as a read only when the service marks it so and the owner
 *     can trust that: a listed service, or an address the owner vouched for.
 *     Everything else is a change, and HubBot puts each change on a card.
 *   - What a service answers is somebody's text. It is handed on as data, cut
 *     to size, kept a few minutes in memory at most, and never logged.
 *
 * Runtime dependencies are injected, so this module never imports the broker.
 * Licensed under AGPL-3.0 (see LICENSE).
 */

import type { Database } from "bun:sqlite";
import { createHash, randomUUID, timingSafeEqual } from "node:crypto";
import { type SignIn, type Tokens, createSignIns } from "./connector_oauth";
import { type Service, type ServicePart, SERVICES, serviceById } from "./connector_services";
import { ConnectorError, type Era, type RemoteTool, type Send, SignInNeeded, createMcpClient } from "./mcp_client";

const START_MS = 15 * 60_000;
const MAX_STARTED = 20;
const MAX_CONNECTIONS = 20;
/** A token is renewed this long before it runs out. */
const LEAD_MS = 60_000;
const TOOLS_FRESH_MS = 24 * 60 * 60_000;
const ANSWER_KEPT_MS = 5 * 60_000;
const MAX_KEPT = 20;
const MAX_KEPT_CHARS = 400_000;
const PAGE_CHARS = 2_800;
const MAX_ARGS_CHARS = 20_000;
/** What HubBot is told at once; more would be written down on its side. */
const MAX_SCHEMA_CHARS = 2_600;
const LIST_CHARS = 3_000;
const HOW = "연결된 서비스가 없습니다. 웹 대시보드의 허브봇 설정 '연결된 서비스'에서 대표가 직접 연결합니다.";
const KEY = /^[\x21-\x7e]{8,4096}$/;

interface Part {
  key: string;
  label: string;
  url: string;
  era: Era;
  tools: RemoteTool[];
  listed_at: number;
  /** Why this part cannot be used, or blank. */
  problem: string;
}

interface Row {
  hub_id: string;
  id: string;
  service: string;
  name: string;
  auth: "oauth" | "key" | "none";
  sign_in_json: string;
  parts_json: string;
  account: string;
  changes: number;
  trusted: number;
  needs_sign_in: number;
  created_at: string;
  updated_at: string;
  used_at: string | null;
  /** New with every sign-in and every switch the owner turns. */
  revision: string;
}

interface Started {
  hash: string;
  until: number;
  verifier: string;
  secret: string;
  redirect: string;
  signIn: SignIn;
  service: Service | null;
  parts: { key: string; label: string; url: string }[];
  name: string;
  changes: boolean;
  /** The connection this sign-in renews, as it was when the owner set out. */
  renews: Row | null;
}

export interface ConnectorsDeps {
  db: Database;
  hubId?: string;
  version: string;
  send: Send;
  /** Whether the owner's browser may be sent there. */
  mayOpen: (address: string) => boolean;
  vault: {
    /** Throws where nothing could be stored. */
    ready: () => void;
    store: (name: string, label: string, value: string) => void;
    use: (name: string, by: string) => string;
    remove: (name: string) => void;
  };
  services?: readonly Service[];
  now?: () => number;
}

/** What a turn of HubBot has read from so far, and the words its person wrote. */
export type TurnReads = { read: Set<string>; words: string };
const NO_READS = (): TurnReads => ({ read: new Set(), words: "" });

export type Connectors = ReturnType<typeof createConnectors>;

const sha256 = (text: string) => createHash("sha256").update(text).digest("hex");
const flat = (text: string) => text.replace(/\s+/g, " ").trim();
const cut = (text: string, max: number) => (text.length <= max ? text : `${text.slice(0, max - 1).trimEnd()}…`);
/** `token`, `api_key`, `accessToken`, `X-Signature`, but not `monkey` or `author`. */
const SECRET_NAME = /(^|[-_]|access|api|client|private|user|auth)(token|key|secret|password|passwd|pwd|auth|sig|signature|code)(?=s?$|[-_])/i;
const secretName = (id: string, what: "refresh" | "client" | "key") => `connection-${id}-${what}`;

export function ensureConnectorsSchema(db: Database): void {
  db.run(`
    CREATE TABLE IF NOT EXISTS hubbot_connections (
      hub_id TEXT NOT NULL DEFAULT 'default',
      id TEXT NOT NULL,
      service TEXT NOT NULL,
      name TEXT NOT NULL,
      auth TEXT NOT NULL,
      sign_in_json TEXT NOT NULL DEFAULT '{}',
      parts_json TEXT NOT NULL DEFAULT '[]',
      account TEXT NOT NULL DEFAULT '',
      changes INTEGER NOT NULL DEFAULT 0,
      trusted INTEGER NOT NULL DEFAULT 0,
      needs_sign_in INTEGER NOT NULL DEFAULT 0,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL,
      used_at TEXT,
      revision TEXT NOT NULL,
      PRIMARY KEY (hub_id, id)
    )
  `);
}

/** What a tool result says, as one text. */
export function resultText(result: Record<string, any>): string {
  const parts: string[] = [];
  for (const one of Array.isArray(result.content) ? result.content : []) {
    if (one?.type === "text" && typeof one.text === "string") {
      let text = one.text;
      try {
        // Pretty-printed JSON spends most of its room on spaces.
        const value: unknown = JSON.parse(text);
        if (value && typeof value === "object") text = JSON.stringify(value);
      } catch { /* plain text */ }
      parts.push(text);
    } else if (one?.type === "resource_link") parts.push(`[${flat(String(one.name ?? "file"))}] ${String(one.uri ?? "")}`);
    else if (one?.type === "resource" && typeof one.resource?.text === "string") parts.push(one.resource.text);
    else if (one?.type) parts.push(`[${String(one.type)} ${String(one.mimeType ?? one.resource?.mimeType ?? "")}]`.replace(" ]", "]"));
  }
  if (!parts.length && result.structuredContent !== undefined) parts.push(JSON.stringify(result.structuredContent));
  return parts.join("\n").trim();
}

/** `search_threads(query, pageSize?)`: enough to call most tools without asking for more. */
export function signature(tool: RemoteTool): string {
  const known = tool.schema.properties && typeof tool.schema.properties === "object" ? Object.keys(tool.schema.properties) : [];
  const required = new Set(Array.isArray(tool.schema.required) ? tool.schema.required : []);
  const shown = [...known.filter((name) => required.has(name)), ...known.filter((name) => !required.has(name)).slice(0, 4)];
  const rest = known.length > shown.length ? ", …" : "";
  return `${tool.name}(${shown.map((name) => (required.has(name) ? name : `${name}?`)).join(", ")}${rest})`;
}

/** The schema as the model needs it: no long prose, and never more than it can hold. */
export function shortSchema(schema: Record<string, any>): unknown {
  const at = (max: number) => {
    const walk = (value: unknown, key = ""): unknown => {
      if (typeof value === "string") return key === "description" ? cut(flat(value), max) : value;
      if (Array.isArray(value)) return value.map((one) => walk(one));
      if (!value || typeof value !== "object") return value;
      return Object.fromEntries(Object.entries(value).filter(([name]) => !name.startsWith("x-") && name !== "title").map(([name, one]) => [name, walk(one, name)]));
    };
    return walk(schema);
  };
  for (const max of [240, 100, 40]) {
    const short = at(max);
    if (JSON.stringify(short).length <= MAX_SCHEMA_CHARS) return short;
  }
  // Names and types, what is required first, as many as fit.
  const properties = (schema.properties ?? {}) as Record<string, any>;
  const required = (Array.isArray(schema.required) ? schema.required : []).filter((name) => typeof name === "string" && Object.hasOwn(properties, name)) as string[];
  const names = [...new Set([...required, ...Object.keys(properties)])];
  const short = { type: "object", required: [] as string[], properties: {} as Record<string, { type: string }> };
  for (const name of names) {
    short.properties[name] = { type: typeof properties[name]?.type === "string" ? properties[name].type : "object" };
    if (required.includes(name)) short.required.push(name);
    if (JSON.stringify(short).length <= MAX_SCHEMA_CHARS) continue;
    delete short.properties[name];
    short.required = short.required.filter((one) => one !== name);
    break;
  }
  return short;
}

/**
 * Whether these arguments are a few unbroken phrases of the person's own, each
 * in an argument that the tool names. No numbers, switches, lists or blanks at
 * the ends: those could spell out something else.
 */
export function onlyOwnWords(args: Record<string, unknown>, words: string, schema: Record<string, any>): boolean {
  const named = schema.properties && typeof schema.properties === "object" ? schema.properties : {};
  const all = Object.entries(args);
  return all.length <= 3 && all.every(([key, value]) =>
    Object.hasOwn(named, key) && typeof value === "string" && value.length >= 2 && value === value.trim() && words.includes(value));
}

export function createConnectors(deps: ConnectorsDeps) {
  const { db } = deps;
  const hubId = deps.hubId ?? "default";
  const now = deps.now ?? Date.now;
  const services = deps.services ?? SERVICES;
  const find = (id: string) => (deps.services ? services.find((one) => one.id === id) ?? null : serviceById(id));
  const mcp = createMcpClient(deps.send, deps.version);
  const signIns = createSignIns(deps.send);
  ensureConnectorsSchema(db);

  /** Access tokens live here alone. After a restart each is renewed once. */
  const access = new Map<string, Tokens>();
  const renewing = new Map<string, Promise<string>>();
  const started = new Map<string, Started>();
  const kept = new Map<string, { text: string; at: number }>();

  // --- Rows ------------------------------------------------------------------

  const rows = () => db.query("SELECT * FROM hubbot_connections WHERE hub_id = ? ORDER BY created_at, id").all(hubId) as Row[];
  const row = (id: string) => db.query("SELECT * FROM hubbot_connections WHERE hub_id = ? AND id = ?").get(hubId, id) as Row | null;
  /** Whether the owner left the connection as it was when `one` was read. */
  const isSame = (one: Row) => row(one.id)?.revision === one.revision;
  const changedMeanwhile = () => new ConnectorError(409, "connection_changed", "그사이 연결이 바뀌어 보내지 않았습니다. 다시 시도해 주세요.");
  /** A change went out, and the answer does not say whether it was done. */
  const nobodyKnows = () => new ConnectorError(502, "service_result_unknown", "서비스에 보냈지만 로그인이 끝났다는 답이 와서, 반영되었는지 알 수 없습니다. 먼저 서비스에서 반영 여부를 확인해 주세요.");
  const partsOf = (one: Row) => JSON.parse(one.parts_json) as Part[];
  const signInOf = (one: Row) => JSON.parse(one.sign_in_json) as SignIn;

  function mustHave(id: unknown): Row {
    const one = typeof id === "string" ? row(id.trim()) : null;
    if (!one) throw new ConnectorError(404, "no_such_connection", "그런 연결이 없습니다.");
    return one;
  }

  function patch(id: string, change: Partial<Row>): void {
    const names = Object.keys(change) as (keyof Row)[];
    db.run(
      `UPDATE hubbot_connections SET ${names.map((name) => `${name} = ?`).join(", ")}, updated_at = ? WHERE hub_id = ? AND id = ?`,
      [...names.map((name) => change[name] as string | number | null), new Date(now()).toISOString(), hubId, id],
    );
  }

  const forget = (id: string) => {
    for (const key of kept.keys()) if (key.startsWith(`${id}\n`)) kept.delete(key);
  };

  // --- What may be used --------------------------------------------------------

  const servicePart = (one: Row, key: string): ServicePart | null => find(one.service)?.parts.find((part) => part.key === key) ?? null;
  const isRead = (one: Row, tool: RemoteTool) => tool.read_only && (find(one.service) !== null || one.trusted === 1);

  /**
   * The very thing a card shows: this connection since its last sign-in, this
   * address, and this tool with what it takes. The id alone could be another
   * connection's by the time the owner says yes.
   */
  const identity = (one: Row, part: Part, tool: RemoteTool) =>
    sha256(JSON.stringify([one.id, one.revision, part.key, part.url, tool.name, tool.schema, tool.read_only, tool.destructive]));

  const offered = (one: Row, part: Part) => part.tools.filter((tool) => !servicePart(one, part.key)?.without?.includes(tool.name));
  const usable = (one: Row, part: Part) => offered(one, part).filter((tool) => one.changes === 1 || isRead(one, tool));

  /** Tools are called `gmail.search_threads` where a connection has several parts. */
  const fullName = (parts: Part[], part: Part, tool: string) => (parts.length > 1 ? `${part.key}.${tool}` : tool);

  function pick(one: Row, name: unknown): { part: Part; tool: RemoteTool } {
    const parts = partsOf(one);
    const asked = typeof name === "string" ? name.trim() : "";
    const [, key, short] = /^([a-z]+)\.(.+)$/.exec(asked) ?? [];
    const fits = parts.flatMap((part) => offered(one, part).filter((tool) => tool.name === asked || (part.key === key && tool.name === short)).map((tool) => ({ part, tool })));
    if (fits.length !== 1) {
      throw new ConnectorError(404, "no_such_tool", fits.length ? "같은 이름의 도구가 여럿입니다. 앞에 서비스 이름을 붙여 주세요." : "이 연결에는 그런 도구가 없습니다. list_connections로 이름을 확인하세요.");
    }
    const [{ part, tool }] = fits;
    if (!usable(one, part).includes(tool)) {
      throw new ConnectorError(403, "changes_off", "이 연결은 읽기만 허용되어 있습니다. 대표가 설정의 '연결된 서비스'에서 바꾸기를 켜야 합니다.");
    }
    return { part, tool };
  }

  // --- Tokens ------------------------------------------------------------------

  function keep(id: string, name: string, tokens: Tokens): void {
    deps.vault.store(secretName(id, "refresh"), `${name} 로그인 (허브봇 연결)`, tokens.refresh || tokens.access);
  }

  const clientSecret = (one: Row) => (signInOf(one).client_auth === "none" ? "" : deps.vault.use(secretName(one.id, "client"), "hubbot-connection"));

  async function renew(one: Row): Promise<string> {
    const running = renewing.get(one.id);
    if (running) return await running;
    const work = (async () => {
      const signIn = signInOf(one);
      const refresh = deps.vault.use(secretName(one.id, "refresh"), "hubbot-connection");
      try {
        const tokens = await signIns.renew(signIn, clientSecret(one), refresh, now());
        // Disconnected or signed in anew while the service was answering.
        if (!isSame(one)) throw changedMeanwhile();
        if (tokens.refresh !== refresh) keep(one.id, one.name, tokens);
        access.set(one.id, tokens);
        return tokens.access;
      } catch (error) {
        if (error instanceof SignInNeeded && isSame(one)) {
          access.delete(one.id);
          patch(one.id, { needs_sign_in: 1 });
        }
        throw error;
      }
    })();
    renewing.set(one.id, work);
    try {
      return await work;
    } finally {
      renewing.delete(one.id);
    }
  }

  async function token(one: Row, fresh = false): Promise<string> {
    // What the vault holds under this name may be a newer connection's by now.
    if (!isSame(one)) throw changedMeanwhile();
    if (one.auth === "none") return "";
    if (one.auth === "key") return deps.vault.use(secretName(one.id, "key"), "hubbot-connection");
    if (one.needs_sign_in === 1) throw new SignInNeeded("", false);
    const held = access.get(one.id);
    if (held && !fresh && (held.until === 0 || held.until - LEAD_MS > now())) return held.access;
    if (!signInOf(one).access_only) return await renew(one);
    if (held || fresh) throw new SignInNeeded("", false);
    return deps.vault.use(secretName(one.id, "refresh"), "hubbot-connection");
  }

  /**
   * A read that is answered with 401 is asked again with a new token. Of a
   * change that went out (`once`) nobody can tell then whether the service did
   * it first, so it ends there. The token is renewed for what comes next.
   */
  async function withToken<T>(one: Row, use: (token: string) => Promise<T>, once: () => boolean = () => false): Promise<T> {
    try {
      return await use(await token(one));
    } catch (error) {
      if (!(error instanceof SignInNeeded) || error.moreScope || one.auth !== "oauth" || row(one.id)?.needs_sign_in === 1) throw error;
    }
    if (once()) {
      await token(one, true).catch((error: unknown) => {
        if (!(error instanceof ConnectorError)) throw error;
      });
      throw nobodyKnows();
    }
    try {
      return await use(await token(one, true));
    } catch (error) {
      if (error instanceof SignInNeeded && !error.moreScope && isSame(one)) patch(one.id, { needs_sign_in: 1 });
      throw error;
    }
  }

  // --- Tools -------------------------------------------------------------------

  const slim = (tools: RemoteTool[]) => tools.map((tool) => ({
    ...tool,
    description: cut(flat(tool.description), 600),
    schema: shortSchema(tool.schema) as Record<string, any>,
  }));

  /** One part of a connection, looked at with this token. What goes wrong is written on the part. */
  async function look(part: { key: string; label: string; url: string }, bearer: string, check: ServicePart["check"]): Promise<Part> {
    try {
      const { era, tools } = await mcp.tools(part.url, bearer);
      if (!tools.length) throw new ConnectorError(502, "no_tools", "쓸 수 있는 도구가 없습니다.");
      if (check) {
        const result = await mcp.callTool(part.url, bearer, era, check.tool, check.args);
        if (result.isError === true) throw new ConnectorError(502, "check_failed", cut(flat(resultText(result)), 300) || "시험 읽기가 되지 않았습니다.");
      }
      return { ...part, era, tools: slim(tools), listed_at: now(), problem: "" };
    } catch (error) {
      if (!(error instanceof ConnectorError)) throw error;
      return { ...part, era: "2026-07-28", tools: [], listed_at: now(), problem: cut(error.message, 300) };
    }
  }

  /** A service may gain or lose tools. The old list stays when the new one cannot be had. */
  async function refreshTools(one: Row): Promise<void> {
    const parts = partsOf(one);
    if (one.needs_sign_in === 1 || parts.every((part) => part.tools.length > 0 && now() - part.listed_at < TOOLS_FRESH_MS)) return;
    const next = await withToken(one, async (bearer) => await Promise.all(parts.map(async (part) => {
      const seen = await look(part, bearer, part.problem ? servicePart(one, part.key)?.check : undefined);
      return seen.problem && part.tools.length ? { ...part, listed_at: now() } : seen;
    })));
    if (isSame(one) && row(one.id)?.parts_json === one.parts_json) patch(one.id, { parts_json: JSON.stringify(next) });
  }

  // --- The owner's side ---------------------------------------------------------

  function shown(one: Row): Record<string, unknown> {
    const parts = partsOf(one);
    return {
      id: one.id,
      service: one.service,
      name: one.name,
      account: one.account,
      changes: one.changes === 1,
      trusted: one.trusted === 1,
      listed: find(one.service) !== null,
      needs_sign_in: one.needs_sign_in === 1,
      signs_in: one.auth === "oauth",
      address: find(one.service) ? "" : parts[0]?.url ?? "",
      parts: parts.map((part) => ({
        key: part.key,
        label: part.label,
        problem: part.problem,
        reads: usable(one, part).filter((tool) => isRead(one, tool)).length,
        changes: usable(one, part).filter((tool) => !isRead(one, tool)).length,
      })),
      created_at: one.created_at,
      used_at: one.used_at,
    };
  }

  function freeId(base: string): string {
    const clean = base.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 24) || "service";
    for (let count = 1; ; count += 1) {
      const id = count === 1 ? clean : `${clean}-${count}`;
      if (!row(id)) return id;
    }
  }

  function add(one: { id: string; service: string; name: string; auth: Row["auth"]; signIn?: SignIn; parts: Part[]; account?: string; changes: boolean }): void {
    const at = new Date(now()).toISOString();
    db.run(
      `INSERT INTO hubbot_connections (hub_id, id, service, name, auth, sign_in_json, parts_json, account, changes, created_at, updated_at, revision)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
       ON CONFLICT(hub_id, id) DO UPDATE SET auth = excluded.auth, sign_in_json = excluded.sign_in_json, parts_json = excluded.parts_json, account = excluded.account,
         changes = excluded.changes, needs_sign_in = 0, updated_at = excluded.updated_at, revision = excluded.revision`,
      [hubId, one.id, one.service, one.name, one.auth, JSON.stringify(one.signIn ?? {}), JSON.stringify(one.parts), one.account ?? "", one.changes ? 1 : 0, at, at, randomUUID()],
    );
    forget(one.id);
  }

  function nameFrom(value: unknown, fallback: string): string {
    const name = typeof value === "string" ? flat(value) : "";
    if (name.length > 40 || /[\p{Cc}\p{Cf}]/u.test(name)) throw new ConnectorError(400, "invalid_name", "이름은 40자까지 쓸 수 있습니다.");
    return name || fallback;
  }

  return {
    services: () => services.map((service) => ({
      id: service.id,
      name: service.name,
      about: service.about,
      parts: service.parts.map(({ key, label }) => ({ key, label })),
      own_client: service.ownClient ? { page: service.ownClient.page } : null,
    })),

    list: () => rows().map(shown),

    /** What must never appear in a trace, next to what the vault already names. */
    secrets: (): string[] => [...access.values()].map((tokens) => tokens.access),

    /**
     * The owner picked a service, gave an address, or signs in again.
     * Returns the service's own page to open, or the finished connection when
     * the service needs no sign-in.
     */
    async start(body: Record<string, unknown>, redirect: string): Promise<{ open: string } | { connection: Record<string, unknown> }> {
      const old = body.connection === undefined ? null : mustHave(body.connection);
      if (!old && rows().length >= MAX_CONNECTIONS) throw new ConnectorError(409, "too_many", `연결은 ${MAX_CONNECTIONS}개까지 둘 수 있습니다.`);
      const service = find(old ? old.service : String(body.service ?? ""));
      if (!service && !old && body.service !== undefined && body.service !== "custom") throw new ConnectorError(400, "no_such_service", "목록에 없는 서비스입니다.");
      const changes = body.changes === undefined ? old?.changes === 1 : body.changes === true;
      deps.vault.ready();

      let parts: { key: string; label: string; url: string }[];
      if (service) {
        const before = old ? partsOf(old).map((part) => part.key) : service.parts.map((part) => part.key);
        const asked = Array.isArray(body.parts) ? body.parts : before;
        parts = service.parts.filter((part) => asked.includes(part.key)).map(({ key, label, url }) => ({ key, label: label.ko, url }));
        if (!parts.length) throw new ConnectorError(400, "no_parts", "연결할 것을 하나 이상 골라 주세요.");
      } else if (old) {
        parts = partsOf(old).map(({ key, label, url }) => ({ key, label, url }));
      } else {
        const given = typeof body.url === "string" ? body.url.trim() : "";
        if (!URL.canParse(given) || given.length > 2_000 || new URL(given).username || new URL(given).password || new URL(given).hash) {
          throw new ConnectorError(400, "invalid_url", "서비스가 알려 준 MCP 주소를 그대로 넣어 주세요.");
        }
        const url = new URL(given);
        if ([...url.searchParams.keys()].some((name) => SECRET_NAME.test(name))) {
          throw new ConnectorError(400, "secret_in_url", "주소에 키가 들어 있습니다. 키는 '접근 키' 칸에 넣어 주세요.");
        }
        parts = [{ key: "main", label: nameFrom(body.name, url.hostname), url: url.toString() }];
      }
      const name = old?.name ?? nameFrom(body.name, service?.name ?? parts[0]!.label);

      // An access key the owner got from the service.
      const key = typeof body.key === "string" ? body.key.trim() : "";
      if (key) {
        if (service) throw new ConnectorError(400, "no_key_here", "이 서비스는 키 없이 로그인으로 연결합니다.");
        if (!KEY.test(key)) throw new ConnectorError(400, "invalid_key", "접근 키의 형식이 올바르지 않습니다.");
        const seen = await look(parts[0]!, key, undefined);
        if (seen.problem) throw new ConnectorError(422, "not_connected", seen.problem);
        if (old && !isSame(old)) throw changedMeanwhile();
        const id = old?.id ?? freeId(name);
        db.transaction(() => {
          deps.vault.store(secretName(id, "key"), `${name} 접근 키 (허브봇 연결)`, key);
          add({ id, service: "custom", name, auth: "key", parts: [seen], changes });
        })();
        return { connection: shown(row(id)!) };
      }

      // Does it need a sign-in at all, and what does it ask for?
      let challenge = "";
      if (!service) {
        try {
          const { era, tools } = await mcp.tools(parts[0]!.url, "");
          if (old) throw new ConnectorError(409, "no_sign_in", "이 서비스는 로그인 없이 쓰는 곳입니다.");
          if (!tools.length) throw new ConnectorError(422, "no_tools", "쓸 수 있는 도구가 없습니다.");
          const id = freeId(name);
          add({ id, service: "custom", name, auth: "none", parts: [{ ...parts[0]!, era, tools: slim(tools), listed_at: now(), problem: "" }], changes });
          return { connection: shown(row(id)!) };
        } catch (error) {
          if (!(error instanceof SignInNeeded)) throw error;
          challenge = error.challenge;
        }
      }
      const found = await signIns.find(parts[0]!.url, challenge);
      if (!found) throw new ConnectorError(422, "no_sign_in_server", service ? "서비스의 로그인 안내를 읽지 못했습니다. 잠시 후 다시 시도해 주세요." : "이 주소는 로그인 방법을 알려 주지 않습니다. 접근 키가 있으면 키로 연결해 주세요.");

      let own: { id: string; secret: string } | undefined;
      const clientId = typeof body.client_id === "string" ? body.client_id.trim() : "";
      if (clientId) {
        own = { id: clientId, secret: typeof body.client_secret === "string" ? body.client_secret.trim() : "" };
        if (!/^[\x21-\x7e]{3,500}$/.test(own.id) || !/^[\x21-\x7e]{0,500}$/.test(own.secret)) throw new ConnectorError(400, "invalid_client", "클라이언트 ID와 보안 비밀을 다시 확인해 주세요.");
        if (service?.ownClient && !service.ownClient.idPattern.test(own.id)) throw new ConnectorError(400, "invalid_client", `${service.name}의 클라이언트 ID가 아닙니다. 화면에 나온 ID 전체를 복사해 주세요.`);
        if (service?.ownClient && !own.secret) throw new ConnectorError(400, "invalid_client", "클라이언트 보안 비밀도 함께 넣어 주세요.");
      } else if (old && old.auth === "oauth" && signInOf(old).issuer === found.server.issuer) {
        // The client belongs to the server that made it and is never shown to another.
        own = { id: signInOf(old).client_id, secret: clientSecret(old) };
      } else if (service?.ownClient) {
        throw new ConnectorError(409, "own_client_needed", `먼저 ${service.name}에서 만든 클라이언트 ID와 보안 비밀이 필요합니다.`);
      }
      const client = await signIns.client(found.server, redirect, own);
      const rights = service
        ? service.parts.filter((part) => parts.some((one) => one.key === part.key)).flatMap((part) => part.rights(changes, found.offered))
        : found.wanted.length ? found.wanted : found.offered;
      const wantsEmail = service?.manyServers && Array.isArray(found.server.scopes_supported) && found.server.scopes_supported.includes("email");
      const signIn: SignIn = {
        issuer: String(found.server.issuer),
        authorize: String(found.server.authorization_endpoint),
        token: String(found.server.token_endpoint),
        revoke: typeof found.server.revocation_endpoint === "string" ? found.server.revocation_endpoint : "",
        names_itself: found.server.authorization_response_iss_parameter_supported === true,
        client_id: client.id,
        client_auth: client.auth,
        resource: service?.manyServers ? "" : found.resource,
        scope: [...new Set([...(wantsEmail ? ["openid", "email"] : []), ...rights])].join(" "),
      };
      if (!deps.mayOpen(signIn.authorize)) throw new ConnectorError(400, "https_only", "https 주소만 연결할 수 있습니다.");
      const { address, state, verifier } = signIns.page(signIn, redirect, service?.ask);
      for (const [hash, one] of started) if (one.until < now()) started.delete(hash);
      while (started.size >= MAX_STARTED) started.delete(started.keys().next().value!);
      const hash = sha256(state);
      started.set(hash, { hash, until: now() + START_MS, verifier, secret: client.secret, redirect, signIn, service, parts, name, changes, renews: old });
      return { open: address };
    },

    /** The service sent the owner's browser back. */
    async returned(query: URLSearchParams): Promise<Record<string, unknown>> {
      const given = sha256(query.get("state") ?? "");
      const one = started.get(given);
      const expired = new ConnectorError(400, "expired", "이 화면은 더 쓸 수 없습니다.");
      if (!one || !timingSafeEqual(Buffer.from(one.hash), Buffer.from(given))) throw expired;
      // Once only, whatever comes of it.
      started.delete(given);
      if (one.until < now()) throw expired;
      const issuer = query.get("iss");
      if (issuer === null ? one.signIn.names_itself : issuer !== one.signIn.issuer) throw new ConnectorError(400, "wrong_issuer", "다른 곳에서 온 답이라 받지 않았습니다.");
      if (query.get("error")) {
        throw query.get("error") === "access_denied"
          ? new ConnectorError(400, "declined", "서비스에서 허용하지 않으셨습니다.")
          : new ConnectorError(502, "sign_in_failed", "서비스가 로그인을 마치지 못했습니다.");
      }
      const code = query.get("code") ?? "";
      if (!code || code.length > 4_096) throw expired;
      // Another sign-in came first, or the connection is gone, maybe with a new
      // one under its name. A late answer puts nothing in its place.
      const stillThere = () => {
        if (one.renews && !isSame(one.renews)) throw new ConnectorError(409, "connection_changed", "그사이 연결이 바뀌거나 지워졌습니다. 필요하시면 다시 로그인해 주세요.");
      };
      stillThere();
      const tokens = await signIns.trade(one.signIn, one.secret, code, one.verifier, one.redirect, now());
      const granted = new Set(tokens.scope.split(/\s+/));
      const parts = await Promise.all(one.parts.map(async (part): Promise<Part> => {
        const wanted = one.service?.manyServers ? one.service.parts.find((other) => other.key === part.key)!.rights(one.changes, []) : [];
        // Google lets the owner leave single rights out on its page.
        if (wanted.some((right) => !granted.has(right))) return { ...part, era: "2026-07-28", tools: [], listed_at: now(), problem: "로그인 화면에서 이 권한을 허용하지 않으셨습니다." };
        return await look(part, tokens.access, one.service?.parts.find((other) => other.key === part.key)?.check);
      }));
      if (parts.every((part) => part.problem)) throw new ConnectorError(502, "not_connected", parts[0]!.problem);
      stillThere();
      if (one.renews?.account && tokens.account && one.renews.account !== tokens.account) {
        throw new ConnectorError(409, "other_account", `이 연결은 ${one.renews.account} 계정의 것입니다. 다른 계정은 새로 연결해 주세요.`);
      }
      const id = one.renews?.id ?? freeId(one.service?.id ?? one.name);
      db.transaction(() => {
        if (one.secret) deps.vault.store(secretName(id, "client"), `${one.name} 클라이언트 보안 비밀 (허브봇 연결)`, one.secret);
        else deps.vault.remove(secretName(id, "client"));
        keep(id, one.name, tokens);
        add({ id, service: one.service?.id ?? "custom", name: one.name, auth: "oauth", signIn: { ...one.signIn, access_only: !tokens.refresh }, parts, account: tokens.account, changes: one.changes });
      })();
      access.set(id, tokens);
      return shown(row(id)!);
    },

    /** Switches that need no new sign-in. Letting it change things where the sign-in only covers reading does. */
    change(id: string, body: Record<string, unknown>): Record<string, unknown> {
      const one = mustHave(id);
      const change: Partial<Row> = {};
      if (typeof body.changes === "boolean") {
        if (body.changes && one.changes === 0 && one.auth === "oauth") {
          const service = find(one.service);
          if (service && !service.oneRight) throw new ConnectorError(409, "sign_in_needed", "바꾸기를 켜려면 서비스에 한 번 더 로그인해야 합니다.");
        }
        change.changes = body.changes ? 1 : 0;
      }
      if (typeof body.trusted === "boolean") change.trusted = body.trusted ? 1 : 0;
      if (!Object.keys(change).length) throw new ConnectorError(400, "nothing_to_change", "바꿀 내용이 없습니다.");
      patch(id, { ...change, revision: randomUUID() });
      forget(id);
      return shown(row(id)!);
    },

    /** The hub forgets everything at once, and asks the service to cancel the sign-in. */
    async remove(id: string): Promise<{ revoked: boolean }> {
      const one = mustHave(id);
      let revoke: (() => Promise<boolean>) | null = null;
      if (one.auth === "oauth") {
        try {
          const [signIn, secret, last] = [signInOf(one), clientSecret(one), deps.vault.use(secretName(id, "refresh"), "hubbot-connection")];
          revoke = async () => await signIns.revoke(signIn, secret, last);
        } catch { /* an unreadable vault must not keep the connection alive */ }
      }
      db.transaction(() => {
        db.run("DELETE FROM hubbot_connections WHERE hub_id = ? AND id = ?", [hubId, id]);
        for (const what of ["refresh", "client", "key"] as const) deps.vault.remove(secretName(id, what));
      })();
      access.delete(id);
      forget(id);
      return { revoked: revoke ? await revoke() : false };
    },

    // --- HubBot's side ----------------------------------------------------------

    /** What HubBot can use, or the details of one tool. */
    async forHubBot(query: { connection?: string; tool?: string }, turn = NO_READS()): Promise<Record<string, unknown>> {
      if (query.tool) {
        const all = rows();
        const one = query.connection ? mustHave(query.connection) : all.length === 1 ? all[0]! : mustHave(undefined);
        const { part, tool } = pick(one, query.tool);
        turn.read.add(one.id);
        return {
          connection: one.id,
          tool: fullName(partsOf(one), part, tool.name),
          kind: isRead(one, tool) ? "read" : "change",
          name: one.name,
          part: part.label,
          account: one.account,
          // For a change: the card keeps it, and the call has to bring it along.
          identity: identity(one, part, tool),
          hard_to_undo: tool.destructive,
          does: tool.description,
          arguments: tool.schema,
        };
      }
      const all = query.connection ? [mustHave(query.connection)] : rows();
      await Promise.allSettled(all.map(refreshTools));
      const connections = all.flatMap(({ id }) => {
        const one = row(id);
        if (!one) return [];
        const parts = partsOf(one);
        // Why a part does not work is the service's own text.
        if (parts.some((part) => part.problem)) turn.read.add(id);
        const names = (read: boolean) => parts.flatMap((part) => usable(one, part).filter((tool) => isRead(one, tool) === read).map((tool) => ({ ...tool, name: fullName(parts, part, tool.name) })));
        return [{
          id,
          name: one.name,
          ...(one.account ? { account: one.account } : {}),
          ...(one.needs_sign_in === 1 ? { problem: "대표가 설정의 '연결된 서비스'에서 다시 로그인해야 합니다." } : {}),
          ...(parts.some((part) => part.problem) ? { not_working: parts.filter((part) => part.problem).map((part) => `${part.label}: ${part.problem}`) } : {}),
          read: names(true).map(signature),
          change: names(false).map(signature),
        }];
      });
      // Names alone when the signatures would not fit.
      if (JSON.stringify(connections).length > LIST_CHARS) {
        for (const one of connections) {
          one.read = one.read.map((text) => text.replace(/\(.*$/s, ""));
          one.change = one.change.map((text) => text.replace(/\(.*$/s, ""));
        }
      }
      return connections.length ? { connections } : { connections, how: HOW };
    },

    /**
     * One call for HubBot. `change` says that the owner said yes to exactly this
     * on a card, and `identity` what the card was about. `stillAsked` throws once the turn may not call any more.
     */
    async call(body: Record<string, unknown>, turn = NO_READS(), stillAsked: () => void = () => {}): Promise<Record<string, unknown>> {
      const one = mustHave(body.connection);
      const { part, tool } = pick(one, body.tool);
      const args = body.arguments ?? {};
      if (typeof args !== "object" || Array.isArray(args)) throw new ConnectorError(400, "invalid_arguments", "arguments는 JSON 객체여야 합니다.");
      const written = JSON.stringify(args);
      if (written.length > MAX_ARGS_CHARS) throw new ConnectorError(400, "invalid_arguments", "보내는 내용이 너무 깁니다.");
      const read = isRead(one, tool);
      const asChange = body.change === true;
      if (read === asChange) {
        throw new ConnectorError(409, read ? "is_a_read" : "is_a_change", read ? "읽기만 하는 도구입니다. read_connection으로 부르세요." : "무언가를 바꾸는 도구입니다. change_connection으로 부르면 확인 카드가 올라갑니다.");
      }
      const shownOnCard = identity(one, part, tool);
      if (!read && body.identity !== shownOnCard) {
        throw new ConnectorError(409, "connection_changed", "카드를 올린 뒤에 연결이나 그 도구가 바뀌어 실행하지 않았습니다. 다시 부탁해 주세요.");
      }
      // The arguments of a read go out as well. Text in a mail must not get them
      // to a server that the owner added by its address.
      if (read && !find(one.service) && [...turn.read].some((id) => id !== one.id) && !onlyOwnWords(args as Record<string, unknown>, turn.words, tool.schema)) {
        throw new ConnectorError(403, "read_elsewhere", `다른 서비스의 자료를 읽은 뒤라, ${one.name}에는 대표가 이번에 직접 쓴 말 그대로만 물을 수 있습니다(글자 인자만, 3개까지). 안 되면 ${one.name}에서 무엇을 찾을지 직접 적어 달라고 부탁하세요.`);
      }
      // What a refusal says is the service's text as well, so this comes first.
      if (read) turn.read.add(one.id);
      const offset = Number.isInteger(body.offset) && Number(body.offset) > 0 ? Number(body.offset) : 0;
      const key = `${one.id}\n${part.key}\n${tool.name}\n${written}`;
      for (const [old, { at }] of kept) if (now() - at > ANSWER_KEPT_MS) kept.delete(old);
      let text = read && offset ? kept.get(key)?.text : undefined;
      if (text === undefined) {
        // A new token, a handshake or a slow DNS answer may take a while. What the
        // owner switched off, disconnected or signed in anew by then stops the
        // call, and a change that went out never goes out again.
        let sent = false;
        const before = () => {
          stillAsked();
          const current = row(one.id);
          if (!current || current.revision !== one.revision) throw changedMeanwhile();
          const again = pick(current, fullName(partsOf(current), part, tool.name));
          if (again.part.url !== part.url || isRead(current, again.tool) !== read) throw changedMeanwhile();
          if (!read && sent) throw nobodyKnows();
          if (!read && identity(current, again.part, again.tool) !== shownOnCard) throw changedMeanwhile();
          sent = true;
        };
        const result = await withToken(
          one,
          async (bearer) => await mcp.callTool(part.url, bearer, part.era, tool.name, args as Record<string, unknown>, { before, once: !read }),
          () => sent && !read,
        );
        patch(one.id, { used_at: new Date(now()).toISOString() });
        if (!read) forget(one.id);
        text = resultText(result).slice(0, MAX_KEPT_CHARS).toWellFormed();
        if (result.isError === true) throw new ConnectorError(422, "service_refused", cut(flat(text), 600) || "서비스가 거절했습니다.");
        if (read && text.length > PAGE_CHARS && isSame(one)) {
          while (kept.size >= MAX_KEPT) kept.delete(kept.keys().next().value!);
          kept.set(key, { text, at: now() });
        }
      }
      let end = Math.min(offset + PAGE_CHARS, text.length);
      // Never through the middle of an emoji.
      if (end < text.length && /[\uD800-\uDBFF]/.test(text[end - 1]!)) end -= 1;
      const page = text.slice(offset, end).toWellFormed();
      return {
        connection: one.id,
        name: one.name,
        tool: fullName(partsOf(one), part, tool.name),
        text: page,
        total_chars: text.length,
        ...(end < text.length ? { next_offset: end } : {}),
      };
    },
  };
}
