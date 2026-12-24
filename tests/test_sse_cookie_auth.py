"""HttpOnly ``ohb_sse`` cookie for dashboard SSE + attachment downloads.

The dashboard trades its Bearer token for a short-lived signed cookie via
``POST /api/auth/session``. CSRF boundary: the cookie is accepted ONLY on
``GET /api/stream``, ``GET /events`` and ``GET /attachments/:id``; every
state-changing request and every other GET must stay Bearer-only.
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
CANVAS_JS = REPO_ROOT / "web" / "dashboard" / "js" / "10-topology-canvas-a.js"
BOUNDARY = "----ohbSseCookieBoundary"
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x00" * 20 + b"payload"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _start_broker(db_path: Path, attachment_dir: Path, hub_token: str) -> tuple[subprocess.Popen, str]:
    port = _free_port()
    env = os.environ.copy()
    env.pop("CLAUDE_PEERS_ALLOW_INSECURE_PUBLIC", None)
    env.update({
        "CLAUDE_PEERS_HOST": "127.0.0.1",
        "CLAUDE_PEERS_PORT": str(port),
        "CLAUDE_PEERS_DB": str(db_path),
        "CLAUDE_PEERS_HUB_TOKEN": hub_token,
        "CLAUDE_PEERS_ATTACHMENT_DIR": str(attachment_dir),
        "CLAUDE_PEERS_ATTACHMENT_MAX_BYTES": "1000000",
    })
    base = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(["bun", str(BROKER_PATH)], cwd=REPO_ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    deadline = time.time() + 15.0
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"broker exited early: {proc.stderr.read() if proc.stderr else ''}")
        try:
            with urllib.request.urlopen(f"{base}/health", timeout=0.5) as resp:
                if resp.status == 200:
                    return proc, base
        except Exception:
            time.sleep(0.05)
    proc.terminate()
    raise RuntimeError("broker failed to start")


def _stop_broker(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
    if proc.stderr:
        proc.stderr.close()


class SseCookieAuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.hub_token = secrets.token_hex(32)
        cls.proc, cls.base = _start_broker(
            Path(cls.tmp.name) / "peers.db", Path(cls.tmp.name) / "attachments", cls.hub_token)

    @classmethod
    def tearDownClass(cls) -> None:
        _stop_broker(cls.proc)
        cls.tmp.cleanup()

    # --- helpers ---

    @classmethod
    def raw(cls, method: str, path: str, *, bearer: str | None = None, cookie: str | None = None,
            data: bytes | None = None, headers: dict[str, str] | None = None,
            base: str | None = None, read_body: bool = True) -> tuple[int, dict[str, str], bytes, list[str]]:
        all_headers = dict(headers or {})
        if bearer:
            all_headers["Authorization"] = f"Bearer {bearer}"
        if cookie:
            all_headers["Cookie"] = cookie
        request = urllib.request.Request(f"{base or cls.base}{path}", data=data, headers=all_headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=10) as resp:
                body = resp.read() if read_body else b""
                return resp.status, dict(resp.headers), body, resp.headers.get_all("Set-Cookie") or []
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read(), exc.headers.get_all("Set-Cookie") or []

    @classmethod
    def json_req(cls, method: str, path: str, body: dict | None = None, **kwargs) -> tuple[int, dict]:
        data = None
        headers = dict(kwargs.pop("headers", None) or {})
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        status, _, raw, _ = cls.raw(method, path, data=data, headers=headers, **kwargs)
        try:
            return status, (json.loads(raw) if raw else {})
        except json.JSONDecodeError:
            return status, {"raw": raw.decode("utf-8", errors="replace")}

    def mint(self, bearer: str | None = None, headers: dict[str, str] | None = None) -> tuple[str, str]:
        """POST /api/auth/session; returns (cookie pair, full Set-Cookie line)."""
        all_headers = {"Content-Type": "application/json", **(headers or {})}
        status, resp_headers, body, set_cookies = self.raw(
            "POST", "/api/auth/session", bearer=bearer or self.hub_token, data=b"{}", headers=all_headers)
        self.assertEqual(200, status, body)
        self.assertEqual({"ok": True, "expires_in": 3600}, json.loads(body))
        self.assertEqual("no-store", resp_headers.get("Cache-Control"))
        line = next(c for c in set_cookies if c.startswith("ohb_sse="))
        return line.split(";", 1)[0], line

    def upload(self) -> str:
        head = (f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="file"; filename="pic.png"\r\n'
                f"Content-Type: image/png\r\n\r\n").encode()
        body = head + PNG_BYTES + f"\r\n--{BOUNDARY}--\r\n".encode()
        status, _, raw, _ = self.raw("POST", "/attachments", bearer=self.hub_token, data=body,
                                     headers={"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"})
        self.assertEqual(201, status, raw)
        return json.loads(raw)["id"]

    def stream_status(self, path: str, cookie: str | None) -> int:
        status, headers, _, _ = self.raw("GET", path, cookie=cookie, read_body=False)
        if status == 200:
            self.assertIn("text/event-stream", headers.get("Content-Type", ""))
        return status

    def register_bot(self, name: str) -> str:
        status, reg = self.json_req("POST", "/register", {
            "pid": 40000 + secrets.randbelow(20000), "cwd": "/tmp", "git_root": None, "tty": None,
            "summary": f"{name} worker", "logical_name": name,
        }, bearer=self.hub_token)
        self.assertEqual(200, status, reg)
        return str(reg["id"])

    # --- issuing ---

    def test_session_sets_httponly_strict_cookie_without_raw_token(self) -> None:
        pair, line = self.mint()
        attrs = [part.strip().lower() for part in line.split(";")[1:]]
        self.assertIn("httponly", attrs)
        self.assertIn("samesite=strict", attrs)
        self.assertIn("path=/", attrs)
        self.assertIn("max-age=3600", attrs)
        self.assertNotIn("secure", attrs, "plain http must not get Secure (local hubs)")
        value = pair.split("=", 1)[1]
        self.assertNotIn(self.hub_token, value)
        payload_b64 = value.split(".", 1)[0]
        payload = json.loads(base64.urlsafe_b64decode(payload_b64 + "=" * (-len(payload_b64) % 4)))
        self.assertEqual("hub", payload["k"])
        self.assertNotIn(self.hub_token, json.dumps(payload))

    def test_https_forwarded_proto_adds_secure(self) -> None:
        _, line = self.mint(headers={"X-Forwarded-Proto": "https"})
        attrs = [part.strip().lower() for part in line.split(";")[1:]]
        self.assertIn("secure", attrs)

    def test_session_requires_bearer_even_with_valid_cookie(self) -> None:
        pair, _ = self.mint()
        status, _, _, set_cookies = self.raw("POST", "/api/auth/session", cookie=pair, data=b"{}",
                                             headers={"Content-Type": "application/json"})
        self.assertEqual(401, status)
        self.assertEqual([], set_cookies)
        status, _, _, _ = self.raw("POST", "/api/auth/session", bearer="wrong", data=b"{}",
                                   headers={"Content-Type": "application/json"})
        self.assertEqual(401, status)

    def test_delete_session_clears_cookie(self) -> None:
        status, headers, _, set_cookies = self.raw("DELETE", "/api/auth/session")
        self.assertEqual(200, status)
        line = next(c for c in set_cookies if c.startswith("ohb_sse="))
        self.assertIn("max-age=0", line.lower())
        self.assertEqual("no-store", headers.get("Cache-Control"))
        status, _, _, set_cookies = self.raw("DELETE", "/dashboard/api/auth/session",
                                             headers={"Origin": "https://evil.example"})
        self.assertEqual(403, status, "cross-origin clear still hits the Origin check")

    # --- accepted routes ---

    def test_cookie_opens_sse_streams_and_attachment_downloads(self) -> None:
        pair, _ = self.mint()
        self.assertEqual(200, self.stream_status("/api/stream", pair))
        self.assertEqual(200, self.stream_status("/dashboard/api/stream?mode=delta&last_event_id=0&epoch=x", pair))
        bot = self.register_bot("CookieEventsBot")
        self.assertEqual(200, self.stream_status(f"/events?id={bot}", pair))
        attachment = self.upload()
        for path in (f"/attachments/{attachment}", f"/dashboard/api/attachments/{attachment}?inline=1"):
            status, _, body, _ = self.raw("GET", path, cookie=pair)
            self.assertEqual(200, status, path)
            self.assertEqual(PNG_BYTES, body)
        self.assertEqual(401, self.stream_status("/api/stream", None))

    def test_peer_token_cookie_is_revoked_with_the_token(self) -> None:
        bot = self.register_bot("CookiePeerBot")
        status, issued = self.json_req("POST", f"/api/peers/{bot}/tokens", {"label": "cookie"}, bearer=self.hub_token)
        self.assertEqual(201, status, issued)
        pair, _ = self.mint(bearer=issued["token"])
        self.assertNotIn(issued["token"], pair)
        self.assertEqual(200, self.stream_status("/api/stream", pair))
        status, _ = self.json_req("DELETE", f"/api/peers/{bot}/tokens/{issued['record']['id']}", bearer=self.hub_token)
        self.assertIn(status, (200, 204))
        self.assertEqual(401, self.stream_status("/api/stream", pair))

    # --- CSRF boundary ---

    def test_cookie_alone_is_rejected_everywhere_else(self) -> None:
        pair, _ = self.mint()
        bot = self.register_bot("CsrfTargetBot")
        attachment = self.upload()
        cases = [
            ("POST", "/send-message", {"from_id": bot, "to_id": bot, "text": "csrf"}),
            ("POST", "/api/send-message", {"from_id": bot, "to_id": bot, "text": "csrf"}),
            ("PATCH", "/api/settings", {"language": "en"}),
            ("DELETE", f"/api/peers/{bot}", None),
            ("PUT", "/api/settings", {"language": "en"}),
            ("GET", "/api/peers", None),
            ("GET", "/api/auth-token", None),
            ("GET", "/snapshot", None),
            ("GET", "/dashboard/api/snapshot", None),
            ("HEAD", f"/attachments/{attachment}", None),
            ("POST", "/api/stream", {}),
            ("DELETE", f"/attachments/{attachment}", None),
        ]
        for method, path, body in cases:
            with self.subTest(method=method, path=path):
                status, payload = self.json_req(method, path, body, cookie=pair)
                self.assertEqual(401, status, payload)
        # The target bot still exists: the cookie-only DELETE did nothing.
        status, peers = self.json_req("GET", "/api/peers", bearer=self.hub_token)
        self.assertEqual(200, status)
        self.assertIn(bot, [p["id"] for p in peers["peers"]])

    def test_tampered_expired_and_foreign_cookies_are_rejected(self) -> None:
        pair, _ = self.mint()
        value = pair.split("=", 1)[1]
        payload_b64, sig = value.split(".", 1)
        flipped = sig[:-1] + ("A" if sig[-1] != "A" else "B")
        expired_payload = base64.urlsafe_b64encode(json.dumps({"k": "hub", "exp": 1}).encode()).decode().rstrip("=")
        forged_payload = base64.urlsafe_b64encode(
            json.dumps({"k": "hub", "exp": int(time.time()) + 999999}).encode()).decode().rstrip("=")
        for bad in (
            f"ohb_sse={payload_b64}.{flipped}",
            f"ohb_sse={expired_payload}.{sig}",
            f"ohb_sse={forged_payload}.{sig}",
            f"ohb_sse={payload_b64}",
            "ohb_sse=",
            f"other={value}",
        ):
            with self.subTest(cookie=bad):
                self.assertEqual(401, self.stream_status("/api/stream", bad))

    def test_cookie_minted_under_another_hub_token_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as other_dir:
            other_token = secrets.token_hex(32)
            proc, base = _start_broker(Path(other_dir) / "peers.db", Path(other_dir) / "att", other_token)
            try:
                status, _, _, set_cookies = self.raw(
                    "POST", "/api/auth/session", bearer=other_token, data=b"{}",
                    headers={"Content-Type": "application/json"}, base=base)
                self.assertEqual(200, status)
                foreign = next(c for c in set_cookies if c.startswith("ohb_sse=")).split(";", 1)[0]
            finally:
                _stop_broker(proc)
        self.assertEqual(401, self.stream_status("/api/stream", foreign))


class DashboardClientStaticTests(unittest.TestCase):
    def test_canvas_client_uses_cookie_session_not_url_token(self) -> None:
        source = CANVAS_JS.read_text(encoding="utf-8")
        self.assertNotIn("/stream?token=", source)
        self.assertNotIn("params.set('token',", source)
        self.assertNotIn("'token=' + encodeURIComponent(token)", source)
        self.assertNotIn("'?token=' + encodeURIComponent(token)", source)
        self.assertIn("/auth/session", source)
        self.assertRegex(source, re.compile(r"syncStreamSession\(\)\.then\(\(\) => refresh\(epoch\)\)"))
        self.assertIn("sessionStorage.getItem('peers_bridge.token')", source)
        self.assertIn("localStorage.removeItem('peers_bridge.token')", source, "legacy token is scrubbed on migration")
        self.assertNotIn("localStorage.setItem('peers_bridge.token'", source)
        self.assertLess(len(source.splitlines()), 2500)


# Runs the real token bootstrap block and saveToken() under node with fake Web Storage.
TOKEN_STORAGE_HARNESS = r"""
const fs = require('fs'); const vm = require('vm'); const assert = require('assert');
const boot = fs.readFileSync(process.argv[1], 'utf8');
const save = fs.readFileSync(process.argv[2], 'utf8');
function slice(src, from, to) {
  const start = src.indexOf(from), end = src.indexOf(to, start);
  if (start < 0 || end < 0) throw new Error('block not found: ' + from);
  return src.slice(start, end);
}
const code = slice(boot, "let token = '';", 'let pairLinks') + slice(save, 'function saveToken(', "$('tokenForm')")
  + '\nthis.api = { saveToken, get token() { return token; } };';
const KEY = 'peers_bridge.token';
function storage(initial, broken) {
  const data = new Map(initial === undefined ? [] : [[KEY, initial]]);
  const guard = () => { if (broken) throw new Error('blocked'); };
  return { data, getItem: k => { guard(); return data.has(k) ? data.get(k) : null; },
    setItem: (k, v) => { guard(); data.set(k, String(v)); }, removeItem: k => { guard(); data.delete(k); } };
}
function load({ session, local, broken } = {}) {
  const warnings = [];
  const ctx = { sessionStorage: storage(session, broken), localStorage: storage(local, broken),
    status: (id, message) => warnings.push(message), tokenFlowSeq: 0, tokenFlowState: {}, tokenDialogRequired: false,
    $: () => ({ close() {} }), bootstrap() {}, showToast() {}, t: (ko, en) => en };
  vm.createContext(ctx);
  vm.runInContext(code, ctx);
  return { ctx, warnings, api: ctx.api, session: () => ctx.sessionStorage.data.get(KEY), local: () => ctx.localStorage.data.get(KEY) };
}
let page = load({ session: 'fresh' });
assert.strictEqual(page.api.token, 'fresh'); assert.strictEqual(page.local(), undefined);
page = load({ local: 'legacy' });
assert.strictEqual(page.api.token, 'legacy'); assert.strictEqual(page.session(), 'legacy'); assert.strictEqual(page.local(), undefined);
page = load({ session: 'current', local: 'stale' });
assert.strictEqual(page.api.token, 'current'); assert.strictEqual(page.session(), 'current'); assert.strictEqual(page.local(), undefined);
page = load();
page.ctx.localStorage.data.set(KEY, 'stale');
page.api.saveToken('saved');
assert.strictEqual(page.api.token, 'saved'); assert.strictEqual(page.session(), 'saved'); assert.strictEqual(page.local(), undefined);
page.ctx.localStorage.data.set(KEY, 'stale');
page.api.saveToken('');
assert.strictEqual(page.api.token, ''); assert.strictEqual(page.session(), undefined); assert.strictEqual(page.local(), undefined);
assert.deepStrictEqual(page.warnings, []);
page = load({ broken: true });
assert.strictEqual(page.api.token, ''); assert.strictEqual(page.warnings.length, 1);
page.api.saveToken('memory-only');
assert.strictEqual(page.api.token, 'memory-only'); assert.strictEqual(page.warnings.length, 2);
assert.ok(page.warnings.every(w => w.startsWith('Browser storage is unavailable.')));
"""


@unittest.skipUnless(shutil.which("node"), "node is required")
class DashboardTokenStorageTests(unittest.TestCase):
    def test_token_migrates_to_session_storage_and_scrubs_local_storage(self) -> None:
        saver = REPO_ROOT / "web" / "dashboard" / "js" / "17-inspector-snippets.js"
        result = subprocess.run(["node", "-e", TOKEN_STORAGE_HARNESS, str(CANVAS_JS), str(saver)],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(0, result.returncode, result.stderr)



# Drives the real session/recovery block from 10-topology-canvas-a.js under node with fake
# fetch, timers, clock, EventSource and document, so the sleep-wake guard is tested as code.
SLEEP_WAKE_HARNESS = r"""
const fs = require('fs'); const vm = require('vm');
const src = fs.readFileSync(process.argv[1], 'utf8');
const start = src.indexOf('const STREAM_SESSION_REFRESH_MS');
const end = src.indexOf('function bootstrap()');
if (start < 0 || end < start) throw new Error('session block not found');
let now = 1000000; let timers = []; let tid = 0; const calls = []; const listeners = {};
const ctx = {
  API_BASE: '/api', token: 'tok', source: null, bootstrapInFlight: false, sessionStatus: 200,
  EventSource: { CLOSED: 2 }, Date: { now: () => now }, Promise, Math, Boolean,
  fetch: async (url, opts) => { calls.push({ method: opts.method, at: now }); return { status: ctx.sessionStatus, ok: ctx.sessionStatus < 300 }; },
  setTimeout: (fn, ms) => { const id = ++tid; timers.push({ id, at: now + ms, fn }); return id; },
  clearTimeout: id => { timers = timers.filter(t => t.id !== id); },
  setInterval: () => 1,
  setConnection: (ok, label) => { ctx.lastLabel = label || ''; },
  bootstrapCount: 0,
  document: { visibilityState: 'visible', addEventListener: (n, fn) => { listeners[n] = fn; } },
};
vm.createContext(ctx);
vm.runInContext(src.slice(start, end) + '\nfunction bootstrap() { bootstrapCount += 1; }\nthis.api = { syncStreamSession, recoverClosedStream, resetStreamRecovery, streamRecovery, streamSession };', ctx);
const api = ctx.api; const closed = { readyState: 2 };
const flush = () => new Promise(r => setImmediate(r));
async function advance(ms) {
  now += ms;
  for (;;) { const due = timers.filter(t => t.at <= now).sort((a, b) => a.at - b.at)[0]; if (!due) break; timers = timers.filter(t => t !== due); await due.fn(); await flush(); }
  await flush();
}
const out = {};
(async () => {
  out.notClosed = api.recoverClosedStream({ readyState: 0 });
  out.first = api.recoverClosedStream(closed); await advance(0);
  out.afterFirst = { posts: calls.length, boots: ctx.bootstrapCount };
  out.queuedDuringCooldown = api.recoverClosedStream(closed);
  await advance(9999); out.before10s = { posts: calls.length, boots: ctx.bootstrapCount };
  await advance(1); out.at10s = { posts: calls.length, boots: ctx.bootstrapCount };
  for (let i = 0; i < 6; i++) { api.recoverClosedStream(closed); await advance(120000); }
  out.cappedGap = api.streamRecovery.nextAt - calls[calls.length - 1].at;
  api.resetStreamRecovery(); out.afterReset = { attempts: api.streamRecovery.attempts, nextAt: api.streamRecovery.nextAt };
  ctx.sessionStatus = 401; const postsBefore = calls.length;
  api.recoverClosedStream(closed); await advance(0);
  out.revoked = api.streamSession.revoked; out.revokedLabel = ctx.lastLabel;
  out.afterRevoked = api.recoverClosedStream(closed); await advance(600000);
  out.postsAfterRevoke = calls.length - postsBefore;
  ctx.sessionStatus = 200; api.streamSession.revoked = false; await api.syncStreamSession({ force: true });
  const freshPosts = calls.length; out.freshSkip = await api.syncStreamSession(); out.freshNoPost = calls.length === freshPosts;
  listeners.visibilitychange(); await flush(); out.visibleFreshPosts = calls.length - freshPosts;
  ctx.document.visibilityState = 'hidden'; listeners.visibilitychange();
  now += 26 * 60 * 1000; ctx.document.visibilityState = 'visible'; listeners.visibilitychange(); await flush();
  out.visibleStalePosts = calls.length - freshPosts;
  const p1 = api.syncStreamSession({ force: true }); const p2 = api.syncStreamSession(); out.dedupe = p1 === p2; await p1;
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


class SleepWakeRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = CANVAS_JS.read_text(encoding="utf-8")

    def test_canvas_js_passes_node_check(self) -> None:
        result = subprocess.run(["node", "--check", str(CANVAS_JS)], capture_output=True, text=True)
        self.assertEqual(0, result.returncode, result.stderr)

    def test_no_url_token_reintroduced(self) -> None:
        self.assertNotIn("?token=", self.source)
        self.assertNotRegex(self.source, r"[?&]token=")

    def test_both_stream_error_handlers_invoke_recovery_and_onopen_resets(self) -> None:
        legacy = self.source[self.source.index("function connectLegacy("):self.source.index("function deltaStreamUrl(")]
        delta = self.source[self.source.index("function connectDelta("):self.source.index("function connect(epoch)")]
        for name, body in (("legacy", legacy), ("delta", delta)):
            onerror = re.search(r"stream\.onerror = [^\n]*", body)
            onopen = re.search(r"stream\.onopen = [^\n]*", body)
            self.assertIsNotNone(onerror, name)
            self.assertIsNotNone(onopen, name)
            self.assertIn("recoverClosedStream(stream)", onerror.group(0), name)
            self.assertIn("resetStreamRecovery()", onopen.group(0), name)
        self.assertIn("stream.readyState !== EventSource.CLOSED", self.source)

    def test_visibilitychange_refreshes_stale_cookie(self) -> None:
        self.assertIn("STREAM_SESSION_STALE_MS = 25 * 60 * 1000", self.source)
        block = self.source[self.source.index("let pageHiddenAt"):self.source.index("function bootstrap()")]
        self.assertIn("document.addEventListener('visibilitychange'", block)
        self.assertIn("syncStreamSession({ force: true })", block)

    def test_session_post_stays_bearer_only(self) -> None:
        block = self.source[self.source.index("function syncStreamSession("):self.source.index("const STREAM_RECOVERY_MIN_MS")]
        self.assertIn("Authorization: 'Bearer ' + held", block)
        self.assertNotIn("localStorage", block)

    def test_guard_behaviour_under_fake_clock(self) -> None:
        result = subprocess.run(["node", "-e", SLEEP_WAKE_HARNESS, str(CANVAS_JS)],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(0, result.returncode, result.stderr)
        out = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertFalse(out["notClosed"], "only CLOSED streams trigger recovery")
        self.assertTrue(out["first"])
        self.assertTrue(out["queuedDuringCooldown"], "a second CLOSED error queues one delayed retry")
        self.assertEqual({"posts": 1, "boots": 1}, out["afterFirst"], "first recovery mints then bootstraps immediately")
        self.assertEqual({"posts": 1, "boots": 1}, out["before10s"], "min 10s cooldown between attempts")
        self.assertEqual({"posts": 2, "boots": 2}, out["at10s"])
        self.assertEqual(60000, out["cappedGap"], "backoff caps at 60s")
        self.assertEqual({"attempts": 0, "nextAt": 0}, out["afterReset"], "onopen reset clears backoff")
        self.assertTrue(out["revoked"])
        self.assertEqual("TOKEN REQUIRED", out["revokedLabel"])
        self.assertFalse(out["afterRevoked"], "401 from POST /api/auth/session stops recovery")
        self.assertEqual(1, out["postsAfterRevoke"], "no retry storm after revocation")
        self.assertEqual("fresh", out["freshSkip"])
        self.assertTrue(out["freshNoPost"])
        self.assertEqual(0, out["visibleFreshPosts"], "fresh cookie is not re-minted on visible")
        self.assertEqual(1, out["visibleStalePosts"], "visible after >25 min hidden re-mints cookie")
        self.assertTrue(out["dedupe"], "concurrent mints share one request")


if __name__ == "__main__":
    unittest.main()
