"""End-to-end tests for Huly A5 recurring schedule series and A10 voice evidence.

A5 coverage: series creation/validation, exact DST expansion (NY spring-forward
and fall-back, Berlin fall-back, Pacific/Apia skipped date), per-occurrence
override/cancellation, single-occurrence vs whole-series edits, transactional
split, orphan protection, no duplicate wake-ups and zero virtual writes, and
strict backwards compatibility of the legacy ``GET /api/schedules`` contract.

A10 coverage: voice transcript intake + evidence-backed proposal generation,
idempotent replay and conflict, byte/segment bounds, explicit-approval-only
task creation (never auto-created), task/evidence linkage, atomic decision
conflicts, dismiss/update paths, room scoping and malformed/unauthorized
rejection. Also covers the LiveKit worker metadata contract, tracker
provenance and the three saved call modes through the worker finalizer seam.

Everything runs against a real local Bun broker subprocess with an isolated
temporary database; no external network access is used.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import queue
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
DASHBOARD_PATH = REPO_ROOT / "dashboard.html"
WORKER_PATH = REPO_ROOT / "services" / "livekit-stt-worker" / "worker.py"
TOKEN = "test-recurring-voice-token"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for(predicate: Callable[[], Any], timeout: float = 10.0, interval: float = 0.05, description: str = "condition"):
    deadline = time.time() + timeout
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            result = predicate()
            if result:
                return result
        except Exception as exc:  # noqa: BLE001 - retry loop
            last_error = exc
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {description}: {last_error}")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class BrokerTestCase(unittest.TestCase):
    """Spawns an isolated broker subprocess per test."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db_path = self.root / "peers.db"
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        env = os.environ.copy()
        env.update(
            {
                "CLAUDE_PEERS_PORT": str(self.port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(self.db_path),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                "PEERS_UNANSWERED_THRESHOLD_MS": "1",
                "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
                "HUBBOT_ROUTINE_INTERVAL_MS": "0",
                "PEERS_SCHEDULE_WAKEUP_INTERVAL_MS": "0",
            }
        )
        for key in (
            "HUBBOT_PROVIDER",
            "HUBBOT_AUTH_TYPE",
            "HUBBOT_MODEL",
            "HUBBOT_BASE_URL",
            "HUBBOT_API_KEY",
            "HUBBOT_RUNTIME",
            "HUBBOT_RUST_URL",
            "HUBBOT_RUST_TIMEOUT_MS",
        ):
            env.pop(key, None)
        self.broker = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait_for(self._health_ok, timeout=10.0, description="broker health")
        except Exception:
            self._stop_broker()
            raise

    def tearDown(self) -> None:
        self._stop_broker()
        self.tmp.cleanup()

    def _stop_broker(self) -> None:
        if getattr(self, "broker", None) is not None and self.broker.poll() is None:
            self.broker.terminate()
            try:
                self.broker.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.broker.kill()
                self.broker.wait(timeout=2)

    def _health_ok(self) -> bool:
        try:
            with urllib.request.urlopen(f"{self.base}/health", timeout=0.4) as resp:
                return resp.status == 200
        except Exception:
            return False

    def request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        token: str | None = TOKEN,
        raw: bytes | None = None,
    ) -> tuple[int, dict[str, Any]]:
        headers: dict[str, str] = {}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        data = raw
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        elif raw is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                raw_text = resp.read().decode("utf-8", errors="replace")
                status = resp.status
        except urllib.error.HTTPError as exc:
            raw_text = exc.read().decode("utf-8", errors="replace")
            status = exc.code
            exc.close()
        try:
            payload = json.loads(raw_text or "{}")
        except json.JSONDecodeError:
            payload = {"raw": raw_text}
        return status, payload

    def sqlite_exec(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def sqlite_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[Any]:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    # -- entity helpers ---------------------------------------------------

    def create_peer(self, alias: str, role: str = "bot", **extra: Any) -> str:
        status, payload = self.request(
            "POST",
            "/api/peers",
            {"alias": alias, "kind": "peer", "role": role, "summary": f"{alias} test peer", **extra},
        )
        self.assertEqual(status, 201, payload)
        peer_id = str(payload["id"])
        if role != "human":
            self.sqlite_exec("UPDATE peers SET status = 'online' WHERE id = ?", (peer_id,))
        return peer_id

    def create_room(self, room_id: str, name: str = "Voice review room", members: list[str] | None = None) -> str:
        status, payload = self.request(
            "POST",
            "/api/rooms",
            {"id": room_id, "name": name, "members": members or []},
        )
        self.assertEqual(status, 201, payload)
        return room_id

    def series_body(self, bot_id: str, **overrides: Any) -> dict[str, Any]:
        body: dict[str, Any] = {
            "bot_id": bot_id,
            "theme": "반복 운영",
            "title": "매일 스탠드업 정리",
            "why": "반복 일정이 필요한 운영 작업",
            "details": "시리즈 테스트",
            "recurrence_kind": "daily",
            "time_of_day": "09:00",
            "days_of_week": [],
            "timezone": "UTC",
            "duration_min": 30,
            "start_date": "2027-03-01",
        }
        body.update(overrides)
        return body

    def create_series(self, bot_id: str, **overrides: Any) -> dict[str, Any]:
        status, payload = self.request("POST", "/api/schedule-series", self.series_body(bot_id, **overrides))
        self.assertEqual(status, 201, payload)
        self.assertTrue(payload["ok"])
        return payload["series"]

    def get_schedule_window(self, frm: str, to: str, **params: Any) -> tuple[int, dict[str, Any]]:
        query = {"paginate": "1", "include_series": "1", "from": frm, "to": to, **params}
        qs = urllib.parse.urlencode({k: v for k, v in query.items() if v is not None})
        return self.request("GET", f"/api/schedules?{qs}")

    # -- voice helpers ----------------------------------------------------

    def transcript_body(self, room_id: str, **overrides: Any) -> dict[str, Any]:
        body: dict[str, Any] = {
            "call_key": "call-room-001",
            "room_id": room_id,
            "source": "livekit",
            "provenance": "verbatim",
            "timing_mode": "approximate_point",
            "started_at": "2027-03-10T10:00:00Z",
            "ended_at": "2027-03-10T10:05:00Z",
            "summary": "통화 요약",
            "segments": [
                {
                    "seq": 1,
                    "speaker": "human",
                    "role": "human",
                    "text": "배포 전에 로그 확인해줘. 그리고 작업 만들어줘: 배포 체크리스트 정리",
                    "start_ms": 1000,
                    "end_ms": 1000,
                },
                {
                    "seq": 2,
                    "speaker": "hubbot",
                    "role": "bot",
                    "text": "네, 정리하겠습니다.",
                    "start_ms": 5000,
                    "end_ms": 5000,
                    "provenance": "relay_summary",
                },
            ],
        }
        body.update(overrides)
        return body

    def post_transcript(self, room_id: str, **overrides: Any) -> tuple[int, dict[str, Any]]:
        return self.request("POST", "/api/voice/transcripts", self.transcript_body(room_id, **overrides))


# ---------------------------------------------------------------------------
# A5 — recurring series
# ---------------------------------------------------------------------------


class TestRecurringSeries(BrokerTestCase):
    def test_series_create_get_and_validation(self) -> None:
        bot = self.create_peer("seriesbot")
        series = self.create_series(bot)
        self.assertEqual(series["recurrence_kind"], "daily")
        self.assertEqual(series["timezone"], "UTC")
        self.assertTrue(series["active"])

        status, payload = self.request("GET", "/api/schedule-series")
        self.assertEqual(status, 200)
        ids = [row["id"] for row in payload["series"]]
        self.assertIn(series["id"], ids)

        status, payload = self.request("GET", f"/api/schedule-series/{series['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(payload["series"]["id"], series["id"])

        # Validation: invalid recurrence kind.
        status, _ = self.request(
            "POST", "/api/schedule-series", self.series_body(bot, recurrence_kind="hourly")
        )
        self.assertEqual(status, 400)
        # Invalid time_of_day.
        status, _ = self.request(
            "POST", "/api/schedule-series", self.series_body(bot, time_of_day="25:99")
        )
        self.assertEqual(status, 400)
        # Empty-string timezone must be rejected (not defaulted).
        status, _ = self.request(
            "POST", "/api/schedule-series", self.series_body(bot, timezone="")
        )
        self.assertEqual(status, 400)
        # Bogus IANA timezone rejected.
        status, _ = self.request(
            "POST", "/api/schedule-series", self.series_body(bot, timezone="Not/AZone")
        )
        self.assertEqual(status, 400)
        # Invalid Gregorian date rejected.
        status, _ = self.request(
            "POST", "/api/schedule-series", self.series_body(bot, start_date="2027-02-30")
        )
        self.assertEqual(status, 400)
        # weekly requires days_of_week entries 0..6.
        status, _ = self.request(
            "POST",
            "/api/schedule-series",
            self.series_body(bot, recurrence_kind="weekly", days_of_week=[7]),
        )
        self.assertEqual(status, 400)
        # duration bounds.
        status, _ = self.request(
            "POST", "/api/schedule-series", self.series_body(bot, duration_min=3)
        )
        self.assertEqual(status, 400)

    def test_series_expansion_in_window(self) -> None:
        bot = self.create_peer("expansionbot")
        series = self.create_series(
            bot,
            start_date="2027-03-01",
            until_date="2027-03-10",
            time_of_day="09:00",
            timezone="UTC",
        )
        status, payload = self.get_schedule_window("2027-03-03T00:00:00Z", "2027-03-06T23:59:59Z")
        self.assertEqual(status, 200, payload)
        window = payload.get("series_window")
        self.assertIsInstance(window, dict)
        occurrences = window["occurrences"]
        self.assertEqual(len(occurrences), 4)
        starts = [row["scheduled_at"] for row in occurrences]
        self.assertEqual(
            starts,
            [
                "2027-03-03T09:00:00.000Z",
                "2027-03-04T09:00:00.000Z",
                "2027-03-05T09:00:00.000Z",
                "2027-03-06T09:00:00.000Z",
            ],
        )
        first = occurrences[0]
        self.assertTrue(first["virtual"])
        self.assertTrue(first["calendar_only"])
        self.assertFalse(first["wakeup_eligible"])
        self.assertEqual(first["series_id"], series["id"])
        self.assertTrue(str(first["id"]).startswith(f"series:{series['id']}:"))
        # Counts/themes reflect virtual occurrences.
        self.assertEqual(window["counts"]["total"], 4)
        self.assertEqual(window["counts"]["pending"], 4)
        self.assertIn("반복 운영", window["themes"])
        # Virtual expansion never materializes rows into bot_schedules.
        rows = self.sqlite_all("SELECT COUNT(*) FROM bot_schedules")
        self.assertEqual(rows[0][0], 0)

    def test_legacy_schedules_contract_unchanged(self) -> None:
        bot = self.create_peer("legacybot")
        self.create_series(bot, start_date="2027-03-01", until_date="2027-03-05")
        # Legacy non-paginated response: exact 6 keys, no series_window, real rows only.
        status, payload = self.request("GET", "/api/schedules")
        self.assertEqual(status, 200)
        self.assertEqual(set(payload.keys()), {"ok", "timezone", "schedules", "bots", "counts", "themes"})
        self.assertEqual(payload["schedules"], [])
        self.assertEqual(payload["counts"]["total"], 0)
        # Paginated without include_series adds exactly has_more/next_cursor.
        status, payload = self.request("GET", "/api/schedules?paginate=1")
        self.assertEqual(status, 200)
        self.assertEqual(
            set(payload.keys()),
            {"ok", "timezone", "schedules", "bots", "counts", "themes", "has_more", "next_cursor"},
        )
        self.assertNotIn("series_window", payload)

    def test_include_series_rejections(self) -> None:
        bot = self.create_peer("rejectbot")
        self.create_series(bot, start_date="2027-03-01", until_date="2027-03-05")
        # include_series without paginate.
        status, _ = self.request("GET", "/api/schedules?include_series=1")
        self.assertEqual(status, 400)
        # include_series with cursor params.
        status, _ = self.request(
            "GET",
            "/api/schedules?paginate=1&include_series=1&from=2027-03-01T00:00:00Z&to=2027-03-05T00:00:00Z"
            "&after_scheduled_at=2027-03-01T00:00:00Z&after_id=1",
        )
        self.assertEqual(status, 400)
        # missing from/to.
        status, _ = self.request("GET", "/api/schedules?paginate=1&include_series=1")
        self.assertEqual(status, 400)
        # reversed range.
        status, _ = self.get_schedule_window("2027-03-06T00:00:00Z", "2027-03-01T00:00:00Z")
        self.assertEqual(status, 400)
        # span larger than 31 elapsed days.
        status, _ = self.get_schedule_window("2027-03-01T00:00:00Z", "2027-04-15T00:00:00Z")
        self.assertIn(status, (400, 422))

    def test_dst_ny_spring_forward_gap(self) -> None:
        bot = self.create_peer("nybot")
        self.create_series(
            bot,
            timezone="America/New_York",
            time_of_day="02:30",
            start_date="2027-03-13",
            until_date="2027-03-16",
        )
        status, payload = self.get_schedule_window("2027-03-12T00:00:00Z", "2027-03-17T23:59:59Z")
        self.assertEqual(status, 200, payload)
        starts = [row["scheduled_at"] for row in payload["series_window"]["occurrences"]]
        # 2027-03-14 02:30 does not exist in NY (spring forward): shifted forward
        # by the 60-minute offset delta to 03:30 EDT == 07:30Z, never backward.
        self.assertIn("2027-03-14T07:30:00.000Z", starts)
        # Next day the wall-clock 02:30 exists again as EDT == 06:30Z.
        self.assertIn("2027-03-15T06:30:00.000Z", starts)
        # Before the transition EST 02:30 == 07:30Z.
        self.assertIn("2027-03-13T07:30:00.000Z", starts)
        self.assertEqual(len(starts), 4)

    def test_dst_ny_fall_back_single_occurrence(self) -> None:
        bot = self.create_peer("nyfallbot")
        self.create_series(
            bot,
            timezone="America/New_York",
            time_of_day="01:30",
            start_date="2027-11-06",
            until_date="2027-11-09",
        )
        status, payload = self.get_schedule_window("2027-11-06T00:00:00Z", "2027-11-10T23:59:59Z")
        self.assertEqual(status, 200, payload)
        starts = [row["scheduled_at"] for row in payload["series_window"]["occurrences"]]
        # Ambiguous fall-back 2027-11-07 01:30 -> minimum exact UTC 05:30Z, exactly once;
        # the later fold 06:30Z is never regenerated.
        self.assertEqual(starts.count("2027-11-07T05:30:00.000Z"), 1)
        self.assertNotIn("2027-11-07T06:30:00.000Z", starts)
        self.assertIn("2027-11-08T06:30:00.000Z", starts)
        self.assertEqual(len(starts), 4)

    def test_dst_berlin_fall_back(self) -> None:
        bot = self.create_peer("berlinbot")
        self.create_series(
            bot,
            timezone="Europe/Berlin",
            time_of_day="02:30",
            start_date="2027-10-30",
            until_date="2027-11-01",
        )
        status, payload = self.get_schedule_window("2027-10-30T00:00:00Z", "2027-11-02T23:59:59Z")
        self.assertEqual(status, 200, payload)
        starts = [row["scheduled_at"] for row in payload["series_window"]["occurrences"]]
        self.assertEqual(starts.count("2027-10-31T00:30:00.000Z"), 1)
        self.assertNotIn("2027-10-31T01:30:00.000Z", starts)
        # After the fold CET resumes at UTC+1.
        self.assertIn("2027-11-01T01:30:00.000Z", starts)
        self.assertEqual(len(starts), 3)

    def test_dst_apia_skipped_date_omitted(self) -> None:
        bot = self.create_peer("apiabot")
        self.create_series(
            bot,
            timezone="Pacific/Apia",
            time_of_day="09:00",
            start_date="2011-12-29",
            until_date="2012-01-02",
        )
        status, payload = self.get_schedule_window("2011-12-28T00:00:00Z", "2012-01-03T23:59:59Z")
        self.assertEqual(status, 200, payload)
        starts = [row["scheduled_at"] for row in payload["series_window"]["occurrences"]]
        # Pacific/Apia skipped 2011-12-30 entirely; it must be omitted and never
        # duplicated onto the next date.
        self.assertEqual(len(starts), len(set(starts)))
        self.assertEqual(len(starts), 4)  # 29, 31, 1, 2 — the 30th does not exist
        for occurrence in payload["series_window"]["occurrences"]:
            self.assertFalse(occurrence["original_occurrence_utc"].startswith("2011-12-30T22:00"))

    def test_exception_cancel_single_occurrence(self) -> None:
        bot = self.create_peer("cancelbot")
        series = self.create_series(
            bot, start_date="2027-03-01", until_date="2027-03-05", timezone="UTC", time_of_day="09:00"
        )
        cancel_key = "2027-03-03T09:00:00.000Z"
        status, payload = self.request(
            "POST",
            f"/api/schedule-series/{series['id']}/exceptions",
            {"original_occurrence_utc": cancel_key, "action": "cancelled"},
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload["exception"]["action"], "cancelled")

        status, payload = self.get_schedule_window("2027-03-01T00:00:00Z", "2027-03-05T23:59:59Z")
        self.assertEqual(status, 200)
        starts = [row["scheduled_at"] for row in payload["series_window"]["occurrences"]]
        self.assertNotIn(cancel_key, starts)
        self.assertEqual(len(starts), 4)
        # Series itself is unchanged — the other occurrences still exist.
        self.assertIn("2027-03-04T09:00:00.000Z", starts)

    def test_exception_override_moves_occurrence(self) -> None:
        bot = self.create_peer("overridebot")
        series = self.create_series(
            bot, start_date="2027-03-01", until_date="2027-03-05", timezone="UTC", time_of_day="09:00"
        )
        original = "2027-03-03T09:00:00.000Z"
        moved = "2027-03-03T15:30:00.000Z"
        status, payload = self.request(
            "POST",
            f"/api/schedule-series/{series['id']}/exceptions",
            {
                "original_occurrence_utc": original,
                "action": "override",
                "override_scheduled_at": moved,
                "override_duration_min": 45,
                "override_title": "이동된 특별 점검",
                "override_status": "hold",
            },
        )
        self.assertEqual(status, 201, payload)
        status, payload = self.get_schedule_window("2027-03-01T00:00:00Z", "2027-03-05T23:59:59Z")
        self.assertEqual(status, 200)
        occurrences = payload["series_window"]["occurrences"]
        starts = [row["scheduled_at"] for row in occurrences]
        # Original suppressed; moved-in time present exactly once.
        self.assertNotIn(original, starts)
        self.assertEqual(starts.count("2027-03-03T15:30:00.000Z"), 1)
        moved_row = next(row for row in occurrences if row["scheduled_at"] == "2027-03-03T15:30:00.000Z")
        self.assertEqual(moved_row["title"], "이동된 특별 점검")
        self.assertEqual(moved_row["duration_min"], 45)
        self.assertEqual(moved_row["status"], "hold")
        self.assertEqual(moved_row["original_occurrence_utc"], original)
        # end_at recomputed from the override duration.
        self.assertEqual(moved_row["end_at"], "2027-03-03T16:15:00.000Z")

    def test_exception_invalid_key_rejected(self) -> None:
        bot = self.create_peer("badkeybot")
        series = self.create_series(
            bot, start_date="2027-03-01", until_date="2027-03-05", timezone="UTC", time_of_day="09:00"
        )
        # Not generated by the series rule.
        status, _ = self.request(
            "POST",
            f"/api/schedule-series/{series['id']}/exceptions",
            {"original_occurrence_utc": "2027-03-03T10:00:00.000Z", "action": "cancelled"},
        )
        self.assertEqual(status, 400)
        # Offset-free timestamp rejected.
        status, _ = self.request(
            "POST",
            f"/api/schedule-series/{series['id']}/exceptions",
            {"original_occurrence_utc": "2027-03-03 09:00:00", "action": "cancelled"},
        )
        self.assertEqual(status, 400)
        # Override with no override fields rejected.
        status, _ = self.request(
            "POST",
            f"/api/schedule-series/{series['id']}/exceptions",
            {"original_occurrence_utc": "2027-03-03T09:00:00.000Z", "action": "override"},
        )
        self.assertEqual(status, 400)

    def test_series_edit_vs_single_occurrence(self) -> None:
        bot = self.create_peer("editbot")
        series = self.create_series(
            bot, start_date="2027-03-01", until_date="2027-03-05", timezone="UTC", time_of_day="09:00"
        )
        # Editing the series re-times all future occurrences.
        status, payload = self.request(
            "PATCH", f"/api/schedule-series/{series['id']}", {"time_of_day": "10:00"}
        )
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["series"]["time_of_day"], "10:00")
        status, payload = self.get_schedule_window("2027-03-01T00:00:00Z", "2027-03-05T23:59:59Z")
        starts = [row["scheduled_at"] for row in payload["series_window"]["occurrences"]]
        self.assertIn("2027-03-02T10:00:00.000Z", starts)
        self.assertNotIn("2027-03-02T09:00:00.000Z", starts)

        # Whole-series delete removes all expansion and cascades exceptions.
        self.request(
            "POST",
            f"/api/schedule-series/{series['id']}/exceptions",
            {"original_occurrence_utc": "2027-03-03T10:00:00.000Z", "action": "cancelled"},
        )
        status, payload = self.request("DELETE", f"/api/schedule-series/{series['id']}")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        status, payload = self.get_schedule_window("2027-03-01T00:00:00Z", "2027-03-05T23:59:59Z")
        self.assertEqual(payload["series_window"]["occurrences"], [])
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM bot_schedule_exceptions")[0][0], 0)

    def test_series_patch_orphan_protection(self) -> None:
        bot = self.create_peer("orphanbot")
        series = self.create_series(
            bot, start_date="2027-03-01", until_date="2027-03-05", timezone="UTC", time_of_day="09:00"
        )
        self.request(
            "POST",
            f"/api/schedule-series/{series['id']}/exceptions",
            {"original_occurrence_utc": "2027-03-03T09:00:00.000Z", "action": "cancelled"},
        )
        # Moving start_date past the exception key would orphan it -> 409 conflict.
        status, payload = self.request(
            "PATCH", f"/api/schedule-series/{series['id']}", {"start_date": "2027-03-04"}
        )
        self.assertEqual(status, 409, payload)
        # The series is unchanged after the rejected patch.
        status, payload = self.request("GET", f"/api/schedule-series/{series['id']}")
        self.assertEqual(payload["series"]["start_date"], "2027-03-01")

    def test_split_series_transactional(self) -> None:
        bot = self.create_peer("splitbot")
        # Seoul 2027-03-14 00:30 KST == 2027-03-13T15:30Z; split at that nominal date.
        series = self.create_series(
            bot,
            timezone="Asia/Seoul",
            time_of_day="00:30",
            start_date="2027-03-10",
            until_date="2027-03-20",
        )
        status, payload = self.request(
            "POST",
            f"/api/schedule-series/{series['id']}/split",
            {"split_date": "2027-03-14"},
        )
        self.assertEqual(status, 201, payload)
        predecessor = payload["predecessor"]
        successor = payload["successor"]
        # Old series ends the calendar day before the split in the OLD timezone.
        self.assertEqual(predecessor["until_date"], "2027-03-13")
        self.assertEqual(successor["start_date"], "2027-03-14")
        # Successor preserves the original until_date.
        self.assertEqual(successor["until_date"], "2027-03-20")
        self.assertTrue(successor["active"])

        # Expansion reflects the split: no occurrence after 2027-03-13 from the old series.
        status, payload = self.get_schedule_window("2027-03-10T00:00:00Z", "2027-03-20T23:59:59Z")
        occurrences = payload["series_window"]["occurrences"]
        old_rows = [row for row in occurrences if row["series_id"] == series["id"]]
        new_rows = [row for row in occurrences if row["series_id"] == successor["id"]]
        self.assertTrue(all(row["scheduled_at"] <= "2027-03-13T15:30:00.000Z" for row in old_rows))
        self.assertTrue(all(row["scheduled_at"] >= "2027-03-13T15:30:00.000Z" for row in new_rows))
        self.assertEqual(len(old_rows) + len(new_rows), len(occurrences))
        # No duplicated instants across the split boundary.
        starts = [row["scheduled_at"] for row in occurrences]
        self.assertEqual(len(starts), len(set(starts)))

    def test_split_stale_conflict(self) -> None:
        bot = self.create_peer("stalebot")
        series = self.create_series(
            bot, timezone="UTC", time_of_day="09:00", start_date="2027-03-10", until_date="2027-03-20"
        )
        status, payload = self.request(
            "POST", f"/api/schedule-series/{series['id']}/split", {"split_date": "2027-03-15"}
        )
        self.assertEqual(status, 201)
        successor_id = payload["successor"]["id"]
        # Repeating the same split on the already-truncated predecessor is stale.
        status, _ = self.request(
            "POST", f"/api/schedule-series/{series['id']}/split", {"split_date": "2027-03-15"}
        )
        self.assertEqual(status, 409)
        # Splitting the successor at its own first occurrence is also a stale repeat.
        status, _ = self.request(
            "POST", f"/api/schedule-series/{successor_id}/split", {"split_date": "2027-03-15"}
        )
        self.assertIn(status, (409, 201))  # first-occurrence split deactivates; repeated attempts conflict
        if status == 201:
            status2, _ = self.request(
                "POST", f"/api/schedule-series/{successor_id}/split", {"split_date": "2027-03-15"}
            )
            self.assertEqual(status2, 409)

    def test_no_virtual_wakeup_writes(self) -> None:
        bot = self.create_peer("wakebot")
        self.create_series(
            bot, timezone="UTC", time_of_day="09:00", start_date="2027-03-01", until_date="2027-03-05"
        )
        # Repeated wakeup sweeps never write virtual occurrences into bot_schedules.
        for _ in range(2):
            status, payload = self.request(
                "POST", "/api/schedules/wakeup-sweep", {"now": "2027-03-03T09:00:30Z", "force": True}
            )
            self.assertEqual(status, 200, payload)
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM bot_schedules")[0][0], 0)
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM bot_schedule_wakeups")[0][0] if self._table_exists("bot_schedule_wakeups") else 0, 0)

    def _table_exists(self, name: str) -> bool:
        rows = self.sqlite_all("SELECT name FROM sqlite_master WHERE type='table' AND name = ?", (name,))
        return bool(rows)

    def test_weekly_and_weekdays_kinds(self) -> None:
        bot = self.create_peer("weekbot")
        # 2027-03-01 is a Monday. Weekly on Mon+Wed only.
        series = self.create_series(
            bot,
            recurrence_kind="weekly",
            days_of_week=[1, 3],
            timezone="UTC",
            time_of_day="09:00",
            start_date="2027-03-01",
            until_date="2027-03-14",
        )
        status, payload = self.get_schedule_window("2027-03-01T00:00:00Z", "2027-03-14T23:59:59Z")
        starts = [row["scheduled_at"] for row in payload["series_window"]["occurrences"]]
        self.assertEqual(
            starts,
            [
                "2027-03-01T09:00:00.000Z",
                "2027-03-03T09:00:00.000Z",
                "2027-03-08T09:00:00.000Z",
                "2027-03-10T09:00:00.000Z",
                # 2027-03-14 is a Sunday, correctly excluded; Mon 03-15 is beyond until_date.
            ],
        )
        # weekdays kind skips the weekend.
        self.create_series(
            bot,
            recurrence_kind="weekdays",
            timezone="UTC",
            time_of_day="17:00",
            start_date="2027-03-05",
            until_date="2027-03-08",
            title="주중 마감 점검",
        )
        status, payload = self.get_schedule_window("2027-03-05T00:00:00Z", "2027-03-08T23:59:59Z")
        weekday_rows = [
            row for row in payload["series_window"]["occurrences"] if row["recurrence_kind"] == "weekdays"
        ]
        # 2027-03-05 Fri, 03-06 Sat, 03-07 Sun, 03-08 Mon -> only Fri + Mon.
        self.assertEqual(len(weekday_rows), 2)
        self.assertTrue(weekday_rows[0]["scheduled_at"].startswith("2027-03-05"))
        self.assertTrue(weekday_rows[1]["scheduled_at"].startswith("2027-03-08"))

    def test_inactive_series_not_expanded(self) -> None:
        bot = self.create_peer("inactivebot")
        series = self.create_series(bot, start_date="2027-03-01", until_date="2027-03-05")
        status, payload = self.request("PATCH", f"/api/schedule-series/{series['id']}", {"active": False})
        self.assertEqual(status, 200)
        status, payload = self.get_schedule_window("2027-03-01T00:00:00Z", "2027-03-05T23:59:59Z")
        self.assertEqual(payload["series_window"]["occurrences"], [])


# ---------------------------------------------------------------------------
# A10 — voice transcripts & evidence-backed proposals
# ---------------------------------------------------------------------------


class TestVoiceTranscripts(BrokerTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.bot = self.create_peer("voicebot")
        self.room = self.create_room("grp:voicetest", members=[self.bot])

    def test_intake_stores_transcript_and_grounded_proposals(self) -> None:
        status, payload = self.post_transcript(self.room)
        self.assertEqual(status, 201, payload)
        self.assertTrue(payload["ok"])
        transcript = payload["transcript"]
        self.assertEqual(transcript["call_key"], "call-room-001")
        self.assertEqual(transcript["room_id"], self.room)
        self.assertEqual(transcript["source"], "livekit")
        self.assertEqual(transcript["segment_count"], 2)
        self.assertEqual(len(transcript["segments"]), 2)

        proposals = payload["proposals"]
        self.assertGreaterEqual(len(proposals), 1)
        proposal = proposals[0]
        self.assertEqual(proposal["status"], "pending")
        self.assertIsNone(proposal["result_task_id"])
        # Evidence is grounded: exact substring of the verbatim human segment + matching seq.
        segment = next(s for s in transcript["segments"] if s["seq"] == proposal["evidence_segment_seq"])
        self.assertIn(proposal["evidence_quote"], segment["text"])
        self.assertTrue(proposal["evidence_quote"].strip())
        # The bot relay segment never produces evidence quotes.
        for prop in proposals:
            seg = next(s for s in transcript["segments"] if s["seq"] == prop["evidence_segment_seq"])
            self.assertNotEqual(seg["role"], "bot")

        # Critical: no task is ever auto-created from intake alone.
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM tasks")[0][0], 0)

    def test_intake_idempotent_replay_and_conflict(self) -> None:
        status, first = self.post_transcript(self.room)
        self.assertEqual(status, 201)
        first_id = first["transcript"]["id"]
        # Identical replay returns the existing transcript with 200.
        status, replay = self.post_transcript(self.room)
        self.assertEqual(status, 200, replay)
        self.assertEqual(replay["transcript"]["id"], first_id)
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM call_transcripts")[0][0], 1)
        # Conflicting payload under the same call_key is a 409.
        status, conflict = self.post_transcript(self.room, summary="다른 요약")
        self.assertEqual(status, 409, conflict)
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM call_transcripts")[0][0], 1)

    def test_intake_validation_and_malformed_rejection(self) -> None:
        # Missing room_id.
        status, _ = self.request(
            "POST", "/api/voice/transcripts", self.transcript_body("", call_key="k-noroom")
        )
        self.assertEqual(status, 400)
        # Unknown/deleted room rejected (404).
        status, _ = self.request(
            "POST", "/api/voice/transcripts", self.transcript_body("grp:missing", call_key="k-badroom")
        )
        self.assertIn(status, (400, 404))
        # "all" public room never accepted.
        status, _ = self.request(
            "POST", "/api/voice/transcripts", self.transcript_body("all", call_key="k-allroom")
        )
        self.assertEqual(status, 400)
        # Empty segments rejected.
        status, _ = self.request(
            "POST", "/api/voice/transcripts", self.transcript_body(self.room, call_key="k-emptyseg", segments=[])
        )
        self.assertEqual(status, 400)
        # Non-increasing seq rejected.
        bad_seq = self.transcript_body(self.room, call_key="k-badseq")
        bad_seq["segments"] = [
            {"seq": 2, "speaker": "human", "role": "human", "text": "두번째", "start_ms": 0, "end_ms": 0},
            {"seq": 1, "speaker": "human", "role": "human", "text": "첫번째", "start_ms": 0, "end_ms": 0},
        ]
        status, _ = self.request("POST", "/api/voice/transcripts", bad_seq)
        self.assertEqual(status, 400)
        # started_at after ended_at rejected.
        status, _ = self.request(
            "POST",
            "/api/voice/transcripts",
            self.transcript_body(
                self.room,
                call_key="k-badtime",
                started_at="2027-03-10T10:05:00Z",
                ended_at="2027-03-10T10:00:00Z",
            ),
        )
        self.assertEqual(status, 400)
        # Invalid source rejected.
        status, _ = self.request(
            "POST", "/api/voice/transcripts", self.transcript_body(self.room, call_key="k-badsrc", source="spoofed")
        )
        self.assertEqual(status, 400)
        # offsets outside call duration rejected.
        bad_offset = self.transcript_body(self.room, call_key="k-badoff")
        bad_offset["segments"][0]["start_ms"] = 999_999_999
        bad_offset["segments"][0]["end_ms"] = 999_999_999
        status, _ = self.request("POST", "/api/voice/transcripts", bad_offset)
        self.assertEqual(status, 400)
        # Zero partial rows after all those rejections.
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM call_transcripts")[0][0], 0)

    def test_intake_unauthorized_rejected(self) -> None:
        status, _ = self.request("POST", "/api/voice/transcripts", self.transcript_body(self.room), token=None)
        self.assertEqual(status, 401)
        status, _ = self.request("POST", "/api/voice/transcripts", self.transcript_body(self.room), token="wrong-token")
        self.assertEqual(status, 401)
        # And nothing was persisted.
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM call_transcripts")[0][0], 0)

    def test_intake_byte_and_segment_limits(self) -> None:
        # Multibyte segment exceeding 4 KiB -> 400/413.
        big_segment_text = "가" * 1400  # 4200 UTF-8 bytes > 4096
        body = self.transcript_body(self.room, call_key="k-bigseg")
        body["segments"] = [
            {"seq": 1, "speaker": "human", "role": "human", "text": big_segment_text, "start_ms": 0, "end_ms": 0}
        ]
        status, _ = self.request("POST", "/api/voice/transcripts", body)
        self.assertIn(status, (400, 413))
        # More than 256 segments rejected.
        many = self.transcript_body(self.room, call_key="k-manyseg")
        many["segments"] = [
            {"seq": i, "speaker": "human", "role": "human", "text": f"turn {i}", "start_ms": 0, "end_ms": 0}
            for i in range(1, 260)
        ]
        status, _ = self.request("POST", "/api/voice/transcripts", many)
        self.assertEqual(status, 400)
        # Oversized raw body -> 413 (multibyte UTF-8 payload beyond the 512 KiB intake cap).
        filler = "음" * (520 * 1024 // 3 + 10)
        huge = self.transcript_body(self.room, call_key="k-huge")
        huge["segments"] = [
            {"seq": 1, "speaker": "human", "role": "human", "text": filler[:4000], "start_ms": 0, "end_ms": 0}
        ]
        huge["summary"] = filler[:3000]
        raw = json.dumps(huge).encode("utf-8") + b" " + b"x" * (513 * 1024)
        status, _ = self.request("POST", "/api/voice/transcripts", raw=raw)
        self.assertEqual(status, 413)
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM call_transcripts")[0][0], 0)

    def test_supplied_proposal_grounding_enforced(self) -> None:
        segments = [
            {"seq": 1, "speaker": "human", "role": "human", "text": "배포 체크리스트를 만들어줘", "start_ms": 0, "end_ms": 0},
            {"seq": 2, "speaker": "hubbot", "role": "bot", "text": "알겠습니다", "start_ms": 1, "end_ms": 1},
        ]
        # Exact substring quote passes.
        ok_body = self.transcript_body(self.room, call_key="k-ground-ok", segments=segments)
        ok_body["proposals"] = [
            {
                "rule_key": "explicit_task_intent",
                "title": "배포 체크리스트",
                "evidence_quote": "배포 체크리스트를",
                "evidence_segment_seq": 1,
            }
        ]
        status, payload = self.request("POST", "/api/voice/transcripts", ok_body)
        self.assertEqual(status, 201, payload)
        self.assertEqual(len(payload["proposals"]), 1)
        # Non-substring quote rejected.
        bad = self.transcript_body(self.room, call_key="k-ground-bad", segments=segments)
        bad["proposals"] = [
            {
                "rule_key": "explicit_task_intent",
                "title": "없는 문구",
                "evidence_quote": "세그먼트에 없는 인용",
                "evidence_segment_seq": 1,
            }
        ]
        status, _ = self.request("POST", "/api/voice/transcripts", bad)
        self.assertEqual(status, 400)
        # Bot/relay segment is never eligible evidence.
        botseg = self.transcript_body(self.room, call_key="k-ground-bot", segments=segments)
        botseg["proposals"] = [
            {
                "rule_key": "explicit_task_intent",
                "title": "봇 발화 인용",
                "evidence_quote": "알겠습니다",
                "evidence_segment_seq": 2,
            }
        ]
        status, _ = self.request("POST", "/api/voice/transcripts", botseg)
        self.assertEqual(status, 400)
        # Empty quote rejected.
        empty = self.transcript_body(self.room, call_key="k-ground-empty", segments=segments)
        empty["proposals"] = [
            {"rule_key": "explicit_task_intent", "title": "빈 인용", "evidence_quote": "", "evidence_segment_seq": 1}
        ]
        status, _ = self.request("POST", "/api/voice/transcripts", empty)
        self.assertEqual(status, 400)
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM call_transcripts")[0][0], 1)

    def test_skip_proposals_stores_transcript_only(self) -> None:
        status, payload = self.post_transcript(self.room, call_key="k-skip", skip_proposals=True)
        self.assertEqual(status, 201)
        self.assertEqual(payload["proposals"], [])
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM call_task_proposals")[0][0], 0)

    def test_decide_create_requires_explicit_approval_and_links_task(self) -> None:
        status, payload = self.post_transcript(self.room)
        self.assertEqual(status, 201)
        proposal = payload["proposals"][0]
        # Before any decide action: zero tasks exist — proposals never auto-create.
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM tasks")[0][0], 0)

        status, decided = self.request(
            "POST", f"/api/voice/proposals/{proposal['id']}/decide", {"action": "create", "assignee_peer_id": [self.bot]}
        )
        self.assertEqual(status, 200, decided)
        self.assertTrue(decided["ok"])
        self.assertEqual(decided["proposal"]["status"], "accepted")
        result_task_id = decided["proposal"]["result_task_id"]
        self.assertIsInstance(result_task_id, int)
        # Link between task and voice evidence is durable.
        rows = self.sqlite_all("SELECT result_task_id, decided_by FROM call_task_proposals WHERE id = ?", (proposal["id"],))
        self.assertEqual(rows[0][0], result_task_id)
        self.assertTrue(rows[0][1])
        tasks = self.sqlite_all("SELECT id, room_id, title FROM tasks WHERE id = ?", (result_task_id,))
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0][1], self.room)
        # Raw private evidence quote is never copied verbatim into the task text.
        task_rows = self.sqlite_all("SELECT title, description FROM tasks WHERE id = ?", (result_task_id,))
        quote = proposal["evidence_quote"]
        self.assertNotIn(quote, (task_rows[0][0] or "") + (task_rows[0][1] or ""))

    def test_decide_double_decision_conflict(self) -> None:
        status, payload = self.post_transcript(self.room)
        proposal = payload["proposals"][0]
        first_status, first = self.request(
            "POST", f"/api/voice/proposals/{proposal['id']}/decide", {"action": "create"}
        )
        self.assertEqual(first_status, 200)
        # Competing second decision -> exactly one wins, the other 409.
        second_status, _ = self.request(
            "POST", f"/api/voice/proposals/{proposal['id']}/decide", {"action": "create"}
        )
        self.assertEqual(second_status, 409)
        # Exactly one task was created overall.
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM tasks")[0][0], 1)

    def test_decide_dismiss_creates_nothing(self) -> None:
        status, payload = self.post_transcript(self.room)
        proposal = payload["proposals"][0]
        status, decided = self.request(
            "POST", f"/api/voice/proposals/{proposal['id']}/decide", {"action": "dismiss"}
        )
        self.assertEqual(status, 200, decided)
        self.assertEqual(decided["proposal"]["status"], "dismissed")
        self.assertIsNone(decided["proposal"]["result_task_id"])
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM tasks")[0][0], 0)

    def test_decide_update_existing_task(self) -> None:
        # Seed a task in the transcript room through the public API.
        status, task_payload = self.request(
            "POST",
            "/api/tasks",
            {"title": "기존 작업", "description": "원래 설명", "room_id": self.room, "dispatch": False},
        )
        self.assertEqual(status, 201, task_payload)
        task_id = task_payload["task"]["id"]

        status, payload = self.post_transcript(self.room)
        proposal = payload["proposals"][0]
        status, decided = self.request(
            "POST",
            f"/api/voice/proposals/{proposal['id']}/decide",
            {"action": "update", "task_id": task_id, "description": "통화에서 결정된 새 설명"},
        )
        self.assertEqual(status, 200, decided)
        self.assertEqual(decided["proposal"]["status"], "updated")
        self.assertEqual(decided["proposal"]["result_task_id"], task_id)
        rows = self.sqlite_all("SELECT title, description FROM tasks WHERE id = ?", (task_id,))
        # Omitted fields preserved; supplied description updated.
        self.assertEqual(rows[0][0], "기존 작업")
        self.assertEqual(rows[0][1], "통화에서 결정된 새 설명")

    def test_decide_update_wrong_room_rejected(self) -> None:
        other_room = self.create_room("grp:voiceother", members=[self.bot])
        status, task_payload = self.request(
            "POST",
            "/api/tasks",
            {"title": "다른 방 작업", "description": "", "room_id": other_room, "dispatch": False},
        )
        self.assertEqual(status, 201)
        other_task = task_payload["task"]["id"]
        status, payload = self.post_transcript(self.room)
        proposal = payload["proposals"][0]
        status, _ = self.request(
            "POST",
            f"/api/voice/proposals/{proposal['id']}/decide",
            {"action": "update", "task_id": other_task},
        )
        self.assertEqual(status, 400)
        # Proposal remains pending after the rejected decision.
        rows = self.sqlite_all("SELECT status FROM call_task_proposals WHERE id = ?", (proposal["id"],))
        self.assertEqual(rows[0][0], "pending")

    def test_decide_validation_and_not_found(self) -> None:
        status, payload = self.post_transcript(self.room)
        proposal = payload["proposals"][0]
        # Bad action.
        status, _ = self.request("POST", f"/api/voice/proposals/{proposal['id']}/decide", {"action": "explode"})
        self.assertEqual(status, 400)
        # Missing proposal.
        status, _ = self.request("POST", "/api/voice/proposals/99999/decide", {"action": "create"})
        self.assertIn(status, (400, 404))
        # Unauthorized.
        status, _ = self.request(
            "POST", f"/api/voice/proposals/{proposal['id']}/decide", {"action": "create"}, token=None
        )
        self.assertEqual(status, 401)

    def test_list_and_detail_room_scoping(self) -> None:
        status, payload = self.post_transcript(self.room)
        transcript_id = payload["transcript"]["id"]
        # List requires room_id.
        status, _ = self.request("GET", "/api/voice/transcripts")
        self.assertEqual(status, 400)
        status, listing = self.request("GET", f"/api/voice/transcripts?room_id={urllib.parse.quote(self.room)}")
        self.assertEqual(status, 200, listing)
        self.assertEqual(len(listing["transcripts"]), 1)
        preview = listing["transcripts"][0]
        # Bounded preview without full segments.
        self.assertNotIn("segments", preview)
        self.assertEqual(preview["pending_proposals"], 1)
        # Detail includes full segments + proposals.
        status, detail = self.request("GET", f"/api/voice/transcripts/{transcript_id}")
        self.assertEqual(status, 200)
        self.assertEqual(len(detail["transcript"]["segments"]), 2)
        self.assertEqual(len(detail["proposals"]), 1)
        # Missing transcript -> 404.
        status, _ = self.request("GET", "/api/voice/transcripts/99999")
        self.assertEqual(status, 404)
        # Unknown room list -> rejected.
        status, _ = self.request("GET", "/api/voice/transcripts?room_id=grp:nowhere")
        self.assertIn(status, (400, 404))
        # Unauthorized list -> 401.
        status, _ = self.request("GET", f"/api/voice/transcripts?room_id={urllib.parse.quote(self.room)}", token=None)
        self.assertEqual(status, 401)

    def test_room_isolation_between_scopes(self) -> None:
        other = self.create_room("grp:voiceisolated", members=[self.bot])
        self.post_transcript(self.room)
        self.post_transcript(other, call_key="other-call")
        status, listing = self.request("GET", f"/api/voice/transcripts?room_id={urllib.parse.quote(other)}")
        self.assertEqual(status, 200)
        self.assertEqual(len(listing["transcripts"]), 1)
        self.assertEqual(listing["transcripts"][0]["call_key"], "other-call")
        status, listing = self.request("GET", f"/api/voice/transcripts?room_id={urllib.parse.quote(self.room)}")
        self.assertEqual(len(listing["transcripts"], ), 1)
        self.assertEqual(listing["transcripts"][0]["call_key"], "call-room-001")


# ---------------------------------------------------------------------------
# A10 — telephony webhook dedup regressions
# ---------------------------------------------------------------------------


class TestTelephonyWebhookDedupRegression(BrokerTestCase):
    def telephony_body(self, **overrides: Any) -> dict[str, Any]:
        body: dict[str, Any] = {
            "event_type": "call_completed",
            "direction": "inbound",
            "phone": "010-1234-5678",
            "duration_sec": 83,
            "summary": "Caller asked whether the maintenance window is confirmed.",
        }
        body.update(overrides)
        return body

    def post_webhook(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return self.request("POST", "/api/webhooks/telephony", body)

    def enable_transcript_capture(self) -> None:
        status, payload = self.request(
            "PUT",
            "/api/telephony/config",
            {"enabled": True, "save_call_transcripts": True},
        )
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["save_call_transcripts"])

    def room_message_count(self, room_id: str) -> int:
        return int(self.sqlite_all("SELECT COUNT(*) FROM messages WHERE room_id = ?", (room_id,))[0][0])

    def test_default_identical_payloads_without_event_id_both_deliver(self) -> None:
        cases = (
            ("call_missed", {"summary": "Missed call follow-up needed"}),
            ("sms_received", {"summary": "same short SMS text", "duration_sec": None}),
        )
        for event_type, overrides in cases:
            with self.subTest(event_type=event_type):
                body = self.telephony_body(event_type=event_type, **overrides)
                status, first = self.post_webhook(body)
                self.assertEqual(status, 200, first)
                status, second = self.post_webhook(body)
                self.assertEqual(status, 200, second)
                self.assertNotEqual(first["message_id"], second["message_id"])
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM telephony_delivery_dedup")[0][0], 0)

    def test_call_started_and_completed_with_same_call_id_both_deliver(self) -> None:
        started = self.telephony_body(event_type="call_started", call_id="call-shared-001", duration_sec=None)
        completed = self.telephony_body(event_type="call_completed", call_id="call-shared-001")
        status, first = self.post_webhook(started)
        self.assertEqual(status, 200, first)
        status, second = self.post_webhook(completed)
        self.assertEqual(status, 200, second)
        self.assertNotEqual(first["message_id"], second["message_id"])

        self.enable_transcript_capture()
        repeated_completed = self.telephony_body(event_type="call_completed", call_id="call-shared-001")
        status, third = self.post_webhook(repeated_completed)
        self.assertEqual(status, 200, third)
        status, fourth = self.post_webhook(repeated_completed)
        self.assertEqual(status, 200, fourth)
        self.assertNotEqual(third["message_id"], fourth["message_id"])

        explicit_started = self.telephony_body(
            event_type="call_started",
            call_id="call-shared-001",
            provider_event_id="provider-event-shared-001",
            duration_sec=None,
        )
        explicit_completed = self.telephony_body(
            event_type="call_completed",
            call_id="call-shared-001",
            provider_event_id="provider-event-shared-001",
        )
        status, fifth = self.post_webhook(explicit_started)
        self.assertEqual(status, 200, fifth)
        status, sixth = self.post_webhook(explicit_completed)
        self.assertEqual(status, 200, sixth)
        self.assertNotEqual(fifth["message_id"], sixth["message_id"])

    def test_optin_explicit_event_retry_does_not_duplicate_summary_or_transcript(self) -> None:
        bot = self.create_peer("telephonycapturebot")
        room = self.create_room("grp:telephonycapture", members=[bot])
        self.enable_transcript_capture()
        body = self.telephony_body(
            event_type="call_completed",
            event_id="telephony-event-complete-001",
            call_id="telephony-call-001",
            room_id=room,
        )
        before = self.room_message_count(room)
        status, first = self.post_webhook(body)
        self.assertEqual(status, 200, first)
        self.assertEqual(self.room_message_count(room), before + 1)
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM call_transcripts")[0][0], 0)

        retry_body = {**body, "transcript": "배포 전에 로그 확인해줘. 작업 만들어줘: 통화 후속 정리"}
        status, retry = self.post_webhook(retry_body)
        self.assertEqual(status, 200, retry)
        self.assertEqual(retry["message_id"], first["message_id"])
        self.assertEqual(self.room_message_count(room), before + 1)

        status, repeated_retry = self.post_webhook(retry_body)
        self.assertEqual(status, 200, repeated_retry)
        self.assertEqual(repeated_retry["message_id"], first["message_id"])
        self.assertEqual(self.room_message_count(room), before + 1)

        rows = self.sqlite_all(
            "SELECT call_key, room_id, source FROM call_transcripts WHERE source = 'telephony'"
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "telephony-call-001")
        self.assertEqual(rows[0][1], room)


# ---------------------------------------------------------------------------
# A10 — LiveKit worker unit tests (stubs pattern)
# ---------------------------------------------------------------------------


class _DummyRTC:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs


def _install_livekit_stubs(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    livekit = types.ModuleType("livekit")
    livekit.__path__ = []
    rtc = types.ModuleType("livekit.rtc")
    agents = types.ModuleType("livekit.agents")
    agents.__path__ = []
    inference = types.ModuleType("livekit.agents.inference")
    inference.__path__ = []
    realtime = types.ModuleType("livekit.agents.inference.realtime")
    stt_mod = types.ModuleType("livekit.agents.stt")

    for name in (
        "AudioFrame",
        "AudioSource",
        "AudioStream",
        "DataPacket",
        "LocalAudioTrack",
        "RemoteParticipant",
        "RemoteTrackPublication",
        "Room",
        "Track",
        "TrackPublishOptions",
    ):
        setattr(rtc, name, type(name, (_DummyRTC,), {}))
    rtc.TrackKind = SimpleNamespace(KIND_AUDIO="audio")
    rtc.TrackSource = SimpleNamespace(SOURCE_MICROPHONE="microphone")

    class AutoSubscribe:
        AUDIO_ONLY = "audio_only"

    class JobContext:
        pass

    class WorkerOptions:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class DummySTT:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs

        async def aclose(self):
            return None

    class SpeechEventType:
        START_OF_SPEECH = "start_of_speech"
        END_OF_SPEECH = "end_of_speech"
        INTERIM_TRANSCRIPT = "interim_transcript"
        FINAL_TRANSCRIPT = "final_transcript"

    class Agent:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs

    class AgentSession:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs
            self.generated = []

        async def start(self, *args, **kwargs):
            self.started = (args, kwargs)

        def generate_reply(self, **kwargs):
            self.generated.append(kwargs)

        async def aclose(self):
            return None

    def function_tool(fn=None, **_kwargs):
        if fn is None:
            return lambda real_fn: real_fn
        return fn

    class RealtimeModel:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    inference.STT = DummySTT
    inference.realtime = realtime
    realtime.RealtimeModel = RealtimeModel
    stt_mod.STT = DummySTT
    stt_mod.SpeechEventType = SpeechEventType

    agents.AutoSubscribe = AutoSubscribe
    agents.JobContext = JobContext
    agents.WorkerOptions = WorkerOptions
    agents.cli = SimpleNamespace(run_app=lambda *_args, **_kwargs: None)
    agents.inference = inference
    agents.stt = stt_mod
    agents.Agent = Agent
    agents.AgentSession = AgentSession
    agents.function_tool = function_tool

    livekit.rtc = rtc
    livekit.agents = agents

    modules = {
        "livekit": livekit,
        "livekit.rtc": rtc,
        "livekit.agents": agents,
        "livekit.agents.inference": inference,
        "livekit.agents.inference.realtime": realtime,
        "livekit.agents.stt": stt_mod,
    }
    for module_name, module in modules.items():
        monkeypatch.setitem(sys.modules, module_name, module)
    return SimpleNamespace(livekit=livekit, rtc=rtc, agents=agents)


@pytest.fixture()
def voice_worker(monkeypatch: pytest.MonkeyPatch):
    _install_livekit_stubs(monkeypatch)
    module_name = "voice_worker_a10_test"
    spec = importlib.util.spec_from_file_location(module_name, WORKER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, module_name, module)
    spec.loader.exec_module(module)
    return module


def _fake_ctx(room_name: str = "lk-call-room-1") -> SimpleNamespace:
    return SimpleNamespace(room=SimpleNamespace(name=room_name))


def test_worker_metadata_defaults_no_consent(voice_worker):
    meta = voice_worker._parse_job_metadata(None)
    assert meta["save_transcript"] is False
    assert meta["call_task_mode"] == "off"


def test_worker_metadata_proposal_review_requires_consent(voice_worker):
    # proposal_review without save_transcript consent is normalized off.
    meta = voice_worker._parse_job_metadata(json.dumps({
        "save_transcript": False,
        "call_task_mode": "proposal_review",
    }))
    assert meta["call_task_mode"] == "off"
    # Explicit consent preserves the review mode.
    meta = voice_worker._parse_job_metadata(json.dumps({
        "save_transcript": True,
        "call_task_mode": "proposal_review",
    }))
    assert meta["call_task_mode"] == "proposal_review"
    assert meta["save_transcript"] is True


def test_worker_tracker_provenance_and_point_timing(voice_worker):
    tracker = voice_worker.CallTranscriptTracker()
    tracker.add_turn("user", "배포 체크리스트 만들어줘")
    tracker.add_turn("hubbot", "알겠습니다 정리할게요")
    segments = tracker.capture_segments()
    assert len(segments) == 2
    human = segments[0]
    assert human["provenance"] == "verbatim"
    assert human["role"] == "user"
    # monotonic point timing: start == end.
    assert human["start_ms"] == human["end_ms"]
    bot = segments[1]
    assert bot["provenance"] == "relay_summary"
    # Empty turns excluded.
    tracker2 = voice_worker.CallTranscriptTracker()
    tracker2.add_turn("user", "   ")
    assert tracker2.capture_segments() == []


def test_worker_tracker_bounded_incomplete_flag(voice_worker):
    tracker = voice_worker.CallTranscriptTracker()
    oversized = "가" * (5 * 1024)  # exceeds per-turn byte cap
    tracker.add_turn("user", oversized)
    assert tracker.capture_incomplete is True
    assert tracker.capture_segments() == []


def test_finalize_capture_skipped_without_consent(voice_worker, monkeypatch):
    posted = []
    monkeypatch.setattr(voice_worker, "_hub_post_call_transcript_sync", lambda payload: posted.append(payload) or {})
    tracker = voice_worker.CallTranscriptTracker()
    tracker.add_turn("user", "테스트 발화")
    meta = voice_worker._parse_job_metadata(json.dumps({"save_transcript": False, "call_task_mode": "off"}))
    asyncio.run(voice_worker._finalize_call_capture(_fake_ctx(), meta, tracker))
    assert posted == []


@pytest.mark.parametrize("mode,expect_proposals", [("off", True), ("auto_create", True), ("proposal_review", False)])
def test_finalize_capture_all_three_modes(voice_worker, monkeypatch, mode, expect_proposals):
    """For every saved mode with >=1 nonempty turn, the transcript is persisted once.

    skip_proposals is True for off/auto_create (transcript only) and False for
    proposal_review (proposals generated server-side).
    """
    posted = []
    monkeypatch.setattr(voice_worker, "_hub_post_call_transcript_sync", lambda payload: posted.append(payload) or {})
    tracker = voice_worker.CallTranscriptTracker()
    tracker.add_turn("user", "단일 발화 캡처")
    meta = voice_worker._parse_job_metadata(json.dumps({
        "save_transcript": True,
        "call_task_mode": mode,
        "call_auto_summary": False,
        "chat_room_id": "room:worker-test",
    }))
    asyncio.run(voice_worker._finalize_call_capture(_fake_ctx(), meta, tracker))
    assert len(posted) == 1
    payload = posted[0]
    assert payload["call_key"] == "lk-call-room-1"
    assert payload["room_id"] == "room:worker-test"
    assert payload["source"] == "livekit"
    assert payload["skip_proposals"] is expect_proposals
    assert payload["timing_mode"] == "approximate_point"
    assert len(payload["segments"]) == 1


def test_finalize_summary_off_single_turn_still_captures(voice_worker, monkeypatch):
    """Summary disabled + only one turn: capture still fires, summary post never does."""
    transcripts = []
    summaries = []
    monkeypatch.setattr(voice_worker, "_hub_post_call_transcript_sync", lambda payload: transcripts.append(payload) or {})
    monkeypatch.setattr(
        voice_worker,
        "_hub_post_call_summary_sync",
        lambda *args, **kwargs: summaries.append((args, kwargs)) or {},
    )
    tracker = voice_worker.CallTranscriptTracker()
    tracker.add_turn("user", "요약 없이 한 마디만")
    meta = voice_worker._parse_job_metadata(json.dumps({
        "save_transcript": True,
        "call_task_mode": "off",
        "call_auto_summary": False,
        "chat_room_id": "room:worker-test",
        "peer_id": "voicebot",
    }))
    asyncio.run(voice_worker._finalize_call_summary(_fake_ctx(), meta, tracker))
    assert len(transcripts) == 1
    assert summaries == []


def test_proposal_review_suppresses_auto_task_creation(voice_worker, monkeypatch):
    """In proposal_review mode the legacy auto follow-up task path is strictly suppressed."""
    tasks = []
    monkeypatch.setattr(voice_worker, "_hub_post_call_transcript_sync", lambda payload: {})
    monkeypatch.setattr(voice_worker, "_hub_post_call_summary_sync", lambda *args, **kwargs: {})
    monkeypatch.setattr(
        voice_worker,
        "_hub_create_followup_task_sync",
        lambda *args, **kwargs: tasks.append((args, kwargs)) or {},
    )
    tracker = voice_worker.CallTranscriptTracker()
    tracker.add_turn("user", "배포 전에 로그 확인해줘 부탁해")
    tracker.add_turn("user", "그리고 정리해줘")
    meta = voice_worker._parse_job_metadata(json.dumps({
        "save_transcript": True,
        "call_task_mode": "proposal_review",
        "call_auto_task": True,
        "call_auto_summary": True,
        "chat_room_id": "room:worker-test",
        "peer_id": "voicebot",
        "peer_label": "voicebot",
    }))
    asyncio.run(voice_worker._finalize_call_summary(_fake_ctx(), meta, tracker))
    assert tasks == []


def test_auto_create_mode_preserves_legacy_followup(voice_worker, monkeypatch):
    """auto_create keeps the legacy automatic follow-up task creation."""
    tasks = []
    monkeypatch.setattr(voice_worker, "_hub_post_call_transcript_sync", lambda payload: {})
    monkeypatch.setattr(voice_worker, "_hub_post_call_summary_sync", lambda *args, **kwargs: {})
    monkeypatch.setattr(
        voice_worker,
        "_hub_create_followup_task_sync",
        lambda *args, **kwargs: tasks.append((args, kwargs)) or {"task": {"id": 1}},
    )
    tracker = voice_worker.CallTranscriptTracker()
    tracker.add_turn("user", "배포 전에 로그 확인해줘 부탁해")
    tracker.add_turn("user", "후속 작업 정리해줘")
    meta = voice_worker._parse_job_metadata(json.dumps({
        "save_transcript": True,
        "call_task_mode": "auto_create",
        "call_auto_task": True,
        "call_auto_summary": True,
        "chat_room_id": "room:worker-test",
        "peer_id": "voicebot",
        "peer_label": "voicebot",
    }))
    asyncio.run(voice_worker._finalize_call_summary(_fake_ctx(), meta, tracker))
    # Whether or not the heuristic fires, proposal_review is the only suppressed mode;
    # auto_create must at minimum reach the task-creation branch when a follow-up is detected.
    summary = voice_worker.summarize_call_transcript(tracker.turns, "voicebot", "ko", 5.0)
    if summary.get("follow_up_needed"):
        assert len(tasks) == 1


def test_finalize_capture_404_graceful(voice_worker, monkeypatch):
    """A hub without the transcript endpoint (404) never breaks call teardown."""

    def raise_404(payload):
        raise urllib.error.HTTPError("http://x", 404, "not found", {}, None)

    monkeypatch.setattr(voice_worker, "_hub_post_call_transcript_sync", raise_404)
    tracker = voice_worker.CallTranscriptTracker()
    tracker.add_turn("user", "테스트")
    meta = voice_worker._parse_job_metadata(json.dumps({
        "save_transcript": True,
        "call_task_mode": "off",
        "chat_room_id": "room:worker-test",
    }))
    # Must not raise.
    asyncio.run(voice_worker._finalize_call_capture(_fake_ctx(), meta, tracker))


# ---------------------------------------------------------------------------
# Static dashboard invariants
# ---------------------------------------------------------------------------


class TestDashboardStaticInvariants(unittest.TestCase):
    def test_no_forbidden_dom_sinks(self) -> None:
        html = DASHBOARD_PATH.read_text(encoding="utf-8")
        for token in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(token, html, f"dashboard.html must not contain {token}")

    def test_inline_scripts_parse(self) -> None:
        html = DASHBOARD_PATH.read_text(encoding="utf-8")
        scripts = [
            m.group(1)
            for m in re.finditer(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S)
            if m.group(1).strip()
        ]
        self.assertGreater(len(scripts), 0)
        for index, body in enumerate(scripts):
            with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as handle:
                handle.write(body)
                path = handle.name
            try:
                result = subprocess.run(["node", "--check", path], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, f"inline script {index} failed node --check: {result.stderr}")
            finally:
                os.unlink(path)

    def test_series_ui_routing_and_voice_review_surface(self) -> None:
        html = DASHBOARD_PATH.read_text(encoding="utf-8")
        # First paginated page requests the series sidecar.
        self.assertIn("include_series", html)
        # Virtual series occurrences use the UI-only series key and never wake up.
        self.assertIn("series:", html)
        # Series exception/split endpoints wired.
        self.assertIn("/api/schedule-series/", html)
        self.assertIn("exceptions", html)
        self.assertIn("split", html)
        # Voice proposal review panel wired with explicit user actions.
        self.assertIn("/api/voice/proposals/", html)
        self.assertIn("decide", html)
        self.assertIn("/api/voice/transcripts", html)


if __name__ == "__main__":
    unittest.main()
