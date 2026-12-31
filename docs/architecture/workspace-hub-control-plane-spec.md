# Workspace-per-Hub Control Plane & Provisioning Prototype Specification (P2)
# 워크스페이스 단위 허브 컨트롤 플레인 · 자동 프로비저닝 프로토타입 설계 명세서

> **Status**: Draft Specification (Approval-Gated · Docs-Only PR)  
> **Scope**: Architecture, lifecycle state machine, security boundaries, provisional unit economics, and phased prototype plan for monetized hosted OpenHubBot (`openhubbot.com`).  
> **Strict Guardrails**: ZERO runtime code edits in this PR, ZERO live infrastructure changes, and **ZERO modifications to the existing A1 production host**.  
> **References**: [`tenant_context.ts`](../../tenant_context.ts), [`docs/architecture/multi-tenant-hub-core.md`](./multi-tenant-hub-core.md), [`docs/gates/architecture-gate.md`](../gates/architecture-gate.md), [`Dockerfile`](../../Dockerfile), [`scripts/docker-entrypoint.sh`](../../scripts/docker-entrypoint.sh), [`broker/mcp_oauth.ts`](../../broker/mcp_oauth.ts), [`broker/vault.ts`](../../broker/vault.ts), [`docs/security-hardening.md`](../security-hardening.md), [`docs/storage-and-backup.md`](../storage-and-backup.md).

---

## 1. Executive Decision: Organization/Workspace-per-Hub vs. Shared-DB Multi-Tenant Rewrite
## 1. 핵심 아키텍처 결정: 조직/워크스페이스 단위 허브 격리 vs. 공용 DB 멀티테넌트 재작성

### 1.1 Grounding in Current Codebase & Live A1 Measurements (현행 코드·실측 근거)

1. **Current Tenant Surface (`tenant_context.ts`)**:
   - `tenant_context.ts` is currently a 16-line additive stub exporting `DEFAULT_HUB_ID = "default"` and `resolveHubTenantContext()` returning `{ hubId: "default", ownerUserId: null, planTier: "self_host" }`.
   - Meanwhile, the runtime core spans **30,773 lines** in `broker.remote-hub.ts` (~78,000 lines across `broker.remote-hub.ts`, `broker/*.ts`, and `hubbot_*.ts`) plus the compiled Rust `peers-hubbot` sidecar (`services/hubbot-rust/`) managing its own embedded SQLite database (`hubbot-rust.db`).
   - Existing tables such as `mcp_oauth_clients`, `mcp_oauth_tokens`, `mcp_oauth_codes`, and `secret_vault_admin_keys` already carry additive `hub_id TEXT NOT NULL DEFAULT 'default'` columns, but full query/cache/SSE/sidecar isolation across every single query path is **not** implemented for shared-process multi-tenancy.

2. **Exact A1 Live Baseline (Read-Only cgroup & Storage Audit, 2027-01-01 00:50 KST)**:
   - **Active Workspace Scale (heavy real-world team/operator workload)**:
     - **42** peers · **20,346** messages · **291** tasks · **338** schedules · **1,876** HubBot jobs.
   - **Disk Footprint (~184 MiB total)**:
     - `peers.db`: **52.93 MiB** + WAL **5.44 MiB**
     - `hubbot-rust.db`: **96.24 MiB**
     - `attachments/`: **29.37 MiB** (102 files)
   - **Systemd cgroup Memory**:
     - `MemoryCurrent`: broker `163,057,664 B` (~**155.5 MiB**) + `peers-hubbot` `166,461,440 B` (~**158.7 MiB**) = **~314 MiB combined**.
     - `MemoryPeak`: broker `225,300,480 B` (~**214.9 MiB**) + `peers-hubbot` `168,300,544 B` (~**160.5 MiB**) = **~375 MiB** sum of individual peaks (**Note**: this is the arithmetic sum of separate process peaks, **NOT** a measured simultaneous peak; simultaneous container peak must be measured via the Section 4.4 benchmark).
   - **Hard A1 Host Constraint**:
     - The existing A1 production host currently has **46 GiB** disk available and **4.6 GiB of swap already in use**.
     - **Policy**: **NEVER treat the existing A1 production server as a SaaS host or benchmark target.** All hosted customer workspaces and pre-launch container benchmarks MUST run on dedicated, clean compute nodes with swap disabled for workspace containers.

### 1.2 Architectural Comparison & Decision (비교 및 최종 결정)

| Dimension | Option A: Shared-DB Multi-Tenant Rewrite | Option B: User-per-Hub Container | **Option C (Selected): Organization/Workspace-per-Hub Container** |
| :--- | :--- | :--- | :--- |
| **Engineering Scope** | High-risk rewrite across 30k+ lines of Bun SQLite + Rust sidecar + SSE fan-out + Vault + OAuth | Reuses existing container image, but breaks team collaboration (rooms/tasks/bots are shared) | **Reuses existing container image (`Dockerfile` + `scripts/docker-entrypoint.sh`) verbatim with additive config** |
| **Cross-Tenant Blast Radius** | High (one missing `WHERE hub_id = ?`, shared WAL write lock, shared in-memory maps/Vault/SSE) | Zero per user, but unusable for shared team workflows | **Zero across workspaces (isolated process, cgroup, SQLite DBs, Vault KEK, OAuth tables, HubBot memory)** |
| **Billing & Team Fit** | Complex per-tenant throttling inside one process | Poor (spawns idle containers per viewer/member) | **Natural SaaS unit**: 1 Organization/Workspace = 1 Hub container (1..N members + bots + shared schedules) |
| **Unit Cost Efficiency** | Lowest at 1,000+ idle free users, poor ROI before PMF | Unviable for free/multi-seat viewers | **~314 MiB live baseline fits 10–24 paid workspaces per 8–16 GiB ARM64 node (~$2.2–$9/ws/mo)** |
| **Future Evolution** | Locks in premature complexity | Dead end for teams | **Preserves additive `hub_id` columns** (`tenant_context.ts`) so future multi-hub consolidation or sharded control plane remains painless |

**Decision (결정)**: Adopt **Organization/Workspace-per-Hub (NOT per-user)** backed by a **Shared Control Plane (`openhubbot.com`)**.
- Each paid or provisioned workspace runs the existing hardened container (`bun broker.remote-hub.ts` + `/app/bin/peers-hubbot` sidecar) attached to a dedicated `/data/workspaces/<ws_id>/` volume and its own KMS-sealed secrets.
- `hub_id` remains additive on schema tables and `tenant_context.ts` is populated from the workspace binding (`ws_id`) so the domain contract in [`docs/architecture/multi-tenant-hub-core.md`](./multi-tenant-hub-core.md) and [`docs/gates/architecture-gate.md`](../gates/architecture-gate.md) stays intact across Web, Mobile (Flutter), CLI bridges, and future Desktop clients.

---

## 2. System Architecture & Component Boundaries
## 2. 시스템 아키텍처 및 컴포넌트 경계

```mermaid
flowchart TB
    subgraph clients["Clients & Outbound Bridges (No Inbound Ports)"]
        web["Web / Mobile / Desktop Clients"]
        mcp_cli["Claude / ChatGPT Remote MCP Connectors"]
        bot_bridge["User Bot Hosts (peers connect / CLI / OpenBot)"]
    end

    subgraph edge["Edge Router / Gateway (*.openhubbot.com)"]
        tls["Wildcard TLS Termination & Slug Router"]
        auth_mw["Session / JWT Verifier & Header Signer"]
        mcp_pass["Canonical-Origin MCP OAuth & /mcp Router"]
    end

    subgraph cp["Shared Control Plane (openhubbot.com)"]
        cp_auth["OIDC / SSO Auth & Org/Workspace RBAC"]
        cp_bill["Billing & Plan Engine (Stripe / PortOne Webhooks)"]
        cp_prov["Provisioner / Lifecycle Worker & Backup Runner"]
        cp_db[("Control Plane Postgres (Registry, Billing, Audit Log)")]
        kms["Cloud KMS (Per-Workspace KEKs)"]
        r2[("Encrypted Object Storage (S3 / R2 Backups & Media)")]
    end

    subgraph dp["Clean ARM64 Compute Nodes (Dedicated SaaS Data Plane — NEVER A1)"]
        subgraph ws1["Workspace Hub Unit A (ws_a · slug-a)"]
            b1["Bun Broker (:7899) + Vault + MCP OAuth"]
            h1["Rust peers-hubbot Sidecar (loopback)"]
            v1[("/data/workspaces/ws_a (peers.db, hubbot-rust.db)")]
            b1 <--> h1
            b1 --- v1
            h1 --- v1
        end
        subgraph ws2["Workspace Hub Unit B (ws_b · slug-b)"]
            b2["Bun Broker (:7899) + Vault + MCP OAuth"]
            h2["Rust peers-hubbot Sidecar (loopback)"]
            v2[("/data/workspaces/ws_b (peers.db, hubbot-rust.db)")]
            b2 <--> h2
            b2 --- v2
            h2 --- v2
        end
    end

    web -->|"HTTPS / SSE (slug.openhubbot.com)"| tls
    mcp_cli -->|"HTTPS OAuth 2.1 + /mcp"| tls
    bot_bridge -->|"Outbound HTTPS + SSE (Per-Peer Token)"| tls
    web -->|"Signup / Billing / Org Admin (openhubbot.com)"| cp_auth

    tls -->|"Dashboard & /api/*"| auth_mw
    tls -->|"/.well-known/*, /oauth/*, /register, /mcp"| mcp_pass
    tls -->|"Bot Peer-Token Traffic"| b1

    auth_mw -->|"Verify Session & Role"| cp_auth
    auth_mw -->|"Signed X-Workspace-Id & X-User-Role"| b1
    auth_mw -->|"Signed X-Workspace-Id & X-User-Role"| b2
    mcp_pass -->|"Exact Host/Origin Routing"| b1
    mcp_pass -->|"Exact Host/Origin Routing"| b2

    cp_auth --- cp_db
    cp_bill --- cp_db
    cp_prov --- cp_db
    cp_prov -->|"Wrap / Unwrap / Shred KEK"| kms
    cp_prov -->|"Launch / Health / Quota / Stop"| ws1
    cp_prov -->|"Launch / Health / Quota / Stop"| ws2
    cp_prov -->|"Encrypted Hourly Snapshots & Media"| r2
```

### 2.1 Shared Control Plane (`openhubbot.com`)

Owns **multi-tenant identity, commercial state, orchestration, and compliance** — never handles raw chat messages or HubBot tool turns directly:

| Component | Responsibility & Contract |
| :--- | :--- |
| **Signup / Login (OIDC / SSO)** | Email magic-link / passkey + OAuth/OIDC IdP login (Google, GitHub, enterprise OIDC). Issues short-lived signed session cookies / JWTs scoped to `openhubbot.com` (and explicit workspace delegation tokens). |
| **Org & Workspace RBAC** | Three explicit roles per workspace: `owner` (billing, offboarding/delete, token rotation, RBAC), `admin` (bot onboarding, Vault admin, settings, schedules), `member` (dashboard, rooms, tasks, approvals within policy). |
| **Plans & Billing** | Integrates **Stripe** (global) and **PortOne** (KR) checkout/subscriptions. Webhook ingestion enforces **strict idempotency** via a unique `(provider, provider_event_id)` ledger table inside a Postgres transaction, monotonic event timestamp/version checks (guards against out-of-order webhooks), and decoupled state transitions (`active` ↔ `past_due` → `suspended`). |
| **Workspace Registry DB (Postgres)** | Authoritative metadata only: `organizations`, `users`, `memberships`, `workspaces` (`ws_id`, `slug`, `status`, `plan_tier`, `node_id`, `internal_endpoint`, `kms_key_id`, `ram_limit_mb`, `logical_quota_mb`, `physical_cap_mb`), `billing_subscriptions`, `billing_webhook_events`, `backups`, `audit_logs`. |
| **Immutable Audit Log** | Append-only record of workspace creation, role grants/revocations, plan changes, backup/restore runs, secret rotations, export downloads, and cryptographic offboarding shred receipts. |

### 2.2 Edge Router / Gateway (`*.openhubbot.com`)

Single ingress layer (e.g., Caddy / Envoy / Cloudflare Tunnel + Edge Worker / Nginx + auth subrequest) handling wildcard TLS (`*.openhubbot.com`) and strict per-workspace isolation:

1. **Slug Resolution & State Enforcement**:
   - Extracts `<slug>` from `Host: <slug>.openhubbot.com`, resolves `(ws_id, internal_endpoint, status)` from an in-memory cached route table pushed by Control Plane.
   - Blocks non-`active` workspaces immediately (`503` during `provisioning`/`restoring`, `402` or `403` when `suspended`, `410` after `shredded`).
2. **Header Scrubbing & Signed Identity Assertion (Browser / Human Traffic)**:
   - On `/dashboard`, `/board`, `/api/*`, and human `/events` SSE streams, strips any client-supplied `X-Workspace-*`, `X-User-*`, `X-Hub-Assertion-*`, and `X-Forwarded-*` headers before verification.
   - Validates Control Plane session/JWT and active membership for `ws_id`, then attaches a short-lived (e.g., 60s) Ed25519/HMAC-signed assertion:
     - `X-Workspace-Id: <ws_id>`
     - `X-User-Id: <user_id>`
     - `X-User-Role: owner|admin|member`
     - `X-Hub-Assertion-Exp: <unix_ts>`
     - `X-Hub-Assertion-Sig: <sig>`
3. **Per-Peer Bot Traffic (`docs/security-hardening.md` §6)**:
   - Outbound bot bridges (`peers connect`, Mobile, CLI) authenticate with per-peer SHA-256 hashed Bearer tokens issued inside their workspace. The Edge Router routes exclusively to the `<slug>` target without ever exposing or substituting `CLAUDE_PEERS_HUB_TOKEN`.
4. **Public Remote MCP OAuth 2.1 & `/mcp` Routing (`broker/mcp_oauth.ts`)**:
   - `broker/mcp_oauth.ts` defines exact public OAuth discovery and token routes:
     - `/.well-known/oauth-protected-resource` and `/.well-known/oauth-protected-resource/mcp` (RFC 9728)
     - `/.well-known/oauth-authorization-server` and `/.well-known/openid-configuration` (RFC 8414)
     - `/register` (RFC 7591), `/oauth/authorize`, `/oauth/token`, `/oauth/revoke`, and `/mcp`
   - These paths bypass Control Plane browser-cookie redirects and pass directly to the resolved workspace Hub while preserving the exact `Host: <slug>.openhubbot.com`.
   - Because each workspace container sets `CLAUDE_PEERS_PUBLIC_URL=https://<slug>.openhubbot.com` and `PEERS_MCP_ALLOWED_HOSTS=<slug>.openhubbot.com:443`, `resolveOrigin()` in `broker/mcp_oauth.ts` pins both OAuth `issuer` and `aud = https://<slug>.openhubbot.com/mcp` deterministically with zero cross-workspace drift or DNS-rebinding risk.

### 2.3 Per-Workspace Isolated Hub Unit (Data Plane)

Runs the existing official container image (`Dockerfile`: `oven/bun:1-slim` + `/app/bin/peers-hubbot`, non-root `USER bun`, entrypoint `scripts/docker-entrypoint.sh`) with zero multi-tenant rewrite:

- **Dedicated Persistent Volume**: Host bind/LVM/ZFS/XFS project-quota directory `/data/workspaces/<ws_id>/` mounted as `/data` inside the container:
  - `/data/peers.db` (`CLAUDE_PEERS_DB`) — rooms, messages, unified tasks/schedules, peer tokens, Vault ciphertext, workspace OAuth clients/tokens.
  - `/data/hubbot-rust.db` (`HUBBOT_DB_PATH`) — isolated HubBot memory, working plans, jobs, and dreams.
  - `/data/attachments/` (`CLAUDE_PEERS_ATTACHMENT_DIR`) — short-term local cache/staging while durable media offloads to workspace-scoped object storage.
- **Per-Workspace Runtime Environment Contract**:

| Env Variable | Managed SaaS Value / Source | Security Purpose |
| :--- | :--- | :--- |
| `CLAUDE_PEERS_HOST` / `CLAUDE_PEERS_PORT` | `0.0.0.0` / `7899` (published **only** on private overlay/bridge network, never host public interface) | Prevents direct bypass of Edge Router |
| `CLAUDE_PEERS_PUBLIC_URL` | `https://<slug>.openhubbot.com` | Pins canonical OAuth 2.1 `issuer`, `aud`, and report links (`broker/mcp_oauth.ts`) |
| `PEERS_MCP_ALLOWED_HOSTS` | `<slug>.openhubbot.com:443` | Blocks DNS rebinding on `/mcp` (`HTTP 403 dns_rebinding_blocked`) |
| `CLAUDE_PEERS_HUB_TOKEN` | Unique 256-bit secret unwrapped via KMS at launch | Isolates operator auth & OAuth `token_fingerprint` HMAC per workspace |
| `CLAUDE_PEERS_VAULT_MASTER_KEY` | Unique 256-bit secret unwrapped from workspace KMS KEK | Isolates Vault AES-256-GCM encryption; stripped from `peers-hubbot` via `env -u` in `scripts/docker-entrypoint.sh` |
| `CLAUDE_PEERS_ALLOW_SELF_UPDATE` | `0` (hard-locked) | Disables `/api/system/update`; upgrades happen via immutable image rollout |
| `HUB_ID` (future additive wiring) | `<ws_id>` | Binds `tenant_context.ts` & `hub_id` columns to canonical `ws_id` |

---

## 3. Automated Provisioning & Lifecycle State Machine
## 3. 자동 프로비저닝 및 라이프사이클 상태 머신

```mermaid
stateDiagram-v2
    [*] --> requested: Create Workspace API / Paid Checkout
    requested --> provisioning: Slug Reserved & Saga Started
    provisioning --> provision_failed: Volume / Launch / Health Timeout
    provision_failed --> [*]: Compensating Cleanup & Audit Log

    provisioning --> active: /health 200 & Edge Route Registered

    active --> degraded: 3x Health Fail / OOM / Disk >= 95%
    degraded --> active: Backoff Restart Healthy
    degraded --> restoring: Operator or Auto PITR Triggered

    active --> restoring: Point-in-Time Restore Requested
    restoring --> active: Fresh Container Verified & Route Flipped

    active --> suspended: Billing Past-Due / Admin Suspend / Cancel
    degraded --> suspended: Owner Cancel or Hard Quota Breach
    suspended --> active: Payment Recovered / Reactivate

    suspended --> exporting: Offboarding Requested
    exporting --> grace_retention: User Export Bundle Ready (Signed URL)
    grace_retention --> active: Owner Reactivates Within Grace Window
    grace_retention --> shredded: Grace Window Expired (KMS Key Shred + Wipe)
    shredded --> [*]: Immutable Audit Shred Receipt Recorded
```

### 3.1 Provisioning Saga (Idempotent, Target < 30s)

1. **Validate & Allocate**: Validate DNS-safe `<slug>` (`^[a-z0-9][a-z0-9-]{2,30}[a-z0-9]$`, blocking reserved prefixes `www`, `api`, `app`, `auth`, `admin`, `billing`, `docs`, `status`, `mcp`, `hub`, `openhubbot`). Insert `workspaces` row (`ws_id` = UUIDv7, `status = provisioning`) with idempotency key.
2. **Secrets & KMS Envelope**: Create/assign a dedicated KMS key (or per-workspace KMS-wrapped KEK) for `ws_id`; generate unique 256-bit `CLAUDE_PEERS_HUB_TOKEN` and `CLAUDE_PEERS_VAULT_MASTER_KEY`; persist only KMS-wrapped blobs in Control Plane.
3. **Isolated Storage Allocation**: Create `/data/workspaces/<ws_id>/` (`chmod 0700`, UID `bun`) with physical disk cap (e.g., `2 GiB` XFS/ZFS/LVM quota to absorb SQLite WAL + `VACUUM INTO` scratch safely while enforcing the `1 GiB` logical storage quota).
4. **Container Launch with Hard Resource Caps**:
   - Start pinned image digest (`ghcr.io/insightflo/openhubbot@sha256:...`) on workspace-isolated private network.
   - Apply cgroup limits (**provisional pre-benchmark values**, see Section 4.1): `--memory=512m --memory-swap=512m` (base) or `768m–1g` (Pro tier), `--cpus=0.5`, `--pids-limit=256`, `--cap-drop=ALL`, `--security-opt=no-new-privileges:true`, `--read-only` rootfs with `/tmp` tmpfs (`64m`).
5. **Health Gate**: Poll internal `GET /health` (`{"status":"ok","version":...,"peers":0}`) every 1s up to 30s (aligned with `Dockerfile` `HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3`). If unhealthy → execute compensating cleanup (remove container, volume, KMS key), set `provision_failed`, alert.
6. **Atomic Route Activation**: Push `<slug>.openhubbot.com → internal_endpoint` to Edge Router, verify end-to-end TLS `/health` or `/.well-known/oauth-protected-resource` returns `200`, commit `status = active`, record audit entry.

### 3.2 Health Monitoring, Quotas & Backoff

- **30s Health & Telemetry Loop**: Control Plane node agent scrapes container `/health` + cgroup v2 `memory.current`, `memory.peak`, `memory.events (oom_kill)`, `cpu.stat`, logical vs. physical disk usage, and peer count.
- **Quota Enforcement**:
  - **Logical Storage Quota (1 GiB MVP)**: Tracks `peers.db` + `hubbot-rust.db` + workspace object-storage attachments; warns at **80%**, soft-blocks new uploads at **100%** while keeping chat/admin access open so owners can prune or upgrade.
  - **Physical Disk & WAL Safety**: Monitors host volume separately from logical quota; alerts ops at **80%** physical usage and triggers WAL checkpoint (`PRAGMA wal_checkpoint(TRUNCATE)`) before disk exhaustion.
- **Auto-Restart Backoff**: On crash or 3 consecutive `/health` failures, restart with bounded exponential backoff (`5s → 15s → 45s → 120s`). After 4 failures in 15 min, transition to `degraded`, freeze restart loop, preserve logs/metrics, and page operator.

### 3.3 Online Backup & Deterministic Point-in-Time Restore

Per [`docs/storage-and-backup.md`](../storage-and-backup.md), raw `cp` of live WAL-mode SQLite files is **strictly forbidden**.

1. **Hourly Online Snapshot**:
   - Run online backup (`sqlite3.backup()` or `PRAGMA busy_timeout = 10000; VACUUM INTO '/tmp/snap-....db'`) against **both** `/data/peers.db` and `/data/hubbot-rust.db`.
   - Run `PRAGMA integrity_check;` on every snapshot before upload; fail loudly and retry if output is not `ok`.
   - Attachments are synced incrementally to workspace-isolated object storage (`s3://<bucket>/workspaces/<ws_id>/attachments/`), keeping container disk lean.
2. **Per-Workspace Encrypted Object Prefix**:
   - Encrypt snapshots with the workspace's KMS-derived DEK (AES-256-GCM / envelope encryption) and upload to `workspaces/<ws_id>/backups/<utc-stamp>/` with a signed SHA-256 manifest.
   - Retention: hourly for 24h, daily for 14d (Starter) / 30d (Pro), plus mandatory pre-upgrade snapshot.
3. **Deterministic Point-in-Time Restore (PITR)**:
   - Provision a **fresh container + clean empty volume** (eliminating stale `-wal`/`-shm` hazards).
   - Fetch target timestamp manifest from R2/S3, decrypt via workspace KMS key, verify SHA-256 + `PRAGMA integrity_check = ok`, place `peers.db` & `hubbot-rust.db` (`chmod 600`, UID `bun`).
   - Boot container, assert `GET /health == 200` and schema/row-count sanity, then atomically switch Edge Router upstream to the restored container and retire the old one.
4. **Restore Drill Acceptance Test (Automated)**:
   - Weekly (and on every release candidate) automated drill selects a synthetic canary workspace backup, restores it into an ephemeral container on a clean node, verifies: (a) `/health == 200`, (b) exact message/task/schedule/job counts match manifest, (c) a seeded Vault entry decrypts cleanly with the workspace KEK, (d) MCP OAuth metadata resolves to the canonical origin, and (e) end-to-end RTO **< 3 minutes**.

### 3.4 Offboarding, Export & Cryptographic Shred

1. **Suspend Ingress (`suspended`)**: Edge Router immediately blocks workspace ingress; container stops (halting scheduled routines and external webhooks); active sessions and peer traffic terminate cleanly.
2. **User-Owned Export Bundle (`exporting`)**: Produce a clean, portable archive (`peers.db`, `hubbot-rust.db`, JSON task/room summary, and attachments — stripping platform-internal tokens) delivered via time-limited signed URL (24h–72h).
3. **Grace Retention Window (`grace_retention`)**: Hold encrypted volume/backups for 14–30 days (per plan/legal requirement) to allow accidental-cancellation recovery.
4. **Cryptographic Shred & Audit Receipt (`shredded`)**:
   - **Cryptographic erasure**: Schedule/execute destruction of the workspace's dedicated KMS KEK, immediately rendering all existing encrypted backups and Vault ciphertexts permanently unrecoverable.
   - Delete container, `/data/workspaces/<ws_id>/` volume, R2/S3 workspace prefix, and Edge route entry.
   - Write an immutable **Audit Shred Receipt** (`ws_id`, `org_id`, `kms_key_id`, `destroyed_at`, `actor`, `receipt_sha256`) to Control Plane Postgres.

---

## 4. Provisional Quotas, Unit Economics & Pre-Launch Benchmark Calibration
## 4. 잠정 쿼터 · 초기 유료 고객 단위 경제성 · 출시 전 벤치마크 보정 계획

> [!IMPORTANT]
> **Pre-Benchmark Caveat (벤치마크 전 잠정치)**: All per-workspace quotas and node packing ratios below are **provisional assumptions** derived from A1's single-workspace live cgroup baseline (~314 MiB `MemoryCurrent`, ~375 MiB sum of separate peaks). Final tier limits and pricing MUST be calibrated against the Section 4.4 container benchmark before commercial launch.

### 4.1 MVP Provisional Workspace Quotas (Pre-Benchmark Assumptions)

| Resource | Starter Tier (Provisional) | Pro / Expansion Tier (Provisional) | Accounting & Notes |
| :--- | :--- | :--- | :--- |
| **Container RAM** | **512 MiB** hard cap (no swap) | **768 MiB – 1 GiB** hard cap (no swap) | Explicitly sized to guarantee active SSE streams and scheduled routines without OOM |
| **CPU** | **0.25 – 0.5 vCPU** shared + burst | **0.5 – 1.0 vCPU** shared + burst | Pre-benchmark assumption; monitor `cpu.stat` throttling under concurrent HubBot turns |
| **Logical Storage Quota** | **1 GiB** logical | **5 GiB** logical | Attachments decoupled to object storage; DB WAL/headroom & encrypted backups accounted separately; **track both logical quota and physical volume usage** (e.g., 2 GiB physical volume cap on Starter) |
| **Backup Retention** | Hourly (24h) + Daily (14d) | Hourly (24h) + Daily (30d) | Stored encrypted in per-workspace R2/S3 prefix |

### 4.2 Initial Paid Customer Hosting Infrastructure Unit Economics (5 / 20 / 50 Workspaces)

Assumes **dedicated clean ARM64 compute nodes** (e.g., Hetzner CAX / Oracle / AWS Graviton class: 8 GiB node packing ~10–12 base workspaces with ~1.5 GiB OS/agent headroom and **0 swap**; 16 GiB node packing ~20–24 workspaces with mix of Starter/Pro tiers) + managed Control Plane Postgres + Cloudflare R2/S3 encrypted backups + KMS/monitoring.

| Cost Component (Monthly USD) | **5 Paid Workspaces** | **20 Paid Workspaces** | **50 Paid Workspaces** |
| :--- | :---: | :---: | :---: |
| **Clean ARM64 Compute Nodes** (NEVER A1) | `$7.00 – $18.00` *(1× 8 GiB node)* | `$20.00 – $45.00` *(2× 8 GiB or 1× 16 GiB + headroom)* | `$55.00 – $115.00` *(3× 16 GiB N+1 + tier mix)* |
| **Control Plane + Managed Postgres** | `$7.00 – $18.00` | `$20.00 – $40.00` | `$35.00 – $65.00` |
| **R2 / S3 Encrypted Backups & Media** | `$0.50 – $2.00` | `$3.00 – $8.00` | `$8.00 – $18.00` |
| **KMS, DNS/TLS, Logs & Monitoring** | `$1.00 – $7.00` | `$7.00 – $17.00` | `$12.00 – $22.00` |
| **Total Monthly Infra Cost** | **`$15.50 – $45.00`** | **`$50.00 – $110.00`** | **`$110.00 – $220.00`** |
| **Infra Cost / Workspace / Month** | **`$3.10 – $9.00`** | **`$2.50 – $5.50`** | **`$2.20 – $4.40`** |

*Range low end reflects cost-efficient bare/VPS ARM64 (e.g., Hetzner CAX + Cloudflare R2 + lean Postgres); high end reflects hyperscaler ARM64 (e.g., AWS Graviton + RDS + KMS + managed observability).*

### 4.3 Strict Separation of LLM API Cost & Break-Even Pricing Floor

**Hub Hosting Infrastructure Cost (`$2.20 – $9.00/ws/mo`) MUST be accounted completely separately from LLM API Cost:**

| Model | How LLM Spend Is Handled | Margin & Risk Profile |
| :--- | :--- | :--- |
| **Mode A: BYOK (Recommended Default for MVP)** | Customer enters their own OpenAI/Anthropic/Gemini API key into their isolated workspace Vault (`broker/vault.ts`). | **$0 LLM COGS** to OpenHubBot; predictable >75–85% hosting gross margin even under heavy routine usage. |
| **Mode B: Plan-Metered Included Credits** | Control Plane proxies or meters workspace token spend against a **hard monthly dollar cap** (e.g., `$5` or `$10` included) + opt-in overage or automatic fallback to BYOK. | Prevents a single looping routine or heavy summarization job from creating negative gross margin. |

**Break-Even Pricing Floor (Illustrative, Pending Benchmark Calibration)**:
- At 20–50 paid workspaces, infra COGS is `$2.20 – $5.50/ws/mo` plus ~`3.5%` payment processing (Stripe/PortOne) and fixed support overhead.
- **BYOK Starter Floor**: Break-even infra floor is ~$6–$10/mo; targeting **75–80% gross margin** puts commercial Starter pricing at **$19 – $29 / workspace / month** (and **$49+ / workspace / month** for Pro `768 MiB – 1 GiB` RAM + 5 GiB logical storage).
- **Bundled-LLM Tier Floor**: Add `1.35×` of the hard-capped monthly LLM credit allowance on top of the BYOK base price.

### 4.4 Required Pre-Launch Container Benchmark & Cost Model Calibration Plan

Before finalizing workspace quotas, node density, or public plan pricing, execute this **4-scenario container benchmark** on a **dedicated clean ARM64 test node** (or local Docker with strict cgroup v2 limits — **NEVER on A1**):

| Scenario | Setup & Workload | Metrics to Record | Calibration Decision Rule |
| :--- | :--- | :--- | :--- |
| **B1. Cold Start** | Empty `/data` volume, fresh container with `512 MiB` RAM cap & `0.5 vCPU` | Time to `/health == 200`, boot `memory.current`, `memory.peak` | Must boot < 10s with peak < 250 MiB |
| **B2. Warm Idle (A1-Scale Data)** | Seeded realistic dataset (~40 peers, 20k messages, 300 schedules, 1,800 jobs), 30 min idle | Steady-state combined cgroup `memory.current`, CPU %, WAL size | Establishes baseline idle packing floor |
| **B3. Active SSE + Routines + Backup** | 10 concurrent SSE clients + 20 bot heartbeats + scheduled routine + HubBot multi-turn + concurrent online `VACUUM INTO` backup | **Simultaneous combined cgroup `memory.peak`** (replaces A1 sum-of-peaks estimate), `cpu.stat` `nr_throttled`, p95 API latency, peak WAL/temp disk | If simultaneous peak > **420 MiB**, raise Starter base RAM cap to **768 MiB** and recalculate Section 4.2 packing density |
| **B4. Multi-Container Density** | 8–12 containers on a clean 8 GiB ARM64 node with staggered bursts, `--memory-swap` equal to `--memory` | OOM kill count (`0` required), host swap (`0 B` required), p99 `/health` | Sets official `max_workspaces_per_node` constant for scheduler |

---

## 5. Security & Trust Boundaries + Phased Prototype Plan
## 5. 보안 · 신뢰 경계 및 단계별 프로토타입 실행 계획 (승인 게이트)

### 5.1 Threat Model & Security Controls Checklist

| Threat Vector | Concrete Mitigation Grounded in Codebase |
| :--- | :--- |
| **Cross-Workspace Routing / Header Spoofing** | Edge Router strictly validates `<slug>` against Postgres registry; strips all inbound `X-Workspace-*`, `X-User-*`, and `X-Hub-Assertion-*` headers; signs delegated identity with short-lived Ed25519/HMAC assertion verified inside workspace broker against its bound `ws_id`. |
| **OAuth 2.1 Issuer / Redirect / Token Bleed (`broker/mcp_oauth.ts`)** | Dedicated SQLite DB per workspace + `CLAUDE_PEERS_PUBLIC_URL=https://<slug>.openhubbot.com` + `PEERS_MCP_ALLOWED_HOSTS=<slug>.openhubbot.com:443`. Every access token check enforces `resource === expectedResource`, `hub_id === hubId`, and per-workspace `token_fingerprint` HMAC. Exact redirect URI matching + PKCE S256 remain enforced. |
| **Vault KEK & Secret Compromise (`broker/vault.ts`)** | Per-workspace KMS-sealed `CLAUDE_PEERS_VAULT_MASTER_KEY` (no shared master key, no plaintext `.vault.key` fallback in SaaS mode). `scripts/docker-entrypoint.sh` already strips `CLAUDE_PEERS_VAULT_ADMIN_KEY` & `CLAUDE_PEERS_VAULT_MASTER_KEY` (`env -u`) before spawning `peers-hubbot`. |
| **Container Escape & Lateral / Metadata SSRF** | Non-root `USER bun`, `--cap-drop=ALL`, `no-new-privileges`, read-only rootfs, `--pids-limit=256`, `CLAUDE_PEERS_ALLOW_SELF_UPDATE=0`. Host egress firewall blocks cloud metadata IPs (`169.254.169.254`, `fd00:ec2::254`), host RFC1918 networks, Control Plane Postgres, and inter-workspace container-to-container traffic. |
| **Secret Leakage in Logs / Backups / URLs** | Zero bearer tokens in argv or query strings (`docs/security-hardening.md`), `redactVaultText()` active for >=16-char secrets, per-peer SHA-256 hashed tokens, KMS-encrypted R2/S3 snapshots, and secret-scrubbed telemetry. |
| **A1 Production Contamination** | Hard policy & CI/provisioner guardrail: A1 host is never registered in Control Plane `nodes` table; all benchmarks and prototypes run on isolated local or clean cloud nodes. |

### 5.2 Phased Prototype Plan (Approval-Gated)

Every phase requires explicit operator approval before advancing; **no live infrastructure or runtime code changes occur until Phase 0 is approved**.

- **Phase 0 — Local / Clean Single-Node Provisioner Prototype (Approval Gate 0 → 1)**:
  - **Deliverable**: Minimal Docker Compose + CLI/HTTP provisioner spinning up **2 synthetic workspaces** (`ws-alpha`, `ws-beta`) behind a local wildcard reverse proxy (`alpha.localtest.me`, `beta.localtest.me`).
  - **Automated Verification Suite**:
    1. End-to-end provision → `/health == 200` → distinct `/.well-known/oauth-protected-resource` canonical origins.
    2. Cross-workspace isolation assertions (alpha peer token rejected by beta; alpha Vault KEK cannot decrypt beta Vault; spoofed headers rejected).
    3. Automated online backup (`peers.db` + `hubbot-rust.db`) → deterministic PITR into a fresh container → integrity & row-count verification.
    4. Automated offboarding export bundle + KMS/local-KEK shred + volume removal.
    5. Execute **Section 4.4 Benchmark Suite (B1–B4)** on a clean ARM64 node and publish calibrated quotas & pricing floor.
- **Phase 1 — Control Plane Auth, Billing & Wildcard TLS MVP (Approval Gate 1 → 2)**:
  - **Deliverable**: Shared Control Plane (`openhubbot.com`) with OIDC/SSO, Org/Workspace RBAC, Postgres registry, Stripe/PortOne idempotent webhook handler, wildcard TLS (`*.openhubbot.com`), KMS envelope integration, and hourly encrypted R2 backups on 1–2 dedicated clean ARM64 nodes (target: first **5–20** paid workspaces).
  - **Exit Criteria**: Security review pass, automated weekly restore drill green (RTO < 3 min), Architecture Gate & Living Operator Manual updated for any new env/CLI contracts.
- **Phase 2 — Multi-Node Scheduler & Elastic Tiers (Approval Gate 2 → 3)**:
  - **Deliverable**: Multi-node bin-packing placement scheduler, zero-data-loss workspace live migration (`drain → online backup → restore on target node → atomic route flip`), optional plan-metered LLM proxy with hard spend caps, and custom domain support (target: **50+** paid workspaces).

### 5.3 Architecture Gate Alignment (`docs/gates/architecture-gate.md`)

- **Domain SSOT preserved**: 2-level model (`Topic Room → Unified Task=Schedule`, default owner `hubbot`) remains untouched inside every workspace Hub.
- **Client-agnostic HTTP+SSE boundary preserved**: Web, Flutter Mobile, CLI bridges, and future Desktop clients speak the exact same protocol against `https://<slug>.openhubbot.com`.
- **Lean Hub Core**: Heavy local execution (CLI bridges, local filesystem, Playwright/private web sessions) remains strictly on user/bridge machines over outbound-only HTTPS+SSE.
- **Attachments decoupled**: Large media offloads to workspace-scoped object storage, keeping container volumes and SQLite lean.
- **Living Operator Manual trigger**: When Phase 1 introduces any new Go `peers` CLI flags, env discovery order, or HubBot operator tools, `services/hubbot-rust/crates/hubbot-rig/src/operator_manual.rs` MUST be updated in the same PR.
