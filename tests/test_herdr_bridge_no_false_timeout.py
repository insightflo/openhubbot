"""Regression tests for the false "새 응답을 감지하지 못했습니다" herdr warning.

The legacy Python ``herdr_bridge.py`` was retired (Go-superseded, commit
af8065f); the connector that posts the no-response warning today is the Go
``internal/connect/herdr.go`` HerdrAgent, guarded by
``HerdrAgent.directReplyAlreadySent``. These tests pin the fix from two sides:

1. **Broker contract (live)** — spin up the real ``broker.remote-hub.ts`` and
   verify the exact data the Go guard consults: ``GET /api/rooms/{room_id}/messages``
   must expose a substantive direct reply posted by the bridge's own peer
   (e.g. via ``peers send`` / ``POST /api/messages``) *after* the incoming
   message id, and must equally *not* report one when only other peers, older
   own messages, or the bridge's own operational status lines are present.
2. **Connector contract (source)** — the Go connector must keep implementing
   the suppression guard (bounded limit/timeout budget, fail-safe error path,
   suppression log line) and its behavioral Go tests must stay in place.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
HERDR_GO = REPO_ROOT / "internal" / "connect" / "herdr.go"
HERDR_GUARD_GO_TEST = REPO_ROOT / "internal" / "connect" / "herdr_direct_reply_guard_test.go"
HUB_CLIENT_TASKS_GO = REPO_ROOT / "internal" / "hub" / "client_tasks.go"
TOKEN = "test-herdr-no-false-timeout-token"

# Mirrors herdrOperationalStatusShapeRe in internal/connect/herdr.go: the
# bridge's own bracketed status lines never count as a direct agent reply.
_STATUS_SHAPE_RE = re.compile(r"^(?:⏳|⚠️|⚠|🚫|✅|📨)\s*\[[^\]\n]+\]")

NO_RESPONSE_WARNING = "터미널({terminal})에서 새 응답을 감지하지 못했습니다."


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _is_operational_status_text(text: str) -> bool:
    """Python mirror of Go ``isHerdrOperationalStatusText``."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return True
    non_empty = 0
    for paragraph in normalized.split("\n\n"):
        para = paragraph.strip()
        if not para:
            continue
        non_empty += 1
        if _STATUS_SHAPE_RE.match(para) or para.startswith("⏳ 접수했습니다"):
            continue
        return False
    return non_empty > 0


def _message_after_incoming(msg: dict, incoming_id: int, incoming_sent_at: str) -> bool:
    """Python mirror of Go ``herdrMessageAfterIncoming``."""
    if incoming_id > 0:
        return int(msg.get("id") or 0) > incoming_id
    sent_at = (msg.get("sent_at") or "").strip()
    if sent_at and incoming_sent_at:
        return sent_at >= incoming_sent_at
    return False


def _direct_reply_already_sent(
    room_messages: list[dict],
    *,
    peer_id: str,
    alias: str,
    incoming_id: int,
    incoming_sent_at: str,
) -> tuple[bool, dict | None]:
    """Python mirror of Go ``HerdrAgent.directReplyAlreadySent`` + ``isOwnDirectReply``.

    Returns ``(suppressed, matching_message)``.
    """
    for msg in room_messages:
        if not _message_after_incoming(msg, incoming_id, incoming_sent_at):
            continue
        if str(msg.get("from_kind") or "").strip().lower() == "system":
            continue
        text = str(msg.get("text") or "").strip()
        if not text:
            continue
        from_id = str(msg.get("from_id") or "").strip()
        from_alias = str(msg.get("from_alias") or "").strip()
        own = from_id == peer_id or (
            alias and (from_id == alias or from_alias.lower() == alias.lower())
        )
        if not own:
            continue
        if _is_operational_status_text(text):
            continue
        return True, msg
    return False, None


class HerdrBridgeNoFalseTimeoutTests(unittest.TestCase):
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
                "PEERS_UNANSWERED_THRESHOLD_MS": "0",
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
                        break
            except Exception:
                time.sleep(0.1)
        else:
            self.tearDown()
            raise RuntimeError("Broker failed to start in time")

        self.human_id = self._create_human("Operator")
        self.herdr_id = self._register_bot("HerdrBridge", pid=4201)
        self.other_id = self._register_bot("OtherBot", pid=4202)

    def tearDown(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.tmp.cleanup()

    # -- broker helpers ---------------------------------------------------

    def _req(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        token: str | None = TOKEN,
    ) -> tuple[int, dict]:
        headers: dict[str, str] = {}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        data: bytes | None = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = {"raw": raw}
            return err.code, parsed

    def _create_human(self, alias: str) -> str:
        status, human = self._req(
            "POST",
            "/api/peers",
            {"alias": alias, "role": "human", "summary": "Human Operator"},
        )
        self.assertEqual(status, 201, human)
        return str(human["id"])

    def _register_bot(self, name: str, pid: int) -> str:
        status, reg = self._req(
            "POST",
            "/register",
            {
                "pid": pid,
                "cwd": "/tmp",
                "git_root": None,
                "tty": None,
                "summary": name,
                "logical_name": name,
            },
        )
        self.assertEqual(status, 200, reg)
        return str(reg["id"])

    def _post_message(
        self,
        from_id: str,
        to_id: str,
        text: str,
        *,
        room_id: str | None = None,
        auto_task: bool | None = None,
    ) -> dict:
        body: dict = {"from_id": from_id, "to_id": to_id, "text": text}
        if room_id is not None:
            body["room_id"] = room_id
        if auto_task is not None:
            body["auto_task"] = auto_task
        status, data = self._req("POST", "/api/messages", body)
        self.assertEqual(status, 201, data)
        return data

    def _room_messages(self, room_id: str, limit: int = 10) -> list[dict]:
        encoded = urllib.parse.quote(room_id, safe="")
        status, data = self._req("GET", f"/api/rooms/{encoded}/messages?limit={limit}")
        self.assertEqual(status, 200, data)
        messages = list(data["messages"])
        self.assertLessEqual(len(messages), limit)
        return messages

    def _suppress_check(self, room_id: str, incoming: dict) -> tuple[bool, dict | None]:
        messages = self._room_messages(room_id, limit=10)
        return _direct_reply_already_sent(
            messages,
            peer_id=self.herdr_id,
            alias="HerdrBridge",
            incoming_id=int(incoming["id"]),
            incoming_sent_at=str(incoming.get("sent_at") or ""),
        )

    # -- spec 1: direct reply already sent -> warning suppressed ----------

    def test_direct_reply_after_incoming_suppresses_no_response_warning(self) -> None:
        room = "room-herdr-no-false-timeout"
        incoming = self._post_message(
            self.human_id, self.herdr_id, "보고서 정리해줘", room_id=room, auto_task=False
        )
        # The agent inside the terminal replies directly via peers send /
        # POST /api/messages while the connector is still watching the terminal.
        direct_reply = self._post_message(
            self.herdr_id, self.human_id, "보고서 정리 완료했습니다. 결과 링크도 만들어뒀어요.", room_id=room
        )
        self.assertGreater(int(direct_reply["id"]), int(incoming["id"]))

        suppressed, match = self._suppress_check(room, incoming)
        self.assertTrue(suppressed, "guard must detect the peer's own direct reply after the incoming id")
        self.assertIsNotNone(match)
        self.assertEqual(int(match["id"]), int(direct_reply["id"]))

        # The room page is newest-first, so the direct reply is already the
        # freshest message the CEO sees; any bridge warning posted now would be
        # duplicate noise arriving AFTER the real answer.
        messages = self._room_messages(room, limit=10)
        self.assertEqual(int(messages[0]["id"]), int(direct_reply["id"]))

    def test_direct_reply_in_dm_thread_suppresses_no_response_warning(self) -> None:
        room = f"direct:{self.herdr_id}"
        incoming = self._post_message(
            self.human_id, self.herdr_id, "질문 있습니다", room_id=room, auto_task=False
        )
        direct_reply = self._post_message(self.herdr_id, self.human_id, "DM으로 바로 답변드립니다", room_id=room)
        self.assertGreater(int(direct_reply["id"]), int(incoming["id"]))
        suppressed, _ = self._suppress_check(room, incoming)
        self.assertTrue(suppressed, "guard must cover direct:/peer: conversation threads too")

    # -- spec 2: no direct reply -> warning still posted -------------------

    def test_no_direct_reply_after_incoming_keeps_warning(self) -> None:
        room = "room-herdr-no-false-timeout"
        incoming = self._post_message(
            self.human_id, self.herdr_id, "보고서 정리해줘", room_id=room, auto_task=False
        )
        suppressed, match = self._suppress_check(room, incoming)
        self.assertFalse(suppressed, "no peer reply exists after the incoming message")
        self.assertIsNone(match)

        # Legacy behavior: the connector still posts the warning (simulated
        # here with the exact message shape the Go connector emits).
        alias = "HerdrBridge"
        terminal = "t4kw"
        warning = f"⚠️ [{alias}] {NO_RESPONSE_WARNING.format(terminal=terminal)}"
        posted = self._post_message(self.herdr_id, self.human_id, warning, room_id=room)
        messages = self._room_messages(room, limit=10)
        warnings = [m for m in messages if m["text"] == warning]
        self.assertEqual(len(warnings), 1)
        self.assertEqual(int(warnings[0]["id"]), int(posted["id"]))

    # -- spec 3: other peers / earlier messages -> warning still posted ----

    def test_other_peer_or_earlier_messages_keep_warning(self) -> None:
        room = "room-herdr-no-false-timeout"
        # Own reply from a PREVIOUS turn (posted before the incoming message).
        self._post_message(self.herdr_id, self.human_id, "이전 턴에 보낸 답변입니다", room_id=room)
        incoming = self._post_message(
            self.human_id, self.herdr_id, "보고서 정리해줘", room_id=room, auto_task=False
        )
        # Another bot answers after the incoming message — not our peer.
        self._post_message(self.other_id, self.human_id, "다른 봇의 답변입니다", room_id=room)

        suppressed, match = self._suppress_check(room, incoming)
        self.assertFalse(suppressed, "other peers' replies and own earlier messages must not suppress")
        self.assertIsNone(match)

    def test_own_status_lines_do_not_count_as_direct_reply(self) -> None:
        room = "room-herdr-no-false-timeout"
        incoming = self._post_message(
            self.human_id, self.herdr_id, "보고서 정리해줘", room_id=room, auto_task=False
        )
        # Async dispatcher ack and prior operational statuses posted by the
        # bridge itself are bookkeeping, never a direct agent reply.
        self._post_message(
            self.herdr_id,
            self.human_id,
            "⏳ 접수했습니다 — 백그라운드에서 진행 중입니다. 완료되는 대로 바로 보고드리겠습니다.",
            room_id=room,
        )
        self._post_message(
            self.herdr_id,
            self.human_id,
            "⚠️ [HerdrBridge] 터미널(t4kw)에서 새 응답을 감지하지 못했습니다.",
            room_id=room,
        )

        suppressed, match = self._suppress_check(room, incoming)
        self.assertFalse(suppressed, "operational status lines must not suppress the warning")
        self.assertIsNone(match)

    # -- connector contract: the Go guard must stay implemented -----------

    def test_go_connector_implements_direct_reply_guard(self) -> None:
        herdr = HERDR_GO.read_text(encoding="utf-8")
        self.assertIn("func (a *HerdrAgent) directReplyAlreadySent(", herdr)
        self.assertIn("suppressed no-response warning: direct reply already sent", herdr)
        self.assertIn("herdrDirectReplyCheckLimit = 10", herdr)
        self.assertIn("herdrDirectReplyCheckTimeout = 200 * time.Millisecond", herdr)
        # Wired into both the live empty-response fallback and the closed-agy
        # auto-resume empty fallback.
        self.assertIn("a.directReplyAlreadySent(ctx, senderMsg)", herdr)
        self.assertIn("a.directReplyAlreadySent(ctx, m)", herdr)
        # Fail-safe: transient room-API errors keep the legacy warning.
        self.assertIn("direct-reply check failed; keeping no-response warning", herdr)

        client_tasks = HUB_CLIENT_TASKS_GO.read_text(encoding="utf-8")
        self.assertIn("func (c *Client) RecentRoomMessages(", client_tasks)
        self.assertIn("/api/rooms/%s/messages?limit=%d", client_tasks)

        guard_tests = HERDR_GUARD_GO_TEST.read_text(encoding="utf-8")
        for required in (
            "TestHerdrDirectReplyGuardSuppressesFalseNoResponseWarning",
            "TestHerdrDirectReplyGuardKeepsWarningWithoutDirectReply",
            "TestHerdrDirectReplyGuardIgnoresOtherPeersAndEarlierMessages",
        ):
            self.assertIn(required, guard_tests)


if __name__ == "__main__":
    unittest.main()
