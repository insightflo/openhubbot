// What the owner does while a call waits for a new token, for a handshake or for
// its turn to go out. A real server and the real door out; the server holds an
// answer back until the owner is done. Run by tests/test_hubbot_connections.py.
import { Database } from "bun:sqlite";
import assert from "node:assert/strict";
import { createConnectors } from "../../broker/connectors";
import { ConnectorError, type Send, createSend, mayOpen } from "../../broker/mcp_client";

const tool = (name: string, readOnlyHint: boolean) => ({ name, description: name, annotations: { readOnlyHint, destructiveHint: false }, inputSchema: { type: "object", properties: { text: { type: "string" } } } });
const READ = tool("find", true);
const CHANGE = tool("add", false);

let served = 0;
let good = "none yet";
let old = false;
/** The server takes no refresh token any more. */
let refuses = false;
let tools = [READ, CHANGE];
/** Calls that reached the server, with the token they came with. */
const calls: string[] = [];
/** The server's answer to the next request like this waits here. */
let hold: { at: (path: string, method: string) => boolean; reached: () => void; go: Promise<void> } | null = null;
let onCall: (() => Response | null) | null = null;

const server = Bun.serve({
  port: 0,
  async fetch(request) {
    const { pathname } = new URL(request.url);
    const body = request.method === "POST" ? await request.text() : "";
    const rpc = body.startsWith("{") ? JSON.parse(body) : {};
    if (hold?.at(pathname, rpc.method ?? "")) {
      const { reached, go } = hold;
      hold = null;
      reached();
      await go;
    }
    if (pathname === "/.well-known/oauth-protected-resource/mcp") return Response.json({ resource: `${base}/mcp`, authorization_servers: [base] });
    if (pathname === "/.well-known/oauth-authorization-server") {
      return Response.json({ issuer: base, authorization_endpoint: `${base}/authorize`, token_endpoint: `${base}/token`, registration_endpoint: `${base}/register`, code_challenge_methods_supported: ["S256"], token_endpoint_auth_methods_supported: ["none"] });
    }
    if (pathname === "/register") return Response.json({ client_id: "client-1", token_endpoint_auth_method: "none" }, { status: 201 });
    if (pathname === "/token" && refuses) return Response.json({ error: "invalid_grant" }, { status: 400 });
    if (pathname === "/token") {
      good = `access-token-${++served}`;
      return Response.json({ access_token: good, refresh_token: `refresh-token-${served}`, token_type: "Bearer", expires_in: 3600 });
    }
    if (pathname !== "/mcp") return new Response("", { status: 404 });
    const token = (request.headers.get("authorization") ?? "").replace("Bearer ", "");
    if (rpc.method === "tools/call") {
      calls.push(token);
      const own = onCall?.();
      if (own) return own;
    }
    if (token !== good) return new Response("{}", { status: 401, headers: { "WWW-Authenticate": `Bearer resource_metadata="${base}/.well-known/oauth-protected-resource/mcp"` } });
    const say = (result: unknown, headers = {}) => Response.json({ jsonrpc: "2.0", id: rpc.id, result }, { headers });
    if (old && rpc.method === "initialize") return say({ protocolVersion: "2025-06-18", capabilities: {} }, { "Mcp-Session-Id": "s1" });
    if (old && !request.headers.get("mcp-session-id")) return Response.json({ jsonrpc: "2.0", id: null, error: { code: -32000, message: "no session" } }, { status: 400 });
    if (rpc.id === undefined) return new Response("", { status: 202 });
    return say(rpc.method === "tools/list" ? { tools } : { content: [{ type: "text", text: "done" }] });
  },
});
const base = `http://127.0.0.1:${server.port}`;
const hosts = new Set([`127.0.0.1:${server.port}`]);

const BACK = "https://hub.example/connections/callback";
let clock = Date.now();
const real = createSend(hosts);
/** Something to wait for at the door itself, as a slow name server would be. */
let atTheDoor: (() => Promise<void>) | null = null;
const send: Send = async (url, ask) => {
  if (atTheDoor && ask?.before) await atTheDoor();
  return await real(url, ask);
};

async function connected() {
  const vault = new Map<string, string>();
  const connectors = createConnectors({
    db: new Database(":memory:"), version: "1", send, mayOpen: (address) => mayOpen(address, hosts), now: () => clock,
    vault: { ready: () => {}, store: (name, _, value) => void vault.set(name, value), use: (name) => vault.get(name)!, remove: (name) => void vault.delete(name) },
  });
  const signIn = async (body: Record<string, unknown>) => {
    const answer = await connectors.start(body, BACK);
    assert("open" in answer);
    await connectors.returned(new URLSearchParams({ code: "code", state: new URL(answer.open).searchParams.get("state")!, iss: base }));
  };
  await signIn({ url: `${base}/mcp`, name: "notes", changes: true });
  connectors.change("notes", { trusted: true });
  return { connectors, signIn };
}

type Kit = Awaited<ReturnType<typeof connected>>;
/** What a card for the change would be about right now. */
const onCard = async ({ connectors }: Kit) => (await connectors.forHubBot({ connection: "notes", tool: "add" })).identity;
const call = async (kit: Kit, change: boolean, stillAsked?: () => void, identity?: unknown) => {
  try {
    return (await kit.connectors.call({ connection: "notes", tool: change ? "add" : "find", arguments: { text: "x" }, change, ...(change ? { identity: identity ?? await onCard(kit) } : {}) }, undefined, stillAsked)).text;
  } catch (error) {
    assert(error instanceof ConnectorError, String(error));
    return error.code;
  }
};

const barrier = () => {
  let reached = () => {};
  let go = () => {};
  const there = new Promise<void>((resolve) => { reached = resolve; });
  const released = new Promise<void>((resolve) => { go = resolve; });
  return { reached: () => reached(), there, go: () => go(), released };
};

const owner: [string, boolean[], (kit: Kit) => unknown, string][] = [
  ["switches changes off", [true], ({ connectors }) => connectors.change("notes", { changes: false }), "connection_changed"],
  ["takes the trust back", [false], ({ connectors }) => connectors.change("notes", { trusted: false }), "connection_changed"],
  ["disconnects", [true, false], ({ connectors }) => connectors.remove("notes"), "connection_changed"],
  // The very same client and address: only the sign-in is a new one.
  ["signs in anew", [true, false], ({ signIn }) => signIn({ connection: "notes" }), "connection_changed"],
];

/** Where a call can be waiting: for its token, for the handshake of an older server, and at the door. */
const places: [string, (kit: Kit) => void, (gate: ReturnType<typeof barrier>) => void][] = [
  ["the token", () => { clock += 2 * 3600_000; }, (gate) => { hold = { at: (path) => path === "/token", reached: gate.reached, go: gate.released }; }],
  ["the handshake", () => { old = true; }, (gate) => { hold = { at: (_, method) => method === "initialize", reached: gate.reached, go: gate.released }; }],
  ["the door", () => {}, (gate) => { atTheDoor = async () => { atTheDoor = null; gate.reached(); await gate.released; }; }],
];

for (const [place, before, wait] of places) {
  for (const [what, kinds, act, code] of owner) {
    for (const change of kinds) {
      old = place === "the handshake";
      const kit = await connected();
      // A read keeps the session of the last one; a change opens its own.
      if (place === "the handshake" && !change) continue;
      before(kit);
      calls.length = 0;
      const gate = barrier();
      wait(gate);
      const answer = call(kit, change);
      await gate.there;
      await act(kit);
      gate.go();
      assert.equal(await answer, code, `${what} while ${change ? "a change" : "a read"} waits for ${place}`);
      assert.deepEqual(calls, [], `${what}: nothing went out from ${place}`);
    }
  }
}
old = false;

// Left alone, the same wait ends in the call, once.
for (const change of [true, false]) {
  const kit = await connected();
  clock += 2 * 3600_000;
  calls.length = 0;
  const gate = barrier();
  places[0]![2](gate);
  const answer = call(kit, change);
  await gate.there;
  gate.go();
  assert.equal(await answer, "done");
  assert.equal(calls.length, 1);
}

// The tool is no longer what the person said yes to.
{
  const kit = await connected();
  const gate = barrier();
  calls.length = 0;
  places[2]![2](gate);
  const answer = call(kit, true);
  await gate.there;
  tools = [READ, tool("add", true)];
  clock += 25 * 3600_000;
  await kit.connectors.forHubBot({});
  gate.go();
  assert.notEqual(await answer, "done");
  assert.deepEqual(calls, []);
  tools = [READ, CHANGE];
}

// A card waits for the press while the connection behind its name changes.
{
  const again = async (kit: Kit, url: string) => {
    await kit.connectors.remove("notes");
    await kit.signIn({ url, name: "notes", changes: true });
    kit.connectors.change("notes", { trusted: true });
  };
  const meanwhile: [string, (kit: Kit) => unknown][] = [
    ["another address under the same name", (kit) => again(kit, `${base}/mcp?team=2`)],
    ["the same address, connected anew", (kit) => again(kit, `${base}/mcp`)],
    ["the same account, signed in again", (kit) => kit.signIn({ connection: "notes" })],
    ["the same account with another client", (kit) => kit.signIn({ connection: "notes", client_id: "client-2" })],
    ["changes off and on", ({ connectors }) => { connectors.change("notes", { changes: false }); connectors.change("notes", { changes: true }); }],
    ["a tool that takes something else", async ({ connectors }) => {
      tools = [READ, { ...CHANGE, inputSchema: { type: "object", properties: { text: { type: "string" }, everyone: { type: "boolean" } } } }];
      clock += 25 * 3600_000;
      await connectors.forHubBot({});
    }],
  ];
  for (const [what, act] of meanwhile) {
    const kit = await connected();
    const card = await onCard(kit);
    await act(kit);
    calls.length = 0;
    assert.equal(await call(kit, true, undefined, card), "connection_changed", what);
    assert.equal(await call(kit, true, undefined, ""), "connection_changed", "no mark at all");
    assert.deepEqual(calls, [], what);
    // A new card is about what is there now.
    assert.equal(await call(kit, true), "done", what);
    tools = [READ, CHANGE];
  }
}

// Two sign-ins at once, and one that comes back to a connection that is gone or
// not the same any more: the late one puts nothing in its place.
{
  const out = async ({ connectors }: Kit) => {
    const answer = await connectors.start({ connection: "notes" }, BACK);
    assert("open" in answer);
    return new URLSearchParams({ code: "code", state: new URL(answer.open).searchParams.get("state")!, iss: base });
  };
  const back = async ({ connectors }: Kit, query: URLSearchParams) => {
    try {
      await connectors.returned(query);
      return "signed in";
    } catch (error) {
      if (error instanceof ConnectorError) return error.code;
      throw error;
    }
  };
  const atTheToken = (gate: ReturnType<typeof barrier>) => { hold = { at: (path) => path === "/token", reached: gate.reached, go: gate.released }; };
  const now = async (kit: Kit) => [kit.connectors.list(), await onCard(kit).catch(() => null), kit.connectors.secrets()];

  const kit = await connected();
  const [first, second] = [await out(kit), await out(kit)];
  assert.equal(await back(kit, second), "signed in");
  let kept = await now(kit);
  assert.equal(await back(kit, first), "connection_changed");
  assert.deepEqual(await now(kit), kept);

  // The same while the service is still trading the code.
  for (const act of [
    async () => assert.equal(await back(kit, await out(kit)), "signed in"),
    async () => { kit.connectors.change("notes", { changes: false }); },
    async () => { await kit.connectors.remove("notes"); },
    async () => { await kit.connectors.remove("notes"); await kit.signIn({ url: `${base}/mcp?team=2`, name: "notes" }); },
  ]) {
    if (!kit.connectors.list().length) await kit.signIn({ url: `${base}/mcp`, name: "notes", changes: true });
    const gate = barrier();
    const query = await out(kit);
    atTheToken(gate);
    const late = back(kit, query);
    await gate.there;
    await act();
    kept = await now(kit);
    gate.go();
    assert.equal(await late, "connection_changed");
    assert.deepEqual(await now(kit), kept);
  }
}

// The turn is over, or the owner shut its kind of app out.
{
  const kit = await connected();
  calls.length = 0;
  assert.equal(await call(kit, true, () => { throw new ConnectorError(409, "no_person", ""); }), "no_person");
  assert.deepEqual(calls, []);
}

// A token that the service forgot. A read is asked again with a new one. A
// change went out already, so it does not go out again; the next one does.
{
  const kit = await connected();
  calls.length = 0;
  good = "gone";
  assert.equal(await call(kit, false), "done");
  assert.equal(calls.length, 2);
  calls.length = 0;
  good = "gone";
  // This one even does the change before it answers 401.
  let done = 0;
  onCall = () => { done += 1; return null; };
  assert.equal(await call(kit, true), "service_result_unknown");
  onCall = null;
  assert.deepEqual([calls.length, done], [1, 1]);
  assert.equal(await call(kit, true), "done");
  assert.equal(calls.length, 2);
  // And between the first try of a read and the second one the owner counts too.
  calls.length = 0;
  good = "gone";
  const gate = barrier();
  places[0]![2](gate);
  const answer = call(kit, false);
  await gate.there;
  await kit.connectors.remove("notes");
  gate.go();
  assert.equal(await answer, "connection_changed");
  assert.equal(calls.length, 1);
}

// The same where the sign-in is over for good: still nobody says that it was not done.
{
  const kit = await connected();
  calls.length = 0;
  good = "gone";
  refuses = true;
  const error = await kit.connectors.call({ connection: "notes", tool: "add", arguments: { text: "x" }, change: true, identity: await onCard(kit) }).catch((one: ConnectorError) => one);
  assert(error instanceof ConnectorError);
  assert.equal(error.code, "service_result_unknown");
  assert.match(error.message, /먼저 서비스에서 반영 여부를 확인해/);
  assert.equal(calls.length, 1);
  assert.equal(kit.connectors.list()[0]!.needs_sign_in, true);
  refuses = false;
}

// No clear answer to a change: not sent again, in the new way or the old.
for (const before of [false, true]) {
  old = before;
  const kit = await connected();
  for (const status of [404, 500]) {
    calls.length = 0;
    onCall = () => new Response("", { status });
    assert.equal(await call(kit, true), `service_${status}`);
    assert.equal(calls.length, 1);
    onCall = null;
  }
}

await server.stop(true);
console.log("ok");
process.exit(0);
