"""Per-bot API token management UI in the Bot Inspector (web/dashboard/js/44-peer-tokens.js).

Static contract checks for the operator UX on top of the per-peer token API
(GET/POST/DELETE /api/peers/:id/tokens). Covers markup anchors, the one-time
plaintext reveal, the stale-response guard, the 2-step inline revoke, KO/EN
copy, the UI Gate bans and the build parity of dashboard.html.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASH = ROOT / "web" / "dashboard"
JS_PATH = DASH / "js" / "44-peer-tokens.js"
MARKUP_PATH = DASH / "markup" / "00-shell-board-schedule.html"
CSS_PATH = DASH / "styles" / "36-hybrid-bot-ui.css"
TEMPLATE_PATH = DASH / "index.template.html"
BUILT_PATH = ROOT / "dashboard.html"


def _box_markup(markup: str) -> str:
    match = re.search(r'<section id="peerTokensBox".*?</section>', markup, re.S)
    assert match, "peerTokensBox section missing"
    return match.group(0)


def _function_body(source: str, name: str) -> str:
    start = source.index("function " + name + "(")
    nxt = re.search(r"\n(?:async )?function ", source[start + 1:])
    return source[start: start + 1 + nxt.start()] if nxt else source[start:]


class PeerTokensMarkupTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.markup = MARKUP_PATH.read_text(encoding="utf-8")
        cls.box = _box_markup(cls.markup)

    def test_box_lives_in_editor_after_host_delete_note(self) -> None:
        editor_at = self.markup.index('<div id="editor" hidden>')
        note_at = self.markup.index('id="hostDeleteNote"')
        box_at = self.markup.index('id="peerTokensBox"')
        force_at = self.markup.index('id="forceConfirm"')
        self.assertLess(editor_at, note_at)
        self.assertLess(note_at, box_at)
        self.assertLess(box_at, force_at)

    def test_box_anchors_and_accessibility(self) -> None:
        box = self.box
        head = box.split(">", 1)[0]
        self.assertIn('aria-labelledby="peerTokensTitle"', head)
        self.assertIn(" hidden", head)
        self.assertNotIn("ui-adv-only", box)
        self.assertNotIn("<select", box)
        self.assertNotIn("innerHTML", box)
        for anchor in ("peerTokensTitle", "peerTokenLabelInput", "peerTokenIssueBtn", "peerTokenReveal",
                       "peerTokenRevealValue", "peerTokenCopyBtn", "peerTokenDismissBtn", "peerTokenStatus",
                       "peerTokenList"):
            with self.subTest(anchor=anchor):
                self.assertIn(f'id="{anchor}"', box)
        self.assertRegex(box, r'id="peerTokenLabelInput"[^>]*maxlength="64"')
        self.assertRegex(box, r'<div id="peerTokenReveal"[^>]*\shidden>')
        value_tag = re.search(r'<input id="peerTokenRevealValue"[^>]*>', box).group(0)
        for attr in ('readonly', 'autocomplete="off"', 'spellcheck="false"'):
            self.assertIn(attr, value_tag)
        self.assertNotIn("value=", value_tag)
        self.assertRegex(box, r'id="peerTokenStatus" role="status"[^>]*hidden')

    def test_korean_default_copy(self) -> None:
        for ko in ("봇별 API 토큰", "새 토큰 발급", "복사", "확인·숨기기",
                   "이 토큰은 지금 한 번만 표시됩니다. 닫으면 다시 볼 수 없습니다.",
                   "봇별 토큰은 승인 결정(인간 전용)에 사용할 수 없으며, 유출 시 이 봇 토큰만 즉시 폐기할 수 있습니다."):
            with self.subTest(ko=ko):
                self.assertIn(ko, self.box)


class PeerTokensModuleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.js = JS_PATH.read_text(encoding="utf-8")

    def test_ui_gate_bans(self) -> None:
        # Header comments document the contract in prose; scan executable lines only.
        code = "\n".join(line for line in self.js.splitlines() if not line.lstrip().startswith("//"))
        self.assertNotIn("—", self.js)
        for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "localStorage", "sessionStorage",
                       "state.peers", "<select", "confirm(", "console.", "dataset", "history.", "location.", "—"):
            with self.subTest(banned=banned):
                if banned == "confirm(":
                    self.assertIsNone(re.search(r"(?<![A-Za-z_.])confirm\(", code))
                else:
                    self.assertFalse(banned in code, f"banned token in 44-peer-tokens.js: {banned}")

    def test_line_cap(self) -> None:
        self.assertLess(len(self.js.splitlines()), 2500)

    def test_wired_after_board_routing(self) -> None:
        template = TEMPLATE_PATH.read_text(encoding="utf-8")
        a = template.index("<!-- @include js/40-board-routing.js -->")
        b = template.index("<!-- @include js/44-peer-tokens.js -->")
        c = template.index("<!-- @include js/50-pwa-voice-livekit.js -->")
        self.assertLess(a, b)
        self.assertLess(b, c)

    def test_endpoint_wiring(self) -> None:
        self.assertIn("'/api/peers/' + encodeURIComponent(pid) + '/tokens'", self.js)
        self.assertIn("method: 'GET'", self.js)
        self.assertIn("method: 'POST', body: JSON.stringify({ label })", self.js)
        self.assertIn("method: 'DELETE'", self.js)

    def test_stale_response_guard(self) -> None:
        req = _function_body(self.js, "ptRequest")
        self.assertIn("const gen = ++peerTokenUi.gen;", req)
        self.assertIn("const pid = peerTokenUi.peerId;", req)
        self.assertIn("if (gen !== peerTokenUi.gen || pid !== peerTokenUi.peerId) return null;", req)
        reset = _function_body(self.js, "ptResetForPeer")
        self.assertIn("peerTokenUi.gen++;", reset)
        issue = _function_body(self.js, "ptIssue")
        # A stale POST reply (peer switched) must never reach the reveal input.
        self.assertLess(issue.index("if (!body) return;"), issue.index("value.value = body.token;"))
        # ...nor be revealed into a hidden editor / collapsed inspector.
        self.assertLess(issue.index("if (!ptInspectorVisible()) {"), issue.index("value.value = body.token;"))
        self.assertIn("inspector-collapsed", _function_body(self.js, "ptInspectorVisible"))

    def test_busy_unlock_guarded_by_gen_and_peer(self) -> None:
        guard = "if (gen === peerTokenUi.gen && pid === peerTokenUi.peerId) { peerTokenUi.busy = false; ptSyncControls(); }"
        for name in ("ptIssue", "ptRevoke"):
            with self.subTest(fn=name):
                body = _function_body(self.js, name)
                fin = body.split("} finally {", 1)[1]
                self.assertIn(guard, fin)
                # No unguarded unlock anywhere in the function.
                self.assertEqual(body.count("peerTokenUi.busy = false;"), 1)
                # gen is captured before busy is set, and everything after busy=true runs inside try.
                self.assertLess(body.index("const gen = peerTokenUi.gen + 1;"), body.index("peerTokenUi.busy = true;"))
                between = body.split("peerTokenUi.busy = true;", 1)[1].split("try {", 1)[0]
                self.assertEqual(between.strip(), "")
        reset = _function_body(self.js, "ptResetForPeer")
        self.assertIn("peerTokenUi.busy = false;", reset)
        self.assertIn("ptSyncControls();", reset)
        self.assertLess(reset.index("peerTokenUi.gen++;"), reset.index("ptSyncControls();"))
        self.assertIn("btn.disabled = peerTokenUi.busy || locked;", _function_body(self.js, "ptSyncControls"))

    def test_reveal_hub_env_hint(self) -> None:
        box = _box_markup(MARKUP_PATH.read_text(encoding="utf-8"))
        hint = re.search(r'<p class="form-note peer-token-reveal-hint" id="peerTokenRevealHint">([^<]*)</p>', box)
        self.assertIsNotNone(hint)
        reveal = box.split('<div id="peerTokenReveal"', 1)[1].split("</div>\n", 1)[0]
        self.assertIn('id="peerTokenRevealHint"', reveal)
        self.assertLess(box.index('id="peerTokenRevealValue"'), box.index('id="peerTokenRevealHint"'))
        for needle in ("~/.peers-bridge/hub.env", "CLAUDE_PEERS_BROKER_AUTH="):
            self.assertIn(needle, hint.group(1))
        labels = _function_body(self.js, "ptApplyLabels")
        self.assertIn(
            "set('peerTokenRevealHint', '봇 기기의 ~/.peers-bridge/hub.env에서 CLAUDE_PEERS_BROKER_AUTH= 값을 이 토큰으로 바꾸고 봇을 다시 시작하세요.', "
            "'Set CLAUDE_PEERS_BROKER_AUTH= in ~/.peers-bridge/hub.env on the bot machine to this token and restart the bot.');",
            labels,
        )

    def test_plaintext_only_in_reveal_input_and_cleared(self) -> None:
        self.assertEqual(len(re.findall(r"body\.token\b", self.js)), 3)
        self.assertEqual(len(re.findall(r"value\.value = body\.token", self.js)), 1)
        clear = _function_body(self.js, "ptClearReveal")
        self.assertIn("value.value = '';", clear)
        self.assertIn("card.hidden = true;", clear)
        self.assertIn("ptClearReveal();", _function_body(self.js, "ptDismiss"))
        self.assertIn("ptClearReveal();", _function_body(self.js, "ptResetForPeer"))
        sync = _function_body(self.js, "ptSyncWithEditor")
        self.assertIn("inspector-collapsed')) ptClearReveal();", sync)
        self.assertIn("if (pid === peerTokenUi.peerId) return;", sync)
        self.assertIn("ptResetForPeer(pid);", sync)
        self.assertIn("window.addEventListener('pagehide', ptClearReveal);", self.js)
        self.assertNotIn("setAttribute('value'", self.js)

    def test_escape_dismisses_reveal(self) -> None:
        self.assertIn("if (event.key !== 'Escape') return;", self.js)
        self.assertIn("if (!$('peerTokenReveal').hidden) { event.preventDefault(); event.stopPropagation(); ptDismiss(); return; }", self.js)

    def test_selection_follows_editor_via_observer(self) -> None:
        self.assertIn("new MutationObserver(ptSyncWithEditor)", self.js)
        self.assertIn("observer.observe($('editor'), { attributes: true, attributeFilter: ['hidden'] });", self.js)
        self.assertIn("observer.observe($('editId'),", self.js)
        self.assertIn("observer.observe($('workspace'), { attributes: true, attributeFilter: ['class'] });", self.js)
        self.assertIn("peers().find(p => p.id === selected)", self.js)
        self.assertIn("peer && !isHuman(peer) ? peer.id : ''", self.js)
        self.assertIn("box.hidden = !pid;", self.js)

    def test_two_step_inline_revoke(self) -> None:
        render = _function_body(self.js, "ptRenderList")
        self.assertIn("if (peerTokenUi.confirmId === tokenId)", render)
        self.assertIn("t('폐기 확인', 'Confirm revoke')", render)
        self.assertIn("t('취소', 'Cancel')", render)
        self.assertIn("t('폐기', 'Revoke')", render)
        self.assertIn("confirmBtn.addEventListener('click', () => ptRevoke(tokenId));", render)
        self.assertIn("peerTokenUi.confirmId = tokenId; ptRenderList();", render)
        self.assertNotIn("ptRevoke(", render.split("if (peerTokenUi.confirmId === tokenId)")[1].split("} else {")[1])
        self.assertIn("t('사용 중', 'Active')", render)
        self.assertIn("t('폐기됨', 'Revoked')", render)
        for field in ("tok.label", "tok.token_prefix", "tok.created_at", "tok.last_used_at", "tok.revoked_at"):
            self.assertIn(field, render)
        self.assertIn("list.replaceChildren(...rows);", render)

    def test_error_mapping_409_403_404(self) -> None:
        err = _function_body(self.js, "ptErrorMessage")
        self.assertIn("code === 409 && error.code === 'hub_token_required'", err)
        self.assertIn("CLAUDE_PEERS_HUB_TOKEN", err)
        self.assertIn("peerTokenUi.hubTokenMissing = true;", err)
        self.assertIn("code === 403", err)
        self.assertIn("peerTokenUi.forbidden = true;", err)
        self.assertIn("code === 404", err)
        controls = _function_body(self.js, "ptSyncControls")
        self.assertIn("const locked = peerTokenUi.hubTokenMissing || peerTokenUi.forbidden;", controls)

    def test_ko_en_label_parity(self) -> None:
        labels = _function_body(self.js, "ptApplyLabels")
        pairs = re.findall(r"set\('([A-Za-z]+)', '([^']*)', '((?:[^'\\]|\\.)*)'\);", labels)
        ids = {p[0] for p in pairs}
        for anchor in ("peerTokensTitleText", "peerTokensNote", "peerTokenIssueBtn", "peerTokenRevealWarn",
                       "peerTokenCopyBtn", "peerTokenDismissBtn", "peerTokenLabelText", "peerTokenListTitle",
                       "peerTokenRevealHint", "peerTokensRotateNote"):
            self.assertIn(anchor, ids)
        rotate = dict((p[0], (p[1], p[2])) for p in pairs)["peerTokensRotateNote"]
        self.assertIn("허브 토큰도 함께 바꾸세요", rotate[0])
        self.assertIn("rotate the hub token as well if compromised", rotate[1])
        markup = _box_markup(MARKUP_PATH.read_text(encoding="utf-8"))
        self.assertIn('id="peerTokensRotateNote"', markup)
        for anchor, ko, en in pairs:
            with self.subTest(anchor=anchor):
                self.assertTrue(ko.strip() and en.strip())
                self.assertNotEqual(ko, en)
                self.assertIn(ko, markup, f"markup default copy for {anchor} must match KO label")
        for call in re.findall(r"t\('([^']*)', '((?:[^'\\]|\\.)*)'\)", self.js):
            self.assertTrue(call[0] and call[1])
        self.assertIn("if (peerTokenUi.lang !== lang)", self.js)


class PeerTokensStyleAndBuildTest(unittest.TestCase):
    def test_css_appended_with_tokens(self) -> None:
        css = CSS_PATH.read_text(encoding="utf-8")
        marker = "/* --- Per-bot API tokens"
        self.assertIn(marker, css)
        block = css[css.index(marker):]
        self.assertIn("var(--teal)", block)
        self.assertNotRegex(block, r"#[0-9a-fA-F]{3,8}\b")
        self.assertNotIn("—", block)
        self.assertNotIn("transition", block)
        self.assertIn("@media (max-width:420px)", block)
        self.assertTrue(css.endswith("\n"))

    def test_permanent_hide_contracts_intact(self) -> None:
        css = CSS_PATH.read_text(encoding="utf-8")
        built = BUILT_PATH.read_text(encoding="utf-8")
        gate = (ROOT / "docs" / "gates" / "ui-gate.md").read_text(encoding="utf-8")
        for rule in (".kt-react-row{display:none!important}", "#boardSavedViewsBar{display:none!important}",
                     "#schedViewAgendaBtn{display:none!important}"):
            with self.subTest(rule=rule):
                self.assertIn(rule, built)
                self.assertIn(rule, gate)
        self.assertIn(".kt-react-row{display:none!important}", css)

    def test_built_dashboard_contains_module(self) -> None:
        built = BUILT_PATH.read_text(encoding="utf-8")
        self.assertIn('id="peerTokensBox"', built)
        self.assertIn("function ptSyncWithEditor()", built)

    def test_build_check_parity(self) -> None:
        for runtime in ("bun", "node"):
            exe = shutil.which(runtime)
            if not exe:
                continue
            with self.subTest(runtime=runtime):
                res = subprocess.run([exe, "scripts/build_dashboard.mjs", "--check"], cwd=ROOT,
                                     capture_output=True, text=True, timeout=60)
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_node_syntax_check(self) -> None:
        exe = shutil.which("node")
        if not exe:
            self.skipTest("node not installed")
        res = subprocess.run([exe, "--check", str(JS_PATH)], capture_output=True, text=True, timeout=30)
        self.assertEqual(res.returncode, 0, res.stderr)


if __name__ == "__main__":
    unittest.main()
