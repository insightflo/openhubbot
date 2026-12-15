#!/usr/bin/env python3
"""HubBot 5-scenario live operational canary.

Stdlib-only (Python 3) live ops canary for the peers hub broker + Rust sidecar.
Runs 5 read-only health checks and exits 0 only if all pass.

Safety:
  - Never prints/logs Bearer tokens (defensively redacted even inside errors).
  - Default read-only; only `--include-live-turn` probes Rust /internal/turn
    directly (never posts into the CEO's chat room).
  - `--self-test` spins up local mock servers and exercises all 5 checks.

Exit codes: 0 = all checks passed, 1 = at least one check failed, 2 = usage error.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

__version__ = "1.0.0"

DEFAULT_BROKER_URL = "http://127.0.0.1:7899"
DEFAULT_RUST_URL = "http://127.0.0.1:7898"
DEFAULT_MAX_CONTEXT_BYTES = 65536
STUB_MARKER = "요청을 처리했습니다."
RAW_DIRECT_ID_RE = re.compile(r"direct:[a-z0-9]{6,}")
TOKEN_REDACT = "***REDACTED***"


# ---------------------------------------------------------------------------
# HTTP client with defensive token redaction
# ---------------------------------------------------------------------------

def redact_token(text: str, token: str | None) -> str:
    """Replace any occurrence of the raw token (and Bearer headers) in text."""
    if not text:
        return text
    text = re.sub(r"(?i)(authorization\s*:\s*bearer\s+)[^\s\r\n]+", r"\1" + TOKEN_REDACT, text)
    if token:
        text = text.replace(token, TOKEN_REDACT)
    return text


class HttpError(Exception):
    """Raised on HTTP-level failures; message is always token-redacted."""


def http_json(url, method="GET", token=None, body=None, timeout=90.0, expect_status=200):
    """Perform an HTTP request, return (status, parsed_json_or_None, raw_bytes).

    Raises HttpError with a token-redacted message on connection/parse failure
    or unexpected status.
    """
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer {}".format(token)
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as e:
        raw = b""
        try:
            raw = e.read()
        except Exception:
            pass
        detail = "HTTP {} {} for {}".format(e.code, e.reason, _short_url(url))
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else None
        except Exception:
            payload = None
        if isinstance(payload, dict) and payload.get("error"):
            detail += " -- {}".format(payload["error"])
        raise HttpError(redact_token(detail, token)) from None
    except Exception as e:  # URLError, timeout, etc.
        raise HttpError(redact_token("{} for {}".format(e, _short_url(url)), token)) from None
    if expect_status is not None and status != expect_status:
        raise HttpError(redact_token(
            "unexpected status {} (expected {}) for {}".format(status, expect_status, _short_url(url)),
            token))
    try:
        parsed = json.loads(raw.decode("utf-8")) if raw else None
    except Exception:
        parsed = None
    return status, parsed, raw


def _short_url(url: str) -> str:
    # strip query string (may contain tokens) for error messages
    return url.split("?", 1)[0]


def _as_list(payload):
    if payload is None:
        return []
    if isinstance(payload, list):
        return payload
    for key in ("items", "memories", "routines", "jobs", "messages", "results"):
        if isinstance(payload, dict) and isinstance(payload.get(key), list):
            return payload[key]
    return []


def _is_active_memory(item) -> bool:
    if not isinstance(item, dict):
        return False
    if item.get("superseded") or item.get("superseded_by"):
        return False
    if item.get("active") is False:
        return False
    if item.get("status") in ("deleted", "archived", "superseded", "inactive"):
        return False
    return True


def _parse_ts(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        # epoch seconds or milliseconds
        return value / 1000.0 if value > 1e12 else float(value)
    if isinstance(value, str):
        s = value.strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except Exception:
            return None
    return None


# ---------------------------------------------------------------------------
# Response-quality invariants (anti-stub / anti-truncation / no raw id leak)
# ---------------------------------------------------------------------------

def classify_reply_defect(text, min_length=3):
    """Return a defect label for a HubBot reply, or None if it looks healthy."""
    if not isinstance(text, str):
        return "non-string reply"
    stripped = text.strip()
    if STUB_MARKER in stripped:
        return "stub reply ({!r})".format(STUB_MARKER)
    if RAW_DIRECT_ID_RE.search(stripped):
        return "raw direct:<id> leak in reply"
    if len(stripped) < min_length:
        return "truncated fragment ({!r})".format(stripped[:20])
    return None


# ---------------------------------------------------------------------------
# The 5 canary checks. Each returns {id, name, ok, latency_ms, detail}.
# ---------------------------------------------------------------------------

def check_runtime_and_context_diet(cfg):
    start = time.monotonic()
    problems = []

    # /hubbot/runtime
    try:
        _, runtime, _ = http_json(cfg.broker_url + "/hubbot/runtime", token=cfg.token, timeout=cfg.timeout)
        if not isinstance(runtime, dict):
            problems.append("runtime payload is not an object")
        else:
            if runtime.get("runtime") != "rust":
                problems.append("runtime={!r} (expected 'rust')".format(runtime.get("runtime")))
            if runtime.get("rust_healthy") is not True:
                problems.append("rust_healthy={!r}".format(runtime.get("rust_healthy")))
            rh = runtime.get("rust_health") or {}
            stats = rh.get("decision_stats")
            if stats is None and isinstance(runtime.get("decision_stats"), dict):
                stats = runtime.get("decision_stats")
            errors = stats.get("errors") if isinstance(stats, dict) else None
            if errors is None or errors != 0:
                problems.append("decision_stats.errors={!r} (expected 0)".format(errors))
    except HttpError as e:
        problems.append("/hubbot/runtime: {}".format(e))

    # /api/hubbot/internal/context
    try:
        status, ctx, raw = http_json(
            cfg.broker_url + "/api/hubbot/internal/context", token=cfg.token, timeout=cfg.timeout)
        if len(raw) > cfg.max_context_bytes:
            problems.append("context payload {} bytes > limit {}".format(len(raw), cfg.max_context_bytes))
        if not isinstance(ctx, dict):
            problems.append("context payload is not JSON object")
        else:
            recent = ctx.get("recent_messages")
            if not isinstance(recent, list):
                problems.append("recent_messages={!r} (expected list)".format(
                    recent if recent is None else type(recent).__name__))
            elif len(recent) > 28:
                problems.append("recent_messages has {} entries (expected <= 28)".format(len(recent)))
            else:
                for elem in recent:
                    if not isinstance(elem, dict):
                        continue
                    room_id = elem.get("room_id")
                    if room_id and room_id != "direct:hubbot":
                        problems.append("recent_messages cross-room leak: room_id={!r}".format(room_id))
    except HttpError as e:
        problems.append("/api/hubbot/internal/context: {}".format(e))

    # /api/hubbot/internal/self-audit
    try:
        _, audit, _ = http_json(
            cfg.broker_url + "/api/hubbot/internal/self-audit", token=cfg.token, timeout=cfg.timeout)
        if not isinstance(audit, dict) or audit.get("ok") is not True:
            problems.append("self-audit ok={!r} (expected True)".format(
                audit.get("ok") if isinstance(audit, dict) else audit))
    except HttpError as e:
        problems.append("/api/hubbot/internal/self-audit: {}".format(e))

    return {
        "id": "runtime_and_context_diet",
        "name": "Runtime is Rust-healthy with a lean context window",
        "ok": not problems,
        "latency_ms": int((time.monotonic() - start) * 1000),
        "detail": "; ".join(problems) if problems else
                  "runtime=rust, rust_healthy=True, decision_stats.errors=0, context within diet, self-audit ok",
    }


def check_memory_hygiene_and_fts_search(cfg):
    start = time.monotonic()
    problems = []

    try:
        _, memories_payload, _ = http_json(
            cfg.broker_url + "/api/hubbot/memories", token=cfg.token, timeout=cfg.timeout)
        memories = _as_list(memories_payload)
        active = [m for m in memories if _is_active_memory(m)]
        bad = [m for m in active if "업무방 분리" in str(m.get("title", ""))]
        if bad:
            problems.append("{} active non-superseded memory(ies) titled with '업무방 분리': {}".format(
                len(bad), [m.get("title") for m in bad]))
        titles = [str(m.get("title", "")).strip() for m in active if m.get("title")]
        dupes = sorted({t for t in titles if titles.count(t) > 1})
        if dupes:
            problems.append("duplicate active memory titles: {}".format(dupes))
    except HttpError as e:
        problems.append("/api/hubbot/memories: {}".format(e))

    try:
        status, rooms, _ = http_json(
            cfg.broker_url + "/api/hubbot/rooms/search?q=" + urllib.parse.quote("해커톤"),
            token=cfg.token, timeout=cfg.timeout)
        if not isinstance(rooms, dict):
            problems.append("rooms/search returned non-JSON-object payload")
        elif rooms.get("ok") is False:
            problems.append("rooms/search ok={!r}".format(rooms.get("ok")))
        elif not (isinstance(rooms.get("hits"), list) or isinstance(rooms.get("rooms"), list)):
            problems.append("rooms/search missing hits/rooms list")
    except HttpError as e:
        problems.append("/api/hubbot/rooms/search: {}".format(e))

    return {
        "id": "memory_hygiene_and_fts_search",
        "name": "Memory store has no contradictions/duplicates; FTS search works",
        "ok": not problems,
        "latency_ms": int((time.monotonic() - start) * 1000),
        "detail": "; ".join(problems) if problems else
                  "no active '업무방 분리' memories, no duplicate active titles, rooms/search 200 valid JSON",
    }


def _find_latest_hubbot_message(messages):
    candidates = []
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        sender = " ".join(str(msg.get(k) or "") for k in (
            "sender", "sender_id", "from", "from_id", "from_name", "author", "role"))
        if ("hubbot" in sender.lower() or "허브봇" in sender) or msg.get("bot") is True:
            candidates.append(msg)
    if not candidates:
        return None
    def _numeric_id(m):
        try:
            return int(m.get("id"))
        except (TypeError, ValueError):
            return None
    with_ids = [m for m in candidates if _numeric_id(m) is not None]
    if with_ids:
        latest = max(with_ids, key=_numeric_id)
    else:
        latest = candidates[-1]
    text = latest.get("text") if latest.get("text") is not None else latest.get("content")
    return text


def check_anti_stub_and_truncation_guard(cfg):
    start = time.monotonic()
    problems = []

    if cfg.include_live_turn:
        prompt = "예약 루틴 현황과 현재 운영 상태를 3줄로 요약해줘"
        body = {"sender_id": "canary", "text": prompt, "message_id": 0, "history": []}
        url = cfg.rust_url.rstrip("/") + "/internal/turn"
        try:
            _, turn, _ = http_json(url, method="POST", token=cfg.token, body=body, timeout=cfg.timeout)
            if not isinstance(turn, dict) or turn.get("ok") is not True:
                problems.append("internal/turn ok={!r} (expected True)".format(
                    turn.get("ok") if isinstance(turn, dict) else turn))
            else:
                text = turn.get("text") if turn.get("text") is not None else turn.get("reply")
                defect = classify_reply_defect(text, min_length=3)
                if defect:
                    problems.append(defect)
                elif len(str(text).strip()) < 24:
                    problems.append("live turn reply too short (<24 chars): {!r}".format(
                        str(text)[:40]))
        except HttpError as e:
            problems.append("POST /internal/turn: {}".format(e))
    else:
        detail_note = "no HubBot reply inspected"
        try:
            _, msgs_payload, _ = http_json(
                cfg.broker_url + "/api/messages?room_id=direct:hubbot&limit=10",
                token=cfg.token, timeout=cfg.timeout)
            messages = _as_list(msgs_payload)
            text = _find_latest_hubbot_message(messages)
            if text is None:
                detail_note = "no HubBot reply found in last 10 messages (skipped)"
            else:
                defect = classify_reply_defect(text, min_length=3)
                if defect:
                    problems.append("latest HubBot reply: {}".format(defect))
                else:
                    detail_note = "latest HubBot reply healthy"
        except HttpError as e:
            problems.append("/api/messages?room_id=direct:hubbot: {}".format(e))

    detail = "; ".join(problems) if problems else (
        "live /internal/turn probe healthy" if cfg.include_live_turn else detail_note)
    return {
        "id": "anti_stub_and_truncation_guard",
        "name": "HubBot replies are not stubs, fragments, or raw-id leaks",
        "ok": not problems,
        "latency_ms": int((time.monotonic() - start) * 1000),
        "detail": detail,
    }


def check_routine_and_ops_audit(cfg):
    start = time.monotonic()
    problems = []

    try:
        _, routines_payload, _ = http_json(
            cfg.broker_url + "/hubbot/routines", token=cfg.token, timeout=cfg.timeout)
        routines = _as_list(routines_payload)
        errored = [r for r in routines
                   if isinstance(r, dict) and r.get("enabled") and r.get("last_status") == "error"]
        if errored:
            problems.append("{} enabled routine(s) with last_status=error: {}".format(
                len(errored), [r.get("id") or r.get("name") for r in errored]))
    except HttpError as e:
        problems.append("/hubbot/routines: {}".format(e))

    try:
        _, audit, _ = http_json(
            cfg.broker_url + "/api/hubbot/internal/self-audit", token=cfg.token, timeout=cfg.timeout)
        if not isinstance(audit, dict):
            problems.append("self-audit payload is not an object")
        else:
            failures = audit.get("routine_failures")
            if failures is None:
                problems.append("self-audit missing routine_failures")
            elif failures != []:
                problems.append("routine_failures={!r} (expected empty)".format(failures))
    except HttpError as e:
        problems.append("/api/hubbot/internal/self-audit: {}".format(e))

    return {
        "id": "routine_and_ops_audit",
        "name": "Enabled routines are healthy with zero unhandled failures",
        "ok": not problems,
        "latency_ms": int((time.monotonic() - start) * 1000),
        "detail": "; ".join(problems) if problems else
                  "zero enabled routines in error, routine_failures empty",
    }


STUCK_JOB_STATUSES = ("running", "queued", "pending")
STUCK_JOB_SECONDS = 30 * 60


def check_jobs_and_bot_report_contract(cfg):
    start = time.monotonic()
    problems = []

    try:
        _, jobs_payload, _ = http_json(
            cfg.broker_url + "/hubbot/jobs", token=cfg.token, timeout=cfg.timeout)
        if not isinstance(jobs_payload, dict) or jobs_payload.get("ok") is not True:
            problems.append("/hubbot/jobs ok={!r} (expected True)".format(
                jobs_payload.get("ok") if isinstance(jobs_payload, dict) else jobs_payload))
            jobs = []
        else:
            if jobs_payload.get("runtime") != "rust-rig":
                problems.append("jobs runtime={!r} (expected 'rust-rig')".format(jobs_payload.get("runtime")))
            jobs = _as_list(jobs_payload)
        now = time.time()
        for job in jobs:
            if not isinstance(job, dict):
                continue
            status = str(job.get("status", "")).lower()
            if status not in STUCK_JOB_STATUSES:
                continue
            ts = None
            for key in ("started_at", "created_at", "queued_at", "submitted_at"):
                ts = _parse_ts(job.get(key))
                if ts is not None:
                    break
            if ts is not None and (now - ts) > STUCK_JOB_SECONDS:
                problems.append("stuck job {} status={} age>={}s".format(
                    job.get("id"), job.get("status"), int(now - ts)))
    except HttpError as e:
        problems.append("/hubbot/jobs: {}".format(e))

    if cfg.verify_bot_report:
        url = cfg.rust_url.rstrip("/") + "/internal/bot-report"
        try:
            _, report, _ = http_json(url, method="POST", token=cfg.token, body={
                "bot_id": "canary-probe", "bot_name": "CanaryProbe",
                "text": "", "report_message_id": 0}, timeout=cfg.timeout)
            if not isinstance(report, dict) or report.get("ok") is not True:
                problems.append("internal/bot-report ok={!r} (expected True)".format(
                    report.get("ok") if isinstance(report, dict) else report))
            elif not isinstance(report.get("digested"), bool):
                problems.append("bot-report digested={!r} (expected bool)".format(
                    type(report.get("digested")).__name__))
        except HttpError as e:
            problems.append("POST /internal/bot-report: {}".format(e))

    return {
        "id": "jobs_and_bot_report_contract",
        "name": "Rust job runner is live with no stuck jobs; bot-report contract intact",
        "ok": not problems,
        "latency_ms": int((time.monotonic() - start) * 1000),
        "detail": "; ".join(problems) if problems else
                  "jobs ok=True runtime=rust-rig, no jobs stuck >30min"
                  + (", bot-report ok=True digested=bool" if cfg.verify_bot_report else ""),
    }


CHECKS = (
    check_runtime_and_context_diet,
    check_memory_hygiene_and_fts_search,
    check_anti_stub_and_truncation_guard,
    check_routine_and_ops_audit,
    check_jobs_and_bot_report_contract,
)


class CanaryConfig:
    def __init__(self, broker_url=DEFAULT_BROKER_URL, rust_url=DEFAULT_RUST_URL,
                 token=None, include_live_turn=False, verify_bot_report=False,
                 max_context_bytes=DEFAULT_MAX_CONTEXT_BYTES, timeout=90.0):
        self.broker_url = broker_url.rstrip("/")
        self.rust_url = rust_url.rstrip("/")
        self.token = token
        self.include_live_turn = include_live_turn
        self.verify_bot_report = verify_bot_report
        self.max_context_bytes = max_context_bytes
        self.timeout = timeout


def run_all_checks(cfg):
    return [fn(cfg) for fn in CHECKS]


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

def format_table(results):
    lines = []
    width = max(len(r["id"]) for r in results)
    header = "{:<{w}}  {:<4}  {:>8}  {}".format("CHECK", "OK", "MS", "DETAIL", w=width)
    lines.append(header)
    lines.append("-" * len(header))
    for r in results:
        lines.append("{:<{w}}  {:<4}  {:>8}  {}".format(
            r["id"], "PASS" if r["ok"] else "FAIL", r["latency_ms"],
            (r["detail"] or "")[:160], w=width))
    total = len(results)
    passed = sum(1 for r in results if r["ok"])
    lines.append("-" * len(header))
    lines.append("{}/{} checks passed".format(passed, total))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Token loading
# ---------------------------------------------------------------------------

def load_token(args_token_file):
    env = os.environ.get("CLAUDE_PEERS_HUB_TOKEN")
    if args_token_file:
        try:
            with open(args_token_file, "r", encoding="utf-8") as f:
                for line in f:
                    tok = line.strip()
                    if tok:
                        return tok
        except OSError as e:
            raise SystemExit("cannot read token file: {}".format(e))
    return env


# ---------------------------------------------------------------------------
# Mock servers (used by --self-test and the unit tests)
# ---------------------------------------------------------------------------

HEALTHY_RUNTIME = {
    "runtime": "rust",
    "rust_healthy": True,
    "rust_health": {"decision_stats": {"errors": 0, "decisions": 42}},
}
HEALTHY_CONTEXT = {"recent_messages": [], "tokens": 123}
HEALTHY_SELF_AUDIT = {"ok": True, "routine_failures": [], "warnings": []}
HEALTHY_MEMORIES = [
    {"id": "m1", "title": "주간 회의 요약 규칙", "active": True},
    {"id": "m2", "title": "구형 업무방 분리 규칙", "active": True, "superseded": True},
]
HEALTHY_ROOMS_SEARCH = {"ok": True, "query": "해커톤", "hits": [
    {"id": 1, "room_id": "grp:hackathon", "from_name": "CEO", "text": "해커톤 준비",
     "sent_at": "2026-12-13T00:00:00Z"}]}
HEALTHY_MESSAGES = [
    {"id": 1, "sender_id": "ceo", "text": "상태 좀 봐줘"},
    {"id": 2, "sender_id": "hubbot",
     "text": "예약 루틴 3개 모두 정상 동작 중이고, 운영 상태도 안정적입니다. 추가 이상 징후는 없습니다."},
]
HEALTHY_ROUTINES = [
    {"id": "r1", "name": "morning-brief", "enabled": True, "last_status": "ok"},
    {"id": "r2", "name": "reserve-scan", "enabled": True, "last_status": "ok"},
    {"id": "r3", "name": "disabled-old", "enabled": False, "last_status": "error"},
]
HEALTHY_JOBS = {
    "ok": True, "runtime": "rust-rig",
    "jobs": [{"id": "j1", "status": "running", "started_at": time.time() - 60}],
}
HEALTHY_TURN = {
    "ok": True,
    "text": "예약 루틴은 현재 3개 모두 정상 동작 중입니다.\n운영 상태는 안정적이며 에러 없습니다.\n추가 조치가 필요한 항목은 없습니다.",
}
HEALTHY_BOT_REPORT = {"ok": True, "digested": True, "sections": []}


class MockState:
    """Mutable payload store shared by mock handlers; tests override fields."""

    def __init__(self):
        self.broker = {
            "/hubbot/runtime": dict(HEALTHY_RUNTIME),
            "/api/hubbot/internal/context": dict(HEALTHY_CONTEXT),
            "/api/hubbot/internal/self-audit": dict(HEALTHY_SELF_AUDIT),
            "/api/hubbot/memories": list(HEALTHY_MEMORIES),
            "/api/hubbot/rooms/search": dict(HEALTHY_ROOMS_SEARCH),
            "/api/messages": list(HEALTHY_MESSAGES),
            "/hubbot/routines": list(HEALTHY_ROUTINES),
            "/hubbot/jobs": dict(HEALTHY_JOBS),
        }
        self.rust = {
            "/internal/turn": dict(HEALTHY_TURN),
            "/internal/bot-report": dict(HEALTHY_BOT_REPORT),
        }
        self.require_token = True
        self.token = "mock-bearer-token-abcdef"


class _MockHandler(BaseHTTPRequestHandler):
    state: MockState = None  # set by server factory
    routes: dict = {}
    server_name = "mock"

    def log_message(self, fmt, *args):  # silence
        pass

    def _handle(self, method):
        path = self.path.split("?", 1)[0]
        payload = self.routes.get(path)
        if payload is None:
            self._send(404, {"error": "not found: {}".format(path)})
            return
        if self.state.require_token:
            auth = self.headers.get("Authorization", "")
            if auth != "Bearer " + self.state.token:
                self._send(401, {"error": "unauthorized (token redacted)"})
                return
        self._send(200, payload)

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def _send(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class MockBrokerHandler(_MockHandler):
    server_name = "mock-broker"


class MockRustHandler(_MockHandler):
    server_name = "mock-rust"


def start_mock(state):
    """Start (broker_server, rust_server) on ephemeral localhost ports."""
    broker_routes = state.broker
    rust_routes = state.rust

    class Broker(MockBrokerHandler):
        routes = broker_routes

    class Rust(MockRustHandler):
        routes = rust_routes

    Broker.state = state
    Rust.state = state
    broker = ThreadingHTTPServer(("127.0.0.1", 0), Broker)
    rust = ThreadingHTTPServer(("127.0.0.1", 0), Rust)
    import threading
    tb = threading.Thread(target=broker.serve_forever, daemon=True)
    tr = threading.Thread(target=rust.serve_forever, daemon=True)
    tb.start()
    tr.start()
    return broker, rust


def run_self_test():
    state = MockState()
    broker, rust = start_mock(state)
    try:
        cfg = CanaryConfig(
            broker_url="http://127.0.0.1:{}".format(broker.server_address[1]),
            rust_url="http://127.0.0.1:{}".format(rust.server_address[1]),
            token=state.token,
            include_live_turn=True,
            verify_bot_report=True,
        )
        results = run_all_checks(cfg)
        print(format_table(results))
        return all(r["ok"] for r in results)
    finally:
        broker.shutdown()
        rust.shutdown()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser():
    p = argparse.ArgumentParser(
        prog="hubbot_live_canary",
        description="5-scenario live operational canary for the HubBot broker + Rust sidecar.")
    p.add_argument("--broker-url", default=DEFAULT_BROKER_URL)
    p.add_argument("--rust-url", default=DEFAULT_RUST_URL)
    p.add_argument("--token-file", default=None, help="file containing the hub bearer token")
    p.add_argument("--include-live-turn", action="store_true",
                   help="opt-in: probe Rust /internal/turn directly (read-only, never posts to chat)")
    p.add_argument("--read-only", action="store_true", default=True,
                   help="default behavior: no mutating requests")
    p.add_argument("--verify-bot-report", action="store_true",
                   help="also POST Rust /internal/bot-report (use on local/mock targets)")
    p.add_argument("--max-context-bytes", type=int, default=DEFAULT_MAX_CONTEXT_BYTES)
    p.add_argument("--json", action="store_true", dest="as_json", help="machine-readable output")
    p.add_argument("--timeout", type=float, default=90.0)
    p.add_argument("--self-test", action="store_true",
                   help="run all 5 checks against in-process mock servers and exit")
    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.self_test:
        return 0 if run_self_test() else 1

    token = load_token(args.token_file)
    cfg = CanaryConfig(
        broker_url=args.broker_url,
        rust_url=args.rust_url,
        token=token,
        include_live_turn=args.include_live_turn,
        verify_bot_report=args.verify_bot_report,
        max_context_bytes=args.max_context_bytes,
        timeout=args.timeout,
    )

    results = run_all_checks(cfg)

    if args.as_json:
        print(json.dumps({
            "version": __version__,
            "results": results,
            "all_ok": all(r["ok"] for r in results),
        }, ensure_ascii=False, indent=2))
    else:
        print(format_table(results))

    return 0 if all(r["ok"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
