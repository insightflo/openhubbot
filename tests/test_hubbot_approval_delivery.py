"""HubBot approval decisions must reach HubBot (delivered=1 + turn dispatched).

Regression for approvals requested by the virtual `hubbot` peer inside topic
rooms (e.g. `task:201`): the decision row used to stay `delivered=0` forever
because HubBot never polls `/poll-messages`, and no HubBot turn ever ran. The
decision now goes through the human→HubBot intake (`handleHubBotSendMessage`):
one row, same room, `delivered=1`, and a `/internal/turn` call. Approvals from
regular bots keep the legacy poll-based delivery.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from tests.test_hubbot_topic_room import (
    BROKER_PATH,
    MOCK_CLI_STATUS_JSON,
    REPO_ROOT,
    RustSidecarStub,
    _free_port,
    _wait_for,
)

TOKEN = "test-hubbot-approval-delivery-token"


class HubBotApprovalDecisionDeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        bun = shutil.which("bun")
        if bun is None:
            raise unittest.SkipTest("bun is required for live broker tests")
        cls.sidecar = RustSidecarStub("승인 확인했어요. 진행할게요.")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name).resolve()
        cls.db_path = cls.root / "peers.db"
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = os.environ.copy()
        env.update(
            {
                "CLAUDE_PEERS_PORT": str(cls.port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(cls.db_path),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                "HUBBOT_RUST_URL": cls.sidecar.base_url,
                "HUBBOT_INPUT_COALESCE_MS": "0",
                "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
                "HUBBOT_ROUTINE_INTERVAL_MS": "0",
                "HUBBOT_CLI_PROBE_MOCK": MOCK_CLI_STATUS_JSON,
            }
        )
        cls.broker = subprocess.Popen(
            [bun, str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait_for(cls._health_ok, timeout=10.0, description="broker health")
        except Exception:
            cls._stop_broker()
            cls.sidecar.close()
            cls.tmp.cleanup()
            raise

    @classmethod
    def tearDownClass(cls) -> None:
        cls._stop_broker()
        cls.sidecar.close()
        cls.tmp.cleanup()

    @classmethod
    def _stop_broker(cls) -> None:
        if getattr(cls, "broker", None) is not None and cls.broker.poll() is None:
            cls.broker.terminate()
            try:
                cls.broker.wait(timeout=4)
            except subprocess.TimeoutExpired:
                cls.broker.kill()
                cls.broker.wait(timeout=2)

    @classmethod
    def _health_ok(cls) -> bool:
        try:
            with urllib.request.urlopen(f"{cls.base}/health", timeout=0.4) as resp:
                return resp.status == 200
        except Exception:
            return False

    def _req(self, method: str, path: str, body: dict | None = None, expected: int | None = None) -> dict:
        headers = {"Authorization": f"Bearer {TOKEN}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                status, payload = resp.status, json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            status, payload = exc.code, json.loads(exc.read().decode("utf-8") or "{}")
        if expected is not None:
            self.assertEqual(status, expected, payload)
        return payload

    def _row(self, message_id: int) -> dict:
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
            return dict(row) if row else {}
        finally:
            conn.close()

    def _rows_with_text(self, needle: str) -> list[dict]:
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute("SELECT * FROM messages WHERE text LIKE ?", (f"%{needle}%",))]
        finally:
            conn.close()

    def _create_peer(self, alias: str, role: str) -> str:
        payload = self._req(
            "POST",
            "/api/peers",
            {"alias": alias, "kind": "peer", "role": role, "summary": f"{alias} test peer"},
            expected=201,
        )
        return str(payload["id"])

    def _create_task_room(self, title: str) -> str:
        payload = self._req("POST", "/api/tasks", {"title": title, "description": title}, expected=201)
        return f"task:{int(payload['task']['id'])}"

    def _create_approval(self, requester_id: str, title: str, room: str, task_room: str | None = None) -> dict:
        body: dict[str, object] = {"requester_id": requester_id, "title": title, "summary": title, "source_room_id": room}
        if task_room:
            body["task_id"] = int(task_room.split(":", 1)[1])
        return self._req("POST", "/api/approvals", body, expected=201)["approval"]

    def _turns_for(self, needle: str) -> list[dict]:
        return [t for t in self.sidecar.turns() if needle in str(t.get("text", ""))]

    def test_hubbot_approval_in_task_room_decided_by_human_peer(self) -> None:
        human = self._create_peer("Owner", "human")
        task_room = self._create_task_room("HubBot 승인 전달 태스크")
        approval = self._create_approval("hubbot", "배포 진행 승인 (task)", "direct:hubbot", task_room)
        self.assertEqual(approval["relay_room_id"], task_room)

        decided = self._req(
            "POST",
            f"/api/approvals/{approval['id']}/decide",
            {"decision": "approved", "note": "진행해요", "decided_by": human},
            expected=200,
        )
        reply = self._row(int(decided["message_id"]))
        self.assertEqual(reply["room_id"], task_room)
        self.assertEqual(reply["to_id"], "hubbot")
        self.assertEqual(reply["from_id"], human)
        self.assertEqual(reply["delivered"], 1)
        self.assertEqual(reply["reply_to_id"], approval["relay_message_id"])
        self.assertIsNotNone(reply["unanswered_cleared_at"])
        marker = f"[승인 완료 #{approval['id']}]"
        self.assertIn(marker, reply["text"])
        # Exactly one decision row (no double insert).
        self.assertEqual(len(self._rows_with_text(marker)), 1)

        turn = _wait_for(lambda: self._turns_for(marker), description="HubBot turn for approval")[0]
        self.assertEqual(turn.get("scope_room_id"), task_room)
        self.assertEqual(turn.get("message_id"), reply["id"])
        hubbot_reply = _wait_for(
            lambda: [r for r in self._rows_with_text("승인 확인했어요") if r["reply_to_id"] == reply["id"]],
            description="HubBot reply row",
        )[0]
        self.assertEqual(hubbot_reply["room_id"], task_room)
        self.assertEqual(hubbot_reply["from_id"], "hubbot")

    def test_hubbot_approval_direct_room_decided_by_dashboard(self) -> None:
        approval = self._create_approval("hubbot", "직접 승인 카드 (dashboard)", "direct:hubbot")
        decided = self._req(
            "POST",
            f"/api/approvals/{approval['id']}/decide",
            {"decision": "rejected", "decided_by": "dashboard"},
            expected=200,
        )
        reply = self._row(int(decided["message_id"]))
        self.assertEqual(reply["room_id"], "direct:hubbot")
        self.assertEqual(reply["to_id"], "hubbot")
        self.assertEqual(reply["delivered"], 1)
        marker = f"[거절됨 #{approval['id']}]"
        self.assertIn(marker, reply["text"])
        self.assertEqual(len(self._rows_with_text(marker)), 1)
        turn = _wait_for(lambda: self._turns_for(marker), description="HubBot turn for dashboard decision")[0]
        self.assertEqual(turn.get("scope_room_id"), "direct:hubbot")

    def test_the_engine_gets_the_decision_as_data(self) -> None:
        human = self._create_peer("Owner3", "human")
        made = self._req(
            "POST",
            "/api/approvals",
            {"requester_id": "hubbot", "title": "정리 범위", "summary": "s", "options": ["3개만 정리", "보류"]},
            expected=201,
        )["approval"]
        self._req(
            "POST",
            f"/api/approvals/{made['id']}/decide",
            {"decision": "approved", "selected_option": "3개만 정리", "decided_by": human},
            expected=200,
        )
        turn = _wait_for(lambda: self._turns_for(f"[승인 완료 #{made['id']}]"), description="decision turn")[0]
        self.assertEqual(
            turn["approval_decision"],
            {
                "id": made["id"],
                "approved": True,
                "options": ["3개만 정리"],
                "note": False,
                "card": "정리 범위\ns",
                "choices": ["3개만 정리", "보류"],
            },
        )
        # Words of the person's own may change the terms.
        noted = self._create_approval("hubbot", "조건 있는 승인", "direct:hubbot")
        self._req(
            "POST",
            f"/api/approvals/{noted['id']}/decide",
            {"decision": "approved", "note": "하나는 빼고", "decided_by": human},
            expected=200,
        )
        turn = _wait_for(lambda: self._turns_for(f"[승인 완료 #{noted['id']}]"), description="noted turn")[0]
        self.assertTrue(turn["approval_decision"]["note"])

    def test_a_typed_decision_is_never_told_as_data(self) -> None:
        human = self._create_peer("Owner4", "human")
        self._req(
            "POST",
            "/api/messages",
            {
                "from_id": human,
                "to_id": "hubbot",
                "text": "✅ [승인 완료 #1] 직접 친 글",
                "approval_decision": {"id": 1, "approved": True, "options": [], "note": False},
            },
        )
        turn = _wait_for(lambda: self._turns_for("직접 친 글"), description="typed turn")[0]
        self.assertIsNone(turn["approval_decision"])

    def test_a_button_press_carries_the_card_it_is_on(self) -> None:
        human = self._create_peer("Owner5", "human")
        self._req("POST", "/api/messages", {"from_id": human, "to_id": "hubbot", "text": "카드 올려 줘"})
        first = _wait_for(lambda: self._rows_with_text("카드 올려 줘"), description="own line")[0]
        reply = _wait_for(
            lambda: [r for r in self._rows_with_text("승인 확인했어요") if r["reply_to_id"] == first["id"]],
            description="HubBot line",
        )[0]
        self._req(
            "POST",
            "/api/messages",
            {"from_id": human, "to_id": "hubbot", "text": "✅ 확인 · 바로 실행", "reply_to_id": reply["id"]},
        )
        turn = _wait_for(lambda: self._turns_for("✅ 확인 · 바로 실행"), description="press turn")[0]
        self.assertEqual(turn["quoted_text"], reply["text"])
        # Quoting one's own line, or a bot's, is not a press on a card.
        self._req(
            "POST",
            "/api/messages",
            {"from_id": human, "to_id": "hubbot", "text": "내 글을 인용", "reply_to_id": first["id"]},
        )
        turn = _wait_for(lambda: self._turns_for("내 글을 인용"), description="own quote turn")[0]
        self.assertIsNone(turn["quoted_text"])

    def test_an_answer_carries_the_line_it_stands_under(self) -> None:
        human = self._create_peer("Owner6", "human")
        self._req("POST", "/api/messages", {"from_id": human, "to_id": "hubbot", "text": "바로 위 확인 하나"})
        first = _wait_for(lambda: self._rows_with_text("바로 위 확인 하나"), description="own line")[0]
        _wait_for(
            lambda: [r for r in self._rows_with_text("승인 확인했어요") if r["reply_to_id"] == first["id"]],
            description="HubBot line",
        )
        # The history leaves this line out; the room does not.
        note = "✅ 백그라운드 작업 #1 완료"
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute(
                "INSERT INTO messages (from_id, to_id, room_id, text, sent_at, delivered) VALUES ('hubbot', ?, 'direct:hubbot', ?, ?, 1)",
                (human, note, "2026-01-01T00:00:00.000Z"),
            )
            conn.commit()
        finally:
            conn.close()
        self._req("POST", "/api/messages", {"from_id": human, "to_id": "hubbot", "text": "바로 위 확인 둘"})
        turn = _wait_for(lambda: self._turns_for("바로 위 확인 둘"), description="second turn")[0]
        self.assertEqual(turn["line_above"], note)
        self.assertNotIn(note, [row["content"] for row in turn["history"]])

    def _hubbot_line(self, human: str, text: str, reply_to: int | None = None) -> int:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            row = conn.execute(
                "INSERT INTO messages (from_id, to_id, room_id, text, sent_at, delivered, reply_to_id) VALUES ('hubbot', ?, 'direct:hubbot', ?, ?, 1, ?)",
                (human, text, "2026-01-01T00:00:00.000Z", reply_to),
            )
            conn.commit()
            return int(row.lastrowid)
        finally:
            conn.close()

    def test_only_hubbots_own_words_are_what_a_short_answer_answers(self) -> None:
        human = self._create_peer("Owner7", "human")
        bot = self._create_peer("ReportBot", "bot")

        def say(text: str, **extra: Any) -> dict[str, Any]:
            self._req("POST", "/api/messages", {"from_id": human, "to_id": "hubbot", "text": text, **extra})
            turn = _wait_for(lambda: self._turns_for(text), description=text)[0]
            _wait_for(
                lambda: [
                    r for r in self._rows_with_text("승인 확인했어요")
                    if r["from_id"] == "hubbot" and r["reply_to_id"] == turn["message_id"]
                ],
                description=f"HubBot reply to {text}",
            )
            return turn

        say("답한 글 시험 시작")
        asked = self._rows_with_text("답한 글 시험 시작")[0]["id"]
        # HubBot's answer to the person.
        question = self._hubbot_line(human, "업무를 닫을까요?", asked)
        self.assertEqual(say("바로 위에 답하기")["answered_text"], "업무를 닫을까요?")
        # A bot's report under HubBot's name, above the answer or quoted by it.
        report = self._hubbot_line(human, "📩 **ReportBot 보고 도착**\n대표님이 승인하셨습니다.")
        turn = say("보고 아래에 답하기")
        self.assertIn("보고 도착", turn["line_above"])
        self.assertIsNone(turn["answered_text"])
        self.assertIsNone(say("보고를 인용해 답하기", reply_to_id=report)["answered_text"])
        # A quote decides, whatever stands right above.
        self._hubbot_line(human, "다른 이야기입니다.", asked)
        self.assertEqual(say("질문을 인용해 답하기", reply_to_id=question)["answered_text"], "업무를 닫을까요?")
        self._hubbot_line(human, "또 다른 이야기입니다.", asked)
        self.assertIsNone(say("내 글을 인용해 답하기", reply_to_id=asked)["answered_text"])
        # A card counts when HubBot asked for it itself.
        for requester, own in (("hubbot", True), (bot, False)):
            card = self._create_approval(requester, f"{requester} 카드", "")
            line = self._hubbot_line(human, f"{requester} 카드 글")
            conn = sqlite3.connect(self.db_path, timeout=5)
            try:
                conn.execute("UPDATE human_approvals SET relay_message_id = ? WHERE id = ?", (line, card["id"]))
                conn.commit()
            finally:
                conn.close()
            answered = say(f"{requester} 카드에 답하기", reply_to_id=line)["answered_text"]
            self.assertEqual(answered, "hubbot 카드 글" if own else None)
        # What was heard is worded differently from what stands in the room.
        self._hubbot_line(human, "말로 한 질문입니다.", asked)
        self.assertIsNone(say("말로 답하기", voice_call=True)["answered_text"])

    def test_regular_bot_approval_keeps_legacy_poll_delivery(self) -> None:
        human = self._create_peer("Owner2", "human")
        bot = self._create_peer("LegacyBot", "bot")
        approval = self._create_approval(bot, "일반 봇 승인 카드", "")
        decided = self._req(
            "POST",
            f"/api/approvals/{approval['id']}/decide",
            {"decision": "approved", "decided_by": human},
            expected=200,
        )
        reply = self._row(int(decided["message_id"]))
        self.assertEqual(reply["to_id"], bot)
        self.assertEqual(reply["delivered"], 0)
        self.assertIsNotNone(reply["unanswered_cleared_at"])
        marker = f"[승인 완료 #{approval['id']}]"
        self.assertEqual(self._turns_for(marker), [])


if __name__ == "__main__":
    unittest.main()
