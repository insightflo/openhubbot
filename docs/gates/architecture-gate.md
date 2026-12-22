# Architecture Gate (peers_bridge / OpenHubBot)

Every API, DB, HubBot, or cross-layer change MUST satisfy all items below at **Gate 1 (Plan)** before implementation begins.

## 1. Domain SSOT Hierarchy (2-Level Model)
- **Level 1 — Topic Room (`주제방`) = Goal / Task Group Container**:
  - A project/topic room (e.g. `Merry Shipmas 2026`) is a **group/goal**, NEVER a standalone unassigned task card.
- **Level 2 — Task = Schedule (`업무 = 일정`)**:
  - Tasks and Schedules are ONE unified entity: items with `scheduled_at` (or recurrence) appear on the timeline; items without appear on Board/List.
  - **No Unassigned (`미배정`) state**: every task/schedule MUST have a responsible owner bot, defaulting to `hubbot` when none is specified.
  - `task:N` topic rooms are created ONLY when real worker bots (non-`hubbot`) are assigned; `hubbot` operates in `direct:hubbot`.
  - `task:<id>` rooms are created lazily on `open_room: true` or the first `task:<id>` message; snapshots include additive `message_count` and `is_ghost` fields for client-neutral ghost-room filtering.

## 2. Multi-Tenant Hub Core & Client-Agnostic Boundary
- **Central Hub Core stays lean**: auth, tenant-isolated DB (`hub_id`, defaulting to `'default'` via `tenant_context.ts`), HTTP+SSE fan-out, and push notifications.
- **Client-agnostic API**: ALL business rules and state live in the server HTTP+SSE API so Web (reference client), Mobile (Flutter), and future Desktop App share one contract.
- **Heavy local work stays out of Hub Core**: CLI bridges, local files, and Playwright/web-session browser automation run on client/bridge machines, NOT inside the central server.
- **Media/Attachments**: keep large binary assets decoupled from core DB/process memory (object-storage ready).

## 3. Agent & Code Integrity
- **HubBot is LLM-native**: zero regex-based intent routing or hard-coded robotic reply templates in Rust (`engine.rs`); guide behavior via tools, structured context, and concise proactive guidelines (`aim` / Chief-of-Staff).
- **Privacy boundary**: keep any user-private web-session orchestration strictly outside the public `openhubbot` repository; only generic engine primitives belong in public code.
- **Living Operator Manual (2-layer contract)**: Any feature change altering Go `peers` CLI flags/modes, env discovery, or HubBot operator-facing tools MUST update `services/hubbot-rust/crates/hubbot-rig/src/operator_manual.rs` in the same change (verified at Architecture Gate; CI verifies manual->code drift for referenced flags, tools, env order, topic parity, and Dockerfile transitive imports). The shipped Rust baseline (`operator_manual.rs`) is always authoritative. Broker-side notes (`hubbot_manual_notes`) use the same Bearer auth as `/hubbot/memories`; HubBot LLM writes always require human confirmation. Note content is single-line, bounded, secret/PII-screened, CAS-guarded (`revision_ms`), and dreaming only flags stale/version-mismatched notes without ever auto-deactivating them.
- **Schema & atomicity**: multi-table writes (e.g. unified Task + Schedule creation) MUST run inside a single DB transaction, with indexed batch joins (zero N+1 queries).
