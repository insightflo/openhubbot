"""Per-peer API tokens (broker/peer_tokens.ts).

A bot that authenticates with its own peer token can do ordinary bot traffic,
but can never act as a human operator: it cannot decide approval cards (even
when it claims ``decided_by: "dashboard"``), read the hub token, mint tokens or
create cloud bootstraps.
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
                self.assertEqual(payload.get("error"), "human_only")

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


if __name__ == "__main__":
    unittest.main()
