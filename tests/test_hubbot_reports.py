"""Offline end-to-end tests for the HubBot reports API (Track T1).

Covers the `/api/hubbot/reports*` CRUD surface: hub authentication (401 for
unauthenticated calls), creation with the `[[report:<id>|<title>]]` open
marker, list filtering (`q`, `category`, `room_id`, `status`, `limit`
clamping, compact vs `include_body=1`), full-detail reads, patching (status
`archived`, body) and deletion. Everything runs against a real local broker
subprocess; no external network access and no Rust sidecar are used.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-hubbot-reports-token"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class HubBotReportsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "peers.db"
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        env = os.environ.copy()
        env.update(
            {
                "CLAUDE_PEERS_PORT": str(self.port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(self.db_path),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
            }
        )
        self.proc = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + 10.0
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{self.base}/health", timeout=0.5) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("Broker failed to start in time")

    def tearDown(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.tmp.cleanup()

    # --- helpers -----------------------------------------------------------
    def _req(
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
        # Re-encode the query string so non-ASCII filters (q=베타) survive the
        # ASCII-only request line.
        if "?" in path:
            base_path, query = path.split("?", 1)
            params = urllib.parse.parse_qsl(query, keep_blank_values=True)
            path = f"{base_path}?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, (json.loads(raw) if raw.strip() else {})
        except urllib.error.HTTPError as err:
            try:
                raw = err.read().decode("utf-8", errors="replace")
            finally:
                err.close()
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = {"raw": raw}
            return err.code, parsed

    def _create(
        self,
        title: str,
        *,
        summary: str = "",
        category: str = "briefing",
        body_md: str = "",
        sections: list[dict[str, Any]] | None = None,
        room_id: str = "",
    ) -> tuple[int, dict[str, Any]]:
        payload: dict[str, Any] = {"title": title, "summary": summary, "category": category, "body_md": body_md}
        if sections is not None:
            payload["sections"] = sections
        if room_id:
            payload["room_id"] = room_id
        return self._req("POST", "/api/hubbot/reports", payload)

    # --- auth boundary -----------------------------------------------------
    def test_reports_require_hub_authentication(self) -> None:
        status, _ = self._req("GET", "/api/hubbot/reports", token=None)
        self.assertEqual(status, 401)
        status, _ = self._req("POST", "/api/hubbot/reports", {"title": "x"}, token=None)
        self.assertEqual(status, 401)
        status, _ = self._req("GET", "/api/hubbot/reports", token="wrong-token")
        self.assertEqual(status, 401)
        status, _ = self._req("GET", "/api/hubbot/reports/1", token=None)
        self.assertEqual(status, 401)
        status, _ = self._req("PATCH", "/api/hubbot/reports/1", {"status": "archived"}, token=None)
        self.assertEqual(status, 401)
        status, _ = self._req("DELETE", "/api/hubbot/reports/1", token=None)
        self.assertEqual(status, 401)

    # --- create ------------------------------------------------------------
    def test_create_report_returns_201_with_open_marker_and_persists(self) -> None:
        sections = [
            {"heading": "결론", "body": "리포트 T1 CRUD 완료"},
            {"heading": "다음 단계", "body": "웹/모바일 UI 연동"},
        ]
        status, data = self._create(
            "주간 브리핑",
            summary="이번 주 진행 요약",
            category="progress",
            body_md="# 주간 브리핑\n\n- 리포트 저장 확인",
            sections=sections,
            room_id="grp:ops",
        )
        self.assertEqual(status, 201)
        self.assertTrue(data["ok"])
        report_id = data["id"]
        self.assertIsInstance(report_id, int)
        self.assertEqual(data["open_marker"], f"[[report:{report_id}|주간 브리핑]]")
        report = data["report"]
        self.assertEqual(report["title"], "주간 브리핑")
        self.assertEqual(report["summary"], "이번 주 진행 요약")
        self.assertEqual(report["category"], "progress")
        self.assertEqual(report["status"], "published")
        self.assertEqual(report["room_id"], "grp:ops")
        self.assertEqual(report["hub_id"], "default")
        self.assertEqual(report["bot_id"], "hubbot")
        self.assertEqual(report["created_by"], "hubbot")
        self.assertEqual(report["body_md"], "# 주간 브리핑\n\n- 리포트 저장 확인")
        self.assertEqual(report["sections"], sections)

        # Persisted: the detail endpoint serves the same body and sections.
        status, detail = self._req("GET", f"/api/hubbot/reports/{report_id}")
        self.assertEqual(status, 200)
        self.assertTrue(detail["ok"])
        self.assertEqual(detail["report"]["body_md"], "# 주간 브리핑\n\n- 리포트 저장 확인")
        self.assertEqual(detail["report"]["sections"], sections)
        self.assertEqual(detail["report"]["body_len"], len("# 주간 브리핑\n\n- 리포트 저장 확인"))
        self.assertEqual(detail["report"]["sections_count"], 2)

    def test_create_report_open_marker_strips_pipe_and_bracket(self) -> None:
        status, data = self._create("제목 | with ] brackets")
        self.assertEqual(status, 201)
        self.assertEqual(data["open_marker"], f"[[report:{data['id']}|제목  with  brackets]]")

    def test_create_report_validation(self) -> None:
        # 400 bodies follow the broker-wide convention: {error, message}.
        status, data = self._req("POST", "/api/hubbot/reports", {"title": "   "})
        self.assertEqual(status, 400)
        self.assertEqual(data.get("error"), "invalid_request")
        status, _ = self._req("POST", "/api/hubbot/reports", {"summary": "no title"})
        self.assertEqual(status, 400)
        status, _ = self._req("POST", "/api/hubbot/reports", {"title": "x" * 241})
        self.assertEqual(status, 400)
        status, _ = self._req("POST", "/api/hubbot/reports", {"title": "ok", "body_md": "y" * 200_001})
        self.assertEqual(status, 400)
        status, _ = self._req("POST", "/api/hubbot/reports", {"title": "ok", "sections": "not-an-array"})
        self.assertEqual(status, 400)

    # --- list --------------------------------------------------------------
    def test_list_reports_filters_and_compact_payload(self) -> None:
        _, alpha = self._create("알파 회고", summary="알파 요약", category="incident", body_md="body alpha", room_id="grp:ops")
        _, beta = self._create("베타 분석", summary="베타 요약", category="analysis", body_md="unique-beta-body", room_id="grp:plan")
        self._create("감마 진행", summary="감마 요약", category="progress", body_md="body gamma", room_id="grp:ops")

        # Compact default: no body_md/sections, but body_len/sections_count.
        status, data = self._req("GET", "/api/hubbot/reports")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        reports = data["reports"]
        self.assertEqual(len(reports), 3)
        for item in reports:
            self.assertNotIn("body_md", item)
            self.assertNotIn("sections", item)
            self.assertIn("body_len", item)
            self.assertIn("sections_count", item)
        # Newest first (created_at DESC, id DESC).
        self.assertEqual([item["id"] for item in reports], sorted([item["id"] for item in reports], reverse=True))

        # q filter: case-insensitive substring across title/summary/body_md.
        status, data = self._req("GET", "/api/hubbot/reports?q=베타")
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in data["reports"]], [beta["id"]])
        status, data = self._req("GET", "/api/hubbot/reports?q=ALPHA")
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in data["reports"]], [alpha["id"]])
        status, data = self._req("GET", "/api/hubbot/reports?q=unique-beta-body")
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in data["reports"]], [beta["id"]])
        status, data = self._req("GET", "/api/hubbot/reports?q=not-present-anywhere")
        self.assertEqual(status, 200)
        self.assertEqual(data["reports"], [])

        # category filter.
        status, data = self._req("GET", "/api/hubbot/reports?category=incident")
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in data["reports"]], [alpha["id"]])
        status, data = self._req("GET", "/api/hubbot/reports?category=bogus")
        self.assertEqual(status, 400)

        # room_id filter.
        status, data = self._req("GET", "/api/hubbot/reports?room_id=grp:ops")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["reports"]), 2)
        self.assertTrue(all(item["room_id"] == "grp:ops" for item in data["reports"]))

        # limit clamping: 0 -> 1, negative -> 1, huge -> 100.
        status, data = self._req("GET", "/api/hubbot/reports?limit=2")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["reports"]), 2)
        status, data = self._req("GET", "/api/hubbot/reports?limit=0")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["reports"]), 1)
        status, data = self._req("GET", "/api/hubbot/reports?limit=-5")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["reports"]), 1)
        status, data = self._req("GET", "/api/hubbot/reports?limit=100000")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["reports"]), 3)
        status, data = self._req("GET", "/api/hubbot/reports?limit=not-a-number")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["reports"]), 3)

        # include_body=1 adds body_md and parsed sections.
        status, data = self._req("GET", "/api/hubbot/reports?include_body=1&category=incident")
        self.assertEqual(status, 200)
        item = data["reports"][0]
        self.assertEqual(item["id"], alpha["id"])
        self.assertEqual(item["body_md"], "body alpha")
        self.assertEqual(item["sections"], [])
        status, data = self._req("GET", "/api/hubbot/reports?include_body=true&q=베타")
        self.assertEqual(status, 200)
        self.assertEqual(data["reports"][0]["body_md"], "unique-beta-body")

    # --- detail ------------------------------------------------------------
    def test_get_report_by_id_and_missing(self) -> None:
        _, created = self._create("상세 조회", body_md="# 상세\n본문", sections=[{"heading": "h", "body": "b"}])
        report_id = created["id"]
        status, data = self._req("GET", f"/api/hubbot/reports/{report_id}")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["report"]["id"], report_id)
        self.assertEqual(data["report"]["title"], "상세 조회")
        self.assertEqual(data["report"]["body_md"], "# 상세\n본문")
        self.assertEqual(data["report"]["sections"], [{"heading": "h", "body": "b"}])

        status, data = self._req("GET", "/api/hubbot/reports/999999")
        self.assertEqual(status, 404)
        self.assertEqual(data, {"ok": False, "error": "report_not_found"})

    # --- patch -------------------------------------------------------------
    def test_patch_archives_report_and_updates_body(self) -> None:
        sections = [{"heading": "조치", "body": "원인 제거"}]
        _, created = self._create("사건 보고서", category="incident", body_md="초본", sections=sections)
        report_id = created["id"]

        status, data = self._req(
            "PATCH",
            f"/api/hubbot/reports/{report_id}",
            {"status": "archived", "body_md": "개정본", "summary": "종결 요약", "sections": [{"heading": "종결", "body": "완료"}]},
        )
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        report = data["report"]
        self.assertEqual(report["status"], "archived")
        self.assertEqual(report["body_md"], "개정본")
        self.assertEqual(report["summary"], "종결 요약")
        self.assertEqual(report["sections"], [{"heading": "종결", "body": "완료"}])

        # Archived rows are hidden from the default published list.
        status, data = self._req("GET", "/api/hubbot/reports")
        self.assertEqual(status, 200)
        self.assertNotIn(report_id, [item["id"] for item in data["reports"]])

        # status=archived surfaces it; status=all returns it too.
        status, data = self._req("GET", "/api/hubbot/reports?status=archived")
        self.assertEqual(status, 200)
        self.assertIn(report_id, [item["id"] for item in data["reports"]])
        status, data = self._req("GET", "/api/hubbot/reports?status=all")
        self.assertEqual(status, 200)
        self.assertIn(report_id, [item["id"] for item in data["reports"]])
        status, data = self._req("GET", "/api/hubbot/reports?status=published")
        self.assertEqual(status, 200)
        self.assertNotIn(report_id, [item["id"] for item in data["reports"]])
        status, data = self._req("GET", "/api/hubbot/reports?status=bogus")
        self.assertEqual(status, 400)

        # Archived detail is still readable directly.
        status, data = self._req("GET", f"/api/hubbot/reports/{report_id}")
        self.assertEqual(status, 200)
        self.assertEqual(data["report"]["body_md"], "개정본")

        # Invalid status value is rejected.
        status, _ = self._req("PATCH", f"/api/hubbot/reports/{report_id}", {"status": "deleted"})
        self.assertEqual(status, 400)
        # Patching a missing report 404s.
        status, data = self._req("PATCH", "/api/hubbot/reports/999999", {"title": "x"})
        self.assertEqual(status, 404)
        self.assertEqual(data, {"ok": False, "error": "report_not_found"})

    # --- delete ------------------------------------------------------------
    def test_delete_report_then_get_returns_404(self) -> None:
        _, created = self._create("삭제 대상", body_md="bye")
        report_id = created["id"]
        status, data = self._req("DELETE", f"/api/hubbot/reports/{report_id}")
        self.assertEqual(status, 200)
        self.assertEqual(data, {"ok": True, "deleted": report_id})

        status, data = self._req("GET", f"/api/hubbot/reports/{report_id}")
        self.assertEqual(status, 404)
        self.assertEqual(data, {"ok": False, "error": "report_not_found"})
        status, data = self._req("GET", "/api/hubbot/reports")
        self.assertEqual(status, 200)
        self.assertEqual(data["reports"], [])

        # Deleting again (or a missing id) still 404s.
        status, data = self._req("DELETE", f"/api/hubbot/reports/{report_id}")
        self.assertEqual(status, 404)
        status, data = self._req("DELETE", "/api/hubbot/reports/999999")
        self.assertEqual(status, 404)

    # --- direct client alias ----------------------------------------------
    def test_hubbot_reports_direct_alias_matches_api_routes(self) -> None:
        # Mobile/Web direct clients hit `/hubbot/reports` (no /api prefix);
        # it must behave identically to the `/api/hubbot/reports` surface.
        status, data = self._req("POST", "/hubbot/reports", {"title": "직접 경로", "body_md": "direct"})
        self.assertEqual(status, 201)
        report_id = data["id"]
        self.assertEqual(data["open_marker"], f"[[report:{report_id}|직접 경로]]")

        status, data = self._req("GET", "/hubbot/reports")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertIn(report_id, [item["id"] for item in data["reports"]])

        status, data = self._req("GET", f"/hubbot/reports/{report_id}")
        self.assertEqual(status, 200)
        self.assertEqual(data["report"]["body_md"], "direct")

        status, data = self._req("PATCH", f"/hubbot/reports/{report_id}", {"status": "archived"})
        self.assertEqual(status, 200)
        self.assertEqual(data["report"]["status"], "archived")

        status, data = self._req("DELETE", f"/hubbot/reports/{report_id}")
        self.assertEqual(status, 200)
        self.assertEqual(data, {"ok": True, "deleted": report_id})


if __name__ == "__main__":
    unittest.main()
