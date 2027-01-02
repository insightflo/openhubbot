"""Verification suite for Bot Avatar v2 Character Set (Broker static routes,
Web JS parity, same-engine role badges, DOM rendering, provenance, and line caps).
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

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
        self.assertIn("OpenHubBot-slime-v7-approved-20270102.png", prov)
        self.assertIn("6d68e99eddca30351889476b79776e777f325f035b7af26bac6e9b9a3c90ea0d", prov)
        self.assertIn("ZERO external", prov)

        for name in V2_CHARACTERS:
            for variant in ("v2", "v2-full"):
                web_path = REPO_ROOT / "assets" / "bot-avatars" / variant / f"{name}.png"
                mob_path = REPO_ROOT / "apps" / "mobile" / "assets" / "bot-avatars" / variant / f"{name}.png"
                self.assertTrue(web_path.exists(), f"Missing web asset: {web_path}")
                self.assertTrue(mob_path.exists(), f"Missing mobile asset: {mob_path}")
                web_raw = web_path.read_bytes()
                mob_raw = mob_path.read_bytes()
                self.assertTrue(web_raw.startswith(PNG_MAGIC), f"Invalid PNG magic: {web_path}")
                self.assertGreater(len(web_raw), 1000)
                self.assertEqual(web_raw, mob_raw, f"Web/Mobile byte mismatch for {variant}/{name}.png")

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


def _avatar_v2_shots_dir() -> Path:
    explicit = os.environ.get("AVATAR_V2_SHOTS_DIR", "").strip()
    if explicit:
        return Path(explicit)
    return Path("/tmp/ui-shots/avatar-v2")


def _extract_dashboard_style(html: str) -> str:
    match = re.search(r"<style[^>]*>(.*?)</style>", html, re.S)
    if not match:
        raise AssertionError("Could not find <style> block in dashboard.html")
    return match.group(1)


def _build_web_compare_panel_html(
    theme_name: str,
    dashboard_css: str,
    helpers_js: str,
    v2_helpers_js: str,
    svg_engine_js: str,
    create_avatar_js: str,
) -> str:
    is_dark = theme_name == "dark"
    page_bg = "#0B101A" if is_dark else "#FFFFFF"
    card_bg = "#121A28" if is_dark else "#F8FAFC"
    border_col = "#263348" if is_dark else "#E2E8F0"
    fg_col = "#E6EDF7" if is_dark else "#0F172A"
    muted_col = "#94A3B8" if is_dark else "#475569"
    title_text = (
        "Web Bot Avatar v2 (P1+P2) — Dark: Tight Crop, Clean 76px Soles, Styled Opt-In & Preserved A1 Customs"
        if is_dark
        else "Web Bot Avatar v2 (P1+P2) — Light: Tight Crop, Clean 76px Soles, Styled Opt-In & Preserved A1 Customs"
    )
    js_bundle = "\n".join((helpers_js, v2_helpers_js, svg_engine_js, create_avatar_js)).replace("</script>", "<\\/script>")
    return f"""<!doctype html>
<html lang="ko" data-theme="{theme_name}">
<head>
<meta charset="utf-8">
<style>
{dashboard_css}
</style>
<style>
html, body {{
  height: auto !important;
  min-height: 0 !important;
  overflow: visible !important;
  margin: 0 !important;
  padding: 0 !important;
  background: {page_bg} !important;
  color: {fg_col} !important;
  font-family: "Noto Sans CJK KR", "Noto Sans KR", "Apple SD Gothic Neo", system-ui, -apple-system, sans-serif !important;
}}
*, *::before, *::after {{
  animation-duration: 0.001ms !important;
  animation-iteration-count: 1 !important;
  transition: none !important;
}}
.cmp-board {{
  display: inline-flex;
  flex-direction: column;
  gap: 12px;
  padding: 20px 24px;
  background: {page_bg};
  box-sizing: border-box;
}}
.cmp-title {{
  font-size: 13.5px;
  font-weight: 700;
  color: {fg_col};
  margin: 0 0 2px;
}}
.cmp-row {{
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: nowrap;
}}
.cmp-label {{
  width: 96px;
  flex-shrink: 0;
  font-size: 11px;
  line-height: 1.3;
  color: {muted_col};
  white-space: pre-line;
}}
.cmp-dot-wrap {{
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}}
.cmp-status-dot {{
  position: absolute;
  right: -1px;
  bottom: -1px;
  border-radius: 50%;
  background: #10B981;
  border: 1.5px solid {page_bg};
  box-sizing: border-box;
  z-index: 3;
}}
.cmp-card {{
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  border-radius: 10px;
  background: {card_bg};
  border: 1px solid {border_col};
}}
.cmp-card .cmp-status-dot {{
  border-color: {card_bg};
}}
.cmp-card-title {{
  font-size: 12px;
  font-weight: 700;
  color: {fg_col};
  line-height: 1.25;
}}
.cmp-card-sub {{
  font-size: 10px;
  color: {muted_col};
  line-height: 1.25;
}}
.cmp-col-item {{
  display: inline-flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}}
.cmp-caption {{
  font-size: 9.5px;
  line-height: 1.25;
  color: {muted_col};
  text-align: center;
  white-space: pre-line;
}}
</style>
</head>
<body>
<div id="board" class="cmp-board"></div>
<script>
const NS = 'http://www.w3.org/2000/svg';
let theme = {json.dumps(theme_name)};
const text = v => (v == null ? '' : String(v));
function el(tag, className, content) {{
  const n = document.createElement(tag);
  if (className) n.className = className;
  if (content != null) n.textContent = text(content);
  return n;
}}
function svg(tag, attrs = {{}}, content) {{
  const n = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, text(v));
  if (content != null) n.textContent = text(content);
  return n;
}}
{js_bundle}

(function renderBoard() {{
  const root = document.getElementById('board');
  const title = el('h1', 'cmp-title', {json.dumps(title_text)});
  root.append(title);

  const autoService = [
    {{ id: 'auto-herdr', alias: 'Herdr', role: 'herdr', status: 'online' }},
    {{ id: 'auto-grok', alias: 'GrokBot', role: 'grokbot', status: 'online' }},
    {{ id: 'auto-hermes', alias: 'Hermes', role: 'hermes', status: 'online' }},
    {{ id: 'auto-muse', alias: 'Muse', role: 'muse', status: 'online' }},
    {{ id: 'auto-claude', alias: 'Claude', role: 'claude', status: 'online' }},
    {{ id: 'auto-openbot', alias: 'OpenBot', role: 'openbot', status: 'online' }},
  ];
  const optInPickle = {{
    id: 'bik4i087', alias: '마닷', role: 'pickle', status: 'online',
    avatar_character: 'v2-pickle', avatar_shape: 'hex', avatar_color: 'rose',
  }};
  const hubbotPeer = {{ id: 'hubbot', alias: '허브봇', kind: 'hubbot', status: 'online' }};

  const badgePeers = [
    {{ id: 'herdr-peers', alias: 'peers 리드', role: 'herdr', status: 'online' }},
    {{ id: 'herdr-team', alias: 'peers-team 리드', role: 'herdr', status: 'online' }},
    {{ id: 'herdr-pw', alias: 'paperwork 리드', role: 'herdr', status: 'online' }},
    {{ id: 'muse-1', alias: '뮤즈1', status: 'online' }},
    {{ id: 'muse-2', alias: '뮤즈2', status: 'online' }},
    {{ id: 'hermes-a1-default', alias: 'Hermes', status: 'online' }},
    {{ id: 'hermes-a1-researcher', alias: 'Hermes', status: 'online' }},
  ];

  function makeSizedAvatar(peer, px, opts = {{}}) {{
    const sz = px <= 22 ? 'xs' : (px <= 32 ? 'sm' : (px <= 40 ? 'md' : (px <= 48 ? 'lg' : 'xl')));
    const av = createBotAvatarEl(peer, sz, Object.assign({{ px }}, opts));
    av.style.width = px + 'px';
    av.style.height = px + 'px';
    return av;
  }}

  function withDot(node, dotPx) {{
    const w = el('span', 'cmp-dot-wrap');
    w.append(node);
    const d = el('span', 'cmp-status-dot');
    d.style.width = dotPx + 'px';
    d.style.height = dotPx + 'px';
    w.append(d);
    return w;
  }}

  function makeRow(label) {{
    const row = el('div', 'cmp-row');
    row.append(el('div', 'cmp-label', label));
    root.append(row);
    return row;
  }}

  for (const px of [24, 32, 40]) {{
    const row = makeRow(px + 'px tight');
    const dotPx = px <= 24 ? 7 : 8;
    for (const p of autoService) row.append(withDot(makeSizedAvatar(p, px), dotPx));
    row.append(withDot(makeSizedAvatar(optInPickle, px), dotPx));
    row.append(makeSizedAvatar(hubbotPeer, px));
  }}

  const offRow = makeRow('40px off');
  for (const p of autoService) {{
    offRow.append(makeSizedAvatar(Object.assign({{}}, p, {{ status: 'offline' }}), 40, {{ state: 'offline' }}));
  }}
  offRow.append(makeSizedAvatar(Object.assign({{}}, optInPickle, {{ status: 'offline' }}), 40, {{ state: 'offline' }}));

  const badgeRow = makeRow('Role >=36');
  for (const p of badgePeers) {{
    badgeRow.append(withDot(makeSizedAvatar(p, 40), 8));
  }}

  const placeRow = makeRow('List/Hdr/Msg');
  const listCard = el('div', 'cmp-card');
  listCard.append(withDot(makeSizedAvatar(badgePeers[0], 40), 8));
  const listMeta = el('div');
  listMeta.append(el('div', 'cmp-card-title', 'peers 리드'));
  listMeta.append(el('div', 'cmp-card-sub', 'List 40px (badge P + dot)'));
  listCard.append(listMeta);
  placeRow.append(listCard);

  const hdrCard = el('div', 'cmp-card');
  hdrCard.append(withDot(makeSizedAvatar(badgePeers[3], 32), 7));
  hdrCard.append(el('div', 'cmp-card-title', 'Header 32px (no badge)'));
  placeRow.append(hdrCard);

  const chatCard = el('div', 'cmp-card');
  chatCard.append(makeSizedAvatar(badgePeers[5], 24));
  chatCard.append(el('div', 'cmp-card-title', 'Chat 24px bubble'));
  placeRow.append(chatCard);

  const ruleRow = makeRow('A1 / Guard /\\nHash / v2-*');
  ruleRow.style.gap = '10px';
  const guardCases = [
    ['a1-hermes', 'Hermes-A1\\nhex/rose', {{ id: 'hermes-a1', alias: 'Hermes-A1', role: 'hermes', status: 'online', avatar_character: 'hermes', avatar_shape: 'hex', avatar_color: 'rose' }}],
    ['a1-openbot', 'OpenBot-시스\\ncircle/indigo', {{ id: 'openbot-mac-sys', alias: 'OpenBot-Mac-시스', role: 'openbot', status: 'online', avatar_character: 'openbot', avatar_shape: '', avatar_color: 'indigo' }}],
    ['a1-pipi', 'PiPi\\nsquircle/indigo', {{ id: 'pipi-1', alias: 'PiPi', role: 'pickle', status: 'online', avatar_character: 'pickle', avatar_shape: 'squircle', avatar_color: 'indigo' }}],
    ['guard-maradot', '마닷 (auto)\\nrole=pickle', {{ id: 'bik4i087', alias: '마닷', role: 'pickle', status: 'online' }}],
    ['guard-bui', '부이 (auto)\\nrole=bui', {{ id: '2wkjwl4q', alias: '부이', role: 'bui', status: 'online' }}],
    ['hash-neutral', 'neutral-x1\\nhash fallback', {{ id: 'neutral-x1', alias: 'Neutral', role: 'peer', status: 'online' }}],
  ];
  for (const [caseId, caption, peer] of guardCases) {{
    const col = el('div', 'cmp-col-item');
    col.dataset.caseId = caseId;
    col.append(makeSizedAvatar(peer, 44));
    col.append(el('div', 'cmp-caption', caption));
    ruleRow.append(col);
  }}
  for (const [sh, colId] of [['circle', 'mint'], ['squircle', 'ocean'], ['hex', 'rose'], ['badge', 'indigo']]) {{
    const col = el('div', 'cmp-col-item');
    col.dataset.caseId = 'optin-' + sh;
    col.append(makeSizedAvatar({{
      id: 'optin-pickle-' + sh, alias: '마닷', role: 'pickle', status: 'online',
      avatar_character: 'v2-pickle', avatar_shape: sh, avatar_color: colId,
    }}, 44));
    col.append(el('div', 'cmp-caption', 'v2-pickle\\n' + sh + '/' + colId));
    ruleRow.append(col);
  }}

  const fullRow = makeRow('76px full\\n(clean soles)');
  fullRow.style.gap = '12px';
  for (const p of autoService) {{
    fullRow.append(makeSizedAvatar(p, 76, {{ full: true }}));
  }}
  fullRow.append(makeSizedAvatar({{
    id: 'optin-pickle-full', alias: '마닷', role: 'pickle', status: 'online',
    avatar_character: 'v2-pickle', avatar_shape: 'squircle', avatar_color: 'mint',
  }}, 76, {{ full: true }}));

  const imgs = Array.from(document.querySelectorAll('img'));
  Promise.all([
    document.fonts ? document.fonts.ready : Promise.resolve(),
    ...imgs.map(img => img.complete ? Promise.resolve() : new Promise(res => {{
      img.addEventListener('load', res, {{ once: true }});
      img.addEventListener('error', res, {{ once: true }});
    }})),
  ]).then(() => {{
    const broken = imgs.filter(i => !i.complete || i.naturalWidth === 0).map(i => i.src);
    const guardStates = Object.fromEntries(
      guardCases.map(([caseId]) => {{
        const c = document.querySelector('[data-case-id="' + caseId + '"]');
        return [caseId, {{
          hasSlime: Boolean(c && c.querySelector('.slime-svg')),
          hasV2: Boolean(c && c.querySelector('.bot-av-v2-frame')),
        }}];
      }})
    );
    const optInStates = Object.fromEntries(
      ['circle', 'squircle', 'hex', 'badge'].map(sh => {{
        const f = document.querySelector('[data-case-id="optin-' + sh + '"] .bot-av-v2-frame');
        return [sh, f ? {{ styled: f.dataset.v2Styled || '', shape: f.dataset.v2Shape || '', color: f.dataset.v2Color || '' }} : null];
      }})
    );
    window.__PANEL_STATS__ = {{
      imgCount: imgs.length,
      broken,
      guardStates,
      optInStates,
      width: Math.ceil(root.getBoundingClientRect().width),
      height: Math.ceil(root.getBoundingClientRect().height),
    }};
    window.__PANEL_READY__ = true;
  }});
}})();
</script>
</body>
</html>
"""


def _build_web_compare_parent_html() -> str:
    return """<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<style>
html, body {
  margin: 0;
  padding: 16px;
  background: #06090F;
  overflow: visible;
}
.stack {
  display: inline-flex;
  flex-direction: column;
  gap: 16px;
}
iframe {
  border: 1px solid #1E293B;
  border-radius: 14px;
  display: block;
  overflow: hidden;
  background: transparent;
}
</style>
</head>
<body>
<div class="stack" id="stack">
  <iframe id="darkFrame" src="/panel?theme=dark" width="1120" height="620" scrolling="no"></iframe>
  <iframe id="lightFrame" src="/panel?theme=light" width="1120" height="620" scrolling="no"></iframe>
</div>
<script>
function waitFrame(frame) {
  return new Promise(resolve => {
    const tick = () => {
      try {
        if (frame.contentWindow && frame.contentWindow.__PANEL_READY__) {
          const st = frame.contentWindow.__PANEL_STATS__;
          frame.width = String(Math.max(880, st.width));
          frame.height = String(st.height);
          resolve(st);
          return;
        }
      } catch (_e) {}
      setTimeout(tick, 30);
    };
    tick();
  });
}
Promise.all([
  waitFrame(document.getElementById('darkFrame')),
  waitFrame(document.getElementById('lightFrame')),
]).then(([darkStats, lightStats]) => {
  const stack = document.getElementById('stack');
  const rect = stack.getBoundingClientRect();
  window.__COMPARE_STATS__ = {
    dark: darkStats,
    light: lightStats,
    width: Math.ceil(rect.width + 32),
    height: Math.ceil(rect.height + 32),
  };
  window.__COMPARE_READY__ = true;
});
</script>
</body>
</html>
"""


def _build_asset_sole_audit_html() -> str:
    full_items = [
        ("herdr", "/assets/bot-avatars/v2-full/herdr.png", "/assets/bot-avatars/v2/herdr.png"),
        ("grokbot", "/assets/bot-avatars/v2-full/grokbot.png", "/assets/bot-avatars/v2/grokbot.png"),
        ("hermes", "/assets/bot-avatars/v2-full/hermes.png", "/assets/bot-avatars/v2/hermes.png"),
        ("muse", "/assets/bot-avatars/v2-full/muse.png", "/assets/bot-avatars/v2/muse.png"),
        ("claude", "/assets/bot-avatars/v2-full/claude.png", "/assets/bot-avatars/v2/claude.png"),
        ("openbot", "/assets/bot-avatars/v2-full/openbot.png", "/assets/bot-avatars/v2/openbot.png"),
        ("pickle", "/assets/bot-avatars/v2-full/pickle.png", "/assets/bot-avatars/v2/pickle.png"),
        ("hubbot-v2", "/assets/bot-avatars/full/hubbot-v2.png", "/assets/bot-avatars/hubbot-a.png"),
    ]
    return f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<style>
html, body {{
  margin: 0;
  padding: 0;
  background: #0B0D12;
  color: #E6EDF7;
  font-family: "Noto Sans CJK KR", "Noto Sans KR", "Apple SD Gothic Neo", system-ui, -apple-system, sans-serif;
}}
.sheet {{
  display: inline-flex;
  flex-direction: column;
  gap: 16px;
  padding: 20px;
  background: #0B0D12;
  min-width: 1180px;
  box-sizing: border-box;
}}
.sheet-title {{
  font-size: 14px;
  font-weight: 700;
  margin: 0;
  color: #F8FAFC;
}}
.sec-title {{
  font-size: 11.5px;
  font-weight: 700;
  color: #94A3B8;
  margin: 0 0 8px;
  letter-spacing: 0.01em;
}}
.grid-8 {{
  display: grid;
  grid-template-columns: repeat(8, 134px);
  gap: 10px;
}}
.tile {{
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
}}
.tile-box {{
  width: 134px;
  height: 134px;
  border-radius: 12px;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  box-sizing: border-box;
}}
.tile-box.dark {{
  background: #141416;
  border: 1px solid #27272A;
}}
.tile-box.light {{
  background: #FFFFFF;
  border: 1px solid #CBD5E1;
}}
.tile-box img {{
  width: 124px;
  height: 124px;
  object-fit: contain;
  display: block;
}}
.sole-box {{
  width: 134px;
  height: 82px;
  border-radius: 10px;
  background: #141416;
  border: 1px solid #3F3F46;
  overflow: hidden;
  position: relative;
  display: flex;
  align-items: flex-end;
  justify-content: center;
}}
.sole-box img {{
  width: 124px;
  height: 124px;
  object-fit: contain;
  transform: scale(2.5);
  transform-origin: center bottom;
  display: block;
}}
.tile-label {{
  font-size: 10.5px;
  color: #CBD5E1;
  font-family: ui-monospace, SFMono-Regular, monospace;
}}
.face-panels {{
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
}}
.face-panel {{
  padding: 14px;
  border-radius: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}}
.face-panel.dark {{
  background: #141416;
  border: 1px solid #27272A;
  color: #E6EDF7;
}}
.face-panel.light {{
  background: #FFFFFF;
  border: 1px solid #CBD5E1;
  color: #0F172A;
}}
.face-row {{
  display: flex;
  align-items: center;
  gap: 12px;
}}
.face-row-lbl {{
  width: 74px;
  flex-shrink: 0;
  white-space: nowrap;
  font-size: 10.5px;
  font-family: ui-monospace, SFMono-Regular, monospace;
  opacity: 0.78;
}}
.face-slot {{
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}}
.face-frame {{
  width: 100%;
  height: 100%;
  overflow: hidden;
  box-sizing: border-box;
  display: flex;
  align-items: center;
  justify-content: center;
}}
.face-panel.dark .face-frame {{
  background: #202938;
  border: 1px solid rgba(148,163,184,0.28);
}}
.face-panel.light .face-frame {{
  background: #F3F5F7;
  border: 1px solid rgba(15,23,42,0.14);
}}
.face-frame img {{
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
}}
.face-frame.is-circle {{
  border-radius: 50% !important;
}}
.face-frame.is-circle img {{
  object-fit: cover;
}}
.face-dot {{
  position: absolute;
  right: -1px;
  bottom: -1px;
  border-radius: 50%;
  background: #10B981;
  box-sizing: border-box;
}}
.face-panel.dark .face-dot {{ border: 1.5px solid #141416; }}
.face-panel.light .face-dot {{ border: 1.5px solid #FFFFFF; }}
</style>
</head>
<body>
<div class="sheet" id="sheet">
  <h1 class="sheet-title">Bot Avatar v2 Asset &amp; Sole Audit — 8 Full Characters (#141416 Dark, 2.5x Sole Zoom, #FFFFFF Light) + Tight Face Crops (24/32/40px)</h1>
  <div>
    <div class="sec-title">1. Full Characters on #141416 Dark (halo / fringe check)</div>
    <div class="grid-8" id="darkFull"></div>
  </div>
  <div>
    <div class="sec-title">2. 2.5x Zoomed Bottom-Sole Strip on #141416 Dark (clean sole audit)</div>
    <div class="grid-8" id="soleZoom"></div>
  </div>
  <div>
    <div class="sec-title">3. Full Characters on #FFFFFF Light (silhouette / contrast check)</div>
    <div class="grid-8" id="lightFull"></div>
  </div>
  <div>
    <div class="sec-title">4. Tight Face Crops (v2/*.png + hubbot-a.png ref) at 24 / 32 / 40px with Status Dots</div>
    <div class="face-panels" id="facePanels"></div>
  </div>
</div>
<script>
const ITEMS = {json.dumps(full_items)};
const darkFull = document.getElementById('darkFull');
const soleZoom = document.getElementById('soleZoom');
const lightFull = document.getElementById('lightFull');

for (const [name, fullUrl] of ITEMS) {{
  const t1 = document.createElement('div');
  t1.className = 'tile';
  const b1 = document.createElement('div');
  b1.className = 'tile-box dark';
  const i1 = document.createElement('img');
  i1.src = fullUrl;
  i1.alt = name + ' dark';
  b1.append(i1);
  const l1 = document.createElement('div');
  l1.className = 'tile-label';
  l1.textContent = name;
  t1.append(b1, l1);
  darkFull.append(t1);

  const t2 = document.createElement('div');
  t2.className = 'tile';
  const b2 = document.createElement('div');
  b2.className = 'sole-box';
  const i2 = document.createElement('img');
  i2.src = fullUrl;
  i2.alt = name + ' sole 2.5x';
  b2.append(i2);
  const l2 = document.createElement('div');
  l2.className = 'tile-label';
  l2.textContent = name + ' 2.5x';
  t2.append(b2, l2);
  soleZoom.append(t2);

  const t3 = document.createElement('div');
  t3.className = 'tile';
  const b3 = document.createElement('div');
  b3.className = 'tile-box light';
  const i3 = document.createElement('img');
  i3.src = fullUrl;
  i3.alt = name + ' light';
  b3.append(i3);
  const l3 = document.createElement('div');
  l3.className = 'tile-label';
  l3.textContent = name;
  t3.append(b3, l3);
  lightFull.append(t3);
}}

const facePanels = document.getElementById('facePanels');
for (const mode of ['dark', 'light']) {{
  const panel = document.createElement('div');
  panel.className = 'face-panel ' + mode;
  for (const px of [24, 32, 40]) {{
    const row = document.createElement('div');
    row.className = 'face-row';
    const lbl = document.createElement('div');
    lbl.className = 'face-row-lbl';
    lbl.textContent = mode + ' ' + px + 'px';
    row.append(lbl);
    for (const [name, _fullUrl, faceUrl] of ITEMS) {{
      const slot = document.createElement('div');
      slot.className = 'face-slot';
      slot.style.width = px + 'px';
      slot.style.height = px + 'px';
      const frame = document.createElement('div');
      frame.className = 'face-frame' + (name === 'hubbot-v2' ? ' is-circle' : '');
      frame.style.borderRadius = (px <= 32 ? 8 : 12) + 'px';
      const img = document.createElement('img');
      img.src = faceUrl;
      img.alt = name + ' ' + px + 'px';
      frame.append(img);
      slot.append(frame);
      const dot = document.createElement('div');
      dot.className = 'face-dot';
      const d = px <= 24 ? 7 : 8;
      dot.style.width = d + 'px';
      dot.style.height = d + 'px';
      slot.append(dot);
      row.append(slot);
    }}
    panel.append(row);
  }}
  facePanels.append(panel);
}}

const imgs = Array.from(document.querySelectorAll('img'));
Promise.all([
  document.fonts ? document.fonts.ready : Promise.resolve(),
  ...imgs.map(img => img.complete ? Promise.resolve() : new Promise(res => {{
    img.addEventListener('load', res, {{ once: true }});
    img.addEventListener('error', res, {{ once: true }});
  }})),
]).then(() => {{
  const rect = document.getElementById('sheet').getBoundingClientRect();
  window.__AUDIT_STATS__ = {{
    imgCount: imgs.length,
    broken: imgs.filter(i => !i.complete || i.naturalWidth === 0).map(i => i.src),
    width: Math.ceil(rect.width),
    height: Math.ceil(rect.height),
  }};
  window.__AUDIT_READY__ = true;
}});
</script>
</body>
</html>
"""


class BotAvatarV2ChromeComparisonShotTests(unittest.TestCase):
    """Real headless Chromium visual comparison & sole-audit PNG emission for CI artifacts."""

    @classmethod
    def setUpClass(cls) -> None:
        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        from tests import test_ui_cdp_gateway as cdp

        chrome = cdp.discover_binary(
            ["PEERS_CHROME_BIN", "CHROME_BIN", "CHROMIUM_BIN"],
            ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"],
            ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"],
        )
        if not chrome:
            raise unittest.SkipTest("Chrome/Chromium binary not available for avatar v2 visual shots")

        html = DASHBOARD_PATH.read_text(encoding="utf-8")
        dashboard_css = _extract_dashboard_style(html)
        helpers_js = _extract_js_block(
            html,
            "// --- Bot Character Avatar Pure Helpers ---",
            "// --- End Bot Character Avatar Pure Helpers ---",
        )
        v2_helpers_js = _extract_js_block(
            html,
            "// --- Bot Avatar v2 Character Set & Same-Engine Role Badge Pure Helpers ---",
            "// --- End Bot Avatar v2 Character Set Pure Helpers ---",
        )
        svg_engine_js = _extract_js_block(
            html,
            "// --- Bot Character Avatar Living SVG Slime Engine & Picker Dialog (#botAvatarDialog) ---",
            "function syncKtmRoomAvatarBtn(",
        )
        create_avatar_js = _extract_js_block(
            html,
            "function resolveLivePeerSlimeState(",
            "let botAvPeerId = '';",
        )

        panels = {
            "dark": _build_web_compare_panel_html("dark", dashboard_css, helpers_js, v2_helpers_js, svg_engine_js, create_avatar_js).encode("utf-8"),
            "light": _build_web_compare_panel_html("light", dashboard_css, helpers_js, v2_helpers_js, svg_engine_js, create_avatar_js).encode("utf-8"),
        }
        compare_parent_bytes = _build_web_compare_parent_html().encode("utf-8")
        audit_bytes = _build_asset_sole_audit_html().encode("utf-8")
        assets_root = (REPO_ROOT / "assets" / "bot-avatars").resolve()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                return

            def _send(self, status: int, content_type: str, body: bytes) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                if parsed.path == "/compare":
                    self._send(200, "text/html; charset=utf-8", compare_parent_bytes)
                    return
                if parsed.path == "/panel":
                    qs = urllib.parse.parse_qs(parsed.query)
                    tname = "light" if qs.get("theme") == ["light"] else "dark"
                    self._send(200, "text/html; charset=utf-8", panels[tname])
                    return
                if parsed.path == "/audit":
                    self._send(200, "text/html; charset=utf-8", audit_bytes)
                    return
                if parsed.path.startswith("/assets/bot-avatars/"):
                    rel = parsed.path[len("/assets/bot-avatars/"):]
                    candidate = (assets_root / rel).resolve()
                    try:
                        candidate.relative_to(assets_root)
                    except ValueError:
                        self._send(404, "text/plain", b"not found")
                        return
                    if candidate.is_file() and candidate.suffix.lower() == ".png":
                        self._send(200, "image/png", candidate.read_bytes())
                        return
                self._send(404, "text/plain", b"not found")

        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.http_thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.http_thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

        cls.chrome_tmp = tempfile.TemporaryDirectory(prefix="avatar-v2-chrome-")
        args = [
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-networking",
            "--user-data-dir=" + cls.chrome_tmp.name,
            "--remote-debugging-pipe",
        ]
        if sys.platform.startswith("linux"):
            args.extend(["--no-sandbox", "--disable-dev-shm-usage"])
        p2c_r, p2c_w = os.pipe()
        c2p_r, c2p_w = os.pipe()
        cls.chrome = subprocess.Popen(
            [sys.executable, "-c", cdp.FD_TRAMPOLINE, str(p2c_r), str(c2p_w), chrome] + args,
            pass_fds=(p2c_r, c2p_w),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        os.close(p2c_r)
        os.close(c2p_w)
        cls.cdp = cdp.PipeCDP(cls.chrome, c2p_r, p2c_w, lambda: "")
        target = cls.cdp.command("Target.createTarget", {"url": "about:blank"})["targetId"]
        cls.session = cls.cdp.command("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
        cls.cdp.command("Runtime.enable", session_id=cls.session)
        cls.cdp.command("Page.enable", session_id=cls.session)

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.cdp.command("Browser.close", timeout=2)
        except Exception:
            pass
        if getattr(cls, "chrome", None):
            try:
                cls.chrome.wait(timeout=3)
            except Exception:
                cls.chrome.kill()
        if getattr(cls, "httpd", None):
            cls.httpd.shutdown()
            cls.httpd.server_close()
        if getattr(cls, "chrome_tmp", None):
            cls.chrome_tmp.cleanup()

    def _wait_js(self, expr: str, timeout: float = 15.0) -> Any:
        deadline = time.monotonic() + timeout
        last: Exception | None = None
        while time.monotonic() < deadline:
            try:
                val = self.cdp.evaluate(self.session, expr, timeout=5)
                if val:
                    return val
            except Exception as exc:  # noqa: BLE001
                last = exc
            time.sleep(0.05)
        raise AssertionError(f"Timed out waiting for {expr}: {last}")

    def _capture_page(self, path: str, ready_flag: str, stats_expr: str, out_name: str, initial_w: int, initial_h: int) -> dict[str, Any]:
        self.cdp.command(
            "Emulation.setDeviceMetricsOverride",
            {"width": initial_w, "height": initial_h, "deviceScaleFactor": 2, "mobile": False},
            session_id=self.session,
        )
        self.cdp.command("Page.navigate", {"url": self.base_url + path}, session_id=self.session)
        self._wait_js(f"Boolean(window.{ready_flag})")
        stats = json.loads(self.cdp.evaluate(self.session, f"JSON.stringify(window.{stats_expr})", timeout=5))
        cap_w = max(800, int(stats["width"]))
        cap_h = max(400, int(stats["height"]))
        self.cdp.command(
            "Emulation.setDeviceMetricsOverride",
            {"width": cap_w, "height": cap_h, "deviceScaleFactor": 2, "mobile": False},
            session_id=self.session,
        )
        time.sleep(0.15)
        shot = self.cdp.command(
            "Page.captureScreenshot",
            {"format": "png", "captureBeyondViewport": True},
            session_id=self.session,
            timeout=20,
        )
        raw = base64.b64decode(shot.get("data") or "")
        self.assertTrue(raw.startswith(PNG_MAGIC), f"{out_name} must be a valid PNG")
        self.assertGreater(len(raw), 20_000, f"{out_name} is unexpectedly small ({len(raw)} bytes)")
        out_dir = _avatar_v2_shots_dir()
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / out_name
        out_path.write_bytes(raw)
        self.assertTrue(out_path.exists())
        return stats

    def test_emit_web_avatar_v2_compare_and_asset_sole_audit_pngs(self) -> None:
        compare_stats = self._capture_page(
            "/compare",
            "__COMPARE_READY__",
            "__COMPARE_STATS__",
            "web_avatar_v2_compare.png",
            1220,
            1360,
        )
        for theme_key in ("dark", "light"):
            panel = compare_stats[theme_key]
            self.assertGreaterEqual(panel["imgCount"], 40, panel)
            self.assertEqual(panel["broken"], [], f"Broken images in {theme_key}: {panel['broken']}")
            for cid, st in panel["guardStates"].items():
                self.assertTrue(st["hasSlime"], f"{theme_key} {cid} must render legacy Slime")
                self.assertFalse(st["hasV2"], f"{theme_key} {cid} must NOT render V2Frame")
            for sh in ("circle", "squircle", "hex", "badge"):
                self.assertIsNotNone(panel["optInStates"][sh], f"{theme_key} optin-{sh} missing V2Frame")
                self.assertEqual(panel["optInStates"][sh]["styled"], "true")
                self.assertEqual(panel["optInStates"][sh]["shape"], sh)

        audit_stats = self._capture_page(
            "/audit",
            "__AUDIT_READY__",
            "__AUDIT_STATS__",
            "asset_sole_audit.png",
            1240,
            920,
        )
        self.assertEqual(audit_stats["imgCount"], 8 * 3 + 2 * 3 * 8)
        self.assertEqual(audit_stats["broken"], [], f"Broken images in audit sheet: {audit_stats['broken']}")


if __name__ == "__main__":
    unittest.main()
