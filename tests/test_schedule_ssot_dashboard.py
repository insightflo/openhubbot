from __future__ import annotations

import re
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "dashboard.html").read_text(encoding="utf-8")


class ScheduleMarkup(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: dict[str, dict[str, str | None]] = {}
        self.in_schedule = False
        self.schedule_tags: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if values.get("id"):
            self.ids[str(values["id"])] = values
            if values.get("id") == "scheduleSpace":
                self.in_schedule = True
        if self.in_schedule:
            self.schedule_tags.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag == "section" and self.in_schedule:
            self.in_schedule = False


class ScheduleSsotDashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.parser = ScheduleMarkup()
        cls.parser.feed(HTML)

    def test_strip_markup_and_schedule_space_contract(self) -> None:
        ids = self.parser.ids
        for element_id in (
            "schedLedgerStrip", "schedLedgerTitle", "schedLedgerCount", "schedLedgerCeoBadge",
            "schedLedgerList", "schedLedgerForm", "schedLedgerAddBtn", "schedLedgerToggleBtn",
            "scheduleInspectorDrawer", "schedTimelineScroll",
        ):
            self.assertIn(element_id, ids)
        self.assertEqual(ids["schedLedgerStrip"].get("role"), "region")
        self.assertLess(HTML.index('id="schedUnscheduledTray"'), HTML.index('id="schedLedgerStrip"'))
        self.assertLess(HTML.index('id="schedLedgerStrip"'), HTML.index('class="schedule-body"'))
        schedule_start = HTML.index('id="scheduleSpace"')
        schedule_end = HTML.index('</section>', schedule_start)
        inside = HTML[schedule_start:schedule_end]
        self.assertNotIn("<section", inside)
        self.assertNotIn("<aside", inside)
        self.assertNotIn("<dialog", inside)
        for filter_id in ("active", "in_progress", "decided", "blocked", "ceo", "done", "all"):
            self.assertIn(f'data-sched-ledger-filter="{filter_id}"', inside)

    def test_forbidden_dom_apis_and_schedule_css_guardrails(self) -> None:
        for token in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "state.peers", "eval(", "new Function"):
            self.assertNotIn(token, HTML)
        self.assertIn("list.replaceChildren()", HTML)
        self.assertIn("textContent", HTML)
        self.assertIn("timeZone:'Asia/Seoul'", HTML)
        self.assertIn("font-variant-numeric:tabular-nums", HTML)
        css_start = HTML.index(".sched-ledger-strip{")
        css_end = HTML.index(".schedule-body{", css_start)
        css = HTML[css_start:css_end]
        self.assertRegex(css, r"max-height:min\(32dvh,240px\)")
        self.assertIn("max-height:180px", css)
        self.assertNotRegex(css, r"transition\s*:[^;}]*\d{3,}ms")

    def test_data_flow_schedule_link_and_scheduled_at_payload(self) -> None:
        self.assertIn("if (typeof renderSchedLedgerStrip === 'function') renderSchedLedgerStrip();", HTML)
        self.assertIn("void refreshSharedStates();", HTML)
        self.assertIn("const local = (st.schedules || []).find(schedule => String(schedule.id) === String(id));", HTML)
        self.assertIn("api('/api/schedules/' + encodeURIComponent(String(id)))", HTML)
        self.assertIn("upsertScheduleRouteRow(resp.schedule)", HTML)
        self.assertIn("await loadSchedules({ silent: true })", HTML)
        self.assertIn("payload.scheduled_at = new Date(scheduledAt).toISOString()", HTML)
        self.assertIn("api('/api/shared-states', {method:'POST',body:JSON.stringify(payload)})", HTML)

    def test_strip_interactions_use_only_compositor_transitions(self) -> None:
        start = HTML.index(".sched-ledger-strip{")
        end = HTML.index(".schedule-body{", start)
        css = HTML[start:end]
        transitions = re.findall(r"transition\s*:\s*([^;}]+)", css)
        self.assertTrue(all(re.search(r"(?:transform|opacity)", item) and not re.search(r"(?:^|,)\s*(?:all|background|color|border|height|width|padding|margin)\b", item) for item in transitions))


if __name__ == "__main__":
    unittest.main()
