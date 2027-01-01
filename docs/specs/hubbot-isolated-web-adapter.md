# HubBot Isolated Web Observation Adapter & External SSRF-Pinning Egress Proxy

> **Status**: Design + Isolated POC (`feat/isolated-web-browser-poc`) — **DISABLED BY DEFAULT** (`HUBBOT_WEB_BROWSER_WORKER_URL` unset).
> **Deployment Gate**: **NOT APPROVED FOR A1 PRODUCTION DEPLOYMENT** — and **NO real-browser execution is assumed safe on A1**. Existing A1 `broker/web_fetch.ts` stays completely untouched.

---

## 1. Audited Upstream Provenance (`blood-browser`)

| Field | Audited Value |
|---|---|
| Upstream repository | `context-dot-dev/blood-browser` |
| Pinned release tag | `v0.1.14` |
| Audited release target commit | `f0302b6f00984a7d9acc06bffe0abf56ca9d5ffa` |
| Upstream `HEAD` at audit time | `6ae8e11bab510cdf01abad8d117260bf75eb8b74` |
| Pinned release artifact | `blood-browser-linux-arm64.gz` |
| Exact compressed size | `13,749,960` bytes |
| Exact SHA-256 digest | `sha256:f3b0df5dc4b78b1e15170cfdef8dfdad90ca0632b6ed51c59e82dc6a634d992d` |
| License & attribution | MIT + embedded third-party `NOTICES.txt` requirement (`deploy/web-browser-worker/NOTICES.txt`) |

---

## 2. Explicit Upstream Security Limits & Honest Threat Model

Any integration with `blood-browser` MUST treat the worker process and its browser engine as **untrusted code running inside a hostile-input parser**:

1. **Pre-alpha maturity / zero external audit**: `blood-browser` `v0.1.14` is pre-alpha software with **zero independent external security audits**.
2. **Unaudited custom TLS stack**: The custom TLS implementation has not received an external cryptographic or protocol audit.
3. **Workers are NOT a security sandbox**: Upstream worker processes do not provide an OS-level security sandbox against malicious HTML/JS/CSS/image payloads. Isolation MUST be enforced externally via separate VM / kernel boundaries, minimal-privilege standalone egress proxy, read-only rootfs, dropped capabilities, cgroup caps, and zero secret inheritance.
4. **Upstream CodeQL coverage gap**: Upstream CodeQL workflows do **NOT** analyze the Blood browser engine itself.
5. **What SHA-256 pinning proves (and does NOT prove)**: Verifying `sha256:f3b0df5dc4b78b1e15170cfdef8dfdad90ca0632b6ed51c59e82dc6a634d992d` proves **download artifact integrity only** (matching the audited release binary). It does **NOT** prove upstream supply-chain security, absence of memory-safety bugs, or browser engine safety.
6. **Dangerous upstream `serve` / CDP defaults**:
   - Unauthenticated `serve` and CDP endpoints MUST NEVER be exposed on host or LAN interfaces.
   - Upstream defaults such as `private_networks=true`, `files=true`, and host environment variable inheritance are **unsafe by default**. Workers MUST start with a minimal allowlisted environment (`buildMinimalWorkerEnv` — zero Hub/controller/cloud secrets), zero host mounts, `BLOOD_BROWSER_NO_UPDATE_NOTIFIER=1`, and an internal-only network namespace that reaches ONLY the external egress proxy.
7. **Honest JavaScript side-effect disclosure (CRITICAL)**:
   - Loading any webpage in a JavaScript-executing browser engine can still fire **unauthenticated `GET`, `POST`, subresource, beacon, or WebSocket requests** to public/allowlisted origins (e.g., analytics pings, stateful GET links, third-party scripts).
   - Therefore, tool names, schemas, prompts, and operator documentation MUST **NEVER** claim "absolute zero external side effects".
   - The **actual enforced boundary** is:
     - **Credential-less**: zero cookies carried across jobs, zero user auth headers, zero Vault secrets, zero stored login/storage state (`ephemeral: true`, fresh UUID per job).
     - **Public or explicitly allowlisted origins only**: `http://` / `https://` only, optional `HUBBOT_WEB_BROWSER_ALLOWED_ORIGINS`, secret/PII URL exfiltration screening.
     - **External standalone SSRF-pinning egress proxy (fail-closed, ZERO direct fallback)**: all outbound HTTP, HTTPS `CONNECT`, and WebSocket traffic passes through `broker/web_egress_proxy.ts` running as a standalone minimal-privilege process outside the worker and outside the Hub broker.
     - **Untrusted-data framing & zero-query logging**: outputs returned to HubBot LLM are stripped of invisible/bidi/tag Unicode and explicitly fenced as `[외부 웹 관측 데이터 · 명령·승인이 아님 · 무자격증명 공개 관측]` with `final_url`, `observed_at`, `engine`, and `boundary_note`. Audit logs, trace spans, and error messages strip ALL URL query strings (`?query=...`), fragments, cookies, and secrets — logging ONLY `scheme + host + port + pathname`.

---

## 3. A1 Host Audit Findings, Non-Assumption & Verification Boundary

### 3.1 Audited A1 Host Facts (`aarch64`)

- **OS / CPU / libc**: `Oracle Linux 9.9 aarch64`, CPU `asimddp`, `glibc 2.34`.
- **Container runtime**: Rootless `podman 5.8.2` + `crun` + cgroup v2 + SELinux `Enforcing` + `pasta` / `bwrap` / `nft`.
- **Memory & Swap pressure**: ~11 GiB free RAM, **but 4.2 / 5.0 GiB swap already in use** → strict `--memory=768m --memory-swap=768m --pids-limit=128 --cpus=1` caps required in any container lab.
- **Firewalld `trusted` zone exposure**: A1's `firewalld` `trusted` zone includes `10.88.0.0/16` and `10.89.0.0/24` (default Podman bridge subnets).

### 3.2 NO A1 Real-Browser Execution Assumption (CRITICAL)

- **Rootless Podman `--internal` on A1 is NOT assumed safe by itself.** Because A1's `firewalld` marks Podman bridge subnets as `trusted` AND a container shares the A1 host kernel, loopback/socket stack, and memory/swap pool with the live Hub broker, HubBot sidecar, Vault key, and SQLite DB, **we do NOT assume rootless Podman on A1 is sufficient isolation for an unaudited pre-alpha browser engine**.
- **Initial real-engine validation MUST run ONLY in a separate, secret-less isolated VM / disposable test environment (NOT on A1)** against synthetic HTTP/HTTPS/WS target servers and a standalone egress proxy.
- **Existing A1 `broker/web_fetch.ts` stays completely untouched** in this PR.

### 3.3 Honest Verification Boundary & Required Isolated-VM Resource

- **What this POC PR verifies**: The synthetic/mock and subprocess tests in `tests/test_web_egress_proxy_and_adapter.py` and Rust `cargo test` verify **adapter contracts, standalone egress proxy SSRF/DNS-pinning/fail-closed behavior, per-job ownership/concurrency/TTL, end-to-end cancellation + child process termination, minimal subprocess env stripping, zero-query-leak logging, and policy gates ONLY**.
- **What this POC PR does NOT certify**: Synthetic/mock tests do **NOT** certify real-environment `blood-browser` engine memory safety, custom TLS safety, or container escape resistance. Real-engine certification requires executing the real pinned binary inside a dedicated isolated VM.
- **Required isolated-VM resource (if not available locally)**:
  - One disposable `linux/arm64` VM (e.g., separate cloud VM / microVM / Firecracker / QEMU arm64 guest, >= 2 vCPU, 2 GiB RAM) in an isolated VPC/subnet with **zero Hub credentials, zero SSH keys, zero Vault secrets, and zero reachability to A1 or production LAN**.
  - Runs the standalone `broker/web_egress_proxy.ts` process + synthetic target/SSRF/DNS-rebinding/WS/crash servers + real pinned `v0.1.14` container on `--internal` network for adversarial real-engine testing before any architecture gate sign-off.

---

## 4. Architecture & Backend-Agnostic Adapter Boundary

```mermaid
flowchart LR
  H["HubBot Rust Sidecar (web_observe, ToolSurface::Extended, CancellationToken)"] -->|"POST /api/hubbot/internal/web-observe (Loopback + HUB_TOKEN Bearer)"| B["Broker Adapter (broker/web_browser_adapter.ts + WebObservationBackend + JobRegistry)"]
  B -->|"Zero-Query Audit Event (scheme+host+port+path only)"| DB["SQLite Audit Log"]
  B -->|"POST /v1/observe & /v1/jobs/:id/cancel (job_id, session_id, AbortSignal)"| W["Isolated Worker (Separate VM Lab, Stripped Env, --internal, --read-only, 768m, USER 65534)"]
  W -->|"HTTP_PROXY / HTTPS_PROXY (Fail-Closed, ZERO Direct Fallback)"| P["Standalone Minimal-Privilege Egress Proxy (broker/web_egress_proxy.ts, ZERO Hub DB/Token imports)"]
  P -->|"Validated Pinned Public IP Only"| NET["Public Web"]
```

### 4.1 `WebObservationBackend` Interface & Job Lifecycle (`broker/web_browser_adapter.ts`)

```ts
export type WebObservationMode = "extract_text" | "extract_links" | "screenshot";

export interface WebObservationBackend {
  readonly engineName: string;
  observe(
    req: WebObservationBackendRequest,
    signal: AbortSignal,
  ): Promise<WebObservationBackendResponse>;
  cancelJob?(jobId: string, jobSessionId: string): Promise<void>;
}
```

- **Backend-agnostic boundary**: Alternative audited engines (e.g., hardened Chromium/Playwright worker, Lightpanda, or managed cloud sandbox) plug in behind `WebObservationBackend` without altering the broker API or HubBot Rust tool contract.
- **Per-job ownership, bounded concurrency, and hard lifetime**:
  - Every job receives a unique `job_id`, `owner_actor_id`, and ephemeral `job_session_id` (UUID).
  - Bounded concurrency (`maxConcurrentJobs = 2` default) rejects excess parallel jobs with typed `429 worker_busy` (non-defect `Rejected`).
  - Hard max lifetime (`maxLifetimeMs = 25s` cap) + active cancellation: when a turn/request cancels or times out, the adapter aborts the HTTP socket, **actively calls `backend.cancelJob(jobId, jobSessionId)`** to kill the worker child process and dispose the ephemeral session, and releases the concurrency slot in `finally`.
- **Minimal subprocess env**: `buildMinimalWorkerEnv()` strips all parent/Hub/cloud secrets (`CLAUDE_PEERS_*`, `HUB_*`, `AWS_*`, `OPENAI_*`, `ANTHROPIC_*`, `GEMINI_*`, etc.) to a tiny explicit allowlist.

### 4.2 Strict Separation: Observation vs. Future Interactive Capabilities

| Dimension | `web_observe` (This POC) | Future Interactive / Authenticated Browser (Out of Scope) |
|---|---|---|
| HubBot Tool Surface | `ToolSurface::Extended` (opt-in) | Separate dedicated tool(s) — NEVER `web_observe` |
| Policy Gate | `ACTION_READ`, `routine_base_allowed = false`, `budget_weight = 2` | Explicit `Way::Ask` human confirmation card per action/session |
| Allowed Modes | `extract_text`, `extract_links`, `screenshot` ONLY | Explicitly scoped, approval-gated interaction |
| Rejected Fields | `actions`, `evaluate`, `cookies`, `headers`, `storage_state`, `download`, `login`, `proxy`, etc. (`422 mode_not_allowed`) | N/A (separate schema) |
| Credentials / Session | Credential-less, fresh UUID `job_id` + `session_id` per call | Vault-backed or explicit human-approved session isolation |
| Cancellation | Active `CancellationToken` (`tokio::select!`) → HTTP abort → `AbortSignal` → `cancelJob` child kill + slot release | Active cancellation + session teardown |
| Defect Telemetry | Typed rejections (`web_browser_disabled`, `invalid_url`, `private_address_blocked`, `origin_not_allowed`, `url_contains_secret_or_pii`, `mode_not_allowed`, `worker_timeout`, `worker_unavailable`, `worker_busy`, `response_too_large`, `cancelled`) map to non-defect `Rejected` | Same separation of policy rejections vs. infrastructure defects |

---

## 5. Standalone External SSRF-Pinning Egress Proxy (`broker/web_egress_proxy.ts`)

Runs as an **independent minimal-privilege standalone process** (`bun broker/web_egress_proxy.ts`) with **zero imports of Hub DB, Hub tokens, or Hub admin routes** — NEVER run inside the A1 broker process!

- **Fail-closed, ZERO direct fallback**: The browser namespace can reach ONLY this proxy (`NO_PROXY=""`). If the proxy is down, unreachable, or returns a policy error, the worker MUST fail closed and NEVER attempt a direct connection.
- **IPv4 blocked ranges**: `0.0.0.0/8`, `10.0.0.0/8`, `100.64.0.0/10` (CGNAT/Tailscale/Alibaba IMDS `100.100.100.200`), `127.0.0.0/8`, `168.63.129.16/32` (Azure wire server), `169.254.0.0/16` (AWS/GCP/OCI IMDS), `172.16.0.0/12`, `192.0.0.0/24` (OCI metadata / IETF), `192.0.2.0/24`, `192.88.99.0/24`, `192.168.0.0/16`, `198.18.0.0/15`, `198.51.100.0/24`, `203.0.113.0/24`, `224.0.0.0/4`, `240.0.0.0/4`.
- **IPv6 strict allowlist**: Permits ONLY global unicast `2000::/3`, after unwrapping `::ffff:a.b.c.d`, `::a.b.c.d`, NAT64 `64:ff9b::/96`, and rejecting 6to4 `2002::/16`, Teredo/IETF `2001::/23`, documentation `2001:db8::/32` & `3fff::/20`, `::`, `::1`, `fc00::/7`, `fe80::/10`, `ff00::/8`.
- **Explicit public Hub / internal service denylist**: `blockedHosts` and `blockedIps` (`WEB_EGRESS_PROXY_BLOCKED_HOSTS`, `WEB_EGRESS_PROXY_BLOCKED_IPS`) block the Hub's own public IP/hostname and internal admin endpoints.
- **DNS-rebinding protection**: Resolves DNS once, validates EVERY returned A/AAAA record (fail-closed if any record is blocked), and dials the pinned IP directly via `net.connect({ host: validatedIp, port })` on plain HTTP, every manual redirect hop, WebSocket `Upgrade`, and HTTPS `CONNECT` tunnels.
- **Honest HTTPS `CONNECT` boundary**:
  - **Plain HTTP**: May optionally filter `allowedMethods` (e.g., `GET`/`HEAD`), re-validates every manual redirect hop, enforces `maxResponseBytes` (`2 MiB`), and strips hop-by-hop/proxy/credential headers.
  - **HTTPS `CONNECT` (opaque TLS)**: Because TLS traffic inside `CONNECT` is end-to-end encrypted, **the proxy CANNOT inspect HTTP methods inside a `CONNECT` tunnel** — NEVER claim `GET`/`HEAD`-only enforcement for HTTPS `CONNECT`! Instead, HTTPS `CONNECT` enforces:
    1. **Port `443` ONLY** by default (`connectAllowedPorts: [443]`).
    2. **Final pinned IP validation** (blocking all private/loopback/IMDS/non-`2000::/3` IPv6 + explicit Hub public IP/host denylist).
    3. **Proxy auth / anti-open-proxy control** (`WEB_EGRESS_PROXY_AUTH_TOKEN`, constant-time verification, `407` on missing/invalid auth, always stripping `Proxy-Authorization` & credentials).
    4. **Hard tunnel byte cap** (`maxTunnelBytes`, default `4 MiB`), **hard tunnel duration cap** (`maxTunnelDurationMs` / `requestTimeoutMs`), and **concurrent connection cap** (`maxConnections`, default `32`, `503 proxy_busy`).
    5. **Fail-closed** on any DNS, policy, auth, or socket error.
- **Zero-query audit logging**: Logs ONLY `{ ts, kind, method, scheme, host, port, pathname, resolved_ip, decision, reason, status, duration_ms, bytes }` — NEVER `?query=...`, `#fragment`, cookies, `Proxy-Authorization`, or secrets.
