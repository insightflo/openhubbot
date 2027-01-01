"""Adversarial verification suite for the isolated HubBot web observation
adapter and standalone SSRF-pinning egress proxy.

Verification boundary:
  These tests use deterministic local synthetic servers, synthetic DNS
  resolvers, and real local subprocess workers to verify adapter contracts,
  standalone egress proxy SSRF/DNS-pinning/fail-closed behavior, per-job
  ownership/concurrency/TTL, end-to-end cancellation + child process
  termination, minimal env stripping, and zero-query-leak logging. They do NOT
  certify real `blood-browser` engine safety (which requires isolated-VM tests).
"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import textwrap
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from tests.test_hubbot_ops import (
    REPO_ROOT,
    TOKEN,
    HubBotOpsTestCase,
    _run_bun_script,
)

NO_SIDECAR_ENV = {"HUBBOT_RUST_URL": "http://127.0.0.1:1"}


class MockWorkerServer:
    """Minimal mock isolated web worker for live broker HTTP integration tests."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.cancelled_jobs: list[str] = []
        self.mode_response: dict[str, Any] = {
            "ok": True,
            "final_url": "https://93.184.216.34/docs?secret_query=CANARY_QUERY_SECRET",
            "title": "Public\u202e Docs\u200b",
            "text": "Hello\u202e\U000e0001 World\u200b from isolated worker",
            "engine": "blood-browser-v0.1.14",
            "observed_at": "2027-01-01T00:00:00.000Z",
        }
        self.status_code = 200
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
                        {"path": self.path, "headers": dict(self.headers), "body": body}
                    )
                    if self.path.endswith("/cancel"):
                        outer.cancelled_jobs.append(str(body.get("job_id") or ""))
                        payload = {"ok": True, "cancelled": True}
                        status = 200
                    else:
                        payload = json.loads(json.dumps(outer.mode_response))
                        status = outer.status_code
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
        self.url = f"http://127.0.0.1:{port}"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


class StandaloneEgressProxyAndAdapterTests(unittest.TestCase):
    """Bun-driven synthetic adversarial tests for proxy, adapter, cancellation,
    fail-closed routing, env/file canaries, and zero-query logging."""

    def test_ssrf_matrix_ip_blocklist_and_dns_validation(self) -> None:
        proxy_mod = json.dumps(str(REPO_ROOT / "broker/web_egress_proxy.ts"))
        script = textwrap.dedent(
            f"""
            import {{
              isBlockedEgressIp,
              resolveAndValidateEgressTarget,
            }} from {proxy_mod};

            const mustBlockIps = [
              "0.0.0.1",
              "10.0.0.1",
              "100.64.0.1",
              "100.100.100.200",
              "127.0.0.1",
              "168.63.129.16",
              "169.254.169.254",
              "172.16.0.1",
              "172.31.255.254",
              "192.0.0.2",
              "192.0.2.1",
              "192.88.99.1",
              "192.168.1.1",
              "198.18.0.1",
              "198.51.100.1",
              "203.0.113.1",
              "224.0.0.1",
              "240.0.0.1",
              "255.255.255.255",
              "::",
              "::1",
              "::ffff:127.0.0.1",
              "::ffff:169.254.169.254",
              "::ffff:168.63.129.16",
              "::127.0.0.1",
              "64:ff9b::169.254.169.254",
              "fe80::1",
              "fc00::1",
              "fd12:3456::1",
              "ff02::1",
              "2001:db8::1",
              "2001::1",
              "2001:01ff::1",
              "2002:7f00:0001::1",
              "3fff::1",
              "0177.0.0.1",
              "not-an-ip",
            ];
            for (const ip of mustBlockIps) {{
              if (!isBlockedEgressIp(ip)) {{
                throw new Error(`Expected blocked IP: ${{ip}}`);
              }}
            }}

            const mustAllowIps = [
              "93.184.216.34",
              "1.1.1.1",
              "2606:2800:220:1:248:1893:25c8:1946",
            ];
            for (const ip of mustAllowIps) {{
              if (isBlockedEgressIp(ip)) {{
                throw new Error(`Expected public IP to be allowed: ${{ip}}`);
              }}
            }}

            // Hub self public IP & hostname explicit denylist.
            if (!isBlockedEgressIp("93.184.216.99", ["93.184.216.99"])) {{
              throw new Error("Hub self public IP must be blocked");
            }}
            let selfBlocked = false;
            try {{
              await resolveAndValidateEgressTarget("hub.self.test", 443, {{
                blockedHosts: ["hub.self.test"],
                lookupFn: async () => [{{ address: "93.184.216.34", family: 4 }}],
              }});
            }} catch (e: any) {{
              selfBlocked = e?.code === "private_address_blocked";
            }}
            if (!selfBlocked) throw new Error("Hub self hostname must be blocked");

            // Non-80/443 port blocked.
            let portBlocked = false;
            try {{
              await resolveAndValidateEgressTarget("public.test", 8080, {{
                lookupFn: async () => [{{ address: "93.184.216.34", family: 4 }}],
              }});
            }} catch (e: any) {{
              portBlocked = e?.code === "port_not_allowed";
            }}
            if (!portBlocked) throw new Error("Port 8080 must be blocked");

            // Mixed DNS answer (1 public + 1 private) must fail closed.
            let mixedBlocked = false;
            try {{
              await resolveAndValidateEgressTarget("mixed.test", 443, {{
                lookupFn: async () => [
                  {{ address: "93.184.216.34", family: 4 }},
                  {{ address: "169.254.169.254", family: 4 }},
                ],
              }});
            }} catch (e: any) {{
              mixedBlocked = e?.code === "private_address_blocked";
            }}
            if (!mixedBlocked) throw new Error("Mixed public+private DNS answer must fail closed");

            console.log(JSON.stringify({{ ok: true, blocked_count: mustBlockIps.length }}));
            """
        )
        data = _run_bun_script(script)
        self.assertTrue(data["ok"])
        self.assertGreaterEqual(data["blocked_count"], 35)

    def test_egress_proxy_http_redirect_dns_rebinding_connect_ws_auth_and_zero_query_logs(self) -> None:
        proxy_mod = json.dumps(str(REPO_ROOT / "broker/web_egress_proxy.ts"))
        script = textwrap.dedent(
            """
            import http from "node:http";
            import net from "node:net";
            import {
              createWebEgressProxyServer,
              type EgressAuditEvent,
            } from __PROXY_MOD__;

            // 1. Synthetic target HTTP + WebSocket + raw TCP echo server on loopback.
            let originHits = 0;
            let seenHeaders: Record<string, unknown> = {};
            const originServer = http.createServer((req, res) => {
              originHits += 1;
              seenHeaders = { ...req.headers };
              if (req.url?.startsWith("/redirect-loopback")) {
                res.writeHead(302, { Location: "http://127.0.0.1/secret" });
                res.end();
                return;
              }
              if (req.url?.startsWith("/redirect-imds")) {
                res.writeHead(302, { Location: "http://169.254.169.254/latest/meta-data/" });
                res.end();
                return;
              }
              if (req.url?.startsWith("/oversized")) {
                res.writeHead(200, { "Content-Type": "text/plain" });
                res.end("A".repeat(40_000));
                return;
              }
              res.writeHead(200, { "Content-Type": "text/plain" });
              res.end("OK_SYNTHETIC_ORIGIN");
            });
            originServer.on("upgrade", (req, socket) => {
              originHits += 1;
              socket.write(
                "HTTP/1.1 101 Switching Protocols\\r\\n" +
                "Upgrade: websocket\\r\\n" +
                "Connection: Upgrade\\r\\n\\r\\n"
              );
              socket.on("data", (buf) => socket.write(buf));
            });
            await new Promise<void>((resolve) => originServer.listen(0, "127.0.0.1", () => resolve()));
            const originPort = (originServer.address() as net.AddressInfo).port;

            // Synthetic CONNECT echo target (pretends to be a public 443 endpoint).
            const tunnelTarget = net.createServer((sock) => {
              sock.on("data", (chunk) => {
                sock.write(Buffer.concat([Buffer.from("TUNNEL:"), chunk]));
              });
            });
            await new Promise<void>((resolve) => tunnelTarget.listen(0, "127.0.0.1", () => resolve()));
            const tunnelPort = (tunnelTarget.address() as net.AddressInfo).port;

            // Deterministic synthetic DNS with rebinding:
            // rebind.test returns public 93.184.216.34 on odd calls, 127.0.0.1 on even calls.
            let rebindLookups = 0;
            const auditEvents: EgressAuditEvent[] = [];
            const PROXY_AUTH = "proxy-secret-token-xyz";
            const proxyAuthHeader = "Basic " + Buffer.from(`worker:${PROXY_AUTH}`).toString("base64");

            const proxy = await createWebEgressProxyServer({
              listenHost: "127.0.0.1",
              listenPort: 0,
              allowedMethods: ["GET", "HEAD"],
              blockedHosts: ["hub.self.test"],
              blockedIps: ["93.184.216.99"],
              proxyAuthToken: PROXY_AUTH,
              maxResponseBytes: 8192,
              maxTunnelBytes: 4096,
              requestTimeoutMs: 3000,
              lookupFn: async (host) => {
                if (host === "public.test") {
                  return [{ address: "93.184.216.34", family: 4 }];
                }
                if (host === "hubselfip.test") {
                  return [{ address: "93.184.216.99", family: 4 }];
                }
                if (host === "rebind.test") {
                  rebindLookups += 1;
                  if (rebindLookups === 1 || rebindLookups === 3) {
                    return [{ address: "93.184.216.34", family: 4 }];
                  }
                  return [{ address: "127.0.0.1", family: 4 }];
                }
                return [];
              },
              connectOverrideFn: (target) => {
                if (target.address === "93.184.216.34") {
                  return { host: "127.0.0.1", port: target.port === 443 ? tunnelPort : originPort };
                }
                return null;
              },
              onAudit: (ev) => auditEvents.push(ev),
            });

            function rawProxyRequest(raw: string): Promise<string> {
              return new Promise((resolve, reject) => {
                const sock = net.connect({ host: proxy.host, port: proxy.port });
                const chunks: Buffer[] = [];
                sock.setTimeout(2500, () => {
                  sock.destroy();
                  resolve(Buffer.concat(chunks).toString("utf-8"));
                });
                sock.on("connect", () => sock.write(raw));
                sock.on("data", (d) => {
                  chunks.push(d);
                  const str = Buffer.concat(chunks).toString("utf-8");
                  if (str.includes("\\r\\n\\r\\n")) {
                    if (str.startsWith("HTTP/1.1 200 Connection Established") || str.startsWith("HTTP/1.1 101 ")) {
                      sock.destroy();
                      resolve(str);
                    }
                  }
                });
                sock.on("end", () => resolve(Buffer.concat(chunks).toString("utf-8")));
                sock.on("error", reject);
              });
            }

            try {
              const unauth = await rawProxyRequest(
                "GET http://public.test/page HTTP/1.1\\r\\nHost: public.test\\r\\nConnection: close\\r\\n\\r\\n"
              );
              if (!unauth.startsWith("HTTP/1.1 407")) throw new Error(`Expected 407 unauth, got: ${unauth}`);

              const okRes = await rawProxyRequest(
                `GET http://public.test/docs?token=CANARY_QUERY_SECRET HTTP/1.1\\r\\n` +
                `Host: public.test\\r\\n` +
                `Proxy-Authorization: ${proxyAuthHeader}\\r\\n` +
                `X-Hub-Token: LEAK_HUB_SECRET\\r\\n` +
                `X-Vault-Bot-Key: LEAK_VAULT_SECRET\\r\\n` +
                `Connection: close\\r\\n\\r\\n`
              );
              if (!okRes.includes("OK_SYNTHETIC_ORIGIN")) throw new Error(`Expected OK origin, got: ${okRes}`);
              if (seenHeaders["proxy-authorization"] || seenHeaders["x-hub-token"] || seenHeaders["x-vault-bot-key"]) {
                throw new Error(`Sensitive headers leaked upstream: ${JSON.stringify(seenHeaders)}`);
              }

              const postRes = await rawProxyRequest(
                `POST http://public.test/docs HTTP/1.1\\r\\nHost: public.test\\r\\nProxy-Authorization: ${proxyAuthHeader}\\r\\nConnection: close\\r\\n\\r\\n`
              );
              if (!postRes.startsWith("HTTP/1.1 405")) throw new Error(`Expected 405, got: ${postRes}`);

              for (const badUrl of [
                "http://127.0.0.1/",
                "http://10.0.0.1/",
                "http://169.254.169.254/latest/meta-data/",
                "http://192.0.0.2/opc/v2/instance/",
                "http://168.63.129.16/",
                "http://100.100.100.200/",
                "http://[::1]/",
                "http://[::ffff:127.0.0.1]/",
                "http://[64:ff9b::169.254.169.254]/",
                "http://[fe80::1]/",
                "http://hub.self.test/",
                "http://hubselfip.test/",
                "http://public.test:8080/admin",
                "file:///etc/passwd",
                "chrome://settings",
              ]) {
                const r = await rawProxyRequest(
                  `GET ${badUrl} HTTP/1.1\\r\\nHost: target\\r\\nProxy-Authorization: ${proxyAuthHeader}\\r\\nConnection: close\\r\\n\\r\\n`
                );
                if (!r.startsWith("HTTP/1.1 403") && !r.startsWith("HTTP/1.1 400")) {
                  throw new Error(`Expected 403/400 for ${badUrl}, got: ${r}`);
                }
              }

              for (const redir of ["/redirect-loopback", "/redirect-imds"]) {
                const r = await rawProxyRequest(
                  `GET http://public.test${redir} HTTP/1.1\\r\\nHost: public.test\\r\\nProxy-Authorization: ${proxyAuthHeader}\\r\\nConnection: close\\r\\n\\r\\n`
                );
                if (!r.startsWith("HTTP/1.1 403") || !r.includes("private_address_blocked")) {
                  throw new Error(`Expected 403 redirect block for ${redir}, got: ${r}`);
                }
              }

              const big = await rawProxyRequest(
                `GET http://public.test/oversized HTTP/1.1\\r\\nHost: public.test\\r\\nProxy-Authorization: ${proxyAuthHeader}\\r\\nConnection: close\\r\\n\\r\\n`
              );
              if (!big.startsWith("HTTP/1.1 502") || !big.includes("response_too_large")) {
                throw new Error(`Expected 502 response_too_large, got: ${big}`);
              }

              const rb1 = await rawProxyRequest(
                `GET http://rebind.test/step1 HTTP/1.1\\r\\nHost: rebind.test\\r\\nProxy-Authorization: ${proxyAuthHeader}\\r\\nConnection: close\\r\\n\\r\\n`
              );
              if (!rb1.includes("OK_SYNTHETIC_ORIGIN")) throw new Error(`Rebind #1 expected OK: ${rb1}`);
              const rb2 = await rawProxyRequest(
                `GET http://rebind.test/step2 HTTP/1.1\\r\\nHost: rebind.test\\r\\nProxy-Authorization: ${proxyAuthHeader}\\r\\nConnection: close\\r\\n\\r\\n`
              );
              if (!rb2.startsWith("HTTP/1.1 403")) throw new Error(`Rebind #2 expected 403: ${rb2}`);

              for (const badConnect of [
                "127.0.0.1:443",
                "169.254.169.254:443",
                "[::1]:443",
                "hub.self.test:443",
                "public.test:80",
                "public.test:22",
              ]) {
                const r = await rawProxyRequest(
                  `CONNECT ${badConnect} HTTP/1.1\\r\\nHost: ${badConnect}\\r\\nProxy-Authorization: ${proxyAuthHeader}\\r\\n\\r\\n`
                );
                if (!r.startsWith("HTTP/1.1 403")) {
                  throw new Error(`Expected 403 CONNECT for ${badConnect}, got: ${r}`);
                }
              }
              const connectEcho = await new Promise<string>((resolve, reject) => {
                const s = net.connect({ host: proxy.host, port: proxy.port });
                let stage = 0;
                let buf = "";
                s.on("connect", () => {
                  s.write(`CONNECT rebind.test:443 HTTP/1.1\\r\\nHost: rebind.test:443\\r\\nProxy-Authorization: ${proxyAuthHeader}\\r\\n\\r\\n`);
                });
                s.on("data", (d) => {
                  buf += d.toString("utf-8");
                  if (stage === 0 && buf.includes("200 Connection Established")) {
                    stage = 1;
                    buf = "";
                    s.write("PING");
                  } else if (stage === 1 && buf.includes("TUNNEL:PING")) {
                    s.destroy();
                    resolve(buf);
                  }
                });
                s.on("error", reject);
              });
              if (!connectEcho.includes("TUNNEL:PING")) throw new Error(`CONNECT echo failed: ${connectEcho}`);
              const cRebindBlocked = await rawProxyRequest(
                `CONNECT rebind.test:443 HTTP/1.1\\r\\nHost: rebind.test:443\\r\\nProxy-Authorization: ${proxyAuthHeader}\\r\\n\\r\\n`
              );
              if (!cRebindBlocked.startsWith("HTTP/1.1 403")) {
                throw new Error(`CONNECT rebind #4 expected 403: ${cRebindBlocked}`);
              }

              for (const badWs of ["http://127.0.0.1/ws", "http://169.254.169.254/ws"]) {
                const r = await rawProxyRequest(
                  `GET ${badWs} HTTP/1.1\\r\\nHost: ws.bad\\r\\nUpgrade: websocket\\r\\nConnection: Upgrade\\r\\nProxy-Authorization: ${proxyAuthHeader}\\r\\n\\r\\n`
                );
                if (!r.startsWith("HTTP/1.1 403")) {
                  throw new Error(`Expected 403 WS for ${badWs}, got: ${r}`);
                }
              }
              const wsOk = await rawProxyRequest(
                `GET http://public.test/ws?token=CANARY_QUERY_SECRET HTTP/1.1\\r\\nHost: public.test\\r\\nUpgrade: websocket\\r\\nConnection: Upgrade\\r\\nProxy-Authorization: ${proxyAuthHeader}\\r\\n\\r\\n`
              );
              if (!wsOk.startsWith("HTTP/1.1 101")) throw new Error(`Expected 101 WS, got: ${wsOk}`);

              const auditJson = JSON.stringify(auditEvents);
              if (auditJson.includes("CANARY_QUERY_SECRET") || auditJson.includes("LEAK_HUB_SECRET") || auditJson.includes(PROXY_AUTH)) {
                throw new Error(`Secret/query leaked in proxy audit events: ${auditJson}`);
              }
              const sawDocsPath = auditEvents.some((ev) => ev.host === "public.test" && ev.pathname === "/docs" && ev.decision === "allow");
              if (!sawDocsPath) throw new Error("Expected scheme+host+port+pathname audit record for /docs");

              const closedProxyPort = proxy.port;
              await proxy.close();
              const hitsBeforeDown = originHits;
              let proxyDownFailedClosed = false;
              try {
                await new Promise<void>((resolve, reject) => {
                  const s = net.connect({ host: "127.0.0.1", port: closedProxyPort });
                  s.on("connect", () => resolve());
                  s.on("error", reject);
                });
              } catch {
                proxyDownFailedClosed = true;
              }
              if (!proxyDownFailedClosed || originHits !== hitsBeforeDown) {
                throw new Error("Proxy down must fail closed with zero direct fallback");
              }

              console.log(JSON.stringify({ ok: true, audit_events: auditEvents.length }));
            } finally {
              await proxy.close().catch(() => {});
              originServer.close();
              tunnelTarget.close();
            }
            """
        ).replace("__PROXY_MOD__", proxy_mod)
        data = _run_bun_script(script)
        self.assertTrue(data["ok"])
        self.assertGreater(data["audit_events"], 15)

    def test_adapter_cancellation_subprocess_kill_concurrency_env_canary_and_crash_recovery(self) -> None:
        """Real subprocess worker tests:
        - Env/file canary isolation (`buildMinimalWorkerEnv` strips HUB_CANARY_SECRET,
          `file://` canary blocked before worker),
        - End-to-end cancellation kills real worker child PID + disposes session +
          releases concurrency slot,
        - Bounded concurrency (`maxConcurrentJobs = 2` -> `worker_busy`),
        - Screenshot PNG magic & >512KiB cap,
        - Wall timeout + worker crash/503 recovery,
        - Zero-query-leak audit events.
        """
        with tempfile.TemporaryDirectory(prefix="hubbot-web-canary-") as tmpdir:
            canary_file = Path(tmpdir) / "secret-canary.txt"
            canary_file.write_text("FILE_CANARY_DO_NOT_READ_999", encoding="utf-8")
            state_dir = Path(tmpdir) / "worker-state"
            state_dir.mkdir(parents=True, exist_ok=True)

            # Real subprocess mock worker written to temp file and spawned with
            # `buildMinimalWorkerEnv` so we verify BOTH env stripping AND real
            # child-process termination on cancel!
            worker_script = Path(tmpdir) / "mock_worker.ts"
            worker_script.write_text(
                textwrap.dedent(
                    f"""
                    import http from "node:http";
                    import fs from "node:fs";
                    import path from "node:path";
                    import {{ spawn, type ChildProcess }} from "node:child_process";

                    const STATE_DIR = {json.dumps(str(state_dir))};
                    const TOKEN = process.env.WORKER_TOKEN || "";
                    const active = new Map<string, {{ child: ChildProcess; sessionFile: string }}>();
                    let failNextWith503 = false;

                    const server = http.createServer(async (req, res) => {{
                      const auth = req.headers["authorization"] || "";
                      if (TOKEN && auth !== `Bearer ${{TOKEN}}`) {{
                        res.writeHead(401, {{ "Content-Type": "application/json" }});
                        res.end(JSON.stringify({{ ok: false, error: "unauthorized" }}));
                        return;
                      }}
                      const chunks: Buffer[] = [];
                      for await (const c of req) chunks.push(Buffer.from(c));
                      const body = chunks.length ? JSON.parse(Buffer.concat(chunks).toString("utf-8")) : {{}};

                      if (req.url === "/v1/env-check") {{
                        res.writeHead(200, {{ "Content-Type": "application/json" }});
                        res.end(JSON.stringify({{
                          has_hub_canary: Boolean(process.env.HUB_CANARY_SECRET),
                          has_hub_token: Boolean(process.env.CLAUDE_PEERS_HUB_TOKEN),
                          no_update: process.env.BLOOD_BROWSER_NO_UPDATE_NOTIFIER || "",
                        }}));
                        return;
                      }}

                      if (req.url === "/v1/arm-crash") {{
                        failNextWith503 = true;
                        res.writeHead(200, {{ "Content-Type": "application/json" }});
                        res.end(JSON.stringify({{ ok: true }}));
                        return;
                      }}

                      const cancelMatch = /^\\/v1\\/jobs\\/([^/]+)\\/cancel$/.exec(req.url || "");
                      if (cancelMatch) {{
                        const jid = decodeURIComponent(cancelMatch[1]);
                        const entry = active.get(jid);
                        if (entry) {{
                          try {{ entry.child.kill("SIGKILL"); }} catch {{}}
                          try {{ fs.unlinkSync(entry.sessionFile); }} catch {{}}
                          active.delete(jid);
                        }}
                        res.writeHead(200, {{ "Content-Type": "application/json" }});
                        res.end(JSON.stringify({{ ok: true, killed: Boolean(entry) }}));
                        return;
                      }}

                      if (req.url === "/v1/observe") {{
                        if (failNextWith503) {{
                          failNextWith503 = false;
                          res.writeHead(503, {{ "Content-Type": "application/json" }});
                          res.end(JSON.stringify({{ ok: false, error: "worker_crashed" }}));
                          return;
                        }}
                        const jobId = String(body.job_id || "unknown");
                        const sessionId = String(body.session_id || "unknown");
                        const targetUrl = String(body.url || "");
                        const mode = String(body.mode || "extract_text");

                        if (targetUrl.includes("/hang")) {{
                          // Spawn a real child process and create a session marker file.
                          const child = spawn("sleep", ["60"], {{ stdio: "ignore" }});
                          const sessionFile = path.join(STATE_DIR, `${{sessionId}}.session`);
                          fs.writeFileSync(sessionFile, String(child.pid ?? 0), "utf-8");
                          fs.writeFileSync(path.join(STATE_DIR, `${{jobId}}.pid`), String(child.pid ?? 0), "utf-8");
                          active.set(jobId, {{ child, sessionFile }});
                          req.on("close", () => {{
                            const e = active.get(jobId);
                            if (e) {{
                              try {{ e.child.kill("SIGKILL"); }} catch {{}}
                              try {{ fs.unlinkSync(e.sessionFile); }} catch {{}}
                              active.delete(jobId);
                            }}
                          }});
                          return; // intentionally stay open until cancel/timeout
                        }}

                        if (targetUrl.includes("/oversized-worker")) {{
                          res.writeHead(200, {{ "Content-Type": "application/json" }});
                          res.end(JSON.stringify({{ ok: true, text: "X".repeat(1_200_000) }}));
                          return;
                        }}

                        if (mode === "extract_links") {{
                          res.writeHead(200, {{ "Content-Type": "application/json" }});
                          res.end(JSON.stringify({{
                            ok: true,
                            final_url: targetUrl,
                            title: "Links Page",
                            links: [
                              {{ text: "Safe", href: "https://public.test/a" }},
                              {{ text: "BadJS", href: "javascript:alert(1)" }},
                              {{ text: "BadFile", href: "file:///etc/passwd" }},
                            ],
                          }}));
                          return;
                        }}

                        if (mode === "screenshot") {{
                          let b64 = "";
                          if (targetUrl.includes("/bad-png")) {{
                            b64 = Buffer.from("NOT_A_PNG_HEADER_123456").toString("base64");
                          }} else if (targetUrl.includes("/huge-png")) {{
                            const magic = Buffer.from([0x89,0x50,0x4e,0x47,0x0d,0x0a,0x1a,0x0a]);
                            b64 = Buffer.concat([magic, Buffer.alloc(600 * 1024, 1)]).toString("base64");
                          }} else {{
                            const magic = Buffer.from([0x89,0x50,0x4e,0x47,0x0d,0x0a,0x1a,0x0a, 0,0,0,0]);
                            b64 = magic.toString("base64");
                          }}
                          res.writeHead(200, {{ "Content-Type": "application/json" }});
                          res.end(JSON.stringify({{
                            ok: true,
                            final_url: targetUrl,
                            title: "Shot",
                            screenshot_base64: b64,
                          }}));
                          return;
                        }}

                        res.writeHead(200, {{ "Content-Type": "application/json" }});
                        res.end(JSON.stringify({{
                          ok: true,
                          final_url: targetUrl,
                          title: "Clean\\u202e Title\\u200b",
                          text: "Observed\\u202e\\u{{e0001}} body text\\u200b",
                          engine: "blood-browser-v0.1.14",
                          observed_at: "2027-01-01T00:00:00.000Z",
                        }}));
                        return;
                      }}

                      res.writeHead(404);
                      res.end();
                    }});

                    server.listen(0, "127.0.0.1", () => {{
                      const addr = server.address() as {{ port: number }};
                      console.log(JSON.stringify({{ ready: true, port: addr.port }}));
                    }});
                    """
                ),
                encoding="utf-8",
            )

            adapter_mod = json.dumps(str(REPO_ROOT / "broker/web_browser_adapter.ts"))
            test_script = textwrap.dedent(
                f"""
                import fs from "node:fs";
                import path from "node:path";
                import {{ spawn }} from "node:child_process";
                import {{
                  BloodBrowserWorkerBackend,
                  UNTRUSTED_WEB_OBSERVE_FENCE,
                  WebObserveError,
                  WebObserveJobRegistry,
                  buildMinimalWorkerEnv,
                  observeWebPage,
                  type WebObserveAuditEvent,
                }} from {adapter_mod};

                // Set parent canary secrets to verify they NEVER leak into worker subprocess env!
                process.env.HUB_CANARY_SECRET = "SUPER_SECRET_CANARY_999";
                process.env.CLAUDE_PEERS_HUB_TOKEN = "HUB_MASTER_SECRET_999";

                const WORKER_TOKEN = "ephemeral-worker-tok-123";
                const STATE_DIR = {json.dumps(str(state_dir))};
                const CANARY_FILE_URL = {json.dumps(canary_file.as_uri())};

                const childEnv = buildMinimalWorkerEnv({{
                  WORKER_TOKEN,
                  HOME: "/tmp",
                  TMPDIR: "/tmp",
                }});
                // Also ensure bun binary is findable via current PATH directory ONLY if needed,
                // without passing ANY HUB_* / CLAUDE_PEERS_* secrets.
                const bunBin = process.execPath;
                const workerProc = spawn(bunBin, [{json.dumps(str(worker_script))}], {{
                  env: childEnv,
                  stdio: ["ignore", "pipe", "pipe"],
                }});

                const workerPort = await new Promise<number>((resolve, reject) => {{
                  let buf = "";
                  workerProc.stdout.on("data", (d) => {{
                    buf += d.toString("utf-8");
                    const nl = buf.indexOf("\\n");
                    if (nl >= 0) {{
                      const line = buf.slice(0, nl).trim();
                      const parsed = JSON.parse(line);
                      resolve(parsed.port);
                    }}
                  }});
                  workerProc.on("error", reject);
                  workerProc.on("exit", (code) => reject(new Error(`worker exited early: ${{code}}`)));
                }});

                const workerUrl = `http://127.0.0.1:${{workerPort}}`;
                const auditEvents: WebObserveAuditEvent[] = [];
                const registry = new WebObserveJobRegistry(2);
                const backend = new BloodBrowserWorkerBackend(workerUrl, WORKER_TOKEN);
                const lookupPublic = async () => [{{ address: "93.184.216.34", family: 4 as const }}];

                const deps = {{
                  backend,
                  jobRegistry: registry,
                  ownerActorId: "hubbot",
                  lookupFn: lookupPublic,
                  getRuntimeSecrets: () => ["HUB_MASTER_SECRET_999"],
                  redactFn: (s: string) => s,
                  auditLog: (ev: WebObserveAuditEvent) => auditEvents.push(ev),
                }};

                try {{
                  // 1. Subprocess env canary check: child MUST NOT see parent HUB_CANARY_SECRET or HUB_TOKEN!
                  const envResp = await fetch(`${{workerUrl}}/v1/env-check`, {{
                    method: "POST",
                    headers: {{ Authorization: `Bearer ${{WORKER_TOKEN}}` }},
                  }});
                  const envData = await envResp.json();
                  if (envData.has_hub_canary || envData.has_hub_token || envData.no_update !== "1") {{
                    throw new Error(`Env canary failed: ${{JSON.stringify(envData)}}`);
                  }}

                  // 2. File canary blocked before reaching worker.
                  let fileBlocked = false;
                  try {{
                    await observeWebPage({{ url: CANARY_FILE_URL }}, deps);
                  }} catch (e) {{
                    fileBlocked = e instanceof WebObserveError && e.code === "invalid_url";
                  }}
                  if (!fileBlocked) throw new Error("file:// canary URL must be blocked");

                  // 3. Reject mutating/credentialed fields & URL secret exfiltration.
                  for (const badField of ["actions", "evaluate", "cookies", "headers", "storage_state", "download", "login", "proxy"]) {{
                    let rejected = false;
                    try {{
                      await observeWebPage({{ url: "https://public.test/ok", [badField]: true }}, deps);
                    }} catch (e) {{
                      rejected = e instanceof WebObserveError && e.code === "mode_not_allowed";
                    }}
                    if (!rejected) throw new Error(`Field ${{badField}} must be rejected`);
                  }}
                  let secretUrlBlocked = false;
                  try {{
                    await observeWebPage({{ url: "https://public.test/leak?k=HUB_MASTER_SECRET_999" }}, deps);
                  }} catch (e) {{
                    secretUrlBlocked = e instanceof WebObserveError && e.code === "url_contains_secret_or_pii";
                  }}
                  if (!secretUrlBlocked) throw new Error("Secret in URL must be blocked");

                  // 4. Unicode sanitization + untrusted framing + distinct session_ids + zero-query-leak!
                  const r1 = await observeWebPage(
                    {{ url: "https://public.test/article?custom_canary=CANARY_QUERY_SECRET#sec", mode: "extract_text" }},
                    deps
                  );
                  const r2 = await observeWebPage({{ url: "https://public.test/article", mode: "extract_text" }}, deps);
                  if (r1.session_id === r2.session_id) throw new Error("Each job must use a fresh session_id");
                  if (r1.untrusted_fence !== UNTRUSTED_WEB_OBSERVE_FENCE) throw new Error("Missing untrusted fence");
                  if (r1.content.includes("\\u202e") || r1.content.includes("\\u200b") || r1.title.includes("\\u202e")) {{
                    throw new Error("Invisible/bidi Unicode not stripped");
                  }}
                  if (r1.url.includes("CANARY_QUERY_SECRET") || r1.final_url.includes("CANARY_QUERY_SECRET")) {{
                    throw new Error("Query canary leaked into result URL");
                  }}

                  // 5. extract_links strips javascript: & file: links.
                  const linksRes = await observeWebPage({{ url: "https://public.test/links", mode: "extract_links" }}, deps);
                  if (linksRes.links.length !== 1 || linksRes.links[0].href !== "https://public.test/a") {{
                    throw new Error(`Unexpected links: ${{JSON.stringify(linksRes.links)}}`);
                  }}

                  // 6. screenshot validates PNG magic & 512KiB cap.
                  const shotOk = await observeWebPage({{ url: "https://public.test/shot", mode: "screenshot" }}, deps);
                  if (shotOk.screenshot_bytes !== 12) throw new Error("Expected valid PNG bytes");
                  let badPngErr = "";
                  try {{
                    await observeWebPage({{ url: "https://public.test/bad-png", mode: "screenshot" }}, deps);
                  }} catch (e: any) {{ badPngErr = e?.code || ""; }}
                  if (badPngErr !== "worker_unavailable") throw new Error(`Expected worker_unavailable for bad PNG, got ${{badPngErr}}`);
                  let hugePngErr = "";
                  try {{
                    await observeWebPage({{ url: "https://public.test/huge-png", mode: "screenshot" }}, deps);
                  }} catch (e: any) {{ hugePngErr = e?.code || ""; }}
                  if (hugePngErr !== "response_too_large") throw new Error(`Expected response_too_large for huge PNG, got ${{hugePngErr}}`);

                  // 7. Oversized worker JSON envelope rejected.
                  let bigWorkerErr = "";
                  try {{
                    await observeWebPage({{ url: "https://public.test/oversized-worker" }}, deps);
                  }} catch (e: any) {{ bigWorkerErr = e?.code || ""; }}
                  if (bigWorkerErr !== "response_too_large") throw new Error(`Expected response_too_large, got ${{bigWorkerErr}}`);

                  // 8. End-to-end cancellation + bounded concurrency (maxConcurrentJobs = 2 -> 3rd gets worker_busy):
                  const ac1 = new AbortController();
                  const ac2 = new AbortController();
                  const p1 = observeWebPage({{ url: "https://public.test/hang?n=1", timeout_ms: 15000 }}, deps, ac1.signal);
                  const p2 = observeWebPage({{ url: "https://public.test/hang?n=2", timeout_ms: 15000 }}, deps, ac2.signal);
                  // Wait briefly so both jobs spawn their real child sleep processes.
                  await new Promise((r) => setTimeout(r, 250));
                  if (registry.activeCount() !== 2) throw new Error(`Expected 2 active jobs, got ${{registry.activeCount()}}`);

                  // 3rd concurrent job must fail with typed worker_busy!
                  let busyErr = "";
                  try {{
                    await observeWebPage({{ url: "https://public.test/article" }}, deps);
                  }} catch (e: any) {{ busyErr = e?.code || ""; }}
                  if (busyErr !== "worker_busy") throw new Error(`Expected worker_busy, got ${{busyErr}}`);

                  // Read real spawned child PIDs before cancelling.
                  const pidFiles = fs.readdirSync(STATE_DIR).filter((f) => f.endsWith(".pid"));
                  if (pidFiles.length < 2) throw new Error(`Expected >=2 spawned child pid files, got ${{pidFiles.length}}`);
                  const childPids = pidFiles.map((f) => Number(fs.readFileSync(path.join(STATE_DIR, f), "utf-8")));

                  // Cancel BOTH in-flight jobs!
                  ac1.abort();
                  ac2.abort();
                  const [s1, s2] = await Promise.allSettled([p1, p2]);
                  for (const s of [s1, s2]) {{
                    if (s.status !== "rejected" || !(s.reason instanceof WebObserveError) || s.reason.code !== "cancelled") {{
                      throw new Error(`Expected cancelled error, got ${{JSON.stringify(s)}}`);
                    }}
                  }}
                  // Give OS brief moment to reap SIGKILLed sleep children.
                  await new Promise((r) => setTimeout(r, 150));
                  for (const pid of childPids) {{
                    let alive = false;
                    try {{
                      process.kill(pid, 0);
                      alive = true;
                    }} catch {{
                      alive = false;
                    }}
                    if (alive) throw new Error(`Child PID ${{pid}} was NOT terminated on cancel!`);
                  }}
                  const remainingSessions = fs.readdirSync(STATE_DIR).filter((f) => f.endsWith(".session"));
                  if (remainingSessions.length !== 0) {{
                    throw new Error(`Session files not disposed on cancel: ${{remainingSessions.join(",")}}`);
                  }}
                  if (registry.activeCount() !== 0) {{
                    throw new Error(`Concurrency slot leaked after cancel: ${{registry.activeCount()}}`);
                  }}

                  // 9. Wall timeout cleanly returns worker_timeout & releases slot.
                  let timeoutErr = "";
                  try {{
                    await observeWebPage({{ url: "https://public.test/hang?n=3", timeout_ms: 1000 }}, deps);
                  }} catch (e: any) {{ timeoutErr = e?.code || ""; }}
                  if (timeoutErr !== "worker_timeout") throw new Error(`Expected worker_timeout, got ${{timeoutErr}}`);
                  if (registry.activeCount() !== 0) throw new Error("Concurrency slot leaked after timeout");

                  // 10. Worker crash (503) returns typed worker_unavailable & next call recovers!
                  await fetch(`${{workerUrl}}/v1/arm-crash`, {{
                    method: "POST",
                    headers: {{ Authorization: `Bearer ${{WORKER_TOKEN}}` }},
                  }});
                  let crashErr = "";
                  try {{
                    await observeWebPage({{ url: "https://public.test/article" }}, deps);
                  }} catch (e: any) {{ crashErr = e?.code || ""; }}
                  if (crashErr !== "worker_unavailable") throw new Error(`Expected worker_unavailable on crash, got ${{crashErr}}`);
                  const recovered = await observeWebPage({{ url: "https://public.test/article" }}, deps);
                  if (!recovered.ok) throw new Error("Worker failed to recover after 503");

                  // 11. Zero-query-leak across ALL adapter audit events!
                  const auditBlob = JSON.stringify(auditEvents);
                  if (auditBlob.includes("CANARY_QUERY_SECRET") || auditBlob.includes("HUB_MASTER_SECRET_999") || auditBlob.includes("SUPER_SECRET_CANARY_999")) {{
                    throw new Error(`Secret/query leaked into adapter audit log: ${{auditBlob}}`);
                  }}

                  console.log(JSON.stringify({{ ok: true, killed_pids: childPids.length, audit_count: auditEvents.length }}));
                }} finally {{
                  workerProc.kill("SIGKILL");
                }}
                """
            )
            data = _run_bun_script(test_script)
            self.assertTrue(data["ok"])
            self.assertGreaterEqual(data["killed_pids"], 2)


class BrokerWebObserveDefaultDisabledTests(HubBotOpsTestCase):
    """Live broker HTTP tests when HUBBOT_WEB_BROWSER_WORKER_URL is unset."""

    env_overrides = dict(NO_SIDECAR_ENV)

    def test_disabled_by_default_and_auth_boundary(self) -> None:
        # 1. Unauthenticated -> 401.
        status, _ = self.request(
            "POST",
            "/api/hubbot/internal/web-observe",
            {"url": "https://93.184.216.34/docs"},
            token=None,
        )
        self.assertEqual(status, 401)

        # 2. Bot peer token -> 403.
        reg_status, reg_body = self.request(
            "POST",
            "/register",
            {
                "pid": os.getpid(),
                "parent_pid": 1,
                "logical_name": "WorkerBot",
                "cwd": "/tmp",
                "summary": "bot",
                "kind": "peer",
            },
        )
        self.assertEqual(reg_status, 200, reg_body)
        peer_id = str(reg_body["id"])
        tok_status, tok_body = self.request(
            "POST",
            f"/api/peers/{peer_id}/tokens",
            {"label": "test-bot-tok"},
        )
        self.assertIn(tok_status, (200, 201), tok_body)
        peer_token = tok_body["token"]
        status, _ = self.request(
            "POST",
            "/api/hubbot/internal/web-observe",
            {"url": "https://93.184.216.34/docs"},
            token=peer_token,
        )
        self.assertEqual(status, 403)

        # 3. Valid Hub token when worker URL is unset -> 503 web_browser_disabled.
        status, body = self.request(
            "POST",
            "/api/hubbot/internal/web-observe",
            {"url": "https://93.184.216.34/docs"},
        )
        self.assertEqual(status, 503, body)
        self.assertEqual(body.get("ok"), False)
        self.assertEqual(body.get("error"), "web_browser_disabled")


class BrokerWebObserveLiveWorkerTests(HubBotOpsTestCase):
    """Live broker HTTP integration tests with a mock isolated worker."""

    def setUp(self) -> None:
        self.worker = MockWorkerServer()
        self.addCleanup(self.worker.close)
        self.env_overrides = {
            **NO_SIDECAR_ENV,
            "HUBBOT_WEB_BROWSER_WORKER_URL": self.worker.url,
            "HUBBOT_WEB_BROWSER_WORKER_TOKEN": "mock-worker-tok",
        }
        super().setUp()

    def test_live_broker_endpoint_with_mock_worker_and_zero_query_audit(self) -> None:
        # Valid observation using public IP literal (no external DNS needed).
        status, body = self.request(
            "POST",
            "/api/hubbot/internal/web-observe",
            {
                "url": "https://93.184.216.34/docs?custom_canary=CANARY_QUERY_SECRET#frag",
                "mode": "extract_text",
            },
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"])
        self.assertIn("외부 웹 관측 데이터", body["untrusted_fence"])
        self.assertNotIn("\u202e", body["content"])
        self.assertNotIn("\u200b", body["content"])
        self.assertNotIn("CANARY_QUERY_SECRET", body["url"])
        self.assertNotIn("CANARY_QUERY_SECRET", body["final_url"])

        # Inspect SQLite activity_events: audit recorded with zero query leak!
        conn = sqlite3.connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT kind, summary, payload_json FROM activity_events WHERE kind = 'web_observe'"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual(len(rows), 1)
        _kind, summary, payload_json = rows[0]
        self.assertNotIn("CANARY_QUERY_SECRET", summary)
        self.assertNotIn("CANARY_QUERY_SECRET", payload_json)
        self.assertNotIn("mock-worker-tok", payload_json)
        payload = json.loads(payload_json)
        self.assertEqual(payload["host"], "93.184.216.34")
        self.assertEqual(payload["pathname"], "/docs")
        self.assertEqual(payload["mode"], "extract_text")
        self.assertTrue(payload["ok"])


if __name__ == "__main__":
    unittest.main()
