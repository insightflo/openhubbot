"""HubBot stays visibly working while a job runs after its turn.

A real broker talks to a mock engine whose answers the test edits.
"""

from __future__ import annotations

import json
import threading
import time
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from tests.test_hubbot_ops import HubBotOpsTestCase, _wait_for


class EngineMock:
    def __init__(self) -> None:
        self.active: list[dict[str, Any]] = []
        self.down = False
        self.looks = 0
        self.cancelled: list[str] = []
        self.cancel_status = 200
        self.on_turn: Any = lambda _body: {"ok": True, "text": "네."}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                return

            def reply(self, status: int, payload: dict[str, Any]) -> None:
                raw = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                if self.path.startswith("/internal/jobs"):
                    outer.looks += 1
                if outer.down:
                    self.reply(500, {"ok": False})
                else:
                    self.reply(200, {"ok": True, "cards": [], "pending": 0, "active": outer.active})

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if self.path.endswith("/cancel"):
                    outer.cancelled.append(self.path)
                    outer.active = []
                    self.reply(outer.cancel_status, {"ok": outer.cancel_status == 200})
                    return
                self.reply(200, outer.on_turn(body) if self.path == "/internal/turn" else {"ok": True})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base_url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def job(room_id: str = "direct:hubbot") -> dict[str, Any]:
    return {
        "id": 7,
        "room_id": room_id,
        "title": "느려진 원인 찾기",
        "started_at": datetime.now(timezone.utc).isoformat(),
    }


class HubBotBackgroundPresenceTests(HubBotOpsTestCase):
    def setUp(self) -> None:
        self.engine = EngineMock()
        self.addCleanup(self.engine.close)
        self.env_overrides = {
            "HUBBOT_RUST_URL": self.engine.base_url,
            "HUBBOT_JOB_WATCH_INTERVAL_MS": "200",
        }
        super().setUp()
        self.human = self.create_peer("대표", role="human")

    def hubbot(self) -> dict[str, Any]:
        status, payload = self.request("GET", "/api/snapshot")
        self.assertEqual(status, 200)
        return payload["hubbot"]

    def ask(self, text: str = "느려진 원인 찾아줘") -> None:
        self.send_to_hubbot(self.human, text)

    def start_job(self) -> None:
        def turn(_body: dict[str, Any]) -> dict[str, Any]:
            self.engine.active = [job()]
            return {"ok": True, "text": "찾아보고 알려 드릴게요.", "detached": True, "job_id": 7}

        self.engine.on_turn = turn
        self.ask()
        _wait_for(lambda: "느려진 원인 찾기 · 작업 중…" == self.hubbot()["activity_detail"], description="the job shows")

    def test_a_job_keeps_the_sign_on_until_it_ends(self) -> None:
        idle = self.hubbot()
        self.assertEqual(idle["activity"], "idle")
        self.assertNotIn("working_rooms", idle)
        self.start_job()
        seen = [self.hubbot() for _ in range(10) if time.sleep(0.1) is None]
        self.assertEqual({row["activity"] for row in seen}, {"working"})
        self.assertEqual(seen[-1]["working_rooms"], ["direct:hubbot"])

        self.engine.active = []
        _wait_for(lambda: self.hubbot()["activity"] == "idle", description="the sign goes off")
        self.assertNotIn("working_rooms", self.hubbot())
        time.sleep(0.5)
        looks = self.engine.looks
        time.sleep(1)
        self.assertEqual(self.engine.looks, looks, "nothing to watch, so nobody asks")

    def test_an_engine_that_stops_answering_turns_the_sign_off(self) -> None:
        self.start_job()
        self.engine.down = True
        _wait_for(lambda: self.hubbot()["activity"] == "idle", description="the sign goes off without answers")

    def test_stop_ends_the_job_of_that_room(self) -> None:
        self.start_job()
        status, _ = self.request("POST", "/api/peers/hubbot/interrupt", {"room_id": "grp:other"})
        self.assertEqual(status, 200)
        self.assertEqual(self.engine.cancelled, [])
        status, payload = self.request("POST", "/api/peers/hubbot/interrupt", {"room_id": "direct:hubbot"})
        self.assertEqual((status, payload["stopped_jobs"]), (200, [7]))
        self.assertEqual(self.engine.cancelled, ["/internal/jobs/7/cancel"])
        self.assertEqual(self.hubbot()["activity"], "idle")

    def test_a_job_that_is_already_over_counts_as_stopped(self) -> None:
        self.start_job()
        self.engine.cancel_status = 409
        status, payload = self.request("POST", "/api/peers/hub_bot/interrupt", {"room_id": "direct:hubbot"})
        self.assertEqual((status, payload["stopped_jobs"]), (200, [7]))

    def test_a_bot_token_cannot_stop_hubbot(self) -> None:
        self.start_job()
        bot = self.create_peer("일꾼")
        status, issued = self.request("POST", f"/api/peers/{bot}/tokens", {"label": "test"})
        self.assertEqual(status, 201, issued)
        status, payload = self.request(
            "POST",
            "/api/peers/hubbot/interrupt",
            {"room_id": "direct:hubbot"},
            token=issued["token"],
        )
        self.assertEqual((status, payload.get("error")), (403, "peer_token_forbidden"))
        self.assertEqual(self.engine.cancelled, [])

    def test_one_missed_answer_does_not_flicker(self) -> None:
        self.start_job()
        self.engine.down = True
        time.sleep(0.25)
        self.engine.down = False
        self.assertEqual(self.hubbot()["activity"], "working")
        time.sleep(1)
        self.assertEqual(self.hubbot()["activity"], "working")

    def test_a_quick_answer_leaves_no_sign(self) -> None:
        self.ask("안녕")
        _wait_for(lambda: self.engine.looks >= 2, description="the look after the turn")
        _wait_for(lambda: self.hubbot()["activity"] == "idle", description="idle again")


if __name__ == "__main__":
    unittest.main()
