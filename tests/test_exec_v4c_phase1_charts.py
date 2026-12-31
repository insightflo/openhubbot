"""Backend SSOT + Real Headless Chrome E2E verification for Executive Dashboard v4c Phase 1 Charts.

Verifies all 5 Phase-1 semantic charts + Phase-2 honest gates:
  1. Chart ① Thin SVG Line Chart (`kpis.tasks.completion_series` rolling KST buckets, partial start/today,
     real measured 0 vs missing, `completed_at` vs `updated_at` fallback tracking, click -> full-width `#detail/tasks`).
  2. Chart ② Single SVG Donut (`open == in_progress + queued + review`, strictly 1 donut on DOM,
     overlapping `overdue` kept outside donut, click -> full-width `#detail/tasks`).
  3. Chart ③ 01 Org Absolute-Scaled Horizontal Stacked Bars (proportional to max org `display_total`,
     explicit `기간 완료 + 현재 열린 (표시 합계)` sum row matching ① + ②, keyboard/click -> `#detail/org/:id`).
  4. Chart ④ 02 Business Bullet Chart (`up` vs `down` direction, native windows/units preserved,
     unconfirmed target omits line, Phase-2 >=3 readings conditional mini-line gate, click -> `#detail/business/:id`).
  5. Chart ⑤ 03 Ops 5-Bucket Age Histogram (`<1h`, `1-6h`, `6-24h`, `1-3d`, `3d+`, strictly separated
     human / bot (online vs offline fact) / orphan, click -> full-width `#detail/queues` with `age_bucket`).
  6. Phase 2 Honest Gates:
     - `04 활동`: wall-clock hours vs summed bot-hours unit separation + KST detail heatmap with hatched unmeasured slots.
     - `05 매트릭스`: single `--teal` 4-step tone only when >=1 dual-linked cell exists; 0 cells -> honest unlinked button.
  7. WCAG AA contrast >= 4.5:1 AND 0 horizontal overflow across Light & Dark themes at 1440x900, 768x900, 390x844.
  8. Captures all 6 real headless Chrome screenshots into `/tmp/exec-v4c-screenshots/`.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from tests import test_board_topic_colors as live
from tests.test_hubbot_job_cards_ui import CONTRAST_JS
from tests.test_issue_478_exec_dashboard_v4_backend import BrokerHarness

SHOT_DIR = Path(os.environ.get("EXEC_V4C_SHOTS_DIR") or "/tmp/exec-v4c-screenshots")
KST = timezone(timedelta(hours=9))


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class ExecV4cPhase1BackendTests(unittest.TestCase):
    """Verify v4c Phase-1 backend SSOT extensions across windows, buckets, measures, orgs, and queues."""

    def setUp(self) -> None:
        self.h = BrokerHarness()
        self.h.start()
        self.addCleanup(self.h.close)

    def test_v4c_backend_ssot_completion_series_histogram_measures_orgs(self) -> None:
        now_utc = datetime.now(timezone.utc)
        now_kst = now_utc.astimezone(KST)

        st, human = self.h.req("POST", "/api/peers", {"alias": "대표", "role": "human", "summary": "CEO"})
        self.assertEqual(st, 201, human)
        human_id = str(human["id"])

        st, b_on = self.h.req("POST", "/register", {
            "pid": 63101, "cwd": "/tmp", "git_root": None, "tty": None,
            "summary": "Dev Online Bot", "logical_name": "개발봇",
        })
        self.assertEqual(st, 200, b_on)
        bot_on = str(b_on["id"])

        st, b_off = self.h.req("POST", "/api/peers", {"alias": "오프봇", "role": "worker", "summary": "Offline"})
        self.assertEqual(st, 201, b_off)
        bot_off = str(b_off["id"])
        self.h.sql_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (bot_off,))

        conn = sqlite3.connect(self.h.db_path, timeout=5)
        try:
            now_s = _iso(now_utc)
            org_dev = int(conn.execute(
                "INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at) "
                "VALUES ('default', NULL, '제품개발', 'org', '핵심 기능 개발', '', ?, 'active', 7, ?, ?)",
                (json.dumps({"lead": bot_on}), now_s, now_s),
            ).lastrowid)

            biz_up = int(conn.execute(
                "INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at) "
                "VALUES ('default', NULL, '유튜브', 'business', '조회수 성장', '', '{}', 'active', 7, ?, ?)",
                (now_s, now_s),
            ).lastrowid)
            biz_down = int(conn.execute(
                "INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at) "
                "VALUES ('default', NULL, '시스템 운영', 'business', '수동 개입 축소', '', '{}', 'active', 7, ?, ?)",
                (now_s, now_s),
            ).lastrowid)

            m_up = int(conn.execute(
                "INSERT INTO company_measures (hub_id, unit_id, name, unit, kind, better, window, source, how, reader_bot_id, target, target_by, target_state, active, created_at, updated_at) "
                "VALUES ('default', ?, '28일 조회', '회', 'result', 'up', '28d', 'bot', 'api', ?, 5000, '2027-01-15', 'confirmed', 1, ?, ?)",
                (biz_up, bot_on, now_s, now_s),
            ).lastrowid)
            # 3 readings -> satisfies Phase 2 >= 3 readings gate (ordered oldest -> newest)
            for idx, val in enumerate((1100, 1450, 1824)):
                conn.execute(
                    "INSERT INTO company_readings (hub_id, measure_id, value, note, read_at, source_ref, by_id, created_at) "
                    "VALUES ('default', ?, ?, '', ?, ?, ?, ?)",
                    (m_up, val, _iso(now_utc - timedelta(days=3 - idx)), f"ref-up-{idx}", bot_on, now_s),
                )

            m_down = int(conn.execute(
                "INSERT INTO company_measures (hub_id, unit_id, name, unit, kind, better, window, source, how, reader_bot_id, target, target_by, target_state, active, created_at, updated_at) "
                "VALUES ('default', ?, '주간 누르는 카드', '장', 'result', 'down', '7d', 'hub', 'count', '', 40, '2027-01-15', 'confirmed', 1, ?, ?)",
                (biz_down, now_s, now_s),
            ).lastrowid)
            # Only 2 readings -> MUST NOT emit recent_readings (gated < 3!)
            for idx, val in enumerate((120, 141)):
                conn.execute(
                    "INSERT INTO company_readings (hub_id, measure_id, value, note, read_at, source_ref, by_id, created_at) "
                    "VALUES ('default', ?, ?, '', ?, ?, 'hubbot', ?)",
                    (m_down, val, _iso(now_utc - timedelta(days=2 - idx)), f"ref-dn-{idx}", now_s),
                )

            # Done tasks across KST days:
            # - 2 confirmed completed_at tasks (D-2 and D-4)
            # - 1 completed_at IS NULL (updated_at fallback lands on D-2!)
            # - 1 out-of-range completed_at task (10 days ago -> MUST NOT be clamped into bucket 0 or last bucket!)
            # Leave 1 day ago with 0 tasks so we verify real measured 0!
            d2_kst = (now_kst - timedelta(days=2)).replace(hour=14, minute=0, second=0, microsecond=0)
            d4_kst = (now_kst - timedelta(days=4)).replace(hour=11, minute=30, second=0, microsecond=0)
            d10_kst = (now_kst - timedelta(days=10)).replace(hour=10, minute=0, second=0, microsecond=0)
            d1_kst_key = (now_kst - timedelta(days=1)).strftime("%Y-%m-%d")
            d2_kst_key = d2_kst.strftime("%Y-%m-%d")
            d4_kst_key = d4_kst.strftime("%Y-%m-%d")

            t_d2_a = int(conn.execute(
                "INSERT INTO tasks (title, description, status, priority, assignees_json, created_by, org_unit_id, business_unit_id, created_at, updated_at, completed_at) "
                "VALUES ('D-2 완료 A', '', 'done', 'medium', ?, 'hubbot', ?, ?, ?, ?, ?)",
                (json.dumps([bot_on]), org_dev, biz_up, _iso(d2_kst - timedelta(hours=3)), _iso(d2_kst), _iso(d2_kst)),
            ).lastrowid)
            t_d2_fb = int(conn.execute(
                "INSERT INTO tasks (title, description, status, priority, assignees_json, created_by, org_unit_id, business_unit_id, created_at, updated_at, completed_at) "
                "VALUES ('D-2 완료 폴백', '', 'done', 'medium', ?, 'hubbot', ?, ?, ?, ?, NULL)",
                (json.dumps([bot_on]), org_dev, biz_up, _iso(d2_kst - timedelta(hours=2)), _iso(d2_kst + timedelta(minutes=30))),
            ).lastrowid)
            t_d4 = int(conn.execute(
                "INSERT INTO tasks (title, description, status, priority, assignees_json, created_by, org_unit_id, created_at, updated_at, completed_at) "
                "VALUES ('D-4 완료', '', 'done', 'medium', ?, 'hubbot', ?, ?, ?, ?)",
                (json.dumps([bot_on]), org_dev, _iso(d4_kst - timedelta(hours=2)), _iso(d4_kst), _iso(d4_kst)),
            ).lastrowid)
            t_out_of_range = int(conn.execute(
                "INSERT INTO tasks (title, description, status, priority, assignees_json, created_by, org_unit_id, created_at, updated_at, completed_at) "
                "VALUES ('D-10 범위 밖 완료', '', 'done', 'low', ?, 'hubbot', ?, ?, ?, ?)",
                (json.dumps([bot_on]), org_dev, _iso(d10_kst - timedelta(hours=2)), _iso(d10_kst), _iso(d10_kst)),
            ).lastrowid)

            # Open tasks: 1 in_progress (overdue), 1 review, 2 queued
            conn.execute(
                "INSERT INTO tasks (title, description, status, priority, assignees_json, created_by, due_at, org_unit_id, business_unit_id, created_at, updated_at) "
                "VALUES ('진행 지연 업무', '', 'in_progress', 'high', ?, 'hubbot', ?, ?, ?, ?, ?)",
                (json.dumps([bot_on]), _iso(now_utc - timedelta(hours=5)), org_dev, biz_up, now_s, now_s),
            )
            conn.execute(
                "INSERT INTO tasks (title, description, status, priority, assignees_json, created_by, org_unit_id, created_at, updated_at) "
                "VALUES ('검토 업무', '', 'review', 'medium', ?, 'hubbot', ?, ?, ?)",
                (json.dumps([bot_on]), org_dev, now_s, now_s),
            )
            for idx in range(2):
                conn.execute(
                    "INSERT INTO tasks (title, description, status, priority, assignees_json, created_by, org_unit_id, created_at, updated_at) "
                    "VALUES (?, '', 'queued', 'low', ?, 'hubbot', ?, ?, ?)",
                    (f"대기 업무 {idx + 1}", json.dumps([bot_on]), org_dev, now_s, now_s),
                )

            # Undelivered messages across all 5 age buckets: human, bot (online + offline), orphan
            age_samples = [
                ("lt1h", timedelta(minutes=25)),
                ("1_6h", timedelta(hours=3)),
                ("6_24h", timedelta(hours=12)),
                ("1_3d", timedelta(days=2)),
                ("gt3d", timedelta(days=4)),
            ]
            msg_ids: dict[str, dict[str, int]] = {"human": {}, "bot": {}, "orphan": {}}
            for bkey, delta in age_samples:
                sent = _iso(now_utc - delta)
                msg_ids["human"][bkey] = int(conn.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) "
                    "VALUES (?, ?, ?, ?, 0, '개발봇', 'peer', 'grp:ops')",
                    (bot_on, human_id, f"사람 미확인 {bkey}", sent),
                ).lastrowid)
                target_bot = bot_on if bkey in ("lt1h", "1_6h", "1_3d") else bot_off
                msg_ids["bot"][bkey] = int(conn.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) "
                    "VALUES (?, ?, ?, ?, 0, '대표', 'peer', 'grp:ops')",
                    (human_id, target_bot, f"봇 전달대기 {bkey}", sent),
                ).lastrowid)
                if bkey in ("1_3d", "gt3d"):
                    msg_ids["orphan"][bkey] = int(conn.execute(
                        "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) "
                        "VALUES (?, 'dashboard', ?, ?, 0, '개발봇', 'peer', NULL)",
                        (bot_on, f"레거시 고아 {bkey}", sent),
                    ).lastrowid)
            conn.commit()
        finally:
            conn.close()

        # 1. Verify 7d completion_series SSOT (confirmed completed_at ONLY in buckets; unconfirmed separated; zero clamping!)
        st, ov = self.h.req("GET", "/api/executive-overview?window=7d")
        self.assertEqual(st, 200, ov)
        cs = ov["kpis"]["tasks"]["completion_series"]
        self.assertEqual(cs["granularity"], "day_kst")
        self.assertEqual(cs["time_zone"], "Asia/Seoul")
        self.assertGreaterEqual(len(cs["buckets"]), 7)
        self.assertLessEqual(len(cs["buckets"]), 8)
        # Existing KPI SSOT unchanged (done_in_window == 3 includes 2 confirmed + 1 unconfirmed)
        self.assertEqual(ov["kpis"]["tasks"]["done_in_window"], 3)
        self.assertEqual(cs["kpi_done_total"], 3)
        # Line buckets contain ONLY confirmed completed_at (2 tasks, NOT 3!)
        self.assertEqual(cs["verified_total"], 2)
        self.assertEqual(sum(b["count"] for b in cs["buckets"]), 2)
        self.assertEqual(cs["unconfirmed_count"], 1)
        self.assertEqual(cs["unconfirmed_task_ids"], [t_d2_fb])
        self.assertEqual(cs["verified_total"] + cs["unconfirmed_count"], cs["kpi_done_total"])
        self.assertFalse(cs["has_completed_at"])
        # Out-of-range completed_at task MUST NOT be clamped into bucket 0 or last bucket!
        all_bucket_task_ids = [tid for b in cs["buckets"] for tid in b["task_ids"]]
        self.assertNotIn(t_out_of_range, all_bucket_task_ids)
        self.assertNotIn(t_d2_fb, all_bucket_task_ids)
        # Partial KST day markers: first and/or last rolling 7d bucket is partial when not exact KST midnight
        if len(cs["buckets"]) == 8:
            self.assertTrue(cs["buckets"][0]["is_partial"])
            self.assertTrue(cs["buckets"][-1]["is_partial"])

        b_by_key = {b["key"]: b for b in cs["buckets"]}
        self.assertIn(d1_kst_key, b_by_key)
        self.assertEqual(b_by_key[d1_kst_key]["count"], 0)
        self.assertTrue(b_by_key[d1_kst_key]["measured"])
        # D-2 bucket MUST have ONLY the 1 confirmed completed_at task (t_d2_a), NEVER t_d2_fb!
        self.assertEqual(b_by_key[d2_kst_key]["count"], 1)
        self.assertEqual(b_by_key[d2_kst_key]["task_ids"], [t_d2_a])
        self.assertEqual(b_by_key[d4_kst_key]["task_ids"], [t_d4])

        # Verify bucket_start/bucket_end & date_kst drilldown return ONLY confirmed completed_at (ZERO updated_at fallback!)
        b2 = b_by_key[d2_kst_key]
        st, d2_res = self.h.req(
            "GET",
            f"/api/executive-overview/tasks?window=7d&scope=kpi_tasks&task_filter=done_window"
            f"&bucket_start={b2['range_start_iso']}&bucket_end={b2['range_end_iso']}",
        )
        self.assertEqual(st, 200, d2_res)
        self.assertEqual(d2_res["task_ids"], [t_d2_a])

        # Verify unconfirmed_completed_at=1 returns ONLY the 1 unconfirmed task ID!
        st, unc_res = self.h.req(
            "GET",
            "/api/executive-overview/tasks?window=7d&scope=kpi_tasks&task_filter=done_window&unconfirmed_completed_at=1",
        )
        self.assertEqual(st, 200, unc_res)
        self.assertTrue(unc_res["unconfirmed_completed_at"])
        self.assertEqual(unc_res["task_ids"], [t_d2_fb])

        st, d1_res = self.h.req(
            "GET",
            f"/api/executive-overview/tasks?window=7d&scope=kpi_tasks&task_filter=done_window&date_kst={d1_kst_key}",
        )
        self.assertEqual(st, 200, d1_res)
        self.assertEqual(d1_res["total"], 0)
        self.assertEqual(d1_res["task_ids"], [])

        # Verify 24h hourly KST boundary & partial-hour markers + 30d buckets
        st, ov24 = self.h.req("GET", "/api/executive-overview?window=24h")
        self.assertEqual(st, 200, ov24)
        cs24 = ov24["kpis"]["tasks"]["completion_series"]
        self.assertEqual(cs24["granularity"], "hour_kst")
        self.assertGreaterEqual(len(cs24["buckets"]), 24)
        if len(cs24["buckets"]) == 25:
            self.assertTrue(cs24["buckets"][0]["is_partial"])
            self.assertTrue(cs24["buckets"][-1]["is_partial"])
        st, ov30 = self.h.req("GET", "/api/executive-overview?window=30d")
        self.assertEqual(st, 200, ov30)
        self.assertGreaterEqual(len(ov30["kpis"]["tasks"]["completion_series"]["buckets"]), 30)

        # 2. Verify orgs[] queued + display_total + honest label
        dev_org = next(o for o in ov["orgs"] if o["id"] == org_dev)
        self.assertEqual(dev_org["window_done"], 3)
        self.assertEqual(dev_org["in_progress"], 1)
        self.assertEqual(dev_org["review"], 1)
        self.assertEqual(dev_org["queued"], 2)
        self.assertEqual(dev_org["open_count"], 4)
        self.assertEqual(dev_org["display_total"], 7)
        self.assertIn("기간 완료 + 현재 열린", dev_org["display_total_label"])

        # 3. Verify businesses[].measures[] better + reading_count + >=3 recent_readings gate
        bu = next(b for b in ov["businesses"] if b["id"] == biz_up)
        bd = next(b for b in ov["businesses"] if b["id"] == biz_down)
        self.assertEqual(bu["measures"][0]["better"], "up")
        self.assertEqual(bu["measures"][0]["reading_count"], 3)
        self.assertEqual([r["value"] for r in bu["measures"][0]["recent_readings"]], [1100, 1450, 1824])
        self.assertEqual(bd["measures"][0]["better"], "down")
        self.assertEqual(bd["measures"][0]["reading_count"], 2)
        self.assertEqual(bd["measures"][0]["recent_readings"], [])

        # 4. Verify operations.queue_age_histogram + age_bucket filter parity
        hist = ov["operations"]["queue_age_histogram"]
        self.assertEqual(hist["human"]["total"], 5)
        self.assertEqual(hist["bot"]["total"], 5)
        self.assertEqual(hist["bot"]["online_count"], 3)
        self.assertEqual(hist["bot"]["offline_count"], 2)
        self.assertEqual(hist["orphan"]["total"], 2)

        for bkey in ("lt1h", "1_6h", "6_24h", "1_3d", "gt3d"):
            st, h_filt = self.h.req("GET", f"/api/queues/human-unread?age_bucket={bkey}")
            self.assertEqual(st, 200, h_filt)
            self.assertEqual([it["message_id"] for it in h_filt["items"]], [msg_ids["human"][bkey]])
            st, b_filt = self.h.req("GET", f"/api/queues/bot-delivery?age_bucket={bkey}")
            self.assertEqual(st, 200, b_filt)
            self.assertEqual([it["message_id"] for it in b_filt["items"]], [msg_ids["bot"][bkey]])
            expected_orphans = [msg_ids["orphan"][bkey]] if bkey in msg_ids["orphan"] else []
            self.assertEqual([it["message_id"] for it in b_filt["orphans"]], expected_orphans)

        # Invalid age_bucket or age_as_of returns HTTP 400
        st, bad = self.h.req("GET", "/api/queues/human-unread?age_bucket=bogus")
        self.assertEqual(st, 400, bad)
        st, bad_asof = self.h.req("GET", "/api/queues/human-unread?age_bucket=lt1h&age_as_of=not-a-timestamp")
        self.assertEqual(st, 400, bad_asof)
        st, bad_bot_asof = self.h.req("GET", "/api/queues/bot-delivery?age_bucket=lt1h&age_as_of=bad-iso")
        self.assertEqual(st, 400, bad_bot_asof)

    def test_v4c_queue_age_as_of_clock_boundary_pagination_and_live_ack(self) -> None:
        """Verify 1h (3598s -> >3600s) and 24h (86398s -> >86400s) age_as_of snapshot stability,
        disjoint multi-page pagination, and live delivered=0 honesty after real ack."""
        st, human = self.h.req("POST", "/api/peers", {"alias": "대표경계", "role": "human", "summary": "CEO"})
        self.assertEqual(st, 201, human)
        human_id = str(human["id"])

        st, bot = self.h.req("POST", "/register", {
            "pid": 63199, "cwd": "/tmp", "git_root": None, "tty": None,
            "summary": "Clock Boundary Bot", "logical_name": "경계봇",
        })
        self.assertEqual(st, 200, bot)
        bot_id = str(bot["id"])

        now_utc = datetime.now(timezone.utc)
        conn = sqlite3.connect(self.h.db_path, timeout=5)
        try:
            # 1h boundary messages: 3598s ago (will cross 3600s after 2.5s!) + 100s ago (for 2-page pagination)
            m_1h_edge = int(conn.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) "
                "VALUES (?, ?, '1시간 경계 메시지', ?, 0, '경계봇', 'peer', 'grp:edge')",
                (bot_id, human_id, _iso(now_utc - timedelta(seconds=3598))),
            ).lastrowid)
            m_1h_fresh = int(conn.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) "
                "VALUES (?, ?, '1시간 내 최신 메시지', ?, 0, '경계봇', 'peer', 'grp:edge')",
                (bot_id, human_id, _iso(now_utc - timedelta(seconds=100))),
            ).lastrowid)
            # 24h boundary bot message: 86398s ago (will cross 86400s after 2.5s!)
            m_24h_edge = int(conn.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) "
                "VALUES (?, ?, '24시간 경계 봇 메시지', ?, 0, '대표경계', 'peer', 'grp:edge')",
                (human_id, bot_id, _iso(now_utc - timedelta(seconds=86398))),
            ).lastrowid)
            conn.commit()
        finally:
            conn.close()

        # Fetch overview immediately while 3598s < 3600s and 86398s < 86400s
        st, ov = self.h.req("GET", "/api/executive-overview?window=7d")
        self.assertEqual(st, 200, ov)
        hist = ov["operations"]["queue_age_histogram"]
        as_of_iso = hist["as_of_iso"]
        self.assertTrue(as_of_iso)
        h_buckets = {b["key"]: b["count"] for b in hist["human"]["buckets"]}
        b_buckets = {b["key"]: b["count"] for b in hist["bot"]["buckets"]}
        self.assertEqual(h_buckets["lt1h"], 2)
        self.assertEqual(b_buckets["6_24h"], 1)

        # Wait 2.5s so live clock crosses BOTH 3600s (1h) AND 86400s (24h)!
        time.sleep(2.5)

        # Without age_as_of: live clock shifted the edge messages into 1_6h and 1_3d
        st, h_live = self.h.req("GET", "/api/queues/human-unread?age_bucket=lt1h")
        self.assertEqual(st, 200, h_live)
        self.assertEqual([it["message_id"] for it in h_live["items"]], [m_1h_fresh])
        st, b_live = self.h.req("GET", "/api/queues/bot-delivery?age_bucket=6_24h")
        self.assertEqual(st, 200, b_live)
        self.assertEqual([it["message_id"] for it in b_live["items"]], [])

        # WITH age_as_of pinned to overview snapshot: ZERO clock-boundary drift!
        st, h_pinned = self.h.req("GET", f"/api/queues/human-unread?age_bucket=lt1h&age_as_of={as_of_iso}")
        self.assertEqual(st, 200, h_pinned)
        self.assertEqual(h_pinned["age_as_of_iso"], as_of_iso)
        self.assertEqual(sorted(it["message_id"] for it in h_pinned["items"]), sorted([m_1h_edge, m_1h_fresh]))

        st, b_pinned = self.h.req("GET", f"/api/queues/bot-delivery?age_bucket=6_24h&age_as_of={as_of_iso}")
        self.assertEqual(st, 200, b_pinned)
        self.assertEqual(b_pinned["age_as_of_iso"], as_of_iso)
        self.assertEqual([it["message_id"] for it in b_pinned["items"]], [m_24h_edge])

        # Multi-page pagination with pinned age_as_of returns consistent disjoint pages (zero drops/duplicates)
        st, p1 = self.h.req("GET", f"/api/queues/human-unread?age_bucket=lt1h&age_as_of={as_of_iso}&limit=1&offset=0")
        self.assertEqual(st, 200, p1)
        st, p2 = self.h.req("GET", f"/api/queues/human-unread?age_bucket=lt1h&age_as_of={as_of_iso}&limit=1&offset=1")
        self.assertEqual(st, 200, p2)
        p1_ids = [it["message_id"] for it in p1["items"]]
        p2_ids = [it["message_id"] for it in p2["items"]]
        self.assertEqual(len(p1_ids), 1)
        self.assertEqual(len(p2_ids), 1)
        self.assertEqual(set(p1_ids) & set(p2_ids), set())
        self.assertEqual(sorted(p1_ids + p2_ids), sorted([m_1h_edge, m_1h_fresh]))

        # Live delivery state honesty: actually acking m_1h_edge removes it immediately even with age_as_of!
        st, ack_res = self.h.req("POST", "/api/queues/human-unread/ack", {"confirm": True, "message_ids": [m_1h_edge]})
        self.assertEqual(st, 200, ack_res)
        self.assertEqual(ack_res["acked_count"], 1)
        st, h_after_ack = self.h.req("GET", f"/api/queues/human-unread?age_bucket=lt1h&age_as_of={as_of_iso}")
        self.assertEqual(st, 200, h_after_ack)
        self.assertEqual([it["message_id"] for it in h_after_ack["items"]], [m_1h_fresh])


class ExecV4cPhase1ChromeTests(live.BoardTopicColorLiveChromeTests):
    """Live headless Chrome E2E verification + WCAG AA contrast + 0 overflow + 6 screenshots."""

    test_real_chrome_screenshots_board_list_schedule_and_popover = None  # inherited harness only

    def setUp(self) -> None:
        SHOT_DIR.mkdir(parents=True, exist_ok=True)

    def js(self, expr: str) -> Any:
        return self.cdp.evaluate(self.session, expr)

    def viewport(self, w: int, h: int, mobile: bool = False) -> None:
        self.cdp.command("Emulation.setDeviceMetricsOverride", {
            "width": w, "height": h, "deviceScaleFactor": 1, "mobile": mobile,
        }, session_id=self.session)
        time.sleep(0.25)

    def theme(self, mode: str) -> None:
        if mode == "light":
            self.js("document.documentElement.dataset.theme = 'light'")
        else:
            self.js("delete document.documentElement.dataset.theme")
        time.sleep(0.18)

    def shot(self, name: str) -> Path:
        out = SHOT_DIR / name
        self._screenshot(out)
        self.assertTrue(out.exists() and out.stat().st_size > 10_000, f"Screenshot missing/empty: {out}")
        return out

    def _sqlite_insert(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            cur = conn.execute(sql, params)
            rid = int(cur.lastrowid)
            conn.commit()
            return rid
        finally:
            conn.close()

    def _seed_v4c_company(self) -> dict[str, Any]:
        for tbl in (
            "messages", "tasks", "bot_schedules", "human_approvals", "person_questions",
            "org_review_cases", "hub_open_incidents", "peer_state_spans", "peer_state_daily",
            "company_readings", "company_bets", "company_cycles", "company_measures",
            "company_units",
        ):
            try:
                self._sqlite_exec(f"DELETE FROM {tbl}")
            except Exception:
                pass
        self._sqlite_exec("DELETE FROM peers WHERE id != 'hubbot'")

        now = datetime.now(timezone.utc)
        now_kst = now.astimezone(KST)
        now_s = _iso(now)

        st, human = self._req("POST", "/api/peers", {"alias": "대표", "role": "human", "summary": "CEO"})
        self.assertEqual(st, 201, human)
        human_id = str(human["id"])

        st, b1 = self._req("POST", "/register", {
            "pid": 64001, "cwd": "/tmp", "git_root": None, "tty": None,
            "summary": "유튜브 실행 봇", "logical_name": "유튜브봇",
        })
        self.assertEqual(st, 200, b1)
        bot_yt = str(b1["id"])

        st, b2 = self._req("POST", "/register", {
            "pid": 64002, "cwd": "/tmp", "git_root": None, "tty": None,
            "summary": "제품 개발 봇", "logical_name": "개발봇",
        })
        self.assertEqual(st, 200, b2)
        bot_dev = str(b2["id"])

        st, b3 = self._req("POST", "/api/peers", {"alias": "오프봇", "role": "worker", "summary": "오프라인"})
        self.assertEqual(st, 201, b3)
        bot_off = str(b3["id"])
        self._sqlite_exec("UPDATE peers SET status = 'offline' WHERE id = ?", (bot_off,))

        # Organizations
        org_dev = self._sqlite_insert(
            "INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at) "
            "VALUES ('default', NULL, '제품 개발', 'org', '핵심 제품 실행', '', ?, 'active', 7, ?, ?)",
            (json.dumps({"lead": bot_dev}), now_s, now_s),
        )
        org_yt = self._sqlite_insert(
            "INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at) "
            "VALUES ('default', NULL, '유튜브팀', 'org', '콘텐츠 제작', '', ?, 'active', 7, ?, ?)",
            (json.dumps({"lead": bot_yt}), now_s, now_s),
        )

        # Businesses: 1) up + >=3 readings (sparkline!), 2) down + over target (red!), 3) down + within target, 4) unconfirmed target
        biz_yt = self._sqlite_insert(
            "INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at) "
            "VALUES ('default', NULL, '유튜브', 'business', '28일 조회 5,000회 달성', '', '{}', 'active', 7, ?, ?)",
            (now_s, now_s),
        )
        biz_ops = self._sqlite_insert(
            "INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at) "
            "VALUES ('default', NULL, '시스템 운영', 'business', '주간 누르는 카드 40장 이하', '', '{}', 'active', 7, ?, ?)",
            (now_s, now_s),
        )
        biz_sub = self._sqlite_insert(
            "INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at) "
            "VALUES ('default', NULL, '구독과 혜택', 'business', '월 구독료 10만원 이내', '', '{}', 'active', 7, ?, ?)",
            (now_s, now_s),
        )
        biz_game = self._sqlite_insert(
            "INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at) "
            "VALUES ('default', NULL, '게임', 'business', '초기 출시 검증', '', '{}', 'active', 7, ?, ?)",
            (now_s, now_s),
        )

        m_yt = self._sqlite_insert(
            "INSERT INTO company_measures (hub_id, unit_id, name, unit, kind, better, window, source, how, reader_bot_id, target, target_by, target_state, active, created_at, updated_at) "
            "VALUES ('default', ?, '28일 조회', '회', 'result', 'up', '28d', 'bot', 'api', ?, 5000, '2027-01-15', 'confirmed', 1, ?, ?)",
            (biz_yt, bot_yt, now_s, now_s),
        )
        for idx, val in enumerate((920, 1280, 1510, 1824)):
            self._sqlite_exec(
                "INSERT INTO company_readings (hub_id, measure_id, value, note, read_at, source_ref, by_id, created_at) "
                "VALUES ('default', ?, ?, '', ?, ?, ?, ?)",
                (m_yt, val, _iso(now - timedelta(days=4 - idx)), f"yt-{idx}", bot_yt, now_s),
            )

        m_ops = self._sqlite_insert(
            "INSERT INTO company_measures (hub_id, unit_id, name, unit, kind, better, window, source, how, reader_bot_id, target, target_by, target_state, active, created_at, updated_at) "
            "VALUES ('default', ?, '주간 누르는 카드', '장', 'result', 'down', '7d', 'hub', 'count', '', 40, '2027-01-15', 'confirmed', 1, ?, ?)",
            (biz_ops, now_s, now_s),
        )
        self._sqlite_exec(
            "INSERT INTO company_readings (hub_id, measure_id, value, note, read_at, source_ref, by_id, created_at) "
            "VALUES ('default', ?, 141, '', ?, 'ops-0', 'hubbot', ?)",
            (m_ops, _iso(now - timedelta(hours=3)), now_s),
        )

        m_sub = self._sqlite_insert(
            "INSERT INTO company_measures (hub_id, unit_id, name, unit, kind, better, window, source, how, reader_bot_id, target, target_by, target_state, active, created_at, updated_at) "
            "VALUES ('default', ?, '한 달 구독료', '원', 'result', 'down', 'now', 'bot', 'manual', ?, 100000, '2027-01-31', 'confirmed', 1, ?, ?)",
            (biz_sub, bot_dev, now_s, now_s),
        )
        self._sqlite_exec(
            "INSERT INTO company_readings (hub_id, measure_id, value, note, read_at, source_ref, by_id, created_at) "
            "VALUES ('default', ?, 74000, '', ?, 'sub-0', ?, ?)",
            (m_sub, _iso(now - timedelta(hours=5)), bot_dev, now_s),
        )

        m_game = self._sqlite_insert(
            "INSERT INTO company_measures (hub_id, unit_id, name, unit, kind, better, window, source, how, reader_bot_id, target, target_by, target_state, active, created_at, updated_at) "
            "VALUES ('default', ?, '판매 매출', '원', 'result', 'up', 'now', 'bot', 'manual', ?, NULL, '', 'proposed', 1, ?, ?)",
            (biz_game, bot_dev, now_s, now_s),
        )
        self._sqlite_exec(
            "INSERT INTO company_readings (hub_id, measure_id, value, note, read_at, source_ref, by_id, created_at) "
            "VALUES ('default', ?, 0, '', ?, 'game-0', ?, ?)",
            (m_game, _iso(now - timedelta(hours=2)), bot_dev, now_s),
        )

        # Completed tasks across KST days (leave D-1 with 0 tasks to test measured 0!)
        d2_kst = (now_kst - timedelta(days=2)).replace(hour=15, minute=0, second=0, microsecond=0)
        d3_kst = (now_kst - timedelta(days=3)).replace(hour=12, minute=0, second=0, microsecond=0)
        d5_kst = (now_kst - timedelta(days=5)).replace(hour=16, minute=0, second=0, microsecond=0)
        d1_key = (now_kst - timedelta(days=1)).strftime("%Y-%m-%d")
        d2_key = d2_kst.strftime("%Y-%m-%d")

        d2_ids: list[int] = []
        for idx in range(3):
            tid = self._sqlite_insert(
                "INSERT INTO tasks (title, description, status, priority, assignees_json, created_by, org_unit_id, business_unit_id, created_at, updated_at, completed_at) "
                "VALUES (?, '', 'done', 'medium', ?, 'hubbot', ?, ?, ?, ?, ?)",
                (f"v4c D-2 완료 #{idx + 1}", json.dumps([bot_dev]), org_dev, biz_ops, _iso(d2_kst - timedelta(hours=2)), _iso(d2_kst), _iso(d2_kst + timedelta(minutes=idx * 5))),
            )
            d2_ids.append(tid)
        # 1 completed_at IS NULL task whose updated_at lands on D-2 -> MUST NOT appear in D-2 bucket, ONLY in unconfirmed pill!
        unconfirmed_id = self._sqlite_insert(
            "INSERT INTO tasks (title, description, status, priority, assignees_json, created_by, org_unit_id, business_unit_id, created_at, updated_at, completed_at) "
            "VALUES ('v4c 완료일 미확정 업무', '', 'done', 'medium', ?, 'hubbot', ?, ?, ?, ?, NULL)",
            (json.dumps([bot_dev]), org_dev, biz_ops, _iso(d2_kst - timedelta(hours=1)), _iso(d2_kst + timedelta(minutes=25))),
        )
        for idx in range(2):
            self._sqlite_exec(
                "INSERT INTO tasks (title, description, status, priority, assignees_json, created_by, org_unit_id, business_unit_id, created_at, updated_at, completed_at) "
                "VALUES (?, '', 'done', 'medium', ?, 'hubbot', ?, ?, ?, ?, ?)",
                (f"v4c D-3 완료 #{idx + 1}", json.dumps([bot_yt]), org_yt, biz_yt, _iso(d3_kst - timedelta(hours=1)), _iso(d3_kst), _iso(d3_kst)),
            )
        self._sqlite_exec(
            "INSERT INTO tasks (title, description, status, priority, assignees_json, created_by, org_unit_id, created_at, updated_at, completed_at) "
            "VALUES ('v4c D-5 완료', '', 'done', 'low', ?, 'hubbot', ?, ?, ?, ?)",
            (json.dumps([bot_dev]), org_dev, _iso(d5_kst - timedelta(hours=1)), _iso(d5_kst), _iso(d5_kst)),
        )

        # Open tasks: dev has larger total than yt (so bar scale differs cleanly!)
        # Dev: 3 in_progress (1 overdue), 1 review, 1 queued (all dual-linked for matrix heatmap!)
        for idx in range(3):
            due = _iso(now - timedelta(hours=6)) if idx == 0 else _iso(now + timedelta(days=2))
            self._sqlite_exec(
                "INSERT INTO tasks (title, description, status, priority, assignees_json, created_by, due_at, org_unit_id, business_unit_id, created_at, updated_at) "
                "VALUES (?, '', 'in_progress', 'high', ?, 'hubbot', ?, ?, ?, ?, ?)",
                (f"제품 개발 진행 #{idx + 1}", json.dumps([bot_dev]), due, org_dev, biz_ops, now_s, now_s),
            )
        self._sqlite_exec(
            "INSERT INTO tasks (title, description, status, priority, assignees_json, created_by, org_unit_id, business_unit_id, created_at, updated_at) "
            "VALUES ('제품 개발 검토', '', 'review', 'medium', ?, 'hubbot', ?, ?, ?, ?)",
            (json.dumps([bot_dev]), org_dev, biz_sub, now_s, now_s),
        )
        self._sqlite_exec(
            "INSERT INTO tasks (title, description, status, priority, assignees_json, created_by, org_unit_id, created_at, updated_at) "
            "VALUES ('제품 개발 대기', '', 'queued', 'low', ?, 'hubbot', ?, ?, ?)",
            (json.dumps([bot_dev]), org_dev, now_s, now_s),
        )
        # YT: 1 in_progress, 1 queued (smaller bar than dev)
        self._sqlite_exec(
            "INSERT INTO tasks (title, description, status, priority, assignees_json, created_by, org_unit_id, business_unit_id, created_at, updated_at) "
            "VALUES ('유튜브 편집 진행', '', 'in_progress', 'medium', ?, 'hubbot', ?, ?, ?, ?)",
            (json.dumps([bot_yt]), org_yt, biz_yt, now_s, now_s),
        )
        self._sqlite_exec(
            "INSERT INTO tasks (title, description, status, priority, assignees_json, created_by, org_unit_id, created_at, updated_at) "
            "VALUES ('유튜브 기획 대기', '', 'queued', 'low', ?, 'hubbot', ?, ?, ?)",
            (json.dumps([bot_yt]), org_yt, now_s, now_s),
        )

        # Queue age histogram rows (human, bot online+offline, orphan across buckets)
        human_1_3d_ids: list[int] = []
        for idx in range(3):
            mid = self._sqlite_insert(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) "
                "VALUES (?, ?, ?, ?, 0, '개발봇', 'peer', 'grp:ops')",
                (bot_dev, human_id, f"사람 미확인 1-3일 #{idx + 1}", _iso(now - timedelta(days=2, hours=idx))),
            )
            human_1_3d_ids.append(mid)
        self._sqlite_exec(
            "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) "
            "VALUES (?, ?, '사람 미확인 1시간 미만', ?, 0, '유튜브봇', 'peer', 'grp:yt')",
            (bot_yt, human_id, _iso(now - timedelta(minutes=20))),
        )

        bot_1_6h_ids: list[int] = []
        for idx in range(2):
            mid = self._sqlite_insert(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) "
                "VALUES (?, ?, ?, ?, 0, '대표', 'peer', 'grp:ops')",
                (human_id, bot_dev, f"온라인봇 정체 1-6h #{idx + 1}", _iso(now - timedelta(hours=2 + idx))),
            )
            bot_1_6h_ids.append(mid)
        self._sqlite_exec(
            "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) "
            "VALUES (?, ?, '오프라인봇 대기 3일+', ?, 0, '대표', 'peer', ?)",
            (human_id, bot_off, _iso(now - timedelta(days=4)), f"direct:{bot_off}"),
        )

        orphan_gt3d_ids: list[int] = []
        for idx in range(2):
            mid = self._sqlite_insert(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, room_id) "
                "VALUES (?, 'dashboard', ?, ?, 0, '개발봇', 'peer', NULL)",
                (bot_dev, f"레거시 고아 3일+ #{idx + 1}", _iso(now - timedelta(days=5, hours=idx))),
            )
            orphan_gt3d_ids.append(mid)

        # Partial observed activity spans (today only -> unmeasured slots exist!)
        self._sqlite_exec("DELETE FROM peer_state_spans")
        now_ms = int(now.timestamp() * 1000)
        self._sqlite_exec(
            "INSERT INTO peer_state_spans (hub_id, peer_id, state, source, started_at_ms, ended_at_ms, last_confirmed_at_ms) "
            "VALUES ('default', ?, 'working', 'reported', ?, ?, ?)",
            (bot_dev, now_ms - 3 * 3_600_000, now_ms - 1 * 3_600_000, now_ms - 1 * 3_600_000),
        )
        self._sqlite_exec(
            "INSERT INTO peer_state_spans (hub_id, peer_id, state, source, started_at_ms, ended_at_ms, last_confirmed_at_ms) "
            "VALUES ('default', ?, 'idle', 'reported', ?, NULL, ?)",
            (bot_dev, now_ms - 1 * 3_600_000, now_ms),
        )

        return {
            "org_dev": org_dev,
            "org_yt": org_yt,
            "biz_yt": biz_yt,
            "biz_ops": biz_ops,
            "biz_game": biz_game,
            "d1_key": d1_key,
            "d2_key": d2_key,
            "d2_ids": d2_ids,
            "unconfirmed_id": unconfirmed_id,
            "human_1_3d_ids": human_1_3d_ids,
            "bot_1_6h_ids": bot_1_6h_ids,
            "orphan_gt3d_ids": orphan_gt3d_ids,
        }

    def _navigate_home(self, theme_mode: str = "light") -> None:
        self.cdp.command("Page.navigate", {"url": self.base + "/dashboard"}, session_id=self.session)
        self._wait_js_cls("document.readyState === 'complete'")
        self.js(
            f"try{{localStorage.setItem('peers_bridge.lang','ko');"
            f"localStorage.setItem('peers_bridge.theme','{theme_mode}');"
            f"localStorage.setItem('peers_bridge.onboardingDismissed','1');"
            f"localStorage.setItem('peers_bridge.reducedMotion','1');"
            f"localStorage.setItem('peers_bridge.instrumentsCollapsed','0');}}catch{{}}"
        )
        self.cdp.command("Page.navigate", {"url": self.base + "/dashboard"}, session_id=self.session)
        self._wait_js_cls(
            "document.readyState === 'complete'"
            " && document.body && document.body.classList.contains('overview-mode')"
            " && !!document.querySelector('#execKpiStrip[data-v4c-row1=\"unified-4card\"]')"
            " && !!window.execV4State && !!window.execV4State.data && !window.execV4State.data._fallback"
        )
        self.theme(theme_mode)
        time.sleep(0.3)

    def test_v4c_phase1_charts_e2e_contrast_overflow_and_screenshots(self) -> None:
        ctx = self._seed_v4c_company()
        self.viewport(1440, 900)
        self._navigate_home("light")

        # --- 1. Structural & SSOT Verification of all 5 Phase-1 Charts + Phase-2 Gates ---
        audit = json.loads(self.js("""JSON.stringify((() => {
            const d = window.execV4State.data;
            const donutSvgs = document.querySelectorAll('[data-v4c-donut-svg]');
            const donutSlices = [...document.querySelectorAll('#execV4cOpenDonutChart [data-v4c-donut-slice]')].map(e => ({
                k: e.dataset.v4cDonutSlice,
                c: Number(e.dataset.v4cCount),
                p: Number(e.dataset.v4cPct),
            }));
            const linePts = [...document.querySelectorAll('#execV4cCompletionChart [data-v4c-bucket-key]')].map(e => ({
                k: e.dataset.v4cBucketKey,
                c: Number(e.dataset.v4cBucketCount),
                partial: e.dataset.v4cPartial === 'true',
                measured: e.dataset.v4cMeasured === 'true',
                aria: e.getAttribute('aria-label') || '',
            }));
            const orgBars = [...document.querySelectorAll('#execPanelOrg [data-v4c-org-bar]')].map(e => ({
                k: e.dataset.v4cOrgBar,
                tot: Number(e.dataset.v4cDisplayTotal),
                scale: Number(e.dataset.v4cScalePct),
            }));
            const orgSumTxt = document.querySelector('#execPanelOrg [data-v4c-org-sum-row]')?.textContent || '';
            const bizBullets = [...document.querySelectorAll('#execPanelBusiness [data-v4c-chart="biz-bullet"]')].map(e => ({
                key: e.dataset.execKey,
                better: e.dataset.v4cBetter,
                confirmed: e.dataset.v4cTargetConfirmed === 'true',
                hasTargetLine: !!e.querySelector('[data-v4c-target-line]'),
                omittedTarget: !!e.querySelector('[data-v4c-target-omitted]'),
                hasSparkline: !!e.querySelector('[data-v4c-sparkline="rendered"]'),
                gatedSparkline: !!e.querySelector('[data-v4c-sparkline="gated"]'),
            }));
            const histGroups = [...document.querySelectorAll('#execPanelOps [data-v4c-hist-group]')].map(e => ({
                g: e.dataset.v4cHistGroup,
                rows: [...e.querySelectorAll('[data-v4c-age-bucket]')].map(r => ({b: r.dataset.v4cAgeBucket, c: Number(r.dataset.v4cBucketCount)})),
            }));
            const matrixCells = [...document.querySelectorAll('#execPanelMatrix .exec-matrix-cell')].map(e => e.dataset.v4cHmTone || '');
            const actUnitTxt = document.querySelector('#execPanelActivity [data-v4c-unit-sep]')?.textContent || '';
            const row1Cards = [...document.querySelectorAll('#execKpiStrip .v4c-row1-card')].map(e => {
                const r = e.getBoundingClientRect();
                return {t: Math.round(r.top), b: Math.round(r.bottom), h: Math.round(r.height)};
            });
            const legacyKpiTiles = document.querySelectorAll('.exec-kpi-tile').length;
            const opsPanelR = document.getElementById('execPanelOps').getBoundingClientRect();
            const opsHistR = document.querySelector('#execPanelOps [data-v4c-chart="ops-age-histogram"]').getBoundingClientRect();
            const bottomTops = ['#execPanelMatrix', '#ovCardDecisions', '#execPanelActivity'].map(
                s => Math.round(document.querySelector(s).getBoundingClientRect().top)
            );
            const unconfirmedBtnTxt = document.querySelector('#execV4cCompletionChart [data-v4c-unconfirmed-btn]')?.textContent || '';
            return {
                doneInWin: d.kpis.tasks.done_in_window,
                verifiedTotal: d.kpis.tasks.completion_series.verified_total,
                unconfirmedCount: d.kpis.tasks.completion_series.unconfirmed_count,
                openTotal: d.kpis.tasks.open,
                donutCount: donutSvgs.length,
                donutSlices,
                overdueSeparate: !!document.querySelector('#execV4cOpenDonutChart [data-v4c-overdue-separate="1"]'),
                overdueBtnCount: Number(document.querySelector('#execV4cOpenDonutChart [data-v4c-donut-overdue]')?.dataset.v4cDonutOverdue || -1),
                linePts,
                orgBars,
                orgSumTxt,
                bizBullets,
                histGroups,
                matrixCells,
                actUnitTxt,
                row1Cards,
                legacyKpiTiles,
                opsClipped: opsHistR.bottom > opsPanelR.bottom + 2,
                bottomTops,
                unconfirmedBtnTxt,
            };
        })())"""))

        # Unified 4-Card Row 1 + 1440x900 1-Screen Density Assertions
        self.assertEqual(audit["legacyKpiTiles"], 0, "Duplicate 6-KPI row MUST NOT exist above Row 1!")
        self.assertEqual(len(audit["row1Cards"]), 4, "Unified Row 1 must contain exactly 4 equal-height cards!")
        for card_r in audit["row1Cards"][1:]:
            self.assertAlmostEqual(card_r["t"], audit["row1Cards"][0]["t"], delta=2)
            self.assertAlmostEqual(card_r["b"], audit["row1Cards"][0]["b"], delta=2)
        self.assertFalse(audit["opsClipped"], "03 Ops age histogram MUST NOT be clipped!")
        for bt in audit["bottomTops"]:
            self.assertLess(bt, 820, f"Bottom row (04 Activity / 05 Matrix / Decisions) must start inside 1440x900 (y < 820), got {audit['bottomTops']}")

        # Chart ① assertions (confirmed completed_at ONLY in line; unconfirmed pill separate!)
        self.assertEqual(sum(p["c"] for p in audit["linePts"]), audit["verifiedTotal"])
        self.assertEqual(audit["verifiedTotal"], 6)
        self.assertEqual(audit["unconfirmedCount"], 1)
        self.assertEqual(audit["doneInWin"], 7)
        self.assertIn("완료일 미확정 1건 별도", audit["unconfirmedBtnTxt"])
        self.assertGreaterEqual(len(audit["linePts"]), 7)
        pt_d1 = next(p for p in audit["linePts"] if p["k"] == ctx["d1_key"])
        self.assertEqual(pt_d1["c"], 0)
        self.assertTrue(pt_d1["measured"])
        self.assertTrue(all(len(p["aria"]) > 5 for p in audit["linePts"]))

        # Chart ② assertions (strictly 1 donut, exact counts, overdue strictly outside)
        self.assertEqual(audit["donutCount"], 1, "Dashboard MUST contain strictly ONE donut chart!")
        self.assertEqual(sum(s["c"] for s in audit["donutSlices"]), audit["openTotal"])
        self.assertTrue(audit["overdueSeparate"])
        self.assertEqual(audit["overdueBtnCount"], 1)

        # Chart ③ assertions (proportional scaling + honest display sum footer)
        bar_dev = next(b for b in audit["orgBars"] if b["k"] == str(ctx["org_dev"]))
        bar_yt = next(b for b in audit["orgBars"] if b["k"] == str(ctx["org_yt"]))
        self.assertGreater(bar_dev["tot"], bar_yt["tot"])
        self.assertAlmostEqual(bar_dev["scale"], 100.0, delta=0.5)
        self.assertLess(bar_yt["scale"], 60.0)
        self.assertIn("기간 완료 + 현재 열린", audit["orgSumTxt"])
        self.assertIn(f"완 {audit['doneInWin']}", audit["orgSumTxt"])
        self.assertIn(f"{audit['openTotal']}", audit["orgSumTxt"])

        # Chart ④ assertions (up vs down, unconfirmed omitted, >=3 readings sparkline vs <3 gated)
        b_yt_bullet = next(b for b in audit["bizBullets"] if b["key"] == f"biz-result:{ctx['biz_yt']}")
        b_ops_bullet = next(b for b in audit["bizBullets"] if b["key"] == f"biz-result:{ctx['biz_ops']}")
        b_game_bullet = next(b for b in audit["bizBullets"] if b["key"] == f"biz-result:{ctx['biz_game']}")
        self.assertEqual(b_yt_bullet["better"], "up")
        self.assertTrue(b_yt_bullet["hasTargetLine"])
        self.assertTrue(b_yt_bullet["hasSparkline"], "Business with 4 readings MUST render conditional mini sparkline")
        self.assertEqual(b_ops_bullet["better"], "down")
        self.assertTrue(b_ops_bullet["hasTargetLine"])
        self.assertFalse(b_ops_bullet["hasSparkline"], "Business with 1 reading MUST NOT render fake sparkline")
        self.assertTrue(b_ops_bullet["gatedSparkline"])
        self.assertFalse(b_game_bullet["confirmed"])
        self.assertFalse(b_game_bullet["hasTargetLine"])
        self.assertTrue(b_game_bullet["omittedTarget"])

        # Chart ⑤ assertions (human, bot, orphan strictly separated)
        self.assertEqual([g["g"] for g in audit["histGroups"]], ["human", "bot", "orphan"])
        # Phase 2 gates: Matrix has --teal heatmap tone when >=1 linked cell exists; Activity separates wall-clock vs bot-hours
        self.assertTrue(any(t.startswith("v4c-hm-t") for t in audit["matrixCells"]), f"Expected teal heatmap cell tones, got {audit['matrixCells']}")
        self.assertIn("벽시계 관측", audit["actUnitTxt"])
        self.assertIn("봇·시간", audit["actUnitTxt"])

        # --- 2. WCAG AA Contrast >= 4.5:1 + Zero Horizontal Overflow across 1440 / 768 / 390 x Light / Dark + 5 Screenshots ---
        contrast_selectors = (
            ".v4c-big-val, .v4c-line-sub, .v4c-line-note, .v4c-donut-leg-btn, .v4c-donut-pct, .v4c-donut-sep-lbl, "
            ".v4c-org-tot, .v4c-cnt-btn, .v4c-sum-nums, .v4c-win-badge, .v4c-dir-badge, .v4c-bullet-tgt-txt, "
            ".v4c-reading-gate, .v4c-hist-title, .v4c-hist-meta, .v4c-hist-lbl, .v4c-hist-cnt, .v4c-act-unit-item, "
            ".exec-matrix-cell, .exec-tag"
        )
        matrix_checks = [
            (1440, 900, False, "light", "v4c-desktop-light-1440x900.png"),
            (1440, 900, False, "dark", "v4c-desktop-dark-1440x900.png"),
            (768, 900, False, "light", "v4c-tablet-light-768x900.png"),
            (768, 900, False, "dark", None),
            (390, 844, True, "light", "v4c-mobile-light-390x844.png"),
            (390, 844, True, "dark", "v4c-mobile-dark-390x844.png"),
        ]
        for vw, vh, mob, th, shot_name in matrix_checks:
            self.viewport(vw, vh, mobile=mob)
            self.theme(th)
            if mob:
                self.js("(() => { const ch = document.querySelector('.chrome'); if (ch && !ch.classList.contains('instruments-collapsed')) document.getElementById('toggleInstruments')?.click(); })()")
            else:
                self.js("(() => { const ch = document.querySelector('.chrome'); if (ch && ch.classList.contains('instruments-collapsed')) document.getElementById('toggleInstruments')?.click(); })()")
            self.js("(() => { const s = document.getElementById('homeOverviewSpace'); if (s) s.scrollTop = 0; window.scrollTo(0, 0); })()")
            time.sleep(0.2)
            ovf = json.loads(self.js("JSON.stringify({sw: document.documentElement.scrollWidth, iw: window.innerWidth})"))
            self.assertLessEqual(ovf["sw"], ovf["iw"] + 1, f"Horizontal overflow at {vw}x{vh} {th}: {ovf}")
            ratios = json.loads(self.js(f"JSON.stringify({CONTRAST_JS}('{contrast_selectors}'))"))
            failing = {k: round(v, 2) for k, v in ratios.items() if v < 4.5}
            self.assertEqual(failing, {}, f"WCAG AA contrast < 4.5 at {vw}x{vh} {th}: {failing}")
            if shot_name:
                self.shot(shot_name)

        # --- 3. Interactive Chart Click -> Full-Width #execDetailSpace Drilldowns ---
        self.viewport(1440, 900, mobile=False)
        self.theme("light")

        # 3a. Chart ① click D-2 bucket -> opens full-width #detail/tasks with ONLY confirmed D-2 task IDs (ZERO fallback!)
        self.js(f"document.querySelector('#execV4cCompletionChart button[data-v4c-bucket-key=\"{ctx['d2_key']}\"]').click()")
        self._wait_js_cls(
            "!document.getElementById('execDetailSpace').hidden"
            " && document.querySelector('#execDetailSpace [data-exec-tasks-scope=\"kpi_tasks\"]')?.dataset.execTasksLoaded === 'true'"
        )
        d2_dom_ids = json.loads(self.js("JSON.stringify([...document.querySelectorAll('#execDetailSpace [data-exec-task-id]')].map(e => Number(e.dataset.execTaskId)))"))
        self.assertEqual(sorted(d2_dom_ids), sorted(ctx["d2_ids"]))
        self.assertNotIn(ctx["unconfirmed_id"], d2_dom_ids)
        self.assertGreaterEqual(float(self.js("document.getElementById('execDetailSpace').getBoundingClientRect().width")), 1440 * 0.85)
        self.assertIsNotNone(self.js("document.querySelector('#execDetailSpace [data-exec-clear-bucket]')"))
        self.shot("v4c-click-drilldown-1440x900.png")
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js_cls("document.getElementById('execDetailSpace').hidden")

        # 3a-2. Chart ① click "완료일 미확정 1건 별도" -> opens full-width #detail/tasks with ONLY unconfirmed task ID + removable chip!
        self.js("document.querySelector('#execV4cCompletionChart button[data-v4c-unconfirmed-btn]').click()")
        self._wait_js_cls(
            "!document.getElementById('execDetailSpace').hidden"
            " && document.querySelector('#execDetailSpace [data-exec-tasks-scope=\"kpi_tasks\"]')?.dataset.execTasksLoaded === 'true'"
        )
        unc_dom_ids = json.loads(self.js("JSON.stringify([...document.querySelectorAll('#execDetailSpace [data-exec-task-id]')].map(e => Number(e.dataset.execTaskId)))"))
        self.assertEqual(unc_dom_ids, [ctx["unconfirmed_id"]])
        self.assertIsNotNone(self.js("document.querySelector('#execDetailSpace [data-exec-clear-unconfirmed]')"))
        self.assertIn("unconfirmed_completed_at=1", str(self.js("location.hash")))
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js_cls("document.getElementById('execDetailSpace').hidden")

        # 3b. Chart ② click Donut slice (review) -> opens full-width #detail/tasks filtered to review
        self.js("document.querySelector('#execV4cOpenDonutChart button[data-v4c-donut-slice=\"review\"]').click()")
        self._wait_js_cls(
            "!document.getElementById('execDetailSpace').hidden"
            " && document.querySelector('#execDetailSpace [data-exec-tasks-scope=\"kpi_tasks\"]')?.dataset.execTasksLoaded === 'true'"
        )
        self.assertEqual(self.js("window.execDrawersState.drilldown.taskFilter"), "review")
        self.assertEqual(int(self.js("document.querySelectorAll('#execDetailSpace [data-exec-task-id]').length")), 1)
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js_cls("document.getElementById('execDetailSpace').hidden")

        # 3c. Chart ③ keyboard focus + click Org stacked segment -> opens full-width #detail/org/:id
        self.js(f"""(() => {{
            const seg = document.querySelector('#execPanelOrg button[data-exec-key="org-seg:{ctx["org_dev"]}:done_window"]');
            seg.focus(); seg.click();
        }})()""")
        self._wait_js_cls(
            "!document.getElementById('execDetailSpace').hidden"
            " && document.querySelector('#execDetailSpace [data-exec-tasks-scope=\"org\"]')?.dataset.execTasksLoaded === 'true'"
        )
        self.assertEqual(self.js("window.execDrawersState.drilldown.taskFilter"), "done_window")
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js_cls("document.getElementById('execDetailSpace').hidden")

        # 3d. Chart ④ click Business bullet -> opens full-width #detail/business/:id?section=measures
        self.js(f"document.querySelector('#execPanelBusiness button[data-exec-key=\"biz-result:{ctx['biz_yt']}\"]').click()")
        self._wait_js_cls("!document.getElementById('execDetailSpace').hidden && !!document.querySelector('#execDetailSpace [data-exec-section=\"measures\"].is-focused')")
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js_cls("document.getElementById('execDetailSpace').hidden")

        # 3e. Chart ⑤ click Histogram bars (human 1-3d, bot 1-6h, orphan 3d+) -> opens full-width #detail/queues with age_bucket + age_as_of filter!
        self.js("document.querySelector('#execPanelOps button[data-v4c-queue-tab=\"human\"][data-v4c-age-bucket=\"1_3d\"]').click()")
        self._wait_js_cls("!document.getElementById('execDetailSpace').hidden && document.querySelectorAll('#execDetailSpace [data-exec-human-msg-id]').length === 3")
        h_ids = json.loads(self.js("JSON.stringify([...document.querySelectorAll('#execDetailSpace [data-exec-human-msg-id]')].map(e => Number(e.dataset.execHumanMsgId)))"))
        self.assertEqual(sorted(h_ids), sorted(ctx["human_1_3d_ids"]))
        self.assertIn("age_bucket=1_3d", str(self.js("location.hash")))
        self.assertIn("age_as_of=", str(self.js("location.hash")))
        self.assertIn("KST 기준", str(self.js("document.querySelector('#execDetailSpace [data-clear-age-bucket]')?.textContent || ''")))
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js_cls("document.getElementById('execDetailSpace').hidden")

        self.js("document.querySelector('#execPanelOps button[data-v4c-queue-tab=\"bot\"][data-v4c-age-bucket=\"1_6h\"]').click()")
        self._wait_js_cls("!document.getElementById('execDetailSpace').hidden && document.querySelectorAll('#execDetailSpace [data-exec-bot-msg-id]').length === 2")
        b_ids = json.loads(self.js("JSON.stringify([...document.querySelectorAll('#execDetailSpace [data-exec-bot-msg-id]')].map(e => Number(e.dataset.execBotMsgId)))"))
        self.assertEqual(sorted(b_ids), sorted(ctx["bot_1_6h_ids"]))
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js_cls("document.getElementById('execDetailSpace').hidden")

        self.js("document.querySelector('#execPanelOps button[data-v4c-queue-tab=\"orphan\"][data-v4c-age-bucket=\"gt3d\"]').click()")
        self._wait_js_cls("!document.getElementById('execDetailSpace').hidden && document.querySelectorAll('#execDetailSpace [data-exec-orphan-msg-id]').length === 2")
        o_ids = json.loads(self.js("JSON.stringify([...document.querySelectorAll('#execDetailSpace [data-exec-orphan-msg-id]')].map(e => Number(e.dataset.execOrphanMsgId)))"))
        self.assertEqual(sorted(o_ids), sorted(ctx["orphan_gt3d_ids"]))
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js_cls("document.getElementById('execDetailSpace').hidden")

        # 3f. Phase 2 Activity Detail Heatmap: hatched unmeasured slots clearly marked!
        self.js("document.querySelector('#execPanelActivity button[data-exec-key=\"act-bot-detail\"]').click()")
        self._wait_js_cls("!document.getElementById('execDetailSpace').hidden && !!document.querySelector('#execDetailSpace [data-v4c-chart=\"activity-kst-heatmap\"]')")
        unm_slots = int(self.js("document.querySelectorAll('#execDetailSpace [data-v4c-heatmap-state=\"unmeasured\"]').length"))
        self.assertGreater(unm_slots, 0, "Activity KST heatmap must preserve hatched unmeasured slots!")
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js_cls("document.getElementById('execDetailSpace').hidden")

        # 3g. Sub-0.05h nonzero duration formatting + zero denominator honest Unmeasured gate
        sub_audit = json.loads(self.js("""JSON.stringify((() => {
            const subData = {
                window: '7d',
                activity_time: {
                    window: '7d',
                    has_history: true,
                    bot_count: 3,
                    coverage_pct: 33.3,
                    utilization_pct: 50,
                    wall_clock_observed_hours: 0,
                    wall_clock_observed_ms: 45000,
                    observed_bot_hours: 0,
                    observed_bot_ms: 45000,
                    denominator_bot_hours: 0,
                    denominator_bot_ms: 135000,
                    by_bot: [],
                },
            };
            const c1 = execV4cBuildUtilizationCard(subData);
            const s1 = execV4cBuildActivityUnitStrip(subData.activity_time);
            const zeroData = {
                window: '7d',
                activity_time: {
                    window: '7d',
                    has_history: false,
                    bot_count: 3,
                    coverage_pct: 0,
                    utilization_pct: null,
                    wall_clock_observed_hours: 0,
                    wall_clock_observed_ms: 0,
                    observed_bot_hours: 0,
                    observed_bot_ms: 0,
                    denominator_bot_hours: 0,
                    denominator_bot_ms: 0,
                    by_bot: [],
                },
            };
            const c0 = execV4cBuildUtilizationCard(zeroData);
            const s0 = execV4cBuildActivityUnitStrip(zeroData.activity_time);
            return {
                subCardTxt: c1.textContent,
                subStripTxt: s1.textContent,
                zeroCardTxt: c0.textContent,
                zeroStripTxt: s0.textContent,
                apiHasRawMs: typeof window.execV4State.data.activity_time.wall_clock_observed_ms === 'number'
                    && typeof window.execV4State.data.activity_time.observed_bot_ms === 'number'
                    && typeof window.execV4State.data.activity_time.denominator_bot_ms === 'number',
            };
        })())"""))
        self.assertTrue(sub_audit["apiHasRawMs"])
        self.assertNotIn("0h", sub_audit["subCardTxt"])
        self.assertNotIn("0 / 0", sub_audit["subCardTxt"])
        self.assertIn("45초", sub_audit["subCardTxt"])
        self.assertIn("2분", sub_audit["subCardTxt"])
        self.assertNotIn("0h", sub_audit["subStripTxt"])
        self.assertIn("미측정", sub_audit["zeroCardTxt"])
        self.assertIn("미측정", sub_audit["zeroStripTxt"])

    def test_v4c_chart_css_intentional_hatch_and_gpu_guards(self) -> None:
        """Verify 43-exec-v4c-charts.css uses repeating-linear-gradient ONLY for unmeasured hatch
        and keeps zero banned GPU/layout CSS rules."""
        css_path = Path(__file__).resolve().parents[1] / "web" / "dashboard" / "styles" / "43-exec-v4c-charts.css"
        css_text = css_path.read_text(encoding="utf-8")
        # Intentional hatch pattern for unmeasured heatmap cells ONLY (exact 1 occurrence)
        self.assertEqual(css_text.count("linear-gradient"), 1)
        self.assertRegex(
            css_text,
            r"\.v4c-hm-cell\.is-unmeasured\{[^}]*repeating-linear-gradient\(",
        )
        for banned in ("radial-gradient", "will-change", "blur(", "backdrop-filter", "transition: all", "transition:all"):
            self.assertNotIn(banned, css_text)


if __name__ == "__main__":
    unittest.main()
