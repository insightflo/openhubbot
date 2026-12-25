"""Bot replacement / reassignment handoff (PR-B2).

``GET /api/peers/:id/handoff-bundle`` and ``POST /api/peers/:id/handoff`` are
hub-token only. The transfer moves open ownership atomically, leaves finished
history on the retiring bot, and hands the successor a secret-redacted first
instruction.
"""
from __future__ import annotations

import json
import os
import secrets
import signal
import socket
import sqlite3
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
# Shaped like an API key so the broker's pattern redaction has something to mask.
FAKE_KEY = "sk-" + "handofftest0123456789abcdef"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class PeerHandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tmp.name) / "peers.db"
        cls.port = _free_port()
        cls.hub_token = secrets.token_hex(32)
        env = os.environ.copy()
        for key in list(env):
            if key.startswith("HUBBOT_") or key == "CLAUDE_PEERS_ALLOW_INSECURE_PUBLIC":
                env.pop(key)
        env.update({
            "CLAUDE_PEERS_HOST": "127.0.0.1",
            "CLAUDE_PEERS_PORT": str(cls.port),
            "CLAUDE_PEERS_DB": str(cls.db_path),
            "CLAUDE_PEERS_HUB_TOKEN": cls.hub_token,
            "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
            "HUBBOT_ROUTINE_INTERVAL_MS": "0",
        })
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            ["bun", str(BROKER_PATH)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + 15.0
        while time.time() < deadline:
            if cls.proc.poll() is not None:
                raise RuntimeError("broker exited early")
            try:
                if cls.req("GET", "/health")[0] == 200:
                    return
            except OSError:
                time.sleep(0.05)
        cls.proc.terminate()
        raise RuntimeError("broker failed to start")

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.proc.poll() is None:
            cls.proc.send_signal(signal.SIGTERM)
            try:
                cls.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
                cls.proc.wait(timeout=5)
        cls.tmp.cleanup()

    @classmethod
    def raw(cls, method: str, path: str, body: dict | None = None, *, token: str | None = None):
        headers = {"Authorization": f"Bearer {token or cls.hub_token}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        request = urllib.request.Request(f"{cls.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read() or b"{}"), response.headers
        except urllib.error.HTTPError as exc:
            payload = json.loads(exc.read() or b"{}")
            exc.close()
            return exc.code, payload, exc.headers

    @classmethod
    def req(cls, method: str, path: str, body: dict | None = None, *, token: str | None = None):
        status, payload, _ = cls.raw(method, path, body, token=token)
        return status, payload

    # ── fixtures ────────────────────────────────────────────────────────

    def rows(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            return list(conn.execute(sql, params).fetchall())
        finally:
            conn.close()

    def execute(self, sql: str, params: tuple = ()) -> None:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def bot(self, role: str = "worker") -> str:
        alias = f"b{secrets.token_hex(4)}"
        status, payload = self.req("POST", "/api/peers", {"alias": alias, "kind": "peer", "role": role})
        self.assertEqual(status, 201, payload)
        return str(payload["id"])

    def alias(self, peer_id: str) -> str:
        return self.rows("SELECT alias FROM peers WHERE id = ?", (peer_id,))[0]["alias"]

    def task(self, assignees: list[str], title: str = "업무", **patch) -> int:
        status, payload = self.req("POST", "/api/tasks", {"title": title, "assignees": assignees})
        self.assertIn(status, (200, 201), payload)
        task_id = int((payload.get("task") or payload)["id"])
        if patch:
            status, payload = self.req("PATCH", f"/api/tasks/{task_id}", patch)
            self.assertEqual(status, 200, payload)
        return task_id

    def task_row(self, task_id: int) -> sqlite3.Row:
        return self.rows("SELECT * FROM tasks WHERE id = ?", (task_id,))[0]

    def room(self, task_id: int, members: list[str]) -> None:
        now = "2026-01-01T00:00:00.000Z"
        self.execute(
            "INSERT OR REPLACE INTO chat_rooms (id, name, members_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            (f"task:{task_id}", "업무방", json.dumps(members), now, now),
        )

    def schedule(self, bot: str, when: str = "2030-03-01T09:00:00+09:00", title: str = "점검") -> int:
        status, payload = self.req("POST", "/api/schedules", {
            "bot_id": bot, "theme": "운영", "title": title, "why": "정기 확인", "scheduled_at": when,
        })
        self.assertIn(status, (200, 201), payload)
        return int(payload["schedule"]["id"])

    def series(self, bot: str) -> int:
        status, payload = self.req("POST", "/api/schedule-series", {
            "bot_id": bot, "theme": "운영", "title": "아침 점검", "why": "반복",
            "recurrence_kind": "daily", "time_of_day": "09:00", "timezone": "Asia/Seoul",
            "start_date": "2030-01-01",
        })
        self.assertIn(status, (200, 201), payload)
        return int(payload["series"]["id"])

    def state(self, bot: str, topic: str, status_value: str = "in_progress", **extra) -> int:
        status, payload = self.req("POST", "/api/shared-states", {
            "bot_id": bot, "topic": topic, "summary": f"{topic} 요약", "status": status_value, **extra,
        })
        self.assertIn(status, (200, 201), payload)
        return int(payload["state"]["id"])

    def handoff(self, from_id: str, to_id: str, **body):
        return self.req("POST", f"/api/peers/{from_id}/handoff", {"to_peer_id": to_id, **body})

    def bundle(self, peer_id: str) -> dict:
        status, payload = self.req("GET", f"/api/peers/{peer_id}/handoff-bundle")
        self.assertEqual(status, 200, payload)
        return payload

    def inbox(self, peer_id: str) -> list[sqlite3.Row]:
        return self.rows("SELECT * FROM messages WHERE to_id = ? AND from_id = 'hubbot'", (peer_id,))

    # ── bundle ──────────────────────────────────────────────────────────

    def test_bundle_is_bounded_redacted_and_not_cached(self) -> None:
        old = self.bot()
        ids = [self.task([old], title=f"업무 {n} {FAKE_KEY}") for n in range(32)]
        for task_id in ids[:22]:
            status, payload = self.req("PATCH", f"/api/tasks/{task_id}", {"add_update": f"진행 {task_id} {self.hub_token}"})
            self.assertEqual(status, 200, payload)
        for task_id in ids[:17]:
            status, payload = self.req("PATCH", f"/api/tasks/{task_id}", {"evidence": f"보고서 {task_id}"})
            self.assertEqual(status, 200, payload)
        self.schedule(old, "2030-05-02T09:00:00+09:00", "나중")
        self.schedule(old, "2030-04-02T09:00:00+09:00", "먼저")
        self.series(old)
        self.state(old, f"주제 {FAKE_KEY}")
        self.state(old, "끝난 주제", "done")

        status, payload, headers = self.raw("GET", f"/api/peers/{old}/handoff-bundle")
        self.assertEqual(status, 200, payload)
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertEqual(payload["source_peer"]["id"], old)
        self.assertFalse(payload["source_peer"]["deleted"])
        self.assertEqual(len(payload["open_tasks"]), 30)
        self.assertEqual(len(payload["recent_updates"]), 20)
        self.assertEqual(len(payload["completion_evidence"]), 15)
        self.assertEqual([row["title"] for row in payload["schedules"]], ["먼저", "나중"])
        self.assertEqual(len(payload["schedule_series"]), 1)
        self.assertEqual(len(payload["shared_states"]), 1)
        counts = payload["counts"]
        # Each schedule auto-creates its own linked task.
        expected_open = len(self.rows(
            "SELECT id FROM tasks WHERE status != 'done' AND assignees_json LIKE ?", (f'%"{old}"%',)))
        self.assertGreaterEqual(expected_open, 32)
        self.assertEqual(counts["open_tasks"], expected_open)
        self.assertEqual(
            (counts["schedules"], counts["schedule_series"], counts["shared_states"]), (2, 1, 1))
        self.assertEqual(counts["completion_evidence"], 17)
        self.assertTrue(counts["truncated"])
        text = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn(FAKE_KEY, text)
        self.assertNotIn(self.hub_token, text)

    def test_bundle_marks_user_owned_open_tasks(self) -> None:
        old = self.bot()
        user_ids = [self.task([old], title=f"대표 업무 {n}") for n in range(3)]
        bot_ids = [self.task([old], title=f"자동 업무 {n}") for n in range(2)]
        for task_id in bot_ids:
            self.execute("UPDATE tasks SET auto_created = 1 WHERE id = ?", (task_id,))
        done = self.task([old], title="끝난 대표 업무")
        self.execute("UPDATE tasks SET status = 'done' WHERE id = ?", (done,))

        bundle = self.bundle(old)
        flags = {task["id"]: task["auto_created"] for task in bundle["open_tasks"]}
        self.assertEqual(flags, {**{i: False for i in user_ids}, **{i: True for i in bot_ids}})
        self.assertEqual(bundle["counts"]["user_owned_open_tasks"], 3)

        # Past the 30-item cap the count stays exact.
        for n in range(31):
            self.task([old], title=f"추가 업무 {n}")
        bundle = self.bundle(old)
        self.assertEqual(len(bundle["open_tasks"]), 30)
        self.assertEqual(bundle["counts"]["user_owned_open_tasks"], 34)

    def test_bundle_keeps_evidence_of_finished_work(self) -> None:
        old = self.bot()
        task_id = self.task([old], title="끝낸 일")
        status, payload = self.req("PATCH", f"/api/tasks/{task_id}", {"status": "done", "evidence": "PR 12 머지"})
        self.assertEqual(status, 200, payload)
        bundle = self.bundle(old)
        self.assertEqual(bundle["open_tasks"], [])
        self.assertEqual(bundle["counts"]["completion_evidence"], 1)
        self.assertIn("PR 12 머지", bundle["completion_evidence"][0]["text"])
        self.assertFalse(bundle["counts"]["truncated"])

    def test_soft_deleted_bot_can_still_be_handed_off(self) -> None:
        old, new = self.bot(), self.bot()
        task_id = self.task([old])
        schedule_id = self.schedule(old)
        status, payload = self.req("DELETE", f"/api/peers/{old}?force=1")
        self.assertEqual(status, 200, payload)

        self.assertTrue(self.bundle(old)["source_peer"]["deleted"])
        status, payload = self.handoff(old, new)
        self.assertEqual(status, 200, payload)
        self.assertEqual(json.loads(self.task_row(task_id)["assignees_json"]), [new])
        self.assertEqual(self.rows("SELECT bot_id FROM bot_schedules WHERE id = ?", (schedule_id,))[0]["bot_id"], new)

        # A deleted bot can never receive work.
        status, payload = self.handoff(new, old)
        self.assertEqual((status, payload["error"]), (404, "successor_not_found"))

    # ── transfer ────────────────────────────────────────────────────────

    def test_transfer_moves_open_ownership_and_keeps_history(self) -> None:
        old, new, peer = self.bot(), self.bot(), self.bot()
        shared = self.task([old, peer, new], title="공동 업무")
        solo = self.task([old], title="단독 업무")
        finished = self.task([old], title="완료 업무", status="done", evidence="검수 완료")
        self.room(solo, [old])
        status, payload = self.req("PATCH", f"/api/tasks/{solo}", {"add_update": "초안 작성함"})
        self.assertEqual(status, 200, payload)
        self.execute("UPDATE tasks SET responded_json = ? WHERE id = ?", (json.dumps([old, peer]), shared))
        open_schedule = self.schedule(old)
        done_schedule = self.schedule(old, "2030-06-01T09:00:00+09:00", "지난 일")
        self.execute("UPDATE bot_schedules SET status = 'done' WHERE id = ?", (done_schedule,))
        self.execute(
            "UPDATE bot_schedules SET status = 'hold', wakeup_count = 3, last_wakeup_at = '2026-01-01T00:00:00Z', "
            "last_wakeup_skip_reason = 'bot_offline_auto_hold' WHERE id = ?", (open_schedule,))
        series_id = self.series(old)
        inactive_series = self.series(old)
        self.execute("UPDATE bot_schedule_series SET active = 0 WHERE id = ?", (inactive_series,))
        active_state = self.state(old, "진행 주제")
        blocked_state = self.state(old, "막힌 주제", "blocked")
        done_state = self.state(old, "끝난 주제", "done")
        before = self.task_row(solo)

        status, payload = self.handoff(old, new, note=f"급한 것부터 {FAKE_KEY}", by="hubbot")
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["notified"], payload)
        self.assertEqual(payload["transferred"]["schedule_series"], 1)
        self.assertEqual(payload["transferred"]["shared_states"], 2)
        self.assertEqual(payload["transferred"]["tasks"], payload["bundle_counts"]["open_tasks"])
        self.assertEqual(payload["transferred"]["schedules"], payload["bundle_counts"]["schedules"])

        self.assertEqual(json.loads(self.task_row(shared)["assignees_json"]), [new, peer])
        self.assertEqual(json.loads(self.task_row(shared)["responded_json"]), [peer])
        after = self.task_row(solo)
        self.assertEqual(json.loads(after["assignees_json"]), [new])
        self.assertEqual(after["revision"], before["revision"] + 1)
        self.assertEqual(after["version"], before["version"] + 1)
        self.assertIn("봇 인계", after["updates_json"])
        self.assertNotIn(FAKE_KEY, after["updates_json"])
        members = self.rows("SELECT members_json FROM chat_rooms WHERE id = ?", (f"task:{solo}",))[0]["members_json"]
        self.assertEqual(json.loads(members), [new])
        self.assertEqual(json.loads(self.task_row(finished)["assignees_json"]), [old])

        moved = self.rows("SELECT * FROM bot_schedules WHERE id = ?", (open_schedule,))[0]
        self.assertEqual(
            (moved["bot_id"], moved["updated_by"], moved["status"], moved["wakeup_count"]),
            (new, "hubbot", "pending", 0))
        self.assertIsNone(moved["last_wakeup_at"])
        self.assertIsNone(moved["last_wakeup_skip_reason"])
        self.assertEqual(self.rows("SELECT bot_id FROM bot_schedules WHERE id = ?", (done_schedule,))[0]["bot_id"], old)
        series_bots = {
            row["id"]: row["bot_id"] for row in
            self.rows("SELECT id, bot_id FROM bot_schedule_series WHERE id IN (?, ?)", (series_id, inactive_series))
        }
        self.assertEqual(series_bots, {series_id: new, inactive_series: old})
        for state_id, owner in ((active_state, new), (blocked_state, new), (done_state, old)):
            row = self.rows("SELECT bot_id, bot_alias FROM shared_states WHERE id = ?", (state_id,))[0]
            self.assertEqual(row["bot_id"], owner)
        self.assertEqual(
            self.rows("SELECT bot_alias FROM shared_states WHERE id = ?", (active_state,))[0]["bot_alias"],
            self.alias(new))

        events = self.rows("SELECT * FROM activity_events WHERE kind = 'peer' AND object_key = ?", (f"peer:{old}",))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["summary"], f"봇 인계: {self.alias(old)} → {self.alias(new)}")
        self.assertTrue(self.rows(
            "SELECT 1 FROM activity_events WHERE object_key = ? AND summary LIKE '업무 담당 변경%'", (f"task:{solo}",)))

        messages = self.inbox(new)
        self.assertEqual(len(messages), 1)
        message = messages[0]
        self.assertEqual(message["id"], payload["message_id"])
        self.assertEqual(message["room_id"], f"direct:{new}")
        self.assertEqual(message["delivered"], 0)
        text = message["text"]
        for needle in ("업무 인계", "인계 메모", "단독 업무", "최근 진행 기록", "진행 주제", "예정 일정",
                       "반복 규칙", "아침 점검", "최근 완료 근거", "검수 완료", "초안 작성함", "2030-03-01 09:00 KST", "(예정)"):
            self.assertIn(needle, text)
        for forbidden in (FAKE_KEY, "/api/", "shared_states", "bot_schedules", "피어"):
            self.assertNotIn(forbidden, text)
        self.assertNotIn("근거: ", text)
        self.assertEqual(text.count("검수 완료"), 1)

    def test_transfer_rolls_back_completely_when_a_write_fails(self) -> None:
        old, new = self.bot(), self.bot()
        task_id = self.task([old])
        state_id = self.state(old, "원자성")
        self.execute(
            "CREATE TRIGGER handoff_fail BEFORE UPDATE OF bot_id ON shared_states "
            "BEGIN SELECT RAISE(ABORT, 'boom'); END")
        try:
            status, payload = self.handoff(old, new)
        finally:
            self.execute("DROP TRIGGER handoff_fail")
        self.assertEqual(status, 500, payload)
        self.assertEqual(json.loads(self.task_row(task_id)["assignees_json"]), [old])
        self.assertEqual(self.rows("SELECT bot_id FROM shared_states WHERE id = ?", (state_id,))[0]["bot_id"], old)
        self.assertEqual(self.rows("SELECT 1 FROM activity_events WHERE object_key = ?", (f"peer:{old}",)), [])
        self.assertEqual(self.inbox(new), [])

    def test_manual_hold_keeps_status_and_skip_metadata(self) -> None:
        old, new = self.bot(), self.bot()
        schedule_id = self.schedule(old)
        self.execute(
            "UPDATE bot_schedules SET status = 'hold', last_wakeup_skip_reason = 'manual_pause', "
            "last_wakeup_skip_at = '2026-01-02T00:00:00Z' WHERE id = ?", (schedule_id,))
        status, payload = self.handoff(old, new)
        self.assertEqual(status, 200, payload)
        row = self.rows("SELECT * FROM bot_schedules WHERE id = ?", (schedule_id,))[0]
        self.assertEqual(
            (row["bot_id"], row["status"], row["last_wakeup_skip_reason"], row["last_wakeup_skip_at"]),
            (new, "hold", "manual_pause", "2026-01-02T00:00:00Z"))

    def test_offline_hold_on_a_done_task_is_not_rearmed(self) -> None:
        old, new = self.bot(), self.bot()
        schedule_id = self.schedule(old)
        task_id = self.rows("SELECT task_id FROM bot_schedules WHERE id = ?", (schedule_id,))[0]["task_id"]
        self.assertIsNotNone(task_id)
        self.execute("UPDATE tasks SET status = 'done' WHERE id = ?", (task_id,))
        self.execute(
            "UPDATE bot_schedules SET status = 'hold', last_wakeup_skip_reason = 'bot_offline_auto_hold' "
            "WHERE id = ?", (schedule_id,))
        self.assertEqual([row["status"] for row in self.bundle(old)["schedules"]], ["hold"])
        status, payload = self.handoff(old, new)
        self.assertEqual(status, 200, payload)
        row = self.rows("SELECT * FROM bot_schedules WHERE id = ?", (schedule_id,))[0]
        self.assertEqual((row["bot_id"], row["status"]), (new, "hold"))

    # ── notification ────────────────────────────────────────────────────

    def test_hubbot_successor_is_allowed_without_notification(self) -> None:
        old = self.bot()
        task_id = self.task([old])
        status, payload = self.handoff(old, "hubbot", notify_successor=True)
        self.assertEqual(status, 200, payload)
        self.assertEqual((payload["notified"], payload["notify_reason"]), (False, "hubbot_owner"))
        self.assertNotIn("message_id", payload)
        self.assertEqual(json.loads(self.task_row(task_id)["assignees_json"]), ["hubbot"])

    def test_muted_successor_still_receives_ownership(self) -> None:
        old, new = self.bot(), self.bot()
        task_id = self.task([old])
        status, payload = self.req("PATCH", f"/api/peers/{new}", {"muted": True})
        self.assertEqual(status, 200, payload)
        status, payload = self.handoff(old, new)
        self.assertEqual(status, 200, payload)
        self.assertEqual((payload["notified"], payload["notify_reason"]), (False, "peer_muted"))
        self.assertEqual(json.loads(self.task_row(task_id)["assignees_json"]), [new])
        self.assertEqual(self.inbox(new), [])

    def test_notification_can_be_turned_off(self) -> None:
        old, new = self.bot(), self.bot()
        self.task([old])
        status, payload = self.handoff(old, new, notify_successor=False)
        self.assertEqual(status, 200, payload)
        self.assertEqual((payload["notified"], payload["notify_reason"]), (False, "notify_disabled"))
        self.assertEqual(self.inbox(new), [])

    # ── guards ──────────────────────────────────────────────────────────

    def test_guards(self) -> None:
        old, new, human = self.bot(), self.bot(), self.bot()
        self.execute("UPDATE peers SET role = 'human' WHERE id = ?", (human,))
        cases = (
            (old, old, 400, "same_peer"),
            ("hubbot", new, 400, "reserved_peer_id"),
            (human, new, 400, "human_peer_not_allowed"),
            (old, human, 400, "human_peer_not_allowed"),
            ("nobody", new, 404, "peer_not_found"),
            (old, "nobody", 404, "successor_not_found"),
        )
        for from_id, to_id, code, error in cases:
            status, payload = self.handoff(from_id, to_id)
            self.assertEqual((status, payload.get("error")), (code, error), (from_id, to_id))
        for body in ({}, {"to_peer_id": new, "note": "가" * 501}, {"to_peer_id": new, "note": 3},
                     {"to_peer_id": new, "notify_successor": "yes"}):
            status, payload = self.req("POST", f"/api/peers/{old}/handoff", body)
            self.assertEqual(status, 400, (body, payload))
        self.assertEqual(self.req("GET", "/api/peers/nobody/handoff-bundle")[0], 404)

        # A soft-deleted human stays refused.
        status, payload = self.req("DELETE", f"/api/peers/{human}?force=1")
        self.assertEqual(status, 200, payload)
        status, payload = self.handoff(human, new)
        self.assertEqual((status, payload.get("error")), (400, "human_peer_not_allowed"))

    def test_host_successor_is_refused_without_moving_anything(self) -> None:
        old, host = self.bot(), self.bot()
        self.execute("UPDATE peers SET kind = 'openbot-host' WHERE id = ?", (host,))
        task_id = self.task([old])
        schedule_id = self.schedule(old)
        series_id = self.series(old)
        state_id = self.state(old, "호스트 거부")
        status, payload, headers = self.raw("POST", f"/api/peers/{old}/handoff", {"to_peer_id": host})
        self.assertEqual((status, payload.get("error")), (400, "host_peer_not_allowed"), payload)
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertEqual(json.loads(self.task_row(task_id)["assignees_json"]), [old])
        for table, row_id in (
            ("bot_schedules", schedule_id), ("bot_schedule_series", series_id), ("shared_states", state_id),
        ):
            self.assertEqual(self.rows(f"SELECT bot_id FROM {table} WHERE id = ?", (row_id,))[0]["bot_id"], old)
        self.assertEqual(self.rows("SELECT 1 FROM activity_events WHERE object_key = ?", (f"peer:{old}",)), [])
        self.assertEqual(self.inbox(host), [])

    def test_peer_tokens_are_forbidden(self) -> None:
        old, new = self.bot(), self.bot()
        task_id = self.task([old])
        status, payload = self.req("POST", f"/api/peers/{old}/tokens", {"label": "handoff"})
        self.assertIn(status, (200, 201), payload)
        token = payload["token"]
        status, payload = self.req("GET", f"/api/peers/{old}/handoff-bundle", token=token)
        self.assertEqual(status, 403, payload)
        status, payload = self.req("POST", f"/api/peers/{old}/handoff", {"to_peer_id": new}, token=token)
        self.assertEqual(status, 403, payload)
        self.assertEqual(json.loads(self.task_row(task_id)["assignees_json"]), [old])


if __name__ == "__main__":
    unittest.main()
