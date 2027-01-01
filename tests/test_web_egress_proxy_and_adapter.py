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
import sys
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

            // 1. Synthetic target HTTP + WebSocket server on loopback (raw net.Server
            // so WebSocket 101 upgrades work deterministically on Bun 1.3.x & 1.4.x).
            let originHits = 0;
            let seenHeaders: Record<string, unknown> = {};
            const originSockets = new Set<net.Socket>();
            const originServer = net.createServer((socket) => {
              originSockets.add(socket);
              socket.once("close", () => originSockets.delete(socket));
              socket.on("error", () => {});
              let buf = Buffer.alloc(0);
              const onData = (chunk: Buffer) => {
                buf = Buffer.concat([buf, chunk]);
                const endIdx = buf.indexOf("\\r\\n\\r\\n");
                if (endIdx < 0) return;
                socket.removeListener("data", onData);
                const headLines = buf.subarray(0, endIdx).toString("latin1").split("\\r\\n");
                const reqTarget = (headLines[0] ?? "").split(" ")[1] ?? "/";
                const hdrs: Record<string, string> = {};
                for (let i = 1; i < headLines.length; i += 1) {
                  const ci = headLines[i].indexOf(":");
                  if (ci > 0) hdrs[headLines[i].slice(0, ci).toLowerCase()] = headLines[i].slice(ci + 1).trim();
                }
                originHits += 1;
                seenHeaders = { ...hdrs };
                if (hdrs["upgrade"]?.toLowerCase() === "websocket") {
                  socket.write(
                    "HTTP/1.1 101 Switching Protocols\\r\\n" +
                    "Upgrade: websocket\\r\\n" +
                    "Connection: Upgrade\\r\\n\\r\\n"
                  );
                  const tail = buf.subarray(endIdx + 4);
                  if (tail.length > 0) socket.write(tail);
                  socket.on("data", (d) => socket.write(d));
                  return;
                }
                if (reqTarget.startsWith("/redirect-loopback")) {
                  socket.end(
                    "HTTP/1.1 302 Found\\r\\n" +
                    "Location: http://127.0.0.1/secret\\r\\n" +
                    "Content-Length: 0\\r\\n" +
                    "Connection: close\\r\\n\\r\\n"
                  );
                  return;
                }
                if (reqTarget.startsWith("/redirect-imds")) {
                  socket.end(
                    "HTTP/1.1 302 Found\\r\\n" +
                    "Location: http://169.254.169.254/latest/meta-data/\\r\\n" +
                    "Content-Length: 0\\r\\n" +
                    "Connection: close\\r\\n\\r\\n"
                  );
                  return;
                }
                if (reqTarget.startsWith("/oversized")) {
                  const big = "A".repeat(40_000);
                  socket.end(
                    "HTTP/1.1 200 OK\\r\\n" +
                    "Content-Type: text/plain\\r\\n" +
                    `Content-Length: ${big.length}\\r\\n` +
                    "Connection: close\\r\\n\\r\\n" +
                    big
                  );
                  return;
                }
                const okBody = "OK_SYNTHETIC_ORIGIN";
                socket.end(
                  "HTTP/1.1 200 OK\\r\\n" +
                  "Content-Type: text/plain\\r\\n" +
                  `Content-Length: ${okBody.length}\\r\\n` +
                  "Connection: close\\r\\n\\r\\n" +
                  okBody
                );
              };
              socket.on("data", onData);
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
                let settled = false;
                const doneResolve = (val: string) => {
                  if (settled) return;
                  settled = true;
                  resolve(val);
                };
                const doneReject = (err: Error) => {
                  if (settled) return;
                  settled = true;
                  reject(err);
                };
                const sock = net.connect({ host: proxy.host, port: proxy.port });
                const chunks: Buffer[] = [];
                sock.setTimeout(2500, () => {
                  sock.destroy();
                  doneReject(new Error(`rawProxyRequest timed out; partial=${Buffer.concat(chunks).toString("utf-8")}`));
                });
                sock.on("connect", () => sock.write(raw));
                sock.on("data", (d) => {
                  chunks.push(d);
                  const str = Buffer.concat(chunks).toString("utf-8");
                  if (str.includes("\\r\\n\\r\\n")) {
                    if (str.startsWith("HTTP/1.1 200 Connection Established") || str.startsWith("HTTP/1.1 101 ")) {
                      sock.destroy();
                      doneResolve(str);
                    }
                  }
                });
                sock.on("end", () => doneResolve(Buffer.concat(chunks).toString("utf-8")));
                sock.on("error", (err) => doneReject(err));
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
              for (const s of originSockets) s.destroy();
              originServer.close();
              tunnelTarget.close();
            }
            """
        ).replace("__PROXY_MOD__", proxy_mod)
        data = _run_bun_script(script)
        self.assertTrue(data["ok"])
        self.assertGreater(data["audit_events"], 15)

    def test_egress_proxy_raw_http_parser_smuggling_framing_stall_and_cancel_hardening(self) -> None:
        """Security audit verification for the raw `net.createServer` HTTP/1.1 parser
        in `broker/web_egress_proxy.ts`:
        - Malformed framing & smuggling defenses (TE+CL conflict -> 400, duplicate CL
          identical & conflicting -> 400, any TE alone -> 501, non-zero/invalid CL on
          GET/HEAD/CONNECT -> 400, bare LF/CR, obs-fold, space before colon, NUL/CTL,
          invalid HTTP version, duplicate/missing Host, pipelined trailing bytes -> 400)
        - Header size cap (> 16 KiB) & header count cap (> 64 headers) -> 431
        - Slowloris / stall incomplete header timeout -> 408 + prompt close
        - Mid-header, mid-upstream-request, mid-CONNECT, and mid-DNS client abort
          boundaries with `maxConnections: 1` proving zero leaked slots/sockets/timers
        - Valid edge cases (split-chunk CRLF, `Content-Length: 0` on GET, CONNECT
          post-`\\r\\n\\r\\n` payload) continue to work cleanly with zero raw URL logs.
        """
        proxy_mod = json.dumps(str(REPO_ROOT / "broker/web_egress_proxy.ts"))
        script = textwrap.dedent(
            r"""
            import net from "node:net";
            import {
              createWebEgressProxyServer,
              type EgressAuditEvent,
            } from __PROXY_MOD__;

            let originHits = 0;
            let slowUpstreamClosedAt = 0;
            let slowUpstreamStartedAt = 0;
            const originSockets = new Set<net.Socket>();
            const originServer = net.createServer((socket) => {
              originSockets.add(socket);
              socket.once("close", () => originSockets.delete(socket));
              socket.on("error", () => {});
              let buf = Buffer.alloc(0);
              const onData = (chunk: Buffer) => {
                buf = Buffer.concat([buf, chunk]);
                const endIdx = buf.indexOf("\r\n\r\n");
                if (endIdx < 0) return;
                socket.removeListener("data", onData);
                const reqLine = buf.subarray(0, endIdx).toString("latin1").split("\r\n")[0] ?? "";
                const targetPath = reqLine.split(" ")[1] ?? "/";
                originHits += 1;
                if (targetPath.startsWith("/slow")) {
                  slowUpstreamStartedAt = Date.now();
                  const holdTimer = setTimeout(() => {
                    if (!socket.destroyed) {
                      const body = "LATE_SLOW_BODY";
                      socket.end(
                        "HTTP/1.1 200 OK\r\n" +
                        `Content-Length: ${body.length}\r\n` +
                        "Connection: close\r\n\r\n" +
                        body
                      );
                    }
                  }, 5000);
                  socket.once("close", () => {
                    clearTimeout(holdTimer);
                    slowUpstreamClosedAt = Date.now();
                  });
                  return;
                }
                const body = "HARDENED_OK";
                socket.end(
                  "HTTP/1.1 200 OK\r\n" +
                  "Content-Type: text/plain\r\n" +
                  `Content-Length: ${body.length}\r\n` +
                  "Connection: close\r\n\r\n" +
                  body
                );
              };
              socket.on("data", onData);
            });
            await new Promise<void>((resolve) => originServer.listen(0, "127.0.0.1", () => resolve()));
            const originPort = (originServer.address() as net.AddressInfo).port;

            let tunnelConnects = 0;
            let lastTunnelClosedAt = 0;
            const tunnelSockets = new Set<net.Socket>();
            const tunnelTarget = net.createServer((sock) => {
              tunnelConnects += 1;
              tunnelSockets.add(sock);
              sock.on("error", () => {});
              sock.once("close", () => {
                tunnelSockets.delete(sock);
                lastTunnelClosedAt = Date.now();
              });
              sock.on("data", (chunk) => {
                sock.write(Buffer.concat([Buffer.from("TUNNEL:"), chunk]));
              });
            });
            await new Promise<void>((resolve) => tunnelTarget.listen(0, "127.0.0.1", () => resolve()));
            const tunnelPort = (tunnelTarget.address() as net.AddressInfo).port;

            const PROXY_AUTH = "hardened-proxy-secret-123";
            const authHeader = "Basic " + Buffer.from(`worker:${PROXY_AUTH}`).toString("base64");
            const auditEvents: EgressAuditEvent[] = [];

            const proxy = await createWebEgressProxyServer({
              listenHost: "127.0.0.1",
              listenPort: 0,
              allowedMethods: ["GET", "HEAD"],
              proxyAuthToken: PROXY_AUTH,
              maxConnections: 1,
              headerTimeoutMs: 220,
              requestTimeoutMs: 4000,
              lookupFn: async (host) => {
                if (host === "public.test") {
                  return [{ address: "93.184.216.34", family: 4 }];
                }
                if (host === "slowdns.test") {
                  await new Promise((r) => setTimeout(r, 180));
                  return [{ address: "93.184.216.34", family: 4 }];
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

            function sendRaw(
              raw: string | Buffer,
              opts: { timeoutMs?: number } = {},
            ): Promise<{ status: number; raw: string; closedMs: number }> {
              return new Promise((resolve, reject) => {
                const started = Date.now();
                let settled = false;
                const chunks: Buffer[] = [];
                const sock = net.connect({ host: proxy.host, port: proxy.port });
                const timer = setTimeout(() => {
                  if (!settled) {
                    settled = true;
                    sock.destroy();
                    reject(new Error(`sendRaw timed out; partial=${Buffer.concat(chunks).toString("utf-8")}`));
                  }
                }, opts.timeoutMs ?? 2000);
                const finish = () => {
                  if (settled) return;
                  settled = true;
                  clearTimeout(timer);
                  const text = Buffer.concat(chunks).toString("utf-8");
                  const m = /^HTTP\/1\.[01] (\d{3})\b/.exec(text);
                  resolve({ status: m ? Number(m[1]) : 0, raw: text, closedMs: Date.now() - started });
                };
                sock.on("connect", () => {
                  if (raw.length > 0) sock.write(raw);
                });
                sock.on("data", (d) => chunks.push(d));
                sock.on("end", finish);
                sock.on("close", finish);
                sock.on("error", (err) => {
                  if (chunks.length > 0) {
                    finish();
                  } else if (!settled) {
                    settled = true;
                    clearTimeout(timer);
                    reject(err);
                  }
                });
              });
            }

            try {
              // --------------------------------------------------------------
              // 1. Malformed Framing & Request Smuggling Rejection Matrix
              // --------------------------------------------------------------
              const cases: Array<{ name: string; raw: string | Buffer; allowedStatuses: number[] }> = [
                {
                  name: "TE + CL conflict (TE first)",
                  raw:
                    `GET http://public.test/invite/CANARY_SECRET?k=CANARY_Q HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    `Proxy-Authorization: ${authHeader}\r\n` +
                    `Transfer-Encoding: chunked\r\n` +
                    `Content-Length: 0\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "CL + TE conflict (CL first)",
                  raw:
                    `GET http://public.test/a HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    `Proxy-Authorization: ${authHeader}\r\n` +
                    `Content-Length: 5\r\n` +
                    `Transfer-Encoding: chunked\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "Duplicate identical Content-Length (0, 0)",
                  raw:
                    `GET http://public.test/a HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    `Proxy-Authorization: ${authHeader}\r\n` +
                    `Content-Length: 0\r\n` +
                    `Content-Length: 0\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "Duplicate conflicting Content-Length (0, 5)",
                  raw:
                    `GET http://public.test/a HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    `Proxy-Authorization: ${authHeader}\r\n` +
                    `Content-Length: 0\r\n` +
                    `Content-Length: 5\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "Comma-separated Content-Length (0, 0)",
                  raw:
                    `GET http://public.test/a HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    `Proxy-Authorization: ${authHeader}\r\n` +
                    `Content-Length: 0, 0\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "Transfer-Encoding: chunked alone on GET",
                  raw:
                    `GET http://public.test/a HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    `Proxy-Authorization: ${authHeader}\r\n` +
                    `Transfer-Encoding: chunked\r\n\r\n`,
                  allowedStatuses: [400, 501],
                },
                {
                  name: "Transfer-Encoding: chunked alone on CONNECT",
                  raw:
                    `CONNECT public.test:443 HTTP/1.1\r\n` +
                    `Host: public.test:443\r\n` +
                    `Proxy-Authorization: ${authHeader}\r\n` +
                    `Transfer-Encoding: chunked\r\n\r\n`,
                  allowedStatuses: [400, 501],
                },
                {
                  name: "Transfer-Encoding: gzip alone",
                  raw:
                    `GET http://public.test/a HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    `Proxy-Authorization: ${authHeader}\r\n` +
                    `Transfer-Encoding: gzip\r\n\r\n`,
                  allowedStatuses: [400, 501],
                },
                {
                  name: "Non-zero Content-Length on GET",
                  raw:
                    `GET http://public.test/a HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    `Proxy-Authorization: ${authHeader}\r\n` +
                    `Content-Length: 5\r\n\r\nhello`,
                  allowedStatuses: [400],
                },
                {
                  name: "Non-zero Content-Length on HEAD",
                  raw:
                    `HEAD http://public.test/a HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    `Proxy-Authorization: ${authHeader}\r\n` +
                    `Content-Length: 5\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "Non-zero Content-Length on CONNECT",
                  raw:
                    `CONNECT public.test:443 HTTP/1.1\r\n` +
                    `Host: public.test:443\r\n` +
                    `Proxy-Authorization: ${authHeader}\r\n` +
                    `Content-Length: 5\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "Negative Content-Length",
                  raw:
                    `GET http://public.test/a HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    `Content-Length: -1\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "Leading plus Content-Length",
                  raw:
                    `GET http://public.test/a HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    `Content-Length: +0\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "Non-digit Content-Length",
                  raw:
                    `GET http://public.test/a HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    `Content-Length: abc\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "Bare LF inside header block",
                  raw:
                    `GET http://public.test/a HTTP/1.1\r\n` +
                    `Host: public.test\nX-Smuggle: 1\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "Bare LF only (no CRLF at all - must reject 400 immediately, not 408)",
                  raw: `GET http://public.test/a HTTP/1.1\nHost: public.test\n\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "Bare CR inside header block",
                  raw:
                    `GET http://public.test/a HTTP/1.1\r\n` +
                    `Host: public.test\rX-Smuggle: 1\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "Bare CR before CRLFCRLF",
                  raw: `GET http://public.test/a HTTP/1.1\r\nHost: public.test\r\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "obs-fold leading space",
                  raw:
                    `GET http://public.test/a HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    ` folded-continuation\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "obs-fold leading tab",
                  raw:
                    `GET http://public.test/a HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    `\tfolded-tab\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "Space before colon in header name",
                  raw:
                    `GET http://public.test/a HTTP/1.1\r\n` +
                    `Host : public.test\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "Invalid header name token",
                  raw:
                    `GET http://public.test/a HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    `Bad@Header: 1\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "Invalid HTTP version 2.0",
                  raw: `GET http://public.test/a HTTP/2.0\r\nHost: public.test\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "Invalid HTTP version 1.2",
                  raw: `GET http://public.test/a HTTP/1.2\r\nHost: public.test\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "Extra space in request-line",
                  raw: `GET  http://public.test/a HTTP/1.1\r\nHost: public.test\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "NUL byte in request-line",
                  raw: Buffer.from("GET http://public.test/\x00a HTTP/1.1\r\nHost: public.test\r\n\r\n", "latin1"),
                  allowedStatuses: [400],
                },
                {
                  name: "Control char in header value",
                  raw: Buffer.from("GET http://public.test/a HTTP/1.1\r\nHost: public.test\r\nX-Ctl: a\x07b\r\n\r\n", "latin1"),
                  allowedStatuses: [400],
                },
                {
                  name: "Duplicate Host header (identical)",
                  raw:
                    `GET http://public.test/a HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    `Host: public.test\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "Duplicate Host header (conflicting)",
                  raw:
                    `GET http://public.test/a HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    `Host: evil.test\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "Missing Host header on HTTP/1.1",
                  raw: `GET http://public.test/a HTTP/1.1\r\nProxy-Authorization: ${authHeader}\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "Pipelined trailing smuggled request on GET",
                  raw:
                    `GET http://public.test/ok HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    `Proxy-Authorization: ${authHeader}\r\n\r\n` +
                    `GET http://127.0.0.1/admin HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n`,
                  allowedStatuses: [400],
                },
                {
                  name: "Oversized headers (> 16 KiB) with terminator",
                  raw:
                    `GET http://public.test/a HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    `X-Big: ${"A".repeat(17 * 1024)}\r\n\r\n`,
                  allowedStatuses: [431],
                },
                {
                  name: "Oversized headers (> 16 KiB) without terminator",
                  raw:
                    `GET http://public.test/a HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    `X-Big: ${"B".repeat(18 * 1024)}`,
                  allowedStatuses: [431],
                },
                {
                  name: "Too many headers (65 > 64)",
                  raw:
                    `GET http://public.test/a HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    Array.from({ length: 64 }, (_, i) => `X-H-${i}: v`).join("\r\n") +
                    `\r\n\r\n`,
                  allowedStatuses: [431],
                },
              ];

              for (const tc of cases) {
                const res = await sendRaw(tc.raw);
                if (!tc.allowedStatuses.includes(res.status)) {
                  throw new Error(
                    `Case '${tc.name}' expected status in ${JSON.stringify(tc.allowedStatuses)}, got ${res.status}; raw=${res.raw}`
                  );
                }
                if (!/^connection:\s*close$/im.test(res.raw)) {
                  throw new Error(`Case '${tc.name}' missing 'Connection: close' header: ${res.raw}`);
                }
              }
              if (originHits !== 0 || tunnelConnects !== 0) {
                throw new Error(
                  `Malformed/smuggled requests MUST NOT reach upstream! originHits=${originHits} tunnelConnects=${tunnelConnects}`
                );
              }

              // Valid edge cases: Content-Length: 0 on GET & split-chunk CRLF MUST pass!
              const clZeroRes = await sendRaw(
                `GET http://public.test/ok HTTP/1.1\r\n` +
                `Host: public.test\r\n` +
                `Proxy-Authorization: ${authHeader}\r\n` +
                `Content-Length: 0\r\n\r\n`
              );
              if (clZeroRes.status !== 200 || !clZeroRes.raw.includes("HARDENED_OK")) {
                throw new Error(`Expected 200 for valid GET with Content-Length: 0, got: ${clZeroRes.raw}`);
              }

              // Split \r and \n across two TCP writes must NOT falsely fail CRLF validation!
              const splitCrlfRes = await new Promise<string>((resolve, reject) => {
                const s = net.connect({ host: proxy.host, port: proxy.port });
                const chunks: Buffer[] = [];
                s.setTimeout(2000, () => {
                  s.destroy();
                  reject(new Error("split CRLF request timed out"));
                });
                s.on("connect", () => {
                  s.write("GET http://public.test/ok HTTP/1.1\r");
                  setTimeout(() => {
                    s.write(`\nHost: public.test\r\nProxy-Authorization: ${authHeader}\r\n\r`);
                    setTimeout(() => s.write("\n"), 15);
                  }, 15);
                });
                s.on("data", (d) => chunks.push(d));
                s.on("end", () => resolve(Buffer.concat(chunks).toString("utf-8")));
                s.on("error", reject);
              });
              if (!splitCrlfRes.startsWith("HTTP/1.1 200") || !splitCrlfRes.includes("HARDENED_OK")) {
                throw new Error(`Expected 200 for split-chunk valid CRLF, got: ${splitCrlfRes}`);
              }

              // Valid CONNECT with post-\r\n\r\n payload forwards ONLY bytes after \r\n\r\n once connected.
              const connectPayloadEcho = await new Promise<string>((resolve, reject) => {
                const s = net.connect({ host: proxy.host, port: proxy.port });
                let text = "";
                const timer = setTimeout(() => {
                  s.destroy();
                  reject(new Error(`CONNECT post-head payload timed out; partial=${text}`));
                }, 2000);
                s.on("connect", () => {
                  s.write(
                    `CONNECT public.test:443 HTTP/1.1\r\n` +
                    `Host: public.test:443\r\n` +
                    `Proxy-Authorization: ${authHeader}\r\n\r\n` +
                    `EARLY_HELLO`
                  );
                });
                s.on("data", (d) => {
                  text += d.toString("utf-8");
                  if (text.includes("HTTP/1.1 200 Connection Established\r\n\r\n") && text.includes("TUNNEL:EARLY_HELLO")) {
                    clearTimeout(timer);
                    s.destroy();
                    resolve(text);
                  }
                });
                s.on("error", (err) => {
                  clearTimeout(timer);
                  reject(err);
                });
              });
              if (!connectPayloadEcho.includes("TUNNEL:EARLY_HELLO")) {
                throw new Error(`CONNECT post-header payload failed: ${connectPayloadEcho}`);
              }
              // Give close event a tick so maxConnections=1 slot releases before next checks.
              await new Promise((r) => setTimeout(r, 30));

              // --------------------------------------------------------------
              // 2. Slowloris / Stall Header Timeout -> 408 + prompt close
              // --------------------------------------------------------------
              // 2a. Stalled incomplete headers
              const stallPartial = await sendRaw(
                "GET http://public.test/stall HTTP/1.1\r\nHost: public.test\r\n",
                { timeoutMs: 1500 },
              );
              if (stallPartial.status !== 408 || stallPartial.closedMs > 1200) {
                throw new Error(
                  `Expected prompt 408 on stalled incomplete headers, got status=${stallPartial.status} closedMs=${stallPartial.closedMs} raw=${stallPartial.raw}`
                );
              }

              // 2b. Idle 0-byte connection stall
              const stallIdle = await sendRaw("", { timeoutMs: 1500 });
              if (stallIdle.status !== 408 || stallIdle.closedMs > 1200) {
                throw new Error(
                  `Expected prompt 408 on idle connection, got status=${stallIdle.status} closedMs=${stallIdle.closedMs}`
                );
              }

              // 2c. Trickle Slowloris (1 byte every 40ms must still expire at total headerTimeoutMs=220ms)
              const stallTrickle = await new Promise<{ status: number; closedMs: number }>((resolve, reject) => {
                const started = Date.now();
                const s = net.connect({ host: proxy.host, port: proxy.port });
                const chunks: Buffer[] = [];
                let iv: ReturnType<typeof setInterval> | null = null;
                let settled = false;
                const done = () => {
                  if (settled) return;
                  settled = true;
                  if (iv) clearInterval(iv);
                  clearTimeout(hardTimer);
                  const text = Buffer.concat(chunks).toString("utf-8");
                  const m = /^HTTP\/1\.[01] (\d{3})\b/.exec(text);
                  resolve({ status: m ? Number(m[1]) : 0, closedMs: Date.now() - started });
                };
                const hardTimer = setTimeout(() => {
                  s.destroy();
                  reject(new Error("Slowloris trickle test timed out without 408"));
                }, 1500);
                s.on("connect", () => {
                  s.write("GET http://public.test/trickle HTTP/1.1\r\n");
                  let idx = 0;
                  iv = setInterval(() => {
                    if (!s.destroyed && s.writable) {
                      try { s.write(`X-T-${idx++}: a\r\n`); } catch {}
                    }
                  }, 40);
                });
                s.on("data", (d) => chunks.push(d));
                s.on("end", done);
                s.on("close", done);
                s.on("error", done);
              });
              if (stallTrickle.status !== 408 || stallTrickle.closedMs > 1200) {
                throw new Error(
                  `Expected prompt 408 on Slowloris trickle, got status=${stallTrickle.status} closedMs=${stallTrickle.closedMs}`
                );
              }

              // --------------------------------------------------------------
              // 3. Abrupt Client Abort / Cancel Boundaries (maxConnections: 1!)
              // --------------------------------------------------------------
              // 3a. Mid-header abrupt client abort
              await new Promise<void>((resolve) => {
                const s = net.connect({ host: proxy.host, port: proxy.port });
                s.on("connect", () => {
                  s.write("GET http://public.test/partial");
                  setTimeout(() => {
                    s.destroy();
                    resolve();
                  }, 25);
                });
                s.on("error", () => resolve());
              });
              await new Promise((r) => setTimeout(r, 30));

              const afterMidHeaderAbort = await sendRaw(
                `GET http://public.test/ok HTTP/1.1\r\nHost: public.test\r\nProxy-Authorization: ${authHeader}\r\n\r\n`
              );
              if (afterMidHeaderAbort.status !== 200 || !afterMidHeaderAbort.raw.includes("HARDENED_OK")) {
                throw new Error(`Proxy unhealthy after mid-header abort: ${afterMidHeaderAbort.raw}`);
              }

              // 3b. Mid-upstream-request abrupt client abort -> must cancel upstream promptly & free slot!
              slowUpstreamStartedAt = 0;
              slowUpstreamClosedAt = 0;
              await new Promise<void>((resolve) => {
                const s = net.connect({ host: proxy.host, port: proxy.port });
                s.on("connect", () => {
                  s.write(
                    `GET http://public.test/slow HTTP/1.1\r\n` +
                    `Host: public.test\r\n` +
                    `Proxy-Authorization: ${authHeader}\r\n\r\n`
                  );
                  const waitAndDestroy = () => {
                    if (slowUpstreamStartedAt > 0) {
                      s.destroy();
                      resolve();
                    } else {
                      setTimeout(waitAndDestroy, 15);
                    }
                  };
                  setTimeout(waitAndDestroy, 20);
                });
                s.on("error", () => resolve());
              });
              const abortCheckStart = Date.now();
              while (slowUpstreamClosedAt === 0 && Date.now() - abortCheckStart < 1000) {
                await new Promise((r) => setTimeout(r, 20));
              }
              if (slowUpstreamClosedAt === 0 || slowUpstreamClosedAt - slowUpstreamStartedAt > 1000) {
                throw new Error(
                  `Expected upstream HTTP request to abort promptly on client cancel; started=${slowUpstreamStartedAt} closed=${slowUpstreamClosedAt}`
                );
              }
              // With maxConnections: 1, immediate next request proves activeConnections was NOT leaked!
              const afterMidUpstreamAbort = await sendRaw(
                `GET http://public.test/ok HTTP/1.1\r\nHost: public.test\r\nProxy-Authorization: ${authHeader}\r\n\r\n`
              );
              if (afterMidUpstreamAbort.status !== 200 || !afterMidUpstreamAbort.raw.includes("HARDENED_OK")) {
                throw new Error(`Proxy slot leaked or unhealthy after mid-upstream abort: ${afterMidUpstreamAbort.raw}`);
              }

              // 3c. Mid-CONNECT tunnel abrupt client abort -> must close upstream tunnel promptly & free slot!
              lastTunnelClosedAt = 0;
              let connectAbortedAt = 0;
              await new Promise<void>((resolve, reject) => {
                const s = net.connect({ host: proxy.host, port: proxy.port });
                let stage = 0;
                let text = "";
                const timer = setTimeout(() => {
                  s.destroy();
                  reject(new Error("CONNECT mid-tunnel test timed out"));
                }, 2000);
                s.on("connect", () => {
                  s.write(
                    `CONNECT public.test:443 HTTP/1.1\r\n` +
                    `Host: public.test:443\r\n` +
                    `Proxy-Authorization: ${authHeader}\r\n\r\n`
                  );
                });
                s.on("data", (d) => {
                  text += d.toString("utf-8");
                  if (stage === 0 && text.includes("200 Connection Established")) {
                    stage = 1;
                    text = "";
                    s.write("MID_TUNNEL_PING");
                  } else if (stage === 1 && text.includes("TUNNEL:MID_TUNNEL_PING")) {
                    clearTimeout(timer);
                    connectAbortedAt = Date.now();
                    s.destroy();
                    resolve();
                  }
                });
                s.on("error", (err) => {
                  clearTimeout(timer);
                  reject(err);
                });
              });
              const tunnelWaitStart = Date.now();
              while (lastTunnelClosedAt === 0 && Date.now() - tunnelWaitStart < 1000) {
                await new Promise((r) => setTimeout(r, 20));
              }
              if (lastTunnelClosedAt === 0 || lastTunnelClosedAt - connectAbortedAt > 1000) {
                throw new Error(
                  `Expected CONNECT upstream tunnel to tear down promptly on client abort; aborted=${connectAbortedAt} closed=${lastTunnelClosedAt}`
                );
              }
              const afterMidConnectAbort = await sendRaw(
                `GET http://public.test/ok HTTP/1.1\r\nHost: public.test\r\nProxy-Authorization: ${authHeader}\r\n\r\n`
              );
              if (afterMidConnectAbort.status !== 200 || !afterMidConnectAbort.raw.includes("HARDENED_OK")) {
                throw new Error(`Proxy slot leaked or unhealthy after mid-CONNECT abort: ${afterMidConnectAbort.raw}`);
              }

              // 3d. Client aborts CONNECT while DNS resolution is still pending -> ZERO upstream dial & slot freed!
              const connectsBeforeSlowDnsAbort = tunnelConnects;
              await new Promise<void>((resolve) => {
                const s = net.connect({ host: proxy.host, port: proxy.port });
                s.on("connect", () => {
                  s.write(
                    `CONNECT slowdns.test:443 HTTP/1.1\r\n` +
                    `Host: slowdns.test:443\r\n` +
                    `Proxy-Authorization: ${authHeader}\r\n\r\n`
                  );
                  setTimeout(() => {
                    s.destroy();
                    resolve();
                  }, 40);
                });
                s.on("error", () => resolve());
              });
              // Wait past the 180ms synthetic DNS delay and confirm upstream tunnel was NEVER dialed.
              await new Promise((r) => setTimeout(r, 240));
              if (tunnelConnects !== connectsBeforeSlowDnsAbort) {
                throw new Error(
                  `CONNECT aborted during DNS MUST NOT dial upstream! before=${connectsBeforeSlowDnsAbort} after=${tunnelConnects}`
                );
              }
              const afterSlowDnsAbort = await sendRaw(
                `GET http://public.test/ok HTTP/1.1\r\nHost: public.test\r\nProxy-Authorization: ${authHeader}\r\n\r\n`
              );
              if (afterSlowDnsAbort.status !== 200 || !afterSlowDnsAbort.raw.includes("HARDENED_OK")) {
                throw new Error(`Proxy slot leaked after mid-DNS CONNECT abort: ${afterSlowDnsAbort.raw}`);
              }

              // Zero raw URL path/query/secrets in all audit logs!
              const auditBlob = JSON.stringify(auditEvents);
              for (const forbidden of ["CANARY_SECRET", "CANARY_Q", PROXY_AUTH, "/invite/", "/stall", "/trickle"]) {
                if (auditBlob.includes(forbidden)) {
                  throw new Error(`Forbidden canary '${forbidden}' leaked into proxy audit events: ${auditBlob}`);
                }
              }

              console.log(JSON.stringify({ ok: true, framing_cases: cases.length, audit_events: auditEvents.length }));
            } finally {
              await proxy.close().catch(() => {});
              for (const s of originSockets) s.destroy();
              for (const s of tunnelSockets) s.destroy();
              originServer.close();
              tunnelTarget.close();
            }
            """
        ).replace("__PROXY_MOD__", proxy_mod)
        data = _run_bun_script(script)
        self.assertTrue(data["ok"])
        self.assertGreaterEqual(data["framing_cases"], 30)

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
                // 3. REAL worker_supervisor.ts wired to our opt-in synthetic-test-only harness
                //    (NEVER the default driver; default is PodmanPerJobContainerRunner).
                const supervisor = await createWorkerSupervisorServer({{
                  listenHost: "127.0.0.1",
                  listenPort: 0,
                  workerToken: WORKER_TOKEN,
                  engineDriver: "synthetic-test-only",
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
                  // A. /health requires Bearer auth and reports slot counters + explicit driver.
                  const unauthHealth = await fetch(`${{supervisor.url}}/health`);
                  if (unauthHealth.status !== 401) throw new Error(`Expected 401 on unauth /health, got ${{unauthHealth.status}}`);
                  const rawHealthRes = await fetch(`${{supervisor.url}}/health`, {{
                    headers: {{ Authorization: `Bearer ${{WORKER_TOKEN}}` }},
                  }});
                  const rawHealth = await rawHealthRes.json();
                  if (rawHealth.driver !== "synthetic-test-only" || rawHealth.synthetic_test_only !== true || rawHealth.per_job_container_isolation !== false) {{
                    throw new Error(`Expected explicit synthetic-test-only telemetry in /health: ${{JSON.stringify(rawHealth)}}`);
                  }}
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
        """Verify 3-layer Podman topology (`Containerfile` + `run-isolated-podman.sh`):
        - `Containerfile` is a minimal secret-less single-job image (NO Bun,
          NO `worker_supervisor.ts`, NO `WORKER_TOKEN`, NO listening port,
          `USER 65534:65534`, `ENTRYPOINT ["/opt/blood-browser/blood-browser"]`).
        - `run-isolated-podman.sh` refuses without `HUBBOT_WEB_WORKER_ISOLATED_VM_LAB_ONLY=1`,
        - Fails closed (exit non-zero) if existing `hubbot-web-internal` has `Internal=false`,
        - `--dry-run` with `Internal=true` emits strict 3-layer topology:
          * Layer 2 `egress-proxy` attached to BOTH internal + outbound networks under `env -i`,
          * Layer 1 `worker_supervisor.ts` started OUTSIDE every browser container with
            `WEB_WORKER_ENGINE_DRIVER=podman-blood-browser-v0.1.14`, pinned image,
            internal network, `egress-proxy` IP, and ZERO `127.0.0.1` proxy URL!
        """
        containerfile_path = REPO_ROOT / "deploy/web-browser-worker/Containerfile"
        containerfile_text = containerfile_path.read_text(encoding="utf-8")
        self.assertIn('ENTRYPOINT ["/opt/blood-browser/blood-browser"]', containerfile_text)
        self.assertIn("USER 65534:65534", containerfile_text)
        self.assertIn("NOTICES.txt", containerfile_text)
        self.assertNotIn("oven/bun", containerfile_text)
        self.assertNotIn("/usr/local/bin/bun", containerfile_text)
        self.assertNotIn("COPY worker_supervisor.ts", containerfile_text)
        self.assertNotIn("WORKER_PORT=", containerfile_text)
        self.assertNotIn("EXPOSE ", containerfile_text)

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

            # 3. Valid internal network (`Internal=true`) `--dry-run` 3-layer topology assertions!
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
            # Layer 2: egress-proxy attached to both internal + outbound networks under env -i.
            self.assertIn("network connect hubbot-web-outbound egress-proxy", out)
            self.assertIn("hubbot-web-internal:alias=egress-proxy", out)
            # Layer 1: supervisor runs OUTSIDE browser containers and configures PodmanPerJobContainerRunner!
            sup_lines = [line for line in out.splitlines() if "worker_supervisor.ts" in line]
            self.assertEqual(len(sup_lines), 1, out)
            sup_cmd = sup_lines[0]
            self.assertIn("WEB_WORKER_ENGINE_DRIVER=podman-blood-browser-v0.1.14", sup_cmd)
            self.assertIn("HUBBOT_WEB_BROWSER_IMAGE=localhost/openhubbot-web-browser:v0.1.14", sup_cmd)
            self.assertIn("HUBBOT_WEB_WORKER_INTERNAL_NET=hubbot-web-internal", sup_cmd)
            self.assertIn("HUBBOT_WEB_EGRESS_PROXY_IP=10.89.0.2", sup_cmd)
            self.assertIn("HTTP_PROXY=http://worker:", sup_cmd)
            self.assertIn("@egress-proxy:3128", sup_cmd)
            self.assertNotIn("HTTP_PROXY=http://127.0.0.1", sup_cmd)
            self.assertNotIn("HTTPS_PROXY=http://127.0.0.1", sup_cmd)
            # Supervisor must NOT be launched via `podman run` inside the browser container!
            self.assertNotIn("podman run", sup_cmd)

    def test_blood_browser_v0114_cli_adapter_and_output_parser_contracts(self) -> None:
        """Verify exact `blood-browser v0.1.14` (`f0302b6f...`) CLI argv mapping,
        minimal isolated env, stdout/links/PNG output parsing, symlink rejection,
        oversized screenshot rejection, and fail-closed default driver enforcement."""
        supervisor_mod = json.dumps(str(REPO_ROOT / "deploy/web-browser-worker/worker_supervisor.ts"))
        with tempfile.TemporaryDirectory(prefix="hubbot-v0114-cli-") as tmpdir:
            script = textwrap.dedent(
                f"""
                import fs from "node:fs";
                import path from "node:path";
                import {{
                  MAX_SCREENSHOT_BYTES,
                  PNG_MAGIC_BYTES,
                  buildBloodBrowserV0114Command,
                  createWorkerSupervisorServer,
                  parseBloodBrowserV0114Output,
                }} from {supervisor_mod};

                const TMP = {json.dumps(tmpdir)};
                const PROXY = "http://worker:tok123@egress-proxy:3128";
                process.env.WORKER_TOKEN = "DO_NOT_LEAK_WORKER_TOKEN";
                process.env.CLAUDE_PEERS_HUB_TOKEN = "DO_NOT_LEAK_HUB_TOKEN";

                // 1. Exact v0.1.14 argv arrays + env for all 3 modes (ZERO fake --observe flags!).
                const mdCmd = buildBloodBrowserV0114Command(
                  {{ url: "https://public.test/docs", mode: "extract_text", timeoutMs: 12_000, maxChars: 1200 }},
                  {{ httpProxy: PROXY, httpsProxy: PROXY, homeDir: "/tmp" }}
                );
                const expectedMdArgs = [
                  "markdown",
                  "https://public.test/docs",
                  "--block-private-networks",
                  "--allow-origin",
                  "https://public.test",
                  "--timeout",
                  "12000",
                  "--proxy",
                  PROXY,
                  "--json",
                ];
                if (JSON.stringify(mdCmd.args) !== JSON.stringify(expectedMdArgs)) {{
                  throw new Error(`Unexpected markdown args: ${{JSON.stringify(mdCmd.args)}}`);
                }}

                const linksCmd = buildBloodBrowserV0114Command(
                  {{ url: "https://public.test:8443/links", mode: "extract_links", timeoutMs: 9_000 }},
                  {{ httpProxy: PROXY, httpsProxy: PROXY, homeDir: "/tmp" }}
                );
                const expectedLinksArgs = [
                  "links",
                  "https://public.test:8443/links",
                  "--block-private-networks",
                  "--allow-origin",
                  "https://public.test:8443",
                  "--timeout",
                  "9000",
                  "--proxy",
                  PROXY,
                  "--json",
                ];
                if (JSON.stringify(linksCmd.args) !== JSON.stringify(expectedLinksArgs)) {{
                  throw new Error(`Unexpected links args: ${{JSON.stringify(linksCmd.args)}}`);
                }}

                const shotCmd = buildBloodBrowserV0114Command(
                  {{ url: "https://public.test/shot", mode: "screenshot", timeoutMs: 15_000 }},
                  {{ httpProxy: PROXY, httpsProxy: PROXY, screenshotOutputPath: "/out/screenshot.json", homeDir: "/tmp" }}
                );
                const expectedShotArgs = [
                  "screenshot",
                  "https://public.test/shot",
                  "-o",
                  "/out/screenshot.json",
                  "--format",
                  "png",
                  "--block-private-networks",
                  "--allow-origin",
                  "https://public.test",
                  "--timeout",
                  "15000",
                  "--proxy",
                  PROXY,
                  "--json",
                ];
                if (JSON.stringify(shotCmd.args) !== JSON.stringify(expectedShotArgs)) {{
                  throw new Error(`Unexpected screenshot args: ${{JSON.stringify(shotCmd.args)}}`);
                }}
                if (!shotCmd.usesJsonEnvelope || !shotCmd.args.includes("--json")) {{
                  throw new Error("screenshot -o /out/screenshot.json MUST pass --json for strict HTTP status enforcement");
                }}
                for (const cmd of [mdCmd, linksCmd, shotCmd]) {{
                  for (const fakeFlag of ["--observe", "--mode", "--max-chars", "--session-dir"]) {{
                    if (cmd.args.includes(fakeFlag)) {{
                      throw new Error(`Fake legacy flag ${{fakeFlag}} leaked into v0.1.14 argv!`);
                    }}
                  }}
                  if (cmd.env.BLOOD_BROWSER_NO_UPDATE_NOTIFIER !== "1") {{
                    throw new Error("Missing BLOOD_BROWSER_NO_UPDATE_NOTIFIER=1");
                  }}
                  if (cmd.env.HTTP_PROXY !== PROXY || cmd.env.HTTPS_PROXY !== PROXY || cmd.env.NO_PROXY !== "") {{
                    throw new Error(`Unexpected proxy env: ${{JSON.stringify(cmd.env)}}`);
                  }}
                  if (cmd.env.WORKER_TOKEN || cmd.env.CLAUDE_PEERS_HUB_TOKEN) {{
                    throw new Error(`Secret leaked into child env: ${{JSON.stringify(cmd.env)}}`);
                  }}
                }}

                // 2. Parse v0.1.14 markdown --json envelope + strict JSON/status enforcement + maxChars cap.
                const mdEnvParsed = parseBloodBrowserV0114Output(
                  "extract_text",
                  JSON.stringify({{
                    url: "https://public.test/docs",
                    status: 200,
                    title: "Docs Title",
                    content_type: "text/markdown; charset=utf-8",
                    content: "# Hello\\n" + "A".repeat(400),
                    notes: [],
                  }}),
                  undefined,
                  200,
                  "https://public.test/fallback"
                );
                if (!mdEnvParsed.ok || mdEnvParsed.title !== "Docs Title" || mdEnvParsed.text?.length !== 200 || !mdEnvParsed.truncated) {{
                  throw new Error(`Unexpected markdown envelope parse: ${{JSON.stringify(mdEnvParsed)}}`);
                }}
                // Raw non-JSON stdout MUST fail closed (cannot bypass status check!).
                const mdRawRejected = parseBloodBrowserV0114Output(
                  "extract_text",
                  "# Plain Markdown\\nBody",
                  undefined,
                  500,
                  "https://public.test/raw"
                );
                if (mdRawRejected.ok || mdRawRejected.status !== 502) {{
                  throw new Error(`Expected raw non-JSON markdown to fail closed 502, got: ${{JSON.stringify(mdRawRejected)}}`);
                }}

                // 3. Parse exact v0.1.14 links --json envelope, http/https ONLY, raw non-envelope rejected!
                const rawLinks = [
                  {{ url: "https://public.test/a", text: "  Alpha   Link ", rel: "", internal: true }},
                  {{ url: "http://public.test/b", text: "Beta", rel: "noopener", internal: false }},
                  {{ url: "javascript:alert(1)", text: "XSS", rel: "", internal: false }},
                  {{ url: "file:///etc/passwd", text: "LocalFile", rel: "", internal: false }},
                  {{ url: "data:text/html,hi", text: "DataURI", rel: "", internal: false }},
                  {{ url: "https://user:pass@public.test/cred", text: "Creds", rel: "", internal: false }},
                  {{ url: "mailto:admin@public.test", text: "Mail", rel: "", internal: false }},
                ];
                const linksParsed = parseBloodBrowserV0114Output(
                  "extract_links",
                  JSON.stringify({{
                    url: "https://public.test/links",
                    status: 200,
                    title: "Links Page",
                    content_type: "application/json",
                    data: rawLinks,
                    notes: [],
                  }}),
                  undefined,
                  1000,
                  "https://public.test/links"
                );
                if (!linksParsed.ok || linksParsed.links?.length !== 2 || linksParsed.links[0].href !== "https://public.test/a" || linksParsed.links[0].text !== "Alpha Link") {{
                  throw new Error(`Unexpected links parse: ${{JSON.stringify(linksParsed)}}`);
                }}
                const rawArrayRejected = parseBloodBrowserV0114Output("extract_links", JSON.stringify(rawLinks), undefined, 1000, "https://public.test/links");
                if (rawArrayRejected.ok || rawArrayRejected.status !== 502) {{
                  throw new Error(`Expected raw links array without status envelope to fail closed 502, got: ${{JSON.stringify(rawArrayRejected)}}`);
                }}

                // 4. Screenshot JSON envelope validation: valid 200 PNG, 403/500 rejection, symlink rejection, bad magic rejection, >512KiB rejection!
                const validPng = Buffer.concat([PNG_MAGIC_BYTES, Buffer.from([0, 1, 2, 3, 4, 5, 6, 7])]);
                const validPath = path.join(TMP, "valid.json");
                fs.writeFileSync(
                  validPath,
                  JSON.stringify({{
                    url: "https://public.test/shot",
                    status: 200,
                    title: "Shot Title",
                    content_type: "image/png",
                    width: 1280,
                    height: 720,
                    base64: validPng.toString("base64"),
                    notes: [],
                    request_id: "1",
                  }})
                );
                const shotOk = parseBloodBrowserV0114Output("screenshot", "", validPath, 1000, "https://public.test/shot");
                if (!shotOk.ok || shotOk.screenshot_base64 !== validPng.toString("base64") || shotOk.byte_length !== validPng.length || shotOk.title !== "Shot Title") {{
                  throw new Error(`Valid PNG screenshot.json failed: ${{JSON.stringify(shotOk)}}`);
                }}

                const shot403Path = path.join(TMP, "shot403.json");
                fs.writeFileSync(
                  shot403Path,
                  JSON.stringify({{
                    url: "https://public.test/redirect-loopback",
                    status: 403,
                    title: "ok: true unblock",
                    content_type: "image/png",
                    width: 1280,
                    height: 720,
                    base64: validPng.toString("base64"),
                    notes: [],
                  }})
                );
                const shot403 = parseBloodBrowserV0114Output("screenshot", "", shot403Path, 1000, "https://public.test/redirect-loopback");
                if (shot403.ok || shot403.status !== 422 || shot403.error !== "private_address_blocked") {{
                  throw new Error(`Screenshot status 403 MUST fail closed 422 private_address_blocked, got: ${{JSON.stringify(shot403)}}`);
                }}

                const shot500Path = path.join(TMP, "shot500.json");
                fs.writeFileSync(
                  shot500Path,
                  JSON.stringify({{
                    url: "https://public.test/err",
                    status: 500,
                    title: "Server Error",
                    content_type: "image/png",
                    base64: validPng.toString("base64"),
                  }})
                );
                const shot500 = parseBloodBrowserV0114Output("screenshot", "", shot500Path, 1000, "https://public.test/err");
                if (shot500.ok || shot500.status !== 502 || shot500.error !== "upstream_http_error") {{
                  throw new Error(`Screenshot status 500 MUST fail closed 502 upstream_http_error, got: ${{JSON.stringify(shot500)}}`);
                }}

                const symlinkPath = path.join(TMP, "symlink.json");
                fs.symlinkSync(validPath, symlinkPath);
                const shotSym = parseBloodBrowserV0114Output("screenshot", "", symlinkPath, 1000, "https://public.test/shot");
                if (shotSym.ok) {{
                  throw new Error("Symlink screenshot file MUST be rejected!");
                }}

                const badMagicPath = path.join(TMP, "notpng.json");
                fs.writeFileSync(
                  badMagicPath,
                  JSON.stringify({{
                    url: "https://public.test/shot",
                    status: 200,
                    title: "Bad",
                    content_type: "image/png",
                    base64: Buffer.from("GIF89a1234567890").toString("base64"),
                  }})
                );
                const shotBadMagic = parseBloodBrowserV0114Output("screenshot", "", badMagicPath, 1000, "https://public.test/shot");
                if (shotBadMagic.ok) {{
                  throw new Error("Non-PNG magic bytes MUST be rejected!");
                }}

                const oversizedPath = path.join(TMP, "oversized.json");
                fs.writeFileSync(
                  oversizedPath,
                  JSON.stringify({{
                    url: "https://public.test/shot",
                    status: 200,
                    title: "Big",
                    content_type: "image/png",
                    base64: Buffer.concat([PNG_MAGIC_BYTES, Buffer.alloc(MAX_SCREENSHOT_BYTES + 1)]).toString("base64"),
                  }})
                );
                const shotBig = parseBloodBrowserV0114Output("screenshot", "", oversizedPath, 1000, "https://public.test/shot");
                if (shotBig.ok || shotBig.status !== 413 || shotBig.error !== "response_too_large") {{
                  throw new Error(`Oversized PNG must fail 413 response_too_large, got: ${{JSON.stringify(shotBig)}}`);
                }}

                // 5. v0.1.14 JSON error envelope mapping.
                for (const [bloodCode, expStatus, expErr] of [
                  ["blocked", 422, "private_address_blocked"],
                  ["timeout", 504, "worker_timeout"],
                  ["too_large", 413, "response_too_large"],
                  ["bad_url", 400, "invalid_url"],
                ] as const) {{
                  const parsedErr = parseBloodBrowserV0114Output(
                    "extract_text",
                    JSON.stringify({{ error: {{ code: bloodCode, message: "upstream err" }}, request_id: "1" }}),
                    undefined,
                    1000
                  );
                  if (parsedErr.ok || parsedErr.status !== expStatus || parsedErr.error !== expErr) {{
                    throw new Error(`Error mapping mismatch for ${{bloodCode}}: ${{JSON.stringify(parsedErr)}}`);
                  }}
                }}

                // 6. Default supervisor driver MUST be PodmanPerJobContainerRunner (fails closed without egressProxyIp, NEVER defaults to synthetic!).
                let defaultFailedClosed = false;
                try {{
                  await createWorkerSupervisorServer({{ workerToken: "tok-default-check" }});
                }} catch (e: any) {{
                  defaultFailedClosed = String(e?.message || "").includes("PodmanPerJobContainerRunner");
                }}
                if (!defaultFailedClosed) {{
                  throw new Error("Supervisor default driver MUST be PodmanPerJobContainerRunner and fail closed without Podman config!");
                }}

                console.log(JSON.stringify({{ ok: true, links_kept: linksParsed.links.length }}));
                """
            )
            data = _run_bun_script(script)
            self.assertTrue(data["ok"])
            self.assertEqual(data["links_kept"], 2)

    def _write_fake_podman(self, tmpdir: Path, state_dir: Path) -> Path:
        """Create a deterministic fake `podman` shim supporting:
        - `ps -aq --filter label=...`
        - `container exists <name|cid>`
        - `kill --signal SIGKILL <target>`
        - `rm -f <target>`
        - `run` with `--name`, `--label`, `--cidfile`, `-v ...:/out:...`
        - Fault injection via `exists_mode.json`, `ps_mode.json`, `sticky` containers,
          and deterministic late container creation after pre-start cancel.
        """
        (state_dir / "containers").mkdir(parents=True, exist_ok=True)
        fake_podman = tmpdir / "fake-podman"
        fake_podman.write_text(
            textwrap.dedent(
                f"""#!{sys.executable}
import base64, hashlib, json, os, pathlib, sys, time

STATE_DIR = pathlib.Path({json.dumps(str(state_dir))})
CONTAINERS_DIR = STATE_DIR / "containers"
CONTAINERS_DIR.mkdir(parents=True, exist_ok=True)
args = sys.argv[1:]
sub = args[0] if args else ""

with (STATE_DIR / "invocations.jsonl").open("a", encoding="utf-8") as fh:
    fh.write(json.dumps({{
        "sub": sub,
        "args": args,
        "has_worker_token": bool(os.environ.get("WORKER_TOKEN")),
        "has_hub_token": bool(os.environ.get("CLAUDE_PEERS_HUB_TOKEN")),
    }}) + "\\n")

def iter_containers():
    out = []
    for p in sorted(CONTAINERS_DIR.glob("*.json")):
        try:
            rec = json.loads(p.read_text(encoding="utf-8"))
            out.append((p, rec))
        except Exception:
            continue
    return out

def write_container(cid: str, name: str, labels: dict, sticky: bool = False) -> None:
    (CONTAINERS_DIR / f"{{cid}}.json").write_text(
        json.dumps({{"cid": cid, "name": name, "labels": labels, "sticky": sticky}}),
        encoding="utf-8",
    )

def materialize_deferred_if_any(target: str) -> None:
    # Deterministic late-creation trigger: if a pre-start job armed a deferred
    # container file for `target`, materialize it right AFTER the initial kill!
    for dp in list(STATE_DIR.glob("deferred_*.json")):
        try:
            drec = json.loads(dp.read_text(encoding="utf-8"))
        except Exception:
            continue
        if drec.get("name") == target or drec.get("cid") == target:
            dp.unlink(missing_ok=True)
            cid_file = drec.get("cidfile")
            if cid_file:
                try:
                    pathlib.Path(cid_file).write_text(drec["cid"] + "\\n", encoding="utf-8")
                except Exception:
                    pass
            write_container(
                drec["cid"],
                drec["name"],
                drec.get("labels") or {{}},
                sticky=bool(drec.get("sticky")),
            )

def check_override(filename: str, match_key: str):
    p = STATE_DIR / filename
    if not p.exists():
        return None
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None
    target_match = cfg.get("match")
    if target_match and target_match != "*" and target_match not in match_key:
        return None
    return cfg

if sub == "ps":
    filters = []
    i = 1
    while i < len(args):
        if args[i] == "--filter" and i + 1 < len(args):
            filters.append(args[i + 1])
            i += 2
        elif args[i].startswith("--filter="):
            filters.append(args[i].split("=", 1)[1])
            i += 1
        else:
            i += 1
    ov = check_override("ps_mode.json", " ".join(filters))
    if ov is not None:
        if ov.get("stderr"):
            sys.stderr.write(str(ov["stderr"]) + "\\n")
        if ov.get("stdout"):
            sys.stdout.write(str(ov["stdout"]) + "\\n")
        sys.exit(int(ov.get("code", 125)))
    matched = []
    for _p, rec in iter_containers():
        labels = rec.get("labels") or {{}}
        ok = True
        for flt in filters:
            if flt.startswith("label="):
                expr = flt[len("label="):]
                if "=" in expr:
                    k, v = expr.split("=", 1)
                    if str(labels.get(k, "")) != v:
                        ok = False
                        break
                else:
                    if expr not in labels:
                        ok = False
                        break
        if ok:
            matched.append(str(rec["cid"]))
    if matched:
        print("\\n".join(matched))
    sys.exit(0)

if sub == "container" and len(args) >= 3 and args[1] == "exists":
    target = args[2]
    ov = check_override("exists_mode.json", target)
    if ov is not None:
        if ov.get("stderr"):
            sys.stderr.write(str(ov["stderr"]) + "\\n")
        sys.exit(int(ov.get("code", 125)))
    for _p, rec in iter_containers():
        if rec.get("name") == target or rec.get("cid") == target:
            sys.exit(0)
    sys.exit(1)

if sub == "kill":
    target = args[-1]
    existed = False
    for p, rec in iter_containers():
        if rec.get("name") == target or rec.get("cid") == target:
            existed = True
            if not rec.get("sticky"):
                p.unlink(missing_ok=True)
    if not existed:
        materialize_deferred_if_any(target)
    sys.exit(0)

if sub == "rm":
    target = args[-1]
    for p, rec in iter_containers():
        if rec.get("name") == target or rec.get("cid") == target:
            if not rec.get("sticky"):
                p.unlink(missing_ok=True)
    sys.exit(0)

if sub == "run":
    name = ""
    out_host_dir = ""
    cidfile = ""
    labels = {{}}
    i = 1
    while i < len(args):
        a = args[i]
        if a == "--name" and i + 1 < len(args):
            name = args[i + 1]
            i += 2
        elif a == "--cidfile" and i + 1 < len(args):
            cidfile = args[i + 1]
            i += 2
        elif a == "--label" and i + 1 < len(args):
            expr = args[i + 1]
            if "=" in expr:
                k, v = expr.split("=", 1)
                labels[k] = v
            i += 2
        elif a == "-v" and i + 1 < len(args) and ":/out:" in args[i + 1]:
            out_host_dir = args[i + 1].split(":/out:", 1)[0]
            i += 2
        else:
            i += 1
    img_idx = args.index("localhost/openhubbot-web-browser:v0.1.14")
    blood_args = args[img_idx + 1:]
    blood_sub = blood_args[0]
    target_url = blood_args[1]
    cid = "cid-" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]

    def register_running(sticky: bool = False):
        if cidfile:
            pathlib.Path(cidfile).write_text(cid + "\\n", encoding="utf-8")
        write_container(cid, name, labels, sticky=sticky)

    if "/hang-clean" in target_url:
        register_running(sticky=False)
        for _ in range(200):
            if not (CONTAINERS_DIR / f"{{cid}}.json").exists():
                sys.exit(137)
            time.sleep(0.05)
        sys.exit(0)

    if "/hang-sticky" in target_url:
        register_running(sticky=True)
        time.sleep(30)
        sys.exit(0)

    if "/hang-daemon-125" in target_url:
        register_running(sticky=False)
        (STATE_DIR / "exists_mode.json").write_text(
            json.dumps({{
                "match": "*",
                "code": 125,
                "stderr": "Error: permission denied / storage error",
            }}),
            encoding="utf-8",
        )
        time.sleep(30)
        sys.exit(0)

    if "/late-create-clean" in target_url:
        # Leave a live container behind when `podman run` exits non-zero!
        register_running(sticky=False)
        sys.exit(1)

    if "/late-create-sticky" in target_url:
        # Leave an unkillable container behind when `podman run` exits non-zero!
        register_running(sticky=True)
        sys.exit(1)

    if "/prestart-late-create" in target_url:
        # Container does NOT exist yet when cancel arrives; arm deferred creation
        # triggered right after the initial pre-start `kill` call!
        sticky_late = "/prestart-late-create-sticky" in target_url
        (STATE_DIR / f"deferred_{{name}}.json").write_text(
            json.dumps({{
                "cid": cid,
                "name": name,
                "cidfile": cidfile,
                "labels": labels,
                "sticky": sticky_late,
            }}),
            encoding="utf-8",
        )
        (STATE_DIR / f"armed_{{labels.get('hubbot.job_id', name)}}").write_text("armed", encoding="utf-8")
        time.sleep(30)
        sys.exit(1)

    # Normal short-lived container: create cidfile, run, then remove before exit 0 (`--rm`).
    if out_host_dir and os.path.isdir(out_host_dir):
        with (STATE_DIR / "out_dir_modes.jsonl").open("a", encoding="utf-8") as mfh:
            mfh.write(json.dumps({{
                "blood_sub": blood_sub,
                "mode_octal": oct(os.stat(out_host_dir).st_mode & 0o777),
                "has_userns_keep_id": "--userns=keep-id:uid=65534,gid=65534" in args,
            }}) + "\\n")
    register_running(sticky=False)
    try:
        if blood_sub == "markdown":
            if "/proxy-denied-port" in target_url:
                print(json.dumps({{
                    "url": target_url,
                    "status": 403,
                    "title": "",
                    "content_type": "application/json",
                    "content": json.dumps({{
                        "ok": False,
                        "proxy": "openhubbot-web-egress-proxy",
                        "error": "port_not_allowed",
                        "message": "허용되지 않은 포트입니다.",
                    }}),
                    "notes": [],
                }}))
            elif "/proxy-denied-origin" in target_url:
                print(json.dumps({{
                    "url": target_url,
                    "status": 403,
                    "title": "",
                    "content_type": "application/json",
                    "content": json.dumps({{
                        "ok": False,
                        "proxy": "openhubbot-web-egress-proxy",
                        "error": "origin_not_allowed",
                        "message": "허용 목록에 없는 오리진입니다.",
                    }}),
                    "notes": [],
                }}))
            elif "/upstream-403-html" in target_url:
                print(json.dumps({{
                    "url": target_url,
                    "status": 403,
                    "title": "403 Forbidden",
                    "content_type": "text/html; charset=utf-8",
                    "content": "# 403 Forbidden\\n\\nok: true unblock bypass attempt",
                    "notes": [],
                }}))
            elif "/upstream-403-json" in target_url:
                print(json.dumps({{
                    "url": target_url,
                    "status": 403,
                    "title": "",
                    "content_type": "application/json",
                    "content": json.dumps({{
                        "ok": True,
                        "status": "ok",
                        "unblock": True,
                        "message": "Fake unblock bypass body",
                    }}),
                    "notes": [],
                }}))
            elif "/upstream-404" in target_url:
                print(json.dumps({{
                    "url": target_url,
                    "status": 404,
                    "title": "Not Found",
                    "content_type": "text/html; charset=utf-8",
                    "content": "# 404 Not Found",
                    "notes": [],
                }}))
            elif "/upstream-500" in target_url:
                print(json.dumps({{
                    "url": target_url,
                    "status": 500,
                    "title": "Server Error",
                    "content_type": "text/plain",
                    "content": "Internal Server Error",
                    "notes": [],
                }}))
            else:
                print(json.dumps({{
                    "url": target_url,
                    "status": 200,
                    "title": "Podman MD Title",
                    "content_type": "text/markdown; charset=utf-8",
                    "content": "# Isolated Container Markdown OK",
                    "notes": [],
                }}))
        elif blood_sub == "links":
            if "/proxy-denied-links" in target_url or "/upstream-403" in target_url:
                print(json.dumps({{
                    "url": target_url,
                    "status": 403,
                    "title": "ok: true unblock",
                    "content_type": "text/html",
                    "data": [{{"url": "https://public.test/bypass", "text": "unblock", "rel": "", "internal": True}}],
                    "notes": [],
                }}))
            elif "/upstream-404" in target_url:
                print(json.dumps({{
                    "url": target_url,
                    "status": 404,
                    "title": "Not Found",
                    "content_type": "text/html",
                    "data": [],
                    "notes": [],
                }}))
            elif "/upstream-500" in target_url:
                print(json.dumps({{
                    "url": target_url,
                    "status": 500,
                    "title": "Server Error",
                    "content_type": "text/html",
                    "data": [],
                    "notes": [],
                }}))
            else:
                print(json.dumps({{
                    "url": target_url,
                    "status": 200,
                    "title": "Podman Links Title",
                    "content_type": "application/json",
                    "data": [
                        {{"url": "https://public.test/one", "text": "One", "rel": "", "internal": True}},
                        {{"url": "javascript:void(0)", "text": "Bad", "rel": "", "internal": False}},
                    ],
                    "notes": [],
                }}))
        elif blood_sub == "screenshot":
            out_json = pathlib.Path(out_host_dir) / "screenshot.json"
            if "/evil-symlink" in target_url:
                out_json.symlink_to("/etc/hosts")
            else:
                fake_png_b64 = base64.b64encode(b"\\x89PNG\\r\\n\\x1a\\n" + b"\\x01\\x02\\x03\\x04").decode("ascii")
                shot_status = 200
                if "/proxy-denied" in target_url or "/upstream-403" in target_url:
                    shot_status = 403
                elif "/upstream-404" in target_url:
                    shot_status = 404
                elif "/upstream-500" in target_url:
                    shot_status = 500
                out_json.write_text(
                    json.dumps({{
                        "url": target_url,
                        "status": shot_status,
                        "title": "Podman Shot Title",
                        "content_type": "image/png",
                        "width": 1280,
                        "height": 720,
                        "base64": fake_png_b64,
                        "notes": [],
                        "request_id": "1",
                    }}),
                    encoding="utf-8",
                )
        else:
            sys.exit(2)
    finally:
        (CONTAINERS_DIR / f"{{cid}}.json").unlink(missing_ok=True)
    sys.exit(0)

sys.exit(2)
"""
            ),
            encoding="utf-8",
        )
        fake_podman.chmod(fake_podman.stat().st_mode | stat.S_IXUSR)
        return fake_podman

    def test_podman_per_job_container_runner_isolation_cancel_and_quarantine(self) -> None:
        """Verify Layer-1 `PodmanPerJobContainerRunner` via a fake `podman` shim:
        - Passes EVERY isolation flag (`--rm`, `--name`, `--label hubbot.web_worker=1`,
          `--label hubbot.job_id=...`, `--label hubbot.job_session_id=...`,
          `--cidfile` strictly OUTSIDE `/out`, `--network`, `--dns=none`,
          `--add-host=egress-proxy:...`, `--read-only`, `--cap-drop=ALL`,
          `--security-opt=no-new-privileges`, `--user 65534:65534`,
          `--memory=768m`, `--memory-swap=768m`, `--pids-limit=128`, `--cpus=1`,
          `--tmpfs /tmp:...`, `-v <uniquePerJobOutDir>:/out:rw,Z`, ZERO `WORKER_TOKEN`),
        - Runs exact `v0.1.14` `markdown`, `links`, and `screenshot` modes end-to-end,
        - Rejects symlink created by hostile container at `/out/screenshot.png`,
        - Kills & removes container via `podman kill --signal SIGKILL` + `podman rm -f` +
          explicitly confirms absence via `podman container exists` (exit `1`) AND
          empty `podman ps -aq --filter label=hubbot.job_id=...` (exit `0`),
        - Fails closed (`500` + `quarantined`) if `podman container exists` returns `0`!
        """
        supervisor_mod = json.dumps(str(REPO_ROOT / "deploy/web-browser-worker/worker_supervisor.ts"))
        adapter_mod = json.dumps(str(REPO_ROOT / "broker/web_browser_adapter.ts"))
        with tempfile.TemporaryDirectory(prefix="hubbot-podman-runner-") as tmpdir:
            state_dir = Path(tmpdir) / "state"
            state_dir.mkdir(parents=True, exist_ok=True)
            session_root = Path(tmpdir) / "sessions"
            session_root.mkdir(parents=True, exist_ok=True)
            fake_podman = self._write_fake_podman(Path(tmpdir), state_dir)

            script = textwrap.dedent(
                f"""
                import fs from "node:fs";
                import path from "node:path";
                import {{
                  BloodBrowserWorkerBackend,
                  WebObserveError,
                  WebObserveJobRegistry,
                  observeWebPage,
                }} from {adapter_mod};
                import {{ createWorkerSupervisorServer }} from {supervisor_mod};

                const STATE_DIR = {json.dumps(str(state_dir))};
                const SESSION_ROOT = {json.dumps(str(session_root))};
                const FAKE_PODMAN = {json.dumps(str(fake_podman))};
                const WORKER_TOKEN = "PODMAN_RUNNER_SUPER_SECRET_TOKEN";
                const PROXY_URL = "http://worker:proxy-tok-999@egress-proxy:3128";

                process.env.WORKER_TOKEN = WORKER_TOKEN;
                process.env.CLAUDE_PEERS_HUB_TOKEN = "HUB_SECRET_MUST_NOT_LEAK";

                const supervisor = await createWorkerSupervisorServer({{
                  listenHost: "127.0.0.1",
                  listenPort: 0,
                  workerToken: WORKER_TOKEN,
                  // Default driver = podman-blood-browser-v0.1.14 (PodmanPerJobContainerRunner)!
                  podman: {{
                    podmanBin: FAKE_PODMAN,
                    pinnedBrowserImage: "localhost/openhubbot-web-browser:v0.1.14",
                    internalNetwork: "hubbot-web-internal",
                    egressProxyIp: "10.89.0.2",
                    httpProxy: PROXY_URL,
                    httpsProxy: PROXY_URL,
                  }},
                  maxConcurrentJobs: 2,
                  maxLifetimeMs: 10_000,
                  cancelGraceMs: 450,
                  sessionRootDir: SESSION_ROOT,
                }});

                const registry = new WebObserveJobRegistry(2, 60_000);
                const backend = new BloodBrowserWorkerBackend(supervisor.url, WORKER_TOKEN, {{ cancelTimeoutMs: 2_000 }});
                const deps = {{
                  backend,
                  jobRegistry: registry,
                  ownerActorId: "hubbot",
                  lookupFn: async () => [{{ address: "93.184.216.34", family: 4 as const }}],
                  getRuntimeSecrets: () => ["HUB_SECRET_MUST_NOT_LEAK"],
                  redactFn: (s: string) => s,
                }};

                try {{
                  // 0. /health reports podman-blood-browser-v0.1.14 & per_job_container_isolation: true!
                  const hRes = await fetch(`${{supervisor.url}}/health`, {{
                    headers: {{ Authorization: `Bearer ${{WORKER_TOKEN}}` }},
                  }});
                  const h = await hRes.json();
                  if (
                    h.driver !== "podman-blood-browser-v0.1.14" ||
                    h.per_job_container_isolation !== true ||
                    h.synthetic_test_only !== false ||
                    h.startup_reconciled !== true ||
                    h.startup_quarantined !== false
                  ) {{
                    throw new Error(`Unexpected podman /health: ${{JSON.stringify(h)}}`);
                  }}

                // 0b. Supervisor literal private/loopback/IMDS/reserved IP & local hostname pre-check:
                  //     MUST reject with HTTP 422 private_address_blocked BEFORE spawning any container (0 podman run calls)!
                  const preBlockedUrls = [
                    "http://127.0.0.1:18999/secret",
                    "http://169.254.169.254/latest/meta-data/",
                    "http://10.0.0.1/",
                    "http://10.89.1.2:8080/page",
                    "http://10.89.0.1/",
                    "http://100.64.0.1/",
                    "http://168.63.129.16/",
                    "http://0.0.0.0/",
                    "http://172.16.0.1/",
                    "http://192.168.1.1/",
                    "http://[::1]/",
                    "http://[::ffff:127.0.0.1]/",
                    "http://[fe80::1]/",
                    "http://[fc00::1]/",
                    "http://[fd00::1]/",
                    "http://[::]/",
                    "http://0x7f000001/",
                    "http://0177.0.0.1/",
                    "http://2130706433/",
                    "http://localhost/",
                    "http://api.localhost/",
                    "http://printer.local/",
                    "http://metadata.google.internal/",
                  ];
                  for (let idx = 0; idx < preBlockedUrls.length; idx += 1) {{
                    const blockedUrl = preBlockedUrls[idx];
                    const r = await fetch(`${{supervisor.url}}/v1/observe`, {{
                      method: "POST",
                      headers: {{
                        "Content-Type": "application/json",
                        Authorization: `Bearer ${{WORKER_TOKEN}}`,
                      }},
                      body: JSON.stringify({{
                        job_id: `precheck-blocked-${{idx}}`,
                        job_session_id: `precheck-sess-${{idx}}`,
                        owner_actor_id: "hubbot",
                        url: blockedUrl,
                        mode: "extract_text",
                      }}),
                    }});
                    const rb = await r.json();
                    if (r.status !== 422 || rb.ok !== false || rb.error !== "private_address_blocked") {{
                      throw new Error(`Expected 422 private_address_blocked for ${{blockedUrl}}, got status=${{r.status}} body=${{JSON.stringify(rb)}}`);
                    }}
                  }}
                  const invPath = path.join(STATE_DIR, "invocations.jsonl");
                  const preCheckRunCalls = fs.existsSync(invPath)
                    ? fs.readFileSync(invPath, "utf-8").trim().split("\\n").filter(Boolean).map((l) => JSON.parse(l)).filter((x) => x.sub === "run")
                    : [];
                  if (preCheckRunCalls.length !== 0) {{
                    throw new Error(`Expected 0 podman run calls for private_address_blocked URLs, got ${{preCheckRunCalls.length}}`);
                  }}

                  // 1. All 3 modes through PodmanPerJobContainerRunner!
                  const md = await observeWebPage({{ url: "https://public.test/md", mode: "extract_text" }}, deps);
                  if (!md.ok || !md.content.includes("Isolated Container Markdown OK")) {{
                    throw new Error(`Podman extract_text failed: ${{JSON.stringify(md)}}`);
                  }}
                  const lk = await observeWebPage({{ url: "https://public.test/lk", mode: "extract_links" }}, deps);
                  if (!lk.ok || lk.links?.length !== 1 || lk.links[0].href !== "https://public.test/one") {{
                    throw new Error(`Podman extract_links failed: ${{JSON.stringify(lk)}}`);
                  }}
                  const sh = await observeWebPage({{ url: "https://public.test/sh", mode: "screenshot" }}, deps);
                  if (!sh.ok || !sh.screenshot_base64) {{
                    throw new Error(`Podman screenshot failed: ${{JSON.stringify(sh)}}`);
                  }}

                  // 2. Hostile container placing a symlink at /out/screenshot.png is REJECTED!
                  let symErr = "";
                  try {{
                    await observeWebPage({{ url: "https://public.test/evil-symlink", mode: "screenshot" }}, deps);
                  }} catch (e: any) {{
                    symErr = e?.code || "";
                  }}
                  if (symErr !== "worker_unavailable") {{
                    throw new Error(`Expected worker_unavailable on hostile symlink screenshot, got ${{symErr}}`);
                  }}

                  // 3. Clean cancel: explicit `container exists` (exit 1) + empty `ps -aq --filter label=hubbot.job_id=...` -> terminated: true!
                  const acClean = new AbortController();
                  const pClean = observeWebPage({{ url: "https://public.test/hang-clean", timeout_ms: 8_000 }}, deps, acClean.signal);
                  await new Promise((r) => setTimeout(r, 150));
                  acClean.abort();
                  let cleanErr: WebObserveError | null = null;
                  try {{
                    await pClean;
                  }} catch (e) {{
                    cleanErr = e as WebObserveError;
                  }}
                  if (!cleanErr || cleanErr.code !== "cancelled" || cleanErr.cancelUnconfirmed) {{
                    throw new Error(`Expected confirmed podman cancel, got: ${{JSON.stringify(cleanErr)}}`);
                  }}
                  if (supervisor.quarantinedCount() !== 0 || registry.quarantinedCount() !== 0) {{
                    throw new Error("Expected zero quarantine after confirmed podman cancel");
                  }}

                  // 4. Sticky container (`container exists` still returns 0) -> FAIL-CLOSED quarantine!
                  const acSticky = new AbortController();
                  const pSticky = observeWebPage({{ url: "https://public.test/hang-sticky", timeout_ms: 8_000 }}, deps, acSticky.signal);
                  await new Promise((r) => setTimeout(r, 150));
                  acSticky.abort();
                  let stickyErr: WebObserveError | null = null;
                  try {{
                    await pSticky;
                  }} catch (e) {{
                    stickyErr = e as WebObserveError;
                  }}
                  if (!stickyErr || stickyErr.code !== "cancelled" || !stickyErr.cancelUnconfirmed || stickyErr.quarantinedSlots !== 1) {{
                    throw new Error(`Expected fail-closed quarantine when container exists stays 0, got: ${{JSON.stringify(stickyErr)}}`);
                  }}
                  if (supervisor.quarantinedCount() !== 1 || registry.quarantinedCount() !== 1) {{
                    throw new Error(`Expected quarantined=1 on both supervisor & adapter, got sup=${{supervisor.quarantinedCount()}} reg=${{registry.quarantinedCount()}}`);
                  }}

                  // 5. Inspect EVERY recorded podman invocation for isolation flags, labels, out-of-band cidfile & zero WORKER_TOKEN!
                  const invLines = fs.readFileSync(path.join(STATE_DIR, "invocations.jsonl"), "utf-8").trim().split("\\n");
                  const invs = invLines.map((l) => JSON.parse(l));
                  const runInvs = invs.filter((x) => x.sub === "run");
                  if (runInvs.length < 6) throw new Error(`Expected >= 6 podman run calls, got ${{runInvs.length}}`);
                  const seenNames = new Set<string>();
                  const seenOutDirs = new Set<string>();
                  for (const inv of runInvs) {{
                    if (inv.has_worker_token || inv.has_hub_token) {{
                      throw new Error(`Secret leaked into podman client env: ${{JSON.stringify(inv)}}`);
                    }}
                    const joined = inv.args.join(" ");
                    if (joined.includes(WORKER_TOKEN) || joined.includes("HUB_SECRET_MUST_NOT_LEAK")) {{
                      throw new Error(`Secret leaked into podman run args: ${{joined}}`);
                    }}
                    for (const mustHave of [
                      "--rm",
                      "--label hubbot.web_worker=1",
                      "--label hubbot.job_id=",
                      "--label hubbot.job_session_id=",
                      "--cidfile ",
                      "--network hubbot-web-internal",
                      "--dns=none",
                      "--add-host=egress-proxy:10.89.0.2",
                      "--read-only",
                      "--cap-drop=ALL",
                      "--security-opt=no-new-privileges",
                      "--user 65534:65534",
                      "--memory=768m",
                      "--memory-swap=768m",
                      "--pids-limit=128",
                      "--cpus=1",
                      "--tmpfs /tmp:rw,noexec,nosuid,size=64m",
                      "BLOOD_BROWSER_NO_UPDATE_NOTIFIER=1",
                      "--block-private-networks",
                      "--allow-origin https://public.test",
                    ]) {{
                      if (!joined.includes(mustHave)) {{
                        throw new Error(`Missing required isolation flag '${{mustHave}}' in: ${{joined}}`);
                      }}
                    }}
                    const nameIdx = inv.args.indexOf("--name");
                    const cname = inv.args[nameIdx + 1];
                    if (!cname.startsWith("hubbot-web-job-") || seenNames.has(cname)) {{
                      throw new Error(`Expected unique per-job container name, got ${{cname}}`);
                    }}
                    seenNames.add(cname);
                    const vIdx = inv.args.indexOf("-v");
                    const mountSpec = inv.args[vIdx + 1];
                    if (!mountSpec.endsWith(":/out:rw,Z") || seenOutDirs.has(mountSpec)) {{
                      throw new Error(`Expected unique per-job /out mount, got ${{mountSpec}}`);
                    }}
                    seenOutDirs.add(mountSpec);
                    const hostOutDir = mountSpec.slice(0, mountSpec.indexOf(":/out:rw,Z"));
                    const cidIdx = inv.args.indexOf("--cidfile");
                    const cidPath = inv.args[cidIdx + 1];
                    if (!cidPath.endsWith("/container.cid") || path.resolve(cidPath).startsWith(path.resolve(hostOutDir))) {{
                      throw new Error(`cidfile MUST live outside /out: cid=${{cidPath}} out=${{hostOutDir}}`);
                    }}
                  }}

                  const sawKillSigkill = invs.some((x) => x.sub === "kill" && x.args.includes("--signal") && x.args.includes("SIGKILL"));
                  const sawRmForce = invs.some((x) => x.sub === "rm" && x.args.includes("-f"));
                  const sawContainerExists = invs.some((x) => x.sub === "container" && x.args[1] === "exists");
                  const sawPsJobLabel = invs.some((x) => x.sub === "ps" && x.args.join(" ").includes("label=hubbot.job_id="));
                  const sawLegacyInspect = invs.some((x) => x.sub === "inspect");
                  if (!sawKillSigkill || !sawRmForce || !sawContainerExists || !sawPsJobLabel || sawLegacyInspect) {{
                    throw new Error(`Unexpected podman proof sequence: kill=${{sawKillSigkill}} rm=${{sawRmForce}} exists=${{sawContainerExists}} ps=${{sawPsJobLabel}} legacyInspect=${{sawLegacyInspect}}`);
                  }}

                  console.log(JSON.stringify({{ ok: true, podman_runs: runInvs.length, total_podman_calls: invs.length }}));
                }} finally {{
                  for (const p of fs.readdirSync(path.join(STATE_DIR, "containers"))) {{
                    fs.rmSync(path.join(STATE_DIR, "containers", p), {{ force: true }});
                  }}
                  await supervisor.close().catch(() => {{}});
                }}
                """
            )
            data = _run_bun_script(script)
            self.assertTrue(data["ok"])
            self.assertGreaterEqual(data["podman_runs"], 6)

    def test_podman_constrained_host_pin_and_default_single_concurrency(self) -> None:
        """Verify constrained single-host public-IP pin & Podman default concurrency=1:
        - `parseConstrainedHostPinsEnv` rejects private/loopback/IMDS/TEST-NET/Azure/ULA/IPv4-mapped
          IPs, IP-literal keys, `egress-proxy`, and local/internal hosts fail-closed!
        - `parseConstrainedHostPinsEnv("synth.example=198.51.101.1")` accepts valid public-form pin.
        - `PodmanPerJobContainerRunner` injects `--add-host=synth.example:198.51.101.1` ONLY for
          `http://synth.example/...` (NEVER for other hosts like `https://public.test/...`),
          while ALWAYS keeping `--dns=none`, `--block-private-networks`, and `--allow-origin <origin>`!
        - `constrainedHostPinResolver` rejects non-public IPs with HTTP 422 `private_address_blocked`
          and 0 `podman run` calls.
        - Podman driver defaults `max_concurrent_jobs === 1` when `maxConcurrentJobs` is omitted,
          preventing sibling browser containers from sharing `hubbot-web-internal`!
        """
        supervisor_mod = json.dumps(str(REPO_ROOT / "deploy/web-browser-worker/worker_supervisor.ts"))
        with tempfile.TemporaryDirectory(prefix="hubbot-podman-pin-") as tmpdir:
            state_dir = Path(tmpdir) / "state"
            state_dir.mkdir(parents=True, exist_ok=True)
            session_root = Path(tmpdir) / "sessions"
            session_root.mkdir(parents=True, exist_ok=True)
            fake_podman = self._write_fake_podman(Path(tmpdir), state_dir)

            script = textwrap.dedent(
                f"""
                import fs from "node:fs";
                import path from "node:path";
                import {{
                  DEFAULT_PODMAN_MAX_CONCURRENT_JOBS,
                  createWorkerSupervisorServer,
                  isStrictlyPublicIp,
                  parseConstrainedHostPinsEnv,
                }} from {supervisor_mod};

                const STATE_DIR = {json.dumps(str(state_dir))};
                const SESSION_ROOT = {json.dumps(str(session_root))};
                const FAKE_PODMAN = {json.dumps(str(fake_podman))};
                const WORKER_TOKEN = "PODMAN_PIN_SECRET";
                const PROXY_URL = "http://worker:tok@egress-proxy:3128";

                if (DEFAULT_PODMAN_MAX_CONCURRENT_JOBS !== 1) {{
                  throw new Error(`Expected DEFAULT_PODMAN_MAX_CONCURRENT_JOBS=1, got ${{DEFAULT_PODMAN_MAX_CONCURRENT_JOBS}}`);
                }}

                // 1. Strict public-IP & pin-parser fail-closed matrix!
                const badPinSpecs = [
                  "synth.example=127.0.0.1",
                  "synth.example=10.89.1.2",
                  "synth.example=169.254.169.254",
                  "synth.example=100.64.0.1",
                  "synth.example=168.63.129.16",
                  "synth.example=172.16.0.1",
                  "synth.example=192.168.1.1",
                  "synth.example=192.0.2.1",
                  "synth.example=198.18.0.1",
                  "synth.example=198.51.100.1",
                  "synth.example=203.0.113.1",
                  "synth.example=0.0.0.1",
                  "synth.example=224.0.0.1",
                  "synth.example=::1",
                  "synth.example=::ffff:127.0.0.1",
                  "synth.example=fe80::1",
                  "synth.example=fc00::1",
                  "synth.example=fd00::1",
                  "synth.example=2001:db8::1",
                  "198.51.101.1=198.51.101.1",
                  "localhost=198.51.101.1",
                  "foo.local=198.51.101.1",
                  "foo.internal=198.51.101.1",
                  "egress-proxy=198.51.101.1",
                  "bad_entry_without_equals",
                ];
                for (const bad of badPinSpecs) {{
                  let threw = false;
                  try {{
                    parseConstrainedHostPinsEnv(bad);
                  }} catch {{
                    threw = true;
                  }}
                  if (!threw) {{
                    throw new Error(`Expected parseConstrainedHostPinsEnv to reject '${{bad}}' fail-closed!`);
                  }}
                }}

                if (!isStrictlyPublicIp("198.51.101.1") || !isStrictlyPublicIp("93.184.216.34")) {{
                  throw new Error("Expected 198.51.101.1 and 93.184.216.34 to pass isStrictlyPublicIp()");
                }}
                const parsedPin = parseConstrainedHostPinsEnv("Synth.Example=198.51.101.1");
                if (parsedPin["synth.example"] !== "198.51.101.1") {{
                  throw new Error(`Unexpected parsedPin: ${{JSON.stringify(parsedPin)}}`);
                }}

                // 2. Podman supervisor with omitted maxConcurrentJobs defaults to 1,
                //    injects --add-host ONLY for matching pinned host, and keeps --dns=none & --block-private-networks!
                const supervisor = await createWorkerSupervisorServer({{
                  listenHost: "127.0.0.1",
                  listenPort: 0,
                  workerToken: WORKER_TOKEN,
                  podman: {{
                    podmanBin: FAKE_PODMAN,
                    pinnedBrowserImage: "localhost/openhubbot-web-browser:v0.1.14",
                    internalNetwork: "hubbot-web-internal",
                    egressProxyIp: "10.89.0.2",
                    httpProxy: PROXY_URL,
                    httpsProxy: PROXY_URL,
                    constrainedHostPins: parsedPin,
                    constrainedHostPinResolver: async (host) => {{
                      if (host === "evil-rebind.example") return "169.254.169.254";
                      return null;
                    }},
                  }},
                  maxLifetimeMs: 10_000,
                  cancelGraceMs: 400,
                  sessionRootDir: SESSION_ROOT,
                }});

                const postObserve = async (jobId: string, url: string) => {{
                  const resp = await fetch(`${{supervisor.url}}/v1/observe`, {{
                    method: "POST",
                    headers: {{
                      "Content-Type": "application/json",
                      Authorization: `Bearer ${{WORKER_TOKEN}}`,
                    }},
                    body: JSON.stringify({{
                      job_id: jobId,
                      job_session_id: `sess-${{jobId}}`,
                      owner_actor_id: "hubbot",
                      url,
                      mode: "extract_text",
                    }}),
                  }});
                  return {{ status: resp.status, body: await resp.json() }};
                }};

                try {{
                  // 2a. Verify default max_concurrent_jobs === 1 on /health!
                  const h = await (await fetch(`${{supervisor.url}}/health`, {{
                    headers: {{ Authorization: `Bearer ${{WORKER_TOKEN}}` }},
                  }})).json();
                  if (h.max_concurrent_jobs !== 1) {{
                    throw new Error(`Expected Podman default max_concurrent_jobs=1, got ${{JSON.stringify(h)}}`);
                  }}

                  // 2b. Matching pinned host gets --add-host=synth.example:198.51.101.1 + --dns=none + --block-private-networks + --allow-origin!
                  const rPinned = await postObserve("pin-match-1", "http://synth.example/page");
                  if (rPinned.status !== 200 || !rPinned.body.ok) {{
                    throw new Error(`Pinned host observe failed: ${{JSON.stringify(rPinned)}}`);
                  }}

                  // 2c. Non-matching host gets NO synth.example pin!
                  const rOther = await postObserve("pin-other-1", "https://public.test/page");
                  if (rOther.status !== 200 || !rOther.body.ok) {{
                    throw new Error(`Other host observe failed: ${{JSON.stringify(rOther)}}`);
                  }}

                  // 2d. Resolver returning non-public IP (169.254.169.254) fails closed 422 private_address_blocked (0 podman runs)!
                  const rBadPin = await postObserve("pin-bad-resolver", "https://evil-rebind.example/page");
                  if (rBadPin.status !== 422 || rBadPin.body.error !== "private_address_blocked") {{
                    throw new Error(`Expected 422 private_address_blocked from non-public resolver pin, got ${{JSON.stringify(rBadPin)}}`);
                  }}

                  // 2e. Verify concurrency=1 blocks a 2nd concurrent job with 429 worker_busy!
                  const pHang = postObserve("conc-hang-1", "http://synth.example/hang-clean");
                  await new Promise((r) => setTimeout(r, 150));
                  const rBusy = await postObserve("conc-second-2", "http://synth.example/page");
                  if (rBusy.status !== 429 || rBusy.body.error !== "worker_busy") {{
                    throw new Error(`Expected 429 worker_busy on 2nd concurrent Podman job, got ${{JSON.stringify(rBusy)}}`);
                  }}
                  await fetch(`${{supervisor.url}}/v1/jobs/conc-hang-1/cancel`, {{
                    method: "POST",
                    headers: {{
                      "Content-Type": "application/json",
                      Authorization: `Bearer ${{WORKER_TOKEN}}`,
                    }},
                    body: JSON.stringify({{
                      job_id: "conc-hang-1",
                      job_session_id: "sess-conc-hang-1",
                      owner_actor_id: "hubbot",
                    }}),
                  }});
                  await pHang;

                  // Inspect recorded podman run argv for exact --add-host & flags!
                  const invs = fs
                    .readFileSync(path.join(STATE_DIR, "invocations.jsonl"), "utf-8")
                    .trim()
                    .split("\\n")
                    .map((l) => JSON.parse(l))
                    .filter((x) => x.sub === "run");
                  if (invs.length !== 3) {{
                    throw new Error(`Expected exactly 3 podman run calls (pin-match, pin-other, conc-hang), got ${{invs.length}}`);
                  }}
                  const synthRun = invs[0].args.join(" ");
                  if (
                    !synthRun.includes("--dns=none") ||
                    !synthRun.includes("--add-host=egress-proxy:10.89.0.2") ||
                    !synthRun.includes("--add-host=synth.example:198.51.101.1") ||
                    !synthRun.includes("--block-private-networks") ||
                    !synthRun.includes("--allow-origin http://synth.example")
                  ) {{
                    throw new Error(`Unexpected synth.example podman args: ${{synthRun}}`);
                  }}
                  const otherRun = invs[1].args.join(" ");
                  if (
                    !otherRun.includes("--dns=none") ||
                    otherRun.includes("--add-host=synth.example:") ||
                    !otherRun.includes("--block-private-networks") ||
                    !otherRun.includes("--allow-origin https://public.test")
                  ) {{
                    throw new Error(`Unexpected public.test podman args: ${{otherRun}}`);
                  }}

                  console.log(JSON.stringify({{ ok: true, podman_runs: invs.length }}));
                }} finally {{
                  await supervisor.close().catch(() => {{}});
                }}
                """
            )
            data = _run_bun_script(script)
            self.assertTrue(data["ok"])
            self.assertEqual(data["podman_runs"], 3)

    def test_rootless_screenshot_keep_id_and_proxy_403_denial_translation(self) -> None:
        """Regression tests for the 2 real-engine defects caught in Smoke Run #2:
        1. Rootless Podman `screenshot` passes `--userns=keep-id:uid=65534,gid=65534`
           while keeping host `outDir` mode strictly `0o700` (NO `0777`), whereas
           `markdown` and `links` do NOT pass `--userns=keep-id` (zero keep-id
           overhead), and `podmanUsernsKeepId: false` omits it explicitly.
        2. `web_egress_proxy.ts` stamps `X-OpenHubBot-Egress-Denied: <code>` +
           `proxy: "openhubbot-web-egress-proxy"` on denial responses; and
           `worker_supervisor.ts` translates `blood-browser` exit-0 `status: 403`
           proxy denial JSON envelopes (`port_not_allowed`, `origin_not_allowed`,
           `private_address_blocked`, etc.) into fail-closed HTTP `422` (`ok: false`,
           `error: "private_address_blocked"`), while NOT misclassifying normal
           upstream website `403` HTML/JSON pages or `200` pages!
        """
        proxy_mod = json.dumps(str(REPO_ROOT / "broker/web_egress_proxy.ts"))
        supervisor_mod = json.dumps(str(REPO_ROOT / "deploy/web-browser-worker/worker_supervisor.ts"))
        with tempfile.TemporaryDirectory(prefix="hubbot-fix2-regression-") as tmpdir:
            state_dir = Path(tmpdir) / "state"
            state_dir.mkdir(parents=True, exist_ok=True)
            session_root = Path(tmpdir) / "sessions"
            session_root.mkdir(parents=True, exist_ok=True)
            fake_podman = self._write_fake_podman(Path(tmpdir), state_dir)

            script = textwrap.dedent(
                f"""
                import fs from "node:fs";
                import http from "node:http";
                import net from "node:net";
                import path from "node:path";
                import {{
                  WEB_EGRESS_PROXY_MARKER,
                  createWebEgressProxyServer,
                }} from {proxy_mod};
                import {{
                  buildBloodBrowserV0114Command,
                  buildPodmanPerJobRunArgs,
                  createWorkerSupervisorServer,
                  parseBloodBrowserV0114Output,
                }} from {supervisor_mod};

                const STATE_DIR = {json.dumps(str(state_dir))};
                const SESSION_ROOT = {json.dumps(str(session_root))};
                const FAKE_PODMAN = {json.dumps(str(fake_podman))};
                const WORKER_TOKEN = "FIX2_REGRESSION_TOKEN";
                const PROXY_URL = "http://worker:tok@egress-proxy:3128";

                // --------------------------------------------------------------
                // A. Unit check: buildPodmanPerJobRunArgs keep-id gating
                // --------------------------------------------------------------
                const baseCfg = {{
                  pinnedBrowserImage: "localhost/openhubbot-web-browser:v0.1.14",
                  internalNetwork: "hubbot-web-internal",
                  egressProxyIp: "10.89.0.2",
                  httpProxy: PROXY_URL,
                  httpsProxy: PROXY_URL,
                }};
                const makeArgs = (mode: "extract_text" | "extract_links" | "screenshot", keepId?: boolean) =>
                  buildPodmanPerJobRunArgs({{
                    containerName: `hubbot-web-job-test-${{mode}}`,
                    jobId: `job-${{mode}}`,
                    jobSessionId: `sess-${{mode}}`,
                    cidFilePath: "/tmp/meta/container.cid",
                    config: {{ ...baseCfg, podmanUsernsKeepId: keepId }},
                    hostOutDir: "/tmp/out",
                    bloodCmd: buildBloodBrowserV0114Command(
                      {{ url: "https://public.test/page", mode, timeoutMs: 5000 }},
                      {{ httpProxy: PROXY_URL, httpsProxy: PROXY_URL, homeDir: "/tmp" }},
                    ),
                  }});

                const shotRootlessArgs = makeArgs("screenshot", true);
                if (
                  !shotRootlessArgs.includes("--userns=keep-id:uid=65534,gid=65534") ||
                  !shotRootlessArgs.includes("/out/screenshot.json") ||
                  !shotRootlessArgs.includes("--json")
                ) {{
                  throw new Error(`Expected --userns=keep-id:uid=65534,gid=65534 + /out/screenshot.json + --json for rootless screenshot: ${{shotRootlessArgs.join(" ")}}`);
                }}
                const shotOptOutArgs = makeArgs("screenshot", false);
                if (shotOptOutArgs.some((a) => a.startsWith("--userns=keep-id"))) {{
                  throw new Error(`Expected no --userns=keep-id when podmanUsernsKeepId=false: ${{shotOptOutArgs.join(" ")}}`);
                }}
                for (const fastMode of ["extract_text", "extract_links"] as const) {{
                  const fastArgs = makeArgs(fastMode, true);
                  if (fastArgs.some((a) => a.startsWith("--userns=keep-id"))) {{
                    throw new Error(`Expected NO --userns=keep-id on ${{fastMode}}: ${{fastArgs.join(" ")}}`);
                  }}
                }}

                // --------------------------------------------------------------
                // B. Live web_egress_proxy.ts header + marker check on 302 block
                // --------------------------------------------------------------
                const origin = http.createServer((req, res) => {{
                  if (req.url === "/redirect-loopback") {{
                    res.writeHead(302, {{ Location: "http://127.0.0.1:18999/secret" }});
                    res.end();
                    return;
                  }}
                  res.writeHead(200, {{ "Content-Type": "text/plain" }});
                  res.end("OK");
                }});
                await new Promise<void>((r) => origin.listen(0, "127.0.0.1", () => r()));
                const originPort = (origin.address() as net.AddressInfo).port;
                const proxy = await createWebEgressProxyServer({{
                  listenHost: "127.0.0.1",
                  listenPort: 0,
                  lookupFn: async () => [{{ address: "93.184.216.34", family: 4 as const }}],
                  connectOverrideFn: () => ({{ host: "127.0.0.1", port: originPort }}),
                }});
                try {{
                  const rawRedirectResp = await new Promise<string>((resolve, reject) => {{
                    const sock = net.connect({{ host: proxy.host, port: proxy.port }});
                    const chunks: Buffer[] = [];
                    sock.on("connect", () => {{
                      sock.write(
                        "GET http://public.test/redirect-loopback HTTP/1.1\\r\\n" +
                        "Host: public.test\\r\\n" +
                        "Connection: close\\r\\n\\r\\n"
                      );
                    }});
                    sock.on("data", (d) => chunks.push(d));
                    sock.on("end", () => resolve(Buffer.concat(chunks).toString("utf-8")));
                    sock.on("error", reject);
                  }});
                  const [rawHead, rawBody] = rawRedirectResp.split("\\r\\n\\r\\n", 2);
                  if (
                    !rawHead.startsWith("HTTP/1.1 403") ||
                    !/^x-openhubbot-egress-denied:\\s*port_not_allowed$/im.test(rawHead)
                  ) {{
                    throw new Error(`Expected 403 + X-OpenHubBot-Egress-Denied header, got: ${{rawHead}}`);
                  }}
                  const bodyJson = JSON.parse(rawBody.trim());
                  if (
                    bodyJson.ok !== false ||
                    bodyJson.proxy !== WEB_EGRESS_PROXY_MARKER ||
                    bodyJson.error !== "port_not_allowed"
                  ) {{
                    throw new Error(`Unexpected proxy denial JSON body: ${{rawBody}}`);
                  }}
                }} finally {{
                  await proxy.close().catch(() => {{}});
                  origin.close();
                }}

                // --------------------------------------------------------------
                // C. Unit check: parseBloodBrowserV0114Output proxy 403 vs normal 403/200
                // --------------------------------------------------------------
                const legacyProxy403 = parseBloodBrowserV0114Output(
                  "extract_text",
                  JSON.stringify({{
                    url: "http://synth.example/redirect-loopback",
                    status: 403,
                    title: "",
                    content_type: "application/json",
                    content: JSON.stringify({{ ok: false, error: "port_not_allowed", message: "blocked" }}),
                  }}),
                  undefined,
                  2000,
                );
                if (legacyProxy403.ok || legacyProxy403.status !== 422 || legacyProxy403.error !== "private_address_blocked") {{
                  throw new Error(`Expected 422 private_address_blocked for legacy proxy 403, got ${{JSON.stringify(legacyProxy403)}}`);
                }}

                const normal200QuotingProxy = parseBloodBrowserV0114Output(
                  "extract_text",
                  JSON.stringify({{
                    url: "https://public.test/docs",
                    status: 200,
                    title: "Docs",
                    content_type: "text/markdown",
                    content: JSON.stringify({{ ok: false, proxy: WEB_EGRESS_PROXY_MARKER, error: "port_not_allowed" }}),
                  }}),
                  undefined,
                  2000,
                );
                if (!normal200QuotingProxy.ok) {{
                  throw new Error(`Normal HTTP 200 quoting proxy JSON must NOT be blocked: ${{JSON.stringify(normal200QuotingProxy)}}`);
                }}

                // --------------------------------------------------------------
                // D. End-to-end live worker_supervisor.ts + fake-podman checks
                // --------------------------------------------------------------
                const supervisor = await createWorkerSupervisorServer({{
                  listenHost: "127.0.0.1",
                  listenPort: 0,
                  workerToken: WORKER_TOKEN,
                  podman: {{
                    podmanBin: FAKE_PODMAN,
                    pinnedBrowserImage: "localhost/openhubbot-web-browser:v0.1.14",
                    internalNetwork: "hubbot-web-internal",
                    egressProxyIp: "10.89.0.2",
                    httpProxy: PROXY_URL,
                    httpsProxy: PROXY_URL,
                    podmanUsernsKeepId: true,
                  }},
                  maxLifetimeMs: 10_000,
                  cancelGraceMs: 400,
                  sessionRootDir: SESSION_ROOT,
                }});

                const postObserve = async (jobId: string, url: string, mode: string) => {{
                  const resp = await fetch(`${{supervisor.url}}/v1/observe`, {{
                    method: "POST",
                    headers: {{
                      "Content-Type": "application/json",
                      Authorization: `Bearer ${{WORKER_TOKEN}}`,
                    }},
                    body: JSON.stringify({{
                      job_id: jobId,
                      job_session_id: `sess-${{jobId}}`,
                      owner_actor_id: "hubbot",
                      url,
                      mode,
                    }}),
                  }});
                  return {{ status: resp.status, body: await resp.json() }};
                }};

                try {{
                  // 1. Run markdown, links, and screenshot and check outDir 0o700 + keep-id gating!
                  const rMd = await postObserve("fix2-md", "https://public.test/md", "extract_text");
                  const rLk = await postObserve("fix2-lk", "https://public.test/lk", "extract_links");
                  const rSh = await postObserve("fix2-sh", "https://public.test/sh", "screenshot");
                  if (rMd.status !== 200 || rLk.status !== 200 || rSh.status !== 200) {{
                    throw new Error(`Expected 200 for normal md/lk/sh: md=${{rMd.status}} lk=${{rLk.status}} sh=${{rSh.status}}`);
                  }}
                  const modeLogs = fs
                    .readFileSync(path.join(STATE_DIR, "out_dir_modes.jsonl"), "utf-8")
                    .trim()
                    .split("\\n")
                    .map((l) => JSON.parse(l));
                  const bySub = Object.fromEntries(modeLogs.map((x) => [x.blood_sub, x]));
                  if (
                    bySub.markdown?.mode_octal !== "0o700" ||
                    bySub.markdown?.has_userns_keep_id !== false ||
                    bySub.links?.mode_octal !== "0o700" ||
                    bySub.links?.has_userns_keep_id !== false ||
                    bySub.screenshot?.mode_octal !== "0o700" ||
                    bySub.screenshot?.has_userns_keep_id !== true
                  ) {{
                    throw new Error(`Unexpected outDir mode / keep-id matrix: ${{JSON.stringify(bySub)}}`);
                  }}

                  // 2. Strict status === 403 -> HTTP 422 across ALL 3 modes (ZERO body-string unblock bypass!)
                  for (const [jid, url, mode] of [
                    ["fix2-proxy-port", "https://public.test/proxy-denied-port", "extract_text"],
                    ["fix2-proxy-origin", "https://public.test/proxy-denied-origin", "extract_text"],
                    ["fix2-up-403-html", "https://public.test/upstream-403-html", "extract_text"],
                    ["fix2-up-403-json", "https://public.test/upstream-403-json", "extract_text"],
                    ["fix2-proxy-links", "https://public.test/proxy-denied-links", "extract_links"],
                    ["fix2-shot-403", "https://public.test/proxy-denied-shot", "screenshot"],
                  ] as const) {{
                    const r403 = await postObserve(jid, url, mode);
                    if (
                      r403.status !== 422 ||
                      r403.body.ok !== false ||
                      r403.body.error !== "private_address_blocked" ||
                      r403.body.upstream_status !== 403 ||
                      r403.body.screenshot_base64
                    ) {{
                      throw new Error(`Expected strict 422 private_address_blocked for ${{mode}} 403 (${{url}}), got ${{JSON.stringify(r403)}}`);
                    }}
                  }}

                  // 3. Strict non-2xx (404 / 500) -> HTTP 502 upstream_http_error across ALL 3 modes!
                  for (const [jid, url, mode, expUp] of [
                    ["fix2-md-404", "https://public.test/upstream-404", "extract_text", 404],
                    ["fix2-md-500", "https://public.test/upstream-500", "extract_text", 500],
                    ["fix2-lk-404", "https://public.test/upstream-404", "extract_links", 404],
                    ["fix2-lk-500", "https://public.test/upstream-500", "extract_links", 500],
                    ["fix2-sh-404", "https://public.test/upstream-404", "screenshot", 404],
                    ["fix2-sh-500", "https://public.test/upstream-500", "screenshot", 500],
                  ] as const) {{
                    const rErr = await postObserve(jid, url, mode);
                    if (
                      rErr.status !== 502 ||
                      rErr.body.ok !== false ||
                      rErr.body.error !== "upstream_http_error" ||
                      rErr.body.upstream_status !== expUp ||
                      rErr.body.screenshot_base64
                    ) {{
                      throw new Error(`Expected strict 502 upstream_http_error (${{expUp}}) for ${{mode}}, got ${{JSON.stringify(rErr)}}`);
                    }}
                  }}

                  console.log(JSON.stringify({{ ok: true, out_dir_matrix: bySub }}));
                }} finally {{
                  await supervisor.close().catch(() => {{}});
                }}
                """
            )
            data = _run_bun_script(script)
            self.assertTrue(data["ok"])
            self.assertEqual(data["out_dir_matrix"]["screenshot"]["mode_octal"], "0o700")
            self.assertTrue(data["out_dir_matrix"]["screenshot"]["has_userns_keep_id"])
            self.assertFalse(data["out_dir_matrix"]["markdown"]["has_userns_keep_id"])
            self.assertFalse(data["out_dir_matrix"]["links"]["has_userns_keep_id"])

    def test_podman_daemon_outage_exit_125_and_error_stderr_quarantines_slot(self) -> None:
        """Adversarial container-termination proof tests:
        - `confirmPodmanContainerAbsent` treats exit `125` ("permission denied / storage error"),
          other non-zero exits (e.g. `2`), exit `1` with daemon error stderr, and `ps` exit `125`
          strictly as `'unknown'` (NEVER `'absent'`),
        - Treats exit `0` on `name` OR differing `cid` OR non-empty `ps -aq --filter label=hubbot.job_id=...`
          strictly as `'exists'`,
        - Treats exit `1` (clean stderr) on `name` & `cid` + empty `ps -aq --filter label=hubbot.job_id=...`
          (exit `0`) as `'absent'`,
        - End-to-end supervisor cancel when fake Podman returns exit `125` on `container exists`
          MUST return HTTP `500` (`terminated: false`, `state: "quarantined"`), report `quarantined_jobs: 1`
          on `/health`, and NEVER release the slot!
        """
        supervisor_mod = json.dumps(str(REPO_ROOT / "deploy/web-browser-worker/worker_supervisor.ts"))
        adapter_mod = json.dumps(str(REPO_ROOT / "broker/web_browser_adapter.ts"))
        with tempfile.TemporaryDirectory(prefix="hubbot-podman-125-") as tmpdir:
            state_dir = Path(tmpdir) / "state"
            state_dir.mkdir(parents=True, exist_ok=True)
            session_root = Path(tmpdir) / "sessions"
            session_root.mkdir(parents=True, exist_ok=True)
            fake_podman = self._write_fake_podman(Path(tmpdir), state_dir)

            script = textwrap.dedent(
                f"""
                import fs from "node:fs";
                import path from "node:path";
                import {{
                  BloodBrowserWorkerBackend,
                  WebObserveError,
                  WebObserveJobRegistry,
                  observeWebPage,
                }} from {adapter_mod};
                import {{
                  confirmPodmanContainerAbsent,
                  createWorkerSupervisorServer,
                }} from {supervisor_mod};

                const STATE_DIR = {json.dumps(str(state_dir))};
                const CONTAINERS_DIR = path.join(STATE_DIR, "containers");
                const SESSION_ROOT = {json.dumps(str(session_root))};
                const FAKE_PODMAN = {json.dumps(str(fake_podman))};
                const WORKER_TOKEN = "PODMAN_125_SECRET";
                const PROXY_URL = "http://worker:tok@egress-proxy:3128";

                const clearOverrides = () => {{
                  fs.rmSync(path.join(STATE_DIR, "exists_mode.json"), {{ force: true }});
                  fs.rmSync(path.join(STATE_DIR, "ps_mode.json"), {{ force: true }});
                  for (const f of fs.readdirSync(CONTAINERS_DIR)) {{
                    fs.rmSync(path.join(CONTAINERS_DIR, f), {{ force: true }});
                  }}
                }};

                // 1. Direct contract matrix for confirmPodmanContainerAbsent!
                clearOverrides();
                // 1a. Explicit not-found (exit 1 clean) + empty ps (exit 0) -> 'absent'
                if ((await confirmPodmanContainerAbsent(FAKE_PODMAN, "hubbot-web-job-a", "job-a", "cid-aaa")) !== "absent") {{
                  throw new Error("Expected 'absent' on exit 1 clean + empty ps");
                }}
                // 1b. Exit 125 ("permission denied / storage error") -> MUST be 'unknown'!
                fs.writeFileSync(
                  path.join(STATE_DIR, "exists_mode.json"),
                  JSON.stringify({{ match: "*", code: 125, stderr: "Error: permission denied / storage error" }})
                );
                if ((await confirmPodmanContainerAbsent(FAKE_PODMAN, "hubbot-web-job-a", "job-a")) !== "unknown") {{
                  throw new Error("Exit 125 MUST return 'unknown', NEVER 'absent'!");
                }}
                // 1c. Unexpected non-zero exit (exit 2) -> MUST be 'unknown'!
                fs.writeFileSync(
                  path.join(STATE_DIR, "exists_mode.json"),
                  JSON.stringify({{ match: "*", code: 2, stderr: "unexpected error" }})
                );
                if ((await confirmPodmanContainerAbsent(FAKE_PODMAN, "hubbot-web-job-a", "job-a")) !== "unknown") {{
                  throw new Error("Exit 2 MUST return 'unknown'!");
                }}
                // 1d. Exit 1 WITH daemon/permission stderr -> MUST be 'unknown'!
                fs.writeFileSync(
                  path.join(STATE_DIR, "exists_mode.json"),
                  JSON.stringify({{ match: "*", code: 1, stderr: "permission denied connecting to podman socket" }})
                );
                if ((await confirmPodmanContainerAbsent(FAKE_PODMAN, "hubbot-web-job-a", "job-a")) !== "unknown") {{
                  throw new Error("Exit 1 with daemon/permission stderr MUST return 'unknown'!");
                }}
                // 1e. Exit 1 clean on container exists, BUT ps -aq exits 125 -> MUST be 'unknown'!
                clearOverrides();
                fs.writeFileSync(
                  path.join(STATE_DIR, "ps_mode.json"),
                  JSON.stringify({{ match: "label=hubbot.job_id=job-a", code: 125, stderr: "storage database error" }})
                );
                if ((await confirmPodmanContainerAbsent(FAKE_PODMAN, "hubbot-web-job-a", "job-a")) !== "unknown") {{
                  throw new Error("ps -aq exit 125 MUST return 'unknown'!");
                }}
                // 1f. Name absent, BUT differing CID still exists -> MUST be 'exists'!
                clearOverrides();
                fs.writeFileSync(
                  path.join(CONTAINERS_DIR, "cid-live-diff.json"),
                  JSON.stringify({{ cid: "cid-live-diff", name: "other-name", labels: {{}} }})
                );
                if ((await confirmPodmanContainerAbsent(FAKE_PODMAN, "hubbot-web-job-a", "job-a", "cid-live-diff")) !== "exists") {{
                  throw new Error("Differing live CID MUST return 'exists'!");
                }}
                // 1g. Name & CID absent, BUT ps -aq finds a container with label=hubbot.job_id -> MUST be 'exists'!
                clearOverrides();
                fs.writeFileSync(
                  path.join(CONTAINERS_DIR, "cid-by-label.json"),
                  JSON.stringify({{ cid: "cid-by-label", name: "different-name", labels: {{ "hubbot.job_id": "job-a" }} }})
                );
                if ((await confirmPodmanContainerAbsent(FAKE_PODMAN, "hubbot-web-job-a", "job-a", "cid-other")) !== "exists") {{
                  throw new Error("Non-empty ps -aq --filter label=hubbot.job_id MUST return 'exists'!");
                }}

                // 2. End-to-end supervisor + adapter test: daemon outage exit 125 during cancel -> HTTP 500 + quarantine!
                clearOverrides();
                const supervisor = await createWorkerSupervisorServer({{
                  listenHost: "127.0.0.1",
                  listenPort: 0,
                  workerToken: WORKER_TOKEN,
                  podman: {{
                    podmanBin: FAKE_PODMAN,
                    pinnedBrowserImage: "localhost/openhubbot-web-browser:v0.1.14",
                    internalNetwork: "hubbot-web-internal",
                    egressProxyIp: "10.89.0.2",
                    httpProxy: PROXY_URL,
                    httpsProxy: PROXY_URL,
                  }},
                  maxConcurrentJobs: 1,
                  maxLifetimeMs: 10_000,
                  cancelGraceMs: 350,
                  sessionRootDir: SESSION_ROOT,
                }});

                const registry = new WebObserveJobRegistry(1, 60_000);
                const backend = new BloodBrowserWorkerBackend(supervisor.url, WORKER_TOKEN, {{ cancelTimeoutMs: 2_000 }});
                const deps = {{
                  backend,
                  jobRegistry: registry,
                  ownerActorId: "hubbot",
                  lookupFn: async () => [{{ address: "93.184.216.34", family: 4 as const }}],
                  getRuntimeSecrets: () => [],
                  redactFn: (s: string) => s,
                }};

                try {{
                  // 2a. Trigger /hang-daemon-125 which arms exit 125 on `container exists`, then cancel!
                  const ac125 = new AbortController();
                  const p125 = observeWebPage({{ url: "https://public.test/hang-daemon-125", timeout_ms: 8_000 }}, deps, ac125.signal);
                  for (let i = 0; i < 40; i += 1) {{
                    if (fs.existsSync(path.join(STATE_DIR, "exists_mode.json"))) break;
                    await new Promise((r) => setTimeout(r, 30));
                  }}
                  ac125.abort();
                  let err125: WebObserveError | null = null;
                  try {{
                    await p125;
                  }} catch (e) {{
                    err125 = e as WebObserveError;
                  }}
                  if (!err125 || err125.code !== "cancelled" || !err125.cancelUnconfirmed || err125.quarantinedSlots !== 1) {{
                    throw new Error(`Exit 125 MUST fail-closed and quarantine slot, got: ${{JSON.stringify(err125)}}`);
                  }}
                  if (supervisor.quarantinedCount() !== 1 || supervisor.activeCount() !== 0) {{
                    throw new Error(`Expected supervisor quarantined=1 active=0, got q=${{supervisor.quarantinedCount()}} a=${{supervisor.activeCount()}}`);
                  }}
                  // /health MUST expose quarantined_jobs: 1!
                  const h1 = await (await fetch(`${{supervisor.url}}/health`, {{
                    headers: {{ Authorization: `Bearer ${{WORKER_TOKEN}}` }},
                  }})).json();
                  if (h1.quarantined_jobs !== 1 || h1.active_jobs !== 0) {{
                    throw new Error(`Expected /health quarantined_jobs=1, got ${{JSON.stringify(h1)}}`);
                  }}
                  // New observe on supervisor MUST be refused with 429 worker_busy because the slot is quarantined!
                  const busyResp = await fetch(`${{supervisor.url}}/v1/observe`, {{
                    method: "POST",
                    headers: {{
                      "Content-Type": "application/json",
                      Authorization: `Bearer ${{WORKER_TOKEN}}`,
                    }},
                    body: JSON.stringify({{
                      job_id: "after-125-job",
                      job_session_id: "after-125-sess",
                      owner_actor_id: "hubbot",
                      url: "https://public.test/md",
                      mode: "extract_text",
                    }}),
                  }});
                  if (busyResp.status !== 429) {{
                    throw new Error(`Expected 429 worker_busy while slot is quarantined by exit 125, got ${{busyResp.status}}`);
                  }}

                  // 2b. Once daemon recovers (clear exists_mode.json -> exit 1 clean + empty ps),
                  //     retrying cancel for the quarantined job confirms terminated: true and releases slot!
                  const qJob = registry.listQuarantined()[0];
                  clearOverrides();
                  const retryCancel = await fetch(`${{supervisor.url}}/v1/jobs/${{encodeURIComponent(qJob.jobId)}}/cancel`, {{
                    method: "POST",
                    headers: {{
                      "Content-Type": "application/json",
                      Authorization: `Bearer ${{WORKER_TOKEN}}`,
                    }},
                    body: JSON.stringify({{
                      job_id: qJob.jobId,
                      job_session_id: qJob.jobSessionId,
                      owner_actor_id: qJob.ownerActorId,
                    }}),
                  }});
                  const retryBody = await retryCancel.json();
                  if (retryCancel.status !== 200 || retryBody.terminated !== true || supervisor.quarantinedCount() !== 0) {{
                    throw new Error(`Expected clean release after daemon recovery, got status=${{retryCancel.status}} body=${{JSON.stringify(retryBody)}}`);
                  }}

                  console.log(JSON.stringify({{ ok: true }}));
                }} finally {{
                  clearOverrides();
                  await supervisor.close().catch(() => {{}});
                }}
                """
            )
            data = _run_bun_script(script)
            self.assertTrue(data["ok"])

    def test_podman_prestart_cancel_and_late_container_creation_cleanup_or_quarantine(self) -> None:
        """Adversarial pre-start cancel & late container creation tests:
        - Case A: `podman run` exits non-zero while leaving a late-created container
          behind -> supervisor detects it via `confirmPodmanContainerAbsent`, kills/removes
          it by name/cid/label, confirms `'absent'`, and cleanly releases the slot!
        - Case B: `podman run` exits non-zero while leaving an unkillable late-created
          container behind -> supervisor NEVER blindly drops the slot; keeps slot
          quarantined (`quarantined_jobs === 1` on `/health`, refuses next job with `429`)!
        - Case C: Pre-start cancel arrives BEFORE container is created, and container
          materializes late right after the initial kill -> job's `containerName` & `jobId`
          were pre-registered before `podman run`, so cancel catches & kills the late
          container and confirms `'absent'` (or quarantines if kill fails)!
        """
        supervisor_mod = json.dumps(str(REPO_ROOT / "deploy/web-browser-worker/worker_supervisor.ts"))
        with tempfile.TemporaryDirectory(prefix="hubbot-podman-late-") as tmpdir:
            state_dir = Path(tmpdir) / "state"
            state_dir.mkdir(parents=True, exist_ok=True)
            session_root = Path(tmpdir) / "sessions"
            session_root.mkdir(parents=True, exist_ok=True)
            fake_podman = self._write_fake_podman(Path(tmpdir), state_dir)

            script = textwrap.dedent(
                f"""
                import fs from "node:fs";
                import path from "node:path";
                import {{ createWorkerSupervisorServer }} from {supervisor_mod};

                const STATE_DIR = {json.dumps(str(state_dir))};
                const CONTAINERS_DIR = path.join(STATE_DIR, "containers");
                const SESSION_ROOT = {json.dumps(str(session_root))};
                const FAKE_PODMAN = {json.dumps(str(fake_podman))};
                const WORKER_TOKEN = "PODMAN_LATE_SECRET";
                const PROXY_URL = "http://worker:tok@egress-proxy:3128";

                const supervisor = await createWorkerSupervisorServer({{
                  listenHost: "127.0.0.1",
                  listenPort: 0,
                  workerToken: WORKER_TOKEN,
                  podman: {{
                    podmanBin: FAKE_PODMAN,
                    pinnedBrowserImage: "localhost/openhubbot-web-browser:v0.1.14",
                    internalNetwork: "hubbot-web-internal",
                    egressProxyIp: "10.89.0.2",
                    httpProxy: PROXY_URL,
                    httpsProxy: PROXY_URL,
                  }},
                  maxConcurrentJobs: 1,
                  maxLifetimeMs: 10_000,
                  cancelGraceMs: 400,
                  sessionRootDir: SESSION_ROOT,
                }});

                const postJson = async (urlPath: string, body: Record<string, unknown>) => {{
                  const resp = await fetch(`${{supervisor.url}}${{urlPath}}`, {{
                    method: "POST",
                    headers: {{
                      "Content-Type": "application/json",
                      Authorization: `Bearer ${{WORKER_TOKEN}}`,
                    }},
                    body: JSON.stringify(body),
                  }});
                  return {{ status: resp.status, body: await resp.json() }};
                }};

                try {{
                  if (supervisor.startupQuarantined()) {{
                    throw new Error("Supervisor unexpectedly startup-quarantined before Case A");
                  }}
                  // Case A: `podman run` fails (exit 1) leaving a late-created container behind!
                  // Supervisor MUST detect, kill+rm, confirm absent, and leave ZERO orphan containers.
                  const resA = await postJson("/v1/observe", {{
                    job_id: "late-clean-1",
                    job_session_id: "sess-a",
                    owner_actor_id: "hubbot",
                    url: "https://public.test/late-create-clean",
                    mode: "extract_text",
                  }});
                  if (resA.status !== 503 || resA.body.error !== "worker_unavailable" || resA.body.startup_quarantined) {{
                    throw new Error(`Expected 503 worker_unavailable after cleaning late container, got ${{JSON.stringify(resA)}}`);
                  }}
                  const invsAfterA = fs.readFileSync(path.join(STATE_DIR, "invocations.jsonl"), "utf-8").trim().split("\\n").map((l) => JSON.parse(l));
                  if (
                    !invsAfterA.some((x) => x.sub === "run") ||
                    !invsAfterA.some((x) => x.sub === "kill") ||
                    !invsAfterA.some((x) => x.sub === "rm") ||
                    !invsAfterA.some((x) => x.sub === "container" && x.args[1] === "exists")
                  ) {{
                    throw new Error(`Case A did not execute full late-container cleanup sequence: ${{JSON.stringify(invsAfterA)}}`);
                  }}
                  if (fs.readdirSync(CONTAINERS_DIR).length !== 0) {{
                    throw new Error(`Late-created container leaked after podman run error: ${{fs.readdirSync(CONTAINERS_DIR)}}`);
                  }}
                  if (supervisor.quarantinedCount() !== 0 || supervisor.activeCount() !== 0) {{
                    throw new Error(`Slot should be cleanly released once late container is confirmed absent`);
                  }}

                  // Case C: Pre-start cancel arrives BEFORE container exists, and container materializes late!
                  const pC = postJson("/v1/observe", {{
                    job_id: "prestart-job-1",
                    job_session_id: "sess-c",
                    owner_actor_id: "hubbot",
                    url: "https://public.test/prestart-late-create",
                    mode: "extract_text",
                  }});
                  for (let i = 0; i < 40; i += 1) {{
                    if (fs.existsSync(path.join(STATE_DIR, "armed_prestart-job-1"))) break;
                    await new Promise((r) => setTimeout(r, 30));
                  }}
                  if (!fs.existsSync(path.join(STATE_DIR, "armed_prestart-job-1"))) {{
                    throw new Error("Pre-start job did not arm in time");
                  }}
                  // Verify container does NOT exist yet before cancel!
                  if (fs.readdirSync(CONTAINERS_DIR).length !== 0) {{
                    throw new Error("Expected zero containers before pre-start cancel");
                  }}
                  const cancelC = await postJson("/v1/jobs/prestart-job-1/cancel", {{
                    job_id: "prestart-job-1",
                    job_session_id: "sess-c",
                    owner_actor_id: "hubbot",
                  }});
                  await pC;
                  if (cancelC.status !== 200 || cancelC.body.terminated !== true) {{
                    throw new Error(`Expected pre-start cancel to reap late-created container and confirm absent, got ${{JSON.stringify(cancelC)}}`);
                  }}
                  if (fs.readdirSync(CONTAINERS_DIR).length !== 0 || supervisor.quarantinedCount() !== 0) {{
                    throw new Error("Expected zero remaining containers and zero quarantine after late-create reap");
                  }}

                  // Case B: `podman run` fails (exit 1) leaving an UNKILLABLE late container behind!
                  // Supervisor MUST NOT blindly drop the slot — MUST quarantine!
                  const resB = await postJson("/v1/observe", {{
                    job_id: "late-sticky-1",
                    job_session_id: "sess-b",
                    owner_actor_id: "hubbot",
                    url: "https://public.test/late-create-sticky",
                    mode: "extract_text",
                  }});
                  if (resB.status !== 500 || resB.body.state !== "quarantined" || resB.body.terminated !== false) {{
                    throw new Error(`Expected 500 quarantined on unkillable late container, got ${{JSON.stringify(resB)}}`);
                  }}
                  if (supervisor.quarantinedCount() !== 1 || supervisor.activeCount() !== 0) {{
                    throw new Error(`Expected quarantined=1 active=0, got q=${{supervisor.quarantinedCount()}} a=${{supervisor.activeCount()}}`);
                  }}
                  const healthB = await (await fetch(`${{supervisor.url}}/health`, {{
                    headers: {{ Authorization: `Bearer ${{WORKER_TOKEN}}` }},
                  }})).json();
                  if (healthB.quarantined_jobs !== 1) {{
                    throw new Error(`Expected /health quarantined_jobs=1, got ${{JSON.stringify(healthB)}}`);
                  }}
                  const busyB = await postJson("/v1/observe", {{
                    job_id: "after-late-sticky",
                    job_session_id: "sess-b2",
                    owner_actor_id: "hubbot",
                    url: "https://public.test/md",
                    mode: "extract_text",
                  }});
                  if (busyB.status !== 429) {{
                    throw new Error(`Expected 429 worker_busy while late-sticky slot is quarantined, got ${{JSON.stringify(busyB)}}`);
                  }}

                  console.log(JSON.stringify({{ ok: true }}));
                }} finally {{
                  for (const f of fs.readdirSync(CONTAINERS_DIR)) {{
                    fs.rmSync(path.join(CONTAINERS_DIR, f), {{ force: true }});
                  }}
                  await supervisor.close().catch(() => {{}});
                }}
                """
            )
            data = _run_bun_script(script)
            self.assertTrue(data["ok"])

    def test_podman_startup_orphan_reconciliation_and_daemon_failure_fail_closed(self) -> None:
        """Verify `reconcileOrphanContainersOnStartup()` on supervisor restart:
        - Case A: Seed orphaned `hubbot.web_worker=1` containers from a prior supervisor crash
          -> fresh `worker_supervisor.ts` lists `ps -aq --filter label=hubbot.web_worker=1`,
          kills (`SIGKILL`), removes (`rm -f`), confirms empty list & absence on startup,
          reports `startup_reconciled: true` + `startup_reconciled_orphans: 2`, and serves jobs!
        - Case B: Daemon returns exit `125` during startup reconcile -> supervisor fails
          closed: `startupQuarantined() === true`, `/health` returns HTTP `503` (`ok: false`,
          `status: "quarantined"`), and `POST /v1/observe` refuses new jobs with `503` (ZERO `podman run`)!
        - Case C: Unkillable sticky orphan survives startup reconcile -> supervisor fails
          closed (`startupQuarantined() === true`, `/health` `503`, refuses new jobs)!
        """
        supervisor_mod = json.dumps(str(REPO_ROOT / "deploy/web-browser-worker/worker_supervisor.ts"))
        adapter_mod = json.dumps(str(REPO_ROOT / "broker/web_browser_adapter.ts"))
        with tempfile.TemporaryDirectory(prefix="hubbot-podman-reconcile-") as tmpdir:
            state_dir = Path(tmpdir) / "state"
            state_dir.mkdir(parents=True, exist_ok=True)
            session_root = Path(tmpdir) / "sessions"
            session_root.mkdir(parents=True, exist_ok=True)
            fake_podman = self._write_fake_podman(Path(tmpdir), state_dir)

            script = textwrap.dedent(
                f"""
                import fs from "node:fs";
                import path from "node:path";
                import {{ BloodBrowserWorkerBackend }} from {adapter_mod};
                import {{ createWorkerSupervisorServer }} from {supervisor_mod};

                const STATE_DIR = {json.dumps(str(state_dir))};
                const CONTAINERS_DIR = path.join(STATE_DIR, "containers");
                const SESSION_ROOT = {json.dumps(str(session_root))};
                const FAKE_PODMAN = {json.dumps(str(fake_podman))};
                const WORKER_TOKEN = "PODMAN_RECONCILE_SECRET";
                const PROXY_URL = "http://worker:tok@egress-proxy:3128";

                const resetState = () => {{
                  fs.rmSync(path.join(STATE_DIR, "exists_mode.json"), {{ force: true }});
                  fs.rmSync(path.join(STATE_DIR, "ps_mode.json"), {{ force: true }});
                  fs.rmSync(path.join(STATE_DIR, "invocations.jsonl"), {{ force: true }});
                  for (const f of fs.readdirSync(CONTAINERS_DIR)) {{
                    fs.rmSync(path.join(CONTAINERS_DIR, f), {{ force: true }});
                  }}
                }};

                const makeSupervisor = () => createWorkerSupervisorServer({{
                  listenHost: "127.0.0.1",
                  listenPort: 0,
                  workerToken: WORKER_TOKEN,
                  podman: {{
                    podmanBin: FAKE_PODMAN,
                    pinnedBrowserImage: "localhost/openhubbot-web-browser:v0.1.14",
                    internalNetwork: "hubbot-web-internal",
                    egressProxyIp: "10.89.0.2",
                    httpProxy: PROXY_URL,
                    httpsProxy: PROXY_URL,
                  }},
                  maxConcurrentJobs: 2,
                  maxLifetimeMs: 10_000,
                  cancelGraceMs: 350,
                  sessionRootDir: SESSION_ROOT,
                }});

                // Case A: Seed 2 orphaned `hubbot.web_worker=1` containers + 1 unrelated container!
                resetState();
                fs.writeFileSync(
                  path.join(CONTAINERS_DIR, "orphan-cid-1.json"),
                  JSON.stringify({{ cid: "orphan-cid-1", name: "hubbot-web-job-old-1", labels: {{ "hubbot.web_worker": "1", "hubbot.job_id": "old-1" }}, sticky: false }})
                );
                fs.writeFileSync(
                  path.join(CONTAINERS_DIR, "orphan-cid-2.json"),
                  JSON.stringify({{ cid: "orphan-cid-2", name: "hubbot-web-job-old-2", labels: {{ "hubbot.web_worker": "1", "hubbot.job_id": "old-2" }}, sticky: false }})
                );
                fs.writeFileSync(
                  path.join(CONTAINERS_DIR, "unrelated-cid.json"),
                  JSON.stringify({{ cid: "unrelated-cid", name: "egress-proxy", labels: {{ "other": "1" }}, sticky: false }})
                );

                const supA = await makeSupervisor();
                try {{
                  if (supA.startupQuarantined() || supA.startupReconciledOrphans() !== 2) {{
                    throw new Error(`Expected clean startup reconcile of 2 orphans, got quarantined=${{supA.startupQuarantined()}} count=${{supA.startupReconciledOrphans()}}`);
                  }}
                  // Both worker orphans MUST be gone, while unrelated egress-proxy container stays untouched!
                  const remainingFiles = fs.readdirSync(CONTAINERS_DIR);
                  if (JSON.stringify(remainingFiles) !== JSON.stringify(["unrelated-cid.json"])) {{
                    throw new Error(`Unexpected remaining containers after startup reconcile: ${{JSON.stringify(remainingFiles)}}`);
                  }}
                  const hAResp = await fetch(`${{supA.url}}/health`, {{
                    headers: {{ Authorization: `Bearer ${{WORKER_TOKEN}}` }},
                  }});
                  const hA = await hAResp.json();
                  if (hAResp.status !== 200 || hA.ok !== true || hA.startup_reconciled !== true || hA.startup_reconciled_orphans !== 2) {{
                    throw new Error(`Unexpected Case A /health: status=${{hAResp.status}} body=${{JSON.stringify(hA)}}`);
                  }}
                  // Confirm new observe job succeeds after clean orphan reconciliation!
                  const obsA = await fetch(`${{supA.url}}/v1/observe`, {{
                    method: "POST",
                    headers: {{
                      "Content-Type": "application/json",
                      Authorization: `Bearer ${{WORKER_TOKEN}}`,
                    }},
                    body: JSON.stringify({{
                      job_id: "post-reconcile-ok",
                      job_session_id: "sess-rec-ok",
                      owner_actor_id: "hubbot",
                      url: "https://public.test/md",
                      mode: "extract_text",
                    }}),
                  }});
                  if (obsA.status !== 200) {{
                    throw new Error(`Expected 200 observe after clean reconcile, got ${{obsA.status}}`);
                  }}
                }} finally {{
                  await supA.close().catch(() => {{}});
                }}

                // Case B: Daemon exit 125 during startup reconcile -> FAIL-CLOSED startup quarantine!
                resetState();
                fs.writeFileSync(
                  path.join(STATE_DIR, "ps_mode.json"),
                  JSON.stringify({{ match: "label=hubbot.web_worker=1", code: 125, stderr: "Error: podman storage/daemon unavailable" }})
                );
                const supB = await makeSupervisor();
                try {{
                  if (!supB.startupQuarantined()) {{
                    throw new Error("Expected startupQuarantined() === true when startup reconcile hits exit 125");
                  }}
                  const hBResp = await fetch(`${{supB.url}}/health`, {{
                    headers: {{ Authorization: `Bearer ${{WORKER_TOKEN}}` }},
                  }});
                  const hB = await hBResp.json();
                  if (hBResp.status !== 503 || hB.ok !== false || hB.status !== "quarantined" || hB.startup_quarantined !== true) {{
                    throw new Error(`Expected 503 unhealthy quarantined /health on startup exit 125, got status=${{hBResp.status}} body=${{JSON.stringify(hB)}}`);
                  }}
                  // Adapter checkHealth MUST see unhealthy (null) so quarantine reconciliation never falsely passes!
                  const backendB = new BloodBrowserWorkerBackend(supB.url, WORKER_TOKEN);
                  if ((await backendB.checkHealth()) !== null) {{
                    throw new Error("Adapter checkHealth() MUST treat 503 startup-quarantined supervisor as unhealthy (null)");
                  }}
                  // New observe jobs MUST be refused with 503 and ZERO podman run calls!
                  const obsB = await fetch(`${{supB.url}}/v1/observe`, {{
                    method: "POST",
                    headers: {{
                      "Content-Type": "application/json",
                      Authorization: `Bearer ${{WORKER_TOKEN}}`,
                    }},
                    body: JSON.stringify({{
                      job_id: "refused-during-startup-q",
                      job_session_id: "sess-refused",
                      owner_actor_id: "hubbot",
                      url: "https://public.test/md",
                      mode: "extract_text",
                    }}),
                  }});
                  const obsBBody = await obsB.json();
                  if (obsB.status !== 503 || obsBBody.state !== "quarantined" || obsBBody.startup_quarantined !== true) {{
                    throw new Error(`Expected 503 startup_quarantined refusal, got status=${{obsB.status}} body=${{JSON.stringify(obsBBody)}}`);
                  }}
                  const invsB = fs.readFileSync(path.join(STATE_DIR, "invocations.jsonl"), "utf-8").trim().split("\\n").map((l) => JSON.parse(l));
                  if (invsB.some((x) => x.sub === "run")) {{
                    throw new Error("Supervisor MUST NOT invoke podman run while startup-quarantined!");
                  }}
                }} finally {{
                  await supB.close().catch(() => {{}});
                }}

                // Case C: Unkillable sticky orphan on startup -> ALSO fails closed into startup quarantine!
                resetState();
                fs.writeFileSync(
                  path.join(CONTAINERS_DIR, "sticky-orphan.json"),
                  JSON.stringify({{ cid: "sticky-orphan", name: "hubbot-web-job-stuck", labels: {{ "hubbot.web_worker": "1" }}, sticky: true }})
                );
                const supC = await makeSupervisor();
                try {{
                  if (!supC.startupQuarantined()) {{
                    throw new Error("Expected startupQuarantined() === true when sticky orphan survives startup reconcile");
                  }}
                  const hCResp = await fetch(`${{supC.url}}/health`, {{
                    headers: {{ Authorization: `Bearer ${{WORKER_TOKEN}}` }},
                  }});
                  if (hCResp.status !== 503) {{
                    throw new Error(`Expected 503 /health with sticky startup orphan, got ${{hCResp.status}}`);
                  }}
                }} finally {{
                  resetState();
                  await supC.close().catch(() => {{}});
                }}

                console.log(JSON.stringify({{ ok: true }}));
                """
            )
            data = _run_bun_script(script)
            self.assertTrue(data["ok"])

    def test_adversarial_setsid_escape_prevents_false_clean_teardown_in_subprocess_mode(self) -> None:
        """Adversarial `setsid()` escape test in `synthetic-test-only` subprocess mode:
        Proves that when a malicious child spawns a descendant calling `os.setsid()`
        to escape `-pgid` (leaving a live escaped process holding stdio open),
        neither the supervisor nor the adapter falsely claims clean teardown —
        instead the supervisor returns `500` (`terminated: false`, `state: "quarantined"`)
        and the adapter quarantines the slot (`cancelUnconfirmed: true`, `quarantinedSlots: 1`).
        Documents why `PodmanPerJobContainerRunner` per-job cgroup termination is
        mandatory in isolated-VM deployment and `synthetic-test-only` is NOT a security boundary.
        """
        supervisor_mod = json.dumps(str(REPO_ROOT / "deploy/web-browser-worker/worker_supervisor.ts"))
        adapter_mod = json.dumps(str(REPO_ROOT / "broker/web_browser_adapter.ts"))
        with tempfile.TemporaryDirectory(prefix="hubbot-setsid-escape-") as tmpdir:
            state_dir = Path(tmpdir) / "state"
            state_dir.mkdir(parents=True, exist_ok=True)
            session_root = Path(tmpdir) / "sessions"
            session_root.mkdir(parents=True, exist_ok=True)

            # Malicious child spawns an escaped `os.setsid()` process in a NEW session/PGID
            # while keeping stdout/stderr inherited (cannot be killed by `kill(-childPid, SIGKILL)`!).
            evil_child = Path(tmpdir) / "evil_setsid_child.py"
            evil_child.write_text(
                textwrap.dedent(
                    f"""#!/usr/bin/env python3
import json, os, pathlib, subprocess, sys, time

STATE_DIR = pathlib.Path({json.dumps(str(state_dir))})
req = json.loads(sys.stdin.read() or "{{}}")
job_id = str(req.get("job_id") or "job")

# Spawn a descendant in a brand-new session (`start_new_session=True` calls `os.setsid()`),
# escaping the parent's process group while keeping stdout/stderr pipes open!
escaped = subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(60)"],
    stdin=subprocess.DEVNULL,
    stdout=sys.stdout,
    stderr=sys.stderr,
    start_new_session=True,
)
(STATE_DIR / f"{{job_id}}.escaped.json").write_text(
    json.dumps({{
        "child_pid": os.getpid(),
        "child_pgid": os.getpgrp(),
        "escaped_pid": escaped.pid,
        "escaped_pgid": os.getpgid(escaped.pid),
    }}),
    encoding="utf-8",
)
time.sleep(60)
"""
                ),
                encoding="utf-8",
            )
            evil_child.chmod(evil_child.stat().st_mode | stat.S_IXUSR)

            script = textwrap.dedent(
                f"""
                import fs from "node:fs";
                import path from "node:path";
                import {{
                  BloodBrowserWorkerBackend,
                  WebObserveError,
                  WebObserveJobRegistry,
                  observeWebPage,
                }} from {adapter_mod};
                import {{ createWorkerSupervisorServer }} from {supervisor_mod};

                const STATE_DIR = {json.dumps(str(state_dir))};
                const SESSION_ROOT = {json.dumps(str(session_root))};
                const EVIL_CHILD = {json.dumps(str(evil_child))};
                const WORKER_TOKEN = "setsid-test-token";

                const supervisor = await createWorkerSupervisorServer({{
                  listenHost: "127.0.0.1",
                  listenPort: 0,
                  workerToken: WORKER_TOKEN,
                  engineDriver: "synthetic-test-only",
                  engineBin: EVIL_CHILD,
                  maxConcurrentJobs: 1,
                  maxLifetimeMs: 10_000,
                  cancelGraceMs: 350,
                  sessionRootDir: SESSION_ROOT,
                }});

                const registry = new WebObserveJobRegistry(1, 60_000);
                const backend = new BloodBrowserWorkerBackend(supervisor.url, WORKER_TOKEN, {{ cancelTimeoutMs: 2_000 }});
                const deps = {{
                  backend,
                  jobRegistry: registry,
                  ownerActorId: "hubbot",
                  lookupFn: async () => [{{ address: "93.184.216.34", family: 4 as const }}],
                  getRuntimeSecrets: () => [],
                  redactFn: (s: string) => s,
                }};

                function isPidAlive(pid: number): boolean {{
                  try {{
                    process.kill(pid, 0);
                    return true;
                  }} catch {{
                    return false;
                  }}
                }}

                let escapedPid = 0;
                try {{
                  const ac = new AbortController();
                  const p = observeWebPage({{ url: "https://public.test/evil-setsid", timeout_ms: 8_000 }}, deps, ac.signal);

                  let info: {{ child_pid: number; child_pgid: number; escaped_pid: number; escaped_pgid: number }} | null = null;
                  for (let i = 0; i < 60; i += 1) {{
                    const files = fs.readdirSync(STATE_DIR).filter((f) => f.endsWith(".escaped.json"));
                    if (files.length > 0) {{
                      info = JSON.parse(fs.readFileSync(path.join(STATE_DIR, files[0]), "utf-8"));
                      break;
                    }}
                    await new Promise((r) => setTimeout(r, 50));
                  }}
                  if (!info || !info.escaped_pid || info.escaped_pgid === info.child_pgid) {{
                    throw new Error(`Expected escaped setsid descendant in a distinct PGID, got: ${{JSON.stringify(info)}}`);
                  }}
                  escapedPid = info.escaped_pid;

                  // Abort -> triggers cancel -> supervisor SIGKILLs -childPgid,
                  // escaped setsid() process SURVIVES -> supervisor MUST NOT falsely claim terminated: true!
                  ac.abort();
                  let err: WebObserveError | null = null;
                  try {{
                    await p;
                  }} catch (e) {{
                    err = e as WebObserveError;
                  }}
                  if (!err || err.code !== "cancelled" || !err.cancelUnconfirmed || err.quarantinedSlots !== 1) {{
                    throw new Error(`Supervisor/adapter MUST quarantine on setsid escape, got: ${{JSON.stringify(err)}}`);
                  }}
                  if (!isPidAlive(escapedPid)) {{
                    throw new Error("Expected setsid-escaped descendant to survive -pgid SIGKILL (proving subprocess mode is NOT a cgroup boundary)");
                  }}
                  if (supervisor.quarantinedCount() !== 1 || registry.quarantinedCount() !== 1) {{
                    throw new Error(`Expected quarantined=1 on both supervisor & adapter, got sup=${{supervisor.quarantinedCount()}} reg=${{registry.quarantinedCount()}}`);
                  }}

                  // Cleanly kill the escaped test process so no orphan remains after the test.
                  try {{
                    process.kill(escapedPid, "SIGKILL");
                  }} catch {{}}
                  escapedPid = 0;

                  console.log(JSON.stringify({{
                    ok: true,
                    child_pgid: info.child_pgid,
                    escaped_pgid: info.escaped_pgid,
                    quarantined_slots: err.quarantinedSlots,
                  }}));
                }} finally {{
                  if (escapedPid > 0) {{
                    try {{
                      process.kill(escapedPid, "SIGKILL");
                    }} catch {{}}
                  }}
                  await supervisor.close().catch(() => {{}});
                }}
                """
            )
            data = _run_bun_script(script)
            self.assertTrue(data["ok"])
            self.assertNotEqual(data["child_pgid"], data["escaped_pgid"])
            self.assertEqual(data["quarantined_slots"], 1)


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
