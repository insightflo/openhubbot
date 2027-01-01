"""Verification suite for Bot Avatar v2 Character Set (Broker static routes,
Web JS parity, same-engine role badges, DOM rendering, provenance, and line caps).
"""

from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
DASHBOARD_PATH = REPO_ROOT / "dashboard.html"
PROVENANCE_PATH = REPO_ROOT / "assets" / "bot-avatars" / "PROVENANCE.md"
TOKEN = "bot-avatar-v2-test-token"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

V2_CHARACTERS = (
    "herdr",
    "grokbot",
    "hermes",
    "muse",
    "claude",
    "openbot",
    "pickle",
)
NON_V2_SLIME_CHARACTERS = (
    "codex",
    "nous",
    "bui",
    "radar",
    "spark",
    "shield",
    "sunbeam",
)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _extract_js_block(html: str, start_marker: str, end_marker: str) -> str:
    start = html.index(start_marker)
    end = html.index(end_marker, start)
    return html[start:end]


def _run_node_json(js_body: str) -> dict:
    node = shutil.which("node")
    if node is None:
        raise unittest.SkipTest("node is required for JS verification tests")
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
        fh.write(js_body)
        fh.flush()
        proc = subprocess.run([node, fh.name], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"Node execution failed (rc={proc.returncode}):\n{proc.stderr}")
    return json.loads(proc.stdout)


class BotAvatarV2AssetsAndWebParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.helpers_js = _extract_js_block(
            cls.html,
            "// --- Bot Character Avatar Pure Helpers ---",
            "// --- End Bot Character Avatar Pure Helpers ---",
        )
        cls.v2_helpers_js = _extract_js_block(
            cls.html,
            "// --- Bot Avatar v2 Character Set & Same-Engine Role Badge Pure Helpers ---",
            "// --- End Bot Avatar v2 Character Set Pure Helpers ---",
        )
        cls.svg_engine_js = _extract_js_block(
            cls.html,
            "// --- Bot Character Avatar Living SVG Slime Engine & Picker Dialog (#botAvatarDialog) ---",
            "function syncKtmRoomAvatarBtn(",
        )
        cls.create_avatar_js = _extract_js_block(
            cls.html,
            "function resolveLivePeerSlimeState(",
            "let botAvPeerId = '';",
        )

    def test_assets_provenance_and_module_line_caps(self) -> None:
        self.assertTrue(PROVENANCE_PATH.exists(), "Missing assets/bot-avatars/PROVENANCE.md")
        prov = PROVENANCE_PATH.read_text(encoding="utf-8")
        self.assertIn("CFBundleIconFile", prov)
        self.assertIn("hermes", prov)
        self.assertIn("hubbot-a.png", prov)
        self.assertIn("NOT itself constitute legal rights clearance", prov)
        self.assertIn("inspired by", prov)

        for name in V2_CHARACTERS:
            for rel in (
                Path("assets/bot-avatars/v2") / f"{name}.png",
                Path("assets/bot-avatars/v2-full") / f"{name}.png",
                Path("apps/mobile/assets/bot-avatars/v2") / f"{name}.png",
                Path("apps/mobile/assets/bot-avatars/v2-full") / f"{name}.png",
            ):
                full = REPO_ROOT / rel
                self.assertTrue(full.exists(), f"Missing asset: {rel}")
                raw = full.read_bytes()
                self.assertTrue(raw.startswith(PNG_MAGIC), f"Invalid PNG magic: {rel}")
                self.assertGreater(len(raw), 1000)

        hubbot_v2 = REPO_ROOT / "assets/bot-avatars/full/hubbot-v2.png"
        self.assertTrue(hubbot_v2.exists())
        self.assertTrue(hubbot_v2.read_bytes().startswith(PNG_MAGIC))

        # Every authored web module must remain < 2,500 lines and clean of banned APIs
        for rel in (
            "web/dashboard/js/05-pure-helpers-b.js",
            "web/dashboard/js/05c-bot-avatar-characters.js",
            "web/dashboard/js/65-ux-r3-r10-b.js",
            "web/dashboard/styles/36-hybrid-bot-ui.css",
        ):
            src = (REPO_ROOT / rel).read_text(encoding="utf-8")
            line_count = len(src.splitlines())
            self.assertLess(line_count, 2500, f"{rel} has {line_count} lines (>= 2500)")
            self.assertTrue(src.endswith("\n"), f"{rel} must end with trailing newline")
            for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "state.peers"):
                self.assertNotIn(banned, src, f"Banned token {banned!r} found in {rel}")

    def test_web_mobile_inference_parity_and_role_badges(self) -> None:
        res = _run_node_json(
            self.helpers_js
            + "\n"
            + self.v2_helpers_js
            + r"""
const parityCases = {
  displayNameMuse: resolveBotAvatar({ id: 'p-1', display_name: '뮤즈1' }),
  agentNameHermes: resolveBotAvatar({ id: 'p-2', agent_name: 'Hermes Researcher' }),
  hermesBeforeHerdr: resolveBotAvatar({ id: 'p-3', alias: 'hermes 리드' }),
  nousBeforeMuse: resolveBotAvatar({ id: 'p-4', alias: 'nous muse' }),
  claudeAlias: resolveBotAvatar({ id: 'p-5', alias: 'Claude Code' }),
  grokAlias: resolveBotAvatar({ id: 'p-6', alias: 'GrokBot' }),
  pickleOptIn: resolveBotAvatar({ id: 'p-7', alias: '피클' }),
  personalCustomKept: resolveBotAvatar({ id: 'maradot', alias: '마닷', avatar_character: 'spark', avatar_color: 'rose' }),
  neutralHashFallback: resolveBotAvatar({ id: 'neutral-x1', alias: 'Neutral', role: 'peer' }),
  neutralHashCode: botAvatarHash('neutral-x1'),
  kindOpenbot: resolveBotAvatar({ id: 'ob-host-99', alias: 'HostNode', kind: 'openbot' }),
};

const badges = {
  peersLead: resolveBotRoleBadge({ id: 'herdr-peers', alias: 'peers 리드', role: 'herdr' }),
  peersTeamLead: resolveBotRoleBadge({ id: 'herdr-team', alias: 'peers-team 리드', role: 'herdr' }),
  paperworkLead: resolveBotRoleBadge({ id: 'herdr-pw', alias: 'paperwork 리드', role: 'herdr' }),
  muse1: resolveBotRoleBadge({ id: 'm1', alias: '뮤즈1' }),
  muse2: resolveBotRoleBadge({ id: 'm2', alias: '뮤즈2' }),
  hermesDefault: resolveBotRoleBadge({ id: 'hermes-a1-default', alias: 'Hermes' }),
  hermesResearcher: resolveBotRoleBadge({ id: 'hermes-a1-researcher', alias: 'Hermes' }),
  singleBot: resolveBotRoleBadge({ id: 'grok-main', alias: 'GrokBot' }),
};

const urls = {
  herdrFaceSm: getBotAvatarV2ImageUrl('herdr', { size: 'sm' }),
  herdrFaceMd: getBotAvatarV2ImageUrl('herdr', { size: 'md' }),
  herdrFullXl: getBotAvatarV2ImageUrl('herdr', { size: 'xl' }),
  herdrFullPx64: getBotAvatarV2ImageUrl('herdr', { px: 64 }),
  codexNotV2: getBotAvatarV2ImageUrl('codex', { size: 'md' }),
};

console.log(JSON.stringify({ parityCases, badges, urls }));
"""
        )
        pc = res["parityCases"]
        self.assertEqual(pc["displayNameMuse"]["character"], "muse")
        self.assertEqual(pc["agentNameHermes"]["character"], "hermes")
        self.assertEqual(pc["hermesBeforeHerdr"]["character"], "hermes")
        self.assertEqual(pc["nousBeforeMuse"]["character"], "nous")
        self.assertEqual(pc["claudeAlias"]["character"], "claude")
        self.assertEqual(pc["grokAlias"]["character"], "grokbot")
        self.assertEqual(pc["pickleOptIn"]["character"], "pickle")
        self.assertEqual(pc["personalCustomKept"]["character"], "spark")
        self.assertTrue(pc["personalCustomKept"]["isCustom"])
        self.assertEqual(pc["personalCustomKept"]["matchSource"], "custom")
        self.assertTrue(pc["displayNameMuse"]["matchedByFamily"])
        self.assertEqual(pc["displayNameMuse"]["matchSource"], "explicit_family")
        self.assertEqual(pc["kindOpenbot"]["character"], "openbot")
        self.assertTrue(pc["kindOpenbot"]["matchedByFamily"])
        self.assertEqual(pc["kindOpenbot"]["matchSource"], "explicit_family")
        # Concrete Maradot counterexample: FNV-1a('neutral-x1') == 3948611596 -> 'hermes',
        # MUST record matchedByFamily=False / matchSource='hash_fallback'
        self.assertEqual(pc["neutralHashCode"], 3948611596)
        self.assertEqual(pc["neutralHashFallback"]["character"], "hermes")
        self.assertFalse(pc["neutralHashFallback"]["matchedByFamily"])
        self.assertEqual(pc["neutralHashFallback"]["matchSource"], "hash_fallback")

        self.assertEqual(
            res["badges"],
            {
                "peersLead": "P",
                "peersTeamLead": "T",
                "paperworkLead": "W",
                "muse1": "1",
                "muse2": "2",
                "hermesDefault": "D",
                "hermesResearcher": "R",
                "singleBot": "",
            },
        )
        self.assertEqual(
            res["urls"],
            {
                "herdrFaceSm": "/assets/bot-avatars/v2/herdr.png",
                "herdrFaceMd": "/assets/bot-avatars/v2/herdr.png",
                "herdrFullXl": "/assets/bot-avatars/v2-full/herdr.png",
                "herdrFullPx64": "/assets/bot-avatars/v2-full/herdr.png",
                "codexNotV2": "",
            },
        )

    def test_create_bot_avatar_el_v2_dom_fallback_offline_and_hubbot_preservation(self) -> None:
        res = _run_node_json(
            r"""
const NS = 'http://www.w3.org/2000/svg';
let theme = 'dark';
const text = v => (v == null ? '' : String(v));
function makeNode(ns, tag) {
  const n = {
    ns,
    tag,
    className: '',
    dataset: {},
    attrs: {},
    styleMap: {},
    children: [],
    listeners: {},
    isConnected: true,
    classList: {
      add(...cls) {
        const set = new Set(n.className.split(/\s+/).filter(Boolean));
        for (const c of cls) set.add(c);
        n.className = Array.from(set).join(' ');
      },
    },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    addEventListener(ev, fn) { this.listeners[ev] = fn; },
    append(...nodes) { for (const x of nodes) if (x) this.children.push(x); },
    style: {
      setProperty(k, v) { this._owner.styleMap[k] = String(v); },
    },
  };
  n.style._owner = n;
  return n;
}
const document = {
  createElementNS(ns, tag) { return makeNode(ns, tag); },
  createElement(tag) { return makeNode('html', tag); },
};
function el(tag, className, content) {
  const n = document.createElement(tag);
  if (className) n.className = className;
  if (content != null) n.textContent = text(content);
  return n;
}
function svg(tag, attrs = {}, content) {
  const n = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, text(v));
  if (content != null) n.textContent = text(content);
  return n;
}
"""
            + self.helpers_js
            + "\n"
            + self.v2_helpers_js
            + "\n"
            + self.svg_engine_js
            + "\n"
            + self.create_avatar_js
            + r"""
const peersLeadMd = createBotAvatarEl({ id: 'herdr-peers', alias: 'peers 리드', role: 'herdr', status: 'online' }, 'md');
const peersLeadSm = createBotAvatarEl({ id: 'herdr-peers', alias: 'peers 리드', role: 'herdr', status: 'online' }, 'sm');
const grokXl = createBotAvatarEl({ id: 'grok-1', alias: 'GrokBot', status: 'online' }, 'xl');
const museOffline = createBotAvatarEl({ id: 'm1', alias: '뮤즈1', status: 'offline' }, 'md');
const codexSlime = createBotAvatarEl({ id: 'cx1', alias: 'Codex', status: 'online' }, 'md');
const hubbotA = createBotAvatarEl({ id: 'hubbot', alias: '허브봇', kind: 'hubbot', status: 'online' }, 'md');

// P1 Rule A: Real A1 explicit customizations MUST stay legacy Slime honoring exact shape & color!
const a1HermesCustom = createBotAvatarEl({
  id: 'hermes-a1', alias: 'Hermes-A1', role: 'hermes', status: 'online',
  avatar_character: 'hermes', avatar_shape: 'hex', avatar_color: 'rose',
}, 'md');
const a1OpenbotCustom = createBotAvatarEl({
  id: 'openbot-mac-sys', alias: 'OpenBot-Mac-시스', role: 'openbot', status: 'online',
  avatar_character: 'openbot', avatar_shape: '', avatar_color: 'indigo',
}, 'md');
const a1PipiCustom = createBotAvatarEl({
  id: 'pipi-1', alias: 'PiPi', role: 'pickle', status: 'online',
  avatar_character: 'pickle', avatar_shape: 'squircle', avatar_color: 'indigo',
}, 'md');

// P1 Rule B: Unselected personal peers (role in {pickle,bui,personal,human} or kind in {personal,human}) MUST NOT auto-switch to v2!
const personalMaradot = createBotAvatarEl({
  id: 'bik4i087', alias: '마닷', role: 'pickle', status: 'online',
  avatar_character: '', avatar_shape: '', avatar_color: '',
}, 'md');
const personalBuiRolePickle = createBotAvatarEl({
  id: '2wkjwl4q', alias: '부이', role: 'pickle', status: 'online',
  avatar_character: '', avatar_shape: '', avatar_color: '',
}, 'md');
const personalBuiRoleBui = createBotAvatarEl({
  id: '2wkjwl4q', alias: '부이', role: 'bui', status: 'online',
  avatar_character: '', avatar_shape: '', avatar_color: '',
}, 'md');
const personalBuiUpperHermesAlias = createBotAvatarEl({
  id: 'bui-h1', alias: 'Hermes 부이', role: 'BUI', status: 'online',
}, 'md');
const personalKindHermesAlias = createBotAvatarEl({
  id: 'pers-1', alias: 'Hermes Personal', kind: 'personal', role: 'peer', status: 'online',
}, 'md');
const personalRolePersonalClaudeAlias = createBotAvatarEl({
  id: 'pers-2', alias: 'Claude Personal', role: 'Personal', status: 'online',
}, 'md');
const personalKindUpperOptIn = createBotAvatarEl({
  id: 'pers-3', alias: 'Claude Personal', kind: 'PERSONAL', status: 'online',
  avatar_character: 'v2-claude', avatar_shape: 'squircle', avatar_color: 'amber',
}, 'md');
const personalBuiOptIn = createBotAvatarEl({
  id: '2wkjwl4q', alias: '부이', role: 'bui', status: 'online',
  avatar_character: 'v2-pickle', avatar_shape: 'circle', avatar_color: 'mint',
}, 'md');

// P1 Provenance: Unknown hash-fallback peer whose FNV-1a hashes to 'hermes' MUST stay legacy Slime!
const neutralHashFallbackPeer = { id: 'neutral-x1', alias: 'Neutral', role: 'peer', status: 'online' };
const neutralHashFallback = createBotAvatarEl(neutralHashFallbackPeer, 'md');
const neutralHashFallbackOptIn = createBotAvatarEl(
  Object.assign({}, neutralHashFallbackPeer, { avatar_character: 'v2-hermes', avatar_shape: 'circle', avatar_color: 'ocean' }),
  'md'
);

// Sweep 60 arbitrary unknown peer IDs — NONE may ever auto-promote to v2 via hash fallback!
const unknownSweepAutoV2 = [];
for (let i = 0; i < 60; i++) {
  const up = { id: 'unknown-peer-' + i, alias: 'Peer ' + i, role: 'peer', status: 'online' };
  const ur = resolveBotAvatar(up);
  if (resolveBotAvatarV2RenderPlan(up, ur) !== null) unknownSweepAutoV2.push(up.id);
}

// All 6 recognized service families auto-promote to v2 when uncustomized
const allSixAutoV2 = {};
for (const [k, p] of [
  ['herdr', { id: 'auto-herdr', alias: 'Herdr', role: 'herdr', status: 'online' }],
  ['grokbot', { id: 'auto-grok', alias: 'GrokBot', role: 'grokbot', status: 'online' }],
  ['hermes', { id: 'auto-hermes', alias: 'Hermes', role: 'hermes', status: 'online' }],
  ['muse', { id: 'auto-muse', alias: 'Muse', role: 'muse', status: 'online' }],
  ['claude', { id: 'auto-claude', alias: 'Claude', role: 'claude', status: 'online' }],
  ['openbot', { id: 'auto-openbot', alias: 'OpenBot', role: 'openbot', status: 'online' }],
]) {
  const r = resolveBotAvatar(p);
  const plan = resolveBotAvatarV2RenderPlan(p, r);
  allSixAutoV2[k] = {
    matchedByFamily: r.matchedByFamily,
    matchSource: r.matchSource,
    isV2: Boolean(plan),
    assetKey: plan ? plan.assetKey : '',
  };
}

// Guard check on direct resolveBotAvatarV2RenderPlan calls with human role/kind or missing provenance
const directGuards = {
  humanRole: resolveBotAvatarV2RenderPlan({ id: 'h1', role: 'Human' }, { character: 'hermes', isCustom: false, matchedByFamily: true }),
  humanKind: resolveBotAvatarV2RenderPlan({ id: 'h2', kind: 'HUMAN' }, { character: 'claude', isCustom: false, matchedByFamily: true }),
  missingProvenance: resolveBotAvatarV2RenderPlan({ id: 'x1', role: 'peer' }, { character: 'hermes', isCustom: false }),
};

// P1 Rule D: Explicit v2-pickle opt-in renders v2 Dot portrait AND honors explicit shape & color in V2Frame!
const optInV2PickleHexRose = createBotAvatarEl({
  id: 'bik4i087', alias: '마닷', role: 'pickle', status: 'online',
  avatar_character: 'v2-pickle', avatar_shape: 'hex', avatar_color: 'rose',
}, 'md');
const optInV2PickleBadgeIndigo = createBotAvatarEl({
  id: 'bik4i087', alias: '마닷', role: 'pickle', status: 'online',
  avatar_character: 'v2-pickle', avatar_shape: 'badge', avatar_color: 'indigo',
}, 'xl');

// Picker payload round-trip checks
const payloadV2OptIn = buildBotAvatarPayload({ character: 'v2-pickle', shape: 'hex', color: 'rose' });
const payloadLegacy = buildBotAvatarPayload({ character: 'hermes', shape: 'hex', color: 'rose' });

function findDescendant(node, pred) {
  if (!node) return null;
  if (pred(node)) return node;
  for (const ch of (node.children || [])) {
    const hit = findDescendant(ch, pred);
    if (hit) return hit;
  }
  return null;
}

function summarize(node) {
  const first = node.children[0];
  const img = findDescendant(node, c => c.tag === 'img');
  const badge = findDescendant(node, c => (c.className || '').includes('bot-av-role-badge'));
  const svgEl = findDescendant(node, c => c.tag === 'svg' && (c.attrs['class'] || '').includes('slime-svg'));
  const rimSvg = findDescendant(node, c => c.tag === 'svg' && (c.attrs['class'] || '').includes('bot-av-v2-rim-svg'));
  return {
    wrapClass: node.className,
    v2Attr: node.dataset.botAvatarV2 || '',
    firstClass: first ? first.className : '',
    v2Styled: first ? (first.dataset.v2Styled || '') : '',
    v2Shape: first ? (first.dataset.v2Shape || '') : '',
    v2Color: first ? (first.dataset.v2Color || '') : '',
    imgSrc: img ? img.src : '',
    badgeText: badge ? badge.textContent : '',
    hasSvg: Boolean(svgEl),
    hasRimSvg: Boolean(rimSvg),
    slimeChar: svgEl ? svgEl.attrs['data-slime-char'] : '',
    slimeShape: svgEl ? svgEl.attrs['data-slime-shape'] : '',
    slimeColor: svgEl ? svgEl.attrs['data-slime-color'] : '',
  };
}

console.log(JSON.stringify({
  peersLeadMd: summarize(peersLeadMd),
  peersLeadSm: summarize(peersLeadSm),
  grokXl: summarize(grokXl),
  museOffline: summarize(museOffline),
  codexSlime: summarize(codexSlime),
  hubbotA: summarize(hubbotA),
  a1HermesCustom: summarize(a1HermesCustom),
  a1OpenbotCustom: summarize(a1OpenbotCustom),
  a1PipiCustom: summarize(a1PipiCustom),
  personalMaradot: summarize(personalMaradot),
  personalBuiRolePickle: summarize(personalBuiRolePickle),
  personalBuiRoleBui: summarize(personalBuiRoleBui),
  personalBuiUpperHermesAlias: summarize(personalBuiUpperHermesAlias),
  personalKindHermesAlias: summarize(personalKindHermesAlias),
  personalRolePersonalClaudeAlias: summarize(personalRolePersonalClaudeAlias),
  personalKindUpperOptIn: summarize(personalKindUpperOptIn),
  personalBuiOptIn: summarize(personalBuiOptIn),
  neutralHashFallback: summarize(neutralHashFallback),
  neutralHashFallbackOptIn: summarize(neutralHashFallbackOptIn),
  unknownSweepAutoV2,
  allSixAutoV2,
  directGuards,
  optInV2PickleHexRose: summarize(optInV2PickleHexRose),
  optInV2PickleBadgeIndigo: summarize(optInV2PickleBadgeIndigo),
  payloadV2OptIn,
  payloadLegacy,
}));
"""
        )
        self.assertEqual(res["peersLeadMd"]["imgSrc"], "/assets/bot-avatars/v2/herdr.png")
        self.assertEqual(res["peersLeadMd"]["badgeText"], "P")
        self.assertEqual(res["peersLeadMd"]["v2Styled"], "")
        self.assertEqual(res["peersLeadSm"]["imgSrc"], "/assets/bot-avatars/v2/herdr.png")
        self.assertEqual(res["peersLeadSm"]["badgeText"], "")
        self.assertEqual(res["grokXl"]["imgSrc"], "/assets/bot-avatars/v2-full/grokbot.png")
        self.assertEqual(res["grokXl"]["v2Attr"], "full")
        self.assertIn("is-offline", res["museOffline"]["firstClass"])
        self.assertEqual(res["museOffline"]["imgSrc"], "/assets/bot-avatars/v2/muse.png")
        self.assertEqual(res["museOffline"]["badgeText"], "1")
        self.assertTrue(res["codexSlime"]["hasSvg"])
        self.assertEqual(res["codexSlime"]["imgSrc"], "")
        self.assertEqual(res["hubbotA"]["imgSrc"], "/assets/bot-avatars/hubbot-a.png?v=2")

        # P1 Rule A: All 3 real A1 custom fixtures stay legacy Slime with exact saved shape & color
        self.assertTrue(res["a1HermesCustom"]["hasSvg"])
        self.assertEqual(res["a1HermesCustom"]["imgSrc"], "")
        self.assertEqual(res["a1HermesCustom"]["slimeChar"], "hermes")
        self.assertEqual(res["a1HermesCustom"]["slimeShape"], "hex")
        self.assertEqual(res["a1HermesCustom"]["slimeColor"], "rose")

        self.assertTrue(res["a1OpenbotCustom"]["hasSvg"])
        self.assertEqual(res["a1OpenbotCustom"]["imgSrc"], "")
        self.assertEqual(res["a1OpenbotCustom"]["slimeChar"], "openbot")
        self.assertEqual(res["a1OpenbotCustom"]["slimeShape"], "circle")
        self.assertEqual(res["a1OpenbotCustom"]["slimeColor"], "indigo")

        self.assertTrue(res["a1PipiCustom"]["hasSvg"])
        self.assertEqual(res["a1PipiCustom"]["imgSrc"], "")
        self.assertEqual(res["a1PipiCustom"]["slimeChar"], "pickle")
        self.assertEqual(res["a1PipiCustom"]["slimeShape"], "squircle")
        self.assertEqual(res["a1PipiCustom"]["slimeColor"], "indigo")

        # P1 Rule B: Personal unselected peers (role=pickle/bui/personal/human, kind=personal/human) stay legacy Slime
        self.assertTrue(res["personalMaradot"]["hasSvg"])
        self.assertEqual(res["personalMaradot"]["imgSrc"], "")
        self.assertEqual(res["personalMaradot"]["slimeChar"], "pickle")

        self.assertTrue(res["personalBuiRolePickle"]["hasSvg"])
        self.assertEqual(res["personalBuiRolePickle"]["imgSrc"], "")
        self.assertEqual(res["personalBuiRolePickle"]["slimeChar"], "bui")

        self.assertTrue(res["personalBuiRoleBui"]["hasSvg"])
        self.assertEqual(res["personalBuiRoleBui"]["imgSrc"], "")
        self.assertEqual(res["personalBuiRoleBui"]["slimeChar"], "bui")

        self.assertTrue(res["personalBuiUpperHermesAlias"]["hasSvg"])
        self.assertEqual(res["personalBuiUpperHermesAlias"]["imgSrc"], "")

        self.assertTrue(res["personalKindHermesAlias"]["hasSvg"])
        self.assertEqual(res["personalKindHermesAlias"]["imgSrc"], "")
        self.assertEqual(res["personalKindHermesAlias"]["slimeChar"], "hermes")

        self.assertTrue(res["personalRolePersonalClaudeAlias"]["hasSvg"])
        self.assertEqual(res["personalRolePersonalClaudeAlias"]["imgSrc"], "")
        self.assertEqual(res["personalRolePersonalClaudeAlias"]["slimeChar"], "claude")

        # Explicit v2-* opt-in still works on personal peers (role=bui, kind=PERSONAL)
        self.assertEqual(res["personalKindUpperOptIn"]["imgSrc"], "/assets/bot-avatars/v2/claude.png")
        self.assertEqual(res["personalKindUpperOptIn"]["v2Styled"], "true")
        self.assertEqual(res["personalKindUpperOptIn"]["v2Shape"], "squircle")
        self.assertEqual(res["personalKindUpperOptIn"]["v2Color"], "amber")

        self.assertEqual(res["personalBuiOptIn"]["imgSrc"], "/assets/bot-avatars/v2/pickle.png")
        self.assertEqual(res["personalBuiOptIn"]["v2Styled"], "true")
        self.assertEqual(res["personalBuiOptIn"]["v2Shape"], "circle")
        self.assertEqual(res["personalBuiOptIn"]["v2Color"], "mint")

        # P1 Provenance: neutral-x1 hashes to 'hermes' via FNV-1a, MUST stay legacy Slime (NOT Nous Girl!)
        self.assertTrue(res["neutralHashFallback"]["hasSvg"])
        self.assertEqual(res["neutralHashFallback"]["imgSrc"], "")
        self.assertEqual(res["neutralHashFallback"]["slimeChar"], "hermes")
        self.assertEqual(res["unknownSweepAutoV2"], [])

        # Explicit v2-* opt-in works even on neutral-x1
        self.assertEqual(res["neutralHashFallbackOptIn"]["imgSrc"], "/assets/bot-avatars/v2/hermes.png")
        self.assertEqual(res["neutralHashFallbackOptIn"]["v2Styled"], "true")
        self.assertEqual(res["neutralHashFallbackOptIn"]["v2Shape"], "circle")
        self.assertEqual(res["neutralHashFallbackOptIn"]["v2Color"], "ocean")

        # All 6 recognized service families auto-promote to v2
        for fam in ("herdr", "grokbot", "hermes", "muse", "claude", "openbot"):
            self.assertTrue(res["allSixAutoV2"][fam]["matchedByFamily"], fam)
            self.assertEqual(res["allSixAutoV2"][fam]["matchSource"], "explicit_family", fam)
            self.assertTrue(res["allSixAutoV2"][fam]["isV2"], fam)
            self.assertEqual(res["allSixAutoV2"][fam]["assetKey"], fam, fam)

        self.assertIsNone(res["directGuards"]["humanRole"])
        self.assertIsNone(res["directGuards"]["humanKind"])
        self.assertIsNone(res["directGuards"]["missingProvenance"])

        # P1 Rule D: Explicit v2-pickle opt-in renders v2 Dot AND honors explicit shape & color
        self.assertEqual(res["optInV2PickleHexRose"]["imgSrc"], "/assets/bot-avatars/v2/pickle.png")
        self.assertEqual(res["optInV2PickleHexRose"]["v2Styled"], "true")
        self.assertEqual(res["optInV2PickleHexRose"]["v2Shape"], "hex")
        self.assertEqual(res["optInV2PickleHexRose"]["v2Color"], "rose")
        self.assertTrue(res["optInV2PickleHexRose"]["hasRimSvg"])

        self.assertEqual(res["optInV2PickleBadgeIndigo"]["imgSrc"], "/assets/bot-avatars/v2-full/pickle.png")
        self.assertEqual(res["optInV2PickleBadgeIndigo"]["v2Styled"], "true")
        self.assertEqual(res["optInV2PickleBadgeIndigo"]["v2Shape"], "badge")
        self.assertEqual(res["optInV2PickleBadgeIndigo"]["v2Color"], "indigo")
        self.assertTrue(res["optInV2PickleBadgeIndigo"]["hasRimSvg"])

        # Picker payloads round-trip cleanly for both v2-* and legacy
        self.assertEqual(res["payloadV2OptIn"], {"character": "v2-pickle", "shape": "hex", "color": "rose"})
        self.assertEqual(res["payloadLegacy"], {"character": "hermes", "shape": "hex", "color": "rose"})


class BotAvatarV2BrokerStaticRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.bun = shutil.which("bun")
        if not self.bun:
            self.skipTest("bun is required for live broker tests")
        self.tmp = tempfile.TemporaryDirectory(prefix="peers-avatar-v2-")
        self.db_path = Path(self.tmp.name) / "broker.db"
        self.port = _free_port()
        self.proc: subprocess.Popen[str] | None = None
        env = os.environ.copy()
        env.update(
            {
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_PORT": str(self.port),
                "CLAUDE_PEERS_DB": str(self.db_path),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                "CLAUDE_PEERS_REMOTE_HUB": "1",
            }
        )
        self.proc = subprocess.Popen(
            [self.bun, str(BROKER_PATH)],
            cwd=str(REPO_ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.time() + 10.0
        while time.time() < deadline:
            try:
                status, _, _ = self._raw("GET", "/health")
                if status == 200:
                    return
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("Broker failed to start")

    def tearDown(self) -> None:
        if self.proc is not None:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=3)
            if self.proc.stdout:
                self.proc.stdout.close()
            if self.proc.stderr:
                self.proc.stderr.close()
        self.tmp.cleanup()

    def _raw(self, method: str, path: str, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5.0)
        try:
            conn.request(method, path, headers=headers or {})
            resp = conn.getresponse()
            body = resp.read()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
        finally:
            conn.close()

    def test_v2_and_v2_full_static_serving_and_traversal_rejection(self) -> None:
        for variant in ("v2", "v2-full"):
            for name in V2_CHARACTERS:
                with self.subTest(variant=variant, character=name):
                    status, headers, body = self._raw("GET", f"/assets/bot-avatars/{variant}/{name}.png")
                    self.assertEqual(status, 200)
                    self.assertEqual(headers.get("content-type"), "image/png")
                    self.assertIn("immutable", headers.get("cache-control", ""))
                    self.assertTrue(body.startswith(PNG_MAGIC))
                    self.assertGreater(len(body), 1000)

        # Optional full/hubbot-v2.png served while hubbot-a.png stays intact
        s_hv2, h_hv2, b_hv2 = self._raw("GET", "/assets/bot-avatars/full/hubbot-v2.png")
        self.assertEqual(s_hv2, 200)
        self.assertEqual(h_hv2.get("content-type"), "image/png")
        self.assertTrue(b_hv2.startswith(PNG_MAGIC))

        s_ha, _, b_ha = self._raw("GET", "/assets/bot-avatars/hubbot-a.png")
        self.assertEqual(s_ha, 200)
        self.assertTrue(b_ha.startswith(PNG_MAGIC))
        self.assertNotEqual(b_ha, b_hv2)

        bad_paths = (
            "/assets/bot-avatars/v2/unknown.png",
            "/assets/bot-avatars/v2/codex.png",
            "/assets/bot-avatars/v2/MUSE.png",
            "/assets/bot-avatars/v2/muse.svg",
            "/assets/bot-avatars/v2-full/spark.png",
            "/assets/bot-avatars/full/other.png",
            "/assets/bot-avatars/v2/..%2Fhubbot-a.png",
            "/assets/bot-avatars/v2-full/%2e%2e%2f..%2fpackage.json",
            "/assets/bot-avatars/v2/sub/muse.png",
        )
        for bad in bad_paths:
            with self.subTest(bad_path=bad):
                st_unauth, _, _ = self._raw("GET", bad)
                self.assertIn(st_unauth, (400, 404))
                st_auth, _, _ = self._raw("GET", bad, headers={"Authorization": f"Bearer {TOKEN}"})
                self.assertIn(st_auth, (400, 404))

        st_dotdot, _, b_dotdot = self._raw("GET", "/assets/bot-avatars/v2/../../../etc/passwd")
        self.assertIn(st_dotdot, (400, 401, 404))
        self.assertNotIn(b"root:", b_dotdot)

        # v2-*.png at root must 404 (served under v2/<base>.png & v2-full/<base>.png only)
        st_root_v2, _, _ = self._raw("GET", "/assets/bot-avatars/v2-pickle.png")
        self.assertEqual(st_root_v2, 404)

    def test_broker_accepts_explicit_v2_optin_characters_via_avatar_api(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5.0)
        try:
            reg_body = json.dumps({
                "pid": 4242,
                "cwd": "/tmp",
                "summary": "v2 optin test",
                "logical_name": "Maradot",
                "role": "pickle",
                "bridge_mode": "cloud",
            })
            conn.request(
                "POST",
                "/register",
                body=reg_body,
                headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
            )
            reg_resp = conn.getresponse()
            reg = json.loads(reg_resp.read().decode("utf-8"))
            self.assertEqual(reg_resp.status, 200)
            peer_id = reg["id"]

            for name in V2_CHARACTERS:
                opt_in = f"v2-{name}"
                with self.subTest(opt_in=opt_in):
                    payload = json.dumps({"character": opt_in, "shape": "hex", "color": "rose"})
                    conn.request(
                        "POST",
                        f"/api/peers/{peer_id}/avatar",
                        body=payload,
                        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
                    )
                    resp = conn.getresponse()
                    parsed = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(parsed["avatar_character"], opt_in)
                    self.assertEqual(parsed["avatar_shape"], "hex")
                    self.assertEqual(parsed["avatar_color"], "rose")
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
