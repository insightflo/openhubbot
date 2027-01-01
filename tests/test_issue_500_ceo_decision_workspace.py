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

        # 2) Official approval cards (before opening direct SQLite write tx)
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

        st_oc, own_ap = cls.req(
            "POST",
            "/api/approvals",
            {
                "requester_id": cls.hunter_id,
                "title": "취소 연동 승인 카드",
                "summary": "질문 취소 시 함께 취소되어야 하는 own_card입니다.",
                "options": ["승인", "거절"],
            },
        )
        assert st_oc == 201, own_ap
        cls.own_card_approval_id = own_ap["approval"]["id"]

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

        # Q7 + org_case cross-duplicate (decision=1 -> CEO lane)
        conn.execute(
            """INSERT INTO org_review_cases
               (key, area, title, state, fingerprint, next_at, looked_at, opened_at, cause, summary, done_when, bot_id, decision)
               VALUES ('request:999', 'ops', '교차 중복 테스트 케이스', 'person', 'fp1', '', '', ?, '원인 설명', '요약 설명', '완료 조건', ?, 1)""",
            (now_iso, cls.hunter_id),
        )
        # Ops-lane org_case (decision=0 -> ops_issue lane) & open incident (ops_issue lane)
        conn.execute(
            """INSERT INTO org_review_cases
               (key, area, title, state, fingerprint, next_at, looked_at, opened_at, cause, summary, done_when, bot_id, decision)
               VALUES ('ops:auto-bot-1', 'ops', '담당 봇 자동 처리 운영 이슈', 'problem', 'fp2', '', '', ?, '자동 복구 대상', '운영 이슈 요약', '복구 확인', ?, 0)""",
            (now_iso, cls.hunter_id),
        )
        conn.execute(
            """INSERT INTO hub_open_incidents
               (target_key, title, state, opened_at, opened_by, updated_at)
               VALUES ('inc:test-1', '테스트 운영 장애', 'open', ?, ?, ?)""",
            (now_iso, cls.hunter_id, now_iso),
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

        # Q8: Question with explicit source_room_id + source_message_id (no shown_message_id) for forward-looking anchor
        cur = conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, task_id, state, title, question, situation, raised,
                options_json, source_room_id, source_message_id, created_at)
               VALUES ('default', 'queue:src-anchor-1', 'queue', ?, NULL, 'open',
                       '원본 메시지 앵커 저장 검증', '진행할까요?',
                       'source_room_id와 source_message_id가 기록된 신규 질문입니다.', '원문 앵커',
                       '["진행","중단"]', 'direct:hubbot', ?, ?)""",
            (cls.hunter_id, cls.briefing_msg_id, now_iso),
        )
        cls.q_source_anchor_id = cur.lastrowid

        # Q9: Dedicated question with own_card=1 linked approval for Flow A cancel test
        cur = conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, task_id, state, title, question, situation, raised,
                options_json, approval_id, own_card, created_at)
               VALUES ('default', 'queue:cancel-test-1', 'queue', ?, NULL, 'open',
                       '불필요 철회 테스트 안건', '이 작업을 진행할까요?',
                       '이미 사정이 바뀌어 취소(불필요·철회)할 안건입니다.', '원문 철회',
                       '["진행","보류"]', ?, 1, ?)""",
            (cls.hunter_id, cls.own_card_approval_id, now_iso),
        )
        cls.q_cancel_id = cur.lastrowid

        # Q10: Dedicated question for Flow B re-briefing + dedup + reply + close lifecycle
        cur = conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, task_id, state, title, question, situation, raised,
                options_json, recommend, reason, created_at)
               VALUES ('default', 'queue:rebrief-test-1', 'queue', ?, NULL, 'open',
                       '재브리핑 흐름 검증 안건', '최신 상황 확인 후 결정할까요?',
                       '대화방 재브리핑 후 다시 닫는 전체 흐름 검증용입니다.', '원문 재브리핑',
                       '["진행","중단"]', '진행', '근거 확인 필요', ?)""",
            (cls.hunter_id, now_iso),
        )
        cls.q_rebrief_id = cur.lastrowid

        # Q11: Dedicated question for UI Chrome Flow A cancel test
        cur = conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, task_id, state, title, question, situation, raised,
                options_json, created_at)
               VALUES ('default', 'queue:ui-cancel-1', 'queue', ?, NULL, 'open',
                       'UI 취소 버튼 테스트 안건', '필요 없는 안건인가요?',
                       '브라우저 E2E 취소 버튼 검증용 안건입니다.', '원문 UI 취소',
                       '["진행","중단"]', ?)""",
            (cls.hunter_id, now_iso),
        )
        cls.q_ui_cancel_id = cur.lastrowid

        # Q12: Non-application general topic for generalized re-brief + Room-UI -> Home convergence E2E
        cur = conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, task_id, state, title, question, situation, raised,
                options_json, recommend, reason, created_at)
               VALUES ('default', 'queue:room-conv-1', 'queue', ?, NULL, 'open',
                       '서버 백업 주기 변경 여부', '야간 백업을 매일에서 6시간 단위로 늘릴까요?',
                       '디스크 사용량과 복구 목표 시간(RPO) 조정이 필요한 일반 운영 안건입니다.', '원문 백업',
                       '["6시간 단위 적용","현행 유지"]', '6시간 단위 적용', '장애 복구 시점 단축', ?)""",
            (cls.hunter_id, now_iso),
        )
        cls.q_room_conv_id = cur.lastrowid

        # Q13: Linked-room question for Home-Workspace -> Close -> Open-Room read-only convergence E2E
        cur = conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, task_id, state, title, question, situation, raised,
                options_json, source_room_id, created_at)
               VALUES ('default', 'queue:home-to-room-1', 'queue', ?, NULL, 'open',
                       '모니터링 알림 임계치 조정', 'CPU 경보 기준을 85%로 조정할까요?',
                       '홈에서 닫은 뒤 대화방 진입 시 종료(읽기 전용) 표시 검증용 안건입니다.', '원문 임계치',
                       '["85% 적용","유지"]', 'direct:hubbot', ?)""",
            (cls.hunter_id, now_iso),
        )
        cls.q_home_to_room_id = cur.lastrowid

        conn.commit()
        conn.close()

    def test_01_read_only_list_detail_anchors_and_zero_mutation(self) -> None:
        conn = sqlite3.connect(self.db_path)
        before_pq = conn.execute("SELECT id, state, outcome, closed_at, next_at FROM person_questions ORDER BY id").fetchall()
        before_msg_cnt = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        conn.close()

        # 1) List endpoint returns exact SSOT totals, CEO vs Ops lane separation, and flags
        st, lst = self.req("GET", "/api/executive-overview/decisions?status=open&limit=50")
        self.assertEqual(st, 200, lst)
        self.assertEqual(lst["counts_by_kind"]["approval"], 2)
        self.assertEqual(lst["counts_by_kind"]["person_question"], 12)
        self.assertEqual(lst["counts_by_kind"]["org_case"], 2)
        self.assertEqual(lst["counts_by_kind"]["incident"], 1)
        self.assertEqual(lst["total"], 17)
        self.assertTrue(lst.get("snapshot_at_iso"))
        # Exact CEO vs Ops lane split at identical snapshot timestamp:
        # CEO lane = 2 approvals + 12 person_questions + 1 org_case(decision=1) = 15
        # Ops lane = 1 org_case(decision=0) + 1 incident = 2
        self.assertEqual(lst["ceo_decision_total"], 15)
        self.assertEqual(lst["ops_issue_total"], 2)
        self.assertEqual(lst["ceo_decision_total"] + lst["ops_issue_total"], lst["total"])

        st_ceo, lst_ceo = self.req("GET", "/api/executive-overview/decisions?status=open&lane=ceo&limit=50")
        self.assertEqual(st_ceo, 200)
        self.assertEqual(lst_ceo["filtered_total"], 15)
        self.assertTrue(all(x["owner_lane"] == "ceo_decision" for x in lst_ceo["items"]))

        st_ops, lst_ops = self.req("GET", "/api/executive-overview/decisions?status=open&lane=ops&limit=50")
        self.assertEqual(st_ops, 200)
        self.assertEqual(lst_ops["filtered_total"], 2)
        self.assertTrue(all(x["owner_lane"] == "ops_issue" for x in lst_ops["items"]))

        self.assertGreaterEqual(lst["flags_summary"]["expired"], 1)
        self.assertGreaterEqual(lst["flags_summary"]["cross_duplicate"], 1)
        self.assertGreaterEqual(lst["flags_summary"]["duplicate_title"], 2)

        # Collapsing duplicates reduces filtered_total cleanly without mutating raw total
        # (2 cross-links: org_case:request:999 -> Q7 and Q9 -> own_card_approval_id)
        st_d, lst_d = self.req("GET", "/api/executive-overview/decisions?status=open&dedup=1&limit=50")
        self.assertEqual(st_d, 200)
        self.assertEqual(lst_d["total"], 17)
        self.assertEqual(lst_d["duplicates_collapsed"], 2)
        self.assertEqual(lst_d["filtered_total"], 15)

        # Verify generalized vs external-application deadline separation:
        # Q1 (4YFN IR 신청) -> external_deadline_applicable=True; Q12 (서버 백업 주기) -> False!
        _, d_app = self.req("GET", f"/api/executive-overview/decisions/question:{self.q_4yfn_id}")
        self.assertTrue(d_app["facts_and_impact"]["deadlines"]["external_deadline_applicable"])
        _, d_gen = self.req("GET", f"/api/executive-overview/decisions/question:{self.q_room_conv_id}")
        self.assertFalse(d_gen["facts_and_impact"]["deadlines"]["external_deadline_applicable"])
        self.assertFalse(any("외부 공고" in f["label"] for f in d_gen["facts_and_impact"]["facts"]))

        # Forward-looking source_room_id + source_message_id anchor resolves exact_message
        st_sa, d_sa = self.req("GET", f"/api/executive-overview/decisions/question:{self.q_source_anchor_id}")
        self.assertEqual(st_sa, 200, d_sa)
        self.assertEqual(d_sa["source_anchor"]["status"], "exact_message")
        self.assertEqual(d_sa["source_anchor"]["message_id"], self.briefing_msg_id)
        self.assertEqual(d_sa["source_anchor"]["room_id"], f"direct:{self.hunter_id}")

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

    def test_02b_flow_a_cancel_defer_and_flow_b_rebrief_dedup_lifecycle(self) -> None:
        # --- Flow A: Cancel/Dismiss question directly from card (NOT disguised as approval) ---
        _, before_lst = self.req("GET", "/api/executive-overview/decisions?status=open&limit=50")
        before_total = before_lst["total"]
        before_ceo = before_lst["ceo_decision_total"]
        _, d_can = self.req("GET", f"/api/executive-overview/decisions/question:{self.q_cancel_id}")
        rev_can = d_can["fence"]["revision_token"]

        # Defer first keeps state='open' and sets future next_at
        st_def, def_res = self.req(
            "POST",
            f"/api/executive-overview/decisions/question:{self.q_cancel_id}/act",
            {
                "action": "defer",
                "confirm": True,
                "defer_hours": 12,
                "expected_state": "open",
                "expected_revision": rev_can,
                "idempotency_key": "defer-cancel-q-1",
            },
        )
        self.assertEqual(st_def, 200, def_res)
        self.assertEqual(def_res["state"], "open")
        self.assertTrue(def_res.get("next_at"))
        rev_after_def = def_res["revision_token"]

        # Now explicitly cancel/dismiss: closes as 'settled' with 취소 outcome, cancels own_card, drops KPI count
        st_can, can_res = self.req(
            "POST",
            f"/api/executive-overview/decisions/question:{self.q_cancel_id}/act",
            {
                "action": "cancel",
                "confirm": True,
                "reason": "이미 외부에서 불필요 확정",
                "expected_state": "open",
                "expected_revision": rev_after_def,
                "idempotency_key": "cancel-q-1",
            },
        )
        self.assertEqual(st_can, 200, can_res)
        self.assertEqual(can_res["state"], "settled")
        self.assertTrue(str(can_res["outcome"]).startswith("취소(불필요·철회)"))
        self.assertNotIn("승인", str(can_res["outcome"]))

        # Verify own_card approval was cancelled too (not approved!), and audit trail persisted
        conn = sqlite3.connect(self.db_path)
        ap_status = conn.execute(
            "SELECT status FROM human_approvals WHERE id = ?",
            (self.own_card_approval_id,),
        ).fetchone()[0]
        other_q_state = conn.execute(
            "SELECT state FROM person_questions WHERE id = ?",
            (self.q_4yfn_id,),
        ).fetchone()[0]
        conn.close()
        self.assertEqual(ap_status, "cancelled")
        self.assertEqual(other_q_state, "open")

        _, after_lst = self.req("GET", "/api/executive-overview/decisions?status=open&limit=50")
        # Both question and its own_card pending approval closed -> total dropped by 2
        self.assertEqual(after_lst["total"], before_total - 2)
        self.assertEqual(after_lst["ceo_decision_total"], before_ceo - 2)

        _, d_can_after = self.req("GET", f"/api/executive-overview/decisions/question:{self.q_cancel_id}")
        self.assertFalse(d_can_after["fence"]["can_decide"])
        hist_actions = [h["action"] for h in d_can_after["action_history"]]
        self.assertIn("cancel", hist_actions)
        self.assertIn("defer", hist_actions)
        self.assertTrue(all(h.get("actor_id") and h.get("created_at") for h in d_can_after["action_history"]))

        # Cancel an ops-lane incident directly as well (records non-resolved 'dismissed' state)
        st_inc, inc_res = self.req(
            "POST",
            "/api/executive-overview/decisions/incident:inc:test-1/act",
            {"action": "cancel", "confirm": True, "reason": "오탐 확인", "idempotency_key": "cancel-inc-1"},
        )
        self.assertEqual(st_inc, 200, inc_res)
        self.assertEqual(inc_res["state"], "dismissed")
        self.assertIsNone(inc_res.get("resolved_at"))

        # --- Flow B: Re-brief in chat + 2-click server dedup + zero duplicate card + bot reply anchor ---
        conn = sqlite3.connect(self.db_path)
        msgs_before = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        pqs_before = conn.execute("SELECT COUNT(*) FROM person_questions").fetchone()[0]
        conn.close()

        # Without confirm: true -> 400
        st_rb0, rb0 = self.req(
            "POST",
            f"/api/executive-overview/decisions/question:{self.q_rebrief_id}/act",
            {"action": "re_brief"},
        )
        self.assertEqual(st_rb0, 400, rb0)

        # Click 1 -> sends 1 structured [재브리핑 요청 · question:<id>] message
        st_rb1, rb1 = self.req(
            "POST",
            f"/api/executive-overview/decisions/question:{self.q_rebrief_id}/act",
            {"action": "re_brief", "confirm": True, "note": "최신 비용 포함 부탁", "idempotency_key": "rebrief-click-1"},
        )
        self.assertEqual(st_rb1, 200, rb1)
        self.assertFalse(rb1["duplicate"])
        self.assertEqual(rb1["status"], "pending_reply")
        req_msg_id = rb1["request_message_id"]
        rb_room = rb1["room_id"]
        self.assertIsInstance(req_msg_id, int)
        self.assertTrue(rb_room)

        # Click 2 immediately with a DIFFERENT idempotency_key -> server-side 60s dedup returns SAME request_message_id!
        st_rb2, rb2 = self.req(
            "POST",
            f"/api/executive-overview/decisions/question:{self.q_rebrief_id}/act",
            {"action": "re_brief", "confirm": True, "note": "중복 클릭", "idempotency_key": "rebrief-click-2"},
        )
        self.assertEqual(st_rb2, 200, rb2)
        self.assertTrue(rb2["duplicate"])
        self.assertEqual(rb2.get("dedup_reason"), "recent_rebrief_pending")
        self.assertEqual(rb2["request_message_id"], req_msg_id)

        conn = sqlite3.connect(self.db_path)
        msgs_after_rb = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        pqs_after_rb = conn.execute("SELECT COUNT(*) FROM person_questions").fetchone()[0]
        conn.close()
        self.assertEqual(msgs_after_rb, msgs_before + 1, "2 rapid re_brief clicks must send strictly 1 message")
        self.assertEqual(pqs_after_rb, pqs_before, "re_brief must NEVER create duplicate person_questions")

        # Detail honestly reports pending_reply until bot actually replies
        _, d_rb_pending = self.req("GET", f"/api/executive-overview/decisions/question:{self.q_rebrief_id}")
        self.assertEqual(d_rb_pending["re_brief_status"]["status"], "pending_reply")
        self.assertEqual(d_rb_pending["re_brief_status"]["request_message_id"], req_msg_id)

        # --- Negative correlation tests (Maradot counterexample) ---
        # 1) Unrelated same-bot message in SAME room (reply_to_id=None) MUST remain pending_reply!
        st_unrel, unrel_msg = self.req(
            "POST",
            "/api/messages",
            {
                "from_id": self.hunter_id,
                "to_id": self.human_id,
                "room_id": rb_room,
                "text": "전혀 다른 업무 진행 상황: 서버 메모리 정상입니다.",
                "auto_task": False,
            },
        )
        self.assertEqual(st_unrel, 201, unrel_msg)
        _, d_after_unrel = self.req("GET", f"/api/executive-overview/decisions/question:{self.q_rebrief_id}")
        self.assertEqual(d_after_unrel["re_brief_status"]["status"], "pending_reply")
        self.assertIsNone(d_after_unrel["re_brief_status"]["reply_message_id"])

        # 2) Foreign sender (human or other peer) replying to req_msg_id MUST remain pending_reply!
        st_for, for_msg = self.req(
            "POST",
            "/api/messages",
            {
                "from_id": self.human_id,
                "to_id": self.hunter_id,
                "room_id": rb_room,
                "reply_to_id": req_msg_id,
                "text": "외부/타 발신자 참고 메모입니다.",
                "auto_task": False,
            },
        )
        self.assertEqual(st_for, 201, for_msg)
        _, d_after_for = self.req("GET", f"/api/executive-overview/decisions/question:{self.q_rebrief_id}")
        self.assertEqual(d_after_for["re_brief_status"]["status"], "pending_reply")
        self.assertIsNone(d_after_for["re_brief_status"]["reply_message_id"])

        # 3) Target bot posting with reply_to_id=req_msg_id in a DIFFERENT room MUST remain pending_reply!
        st_xroom, xroom_msg = self.req(
            "POST",
            "/api/messages",
            {
                "from_id": self.hunter_id,
                "to_id": self.human_id,
                "room_id": "direct:hubbot",
                "reply_to_id": req_msg_id,
                "text": "다른 방에서 보낸 메시지입니다.",
                "auto_task": False,
            },
        )
        self.assertEqual(st_xroom, 201, xroom_msg)
        _, d_after_xroom = self.req("GET", f"/api/executive-overview/decisions/question:{self.q_rebrief_id}")
        self.assertEqual(d_after_xroom["re_brief_status"]["status"], "pending_reply")
        self.assertIsNone(d_after_xroom["re_brief_status"]["reply_message_id"])

        # 4) Two sequential re-brief requests (>60s apart): late reply to OLD req1 with [question:id]
        #    and plain canonicalId mention without latest #req2 MUST NOT satisfy latest req2!
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "UPDATE ceo_decision_actions SET created_at = '2026-12-30T00:00:00.000Z' WHERE decision_id = ? AND action = 're_brief'",
            (f"question:{self.q_rebrief_id}",),
        )
        conn.commit()
        conn.close()
        st_rb_second, rb_second = self.req(
            "POST",
            f"/api/executive-overview/decisions/question:{self.q_rebrief_id}/act",
            {"action": "re_brief", "confirm": True, "note": "2차 최신 재브리핑 요청", "idempotency_key": "rebrief-second-req"},
        )
        self.assertEqual(st_rb_second, 200, rb_second)
        self.assertFalse(rb_second["duplicate"])
        old_req_msg_id = req_msg_id
        req_msg_id = rb_second["request_message_id"]
        self.assertGreater(req_msg_id, old_req_msg_id)

        # Late reply to OLD req1 containing canonicalId -> MUST stay pending_reply for latest req2!
        st_old_rep, old_rep = self.req(
            "POST",
            "/api/messages",
            {
                "from_id": self.hunter_id,
                "to_id": self.human_id,
                "room_id": rb_room,
                "reply_to_id": old_req_msg_id,
                "text": f"[question:{self.q_rebrief_id}] 오래된 첫번째 요청에 대한 답변입니다.",
                "auto_task": False,
            },
        )
        self.assertEqual(st_old_rep, 201, old_rep)
        _, d_after_old_rep = self.req("GET", f"/api/executive-overview/decisions/question:{self.q_rebrief_id}")
        self.assertEqual(d_after_old_rep["re_brief_status"]["request_message_id"], req_msg_id)
        self.assertEqual(d_after_old_rep["re_brief_status"]["status"], "pending_reply")
        self.assertIsNone(d_after_old_rep["re_brief_status"]["reply_message_id"])

        # Plain canonicalId mention without current #req2 -> MUST still stay pending_reply!
        st_plain_ref, plain_ref = self.req(
            "POST",
            "/api/messages",
            {
                "from_id": self.hunter_id,
                "to_id": self.human_id,
                "room_id": rb_room,
                "text": f"[question:{self.q_rebrief_id}] 최신 요청 번호 없는 일반 언급입니다.",
                "auto_task": False,
            },
        )
        self.assertEqual(st_plain_ref, 201, plain_ref)
        _, d_after_plain = self.req("GET", f"/api/executive-overview/decisions/question:{self.q_rebrief_id}")
        self.assertEqual(d_after_plain["re_brief_status"]["status"], "pending_reply")
        self.assertIsNone(d_after_plain["re_brief_status"]["reply_message_id"])

        # --- Positive correlated reply: exact room + exact target_bot + exact LATEST reply_to_id ---
        # Simulate bot replying with updated facts (e.g., 18:00 card vs 17:00 actual external deadline, qualifications, not applied)
        st_rep, rep_msg = self.req(
            "POST",
            "/api/messages",
            {
                "from_id": self.hunter_id,
                "to_id": self.human_id,
                "room_id": rb_room,
                "reply_to_id": req_msg_id,
                "text": "재브리핑: 공식 공고 마감은 1/3 17:00 KST(카드 18시와 불일치), 완성제품·법인등기부 자격 확인 필요, 현재 미신청 상태입니다. 1) 신청 2) 미신청.",
                "auto_task": False,
            },
        )
        self.assertEqual(st_rep, 201, rep_msg)

        _, d_rb_replied = self.req("GET", f"/api/executive-overview/decisions/question:{self.q_rebrief_id}")
        # Re-briefing NEVER decides or closes the card; exposes stale context + separated external/internal deadlines!
        self.assertEqual(d_rb_replied["fence"]["state"], "open")
        self.assertTrue(d_rb_replied["fence"]["can_decide"])
        self.assertEqual(d_rb_replied["re_brief_status"]["status"], "replied")
        self.assertFalse(d_rb_replied["re_brief_status"]["is_decision_or_closure"])
        self.assertTrue(d_rb_replied["re_brief_status"]["stale_context_possible"])
        self.assertEqual(d_rb_replied["re_brief_status"]["reply_message_id"], rep_msg["id"])
        self.assertIn("17:00 KST", d_rb_replied["re_brief_status"]["reply_preview"])
        self.assertIn("deadlines", d_rb_replied["facts_and_impact"])
        self.assertFalse(d_rb_replied["facts_and_impact"]["deadlines"]["external_deadline_verified"])

        # Lifecycle convergence: close the re-briefed question explicitly on the SAME decision ID + idempotent retry
        st_close, close_res = self.req(
            "POST",
            f"/api/executive-overview/decisions/question:{self.q_rebrief_id}/act",
            {
                "action": "answer",
                "confirm": True,
                "selected_option": "진행",
                "expected_revision": d_rb_replied["fence"]["revision_token"],
                "idempotency_key": "answer-after-rebrief-1",
            },
        )
        self.assertEqual(st_close, 200, close_res)
        self.assertEqual(close_res["state"], "answered")
        st_close_retry, close_retry = self.req(
            "POST",
            f"/api/executive-overview/decisions/question:{self.q_rebrief_id}/act",
            {
                "action": "answer",
                "confirm": True,
                "selected_option": "진행",
                "expected_revision": d_rb_replied["fence"]["revision_token"],
                "idempotency_key": "answer-after-rebrief-1",
            },
        )
        self.assertEqual(st_close_retry, 200, close_retry)
        self.assertTrue(close_retry["duplicate"])

        # Verify re-brief prompt for non-application topic (Q10 has no external application keywords) is generalized!
        conn = sqlite3.connect(self.db_path)
        rb_msg_text = conn.execute("SELECT text FROM messages WHERE id = ?", (req_msg_id,)).fetchone()[0]
        conn.close()
        self.assertIn("최신 맥락", rb_msg_text)
        self.assertIn("변경점", rb_msg_text)
        self.assertNotIn("외부 공고", rb_msg_text)
        self.assertNotIn("자격 요건", rb_msg_text)
        self.assertNotIn("신청 상태", rb_msg_text)

    def test_03_real_chrome_full_width_decision_workspace_e2e(self) -> None:
        chrome = _find_chrome()
        if not chrome:
            self.skipTest("Chrome/Chromium not installed")

        script = f"""
const base = {json.dumps(self.base)};
const token = {json.dumps(self.hub_token)};
const q4yfnId = "question:{self.q_4yfn_id}";
const qSharedId = "question:{self.q_shared_a_id}";
const qUiCancelId = "question:{self.q_ui_cancel_id}";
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
out.hasCeoLaneTab = Boolean(document.querySelector('[data-dec-lane="ceo"]'));
out.hasOpsLaneTab = Boolean(document.querySelector('[data-dec-lane="ops"]'));

// Switch to Ops lane tab and verify ops-only separation, then back to All
document.querySelector('[data-dec-lane="ops"]').click();
await waitFor(() => window.execDecisionState.lane === 'ops' && !window.execDecisionState.listLoading);
out.opsLaneRows = document.querySelectorAll('.exec-dec-table tbody tr').length;
document.querySelector('[data-dec-lane="all"]').click();
await waitFor(() => window.execDecisionState.lane === 'all' && !window.execDecisionState.listLoading && document.querySelector('[data-decision-id="' + q4yfnId + '"]'));

// Open 4YFN detail (read-only)
document.querySelector('[data-decision-id="' + q4yfnId + '"] .exec-dec-title-link').click();
await waitFor(() => document.querySelector('[data-dec-section="options_and_actions"] .exec-dec-opt-btn'));
out.sections = Array.from(document.querySelectorAll('[data-dec-section]')).map(el => el.dataset.decSection);
out.optCount = document.querySelectorAll('.exec-dec-opt-btn').length;
out.hasUnconfirmedFact = document.querySelector('[data-dec-section="facts_and_impact"]').textContent.includes('미확인');
out.noAnchorText = document.querySelector('[data-dec-section="source_anchor"]').textContent;
out.hasFakeOpenRoomBtn = out.noAnchorText.includes('원본 대화방 열기');
out.hasRebriefBtn = Boolean(document.querySelector('[data-dec-rebrief-btn="1"]'));
out.hasCancelBtn = Boolean(document.querySelector('[data-dec-cancel-btn="1"]'));

// Open shared-briefing question detail and verify exact anchor + surrounding context
window.openExecDecisionDetail(qSharedId);
await waitFor(() => document.querySelector('.exec-dec-ctx-item.is-anchor'));
out.sharedCtxCount = document.querySelectorAll('.exec-dec-ctx-item').length;
out.sharedBadge = Boolean(document.querySelector('[data-dec-section="source_anchor"] [data-dec-shared-briefing="1"]'));

// Flow A UI: open qUiCancelId -> click Cancel/Dismiss -> confirm -> verify settled with 취소
window.openExecDecisionDetail(qUiCancelId);
await waitFor(() => document.querySelector('[data-dec-cancel-btn="1"]'));
document.querySelector('[data-dec-cancel-btn="1"]').click();
await waitFor(() => document.querySelector('[data-dec-confirm-submit="1"]'));
document.querySelector('[data-dec-confirm-submit="1"]').click();
await waitFor(() => window.execDecisionState.detailData && window.execDecisionState.detailData.fence.state === 'settled');
out.uiCancelState = window.execDecisionState.detailData.fence.state;
out.uiCancelOutcome = window.execDecisionState.detailData.fence.outcome;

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
            self.assertTrue(data["hasCeoLaneTab"])
            self.assertTrue(data["hasOpsLaneTab"])
            self.assertEqual(data["opsLaneRows"], 1)
            self.assertTrue(data["hasRebriefBtn"])
            self.assertTrue(data["hasCancelBtn"])
            self.assertEqual(data["uiCancelState"], "settled")
            self.assertTrue(str(data["uiCancelOutcome"]).startswith("취소"))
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

    def test_04_real_chrome_bidirectional_room_home_convergence_e2e(self) -> None:
        """Real Chrome E2E proving bidirectional convergence across Room UI <-> Home/Decisions:
        1) Workspace Flow B re_brief -> jump into #messengerDialog -> bot replies ->
           user explicitly decides INSIDE #ktmDecisionBar UI (CAS + idempotency, ZERO direct /act bypass) ->
           in-room bar becomes read-only -> reload Home/Decisions confirms exact -1 KPI decrement + stale CAS 409.
        2) Home/Decisions explicit cancel -> open linked room in #messengerDialog ->
           #ktmDecisionBar shows read-only resolved state with 0 action buttons (no duplicate/stale closure).
        3) Approval card in #ktmDecisionBar delegates to official /api/approvals/:id/decide and closes cleanly.
        """
        chrome = _find_chrome()
        if not chrome:
            self.skipTest("Chrome/Chromium not installed")

        _, before_lst = self.req("GET", "/api/executive-overview/decisions?status=open&limit=50")
        before_open_total = before_lst["total"]
        _, pre_room_detail = self.req("GET", f"/api/executive-overview/decisions/question:{self.q_room_conv_id}")
        stale_rev_before = pre_room_detail["fence"]["revision_token"]

        script = f"""
const base = {json.dumps(self.base)};
const token = {json.dumps(self.hub_token)};
const hunterId = {json.dumps(self.hunter_id)};
const humanId = {json.dumps(self.human_id)};
const qRoomId = "question:{self.q_room_conv_id}";
const qHomeToRoomId = "question:{self.q_home_to_room_id}";
const apId = "approval:{self.approval_id}";
const out = {{}};

async function waitFor(fn, timeoutMs = 9000) {{
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {{
    const val = fn();
    if (val) return val;
    await new Promise(r => setTimeout(r, 50));
  }}
  throw new Error("timeout waiting for condition");
}}

const authRes = await fetch(base + "/api/auth/session", {{
  method: "POST",
  headers: {{ Authorization: "Bearer " + token, "Content-Type": "application/json" }},
  body: "{{}}",
  credentials: "include",
}});
if (!authRes.ok) throw new Error("session mint failed: " + authRes.status);

// Start from real Home dashboard UI and read actual rendered Home KPI decision count!
if (typeof window.fetchExecutiveOverviewV4 === 'function') {{
  await window.fetchExecutiveOverviewV4({{ window: '7d', force: true }});
}}
await waitFor(() => document.querySelector('#execV4cDecisionsCard .v4c-big-val-btn'));
function readHomeDecisionKpiCount() {{
  const btn = document.querySelector('#execV4cDecisionsCard .v4c-big-val-btn');
  if (!btn) return null;
  const m = String(btn.textContent || '').match(/\d+/);
  return m ? Number(m[0]) : null;
}}
out.beforeHomeKpiCount = readHomeDecisionKpiCount();

// Instrument GET /api/executive-overview/decisions/<qRoomId> count to verify zero polling storm on repeated renders
let qRoomDetailGets = 0;
const origFetch = window.fetch.bind(window);
window.fetch = async (input, init) => {{
  const u = typeof input === 'string' ? input : String(input && input.url || '');
  if (u.includes('/api/executive-overview/decisions/' + encodeURIComponent(qRoomId)) && (!init || !init.method || init.method === 'GET')) {{
    qRoomDetailGets += 1;
  }}
  return origFetch(input, init);
}};

// --- Direction 1: Workspace -> Flow B re_brief -> REAL LIVE SSE bot reply (ZERO manual sync call!) -> Room UI decision -> Home UI KPI -1 ---
window.openExecDecisionDetail(qRoomId);
await waitFor(() => document.querySelector('[data-dec-rebrief-btn="1"]'));
document.querySelector('[data-dec-rebrief-btn="1"]').click();
await waitFor(() => document.querySelector('[data-dec-confirm-submit="1"]'));
document.querySelector('[data-dec-confirm-submit="1"]').click();

// Wait for #messengerDialog & #ktmDecisionBar to open in pending_reply state
await waitFor(() => document.getElementById('messengerDialog')?.open && document.querySelector('#ktmDecisionBar[data-ktm-decision-id="' + qRoomId + '"] [data-ktm-dec-rebrief-status="pending_reply"]'));
const reqMsgId = window.execDecisionState.detailData?.re_brief_status?.request_message_id;
const rbRoomId = window.execDecisionState.detailData?.re_brief_status?.room_id;
out.rebriefOpenedDialog = Boolean(document.getElementById('messengerDialog')?.open);
out.rebriefRoomId = rbRoomId;
out.rebriefReqMsgId = reqMsgId;

// User selects an option and types a draft memo BEFORE the bot reply arrives -> live refresh MUST preserve both!
document.querySelector('#ktmDecisionBar [data-ktm-dec-opt="6시간 단위 적용"]').click();
const draftInput = document.querySelector('#ktmDecisionBar .ktm-dec-input');
draftInput.focus();
draftInput.value = '운영 메모 유지 확인';
draftInput.dispatchEvent(new Event('input', {{ bubbles: true }}));

// Simulate bot replying to the re-brief request in that exact room (NO manual window.syncKtmDecisionBarForRoom call!)
const repRes = await fetch(base + "/api/messages", {{
  method: "POST",
  headers: {{ Authorization: "Bearer " + token, "Content-Type": "application/json" }},
  body: JSON.stringify({{
    from_id: hunterId,
    to_id: humanId,
    room_id: rbRoomId,
    reply_to_id: reqMsgId,
    text: "최신 맥락: 백업 스토리지 여유 62%, 6시간 주기 적용 시 RPO 4배 개선. 추천: 6시간 단위 적용.",
    auto_task: false,
  }}),
}});
if (repRes.status !== 201) throw new Error("bot reply failed: " + repRes.status);

// Wait for AUTOMATIC live room message arrival -> #ktmDecisionBar flips pending_reply -> replied WITHOUT manual sync!
await waitFor(() => document.querySelector('#ktmDecisionBar [data-ktm-dec-rebrief-status="replied"]'));
out.roomBarAutoUpdatedToReplied = true;
out.roomBarStillOpenAfterRebrief = document.getElementById('ktmDecisionBar').dataset.ktmDecisionState === 'open';
out.draftNotePreserved = document.querySelector('#ktmDecisionBar .ktm-dec-input')?.value === '운영 메모 유지 확인';
out.selectedOptPreserved = window.ktmDecisionState.selectedOption === '6시간 단위 적용';

// Verify repeated calls with same room messages do NOT trigger redundant GETs (dedup)
const getsAfterAutoRefresh = qRoomDetailGets;
window.maybeRefreshKtmDecisionBarOnRoomMessages(rbRoomId, [{{ id: reqMsgId + 1, reply_to_id: reqMsgId, from_id: hunterId }}]);
window.maybeRefreshKtmDecisionBarOnRoomMessages(rbRoomId, [{{ id: reqMsgId + 1, reply_to_id: reqMsgId, from_id: hunterId }}]);
out.extraGetsOnDuplicateSignal = qRoomDetailGets - getsAfterAutoRefresh;

// Decide EXPLICITLY inside #messengerDialog #ktmDecisionBar UI!
document.querySelector('#ktmDecisionBar [data-ktm-dec-submit="1"]').click();
await waitFor(() => document.querySelector('#ktmDecisionBar [data-ktm-dec-confirm="1"]'));
document.querySelector('#ktmDecisionBar [data-ktm-dec-confirm="1"]').click();

await waitFor(() => document.getElementById('ktmDecisionBar')?.dataset.ktmDecisionState === 'answered');
out.roomBarAfterSubmitState = document.getElementById('ktmDecisionBar').dataset.ktmDecisionState;
out.roomBarReadonlyAfterSubmit = Boolean(document.querySelector('#ktmDecisionBar [data-ktm-dec-readonly="1"]'));
out.roomBarActionBtnsAfterSubmit = document.querySelectorAll('#ktmDecisionBar [data-ktm-dec-submit], #ktmDecisionBar [data-ktm-dec-cancel]').length;

// Close chat & return to REAL Home screen UI -> verify visible Home KPI count decremented by exact -1!
document.getElementById('messengerDialog').close();
document.getElementById('execDetailBackBtn')?.click();
await waitFor(() => document.getElementById('execDetailSpace').hidden && readHomeDecisionKpiCount() === out.beforeHomeKpiCount - 1);
out.afterDir1HomeKpiCount = readHomeDecisionKpiCount();

// Also verify open list UI no longer shows qRoomId
window.openExecDecisionList({{ status: 'open' }});
await waitFor(() => !window.execDecisionState.listLoading && window.execDecisionState.listData);
out.afterDir1OpenTotal = window.execDecisionState.listData.total;
out.qRoomStillInOpenListDom = Boolean(document.querySelector('[data-decision-id="' + qRoomId + '"]'));

// --- Direction 2: Home/Workspace explicit cancel -> Open Room -> Resolved Read-Only (0 action btns) ---
window.openExecDecisionDetail(qHomeToRoomId);
await waitFor(() => document.querySelector('[data-dec-cancel-btn="1"]'));
document.querySelector('[data-dec-cancel-btn="1"]').click();
await waitFor(() => document.querySelector('[data-dec-confirm-submit="1"]'));
document.querySelector('[data-dec-confirm-submit="1"]').click();
await waitFor(() => window.execDecisionState.detailData?.fence?.state === 'settled');

// Open linked room via real UI '연결 대화방 열기' button -> #ktmDecisionBar MUST display settled/read-only with 0 action buttons
const openRoomBtn = document.querySelector('[data-dec-section="source_anchor"] button');
if (!openRoomBtn) throw new Error("missing source_anchor open room button");
openRoomBtn.click();
await waitFor(() => document.getElementById('messengerDialog')?.open && document.getElementById('ktmDecisionBar')?.dataset.ktmDecisionId === qHomeToRoomId && document.getElementById('ktmDecisionBar')?.dataset.ktmDecisionState === 'settled');
out.homeToRoomState = document.getElementById('ktmDecisionBar').dataset.ktmDecisionState;
out.homeToRoomReadonly = Boolean(document.querySelector('#ktmDecisionBar [data-ktm-dec-readonly="1"]'));
out.homeToRoomActionBtns = document.querySelectorAll('#ktmDecisionBar [data-ktm-dec-submit], #ktmDecisionBar [data-ktm-dec-cancel]').length;

// --- Direction 3: Official approval card decided inside #ktmDecisionBar via /api/approvals/:id/decide ---
await window.syncKtmDecisionBarForRoom('direct:hubbot', apId);
await waitFor(() => document.getElementById('ktmDecisionBar')?.dataset.ktmDecisionId === apId && document.querySelector('#ktmDecisionBar [data-ktm-dec-submit="1"]'));
document.querySelector('#ktmDecisionBar [data-ktm-dec-opt="승인"]').click();
document.querySelector('#ktmDecisionBar [data-ktm-dec-submit="1"]').click();
await waitFor(() => document.querySelector('#ktmDecisionBar [data-ktm-dec-confirm="1"]'));
document.querySelector('#ktmDecisionBar [data-ktm-dec-confirm="1"]').click();
await waitFor(() => document.getElementById('ktmDecisionBar')?.dataset.ktmDecisionState === 'approved');
out.roomApprovalFinalState = document.getElementById('ktmDecisionBar').dataset.ktmDecisionState;
out.roomApprovalReadonly = Boolean(document.querySelector('#ktmDecisionBar [data-ktm-dec-readonly="1"]'));
out.overflowX = document.documentElement.scrollWidth - window.innerWidth;
return out;
"""
        cdp_port = _free_port()
        profile_dir = tempfile.mkdtemp(prefix="chrome-500-conv-")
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

            runner = """
const [wsUrl, expr, baseUrl, hubTok] = process.argv.slice(1);
const ws = new WebSocket(wsUrl);
let seq = 1;
const pending = new Map();
const send = (method, params = {}) => new Promise((resolve, reject) => {
  const id = seq++;
  pending.set(id, { resolve, reject });
  ws.send(JSON.stringify({ id, method, params }));
});
let loadResolve = null;
ws.onmessage = (ev) => {
  const msg = JSON.parse(String(ev.data));
  if (msg.method === "Page.loadEventFired" && loadResolve) {
    const r = loadResolve; loadResolve = null; r();
  }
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
    await send("Page.enable");
    // Wait for initial dashboard scripts to mount so location.origin is the real broker origin,
    // then sign in via real dashboard bootstrap cookie migration (HttpOnly ohb_sse cookie + live SSE!).
    for (let i = 0; i < 60; i++) {
      const r = await send("Runtime.evaluate", { expression: "typeof window.syncKtmDecisionBarForRoom === 'function'", returnByValue: true });
      if (r.result && r.result.value === true) break;
      await new Promise(res => setTimeout(res, 100));
    }
    await send("Runtime.evaluate", {
      expression: `localStorage.setItem('peers_bridge.token', ${JSON.stringify(hubTok)})`,
      returnByValue: true,
    });
    const loadedP = new Promise(r => { loadResolve = r; });
    await send("Page.reload", { ignoreCache: true });
    await loadedP;
    for (let i = 0; i < 100; i++) {
      const r = await send("Runtime.evaluate", {
        expression: "typeof window.syncKtmDecisionBarForRoom === 'function' && Boolean(document.querySelector('#execV4cDecisionsCard .v4c-big-val-btn')) && /LIVE/i.test(document.getElementById('connection')?.textContent || '')",
        returnByValue: true,
      });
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
                ["bun", "-e", runner, ws_url, script, self.base, self.hub_token],
                capture_output=True,
                text=True,
                timeout=35,
            )
            self.assertEqual(res.returncode, 0, f"Chrome CDP failed:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}")
            data = json.loads(res.stdout.strip())
            self.assertTrue(data["rebriefOpenedDialog"])
            self.assertTrue(data["roomBarAutoUpdatedToReplied"])
            self.assertTrue(data["roomBarStillOpenAfterRebrief"])
            self.assertTrue(data["draftNotePreserved"])
            self.assertTrue(data["selectedOptPreserved"])
            self.assertEqual(data["extraGetsOnDuplicateSignal"], 0)
            self.assertEqual(data["roomBarAfterSubmitState"], "answered")
            self.assertTrue(data["roomBarReadonlyAfterSubmit"])
            self.assertEqual(data["roomBarActionBtnsAfterSubmit"], 0)
            self.assertEqual(data["afterDir1HomeKpiCount"], data["beforeHomeKpiCount"] - 1)
            self.assertEqual(data["afterDir1OpenTotal"], before_open_total - 1)
            self.assertFalse(data["qRoomStillInOpenListDom"])
            self.assertEqual(data["homeToRoomState"], "settled")
            self.assertTrue(data["homeToRoomReadonly"])
            self.assertEqual(data["homeToRoomActionBtns"], 0)
            self.assertEqual(data["roomApprovalFinalState"], "approved")
            self.assertTrue(data["roomApprovalReadonly"])
            self.assertLessEqual(data["overflowX"], 0)

            # Verify generalized re-brief prompt sent for Q12 (non-application server backup topic)
            conn = sqlite3.connect(self.db_path)
            rb_prompt = conn.execute("SELECT text FROM messages WHERE id = ?", (data["rebriefReqMsgId"],)).fetchone()[0]
            q12_state = conn.execute("SELECT state, outcome FROM person_questions WHERE id = ?", (self.q_room_conv_id,)).fetchone()
            ap_status = conn.execute("SELECT status FROM human_approvals WHERE id = ?", (self.approval_id,)).fetchone()[0]
            conn.close()
            self.assertNotIn("외부 공고", rb_prompt)
            self.assertNotIn("자격 요건", rb_prompt)
            self.assertEqual(q12_state[0], "answered")
            self.assertIn("6시간 단위 적용", q12_state[1])
            self.assertEqual(ap_status, "approved")

            # Verify stale CAS attempt against already-room-closed Q12 returns 409!
            st_stale, stale_res = self.req(
                "POST",
                f"/api/executive-overview/decisions/question:{self.q_room_conv_id}/act",
                {
                    "action": "cancel",
                    "confirm": True,
                    "expected_state": "open",
                    "expected_revision": stale_rev_before,
                    "idempotency_key": "stale-after-room-close",
                },
            )
            self.assertEqual(st_stale, 409, stale_res)
        finally:
            if cproc.poll() is None:
                cproc.terminate()
                try:
                    cproc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    cproc.kill()
            shutil.rmtree(profile_dir, ignore_errors=True)

    def test_05_cross_room_race_deferred_unit_harness(self) -> None:
        """Deferred-API JS VM unit test reproducing Maradot's exact 2 cross-room races:
        1) Room A displayed -> switch to Room B (list GET pending, then detail GET pending):
           #ktmDecisionBar MUST hide immediately with 0 DOM/buttons and detail=null (NEVER show A in Room B).
        2) Room B POST pending -> switch to Room C (C loads & renders) -> B POST + fresh GET resolve late:
           Global KPI refresh fires, but Room C detail/feedback/busy/DOM MUST remain untouched (question:C).
        """
        js_path = REPO_ROOT / "web" / "dashboard" / "js" / "07h-exec-decision-workspace.js"
        harness = f"""
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync({json.dumps(str(js_path))}, 'utf8');

function mkDeferred() {{
  let resolve, reject;
  const promise = new Promise((res, rej) => {{ resolve = res; reject = rej; }});
  return {{ promise, resolve, reject }};
}}
function mkNode(tag) {{
  return {{
    tagName: String(tag || 'DIV').toUpperCase(),
    className: '',
    textContent: '',
    hidden: false,
    disabled: false,
    dataset: {{}},
    attrs: {{}},
    children: [],
    get childElementCount() {{ return this.children.length; }},
    setAttribute(k, v) {{ this.attrs[k] = String(v); }},
    addEventListener() {{}},
    append(...xs) {{ for (const x of xs) if (x && typeof x === 'object') this.children.push(x); }},
    replaceChildren(...xs) {{ this.children = xs.filter(x => x && typeof x === 'object'); }},
  }};
}}
const bar = mkNode('div');
bar.hidden = true;
const deferreds = {{}};
let globalRefreshCalls = 0;

function makeDetail(id, title, state = 'open') {{
  return {{
    ok: true,
    id,
    source_kind: 'person_question',
    source_id: id,
    what_and_why: {{ title }},
    options_and_recommendation: {{ options: ['진행', '중단'], recommend: '진행' }},
    re_brief_status: {{ status: 'none' }},
    fence: {{ state, revision_token: 'rev-' + id, can_decide: state === 'open' }},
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
  }},
  $: (id) => (id === 'ktmDecisionBar' ? bar : null),
  execStr: (v) => (v == null ? '' : String(v)),
  execNum: (v) => Number(v) || 0,
  execT: (ko) => ko,
  execEl: (tag, cls, txt) => {{ const n = mkNode(tag); n.className = cls || ''; if (txt != null) n.textContent = String(txt); return n; }},
  execBtn: (cls, txt) => {{ const n = mkNode('button'); n.className = cls || ''; n.textContent = String(txt || ''); return n; }},
  execV4State: {{ window: '7d' }},
  fetchExecutiveOverviewV4: () => {{ globalRefreshCalls += 1; }},
  api: (url, opts) => {{
    if (deferreds[url]) return deferreds[url].promise;
    if (url === '/api/executive-overview/decisions/question%3AA') return Promise.resolve(makeDetail('question:A', '안건 A'));
    if (url === '/api/executive-overview/decisions/question%3AC') return Promise.resolve(makeDetail('question:C', '안건 C'));
    throw new Error('Unexpected api call: ' + url);
  }},
}};
ctx.window = ctx;
vm.runInNewContext(src, ctx);

(async () => {{
  // 1. Display Room A -> question:A
  await ctx.syncKtmDecisionBarForRoom('direct:A', 'question:A');
  if (bar.hidden || bar.dataset.ktmDecisionId !== 'question:A' || ctx.ktmDecisionState.detail?.id !== 'question:A') {{
    throw new Error('Room A failed to render');
  }}

  // 2. Race 1: Switch to Room B with deferred list GET & deferred detail GET
  const bListUrl = '/api/executive-overview/decisions?room_id=direct%3AB&status=all&limit=5';
  const bDetailUrl = '/api/executive-overview/decisions/question%3AB';
  deferreds[bListUrl] = mkDeferred();
  deferreds[bDetailUrl] = mkDeferred();

  const bSyncP = ctx.syncKtmDecisionBarForRoom('direct:B');
  // Immediately while B list GET is pending: bar MUST be hidden, 0 children, detail=null, dataset cleared
  const snapListPending = {{
    hidden: bar.hidden,
    children: bar.childElementCount,
    detail: ctx.ktmDecisionState.detail,
    domId: bar.dataset.ktmDecisionId || '',
    stateRoom: ctx.ktmDecisionState.roomId,
  }};

  // Resolve B list -> now B detail GET is pending
  deferreds[bListUrl].resolve({{ ok: true, items: [{{ id: 'question:B', is_open: true }}] }});
  await new Promise(r => setTimeout(r, 0));
  const snapDetailPending = {{
    hidden: bar.hidden,
    children: bar.childElementCount,
    detail: ctx.ktmDecisionState.detail,
    domId: bar.dataset.ktmDecisionId || '',
    selectedId: ctx.ktmDecisionState.decisionId,
  }};

  // Resolve B detail -> B renders cleanly
  deferreds[bDetailUrl].resolve(makeDetail('question:B', '안건 B'));
  await bSyncP;
  const snapBReady = {{
    hidden: bar.hidden,
    domId: bar.dataset.ktmDecisionId || '',
    detailId: ctx.ktmDecisionState.detail?.id || '',
  }};

  // 3. Race 2: Submit POST on B (pending) -> switch to Room C (renders C) -> resolve B POST & fresh GET late
  const bPostUrl = '/api/executive-overview/decisions/question%3AB/act';
  const bPostDef = mkDeferred();
  const bFreshDef = mkDeferred();
  deferreds[bPostUrl] = bPostDef;
  deferreds[bDetailUrl] = bFreshDef;

  const bSubmitP = ctx.ktmDecSubmitAction('question:B', {{
    payload: {{ action: 'answer', confirm: true, selected_option: '진행', expected_state: 'open', expected_revision: 'rev-question:B' }},
  }});
  await Promise.resolve();

  // Switch to Room C while B POST is still in-flight!
  await ctx.syncKtmDecisionBarForRoom('direct:C', 'question:C');
  const snapCBeforeLateB = {{
    roomId: ctx.ktmDecisionState.roomId,
    selectedId: ctx.ktmDecisionState.decisionId,
    detailId: ctx.ktmDecisionState.detail?.id || '',
    domId: bar.dataset.ktmDecisionId || '',
    busy: ctx.ktmDecisionState.busy,
    feedback: ctx.ktmDecisionState.feedback,
  }};

  // Now B POST & fresh GET resolve late!
  bPostDef.resolve({{ ok: true, id: 'question:B', state: 'answered', outcome: '진행' }});
  bFreshDef.resolve(makeDetail('question:B', '안건 B', 'answered'));
  await bSubmitP;
  await Promise.resolve();

  const snapCAfterLateB = {{
    roomId: ctx.ktmDecisionState.roomId,
    selectedId: ctx.ktmDecisionState.decisionId,
    detailId: ctx.ktmDecisionState.detail?.id || '',
    domId: bar.dataset.ktmDecisionId || '',
    busy: ctx.ktmDecisionState.busy,
    feedback: ctx.ktmDecisionState.feedback,
    globalRefreshCalls,
  }};

  console.log(JSON.stringify({{ snapListPending, snapDetailPending, snapBReady, snapCBeforeLateB, snapCAfterLateB }}));
}})().catch(err => {{ console.error(err); process.exit(1); }});
"""
        res = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=15)
        self.assertEqual(res.returncode, 0, f"Node VM harness failed:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}")
        out = json.loads(res.stdout.strip())

        # Race 1 assertions: Room A bar immediately cleared/hidden during both B list & B detail pending
        self.assertTrue(out["snapListPending"]["hidden"])
        self.assertEqual(out["snapListPending"]["children"], 0)
        self.assertIsNone(out["snapListPending"]["detail"])
        self.assertEqual(out["snapListPending"]["domId"], "")

        self.assertTrue(out["snapDetailPending"]["hidden"])
        self.assertEqual(out["snapDetailPending"]["children"], 0)
        self.assertIsNone(out["snapDetailPending"]["detail"])
        self.assertEqual(out["snapDetailPending"]["domId"], "")
        self.assertEqual(out["snapDetailPending"]["selectedId"], "question:B")

        self.assertFalse(out["snapBReady"]["hidden"])
        self.assertEqual(out["snapBReady"]["domId"], "question:B")
        self.assertEqual(out["snapBReady"]["detailId"], "question:B")

        # Race 2 assertions: late B POST + fresh GET triggers global KPI refresh, NEVER overwrites Room C!
        self.assertEqual(out["snapCBeforeLateB"]["domId"], "question:C")
        self.assertFalse(out["snapCBeforeLateB"]["busy"])
        self.assertEqual(out["snapCAfterLateB"]["roomId"], "direct:C")
        self.assertEqual(out["snapCAfterLateB"]["selectedId"], "question:C")
        self.assertEqual(out["snapCAfterLateB"]["detailId"], "question:C")
        self.assertEqual(out["snapCAfterLateB"]["domId"], "question:C")
        self.assertFalse(out["snapCAfterLateB"]["busy"])
        self.assertIsNone(out["snapCAfterLateB"]["feedback"])
        self.assertGreaterEqual(out["snapCAfterLateB"]["globalRefreshCalls"], 1)

    def test_05b_rebrief_refresh_correlation_retry_watermark_and_same_room_seq_guard(self) -> None:
        """Deferred-API JS VM regression tests for Maradot's live refresh invariants:
        1) Unrelated same-bot message in same room (reply_to_id=null, no decision ref) fires 0 GETs.
        2) Failed GET on correlated reply does NOT advance lastRefreshMsgId, so retry succeeds cleanly.
        3) Same-room newer correlated event (GET #2) finishing before older event (GET #1) is NOT overwritten by late GET #1.
        """
        js_path = REPO_ROOT / "web" / "dashboard" / "js" / "07h-exec-decision-workspace.js"
        harness = f"""
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync({json.dumps(str(js_path))}, 'utf8');

function mkDeferred() {{
  let resolve, reject;
  const promise = new Promise((res, rej) => {{ resolve = res; reject = rej; }});
  return {{ promise, resolve, reject }};
}}
function mkNode(tag) {{
  return {{
    tagName: String(tag || 'DIV').toUpperCase(),
    className: '',
    textContent: '',
    hidden: false,
    disabled: false,
    dataset: {{}},
    attrs: {{}},
    children: [],
    contains() {{ return false; }},
    get childElementCount() {{ return this.children.length; }},
    setAttribute(k, v) {{ this.attrs[k] = String(v); }},
    addEventListener() {{}},
    append(...xs) {{ for (const x of xs) if (x && typeof x === 'object') this.children.push(x); }},
    replaceChildren(...xs) {{ this.children = xs.filter(x => x && typeof x === 'object'); }},
  }};
}}
const bar = mkNode('div');
bar.hidden = true;
const queue = [];
let getCalls = 0;

function makeDetail(rbStatus, replyId, preview) {{
  return {{
    ok: true,
    id: 'question:12',
    source_kind: 'person_question',
    source_id: 12,
    what_and_why: {{ title: '안건 12' }},
    options_and_recommendation: {{ options: ['진행', '중단'], recommend: '진행' }},
    re_brief_status: {{
      status: rbStatus,
      request_message_id: 28,
      room_id: 'direct:hunter',
      target_bot_id: 'hunter',
      reply_message_id: replyId,
      reply_preview: preview || '',
    }},
    fence: {{ state: 'open', revision_token: 'rev-' + (replyId || 0), can_decide: true }},
  }};
}}

const ctx = {{
  window: {{}},
  URLSearchParams,
  Math,
  Date,
  document: {{
    activeElement: null,
    createElement: (t) => mkNode(t),
    createTextNode: (t) => ({{ text: String(t) }}),
  }},
  $: (id) => (id === 'ktmDecisionBar' ? bar : null),
  execStr: (v) => (v == null ? '' : String(v)),
  execNum: (v) => Number(v) || 0,
  execT: (ko) => ko,
  execEl: (tag, cls, txt) => {{ const n = mkNode(tag); n.className = cls || ''; if (txt != null) n.textContent = String(txt); return n; }},
  execBtn: (cls, txt) => {{ const n = mkNode('button'); n.className = cls || ''; n.textContent = String(txt || ''); return n; }},
  api: () => {{
    getCalls += 1;
    const d = queue.shift();
    if (!d) throw new Error('unexpected api call #' + getCalls);
    return d.promise;
  }},
}};
ctx.window = ctx;
vm.runInNewContext(src, ctx);

(async () => {{
  // Initial load: pending_reply (req=28, target=hunter, room=direct:hunter)
  const dInit = mkDeferred();
  queue.push(dInit);
  const pInit = ctx.syncKtmDecisionBarForRoom('direct:hunter', 'question:12');
  dInit.resolve(makeDetail('pending_reply', null, ''));
  await pInit;
  const callsAfterInit = getCalls;

  // 1) Unrelated same-bot message + foreign sender + wrong room + late reply to OLD req #27 + plain canonicalId mention -> ZERO GETs!
  ctx.maybeRefreshKtmDecisionBarOnRoomMessages('direct:hunter', [
    {{ id: 29, room_id: 'direct:hunter', from_id: 'hunter', reply_to_id: null, text: '전혀 다른 업무 진행 상황: 서버 메모리 정상입니다.' }},
    {{ id: 30, room_id: 'direct:hunter', from_id: 'human-1', reply_to_id: 28, text: '다른 발신자 답글' }},
    {{ id: 31, room_id: 'direct:other', from_id: 'hunter', reply_to_id: 28, text: '다른 방 답글' }},
    {{ id: 32, room_id: 'direct:hunter', from_id: 'hunter', reply_to_id: null, text: 'question:120 다른 안건 번호' }},
    {{ id: 321, room_id: 'direct:hunter', from_id: 'hunter', reply_to_id: 27, text: '[question:12] #28 오래된 첫번째 요청(#27) 답글' }},
    {{ id: 322, room_id: 'direct:hunter', from_id: 'hunter', reply_to_id: null, text: '[question:12] 최신 요청번호 없는 임의 언급' }},
  ]);
  const callsAfterUnrelated = getCalls - callsAfterInit;

  // 2) Correlated reply #33 arrives -> GET #1 fails (network error) -> watermark MUST NOT advance -> retry succeeds!
  const dFail = mkDeferred();
  queue.push(dFail);
  ctx.maybeRefreshKtmDecisionBarOnRoomMessages('direct:hunter', [
    {{ id: 33, room_id: 'direct:hunter', from_id: 'hunter', reply_to_id: 28, text: '재브리핑 1차 답장' }},
  ]);
  dFail.reject(new Error('network_blip'));
  await new Promise(r => setTimeout(r, 0));
  const watermarkAfterFail = ctx.ktmDecisionState.lastRefreshMsgId;

  const dRetryOk = mkDeferred();
  queue.push(dRetryOk);
  ctx.maybeRefreshKtmDecisionBarOnRoomMessages('direct:hunter', [
    {{ id: 33, room_id: 'direct:hunter', from_id: 'hunter', reply_to_id: 28, text: '재브리핑 1차 답장' }},
  ]);
  dRetryOk.resolve(makeDetail('replied', 33, '재브리핑 1차 답장'));
  await new Promise(r => setTimeout(r, 0));
  const afterRetry = {{
    status: ctx.ktmDecisionState.detail?.re_brief_status?.status,
    replyId: ctx.ktmDecisionState.detail?.re_brief_status?.reply_message_id,
    watermark: ctx.ktmDecisionState.lastRefreshMsgId,
  }};

  // 3) Same-room race: event #34 starts GET A (slow), event #35 starts GET B (fast) -> GET B commits #35, late GET A MUST NOT overwrite #35!
  const dSlow34 = mkDeferred();
  const dFast35 = mkDeferred();
  queue.push(dSlow34, dFast35);
  ctx.maybeRefreshKtmDecisionBarOnRoomMessages('direct:hunter', [
    {{ id: 34, room_id: 'direct:hunter', from_id: 'hunter', reply_to_id: 28, text: '재브리핑 정정 1' }},
  ]);
  ctx.maybeRefreshKtmDecisionBarOnRoomMessages('direct:hunter', [
    {{ id: 35, room_id: 'direct:hunter', from_id: 'hunter', reply_to_id: 28, text: '재브리핑 최신 정정 2' }},
  ]);
  dFast35.resolve(makeDetail('replied', 35, '재브리핑 최신 정정 2'));
  await new Promise(r => setTimeout(r, 0));
  dSlow34.resolve(makeDetail('replied', 34, '재브리핑 정정 1'));
  await new Promise(r => setTimeout(r, 0));
  const afterLate34 = {{
    replyId: ctx.ktmDecisionState.detail?.re_brief_status?.reply_message_id,
    preview: ctx.ktmDecisionState.detail?.re_brief_status?.reply_preview,
    watermark: ctx.ktmDecisionState.lastRefreshMsgId,
  }};

  console.log(JSON.stringify({{ callsAfterUnrelated, watermarkAfterFail, afterRetry, afterLate34 }}));
}})().catch(err => {{ console.error(err); process.exit(1); }});
"""
        res = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=15)
        self.assertEqual(res.returncode, 0, f"Node VM harness failed:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}")
        out = json.loads(res.stdout.strip())
        self.assertEqual(out["callsAfterUnrelated"], 0)
        self.assertEqual(out["watermarkAfterFail"], 0)
        self.assertEqual(out["afterRetry"]["status"], "replied")
        self.assertEqual(out["afterRetry"]["replyId"], 33)
        self.assertEqual(out["afterRetry"]["watermark"], 33)
        self.assertEqual(out["afterLate34"]["replyId"], 35)
        self.assertIn("최신 정정 2", out["afterLate34"]["preview"])
        self.assertEqual(out["afterLate34"]["watermark"], 35)

    def test_06_real_chrome_cross_room_race_e2e(self) -> None:
        """Real headless Chrome CDP test wrapping window.fetch with deferred promises to prove:
        - Switching Room A -> Room B hides/clears #ktmDecisionBar immediately while B GETs are delayed.
        - Submitting on B then switching to Room C before B POST finishes keeps Room C intact after late B response.
        """
        chrome = _find_chrome()
        if not chrome:
            self.skipTest("Chrome/Chromium not installed")

        # Seed two fresh open questions specifically for live Chrome race check (Q_race_b & Q_race_c)
        conn = sqlite3.connect(self.db_path)
        now_iso = "2026-12-31T05:30:00.000Z"
        cur = conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, task_id, state, title, question, situation, raised,
                options_json, source_room_id, created_at)
               VALUES ('default', 'queue:race-b', 'queue', ?, NULL, 'open',
                       '교차방 레이스 안건 B', 'B를 진행할까요?', '레이스 검증용 B', '원문 B',
                       '["진행","보류"]', 'direct:race-b', ?)""",
            (self.hunter_id, now_iso),
        )
        q_race_b = cur.lastrowid
        cur = conn.execute(
            """INSERT INTO person_questions
               (hub_id, key, source, bot_id, task_id, state, title, question, situation, raised,
                options_json, source_room_id, created_at)
               VALUES ('default', 'queue:race-c', 'queue', ?, NULL, 'open',
                       '교차방 레이스 안건 C', 'C를 진행할까요?', '레이스 검증용 C', '원문 C',
                       '["승인","보류"]', 'direct:race-c', ?)""",
            (self.hunter_id, now_iso),
        )
        q_race_c = cur.lastrowid
        conn.commit()
        conn.close()

        script = f"""
const base = {json.dumps(self.base)};
const token = {json.dumps(self.hub_token)};
const qA = "question:{self.q_shared_a_id}";
const qB = "question:{q_race_b}";
const qC = "question:{q_race_c}";
const out = {{}};

async function waitFor(fn, timeoutMs = 8000) {{
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {{
    const val = fn();
    if (val) return val;
    await new Promise(r => setTimeout(r, 40));
  }}
  throw new Error("timeout waiting for condition");
}}

const authRes = await fetch(base + "/api/auth/session", {{
  method: "POST",
  headers: {{ Authorization: "Bearer " + token, "Content-Type": "application/json" }},
  body: "{{}}",
  credentials: "include",
}});
if (!authRes.ok) throw new Error("session mint failed");

// Install deterministic fetch gate (entered / release / done promises — ZERO fixed sleeps!)
const origFetch = window.fetch.bind(window);
const gates = new Map();
function holdOnce(substr) {{
  let release, markEntered, markDone;
  const gate = new Promise(r => {{ release = r; }});
  const entered = new Promise(r => {{ markEntered = r; }});
  const done = new Promise(r => {{ markDone = r; }});
  gates.set(substr, {{ gate, markEntered, markDone }});
  return {{
    entered,
    done,
    release: () => {{ gates.delete(substr); release(); }},
  }};
}}
window.fetch = async (input, init) => {{
  const u = typeof input === 'string' ? input : String(input && input.url || '');
  let matched = null;
  for (const [k, entry] of gates.entries()) {{
    if (u.includes(k)) {{
      matched = entry;
      break;
    }}
  }}
  if (matched) {{
    matched.markEntered();
    await matched.gate;
    try {{
      return await origFetch(input, init);
    }} finally {{
      matched.markDone();
    }}
  }}
  return origFetch(input, init);
}};

// 1) Render Room A -> qA
await window.syncKtmDecisionBarForRoom('direct:A', qA);
await waitFor(() => document.getElementById('ktmDecisionBar')?.dataset.ktmDecisionId === qA);
out.aVisible = !document.getElementById('ktmDecisionBar').hidden;

// 2) Hold Room B list GET + detail GET -> switch to Room B -> verify bar is hidden & empty immediately!
const bListGate = holdOnce('room_id=direct%3Arace-b');
const bDetailGate = holdOnce(encodeURIComponent(qB));
const syncBP = window.syncKtmDecisionBarForRoom('direct:race-b');
await bListGate.entered;
const bar = document.getElementById('ktmDecisionBar');
out.duringBListHidden = bar.hidden;
out.duringBListBtns = bar.querySelectorAll('button').length;
out.duringBListDomId = bar.dataset.ktmDecisionId || '';

bListGate.release();
await bDetailGate.entered;
out.duringBDetailHidden = bar.hidden;
out.duringBDetailBtns = bar.querySelectorAll('button').length;
out.duringBDetailDomId = bar.dataset.ktmDecisionId || '';

bDetailGate.release();
await syncBP;
await waitFor(() => bar.dataset.ktmDecisionId === qB && !bar.hidden);
out.bRendered = bar.dataset.ktmDecisionId === qB;

// 3) Hold B POST /act -> click submit + confirm on B -> switch to Room C while B POST is pending -> release B POST late!
const bPostGate = holdOnce(encodeURIComponent(qB) + '/act');
bar.querySelector('[data-ktm-dec-opt="진행"]').click();
bar.querySelector('[data-ktm-dec-submit="1"]').click();
await waitFor(() => bar.querySelector('[data-ktm-dec-confirm="1"]'));
bar.querySelector('[data-ktm-dec-confirm="1"]').click();
await bPostGate.entered;

// Switch to Room C while B POST is still in-flight
await window.syncKtmDecisionBarForRoom('direct:race-c', qC);
await waitFor(() => bar.dataset.ktmDecisionId === qC && !bar.hidden);
out.cRenderedWhileBPending = bar.dataset.ktmDecisionId === qC;

// Now release B POST late and wait deterministically for POST + client inFlight cleanup to settle
bPostGate.release();
await bPostGate.done;
await waitFor(() => !window.ktmDecisionState.inFlightDecisions[qB]);
out.afterLateBDomId = bar.dataset.ktmDecisionId || '';
out.afterLateBDomState = bar.dataset.ktmDecisionState || '';
out.afterLateBTitle = bar.querySelector('.ktm-dec-title')?.textContent || '';
out.afterLateBFeedback = window.ktmDecisionState.feedback;
out.afterLateBBusy = window.ktmDecisionState.busy;
return out;
"""
        cdp_port = _free_port()
        profile_dir = tempfile.mkdtemp(prefix="chrome-500-race-")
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
      const r = await send("Runtime.evaluate", { expression: "typeof window.syncKtmDecisionBarForRoom === 'function'", returnByValue: true });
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
            res = subprocess.run(["bun", "-e", runner, ws_url, script], capture_output=True, text=True, timeout=30)
            self.assertEqual(res.returncode, 0, f"Chrome CDP race test failed:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}")
            data = json.loads(res.stdout.strip())
            self.assertTrue(data["aVisible"])
            self.assertTrue(data["duringBListHidden"])
            self.assertEqual(data["duringBListBtns"], 0)
            self.assertEqual(data["duringBListDomId"], "")
            self.assertTrue(data["duringBDetailHidden"])
            self.assertEqual(data["duringBDetailBtns"], 0)
            self.assertEqual(data["duringBDetailDomId"], "")
            self.assertTrue(data["bRendered"])
            self.assertTrue(data["cRenderedWhileBPending"])
            self.assertEqual(data["afterLateBDomId"], f"question:{q_race_c}")
            self.assertEqual(data["afterLateBDomState"], "open")
            self.assertIn("안건 C", data["afterLateBTitle"])
            self.assertIsNone(data["afterLateBFeedback"])
            self.assertFalse(data["afterLateBBusy"])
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
