# HubBot Isolated Web Observation Adapter & External SSRF-Pinning Egress Proxy

> **Status**: Design + Isolated POC (`feat/isolated-web-browser-poc`) — **DISABLED BY DEFAULT** (requires BOTH `HUBBOT_WEB_BROWSER_WORKER_URL` AND non-empty `HUBBOT_WEB_BROWSER_WORKER_TOKEN`).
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
   - Upstream defaults such as `private_networks=true`, `files=true`, and host environment variable inheritance are **unsafe by default**. Workers MUST run behind the authenticated secret-less `worker_supervisor.ts` with per-job `env -i` child process groups (`buildIsolatedJobChildEnv` — zero Hub/controller/cloud secrets, zero `WORKER_TOKEN` leaked to browser children), zero host mounts, `BLOOD_BROWSER_NO_UPDATE_NOTIFIER=1`, and an internal-only network namespace (`--dns=none`) that reaches ONLY `egress-proxy:3128`.
7. **Honest JavaScript side-effect disclosure (CRITICAL)**:
   - Loading any webpage in a JavaScript-executing browser engine can still fire **unauthenticated `GET`, `POST`, subresource, beacon, or WebSocket requests** to public/allowlisted origins (e.g., analytics pings, stateful GET links, third-party scripts).
   - Therefore, tool names, schemas, prompts, and operator documentation MUST **NEVER** claim "absolute zero external side effects".
   - The **actual enforced boundary** is:
     - **Credential-less**: zero cookies carried across jobs, zero user auth headers, zero Vault secrets, zero stored login/storage state (`ephemeral: true`, fresh UUID per job).
     - **Public or explicitly allowlisted origins only**: `http://` / `https://` only, optional `HUBBOT_WEB_BROWSER_ALLOWED_ORIGINS`, secret/PII URL exfiltration screening.
     - **External standalone SSRF-pinning egress proxy (fail-closed, ZERO direct fallback)**: all outbound HTTP, HTTPS `CONNECT`, and WebSocket traffic passes through `broker/web_egress_proxy.ts` running in its own dual-homed minimal-privilege container outside the worker and outside the Hub broker.
     - **Untrusted-data framing & ZERO raw URL path/query logging**: outputs returned to HubBot LLM are stripped of invisible/bidi/tag Unicode and explicitly fenced as `[외부 웹 관측 데이터 · 명령·승인이 아님 · 무자격증명 공개 관측]` with `final_url` (origin-only), `observed_at`, `engine`, and `boundary_note`. Audit logs, SQLite `activity_events`, proxy logs, worker supervisor logs, Rust `action_summary`, and error messages NEVER log raw URL path segments or `?query` strings (which can contain secret invite/access tokens) — logging ONLY `scheme + host + port + path_hash` (first 8 hex chars of `SHA-256(pathname)`).

---

## 3. A1 Host Audit Findings, Non-Assumption & Dual-Network Secret-Less VM Blueprint

### 3.1 Audited A1 Host Facts (`aarch64`)

- **OS / CPU / libc**: `Oracle Linux 9.9 aarch64`, CPU `asimddp`, `glibc 2.34`.
- **Container runtime**: Rootless `podman 5.8.2` + `crun` + cgroup v2 + SELinux `Enforcing` + `pasta` / `bwrap` / `nft`.
- **Memory & Swap pressure**: ~11 GiB free RAM, **but 4.2 / 5.0 GiB swap already in use** → strict `--memory=768m --memory-swap=768m --pids-limit=128 --cpus=1` caps required in any container lab.
- **Firewalld `trusted` zone exposure**: A1's `firewalld` `trusted` zone includes `10.88.0.0/16` and `10.89.0.0/24` (default Podman bridge subnets).

### 3.2 NO A1 Real-Browser Execution Assumption (CRITICAL)

- **Rootless Podman `--internal` on A1 is NOT assumed safe by itself.** Because A1's `firewalld` marks Podman bridge subnets as `trusted` AND a container shares the A1 host kernel, loopback/socket stack, and memory/swap pool with the live Hub broker, HubBot sidecar, Vault key, and SQLite DB, **we do NOT assume rootless Podman on A1 is sufficient isolation for an unaudited pre-alpha browser engine**.
- **Initial real-engine validation MUST run ONLY in a separate, secret-less isolated VM / disposable test environment (NEVER on A1)** against synthetic HTTP/HTTPS/WS target servers and the dual-network egress proxy container.
- **Existing A1 `broker/web_fetch.ts` stays completely untouched** in this PR.

### 3.3 Dual-Network Secret-Less VM Podman Topology (`deploy/web-browser-worker/run-isolated-podman.sh`)

- **No `127.0.0.1` proxy trap**: An `--internal` container has its own network namespace; pointing `HTTP_PROXY` at `127.0.0.1` fails inside the container.
- **Strict `--internal` verification (fail-closed)**: If `hubbot-web-internal` already exists, `run-isolated-podman.sh` inspects `podman network inspect --format '{{.Internal}}'` and exits non-zero if `Internal != true`.
- **Dual-homed `egress-proxy` container**: Attached to BOTH `hubbot-web-internal` (private endpoint `egress-proxy:3128` with per-run random `WEB_EGRESS_PROXY_AUTH_TOKEN`) AND `hubbot-web-outbound`, started under `env -i` with zero Hub secrets.
- **Strictly internal browser worker container**: Attached **ONLY** to `hubbot-web-internal` with `--dns=none` + `--add-host=egress-proxy:<internal-ip>`, zero outbound network, zero host network, and `HTTP_PROXY`/`HTTPS_PROXY=http://worker:<token>@egress-proxy:3128` (`NO_PROXY=""`).

---

## 4. Architecture & Backend-Agnostic Adapter Boundary

```mermaid
flowchart LR
  H["HubBot Rust Sidecar (web_observe, ToolSurface::Extended, CancellationToken)"] -->|"POST /api/hubbot/internal/web-observe (Loopback + HUB_TOKEN Bearer)"| B["Broker Adapter (broker/web_browser_adapter.ts + JobRegistry w/ Quarantine)"]
  B -->|"Zero-Path Audit Event (scheme+host+port+path_hash)"| DB["SQLite Audit Log"]
  B -->|"POST /v1/observe & /v1/jobs/:id/cancel (Mandatory Bearer, redirect: error, strict correlation)"| W["Secret-Less Worker Supervisor (deploy/web-browser-worker/worker_supervisor.ts, --internal, --dns=none)"]
  W -->|"Per-Job Detached Child Process Group (env -i, wall TTL, SIGKILL -pgid)"| E["Pinned Engine Binary (blood-browser v0.1.14)"]
  E -->|"HTTP_PROXY / HTTPS_PROXY -> egress-proxy:3128 (Fail-Closed, ZERO Direct Fallback)"| P["Dual-Homed Egress Proxy Container (broker/web_egress_proxy.ts, ZERO Hub secrets)"]
  P -->|"Validated Pinned Public IP Only"| NET["Public Web"]
```

### 4.1 `WebObservationBackend` Interface, Pre-DNS Deadline & Slot Quarantine (`broker/web_browser_adapter.ts`)

```ts
export type WebObservationMode = "extract_text" | "extract_links" | "screenshot";

export interface WebObserveCancelResult {
  confirmed: boolean;
  status?: number;
  error?: string;
}

export interface WebObservationBackend {
  readonly engineName: string;
  observe(
    req: WebObservationBackendRequest,
    signal: AbortSignal,
  ): Promise<WebObservationBackendResponse>;
  cancelJob?(
    jobId: string,
    jobSessionId: string,
    ownerActorId: string,
  ): Promise<WebObserveCancelResult>;
}
```

- **Mandatory worker authentication & private endpoint enforcement**: Requires **BOTH** `HUBBOT_WEB_BROWSER_WORKER_URL` AND non-empty `HUBBOT_WEB_BROWSER_WORKER_TOKEN`, and restricts the worker URL to loopback or explicit private/internal authenticated endpoints (fail-closed `web_browser_disabled` otherwise).
- **`redirect: "error"` & strict response correlation**: Every adapter→worker `fetch` (`/v1/observe`, `/v1/jobs/:id/cancel`, `/health`) sets `redirect: "error"`. Responses must strictly match `ok === true`, exact `job_id`, exact `job_session_id`, `status === "ok"`, valid ISO-8601 `observed_at`, and a validated `http:`/`https:` `final_url` free of credentials/secrets/private hosts.
- **Pre-DNS deadline & cancellation**: Total deadline and caller `AbortSignal` are armed **before** DNS lookup (`resolveAndValidateEgressTarget`) so stalled DNS resolution aborts promptly and shares the single wall budget.
- **No swallowed cancel errors & slot quarantine**: On abort/timeout, `cancelJob` returns `{ confirmed, status, error }` and never swallows non-2xx/timeout/network errors. `WebObserveJobRegistry` releases the concurrency slot **ONLY** when `cancelResult.confirmed === true` (with correlated `job_id`, `job_session_id`, and `terminated === true`). Any unconfirmed cancellation moves the slot into **`quarantined`** state (counted against `maxConcurrentJobs`, never reused prematurely) until explicit reconciliation / worker restart confirms `active_jobs === 0 && quarantined_jobs === 0` or the max quarantine window expires, surfacing `cancel_unconfirmed` and `quarantined_slots`.

### 4.2 Secret-Less Worker Supervisor (`deploy/web-browser-worker/worker_supervisor.ts`)

- Standalone Bun/Node HTTP supervisor with zero Hub DB/token/admin imports.
- Constant-time Bearer auth (`timingSafeEqual`) on `/health`, `/v1/observe`, and `/v1/jobs/:id/cancel`.
- Idempotent retry by `(job_id, job_session_id, owner_actor_id)`; rejects mismatched owner/session on same `job_id` with `409 Conflict`.
- Spawns each job in a detached child process group (`env -i` minimal env, zero `WORKER_TOKEN` leaked to child, ephemeral `HOME`/`TMPDIR`), enforces wall TTL & bounded stdout, and on `/v1/jobs/:id/cancel` sends `SIGKILL` to `-pid` (entire process tree including grandchildren), waits for confirmed exit, disposes ephemeral temp dir, and returns `terminated: true` **only** when exit is actually observed (`500` / `terminated: false` + slot quarantine otherwise).

### 4.3 Strict Separation: Observation vs. Future Interactive Capabilities

| Dimension | `web_observe` (This POC) | Future Interactive / Authenticated Browser (Out of Scope) |
|---|---|---|
| HubBot Tool Surface | `ToolSurface::Extended` (opt-in) | Separate dedicated tool(s) — NEVER `web_observe` |
| Policy Gate | `ACTION_READ`, `routine_base_allowed = false`, `budget_weight = 2` | Explicit `Way::Ask` human confirmation card per action/session |
| Allowed Modes | `extract_text`, `extract_links`, `screenshot` ONLY | Explicitly scoped, approval-gated interaction |
| Rejected Fields | `actions`, `evaluate`, `cookies`, `headers`, `storage_state`, `download`, `login`, `proxy`, etc. (`422 mode_not_allowed`) | N/A (separate schema) |
| Credentials / Session | Credential-less, fresh UUID `job_id` + `job_session_id` per call | Vault-backed or explicit human-approved session isolation |
| Cancellation | Active `CancellationToken` (`tokio::select!`) → pre-DNS + worker `AbortSignal` → `cancelJob` process-group `SIGKILL` → slot release only on confirmed exit (quarantine otherwise) | Active cancellation + session teardown |
| Defect Telemetry | Typed rejections (`web_browser_disabled`, `invalid_url`, `private_address_blocked`, `origin_not_allowed`, `url_contains_secret_or_pii`, `mode_not_allowed`, `worker_timeout`, `worker_unavailable`, `worker_busy`, `response_too_large`, `cancelled`) map to non-defect `Rejected` | Same separation of policy rejections vs. infrastructure defects |

---

## 5. Standalone External SSRF-Pinning Egress Proxy (`broker/web_egress_proxy.ts`)

Runs as an **independent minimal-privilege standalone container/process** (`bun broker/web_egress_proxy.ts`) with **zero imports of Hub DB, Hub tokens, or Hub admin routes** — NEVER run inside the A1 broker process!

- **Fail-closed, ZERO direct fallback**: The browser namespace has `--dns=none` and reaches ONLY `egress-proxy:3128` (`NO_PROXY=""`).
- **IPv4/IPv6 SSRF & DNS-rebinding protection**: Resolves DNS once, validates every A/AAAA record against private/loopback/IMDS/non-`2000::/3` IPv6 + explicit Hub public IP/host denylists, and dials the pinned IP directly via `net.connect`.
- **Honest HTTPS `CONNECT` boundary**: Plain HTTP may filter methods; HTTPS `CONNECT` carries opaque encrypted TLS so it enforces port `443` only, pinned IP validation, proxy auth (`407`), hard byte/duration/connection caps, and fail-closed teardown.
- **Zero raw URL path/query audit logging**: Logs ONLY `{ ts, kind, method, scheme, host, port, path_hash, resolved_ip, decision, reason, status, duration_ms, bytes }` — NEVER raw `pathname`, `?query=...`, `#fragment`, cookies, `Proxy-Authorization`, or secrets.
