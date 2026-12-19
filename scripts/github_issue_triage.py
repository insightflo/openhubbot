#!/usr/bin/env python3
"""Automated issue triage: classify, review, queue and claim GitHub issues.

Stage 2 of the auto-issue pipeline ("이슈는 자동으로 검토하고 오류 수정 진행"):

* ``triage`` — fetch one issue via ``gh``, classify areas, apply area labels +
  ``needs-fix`` and post an idempotent structured review comment
  (marker ``<!-- auto-triage-v1 -->`` guarantees the comment is never posted twice).
* ``queue``  — list open ``needs-fix`` / ``auto-reported`` issues that are not yet
  ``in-progress``, prioritizing ``ci-failure`` / ``runtime-error`` so autonomous
  agents (peers 리드 / dgate workers) can immediately pick up and fix them.
* ``claim``  — label an issue ``in-progress`` and post a claim comment with the
  suggested branch ``fix/issue-<N>``.

Safety:

* Pure stdlib (targets Python 3.10+, runs on 3.9+); zero extra dependencies.
* The issue number is the only value handed over from workflow YAML, and it is
  validated as digits; titles/bodies are never interpolated into shell — ``gh``
  is only invoked with argv lists and comment bodies travel via stdin.
* Area classification and file/test extraction use bounded regexes over the
  issue text; suggested verification commands are static templates per area.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys

__version__ = "1.0.0"

TRIAGE_MARKER = "<!-- auto-triage-v1 -->"

NEEDS_FIX_LABEL = "needs-fix"
IN_PROGRESS_LABEL = "in-progress"
WONTFIX_LABEL = "wontfix"
QUEUE_TRIGGER_LABELS = ("needs-fix", "auto-reported")
PRIORITY_LABELS = ("ci-failure", "runtime-error")

MAX_FILE_PATHS = 12
MAX_TEST_NAMES = 10
MAX_ISSUE_LIMIT = 300

# Area label -> (path signals, keyword regexes). Path signals are matched as
# case-insensitive substrings; keyword regexes are matched with re.IGNORECASE.
AREA_RULES = {
    "area:rust": (
        ("services/hubbot-rust",),
        (r"\bcargo\s+(?:test|build|clippy|fmt|check)\b", r"\bpeers-hubbot\b", r"\brustc\b"),
    ),
    "area:broker": (
        ("broker.remote-hub.ts",),
        (r"\bhubbot_[a-z0-9_]+\.ts\b", r"\bbroker\b"),
    ),
    "area:web": (
        ("web/dashboard", "dashboard.html", "build_dashboard.mjs"),
        (r"\bdashboard\b", r"\bbuild_dashboard\b"),
    ),
    "area:mobile": (
        ("apps/mobile",),
        (r"\bflutter\b", r"\bdart\b", r"\bapk\b", r"\bandroid\b"),
    ),
    "area:ci": (
        (".github/workflows", "tests/"),
        (r"\bgithub\s*actions\b", r"\bworkflow_run\b", r"\bci\s+fail", r"\bnightly\b"),
    ),
}
AREA_ORDER = ("area:rust", "area:broker", "area:web", "area:mobile", "area:ci")

AREA_VERIFY_COMMANDS = {
    "area:rust": ("cargo test --workspace --manifest-path services/hubbot-rust/Cargo.toml",),
    "area:broker": ("python3 -m pytest -q tests/",),
    "area:web": ("bun scripts/build_dashboard.mjs --check",),
    "area:mobile": ("flutter test",),
    "area:ci": ("python3 -m pytest -q tests/",),
}

LABEL_SPECS = {
    NEEDS_FIX_LABEL: ("0e8a16", "Ready for a fix agent to pick up"),
    IN_PROGRESS_LABEL: ("fbca04", "A fix agent is working on this"),
    "area:rust": ("b60205", "Rust hubbot sidecar (services/hubbot-rust)"),
    "area:broker": ("d93f0b", "Broker / hubbot TypeScript surface"),
    "area:web": ("1d76db", "Web dashboard surface"),
    "area:mobile": ("5319e7", "Mobile app (apps/mobile)"),
    "area:ci": ("c5def5", "CI workflows / test suites"),
}

FILE_PATH_RE = re.compile(
    r"(?<![\w@.-])"
    r"([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*"
    r"\.(?:rs|ts|tsx|mjs|js|dart|py|yaml|yml|toml|html|json|sh|md))"
    r"(?![\w.-])"
)
TEST_NAME_RE = re.compile(r"(?<!\w)test_[A-Za-z0-9_]{1,120}")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


# ---------------------------------------------------------------------------
# gh CLI plumbing (argv-list only, never a shell)
# ---------------------------------------------------------------------------

class GhError(RuntimeError):
    """Raised when a ``gh`` invocation fails; the message is secret-redacted."""


REDACTED = "***REDACTED***"
_SECRET_RES = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}"),
)


def _redact(text):
    for pattern in _SECRET_RES:
        if pattern.groups:
            text = pattern.sub(lambda m: m.group(1) + " " + REDACTED, text)
        else:
            text = pattern.sub(REDACTED, text)
    return text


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
        detail = _redact((proc.stderr or "").strip())[:400]
        raise GhError("gh exited {0}: {1}".format(proc.returncode, detail))
    return proc.stdout


def validate_repo(repo):
    repo = str(repo or "").strip()
    if not REPO_RE.match(repo):
        raise ValueError("invalid --repo (expected owner/name): {0!r}".format(repo))
    return repo


def validate_issue_number(number):
    text = str(number or "").strip().lstrip("#")
    if not text.isdigit() or int(text) <= 0:
        raise ValueError("invalid issue number (digits only): {0!r}".format(number))
    return int(text)


def _labels_of(issue):
    labels = []
    for label in issue.get("labels") or []:
        labels.append(label["name"] if isinstance(label, dict) else str(label))
    return [l for l in labels if l]


def fetch_issue(repo, number, runner):
    out = runner(["issue", "view", str(number), "--repo", repo,
                  "--json", "number,title,body,labels,comments"])
    try:
        issue = json.loads(out or "{}")
    except json.JSONDecodeError as exc:
        raise GhError("could not parse `gh issue view` output: {0}".format(exc))
    if not isinstance(issue, dict) or not issue.get("number"):
        raise GhError("issue #{0} not found in {1}".format(number, repo))
    return issue


def list_open_issues(repo, runner):
    out = runner(["issue", "list", "--repo", repo, "--state", "open",
                  "--json", "number,title,labels", "--limit", str(MAX_ISSUE_LIMIT)])
    try:
        issues = json.loads(out or "[]")
    except json.JSONDecodeError as exc:
        raise GhError("could not parse `gh issue list` output: {0}".format(exc))
    return [i for i in issues if isinstance(i, dict)]


def ensure_labels_exist(repo, labels, runner):
    """Best-effort creation of *labels* before applying them to an issue."""
    for name in labels:
        color, description = LABEL_SPECS.get(name, ("ededed", "Auto-triage label"))
        try:
            runner(["label", "create", name, "--repo", repo,
                    "--color", color, "--description", description, "--force"])
        except GhError as exc:  # graceful ignore: label may exist / no permission
            print("warning: could not ensure label {0!r}: {1}".format(name, exc), file=sys.stderr)


def apply_labels(repo, number, labels, runner):
    args = ["issue", "edit", str(number), "--repo", repo]
    for label in labels:
        args += ["--add-label", label]
    return runner(args)


def post_comment(repo, number, body, runner):
    return runner(["issue", "comment", str(number), "--repo", repo, "--body-file", "-"],
                  stdin=body).strip()


# ---------------------------------------------------------------------------
# Deterministic triage engine
# ---------------------------------------------------------------------------

def _dedupe(items, limit):
    seen = set()
    result = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
            if len(result) >= limit:
                break
    return result


def extract_file_paths(text):
    """Extract mentioned file paths with a bounded regex (no shell interpolation)."""
    return _dedupe((m.group(1) for m in FILE_PATH_RE.finditer(text or "")), MAX_FILE_PATHS)


def extract_test_names(text):
    return _dedupe((m.group(0) for m in TEST_NAME_RE.finditer(text or "")), MAX_TEST_NAMES)


def classify_areas(text):
    """Return the list of area labels whose signals appear in *text*."""
    lowered = (text or "").lower()
    areas = []
    for area in AREA_ORDER:
        path_signals, keyword_patterns = AREA_RULES[area]
        if any(signal in lowered for signal in path_signals):
            areas.append(area)
            continue
        if any(re.search(pattern, lowered, re.IGNORECASE) for pattern in keyword_patterns):
            areas.append(area)
    return areas


def build_verify_commands(areas, file_paths):
    """Static per-area verification commands plus exact pytest commands for tests."""
    commands = []
    for area in areas:
        commands.extend(AREA_VERIFY_COMMANDS.get(area, ()))
    test_files = [p for p in file_paths if p.startswith("tests/") and p.endswith(".py")]
    if test_files:
        commands.append("python3 -m pytest -q " + " ".join(test_files[:4]))
    return _dedupe(commands, 8)


def build_triage_comment(areas, file_paths, test_names, verify_commands):
    """Render the structured, idempotent triage review comment."""
    def bullet_list(items):
        if not items:
            return ["- _none detected_"]
        return ["- `{0}`".format(item) for item in items]

    code_block = list(verify_commands) if verify_commands else ["# no area-specific command detected"]
    lines = [
        TRIAGE_MARKER,
        "",
        "## 🤖 Automated triage",
        "",
        "**Detected areas:** {0}".format(
            ", ".join("`{0}`".format(a) for a in areas) if areas else "_none detected_"),
        "",
        "**Mentioned files**",
        *bullet_list(file_paths),
        "",
        "**Mentioned tests**",
        *bullet_list(test_names),
        "",
        "**Suggested local verification**",
        "",
        "```bash",
        *code_block,
        "```",
        "",
        "**Next step for fix agents** — claim this issue and start the fix:",
        "",
        "```bash",
        "python3 scripts/github_issue_triage.py claim --repo OWNER/REPO --issue <N> --agent <name>",
        "```",
        "",
        "_Posted by the `Issue Auto Triage` workflow. The marker above makes this "
        "comment idempotent: it is never posted twice on the same issue._",
    ]
    return "\n".join(lines)


def analyze_issue(title, body, labels=None):
    """Deterministically analyze an issue and return the triage result dict.

    Keys: ``areas`` (area labels), ``file_paths``, ``test_names``,
    ``verify_commands``, ``labels_to_add`` (areas + ``needs-fix`` unless the
    issue is already ``in-progress`` / ``wontfix``) and ``comment`` (the full
    structured review comment, tagged with ``<!-- auto-triage-v1 -->``).
    """
    labels = [str(l).strip().lower() for l in (labels or []) if str(l).strip()]
    text = "{0}\n{1}".format(title or "", body or "")
    areas = classify_areas(text)
    file_paths = extract_file_paths(text)
    test_names = extract_test_names(text)
    verify_commands = build_verify_commands(areas, file_paths)

    labels_to_add = list(areas)
    if not ({IN_PROGRESS_LABEL, WONTFIX_LABEL} & set(labels)):
        labels_to_add.append(NEEDS_FIX_LABEL)
    labels_to_add = _dedupe(labels_to_add, 10)

    comment = build_triage_comment(areas, file_paths, test_names, verify_commands)
    return {
        "areas": areas,
        "file_paths": file_paths,
        "test_names": test_names,
        "verify_commands": verify_commands,
        "labels_to_add": labels_to_add,
        "comment": comment,
    }


def has_triage_comment(comments):
    """True if any existing comment body already carries the triage marker."""
    for comment in comments or []:
        if isinstance(comment, dict):
            body = comment.get("body") or ""
        else:
            body = str(comment)
        if TRIAGE_MARKER in body:
            return True
    return False


# ---------------------------------------------------------------------------
# CLI actions
# ---------------------------------------------------------------------------

def triage_issue(repo, number, dry_run=False, runner=None):
    """Fetch, classify, label and comment one issue. Returns a summary dict."""
    _runner = runner or run_gh
    repo = validate_repo(repo)
    number = validate_issue_number(number)
    issue = fetch_issue(repo, number, _runner)
    current_labels = _labels_of(issue)
    result = analyze_issue(issue.get("title") or "", issue.get("body") or "", current_labels)
    to_add = [l for l in result["labels_to_add"] if l not in current_labels]
    should_comment = not has_triage_comment(issue.get("comments") or [])

    summary = {
        "issue": number,
        "repo": repo,
        "title": issue.get("title") or "",
        "areas": result["areas"],
        "labels_to_add": to_add,
        "comment_posted": should_comment,
    }
    if dry_run:
        summary["action"] = "dry-run"
        summary["comment"] = result["comment"]
        return summary
    if to_add:
        ensure_labels_exist(repo, to_add, _runner)
        apply_labels(repo, number, to_add, _runner)
    if should_comment:
        post_comment(repo, number, result["comment"], _runner)
    summary["action"] = "triaged"
    return summary


def queue_issues(repo, runner=None):
    """List open fixable issues, prioritized (ci-failure / runtime-error first)."""
    _runner = runner or run_gh
    repo = validate_repo(repo)
    issues = list_open_issues(repo, _runner)
    queue = []
    for issue in issues:
        labels = _labels_of(issue)
        label_set = set(labels)
        if not (label_set & set(QUEUE_TRIGGER_LABELS)):
            continue
        if IN_PROGRESS_LABEL in label_set or WONTFIX_LABEL in label_set:
            continue
        priority = 0 if (label_set & set(PRIORITY_LABELS)) else 1
        queue.append({
            "number": issue.get("number"),
            "title": issue.get("title") or "",
            "labels": labels,
            "priority": priority,
        })
    queue.sort(key=lambda item: (item["priority"], item["number"] or 0))
    return queue


def claim_issue(repo, number, agent, dry_run=False, runner=None):
    """Mark an issue as in-progress and post a claim comment (branch suggestion)."""
    _runner = runner or run_gh
    repo = validate_repo(repo)
    number = validate_issue_number(number)
    agent = re.sub(r"[\r\n`]+", " ", str(agent or "")).strip()[:60]
    if not agent:
        raise ValueError("--agent is required")

    comment = "\n".join([
        "🤖 **{0}** claimed this issue and is working on a fix.".format(agent),
        "",
        "Suggested branch: `fix/issue-{0}`".format(number),
        "",
        "_Claimed via `scripts/github_issue_triage.py claim`._",
    ])
    labels_to_add = [IN_PROGRESS_LABEL]

    if dry_run:
        return {"action": "dry-run", "repo": repo, "issue": number, "agent": agent,
                "labels_to_add": labels_to_add, "branch": "fix/issue-{0}".format(number),
                "comment": comment}

    ensure_labels_exist(repo, labels_to_add, _runner)
    apply_labels(repo, number, labels_to_add, _runner)
    post_comment(repo, number, comment, _runner)
    return {"action": "claimed", "repo": repo, "issue": number, "agent": agent,
            "branch": "fix/issue-{0}".format(number)}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser():
    parser = argparse.ArgumentParser(
        prog="github_issue_triage.py",
        description="Automated GitHub issue triage, queueing and claiming.")
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    sub = parser.add_subparsers(dest="command", required=True)

    triage = sub.add_parser("triage", help="Triage a single issue by number.")
    triage.add_argument("--repo", required=True, help="owner/name of the repository")
    triage.add_argument("--issue", required=True, help="issue number (digits only)")
    triage.add_argument("--dry-run", action="store_true",
                        help="show the triage plan without mutating anything")

    queue = sub.add_parser("queue", help="List open fixable issues, prioritized.")
    queue.add_argument("--repo", required=True, help="owner/name of the repository")
    queue.add_argument("--json", action="store_true", help="emit the queue as JSON")

    claim = sub.add_parser("claim", help="Claim an issue for a fix agent.")
    claim.add_argument("--repo", required=True, help="owner/name of the repository")
    claim.add_argument("--issue", required=True, help="issue number (digits only)")
    claim.add_argument("--agent", required=True, help="claiming agent name")
    claim.add_argument("--dry-run", action="store_true",
                       help="show the claim plan without mutating anything")
    return parser


def _print_queue(queue, as_json):
    if as_json:
        print(json.dumps(queue, ensure_ascii=False, indent=2))
        return
    if not queue:
        print("no open needs-fix / auto-reported issues awaiting an agent")
        return
    for item in queue:
        marker = "P0" if item["priority"] == 0 else "P1"
        labels = ", ".join(item["labels"]) or "-"
        print("#{number} [{marker}] [{labels}] {title}".format(
            number=item["number"], marker=marker, labels=labels, title=item["title"]))


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.command == "triage":
            result = triage_issue(repo=args.repo, number=args.issue, dry_run=args.dry_run)
            if result.get("action") == "dry-run":
                print("dry-run: triage plan for #{0} in {1}".format(result["issue"], result["repo"]))
                print("areas: {0}".format(", ".join(result["areas"]) or "none"))
                print("labels to add: {0}".format(", ".join(result["labels_to_add"]) or "none"))
                print("would post comment: {0}".format(result["comment_posted"]))
                print("--- comment ---")
                print(result["comment"])
            else:
                print(json.dumps(result, ensure_ascii=False, indent=2))
        elif args.command == "queue":
            _print_queue(queue_issues(repo=args.repo), as_json=args.json)
        else:
            result = claim_issue(repo=args.repo, number=args.issue,
                                 agent=args.agent, dry_run=args.dry_run)
            if result.get("action") == "dry-run":
                print("dry-run: {0} would claim #{1} (branch {2})".format(
                    result["agent"], result["issue"], result["branch"]))
                print("--- comment ---")
                print(result["comment"])
            else:
                print(json.dumps(result, ensure_ascii=False, indent=2))
    except (GhError, ValueError) as exc:
        print("error: {0}".format(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
