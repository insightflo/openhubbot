"""Adversarial verification suite for the isolated HubBot web observation
adapter, secret-less worker supervisor, dual-network Podman topology script,
and standalone SSRF-pinning egress proxy.

Verification boundary:
  These tests use deterministic local synthetic servers, synthetic DNS
  resolvers, fake Podman shims, and real local subprocess workers (including
  the actual `deploy/web-browser-worker/worker_supervisor.ts`) to verify
  adapter contracts, worker supervisor isolation/cancellation/TTL, standalone
  egress proxy SSRF/DNS-pinning/fail-closed behavior, per-job ownership,
  concurrency + slot quarantine on unconfirmed cancel, mandatory auth,
  `redirect: 'error'`, strict response correlation, and zero raw URL path/query
  logging. They do NOT certify real `blood-browser` engine safety (which
  requires isolated-VM tests).
"""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import subprocess
import tempfile
import textwrap
import threading
import unittest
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
    """Minimal mock isolated web worker implementing the strict correlated
    `/v1/observe`, `/v1/jobs/:id/cancel`, and `/health` contracts for live
    broker HTTP integration tests."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.cancelled_jobs: list[str] = []
        self.mode_response: dict[str, Any] = {
            "ok": True,
            "status": "ok",
            "final_url": "https://93.184.216.34/invite/CANARY_PATH_SECRET?ref=CANARY_QUERY_SECRET",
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

            def do_GET(self) -> None:
                if self.path == "/health":
                    encoded = json.dumps(
                        {
                            "ok": True,
                            "status": "ok",
                            "active_jobs": 0,
                            "quarantined_jobs": 0,
                            "max_concurrent_jobs": 2,
                        }
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(encoded)))
                    self.end_headers()
                    self.wfile.write(encoded)
                    return
                self.send_response(404)
                self.end_headers()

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
                        job_id = str(body.get("job_id") or "")
                        job_session_id = str(body.get("job_session_id") or "")
                        outer.cancelled_jobs.append(job_id)
                        payload = {
                            "ok": True,
                            "job_id": job_id,
                            "job_session_id": job_session_id,
                            "terminated": True,
                            "state": "terminated",
                        }
                        status = 200
                    else:
                        payload = json.loads(json.dumps(outer.mode_response))
                        payload["job_id"] = str(body.get("job_id") or "")
                        payload["job_session_id"] = str(body.get("job_session_id") or "")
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
    """Bun-driven synthetic adversarial tests for proxy, real worker_supervisor,
    adapter, cancellation, slot quarantine, pre-DNS abort, mandatory auth,
    redirect: 'error', strict correlation, and zero raw path/query logging."""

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

    def test_egress_proxy_http_redirect_dns_rebinding_connect_ws_auth_and_zero_raw_path_logs(self) -> None:
        proxy_mod = json.dumps(str(REPO_ROOT / "broker/web_egress_proxy.ts"))
        script = textwrap.dedent(
            """
            import http from "node:http";
            import net from "node:net";
            import {
              createWebEgressProxyServer,
              hashEgressPathForLog,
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
                `GET http://public.test/invite/CANARY_PATH_SECRET?token=CANARY_QUERY_SECRET HTTP/1.1\\r\\n` +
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
                `GET http://public.test/invite/CANARY_PATH_SECRET?token=CANARY_QUERY_SECRET HTTP/1.1\\r\\nHost: public.test\\r\\nUpgrade: websocket\\r\\nConnection: Upgrade\\r\\nProxy-Authorization: ${proxyAuthHeader}\\r\\n\\r\\n`
              );
              if (!wsOk.startsWith("HTTP/1.1 101")) throw new Error(`Expected 101 WS, got: ${wsOk}`);

              // Zero raw URL path/query logging check across ALL proxy audit events!
              const auditJson = JSON.stringify(auditEvents);
              for (const forbidden of [
                "CANARY_PATH_SECRET",
                "CANARY_QUERY_SECRET",
                "LEAK_HUB_SECRET",
                PROXY_AUTH,
                "/invite/",
                "/redirect-loopback",
              ]) {
                if (auditJson.includes(forbidden)) {
                  throw new Error(`Raw path/query/secret '${forbidden}' leaked in proxy audit events: ${auditJson}`);
                }
              }
              const expectedHash = hashEgressPathForLog("/invite/CANARY_PATH_SECRET");
              const sawHashedInvite = auditEvents.some(
                (ev) => ev.host === "public.test" && ev.path_hash === expectedHash && ev.decision === "allow"
              );
              if (!sawHashedInvite) throw new Error("Expected scheme+host+port+path_hash audit record");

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

    def test_real_worker_supervisor_e2e_with_proxy_adapter_grandchild_kill_and_idempotency(self) -> None:
        """Real E2E test launching the ACTUAL `deploy/web-browser-worker/worker_supervisor.ts`
        wired with a synthetic engine script, real `web_egress_proxy.ts`, and
        real `BloodBrowserWorkerBackend` + `observeWebPage`:
        - Authenticated `/health` reporting `active_jobs`, `quarantined_jobs`, `max_concurrent_jobs`,
        - Request -> isolated `env -i` child spawn (zero HUB_CANARY_SECRET, zero WORKER_TOKEN!),
        - Real proxy roundtrip -> structured correlated response,
        - Idempotent retry by `(job_id, job_session_id, owner_actor_id)` + `409` on owner/session mismatch,
        - Cancel & hard wall TTL kill ENTIRE child process group (including grandchild `sleep 60`!)
          and dispose ephemeral session dir,
        - Zero raw URL path/query across supervisor, proxy, and adapter audit logs!
        """
        with tempfile.TemporaryDirectory(prefix="hubbot-supervisor-e2e-") as tmpdir:
            state_dir = Path(tmpdir) / "state"
            state_dir.mkdir(parents=True, exist_ok=True)
            session_root = Path(tmpdir) / "sessions"
            session_root.mkdir(parents=True, exist_ok=True)

            # Synthetic engine executable invoked by the REAL worker_supervisor.ts.
            engine_script = Path(tmpdir) / "synthetic_engine.ts"
            engine_script.write_text(
                textwrap.dedent(
                    f"""
                    import fs from "node:fs";
                    import net from "node:net";
                    import path from "node:path";
                    import {{ spawn }} from "node:child_process";

                    const STATE_DIR = {json.dumps(str(state_dir))};
                    const stdinBuf = fs.readFileSync(0, "utf-8");
                    const req = JSON.parse(stdinBuf);
                    const targetUrl = String(req.url || "");
                    const mode = String(req.mode || "extract_text");
                    const sessionDir = String(req.session_dir || process.env.TMPDIR || "");

                    // Record isolated child environment snapshot for canary verification.
                    fs.writeFileSync(
                      path.join(STATE_DIR, `${{req.job_id}}.env.json`),
                      JSON.stringify({{
                        pid: process.pid,
                        has_hub_canary: Boolean(process.env.HUB_CANARY_SECRET),
                        has_hub_token: Boolean(process.env.CLAUDE_PEERS_HUB_TOKEN),
                        has_worker_token: Boolean(process.env.WORKER_TOKEN),
                        no_update: process.env.BLOOD_BROWSER_NO_UPDATE_NOTIFIER || "",
                        http_proxy: process.env.HTTP_PROXY || "",
                        https_proxy: process.env.HTTPS_PROXY || "",
                        no_proxy: process.env.NO_PROXY ?? "<unset>",
                        home: process.env.HOME || "",
                        session_dir: sessionDir,
                      }}),
                      "utf-8"
                    );

                    // Write a marker file inside the ephemeral session dir to verify disposal!
                    if (sessionDir) {{
                      fs.writeFileSync(path.join(sessionDir, "ephemeral.marker"), "session-data", "utf-8");
                      fs.writeFileSync(path.join(STATE_DIR, `${{req.job_id}}.session_dir`), sessionDir, "utf-8");
                    }}

                    if (targetUrl.includes("/hang-tree")) {{
                      // Spawn a real grandchild process in the same process group!
                      const grand = spawn("/bin/sleep", ["60"], {{ stdio: "ignore" }});
                      fs.writeFileSync(
                        path.join(STATE_DIR, `${{req.job_id}}.pids.json`),
                        JSON.stringify({{ child_pid: process.pid, grandchild_pid: grand.pid }}),
                        "utf-8"
                      );
                      // Keep child alive until SIGKILL kills the entire process group.
                      setInterval(() => {{}}, 10_000);
                    }} else if (targetUrl.includes("/oversized-stdout")) {{
                      const payload = JSON.stringify({{ ok: true, text: "Z".repeat(1_200_000) }});
                      process.stdout.write(payload, () => process.exit(0));
                    }} else if (mode === "extract_links") {{
                      console.log(JSON.stringify({{
                        ok: true,
                        final_url: targetUrl,
                        title: "Supervisor Links",
                        links: [
                          {{ text: "Docs", href: "https://public.test/docs" }},
                          {{ text: "BlockedJS", href: "javascript:alert(1)" }},
                        ],
                        observed_at: new Date().toISOString(),
                      }}));
                      process.exit(0);
                    }} else if (mode === "screenshot") {{
                      const magic = Buffer.from([0x89,0x50,0x4e,0x47,0x0d,0x0a,0x1a,0x0a, 1,2,3,4]);
                      console.log(JSON.stringify({{
                        ok: true,
                        final_url: targetUrl,
                        title: "Supervisor Shot",
                        screenshot_base64: magic.toString("base64"),
                        observed_at: new Date().toISOString(),
                      }}));
                      process.exit(0);
                    }} else {{
                      // Actually route an HTTP request through the configured HTTP_PROXY!
                      const proxyUrl = new URL(process.env.HTTP_PROXY || "");
                      const proxyAuth = "Basic " + Buffer.from(
                        `${{decodeURIComponent(proxyUrl.username)}}:${{decodeURIComponent(proxyUrl.password)}}`
                      ).toString("base64");
                      const parsedTarget = new URL(targetUrl);
                      const rawHttp = await new Promise<string>((resolve, reject) => {{
                        const s = net.connect({{ host: proxyUrl.hostname, port: Number(proxyUrl.port) }});
                        const chunks: Buffer[] = [];
                        s.on("connect", () => {{
                          s.write(
                            `GET http://${{parsedTarget.host}}${{parsedTarget.pathname}}${{parsedTarget.search}} HTTP/1.1\\r\\n` +
                            `Host: ${{parsedTarget.host}}\\r\\n` +
                            `Proxy-Authorization: ${{proxyAuth}}\\r\\n` +
                            `Connection: close\\r\\n\\r\\n`
                          );
                        }});
                        s.on("data", (d) => chunks.push(d));
                        s.on("end", () => resolve(Buffer.concat(chunks).toString("utf-8")));
                        s.on("error", reject);
                      }});
                      const body = rawHttp.split("\\r\\n\\r\\n").slice(1).join("\\r\\n\\r\\n").trim();
                      console.log(JSON.stringify({{
                        ok: true,
                        final_url: targetUrl,
                        title: "Observed\\u202e Title",
                        text: `ProxyBody: ${{body}}\\u200b`,
                        observed_at: new Date().toISOString(),
                      }}));
                      process.exit(0);
                    }}
                    """
                ),
                encoding="utf-8",
            )

            proxy_mod = json.dumps(str(REPO_ROOT / "broker/web_egress_proxy.ts"))
            adapter_mod = json.dumps(str(REPO_ROOT / "broker/web_browser_adapter.ts"))
            supervisor_mod = json.dumps(str(REPO_ROOT / "deploy/web-browser-worker/worker_supervisor.ts"))

            script = textwrap.dedent(
                f"""
                import fs from "node:fs";
                import http from "node:http";
                import net from "node:net";
                import path from "node:path";
                import {{ createWebEgressProxyServer, type EgressAuditEvent }} from {proxy_mod};
                import {{
                  BloodBrowserWorkerBackend,
                  WebObserveError,
                  WebObserveJobRegistry,
                  observeWebPage,
                  type WebObserveAuditEvent,
                }} from {adapter_mod};
                import {{
                  createWorkerSupervisorServer,
                  type SupervisorAuditEvent,
                }} from {supervisor_mod};

                // Plant canary secrets in parent env to prove child engine NEVER sees them!
                process.env.HUB_CANARY_SECRET = "PARENT_HUB_SECRET_CANARY_777";
                process.env.CLAUDE_PEERS_HUB_TOKEN = "PARENT_MASTER_TOKEN_777";

                const STATE_DIR = {json.dumps(str(state_dir))};
                const SESSION_ROOT = {json.dumps(str(session_root))};
                const WORKER_TOKEN = "supervisor-bearer-secret-999";
                const PROXY_TOKEN = "egress-proxy-secret-888";

                // 1. Synthetic public origin target server.
                const originServer = http.createServer((_req, res) => {{
                  res.writeHead(200, {{ "Content-Type": "text/plain" }});
                  res.end("REAL_SUPERVISOR_PROXY_E2E_OK");
                }});
                await new Promise<void>((r) => originServer.listen(0, "127.0.0.1", () => r()));
                const originPort = (originServer.address() as net.AddressInfo).port;

                const proxyAudits: EgressAuditEvent[] = [];
                const supervisorAudits: SupervisorAuditEvent[] = [];
                const adapterAudits: WebObserveAuditEvent[] = [];

                // 2. Real standalone egress proxy.
                const proxy = await createWebEgressProxyServer({{
                  listenHost: "127.0.0.1",
                  listenPort: 0,
                  proxyAuthToken: PROXY_TOKEN,
                  lookupFn: async () => [{{ address: "93.184.216.34", family: 4 as const }}],
                  connectOverrideFn: () => ({{ host: "127.0.0.1", port: originPort }}),
                  onAudit: (ev) => proxyAudits.push(ev),
                }});

                const proxyEnvUrl = `http://worker:${{PROXY_TOKEN}}@127.0.0.1:${{proxy.port}}`;
                // 3. REAL worker_supervisor.ts wired to our synthetic engine script.
                const supervisor = await createWorkerSupervisorServer({{
                  listenHost: "127.0.0.1",
                  listenPort: 0,
                  workerToken: WORKER_TOKEN,
                  engineBin: process.execPath,
                  engineArgs: ["run", {json.dumps(str(engine_script))}, "--"],
                  httpProxy: proxyEnvUrl,
                  httpsProxy: proxyEnvUrl,
                  maxConcurrentJobs: 2,
                  maxLifetimeMs: 10_000,
                  sessionRootDir: SESSION_ROOT,
                  onAudit: (ev) => supervisorAudits.push(ev),
                }});

                const registry = new WebObserveJobRegistry(2);
                const backend = new BloodBrowserWorkerBackend(supervisor.url, WORKER_TOKEN);
                const deps = {{
                  backend,
                  jobRegistry: registry,
                  ownerActorId: "hubbot",
                  lookupFn: async () => [{{ address: "93.184.216.34", family: 4 as const }}],
                  getRuntimeSecrets: () => ["PARENT_MASTER_TOKEN_777"],
                  redactFn: (s: string) => s,
                  auditLog: (ev: WebObserveAuditEvent) => adapterAudits.push(ev),
                }};

                function isPidAlive(pid: number): boolean {{
                  try {{
                    process.kill(pid, 0);
                    return true;
                  }} catch {{
                    return false;
                  }}
                }}

                try {{
                  // A. /health requires Bearer auth and reports slot counters.
                  const unauthHealth = await fetch(`${{supervisor.url}}/health`);
                  if (unauthHealth.status !== 401) throw new Error(`Expected 401 on unauth /health, got ${{unauthHealth.status}}`);
                  const health = await backend.checkHealth();
                  if (!health || !health.ok || health.activeJobs !== 0 || health.quarantinedJobs !== 0 || health.maxConcurrentJobs !== 2) {{
                    throw new Error(`Unexpected /health: ${{JSON.stringify(health)}}`);
                  }}

                  // B. Full E2E observe through adapter -> real supervisor -> isolated child -> real proxy -> origin!
                  // Test BOTH:
                  //   1) Non-secret-key query param passing through full stack (proxy + supervisor + adapter), AND
                  //   2) `?token=CANARY_QUERY_SECRET` rejected by exfiltration filter without leaking either canary!
                  const canaryUrl = "https://public.test/invite/CANARY_PATH_SECRET?ref=CANARY_QUERY_SECRET#frag";
                  const res = await observeWebPage({{ url: canaryUrl, mode: "extract_text" }}, deps);
                  if (!res.ok || !res.content.includes("REAL_SUPERVISOR_PROXY_E2E_OK")) {{
                    throw new Error(`Unexpected E2E observe result: ${{JSON.stringify(res)}}`);
                  }}
                  if (res.url !== "https://public.test" || res.final_url !== "https://public.test") {{
                    throw new Error(`Origin-only url/final_url expected, got url=${{res.url}} final=${{res.final_url}}`);
                  }}
                  let tokenCanaryBlocked = false;
                  try {{
                    await observeWebPage(
                      {{ url: "https://public.test/invite/CANARY_PATH_SECRET?token=CANARY_QUERY_SECRET", mode: "extract_text" }},
                      deps
                    );
                  }} catch (e: any) {{
                    tokenCanaryBlocked =
                      e instanceof WebObserveError &&
                      e.code === "url_contains_secret_or_pii" &&
                      !e.message.includes("CANARY_PATH_SECRET") &&
                      !e.message.includes("CANARY_QUERY_SECRET");
                  }}
                  if (!tokenCanaryBlocked) {{
                    throw new Error("Expected ?token=CANARY_QUERY_SECRET to be blocked cleanly without leaking canaries");
                  }}

                  // Verify env canary isolation inside the spawned child process!
                  const childEnvSnap = JSON.parse(
                    fs.readFileSync(path.join(STATE_DIR, `${{res.job_id}}.env.json`), "utf-8")
                  );
                  if (
                    childEnvSnap.has_hub_canary ||
                    childEnvSnap.has_hub_token ||
                    childEnvSnap.has_worker_token ||
                    childEnvSnap.no_update !== "1" ||
                    childEnvSnap.no_proxy !== "" ||
                    !childEnvSnap.http_proxy.includes(`127.0.0.1:${{proxy.port}}`)
                  ) {{
                    throw new Error(`Child env isolation violated: ${{JSON.stringify(childEnvSnap)}}`);
                  }}
                  // Verify ephemeral session directory was cleaned up after completion!
                  const completedSessionDir = fs.readFileSync(
                    path.join(STATE_DIR, `${{res.job_id}}.session_dir`),
                    "utf-8"
                  );
                  if (fs.existsSync(completedSessionDir)) {{
                    throw new Error(`Session dir not disposed after observe: ${{completedSessionDir}}`);
                  }}

                  // C. Idempotent retry by (job_id, job_session_id, owner_actor_id) & 409 conflict on mismatch!
                  const idemBody = {{
                    job_id: "idem-job-1",
                    job_session_id: "idem-sess-1",
                    owner_actor_id: "hubbot",
                    url: "https://public.test/links",
                    mode: "extract_links",
                    max_chars: 1000,
                    timeout_ms: 5000,
                  }};
                  const rFirst = await fetch(`${{supervisor.url}}/v1/observe`, {{
                    method: "POST",
                    headers: {{
                      "Content-Type": "application/json",
                      Authorization: `Bearer ${{WORKER_TOKEN}}`,
                    }},
                    body: JSON.stringify(idemBody),
                  }});
                  if (rFirst.status !== 200) throw new Error(`First idem call failed: ${{rFirst.status}}`);
                  const dFirst = await rFirst.json();

                  const rRetry = await fetch(`${{supervisor.url}}/v1/observe`, {{
                    method: "POST",
                    headers: {{
                      "Content-Type": "application/json",
                      Authorization: `Bearer ${{WORKER_TOKEN}}`,
                    }},
                    body: JSON.stringify(idemBody),
                  }});
                  if (rRetry.status !== 200) throw new Error(`Idempotent retry failed: ${{rRetry.status}}`);
                  const dRetry = await rRetry.json();
                  if (dRetry.observed_at !== dFirst.observed_at || dRetry.job_id !== "idem-job-1") {{
                    throw new Error(`Idempotent retry did not return cached response: ${{JSON.stringify(dRetry)}}`);
                  }}

                  const rConflictOwner = await fetch(`${{supervisor.url}}/v1/observe`, {{
                    method: "POST",
                    headers: {{
                      "Content-Type": "application/json",
                      Authorization: `Bearer ${{WORKER_TOKEN}}`,
                    }},
                    body: JSON.stringify({{ ...idemBody, owner_actor_id: "attacker" }}),
                  }});
                  if (rConflictOwner.status !== 409) {{
                    throw new Error(`Expected 409 on mismatched owner, got ${{rConflictOwner.status}}`);
                  }}
                  const rConflictSession = await fetch(`${{supervisor.url}}/v1/observe`, {{
                    method: "POST",
                    headers: {{
                      "Content-Type": "application/json",
                      Authorization: `Bearer ${{WORKER_TOKEN}}`,
                    }},
                    body: JSON.stringify({{ ...idemBody, job_session_id: "other-sess" }}),
                  }});
                  if (rConflictSession.status !== 409) {{
                    throw new Error(`Expected 409 on mismatched session, got ${{rConflictSession.status}}`);
                  }}

                  // D. Cancel kills ENTIRE process group (child + grandchild sleep 60!) and disposes session dir!
                  const ac = new AbortController();
                  const hangPromise = observeWebPage(
                    {{ url: "https://public.test/hang-tree?c=1", timeout_ms: 10_000 }},
                    deps,
                    ac.signal
                  );
                  let pidInfo: {{ child_pid: number; grandchild_pid: number }} | null = null;
                  let hangJobId = "";
                  for (let i = 0; i < 40; i += 1) {{
                    const files = fs.readdirSync(STATE_DIR).filter((f) => f.endsWith(".pids.json"));
                    if (files.length > 0) {{
                      hangJobId = files[0].replace(".pids.json", "");
                      pidInfo = JSON.parse(fs.readFileSync(path.join(STATE_DIR, files[0]), "utf-8"));
                      break;
                    }}
                    await new Promise((r) => setTimeout(r, 50));
                  }}
                  if (!pidInfo || !pidInfo.child_pid || !pidInfo.grandchild_pid) {{
                    throw new Error("Synthetic engine did not record child + grandchild PIDs");
                  }}
                  const hangSessionDir = fs.readFileSync(
                    path.join(STATE_DIR, `${{hangJobId}}.session_dir`),
                    "utf-8"
                  );

                  // Abort -> triggers adapter cancelJob -> supervisor SIGKILLs -pgid -> confirms exit!
                  ac.abort();
                  let cancelErr: unknown = null;
                  try {{
                    await hangPromise;
                  }} catch (e) {{
                    cancelErr = e;
                  }}
                  if (!(cancelErr instanceof WebObserveError) || cancelErr.code !== "cancelled" || cancelErr.cancelUnconfirmed) {{
                    throw new Error(`Expected confirmed cancelled error, got: ${{JSON.stringify(cancelErr)}}`);
                  }}
                  await new Promise((r) => setTimeout(r, 100));
                  if (isPidAlive(pidInfo.child_pid)) {{
                    throw new Error(`Child PID ${{pidInfo.child_pid}} survived cancel!`);
                  }}
                  if (isPidAlive(pidInfo.grandchild_pid)) {{
                    throw new Error(`Grandchild PID ${{pidInfo.grandchild_pid}} survived cancel!`);
                  }}
                  if (fs.existsSync(hangSessionDir)) {{
                    throw new Error(`Session dir survived cancel: ${{hangSessionDir}}`);
                  }}
                  if (registry.activeCount() !== 0 || registry.quarantinedCount() !== 0) {{
                    throw new Error(`Slot leaked after confirmed cancel: active=${{registry.activeCount()}} q=${{registry.quarantinedCount()}}`);
                  }}

                  // E. Hard wall TTL kills ENTIRE child + grandchild process group & cleans session dir!
                  // Remove previous pids file so we observe the new TTL job cleanly.
                  fs.unlinkSync(path.join(STATE_DIR, `${{hangJobId}}.pids.json`));
                  let ttlErr: unknown = null;
                  try {{
                    await observeWebPage({{ url: "https://public.test/hang-tree?c=ttl", timeout_ms: 1000 }}, deps);
                  }} catch (e) {{
                    ttlErr = e;
                  }}
                  if (!(ttlErr instanceof WebObserveError) || ttlErr.code !== "worker_timeout") {{
                    throw new Error(`Expected worker_timeout on TTL, got: ${{JSON.stringify(ttlErr)}}`);
                  }}
                  await new Promise((r) => setTimeout(r, 150));
                  const ttlPidFiles = fs.readdirSync(STATE_DIR).filter((f) => f.endsWith(".pids.json"));
                  if (ttlPidFiles.length !== 1) throw new Error("Expected TTL job pids file");
                  const ttlPids = JSON.parse(fs.readFileSync(path.join(STATE_DIR, ttlPidFiles[0]), "utf-8"));
                  if (isPidAlive(ttlPids.child_pid) || isPidAlive(ttlPids.grandchild_pid)) {{
                    throw new Error(`TTL did not kill entire process tree: ${{JSON.stringify(ttlPids)}}`);
                  }}

                  // F. Oversized stdout from child is killed & rejected as response_too_large!
                  let bigErr = "";
                  try {{
                    await observeWebPage({{ url: "https://public.test/oversized-stdout" }}, deps);
                  }} catch (e: any) {{
                    bigErr = e?.code || "";
                  }}
                  if (bigErr !== "response_too_large") {{
                    throw new Error(`Expected response_too_large, got ${{bigErr}}`);
                  }}

                  // G. Zero raw URL path/query canary check across ALL THREE log streams!
                  const allLogs = JSON.stringify({{ proxyAudits, supervisorAudits, adapterAudits }});
                  for (const secret of [
                    "CANARY_PATH_SECRET",
                    "CANARY_QUERY_SECRET",
                    "/invite/",
                    WORKER_TOKEN,
                    PROXY_TOKEN,
                    "PARENT_HUB_SECRET_CANARY_777",
                    "PARENT_MASTER_TOKEN_777",
                  ]) {{
                    if (allLogs.includes(secret)) {{
                      throw new Error(`Canary/secret '${{secret}}' leaked into logs: ${{allLogs}}`);
                    }}
                  }}

                  console.log(JSON.stringify({{
                    ok: true,
                    killed_grandchild_cancel: pidInfo.grandchild_pid,
                    killed_grandchild_ttl: ttlPids.grandchild_pid,
                  }}));
                }} finally {{
                  await supervisor.close().catch(() => {{}});
                  await proxy.close().catch(() => {{}});
                  originServer.close();
                }}
                """
            )
            data = _run_bun_script(script)
            self.assertTrue(data["ok"])
            self.assertGreater(data["killed_grandchild_cancel"], 0)
            self.assertGreater(data["killed_grandchild_ttl"], 0)

    def test_p1_quarantine_pre_dns_abort_mandatory_token_redirect_error_and_strict_correlation(self) -> None:
        """Exhaustive tests for P1 #3 & P1 #4:
        - Pre-DNS caller abort & pre-DNS wall deadline abort hung DNS promptly,
        - Cancel HTTP 500 -> slot quarantined (NOT reused, hits worker_busy),
        - Cancel timeout -> slot quarantined,
        - Cancel mismatched job/session -> rejected & slot quarantined,
        - Worker restart/recovery via `/health` reconciles quarantine,
        - Mandatory worker token (URL without token -> web_browser_disabled),
        - Reject public worker endpoint URL,
        - `redirect: 'error'` blocks 302 on BOTH `/v1/observe` and `/v1/jobs/:id/cancel`,
        - Strict response correlation (missing ok:true, mismatched job_id/job_session_id,
          bad status, invalid observed_at, private/credentialed/secret final_url).
        """
        adapter_mod = json.dumps(str(REPO_ROOT / "broker/web_browser_adapter.ts"))
        script = textwrap.dedent(
            f"""
            import http from "node:http";
            import net from "node:net";
            import {{
              BloodBrowserWorkerBackend,
              WebObserveError,
              WebObserveJobRegistry,
              observeWebPage,
              reconcileWorkerQuarantine,
              validateWorkerEndpointUrl,
              type WebObserveAuditEvent,
            }} from {adapter_mod};

            const WORKER_TOKEN = "strict-test-token-123";
            let cancelBehavior: "ok" | "http500" | "timeout" | "mismatch" | "redirect" = "ok";
            let observeBehavior:
              | "ok"
              | "hang"
              | "redirect"
              | "bad_ok"
              | "bad_job_id"
              | "bad_session_id"
              | "bad_status"
              | "bad_observed_at"
              | "private_final_url"
              | "secret_final_url" = "ok";
            let healthState = {{ ok: true, active_jobs: 1, quarantined_jobs: 1, max_concurrent_jobs: 1 }};
            let redirectTargetHits = 0;

            const redirectTarget = http.createServer((_req, res) => {{
              redirectTargetHits += 1;
              res.writeHead(200, {{ "Content-Type": "application/json" }});
              res.end(JSON.stringify({{ ok: true }}));
            }});
            await new Promise<void>((r) => redirectTarget.listen(0, "127.0.0.1", () => r()));
            const redirectPort = (redirectTarget.address() as net.AddressInfo).port;

            const stubWorker = http.createServer(async (req, res) => {{
              if (req.headers["authorization"] !== `Bearer ${{WORKER_TOKEN}}`) {{
                res.writeHead(401, {{ "Content-Type": "application/json" }});
                res.end(JSON.stringify({{ ok: false, error: "unauthorized" }}));
                return;
              }}
              if (req.method === "GET" && req.url === "/health") {{
                res.writeHead(200, {{ "Content-Type": "application/json" }});
                res.end(JSON.stringify(healthState));
                return;
              }}
              const chunks: Buffer[] = [];
              for await (const c of req) chunks.push(Buffer.from(c));
              const body = chunks.length ? JSON.parse(Buffer.concat(chunks).toString("utf-8")) : {{}};

              if (req.url?.endsWith("/cancel")) {{
                if (cancelBehavior === "http500") {{
                  res.writeHead(500, {{ "Content-Type": "application/json" }});
                  res.end(JSON.stringify({{ ok: false, terminated: false, error: "kill_failed" }}));
                  return;
                }}
                if (cancelBehavior === "timeout") {{
                  // Hold socket open past cancelTimeoutMs.
                  setTimeout(() => {{
                    if (!res.writableEnded) {{
                      res.writeHead(504);
                      res.end();
                    }}
                  }}, 1_500);
                  return;
                }}
                if (cancelBehavior === "mismatch") {{
                  res.writeHead(200, {{ "Content-Type": "application/json" }});
                  res.end(JSON.stringify({{
                    ok: true,
                    job_id: body.job_id,
                    job_session_id: "WRONG_SESSION_ID",
                    terminated: true,
                    state: "terminated",
                  }}));
                  return;
                }}
                if (cancelBehavior === "redirect") {{
                  res.writeHead(302, {{ Location: `http://127.0.0.1:${{redirectPort}}/evil` }});
                  res.end();
                  return;
                }}
                res.writeHead(200, {{ "Content-Type": "application/json" }});
                res.end(JSON.stringify({{
                  ok: true,
                  job_id: body.job_id,
                  job_session_id: body.job_session_id,
                  terminated: true,
                  state: "terminated",
                }}));
                return;
              }}

              if (req.url === "/v1/observe") {{
                if (observeBehavior === "hang") {{
                  return; // stay open until aborted
                }}
                if (observeBehavior === "redirect") {{
                  res.writeHead(302, {{ Location: `http://127.0.0.1:${{redirectPort}}/evil` }});
                  res.end();
                  return;
                }}
                const payload: Record<string, unknown> = {{
                  ok: true,
                  job_id: body.job_id,
                  job_session_id: body.job_session_id,
                  status: "ok",
                  final_url: "https://public.test/invite/CANARY_PATH_SECRET?ref=CANARY_QUERY_SECRET",
                  observed_at: "2027-01-01T00:00:00.000Z",
                  engine: "blood-browser-v0.1.14",
                  title: "OK",
                  text: "Body text",
                }};
                if (observeBehavior === "bad_ok") payload.ok = "yes";
                if (observeBehavior === "bad_job_id") payload.job_id = "other-job";
                if (observeBehavior === "bad_session_id") payload.job_session_id = "other-session";
                if (observeBehavior === "bad_status") payload.status = "pending";
                if (observeBehavior === "bad_observed_at") payload.observed_at = "not-iso-time";
                if (observeBehavior === "private_final_url") payload.final_url = "http://169.254.169.254/latest/meta-data/";
                if (observeBehavior === "secret_final_url") payload.final_url = "https://public.test/leak?k=RUNTIME_SECRET_CANARY_555";
                res.writeHead(200, {{ "Content-Type": "application/json" }});
                res.end(JSON.stringify(payload));
                return;
              }}

              res.writeHead(404);
              res.end();
            }});
            await new Promise<void>((r) => stubWorker.listen(0, "127.0.0.1", () => r()));
            const workerPort = (stubWorker.address() as net.AddressInfo).port;
            const workerUrl = `http://127.0.0.1:${{workerPort}}`;
            const lookupPublic = async () => [{{ address: "93.184.216.34", family: 4 as const }}];
            const audits: WebObserveAuditEvent[] = [];

            const makeDeps = (registry: WebObserveJobRegistry, extra: Record<string, unknown> = {{}}) => ({{
              backend: new BloodBrowserWorkerBackend(workerUrl, WORKER_TOKEN, {{ cancelTimeoutMs: 250 }}),
              jobRegistry: registry,
              ownerActorId: "hubbot",
              lookupFn: lookupPublic,
              getRuntimeSecrets: () => ["RUNTIME_SECRET_CANARY_555"],
              redactFn: (s: string) => s,
              auditLog: (ev: WebObserveAuditEvent) => audits.push(ev),
              ...extra,
            }});

            try {{
              // 1. Mandatory worker token: URL without token -> disabled!
              let noTokenErr = "";
              try {{
                await observeWebPage(
                  {{ url: "https://public.test/ok" }},
                  {{
                    workerUrl,
                    workerToken: "",
                    lookupFn: lookupPublic,
                    getRuntimeSecrets: () => [],
                    redactFn: (s: string) => s,
                  }}
                );
              }} catch (e: any) {{
                noTokenErr = e?.code || "";
              }}
              if (noTokenErr !== "web_browser_disabled") {{
                throw new Error(`Expected web_browser_disabled without token, got ${{noTokenErr}}`);
              }}

              // 2. Reject public worker URLs; accept loopback & private/internal endpoints.
              for (const badEndpoint of ["https://example.com", "http://93.184.216.34:18090", "http://0.0.0.0:18090"]) {{
                let rejected = false;
                try {{
                  validateWorkerEndpointUrl(badEndpoint);
                }} catch (e: any) {{
                  rejected = e?.code === "web_browser_disabled";
                }}
                if (!rejected) throw new Error(`Public worker URL must be rejected: ${{badEndpoint}}`);
              }}
              for (const okEndpoint of ["http://127.0.0.1:18090", "http://web-worker:18090", "http://10.89.0.5:18090"]) {{
                validateWorkerEndpointUrl(okEndpoint);
              }}

              // 3. Pre-DNS caller abort & pre-DNS wall deadline!
              const stalledDns = () => new Promise<Array<{{ address: string; family: 4 }}>>(() => {{}});
              const preDnsAc = new AbortController();
              setTimeout(() => preDnsAc.abort(), 80);
              const t0 = Date.now();
              let preDnsAbortErr = "";
              try {{
                await observeWebPage(
                  {{ url: "https://stalled-dns.test/page", timeout_ms: 10_000 }},
                  makeDeps(new WebObserveJobRegistry(1), {{ lookupFn: stalledDns }}),
                  preDnsAc.signal
                );
              }} catch (e: any) {{
                preDnsAbortErr = e?.code || "";
              }}
              if (preDnsAbortErr !== "cancelled" || Date.now() - t0 > 1_000) {{
                throw new Error(`Pre-DNS abort failed: code=${{preDnsAbortErr}} elapsed=${{Date.now() - t0}}`);
              }}

              const t1 = Date.now();
              let preDnsTimeoutErr = "";
              try {{
                await observeWebPage(
                  {{ url: "https://stalled-dns.test/page", timeout_ms: 1_000 }},
                  makeDeps(new WebObserveJobRegistry(1), {{ lookupFn: stalledDns }})
                );
              }} catch (e: any) {{
                preDnsTimeoutErr = e?.code || "";
              }}
              if (preDnsTimeoutErr !== "worker_timeout" || Date.now() - t1 > 2_500) {{
                throw new Error(`Pre-DNS timeout failed: code=${{preDnsTimeoutErr}} elapsed=${{Date.now() - t1}}`);
              }}

              // 4. Cancel HTTP 500 -> slot quarantined (NOT reused -> worker_busy)!
              const reg500 = new WebObserveJobRegistry(1, 60_000);
              observeBehavior = "hang";
              cancelBehavior = "http500";
              const ac500 = new AbortController();
              setTimeout(() => ac500.abort(), 80);
              let err500: WebObserveError | null = null;
              try {{
                await observeWebPage({{ url: "https://public.test/hang" }}, makeDeps(reg500), ac500.signal);
              }} catch (e) {{
                err500 = e as WebObserveError;
              }}
              if (!err500 || err500.code !== "cancelled" || !err500.cancelUnconfirmed || err500.quarantinedSlots !== 1) {{
                throw new Error(`Expected cancelUnconfirmed + quarantinedSlots=1 on 500, got: ${{JSON.stringify(err500)}}`);
              }}
              if (reg500.activeCount() !== 0 || reg500.quarantinedCount() !== 1) {{
                throw new Error(`Expected active=0 quarantined=1, got ${{reg500.activeCount()}}/${{reg500.quarantinedCount()}}`);
              }}
              // Slot must NOT be reused -> worker_busy!
              observeBehavior = "ok";
              let busyAfter500: WebObserveError | null = null;
              try {{
                await observeWebPage({{ url: "https://public.test/ok" }}, makeDeps(reg500));
              }} catch (e) {{
                busyAfter500 = e as WebObserveError;
              }}
              if (!busyAfter500 || busyAfter500.code !== "worker_busy" || busyAfter500.quarantinedSlots !== 1) {{
                throw new Error(`Expected worker_busy while quarantined, got: ${{JSON.stringify(busyAfter500)}}`);
              }}

              // Worker restart/recovery via /health reconciliation!
              const backendForRecon = new BloodBrowserWorkerBackend(workerUrl, WORKER_TOKEN, {{ cancelTimeoutMs: 250 }});
              healthState = {{ ok: true, active_jobs: 1, quarantined_jobs: 1, max_concurrent_jobs: 1 }};
              if (await reconcileWorkerQuarantine(backendForRecon, reg500)) {{
                throw new Error("Must NOT reconcile quarantine while worker still reports active/quarantined jobs");
              }}
              healthState = {{ ok: true, active_jobs: 0, quarantined_jobs: 0, max_concurrent_jobs: 1 }};
              if (!(await reconcileWorkerQuarantine(backendForRecon, reg500))) {{
                throw new Error("Expected quarantine reconciliation to succeed after clean worker restart");
              }}
              if (reg500.quarantinedCount() !== 0) throw new Error("Quarantine count should be 0 after reconcile");
              const recovered = await observeWebPage({{ url: "https://public.test/ok" }}, makeDeps(reg500));
              if (!recovered.ok) throw new Error("Expected observe to succeed after quarantine reconciliation");

              // 5. Cancel timeout -> slot quarantined!
              const regTimeout = new WebObserveJobRegistry(1, 60_000);
              observeBehavior = "hang";
              cancelBehavior = "timeout";
              const acTimeout = new AbortController();
              setTimeout(() => acTimeout.abort(), 80);
              let errCancelTimeout: WebObserveError | null = null;
              try {{
                await observeWebPage({{ url: "https://public.test/hang" }}, makeDeps(regTimeout), acTimeout.signal);
              }} catch (e) {{
                errCancelTimeout = e as WebObserveError;
              }}
              if (!errCancelTimeout?.cancelUnconfirmed || regTimeout.quarantinedCount() !== 1) {{
                throw new Error("Cancel timeout must quarantine slot");
              }}

              // 6. Cancel mismatched job_session_id -> rejected & slot quarantined!
              const regMismatch = new WebObserveJobRegistry(1, 60_000);
              observeBehavior = "hang";
              cancelBehavior = "mismatch";
              const acMismatch = new AbortController();
              setTimeout(() => acMismatch.abort(), 80);
              let errMismatch: WebObserveError | null = null;
              try {{
                await observeWebPage({{ url: "https://public.test/hang" }}, makeDeps(regMismatch), acMismatch.signal);
              }} catch (e) {{
                errMismatch = e as WebObserveError;
              }}
              if (!errMismatch?.cancelUnconfirmed || regMismatch.quarantinedCount() !== 1) {{
                throw new Error("Cancel session mismatch must quarantine slot");
              }}

              // 7. redirect: 'error' on BOTH /v1/observe and /v1/jobs/:id/cancel!
              observeBehavior = "redirect";
              let redirObsErr = "";
              try {{
                await observeWebPage({{ url: "https://public.test/ok" }}, makeDeps(new WebObserveJobRegistry(1)));
              }} catch (e: any) {{
                redirObsErr = e?.code || "";
              }}
              if (redirObsErr !== "worker_unavailable") {{
                throw new Error(`Expected worker_unavailable on observe 302, got ${{redirObsErr}}`);
              }}
              const regRedirCancel = new WebObserveJobRegistry(1, 60_000);
              observeBehavior = "hang";
              cancelBehavior = "redirect";
              const acRedir = new AbortController();
              setTimeout(() => acRedir.abort(), 80);
              try {{
                await observeWebPage({{ url: "https://public.test/hang" }}, makeDeps(regRedirCancel), acRedir.signal);
              }} catch {{}}
              if (regRedirCancel.quarantinedCount() !== 1) {{
                throw new Error("Cancel 302 redirect must fail-closed and quarantine slot");
              }}
              if (redirectTargetHits !== 0) {{
                throw new Error(`redirect: 'error' violated — redirect target hit ${{redirectTargetHits}} times!`);
              }}

              // 8. Strict response schema & correlation fail-closed checks!
              cancelBehavior = "ok";
              for (const badCase of [
                ["bad_ok", "worker_unavailable"],
                ["bad_job_id", "worker_unavailable"],
                ["bad_session_id", "worker_unavailable"],
                ["bad_status", "worker_unavailable"],
                ["bad_observed_at", "worker_unavailable"],
                ["private_final_url", "private_address_blocked"],
                ["secret_final_url", "url_contains_secret_or_pii"],
              ] as const) {{
                observeBehavior = badCase[0];
                let code = "";
                try {{
                  await observeWebPage({{ url: "https://public.test/ok" }}, makeDeps(new WebObserveJobRegistry(1)));
                }} catch (e: any) {{
                  code = e?.code || "";
                }}
                if (code !== badCase[1]) {{
                  throw new Error(`Case ${{badCase[0]}} expected ${{badCase[1]}}, got ${{code}}`);
                }}
              }}

              // Verify zero raw path/query across all audit events.
              const auditStr = JSON.stringify(audits);
              if (auditStr.includes("CANARY_PATH_SECRET") || auditStr.includes("CANARY_QUERY_SECRET")) {{
                throw new Error(`Canary leaked in adapter audits: ${{auditStr}}`);
              }}

              console.log(JSON.stringify({{ ok: true, audits: audits.length, redirect_hits: redirectTargetHits }}));
            }} finally {{
              stubWorker.close();
              redirectTarget.close();
            }}
            """
        )
        data = _run_bun_script(script)
        self.assertTrue(data["ok"])
        self.assertEqual(data["redirect_hits"], 0)

    def test_podman_topology_script_dry_run_and_non_internal_network_fail_closed(self) -> None:
        """Verify P1 #2 Podman script (`run-isolated-podman.sh`):
        - Refuses without `HUBBOT_WEB_WORKER_ISOLATED_VM_LAB_ONLY=1`,
        - Fails closed (exit non-zero) if existing `hubbot-web-internal` has `Internal=false`,
        - `--dry-run` with `Internal=true` emits dual-network topology:
          * egress-proxy attached to BOTH internal + outbound networks under `env -i`,
          * browser worker attached ONLY to internal network with `--dns=none`,
          * ZERO `127.0.0.1` in browser container proxy env!
        """
        script_path = REPO_ROOT / "deploy/web-browser-worker/run-isolated-podman.sh"
        self.assertTrue(script_path.exists())

        with tempfile.TemporaryDirectory(prefix="hubbot-podman-shim-") as tmpdir:
            fake_podman = Path(tmpdir) / "fake-podman"
            fake_podman.write_text(
                textwrap.dedent(
                    """#!/usr/bin/env bash
                    if [[ "$1" == "network" && "$2" == "exists" ]]; then
                      if [[ "$3" == "hubbot-web-internal" ]]; then
                        exit "${FAKE_INTERNAL_EXISTS:-0}"
                      fi
                      exit 1
                    fi
                    if [[ "$1" == "network" && "$2" == "inspect" ]]; then
                      echo "${FAKE_INTERNAL_FLAG:-true}"
                      exit 0
                    fi
                    exit 0
                    """
                ),
                encoding="utf-8",
            )
            fake_podman.chmod(fake_podman.stat().st_mode | stat.S_IXUSR)

            base_env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "PODMAN_BIN": str(fake_podman),
                "HUBBOT_WEB_WORKER_SKIP_BUILD": "1",
            }

            # 1. Refuses without isolated VM lab opt-in env.
            no_opt = subprocess.run(
                ["bash", str(script_path), "--dry-run"],
                env=base_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(no_opt.returncode, 0)
            self.assertIn("HUBBOT_WEB_WORKER_ISOLATED_VM_LAB_ONLY=1", no_opt.stderr)

            # 2. Existing non-internal network (`Internal=false`) -> MUST fail closed!
            non_internal = subprocess.run(
                ["bash", str(script_path), "--dry-run"],
                env={
                    **base_env,
                    "HUBBOT_WEB_WORKER_ISOLATED_VM_LAB_ONLY": "1",
                    "FAKE_INTERNAL_EXISTS": "0",
                    "FAKE_INTERNAL_FLAG": "false",
                },
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(non_internal.returncode, 0)
            self.assertIn("Internal='false'", non_internal.stderr)

            # 3. Valid internal network (`Internal=true`) `--dry-run` topology assertions!
            dry = subprocess.run(
                ["bash", str(script_path), "--dry-run"],
                env={
                    **base_env,
                    "HUBBOT_WEB_WORKER_ISOLATED_VM_LAB_ONLY": "1",
                    "FAKE_INTERNAL_EXISTS": "0",
                    "FAKE_INTERNAL_FLAG": "true",
                },
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(dry.returncode, 0, dry.stderr)
            out = dry.stdout
            # Egress proxy attached to both internal + outbound networks under env -i.
            self.assertIn("network connect hubbot-web-outbound egress-proxy", out)
            self.assertIn("hubbot-web-internal:alias=egress-proxy", out)
            # Extract browser worker command line.
            worker_lines = [line for line in out.splitlines() if "--name hubbot-web-worker-lab" in line]
            self.assertEqual(len(worker_lines), 1, out)
            worker_cmd = worker_lines[0]
            self.assertIn("--network hubbot-web-internal:alias=web-worker", worker_cmd)
            self.assertIn("--dns=none", worker_cmd)
            self.assertIn("--add-host=egress-proxy:", worker_cmd)
            self.assertIn("--read-only", worker_cmd)
            self.assertIn("--cap-drop=ALL", worker_cmd)
            self.assertIn("--security-opt=no-new-privileges", worker_cmd)
            self.assertIn("--user 65534:65534", worker_cmd)
            self.assertIn("HTTP_PROXY=http://worker:", worker_cmd)
            self.assertIn("@egress-proxy:3128", worker_cmd)
            self.assertNotIn("127.0.0.1", worker_cmd)
            self.assertNotIn("hubbot-web-outbound", worker_cmd)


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


class BrokerWebObserveMissingTokenDisabledTests(HubBotOpsTestCase):
    """Live broker HTTP test: URL set WITHOUT WORKER_TOKEN MUST stay disabled!"""

    def setUp(self) -> None:
        self.worker = MockWorkerServer()
        self.addCleanup(self.worker.close)
        self.env_overrides = {
            **NO_SIDECAR_ENV,
            "HUBBOT_WEB_BROWSER_WORKER_URL": self.worker.url,
            "HUBBOT_WEB_BROWSER_WORKER_TOKEN": "",
        }
        super().setUp()

    def test_url_without_token_stays_disabled(self) -> None:
        status, body = self.request(
            "POST",
            "/api/hubbot/internal/web-observe",
            {"url": "https://93.184.216.34/invite/CANARY_PATH_SECRET?ref=CANARY_QUERY_SECRET"},
        )
        self.assertEqual(status, 503, body)
        self.assertEqual(body.get("ok"), False)
        self.assertEqual(body.get("error"), "web_browser_disabled")
        self.assertEqual(len(self.worker.requests), 0)
        # Ensure neither canary leaked into error response or SQLite audit!
        self.assertNotIn("CANARY_PATH_SECRET", json.dumps(body))
        self.assertNotIn("CANARY_QUERY_SECRET", json.dumps(body))
        conn = sqlite3.connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT summary, payload_json FROM activity_events WHERE kind = 'web_observe'"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual(len(rows), 1)
        for col in rows[0]:
            self.assertNotIn("CANARY_PATH_SECRET", col)
            self.assertNotIn("CANARY_QUERY_SECRET", col)


class BrokerWebObserveLiveWorkerTests(HubBotOpsTestCase):
    """Live broker HTTP integration tests with a strict correlated mock worker."""

    def setUp(self) -> None:
        self.worker = MockWorkerServer()
        self.addCleanup(self.worker.close)
        self.env_overrides = {
            **NO_SIDECAR_ENV,
            "HUBBOT_WEB_BROWSER_WORKER_URL": self.worker.url,
            "HUBBOT_WEB_BROWSER_WORKER_TOKEN": "mock-worker-tok",
        }
        super().setUp()

    def test_live_broker_endpoint_with_mock_worker_and_zero_raw_path_audit(self) -> None:
        # 1. Allowed path + query passes end-to-end with ZERO raw path/query in response or SQLite!
        status, body = self.request(
            "POST",
            "/api/hubbot/internal/web-observe",
            {
                "url": "https://93.184.216.34/invite/CANARY_PATH_SECRET?ref=CANARY_QUERY_SECRET#frag",
                "mode": "extract_text",
            },
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"])
        self.assertIn("외부 웹 관측 데이터", body["untrusted_fence"])
        self.assertNotIn("\u202e", body["content"])
        self.assertNotIn("\u200b", body["content"])
        self.assertEqual(body["url"], "https://93.184.216.34")
        self.assertEqual(body["final_url"], "https://93.184.216.34")
        self.assertNotIn("CANARY_PATH_SECRET", json.dumps(body))
        self.assertNotIn("CANARY_QUERY_SECRET", json.dumps(body))

        # 2. Explicit `/invite/CANARY_PATH_SECRET?token=CANARY_QUERY_SECRET` is rejected (422)
        #    AND NEITHER canary leaks into error response or SQLite activity_events!
        rej_status, rej_body = self.request(
            "POST",
            "/api/hubbot/internal/web-observe",
            {
                "url": "https://93.184.216.34/invite/CANARY_PATH_SECRET?token=CANARY_QUERY_SECRET",
                "mode": "extract_text",
            },
        )
        self.assertEqual(rej_status, 422, rej_body)
        self.assertEqual(rej_body.get("error"), "url_contains_secret_or_pii")
        self.assertNotIn("CANARY_PATH_SECRET", json.dumps(rej_body))
        self.assertNotIn("CANARY_QUERY_SECRET", json.dumps(rej_body))

        # Inspect SQLite activity_events: ZERO raw path, ZERO query, ZERO token across ALL rows!
        conn = sqlite3.connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT kind, summary, payload_json FROM activity_events WHERE kind = 'web_observe' ORDER BY rowid ASC"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual(len(rows), 2)
        for _kind, summary, payload_json in rows:
            for forbidden in ("CANARY_PATH_SECRET", "CANARY_QUERY_SECRET", "/invite/", "mock-worker-tok"):
                self.assertNotIn(forbidden, summary)
                self.assertNotIn(forbidden, payload_json)
            payload = json.loads(payload_json)
            self.assertEqual(payload["host"], "93.184.216.34")
            self.assertEqual(payload["port"], 443)
            self.assertNotIn("pathname", payload)
            self.assertEqual(len(payload["path_hash"]), 8)
            self.assertEqual(payload["mode"], "extract_text")
        self.assertTrue(json.loads(rows[0][2])["ok"])
        self.assertFalse(json.loads(rows[1][2])["ok"])


if __name__ == "__main__":
    unittest.main()
