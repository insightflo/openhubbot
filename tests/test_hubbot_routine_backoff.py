"""Offline tests for HubBot G1 routine bounded backoff retry, fail-closed
side-effect guard, persistent-failure briefing alerts, and additive DB upgrade.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from tests.test_broker_aliases import BROKER_PATH, REPO_ROOT, TOKEN, _create_legacy_db, _free_port

ROUTINES_PATH = REPO_ROOT / "hubbot_routines.ts"


def _run_bun(script: str, *, env_extra: dict[str, str] | None = None, timeout: float = 30.0) -> Any:
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(
        ["bun", "-e", script],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise AssertionError(f"bun failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
    if not lines:
        raise AssertionError(f"bun produced no output:\nSTDERR:\n{proc.stderr}")
    return json.loads(lines[-1])


class RoutineBackoffStoreUnitTests(unittest.TestCase):
    """Fast direct bun:sqlite tests for store math, quiet hours, and legacy DB migration."""

    def test_legacy_sqlite_schema_upgrades_additively_preserving_existing_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "legacy.db"
            conn = sqlite3.connect(db_path)
            try:
                conn.executescript(
                    """
                    CREATE TABLE hubbot_routines (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      title TEXT NOT NULL,
                      prompt TEXT NOT NULL,
                      schedule_kind TEXT NOT NULL DEFAULT 'interval',
                      interval_minutes INTEGER NOT NULL DEFAULT 120,
                      time_of_day TEXT NOT NULL DEFAULT '09:00',
                      days_of_week_json TEXT NOT NULL DEFAULT '[]',
                      timezone TEXT NOT NULL DEFAULT 'Asia/Seoul',
                      notify_policy TEXT NOT NULL DEFAULT 'changes_only',
                      allow_bot_outreach INTEGER NOT NULL DEFAULT 1,
                      quiet_hours_start TEXT NOT NULL DEFAULT '',
                      quiet_hours_end TEXT NOT NULL DEFAULT '',
                      enabled INTEGER NOT NULL DEFAULT 1,
                      next_run_at INTEGER NOT NULL DEFAULT 0,
                      last_run_at INTEGER NOT NULL DEFAULT 0,
                      last_status TEXT NOT NULL DEFAULT 'idle',
                      last_summary TEXT NOT NULL DEFAULT '',
                      run_count INTEGER NOT NULL DEFAULT 0,
                      consecutive_failures INTEGER NOT NULL DEFAULT 0,
                      created_at INTEGER NOT NULL,
                      updated_at INTEGER NOT NULL
                    );
                    CREATE TABLE hubbot_routine_runs (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      routine_id INTEGER NOT NULL,
                      trigger TEXT NOT NULL DEFAULT 'schedule',
                      status TEXT NOT NULL,
                      notified INTEGER NOT NULL DEFAULT 0,
                      actions_json TEXT NOT NULL DEFAULT '[]',
                      summary TEXT NOT NULL DEFAULT '',
                      started_at INTEGER NOT NULL,
                      finished_at INTEGER NOT NULL
                    );
                    INSERT INTO hubbot_routines (id, title, prompt, interval_minutes, next_run_at, created_at, updated_at)
                    VALUES (1, '레거시 루틴', '점검', 240, 1800000000000, 1700000000000, 1700000000000);
                    INSERT INTO hubbot_routine_runs (routine_id, trigger, status, notified, actions_json, summary, started_at, finished_at)
                    VALUES (1, 'schedule', 'ok', 1, '["list_tasks"]', '레거시 성공', 1700000000000, 1700000005000);
                    """
                )
                conn.commit()
            finally:
                conn.close()

            script = f"""
import {{ Database }} from "bun:sqlite";
import {{ HubBotRoutinesStore }} from {json.dumps(str(ROUTINES_PATH))};

const db = new Database({json.dumps(str(db_path))});
const store = new HubBotRoutinesStore(db);
const before = store.getRoutine(1, true);
const recorded = store.recordRunResult(1, {{
  trigger: "schedule",
  status: "error",
  summary: "timeout after partial read",
  actions: ["list_tasks"],
  timed_out: true,
  partial_result: true,
  has_side_effects: false,
  side_effect_actions: [],
  started_at: 1700000100000,
  finished_at: 1700000105000,
  slot_key: "upgrade-run-1",
}});
const columns = db.query("PRAGMA table_info(hubbot_routine_runs)").all().map((row) => row.name);
console.log(JSON.stringify({{
  columns,
  legacyRun: before.recent_runs[0],
  newRun: recorded.run,
  retryScheduled: Boolean(recorded.retry_scheduled),
  retryCount: recorded.routine.retry_count,
}}));
"""
            out = _run_bun(script)
            for col in ("timed_out", "partial_result", "has_side_effects", "side_effect_actions_json"):
                self.assertIn(col, out["columns"])
            legacy = out["legacyRun"]
            self.assertEqual(legacy["summary"], "레거시 성공")
            self.assertFalse(legacy["timed_out"])
            self.assertFalse(legacy["partial_result"])
            self.assertFalse(legacy["has_side_effects"])
            self.assertEqual(legacy["side_effect_actions"], [])

            new_run = out["newRun"]
            self.assertTrue(new_run["timed_out"])
            self.assertTrue(new_run["partial_result"])
            self.assertFalse(new_run["has_side_effects"])
            self.assertEqual(new_run["side_effect_actions"], [])
            self.assertTrue(out["retryScheduled"])
            self.assertEqual(out["retryCount"], 1)

    def test_backoff_respects_quiet_hours_and_never_pushes_past_normal_schedule(self) -> None:
        script = f"""
import {{ Database }} from "bun:sqlite";
import {{ HubBotRoutinesStore }} from {json.dumps(str(ROUTINES_PATH))};

const db = new Database(":memory:");
const store = new HubBotRoutinesStore(db);

// 1) Quiet hours 23:00-07:00 Asia/Seoul: failure at 22:55 KST -> +10m lands at 23:05 KST (inside quiet),
//    so retry must be shifted to 07:00 KST next morning (still < 24h daily next run at 12:00 KST).
const failAtQuiet = Date.parse("2026-04-20T13:55:00Z"); // 22:55 KST
const quietRoutine = store.createRoutine({{
  title: "야간 조용한 루틴",
  prompt: "점검",
  schedule_kind: "daily",
  time_of_day: "12:00",
  timezone: "Asia/Seoul",
  quiet_hours_start: "23:00",
  quiet_hours_end: "07:00",
}}, failAtQuiet);
const quietRes = store.recordRunResult(quietRoutine.id, {{
  trigger: "schedule",
  status: "error",
  summary: "read-only timeout",
  has_side_effects: false,
  started_at: failAtQuiet - 1000,
  finished_at: failAtQuiet,
  slot_key: "quiet-1",
}});

// 2) Short 5-minute interval routine with 10-minute retry base: retry must NOT push next_run_at past +5m!
const baseTs = Date.parse("2026-04-20T03:00:00Z");
const shortRoutine = store.createRoutine({{
  title: "5분 루틴",
  prompt: "빠른 점검",
  schedule_kind: "interval",
  interval_minutes: 5,
}}, baseTs);
const shortFail1 = store.recordRunResult(shortRoutine.id, {{
  trigger: "schedule",
  status: "error",
  summary: "timeout #1",
  has_side_effects: false,
  started_at: baseTs - 500,
  finished_at: baseTs,
  slot_key: "short-1",
}});
const shortFail2 = store.recordRunResult(shortRoutine.id, {{
  trigger: "schedule",
  status: "error",
  summary: "timeout #2",
  has_side_effects: false,
  started_at: baseTs + 500,
  finished_at: baseTs + 1000,
  slot_key: "short-2",
}});

console.log(JSON.stringify({{
  quietRetryScheduled: Boolean(quietRes.retry_scheduled),
  quietNextRunAt: quietRes.routine.next_run_at,
  expectedQuietEnd: Date.parse("2026-04-20T22:00:00Z"), // 2026-04-21 07:00 KST
  short1RetryScheduled: Boolean(shortFail1.retry_scheduled),
  short1SkippedReason: shortFail1.retry_skipped_reason ?? null,
  short1NextDeltaMs: shortFail1.routine.next_run_at - baseTs,
  short1Alert: Boolean(shortFail1.persistent_failure_alert_needed),
  short2Alert: Boolean(shortFail2.persistent_failure_alert_needed),
  short2Failures: shortFail2.routine.consecutive_failures,
}}));
"""
        out = _run_bun(script)
        self.assertTrue(out["quietRetryScheduled"])
        self.assertEqual(out["quietNextRunAt"], out["expectedQuietEnd"])
        self.assertFalse(out["short1RetryScheduled"])
        self.assertEqual(out["short1SkippedReason"], "normal_schedule_sooner")
        self.assertEqual(out["short1NextDeltaMs"], 5 * 60_000)
        self.assertFalse(out["short1Alert"])
        self.assertTrue(out["short2Alert"])
        self.assertEqual(out["short2Failures"], 2)


class RoutineBackoffBrokerTests(unittest.TestCase):
    """End-to-end broker HTTP + SQLite tests for backoff retry, side-effect guard, and deduped alerts."""

    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tempdir.name) / "hub.db"
        _create_legacy_db(self.db_path)
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        env = os.environ.copy()
        env.update(
            {
                "PORT": str(self.port),
                "HOST": "127.0.0.1",
                "HUB_TOKEN": TOKEN,
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                "CLAUDE_PEERS_DB": str(self.db_path),
                "CLAUDE_PEERS_HUB_MODE": "local",
                "HUBBOT_RUST_ENABLED": "0",
                "HUBBOT_ROUTINE_INTERVAL_MS": "0",
                "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
                "PEERS_SCHEDULE_AUTO_WAKEUP": "0",
                "VAPID_PUBLIC_KEY": "",
                "VAPID_PRIVATE_KEY": "",
                "HUBBOT_ROUTINE_RETRY_MAX": "2",
                "HUBBOT_ROUTINE_RETRY_BASE_MS": "600000",
            }
        )
        self.process = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.time() + 10.0
        while time.time() < deadline:
            if self.process.poll() is not None:
                out, err = self.process.communicate()
                self.fail(f"broker exited early:\nSTDOUT:{out}\nSTDERR:{err}")
            try:
                urllib.request.urlopen(f"{self.base}/health", timeout=0.5).close()
                return
            except OSError:
                time.sleep(0.02)
        self.fail("broker did not become healthy")

    def tearDown(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)
        if getattr(self, "process", None):
            if self.process.stdout:
                self.process.stdout.close()
            if self.process.stderr:
                self.process.stderr.close()
        self.tempdir.cleanup()

    def req(self, method: str, path: str, body: dict[str, Any] | None = None, status: int = 200) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {TOKEN}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=5) as resp:
                raw = resp.read().decode("utf-8")
                self.assertEqual(resp.status, status, f"{method} {path}: {raw}")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
            self.assertEqual(exc.code, status, f"{method} {path}: {raw}")
            return json.loads(raw) if raw else {}

    def create_routine(self, title: str, interval_minutes: int = 240) -> dict[str, Any]:
        created = self.req(
            "POST",
            "/api/hubbot/routines",
            {
                "title": title,
                "prompt": "승인카드 점검",
                "schedule_kind": "interval",
                "interval_minutes": interval_minutes,
                "notify_policy": "changes_only",
            },
            status=201,
        )
        return dict(created["routine"])

    def record_run(self, routine_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        return self.req("POST", f"/api/hubbot/internal/routines/{routine_id}/record-run", payload, status=200)

    def pending_briefing_items(self) -> list[dict[str, Any]]:
        return list(self.req("GET", "/api/hubbot/internal/briefing-items")["items"])

    def test_readonly_bounded_backoff_cap_deduped_alert_and_recovery_reset(self) -> None:
        routine = self.create_routine("읽기전용 백오프 루틴", interval_minutes=240)
        rid = routine["id"]
        # Anchor at 2026-04-20T03:00:00Z (12:00 KST, same local day across attempts).
        base_ts = 1_776_654_000_000

        # Failure 1: retry_count 0 -> 1, next_run_at = finished_at + 10m, NO persistent alert yet.
        r1 = self.record_run(
            rid,
            {
                "trigger": "schedule",
                "status": "error",
                "summary": "routine internal deadline exceeded after 290000ms (synthesis_llm_timeout)",
                "actions": ["list_tasks"],
                "timed_out": True,
                "partial_result": True,
                "has_side_effects": False,
                "side_effect_actions": [],
                "started_at": base_ts - 2_000,
                "finished_at": base_ts,
                "slot_key": "bo-1",
            },
        )
        self.assertTrue(r1.get("retry_scheduled"), r1)
        self.assertFalse(r1.get("persistent_failure_alert_needed", False), r1)
        self.assertEqual(r1["routine"]["retry_count"], 1)
        self.assertEqual(r1["routine"]["consecutive_failures"], 1)
        self.assertEqual(r1["routine"]["next_run_at"], base_ts + 10 * 60_000)
        self.assertTrue(r1["run"]["timed_out"])
        self.assertTrue(r1["run"]["partial_result"])
        self.assertFalse(r1["run"]["has_side_effects"])
        self.assertEqual(self.pending_briefing_items(), [])

        # Failure 2: retry_count 1 -> 2, next_run_at = finished_at + 30m, NO persistent alert yet.
        t2 = base_ts + 10 * 60_000
        r2 = self.record_run(
            rid,
            {
                "trigger": "schedule",
                "status": "error",
                "summary": "routine internal deadline exceeded #2",
                "actions": ["list_tasks"],
                "timed_out": True,
                "partial_result": True,
                "has_side_effects": False,
                "side_effect_actions": [],
                "started_at": t2 - 2_000,
                "finished_at": t2,
                "slot_key": "bo-2",
            },
        )
        self.assertTrue(r2.get("retry_scheduled"), r2)
        self.assertFalse(r2.get("persistent_failure_alert_needed", False), r2)
        self.assertEqual(r2["routine"]["retry_count"], 2)
        self.assertEqual(r2["routine"]["consecutive_failures"], 2)
        self.assertEqual(r2["routine"]["next_run_at"], t2 + 30 * 60_000)
        self.assertEqual(self.pending_briefing_items(), [])

        # Failure 3: retries exhausted (cap=2) -> stops at cap, returns to normal 240m schedule, emits alert!
        t3 = t2 + 30 * 60_000
        r3 = self.record_run(
            rid,
            {
                "trigger": "schedule",
                "status": "error",
                "summary": "routine internal deadline exceeded #3",
                "actions": ["list_tasks"],
                "timed_out": True,
                "partial_result": True,
                "has_side_effects": False,
                "side_effect_actions": [],
                "started_at": t3 - 2_000,
                "finished_at": t3,
                "slot_key": "bo-3",
            },
        )
        self.assertFalse(r3.get("retry_scheduled", False), r3)
        self.assertTrue(r3.get("persistent_failure_alert_needed"), r3)
        self.assertEqual(r3["routine"]["retry_count"], 2)
        self.assertEqual(r3["routine"]["consecutive_failures"], 3)
        self.assertEqual(r3["routine"]["next_run_at"], t3 + 240 * 60_000)
        alerts = self.pending_briefing_items()
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["kind"], "blocker")
        self.assertEqual(alerts[0]["priority"], 5)
        self.assertEqual(alerts[0]["dedup_key"], f"routine:persistent_failure:{rid}:2026-04-20")
        self.assertIn("연속 3회 실패", alerts[0]["summary"])

        # Failure 4 on the same day -> deduplicated in place (still 1 briefing item, zero spam!).
        t4 = t3 + 240 * 60_000
        r4 = self.record_run(
            rid,
            {
                "trigger": "schedule",
                "status": "error",
                "summary": "routine internal deadline exceeded #4",
                "actions": [],
                "timed_out": True,
                "partial_result": False,
                "has_side_effects": False,
                "side_effect_actions": [],
                "started_at": t4 - 1_000,
                "finished_at": t4,
                "slot_key": "bo-4",
            },
        )
        self.assertTrue(r4.get("persistent_failure_alert_needed"), r4)
        self.assertEqual(r4["routine"]["retry_count"], 2)
        self.assertEqual(r4["routine"]["consecutive_failures"], 4)
        alerts_after = self.pending_briefing_items()
        self.assertEqual(len(alerts_after), 1)
        self.assertEqual(alerts_after[0]["id"], alerts[0]["id"])
        self.assertIn("연속 4회 실패", alerts_after[0]["summary"])

        # Recovery (status=ok) resets retry_count=0 and consecutive_failures=0.
        t5 = t4 + 60_000
        r5 = self.record_run(
            rid,
            {
                "trigger": "schedule",
                "status": "ok",
                "summary": "정상 점검 완료",
                "actions": ["list_tasks"],
                "timed_out": False,
                "partial_result": False,
                "has_side_effects": False,
                "side_effect_actions": [],
                "started_at": t5 - 1_000,
                "finished_at": t5,
                "slot_key": "bo-5",
            },
        )
        self.assertEqual(r5["routine"]["retry_count"], 0)
        self.assertEqual(r5["routine"]["consecutive_failures"], 0)

    def test_fail_closed_side_effect_guard_blocks_early_retry_and_emits_alert(self) -> None:
        base_ts = 1_776_654_000_000

        # Case 1: Explicit has_side_effects=true -> NO early retry, retry_count stays 0, alert emitted.
        r_se = self.create_routine("부작용 포함 루틴", interval_minutes=240)
        res_se = self.record_run(
            r_se["id"],
            {
                "trigger": "schedule",
                "status": "error",
                "summary": "routine internal deadline exceeded after 290000ms [tools=2, side_effects=1]",
                "actions": ["list_tasks", "send_message_to_bot"],
                "timed_out": True,
                "partial_result": True,
                "has_side_effects": True,
                "side_effect_actions": ["send_message_to_bot"],
                "started_at": base_ts - 5_000,
                "finished_at": base_ts,
                "slot_key": "se-1",
            },
        )
        self.assertFalse(res_se.get("retry_scheduled", False), res_se)
        self.assertEqual(res_se.get("retry_skipped_reason"), "side_effects_present")
        self.assertTrue(res_se.get("persistent_failure_alert_needed"), res_se)
        self.assertEqual(res_se["routine"]["retry_count"], 0)
        self.assertGreaterEqual(res_se["routine"]["next_run_at"], base_ts + 200 * 60_000)
        self.assertTrue(res_se["run"]["has_side_effects"])
        self.assertEqual(res_se["run"]["side_effect_actions"], ["send_message_to_bot"])

        # Case 2: Legacy sidecar omits has_side_effects with non-empty actions -> FAIL-CLOSED!
        r_legacy = self.create_routine("구버전 사이드카 루틴", interval_minutes=240)
        res_legacy = self.record_run(
            r_legacy["id"],
            {
                "trigger": "schedule",
                "status": "error",
                "summary": "legacy sidecar timeout",
                "actions": ["upsert_bot_schedule"],
                "started_at": base_ts - 5_000,
                "finished_at": base_ts,
                "slot_key": "legacy-1",
            },
        )
        self.assertFalse(res_legacy.get("retry_scheduled", False), res_legacy)
        self.assertEqual(res_legacy.get("retry_skipped_reason"), "unknown_side_effects")
        self.assertTrue(res_legacy.get("persistent_failure_alert_needed"), res_legacy)
        self.assertEqual(res_legacy["routine"]["retry_count"], 0)
        self.assertGreaterEqual(res_legacy["routine"]["next_run_at"], base_ts + 200 * 60_000)

        # Case 3: Broker HTTP timeout / crashing sidecar omits has_side_effects WITH actions=[] ->
        # STILL FAIL-CLOSED! Never auto-retry when zero side effects is not explicitly confirmed.
        r_empty_unknown = self.create_routine("응답 유실 루틴", interval_minutes=240)
        res_empty_unknown = self.record_run(
            r_empty_unknown["id"],
            {
                "trigger": "schedule",
                "status": "error",
                "summary": "broker http timeout after sidecar started",
                "actions": [],
                "timed_out": True,
                "started_at": base_ts - 5_000,
                "finished_at": base_ts,
                "slot_key": "empty-unknown-1",
            },
        )
        self.assertFalse(res_empty_unknown.get("retry_scheduled", False), res_empty_unknown)
        self.assertEqual(res_empty_unknown.get("retry_skipped_reason"), "unknown_side_effects")
        self.assertTrue(res_empty_unknown.get("persistent_failure_alert_needed"), res_empty_unknown)
        self.assertEqual(res_empty_unknown["routine"]["retry_count"], 0)
        self.assertGreaterEqual(res_empty_unknown["routine"]["next_run_at"], base_ts + 200 * 60_000)

        # All three emitted deduplicated blocker alerts in hubbot_briefing_items.
        alerts = {item["dedup_key"]: item for item in self.pending_briefing_items()}
        self.assertIn(f"routine:persistent_failure:{r_se['id']}:2026-04-20", alerts)
        self.assertIn(f"routine:persistent_failure:{r_legacy['id']}:2026-04-20", alerts)
        self.assertIn(f"routine:persistent_failure:{r_empty_unknown['id']}:2026-04-20", alerts)
        self.assertIn("send_message_to_bot", alerts[f"routine:persistent_failure:{r_se['id']}:2026-04-20"]["summary"])
        self.assertIn("구버전 사이드카", alerts[f"routine:persistent_failure:{r_legacy['id']}:2026-04-20"]["summary"])
        self.assertIn("부작용 여부 미확인", alerts[f"routine:persistent_failure:{r_empty_unknown['id']}:2026-04-20"]["summary"])


if __name__ == "__main__":
    unittest.main()
