from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from datetime import datetime, timedelta, timezone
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
            "schedLedgerBotLabel", "scheduleInspectorDrawer", "schedTimelineScroll",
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
        self.assertIn('id="schedLedgerCeoLabel">CEO 결정 필요</span>', HTML)
        self.assertIn("t('CEO 결정 필요','CEO decision needed')", HTML)
        self.assertIn("t('공유 진척 필터','Shared progress filters')", HTML)
        self.assertIn("t('저장','Save')", HTML)
        self.assertIn("t('담당 봇','Bot')", HTML)
        self.assertIn("t('허브/공통','Hub (general)')", HTML)
        self.assertIn('select name="bot_id"', HTML)
        self.assertIn("min-height:24px", HTML)
        for english in ("In Progress", "Decided", "Blocked", "Done", "Dropped"):
            self.assertIn(english, HTML)
        self.assertIn("function getSchedLedgerState()", HTML)
        self.assertNotIn("const schedLedgerState =", HTML)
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
        self.assertIn("let botId = String(form.elements.bot_id?.value || '').trim()", HTML)
        self.assertIn("if (botId) payload.bot_id = botId", HTML)
        self.assertIn("api('/api/shared-states', {method:'POST',body:JSON.stringify(payload)})", HTML)

    def test_strip_interactions_use_only_compositor_transitions(self) -> None:
        start = HTML.index(".sched-ledger-strip{")
        end = HTML.index(".schedule-body{", start)
        css = HTML[start:end]
        transitions = re.findall(r"transition\s*:\s*([^;}]+)", css)
        self.assertTrue(all(re.search(r"(?:transform|opacity)", item) and not re.search(r"(?:^|,)\s*(?:all|background|color|border|height|width|padding|margin)\b", item) for item in transitions))

    def test_schedule_count_prefix_and_filter_label_regressions(self) -> None:
        # #26: filter labels (봇 / 주제) must stay on one line.
        css_match = re.search(r"\.sched-field\{([^}]+)\}", HTML)
        self.assertIsNotNone(css_match)
        assert css_match is not None
        self.assertIn("white-space:nowrap", css_match.group(1))
        self.assertIn("flex-shrink:0", css_match.group(1))

        # #24: backend returns counts.total without counts.all; UI must display total/sum instead of 0.
        self.assertIn("const allCount = Number.isFinite(totalRaw) ? totalRaw : (Number.isFinite(allRaw) ? allRaw : (pendingCount + doneCount + holdCount + deferredCount));", HTML)
        self.assertIn("if ($('schedCountAll')) $('schedCountAll').textContent = String(allCount);", HTML)
        self.assertIn("for (const key of ['total','pending','done','hold','deferred'])", HTML)

        # #25: duplicated theme/prefix text is normalized via formatScheduleDisplayTitle.
        self.assertIn("function formatScheduleDisplayTitle(titleText, themeText)", HTML)
        self.assertIn("titleSpan.textContent = (typeof formatScheduleDisplayTitle === 'function' ? formatScheduleDisplayTitle(titleText, themeText) : titleText) || '—';", HTML)
        self.assertIn("titleEl.textContent = (typeof formatScheduleDisplayTitle === 'function' ? formatScheduleDisplayTitle(titleText, themeText) : titleText) || '—';", HTML)
        fn_start = HTML.index("function formatScheduleDisplayTitle(")
        fn_end = HTML.index("\nfunction buildScheduleCardElement(", fn_start)
        fn_src = HTML[fn_start:fn_end]
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to execute formatScheduleDisplayTitle")
        assert node is not None
        script = (
            fn_src
            + "\nconst assert = require('node:assert/strict');"
            + "\nassert.equal(formatScheduleDisplayTitle('마감 하루 전 점검: 마감: T Cloud €250', '마감: T Cloud €250'), '마감 하루 전 점검');"
            + "\nassert.equal(formatScheduleDisplayTitle('마감: T Cloud €250: 세부 점검', '마감: T Cloud €250'), '세부 점검');"
            + "\nassert.equal(formatScheduleDisplayTitle('마감: 마감: T Cloud €250', ''), '마감: T Cloud €250');"
            + "\nassert.equal(formatScheduleDisplayTitle('마감: T Cloud €250', '마감: T Cloud €250'), '마감: T Cloud €250');"
            + "\nassert.equal(formatScheduleDisplayTitle('https://example.com', ''), 'https://example.com');"
            + "\nassert.equal(formatScheduleDisplayTitle('일정 확인', '비용'), '일정 확인');"
        )
        res = subprocess.run([node, "-e", script], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)


class ScheduleLiveBrokerCdpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from tests import test_ui_cdp_gateway as cdp

        bun = shutil.which("bun")
        chrome = cdp.discover_binary(
            ["PEERS_CHROME_BIN", "CHROME_BIN", "CHROMIUM_BIN"],
            ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"],
            ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"],
        )
        if not bun or not chrome:
            raise unittest.SkipTest("bun and Chrome/Chromium are required for live schedule E2E")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            cls.port = sock.getsockname()[1]
        cls.tmp = tempfile.TemporaryDirectory(prefix="schedule-live-e2e-")
        cls.token = "schedule-live-e2e-token"
        env = os.environ.copy()
        env.update({
            "CLAUDE_PEERS_PORT": str(cls.port), "CLAUDE_PEERS_HOST": "127.0.0.1",
            "CLAUDE_PEERS_DB": str(Path(cls.tmp.name) / "peers.db"),
            "CLAUDE_PEERS_HUB_TOKEN": cls.token, "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
            "HUBBOT_ROUTINE_INTERVAL_MS": "0", "PEERS_SCHEDULE_WAKEUP_INTERVAL_MS": "0",
        })
        for key in ("HUBBOT_PROVIDER", "HUBBOT_AUTH_TYPE", "HUBBOT_MODEL", "HUBBOT_BASE_URL", "HUBBOT_API_KEY", "HUBBOT_RUNTIME"):
            env.pop(key, None)
        cls.broker = subprocess.Popen([bun, str(ROOT / "broker.remote-hub.ts")], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.base = f"http://127.0.0.1:{cls.port}"
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(cls.base + "/health", timeout=0.5) as response:
                    if response.status == 200:
                        break
            except Exception:
                time.sleep(0.1)
        else:
            cls.broker.terminate()
            raise AssertionError("live broker did not become healthy")

        cls.chrome_tmp = tempfile.TemporaryDirectory(prefix="schedule-live-chrome-")
        args = ["--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--user-data-dir=" + cls.chrome_tmp.name, "--remote-debugging-pipe"]
        if sys.platform.startswith("linux"):
            args.extend(["--no-sandbox", "--disable-dev-shm-usage"])
        p2c_r, p2c_w = os.pipe()
        c2p_r, c2p_w = os.pipe()
        cls.chrome = subprocess.Popen([sys.executable, "-c", cdp.FD_TRAMPOLINE, str(p2c_r), str(c2p_w), chrome] + args, pass_fds=(p2c_r, c2p_w), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.close(p2c_r); os.close(c2p_w)
        cls.cdp = cdp.PipeCDP(cls.chrome, c2p_r, p2c_w, lambda: "")
        target = cls.cdp.command("Target.createTarget", {"url": "about:blank"})["targetId"]
        cls.session = cls.cdp.command("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
        cls.cdp.command("Runtime.enable", session_id=cls.session)
        cls.cdp.command("Page.enable", session_id=cls.session)
        cls.cdp.command("Emulation.setDeviceMetricsOverride", {"width": 1280, "height": 800, "deviceScaleFactor": 1, "mobile": False}, session_id=cls.session)
        injected = "localStorage.setItem('peers_bridge.token'," + json.dumps(cls.token) + ");localStorage.setItem('peers_bridge.lang','en');localStorage.setItem('peers_bridge.onboardingDismissed','1');window.__schedLedgerPosts=[];window.__schedLedgerPostResponses=[];const nativeFetch=window.fetch.bind(window);window.fetch=(url,options={})=>{const isLedgerPost=String(url).includes('/api/shared-states')&&options.method==='POST';const payload=isLedgerPost?JSON.parse(options.body):null;if(isLedgerPost)window.__schedLedgerPosts.push(payload);return nativeFetch(url,options).then(response=>{if(isLedgerPost)window.__schedLedgerPostResponses.push({topic:payload.topic,status:response.status});return response})};"
        cls.cdp.command("Page.addScriptToEvaluateOnNewDocument", {"source": injected}, session_id=cls.session)
        cls.cdp.command("Page.navigate", {"url": cls.base + "/dashboard"}, session_id=cls.session)
        cls.wait_js("document.readyState==='complete' && !!document.getElementById('toggleSchedule')")
        cls.bot_id = cls.request("POST", "/api/peers", {"alias":"Schedule E2E Bot", "kind":"peer", "role":"bot", "summary":"E2E"})["id"]

    @classmethod
    def request(cls, method: str, path: str, body: dict | None = None) -> dict:
        headers = {"Authorization": "Bearer " + cls.token}
        data = json.dumps(body).encode() if body is not None else None
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(cls.base + path, data=data, headers=headers, method=method)
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read() or b"{}")

    @classmethod
    def wait_js(cls, expression: str, timeout: float = 12) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if cls.cdp.evaluate(cls.session, expression, timeout=3):
                return
            time.sleep(0.05)
        location = cls.cdp.evaluate(cls.session, "JSON.stringify({href:location.href,title:document.title,ready:document.readyState,ledger:document.getElementById('schedLedgerList')?.textContent})")
        raise AssertionError("timed out waiting for browser condition: " + expression + " page=" + str(location))

    @classmethod
    def tearDownClass(cls) -> None:
        if getattr(cls, "cdp", None):
            try: cls.cdp.command("Browser.close", timeout=3)
            except Exception: pass
        if getattr(cls, "chrome", None):
            try: cls.chrome.wait(timeout=4)
            except subprocess.TimeoutExpired: cls.chrome.kill()
        if getattr(cls, "broker", None):
            cls.broker.terminate()
            try: cls.broker.wait(timeout=4)
            except subprocess.TimeoutExpired: cls.broker.kill()
        for name in ("chrome_tmp", "tmp"):
            if getattr(cls, name, None): getattr(cls, name).cleanup()

    def test_live_schedule_ledger_workflow_and_responsive_overflow(self) -> None:
        now = datetime.now(timezone.utc)
        future = (now + timedelta(days=1)).isoformat().replace("+00:00", "Z")
        schedule = self.request("POST", "/api/schedules", {"bot_id":self.bot_id,"title":"Linked E2E schedule","theme":"E2E","why":"verify","details":"live schedule","scheduled_at":future,"duration_min":30})["schedule"]
        fixtures = [
            ("active", "in_progress", False), ("blocked", "blocked", False),
            ("ceo", "decided", True), ("done", "done", False),
        ]
        for topic, status, ceo in fixtures:
            self.request("POST", "/api/shared-states", {"topic":topic,"summary":"live row","status":status,"needs_ceo_decision":ceo,"schedule_id":schedule["id"] if topic == "active" else None})
        self.cdp.evaluate(self.session, "document.getElementById('toggleSchedule').click()")
        self.wait_js("!document.getElementById('scheduleSpace').classList.contains('hidden') && document.querySelectorAll('#schedLedgerList .sched-ledger-card').length>=3")
        for filter_id, topic in (("active", "active"), ("blocked", "blocked"), ("ceo", "ceo"), ("done", "done")):
            self.cdp.evaluate(self.session, "document.querySelector('[data-sched-ledger-filter=" + json.dumps(filter_id) + "]').click()")
            self.wait_js("[...document.querySelectorAll('#schedLedgerList .sched-ledger-card h3')].some(n=>n.textContent===" + json.dumps(topic) + ")")
            count = self.cdp.evaluate(self.session, "document.querySelectorAll('#schedLedgerList .sched-ledger-card').length")
            self.assertEqual(count, 3 if filter_id == "active" else 1, filter_id)
        self.cdp.evaluate(self.session, "document.querySelector('[data-sched-ledger-filter=active]').click()")
        self.cdp.evaluate(self.session, "[...document.querySelectorAll('#schedLedgerList button')].find(b=>b.textContent.includes('#Sched ')).click()")
        self.wait_js("!document.getElementById('scheduleInspectorDrawer').hidden && document.getElementById('schedInspTitle').textContent.includes('Linked E2E schedule')")
        self.cdp.evaluate(self.session, "document.getElementById('schedLedgerAddBtn').click()")
        scheduled_local = (now + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M")
        self.cdp.evaluate(self.session, "(()=>{const f=document.getElementById('schedLedgerForm');f.elements.topic.value='Submitted live form';f.elements.summary.value='from chrome';f.elements.scheduled_at.value=" + json.dumps(scheduled_local) + ";f.requestSubmit();return true})()")
        self.wait_js("[...document.querySelectorAll('#schedLedgerList .sched-ledger-card')].some(card=>card.querySelector('h3')?.textContent==='Submitted live form'&&[...card.querySelectorAll('button')].some(button=>/#(?:Sched|일정)\\s+\\d+/.test(button.textContent)))")
        self.wait_js("window.__schedLedgerPostResponses.some(row=>row.topic==='Submitted live form'&&row.status===201)")
        saved = self.request("GET", "/api/shared-states?limit=100")["states"]
        saved_row = next((row for row in saved if row["topic"] == "Submitted live form"), None)
        self.assertIsNotNone(saved_row)
        self.assertEqual(saved_row["bot_id"], self.bot_id)
        self.assertIsNotNone(saved_row["schedule_id"])
        sent = self.cdp.evaluate(self.session, "JSON.stringify(window.__schedLedgerPosts.find(row=>row.topic==='Submitted live form'))")
        created = json.loads(sent)
        self.assertRegex(created["scheduled_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
        self.assertEqual(created["bot_id"], self.bot_id)
        external = "SSE external update"
        self.request("POST", "/api/shared-states", {"topic":external,"summary":"outside browser","status":"in_progress"})
        self.wait_js("[...document.querySelectorAll('#schedLedgerList h3')].some(n=>n.textContent==='SSE external update')")
        for width, lang in ((1280, "en"), (360, "ko")):
            self.cdp.command("Emulation.setDeviceMetricsOverride", {"width":width,"height":800,"deviceScaleFactor":1,"mobile":width<761}, session_id=self.session)
            self.cdp.evaluate(self.session, "if(document.documentElement.lang!==" + json.dumps(lang) + ")document.getElementById('langToggle').click()")
            self.wait_js("document.documentElement.lang===" + json.dumps(lang))
            labels = self.cdp.evaluate(self.session, "JSON.stringify({ceo:document.getElementById('schedLedgerCeoLabel').textContent,botLabel:document.getElementById('schedLedgerBotLabel').textContent,botOptions:[...document.querySelectorAll('#schedLedgerForm select[name=bot_id] option')].map(o=>({value:o.value,text:o.textContent})),options:[...document.querySelectorAll('#schedLedgerForm select[name=status] option')].map(o=>o.textContent),submit:document.getElementById('schedLedgerSubmitBtn').textContent,filters:document.querySelector('.sched-ledger-filters').getAttribute('aria-label')})")
            labels = json.loads(labels)
            self.assertEqual(labels['ceo'], 'CEO decision needed' if lang == 'en' else 'CEO 결정 필요')
            self.assertEqual(labels['botLabel'], 'Bot' if lang == 'en' else '담당 봇')
            self.assertEqual(labels['botOptions'][0], {'value':'','text':'Hub (general)' if lang == 'en' else '허브/공통'})
            self.assertEqual(labels['options'], ['In Progress','Decided','Blocked','Done','Dropped'] if lang == 'en' else ['진행중','확정','막힘','완료','중단'])
            self.assertEqual(labels['submit'], 'Save' if lang == 'en' else '저장')
            self.assertEqual(labels['filters'], 'Shared progress filters' if lang == 'en' else '공유 진척 필터')
            overflow = self.cdp.evaluate(self.session, "JSON.stringify({doc:document.documentElement.scrollWidth,body:document.body.scrollWidth,client:document.documentElement.clientWidth})")
            dims = json.loads(overflow)
            self.assertLessEqual(dims["doc"], dims["client"], f"horizontal overflow at {width}: {dims}")
            self.assertLessEqual(dims["body"], dims["client"], f"body overflow at {width}: {dims}")


if __name__ == "__main__":
    unittest.main()
