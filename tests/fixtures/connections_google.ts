// Google as the hub meets it: the owner's own client, one sign-in for several
// servers, rights the owner may leave out. Every address is the real one; a
// small stand-in answers. Run by tests/test_hubbot_connections.py.
import { Database } from "bun:sqlite";
import assert from "node:assert/strict";
import { createConnectors } from "../../broker/connectors";
import { type Answer, ConnectorError, type Send, mayOpen } from "../../broker/mcp_client";

const ID = "123-abc.apps.googleusercontent.com";
const scope = (name: string) => `https://www.googleapis.com/auth/${name}`;
const asked: { url: string; body: string; auth: string }[] = [];
let leaveOut = "";
let email = "owner@example.com";
let calendarOff = false;

const say = (value: unknown, status = 200): Answer => ({ status, headers: { "content-type": "application/json" }, text: JSON.stringify(value) });
const tool = (name: string, readOnlyHint: boolean) => ({ name, description: name, annotations: { readOnlyHint, destructiveHint: false }, inputSchema: { type: "object", properties: {} } });
const TOOLS: Record<string, unknown[]> = {
  gmail: [tool("search_threads", true), tool("list_labels", true), tool("create_draft", false), tool("create_filter", false)],
  calendar: [tool("list_calendars", true), tool("list_events", true), tool("create_event", false)],
  drive: [tool("list_recent_files", true), tool("download_file_content", true)],
  tasks: [tool("list_task_lists", true), tool("create_task", false)],
};
let wanted = "";

const send: Send = async (url, ask = {}) => {
  ask.before?.();
  asked.push({ url, body: ask.body ?? "", auth: ask.headers?.Authorization ?? "" });
  const server = /^https:\/\/(gmail|calendar|drive|tasks)mcp\.googleapis\.com(\/.*)$/.exec(url);
  if (server && server[2]!.startsWith("/.well-known/oauth-protected-resource")) {
    return say({ resource: `https://${server[1]}mcp.googleapis.com/mcp/v1self`, authorization_servers: ["https://accounts.google.com/"], scopes_supported: [scope("gmail.send")] });
  }
  if (url === "https://accounts.google.com/.well-known/openid-configuration") {
    return say({
      issuer: "https://accounts.google.com", authorization_endpoint: "https://accounts.google.com/o/oauth2/v2/auth", token_endpoint: "https://oauth2.googleapis.com/token",
      revocation_endpoint: "https://oauth2.googleapis.com/revoke", scopes_supported: ["openid", "email", "profile"], code_challenge_methods_supported: ["plain", "S256"],
      token_endpoint_auth_methods_supported: ["client_secret_post", "client_secret_basic"], authorization_response_iss_parameter_supported: true,
    });
  }
  if (url === "https://oauth2.googleapis.com/token") {
    const claims = Buffer.from(JSON.stringify({ email })).toString("base64url");
    return say({ access_token: "ya29.access-token-of-google", refresh_token: "1//refresh-token-of-google", expires_in: 3599, scope: wanted.split(" ").filter((one) => one !== leaveOut).join(" "), id_token: `x.${claims}.y` });
  }
  if (url === "https://oauth2.googleapis.com/revoke") return say({});
  if (server?.[2] === "/mcp/v1self") {
    const call = JSON.parse(ask.body!);
    if (calendarOff && server[1] === "calendar") return say({ jsonrpc: "2.0", id: call.id, error: { code: 7, message: "Calendar MCP API has not been used in project 123" } }, 403);
    if (call.method === "tools/list") return say({ jsonrpc: "2.0", id: call.id, result: { tools: TOOLS[server[1]!] } });
    return say({ jsonrpc: "2.0", id: call.id, result: { content: [{ type: "text", text: "{}" }] } });
  }
  return say({ error: "not_found" }, 404);
};

const vault = new Map<string, string>();
const connectors = createConnectors({
  db: new Database(":memory:"), version: "1", send, mayOpen,
  vault: {
    ready: () => {},
    store: (name, _, value) => void vault.set(name, value),
    use: (name) => vault.get(name)!,
    remove: (name) => void vault.delete(name),
  },
});
const BACK = "https://hub.example/connections/callback";
const code = async (act: () => unknown) => {
  try {
    await act();
  } catch (error) {
    assert(error instanceof ConnectorError, String(error));
    return error.code;
  }
  return "";
};
const open = async (body: Record<string, unknown>) => {
  const answer = await connectors.start(body, BACK);
  assert("open" in answer);
  const page = new URL(answer.open);
  wanted = page.searchParams.get("scope")!;
  return page;
};
const back = async (page: URL) => await connectors.returned(new URLSearchParams({ code: "4/0abc", state: page.searchParams.get("state")!, iss: "https://accounts.google.com" }));

// The owner has to bring a client of their own, whole.
assert.equal(await code(() => connectors.start({ service: "google" }, BACK)), "own_client_needed");
assert.equal(await code(() => connectors.start({ service: "google", client_id: "123-abc", client_secret: "s" }, BACK)), "invalid_client");
assert.equal(await code(() => connectors.start({ service: "google", client_id: ID }, BACK)), "invalid_client");

// Reading only asks for rights that only read.
let page = await open({ service: "google", client_id: ID, client_secret: "GOCSPX-the-secret-value" });
assert.equal(page.origin + page.pathname, "https://accounts.google.com/o/oauth2/v2/auth");
assert.deepEqual([page.searchParams.get("access_type"), page.searchParams.get("prompt"), page.searchParams.get("resource")], ["offline", "consent", null]);
assert.deepEqual(wanted.split(" ").sort(), [
  "email", ...["calendar.calendarlist.readonly", "calendar.events.freebusy", "calendar.events.readonly", "drive.readonly", "gmail.readonly", "tasks.readonly"].map(scope), "openid",
]);
const one = await back(page) as Record<string, any>;
assert.deepEqual([one.id, one.account, one.changes, one.parts.map((part: any) => [part.key, part.reads, part.changes, part.problem])], [
  "google", "owner@example.com", false, [["gmail", 2, 0, ""], ["calendar", 2, 0, ""], ["drive", 1, 0, ""], ["tasks", 1, 0, ""]],
]);
assert.deepEqual([...vault.keys()].sort(), ["connection-google-client", "connection-google-refresh"]);
assert(asked.filter(({ url }) => url.includes("mcp.googleapis.com/mcp")).every(({ auth }) => auth === "Bearer ya29.access-token-of-google"));
assert(!asked.some(({ url, body }) => url.includes("mcp.googleapis.com") && body.includes("GOCSPX")));

const list = (await connectors.forHubBot({})).connections as Record<string, any>[];
assert.deepEqual([list[0]!.read.length, list[0]!.read[0], list[0]!.change], [6, "gmail.search_threads()", []]);
assert.equal((await connectors.call({ connection: "google", tool: "gmail.search_threads", arguments: {} })).text, "{}");
// Left out on purpose, and switched off.
for (const [tool, change, why] of [["gmail.create_filter", true, "no_such_tool"], ["drive.download_file_content", false, "no_such_tool"], ["gmail.create_draft", true, "changes_off"]] as const) {
  assert.equal(await code(() => connectors.call({ connection: "google", tool, arguments: {}, change })), why, tool);
}

// Letting it change things needs a new sign-in, with the client that is there already.
assert.equal(await code(() => connectors.change("google", { changes: true })), "sign_in_needed");
page = await open({ connection: "google", changes: true });
assert.equal(page.searchParams.get("client_id"), ID);
assert(wanted.includes(scope("gmail.modify")) && wanted.includes(scope("drive.file")) && !wanted.includes(scope("gmail.readonly")));
// On Google's page the owner leaves the tasks out, and the calendar's API is off.
leaveOut = scope("tasks");
calendarOff = true;
const two = await back(page) as Record<string, any>;
assert.deepEqual(two.parts.map((part: any) => [part.key, part.changes, Boolean(part.problem)]), [["gmail", 1, false], ["calendar", 0, true], ["drive", 0, false], ["tasks", 0, true]]);
assert.match(two.parts[1].problem, /has not been used/);

// Another account is another connection.
email = "other@example.com";
page = await open({ connection: "google" });
assert.equal(await code(() => back(page)), "other_account");
leaveOut = "";
calendarOff = false;
page = await open({ service: "google", parts: ["calendar"], client_id: ID, client_secret: "GOCSPX-the-secret-value" });
assert(!wanted.includes("gmail"));
assert.deepEqual([(await back(page)).id, connectors.list().length], ["google-2", 2]);

assert.deepEqual(await connectors.remove("google"), { revoked: true });
assert.deepEqual([...vault.keys()].sort(), ["connection-google-2-client", "connection-google-2-refresh"]);
console.log("ok");
