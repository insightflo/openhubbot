"""HttpOnly ``ohb_sse`` dashboard session cookie.

The dashboard trades its Bearer token for a short-lived signed cookie via
``POST /api/auth/session``. A hub cookie is an ``api`` session (dashboard
``/api/*``, mutations only with an exact same ``Origin``); a peer cookie stays
read-only (``GET /api/stream``, ``GET /events``, ``GET /attachments/:id``).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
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
SNIPPETS_JS = REPO_ROOT / "web" / "dashboard" / "js" / "17-inspector-snippets.js"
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


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _sign_cookie(hub_token: str, payload: dict, label: str = "ohb-session-cookie-v2") -> str:
    """Build a cookie pair the way the broker does, to reach states time cannot."""
    key = hmac.new(hub_token.encode(), label.encode(), hashlib.sha256).digest()
    body = _b64(json.dumps(payload).encode())
    return f"ohb_sse={body}.{_b64(hmac.new(key, body.encode(), hashlib.sha256).digest())}"


def _payload(pair: str) -> dict:
    body = pair.split("=", 1)[1].split(".", 1)[0]
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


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
        expires_in = 604800 if (bearer or self.hub_token) == self.hub_token else 3600
        self.assertEqual({"ok": True, "expires_in": expires_in}, json.loads(body))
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
        self.assertIn("max-age=604800", attrs)
        self.assertNotIn("secure", attrs, "plain http must not get Secure (local hubs)")
        value = pair.split("=", 1)[1]
        self.assertNotIn(self.hub_token, value)
        payload_b64 = value.split(".", 1)[0]
        payload = json.loads(base64.urlsafe_b64decode(payload_b64 + "=" * (-len(payload_b64) % 4)))
        self.assertEqual("hub", payload["k"])
        self.assertEqual("api", payload["s"])
        self.assertEqual(payload["iat"] + 7 * 86400, payload["exp"])
        self.assertEqual(payload["iat"] + 30 * 86400, payload["max_exp"])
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
        pair, line = self.mint(bearer=issued["token"])
        self.assertIn("Max-Age=3600", line)
        self.assertEqual("stream", _payload(pair)["s"])
        origin = {"Origin": self.base}
        for method, path, body in (
            ("GET", "/api/peers", None),
            ("GET", "/dashboard/api/snapshot", None),
            ("PATCH", "/api/settings", {"language": "en"}),
            ("DELETE", f"/api/peers/{bot}", None),
        ):
            with self.subTest(method=method, path=path):
                status, payload = self.json_req(method, path, body, cookie=pair, headers=origin)
                self.assertEqual(401, status, payload)
        self.assertNotIn(issued["token"], pair)
        self.assertEqual(200, self.stream_status("/api/stream", pair))
        status, _ = self.json_req("DELETE", f"/api/peers/{bot}/tokens/{issued['record']['id']}", bearer=self.hub_token)
        self.assertIn(status, (200, 204))
        self.assertEqual(401, self.stream_status("/api/stream", pair))

    # --- CSRF boundary ---

    def probe(self, **kwargs) -> tuple[dict, list[str]]:
        status, headers, body, set_cookies = self.raw("GET", "/api/auth/session", **kwargs)
        self.assertEqual(200, status, body)
        self.assertEqual("no-store", headers.get("Cache-Control"))
        self.assertNotIn(self.hub_token.encode(), body)
        return json.loads(body), set_cookies

    def test_hub_cookie_reads_dashboard_api_but_not_auth_token(self) -> None:
        pair, _ = self.mint()
        for path in ("/api/peers", "/dashboard/api/snapshot", "/board/api/peers"):
            with self.subTest(path=path):
                status, payload = self.json_req("GET", path, cookie=pair)
                self.assertEqual(200, status, payload)
        for path in ("/api/auth-token", "/dashboard/api/auth-token"):
            status, payload = self.json_req("GET", path, cookie=pair)
            self.assertEqual(401, status, payload)

    def test_cookie_mutation_requires_exact_origin(self) -> None:
        pair, _ = self.mint()
        host = self.base.split("://", 1)[1]
        cases = [
            ({}, "csrf_origin_required"),
            ({"Origin": "null"}, "origin_mismatch"),
            ({"Origin": "not a url"}, "origin_mismatch"),
            ({"Origin": "http://evil.example"}, "origin_mismatch"),
            ({"Origin": f"https://{host}"}, "origin_mismatch"),
            ({"Origin": self.base, "X-Forwarded-Proto": "https"}, "origin_mismatch"),
            ({"Origin": self.base, "Sec-Fetch-Site": "cross-site"}, "origin_mismatch"),
            ({"Origin": self.base, "Sec-Fetch-Site": "same-site"}, "origin_mismatch"),
        ]
        for headers, error in cases:
            with self.subTest(headers=headers):
                status, payload = self.json_req("PATCH", "/api/settings", {"auto_task_enabled": True},
                                                cookie=pair, headers=headers)
                self.assertEqual((403, error), (status, payload.get("error")), payload)
        for headers in (
            {"Origin": self.base},
            {"Origin": self.base, "Sec-Fetch-Site": "same-origin"},
            {"Origin": f"https://{host}", "X-Forwarded-Proto": "https"},
        ):
            with self.subTest(allowed=headers):
                status, payload = self.json_req("PATCH", "/api/settings", {"auto_task_enabled": True},
                                                cookie=pair, headers=headers)
                self.assertEqual(200, status, payload)

    def test_hub_cookie_never_reaches_bot_or_internal_routes(self) -> None:
        pair, _ = self.mint()
        bot = self.register_bot("CsrfTargetBot")
        attachment = self.upload()
        message = {"from_id": bot, "to_id": bot, "text": "csrf"}
        cases = [
            ("POST", "/send-message", message),
            ("GET", "/snapshot", None),
            ("GET", "/api/hubbot/internal/context", None),
            ("POST", "/api/hubbot/internal/post", {}),
            ("POST", "/dashboard/api/hubbot/internal/settings", {}),
            ("GET", "/mcp", None),
            ("POST", "/mcp", {}),
            ("POST", "/api/webhooks/telephony", {}),
            ("POST", "/api/stream", {}),
            ("GET", "/tasks", None),
            ("GET", "/rooms/hidden", None),
            ("HEAD", f"/attachments/{attachment}", None),
            ("DELETE", f"/attachments/{attachment}", None),
        ]
        for method, path, body in cases:
            with self.subTest(method=method, path=path):
                status, payload = self.json_req(method, path, body, cookie=pair, headers={"Origin": self.base})
                self.assertEqual(401, status, payload)

    def test_hub_cookie_attachment_upload_and_delete(self) -> None:
        pair, _ = self.mint()
        head = (f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="file"; filename="pic.png"\r\n'
                f"Content-Type: image/png\r\n\r\n").encode()
        data = head + PNG_BYTES + f"\r\n--{BOUNDARY}--\r\n".encode()
        form = {"Content-Type": f"multipart/form-data; boundary={BOUNDARY}"}
        status, _, raw, _ = self.raw("POST", "/api/attachments", cookie=pair, data=data, headers=form)
        self.assertEqual(403, status, raw)
        status, _, raw, _ = self.raw("POST", "/api/attachments", cookie=pair, data=data,
                                     headers={**form, "Origin": self.base})
        self.assertEqual(201, status, raw)
        path = f"/api/attachments/{json.loads(raw)['id']}"
        status, payload = self.json_req("DELETE", path, cookie=pair)
        self.assertEqual(403, status, payload)
        # The broker has no attachment DELETE route: 404 means the request passed auth and CSRF.
        status, payload = self.json_req("DELETE", path, cookie=pair, headers={"Origin": self.base})
        self.assertEqual(404, status, payload)

    def test_bearer_is_authoritative_and_needs_no_origin(self) -> None:
        pair, _ = self.mint()
        status, _ = self.json_req("GET", "/api/peers", bearer="wrong", cookie=pair)
        self.assertEqual(401, status)
        self.assertEqual(401, self.raw("GET", f"/api/stream?token={self.hub_token}", bearer="wrong",
                                       read_body=False)[0])
        status, payload = self.json_req("PATCH", "/api/settings", {"auto_task_enabled": True},
                                        bearer=self.hub_token, cookie="ohb_sse=stale.value")
        self.assertEqual(200, status, payload)
        status, payload = self.json_req("PATCH", "/api/settings", {"auto_task_enabled": True},
                                        bearer=self.hub_token, headers={"Origin": "http://evil.example"})
        self.assertEqual((403, "origin_mismatch"), (status, payload.get("error")))

    def test_secondary_handler_gates_accept_hub_cookie(self) -> None:
        pair, _ = self.mint()
        origin = {"Origin": self.base}
        status, report = self.json_req("POST", "/api/hubbot/reports",
                                       {"title": "r", "body_html": "<p>cookie</p>"}, bearer=self.hub_token)
        self.assertIn(status, (200, 201), report)
        report_id = (report.get("report") or report)["id"]
        for path in ("/api/rooms/hidden", "/api/hubbot/watchers", "/api/telephony/config",
                     f"/api/hubbot/reports/{report_id}/html"):
            with self.subTest(path=path):
                self.assertEqual(401, self.raw("GET", path)[0])
                status, _, body, _ = self.raw("GET", path, cookie=pair)
                self.assertEqual(200, status, body)
        for method, path, body in (
            ("PUT", "/api/rooms/hidden", {"hidden_room_ids": []}),
            ("POST", "/api/hubbot/watchers", {"name": "w", "url": "https://example.com/x", "enabled": False}),
            ("PUT", "/api/telephony/config", {"enabled": False}),
        ):
            with self.subTest(method=method, path=path):
                status, payload = self.json_req(method, path, body, cookie=pair)
                self.assertEqual(403, status, payload)
                status, payload = self.json_req(method, path, body, cookie=pair, headers=origin)
                self.assertIn(status, (200, 201), payload)

    # --- startup probe ---

    def test_probe_reports_anonymous_without_401(self) -> None:
        anonymous = {"ok": True, "authenticated": False, "auth_required": True}
        pair, _ = self.mint()
        now = int(time.time())
        v1 = _sign_cookie(self.hub_token, {"k": "hub", "exp": now + 3600}, "ohb-sse-cookie-v1")
        for name, kwargs in (
            ("none", {}),
            ("legacy v1", {"cookie": v1}),
            ("garbage", {"cookie": "ohb_sse=a.b"}),
            ("bad bearer with cookie", {"bearer": "wrong", "cookie": pair}),
        ):
            with self.subTest(name):
                self.assertEqual((anonymous, []), self.probe(**kwargs))
        self.assertEqual(401, self.stream_status("/api/stream", v1))
        self.assertEqual(401, self.json_req("GET", "/api/peers", cookie=v1)[0])

    def test_probe_describes_cookie_and_bearer(self) -> None:
        pair, _ = self.mint()
        body, set_cookies = self.probe(cookie=pair)
        self.assertEqual([], set_cookies, "fresh session is not re-issued")
        self.assertEqual(
            {"ok": True, "authenticated": True, "auth_required": True, "via": "cookie",
             "kind": "hub", "scope": "api", "exp": _payload(pair)["exp"]},
            {k: v for k, v in body.items() if k != "expires_in"})
        self.assertTrue(604700 < body["expires_in"] <= 604800)
        body, set_cookies = self.probe(bearer=self.hub_token)
        self.assertEqual(("bearer", "hub", None, []), (body["via"], body["kind"], body["exp"], set_cookies))

    def test_sliding_refresh_and_absolute_cap(self) -> None:
        now = int(time.time())
        day = 86400

        def cookie(iat: int, exp: int) -> str:
            return _sign_cookie(self.hub_token,
                                {"k": "hub", "s": "api", "iat": iat, "exp": exp, "max_exp": iat + 30 * day})

        body, set_cookies = self.probe(cookie=cookie(now - 4 * day, now + 3 * day))
        refreshed = _payload(set_cookies[0].split(";", 1)[0])
        self.assertEqual(now - 4 * day, refreshed["iat"])
        self.assertEqual(now + 26 * day, refreshed["max_exp"])
        self.assertTrue(now + 7 * day <= refreshed["exp"] <= now + 7 * day + 30)
        self.assertEqual(refreshed["exp"], body["exp"])
        self.assertIn("HttpOnly", set_cookies[0])
        self.assertIn("SameSite=Strict", set_cookies[0])
        _, set_cookies = self.probe(cookie=cookie(now - 3 * day, now + 4 * day))
        self.assertEqual([], set_cookies, "more than half the lifetime left")
        body, set_cookies = self.probe(cookie=cookie(now - 28 * day, now + day))
        self.assertEqual(now + 2 * day, body["exp"], "capped at iat + 30d")
        self.assertEqual(now + 2 * day, _payload(set_cookies[0].split(";", 1)[0])["exp"])
        body, set_cookies = self.probe(cookie=cookie(now - 29 * day, now + day))
        self.assertEqual([], set_cookies, "already at the cap")
        body, _ = self.probe(cookie=cookie(now - 31 * day, now + day))
        self.assertFalse(body["authenticated"], "past the absolute cap")

    def test_scope_and_kind_are_enforced(self) -> None:
        exp = int(time.time()) + 3600
        for name, payload in (
            ("no scope", {"k": "hub", "exp": exp}),
            ("unknown scope", {"k": "hub", "s": "admin", "exp": exp}),
            ("peer claiming api", {"k": "peer", "s": "api", "p": "x", "t": 1, "exp": exp}),
        ):
            with self.subTest(name):
                pair = _sign_cookie(self.hub_token, payload)
                self.assertEqual(401, self.json_req("GET", "/api/peers", cookie=pair)[0])
                self.assertEqual(401, self.stream_status("/api/stream", pair))

    def test_hub_token_rotation_invalidates_sessions(self) -> None:
        with tempfile.TemporaryDirectory() as other_dir:
            db, att = Path(other_dir) / "peers.db", Path(other_dir) / "att"
            old_token, new_token = secrets.token_hex(32), secrets.token_hex(32)
            proc, base = _start_broker(db, att, old_token)
            try:
                _, _, _, set_cookies = self.raw(
                    "POST", "/api/auth/session", bearer=old_token, data=b"{}",
                    headers={"Content-Type": "application/json"}, base=base)
                pair = next(c for c in set_cookies if c.startswith("ohb_sse=")).split(";", 1)[0]
                self.assertEqual(200, self.json_req("GET", "/api/peers", cookie=pair, base=base)[0])
            finally:
                _stop_broker(proc)
            proc, base = _start_broker(db, att, new_token)
            try:
                status, _, raw, _ = self.raw("GET", "/api/auth/session", cookie=pair, base=base)
                self.assertEqual(200, status)
                self.assertFalse(json.loads(raw)["authenticated"])
                self.assertEqual(401, self.json_req("GET", "/api/peers", cookie=pair, base=base)[0])
            finally:
                _stop_broker(proc)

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


class QueryTokenDeprecationLogTests(unittest.TestCase):
    def test_query_token_warns_once_without_leaking_it(self) -> None:
        marker = "[auth][deprecated] ?token="
        hub_token = secrets.token_hex(32)
        with tempfile.TemporaryDirectory() as tmp:
            proc, base = _start_broker(Path(tmp) / "peers.db", Path(tmp) / "attachments", hub_token)
            try:
                def get(path: str, **kwargs) -> int:
                    return SseCookieAuthTests.raw("GET", path, base=base, read_body=False, **kwargs)[0]

                self.assertEqual(200, get("/api/stream", bearer=hub_token,
                                          headers={"User-Agent": "bearer-client"}))
                for _ in range(2):
                    self.assertEqual(200, get(f"/api/stream?token={hub_token}",
                                              headers={"User-Agent": "legacy\tclient " + "x" * 100}))
                proc.send_signal(signal.SIGTERM)
                _, log = proc.communicate(timeout=5)
            finally:
                _stop_broker(proc)
        lines = [line for line in log.splitlines() if marker in line]
        self.assertEqual(1, len(lines), "rate limited to one line; Bearer never warns")
        fields = json.loads(lines[0][lines[0].index("{"):])
        self.assertEqual({"method": "GET", "path": "/api/stream", "callerKind": "hub",
                          "userAgent": ("legacyclient " + "x" * 100)[:80]}, fields)
        self.assertNotIn(hub_token, log)


class OpenHubProbeTests(unittest.TestCase):
    def test_open_hub_probe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc, base = _start_broker(Path(tmp) / "peers.db", Path(tmp) / "att", "")
            try:
                with urllib.request.urlopen(f"{base}/api/auth/session", timeout=10) as resp:
                    self.assertEqual("no-store", resp.headers.get("Cache-Control"))
                    self.assertEqual({"ok": True, "authenticated": True, "auth_required": False,
                                      "via": "open", "expires_in": None}, json.loads(resp.read()))
            finally:
                _stop_broker(proc)


class DashboardClientStaticTests(unittest.TestCase):
    def test_canvas_client_uses_cookie_session_not_url_token(self) -> None:
        source = CANVAS_JS.read_text(encoding="utf-8")
        self.assertNotIn("/stream?token=", source)
        self.assertNotIn("params.set('token',", source)
        self.assertNotIn("'token=' + encodeURIComponent(token)", source)
        self.assertNotIn("'?token=' + encodeURIComponent(token)", source)
        self.assertIn("/auth/session", source)
        self.assertIn("method: 'GET', credentials: 'same-origin', cache: 'no-store'", source)
        self.assertIn("async function clearStreamSession()", source)
        self.assertIn("function migrateLegacyToken(", source)
        self.assertIn("localStorage.removeItem(LEGACY_TOKEN_STORAGE_KEY)", source)
        self.assertLess(len(source.splitlines()), 2500)

    def test_hub_token_is_never_written_to_web_storage(self) -> None:
        stored = re.compile(r"(?:local|session)Storage\.setItem\(\s*(?:'peers_bridge\.token'|LEGACY_TOKEN_STORAGE_KEY)"
                            r"|(?:local|session)Storage\.setItem\([^;]*,\s*(?:token|legacy|resolvedHubToken)\s*\)")
        for path in sorted((REPO_ROOT / "web").rglob("*.js")):
            if "node_modules" in path.parts:
                continue
            with self.subTest(path=path.name):
                self.assertEqual([], stored.findall(path.read_text(encoding="utf-8")))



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
  API_BASE: '/api', token: 'tok', hubAuthRequired: true, hubSessionAuthenticated: false, hubSessionVia: '', authenticated: true, opened: 0, source: null, bootstrapInFlight: false, sessionStatus: 200,
  EventSource: { CLOSED: 2 }, Date: { now: () => now }, Promise, Math, Boolean,
  fetch: async (url, opts) => { calls.push({ method: opts.method, at: now }); return { status: ctx.sessionStatus, ok: ctx.sessionStatus < 300, json: async () => ({ authenticated: ctx.authenticated, auth_required: true, via: ctx.authenticated ? 'cookie' : undefined }) }; },
  openToken: () => { ctx.opened += 1; },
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
  // Cookie-only session: recovery probes with GET and never sends DELETE.
  ctx.token = ''; api.resetStreamRecovery(); api.streamSession.revoked = false; calls.length = 0;
  await api.syncStreamSession({ force: true });
  out.cookieState = [ctx.hubSessionAuthenticated, ctx.hubSessionVia];
  out.cookieRecover = api.recoverClosedStream(closed); await advance(0);
  ctx.document.visibilityState = 'hidden'; listeners.visibilitychange();
  now += 26 * 60 * 1000; ctx.document.visibilityState = 'visible'; listeners.visibilitychange(); await flush();
  ctx.authenticated = false; api.resetStreamRecovery();
  api.recoverClosedStream(closed); await advance(0);
  out.cookieExpired = [ctx.hubSessionAuthenticated, api.streamSession.revoked, ctx.lastLabel, ctx.opened];
  const probes = calls.length;
  out.afterExpired = api.recoverClosedStream(closed); await advance(600000);
  out.extraAfterExpired = calls.length - probes;
  out.cookieMethods = [...new Set(calls.map(c => c.method))];
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""

# Runs the real session block plus bootstrap() against a fake localStorage holding a legacy token.
MIGRATION_HARNESS = r"""
const fs = require('fs'); const vm = require('vm');
const src = fs.readFileSync(process.argv[1], 'utf8');
const cut = (a, b) => src.slice(src.indexOf(a), src.indexOf(b));
const code = cut('const LEGACY_TOKEN_STORAGE_KEY', 'let pairLinks')
  + cut('const STREAM_SESSION_REFRESH_MS', 'function connectLegacy(');
async function run(mode) {
  const store = { 'peers_bridge.token': 'legacy-tok' }; const calls = []; const seen = { opened: [], connected: 0 };
  let signedIn = false;
  const ctx = {
    API_BASE: '/api', source: null, generation: 0, bootstrapInFlight: false, deltaSync: {}, Date, Promise, Math, Boolean,
    localStorage: { getItem: k => (k in store ? store[k] : null), removeItem: k => { delete store[k]; }, setItem: () => { throw new Error('no writes'); } },
    fetch: async (url, opts) => {
      calls.push([opts.method, (opts.headers || {}).Authorization || '']);
      if (opts.method === 'POST') {
        if (mode === 'network') throw new Error('offline');
        const status = Number(mode); signedIn = status === 200;
        return { status, ok: status < 300 };
      }
      return { status: 200, ok: true, json: async () => ({ authenticated: signedIn, auth_required: true, via: signedIn ? 'cookie' : undefined }) };
    },
    setTimeout, clearTimeout, setInterval: () => 1, document: { addEventListener: () => {} }, EventSource: { CLOSED: 2 },
    resetRoomHistoryCache: () => {}, setConnection: () => {}, status: () => {}, maybeAutoOpenOnboarding: () => {},
    openToken: required => seen.opened.push(required), refresh: async () => {}, connect: () => { seen.connected += 1; },
  };
  vm.createContext(ctx);
  vm.runInContext(code + '\nbootstrap(); this.read = () => token;', ctx);
  for (let i = 0; i < 20; i++) await new Promise(r => setImmediate(r));
  return { kept: 'peers_bridge.token' in store, token: ctx.read(), calls, ...seen };
}
(async () => {
  const out = {};
  for (const mode of ['200', '401', '500', 'network']) out[mode] = await run(mode);
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


class LegacyTokenMigrationTests(unittest.TestCase):
    def test_legacy_token_moves_into_cookie_once(self) -> None:
        result = subprocess.run(["node", "-e", MIGRATION_HARNESS, str(CANVAS_JS)],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(0, result.returncode, result.stderr)
        out = json.loads(result.stdout)
        exchange = [["POST", "Bearer legacy-tok"], ["GET", ""]]
        for mode, kept, opened, connected in (
            ("200", False, [], 1),
            ("401", False, [True], 0),
            ("500", True, [True], 0),
            ("network", True, [True], 0),
        ):
            with self.subTest(mode=mode):
                self.assertEqual({"kept": kept, "token": "", "calls": exchange,
                                  "opened": opened, "connected": connected}, out[mode])


# Drives saveToken() with the real session block. Each fetch stays pending until answered, and
# the fake cookie jar changes in answer order, as a browser applies Set-Cookie.
TRANSITION_HARNESS = r"""
const fs = require('fs'); const vm = require('vm');
const [src, snippets] = process.argv.slice(1).map(p => fs.readFileSync(p, 'utf8'));
const cut = (s, a, b) => { const i = s.indexOf(a), j = s.indexOf(b, i); if (i < 0 || j < 0) throw new Error('missing ' + a); return s.slice(i, j); };
const code = cut(src, 'const STREAM_SESSION_REFRESH_MS', 'const STREAM_RECOVERY_MIN_MS')
  + cut(snippets, 'function saveToken(', "$('tokenForm')")
  + cut(snippets, 'async function ensureMcpTokenLoaded(', '// PR-4e:');
const flush = async () => { for (let i = 0; i < 10; i++) await new Promise(r => setImmediate(r)); };
function load() {
  const env = { cookie: '', sent: [], pending: [], boots: 0, apiCalls: [] };
  const ctx = {
    API_BASE: '/api', LEGACY: '', token: '', resolvedHubToken: '', hubAuthRequired: true, hubSessionAuthenticated: false, hubSessionVia: '',
    tokenFlowSeq: 0, tokenFlowState: {}, tokenDialogRequired: false, generation: 0, source: null,
    peerOnboardingTokens: new Map(), $: () => ({ value: '', close: () => {} }), t: ko => ko, showToast: () => {},
    clearLegacyTokenStorage: () => {}, resetStreamRecovery: () => {}, setConnection: () => {}, setInterval: () => 1,
    effectiveMcpToken: () => ctx.token, api: async path => { env.apiCalls.push(path); return {}; },
    fetch: (url, opts) => new Promise(resolve => {
      const who = ((opts.headers || {}).Authorization || '').replace('Bearer ', '');
      const label = who ? opts.method + ':' + who : opts.method;
      env.sent.push(label);
      env.pending.push({ label, answer: () => { if (opts.method !== 'GET') env.cookie = who; resolve({ ok: true, status: 200 }); } });
    }),
  };
  vm.createContext(ctx);
  ctx.boot = () => { env.boots += 1; void vm.runInContext('syncStreamSession()', ctx); };
  vm.runInContext(code + '\nfunction bootstrap() { boot(); }\nthis.h = { saveToken, migrateLegacyToken, ensureMcpTokenLoaded, streamSession };', ctx);
  // Answers the newest request first: the worst case for response ordering.
  env.drain = async () => { await flush(); while (env.pending.length) { env.pending.pop().answer(); await flush(); } };
  return { env, ctx, h: ctx.h };
}
(async () => {
  const out = {};
  {
    const { env, ctx, h } = load();
    h.migrateLegacyToken('legacy'); h.saveToken('new'); await env.drain();
    out.migration = { sent: env.sent, cookie: env.cookie, held: h.streamSession.token, signedIn: ctx.hubSessionAuthenticated };
  }
  {
    const { env, ctx, h } = load();
    h.saveToken('old'); await env.drain(); env.sent.length = 0; env.boots = 0;
    h.saveToken(''); h.saveToken('new'); await env.drain();
    out.relogin = { sent: env.sent, cookie: env.cookie, signedIn: ctx.hubSessionAuthenticated, boots: env.boots };
  }
  {
    const { env, ctx, h } = load();
    await h.ensureMcpTokenLoaded(); out.preProbe = env.apiCalls.length;
    ctx.hubSessionVia = 'cf_access'; await h.ensureMcpTokenLoaded(); out.cfAccess = env.apiCalls;
  }
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


class SessionTransitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        result = subprocess.run(["node", "-e", TRANSITION_HARNESS, str(CANVAS_JS), str(SNIPPETS_JS)],
                                capture_output=True, text=True, timeout=30)
        if result.returncode:
            raise AssertionError(result.stderr)
        cls.out = json.loads(result.stdout)

    def test_new_login_lands_after_legacy_migration(self) -> None:
        self.assertEqual({"sent": ["POST:legacy", "POST:new"], "cookie": "new", "held": "new",
                          "signedIn": True}, self.out["migration"])

    def test_relogin_during_logout_keeps_new_session(self) -> None:
        self.assertEqual({"sent": ["DELETE", "POST:new"], "cookie": "new", "signedIn": True,
                          "boots": 1}, self.out["relogin"])

    def test_auth_token_is_not_requested_before_the_probe(self) -> None:
        self.assertEqual(0, self.out["preProbe"])
        self.assertEqual(["/api/auth-token"], self.out["cfAccess"])


# Drives the cookie probe and the saved-token label with a scripted GET /api/auth/session reply.
EXPIRY_HARNESS = r"""
const fs = require('fs'); const vm = require('vm');
const src = fs.readFileSync(process.argv[1], 'utf8');
const cut = (a, b) => { const i = src.indexOf(a), j = src.indexOf(b, i); if (i < 0 || j < 0) throw new Error('missing ' + a); return src.slice(i, j); };
const code = cut('function syncSavedTokenTools()', 'function renderTokenFlow()')
  + cut('const STREAM_SESSION_REFRESH_MS', 'const STREAM_RECOVERY_MIN_MS');
const DAY = 86400; const toasts = []; const label = { textContent: '' }; let reply = {};
const ctx = {
  API_BASE: '/api', token: '', hubAuthRequired: true, hubSessionAuthenticated: false, hubSessionVia: '', live: true,
  tokenFlowState: {}, effectiveMcpToken: () => ctx.token, t: ko => ko, setInterval: () => 1,
  $: id => (id === 'savedTokenState' ? label : null), showToast: message => toasts.push(message),
  fetch: async (url, opts) => ({ ok: true, status: 200, json: async () => reply }),
};
vm.createContext(ctx);
vm.runInContext(code + '\nthis.h = { syncStreamSession, clearStreamSession, warned: () => sessionExpiryWarnedExp };', ctx);
async function probe(expiresIn, exp, extra) {
  reply = { authenticated: true, auth_required: true, via: 'cookie', expires_in: expiresIn, exp, ...extra };
  await ctx.h.syncStreamSession({ force: true });
  return { toasts: toasts.length, warned: ctx.h.warned(), label: label.textContent };
}
(async () => {
  const out = {};
  out.far = await probe(6 * DAY, 100);
  out.near = await probe(2 * DAY, 200);
  out.repeat = await probe(2 * DAY - 1800, 200);
  out.lastDay = await probe(3600, 200);
  out.renewed = await probe(7 * DAY, 300);
  out.again = await probe(3 * DAY, 400);
  out.bearer = await probe(DAY, 500, { via: 'bearer' });
  out.open = await probe(DAY, 600, { via: 'open', auth_required: false });
  await probe(2 * DAY, 700); await ctx.h.clearStreamSession(); out.logout = ctx.h.warned();
  await probe(2 * DAY, 800); ctx.token = 'new'; await ctx.h.syncStreamSession({ force: true }); out.relogin = ctx.h.warned();
  out.message = toasts[0];
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""


class SessionExpiryNoticeTests(unittest.TestCase):
    def test_cookie_session_warns_once_before_expiry(self) -> None:
        result = subprocess.run(["node", "-e", EXPIRY_HARNESS, str(CANVAS_JS)],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(0, result.returncode, result.stderr)
        out = json.loads(result.stdout)
        idle = "로그인 세션 연결됨"
        self.assertEqual({"toasts": 0, "warned": 0, "label": idle}, out["far"])
        self.assertEqual({"toasts": 1, "warned": 200, "label": "2일 후 다시 로그인 필요"}, out["near"])
        self.assertEqual(1, out["repeat"]["toasts"], "same exp never toasts twice")
        self.assertEqual({"toasts": 1, "warned": 200, "label": "1일 이내 다시 로그인 필요"}, out["lastDay"])
        self.assertEqual({"toasts": 1, "warned": 0, "label": idle}, out["renewed"])
        self.assertEqual({"toasts": 2, "warned": 400, "label": "3일 후 다시 로그인 필요"}, out["again"])
        for mode in ("bearer", "open"):
            self.assertEqual((2, 0), (out[mode]["toasts"], out[mode]["warned"]), mode)
        self.assertEqual(0, out["logout"])
        self.assertEqual(0, out["relogin"])
        self.assertIn("로그인 세션이 곧 만료됩니다 (2일 후)", out["message"])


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
        # Cookie-only session: GET probes only; an unauthenticated probe stops recovery.
        self.assertEqual([True, "cookie"], out["cookieState"])
        self.assertTrue(out["cookieRecover"])
        self.assertEqual([False, True, "TOKEN REQUIRED", 1], out["cookieExpired"])
        self.assertFalse(out["afterExpired"])
        self.assertEqual(0, out["extraAfterExpired"])
        self.assertEqual(["GET"], out["cookieMethods"])


if __name__ == "__main__":
    unittest.main()
