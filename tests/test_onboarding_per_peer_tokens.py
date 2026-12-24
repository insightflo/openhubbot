"""Wave 2 PR-4e: per-peer API tokens in web onboarding snippets.

Peer-bound dashboard onboarding surfaces (MCP connect dialog, service guide,
App Bot Vault PW copy, cloud bot token copy) must mint a per-peer token via
the operator-only POST /api/peers/:id/tokens endpoint (label
"dashboard-onboarding") instead of embedding or copying the master hub token.

Contract under test:
  1. snippetHubToken/hubAuthorizationValue/buildUnifiedPeersLauncher honor an
     explicit token override and never fall back to the master token for it
     (opts.token string, opts.token === null, opts.requirePeerToken, '').
  2. ensurePeerTokenLoaded issues at most one POST per peer (in-flight dedupe
     + session cache), stores plaintext in memory only, and shows a notice on
     failure instead of silently emitting the master token.
  3. renderMcpDialog with a bound peer embeds the cached per-peer token (or the
     <YOUR_PEER_TOKEN> placeholder while loading/failed), never the master.
  4. Peer-bound copy buttons copy ONLY the per-peer token; global contexts
     (installCopyHubToken, no-peer MCP dialog) keep the master-token flow.
  5. Static gates: zero innerHTML/eval(/state.peers, no new em dashes, module
     line caps, KO/EN label parity, storage never written.

PR-4e r2 additions:
  6. Opening openMcpDialog()/openServiceGuide() mints nothing: 0
     POST /api/peers/:id/tokens (and 0 token requests at all) until the
     operator presses a copy/issue button.
  7. Before each mint, ensurePeerTokenLoaded lists existing tokens (GET) and
     best-effort revokes ONLY never-used, non-revoked dashboard-onboarding
     rows (DELETE), then sends exactly one POST.
  8. The on-demand #mcpIssuePeerTokenBtn is visible only while a peer is
     bound, a hub token is saved, and no per-peer token is cached yet.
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
DASHBOARD = (ROOT / "dashboard.html").read_text(encoding="utf-8")
DASHBOARD_SRC = ROOT / "web" / "dashboard"
SECURITY_DOC = (ROOT / "docs" / "security-hardening.md").read_text(encoding="utf-8")

TOUCHED_JS = {
    "15-topology-sse.js": (DASHBOARD_SRC / "js" / "15-topology-sse.js").read_text(encoding="utf-8"),
    "17-inspector-snippets.js": (DASHBOARD_SRC / "js" / "17-inspector-snippets.js").read_text(encoding="utf-8"),
    "20-onboarding-guide.js": (DASHBOARD_SRC / "js" / "20-onboarding-guide.js").read_text(encoding="utf-8"),
}

# Em dash occurrence baselines on main before this PR (zero NEW em dashes allowed).
EM_DASH_CAPS = {
    "15-topology-sse.js": 8,
    "17-inspector-snippets.js": 28,
    "20-onboarding-guide.js": 24,
}
DASHBOARD_EM_DASH_CAP = 192
LINE_CAP = 2500


def extract_js_block(start_marker: str, end_marker: str) -> str:
    start = DASHBOARD.index(start_marker)
    end = DASHBOARD.index(end_marker, start)
    return DASHBOARD[start:end]


def run_node_json(script: str) -> dict:
    node = shutil.which("node")
    if node is None:
        raise unittest.SkipTest("node is required to evaluate dashboard snippets")
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as handle:
        handle.write(script)
        script_path = Path(handle.name)
    try:
        result = subprocess.run([node, str(script_path)], capture_output=True, text=True, check=False)
    finally:
        script_path.unlink(missing_ok=True)
    if result.returncode != 0:
        raise AssertionError(f"node snippet runner failed: {result.stderr}")
    return json.loads(result.stdout)


LAUNCHER_BLOCK = extract_js_block("function cleanSnippetLine", "function buildLegacyCliBotAgentSnippet")
PEER_TOKEN_BLOCK = extract_js_block("const peerOnboardingTokens", "function renderMcpFormatTabLabels")
RENDER_MCP_BLOCK = extract_js_block("function mcpFormatCategory", "function openMcpDialog")
COPY_HANDLER_BLOCK = extract_js_block("function copyPeerBoundToken", "$('mcpDialogCloseX').addEventListener")
SVC_HANDLER_BLOCK = extract_js_block(
    "if ($('svcGuideCopyTokenBtn')) $('svcGuideCopyTokenBtn').addEventListener",
    "if ($('svcGuideIncludeToken'))",
)
OPEN_MCP_BLOCK = extract_js_block("function openMcpDialog", "$('openMcpDialogBtn').addEventListener")
OPEN_SVC_BLOCK = extract_js_block("function openServiceGuide", "function applyServicePreset")

COMMON_MOCKS = """
function text(value) { return String(value ?? ''); }
function t(ko, en) { return en; }
function shQuote(val) { const s = text(val); return "'" + s.replace(/'/g, "'\\''") + "'"; }
function stripBearerPrefix(value) { return text(value).replace(/^Bearer\\s+/i, '').trim(); }
var location = { origin: 'https://hub.test' };
var currentTok = 'tok123';
var effectiveMcpToken = () => currentTok;
function ensureMcpTokenLoaded() {}
function isCookieOnlyHubSession() { return false; }
"""


class SnippetTokenOverrideTest(unittest.TestCase):
    """snippetHubToken / hubAuthorizationValue / buildUnifiedPeersLauncher override contract."""

    def test_override_contract(self) -> None:
        script = (
            COMMON_MOCKS
            + LAUNCHER_BLOCK
            + """
const out = {};
// Backward compatibility: no override keeps the master-token behavior.
out.master = snippetHubToken(true);
out.masterPlaceholder = snippetHubToken(false);
out.masterAuth = hubAuthorizationValue(true);
// Explicit override: used verbatim (Bearer prefix stripped), never master.
out.override = snippetHubToken(true, 'ohb_pt_peer1');
out.overrideBearer = snippetHubToken(true, 'Bearer ohb_pt_peer1');
out.overridePlaceholder = snippetHubToken(false, 'ohb_pt_peer1');
out.overrideAuth = hubAuthorizationValue(true, 'ohb_pt_peer1');
out.peerPlaceholderHint = hubAuthPlaceholderHint('Bearer <YOUR_PEER_TOKEN>');
out.hubPlaceholderHint = hubAuthPlaceholderHint('Bearer <YOUR_HUB_TOKEN>');
// Launcher: per-peer token, placeholder, null/requirePeerToken, empty.
out.launcherPeer = buildCliBotAgentSnippet({ cli: 'claude', label: 'X', includeToken: true, origin: 'https://hub.test', token: 'ohb_pt_peer1' });
out.launcherPeerPlaceholder = buildCliBotAgentSnippet({ cli: 'auto', label: 'X', includeToken: true, origin: 'https://hub.test', token: '<YOUR_PEER_TOKEN>' });
out.launcherNull = buildCliBotAgentSnippet({ cli: 'auto', label: 'X', includeToken: true, origin: 'https://hub.test', token: null });
out.launcherRequire = buildCliBotAgentSnippet({ cli: 'auto', label: 'X', includeToken: true, origin: 'https://hub.test', requirePeerToken: true });
out.launcherEmpty = buildCliBotAgentSnippet({ cli: 'auto', label: 'X', includeToken: true, origin: 'https://hub.test', token: '' });
out.launcherUnchecked = buildCliBotAgentSnippet({ cli: 'auto', label: 'X', includeToken: false, origin: 'https://hub.test', token: 'ohb_pt_peer1' });
out.launcherMaster = buildCliBotAgentSnippet({ cli: 'auto', label: 'X', includeToken: true, origin: 'https://hub.test' });
// Open hub (no master) keeps omitting auth.
currentTok = '';
out.launcherNoAuth = buildCliBotAgentSnippet({ cli: 'auto', label: 'X', includeToken: true, origin: 'https://hub.test' });
console.log(JSON.stringify(out));
"""
        )
        out = run_node_json(script)
        self.assertEqual(out["master"], "tok123")
        self.assertEqual(out["masterPlaceholder"], "<YOUR_HUB_TOKEN>")
        self.assertEqual(out["masterAuth"], "Bearer tok123")
        self.assertEqual(out["override"], "ohb_pt_peer1")
        self.assertEqual(out["overrideBearer"], "ohb_pt_peer1")
        self.assertEqual(out["overridePlaceholder"], "<YOUR_PEER_TOKEN>")
        self.assertEqual(out["overrideAuth"], "Bearer ohb_pt_peer1")
        self.assertIn("# Replace <YOUR_PEER_TOKEN> with this bot dedicated token before running.", out["peerPlaceholderHint"])
        self.assertIn("# Replace <YOUR_HUB_TOKEN> with your real hub token before running.", out["hubPlaceholderHint"])

        self.assertIn("CLAUDE_PEERS_BROKER_AUTH=ohb_pt_peer1", out["launcherPeer"])
        self.assertNotIn("tok123", out["launcherPeer"])
        self.assertIn("CLAUDE_PEERS_BROKER_AUTH=<YOUR_PEER_TOKEN>", out["launcherPeerPlaceholder"])
        self.assertIn("Replace <YOUR_PEER_TOKEN>", out["launcherPeerPlaceholder"])
        self.assertNotIn("tok123", out["launcherPeerPlaceholder"])
        for key in ("launcherNull", "launcherRequire"):
            with self.subTest(launcher=key):
                self.assertIn("CLAUDE_PEERS_BROKER_AUTH=<YOUR_PEER_TOKEN>", out[key])
                self.assertNotIn("tok123", out[key])
        for key in ("launcherEmpty", "launcherNoAuth"):
            with self.subTest(launcher=key):
                self.assertNotIn("CLAUDE_PEERS_BROKER_AUTH=", out[key])
                self.assertIn("intentionally omitted", out[key])
                self.assertNotIn("tok123", out[key])
        # Unchecked include-token with an override still shows a placeholder, never plaintext.
        self.assertIn("CLAUDE_PEERS_BROKER_AUTH=<YOUR_PEER_TOKEN>", out["launcherUnchecked"])
        self.assertNotIn("ohb_pt_peer1", out["launcherUnchecked"])
        # No override + master: unchanged legacy behavior.
        self.assertIn("CLAUDE_PEERS_BROKER_AUTH=tok123", out["launcherMaster"])

    def test_peer_token_block_is_memory_only(self) -> None:
        for forbidden in ("localStorage", "sessionStorage", "console.", "innerHTML", "eval(", "document.cookie", "location.hash", "history.pushState"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, PEER_TOKEN_BLOCK)
        self.assertIn("peerOnboardingTokens = new Map()", PEER_TOKEN_BLOCK)
        self.assertIn("label: 'dashboard-onboarding'", PEER_TOKEN_BLOCK)
        self.assertIn("/api/peers/' + encodeURIComponent(id) + '/tokens'", PEER_TOKEN_BLOCK)


class CookieOnlyPeerTokenTest(unittest.TestCase):
    """A cookie session holds no master token but must still mint per-peer tokens."""

    def test_cookie_only_mints_and_open_hub_does_not(self) -> None:
        source = (DASHBOARD_SRC / "js" / "17-inspector-snippets.js").read_text(encoding="utf-8")
        start = source.index("function hasHubAuthConfigured()")
        helper = source[start:source.index("\n}\n", start) + 3]
        out = run_node_json(
            COMMON_MOCKS
            + """
let hubAuthRequired = true, hubSessionAuthenticated = true;
const posts = [];
function api(path, options) {
 if (options && options.method === 'POST') posts.push(path);
 return Promise.resolve({ tokens: [], token: 'ohb_pt_cookie' });
}
function showToast() {}
function renderMcpDialogIfOpen() {}
function renderServiceGuideIfOpen() {}
"""
            + helper
            + PEER_TOKEN_BLOCK
            + """
(async () => {
 currentTok = '';
 const out = { configured: hasHubAuthConfigured(), master: effectiveMcpToken() };
 out.cookie = await ensurePeerTokenLoaded('p-cookie');
 hubAuthRequired = false;
 out.open = await ensurePeerTokenLoaded('p-open');
 out.posts = posts;
 console.log(JSON.stringify(out));
})();
"""
        )
        self.assertEqual({"configured": True, "master": "", "cookie": "ohb_pt_cookie", "open": "",
                          "posts": ["/api/peers/p-cookie/tokens"]}, out)


class EnsurePeerTokenLoadedTest(unittest.TestCase):
    """ensurePeerTokenLoaded: single POST, dedupe, memory-only cache, failure notice."""

    def test_behavior(self) -> None:
        script = (
            COMMON_MOCKS
            + """
const apiCalls = [];
const toasts = [];
const storageWrites = [];
var localStorage = { setItem(k, v) { storageWrites.push(['localStorage', k]); }, getItem() { return null; }, removeItem(k) { storageWrites.push(['localStorage-rm', k]); } };
var sessionStorage = { setItem(k, v) { storageWrites.push(['sessionStorage', k]); }, getItem() { return null; }, removeItem(k) { storageWrites.push(['sessionStorage-rm', k]); } };
let apiFail = false;
const peerResponses = {
 'p-plain': { ok: true, plaintext: 'ohb_pt_plain' },
 'p-bearer': { ok: true, token: 'Bearer ohb_pt_b' },
};
function api(path, options) {
 apiCalls.push({ path, method: options && options.method, body: options && options.body });
 if (apiFail) return Promise.reject(new Error('409 hub_token_required'));
 // No-method calls are the r2 pre-mint token listing (GET).
 if (!(options && options.method)) return Promise.resolve({ tokens: [] });
 const seg = path.split('/');
 return Promise.resolve(peerResponses[seg[3]] || { ok: true, peer_id: seg[3], token: 'ohb_pt_' + seg[3] });
}
function showToast(message, kind) { toasts.push([String(message), kind]); }
let mcpRerenders = 0, svcRerenders = 0;
function renderMcpDialogIfOpen() { mcpRerenders++; }
function renderServiceGuideIfOpen() { svcRerenders++; }
"""
            + PEER_TOKEN_BLOCK
            + """
const out = {};
(async () => {
 out.first = await ensurePeerTokenLoaded('p1');
 out.firstCached = cachedPeerTokenFor('p1');
 out.second = await ensurePeerTokenLoaded('p1');
 out.dedupe = await Promise.all([ensurePeerTokenLoaded('p2'), ensurePeerTokenLoaded('p2')]);
 out.plaintextShape = await ensurePeerTokenLoaded('p-plain');
 out.bearerStripped = await ensurePeerTokenLoaded('p-bearer');
 out.emptyId = await ensurePeerTokenLoaded('');
 out.emptyIdWhitespace = await ensurePeerTokenLoaded('   ');
 out.apiAfterCache = apiCalls.length;
 apiFail = true;
 out.failure = await ensurePeerTokenLoaded('p3');
 out.failureCached = cachedPeerTokenFor('p3');
 out.failureToasts = toasts.length;
 apiFail = false;
 out.retryAfterFailure = await ensurePeerTokenLoaded('p3');
 currentTok = '';
 out.openHub = await ensurePeerTokenLoaded('p4');
 out.storageWrites = storageWrites;
 out.mcpRerenders = mcpRerenders;
 out.svcRerenders = svcRerenders;
 out.apiCalls = apiCalls;
 console.log(JSON.stringify(out));
})();
"""
        )
        out = run_node_json(script)
        self.assertEqual(out["first"], "ohb_pt_p1")
        self.assertEqual(out["firstCached"], "ohb_pt_p1")
        self.assertEqual(out["second"], "ohb_pt_p1")
        self.assertEqual(out["dedupe"], ["ohb_pt_p2", "ohb_pt_p2"])
        self.assertEqual(out["plaintextShape"], "ohb_pt_plain")
        self.assertEqual(out["bearerStripped"], "ohb_pt_b")
        self.assertEqual(out["emptyId"], "")
        self.assertEqual(out["emptyIdWhitespace"], "")

        # Exactly one POST per peer: issue(p1) + issue(p2, deduped) + p-plain + p-bearer + p3 (failed retry) + p3 (retry).
        # r2: each mint first lists prior tokens (GET /api/peers/:id/tokens) so
        # never-used dashboard-onboarding rows can be pruned before the POST.
        posts = [c for c in out["apiCalls"] if c.get("method") == "POST"]
        gets = [c for c in out["apiCalls"] if not c.get("method")]
        deletes = [c for c in out["apiCalls"] if c.get("method") == "DELETE"]
        self.assertEqual(deletes, [], "no prior tokens exist in this mock, so nothing is revoked")
        self.assertEqual([c["path"] for c in posts], [c["path"] for c in gets], "each mint lists (GET) exactly once before its POST")
        self.assertEqual(posts[0]["path"], "/api/peers/p1/tokens")
        self.assertIn('"label":"dashboard-onboarding"', posts[0]["body"])
        paths = [c["path"] for c in posts]
        self.assertEqual(paths.count("/api/peers/p1/tokens"), 1)
        self.assertEqual(paths.count("/api/peers/p2/tokens"), 1, "concurrent calls must dedupe to one POST")
        self.assertEqual(paths.count("/api/peers/p-plain/tokens"), 1)
        self.assertEqual(paths.count("/api/peers/p-bearer/tokens"), 1)
        self.assertEqual(paths.count("/api/peers/p3/tokens"), 2, "failure is not cached; retry may POST again")
        self.assertNotIn("/api/peers/p4/tokens", paths, "open hub (no master token) must not issue")
        self.assertNotIn("/api/peers/p4/tokens", [c["path"] for c in gets], "open hub (no master token) must not even list")

        self.assertEqual(out["failure"], "")
        self.assertEqual(out["failureCached"], "")
        self.assertEqual(out["failureToasts"], 1, "issuance failure must show a notice, not the master token")
        self.assertEqual(out["retryAfterFailure"], "ohb_pt_p3")
        self.assertEqual(out["openHub"], "")
        self.assertEqual(out["storageWrites"], [], "peer token plaintext must never touch web storage")
        self.assertGreater(out["mcpRerenders"], 0, "a cached token re-renders the open MCP dialog")
        self.assertGreater(out["svcRerenders"], 0, "a cached token re-renders the open service guide")
        # No master token ever leaked into any recorded value.
        self.assertNotIn("tok123", json.dumps(out))

    def test_prunes_only_unused_prior_onboarding_tokens_before_mint(self) -> None:
        """r2: GET list -> DELETE only never-used dashboard-onboarding rows -> 1 POST."""
        script = (
            COMMON_MOCKS
            + """
const apiCalls = [];
const priorTokens = {
 'p-cli': [
  { id: 11, label: 'dashboard-onboarding', revoked_at: null, last_used_at: null },
  { id: 12, label: 'dashboard-onboarding', revoked_at: '2025-01-01T00:00:00Z', last_used_at: null },
  { id: 13, label: 'dashboard-onboarding', revoked_at: null, last_used_at: '2025-01-02T00:00:00Z' },
  { id: 14, label: 'manual', revoked_at: null, last_used_at: null },
  { id: 15, label: 'register-bootstrap', revoked_at: null, last_used_at: null },
  { id: null, label: 'dashboard-onboarding', revoked_at: null, last_used_at: null },
 ],
 'p-del-fail': [{ id: 21, label: 'dashboard-onboarding', revoked_at: null, last_used_at: null }],
};
let delFail = false;
function api(path, options) {
 const method = (options && options.method) || 'GET';
 apiCalls.push({ path, method, body: options && options.body });
 if (method === 'GET') return Promise.resolve({ tokens: priorTokens[path.split('/')[3]] || [] });
 if (method === 'DELETE') {
  if (delFail) return Promise.reject(new Error('500 transient'));
  return Promise.resolve({ ok: true });
 }
 return Promise.resolve({ token: 'ohb_pt_' + path.split('/')[3] });
}
const toasts = [];
function showToast(message, kind) { toasts.push([String(message), kind]); }
function renderMcpDialogIfOpen() {}
function renderServiceGuideIfOpen() {}
"""
            + PEER_TOKEN_BLOCK
            + """
const out = {};
(async () => {
 out.pruned = await ensurePeerTokenLoaded('p-cli');
 out.prunedCached = cachedPeerTokenFor('p-cli');
 out.cachedSecond = await ensurePeerTokenLoaded('p-cli');
 out.apiAfterCache = apiCalls.length;
 delFail = true;
 out.deleteFailureStillIssues = await ensurePeerTokenLoaded('p-del-fail');
 out.apiCalls = apiCalls;
 out.toasts = toasts;
 console.log(JSON.stringify(out));
})();
"""
        )
        out = run_node_json(script)
        calls = out["apiCalls"]
        gets = [c for c in calls if c["method"] == "GET"]
        deletes = [c for c in calls if c["method"] == "DELETE"]
        posts = [c for c in calls if c["method"] == "POST"]

        # One listing per mint, exactly one POST per mint, in strict order.
        self.assertEqual([c["path"] for c in gets], ["/api/peers/p-cli/tokens", "/api/peers/p-del-fail/tokens"])
        self.assertEqual([c["path"] for c in posts], ["/api/peers/p-cli/tokens", "/api/peers/p-del-fail/tokens"])
        self.assertIn('"label":"dashboard-onboarding"', posts[0]["body"])
        self.assertLess(calls.index(gets[0]), calls.index(deletes[0]))
        self.assertLess(calls.index(deletes[0]), calls.index(posts[0]))

        # ONLY the never-used, non-revoked dashboard-onboarding row is revoked.
        delete_paths = [c["path"] for c in deletes]
        self.assertEqual(delete_paths, ["/api/peers/p-cli/tokens/11", "/api/peers/p-del-fail/tokens/21"])
        for kept in (12, 13, 14, 15):
            with self.subTest(kept_row=kept):
                self.assertNotIn(f"/api/peers/p-cli/tokens/{kept}", delete_paths)

        self.assertEqual(out["pruned"], "ohb_pt_p-cli")
        self.assertEqual(out["prunedCached"], "ohb_pt_p-cli")
        self.assertEqual(out["cachedSecond"], "ohb_pt_p-cli")
        self.assertEqual(out["apiAfterCache"], 3, "cached token: GET + DELETE + POST only, no re-issue")
        # A transient DELETE failure must not block issuing.
        self.assertEqual(out["deleteFailureStillIssues"], "ohb_pt_p-del-fail")
        self.assertEqual(out["toasts"], [], "best-effort DELETE failure stays silent when issuance succeeds")
        self.assertNotIn("tok123", json.dumps(out))


class RenderMcpDialogPeerTokenTest(unittest.TestCase):
    """renderMcpDialog with a bound peer never embeds the master hub token."""

    def test_peer_bound_and_global_scenarios(self) -> None:
        script = (
            COMMON_MOCKS
            + """
const labelLog = [];
function syncMcpCopyButton(id, ko, en) { labelLog.push([id, ko, en]); }
function renderMcpFormatTabLabels() {}
function peers() { return [{ id: 'p-cli', alias: 'Claude-Code', role: 'claude-code', client_adapter: 'peers' }]; }
function peerLabel(p) { return p.alias || p.id; }
function online() { return false; }
function setTextIfChanged(node, val) { if (node) node.textContent = String(val); }
function makeNode(tag) {
 const attrs = {};
 return {
  tagName: tag.toUpperCase(),
  dataset: {},
  children: [],
  hidden: false,
  open: false,
  checked: true,
  disabled: false,
  textContent: '',
  className: '',
  classList: { toggle() {}, add() {}, remove() {}, contains() { return false; } },
  setAttribute(k, v) { attrs[k] = String(v); },
  getAttribute(k) { return attrs[k] ?? null; },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  addEventListener() {},
  closest() { return null; },
 };
}
const ids = ['mcpDialog','mcpDialogTitle','mcpDialogDesc','mcpStatusPill','mcpStatusDot','mcpStatusText',
 'mcpStep1Title','mcpStep2Title','mcpStep3Title','mcpIncludeToken','mcpIncludeTokenWrap','mcpIncludeTokenLabel',
 'mcpUrlLabel','mcpAuthLabel','mcpUrlBox','mcpAuthBox','mcpCopyAuthBtn','mcpAdvancedTools','mcpAiAppSubtabs',
 'mcpPcBotPills','mcpPcBotExtraPills','mcpPcIoModePills','mcpPcIoModeHint','mcpPcGuideCard',
 'mcpPcGuidePrereqLabel','mcpPcGuideSafetyLabel','mcpPcGuideVerifyLabel','mcpPcGuidePrereq','mcpPcGuideSafety',
 'mcpPcGuideVerify','mcpWhereHint','mcpCheckText','mcpNoteText','mcpIssuePeerTokenBtn','mcpCliOnlyDetails','mcpCliOnlySummary',
 'mcpCliOnlyPills','mcpUrlOnlyBox','mcpSnippetStep','mcpSnippetTitle','mcpSnippetBox','mcpPickleVaultBox',
 'mcpPickleVaultTitle','mcpPickleVaultHint','mcpPicklePeerIdValue','mcpCopyPicklePeerIdBtn',
 'mcpCopyPickleTokenBtn','mcpCloudCopyNote','mcpCloudTokenBar','mcpCopyCloudTokenBtn','mcpCopyUrlBtn',
 'mcpCopySnippetBtn','mcpFormatTabs','mcpOAuthHint'];
const nodes = {};
for (const id of ids) nodes[id] = makeNode('div');
function $(id) { return nodes[id] || null; }
const document = {
 querySelector(sel) {
  if (sel === '#mcpCliOnlyDetails > summary') return nodes.mcpCliOnlySummary;
  if (sel === '#mcpCliOnlyDetails .pills.group') return nodes.mcpCliOnlyPills;
  return null;
 },
 querySelectorAll() { return []; },
};
let mcpDialogPeerId = 'p-cli';
let mcpDialogFormat = 'cli-bot';
let mcpPcBotSelection = '';
let mcpPcIoMode = 'headless';
"""
            + PEER_TOKEN_BLOCK
            + "\n"
            + LAUNCHER_BLOCK
            + "\n"
            + RENDER_MCP_BLOCK
            + """
const out = {};
const label = (id) => labelLog.filter(x => x[0] === id).pop();

// 1) Cached per-peer token: snippet + auth box use it, never the master.
peerOnboardingTokens.set('p-cli', 'ohb_pt_peer1');
nodes.mcpIncludeToken.checked = true;
renderMcpDialog();
out.issueBtnHiddenCached = nodes.mcpIssuePeerTokenBtn.hidden;
out.cachedCliSnippet = nodes.mcpSnippetBox.textContent;
out.cachedAuthBox = nodes.mcpAuthBox.textContent;
out.cachedPickleLabel = label('mcpCopyPickleTokenBtn');
out.cachedCloudLabel = label('mcpCopyCloudTokenBtn');
out.authBtnLabel = label('mcpCopyAuthBtn');
mcpDialogFormat = 'claude';
renderMcpDialog();
out.cachedClaudeSnippet = nodes.mcpSnippetBox.textContent;

// 2) Not cached yet (loading) or issuance failed: placeholder, never master.
peerOnboardingTokens.delete('p-cli');
mcpDialogFormat = 'cli-bot';
renderMcpDialog();
out.issueBtnHiddenLoading = nodes.mcpIssuePeerTokenBtn.hidden;
out.loadingCliSnippet = nodes.mcpSnippetBox.textContent;
out.loadingAuthBox = nodes.mcpAuthBox.textContent;
out.loadingNote = nodes.mcpNoteText.textContent;
mcpDialogFormat = 'claude';
renderMcpDialog();
out.loadingClaudeSnippet = nodes.mcpSnippetBox.textContent;

// 3) Include-token unchecked: generic placeholder, never plaintext.
nodes.mcpIncludeToken.checked = false;
mcpDialogFormat = 'cli-bot';
renderMcpDialog();
out.uncheckedCliSnippet = nodes.mcpSnippetBox.textContent;
nodes.mcpIncludeToken.checked = true;

// 4) Open hub (auth off): auth omitted entirely, like before.
currentTok = '';
mcpDialogFormat = 'cli-bot';
renderMcpDialog();
out.issueBtnHiddenNoAuth = nodes.mcpIssuePeerTokenBtn.hidden;
out.noAuthCliSnippet = nodes.mcpSnippetBox.textContent;
currentTok = 'tok123';

// 5) Global dialog (no peer bound): legacy master-token behavior.
mcpDialogPeerId = '';
mcpDialogFormat = 'cli-bot';
renderMcpDialog();
out.issueBtnHiddenGlobal = nodes.mcpIssuePeerTokenBtn.hidden;
out.globalCliSnippet = nodes.mcpSnippetBox.textContent;
out.globalAuthBox = nodes.mcpAuthBox.textContent;
out.globalPickleLabel = label('mcpCopyPickleTokenBtn');
out.globalCloudLabel = label('mcpCopyCloudTokenBtn');
out.globalAuthBtnLabel = label('mcpCopyAuthBtn');

console.log(JSON.stringify(out));
"""
        )
        out = run_node_json(script)

        self.assertIn("CLAUDE_PEERS_BROKER_AUTH=ohb_pt_peer1", out["cachedCliSnippet"])
        self.assertNotIn("tok123", out["cachedCliSnippet"])
        self.assertEqual(out["cachedAuthBox"], "Bearer ohb_pt_peer1")
        self.assertIn('"Authorization: Bearer ohb_pt_peer1"', out["cachedClaudeSnippet"])
        self.assertNotIn("tok123", out["cachedClaudeSnippet"])

        self.assertIn("CLAUDE_PEERS_BROKER_AUTH=<YOUR_PEER_TOKEN>", out["loadingCliSnippet"])
        self.assertNotIn("tok123", out["loadingCliSnippet"])
        self.assertIn("Replace <YOUR_PEER_TOKEN>", out["loadingCliSnippet"])
        self.assertEqual(out["loadingAuthBox"], "Bearer <YOUR_PEER_TOKEN>")
        self.assertIn("not issued yet", out["loadingNote"])
        self.assertIn("minted only when you press", out["loadingNote"])
        self.assertIn("[Issue & copy bot token]", out["loadingNote"])
        self.assertIn("Bearer <YOUR_PEER_TOKEN>", out["loadingClaudeSnippet"])
        self.assertNotIn("tok123", out["loadingClaudeSnippet"])

        # r2 on-demand issue button: visible only while no token is cached.
        self.assertTrue(out["issueBtnHiddenCached"], "issue button hidden once the token is cached")
        self.assertFalse(out["issueBtnHiddenLoading"], "issue button visible while no token is cached yet")
        self.assertTrue(out["issueBtnHiddenNoAuth"], "issue button hidden on an open hub (no saved token)")
        self.assertTrue(out["issueBtnHiddenGlobal"], "issue button hidden when no peer is bound")

        self.assertIn("CLAUDE_PEERS_BROKER_AUTH=<YOUR_HUB_TOKEN>", out["uncheckedCliSnippet"])
        self.assertNotIn("ohb_pt_peer1", out["uncheckedCliSnippet"])
        self.assertNotIn("tok123", out["uncheckedCliSnippet"])

        self.assertNotIn("CLAUDE_PEERS_BROKER_AUTH=", out["noAuthCliSnippet"])
        self.assertIn("intentionally omitted", out["noAuthCliSnippet"])

        # Global (no peer) context keeps the master token.
        self.assertIn("CLAUDE_PEERS_BROKER_AUTH=tok123", out["globalCliSnippet"])
        self.assertEqual(out["globalAuthBox"], "Bearer tok123")

        # Labels: peer-bound buttons say bot token, global fallback stays hub token.
        self.assertEqual(out["cachedPickleLabel"], ["mcpCopyPickleTokenBtn", "PW 복사 (이 봇 전용 토큰)", "Copy PW (bot token)"])
        self.assertEqual(out["cachedCloudLabel"], ["mcpCopyCloudTokenBtn", "이 봇 전용 토큰 복사", "Copy bot token"])
        self.assertEqual(out["globalPickleLabel"], ["mcpCopyPickleTokenBtn", "PW 복사 (허브 토큰)", "Copy PW (Hub Token)"])
        self.assertEqual(out["globalCloudLabel"], ["mcpCopyCloudTokenBtn", "허브 토큰 복사", "Copy Hub Token"])
        self.assertEqual(out["authBtnLabel"], ["mcpCopyAuthBtn", "이 봇 전용 토큰 복사", "Copy bot token"])
        self.assertEqual(out["globalAuthBtnLabel"], ["mcpCopyAuthBtn", "허브 토큰 복사", "Copy hub token"])


class PeerBoundCopyButtonTest(unittest.TestCase):
    """Peer-bound copy buttons POST /api/peers/:id/tokens and copy only the per-peer token."""

    def test_copy_handlers(self) -> None:
        script = (
            COMMON_MOCKS
            + """
const apiCalls = [];
const copied = [];
const toasts = [];
let apiFail = false;
function api(path, options) {
 apiCalls.push({ path, method: options && options.method, body: options && options.body });
 if (apiFail) return Promise.reject(new Error('409 hub_token_required'));
 // No-method calls are the r2 pre-mint token listing (GET).
 if (!(options && options.method)) return Promise.resolve({ tokens: [] });
 return Promise.resolve({ ok: true, peer_id: 'x', token: 'ohb_pt_peer1' });
}
async function copyPlainText(value) { copied.push(String(value)); return true; }
function showToast(message, kind) { toasts.push([String(message), kind]); }
function ensureMcpTokenLoaded() {}
const handlers = {};
function makeNode(id) {
 return {
  id,
  dataset: {},
  hidden: false,
  textContent: '',
  classList: { contains() { return false; }, add() {}, remove() {} },
  addEventListener(ev, fn) { handlers[id] = handlers[id] || {}; handlers[id][ev] = fn; },
 };
}
const nodes = {};
for (const id of ['mcpCopyUrlBtn','mcpCopyAuthBtn','mcpCopySnippetBtn','mcpCopyPicklePeerIdBtn','mcpCopyPickleTokenBtn','mcpCopyCloudTokenBtn','mcpIssuePeerTokenBtn','svcGuideCopyTokenBtn']) nodes[id] = makeNode(id);
function $(id) { return nodes[id] || null; }
let mcpDialogPeerId = 'p-cli';
let svcGuidePeerId = '';
"""
            + PEER_TOKEN_BLOCK
            + "\n"
            + COPY_HANDLER_BLOCK
            + "\n"
            + SVC_HANDLER_BLOCK
            + """
const out = {};
(async () => {
 await handlers.mcpCopyPickleTokenBtn.click();
 out.firstCopy = copied.slice();
 await handlers.mcpCopyPickleTokenBtn.click();
 out.secondCopy = copied.slice();
 out.apiAfterTwoClicks = apiCalls.filter(c => c && c.method === 'POST').length;
 await handlers.mcpCopyCloudTokenBtn.click();
 out.cloudCopy = copied.slice();
 apiFail = true;
 mcpDialogPeerId = 'p-fail';
 await handlers.mcpCopyPickleTokenBtn.click();
 out.failedCopy = copied.slice();
 out.failedToasts = toasts.slice();
 out.failedApiCount = apiCalls.length;
 apiFail = false;
 mcpDialogPeerId = 'p-cli';
 svcGuidePeerId = 'svc-1';
 await handlers.svcGuideCopyTokenBtn.click();
 out.svcCopy = copied.slice();
 mcpDialogPeerId = '';
 await handlers.mcpCopyPickleTokenBtn.click();
 out.globalCopy = copied.slice();
 // r2: the on-demand issue button mints + copies the per-peer token.
 mcpDialogPeerId = 'p-cli';
 await handlers.mcpIssuePeerTokenBtn.click();
 out.issueBtnCopy = copied.slice();
 out.issueBtnPostCount = apiCalls.filter(c => c && c.method === 'POST' && c.path === '/api/peers/p-cli/tokens').length;
 out.apiCalls = apiCalls;
 console.log(JSON.stringify(out));
})();
"""
        )
        out = run_node_json(script)
        posts = [c for c in out["apiCalls"] if c.get("method") == "POST"]
        gets = [c for c in out["apiCalls"] if not c.get("method")]
        self.assertTrue(posts, "peer-bound copy must POST /api/peers/:id/tokens")
        self.assertTrue(all(c["method"] == "POST" for c in posts))
        self.assertEqual([c["path"] for c in gets], [c["path"] for c in posts], "each copy-mint lists prior tokens (GET) before its POST")
        self.assertEqual(posts[0]["path"], "/api/peers/p-cli/tokens")
        self.assertIn('"label":"dashboard-onboarding"', posts[0]["body"])

        self.assertEqual(out["firstCopy"], ["ohb_pt_peer1"])
        self.assertEqual(out["secondCopy"], ["ohb_pt_peer1", "ohb_pt_peer1"])
        self.assertEqual(out["apiAfterTwoClicks"], 1, "second click reuses the cached token (no extra POST)")
        self.assertEqual(out["cloudCopy"], ["ohb_pt_peer1", "ohb_pt_peer1", "ohb_pt_peer1"])

        # Issuance failure: nothing copied, warning notice, master token never exposed.
        self.assertEqual(out["failedCopy"], out["cloudCopy"])
        self.assertEqual(len(out["failedToasts"]), 1)
        self.assertEqual(out["failedToasts"][0][1], "warn")
        self.assertNotIn("tok123", json.dumps(out["failedToasts"]))
        self.assertEqual(out["svcCopy"][3], "ohb_pt_peer1")
        self.assertEqual([c["path"] for c in posts].count("/api/peers/svc-1/tokens"), 1)

        # Global (no peer bound) context keeps the legacy master-token copy.
        self.assertEqual(out["globalCopy"][4], "tok123")

        # r2 issue button: mints on demand, copies ONLY the per-peer token,
        # reuses the session cache (no extra POST), never the master token.
        self.assertEqual(out["issueBtnCopy"][5], "ohb_pt_peer1")
        self.assertNotIn("tok123", out["issueBtnCopy"][5])
        self.assertEqual(out["issueBtnPostCount"], 1, "issue button click must not mint twice (cache reuse)")


class DialogOpenOnDemandIssuanceTest(unittest.TestCase):
    """r2: opening a peer-bound dialog mints nothing until the operator asks."""

    def test_open_mcp_dialog_mints_nothing(self) -> None:
        script = (
            COMMON_MOCKS
            + """
const apiCalls = [];
function api(path, options) {
 apiCalls.push({ path, method: (options && options.method) || 'GET', body: options && options.body });
 return Promise.resolve({ tokens: [], token: 'ohb_pt_should_not_mint' });
}
const toasts = [];
function showToast(message, kind) { toasts.push([String(message), kind]); }
let mcpRenders = 0, svcRenders = 0;
function renderMcpDialog() { mcpRenders++; }
function renderServiceGuide() { svcRenders++; }
function renderMcpDialogIfOpen() {}
function renderServiceGuideIfOpen() {}
function defaultMcpFormatForPeer() { return 'cli-bot'; }
function status() {}
function peers() {
 return [
  { id: 'p-cli', alias: 'Claude-Code', role: 'claude-code', client_adapter: 'peers' },
  { id: 'svc-1', alias: 'Muse', role: 'muse', service_config: { adapter: 'web', provider: 'muse' } },
 ];
}
const shown = [];
function makeNode(id) {
 return {
  id,
  dataset: {},
  hidden: false,
  open: false,
  checked: true,
  disabled: false,
  textContent: '',
  classList: { contains() { return false; }, add() {}, remove() {}, toggle() {} },
  addEventListener() {},
  showModal() { shown.push(id); },
  setAttribute() {},
  querySelector() { return null; },
  querySelectorAll() { return []; },
 };
}
const nodes = {};
for (const id of ['mcpDialog','svcGuideDialog','svcGuideIncludeToken','openMcpDialogBtn']) nodes[id] = makeNode(id);
function $(id) { return nodes[id] || null; }
let mcpDialogPeerId = '';
let mcpDialogFormat = 'url';
let mcpPcBotSelection = '';
let svcGuidePeerId = '';
"""
            + OPEN_SVC_BLOCK
            + "\n"
            + PEER_TOKEN_BLOCK
            + "\n"
            + OPEN_MCP_BLOCK
            + "\n"
            + """
const out = {};
(async () => {
 openMcpDialog('p-cli');
 await new Promise(resolve => setTimeout(resolve, 5));
 out.apiAfterMcpOpen = apiCalls.slice();
 out.mcpRenders = mcpRenders;
 out.mcpDialogShown = shown.slice();
 out.mcpDialogPeerId = mcpDialogPeerId;
 out.mcpDialogFormat = mcpDialogFormat;
 openServiceGuide('svc-1');
 await new Promise(resolve => setTimeout(resolve, 5));
 out.apiAfterSvcOpen = apiCalls.slice();
 out.svcRenders = svcRenders;
 out.shown = shown;
 out.svcPeerId = svcGuidePeerId;
 out.apiCalls = apiCalls;
 out.toasts = toasts;
 console.log(JSON.stringify(out));
})();
"""
        )
        out = run_node_json(script)
        self.assertEqual(out["apiCalls"], [], "dialog open must trigger 0 /api/peers/:id/tokens requests (GET, DELETE, or POST)")
        self.assertEqual(out["apiAfterMcpOpen"], [])
        self.assertEqual(out["apiAfterSvcOpen"], [])
        self.assertEqual(out["toasts"], [])
        # The dialogs still opened and rendered for the right peers.
        self.assertEqual(out["mcpDialogPeerId"], "p-cli")
        self.assertEqual(out["mcpDialogFormat"], "cli-bot")
        self.assertEqual(out["svcPeerId"], "svc-1")
        self.assertGreaterEqual(out["mcpRenders"], 1)
        self.assertGreaterEqual(out["svcRenders"], 1)
        self.assertEqual(out["shown"], ["mcpDialog", "svcGuideDialog"])
        self.assertNotIn("ohb_pt_should_not_mint", json.dumps(out))


class StaticGateTest(unittest.TestCase):
    """Static PR-4e gates: security, line caps, em dashes, KO/EN parity, docs."""

    def test_no_innerhtml_eval_state_peers(self) -> None:
        for name, src in TOUCHED_JS.items():
            with self.subTest(module=name):
                for forbidden in ("innerHTML", "eval(", "state.peers"):
                    self.assertNotIn(forbidden, src)

    def test_line_caps_and_trailing_newlines(self) -> None:
        for name, src in TOUCHED_JS.items():
            with self.subTest(module=name):
                self.assertTrue(src.endswith("\n"))
                self.assertLess(src.count("\n"), LINE_CAP)

    def test_zero_new_em_dashes(self) -> None:
        for name, src in TOUCHED_JS.items():
            with self.subTest(module=name):
                self.assertLessEqual(src.count("—"), EM_DASH_CAPS[name])
        self.assertLessEqual(DASHBOARD.count("—"), DASHBOARD_EM_DASH_CAP)

    def test_ko_en_label_parity_for_peer_token_labels(self) -> None:
        for ko, en in (
            ("이 봇 전용 토큰 복사", "Copy bot token"),
            ("PW 복사 (이 봇 전용 토큰)", "Copy PW (bot token)"),
            ("이 봇 전용 토큰 만들기·복사", "Issue & copy bot token"),
        ):
            with self.subTest(ko=ko):
                self.assertIn(ko, DASHBOARD)
                self.assertIn(en, DASHBOARD)
        # New user-facing notices exist in both languages.
        self.assertIn("이 봇 전용 토큰 발급에 실패했습니다", DASHBOARD)
        self.assertIn("Failed to issue this bot\\'s dedicated token", DASHBOARD)
        self.assertIn("이 봇 전용 토큰이 없어 복사하지 않았습니다", DASHBOARD)
        self.assertIn("The master hub token is never exposed", DASHBOARD)
        self.assertIn("<YOUR_PEER_TOKEN>", DASHBOARD)
        # r2 on-demand issuance notice exists in both languages.
        self.assertIn("이 봇 전용 토큰은 아직 발급되지 않았습니다", DASHBOARD)
        self.assertIn("버튼을 누를 때만 새로 발급되며", DASHBOARD)
        self.assertIn("not issued yet", DASHBOARD)
        self.assertIn("minted only when you press", DASHBOARD)

    def test_issue_button_markup_is_minimal_and_hidden(self) -> None:
        # Exactly one issue button, hidden by default, outside #mcpUrlOnlyBox.
        self.assertEqual(DASHBOARD.count('id="mcpIssuePeerTokenBtn"'), 1)
        button_html = '<button type="button" id="mcpIssuePeerTokenBtn" class="primary" hidden>'
        self.assertIn(button_html, DASHBOARD)
        mcp_dialog = DASHBOARD[DASHBOARD.index('<dialog id="mcpDialog"'):DASHBOARD.index('<dialog id="tokenDialog"')]
        url_only = mcp_dialog[mcp_dialog.index('<div id="mcpUrlOnlyBox"'):mcp_dialog.index('<div id="mcpPickleVaultBox"')]
        self.assertNotIn('mcpIssuePeerTokenBtn', url_only, "#mcpUrlOnlyBox markup must stay untouched")
        self.assertLess(mcp_dialog.index('id="mcpNoteText"'), mcp_dialog.index('id="mcpIssuePeerTokenBtn"'), "issue button sits right after #mcpNoteText")
        # The copy label of #mcpCopyAuthBtn is untouched (deferred to W4-B).
        self.assertIn('<button type="button" id="mcpCopyAuthBtn"><span class="kub-ico-slot" data-kub-ico="copy"', DASHBOARD)

    def test_dialog_open_functions_never_mint(self) -> None:
        src = TOUCHED_JS["17-inspector-snippets.js"]
        for name, start, end in (
            ("openServiceGuide", "function openServiceGuide", "function applyServicePreset"),
            ("openMcpDialog", "function openMcpDialog", "$('openMcpDialogBtn').addEventListener"),
        ):
            with self.subTest(fn=name):
                block = src[src.index(start):src.index(end, src.index(start))]
                self.assertNotIn("ensurePeerTokenLoaded", block, f"{name} must not mint on open")
                self.assertNotIn("'/tokens'", block, f"{name} must not touch the token endpoint at all")
        # The on-demand issue button click handler mints via the shared helper.
        issue_handler = src[src.index("if ($('mcpIssuePeerTokenBtn')) $('mcpIssuePeerTokenBtn').addEventListener"):]
        self.assertIn("copyPeerBoundToken(mcpDialogPeerId", issue_handler)

    def test_global_hub_token_surfaces_unchanged(self) -> None:
        # Multi-agent host wizard / global surfaces keep the hub-token flow.
        self.assertIn(
            "syncMcpCopyButton('mcpCopyAuthBtn',\n"
            "  boundPeerId ? '이 봇 전용 토큰 복사' : '허브 토큰 복사',\n"
            "  boundPeerId ? 'Copy bot token' : 'Copy hub token');",
            DASHBOARD,
        )
        self.assertIn("setTxt('#installCopyHubToken .kub-lbl', '허브 토큰 복사', 'Copy hub token')", DASHBOARD)
        self.assertIn("PW 복사 (허브 토큰)", DASHBOARD)
        # openHostInstallWizard still loads the master token for host install flows.
        self.assertIn("openHostInstallWizard", DASHBOARD)

    def test_docs_document_per_peer_onboarding_tokens(self) -> None:
        self.assertIn('label: "dashboard-onboarding"', SECURITY_DOC)
        self.assertIn("dashboard-onboarding", SECURITY_DOC)
        self.assertIn("never falls back to the master hub token", SECURITY_DOC)
        self.assertIn("localStorage", SECURITY_DOC)
        # r2: on-demand issuance + never-used token revocation are documented.
        self.assertIn("Issuance is strictly on demand", SECURITY_DOC)
        self.assertIn("0 `POST /api/peers/:id/tokens` requests", SECURITY_DOC)
        self.assertIn("never-used", SECURITY_DOC)
        self.assertIn("DELETE", SECURITY_DOC)

    def test_dashboard_build_is_current(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required for build_dashboard.mjs --check")
        result = subprocess.run(
            [node, "scripts/build_dashboard.mjs", "--check"], cwd=ROOT, capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class Gate3RegressionTest(unittest.TestCase):
    """Regressions found by Gate 3 security audit."""

    def test_missing_peer_row_with_bound_id_never_leaks_master(self) -> None:
        src = TOUCHED_JS["17-inspector-snippets.js"]
        self.assertIn("const boundPeerId = text(mcpDialogPeerId).trim();", src)
        self.assertIn("const peerTokenOverride = boundPeerId", src)
        self.assertIn("const launcherTokenOpt = boundPeerId ? { token: peerTokenOverride } : {};", src)
        # No remaining peer-lookup gate around authVal / peerTokenOverride.
        fn_block = src[src.index("function renderMcpDialog()"):src.index("function renderMcpDialogIfOpen()")]
        self.assertNotIn("const peerTokenOverride = (peer", fn_block)
        self.assertNotIn("const launcherTokenOpt = peer ?", fn_block)

    def test_override_edge_cases_never_fall_back_to_master(self) -> None:
        helpers = extract_js_block("function stripBearerPrefix(", "function buildCliBotAgentSnippet(")
        env_fn = extract_js_block("function hubEnvFileLines(", "function brokerAuthInstallerArg(")
        script = (
            "const text = v => (v == null ? '' : String(v));\n"
            "const cleanSnippetLine = v => text(v).replace(/[\\r\\n]+/g, ' ').trim();\n"
            "const shQuote = s => \"'\" + String(s).replace(/'/g, \"'\\\\''\") + \"'\";\n"
            "const hubBundleCurl = () => 'curl -fsS https://hub.example/api/bundle/install.sh';\n"
            "const location = { origin: 'https://hub.example' };\n"
            "const effectiveMcpToken = () => 'MASTER_SECRET_TOK';\n"
            + helpers + "\n" + env_fn + "\n"
            "const out = {\n"
            "  stripBearerOnly: stripBearerPrefix('Bearer '),\n"
            "  authBearerOnly: hubAuthorizationValue(true, 'Bearer '),\n"
            "  snipEmpty: snippetHubToken(true, ''),\n"
            "  snipSpaces: snippetHubToken(true, '   '),\n"
            "  snipNull: snippetHubToken(true, null),\n"
            "  snipFalsePeer: snippetHubToken(false, 'pt_123'),\n"
            "  snipFalsePeerPh: snippetHubToken(false, '<YOUR_PEER_TOKEN>'),\n"
            "  snipNoOverride: snippetHubToken(true),\n"
            "  launchUndef: buildUnifiedPeersLauncher({ token: undefined }, 'connect'),\n"
            "  launchSpaces: buildUnifiedPeersLauncher({ token: '   ' }, 'connect'),\n"
            "  launchNull: buildUnifiedPeersLauncher({ token: null }, 'connect'),\n"
            "  launchReqWithTok: buildUnifiedPeersLauncher({ requirePeerToken: true, token: 'pt_123' }, 'connect'),\n"
            "  launchReqNoTok: buildUnifiedPeersLauncher({ requirePeerToken: true }, 'connect'),\n"
            "  envUndef: hubEnvFileLines('https://hub.example', 'MASTER_SECRET_TOK', [], { token: undefined }),\n"
            "  envNull: hubEnvFileLines('https://hub.example', 'MASTER_SECRET_TOK', [], { token: null }),\n"
            "  envEmpty: hubEnvFileLines('https://hub.example', 'MASTER_SECRET_TOK', [], { token: '' }),\n"
            "  envPositional: hubEnvFileLines('https://hub.example', 'HUB_DEFAULT'),\n"
            "};\n"
            "console.log(JSON.stringify(out));\n"
        )
        out = run_node_json(script)
        self.assertEqual(out["stripBearerOnly"], "")
        self.assertEqual(out["authBearerOnly"], "")
        self.assertEqual(out["snipEmpty"], "")
        self.assertEqual(out["snipSpaces"], "")
        self.assertEqual(out["snipNull"], "<YOUR_PEER_TOKEN>")
        self.assertEqual(out["snipFalsePeer"], "<YOUR_PEER_TOKEN>")
        self.assertEqual(out["snipFalsePeerPh"], "<YOUR_PEER_TOKEN>")
        self.assertEqual(out["snipNoOverride"], "MASTER_SECRET_TOK")
        for key in ("launchUndef", "launchSpaces", "launchNull", "launchReqWithTok", "launchReqNoTok"):
            self.assertNotIn("MASTER_SECRET_TOK", out[key], msg=key)
        self.assertIn("<YOUR_PEER_TOKEN>", out["launchUndef"])
        self.assertNotIn("CLAUDE_PEERS_BROKER_AUTH=", out["launchSpaces"])
        self.assertIn("<YOUR_PEER_TOKEN>", out["launchNull"])
        self.assertIn("pt_123", out["launchReqWithTok"])
        self.assertIn("<YOUR_PEER_TOKEN>", out["launchReqNoTok"])
        self.assertNotIn("MASTER_SECRET_TOK", "\n".join(out["envUndef"]))
        self.assertNotIn("MASTER_SECRET_TOK", "\n".join(out["envNull"]))
        self.assertNotIn("MASTER_SECRET_TOK", "\n".join(out["envEmpty"]))
        self.assertIn("CLAUDE_PEERS_BROKER_AUTH=HUB_DEFAULT", out["envPositional"])


if __name__ == "__main__":
    unittest.main()
