"""Regression tests for the deterministic dashboard.html builder.

dashboard.html is now generated: it is the byte-exact concatenation of the
modular sources under web/dashboard/ driven by the `<!-- @include ... -->`
directives in web/dashboard/index.template.html, assembled by
scripts/build_dashboard.mjs (pure ESM, runs identically under Bun and Node).

These tests pin the contract:
  1. `--check` reports the on-disk dashboard.html as up to date.
  2. Every modular source under web/dashboard/ exists, is non-empty, and
     stays under the 2,500-line phase-2 size cap.
  3. The builder rejects a tampered/missing dashboard.html cleanly (exit 1
     with a "Run: bun scripts/build_dashboard.mjs" hint) and rejects
     missing/path-traversal include directives, without touching the repo.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_DIR = ROOT / "web" / "dashboard"
TEMPLATE_PATH = DASHBOARD_DIR / "index.template.html"
BUILD_SCRIPT = ROOT / "scripts" / "build_dashboard.mjs"
DASHBOARD_HTML = ROOT / "dashboard.html"

MAX_MODULE_LINES = 2500
RUNTIME = shutil.which("bun") or shutil.which("node")

MODULE_DIRS = ("styles", "markup", "js")


def run_build(cwd: Path, script: Path, *args: str) -> subprocess.CompletedProcess[str]:
    assert RUNTIME is not None, "neither bun nor node is available"
    return subprocess.run(
        [RUNTIME, str(script), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
    )


def run_repo_build(*args: str) -> subprocess.CompletedProcess[str]:
    return run_build(ROOT, BUILD_SCRIPT, *args)


class DashboardBuildCheckTest(unittest.TestCase):
    """Test 1: --check is green and reports the built sha256."""

    def test_check_reports_dashboard_up_to_date(self) -> None:
        result = run_repo_build("--check")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("OK: dashboard.html is up to date", result.stdout)
        self.assertIn("sha256=", result.stdout)


class DashboardModulesTest(unittest.TestCase):
    """Test 2: modular sources exist, are non-empty, and stay under 2,500 lines."""

    def test_module_files_exist_nonempty_and_under_line_cap(self) -> None:
        expected_counts = {"styles": 14, "markup": 3, "js": 54}
        modules: list[Path] = []
        for subdir in MODULE_DIRS:
            directory = DASHBOARD_DIR / subdir
            self.assertTrue(directory.is_dir(), f"missing module directory: {directory}")
            files = sorted(p for p in directory.iterdir() if p.is_file())
            self.assertEqual(
                len(files),
                expected_counts[subdir],
                f"unexpected module count in {directory}: found {len(files)}, expected {expected_counts[subdir]}",
            )
            modules.extend(files)

        # 66 modules: 13 styles + 3 markup + 50 js, including 07-home-overview.js
        # with 40-home-overview.css (Wave 1 #460 executive overview & slim chrome),
        # 07b-review-decision-modal.js (Wave 3 #462 dedicated review/decision modal),
        # 07c-exec-dashboard-v4.js, 07d-exec-drilldown-queues.js & 41-exec-dashboard-v4.css
        # (Issue #478 Stage B Executive Company Dashboard v4, drilldown & separated queues),
        # 07e-exec-detail-workspace.js, 07f-exec-detail-queues.js & 42-exec-detail-workspace.css
        # (Issue #494 PR #496 full-width detail workspace & queue drilldowns),
        # 07g-exec-v4c-charts.js & 43-exec-v4c-charts.css
        # (PR #498 Executive Dashboard v4c Phase 1 semantic charts & Phase 2 honest gates),
        # 41-board-list-actions.js (Wave 4B #463 list column filters, multi-bot picker & inline challenge),
        # 08-home-axis.js,
        # 12-approval-forms.js interactive approval form module,
        # 19-bot-discovery.js with 38-bot-discovery.css (task #258 guided bot discovery),
        # 42-board-settings.js (board settings popover / auto-register toggle),
        # 71-hubbot-reports.js / 72-hubbot-telegram-watchers.js pair,
        # 73-hubbot-web-search.js (Firecrawl/Tavily settings card),
        # 79-hubbot-provider-list.js (provider list master-detail UI), and
        # 80-secret-vault.js (in-memory Vault admin UI), and
        # 44-peer-tokens.js (per-bot API token management in the inspector), and
        # 68-unified-search-inbox.js (unified search & inbox switcher tabs), and
        # 76-messenger-job-cards.js with 37-job-cards.css (job cards in chat), and
        # 75-hubbot-ask-rules.js (what HubBot no longer asks about), and
        # 75-hubbot-github-reviewer.js (the GitHub review app and its bots), and
        # 75-hubbot-connections.js (the services HubBot is connected to), and
        # 05c-bot-avatar-characters.js (Bot Avatar v2 character set & role badges).
        self.assertEqual(len(modules), 71)
        self.assertTrue(TEMPLATE_PATH.is_file(), "missing index.template.html")
        template_includes = re.findall(
            r"<!-- @include ([^\s]+?) -->",
            TEMPLATE_PATH.read_text(encoding="utf-8"),
        )
        self.assertEqual(len(template_includes), 71)
        self.assertEqual(
            sorted(template_includes),
            sorted(m.relative_to(DASHBOARD_DIR).as_posix() for m in modules),
        )

        for module in modules:
            data = module.read_bytes()
            self.assertTrue(data, f"module is empty: {module}")
            line_count = data.count(b"\n")
            self.assertLess(
                line_count,
                MAX_MODULE_LINES,
                f"{module} has {line_count} lines (cap is {MAX_MODULE_LINES})",
            )


class DashboardBuildRejectsTest(unittest.TestCase):
    """Test 3: the builder rejects stale/tampered/invalid inputs cleanly."""

    def _sandbox(self) -> Path:
        """A disposable repo-shaped copy so the real tree is never touched."""
        tmp = Path(tempfile.mkdtemp(prefix="dashboard_build_test_"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        (tmp / "scripts").mkdir()
        shutil.copy2(BUILD_SCRIPT, tmp / "scripts" / BUILD_SCRIPT.name)
        shutil.copytree(DASHBOARD_DIR, tmp / "web" / "dashboard")
        return tmp, tmp / "scripts" / BUILD_SCRIPT.name

    def test_rejects_tampered_and_missing_dashboard_html(self) -> None:
        sandbox, script = self._sandbox()
        dashboard = sandbox / "dashboard.html"

        # Fresh sandbox has no dashboard.html yet -> --check must fail cleanly.
        missing = run_build(sandbox, script, "--check")
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("Run: bun scripts/build_dashboard.mjs", missing.stderr)

        # Build it, then tamper with it -> --check must fail cleanly.
        built = run_build(sandbox, script)
        self.assertEqual(built.returncode, 0, built.stderr)
        dashboard.write_bytes(dashboard.read_bytes() + b"\n")
        tampered = run_build(sandbox, script, "--check")
        self.assertNotEqual(tampered.returncode, 0)
        self.assertIn("Run: bun scripts/build_dashboard.mjs", tampered.stderr)

        # Rebuilding from the untouched sources restores it byte-for-byte.
        rebuilt = run_build(sandbox, script)
        self.assertEqual(rebuilt.returncode, 0, rebuilt.stderr)
        self.assertEqual(
            dashboard.read_bytes(),
            DASHBOARD_HTML.read_bytes(),
            "rebuilt sandbox output differs from the repo dashboard.html",
        )

    def test_rejects_missing_include_directive(self) -> None:
        sandbox, script = self._sandbox()
        template = sandbox / "web" / "dashboard" / "index.template.html"
        template.write_text(
            template.read_text().replace(
                "<!-- @include js/50-pwa-voice-livekit.js -->",
                "<!-- @include js/no-such-module.js -->",
            )
        )
        result = run_build(sandbox, script, "--check")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("js/no-such-module.js", result.stderr)

    def test_rejects_path_traversal_include(self) -> None:
        sandbox, script = self._sandbox()
        template = sandbox / "web" / "dashboard" / "index.template.html"
        template.write_text(
            template.read_text().replace(
                "<!-- @include js/50-pwa-voice-livekit.js -->",
                "<!-- @include ../../../dashboard.html -->",
            )
        )
        result = run_build(sandbox, script, "--check")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("escapes web/dashboard/", result.stderr)


if __name__ == "__main__":
    unittest.main()
