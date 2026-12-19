"""Tests for the auto GitHub issue pipeline.

Covers ``scripts/github_auto_issue.py`` (secret redaction, deterministic
fingerprints, dedup), ``scripts/github_issue_triage.py`` (area classification,
idempotent triage comments, queue/claim) and the two workflow YAML files
(they must parse cleanly and contain no unsafe shell interpolation of
untrusted issue titles/bodies).
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS_DIR = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS_DIR)

import github_auto_issue as auto_issue  # noqa: E402
import github_issue_triage as triage  # noqa: E402

WORKFLOW_CI = Path(ROOT) / ".github" / "workflows" / "ci-failure-issue.yml"
WORKFLOW_TRIAGE = Path(ROOT) / ".github" / "workflows" / "issue-auto-triage.yml"

FINGERPRINT_FORMAT_RE = re.compile(
    r"^<!-- auto-issue-fp:[a-z0-9-]+:[a-z0-9-]+:[0-9a-f]{12} -->$")


class FakeGh:
    """In-process ``gh`` double: records argv calls, serves canned JSON."""

    def __init__(self, issues=None, issue=None):
        self.issues = issues if issues is not None else []
        self.issue = issue if issue is not None else {}
        self.calls = []

    def __call__(self, args, stdin=None):
        args = [str(a) for a in args]
        self.calls.append((args, stdin))
        head = args[:2]
        if head == ["issue", "list"]:
            return json.dumps(self.issues)
        if head == ["issue", "view"]:
            return json.dumps(self.issue)
        if head == ["issue", "create"]:
            return "https://github.com/acme/peers/issues/42\n"
        return ""

    def args_of(self, *prefix):
        return [args for args, _ in self.calls if tuple(args[:len(prefix)]) == tuple(prefix)]

    def stdin_of(self, *prefix):
        return [stdin for args, stdin in self.calls
                if tuple(args[:len(prefix)]) == tuple(prefix)]


def labels_of_call(args):
    """Extract the values of every --label / --add-label flag from a gh argv list."""
    return [value for flag, value in zip(args, args[1:])
            if flag in ("--label", "--add-label")]


# ---------------------------------------------------------------------------
# Secret redaction
# ---------------------------------------------------------------------------

class SecretRedactionTest(unittest.TestCase):
    def test_redacts_openai_style_keys(self):
        text = "failed with token sk-abcdefghijklmnop123456 in scope"
        self.assertEqual(auto_issue.redact_secrets(text),
                         "failed with token ***REDACTED*** in scope")
        self.assertNotIn("sk-abcdefghijklmnop123456", auto_issue.redact_secrets(text))

    def test_redacts_ghp_tokens(self):
        text = "ghp_abcdefghijklmnopqrstuvwxyz123456 leaked in logs"
        self.assertNotIn("ghp_abcdefghijklmnopqrstuvwxyz123456",
                         auto_issue.redact_secrets(text))
        self.assertIn(auto_issue.REDACTED, auto_issue.redact_secrets(text))

    def test_redacts_github_pat_tokens(self):
        token = "github_pat_11ABCDEFG0abcdefghijklmnopqrstuvwxyz"
        self.assertNotIn(token, auto_issue.redact_secrets("auth " + token))

    def test_redacts_bearer_tokens_case_insensitive(self):
        for text in ("Bearer AbCdEf1234567890", "bearer AbCdEf1234567890"):
            redacted = auto_issue.redact_secrets(text)
            self.assertNotIn("AbCdEf1234567890", redacted)
            self.assertIn("REDACTED", redacted)
            self.assertTrue(redacted.lower().startswith("bearer"))

    def test_redacts_env_style_secrets(self):
        cases = {
            "CLAUDE_PEERS_HUB_TOKEN=supersecret123": "CLAUDE_PEERS_HUB_TOKEN=***REDACTED***",
            "api_key=hunter2secret": "api_key=***REDACTED***",
            "decision_api_key=abcd1234efgh": "decision_api_key=***REDACTED***",
            "export API_KEY=tok123456": "export API_KEY=***REDACTED***",
        }
        for raw, expected in cases.items():
            self.assertEqual(auto_issue.redact_secrets(raw), expected)

    def test_redacts_mixed_multiline_payload_once(self):
        raw = "\n".join([
            "CI failure log",
            "CLAUDE_PEERS_HUB_TOKEN=supersecret123",
            "Authorization: Bearer AbCdEf1234567890",
            "decision_api_key=abcd1234efgh",
            "ghp_abcdefghijklmnopqrstuvwxyz123456",
            "key sk-abcdefghijklmnop123456",
            "plain line stays",
        ])
        redacted = auto_issue.redact_secrets(raw)
        for secret in ("supersecret123", "AbCdEf1234567890", "abcd1234efgh",
                       "ghp_abcdefghijklmnopqrstuvwxyz123456",
                       "sk-abcdefghijklmnop123456"):
            self.assertNotIn(secret, redacted)
        self.assertIn("plain line stays", redacted)
        self.assertEqual(redacted.count(auto_issue.REDACTED), 5)

    def test_redact_handles_none_and_preserves_plain_text(self):
        self.assertEqual(auto_issue.redact_secrets(None), "")
        self.assertEqual(auto_issue.redact_secrets("all good"), "all good")


# ---------------------------------------------------------------------------
# Deterministic fingerprints
# ---------------------------------------------------------------------------

class FingerprintTest(unittest.TestCase):
    def test_format(self):
        marker = auto_issue.fingerprint("ci-failure", "Python Tests", "main")
        self.assertRegex(marker, FINGERPRINT_FORMAT_RE)

    def test_stable_for_identical_inputs(self):
        first = auto_issue.fingerprint("ci-failure", "Python Tests", "main")
        second = auto_issue.fingerprint("ci-failure", "Python Tests", "main")
        self.assertEqual(first, second)

    def test_differs_across_kind_branch_and_source(self):
        base = auto_issue.fingerprint("ci-failure", "Python Tests", "main")
        self.assertNotEqual(base, auto_issue.fingerprint("runtime-error", "Python Tests", "main"))
        self.assertNotEqual(base, auto_issue.fingerprint("ci-failure", "Python Tests", "dev"))
        self.assertNotEqual(base, auto_issue.fingerprint("ci-failure", "Rust HubBot CI", "main"))

    def test_slug_normalization_is_stable(self):
        noisy = auto_issue.fingerprint("ci-failure", "Python  Tests!!", "MAIN ")
        clean = auto_issue.fingerprint("ci-failure", "python tests", "main")
        self.assertEqual(noisy, clean)

    def test_rejects_invalid_kind(self):
        with self.assertRaises(ValueError):
            auto_issue.fingerprint("bad kind!", "x")

    def test_redacts_secrets_inside_marker_slug(self):
        marker = auto_issue.fingerprint("runtime-error", "hubbot-defect",
                                        "leak api_key=hunter2secret and sk-abcdefghijklmnop123456")
        for secret in ("hunter2secret", "sk-abcdefghijklmnop123456"):
            self.assertNotIn(secret, marker)
        self.assertIn("redacted", marker)
        self.assertRegex(marker, FINGERPRINT_FORMAT_RE)
        # redaction happens before slugging, so the redacted marker is stable
        self.assertEqual(
            marker,
            auto_issue.fingerprint("runtime-error", "hubbot-defect",
                                   "leak api_key=hunter2secret and sk-abcdefghijklmnop123456"))


# ---------------------------------------------------------------------------
# CI failure filing: dedup + creation
# ---------------------------------------------------------------------------

class CiFailureFilingTest(unittest.TestCase):
    BASE = dict(
        repo="acme/peers",
        workflow="Python Tests",
        run_id="123456",
        run_url="https://github.com/acme/peers/actions/runs/123456",
        head_sha="abcdef1234567890",
        branch="main",
        event="push",
        failed_jobs=["pytest"],
    )

    def test_creates_new_issue_when_no_open_match(self):
        gh = FakeGh(issues=[])
        result = auto_issue.file_ci_failure(
            runner=gh, log_excerpt="assert 1 == 2 failed", **self.BASE)
        self.assertEqual(result["action"], "created")
        creates = gh.args_of("issue", "create")
        self.assertEqual(len(creates), 1)
        self.assertEqual(
            set(labels_of_call(creates[0])), {"bug", "auto-reported", "ci-failure"})
        title = creates[0][creates[0].index("--title") + 1]
        self.assertIn("Python Tests", title)
        self.assertIn("main", title)
        body = gh.stdin_of("issue", "create")[0]
        self.assertIn(result["fingerprint"], body)
        self.assertIn("https://github.com/acme/peers/actions/runs/123456", body)
        self.assertIn("pytest", body)
        # labels are ensured to exist before creation (graceful best-effort)
        self.assertTrue(gh.args_of("label", "create"))

    def test_nightly_label_only_for_scheduled_runs(self):
        gh = FakeGh(issues=[])
        auto_issue.file_ci_failure(
            runner=gh, log_excerpt="", **dict(self.BASE, event="schedule"))
        labels = set(labels_of_call(gh.args_of("issue", "create")[0]))
        self.assertIn("nightly", labels)

        gh_push = FakeGh(issues=[])
        auto_issue.file_ci_failure(
            runner=gh_push, log_excerpt="", **dict(self.BASE, event="push"))
        labels = set(labels_of_call(gh_push.args_of("issue", "create")[0]))
        self.assertNotIn("nightly", labels)

    def test_recurrence_comment_when_open_issue_matches(self):
        marker = auto_issue.fingerprint("ci-failure", "Python Tests", "main")
        gh = FakeGh(issues=[{
            "number": 7, "title": "CI failure: Python Tests [main@fedcba9]",
            "body": "{0}\n\nfirst failure".format(marker),
            "labels": [{"name": "ci-failure"}],
        }])
        result = auto_issue.file_ci_failure(runner=gh, log_excerpt="again",
                                            **self.BASE)
        self.assertEqual(result["action"], "commented")
        self.assertEqual(result["issue"], 7)
        comments = gh.args_of("issue", "comment")
        self.assertEqual(len(comments), 1)
        self.assertEqual(comments[0][2], "7")
        self.assertEqual(gh.args_of("issue", "create"), [])
        body = gh.stdin_of("issue", "comment")[0]
        self.assertIn(marker, body)
        self.assertIn("Recurrence", body)

    def test_log_excerpt_is_redacted_and_bounded(self):
        huge_log = "x" * 20000 + "\nerror: token sk-abcdefghijklmnop123456\n" + "y" * 2000
        gh = FakeGh(issues=[])
        result = auto_issue.file_ci_failure(runner=gh, log_excerpt=huge_log, **self.BASE)
        self.assertEqual(result["action"], "created")
        body = gh.stdin_of("issue", "create")[0]
        self.assertNotIn("sk-abcdefghijklmnop123456", body)
        self.assertIn(auto_issue.REDACTED, body)
        self.assertLess(len(body), auto_issue.MAX_LOG_CHARS + 1500)

    def test_dry_run_never_calls_gh(self):
        gh = FakeGh(issues=[])
        result = auto_issue.file_ci_failure(
            runner=gh, dry_run=True, log_excerpt="boom", **self.BASE)
        self.assertEqual(result["action"], "dry-run")
        self.assertEqual(gh.calls, [])
        self.assertIn("Python Tests", result["title"])
        self.assertIn("bug", result["labels"])
        self.assertIn(result["fingerprint"], result["body"])

    def test_load_failed_jobs_from_file_and_objects(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
            json.dump(["job-a", {"name": "job-b"}], handle)
            path = handle.name
        try:
            self.assertEqual(auto_issue.load_failed_jobs("@" + path), ["job-a", "job-b"])
        finally:
            os.unlink(path)
        self.assertEqual(auto_issue.load_failed_jobs('["x"]'), ["x"])
        self.assertEqual(auto_issue.load_failed_jobs(None), [])
        with self.assertRaises(ValueError):
            auto_issue.load_failed_jobs("not json")


# ---------------------------------------------------------------------------
# Runtime error filing
# ---------------------------------------------------------------------------

class RuntimeErrorFilingTest(unittest.TestCase):
    def test_creates_new_issue_with_redacted_detail(self):
        gh = FakeGh(issues=[])
        detail = "broker crashed\napi_key=hunter2secret\nstack: TypeError"
        result = auto_issue.file_runtime_error(
            repo="acme/peers", source="peers-hubbot", summary="turn loop died",
            detail=detail, severity="critical", runner=gh)
        self.assertEqual(result["action"], "created")
        creates = gh.args_of("issue", "create")
        self.assertEqual(len(creates), 1)
        self.assertEqual(set(labels_of_call(creates[0])),
                         {"bug", "auto-reported", "runtime-error"})
        title = creates[0][creates[0].index("--title") + 1]
        self.assertIn("peers-hubbot", title)
        self.assertIn("turn loop died", title)
        body = gh.stdin_of("issue", "create")[0]
        self.assertNotIn("hunter2secret", body)
        self.assertIn("api_key=***REDACTED***", body)
        self.assertIn("critical", body)
        self.assertIn(result["fingerprint"], body)

    def test_recurrence_comment_when_open_issue_matches(self):
        marker = auto_issue.fingerprint("runtime-error", "broker", "turn loop died")
        gh = FakeGh(issues=[{
            "number": 31, "title": "Runtime error: broker: turn loop died",
            "body": marker + "\nfirst report", "labels": [{"name": "runtime-error"}],
        }])
        result = auto_issue.file_runtime_error(
            repo="acme/peers", source="broker", summary="turn loop died",
            detail="same again", runner=gh)
        self.assertEqual(result["action"], "commented")
        self.assertEqual(result["issue"], 31)
        self.assertEqual(len(gh.args_of("issue", "comment")), 1)
        self.assertEqual(gh.args_of("issue", "create"), [])

    def test_fingerprint_separates_sources(self):
        first = auto_issue.fingerprint("runtime-error", "broker", "turn loop died")
        second = auto_issue.fingerprint("runtime-error", "canary", "turn loop died")
        self.assertNotEqual(first, second)

    def test_dry_run_and_validation(self):
        gh = FakeGh(issues=[])
        result = auto_issue.file_runtime_error(
            repo="acme/peers", source="canary", summary="probe failed",
            detail="detail", dry_run=True, runner=gh)
        self.assertEqual(result["action"], "dry-run")
        self.assertEqual(gh.calls, [])
        with self.assertRaises(ValueError):
            auto_issue.file_runtime_error(repo="acme/peers", source="", summary="x",
                                          runner=gh)
        with self.assertRaises(ValueError):
            auto_issue.file_runtime_error(repo="not a repo", source="s", summary="x",
                                          runner=gh)

    def test_hubbot_defect_source_adds_hubbot_defect_label(self):
        gh = FakeGh(issues=[])
        result = auto_issue.file_runtime_error(
            repo="acme/peers", source="hubbot-defect", summary="ledger row 12 failed",
            detail="api_key=hunter2secret", runner=gh)
        self.assertEqual(result["action"], "created")
        labels = set(labels_of_call(gh.args_of("issue", "create")[0]))
        self.assertEqual(labels, {"bug", "auto-reported", "runtime-error", "hubbot-defect"})
        # the dedicated label is ensured to exist before creation
        label_creates = gh.args_of("label", "create")
        self.assertTrue(any("hubbot-defect" in args for args in label_creates))
        body = gh.stdin_of("issue", "create")[0]
        self.assertNotIn("hunter2secret", body)
        self.assertIn("api_key=***REDACTED***", body)

    def test_hubbot_defect_label_only_for_hubbot_defect_source(self):
        gh = FakeGh(issues=[])
        auto_issue.file_runtime_error(repo="acme/peers", source="broker",
                                     summary="turn loop died", runner=gh)
        labels = set(labels_of_call(gh.args_of("issue", "create")[0]))
        self.assertNotIn("hubbot-defect", labels)
        # case-insensitive match still tags the channel
        gh2 = FakeGh(issues=[])
        auto_issue.file_runtime_error(repo="acme/peers", source="HubBot-Defect",
                                     summary="turn loop died", runner=gh2)
        self.assertIn("hubbot-defect",
                      set(labels_of_call(gh2.args_of("issue", "create")[0])))


# ---------------------------------------------------------------------------
# sync-hub-defects CLI: pending hub ledger rows → GitHub issues → PATCH filed
# ---------------------------------------------------------------------------

class FakeHubTransport:
    """In-process hub double for sync-hub-defects (records GET/PATCH calls)."""

    def __init__(self, defects, list_status=200):
        self.defects = defects
        self.list_status = list_status
        self.calls = []

    def __call__(self, method, url, token, payload=None):
        self.calls.append((method, url, token, payload))
        if method == "GET":
            if self.list_status != 200:
                return self.list_status, {"ok": False, "error": "boom"}
            return 200, {"ok": True, "defects": self.defects}
        return 200, {"ok": True, "defect": {"id": 1, "status": "filed"}}


def _hub_defect_row(defect_id, summary, **extra):
    row = {
        "id": defect_id,
        "fingerprint": "hubbot-defect:hubbot-tool-error:send_message:{0:012x}".format(defect_id),
        "source": "hubbot-tool-error",
        "tool_name": "send_message",
        "summary": summary,
        "detail": "room target missing",
        "occurrences": 2,
        "status": "pending",
        "github_issue_number": None,
        "github_issue_url": None,
        "created_at": "2026-11-24T00:00:00.000Z",
        "updated_at": "2026-11-24T00:01:00.000Z",
    }
    row.update(extra)
    return row


class SyncHubDefectsTest(unittest.TestCase):
    def test_parser_has_sync_subcommand_with_defaults(self):
        parser = auto_issue.build_parser()
        args = parser.parse_args(["sync-hub-defects", "--hub-url", "http://hub.test"])
        self.assertEqual(args.repo, "insightflo/openhubbot")
        self.assertEqual(args.limit, 20)
        self.assertEqual(args.hub_token, "")
        self.assertFalse(args.dry_run)

    def test_sync_files_pending_defects_and_patches_filed(self):
        hub = FakeHubTransport([_hub_defect_row(1, "peer id unknown")])
        gh = FakeGh(issues=[])
        result = auto_issue.sync_hub_defects(
            hub_url="http://hub.test", hub_token="tok", repo="insightflo/openhubbot",
            runner=gh, hub_request=hub)
        self.assertEqual(result["action"], "synced")
        self.assertEqual(result["pending"], 1)
        entry = result["results"][0]
        self.assertEqual(entry["action"], "created")
        self.assertTrue(entry["patched"])
        # filed with the hubbot-defect label set
        labels = set(labels_of_call(gh.args_of("issue", "create")[0]))
        self.assertIn("hubbot-defect", labels)
        # PATCHed back to the ledger with issue number + url
        patch = [call for call in hub.calls if call[0] == "PATCH"][0]
        self.assertEqual(patch[1], "http://hub.test/api/hubbot/defects/1")
        self.assertEqual(patch[2], "tok")
        self.assertEqual(patch[3], {
            "status": "filed",
            "github_issue_number": 42,
            "github_issue_url": "https://github.com/acme/peers/issues/42",
        })

    def test_sync_dry_run_never_calls_gh_or_patches_hub(self):
        hub = FakeHubTransport([_hub_defect_row(1, "peer id unknown")])
        gh = FakeGh(issues=[])
        result = auto_issue.sync_hub_defects(
            hub_url="http://hub.test", hub_token="tok", dry_run=True,
            runner=gh, hub_request=hub)
        self.assertEqual(result["action"], "dry-run")
        self.assertEqual(gh.calls, [])
        self.assertEqual([call[0] for call in hub.calls], ["GET"])
        self.assertIn("hubbot-defect", result["results"][0]["labels"])

    def test_sync_raises_on_hub_error_and_bad_args(self):
        hub = FakeHubTransport([], list_status=500)
        with self.assertRaises(auto_issue.GhError):
            auto_issue.sync_hub_defects(hub_url="http://hub.test", hub_token="tok",
                                        runner=FakeGh(), hub_request=hub)
        for bad in ({"hub_url": ""}, {"hub_url": "ftp://nope"},
                    {"hub_url": "http://hub.test", "repo": "no slash"},
                    {"hub_url": "http://hub.test", "limit": -1}):
            with self.assertRaises(ValueError):
                auto_issue.sync_hub_defects(hub_request=hub, **bad)


# ---------------------------------------------------------------------------
# Triage engine: analyze_issue
# ---------------------------------------------------------------------------

RUST_BODY = (
    "cargo test --workspace failed in services/hubbot-rust\n"
    "error at services/hubbot-rust/src/policy.rs:42\n"
    "tests/test_hubbot_rsi_suite.py::test_policy_core also failing"
)
BROKER_BODY = (
    "broker.remote-hub.ts crashed: TypeError in hubbot_ops.ts\n"
    "broker connection reset while handling hubbot_shared.ts helpers"
)
WEB_BODY = (
    "web/dashboard section renders blank\n"
    "dashboard.html 404 after bun scripts/build_dashboard.mjs --check"
)
MOBILE_BODY = (
    "apps/mobile/lib/main.dart widget test failure\n"
    "flutter test exits 1 on android apk build"
)
CI_BODY = (
    "CI failure in .github/workflows/python-tests.yml\n"
    "failed job pytest: tests/test_broker_aliases.py::test_broker_aliases failed"
)


class AnalyzeIssueTest(unittest.TestCase):
    def test_classifies_rust_area(self):
        result = triage.analyze_issue("Rust CI failure", RUST_BODY)
        self.assertIn("area:rust", result["areas"])

    def test_classifies_broker_area(self):
        result = triage.analyze_issue("broker down", BROKER_BODY)
        self.assertIn("area:broker", result["areas"])
        self.assertIn("broker.remote-hub.ts", result["file_paths"])
        self.assertIn("hubbot_ops.ts", result["file_paths"])

    def test_classifies_web_area(self):
        result = triage.analyze_issue("dashboard broken", WEB_BODY)
        self.assertIn("area:web", result["areas"])

    def test_classifies_mobile_area(self):
        result = triage.analyze_issue("apk build failure", MOBILE_BODY)
        self.assertIn("area:mobile", result["areas"])
        self.assertIn("apps/mobile/lib/main.dart", result["file_paths"])

    def test_classifies_ci_area(self):
        result = triage.analyze_issue("Python Tests failed", CI_BODY)
        self.assertIn("area:ci", result["areas"])
        self.assertIn(".github/workflows/python-tests.yml", result["file_paths"])
        self.assertIn("tests/test_broker_aliases.py", result["file_paths"])

    def test_multi_area_and_extraction(self):
        result = triage.analyze_issue("Rust CI failure", RUST_BODY)
        self.assertIn("area:ci", result["areas"])
        self.assertIn("services/hubbot-rust/src/policy.rs", result["file_paths"])
        self.assertIn("test_policy_core", result["test_names"])

    def test_area_commands_are_static_templates(self):
        rust = triage.analyze_issue("Rust CI failure", RUST_BODY)
        self.assertTrue(any("cargo test --workspace" in c for c in rust["verify_commands"]))
        self.assertTrue(any("pytest -q" in c for c in rust["verify_commands"]))

        mobile = triage.analyze_issue("apk build failure", MOBILE_BODY)
        self.assertTrue(any("flutter test" in c for c in mobile["verify_commands"]))

        web = triage.analyze_issue("dashboard broken", WEB_BODY)
        self.assertTrue(any(c == "bun scripts/build_dashboard.mjs --check"
                            for c in web["verify_commands"]))

    def test_comment_is_structured_and_tagged(self):
        result = triage.analyze_issue("Rust CI failure", RUST_BODY)
        comment = result["comment"]
        self.assertIn(triage.TRIAGE_MARKER, comment)
        self.assertIn("Automated triage", comment)
        self.assertIn("area:rust", comment)
        self.assertIn("cargo test --workspace", comment)
        self.assertIn("Mentioned files", comment)

    def test_labels_to_add_includes_needs_fix_unless_in_progress(self):
        result = triage.analyze_issue("Rust CI failure", RUST_BODY, ["bug"])
        self.assertIn("needs-fix", result["labels_to_add"])
        self.assertIn("area:rust", result["labels_to_add"])

        busy = triage.analyze_issue("Rust CI failure", RUST_BODY, ["in-progress"])
        self.assertNotIn("needs-fix", busy["labels_to_add"])

        wont = triage.analyze_issue("Rust CI failure", RUST_BODY, ["wontfix"])
        self.assertNotIn("needs-fix", wont["labels_to_add"])

    def test_untrusted_text_is_not_interpolated_anywhere(self):
        malicious = "rm -rf /; $(reboot); `echo pwned` {{ }} <!-- -->"
        result = triage.analyze_issue("title " + malicious, "body " + malicious)
        self.assertEqual(result["areas"], [])
        self.assertIn(triage.TRIAGE_MARKER, result["comment"])

    def test_idempotency_marker_detection(self):
        comment = triage.analyze_issue("x", "y")["comment"]
        self.assertTrue(triage.has_triage_comment([{"body": comment}]))
        self.assertFalse(triage.has_triage_comment([{"body": "unrelated"}]))
        self.assertFalse(triage.has_triage_comment([]))


# ---------------------------------------------------------------------------
# Triage actions: triage / queue / claim
# ---------------------------------------------------------------------------

class TriageActionsTest(unittest.TestCase):
    def _issue(self, body, labels, comments):
        return {
            "number": 7,
            "title": "Rust CI failure",
            "body": body,
            "labels": [{"name": name} for name in labels],
            "comments": comments,
        }

    def test_triage_applies_labels_and_posts_comment(self):
        gh = FakeGh(issue=self._issue(RUST_BODY, ["bug"], []))
        result = triage.triage_issue("acme/peers", "7", runner=gh)
        self.assertEqual(result["action"], "triaged")
        edits = gh.args_of("issue", "edit")
        self.assertEqual(len(edits), 1)
        added = labels_of_call(edits[0])
        self.assertIn("area:rust", added)
        self.assertIn("needs-fix", added)
        comments = gh.args_of("issue", "comment")
        self.assertEqual(len(comments), 1)
        body = gh.stdin_of("issue", "comment")[0]
        self.assertIn(triage.TRIAGE_MARKER, body)
        self.assertIn("cargo test --workspace", body)

    def test_triage_skips_comment_when_marker_already_present(self):
        existing = triage.analyze_issue("Rust CI failure", RUST_BODY)["comment"]
        gh = FakeGh(issue=self._issue(RUST_BODY, ["bug", "area:rust"],
                                      [{"body": existing}]))
        result = triage.triage_issue("acme/peers", "7", runner=gh)
        self.assertEqual(result["action"], "triaged")
        self.assertFalse(result["comment_posted"])
        self.assertEqual(gh.args_of("issue", "comment"), [])

    def test_triage_does_not_add_needs_fix_for_in_progress(self):
        gh = FakeGh(issue=self._issue(RUST_BODY, ["bug", "in-progress"], []))
        triage.triage_issue("acme/peers", "7", runner=gh)
        added = labels_of_call(gh.args_of("issue", "edit")[0])
        self.assertNotIn("needs-fix", added)
        self.assertIn("area:rust", added)

    def test_triage_validates_issue_number_and_repo(self):
        gh = FakeGh()
        with self.assertRaises(ValueError):
            triage.triage_issue("acme/peers", "7; rm -rf /", runner=gh)
        with self.assertRaises(ValueError):
            triage.triage_issue("acme/peers", "abc", runner=gh)
        with self.assertRaises(ValueError):
            triage.triage_issue("https://evil/acme", "7", runner=gh)
        self.assertEqual(gh.calls, [])

    def test_queue_prioritizes_ci_and_runtime_errors(self):
        issues = [
            {"number": 5, "title": "plain needs-fix", "labels": [{"name": "needs-fix"}]},
            {"number": 12, "title": "CI failure", "labels": [{"name": "ci-failure"},
                                                             {"name": "auto-reported"}]},
            {"number": 3, "title": "claimed", "labels": [{"name": "auto-reported"},
                                                         {"name": "in-progress"}]},
            {"number": 9, "title": "no trigger", "labels": [{"name": "bug"}]},
            {"number": 2, "title": "runtime error", "labels": [{"name": "runtime-error"},
                                                               {"name": "needs-fix"}]},
        ]
        gh = FakeGh(issues=issues)
        queue = triage.queue_issues("acme/peers", runner=gh)
        self.assertEqual([item["number"] for item in queue], [2, 12, 5])
        self.assertEqual(queue[0]["priority"], 0)
        self.assertEqual(queue[2]["priority"], 1)

    def test_claim_labels_in_progress_and_suggests_branch(self):
        gh = FakeGh()
        result = triage.claim_issue("acme/peers", "7", "peers-리드", runner=gh)
        self.assertEqual(result["action"], "claimed")
        self.assertEqual(result["branch"], "fix/issue-7")
        added = labels_of_call(gh.args_of("issue", "edit")[0])
        self.assertEqual(added, ["in-progress"])
        body = gh.stdin_of("issue", "comment")[0]
        self.assertIn("fix/issue-7", body)
        self.assertIn("peers-리드", body)

    def test_claim_sanitizes_agent_name(self):
        gh = FakeGh()
        triage.claim_issue("acme/peers", "7", "agent\n`rm -rf`", runner=gh)
        body = gh.stdin_of("issue", "comment")[0]
        self.assertNotIn("\n`rm", body)
        self.assertIn("agent", body)

    def test_claim_dry_run_makes_no_calls(self):
        gh = FakeGh()
        result = triage.claim_issue("acme/peers", "7", "dgate", dry_run=True, runner=gh)
        self.assertEqual(result["action"], "dry-run")
        self.assertEqual(gh.calls, [])


# ---------------------------------------------------------------------------
# Workflow YAML: parse + no unsafe interpolation
# ---------------------------------------------------------------------------

def load_workflow(path):
    with open(path, "r", encoding="utf-8") as handle:
        text = handle.read()
    document = yaml.safe_load(text)
    # pyyaml parses the unquoted `on:` key as boolean True.
    trigger = document.get("on") if isinstance(document.get("on"), dict) else document.get(True)
    return text, document, trigger


class CiFailureWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.text, self.document, self.trigger = load_workflow(WORKFLOW_CI)

    def test_parses_cleanly(self):
        self.assertIsInstance(self.document, dict)

    def test_triggers_on_completed_workflow_runs(self):
        self.assertEqual(self.trigger["workflow_run"]["types"], ["completed"])
        self.assertEqual(self.trigger["workflow_run"]["workflows"], [
            "Python Tests",
            "Rust HubBot CI",
            "HubBot RSI Regression Suite",
            "Build Mobile App (Android APK)",
            "Release peers CLI",
            "Publish Docker Image",
        ])

    def test_permissions(self):
        permissions = self.document["permissions"]
        self.assertEqual(permissions, {"issues": "write", "actions": "read",
                                       "contents": "read"})

    def test_condition_targets_failed_main_or_scheduled_runs(self):
        job = self.document["jobs"]["file-issue"]
        condition = " ".join(job["if"].split())
        self.assertIn("github.event.workflow_run.conclusion == 'failure'", condition)
        self.assertIn("github.event.workflow_run.head_branch == 'main'", condition)
        self.assertIn("github.event.workflow_run.event == 'schedule'", condition)

    def test_invokes_auto_issue_script(self):
        job = self.document["jobs"]["file-issue"]
        runs = []
        for step in job["steps"]:
            run = step.get("run") or ""
            if "github_auto_issue.py" in run:
                runs.append(run)
        self.assertEqual(len(runs), 1)
        self.assertIn("ci-failure", runs[0])
        self.assertIn("--failed-jobs-json @/tmp/failed_jobs.json", runs[0])
        self.assertIn("--log-file /tmp/failed.log", runs[0])

    def test_no_issue_title_or_body_interpolation(self):
        self.assertNotIn("github.event.issue", self.text)


class IssueAutoTriageWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.text, self.document, self.trigger = load_workflow(WORKFLOW_TRIAGE)

    def test_parses_cleanly(self):
        self.assertIsInstance(self.document, dict)

    def test_triggers(self):
        self.assertEqual(self.trigger["issues"]["types"], ["opened", "labeled"])
        dispatch = self.trigger["workflow_dispatch"]
        self.assertIn("issue_number", dispatch["inputs"])
        self.assertTrue(dispatch["inputs"]["issue_number"]["required"])

    def test_permissions(self):
        self.assertEqual(self.document["permissions"],
                         {"issues": "write", "contents": "read"})

    def test_condition_runs_on_open_or_relevant_labels_only(self):
        job = self.document["jobs"]["triage"]
        condition = " ".join(job["if"].split())
        self.assertIn("github.event_name == 'workflow_dispatch'", condition)
        self.assertIn("github.event.action == 'opened'", condition)
        self.assertIn("github.event.action == 'labeled'", condition)
        self.assertIn("github.event.label.name == 'needs-triage'", condition)
        self.assertIn("github.event.label.name == 'auto-reported'", condition)

    def test_passes_issue_number_only(self):
        job = self.document["jobs"]["triage"]
        triage_steps = [s for s in job["steps"] if "github_issue_triage.py" in (s.get("run") or "")]
        self.assertEqual(len(triage_steps), 1)
        step = triage_steps[0]
        self.assertIn("--issue", step["run"])
        self.assertIn("ISSUE_NUMBER", step["run"])
        env = step["env"]
        self.assertIn("ISSUE_NUMBER", env)
        self.assertIn("${{ github.event.issue.number", env["ISSUE_NUMBER"])

    def test_no_unsafe_title_or_body_interpolation(self):
        for forbidden in ("github.event.issue.title", "github.event.issue.body",
                          "${{ github.event.issue.title }}",
                          "${{ github.event.issue.body }}"):
            self.assertNotIn(forbidden, self.text)
        # Number-only handoff from the issues event.
        self.assertIn("${{ github.event.issue.number", self.text)


if __name__ == "__main__":
    unittest.main()
