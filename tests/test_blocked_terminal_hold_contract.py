"""Broker rules that let a bridge hold messages for a blocked terminal.

`peers connect --herdr` leaves a message in the hub inbox while the bot's
terminal shows a permission dialog (internal/connect/herdr_blocked.go). That
works only while these rules hold: a peek poll delivers nothing, an unquoted
notice keeps the held message in the inbox, and a quoted reply settles it.
"""
from __future__ import annotations

import subprocess
import unittest

from tests.test_broker_openbot_host import BrokerOpenBotHostTests as _Broker


class BlockedTerminalHoldContractTests(unittest.TestCase):
    setUp = _Broker.setUp
    tearDown = _Broker.tearDown
    _start_broker = _Broker._start_broker
    _stop_broker = _Broker._stop_broker
    request = _Broker.request
    post = _Broker.post

    def _peer(self, name: str) -> str:
        process = subprocess.Popen(["sleep", "60"])
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return self.post(
            "/register",
            {"pid": process.pid, "logical_name": name, "cwd": f"/{name}", "git_root": None, "tty": None, "summary": name},
        )["id"]

    def _inbox(self, peer_id: str) -> list[str]:
        polled = self.post("/poll-messages", {"id": peer_id, "mark_delivered": False, "bridge_mode": "cloud"})
        return [m["text"] for m in polled["messages"]]

    def _send(self, from_id: str, to_id: str, text: str, room: str, **extra) -> None:
        sent = self.post("/send-message", {"from_id": from_id, "to_id": to_id, "text": text, "room_id": room, **extra})
        self.assertTrue(sent["ok"], sent)

    def test_unquoted_notice_keeps_held_messages_and_quoted_reply_settles_one(self) -> None:
        bot, sender = self._peer("bot"), self._peer("sender")
        room = "peer:" + ":".join(sorted([bot, sender]))
        self._send(sender, bot, "first", room)
        self._send(sender, bot, "second", room)
        self.assertEqual(["first", "second"], self._inbox(bot))
        self.assertEqual(["first", "second"], self._inbox(bot), "a peek poll must not deliver")

        self._send(bot, sender, "held notice", room)
        self.assertEqual(["first", "second"], self._inbox(bot))

        polled = self.post("/poll-messages", {"id": bot, "mark_delivered": False, "bridge_mode": "cloud"})
        self._send(bot, sender, "answer", room, reply_to_id=polled["messages"][0]["id"])
        self.assertEqual(["second"], self._inbox(bot))


if __name__ == "__main__":
    unittest.main()
