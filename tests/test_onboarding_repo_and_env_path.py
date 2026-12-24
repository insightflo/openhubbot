"""Regression guard for Wave 1 PR-2 onboarding cleanup.

- A3: dashboard install/clone/doc URLs point at insightflo/openhubbot and pin to
  the hub release tag (v<server_version>) instead of the legacy repo's main.
- A4: every hub.env reference uses the canonical ~/.peers-bridge/hub.env path
  (the Go peers CLI default), never ~/.config/peers-bridge/hub.env.
- A7: the visible GitHub Star banner names OpenHubBot and links to its repo.
- Duet amendment: install.sh and the legacy Hermes plugin files are fetched
  from the hub's own /api/bundle/* (BUNDLE_FILES) with the Bearer token piped
  through `curl --config -` (never argv); no raw.githubusercontent.com fallback.

Intentionally NOT asserted away: the local ~/.peers-bridge directory, the
'peers-bridge' MCP server key, localStorage keys, and the
peers-bridge-android.apk release asset name (real CI asset filename).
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
DASHBOARD_SRC = ROOT / "web" / "dashboard"
DASHBOARD_HTML = ROOT / "dashboard.html"
TOUCHED_JS = [
    DASHBOARD_SRC / "js" / name
    for name in (
        "00-i18n-pure-helpers-a.js",
        "15-topology-sse.js",
        "20-onboarding-guide.js",
        "50-pwa-voice-livekit.js",
    )
]
LINE_CAP = 2500


def _dashboard_sources() -> list[Path]:
    files = [p for p in DASHBOARD_SRC.rglob("*") if p.is_file() and p.suffix in {".js", ".html", ".css"}]
    files.append(DASHBOARD_HTML)
    return files


def _extract_js_function(source: str, name: str) -> str:
    start = source.index(f"function {name}(")
    depth = 0
    for i in range(source.index("{", start), len(source)):
        if source[i] == "{":
            depth += 1
        elif source[i] == "}":
            depth -= 1
            if depth == 0:
                return source[start : i + 1]
    raise AssertionError(f"unterminated function {name}")


class OnboardingRepoAndEnvPathTest(unittest.TestCase):
    def test_no_legacy_repo_urls(self) -> None:
        offenders = [
            str(p.relative_to(ROOT))
            for p in _dashboard_sources()
            if "insightflo/peers-bridge" in p.read_text(encoding="utf-8")
        ]
        self.assertEqual(offenders, [], "legacy insightflo/peers-bridge URL remains")

    def test_no_unpinned_raw_main_installs(self) -> None:
        pattern = re.compile(r"raw\.githubusercontent\.com/insightflo/[^/'\"]+/main/")
        offenders = [
            str(p.relative_to(ROOT))
            for p in _dashboard_sources()
            if pattern.search(p.read_text(encoding="utf-8"))
        ]
        self.assertEqual(offenders, [], "hardcoded raw .../main/ install URL remains")

    def test_hub_env_uses_canonical_path(self) -> None:
        offenders = [
            str(p.relative_to(ROOT))
            for p in _dashboard_sources()
            if ".config/peers-bridge/hub.env" in p.read_text(encoding="utf-8")
        ]
        self.assertEqual(offenders, [], "non-canonical ~/.config/peers-bridge/hub.env remains")

    def test_star_banner_names_openhubbot(self) -> None:
        markup = (DASHBOARD_SRC / "markup" / "00-shell-board-schedule.html").read_text(encoding="utf-8")
        i18n = (DASHBOARD_SRC / "js" / "50-pwa-voice-livekit.js").read_text(encoding="utf-8")
        built = DASHBOARD_HTML.read_text(encoding="utf-8")
        for blob in (markup, built):
            self.assertIn("OpenHubBot이 도움이 되셨나요?", blob)
            self.assertIn('id="starBannerGo" class="star-cta" href="https://github.com/insightflo/openhubbot"', blob)
        self.assertIn("'OpenHubBot이 도움이 되셨나요?", i18n)
        self.assertIn("'Finding OpenHubBot useful?", i18n)
        for blob in (markup, i18n, built):
            self.assertNotIn("peers-bridge가 도움이", blob)
            self.assertNotIn("Enjoying peers-bridge", blob)

    def test_touched_js_under_line_cap(self) -> None:
        for path in TOUCHED_JS:
            with self.subTest(path=path.name):
                lines = path.read_text(encoding="utf-8").count("\n")
                self.assertLess(lines, LINE_CAP)

    def test_dashboard_build_is_current(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required for build_dashboard.mjs --check")
        result = subprocess.run(
            [node, "scripts/build_dashboard.mjs", "--check"], cwd=ROOT, capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_release_ref_pins_to_hub_version(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required to evaluate dashboard helpers")
        source = (DASHBOARD_SRC / "js" / "15-topology-sse.js").read_text(encoding="utf-8")
        helpers = "\n".join(
            _extract_js_function(source, name)
            for name in ("openHubBotReleaseRef", "openHubBotBlobUrl", "openHubBotGitClone")
        )
        script = (
            "function text(v){return String(v ?? '');}\n"
            "const OPENHUBBOT_REPO='insightflo/openhubbot';\n"
            "let displayed=null;\n"
            + helpers
            + "\nconst out={};\n"
            "out.unknown=[openHubBotBlobUrl('a'), openHubBotGitClone('X')];\n"
            "displayed={server_version:'0.8.74+155'};\n"
            "out.known=[openHubBotBlobUrl('docs/hermes-bot.md'), openHubBotGitClone('X')];\n"
            "displayed={server_version:'garbage; rm -rf /'};\n"
            "out.bad=[openHubBotBlobUrl('a')];\n"
            "console.log(JSON.stringify(out));\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            runner = Path(tmp) / "ref.js"
            runner.write_text(script, encoding="utf-8")
            result = subprocess.run([node, str(runner)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        out = json.loads(result.stdout)
        self.assertEqual(
            out["known"],
            [
                "https://github.com/insightflo/openhubbot/blob/v0.8.74/docs/hermes-bot.md",
                "git clone --branch v0.8.74 https://github.com/insightflo/openhubbot.git X",
            ],
        )
        self.assertEqual(
            out["unknown"],
            ["https://github.com/insightflo/openhubbot/blob/main/a", "git clone https://github.com/insightflo/openhubbot.git X"],
        )
        self.assertEqual(out["bad"], ["https://github.com/insightflo/openhubbot/blob/main/a"])

    def test_no_raw_github_fallback_in_dashboard(self) -> None:
        offenders = [
            str(p.relative_to(ROOT))
            for p in _dashboard_sources()
            if "raw.githubusercontent.com" in p.read_text(encoding="utf-8")
        ]
        self.assertEqual(offenders, [], "raw GitHub fallback remains; use the hub's /api/bundle/*")

    def test_requested_bundle_files_are_served_by_hub(self) -> None:
        broker = (ROOT / "broker.remote-hub.ts").read_text(encoding="utf-8")
        block = broker[broker.index("const BUNDLE_FILES") :]
        block = block[: block.index("};")]
        served = set(re.findall(r'^\s*"([^"]+)":\s*\{', block, re.M))
        self.assertIn("install.sh", served)
        requested: set[str] = set()
        for path in TOUCHED_JS:
            src = path.read_text(encoding="utf-8")
            requested |= set(re.findall(r"/api/bundle/([A-Za-z0-9_.-]+)", src))
            requested |= set(re.findall(r"hubBundleCurl\([^,]+,\s*'([^']+)'", src))
            requested |= set(re.findall(r"\['(hermes_[A-Za-z0-9_.]+)',", src))
        self.assertTrue({"install.sh", "hermes_bridge.py", "hermes_plugin.yaml"} <= requested, requested)
        self.assertEqual(sorted(requested - served), [], "requested a file not in BUNDLE_FILES")

    def test_hub_bundle_curl_keeps_token_off_argv(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required to evaluate dashboard helpers")
        source = (DASHBOARD_SRC / "js" / "15-topology-sse.js").read_text(encoding="utf-8")
        helpers = "\n".join(
            _extract_js_function(source, name) for name in ("shQuote", "hubBundleCurl", "hermesLegacyBundleLines")
        )
        script = (
            "function text(v){return String(v ?? '');}\n"
            "const HUB_ENV_FILE='~/.peers-bridge/hub.env';\n"
            + helpers
            + "\nconsole.log(JSON.stringify({"
            "auth: hubBundleCurl('https://hub.test/', 'install.sh', '', true),"
            "noauth: hubBundleCurl('https://hub.test', 'install.sh', '', false),"
            "hermes: hermesLegacyBundleLines('https://hub.test', true).join('\\n'),"
            "hermesNoAuth: hermesLegacyBundleLines('https://hub.test', false).join('\\n')}));\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            runner = Path(tmp) / "bundle.js"
            runner.write_text(script, encoding="utf-8")
            result = subprocess.run([node, str(runner)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            out = json.loads(result.stdout)
            self.assertIn("| curl -fsSL --config - 'https://hub.test/api/bundle/install.sh'", out["auth"])
            self.assertEqual(out["noauth"], "curl -fsSL 'https://hub.test/api/bundle/install.sh'")
            for key in ("auth", "hermes"):
                self.assertNotIn("-H ", out[key])
                self.assertNotIn("--header", out[key])
                self.assertNotIn("$CLAUDE_PEERS_BROKER_AUTH", out[key])
            for name, dest in (
                ("hermes_bridge.py", "bridge.py"),
                ("hermes_init.py", "__init__.py"),
                ("hermes_schemas.py", "schemas.py"),
                ("hermes_plugin.yaml", "plugin.yaml"),
            ):
                self.assertIn(f"curl -fsSL --config - -o {dest} 'https://hub.test/api/bundle/{name}' &&", out["hermes"])
                self.assertIn(f"curl -fsSL -o {dest} 'https://hub.test/api/bundle/{name}' &&", out["hermesNoAuth"])
            self.assertTrue(out["hermes"].splitlines()[1].startswith("test -r ~/.peers-bridge/hub.env &&"))
            self.assertNotIn("raw.githubusercontent.com", json.dumps(out))

            # The sed stage must emit exactly one curl config header, escaping " and \.
            sed_stage = out["auth"].split(" | curl", 1)[0].replace("~/.peers-bridge/hub.env", "hub.env")
            Path(tmp, "hub.env").write_text(
                'CLAUDE_PEERS_BROKER_URL=https://hub.test\nCLAUDE_PEERS_BROKER_AUTH=ab"c\\d\n', encoding="utf-8"
            )
            sh = shutil.which("sh")
            if sh is not None:
                rendered = subprocess.run([sh, "-c", sed_stage], cwd=tmp, capture_output=True, text=True)
                self.assertEqual(rendered.returncode, 0, rendered.stderr)
                self.assertEqual(rendered.stdout, 'header = "Authorization: Bearer ab\\"c\\\\d"\n')


if __name__ == "__main__":
    unittest.main()
