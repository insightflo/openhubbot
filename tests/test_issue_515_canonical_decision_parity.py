"""Issue #515: Canonical CEO Decision Queue, Cross-Link Dedup, Atomic Closure & Web/Mobile Parity.

Verifies:
1. Exact 68-row A1 shape fixture (25 person_questions + 17 org_review_cases [14 decision=1,
   3 decision=0] + 26 hub_open_incidents, 0 pending human_approvals, 0 review tasks,
   10 PQ<->org_case cross-links [both queue:org-review:case: and queue:org-review:],
   3 incident<->org_case cross-links [both incident:<target_key> and oc.incident==inc.title,
   including a 3-hop PQ->org_case->incident transitive chain], 1 PQ linked to a done task):
   - raw_total == 68, formal_approvals_pending == 0, duplicates_collapsed == 13,
     linked_resolved_excluded == 1, canonical_ceo_total == 28, canonical_ops_total == 26.
   - Exact 1:1 ID set & order parity between `/api/executive-overview` (`decisions`) and
     `/api/executive-overview/decisions?lane=ceo&dedup=1`.
   - `/api/inbox` decide lane remains formal human_approvals pending == 0 while CEO questions > 0.
   - `GET /api/snapshot` exposes `ceo_decisions_count`, `ceo_ops_issues_count`,
     and `ceo_decisions_revision` matching the canonical summary.
2. All 5 cross-link relationships (approval pending/decided, org_case open/resolved,
   task done/review, PQ.follows closed, incident key/title match).
3. Atomic bidirectional closure across question <-> org_case <-> incident, and immediate
   `snapshot()` `ceo_decisions_count` / `ceo_decisions_revision` updates after `/act`.
4. Web UI unit contract: default `lane='ceo', dedup=true`, `#detail/decisions?lane=ops`
   hash routing, and Row 1 card separating formal approvals / CEO items / ops issues.
"""
from __future__ import annotations

import json
import os
import re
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


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _BrokerInstance:
    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "peers.db"
        self.port = _free_port()
        self.hub_token = secrets.token_hex(24)
        self.base = f"http://127.0.0.1:{self.port}"
        self.proc: subprocess.Popen[str] | None = None

    def start(self) -> None:
        env = os.environ.copy()
        env.pop("CLAUDE_PEERS_ALLOW_INSECURE_PUBLIC", None)
        env.update({
            "CLAUDE_PEERS_HOST": "127.0.0.1",
            "CLAUDE_PEERS_PORT": str(self.port),
            "CLAUDE_PEERS_DB": str(self.db_path),
            "CLAUDE_PEERS_HUB_TOKEN": self.hub_token,
        })
        self.proc = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.time() + 15.0
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(
                    f"broker exited early: {self.proc.stderr.read() if self.proc.stderr else ''}"
                )
            try:
                st, _ = self.req("GET", "/health", auth=None)
                if st == 200:
                    return
            except Exception:
                time.sleep(0.05)
        self.close()
        raise RuntimeError("broker startup timeout")

    def close(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self.proc is not None and self.proc.stderr:
            self.proc.stderr.close()
        self.tmp.cleanup()

    def req(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        auth: str | None = "HUB",
    ) -> tuple[int, dict]:
        headers: dict[str, str] = {}
        if auth == "HUB":
            headers["Authorization"] = f"Bearer {self.hub_token}"
        elif auth:
            headers["Authorization"] = f"Bearer {auth}"
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=10) as resp:
                raw = resp.read()
                return resp.status, (json.loads(raw.decode("utf-8")) if raw else {})
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                parsed = json.loads(raw.decode("utf-8")) if raw else {}
            except Exception:
                parsed = {"raw": raw.decode("utf-8", errors="replace")}
            return exc.code, parsed


class Issue515CanonicalDecisionParityTests(unittest.TestCase):
    def test_01_a1_68_row_fixture_parity_and_bidirectional_closure(self) -> None:
        broker = _BrokerInstance()
        broker.start()
        self.addCleanup(broker.close)

        _, human = broker.req("POST", "/api/peers", {"alias": "대표", "role": "human", "kind": "peer"})
        _, bot = broker.req("POST", "/api/peers", {"alias": "헌터", "role": "bot", "kind": "peer"})
        bot_id = bot["id"]

        # Seed 1 done task for the linked-resolved PQ
        st_tk, tk_res = broker.req("POST", "/api/tasks", {
            "title": "이미 완료된 연계 업무",
            "status": "done",
            "assignees": [bot_id],
        })
        self.assertEqual(st_tk, 201, tk_res)
        done_task_id = int(tk_res["task"]["id"])

        conn = sqlite3.connect(broker.db_path)
        now_iso = "2027-01-01T08:00:00.000Z"

        # --- Seed exact 68-row A1 shape ---
        # 1) 17 open org_review_cases: 14 with decision=1 (CEO), 3 with decision=0 (Ops)
        #    - oc-ceo-1 .. oc-ceo-10 will be cross-linked with 10 PQs
        #      * oc-ceo-10 ALSO has incident='트랜지티브 장애 타이틀' (3-hop PQ -> org_case -> incident!)
        #    - oc-ceo-11 .. oc-ceo-14 are standalone CEO org cases (4)
        #    - oc-ops-1 (`incident:inc-key-match`) matches incident by `incident:<target_key>`
        #    - oc-ops-2 has `incident='타이틀 일치 운영 장애'` matching incident by title
        #    - oc-ops-3 is standalone Ops org case
        for i in range(1, 15):
            oc_key = f"ceo-case-{i}"
            oc_inc = "트랜지티브 장애 타이틀" if i == 10 else ""
            conn.execute(
                """INSERT INTO org_review_cases
                   (key, area, title, state, fingerprint, next_at, looked_at, opened_at,
                    cause, summary, done_when, bot_id, incident, decision)
                   VALUES (?, 'ops', ?, 'person', ?, '', '', ?, '원인', '요약', '완료 기준', ?, ?, 1)""",
                (oc_key, f"CEO 조직 안건 #{i}", f"fp-ceo-{i}", now_iso, bot_id, oc_inc),
            )
        conn.execute(
            """INSERT INTO org_review_cases
               (key, area, title, state, fingerprint, next_at, looked_at, opened_at,
                cause, summary, done_when, bot_id, incident, decision)
               VALUES ('incident:inc-key-match', 'ops', '키 매칭 운영 케이스', 'problem', 'fp-ops-1', '', '', ?,
                       '원인', '요약', '복구', ?, '', 0)""",
            (now_iso, bot_id),
        )
        conn.execute(
            """INSERT INTO org_review_cases
               (key, area, title, state, fingerprint, next_at, looked_at, opened_at,
                cause, summary, done_when, bot_id, incident, decision)
               VALUES ('ops-case-title', 'ops', '타이틀 매칭 운영 케이스', 'problem', 'fp-ops-2', '', '', ?,
                       '원인', '요약', '복구', ?, '타이틀 일치 운영 장애', 0)""",
            (now_iso, bot_id),
        )
        conn.execute(
            """INSERT INTO org_review_cases
               (key, area, title, state, fingerprint, next_at, looked_at, opened_at,
                cause, summary, done_when, bot_id, incident, decision)
               VALUES ('ops-case-solo', 'ops', '단독 운영 케이스', 'problem', 'fp-ops-3', '', '', ?,
                       '원인', '요약', '복구', ?, '', 0)""",
            (now_iso, bot_id),
        )

        # 2) 25 open person_questions:
        #    - 8 linked via `queue:org-review:case:ceo-case-1..8`
        #    - 2 linked via `queue:org-review:ceo-case-9..10` (short prefix; #10 is 3-hop chain!)
        #    - 1 linked to done_task_id (linked_resolved_excluded = 1)
        #    - 14 standalone open PQs
        pq_ids: dict[str, int] = {}
        for i in range(1, 9):
            cur = conn.execute(
                """INSERT INTO person_questions
                   (hub_id, key, source, bot_id, task_id, state, title, question, situation, raised,
                    options_json, recommend, reason, created_at)
                   VALUES ('default', ?, 'queue', ?, NULL, 'open', ?, ?, '배경 상황 설명', '제기 원문',
                           '["진행","보류"]', '진행', '근거', ?)""",
                (f"queue:org-review:case:ceo-case-{i}", bot_id, f"연계 질문 #{i}", f"진행할까요 #{i}?", now_iso),
            )
            pq_ids[f"case-{i}"] = int(cur.lastrowid)

        for i in (9, 10):
            cur = conn.execute(
                """INSERT INTO person_questions
                   (hub_id, key, source, bot_id, task_id, state, title, question, situation, raised,
                    options_json, recommend, reason, created_at)
                   VALUES ('default', ?, 'queue', ?, NULL, 'open', ?, ?, '배경 상황 설명', '제기 원문',
                           '["진행","보류"]', '진행', '근거', ?)""",
                (f"queue:org-review:ceo-case-{i}", bot_id, f"연계 질문 #{i}", f"진행할까요 #{i}?", now_iso),
            )
            pq_ids[f"case-{i}"] = int(cur.lastrowid)

        cur = conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, task_id, state, title, question, situation, raised,
                options_json, created_at)
               VALUES ('default', 'queue:done-task-q', 'queue', ?, ?, 'open',
                       '이미 완료된 업무의 잔여 질문', '확인할까요?', '업무는 이미 done입니다.', '원문',
                       '["확인"]', ?)""",
            (bot_id, done_task_id, now_iso),
        )
        pq_ids["done_task_q"] = int(cur.lastrowid)

        for i in range(1, 15):
            cur = conn.execute(
                """INSERT INTO person_questions
                   (hub_id, key, source, bot_id, task_id, state, title, question, situation, raised,
                    options_json, created_at)
                   VALUES ('default', ?, 'queue', ?, NULL, 'open', ?, ?, '단독 CEO 결정 배경', '원문',
                           '["승인","보류"]', ?)""",
                (f"queue:solo-{i}", bot_id, f"단독 대표 결정 #{i}", f"어떻게 결정할까요 #{i}?", now_iso),
            )
            pq_ids[f"solo-{i}"] = int(cur.lastrowid)

        # 3) 26 open hub_open_incidents:
        #    - 1 key-matched (`inc-key-match` -> `org_case:incident:inc-key-match`)
        #    - 1 title-matched (`inc-title-match` title='타이틀 일치 운영 장애' -> `org_case:ops-case-title`)
        #    - 1 transitive title-matched (`inc-transitive` title='트랜지티브 장애 타이틀' -> `org_case:ceo-case-10` -> `question:<case-10>`)
        #    - 23 standalone open incidents
        conn.execute(
            """INSERT INTO hub_open_incidents (target_key, title, state, opened_at, opened_by, updated_at)
               VALUES ('inc-key-match', '키 일치 장애', 'open', ?, ?, ?)""",
            (now_iso, bot_id, now_iso),
        )
        conn.execute(
            """INSERT INTO hub_open_incidents (target_key, title, state, opened_at, opened_by, updated_at)
               VALUES ('inc-title-match', '타이틀 일치 운영 장애', 'open', ?, ?, ?)""",
            (now_iso, bot_id, now_iso),
        )
        conn.execute(
            """INSERT INTO hub_open_incidents (target_key, title, state, opened_at, opened_by, updated_at)
               VALUES ('inc-transitive', '트랜지티브 장애 타이틀', 'open', ?, ?, ?)""",
            (now_iso, bot_id, now_iso),
        )
        for i in range(1, 24):
            conn.execute(
                """INSERT INTO hub_open_incidents (target_key, title, state, opened_at, opened_by, updated_at)
                   VALUES (?, ?, 'open', ?, ?, ?)""",
                (f"inc-solo-{i}", f"단독 운영 장애 #{i}", now_iso, bot_id, now_iso),
            )
        conn.commit()
        conn.close()

        # --- Verify canonical CEO decisions endpoint ---
        st_ceo, ceo_resp = broker.req(
            "GET",
            "/api/executive-overview/decisions?status=open&lane=ceo&dedup=1&limit=100",
        )
        self.assertEqual(st_ceo, 200, ceo_resp)
        self.assertEqual(ceo_resp["raw_total"], 68)
        self.assertEqual(ceo_resp["formal_approvals_pending"], 0)
        self.assertEqual(ceo_resp["duplicates_collapsed"], 13)
        self.assertEqual(ceo_resp["linked_resolved_excluded"], 1)
        self.assertEqual(ceo_resp["canonical_ceo_total"], 28)
        self.assertEqual(ceo_resp["canonical_ops_total"], 26)
        self.assertEqual(
            ceo_resp["canonical_ceo_total"]
            + ceo_resp["canonical_ops_total"]
            + ceo_resp["duplicates_collapsed"]
            + ceo_resp["linked_resolved_excluded"],
            ceo_resp["raw_total"],
        )
        self.assertEqual(ceo_resp["ceo_decision_total"], 28)
        self.assertEqual(ceo_resp["ops_issue_total"], 26)
        self.assertEqual(ceo_resp["filtered_total"], 28)
        self.assertEqual(len(ceo_resp["items"]), 28)
        self.assertTrue(re.fullmatch(r"[0-9a-f]{16}", ceo_resp["decisions_revision"]))

        # Transitive 3-hop chain PQ -> org_case -> incident collapsed into root PQ!
        q10_item = next(x for x in ceo_resp["items"] if x["id"] == f"question:{pq_ids['case-10']}")
        self.assertEqual(
            sorted(q10_item["linked_ids"]),
            sorted(["org_case:ceo-case-10", "incident:inc-transitive"]),
        )
        self.assertFalse(q10_item["linked_resolved"])

        # Linked-resolved PQ must NOT appear in canonical CEO list, MUST appear when exclude_linked_resolved=0
        ceo_ids = [x["id"] for x in ceo_resp["items"]]
        self.assertNotIn(f"question:{pq_ids['done_task_q']}", ceo_ids)

        st_raw, raw_resp = broker.req(
            "GET",
            "/api/executive-overview/decisions?status=open&dedup=0&limit=100",
        )
        self.assertEqual(st_raw, 200)
        done_q_row = next(x for x in raw_resp["items"] if x["id"] == f"question:{pq_ids['done_task_q']}")
        self.assertTrue(done_q_row["linked_resolved"])
        self.assertEqual(done_q_row["linked_resolved_reason"], "linked_task_done")

        # Verify Ops lane dedup list == 26
        st_ops, ops_resp = broker.req(
            "GET",
            "/api/executive-overview/decisions?status=open&lane=ops&dedup=1&limit=100",
        )
        self.assertEqual(st_ops, 200)
        self.assertEqual(ops_resp["filtered_total"], 26)
        self.assertEqual(len(ops_resp["items"]), 26)
        self.assertTrue(all(x["owner_lane"] == "ops_issue" for x in ops_resp["items"]))
        oc_key_item = next(x for x in ops_resp["items"] if x["id"] == "org_case:incident:inc-key-match")
        self.assertEqual(oc_key_item["linked_ids"], ["incident:inc-key-match"])
        oc_title_item = next(x for x in ops_resp["items"] if x["id"] == "org_case:ops-case-title")
        self.assertEqual(oc_title_item["linked_ids"], ["incident:inc-title-match"])

        # --- Verify /api/executive-overview exact 1:1 ID parity with /decisions?lane=ceo&dedup=1 ---
        st_ov, ov = broker.req("GET", "/api/executive-overview?window=7d")
        self.assertEqual(st_ov, 200, ov)
        kd = ov["kpis"]["ceo_decisions"]
        self.assertEqual(kd["total"], 28)
        self.assertEqual(kd["approvals_pending"], 0)
        self.assertEqual(kd["questions_open"], 28)
        self.assertEqual(kd["operational_alerts"], 26)
        self.assertEqual(kd["raw_total"], 68)
        self.assertEqual(kd["duplicates_collapsed"], 13)
        self.assertEqual(kd["linked_resolved_excluded"], 1)
        self.assertEqual(kd["decisions_revision"], ceo_resp["decisions_revision"])
        self.assertEqual([d["id"] for d in ov["decisions"]], ceo_ids)

        # --- Verify /api/inbox decide lane stays formal approvals == 0 while CEO questions > 0 ---
        st_inb, inb = broker.req("GET", "/api/inbox")
        self.assertEqual(st_inb, 200, inb)
        decide_lane = (inb.get("lanes") or {}).get("decide") or {}
        self.assertEqual(decide_lane.get("total", 0), 0)

        # --- Verify /api/snapshot exposes canonical counts & revision ---
        st_sn, snap0 = broker.req("GET", "/api/snapshot")
        self.assertEqual(st_sn, 200, snap0)
        self.assertEqual(snap0["pending_approvals_count"], 0)
        self.assertEqual(snap0["ceo_decisions_count"], 28)
        self.assertEqual(snap0["ceo_ops_issues_count"], 26)
        self.assertEqual(snap0["ceo_decisions_revision"], ceo_resp["decisions_revision"])
        rev0 = snap0["ceo_decisions_revision"]

        # --- Atomic Bidirectional Closure 1: Answering 3-hop PQ closes org_case AND incident! ---
        st_a1, a1 = broker.req(
            "POST",
            f"/api/executive-overview/decisions/question:{pq_ids['case-10']}/act",
            {
                "action": "answer",
                "confirm": True,
                "selected_option": "진행",
                "idempotency_key": "close-3hop-q10",
            },
        )
        self.assertEqual(st_a1, 200, a1)
        self.assertEqual(a1["state"], "answered")
        self.assertIn("org_case:ceo-case-10", a1["closed_linked_ids"])
        self.assertIn("incident:inc-transitive", a1["closed_linked_ids"])

        conn = sqlite3.connect(broker.db_path)
        self.assertEqual(
            conn.execute("SELECT state FROM org_review_cases WHERE key = 'ceo-case-10'").fetchone()[0],
            "resolved",
        )
        self.assertEqual(
            conn.execute("SELECT state FROM hub_open_incidents WHERE target_key = 'inc-transitive'").fetchone()[0],
            "resolved",
        )
        conn.close()

        # Verify snapshot count & revision updated immediately!
        _, snap1 = broker.req("GET", "/api/snapshot")
        self.assertEqual(snap1["ceo_decisions_count"], 27)
        self.assertEqual(snap1["ceo_ops_issues_count"], 26)
        self.assertNotEqual(snap1["ceo_decisions_revision"], rev0)

        # --- Atomic Bidirectional Closure 2: Resolving org_case settles PQ & resolves incident! ---
        st_a2, a2 = broker.req(
            "POST",
            "/api/executive-overview/decisions/org_case:ceo-case-1/act",
            {"action": "resolve_case", "confirm": True, "reason": "해결됨", "idempotency_key": "close-oc-1"},
        )
        self.assertEqual(st_a2, 200, a2)
        self.assertIn(f"question:{pq_ids['case-1']}", a2["closed_linked_ids"])

        st_a3, a3 = broker.req(
            "POST",
            "/api/executive-overview/decisions/org_case:ops-case-title/act",
            {"action": "resolve_case", "confirm": True, "reason": "복구 완료", "idempotency_key": "close-oc-title"},
        )
        self.assertEqual(st_a3, 200, a3)
        self.assertIn("incident:inc-title-match", a3["closed_linked_ids"])

        conn = sqlite3.connect(broker.db_path)
        self.assertEqual(
            conn.execute("SELECT state FROM person_questions WHERE id = ?", (pq_ids["case-1"],)).fetchone()[0],
            "settled",
        )
        self.assertEqual(
            conn.execute("SELECT state FROM hub_open_incidents WHERE target_key = 'inc-title-match'").fetchone()[0],
            "resolved",
        )
        conn.close()

        # --- Atomic Bidirectional Closure 3: Resolving incident resolves linked org_case! ---
        st_a4, a4 = broker.req(
            "POST",
            "/api/executive-overview/decisions/incident:inc-key-match/act",
            {"action": "resolve_incident", "confirm": True, "reason": "조치 완료", "idempotency_key": "close-inc-key"},
        )
        self.assertEqual(st_a4, 200, a4)
        self.assertIn("org_case:incident:inc-key-match", a4["closed_linked_ids"])

        conn = sqlite3.connect(broker.db_path)
        self.assertEqual(
            conn.execute("SELECT state FROM org_review_cases WHERE key = 'incident:inc-key-match'").fetchone()[0],
            "resolved",
        )
        conn.close()

        _, snap2 = broker.req("GET", "/api/snapshot")
        self.assertEqual(snap2["ceo_decisions_count"], 26)
        self.assertEqual(snap2["ceo_ops_issues_count"], 24)
        self.assertNotEqual(snap2["ceo_decisions_revision"], snap1["ceo_decisions_revision"])

    def test_02_all_five_cross_link_relationships(self) -> None:
        broker = _BrokerInstance()
        broker.start()
        self.addCleanup(broker.close)

        _, bot = broker.req("POST", "/api/peers", {"alias": "봇A", "role": "bot", "kind": "peer"})
        bot_id = bot["id"]

        # (a) Pending approval + Decided approval
        _, ap_pending = broker.req("POST", "/api/approvals", {
            "requester_id": bot_id, "title": "대기 승인", "summary": "요약", "options": ["승인", "거절"],
        })
        ap_pending_id = int(ap_pending["approval"]["id"])

        _, ap_decided = broker.req("POST", "/api/approvals", {
            "requester_id": bot_id, "title": "이미 결정된 승인", "summary": "요약", "options": ["승인", "거절"],
        })
        ap_decided_id = int(ap_decided["approval"]["id"])

        # (c) Review task
        _, tk_rev = broker.req("POST", "/api/tasks", {
            "title": "검토 중 업무", "status": "review", "assignees": [bot_id],
        })
        tk_rev_id = int(tk_rev["task"]["id"])

        conn = sqlite3.connect(broker.db_path)
        now_iso = "2027-01-01T09:00:00.000Z"
        conn.execute(
            "UPDATE human_approvals SET status = 'approved', selected_option = '승인', decided_by = 'operator', decided_at = ? WHERE id = ?",
            (now_iso, ap_decided_id),
        )

        # (a1) PQ linked to pending approval -> duplicate_of approval:<id>
        q_ap_pend = int(conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, state, title, question, situation, raised, options_json, approval_id, created_at)
               VALUES ('default', 'queue:ap-pend', 'queue', ?, 'open', '승인 연계 질문', '승인할까요?', '상황', '원문', '[]', ?, ?)""",
            (bot_id, ap_pending_id, now_iso),
        ).lastrowid)

        # (a2) PQ linked to decided approval -> linked_resolved (approval_already_decided)
        q_ap_done = int(conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, state, title, question, situation, raised, options_json, approval_id, created_at)
               VALUES ('default', 'queue:ap-done', 'queue', ?, 'open', '종료 승인 잔여 질문', '승인할까요?', '상황', '원문', '[]', ?, ?)""",
            (bot_id, ap_decided_id, now_iso),
        ).lastrowid)

        # (b1) Open PQ pointing to already-resolved org_case -> linked_resolved (org_case_already_resolved)
        conn.execute(
            """INSERT INTO org_review_cases
               (key, area, title, state, fingerprint, next_at, looked_at, opened_at, fixed_at, cause, summary, done_when, bot_id, decision)
               VALUES ('already-fixed', 'ops', '해결된 케이스', 'resolved', 'fp-f', '', '', ?, ?, '원인', '요약', '완료', ?, 1)""",
            (now_iso, now_iso, bot_id),
        )
        q_oc_fixed = int(conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, state, title, question, situation, raised, options_json, created_at)
               VALUES ('default', 'queue:org-review:case:already-fixed', 'queue', ?, 'open', '해결 케이스 잔여 질문', '확인?', '상황', '원문', '[]', ?)""",
            (bot_id, now_iso),
        ).lastrowid)

        # (b2) Open org_case whose linked PQ is already answered -> linked_resolved (question_already_handled)
        conn.execute(
            """INSERT INTO org_review_cases
               (key, area, title, state, fingerprint, next_at, looked_at, opened_at, cause, summary, done_when, bot_id, decision)
               VALUES ('pq-handled', 'ops', '질문 완료된 케이스', 'person', 'fp-h', '', '', ?, '원인', '요약', '완료', ?, 1)""",
            (now_iso, bot_id),
        )
        conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, state, title, question, situation, raised, options_json, outcome, closed_at, created_at)
               VALUES ('default', 'queue:org-review:case:pq-handled', 'queue', ?, 'answered', '답변 완료 질문', '확인?', '상황', '원문', '[]', '진행', ?, ?)""",
            (bot_id, now_iso, now_iso),
        )

        # (c) Open PQ linked to review task -> PQ is primary, task_review is duplicate_of PQ
        q_rev_tk = int(conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, task_id, state, title, question, situation, raised, options_json, created_at)
               VALUES ('default', 'queue:rev-task', 'queue', ?, ?, 'open', '검토 업무 질문', '검토 승인?', '상황', '원문', '["승인","반려"]', ?)""",
            (bot_id, tk_rev_id, now_iso),
        ).lastrowid)

        # (d) Open PQ with follows -> closed parent PQ -> linked_resolved (parent_question_closed)
        parent_closed = int(conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, state, title, question, situation, raised, options_json, outcome, closed_at, created_at)
               VALUES ('default', 'queue:parent-closed', 'queue', ?, 'settled', '선행 종료 질문', '확인?', '상황', '원문', '[]', '종료', ?, ?)""",
            (bot_id, now_iso, now_iso),
        ).lastrowid)
        q_child_closed = int(conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, state, title, question, situation, raised, options_json, follows, created_at)
               VALUES ('default', 'queue:child-follows-closed', 'queue', ?, 'open', '종료 선행의 후속 질문', '확인?', '상황', '원문', '[]', ?, ?)""",
            (bot_id, parent_closed, now_iso),
        ).lastrowid)

        conn.commit()
        conn.close()

        # Inspect raw open list to verify exact per-row annotations
        st_raw, raw = broker.req("GET", "/api/executive-overview/decisions?status=open&dedup=0&limit=100")
        self.assertEqual(st_raw, 200, raw)
        by_id = {x["id"]: x for x in raw["items"]}

        self.assertEqual(by_id[f"question:{q_ap_pend}"]["duplicate_of_id"], f"approval:{ap_pending_id}")
        self.assertIn(f"question:{q_ap_pend}", by_id[f"approval:{ap_pending_id}"]["linked_ids"])

        self.assertTrue(by_id[f"question:{q_ap_done}"]["linked_resolved"])
        self.assertEqual(by_id[f"question:{q_ap_done}"]["linked_resolved_reason"], "approval_already_decided")

        self.assertTrue(by_id[f"question:{q_oc_fixed}"]["linked_resolved"])
        self.assertEqual(by_id[f"question:{q_oc_fixed}"]["linked_resolved_reason"], "org_case_already_resolved")

        self.assertTrue(by_id["org_case:pq-handled"]["linked_resolved"])
        self.assertEqual(by_id["org_case:pq-handled"]["linked_resolved_reason"], "question_already_handled")

        self.assertEqual(by_id[f"task_review:{tk_rev_id}"]["duplicate_of_id"], f"question:{q_rev_tk}")
        self.assertIn(f"task_review:{tk_rev_id}", by_id[f"question:{q_rev_tk}"]["linked_ids"])

        self.assertTrue(by_id[f"question:{q_child_closed}"]["linked_resolved"])
        self.assertEqual(by_id[f"question:{q_child_closed}"]["linked_resolved_reason"], "parent_question_closed")

        # Canonical CEO list has strictly 2 primaries: approval:<ap_pending_id> and question:<q_rev_tk>
        st_can, can = broker.req("GET", "/api/executive-overview/decisions?status=open&lane=ceo&dedup=1&limit=100")
        self.assertEqual(st_can, 200, can)
        self.assertEqual(can["formal_approvals_pending"], 1)
        self.assertEqual(can["canonical_ceo_total"], 2)
        self.assertEqual(can["duplicates_collapsed"], 2)
        self.assertEqual(can["linked_resolved_excluded"], 4)
        self.assertEqual(
            [x["id"] for x in can["items"]],
            [f"approval:{ap_pending_id}", f"question:{q_rev_tk}"],
        )

    def test_03_web_js_canonical_defaults_hash_lane_and_kpi_card_split(self) -> None:
        js_07e = REPO_ROOT / "web" / "dashboard" / "js" / "07e-exec-detail-workspace.js"
        js_07g = REPO_ROOT / "web" / "dashboard" / "js" / "07g-exec-v4c-charts.js"
        js_07h = REPO_ROOT / "web" / "dashboard" / "js" / "07h-exec-decision-workspace.js"
        harness = f"""
const fs = require('fs');
const vm = require('vm');
function mkNode(tag, cls, txt) {{
  return {{
    tagName: String(tag || 'DIV').toUpperCase(),
    id: '',
    className: cls || '',
    textContent: txt == null ? '' : String(txt),
    hidden: false,
    disabled: false,
    dataset: {{}},
    attrs: {{}},
    children: [],
    style: {{}},
    setAttribute(k, v) {{ this.attrs[k] = String(v); }},
    addEventListener() {{}},
    append(...xs) {{
      for (const x of xs) {{
        if (!x) continue;
        this.children.push(x);
      }}
    }},
    replaceChildren(...xs) {{ this.children = xs.filter(Boolean); }},
    collectText() {{
      const own = this.textContent || '';
      const childText = this.children.map(c => typeof c.collectText === 'function' ? c.collectText() : (c.text || '')).join(' ');
      return (own + ' ' + childText).trim();
    }},
  }};
}}
const ctx = {{
  window: {{}},
  URLSearchParams,
  Math,
  Date,
  document: {{
    createElement: (t) => mkNode(t),
    createTextNode: (t) => ({{ text: String(t) }}),
    addEventListener() {{}},
    documentElement: {{ scrollTop: 0 }},
    body: {{ classList: {{ add() {{}}, remove() {{}} }} }},
    activeElement: null,
  }},
  requestAnimationFrame: () => {{}},
  $: () => null,
  execStr: (v) => (v == null ? '' : String(v)),
  execNum: (v) => (Number.isFinite(Number(v)) ? Number(v) : 0),
  execT: (ko) => ko,
  execEl: (tag, cls, txt) => mkNode(tag, cls, txt),
  execBtn: (cls, txt) => mkNode('button', cls, txt),
  execV4State: {{ window: '7d', focus: 'all', activityMode: 'org' }},
  execDrawersState: {{ drilldown: {{}}, human: {{}}, bot: {{}} }},
  closeAllExecDrawers: () => {{}},
  execActiveOverviewData: () => ({{ window: '7d', range_label_kst: '' }}),
  execWindowLabel: () => '최근 7일',
  api: () => Promise.resolve({{ ok: true, items: [] }}),
}};
ctx.window = ctx;
vm.runInNewContext(fs.readFileSync({json.dumps(str(js_07h))}, 'utf8'), ctx);
vm.runInNewContext(fs.readFileSync({json.dumps(str(js_07e))}, 'utf8'), ctx);
vm.runInNewContext(fs.readFileSync({json.dumps(str(js_07g))}, 'utf8'), ctx);

const defaultState = {{
  lane: ctx.execDecisionState.lane,
  dedup: ctx.execDecisionState.dedup,
}};
const parsedOps = ctx.parseExecDetailRouteHash('#detail/decisions?lane=ops');
const parsedDefault = ctx.parseExecDetailRouteHash('#detail/decisions');
ctx.openExecDetailWorkspace('decisions', {{ ...parsedOps.params, skipFetch: true }});
const afterOpenOpsLane = ctx.execDecisionState.lane;

const card = ctx.execV4cBuildDecisionsCard({{
  kpis: {{
    ceo_decisions: {{
      total: 28,
      approvals_pending: 0,
      questions_open: 28,
      operational_alerts: 26,
      raw_total: 68,
    }},
    bots: {{ online: 3, total: 4, working_now: 1 }},
  }},
}});
console.log(JSON.stringify({{
  defaultState,
  parsedOps: parsedOps.params,
  parsedDefault: parsedDefault.params,
  afterOpenOpsLane,
  cardCeoTotal: card.dataset.ceoTotal,
  cardOpsTotal: card.dataset.opsTotal,
  cardText: card.collectText(),
}}));
"""
        res = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=15)
        self.assertEqual(res.returncode, 0, f"Node VM check failed:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}")
        out = json.loads(res.stdout.strip())
        self.assertEqual(out["defaultState"], {"lane": "ceo", "dedup": True})
        self.assertEqual(out["parsedOps"]["lane"], "ops")
        self.assertTrue(out["parsedOps"]["dedup"])
        self.assertEqual(out["parsedDefault"]["lane"], "ceo")
        self.assertTrue(out["parsedDefault"]["dedup"])
        self.assertEqual(out["afterOpenOpsLane"], "ops")
        self.assertEqual(out["cardCeoTotal"], "28")
        self.assertEqual(out["cardOpsTotal"], "26")
        self.assertIn("대표 결정 대기", out["cardText"])
        self.assertIn("28건", out["cardText"])
        self.assertIn("승인 0", out["cardText"])
        self.assertIn("질문·안건 28", out["cardText"])
        self.assertIn("운영 이슈 26", out["cardText"])
        self.assertNotIn("68", out["cardText"])


if __name__ == "__main__":
    unittest.main()
