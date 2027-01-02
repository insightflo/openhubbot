"""Wave 1 (#460 #5): duplicate home three-axis strip retired inside Topology.

Navigation controls (Chat / Board / Home / Topology) live once in the global
top bar and Schedule lives inside Board's view switcher. This suite verifies
that ``08-home-axis.js`` never mounts a duplicate ``#homeAxisStrip`` inside
the Topology canvas and preserves all permanent header hide contracts.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASH = ROOT / "web" / "dashboard"
MODULE_PATH = DASH / "js" / "08-home-axis.js"
TEMPLATE_PATH = DASH / "index.template.html"
CSS_PATH = DASH / "styles" / "36-hybrid-bot-ui.css"
BASE_CSS_PATH = DASH / "styles" / "00-tokens-base.css"
SHELL_PATH = DASH / "markup" / "00-shell-board-schedule.html"
DASHBOARD_PATH = ROOT / "dashboard.html"

CSS_MARKER = "/* --- Stage 4 PR-2 -> Wave 1 (issue 460 item 5):"
FORBIDDEN_TEXT = ("innerHTML", "eval(", "state.peers", "setInterval", "\u2014")


def _strip_css() -> str:
    css = CSS_PATH.read_text(encoding="utf-8")
    return css[css.index(CSS_MARKER):]


class HomeAxisRetiredStaticTest(unittest.TestCase):
    def test_wired_after_overview_and_built(self) -> None:
        template = TEMPLATE_PATH.read_text(encoding="utf-8")
        self.assertIn(
            "<!-- @include js/05-pure-helpers-b.js -->\n"
            "<!-- @include js/05c-bot-avatar-characters.js -->\n"
            "<!-- @include js/07-home-overview.js -->\n"
            "<!-- @include js/07b-review-decision-modal.js -->\n"
            "<!-- @include js/08-home-axis.js -->\n"
            "<!-- @include js/10-topology-canvas-a.js -->\n",
            template,
        )
        built = DASHBOARD_PATH.read_text(encoding="utf-8")
        self.assertIn(MODULE_PATH.read_text(encoding="utf-8"), built)
        self.assertIn(_strip_css(), built)

    def test_module_and_css_hygiene(self) -> None:
        for path in (MODULE_PATH, CSS_PATH):
            data = path.read_bytes()
            self.assertTrue(data.endswith(b"\n"), path.name)
            self.assertLess(data.count(b"\n"), 2500, path.name)
        for text in (MODULE_PATH.read_text(encoding="utf-8"), _strip_css()):
            for token in FORBIDDEN_TEXT:
                self.assertNotIn(token, text)

    def test_duplicate_strip_permanently_hidden_and_header_contracts_preserved(self) -> None:
        css = CSS_PATH.read_text(encoding="utf-8")
        self.assertIn(".home-axis-strip{display:none!important}", css)
        self.assertIn(".top-actions #toggleSchedule{display:none!important}", css)
        self.assertIn(".top-actions #toggleViewSettingsBtn{display:none!important}", css)
        self.assertIn(
            ".chat-launch{display:inline-flex;align-items:center;gap:6px;background:#fee500;"
            "border-color:#e5ce00;color:#191919;font-weight:700}",
            BASE_CSS_PATH.read_text(encoding="utf-8"),
        )
        shell = SHELL_PATH.read_text(encoding="utf-8")
        self.assertIn('id="simplePendingPill"', shell)
        self.assertNotIn("homeAxis", shell)


@unittest.skipUnless(shutil.which("node"), "node is required")
class HomeAxisRetiredBehaviorTest(unittest.TestCase):
    def test_never_mounts_strip_and_removes_stale_node(self) -> None:
        harness = r"""
let removed = false;
const stale = { id: 'homeAxisStrip', parentNode: { removeChild(n) { if (n === stale) removed = true; } } };
const document = { readyState: 'interactive', addEventListener() {} };
const $ = id => (id === 'homeAxisStrip' && !removed ? stale : null);
"""
        source = "\n".join((
            harness,
            MODULE_PATH.read_text(encoding="utf-8"),
            "console.log(JSON.stringify({ removed, remaining: Boolean($('homeAxisStrip')) }));",
        ))
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "home_axis_retired.js"
            script.write_text(source, encoding="utf-8")
            proc = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), {"removed": True, "remaining": False})


if __name__ == "__main__":
    unittest.main()
