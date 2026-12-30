"""The bell window of the web chat, checked in a real headless Chrome.

A waiting approval has to be the first thing to press there, and pressing it
has to lead to that approval without deciding it. Screenshots land in SHOT_DIR
and CI keeps them as an artifact.
"""

from __future__ import annotations

import json
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest import mock

from tests import test_board_topic_colors as live
from tests.test_hubbot_job_cards_ui import CONTRAST_JS

SHOT_DIR = Path("/tmp/ui-shots/chat-bell")
TITLES = ("이번 주 소식지를 구독자에게 보내기", "제품 사진 새로 올리기", "지난달 방문 기록 지우기")
POPOVER = "document.getElementById('chatQuickToolsPopover')"


class ChatBellApprovalUiTests(live.BoardTopicColorLiveChromeTests):
    test_real_chrome_screenshots_board_list_schedule_and_popover = None  # inherited setup only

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

    def theme(self, name: str) -> None:
        self.js(f"document.documentElement.setAttribute('data-theme', '{name}')")
        time.sleep(0.3)

    def setUp(self) -> None:
        self._sqlite_exec("DELETE FROM human_approvals")
        self._sqlite_exec("DELETE FROM messages")
        if not getattr(type(self), "bot", ""):
            status, payload = self._req("POST", "/api/peers", {"alias": "대표", "kind": "peer", "role": "human", "summary": "human"})
            self.assertEqual(status, 201, payload)
            type(self).bot = self._create_bot("알파")

    def ask(self, title: str, **extra: Any) -> dict[str, Any]:
        body = {"requester_id": self.bot, "title": title, "summary": f"{title}. 확인해 주세요.", **extra}
        status, payload = self._req("POST", "/api/approvals", body)
        self.assertEqual(status, 201, payload)
        return payload["approval"]

    def status_of(self, approval: dict[str, Any]) -> str:
        return str(self._sqlite_all("SELECT status FROM human_approvals WHERE id = ?", (approval["id"],))[0][0])

    def open_bell(self) -> None:
        """Load the page on HubBot's room, as its own link does, then ring."""
        self.cdp.command("Page.navigate", {"url": "about:blank"}, session_id=self.session)
        self._wait_js_cls("location.href === 'about:blank' && document.readyState === 'complete'")
        self.cdp.command("Page.navigate", {"url": self.base + "/dashboard#room=direct%3Ahubbot"}, session_id=self.session)
        self._wait_js_cls("!!document.getElementById('messengerDialog') && document.getElementById('messengerDialog').open")
        waiting = self._sqlite_all("SELECT COUNT(*) FROM human_approvals WHERE status = 'pending'")[0][0]
        # The first ring may come before the page has its data: ring again.
        self._wait_js_cls(
            f"((bell, pop) => {{ if (!pop.hidden) bell.click(); bell.click();"
            f" return !pop.hidden && pop.querySelectorAll('.cqt-approval').length === {min(waiting, 2)}; }})"
            f"(document.getElementById('chatQuickToolsBellBtn'), {POPOVER})"
        )
        time.sleep(0.3)

    def test_scenes(self) -> None:
        self.viewport(1200, 820)
        self.open_bell()
        for theme in ("dark", "light"):
            self.theme(theme)
            self.shot(f"bell-empty-{theme}.png")
        self.ask(TITLES[0])
        self.open_bell()
        for theme in ("dark", "light"):
            self.theme(theme)
            self.shot(f"bell-one-{theme}.png")
        self.viewport(390, 844)
        self.open_bell()
        self.theme("dark")
        self.shot("bell-one-phone-dark.png")

    def test_the_approval_is_first_and_readable(self) -> None:
        self.ask(TITLES[0])
        for width, height in ((1200, 820), (390, 844), (360, 640)):
            self.viewport(width, height)
            self.open_bell()
            rows = json.loads(self.js(
                f"JSON.stringify([...{POPOVER}.querySelectorAll('button')].map(b => [b.className, b.getBoundingClientRect().top, b.getBoundingClientRect().height]))"
            ))
            self.assertEqual(rows[0][0], "cqt-approval", rows)
            self.assertGreaterEqual(rows[0][2], 48)
            self.assertTrue(all(rows[0][1] < top for _, top, _ in rows[1:]), rows)
            self.assertTrue(self.js(f"document.activeElement === {POPOVER}.querySelector('.cqt-approval')"))
            self.assertTrue(self.js(f"(p => p.scrollWidth <= p.clientWidth)({POPOVER})"))
            for theme in ("dark", "light"):
                self.theme(theme)
                ratios = json.loads(self.js(f"JSON.stringify({CONTRAST_JS}('.cqt-approval span, .cqt-needs-link, .cqt-needs-title-lbl'))"))
                self.assertGreaterEqual(len(ratios), 4)
                self.assertEqual({name: round(ratio, 2) for name, ratio in ratios.items() if ratio < 4.5}, {}, theme)

    def test_pressing_it_leads_to_the_card_and_decides_nothing(self) -> None:
        approval = self.ask(TITLES[0])
        # Later talk pushes the card far up, out of sight.
        for number in range(30):
            self._sqlite_exec(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id)"
                " SELECT from_id, to_id, ?, ?, 1, from_alias, from_kind, room_id FROM messages WHERE id = ?",
                (f"그 뒤에 온 글 {number + 1}\n\n두 번째 줄", datetime.now(timezone.utc).isoformat(), approval["relay_message_id"]),
            )
        self.viewport(1200, 820)
        self.open_bell()
        card = f"document.querySelector('#messengerDialog .kt-approval-card[data-approval-id=\"{approval['id']}\"]')"
        in_view = f"!!{card} && (r => r.height > 0 && r.top >= 0 && r.bottom <= innerHeight)({card}.getBoundingClientRect())"
        self.assertFalse(self.js(in_view))
        self.js(f"{POPOVER}.querySelector('.cqt-approval').click()")
        self._wait_js_cls(f"{POPOVER}.hidden")
        # It has to get there and stay there, whatever the page renders next.
        deadline = time.monotonic() + 12
        seen = 0
        while seen < 4 and time.monotonic() < deadline:
            seen = seen + 1 if self.js(in_view) else 0
            time.sleep(0.25)
        where = self.js(
            f"JSON.stringify((log => [log.scrollTop, log.scrollHeight, log.clientHeight, innerHeight, {card} && {card}.getBoundingClientRect()])(document.getElementById('ktmLog')))"
        )
        self.assertGreaterEqual(seen, 4, where)
        self.theme("dark")
        self.shot("bell-after-press-dark.png")
        self.assertEqual(self.status_of(approval), "pending")

    def test_an_approval_out_of_reach_opens_in_the_sheet(self) -> None:
        approval = self.ask(TITLES[0])
        # The message that carried its card is gone.
        self._sqlite_exec("DELETE FROM messages")
        self.viewport(1200, 820)
        self.open_bell()
        self.js(f"{POPOVER}.querySelector('.cqt-approval').click()")
        self._wait_js_cls("!document.getElementById('ktmApprovalFormSheet').hidden")
        self.assertIn(TITLES[0], self.js("document.getElementById('ktmApprovalFormSheet').textContent"))
        self.assertEqual(self.status_of(approval), "pending")

    def test_more_than_two_lead_to_the_full_list(self) -> None:
        approvals = [self.ask(title) for title in TITLES]
        self.viewport(1200, 820)
        self.open_bell()
        self.assertEqual(self.js(f"{POPOVER}.querySelectorAll('.cqt-approval').length"), 2)
        self.theme("light")
        self.shot("bell-three-light.png")
        self.js(f"{POPOVER}.querySelector('.cqt-approval-more').click()")
        self._wait_js_cls("!document.getElementById('messengerDialog').open && document.body.classList.contains('overview-mode') && document.getElementById('ceoInboxDrawer').hidden && !!document.getElementById('ovCardDecisions')")
        self._wait_js_cls(
            "(text => " + " && ".join(f"text.includes({json.dumps(title)})" for title in TITLES) + ")(document.getElementById('ovCardDecisions').textContent)"
        )
        self.assertEqual({self.status_of(approval) for approval in approvals}, {"pending"})


if __name__ == "__main__":
    unittest.main()
