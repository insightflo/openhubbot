"""Offline end-to-end tests for Huly S6 usage receipts + S7 rich presence.

Covers:

1. SQLite Upgrade Gate for ``hubbot_routines.ts`` — populated pre-S6 and
   partially upgraded databases survive double initialization, legacy rows keep
   all-NULL receipt fields, new receipts round-trip after reopen, and the
   pre-existing rows/indexes stay intact.
2. Full S6 receipt flow with nonzero values — scheduled ``record-run``, manual
   sync/async runs through the Rust proxy outcome projection, claim-token
   retry/dedup, missing-receipt legacy senders, and the full cost matrix
   (positive, known ``0.0``, ``unknown/null``, ``unknown/0``, ``known/null``,
   missing, malformed) through persistence plus KO/EN formatting.
3. Full S7 presence flow — batched lookups beyond the 50/120 preview caps,
   array ``assignees.includes(peer.id)`` membership, offline/human/host
   exclusion, stale clamp preservation, strict precedence, deterministic
   lowest-id tie-break, resolved/cleared items, substring near-match safety,
   and the idle/stale-clamped Stop-target/false-typing regression using the
   REAL ``peerActivity`` extracted from ``dashboard.html``.
4. HubBot local derivation (``hubbot-pending-<time>-<seq>`` never contributes
   digits), the exact 27-key cold ``snapshot.hubbot`` contract, and the exact
   3-key ``alert_init`` peer contract.
5. Web DOM/Node tests — ``formatUsageReceiptBadge(receipt, isKo)`` strictly
   honoring ``isKo``, receipt lines rendering in the routine list, immediate
   run, refreshed list, and job cards; ``$0.0000`` for valid free known runs,
   never ``$0`` for unknown cost, null tokens never rendered as ``0``.

Everything runs against real local broker subprocesses, Bun, Node and
linkedom; no external network access is used.
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
import unittest
import urllib.parse
from pathlib import Path
from typing import Any

from tests.test_hubbot_routines import (
    HubBotRoutinesTestCase,
    MockLLMServer,
    _run_bun_script,
    _wait_for,
)
from tests.test_hubbot_rust_proxy import MockRustHubBotServer
from tests.test_alerts_stream import SSEClient
from tests.test_hubbot_ops import HubBotOpsTestCase

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_PATH = ROOT / "dashboard.html"
ROUTINES_PATH = ROOT / "hubbot_routines.ts"

RECEIPT_FIELDS = (
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "tool_calls",
    "duration_ms",
    "provider",
    "model",
    "cost_usd",
    "cost_status",
)

SNAPSHOT_HUBBOT_KEYS = {
    "id",
    "name",
    "display_name",
    "kind",
    "is_builtin",
    "status",
    "online",
    "room_id",
    "activity",
    "activity_detail",
    "summary",
    "mode",
    "provider",
    "auth_type",
    "model",
    "configured",
    "confirm_before_action",
    "auto_welcome",
    "avatar_id",
    "avatar_color",
    "pending_action",
    "last_message",
    "proactive_watchdog",
    "stall_threshold_minutes",
    "needs_you_count",
    "active_memories_count",
    "running_missions_count",
}

# Pre-S6 legacy schema for hubbot_routines + hubbot_routine_runs.
LEGACY_ROUTINES_SCHEMA = """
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
)
"""
LEGACY_RUNS_SCHEMA = """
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
)
"""


def _create_legacy_db(db_path: Path, *, partial_columns: tuple[str, ...] = ()) -> None:
    """Build a populated pre-S6 database, optionally pre-upgraded with only a
    subset of the 9 receipt columns (partial upgrade simulation)."""
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(LEGACY_ROUTINES_SCHEMA)
        conn.execute(LEGACY_RUNS_SCHEMA)
        conn.execute(
            "CREATE INDEX idx_hubbot_routines_due ON hubbot_routines(enabled, next_run_at)"
        )
        conn.execute(
            "CREATE INDEX idx_hubbot_routine_runs_routine ON hubbot_routine_runs(routine_id, finished_at DESC)"
        )
        partial_types = {
            "input_tokens": "INTEGER",
            "output_tokens": "INTEGER",
            "total_tokens": "INTEGER",
            "tool_calls": "INTEGER",
            "duration_ms": "INTEGER",
            "provider": "TEXT",
            "model": "TEXT",
            "cost_usd": "REAL",
            "cost_status": "TEXT",
        }
        for column in partial_columns:
            conn.execute(f"ALTER TABLE hubbot_routine_runs ADD COLUMN {column} {partial_types[column]}")
        now = int(time.time() * 1000)
        conn.execute(
            "INSERT INTO hubbot_routines (title, prompt, schedule_kind, interval_minutes, next_run_at, created_at, updated_at)"
            " VALUES ('레거시 루틴', '레거시 지시', 'interval', 30, 0, ?, ?)",
            (now, now),
        )
        for index in range(2):
            conn.execute(
                "INSERT INTO hubbot_routine_runs (routine_id, trigger, status, notified, actions_json, summary, started_at, finished_at)"
                " VALUES (1, 'schedule', 'ok', 1, '[\"list_tasks\"]', ?, ?, ?)",
                (f"레거시 실행 {index}", now - 10_000 + index, now - 9_000 + index),
            )
        conn.commit()
    finally:
        conn.close()


# Bun upgrade-gate script: opens the legacy database, initializes the schema
# TWICE (double init), reads the legacy rows through the public row mapping,
# writes a new nonzero receipt run, closes, reopens and reads it back.
UPGRADE_GATE_SCRIPT = """
import { Database } from "bun:sqlite";
import { ensureHubBotRoutinesSchema, HubBotRoutinesStore } from __ROUTINES_PATH__;

const dbPath = __DB_PATH__;
const db = new Database(dbPath);
ensureHubBotRoutinesSchema(db);
ensureHubBotRoutinesSchema(db); // double init must be a no-op
const store = new HubBotRoutinesStore(db); // constructor runs a third init
const routines = store.listRoutines({ includeRuns: true });
const legacyRuns = routines.length ? routines[0].recent_runs : [];
const saved = store.recordRunResult(1, {
  trigger: "schedule",
  status: "ok",
  notified: true,
  actions: ["list_tasks"],
  summary: "새 실행",
  started_at: 1000,
  finished_at: 2000,
  receipt: {
    input_tokens: 1200,
    output_tokens: 340,
    total_tokens: 1540,
    tool_calls: 3,
    duration_ms: 4200,
    provider: "openai",
    model: "gpt-test",
    cost_usd: 0.0123,
    cost_status: "known",
  },
});
db.close();

const db2 = new Database(dbPath);
const store2 = new HubBotRoutinesStore(db2);
const afterReopen = store2.listRoutines({ includeRuns: true });
const columns = db2.query("PRAGMA table_info(hubbot_routine_runs)").all().map((row) => row.name);
const indexes = db2.query("SELECT name FROM sqlite_master WHERE type = 'index' ORDER BY name").all().map((row) => row.name);
const legacyNulls = db2.query(
  "SELECT input_tokens, output_tokens, total_tokens, tool_calls, duration_ms, provider, model, cost_usd, cost_status FROM hubbot_routine_runs WHERE id <= 2 ORDER BY id"
).all();
db2.close();
console.log(JSON.stringify({
  legacyRuns,
  savedRun: saved.run,
  savedRoutineRecent: saved.routine.recent_runs,
  reopenRuns: afterReopen.length ? afterReopen[0].recent_runs : [],
  columns,
  indexes,
  legacyNulls,
}));
"""


class RoutinesSqliteUpgradeGateTests(unittest.TestCase):
    """SQLite Upgrade Gate for hubbot_routines.ts (brief lines 104-112)."""

    maxDiff = None

    def _run_gate(self, *, partial_columns: tuple[str, ...] = ()) -> tuple[dict[str, Any], Path]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db_path = Path(tmp.name) / "peers.db"
        _create_legacy_db(db_path, partial_columns=partial_columns)
        script = (
            UPGRADE_GATE_SCRIPT.replace("__ROUTINES_PATH__", json.dumps(str(ROUTINES_PATH)))
            .replace("__DB_PATH__", json.dumps(str(db_path)))
        )
        out = _run_bun_script(script)
        return out, db_path

    def _assert_gate_invariants(self, out: dict[str, Any], db_path: Path) -> None:
        # 1) All 9 receipt columns exist after init.
        for column in RECEIPT_FIELDS:
            self.assertIn(column, out["columns"])
        # 2) Pre-existing indexes survived the upgrade.
        self.assertIn("idx_hubbot_routines_due", out["indexes"])
        self.assertIn("idx_hubbot_routine_runs_routine", out["indexes"])
        self.assertIn("idx_hubbot_routine_runs_slot_key", out["indexes"])
        self.assertIn("slot_key", out["columns"])
        # 3) Legacy rows keep all-NULL receipt fields (never fabricated zeros).
        self.assertEqual(len(out["legacyNulls"]), 2)
        for row in out["legacyNulls"]:
            for column in RECEIPT_FIELDS:
                self.assertIsNone(row[column], f"legacy row must keep NULL {column}")
        # 4) The public mapping exposes the legacy runs with null receipt fields.
        self.assertGreaterEqual(len(out["legacyRuns"]), 1)
        for run in out["legacyRuns"]:
            for column in RECEIPT_FIELDS:
                self.assertIn(column, run)
                self.assertIsNone(run[column], f"public legacy run must expose null {column}")
        # 5) The new receipt run round-trips with exact nonzero values.
        saved = out["savedRun"]
        self.assertEqual(saved["input_tokens"], 1200)
        self.assertEqual(saved["output_tokens"], 340)
        self.assertEqual(saved["total_tokens"], 1540)
        self.assertEqual(saved["tool_calls"], 3)
        self.assertEqual(saved["duration_ms"], 4200)
        self.assertEqual(saved["provider"], "openai")
        self.assertEqual(saved["model"], "gpt-test")
        self.assertAlmostEqual(saved["cost_usd"], 0.0123, places=6)
        self.assertEqual(saved["cost_status"], "known")
        # 6) After reopen the receipt survives and legacy rows are still null.
        reopened = {run["id"]: run for run in out["reopenRuns"]}
        new_run = reopened.get(saved["id"])
        self.assertIsNotNone(new_run)
        assert new_run is not None
        self.assertEqual(new_run["total_tokens"], 1540)
        self.assertEqual(new_run["cost_status"], "known")
        legacy_ids = [run["id"] for run in out["reopenRuns"] if run["id"] != saved["id"]]
        self.assertEqual(len(legacy_ids), 2)
        for run in out["reopenRuns"]:
            if run["id"] in legacy_ids:
                self.assertIsNone(run["cost_usd"])
                self.assertIsNone(run["cost_status"])
                self.assertIsNone(run["total_tokens"])
        # 7) Old rows and their original columns are intact in the raw table.
        conn = sqlite3.connect(db_path)
        try:
            row = conn.execute(
                "SELECT summary, trigger, status FROM hubbot_routine_runs WHERE id = 1"
            ).fetchone()
            self.assertEqual(row[0], "레거시 실행 0")
            self.assertEqual(row[1], "schedule")
            count = conn.execute("SELECT COUNT(*) FROM hubbot_routines").fetchone()[0]
            self.assertEqual(count, 1)
        finally:
            conn.close()

    def test_populated_pre_s6_db_double_init_then_receipt_roundtrip(self) -> None:
        out, db_path = self._run_gate()
        self._assert_gate_invariants(out, db_path)

    def test_partially_upgraded_db_completes_without_duplicate_column_errors(self) -> None:
        # Simulate a crash mid-upgrade: only 4 of the 9 columns exist.
        out, db_path = self._run_gate(
            partial_columns=("input_tokens", "output_tokens", "total_tokens", "cost_usd"),
        )
        self._assert_gate_invariants(out, db_path)


class UsageReceiptRecordRunTests(HubBotRoutinesTestCase):
    """S6 E2E through the internal scheduled ``record-run`` entry point."""

    def _create_routine(self) -> dict[str, Any]:
        return self.create_routine(
            {"title": "영수증 점검", "prompt": "상태 점검", "schedule_kind": "daily", "time_of_day": "09:00"}
        )

    def _record_run(self, routine_id: int, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        payload = {
            "status": "ok",
            "trigger": "schedule",
            "notified": True,
            "actions": ["list_tasks"],
            "summary": "스케줄 실행 완료",
            "started_at": int(time.time() * 1000) - 5000,
            "finished_at": int(time.time() * 1000),
            **body,
        }
        return self.request("POST", f"/api/hubbot/internal/routines/{routine_id}/record-run", payload)

    def test_scheduled_record_run_with_nonzero_receipt_exposes_nine_flat_fields(self) -> None:
        routine = self._create_routine()
        status, body = self._record_run(
            routine["id"],
            {
                "receipt": {
                    "input_tokens": 2048,
                    "output_tokens": 512,
                    "total_tokens": 2560,
                    "tool_calls": 4,
                    "duration_ms": 9300,
                    "provider": "openai",
                    "model": "gpt-4o-mini",
                    "cost_usd": 0.0347,
                    "cost_status": "known",
                }
            },
        )
        self.assertEqual(status, 200, body)
        run = body["run"]
        self.assertEqual(run["input_tokens"], 2048)
        self.assertEqual(run["output_tokens"], 512)
        self.assertEqual(run["total_tokens"], 2560)
        self.assertEqual(run["tool_calls"], 4)
        self.assertEqual(run["duration_ms"], 9300)
        self.assertEqual(run["provider"], "openai")
        self.assertEqual(run["model"], "gpt-4o-mini")
        self.assertAlmostEqual(run["cost_usd"], 0.0347, places=6)
        self.assertEqual(run["cost_status"], "known")
        # Both `run` AND `recent_runs[]` expose the flat receipt fields.
        recent = body["routine"]["recent_runs"]
        self.assertEqual(len(recent), 1)
        self.assertEqual(recent[0]["total_tokens"], 2560)
        self.assertEqual(recent[0]["cost_status"], "known")
        # The list endpoint exposes them too.
        listed = {entry["id"]: entry for entry in self.list_routines()}[routine["id"]]
        self.assertEqual(listed["recent_runs"][0]["total_tokens"], 2560)
        # And persistence is real SQLite state, not a response projection.
        row = self.sqlite_one(
            "SELECT input_tokens, output_tokens, total_tokens, tool_calls, duration_ms, provider, model, cost_usd, cost_status"
            " FROM hubbot_routine_runs WHERE routine_id = ?",
            (routine["id"],),
        )
        self.assertEqual(tuple(row[:5]), (2048, 512, 2560, 4, 9300))
        self.assertEqual(row[5], "openai")
        self.assertEqual(row[6], "gpt-4o-mini")
        self.assertAlmostEqual(row[7], 0.0347, places=6)
        self.assertEqual(row[8], "known")

    def test_flat_fallback_fields_are_accepted_alongside_nested_receipt(self) -> None:
        routine = self._create_routine()
        status, body = self._record_run(
            routine["id"],
            {
                "input_tokens": 100,
                "output_tokens": 50,
                "total_tokens": 150,
                "tool_calls": 1,
                "duration_ms": 800,
                "provider": "zhipu",
                "model": "glm-test",
                "cost_usd": 0.0,
                "cost_status": "known",
            },
        )
        self.assertEqual(status, 200, body)
        run = body["run"]
        self.assertEqual(run["total_tokens"], 150)
        # A valid free run keeps known/0.0 — never rewritten to unknown.
        self.assertEqual(run["cost_status"], "known")
        self.assertEqual(run["cost_usd"], 0.0)

    def test_cost_matrix_normalization(self) -> None:
        routine = self._create_routine()
        cases: list[tuple[str, dict[str, Any], str, float | None]] = [
            ("positive_known", {"cost_status": "known", "cost_usd": 0.42}, "known", 0.42),
            ("valid_free_known_zero", {"cost_status": "known", "cost_usd": 0.0}, "known", 0.0),
            ("unknown_null", {"cost_status": "unknown", "cost_usd": None}, "unknown", None),
            ("contradictory_unknown_zero", {"cost_status": "unknown", "cost_usd": 0}, "unknown", None),
            ("contradictory_known_null", {"cost_status": "known", "cost_usd": None}, "unknown", None),
            ("negative_known", {"cost_status": "known", "cost_usd": -1.5}, "unknown", None),
            ("malformed_string_status", {"cost_status": "maybe", "cost_usd": 0.5}, "unknown", None),
            ("malformed_nan_cost", {"cost_status": "known", "cost_usd": "abc"}, "unknown", None),
        ]
        for name, receipt_cost, expected_status, expected_usd in cases:
            with self.subTest(case=name):
                receipt = {
                    "input_tokens": 10,
                    "output_tokens": 5,
                    "total_tokens": 15,
                    "tool_calls": 1,
                    "duration_ms": 500,
                    "provider": "openai",
                    "model": "gpt-test",
                    **receipt_cost,
                }
                status, body = self._record_run(routine["id"], {"receipt": receipt})
                self.assertEqual(status, 200, body)
                run = body["run"]
                self.assertEqual(run["cost_status"], expected_status)
                if expected_usd is None:
                    self.assertIsNone(run["cost_usd"])
                else:
                    self.assertAlmostEqual(run["cost_usd"], expected_usd, places=6)
                # Token fields survive normalization independently of cost.
                self.assertEqual(run["total_tokens"], 15)
        # Missing cost keys entirely → receipt present but cost unknown.
        status, body = self._record_run(
            routine["id"],
            {"receipt": {"input_tokens": 7, "output_tokens": 3, "total_tokens": 10, "tool_calls": 0, "duration_ms": 300}},
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["run"]["cost_status"], "unknown")
        self.assertIsNone(body["run"]["cost_usd"])
        # Malformed non-object receipt → normalized to unknown, never a failure.
        status, body = self._record_run(routine["id"], {"receipt": "garbage"})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["run"]["cost_status"], "unknown")
        self.assertIsNone(body["run"]["cost_usd"])

    def test_missing_receipt_legacy_sender_still_succeeds_with_null_columns(self) -> None:
        routine = self._create_routine()
        status, body = self._record_run(routine["id"], {})
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"])
        run = body["run"]
        self.assertEqual(run["status"], "ok")
        for column in RECEIPT_FIELDS:
            self.assertIn(column, run)
            self.assertIsNone(run[column], f"legacy sender run must keep null {column}")
        row = self.sqlite_one(
            "SELECT input_tokens, cost_status, cost_usd FROM hubbot_routine_runs WHERE routine_id = ?",
            (routine["id"],),
        )
        self.assertEqual(tuple(row), (None, None, None))

    def test_claim_token_retry_is_deduplicated(self) -> None:
        routine = self._create_routine()
        receipt = {
            "input_tokens": 64,
            "output_tokens": 32,
            "total_tokens": 96,
            "tool_calls": 2,
            "duration_ms": 1500,
            "provider": "openai",
            "model": "gpt-test",
            "cost_usd": 0.004,
            "cost_status": "known",
        }
        first_status, first = self._record_run(routine["id"], {"claim_token": "claim-abc-1", "receipt": receipt})
        self.assertEqual(first_status, 200, first)
        self.assertNotEqual(first.get("deduplicated"), True)
        run_id = first["run"]["id"]
        # Retry with the SAME claim token → deduplicated, no second row.
        second_status, second = self._record_run(routine["id"], {"claim_token": "claim-abc-1", "receipt": receipt})
        self.assertEqual(second_status, 200, second)
        self.assertTrue(second.get("deduplicated"), second)
        self.assertEqual(second["run"]["id"], run_id)
        count = self.sqlite_one(
            "SELECT COUNT(*) FROM hubbot_routine_runs WHERE routine_id = ?",
            (routine["id"],),
        )[0]
        self.assertEqual(count, 1)
        routine_row = self.sqlite_one("SELECT run_count FROM hubbot_routines WHERE id = ?", (routine["id"],))
        self.assertEqual(routine_row[0], 1)
        # A DIFFERENT claim token is a genuinely new run.
        third_status, third = self._record_run(routine["id"], {"claim_token": "claim-abc-2", "receipt": receipt})
        self.assertEqual(third_status, 200, third)
        self.assertNotEqual(third.get("deduplicated"), True)
        self.assertNotEqual(third["run"]["id"], run_id)


class UsageReceiptManualRunRustTests(HubBotRoutinesTestCase):
    """Manual sync + async runs through the Rust proxy outcome projection."""

    def setUp(self) -> None:
        # Create the sidecar mock first: its ephemeral base_url must land in
        # env_overrides BEFORE the parent spawns the broker. The parent setUp
        # then resets self.rust to None (use_rust_mock stays False for this
        # class — we drive our own MockRustHubBotServer), so re-attach the mock
        # afterwards; the broker env keeps pointing at it.
        rust = MockRustHubBotServer()
        try:
            self.env_overrides = {
                "HUBBOT_RUNTIME": "rust",
                "HUBBOT_RUST_URL": rust.base_url,
                "HUBBOT_RUST_TIMEOUT_MS": "3000",
            }
            super().setUp()
        except BaseException:
            rust.close()
            raise
        self.rust = rust

    def tearDown(self) -> None:
        super().tearDown()
        # Null-safe: the parent tearDown already closed self.rust when set, and
        # setUp failures can leave it missing or never attached.
        rust = getattr(self, "rust", None)
        if rust is not None:
            rust.close()

    NONZERO_RECEIPT = {
        "input_tokens": 4096,
        "output_tokens": 1024,
        "total_tokens": 5120,
        "tool_calls": 6,
        "duration_ms": 12345,
        "provider": "anthropic",
        "model": "claude-test",
        "cost_usd": 0.0777,
        "cost_status": "known",
    }

    def _configure_autonomous(self) -> None:
        mock = MockLLMServer(responses=[])
        self.use_mock_llm(mock)
        self.rust.routine_payload = {
            "ok": True,
            "started": True,
            "posted": True,
            "status": "ok",
            "notified": True,
            "actions": ["list_tasks"],
            "summary": "rust 실행 완료",
            "job_id": 7,
            "receipt": dict(self.NONZERO_RECEIPT),
        }

    def _assert_nonzero_receipt(self, run: dict[str, Any]) -> None:
        self.assertEqual(run["input_tokens"], 4096)
        self.assertEqual(run["output_tokens"], 1024)
        self.assertEqual(run["total_tokens"], 5120)
        self.assertEqual(run["tool_calls"], 6)
        self.assertEqual(run["duration_ms"], 12345)
        self.assertEqual(run["provider"], "anthropic")
        self.assertEqual(run["model"], "claude-test")
        self.assertAlmostEqual(run["cost_usd"], 0.0777, places=6)
        self.assertEqual(run["cost_status"], "known")

    def test_manual_sync_run_persists_nonzero_receipt(self) -> None:
        self._configure_autonomous()
        routine = self.create_routine({"title": "수동 동기", "prompt": "점검"})
        status, body = self.run_routine(routine["id"])
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"])
        self._assert_nonzero_receipt(body["run"])
        recent = body["routine"]["recent_runs"]
        self.assertEqual(recent[0]["total_tokens"], 5120)
        row = self.sqlite_one(
            "SELECT total_tokens, cost_usd, cost_status FROM hubbot_routine_runs WHERE routine_id = ?",
            (routine["id"],),
        )
        self.assertEqual(row[0], 5120)
        self.assertAlmostEqual(row[1], 0.0777, places=6)
        self.assertEqual(row[2], "known")

    def test_manual_async_run_persists_nonzero_receipt(self) -> None:
        self._configure_autonomous()
        routine = self.create_routine({"title": "수동 비동기", "prompt": "점검"})
        status, body = self.request("POST", f"/api/hubbot/routines/{routine['id']}/run", {"async": True})
        self.assertEqual(status, 202, body)
        self.assertTrue(body["queued"])

        def completed() -> dict[str, Any] | None:
            entry = {item["id"]: item for item in self.list_routines()}.get(routine["id"])
            if entry and entry["run_count"] == 1 and entry["recent_runs"]:
                return entry
            return None

        finished = _wait_for(completed, timeout=10.0, description="async run with receipt")
        self._assert_nonzero_receipt(finished["recent_runs"][0])

    def test_non_autonomous_run_skips_cleanly_with_null_receipt(self) -> None:
        # Rust-only runtime: the removed TS engine used to execute non-autonomous
        # (Stage-1) routine turns in Bun. Now the broker records a clean silent
        # skip — never a failure — and the receipt columns simply stay null.
        routine = self.create_routine({"title": "비자율 실행", "prompt": "점검"})
        status, body = self.run_routine(routine["id"])
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"])
        self.assertEqual(body["run"]["status"], "silent")
        self.assertIn("rust_only_non_autonomous_skip", body["run"]["actions"])
        for column in RECEIPT_FIELDS:
            self.assertIsNone(body["run"][column], f"non-autonomous skip must keep null {column}")


class PresenceEndToEndTests(HubBotRoutinesTestCase):
    """S7 E2E presence flow against a real broker subprocess."""

    def setUp(self) -> None:
        super().setUp()
        self._streams: list[SSEClient] = []

    def tearDown(self) -> None:
        for stream in getattr(self, "_streams", []):
            stream.close()
        super().tearDown()

    # -- helpers -----------------------------------------------------------

    def peers_by_id(self) -> dict[str, dict[str, Any]]:
        status, payload = self.request("GET", "/api/peers")
        self.assertEqual(status, 200, payload)
        return {peer["id"]: peer for peer in payload["peers"]}

    def create_approval(self, requester_id: str, title: str = "승인 요청") -> int:
        status, payload = self.request(
            "POST",
            "/api/approvals",
            {"requester_id": requester_id, "title": title, "summary": "승인이 필요합니다"},
        )
        self.assertEqual(status, 201, payload)
        return int(payload["approval"]["id"])

    def create_task(self, assignees: list[str], status: str, title: str = "작업") -> int:
        st, payload = self.request(
            "POST",
            "/api/tasks",
            {"title": title, "assignees": assignees, "status": status},
        )
        self.assertEqual(st, 201, payload)
        return int(payload["task"]["id"])

    def set_activity(self, peer_id: str, activity: str, age_seconds: float) -> None:
        stamp = time.strftime(
            "%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - age_seconds)
        )
        self.sqlite_exec(
            "UPDATE peers SET activity = ?, activity_updated_at = ? WHERE id = ?",
            (activity, stamp, peer_id),
        )

    def test_pending_approval_produces_exact_presence_reason(self) -> None:
        self.create_peer("Owner", "human")
        bot = self.create_peer("ApprovalBot")
        approval_id = self.create_approval(bot)
        peer = self.peers_by_id()[bot]
        reason = peer.get("presence_reason")
        self.assertIsNotNone(reason, peer)
        self.assertEqual(reason["kind"], "approval")
        self.assertEqual(reason["id"], approval_id)
        self.assertEqual(reason["label_ko"], f"연결됨 · 결정 #{approval_id} 대기")
        self.assertEqual(reason["label_en"], f"Connected · Decision #{approval_id} pending")

    def test_precedence_approval_over_fresh_working_over_review(self) -> None:
        self.create_peer("Owner", "human")
        # Peer 1: pending approval + in_progress task + fresh working → approval wins.
        bot1 = self.create_peer("PrecOne")
        approval_id = self.create_approval(bot1, "우선순위 승인")
        self.create_task([bot1], "in_progress", "진행 중 작업")
        self.set_activity(bot1, "working", 5)
        # Peer 2: fresh working + in_progress task → task kind.
        bot2 = self.create_peer("PrecTwo")
        task_id = self.create_task([bot2], "in_progress", "두번째 작업")
        self.set_activity(bot2, "working", 5)
        # Peer 3: idle + review task → review kind.
        bot3 = self.create_peer("PrecThree")
        review_id = self.create_task([bot3], "review", "리뷰 작업")

        peers = self.peers_by_id()
        r1 = peers[bot1].get("presence_reason")
        self.assertEqual(r1["kind"], "approval")
        self.assertEqual(r1["id"], approval_id)
        r2 = peers[bot2].get("presence_reason")
        self.assertEqual(r2["kind"], "task")
        self.assertEqual(r2["id"], task_id)
        self.assertEqual(r2["label_ko"], f"작업 중 · 태스크 #{task_id}")
        self.assertEqual(r2["label_en"], f"Working · Task #{task_id}")
        r3 = peers[bot3].get("presence_reason")
        self.assertEqual(r3["kind"], "review")
        self.assertEqual(r3["id"], review_id)
        self.assertEqual(r3["label_ko"], f"대기 · 태스크 #{review_id} 확인 필요")
        self.assertEqual(r3["label_en"], f"Waiting · Task #{review_id} needs review")
        # Idle peer keeps activity idle — presence never revives working.
        self.assertEqual(peers[bot3]["activity"], "idle")

    def test_deterministic_lowest_id_tiebreak(self) -> None:
        self.create_peer("Owner", "human")
        bot = self.create_peer("TieBot")
        first = self.create_approval(bot, "첫번째 결정")
        second = self.create_approval(bot, "두번째 결정")
        self.assertLess(first, second)
        reason = self.peers_by_id()[bot]["presence_reason"]
        self.assertEqual(reason["id"], first)
        # Same for two in_progress tasks with fresh working activity.
        bot2 = self.create_peer("TieTaskBot")
        task_first = self.create_task([bot2], "in_progress", "작업 A")
        task_second = self.create_task([bot2], "in_progress", "작업 B")
        self.assertLess(task_first, task_second)
        self.set_activity(bot2, "working", 5)
        reason2 = self.peers_by_id()[bot2]["presence_reason"]
        self.assertEqual(reason2["kind"], "task")
        self.assertEqual(reason2["id"], task_first)

    def test_array_assignees_membership_matches_each_assignee(self) -> None:
        self.create_peer("Owner", "human")
        bot_a = self.create_peer("MemberA")
        bot_b = self.create_peer("MemberB")
        bot_c = self.create_peer("MemberC")
        task_id = self.create_task([bot_a, bot_b], "review", "공동 리뷰")
        peers = self.peers_by_id()
        self.assertEqual(peers[bot_a]["presence_reason"]["id"], task_id)
        self.assertEqual(peers[bot_b]["presence_reason"]["id"], task_id)
        # Non-assignee with no other signal gets no presence reason at all.
        self.assertNotIn("presence_reason", peers[bot_c])

    def test_offline_human_and_host_peers_are_excluded(self) -> None:
        self.create_peer("Owner", "human")
        offline_bot = self.create_peer("OfflineBot")
        self.sqlite_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (offline_bot,))
        self.create_approval(offline_bot, "오프라인 승인")
        human = self.create_peer("SecondHuman", "human")
        # Humans cannot request approvals through the API cleanly, so insert directly.
        self.sqlite_exec(
            "INSERT INTO human_approvals (requester_id, requester_alias, target_human_id, title, summary, status, created_at)"
            " VALUES (?, 'H', ?, '인간 승인', '요약', 'pending', datetime('now'))",
            (human, human),
        )
        host = self.create_peer("HostBox")
        self.sqlite_exec("UPDATE peers SET kind = 'openbot-host' WHERE id = ?", (host,))
        self.create_approval(host, "호스트 승인")
        peers = self.peers_by_id()
        self.assertNotIn("presence_reason", peers[offline_bot])
        if human in peers:
            self.assertNotIn("presence_reason", peers[human])
        self.assertNotIn("presence_reason", peers[host])
        # ...while a regular online agent bot with the same signal DOES get one.
        online_bot = self.create_peer("OnlineBot")
        self.create_approval(online_bot, "온라인 승인")
        self.assertIn("presence_reason", self.peers_by_id()[online_bot])

    def test_stale_clamp_preserved_task_presence_not_revived(self) -> None:
        self.create_peer("Owner", "human")
        bot = self.create_peer("StaleBot")
        # Stale working activity: clamped to idle BEFORE presence computation, so
        # an in_progress task must NOT produce a working presence...
        self.create_task([bot], "in_progress", "오래된 작업")
        self.set_activity(bot, "working", 3600)
        peer = self.peers_by_id()[bot]
        self.assertEqual(peer["activity"], "idle", peer)
        reason = peer.get("presence_reason")
        self.assertFalse(reason and reason["kind"] == "task", reason)
        # ...but a review task still surfaces a durable waiting reason.
        review_id = self.create_task([bot], "review", "오래된 리뷰")
        peer = self.peers_by_id()[bot]
        self.assertEqual(peer["activity"], "idle")
        self.assertEqual(peer["presence_reason"]["kind"], "review")
        self.assertEqual(peer["presence_reason"]["id"], review_id)

    def test_batched_lookup_beyond_preview_caps(self) -> None:
        self.create_peer("Owner", "human")
        target = self.create_peer("DeepBot")
        # 130 noise approvals for OTHER peers push the target's row beyond any
        # 50/120 preview slice; the batched lookup must still find it.
        noise = self.create_peer("NoiseBot")
        for index in range(130):
            self.sqlite_exec(
                "INSERT INTO human_approvals (requester_id, requester_alias, target_human_id, title, summary, status, created_at)"
                " VALUES (?, 'N', ?, ?, 'noise', 'pending', datetime('now'))",
                (noise, noise, f"노이즈 {index}"),
            )
        approval_id = self.create_approval(target, "깊은 승인")
        reason = self.peers_by_id()[target].get("presence_reason")
        self.assertIsNotNone(reason, "batched lookup must not be capped at the preview slices")
        self.assertEqual(reason["id"], approval_id)
        # Same for tasks beyond the cap.
        target2 = self.create_peer("DeepTaskBot")
        for index in range(130):
            self.sqlite_exec(
                "INSERT INTO tasks (title, description, status, assignees_json, created_at, updated_at)"
                " VALUES (?, '', 'review', ?, datetime('now'), datetime('now'))",
                (f"노이즈 태스크 {index}", json.dumps([noise])),
            )
        task_id = self.create_task([target2], "review", "깊은 리뷰")
        reason2 = self.peers_by_id()[target2].get("presence_reason")
        self.assertIsNotNone(reason2)
        self.assertEqual(reason2["id"], task_id)

    def test_resolved_and_cleared_items_drop_presence_reason(self) -> None:
        self.create_peer("Owner", "human")
        bot = self.create_peer("ClearBot")
        approval_id = self.create_approval(bot, "해결될 승인")
        self.assertIn("presence_reason", self.peers_by_id()[bot])
        # Approving the approval clears the reason.
        self.sqlite_exec("UPDATE human_approvals SET status = 'approved' WHERE id = ?", (approval_id,))
        self.assertNotIn("presence_reason", self.peers_by_id()[bot])
        # Same for a completed review task.
        task_id = self.create_task([bot], "review", "끝날 리뷰")
        self.assertEqual(self.peers_by_id()[bot]["presence_reason"]["id"], task_id)
        self.sqlite_exec("UPDATE tasks SET status = 'done' WHERE id = ?", (task_id,))
        self.assertNotIn("presence_reason", self.peers_by_id()[bot])

    def test_substring_near_match_peer_stays_clean(self) -> None:
        self.create_peer("Owner", "human")
        bot_alpha = self.create_peer("bot-alpha")
        bot_alpha_2 = self.create_peer("bot-alpha-2")
        approval_id = self.create_approval(bot_alpha_2, "알파2 승인")
        review_id = self.create_task([bot_alpha_2], "review", "알파2 리뷰")
        peers = self.peers_by_id()
        # Only bot-alpha-2 carries the signals.
        reason = peers[bot_alpha_2].get("presence_reason")
        self.assertIsNotNone(reason)
        self.assertEqual(reason["kind"], "approval")
        self.assertEqual(reason["id"], approval_id)
        # bot-alpha (substring near-match!) keeps a clean null presence and its
        # original activity/label.
        alpha = peers[bot_alpha]
        self.assertNotIn("presence_reason", alpha)
        self.assertEqual(alpha["activity"], "idle")
        self.assertEqual(alpha["activity_detail"], "")
        self.assertNotEqual(alpha["id"], bot_alpha_2)
        self.assertEqual(alpha["display_name"], "bot-alpha")
        self.assertGreater(review_id, 0)

    def test_snapshot_hubbot_exact_27_cold_keys_and_alert_init_exact_3_keys(self) -> None:
        self.create_peer("Owner", "human")
        bot = self.create_peer("ContractBot")
        self.create_approval(bot, "계약 승인")
        # snapshot.hubbot keeps the exact cold 27-key contract.
        status, payload = self.request("GET", "/api/snapshot")
        self.assertEqual(status, 200, payload)
        hubbot = payload["hubbot"]
        self.assertEqual(set(hubbot.keys()), SNAPSHOT_HUBBOT_KEYS)
        self.assertEqual(len(hubbot.keys()), 27)
        # alert_init peers keep the exact {id, role, notify_muted} shape even
        # though presence_reason now exists on dashboard peers.
        stream = SSEClient(f"{self.base}/api/stream?mode=alerts", headers={"Authorization": "Bearer test-hubbot-routines-token"})
        self._streams.append(stream)
        try:
            ev_name, init_payload, _raw = stream.next_event(timeout=5.0)
            self.assertEqual(ev_name, "alert_init")
            for entry in init_payload["peers"]:
                self.assertEqual(
                    set(entry.keys()),
                    {"id", "role", "notify_muted"},
                    f"alert_init peer {entry.get('id')} must keep the exact 3-key contract",
                )
        finally:
            stream.close()


class PresenceWebBehaviorTests(unittest.TestCase):
    """Node behavior tests using the REAL peerActivity from dashboard.html."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    # -- extraction helpers ------------------------------------------------

    @staticmethod
    def _extract_function(html: str, name: str, occurrence: int = 0) -> str:
        matches = list(re.finditer(r"(?m)^function\s+" + re.escape(name) + r"\s*\(", html))
        if len(matches) <= occurrence:
            raise AssertionError(f"function {name} occurrence {occurrence} not found")
        match = matches[occurrence]
        start = match.start()
        brace = html.index("{", match.end() - 1)
        depth = 0
        for index in range(brace, len(html)):
            char = html[index]
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return html[start : index + 1]
        raise AssertionError(f"unbalanced braces for {name}")

    def _node_harness(self, assertions: str, extra_functions: tuple[str, ...] = ()) -> dict:
        node = shutil.which("node")
        if node is None:
            raise unittest.SkipTest("node is required for presence behavior tests")
        functions = [
            self._extract_function(self.html, "normalizePresenceReason"),
            self._extract_function(self.html, "presenceReasonLabel"),
            self._extract_function(self.html, "deriveHubBotPresenceReason"),
            self._extract_function(self.html, "peerActivity"),
        ]
        for name in extra_functions:
            functions.append(self._extract_function(self.html, name))
        stubs = r"""
let __lang = 'ko';
const lang = 'ko';
const text = value => (value == null ? '' : String(value));
const t = (ko, en) => (lang === 'en' ? en : ko);
const online = peer => Boolean(peer) && peer.status === 'online';
const isHuman = peer => Boolean(peer) && peer.role === 'human';
const isMuted = peer => Boolean(peer && peer.muted);
const isHost = peer => Boolean(peer) && (peer.kind === 'openbot-host' || peer.kind === 'host');
const isHubBot = peer => Boolean(peer && (peer.id === 'hubbot' || peer.kind === 'hubbot'));
const hostChildren = () => [];
const hostAgentActivity = () => ({ state: 'idle', since: 0 });
const peerLabel = peer => text(peer && (peer.display_name || peer.alias || peer.id));
const linkEndpointId = value => text(value);
const isMeSender = () => false;
const delivered = message => Boolean(message && message.delivered !== 0);
const peerOrHubBotById = () => null;
const hubBotOptimisticWorking = () => null;
const INFERRED_WORK_WINDOW_MS = 180000;
const INFERRED_ROOM_TYPING_WINDOW_MS = 180000;
const EXPLICIT_ROOM_TYPING_WINDOW_MS = 600000;
let hbSnapshot = null;
function hubBotSnapshot() { return hbSnapshot; }
let displayed = { recent_messages: [] };
let peersList = [];
function peers() { return peersList; }
"""
        script = stubs + "\n\n" + "\n\n".join(functions) + "\n\n" + assertions
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
            fh.write(script)
            fh.flush()
            proc = subprocess.run([node, fh.name], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f"Node execution failed (rc={proc.returncode}):\n{proc.stderr}")
        return json.loads(proc.stdout)

    # -- S7 real peerActivity behavior --------------------------------------

    def test_idle_bot_with_presence_reason_never_revives_working_or_typing(self) -> None:
        result = self._node_harness(
            r"""
const now = Date.now();
const recentIn = new Date(now - 30000).toISOString();
displayed = { recent_messages: [
 { from_id: 'human-1', to_id: 'bot-a', sent_at: recentIn, delivered: 1, text: '확인해줘' },
] };
const bot = {
 id: 'bot-a', kind: 'openbot', role: 'bot', status: 'online',
 activity: 'idle', activity_detail: '', activity_updated_at: new Date(now - 3600000).toISOString(),
 presence_reason: { kind: 'approval', id: 42, label_ko: '연결됨 · 결정 #42 대기', label_en: 'Connected · Decision #42 pending' },
};
const act = peerActivity(bot);
// After clearing the approval the inference fallback is restored.
const cleared = { ...bot };
delete cleared.presence_reason;
const actAfterClear = peerActivity(cleared);
// No recent message + no presence → plain idle.
displayed = { recent_messages: [] };
const plainIdle = peerActivity({ ...bot, presence_reason: undefined });
console.log(JSON.stringify({ act, actAfterClear, plainIdle }));
"""
        )
        act = result["act"]
        # Presence surfaces cleanly as an idle-state durable reason...
        self.assertEqual(act["state"], "idle")
        self.assertEqual(act["detail"], "연결됨 · 결정 #42 대기")
        self.assertEqual(act["presence_reason"]["kind"], "approval")
        self.assertTrue(act["presence"])
        # ...WITHOUT reviving working (no inference despite the recent delivered
        # unanswered message), so no false typing and no Stop target.
        self.assertNotEqual(act["state"], "working")
        self.assertNotIn("inferred", act)
        # Clearing the approval restores the normal inference fallback.
        after = result["actAfterClear"]
        self.assertEqual(after["state"], "working")
        self.assertTrue(after.get("inferred"))
        self.assertNotIn("presence_reason", after)
        self.assertEqual(result["plainIdle"]["state"], "idle")
        self.assertEqual(result["plainIdle"]["detail"], "")

    def test_stale_clamped_bot_with_review_presence_stays_idle_in_room_pipelines(self) -> None:
        result = self._node_harness(
            r"""
const now = Date.now();
const recentIn = new Date(now - 20000).toISOString();
const bot = {
 id: 'bot-b', kind: 'openbot', role: 'bot', status: 'online',
 // Broker already stale-clamped this bot: activity idle despite the stale working stamp.
 activity: 'idle', activity_detail: '', activity_updated_at: new Date(now - 7200000).toISOString(),
 presence_reason: { kind: 'review', id: 9, label_ko: '대기 · 태스크 #9 확인 필요', label_en: 'Waiting · Task #9 needs review' },
};
peersList = [bot];
const cfg = { id: 'direct:bot-b', type: 'direct', name: 'bot-b', members: ['bot-b'], sendTargets: ['bot-b'] };
const raw = [
 { from_id: 'human-1', to_id: 'bot-b', sent_at: recentIn, delivered: 1, text: '진행해줘' },
];
const typing = roomTypingPeers(cfg, raw);
const work = activeWorkForRoom(cfg);
console.log(JSON.stringify({ typing, work }));
""",
            extra_functions=("roomTypingPeers", "activeWorkForRoom"),
        )
        # No false typing entries for the presence-carrying idle bot.
        self.assertEqual(result["typing"], [])
        # The work bar surfaces the waiting reason WITHOUT making the idle bot a
        # working/waiting Stop target.
        work = result["work"]
        self.assertEqual(len(work), 1)
        self.assertEqual(work[0]["state"], "idle")
        self.assertEqual(work[0]["presence_reason"]["kind"], "review")
        self.assertIn("태스크 #9", work[0]["detail"])

    def test_fresh_working_peer_with_presence_shows_reason_in_detail(self) -> None:
        result = self._node_harness(
            r"""
const bot = {
 id: 'bot-w', kind: 'openbot', role: 'bot', status: 'online',
 activity: 'working', activity_detail: '', activity_updated_at: new Date().toISOString(),
 presence_reason: { kind: 'task', id: 5, label_ko: '작업 중 · 태스크 #5', label_en: 'Working · Task #5' },
};
console.log(JSON.stringify({ act: peerActivity(bot) }));
"""
        )
        act = result["act"]
        self.assertEqual(act["state"], "working")
        self.assertEqual(act["detail"], "작업 중 · 태스크 #5")
        self.assertEqual(act["presence_reason"]["kind"], "task")

    def test_substring_near_match_peer_activity_unaffected(self) -> None:
        result = self._node_harness(
            r"""
const alpha = {
 id: 'bot-alpha', kind: 'openbot', role: 'bot', status: 'online',
 activity: 'idle', activity_detail: '',
};
console.log(JSON.stringify({ act: peerActivity(alpha) }));
"""
        )
        # bot-alpha carries no presence_reason even though bot-alpha-2 does (the
        # broker-side test covers the map lookup; here the absence stays clean.
        self.assertEqual(result["act"]["state"], "idle")
        self.assertEqual(result["act"]["detail"], "")
        self.assertNotIn("presence_reason", result["act"])

    def test_derive_hubbot_presence_reason_matrix_ko_en(self) -> None:
        result = self._node_harness(
            r"""
function labels(reason) {
 if (!reason) return null;
 return { kind: reason.kind, id: reason.id, ko: reason.label_ko, en: reason.label_en };
}
const base = { online: true, activity: 'idle' };
const out = {
 synthetic: labels(deriveHubBotPresenceReason({ ...base, pending_action: { id: 'hubbot-pending-123-1' } })),
 syntheticObject: labels(deriveHubBotPresenceReason({ ...base, pending_action: { id: 'hubbot-pending-1718000000000-7', kind: 'confirm' } })),
 numericInt: labels(deriveHubBotPresenceReason({ ...base, pending_action: { id: 42 } })),
 numericString: labels(deriveHubBotPresenceReason({ ...base, pending_action: { id: '42' } })),
 zeroNotPositive: labels(deriveHubBotPresenceReason({ ...base, pending_action: { id: 0 } })),
 negativeNotPositive: labels(deriveHubBotPresenceReason({ ...base, pending_action: { id: -3 } })),
 floatNotInteger: labels(deriveHubBotPresenceReason({ ...base, pending_action: { id: 4.5 } })),
 leadingZeroNotPure: labels(deriveHubBotPresenceReason({ ...base, pending_action: { id: '042' } })),
 working: labels(deriveHubBotPresenceReason({ ...base, activity: 'working', pending_action: { id: 42 } })),
 offline: labels(deriveHubBotPresenceReason({ online: false, activity: 'idle', pending_action: { id: 42 } })),
 cleared: labels(deriveHubBotPresenceReason({ ...base, pending_action: null })),
 missing: labels(deriveHubBotPresenceReason({ ...base })),
 nullSnapshot: labels(deriveHubBotPresenceReason(null)),
};
console.log(JSON.stringify(out));
"""
        )
        # hubbot-pending-<time>-<seq> never contributes digits → confirmation pending.
        for key in ("synthetic", "syntheticObject"):
            with self.subTest(key=key):
                entry = result[key]
                self.assertEqual(entry["kind"], "approval")
                self.assertIsNone(entry["id"])
                self.assertEqual(entry["ko"], "연결됨 · 확인 대기")
                self.assertEqual(entry["en"], "Connected · Confirmation pending")
        # Pure positive integers (number or string) produce the decision label.
        for key in ("numericInt", "numericString"):
            with self.subTest(key=key):
                entry = result[key]
                self.assertEqual(entry["id"], 42)
                self.assertEqual(entry["ko"], "연결됨 · 결정 #42 대기")
                self.assertEqual(entry["en"], "Connected · Decision #42 pending")
        # Non-positive / non-integer / non-pure ids fall back to confirmation pending.
        for key in ("zeroNotPositive", "negativeNotPositive", "floatNotInteger", "leadingZeroNotPure"):
            with self.subTest(key=key):
                self.assertIsNone(result[key]["id"], key)
                self.assertEqual(result[key]["ko"], "연결됨 · 확인 대기")
        # Working / offline / cleared / missing → no reason at all.
        for key in ("working", "offline", "cleared", "missing", "nullSnapshot"):
            with self.subTest(key=key):
                self.assertIsNone(result[key], key)

    def test_hubbot_peeractivity_uses_local_derivation(self) -> None:
        result = self._node_harness(
            r"""
hbSnapshot = {
 id: 'hubbot', online: true, activity: 'idle', activity_detail: '',
 pending_action: { id: 'hubbot-pending-123-1' },
};
const hubbotPeer = { id: 'hubbot', kind: 'hubbot', role: 'hubbot', status: 'online' };
const withPending = peerActivity(hubbotPeer);
hbSnapshot = { ...hbSnapshot, pending_action: { id: 7 } };
const numeric = peerActivity(hubbotPeer);
hbSnapshot = { ...hbSnapshot, activity: 'working', activity_detail: '정리 중', pending_action: { id: 7 } };
const working = peerActivity(hubbotPeer);
hbSnapshot = { ...hbSnapshot, activity: 'idle', pending_action: null };
const cleared = peerActivity(hubbotPeer);
hbSnapshot = { ...hbSnapshot, online: false };
const offline = peerActivity(hubbotPeer);
console.log(JSON.stringify({ withPending, numeric, working, cleared, offline }));
"""
        )
        self.assertEqual(result["withPending"]["state"], "idle")
        self.assertEqual(result["withPending"]["detail"], "연결됨 · 확인 대기")
        self.assertTrue(result["withPending"]["presence"])
        self.assertEqual(result["numeric"]["detail"], "연결됨 · 결정 #7 대기")
        # Working and offline keep their original labels untouched.
        self.assertEqual(result["working"]["state"], "working")
        self.assertNotIn("presence_reason", result["working"])
        self.assertEqual(result["cleared"]["state"], "idle")
        self.assertEqual(result["cleared"]["detail"], "")
        self.assertEqual(result["offline"]["state"], "idle")
        self.assertEqual(result["offline"]["detail"], "")


def _linkedom_path() -> Path | None:
    candidates = [
        ROOT / "node_modules" / "linkedom",
        Path.home() / ".bun" / "install" / "global" / "node_modules" / "linkedom",
    ]
    import os

    bun_install = os.environ.get("BUN_INSTALL")
    if bun_install:
        candidates.append(Path(bun_install) / "install" / "global" / "node_modules" / "linkedom")
    for candidate in candidates:
        if (candidate / "esm" / "index.js").exists():
            return candidate
    return None


class ReceiptWebFormattingTests(unittest.TestCase):
    """Node tests for formatUsageReceiptBadge + normalizeUsageReceipt."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    @staticmethod
    def _extract_function(html: str, name: str, occurrence: int = 0) -> str:
        return PresenceWebBehaviorTests._extract_function(html, name, occurrence)

    def _node_harness(self, assertions: str, extra_functions: tuple[str, ...] = ()) -> dict:
        node = shutil.which("node")
        if node is None:
            raise unittest.SkipTest("node is required for receipt formatting tests")
        names = ["usageReceiptNumber", "usageReceiptText", "normalizeUsageReceipt", "formatUsageReceiptBadge"]
        functions = [self._extract_function(self.html, name) for name in names]
        for name in extra_functions:
            functions.append(self._extract_function(self.html, name))
        stubs = r"""
const text = value => (value == null ? '' : String(value));
const t = (ko, en) => ko;
const hubBotPlainObject = value => (value && typeof value === 'object' && !Array.isArray(value)) ? value : null;
"""
        script = stubs + "\n\n" + "\n\n".join(functions) + "\n\n" + assertions
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
            fh.write(script)
            fh.flush()
            proc = subprocess.run([node, fh.name], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f"Node execution failed (rc={proc.returncode}):\n{proc.stderr}")
        return json.loads(proc.stdout)

    def test_format_badge_strictly_honors_isko_argument(self) -> None:
        result = self._node_harness(
            r"""
const nonzero = { input_tokens: 2048, output_tokens: 512, total_tokens: 2560, tool_calls: 4, duration_ms: 9300, model: 'gpt-4o-mini', cost_usd: 0.0347, cost_status: 'known' };
const free = { input_tokens: 100, output_tokens: 40, total_tokens: 140, tool_calls: 1, duration_ms: 800, cost_usd: 0.0, cost_status: 'known' };
const unknown = { input_tokens: 100, output_tokens: 40, total_tokens: 140, tool_calls: 1, duration_ms: 800, cost_usd: null, cost_status: 'unknown' };
const nullTokens = { input_tokens: null, output_tokens: null, total_tokens: null, tool_calls: null, duration_ms: null, cost_usd: null, cost_status: 'unknown' };
console.log(JSON.stringify({
 nonzeroKo: formatUsageReceiptBadge(nonzero, true),
 nonzeroEn: formatUsageReceiptBadge(nonzero, false),
 freeKo: formatUsageReceiptBadge(free, true),
 freeEn: formatUsageReceiptBadge(free, false),
 unknownKo: formatUsageReceiptBadge(unknown, true),
 unknownEn: formatUsageReceiptBadge(unknown, false),
 nullTokensKo: formatUsageReceiptBadge(nullTokens, true),
 nullTokensEn: formatUsageReceiptBadge(nullTokens, false),
 emptyString: formatUsageReceiptBadge(null, true),
}));
"""
        )
        # Nonzero receipt renders tokens in/out, tools, duration, model, exact cost.
        self.assertIn("토큰 2048/512", result["nonzeroKo"])
        self.assertIn("도구 4", result["nonzeroKo"])
        self.assertIn("9.3s", result["nonzeroKo"])
        self.assertIn("gpt-4o-mini", result["nonzeroKo"])
        self.assertIn("$0.0347", result["nonzeroKo"])
        self.assertIn("tokens 2048/512", result["nonzeroEn"])
        self.assertIn("tools 4", result["nonzeroEn"])
        self.assertIn("$0.0347", result["nonzeroEn"])
        # Valid free known/0.0 renders $0.0000 in BOTH locales.
        self.assertIn("$0.0000", result["freeKo"])
        self.assertIn("$0.0000", result["freeEn"])
        self.assertNotIn("비용 미제공", result["freeKo"])
        self.assertNotIn("Cost unknown", result["freeEn"])
        # Unknown cost NEVER renders $0 — localized unknown text instead.
        self.assertIn("비용 미제공", result["unknownKo"])
        self.assertIn("Cost unknown", result["unknownEn"])
        self.assertNotIn("$0", result["unknownKo"])
        self.assertNotIn("$0", result["unknownEn"])
        # Null tokens render as absent/unknown — never as 0.
        self.assertIn("토큰 미제공", result["nullTokensKo"])
        self.assertIn("Tokens unknown", result["nullTokensEn"])
        self.assertNotIn("토큰 0", result["nullTokensKo"])
        self.assertNotIn("tokens 0", result["nullTokensEn"])
        self.assertNotIn("도구 0", result["nullTokensKo"])
        # A null receipt renders nothing at all.
        self.assertEqual(result["emptyString"], "")

    def test_normalize_usage_receipt_cost_matrix_and_flat_fallback(self) -> None:
        result = self._node_harness(
            r"""
const cases = {
 positive: normalizeUsageReceipt({ input_tokens: 10, output_tokens: 5, cost_status: 'known', cost_usd: 0.5 }),
 free: normalizeUsageReceipt({ cost_status: 'known', cost_usd: 0.0, total_tokens: 3 }),
 unknownNull: normalizeUsageReceipt({ cost_status: 'unknown', cost_usd: null, total_tokens: 3 }),
 contradictoryUnknownZero: normalizeUsageReceipt({ cost_status: 'unknown', cost_usd: 0, total_tokens: 3 }),
 contradictoryKnownNull: normalizeUsageReceipt({ cost_status: 'known', cost_usd: null, total_tokens: 3 }),
 negative: normalizeUsageReceipt({ cost_status: 'known', cost_usd: -2, total_tokens: 3 }),
 absent: normalizeUsageReceipt({ id: 'run-1', status: 'ok' }),
 emptyObject: normalizeUsageReceipt({}),
 nested: normalizeUsageReceipt({ receipt: { total_tokens: 88, cost_status: 'known', cost_usd: 1.25 } }),
 nestedBeatsFlat: normalizeUsageReceipt({ total_tokens: 1, receipt: { total_tokens: 88 } }),
 nullTokensPreserved: normalizeUsageReceipt({ cost_status: 'unknown' }),
};
console.log(JSON.stringify(cases));
"""
        )
        self.assertEqual(result["positive"]["cost_status"], "known")
        self.assertAlmostEqual(result["positive"]["cost_usd"], 0.5, places=6)
        self.assertEqual(result["free"]["cost_status"], "known")
        self.assertEqual(result["free"]["cost_usd"], 0.0)
        for key in ("unknownNull", "contradictoryUnknownZero", "contradictoryKnownNull", "negative"):
            with self.subTest(case=key):
                self.assertEqual(result[key]["cost_status"], "unknown")
                self.assertIsNone(result[key]["cost_usd"])
        # Missing/empty receipts normalize to null — never a fabricated zero receipt.
        self.assertIsNone(result["absent"])
        self.assertIsNone(result["emptyObject"])
        # Nested receipt object takes precedence over flat fields.
        self.assertEqual(result["nested"]["total_tokens"], 88)
        self.assertEqual(result["nested"]["cost_status"], "known")
        self.assertEqual(result["nestedBeatsFlat"]["total_tokens"], 88)
        # Null token fields stay null — never coerced to 0.
        self.assertIsNone(result["nullTokensPreserved"]["input_tokens"])
        self.assertIsNone(result["nullTokensPreserved"]["total_tokens"])


class ReceiptDomRenderTests(unittest.TestCase):
    """Bun + linkedom DOM tests: receipt lines in routines & jobs rendering."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    @staticmethod
    def _extract_function(html: str, name: str, occurrence: int = 0) -> str:
        return PresenceWebBehaviorTests._extract_function(html, name, occurrence)

    def _run_bun_json(self, js_body: str) -> dict:
        bun = shutil.which("bun")
        if bun is None:
            raise unittest.SkipTest("bun is required for DOM render tests")
        if _linkedom_path() is None:
            raise unittest.SkipTest("linkedom is required for DOM render tests")
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", encoding="utf-8", delete=True) as fh:
            fh.write(js_body)
            fh.flush()
            proc = subprocess.run([bun, fh.name], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f"Bun execution failed (rc={proc.returncode}):\n{proc.stderr}")
        return json.loads(proc.stdout)

    def _harness(self, body: str, *, jobs: bool) -> str:
        linkedom = _linkedom_path()
        if linkedom is None:
            raise unittest.SkipTest("linkedom is required for DOM render tests")
        markup = (
            '<div id="hubbotRoutineList"></div><div id="hubbotJobList"></div>'
            '<span id="hubbotTabJobsCount"></span><div id="hubbotJobsRuntimePill"></div>'
            '<div id="hubbotJobsCounters"></div><div id="hubbotJobsFilters"></div>'
        )
        parts = [
            f"import {{ parseHTML }} from '{(linkedom / 'esm' / 'index.js').as_posix()}';",
            "const page = parseHTML('<!doctype html><html><body>' + " + json.dumps(markup) + " + '</body></html>');",
            "const document = page.document;",
            "globalThis.document = document;",
            "const $ = id => document.getElementById(id);",
            "const text = value => (value == null ? '' : String(value));",
            "let lang = 'ko';",
            "const t = (ko, en) => (lang === 'en' ? en : ko);",
            "function el(tag, className, content) { const node = document.createElement(tag); if (className) node.className = className; if (content != null) node.textContent = text(content); return node; }",
            "const clipText = (value, max) => { const clean = text(value).replace(/\\s+/g, ' ').trim(); const limit = Number(max) || 24; return clean.length > limit ? clean.slice(0, Math.max(1, limit - 1)) + '…' : clean; };",
            "const createKubaiIcon = () => document.createElement('span');",
            "const hubBotPlainObject = value => (value && typeof value === 'object' && !Array.isArray(value)) ? value : null;",
            # Real extracted receipt helpers (first occurrence — the routines block copy).
            self._extract_function(self.html, "usageReceiptNumber"),
            self._extract_function(self.html, "usageReceiptText"),
            self._extract_function(self.html, "normalizeUsageReceipt"),
            self._extract_function(self.html, "formatUsageReceiptBadge"),
        ]
        if jobs:
            parts.extend(
                [
                    "let hubBotJobsCache = [];",
                    "let hubBotJobsAvailable = true;",
                    "let hubBotJobFilter = 'all';",
                    "let hubBotJobErrors = {};",
                    "let hubBotJobSteerDrafts = {};",
                    "let hubBotRuntimeCache = { runtime: 'rust' };",
                    "const hubBotJobCounts = jobs => ({ all: jobs.length, active: 0, done: jobs.length });",
                    "const hubBotActiveJobCount = () => 0;",
                    "const hubBotRuntimeBadgeInfo = () => ({ className: 'rt', label: 'rust' });",
                    "const hubBotJobCountersText = () => '';",
                    "const filterHubBotJobs = jobs => jobs;",
                    "const isHubBotJobActive = job => job.status === 'running' || job.status === 'queued';",
                    "const setHubBotJobFilter = () => {};",
                    "const loadHubBotJobs = () => {};",
                    "const hubBotJobStatusLabel = status => status;",
                    "const hubBotJobKindLabel = kind => kind;",
                    "const hubBotJobTimeLine = () => '';",
                    "const cancelHubBotJob = () => {};",
                    "const steerHubBotJob = () => {};",
                    "const status = () => {};",
                    "const HUBBOT_JOB_KINDS = ['background', 'subagent', 'detached_turn', 'routine'];",
                    "const HUBBOT_JOB_STATUSES = ['queued', 'running', 'completed', 'failed', 'cancelled'];",
                    self._extract_function(self.html, "parseHubBotSteeringNotes"),
                    self._extract_function(self.html, "normalizeHubBotJobStatus"),
                    self._extract_function(self.html, "normalizeHubBotJob"),
                    self._extract_function(self.html, "renderHubBotJobs"),
                ]
            )
        else:
            parts.extend(
                [
                    "let hubBotRoutinesCache = [];",
                    "let hubBotRoutinesAvailable = true;",
                    "const hubBotRoutineStatusKey = routine => (routine.enabled ? 'idle' : 'paused');",
                    "const hubBotRoutineStatusLabel = key => key;",
                    "const hubBotRoutineNotifyLabel = () => 'changes';",
                    "const hubBotRoutineScheduleText = () => '매일 09:00';",
                    "const hubBotRoutineNextRunText = () => '';",
                    "const hubBotRoutineLastRunText = () => '';",
                    "const focusHubBotRoutineTitle = () => {};",
                    "const runHubBotRoutine = () => {};",
                    "const toggleHubBotRoutine = () => {};",
                    "const deleteHubBotRoutine = () => {};",
                    "const HUBBOT_ROUTINE_KINDS = ['interval', 'daily', 'weekly'];",
                    "const HUBBOT_ROUTINE_NOTIFY_POLICIES = ['changes_only', 'always', 'on_blocker', 'briefing'];",
                    "const HUBBOT_ROUTINE_DEFAULT_INTERVAL = 120;",
                    "const hubBotCount = value => { const n = Number(value); return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0; };",
                    self._extract_function(self.html, "hubBotRoutineTimeValue"),
                    self._extract_function(self.html, "normalizeHubBotRoutineRun"),
                    self._extract_function(self.html, "normalizeHubBotRoutine"),
                    self._extract_function(self.html, "hubBotRoutineRunFromResponse"),
                    self._extract_function(self.html, "renderHubBotRoutines"),
                ]
            )
        parts.append(body)
        return "\n\n".join(parts)

    def test_receipt_renders_in_routine_list_immediate_run_and_refresh(self) -> None:
        nonzero_run = {
            "id": "run-9",
            "routine_id": "rt-1",
            "trigger": "manual",
            "status": "ok",
            "notified": True,
            "actions": ["list_tasks"],
            "summary": "완료",
            "started_at": "2026-01-01T00:00:00Z",
            "finished_at": "2026-01-01T00:00:09Z",
            "input_tokens": 2048,
            "output_tokens": 512,
            "total_tokens": 2560,
            "tool_calls": 4,
            "duration_ms": 9300,
            "provider": "openai",
            "model": "gpt-4o-mini",
            "cost_usd": 0.0347,
            "cost_status": "known",
        }
        unknown_run = {
            **nonzero_run,
            "id": "run-10",
            "cost_usd": None,
            "cost_status": "unknown",
        }
        harness = self._harness(
            r"""
function receiptLines() {
 return Array.from(document.querySelectorAll('#hubbotRoutineList .hubbot-usage-receipt')).map(node => node.textContent);
}
const apiRoutine = {
 id: 'rt-1', title: '영수증 루틴', prompt: '점검', schedule_kind: 'daily', time_of_day: '09:00',
 enabled: true, notify_policy: 'always', recent_runs: [__NONZERO__],
};
// 1) Initial list load path: normalizeHubBotRoutine retains recent_runs.
const listed = normalizeHubBotRoutine(apiRoutine);
hubBotRoutinesCache = [listed];
renderHubBotRoutines();
const initialLines = receiptLines();

// 2) Immediate run path: hubBotRoutineRunFromResponse normalizes the fresh run
// and it lands at recent_runs[0] exactly like runHubBotRoutine does.
const immediate = hubBotRoutineRunFromResponse({ ok: true, run: __UNKNOWN__ });
listed.recent_runs = [immediate].concat(listed.recent_runs.filter(entry => entry.id !== immediate.id)).slice(0, 20);
renderHubBotRoutines();
const immediateLines = receiptLines();

// 3) Refreshed list path: a fresh GET re-normalizes everything.
hubBotRoutinesCache = [normalizeHubBotRoutine({ ...apiRoutine, recent_runs: [__UNKNOWN__, __NONZERO__] })];
renderHubBotRoutines();
const refreshedLines = receiptLines();

// 4) Legacy routine without receipts renders NO receipt line at all.
const legacy = normalizeHubBotRoutine({ id: 'rt-2', title: '레거시', prompt: '점검', schedule_kind: 'daily', enabled: true, recent_runs: [ { id: 'old-1', status: 'ok', summary: '옛 실행', started_at: '2025-01-01T00:00:00Z', finished_at: '2025-01-01T00:00:01Z' } ] });
hubBotRoutinesCache = [legacy];
renderHubBotRoutines();
const legacyLines = receiptLines();
console.log(JSON.stringify({ initialLines, immediateLines, refreshedLines, legacyLines, immediateId: immediate.id, immediateCost: immediate.cost_status }));
""",
            jobs=False,
        )
        harness = harness.replace("__NONZERO__", json.dumps(nonzero_run))
        harness = harness.replace("__UNKNOWN__", json.dumps(unknown_run))
        result = self._run_bun_json(harness)
        initial = result["initialLines"]
        self.assertEqual(len(initial), 1)
        self.assertIn("$0.0347", initial[0])
        self.assertIn("토큰 2048/512", initial[0])
        # Immediate run: unknown cost renders localized unknown, NEVER $0.
        immediate_lines = result["immediateLines"]
        self.assertEqual(len(immediate_lines), 1)
        self.assertIn("비용 미제공", immediate_lines[0])
        self.assertNotIn("$0", immediate_lines[0])
        self.assertEqual(result["immediateCost"], "unknown")
        # Refreshed list keeps the latest nonzero-free ordering intact.
        refreshed = result["refreshedLines"]
        self.assertEqual(len(refreshed), 1)
        self.assertIn("비용 미제공", refreshed[0])
        # Legacy rows produce no fake receipt line.
        self.assertEqual(result["legacyLines"], [])

    def test_receipt_renders_on_job_cards_with_valid_free_and_unknown(self) -> None:
        harness = self._harness(
            r"""
function receiptLines() {
 return Array.from(document.querySelectorAll('#hubbotJobList .hubbot-usage-receipt')).map(node => node.textContent);
}
const mkJob = (id, receipt) => normalizeHubBotJob({
 id, kind: 'routine', status: 'completed', title: '작업 ' + id, prompt: '프롬프트',
 result_summary: '완료', receipt,
});
hubBotJobsCache = [
 mkJob('job-known', { input_tokens: 500, output_tokens: 200, total_tokens: 700, tool_calls: 2, duration_ms: 1500, model: 'glm-test', cost_usd: 0.021, cost_status: 'known' }),
 mkJob('job-free', { input_tokens: 500, output_tokens: 200, total_tokens: 700, tool_calls: 2, duration_ms: 1500, cost_usd: 0.0, cost_status: 'known' }),
 mkJob('job-unknown', { input_tokens: 500, output_tokens: 200, total_tokens: 700, tool_calls: 2, duration_ms: 1500, cost_usd: null, cost_status: 'unknown' }),
 mkJob('job-legacy', null),
];
renderHubBotJobs();
const koLines = receiptLines();
lang = 'en';
renderHubBotJobs();
const enLines = receiptLines();
console.log(JSON.stringify({ koLines, enLines, count: hubBotJobsCache.length }));
""",
            jobs=True,
        )
        result = self._run_bun_json(harness)
        ko = result["koLines"]
        en = result["enLines"]
        # Three receipt-carrying jobs render lines; the legacy job renders none.
        self.assertEqual(len(ko), 3)
        self.assertEqual(len(en), 3)
        # Known positive cost renders exact dollar amount in both locales.
        self.assertIn("$0.0210", ko[0])
        self.assertIn("$0.0210", en[0])
        # Valid free known/0.0 renders $0.0000.
        self.assertIn("$0.0000", ko[1])
        self.assertIn("$0.0000", en[1])
        # Unknown renders localized text, never $0; isKo strictly honored.
        self.assertIn("비용 미제공", ko[2])
        self.assertIn("Cost unknown", en[2])
        self.assertNotIn("$0", ko[2])
        self.assertNotIn("$0", en[2])
        self.assertNotIn("Cost unknown", ko[2])
        self.assertNotIn("비용 미제공", en[2])


class DashboardContractStaticTests(unittest.TestCase):
    """Static contracts: node --check + zero forbidden DOM sinks in the diff."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def test_inline_scripts_pass_node_check(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required for inline script checks")
        scripts = [
            match.group(1)
            for match in re.finditer(r"<script\b[^>]*>([\s\S]*?)</script>", self.html, re.IGNORECASE)
        ]
        self.assertGreaterEqual(len(scripts), 2)
        for idx, script in enumerate(scripts):
            if not script.strip():
                continue
            with self.subTest(script_index=idx):
                with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
                    fh.write(script)
                    fh.flush()
                    proc = subprocess.run([node, "--check", fh.name], capture_output=True, text=True, check=False)
                    self.assertEqual(proc.returncode, 0, f"script[{idx}] failed node --check: {proc.stderr}")

    def test_zero_forbidden_dom_sinks_in_dashboard_diff(self) -> None:
        proc = subprocess.run(
            ["git", "diff", "dashboard.html"],
            capture_output=True,
            text=True,
            check=False,
            cwd=ROOT,
        )
        added = [line for line in proc.stdout.splitlines() if line.startswith("+") and not line.startswith("+++")]
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            for line in added:
                self.assertNotIn(forbidden, line, f"forbidden DOM sink {forbidden} added: {line}")

    def test_receipt_line_rendering_uses_safe_dom_apis(self) -> None:
        for name in ("renderHubBotJobs", "renderHubBotRoutines"):
            with self.subTest(function=name):
                src = PresenceWebBehaviorTests._extract_function(self.html, name)
                self.assertIn("hubbot-usage-receipt", src)
                self.assertIn("formatUsageReceiptBadge", src)
                self.assertNotIn("innerHTML", src)


class HubBotUnreadDividerTests(HubBotOpsTestCase):
    """Issue #213: outbound hubbot -> human DM stays `delivered = 0` (unread)
    until the human client acknowledges read via `POST /api/messages/read`, so
    clients compute `unread > 0` and render the "여기까지 읽었습니다" divider in
    `direct:hubbot`. Inbound human -> hubbot ingestion still transitions to
    `delivered = 1` immediately (HubBot read the incoming message).
    """

    def setUp(self) -> None:
        # Mock rust sidecar: turns return a deterministic reply without the
        # real peers-hubbot binary.
        self.rust = MockRustHubBotServer()
        self.env_overrides = {
            "HUBBOT_RUST_URL": self.rust.base_url,
            "HUBBOT_RUST_TIMEOUT_MS": "3000",
        }
        super().setUp()
        self.human = self.create_peer("대표님", role="human")

    def tearDown(self) -> None:
        super().tearDown()
        self.rust.close()

    def _delivered(self, message_id: int) -> int:
        row = self.sqlite_one("SELECT delivered FROM messages WHERE id = ?", (message_id,))
        self.assertIsNotNone(row, f"message {message_id} not found")
        return int(row[0])

    def test_outbound_hubbot_reply_starts_delivered_zero(self) -> None:
        user_id = self.send_to_hubbot(self.human, "안녕하세요")
        reply = self.wait_hub_reply(user_id)
        self.assertEqual(reply["from_id"], "hubbot")
        self.assertEqual(reply["room_id"], "direct:hubbot")
        self.assertEqual(self._delivered(int(reply["id"])), 0)

    def test_read_ack_transitions_outbound_reply_to_delivered(self) -> None:
        user_id = self.send_to_hubbot(self.human, "읽음 표시 테스트")
        reply = self.wait_hub_reply(user_id)
        reply_id = int(reply["id"])
        self.assertEqual(self._delivered(reply_id), 0)
        status, payload = self.request("POST", "/api/messages/read", {"ids": [reply_id]})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload.get("marked"), 1, payload)
        self.assertEqual(self._delivered(reply_id), 1)
        # Re-acking an already-delivered row is a no-op.
        status, payload = self.request("POST", "/api/messages/read", {"ids": [reply_id]})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload.get("marked"), 0, payload)
        self.assertEqual(self._delivered(reply_id), 1)

    def test_inbound_human_message_is_delivered_immediately(self) -> None:
        user_id = self.send_to_hubbot(self.human, "허브봇 인바운드 확인")
        self.wait_hub_reply(user_id)
        self.assertEqual(self._delivered(user_id), 1)

    def test_welcome_seed_stays_unread_until_read_ack(self) -> None:
        status, payload = self.request("POST", "/api/hubbot/welcome", {})
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload.get("seeded"), payload)
        message = payload["message"]
        self.assertEqual(message["from_id"], "hubbot")
        self.assertEqual(self._delivered(int(message["id"])), 0)


if __name__ == "__main__":
    unittest.main()
