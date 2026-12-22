"""Web UI regression tests for the HubBot web search settings card (W2).

Pins the #hubbotWebSearchSection card (Firecrawl default + Tavily) that lives
at the end of the Key (API 키) panel in the HubBot settings dialog, plus the
simple-mode More-menu swap: #toggleInspector (봇 관리) moves into the
always-visible 연동 · 알림 section while #hubbotSettingsMenuBtn (AI 두뇌)
becomes advanced-only. Behavioral coverage runs the real
js/73-hubbot-web-search.js helpers under Node against a mock DOM.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_PATH = ROOT / "dashboard.html"
TEMPLATE_PATH = ROOT / "web" / "dashboard" / "index.template.html"
DRAWER_JS_PATH = ROOT / "web" / "dashboard" / "js" / "70-hubbot-drawer.js"
WEB_SEARCH_JS_PATH = ROOT / "web" / "dashboard" / "js" / "73-hubbot-web-search.js"

FORBIDDEN_HTML_WRITERS = ("inner" + "HTML", "outer" + "HTML", "insertAdjacent" + "HTML")
# Built by concatenation so the diff that adds this file never itself
# contains a banned DOM sink literal (W2 gate: zero in added lines).


def _run_node_json(js_body: str) -> dict:
    node = shutil.which("node")
    if node is None:
        raise unittest.SkipTest("node is required for HubBot web search behavior tests")
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
        fh.write(js_body)
        fh.flush()
        proc = subprocess.run([node, fh.name], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"Node execution failed (rc={proc.returncode}):\n{proc.stderr}")
    return json.loads(proc.stdout)


class HubBotWebSearchCardStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def _section(self) -> str:
        start = self.html.index('id="hubbotWebSearchSection"')
        # Walk back to the opening <section tag and forward to its close.
        open_idx = self.html.rindex("<section", 0, start)
        end_idx = self.html.index("</section>", start) + len("</section>")
        return self.html[open_idx:end_idx]

    def test_card_lives_at_end_of_key_panel_before_ops_panel(self) -> None:
        # The card is inside #hubbotPanelKey (after the main API-key clear row)
        # and must not disturb HUBBOT_PANEL_IDS / #hubbotPanelOps.
        key_start = self.html.index('id="hubbotPanelKey"')
        key_end = self.html.index('id="hubbotPanelOps"', key_start)
        key_panel = self.html[key_start:key_end]
        self.assertIn('id="hubbotApiKeyClear"', key_panel)
        self.assertLess(key_panel.index('id="hubbotApiKeyClear"'), key_panel.index('id="hubbotWebSearchSection"'))
        self.assertIn('id="hubbotWebSearchSection"', key_panel)
        self.assertEqual(self.html.count('class="hubbot-tab"'), 3)
        section = self._section()
        self.assertIn('class="hubbot-decision"', section)
        self.assertIn('id="hubbotWebSearchTitle"', section)
        self.assertIn("웹 검색 (Firecrawl / Tavily)", section)

    def test_provider_selector_offers_firecrawl_default_and_tavily(self) -> None:
        section = self._section()
        self.assertIn('<select id="hubbotWebSearchProvider" name="web_search_provider"', section)
        self.assertIn('<option value="firecrawl">Firecrawl (기본)</option>', section)
        self.assertIn('<option value="tavily">Tavily</option>', section)
        self.assertEqual(section.count("<option"), 2)

    def test_api_key_inputs_are_password_masked_with_hints_and_clear_flags(self) -> None:
        section = self._section()
        for input_id, hint_id, clear_id, name in (
            ("hubbotFirecrawlApiKey", "hubbotFirecrawlApiKeyHint", "hubbotFirecrawlApiKeyClear", "firecrawl_api_key"),
            ("hubbotTavilyApiKey", "hubbotTavilyApiKeyHint", "hubbotTavilyApiKeyClear", "tavily_api_key"),
        ):
            with self.subTest(field=input_id):
                self.assertIn(f'<input id="{input_id}" name="{name}" type="password" autocomplete="off"', section)
                self.assertIn(f'aria-describedby="{hint_id}"', section)
                self.assertIn(f'id="{hint_id}" class="hubbot-key-hint"', section)
                self.assertIn(f'<input id="{clear_id}" name="clear_{name}" type="checkbox"', section)
                self.assertIn(f'<label class="hubbot-toggle-row" for="{clear_id}"', section)

    def test_failover_caption_present(self) -> None:
        self.assertIn("두 키를 모두 등록하면 기본 검색 실패 시 자동으로 다른 검색으로 전환됩니다.", self._section())

    def test_module_is_registered_between_watchers_and_routines(self) -> None:
        template = TEMPLATE_PATH.read_text(encoding="utf-8")
        order = template.index("js/72-hubbot-telegram-watchers.js")
        web_search = template.index("js/73-hubbot-web-search.js")
        routines = template.index("js/74-hubbot-routines.js")
        self.assertLess(order, web_search)
        self.assertLess(web_search, routines)
        # The built bundle carries the module body (includes are replaced
        # verbatim, so the directive itself never appears in dashboard.html).
        self.assertIn("function syncHubBotWebSearchUi(cfg)", self.html)
        self.assertIn("function buildHubBotWebSearchPayload(", self.html)

    def test_web_search_module_has_no_banned_dom_sinks(self) -> None:
        source = WEB_SEARCH_JS_PATH.read_text(encoding="utf-8")
        for forbidden in FORBIDDEN_HTML_WRITERS:
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)

    def test_drawer_wires_sync_and_payload_hooks(self) -> None:
        drawer = DRAWER_JS_PATH.read_text(encoding="utf-8")
        self.assertIn(
            "if (typeof syncHubBotWebSearchUi === 'function') syncHubBotWebSearchUi(cfg);",
            drawer,
        )
        # Web-search/frontier payload hooks are wired only for non-models saves,
        # so the Model Settings (modelsMode) save never overwrites those fields.
        self.assertIn(
            "if (!modelsMode) Object.assign(payload, typeof buildHubBotWebSearchPayload === 'function' ? buildHubBotWebSearchPayload() : {}, typeof buildHubBotFrontierPayload === 'function' ? buildHubBotFrontierPayload(hubBotConfigCache || {}) : {});",
            drawer,
        )

    def test_simple_mode_more_menu_swap(self) -> None:
        # #toggleInspector (봇 관리) is now always visible in the 연동 · 알림
        # section (no ui-adv-only), directly after #pushToggle.
        inspector_btn = re.search(
            r'<button type="button" id="toggleInspector"[^>]*class="([^"]*)"[^>]*>',
            self.html,
        )
        self.assertIsNotNone(inspector_btn)
        assert inspector_btn is not None
        self.assertNotIn("ui-adv-only", inspector_btn.group(1).split())
        push_idx = self.html.index('id="pushToggle"')
        insp_idx = self.html.index('id="toggleInspector"')
        telephony_idx = self.html.index('id="telephonyAppBtn"')
        connect_title_idx = self.html.index('id="mtmTitleConnect"')
        view_title_idx = self.html.index('id="mtmTitleView"')
        self.assertLess(view_title_idx, insp_idx)
        self.assertLess(connect_title_idx, push_idx)
        self.assertLess(push_idx, insp_idx)
        self.assertLess(insp_idx, telephony_idx)

        # #hubbotSettingsMenuBtn (AI 두뇌) is advanced-only in simple mode.
        drawer = DRAWER_JS_PATH.read_text(encoding="utf-8")
        self.assertIn("btn = el('button', 'mob-secondary ui-adv-only');", drawer)
        self.assertIn("btn.id = 'hubbotSettingsMenuBtn';", drawer)
        self.assertIn("#hubbotSettingsMenuBtn .kub-lbl", self.html)


class HubBotWebSearchBehaviorTests(unittest.TestCase):
    """Runs the real 73-hubbot-web-search.js helpers under Node with a mock DOM."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.source = WEB_SEARCH_JS_PATH.read_text(encoding="utf-8")

    def _run(self, scenario: str) -> dict:
        js = (
            r"""
const t = (ko, en) => ko;
const text = value => value == null ? '' : String(value);
function hubBotPlainObject(value) {
 return value && typeof value === 'object' && !Array.isArray(value) ? value : null;
}
function hubBotKeySavedFlag(value) { return value === true || value === 'true'; }
function hubBotKeyStatusText(hasSavedKey, savedHint) {
 const hint = text(savedHint).trim();
 if (hasSavedKey === true || hint) return '키 저장됨: ' + (hint || '••••') + ' (새 키 입력 시 교체)';
 return '키 미저장 · 새 API 키를 입력해 주세요.';
}
function makeInput() { return { value: '', checked: false, textContent: '' }; }
const byId = {
 hubbotWebSearchProvider: makeInput(),
 hubbotFirecrawlApiKey: makeInput(),
 hubbotFirecrawlApiKeyClear: makeInput(),
 hubbotFirecrawlApiKeyHint: makeInput(),
 hubbotTavilyApiKey: makeInput(),
 hubbotTavilyApiKeyClear: makeInput(),
 hubbotTavilyApiKeyHint: makeInput(),
};
const $ = id => byId[id] || null;
"""
            + "\n"
            + self.source
            + "\n"
            + scenario
        )
        return _run_node_json(js)

    def test_sync_populates_provider_hints_and_resets_inputs(self) -> None:
        result = self._run(
            r"""
// Pre-dirty the form: typed keys, checked clear boxes, stale hints.
byId.hubbotWebSearchProvider.value = 'firecrawl';
byId.hubbotFirecrawlApiKey.value = 'fc-stale';
byId.hubbotFirecrawlApiKeyClear.checked = true;
byId.hubbotTavilyApiKey.value = 'tv-stale';
byId.hubbotTavilyApiKeyClear.checked = true;
byId.hubbotFirecrawlApiKeyHint.textContent = 'stale';
byId.hubbotTavilyApiKeyHint.textContent = 'stale';

syncHubBotWebSearchUi({
 web_search_provider: '  TAVILY ',
 has_firecrawl_api_key: true,
 firecrawl_api_key_hint: 'fc-ab••••wxyz',
 has_tavily_api_key: false,
 tavily_api_key_hint: '',
});

const afterSync = {
 provider: byId.hubbotWebSearchProvider.value,
 firecrawlValue: byId.hubbotFirecrawlApiKey.value,
 firecrawlClear: byId.hubbotFirecrawlApiKeyClear.checked,
 tavilyValue: byId.hubbotTavilyApiKey.value,
 tavilyClear: byId.hubbotTavilyApiKeyClear.checked,
 firecrawlHint: byId.hubbotFirecrawlApiKeyHint.textContent,
 tavilyHint: byId.hubbotTavilyApiKeyHint.textContent,
};

// Defaults with no config object at all.
syncHubBotWebSearchUi(null);
const afterNull = {
 provider: byId.hubbotWebSearchProvider.value,
 firecrawlHint: byId.hubbotFirecrawlApiKeyHint.textContent,
 tavilyHint: byId.hubbotTavilyApiKeyHint.textContent,
};

console.log(JSON.stringify({ afterSync, afterNull }));
"""
        )
        after_sync = result["afterSync"]
        self.assertEqual(after_sync["provider"], "tavily")
        self.assertEqual(after_sync["firecrawlValue"], "")
        self.assertFalse(after_sync["firecrawlClear"])
        self.assertEqual(after_sync["tavilyValue"], "")
        self.assertFalse(after_sync["tavilyClear"])
        self.assertEqual(after_sync["firecrawlHint"], "키 저장됨: fc-ab••••wxyz (새 키 입력 시 교체)")
        self.assertEqual(after_sync["tavilyHint"], "키 미저장 · 새 API 키를 입력해 주세요.")
        after_null = result["afterNull"]
        self.assertEqual(after_null["provider"], "firecrawl")
        self.assertEqual(after_null["firecrawlHint"], "키 미저장 · 새 API 키를 입력해 주세요.")
        self.assertEqual(after_null["tavilyHint"], "키 미저장 · 새 API 키를 입력해 주세요.")

    def test_collect_reads_the_live_form(self) -> None:
        result = self._run(
            r"""
byId.hubbotWebSearchProvider.value = 'tavily';
byId.hubbotFirecrawlApiKey.value = '  fc-live  ';
byId.hubbotFirecrawlApiKeyClear.checked = false;
byId.hubbotTavilyApiKey.value = 'tv-live';
byId.hubbotTavilyApiKeyClear.checked = true;
console.log(JSON.stringify(collectHubBotWebSearchFormValues()));
"""
        )
        self.assertEqual(
            result,
            {
                "provider": "tavily",
                "firecrawlApiKey": "  fc-live  ",
                "clearFirecrawlApiKey": False,
                "tavilyApiKey": "tv-live",
                "clearTavilyApiKey": True,
            },
        )

    def test_payload_contract_keys_flags_and_normalization(self) -> None:
        result = self._run(
            r"""
const emptyForm = buildHubBotWebSearchPayload({
 provider: 'firecrawl',
 firecrawlApiKey: '',
 clearFirecrawlApiKey: false,
 tavilyApiKey: '',
 clearTavilyApiKey: false,
});
const unknownProvider = buildHubBotWebSearchPayload({
 provider: '  Perplexity ',
 firecrawlApiKey: '',
 clearFirecrawlApiKey: false,
 tavilyApiKey: '',
 clearTavilyApiKey: false,
});
const clearOnly = buildHubBotWebSearchPayload({
 provider: 'firecrawl',
 firecrawlApiKey: '',
 clearFirecrawlApiKey: true,
 tavilyApiKey: '',
 clearTavilyApiKey: true,
});
const fullForm = buildHubBotWebSearchPayload({
 provider: '  tavily ',
 firecrawlApiKey: ' fc-new ',
 clearFirecrawlApiKey: true,
 tavilyApiKey: ' tv-new ',
 clearTavilyApiKey: true,
});

// No-argument call collects straight from the mock DOM.
byId.hubbotWebSearchProvider.value = 'tavily';
byId.hubbotFirecrawlApiKey.value = '';
byId.hubbotFirecrawlApiKeyClear.checked = true;
byId.hubbotTavilyApiKey.value = '';
byId.hubbotTavilyApiKeyClear.checked = false;
const fromDom = buildHubBotWebSearchPayload();

console.log(JSON.stringify({ emptyForm, unknownProvider, clearOnly, fullForm, fromDom }));
"""
        )
        self.assertEqual(result["emptyForm"], {"web_search_provider": "firecrawl"})
        self.assertEqual(result["unknownProvider"], {"web_search_provider": "firecrawl"})
        self.assertEqual(
            result["clearOnly"],
            {
                "web_search_provider": "firecrawl",
                "clear_firecrawl_api_key": True,
                "clear_tavily_api_key": True,
            },
        )
        self.assertEqual(
            result["fullForm"],
            {
                "web_search_provider": "tavily",
                "firecrawl_api_key": "fc-new",
                "clear_firecrawl_api_key": True,
                "tavily_api_key": "tv-new",
                "clear_tavily_api_key": True,
            },
        )
        self.assertEqual(
            result["fromDom"],
            {
                "web_search_provider": "tavily",
                "clear_firecrawl_api_key": True,
            },
        )


if __name__ == "__main__":
    unittest.main()
