from __future__ import annotations

import json
import os
import queue
import sqlite3
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from tests.test_alerts_stream import SSEClient
from tests.test_broker_aliases import BROKER_PATH, REPO_ROOT, TOKEN, _create_legacy_db, _free_port


class BriefingQueueUnitTests(unittest.TestCase):
    """Direct bun unit checks on broker/hubbot_briefing.ts."""

    def _run_bun(self, script: str) -> dict:
        proc = subprocess.run(
            ["bun", "-e", script],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, f"bun failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
        return json.loads(proc.stdout.strip())

    def test_questions_outlive_reports_and_the_most_urgent_goes_first(self) -> None:
        data = self._run_bun("""
import { Database } from "bun:sqlite";
import { dropPendingBriefingItem, enqueueBriefingItem, ensureHubBotBriefingSchema, listPendingBriefingItems } from "./broker/hubbot_briefing.ts";
const db = new Database(":memory:");
ensureHubBotBriefingSchema(db);
const day = 86_400_000, now = 1_800_000_000_000;
const put = (key, priority, expires_at) => enqueueBriefingItem(db, { kind: "report", title: key, dedup_key: key, priority, expires_at }, now);
put("report", 0); put("mention", 2); put("question", 10); put("soon", 10, now + 3 * day);
const keys = (at) => listPendingBriefingItems(db, { now: at }).items.map((item) => item.dedup_key);
console.log(JSON.stringify({ first: keys(now + 1), later: keys(now + 4 * day), dropped: dropPendingBriefingItem(db, "question"), after: keys(now + 4 * day) }));
""")
        self.assertEqual(data["first"], ["soon", "question", "mention", "report"])
        self.assertEqual(data["later"], ["question"])
        self.assertEqual((data["dropped"], data["after"]), (True, []))

    def test_a_question_that_runs_out_goes_before_a_higher_one_that_can_wait(self) -> None:
        data = self._run_bun("""
import { Database } from "bun:sqlite";
import { enqueueBriefingItem, ensureHubBotBriefingSchema, listPendingBriefingItems } from "./broker/hubbot_briefing.ts";
const db = new Database(":memory:");
ensureHubBotBriefingSchema(db);
const hour = 3_600_000, now = 1_800_000_000_000;
const put = (key, priority, hours) => enqueueBriefingItem(db, { kind: "report", title: key, dedup_key: key, priority, expires_at: now + hours * hour }, now);
put("report", 0, 20); put("review", 11, 160); put("later", 10, 120); put("tomorrow", 10, 80);
console.log(JSON.stringify(listPendingBriefingItems(db, { now: now + 1 }).items.map((item) => item.dedup_key)));
""")
        self.assertEqual(data, ["tomorrow", "review", "later", "report"])

    def test_schema_dedup_overflow_ttl_and_fallback_format(self) -> None:
        script = r"""
import { Database } from "bun:sqlite";
import {
  BRIEFING_PROCESSED_TTL_MS,
  BRIEFING_SUMMARY_MAX,
  ackBriefingItems,
  enqueueBriefingItem,
  ensureHubBotBriefingSchema,
  formatRawBriefingFallback,
  listPendingBriefingItems,
  pruneExpiredBriefingItems,
} from "./broker/hubbot_briefing.ts";

const db = new Database(":memory:");
ensureHubBotBriefingSchema(db);

const indexes = db.query("PRAGMA index_list(hubbot_briefing_items)").all();
const now = 1_760_000_000_000;

// Dedup upsert while unprocessed keeps newest summary and MAX priority.
const first = enqueueBriefingItem(db, {
  bot_id: "bot-a",
  source_room_id: "direct:hubbot",
  kind: "digest",
  priority: 5,
  title: "봇 보고 요약 (bot-a)",
  summary: "초안 요약",
  dedup_key: "digest:bot-a",
}, now);

const second = enqueueBriefingItem(db, {
  bot_id: "bot-a",
  source_room_id: "direct:hubbot",
  kind: "digest",
  priority: 1,
  title: "봇 보고 요약 (bot-a)",
  summary: "최신 요약 " + "가".repeat(700),
  dedup_key: "digest:bot-a",
}, now + 1000);

// Acking allows the same dedup_key to insert as a brand-new row later.
const ackedFirst = ackBriefingItems(db, { ids: [second.id], routineRunId: 7, messageId: 101, now: now + 2000 });
const third = enqueueBriefingItem(db, {
  bot_id: "bot-a",
  source_room_id: "direct:hubbot",
  kind: "digest",
  priority: 2,
  title: "봇 보고 요약 (bot-a)",
  summary: "다음 날 요약",
  dedup_key: "digest:bot-a",
}, now + 3000);

// Insert an old processed row (>14d) and an expired pending row.
const oldProcessed = enqueueBriefingItem(db, {
  kind: "report",
  title: "오래된 처리 완료 항목",
  summary: "삭제 대상",
  dedup_key: "old:1",
}, now - BRIEFING_PROCESSED_TTL_MS - 10_000);
ackBriefingItems(db, { ids: [oldProcessed.id], routineRunId: 1, messageId: 1, now: now - BRIEFING_PROCESSED_TTL_MS - 5_000 });

enqueueBriefingItem(db, {
  kind: "report",
  title: "만료된 미처리 항목",
  summary: "삭제 대상",
  dedup_key: "exp:1",
  expires_at: now - 1,
}, now - 1000);

const pruned = pruneExpiredBriefingItems(db, now + 4000);
const oldStillThere = Boolean(db.query("SELECT 1 FROM hubbot_briefing_items WHERE dedup_key = 'old:1'").get());
const expStillThere = Boolean(db.query("SELECT 1 FROM hubbot_briefing_items WHERE dedup_key = 'exp:1'").get());

// Overflow test: 45 pending items total with default limit 40.
for (let i = 0; i < 44; i++) {
  enqueueBriefingItem(db, {
    bot_id: `worker-${i}`,
    kind: i === 0 ? "blocker" : "report",
    priority: i === 0 ? 10 : 0,
    title: `항목 ${i}`,
    summary: `본문 ${i}\n둘째 줄`,
    dedup_key: `bulk:${i}`,
  }, now + 5000 + i);
}
const listed = listPendingBriefingItems(db, { limit: 40, now: now + 10_000 });
const fallback = formatRawBriefingFallback({ items: listed.items.slice(0, 2), overflow_count: listed.overflow_count });

console.log(JSON.stringify({
  has_partial_unique: indexes.some((i) => i.name === "idx_hubbot_briefing_items_dedup_pending" && i.unique === 1 && i.partial === 1),
  ack_missing_msg_threw: (() => {
    try {
      ackBriefingItems(db, { ids: [third.id], routineRunId: 1, messageId: 0, now: now + 3500 });
      return false;
    } catch (err) {
      return Boolean(err && err.code === "invalid_message_id");
    }
  })(),
  same_row_on_upsert: first.id === second.id,
  kept_max_priority: second.priority,
  summary_capped_len: second.summary.length,
  summary_max: BRIEFING_SUMMARY_MAX,
  new_row_after_ack: third.id !== first.id,
  acked_count: ackedFirst.acked,
  pruned_count: pruned,
  old_still_there: oldStillThere,
  exp_still_there: expStillThere,
  listed_count: listed.items.length,
  total_pending: listed.total_pending,
  overflow_count: listed.overflow_count,
  top_item_title: listed.items[0]?.title,
  fallback,
  bot_newline_collapsed: !formatRawBriefingFallback({
    items: [{ kind: "report", bot_id: "bot\nwith\nnewlines", title: "제목", summary: "요약" }],
    overflow_count: 0,
  }).includes("bot\nwith"),
}));
"""
        data = self._run_bun(script)
        self.assertTrue(data["has_partial_unique"])
        self.assertTrue(data["ack_missing_msg_threw"])
        self.assertTrue(data["same_row_on_upsert"])
        self.assertEqual(data["kept_max_priority"], 5)
        self.assertLessEqual(data["summary_capped_len"], data["summary_max"])
        self.assertTrue(data["new_row_after_ack"])
        self.assertEqual(data["acked_count"], 1)
        # old:1 was already auto-pruned during the subsequent enqueue; exp:1 is pruned by explicit call.
        self.assertFalse(data["old_still_there"])
        self.assertFalse(data["exp_still_there"])
        self.assertEqual(data["pruned_count"], 1)
        self.assertEqual(data["listed_count"], 40)
        self.assertEqual(data["total_pending"], 45)
        self.assertEqual(data["overflow_count"], 5)
        self.assertEqual(data["top_item_title"], "항목 0")
        self.assertIn("일일 브리핑 (원문 목록)", data["fallback"])
        self.assertIn("- [막힘]", data["fallback"])
        self.assertIn("외 5건", data["fallback"])
        # 1-line-per-item: embedded newline in summary must be collapsed.
        self.assertNotIn("본문 0\n둘째 줄", data["fallback"])
        self.assertTrue(data["bot_newline_collapsed"])


class BriefingQueueBrokerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tempdir.name) / "hub.db"
        _create_legacy_db(self.db_path)
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.streams: list[SSEClient] = []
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
        deadline = time.time() + 10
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
        for stream in self.streams:
            stream.close()
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)
        self.tempdir.cleanup()

    def req(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        status: int = 200,
        token: str | None = TOKEN,
        extra_headers: dict[str, str] | None = None,
    ) -> dict:
        headers: dict[str, str] = {}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        if body is not None:
            headers["Content-Type"] = "application/json"
        if extra_headers:
            headers.update(extra_headers)
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            response = urllib.request.urlopen(request, timeout=3)
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode()
            self.assertEqual(exc.code, status, f"{method} {path}: {raw}")
            return json.loads(raw) if raw else {}
        raw = response.read().decode()
        self.assertEqual(response.status, status, f"{method} {path}: {raw}")
        return json.loads(raw) if raw else {}

    def open_alerts(self) -> SSEClient:
        stream = SSEClient(f"{self.base}/api/stream?mode=alerts", headers={"Authorization": f"Bearer {TOKEN}"})
        self.streams.append(stream)
        ev, _, _ = stream.next_event()
        self.assertEqual(ev, "alert_init")
        return stream

    def sqlite_exec(self, sql: str, params: tuple = ()) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def sqlite_all(self, sql: str, params: tuple = ()) -> list[tuple]:
        conn = sqlite3.connect(self.db_path)
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    def test_internal_briefing_endpoints_auth_and_ack_guard(self) -> None:
        # Missing bearer -> 401
        self.req("GET", "/api/hubbot/internal/briefing-items", token=None, status=401)
        self.req(
            "POST",
            "/api/hubbot/internal/briefing-items",
            {"kind": "report", "title": "t", "summary": "s"},
            token=None,
            status=401,
        )

        # Peer token -> 403 (issue a real per-peer token and assert unconditionally)
        bot = self.req("POST", "/api/peers", {"alias": "worker", "role": "peer"}, status=201)
        issued = self.req("POST", f"/api/peers/{bot['id']}/tokens", {"label": "test"}, status=201)
        peer_token = issued["token"]
        self.assertTrue(peer_token)
        self.req("GET", "/api/hubbot/internal/briefing-items", token=peer_token, status=403)
        self.req(
            "POST",
            "/api/hubbot/internal/briefing-items/ack",
            {"ids": [1], "message_id": 10},
            token=peer_token,
            status=403,
        )

        # Cookie-only session must not access internal briefing routes (401 unconditionally).
        sess_req = urllib.request.Request(
            f"{self.base}/api/auth/session",
            data=b"{}",
            headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(sess_req, timeout=3) as sess_resp:
            self.assertEqual(sess_resp.status, 200)
            set_cookie = sess_resp.headers.get("Set-Cookie", "")
        cookie_pair = set_cookie.split(";", 1)[0].strip()
        self.assertTrue(cookie_pair.startswith("ohb_"), f"expected session cookie, got: {set_cookie!r}")
        self.req(
            "GET",
            "/api/hubbot/internal/briefing-items",
            token=None,
            extra_headers={"Cookie": cookie_pair},
            status=401,
        )

        # Valid enqueue + list.
        enq = self.req(
            "POST",
            "/api/hubbot/internal/briefing-items",
            {
                "bot_id": bot["id"],
                "source_room_id": "direct:hubbot",
                "kind": "digest",
                "title": "봇 요약",
                "summary": "정기 배치 정상 완료",
                "dedup_key": f"digest:{bot['id']}",
            },
            status=201,
        )
        item_id = enq["item"]["id"]
        listed = self.req("GET", "/api/hubbot/internal/briefing-items?limit=40")
        self.assertEqual(listed["total_pending"], 1)
        self.assertEqual(listed["overflow_count"], 0)
        self.assertEqual(listed["items"][0]["id"], item_id)

        # Ack without positive message_id is rejected and leaves item pending!
        self.req(
            "POST",
            "/api/hubbot/internal/briefing-items/ack",
            {"ids": [item_id], "message_id": 0},
            status=400,
        )
        self.req(
            "POST",
            "/api/hubbot/internal/briefing-items/ack",
            {"ids": [item_id]},
            status=400,
        )
        still_pending = self.req("GET", "/api/hubbot/internal/briefing-items")
        self.assertEqual(still_pending["total_pending"], 1)

        # Ack with positive message_id marks item processed.
        acked = self.req(
            "POST",
            "/api/hubbot/internal/briefing-items/ack",
            {"ids": [item_id], "routine_run_id": 5, "message_id": 999},
        )
        self.assertEqual(acked["acked"], 1)
        after = self.req("GET", "/api/hubbot/internal/briefing-items")
        self.assertEqual(after["total_pending"], 0)

    def test_quieted_proactive_messages_auto_enqueue_except_off_and_incidents(self) -> None:
        ceo = self.req("POST", "/api/peers", {"alias": "CEO", "role": "human"}, status=201)
        bot = self.req("POST", "/api/peers", {"alias": "DeployBot", "role": "peer"}, status=201)
        alerts = self.open_alerts()

        # focus mode: proactive message suppressed AND auto-enqueued.
        self.req("PATCH", f"/api/peers/{bot['id']}", {"notify_mode": "focus"})
        self.req(
            "POST",
            "/send-message",
            {"from_id": bot["id"], "to_id": ceo["id"], "text": "빌드 성공 알림", "proactive": True},
            status=200,
        )
        # decisions mode: proactive message suppressed AND auto-enqueued.
        self.req("PATCH", f"/api/peers/{bot['id']}", {"notify_mode": "decisions"})
        self.req(
            "POST",
            "/send-message",
            {"from_id": bot["id"], "to_id": ceo["id"], "text": "주간 지표 정리", "proactive": True},
            status=200,
        )
        # Incident under decisions mode MUST alert and MUST NOT auto-enqueue.
        self.req(
            "POST",
            "/send-message",
            {"from_id": bot["id"], "to_id": ceo["id"], "text": "[장애] billing-api 500", "proactive": True},
            status=200,
        )
        # off mode: suppressed and NOT auto-enqueued.
        self.req("PATCH", f"/api/peers/{bot['id']}", {"notify_mode": "off"})
        self.req(
            "POST",
            "/send-message",
            {"from_id": bot["id"], "to_id": ceo["id"], "text": "무음 상태 보고", "proactive": True},
            status=200,
        )

        # Only the [장애] incident should have fired a `message` alert (ignore `alert_peers` updates).
        msg_events = []
        deadline = time.time() + 1.0
        while time.time() < deadline:
            try:
                ev, payload, _ = alerts.next_event(timeout=max(0.05, deadline - time.time()))
            except queue.Empty:
                break
            if ev == "message":
                msg_events.append(payload)
        self.assertEqual(len(msg_events), 1)
        self.assertIn("[장애] billing-api 500", msg_events[0]["text"])

        listed = self.req("GET", "/api/hubbot/internal/briefing-items")
        summaries = [item["summary"] for item in listed["items"]]
        self.assertIn("빌드 성공 알림", summaries)
        self.assertIn("주간 지표 정리", summaries)
        self.assertFalse(any("billing-api 500" in s for s in summaries))
        self.assertFalse(any("무음 상태 보고" in s for s in summaries))

    def test_unflagged_self_started_message_is_queued_but_an_answer_is_not(self) -> None:
        ceo = self.req("POST", "/api/peers", {"alias": "CEO", "role": "human"}, status=201)
        bot = self.req("POST", "/api/peers", {"alias": "ReportBot", "role": "peer"}, status=201)
        self.req("PATCH", f"/api/peers/{bot['id']}", {"notify_mode": "decisions"})

        room = f"direct:{bot['id']}"

        def say(sender: str, to: str, text: str) -> None:
            self.req("POST", "/send-message", {"from_id": sender, "to_id": to, "text": text, "room_id": room}, status=200)

        say(bot["id"], ceo["id"], "표시 없이 먼저 보낸 보고")
        say(ceo["id"], bot["id"], "지금 어때?")
        say(bot["id"], ceo["id"], "질문에 대한 답")
        items = self.req("GET", "/api/hubbot/internal/briefing-items")["items"]
        self.assertEqual([item["summary"] for item in items], ["표시 없이 먼저 보낸 보고"])

    def test_decision_needed_alerts_under_decisions_mode_and_blocks_spoof(self) -> None:
        ceo = self.req("POST", "/api/peers", {"alias": "CEO", "role": "human"}, status=201)
        bot = self.req("POST", "/api/peers", {"alias": "RogueBot", "role": "peer"}, status=201)
        self.req("PATCH", f"/api/peers/{bot['id']}", {"notify_mode": "decisions"})
        self.req("PATCH", "/api/peers/hubbot", {"notify_mode": "decisions"})
        alerts = self.open_alerts()

        # Non-hubbot bot tries to spoof decision_needed: true -> must NOT alert!
        self.req(
            "POST",
            "/api/messages",
            {
                "from_id": bot["id"],
                "to_id": ceo["id"],
                "text": "스푸핑 결정 요청\n\n[선택지]\n예\n아니오",
                "decision_needed": True,
                "proactive": True,
            },
            status=201,
        )
        # HubBot internal post with decision_needed: true MUST alert under decisions mode!
        self.req(
            "POST",
            "/api/hubbot/internal/post",
            {
                "text": "프로덕션 배포 승인이 필요합니다.\n\n[선택지]\n승인\n보류",
                "room_id": "direct:hubbot",
                "decision_needed": True,
                "notify": True,
            },
        )
        # Under off mode, even HubBot decision_needed stays muted.
        self.req("PATCH", "/api/peers/hubbot", {"notify_mode": "off"})
        self.req(
            "POST",
            "/api/hubbot/internal/post",
            {
                "text": "무음 중 결정 요청\n\n[선택지]\n확인",
                "room_id": "direct:hubbot",
                "decision_needed": True,
                "notify": True,
            },
        )
        msg_events = []
        deadline = time.time() + 1.0
        while time.time() < deadline:
            try:
                ev, payload, _ = alerts.next_event(timeout=max(0.05, deadline - time.time()))
            except queue.Empty:
                break
            if ev == "message":
                msg_events.append(payload)
        self.assertEqual(len(msg_events), 1)
        self.assertEqual(msg_events[0]["from_id"], "hubbot")
        self.assertIn("프로덕션 배포 승인", msg_events[0]["text"])

    def test_briefing_notify_policy_and_15m_x3_retry_then_raw_fallback(self) -> None:
        # Producer routine accepts notify_policy='briefing'.
        producer = self.req(
            "POST",
            "/api/hubbot/routines",
            {
                "title": "정기 상태 적재",
                "prompt": "요약해서 적재",
                "schedule_kind": "daily",
                "time_of_day": "18:00",
                "notify_policy": "briefing",
            },
            status=201,
        )
        self.assertEqual(producer["routine"]["notify_policy"], "briefing")
        self.assertFalse(producer["routine"]["is_daily_briefing"])

        # Consumer daily briefing routine, due hours from now: a slot within the
        # retry window would be the next run itself (this failed at 08:51 KST).
        due = time.strftime("%H:00", time.gmtime(time.time() + (9 + 6) * 3600))
        daily = self.req(
            "POST",
            "/api/hubbot/routines",
            {
                "title": "아침 브리핑",
                "prompt": "대기 항목 종합",
                "schedule_kind": "daily",
                "time_of_day": due,
                "notify_policy": "briefing",
                "is_daily_briefing": True,
            },
            status=201,
        )
        daily_id = daily["routine"]["id"]
        self.assertTrue(daily["routine"]["is_daily_briefing"])

        # Enqueue 2 pending briefing items.
        self.req(
            "POST",
            "/api/hubbot/internal/briefing-items",
            {"bot_id": "bot-1", "kind": "report", "title": "빌드 결과", "summary": "통과", "dedup_key": "r:1"},
            status=201,
        )
        self.req(
            "POST",
            "/api/hubbot/internal/briefing-items",
            {"bot_id": "bot-2", "kind": "blocker", "priority": 5, "title": "리뷰 대기", "summary": "승인 필요", "dedup_key": "r:2"},
            status=201,
        )

        # Failures 1, 2, 3 schedule 15-minute retries (no fallback post yet).
        base_ts = int(time.time() * 1000)
        for attempt in (1, 2, 3):
            res = self.req(
                "POST",
                f"/api/hubbot/internal/routines/{daily_id}/record-run",
                {
                    "trigger": "schedule",
                    "status": "error",
                    "summary": f"LLM failed #{attempt}",
                    "started_at": base_ts + attempt * 1000,
                    "finished_at": base_ts + attempt * 1000 + 500,
                    "slot_key": f"retry-{attempt}",
                },
            )
            self.assertTrue(res.get("briefing_retry_scheduled"))
            self.assertFalse(res.get("briefing_fallback_posted", False))
            self.assertEqual(res["routine"]["retry_count"], attempt)
            self.assertEqual(
                res["routine"]["next_run_at"],
                base_ts + attempt * 1000 + 500 + 15 * 60_000,
            )
            # Items must stay pending during retries.
            pending = self.req("GET", "/api/hubbot/internal/briefing-items")
            self.assertEqual(pending["total_pending"], 2)

        # Failure 4 with a simulated post failure MUST keep items pending and NOT reset retry_count!
        self.sqlite_exec(
            "CREATE TRIGGER fail_fallback_post BEFORE INSERT ON messages BEGIN SELECT RAISE(ABORT, 'simulated post failure'); END"
        )
        failed_fallback = self.req(
            "POST",
            f"/api/hubbot/internal/routines/{daily_id}/record-run",
            {
                "trigger": "schedule",
                "status": "error",
                "summary": "LLM failed #4 (post blocked)",
                "started_at": base_ts + 5000,
                "finished_at": base_ts + 5500,
                "slot_key": "retry-4-blocked",
            },
        )
        self.assertTrue(failed_fallback.get("briefing_fallback_needed"))
        self.assertFalse(failed_fallback.get("briefing_fallback_posted", False))
        self.assertEqual(failed_fallback["routine"]["retry_count"], 3)
        self.assertEqual(
            failed_fallback["routine"]["next_run_at"],
            base_ts + 5500 + 15 * 60_000,
        )
        self.assertEqual(self.req("GET", "/api/hubbot/internal/briefing-items")["total_pending"], 2)

        # Drop trigger and retry -> raw fallback posts, acks all items, resets retry_count=0 & advances next_run_at!
        self.sqlite_exec("DROP TRIGGER fail_fallback_post")
        final_ts = base_ts + 10_000
        ok_fallback = self.req(
            "POST",
            f"/api/hubbot/internal/routines/{daily_id}/record-run",
            {
                "trigger": "schedule",
                "status": "error",
                "summary": "LLM failed #4",
                "started_at": final_ts - 500,
                "finished_at": final_ts,
                "slot_key": "retry-4-ok",
            },
        )
        self.assertTrue(ok_fallback.get("briefing_fallback_posted"))
        fallback_msg_id = ok_fallback["briefing_fallback_message_id"]
        self.assertGreater(fallback_msg_id, 0)
        self.assertEqual(ok_fallback["briefing_fallback_acked"], 2)
        self.assertEqual(ok_fallback["routine"]["retry_count"], 0)
        self.assertGreater(ok_fallback["routine"]["next_run_at"], final_ts + 15 * 60_000)

        # Queue is now empty and acked rows point to fallback_msg_id.
        self.assertEqual(self.req("GET", "/api/hubbot/internal/briefing-items")["total_pending"], 0)
        posted_rows = self.sqlite_all(
            "SELECT posted_message_id FROM hubbot_briefing_items ORDER BY id"
        )
        self.assertEqual([row[0] for row in posted_rows], [fallback_msg_id, fallback_msg_id])
        msg_text = self.sqlite_all("SELECT text FROM messages WHERE id = ?", (fallback_msg_id,))[0][0]
        self.assertIn("일일 브리핑 (원문 목록)", msg_text)
        self.assertIn("리뷰 대기", msg_text)
        self.assertIn("빌드 결과", msg_text)

    def test_pr3b_peer_verbal_enqueues_briefing_and_quoted_markers_ignored(self) -> None:
        bot_a = self.req("POST", "/api/peers", {"alias": "BotA", "role": "openbot"}, status=201)["id"]
        bot_b = self.req("POST", "/api/peers", {"alias": "BotB", "role": "openbot"}, status=201)["id"]
        bot_c = self.req("POST", "/api/peers", {"alias": "BotC", "role": "openbot"}, status=201)["id"]
        human = self.req("POST", "/api/peers", {"alias": "CEO", "role": "human"}, status=201)["id"]
        peer_ab = f"peer:{min(bot_a, bot_b)}:{max(bot_a, bot_b)}"
        peer_bc = f"peer:{min(bot_b, bot_c)}:{max(bot_b, bot_c)}"

        # 1. Verbal CEO-check mention in peer:* -> 0 approval cards, 1 approval_mention briefing item (deduped)
        self.req(
            "POST",
            "/send-message",
            {"from_id": bot_a, "to_id": bot_b, "room_id": peer_ab, "text": "배포 초안 완료, 대표님 확인 부탁드립니다"},
        )
        self.req(
            "POST",
            "/send-message",
            {"from_id": bot_a, "to_id": bot_b, "room_id": peer_ab, "text": "최신 초안입니다. 대표님 확인 부탁드립니다"},
        )
        approvals = self.req("GET", "/api/approvals?status=pending")["approvals"]
        self.assertEqual(len(approvals), 0)
        pending = self.req("GET", "/api/hubbot/internal/briefing-items")
        self.assertEqual(pending["total_pending"], 1)
        item = pending["items"][0]
        self.assertEqual(item["kind"], "approval_mention")
        self.assertEqual(item["priority"], 2)
        self.assertEqual(item["bot_id"], bot_a)
        self.assertEqual(item["source_room_id"], peer_ab)
        self.assertEqual(item["dedup_key"], f"approval_mention:{bot_a}:{peer_ab}")

        # 2. Quoted / fenced / inline-code / system_note / conditional markers in peer:*
        # -> 0 approvals and 0 extra briefing items
        quoted_samples = [
            "설명용 예시: `[승인요청]` 태그는 이렇게 씁니다.",
            "다중 백틱 예시: ``[승인요청]`` 태그는 무시됩니다.",
            "```md\n[승인요청] 코드 블록 안 예시\n대표님 확인 부탁드립니다\n```",
            "~~~\n[승인요청] 틸드 블록 안 예시\n~~~",
            "> [승인요청] 인용구 안 예시\n> 대표님 확인 부탁드립니다",
        ]
        for text in quoted_samples:
            self.req(
                "POST",
                "/send-message",
                {"from_id": bot_b, "to_id": bot_c, "room_id": peer_bc, "text": text},
            )
        for text in (
            "이슈 있으면 대표님 확인 부탁할게요",
            "이슈 있으면 대표님 확인 부탁드립니다",
        ):
            self.req(
                "POST",
                "/send-message",
                {"from_id": bot_b, "to_id": bot_c, "room_id": peer_bc, "text": text},
            )
        for text in ("대표님 확인 부탁드립니다", "[승인요청] 시스템 노트"):
            self.req(
                "POST",
                "/send-message",
                {"from_id": bot_b, "to_id": bot_c, "room_id": peer_bc, "text": text, "system_note": True},
            )
        self.assertEqual(len(self.req("GET", "/api/approvals?status=pending")["approvals"]), 0)
        self.assertEqual(self.req("GET", "/api/hubbot/internal/briefing-items")["total_pending"], 1)

        # 2b. ReDoS regression: 16 KB backtick run finishes well under 1s end-to-end
        redos_payload = "x " + "`" * 8000 + "a" * 8000
        t0 = time.monotonic()
        self.req(
            "POST",
            "/send-message",
            {"from_id": bot_b, "to_id": bot_c, "room_id": peer_bc, "text": redos_payload},
        )
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertEqual(len(self.req("GET", "/api/approvals?status=pending")["approvals"]), 0)

        # 2c. Verbal mention with leading quote/code fence strips raw quote/fence from briefing title
        bot_d = self.req("POST", "/api/peers", {"alias": "BotD", "role": "openbot"}, status=201)["id"]
        peer_cd = f"peer:{min(bot_c, bot_d)}:{max(bot_c, bot_d)}"
        self.req(
            "POST",
            "/send-message",
            {
                "from_id": bot_d,
                "to_id": bot_c,
                "room_id": peer_cd,
                "text": "> 인용된 문장\n```\ncode\n```\n배포 초안 대표님 확인 부탁드립니다",
            },
        )
        pending_after_quote = self.req("GET", "/api/hubbot/internal/briefing-items")
        self.assertEqual(pending_after_quote["total_pending"], 2)
        d_item = next(i for i in pending_after_quote["items"] if i["bot_id"] == bot_d)
        self.assertNotIn(">", d_item["title"])
        self.assertNotIn("```", d_item["title"])
        self.assertIn("배포 초안", d_item["title"])

        # 3. Direct human message quoting [승인요청] inside code block / inline / quote -> 0 approval cards
        for text in quoted_samples:
            self.req(
                "POST",
                "/send-message",
                {"from_id": bot_b, "to_id": human, "room_id": f"direct:{bot_b}", "text": text},
            )
        self.assertEqual(len(self.req("GET", "/api/approvals?status=pending")["approvals"]), 0)

        # 4. Explicit [승인요청] in peer:* -> 1 approval card created
        self.req(
            "POST",
            "/send-message",
            {"from_id": bot_c, "to_id": bot_b, "room_id": peer_bc, "text": "[승인요청] 배포 승인"},
        )
        approvals_after = self.req("GET", "/api/approvals?status=pending")["approvals"]
        self.assertEqual(len(approvals_after), 1)
        self.assertEqual(approvals_after[0]["requester_id"], bot_c)
        self.assertEqual(approvals_after[0]["source_room_id"], peer_bc)
        self.assertEqual(approvals_after[0]["title"], "배포 승인")

        # 4b. Verbal mention right after an active pending card in the same room does NOT enqueue briefing noise
        before_count = self.req("GET", "/api/hubbot/internal/briefing-items")["total_pending"]
        self.req(
            "POST",
            "/send-message",
            {"from_id": bot_c, "to_id": bot_b, "room_id": peer_bc, "text": "방금 올린 건 대표님 확인 부탁드립니다"},
        )
        self.assertEqual(self.req("GET", "/api/hubbot/internal/briefing-items")["total_pending"], before_count)

        # 4c. Real [승인요청] after closed fence, column-0 inline backtick/tilde spans, and cross-line multi-backticks
        for idx, text in enumerate(
            (
                "```md\n예시\n```\n[승인요청] 펜스 뒤 실제 배포",
                "```[승인요청]``` 참고로 지금\n[승인요청] 실제 배포 승인 요청합니다",
                "~~~예시~~~ 참고\n[승인요청] 실제 배포",
                "x ``a\n[승인요청] real\nb``",
            )
        ):
            sender = self.req("POST", "/api/peers", {"alias": f"BotE{idx}", "role": "openbot"}, status=201)["id"]
            room = f"peer:{min(sender, bot_b)}:{max(sender, bot_b)}"
            self.req("POST", "/send-message", {"from_id": sender, "to_id": bot_b, "room_id": room, "text": text})
            matching = [
                a for a in self.req("GET", "/api/approvals?status=pending")["approvals"]
                if a["requester_id"] == sender
            ]
            self.assertEqual(len(matching), 1, f"expected approval for case {idx}: {text!r}")


if __name__ == "__main__":
    unittest.main()
