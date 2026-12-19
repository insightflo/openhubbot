from __future__ import annotations

import json
import os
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
TOKEN = "test-proactive-token"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class BrokerProactiveMessagingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "peers.db"
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        env = os.environ.copy()
        env.update(
            {
                "CLAUDE_PEERS_PORT": str(self.port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(self.db_path),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
            }
        )
        self.proc = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + 10.0
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{self.base}/health", timeout=0.5) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("Broker failed to start in time")

    def tearDown(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.tmp.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None) -> dict:
        headers = {"Authorization": f"Bearer {TOKEN}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _req_status(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        """Same as `_req` but surfaces non-2xx bodies instead of raising."""
        headers = {"Authorization": f"Bearer {TOKEN}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_proactive_virtual_dashboard_then_human_and_room_isolation(self) -> None:
        # 1) Register a bot when NO human peer exists yet.
        bot = self._req(
            "POST",
            "/register",
            {"pid": 1001, "cwd": "/tmp", "git_root": None, "tty": None, "summary": "RoutineBot", "logical_name": "RoutineBot"},
        )
        bot_id = bot["id"]

        # 2) Proactive POST /api/proactive with alias resolves to virtual "dashboard" & direct:<bot_id>.
        r0 = self._req(
            "POST",
            "/api/proactive",
            {"from_id": "RoutineBot", "text": "⏰ [루틴 완료] 첫 번째 자동 보고"},
        )
        self.assertTrue(r0["ok"])
        self.assertEqual(r0["to_id"], "dashboard")
        self.assertEqual(r0["room_id"], f"direct:{bot_id}")

        # Verify it shows up in GET /api/messages?room_id=direct:<bot_id>
        direct_msgs = self._req("GET", f"/api/messages?room_id=direct:{bot_id}")["messages"]
        self.assertTrue(any("첫 번째 자동 보고" in m["text"] for m in direct_msgs))

        # 3) Register a human peer and have them message the bot inside a group room.
        human = self._req(
            "POST",
            "/api/peers",
            {"alias": "Operator", "role": "human", "summary": "Human Operator"},
        )
        human_id = human["id"]
        self._req(
            "POST",
            "/send-message",
            {"from_id": human_id, "to_id": bot_id, "room_id": "grp:standup", "text": "그룹에서 질문"},
        )

        # 4) Normal reply without room_id inherits grp:standup (existing behavior preserved).
        r_reply = self._req(
            "POST",
            "/send-message",
            {"from_id": bot_id, "to_id": "human", "text": "그룹 질문에 대한 답장"},
        )
        self.assertTrue(r_reply["ok"])
        self.assertEqual(r_reply["to_id"], human_id)
        grp_msgs = self._req("GET", "/api/messages?room_id=grp:standup")["messages"]
        self.assertTrue(any("그룹 질문에 대한 답장" in m["text"] for m in grp_msgs))

        # 5) Proactive message without room_id must NOT inherit grp:standup; it lands in direct:<bot_id>.
        r_pro = self._req(
            "POST",
            "/send-message",
            {"from_id": bot_id, "to_id": "human", "proactive": True, "text": "⏰ [루틴 완료] 두 번째 자동 보고"},
        )
        self.assertTrue(r_pro["ok"])
        self.assertEqual(r_pro["to_id"], human_id)
        self.assertEqual(r_pro["room_id"], f"direct:{bot_id}")

        # 6) MCP notify_human tool works identically and lands in direct:<bot_id>.
        mcp_resp = self._req(
            "POST",
            f"/mcp?peer={bot_id}",
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "notify_human", "arguments": {"text": "MCP 자발적 보고"}},
            },
        )
        content_json = json.loads(mcp_resp["result"]["content"][0]["text"])
        self.assertTrue(content_json["ok"])
        self.assertEqual(content_json["to_id"], human_id)
        self.assertEqual(content_json["room_id"], f"direct:{bot_id}")


    def test_proactive_unregistered_sender_persisted_flagged_and_reply_structured_404(self) -> None:
        """Issue #208: an unregistered external sender (`teamd-hub`) is
        persisted as a system notice (never dropped), its ghost `direct:` room
        is never presented as a normal registered DM room, and a CEO reply
        fails with the structured `unregistered_sender` 404."""
        human = self._req(
            "POST",
            "/api/peers",
            {"alias": "Operator", "role": "human", "summary": "Human Operator"},
        )

        # 1) External system notice with an unregistered from_id: accepted and
        #    persisted, not dropped.
        notice = self._req(
            "POST",
            "/api/proactive",
            {
                "from_id": "teamd-hub",
                "to_id": "human",
                "room_id": "direct:teamd-hub",
                "text": "⚠️ 외부 시스템 알림: 배포 게이트가 열려 있습니다",
            },
        )
        self.assertTrue(notice["ok"], notice)
        room_msgs = self._req("GET", "/api/messages?room_id=direct:teamd-hub")["messages"]
        self.assertTrue(any("외부 시스템 알림" in m["text"] for m in room_msgs))
        self.assertTrue(all(m["from_id"] == "teamd-hub" for m in room_msgs))
        # Persisted as an external system notification, not a peer message.
        self.assertTrue(all(m.get("from_kind") == "system" for m in room_msgs))

        # 2) Ghost room stays listed for history but is flagged so clients never
        #    present it as a normal registered 1:1 DM room.
        direct_rooms = self._req("GET", "/api/rooms?kind=direct")["rooms"]
        ghost_rooms = [r for r in direct_rooms if r["id"] == "direct:teamd-hub"]
        self.assertEqual(
            [r for r in ghost_rooms if r.get("peer_registered", True)],
            [],
            "unregistered ghost direct room must not look like a registered DM",
        )
        if ghost_rooms:  # flagged listing keeps the thread discoverable
            self.assertFalse(ghost_rooms[0]["peer_registered"])
            self.assertTrue(ghost_rooms[0]["unregistered"])

        # 3) Replying directly to the unregistered sender returns the structured
        #    404 (peer_not_found backward compatibility + unregistered_sender).
        status, err = self._req_status(
            "POST",
            "/api/messages",
            {
                "from_id": human["id"],
                "to_id": "teamd-hub",
                "room_id": "direct:teamd-hub",
                "text": "답장 시도",
            },
        )
        self.assertEqual(status, 404, err)
        self.assertEqual(err["error"], "peer_not_found")
        self.assertEqual(err["reason"], "unregistered_sender")
        self.assertIn("등록되지 않은 발신자", err["message"])
        self.assertIn("teamd-hub", err["message"])

        # 4) The CEO inbox respond lane flags the unregistered sender so clients
        #    render it as a read-only notice thread.
        inbox = self._req("GET", f"/api/inbox?viewer_id={human['id']}")
        lanes = [item for item in inbox["respond"] if item["peer_id"] == "teamd-hub"]
        self.assertTrue(lanes, inbox["respond"])
        self.assertFalse(lanes[0]["peer_registered"])

    def test_proactive_reply_to_peer_id_hint_maps_registered_canonical_id(self) -> None:
        """Issue #208: `reply_to_peer_id` (or `peer_id`) maps an unregistered
        proactive sender onto the registered canonical peer id via the shared
        identity resolvers, so the notice thread lands in the peer's own room."""
        bot = self._req(
            "POST",
            "/register",
            {"pid": 2108, "cwd": "/tmp", "git_root": None, "tty": None, "summary": "PeersTeam", "logical_name": "PeersTeam"},
        )
        bot_id = bot["id"]
        human = self._req(
            "POST",
            "/api/peers",
            {"alias": "Operator", "role": "human", "summary": "Human Operator"},
        )

        # Explicit reply_to_peer_id hint resolves to the canonical peer id.
        hinted = self._req(
            "POST",
            "/api/proactive",
            {
                "from_id": "teamd-hub",
                "reply_to_peer_id": bot_id,
                "to_id": "human",
                "text": "알림을 등록된 피어로 보냅니다",
            },
        )
        self.assertTrue(hinted["ok"], hinted)
        self.assertEqual(hinted["room_id"], f"direct:{bot_id}")
        hinted_msgs = self._req("GET", f"/api/messages?room_id=direct:{bot_id}")["messages"]
        self.assertTrue(any(m["from_id"] == bot_id for m in hinted_msgs))

        # Alias form via `peer_id` (logical name) resolves to the same canonical id.
        aliased = self._req(
            "POST",
            "/api/proactive",
            {
                "from_id": "teamd-hub",
                "peer_id": "PeersTeam",
                "to_id": "human",
                "text": "별칭으로도 등록된 피어로 매핑됩니다",
            },
        )
        self.assertTrue(aliased["ok"], aliased)
        aliased_msgs = self._req("GET", f"/api/messages?room_id=direct:{bot_id}")["messages"]
        self.assertTrue(any("별칭으로도" in m["text"] and m["from_id"] == bot_id for m in aliased_msgs))

        # No ghost direct:teamd-hub room was ever created for the mapped sends.
        direct_rooms = self._req("GET", "/api/rooms?kind=direct")["rooms"]
        self.assertNotIn("direct:teamd-hub", {r["id"] for r in direct_rooms})

if __name__ == "__main__":
    unittest.main()
