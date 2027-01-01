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
3. **Workers are NOT a security sandbox**: Upstream worker processes do not provide an OS-level security sandbox against malicious HTML/JS/CSS/image payloads. Isolation MUST be enforced externally via separate VM / kernel boundaries, separate per-job container PID/mount/network/cgroup namespaces, minimal-privilege standalone egress proxy, read-only rootfs, dropped capabilities, cgroup caps, and zero secret inheritance.
4. **Upstream CodeQL coverage gap**: Upstream CodeQL workflows do **NOT** analyze the Blood browser engine itself.
5. **What SHA-256 pinning proves (and does NOT prove)**: Verifying `sha256:f3b0df5dc4b78b1e15170cfdef8dfdad90ca0632b6ed51c59e82dc6a634d992d` proves **download artifact integrity only** (matching the audited release binary). It does **NOT** prove upstream supply-chain security, absence of memory-safety bugs, or browser engine safety.
6. **Dangerous upstream `serve` / CDP defaults & mandatory supervisor separation**:
   - Unauthenticated `serve` and CDP endpoints MUST NEVER be exposed on host or LAN interfaces.
   - Upstream defaults such as `private_networks=true`, `files=true`, and host environment variable inheritance are **unsafe by default**.
   - **`worker_supervisor.ts` MUST NEVER share a UID/PID/network namespace with `blood-browser`!** The browser image (`Containerfile`) contains ONLY pinned `blood-browser v0.1.14` + `NOTICES.txt` (NO Bun, NO supervisor, NO `WORKER_TOKEN`, NO listening port). Every job runs in its own fresh ephemeral container via `PodmanPerJobContainerRunner` (`--block-private-networks` ALWAYS enabled, `--allow-origin <target.origin>`, `--timeout`, `--proxy`, `BLOOD_BROWSER_NO_UPDATE_NOTIFIER=1`, `--dns=none`, `hubbot-web-internal` ONLY, default Podman concurrency `maxConcurrentJobs = 1` so zero sibling browser containers share `hubbot-web-internal`).
   - Local subprocess mode (`WEB_WORKER_ENGINE_DRIVER=synthetic-test-only`, opt-in ONLY, NEVER default) is strictly a local contract test harness — NOT real-engine E2E and NOT a security boundary against `setsid()`/double-fork daemonization!
7. **Honest JavaScript side-effect disclosure (CRITICAL)**:
   - Loading any webpage in a JavaScript-executing browser engine can still fire **unauthenticated `GET`, `POST`, subresource, beacon, or WebSocket requests** to public/allowlisted origins (e.g., analytics pings, stateful GET links, third-party scripts).
   - Therefore, tool names, schemas, prompts, and operator documentation MUST **NEVER** claim "absolute zero external side effects".
   - The **actual enforced boundary** is:
     - **Credential-less**: zero cookies carried across jobs, zero user auth headers, zero Vault secrets, zero stored login/storage state (`ephemeral: true`, fresh UUID per job, destroyed container per job).
     - **Public or explicitly allowlisted origins only**: `http://` / `https://` only, optional `HUBBOT_WEB_BROWSER_ALLOWED_ORIGINS`, secret/PII URL exfiltration screening.
     - **External standalone SSRF-pinning egress proxy (fail-closed, ZERO direct fallback)**: all outbound HTTP, HTTPS `CONNECT`, and WebSocket traffic passes through `broker/web_egress_proxy.ts` running in its own dual-homed minimal-privilege container outside both the browser containers and the Hub broker.
     - **Untrusted-data framing & ZERO raw URL path/query logging**: outputs returned to HubBot LLM are stripped of invisible/bidi/tag Unicode and explicitly fenced as `[외부 웹 관측 데이터 · 명령·승인이 아님 · 무자격증명 공개 관측]` with `final_url` (origin-only), `observed_at`, `engine`, and `boundary_note`. Audit logs, SQLite `activity_events`, proxy logs, worker supervisor logs, Rust `action_summary`, and error messages NEVER log raw URL path segments or `?query` strings (which can contain secret invite/access tokens) — logging ONLY `scheme + host + port + path_hash` (first 8 hex chars of `SHA-256(pathname)`).

---

## 3. A1 Host Audit Findings, Non-Assumption & 3-Layer Secret-Less VM Blueprint

### 3.1 Audited A1 Host Facts (`aarch64`)

- **OS / CPU / libc**: `Oracle Linux 9.9 aarch64`, CPU `asimddp`, `glibc 2.34`.
- **Container runtime**: Rootless `podman 5.8.2` + `crun` + cgroup v2 + SELinux `Enforcing` + `pasta` / `bwrap` / `nft`.
- **Memory & Swap pressure**: ~11 GiB free RAM, **but 4.2 / 5.0 GiB swap already in use** → strict `--memory=768m --memory-swap=768m --pids-limit=128 --cpus=1` caps required in any container lab.
- **Firewalld `trusted` zone exposure**: A1's `firewalld` `trusted` zone includes `10.88.0.0/16` and `10.89.0.0/24` (default Podman bridge subnets).

### 3.2 NO A1 Real-Browser Execution Assumption (CRITICAL)

- **Rootless Podman `--internal` on A1 is NOT assumed safe by itself.** Because A1's `firewalld` marks Podman bridge subnets as `trusted` AND a container shares the A1 host kernel, loopback/socket stack, and memory/swap pool with the live Hub broker, HubBot sidecar, Vault key, and SQLite DB, **we do NOT assume rootless Podman on A1 is sufficient isolation for an unaudited pre-alpha browser engine**.
- **Initial real-engine validation MUST run ONLY in a separate, secret-less isolated VM / disposable test environment (NEVER on A1)** against synthetic HTTP/HTTPS/WS target servers and the 3-layer Podman topology.
- **Existing A1 `broker/web_fetch.ts` stays completely untouched** in this PR.

### 3.3 Strict 3-Layer Isolated-VM Topology (`deploy/web-browser-worker/run-isolated-podman.sh`)

- **No `127.0.0.1` proxy trap**: An `--internal` container has its own network namespace; pointing `HTTP_PROXY` at `127.0.0.1` fails inside the container.
- **Strict `--internal` verification (fail-closed)**: If `hubbot-web-internal` already exists, `run-isolated-podman.sh` inspects `podman network inspect --format '{{.Internal}}'` and exits non-zero if `Internal != true`.
- **Layer 1 (`worker_supervisor.ts` controller — outside every browser container)**: Runs in a dedicated controller UID/namespace on the isolated VM, holds `WORKER_TOKEN`, is NEVER attached to `hubbot-web-internal`, and spawns ephemeral per-job browser containers via `PodmanPerJobContainerRunner`.
- **Layer 2 (`egress-proxy` container — dual-homed bridge)**: Attached to BOTH `hubbot-web-internal` (private endpoint `egress-proxy:3128` with per-run random `WEB_EGRESS_PROXY_AUTH_TOKEN`) AND `hubbot-web-outbound`, started under `env -i` with zero Hub secrets.
- **Layer 3 (Ephemeral per-job `blood-browser v0.1.14` container)**: Minimal secret-less single-job image (`Containerfile`, `USER 65534:65534`, NO Bun, NO `worker_supervisor.ts`, NO `WORKER_TOKEN`, NO listening port) attached **ONLY** to `hubbot-web-internal` (`--dns=none`, `--add-host=egress-proxy:<internal-ip>`, unique `--label hubbot.web_worker=1`, `--label hubbot.job_id=<id>`, `--label hubbot.job_session_id=<sid>`, `--cidfile <metaDir>/container.cid` outside `/out`, separate PID/mount/network/cgroup namespace per job, destroyed on completion/cancel/error/TTL via `podman kill --signal SIGKILL` + `podman rm -f` + explicit container-absence proof via `podman container exists` exit `1` without daemon error AND empty `podman ps -aq --filter label=hubbot.job_id=<id>` exit `0`; exit `125` / daemon error / timeout fails closed to `quarantined`!).

---

## 4. Architecture & Backend-Agnostic Adapter Boundary

```mermaid
flowchart LR
  H["HubBot Rust Sidecar (web_observe, ToolSurface::Extended, CancellationToken)"] -->|"POST /api/hubbot/internal/web-observe (Loopback + HUB_TOKEN Bearer)"| B["Broker Adapter (broker/web_browser_adapter.ts + JobRegistry w/ Quarantine)"]
  B -->|"Zero-Path Audit Event (scheme+host+port+path_hash)"| DB["SQLite Audit Log"]
  B -->|"POST /v1/observe & /v1/jobs/:id/cancel (Mandatory Bearer, redirect: error, strict correlation)"| W["Layer 1: Worker Supervisor (worker_supervisor.ts, separate controller UID/NS, NEVER on internal net)"]
  W -->|"PodmanPerJobContainerRunner (podman run --rm --label hubbot.job_id --cidfile --network hubbot-web-internal --dns=none, cgroup SIGKILL + container exists & ps proof)"| E["Layer 3: Ephemeral Per-Job Container (blood-browser v0.1.14 ONLY, NO Bun/supervisor/token, USER 65534)"]
  E -->|"--proxy + HTTP_PROXY/HTTPS_PROXY -> egress-proxy:3128 (Fail-Closed, ZERO Direct Fallback)"| P["Layer 2: Dual-Homed Egress Proxy Container (broker/web_egress_proxy.ts, ZERO Hub secrets)"]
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

### 4.2 Exact `blood-browser v0.1.14` CLI Adapter & Per-Job Container Supervisor (`deploy/web-browser-worker/worker_supervisor.ts`)

- Standalone Layer-1 controller with zero Hub DB/token/admin imports; runs **outside** every browser container namespace/UID.
- Constant-time Bearer auth (`timingSafeEqual`) on `/health`, `/v1/observe`, and `/v1/jobs/:id/cancel`.
- Exact `v0.1.14` CLI mapping (`buildBloodBrowserV0114Command` + `parseBloodBrowserV0114Output`, verified against `pkg/app/cli.blood`, `pkg/app/api.blood`, `pkg/extract/extract.blood`, `pkg/net/policy.blood`, and `pkg/netio/conn.blood`):
  - **`--block-private-networks` ALWAYS enabled + `--allow-origin <target.origin>` (strict single-origin POC boundary)**:
    - `extract_text` → `markdown <url> --block-private-networks --allow-origin <origin> --timeout <ms> [--proxy <url>] --json`
    - `extract_links` → `links <url> --block-private-networks --allow-origin <origin> --timeout <ms> [--proxy <url>] --json` (parses `v0.1.14` `extract.Link` `{ url, text, rel, internal }` into bounded `{ href, text }[]`, filtering `http:`/`https:` only!)
    - `screenshot` → `screenshot <url> -o /out/screenshot.json --format png --block-private-networks --allow-origin <origin> --timeout <ms> [--proxy <url>] --json` (validates regular file via `lstat` non-symlink + `O_NOFOLLOW`, strict `status` in `200..=299`, `content_type: "image/png"`, 8-byte PNG magic, and `<= 512 KiB` decoded PNG cap; under rootless Podman passes `--userns=keep-id:uid=65534,gid=65534` while keeping host `outDir` strictly `0700`!)
    - **Strict HTTP status enforcement across ALL 3 modes (zero body-string unblock bypass)**: `parseBloodBrowserV0114Output` requires an integer `status` in `200..=299` on every `--json` envelope (`extract_text`, `extract_links`, and `screenshot`) BEFORE trusting any body/links/PNG. `status === 403` ALWAYS fails closed with HTTP `422` (`private_address_blocked`, `upstream_status: 403`) without inspecting body text, and any other non-2xx or missing status ALWAYS fails closed with HTTP `502` (`upstream_http_error`).
    - **Honest single-origin POC trade-off**: Adding `--allow-origin <parsed.origin>` alongside `--block-private-networks` enforces a strict single-origin POC boundary inside `blood-browser` (`pkg/net/policy.blood:123` `origin_allowed` + `pkg/app/cli.blood:249-251` `allow_file = false`): cross-origin redirects and cross-origin subresources/CDNs are refused in this POC mode.
  - **Pre-spawn literal IP/local-host pre-check (`validateObserveRequest`)**: Before spawning any container, `worker_supervisor.ts` rejects literal private/loopback/link-local/IMDS/RFC1918/CGNAT/ULA/reserved IPv4 & IPv6 addresses (including normalized hex/octal/integer and `::ffff:` IPv4-mapped forms) plus `localhost`/`*.localhost`/`*.local`/`*.internal`/`*.home.arpa` with HTTP `422 private_address_blocked` (zero container spawns).
  - **Constrained Single-Host Public-IP Pin (`HUBBOT_WEB_CONSTRAINED_HOST_PIN` / `constrainedHostPins` / `constrainedHostPinResolver`)**:
    - In upstream `blood-browser v0.1.14` (`pkg/netio/conn.blood:132, 207-216, 385-390`), whenever `--block-private-networks` (`allow_private = false`) is set with `--proxy`, the engine runs `.AskTarget` in-container DNS resolution and checks `is_public(a)` (`pkg/net/policy.blood`) **before** dialing `egress-proxy:3128` (and then sends the **hostname**, not the `.AskTarget` IP, to the proxy). Under `--dns=none`, arbitrary hostnames therefore fail with exit `4` `dns_failed`.
    - Because `--block-private-networks` MUST NEVER be removed (`--allow-origin` is not equivalent to a private/IP boundary, and `--internal` alone does not prevent same-network peer/proxy access), Layer 1 keeps `--block-private-networks`, `--allow-origin <origin>`, and `--dns=none` 100% intact and injects **ONLY** `--add-host=<target_host>:<verified_public_ip>` for an exact matching target domain whose pinned IP passes strict `isStrictlyPublicIp()` (matching `pkg/net/policy.blood` `V4_BLOCKS` & `is_public_v6`, failing closed on any private/IMDS/TEST-NET/reserved IP).
    - In the disposable synthetic smoke lab, `HUBBOT_WEB_CONSTRAINED_HOST_PIN=synth.example=198.51.101.1` binds `synth.example` to an unroutable public-form IP (proven `ENETUNREACH` by direct socket probe inside `--internal`), while `egress-proxy` routes `synth.example` over `hubbot-web-synth-egress`.
    - In a future isolated non-synthetic VM deployment, the same mechanism extends cleanly via `constrainedHostPinResolver`: the external pre-resolver / egress-proxy resolves **ONLY** the requested target hostname once outside the container, verifies every returned IP is strictly public and non-Hub, and injects that single verified public IP via `--add-host=<target_host>:<verified_public_ip>` — keeping zero arbitrary DNS inside the container (`--dns=none`), `--block-private-networks`, and `--allow-origin` all preserved!
  - **Zero sibling-worker lateral movement**: Podman driver defaults `maxConcurrentJobs` to `1` (`DEFAULT_PODMAN_MAX_CONCURRENT_JOBS = 1`) when `WORKER_MAX_CONCURRENT_JOBS` is unset, ensuring at most ONE ephemeral browser container + `egress-proxy` ever exist on `hubbot-web-internal` simultaneously.
  - Environment always sets `BLOOD_BROWSER_NO_UPDATE_NOTIFIER=1`, `NO_PROXY=""`, `HTTP_PROXY`/`HTTPS_PROXY`, and **ZERO `WORKER_TOKEN`** or Hub secrets.
- Default production runner: **`PodmanPerJobContainerRunner`** (`WEB_WORKER_ENGINE_DRIVER=podman-blood-browser-v0.1.14`). Each job is registered in `activeJobs` BEFORE invoking `podman run` and gets a fresh ephemeral container with its own PID/mount/network/cgroup namespace, unique labels (`hubbot.web_worker=1`, `hubbot.job_id=<jobId>`, `hubbot.job_session_id=<sessionId>`), and out-of-band `--cidfile <perJobMetaDir>/container.cid` (strictly outside `/out` so the browser container cannot tamper with it). On startup, `reconcileOrphanContainersOnStartup()` lists `podman ps -aq --filter label=hubbot.web_worker=1`, kills/removes any leftover containers from a prior supervisor crash, and fails closed into startup quarantine (`/health` HTTP `503` + refuses new `/v1/observe` jobs) if the daemon errors or orphans remain. On EVERY completion, error, cancel, timeout, or oversized path, the supervisor NEVER releases the slot or deletes the session until `confirmPodmanContainerAbsent(containerName, jobId, cid?)` explicitly returns `'absent'` (`podman container exists` exits `1` without daemon/permission/storage/exec stderr for both `name` and `cid` AND `podman ps -aq --filter label=hubbot.job_id=<jobId>` exits `0` with empty stdout). Exit `0`, exit `125`, any other non-zero exit, daemon stderr, spawn error, or timeout returns `'exists'` / `'unknown'` and quarantines the slot fail-closed (exposed as `quarantined_jobs` on `/health`).
- Explicit test-only driver (`WEB_WORKER_ENGINE_DRIVER=synthetic-test-only`, NEVER default): strictly for local contract tests without Podman; explicitly NOT real-engine E2E and NOT a security boundary against `setsid()` daemonization.

### 4.3 Strict Separation: Observation vs. Future Interactive Capabilities

| Dimension | `web_observe` (This POC) | Future Interactive / Authenticated Browser (Out of Scope) |
|---|---|---|
| HubBot Tool Surface | `ToolSurface::Extended` (opt-in) | Separate dedicated tool(s) — NEVER `web_observe` |
| Policy Gate | `ACTION_READ`, `routine_base_allowed = false`, `budget_weight = 2` | Explicit `Way::Ask` human confirmation card per action/session |
| Allowed Modes | `extract_text`, `extract_links`, `screenshot` ONLY | Explicitly scoped, approval-gated interaction |
| Rejected Fields | `actions`, `evaluate`, `cookies`, `headers`, `storage_state`, `download`, `login`, `proxy`, etc. (`422 mode_not_allowed`) | N/A (separate schema) |
| Credentials / Session | Credential-less, fresh UUID `job_id` + `job_session_id` + fresh ephemeral container per call | Vault-backed or explicit human-approved session isolation |
| Cancellation | Active `CancellationToken` (`tokio::select!`) → pre-DNS + worker `AbortSignal` → `cancelJob` per-job container cgroup `SIGKILL` + `rm -f` + explicit `container exists` (exit `1`) & `ps -aq --filter label=hubbot.job_id` (exit `0` empty) proof → slot release only on `'absent'` (quarantine on `'exists'`/`'unknown'`/exit `125`) | Active cancellation + session teardown |
| Defect Telemetry | Typed rejections (`web_browser_disabled`, `invalid_url`, `private_address_blocked`, `origin_not_allowed`, `url_contains_secret_or_pii`, `mode_not_allowed`, `worker_timeout`, `worker_unavailable`, `worker_busy`, `response_too_large`, `cancelled`) map to non-defect `Rejected` | Same separation of policy rejections vs. infrastructure defects |

---

## 5. Standalone External SSRF-Pinning Egress Proxy (`broker/web_egress_proxy.ts`)

Runs as an **independent minimal-privilege standalone container/process** (`bun broker/web_egress_proxy.ts`) with **zero imports of Hub DB, Hub tokens, or Hub admin routes** — NEVER run inside the A1 broker process!

- **Fail-closed, ZERO direct fallback**: Browser containers have `--dns=none` and reach ONLY `egress-proxy:3128` (`NO_PROXY=""`).
- **IPv4/IPv6 SSRF & DNS-rebinding protection**: Resolves DNS once, validates every A/AAAA record against private/loopback/IMDS/non-`2000::/3` IPv6 + explicit Hub public IP/host denylists, and dials the pinned IP directly via `net.connect`.
- **Honest HTTPS `CONNECT` boundary**: Plain HTTP may filter methods; HTTPS `CONNECT` carries opaque encrypted TLS so it enforces port `443` only, pinned IP validation, proxy auth (`407`), hard byte/duration/connection caps, and fail-closed teardown.
- **Zero raw URL path/query audit logging**: Logs ONLY `{ ts, kind, method, scheme, host, port, path_hash, resolved_ip, decision, reason, status, duration_ms, bytes }` — NEVER raw `pathname`, `?query=...`, `#fragment`, cookies, `Proxy-Authorization`, or secrets.

---

## 6. Honest VM Verification Checklist (Mandatory Before Any Real-Engine Sign-Off)

> **CRITICAL HONESTY GATE**: Passing local synthetic / fake-Podman tests proves the **supervisor, proxy, and adapter contract ONLY** — it does **NOT** certify real execution readiness, rootless container filesystem/SELinux compatibility, or `blood-browser` engine safety. **Execution on A1 remains STRICTLY FORBIDDEN.**

Before any real-engine sign-off in a **separate, secret-less isolated `linux/arm64` VM** (NEVER A1), an operator MUST verify ALL of the following against the live rootless Podman runtime:

1. **Real single-origin HTTPS/TLS (`CONNECT` + TLS verification) — EXPLICIT OPEN GATE LIMITATION**:
   - **Not yet verified in disposable HTTP synthetic smoke**: Real single-origin HTTPS/TLS (`egress-proxy` `CONNECT` tunneling + `blood-browser v0.1.14`'s custom TLS stack and certificate verification against an HTTPS synthetic target) has **NOT** yet been exercised in the disposable HTTP synthetic smoke and remains an explicit open limitation for the overall gate before any production sign-off.
2. **Rootless `UID 65534` write permission on `/out`**:
   - Confirm the host per-job `outDir` (`chmod 0700` owned by the rootless controller UID) is writable by container `--user 65534:65534` using `--userns=keep-id:uid=65534,gid=65534` on `screenshot` mode under rootless Podman UID mapping + SELinux `:Z` relabeling so `screenshot -o /out/screenshot.json --format png --json` writes a host-readable JSON envelope containing verified PNG bytes without `EACCES` while keeping `<perJobMetaDir>/container.cid` outside `/out` and unreadable/unwritable to the container.
3. **`network Internal=true` live enforcement**:
   - Confirm `podman network inspect --format '{{.Internal}}' hubbot-web-internal` returns `true`.
   - Confirm inside a live Layer-3 container (`--network hubbot-web-internal --dns=none`) that direct TCP/UDP/DNS egress fails closed (zero route to internet or VM loopback/metadata) while proxied requests through `egress-proxy:3128` succeed for allowed public targets and fail closed (`403` -> supervisor `422`) for private/loopback/IMDS/DNS-rebind targets.
4. **Pinned image digest & binary provenance verification**:
   - Record and pin the built Layer-3 and Layer-2 image digests (`@sha256:...`, zero `:latest` tags).
   - Verify the Layer-3 image contains ONLY the SHA-256 verified `blood-browser v0.1.14` binary (`sha256:f3b0df5dc4b78b1e15170cfdef8dfdad90ca0632b6ed51c59e82dc6a634d992d`) + `NOTICES.txt` (NO Bun, NO `worker_supervisor.ts`, NO `WORKER_TOKEN`, NO listening port).
5. **Live container termination proof & startup orphan reconciliation**:
   - Verify real `podman container exists <name>` returns `0` while running, `1` (clean stderr) after removal, and `125` on daemon/permission outage (triggering supervisor `quarantined_jobs` instead of false `terminated: true`).
   - Verify cgroup `SIGKILL` + `rm -f` destroys `setsid()`-escaped descendants inside a live container and that restarting `worker_supervisor.ts` after a simulated `SIGKILL` crash reaps all `label=hubbot.web_worker=1` orphans on startup.
