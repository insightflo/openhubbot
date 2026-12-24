"""Web UI regression tests for the HubBot web search settings card (W2).

Pins the #hubbotWebSearchSection card (Firecrawl default + Tavily) that lives
at the end of the Key (API 키) panel in the HubBot settings dialog, plus the
simple-mode More-menu contract: #toggleInspector (봇 관리) stays in the
always-visible 연동 · 알림 section and the duplicate AI 두뇌 button is gone,
leaving #hubbotAppBtn (허브봇 설정) as the single HubBot settings entry.
Behavioral coverage runs the real js/73-hubbot-web-search.js helpers under
Node against a mock DOM.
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
PROVIDER_LIST_JS_PATH = ROOT / "web" / "dashboard" / "js" / "79-hubbot-provider-list.js"
DIALOGS_MARKUP_PATH = ROOT / "web" / "dashboard" / "markup" / "10-dialogs-core.html"

FORBIDDEN_HTML_WRITERS = ("inner" + "HTML", "outer" + "HTML", "insertAdjacent" + "HTML")
# Built by concatenation so the diff that adds this file never itself
# contains a banned DOM sink literal (W2 gate: zero in added lines).


def _extract_js_function(source: str, name: str) -> str:
    """Extract one top-level JS function declaration by balanced braces."""
    match = re.search(r"\bfunction\s+" + re.escape(name) + r"\s*\(", source)
    if match is None:
        raise AssertionError(f"function {name} not found")
    start = match.start()
    header = source.find(") {", match.end())
    if header < 0:
        raise AssertionError(f"function {name} has no body")
    brace = header + 2
    depth = 0
    index = brace
    quote = None
    escape = False
    line_comment = False
    block_comment = False
    while index < len(source):
        ch = source[index]
        nxt = source[index + 1] if index + 1 < len(source) else ""
        if line_comment:
            if ch == "\n":
                line_comment = False
        elif block_comment:
            if ch == "*" and nxt == "/":
                block_comment = False
                index += 1
        elif quote:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == quote:
                quote = None
        else:
            if ch == "/" and nxt == "/":
                line_comment = True
                index += 1
            elif ch == "/" and nxt == "*":
                block_comment = True
                index += 1
            elif ch in ("'", '"', "`"):
                quote = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return source[start : index + 1]
        index += 1
    raise AssertionError(f"unbalanced braces in function {name}")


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


    def test_redundant_slot_credential_inputs_are_removed(self) -> None:
        markup = DIALOGS_MARKUP_PATH.read_text(encoding="utf-8")
        for removed_id in (
            "hubbotFrontierBaseUrlWrap",
            "hubbotFrontierBaseUrl",
            "hubbotFrontierApiKey",
            "hubbotFrontierApiKeyHint",
            "hubbotFrontierApiKeyClear",
            "hubbotFallbackBaseUrl",
            "hubbotFallbackApiKey",
            "hubbotFallbackApiKeyHint",
            "hubbotFallbackApiKeyClear",
        ):
            with self.subTest(element_id=removed_id):
                self.assertNotIn(removed_id, markup)
                self.assertNotIn(removed_id, self.html)
        self.assertIn("id=\"hubbotFrontierCredentialNote\"", self.html)
        self.assertIn("id=\"hubbotFallbackCredentialNote\"", self.html)
        self.assertIn('id="hubbotFrontierLegacyCredentialBadge" class="hubbot-decision-badge" hidden', self.html)
        self.assertIn('id="hubbotFallbackLegacyCredentialBadge" class="hubbot-decision-badge" hidden', self.html)
        self.assertGreaterEqual(self.html.count("제공자 탭에 저장된 인증·주소를 자동 사용합니다."), 4)
        self.assertIn("기존 개별 인증 유지 중", self.html)

    def test_model_pickers_exist_on_all_three_model_cards(self) -> None:
        for select_id, input_id, refresh_id in (
            ("hubbotPrimaryModelSelect", "hubbotPrimaryModelInput", "hubbotPrimaryModelRefreshBtn"),
            ("hubbotFrontierModelSelect", "hubbotFrontierModel", "hubbotFrontierModelRefreshBtn"),
            ("hubbotFallbackModelSelect", "hubbotFallbackModel", "hubbotFallbackModelRefreshBtn"),
        ):
            with self.subTest(select_id=select_id):
                self.assertIn(f'id="{select_id}"', self.html)
                self.assertIn(f'id="{input_id}"', self.html)
                self.assertIn(f'id="{refresh_id}"', self.html)
        self.assertIn('id="hubbotDecisionModelSelect"', self.html)
        self.assertIn('id="hubbotDecisionModelRefreshBtn"', self.html)
        self.assertIn('id="hubbotApiModelSelect"', self.html)

    def test_provider_detail_two_step_openbot_controls_exist(self) -> None:
        self.assertIn('id="hubbotApiModelBlock" class="hubbot-field-grid" hidden', self.html)
        self.assertIn('id="hubbotApiSaveKeyBtn" class="primary">키 저장 · 모델 불러오기</button>', self.html)
        self.assertIn('id="hubbotApiApplyModelBtn" class="primary">기본 모델로 적용</button>', self.html)
        self.assertIn('id="hubbotApiDeleteKeyBtn" class="danger">저장된 키 삭제</button>', self.html)
        self.assertIn('id="hubbotApiBaseUrlWrap"', self.html)
        self.assertIn("id=\"hubbotApiCredentialStatus\"", self.html)
        self.assertIn('id="hubbotApiModelRefreshBtn"', self.html)
        self.assertIn('id="hubbotDecisionVaultNote"', self.html)
        self.assertIn('id="hubbotDecisionBaseUrlWrap"', self.html)
        self.assertIn('id="hubbotDecisionApiKeyWrap"', self.html)

    def test_provider_list_helpers_render_options_without_banned_sinks(self) -> None:
        source = PROVIDER_LIST_JS_PATH.read_text(encoding="utf-8")
        for name in (
            "hubBotLoadProviderModels",
            "hubBotPopulateModelSelect",
            "hubBotDecisionVaultProviderId",
            "hubBotDecisionCredentialPayloadFields",
        ):
            with self.subTest(function=name):
                self.assertIn(f"function {name}(", source)
        self.assertIn("createElement('option')", source)
        self.assertIn("'__custom__'", source)
        self.assertIn("'직접 입력...'", source)
        self.assertIn("/api/hubbot/models", source)
        self.assertIn("/api/hubbot/providers/", source)
        self.assertIn("/credential", source)
        for forbidden in FORBIDDEN_HTML_WRITERS:
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)

    def test_slot_payload_builders_omit_credentials_and_preserve_modes(self) -> None:
        frontier_src = WEB_SEARCH_JS_PATH.read_text(encoding="utf-8")
        drawer_src = DRAWER_JS_PATH.read_text(encoding="utf-8")
        frontier_fn = _extract_js_function(frontier_src, "buildHubBotFrontierPayload")
        fallback_fn = _extract_js_function(drawer_src, "buildHubBotFallbackPayload")
        for token in ("frontier_base_url", "frontier_api_key", "clear_frontier_api_key"):
            self.assertNotIn(token, frontier_fn)
        for token in ("fallback_base_url", "fallback_api_key", "clear_fallback_api_key"):
            self.assertNotIn(token, fallback_fn)
        self.assertIn("frontier_credential_mode", frontier_fn)
        self.assertIn("fallback_credential_mode", fallback_fn)
        self.assertIn("'inherit'", frontier_fn)
        self.assertIn("'inherit'", fallback_fn)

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

        # The duplicate "AI 두뇌" More-menu button is removed; #hubbotAppBtn
        # (허브봇 설정) is the single HubBot settings entry.
        drawer = DRAWER_JS_PATH.read_text(encoding="utf-8")
        self.assertNotIn("hubbotSettingsMenuBtn", drawer)
        self.assertNotIn("ensureHubBotMenuButton", drawer)
        self.assertNotIn("hubbotSettingsMenuBtn", self.html)
        self.assertNotIn("ensureHubBotMenuButton", self.html)
        app_btn = re.search(
            r'<button type="button" id="hubbotAppBtn"[^>]*class="([^"]*)"[^>]*>',
            self.html,
        )
        self.assertIsNotNone(app_btn)
        assert app_btn is not None
        self.assertNotIn("ui-adv-only", app_btn.group(1).split())
        self.assertEqual(self.html.count('id="hubbotAppBtn"'), 1)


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



class HubBotModelPickerBehaviorTests(unittest.TestCase):
    """Runs the real provider-list model helpers under Node with a mock DOM."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.source = PROVIDER_LIST_JS_PATH.read_text(encoding="utf-8")

    def _run(self, func_names: list[str], scenario: str) -> dict:
        funcs = "\n".join(_extract_js_function(self.source, name) for name in func_names)
        js = (
            r"""
const t = (ko, en) => ko;
const text = value => value == null ? '' : String(value);
function hubBotPlainObject(value) {
 return value && typeof value === 'object' && !Array.isArray(value) ? value : null;
}
let apiCalls = [];
let apiReply = { ok: true, provider: 'openai', source: 'live', models: [] };
function api(path, options) {
 apiCalls.push({ path, options });
 return Promise.resolve(apiReply);
}
function makeOptionDocument() {
 return { createElement(tag) { return { tag, value: '', textContent: '', hidden: false }; } };
}
function makeSelect() {
 return {
  children: [],
  options: [],
  value: '',
  dataset: {},
  ownerDocument: makeOptionDocument(),
  appendChild(node) { this.children.push(node); this.options.push(node); },
  replaceChildren() { this.children = []; this.options = []; },
  addEventListener(event, handler) { this._handler = handler; },
 };
}
"""
            + "\n"
            + funcs
            + "\n"
            + scenario
        )
        return _run_node_json(js)

    def test_populate_options_use_text_content_and_custom_fallback(self) -> None:
        result = self._run(
            [
                "hubBotSetCustomModelInputVisible",
                "hubBotPopulateModelSelect",
            ],
            r"""
const select = makeSelect();
const input = { value: 'legacy-model', hidden: false, focus() { this.focused = true; }, dispatchEvent() {} };
hubBotPopulateModelSelect(select, input, [
 { id: 'gpt-5', label: 'GPT-5' },
 { id: 'claude-sonnet-4-5', label: 'Claude Sonnet 4.5' },
], 'legacy-model');
const populated = {
 values: select.children.map(option => option.value),
 labels: select.children.map(option => option.textContent),
 selected: select.value,
 input: input.value,
 inputHidden: input.hidden,
};
select.value = '__custom__';
select._handler();
const custom = { inputValue: input.value, hidden: input.hidden, focused: input.focused === true };
select.value = 'claude-sonnet-4-5';
select._handler();
const picked = { inputValue: input.value, hidden: input.hidden };
console.log(JSON.stringify({ populated, custom, picked }));
""",
        )
        populated = result["populated"]
        self.assertEqual(
            populated["values"],
            ["gpt-5", "claude-sonnet-4-5", "legacy-model", "__custom__"],
        )
        self.assertEqual(populated["labels"][-1], "직접 입력...")
        self.assertEqual(populated["labels"][:2], ["GPT-5", "Claude Sonnet 4.5"])
        self.assertEqual(populated["selected"], "legacy-model")
        self.assertEqual(populated["input"], "legacy-model")
        # B6: switching to 직접 입력 keeps the previous value in the input
        # instead of wiping it, so the user can edit the legacy model in place.
        self.assertEqual(result["custom"], {"inputValue": "legacy-model", "hidden": False, "focused": True})
        self.assertEqual(result["picked"], {"inputValue": "claude-sonnet-4-5", "hidden": True})

    def test_load_models_caches_and_refreshes_with_encoded_query(self) -> None:
        result = self._run(
            [
                "hubBotModelCacheStore",
                "hubBotProviderModelCacheKey",
                "hubBotInvalidateProviderModels",
                "hubBotModelsRequest",
                "hubBotNormalizeModelList",
                "hubBotLoadProviderModels",
            ],
            r"""
(async () => {
 apiReply = { ok: true, provider: 'open ai/z', source: 'live', models: [{ id: 'm-1', label: 'Model One' }, 'm-2'] };
 const first = await hubBotLoadProviderModels('open ai/z', 'decision', false);
 const cached = await hubBotLoadProviderModels('open ai/z', 'decision', false);
 const callsAfterCache = apiCalls.map(call => call.path);
 const refreshed = await hubBotLoadProviderModels('open ai/z', 'decision', true);
 const callsAfterRefresh = apiCalls.map(call => call.path);
 hubBotInvalidateProviderModels('open ai/z');
 const afterInvalidate = await hubBotLoadProviderModels('open ai/z', 'decision', false);
 console.log(JSON.stringify({
  count: first.length,
  ids: first.map(model => model.id),
  labels: first.map(model => model.label),
  selfRef: first.models === first,
  cachedCount: cached.length,
  callsAfterCache,
  callsAfterRefresh,
  refreshedCount: refreshed.length,
  finalCalls: apiCalls.length,
  afterInvalidateCount: afterInvalidate.length,
 }));
})()
""",
        )
        self.assertEqual(result["count"], 2)
        self.assertEqual(result["ids"], ["m-1", "m-2"])
        self.assertEqual(result["labels"], ["Model One", "m-2"])
        self.assertTrue(result["selfRef"])
        self.assertEqual(result["cachedCount"], 2)
        self.assertEqual(
            result["callsAfterCache"],
            ["/api/hubbot/models?provider=open%20ai%2Fz&slot=decision&refresh=0"],
        )
        self.assertEqual(
            result["callsAfterRefresh"],
            [
                "/api/hubbot/models?provider=open%20ai%2Fz&slot=decision&refresh=0",
                "/api/hubbot/models?provider=open%20ai%2Fz&slot=decision&refresh=1",
            ],
        )
        self.assertEqual(result["refreshedCount"], 2)
        self.assertEqual(result["finalCalls"], 3)
        self.assertEqual(result["afterInvalidateCount"], 2)

    def test_decision_payload_uses_vault_credentials_and_credential_mode(self) -> None:
        result = self._run(
            [
                "hubBotDecisionVaultProviderId",
                "hubBotDecisionModelProvider",
                "hubBotSlotCredentialMode",
                "hubBotProviderIsConnected",
                "hubBotProviderConnections",
                "hubBotDecisionCredentialPayloadFields",
            ],
            r"""
const HUBBOT_PROVIDER_OCX_ID = 'ocx-proxy';
const HUBBOT_PROVIDER_OAUTH_DIRECT_ID = 'oauth-direct';
function hubBotProviderConnections(cfg) {
 const map = new Map();
 for (const entry of Array.isArray(cfg.providers) ? cfg.providers : []) map.set(entry.id, entry);
 return map;
}
function hubBotActiveProviderId(cfg) { return text(cfg.provider).trim() || 'none'; }
const connected = {
 providers: [
  { id: 'openai', connected: true, connection_status: 'connected' },
  { id: 'anthropic', connected: true, connection_status: 'connected' },
 ],
 decision_provider: 'openai-nano',
 decision_credential_mode: 'own',
};
const inherited = { ...connected, decision_provider: 'openai-nano', decision_credential_mode: 'inherit' };
const pSame = {};
hubBotDecisionCredentialPayloadFields(pSame, { baseUrl: 'https://own.example/v1', apiKey: ' sk-own ' }, 'openai-nano', connected);
const pSwitch = {};
hubBotDecisionCredentialPayloadFields(pSwitch, { baseUrl: 'https://own.example/v1', apiKey: ' sk-own ' }, 'anthropic-haiku', connected);
const pInherit = {};
hubBotDecisionCredentialPayloadFields(pInherit, { baseUrl: 'https://own.example/v1', apiKey: ' sk-own ' }, 'openai-nano', inherited);
const pUnmapped = {};
hubBotDecisionCredentialPayloadFields(pUnmapped, { baseUrl: 'https://openrouter.ai/api/v1', apiKey: 'sk-jev' }, 'jev-openrouter', inherited);
console.log(JSON.stringify({ pSame, pSwitch, pInherit, pUnmapped }));
""",
        )
        self.assertEqual(result["pSame"], {"decision_credential_mode": "own"})
        self.assertEqual(result["pSwitch"], {"decision_credential_mode": "inherit"})
        self.assertEqual(result["pInherit"], {"decision_credential_mode": "inherit"})
        self.assertEqual(
            result["pUnmapped"],
            {
                "decision_base_url": "https://openrouter.ai/api/v1",
                "decision_api_key": "sk-jev",
                "decision_credential_mode": "own",
            },
        )


if __name__ == "__main__":
    unittest.main()
