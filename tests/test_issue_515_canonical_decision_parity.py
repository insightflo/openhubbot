"""Issue #515: Canonical CEO Decision Queue, Strict Explicit-Key Dedup, Atomic Closure & Parity.

Verifies (using synthetic test fixtures, NOT live A1 counts):
1. Synthetic 68-row shape fixture (25 person_questions + 17 org_review_cases [14 decision=1,
   3 decision=0] + 26 hub_open_incidents, 0 pending human_approvals, 0 review tasks,
   10 explicit PQ<->org_case cross-links [both queue:org-review:case: and queue:org-review:],
   2 explicit incident<->org_case cross-links [key === 'incident:' + target_key, including
   a 3-hop PQ->org_case:incident:->incident chain], 1 legacy title-only incident<->org_case
   match [NOT collapsed, surfaced only in advisory_related_ids], and 1 PQ linked to a done task):
   - raw_total == 68, formal_approvals_pending == 0, duplicates_collapsed == 12,
     linked_resolved_excluded == 1, canonical_ceo_total == 28, canonical_ops_total == 27.
   - Exact 1:1 ID set & order parity between `/api/executive-overview` (`decisions`) and
     `/api/executive-overview/decisions?lane=ceo&dedup=1`.
   - `/api/inbox` decide lane remains formal human_approvals pending == 0 while CEO questions > 0.
   - `GET /api/snapshot` exposes `ceo_decisions_count`, `ceo_ops_issues_count`,
     and `ceo_decisions_revision` matching the canonical summary.
2. All 5 cross-link relationships (approval pending/decided, org_case open/resolved,
   task done/review, PQ.follows closed, incident explicit key vs advisory title-only).
3. Web UI unit contract: default `lane='ceo', dedup=true`, `#detail/decisions?lane=ops`
   hash routing, and Row 1 card separating formal approvals / CEO items / ops issues.
4. A/B Same-Title Bidirectional Negative Regression Suite (Maradot P1 fix):
   - Two distinct incidents A & B sharing the exact same title, each with explicit
     org_case (`incident:A`, `incident:B`) and person_question (`queue:org-review:case:incident:A/B`):
     * `resolve_case` on `org_case:incident:A` closes ONLY A's trio; B stays open.
     * `resolve_incident` on `incident:A` closes ONLY A's trio; B stays open.
     * `cancel` on `incident:A` records `dismissed` (NEVER `resolved`), cancels A's case/question,
       and NEVER touches B.
     * `cancel` on `org_case:incident:A` cancels A's case/question, leaves `incident:A` open,
       and NEVER touches B.
     * `defer` leaves all linked records open; `answer` on A's question settles A's org_case
       as `closed` and NEVER marks `incident:A` as `resolved` or touches B.
     * Legacy title-only match (non-`incident:` org_case key whose `incident` text matches an
       open incident's title) stays independently open, is surfaced ONLY in `advisory_related_ids`,
       and is NEVER auto-collapsed or cross-mutated on write.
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
    def test_01_synthetic_68_row_fixture_parity_and_explicit_closure(self) -> None:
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

        # --- Seed synthetic 68-row test fixture (NOT live A1 counts) ---
        # 1) 17 open org_review_cases: 14 with decision=1 (CEO), 3 with decision=0 (Ops)
        #    - ceo-case-1 .. ceo-case-9 + `incident:inc-transitive` (10 CEO org cases linked to 10 PQs)
        #      * `incident:inc-transitive` is an explicit key 3-hop chain: PQ -> org_case:incident:inc-transitive -> incident:inc-transitive
        #    - ceo-case-11 .. ceo-case-14 are standalone CEO org cases (4)
        #    - `incident:inc-key-match` (decision=0) explicitly matches `incident:inc-key-match`
        #    - `ops-case-title` (decision=0) has title-only `incident='타이틀 일치 운영 장애'` (advisory ONLY, NOT collapsed!)
        #    - `ops-case-solo` (decision=0) is standalone Ops org case
        for i in range(1, 15):
            if i == 10:
                oc_key = "incident:inc-transitive"
            else:
                oc_key = f"ceo-case-{i}"
            conn.execute(
                """INSERT INTO org_review_cases
                   (key, area, title, state, fingerprint, next_at, looked_at, opened_at,
                    cause, summary, done_when, bot_id, incident, decision)
                   VALUES (?, 'ops', ?, 'person', ?, '', '', ?, '원인', '요약', '완료 기준', ?, '', 1)""",
                (oc_key, f"CEO 조직 안건 #{i}", f"fp-ceo-{i}", now_iso, bot_id),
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
               VALUES ('ops-case-title', 'ops', '타이틀만 일치 운영 케이스', 'problem', 'fp-ops-2', '', '', ?,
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
        #    - 2 linked via `queue:org-review:ceo-case-9` & `queue:org-review:incident:inc-transitive` (short prefix)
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

        for label, pq_key in (("case-9", "queue:org-review:ceo-case-9"), ("case-10", "queue:org-review:incident:inc-transitive")):
            cur = conn.execute(
                """INSERT INTO person_questions
                   (hub_id, key, source, bot_id, task_id, state, title, question, situation, raised,
                    options_json, recommend, reason, created_at)
                   VALUES ('default', ?, 'queue', ?, NULL, 'open', ?, ?, '배경 상황 설명', '제기 원문',
                           '["진행","보류"]', '진행', '근거', ?)""",
                (pq_key, bot_id, f"연계 질문 {label}", f"진행할까요 {label}?", now_iso),
            )
            pq_ids[label] = int(cur.lastrowid)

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
        #    - 1 explicit key-matched ops incident (`inc-key-match` -> `org_case:incident:inc-key-match`)
        #    - 1 explicit key-matched 3-hop incident (`inc-transitive` -> `org_case:incident:inc-transitive` -> `question:<case-10>`)
        #    - 1 title-only incident (`inc-title-only` title='타이틀 일치 운영 장애' -> NOT collapsed, advisory ONLY!)
        #    - 23 standalone open incidents
        conn.execute(
            """INSERT INTO hub_open_incidents (target_key, title, state, opened_at, opened_by, updated_at)
               VALUES ('inc-key-match', '키 일치 장애', 'open', ?, ?, ?)""",
            (now_iso, bot_id, now_iso),
        )
        conn.execute(
            """INSERT INTO hub_open_incidents (target_key, title, state, opened_at, opened_by, updated_at)
               VALUES ('inc-transitive', '트랜지티브 장애 타이틀', 'open', ?, ?, ?)""",
            (now_iso, bot_id, now_iso),
        )
        conn.execute(
            """INSERT INTO hub_open_incidents (target_key, title, state, opened_at, opened_by, updated_at)
               VALUES ('inc-title-only', '타이틀 일치 운영 장애', 'open', ?, ?, ?)""",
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
        # Explicit links collapsed: 10 PQ<->org_case + 2 explicit incident<->org_case = 12 (title-only NOT collapsed!)
        st_ceo, ceo_resp = broker.req(
            "GET",
            "/api/executive-overview/decisions?status=open&lane=ceo&dedup=1&limit=100",
        )
        self.assertEqual(st_ceo, 200, ceo_resp)
        self.assertEqual(ceo_resp["raw_total"], 68)
        self.assertEqual(ceo_resp["formal_approvals_pending"], 0)
        self.assertEqual(ceo_resp["duplicates_collapsed"], 12)
        self.assertEqual(ceo_resp["linked_resolved_excluded"], 1)
        self.assertEqual(ceo_resp["canonical_ceo_total"], 28)
        self.assertEqual(ceo_resp["canonical_ops_total"], 27)
        self.assertEqual(
            ceo_resp["canonical_ceo_total"]
            + ceo_resp["canonical_ops_total"]
            + ceo_resp["duplicates_collapsed"]
            + ceo_resp["linked_resolved_excluded"],
            ceo_resp["raw_total"],
        )
        self.assertEqual(ceo_resp["ceo_decision_total"], 28)
        self.assertEqual(ceo_resp["ops_issue_total"], 27)
        self.assertEqual(ceo_resp["filtered_total"], 28)
        self.assertEqual(len(ceo_resp["items"]), 28)
        self.assertTrue(re.fullmatch(r"[0-9a-f]{16}", ceo_resp["decisions_revision"]))

        # Transitive 3-hop explicit-key chain PQ -> org_case:incident:inc-transitive -> incident:inc-transitive
        q10_item = next(x for x in ceo_resp["items"] if x["id"] == f"question:{pq_ids['case-10']}")
        self.assertEqual(
            sorted(q10_item["linked_ids"]),
            sorted(["org_case:incident:inc-transitive", "incident:inc-transitive"]),
        )
        self.assertFalse(q10_item["linked_resolved"])

        # Linked-resolved PQ must NOT appear in canonical CEO list, MUST appear when dedup=0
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

        # Verify Ops lane dedup list == 27 (title-only incident & org_case BOTH stay independently open!)
        st_ops, ops_resp = broker.req(
            "GET",
            "/api/executive-overview/decisions?status=open&lane=ops&dedup=1&limit=100",
        )
        self.assertEqual(st_ops, 200)
        self.assertEqual(ops_resp["filtered_total"], 27)
        self.assertEqual(len(ops_resp["items"]), 27)
        self.assertTrue(all(x["owner_lane"] == "ops_issue" for x in ops_resp["items"]))

        oc_key_item = next(x for x in ops_resp["items"] if x["id"] == "org_case:incident:inc-key-match")
        self.assertEqual(oc_key_item["linked_ids"], ["incident:inc-key-match"])

        # Title-only match stays independently open & uncollapsed, surfaced ONLY in advisory_related_ids!
        oc_title_item = next(x for x in ops_resp["items"] if x["id"] == "org_case:ops-case-title")
        inc_title_item = next(x for x in ops_resp["items"] if x["id"] == "incident:inc-title-only")
        self.assertEqual(oc_title_item["linked_ids"], [])
        self.assertEqual(oc_title_item["advisory_related_ids"], ["incident:inc-title-only"])
        self.assertIsNone(inc_title_item["duplicate_of_id"])
        self.assertEqual(inc_title_item["advisory_related_ids"], ["org_case:ops-case-title"])

        # --- Verify /api/executive-overview exact 1:1 ID parity with /decisions?lane=ceo&dedup=1 ---
        st_ov, ov = broker.req("GET", "/api/executive-overview?window=7d")
        self.assertEqual(st_ov, 200, ov)
        kd = ov["kpis"]["ceo_decisions"]
        self.assertEqual(kd["total"], 28)
        self.assertEqual(kd["approvals_pending"], 0)
        self.assertEqual(kd["questions_open"], 28)
        self.assertEqual(kd["operational_alerts"], 27)
        self.assertEqual(kd["raw_total"], 68)
        self.assertEqual(kd["duplicates_collapsed"], 12)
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
        self.assertEqual(snap0["ceo_ops_issues_count"], 27)
        self.assertEqual(snap0["ceo_decisions_revision"], ceo_resp["decisions_revision"])
        rev0 = snap0["ceo_decisions_revision"]

        # --- Semantic check: Answering PQ settles ONLY its explicit org_case (NEVER marks incident resolved!) ---
        st_a1, a1 = broker.req(
            "POST",
            f"/api/executive-overview/decisions/question:{pq_ids['case-10']}/act",
            {
                "action": "answer",
                "confirm": True,
                "selected_option": "진행",
                "idempotency_key": "answer-q10-no-inc-resolve",
            },
        )
        self.assertEqual(st_a1, 200, a1)
        self.assertEqual(a1["state"], "answered")
        self.assertEqual(a1["closed_linked_ids"], ["org_case:incident:inc-transitive"])

        conn = sqlite3.connect(broker.db_path)
        self.assertEqual(
            conn.execute("SELECT state FROM org_review_cases WHERE key = 'incident:inc-transitive'").fetchone()[0],
            "closed",
        )
        # Underlying operational incident MUST stay 'open' until resolved explicitly!
        self.assertEqual(
            conn.execute("SELECT state FROM hub_open_incidents WHERE target_key = 'inc-transitive'").fetchone()[0],
            "open",
        )
        conn.close()

        # Verify snapshot count & revision updated immediately:
        # CEO dropped 28 -> 27; Ops rose 27 -> 28 because inc-transitive is still an open operational fault!
        _, snap1 = broker.req("GET", "/api/snapshot")
        self.assertEqual(snap1["ceo_decisions_count"], 27)
        self.assertEqual(snap1["ceo_ops_issues_count"], 28)
        self.assertNotEqual(snap1["ceo_decisions_revision"], rev0)

        # --- Explicit Bidirectional Closure: resolve_case on org_case:ceo-case-1 settles PQ ---
        st_a2, a2 = broker.req(
            "POST",
            "/api/executive-overview/decisions/org_case:ceo-case-1/act",
            {"action": "resolve_case", "confirm": True, "reason": "해결됨", "idempotency_key": "close-oc-1"},
        )
        self.assertEqual(st_a2, 200, a2)
        self.assertEqual(a2["closed_linked_ids"], [f"question:{pq_ids['case-1']}"])

        # --- Title-only org_case resolution MUST NOT touch title-only incident ---
        st_a3, a3 = broker.req(
            "POST",
            "/api/executive-overview/decisions/org_case:ops-case-title/act",
            {"action": "resolve_case", "confirm": True, "reason": "케이스만 정리", "idempotency_key": "close-oc-title"},
        )
        self.assertEqual(st_a3, 200, a3)
        self.assertEqual(a3["closed_linked_ids"], [])

        conn = sqlite3.connect(broker.db_path)
        self.assertEqual(
            conn.execute("SELECT state FROM person_questions WHERE id = ?", (pq_ids["case-1"],)).fetchone()[0],
            "settled",
        )
        self.assertEqual(
            conn.execute("SELECT state FROM hub_open_incidents WHERE target_key = 'inc-title-only'").fetchone()[0],
            "open",
        )
        conn.close()

        # --- Explicit Bidirectional Closure: resolve_incident resolves explicit org_case:incident:inc-key-match ---
        st_a4, a4 = broker.req(
            "POST",
            "/api/executive-overview/decisions/incident:inc-key-match/act",
            {"action": "resolve_incident", "confirm": True, "reason": "조치 완료", "idempotency_key": "close-inc-key"},
        )
        self.assertEqual(st_a4, 200, a4)
        self.assertEqual(a4["closed_linked_ids"], ["org_case:incident:inc-key-match"])

        conn = sqlite3.connect(broker.db_path)
        self.assertEqual(
            conn.execute("SELECT state FROM org_review_cases WHERE key = 'incident:inc-key-match'").fetchone()[0],
            "resolved",
        )
        conn.close()

        _, snap2 = broker.req("GET", "/api/snapshot")
        self.assertEqual(snap2["ceo_decisions_count"], 26)
        self.assertEqual(snap2["ceo_ops_issues_count"], 26)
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
      operational_alerts: 27,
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
        self.assertEqual(out["cardOpsTotal"], "27")
        self.assertIn("대표 결정 대기", out["cardText"])
        self.assertIn("28건", out["cardText"])
        self.assertIn("승인 0", out["cardText"])
        self.assertIn("질문·안건 28", out["cardText"])
        self.assertIn("운영 이슈 27", out["cardText"])
        self.assertNotIn("68", out["cardText"])

    def _seed_same_title_ab_pair(self, broker: _BrokerInstance, bot_id: str) -> tuple[int, int]:
        """Seed two distinct incidents A & B sharing the exact same title, each with its own
        explicit org_review_case (`incident:A`, `incident:B`) and person_question
        (`queue:org-review:case:incident:A`, `queue:org-review:case:incident:B`)."""
        shared_title = "일정 #42 멈춤"
        now_iso = "2027-01-01T10:00:00.000Z"
        conn = sqlite3.connect(broker.db_path)
        for tag in ("A", "B"):
            conn.execute(
                """INSERT INTO hub_open_incidents (target_key, title, state, opened_at, opened_by, updated_at)
                   VALUES (?, ?, 'open', ?, ?, ?)""",
                (tag, shared_title, now_iso, bot_id, now_iso),
            )
            conn.execute(
                """INSERT INTO org_review_cases
                   (key, area, title, state, fingerprint, next_at, looked_at, opened_at,
                    cause, summary, done_when, bot_id, incident, decision)
                   VALUES (?, 'ops', ?, 'person', ?, '', '', ?, '원인', '요약', '완료 기준', ?, ?, 1)""",
                (f"incident:{tag}", f"케이스 {tag}", f"fp-{tag}", now_iso, bot_id, shared_title),
            )
        qa = int(conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, state, title, question, situation, raised, options_json, created_at)
               VALUES ('default', 'queue:org-review:case:incident:A', 'queue', ?, 'open',
                       '장애 A 결정', 'A를 어떻게 할까요?', '배경 A', '원문 A', '["진행","보류"]', ?)""",
            (bot_id, now_iso),
        ).lastrowid)
        qb = int(conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, state, title, question, situation, raised, options_json, created_at)
               VALUES ('default', 'queue:org-review:case:incident:B', 'queue', ?, 'open',
                       '장애 B 결정', 'B를 어떻게 할까요?', '배경 B', '원문 B', '["진행","보류"]', ?)""",
            (bot_id, now_iso),
        ).lastrowid)
        conn.commit()
        conn.close()
        return qa, qb

    def _read_ab_states(self, db_path: Path, qa: int, qb: int) -> dict[str, tuple]:
        conn = sqlite3.connect(db_path)
        out = {
            "inc_A": conn.execute("SELECT state, resolved_at FROM hub_open_incidents WHERE target_key = 'A'").fetchone(),
            "inc_B": conn.execute("SELECT state, resolved_at FROM hub_open_incidents WHERE target_key = 'B'").fetchone(),
            "oc_A": conn.execute("SELECT state, fixed_at FROM org_review_cases WHERE key = 'incident:A'").fetchone(),
            "oc_B": conn.execute("SELECT state, fixed_at FROM org_review_cases WHERE key = 'incident:B'").fetchone(),
            "q_A": conn.execute("SELECT state FROM person_questions WHERE id = ?", (qa,)).fetchone(),
            "q_B": conn.execute("SELECT state FROM person_questions WHERE id = ?", (qb,)).fetchone(),
        }
        conn.close()
        return out

    def test_04_same_title_ab_bidirectional_negative_regressions(self) -> None:
        # Subtest 1: resolve_case on org_case:incident:A closes ONLY A; B stays strictly open!
        with self.subTest("resolve_case_on_A_never_touches_same_title_B"):
            broker = _BrokerInstance()
            broker.start()
            try:
                _, bot = broker.req("POST", "/api/peers", {"alias": "봇", "role": "bot", "kind": "peer"})
                qa, qb = self._seed_same_title_ab_pair(broker, bot["id"])

                st, res = broker.req(
                    "POST",
                    "/api/executive-overview/decisions/org_case:incident:A/act",
                    {"action": "resolve_case", "confirm": True, "reason": "A 해결", "idempotency_key": "ab-rc-a"},
                )
                self.assertEqual(st, 200, res)
                self.assertEqual(sorted(res["closed_linked_ids"]), sorted([f"question:{qa}", "incident:A"]))
                self.assertNotIn("incident:B", res["closed_linked_ids"])
                self.assertNotIn("org_case:incident:B", res["closed_linked_ids"])
                self.assertNotIn(f"question:{qb}", res["closed_linked_ids"])

                s = self._read_ab_states(broker.db_path, qa, qb)
                self.assertEqual(s["inc_A"][0], "resolved")
                self.assertIsNotNone(s["inc_A"][1])
                self.assertEqual(s["oc_A"][0], "resolved")
                self.assertEqual(s["q_A"][0], "settled")
                # B MUST remain completely open!
                self.assertEqual(s["inc_B"], ("open", None))
                self.assertEqual(s["oc_B"][0], "person")
                self.assertEqual(s["q_B"][0], "open")
            finally:
                broker.close()

        # Subtest 2: resolve_incident on incident:A closes ONLY A; B stays strictly open!
        with self.subTest("resolve_incident_on_A_never_touches_same_title_B"):
            broker = _BrokerInstance()
            broker.start()
            try:
                _, bot = broker.req("POST", "/api/peers", {"alias": "봇", "role": "bot", "kind": "peer"})
                qa, qb = self._seed_same_title_ab_pair(broker, bot["id"])

                st, res = broker.req(
                    "POST",
                    "/api/executive-overview/decisions/incident:A/act",
                    {"action": "resolve_incident", "confirm": True, "reason": "A 복구", "idempotency_key": "ab-ri-a"},
                )
                self.assertEqual(st, 200, res)
                self.assertEqual(sorted(res["closed_linked_ids"]), sorted(["org_case:incident:A", f"question:{qa}"]))
                self.assertNotIn("org_case:incident:B", res["closed_linked_ids"])
                self.assertNotIn(f"question:{qb}", res["closed_linked_ids"])

                s = self._read_ab_states(broker.db_path, qa, qb)
                self.assertEqual(s["inc_A"][0], "resolved")
                self.assertEqual(s["oc_A"][0], "resolved")
                self.assertEqual(s["q_A"][0], "settled")
                # B MUST remain completely open!
                self.assertEqual(s["inc_B"], ("open", None))
                self.assertEqual(s["oc_B"][0], "person")
                self.assertEqual(s["q_B"][0], "open")
            finally:
                broker.close()

        # Subtest 3a: cancel on incident:A marks incident:A 'dismissed' (NEVER 'resolved') & never touches B!
        with self.subTest("cancel_incident_A_dismissed_never_resolved_never_touches_B"):
            broker = _BrokerInstance()
            broker.start()
            try:
                _, bot = broker.req("POST", "/api/peers", {"alias": "봇", "role": "bot", "kind": "peer"})
                qa, qb = self._seed_same_title_ab_pair(broker, bot["id"])

                st, res = broker.req(
                    "POST",
                    "/api/executive-overview/decisions/incident:A/act",
                    {"action": "cancel", "confirm": True, "reason": "오탐", "idempotency_key": "ab-ci-a"},
                )
                self.assertEqual(st, 200, res)
                self.assertEqual(res["state"], "dismissed")
                self.assertIsNone(res["resolved_at"])
                self.assertEqual(sorted(res["closed_linked_ids"]), sorted(["org_case:incident:A", f"question:{qa}"]))

                s = self._read_ab_states(broker.db_path, qa, qb)
                self.assertEqual(s["inc_A"], ("dismissed", None))
                self.assertEqual(s["oc_A"][0], "cancelled")
                self.assertEqual(s["q_A"][0], "settled")
                # B MUST remain completely open!
                self.assertEqual(s["inc_B"], ("open", None))
                self.assertEqual(s["oc_B"][0], "person")
                self.assertEqual(s["q_B"][0], "open")
            finally:
                broker.close()

        # Subtest 3b: cancel on org_case:incident:A cancels A's case/question, leaves incident:A open & never touches B!
        with self.subTest("cancel_org_case_A_never_resolves_incident_A_or_touches_B"):
            broker = _BrokerInstance()
            broker.start()
            try:
                _, bot = broker.req("POST", "/api/peers", {"alias": "봇", "role": "bot", "kind": "peer"})
                qa, qb = self._seed_same_title_ab_pair(broker, bot["id"])

                st, res = broker.req(
                    "POST",
                    "/api/executive-overview/decisions/org_case:incident:A/act",
                    {"action": "cancel", "confirm": True, "reason": "불필요", "idempotency_key": "ab-coc-a"},
                )
                self.assertEqual(st, 200, res)
                self.assertEqual(res["state"], "cancelled")
                self.assertEqual(res["closed_linked_ids"], [f"question:{qa}"])

                s = self._read_ab_states(broker.db_path, qa, qb)
                self.assertEqual(s["oc_A"][0], "cancelled")
                self.assertEqual(s["q_A"][0], "settled")
                # Operational incident:A MUST NOT be marked resolved!
                self.assertEqual(s["inc_A"], ("open", None))
                # B MUST remain completely open!
                self.assertEqual(s["inc_B"], ("open", None))
                self.assertEqual(s["oc_B"][0], "person")
                self.assertEqual(s["q_B"][0], "open")
            finally:
                broker.close()

        # Subtest 4: defer leaves all open; answer on A's question settles ONLY org_case:incident:A (NEVER resolves incident:A!)
        with self.subTest("defer_and_answer_never_resolve_incident_or_touch_B"):
            broker = _BrokerInstance()
            broker.start()
            try:
                _, bot = broker.req("POST", "/api/peers", {"alias": "봇", "role": "bot", "kind": "peer"})
                qa, qb = self._seed_same_title_ab_pair(broker, bot["id"])

                # defer -> nothing closed!
                st_d, res_d = broker.req(
                    "POST",
                    f"/api/executive-overview/decisions/question:{qa}/act",
                    {"action": "defer", "confirm": True, "defer_hours": 6, "idempotency_key": "ab-def-a"},
                )
                self.assertEqual(st_d, 200, res_d)
                s_def = self._read_ab_states(broker.db_path, qa, qb)
                self.assertEqual(s_def["q_A"][0], "open")
                self.assertEqual(s_def["oc_A"][0], "person")
                self.assertEqual(s_def["inc_A"], ("open", None))
                self.assertEqual(s_def["q_B"][0], "open")
                self.assertEqual(s_def["oc_B"][0], "person")
                self.assertEqual(s_def["inc_B"], ("open", None))

                # answer on A's question -> settles ONLY org_case:incident:A as 'closed'; incident:A stays open; B stays open!
                st_a, res_a = broker.req(
                    "POST",
                    f"/api/executive-overview/decisions/question:{qa}/act",
                    {"action": "answer", "confirm": True, "selected_option": "진행", "idempotency_key": "ab-ans-a"},
                )
                self.assertEqual(st_a, 200, res_a)
                self.assertEqual(res_a["state"], "answered")
                self.assertEqual(res_a["closed_linked_ids"], ["org_case:incident:A"])

                s_ans = self._read_ab_states(broker.db_path, qa, qb)
                self.assertEqual(s_ans["q_A"][0], "answered")
                self.assertEqual(s_ans["oc_A"][0], "closed")
                self.assertEqual(s_ans["inc_A"], ("open", None))
                self.assertEqual(s_ans["q_B"][0], "open")
                self.assertEqual(s_ans["oc_B"][0], "person")
                self.assertEqual(s_ans["inc_B"], ("open", None))
            finally:
                broker.close()

        # Subtest 5: Legacy title-only match (non-'incident:' org_case key) -> advisory ONLY, NEVER collapsed or cross-mutated!
        with self.subTest("legacy_title_only_match_advisory_only_never_collapsed_or_mutated"):
            broker = _BrokerInstance()
            broker.start()
            try:
                _, bot = broker.req("POST", "/api/peers", {"alias": "봇", "role": "bot", "kind": "peer"})
                now_iso = "2027-01-01T10:30:00.000Z"
                conn = sqlite3.connect(broker.db_path)
                conn.execute(
                    """INSERT INTO hub_open_incidents (target_key, title, state, opened_at, opened_by, updated_at)
                       VALUES ('legacy-tk-1', '공유 장애 제목', 'open', ?, ?, ?)""",
                    (now_iso, bot["id"], now_iso),
                )
                conn.execute(
                    """INSERT INTO org_review_cases
                       (key, area, title, state, fingerprint, next_at, looked_at, opened_at,
                        cause, summary, done_when, bot_id, incident, decision)
                       VALUES ('room:legacy-room-1', 'ops', '레거시 제목 매칭 케이스', 'problem', 'fp-leg', '', '', ?,
                               '원인', '요약', '완료', ?, '공유 장애 제목', 0)""",
                    (now_iso, bot["id"]),
                )
                conn.commit()
                conn.close()

                st, lst = broker.req("GET", "/api/executive-overview/decisions?status=open&lane=ops&dedup=1&limit=50")
                self.assertEqual(st, 200, lst)
                self.assertEqual(lst["duplicates_collapsed"], 0)
                self.assertEqual(lst["canonical_ops_total"], 2)
                by_id = {x["id"]: x for x in lst["items"]}
                self.assertIn("incident:legacy-tk-1", by_id)
                self.assertIn("org_case:room:legacy-room-1", by_id)
                self.assertEqual(by_id["incident:legacy-tk-1"]["linked_ids"], [])
                self.assertEqual(by_id["incident:legacy-tk-1"]["advisory_related_ids"], ["org_case:room:legacy-room-1"])
                self.assertEqual(by_id["org_case:room:legacy-room-1"]["linked_ids"], [])
                self.assertEqual(by_id["org_case:room:legacy-room-1"]["advisory_related_ids"], ["incident:legacy-tk-1"])

                # Resolving the incident MUST NOT close the title-only org_case!
                st_r, res_r = broker.req(
                    "POST",
                    "/api/executive-overview/decisions/incident:legacy-tk-1/act",
                    {"action": "resolve_incident", "confirm": True, "reason": "해소", "idempotency_key": "leg-res-1"},
                )
                self.assertEqual(st_r, 200, res_r)
                self.assertEqual(res_r["closed_linked_ids"], [])
                conn = sqlite3.connect(broker.db_path)
                self.assertEqual(
                    conn.execute("SELECT state FROM org_review_cases WHERE key = 'room:legacy-room-1'").fetchone()[0],
                    "problem",
                )
                conn.close()
            finally:
                broker.close()


if __name__ == "__main__":
    unittest.main()
