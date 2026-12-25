"""Bots that never send `/activity` still show as working while they are."""

from __future__ import annotations

import time
import unittest
import urllib.parse
from typing import Any

from tests.test_hubbot_ops import HubBotOpsTestCase, _wait_for


class InferredActivityTests(HubBotOpsTestCase):
    env_overrides = {"HUBBOT_RUST_URL": "http://127.0.0.1:9", "PEERS_INFERRED_ACTIVITY_TTL_MS": "1500"}

    def setUp(self) -> None:
        super().setUp()
        self.human = self.create_peer("대표", role="human")
        self.bot = self.create_peer("조용한봇")

    def peer(self) -> dict[str, Any]:
        return next(row for row in self.snapshot()["peers"] if row["id"] == self.bot)

    def send(self, sender: str, to: str, text: str) -> None:
        status, payload = self.request(
            "POST", "/api/messages", {"from_id": sender, "to_id": to, "room_id": f"direct:{self.bot}", "text": text}
        )
        self.assertEqual(status, 201, payload)

    def pick_up(self) -> None:
        status, payload = self.request("POST", "/poll-messages", {"id": self.bot})
        self.assertEqual(status, 200, payload)
        self.assertEqual(len(payload["messages"]), 1)

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> None:
        status, payload = self.request(
            "POST",
            f"/mcp?peer={urllib.parse.quote(self.bot)}",
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments or {}}},
        )
        self.assertEqual(status, 200, payload)

    def test_on_from_pickup_to_answer(self) -> None:
        self.send(self.human, self.bot, "이거 봐 줘")
        self.assertEqual(self.peer()["activity"], "idle", "nobody has read it yet")
        self.pick_up()
        row = self.peer()
        self.assertEqual((row["activity"], row["activity_detail"]), ("working", "메시지를 확인하고 있어요"))
        self.assertTrue(row["activity_updated_at"])
        self.send(self.bot, self.human, "봤어요")
        self.assertEqual(self.peer()["activity"], "idle")

    def test_tool_calls_keep_it_on_and_silence_ends_it(self) -> None:
        self.send(self.human, self.bot, "이거 봐 줘")
        self.pick_up()
        since = self.peer()["activity_updated_at"]
        note = {"topic": "글감", "summary": "모으는 중"}
        time.sleep(1)
        self.call_tool("record_shared_state", note)
        time.sleep(1)
        self.assertEqual(self.peer()["activity"], "working")
        self.assertEqual(self.peer()["activity_updated_at"], since, "one stretch of work, one start")
        self.call_tool("check_inbox")
        self.call_tool("list_tasks")
        _wait_for(lambda: self.peer()["activity"] == "idle", timeout=1.5, description="silence ends it")
        self.call_tool("record_shared_state", note)
        self.assertEqual(self.peer()["activity"], "idle", "a tool call alone is no answer in the making")

    def test_only_the_bots_own_fetch_counts(self) -> None:
        self.send(self.human, self.bot, "이거 봐 줘")
        message = next(row for row in self.snapshot()["recent_messages"] if row["text"] == "이거 봐 줘")
        status, payload = self.request("POST", "/api/messages/read", {"ids": [message["id"]]})
        self.assertEqual((status, payload["marked"]), (200, 1))
        self.assertEqual(self.peer()["activity"], "idle", "a person read it, the bot did not")

    def test_a_message_to_another_bot_is_not_the_answer(self) -> None:
        other = self.create_peer("다른봇")
        self.send(self.human, self.bot, "이거 봐 줘")
        self.pick_up()
        self.send(self.bot, other, "이 부분 맡아 줘")
        self.assertEqual(self.peer()["activity"], "working")
        self.request("POST", f"/api/peers/{self.bot}/interrupt", {})
        self.assertEqual(self.peer()["activity"], "idle", "stopped by the person")

    def test_a_bot_that_reports_itself_is_taken_at_its_word(self) -> None:
        status, _ = self.request("POST", "/activity", {"id": self.bot, "activity": "idle"})
        self.assertEqual(status, 200)
        self.send(self.human, self.bot, "이거 봐 줘")
        self.pick_up()
        self.assertEqual(self.peer()["activity"], "idle")


if __name__ == "__main__":
    unittest.main()
