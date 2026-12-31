"""Issue #500: Full-Width CEO Decision Workspace & SSOT Decision Context APIs.

Synthetic-DB integration + real headless Chrome UI regression tests verifying:
1. Full `person_questions` context (`situation`, `raised`, `options_json`,
   `recommend`, `reason`, `due_at`, `source`, `key`, `created_at`, linked
   task/ledger/approval) is preserved end-to-end instead of 1-line stub truncation.
2. Identical-title multiple questions remain individually addressable and flagged.
3. Shared-briefing `shown_message_id` inside a room with deeper newer messages
   resolves exact `room_id + message_id + question_id` + surrounding context.
4. Questions with no exact anchor return honest `source_anchor.status="none"`
   and NEVER hardcode a fallback jump to latest `direct:<bot>` DM (even when
   the bot has 20+ newer DM messages).
5. Missing options NEVER fabricate fake choices; surfaces `missing_fields` +
   honest `'미확인'` cost/impact + confirmation-gated `request_clarification`.
6. Already-answered and due-date-expired items are read-only (`409` on act).
7. Security & concurrency fences: peer tokens get `403`, reading list/detail
   mutates ZERO DB rows, `confirm: true` is required, `idempotency_key` blocks
   duplicates, and stale `expected_revision` / race returns `409`.
8. Real headless Chrome test clicks through full-width `#detail/decisions` ->
   4-section detail -> inline confirmation -> SSOT answer persistence.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import signal
import socket
import sqlite3
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _find_chrome() -> str | None:
    for candidate in (
        os.environ.get("CHROME_BIN"),
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    ):
        if candidate and os.path.exists(candidate):
            return candidate
    return None


class Issue500CeoDecisionWorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tmp.name) / "peers.db"
        cls.port = _free_port()
        cls.hub_token = secrets.token_hex(24)
        env = os.environ.copy()
        env.pop("CLAUDE_PEERS_ALLOW_INSECURE_PUBLIC", None)
        env.update({
            "CLAUDE_PEERS_HOST": "127.0.0.1",
            "CLAUDE_PEERS_PORT": str(cls.port),
            "CLAUDE_PEERS_DB": str(cls.db_path),
            "CLAUDE_PEERS_HUB_TOKEN": cls.hub_token,
        })
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.time() + 15.0
        while time.time() < deadline:
            if cls.proc.poll() is not None:
                raise RuntimeError(f"broker exited early: {cls.proc.stderr.read() if cls.proc.stderr else ''}")
            try:
                st, _ = cls.req("GET", "/health", auth=None)
                if st == 200:
                    break
            except Exception:
                time.sleep(0.05)
        else:
            cls.proc.terminate()
            raise RuntimeError("broker startup timeout")

        # Seed synthetic peers
        _, human = cls.req("POST", "/api/peers", {"alias": "Synthetic-CEO", "role": "human", "kind": "peer"})
        _, hunter = cls.req("POST", "/api/peers", {"alias": "헌터", "role": "bot", "kind": "peer"})
        _, peer_tok = cls.req("POST", f"/api/peers/{hunter['id']}/tokens", {"label": "bot-test"})
        cls.human_id = human["id"]
        cls.hunter_id = hunter["id"]
        cls.hunter_token = peer_tok["token"]

        cls._seed_synthetic_db()

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.proc.poll() is None:
            cls.proc.send_signal(signal.SIGTERM)
            try:
                cls.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
        if cls.proc.stderr:
            cls.proc.stderr.close()
        cls.tmp.cleanup()

    @classmethod
    def req(
        cls,
        method: str,
        path: str,
        body: dict | None = None,
        auth: str | None = "HUB",
    ) -> tuple[int, dict]:
        headers: dict[str, str] = {}
        if auth == "HUB":
            headers["Authorization"] = f"Bearer {cls.hub_token}"
        elif auth:
            headers["Authorization"] = f"Bearer {auth}"
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(f"{cls.base}{path}", data=data, headers=headers, method=method)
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

    @classmethod
    def _seed_synthetic_db(cls) -> None:
        # 1) Create a briefing message + 25 deeper newer messages in direct:hunter (Neo4j topic)
        st, b_prev = cls.req(
            "POST",
            "/api/messages",
            {"from_id": cls.hunter_id, "to_id": cls.human_id, "room_id": "direct:hubbot", "text": "브리핑 직전 안내", "auto_task": False},
        )
        assert st == 201
        st, briefing_msg = cls.req(
            "POST",
            "/api/messages",
            {"from_id": cls.hunter_id, "to_id": cls.human_id, "room_id": "direct:hubbot", "text": "[아침 브리핑] 1) 공동 브리핑 안건 A  2) 공동 브리핑 안건 B", "auto_task": False},
        )
        assert st == 201
        cls.briefing_msg_id = briefing_msg["id"]
        cls.req(
            "POST",
            "/api/messages",
            {"from_id": cls.human_id, "to_id": cls.hunter_id, "room_id": "direct:hubbot", "text": "브리핑 직후 후속 메시지", "auto_task": False},
        )
        # 20 newer unrelated Neo4j messages in direct:hunter
        for i in range(20):
            cls.req(
                "POST",
                "/api/messages",
                {"from_id": cls.hunter_id, "to_id": cls.human_id, "room_id": f"direct:{cls.hunter_id}", "text": f"Neo4j 크레딧 후속 대화 #{i+1}", "auto_task": False},
            )

        # 2) Official approval card
        st, ap = cls.req(
            "POST",
            "/api/approvals",
            {
                "requester_id": cls.hunter_id,
                "title": "공식 승인 테스트 카드",
                "summary": "승인 카드 공식 흐름 재사용 검증용 요약입니다.",
                "options": ["승인", "거절"],
            },
        )
        assert st == 201, ap
        cls.approval_id = ap["approval"]["id"]

        # 3) Direct SQLite synthetic person_questions & org_review_cases
        conn = sqlite3.connect(cls.db_path)
        now_iso = "2026-12-31T05:00:00.000Z"
        future_due = "2027-01-03T09:00:00.000Z"
        past_due = "2026-12-20T09:00:00.000Z"

        # Q1: Exact CEO 4YFN reproduction — full situation/raised/3 options, NO shown_message_id (no anchor!)
        cur = conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, task_id, state, title, question, situation, raised,
                options_json, recommend, reason, due_at, created_at)
               VALUES ('default', 'queue:4yfn-1', 'queue', ?, NULL, 'open',
                       '4YFN 연계 IR 참여기업 신청 여부',
                       '4YFN 연계 IR 참여기업 신청을 진행할까요?',
                       '새로 찾은 IR 참가 후보인데 신청 여부가 아직 정해지지 않았습니다. 마감이 1월 3일 18:00이라 답이 없으면 이번 신청 기회를 놓치게 됩니다.',
                       '헌터: 2027-01-03 18:00 4YFN 연계 IR 참여기업 신청 마감 — 대표 결정 필요.',
                       ?, '신청 — 일정에 올리고 신청 준비 진행', '유럽 IR 네트워크 확보 효과가 큽니다.', ?, ?)""",
            (
                cls.hunter_id,
                json.dumps(["신청 — 일정에 올리고 신청 준비 진행", "미신청 — 후보에서 제외", "일정에만 등록 — 마감 전에 다시 결정"], ensure_ascii=False),
                future_due,
                now_iso,
            ),
        )
        cls.q_4yfn_id = cur.lastrowid

        # Q2: Same title as Q1 (identical-title multiple questions test!)
        cur = conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, task_id, state, title, question, situation, raised,
                options_json, recommend, reason, due_at, created_at)
               VALUES ('default', 'queue:4yfn-2', 'queue', ?, NULL, 'open',
                       '4YFN 연계 IR 참여기업 신청 여부',
                       '2차 모집 트랙도 함께 신청할까요?',
                       '별도 트랙으로 접수된 동일 제목 안건입니다.',
                       '헌터: 동일 제목 2차 트랙 확인 필요.',
                       '[]', '', '', ?, ?)""",
            (cls.hunter_id, future_due, now_iso),
        )
        cls.q_dup_title_id = cur.lastrowid

        # Q3 & Q4: Shared briefing shown_message_id (2 questions pointing to the SAME briefing message!)
        cur = conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, task_id, state, title, question, situation, raised,
                options_json, recommend, reason, due_at, shown_message_id, shown_count, created_at)
               VALUES ('default', 'queue:shared-a', 'queue', ?, NULL, 'open',
                       '공동 브리핑 안건 A', '안건 A를 승인할까요?',
                       '아침 브리핑에 함께 실린 첫 번째 안건입니다.', '원문 A',
                       ?, '', '', ?, ?, 1, ?)""",
            (cls.hunter_id, json.dumps(["진행", "중단"], ensure_ascii=False), future_due, cls.briefing_msg_id, now_iso),
        )
        cls.q_shared_a_id = cur.lastrowid

        cur = conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, task_id, state, title, question, situation, raised,
                options_json, recommend, reason, due_at, shown_message_id, shown_count, created_at)
               VALUES ('default', 'queue:shared-b', 'queue', ?, NULL, 'open',
                       '공동 브리핑 안건 B', '안건 B를 진행할까요?',
                       '아침 브리핑에 함께 실린 두 번째 안건입니다.', '원문 B',
                       ?, '', '', ?, ?, 1, ?)""",
            (cls.hunter_id, json.dumps(["예", "아니오"], ensure_ascii=False), future_due, cls.briefing_msg_id, now_iso),
        )
        cls.q_shared_b_id = cur.lastrowid

        # Q5: Expired question (due_at in the past)
        cur = conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, task_id, state, title, question, situation, raised,
                options_json, due_at, created_at)
               VALUES ('default', 'queue:expired-1', 'queue', ?, NULL, 'open',
                       '마감 지난 지원사업 여부', '이미 지난 기한입니다.',
                       '기한 만료 테스트 안건.', '원문 만료', '["신청","포기"]', ?, ?)""",
            (cls.hunter_id, past_due, now_iso),
        )
        cls.q_expired_id = cur.lastrowid

        # Q6: Already answered question
        cur = conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, task_id, state, title, question, situation, raised,
                options_json, outcome, closed_at, created_at)
               VALUES ('default', 'queue:answered-1', 'queue', ?, NULL, 'answered',
                       '이미 답변 완료된 안건', '진행할까요?',
                       '이미 답변된 상태입니다.', '원문 완료', '["진행","보류"]',
                       '진행', '2026-12-30T10:00:00.000Z', ?)""",
            (cls.hunter_id, now_iso),
        )
        cls.q_answered_id = cur.lastrowid

        # Q7 + org_case cross-duplicate
        conn.execute(
            """INSERT INTO org_review_cases
               (key, area, title, state, fingerprint, next_at, looked_at, opened_at, cause, summary, done_when, bot_id, decision)
               VALUES ('request:999', 'ops', '교차 중복 테스트 케이스', 'person', 'fp1', '', '', ?, '원인 설명', '요약 설명', '완료 조건', ?, 1)""",
            (now_iso, cls.hunter_id),
        )
        cur = conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, task_id, state, title, question, situation, raised,
                options_json, created_at)
               VALUES ('default', 'queue:org-review:case:request:999', 'queue', ?, NULL, 'open',
                       '교차 중복 테스트 질문', '이 케이스를 진행할까요?',
                       'org_review_cases에서 유입된 교차 중복 질문입니다.', '원문 중복', '[]', ?)""",
            (cls.hunter_id, now_iso),
        )
        cls.q_cross_dup_id = cur.lastrowid
        conn.commit()
        conn.close()

    def test_01_read_only_list_detail_anchors_and_zero_mutation(self) -> None:
        conn = sqlite3.connect(self.db_path)
        before_pq = conn.execute("SELECT id, state, outcome, closed_at, next_at FROM person_questions ORDER BY id").fetchall()
        before_msg_cnt = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        conn.close()

        # 1) List endpoint returns exact SSOT totals, kind breakdown, and flags
        st, lst = self.req("GET", "/api/executive-overview/decisions?status=open&limit=50")
        self.assertEqual(st, 200, lst)
        self.assertEqual(lst["counts_by_kind"]["approval"], 1)
        self.assertEqual(lst["counts_by_kind"]["person_question"], 6)
        self.assertEqual(lst["counts_by_kind"]["org_case"], 1)
        self.assertEqual(lst["total"], 8)
        self.assertGreaterEqual(lst["flags_summary"]["expired"], 1)
        self.assertGreaterEqual(lst["flags_summary"]["cross_duplicate"], 1)
        self.assertGreaterEqual(lst["flags_summary"]["duplicate_title"], 2)

        # Collapsing duplicates reduces filtered_total cleanly without mutating raw total
        st_d, lst_d = self.req("GET", "/api/executive-overview/decisions?status=open&dedup=1&limit=50")
        self.assertEqual(st_d, 200)
        self.assertEqual(lst_d["total"], 8)
        self.assertEqual(lst_d["filtered_total"], 7)

        # 2) Identical-title questions are both listed and cross-flagged
        q1_row = next(i for i in lst["items"] if i["id"] == f"question:{self.q_4yfn_id}")
        q2_row = next(i for i in lst["items"] if i["id"] == f"question:{self.q_dup_title_id}")
        self.assertIn(f"question:{self.q_dup_title_id}", q1_row["duplicate_title_ids"])
        self.assertIn(f"question:{self.q_4yfn_id}", q2_row["duplicate_title_ids"])

        # 3) Q1 (4YFN): full situation/raised/options/recommend preserved; NO fake direct:hunter anchor!
        st1, d1 = self.req("GET", f"/api/executive-overview/decisions/question:{self.q_4yfn_id}")
        self.assertEqual(st1, 200, d1)
        self.assertIn("1월 3일 18:00", d1["what_and_why"]["situation"])
        self.assertIn("헌터:", d1["what_and_why"]["raised"])
        self.assertEqual(len(d1["options_and_recommendation"]["options"]), 3)
        self.assertIn("신청", d1["options_and_recommendation"]["recommend"])
        self.assertEqual(d1["source_anchor"]["status"], "none")
        self.assertIsNone(d1["source_anchor"]["room_id"])
        self.assertIsNone(d1["source_anchor"]["message_id"])
        # Cost/impact is honestly marked unconfirmed
        unconfirmed = [f for f in d1["facts_and_impact"]["facts"] if not f["confirmed"]]
        self.assertTrue(any("미확인" in f["value"] for f in unconfirmed))

        # 4) Q2 (missing options): ZERO fabricated options, missing_fields lists 선택지
        st2, d2 = self.req("GET", f"/api/executive-overview/decisions/question:{self.q_dup_title_id}")
        self.assertEqual(st2, 200, d2)
        self.assertEqual(d2["options_and_recommendation"]["options"], [])
        self.assertTrue(d2["options_and_recommendation"]["needs_clarification"])
        self.assertIn("선택지", d2["options_and_recommendation"]["missing_fields"])

        # 5) Q3 (shared briefing): exact message_id + shared_briefing=True + question_id preserved + surrounding msgs
        st3, d3 = self.req("GET", f"/api/executive-overview/decisions/question:{self.q_shared_a_id}")
        self.assertEqual(st3, 200, d3)
        anc = d3["source_anchor"]
        self.assertEqual(anc["status"], "exact_message")
        self.assertEqual(anc["room_id"], f"direct:{self.hunter_id}")
        self.assertEqual(anc["message_id"], self.briefing_msg_id)
        self.assertTrue(anc["shared_briefing"])
        self.assertEqual(anc["question_id"], self.q_shared_a_id)
        self.assertEqual(anc["shared_question_ids"], [self.q_shared_a_id, self.q_shared_b_id])
        self.assertTrue(any(m["is_anchor"] and m["id"] == self.briefing_msg_id for m in anc["context_messages"]))
        self.assertGreaterEqual(len(anc["context_messages"]), 3)

        # 6) Executive overview summary itself now includes situation/options and no direct:hunter fallback
        st_ov, ov = self.req("GET", "/api/executive-overview?window=7d")
        self.assertEqual(st_ov, 200)
        ov_q1 = next(x for x in ov["decisions"] if x["id"] == f"question:{self.q_4yfn_id}")
        self.assertIn("1월 3일 18:00", ov_q1["detail"])
        self.assertEqual(len(ov_q1["options"]), 3)
        self.assertNotEqual(ov_q1["action_target"], f"direct:{self.hunter_id}")

        # 7) Zero DB mutation invariant across all read calls
        conn = sqlite3.connect(self.db_path)
        after_pq = conn.execute("SELECT id, state, outcome, closed_at, next_at FROM person_questions ORDER BY id").fetchall()
        after_msg_cnt = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        conn.close()
        self.assertEqual(before_pq, after_pq)
        self.assertEqual(before_msg_cnt, after_msg_cnt)

    def test_02_permissions_expired_answered_approval_boundary_and_race_fences(self) -> None:
        # 1) Peer token CANNOT list, inspect, or act on CEO decisions (403)
        for method, path, body in [
            ("GET", "/api/executive-overview/decisions", None),
            ("GET", f"/api/executive-overview/decisions/question:{self.q_4yfn_id}", None),
            ("POST", f"/api/executive-overview/decisions/question:{self.q_4yfn_id}/act", {"action": "answer", "confirm": True, "answer_text": "hack"}),
        ]:
            st, _ = self.req(method, path, body, auth=self.hunter_token)
            self.assertEqual(st, 403, f"expected 403 for peer token on {method} {path}")

        # 2) Missing confirm: true -> 400
        st_nc, nc = self.req(
            "POST",
            f"/api/executive-overview/decisions/question:{self.q_shared_b_id}/act",
            {"action": "answer", "selected_option": "예"},
        )
        self.assertEqual(st_nc, 400, nc)
        self.assertEqual(nc.get("error"), "confirmation_required")

        # 3) Expired question -> read-only & 409 decision_expired
        _, d_exp = self.req("GET", f"/api/executive-overview/decisions/question:{self.q_expired_id}")
        self.assertFalse(d_exp["fence"]["can_decide"])
        st_exp, exp_res = self.req(
            "POST",
            f"/api/executive-overview/decisions/question:{self.q_expired_id}/act",
            {"action": "answer", "confirm": True, "selected_option": "신청"},
        )
        self.assertEqual(st_exp, 409, exp_res)
        self.assertEqual(exp_res.get("error"), "decision_expired")

        # 4) Already answered question -> read-only & 409 decision_already_closed
        _, d_ans = self.req("GET", f"/api/executive-overview/decisions/question:{self.q_answered_id}")
        self.assertFalse(d_ans["fence"]["can_decide"])
        st_ans, ans_res = self.req(
            "POST",
            f"/api/executive-overview/decisions/question:{self.q_answered_id}/act",
            {"action": "answer", "confirm": True, "selected_option": "보류"},
        )
        self.assertEqual(st_ans, 409, ans_res)
        self.assertEqual(ans_res.get("error"), "decision_already_closed")

        # 5) Approval boundary: direct /act rejects and directs to official /api/approvals/:id/decide
        _, d_ap = self.req("GET", f"/api/executive-overview/decisions/approval:{self.approval_id}")
        self.assertEqual(d_ap["fence"]["official_approval_endpoint"], f"/api/approvals/{self.approval_id}/decide")
        st_ap, ap_res = self.req(
            "POST",
            f"/api/executive-overview/decisions/approval:{self.approval_id}/act",
            {"action": "answer", "confirm": True, "selected_option": "승인"},
        )
        self.assertEqual(st_ap, 400, ap_res)
        self.assertEqual(ap_res.get("error"), "unsupported_action_for_kind")

        # 6) Clarification request sends 1 message without closing question, idempotent on retry
        conn = sqlite3.connect(self.db_path)
        msgs_before = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        conn.close()
        idem_c = "clarify-q2-once"
        st_c1, c1 = self.req(
            "POST",
            f"/api/executive-overview/decisions/question:{self.q_dup_title_id}/act",
            {"action": "request_clarification", "confirm": True, "idempotency_key": idem_c},
        )
        self.assertEqual(st_c1, 200, c1)
        self.assertFalse(c1["duplicate"])
        st_c2, c2 = self.req(
            "POST",
            f"/api/executive-overview/decisions/question:{self.q_dup_title_id}/act",
            {"action": "request_clarification", "confirm": True, "idempotency_key": idem_c},
        )
        self.assertEqual(st_c2, 200, c2)
        self.assertTrue(c2["duplicate"])
        conn = sqlite3.connect(self.db_path)
        msgs_after = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        q2_state = conn.execute("SELECT state FROM person_questions WHERE id = ?", (self.q_dup_title_id,)).fetchone()[0]
        conn.close()
        self.assertEqual(msgs_after, msgs_before + 1)
        self.assertEqual(q2_state, "open")

        # 7) Stale revision CAS -> 409, valid answer -> 200 + idempotent retry + race 409
        _, d_sb = self.req("GET", f"/api/executive-overview/decisions/question:{self.q_shared_b_id}")
        rev = d_sb["fence"]["revision_token"]
        st_stale, stale = self.req(
            "POST",
            f"/api/executive-overview/decisions/question:{self.q_shared_b_id}/act",
            {"action": "answer", "confirm": True, "selected_option": "예", "expected_revision": "deadbeef00000000"},
        )
        self.assertEqual(st_stale, 409, stale)
        self.assertEqual(stale.get("error"), "decision_state_conflict")

        idem_a = "answer-shared-b-1"
        st_ok, ok_res = self.req(
            "POST",
            f"/api/executive-overview/decisions/question:{self.q_shared_b_id}/act",
            {
                "action": "answer",
                "confirm": True,
                "selected_option": "예",
                "expected_state": "open",
                "expected_revision": rev,
                "idempotency_key": idem_a,
            },
        )
        self.assertEqual(st_ok, 200, ok_res)
        self.assertEqual(ok_res["state"], "answered")
        self.assertEqual(ok_res["outcome"], "예")

        # Same idempotency_key returns 200 duplicate=True
        st_dup, dup_res = self.req(
            "POST",
            f"/api/executive-overview/decisions/question:{self.q_shared_b_id}/act",
            {"action": "answer", "confirm": True, "selected_option": "예", "expected_revision": rev, "idempotency_key": idem_a},
        )
        self.assertEqual(st_dup, 200, dup_res)
        self.assertTrue(dup_res["duplicate"])

        # Different idempotency_key on already-answered question -> 409
        st_race, race_res = self.req(
            "POST",
            f"/api/executive-overview/decisions/question:{self.q_shared_b_id}/act",
            {"action": "answer", "confirm": True, "selected_option": "아니오", "idempotency_key": "answer-shared-b-2"},
        )
        self.assertEqual(st_race, 409, race_res)

    def test_03_real_chrome_full_width_decision_workspace_e2e(self) -> None:
        chrome = _find_chrome()
        if not chrome:
            self.skipTest("Chrome/Chromium not installed")

        script = f"""
const base = {json.dumps(self.base)};
const token = {json.dumps(self.hub_token)};
const q4yfnId = "question:{self.q_4yfn_id}";
const qSharedId = "question:{self.q_shared_a_id}";
const out = {{}};

async function waitFor(fn, timeoutMs = 8000) {{
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {{
    const val = fn();
    if (val) return val;
    await new Promise(r => setTimeout(r, 50));
  }}
  throw new Error("timeout waiting for condition");
}}

const res = await fetch(base + "/api/auth/session", {{
  method: "POST",
  headers: {{ Authorization: "Bearer " + token, "Content-Type": "application/json" }},
  body: "{{}}",
  credentials: "include",
}});
if (!res.ok) throw new Error("session mint failed: " + res.status);

window.openExecDecisionList({{}});
await waitFor(() => document.querySelector('[data-decision-id="' + q4yfnId + '"]'));
out.listRows = document.querySelectorAll('.exec-dec-table tbody tr').length;
out.listHasSituation = document.querySelector('[data-decision-id="' + q4yfnId + '"]').textContent.includes('1월 3일 18:00');
out.detailSpaceVisible = !document.getElementById('execDetailSpace').hidden;

// Open 4YFN detail (read-only)
document.querySelector('[data-decision-id="' + q4yfnId + '"] .exec-dec-title-link').click();
await waitFor(() => document.querySelector('[data-dec-section="options_and_actions"] .exec-dec-opt-btn'));
out.sections = Array.from(document.querySelectorAll('[data-dec-section]')).map(el => el.dataset.decSection);
out.optCount = document.querySelectorAll('.exec-dec-opt-btn').length;
out.hasUnconfirmedFact = document.querySelector('[data-dec-section="facts_and_impact"]').textContent.includes('미확인');
out.noAnchorText = document.querySelector('[data-dec-section="source_anchor"]').textContent;
out.hasFakeOpenRoomBtn = out.noAnchorText.includes('원본 대화방 열기');

// Open shared-briefing question detail and verify exact anchor + surrounding context
window.openExecDecisionDetail(qSharedId);
await waitFor(() => document.querySelector('.exec-dec-ctx-item.is-anchor'));
out.sharedCtxCount = document.querySelectorAll('.exec-dec-ctx-item').length;
out.sharedBadge = document.querySelector('[data-dec-section="source_anchor"]').textContent.includes('공유 브리핑');

// Back to 4YFN -> select option -> confirm inline -> submit -> verify answered state
window.openExecDecisionDetail(q4yfnId);
await waitFor(() => document.querySelector('.exec-dec-opt-btn'));
document.querySelectorAll('.exec-dec-opt-btn')[0].click();
document.querySelector('[data-dec-section="options_and_actions"] .exec-cta-btn').click();
await waitFor(() => document.querySelector('[data-dec-confirm-submit="1"]'));
document.querySelector('[data-dec-confirm-submit="1"]').click();
await waitFor(() => document.querySelector('.exec-dec-banner.is-ok') || (window.execDecisionState.detailData && window.execDecisionState.detailData.fence.state === 'answered'));
out.finalState = window.execDecisionState.detailData.fence.state;
out.finalOutcome = window.execDecisionState.detailData.fence.outcome;
out.overflowX = document.documentElement.scrollWidth - window.innerWidth;
return out;
"""
        # Run via Chrome DevTools Protocol (no Playwright dependency)
        cdp_port = _free_port()
        profile_dir = tempfile.mkdtemp(prefix="chrome-500-")
        cproc = subprocess.Popen(
            [
                chrome,
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                f"--remote-debugging-port={cdp_port}",
                f"--user-data-dir={profile_dir}",
                "--window-size=1440,900",
                f"{self.base}/dashboard",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            ws_url = None
            deadline = time.time() + 15.0
            while time.time() < deadline:
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json", timeout=2) as r:
                        targets = json.loads(r.read().decode("utf-8"))
                    page = next((t for t in targets if t.get("type") == "page" and "webSocketDebuggerUrl" in t), None)
                    if page:
                        ws_url = page["webSocketDebuggerUrl"]
                        break
                except Exception:
                    time.sleep(0.1)
            self.assertIsNotNone(ws_url, "Chrome CDP target unavailable")

            # Use bun's built-in WebSocket client to run the async script over CDP.
            runner = """
const [wsUrl, expr] = process.argv.slice(1);
const ws = new WebSocket(wsUrl);
let seq = 1;
const pending = new Map();
const send = (method, params = {}) => new Promise((resolve, reject) => {
  const id = seq++;
  pending.set(id, { resolve, reject });
  ws.send(JSON.stringify({ id, method, params }));
});
ws.onmessage = (ev) => {
  const msg = JSON.parse(String(ev.data));
  if (msg.id && pending.has(msg.id)) {
    const p = pending.get(msg.id);
    pending.delete(msg.id);
    if (msg.error) p.reject(new Error(JSON.stringify(msg.error)));
    else p.resolve(msg.result);
  }
};
ws.onopen = async () => {
  try {
    await send("Runtime.enable");
    for (let i = 0; i < 60; i++) {
      const r = await send("Runtime.evaluate", { expression: "typeof window.openExecDecisionList === 'function'", returnByValue: true });
      if (r.result && r.result.value === true) break;
      await new Promise(res => setTimeout(res, 100));
    }
    const r = await send("Runtime.evaluate", {
      expression: "(async () => {" + expr + "})()",
      awaitPromise: true,
      returnByValue: true,
    });
    if (r.exceptionDetails) {
      console.error(JSON.stringify(r.exceptionDetails));
      process.exit(2);
    }
    console.log(JSON.stringify(r.result.value));
    ws.close();
    process.exit(0);
  } catch (err) {
    console.error(String(err));
    process.exit(3);
  }
};
ws.onerror = (e) => { console.error("ws error", e); process.exit(4); };
"""
            res = subprocess.run(
                ["bun", "-e", runner, ws_url, script],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(res.returncode, 0, f"Chrome CDP failed:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}")
            data = json.loads(res.stdout.strip())
            self.assertGreaterEqual(data["listRows"], 6)
            self.assertTrue(data["listHasSituation"])
            self.assertTrue(data["detailSpaceVisible"])
            self.assertEqual(data["sections"], ["what_and_why", "facts_and_impact", "options_and_actions", "source_anchor"])
            self.assertEqual(data["optCount"], 3)
            self.assertTrue(data["hasUnconfirmedFact"])
            self.assertIn("연결 근거가 없습니다", data["noAnchorText"])
            self.assertFalse(data["hasFakeOpenRoomBtn"])
            self.assertGreaterEqual(data["sharedCtxCount"], 3)
            self.assertTrue(data["sharedBadge"])
            self.assertEqual(data["finalState"], "answered")
            self.assertIn("신청", data["finalOutcome"])
            self.assertLessEqual(data["overflowX"], 0)
        finally:
            if cproc.poll() is None:
                cproc.terminate()
                try:
                    cproc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    cproc.kill()
            shutil.rmtree(profile_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
