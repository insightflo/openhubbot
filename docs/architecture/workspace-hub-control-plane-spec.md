# Workspace-per-Hub Control Plane & Provisioning Prototype Specification (P2)
# 워크스페이스 단위 허브 컨트롤 플레인 · 자동 프로비저닝 프로토타입 설계 명세서

> **Status**: Revised Draft Specification (Approval-Gated · Docs-Only PR)  
> **Scope**: Architecture, mandatory minimal broker SaaS-mode delta, lifecycle state machine, backup/restore contract, pre-benchmark cost envelope, and de-scoped phased prototype plan for hosted OpenHubBot (`openhubbot.com`).  
> **Strict Guardrails**: ZERO runtime code edits in this PR, ZERO live infrastructure changes, and **ZERO modifications to the existing A1 production host**.  
> **References**: [`tenant_context.ts`](../../tenant_context.ts), [`docs/architecture/multi-tenant-hub-core.md`](./multi-tenant-hub-core.md), [`docs/gates/architecture-gate.md`](../gates/architecture-gate.md), [`Dockerfile`](../../Dockerfile), [`scripts/docker-entrypoint.sh`](../../scripts/docker-entrypoint.sh), [`broker/mcp_oauth.ts`](../../broker/mcp_oauth.ts), [`broker/vault.ts`](../../broker/vault.ts), [`docs/security-hardening.md`](../security-hardening.md), [`docs/storage-and-backup.md`](../storage-and-backup.md), [`LICENSE`](../../LICENSE), [`LICENSE-COMMERCIAL.md`](../../LICENSE-COMMERCIAL.md).

---

## 1. Executive Decision: Organization/Workspace-per-Hub vs. Shared-DB Multi-Tenant Rewrite
## 1. 핵심 아키텍처 결정: 조직/워크스페이스 단위 허브 격리 vs. 공용 DB 멀티테넌트 재작성

### 1.1 Grounding in Current Codebase & Live A1 Measurements (현행 코드·실측 근거)

1. **Current Tenant Surface (`tenant_context.ts` & Broker Reality)**:
   - [`tenant_context.ts`](../../tenant_context.ts) is currently a 16-line additive stub exporting `DEFAULT_HUB_ID = "default"` and `resolveHubTenantContext()` returning `{ hubId: "default", ownerUserId: null, planTier: "self_host" }`.
   - The runtime core spans **30,773 lines** in `broker.remote-hub.ts` (~78,000 lines across `broker.remote-hub.ts`, `broker/*.ts`, and `hubbot_*.ts`) plus the compiled Rust `peers-hubbot` sidecar (`services/hubbot-rust/`) managing its own embedded SQLite database (`hubbot-rust.db`).
   - Several tables (`mcp_oauth_clients`, `mcp_oauth_tokens`, `mcp_oauth_codes`, `secret_vault_admin_keys`, `hubbot_briefing_items`) already carry additive `hub_id TEXT NOT NULL DEFAULT 'default'` columns, **but** existing modules still hardcode or default to `"default"`, Vault falls back to plaintext `.vault.key` on disk (`broker/vault.ts:1132-1175`), and Remote MCP `/oauth/authorize` (`broker/mcp_oauth.ts:945-950, 1089`) currently demands raw `HUB_TOKEN`. Therefore, **the existing container CANNOT be deployed "verbatim" for SaaS** — a small, well-bounded **Mandatory Minimal Broker SaaS-Mode Additive Delta** (Section 2.4) is required before Phase 0/1.

2. **Exact A1 Live Baseline (Read-Only cgroup & Storage Audit, 2027-01-01 00:50 KST)**:
   - **Active Workspace Scale (heavy single-workspace workload)**:
     - **42** peers · **20,346** messages · **291** tasks · **338** schedules · **1,876** HubBot jobs.
   - **Disk Footprint (~184 MiB total)**:
     - `peers.db`: **52.93 MiB** + WAL **5.44 MiB**
     - `hubbot-rust.db`: **96.24 MiB**
     - `attachments/`: **29.37 MiB** (102 files)
   - **Systemd cgroup Memory**:
     - `MemoryCurrent`: broker `163,057,664 B` (~**155.5 MiB**) + `peers-hubbot` `166,461,440 B` (~**158.7 MiB**) = **~314 MiB combined**.
     - `MemoryPeak`: broker `225,300,480 B` (~**214.9 MiB**) + `peers-hubbot` `168,300,544 B` (~**160.5 MiB**) = **~375 MiB** sum of individual peaks (**explicit caveat**: arithmetic sum of separate process peaks, **NOT** a measured simultaneous peak; simultaneous container peak MUST be measured via Section 4.4 benchmarks B1–B4).
   - **Hard A1 Host Constraint**:
     - The existing A1 production server currently has **46 GiB** disk available and **4.6 GiB of swap already in use**.
     - **Hard Policy**: **NEVER treat the existing A1 production server as a SaaS host or benchmark target.** All prototypes, benchmarks, and hosted workspaces MUST run on dedicated clean compute nodes with swap disabled for workspace containers.

### 1.2 Architectural Comparison & Honest Trust Boundary Assessment

| Dimension | Option A: Shared-DB Multi-Tenant Rewrite | Option B: User-per-Hub Container | **Option C (Selected): Organization/Workspace-per-Hub Container + Minimal SaaS-Mode Delta** |
| :--- | :--- | :--- | :--- |
| **Engineering Scope** | High-risk rewrite across 30k+ lines of Bun SQLite + Rust sidecar + SSE fan-out + Vault + OAuth | Reuses container image, but breaks shared team rooms/tasks/bots | **Builds on existing `Dockerfile` + `scripts/docker-entrypoint.sh` PLUS explicit minimal SaaS-mode additive delta (Section 2.4)** |
| **Isolation & Residual Shared Surfaces** | Highest blast radius: one missing `WHERE hub_id = ?`, shared WAL locks, shared in-memory caches/SSE | Isolates per user, unusable for teams | **Strong process/DB/Vault/OAuth/HubBot-memory isolation per workspace**, while honestly recognizing **residual shared surfaces** below |
| **Billing & Team Fit** | Complex per-tenant throttling inside one process | Poor (spawns idle containers per viewer) | **Natural SaaS unit**: 1 Organization/Workspace = 1 Hub container (1..N members + bots + shared schedules) |
| **Future Evolution** | Premature complexity before PMF | Dead end for teams | **Preserves additive `hub_id` columns** (`tenant_context.ts`) so future evolution stays compatible |

**Honest Defense-in-Depth Boundary (NO "Zero Blast Radius" Overclaim)**:
- **What Workspace-per-Hub isolates**: process address space, SQLite files (`peers.db`, `hubbot-rust.db`) and WAL locks, per-workspace Vault ciphertext & unwrapped KEK, OAuth client/token tables, and HubBot memory/jobs.
- **Residual shared trust surfaces that MUST be hardened & audited (NOT zero blast radius)**:
  1. **Shared Linux host kernel** (container escape risk → mitigated via non-root `USER bun`, `--cap-drop=ALL`, `no-new-privileges`, seccomp, read-only rootfs, pinned base images).
  2. **Shared node CPU / disk I/O / network bandwidth** (noisy-neighbor risk → mitigated via cgroup v2 CPU/RAM/PID caps, I/O weights, filesystem project quotas, and B4 density testing).
  3. **Shared Control Plane** (Postgres registry, OIDC/auth, KMS unwrapping, provisioner → single compromise affects routing/entitlement across workspaces; mitigated via least privilege, audit logging, and workspace-scoped encryption context).
  4. **Shared Edge Gateway (`*.openhubbot.com`)** (TLS termination, slug routing, identity assertion signing → misrouting or header-stripping bug can cross workspace boundaries; mitigated via strict slug registry, header scrubbing, short-TTL signed assertions bound to `ws_id`, and negative cross-tenant tests).
  5. **Long-lived SSE trust surface** (`/events` connections outlive individual HTTP requests → requires explicit mid-stream revocation/disconnect enforcement when membership is removed).

---

## 2. System Architecture, Component Boundaries & Mandatory Broker SaaS Delta
## 2. 시스템 아키텍처 · 컴포넌트 경계 · 필수 브로커 SaaS 변경분

```mermaid
flowchart TB
    subgraph clients["Clients & Outbound Bridges (No Inbound Ports)"]
        web["Web / Mobile / Desktop Clients"]
        mcp_browser["Browser User (MCP OAuth Consent)"]
        mcp_machine["Claude / ChatGPT MCP Client (Protocol)"]
        bot_bridge["User Bot Hosts (peers connect / CLI / OpenBot)"]
    end

    subgraph edge["Edge Router / Gateway (*.openhubbot.com)"]
        tls["Wildcard TLS & Strict Slug Resolver"]
        auth_mw["Control Plane SSO / Session Verifier & Header Signer"]
        mcp_pass["Cookie-Free MCP Protocol Router"]
    end

    subgraph cp["Shared Control Plane (openhubbot.com)"]
        cp_auth["OIDC Auth & Org/Workspace RBAC (owner/admin/member)"]
        cp_ent["Entitlement & Plan Engine (Mock in Phase 0; Single Provider Post-Approval)"]
        cp_prov["Provisioner & Lifecycle Controller"]
        cp_db[("Control Plane Postgres (Registry, Entitlements, Audit Log)")]
        kms["Cloud KMS (Platform CMK + Envelope-Encrypted Workspace KEKs)"]
        r2[("Encrypted Object Storage (S3 / R2 Snapshots & Media)")]
    end

    subgraph dp["Dedicated Clean ARM64 Compute Node (NEVER A1)"]
        backup_runner["Host Backup Runner (Outside Container 512 MiB Cgroup)"]
        backup_scratch[("Host On-Disk Backup Scratch (NEVER tmpfs)")]

        subgraph ws1["Workspace Hub Unit A (ws_a · slug-a)"]
            b1["Bun Broker (:7899) + SaaS Auth Delta + Vault + MCP OAuth"]
            h1["Rust peers-hubbot Sidecar (loopback)"]
            v1[("/data/workspaces/ws_a (peers.db, hubbot-rust.db)")]
            b1 <--> h1
            b1 --- v1
            h1 --- v1
        end
        subgraph ws2["Workspace Hub Unit B (ws_b · slug-b)"]
            b2["Bun Broker (:7899) + SaaS Auth Delta + Vault + MCP OAuth"]
            h2["Rust peers-hubbot Sidecar (loopback)"]
            v2[("/data/workspaces/ws_b (peers.db, hubbot-rust.db)")]
            b2 <--> h2
            b2 --- v2
            h2 --- v2
        end
    end

    web -->|"HTTPS / SSE (slug.openhubbot.com)"| tls
    mcp_browser -->|"GET/POST /oauth/authorize"| tls
    mcp_machine -->|"/.well-known/*, /register, /oauth/token, /oauth/revoke, /mcp"| tls
    bot_bridge -->|"Outbound HTTPS + SSE (Per-Peer Token)"| tls
    web -->|"Signup / Org Admin (openhubbot.com)"| cp_auth

    tls -->|"Dashboard, /api/*, /events, GET/POST /oauth/authorize"| auth_mw
    tls -->|"Cookie-Free MCP Discovery, Token & /mcp"| mcp_pass
    tls -->|"Per-Peer Bot Token Traffic"| b1

    auth_mw -->|"Verify Session & Membership"| cp_auth
    auth_mw -->|"Signed Assertion (ws_id, user_id, role, jti, exp)"| b1
    auth_mw -->|"Signed Assertion (ws_id, user_id, role, jti, exp)"| b2
    mcp_pass -->|"Exact Host/Origin Routing"| b1
    mcp_pass -->|"Exact Host/Origin Routing"| b2

    cp_auth --- cp_db
    cp_ent --- cp_db
    cp_prov --- cp_db
    cp_prov -->|"Envelope Wrap / Unwrap KEK (ws_id context)"| kms
    cp_prov -->|"Provision / Health / Quota / Stop / Revoke SSE"| ws1
    cp_prov -->|"Provision / Health / Quota / Stop / Revoke SSE"| ws2
    cp_prov -->|"Trigger Periodic Snapshot / Restore"| backup_runner
    backup_runner -->|"Online sqlite3_backup (Both DBs)"| v1
    backup_runner -->|"Online sqlite3_backup (Both DBs)"| v2
    backup_runner --- backup_scratch
    backup_runner -->|"Encrypted Snapshot Upload & Restore Fetch"| r2
```

### 2.1 Shared Control Plane (`openhubbot.com`)

Owns multi-tenant identity, workspace registry, entitlements, lifecycle orchestration, and immutable audit records — never parses raw workspace messages or executes HubBot reasoning:

- **Auth & RBAC**: Single OIDC IdP / invite auth in Phase 0–1 (enterprise SAML & passkeys explicitly deferred to Phase 2). Three roles per workspace: `owner`, `admin`, `member`.
- **Entitlements & Billing (De-Scoped for MVP)**:
  - **Phase 0 (G5-Proto)**: Mock entitlement flag only (**NO real billing**).
  - **Phase 1 (Invite-Only Pilot)**: Mock entitlement or **at most one** payment provider (with transactional webhook idempotency via unique `provider_event_id`) ONLY after separate CEO approval + willingness-to-pay proof. Dual Stripe+PortOne integration is deferred to Phase 2.
- **Workspace Registry DB (Postgres)**: `organizations`, `users`, `memberships`, `workspaces` (`ws_id`, `slug`, `status`, `plan_tier`, `node_id`, `internal_endpoint`, `wrapped_kek_blob`, `restore_epoch`, `ram_limit_mb`, `logical_quota_mb`, `physical_cap_mb`), `entitlements`, `snapshots`, `audit_logs`.
- **KMS Envelope Model (Math-Consistent)**: Uses a shared platform KMS CMK at `~$1–$2/mo (1–2 CMKs, plan assumption)` to envelope-encrypt a unique random 256-bit KEK per workspace with `EncryptionContext = { ws_id }`. Dedicated per-workspace Cloud KMS CMKs (`+$1.00/ws/mo`) are optional Post-PMF enterprise add-ons itemized explicitly in COGS (see Section 4.2).

### 2.2 Edge Router / Gateway (`*.openhubbot.com`) & Fixed SaaS MCP OAuth Flow

1. **Strict Slug Routing & Header Scrubbing**:
   - Resolves `Host: <slug>.openhubbot.com` → `(ws_id, internal_endpoint, status)` from Control Plane's signed route table.
   - Strips ALL client-supplied `X-Workspace-*`, `X-User-*`, `X-Hub-Assertion-*`, and `X-Forwarded-*` headers unconditionally before upstream forwarding.
2. **Interactive Browser Traffic + Remote MCP `/oauth/authorize` (Fixed — ZERO Raw `HUB_TOKEN` Exposure)**:
   - **Root Cause Fixed**: In self-host mode, `broker/mcp_oauth.ts:945-950, 1061, 1089` renders a password input demanding raw `CLAUDE_PEERS_HUB_TOKEN` on `GET/POST /oauth/authorize`. In SaaS mode, **raw `CLAUDE_PEERS_HUB_TOKEN` MUST NEVER be exposed to customers** (it is an internal platform/break-glass secret).
   - **SaaS Flow**:
     - Edge Router routes **both** human dashboard/API routes (`/dashboard`, `/board`, `/api/*`, `/events`) **and** interactive `GET/POST /oauth/authorize` **THROUGH Control Plane SSO & workspace membership verification**.
     - Unauthenticated browser hits to `https://<slug>.openhubbot.com/oauth/authorize?...` redirect to `openhubbot.com` SSO login and return with an active session.
     - After verifying `owner`/`admin` (or policy-permitted member) membership for `ws_id`, the Edge Router attaches a short-lived signed assertion (`X-Workspace-Id`, `X-User-Id`, `X-User-Role`, `X-Hub-Assertion-Exp`, `X-Hub-Assertion-Jti`, `X-Hub-Assertion-Sig`).
     - In SaaS mode, the broker's `/oauth/authorize` consent form displays the authenticated user + client metadata and approves via the verified signed assertion (one-time workspace approval nonce), **never asking for `HUB_TOKEN`**.
3. **Cookie-Free Machine / Protocol Routes**:
   - Machine OAuth & MCP endpoints (`/.well-known/oauth-protected-resource`, `/.well-known/oauth-protected-resource/mcp`, `/.well-known/oauth-authorization-server`, `/.well-known/openid-configuration`, `/register`, `/oauth/token`, `/oauth/revoke`, `/mcp`) remain **completely cookie-free** (no SSO redirects) and pass directly to the resolved workspace Hub with canonical `Host: <slug>.openhubbot.com`.
   - Per-peer bot bridge traffic (`/register`, `/heartbeat`, `/send-message`, `/events` with per-peer SHA-256 hashed Bearer token per `docs/security-hardening.md` §6) also passes directly to the resolved `<slug>` workspace without browser cookies.

### 2.3 Per-Workspace Isolated Hub Unit (Data Plane)

Runs the container image built from [`Dockerfile`](../../Dockerfile) (`oven/bun:1-slim` + `/app/bin/peers-hubbot`, non-root `USER bun`, [`scripts/docker-entrypoint.sh`](../../scripts/docker-entrypoint.sh)) **with the Section 2.4 SaaS-mode additive delta compiled in**:

- **Dedicated Persistent Volume**: `/data/workspaces/<ws_id>/` mounted at `/data` (`peers.db`, `hubbot-rust.db`, `attachments/` staging).
- **Per-Workspace Env Contract**:
  - `CLAUDE_PEERS_HUB_ID=<ws_id>` (wired into `tenant_context.ts` and all tenant-scoped modules)
  - `CLAUDE_PEERS_PUBLIC_URL=https://<slug>.openhubbot.com`
  - `PEERS_MCP_ALLOWED_HOSTS=<slug>.openhubbot.com:443`
  - `CLAUDE_PEERS_HUB_TOKEN=<unique 256-bit internal secret>` (NEVER shown to SaaS users)
  - `CLAUDE_PEERS_VAULT_MASTER_KEY=<unique 256-bit unwrapped KEK>` (stripped from `peers-hubbot` via `env -u` in `scripts/docker-entrypoint.sh`)
  - `CLAUDE_PEERS_VAULT_STRICT_ENV_KEY=1` (mandatory fail-closed flag — Section 2.4)
  - `CLAUDE_PEERS_SAAS_ASSERTION_PUBKEY=<Ed25519 public key>` + `CLAUDE_PEERS_SAAS_EXPECTED_AUD=https://<slug>.openhubbot.com`
  - `CLAUDE_PEERS_ALLOW_SELF_UPDATE=0` (hard-locked)

### 2.4 Mandatory Minimal Broker SaaS-Mode Additive Delta (Required Before Phase 0 / Phase 1)

> [!CAUTION]
> The current self-hosted broker image **cannot** be run "verbatim" in hosted SaaS mode. The following additive changes are **mandatory prerequisites** before starting Phase 0 (G5-Proto) execution, while preserving 100% backward compatibility for `self_host` deployments when SaaS env vars are unset.

1. **Unified Route Auth Chokepoints & Live SSE Revocation**:
   - Audit and enforce one central auth decision layer across **every** route in `broker.remote-hub.ts` (API, attachments, dashboard, SSE `/events`, pairing/bootstrap, Vault, `/mcp`, `/oauth/*`) classifying callers strictly into:
     - (a) Internal operator `HUB_TOKEN` (disabled for browser/customer surfaces in SaaS mode),
     - (b) Control Plane signed workspace member assertion (`X-Workspace-Id`, `X-User-Id`, `X-User-Role`, `X-Hub-Assertion-Exp`, `X-Hub-Assertion-Jti`, `X-Hub-Assertion-Sig`),
     - (c) Per-peer bot Bearer token (cannot decide approval cards, mint tokens, or access admin/Vault routes),
     - (d) Remote MCP OAuth access token (`aud = https://<slug>.openhubbot.com/mcp`, honored ONLY by `/mcp`).
   - Enforce **host/header spoofing defense** (reject mismatched `Host` vs. `CLAUDE_PEERS_PUBLIC_URL`, reject unsigned `X-Workspace-*`/`X-User-*`), **audience + workspace (`ws_id`) binding**, and **replay protection** (short assertion TTL <= 60s + bounded `jti` replay cache on state-mutating & `/oauth/authorize` approval routes).
   - **Immediate Live SSE Disconnect on Membership Revocation**: Track active `/events` SSE connections by `user_id` and expose an internal authenticated endpoint (`POST /internal/sessions/revoke` accepting `{ user_id }` or `{ revoke_all: true }`, callable only from Control Plane on private network) that **immediately closes** all matching open SSE streams and invalidates cached member sessions when a user is removed or downgraded mid-stream (plus a fallback periodic entitlement check/max SSE lifetime).
2. **SaaS Remote MCP `/oauth/authorize` Adapter (`broker/mcp_oauth.ts`)**:
   - When SaaS assertion auth is enabled, `GET/POST /oauth/authorize` MUST accept the Edge-verified Control Plane `owner`/`admin` signed assertion and render a zero-token consent screen (`Approve` / `Deny`) bound to a single-use CSRF nonce + `ws_id` + `user_id`, **never requiring or exposing `CLAUDE_PEERS_HUB_TOKEN`**.
3. **Vault Fail-Closed Key Enforcement & SaaS Admin Auth (`broker/vault.ts:1132-1175`)**:
   - Add `CLAUDE_PEERS_VAULT_STRICT_ENV_KEY=1`: when set, `resolveMasterKey()` MUST fail closed (`HTTP 503 vault_unconfigured`) if `CLAUDE_PEERS_VAULT_MASTER_KEY` is missing or malformed — **never** reading or auto-generating plaintext `/data/.vault.key` on disk.
   - Define **SaaS Vault Admin Auth** (replacing missing static `CLAUDE_PEERS_VAULT_ADMIN_KEY` in SaaS containers): allow verified workspace `owner`/`admin` to unlock Vault admin sessions via either (a) Control Plane step-up re-authenticated signed assertion (`amr: step_up`, 15 min TTL) or (b) owner-initialized per-workspace scrypt passphrase stored in `secret_vault_admin_keys`.
4. **Wire `CLAUDE_PEERS_HUB_ID` Across All Tenant-Scoped Modules**:
   - Update [`tenant_context.ts`](../../tenant_context.ts) to resolve `hubId` from `CLAUDE_PEERS_HUB_ID` (fallback `DEFAULT_HUB_ID = "default"`).
   - Pass resolved `hubId` into `createMcpOAuthModule` (`broker.remote-hub.ts:26919`), `createVaultModule` (`broker/vault.ts`), `createPairingBootstrapModule` (`broker.remote-hub.ts:505`), and `hubbot_briefing` (`broker.remote-hub.ts:27436`, removing hardcoded `BRIEFING_DEFAULT_HUB_ID` / `"default"`).
5. **Cross-Tenant Negative Test Suite (Blocking Release Gate)**:
   - Automated integration tests running against 2 live containers (`ws-alpha`, `ws-beta`) asserting strict denial (`401`/`403`) on:
     - Direct internal/external URL cross-access with foreign credentials or spoofed headers,
     - Foreign `/attachments/*` ID guessing/download attempts,
     - Foreign `/events` SSE subscription AND **mid-stream disconnect upon membership revocation**,
     - Foreign `/mcp` JSON-RPC calls (token bound to alpha rejected by beta),
     - Cross-workspace `/oauth/authorize` & `/oauth/token` callback/redirect tampering.

---

## 3. Automated Provisioning, Safe Backup/Restore & Lifecycle State Machine
## 3. 자동 프로비저닝 · 안전한 백업/복구 · 라이프사이클 상태 머신

```mermaid
stateDiagram-v2
    [*] --> requested: Create Workspace Request
    requested --> provisioning: Slug Reserved & Saga Started
    provisioning --> provision_failed: Volume / Launch / Readiness Check Failed
    provision_failed --> [*]: Compensating Cleanup & Audit Log

    provisioning --> active: Broker + Sidecar + Storage + Synthetic 1st Msg OK

    active --> degraded: 3x Health Fail / OOM / Critical Disk Alert
    degraded --> active: Bounded Backoff Restart Healthy (Auto-Recovery = Restart ONLY)
    degraded --> restoring: Explicit Operator-Approved Restore ONLY (After Rescue Check)

    active --> restoring: Explicit Operator/Owner Restore Request
    restoring --> active: Old Stop Verified + Fresh Container Full Readiness + Route Flip

    active --> past_due_grace: Billing Grace Period (Read-Only Export Preserved)
    past_due_grace --> active: Payment Recovered
    past_due_grace --> paused: Grace Ended (Routines Paused, Read-Only Export Preserved)
    active --> paused: Owner Pause / Admin Hold
    paused --> active: Reactivated

    paused --> exporting: Explicit Offboarding Requested
    exporting --> offboard_hold: Export Bundle Downloaded / Verified
    offboard_hold --> active: Owner Cancels Offboarding
    offboard_hold --> deleted_shredded: Explicit Verified Offboarding Gate ONLY (Never Auto-Shred on Expiry)
    deleted_shredded --> [*]: Immutable Deletion & KEK Erasure Receipt
```

### 3.1 Provisioning Saga & True `active` Readiness Definition

1. **Validate & Reserve**: Validate DNS-safe `<slug>` (`^[a-z0-9][a-z0-9-]{2,30}[a-z0-9]$`, blocking reserved names `www`, `api`, `app`, `auth`, `admin`, `billing`, `docs`, `status`, `mcp`, `hub`, `openhubbot`). Insert `workspaces` row (`ws_id` = UUIDv7, `status = provisioning`).
2. **Envelope Secrets**: Generate unique 256-bit `CLAUDE_PEERS_HUB_TOKEN` and `CLAUDE_PEERS_VAULT_MASTER_KEY`; envelope-encrypt workspace KEK via platform KMS (`EncryptionContext = { ws_id }`); persist ciphertext only.
3. **Storage & Container Launch**:
   - Create `/data/workspaces/<ws_id>/` (`chmod 0700`, UID `bun`) with host filesystem project quota (physical cap separate from logical quota).
   - Start pinned image digest with cgroup v2 limits (pre-benchmark assumptions in Section 4.1: `--memory=512m --memory-swap=512m`, `--cpus=0.5`, `--pids-limit=256`, `--cap-drop=ALL`, `--security-opt=no-new-privileges:true`, `--read-only` rootfs with tiny `/tmp` tmpfs `16m–32m` strictly for ephemeral runtime scratch — **NEVER used for backups**).
4. **True `active` Readiness Gate (NOT Mere `GET /health == 200`)**:
   A workspace transitions `provisioning → active` (or `restoring → active`) **ONLY** when all four checks pass:
   1. **Broker Health**: `GET /health == 200` (`{"status":"ok",...}`).
   2. **Rust Sidecar Readiness**: `peers-hubbot` sidecar `/health == 200` and broker→sidecar RPC probe succeeds.
   3. **Storage & Vault Readiness**: `/data` writable, SQLite schema/WAL initialized cleanly, `CLAUDE_PEERS_VAULT_STRICT_ENV_KEY=1` active and fingerprint check passes.
   4. **Synthetic First Message Round-Trip**: Provisioner executes a smoke-test synthetic message/check against the workspace and verifies persistence + cleanup before marking `active` and registering the Edge route.
   - Any failure triggers compensating teardown (`provision_failed`) and audit logging.

### 3.2 Health, Quota Degradation & Prohibition of Auto-Restore

- **Auto-Recovery = Restart ONLY**: On container crash or 3 consecutive readiness failures, node agent runs bounded exponential backoff restarts (`5s → 15s → 45s → 120s`), then halts in `degraded` and pages the operator.
- **STRICT PROHIBITION — NO Auto-Restore on `degraded`**: Automatic restore on transient failure is **forbidden** because restoring a periodic snapshot risks **silent rollback of up to 1 hour of committed customer writes**. Restoring MUST be an explicit, operator-approved (or owner-confirmed) action taken **only after** capturing a rescue copy of the current `/data` volume to protect recent writes.
- **Graceful Quota Policy (Never Strand Critical Messages or Routines)**:
  - Track **logical quota** (`peers.db` + `hubbot-rust.db` + object-storage attachments) and **physical volume usage** (including WAL headroom) independently.
  - At **80%** logical quota: warn workspace `owner`/`admin`.
  - At **100%** logical quota: **throttle/block new attachments and large media uploads FIRST**, while **preserving critical text messages, task updates, scheduled routines, and full export access**.
  - Physical disk emergency (>= 85%): run controlled WAL checkpoint (`PRAGMA wal_checkpoint(TRUNCATE)`) and alert ops; never allow uncontrolled `ENOSPC` corruption.

### 3.3 Periodic Online Backup (`RPO <= 1h`) & Safe Restore Contract

> [!WARNING]
> **Honest Terminology**: Hourly online SQLite snapshots provide **periodic point-in-time snapshots (`RPO <= 1h`)**, **NOT** continuous WAL-stream PITR.  
> **Container `ENOSPC` / OOM-Kill Prevention**: Because `hubbot-rust.db` is already **96.24 MiB** (exceeding any small `/tmp` tmpfs) and Linux `tmpfs` pages count directly against the container's `--memory=512m` no-swap cgroup, **backups MUST NEVER write to container `/tmp` tmpfs**.

1. **Host / Dedicated Backup Runner (Outside Container Memory Cgroup)**:
   - A dedicated host backup runner (or separate backup service outside the workspace container's 512 MiB memory cgroup) writes snapshots exclusively to an **on-disk host backup scratch directory** (e.g., `/var/lib/hub-backups/scratch/<ws_id>/` on dedicated local disk — **NEVER `tmpfs`**).
   - Uses SQLite's online backup API (`sqlite3_backup` / `PRAGMA busy_timeout = 10000; VACUUM INTO '<host_disk_scratch>/...'`) against **both** `peers.db` and `hubbot-rust.db` (never raw `cp` per [`docs/storage-and-backup.md`](../storage-and-backup.md)).
2. **Consistent Cross-Artifact Snapshot Generation**:
   - Each hourly run allocates a monotonic `generation_id` and coordinates a **fenced backup window** (briefly pausing new HubBot routine/outreach dispatch while capturing `peers.db`, `hubbot-rust.db`, and the `attachments/` manifest digest under the same `generation_id`, recording row counts and high-water mark IDs for `messages`, `tasks`, `schedules`, and `jobs`).
   - Runs `PRAGMA integrity_check;` on both snapshots in host scratch before encryption; aborts and alerts on any non-`ok` result.
   - Encrypts the snapshot bundle with the workspace's envelope-encrypted DEK/KEK and uploads to `s3://<bucket>/workspaces/<ws_id>/snapshots/<generation_id>/` with a signed SHA-256 manifest, then cleans up host scratch.
3. **Deterministic Safe Restore Sequence (Anti-Split-Brain & Anti-Replay)**:
   1. **Explicit Approval & Rescue Dump**: Operator/owner confirms target `generation_id`; capture a rescue snapshot of the current volume before touching traffic.
   2. **Freeze Ingress & Guarantee Old-Instance Stop**: Edge Router returns `503 restoring` for `<slug>.openhubbot.com`. **Stop the old workspace container completely and verify PID exit + zero open WAL/SHM file handles** before cutover (eliminates split-brain dual writers).
   3. **Fresh Volume & Integrity Verification**: Allocate a clean volume (zero stale `-wal`/`-shm`), decrypt snapshots from R2/S3 into host disk scratch, verify SHA-256 manifest + `PRAGMA integrity_check = ok` on both DBs, and place files (`chmod 600`, UID `bun`).
   4. **Restore Replay Prevention**: Increment `restore_epoch` in Control Plane and boot the restored container with `HUBBOT_RESTORE_SAFE_MODE=1` (or fenced `paused_after_restore` dispatch gate) so already-delivered outreach, webhooks, and past-due scheduled routines **do NOT replay duplicates** until reconciled/resumed.
   5. **Full Readiness & Atomic Route Flip**: Verify all four `active` readiness checks + Vault key/admin checks, then atomically flip Edge Router upstream to the restored container and retire the stopped old container.
4. **Automated Restore Drill Acceptance Tests (Mandatory Before Pilot & Weekly Thereafter)**:
   - Restores a synthetic canary snapshot into an ephemeral container on a clean node and verifies:
     1. Full 4-part `active` readiness (`broker + peers-hubbot + storage + synthetic message`),
     2. Manifest row-count parity across `peers.db` and `hubbot-rust.db`,
     3. **Cross-DB Dangling `task_id` Tolerance Test**: intentionally verifies a `hubbot-rust.db` job referencing a missing/skewed `task_id` in `peers.db` degrades cleanly with zero crash loops,
     4. **Vault KEK & Admin Auth Verification**: confirms `CLAUDE_PEERS_VAULT_STRICT_ENV_KEY=1` decrypts a seeded Vault secret and verifies SaaS admin auth / `secret_vault_admin_keys`,
     5. **Replay Prevention Check**: confirms past-due restored jobs/schedules do not fire duplicate outbound deliveries upon boot.

### 3.4 Billing Grace Period & Safe Offboarding (NEVER Auto-Shred on Expiry)

- **`past_due_grace` & `paused`**: If payment lapses (Phase 1+ when billing is enabled), workspace enters a grace period with clear owner notices. Non-essential background routines may pause gracefully after grace expiry, **while read-only dashboard access and full data export remain available** so customer data is never stranded.
- **User-Owned Export (`exporting`)**: Produces clean SQLite snapshots (`peers.db`, `hubbot-rust.db`), JSON summary, and attachments archive (excluding platform-internal secrets) via time-limited signed download URL.
- **Explicit Verified Offboarding Gate (NO Auto-Shred on Billing Expiry)**:
  - **NEVER automatically delete or crypto-shred a workspace solely because a subscription expired or a timer elapsed.**
  - Permanent deletion (`deleted_shredded`: deleting workspace wrapped KEK from Postgres + wiping volume + deleting R2 prefix + removing Edge route + writing immutable audit receipt) requires an **explicit, verified offboarding gate** (authenticated owner deletion request + export acknowledgement + Control Plane verification). Automated hard-deletion policies are deferred to Phase 2 after legal/CEO approval.

---

## 4. Pre-Benchmark Plan Assumptions, Honest Cost Envelope & Calibration Benchmarks
## 4. 벤치마크 전 계획 가정치 · 정직한 인프라 원가 범위 · 출시 전 보정 벤치마크

> [!IMPORTANT]
> **STRICT PRE-BENCHMARK DISCLAIMER**: Every quota, packing density, and infrastructure cost figure below is an **unverified pre-benchmark plan assumption** derived from A1's single-workspace read-only audit (~314 MiB `MemoryCurrent`, ~375 MiB sum of separate peaks). **NO OOM-free guarantee is claimed at `512 MiB`**, and **NO retail SaaS pricing or gross margin claims are finalized** until Section 4.4 benchmarks (B1–B4) and Phase 1 pilot economics are measured.

### 4.1 MVP Provisional Workspace Quotas (Pre-Benchmark Plan Assumptions)

| Resource | Base Plan Assumption (Pre-Benchmark) | Expansion Tier Assumption (Pre-Benchmark) | Accounting & Calibration Notes |
| :--- | :--- | :--- | :--- |
| **Container RAM** | **512 MiB** cap (no swap) — *provisional, NOT an OOM-free guarantee* | **768 MiB – 1 GiB** cap (no swap) | Must be calibrated by B3 simultaneous SSE + routine peak test; bump base to `768 MiB` if B3 peak > `420 MiB` |
| **CPU** | **0.25 – 0.5 vCPU** shared + burst | **0.5 – 1.0 vCPU** shared + burst | Pre-benchmark assumption; monitor `cpu.stat` throttling under B3/B4 |
| **Logical Storage Quota** | **1 GiB** logical | **5 GiB** logical | Attachments decoupled to object storage; DB WAL/headroom & encrypted snapshots accounted separately; **track both logical quota and physical volume usage** (e.g., `2 GiB` physical host quota on base) |
| **Periodic Snapshots (`RPO <= 1h`)** | Hourly (24h) + Daily (14d) | Hourly (24h) + Daily (30d) | Host backup runner → host disk scratch → encrypted R2/S3 |

### 4.2 Pre-Benchmark Hosting Infrastructure Cost Envelope (5 / 20 / 50 Workspaces)

Assumes **dedicated clean ARM64 compute nodes** (**NEVER A1**), **0 swap** for workspace containers, managed Postgres Control Plane, Cloudflare R2/S3 backups, and **shared platform KMS CMK + envelope-encrypted per-workspace KEKs** (explicitly resolving the KMS CMK cost math).

| Infra Cost Component (Monthly USD, Pre-Benchmark) | **5 Workspaces** *(Pilot Scale)* | **20 Workspaces** *(Early Post-Pilot)* | **50 Workspaces** *(Scale Reference)* |
| :--- | :---: | :---: | :---: |
| **Clean ARM64 Compute** (NEVER A1) | `$7.00 – $18.00` *(1× 8 GiB node)* | `$20.00 – $45.00` *(1× 16 GiB or 2× 8 GiB)* | `$55.00 – $115.00` *(3× 16 GiB, tier mix)* |
| **Control Plane + Managed Postgres** | `$7.00 – $18.00` | `$20.00 – $40.00` | `$35.00 – $65.00` |
| **R2 / S3 Snapshots & Attachments** | `$0.50 – $2.00` | `$3.00 – $8.00` | `$8.00 – $18.00` |
| **Shared Platform KMS CMK (Envelope KEKs) + DNS/TLS/Logs** | `$2.00 – $7.00` *(1–2 CMKs: ~$1–$2/mo, plan assumption)* | `$7.00 – $17.00` *(1–2 CMKs: ~$1–$2/mo, plan assumption)* | `$12.00 – $22.00` *(1–2 CMKs: ~$1–$2/mo, plan assumption)* |
| **Total Monthly Hosting Infra (Envelope KEKs)** | **`$16.50 – $45.00`** | **`$50.00 – $110.00`** | **`$110.00 – $220.00`** |
| **Hosting Infra / Workspace / Month (Pre-Benchmark)** | **`$3.30 – $9.00`** | **`$2.50 – $5.50`** | **`$2.20 – $4.40`** |
| *Optional Add-On: Dedicated Cloud KMS CMK / ws (Post-PMF)* | *`+$5.00/mo` (`+$1.00/ws`)* | *`+$20.00/mo` (`+$1.00/ws`)* | *`+$50.00/mo` (`+$1.00/ws`)* |

### 4.3 Strict Separation of LLM API Cost & Pricing Calibration Prerequisites

- **Hosting Infra vs. LLM API Cost**:
  - **Default MVP Model — BYOK (Bring Your Own Key)**: Customer stores their own LLM API key in their isolated workspace Vault → **$0 LLM COGS** on OpenHubBot.
  - **Optional Future Model — Plan-Metered Included Credits**: Strictly separated from hosting infra and enforced with a **hard monthly spend cap** + graceful fallback to BYOK so runaway routines cannot create unbounded COGS.
- **No Premature Retail Pricing or Margin Promises**:
  - Retail plan prices and target gross margins are **intentionally omitted** until recalibrated with four real inputs:
    1. **B1–B4 empirical container benchmark results** (actual simultaneous peak RAM and safe node packing density),
    2. **Single billing provider fee schedule** (card/FX/dispute fees),
    3. **Observed operator support & incident hours per workspace** from the Phase 1 invite-only pilot,
    4. **Direct willingness-to-pay evidence** from pilot teams.

### 4.4 Required Pre-Launch Container Benchmark & Calibration Plan (B1–B4)

Run on a **dedicated clean ARM64 test node** (or local Docker with strict cgroup v2 limits — **NEVER on A1**) before setting final quotas or commercial prices:

| Scenario | Setup & Workload | Required Measurements | Calibration Gate |
| :--- | :--- | :--- | :--- |
| **B1. Cold Start** | Empty `/data` volume, container capped at `512 MiB` RAM (no swap) & `0.5 vCPU` | Time to full 4-part `active` readiness, boot `memory.current` & `memory.peak` | Record empirical boot envelope; flag if boot > 10s |
| **B2. Warm Idle (A1-Scale Data)** | Seeded dataset matching A1 scale (~42 peers, 20k messages, 338 schedules, 1,876 jobs), 30 min idle | Steady-state combined cgroup `memory.current`, CPU %, WAL size | Establishes real idle baseline inside Docker |
| **B3. Active SSE + Routines + Host Backup** | 10 concurrent SSE clients + 20 bot heartbeats + scheduled routines + HubBot multi-turn + concurrent host-runner online backup (`peers.db` + `hubbot-rust.db` to host disk scratch) | **Simultaneous combined cgroup `memory.peak`** (replaces A1 sum-of-peaks estimate), `cpu.stat` `nr_throttled`, p95 latency, host scratch peak size, zero container `ENOSPC`/OOM | **If simultaneous peak > 420 MiB**, raise base RAM cap to **768 MiB** and re-compute node packing & Section 4.2 cost table |
| **B4. Multi-Container Density** | 8–12 containers on a clean 8 GiB ARM64 node with staggered bursts (`--memory-swap == --memory`) | OOM kill count (**0 required**), host swap (**0 B required**), p99 readiness & disk I/O contention | Sets official `max_workspaces_per_node` constant |

---

## 5. Security Checklist & De-Scoped Phased Rollout Plan (Approval-Gated)
## 5. 보안 체크리스트 및 단계별 프로토타입 · 파일럿 계획 (승인 게이트)

### 5.1 Security & Trust Boundary Verification Checklist

| Control Area | Verification Requirement |
| :--- | :--- |
| **Auth Chokepoints & Spoofing** | Every route authenticated through unified chokepoint; Edge strips inbound `X-Workspace-*`/`X-User-*`/`X-Hub-Assertion-*`; broker validates Ed25519 signature, `ws_id`, `aud`, short `exp`, and `jti` replay cache. |
| **Live SSE Revocation** | Removing/downgrading workspace membership immediately triggers `POST /internal/sessions/revoke` and disconnects open `/events` streams within seconds (verified by automated negative test). |
| **SaaS MCP OAuth Isolation** | `GET/POST /oauth/authorize` routed through Control Plane SSO/RBAC (raw `HUB_TOKEN` NEVER exposed); machine routes cookie-free; `CLAUDE_PEERS_PUBLIC_URL` + `PEERS_MCP_ALLOWED_HOSTS` + `hub_id` prevent issuer/redirect/token bleed. |
| **Vault Fail-Closed Hardening** | `CLAUDE_PEERS_VAULT_STRICT_ENV_KEY=1` disables plaintext `.vault.key` fallback (`broker/vault.ts:1132-1175`); `scripts/docker-entrypoint.sh` strips Vault keys from `peers-hubbot` via `env -u`; SaaS Vault admin auth uses step-up assertion or workspace scrypt key. |
| **Container & Network Containment** | Non-root `USER bun`, `--cap-drop=ALL`, `no-new-privileges`, read-only rootfs, tiny `/tmp` tmpfs (never backups), `CLAUDE_PEERS_ALLOW_SELF_UPDATE=0`, egress firewall blocking cloud metadata (`169.254.169.254`), host LAN, Control Plane Postgres, and inter-workspace traffic. |
| **A1 & Secret Hygiene** | A1 host strictly excluded from SaaS & benchmarks; zero tokens in argv/URLs/logs (`redactVaultText`); encrypted snapshots; per-peer SHA-256 hashed tokens. |

### 5.2 De-Scoped Phased Plan (Approval-Gated — No Premature Bloat)

Explicitly **de-scoped** from Phase 0 and Phase 1: simultaneous Stripe+PortOne dual-billing, enterprise SAML/passkeys, multi-node HA / live migration, and automated background crypto-shred.

- **Stage 1 — G5-Proto / Phase 0 (Isolated 2-Workspace Prototype · NO Real Billing · Approval Gate 0 → 1)**:
  - Implement the **Mandatory Minimal Broker SaaS-Mode Additive Delta** (Section 2.4).
  - Run **2 synthetic workspaces** (`ws-alpha`, `ws-beta`) behind a local/clean-node reverse proxy (`alpha.localtest.me`, `beta.localtest.me`) using **mock entitlement only (NO real billing)** on a local dev machine or clean disposable ARM64 VM (**NEVER A1**).
  - **Exit Criteria (All Automated)**:
    1. Signup → provision → full 4-part `active` readiness (broker + sidecar + storage + synthetic first message).
    2. SaaS MCP OAuth consent via Control Plane SSO (zero raw `HUB_TOKEN` exposure) + cookie-free `/mcp` flow.
    3. Cross-tenant negative suite passes 100% (direct URL, attachments, SSE + mid-stream revocation, MCP, OAuth callbacks).
    4. Host-runner periodic backup (to host disk scratch, NOT `tmpfs`) + explicit restore drill passes (old container stop verified, replay prevention verified, dangling `task_id` tolerance verified, Vault KEK/admin verified).
    5. **B1–B4 container benchmark report** completed and quotas/cost table calibrated.

- **Stage 2 — Phase 1 (Invite-Only Pilot · 1–5 Workspaces · CEO & Legal Approval Gate 1 → 2)**:
  - Deploy **1–5 invite-only pilot workspaces** on a single dedicated clean ARM64 node (**NEVER A1**) with wildcard TLS (`*.openhubbot.com`), single OIDC/invite auth, envelope-encrypted workspace KEKs, and hourly encrypted R2/S3 snapshots.
  - Entitlements start as **mock/invite grants**; integrating **one** payment provider requires **separate CEO approval + demonstrated willingness-to-pay**.
  - **Mandatory Pre-Commercial Legal Gate**: Formal legal review of **`AGPL-3.0` ([`LICENSE`](../../LICENSE)) / [`LICENSE-COMMERCIAL.md`](../../LICENSE-COMMERCIAL.md) + CLA** MUST complete before public commercial launch or charging outside invite-only pilot terms.
  - Collect real support hours, B3/B4 production telemetry, and willingness-to-pay data to finalize retail pricing.

- **Stage 3 — Phase 2 (Post-PMF Scale · Separate CEO Approval Gate 2 → 3)**:
  - Multi-node placement scheduler & zero-data-loss workspace migration, custom domains, secondary payment provider & enterprise SSO (SAML/passkeys), optional dedicated Cloud KMS CMKs (`+$1/ws/mo`), optional hard-capped LLM credit proxy, and formally approved automated retention/hard-deletion policies.

### 5.3 Architecture Gate Alignment (`docs/gates/architecture-gate.md`)

- **2-Level Domain SSOT preserved**: `Topic Room → Unified Task=Schedule` (default owner `hubbot`) stays untouched inside each workspace Hub.
- **Client-agnostic HTTP+SSE boundary preserved**: Web, Flutter Mobile, CLI bridges, and future Desktop clients use the identical HTTP+SSE contract against `https://<slug>.openhubbot.com`.
- **Lean Hub Core**: Heavy local work (CLI bridges, local filesystem, Playwright/private web sessions) remains on client/bridge machines via outbound-only HTTPS+SSE.
- **Living Operator Manual trigger**: When Phase 0/1 adds `CLAUDE_PEERS_HUB_ID`, `CLAUDE_PEERS_VAULT_STRICT_ENV_KEY`, or SaaS assertion env vars/flags, `services/hubbot-rust/crates/hubbot-rig/src/operator_manual.rs` MUST be updated in the same PR.
