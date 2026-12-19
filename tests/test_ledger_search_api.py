"""Offline end-to-end tests for the unified ledger search API (Track A).

Covers `GET /api/ledger/search` (scope/ids/q/bot_id/compact projections and
bearer-token auth) plus the additive `q`/`ids` filters on the existing
`GET /api/tasks`, `GET /api/schedules`, and `GET /api/shared-states`
endpoints. Everything runs against a real local Bun broker subprocess with an
isolated temporary database; no external network access is used.
"""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-ledger-search-token"

T1 = "2027-04-01T06:00:00Z"
T2 = "2027-04-01T07:00:00Z"
T3 = "2027-04-01T08:00:00Z"

COMPACT_SCHEDULE_KEYS = {
    "id",
    "bot_id",
    "bot_alias",
    "theme",
    "title",
    "status",
    "scheduled_at",
    "task_id",
    "details_preview",
}
COMPACT_TASK_KEYS = {
    "id",
    "title",
    "status",
    "assignee_ids",
    "auto_created",
    "room_id",
    "updated_at",
    "description_preview",
}
COMPACT_SHARED_STATE_KEYS = {
    "id",
    "bot_id",
    "bot_alias",
    "topic",
    "status",
    "needs_ceo_decision",
    "updated_at",
    "summary_preview",
    "next_action_preview",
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


class LedgerSearchTestCase(unittest.TestCase):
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
            with urllib.request.urlopen(req, timeout=15) as resp:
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

    def create_peer(self, alias: str, role: str = "bot") -> str:
        status, payload = self.request(
            "POST",
            "/api/peers",
            {"alias": alias, "kind": "peer", "role": role, "summary": f"{alias} test peer"},
        )
        self.assertEqual(status, 201, payload)
        peer_id = str(payload["id"])
        self.sqlite_exec("UPDATE peers SET status = 'online' WHERE id = ?", (peer_id,))
        return peer_id

    def schedule_body(self, bot_id: str, **overrides: Any) -> dict[str, Any]:
        body: dict[str, Any] = {
            "bot_id": bot_id,
            "theme": "레저 탐색",
            "title": "기본 일정",
            "why": "탐색 목표를 달성해야 함",
            "details": "기본 상세 내용",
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

    def insert_task(
        self,
        title: str,
        *,
        description: str = "",
        status: str = "queued",
        assignees: list[str] | None = None,
        room_id: str | None = None,
        auto_created: int = 0,
    ) -> int:
        now = _now_iso()
        self.sqlite_exec(
            "INSERT INTO tasks (title, description, status, assignees_json, responded_json, updates_json, room_id, source_message_id, "
            "latest_message_id, latest_update, created_by, auto_created, priority, created_at, updated_at, completed_at) "
            "VALUES (?, ?, ?, ?, '[]', '[]', ?, NULL, NULL, '', 'dashboard', ?, 'normal', ?, ?, NULL)",
            (
                title,
                description,
                status,
                json.dumps(assignees if assignees is not None else []),
                room_id,
                auto_created,
                now,
                now,
            ),
        )
        return int(self.sqlite_all("SELECT MAX(id) FROM tasks")[0][0])

    def create_shared_state(self, bot_id: str, topic: str, summary: str, **extra: Any) -> dict[str, Any]:
        status, payload = self.request(
            "POST",
            "/api/shared-states",
            {"bot_id": bot_id, "topic": topic, "summary": summary, **extra},
        )
        self.assertEqual(status, 201, payload)
        return payload["state"]

    def ledger_search(self, **params: Any) -> dict[str, Any]:
        query = urllib.parse.urlencode({key: value for key, value in params.items() if value is not None})
        status, payload = self.request("GET", f"/api/ledger/search{'?' + query if query else ''}")
        self.assertEqual(status, 200, payload)
        return payload


class LedgerSearchAuthTests(LedgerSearchTestCase):
    def test_unauthenticated_request_rejected_with_401(self) -> None:
        bot_id = self.create_peer("AuthLedgerBot")
        self.create_schedule(bot_id, title="인증 확인 일정")

        status, payload = self.request("GET", "/api/ledger/search?scope=schedules", token=None)
        self.assertEqual(status, 401, payload)
        self.assertEqual(payload.get("error"), "unauthorized")

        # Token-authenticated request still works against the same instance.
        payload = self.ledger_search(scope="schedules")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["counts"]["schedules"], 1)

    def test_invalid_scope_and_limit_rejected(self) -> None:
        status, payload = self.request("GET", "/api/ledger/search?scope=ledger")
        self.assertEqual(status, 400, payload)
        self.assertEqual(payload.get("error"), "invalid_request")

        status, payload = self.request("GET", "/api/ledger/search?limit=abc")
        self.assertEqual(status, 400, payload)
        self.assertEqual(payload.get("error"), "invalid_request")


class LedgerSearchScopeIdsTests(LedgerSearchTestCase):
    def test_scope_schedules_ids_exact_rows_in_compact_shape(self) -> None:
        bot_id = self.create_peer("LedgerAlpha")
        long_details = "긴상세" * 60  # 240 chars -> preview must truncate to 160.
        s1 = self.create_schedule(bot_id, title="API 키 발급", scheduled_at=T1)
        s2 = self.create_schedule(bot_id, title="API 키 검증", details=long_details, scheduled_at=T2, status="done")
        s3 = self.create_schedule(bot_id, title="배포 점검", theme="운영 점검", scheduled_at=T3)

        ids_param = f"{s1['id']},{s2['id']},{s3['id']},abc,{s1['id']}"
        payload = self.ledger_search(scope="schedules", ids=ids_param)

        self.assertTrue(payload["ok"])
        self.assertEqual(payload["scope"], "schedules")
        self.assertIs(payload["compact"], True)
        self.assertEqual(
            payload["counts"],
            {"schedules": 3, "tasks": 0, "shared_states": 0, "total": 3},
        )
        self.assertEqual(payload["tasks"], [])
        self.assertEqual(payload["shared_states"], [])
        self.assertEqual({row["id"] for row in payload["schedules"]}, {s1["id"], s2["id"], s3["id"]})

        by_id = {row["id"]: row for row in payload["schedules"]}
        for row in payload["schedules"]:
            self.assertEqual(set(row.keys()), COMPACT_SCHEDULE_KEYS)
            self.assertEqual(row["bot_id"], bot_id)
            self.assertEqual(row["bot_alias"], "LedgerAlpha")
        self.assertEqual(by_id[s2["id"]]["details_preview"], long_details[:160])
        self.assertLessEqual(len(by_id[s2["id"]]["details_preview"]), 160)
        self.assertEqual(by_id[s1["id"]]["details_preview"], "기본 상세 내용")
        self.assertEqual(by_id[s2["id"]]["status"], "done")
        # Task=Schedule SSOT: creating a schedule auto-links a task row.
        self.assertIsInstance(by_id[s1["id"]]["task_id"], int)
        self.assertGreater(by_id[s1["id"]]["task_id"], 0)

        # Small compact responses stay far below the ~4,000-char spill budget.
        self.assertLess(len(json.dumps(payload, ensure_ascii=False)), 4000)

        # Unknown ids are dropped; duplicated + invalid tokens do not duplicate rows.
        exact = self.ledger_search(scope="schedules", ids=f"{s1['id']},999999,{s2['id']},xyz,{s1['id']}")
        self.assertEqual({row["id"] for row in exact["schedules"]}, {s1["id"], s2["id"]})
        self.assertEqual(exact["counts"]["schedules"], 2)

    def test_scope_tasks_and_shared_states_ids_only_touch_requested_table(self) -> None:
        bot_id = self.create_peer("LedgerScoped")
        self.create_schedule(bot_id, title="범위 일정")
        task_id = self.insert_task("범위 작업", assignees=[bot_id])
        state = self.create_shared_state(bot_id, "범위 주제", "범위 요약")

        payload = self.ledger_search(scope="tasks", ids=str(task_id))
        self.assertEqual(payload["scope"], "tasks")
        self.assertEqual(payload["counts"], {"schedules": 0, "tasks": 1, "shared_states": 0, "total": 1})
        self.assertEqual([row["id"] for row in payload["tasks"]], [task_id])
        self.assertEqual(payload["schedules"], [])
        self.assertEqual(payload["shared_states"], [])

        payload = self.ledger_search(scope="shared_states", ids=str(state["id"]))
        self.assertEqual(payload["counts"], {"schedules": 0, "tasks": 0, "shared_states": 1, "total": 1})
        self.assertEqual([row["id"] for row in payload["shared_states"]], [state["id"]])
        self.assertEqual(payload["schedules"], [])
        self.assertEqual(payload["tasks"], [])


class LedgerSearchKeywordBotTests(LedgerSearchTestCase):
    def test_q_with_bot_alias_resolves_and_filters_across_all_tables(self) -> None:
        bot_a = self.create_peer("LedgerBeta")
        bot_b = self.create_peer("LedgerGamma")
        needle = "quokka-needle"

        schedule_a = self.create_schedule(bot_a, title=f"{needle} 일정", scheduled_at=T1)
        schedule_b = self.create_schedule(bot_b, title=f"{needle} 일정", scheduled_at=T2)
        task_a = self.insert_task(f"{needle} 작업", assignees=[bot_a])
        task_b = self.insert_task(f"{needle} 작업", assignees=[bot_b])
        unowned_task = self.insert_task(f"{needle} 미배정 작업", assignees=[])
        state_a = self.create_shared_state("LedgerBeta", f"{needle} 주제", "진행 요약")
        state_b = self.create_shared_state(bot_b, f"{needle} 다른 주제", "진행 요약")

        # Alias resolves to the canonical peer id and filters all three tables.
        # Each created schedule also auto-links a unified task (Task=Schedule
        # SSOT) titled after the schedule, so those join the task results too.
        payload = self.ledger_search(q=needle, bot_id="LedgerBeta")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["scope"], "all")
        self.assertEqual([row["id"] for row in payload["schedules"]], [schedule_a["id"]])
        self.assertEqual(
            {row["id"] for row in payload["tasks"]},
            {task_a, schedule_a["task_id"]},
        )
        self.assertEqual([row["id"] for row in payload["shared_states"]], [state_a["id"]])
        self.assertEqual(
            payload["counts"],
            {"schedules": 1, "tasks": 2, "shared_states": 1, "total": 4},
        )
        self.assertEqual(payload["schedules"][0]["bot_id"], bot_a)
        self.assertEqual(payload["schedules"][0]["bot_alias"], "LedgerBeta")
        self.assertEqual(payload["tasks"][0]["assignee_ids"], [bot_a])
        self.assertEqual(payload["shared_states"][0]["bot_id"], bot_a)
        self.assertEqual(payload["shared_states"][0]["bot_alias"], "LedgerBeta")

        # Canonical peer id behaves identically to the alias.
        by_id = self.ledger_search(q=needle, bot_id=bot_a)
        self.assertEqual([row["id"] for row in by_id["schedules"]], [schedule_a["id"]])
        self.assertEqual({row["id"] for row in by_id["tasks"]}, {task_a, schedule_a["task_id"]})
        self.assertEqual([row["id"] for row in by_id["shared_states"]], [state_a["id"]])

        # Without bot_id the keyword matches both bots' rows (schedules plus
        # their auto-linked tasks, the manually inserted tasks, and states).
        unfiltered = self.ledger_search(q=needle)
        self.assertEqual({row["id"] for row in unfiltered["schedules"]}, {schedule_a["id"], schedule_b["id"]})
        self.assertEqual(
            {row["id"] for row in unfiltered["tasks"]},
            {task_a, task_b, unowned_task, schedule_a["task_id"], schedule_b["task_id"]},
        )
        self.assertEqual(
            {row["id"] for row in unfiltered["shared_states"]},
            {state_a["id"], state_b["id"]},
        )

        # Tasks with no assignees default to the hubbot owner (no unassigned
        # state); the schedule-linked tasks belong to their own bots.
        hubbot_owned = self.ledger_search(q=needle, bot_id="hubbot")
        self.assertEqual([row["id"] for row in hubbot_owned["tasks"]], [unowned_task])
        self.assertEqual(hubbot_owned["counts"]["tasks"], 1)


class LedgerSearchProjectionTests(LedgerSearchTestCase):
    def test_compact_false_returns_full_public_rows(self) -> None:
        bot_id = self.create_peer("LedgerFullRow")
        schedule = self.create_schedule(bot_id, title="전체 행 일정", details="전체 상세")
        task_id = self.insert_task("전체 행 작업", description="전체 설명", assignees=[bot_id])
        state = self.create_shared_state(bot_id, "전체 행 주제", "전체 행 요약", next_action="다음 조치")

        payload = self.ledger_search(compact="false", ids=f"{schedule['id']},{task_id},{state['id']}")
        self.assertIs(payload["compact"], False)

        schedule_row = payload["schedules"][0]
        self.assertEqual(schedule_row["id"], schedule["id"])
        self.assertEqual(schedule_row["details"], "전체 상세")
        self.assertIn("why", schedule_row)
        self.assertIn("duration_min", schedule_row)
        self.assertIn("end_at", schedule_row)
        self.assertNotIn("details_preview", schedule_row)

        task_row = payload["tasks"][0]
        self.assertEqual(task_row["id"], task_id)
        self.assertEqual(task_row["description"], "전체 설명")
        self.assertEqual(task_row["assignees"], [bot_id])
        self.assertIn("updates", task_row)
        self.assertIn("next_schedule", task_row)
        self.assertNotIn("description_preview", task_row)

        state_row = payload["shared_states"][0]
        self.assertEqual(state_row["id"], state["id"])
        self.assertEqual(state_row["summary"], "전체 행 요약")
        self.assertEqual(state_row["next_action"], "다음 조치")
        self.assertIn("topic_key", state_row)
        self.assertNotIn("summary_preview", state_row)

    def test_status_theme_active_needs_ceo_and_limit_filters(self) -> None:
        bot_id = self.create_peer("LedgerFilters")
        pending = self.create_schedule(bot_id, title="진행 일정", theme="운영 점검", scheduled_at=T1)
        done = self.create_schedule(bot_id, title="완료 일정", theme="레저 탐색", scheduled_at=T2, status="done")
        third = self.create_schedule(bot_id, title="추가 일정", theme="운영 점검", scheduled_at=T3)

        by_status = self.ledger_search(scope="schedules", status="done")
        self.assertEqual([row["id"] for row in by_status["schedules"]], [done["id"]])

        by_theme = self.ledger_search(scope="schedules", theme="운영")
        self.assertEqual({row["id"] for row in by_theme["schedules"]}, {pending["id"], third["id"]})

        # status=all disables the per-table status filter.
        all_statuses = self.ledger_search(scope="schedules", status="all")
        self.assertEqual(all_statuses["counts"]["schedules"], 3)

        # limit is clamped into 1..100 and applied per table.
        limited = self.ledger_search(scope="schedules", limit=0)
        self.assertEqual(limited["counts"]["schedules"], 1)
        self.assertEqual(len(limited["schedules"]), 1)

        # needs_ceo_decision and active_only apply to shared_states only.
        flagged = self.create_shared_state(bot_id, "결정 필요 주제", "결정 요약", needs_ceo_decision=True)
        plain = self.create_shared_state(bot_id, "일반 주제", "일반 요약")
        by_flag = self.ledger_search(scope="shared_states", needs_ceo_decision="1")
        self.assertEqual({row["id"] for row in by_flag["shared_states"]}, {flagged["id"]})
        self.assertNotIn(plain["id"], {row["id"] for row in by_flag["shared_states"]})

        superseded_topic = "활성 주제"
        superseded = self.create_shared_state(bot_id, superseded_topic, "첫 요약")
        replacement = self.create_shared_state(bot_id, superseded_topic, "대체 요약")
        active = self.ledger_search(scope="shared_states", ids=f"{superseded['id']},{replacement['id']}")
        self.assertEqual([row["id"] for row in active["shared_states"]], [replacement["id"]])
        with_inactive = self.ledger_search(
            scope="shared_states",
            ids=f"{superseded['id']},{replacement['id']}",
            active_only="false",
        )
        self.assertEqual(
            {row["id"] for row in with_inactive["shared_states"]},
            {superseded["id"], replacement["id"]},
        )


class ExistingEndpointFilterTests(LedgerSearchTestCase):
    def test_tasks_endpoint_q_and_ids_filters(self) -> None:
        bot_id = self.create_peer("LedgerTasker")
        t1 = self.insert_task("쿼카 배식 준비", description="쿼카 사료 준비 설명", assignees=[bot_id])
        t2 = self.insert_task("문서 정리", description="쿼카 관찰 기록 정리", assignees=[bot_id])
        t3 = self.insert_task("회의 준비", description="일정 확정", assignees=[bot_id])
        t4 = self.insert_task("룸 태그 작업", description="별도 내용", assignees=[bot_id], room_id="task:quokka-99")

        def get_tasks(**params: Any) -> dict[str, Any]:
            query = urllib.parse.urlencode(params)
            status, payload = self.request("GET", f"/api/tasks?{query}")
            self.assertEqual(status, 200, payload)
            return payload

        # Backward compatible: no params returns the full listing.
        baseline = get_tasks()
        self.assertEqual({row["id"] for row in baseline["tasks"]}, {t1, t2, t3, t4})

        by_q = get_tasks(q="쿼카")
        self.assertEqual({row["id"] for row in by_q["tasks"]}, {t1, t2})

        # room_id participates in the keyword match.
        by_room = get_tasks(q="quokka-99")
        self.assertEqual({row["id"] for row in by_room["tasks"]}, {t4})

        # ids and q combine with AND semantics.
        by_q_and_ids = get_tasks(q="쿼카", ids=f"{t1},{t3}")
        self.assertEqual({row["id"] for row in by_q_and_ids["tasks"]}, {t1})

        by_ids = get_tasks(ids=f"{t2},{t4},zzz,{t2}")
        self.assertEqual({row["id"] for row in by_ids["tasks"]}, {t2, t4})

    def test_schedules_endpoint_ids_filter_combinable(self) -> None:
        bot_id = self.create_peer("LedgerSched")
        s1 = self.create_schedule(bot_id, title="아침 점검", scheduled_at=T1)
        s2 = self.create_schedule(bot_id, title="점심 배포", scheduled_at=T2)
        s3 = self.create_schedule(bot_id, title="저녁 리뷰", scheduled_at=T3)

        def get_schedules(**params: Any) -> dict[str, Any]:
            query = urllib.parse.urlencode(params)
            status, payload = self.request("GET", f"/api/schedules?{query}")
            self.assertEqual(status, 200, payload)
            return payload

        by_ids = get_schedules(ids=f"{s1['id']},{s3['id']}")
        self.assertEqual({row["id"] for row in by_ids["schedules"]}, {s1["id"], s3["id"]})
        # counts.total follows the base (non-status) filtered rows.
        self.assertEqual(by_ids["counts"]["total"], 2)

        combined = get_schedules(ids=f"{s1['id']},{s2['id']},{s3['id']}", q="배포")
        self.assertEqual({row["id"] for row in combined["schedules"]}, {s2["id"]})

        deduped = get_schedules(ids=f"{s1['id']},abc,{s1['id']}")
        self.assertEqual({row["id"] for row in deduped["schedules"]}, {s1["id"]})

    def test_shared_states_endpoint_ids_filter(self) -> None:
        bot_id = self.create_peer("LedgerState")
        ss1 = self.create_shared_state(bot_id, "주제 하나", "요약 하나")
        ss2 = self.create_shared_state(bot_id, "주제 둘", "요약 둘", status="decided")
        ss3 = self.create_shared_state(bot_id, "주제 셋", "요약 셋", needs_ceo_decision=True)

        def get_states(**params: Any) -> dict[str, Any]:
            query = urllib.parse.urlencode(params)
            path = f"/api/shared-states{'?' + query if query else ''}"
            status, payload = self.request("GET", path)
            self.assertEqual(status, 200, payload)
            return payload

        by_ids = get_states(ids=f"{ss1['id']},{ss3['id']}")
        self.assertEqual({state["id"] for state in by_ids["states"]}, {ss1["id"], ss3["id"]})
        self.assertEqual(by_ids["count"], 2)

        # ids combine with the existing status filter (AND semantics).
        combined = get_states(ids=f"{ss2['id']}", status="decided")
        self.assertEqual({state["id"] for state in combined["states"]}, {ss2["id"]})
        empty = get_states(ids=str(ss1["id"]), status="decided")
        self.assertEqual(empty["states"], [])

        # Without ids the endpoint keeps its original behavior.
        all_active = get_states()
        self.assertEqual(
            {state["id"] for state in all_active["states"]},
            {ss1["id"], ss2["id"], ss3["id"]},
        )


if __name__ == "__main__":
    unittest.main()
