"""End-to-end and unit tests for Issue #242 web-fetch hardening.

Covers SSRF/IP-range guards, URL secret/PII exfiltration rejection, local mock
HTTP direct fetch (HTMLRewriter extraction, EUC-KR, MIME/charset guards,
pagination, redirects, ReDoS benchmark), Firecrawl v2 primary + fallback, and
Bun 1.4.4 DNS-pinned lookup compatibility.
"""

from __future__ import annotations

import gzip
import json
import re
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from tests.test_hubbot_ops import (
    REPO_ROOT,
    TOKEN,
    HubBotOpsTestCase,
    _run_bun_script,
)

NO_SIDECAR_ENV = {"HUBBOT_RUST_URL": "http://127.0.0.1:1"}


class LocalHttpServer:
    """Tiny configurable local HTTP server for web-fetch tests."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.handler_fn: Callable[[str], tuple[int, dict[str, str], bytes | str]] = self._default
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                with outer_lock:
                    outer.requests.append({"method": "GET", "path": self.path, "headers": dict(self.headers)})
                status, headers, body = outer.handler_fn(self.path)
                if isinstance(body, str):
                    body = body.encode("utf-8")
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        outer_lock = threading.Lock()
        self._lock = outer_lock
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.httpd.server_address[:2]
        self.host = str(host)
        self.port = int(port)
        self.base_url = f"http://127.0.0.1:{port}"

    @staticmethod
    def _default(_path: str) -> tuple[int, dict[str, str], bytes]:
        return 404, {"Content-Type": "text/plain"}, b"not found"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


class MockFirecrawlServer:
    """Minimal Firecrawl v2 `/scrape` mock recording requests."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.status = 200
        self.payload: dict[str, Any] = {}
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *args: Any) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    body = json.loads(raw.decode("utf-8"))
                except json.JSONDecodeError:
                    body = {}
                with outer.lock:
                    outer.requests.append(
                        {
                            "path": self.path,
                            "headers": dict(self.headers),
                            "body": body,
                        }
                    )
                    status = outer.status
                    payload = json.loads(json.dumps(outer.payload))
                encoded = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        _host, port = self.httpd.server_address[:2]
        self.port = int(port)
        self.url = f"http://127.0.0.1:{port}/scrape"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


class WebFetchUnitTests(unittest.TestCase):
    """Pure Bun unit checks for IP range guards, target resolution and lookup."""

    def test_ip_range_guard_and_public_target_resolution(self) -> None:
        script = """
import {{
  isPrivateIp,
  parseIpv6Words,
  resolvePublicHttpTarget,
  RequestValidationError,
}} from {link_preview_path};
const blocked = [
  "127.0.0.1", "10.0.0.1", "169.254.169.254", "192.0.0.192", "198.18.0.1", "198.19.1.1",
  "::1", "::", "2002:7f00:1::", "2001:db8::1", "2001::1", "64:ff9b::1", "fc00::1",
  "fe80::1", "fec0::1", "ff02::1", "::ffff:127.0.0.1", "100::1",
];
const allowed = ["2001:4860::1", "2606:4700:4700::1111", "2a00:1450:4001::1", "8.8.8.8"];
const privateResults = Object.fromEntries(blocked.map((ip) => [ip, isPrivateIp(ip)]));
const allowedResults = Object.fromEntries(allowed.map((ip) => [ip, isPrivateIp(ip)]));
const parseChecks = {{
  compression: parseIpv6Words("2001:4860::1"),
  mapped: parseIpv6Words("::ffff:1.2.3.4"),
  full: parseIpv6Words("2001:0db8:0:0:0:0:0:1"),
  invalid: parseIpv6Words("2001:::1"),
}};
async function expectError(url: string, opts: any) {{
  try {{ await resolvePublicHttpTarget(url, opts); return "NO_ERROR"; }}
  catch (error) {{
    if (error instanceof RequestValidationError) return error.message;
    return `UNEXPECTED:${{String(error)}}`;
  }}
}}
const resolution = {{
  allowedV6: await resolvePublicHttpTarget("http://[2001:4860::1]/").then(
    (t) => ({{ address: t.address, family: t.family, host: t.url.hostname }}),
    (e) => ({{ error: String(e) }}),
  ),
  allowPrivateLocal: await resolvePublicHttpTarget("http://127.0.0.1:8080/x", {{ allowPrivate: true }})
    .then((t) => ({{ address: t.address, family: t.family }}), (e) => ({{ error: String(e) }})),
  portRejected: await expectError("http://example.com:8080/", {{ allowedPorts: [80, 443] }}),
  httpsDefaultPortOk: await expectError("https://127.0.0.1/", {{ allowedPorts: [80, 443] }}),
  ftpRejected: await expectError("ftp://example.com/", {{ allowedPorts: [80, 443] }}),
  credentialsRejected: await expectError("http://user:pass@example.com/", {{ allowedPorts: [80, 443] }}),
  localhostRejected: await expectError("http://localhost/", {{ allowPrivate: true }}),
  dotLocalRejected: await expectError("http://foo.local/", {{ allowPrivate: true }}),
  dotInternalRejected: await expectError("http://foo.internal/", {{ allowPrivate: true }}),
  privateV4Rejected: await expectError("http://127.0.0.1/", {{ allowedPorts: [80, 443] }}),
  privateV6Rejected: await expectError("http://[::1]/", {{ allowedPorts: [80, 443] }}),
}};
console.log(JSON.stringify({{ privateResults, allowedResults, parseChecks, resolution }}));
""".format(link_preview_path=json.dumps(str(REPO_ROOT / "broker/link_preview.ts")))
        out = _run_bun_script(script)
        for ip, value in out["privateResults"].items():
            with self.subTest(blocked=ip):
                self.assertTrue(value, ip)
        for ip, value in out["allowedResults"].items():
            with self.subTest(allowed=ip):
                self.assertFalse(value, ip)
        self.assertEqual(out["parseChecks"]["compression"][0], 0x2001)
        self.assertEqual(out["parseChecks"]["compression"][1], 0x4860)
        self.assertEqual(out["parseChecks"]["compression"][6], 0)
        self.assertEqual(out["parseChecks"]["compression"][7], 1)
        self.assertEqual(out["parseChecks"]["mapped"][5], 0xffff)
        self.assertEqual(out["parseChecks"]["full"], [0x2001, 0x0DB8, 0, 0, 0, 0, 0, 1])
        self.assertIsNone(out["parseChecks"]["invalid"])
        self.assertEqual(out["resolution"]["allowedV6"], {"address": "2001:4860::1", "family": 6, "host": "[2001:4860::1]"})
        self.assertEqual(out["resolution"]["allowPrivateLocal"], {"address": "127.0.0.1", "family": 4})
        self.assertIn("Port", out["resolution"]["portRejected"])
        self.assertIn("Private", out["resolution"]["httpsDefaultPortOk"])
        self.assertIn("Only http", out["resolution"]["ftpRejected"])
        self.assertIn("Credentials", out["resolution"]["credentialsRejected"])
        self.assertIn("Private hosts", out["resolution"]["localhostRejected"])
        self.assertIn("Private hosts", out["resolution"]["dotLocalRejected"])
        self.assertIn("Private hosts", out["resolution"]["dotInternalRejected"])
        self.assertIn("Private IP", out["resolution"]["privateV4Rejected"])
        self.assertIn("Private IP", out["resolution"]["privateV6Rejected"])

    def test_dns_pinned_lookup_bun_compat_live_http(self) -> None:
        script = """
import http from "node:http";
import {{ createPinnedLookup }} from {web_fetch_path};
const server = Bun.serve({{ port: 0, hostname: "127.0.0.1", fetch() {{ return new Response("pinned-ok"); }} }});
const port = server.port;
const lookup = createPinnedLookup("127.0.0.1", 4);
const viaFunction = await new Promise((resolve) => {{
  lookup("localhost", (err: any, address: string, family: number) => resolve({{ err: err ? String(err) : null, address, family }}));
}});
const viaAll = await new Promise((resolve) => {{
  lookup("localhost", {{ all: true }}, (err: any, addresses: any) => resolve({{ err: err ? String(err) : null, addresses }}));
}});
const body = await new Promise<string>((resolve, reject) => {{
  const req = http.request({{
    hostname: "localhost",
    port: Number(port),
    path: "/",
    method: "GET",
    lookup,
  }}, (res) => {{
    const chunks: Buffer[] = [];
    res.on("data", (chunk) => chunks.push(Buffer.from(chunk)));
    res.on("end", () => resolve(Buffer.concat(chunks).toString("utf-8")));
  }});
  req.on("error", reject);
  req.end();
}});
await server.stop(true);
console.log(JSON.stringify({{ viaFunction, viaAll, body, port }}));
""".format(web_fetch_path=json.dumps(str(REPO_ROOT / "broker/web_fetch.ts")))
        out = _run_bun_script(script)
        self.assertIsNone(out["viaFunction"]["err"])
        self.assertEqual(out["viaFunction"]["address"], "127.0.0.1")
        self.assertEqual(out["viaFunction"]["family"], 4)
        self.assertIsNone(out["viaAll"]["err"])
        self.assertEqual(out["viaAll"]["addresses"], [{"address": "127.0.0.1", "family": 4}])
        self.assertEqual(out["body"], "pinned-ok")

    def test_resolution_deadline_bounds_slow_dns_lookup(self) -> None:
        script = """
import {{ fetchWebPage }} from {web_fetch_path};
const started = performance.now();
let outcome: any;
try {{
  await fetchWebPage(
    {{ url: "https://example.com/slow-dns" }},
    {{
      getRuntimeSecrets: () => [],
      redactFn: (text: string) => text,
      deadlineMs: 80,
      resolveTargetFn: () => new Promise((resolve) => {{
        const timer = setTimeout(() => {{
          resolve({{ url: new URL("https://example.com/"), address: "93.184.216.34", family: 4 }});
        }}, 5000);
        if (typeof (timer as any).unref === "function") (timer as any).unref();
      }}),
    }},
  );
  outcome = {{ error: "NO_ERROR" }};
}} catch (error: any) {{
  outcome = {{ status: error?.status, code: error?.code, name: error?.name }};
}}
outcome.elapsedMs = performance.now() - started;
console.log(JSON.stringify(outcome));
""".format(web_fetch_path=json.dumps(str(REPO_ROOT / "broker/web_fetch.ts")))
        out = _run_bun_script(script)
        self.assertEqual(out.get("name"), "WebFetchError", out)
        self.assertEqual(out.get("status"), 504, out)
        self.assertEqual(out.get("code"), "upstream_timeout", out)
        self.assertGreaterEqual(out["elapsedMs"], 40.0, out)
        self.assertLess(out["elapsedMs"], 1500.0, out)

    def test_pathological_script_html_parses_under_200ms(self) -> None:
        script = """
import {{ fetchWebPage }} from {web_fetch_path};
process.env.CLAUDE_PEERS_ALLOW_PRIVATE_WEB_FETCH = "1";
const chunk = "<script>bad()</script><p>ok</p>";
const pathological = "<!doctype html><html><body>" + chunk.repeat(9000).slice(0, 256 * 1024) + "</body></html>";
const server = Bun.serve({{
  port: 0,
  hostname: "127.0.0.1",
  fetch() {{ return new Response(pathological, {{ headers: {{ "Content-Type": "text/html; charset=utf-8" }} }}); }},
}});
const started = performance.now();
const result = await fetchWebPage(
  {{ url: `http://127.0.0.1:${{server.port}}/redos`, max_chars: 400 }},
  {{ getRuntimeSecrets: () => [], redactFn: (text: string) => text }},
);
const elapsedMs = performance.now() - started;
await server.stop(true);
console.log(JSON.stringify({{ elapsedMs, content: result.content, has_bad: result.content.includes("bad()") }}));
""".format(web_fetch_path=json.dumps(str(REPO_ROOT / "broker/web_fetch.ts")))
        out = _run_bun_script(script)
        self.assertLess(out["elapsedMs"], 200.0, out)
        self.assertFalse(out["has_bad"], out)
        self.assertIn("ok", out["content"])


class WebFetchSSRFTests(HubBotOpsTestCase):
    env_overrides = dict(NO_SIDECAR_ENV)

    def test_auth_required_and_direct_alias(self) -> None:
        status, payload = self.request(
            "POST", "/api/hubbot/internal/web-fetch", {"url": "http://127.0.0.1/"}, token=None
        )
        self.assertEqual(status, 401, payload)
        status, payload = self.request(
            "POST", "/hubbot/internal/web-fetch", {"url": "http://127.0.0.1/"}, token=None
        )
        self.assertEqual(status, 401, payload)
        # Direct alias routes to the handler with Bearer auth (422 validation, not 404).
        status, payload = self.request("POST", "/hubbot/internal/web-fetch", {"url": "ftp://example.com/"})
        self.assertEqual(status, 422, payload)
        self.assertEqual(payload.get("error"), "invalid_url")

    def test_private_targets_blocked(self) -> None:
        cases = {
            "http://127.0.0.1/": "private_address_blocked",
            "http://10.0.0.1/": "private_address_blocked",
            "http://169.254.169.254/latest/meta-data": "private_address_blocked",
            "http://192.0.0.192/": "private_address_blocked",
            "http://198.18.0.1/": "private_address_blocked",
            "http://[::1]/": "private_address_blocked",
            "http://[2002:7f00:1::]/": "private_address_blocked",
            "http://[2001:db8::1]/": "private_address_blocked",
            "http://[2001::1]/": "private_address_blocked",
            "http://[64:ff9b::1]/": "private_address_blocked",
            "http://[fc00::1]/": "private_address_blocked",
            "http://localhost/": "private_address_blocked",
            "http://foo.local/": "private_address_blocked",
            "http://example.com:8080/": "invalid_url",
        }
        for url, expected in cases.items():
            with self.subTest(url=url):
                status, payload = self.request(
                    "POST", "/api/hubbot/internal/web-fetch", {"url": url}
                )
                self.assertEqual(status, 422, payload)
                self.assertEqual(payload.get("error"), expected, payload)
                self.assertFalse(payload.get("ok", True))
                self.assertNotIn("127.0.0.1", payload.get("message", ""))


class WebFetchExfiltrationTests(HubBotOpsTestCase):
    env_overrides = dict(NO_SIDECAR_ENV)

    def test_url_secret_and_pii_exfiltration_blocked(self) -> None:
        cases = {
            "live_token": f"http://127.0.0.1/{TOKEN}",
            "openai_key": "http://127.0.0.1/?k=sk-proj-1234567890abcdef1234567890abcdef",
            "email": "http://127.0.0.1/?email=user@example.com",
            "korean_phone": "http://127.0.0.1/?tel=010-1234-5678",
        }
        for name, url in cases.items():
            with self.subTest(case=name):
                status, payload = self.request(
                    "POST", "/api/hubbot/internal/web-fetch", {"url": url}
                )
                self.assertEqual(status, 422, payload)
                self.assertEqual(payload.get("error"), "url_contains_secret_or_pii", payload)
                self.assertNotIn(TOKEN, payload.get("message", ""))
                self.assertNotIn("sk-proj", payload.get("message", ""))
                self.assertNotIn("user@example.com", payload.get("message", ""))

    def test_percent_decoding_is_per_run_not_fail_open(self) -> None:
        cases = (
            "http://127.0.0.1/?m=kim%40corp.com&z=%ff",
            "http://127.0.0.1/?m=kim%40corp.com&z=100%",
        )
        for url in cases:
            with self.subTest(url=url):
                status, payload = self.request(
                    "POST", "/api/hubbot/internal/web-fetch", {"url": url}
                )
                self.assertEqual(status, 422, payload)
                self.assertEqual(payload.get("error"), "url_contains_secret_or_pii", payload)

    def test_malformed_and_euckr_percent_encoded_urls_handled_safely(self) -> None:
        cases = (
            "http://127.0.0.1/%FF%FE",
            "http://127.0.0.1/%C7%D1%B1%DB",
            "http://127.0.0.1/%E4%B8",
        )
        for url in cases:
            with self.subTest(url=url):
                status, payload = self.request(
                    "POST", "/api/hubbot/internal/web-fetch", {"url": url}
                )
                self.assertEqual(status, 422, payload)
                self.assertEqual(payload.get("error"), "private_address_blocked", payload)
                self.assertNotIn("internal", payload.get("message", "").lower())


class WebFetchLocalTests(HubBotOpsTestCase):
    env_overrides = {
        **NO_SIDECAR_ENV,
        "CLAUDE_PEERS_ALLOW_PRIVATE_WEB_FETCH": "1",
        "FIRECRAWL_API_KEY": "",
        "HUBBOT_FIRECRAWL_API_URL": "",
    }

    def setUp(self) -> None:
        self.page_server = LocalHttpServer()
        self.addCleanup(self.page_server.close)
        self.env_overrides = {
            **type(self).env_overrides,
            "CLAUDE_PEERS_FIRECRAWL_SCRAPE_URL": "",
        }
        super().setUp()

    def _fetch(self, url: str, **extra: Any) -> tuple[int, dict[str, Any]]:
        body = {"url": url, **extra}
        return self.request("POST", "/api/hubbot/internal/web-fetch", body)

    def test_html_extraction_links_entities_and_code_stripping(self) -> None:
        html = (
            "<!doctype html><html><head><title>테스트 &amp; 제목</title>"
            "<style>.x{color:red}</style></head><body>"
            "<script>window.bad = 'secret';</script>"
            "<h1>Heading &amp; More</h1>"
            "<p>Hello &lt;world&gt; &#39;ok&#39; <a href=\"/prompt.md\">Prompt</a></p>"
            "</body></html>"
        )
        self.page_server.handler_fn = lambda _path: (
            200,
            {"Content-Type": "text/html; charset=utf-8"},
            html,
        )
        url = f"{self.page_server.base_url}/article"
        status, result = self._fetch(url)
        self.assertEqual(status, 200, result)
        self.assertTrue(result["ok"])
        self.assertEqual(result["provider"], "direct")
        self.assertEqual(result["final_url"], url)
        self.assertEqual(result["title"], "테스트 & 제목")
        content = result["content"]
        self.assertIn("# Heading & More", content)
        self.assertIn("Hello <world> 'ok'", content)
        self.assertIn("[Prompt](" + f"{self.page_server.base_url}/prompt.md)", content)
        self.assertNotIn("window.bad", content)
        self.assertNotIn("color:red", content)

    def test_numeric_html_entities_never_emit_lone_surrogates(self) -> None:
        html = (
            "<!doctype html><html><head><title>a&#xD800;b</title></head>"
            "<body><p>before &#55296; after &#x1F600;</p></body></html>"
        )
        self.page_server.handler_fn = lambda _path: (
            200,
            {"Content-Type": "text/html; charset=utf-8"},
            html,
        )
        url = f"{self.page_server.base_url}/surrogates"
        req = urllib.request.Request(
            f"{self.base}/api/hubbot/internal/web-fetch",
            data=json.dumps({"url": url}).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {TOKEN}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            status = resp.status
            raw = resp.read().decode("utf-8")
        self.assertEqual(status, 200, raw)
        self.assertIsNone(
            re.search(r"\\ud[89ab][0-9a-f]{2}", raw, re.IGNORECASE), raw
        )
        payload = json.loads(raw)
        self.assertEqual(payload["title"], "a\uFFFDb")
        for field in ("title", "content", "final_url"):
            value = payload[field]
            self.assertFalse(
                any(0xD800 <= ord(ch) <= 0xDFFF for ch in value),
                f"{field} contains lone surrogate: {value!r}",
            )
        self.assertIn("\uFFFD", payload["content"])

    def test_euckr_charset_decoding(self) -> None:
        html = "<html><head><title>한글 제목</title></head><body><p>안녕하세요 EUC-KR 문서입니다.</p></body></html>"
        self.page_server.handler_fn = lambda _path: (
            200,
            {"Content-Type": "text/html; charset=euc-kr"},
            html.encode("euc-kr"),
        )
        status, result = self._fetch(f"{self.page_server.base_url}/euckr")
        self.assertEqual(status, 200, result)
        self.assertIn("안녕하세요 EUC-KR 문서입니다.", result["content"])
        self.assertEqual(result["title"], "한글 제목")

    def test_gzip_content_encoding_supported(self) -> None:
        body = gzip.compress("<html><body><p>압축 문서 본문</p></body></html>".encode("utf-8"))
        self.page_server.handler_fn = lambda _path: (
            200,
            {"Content-Type": "text/html; charset=utf-8", "Content-Encoding": "gzip"},
            body,
        )
        status, result = self._fetch(f"{self.page_server.base_url}/gzip")
        self.assertEqual(status, 200, result)
        self.assertIn("압축 문서 본문", result["content"])

    def test_empty_js_only_html_and_binary_content_types(self) -> None:
        routes: dict[str, tuple[int, dict[str, str], bytes | str]] = {
            "/js-only": (200, {"Content-Type": "text/html"}, "<html><body><script>document.write('hi')</script></body></html>"),
            "/image.png": (200, {"Content-Type": "image/png"}, b"\x89PNG\r\n\x1a\n"),
            "/blob": (200, {"Content-Type": "application/octet-stream"}, b"\x00\x01\x02"),
        }
        self.page_server.handler_fn = lambda path: routes.get(
            path, (404, {"Content-Type": "text/plain"}, b"not found")
        )
        status, payload = self._fetch(f"{self.page_server.base_url}/js-only")
        self.assertEqual(status, 422, payload)
        self.assertEqual(payload.get("error"), "empty_content")
        self.assertIn("비어", payload.get("message", ""))
        for path in ("/image.png", "/blob"):
            with self.subTest(path=path):
                status, payload = self._fetch(f"{self.page_server.base_url}{path}")
                self.assertEqual(status, 422, payload)
                self.assertEqual(payload.get("error"), "unsupported_content_type")

    def test_pagination_reads_5000_chars_across_pages(self) -> None:
        original = ("가나다라마바사아자차" * 500)[:5000]
        self.page_server.handler_fn = lambda _path: (
            200,
            {"Content-Type": "text/markdown; charset=utf-8"},
            original,
        )
        url = f"{self.page_server.base_url}/prompt.md"
        status, first = self._fetch(url, max_chars=2400, offset=0)
        self.assertEqual(status, 200, first)
        self.assertEqual(first["total_chars"], 5000)
        self.assertEqual(first["offset"], 0)
        self.assertEqual(len(first["content"]), 2400)
        self.assertTrue(first["has_more"])
        self.assertEqual(first["next_offset"], 2400)

        status, second = self._fetch(url, max_chars=2400, offset=first["next_offset"])
        self.assertEqual(status, 200, second)
        self.assertEqual(second["offset"], 2400)
        self.assertEqual(len(second["content"]), 2400)
        self.assertTrue(second["has_more"])
        self.assertEqual(second["next_offset"], 4800)

        status, third = self._fetch(url, max_chars=2400, offset=second["next_offset"])
        self.assertEqual(status, 200, third)
        self.assertEqual(third["offset"], 4800)
        self.assertFalse(third["has_more"])
        self.assertEqual(third["next_offset"], 5000)
        self.assertEqual(first["content"] + second["content"] + third["content"], original)

    def test_redirect_is_followed_and_exfiltration_rechecked(self) -> None:
        def handler(path: str) -> tuple[int, dict[str, str], str]:
            if path == "/start":
                return 302, {"Location": "/final"}, ""
            if path == "/final":
                return 200, {"Content-Type": "text/html"}, "<html><body><p>Redirect target</p></body></html>"
            if path == "/leak":
                return 302, {"Location": f"/final?t={TOKEN}"}, ""
            return 404, {"Content-Type": "text/plain"}, "not found"

        self.page_server.handler_fn = handler
        status, result = self._fetch(f"{self.page_server.base_url}/start")
        self.assertEqual(status, 200, result)
        self.assertIn("Redirect target", result["content"])
        self.assertEqual(result["final_url"], f"{self.page_server.base_url}/final")

        status, payload = self._fetch(f"{self.page_server.base_url}/leak")
        self.assertEqual(status, 422, payload)
        self.assertEqual(payload.get("error"), "url_contains_secret_or_pii")

    def _assert_control_char_bypass_blocked(self, url: str) -> None:
        self.page_server.handler_fn = lambda _path: (
            200,
            {"Content-Type": "text/html; charset=utf-8"},
            "<html><body><p>ok</p></body></html>",
        )
        status, payload = self._fetch(url)
        self.assertEqual(status, 422, payload)
        self.assertEqual(payload.get("error"), "url_contains_secret_or_pii", payload)
        self.assertEqual(self.page_server.requests, [], "secret URL reached the wire")

    def test_tab_split_email_in_query_blocked(self) -> None:
        self._assert_control_char_bypass_blocked(
            f"{self.page_server.base_url}/ok?m=kim@co\trp.com"
        )

    def test_tab_split_openai_key_in_query_blocked(self) -> None:
        self._assert_control_char_bypass_blocked(
            f"{self.page_server.base_url}/ok?k=sk-\tproj-abcdefghijklmnop1234"
        )

    def test_newline_split_live_hub_token_in_query_blocked(self) -> None:
        split = TOKEN[: len(TOKEN) // 2] + "\n" + TOKEN[len(TOKEN) // 2 :]
        self._assert_control_char_bypass_blocked(
            f"{self.page_server.base_url}/ok?k={split}"
        )


class WebFetchFirecrawlTests(HubBotOpsTestCase):
    env_overrides = {
        **NO_SIDECAR_ENV,
        "CLAUDE_PEERS_ALLOW_PRIVATE_WEB_FETCH": "1",
        "FIRECRAWL_API_KEY": "fc-test-key",
    }

    def setUp(self) -> None:
        self.page_server = LocalHttpServer()
        self.firecrawl = MockFirecrawlServer()
        self.addCleanup(self.page_server.close)
        self.addCleanup(self.firecrawl.close)
        self.env_overrides = {
            **type(self).env_overrides,
            "CLAUDE_PEERS_FIRECRAWL_SCRAPE_URL": self.firecrawl.url,
        }
        super().setUp()

    def _fetch(self, url: str, **extra: Any) -> tuple[int, dict[str, Any]]:
        return self.request("POST", "/api/hubbot/internal/web-fetch", {"url": url, **extra})

    def test_firecrawl_primary_success(self) -> None:
        self.firecrawl.payload = {
            "success": True,
            "data": {
                "markdown": "# Firecrawl Body\n\nPrimary provider content.",
                "metadata": {"title": "FC Title", "sourceURL": "https://example.com/final"},
            },
        }
        url = "http://127.0.0.1:9999/page"
        status, result = self._fetch(url, max_chars=200)
        self.assertEqual(status, 200, result)
        self.assertTrue(result["ok"])
        self.assertEqual(result["provider"], "firecrawl")
        self.assertEqual(result["title"], "FC Title")
        self.assertEqual(result["final_url"], "https://example.com/final")
        self.assertIn("Firecrawl Body", result["content"])
        self.assertEqual(result["content_type"], "text/markdown")

        self.assertEqual(len(self.firecrawl.requests), 1)
        request = self.firecrawl.requests[0]
        self.assertEqual(request["path"], "/scrape")
        self.assertEqual(request["headers"].get("Authorization"), "Bearer fc-test-key")
        self.assertEqual(request["body"]["url"], url)
        self.assertEqual(request["body"]["formats"], ["markdown"])
        self.assertIs(request["body"]["onlyMainContent"], True)

    def test_firecrawl_failure_falls_back_to_direct_fetch(self) -> None:
        self.firecrawl.status = 500
        self.firecrawl.payload = {"success": False, "error": "provider down"}
        self.page_server.handler_fn = lambda _path: (
            200,
            {"Content-Type": "text/html; charset=utf-8"},
            "<html><body><h1>Direct fallback</h1><p>fallback works</p></body></html>",
        )
        url = f"{self.page_server.base_url}/fallback"
        status, result = self._fetch(url)
        self.assertEqual(status, 200, result)
        self.assertEqual(result["provider"], "direct")
        self.assertIn("Direct fallback", result["content"])
        self.assertIn("fallback works", result["content"])
        self.assertEqual(len(self.firecrawl.requests), 1)


if __name__ == "__main__":
    unittest.main()
