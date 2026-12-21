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


class HubBotReportsBrokerBase(unittest.TestCase):
    """Shared broker subprocess plumbing; concrete classes own the tests."""

    # Subclasses may inject extra broker env vars before startup (used by the
    # #219 public-origin regression tests below).
    broker_extra_env: dict[str, str] = {}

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
        env.update(self.broker_extra_env)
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
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        headers = dict(headers or {})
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

    def _req_raw(
        self,
        method: str,
        path: str,
        *,
        token: str | None = TOKEN,
    ) -> tuple[int, Any, str]:
        # Non-JSON endpoint helper: returns (status, headers, body text).
        headers: dict[str, str] = {}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        target = path if path.startswith("http://") or path.startswith("https://") else f"{self.base}{path}"
        req = urllib.request.Request(target, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                return resp.status, resp.headers, resp.read().decode("utf-8")
        except urllib.error.HTTPError as err:
            try:
                raw = err.read().decode("utf-8", errors="replace")
            finally:
                err.close()
            return err.code, err.headers, raw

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


class HubBotReportsTests(HubBotReportsBrokerBase):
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

    # --- HTML reports (T1 html-reports) -----------------------------------
    def test_create_html_report_with_signed_view_url_and_csp(self) -> None:
        html_body = (
            '<!DOCTYPE html><html><head><title>HTML 브리핑</title>'
            '<style>body{font-family:sans-serif}</style></head>'
            '<body><h1>HTML 브리핑</h1><p>스크립트 없는 본문</p></body></html>'
        )
        status, data = self._req("POST", "/api/hubbot/reports", {
            "title": "HTML 브리핑",
            "summary": "html 요약",
            "category": "analysis",
            "body_md": "# 마크다운 본문",
            "body_html": html_body,
        })
        self.assertEqual(status, 201)
        report = data["report"]
        report_id = data["id"]
        self.assertTrue(report["has_html"])
        self.assertEqual(report["format"], "html")
        # Storage stays raw (Track H1 injects the base CSS only at serve time).
        self.assertEqual(report["body_html"], html_body)
        self.assertTrue(report["html_view_url"].startswith(
            f"{self.base}/api/hubbot/reports/{report_id}/html?exp="
        ))
        view_url = report["html_view_url"]
        self.assertTrue(view_url.startswith(f"{self.base}/api/hubbot/reports/{report_id}/html?exp="))
        self.assertIn("&sig=", view_url)

        # Compact list rows expose has_html/format/html_view_url without the body.
        status, listed = self._req("GET", "/api/hubbot/reports")
        self.assertEqual(status, 200)
        item = listed["reports"][0]
        self.assertTrue(item["has_html"])
        self.assertEqual(item["format"], "html")
        self.assertIn("html_view_url", item)
        self.assertNotIn("body_html", item)

        # Unauthenticated HTML view is rejected.
        status, _, _ = self._req_raw("GET", f"/api/hubbot/reports/{report_id}/html", token=None)
        self.assertEqual(status, 401)

        # Tampered signature is rejected.
        parsed = urllib.parse.urlparse(view_url)
        qs = urllib.parse.parse_qs(parsed.query)
        bad_sig = ("0" if not qs["sig"][0].startswith("0") else "1") + qs["sig"][0][1:]
        tampered = urllib.parse.urlunparse(parsed._replace(query=f"exp={qs['exp'][0]}&sig={bad_sig}"))
        status, _, _ = self._req_raw("GET", tampered, token=None)
        self.assertEqual(status, 401)

        # Valid signed URL serves the HTML with the no-script CSP. Track H1:
        # the stored author HTML is preserved alongside the injected base
        # editorial stylesheet (injected inside <head>, before author <style>).
        status, headers, body = self._req_raw("GET", view_url, token=None)
        self.assertEqual(status, 200)
        self.assertTrue(headers.get("Content-Type", "").startswith("text/html"))
        self.assertEqual(
            headers.get("Content-Security-Policy"),
            "default-src 'none'; style-src 'unsafe-inline'; img-src data: https:; font-src data: https:; frame-ancestors 'self'",
        )
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        # Track H1: author HTML is preserved alongside the injected base
        # stylesheet. Injection sits inside <head>, so the original document
        # splits there; both halves must appear in the served body.
        head_prefix, html_rest = html_body.split("<head>", 1)
        self.assertIn(f"{head_prefix}<head>", body)
        self.assertIn(html_rest, body)
        self.assertIn('data-openhubbot-report-base="1"', body)
        self.assertIn("--s1:#0f766e", body)
        # Base stylesheet lands inside <head>, ahead of the author <style> so
        # author overrides keep winning on equal specificity.
        self.assertLess(body.index('data-openhubbot-report-base="1"'), body.index("<title>"))
        self.assertLess(
            body.index('data-openhubbot-report-base="1"'),
            body.index("body{font-family:sans-serif}"),
        )

        # Standard hub auth also works without a signature.
        status, _, body = self._req_raw("GET", f"/api/hubbot/reports/{report_id}/html")
        self.assertEqual(status, 200)
        self.assertIn(html_rest, body)
        self.assertIn('data-openhubbot-report-base="1"', body)

    def test_create_html_report_rejects_empty_body_html(self) -> None:
        # Track H1 fail-closed guard: format=html demands a real body; an
        # empty or whitespace-only body_html must 400 and persist no row.
        for payload in (
            {"title": "빈 HTML", "format": "html"},
            {"title": "빈 HTML", "format": "html", "body_html": ""},
            {"title": "빈 HTML", "format": "html", "body_html": "   \n\t "},
            # No explicit format: a whitespace body still self-describes as
            # html and hits the same guard.
            {"title": "빈 HTML", "body_html": "  "},
        ):
            status, data = self._req("POST", "/api/hubbot/reports", payload)
            self.assertEqual(status, 400)
            self.assertEqual(data.get("error"), "invalid_request")
            self.assertEqual(data.get("message"), "body_html is required when format is html")

        # Nothing was persisted: the list stays empty (no 0-byte HTML rows).
        status, data = self._req("GET", "/api/hubbot/reports?status=all")
        self.assertEqual(status, 200)
        self.assertEqual(data["reports"], [])

    def test_html_view_injects_base_design_system_and_preserves_author_style(self) -> None:
        # Track H1: a minimal semantic report (.wrap/.kpis/.grid2) is served
        # with the editorial base design system injected before the author
        # <style>, so author overrides keep winning on equal specificity.
        html_body = (
            '<!DOCTYPE html><html><head><title>에디토리얼 브리핑</title>'
            '<style>.kpi{border-color:#123456}.num.pos{color:#004400}</style></head>'
            '<body><div class="wrap">'
            '<header><span class="badge">weekly</span><h1>에디토리얼 브리핑</h1><p class="sub">2026년 2주차</p></header>'
            '<section class="kpis">'
            '<div class="kpi"><span class="kl">매출</span><div class="kv">1,240만원</div><span class="ks">전주 대비 +8%</span></div>'
            '<div class="kpi"><span class="kl">처리 건수</span><div class="kv">37</div><span class="ks2">지연 2건</span></div>'
            '</section>'
            '<div class="grid2">'
            '<div class="panel"><h2>추이</h2>'
            '<svg class="chart" viewBox="0 0 320 160" role="img" aria-label="주간 매출 추이">'
            '<line class="grid" x1="0" y1="130" x2="320" y2="130"/>'
            '<rect class="b1" x="20" y="60" width="40" height="70"/>'
            '<rect class="b2" x="80" y="40" width="40" height="90"/>'
            '<text class="val" x="40" y="54">70</text>'
            '<text class="axis" x="40" y="148">1주</text>'
            '</svg>'
            '<ul class="legend"><li><span class="sw"></span>매출</li></ul></div>'
            '<div class="tw"><table><thead><tr><th>항목</th><th class="num">금액</th></tr></thead>'
            '<tbody><tr><td>매출</td><td class="num pos">+8%</td></tr><tr class="tot"><td>합계</td><td class="num">1,240</td></tr></tbody></table></div>'
            '</div>'
            '<details class="card"><summary>부록</summary><ul class="bul"><li>상세 지표</li></ul></details>'
            '<p class="note">각주: 데이터는 사내 대장 기준</p>'
            '<footer>HubBot 생성 리포트</footer>'
            '</div></body></html>'
        )
        status, data = self._req("POST", "/api/hubbot/reports", {
            "title": "에디토리얼 브리핑",
            "body_md": "# 브리핑",
            "body_html": html_body,
        })
        self.assertEqual(status, 201)
        report_id = data["id"]
        # Stored body stays raw.
        self.assertEqual(data["report"]["body_html"], html_body)

        status, headers, body = self._req_raw("GET", f"/api/hubbot/reports/{report_id}/html")
        self.assertEqual(status, 200)
        self.assertTrue(headers.get("Content-Type", "").startswith("text/html"))
        # Base design system markers.
        self.assertIn('data-openhubbot-report-base="1"', body)
        self.assertIn("--s1:#0f766e", body)
        self.assertIn("--s2:#eb6834", body)
        self.assertIn("--s3:#2a78d6", body)
        self.assertIn("--neg:#d03b3b", body)
        self.assertIn("--pos:#006300", body)
        self.assertIn("max-width:1080px", body)
        self.assertIn(".grid2{display:grid;grid-template-columns:minmax(0,1.5fr) minmax(0,1fr)", body)
        # SVG-native chart rules (#6): bars are <rect> fills, never <div>
        # heights, and the body font is the Korean system sans stack.
        self.assertIn(".b1{fill:var(--s1)}", body)
        self.assertIn(".chart{width:100%;height:auto;display:block}", body)
        self.assertNotIn(".b1{height:", body)
        self.assertNotIn("Georgia", body)
        # Defensive SVG line/donut rules: polylines and rings never fall back
        # to SVG's default solid-black fill, and .chart polyline sets no
        # stroke so .l2..l5 classes and inline stroke="..." still win.
        self.assertIn(".chart polyline{fill:none;stroke-linecap:round;stroke-linejoin:round}", body)
        polyline_rule = body.split(".chart polyline{", 1)[1].split("}", 1)[0]
        self.assertNotIn("stroke:", polyline_rule)
        self.assertIn(":where(.chart) polyline:not([class]):not([stroke]){stroke:var(--s1);stroke-width:2.5}", body)
        self.assertIn(".l1{stroke:var(--s1)}", body)
        self.assertIn(".ring{fill:none;stroke-linecap:round}", body)
        self.assertNotIn("<script", body)
        self.assertEqual(
            headers.get("Content-Security-Policy"),
            "default-src 'none'; style-src 'unsafe-inline'; img-src data: https:; font-src data: https:; frame-ancestors 'self'",
        )
        self.assertIn("details.card", body)
        self.assertIn("@media (prefers-color-scheme:dark)", body)
        self.assertIn("@media print", body)
        # Author markup and override stylesheet are preserved. Injection only
        # touches the inside of <head>, so everything from <body> onward stays
        # contiguous, and the author <style> block survives verbatim.
        head_prefix, html_rest = html_body.split("<head>", 1)
        self.assertIn(f"{head_prefix}<head>", body)
        self.assertIn(html_rest, body)
        self.assertIn(".kpi{border-color:#123456}.num.pos{color:#004400}", body)
        # Override ordering: base style tag sits inside <head>, strictly
        # before the author <style> that follows it.
        base_idx = body.index('data-openhubbot-report-base="1"')
        author_idx = body.index(".kpi{border-color:#123456}")
        self.assertLess(base_idx, author_idx)
        self.assertLess(base_idx, body.index("</head>"))

        # Injection is idempotent: the marker appears exactly once.
        self.assertEqual(body.count("data-openhubbot-report-base"), 1)

    def test_html_view_wraps_fragment_with_doctype_and_viewport(self) -> None:
        # Fragment HTML (no <head>/<html>, e.g. the guideline skeleton that
        # starts with <div class="wrap">) is auto-wrapped into a complete
        # HTML5 document so mobile browsers get charset + viewport meta and
        # the injected base stylesheet lands in a real <head>.
        fragment = (
            '<div class="wrap">'
            '<header><div><h1>프래그먼트 브리핑</h1><div class="sub">뷰포트 자동 감싸기</div></div>'
            '<span class="badge">weekly</span></header>'
            '<section class="panel"><h2>요약</h2><p>본문 내용이 그대로 보존된다.</p></section>'
            '</div>'
        )
        _, created = self._req("POST", "/api/hubbot/reports", {
            "title": "프래그먼트 브리핑",
            "body_md": "# 프래그먼트",
            "body_html": fragment,
        })
        self.assertEqual(created["report"]["body_html"], fragment)
        report_id = created["id"]

        status, headers, body = self._req_raw("GET", f"/api/hubbot/reports/{report_id}/html")
        self.assertEqual(status, 200)
        self.assertTrue(headers.get("Content-Type", "").startswith("text/html"))
        # Complete HTML5 shell with charset and viewport meta.
        self.assertTrue(body.startswith("<!DOCTYPE html>"))
        self.assertIn('<html lang="ko">', body)
        self.assertIn("<meta charset=\"utf-8\">", body)
        self.assertIn('<meta name="viewport" content="width=device-width,initial-scale=1">', body)
        self.assertIn("<head>", body)
        self.assertIn("</head><body>", body)
        self.assertTrue(body.rstrip().endswith("</body></html>"))
        # Base design system injected inside the wrapped <head>.
        self.assertIn('data-openhubbot-report-base="1"', body)
        self.assertLess(body.index("<meta charset"), body.index('data-openhubbot-report-base="1"'))
        self.assertLess(body.index('data-openhubbot-report-base="1"'), body.index("</head>"))
        # Author content survives verbatim inside <body>.
        self.assertIn(f"<body>{fragment}</body>", body)
        # Still zero scripts and idempotent injection.
        self.assertNotIn("<script", body)
        self.assertEqual(body.count("data-openhubbot-report-base"), 1)

    def test_html_view_rejects_expired_signature(self) -> None:
        import hashlib
        import hmac as hmac_mod
        _, created = self._req("POST", "/api/hubbot/reports", {"title": "만료 링크", "body_html": "<p>hi</p>"})
        report_id = created["id"]
        exp = int(time.time()) - 3600
        sig = hmac_mod.new(TOKEN.encode(), f"{report_id}.{exp}".encode(), hashlib.sha256).hexdigest()
        path = f"/api/hubbot/reports/{report_id}/html?exp={exp}&sig={sig}"
        status, _, _ = self._req_raw("GET", path, token=None)
        self.assertEqual(status, 401)

    def test_html_view_404_for_missing_report_or_markdown_only_body(self) -> None:
        _, created = self._create("마크다운 단독", body_md="# md")
        report_id = created["id"]
        status, data = self._req("GET", f"/api/hubbot/reports/{report_id}/html")
        self.assertEqual(status, 404)
        status, data = self._req("GET", "/api/hubbot/reports/999999/html")
        self.assertEqual(status, 404)

    def test_patch_report_html_body_and_format_validation(self) -> None:
        _, created = self._create("HTML 패치 대상", body_md="초본")
        report_id = created["id"]
        self.assertFalse(created["report"]["has_html"])
        self.assertEqual(created["report"]["format"], "markdown")

        # PATCHing an HTML body auto-sets format to 'html'.
        status, data = self._req("PATCH", f"/api/hubbot/reports/{report_id}", {"body_html": "<p>html 본문</p>"})
        self.assertEqual(status, 200)
        self.assertTrue(data["report"]["has_html"])
        self.assertEqual(data["report"]["format"], "html")
        self.assertEqual(data["report"]["body_html"], "<p>html 본문</p>")

        # Clearing the HTML body falls back to markdown format.
        status, data = self._req("PATCH", f"/api/hubbot/reports/{report_id}", {"body_html": ""})
        self.assertEqual(status, 200)
        self.assertFalse(data["report"]["has_html"])
        self.assertEqual(data["report"]["format"], "markdown")

        # Explicit invalid format and oversized body_html are rejected.
        status, _ = self._req("PATCH", f"/api/hubbot/reports/{report_id}", {"format": "bogus"})
        self.assertEqual(status, 400)
        status, _ = self._req("POST", "/api/hubbot/reports", {"title": "x", "body_html": "y" * 400_001})
        self.assertEqual(status, 400)
        status, _ = self._req("POST", "/api/hubbot/reports", {"title": "x", "format": "pdf"})
        self.assertEqual(status, 400)

        # Explicit markdown format with an HTML body is honored as-is.
        status, data = self._req("POST", "/api/hubbot/reports", {"title": "명시 형식", "body_html": "<p>z</p>", "format": "markdown"})
        self.assertEqual(status, 201)
        self.assertEqual(data["report"]["format"], "markdown")
        self.assertTrue(data["report"]["has_html"])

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

# --- html_view_url public origin (#219) ------------------------------------

class HubBotReportsPublicUrlEnvTests(HubBotReportsBrokerBase):
    """With CLAUDE_PEERS_PUBLIC_URL set, every html_view_url uses its origin."""

    broker_extra_env = {"CLAUDE_PEERS_PUBLIC_URL": "https://hub.example.com/"}

    def test_html_view_url_prefers_configured_public_url(self) -> None:
        status, data = self._req("POST", "/api/hubbot/reports", {
            "title": "공개 URL 리포트",
            "summary": "public env",
            "body_md": "# 본문",
            "body_html": "<h1>공개 URL 리포트</h1><p>본문</p>",
        })
        self.assertEqual(status, 201)
        self.assertTrue(data["report"]["html_view_url"].startswith(
            "https://hub.example.com/api/hubbot/reports/"
        ))

        # The list and detail endpoints resolve the same public origin.
        status, detail = self._req("GET", f"/api/hubbot/reports/{data['id']}")
        self.assertEqual(status, 200)
        self.assertTrue(detail["report"]["html_view_url"].startswith(
            "https://hub.example.com/api/hubbot/reports/"
        ))
        status, listed = self._req("GET", "/api/hubbot/reports")
        self.assertEqual(status, 200)
        self.assertTrue(listed["reports"][0]["html_view_url"].startswith(
            "https://hub.example.com/api/hubbot/reports/"
        ))


class HubBotReportsForwardedOriginTests(HubBotReportsBrokerBase):
    """Without the env var, proxy forward headers then request origin apply."""

    def _create_html_report(self, title: str) -> tuple[int, dict[str, Any]]:
        return self._req("POST", "/api/hubbot/reports", {
            "title": title,
            "summary": "origin fallback",
            "body_md": "# 본문",
            "body_html": f"<h1>{title}</h1><p>본문</p>",
        })

    def test_html_view_url_honors_forwarded_proxy_headers(self) -> None:
        status, data = self._req(
            "POST",
            "/api/hubbot/reports",
            {"title": "프록시 리포트", "body_html": "<p>프록시 본문</p>"},
            headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "proxy.example.com"},
        )
        self.assertEqual(status, 201)
        self.assertTrue(data["report"]["html_view_url"].startswith(
            "https://proxy.example.com/api/hubbot/reports/"
        ))

    def test_html_view_url_falls_back_to_request_origin(self) -> None:
        status, data = self._create_html_report("로컬 폴백 리포트")
        self.assertEqual(status, 201)
        self.assertTrue(data["report"]["html_view_url"].startswith(
            f"{self.base}/api/hubbot/reports/"
        ))


if __name__ == "__main__":
    unittest.main()
