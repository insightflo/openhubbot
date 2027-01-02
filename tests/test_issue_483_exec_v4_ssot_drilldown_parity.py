"""Issue #483 (Refs #478) — Executive Dashboard v4 Drilldown SSOT Parity Tests.

Verifies 100% ID-set equality between `GET /api/executive-overview` summary counts,
`GET /api/executive-overview/tasks` paginated SSOT drilldown responses, and real
headless Chrome rendered DOM `[data-exec-task-id]` rows across ALL 5 drilldown
scopes even when `/api/snapshot` only contains 1 partial task:
  1. `org_detail` (Org A, Org B, unassigned; 7d vs 30d window-scoped done)
  2. `business_detail` (explicit `business_unit_id` + `company_cycles.bets_json[].task_id`)
  3. `matrix_cell` (strictly dual-verified active tasks; zero partial-snapshot drop; Load More pagination)
  4. `matrix_unlinked` (`all`, `missing_business`, `missing_org`, `missing_both`; strictly disjoint from matrix cells)
  5. `kpi_tasks` (`open`, `in_progress`, `review`, `queued`, `overdue`, `done_window`; 7d vs 30d)
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import time
import unittest
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from tests import test_board_topic_colors as live
from tests.test_issue_478_exec_dashboard_v4_backend import BrokerHarness, _iso

ROOT = Path(__file__).resolve().parents[1]
DRAWERS_JS_PATH = ROOT / "web" / "dashboard" / "js" / "07d-exec-drilldown-queues.js"


def _sqlite_insert_id(db_path: str, sql: str, params: tuple[Any, ...]) -> int:
    conn = sqlite3.connect(db_path, timeout=5)
    try:
        conn.execute("PRAGMA busy_timeout=3000")
        cur = conn.execute(sql, params)
        rid = int(cur.lastrowid)
        conn.commit()
        return rid
    finally:
        conn.close()


def _seed_parity_fixture(
    db_path: str,
    create_human: Any,
    create_bot: Any,
) -> dict[str, Any]:
    """Build the coherent synthetic DB fixture covering all Issue #483 edge cases."""
    now = datetime.now(timezone.utc)
    human_id = create_human()
    bot_a = create_bot("봇A")
    bot_b = create_bot("봇B")
    bot_multi = create_bot("겸직봇")
    bot_unassigned = create_bot("미배정봇")

    def insert_unit(name: str, kind: str, goal: str, roles: dict[str, str]) -> int:
        return _sqlite_insert_id(
            db_path,
            "INSERT INTO company_units (hub_id, parent_id, name, unit_kind, goal, words, roles_json, status, review_days, created_at, updated_at) "
            "VALUES ('default', NULL, ?, ?, ?, '', ?, 'active', 7, ?, ?)",
            (
                name,
                kind,
                goal,
                json.dumps(roles, ensure_ascii=False),
                _iso(now - timedelta(days=35)),
                _iso(now),
            ),
        )

    org_a = insert_unit("조직A", "org", "A 조직 목표", {"lead": bot_a, "member": bot_multi})
    org_b = insert_unit("조직B", "org", "B 조직 목표", {"lead": bot_b, "member": bot_multi})
    biz_x = insert_unit("사업X", "business", "X 사업 성장", {})
    biz_y = insert_unit("사업Y", "business", "Y 사업 안정화", {})

    def insert_task(
        title: str,
        status: str,
        assignees: list[str],
        org_id: int | None,
        biz_id: int | None,
        *,
        due_delta_h: int | None = None,
        done_days_ago: int | None = None,
    ) -> int:
        due = _iso(now + timedelta(hours=due_delta_h)) if due_delta_h is not None else None
        done_at = _iso(now - timedelta(days=done_days_ago)) if done_days_ago is not None else None
        created = _iso(now - timedelta(days=20))
        return _sqlite_insert_id(
            db_path,
            "INSERT INTO tasks (title, description, status, priority, assignees_json, created_by, due_at, org_unit_id, business_unit_id, created_at, updated_at, completed_at) "
            "VALUES (?, 'parity-fixture', ?, 'high', ?, ?, ?, ?, ?, ?, ?, ?)",
            (title, status, json.dumps(assignees), human_id, due, org_id, biz_id, created, _iso(now), done_at),
        )

    # Required fixture tasks covering all 5 scopes & root-cause edge cases
    t_explicit_a_assigned_b = insert_task(
        "T_explicit_A_assigned_B", "in_progress", [bot_b], org_a, biz_x, due_delta_h=24,
    )
    t_multi_role = insert_task(
        "T_multi_role", "review", [bot_multi], None, biz_x, due_delta_h=48,
    )
    t_role_cycle_only = insert_task(
        "T_role_cycle_only", "in_progress", [bot_b], None, None, due_delta_h=36,
    )
    t_org_only = insert_task(
        "T_org_only", "queued", [bot_a], org_a, None, due_delta_h=72,
    )
    t_neither = insert_task(
        "T_neither", "in_progress", [bot_unassigned], None, None, due_delta_h=-5,
    )
    t_done_inside_7d = insert_task(
        "T_done_inside_7d", "done", [bot_a], org_a, biz_x, done_days_ago=2,
    )
    t_done_outside_7d_inside_30d = insert_task(
        "T_done_outside_7d_inside_30d", "done", [bot_a], org_a, biz_x, done_days_ago=15,
    )
    t_outside_snapshot_1 = insert_task(
        "T_outside_snapshot_1", "in_progress", [bot_a], org_a, biz_x, due_delta_h=-8,
    )
    t_outside_snapshot_2 = insert_task(
        "T_outside_snapshot_2", "review", [bot_a], org_a, biz_x, due_delta_h=12,
    )
    t_outside_snapshot_3 = insert_task(
        "T_outside_snapshot_3", "queued", [bot_a], org_a, biz_x, due_delta_h=96,
    )
    t_org_b_biz_y = insert_task(
        "T_orgB_bizY", "in_progress", [bot_b], org_b, biz_y, due_delta_h=18,
    )

    # Link T_role_cycle_only to Biz X ONLY via active company_cycles.bets_json[].task_id
    bets_json = json.dumps(
        [{"task_id": t_role_cycle_only, "bot_id": bot_b, "title": "Cycle bet for T_role_cycle_only"}],
        ensure_ascii=False,
    )
    _sqlite_insert_id(
        db_path,
        "INSERT INTO company_cycles (hub_id, unit_id, no, state, bets_json, started_at, review_at, done_at, verdict) "
        "VALUES ('default', ?, 1, 'running', ?, ?, ?, '', '')",
        (biz_x, bets_json, _iso(now - timedelta(days=5)), _iso(now + timedelta(days=5))),
    )

    return {
        "human_id": human_id,
        "bot_a": bot_a,
        "bot_b": bot_b,
        "bot_multi": bot_multi,
        "bot_unassigned": bot_unassigned,
        "org_a": org_a,
        "org_b": org_b,
        "biz_x": biz_x,
        "biz_y": biz_y,
        "T_explicit_A_assigned_B": t_explicit_a_assigned_b,
        "T_multi_role": t_multi_role,
        "T_role_cycle_only": t_role_cycle_only,
        "T_org_only": t_org_only,
        "T_neither": t_neither,
        "T_done_inside_7d": t_done_inside_7d,
        "T_done_outside_7d_inside_30d": t_done_outside_7d_inside_30d,
        "T_outside_snapshot_1": t_outside_snapshot_1,
        "T_outside_snapshot_2": t_outside_snapshot_2,
        "T_outside_snapshot_3": t_outside_snapshot_3,
        "T_orgB_bizY": t_org_b_biz_y,
    }


class ExecV4SSOTDrilldownBackendTests(unittest.TestCase):
    """Exact ID-set equality, disjointness, pagination, validation, and permission tests."""

    def setUp(self) -> None:
        self.h = BrokerHarness()
        self.h.start()
        self.ctx = _seed_parity_fixture(
            str(self.h.db_path),
            self._create_human,
            self._create_bot,
        )

    def tearDown(self) -> None:
        self.h.close()

    def _create_human(self) -> str:
        st, p = self.h.req("POST", "/api/peers", {"alias": "대표", "kind": "peer", "role": "human", "summary": "CEO"})
        self.assertEqual(st, 201, p)
        return str(p["id"])

    def _create_bot(self, alias: str) -> str:
        st, p = self.h.req("POST", "/api/peers", {"alias": alias, "kind": "peer", "role": "bot", "summary": alias})
        self.assertEqual(st, 201, p)
        return str(p["id"])

    def _fetch_tasks(self, **params: Any) -> tuple[int, dict[str, Any]]:
        qs = urllib.parse.urlencode({k: str(v) for k, v in params.items() if v is not None})
        return self.h.req("GET", f"/api/executive-overview/tasks?{qs}")

    def _assert_exact_ids(self, actual: list[int], expected: list[int] | set[int], msg: str) -> None:
        self.assertEqual(len(actual), len(set(actual)), f"Duplicate IDs in {msg}: {actual}")
        self.assertEqual(set(actual), set(expected), f"ID set mismatch for {msg}: actual={actual} expected={sorted(expected)}")

    def test_exact_id_set_parity_across_all_5_scopes_and_windows(self) -> None:
        c = self.ctx

        for win in ("7d", "30d"):
            st, ov = self.h.req("GET", f"/api/executive-overview?window={win}")
            self.assertEqual(st, 200, ov)

            # 1. Orgs parity (Org A, Org B, unassigned)
            orgs_by_id = {o["id"]: o for o in ov["orgs"]}
            self.assertIn(c["org_a"], orgs_by_id)
            self.assertIn(c["org_b"], orgs_by_id)
            self.assertIn(None, orgs_by_id)

            expected_org_a_done = {c["T_done_inside_7d"]} | ({c["T_done_outside_7d_inside_30d"]} if win == "30d" else set())
            expected_org_a_open = {
                c["T_explicit_A_assigned_B"],
                c["T_org_only"],
                c["T_outside_snapshot_1"],
                c["T_outside_snapshot_2"],
                c["T_outside_snapshot_3"],
            }
            expected_org_b_open = {c["T_role_cycle_only"], c["T_orgB_bizY"]}
            expected_unassigned_open = {c["T_multi_role"], c["T_neither"]}

            # Verify explicit edge cases directly
            self._assert_exact_ids(orgs_by_id[c["org_a"]]["task_ids"], expected_org_a_open | expected_org_a_done, f"orgA.{win}.task_ids")
            self._assert_exact_ids(orgs_by_id[c["org_a"]]["open_task_ids"], expected_org_a_open, f"orgA.{win}.open")
            self._assert_exact_ids(orgs_by_id[c["org_a"]]["window_done_task_ids"], expected_org_a_done, f"orgA.{win}.done")
            self._assert_exact_ids(orgs_by_id[c["org_b"]]["task_ids"], expected_org_b_open, f"orgB.{win}.task_ids")
            self.assertNotIn(c["T_explicit_A_assigned_B"], orgs_by_id[c["org_b"]]["task_ids"])
            self._assert_exact_ids(orgs_by_id[None]["task_ids"], expected_unassigned_open, f"unassigned.{win}.task_ids")

            for org in ov["orgs"]:
                oid_param = "unassigned" if org["id"] is None else org["id"]
                for tf, field in (
                    ("all", "task_ids"),
                    ("open", "open_task_ids"),
                    ("done_window", "window_done_task_ids"),
                    ("in_progress", "in_progress_task_ids"),
                    ("review", "review_task_ids"),
                    ("overdue", "overdue_task_ids"),
                ):
                    code, resp = self._fetch_tasks(window=win, scope="org", org_id=oid_param, task_filter=tf)
                    self.assertEqual(code, 200, resp)
                    self._assert_exact_ids(resp["task_ids"], org[field], f"org({oid_param},{tf},{win}).task_ids")
                    self._assert_exact_ids([it["id"] for it in resp["items"]], org[field], f"org({oid_param},{tf},{win}).items")
                    self.assertEqual(resp["total"], len(org[field]))

            # Verify link metadata on T_explicit_A_assigned_B and T_role_cycle_only
            _, org_a_resp = self._fetch_tasks(window=win, scope="org", org_id=c["org_a"])
            by_id_a = {it["id"]: it for it in org_a_resp["items"]}
            self.assertEqual(by_id_a[c["T_explicit_A_assigned_B"]]["resolved_org_id"], c["org_a"])
            self.assertEqual(by_id_a[c["T_explicit_A_assigned_B"]]["org_link_source"], "explicit")

            _, org_b_resp = self._fetch_tasks(window=win, scope="org", org_id=c["org_b"])
            by_id_b = {it["id"]: it for it in org_b_resp["items"]}
            self.assertEqual(by_id_b[c["T_role_cycle_only"]]["resolved_org_id"], c["org_b"])
            self.assertEqual(by_id_b[c["T_role_cycle_only"]]["org_link_source"], "unique_role")
            self.assertEqual(by_id_b[c["T_role_cycle_only"]]["resolved_business_id"], c["biz_x"])
            self.assertEqual(by_id_b[c["T_role_cycle_only"]]["business_link_source"], "cycle_bet")

            # 2. Businesses parity
            expected_biz_x = {
                c["T_explicit_A_assigned_B"],
                c["T_multi_role"],
                c["T_role_cycle_only"],
                c["T_done_inside_7d"],
                c["T_done_outside_7d_inside_30d"],
                c["T_outside_snapshot_1"],
                c["T_outside_snapshot_2"],
                c["T_outside_snapshot_3"],
            }
            for biz in ov["businesses"]:
                steps = biz["task_steps"]
                self.assertEqual(steps["total"], len(steps["linked_task_ids"]))
                self.assertEqual(steps["done"], len(steps["done_task_ids"]))
                if biz["id"] == c["biz_x"]:
                    self._assert_exact_ids(steps["linked_task_ids"], expected_biz_x, f"bizX.{win}")
                code, resp = self._fetch_tasks(window=win, scope="business", business_id=biz["id"])
                self.assertEqual(code, 200, resp)
                self._assert_exact_ids(resp["task_ids"], steps["linked_task_ids"], f"business({biz['id']},{win}).task_ids")
                self._assert_exact_ids([it["id"] for it in resp["items"]], steps["linked_task_ids"], f"business({biz['id']},{win}).items")

            # 3. Matrix cells parity & Disjointness proof
            all_matrix_cell_ids: set[int] = set()
            for row in ov["matrix"]["rows"]:
                for cell in row["cells"]:
                    code, resp = self._fetch_tasks(
                        window=win,
                        scope="matrix_cell",
                        org_id=row["org_id"],
                        business_id=cell["business_id"],
                    )
                    self.assertEqual(code, 200, resp)
                    self._assert_exact_ids(resp["task_ids"], cell["task_ids"], f"cell({row['org_id']},{cell['business_id']},{win})")
                    self._assert_exact_ids([it["id"] for it in resp["items"]], cell["task_ids"], f"cell_items({row['org_id']},{cell['business_id']},{win})")
                    # Cells must be pairwise disjoint
                    self.assertEqual(all_matrix_cell_ids & set(cell["task_ids"]), set())
                    all_matrix_cell_ids |= set(cell["task_ids"])

                    if row["org_id"] == c["org_a"] and cell["business_id"] == c["biz_x"]:
                        self._assert_exact_ids(
                            cell["task_ids"],
                            {
                                c["T_explicit_A_assigned_B"],
                                c["T_outside_snapshot_1"],
                                c["T_outside_snapshot_2"],
                                c["T_outside_snapshot_3"],
                            },
                            f"cell(orgA,bizX,{win})",
                        )
                    elif row["org_id"] == c["org_b"] and cell["business_id"] == c["biz_x"]:
                        self._assert_exact_ids(cell["task_ids"], {c["T_role_cycle_only"]}, f"cell(orgB,bizX,{win})")
                    elif row["org_id"] == c["org_b"] and cell["business_id"] == c["biz_y"]:
                        self._assert_exact_ids(cell["task_ids"], {c["T_orgB_bizY"]}, f"cell(orgB,bizY,{win})")
                    else:
                        self.assertEqual(cell["task_ids"], [])

            # 4. Matrix unlinked parity & Disjointness proof
            u = ov["matrix"]["unlinked_summary"]
            self._assert_exact_ids(u["missing_business_task_ids"], {c["T_org_only"]}, f"unlinked.missing_biz.{win}")
            self._assert_exact_ids(u["missing_org_task_ids"], {c["T_multi_role"]}, f"unlinked.missing_org.{win}")
            self._assert_exact_ids(u["missing_both_task_ids"], {c["T_neither"]}, f"unlinked.missing_both.{win}")
            self._assert_exact_ids(
                u["total_unlinked_task_ids"],
                {c["T_org_only"], c["T_multi_role"], c["T_neither"]},
                f"unlinked.total.{win}",
            )
            self.assertNotIn(c["T_role_cycle_only"], u["total_unlinked_task_ids"])
            self.assertNotIn(c["T_explicit_A_assigned_B"], u["total_unlinked_task_ids"])

            # Strict mathematical partition proof: cells ∩ unlinked == ∅ and cells ∪ unlinked == all open tasks
            unlinked_set = set(u["total_unlinked_task_ids"])
            open_set = set(ov["kpis"]["tasks"]["open_task_ids"])
            self.assertEqual(all_matrix_cell_ids & unlinked_set, set(), "Matrix cells and unlinked MUST be disjoint!")
            self.assertEqual(all_matrix_cell_ids | unlinked_set, open_set, "Matrix cells ∪ unlinked MUST equal all open tasks!")

            for cat, field in (
                ("all", "total_unlinked_task_ids"),
                ("missing_business", "missing_business_task_ids"),
                ("missing_org", "missing_org_task_ids"),
                ("missing_both", "missing_both_task_ids"),
            ):
                code, resp = self._fetch_tasks(window=win, scope="matrix_unlinked", unlinked_category=cat)
                self.assertEqual(code, 200, resp)
                self._assert_exact_ids(resp["task_ids"], u[field], f"unlinked({cat},{win}).task_ids")
                self._assert_exact_ids([it["id"] for it in resp["items"]], u[field], f"unlinked({cat},{win}).items")

            # 5. KPI tasks parity
            kt = ov["kpis"]["tasks"]
            self._assert_exact_ids(
                kt["done_in_window_task_ids"],
                {c["T_done_inside_7d"]} | ({c["T_done_outside_7d_inside_30d"]} if win == "30d" else set()),
                f"kpi.done_window.{win}",
            )
            self._assert_exact_ids(kt["overdue_task_ids"], {c["T_neither"], c["T_outside_snapshot_1"]}, f"kpi.overdue.{win}")
            for tf, field in (
                ("open", "open_task_ids"),
                ("in_progress", "in_progress_task_ids"),
                ("review", "review_task_ids"),
                ("queued", "queued_task_ids"),
                ("overdue", "overdue_task_ids"),
                ("done_window", "done_in_window_task_ids"),
            ):
                code, resp = self._fetch_tasks(window=win, scope="kpi_tasks", task_filter=tf)
                self.assertEqual(code, 200, resp)
                self._assert_exact_ids(resp["task_ids"], kt[field], f"kpi_tasks({tf},{win}).task_ids")
                self._assert_exact_ids([it["id"] for it in resp["items"]], kt[field], f"kpi_tasks({tf},{win}).items")
                self.assertEqual(resp["total"], len(kt[field]))

    def test_pagination_validation_and_bot_token_403(self) -> None:
        c = self.ctx

        # Pagination reconstruction with limit=2 across multiple scopes
        for scope_params in (
            {"window": "30d", "scope": "org", "org_id": c["org_a"]},
            {"window": "7d", "scope": "business", "business_id": c["biz_x"]},
            {"window": "7d", "scope": "matrix_cell", "org_id": c["org_a"], "business_id": c["biz_x"]},
            {"window": "7d", "scope": "kpi_tasks", "task_filter": "open"},
        ):
            code0, full = self._fetch_tasks(**scope_params, limit=100, offset=0)
            self.assertEqual(code0, 200, full)
            expected_ids = full["task_ids"]
            self.assertGreaterEqual(len(expected_ids), 4)

            reconstructed: list[int] = []
            offset = 0
            pages = 0
            while True:
                code, page = self._fetch_tasks(**scope_params, limit=2, offset=offset)
                self.assertEqual(code, 200, page)
                self.assertEqual(page["task_ids"], expected_ids, "task_ids must always return full authoritative set")
                self.assertEqual(page["total"], len(expected_ids))
                self.assertEqual(page["offset"], offset)
                self.assertEqual(page["limit"], 2)
                page_ids = [it["id"] for it in page["items"]]
                self.assertLessEqual(len(page_ids), 2)
                reconstructed.extend(page_ids)
                pages += 1
                if not page["has_more"]:
                    break
                offset += len(page_ids)
                self.assertLess(pages, 20, "Pagination loop guard")
            self.assertEqual(reconstructed, expected_ids, f"Pagination mismatch for {scope_params}")
            self.assertEqual(len(reconstructed), len(set(reconstructed)))

        # Validation 400 checks
        for bad_params in (
            {"scope": "invalid_scope"},
            {"scope": "org"},
            {"scope": "org", "org_id": "abc"},
            {"scope": "business"},
            {"scope": "matrix_cell", "org_id": c["org_a"]},
            {"scope": "matrix_unlinked", "unlinked_category": "bogus"},
            {"scope": "kpi_tasks", "task_filter": "bogus"},
            {"scope": "kpi_tasks", "window": "999d"},
            {"scope": "kpi_tasks", "limit": "0"},
            {"scope": "kpi_tasks", "limit": "501"},
            {"scope": "kpi_tasks", "offset": "-1"},
        ):
            code, body = self._fetch_tasks(**bad_params)
            self.assertEqual(code, 400, f"Expected 400 for {bad_params}, got {code}: {body}")

        # Bot per-peer token MUST receive 403
        st_tok, tok_body = self.h.req("POST", f"/api/peers/{c['bot_a']}/tokens", {"label": "issue-483-probe"})
        self.assertIn(st_tok, (200, 201), tok_body)
        bot_token = str(tok_body.get("token") or "")
        self.assertTrue(bot_token)
        code_403, body_403 = self.h.req(
            "GET",
            "/api/executive-overview/tasks?scope=kpi_tasks&task_filter=open&window=7d",
            token=bot_token,
        )
        self.assertEqual(code_403, 403, body_403)


class ExecV4SSOTDrilldownLiveChromeTests(live.BoardTopicColorLiveChromeTests):
    """Real headless Chrome DOM parity tests under partial `/api/snapshot` interception."""

    test_real_chrome_screenshots_board_list_schedule_and_popover = None  # inherited setup only

    def js(self, expr: str) -> Any:
        return self.cdp.evaluate(self.session, expr)

    def reset_db(self) -> None:
        for tbl in (
            "messages",
            "human_approvals",
            "tasks",
            "bot_schedules",
            "company_cycles",
            "company_readings",
            "company_measures",
            "company_units",
            "peer_state_spans",
            "peer_state_daily",
            "chat_rooms",
        ):
            try:
                self._sqlite_exec(f"DELETE FROM {tbl}")
            except sqlite3.OperationalError:
                pass
        self._sqlite_exec("DELETE FROM peers WHERE id != 'hubbot'")

    def _install_partial_snapshot_interceptor(self, keep_task_id: int) -> None:
        """Intercept /api/snapshot AND SSE snapshot events so snapshot.tasks ONLY contains 1 task."""
        script = f"""
        (() => {{
         if (window.__exec483FetchWrapped) return;
         window.__exec483FetchWrapped = true;
         window.__exec483KeepTaskId = {int(keep_task_id)};
         window.__exec483ForceTasks404 = false;
         window.__exec483TasksApiCalls = 0;
         window.__exec483SnapshotFilteredTaskIds = null;
         const filterSnap = (obj) => {{
          if (obj && Array.isArray(obj.tasks)) {{
           obj.tasks = obj.tasks.filter(t => t && Number(t.id) === Number(window.__exec483KeepTaskId));
           window.__exec483SnapshotFilteredTaskIds = obj.tasks.map(t => Number(t.id));
          }}
          if (obj && obj.snapshot && Array.isArray(obj.snapshot.tasks)) {{
           obj.snapshot.tasks = obj.snapshot.tasks.filter(t => t && Number(t.id) === Number(window.__exec483KeepTaskId));
           window.__exec483SnapshotFilteredTaskIds = obj.snapshot.tasks.map(t => Number(t.id));
          }}
          return obj;
         }};
         const origFetch = window.fetch.bind(window);
         window.fetch = async (input, init) => {{
          const url = typeof input === 'string' ? input : (input && input.url) || '';
          if (url.includes('/api/executive-overview/tasks')) {{
           window.__exec483TasksApiCalls += 1;
           if (window.__exec483ForceTasks404) {{
            return new Response(JSON.stringify({{ ok: false, error: 'not found' }}), {{
             status: 404,
             headers: {{ 'Content-Type': 'application/json' }},
            }});
           }}
          }}
          const resp = await origFetch(input, init);
          if (url.includes('/api/snapshot') && resp.ok) {{
           try {{
            const data = filterSnap(await resp.clone().json());
            return new Response(JSON.stringify(data), {{
             status: resp.status,
             statusText: resp.statusText,
             headers: {{ 'Content-Type': 'application/json' }},
            }});
           }} catch {{}}
          }}
          return resp;
         }};
         const origAdd = EventSource.prototype.addEventListener;
         EventSource.prototype.addEventListener = function(type, listener, options) {{
          if (type === 'snapshot' && typeof listener === 'function') {{
           const wrapped = function(ev) {{
            try {{
             const parsed = filterSnap(JSON.parse(ev.data));
             const fakeEv = new MessageEvent('snapshot', {{ data: JSON.stringify(parsed), lastEventId: ev.lastEventId, origin: ev.origin }});
             return listener.call(this, fakeEv);
            }} catch {{
             return listener.call(this, ev);
            }}
           }};
           return origAdd.call(this, type, wrapped, options);
          }}
          return origAdd.call(this, type, listener, options);
         }};
        }})();
        """
        self.cdp.command("Page.addScriptToEvaluateOnNewDocument", {"source": script}, session_id=self.session)

    def _navigate_home(self) -> None:
        self.cdp.command(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False},
            session_id=self.session,
        )
        self.cdp.command("Page.navigate", {"url": "about:blank"}, session_id=self.session)
        self._wait_js_cls("location.href === 'about:blank' && document.readyState === 'complete'")
        self.js(
            "try{localStorage.setItem('peers_bridge.lang','ko');localStorage.setItem('peers_bridge.theme','light');"
            "localStorage.setItem('peers_bridge.onboardingDismissed','1');localStorage.setItem('peers_bridge.reducedMotion','1');}catch{}"
        )
        self.cdp.command("Page.navigate", {"url": self.base + "/dashboard"}, session_id=self.session)
        self._wait_js_cls(
            "document.readyState === 'complete' && document.body && document.body.classList.contains('overview-mode')"
            " && !!document.getElementById('execKpiStrip') && !!window.execV4State && !!window.execV4State.data && !window.execV4State.data._fallback"
            " && Array.isArray(window.__exec483SnapshotFilteredTaskIds) && window.__exec483SnapshotFilteredTaskIds.length === 1"
        )

    def _wait_drawer_tasks_loaded(self) -> None:
        self._wait_js_cls(
            "!document.getElementById('execDetailSpace').hidden"
            " && !!document.querySelector('#execDetailSpace [data-exec-tasks-loaded=\"true\"]')"
        )
        w = float(self.js("document.getElementById('execDetailSpace').getBoundingClientRect().width"))
        self.assertGreaterEqual(w, 1440 * 0.85, f"Expected full-width #execDetailSpace, got {w}")
        self.assertIsNone(self.js("document.querySelector('.exec-drawer:not([hidden])')"))

    def _collect_all_drawer_task_ids(self, click_load_more: bool = True) -> list[int]:
        self._wait_drawer_tasks_loaded()
        clicks = 0
        while click_load_more:
            has_more = bool(self.js("!!document.querySelector('#execDetailSpace [data-exec-load-more=\"1\"]:not([disabled])')"))
            if not has_more:
                break
            prev_count = int(self.js("document.querySelectorAll('#execDetailSpace [data-exec-task-id]').length"))
            self.js("document.querySelector('#execDetailSpace [data-exec-load-more=\"1\"]').click()")
            self._wait_js_cls(
                f"document.querySelectorAll('#execDetailSpace [data-exec-task-id]').length > {prev_count}"
                " && !!document.querySelector('#execDetailSpace [data-exec-tasks-loaded=\"true\"]')"
                " && document.querySelector('#execDetailSpace [data-exec-tasks-scope]').getAttribute('aria-busy') === 'false'"
            )
            clicks += 1
            self.assertLess(clicks, 20)
        return json.loads(
            self.js(
                "JSON.stringify([...document.querySelectorAll('#execDetailSpace [data-exec-task-id]')].map(el => Number(el.dataset.execTaskId)))"
            )
        )

    def _close_drawer(self) -> None:
        self.js("document.getElementById('execDetailBackBtn').click()")
        self._wait_js_cls("document.getElementById('execDetailSpace').hidden")

    def _assert_dom_ids(self, actual: list[int], expected: list[int] | set[int], label: str) -> None:
        self.assertEqual(len(actual), len(set(actual)), f"Duplicate DOM task IDs in {label}: {actual}")
        self.assertEqual(set(actual), set(expected), f"DOM task ID set mismatch in {label}: actual={actual} expected={sorted(expected)}")

    def test_real_chrome_ssot_drilldown_parity_under_partial_snapshot(self) -> None:
        self.reset_db()
        ctx = _seed_parity_fixture(
            str(self.db_path),
            lambda: str(self._req("POST", "/api/peers", {"alias": "대표", "kind": "peer", "role": "human", "summary": "CEO"})[1]["id"]),
            self._create_bot,
        )

        # Fetch authoritative server truth for 7d and 30d
        st7, ov7 = self._req("GET", "/api/executive-overview?window=7d")
        st30, ov30 = self._req("GET", "/api/executive-overview?window=30d")
        self.assertEqual(st7, 200, ov7)
        self.assertEqual(st30, 200, ov30)

        # Intercept /api/snapshot so Chrome ONLY receives 1 task (`T_explicit_A_assigned_B`)!
        self._install_partial_snapshot_interceptor(ctx["T_explicit_A_assigned_B"])
        self._navigate_home()

        # Confirm partial snapshot interception actually took effect!
        snap_ids = json.loads(self.js("JSON.stringify(window.__exec483SnapshotFilteredTaskIds)"))
        self.assertEqual(snap_ids, [ctx["T_explicit_A_assigned_B"]])

        orgs7 = {o["id"]: o for o in ov7["orgs"]}
        orgs30 = {o["id"]: o for o in ov30["orgs"]}
        biz7 = {b["id"]: b for b in ov7["businesses"]}
        cells7 = {
            (r["org_id"], cell["business_id"]): cell["task_ids"]
            for r in ov7["matrix"]["rows"]
            for cell in r["cells"]
        }

        # 1. Org A (7d): includes T_explicit_A_assigned_B + outside-snapshot tasks + T_done_inside_7d, excludes T_done_outside_7d_inside_30d
        self.js(f"document.querySelector('button[data-exec-key=\"org-row:{ctx['org_a']}\"]').click()")
        dom_org_a_7d = self._collect_all_drawer_task_ids()
        self._assert_dom_ids(dom_org_a_7d, orgs7[ctx["org_a"]]["task_ids"], "DOM orgA 7d")
        self.assertIn(ctx["T_explicit_A_assigned_B"], dom_org_a_7d)
        self.assertIn(ctx["T_done_inside_7d"], dom_org_a_7d)
        self.assertNotIn(ctx["T_done_outside_7d_inside_30d"], dom_org_a_7d)
        drawer_txt = self.js("document.getElementById('execDetailSpace').textContent")
        self.assertIn("T_outside_snapshot_1", drawer_txt, "Full server title must be rendered for outside-snapshot tasks!")
        for tf, field in (
            ("in_progress", "in_progress_task_ids"),
            ("review", "review_task_ids"),
            ("overdue", "overdue_task_ids"),
            ("done_window", "window_done_task_ids"),
        ):
            self.js(f"document.querySelector('#execDetailSpace button[data-exec-task-filter=\"{tf}\"]').click()")
            self._wait_js_cls(
                f"document.querySelector('#execDetailSpace button[data-exec-task-filter=\"{tf}\"]').getAttribute('aria-pressed') === 'true'"
                " && !!document.querySelector('#execDetailSpace [data-exec-tasks-loaded=\"true\"]')"
            )
            self._assert_dom_ids(self._collect_all_drawer_task_ids(), orgs7[ctx["org_a"]][field], f"DOM orgA 7d {tf}")
        self._close_drawer()

        # 2. Org B (7d): MUST NOT include T_explicit_A_assigned_B, MUST include T_role_cycle_only
        self.js(f"document.querySelector('button[data-exec-key=\"org-row:{ctx['org_b']}\"]').click()")
        dom_org_b_7d = self._collect_all_drawer_task_ids()
        self._assert_dom_ids(dom_org_b_7d, orgs7[ctx["org_b"]]["task_ids"], "DOM orgB 7d")
        self.assertNotIn(ctx["T_explicit_A_assigned_B"], dom_org_b_7d)
        self.assertIn(ctx["T_role_cycle_only"], dom_org_b_7d)
        self._close_drawer()

        # 3. 미배정 org_detail: MUST include T_multi_role and T_neither
        self.js("document.querySelector('button[data-exec-key=\"org-row:unassigned\"]').click()")
        dom_unassigned = self._collect_all_drawer_task_ids()
        self._assert_dom_ids(dom_unassigned, orgs7[None]["task_ids"], "DOM unassigned 7d")
        self.assertEqual(set(dom_unassigned), {ctx["T_multi_role"], ctx["T_neither"]})
        self._close_drawer()

        # 4. Biz X business_detail: ALL linked tasks including outside-snapshot & T_role_cycle_only & done tasks
        self.js(f"document.querySelector('button[data-exec-key=\"biz-row:{ctx['biz_x']}\"]').click()")
        dom_biz_x = self._collect_all_drawer_task_ids()
        self._assert_dom_ids(dom_biz_x, biz7[ctx["biz_x"]]["task_steps"]["linked_task_ids"], "DOM bizX")
        self.assertIn(ctx["T_role_cycle_only"], dom_biz_x)
        self.assertIn(ctx["T_outside_snapshot_3"], dom_biz_x)
        self._close_drawer()

        # 5. Matrix cell (Org A, Biz X) WITH real "더 보기" Load More pagination (`pageLimit = 2` -> 2 + 2 = 4!)
        self.js("window.execDrawersState.drilldown.pageLimit = 2;")
        self.js(f"document.querySelector('button[data-exec-key=\"mat:{ctx['org_a']}:{ctx['biz_x']}\"]').click()")
        self._wait_drawer_tasks_loaded()
        first_page_ids = json.loads(
            self.js("JSON.stringify([...document.querySelectorAll('#execDetailSpace [data-exec-task-id]')].map(el => Number(el.dataset.execTaskId)))")
        )
        self.assertEqual(len(first_page_ids), 2, f"Expected first page size 2, got {first_page_ids}")
        self.assertTrue(bool(self.js("!!document.querySelector('#execDetailSpace [data-exec-load-more=\"1\"]')")))
        dom_cell_a_x = self._collect_all_drawer_task_ids(click_load_more=True)
        self._assert_dom_ids(dom_cell_a_x, cells7[(ctx["org_a"], ctx["biz_x"])], "DOM cell(OrgA,BizX) paginated")
        self.assertEqual(len(dom_cell_a_x), 4)
        self.js("window.execDrawersState.drilldown.pageLimit = 100;")
        self._close_drawer()

        # 6. Matrix cell (Org B, Biz X): 1-item cell opens #taskInspectorDrawer directly with T_role_cycle_only
        #    via /api/tasks/:id cache-miss fallback even though /api/snapshot dropped it (Issue #543/#546 contract)!
        self.js(f"document.querySelector('button[data-exec-key=\"mat:{ctx['org_b']}:{ctx['biz_x']}\"]').click()")
        self._wait_js_cls(
            "!document.getElementById('taskInspectorDrawer').hidden"
            f" && Number(document.getElementById('taskInspectorId').value) === {ctx['T_role_cycle_only']}"
        )
        ti_title = self.js("document.getElementById('taskInspectorTitle')?.value || ''")
        self.assertIn("T_role_cycle_only", ti_title)
        dom_cell_b_x = [int(self.js("Number(document.getElementById('taskInspectorId').value)"))]
        self._assert_dom_ids(dom_cell_b_x, cells7[(ctx["org_b"], ctx["biz_x"])], "DOM cell(OrgB,BizX)")
        self.assertEqual(dom_cell_b_x, [ctx["T_role_cycle_only"]])
        self.js("document.getElementById('taskInspectorClose').click()")
        self._wait_js_cls("document.getElementById('taskInspectorDrawer').hidden")

        # 7. Matrix unlinked: 전체, 사업 미연결, 조직 미연결, 둘 다 미연결 (zero overlap with matrix cells!)
        self.js("document.querySelector('#execPanelMatrix .exec-unlinked-btn').click()")
        u7 = ov7["matrix"]["unlinked_summary"]
        dom_unl_all = self._collect_all_drawer_task_ids()
        self._assert_dom_ids(dom_unl_all, u7["total_unlinked_task_ids"], "DOM unlinked all")
        self.assertNotIn(ctx["T_role_cycle_only"], dom_unl_all)
        self.assertEqual(set(dom_unl_all) & set(dom_cell_a_x), set())
        self.assertEqual(set(dom_unl_all) & set(dom_cell_b_x), set())

        for cat, field in (
            ("missing_business", "missing_business_task_ids"),
            ("missing_org", "missing_org_task_ids"),
            ("missing_both", "missing_both_task_ids"),
        ):
            self.js(f"document.querySelector('#execDetailSpace button[data-exec-unlinked-cat=\"{cat}\"]').click()")
            self._wait_js_cls(
                f"document.querySelector('#execDetailSpace button[data-exec-unlinked-cat=\"{cat}\"]').getAttribute('aria-pressed') === 'true'"
                " && !!document.querySelector('#execDetailSpace [data-exec-tasks-loaded=\"true\"]')"
            )
            dom_cat = self._collect_all_drawer_task_ids()
            self._assert_dom_ids(dom_cat, u7[field], f"DOM unlinked {cat}")
        self._close_drawer()

        # 8. KPI tasks (7d): open + in_progress + review + queued + overdue + done_window
        kt7 = ov7["kpis"]["tasks"]
        self.js("document.getElementById('execKpiTasks').click()")
        dom_kpi_open_7d = self._collect_all_drawer_task_ids()
        self._assert_dom_ids(dom_kpi_open_7d, kt7["open_task_ids"], "DOM kpi_tasks open 7d")
        for tf, field in (
            ("in_progress", "in_progress_task_ids"),
            ("review", "review_task_ids"),
            ("queued", "queued_task_ids"),
            ("overdue", "overdue_task_ids"),
            ("done_window", "done_in_window_task_ids"),
        ):
            self.js(f"document.querySelector('#execDetailSpace button[data-exec-task-filter=\"{tf}\"]').click()")
            self._wait_js_cls(
                f"document.querySelector('#execDetailSpace button[data-exec-task-filter=\"{tf}\"]').getAttribute('aria-pressed') === 'true'"
                " && !!document.querySelector('#execDetailSpace [data-exec-tasks-loaded=\"true\"]')"
            )
            dom_tf = self._collect_all_drawer_task_ids()
            self._assert_dom_ids(dom_tf, kt7[field], f"DOM kpi_tasks {tf} 7d")
            if tf == "done_window":
                self.assertEqual(set(dom_tf), {ctx["T_done_inside_7d"]})
        self._close_drawer()

        # 9. Switch to 30d -> verify Org A & kpi_tasks(done_window) now INCLUDE T_done_outside_7d_inside_30d!
        self.js("document.querySelector('#execPeriodSwitcher button[data-exec-window=\"30d\"]').click()")
        self._wait_js_cls("window.execV4State.window === '30d' && window.execV4State.data && window.execV4State.data.window === '30d'")

        self.js(f"document.querySelector('button[data-exec-key=\"org-row:{ctx['org_a']}\"]').click()")
        dom_org_a_30d = self._collect_all_drawer_task_ids()
        self._assert_dom_ids(dom_org_a_30d, orgs30[ctx["org_a"]]["task_ids"], "DOM orgA 30d")
        self.assertIn(ctx["T_done_outside_7d_inside_30d"], dom_org_a_30d)
        self._close_drawer()

        kt30 = ov30["kpis"]["tasks"]
        self.js("document.getElementById('execKpiTasks').click()")
        self._wait_drawer_tasks_loaded()
        self.js("document.querySelector('#execDetailSpace button[data-exec-task-filter=\"done_window\"]').click()")
        self._wait_js_cls(
            "document.querySelector('#execDetailSpace button[data-exec-task-filter=\"done_window\"]').getAttribute('aria-pressed') === 'true'"
            " && !!document.querySelector('#execDetailSpace [data-exec-tasks-loaded=\"true\"]')"
        )
        dom_kpi_done_30d = self._collect_all_drawer_task_ids()
        self._assert_dom_ids(dom_kpi_done_30d, kt30["done_in_window_task_ids"], "DOM kpi_tasks done_window 30d")
        self.assertEqual(set(dom_kpi_done_30d), {ctx["T_done_inside_7d"], ctx["T_done_outside_7d_inside_30d"]})
        self._close_drawer()

        # 10. 404 Fallback proof: even if /api/executive-overview/tasks returns 404,
        #     UI iterates EVERY authoritative task_id without dropping non-snapshot IDs!
        self.js("window.__exec483ForceTasks404 = true;")
        self.js(f"document.querySelector('button[data-exec-key=\"mat:{ctx['org_a']}:{ctx['biz_x']}\"]').click()")
        dom_fallback_ids = self._collect_all_drawer_task_ids(click_load_more=False)
        self._assert_dom_ids(dom_fallback_ids, cells7[(ctx["org_a"], ctx["biz_x"])], "DOM 404 fallback cell(OrgA,BizX)")
        self.assertEqual(len(dom_fallback_ids), 4, "404 fallback must NEVER drop unmatched IDs when partial snapshot matches exist!")
        self.js("window.__exec483ForceTasks404 = false;")
        self._close_drawer()

        # Verify the SSOT tasks API was actually called during drilldowns
        self.assertGreaterEqual(int(self.js("window.__exec483TasksApiCalls")), 10)

        # 11. Real Chrome mid-pagination mutation test:
        #     Open (Org A, Biz X) with pageLimit=2 (4 active tasks -> page 1 shows first 2).
        #     Before clicking "더 보기", complete the 1st task in SQLite -> server task_ids shrinks 4 -> 3.
        #     Clicking "더 보기" must detect drift, auto-refetch from offset=0, and yield exact remaining 3 IDs in order!
        self.js("window.execDrawersState.drilldown.pageLimit = 2;")
        self.js(f"document.querySelector('button[data-exec-key=\"mat:{ctx['org_a']}:{ctx['biz_x']}\"]').click()")
        self._wait_drawer_tasks_loaded()
        before_ids = json.loads(
            self.js("JSON.stringify([...document.querySelectorAll('#execDetailSpace [data-exec-task-id]')].map(el => Number(el.dataset.execTaskId)))")
        )
        expected_initial_cell = sorted(cells7[(ctx["org_a"], ctx["biz_x"])])
        self.assertEqual(before_ids, expected_initial_cell[:2])

        removed_id = expected_initial_cell[0]
        expected_after_ids = expected_initial_cell[1:]
        self._sqlite_exec(
            "UPDATE tasks SET status = 'done', completed_at = ? WHERE id = ?",
            (_iso(datetime.now(timezone.utc)), removed_id),
        )
        # Click "더 보기" -> triggers drift detection & automatic offset=0 reset
        self.js("document.querySelector('#execDetailSpace [data-exec-load-more=\"1\"]').click()")
        self._wait_js_cls(
            "!!document.querySelector('#execDetailSpace [data-exec-tasks-loaded=\"true\"]')"
            " && document.querySelector('#execDetailSpace [data-exec-tasks-scope]').getAttribute('aria-busy') === 'false'"
            f" && ![...document.querySelectorAll('#execDetailSpace [data-exec-task-id]')].some(el => Number(el.dataset.execTaskId) === {removed_id})"
        )
        after_drift_dom_ids = self._collect_all_drawer_task_ids(click_load_more=True)
        self.assertEqual(after_drift_dom_ids, expected_after_ids)
        self.assertNotIn(removed_id, after_drift_dom_ids)
        self.js("window.execDrawersState.drilldown.pageLimit = 100;")
        self._close_drawer()


class ExecV4DrilldownPaginationDriftJsHarnessTests(unittest.TestCase):
    """Execute the real `fetchExecDrilldownTasks` from 07d-exec-drilldown-queues.js in Node VM
    against synthetic mid-pagination drift fixtures (remove, insert, reorder, 2+ mutations,
    bounded-retry guard, and in-flight sequence races)."""

    def test_mid_pagination_drift_reset_bounded_retry_and_seq_races(self) -> None:
        js_harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const source = fs.readFileSync(process.argv[1], 'utf8');

let apiImpl = async () => { throw new Error('api mock not configured'); };
let renderCount = 0;

const sandbox = {
 console,
 URLSearchParams,
 Set,
 Map,
 Promise,
 Number,
 Array,
 Object,
 String,
 Boolean,
 Math,
 Date,
 Error,
 setTimeout,
 clearTimeout,
 requestAnimationFrame: (fn) => fn(),
 window: {},
 document: {
  body: { append() {} },
  activeElement: null,
  createElement: () => ({ setAttribute() {}, append() {}, addEventListener() {}, dataset: {} }),
 },
 $: () => null,
 execEl: () => ({ setAttribute() {}, append() {}, addEventListener() {}, dataset: {} }),
 execStr: (v) => (v == null ? '' : String(v)),
 execNum: (v) => (Number.isFinite(Number(v)) ? Number(v) : 0),
 execT: (ko) => ko,
 execIsEn: () => false,
 execActiveOverviewData: () => ({ window: '7d', orgs: [], businesses: [], matrix: {}, kpis: { tasks: {} } }),
 execV4State: { window: '7d', data: null },
 execShortDateKst: (v) => String(v || ''),
 execWindowLabel: (w) => String(w || '7d'),
 displayed: { tasks: [], peers: [], approvals: [] },
 api: (path, opts) => apiImpl(path, opts),
};
sandbox.globalThis = sandbox;

vm.runInNewContext(source, sandbox, { filename: '07d-exec-drilldown-queues.js' });

// Track renders without needing DOM nodes
sandbox.renderExecDrilldownDrawer = () => { renderCount += 1; };

const { execDrawersState, fetchExecDrilldownTasks } = sandbox.window;
assert.strictEqual(typeof fetchExecDrilldownTasks, 'function', 'fetchExecDrilldownTasks must be exported');

function resetState() {
 execDrawersState.drilldown.cache = new Map();
 execDrawersState.drilldown.tasks = {
  key: '', items: [], taskIds: [], total: 0, offset: 0, limit: 2,
  hasMore: false, loading: false, loadingMore: false, error: '',
  fallbackUsed: false, seq: 0, inFlightKey: '', driftResets: 0,
 };
}

function makeServer(getList) {
 const calls = [];
 const handler = async (path) => {
  const qs = new URLSearchParams(path.split('?')[1] || '');
  const limit = Number(qs.get('limit') || '100');
  const offset = Number(qs.get('offset') || '0');
  calls.push({ path, limit, offset });
  const ids = getList(calls.length, { limit, offset }).slice();
  const slice = ids.slice(offset, offset + limit);
  return {
   ok: true,
   window: '7d',
   scope: 'matrix_cell',
   total: ids.length,
   offset,
   limit,
   has_more: offset + slice.length < ids.length,
   task_ids: ids,
   items: slice.map((id) => ({ id, title: 'Task #' + id, status: 'in_progress', assignees: ['bot-a'], assignee_labels: ['Bot A'] })),
  };
 };
 return { calls, handler };
}

const baseParams = { window: '7d', scope: 'matrix_cell', org_id: 1, business_id: 2, task_filter: 'open', limit: 2, fallbackIds: [] };

(async () => {
 // 1. Item removed mid-pagination: [1,2,3] -> [2,3], limit=2, offset=2 returns items=[]
 //    Must auto-reset to offset=0 and finish with exact items=[2,3], taskIds=[2,3], total=2, hasMore=false!
 {
  resetState();
  let serverIds = [1, 2, 3];
  const srv = makeServer(() => serverIds);
  apiImpl = srv.handler;

  await fetchExecDrilldownTasks(baseParams, false);
  assert.deepStrictEqual(execDrawersState.drilldown.tasks.items.map(x => x.id), [1, 2]);
  assert.deepStrictEqual(execDrawersState.drilldown.tasks.taskIds, [1, 2, 3]);
  assert.strictEqual(execDrawersState.drilldown.tasks.hasMore, true);

  // Task 1 becomes done before "더 보기"
  serverIds = [2, 3];
  await fetchExecDrilldownTasks(baseParams, true);

  const st = execDrawersState.drilldown.tasks;
  assert.deepStrictEqual(st.items.map(x => x.id), [2, 3], 'removed item 1 must be purged and item 3 included');
  assert.deepStrictEqual(st.taskIds, [2, 3]);
  assert.strictEqual(st.total, 2);
  assert.strictEqual(st.offset, 0);
  assert.strictEqual(st.hasMore, false);
  assert.strictEqual(st.error, '');
  assert.deepStrictEqual(srv.calls.map(c => c.offset), [0, 2, 0]);
 }

 // 2. New item inserted mid-pagination: [1,2,3] -> [4,1,2,3], limit=2
 {
  resetState();
  let serverIds = [1, 2, 3];
  const srv = makeServer(() => serverIds);
  apiImpl = srv.handler;

  await fetchExecDrilldownTasks(baseParams, false);
  assert.deepStrictEqual(execDrawersState.drilldown.tasks.items.map(x => x.id), [1, 2]);

  serverIds = [4, 1, 2, 3];
  await fetchExecDrilldownTasks(baseParams, true);
  let st = execDrawersState.drilldown.tasks;
  assert.deepStrictEqual(st.items.map(x => x.id), [4, 1], 'must reset to clean offset=0 prefix [4,1]');
  assert.deepStrictEqual(st.taskIds, [4, 1, 2, 3]);
  assert.strictEqual(st.total, 4);
  assert.strictEqual(st.hasMore, true);

  await fetchExecDrilldownTasks(baseParams, true);
  st = execDrawersState.drilldown.tasks;
  assert.deepStrictEqual(st.items.map(x => x.id), [4, 1, 2, 3]);
  assert.deepStrictEqual(st.taskIds, [4, 1, 2, 3]);
  assert.strictEqual(st.total, 4);
  assert.strictEqual(st.hasMore, false);
  assert.strictEqual(st.driftResets, 0);
 }

 // 3. Order changed mid-pagination (same length & set!): [1,2,3] -> [3,2,1], limit=2
 {
  resetState();
  let serverIds = [1, 2, 3];
  const srv = makeServer(() => serverIds);
  apiImpl = srv.handler;

  await fetchExecDrilldownTasks(baseParams, false);
  assert.deepStrictEqual(execDrawersState.drilldown.tasks.items.map(x => x.id), [1, 2]);

  serverIds = [3, 2, 1];
  await fetchExecDrilldownTasks(baseParams, true);
  let st = execDrawersState.drilldown.tasks;
  assert.deepStrictEqual(st.items.map(x => x.id), [3, 2], 'order change must trigger reset to [3,2]');
  assert.deepStrictEqual(st.taskIds, [3, 2, 1]);
  assert.strictEqual(st.total, 3);
  assert.strictEqual(st.hasMore, true);

  await fetchExecDrilldownTasks(baseParams, true);
  st = execDrawersState.drilldown.tasks;
  assert.deepStrictEqual(st.items.map(x => x.id), [3, 2, 1]);
  assert.deepStrictEqual(st.taskIds, [3, 2, 1]);
  assert.strictEqual(st.hasMore, false);
 }

 // 4a. 2+ real mutations during pagination then stabilizes:
 //     [1,2,3,4,5] -> [2,3,4,5] -> [6,2,3,4,5], then load remaining pages cleanly!
 {
  resetState();
  let serverIds = [1, 2, 3, 4, 5];
  const srv = makeServer(() => serverIds);
  apiImpl = srv.handler;

  await fetchExecDrilldownTasks(baseParams, false);
  assert.deepStrictEqual(execDrawersState.drilldown.tasks.items.map(x => x.id), [1, 2]);

  serverIds = [2, 3, 4, 5];
  await fetchExecDrilldownTasks(baseParams, true);
  assert.deepStrictEqual(execDrawersState.drilldown.tasks.items.map(x => x.id), [2, 3]);
  assert.strictEqual(execDrawersState.drilldown.tasks.driftResets, 1);

  serverIds = [6, 2, 3, 4, 5];
  await fetchExecDrilldownTasks(baseParams, true);
  assert.deepStrictEqual(execDrawersState.drilldown.tasks.items.map(x => x.id), [6, 2]);
  assert.strictEqual(execDrawersState.drilldown.tasks.driftResets, 2);

  // Stabilizes: subsequent appends succeed cleanly and reset driftResets to 0
  await fetchExecDrilldownTasks(baseParams, true);
  assert.deepStrictEqual(execDrawersState.drilldown.tasks.items.map(x => x.id), [6, 2, 3, 4]);
  assert.strictEqual(execDrawersState.drilldown.tasks.driftResets, 0);

  await fetchExecDrilldownTasks(baseParams, true);
  const st = execDrawersState.drilldown.tasks;
  assert.deepStrictEqual(st.items.map(x => x.id), [6, 2, 3, 4, 5]);
  assert.deepStrictEqual(st.taskIds, [6, 2, 3, 4, 5]);
  assert.strictEqual(st.total, 5);
  assert.strictEqual(st.hasMore, false);
  assert.strictEqual(st.error, '');
 }

 // 4b. Bounded-retry guard under continuous drift (mutating on every single append):
 //     Stops after 2 resets, never loops infinitely, never corrupts st.items, exposes error + recovers on manual retry!
 {
  resetState();
  let version = 0;
  const snapshots = [
   [10, 11, 12],
   [20, 21, 22],
   [30, 31, 32],
   [40, 41, 42],
  ];
  const srv = makeServer((callNo, { offset }) => {
   if (offset > 0 && version < snapshots.length - 1) version += 1;
   return snapshots[version];
  });
  apiImpl = srv.handler;

  await fetchExecDrilldownTasks(baseParams, false); // offset=0 -> [10,11] (v0)
  await fetchExecDrilldownTasks(baseParams, true);  // offset=2 -> v1 drift -> reset #1 offset=0 -> [20,21]
  await fetchExecDrilldownTasks(baseParams, true);  // offset=2 -> v2 drift -> reset #2 offset=0 -> [30,31]
  const callsBeforeCap = srv.calls.length;
  await fetchExecDrilldownTasks(baseParams, true);  // offset=2 -> v3 drift -> CAP HIT! Must NOT fire offset=0!

  const st = execDrawersState.drilldown.tasks;
  assert.strictEqual(srv.calls.length, callsBeforeCap + 1, 'bounded-retry guard must stop after 1 request when cap reached');
  assert.deepStrictEqual(st.items.map(x => x.id), [30, 31], 'must not corrupt items with mismatched v3 slice');
  assert.deepStrictEqual(st.taskIds, [30, 31, 32], 'must keep items/taskIds consistent when cap halts');
  assert.ok(st.error.length > 0, 'must report clear error when continuous drift hits retry cap');
  assert.strictEqual(st.loading, false);
  assert.strictEqual(st.loadingMore, false);

  // Explicit fresh fetch (Retry) clears cap & loads latest v3 cleanly
  await fetchExecDrilldownTasks(baseParams, false);
  assert.deepStrictEqual(execDrawersState.drilldown.tasks.items.map(x => x.id), [40, 41]);
  assert.deepStrictEqual(execDrawersState.drilldown.tasks.taskIds, [40, 41, 42]);
  assert.strictEqual(execDrawersState.drilldown.tasks.error, '');
  assert.strictEqual(execDrawersState.drilldown.tasks.driftResets, 0);
 }

 // 5a. In-flight sequence race guard: stale drifted append resolves AFTER newer filter request -> discarded!
 {
  resetState();
  let resolveSlowAppend = null;
  let callIndex = 0;
  apiImpl = (path) => {
   callIndex += 1;
   if (callIndex === 1) {
    return Promise.resolve({
     ok: true, total: 3, offset: 0, limit: 2, has_more: true,
     task_ids: [1, 2, 3],
     items: [{ id: 1, title: 'T1' }, { id: 2, title: 'T2' }],
    });
   }
   if (callIndex === 2) {
    // Slow append that will later resolve with drifted [2,3]
    return new Promise((resolve) => { resolveSlowAppend = resolve; });
   }
   if (callIndex === 3) {
    // Newer request on different filter resolves immediately
    return Promise.resolve({
     ok: true, total: 1, offset: 0, limit: 2, has_more: false,
     task_ids: [99],
     items: [{ id: 99, title: 'T99' }],
    });
   }
   throw new Error('Unexpected extra API call #' + callIndex + ': ' + path);
  };

  const paramsB = { ...baseParams, task_filter: 'overdue' };
  await fetchExecDrilldownTasks(baseParams, false);
  const slowPromise = fetchExecDrilldownTasks(baseParams, true); // hangs on callIndex=2
  await fetchExecDrilldownTasks(paramsB, false); // callIndex=3 finishes
  assert.deepStrictEqual(execDrawersState.drilldown.tasks.items.map(x => x.id), [99]);

  // Now resolve the stale drifted append from callIndex=2
  resolveSlowAppend({ ok: true, total: 2, offset: 2, limit: 2, has_more: false, task_ids: [2, 3], items: [] });
  await slowPromise;

  const st = execDrawersState.drilldown.tasks;
  assert.strictEqual(callIndex, 3, 'stale drifted append must NOT trigger an offset=0 refetch');
  assert.deepStrictEqual(st.items.map(x => x.id), [99]);
  assert.deepStrictEqual(st.taskIds, [99]);
  assert.strictEqual(st.total, 1);
  assert.strictEqual(st.loading, false);
  assert.strictEqual(st.loadingMore, false);
 }

 // 5b. In-flight sequence race guard during drift-reset inner offset=0 refetch:
 //     if a newer request supersedes the inner offset=0 refetch, the stale inner response is discarded!
 {
  resetState();
  let resolveSlowReset = null;
  let callIndex = 0;
  apiImpl = (path) => {
   callIndex += 1;
   if (callIndex === 1) {
    return Promise.resolve({
     ok: true, total: 3, offset: 0, limit: 2, has_more: true,
     task_ids: [1, 2, 3],
     items: [{ id: 1, title: 'T1' }, { id: 2, title: 'T2' }],
    });
   }
   if (callIndex === 2) {
    // Append detects drift [1,2,3] -> [2,3]
    return Promise.resolve({
     ok: true, total: 2, offset: 2, limit: 2, has_more: false,
     task_ids: [2, 3],
     items: [],
    });
   }
   if (callIndex === 3) {
    // Auto drift-reset offset=0 hangs while a newer user filter request fires
    return new Promise((resolve) => { resolveSlowReset = resolve; });
   }
   if (callIndex === 4) {
    return Promise.resolve({
     ok: true, total: 2, offset: 0, limit: 2, has_more: false,
     task_ids: [77, 78],
     items: [{ id: 77, title: 'T77' }, { id: 78, title: 'T78' }],
    });
   }
   throw new Error('Unexpected API call #' + callIndex + ': ' + path);
  };

  const paramsC = { ...baseParams, task_filter: 'review' };
  await fetchExecDrilldownTasks(baseParams, false);
  const driftPromise = fetchExecDrilldownTasks(baseParams, true);
  // Let microtask queue advance so callIndex=2 resolves and callIndex=3 (auto-reset) is in flight
  await new Promise((r) => setTimeout(r, 15));
  assert.strictEqual(typeof resolveSlowReset, 'function', 'drift reset offset=0 request must be in flight');

  await fetchExecDrilldownTasks(paramsC, false); // supersedes callIndex=3
  assert.deepStrictEqual(execDrawersState.drilldown.tasks.items.map(x => x.id), [77, 78]);

  resolveSlowReset({
   ok: true, total: 2, offset: 0, limit: 2, has_more: false,
   task_ids: [2, 3],
   items: [{ id: 2, title: 'T2' }, { id: 3, title: 'T3' }],
  });
  await driftPromise;

  const st = execDrawersState.drilldown.tasks;
  assert.deepStrictEqual(st.items.map(x => x.id), [77, 78], 'superseded drift-reset response must be discarded');
  assert.deepStrictEqual(st.taskIds, [77, 78]);
  assert.strictEqual(st.loading, false);
 }

 console.log('DRIFT_HARNESS_OK');
})().catch((err) => {
 console.error(err);
 process.exit(1);
});
"""
        proc = subprocess.run(
            ["node", "-e", js_harness, str(DRAWERS_JS_PATH)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, f"JS harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        self.assertIn("DRIFT_HARNESS_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
