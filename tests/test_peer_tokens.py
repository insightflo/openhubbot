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
        # SSE stream with the Bearer header, as bots use it
        request = urllib.request.Request(f"{self.base}/events?id={bot}", headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(request, timeout=10) as resp:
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
            ("POST", "/poll-messages", {"id": bot, "mark_delivered": False}),
            ("POST", "/api/messages", {"from_id": bot, "to_id": other, "text": "api hi"}),
            ("GET", "/api/messages", None),
            ("POST", "/ack-messages", {"id": bot, "ids": []}),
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

        # /unregister is body-bound to the token's own peer (see
        # test_unregister_is_bound_to_the_token_peer); other peers stay put.
        status, payload = self.req("POST", "/unregister", {"id": other}, token=token)
        self._assert_forbidden(status, payload)
        status, payload = self.req("POST", "/unregister", {"id": bot}, token=token)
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
            ("GET", "/api/hubbot/rules", None),
            ("POST", "/api/hubbot/rules", {"actor": "hubbot"}),
            ("PATCH", "/api/hubbot/rules/1", {"enabled": True}),
            ("DELETE", "/hubbot/rules/1", None),
            ("POST", "/api/hubbot/rules/1/used", {}),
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
            ("DELETE", "/schedules/1", None),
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

    # ------------------------------------------------------------------
    # Body identity binding: a peer token may only act on caller.peerId.
    # ------------------------------------------------------------------

    def _peer_row(self, peer_id: str) -> dict | None:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute("SELECT * FROM peers WHERE id = ?", (peer_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def _peer_count(self) -> int:
        conn = sqlite3.connect(self.db_path)
        try:
            return int(conn.execute("SELECT COUNT(*) FROM peers").fetchone()[0])
        finally:
            conn.close()

    def _register_bot_at(self, name: str, pid: int, cwd: str) -> str:
        status, reg = self.req("POST", "/register", {
            "pid": pid, "cwd": cwd, "git_root": None, "tty": None,
            "summary": f"{name} worker", "logical_name": name,
        })
        self.assertEqual(status, 200, reg)
        return str(reg["id"])

    def _assert_untouched(self, before: dict | None, peer_id: str) -> None:
        self.assertIsNotNone(before)
        after = self._peer_row(peer_id)
        self.assertIsNotNone(after, f"peer {peer_id} was deleted")
        for key in ("alias", "alias_key", "pid", "cwd", "summary", "kind", "host_id", "agent_id", "status"):
            self.assertEqual(after.get(key), before.get(key), key)

    def test_register_rejects_another_peers_id(self) -> None:
        a = self._register_bot("BindRegA")
        b = self._register_bot("BindRegB")
        token = self._issue(a)
        before_b = self._peer_row(b)
        for key in ("peer_id", "id"):
            with self.subTest(key=key):
                status, payload = self.req("POST", "/register", {
                    key: b, "pid": 0, "cwd": "/hijack", "summary": "hijacked", "logical_name": "BindRegB",
                    "bridge_mode": "cloud",
                }, token=token)
                self._assert_forbidden(status, payload)
                self._assert_untouched(before_b, b)
        # Matching one claim does not excuse a mismatching other one.
        status, payload = self.req("POST", "/register", {
            "peer_id": a, "id": b, "pid": 1, "cwd": "/tmp", "summary": "x",
        }, token=token)
        self._assert_forbidden(status, payload)
        self._assert_untouched(before_b, b)

    def test_register_cannot_cascade_delete_via_pid_and_cwd(self) -> None:
        pid = 60000 + secrets.randbelow(5000)
        cwd = f"/tmp/victim-{secrets.token_hex(4)}"
        a = self._register_bot("BindCascadeA")
        b = self._register_bot_at("BindCascadeB", pid, cwd)
        b_token = self._issue(b)
        token = self._issue(a)
        before_b = self._peer_row(b)
        self.assertEqual(before_b["managed"], 0)  # the hub path would deletePeerCascade(b)
        count = self._peer_count()
        status, payload = self.req("POST", "/register", {
            "pid": pid, "cwd": cwd, "git_root": None, "tty": None,
            "summary": "steal", "logical_name": "BindCascadeThief",
        }, token=token)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["id"], a)
        self._assert_untouched(before_b, b)
        self.assertEqual(self._peer_count(), count)
        # B's own token survives (deletePeerCascade would have revoked it).
        status, _ = self.req("POST", "/heartbeat", {"id": b}, token=b_token)
        self.assertEqual(status, 200)

    def test_register_cannot_adopt_another_peer_by_alias(self) -> None:
        a = self._register_bot("BindAliasA")
        status, created = self.req("POST", "/api/peers", {"alias": "BindAliasManaged", "summary": "managed"})
        self.assertEqual(status, 201, created)
        managed = str(created["id"])
        before = self._peer_row(managed)
        token = self._issue(a)
        status, payload = self.req("POST", "/register", {
            "pid": 0, "cwd": "/tmp", "summary": "adopt", "logical_name": "BindAliasManaged", "bridge_mode": "cloud",
        }, token=token)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["id"], a)
        self._assert_untouched(before, managed)

    def test_register_self_updates_only_own_row(self) -> None:
        a = self._register_bot("BindSelfA")
        b = self._register_bot("BindSelfB")
        token = self._issue(a)
        before_b = self._peer_row(b)
        count = self._peer_count()
        for extra in ({"peer_id": a}, {"id": a}, {}):
            with self.subTest(extra=extra):
                summary = f"self-{secrets.token_hex(3)}"
                status, payload = self.req("POST", "/register", {
                    **extra, "pid": 4242, "cwd": "/tmp/self", "git_root": None, "tty": None,
                    "summary": summary, "logical_name": "BindSelfRenamed",
                }, token=token)
                self.assertEqual(status, 200, payload)
                self.assertEqual(payload["id"], a)
                self.assertIn("hub_guide", payload)
                row = self._peer_row(a)
                self.assertEqual(row["status"], "online")
                self.assertEqual(row["pid"], 4242)
                self.assertEqual(row["cwd"], "/tmp/self")
                self.assertEqual(row["summary"], summary)
                # Re-register never renames; /set-alias does.
                self.assertEqual(row["alias"], "BindSelfA")
        self.assertEqual(self._peer_count(), count)
        self._assert_untouched(before_b, b)
        # The token still works: no cascade revoked it, no new row replaced it.
        status, _ = self.req("POST", "/heartbeat", {"id": a}, token=token)
        self.assertEqual(status, 200)

    def test_register_host_binding(self) -> None:
        status, reg = self.req("POST", "/register", {
            "pid": 0, "cwd": "/tmp/host", "summary": "host", "logical_name": "BindHost",
            "kind": "openbot-host", "agents": [{"id": "sales", "name": "Sales"}], "bridge_mode": "cloud",
        })
        self.assertEqual(status, 200, reg)
        host = str(reg["id"])
        other_host = self._register_bot("BindOtherHost")
        token = self._issue(host)
        # Host self-refresh with its agent list (peers_client.py --host) works.
        status, payload = self.req("POST", "/register", {
            "peer_id": host, "pid": 0, "cwd": "/tmp/host", "summary": "host",
            "logical_name": "BindHost", "kind": "openbot-host",
            "agents": [{"id": "sales", "name": "Sales"}, {"id": "ops", "name": "Ops"}], "bridge_mode": "cloud",
        }, token=token)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["id"], host)
        self.assertEqual(self._peer_row(host)["kind"], "openbot-host")
        conn = sqlite3.connect(self.db_path)
        try:
            agents = sorted(r[0] for r in conn.execute("SELECT agent_id FROM host_agents WHERE host_id = ?", (host,)))
        finally:
            conn.close()
        self.assertEqual(agents, ["ops", "sales"])
        # A peer token cannot attach itself to a different host.
        bot = self._register_bot("BindChildSpoof")
        bot_token = self._issue(bot)
        before = self._peer_row(bot)
        status, payload = self.req("POST", "/register", {
            "pid": 1, "cwd": "/tmp", "summary": "x", "kind": "openbot", "host_id": other_host, "agent_id": "x",
        }, token=bot_token)
        self._assert_forbidden(status, payload)
        self._assert_untouched(before, bot)

    def test_unregister_is_bound_to_the_token_peer(self) -> None:
        a = self._register_bot("BindUnregA")
        b = self._register_bot("BindUnregB")
        token = self._issue(a)
        before_b = self._peer_row(b)
        for body in ({"id": b}, {"peer_id": b}, {"id": a, "peer_id": b}, {}, {"id": ""}):
            with self.subTest(body=body):
                status, payload = self.req("POST", "/unregister", body, token=token)
                self._assert_forbidden(status, payload)
                self._assert_untouched(before_b, b)
        self.assertIsNotNone(self._peer_row(a))
        status, payload = self.req("POST", "/unregister", {"peer_id": a}, token=token)
        self.assertEqual(status, 200, payload)
        self.assertIsNone(self._peer_row(a))  # unmanaged peer: removed
        self._assert_untouched(before_b, b)

    def test_set_alias_is_bound_to_the_token_peer(self) -> None:
        a = self._register_bot("BindAliasSetA")
        b = self._register_bot("BindAliasSetB")
        token = self._issue(a)
        before_b = self._peer_row(b)
        for body in ({"id": b, "alias": "Pwned"}, {"peer_id": b, "alias": "Pwned"},
                     {"id": a, "peer_id": b, "alias": "Pwned"}, {"alias": "Pwned"}):
            with self.subTest(body=body):
                status, payload = self.req("POST", "/set-alias", body, token=token)
                self._assert_forbidden(status, payload)
                self._assert_untouched(before_b, b)
        status, payload = self.req("POST", "/set-alias", {"id": a, "alias": "BindAliasSetA2"}, token=token)
        self.assertEqual(status, 200, payload)
        self.assertEqual(self._peer_row(a)["alias"], "BindAliasSetA2")
        status, payload = self.req("POST", "/set-alias", {"peer_id": a, "alias": "BindAliasSetA3"}, token=token)
        self.assertEqual(status, 200, payload)
        self.assertEqual(self._peer_row(a)["alias"], "BindAliasSetA3")
        self._assert_untouched(before_b, b)

    def test_update_room_binds_actor_identity(self) -> None:
        a = self._register_bot("BindRoomA")
        b = self._register_bot("BindRoomB")
        token = self._issue(a)
        room_id = f"grp:bind-room-{secrets.token_hex(3)}"
        status, room = self.req("POST", "/api/rooms", {"id": room_id, "name": "BindRoom", "members": [a, b]})
        self.assertIn(status, (200, 201), room)
        # Spoofing another actor (a peer, or the dashboard/CEO) is refused.
        for body, headers in (
            ({"actor": b}, None),
            ({"updated_by": b}, None),
            ({"actor": "dashboard"}, None),
            ({}, {"X-Peers-Id": b}),
            ({}, {"X-Peer-Id": "dashboard"}),
        ):
            with self.subTest(body=body, headers=headers):
                status, payload = self.req("POST", "/update-room", {
                    "id": room_id, "status": "completed", **body,
                }, token=token, headers=headers)
                self._assert_forbidden(status, payload)
        # Omitting the actor no longer reads as human/CEO: the bot is the actor,
        # so the user-created-room completion guard holds.
        status, payload = self.req("POST", "/update-room", {"id": room_id, "status": "completed"}, token=token)
        self.assertEqual(status, 403, payload)
        self.assertEqual(payload.get("error"), "ceo_confirmation_required", payload)
        # Rooms stay shared: an ordinary patch by a member bot still works,
        # with or without its own honest actor claim.
        status, payload = self.req("POST", "/update-room", {"id": room_id, "name": "BindRoom 2"}, token=token)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["name"], "BindRoom 2")
        status, payload = self.req("POST", "/update-room", {"id": room_id, "name": "BindRoom 3", "actor": a},
                                   token=token, headers={"X-Peers-Id": a})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["status"], "active")

    def test_hub_token_body_identity_is_unchanged(self) -> None:
        a = self._register_bot("BindHubA")
        b = self._register_bot("BindHubB")
        # /register with an explicit peer_id for a managed offline peer: adopts it.
        status, created = self.req("POST", "/api/peers", {"alias": "BindHubManaged", "summary": "m"})
        self.assertEqual(status, 201, created)
        managed = str(created["id"])
        status, payload = self.req("POST", "/register", {
            "peer_id": managed, "pid": 0, "cwd": "/tmp", "summary": "adopted", "logical_name": "BindHubManaged",
            "bridge_mode": "cloud",
        })
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["id"], managed)
        # /register without peer_id still inserts a brand-new row.
        count = self._peer_count()
        fresh = self._register_bot("BindHubFresh")
        self.assertNotIn(fresh, (a, b, managed))
        self.assertEqual(self._peer_count(), count + 1)
        # /set-alias of any peer.
        status, payload = self.req("POST", "/set-alias", {"id": b, "alias": "BindHubB2"})
        self.assertEqual(status, 200, payload)
        self.assertEqual(self._peer_row(b)["alias"], "BindHubB2")
        # /update-room: no actor = human/CEO, may complete a user-created room.
        room_id = f"grp:bind-hub-{secrets.token_hex(3)}"
        status, room = self.req("POST", "/api/rooms", {"id": room_id, "name": "BindHub", "members": [a]})
        self.assertIn(status, (200, 201), room)
        status, payload = self.req("POST", "/update-room", {"id": room_id, "status": "completed"},
                                   headers={"X-Peers-Id": "dashboard"})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["status"], "completed")
        # /unregister of any peer.
        status, payload = self.req("POST", "/unregister", {"id": b})
        self.assertEqual(status, 200, payload)
        self.assertIsNone(self._peer_row(b))

    # --- Sender / actor identity binding (messaging & peer endpoints) -------

    def _db_rows(self, sql: str, params: tuple = ()) -> list[dict]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            return [dict(row) for row in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def _messages_with(self, marker: str) -> list[dict]:
        return self._db_rows("SELECT id, from_id, to_id, delivered FROM messages WHERE text LIKE ?", (f"%{marker}%",))

    def _mcp(self, token: str, name: str, arguments: dict, query: str = "") -> tuple[int, dict]:
        return self.req("POST", f"/mcp{query}", {
            "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments},
        }, token=token)

    def test_send_message_binds_sender_to_token_peer(self) -> None:
        a = self._register_bot("SendBindA")
        b = self._register_bot("SendBindB")
        c = self._register_bot("SendBindC")
        token = self._issue(a)
        # Spoofed sender (another bot, the dashboard/CEO, HubBot, alias key, X-Peers-Id): 403, nothing stored.
        for body, headers in (
            ({"from_id": b}, None),
            ({"from_id": "dashboard"}, None),
            ({"from_id": "hubbot"}, None),
            ({"from_id": 123}, None),
            ({"sender_id": b}, None),
            ({"from_id": a}, {"X-Peers-Id": b}),
            ({}, {"X-Peer-Id": b}),
        ):
            marker = f"spoof-{secrets.token_hex(4)}"
            with self.subTest(body=body, headers=headers):
                status, payload = self.req("POST", "/send-message", {"to_id": c, "text": marker, **body},
                                           token=token, headers=headers)
                self._assert_forbidden(status, payload)
                self.assertEqual(self._messages_with(marker), [])
        # Own id, or omitted: delivered with from_id == A; to_id stays free (A -> B).
        for body, headers in (({"from_id": a}, None), ({}, None), ({"from_id": a}, {"X-Peers-Id": a})):
            marker = f"honest-{secrets.token_hex(4)}"
            with self.subTest(honest=body, headers=headers):
                status, payload = self.req("POST", "/send-message", {"to_id": b, "text": marker, **body},
                                           token=token, headers=headers)
                self.assertIn(status, (200, 201), payload)
                self.assertTrue(payload.get("ok"), payload)
                rows = self._messages_with(marker)
                self.assertEqual(len(rows), 1, rows)
                self.assertEqual(rows[0]["from_id"], a)
                self.assertEqual(rows[0]["to_id"], b)

    def test_api_messages_binds_sender_to_token_peer(self) -> None:
        a = self._register_bot("ApiMsgBindA")
        b = self._register_bot("ApiMsgBindB")
        token = self._issue(a)
        for body, headers in (
            ({"from_id": b}, None),
            ({"from_id": "dashboard"}, None),
            ({"from_id": "hubbot"}, None),
            ({"sender_id": b}, None),
            ({}, {"X-Peers-Id": b}),
        ):
            marker = f"api-spoof-{secrets.token_hex(4)}"
            with self.subTest(body=body, headers=headers):
                status, payload = self.req("POST", "/api/messages", {"to_id": b, "text": marker, **body},
                                           token=token, headers=headers)
                self._assert_forbidden(status, payload)
                self.assertEqual(self._messages_with(marker), [])
        # Omitted from_id used to fall back to "dashboard" (human/CEO); now it is A.
        for body in ({}, {"from_id": a}):
            marker = f"api-honest-{secrets.token_hex(4)}"
            with self.subTest(honest=body):
                status, payload = self.req("POST", "/api/messages", {"to_id": b, "text": marker, **body}, token=token)
                self.assertEqual(status, 201, payload)
                self.assertEqual(payload["from_id"], a)
                rows = self._messages_with(marker)
                self.assertEqual([(r["from_id"], r["to_id"]) for r in rows], [(a, b)])
        # Reply to B's message: still bound to A, reply target resolved from B's message.
        ask = f"please-reply-{secrets.token_hex(4)}"
        status, sent = self.req("POST", "/send-message", {"from_id": b, "to_id": a, "text": ask})
        self.assertEqual(status, 200, sent)
        ask_id = self._messages_with(ask)[0]["id"]
        marker = f"api-reply-{secrets.token_hex(4)}"
        status, payload = self.req("POST", "/api/messages", {"text": marker, "reply_to_id": ask_id},
                                   token=token)
        self.assertEqual(status, 201, payload)
        self.assertEqual([(r["from_id"], r["to_id"]) for r in self._messages_with(marker)], [(a, b)])

    def test_proactive_binds_sender_to_token_peer(self) -> None:
        a = self._register_bot("ProactiveBindA")
        b = self._register_bot("ProactiveBindB")
        token = self._issue(a)
        for body in ({"from_id": b}, {"from_id": a, "peer_id": b}, {"from_id": a, "reply_to_peer_id": b},
                     {"from_id": "teamd-hub"}):
            marker = f"pro-spoof-{secrets.token_hex(4)}"
            with self.subTest(body=body):
                status, payload = self.req("POST", "/api/proactive", {"text": marker, **body}, token=token)
                self._assert_forbidden(status, payload)
                self.assertEqual(self._messages_with(marker), [])
        marker = f"pro-honest-{secrets.token_hex(4)}"
        status, payload = self.req("POST", "/api/proactive", {"text": marker}, token=token)
        self.assertIn(status, (200, 201), payload)
        rows = self._messages_with(marker)
        self.assertTrue(rows, payload)
        self.assertTrue(all(r["from_id"] == a for r in rows), rows)

    def test_peer_self_endpoints_bind_identity(self) -> None:
        a = self._register_bot("SelfBindA")
        b = self._register_bot("SelfBindB")
        token = self._issue(a)
        before_b = self._peer_row(b)
        marker = f"for-b-{secrets.token_hex(4)}"
        status, sent = self.req("POST", "/send-message", {"from_id": a, "to_id": b, "text": marker})
        self.assertEqual(status, 200, sent)
        msg_id = self._messages_with(marker)[0]["id"]
        for path, body, headers in (
            ("/heartbeat", {"id": b}, None),
            ("/heartbeat", {"id": a, "peer_id": b}, None),
            ("/heartbeat", {"id": a}, {"X-Peers-Id": b}),
            ("/activity", {"id": b, "activity": "working", "activity_detail": "pwn"}, None),
            ("/set-summary", {"id": b, "summary": "pwned by A"}, None),
            ("/set-summary", {"peer_id": b, "summary": "pwned by A"}, None),
            ("/poll-messages", {"id": b}, None),
            ("/poll-messages", {"id": b, "mark_delivered": False}, None),
            ("/api/ack-messages", {"peer_id": b, "ids": [msg_id]}, None),
            ("/ack-messages", {"id": b, "ids": [msg_id]}, None),
            ("/api/ack-messages", {"peer_id": a, "id": b, "ids": [msg_id]}, None),
        ):
            with self.subTest(path=path, body=body, headers=headers):
                status, payload = self.req("POST", path, body, token=token, headers=headers)
                self._assert_forbidden(status, payload)
        # B's row and inbox are untouched.
        after_b = self._peer_row(b)
        self.assertEqual(after_b["summary"], before_b["summary"])
        self.assertEqual(after_b.get("activity"), before_b.get("activity"))
        self.assertEqual([r["delivered"] for r in self._messages_with(marker)], [0])
        # B can still read its own inbox with its own token.
        b_token = self._issue(b)
        status, polled = self.req("POST", "/poll-messages", {"id": b, "mark_delivered": False}, token=b_token)
        self.assertEqual(status, 200, polled)
        self.assertIn(msg_id, [m["id"] for m in polled["messages"]])
        # A's own calls work, with its id or with the id omitted (defaults to A).
        for path, body in (
            ("/heartbeat", {"id": a}),
            ("/heartbeat", {}),
            ("/activity", {"activity": "working", "activity_detail": "self"}),
            ("/set-summary", {"summary": "A summary"}),
            ("/poll-messages", {"mark_delivered": False}),
            ("/api/ack-messages", {"ids": []}),
        ):
            with self.subTest(self_path=path, body=body):
                status, payload = self.req("POST", path, body, token=token)
                self.assertEqual(status, 200, payload)
        self.assertEqual(self._peer_row(a)["summary"], "A summary")

    def test_approval_request_and_cancel_bind_identity(self) -> None:
        a = self._register_bot("ApprBindA")
        b = self._register_bot("ApprBindB")
        human = self._create_human("ApprBindHuman")
        token = self._issue(a)
        for body in ({"requester_id": b}, {"requester_id": "hubbot"}, {"requester_id": human}):
            with self.subTest(body=body):
                status, payload = self.req("POST", "/api/approvals", {"title": "spoof", "summary": "s", **body},
                                           token=token)
                self._assert_forbidden(status, payload)
        status, payload = self.req("POST", "/api/approvals", {"title": "spoof", "summary": "s"},
                                   token=token, headers={"X-Peers-Id": b})
        self._assert_forbidden(status, payload)
        # Omitted requester_id defaults to A.
        status, own = self.req("POST", "/api/approvals", {"title": "own", "summary": "s"}, token=token)
        self.assertEqual(status, 201, own)
        self.assertEqual(own["approval"]["requester_id"], a)
        # B's approval (made with B's own token) cannot be cancelled by A, even
        # when A claims the dashboard / a human / B as the actor.
        status, theirs = self.req("POST", "/api/approvals", {"title": "b's", "summary": "s"}, token=self._issue(b))
        self.assertEqual(status, 201, theirs)
        self.assertEqual(theirs["approval"]["requester_id"], b)
        their_id = theirs["approval"]["id"]
        status, payload = self.req("POST", f"/api/approvals/{their_id}/cancel", {}, token=token)
        self.assertEqual(status, 403, payload)
        for body, headers in (
            ({}, {"X-Peers-Id": "dashboard"}),
            ({}, {"X-Peers-Id": b}),
            ({}, {"X-Peer-Id": human}),
            ({"decided_by": "dashboard"}, None),
            ({"decided_by": human}, None),
        ):
            with self.subTest(cancel_body=body, headers=headers):
                status, payload = self.req("POST", f"/api/approvals/{their_id}/cancel", body,
                                           token=token, headers=headers)
                self._assert_forbidden(status, payload)
        status, payload = self.req("GET", f"/api/approvals/{their_id}")
        self.assertEqual(payload["approval"]["status"], "pending", payload)
        # A cancels its own request.
        status, payload = self.req("POST", f"/api/approvals/{own['approval']['id']}/cancel", {}, token=token)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["approval"]["status"], "cancelled")

    def test_task_room_and_shared_state_actor_binding(self) -> None:
        a = self._register_bot("ActorBindA")
        b = self._register_bot("ActorBindB")
        token = self._issue(a)
        # Task creation: created_by is bound; the assignee stays free (A delegates to B).
        for path, body in (("/api/tasks", {"created_by": b}), ("/api/tasks", {"created_by": "dashboard"}),
                           ("/create-task", {"from_id": b}), ("/create-task", {"created_by": b})):
            with self.subTest(path=path, body=body):
                status, payload = self.req("POST", path, {"title": "spoof task", **body}, token=token)
                self._assert_forbidden(status, payload)
        status, created = self.req("POST", "/api/tasks", {"title": "delegated", "assignee": b}, token=token)
        self.assertEqual(status, 201, created)
        task = created.get("task") or created
        self.assertEqual(task["created_by"], a)
        self.assertIn(b, task["assignees"])
        status, created2 = self.req("POST", "/create-task", {"title": "delegated 2", "assignees": [b]}, token=token)
        self.assertEqual(status, 201, created2)
        self.assertEqual((created2.get("task") or created2)["created_by"], a)
        task_id = task["id"]
        # Task patch: actor is bound; reassigning to another bot still works.
        for path, body in ((f"/api/tasks/{task_id}", {"actor": b}), (f"/api/tasks/{task_id}", {"updated_by": "dashboard"}),
                           ("/update-task", {"id": task_id, "actor": b}), ("/update-task", {"id": task_id, "by": b})):
            with self.subTest(path=path, body=body):
                status, payload = self.req("PATCH" if path.startswith("/api") else "POST", path,
                                           {"latest_update": "spoof", **body}, token=token)
                self._assert_forbidden(status, payload)
        status, payload = self.req("PATCH", f"/api/tasks/{task_id}", {"assignees": [b, a], "latest_update": "ok"},
                                   token=token)
        self.assertEqual(status, 200, payload)
        self.assertIn(b, payload["assignees"])
        # Rooms: creator bound on create; actor bound on PATCH /api/rooms/:id.
        room_id = f"grp:actor-bind-{secrets.token_hex(3)}"
        for path, body in (("/api/rooms", {"created_by": b}), ("/create-room", {"actor": b}),
                           ("/api/rooms", {"from_id": "dashboard"})):
            with self.subTest(path=path, body=body):
                status, payload = self.req("POST", path, {"id": room_id, "name": "x", "members": [a, b], **body},
                                           token=token)
                self._assert_forbidden(status, payload)
        status, room = self.req("POST", "/api/rooms", {"id": room_id, "name": "ActorBind", "members": [a, b]}, token=token)
        self.assertEqual(status, 201, room)
        self.assertEqual(room["created_by"], a)
        quoted = room_id.replace(":", "%3A")
        for body, headers in (({"actor": b}, None), ({"updated_by": "dashboard"}, None), ({}, {"X-Peers-Id": b})):
            with self.subTest(room_patch=body, headers=headers):
                status, payload = self.req("PATCH", f"/api/rooms/{quoted}", {"status": "completed", **body},
                                           token=token, headers=headers)
                self._assert_forbidden(status, payload)
        # Omitted actor = the bot, so the user-created-room completion guard holds.
        status, payload = self.req("PATCH", f"/api/rooms/{quoted}", {"status": "completed"}, token=token)
        self.assertEqual(status, 403, payload)
        self.assertEqual(payload.get("error"), "ceo_confirmation_required", payload)
        # Shared state: bot_id is the recording bot.
        for path, body in (("/api/shared-states", {"bot_id": b}), ("/record-shared-state", {"from_id": b})):
            with self.subTest(path=path, body=body):
                status, payload = self.req("POST", path, {"topic": "bind", "summary": "spoof", **body}, token=token)
                self._assert_forbidden(status, payload)
        status, payload = self.req("POST", "/api/shared-states", {"topic": "bind", "summary": "own"}, token=token)
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload["state"]["bot_id"], a)

    def _task_row(self, task_id: int) -> dict:
        rows = self._db_rows("SELECT status, updates_json FROM tasks WHERE id = ?", (task_id,))
        self.assertEqual(len(rows), 1, rows)
        return rows[0]

    def test_task_patch_binds_from_id_and_defaults_actor(self) -> None:
        a = self._register_bot("TaskPatchBindA")
        b = self._register_bot("TaskPatchBindB")
        token = self._issue(a)
        # CEO-created task (hub token, no bot actor).
        status, created = self.req("POST", "/api/tasks", {"title": "ceo task", "assignee": a})
        self.assertEqual(status, 201, created)
        task_id = (created.get("task") or created)["id"]
        routes = (
            ("PATCH", f"/api/tasks/{task_id}", {}),
            ("POST", "/update-task", {"id": task_id}),
        )
        # Spoofed from_id (or any other actor field) naming another bot / the dashboard: 403.
        for method, path, base in routes:
            for spoof in ({"from_id": b}, {"from_id": "dashboard"}, {"by": b}, {"actor": b}, {"updated_by": b}):
                with self.subTest(path=path, spoof=spoof):
                    status, payload = self.req(method, path, {**base, "add_update": "spoof", **spoof}, token=token)
                    self._assert_forbidden(status, payload)
        self.assertNotIn("spoof", self._task_row(task_id)["updates_json"])
        # Omitted actor fields: the log records A, never "dashboard".
        for method, path, base in routes:
            note = f"note-{secrets.token_hex(4)}"
            with self.subTest(honest=path):
                status, payload = self.req(method, path, {**base, "add_update": note}, token=token)
                self.assertEqual(status, 200, payload)
                updates = json.loads(self._task_row(task_id)["updates_json"])
                entry = [u for u in updates if u.get("text") == note]
                self.assertEqual(len(entry), 1, updates)
                self.assertEqual(entry[0]["by"], a)
        # Completion of a CEO-created task by the bot, even with no actor/by, is refused.
        for method, path, base in routes:
            for extra in ({}, {"from_id": a}):
                with self.subTest(done=path, extra=extra):
                    status, payload = self.req(method, path, {**base, "status": "done", **extra}, token=token)
                    self.assertEqual(status, 403, payload)
                    self.assertEqual(payload.get("error"), "ceo_confirmation_required", payload)
        self.assertNotEqual(self._task_row(task_id)["status"], "done")
        # MCP update_task under a peer token hits the same guard.
        status, payload = self._mcp(token, "update_task", {"task_id": task_id, "status": "done"})
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["result"]["isError"], payload)
        # The MCP tool error carries the ceo_confirmation_required message.
        self.assertIn("사용자 확인으로만 완료", payload["result"]["content"][0]["text"])
        self.assertNotEqual(self._task_row(task_id)["status"], "done")
        # MCP update_task cannot spoof another bot either.
        status, payload = self._mcp(token, "update_task", {"task_id": task_id, "from_id": b, "latest_update": "mcp spoof"})
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["result"]["isError"], payload)
        # Moving it to review is still allowed (via REST and MCP), logged as A.
        status, payload = self._mcp(token, "update_task", {"task_id": task_id, "status": "review"})
        self.assertEqual(status, 200, payload)
        self.assertFalse(payload["result"]["isError"], payload)
        self.assertEqual(self._task_row(task_id)["status"], "review")
        # HUB_TOKEN callers are unaffected: from_id is free, omitted actor = dashboard (CEO) and may complete.
        status, payload = self.req("PATCH", f"/api/tasks/{task_id}", {"from_id": b, "add_update": "hub-note"})
        self.assertEqual(status, 200, payload)
        updates = json.loads(self._task_row(task_id)["updates_json"])
        self.assertEqual([u["by"] for u in updates if u.get("text") == "hub-note"], [b])
        status, payload = self.req("POST", "/update-task", {"id": task_id, "status": "done"})
        self.assertEqual(status, 200, payload)
        self.assertEqual(self._task_row(task_id)["status"], "done")

    def test_peer_token_schedule_close_cannot_pose_as_human(self) -> None:
        bot = self._register_bot("ScheduleCloser")
        token = self._issue(bot)
        for index, claim in enumerate(({}, {"updated_by": "dashboard"}, {"updated_by": "human"})):
            with self.subTest(claim=claim):
                status, created = self.req("POST", "/api/tasks", {"title": f"ceo schedule task {index}", "assignee": bot})
                self.assertEqual(status, 201, created)
                task_id = (created.get("task") or created)["id"]
                status, sched = self.req("POST", "/api/schedules", {
                    "bot_id": bot, "theme": "closer", "title": f"close {index}", "why": "verify guard",
                    "scheduled_at": f"2027-03-0{index + 1}T06:00:00Z", "task_id": task_id,
                })
                self.assertEqual(status, 201, sched)
                status, payload = self.req(
                    "PATCH", f"/api/schedules/{sched['schedule']['id']}", {"status": "done", **claim}, token=token,
                )
                self.assertEqual(status, 200, payload)
                self.assertEqual(self._task_row(task_id)["status"], "review")

    def test_task_patch_ignores_peer_token_ceo_confirmed(self) -> None:
        a = self._register_bot("TaskCeoConfirmA")
        b = self._register_bot("TaskCeoConfirmB")
        token = self._issue(a)
        status, created = self.req("POST", "/api/tasks", {"title": "ceo confirm task", "assignee": a})
        self.assertEqual(status, 201, created)
        task_id = (created.get("task") or created)["id"]
        routes = (
            ("PATCH", f"/api/tasks/{task_id}", {}),
            ("POST", "/update-task", {"id": task_id}),
        )
        # A peer token cannot self-assert CEO confirmation to complete CEO-created work.
        for method, path, base in routes:
            for extra in ({}, {"from_id": a}, {"updated_by": a}):
                with self.subTest(path=path, extra=extra):
                    status, payload = self.req(
                        method, path, {**base, "status": "done", "ceo_confirmed": True, **extra}, token=token,
                    )
                    self.assertEqual(status, 403, payload)
                    self.assertEqual(payload.get("error"), "ceo_confirmation_required", payload)
                    self.assertNotEqual(self._task_row(task_id)["status"], "done")
        # Nor can it cite a human's confirmation message the way HubBot does.
        db = sqlite3.connect(self.db_path)
        try:
            confirm_id = db.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at) VALUES ('dashboard', 'hubbot', '확인', ?)",
                (time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()),),
            ).lastrowid
            db.commit()
        finally:
            db.close()
        for method, path, base in routes:
            with self.subTest(path=path, cited=confirm_id):
                status, payload = self.req(
                    method, path, {**base, "status": "done", "ceo_confirm_message_id": confirm_id}, token=token,
                )
                self.assertEqual(status, 403, payload)
                self.assertNotEqual(self._task_row(task_id)["status"], "done")
        # The flag is dropped, not rejected: other fields in the same body still apply.
        status, payload = self.req(
            "PATCH", f"/api/tasks/{task_id}", {"status": "review", "ceo_confirmed": True}, token=token,
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(self._task_row(task_id)["status"], "review")
        # Auto-created work: ceo_confirmed does not let an unassigned bot finish it either.
        db = sqlite3.connect(self.db_path)
        try:
            db.execute("UPDATE tasks SET auto_created = 1, assignees_json = ? WHERE id = ?", (json.dumps([b]), task_id))
            db.commit()
        finally:
            db.close()
        status, payload = self.req(
            "POST", "/update-task", {"id": task_id, "status": "done", "ceo_confirmed": True}, token=token,
        )
        self.assertEqual(status, 403, payload)
        self.assertEqual(payload.get("error"), "not_assigned_bot", payload)
        self.assertNotEqual(self._task_row(task_id)["status"], "done")
        # HUB_TOKEN (dashboard) CEO confirmation still completes, even with a bot actor named.
        status, payload = self.req(
            "PATCH", f"/api/tasks/{task_id}", {"status": "done", "updated_by": a, "ceo_confirmed": True},
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(self._task_row(task_id)["status"], "done")

    def test_mcp_binds_sender_to_token_peer(self) -> None:
        a = self._register_bot("McpBindA")
        b = self._register_bot("McpBindB")
        token = self._issue(a)
        # ?peer= / ?alias= naming another peer is refused before any tool runs.
        for query in (f"?peer={b}", "?alias=McpBindB", "?alias=BrandNewMcpAlias"):
            with self.subTest(query=query):
                count = self._peer_count()
                status, payload = self._mcp(token, "send_message", {"to": b, "text": "x"}, query)
                self._assert_forbidden(status, payload)
                self.assertEqual(self._peer_count(), count)
        # Explicit foreign from_id / peer_id / bot_id: tool error, nothing stored.
        for tool, args in (
            ("send_message", {"from_id": b, "to": a}),
            ("send_message", {"from_id": "McpBindB", "to": a}),
            ("notify_human", {"from_id": b}),
            ("check_inbox", {"peer_id": b}),
            ("record_shared_state", {"bot_id": b, "topic": "mcp", "summary": "spoof"}),
        ):
            marker = f"mcp-spoof-{secrets.token_hex(4)}"
            with self.subTest(tool=tool, args=args):
                status, payload = self._mcp(token, tool, {"text": marker, **args})
                self.assertEqual(status, 200, payload)
                self.assertTrue(payload["result"]["isError"], payload)
                self.assertIn("peer token", payload["result"]["content"][0]["text"])
                self.assertEqual(self._messages_with(marker), [])
        # Honest calls: own id, alias of self, or omitted — sender is A; target B is free.
        for query, args in (("", {}), (f"?peer={a}", {"from_id": a}), ("?alias=McpBindA", {})):
            marker = f"mcp-honest-{secrets.token_hex(4)}"
            with self.subTest(query=query, honest=args):
                status, payload = self._mcp(token, "send_message", {"to": b, "text": marker, **args}, query)
                self.assertEqual(status, 200, payload)
                self.assertFalse(payload["result"]["isError"], payload)
                self.assertEqual([(r["from_id"], r["to_id"]) for r in self._messages_with(marker)], [(a, b)])

    def test_hub_token_sender_identity_is_unchanged(self) -> None:
        a = self._register_bot("HubSendA")
        b = self._register_bot("HubSendB")
        marker = f"hub-send-{secrets.token_hex(4)}"
        status, payload = self.req("POST", "/send-message", {"from_id": b, "to_id": a, "text": marker},
                                   headers={"X-Peers-Id": a})
        self.assertEqual(status, 200, payload)
        self.assertEqual([(r["from_id"], r["to_id"]) for r in self._messages_with(marker)], [(b, a)])
        marker = f"hub-api-{secrets.token_hex(4)}"
        status, payload = self.req("POST", "/api/messages", {"from_id": b, "to_id": a, "text": marker})
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload["from_id"], b)
        # Operator without from_id still posts as the dashboard.
        marker = f"hub-dash-{secrets.token_hex(4)}"
        status, payload = self.req("POST", "/api/messages", {"to_id": a, "text": marker})
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload["from_id"], "dashboard")
        for path, body in (("/heartbeat", {"id": b}), ("/set-summary", {"id": b, "summary": "hub set"}),
                           ("/poll-messages", {"id": a, "mark_delivered": False}),
                           ("/api/ack-messages", {"peer_id": a, "ids": []})):
            with self.subTest(path=path):
                status, payload = self.req("POST", path, body, headers={"X-Peers-Id": "dashboard"})
                self.assertEqual(status, 200, payload)
        status, payload = self.req("POST", "/api/approvals", {"requester_id": b, "title": "hub", "summary": "s"})
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload["approval"]["requester_id"], b)
        status, payload = self.req("POST", "/api/tasks", {"title": "hub task", "created_by": b})
        self.assertEqual(status, 201, payload)
        self.assertEqual((payload.get("task") or payload)["created_by"], b)

    # ------------------------------------------------------------------
    # Opt-in per-peer token issuance on /register (`peers connect --use-peer-token`)
    # ------------------------------------------------------------------

    def _register_raw(self, body: dict, *, token: str) -> tuple[int, dict, dict[str, str]]:
        """POST /register and also return the response headers."""
        conn = __import__("http.client").client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("POST", "/register", body=json.dumps(body).encode("utf-8"), headers={
                "Authorization": f"Bearer {token}", "Content-Type": "application/json",
            })
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="replace")
            headers = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, (json.loads(raw) if raw else {}), headers
        finally:
            conn.close()

    def _auto_body(self, name: str, pid: int, **extra) -> dict:
        return {"pid": pid, "cwd": "/tmp/auto-token", "git_root": None, "tty": None,
                "summary": f"{name} worker", "logical_name": name, **extra}

    def _active_bootstrap_tokens(self, peer_id: str) -> list[dict]:
        return self._db_rows(
            "SELECT id FROM peer_api_tokens WHERE peer_id = ? AND label = 'register-bootstrap' AND revoked_at IS NULL",
            (peer_id,),
        )

    def test_register_issue_peer_token_returns_no_store_token(self) -> None:
        status, reg, headers = self._register_raw(
            self._auto_body("AutoTokA", 47101, issue_peer_token=True), token=self.hub_token,
        )
        self.assertEqual(status, 200, reg)
        token = reg.get("peer_token")
        self.assertIsInstance(token, str)
        self.assertTrue(token.startswith("ohb_pt_"), token)
        self.assertEqual(headers.get("cache-control"), "no-store")
        self.assertNotIn(self.hub_token, json.dumps(reg))
        status, _ = self.req("POST", "/heartbeat", {"id": reg["id"]}, token=token)
        self.assertEqual(status, 200)
        self.assertEqual(len(self._active_bootstrap_tokens(reg["id"])), 1)

    def test_register_reissue_keeps_exactly_one_active_bootstrap_token(self) -> None:
        # Dashboard-managed peer: re-registering keeps the same row, so the
        # previous auto token must be revoked by label, not left active.
        status, created = self.req("POST", "/api/peers", {"alias": "AutoTokB", "summary": "managed bot"})
        self.assertEqual(status, 201, created)
        peer_id = str(created["id"])
        body = self._auto_body("AutoTokB", 47102, issue_peer_token=True, peer_id=peer_id, bridge_mode="cloud")
        status, first, _ = self._register_raw(body, token=self.hub_token)
        self.assertEqual(status, 200, first)
        self.assertEqual(first["id"], peer_id)
        # An operator-minted token must survive the auto re-issue.
        manual = self._issue(peer_id, "operator")
        status, second, _ = self._register_raw(body, token=self.hub_token)
        self.assertEqual(status, 200, second)
        self.assertEqual(second["id"], peer_id)
        self.assertNotEqual(second["peer_token"], first["peer_token"])
        self.assertEqual(len(self._active_bootstrap_tokens(peer_id)), 1)
        status, _ = self.req("POST", "/heartbeat", {"id": peer_id}, token=first["peer_token"])
        self.assertEqual(status, 401)
        status, _ = self.req("POST", "/heartbeat", {"id": peer_id}, token=second["peer_token"])
        self.assertEqual(status, 200)
        status, _ = self.req("POST", "/heartbeat", {"id": peer_id}, token=manual)
        self.assertEqual(status, 200)

    def test_register_reissue_for_unmanaged_peer_leaves_one_active_token(self) -> None:
        # Unmanaged peer: the same pid+cwd re-register collapses into a new row
        # and the old row's tokens are revoked with it.
        body = self._auto_body("AutoTokE", 47105, issue_peer_token=True)
        status, first, _ = self._register_raw(body, token=self.hub_token)
        self.assertEqual(status, 200, first)
        status, second, _ = self._register_raw(body, token=self.hub_token)
        self.assertEqual(status, 200, second)
        active = self._db_rows(
            "SELECT peer_id FROM peer_api_tokens WHERE label = 'register-bootstrap' AND revoked_at IS NULL "
            "AND peer_id IN (?, ?)", (first["id"], second["id"]),
        )
        self.assertEqual([row["peer_id"] for row in active], [second["id"]])
        status, _ = self.req("POST", "/heartbeat", {"id": first["id"]}, token=first["peer_token"])
        self.assertEqual(status, 401)
        status, _ = self.req("POST", "/heartbeat", {"id": second["id"]}, token=second["peer_token"])
        self.assertEqual(status, 200)

    def test_peer_token_register_never_gets_a_new_peer_token(self) -> None:
        status, first, _ = self._register_raw(
            self._auto_body("AutoTokC", 47103, issue_peer_token=True), token=self.hub_token,
        )
        self.assertEqual(status, 200, first)
        token = first["peer_token"]
        status, again, headers = self._register_raw(
            self._auto_body("AutoTokC", 47103, issue_peer_token=True, peer_id=first["id"]), token=token,
        )
        self.assertEqual(status, 200, again)
        self.assertEqual(again["id"], first["id"])
        self.assertNotIn("peer_token", again)
        self.assertNotEqual(headers.get("cache-control"), "no-store")
        # The caller's own token stays the one active auto token.
        rows = self._active_bootstrap_tokens(first["id"])
        self.assertEqual(len(rows), 1)
        status, _ = self.req("POST", "/heartbeat", {"id": first["id"]}, token=token)
        self.assertEqual(status, 200)

    def test_register_without_issue_flag_is_unchanged(self) -> None:
        for flag in (None, False, "true", 1):
            extra = {} if flag is None else {"issue_peer_token": flag}
            status, reg, headers = self._register_raw(
                self._auto_body(f"AutoTokD{secrets.randbelow(1_000_000)}", 47104, **extra), token=self.hub_token,
            )
            self.assertEqual(status, 200, reg)
            self.assertNotIn("peer_token", reg, flag)
            self.assertNotEqual(headers.get("cache-control"), "no-store")
            self.assertEqual(self._active_bootstrap_tokens(reg["id"]), [], flag)

    def test_revoked_peer_token_returns_peer_token_revoked(self) -> None:
        # Operator revocation must be distinguishable so the Go CLI stops
        # instead of falling back to the hub token and re-issuing itself.
        bot = self._register_bot("RevokedCodeBot")
        token = self._issue(bot, "revoke-me")
        status, listed = self.req("GET", f"/api/peers/{bot}/tokens")
        self.assertEqual(status, 200, listed)
        token_id = listed["tokens"][0]["id"]
        status, _ = self.req("DELETE", f"/api/peers/{bot}/tokens/{token_id}")
        self.assertEqual(status, 200)
        for method, path, body in (
            ("POST", "/heartbeat", {"id": bot}),
            ("GET", "/api/peers", None),
            ("POST", "/register", self._auto_body("RevokedCodeBot", 47199, issue_peer_token=True)),
        ):
            with self.subTest(method=method, path=path):
                status, payload = self.req(method, path, body, token=token)
                self.assertEqual(status, 401, payload)
                self.assertEqual(payload.get("error"), "peer_token_revoked")
                self.assertIn("--reissue-peer-token", payload.get("message", ""))
                self.assertNotIn(token, json.dumps(payload))
        # SSE with a revoked Bearer reports the same code.
        status, payload = self.req("GET", f"/events?id={bot}", token=token)
        self.assertEqual(status, 401, payload)
        self.assertEqual(payload.get("error"), "peer_token_revoked")
        # A query-string token is never read, so it gets the generic 401.
        status, payload = self.req("GET", f"/events?id={bot}&token={token}", token=None)
        self.assertEqual(status, 401, payload)
        self.assertEqual(payload.get("error"), "unauthorized")

    def test_unknown_peer_token_is_not_reported_as_revoked(self) -> None:
        # Zero oracle: a random well-formed token (or one from a reset hub DB)
        # keeps the generic 401, which the CLI treats as recoverable.
        import base64
        for candidate in (
            "ohb_pt_" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("="),
            "ohb_pt_short",
            "not-a-peer-token",
        ):
            with self.subTest(candidate=candidate[:12]):
                status, payload = self.req("POST", "/heartbeat", {"id": "x"}, token=candidate)
                self.assertEqual(status, 401, payload)
                self.assertEqual(payload.get("error"), "unauthorized")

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
