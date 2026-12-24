"""Stage 4 PR-1b: 1-card onboarding, add-bot preset registry, tour wiring."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASH = ROOT / "web" / "dashboard"
PRESETS = DASH / "js" / "18-bot-add-presets.js"


def _read(rel: str) -> str:
    return (DASH / rel).read_text(encoding="utf-8")


def _block(src: str, start: str, end: str) -> str:
    i = src.index(start)
    return src[i:src.index(end, i)]


def _node(body: str) -> dict:
    node = shutil.which("node")
    if node is None:
        raise unittest.SkipTest("node is required for JS behavioral tests")
    proc = subprocess.run([node, "-"], input=body, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr)
    return json.loads(proc.stdout)


class Stage4StaticTests(unittest.TestCase):
    def test_preset_module_wiring_and_hygiene(self) -> None:
        src = _read("js/18-bot-add-presets.js")
        self.assertIn(
            "<!-- @include js/17-inspector-snippets.js -->\n<!-- @include js/18-bot-add-presets.js -->",
            _read("index.template.html"),
        )
        self.assertTrue(src.endswith("\n"))
        self.assertLess(src.count("\n"), 2500)
        for bad in ("innerHTML", "eval(", "state.peers", "\u2014", "setInterval"):
            self.assertNotIn(bad, src)
        # Labels come from the 05 lists, never retyped here.
        self.assertNotRegex(src, r"label(Ko|En): ['\"]")

    def test_new_ids_are_unique_and_existing_ids_kept(self) -> None:
        html = (ROOT / "dashboard.html").read_text(encoding="utf-8")
        for dom_id in (
            "onboardingChecklistCard", "onboardingHubBotBtn", "onboardingReopenGuideBtn",
            "onboardingDismissBtn", "onboardingCardList", "onboardingHubStatus",
            "onboardingHeroHint", "onboardingStartTourBtn", "onboardingReplayTourBtn",
            "gsReplayTourBtn",
        ):
            self.assertEqual(len(re.findall(rf'\bid="{dom_id}"', html)), 1, dom_id)

    def test_card_has_one_primary_cta_and_collapsed_disclosure(self) -> None:
        html = (ROOT / "dashboard.html").read_text(encoding="utf-8")
        card = _block(html, 'id="onboardingChecklistCard"', 'id="onboardingCardList"')
        start = card.index('<details class="ob-more">')
        more = card[start : card.index("</details>", start)]
        for dom_id in ("onboardingReplayTourBtn", "onboardingHubBotBtn", "onboardingReopenGuideBtn", "onboardingQuickStartBtn"):
            self.assertIn(f'id="{dom_id}"', more)
        self.assertNotIn('id="onboardingStartTourBtn"', more)
        self.assertEqual(card.count('class="ob-hero-cta"'), 1)

    def test_more_menu_replays_tour_and_skip_toast_points_to_it(self) -> None:
        wiring = _read("js/65-ux-r3-r10-b.js")
        handler = _block(wiring, "if ($('replayTourMenuBtn'))", "renderOnboardingChecklistCard();")
        self.assertIn("closeMoreToolsMenu(false)", handler)
        self.assertIn("startOnboardingTour(true)", handler)
        self.assertIn("더보기 > 화면 안내 다시 보기", wiring)
        self.assertIn("More > Replay guided tour", wiring)
        self.assertIn("target: 'replayTourMenuBtn'", _read("js/50-pwa-voice-livekit.js"))

    def test_get_started_render_owns_its_text_helpers(self) -> None:
        # Regression: setTxt/setPh were only local to applyStaticLang(), so the
        # dialog threw ReferenceError before showModal().
        body = _block(_read("js/65-ux-r3-r10-b.js"), "function renderGetStartedDialog", "function renderGetStartedIfOpen")
        self.assertLess(body.index("const setTxt"), body.index("setTxt('#gsDialogTitle"))
        self.assertLess(body.index("const setPh"), body.index("setPh('gsQuickInput'"))

    def test_guide_actions_use_the_single_entrypoint(self) -> None:
        guide = _read("js/20-onboarding-guide.js")
        self.assertIn("openRegisterModal('service', 'pickle')", guide)
        self.assertIn("openRegisterModal('service', 'muse')", guide)
        self.assertNotRegex(guide, r"openRegisterModal\('service'\);\s*const sel = \$\('servicePreset'\)")


class Stage4BehaviorTests(unittest.TestCase):
    def test_preset_lookup(self) -> None:
        helpers = _read("js/05-pure-helpers-b.js")
        data = _block(helpers, "const ONBOARDING_BOT_TEMPLATES", "function filterOnboardingTemplates")
        data = data[: data.index("]);") + 3]
        quick = _block(helpers, "const GS_QUICK_PRESETS", "const _QR_GF_EXP")
        out = _node(data + quick + PRESETS.read_text(encoding="utf-8") + """
const ids = listBotAddPresets().map(p => p.id);
console.log(JSON.stringify({ ids, muse: botAddPreset('muse'), cli: botAddPreset('coding-cli'),
 hook: botAddPreset('webhook'), none: botAddPreset('nope') }));
""")
        self.assertEqual(len(out["ids"]), len(set(out["ids"])))
        muse = out["muse"]
        self.assertEqual(
            (muse["labelKo"], muse["labelEn"], muse["kind"], muse["servicePreset"], muse["category"]),
            ("Muse", "Muse", "service", "muse", "cloud"),
        )
        self.assertEqual((out["cli"]["kind"], out["cli"]["category"]), ("peer", "cli"))
        self.assertEqual((out["hook"]["kind"], out["hook"]["servicePreset"]), ("service", "webhook"))
        self.assertIsNone(out["none"])

    def test_non_service_kind_drops_untouched_preset_autofill(self) -> None:
        body = _block(_read("js/17-inspector-snippets.js"), "function setRegisterKind", "const submitBtn")
        out = _node("""
const nodes = {};
const fields = { alias: { value: 'App Bot' }, role: { value: 'pickle' }, summary: { value: 'typed by user' } };
const $ = id => id === 'registerForm' ? { elements: { namedItem: k => fields[k] } } : (nodes[id] ||= { value: '' });
const SERVICE_PRESETS = { pickle: { alias: 'App Bot', role: 'pickle', summary: 'preset' } };
const lastAutoServicePreset = 'pickle';
let registerKind = 'service';
""" + body + """}
setRegisterKind('peer');
console.log(JSON.stringify(Object.fromEntries(Object.entries(fields).map(([k, f]) => [k, f.value]))));
""")
        self.assertEqual(out, {"alias": "", "role": "", "summary": "typed by user"})

    def test_start_replay_skip_and_register_handoff(self) -> None:
        wiring = _block(_read("js/65-ux-r3-r10-b.js"), "function startOnboardingTour", "// #68 / #158-#160")
        tour = _read("js/09-onboarding-tour.js")
        store = _block(_read("js/05-pure-helpers-b.js"), "function createOnboardingStore", "const FORBIDDEN_PREF_KEYS")
        out = _node("""
const mem = new Map();
const localStorage = { getItem: k => mem.has(k) ? mem.get(k) : null, setItem: (k, v) => mem.set(k, String(v)), removeItem: k => mem.delete(k) };
const _r6Storage = localStorage;
const calls = [];
const openRegisterModal = kind => calls.push('register:' + kind);
const closeGetStartedDialog = () => calls.push('closeGs');
const maybeSeedHubBotWelcome = async () => calls.push('welcome');
const node = () => ({ style: {}, children: [], setAttribute() {}, addEventListener() {}, focus() {}, remove() { this.parentNode = null; },
 append(...c) { for (const x of c) x.parentNode = this; this.children.push(...c); }, getBoundingClientRect: () => ({ left: 0, top: 0, width: 0, height: 0 }) });
const document = { documentElement: { lang: 'ko' }, activeElement: null, body: node(), createElement: node, addEventListener() {}, removeEventListener() {} };
const window = { innerWidth: 1280, innerHeight: 800, addEventListener() {} };
const $ = () => null;
const ONBOARDING_MILESTONES = ['a'];
""" + tour + store + wiring + """
const onboarding = createOnboardingStore(localStorage);
skipOnboardingTour();
const skipped = isHubBotTourDismissed();
startOnboardingTour(true);
const replayCleared = !isHubBotTourDismissed();
const firstStep = hbtTourState.step;
for (let i = 0; i < 3; i++) hubBotTourStepAction('next');
hubBotTourStepAction('done');
startOnboardingTour(false);
hubBotTourStepAction('skip');
onboarding.dismiss();
console.log(JSON.stringify({ skipped, replayCleared, firstStep, calls, dismissed: onboarding.getState().dismissed,
 keys: [...mem.keys()].sort() }));
""")
        self.assertTrue(out["skipped"])
        self.assertTrue(out["replayCleared"])
        self.assertEqual(out["firstStep"], 0)
        self.assertEqual(out["calls"].count("register:peer"), 1)
        self.assertIn("welcome", out["calls"])
        self.assertTrue(out["dismissed"])
        self.assertEqual(out["keys"], ["peers_bridge.onboardingDismissed", "peers_bridge.tourDismissed"])


if __name__ == "__main__":
    unittest.main()
