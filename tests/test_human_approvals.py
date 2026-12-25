from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import peers_client

BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-human-approvals-token"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for(predicate, timeout: float = 8.0, interval: float = 0.05, description: str = "condition"):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            result = predicate()
            if result:
                return result
        except Exception:
            pass
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {description}")


class LiveBrokerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        env = os.environ.copy()
        env.update(
            {
                "CLAUDE_PEERS_PORT": str(self.port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(self.root / "peers.db"),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
            }
        )
        self.broker = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_for(self._health_ok, timeout=8.0, description="broker health")
        self.ids = {
            "human": self._create_peer("Owner", "human"),
            "bot_a": self._create_peer("BotA", "bot"),
            "bot_b": self._create_peer("BotB", "bot"),
        }

    def tearDown(self) -> None:
        if self.broker.poll() is None:
            self.broker.terminate()
            try:
                self.broker.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.broker.kill()
                self.broker.wait(timeout=2)
        self.tmp.cleanup()

    def _health_ok(self) -> bool:
        try:
            with urllib.request.urlopen(f"{self.base}/health", timeout=0.4) as resp:
                return resp.status == 200
        except Exception:
            return False

    def _req(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        expected: int | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict]:
        req_headers = {"Authorization": f"Bearer {TOKEN}"}
        if headers:
            req_headers.update(headers)
        data = None
        if body is not None:
            req_headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=7) as resp:
                payload = json.loads(resp.read().decode("utf-8") or "{}")
                status = resp.status
        except urllib.error.HTTPError as exc:
            payload = json.loads(exc.read().decode("utf-8") or "{}")
            status = exc.code
        if expected is not None:
            self.assertEqual(status, expected, payload)
        return status, payload

    def _create_peer(self, alias: str, role: str) -> str:
        _, payload = self._req(
            "POST",
            "/api/peers",
            {"alias": alias, "kind": "peer", "role": role, "summary": f"{alias} test peer"},
            expected=201,
        )
        return str(payload["id"])

    def _create_approval(self, title: str = "배포 진행해도 될까요?", summary: str = "검수 완료", room: str = "", options: list[str] | None = None, choices: list[str] | None = None) -> dict:
        body: dict[str, object] = {
            "requester_id": self.ids["bot_a"],
            "title": title,
            "summary": summary,
        }
        if room:
            body["source_room_id"] = room
        if options is not None:
            body["options"] = options
        if choices is not None:
            body["choices"] = choices
        status, payload = self._req("POST", "/api/approvals", body)
        self.assertEqual(status, 201, payload)
        return payload["approval"]

    def _messages(self) -> list[dict]:
        _, payload = self._req("GET", "/api/messages?limit=200", expected=200)
        return payload.get("messages", [])

    def _send_peer_message(self, text: str, room_id: str, to_id: str | None = None) -> dict:
        return self._req(
            "POST",
            "/send-message",
            {
                "from_id": self.ids["bot_a"],
                "to_id": to_id or self.ids["bot_b"],
                "text": text,
                "room_id": room_id,
            },
            expected=200,
        )[1]

    def test_rest_create_list_snapshot_and_exact_relay_text(self) -> None:
        approval = self._create_approval(room="peer:rest-source")
        self.assertEqual(approval["status"], "pending")
        self.assertEqual(approval["requester_id"], self.ids["bot_a"])
        self.assertEqual(approval["target_human_id"], self.ids["human"])
        self.assertIsInstance(approval["relay_message_id"], int)

        _, listing = self._req("GET", "/api/approvals?status=pending&limit=50", expected=200)
        self.assertTrue(listing["ok"])
        self.assertEqual(listing["pending_count"], 1)
        self.assertEqual([row["id"] for row in listing["approvals"]], [approval["id"]])

        _, snap = self._req("GET", "/api/snapshot", expected=200)
        self.assertIn("approvals", snap)
        self.assertEqual(snap["pending_approvals_count"], 1)
        self.assertEqual(snap["approvals"][0]["id"], approval["id"])

        relay = next(m for m in self._messages() if m["id"] == approval["relay_message_id"])
        expected = (
            f"[승인요청 #{approval['id']}] 배포 진행해도 될까요?\n"
            f"요청한 봇: {approval['requester_alias']}\n"
            "검수 완료\n\n"
            "[선택지]\n"
            "- ✅ 승인\n"
            "- ❌ 거절"
        )
        self.assertEqual(relay["text"], expected)
        self.assertEqual(relay["from_id"], "hubbot")
        self.assertEqual(relay["to_id"], self.ids["human"])
        self.assertEqual(relay["room_id"], "direct:hubbot")

    def test_rest_create_approval_with_task_id_routes_card_and_relay_to_task_room(self) -> None:
        _, created_task = self._req(
            "POST",
            "/api/tasks",
            {"title": "Issue #250 태스크 승인", "description": "task 결속 승인 검증"},
            expected=201,
        )
        task_id = int(created_task["task"]["id"])
        task_room = f"task:{task_id}"

        # Case 1: source_room_id omitted -> task:<id>
        _, payload = self._req(
            "POST",
            "/api/approvals",
            {
                "requester_id": self.ids["bot_a"],
                "title": "태스크 결속 승인 (방 미지정)",
                "summary": "task_id만 전달",
                "task_id": task_id,
            },
            expected=201,
        )
        approval = payload["approval"]
        self.assertEqual(approval["source_room_id"], task_room)
        self.assertEqual(approval["source_room_label"], "Issue #250 태스크 승인")
        self.assertEqual(approval["relay_room_id"], task_room)
        relay = next(m for m in self._messages() if m["id"] == approval["relay_message_id"])
        self.assertEqual(relay["room_id"], task_room)

        # Case 2: explicit direct:hubbot still promotes to task:<id> (never a 1:1 DM room)
        _, payload2 = self._req(
            "POST",
            "/api/approvals",
            {
                "requester_id": self.ids["bot_a"],
                "title": "태스크 결속 승인 (direct:hubbot)",
                "summary": "direct:hubbot이어도 task로 승격",
                "source_room_id": "direct:hubbot",
                "task_id": task_id,
            },
            expected=201,
        )
        approval2 = payload2["approval"]
        self.assertEqual(approval2["source_room_id"], task_room)
        self.assertEqual(approval2["relay_room_id"], task_room)
        relay2 = next(m for m in self._messages() if m["id"] == approval2["relay_message_id"])
        self.assertEqual(relay2["room_id"], task_room)

        # Case 3: explicit task/grp source_room_id wins over task_id
        _, payload3 = self._req(
            "POST",
            "/api/approvals",
            {
                "requester_id": self.ids["bot_a"],
                "title": "명시적 그룹방 유지",
                "summary": "grp 명시",
                "source_room_id": "grp:keep-me",
                "task_id": task_id,
            },
            expected=201,
        )
        approval3 = payload3["approval"]
        self.assertEqual(approval3["source_room_id"], "grp:keep-me")
        self.assertEqual(approval3["relay_room_id"], "grp:keep-me")

        # GET /api/approvals and /api/snapshot serialize the same relay_room_id
        _, listing = self._req("GET", "/api/approvals?status=pending&limit=100", expected=200)
        by_id = {row["id"]: row for row in listing["approvals"]}
        self.assertEqual(by_id[approval["id"]]["relay_room_id"], task_room)
        self.assertEqual(by_id[approval2["id"]]["relay_room_id"], task_room)

        _, snap = self._req("GET", "/api/snapshot", expected=200)
        snap_by_id = {row["id"]: row for row in snap["approvals"]}
        self.assertEqual(snap_by_id[approval["id"]]["relay_room_id"], task_room)
        self.assertEqual(snap_by_id[approval2["id"]]["relay_room_id"], task_room)

    def test_create_and_decide_hubbot_virtual_requester_direct_room(self) -> None:
        status, payload = self._req(
            "POST",
            "/api/approvals",
            {
                "requester_id": "hubbot",
                "title": "HubBot 결정 카드 (direct)",
                "summary": "가상 발신자 승인",
                "source_room_id": "direct:hubbot",
            },
        )
        self.assertEqual(status, 201, payload)
        approval = payload["approval"]
        self.assertEqual(approval["requester_id"], "hubbot")
        self.assertEqual(approval["requester_alias"], "허브봇")
        self.assertEqual(approval["source_room_id"], "direct:hubbot")
        self.assertEqual(approval["relay_room_id"], "direct:hubbot")
        relay = next(m for m in self._messages() if m["id"] == approval["relay_message_id"])
        self.assertEqual(relay["room_id"], "direct:hubbot")
        self.assertEqual(relay["from_id"], "hubbot")
        self.assertEqual(relay["from_alias"], "허브봇")

        _, decided = self._req(
            "POST",
            f"/api/approvals/{approval['id']}/decide",
            {"decision": "approved", "note": "좋아요", "decided_by": self.ids["human"]},
            expected=200,
        )
        self.assertEqual(decided["ok"], True)
        self.assertEqual(decided["approval"]["status"], "approved")
        reply = next(m for m in self._messages() if m["id"] == decided["message_id"])
        self.assertEqual(reply["room_id"], "direct:hubbot")
        self.assertEqual(reply["to_id"], "hubbot")
        self.assertEqual(reply["reply_to_id"], approval["relay_message_id"])
        self.assertIn("승인 완료", reply["text"])

    def test_create_and_decide_hubbot_virtual_requester_task_room(self) -> None:
        _, created_task = self._req(
            "POST",
            "/api/tasks",
            {"title": "HubBot 승인 태스크", "description": "task 결속 승인 검증"},
            expected=201,
        )
        task_id = int(created_task["task"]["id"])
        task_room = f"task:{task_id}"
        status, payload = self._req(
            "POST",
            "/api/approvals",
            {
                "requester_id": "  HuBbOt  ",
                "title": "HubBot 결정 카드 (task)",
                "summary": "task 결속 승인",
                "source_room_id": "direct:hubbot",
                "task_id": task_id,
            },
        )
        self.assertEqual(status, 201, payload)
        approval = payload["approval"]
        self.assertEqual(approval["requester_id"], "hubbot")
        self.assertEqual(approval["source_room_id"], task_room)
        self.assertEqual(approval["relay_room_id"], task_room)
        relay = next(m for m in self._messages() if m["id"] == approval["relay_message_id"])
        self.assertEqual(relay["room_id"], task_room)

        _, decided = self._req(
            "POST",
            f"/api/approvals/{approval['id']}/decide",
            {"decision": "rejected", "decided_by": self.ids["human"]},
            expected=200,
        )
        self.assertEqual(decided["approval"]["status"], "rejected")
        reply = next(m for m in self._messages() if m["id"] == decided["message_id"])
        self.assertEqual(reply["room_id"], task_room)
        self.assertEqual(reply["to_id"], "hubbot")
        self.assertEqual(reply["reply_to_id"], approval["relay_message_id"])

    def test_create_approval_unknown_requester_still_404(self) -> None:
        status, payload = self._req(
            "POST",
            "/api/approvals",
            {
                "requester_id": "nonexistent-peer",
                "title": "미존재 발신자",
                "summary": "404 검증",
            },
        )
        self.assertEqual(status, 404, payload)
        self.assertEqual(payload.get("error"), "peer_not_found")

    def test_decide_approved_rejected_revised_and_one_way_transition(self) -> None:
        approved = self._create_approval(title="승인 케이스")
        _, payload = self._req(
            "POST",
            f"/api/approvals/{approved['id']}/decide",
            {"decision": "approved", "note": "진행하세요", "decided_by": self.ids["human"]},
            expected=200,
        )
        self.assertEqual(payload["approval"]["status"], "approved")
        self.assertEqual(payload["approval"]["decision_note"], "진행하세요")
        self.assertEqual(payload["approval"]["decided_by"], self.ids["human"])
        reply = next(m for m in self._messages() if m["id"] == payload["message_id"])
        self.assertEqual(reply["text"], f"✅ [승인 완료 #{approved['id']}] 승인 케이스\n진행하세요")
        self.assertEqual(reply["to_id"], self.ids["bot_a"])
        self.assertEqual(reply["room_id"], f"direct:{self.ids['bot_a']}")
        self.assertIsNone(reply["reply_to_id"])

        _, repeat = self._req(
            "POST",
            f"/api/approvals/{approved['id']}/decide",
            {"decision": "rejected", "decided_by": self.ids["human"]},
            expected=409,
        )
        self.assertEqual(repeat["error"], "already_decided")

        rejected = self._create_approval(title="거절 케이스")
        _, payload = self._req(
            "POST",
            f"/api/approvals/{rejected['id']}/decide",
            {"decision": "rejected", "decided_by": self.ids["human"]},
            expected=200,
        )
        self.assertEqual(payload["approval"]["status"], "rejected")
        reply = next(m for m in self._messages() if m["id"] == payload["message_id"])
        self.assertEqual(reply["text"], f"❌ [거절됨 #{rejected['id']}] 거절 케이스")

        revised = self._create_approval(title="수정 케이스")
        self._req(
            "POST",
            f"/api/approvals/{revised['id']}/decide",
            {"decision": "revised", "decided_by": self.ids["human"]},
            expected=400,
        )
        _, payload = self._req(
            "POST",
            f"/api/approvals/{revised['id']}/decide",
            {"decision": "revised", "note": "범위를 줄여서 다시 요청", "decided_by": self.ids["human"]},
            expected=200,
        )
        self.assertEqual(payload["approval"]["status"], "revised")
        reply = next(m for m in self._messages() if m["id"] == payload["message_id"])
        self.assertEqual(reply["text"], f"💬 [수정 지시 #{revised['id']}] 수정 케이스\n범위를 줄여서 다시 요청")

    def test_explicit_options_create_relay_and_decide_selected_option(self) -> None:
        approval = self._create_approval(
            title="Archil 제출용 YouTube 채널 선택",
            summary="어느 채널로 제출할까요?",
            options=[" 인플로(추천) ", "새 Dongkyoo Kwak 채널", "참살빵 TV", "인플로(추천)"],
        )
        self.assertEqual(approval["status"], "pending")
        # Explicit options are trimmed + deduped (order-preserving) on write.
        self.assertEqual(approval["options"], ["인플로(추천)", "새 Dongkyoo Kwak 채널", "참살빵 TV"])
        self.assertIsNone(approval["selected_option"])

        relay = next(m for m in self._messages() if m["id"] == approval["relay_message_id"])
        self.assertEqual(
            relay["text"],
            f"[승인요청 #{approval['id']}] Archil 제출용 YouTube 채널 선택\n"
            f"요청한 봇: {approval['requester_alias']}\n"
            "어느 채널로 제출할까요?\n\n"
            "[선택지]\n"
            "- 인플로(추천)\n"
            "- 새 Dongkyoo Kwak 채널\n"
            "- 참살빵 TV",
        )

        # selected_option alone (decision omitted) defaults to 'approved'.
        _, payload = self._req(
            "POST",
            f"/api/approvals/{approval['id']}/decide",
            {"selected_option": "인플로(추천)", "decided_by": self.ids["human"]},
            expected=200,
        )
        decided = payload["approval"]
        self.assertEqual(decided["status"], "approved")
        self.assertEqual(decided["selected_option"], "인플로(추천)")
        self.assertEqual(decided["decision_note"], "인플로(추천)")
        reply = next(m for m in self._messages() if m["id"] == payload["message_id"])
        self.assertEqual(reply["text"], f"✅ [승인 완료 #{approval['id']}] 선택: 인플로(추천)\n요청: Archil 제출용 YouTube 채널 선택")
        self.assertEqual(reply["to_id"], self.ids["bot_a"])
        self.assertEqual(reply["room_id"], f"direct:{self.ids['bot_a']}")
        # Quoting HubBot's card would route the bot's answer to HubBot's room.
        self.assertIsNone(reply["reply_to_id"])

    def test_decide_selected_option_with_note_combines_decision_note(self) -> None:
        approval = self._create_approval(title="채널 결정", summary="", options=["A안", "B안"])
        _, payload = self._req(
            "POST",
            f"/api/approvals/{approval['id']}/decide",
            {"decision": "approved", "selected_option": "B안", "note": "진행하세요", "decided_by": self.ids["human"]},
            expected=200,
        )
        self.assertEqual(payload["approval"]["selected_option"], "B안")
        self.assertEqual(payload["approval"]["decision_note"], "B안 — 진행하세요")
        reply = next(m for m in self._messages() if m["id"] == payload["message_id"])
        self.assertEqual(reply["text"], f"✅ [승인 완료 #{approval['id']}] 선택: B안\n진행하세요\n요청: 채널 결정")

    def test_decide_selected_option_rejects_mismatch_and_missing_options(self) -> None:
        multi = self._create_approval(title="다중 선택", summary="", options=["X", "Y"])
        classic = self._create_approval(title="일반 승인", summary="일반 카드")
        self.assertEqual(classic["options"], [])

        # Option that does not match approval.options -> 400 invalid_option
        _, mismatch = self._req(
            "POST",
            f"/api/approvals/{multi['id']}/decide",
            {"selected_option": "없는 옵션", "decided_by": self.ids["human"]},
            expected=400,
        )
        self.assertEqual(mismatch["error"], "invalid_option")

        # selected_option on an approval with options.length < 2 -> 400 invalid_option
        _, no_options = self._req(
            "POST",
            f"/api/approvals/{classic['id']}/decide",
            {"selected_option": "아무거나", "decided_by": self.ids["human"]},
            expected=400,
        )
        self.assertEqual(no_options["error"], "invalid_option")

        # Non-string selected_option -> 400 invalid_option
        _, non_string = self._req(
            "POST",
            f"/api/approvals/{multi['id']}/decide",
            {"selected_option": 3, "decided_by": self.ids["human"]},
            expected=400,
        )
        self.assertEqual(non_string["error"], "invalid_option")

        # Explicitly invalid decision alongside selected_option still 400s.
        _, bad_decision = self._req(
            "POST",
            f"/api/approvals/{multi['id']}/decide",
            {"decision": "maybe", "selected_option": "X", "decided_by": self.ids["human"]},
            expected=400,
        )
        self.assertEqual(bad_decision["error"], "invalid_decision")

        # Spoofing guards stay untouched even when selected_option is present.
        _, spoofed = self._req(
            "POST",
            f"/api/approvals/{multi['id']}/decide",
            {"selected_option": "X", "decided_by": self.ids["bot_a"]},
            expected=403,
        )
        self.assertEqual(spoofed["error"], "human_only")

        # The classic card is still decidable without selected_option (verbatim flow).
        _, ok = self._req(
            "POST",
            f"/api/approvals/{classic['id']}/decide",
            {"decision": "approved", "note": "그대로 진행", "decided_by": self.ids["human"]},
            expected=200,
        )
        self.assertEqual(ok["approval"]["status"], "approved")
        self.assertIsNone(ok["approval"]["selected_option"])

    def test_create_approval_invalid_options_count_and_type(self) -> None:
        for bad_options in (["only-one"], ["1", "2", "3", "4", "5", "6", "7"], "not-an-array", 42):
            with self.subTest(bad_options=bad_options):
                _, payload = self._req(
                    "POST",
                    "/api/approvals",
                    {"requester_id": self.ids["bot_a"], "title": "잘못된 옵션", "summary": "", "options": bad_options},
                    expected=400,
                )
                self.assertEqual(payload["error"], "invalid_options")

        # Empty explicit array falls through to conservative inference (no error).
        empty = self._create_approval(title="빈 옵션", summary="일반 요약입니다", options=[])
        self.assertEqual(empty["options"], [])

        # `choices` alias is accepted identically.
        aliased = self._create_approval(title="별칭 테스트", summary="", choices=["P", "Q"])
        self.assertEqual(aliased["options"], ["P", "Q"])

    def test_auto_extraction_ceo_three_way_choice_and_bulleted_non_choice(self) -> None:
        ceo_summary = (
            "1) 인플로(추천) — 채널 이미 구축되어 있어 바로 Archil 제출이 가능합니다\n"
            "2) 새 Dongkyoo Kwak 채널 — 브랜드 분리가 가능하지만 처음부터 구축해야 합니다\n"
            "3) 참살빵 TV — 기존 요리 중심 채널이라 Archil 주제와 어울리지 않을 수 있습니다"
        )
        extracted = self._create_approval(
            title="Archil 제출용 YouTube 채널 선택 (3지선다)",
            summary=ceo_summary,
        )
        self.assertEqual(
            extracted["options"],
            ["인플로(추천)", "새 Dongkyoo Kwak 채널", "참살빵 TV"],
        )
        relay = next(m for m in self._messages() if m["id"] == extracted["relay_message_id"])
        self.assertIn("[선택지]\n- 인플로(추천)\n- 새 Dongkyoo Kwak 채널\n- 참살빵 TV", relay["text"])

        # Non-choice bulleted summary must NOT false-positive into options.
        bulleted = self._create_approval(
            title="주간 배포 상태 보고",
            summary="- 파일 검수 완료\n- 링크 확인 완료\n- 배포 대기 중",
        )
        self.assertEqual(bulleted["options"], [])
        relay = next(m for m in self._messages() if m["id"] == bulleted["relay_message_id"])
        self.assertIn("[선택지]\n- ✅ 승인\n- ❌ 거절", relay["text"])

        # Numbered lines WITHOUT choice-question intent also stay classic.
        numbered = self._create_approval(
            title="배포 체크리스트",
            summary="1) 파일 검수\n2) 링크 확인\n3) 알림 발송",
        )
        self.assertEqual(numbered["options"], [])

    def test_legacy_null_options_json_row_lazily_infers_options(self) -> None:
        approval = self._create_approval(
            title="Archil 제출용 YouTube 채널 선택 (3지선다)",
            summary=(
                "1) 인플로(추천) — 채널 이미 구축되어 있어 바로 Archil 제출이 가능합니다\n"
                "2) 새 Dongkyoo Kwak 채널 — 브랜드 분리가 가능하지만 처음부터 구축해야 합니다\n"
                "3) 참살빵 TV — 기존 요리 중심 채널이라 Archil 주제와 어울리지 않을 수 있습니다"
            ),
        )
        self.assertEqual(len(approval["options"]), 3)
        with sqlite3.connect(self.root / "peers.db") as db:
            db.execute("UPDATE human_approvals SET options_json = NULL WHERE id = ?", (approval["id"],))

        _, listing = self._req("GET", "/api/approvals?status=all&limit=50", expected=200)
        row = next(a for a in listing["approvals"] if a["id"] == approval["id"])
        self.assertEqual(
            row["options"],
            ["인플로(추천)", "새 Dongkyoo Kwak 채널", "참살빵 TV"],
        )

        # A legacy multi-choice row is decidable through the lazily-inferred options.
        _, payload = self._req(
            "POST",
            f"/api/approvals/{approval['id']}/decide",
            {"selected_option": "참살빵 TV", "decided_by": self.ids["human"]},
            expected=200,
        )
        self.assertEqual(payload["approval"]["selected_option"], "참살빵 TV")
        reply = next(m for m in self._messages() if m["id"] == payload["message_id"])
        self.assertEqual(reply["text"], f"✅ [승인 완료 #{approval['id']}] 선택: 참살빵 TV\n요청: Archil 제출용 YouTube 채널 선택 (3지선다)")

    def test_decide_route_has_no_bare_alias_outside_api(self) -> None:
        approval = self._create_approval(title="경로 확인")
        # Security invariant: POST /approvals/:id/decide (bare, non-/api) must NOT exist.
        status, payload = self._req(
            "POST",
            f"/approvals/{approval['id']}/decide",
            {"decision": "approved", "decided_by": self.ids["human"]},
        )
        self.assertEqual(status, 404, payload)

    def test_mcp_request_approval_accepts_options(self) -> None:
        rpc = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "request_approval",
                "arguments": {
                    "title": "MCP 다중 선택 승인",
                    "summary": "MCP 경유 선택 카드",
                    "options": ["옵션 A", "옵션 B"],
                },
            },
        }
        _, payload = self._req("POST", f"/mcp?peer={self.ids['bot_a']}", rpc, expected=200)
        self.assertFalse(payload["result"]["isError"])
        data = json.loads(payload["result"]["content"][0]["text"])
        self.assertEqual(data["approval"]["options"], ["옵션 A", "옵션 B"])

        _, tools_payload = self._req(
            "POST",
            f"/mcp?peer={self.ids['bot_a']}",
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            expected=200,
        )
        tool = next(t for t in tools_payload["result"]["tools"] if t["name"] == "request_approval")
        self.assertIn("options", tool["inputSchema"]["properties"])
        self.assertEqual(tool["inputSchema"]["properties"]["options"]["type"], "array")

    def test_decide_rejects_bot_spoofing_in_body_and_headers(self) -> None:
        approval = self._create_approval(title="스푸핑 방지")
        for body, headers in [
            ({"decision": "approved", "decided_by": self.ids["bot_a"]}, None),
            (
                {"decision": "approved", "decided_by": self.ids["human"]},
                {"X-Peers-Id": self.ids["bot_a"]},
            ),
            (
                {"decision": "approved", "decided_by": self.ids["human"]},
                {"X-Peer-Id": self.ids["bot_a"]},
            ),
        ]:
            _, payload = self._req(
                "POST",
                f"/api/approvals/{approval['id']}/decide",
                body,
                expected=403,
                headers=headers,
            )
            self.assertEqual(payload["error"], "human_only")

        _, listing = self._req("GET", "/api/approvals?status=pending", expected=200)
        self.assertEqual(listing["approvals"][0]["id"], approval["id"])
        _, payload = self._req(
            "POST",
            f"/api/approvals/{approval['id']}/decide",
            {"decision": "approved", "decided_by": self.ids["human"]},
            expected=200,
        )
        self.assertEqual(payload["approval"]["status"], "approved")

    def test_mcp_request_approval_uses_bound_peer(self) -> None:
        rpc = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/list",
            "params": {},
        }
        _, tools_payload = self._req("POST", f"/mcp?peer={self.ids['bot_a']}", rpc, expected=200)
        tool_names = [tool["name"] for tool in tools_payload["result"]["tools"]]
        self.assertIn("request_approval", tool_names)

        rpc = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "request_approval",
                "arguments": {
                    "title": "MCP 승인 요청",
                    "summary": "MCP 경유 생성",
                    "source_room_id": "peer:mcp-source",
                },
            },
        }
        _, payload = self._req("POST", f"/mcp?peer={self.ids['bot_a']}", rpc, expected=200)
        self.assertFalse(payload["result"]["isError"])
        data = json.loads(payload["result"]["content"][0]["text"])
        approval = data["approval"]
        self.assertEqual(approval["requester_id"], self.ids["bot_a"])
        self.assertEqual(approval["source_room_id"], "peer:mcp-source")
        self.assertEqual(approval["status"], "pending")

    def test_mcp_request_approval_with_task_id_routes_to_task_room(self) -> None:
        _, created_task = self._req(
            "POST",
            "/api/tasks",
            {"title": "MCP task 결속 승인", "description": "MCP request_approval task_id 검증"},
            expected=201,
        )
        task_id = int(created_task["task"]["id"])
        task_room = f"task:{task_id}"

        _, tools_payload = self._req(
            "POST",
            f"/mcp?peer={self.ids['bot_a']}",
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            expected=200,
        )
        tool = next(t for t in tools_payload["result"]["tools"] if t["name"] == "request_approval")
        self.assertIn("task_id", tool["inputSchema"]["properties"])
        self.assertEqual(tool["inputSchema"]["properties"]["task_id"]["type"], "integer")

        rpc = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "request_approval",
                "arguments": {
                    "title": "MCP 태스크 승인",
                    "summary": "task_id로 결속",
                    "task_id": task_id,
                    "source_room_id": "direct:hubbot",
                },
            },
        }
        _, payload = self._req("POST", f"/mcp?peer={self.ids['bot_a']}", rpc, expected=200)
        self.assertFalse(payload["result"]["isError"], payload)
        data = json.loads(payload["result"]["content"][0]["text"])
        approval = data["approval"]
        self.assertEqual(approval["source_room_id"], task_room)
        self.assertEqual(approval["relay_room_id"], task_room)
        relay = next(m for m in self._messages() if m["id"] == approval["relay_message_id"])
        self.assertEqual(relay["room_id"], task_room)

    def test_peer_escalation_positive_negative_dedupe_and_direct_link(self) -> None:
        positive_one = "파일 확인 완료했고 지금은 대표님 승인 대기 중이야."
        positive_two = "지금은 발행하지 않고, 37호처럼 공개 등록할지 대표님 확인 중이야."
        self._send_peer_message(positive_one, "peer:approval-case-one")
        self._send_peer_message(positive_one, "peer:approval-case-one")
        self._send_peer_message(positive_two, "peer:approval-case-two")

        # PR-3b: verbal peer:* waiting mentions never auto-create approval cards;
        # they enqueue deduped approval_mention items into hubbot_briefing_items.
        _, listing = self._req("GET", "/api/approvals?status=pending", expected=200)
        self.assertEqual(len(listing["approvals"]), 0)
        _, briefing = self._req("GET", "/api/hubbot/internal/briefing-items", expected=200)
        mentions = [item for item in briefing["items"] if item["kind"] == "approval_mention"]
        self.assertEqual(len(mentions), 2)
        by_room = {row["source_room_id"]: row for row in mentions}
        self.assertIn("peer:approval-case-one", by_room)
        self.assertIn("peer:approval-case-two", by_room)

        for idx, negative in enumerate(
            [
                "대표님 승인 났어. 공개 등록 시작했어.",
                "대표님 확인 받았어. 이제 진행할게.",
                "CEO님이 지시하신 건이라 바로 진행해.",
            ]
        ):
            self._send_peer_message(negative, f"peer:approval-negative-{idx}")
        _, listing = self._req("GET", "/api/approvals?status=pending", expected=200)
        self.assertEqual(len(listing["approvals"]), 0)
        _, briefing = self._req("GET", "/api/hubbot/internal/briefing-items", expected=200)
        self.assertEqual(len([item for item in briefing["items"] if item["kind"] == "approval_mention"]), 2)

        direct_text = "[승인요청] 외부 공개 배포를 진행해도 될까요?\n세부 내용입니다."
        self._send_peer_message(direct_text, "", to_id="human")
        _, listing = self._req("GET", "/api/approvals?status=pending", expected=200)
        self.assertEqual(len(listing["approvals"]), 1)
        direct = next(row for row in listing["approvals"] if row["title"].startswith("외부 공개 배포"))
        self.assertEqual(direct["relay_room_id"], "direct:hubbot")
        source = next(m for m in self._messages() if m["id"] == direct["source_message_id"])
        self.assertEqual((source["from_id"], source["text"]), (self.ids["bot_a"], direct_text))
        matching_texts = [m for m in self._messages() if m["text"] == direct_text]
        self.assertEqual(len(matching_texts), 1, "direct [승인요청] must not be duplicated")

    def test_link_safety_static_verdicts_and_clean_url(self) -> None:
        def inspect(raw: str, label: str = "") -> dict:
            query = urllib.parse.urlencode({"url": raw, "label": label})
            _, payload = self._req("GET", f"/api/link-safety?{query}", expected=200)
            return payload

        def codes(payload: dict) -> set[str]:
            return {reason["code"] for reason in payload["reasons"]}

        js = inspect("javascript:alert(1)")
        self.assertEqual(js["risk"], "danger")
        self.assertIn("unsafe_scheme", codes(js))

        creds = inspect("https://user:pass@example.com/")
        self.assertEqual(creds["risk"], "danger")
        self.assertIn("embedded_credentials", codes(creds))

        for raw in ("http://127.0.0.1/admin", "http://169.254.169.254/latest/meta-data"):
            private = inspect(raw)
            self.assertEqual(private["risk"], "danger")
            self.assertIn("private_host", codes(private))
            self.assertEqual(private["probe_status"], "not_probed")

        punycode = inspect("https://xn--nxasmq6b.example/")
        self.assertEqual(punycode["risk"], "caution")
        self.assertIn("punycode_domain", codes(punycode))

        for raw in ("https://example.com/app.apk", "https://example.com/setup.exe"):
            executable = inspect(raw)
            self.assertEqual(executable["risk"], "danger")
            self.assertIn("executable_download", codes(executable))

        insecure = inspect("http://example.com/")
        self.assertEqual(insecure["risk"], "caution")
        self.assertIn("insecure_http", codes(insecure))

        shortener = inspect("https://bit.ly/example")
        self.assertEqual(shortener["risk"], "caution")
        self.assertIn("url_shortener", codes(shortener))

        mismatch = inspect("https://example.com/", label="https://evil.example/login")
        self.assertEqual(mismatch["risk"], "danger")
        self.assertIn("label_mismatch", codes(mismatch))

        clean = inspect("https://example.com/")
        self.assertEqual(clean["risk"], "safe")
        self.assertEqual(clean["reasons"], [])
        for key in (
            "ok",
            "url",
            "final_url",
            "host",
            "final_host",
            "scheme",
            "risk",
            "reasons",
            "redirect_count",
            "http_status",
            "content_type",
            "probe_status",
            "checked_at",
        ):
            self.assertIn(key, clean)

        # Trailing-dot private hosts must still classify as danger + not_probed
        for raw in ("http://localhost./", "https://printer.local./", "https://metadata.google.internal./"):
            trailing = inspect(raw)
            self.assertEqual(trailing["risk"], "danger")
            self.assertIn("private_host", codes(trailing))
            self.assertEqual(trailing["probe_status"], "not_probed")

        # Raw public IPv4 must be caution (raw_ip_host), not private_host
        raw_ip = inspect("https://1.2.3.4/path")
        self.assertIn("raw_ip_host", codes(raw_ip))
        self.assertNotIn("private_host", codes(raw_ip))

        # Unauthenticated requests to /api/approvals and /api/link-safety must be rejected (401)
        for unauth_path in ("/api/approvals", "/api/link-safety?url=https%3A%2F%2Fexample.com"):
            req = urllib.request.Request(f"{self.base}{unauth_path}", method="GET")
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=5.0)
            self.assertEqual(ctx.exception.code, 401)

    def test_unknown_header_rejected_and_dashboard_decider_allowed_and_system_note_suppressed(self) -> None:
        _, bot_a = self._req("POST", "/api/peers", {"alias": "BotAlpha", "role": "openbot"}, expected=201)
        _, bot_b = self._req("POST", "/api/peers", {"alias": "BotBeta", "role": "openbot"}, expected=201)
        _, human = self._req("POST", "/api/peers", {"alias": "CEO", "role": "human"}, expected=201)

        # system_note=true in peer:* must NOT trigger auto-escalation
        self._req(
            "POST",
            "/send-message",
            {
                "from_id": bot_b["id"],
                "to_id": bot_a["id"],
                "room_id": f"peer:{min(bot_a['id'], bot_b['id'])}:{max(bot_a['id'], bot_b['id'])}",
                "text": "지금 대표님 확인 중이야.",
                "system_note": True,
            },
            expected=200,
        )
        _, listed = self._req("GET", "/api/approvals", expected=200)
        self.assertEqual(listed["pending_count"], 0)

        # 3-minute direct-human-message dedupe suppresses redundant peer:* auto-escalation
        self._req(
            "POST",
            "/send-message",
            {
                "from_id": bot_b["id"],
                "to_id": human["id"],
                "room_id": f"direct:{bot_b['id']}",
                "text": "대표님, 39호 공개 등록할까요?",
            },
            expected=200,
        )
        self._req(
            "POST",
            "/send-message",
            {
                "from_id": bot_b["id"],
                "to_id": bot_a["id"],
                "room_id": f"peer:{min(bot_a['id'], bot_b['id'])}:{max(bot_a['id'], bot_b['id'])}",
                "text": "대표님 확인 중이야.",
            },
            expected=200,
        )
        _, listed2 = self._req("GET", "/api/approvals", expected=200)
        self.assertEqual(listed2["pending_count"], 0)

        # Create explicit approval; unknown X-Peers-Id header must 403, dashboard decider must 200
        _, created = self._req(
            "POST",
            "/api/approvals",
            {"requester_id": bot_a["id"], "title": "배포 승인", "summary": "확인 부탁"},
            expected=201,
        )
        ap_id = created["approval"]["id"]
        _, bad_hdr = self._req(
            "POST",
            f"/api/approvals/{ap_id}/decide",
            {"decision": "approved"},
            headers={"X-Peers-Id": "deleted-ghost-bot"},
            expected=403,
        )
        self.assertEqual(bad_hdr["error"], "human_only")

        _, ok_dash = self._req(
            "POST",
            f"/api/approvals/{ap_id}/decide",
            {"decision": "approved", "decided_by": "dashboard"},
            expected=200,
        )
        self.assertEqual(ok_dash["approval"]["status"], "approved")


    # --- Track 1: Interactive approval forms (Mode B & Mode C) ------------

    def _create_approval_body(self, body: dict, expected: int = 201) -> tuple[int, dict]:
        payload = {"requester_id": self.ids["bot_a"], **body}
        return self._req("POST", "/api/approvals", payload, expected=expected)

    def _decide(self, approval_id: int, body: dict, expected: int | None = None) -> tuple[int, dict]:
        payload = {"decided_by": self.ids["human"], **body}
        return self._req("POST", f"/api/approvals/{approval_id}/decide", payload, expected=expected)

    def test_mode_c_omitted_blank_optional_fields_round_trip(self) -> None:
        fields = [
            {"id": "memo", "label": "메모", "type": "text", "required": True},
            {"id": "qty", "label": "수량", "type": "number", "required": False},
            {"id": "day", "label": "날짜", "type": "date", "required": False},
            {"id": "at", "label": "시간", "type": "time", "required": False},
            {"id": "extra", "label": "추가 메모", "type": "textarea", "required": False},
            {
                "id": "env",
                "label": "환경",
                "type": "single_select",
                "required": False,
                "options": ["dev", "prod"],
            },
        ]
        _, created = self._create_approval_body(
            {"title": "선택 입력 검증", "summary": "", "fields": fields}
        )
        _, decided = self._decide(
            created["approval"]["id"],
            {"decision": "approved", "answers": {"memo": "확인"}},
            expected=200,
        )
        self.assertEqual(decided["approval"]["answers"], {"memo": "확인"})

        _, created_bad = self._create_approval_body(
            {"title": "빈 문자열 거부", "summary": "", "fields": fields}
        )
        _, bad = self._decide(
            created_bad["approval"]["id"],
            {"decision": "approved", "answers": {"memo": "확인", "qty": "", "day": "", "at": ""}},
            expected=400,
        )
        self.assertEqual(bad["error"], "invalid_answers")

    def test_internal_context_requires_input_flag_normal_and_repeated_compaction(self) -> None:
        _, form_created = self._create_approval_body(
            {
                "title": "입력 카드",
                "summary": "설명",
                "fields": [{"id": "memo", "label": "메모", "type": "text", "required": True}],
            }
        )
        _, option_created = self._create_approval_body(
            {"title": "선택 카드", "summary": "", "options": ["A", "B"]}
        )
        form_id = form_created["approval"]["id"]
        option_id = option_created["approval"]["id"]
        _, context = self._req("GET", "/api/hubbot/internal/context", expected=200)
        pending_by_id = {int(item["id"]): item for item in context["pending_approvals"]}
        self.assertTrue(pending_by_id[form_id].get("requires_input"), pending_by_id[form_id])
        self.assertTrue(pending_by_id[option_id].get("requires_input"), pending_by_id[option_id])

        source = BROKER_PATH.read_text(encoding="utf-8")
        slim_start = source.index("function slimInternalContextApproval")
        slim_end = source.index("\nconst HUBBOT_INTERNAL_CONTEXT_PENDING_APPROVALS_MAX_BYTES", slim_start)
        compact_start = source.index("function furtherCompactPendingApprovals")
        compact_end = source.index("\nfunction enforceHubBotInternalContextByteBudget", compact_start)
        slim_source = source[slim_start:slim_end]
        compact_source = source[compact_start:compact_end]
        approvals = [
            {
                "id": 1,
                "requester_id": "bot",
                "requester_alias": "Bot",
                "target_human_id": "human",
                "title": "아주 긴 제목 " + ("가" * 80),
                "summary": "요약 " + ("나" * 200),
                "options": ["A", "B"],
                "fields": [
                    {
                        "id": "memo",
                        "label": "메모",
                        "type": "text",
                        "required": True,
                        "description": "설명",
                    }
                ],
                "multi_select": False,
                "allow_other": False,
                "status": "pending",
                "created_at": "2026-01-01T00:00:00.000Z",
                "revision": 1,
                "answers": None,
            },
            {
                "id": 2,
                "requester_id": "bot",
                "requester_alias": "Bot",
                "target_human_id": "human",
                "title": "옵션 카드 " + ("다" * 80),
                "summary": "",
                "options": ["X", "Y"],
                "fields": [],
                "multi_select": True,
                "allow_other": False,
                "status": "pending",
                "created_at": "2026-01-01T00:00:00.000Z",
                "revision": 1,
                "answers": None,
            },
        ]
        script = f"""
const HUBBOT_INTERNAL_CONTEXT_APPROVAL_TITLE_MAX_CHARS = 120;
const HUBBOT_INTERNAL_CONTEXT_APPROVAL_SUMMARY_MAX_CHARS = 240;
const HUBBOT_INTERNAL_CONTEXT_APPROVAL_OPTION_MAX_CHARS = 120;
const APPROVAL_OPTION_MAX_COUNT = 6;
function clipTaskSnippet(raw: string, max = 180): string {{
  const clean = raw.replace(/\\s+/g, " ").trim();
  const chars = [...clean];
  return chars.length > max ? chars.slice(0, max - 1).join("") + "…" : clean;
}}
type HumanApprovalPublic = any;
{slim_source}
{compact_source}
const approvals = {json.dumps(approvals, ensure_ascii=False)};
const pending = approvals.map(slimInternalContextApproval);
let rounds = 0;
while (furtherCompactPendingApprovals(pending) && rounds < 20) rounds += 1;
const stable = JSON.parse(JSON.stringify(pending));
const afterStable = furtherCompactPendingApprovals(pending);
console.log(JSON.stringify({{ rounds, stable, afterStable, pending }}));
"""
        with tempfile.NamedTemporaryFile("w", suffix=".ts", delete=False, encoding="utf-8") as handle:
            handle.write(script)
            script_path = handle.name
        try:
            proc = subprocess.run(
                ["bun", "run", script_path],
                capture_output=True,
                text=True,
                timeout=15,
            )
        finally:
            Path(script_path).unlink(missing_ok=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        probe = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertGreater(probe["rounds"], 0)
        self.assertFalse(probe["afterStable"], "compaction must stabilize")
        for item in probe["stable"]:
            self.assertTrue(item.get("requires_input"), item)
        for item in probe["pending"]:
            self.assertTrue(item.get("requires_input"), item)

    def test_mode_b_multi_select_relay_decide_fallback_and_cap(self) -> None:
        _, created = self._create_approval_body(
            {
                "title": "복수 선택 카드",
                "summary": "여러 옵션을 고르세요",
                "options": ["Alpha", "Beta", "Gamma"],
                "multi_select": True,
            }
        )
        approval = created["approval"]
        self.assertEqual(approval["options"], ["Alpha", "Beta", "Gamma"])
        self.assertTrue(approval["multi_select"])
        self.assertFalse(approval["allow_other"])
        self.assertEqual(approval["fields"], [])
        self.assertIsNone(approval["answers"])
        relay = next(m for m in self._messages() if m["id"] == approval["relay_message_id"])
        self.assertIn("[복수 선택]", relay["text"])
        self.assertLess(relay["text"].index("[복수 선택]"), relay["text"].index("[선택지]"))
        self.assertIn("[선택지]\n- Alpha\n- Beta\n- Gamma", relay["text"])

        _, decided = self._decide(
            approval["id"],
            {"selected_options": ["Beta", "Alpha", "Beta"]},
            expected=200,
        )
        decided_ap = decided["approval"]
        self.assertEqual(decided_ap["status"], "approved")
        self.assertEqual(decided_ap["answers"], {"selected_options": ["Beta", "Alpha"]})
        self.assertEqual(decided_ap["selected_option"], "Beta, Alpha")
        reply = next(m for m in self._messages() if m["id"] == decided["message_id"])
        self.assertIn("- 선택: Beta, Alpha", reply["text"])
        self.assertIn("[응답 JSON]", reply["text"])
        self.assertIn('{"selected_options":["Beta","Alpha"]}', reply["text"])

        # Legacy single selected_option fallback converts into selected_options.
        _, created2 = self._create_approval_body(
            {"title": "레거시 호환", "summary": "", "options": ["X", "Y"], "multi_select": True}
        )
        ap2 = created2["approval"]
        _, decided2 = self._decide(ap2["id"], {"selected_option": "Y"}, expected=200)
        self.assertEqual(decided2["approval"]["answers"], {"selected_options": ["Y"]})
        self.assertEqual(decided2["approval"]["selected_option"], "Y")

        # Empty selection is rejected (not decided).
        _, created3 = self._create_approval_body(
            {"title": "빈 다중", "summary": "", "options": ["P", "Q"], "multi_select": True}
        )
        ap3 = created3["approval"]
        _, empty = self._decide(ap3["id"], {"decision": "approved", "selected_options": []}, expected=400)
        self.assertEqual(empty["error"], "invalid_option")

        # Summary caps at 240 chars with an ellipsis while full values live in answers_json.
        option_a = ("가" * 118) + "01"
        option_b = ("가" * 118) + "02"
        _, created4 = self._create_approval_body(
            {"title": "요약 상한", "summary": "", "options": [option_a, option_b], "multi_select": True}
        )
        ap4 = created4["approval"]
        _, decided4 = self._decide(ap4["id"], {"selected_options": [option_a, option_b]}, expected=200)
        self.assertLessEqual(len(decided4["approval"]["selected_option"]), 240)
        self.assertTrue(decided4["approval"]["selected_option"].endswith("…"))
        self.assertEqual(decided4["approval"]["answers"]["selected_options"], [option_a, option_b])

        # multi_select + allow_other accepts other_text and rejects >400 chars.
        _, created5 = self._create_approval_body(
            {
                "title": "다중 직접입력",
                "summary": "",
                "options": ["A", "B"],
                "multi_select": True,
                "allow_other": True,
            }
        )
        ap5 = created5["approval"]
        relay5 = next(m for m in self._messages() if m["id"] == ap5["relay_message_id"])
        self.assertLess(relay5["text"].index("[복수 선택]"), relay5["text"].index("[선택지]"))
        self.assertLess(relay5["text"].index("(직접 입력 가능)"), relay5["text"].index("[선택지]"))
        _, too_long = self._decide(
            ap5["id"],
            {"selected_options": ["A"], "other_text": "x" * 401},
            expected=400,
        )
        self.assertEqual(too_long["error"], "other_text_too_long")
        _, decided5 = self._decide(
            ap5["id"],
            {"selected_options": ["A"], "other_text": "custom"},
            expected=200,
        )
        self.assertEqual(
            decided5["approval"]["answers"],
            {"selected_options": ["A"], "other_text": "custom"},
        )
        self.assertEqual(decided5["approval"]["selected_option"], "A, custom")

    def test_mode_b_allow_other_single_select_conflict_and_limits(self) -> None:
        _, created = self._create_approval_body(
            {
                "title": "직접 입력 단일",
                "summary": "",
                "options": ["A", "B"],
                "allow_other": True,
            }
        )
        approval = created["approval"]
        self.assertTrue(approval["allow_other"])
        relay = next(m for m in self._messages() if m["id"] == approval["relay_message_id"])
        self.assertIn("(직접 입력 가능)", relay["text"])
        self.assertLess(relay["text"].index("(직접 입력 가능)"), relay["text"].index("[선택지]"))
        self.assertNotIn("[복수 선택]", relay["text"])

        _, conflict = self._decide(
            approval["id"],
            {"selected_option": "A", "other_text": "custom"},
            expected=400,
        )
        self.assertEqual(conflict["error"], "conflicting_selection")
        _, too_long = self._decide(approval["id"], {"other_text": "x" * 401}, expected=400)
        self.assertEqual(too_long["error"], "other_text_too_long")
        _, ok = self._decide(approval["id"], {"other_text": "custom"}, expected=200)
        self.assertEqual(ok["approval"]["selected_option"], "custom")
        self.assertEqual(ok["approval"]["answers"], {"selected_option": "custom", "other_text": "custom"})
        reply = next(m for m in self._messages() if m["id"] == ok["message_id"])
        self.assertIn("- 직접 입력: custom", reply["text"])
        self.assertIn("[응답 JSON]", reply["text"])

        # Free-text selected_option is accepted when allow_other is true.
        _, created2 = self._create_approval_body(
            {"title": "자유 선택", "summary": "", "options": ["A", "B"], "allow_other": True}
        )
        _, ok2 = self._decide(created2["approval"]["id"], {"selected_option": "free choice"}, expected=200)
        self.assertEqual(ok2["approval"]["selected_option"], "free choice")
        self.assertEqual(ok2["approval"]["answers"], {"selected_option": "free choice"})

        # Empty (no selected_option/other_text) still fails.
        _, created3 = self._create_approval_body(
            {"title": "선택 필요", "summary": "", "options": ["A", "B"], "allow_other": True}
        )
        _, empty = self._decide(created3["approval"]["id"], {"decision": "approved"}, expected=400)
        self.assertEqual(empty["error"], "invalid_option")

    def test_mode_b_flags_require_explicit_valid_options(self) -> None:
        for extra in (
            {"multi_select": True},
            {"allow_other": True},
            {"multi_select": True, "options": []},
            {"allow_other": True, "options": ["only-one"]},
            {"options": ["A\nB", "C"]},
            {"options": ["A", "B"], "multi_select": "yes"},
            {"options": ["A", "B"], "allow_other": 1},
        ):
            with self.subTest(extra=extra):
                _, payload = self._create_approval_body(
                    {"title": "잘못된 플래그", "summary": "선택 1) A 2) B", **extra},
                    expected=400,
                )
                self.assertEqual(payload["error"], "invalid_options")

    def test_mode_c_all_field_types_zero_false_and_default_not_autofilled(self) -> None:
        fields = [
            {"id": "name", "label": "이름", "type": "text", "required": True},
            {"id": "note", "label": "메모", "type": "textarea", "required": False, "default": "prefill"},
            {"id": "env", "label": "환경", "type": "single_select", "options": ["dev", "prod"], "required": True},
            {"id": "custom", "label": "직접", "type": "single_select", "options": ["x", "y"], "allow_other": True, "required": False},
            {"id": "tags", "label": "태그", "type": "multi_select", "options": ["a", "b"], "required": False},
            {"id": "count", "label": "개수", "type": "number", "min": 0, "max": 5, "required": True},
            {"id": "confirm", "label": "확인", "type": "toggle", "required": True},
            {"id": "date", "label": "날짜", "type": "date", "required": True},
            {"id": "time", "label": "시간", "type": "time", "required": True},
        ]
        _, created = self._create_approval_body(
            {
                "title": "채널 선택",
                "summary": "1) 인플로(추천) — 설명\n2) 새 채널 — 설명",
                "fields": fields,
            }
        )
        approval = created["approval"]
        self.assertEqual(approval["options"], [])
        self.assertEqual(approval["fields"][0]["required"], True)
        self.assertEqual(approval["fields"][6]["required"], True)
        # Required defaults per type: toggle defaults false only when omitted.
        _, created_default = self._create_approval_body(
            {
                "title": "토글 기본값",
                "summary": "",
                "fields": [{"id": "opt", "label": "옵션", "type": "toggle"}],
            }
        )
        self.assertFalse(created_default["approval"]["fields"][0]["required"])
        relay = next(m for m in self._messages() if m["id"] == approval["relay_message_id"])
        self.assertIn("[입력 항목]", relay["text"])
        self.assertNotIn("[선택지]", relay["text"])
        self.assertIn("이름 (text, 필수)", relay["text"])
        self.assertIn("환경 (single_select, 필수): dev / prod", relay["text"])

        # Missing answers object -> exact answers_required contract.
        _, missing = self._decide(approval["id"], {"decision": "approved"}, expected=400)
        self.assertEqual(missing["error"], "answers_required")
        self.assertEqual(
            missing["message"],
            "이 카드는 입력 양식이 필요합니다. 앱/클라이언트를 최신 버전으로 업데이트해 주세요.",
        )

        valid_base = {
            "name": "Kim",
            "env": "prod",
            "custom": "custom-value",
            "tags": ["a", "a", "b"],
            "count": 0,
            "confirm": False,
            "date": "2024-02-29",
            "time": "23:59",
        }
        invalid_answers_cases = [
            {**valid_base, "unknown_field": "x"},
            {"name": "Kim"},
            {**valid_base, "date": "2026-02-30"},
            {**valid_base, "time": "24:00"},
            {**valid_base, "time": "9:00"},
            {**valid_base, "count": "0"},
            {**valid_base, "count": 6},
            {**valid_base, "confirm": "false"},
            {**valid_base, "tags": ["a", "z"]},
            {**valid_base, "env": "staging"},
            {**valid_base, "name": "x" * 401},
            {**valid_base, "custom": "x" * 401},
        ]
        for answers in invalid_answers_cases:
            with self.subTest(answers=answers):
                _, bad = self._decide(
                    approval["id"],
                    {"decision": "approved", "answers": answers},
                    expected=400,
                )
                self.assertEqual(bad["error"], "invalid_answers")

        # Still pending after all rejected attempts; valid answers decide with 0 and false preserved.
        _, ok = self._decide(approval["id"], {"decision": "approved", "answers": valid_base}, expected=200)
        decided = ok["approval"]
        self.assertEqual(decided["status"], "approved")
        self.assertEqual(decided["answers"]["count"], 0)
        self.assertIs(decided["answers"]["confirm"], False)
        self.assertEqual(decided["answers"]["tags"], ["a", "b"])
        self.assertEqual(decided["answers"]["custom"], "custom-value")
        self.assertNotIn("note", decided["answers"])
        reply = next(m for m in self._messages() if m["id"] == ok["message_id"])
        self.assertIn("- 이름: Kim", reply["text"])
        self.assertIn("[응답 JSON]", reply["text"])
        self.assertIn('"count":0', reply["text"])

    def test_mode_c_fields_validation_conflict_size_and_answer_cap(self) -> None:
        valid_field = {"id": "ok", "label": "확인", "type": "text"}
        _, conflict = self._create_approval_body(
            {"title": "충돌", "summary": "", "options": ["A", "B"], "fields": [valid_field]},
            expected=400,
        )
        self.assertEqual(conflict["error"], "conflicting_options_and_fields")

        invalid_fields_cases = [
            {"title": "빈", "summary": "", "fields": []},
            {"title": "아님", "summary": "", "fields": "nope"},
            {"title": "초과", "summary": "", "fields": [
                {"id": f"f{i}", "label": "L", "type": "text"} for i in range(13)
            ]},
            {"title": "나쁜id", "summary": "", "fields": [{"id": "bad id", "label": "L", "type": "text"}]},
            {"title": "중복id", "summary": "", "fields": [
                {"id": "same", "label": "A", "type": "text"},
                {"id": "same", "label": "B", "type": "text"},
            ]},
            *[
                {"title": "프로토", "summary": "", "fields": [{"id": forbidden, "label": "L", "type": "text"}]}
                for forbidden in ("__proto__", "constructor", "prototype")
            ],
            {"title": "줄바꿈", "summary": "", "fields": [{"id": "a", "label": "L\nB", "type": "text"}]},
            {"title": "옵션줄바꿈", "summary": "", "fields": [
                {"id": "a", "label": "L", "type": "single_select", "options": ["A\nB", "C"]}
            ]},
            {"title": "비선택옵션", "summary": "", "fields": [
                {"id": "a", "label": "L", "type": "text", "options": ["A", "B"]}
            ]},
            {"title": "비선택직접", "summary": "", "fields": [
                {"id": "a", "label": "L", "type": "text", "allow_other": True}
            ]},
            {"title": "선택옵션없음", "summary": "", "fields": [
                {"id": "a", "label": "L", "type": "single_select"}
            ]},
            {"title": "선택옵션적음", "summary": "", "fields": [
                {"id": "a", "label": "L", "type": "single_select", "options": ["A"]}
            ]},
            {"title": "선택옵션많음", "summary": "", "fields": [
                {"id": "a", "label": "L", "type": "multi_select", "options": [f"O{i}" for i in range(11)]}
            ]},
            {"title": "선택옵션중복", "summary": "", "fields": [
                {"id": "a", "label": "L", "type": "single_select", "options": ["A", "A"]}
            ]},
            {"title": "선택옵션김", "summary": "", "fields": [
                {"id": "a", "label": "L", "type": "single_select", "options": ["A", "x" * 121]}
            ]},
            {"title": "minmax타입", "summary": "", "fields": [
                {"id": "a", "label": "L", "type": "text", "min": 0}
            ]},
            {"title": "minmax역전", "summary": "", "fields": [
                {"id": "a", "label": "L", "type": "number", "min": 5, "max": 1}
            ]},
            {"title": "min문자열", "summary": "", "fields": [
                {"id": "a", "label": "L", "type": "number", "min": "1"}
            ]},
            {"title": "잘못된기본값", "summary": "", "fields": [
                {"id": "a", "label": "L", "type": "number", "default": "zero"}
            ]},
            {"title": "잘못된날짜기본값", "summary": "", "fields": [
                {"id": "a", "label": "L", "type": "date", "default": "2026-02-30"}
            ]},
            {"title": "아닌타입", "summary": "", "fields": [
                {"id": "a", "label": "L", "type": "unknown"}
            ]},
        ]
        for case in invalid_fields_cases:
            with self.subTest(title=case["title"]):
                _, payload = self._create_approval_body(case, expected=400)
                self.assertEqual(payload["error"], "invalid_fields", payload)

        # fields_json > 8,192 UTF-8 bytes -> payload_too_large.
        long_options = [("옵" + f"{i:02d}") + ("가" * 117) for i in range(10)]
        oversized_fields = [
            {"id": f"f{i}", "label": "가" * 120, "type": "single_select", "options": long_options}
            for i in range(6)
        ]
        _, too_large = self._create_approval_body(
            {"title": "너무 큰 양식", "summary": "", "fields": oversized_fields},
            expected=400,
        )
        self.assertEqual(too_large["error"], "payload_too_large")

        # answers_json > 8,192 UTF-8 bytes -> payload_too_large.
        textarea_fields = [
            {"id": f"t{i}", "label": f"텍스트{i}", "type": "textarea", "required": True}
            for i in range(5)
        ]
        _, created = self._create_approval_body(
            {"title": "응답 크기", "summary": "", "fields": textarea_fields}
        )
        _, answers_too_large = self._decide(
            created["approval"]["id"],
            {"decision": "approved", "answers": {f"t{i}": "a" * 1900 for i in range(5)}},
            expected=400,
        )
        self.assertEqual(answers_too_large["error"], "payload_too_large")

    def test_mode_c_rejected_revised_clear_answers_and_409_precedence(self) -> None:
        fields = [{"id": "name", "label": "이름", "type": "text", "required": True}]
        _, created_rej = self._create_approval_body(
            {"title": "거절 양식", "summary": "", "fields": fields}
        )
        rej_id = created_rej["approval"]["id"]
        _, rejected = self._decide(
            rej_id,
            {"decision": "rejected", "answers": {"name": "ignored"}},
            expected=200,
        )
        self.assertEqual(rejected["approval"]["status"], "rejected")
        self.assertIsNone(rejected["approval"]["answers"])

        _, created_rev = self._create_approval_body(
            {"title": "수정 양식", "summary": "", "fields": fields}
        )
        rev_id = created_rev["approval"]["id"]
        _, revised = self._decide(
            rev_id,
            {"decision": "revised", "note": "다시", "answers": {"name": "ignored"}},
            expected=200,
        )
        self.assertEqual(revised["approval"]["status"], "revised")
        self.assertIsNone(revised["approval"]["answers"])

        # already_decided (409) takes precedence over answers validation (400).
        _, created_ok = self._create_approval_body(
            {"title": "결정 완료 양식", "summary": "", "fields": fields}
        )
        ok_id = created_ok["approval"]["id"]
        _, first = self._decide(ok_id, {"decision": "approved", "answers": {"name": "Kim"}}, expected=200)
        self.assertEqual(first["approval"]["answers"], {"name": "Kim"})
        _, repeat = self._decide(ok_id, {"decision": "approved"}, expected=409)
        self.assertEqual(repeat["error"], "already_decided")
        _, repeat_bad = self._decide(
            ok_id,
            {"decision": "approved", "answers": {"__proto__": "bad"}},
            expected=409,
        )
        self.assertEqual(repeat_bad["error"], "already_decided")

        # Also for option cards: 409 before invalid_option validation.
        # Legacy selected_option still validates and persists on rejected/revised,
        # while answers_json stays NULL.
        _, legacy_rej = self._create_approval_body(
            {"title": "레거시 거절", "summary": "", "options": ["A", "B"]}
        )
        _, rejected_sel = self._decide(
            legacy_rej["approval"]["id"],
            {"decision": "rejected", "selected_option": "A"},
            expected=200,
        )
        self.assertEqual(rejected_sel["approval"]["selected_option"], "A")
        self.assertIsNone(rejected_sel["approval"]["answers"])

        _, legacy_rev = self._create_approval_body(
            {"title": "레거시 수정", "summary": "", "options": ["A", "B"]}
        )
        _, revised_sel = self._decide(
            legacy_rev["approval"]["id"],
            {"decision": "revised", "note": "다시", "selected_option": "B"},
            expected=200,
        )
        self.assertEqual(revised_sel["approval"]["selected_option"], "B")
        self.assertIsNone(revised_sel["approval"]["answers"])

        _, legacy_bad = self._create_approval_body(
            {"title": "레거시 오류", "summary": "", "options": ["A", "B"]}
        )
        _, bad_sel = self._decide(
            legacy_bad["approval"]["id"],
            {"decision": "rejected", "selected_option": "not-an-option"},
            expected=400,
        )
        self.assertEqual(bad_sel["error"], "invalid_option")

        _, created_opt = self._create_approval_body(
            {"title": "옵션 완료", "summary": "", "options": ["A", "B"]}
        )
        opt_id = created_opt["approval"]["id"]
        self._decide(opt_id, {"selected_option": "A"}, expected=200)
        _, repeat_opt = self._decide(opt_id, {"selected_option": "not-an-option"}, expected=409)
        self.assertEqual(repeat_opt["error"], "already_decided")

    def test_inspector_ceo_inbox_and_public_surfaces_propagate_form_fields(self) -> None:
        fields = [
            {"id": "name", "label": "이름", "type": "text", "required": True, "description": "설명"},
            {"id": "env", "label": "환경", "type": "single_select", "options": ["dev", "prod"]},
        ]
        _, created_form = self._create_approval_body(
            {"title": "양식 전파", "summary": "컨텍스트", "fields": fields}
        )
        form_ap = created_form["approval"]
        _, approved = self._decide(
            form_ap["id"],
            {"decision": "approved", "answers": {"name": "Kim", "env": "prod"}},
            expected=200,
        )
        self.assertEqual(approved["approval"]["answers"], {"name": "Kim", "env": "prod"})

        _, created_multi = self._create_approval_body(
            {
                "title": "복수 전파",
                "summary": "두개",
                "options": ["A", "B"],
                "multi_select": True,
                "allow_other": True,
            }
        )
        multi_ap = created_multi["approval"]

        _, listing = self._req("GET", "/api/approvals?status=all&limit=50", expected=200)
        by_id = {row["id"]: row for row in listing["approvals"]}
        self.assertEqual(by_id[form_ap["id"]]["fields"], form_ap["fields"])
        self.assertEqual(by_id[form_ap["id"]]["answers"], {"name": "Kim", "env": "prod"})
        self.assertTrue(by_id[multi_ap["id"]]["multi_select"])
        self.assertTrue(by_id[multi_ap["id"]]["allow_other"])

        _, snap = self._req("GET", "/api/snapshot", expected=200)
        snap_by_id = {row["id"]: row for row in snap["approvals"]}
        self.assertEqual(snap_by_id[form_ap["id"]]["answers"], {"name": "Kim", "env": "prod"})
        self.assertEqual(snap_by_id[form_ap["id"]]["fields"][0]["id"], "name")
        self.assertTrue(snap_by_id[multi_ap["id"]]["multi_select"])

        _, inbox = self._req(
            "GET",
            f"/api/inbox?viewer_id={urllib.parse.quote(self.ids['human'])}&limit=50",
            expected=200,
        )
        inbox_multi = next(row for row in inbox["decide"] if row["id"] == multi_ap["id"])
        self.assertEqual(inbox_multi["multi_select"], True)
        self.assertEqual(inbox_multi["allow_other"], True)
        self.assertEqual(inbox_multi["options"], ["A", "B"])
        self.assertEqual(inbox_multi["fields"], [])
        self.assertIsNone(inbox_multi["answers"])

        _, inspector = self._req(
            "GET",
            f"/api/peers/{urllib.parse.quote(self.ids['bot_a'])}/inspector",
            expected=200,
        )
        inspector_by_id = {row["id"]: row for row in inspector["approvals"]}
        self.assertEqual(inspector_by_id[form_ap["id"]]["answers"], {"name": "Kim", "env": "prod"})
        self.assertEqual(inspector_by_id[form_ap["id"]]["fields"][0]["id"], "name")
        self.assertEqual(inspector_by_id[multi_ap["id"]]["options"], ["A", "B"])
        self.assertTrue(inspector_by_id[multi_ap["id"]]["multi_select"])
        self.assertTrue(inspector_by_id[multi_ap["id"]]["allow_other"])

    def test_mcp_request_approval_supports_fields_flags_and_safety_note(self) -> None:
        _, tools_payload = self._req(
            "POST",
            f"/mcp?peer={self.ids['bot_a']}",
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            expected=200,
        )
        tool = next(t for t in tools_payload["result"]["tools"] if t["name"] == "request_approval")
        props = tool["inputSchema"]["properties"]
        for key, expected_type in (("options", "array"), ("multi_select", "boolean"), ("allow_other", "boolean"), ("fields", "array")):
            self.assertIn(key, props)
            self.assertEqual(props[key]["type"], expected_type)
        self.assertIn(
            "Do NOT ask for passwords, API keys, or tokens via plain form fields.",
            tool["description"],
        )

        rpc = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "request_approval",
                "arguments": {
                    "title": "MCP 양식 승인",
                    "summary": "MCP 경유 양식",
                    "fields": [{"id": "name", "label": "이름", "type": "text", "required": True}],
                },
            },
        }
        _, payload = self._req("POST", f"/mcp?peer={self.ids['bot_a']}", rpc, expected=200)
        self.assertFalse(payload["result"]["isError"], payload)
        data = json.loads(payload["result"]["content"][0]["text"])
        self.assertEqual(data["approval"]["fields"][0]["id"], "name")
        self.assertEqual(data["approval"]["options"], [])

        rpc_multi = {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "request_approval",
                "arguments": {
                    "title": "MCP 복수 승인",
                    "summary": "MCP 경유 복수",
                    "options": ["A", "B"],
                    "multi_select": True,
                    "allow_other": True,
                },
            },
        }
        _, payload_multi = self._req("POST", f"/mcp?peer={self.ids['bot_a']}", rpc_multi, expected=200)
        self.assertFalse(payload_multi["result"]["isError"], payload_multi)
        data_multi = json.loads(payload_multi["result"]["content"][0]["text"])
        self.assertTrue(data_multi["approval"]["multi_select"])
        self.assertTrue(data_multi["approval"]["allow_other"])

    def test_hubbot_internal_context_20_worst_case_korean_cards_survive_budget(self) -> None:
        human = self.ids["human"]
        bots = []
        long_summary = "대표 승인과 운영 점검을 위한 아주 긴 한국어 요약 설명입니다. " * 4
        for i in range(24):
            status, peer = self._req(
                "POST",
                "/api/peers",
                {
                    "alias": f"중량봇{i:02d}",
                    "kind": "peer",
                    "role": "bot",
                    "summary": long_summary,
                },
            )
            self.assertEqual(status, 201, peer)
            bots.append(str(peer["id"]))
        long_text = "56KB 하드 상한 검증용 아주 긴 한국어 운영 설명과 진행 메모입니다. " * 14
        for i in range(30):
            status, task = self._req(
                "POST",
                "/api/tasks",
                {
                    "title": f"중량 업무 {i:02d} " + "제목" * 20,
                    "description": long_text[:800],
                    "assignees": [bots[i % len(bots)]],
                    "status": "in_progress",
                    "due_at": "2020-01-01T00:00:00.000Z",
                },
            )
            self.assertEqual(status, 201, task)
        now_iso = "2026-01-01T00:00:00.000Z"
        with sqlite3.connect(self.root / "peers.db", timeout=5) as db:
            for i in range(30):
                db.execute(
                    "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_alias, from_kind, attachments, room_id, reply_to_id) "
                    "VALUES (?, ?, ?, ?, 1, ?, 'peer', NULL, ?, NULL)",
                    (
                        "hubbot" if i % 2 == 0 else human,
                        human if i % 2 == 0 else "hubbot",
                        f"중량 대화 {i:02d} " + long_text[:600],
                        now_iso,
                        "허브봇" if i % 2 == 0 else "Owner",
                        "direct:hubbot",
                    ),
                )
        for i in range(20):
            status, memory = self._req(
                "POST",
                "/api/hubbot/memories",
                {"title": f"중량 기억 {i:02d}", "rule": long_text[:900], "kind": "rule"},
            )
            self.assertEqual(status, 201, memory)
            status, dossier = self._req(
                "POST",
                "/api/hubbot/memories",
                {
                    "title": f"중량 도시에 {i:02d}",
                    "rule": long_text[:900],
                    "kind": "dossier",
                    "scope": f"bot:heavy-{i:02d}",
                },
            )
            self.assertEqual(status, 201, dossier)
        for i in range(8):
            status, routine = self._req(
                "POST",
                "/api/hubbot/routines",
                {
                    "title": f"중량 루틴 {i:02d}",
                    "prompt": long_text[:900],
                    "schedule_kind": "interval",
                    "interval_minutes": 30,
                },
            )
            self.assertEqual(status, 201, routine)

        # 20 worst-case Korean cards: long titles/summaries + near-8KB form fields.
        long_option_labels = [
            ("선택" + f"{j:02d}") + ("가" * 116)
            for j in range(10)
        ]
        korean_fields = [
            {
                "id": "choice",
                "label": "가" * 120,
                "type": "single_select",
                "options": long_option_labels,
                "allow_other": True,
                "placeholder": "나" * 160,
                "description": "다" * 240,
            }
        ]
        created_ids = []
        for i in range(20):
            status, created = self._req(
                "POST",
                "/api/approvals",
                {
                    "requester_id": bots[i % len(bots)],
                    "title": (f"최악 승인 카드 {i:02d} " + "제목" * 30)[:200],
                    "summary": ("라" * 900)[:1900],
                    "fields": korean_fields,
                },
                expected=201,
            )
            created_ids.append(created["approval"]["id"])
        self.assertEqual(len(set(created_ids)), 20)

        _, context = self._req("GET", "/api/hubbot/internal/context", expected=200)
        payload_bytes = len(json.dumps(context, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.assertLessEqual(payload_bytes, 56_000, f"internal/context over hard budget: {payload_bytes}B")
        self.assertTrue(context.get("context_truncated"), "worst-case context must report truncation")
        pending = context["pending_approvals"]
        surviving_ids = {item["id"] for item in pending}
        self.assertEqual(surviving_ids, set(created_ids), "ALL 20 pending approval ids must survive context diet")
        self.assertLessEqual(
            len(json.dumps(pending, ensure_ascii=False, separators=(",", ":")).encode("utf-8")),
            14_000,
            "pending_approvals aggregate must stay <=14KB",
        )
        for item in pending:
            if "options" in item:
                for option in item["options"]:
                    self.assertEqual(len(option), 120)
            else:
                self.assertTrue(item.get("options_omitted") is True)


class BridgeAndClientUnitTests(unittest.TestCase):
    def test_peers_client_approval_request_method_and_parser(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            client = peers_client.PeersClient(
                broker_url="http://127.0.0.1:1",
                broker_auth="token",
                name="ClientBot",
                state_dir=Path(td).resolve(),
            )
            with (
                mock.patch.object(client, "ensure_online", return_value="self-peer"),
                mock.patch.object(client, "request_json", return_value={"ok": True}) as request_json,
            ):
                result = client.approval_request(
                    title="승인해주세요",
                    summary="세부사항",
                    room_id="peer:room",
                    requester_id="override-peer",
                )
        self.assertEqual(result, {"ok": True})
        request_json.assert_called_once_with(
            "POST",
            "/approvals",
            {
                "requester_id": "override-peer",
                "title": "승인해주세요",
                "summary": "세부사항",
                "source_room_id": "peer:room",
            },
        )

        args = peers_client.build_parser().parse_args(
            [
                "approval-request",
                "--title",
                "승인해주세요",
                "--summary",
                "세부사항",
                "--room",
                "peer:room",
                "--from",
                "BotA",
            ]
        )
        self.assertEqual(args.cmd, "approval-request")
        self.assertEqual(args.title, "승인해주세요")
        self.assertEqual(args.summary, "세부사항")
        self.assertEqual(args.room, "peer:room")
        self.assertEqual(args.from_id, "BotA")
        self.assertEqual(args.option, [])

    def test_peers_client_approval_request_forwards_options_and_option_flag(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            client = peers_client.PeersClient(
                broker_url="http://127.0.0.1:1",
                broker_auth="token",
                name="ClientBot",
                state_dir=Path(td).resolve(),
            )
            with (
                mock.patch.object(client, "ensure_online", return_value="self-peer"),
                mock.patch.object(client, "request_json", return_value={"ok": True}) as request_json,
            ):
                result = client.approval_request(
                    title="채널 선택",
                    summary="3지선다",
                    room_id="peer:room",
                    requester_id="override-peer",
                    options=[" 인플로(추천) ", "", "참살빵 TV"],
                )
        self.assertEqual(result, {"ok": True})
        request_json.assert_called_once_with(
            "POST",
            "/approvals",
            {
                "requester_id": "override-peer",
                "title": "채널 선택",
                "summary": "3지선다",
                "source_room_id": "peer:room",
                "options": ["인플로(추천)", "참살빵 TV"],
            },
        )

        args = peers_client.build_parser().parse_args(
            [
                "approval-request",
                "--title",
                "채널 선택",
                "--option",
                "인플로(추천)",
                "--option",
                "새 Dongkyoo Kwak 채널",
                "--option",
                "참살빵 TV",
            ]
        )
        self.assertEqual(args.cmd, "approval-request")
        self.assertEqual(
            args.option,
            ["인플로(추천)", "새 Dongkyoo Kwak 채널", "참살빵 TV"],
        )


    def test_peers_client_approval_request_forwards_interactive_form_options(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            client = peers_client.PeersClient(
                broker_url="http://127.0.0.1:1",
                broker_auth="token",
                name="ClientBot",
                state_dir=Path(td).resolve(),
            )
            with (
                mock.patch.object(client, "ensure_online", return_value="self-peer"),
                mock.patch.object(client, "request_json", return_value={"ok": True}) as request_json,
            ):
                result = client.approval_request(
                    title="복수 선택",
                    summary="세부",
                    room_id="peer:room",
                    requester_id="override-peer",
                    options=["A", "B"],
                    multi_select=True,
                    allow_other=True,
                )
        self.assertEqual(result, {"ok": True})
        request_json.assert_called_once_with(
            "POST",
            "/approvals",
            {
                "requester_id": "override-peer",
                "title": "복수 선택",
                "summary": "세부",
                "source_room_id": "peer:room",
                "options": ["A", "B"],
                "multi_select": True,
                "allow_other": True,
            },
        )

    def test_peers_client_approval_request_fields_and_cli_flags(self) -> None:
        fields = [{"id": "name", "label": "이름", "type": "text", "required": True}]
        with tempfile.TemporaryDirectory() as td:
            client = peers_client.PeersClient(
                broker_url="http://127.0.0.1:1",
                broker_auth="token",
                name="ClientBot",
                state_dir=Path(td).resolve(),
            )
            with (
                mock.patch.object(client, "ensure_online", return_value="self-peer"),
                mock.patch.object(client, "request_json", return_value={"ok": True}) as request_json,
            ):
                result = client.approval_request(
                    title="입력 양식",
                    summary="",
                    room_id="",
                    requester_id="override-peer",
                    fields=fields,
                )
                self.assertEqual(result, {"ok": True})
                request_json.assert_called_once_with(
                    "POST",
                    "/approvals",
                    {
                        "requester_id": "override-peer",
                        "title": "입력 양식",
                        "fields": fields,
                    },
                )
                request_json.reset_mock()
                client.approval_request(
                    title="JSON 필드",
                    requester_id="override-peer",
                    fields_json=json.dumps(fields, ensure_ascii=False),
                )
                request_json.assert_called_once_with(
                    "POST",
                    "/approvals",
                    {
                        "requester_id": "override-peer",
                        "title": "JSON 필드",
                        "fields": fields,
                    },
                )

        args = peers_client.build_parser().parse_args(
            [
                "approval-request",
                "--title",
                "플래그",
                "--multi-select",
                "--allow-other",
                "--fields-json",
                '[{"id":"name","label":"이름","type":"text"}]',
            ]
        )
        self.assertTrue(args.multi_select)
        self.assertTrue(args.allow_other)
        self.assertEqual(
            json.loads(args.fields_json),
            [{"id": "name", "label": "이름", "type": "text"}],
        )


class MultiChoiceApprovalStaticContractTests(unittest.TestCase):
    """Static DOM/CLI contracts for multi-choice approval cards (no live broker)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.dashboard = (REPO_ROOT / "dashboard.html").read_text(encoding="utf-8")
        cls.go_client = (REPO_ROOT / "internal" / "hub" / "client.go").read_text(encoding="utf-8")
        cls.go_main = (REPO_ROOT / "cmd" / "peers" / "main.go").read_text(encoding="utf-8")

    def test_dashboard_renders_option_buttons_with_pure_dom_and_i18n(self) -> None:
        html = self.dashboard
        # ZERO innerHTML anywhere; pure DOM construction only.
        self.assertNotIn("innerHTML", html)
        self.assertNotIn("insertAdjacentHTML", html)
        # Multi-choice button styles + container.
        self.assertIn(".kt-approval-options{", html)
        self.assertIn(".kt-approval-option-btn{", html)
        self.assertIn(".kt-approval-option-btn:disabled{", html)
        # Option group is rendered only for pending cards with >= 2 options.
        self.assertIn(
            "const options = (Array.isArray(ap.options) ? ap.options : []).map(opt => text(opt).trim()).filter(Boolean);",
            html,
        )
        self.assertIn("if (options.length >= 2) {", html)
        # Each option button decides with selected_option (pure createElement/textContent via el()).
        self.assertIn("el('button','kt-approval-option-btn',opt)", html)
        self.assertIn("void submitApprovalDecision(ap,'approved','',card,opt);", html)
        # Accessible labels + KO/EN i18n on the option group and buttons.
        self.assertIn("optionWrap.setAttribute('role','group');", html)
        self.assertIn("optionWrap.setAttribute('aria-label',t('선택지 중 하나를 골라 승인','Pick one option to approve'));", html)
        self.assertIn("optionBtn.setAttribute('aria-label',t('승인: ','Approve: ') + opt);", html)
        # Secondary classic actions still exist below the option group.
        self.assertLess(
            html.index("el('button','kt-approval-option-btn',opt)"),
            html.index("const rejectBtn = el('button','kt-approval-reject'"),
        )
        # Classic [승인] [거절] [수정 지시] [취소] row is kept verbatim for options.length < 2.
        self.assertIn("el('button','kt-approval-approve',t('✅ 승인','✅ Approve'))", html)
        self.assertIn("actions.append(approveBtn,rejectBtn,reviseBtn,cancelBtn);", html)
        # Decision POST body carries selected_option.
        self.assertIn("if (selectedOption) body.selected_option = selectedOption;", html)
        # Resolved cards show the picked option with a KO/EN label.
        self.assertIn("'✅ ' + t('선택','Choice') + ': ' + chosen", html)

    def test_dashboard_decide_route_stays_api_only(self) -> None:
        html = self.dashboard
        self.assertIn("await api('/api/approvals/' + ap.id + '/decide'", html)
        self.assertNotIn("'/approvals/' + ap.id + '/decide'", html)

    def test_go_client_and_cli_expose_repeatable_option_flag(self) -> None:
        self.assertIn("options ...string", self.go_client)
        self.assertIn('body["options"] = cleaned', self.go_client)
        self.assertIn('f.Var(&options, "option",', self.go_main)
        self.assertIn("hc.RequestApproval(ctx, title, *summary, *room, *requester, options...)", self.go_main)

    def test_skill_documents_multi_choice_approval_options(self) -> None:
        skill = (REPO_ROOT / "skills" / "peers" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn('--option "인플로(추천)"', skill)
        self.assertIn('--option "새 Dongkyoo Kwak 채널"', skill)
        self.assertIn('"options": ["인플로(추천)", "새 Dongkyoo Kwak 채널", "참살빵 TV"]', skill)
        self.assertIn("✅ [승인 완료 #id] 선택: <option>", skill)


if __name__ == "__main__":
    unittest.main()
