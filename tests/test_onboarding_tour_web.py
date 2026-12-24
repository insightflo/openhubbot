"""Stage 4 PR-1a: Lightweight --teal spotlight onboarding tour.

Pins the contract of ``web/dashboard/js/09-onboarding-tour.js`` (wired via
``<!-- @include js/09-onboarding-tour.js -->`` right after
``js/68-unified-search-inbox.js``, module count 41 -> 42):

Static:
  * module + CSS + template hygiene: line cap, trailing newline, zero
    ``innerHTML`` / ``eval(`` / ``state.peers`` / em dash / ``setInterval``
  * the hbt-tour CSS block keeps the single ``--teal`` accent (no legacy
    blue), declares no motion of its own (buttons ride the global button
    transition), and all 3 permanent hide contracts stay
  * dialog a11y contract: role="dialog", aria-modal="false",
    aria-labelledby / aria-describedby, MutationObserver lang sync, focus
    restore, localStorage dismissal key, and the window API surface
  * KO/EN glossary parity for the 4 stops and the 4 action buttons

Behavior (Node VM harness over the shared fake DOM):
  * openHubBotTour() renders step 1 (board); next advances
    board -> chat -> inbox -> add_bot; prev reverses cleanly
  * fallback selector resolution picks #moreToolsBtn when
    #simplePendingPill is hidden and #openCeoInboxBtn is unavailable
  * a missing DOM target gracefully centers the card without throwing
  * Skip persists peers_bridge.tourDismissed = '1' and closes;
    openHubBotTour() refuses to reopen unless { force: true };
    resetHubBotTour() clears the flag
  * the final step Done button calls opts.onComplete and closes
  * Escape closes cleanly without persisting dismissal
  * ring and card stay viewport-clamped at 360px (resize repositions)
  * lang="en" re-renders the copy through the MutationObserver
  * the tour never auto-opens on module load (Stage 4 PR-1b wires it)
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.test_saved_views_and_palette import _FAKE_DOM_JS

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "web" / "dashboard" / "js" / "09-onboarding-tour.js"
TEMPLATE_PATH = ROOT / "web" / "dashboard" / "index.template.html"
DASHBOARD_PATH = ROOT / "dashboard.html"
HYBRID_CSS_PATH = ROOT / "web" / "dashboard" / "styles" / "36-hybrid-bot-ui.css"

MAX_MODULE_LINES = 2500
EM_DASH = "\u2014"
FORBIDDEN_TEXT = ("innerHTML", "eval(", "state.peers", "setInterval")
DISMISSAL_KEY = "peers_bridge.tourDismissed"
# KO/EN parity per docs/glossary.md: the four stop titles plus the four
# action-button labels. ("첫 봇 추가하기" / "Add your first bot" is the glossary
# "봇 추가" / "Add bot" pair applied to the tour's own stop copy.)
PARITY_LABELS = (
    "현황판에서 업무를 한눈에", "Track tasks on the Board",
    "대화방에서 봇과 협업", "Work with bots in Chat",
    "인박스에서 승인·요약 모아보기", "Review approvals & summaries in Inbox",
    "첫 봇 추가하기", "Add your first bot",
    "건너뛰기", "Skip",
    "다음", "Next",
    "이전", "Back",
    "완료", "Done",
)

# The VM harness: shared fake DOM + a MutationObserver recorder + the header
# target controls (fallback candidates included) + window/localStorage stubs.
_HARNESS_PRELUDE = r"""
const __hbtObservers = [];
class MutationObserver {
 constructor(cb) { this.cb = cb; this.target = null; this.options = null; __hbtObservers.push(this); }
 observe(target, options) { this.target = target; this.options = options || {}; }
 disconnect() { this.target = null; }
 takeRecords() { return []; }
}
function __fireObservers(target) {
 for (const ob of __hbtObservers.slice()) {
  if (ob.target === target && typeof ob.cb === 'function') ob.cb([]);
 }
}
const __hbtResizeHandlers = [];
const window = {
 innerWidth: 1280,
 innerHeight: 800,
 addEventListener(type, fn) { if (type === 'resize') __hbtResizeHandlers.push(fn); },
};
const localStorage = makeMemoryStorage();
const doc = new FakeDocument();
const $ = id => doc.getElementById(id);
const document = doc;
const toggleBoardBtn = doc.addElement('toggleBoard', 'button');
const openMessengerBtn = doc.addElement('openMessenger', 'button');
const simplePendingPill = doc.addElement('simplePendingPill', 'button');
simplePendingPill.hidden = true;
const openCeoInboxBtn = doc.addElement('openCeoInboxBtn', 'button');
const moreToolsBtn = doc.addElement('moreToolsBtn', 'button');
const mobileMenuBtn = doc.addElement('mobileMenuBtn', 'button');
const newPeerBtn = doc.addElement('newPeer', 'button');
const getStartedBtn = doc.addElement('getStartedBtn', 'button');
function __tourEl(cls) { return document.body.querySelector('.hbt-tour-' + cls); }
"""


def _run_vm(scenario_js: str) -> dict:
    node = shutil.which("node")
    if node is None:
        raise unittest.SkipTest("node is required for onboarding tour behavior tests")
    source = MODULE_PATH.read_text(encoding="utf-8")
    program = (
        "const vm = require('node:vm');\n"
        "const src = " + json.dumps(_FAKE_DOM_JS + _HARNESS_PRELUDE + "\n" + source) + ";\n"
        "const scenario = " + json.dumps("\n" + scenario_js) + ";\n"
        "vm.runInNewContext(src + scenario, { console });\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
        fh.write(program)
        fh.flush()
        proc = subprocess.run([node, fh.name], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"Node VM execution failed (rc={proc.returncode}):\n{proc.stderr}")
    return json.loads(proc.stdout)


class OnboardingTourStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.module = MODULE_PATH.read_text(encoding="utf-8")
        cls.template = TEMPLATE_PATH.read_text(encoding="utf-8")
        cls.dashboard = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.css = HYBRID_CSS_PATH.read_text(encoding="utf-8")

    def test_module_wired_in_template_and_built_page(self) -> None:
        directive = "<!-- @include js/09-onboarding-tour.js -->"
        anchor = "<!-- @include js/68-unified-search-inbox.js -->"
        self.assertIn(directive, self.template)
        self.assertIn(anchor, self.template)
        self.assertLess(
            self.template.index(anchor),
            self.template.index(directive),
            "09-onboarding-tour.js must load right after 68-unified-search-inbox.js",
        )
        # All DOM globals exist by the time the tour module evaluates: nothing
        # is wired between the anchor and the directive.
        self.assertEqual(
            self.template[self.template.index(anchor) + len(anchor) : self.template.index(directive)].strip(),
            "",
            "the tour directive must sit directly after the unified-search anchor",
        )
        self.assertIn("initHubBotTour", self.dashboard)
        self.assertIn("openHubBotTour", self.dashboard)
        self.assertIn(".hbt-tour-backdrop{", self.dashboard)
        self.assertIn(".hbt-tour-card{", self.dashboard)

    def test_module_hygiene_line_cap_and_newline(self) -> None:
        data = MODULE_PATH.read_bytes()
        self.assertTrue(data, "module is empty")
        self.assertTrue(data.endswith(b"\n"), "module must end with a trailing newline")
        self.assertLess(data.count(b"\n"), MAX_MODULE_LINES, "module exceeds the 2,500-line cap")
        # The spec targets a compact ~220-280-line module.
        self.assertLessEqual(data.count(b"\n"), 300, "module should stay compact (~220-280 lines)")
        self.assertGreaterEqual(data.count(b"\n"), 200, "module must keep its documented header + logic")

    def test_module_zero_forbidden_patterns(self) -> None:
        for forbidden in FORBIDDEN_TEXT:
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, self.module)
        self.assertNotIn(EM_DASH, self.module, "module must not introduce em dashes")
        self.assertIn("document.createElement", self.module)
        for tag in ("<div", "<button", "<span", "<h2", "<p"):
            with self.subTest(tag=tag):
                self.assertNotIn(tag, self.module)

    def test_css_teal_only_single_accent_no_motion_no_hide_regression(self) -> None:
        block = self.css[self.css.index(".hbt-tour-backdrop") :]
        self.assertIn("var(--teal)", block)
        for forbidden_hex in ("#245fc2", "#91b6ff"):
            with self.subTest(hex=forbidden_hex):
                self.assertNotIn(forbidden_hex, block)
        self.assertNotIn("will-change", block)
        self.assertNotIn("blur(", block)
        self.assertNotIn("transition", block, "hbt-tour block must not declare its own motion")
        # No raw (non-token) colors anywhere in the block.
        self.assertNotRegex(block, r"#[0-9a-fA-F]{3,8}\b")
        # Existing tokens only.
        for token in ("var(--panel)", "var(--border)", "var(--text)", "var(--soft)", "var(--muted)",
                      "var(--btn-active-bg)", "var(--btn-active-text)", "var(--dialog-backdrop)"):
            with self.subTest(token=token):
                self.assertIn(token, block)
        # Responsive clamp: a 360px viewport never overflows horizontally.
        self.assertIn("max-width:min(340px,calc(100vw - 24px))", block)
        # Pure CSS spotlight: huge box-shadow cutout, pointer-events pass-through.
        self.assertIn("0 0 0 9999px var(--dialog-backdrop)", block)
        self.assertIn("pointer-events:none", block)
        self.assertIn("pointer-events:auto", block)
        # The motion contract still holds globally: the button transition the
        # card buttons ride lives in 00-tokens-base.css.
        tokens_css = (ROOT / "web" / "dashboard" / "styles" / "00-tokens-base.css").read_text(encoding="utf-8")
        self.assertRegex(tokens_css, r"button\{[^}]*transition:border-color \.15s,background \.15s")
        self.assertTrue(self.css.endswith("\n"), "36-hybrid-bot-ui.css must end with a newline")
        for hide_contract in (
            ".kt-react-row{display:none!important}",
            "#boardSavedViewsBar{display:none!important}",
            "#schedViewAgendaBtn{display:none!important}",
        ):
            self.assertIn(hide_contract, self.css)

    def test_ko_en_glossary_parity(self) -> None:
        for label in PARITY_LABELS:
            with self.subTest(label=label):
                self.assertIn("'" + label + "'", self.module)

    def test_dialog_a11y_and_api_contract(self) -> None:
        for needle in (
            "role", "dialog",
            "aria-modal", "false",
            "aria-labelledby", "hbtTourTitle",
            "aria-describedby", "hbtTourBody",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.module)
        self.assertIn("getBoundingClientRect", self.module)
        self.assertIn("new MutationObserver", self.module)
        self.assertIn("attributeFilter: ['lang']", self.module)
        self.assertIn("'" + DISMISSAL_KEY + "'", self.module)
        self.assertIn("typeof options.onComplete === 'function'", self.module)
        # The window API surface (Stage 4 PR-1b hands off through these).
        for api in ("openHubBotTour", "closeHubBotTour", "isHubBotTourDismissed", "resetHubBotTour", "hubBotTourStepAction"):
            with self.subTest(api=api):
                self.assertIn("window." + api + " = " + api + ";", self.module)
        # Focus management: primary button on open, trigger restored on close.
        self.assertIn("hbtTourNextBtn.focus", self.module)
        self.assertIn("state.trigger.focus", self.module)
        # Keyboard contract: Escape closes without dismissal; arrows step.
        self.assertIn("event.key === 'Escape'", self.module)
        self.assertIn("event.key === 'ArrowRight'", self.module)
        self.assertIn("event.key === 'ArrowLeft'", self.module)
        # Guarded writes only: the lang observer must never loop on itself.
        self.assertIn("hbtSetText(", self.module)
        self.assertIn("textContent !== value", self.module)
        # No auto-open on load: init only observes, it never opens.
        init_block = self.module[self.module.index("function initHubBotTour()") :]
        self.assertNotIn("openHubBotTour(", init_block)

    def test_module_passes_node_syntax_check(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required")
        proc = subprocess.run([node, "--check", str(MODULE_PATH)], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)


class OnboardingTourBehaviorTests(unittest.TestCase):
    """Node VM scenarios over the shared fake DOM harness."""

    def test_open_renders_step1_and_next_prev_sequence(self) -> None:
        result = _run_vm(r"""
const autoOpened = __tourEl('card') !== null;
resetHubBotTour();
toggleBoardBtn.focus();
const opened = openHubBotTour();
const card = __tourEl('card');
const titles = [__tourEl('title').textContent];
const steps = [__tourEl('step').textContent];
const prevDisabledAtStart = __tourEl('prev').disabled;
const nextFocused = document.activeElement === __tourEl('next');
const ringLeftStart = __tourEl('ring').style.left;
for (let i = 0; i < 3; i += 1) __tourEl('next').click();
const finalLabel = __tourEl('next').textContent;
const finalTitle = __tourEl('title').textContent;
__tourEl('prev').click();
const backTitle = __tourEl('title').textContent;
__tourEl('prev').click();
const back2Title = __tourEl('title').textContent;
console.log(JSON.stringify({
 autoOpened, opened,
 dialogRole: card.getAttribute('role'),
 ariaModal: card.getAttribute('aria-modal'),
 labelledby: card.getAttribute('aria-labelledby'),
 describedby: card.getAttribute('aria-describedby'),
 titles, steps, prevDisabledAtStart, nextFocused, ringLeftStart,
 finalLabel, finalTitle, backTitle, back2Title,
}));
""")
        self.assertFalse(result["autoOpened"], "the tour must never auto-open on module load")
        self.assertTrue(result["opened"])
        self.assertEqual(result["dialogRole"], "dialog")
        self.assertEqual(result["ariaModal"], "false")
        self.assertEqual(result["labelledby"], "hbtTourTitle")
        self.assertEqual(result["describedby"], "hbtTourBody")
        self.assertEqual(result["titles"], ["현황판에서 업무를 한눈에"])
        self.assertEqual(result["steps"], ["1 / 4"])
        self.assertTrue(result["prevDisabledAtStart"])
        self.assertTrue(result["nextFocused"], "focus must rove onto the primary button on open")
        self.assertNotEqual(result["ringLeftStart"], "", "the ring must be positioned for the board step")
        self.assertEqual(result["finalLabel"], "완료")
        self.assertEqual(result["finalTitle"], "첫 봇 추가하기")
        self.assertEqual(result["backTitle"], "인박스에서 승인·요약 모아보기")
        self.assertEqual(result["back2Title"], "대화방에서 봇과 협업")

    def test_step_titles_follow_ceo_order(self) -> None:
        result = _run_vm(r"""
resetHubBotTour();
openHubBotTour();
const titles = [__tourEl('title').textContent];
while (__tourEl('next').textContent !== '완료') { __tourEl('next').click(); titles.push(__tourEl('title').textContent); }
console.log(JSON.stringify({ titles }));
""")
        self.assertEqual(
            result["titles"],
            [
                "현황판에서 업무를 한눈에",
                "대화방에서 봇과 협업",
                "인박스에서 승인·요약 모아보기",
                "첫 봇 추가하기",
            ],
        )

    def test_fallback_selector_resolution_picks_more_tools(self) -> None:
        result = _run_vm(r"""
resetHubBotTour();
simplePendingPill.hidden = true;
openCeoInboxBtn.hidden = true;
openCeoInboxBtn.getBoundingClientRect = () => ({ left: 400, top: 60, width: 120, height: 34 });
moreToolsBtn.getBoundingClientRect = () => ({ left: 560, top: 60, width: 90, height: 34 });
openHubBotTour();
__tourEl('next').click();
__tourEl('next').click();
const inboxRingLeft = __tourEl('ring').style.left;
const inboxRingWidth = __tourEl('ring').style.width;
const inboxTitle = __tourEl('title').textContent;
console.log(JSON.stringify({ inboxRingLeft, inboxRingWidth, inboxTitle }));
""")
        self.assertEqual(result["inboxTitle"], "인박스에서 승인·요약 모아보기")
        self.assertEqual(result["inboxRingLeft"], "560px", "the visible #moreToolsBtn fallback must anchor the ring")
        self.assertEqual(result["inboxRingWidth"], "90px")

    def test_missing_target_centers_card_without_throwing(self) -> None:
        result = _run_vm(r"""
resetHubBotTour();
toggleBoardBtn.hidden = true;
let threw = false;
let opened = false;
try { opened = openHubBotTour(); } catch (err) { threw = true; }
const card = __tourEl('card');
const ring = __tourEl('ring');
const cardLeft = card.style.left;
const cardTop = card.style.top;
const ringHidden = ring.hidden;
console.log(JSON.stringify({ threw, opened, cardLeft, cardTop, ringHidden }));
""")
        self.assertFalse(result["threw"])
        self.assertTrue(result["opened"])
        self.assertTrue(result["ringHidden"], "the ring must hide when no target is visible")
        # Centered within the 1280x800 viewport (fake card rect 100x30).
        self.assertEqual(result["cardLeft"], "590px")
        self.assertEqual(result["cardTop"], "385px")

    def test_skip_persists_dismissal_force_replay_and_reset(self) -> None:
        result = _run_vm(r"""
resetHubBotTour();
openHubBotTour();
const beforeSkip = localStorage.getItem('peers_bridge.tourDismissed');
__tourEl('skip').click();
const afterSkip = localStorage.getItem('peers_bridge.tourDismissed');
const cardRemovedOnSkip = __tourEl('card') === null;
const blockedReopen = openHubBotTour();
const cardStillClosed = __tourEl('card') === null;
const forcedReopen = openHubBotTour({ startStep: 0, force: true });
const forcedTitle = __tourEl('title').textContent;
resetHubBotTour();
const afterReset = localStorage.getItem('peers_bridge.tourDismissed');
const reopenAfterReset = openHubBotTour();
const dismissedCheck = isHubBotTourDismissed();
console.log(JSON.stringify({
 beforeSkip, afterSkip, cardRemovedOnSkip, blockedReopen, cardStillClosed,
 forcedReopen, forcedTitle, afterReset, reopenAfterReset, dismissedCheck,
}));
""")
        self.assertIsNone(result["beforeSkip"])
        self.assertEqual(result["afterSkip"], "1")
        self.assertTrue(result["cardRemovedOnSkip"])
        self.assertFalse(result["blockedReopen"], "openHubBotTour() must refuse to open while dismissed")
        self.assertTrue(result["cardStillClosed"])
        self.assertTrue(result["forcedReopen"], "{ force: true } must replay the tour")
        self.assertEqual(result["forcedTitle"], "현황판에서 업무를 한눈에")
        self.assertIsNone(result["afterReset"])
        self.assertTrue(result["reopenAfterReset"])
        self.assertFalse(result["dismissedCheck"])

    def test_final_done_calls_oncomplete_and_closes(self) -> None:
        result = _run_vm(r"""
resetHubBotTour();
let completions = 0;
const trigger = getStartedBtn;
trigger.focus();
openHubBotTour({ onComplete: () => { completions += 1; } });
__tourEl('next').click();
__tourEl('next').click();
__tourEl('next').click();
const doneLabel = __tourEl('next').textContent;
__tourEl('next').click();
const closedAfterDone = __tourEl('card') === null;
const focusRestored = document.activeElement === trigger;
closeHubBotTour();
const idempotentClose = closeHubBotTour();
console.log(JSON.stringify({ completions, doneLabel, closedAfterDone, focusRestored, idempotentClose }));
""")
        self.assertEqual(result["completions"], 1, "Done must invoke opts.onComplete exactly once")
        self.assertEqual(result["doneLabel"], "완료")
        self.assertTrue(result["closedAfterDone"])
        self.assertTrue(result["focusRestored"], "close must restore focus to the open trigger")
        self.assertFalse(result["idempotentClose"], "a second close must be a no-op")

    def test_escape_closes_cleanly_without_dismissal(self) -> None:
        result = _run_vm(r"""
resetHubBotTour();
openHubBotTour();
const card = __tourEl('card');
const escapeEv = makeFakeEvent('keydown', card, { key: 'Escape' });
let threw = false;
try { card.dispatchEvent(escapeEv); } catch (err) { threw = true; }
const closed = __tourEl('card') === null;
const dismissal = localStorage.getItem('peers_bridge.tourDismissed');
const escapePrevented = escapeEv.defaultPrevented;
const reopenWorks = openHubBotTour();
console.log(JSON.stringify({ threw, closed, dismissal, escapePrevented, reopenWorks }));
""")
        self.assertFalse(result["threw"])
        self.assertTrue(result["closed"])
        self.assertIsNone(result["dismissal"], "Escape must close without persisting dismissal")
        self.assertTrue(result["escapePrevented"])
        self.assertTrue(result["reopenWorks"])

    def test_arrow_keys_step_forward_and_back(self) -> None:
        result = _run_vm(r"""
resetHubBotTour();
openHubBotTour();
const card = __tourEl('card');
const startStep = __tourEl('step').textContent;
const rightEv = makeFakeEvent('keydown', card, { key: 'ArrowRight' });
card.dispatchEvent(rightEv);
const afterRight = __tourEl('step').textContent;
const focusOnPrimary = document.activeElement === __tourEl('next');
const leftEv = makeFakeEvent('keydown', card, { key: 'ArrowLeft' });
card.dispatchEvent(leftEv);
const afterLeft = __tourEl('step').textContent;
const leftAtStartEv = makeFakeEvent('keydown', card, { key: 'ArrowLeft' });
card.dispatchEvent(leftAtStartEv);
const stillStart = __tourEl('step').textContent;
console.log(JSON.stringify({ startStep, rightPrevented: rightEv.defaultPrevented, afterRight, focusOnPrimary, leftPrevented: leftEv.defaultPrevented, afterLeft, stillStart }));
""")
        self.assertEqual(result["startStep"], "1 / 4")
        self.assertTrue(result["rightPrevented"])
        self.assertEqual(result["afterRight"], "2 / 4")
        self.assertTrue(result["focusOnPrimary"])
        self.assertTrue(result["leftPrevented"])
        self.assertEqual(result["afterLeft"], "1 / 4")
        self.assertEqual(result["stillStart"], "1 / 4", "ArrowLeft must never step before the first stop")

    def test_ring_and_card_clamped_at_360px_and_resize_repositions(self) -> None:
        result = _run_vm(r"""
resetHubBotTour();
toggleBoardBtn.getBoundingClientRect = () => ({ left: 300, top: 40, width: 80, height: 32 });
window.innerWidth = 1280;
window.innerHeight = 800;
openHubBotTour();
const wideRingLeft = __tourEl('ring').style.left;
const wideCardLeft = __tourEl('card').style.left;
window.innerWidth = 360;
for (const fn of __hbtResizeHandlers.slice()) fn();
const ring = __tourEl('ring');
const card = __tourEl('card');
console.log(JSON.stringify({
 wideRingLeft, wideCardLeft,
 ringLeft: ring.style.left, ringTop: ring.style.top,
 ringWidth: ring.style.width, ringHeight: ring.style.height,
 cardLeft: card.style.left, cardTop: card.style.top,
}));
""")
        self.assertEqual(result["wideRingLeft"], "300px")
        self.assertEqual(result["wideCardLeft"], "300px")
        # Clamped at 360px: ring right edge 270+80 <= 350, card right edge 248+100 <= 348.
        self.assertEqual(result["ringLeft"], "270px")
        self.assertEqual(result["ringWidth"], "80px")
        self.assertLessEqual(int(result["ringLeft"][:-2]) + int(result["ringWidth"][:-2]), 350)
        self.assertEqual(result["cardLeft"], "248px")
        self.assertLessEqual(int(result["cardLeft"][:-2]) + 100, 348)
        self.assertEqual(result["cardTop"], "84px")
        self.assertEqual(result["ringHeight"], "32px")

    def test_lang_attribute_toggle_updates_copy(self) -> None:
        result = _run_vm(r"""
resetHubBotTour();
openHubBotTour();
const koTitle = __tourEl('title').textContent;
const koBody = __tourEl('body').textContent;
const koSkip = __tourEl('skip').textContent;
const koPrev = __tourEl('prev').textContent;
const koNext = __tourEl('next').textContent;
document.documentElement.lang = 'en';
__fireObservers(document.documentElement);
const enTitle = __tourEl('title').textContent;
const enBody = __tourEl('body').textContent;
const enSkip = __tourEl('skip').textContent;
const enPrev = __tourEl('prev').textContent;
const enNext = __tourEl('next').textContent;
document.documentElement.lang = 'ko';
__fireObservers(document.documentElement);
const backKoTitle = __tourEl('title').textContent;
console.log(JSON.stringify({
 koTitle, koBody, koSkip, koPrev, koNext,
 enTitle, enBody, enSkip, enPrev, enNext, backKoTitle,
}));
""")
        self.assertEqual(result["koTitle"], "현황판에서 업무를 한눈에")
        self.assertEqual(result["koBody"], "보드·리스트·일정으로 모든 업무 상태를 확인합니다.")
        self.assertEqual(result["koSkip"], "건너뛰기")
        self.assertEqual(result["koPrev"], "이전")
        self.assertEqual(result["koNext"], "다음")
        self.assertEqual(result["enTitle"], "Track tasks on the Board")
        self.assertEqual(result["enBody"], "View all tasks across Board, List, and Schedule.")
        self.assertEqual(result["enSkip"], "Skip")
        self.assertEqual(result["enPrev"], "Back")
        self.assertEqual(result["enNext"], "Next")
        self.assertEqual(result["backKoTitle"], "현황판에서 업무를 한눈에")

    def test_reopen_reuses_single_card_and_step_action_hook(self) -> None:
        result = _run_vm(r"""
resetHubBotTour();
openHubBotTour();
closeHubBotTour();
openHubBotTour();
const cardCount = document.body.querySelectorAll('.hbt-tour-card').length;
const hookAdvanced = hubBotTourStepAction('next');
const hookStep = __tourEl('step').textContent;
const hookUnknown = hubBotTourStepAction('sideways');
const hookClosed = hubBotTourStepAction('close');
console.log(JSON.stringify({ cardCount, hookAdvanced, hookStep, hookUnknown, hookClosed }));
""")
        self.assertEqual(result["cardCount"], 1, "reopening must reuse the single card, never duplicate")
        self.assertTrue(result["hookAdvanced"])
        self.assertEqual(result["hookStep"], "2 / 4")
        self.assertFalse(result["hookUnknown"], "unknown actions must stay no-ops")
        self.assertTrue(result["hookClosed"])


if __name__ == "__main__":
    unittest.main()
