# Multi-Tenant Hub Core Foundation

## Purpose

Peers Bridge is evolving from a single local hub with a web dashboard into a lightweight central Hub Core that can serve several client types without changing the domain contract. This document records the Phase 1 foundation: tenant context is explicit, the API boundary stays client-agnostic, and tasks plus schedules share one server-side model.

## Target shape

```text
Desktop app ----\
Mobile app -----+--> central Hub Core: auth + tenant-isolated state + HTTP/SSE + push
CLI bridge -----/
Web dashboard --/
```

The web dashboard is the current reference client, not the owner of business rules. Desktop, mobile, CLI, and future embedded clients must be able to use the same HTTP and SSE contract.

## Tenant context

`tenant_context.ts` defines the initial tenant boundary:

- `DEFAULT_HUB_ID = "default"`
- `HubTenantContext.hubId` identifies the isolated hub tenant.
- `HubTenantContext.ownerUserId` remains `null` for self-hosted single-operator deployments.
- `HubTenantContext.planTier` starts as `self_host`, with `cloud_free` and `cloud_pro` reserved for the future hosted service.

Phase 1 resolves every request to the `default` hub. New tenant-aware tables and APIs should nevertheless treat `hub_id` as part of the ownership boundary from the start so later cloud migration does not require rewriting domain invariants.

## Client-agnostic Hub Core boundary

The central Hub Core owns only portable responsibilities:

1. Authentication and tenant resolution.
2. Tenant-isolated durable state.
3. HTTP APIs and SSE fan-out.
4. Push notification fan-out.
5. Small media metadata and references suitable for object storage later.

Heavy local work stays on client or bridge machines:

1. CLI process supervision and local bridge adapters.
2. Local filesystem inspection.
3. Browser automation or user-private web sessions.
4. Desktop or mobile platform integration.

This separation keeps the central core small enough to run as a self-hosted service or as a multi-tenant cloud control plane.

## Unified Task and Schedule SSOT

Tasks and schedules are one domain entity. An item with `scheduled_at` appears in timeline views, while an item without it appears in board and list views. The server API is the single source of truth for this invariant.

Phase 1 guarantees:

1. Every task has an owner. Empty or omitted assignees normalize to `hubbot`.
2. `hubbot` is the built-in coordinator and may own one-off or recurring schedule entries.
3. `task:N` rooms exist only for real worker assignees. The coordinator default never creates phantom worker rooms or dispatch messages.
4. Creating a task with `scheduled_at` writes the task and its linked `bot_schedules` row in one database transaction.
5. Task list and snapshot responses expose `next_schedule` through indexed batch joins rather than per-task queries.

## Migration direction

Phase 1 is intentionally additive. Existing self-hosted data remains in the `default` tenant, while the API contract and documentation now make the tenant boundary explicit. Later phases can add authenticated users, per-hub databases or schemas, cloud plan enforcement, and native client shells without changing the unified task and schedule contract.
