"""Per-peer API tokens (broker/peer_tokens.ts).

A bot that authenticates with its own peer token can do ordinary bot traffic,
but can never act as a human operator: it cannot decide approval cards (even
when it claims ``decided_by: "dashboard"``), read the hub token, mint tokens or
create cloud bootstraps.

Every peer-token request also passes one fail-closed route allowlist
(``isPeerTokenAllowedRoute``): the tests below pin the allowed bot routes, the
operator-only routes, path-normalisation bypass attempts, and that the hub
token is unaffected.
"""
from __future__ import annotations

import json
import os
import secrets
import signal
import socket
import sqlite3
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class PeerTokenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tmp.name) / "peers.db"
        cls.port = _free_port()
        cls.hub_token = secrets.token_hex(32)
        env = os.environ.copy()
        for key in ("CLAUDE_PEERS_ALLOW_INSECURE_PUBLIC",):
            env.pop(key, None)
        env.update({
            "CLAUDE_PEERS_HOST": "127.0.0.1",
            "CLAUDE_PEERS_PORT": str(cls.port),
            "CLAUDE_PEERS_DB": str(cls.db_path),
            "CLAUDE_PEERS_HUB_TOKEN": cls.hub_token,
        })
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            ["bun", str(BROKER_PATH)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
        )
        deadline = time.time() + 15.0
        while time.time() < deadline:
            if cls.proc.poll() is not None:
                raise RuntimeError(f"broker exited early: {cls.proc.stderr.read() if cls.proc.stderr else ''}")
            try:
                status, _ = cls.req("GET", "/health")
                if status == 200:
                    break
            except Exception:
                time.sleep(0.05)
        else:
            cls.proc.terminate()
            raise RuntimeError("broker failed to start")

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.proc.poll() is None:
            cls.proc.send_signal(signal.SIGTERM)
            try:
                cls.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
        if cls.proc.stderr:
            cls.proc.stderr.close()
        cls.tmp.cleanup()

    @classmethod
    def req(
        cls,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        token: str | None = "hub",
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict]:
        all_headers: dict[str, str] = dict(headers or {})
        bearer = cls.hub_token if token == "hub" else token
        if bearer:
            all_headers["Authorization"] = f"Bearer {bearer}"
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            all_headers["Content-Type"] = "application/json"
        request = urllib.request.Request(f"{cls.base}{path}", data=data, headers=all_headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=10) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                return exc.code, (json.loads(raw) if raw else {})
            except json.JSONDecodeError:
                return exc.code, {"raw": raw}

    def _register_bot(self, name: str) -> str:
        status, reg = self.req("POST", "/register", {
            "pid": 40000 + secrets.randbelow(20000),
            "cwd": "/tmp",
            "git_root": None,
            "tty": None,
            "summary": f"{name} worker",
            "logical_name": name,
        })
        self.assertEqual(status, 200, reg)
        return str(reg["id"])

    def _create_human(self, alias: str) -> str:
        status, human = self.req("POST", "/api/peers", {"alias": alias, "role": "human", "summary": "Human Operator"})
        self.assertEqual(status, 201, human)
        return str(human["id"])

    def _issue(self, peer_id: str, label: str = "test") -> str:
        status, payload = self.req("POST", f"/api/peers/{peer_id}/tokens", {"label": label})
        self.assertEqual(status, 201, payload)
        token = payload["token"]
        self.assertTrue(token.startswith("ohb_pt_"), token)
        self.assertNotIn("token", payload["record"])
        return token

    def test_peer_token_authenticates_ordinary_bot_traffic(self) -> None:
        bot = self._register_bot("TokenBot")
        token = self._issue(bot)
        status, _ = self.req("GET", "/api/peers", token=token)
        self.assertEqual(status, 200)
        status, _ = self.req("POST", "/heartbeat", {"id": bot}, token=token)
        self.assertEqual(status, 200)
        status, _ = self.req("GET", "/api/peers", token="ohb_pt_" + "A" * 43)
        self.assertEqual(status, 401)
        # Remote MCP endpoint
        status, init = self.req("POST", f"/mcp?peer={bot}", {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}},
        }, token=token)
        self.assertEqual(status, 200, init)
        # SSE stream with the query-string token, as bots and the dashboard use it
        with urllib.request.urlopen(f"{self.base}/events?id={bot}&token={token}", timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("text/event-stream", resp.headers.get("Content-Type", ""))

    def test_only_a_hash_is_stored(self) -> None:
        bot = self._register_bot("HashBot")
        token = self._issue(bot)
        with sqlite3.connect(self.db_path) as db:
            rows = db.execute("SELECT token_hash, token_prefix FROM peer_api_tokens WHERE peer_id = ?", (bot,)).fetchall()
        self.assertEqual(len(rows), 1)
        token_hash, prefix = rows[0]
        self.assertNotIn(token, token_hash)
        self.assertEqual(len(token_hash), 64)
        self.assertTrue(token.startswith(prefix))
        self.assertLess(len(prefix), len(token))

    def test_bot_peer_token_cannot_decide_approvals_even_when_claiming_dashboard(self) -> None:
        bot = self._register_bot("ApprovalBot")
        human = self._create_human("Approver")
        token = self._issue(bot)
        status, created = self.req("POST", "/api/approvals", {
            "requester_id": bot, "title": "deploy", "summary": "please approve",
        }, token=token)
        self.assertEqual(status, 201, created)
        approval_id = created["approval"]["id"]

        attempts = [
            ({"decision": "approved", "decided_by": "dashboard"}, None),
            ({"decision": "approved", "decided_by": human}, None),
            ({"decision": "approved"}, {"X-Peers-Id": "dashboard"}),
            ({"decision": "approved"}, {"X-Peer-Id": human}),
        ]
        for body, headers in attempts:
            with self.subTest(body=body, headers=headers):
                status, payload = self.req(
                    "POST", f"/api/approvals/{approval_id}/decide", body, token=token, headers=headers,
                )
                self.assertEqual(status, 403, payload)
                # The centralized allowlist gate refuses first; the handler's
                # `isBotPeerTokenCaller` check ("human_only") stays as backup.
                self.assertEqual(payload.get("error"), "peer_token_forbidden")

        # The hub token keeps the existing behaviour.
        status, payload = self.req("POST", f"/api/approvals/{approval_id}/decide", {
            "decision": "approved", "decided_by": human,
        })
        self.assertEqual(status, 200, payload)

    def test_human_peer_token_can_decide(self) -> None:
        bot = self._register_bot("RequesterBot")
        human = self._create_human("HumanWithToken")
        human_token = self._issue(human)
        status, created = self.req("POST", "/api/approvals", {"requester_id": bot, "title": "t", "summary": "s"})
        self.assertEqual(status, 201, created)
        status, payload = self.req(
            "POST", f"/api/approvals/{created['approval']['id']}/decide",
            {"decision": "approved", "decided_by": human}, token=human_token,
        )
        self.assertEqual(status, 200, payload)

    def test_peer_token_cannot_escalate(self) -> None:
        bot = self._register_bot("EscalationBot")
        other = self._register_bot("OtherBot")
        token = self._issue(bot)
        for method, path, body in [
            ("GET", "/api/auth-token", None),
            ("POST", f"/api/peers/{bot}/tokens", {}),
            ("POST", f"/api/peers/{other}/tokens", {}),
            ("GET", f"/api/peers/{bot}/tokens", None),
            ("POST", f"/api/peers/{other}/cloud-bootstrap", {"send": False}),
        ]:
            with self.subTest(method=method, path=path):
                status, payload = self.req(method, path, body, token=token)
                self.assertEqual(status, 403, payload)
                self.assertEqual(payload.get("error"), "peer_token_forbidden")
                self.assertNotIn(self.hub_token, json.dumps(payload))

    def test_revoke_and_peer_delete_disable_tokens(self) -> None:
        bot = self._register_bot("RevokeBot")
        token = self._issue(bot, "first")
        status, listed = self.req("GET", f"/api/peers/{bot}/tokens")
        self.assertEqual(status, 200, listed)
        token_id = listed["tokens"][0]["id"]
        self.assertNotIn(token, json.dumps(listed))
        status, _ = self.req("DELETE", f"/api/peers/{bot}/tokens/{token_id}")
        self.assertEqual(status, 200)
        status, _ = self.req("GET", "/api/peers", token=token)
        self.assertEqual(status, 401)

        doomed = self._register_bot("DoomedBot")
        doomed_token = self._issue(doomed)
        status, _ = self.req("GET", "/api/peers", token=doomed_token)
        self.assertEqual(status, 200)
        status, payload = self.req("DELETE", f"/api/peers/{doomed}?force=1")
        self.assertIn(status, (200, 204), payload)
        status, _ = self.req("GET", "/api/peers", token=doomed_token)
        self.assertEqual(status, 401)

    def test_cloud_bootstrap_hands_out_a_peer_token_not_the_hub_token(self) -> None:
        bot = self._register_bot("CloudBot")
        status, boot = self.req("POST", f"/api/peers/{bot}/cloud-bootstrap", {"send": False})
        self.assertEqual(status, 201, boot)
        with urllib.request.urlopen(boot["install_url"], timeout=10) as resp:
            cfg = json.loads(resp.read().decode("utf-8"))
        self.assertNotEqual(cfg["broker_auth"], self.hub_token)
        self.assertTrue(cfg["broker_auth"].startswith("ohb_pt_"))
        status, _ = self.req("POST", "/heartbeat", {"id": bot}, token=cfg["broker_auth"])
        self.assertEqual(status, 200)
        status, _ = self.req("GET", "/api/auth-token", token=cfg["broker_auth"])
        self.assertEqual(status, 403)


    # ------------------------------------------------------------------
    # Centralized fail-closed allowlist gate
    # ------------------------------------------------------------------

    def _raw(self, method: str, path: str, *, token: str, body: bytes | None = None,
             headers: dict[str, str] | None = None) -> tuple[int, dict]:
        """Send `path` byte-for-byte over a socket (urllib would not keep `//`, `..`)."""
        conn = __import__("http.client").client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            all_headers = {"Authorization": f"Bearer {token}", **(headers or {})}
            if body is not None:
                all_headers.setdefault("Content-Type", "application/json")
            conn.request(method, path, body=body, headers=all_headers)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, (json.loads(raw) if raw else {})
            except json.JSONDecodeError:
                return resp.status, {"raw": raw}
        finally:
            conn.close()

    def _assert_forbidden(self, status: int, payload: dict) -> None:
        self.assertEqual(status, 403, payload)
        self.assertEqual(payload.get("error"), "peer_token_forbidden", payload)
        self.assertNotIn(self.hub_token, json.dumps(payload))

    def test_allowlist_keeps_real_bot_routes_working(self) -> None:
        bot = self._register_bot("GateBot")
        other = self._register_bot("GatePeer")
        token = self._issue(bot)
        ok = (200, 201)
        cases: list[tuple[str, str, dict | None]] = [
            # lifecycle / discovery (Go CLI, peers_client.py, bridges)
            ("POST", "/register", {"pid": 41001, "cwd": "/tmp", "git_root": None, "tty": None,
                                   "summary": "re-register", "logical_name": "GateBotSibling"}),
            ("POST", "/heartbeat", {"id": bot}),
            ("POST", "/activity", {"id": bot, "activity": "working", "activity_detail": "gate"}),
            ("POST", "/set-summary", {"id": bot, "summary": "gate test"}),
            ("POST", "/list-peers", {"scope": "machine", "cwd": "/"}),
            ("GET", "/api/peers", None),
            ("GET", "/api/snapshot", None),
            ("GET", "/api/version", None),
            ("GET", "/api/guide", None),
            ("GET", "/guide", None),
            ("GET", "/api/bundle/manifest", None),
            ("GET", "/bundle/manifest", None),
            # messaging
            ("POST", "/send-message", {"from_id": bot, "to_id": other, "text": "hi from gate"}),
            ("POST", "/poll-messages", {"id": other, "mark_delivered": False}),
            ("POST", "/api/messages", {"from_id": bot, "to_id": other, "text": "api hi"}),
            ("GET", "/api/messages", None),
            ("POST", "/ack-messages", {"id": other, "ids": []}),
            # rooms
            ("POST", "/list-rooms", {}),
            ("GET", "/api/rooms", None),
            ("GET", "/rooms", None),
            ("POST", "/create-room", {"id": "grp:gate-room", "name": "Gate", "members": [bot, other]}),
            ("GET", "/api/rooms/grp%3Agate-room/messages?limit=5", None),
            # tasks / schedules / shared states
            ("POST", "/list-tasks", {}),
            ("GET", "/api/tasks", None),
            ("GET", "/tasks", None),
            ("POST", "/create-task", {"title": "gate task", "created_by": bot, "assignee_id": bot}),
            ("GET", "/api/schedules", None),
            ("GET", "/schedules", None),
            ("GET", "/api/shared-states", None),
            ("GET", "/shared-states", None),
            ("POST", "/shared-states", {"bot_id": bot, "topic": "gate", "summary": "testing the gate"}),
            ("POST", "/list-shared-states", {}),
            # approvals: request / read
            ("POST", "/approvals", {"requester_id": bot, "title": "gate", "summary": "s"}),
            ("GET", "/api/approvals", None),
        ]
        for method, path, body in cases:
            with self.subTest(method=method, path=path):
                status, payload = self.req(method, path, body, token=token)
                self.assertIn(status, ok, payload)

        status, created = self.req("POST", "/api/tasks", {"title": "gate api task", "created_by": bot}, token=token)
        self.assertIn(status, ok, created)
        task_id = (created.get("task") or created)["id"]
        for method, path, body in [
            ("GET", f"/api/tasks/{task_id}", None),
            ("PATCH", f"/api/tasks/{task_id}", {"status": "in_progress"}),
            ("POST", "/update-task", {"id": task_id, "status": "in_progress"}),
        ]:
            with self.subTest(method=method, path=path):
                status, payload = self.req(method, path, body, token=token)
                self.assertIn(status, ok, payload)

        status, approval = self.req("POST", "/api/approvals", {
            "requester_id": bot, "title": "cancel me", "summary": "s",
        }, token=token)
        self.assertEqual(status, 201, approval)
        approval_id = approval["approval"]["id"]
        status, payload = self.req("GET", f"/api/approvals/{approval_id}", token=token)
        self.assertEqual(status, 200, payload)
        # Same shape as the Go CLI's CancelApproval: requester id in X-Peers-Id.
        status, payload = self.req(
            "POST", f"/api/approvals/{approval_id}/cancel", {}, token=token, headers={"X-Peers-Id": bot},
        )
        self.assertIn(status, ok, payload)

        # Interrupt is a bot route (Go CLI / peers_client.py) on both spellings.
        for path in (f"/api/peers/{other}/interrupt", f"/peers/{other}/interrupt"):
            with self.subTest(path=path):
                status, payload = self.req("POST", path, {"from_id": bot, "reason": "gate"}, token=token)
                self.assertNotEqual(payload.get("error"), "peer_token_forbidden", payload)

        # Remaining allowlisted routes: the handler may reject the minimal body,
        # but the gate must never be what refuses them.
        for method, path, body in [
            ("PATCH", "/api/rooms/grp%3Agate-room", {"name": "Gate 2"}),
            ("POST", "/update-room", {"id": "grp:gate-room", "name": "Gate 3"}),
            ("POST", "/api/tasks/split-from-room", {}),
            ("POST", f"/api/tasks/{task_id}/followup", {}),
            ("POST", "/api/schedules", {}),
            ("PATCH", "/api/schedules/999999", {}),
            ("GET", "/api/schedules/999999", None),
            ("POST", "/api/messages/read", {"ids": []}),
            ("POST", "/api/proactive", {}),
            ("POST", "/record-shared-state", {}),
            ("POST", "/list-room-messages", {"room_id": "grp:gate-room"}),
            ("POST", "/mark-message-delivered", {"id": 999999}),
            ("POST", "/api/vault/proxy-fetch", {}),
            ("POST", "/api/vault/lease-request", {}),
            ("POST", "/api/vault/lease/redeem", {}),
            ("POST", "/api/voice/worker-heartbeat", {}),
            ("POST", "/api/voice/transcripts", {}),
            ("POST", "/api/voice/tts", {}),
            ("GET", "/api/hubbot/defects", None),
            ("PATCH", "/api/hubbot/defects/999999", {}),
            ("GET", "/api/guide/issue-manager", None),
            ("GET", "/attachments/does-not-exist", None),
        ]:
            with self.subTest(method=method, path=path):
                status, payload = self.req(method, path, body, token=token)
                self.assertNotEqual(payload.get("error"), "peer_token_forbidden", (status, payload))

        # Bundle files are not JSON; bridges fetch them with the same token.
        for path in ("/api/bundle/SKILL.md", "/bundle/peers_client.py"):
            with self.subTest(path=path):
                status, _ = self._raw("GET", path, token=token)
                self.assertEqual(status, 200)

        status, payload = self.req("POST", "/unregister", {"id": other}, token=token)
        self.assertIn(status, ok, payload)

    def test_allowlist_denies_operator_routes_for_bot_tokens(self) -> None:
        bot = self._register_bot("DeniedBot")
        other = self._register_bot("DeniedVictim")
        token = self._issue(bot)
        status, room = self.req("POST", "/api/rooms", {"id": "grp:denied-room", "name": "Denied", "members": [bot]})
        self.assertIn(status, (200, 201), room)
        denied: list[tuple[str, str, dict | None]] = [
            ("GET", "/api/auth-token", None),
            ("GET", f"/api/peers/{bot}/tokens", None),
            ("POST", f"/api/peers/{bot}/tokens", {}),
            ("DELETE", f"/api/peers/{bot}/tokens/1", None),
            ("POST", f"/api/peers/{other}/cloud-bootstrap", {"send": False}),
            ("POST", "/api/peers", {"alias": "EvilHuman", "role": "human"}),
            ("PATCH", f"/api/peers/{bot}", {"role": "human"}),
            ("DELETE", f"/api/peers/{other}", None),
            ("DELETE", f"/api/peers/{other}?force=1", None),
            ("GET", "/api/peers/deleted", None),
            ("POST", f"/api/peers/deleted/{other}/restore", {}),
            ("DELETE", f"/api/peers/deleted/{other}", None),
            ("POST", f"/api/peers/{other}/update", {}),
            ("POST", f"/api/peers/{other}/reconnect", {}),
            ("PUT", f"/api/peers/{other}/wake", {}),
            ("POST", f"/api/peers/{other}/avatar", {}),
            ("DELETE", "/api/rooms/grp%3Adenied-room", None),
            ("DELETE", "/rooms/grp%3Adenied-room", None),
            ("PUT", "/api/rooms/hidden", {"ids": []}),
            ("POST", "/api/rooms/hide-completed", {}),
            ("GET", "/api/settings", None),
            ("PATCH", "/api/settings", {"hub_name": "pwned"}),
            ("PUT", "/api/settings", {"hub_name": "pwned"}),
            ("PATCH", "/api/topic-colors", {}),
            ("GET", "/api/vault/status", None),
            ("GET", "/api/vault/entries", None),
            ("POST", "/api/vault/entries", {}),
            ("POST", "/api/vault/unlock", {"admin_key": "x"}),
            ("GET", "/api/vault/bot-keys", None),
            ("GET", "/api/hubbot/config", None),
            ("PUT", "/hubbot/config", {}),
            ("POST", "/api/hubbot/memories", {}),
            ("POST", "/api/hubbot/routines", {}),
            ("GET", "/api/hubbot/watchers", None),
            ("POST", "/api/hubbot/internal/post", {}),
            ("POST", "/api/hubbot/auth/start", {}),
            ("PUT", "/api/hubbot/telegram/config", {}),
            ("PUT", "/api/voice/config", {}),
            ("POST", "/api/voice/token", {}),
            ("POST", "/api/voice/proposals/1/decide", {"decision": "approved"}),
            ("GET", "/api/telephony/config", None),
            ("POST", "/api/telephony/config/reveal", {}),
            ("POST", "/api/system/update", {}),
            ("POST", "/api/push/test", {}),
            ("POST", "/api/hosts/h1/cli-bots", {}),
            ("POST", "/api/schedules/wakeup-sweep", {}),
            ("DELETE", "/api/schedules/1", None),
            ("DELETE", "/api/tasks/1", None),
            ("DELETE", "/api/messages/1", None),
            ("DELETE", "/shared-states/1", None),
            ("GET", "/api/inbox", None),
            ("GET", "/api/future-admin-route", None),
            ("POST", "/api/future-admin-route", {}),
            ("GET", "/no-such-route", None),
        ]
        for method, path, body in denied:
            with self.subTest(method=method, path=path):
                status, payload = self.req(method, path, body, token=token)
                self._assert_forbidden(status, payload)

        # Nothing above took effect.
        status, peers = self.req("GET", "/api/peers")
        self.assertEqual(status, 200, peers)
        rows = peers if isinstance(peers, list) else peers.get("peers", [])
        me = next(p for p in rows if p.get("id") == bot)
        self.assertNotEqual(str(me.get("role", "")).lower(), "human")
        self.assertTrue(any(p.get("id") == other for p in rows))
        status, rooms = self.req("GET", "/api/rooms")
        self.assertIn("grp:denied-room", json.dumps(rooms))

    def test_bot_cannot_self_promote_to_human_and_decide(self) -> None:
        bot = self._register_bot("PromoteBot")
        token = self._issue(bot)
        status, payload = self.req("PATCH", f"/api/peers/{bot}", {"role": "human"}, token=token)
        self._assert_forbidden(status, payload)
        status, created = self.req("POST", "/api/approvals", {"requester_id": bot, "title": "t", "summary": "s"}, token=token)
        self.assertEqual(status, 201, created)
        status, payload = self.req(
            "POST", f"/api/approvals/{created['approval']['id']}/decide", {"decision": "approved"}, token=token,
        )
        self._assert_forbidden(status, payload)

    def test_allowlist_rejects_path_normalization_bypasses(self) -> None:
        bot = self._register_bot("BypassBot")
        token = self._issue(bot)
        attempts = [
            ("GET", "//api/settings"),
            ("GET", "/api/settings/"),
            ("GET", "/api//settings"),
            ("GET", "/api/peers/x/%2e%2e/settings"),
            ("GET", "/api/peers/x/%2E%2E/%2E%2E/api/settings"),
            ("GET", "/api/peers/x/../../api/settings"),
            ("GET", "/api/peers/./../api/auth-token"),
            ("GET", "/api/bundle/..%2f..%2fapi%2fsettings"),
            ("GET", "/api/bundle/%2e%2e"),
            ("GET", "/api/bundle/x%5c..%5csettings"),
            ("GET", "/api/peers/"),
            ("GET", "/api/peers//"),
            ("GET", "/API/settings"),
            ("GET", "/dashboard/api/settings"),
            ("GET", "/board/api/auth-token"),
            ("GET", "/dashboard/api/auth-token"),
            ("GET", f"/api/peers/{bot}/tokens/"),
            ("GET", f"/api/peers/{bot}/./tokens"),
            ("POST", f"/api/peers/{bot}/cloud-bootstrap/"),
            ("GET", "/api/vault/../settings"),
        ]
        for method, path in attempts:
            with self.subTest(method=method, path=path):
                body = b"{}" if method == "POST" else None
                status, payload = self._raw(method, path, token=token, body=body)
                self._assert_forbidden(status, payload)
        # Allowed routes with a stray trailing slash fail closed too.
        status, payload = self._raw("GET", "/api/peers/", token=token)
        self._assert_forbidden(status, payload)
        # Query-string tokens on SSE are gated as well.
        status, payload = self._raw("GET", f"/api/settings?token={token}", token="")
        self.assertEqual(status, 401, payload)

    def test_hub_token_is_unaffected_by_the_allowlist(self) -> None:
        bot = self._register_bot("HubCheckBot")
        for method, path, body in [
            ("GET", "/api/auth-token", None),
            ("GET", "/api/settings", None),
            ("GET", f"/api/peers/{bot}/tokens", None),
            ("GET", "/api/peers/deleted", None),
            ("GET", "/api/inbox", None),
            ("GET", "/api/rooms/hidden", None),
            ("GET", "/api/peers", None),
            ("GET", "/api/snapshot", None),
        ]:
            with self.subTest(method=method, path=path):
                status, payload = self.req(method, path, body)
                self.assertEqual(status, 200, payload)
        status, room = self.req("POST", "/api/rooms", {"id": "grp:hub-delete", "name": "HubDel", "members": [bot]})
        self.assertIn(status, (200, 201), room)
        status, payload = self.req("DELETE", "/api/rooms/grp%3Ahub-delete")
        self.assertIn(status, (200, 204), payload)
        status, payload = self.req("POST", f"/api/peers/{bot}/cloud-bootstrap", {"send": False})
        self.assertEqual(status, 201, payload)
        # Unknown routes keep answering 404 (not 403) for the hub token.
        status, payload = self.req("GET", "/api/future-admin-route")
        self.assertEqual(status, 404, payload)
        status, payload = self._raw("GET", "/api/settings/", token=self.hub_token)
        self.assertNotEqual(payload.get("error"), "peer_token_forbidden", payload)

    def test_allowlist_function_unit(self) -> None:
        """Pure checks of isPeerTokenAllowedRoute without the HTTP stack."""
        script = r"""
        import { isPeerTokenAllowedRoute as f, isCanonicalRoutePath as c } from "./broker/peer_tokens.ts";
        const cases = [
          ["POST", "/register", "", true], ["HEAD", "/attachments/a1", "", true],
          ["GET", "/attachments/a1", "", true], ["DELETE", "/attachments/a1", "", false],
          ["GET", "/mcp", "", true], ["DELETE", "/mcp", "", true], ["POST", "/mcp", "", true],
          ["GET", "/api/rooms/grp%3Aops/messages", "", true],
          ["POST", "/api/approvals/7/decide", "", false], ["POST", "/api/approvals/7/decide", "openbot", false],
          ["POST", "/api/approvals/7/decide", "human", true], ["POST", "/api/approvals/7/decide", "HUMAN", true],
          ["GET", "/api/auth-token", "human", false], ["PATCH", "/api/settings", "human", false],
          ["DELETE", "/api/peers/x", "human", false], ["POST", "/api/peers/x/tokens", "human", false],
          ["GET", "/api/tasks/abc", "", false], ["PATCH", "/api/tasks/12", "", true],
          ["GET", "/api/bundle/..", "", false], ["GET", "/api/bundle/a%2Fb", "", false],
          ["GET", "/api/peers/", "", false], ["get", "/api/peers", "", true], ["", "/api/peers", "", false],
          ["GET", "api/peers", "", false], ["GET", "/api/peers\u0000", "", false],
        ];
        const bad = cases.filter(([m, p, r, want]) => f(m, p, r) !== want);
        const canon = [c("/a/b"), !c("/a/./b"), !c("/a/../b"), !c("/a//b"), !c("/a/"), !c("/a\\b"), !c("/a%2e"), c("/")];
        if (bad.length || canon.includes(false)) { console.error(JSON.stringify({ bad, canon })); process.exit(1); }
        console.log("ok");
        """
        proc = subprocess.run(["bun", "-e", script], cwd=REPO_ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn("ok", proc.stdout)


if __name__ == "__main__":
    unittest.main()
