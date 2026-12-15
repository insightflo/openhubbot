"""Offline end-to-end tests for the bot schedule broker API (Track 1).

Covers the additive SQLite-backed `/api/schedules` REST surface, validation and
alias safety, deferral bookkeeping, SSE snapshot summaries, and the compact
HubBot internal-context schedule projection. Everything runs against a real
local Bun broker subprocess with an isolated temporary database; no external
network access is used.
"""

from __future__ import annotations

import json
import os
import queue
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-bot-schedules-token"

T1 = "2027-01-15T06:00:00Z"
T1_NORMALIZED = "2027-01-15T06:00:00.000Z"
T1_END = "2027-01-15T07:00:00.000Z"
T2 = "2027-01-15T07:15:00Z"
T3 = "2027-01-15T08:00:00Z"
T1_DEFERRED = "2027-01-15T09:30:00Z"
T1_DEFERRED_NORMALIZED = "2027-01-15T09:30:00.000Z"

SCHEDULE_KEYS = {
    "id",
    "bot_id",
    "bot_name",
    "bot_status",
    "bot_activity",
    "theme",
    "title",
    "why",
    "details",
    "scheduled_at",
    "end_at",
    "duration_min",
    "status",
    "deferred_from",
    "defer_reason",
    "task_id",
    "room_id",
    "source",
    "created_by",
    "updated_by",
    "created_at",
    "updated_at",
    "last_wakeup_at",
    "wakeup_count",
}

COMPACT_CONTEXT_SCHEDULE_KEYS = {
    "id",
    "bot_id",
    "bot_name",
    "theme",
    "title",
    "why",
    "details",
    "scheduled_at",
    "duration_min",
    "status",
    "defer_reason",
    "task_id",
}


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


class SSEClient:
    """Small threaded SSE reader so assertions never block the test runner."""

    def __init__(self, url: str) -> None:
        self.resp = urllib.request.urlopen(url, timeout=5.0)
        self.events: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue()
        self._closed = False
        self._thread = threading.Thread(target=self._reader, daemon=True)
        self._thread.start()

    def _reader(self) -> None:
        event_name = ""
        data_lines: list[str] = []
        try:
            while not self._closed:
                raw = self.resp.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                if not line:
                    if event_name or data_lines:
                        raw_data = "\n".join(data_lines)
                        try:
                            payload = json.loads(raw_data) if raw_data else {}
                        except json.JSONDecodeError:
                            payload = {"raw": raw_data}
                        self.events.put((event_name or "message", payload))
                    event_name = ""
                    data_lines = []
                    continue
                if line.startswith(":"):
                    continue
                if line.startswith("event:"):
                    event_name = line[6:].strip()
                elif line.startswith("data:"):
                    data_lines.append(line[5:].lstrip())
        except Exception:
            pass

    def next_event(self, timeout: float = 4.0) -> tuple[str, dict[str, Any]]:
        return self.events.get(timeout=timeout)

    def close(self) -> None:
        self._closed = True
        try:
            self.resp.close()
        except Exception:
            pass


class BotScheduleTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.db_path = self.root / "peers.db"
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.streams: list[SSEClient] = []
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
        for stream in self.streams:
            stream.close()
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
    ) -> tuple[int, dict[str, Any]]:
        headers: dict[str, str] = {}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                status = resp.status
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            status = exc.code
            exc.close()
        try:
            payload = json.loads(raw or "{}")
        except json.JSONDecodeError:
            payload = {"raw": raw}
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

    def insert_raw_peer(self, peer_id: str, alias: str, *, kind: str, role: str = "bot") -> str:
        now = _now_iso()
        self.sqlite_exec(
            "INSERT INTO peers (id, alias, alias_key, pid, cwd, summary, role, managed, status, registered_at, last_seen, kind, host_id, agent_id) "
            "VALUES (?, ?, ?, 0, '', ?, ?, 1, 'online', ?, ?, ?, NULL, NULL)",
            (peer_id, alias, alias.lower(), f"{alias} raw test peer", role, now, now, kind),
        )
        return peer_id

    def schedule_body(self, bot_id: str, **overrides: Any) -> dict[str, Any]:
        body: dict[str, Any] = {
            "bot_id": bot_id,
            "theme": "Shipmas 해커톤",
            "title": "API Key 수령",
            "why": "제출 파이프라인 추론 호출에 Nebius API 키가 필수여서 사전 수령 필요",
            "details": "운영자에게 키를 받아 제출 봇 환경 변수에 넣는다.",
            "scheduled_at": T1,
            "duration_min": 60,
        }
        body.update(overrides)
        return body

    def create_schedule(self, bot_id: str, **overrides: Any) -> dict[str, Any]:
        status, payload = self.request("POST", "/api/schedules", self.schedule_body(bot_id, **overrides))
        self.assertEqual(status, 201, payload)
        self.assertTrue(payload["ok"])
        return payload["schedule"]

    def get_schedules(self, **params: Any) -> dict[str, Any]:
        query = urllib.parse.urlencode({key: value for key, value in params.items() if value is not None})
        status, payload = self.request("GET", f"/api/schedules{'?' + query if query else ''}")
        self.assertEqual(status, 200, payload)
        return payload

    def open_stream(self) -> SSEClient:
        stream = SSEClient(f"{self.base}/api/stream?token={urllib.parse.quote(TOKEN)}")
        self.streams.append(stream)
        return stream

    def wait_summary(self, stream: SSEClient, predicate: Callable[[dict[str, Any]], bool], description: str) -> dict[str, Any]:
        deadline = time.time() + 5.0
        last_error: Exception | None = None
        while time.time() < deadline:
            try:
                event, payload = stream.next_event(timeout=max(0.1, deadline - time.time()))
                if event == "snapshot" and predicate(payload.get("schedules_summary") or {}):
                    return payload["schedules_summary"]
            except queue.Empty as exc:
                last_error = exc
                break
        raise AssertionError(f"timed out waiting for SSE schedules_summary: {description}: {last_error}")


class BotScheduleCreateValidationTests(BotScheduleTestCase):
    def test_post_create_upsert_alias_resolution_and_validation(self) -> None:
        bot_id = self.create_peer("HackAlias")
        human_id = self.create_peer("Owner", "human")
        host_id = self.insert_raw_peer("hostbox-test", "HostBox", kind="openbot-host", role="openbot")

        for method, path, body in (
            ("GET", "/api/schedules", None),
            ("POST", "/api/schedules", self.schedule_body(bot_id)),
        ):
            status, payload = self.request(method, path, body, token=None)
            self.assertEqual(status, 401, payload)

        created = self.create_schedule(bot_id)
        self.assertEqual(set(created.keys()), SCHEDULE_KEYS)
        self.assertEqual(created["bot_id"], bot_id)
        self.assertEqual(created["bot_name"], "HackAlias")
        self.assertEqual(created["scheduled_at"], T1_NORMALIZED)
        self.assertEqual(created["end_at"], T1_END)
        self.assertEqual(created["duration_min"], 60)
        self.assertEqual(created["status"], "pending")
        self.assertIsNone(created["deferred_from"])
        self.assertEqual(created["source"], "hubbot")

        # Alias/display-name resolution writes the canonical peer id, never the alias string.
        by_alias = self.create_schedule(
            "HackAlias",
            title="별명 해석 확인",
            scheduled_at="2027-01-15T06:30:00+09:00",
        )
        self.assertEqual(by_alias["bot_id"], bot_id)
        self.assertNotEqual(by_alias["bot_id"], "HackAlias")
        self.assertEqual(by_alias["scheduled_at"], "2027-01-14T21:30:00.000Z")

        # A numeric id in POST is the upsert path: HTTP 200, same row, updated fields.
        upsert_body = self.schedule_body(
            bot_id,
            id=created["id"],
            title="API Key 수령·검증",
            status="hold",
            details="키 수령 후 실제 추론 호출까지 확인한다.",
        )
        status, payload = self.request("POST", "/api/schedules", upsert_body)
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["schedule"]["id"], created["id"])
        self.assertEqual(payload["schedule"]["title"], "API Key 수령·검증")
        self.assertEqual(payload["schedule"]["status"], "hold")
        self.assertEqual(payload["schedule"]["details"], "키 수령 후 실제 추론 호출까지 확인한다.")

        rows = self.sqlite_all("SELECT COUNT(*) FROM bot_schedules")
        self.assertEqual(rows[0][0], 2)

        base = self.schedule_body(bot_id)
        for missing in ("bot_id", "theme", "title", "why", "scheduled_at"):
            with self.subTest(missing=missing):
                body = dict(base)
                body.pop(missing)
                status, payload = self.request("POST", "/api/schedules", body)
                self.assertEqual(status, 400, payload)
                self.assertEqual(payload["error"], "invalid_request")

        for field, value in (
            ("status", "cancelled"),
            ("duration_min", 14),
            ("duration_min", 1441),
            ("scheduled_at", "not-a-date"),
        ):
            with self.subTest(field=field, value=value):
                body = dict(base, **{field: value})
                status, payload = self.request("POST", "/api/schedules", body)
                self.assertEqual(status, 400, payload)

        for rejected in (host_id, "HostBox", human_id, "Owner"):
            with self.subTest(rejected=rejected):
                status, payload = self.request("POST", "/api/schedules", self.schedule_body(rejected))
                self.assertEqual(status, 400, payload)
                self.assertIn("실제 에이전트 봇만 일정에 배정할 수 있습니다", payload.get("message", ""))

    def test_post_natural_key_idempotent_dedup_within_six_hours(self) -> None:
        bot_id = self.create_peer("DedupBot")
        base_dt = datetime(2027, 3, 1, 9, 0, 0, tzinfo=timezone.utc)
        t0 = base_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        t_plus_2h = (base_dt + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        t_plus_7h = (base_dt + timedelta(hours=7)).strftime("%Y-%m-%dT%H:%M:%S.000Z")

        first = self.create_schedule(
            bot_id,
            theme="Shipmas 해커톤",
            title="API Key 수령",
            why="최초 이유",
            details="최초 메모",
            scheduled_at=t0,
        )

        # Second POST without id for same (bot_id, theme, title) with extra whitespace/case
        # within ±6h must update the existing active row (HTTP 200) instead of inserting a duplicate.
        status, updated = self.request(
            "POST",
            "/api/schedules",
            self.schedule_body(
                bot_id,
                theme="  shipmas   해커톤 ",
                title=" api   key   수령 ",
                why="갱신된 이유",
                details="중복 없이 업데이트됨",
                scheduled_at=t_plus_2h,
            ),
        )
        self.assertEqual(status, 200, updated)
        self.assertTrue(updated["ok"])
        self.assertEqual(updated["schedule"]["id"], first["id"])
        self.assertEqual(updated["schedule"]["why"], "갱신된 이유")
        self.assertEqual(updated["schedule"]["details"], "중복 없이 업데이트됨")
        self.assertEqual(updated["schedule"]["scheduled_at"], t_plus_2h)
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM bot_schedules")[0][0], 1)

        # Different title within ±6h creates a new row (HTTP 201).
        diff_title = self.create_schedule(
            bot_id,
            theme="Shipmas 해커톤",
            title="API Key 검증",
            scheduled_at=t_plus_2h,
        )
        self.assertNotEqual(diff_title["id"], first["id"])
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM bot_schedules")[0][0], 2)

        # Same (bot_id, theme, title) outside ±6h (>6h from updated t_plus_2h -> +9h from base) creates a new row (HTTP 201).
        t_far = (base_dt + timedelta(hours=9)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        far_row = self.create_schedule(
            bot_id,
            theme="Shipmas 해커톤",
            title="API Key 수령",
            scheduled_at=t_far,
        )
        self.assertNotEqual(far_row["id"], first["id"])
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM bot_schedules")[0][0], 3)

        # If the matching row is marked `done`, a new POST within ±6h creates a fresh row (HTTP 201).
        st_patch, _ = self.request("PATCH", f"/api/schedules/{first['id']}", {"status": "done"})
        self.assertEqual(st_patch, 200)
        after_done = self.create_schedule(
            bot_id,
            theme="Shipmas 해커톤",
            title="API Key 수령",
            scheduled_at=t_plus_2h,
        )
        self.assertNotIn(after_done["id"], {first["id"], diff_title["id"], far_row["id"]})
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM bot_schedules")[0][0], 4)

        # Different theme with same title within ±6h also creates a new row (HTTP 201).
        diff_theme = self.create_schedule(
            bot_id,
            theme="운영 점검",
            title="API Key 수령",
            scheduled_at=t_plus_7h,
        )
        self.assertNotIn(diff_theme["id"], {first["id"], diff_title["id"], far_row["id"], after_done["id"]})
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM bot_schedules")[0][0], 5)


class BotScheduleQueryTests(BotScheduleTestCase):
    def test_get_filters_response_shape_counts_themes_and_bot_lanes(self) -> None:
        bot_one = self.create_peer("AlphaBot")
        bot_two = self.create_peer("BetaBot")
        human_id = self.create_peer("Owner", "human")
        host_id = self.insert_raw_peer("hostbox-test", "HostBox", kind="openbot-host", role="openbot")
        hubbot_clone = self.insert_raw_peer("hubbot-clone", "HubbotClone", kind="hubbot", role="bot")

        first = self.create_schedule(bot_one)
        second = self.create_schedule(
            bot_one,
            title="제출 검증",
            why="최종 제출 전 API 응답과 artifact를 함께 검증해야 함",
            details="beta 검증 메모",
            scheduled_at=T2,
            duration_min=30,
            status="done",
        )
        third = self.create_schedule(
            bot_two,
            theme="운영 점검",
            title="배포 상태 확인",
            why="운영 배포 후 오류율과 지연을 확인해야 함",
            details="gamma 운영 메모",
            scheduled_at=T3,
            status="hold",
        )

        payload = self.get_schedules()
        self.assertEqual(set(payload.keys()), {"ok", "timezone", "schedules", "bots", "counts", "themes"})
        self.assertTrue(payload["ok"])
        self.assertIsInstance(payload["timezone"], str)
        self.assertTrue(payload["timezone"])
        self.assertEqual([row["id"] for row in payload["schedules"]], [first["id"], second["id"], third["id"]])
        self.assertEqual(payload["counts"], {"total": 3, "pending": 1, "done": 1, "hold": 1, "deferred": 0})
        self.assertEqual(payload["themes"], ["Shipmas 해커톤", "운영 점검"])
        self.assertTrue(all(set(row.keys()) == SCHEDULE_KEYS for row in payload["schedules"]))

        bot_lane_ids = {bot["id"] for bot in payload["bots"]}
        self.assertIn(bot_one, bot_lane_ids)
        self.assertIn(bot_two, bot_lane_ids)
        self.assertNotIn(human_id, bot_lane_ids)
        self.assertNotIn(host_id, bot_lane_ids)
        self.assertNotIn(hubbot_clone, bot_lane_ids)
        self.assertNotIn("hubbot", bot_lane_ids)
        for lane in payload["bots"]:
            self.assertEqual(set(lane.keys()), {"id", "name", "status", "activity", "role", "host_id"})
        statuses = [bot["status"] for bot in payload["bots"]]
        self.assertEqual(statuses, sorted(statuses, key=lambda value: 0 if value == "online" else 1))

        by_bot = self.get_schedules(bot_id="AlphaBot")
        self.assertEqual({row["id"] for row in by_bot["schedules"]}, {first["id"], second["id"]})
        self.assertTrue(all(row["bot_id"] == bot_one for row in by_bot["schedules"]))
        self.assertEqual(by_bot["counts"]["total"], 2)

        by_status = self.get_schedules(status="done")
        self.assertEqual([row["id"] for row in by_status["schedules"]], [second["id"]])
        # Counts intentionally remain tab counters after non-status filters.
        self.assertEqual(by_status["counts"], {"total": 3, "pending": 1, "done": 1, "hold": 1, "deferred": 0})

        by_theme = self.get_schedules(theme="shipmas")
        self.assertEqual({row["id"] for row in by_theme["schedules"]}, {first["id"], second["id"]})

        by_query = self.get_schedules(q="nebius")
        self.assertEqual([row["id"] for row in by_query["schedules"]], [first["id"]])

        overlap = self.get_schedules(**{"from": "2027-01-15T06:30:00Z", "to": "2027-01-15T07:30:00Z"})
        self.assertEqual({row["id"] for row in overlap["schedules"]}, {first["id"], second["id"]})

        outside = self.get_schedules(**{"from": "2027-01-16T00:00:00Z"})
        self.assertEqual(outside["schedules"], [])
        self.assertEqual(outside["counts"]["total"], 0)

        limited = self.get_schedules(limit=1)
        self.assertEqual(len(limited["schedules"]), 1)
        self.assertEqual(limited["schedules"][0]["id"], first["id"])

        status, payload = self.request("GET", "/api/schedules?status=cancelled")
        self.assertEqual(status, 400, payload)
        status, payload = self.request("GET", "/api/schedules?from=not-a-date")
        self.assertEqual(status, 400, payload)


class BotSchedulePatchDeleteTests(BotScheduleTestCase):
    def test_patch_status_changes_and_automatic_deferred_from_history(self) -> None:
        bot_id = self.create_peer("PatchBot")
        created = self.create_schedule(bot_id)

        status, payload = self.request("PATCH", f"/api/schedules/{created['id']}", {"status": "hold"})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["schedule"]["status"], "hold")
        self.assertIsNone(payload["schedule"]["deferred_from"])

        status, payload = self.request(
            "PATCH",
            f"/api/schedules/{created['id']}",
            {
                "status": "deferred",
                "scheduled_at": T1_DEFERRED,
                "defer_reason": "API 키 발급이 지연되어 3시간 30분 뒤로 이동",
            },
        )
        self.assertEqual(status, 200, payload)
        schedule = payload["schedule"]
        self.assertEqual(schedule["status"], "deferred")
        self.assertEqual(schedule["scheduled_at"], T1_DEFERRED_NORMALIZED)
        self.assertEqual(schedule["deferred_from"], T1_NORMALIZED)
        self.assertEqual(schedule["defer_reason"], "API 키 발급이 지연되어 3시간 30분 뒤로 이동")

        # deferred -> done keeps the original deferral history unless explicitly cleared.
        status, payload = self.request("PATCH", f"/api/schedules/{created['id']}", {"status": "done", "updated_by": "tester"})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["schedule"]["status"], "done")
        self.assertEqual(payload["schedule"]["deferred_from"], T1_NORMALIZED)
        self.assertEqual(payload["schedule"]["updated_by"], "tester")

        status, payload = self.request("PATCH", f"/api/schedules/{created['id']}", {"status": "invalid"})
        self.assertEqual(status, 400, payload)
        status, payload = self.request("PATCH", "/api/schedules/99999", {"status": "done"})
        self.assertEqual(status, 404, payload)

    def test_delete_schedule_and_second_delete_404(self) -> None:
        bot_id = self.create_peer("DeleteBot")
        created = self.create_schedule(bot_id)

        status, payload = self.request("DELETE", f"/api/schedules/{created['id']}")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload, {"ok": True, "deleted_id": created["id"]})
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM bot_schedules WHERE id = ?", (created["id"],))[0][0], 0)

        status, payload = self.request("DELETE", f"/api/schedules/{created['id']}")
        self.assertEqual(status, 404, payload)


class BotScheduleSseAndInternalContextTests(BotScheduleTestCase):
    def test_sse_summary_mutations_and_compact_internal_context(self) -> None:
        bot_id = self.create_peer("StreamBot")
        stream = self.open_stream()
        event, initial = stream.next_event()
        self.assertEqual(event, "snapshot")
        self.assertEqual(
            initial["schedules_summary"],
            {"total": 0, "pending": 0, "done": 0, "hold": 0, "deferred": 0, "updated_at": None},
        )

        long_why = "이유" * 180
        long_details = "상세" * 190
        created = self.create_schedule(bot_id, why=long_why, details=long_details)
        summary = self.wait_summary(
            stream,
            lambda row: row.get("total") == 1 and row.get("pending") == 1,
            "POST created pending schedule",
        )
        self.assertEqual(summary["done"], 0)
        self.assertTrue(summary["updated_at"])

        status, payload = self.request(
            "PATCH",
            f"/api/schedules/{created['id']}",
            {"status": "deferred", "scheduled_at": T1_DEFERRED, "defer_reason": "SSE 이연 확인"},
        )
        self.assertEqual(status, 200, payload)
        summary = self.wait_summary(
            stream,
            lambda row: row.get("total") == 1 and row.get("deferred") == 1 and row.get("pending") == 0,
            "PATCH deferred schedule",
        )
        self.assertTrue(summary["updated_at"])

        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)
        self.assertIn("schedules", context)
        self.assertEqual(len(context["schedules"]), 1)
        compact = context["schedules"][0]
        self.assertEqual(set(compact.keys()), COMPACT_CONTEXT_SCHEDULE_KEYS)
        self.assertEqual(compact["id"], created["id"])
        self.assertEqual(compact["bot_id"], bot_id)
        self.assertEqual(compact["bot_name"], "StreamBot")
        self.assertEqual(compact["status"], "deferred")
        self.assertEqual(compact["defer_reason"], "SSE 이연 확인")
        self.assertLessEqual(len(compact["why"]), 60)
        self.assertLessEqual(len(compact["details"]), 40)
        self.assertLessEqual(len(compact["theme"]), 30)
        self.assertLessEqual(len(compact["title"]), 50)
        self.assertLessEqual(len(compact["defer_reason"]), 40)
        self.assertNotIn("end_at", compact)
        self.assertNotIn("created_at", compact)
        self.assertNotIn("last_wakeup_at", compact)
        self.assertNotIn("wakeup_count", compact)

        status, payload = self.request("DELETE", f"/api/schedules/{created['id']}")
        self.assertEqual(status, 200, payload)
        summary = self.wait_summary(
            stream,
            lambda row: row.get("total") == 0 and row.get("deferred") == 0,
            "DELETE removed schedule",
        )
        self.assertIsNone(summary["updated_at"])

    def test_internal_context_schedules_enforces_diet_byte_budget(self) -> None:
        bot_id = self.create_peer("DietBot")

        # (a) Single row with very long Korean fields still fits within char & byte budgets.
        single = self.create_schedule(
            bot_id,
            theme="테마" * 100,
            title="제목" * 150,
            why="이유" * 150,
            details="상세" * 150,
            status="deferred",
            defer_reason="지연" * 100,
            scheduled_at="2027-01-15T06:00:00Z",
        )
        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)
        self.assertEqual(len(context["schedules"]), 1)
        compact = context["schedules"][0]
        self.assertEqual(set(compact.keys()), COMPACT_CONTEXT_SCHEDULE_KEYS)
        self.assertLessEqual(len(compact["bot_name"]), 40)
        self.assertLessEqual(len(compact["theme"]), 30)
        self.assertLessEqual(len(compact["title"]), 50)
        self.assertLessEqual(len(compact["why"]), 60)
        self.assertLessEqual(len(compact["details"]), 40)
        self.assertLessEqual(len(compact["defer_reason"]), 40)
        self.assertLessEqual(
            len(json.dumps(context["schedules"], ensure_ascii=False).encode("utf-8")),
            2000,
        )

        status, payload = self.request("DELETE", f"/api/schedules/{single['id']}")
        self.assertEqual(status, 200, payload)

        # (b) 15 Korean schedules are capped at <= 8 entries and <= 2000 UTF-8 bytes.
        for idx in range(15):
            self.create_schedule(
                bot_id,
                theme=f"한국어테마{idx:02d}_" + ("가나다" * 20),
                title=f"한국어일정제목{idx:02d}_" + ("라마바" * 30),
                why=f"한국어선행이유{idx:02d}_" + ("사아자" * 30),
                details=f"한국어상세내용{idx:02d}_" + ("차카타" * 30),
                status="deferred" if idx % 2 == 0 else "pending",
                defer_reason=(f"지연사유{idx:02d}_" + ("파하" * 30)) if idx % 2 == 0 else "",
                scheduled_at=f"2027-01-15T{6 + idx:02d}:00:00Z",
            )

        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, context)
        schedules = context["schedules"]
        self.assertGreaterEqual(len(schedules), 1)
        self.assertLessEqual(len(schedules), 8)
        self.assertLessEqual(
            len(json.dumps(schedules, ensure_ascii=False).encode("utf-8")),
            2000,
        )


class BotScheduleAutoWakeupTests(BotScheduleTestCase):
    def _iso(self, dt: datetime) -> str:
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    def _open_peer_events(self, peer_id: str) -> SSEClient:
        url = f"{self.base}/events?id={urllib.parse.quote(peer_id)}&token={urllib.parse.quote(TOKEN)}"
        stream = SSEClient(url)
        self.streams.append(stream)
        return stream

    def _poll_messages(self, peer_id: str) -> list[dict[str, Any]]:
        status, payload = self.request("POST", "/poll-messages", {"id": peer_id})
        self.assertEqual(status, 200, payload)
        return list(payload.get("messages") or [])

    def _wakeup_row_state(self, schedule_id: int) -> tuple[str | None, int]:
        rows = self.sqlite_all(
            "SELECT last_wakeup_at, wakeup_count FROM bot_schedules WHERE id = ?",
            (schedule_id,),
        )
        self.assertEqual(len(rows), 1)
        return rows[0][0], int(rows[0][1])

    def test_idle_due_wakeup_delivers_sse_and_enforces_schedule_cooldown(self) -> None:
        bot_id = self.create_peer("WakeIdleBot")
        base_dt = datetime(2027, 2, 1, 6, 0, 0, tzinfo=timezone.utc)
        due_iso = self._iso(base_dt)
        sweep_now = self._iso(base_dt + timedelta(minutes=5))
        resweep_now = self._iso(base_dt + timedelta(minutes=10))

        # Auth required and invalid `now` rejected.
        status, payload = self.request("POST", "/api/schedules/wakeup-sweep", {}, token=None)
        self.assertEqual(status, 401, payload)
        status, payload = self.request("POST", "/api/schedules/wakeup-sweep", {"now": "not-a-timestamp"})
        self.assertEqual(status, 400, payload)

        # Subscribe to the bot's real /events SSE stream before waking.
        peer_stream = self._open_peer_events(bot_id)

        sched = self.create_schedule(
            bot_id,
            theme="자율 실행 엔진",
            title="데모 환경 점검",
            why="발표 직전 추론 API 지연 여부를 확인해야 장애를 막을 수 있음",
            details="응답 시간 500ms 미만인지 로그를 첨부해 보고한다.",
            scheduled_at=due_iso,
        )

        # Public GET before sweep exposes default unwoken history fields.
        before_listing = self.get_schedules(bot_id=bot_id)
        self.assertEqual(len(before_listing["schedules"]), 1)
        self.assertEqual(set(before_listing["schedules"][0].keys()), SCHEDULE_KEYS)
        self.assertIsNone(before_listing["schedules"][0]["last_wakeup_at"])
        self.assertEqual(before_listing["schedules"][0]["wakeup_count"], 0)

        status, sweep = self.request("POST", "/api/schedules/wakeup-sweep", {"now": sweep_now})
        self.assertEqual(status, 200, sweep)
        self.assertTrue(sweep["ok"])
        self.assertEqual(sweep["checked"], 1)
        self.assertEqual(sweep["skipped"], [])
        self.assertEqual(len(sweep["woken"]), 1)
        woken = sweep["woken"][0]
        self.assertEqual(woken["schedule_id"], sched["id"])
        self.assertEqual(woken["bot_id"], bot_id)
        self.assertEqual(woken["room_id"], f"direct:{bot_id}")
        self.assertEqual(woken["wakeup_count"], 1)
        self.assertEqual(woken["theme"], "자율 실행 엔진")
        self.assertEqual(woken["title"], "데모 환경 점검")
        self.assertIsInstance(woken["message_id"], int)
        self.assertGreater(woken["message_id"], 0)

        # Real SSE `wake` event reached the bot's /events stream.
        wake_seen = False
        deadline = time.time() + 4.0
        while time.time() < deadline:
            try:
                evt_name, evt_data = peer_stream.next_event(timeout=max(0.1, deadline - time.time()))
            except queue.Empty:
                break
            if evt_name == "wake" and evt_data.get("type") == "messages" and evt_data.get("peer_id") == bot_id:
                wake_seen = True
                break
        self.assertTrue(wake_seen, "expected real SSE wake event on /events?id=<bot_id>")

        # Message delivered to bot inbox and room contains required fields (plain text).
        inbox = self._poll_messages(bot_id)
        self.assertEqual(len(inbox), 1)
        msg = inbox[0]
        self.assertEqual(msg["id"], woken["message_id"])
        self.assertEqual(msg["from_id"], "hubbot")
        self.assertEqual(msg["room_id"], f"direct:{bot_id}")
        self.assertIn("[일정 자동 깨우기]", msg["text"])
        self.assertIn(f"[일정 자동 깨우기] (#{sched['id']})", msg["text"])
        self.assertIn("자율 실행 엔진", msg["text"])
        self.assertIn("데모 환경 점검", msg["text"])
        self.assertIn("발표 직전 추론 API 지연 여부를 확인해야 장애를 막을 수 있음", msg["text"])
        self.assertIn("응답 시간 500ms 미만인지 로그를 첨부해 보고한다.", msg["text"])
        self.assertIn("• 예정 시각:", msg["text"])

        status, room_payload = self.request("GET", f"/api/rooms/{urllib.parse.quote(f'direct:{bot_id}', safe='')}/messages")
        self.assertEqual(status, 200, room_payload)
        self.assertTrue(any(m["id"] == woken["message_id"] for m in room_payload.get("messages", [])))

        # Persistence columns updated and exposed on public GET, while compact context still excludes them.
        last_wake, count = self._wakeup_row_state(sched["id"])
        self.assertEqual(last_wake, sweep_now)
        self.assertEqual(count, 1)
        listing = self.get_schedules(bot_id=bot_id)
        self.assertEqual(len(listing["schedules"]), 1)
        self.assertEqual(set(listing["schedules"][0].keys()), SCHEDULE_KEYS)
        self.assertEqual(listing["schedules"][0]["last_wakeup_at"], sweep_now)
        self.assertEqual(listing["schedules"][0]["wakeup_count"], 1)

        status, compact_ctx = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, compact_ctx)
        self.assertEqual(len(compact_ctx["schedules"]), 1)
        compact_entry = compact_ctx["schedules"][0]
        self.assertEqual(set(compact_entry.keys()), COMPACT_CONTEXT_SCHEDULE_KEYS)
        self.assertNotIn("last_wakeup_at", compact_entry)
        self.assertNotIn("wakeup_count", compact_entry)

        # Immediate re-sweep within cooldown skips with `schedule_cooldown` and sends nothing.
        status, resweep = self.request("POST", "/api/schedules/wakeup-sweep", {"now": resweep_now})
        self.assertEqual(status, 200, resweep)
        self.assertEqual(resweep["checked"], 1)
        self.assertEqual(resweep["woken"], [])
        self.assertEqual(
            resweep["skipped"],
            [{"schedule_id": sched["id"], "bot_id": bot_id, "reason": "schedule_cooldown"}],
        )
        self.assertEqual(self._poll_messages(bot_id), [])
        self.assertEqual(self._wakeup_row_state(sched["id"]), (sweep_now, 1))

    def test_busy_working_or_waiting_skips_until_idle_or_stale(self) -> None:
        busy_bot = self.create_peer("BusyBot")
        stale_bot = self.create_peer("StaleCrashBot")
        base_dt = datetime(2027, 2, 2, 9, 0, 0, tzinfo=timezone.utc)
        due_iso = self._iso(base_dt)
        sweep_now = self._iso(base_dt + timedelta(minutes=5))

        busy_sched = self.create_schedule(busy_bot, title="작업중 대기 일정", scheduled_at=due_iso)
        stale_sched = self.create_schedule(stale_bot, title="크래시 복구 일정", scheduled_at=due_iso)

        # Fresh working (<10m) on busy_bot -> skip; stale working (>10m) on stale_bot -> wake!
        fresh_working_at = self._iso(base_dt + timedelta(minutes=3))
        stale_working_at = self._iso(base_dt - timedelta(minutes=10))
        self.sqlite_exec(
            "UPDATE peers SET activity = 'working', activity_updated_at = ? WHERE id = ?",
            (fresh_working_at, busy_bot),
        )
        self.sqlite_exec(
            "UPDATE peers SET activity = 'working', activity_updated_at = ? WHERE id = ?",
            (stale_working_at, stale_bot),
        )

        status, sweep1 = self.request("POST", "/api/schedules/wakeup-sweep", {"now": sweep_now})
        self.assertEqual(status, 200, sweep1)
        self.assertEqual(sweep1["checked"], 2)
        self.assertEqual([w["schedule_id"] for w in sweep1["woken"]], [stale_sched["id"]])
        self.assertEqual(
            sweep1["skipped"],
            [{"schedule_id": busy_sched["id"], "bot_id": busy_bot, "reason": "bot_busy"}],
        )
        self.assertEqual(self._poll_messages(busy_bot), [])
        self.assertEqual(len(self._poll_messages(stale_bot)), 1)
        self.assertEqual(self._wakeup_row_state(busy_sched["id"]), (None, 0))

        # Fresh waiting (<2m) also counts as busy and skips.
        fresh_waiting_at = self._iso(base_dt + timedelta(minutes=4, seconds=30))
        self.sqlite_exec(
            "UPDATE peers SET activity = 'waiting', activity_updated_at = ? WHERE id = ?",
            (fresh_waiting_at, busy_bot),
        )
        status, sweep2 = self.request(
            "POST",
            "/api/schedules/wakeup-sweep",
            {"now": sweep_now, "bot_id": busy_bot},
        )
        self.assertEqual(status, 200, sweep2)
        self.assertEqual(sweep2["woken"], [])
        self.assertEqual(
            sweep2["skipped"],
            [{"schedule_id": busy_sched["id"], "bot_id": busy_bot, "reason": "bot_busy"}],
        )
        self.assertEqual(self._poll_messages(busy_bot), [])

        # Once busy_bot resets to idle, sweep wakes it immediately.
        self.sqlite_exec(
            "UPDATE peers SET activity = 'idle', activity_updated_at = ? WHERE id = ?",
            (sweep_now, busy_bot),
        )
        status, sweep3 = self.request(
            "POST",
            "/api/schedules/wakeup-sweep",
            {"now": sweep_now, "bot_id": busy_bot},
        )
        self.assertEqual(status, 200, sweep3)
        self.assertEqual(len(sweep3["woken"]), 1)
        self.assertEqual(sweep3["woken"][0]["schedule_id"], busy_sched["id"])
        self.assertEqual(len(self._poll_messages(busy_bot)), 1)
        self.assertEqual(self._wakeup_row_state(busy_sched["id"]), (sweep_now, 1))

    def test_offline_future_non_pending_non_assignable_and_send_failure_skip(self) -> None:
        offline_bot = self.create_peer("OfflineBot")
        online_bot = self.create_peer("OnlineFilterBot")
        muted_bot = self.create_peer("MutedBot")
        human_id = self.create_peer("OperatorHuman", "human")
        host_id = self.insert_raw_peer("host-wakeup-test", "HostWakeup", kind="openbot-host", role="openbot")

        self.sqlite_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (offline_bot,))
        self.sqlite_exec("UPDATE peers SET muted = 1 WHERE id = ?", (muted_bot,))

        base_dt = datetime(2027, 2, 3, 12, 0, 0, tzinfo=timezone.utc)
        due_iso = self._iso(base_dt)
        sweep_now = self._iso(base_dt + timedelta(minutes=5))

        offline_sched = self.create_schedule(offline_bot, title="오프라인 일정", scheduled_at=due_iso)
        muted_sched = self.create_schedule(muted_bot, title="뮤트 봇 일정", scheduled_at=due_iso)

        # Future, older-than-24h lookback, and non-pending (done/hold/deferred) must never be checked/woken.
        self.create_schedule(online_bot, title="미래 일정", scheduled_at=self._iso(base_dt + timedelta(hours=1)))
        self.create_schedule(online_bot, title="오래된 일정", scheduled_at=self._iso(base_dt - timedelta(hours=30)))
        self.create_schedule(online_bot, title="완료 일정", scheduled_at=due_iso, status="done")
        self.create_schedule(online_bot, title="보류 일정", scheduled_at=due_iso, status="hold")
        self.create_schedule(online_bot, title="이연 일정", scheduled_at=due_iso, status="deferred")

        # Directly insert non-assignable legacy/corrupt schedule rows (host, human, hubbot) to verify guardrails.
        raw_non_assignable_ids: dict[str, int] = {}
        for target_id in (host_id, human_id, "hubbot"):
            self.sqlite_exec(
                "INSERT INTO bot_schedules (bot_id, theme, title, why, details, scheduled_at, duration_min, status, "
                "deferred_from, defer_reason, task_id, room_id, source, created_by, updated_by, created_at, updated_at) "
                "VALUES (?, 'guard', 'non-assignable', 'why', '', ?, 60, 'pending', NULL, '', NULL, NULL, 'hubbot', 'hubbot', 'hubbot', ?, ?)",
                (target_id, due_iso, due_iso, due_iso),
            )
            row_id = int(self.sqlite_all("SELECT MAX(id) FROM bot_schedules")[0][0])
            raw_non_assignable_ids[target_id] = row_id

        status, sweep = self.request("POST", "/api/schedules/wakeup-sweep", {"now": sweep_now})
        self.assertEqual(status, 200, sweep)
        self.assertEqual(sweep["woken"], [])
        self.assertEqual(sweep["checked"], 5)

        reasons_by_id = {entry["schedule_id"]: entry["reason"] for entry in sweep["skipped"]}
        self.assertEqual(reasons_by_id[offline_sched["id"]], "bot_offline")
        self.assertEqual(reasons_by_id[raw_non_assignable_ids[host_id]], "bot_not_assignable")
        self.assertEqual(reasons_by_id[raw_non_assignable_ids[human_id]], "bot_not_assignable")
        self.assertEqual(reasons_by_id[raw_non_assignable_ids["hubbot"]], "bot_not_assignable")
        self.assertTrue(
            reasons_by_id[muted_sched["id"]].startswith("send_failed:"),
            reasons_by_id[muted_sched["id"]],
        )

        # send_failed must NEVER bump last_wakeup_at or wakeup_count; no messages delivered anywhere.
        self.assertEqual(self._wakeup_row_state(muted_sched["id"]), (None, 0))
        self.assertEqual(self._wakeup_row_state(offline_sched["id"]), (None, 0))
        self.assertEqual(self._poll_messages(online_bot), [])
        self.assertEqual(self._poll_messages(muted_bot), [])

    def test_per_bot_throttle_room_rules_and_max_wakeups_cap(self) -> None:
        bot_id = self.create_peer("ThrottleBot")
        base_dt = datetime(2027, 2, 4, 3, 0, 0, tzinfo=timezone.utc)

        # 2 due pending schedules for same bot:
        # s1 is earlier, has empty details and room_id="direct:hubbot" (must fall back to direct:<bot_id>)
        # s2 is later, has room_id="task:77" (must preserve task:77)
        s1 = self.create_schedule(
            bot_id,
            title="첫 번째 일정",
            details="",
            room_id="direct:hubbot",
            scheduled_at=self._iso(base_dt),
        )
        s2 = self.create_schedule(
            bot_id,
            title="두 번째 일정",
            details="두 번째 상세",
            room_id="task:77",
            scheduled_at=self._iso(base_dt + timedelta(minutes=5)),
        )

        # Sweep 1 at +10m: wakes ONLY earliest s1, skips s2 with `bot_cooldown`.
        t1 = self._iso(base_dt + timedelta(minutes=10))
        status, sw1 = self.request("POST", "/api/schedules/wakeup-sweep", {"now": t1})
        self.assertEqual(status, 200, sw1)
        self.assertEqual(sw1["checked"], 2)
        self.assertEqual(len(sw1["woken"]), 1)
        self.assertEqual(sw1["woken"][0]["schedule_id"], s1["id"])
        self.assertEqual(sw1["woken"][0]["room_id"], f"direct:{bot_id}")
        self.assertEqual(
            sw1["skipped"],
            [{"schedule_id": s2["id"], "bot_id": bot_id, "reason": "bot_cooldown"}],
        )
        msgs1 = self._poll_messages(bot_id)
        self.assertEqual(len(msgs1), 1)
        self.assertEqual(msgs1[0]["room_id"], f"direct:{bot_id}")
        self.assertNotIn("• 상세:", msgs1[0]["text"])

        # Sweep 2 at +15m (still inside 10m bot cooldown): s1 -> schedule_cooldown, s2 -> bot_cooldown (via DB MAX).
        t2 = self._iso(base_dt + timedelta(minutes=15))
        status, sw2 = self.request("POST", "/api/schedules/wakeup-sweep", {"now": t2})
        self.assertEqual(status, 200, sw2)
        self.assertEqual(sw2["woken"], [])
        self.assertEqual(
            {e["schedule_id"]: e["reason"] for e in sw2["skipped"]},
            {s1["id"]: "schedule_cooldown", s2["id"]: "bot_cooldown"},
        )

        # Sweep 3 at +22m (past 10m bot cooldown, inside 30m schedule cooldown): s1 skips, s2 wakes in task:77!
        t3 = self._iso(base_dt + timedelta(minutes=22))
        status, sw3 = self.request("POST", "/api/schedules/wakeup-sweep", {"now": t3})
        self.assertEqual(status, 200, sw3)
        self.assertEqual(len(sw3["woken"]), 1)
        self.assertEqual(sw3["woken"][0]["schedule_id"], s2["id"])
        self.assertEqual(sw3["woken"][0]["room_id"], "task:77")
        self.assertEqual(
            sw3["skipped"],
            [{"schedule_id": s1["id"], "bot_id": bot_id, "reason": "schedule_cooldown"}],
        )
        msgs3 = self._poll_messages(bot_id)
        self.assertEqual(len(msgs3), 1)
        self.assertEqual(msgs3[0]["room_id"], "task:77")
        self.assertIn("• 상세: 두 번째 상세", msgs3[0]["text"])

        # Mark s2 done, then verify max_wakeups_reached cap (default 3) on s1.
        status, _ = self.request("PATCH", f"/api/schedules/{s2['id']}", {"status": "done"})
        self.assertEqual(status, 200)

        # Wake #2 at +45m (>30m after t1) and Wake #3 at +80m (>30m after +45m).
        t4 = self._iso(base_dt + timedelta(minutes=45))
        status, sw4 = self.request("POST", "/api/schedules/wakeup-sweep", {"now": t4})
        self.assertEqual(status, 200, sw4)
        self.assertEqual(sw4["woken"][0]["wakeup_count"], 2)

        t5 = self._iso(base_dt + timedelta(minutes=80))
        status, sw5 = self.request("POST", "/api/schedules/wakeup-sweep", {"now": t5})
        self.assertEqual(status, 200, sw5)
        self.assertEqual(sw5["woken"][0]["wakeup_count"], 3)

        # Attempt #4 at +120m (well past cooldown): blocked by max_wakeups_reached.
        t6 = self._iso(base_dt + timedelta(minutes=120))
        status, sw6 = self.request("POST", "/api/schedules/wakeup-sweep", {"now": t6})
        self.assertEqual(status, 200, sw6)
        self.assertEqual(sw6["woken"], [])
        self.assertEqual(
            sw6["skipped"],
            [{"schedule_id": s1["id"], "bot_id": bot_id, "reason": "max_wakeups_reached"}],
        )
        self.assertEqual(self._wakeup_row_state(s1["id"]), (t5, 3))

        # force=True bypasses max_wakeups_reached and cooldowns.
        status, sw7 = self.request("POST", "/api/schedules/wakeup-sweep", {"now": t6, "force": True})
        self.assertEqual(status, 200, sw7)
        self.assertEqual(len(sw7["woken"]), 1)
        self.assertEqual(sw7["woken"][0]["wakeup_count"], 4)
        self.assertEqual(self._wakeup_row_state(s1["id"]), (t6, 4))

    def test_already_replied_skips_rewake_after_bot_answers(self) -> None:
        bot_id = self.create_peer("ReplyAwareBot")
        base_dt = datetime(2027, 2, 5, 6, 0, 0, tzinfo=timezone.utc)
        due_iso = self._iso(base_dt)
        t_before_wake = self._iso(base_dt + timedelta(minutes=2))
        t_wake1 = self._iso(base_dt + timedelta(minutes=5))
        t_bot_reply = self._iso(base_dt + timedelta(minutes=7))
        t_after_cooldown = self._iso(base_dt + timedelta(minutes=45))

        sched = self.create_schedule(
            bot_id,
            theme="응답 감지",
            title="상태 보고",
            scheduled_at=due_iso,
        )

        # A bot message sent BEFORE wakeup #1 must NOT block wakeup #1 or #2.
        self.sqlite_exec(
            "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, attachments, room_id, reply_to_id) "
            "VALUES (?, 'hubbot', '깨우기 이전 메시지', ?, 1, 'ReplyAwareBot', 'peer', NULL, ?, NULL)",
            (bot_id, t_before_wake, f"direct:{bot_id}"),
        )

        # Wake #1 succeeds and includes (#<id>) in wakeup text.
        status, sw1 = self.request("POST", "/api/schedules/wakeup-sweep", {"now": t_wake1})
        self.assertEqual(status, 200, sw1)
        self.assertEqual(len(sw1["woken"]), 1)
        self.assertEqual(sw1["woken"][0]["schedule_id"], sched["id"])
        msgs1 = self._poll_messages(bot_id)
        self.assertEqual(len(msgs1), 1)
        self.assertIn(f"[일정 자동 깨우기] (#{sched['id']})", msgs1[0]["text"])

        # Bot replies after last_wakeup_at in its direct room.
        self.sqlite_exec(
            "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, attachments, room_id, reply_to_id) "
            "VALUES (?, 'hubbot', '작업 완료했습니다!', ?, 1, 'ReplyAwareBot', 'peer', NULL, ?, NULL)",
            (bot_id, t_bot_reply, f"direct:{bot_id}"),
        )

        # Next sweep after 30m cooldown must skip with `already_replied` (no 2nd wakeup).
        status, sw2 = self.request("POST", "/api/schedules/wakeup-sweep", {"now": t_after_cooldown})
        self.assertEqual(status, 200, sw2)
        self.assertEqual(sw2["woken"], [])
        self.assertEqual(
            sw2["skipped"],
            [{"schedule_id": sched["id"], "bot_id": bot_id, "reason": "already_replied"}],
        )
        self.assertEqual(self._poll_messages(bot_id), [])
        self.assertEqual(self._wakeup_row_state(sched["id"]), (t_wake1, 1))

        # force=True still bypasses `already_replied`.
        status, sw_force = self.request(
            "POST",
            "/api/schedules/wakeup-sweep",
            {"now": t_after_cooldown, "force": True},
        )
        self.assertEqual(status, 200, sw_force)
        self.assertEqual(len(sw_force["woken"]), 1)
        self.assertEqual(sw_force["woken"][0]["wakeup_count"], 2)

    def test_duplicate_topic_cooldown_blocks_duplicate_rows_but_never_self(self) -> None:
        bot_id = self.create_peer("DupTopicBot")
        base_dt = datetime(2027, 2, 6, 8, 0, 0, tzinfo=timezone.utc)
        due1 = self._iso(base_dt)
        due2 = self._iso(base_dt + timedelta(minutes=2))

        # Seed two pre-existing pending rows for the same bot with identical normalized (theme, title).
        r1 = self.create_schedule(
            bot_id,
            theme="Shipmas 해커톤",
            title="최종 제출 점검",
            scheduled_at=due1,
        )
        self.sqlite_exec(
            "INSERT INTO bot_schedules (bot_id, theme, title, why, details, scheduled_at, duration_min, status, "
            "deferred_from, defer_reason, task_id, room_id, source, created_by, updated_by, created_at, updated_at) "
            "VALUES (?, '  shipmas   해커톤 ', '최종   제출   점검', '중복 테스트', '', ?, 60, 'pending', "
            "NULL, '', NULL, NULL, 'hubbot', 'hubbot', 'hubbot', ?, ?)",
            (bot_id, due2, due2, due2),
        )
        r2_id = int(self.sqlite_all("SELECT MAX(id) FROM bot_schedules")[0][0])
        self.assertNotEqual(r2_id, r1["id"])

        # Sweep 1 at +5m: wakes r1, skips r2 with `duplicate_topic_cooldown`.
        t1 = self._iso(base_dt + timedelta(minutes=5))
        status, sw1 = self.request("POST", "/api/schedules/wakeup-sweep", {"now": t1})
        self.assertEqual(status, 200, sw1)
        self.assertEqual([w["schedule_id"] for w in sw1["woken"]], [r1["id"]])
        self.assertEqual(
            sw1["skipped"],
            [{"schedule_id": r2_id, "bot_id": bot_id, "reason": "duplicate_topic_cooldown"}],
        )

        # Sweep 2 at +20m (past 10m bot_cooldown, inside 60m duplicate_topic_cooldown):
        # r1 skips with schedule_cooldown, r2 STILL skips with duplicate_topic_cooldown (not woken 10m apart!).
        t2 = self._iso(base_dt + timedelta(minutes=20))
        status, sw2 = self.request("POST", "/api/schedules/wakeup-sweep", {"now": t2})
        self.assertEqual(status, 200, sw2)
        self.assertEqual(sw2["woken"], [])
        self.assertEqual(
            {e["schedule_id"]: e["reason"] for e in sw2["skipped"]},
            {r1["id"]: "schedule_cooldown", r2_id: "duplicate_topic_cooldown"},
        )

        # Sweep 3 at +40m (35m after t1: past 30m schedule_cooldown, still inside 60m window):
        # r1 must NOT block itself (Gate 1: other.id !== row.id) -> r1 wakes #2 while r2 stays blocked!
        t3 = self._iso(base_dt + timedelta(minutes=40))
        status, sw3 = self.request("POST", "/api/schedules/wakeup-sweep", {"now": t3})
        self.assertEqual(status, 200, sw3)
        self.assertEqual([w["schedule_id"] for w in sw3["woken"]], [r1["id"]])
        self.assertEqual(sw3["woken"][0]["wakeup_count"], 2)
        self.assertEqual(
            sw3["skipped"],
            [{"schedule_id": r2_id, "bot_id": bot_id, "reason": "duplicate_topic_cooldown"}],
        )


if __name__ == "__main__":
    unittest.main()
