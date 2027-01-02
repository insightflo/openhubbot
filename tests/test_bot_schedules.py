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
    "revision",
    "last_wakeup_at",
    "wakeup_count",
    "last_wakeup_message_id",
    "last_wakeup_reply_message_id",
    "last_wakeup_skip_reason",
    "last_wakeup_skip_at",
    "version",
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

    def __init__(self, url: str, headers: dict[str, str] | None = None) -> None:
        req = urllib.request.Request(url, headers=headers or {})
        self.resp = urllib.request.urlopen(req, timeout=5.0)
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
        stream = SSEClient(f"{self.base}/api/stream", headers={"Authorization": f"Bearer {TOKEN}"})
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
        self.assertIsInstance(created["version"], int)
        self.assertGreaterEqual(created["version"], 1)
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
        self.assertTrue(all(isinstance(row["version"], int) and row["version"] >= 1 for row in payload["schedules"]))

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
        url = f"{self.base}/events?id={urllib.parse.quote(peer_id)}"
        stream = SSEClient(url, headers={"Authorization": f"Bearer {TOKEN}"})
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

    def _schedule_row(self, schedule_id: int) -> sqlite3.Row:
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            row = conn.execute("SELECT * FROM bot_schedules WHERE id = ?", (schedule_id,)).fetchone()
            self.assertIsNotNone(row)
            return row
        finally:
            conn.close()

    def _attempt_rows(self, schedule_id: int) -> list[sqlite3.Row]:
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            return conn.execute(
                "SELECT * FROM bot_schedule_wake_attempts WHERE schedule_id = ? ORDER BY id ASC",
                (schedule_id,),
            ).fetchall()
        finally:
            conn.close()

    def _message_row(self, message_id: int) -> sqlite3.Row:
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
            self.assertIsNotNone(row)
            return row
        finally:
            conn.close()

    def _insert_bot_report(
        self,
        bot_id: str,
        text: str,
        sent_at: str,
        *,
        room_id: str | None = None,
        reply_to_id: int | None = None,
        reply_to_inferred: int | None = None,
        reply_to_suppressed: int | None = None,
        source_room_id: str | None = None,
    ) -> int:
        self.sqlite_exec(
            "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, attachments, room_id, reply_to_id, "
            "reply_to_inferred, reply_to_suppressed, source_room_id) "
            "VALUES (?, 'hubbot', ?, ?, 1, ?, 'peer', NULL, ?, ?, ?, ?, ?)",
            (
                bot_id,
                text,
                sent_at,
                bot_id,
                room_id or f"direct:{bot_id}",
                reply_to_id,
                reply_to_inferred,
                reply_to_suppressed,
                source_room_id,
            ),
        )
        return int(self.sqlite_all("SELECT MAX(id) FROM messages")[0][0])

    def _insert_legacy_woken_schedule(
        self,
        bot_id: str,
        *,
        title: str,
        scheduled_at: str,
        last_wakeup_at: str,
        wakeup_count: int = 1,
        room_id: str | None = None,
        status: str = "pending",
    ) -> int:
        self.sqlite_exec(
            "INSERT INTO bot_schedules (bot_id, theme, title, why, details, scheduled_at, duration_min, status, "
            "deferred_from, defer_reason, task_id, room_id, source, created_by, updated_by, created_at, updated_at, "
            "last_wakeup_at, wakeup_count) "
            "VALUES (?, 'legacy', ?, 'legacy why', '', ?, 60, ?, NULL, '', NULL, ?, 'hubbot', 'hubbot', 'hubbot', ?, ?, ?, ?)",
            (bot_id, title, scheduled_at, status, room_id, scheduled_at, scheduled_at, last_wakeup_at, wakeup_count),
        )
        return int(self.sqlite_all("SELECT MAX(id) FROM bot_schedules")[0][0])

    def _insert_task(self, title: str, status: str) -> int:
        now = _now_iso()
        self.sqlite_exec(
            "INSERT INTO tasks (title, description, status, assignees_json, responded_json, updates_json, room_id, source_message_id, "
            "latest_message_id, latest_update, created_by, auto_created, priority, created_at, updated_at, completed_at) "
            "VALUES (?, '', ?, '[]', '[]', '[]', NULL, NULL, NULL, '', 'dashboard', 0, 'normal', ?, ?, NULL)",
            (title, status, now, now),
        )
        return int(self.sqlite_all("SELECT MAX(id) FROM tasks")[0][0])

    def _sweep(self, now: str, **extra: Any) -> dict[str, Any]:
        status, payload = self.request("POST", "/api/schedules/wakeup-sweep", {"now": now, **extra})
        self.assertEqual(status, 200, payload)
        return payload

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

        # Future, older-than-24h lookback, done, hold, and deferred without a new time must never be checked/woken.
        # (A slot deferred to a later time comes up then: tests/test_carry_on.py.)
        self.create_schedule(online_bot, title="미래 일정", scheduled_at=self._iso(base_dt + timedelta(hours=1)))
        self.create_schedule(online_bot, title="오래된 일정", scheduled_at=self._iso(base_dt - timedelta(hours=30)))
        self.create_schedule(online_bot, title="완료 일정", scheduled_at=due_iso, status="done")
        self.create_schedule(online_bot, title="보류 일정", scheduled_at=due_iso, status="hold")
        self.create_schedule(online_bot, title="이연 일정", scheduled_at=due_iso, status="deferred")
        self.sqlite_exec("UPDATE bot_schedules SET updated_at = ? WHERE status = 'deferred'", (due_iso,))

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

        # A SECOND normal sweep before force must remain authoritatively `already_replied`
        # from the persisted reply pointer (no new wake, no counter mutation).
        status, sw2b = self.request("POST", "/api/schedules/wakeup-sweep", {"now": t_after_cooldown})
        self.assertEqual(status, 200, sw2b)
        self.assertEqual(sw2b["woken"], [])
        self.assertEqual(
            sw2b["skipped"],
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

    def test_replied_but_unmoved_slot_is_woken_again_then_raised_once(self) -> None:
        self.create_peer("CEO", role="human")
        bot_id = self.create_peer("StalledBot")
        # Muting a bot quiets its own messages, not the outage HubBot raises about it.
        self.assertEqual(self.request("PATCH", f"/api/peers/{bot_id}", {"notify_mode": "off"})[0], 200)
        base_dt = datetime(2027, 2, 6, 6, 0, 0, tzinfo=timezone.utc)
        sched = self.create_schedule(
            bot_id, theme="멈춤 감지", title="보고서 쓰기", scheduled_at=self._iso(base_dt),
        )

        def sweep(minutes: int) -> dict:
            status, body = self.request(
                "POST", "/api/schedules/wakeup-sweep", {"now": self._iso(base_dt + timedelta(minutes=minutes))},
            )
            self.assertEqual(status, 200, body)
            return body

        def incidents(state: str) -> list[str]:
            status, body = self.request("GET", f"/api/incidents?state={state}")
            self.assertEqual(status, 200, body)
            return [row["title"] for row in body["incidents"]]

        self.assertEqual(len(sweep(0)["woken"]), 1)
        self.sqlite_exec(
            "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, attachments, room_id, reply_to_id) "
            "VALUES (?, 'hubbot', '알겠습니다', ?, 1, 'StalledBot', 'peer', NULL, ?, NULL)",
            (bot_id, self._iso(base_dt + timedelta(minutes=5)), f"direct:{bot_id}"),
        )
        self.assertEqual(sweep(45)["skipped"][0]["reason"], "already_replied")
        self._poll_messages(bot_id)

        again = sweep(66)
        self.assertEqual([w["wakeup_count"] for w in again["woken"]], [2])
        self.assertIn("일정 상태가 그대로입니다", self._poll_messages(bot_id)[0]["text"])
        self.assertEqual([w["wakeup_count"] for w in sweep(100)["woken"]], [3])

        # Every wake-up is spent: quiet for an hour, then exactly one incident.
        self.assertEqual(sweep(140)["skipped"][0]["reason"], "max_wakeups_reached")
        self.assertEqual(incidents("open"), [])
        sweep(161)
        sweep(170)
        target = f"일정 #{sched['id']} 멈춤"
        self.assertEqual(incidents("open"), [target])
        posts = self.sqlite_all("SELECT COUNT(*) FROM messages WHERE text LIKE '[장애]%'")
        self.assertEqual(posts[0][0], 1)

        # Parking the slot because the bot went offline is not a recovery.
        self.sqlite_exec(
            "UPDATE bot_schedules SET status = 'hold', last_wakeup_skip_reason = 'bot_offline_auto_hold' WHERE id = ?",
            (sched["id"],),
        )
        sweep(171)
        self.assertEqual(incidents("open"), [target])

        # Leaving the hold keeps the old skip reason, and still counts as moving.
        self.sqlite_exec("UPDATE bot_schedules SET status = 'done' WHERE id = ?", (sched["id"],))
        sweep(172)
        self.assertEqual(incidents("open"), [])
        self.assertEqual(incidents("resolved"), [target])

    def test_lost_reply_does_not_block_wakes_and_task_work_postpones_them(self) -> None:
        self.create_peer("CEO", role="human")
        bot_id = self.create_peer("TaskBot")
        base_dt = datetime(2027, 2, 7, 6, 0, 0, tzinfo=timezone.utc)
        sched = self.create_schedule(
            bot_id, theme="진행 신호", title="자료 정리", scheduled_at=self._iso(base_dt),
        )

        def sweep(minutes: int) -> dict:
            status, body = self.request(
                "POST", "/api/schedules/wakeup-sweep", {"now": self._iso(base_dt + timedelta(minutes=minutes))},
            )
            self.assertEqual(status, 200, body)
            return body

        self.assertEqual(len(sweep(0)["woken"]), 1)
        task_id = self.sqlite_all("SELECT task_id FROM bot_schedules WHERE id = ?", (sched["id"],))[0][0]
        self.assertIsNotNone(task_id)
        # A reply pointer whose message is gone counts from the wake-up itself, and
        # work logged on the parent task postpones the next wake-up.
        self.sqlite_exec("UPDATE bot_schedules SET last_wakeup_reply_message_id = 999999 WHERE id = ?", (sched["id"],))
        self.sqlite_exec(
            "UPDATE tasks SET updated_at = ? WHERE id = ?", (self._iso(base_dt + timedelta(minutes=20)), task_id),
        )
        self.assertEqual(sweep(70)["skipped"][0]["reason"], "already_replied")
        self.assertEqual([w["wakeup_count"] for w in sweep(81)["woken"]], [2])

    def _assert_legacy_backfill_neither_order(self, *, reverse: bool) -> None:
        bot_id = self.create_peer("LegacyBackfillBotA" if not reverse else "LegacyBackfillBotB")
        base_dt = datetime(2027, 3, 1, 6, 0, 0, tzinfo=timezone.utc)
        legacy_wake = self._iso(base_dt + timedelta(minutes=5))
        report_at = self._iso(base_dt + timedelta(minutes=6))
        sweep_at = self._iso(base_dt + timedelta(minutes=40))
        first_due = self._iso(base_dt)
        second_due = self._iso(base_dt + timedelta(minutes=1))
        a_due, b_due = (second_due, first_due) if reverse else (first_due, second_due)
        a_id = self._insert_legacy_woken_schedule(bot_id, title="legacy A", scheduled_at=a_due, last_wakeup_at=legacy_wake)
        b_id = self._insert_legacy_woken_schedule(bot_id, title="legacy B", scheduled_at=b_due, last_wakeup_at=legacy_wake)
        first_id, second_id = (b_id, a_id) if reverse else (a_id, b_id)
        self.assertEqual(self._attempt_rows(a_id), [])
        self.assertEqual(self._attempt_rows(b_id), [])

        report_id = self._insert_bot_report(bot_id, "태그 없는 모호한 보고", report_at)
        sweep = self._sweep(sweep_at)
        self.assertEqual([w["schedule_id"] for w in sweep["woken"]], [first_id])
        self.assertEqual(
            sweep["skipped"],
            [{"schedule_id": second_id, "bot_id": bot_id, "reason": "bot_cooldown"}],
        )
        for schedule_id in (a_id, b_id):
            row = self._schedule_row(schedule_id)
            self.assertIsNone(row["last_wakeup_reply_message_id"])
            attempts = self._attempt_rows(schedule_id)
            self.assertGreaterEqual(len(attempts), 1)
            self.assertTrue(any(a["woken_at"] == legacy_wake for a in attempts))
            self.assertTrue(all(a["reply_message_id"] is None for a in attempts))
        self.assertEqual(
            self.sqlite_all("SELECT COUNT(*) FROM bot_schedule_wake_attempts WHERE reply_message_id = ?", (report_id,))[0][0],
            0,
        )

    def test_legacy_backfill_includes_empty_last_wakeup_once_with_null_replied_at(self) -> None:
        bot_id = self.create_peer("LegacyEmptyWakeBot")
        base_dt = datetime(2027, 3, 1, 6, 0, 0, tzinfo=timezone.utc)
        sweep_at = self._iso(base_dt)
        future_due = self._iso(base_dt + timedelta(hours=2))
        iso_wake = self._iso(base_dt - timedelta(minutes=5))
        empty_id = self._insert_legacy_woken_schedule(
            bot_id,
            title="legacy empty wake timestamp",
            scheduled_at=future_due,
            last_wakeup_at="",
        )
        iso_id = self._insert_legacy_woken_schedule(
            bot_id,
            title="legacy iso wake timestamp",
            scheduled_at=future_due,
            last_wakeup_at=iso_wake,
        )
        self.assertEqual(self._attempt_rows(empty_id), [])
        self.assertEqual(self._attempt_rows(iso_id), [])

        first = self._sweep(sweep_at)
        self.assertEqual(first["woken"], [])
        self.assertEqual(first["skipped"], [])
        for schedule_id, expected_wake in ((empty_id, ""), (iso_id, iso_wake)):
            attempts = self._attempt_rows(schedule_id)
            self.assertEqual(len(attempts), 1)
            self.assertEqual(attempts[0]["woken_at"], expected_wake)
            self.assertIsNone(attempts[0]["reply_message_id"])
            self.assertIsNone(attempts[0]["replied_at"])

        repeat = self._sweep(sweep_at)
        self.assertEqual(repeat["woken"], [])
        self.assertEqual(repeat["skipped"], [])
        for schedule_id in (empty_id, iso_id):
            attempts = self._attempt_rows(schedule_id)
            self.assertEqual(len(attempts), 1)
            self.assertIsNone(attempts[0]["replied_at"])

    def test_legacy_backfill_ambiguity_neither_credited_a_then_b(self) -> None:
        self._assert_legacy_backfill_neither_order(reverse=False)

    def test_legacy_backfill_ambiguity_neither_credited_b_then_a(self) -> None:
        self._assert_legacy_backfill_neither_order(reverse=True)

    def test_hold_resume_immutable_ambiguity_blocks_untagged_claim(self) -> None:
        bot_id = self.create_peer("ImmutableAmbiguityBot")
        base_dt = datetime(2027, 3, 2, 6, 0, 0, tzinfo=timezone.utc)
        due_a = self._iso(base_dt)
        due_b = self._iso(base_dt + timedelta(minutes=1))
        t_wake_a = self._iso(base_dt + timedelta(minutes=5))
        t_wake_b = self._iso(base_dt + timedelta(minutes=16))
        t_report = self._iso(base_dt + timedelta(minutes=17))
        t_check = self._iso(base_dt + timedelta(minutes=25))

        sched_a = self.create_schedule(bot_id, title="불변 A", scheduled_at=due_a)
        sched_b = self.create_schedule(bot_id, title="불변 B", scheduled_at=due_b)
        sw1 = self._sweep(t_wake_a)
        self.assertEqual([w["schedule_id"] for w in sw1["woken"]], [sched_a["id"]])
        sw2 = self._sweep(t_wake_b)
        self.assertEqual([w["schedule_id"] for w in sw2["woken"]], [sched_b["id"]])
        report_id = self._insert_bot_report(bot_id, "어느 일정인지 알 수 없는 보고", t_report)

        status, _ = self.request("PATCH", f"/api/schedules/{sched_a['id']}", {"status": "hold"})
        self.assertEqual(status, 200)
        sw3 = self._sweep(t_check)
        self.assertEqual(sw3["woken"], [])
        self.assertEqual(
            sw3["skipped"],
            [{"schedule_id": sched_b["id"], "bot_id": bot_id, "reason": "schedule_cooldown"}],
        )
        row_b = self._schedule_row(sched_b["id"])
        self.assertIsNone(row_b["last_wakeup_reply_message_id"])
        self.assertEqual(
            self.sqlite_all("SELECT COUNT(*) FROM bot_schedule_wake_attempts WHERE reply_message_id = ?", (report_id,))[0][0],
            0,
        )

    def test_consumed_reply_survives_rearm_hold_and_resume_without_rearm(self) -> None:
        bot_id = self.create_peer("ConsumedReplyBot")
        base_dt = datetime(2027, 3, 3, 6, 0, 0, tzinfo=timezone.utc)
        due_b = self._iso(base_dt)
        t_wake_b = self._iso(base_dt + timedelta(minutes=5))
        t_report = self._iso(base_dt + timedelta(minutes=6))
        t_claim = self._iso(base_dt + timedelta(minutes=10))
        sched_b = self.create_schedule(bot_id, title="소비된 응답 B", scheduled_at=due_b)
        sw1 = self._sweep(t_wake_b)
        self.assertEqual([w["schedule_id"] for w in sw1["woken"]], [sched_b["id"]])
        report_id = self._insert_bot_report(bot_id, "B의 단일 깨우기에 대한 보고", t_report)
        sw2 = self._sweep(t_claim)
        self.assertEqual(
            sw2["skipped"],
            [{"schedule_id": sched_b["id"], "bot_id": bot_id, "reason": "already_replied"}],
        )
        self.assertEqual(self._schedule_row(sched_b["id"])["last_wakeup_reply_message_id"], report_id)
        self.assertEqual(self._attempt_rows(sched_b["id"])[-1]["reply_message_id"], report_id)
        self.assertIsNotNone(self._attempt_rows(sched_b["id"])[-1]["replied_at"])

        rearm_at = self._iso(base_dt + timedelta(minutes=20))
        status, payload = self.request(
            "PATCH",
            f"/api/schedules/{sched_b['id']}",
            {"status": "pending", "scheduled_at": rearm_at, "re_arm": True},
        )
        self.assertEqual(status, 200, payload)
        row_b = self._schedule_row(sched_b["id"])
        self.assertEqual(row_b["wakeup_count"], 0)
        self.assertIsNone(row_b["last_wakeup_at"])
        self.assertIsNone(row_b["last_wakeup_reply_message_id"])
        self.assertEqual(self._attempt_rows(sched_b["id"])[-1]["reply_message_id"], report_id)
        status, _ = self.request("PATCH", f"/api/schedules/{sched_b['id']}", {"status": "hold"})
        self.assertEqual(status, 200)

        # A is a legacy resume candidate whose immutable attempt is backfilled only at
        # the next sweep; even then, message 103-like report_id is permanently claimed.
        legacy_wake_a = self._iso(base_dt + timedelta(minutes=4))
        due_a = self._iso(base_dt + timedelta(minutes=2))
        sched_a_id = self._insert_legacy_woken_schedule(
            bot_id,
            title="재개 A",
            scheduled_at=due_a,
            last_wakeup_at=legacy_wake_a,
            status="hold",
        )
        status, _ = self.request("PATCH", f"/api/schedules/{sched_a_id}", {"status": "pending"})
        self.assertEqual(status, 200)
        t_resume = self._iso(base_dt + timedelta(minutes=45))
        sw3 = self._sweep(t_resume)
        self.assertIn(sched_a_id, [w["schedule_id"] for w in sw3["woken"]])
        row_a = self._schedule_row(sched_a_id)
        self.assertIsNone(row_a["last_wakeup_reply_message_id"])
        self.assertEqual(
            self.sqlite_all("SELECT COUNT(*) FROM bot_schedule_wake_attempts WHERE reply_message_id = ?", (report_id,))[0][0],
            1,
        )

    def _assert_replied_at_counterexample_order(self, *, reverse: bool) -> None:
        bot_id = self.create_peer("CutoffBotBA" if reverse else "CutoffBotAB")
        base_dt = datetime(2027, 3, 4, 0, 0, 0, tzinfo=timezone.utc)
        first_due = self._iso(base_dt)
        second_due = self._iso(base_dt + timedelta(minutes=1))
        a_due, b_due = (second_due, first_due) if reverse else (first_due, second_due)
        wake_a = self._iso(base_dt + timedelta(minutes=5))
        wake_b = self._iso(base_dt + timedelta(minutes=6))
        tagged_at = self._iso(base_dt + timedelta(minutes=6, seconds=30))
        untagged_at = self._iso(base_dt + timedelta(minutes=7))
        first_sweep_at = self._iso(base_dt + timedelta(minutes=8))
        claim_sweep_at = self._iso(base_dt + timedelta(minutes=9))
        repeat_sweep_at = self._iso(base_dt + timedelta(minutes=10))

        a_id = self._insert_legacy_woken_schedule(bot_id, title="cutoff A", scheduled_at=a_due, last_wakeup_at=wake_a)
        b_id = self._insert_legacy_woken_schedule(bot_id, title="cutoff B", scheduled_at=b_due, last_wakeup_at=wake_b)
        tagged_id = self._insert_bot_report(bot_id, f"태그된 진행 보고 (#{a_id})", tagged_at)
        untagged_id = self._insert_bot_report(bot_id, "태그 없는 모호한 후속 보고", untagged_at)

        status, _ = self.request("PATCH", f"/api/schedules/{a_id}", {"status": "hold"})
        self.assertEqual(status, 200)
        first = self._sweep(first_sweep_at)
        self.assertEqual(first["woken"], [])
        self.assertEqual(
            first["skipped"],
            [{"schedule_id": b_id, "bot_id": bot_id, "reason": "schedule_cooldown"}],
        )
        self.assertIsNone(self._schedule_row(a_id)["last_wakeup_reply_message_id"])
        self.assertIsNone(self._schedule_row(b_id)["last_wakeup_reply_message_id"])

        status, _ = self.request("PATCH", f"/api/schedules/{a_id}", {"status": "pending"})
        self.assertEqual(status, 200)
        claim = self._sweep(claim_sweep_at)
        self.assertEqual(claim["woken"], [])
        claim_by_id = {entry["schedule_id"]: entry["reason"] for entry in claim["skipped"]}
        self.assertEqual(claim_by_id, {a_id: "already_replied", b_id: "schedule_cooldown"})
        self.assertEqual(self._schedule_row(a_id)["last_wakeup_reply_message_id"], tagged_id)
        self.assertIsNone(self._schedule_row(b_id)["last_wakeup_reply_message_id"])

        repeat = self._sweep(repeat_sweep_at)
        self.assertEqual(repeat["woken"], [])
        repeat_by_id = {entry["schedule_id"]: entry["reason"] for entry in repeat["skipped"]}
        self.assertEqual(repeat_by_id, {a_id: "already_replied", b_id: "schedule_cooldown"})
        self.assertIsNone(self._schedule_row(b_id)["last_wakeup_reply_message_id"])
        self.assertEqual(
            self.sqlite_all("SELECT COUNT(*) FROM bot_schedule_wake_attempts WHERE reply_message_id = ?", (tagged_id,))[0][0],
            1,
        )
        self.assertEqual(
            self.sqlite_all("SELECT COUNT(*) FROM bot_schedule_wake_attempts WHERE reply_message_id = ?", (untagged_id,))[0][0],
            0,
        )

    def test_replied_at_counterexample_a_then_b_repeat_sweep(self) -> None:
        self._assert_replied_at_counterexample_order(reverse=False)

    def test_replied_at_counterexample_b_then_a_repeat_sweep(self) -> None:
        self._assert_replied_at_counterexample_order(reverse=True)

    def test_real_post_messages_tag_and_inferred_parent_are_isolated(self) -> None:
        bot_a = self.create_peer("RealPostTagA")
        bot_b = self.create_peer("RealPostInferB")
        now = datetime.now(timezone.utc)
        due = self._iso(now - timedelta(minutes=2))
        wake_now = self._iso(now - timedelta(seconds=2))
        sched_a = self.create_schedule(bot_a, title="실제 POST 태그 A", scheduled_at=due)
        sched_b = self.create_schedule(bot_b, title="실제 POST 추론 B", scheduled_at=due)
        sw1 = self._sweep(wake_now)
        self.assertEqual({w["schedule_id"] for w in sw1["woken"]}, {sched_a["id"], sched_b["id"]})
        wake_a_id = self._schedule_row(sched_a["id"])["last_wakeup_message_id"]
        wake_b_id = self._schedule_row(sched_b["id"])["last_wakeup_message_id"]
        self.assertIsNotNone(wake_a_id)
        self.assertIsNotNone(wake_b_id)

        status, post_a = self.request(
            "POST",
            "/api/messages",
            {"from_id": bot_a, "to_id": "hubbot", "text": f"A 일정 완료 보고 (#{sched_a['id']})"},
        )
        self.assertEqual(status, 201, post_a)
        self.assertEqual(post_a.get("accepted_as"), "bot_report")
        status, post_b = self.request(
            "POST",
            "/api/messages",
            {"from_id": bot_b, "to_id": "hubbot", "text": "B 일정 완료 보고"},
        )
        self.assertEqual(status, 201, post_b)
        self.assertEqual(post_b.get("accepted_as"), "bot_report")

        msg_a = self._message_row(int(post_a["id"]))
        msg_b = self._message_row(int(post_b["id"]))
        self.assertEqual(msg_a["reply_to_id"], wake_a_id)
        self.assertEqual(msg_a["reply_to_inferred"], 1)
        self.assertEqual(msg_b["reply_to_id"], wake_b_id)
        self.assertEqual(msg_b["reply_to_inferred"], 1)

        after = self._iso(datetime.now(timezone.utc) + timedelta(minutes=31))
        sw2 = self._sweep(after)
        self.assertEqual(sw2["woken"], [])
        by_id = {entry["schedule_id"]: entry["reason"] for entry in sw2["skipped"]}
        self.assertEqual(by_id.get(sched_a["id"]), "already_replied")
        self.assertEqual(by_id.get(sched_b["id"]), "already_replied")
        self.assertEqual(self._schedule_row(sched_a["id"])["last_wakeup_reply_message_id"], int(post_a["id"]))
        self.assertEqual(self._schedule_row(sched_b["id"])["last_wakeup_reply_message_id"], int(post_b["id"]))

    def test_real_post_messages_source_room_and_suppressed_reply_provenance(self) -> None:
        bot_id = self.create_peer("ProvenanceBot")
        status, payload = self.request(
            "POST",
            "/api/messages",
            {
                "from_id": bot_id,
                "to_id": "hubbot",
                "text": "선행 outreach가 없는 능동 보고",
                "room_id": "task:99",
                "reply_to_id": 999999,
            },
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload.get("accepted_as"), "bot_proactive_report")
        row = self._message_row(int(payload["id"]))
        self.assertEqual(row["room_id"], f"direct:{bot_id}")
        self.assertEqual(row["source_room_id"], "task:99")
        self.assertIsNone(row["reply_to_id"])
        self.assertEqual(row["reply_to_inferred"], 0)
        self.assertEqual(row["reply_to_suppressed"], 1)

    def test_real_post_reply_fallback_preserves_requested_room_id(self) -> None:
        for case in ("omitted", "whitespace", "explicit"):
            with self.subTest(case=case):
                bot_id = self.create_peer(f"FallbackRoom{case}")
                now = datetime.now(timezone.utc)
                due = self._iso(now - timedelta(minutes=2))
                wake_now = self._iso(now - timedelta(seconds=2))
                sched = self.create_schedule(bot_id, title=f"reply fallback room {case}", scheduled_at=due)
                sw1 = self._sweep(wake_now)
                self.assertEqual([w["schedule_id"] for w in sw1["woken"]], [sched["id"]])
                wake_id = self._schedule_row(sched["id"])["last_wakeup_message_id"]
                self.assertIsNotNone(wake_id)

                body: dict[str, Any] = {
                    "from_id": bot_id,
                    "text": f"reply fallback provenance {case}",
                    "reply_to_id": wake_id,
                }
                if case == "whitespace":
                    body["room_id"] = "   "
                elif case == "explicit":
                    body["room_id"] = f"direct:{bot_id}"
                status, payload = self.request("POST", "/api/messages", body)
                self.assertEqual(status, 201, payload)
                self.assertEqual(payload.get("accepted_as"), "bot_report")
                row = self._message_row(int(payload["id"]))
                self.assertEqual(row["room_id"], f"direct:{bot_id}")
                self.assertEqual(row["reply_to_id"], wake_id)
                if case == "explicit":
                    self.assertEqual(row["source_room_id"], f"direct:{bot_id}")
                else:
                    self.assertIsNone(row["source_room_id"])

    def test_real_post_single_bot_inferred_parent_claims_tagged_a_not_b(self) -> None:
        bot_id = self.create_peer("SingleBotInferredParent")
        start = datetime.now(timezone.utc)
        due_a = self._iso(start - timedelta(minutes=13))
        due_b = self._iso(start - timedelta(minutes=2))
        wake_a_at = self._iso(start - timedelta(minutes=12))
        wake_b_at = self._iso(start - timedelta(minutes=1))
        sched_a = self.create_schedule(bot_id, title="single bot tagged A", scheduled_at=due_a)
        sched_b = self.create_schedule(bot_id, title="single bot inferred B", scheduled_at=due_b)

        sw_a = self._sweep(wake_a_at)
        self.assertEqual([w["schedule_id"] for w in sw_a["woken"]], [sched_a["id"]])
        sw_b = self._sweep(wake_b_at)
        self.assertEqual([w["schedule_id"] for w in sw_b["woken"]], [sched_b["id"]])
        wake_a_id = self._schedule_row(sched_a["id"])["last_wakeup_message_id"]
        wake_b_id = self._schedule_row(sched_b["id"])["last_wakeup_message_id"]
        self.assertIsNotNone(wake_a_id)
        self.assertIsNotNone(wake_b_id)
        self.assertNotEqual(wake_a_id, wake_b_id)

        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": "hubbot", "text": f"A 일정만 완료 보고 (#{sched_a['id']})"},
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload.get("accepted_as"), "bot_report")
        report_id = int(payload["id"])
        report = self._message_row(report_id)
        self.assertEqual(report["reply_to_id"], wake_b_id)
        self.assertEqual(report["reply_to_inferred"], 1)
        self.assertEqual(report["reply_to_suppressed"], 0)

        check_at = self._iso(start + timedelta(minutes=10))
        sw2 = self._sweep(check_at)
        self.assertEqual(sw2["woken"], [])
        by_id = {entry["schedule_id"]: entry["reason"] for entry in sw2["skipped"]}
        self.assertEqual(by_id.get(sched_a["id"]), "already_replied")
        self.assertEqual(by_id.get(sched_b["id"]), "schedule_cooldown")
        self.assertEqual(self._schedule_row(sched_a["id"])["last_wakeup_reply_message_id"], report_id)
        self.assertIsNone(self._schedule_row(sched_b["id"])["last_wakeup_reply_message_id"])
        self.assertEqual(
            self.sqlite_all(
                "SELECT COUNT(*) FROM bot_schedule_wake_attempts WHERE schedule_id = ? AND reply_message_id = ?",
                (sched_b["id"], report_id),
            )[0][0],
            0,
        )

    def test_real_post_source_room_mismatch_does_not_claim_schedule(self) -> None:
        bot_id = self.create_peer("SourceRoomMismatchBot")
        now = datetime.now(timezone.utc)
        due = self._iso(now - timedelta(minutes=2))
        wake_now = self._iso(now - timedelta(seconds=2))
        sched = self.create_schedule(bot_id, title="source room mismatch", scheduled_at=due)
        sw1 = self._sweep(wake_now)
        self.assertEqual([w["schedule_id"] for w in sw1["woken"]], [sched["id"]])
        wake_id = self._schedule_row(sched["id"])["last_wakeup_message_id"]
        self.assertIsNotNone(wake_id)

        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": "hubbot", "text": "다른 방에서 시작된 태그 없는 보고", "room_id": "task:99"},
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload.get("accepted_as"), "bot_report")
        report = self._message_row(int(payload["id"]))
        self.assertEqual(report["room_id"], f"direct:{bot_id}")
        self.assertEqual(report["source_room_id"], "task:99")
        self.assertEqual(report["reply_to_id"], wake_id)
        self.assertEqual(report["reply_to_inferred"], 1)

        check_at = self._iso(datetime.now(timezone.utc) + timedelta(minutes=5))
        sw2 = self._sweep(check_at)
        self.assertEqual(sw2["woken"], [])
        by_id = {entry["schedule_id"]: entry["reason"] for entry in sw2["skipped"]}
        self.assertEqual(by_id.get(sched["id"]), "schedule_cooldown")
        self.assertNotEqual(by_id.get(sched["id"]), "already_replied")
        self.assertIsNone(self._schedule_row(sched["id"])["last_wakeup_reply_message_id"])

    def test_real_post_suppressed_reply_does_not_claim_schedule(self) -> None:
        bot_id = self.create_peer("SuppressedReplyBot")
        now = datetime.now(timezone.utc)
        due = self._iso(now - timedelta(minutes=10))
        legacy_wake = self._iso(now - timedelta(minutes=5))
        sched_id = self._insert_legacy_woken_schedule(
            bot_id,
            title="suppressed proactive reply",
            scheduled_at=due,
            last_wakeup_at=legacy_wake,
        )

        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": "hubbot", "text": "능동 보고라 부모 인용을 버림", "reply_to_id": 999999},
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload.get("accepted_as"), "bot_proactive_report")
        report = self._message_row(int(payload["id"]))
        self.assertIsNone(report["reply_to_id"])
        self.assertEqual(report["reply_to_inferred"], 0)
        self.assertEqual(report["reply_to_suppressed"], 1)

        check_at = self._iso(datetime.now(timezone.utc) + timedelta(minutes=1))
        sw = self._sweep(check_at)
        self.assertEqual(sw["woken"], [])
        by_id = {entry["schedule_id"]: entry["reason"] for entry in sw["skipped"]}
        self.assertEqual(by_id.get(sched_id), "schedule_cooldown")
        self.assertNotEqual(by_id.get(sched_id), "already_replied")
        self.assertIsNone(self._schedule_row(sched_id)["last_wakeup_reply_message_id"])
        self.assertIsNone(self._attempt_rows(sched_id)[-1]["reply_message_id"])

    def test_real_post_exact_quote_correlates_after_real_intake(self) -> None:
        bot_id = self.create_peer("RealPostExactQuoteBot")
        now = datetime.now(timezone.utc)
        due = self._iso(now - timedelta(minutes=2))
        wake_now = self._iso(now - timedelta(seconds=2))
        sched = self.create_schedule(bot_id, title="실제 인용 상관관계", scheduled_at=due)
        sw1 = self._sweep(wake_now)
        self.assertEqual([w["schedule_id"] for w in sw1["woken"]], [sched["id"]])
        wake_id = self._schedule_row(sched["id"])["last_wakeup_message_id"]
        self.assertIsNotNone(wake_id)

        status, payload = self.request(
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": "hubbot", "text": "정확한 부모 인용 완료 보고", "reply_to_id": wake_id},
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload.get("accepted_as"), "bot_report")
        report_id = int(payload["id"])
        report = self._message_row(report_id)
        self.assertEqual(report["reply_to_id"], wake_id)
        self.assertEqual(report["reply_to_inferred"], 0)
        self.assertEqual(report["reply_to_suppressed"], 0)

        check_at = self._iso(datetime.now(timezone.utc) + timedelta(minutes=5))
        sw2 = self._sweep(check_at)
        self.assertEqual(sw2["woken"], [])
        self.assertEqual(
            sw2["skipped"],
            [{"schedule_id": sched["id"], "bot_id": bot_id, "reason": "already_replied"}],
        )
        self.assertEqual(self._schedule_row(sched["id"])["last_wakeup_reply_message_id"], report_id)
        self.assertEqual(self._attempt_rows(sched["id"])[-1]["reply_message_id"], report_id)

    def test_real_post_bot_to_human_tagged_and_quoted_messages_do_not_correlate(self) -> None:
        bot_id = self.create_peer("BotToHumanIsolationBot")
        human_id = self.create_peer("IsolationHuman", "human")
        now = datetime.now(timezone.utc)
        due = self._iso(now - timedelta(minutes=2))
        wake_now = self._iso(now - timedelta(seconds=2))
        sched = self.create_schedule(bot_id, title="사람에게만 보고", scheduled_at=due)
        sw1 = self._sweep(wake_now)
        self.assertEqual([w["schedule_id"] for w in sw1["woken"]], [sched["id"]])
        wake_id = self._schedule_row(sched["id"])["last_wakeup_message_id"]
        self.assertIsNotNone(wake_id)

        for body in (
            {"from_id": bot_id, "to_id": human_id, "text": f"사람에게 보낸 태그 보고 (#{sched['id']})"},
            {"from_id": bot_id, "to_id": human_id, "text": "사람에게 보낸 인용 보고", "reply_to_id": wake_id},
        ):
            status, payload = self.request("POST", "/api/messages", body)
            self.assertEqual(status, 201, payload)

        after = self._iso(datetime.now(timezone.utc) + timedelta(minutes=31))
        sw2 = self._sweep(after)
        self.assertEqual([w["schedule_id"] for w in sw2["woken"]], [sched["id"]])
        row = self._schedule_row(sched["id"])
        self.assertIsNone(row["last_wakeup_reply_message_id"])
        self.assertEqual(row["wakeup_count"], 2)

    def test_rejected_prefix_pagination_and_exact_quote_beats_earlier_weak_match(self) -> None:
        bot_id = self.create_peer("PagedCorrelationBot")
        base_dt = datetime(2027, 4, 2, 6, 0, 0, tzinfo=timezone.utc)
        due = self._iso(base_dt)
        t_wake = self._iso(base_dt + timedelta(minutes=5))
        sched = self.create_schedule(bot_id, title="페이지네이션 상관관계", scheduled_at=due)
        other = self.create_schedule(bot_id, title="다른 일정 태그", scheduled_at=self._iso(base_dt + timedelta(days=1)))
        sw1 = self._sweep(t_wake)
        self.assertEqual([w["schedule_id"] for w in sw1["woken"]], [sched["id"]])
        wake_id = self._schedule_row(sched["id"])["last_wakeup_message_id"]
        self.assertIsNotNone(wake_id)

        weak_id = self._insert_bot_report(bot_id, "이른 약한 fallback 후보", self._iso(base_dt + timedelta(minutes=6)))
        for idx in range(60):
            self._insert_bot_report(
                bot_id,
                f"다른 일정을 가리키는 거절 prefix {idx:02d} (#{other['id']})",
                self._iso(base_dt + timedelta(minutes=7, seconds=idx)),
                reply_to_id=wake_id,
                reply_to_inferred=0,
                reply_to_suppressed=0,
            )
        exact_id = self._insert_bot_report(
            bot_id,
            "정확한 부모 인용 완료 보고",
            self._iso(base_dt + timedelta(minutes=9)),
            reply_to_id=wake_id,
            reply_to_inferred=0,
            reply_to_suppressed=0,
        )
        self.assertLess(weak_id, exact_id)

        sw2 = self._sweep(self._iso(base_dt + timedelta(minutes=40)))
        self.assertEqual(
            sw2["skipped"],
            [{"schedule_id": sched["id"], "bot_id": bot_id, "reason": "already_replied"}],
        )
        self.assertEqual(self._schedule_row(sched["id"])["last_wakeup_reply_message_id"], exact_id)
        self.assertEqual(self._attempt_rows(sched["id"])[-1]["reply_message_id"], exact_id)

    def test_parent_done_guard_precedes_offline_busy_and_force_bypasses(self) -> None:
        # Past relative to the real clock: the done cascade only closes due slots.
        base_dt = datetime(2026, 4, 3, 6, 0, 0, tzinfo=timezone.utc)
        due = self._iso(base_dt)
        sweep_at = self._iso(base_dt + timedelta(minutes=5))
        online_bot = self.create_peer("ParentDoneOnline")
        offline_bot = self.create_peer("ParentDoneOffline")
        busy_bot = self.create_peer("ParentDoneBusy")
        self.sqlite_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (offline_bot,))
        self.sqlite_exec(
            "UPDATE peers SET activity = 'working', activity_detail = 'busy', activity_updated_at = ? WHERE id = ?",
            (sweep_at, busy_bot),
        )
        done_task = self._insert_task("finished parent", "queued")
        cancelled_task = self._insert_task("legacy cancelled parent", "cancelled")
        sched_online = self.create_schedule(online_bot, title="online done parent", scheduled_at=due, task_id=done_task)
        sched_offline = self.create_schedule(offline_bot, title="offline done parent", scheduled_at=due, task_id=done_task)
        sched_busy = self.create_schedule(busy_bot, title="busy cancelled parent", scheduled_at=due, task_id=cancelled_task)

        status, patched = self.request("PATCH", f"/api/tasks/{done_task}", {"status": "done"})
        self.assertEqual(status, 200, patched)
        for sched in (sched_online, sched_offline):
            self.assertEqual(self._schedule_row(sched["id"])["status"], "done")

        # Re-open the cascaded rows directly as legacy inconsistent rows so the
        # defensive parent_done guard ordering remains testable under the SSOT cascade.
        self.sqlite_exec(
            "UPDATE bot_schedules SET status = 'pending' WHERE id IN (?, ?)",
            (sched_online["id"], sched_offline["id"]),
        )

        # The parent guard now AUTO-CLOSES stale pending slots instead of skipping
        # them pending forever, and still fires before the offline/busy checks.
        sweep = self._sweep(sweep_at)
        self.assertEqual(sweep["woken"], [])
        by_id = {entry["schedule_id"]: entry["reason"] for entry in sweep["skipped"]}
        self.assertEqual(by_id[sched_online["id"]], "parent_done_auto_closed")
        self.assertEqual(by_id[sched_offline["id"]], "parent_done_auto_closed")
        self.assertEqual(by_id[sched_busy["id"]], "parent_done_auto_closed")
        for sched in (sched_online, sched_offline, sched_busy):
            row = self._schedule_row(sched["id"])
            self.assertEqual(row["status"], "done")
            self.assertEqual(row["last_wakeup_skip_reason"], "parent_done_auto_closed")
            self.assertGreaterEqual(row["version"], 2)

        # A re-opened stale row still wakes under force (guard bypass), and an
        # idempotent re-PATCH of the already-done task closes it again.
        self.sqlite_exec("UPDATE bot_schedules SET status = 'pending' WHERE id = ?", (sched_online["id"],))
        forced = self._sweep(sweep_at, force=True, bot_id=online_bot)
        self.assertEqual([w["schedule_id"] for w in forced["woken"]], [sched_online["id"]])
        row = self._schedule_row(sched_online["id"])
        self.assertEqual(row["wakeup_count"], 1)
        self.assertIsNone(row["last_wakeup_skip_reason"])

        status, repatched = self.request("PATCH", f"/api/tasks/{done_task}", {"status": "done"})
        self.assertEqual(status, 200, repatched)
        self.assertEqual(self._schedule_row(sched_online["id"])["status"], "done")

    def test_skip_persistence_force_vs_normal_and_send_failed_after_success(self) -> None:
        base_dt = datetime(2027, 4, 4, 6, 0, 0, tzinfo=timezone.utc)
        due = self._iso(base_dt)
        sweep_at = self._iso(base_dt + timedelta(minutes=5))
        offline_bot = self.create_peer("SkipPersistOffline")
        self.sqlite_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (offline_bot,))
        offline_sched = self.create_schedule(offline_bot, title="offline skip persistence", scheduled_at=due)

        forced = self._sweep(sweep_at, force=True, bot_id=offline_bot)
        self.assertEqual(forced["skipped"], [{"schedule_id": offline_sched["id"], "bot_id": offline_bot, "reason": "bot_offline"}])
        row = self._schedule_row(offline_sched["id"])
        self.assertIsNone(row["last_wakeup_skip_reason"])
        self.assertIsNone(row["last_wakeup_skip_at"])

        normal = self._sweep(sweep_at, bot_id=offline_bot)
        self.assertEqual(normal["skipped"], [{"schedule_id": offline_sched["id"], "bot_id": offline_bot, "reason": "bot_offline"}])
        row = self._schedule_row(offline_sched["id"])
        self.assertEqual(row["last_wakeup_skip_reason"], "bot_offline")
        self.assertEqual(row["last_wakeup_skip_at"], sweep_at)
        self.assertIsNone(row["last_wakeup_at"])
        self.assertEqual(row["wakeup_count"], 0)

        send_bot = self.create_peer("SendFailureBot")
        send_sched = self.create_schedule(send_bot, title="send failure persistence", scheduled_at=due)
        first = self._sweep(sweep_at, bot_id=send_bot)
        self.assertEqual([w["schedule_id"] for w in first["woken"]], [send_sched["id"]])
        self.sqlite_exec("UPDATE peers SET muted = 1 WHERE id = ?", (send_bot,))
        later = self._iso(base_dt + timedelta(minutes=40))
        second = self._sweep(later, bot_id=send_bot)
        self.assertEqual(len(second["skipped"]), 1)
        self.assertEqual(second["skipped"][0]["schedule_id"], send_sched["id"])
        self.assertTrue(second["skipped"][0]["reason"].startswith("send_failed:"), second["skipped"])
        row = self._schedule_row(send_sched["id"])
        self.assertTrue(str(row["last_wakeup_skip_reason"]).startswith("send_failed:"))
        self.assertEqual(row["last_wakeup_skip_at"], later)
        self.assertEqual(row["last_wakeup_at"], sweep_at)
        self.assertEqual(row["wakeup_count"], 1)

    def test_already_replied_is_checked_before_max_wakeups_reached(self) -> None:
        bot_id = self.create_peer("AlreadyBeforeMaxBot")
        base_dt = datetime(2027, 4, 5, 6, 0, 0, tzinfo=timezone.utc)
        due = self._iso(base_dt)
        last_wake = self._iso(base_dt + timedelta(minutes=5))
        sched_id = self._insert_legacy_woken_schedule(
            bot_id,
            title="max-count replied schedule",
            scheduled_at=due,
            last_wakeup_at=last_wake,
            wakeup_count=3,
        )
        report_id = self._insert_bot_report(bot_id, "최대 횟수 전에 도착한 완료 보고", self._iso(base_dt + timedelta(minutes=6)))
        sweep = self._sweep(self._iso(base_dt + timedelta(minutes=40)))
        self.assertEqual(sweep["woken"], [])
        self.assertEqual(sweep["skipped"], [{"schedule_id": sched_id, "bot_id": bot_id, "reason": "already_replied"}])
        row = self._schedule_row(sched_id)
        self.assertEqual(row["last_wakeup_reply_message_id"], report_id)
        self.assertEqual(row["wakeup_count"], 3)
        self.assertEqual(row["last_wakeup_at"], last_wake)

    def test_re_arm_validation_matrix_patch_post_id_natural_key_and_fresh_insert(self) -> None:
        bot_id = self.create_peer("RearmMatrixBot")
        sched = self.create_schedule(bot_id, title="re-arm matrix", scheduled_at=T1)

        def seed_wake_metadata() -> None:
            self.sqlite_exec(
                "UPDATE bot_schedules SET wakeup_count = 2, last_wakeup_at = ?, last_wakeup_message_id = 111, "
                "last_wakeup_reply_message_id = 222, last_wakeup_skip_reason = 'schedule_cooldown', last_wakeup_skip_at = ? WHERE id = ?",
                (T1_NORMALIZED, T1_NORMALIZED, sched["id"]),
            )

        def assert_metadata_preserved() -> None:
            row = self._schedule_row(sched["id"])
            self.assertEqual(row["wakeup_count"], 2)
            self.assertEqual(row["last_wakeup_at"], T1_NORMALIZED)
            self.assertEqual(row["last_wakeup_message_id"], 111)
            self.assertEqual(row["last_wakeup_reply_message_id"], 222)

        def assert_metadata_reset() -> None:
            row = self._schedule_row(sched["id"])
            self.assertEqual(row["wakeup_count"], 0)
            self.assertIsNone(row["last_wakeup_at"])
            self.assertIsNone(row["last_wakeup_message_id"])
            self.assertIsNone(row["last_wakeup_reply_message_id"])
            self.assertIsNone(row["last_wakeup_skip_reason"])
            self.assertIsNone(row["last_wakeup_skip_at"])

        seed_wake_metadata()
        status, payload = self.request("PATCH", f"/api/schedules/{sched['id']}", {"re_arm": "yes"})
        self.assertEqual(status, 400, payload)
        self.assertIn("re_arm must be a boolean", str(payload))
        assert_metadata_preserved()

        status, payload = self.request("PATCH", f"/api/schedules/{sched['id']}", {"status": "hold", "re_arm": True})
        self.assertEqual(status, 400, payload)
        self.assertIn("re_arm requires status='pending'", str(payload))
        assert_metadata_preserved()

        status, payload = self.request("PATCH", f"/api/schedules/{sched['id']}", {"re_arm": False, "details": "false preserves"})
        self.assertEqual(status, 200, payload)
        assert_metadata_preserved()

        status, payload = self.request("PATCH", f"/api/schedules/{sched['id']}", {"status": "pending", "re_arm": True})
        self.assertEqual(status, 200, payload)
        assert_metadata_reset()

        seed_wake_metadata()
        status, payload = self.request("POST", "/api/schedules", {"id": sched["id"], "re_arm": 1})
        self.assertEqual(status, 400, payload)
        assert_metadata_preserved()
        status, payload = self.request("POST", "/api/schedules", {"id": sched["id"], "status": "pending", "re_arm": True})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["schedule"]["id"], sched["id"])
        assert_metadata_reset()

        seed_wake_metadata()
        natural_body = self.schedule_body(
            bot_id,
            theme=sched["theme"],
            title=sched["title"],
            why=sched["why"],
            scheduled_at=sched["scheduled_at"],
            status="pending",
            re_arm=True,
        )
        status, payload = self.request("POST", "/api/schedules", natural_body)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["schedule"]["id"], sched["id"])
        assert_metadata_reset()

        seed_wake_metadata()
        invalid_natural = dict(natural_body)
        invalid_natural["status"] = "deferred"
        invalid_natural["re_arm"] = True
        status, payload = self.request("POST", "/api/schedules", invalid_natural)
        self.assertEqual(status, 400, payload)
        assert_metadata_preserved()

        fresh = self.schedule_body(bot_id, title="fresh re-arm insert", scheduled_at=T2, re_arm=True)
        status, payload = self.request("POST", "/api/schedules", fresh)
        self.assertEqual(status, 201, payload)
        self.assertNotEqual(payload["schedule"]["id"], sched["id"])

        invalid_fresh = self.schedule_body(bot_id, title="invalid fresh re-arm", scheduled_at=T3, status="deferred", re_arm=True)
        status, payload = self.request("POST", "/api/schedules", invalid_fresh)
        self.assertEqual(status, 400, payload)
        self.assertEqual(
            self.sqlite_all("SELECT COUNT(*) FROM bot_schedules WHERE title = 'invalid fresh re-arm'")[0][0],
            0,
        )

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
