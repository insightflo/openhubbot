"""Job cards in the web chat, checked in a real headless Chrome.

A real broker talks to a small mock of the Rust sidecar, so the page goes
through the same HTTP path as production. Screenshots land in SHOT_DIR and CI
keeps them as an artifact.
"""

from __future__ import annotations

import json
import os
import threading
import time
import unittest
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest import mock

from tests import test_board_topic_colors as live

SHOT_DIR = Path("/tmp/ui-shots/job-cards")
REQUEST = "1월 블로그 글감 10개 골라줘. 연말정산 위주로"
OFF_NOTE = "후보 14개 중 9개가 여행 글감이었어요."

# Contrast of an element's text against the nearest opaque background.
CONTRAST_JS = """(selector => {
 const parse = value => (value.match(/[\\d.]+/g) || []).map(Number);
 const lum = ([r, g, b]) => [r, g, b].map(v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }).reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
 return Object.fromEntries([...document.querySelectorAll(selector)].filter(node => node.offsetParent).map(node => {
  let holder = node, bg = parse(getComputedStyle(node).backgroundColor);
  while (holder && bg.length === 4 && bg[3] < 1) { holder = holder.parentElement; if (holder) bg = parse(getComputedStyle(holder).backgroundColor); }
  const a = lum(parse(getComputedStyle(node).color)), b = lum(bg);
  return [node.className || node.tagName, (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)];
 }));
})"""


class CardSidecar:
    """Sidecar mock whose card rows the test edits while the page polls."""

    def __init__(self) -> None:
        self.cards: list[dict[str, Any]] = []
        self.active: list[dict[str, Any]] = []
        self.posts: list[tuple[str, dict[str, Any]]] = []
        self.fail_with = 0
        self.old_hub = False
        self.asked = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                return

            def reply(self, status: int, payload: dict[str, Any]) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                url = urllib.parse.urlsplit(self.path)
                wants_cards = url.path == "/internal/jobs" and "view=card" in url.query
                outer.asked += wants_cards
                if outer.fail_with:
                    self.reply(outer.fail_with, {"ok": False})
                elif wants_cards and not outer.old_hub:
                    self.reply(200, {"ok": True, "cards": outer.cards, "active": outer.active, "pending": 0, "runtime": "rust-rig"})
                else:
                    self.reply(200, {"ok": True, "jobs": [], "runtime": "rust-rig"})

            def do_POST(self) -> None:
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                body = json.loads(raw or b"{}")
                if self.path == "/internal/turn":
                    # Accepted without text: the turn went on as a job.
                    self.reply(200, {"ok": True, "text": "", "detached": True, "job_id": 1})
                    return
                outer.posts.append((self.path, body))
                self.reply(200, {"ok": True, "job": {"id": 1}})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base_url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def card(message_id: int, **overrides: Any) -> dict[str, Any]:
    started = datetime.now(timezone.utc) - timedelta(minutes=4)
    row = {
        "id": 1,
        "kind": "background",
        "status": "running",
        "title": "1월 블로그 글감 10개 고르기",
        "request": REQUEST,
        "request_message_id": message_id,
        "room_id": "direct:hubbot",
        "created_at": started.isoformat(),
        "started_at": started.isoformat(),
        "finished_at": None,
        "steps": [
            {"title": "지난 1월 글 살펴보기", "status": "completed", "detail": "연말정산 글 3편이 가장 많이 읽혔어요."},
            {"title": "글감 후보 모으기", "status": "completed", "detail": "후보 14개를 모았어요."},
            {"title": "연말정산 후보 다시 모으기", "status": "in_progress", "detail": "6개 찾았고 4개 남았어요."},
            {"title": "10개로 추리고 이유 달기", "status": "pending", "detail": None},
            {"title": "결과 보여 드리기", "status": "pending", "detail": None},
        ],
        "blocked_reason": None,
        "progress_detail": None,
        "steering_notes": [],
        "direction": {"state": "off_request", "note": OFF_NOTE, "at": started.isoformat()},
        "live": {"activity": "web", "waiting_on": None},
        "reply_message_id": None,
        "result_summary": None,
        "error": None,
    }
    row.update(overrides)
    return row


class JobCardUiTests(live.BoardTopicColorLiveChromeTests):
    test_real_chrome_screenshots_board_list_schedule_and_popover = None  # inherited setup only

    @classmethod
    def setUpClass(cls) -> None:
        cls.sidecar = CardSidecar()
        cls.addClassCleanup(cls.sidecar.close)
        with mock.patch.dict(os.environ, {"HUBBOT_RUST_URL": cls.sidecar.base_url}):
            super().setUpClass()

    def js(self, expression: str) -> Any:
        return self.cdp.evaluate(self.session, expression)

    def shot(self, name: str) -> None:
        SHOT_DIR.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(live, "QA_DIR", SHOT_DIR):
            self.assertGreater(self._screenshot(name).stat().st_size, 5_000)

    def viewport(self, width: int, height: int) -> None:
        self.cdp.command(
            "Emulation.setDeviceMetricsOverride",
            {"width": width, "height": height, "deviceScaleFactor": 2, "mobile": False},
            session_id=self.session,
        )
        time.sleep(0.3)

    def assert_readable(self, selector: str) -> None:
        ratios = json.loads(self.js(f"JSON.stringify({CONTRAST_JS}({json.dumps(selector)}))"))
        self.assertTrue(ratios)
        self.assertEqual({name: round(ratio, 2) for name, ratio in ratios.items() if ratio < 4.5}, {})

    def say(self, text: str) -> int:
        status, payload = self._req(
            "POST",
            "/api/messages",
            {"from_id": self.human, "to_id": "hubbot", "room_id": "direct:hubbot", "text": text},
        )
        self.assertEqual(status, 201, payload)
        return int(payload["id"])

    def refresh(self) -> None:
        """What the page does when its browser tab comes back to the front."""
        self.js("void document.dispatchEvent(new Event('visibilitychange'))")

    def wait_until(self, check: Any, what: str, timeout: float = 12.0) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if check():
                return
            time.sleep(0.1)
        self.fail(f"timed out: {what}")

    def asks_within(self, seconds: float) -> int:
        before = self.sidecar.asked
        time.sleep(seconds)
        return self.sidecar.asked - before

    def open_hubbot_chat(self) -> None:
        """Load the page on HubBot's room, as its own link does."""
        self.cdp.command("Page.navigate", {"url": "about:blank"}, session_id=self.session)
        self._wait_js_cls("location.href === 'about:blank' && document.readyState === 'complete'")
        self.cdp.command("Page.navigate", {"url": self.base + "/dashboard#room=direct%3Ahubbot"}, session_id=self.session)
        self._wait_js_cls("!!document.getElementById('messengerDialog') && document.getElementById('messengerDialog').open")

    def setUp(self) -> None:
        self.sidecar.cards = []
        self.sidecar.active = []
        self.sidecar.fail_with = 0
        self.sidecar.old_hub = False
        if not getattr(type(self), "human", ""):
            status, payload = self._req("POST", "/api/peers", {"alias": "대표", "kind": "peer", "role": "human", "summary": "human"})
            self.assertEqual(status, 201, payload)
            type(self).human = str(payload["id"])

    def test_asks_only_while_it_helps(self) -> None:
        asked = self.say(REQUEST)
        self.sidecar.cards = [card(asked)]
        self.viewport(1360, 860)
        self.open_hubbot_chat()
        self._wait_js_cls("!!document.querySelector('.job-card')")
        self.assertGreaterEqual(self.asks_within(7), 1)

        # Failures space out: 5, then 10 seconds.
        self.sidecar.fail_with = 503
        before = self.sidecar.asked
        self.wait_until(lambda: self.sidecar.asked > before, "a poll during the outage")
        self.assertLessEqual(self.asks_within(12), 1)
        self.assertTrue(self.js("!!document.querySelector('.job-card')"))
        self.sidecar.fail_with = 0

        # Nobody can see a card while the chat is closed.
        self.js("document.getElementById('messengerDialog').close()")
        time.sleep(0.5)
        self.refresh()
        self.assertEqual(self.asks_within(7), 0)

        # An older engine is asked once and never again.
        self.sidecar.old_hub = True
        self.open_hubbot_chat()
        self.wait_until(lambda: self.sidecar.asked > before + 1, "the first question")
        time.sleep(1)
        self.assertEqual(self.asks_within(7), 0)
        self.assertFalse(self.js("!!document.querySelector('.job-card')"))

    def test_a_card_leaves_the_phone_layout_alone(self) -> None:
        measure = (
            "JSON.stringify(Object.fromEntries(['.ktm-sidebar', '.ktm-head', '.ktm-close-btn', '#ktmLog', '#ktmForm']"
            ".map(selector => [selector, document.querySelector('#messengerDialog ' + selector)?.getBoundingClientRect().toJSON()])))"
        )
        asked = self.say(REQUEST)
        self.viewport(390, 844)
        self.open_hubbot_chat()
        self._wait_js_cls("!!document.querySelector('#ktmLog [data-msg-id]')")
        time.sleep(1)
        self.shot("web-0-phone-without-card.png")
        without = json.loads(self.js(measure))
        self.assertEqual(len(without), 5, without)
        self.sidecar.cards = [card(asked)]
        self.open_hubbot_chat()
        self._wait_js_cls("!!document.querySelector('.job-card')")
        time.sleep(1)
        self.assertEqual(json.loads(self.js(measure)), without)
        self.assertTrue(self.js("(log => log.scrollWidth <= log.clientWidth)(document.getElementById('ktmLog'))"))

    def test_card_follows_a_job_from_drift_to_result(self) -> None:
        asked = self.say(REQUEST)
        later = self.say("내일 일정 알려줘")
        self.sidecar.cards = [card(asked)]
        self.viewport(1360, 860)
        self.open_hubbot_chat()

        # The card sits right under the message that asked, not at the end.
        self._wait_js_cls("!!document.querySelector('.job-card')")
        placed = json.loads(self.js(
            "JSON.stringify((row => ({before: row.previousElementSibling.querySelector('[data-msg-id]')?.dataset.msgId,"
            " after: row.nextElementSibling?.querySelector('[data-msg-id]')?.dataset.msgId, text: row.textContent,"
            " rail: row.querySelector('.job-rail').getAttribute('aria-label')}))(document.querySelector('.job-card-row')))"
        ))
        self.assertEqual((placed["before"], placed["after"]), (str(asked), str(later)))
        self.assertIn("5단계 중 3단계", placed["text"])
        self.assertIn(OFF_NOTE, placed["text"])
        self.assertIn("부탁에서 벗어난 것 같아요", placed["rail"])
        self.assert_readable(".job-card span")
        self.shot("web-1-card-dark.png")

        # The panel opens beside the chat and keeps typed text through a poll.
        self.js("document.querySelector('.job-card').click()")
        self._wait_js_cls("!document.getElementById('ktmJobPanel').hidden")
        self.js("(i => { i.focus(); i.value = '직장인이 볼 글로만 해줘'; })(document.getElementById('ktmJobInput'))")
        self.sidecar.cards[0]["steps"][2]["detail"] = "8개 찾았고 2개 남았어요."
        self.refresh()
        self._wait_js_cls("document.getElementById('ktmJobPanelBody').textContent.includes('8개 찾았고')")
        self.assertEqual(self.js("document.activeElement.id + '|' + document.activeElement.value"), "ktmJobInput|직장인이 볼 글로만 해줘")
        self.assert_readable(".job-panel h2,.job-panel h3,.job-panel p,.job-panel .job-step-copy span:not(.sr-only),.job-panel button")
        self.shot("web-2-panel-dark.png")

        self.js("document.getElementById('ktmJobForm').requestSubmit()")
        self._wait_js_cls("document.getElementById('ktmJobInput').value === ''")
        self.assertEqual(self.sidecar.posts[-1], ("/internal/jobs/1/message", {"message": "직장인이 볼 글로만 해줘"}))
        self.js("document.querySelector('[data-job-action=\"accept\"]').click()")
        self.wait_until(lambda: "accept_direction" in self.sidecar.posts[-1][1], "the acceptance")
        path, accepted = self.sidecar.posts[-1]
        self.assertEqual((path, accepted["accept_direction"]), ("/internal/jobs/1/message", True))
        self.assertIn(OFF_NOTE, accepted["message"])

        # An engine outage must not make a running job disappear.
        self.sidecar.fail_with = 500
        before = self.sidecar.asked
        self.refresh()
        self.wait_until(lambda: self.sidecar.asked > before, "a read during the outage")
        time.sleep(0.5)
        self.assertTrue(self.js("!!document.querySelector('.job-card')"))
        self.sidecar.fail_with = 0

        self.sidecar.cards = [card(
            asked,
            direction={"state": "back_on_track", "note": OFF_NOTE, "at": "2026-12-25T10:00:00Z"},
            steering_notes=["직장인이 볼 글로만 해줘"],
        )]
        self.js("document.documentElement.setAttribute('data-theme', 'light')")
        time.sleep(0.5)  # colors fade over to the other theme
        self.refresh()
        self._wait_js_cls("document.querySelector('.job-card').textContent.includes('되돌아왔어요')")
        self.assert_readable(".job-card span,.job-panel h2,.job-panel h3,.job-panel p,.job-panel .job-step-copy span:not(.sr-only),.job-panel button")
        self.shot("web-3-panel-light.png")

        # Phone width: the panel covers the chat and closes with Escape.
        self.viewport(390, 844)
        self.shot("web-4-phone-panel.png")
        self.js("document.getElementById('ktmJobPanel').dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))")
        self._wait_js_cls("document.getElementById('ktmJobPanel').hidden")
        self.assertTrue(self.js("document.activeElement.classList.contains('job-card')"))
        # A phone opens the page at this width; it is not a shrunk desktop window.
        self.js("localStorage.setItem('peers_bridge.theme', 'light')")
        self.open_hubbot_chat()
        self._wait_js_cls("!!document.querySelector('.job-card')")
        time.sleep(0.8)
        self.assertTrue(self.js("document.getElementById('ktmLog').scrollWidth <= document.getElementById('ktmLog').clientWidth"))
        self.shot("web-5-phone-card.png")

        # The dialog's own Escape closes an open panel before the chat.
        self.js("document.querySelector('.job-card').click()")
        self._wait_js_cls("!document.getElementById('ktmJobPanel').hidden")
        self.js("void document.getElementById('messengerDialog').dispatchEvent(new Event('cancel', {cancelable: true}))")
        self.assertTrue(self.js("document.getElementById('ktmJobPanel').hidden && document.getElementById('messengerDialog').open"))

        # A finished job folds to one line. The panel keeps the focus.
        self.js("document.querySelector('.job-card').click()")
        self._wait_js_cls("!document.getElementById('ktmJobPanel').hidden")
        self.js("document.getElementById('ktmJobInput').focus()")
        self.sidecar.cards = [card(
            asked,
            status="completed",
            finished_at=datetime.now(timezone.utc).isoformat(),
            direction={"state": "back_on_track", "note": OFF_NOTE, "at": "2026-12-25T10:00:00Z"},
            steps=[{"title": f"단계 {n}", "status": "completed", "detail": None} for n in range(5)],
            live=None,
            result_summary="연말정산 글감 10개를 골랐어요.",
        )]
        self.viewport(1360, 860)
        self.refresh()
        self._wait_js_cls("!!document.querySelector('.job-card.is-compact')")
        self.assertIn("끝났어요 · 5단계 · 4분 걸림", self.js("document.querySelector('.job-card').textContent"))
        self.assertLess(self.js("document.querySelector('.job-card').offsetHeight"), 48)
        self.assert_readable(".job-card span")
        self.assertEqual(self.js("document.activeElement.id"), "ktmJobPanelClose")
        self.shot("web-6-finished-light.png")

    def list_line(self, name: str) -> str:
        """What the chat list says under a room's name."""
        return str(self.js(
            f"([...document.querySelectorAll('#messengerDialog .ktm-room-item')].find(row => row.textContent.includes({json.dumps(name)}))"
            "?.querySelector('.ktm-room-prev.typing')?.textContent) || ''"
        ))

    def test_who_is_working_shows_in_the_chat_and_in_the_list(self) -> None:
        status, payload = self._req("POST", "/register", {
            "pid": os.getpid(), "parent_pid": 1, "logical_name": "리서치봇", "cwd": "/bots/research",
            "git_root": None, "tty": None, "summary": "조사", "kind": "peer",
        })
        self.assertEqual(status, 200, payload)
        bot = str(payload["id"])
        self.assertEqual(self._req("POST", "/activity", {"id": bot, "activity": "working", "activity_detail": "가격표를 읽고 있어요"})[1].get("ok"), True)
        started = datetime.now(timezone.utc) - timedelta(minutes=7)
        self.sidecar.active = [
            {"id": 1, "room_id": "direct:hubbot", "title": "1월 블로그 글감 고르기", "started_at": started.isoformat()}
        ]
        self.say(REQUEST)

        self.viewport(1360, 860)
        self.open_hubbot_chat()
        self._wait_js_cls("document.getElementById('ktmLog').parentElement.textContent.includes('1월 블로그 글감 고르기 · 작업 중…')")
        self.wait_until(lambda: "작업 중…" in self.list_line("허브봇"), "HubBot's line in the list")
        self.wait_until(lambda: "작업 중…" in self.list_line("리서치봇"), "the other bot's line in the list")
        self.js("document.documentElement.setAttribute('data-theme', 'dark')")
        time.sleep(0.5)
        self.assert_readable("#messengerDialog .ktm-room-prev.typing span:not(.kt-typing-dots)")
        self.shot("web-7-working-dark.png")
        self.js("document.documentElement.setAttribute('data-theme', 'light')")
        time.sleep(0.5)
        self.assert_readable("#messengerDialog .ktm-room-prev.typing span:not(.kt-typing-dots)")
        self.shot("web-8-working-light.png")

        # The engine says the job ended; the sign goes with it.
        self.sidecar.active = []
        self._req("POST", "/activity", {"id": bot, "activity": "idle"})
        self.wait_until(lambda: not self.list_line("허브봇") and not self.list_line("리서치봇"), "both signs to go off")


if __name__ == "__main__":
    unittest.main()
