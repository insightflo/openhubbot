#!/usr/bin/env python3
"""Auto-file deduplicated, secret-safe GitHub issues for CI failures and runtime errors.

Stage 1 of the auto-issue pipeline ("오류 발생건은 자동으로 깃허브 이슈 등록"):

* ``ci-failure``      — invoked from ``.github/workflows/ci-failure-issue.yml`` when a
  monitored workflow fails on ``main`` or on a scheduled (nightly) run.
* ``runtime-error``   — invoked by ops canaries / bridge processes when a runtime error
  is observed (broker, peers-hubbot, canary, mobile, ...).
* ``sync-hub-defects``— pulls pending ``hubbot_defect_reports`` rows from a peers hub
  broker, files each as a ``hubbot-defect`` issue (deduplicated by fingerprint)
  and PATCHes the ledger rows back to ``filed``.

Guarantees:

* Pure stdlib (targets Python 3.10+, runs on 3.9+); zero extra dependencies.
* Every byte that can reach GitHub passes through :func:`redact_secrets` first.
* Deterministic fingerprints (``<!-- auto-issue-fp:<kind>:<slug>:<hash12> -->``) mean
  identical failures append a short recurrence comment instead of opening duplicate
  issues (loop-proof: recurrence comments also carry the fingerprint marker).
* ``gh`` is only ever invoked with an argv list (never through a shell) and issue
  bodies travel via stdin (``--body-file -``), so untrusted CI logs / summaries can
  never perform shell injection or blow up argument limits.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

__version__ = "1.1.0"

REDACTED = "***REDACTED***"

FINGERPRINT_TEMPLATE = "<!-- auto-issue-fp:{kind}:{slug}:{hash12} -->"
FINGERPRINT_RE = re.compile(
    r"^<!-- auto-issue-fp:(?P<kind>[a-z0-9-]+):(?P<slug>[a-z0-9-]*):(?P<hash>[0-9a-f]{12}) -->$"
)
KIND_RE = re.compile(r"^[a-z0-9-]+$")

# Bounded payloads: keep filed issues small even when logs are huge.
MAX_LOG_CHARS = 6000
MAX_LOG_LINES = 80
MAX_DETAIL_CHARS = 6000
MAX_FAILED_JOBS = 25
MAX_TITLE_CHARS = 110
OPEN_ISSUE_LIMIT = 300

CI_FAILURE_LABELS = ("bug", "auto-reported", "ci-failure")
RUNTIME_ERROR_LABELS = ("bug", "auto-reported", "runtime-error")
HUBBOT_DEFECT_LABEL = "hubbot-defect"
NIGHTLY_LABEL = "nightly"

# `sync-hub-defects` defaults: the peers hub defect ledger and the GitHub repo
# that HubBot improvement issues are filed against.
DEFAULT_HUBBOT_DEFECT_REPO = "insightflo/openhubbot"
HUB_DEFECT_LIST_DEFAULT_LIMIT = 20
HUB_DEFECT_LIST_MAX_LIMIT = 200

LABEL_SPECS = {
    "bug": ("d73a4a", "Something isn't working"),
    "auto-reported": ("5319e7", "Automatically filed by automation"),
    "ci-failure": ("b60205", "Continuous integration failure"),
    "runtime-error": ("e99695", "Runtime error report"),
    "nightly": ("006b75", "Nightly / scheduled run"),
    "hubbot-defect": ("bfd4f2", "HubBot runtime defect (ledger-synced)"),
}


# ---------------------------------------------------------------------------
# Secret redaction (runs before anything can touch GitHub)
# ---------------------------------------------------------------------------

_BEARER_RE = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}")
_ENV_SECRET_RE = re.compile(
    r"(?i)\b(claude_peers_hub_token|decision_api_key|api_key)(\s*=\s*)[^\s\r\n\"'`]+"
)
_OPENAI_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}")
_GHP_KEY_RE = re.compile(r"\bghp_[A-Za-z0-9]{20,}")
_GITHUB_PAT_RE = re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}")


def redact_secrets(text):
    """Return *text* with known secret shapes replaced by a redaction placeholder.

    Handles ``sk-*``, ``ghp_*``, ``github_pat_*``, ``Bearer <token>`` and
    ``KEY=value`` style secrets (``CLAUDE_PEERS_HUB_TOKEN``, ``api_key``,
    ``decision_api_key``). ``None`` is normalized to an empty string.
    """
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    text = _ENV_SECRET_RE.sub(lambda m: m.group(1) + m.group(2) + REDACTED, text)
    text = _BEARER_RE.sub(lambda m: m.group(1) + " " + REDACTED, text)
    text = _OPENAI_KEY_RE.sub(REDACTED, text)
    text = _GHP_KEY_RE.sub(REDACTED, text)
    text = _GITHUB_PAT_RE.sub(REDACTED, text)
    return text


# ---------------------------------------------------------------------------
# Deterministic fingerprints
# ---------------------------------------------------------------------------

def normalize_slug(text):
    """Collapse *text* into a lowercase, dash-separated slug (bounded length)."""
    slug = re.sub(r"[^a-z0-9]+", "-", str(text or "").strip().lower())
    return slug.strip("-")[:60] or "unknown"


def fingerprint(kind, *parts):
    """Build the deterministic fingerprint marker ``<!-- auto-issue-fp:... -->``.

    The marker embeds the kind, a readable slug and a 12-hex-char digest of
    ``kind + slug`` so identical failures map to the exact same marker string.
    Every part passes through :func:`redact_secrets` first so no secret shape
    can survive inside the marker comment that lands in the issue body.
    """
    kind = str(kind or "").strip()
    if not KIND_RE.match(kind):
        raise ValueError("invalid fingerprint kind: {0!r}".format(kind))
    slug = normalize_slug("-".join(redact_secrets(str(p)) for p in parts if p))
    digest = hashlib.sha256(("{0}\n{1}".format(kind, slug)).encode("utf-8")).hexdigest()[:12]
    marker = FINGERPRINT_TEMPLATE.format(kind=kind, slug=slug, hash12=digest)
    if not FINGERPRINT_RE.match(marker):  # self-check of the marker contract
        raise AssertionError("fingerprint marker malformed: {0!r}".format(marker))
    return marker


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

def bound_excerpt(text, max_chars=MAX_LOG_CHARS, max_lines=MAX_LOG_LINES):
    """Redact and bound *text* (tail-kept) so issue bodies stay small."""
    text = redact_secrets(text)
    if not text:
        return ""
    if len(text) > max_chars:
        text = text[-max_chars:]
    lines = text.splitlines()
    if len(lines) > max_lines:
        lines = lines[-max_lines:]
        text = "\n".join(lines)
    return text.strip()


def utc_now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _short_sha(head_sha):
    sha = str(head_sha or "").strip()
    return sha[:7] if sha else "unknown"


def _clip(text, limit):
    text = redact_secrets(str(text or "").strip())
    return text if len(text) <= limit else text[: limit - 1] + "…"


# ---------------------------------------------------------------------------
# gh CLI plumbing (argv-list only, never a shell)
# ---------------------------------------------------------------------------

class GhError(RuntimeError):
    """Raised when a ``gh`` invocation fails; the message is secret-redacted."""


def run_gh(args, stdin=None):
    """Run ``gh`` with an argv list and return stdout (raises :class:`GhError`)."""
    cmd = ["gh", *[str(a) for a in args]]
    try:
        proc = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=180)
    except FileNotFoundError:
        raise GhError("GitHub CLI (gh) not found in PATH")
    except subprocess.TimeoutExpired:
        raise GhError("gh command timed out: {0}".format(" ".join(cmd[:4])))
    if proc.returncode != 0:
        detail = redact_secrets((proc.stderr or "").strip())[:400]
        raise GhError("gh exited {0}: {1}".format(proc.returncode, detail))
    return proc.stdout


def list_open_issues(repo, runner):
    out = runner(["issue", "list", "--repo", repo, "--state", "open",
                  "--json", "number,title,body,labels", "--limit", str(OPEN_ISSUE_LIMIT)])
    try:
        issues = json.loads(out or "[]")
    except json.JSONDecodeError as exc:
        raise GhError("could not parse `gh issue list` output: {0}".format(exc))
    return [i for i in issues if isinstance(i, dict)]


def find_issue_by_fingerprint(repo, marker, runner):
    """Return the lowest-number open issue whose body contains *marker*, else None."""
    matches = [i for i in list_open_issues(repo, runner) if marker in (i.get("body") or "")]
    if not matches:
        return None
    return min(matches, key=lambda i: i.get("number") or 0)


def ensure_labels_exist(repo, labels, runner):
    """Best-effort creation of *labels* (existing ones are re-created harmlessly)."""
    for name in labels:
        color, description = LABEL_SPECS.get(name, ("ededed", "Auto-issue pipeline label"))
        try:
            runner(["label", "create", name, "--repo", repo,
                    "--color", color, "--description", description, "--force"])
        except GhError as exc:  # graceful ignore: label may exist / no permission
            print("warning: could not ensure label {0!r}: {1}".format(name, exc), file=sys.stderr)


def create_issue(repo, title, body, labels, runner):
    args = ["issue", "create", "--repo", repo, "--title", title, "--body-file", "-"]
    for label in labels:
        args += ["--label", label]
    return runner(args, stdin=body).strip()


def comment_issue(repo, number, body, runner):
    return runner(["issue", "comment", str(number), "--repo", repo, "--body-file", "-"],
                  stdin=body).strip()


# ---------------------------------------------------------------------------
# Issue body builders
# ---------------------------------------------------------------------------

def build_ci_failure_title(workflow, branch, head_sha):
    title = "CI failure: {0} [{1}@{2}]".format(
        _clip(workflow, 60), _clip(branch or "unknown", 40), _short_sha(head_sha))
    return _clip(title, MAX_TITLE_CHARS)


def build_ci_failure_body(marker, workflow, run_id, run_url, head_sha, branch, event,
                          failed_jobs, log_excerpt):
    jobs = [redact_secrets(str(j).strip()) for j in (failed_jobs or []) if str(j).strip()]
    jobs = jobs[:MAX_FAILED_JOBS]
    jobs_line = ", ".join("`{0}`".format(j) for j in jobs) if jobs else "_none reported_"
    excerpt = bound_excerpt(log_excerpt)
    excerpt_block = excerpt if excerpt else "_no failed log excerpt available_"
    lines = [
        marker,
        "",
        "## CI failure: {0}".format(_clip(workflow, 80)),
        "",
        "- **Workflow:** {0}".format(_clip(workflow, 80)),
        "- **Run:** [{0}]({1})".format(run_id or "latest", run_url or "(no run url)"),
        "- **Branch / SHA:** `{0}` @ `{1}`".format(_clip(branch or "unknown", 60), _short_sha(head_sha)),
        "- **Event:** {0}".format(_clip(event or "unknown", 30)),
        "- **Failed jobs:** {0}".format(jobs_line),
        "",
        "### Failed log excerpt (redacted, bounded)",
        "",
        "```",
        excerpt_block,
        "```",
        "",
        "_Automatically filed by the `CI Failure Issue` workflow. This issue is matched "
        "by the fingerprint above; identical future failures on the same branch will be "
        "appended as comments instead of opening duplicates._",
    ]
    return "\n".join(lines)


def build_runtime_error_title(source, summary):
    title = "Runtime error: {0}: {1}".format(_clip(source, 30), _clip(summary, 70))
    return _clip(title, MAX_TITLE_CHARS)


def build_runtime_error_body(marker, source, summary, severity, detail):
    detail = bound_excerpt(detail, max_chars=MAX_DETAIL_CHARS)
    detail_block = detail if detail else "_no detail provided_"
    lines = [
        marker,
        "",
        "## Runtime error: {0}".format(_clip(source, 60)),
        "",
        "- **Source:** {0}".format(_clip(source, 60)),
        "- **Severity:** {0}".format(_clip(severity or "unspecified", 30)),
        "- **Summary:** {0}".format(_clip(summary, 200)),
        "",
        "### Detail (redacted, bounded)",
        "",
        "```",
        detail_block,
        "```",
        "",
        "_Automatically filed via `scripts/github_auto_issue.py runtime-error`. "
        "Identical reports deduplicate into comments on this issue._",
    ]
    return "\n".join(lines)


def build_recurrence_comment(marker, run_url, failed_jobs, note):
    jobs = [redact_secrets(str(j).strip()) for j in (failed_jobs or []) if str(j).strip()]
    jobs = jobs[:MAX_FAILED_JOBS]
    jobs_line = ", ".join("`{0}`".format(j) for j in jobs) if jobs else "_none reported_"
    lines = [
        marker,
        "",
        "🔁 **Recurrence** — this failure fingerprint matched again ({0}).".format(utc_now_iso()),
        "",
        "- **Run:** {0}".format(run_url or "(no run url)"),
        "- **Failed jobs:** {0}".format(jobs_line),
        "- **Note:** {0}".format(_clip(note, 200)),
        "",
        "_Deduplicated automatically: no new issue was created._",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Filing flows (shared by CLI and tests)
# ---------------------------------------------------------------------------

def file_ci_failure(repo, workflow, run_id="", run_url="", head_sha="", branch="",
                    event="", failed_jobs=None, log_excerpt="", dry_run=False, runner=None):
    """File (or dedup-comment) a CI failure issue. Returns an action summary dict."""
    _runner = runner or run_gh
    repo = _validate_repo(repo)
    failed_jobs = [str(j) for j in (failed_jobs or [])]
    marker = fingerprint("ci-failure", workflow, branch)
    title = build_ci_failure_title(workflow, branch, head_sha)
    labels = list(CI_FAILURE_LABELS)
    if str(event or "").strip().lower() == "schedule":
        labels.append(NIGHTLY_LABEL)
    body = build_ci_failure_body(marker, workflow, run_id, run_url, head_sha,
                                 branch, event, failed_jobs, log_excerpt)

    if dry_run:
        return {"action": "dry-run", "repo": repo, "title": title, "body": body,
                "labels": labels, "fingerprint": marker}

    existing = find_issue_by_fingerprint(repo, marker, _runner)
    if existing is not None:
        comment = build_recurrence_comment(
            marker, run_url, failed_jobs,
            note="workflow {0} failed again on branch {1}".format(workflow, branch or "unknown"))
        comment_issue(repo, existing.get("number"), comment, _runner)
        return {"action": "commented", "repo": repo, "issue": existing.get("number"),
                "fingerprint": marker}

    ensure_labels_exist(repo, labels, _runner)
    url = create_issue(repo, title, body, labels, _runner)
    return {"action": "created", "repo": repo, "issue_url": url, "title": title,
            "labels": labels, "fingerprint": marker}


def file_runtime_error(repo, source, summary, detail="", severity="",
                       dry_run=False, runner=None):
    """File (or dedup-comment) a runtime error issue. Returns an action summary dict."""
    _runner = runner or run_gh
    repo = _validate_repo(repo)
    if not str(source or "").strip():
        raise ValueError("--source is required")
    if not str(summary or "").strip():
        raise ValueError("--summary is required")
    marker = fingerprint("runtime-error", source, summary)
    title = build_runtime_error_title(source, summary)
    labels = list(RUNTIME_ERROR_LABELS)
    # HubBot defect reports carry the dedicated `hubbot-defect` label so the
    # triage queue can pick them out of generic runtime noise.
    if is_hubbot_defect_source(source):
        labels.append(HUBBOT_DEFECT_LABEL)
    body = build_runtime_error_body(marker, source, summary, severity, detail)

    if dry_run:
        return {"action": "dry-run", "repo": repo, "title": title, "body": body,
                "labels": labels, "fingerprint": marker}

    existing = find_issue_by_fingerprint(repo, marker, _runner)
    if existing is not None:
        comment = build_recurrence_comment(
            marker, run_url="", failed_jobs=[],
            note="{0} reported again: {1}".format(source, summary))
        comment_issue(repo, existing.get("number"), comment, _runner)
        return {"action": "commented", "repo": repo, "issue": existing.get("number"),
                "fingerprint": marker}

    ensure_labels_exist(repo, labels, _runner)
    url = create_issue(repo, title, body, labels, _runner)
    return {"action": "created", "repo": repo, "issue_url": url, "title": title,
            "labels": labels, "fingerprint": marker}


def _validate_repo(repo):
    repo = str(repo or "").strip()
    if not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", repo):
        raise ValueError("invalid --repo (expected owner/name): {0!r}".format(repo))
    return repo


def is_hubbot_defect_source(source):
    """True when a runtime-error source names the HubBot defect channel."""
    return str(source or "").strip().lower() == HUBBOT_DEFECT_LABEL


# ---------------------------------------------------------------------------
# Hub defect ledger sync (`sync-hub-defects`)
# ---------------------------------------------------------------------------

def resolve_hub_token(token):
    """Resolve the hub Bearer token: CLI arg, then CLAUDE_PEERS_HUB_TOKEN / CLAUDE_PEERS_BROKER_AUTH."""
    for candidate in (token, os.environ.get("CLAUDE_PEERS_HUB_TOKEN"),
                      os.environ.get("CLAUDE_PEERS_BROKER_AUTH")):
        value = str(candidate or "").strip()
        if value:
            return value
    return ""


def normalize_hub_base_url(hub_url):
    value = str(hub_url or "").strip().rstrip("/")
    if not value:
        raise ValueError("--hub-url is required (or set CLAUDE_PEERS_HUB_URL)")
    if not re.match(r"^https?://[^\s/]+", value):
        raise ValueError("--hub-url must be an absolute http(s) URL: {0!r}".format(
            redact_secrets(value)))
    return value


def hub_json_request(method, url, token, payload=None):
    """One Bearer-authenticated JSON request against the peers hub.

    Returns ``(status, parsed_json)``; HTTP error bodies are returned (not
    raised) so callers can branch on status. Transport failures raise
    :class:`GhError` with a redacted message.
    """
    data = None
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer {0}".format(token)
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            status = resp.status
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read().decode("utf-8", errors="replace")
            status = exc.code
        finally:
            exc.close()
    except (urllib.error.URLError, OSError) as exc:
        raise GhError("hub request failed ({0} {1}): {2}".format(
            method, redact_secrets(url), redact_secrets(str(exc))))
    try:
        parsed = json.loads(raw or "{}")
    except json.JSONDecodeError:
        parsed = {"raw": raw}
    return status, parsed


def issue_number_from_url(url):
    match = re.search(r"/issues/(\d+)/?$", str(url or "").strip())
    return int(match.group(1)) if match else None


def build_hub_defect_issue_detail(defect):
    """Flatten one ledger row into the issue detail block (redacted downstream)."""
    lines = [
        "HubBot runtime defect (hubbot_defect_reports #{0})".format(defect.get("id")),
        "source: {0}".format(defect.get("source") or "unknown"),
        "tool: {0}".format(defect.get("tool_name") or "unknown"),
        "occurrences: {0}".format(defect.get("occurrences") or 1),
        "defect fingerprint: {0}".format(defect.get("fingerprint") or "unknown"),
        "hub created_at: {0}".format(defect.get("created_at") or "unknown"),
        "",
        "---",
        "",
        str(defect.get("detail") or ""),
    ]
    return "\n".join(lines)


def sync_hub_defects(hub_url, hub_token="", repo=DEFAULT_HUBBOT_DEFECT_REPO,
                     limit=HUB_DEFECT_LIST_DEFAULT_LIMIT, dry_run=False,
                     runner=None, hub_request=None):
    """Sync pending hub ``hubbot_defect_reports`` rows to GitHub issues.

    For every pending defect: file (or dedup-comment) via :func:`file_runtime_error`
    with ``source="hubbot-defect"`` (which adds the ``hubbot-defect`` label), then
    PATCH the ledger row to ``filed`` with the resulting issue number/url.
    Dry-run never calls ``gh`` and never PATCHes the hub. Returns a summary dict.
    """
    _runner = runner or run_gh
    _hub_request = hub_request or hub_json_request
    repo = _validate_repo(repo)
    base = normalize_hub_base_url(hub_url)
    token = resolve_hub_token(hub_token)
    try:
        raw_limit = int(limit)
    except (TypeError, ValueError):
        raise ValueError("--limit must be a positive integer")
    if raw_limit <= 0:
        raise ValueError("--limit must be a positive integer")
    bounded_limit = min(raw_limit, HUB_DEFECT_LIST_MAX_LIMIT)

    query = urllib.parse.urlencode({"status": "pending", "limit": str(bounded_limit)})
    list_url = "{0}/api/hubbot/defects?{1}".format(base, query)
    status, payload = _hub_request("GET", list_url, token)
    if status != 200 or not isinstance(payload, dict) or payload.get("ok") is not True:
        detail = redact_secrets(json.dumps(payload, ensure_ascii=False)[:200])
        raise GhError("could not list pending hub defects ({0} {1}): {2}".format(
            status, "GET", detail))
    defects = [d for d in (payload.get("defects") or []) if isinstance(d, dict)]

    results = []
    for defect in defects[:bounded_limit]:
        defect_id = defect.get("id")
        summary = str(defect.get("summary") or "").strip() or "(no summary)"
        detail = build_hub_defect_issue_detail(defect)
        filed = file_runtime_error(
            repo=repo,
            source=HUBBOT_DEFECT_LABEL,
            summary=summary,
            detail=detail,
            severity="",
            dry_run=dry_run,
            runner=_runner,
        )
        entry = {
            "defect_id": defect_id,
            "fingerprint": defect.get("fingerprint") or "",
            "action": filed.get("action"),
            "issue": filed.get("issue"),
            "issue_url": filed.get("issue_url"),
            "patched": False,
        }
        if dry_run:
            entry["title"] = filed.get("title")
            entry["labels"] = filed.get("labels")
            entry["body"] = filed.get("body")
            results.append(entry)
            continue

        issue_number = filed.get("issue")
        if issue_number is None:
            issue_number = issue_number_from_url(filed.get("issue_url"))
        issue_url = filed.get("issue_url") or (
            "https://github.com/{0}/issues/{1}".format(repo, issue_number)
            if issue_number is not None else None)
        patch = {"status": "filed"}
        if issue_number is not None:
            patch["github_issue_number"] = int(issue_number)
        if issue_url:
            patch["github_issue_url"] = issue_url
        patch_url = "{0}/api/hubbot/defects/{1}".format(base, urllib.parse.quote(str(defect_id)))
        patch_status, patch_payload = _hub_request("PATCH", patch_url, token, patch)
        entry["patched"] = patch_status == 200 and isinstance(patch_payload, dict) \
            and patch_payload.get("ok") is True
        if not entry["patched"]:
            entry["patch_error"] = redact_secrets(
                json.dumps(patch_payload, ensure_ascii=False)[:200])
        results.append(entry)

    return {
        "action": "dry-run" if dry_run else "synced",
        "repo": repo,
        "hub_url": base,
        "pending": len(defects),
        "results": results,
    }


# ---------------------------------------------------------------------------
# Input loading helpers
# ---------------------------------------------------------------------------

def load_failed_jobs(spec):
    """Resolve ``--failed-jobs-json``: inline JSON, ``@file`` or ``-`` (stdin).

    Accepts a list of strings or a list of objects with a ``name`` field (the
    shape returned by ``gh api .../jobs``).
    """
    if spec is None:
        return []
    spec = str(spec).strip()
    if not spec:
        return []
    if spec == "-":
        spec = sys.stdin.read()
    elif spec.startswith("@"):
        with open(spec[1:], "r", encoding="utf-8", errors="replace") as handle:
            spec = handle.read()
    try:
        data = json.loads(spec)
    except json.JSONDecodeError as exc:
        raise ValueError("--failed-jobs-json is not valid JSON: {0}".format(exc))
    if data is None:
        return []
    if not isinstance(data, list):
        raise ValueError("--failed-jobs-json must be a JSON list")
    jobs = []
    for item in data:
        if isinstance(item, dict):
            name = item.get("name") or ""
        else:
            name = str(item)
        if name:
            jobs.append(name)
    return jobs


def load_text_source(spec):
    """Resolve a text option: inline value, ``@file`` or ``-`` (stdin)."""
    if spec is None:
        return ""
    spec = str(spec)
    if spec == "-":
        return sys.stdin.read()
    if spec.startswith("@"):
        with open(spec[1:], "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()
    return spec


def load_log_excerpt(path):
    """Read a failed-log file safely (missing/empty files yield an empty excerpt)."""
    if not path:
        return ""
    try:
        with open(str(path), "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError as exc:
        print("warning: could not read log file {0}: {1}".format(path, exc), file=sys.stderr)
        return ""


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser():
    parser = argparse.ArgumentParser(
        prog="github_auto_issue.py",
        description="File deduplicated, secret-safe GitHub issues for errors.")
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    sub = parser.add_subparsers(dest="command", required=True)

    ci = sub.add_parser(
        "ci-failure", help="File an issue for a failed CI run (deduplicated by fingerprint).")
    ci.add_argument("--repo", required=True, help="owner/name of the target repository")
    ci.add_argument("--workflow", required=True, help="failed workflow name")
    ci.add_argument("--run-id", default="", help="failed run id")
    ci.add_argument("--run-url", default="", help="failed run url")
    ci.add_argument("--head-sha", default="", help="head commit sha of the failed run")
    ci.add_argument("--branch", default="", help="head branch of the failed run")
    ci.add_argument("--event", default="", help="triggering event (push, schedule, ...)")
    ci.add_argument("--failed-jobs-json", default=None,
                    help="JSON list of failed job names; inline, '@file' or '-' for stdin")
    ci.add_argument("--log-file", default="", help="path to a failed-log excerpt file")
    ci.add_argument("--dry-run", action="store_true",
                    help="print the issue that would be filed without calling gh")

    rt = sub.add_parser(
        "runtime-error", help="File an issue for a runtime error (deduplicated by fingerprint).")
    rt.add_argument("--repo", required=True, help="owner/name of the target repository")
    rt.add_argument("--source", required=True,
                    help="erroring component (broker, peers-hubbot, canary, mobile, ...)")
    rt.add_argument("--summary", required=True, help="one-line error summary")
    rt.add_argument("--detail", default=None,
                    help="error detail; inline, '@file' or '-' for stdin (default: stdin)")
    rt.add_argument("--severity", default="", help="severity tag (info, warn, critical, ...)")
    rt.add_argument("--dry-run", action="store_true",
                    help="print the issue that would be filed without calling gh")

    sync = sub.add_parser(
        "sync-hub-defects",
        help="File pending hub `hubbot_defect_reports` rows as GitHub issues "
             "(source=hubbot-defect) and PATCH them to `filed`.")
    sync.add_argument("--hub-url", default=os.environ.get("CLAUDE_PEERS_HUB_URL", ""),
                      help="peers hub base URL (e.g. https://hub.example.com); "
                           "or set CLAUDE_PEERS_HUB_URL")
    sync.add_argument("--hub-token", default="",
                      help="hub Bearer token; defaults to CLAUDE_PEERS_HUB_TOKEN / "
                           "CLAUDE_PEERS_BROKER_AUTH")
    sync.add_argument("--repo", default=DEFAULT_HUBBOT_DEFECT_REPO,
                      help="target GitHub repo (default: {0})".format(DEFAULT_HUBBOT_DEFECT_REPO))
    sync.add_argument("--limit", type=int, default=HUB_DEFECT_LIST_DEFAULT_LIMIT,
                      help="max pending defects to sync (default: {0})".format(
                          HUB_DEFECT_LIST_DEFAULT_LIMIT))
    sync.add_argument("--dry-run", action="store_true",
                      help="list what would be filed without calling gh or PATCHing the hub")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.command == "ci-failure":
            result = file_ci_failure(
                repo=args.repo,
                workflow=args.workflow,
                run_id=args.run_id,
                run_url=args.run_url,
                head_sha=args.head_sha,
                branch=args.branch,
                event=args.event,
                failed_jobs=load_failed_jobs(args.failed_jobs_json),
                log_excerpt=load_log_excerpt(args.log_file),
                dry_run=args.dry_run,
            )
        elif args.command == "runtime-error":
            detail = args.detail if args.detail is not None else "-"
            result = file_runtime_error(
                repo=args.repo,
                source=args.source,
                summary=args.summary,
                detail=load_text_source(detail),
                severity=args.severity,
                dry_run=args.dry_run,
            )
        else:
            result = sync_hub_defects(
                hub_url=args.hub_url,
                hub_token=args.hub_token,
                repo=args.repo,
                limit=args.limit,
                dry_run=args.dry_run,
            )
    except (GhError, ValueError) as exc:
        print("error: {0}".format(exc), file=sys.stderr)
        return 1
    if result.get("action") == "dry-run" and args.command == "sync-hub-defects":
        print("dry-run: would sync {0} pending hub defect(s) from {1}".format(
            result.get("pending", 0), result.get("hub_url", "")))
        for entry in result.get("results") or []:
            print("defect #{0}: {1}".format(entry.get("defect_id"), entry.get("title")))
            print("labels: {0}".format(", ".join(entry.get("labels") or [])))
            print("fingerprint: {0}".format(entry.get("fingerprint")))
        return 0
    if result.get("action") == "dry-run":
        print("dry-run: would file issue in {0}".format(result["repo"]))
        print("title: {0}".format(result["title"]))
        print("labels: {0}".format(", ".join(result["labels"])))
        print("fingerprint: {0}".format(result["fingerprint"]))
        print("--- body ---")
        print(result["body"])
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
