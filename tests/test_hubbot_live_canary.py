"""Unit tests for scripts/hubbot_live_canary.py (stdlib-only, in-process mocks)."""

import contextlib
import io
import json
import os
import re
import sys
import time
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.join(os.path.dirname(HERE), "scripts")
sys.path.insert(0, SCRIPTS_DIR)

import hubbot_live_canary as canary  # noqa: E402


def make_config(state, broker, rust, **kwargs):
    defaults = dict(
        broker_url="http://127.0.0.1:{}".format(broker.server_address[1]),
        rust_url="http://127.0.0.1:{}".format(rust.server_address[1]),
        token=state.token,
        include_live_turn=True,
        verify_bot_report=True,
        timeout=10.0,
    )
    defaults.update(kwargs)
    return canary.CanaryConfig(**defaults)


def check_by_id(results, check_id):
    return next(r for r in results if r["id"] == check_id)


def mock_json_bytes(payload):
    """Byte size exactly as MockState serializes responses."""
    return len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def heavy_context_payload(target_bytes):
    """Heavy-shaped internal-context payload padded to an exact byte boundary."""
    payload = {
        "recent_messages": [
            {"id": i, "room_id": "direct:hubbot", "text": "메시지 {}".format(i)}
            for i in range(24)
        ],
        "tasks": [
            {"id": i, "status": "in_progress", "title": "open-task-{}".format(i), "updates": []}
            for i in range(65)
        ],
        "rooms": [
            {"id": "task:{}".format(i), "name": "open-task-{}".format(i), "members": ["hubbot"]}
            for i in range(65)
        ],
        "briefing": {
            "pending_approvals": [{"id": i, "title": "approval-{}".format(i)} for i in range(20)],
            "stalled_tasks": [{"id": i, "title": "open-task-{}".format(i)} for i in range(65)],
            "degraded_bots": [{"id": "bot-{}".format(i)} for i in range(8)],
            "unanswered_rooms": [{"peer_id": "bot-{}".format(i)} for i in range(8)],
            "idle_bots": [{"id": "bot-{}".format(i)} for i in range(8)],
            "due_soon_tasks": [{"id": i, "title": "open-task-{}".format(i)} for i in range(65)],
        },
        "memories": [{"id": "m{}".format(i), "rule": "rule-{}".format(i)} for i in range(20)],
        "dossiers": [{"id": "d{}".format(i), "rule": "dossier-{}".format(i)} for i in range(20)],
        "pending_approvals": [{"id": i, "summary": "approval-{}".format(i)} for i in range(20)],
        "padding": "",
    }
    current = mock_json_bytes(payload)
    missing = target_bytes - current
    if missing < 0:
        raise ValueError("heavy context template already exceeds target")
    payload["padding"] = "x" * missing
    if mock_json_bytes(payload) != target_bytes:
        raise AssertionError("padding arithmetic missed target")
    return payload


class CanaryTestCase(unittest.TestCase):
    def setUp(self):
        self.state = canary.MockState()
        self.broker, self.rust = canary.start_mock(self.state)
        self.addCleanup(self.broker.shutdown)
        self.addCleanup(self.rust.shutdown)

    def config(self, **kwargs):
        return make_config(self.state, self.broker, self.rust, **kwargs)


class TestAllPass(CanaryTestCase):
    def test_all_five_checks_pass_with_live_turn_and_bot_report(self):
        results = canary.run_all_checks(self.config())
        for r in results:
            self.assertTrue(r["ok"], msg="{}: {}".format(r["id"], r["detail"]))
        self.assertEqual(len(results), 5)
        self.assertEqual(
            {r["id"] for r in results},
            {"runtime_and_context_diet", "memory_hygiene_and_fts_search",
             "anti_stub_and_truncation_guard", "routine_and_ops_audit",
             "jobs_and_bot_report_contract"})

    def test_all_five_checks_pass_read_only_mode(self):
        results = canary.run_all_checks(self.config(include_live_turn=False, verify_bot_report=False))
        for r in results:
            self.assertTrue(r["ok"], msg="{}: {}".format(r["id"], r["detail"]))

    def test_cli_json_output_and_exit_code(self):
        argv = [
            "--broker-url", "http://127.0.0.1:{}".format(self.broker.server_address[1]),
            "--rust-url", "http://127.0.0.1:{}".format(self.rust.server_address[1]),
            "--include-live-turn", "--verify-bot-report", "--json",
        ]
        with unittest.mock.patch.dict(
            os.environ, {"CLAUDE_PEERS_HUB_TOKEN": self.state.token}, clear=False
        ):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = canary.main(argv)
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["all_ok"])
        self.assertEqual(len(payload["results"]), 5)

    def test_cli_preserves_path_env(self):
        # Regression: the CLI test used to alias os.environ and clear() it,
        # wiping PATH for every later test in the pytest process.
        path_before = os.environ.get("PATH")
        token_before = os.environ.get("CLAUDE_PEERS_HUB_TOKEN")
        self.test_cli_json_output_and_exit_code()
        self.assertEqual(os.environ.get("PATH"), path_before)
        self.assertEqual(os.environ.get("CLAUDE_PEERS_HUB_TOKEN"), token_before)

    def test_self_test_passes(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            ok = canary.run_self_test()
        self.assertTrue(ok)
        self.assertIn("5/5 checks passed", buf.getvalue())

    def test_script_is_executable(self):
        self.assertTrue(os.access(os.path.join(SCRIPTS_DIR, "hubbot_live_canary.py"), os.X_OK))


class TestCheck1Failures(CanaryTestCase):
    def test_fails_when_context_exceeds_limit(self):
        self.state.broker["/api/hubbot/internal/context"] = {
            "recent_messages": [], "padding": "x" * (canary.DEFAULT_MAX_CONTEXT_BYTES + 4096)}
        r = check_by_id(canary.run_all_checks(self.config()), "runtime_and_context_diet")
        self.assertFalse(r["ok"])
        self.assertIn("context payload", r["detail"])
        self.assertIn("limit", r["detail"])

    def test_heavy_shaped_context_at_56000_bytes_passes_explicit_limit(self):
        self.state.broker["/api/hubbot/internal/context"] = heavy_context_payload(56_000)
        r = check_by_id(
            canary.run_all_checks(self.config(max_context_bytes=56_000)),
            "runtime_and_context_diet",
        )
        self.assertTrue(r["ok"], msg=r["detail"])

    def test_heavy_shaped_context_56001_bytes_fails_explicit_56000_limit(self):
        self.state.broker["/api/hubbot/internal/context"] = heavy_context_payload(56_001)
        r = check_by_id(
            canary.run_all_checks(self.config(max_context_bytes=56_000)),
            "runtime_and_context_diet",
        )
        self.assertFalse(r["ok"])
        self.assertIn("56001 bytes > limit 56000", r["detail"])
        self.assertLess(56_001, canary.DEFAULT_MAX_CONTEXT_BYTES)

    def test_empty_recent_messages_passes(self):
        self.state.broker["/api/hubbot/internal/context"] = {"recent_messages": []}
        r = check_by_id(canary.run_all_checks(self.config()), "runtime_and_context_diet")
        self.assertTrue(r["ok"], msg=r["detail"])

    def test_direct_hubbot_only_recent_messages_pass(self):
        self.state.broker["/api/hubbot/internal/context"] = {"recent_messages": [
            {"room_id": "direct:hubbot", "text": "hi"} for _ in range(24)]}
        r = check_by_id(canary.run_all_checks(self.config()), "runtime_and_context_diet")
        self.assertTrue(r["ok"], msg=r["detail"])

    def test_fails_on_cross_room_leak_in_recent_messages(self):
        self.state.broker["/api/hubbot/internal/context"] = {"recent_messages": [
            {"room_id": "direct:hubbot", "text": "ok"},
            {"room_id": "grp:other", "text": "leak"}]}
        r = check_by_id(canary.run_all_checks(self.config()), "runtime_and_context_diet")
        self.assertFalse(r["ok"])
        self.assertIn("grp:other", r["detail"])

    def test_fails_when_recent_messages_over_28(self):
        self.state.broker["/api/hubbot/internal/context"] = {"recent_messages": [
            {"room_id": "direct:hubbot", "text": "hi"} for _ in range(29)]}
        r = check_by_id(canary.run_all_checks(self.config()), "runtime_and_context_diet")
        self.assertFalse(r["ok"])
        self.assertIn("recent_messages", r["detail"])
        self.assertIn("(expected <= 28)", r["detail"])

    def test_fails_when_recent_messages_not_a_list(self):
        self.state.broker["/api/hubbot/internal/context"] = {"recent_messages": "nope"}
        r = check_by_id(canary.run_all_checks(self.config()), "runtime_and_context_diet")
        self.assertFalse(r["ok"])
        self.assertIn("recent_messages", r["detail"])


class TestCheck2Failures(CanaryTestCase):
    def test_fails_on_active_contradictory_memory(self):
        self.state.broker["/api/hubbot/memories"] = [
            {"id": "m1", "title": "주간 회의 요약 규칙", "active": True},
            {"id": "m3", "title": "업무방 분리 규칙", "active": True},
        ]
        r = check_by_id(canary.run_all_checks(self.config()), "memory_hygiene_and_fts_search")
        self.assertFalse(r["ok"])
        self.assertIn("업무방 분리", r["detail"])

    def test_superseded_contradictory_memory_is_ok(self):
        self.state.broker["/api/hubbot/memories"] = [
            {"id": "m1", "title": "주간 회의 요약 규칙", "active": True},
            {"id": "m3", "title": "구 업무방 분리 규칙", "active": False, "superseded": True},
        ]
        r = check_by_id(canary.run_all_checks(self.config()), "memory_hygiene_and_fts_search")
        self.assertTrue(r["ok"], msg=r["detail"])

    def test_fails_on_duplicate_active_titles(self):
        self.state.broker["/api/hubbot/memories"] = [
            {"id": "m1", "title": "주간 회의 요약 규칙", "active": True},
            {"id": "m4", "title": "주간 회의 요약 규칙", "active": True},
        ]
        r = check_by_id(canary.run_all_checks(self.config()), "memory_hygiene_and_fts_search")
        self.assertFalse(r["ok"])
        self.assertIn("duplicate", r["detail"])


class TestCheck3Failures(CanaryTestCase):
    def _turn_check(self):
        return check_by_id(canary.run_all_checks(self.config()), "anti_stub_and_truncation_guard")

    def _read_only_check_with_messages(self, messages):
        self.state.broker["/api/messages"] = messages
        cfg = self.config(include_live_turn=False, verify_bot_report=False)
        return check_by_id(canary.run_all_checks(cfg), "anti_stub_and_truncation_guard")

    def test_fails_on_stub_reply_live_turn(self):
        self.state.rust["/internal/turn"] = {"ok": True, "text": "요청을 처리했습니다."}
        r = self._turn_check()
        self.assertFalse(r["ok"])
        self.assertIn("stub", r["detail"])

    def test_fails_on_one_char_fragment_live_turn(self):
        self.state.rust["/internal/turn"] = {"ok": True, "text": "루"}
        r = self._turn_check()
        self.assertFalse(r["ok"])

    def test_fails_on_raw_direct_id_leak_live_turn(self):
        self.state.rust["/internal/turn"] = {
            "ok": True, "text": "메시지를 direct:mgjqq5rv 방으로 전달했습니다. 루틴도 확인했습니다."}
        r = self._turn_check()
        self.assertFalse(r["ok"])
        self.assertIn("direct", r["detail"])

    def test_fails_on_stub_reply_read_only(self):
        r = self._read_only_check_with_messages([
            {"id": 1, "sender_id": "ceo", "text": "확인해줘"},
            {"id": 2, "sender_id": "hubbot", "text": "요청을 처리했습니다."},
        ])
        self.assertFalse(r["ok"])
        self.assertIn("stub", r["detail"])

    def test_fails_on_fragment_reply_read_only(self):
        r = self._read_only_check_with_messages([
            {"id": 1, "sender_id": "ceo", "text": "확인해줘"},
            {"id": 2, "sender_id": "hubbot", "text": "루"},
        ])
        self.assertFalse(r["ok"])

    def test_fails_on_raw_direct_leak_read_only(self):
        r = self._read_only_check_with_messages([
            {"id": 1, "sender_id": "ceo", "text": "확인해줘"},
            {"id": 2, "sender_id": "hubbot", "text": "direct:mgjqq5rv 로 안내했습니다."},
        ])
        self.assertFalse(r["ok"])

    def test_old_stub_messages_before_latest_healthy_reply_are_ok(self):
        r = self._read_only_check_with_messages([
            {"id": 1, "sender_id": "hubbot", "text": "요청을 처리했습니다."},
            {"id": 2, "sender_id": "hubbot", "text": "루"},
            {"id": 3, "sender_id": "hubbot",
             "text": "루틴은 3개 모두 정상입니다. 운영도 안정적입니다. 조치 불필요합니다."},
        ])
        self.assertTrue(r["ok"], msg=r["detail"])

    def test_no_hubbot_reply_present_is_ok(self):
        r = self._read_only_check_with_messages([
            {"id": 1, "sender_id": "ceo", "text": "최근 대화 없음"},
        ])
        self.assertTrue(r["ok"], msg=r["detail"])

    def test_desc_ordered_messages_inspect_newest_hubbot_reply(self):
        # Broker /api/messages returns DESC (newest first): newest hubbot reply is
        # healthy, older stub must not false-fail.
        r = self._read_only_check_with_messages([
            {"id": 30, "from_id": "hubbot", "from_name": "HubBot",
             "text": "루틴은 3개 모두 정상입니다. 운영도 안정적입니다. 조치 불필요합니다."},
            {"id": 29, "sender_id": "ceo", "text": "확인해줘"},
            {"id": 28, "from_id": "hubbot", "text": "요청을 처리했습니다."},
        ])
        self.assertTrue(r["ok"], msg=r["detail"])

    def test_desc_ordered_messages_fail_when_newest_hubbot_reply_is_stub(self):
        r = self._read_only_check_with_messages([
            {"id": 30, "from_id": "hubbot", "from_name": "허브봇", "text": "요청을 처리했습니다."},
            {"id": 29, "sender_id": "ceo", "text": "확인해줘"},
            {"id": 28, "from_id": "hubbot",
             "text": "루틴은 3개 모두 정상입니다. 운영도 안정적입니다. 조치 불필요합니다."},
        ])
        self.assertFalse(r["ok"])
        self.assertIn("stub", r["detail"])


class TestCheck4And5Failures(CanaryTestCase):
    def test_fails_on_enabled_routine_error(self):
        self.state.broker["/hubbot/routines"] = [
            {"id": "r1", "name": "morning-brief", "enabled": True, "last_status": "error"}]
        r = check_by_id(canary.run_all_checks(self.config()), "routine_and_ops_audit")
        self.assertFalse(r["ok"])
        self.assertIn("last_status=error", r["detail"])

    def test_fails_on_self_audit_routine_failures(self):
        self.state.broker["/api/hubbot/internal/self-audit"] = {
            "ok": True, "routine_failures": [{"routine": "reserve-scan"}]}
        r = check_by_id(canary.run_all_checks(self.config()), "routine_and_ops_audit")
        self.assertFalse(r["ok"])
        self.assertIn("routine_failures", r["detail"])

    def test_fails_on_stuck_running_job(self):
        self.state.broker["/hubbot/jobs"] = {
            "ok": True, "runtime": "rust-rig",
            "jobs": [{"id": "j9", "status": "running", "started_at": time.time() - 3600}]}
        r = check_by_id(canary.run_all_checks(self.config()), "jobs_and_bot_report_contract")
        self.assertFalse(r["ok"])
        self.assertIn("stuck job", r["detail"])

    def test_fails_on_stuck_running_job_with_naive_iso_timestamp(self):
        self.state.broker["/hubbot/jobs"] = {
            "ok": True, "runtime": "rust-rig",
            "jobs": [{"id": "j10", "status": "running", "started_at": "2020-01-01T00:00:00"}]}
        r = check_by_id(canary.run_all_checks(self.config()), "jobs_and_bot_report_contract")
        self.assertFalse(r["ok"])
        self.assertIn("stuck job", r["detail"])

    def test_fails_on_wrong_jobs_runtime(self):
        self.state.broker["/hubbot/jobs"] = {"ok": True, "runtime": "python", "jobs": []}
        r = check_by_id(canary.run_all_checks(self.config()), "jobs_and_bot_report_contract")
        self.assertFalse(r["ok"])
        self.assertIn("rust-rig", r["detail"])

    def test_fails_on_bot_report_non_bool_digested(self):
        self.state.rust["/internal/bot-report"] = {"ok": True, "digested": "yes"}
        r = check_by_id(canary.run_all_checks(self.config()), "jobs_and_bot_report_contract")
        self.assertFalse(r["ok"])
        self.assertIn("digested", r["detail"])


class TestTokenRedaction(CanaryTestCase):
    def test_token_never_appears_in_output_even_on_http_errors(self):
        # Point the canary at a closed port so every request raises HttpError
        # with underlying urllib error text (headers included by urllib).
        cfg = canary.CanaryConfig(
            broker_url="http://127.0.0.1:1",
            rust_url="http://127.0.0.1:1",
            token="super-secret-bearer-token-987654",
            include_live_turn=True,
            verify_bot_report=True,
            timeout=2.0,
        )
        buf_out, buf_err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
            results = canary.run_all_checks(cfg)
            table = canary.format_table(results)
        combined = "\n".join(r["detail"] or "" for r in results) + table + buf_out.getvalue() + buf_err.getvalue()
        self.assertNotIn("super-secret-bearer-token-987654", combined)
        # Any Bearer value must also be scrubbed even if not the exact token.
        self.assertIsNone(re.search(r"(?i)bearer\s+[^\s*]+", combined.replace("Bearer ***REDACTED***", "")))
        self.assertFalse(all(r["ok"] for r in results))

    def test_redact_token_helper(self):
        token = "tok-abc123"
        msg = 'HTTP Error: Authorization: Bearer tok-abc123 (tok-abc123 leaked)'
        red = canary.redact_token(msg, token)
        self.assertNotIn(token, red)
        self.assertIn(canary.TOKEN_REDACT, red)

    def test_mock_rejects_missing_or_wrong_token(self):
        self.state.require_token = True
        cfg = self.config(token=None)
        results = canary.run_all_checks(cfg)
        for r in results:
            if r["id"] != "anti_stub_and_truncation_guard" or cfg.include_live_turn:
                self.assertFalse(r["ok"], msg=r["id"])


if __name__ == "__main__":
    unittest.main()
