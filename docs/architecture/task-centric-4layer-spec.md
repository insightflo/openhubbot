# Task-Centric 4-Layer Domain & Unified Workspace Specification (P1)

> **Status**: Design Specification v2 (P1 Architecture & API Contract, Docs-Only · Review-Hardened)  
> **Baseline**: A1 Read-Only Production Snapshot (`2027-01-01`) · Repo `HEAD` `5b2abe67`  
> **Compliance**: `docs/gates/architecture-gate.md` · `docs/gates/ui-gate.md` · `docs/architecture/multi-tenant-hub-core.md`  
> **Execution Gate**: **G3-A** (PR-1 + PR-2) starts ONLY after **G1-A** (`jobs.rs` waiting continuity fix) merges and UI wireframe validation passes; **G3-B** (PR-3 Mobile + Home KPI enhancements) follows G3-A.

---

## 1. Problem Statement & Live Baseline (A1 Read-Only Snapshot 2027-01-01)

### 1.1 Production Data Baseline (`peers.db` vs `hubbot-rust.db`)

현재 OpenHubBot / Peers Bridge의 업무 원장과 런타임 실행 이력은 **두 개의 분리된 SQLite DB**에 저장되어 있으며, 도메인 원장(`peers.db`)과 Rust 사이드카 런타임(`hubbot-rust.db`) 사이에 식별자 연결이 없다. 또한 `human_approvals`에도 `task_id` 컬럼이 없어 `room_id = NULL`인 대다수 `hubbot` 담당 업무가 승인과 정확히 매칭되지 않는다.

| Store / Table | A1 Live Snapshot (2027-01-01) | Current Linkage State |
| :--- | :--- | :--- |
| `peers.db` · `tasks` | **63 open** | **15/63**만 `room_id` 보유(**48/63**은 `room_id = NULL`, 주로 `hubbot` 담당), **0/63**에 명시적 `org_unit_id` / `business_unit_id` 영속 저장 (조회 시 `broker/executive_overview.ts`의 `unique_role` / `cycle_bet` 파생 추론에 의존) |
| `peers.db` · `bot_schedules` | **101 open** | **101/101**이 `task_id -> tasks.id` 연결 (Task=Schedule SSOT 100% 준수), **34/101**에 `room_id` 보유 |
| `peers.db` · `human_approvals` | Pending & historical cards | **`task_id` 컬럼 없음** (`source_room_id`만 보유 -> `direct:hubbot` 승인이 특정 `tasks.id`와 구분되지 않음) |
| `hubbot-rust.db` (96.24 MB) · `hubbot_jobs` | **1,876 rows** | **`source_room_id`만 존재** (`task_id` 없음, `schedule_id` 없음 -> 0% 직접 연결) |
| `hubbot-rust.db` · `hubbot_working_plans` | Active/historical plans | `scope_key` (`direct:hubbot` \| `task:<id>` \| `grp:<id>` \| `schedule:<id>` \| `approval:<id>` \| `job:<id>`) 단독 키 |
| `hubbot-rust.db` · `hubbot_handoffs` | **529 rows** | `scope_key` + `job_id`만 보유 (`job_id` 인덱스 없음) |
| `hubbot-rust.db` · `hubbot_job_progress` | Watched card snapshots | `job_id` PK + `request_message_id` / `plan_json` / `direction_json` (채팅 말풍선 앵커 전용) |

### 1.2 Why Users Experience Fragmentation Today

1. **협소한 업무 상세 서랍 (`#taskInspectorDrawer`, `web/dashboard/js/40-board-routing.js`)**:
   - `#object=task:<id>` 진입 시 `resetBoardFiltersForRoute()`가 보드 필터를 초기화하고 우측 좁은 서랍을 연다.
   - `GET /api/tasks/:id`는 `tasks` 기본 필드, `updates_json`, 단일 `next_schedule` 요약만 반환하므로 연결된 전체 일정, `hubbot_jobs`, `working_plan` 단계, `handoffs`, 정확한 승인(`human_approvals`)을 한눈에 볼 수 없다.
2. **분리된 일정 서랍 (`#scheduleInspectorDrawer`, `web/dashboard/js/85-schedule-agenda-inspector.js`)**:
   - `bot_schedules`가 101/101로 `task_id`에 연결되어 있음에도 일정 클릭 시 별도 서랍이 열리며, 해당 일정의 실행 작업(`hubbot_jobs`)이나 상위 업무 진행/승인과 단절된다.
3. **채팅 작업 카드 & 설정 내 작업 목록 (`76-messenger-job-cards.js`, `78-hubbot-jobs.js`)**:
   - `.job-card` / `#ktmJobPanel`과 `#hubbotJobList`는 `GET /api/hubbot/jobs` -> Rust `GET /internal/jobs`를 직접 조회하며, `direct:hubbot` 다단계 작업이 `tasks.id`와 연결되지 않아 보드/일정/경영 홈에서 추적하거나 안전하게 업무로 승격할 경로가 없다.

---

## 2. 4-Layer Domain Model (Aligned with `docs/gates/architecture-gate.md` §1)

`docs/gates/architecture-gate.md` §1의 **2단계 도메인 SSOT (`Level 1 주제방 = 목표/그룹 컨테이너` -> `Level 2 업무 = 일정`)** 소유권을 절대 역전시키지 않으면서, 런타임 실행 이력(`작업 = Job/Run`)과 협업 대화 맥락(`대화방 = Room`)을 명시적으로 정렬한다.

| Axis | Layer Term | Authoritative Store & PK | Domain Ownership & Invariants |
| :--- | :--- | :--- | :--- |
| **Domain SSOT Level 1 (Group)** | **작업그룹·주제방 (Topic Room / Context Room)** | `peers.db` · `rooms.id` (`grp:*` \| `task:<id>` \| `direct:*`) | **협업·목표 그룹 컨테이너**. ① `grp:*` 주제방(`tasks.parent_room_id`)은 목표/업무 그룹 컨테이너이며 절대 단독 미배정 업무 카드가 되지 않는다. ② `task:<id>` 방은 비-`hubbot` 실무 봇이 배정되고 `open_room: true` 또는 첫 메시지 발생 시에만 지연 생성(`message_count` / `is_ghost` 필터). ③ `direct:hubbot` / `direct:<bot>`은 코디네이터 및 1:1 DM. 대화방은 협업 맥락 컨테이너일 뿐 `tasks`의 SSOT 소유권을 대체하거나 역전하지 않는다. |
| **Domain SSOT Level 2a (Goal)** | **업무 (Task)** | `peers.db` · `tasks.id` | **목표 SSOT**. 무엇을 달성할지(`title`, `description`, `status`, `priority`, `due_at`), 책임 담당(`assignees_json`, 미배정 금지, 기본 `["hubbot"]`), 사용자 명시 귀속(`org_unit_id`, `business_unit_id`)의 단일 원본. |
| **Domain SSOT Level 2b (When)** | **일정 (Schedule)** | `peers.db` · `bot_schedules.id` (`task_id -> tasks.id`) | **언제 실행할지(시간 축 투영)**. `tasks.id`와 동일한 통합 업무 엔티티의 시간 배치(`scheduled_at`, `duration_min`, `status`), 반복 규칙(`bot_schedule_series.task_id`), 기상 감사(`bot_schedule_wake_attempts.schedule_id`). `scheduled_at` 포함 생성 시 단일 `peers.db` 트랜잭션으로 동시 커밋. |
| **Runtime Extension (Execution)** | **작업 (Job / Run)** | `hubbot-rust.db` · `hubbot_jobs.id` (`task_id?`, `schedule_id?`) | **실행·재시도·핸드오프 이력**. 런타임 실행 세션(`background` \| `detached_turn` \| `routine`), 단계 계획 참조(`hubbot_working_plans`), 진행 카드(`hubbot_job_progress`), 핸드오프(`hubbot_handoffs`), 대기 아웃리치(`hubbot_pending_outreach`). 단순 1턴 질의는 `task_id = NULL` 유지. |

### 2.1 Entity-Relationship Diagram (Cross-DB Logical Model)

```mermaid
erDiagram
    ROOMS ||--o{ TASKS : "parent_room_id / room_id (0..N)"
    COMPANY_UNITS ||--o{ TASKS : "explicit org_unit_id / business_unit_id (0..N)"
    TASKS ||--o{ BOT_SCHEDULES : "task_id (0..N, single-tx on create)"
    TASKS ||--o{ BOT_SCHEDULE_SERIES : "task_id (0..N)"
    BOT_SCHEDULES ||--o{ BOT_SCHEDULE_WAKE_ATTEMPTS : "schedule_id (0..N)"
    TASKS ||--o{ HUMAN_APPROVALS : "NEW task_id (0..N exact correlation)"
    TASKS ||--o{ HUBBOT_JOB_TASK_PROMOTIONS : "task_id (0..N durable outbox)"
    TASKS ||--o{ HUBBOT_JOBS : "verified logical task_id (0..N cross-DB)"
    BOT_SCHEDULES ||--o{ HUBBOT_JOBS : "verified logical schedule_id (0..N optional)"
    HUBBOT_JOBS ||--o| HUBBOT_JOB_PROGRESS : "job_id (0..1 card snapshot)"
    HUBBOT_JOBS ||--o{ HUBBOT_HANDOFFS : "job_id (0..N retry/handoff)"
    HUBBOT_JOBS }o--o| HUBBOT_WORKING_PLANS : "ref-only plan_scope_key + instance_id (no clone)"

    ROOMS {
        text id PK "grp:* | task:N | direct:*"
        text name
        text type
    }
    COMPANY_UNITS {
        int id PK
        text unit_kind "org | business | unit"
        text name
    }
    TASKS {
        int id PK
        text title
        text status "queued|in_progress|review|done"
        text assignees_json "default ['hubbot']"
        text room_id FK "lazy task:N"
        text parent_room_id FK "grp:*"
        text source_room_id
        int org_unit_id FK "explicit user-approved only"
        int business_unit_id FK "explicit user-approved only"
        text due_at
        int version
    }
    BOT_SCHEDULES {
        int id PK
        int task_id FK "101/101 linked"
        text bot_id
        text scheduled_at
        int duration_min
        text status "pending|done|hold|deferred"
        text room_id
    }
    BOT_SCHEDULE_SERIES {
        int id PK
        int task_id FK
        int active
    }
    BOT_SCHEDULE_WAKE_ATTEMPTS {
        int id PK
        int schedule_id FK
        text bot_id
        text woken_at
        int reply_message_id
    }
    HUMAN_APPROVALS {
        int id PK
        int task_id FK "NEW additive nullable"
        text source_room_id
        text status "pending|approved|rejected|revised|cancelled"
        text title
    }
    HUBBOT_JOB_TASK_PROMOTIONS {
        int job_id PK "UNIQUE authoritative claim"
        text mutation_id UK "idempotent replay key"
        int task_id FK "claimed target task"
        int schedule_id FK "optional"
        text state "pending_link|linked|failed"
        int attempt_count
        text updated_at
    }
    HUBBOT_JOBS {
        int id PK
        int task_id "NEW additive nullable (verified only)"
        int schedule_id "NEW additive nullable (verified only)"
        text kind "background|detached_turn|routine"
        text status "queued|running|waiting|completed|failed|cancelled"
        text source_room_id
        text progress_detail
        text created_at
    }
    HUBBOT_JOB_PROGRESS {
        int job_id PK
        int request_message_id
        text plan_json
        text direction_json
    }
    HUBBOT_WORKING_PLANS {
        text scope_key PK "single mutable owner"
        text instance_id
        text goal
        text phase "active|paused|blocked|complete"
        text steps_json
        int revision
    }
    HUBBOT_HANDOFFS {
        int id PK
        text scope_key
        int job_id FK
        int handoff_depth
        text trigger
        text packet_json
    }
```

### 2.2 Architecture Flow & Cross-DB Boundary

```mermaid
flowchart LR
    subgraph Clients["Client-Agnostic Consumers"]
        WEB["Web Dashboard (#tasks/:id, 43-task-workspace.js)"]
        MOB["Flutter Mobile (task_workspace_screen.dart)"]
    end

    subgraph Broker["Hub Core Broker (Bun, tenant_context hub_id)"]
        API["Operator HTTP + SSE (/api/tasks/:id/workspace, /api/tasks, /api/hubbot/jobs/:id/promote-task)"]
        RECON["Promote Outbox Reconciler & Authoritative Backfill Verifier"]
        PEERSDB[("peers.db: tasks, bot_schedules, human_approvals, hubbot_job_task_promotions, rooms")]
        API --> PEERSDB
        RECON --> PEERSDB
    end

    subgraph Sidecar["Rust HubBot Sidecar (peers-hubbot, Bearer hub_token)"]
        INT["Internal API (/internal/jobs, /internal/jobs/:id/link, /internal/jobs/backfill-links)"]
        RUSTDB[("hubbot-rust.db: hubbot_jobs, working_plans, handoffs, job_progress")]
        INT --> RUSTDB
    end

    WEB -->|"Operator Token / Dashboard Cookie + SSE"| API
    MOB -->|"Operator Token + SSE"| API
    API -->|"Batched Internal HTTP (Zero N+1, Fail-Open / unmeasured)"| INT
    RECON -->|"Idempotent Link Replay & Verified Backfill"| INT
```

### 2.3 Architecture Gate Invariant Matrix

| Architecture Gate Invariant | Compliance Contract |
| :--- | :--- |
| **2-Level Domain SSOT Preservation** | `grp:*` 주제방 = 목표/그룹 컨테이너, `tasks` + `bot_schedules` = 통합 `업무 = 일정` SSOT. 런타임 `Job/Run`은 SSOT에 귀속되는 실행 확장 계층이며, Room은 협업 컨테이너로서 소유권을 역전하지 않는다. |
| **No Unassigned Tasks (`미배정` 금지)** | 모든 `tasks` 생성·승격 경로는 `assigneesWithDefaultTaskOwner()`로 `["hubbot"]` 기본 담당을 보장한다. |
| **Lazy `task:N` Rooms** | `hubbot` 단독 업무는 `direct:hubbot` 또는 `parent_room_id`를 유지하며 유령 `task:N` 방을 만들지 않는다. `POST /api/tasks/:id/room`은 실무 봇 배정 또는 명시 열기 요청 시에만 호출하며 `message_count`/`is_ghost` 계약을 보존한다. |
| **Single-Transaction Writes & Outbox** | `tasks` + `bot_schedules` + `hubbot_job_task_promotions` 클레임은 단일 `peers.db` 트랜잭션(`BEGIN IMMEDIATE`)으로 커밋하고, 크로스-DB Rust 링크는 아웃박스/리컨실러로 최종 일관성을 보장한다. |
| **Multi-Tenant `hub_id` & Client-Agnostic API** | 모든 신규 엔드포인트는 `tenant_context.ts` (`hub_id = "default"`)를 경유하며, Web과 Flutter Mobile이 동일한 HTTP+SSE 계약을 사용한다. |
| **LLM-Native HubBot & Operator Manual** | `engine.rs`에 정규식 기반 업무 자동 분류/생성을 추가하지 않는다. PR-1에서 HubBot LLM 도구 스키마나 Go CLI 플래그를 변경하지 않는 한 매뉴얼 갱신 불필요; 추후 `request_approval` 등 도구 인자 변경 시 같은 PR에서 `services/hubbot-rust/crates/hubbot-rig/src/operator_manual.rs`를 동시 갱신한다. |

---

## 3. Exact Schema, Migration & Cross-DB Consistency Contract

### 3.1 `hubbot-rust.db` Additive Schema & Upgrade Compatibility (`services/hubbot-rust/crates/hubbot-rig/src/jobs.rs`)

> **CRITICAL MIGRATION RULE (`ensure_waiting_status_constraint` Compatibility)**:  
> `jobs.rs:4011-4120`의 `ensure_waiting_status_constraint(conn)`은 구형 DB를 `hubbot_jobs_waiting_mig` 테이블로 재생성하면서 `CANONICAL_COLS` 화이트리스트에 포함된 컬럼만 복사한다. 따라서 PR-1은 반드시 다음 **세 곳을 동시에** 갱신해야 하며, pre-`waiting` 스키마 DB에서의 업그레이드 단위 테스트를 필수 포함한다:
> 1. `ensure_waiting_status_constraint(conn)` 내부 `CANONICAL_COLS`에 `"task_id"`, `"schedule_id"` 추가 및 `CREATE TABLE hubbot_jobs_waiting_mig (...)` DDL에 `task_id INTEGER`, `schedule_id INTEGER` + 신규 인덱스 재생성 추가.
> 2. `initialize_schema(conn)`에서 `ensure_task_linkage_columns(conn)`을 **`ensure_waiting_status_constraint(conn)` 실행 직후**에 호출.
> 3. 신규 DB용 `CREATE TABLE IF NOT EXISTS hubbot_jobs`에는 기존 패턴대로 `ensure_task_linkage_columns(conn)`이 idempotent하게 컬럼과 인덱스를 보장.

```sql
-- 1. Additive nullable columns on hubbot_jobs (PRAGMA table_info guarded)
ALTER TABLE hubbot_jobs ADD COLUMN task_id INTEGER;
ALTER TABLE hubbot_jobs ADD COLUMN schedule_id INTEGER;

-- 2. Indexed lookup & batch join support (zero N+1)
CREATE INDEX IF NOT EXISTS idx_hubbot_jobs_task_id
    ON hubbot_jobs(task_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_hubbot_jobs_schedule_id
    ON hubbot_jobs(schedule_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_hubbot_jobs_source_room_id
    ON hubbot_jobs(source_room_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_hubbot_handoffs_job_id
    ON hubbot_handoffs(job_id, id DESC);
```

### 3.2 Authoritative Backfill & Write-Time Verification (Zero Blind `task:N` Trust)

**금지 규칙**: Rust 사이드카가 단독으로 `source_room_id GLOB 'task:[1-9]*'` 정규식 백필을 수행하거나, `insert_job_row()`에서 `source_room_id` 문자열만 보고 `task_id`를 자동 파생해서는 안 된다(삭제된 업무 ID, 고아 방, 충돌 이력이 오귀속됨).

1. **Write-Time Authoritative Propagation**:
   - `HubBotJobInput` 및 `HubBotJobRecord`에 `#[serde(default, skip_serializing_if = "Option::is_none")] pub task_id: Option<i64>`, `pub schedule_id: Option<i64>`를 추가한다.
   - `task_id` / `schedule_id`는 **브로커가 `peers.db`에서 존재와 정합성을 검증한 값**만 Rust로 전달한다(예: `task:<N>` 메시지 수신 시 `getTaskById(N)` 검증, 일정 기상 시 `bot_schedules.task_id` 검증).
   - Rust `insert_job_row()`는 명시 전달된 `task_id`/`schedule_id`만 기록하며, 생략 시 `NULL`을 유지한다.
2. **Broker-Coordinated Authoritative Backfill (`POST /internal/jobs/backfill-links`)**:
   - 브로커 시작 시(및 수동 운영 커맨드로 재실행 가능) 1회성 멱등 검증 백필을 실행한다:
     1. 브로커가 Rust `GET /internal/jobs?unlinked_with_task_room=1&limit=500`로 `task_id IS NULL AND source_room_id LIKE 'task:%'` 후보 목록을 배치 조회한다.
     2. 브로커가 `peers.db`에서 후보 ID들을 `SELECT id FROM tasks WHERE id IN (...)` 및 `bot_schedules(id, task_id)`와 교차 검증한다.
     3. 아래 **분류 규칙**에 따라 검증된 쌍만 Rust `POST /internal/jobs/backfill-links`로 커밋한다:

| Candidate Category | Classification | Action |
| :--- | :--- | :--- |
| `source_room_id = 'task:<N>'` 이고 `peers.db: tasks.id = N` 존재 + (`schedule_id` 존재 시 `bot_schedules.task_id == N` 일치) + 기존 `hubbot_jobs.task_id IS NULL` | **`verified`** | `hubbot_jobs.task_id = N` 영속 반영 |
| `source_room_id = 'task:<N>'` 이나 `peers.db: tasks.id = N` 삭제됨/부재 | **`unknown` (deleted/orphan)** | `task_id = NULL` 유지, 절대 강제 연결 금지 |
| `source_room_id`가 `grp:*` 또는 `direct:*` (공유방/DM) | **`unlinked` (shared room)** | `task_id = NULL` 유지 (제목/프롬프트 추측 금지) |
| 이미 다른 `task_id`가 기록되어 있거나 `bot_schedules.task_id != N` 충돌 | **`conflict` (quarantined)** | 덮어쓰기 금지, `task_id` 원상태 유지 + 감사 로그 기록 |

### 3.3 Active Working-Plan Continuity Rule (No Mutable Cloning — G1 Guard)

- **단일 가변 원본 원칙(Single Mutable Owner)**: 활성 `hubbot_working_plans` 행은 오직 하나의 권위 있는 `(scope_key, instance_id)`를 가진다.
- `direct:hubbot`에서 실행 중인 작업을 `tasks.id = N`으로 연결/승격(`POST /internal/jobs/{id}/link`)할 때 **활성 `direct:hubbot` working plan을 `task:<N>`으로 복사하거나 두 개의 가변 사본을 동기화하는 행위를 엄격히 금지한다** (G1 연속성 스플릿 브레인 방지).
- 연결 시에는 오직 **불변 참조(Reference-Only)**만 기록한다:
  - `hubbot_jobs.task_id = N` (and optional `schedule_id`) 업데이트.
  - `hubbot_job_progress`의 원본 행 앵커(`request_message_id`, `source_room_id`, `plan_json` 스냅샷)는 그대로 보존한다.
  - 같은 `direct:hubbot` 방에서 동시에 실행되는 다른 무관한 작업들은 각자의 `job_id`, `request_message_id`, `working_plan.instance_id`로 엄격히 격리되며, 타 작업의 `task_id`로 섞이지 않는다.
  - 추후 `task:<N>` 방에서 새 턴이 직접 시작되는 경우에만 `scope_key = 'task:<N>'`의 새 working plan이 생성된다.

### 3.4 `peers.db` Additive Schema: `human_approvals.task_id` & `hubbot_job_task_promotions`

#### A. `human_approvals.task_id` (B4.3 Exact Approval Correlation)

A1 스냅샷에서 open task의 76%(48/63)가 `room_id = NULL` (`hubbot` 담당)이므로 `source_room_id`만으로는 `direct:hubbot` 승인 카드를 특정 업무에 귀속시킬 수 없다.

```sql
-- Additive nullable column on human_approvals (peers.db)
ALTER TABLE human_approvals ADD COLUMN task_id INTEGER;
CREATE INDEX IF NOT EXISTS idx_human_approvals_task_id
    ON human_approvals(task_id, status, id DESC);
```

- **Write-Time**: `POST /api/approvals` 및 HubBot `request_approval`이 `task_id`를 전달받으면 `getTaskById(task_id)` 존재 검증 후 `human_approvals.task_id`에 저장한다.
- **Authoritative Backfill**: `peers.db` 단일 트랜잭션에서 `source_room_id = 'task:<N>'`이고 `EXISTS (SELECT 1 FROM tasks WHERE id = N)`인 기존 행만 `task_id = N`으로 1회 백필한다. `direct:*` 및 `grp:*` 승인은 `task_id = NULL`을 유지한다.

#### B. Cross-DB Promote/Link Authoritative Claim & Durable Outbox (`hubbot_job_task_promotions`)

`peers.db`에 `tasks`를 먼저 커밋한 뒤 Rust `/internal/jobs/:id/link`를 호출하는 단순 `mutation_id` 방식은 ① 사이드카 크래시/타임아웃 시 고아 업무(orphan task) 발생, ② 서로 다른 `mutation_id`를 보낸 두 클라이언트의 동시 레이스 시 중복 업무 생성 위험이 있다. 이를 차단하기 위해 **`job_id` 기준 UNIQUE 권위 클레임 + 내구성 아웃박스**를 도입한다.

```sql
CREATE TABLE IF NOT EXISTS hubbot_job_task_promotions (
    job_id INTEGER PRIMARY KEY,             -- AUTHORITATIVE UNIQUE CLAIM per job_id
    mutation_id TEXT NOT NULL UNIQUE,       -- Idempotent replay key for caller retries
    mode TEXT NOT NULL CHECK(mode IN ('create', 'link')),
    task_id INTEGER NOT NULL,
    schedule_id INTEGER,
    state TEXT NOT NULL CHECK(state IN ('pending_link', 'linked', 'failed')),
    last_error TEXT,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    linked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_hjtp_state_updated
    ON hubbot_job_task_promotions(state, updated_at ASC);
CREATE INDEX IF NOT EXISTS idx_hjtp_task_id
    ON hubbot_job_task_promotions(task_id);
```

**Atomic CAS Claim & Outbox Protocol (`POST /api/hubbot/jobs/:id/promote-task`)**:
1. **Pre-Flight Verification**: 브로커가 Rust `GET /internal/jobs/{id}`로 작업 존재를 확인한다. 작업이 이미 다른 `task_id`에 연결되어 있으면 즉시 `409 Conflict` (`existing_task_id` 반환).
2. **Single-Transaction CAS Claim (`peers.db`, `BEGIN IMMEDIATE`)**:
   - `hubbot_job_task_promotions`에서 `job_id = :id` 또는 `mutation_id = :key`를 조회한다.
   - **기존 클레임이 존재하는 경우**:
     - 동일 `mutation_id` 재시도: `state = 'linked'`면 `200 OK` 재생; `state = 'pending_link'`면 3단계 Rust 링크 재시도 후 결과에 따라 `200` 또는 `202` 반환.
     - **다른 클라이언트가 별도 `mutation_id`로 동일 `job_id`에 레이스**: **절대 2번째 업무를 생성하지 않는다!**
       - 기존 클레임이 `mode = 'create'`이거나 동일 `task_id`면: `state = 'linked'` 시 기존 `task_id`로 `200 OK` (`reused_existing_claim: true`), `state = 'pending_link'` 시 `202 Accepted` 반환.
       - 기존 클레임이 다른 `task_id`를 가리키는 `mode = 'link'` 충돌이면 `409 Conflict` (`existing_task_id` 포함) 반환.
   - **기존 클레임이 없는 경우**:
     - `mode = 'create'`: `tasks` 생성(기본 담당 `["hubbot"]`, 선택 `scheduled_at` 시 `bot_schedules` 동시 생성) + `hubbot_job_task_promotions(state = 'pending_link')` 삽입을 **단일 `peers.db` 트랜잭션**으로 커밋.
     - `mode = 'link'`: `getTaskById(task_id)` 존재 검증 + `hubbot_job_task_promotions(state = 'pending_link')` 삽입을 단일 트랜잭션으로 커밋.
3. **Rust Link Confirmation (`POST /internal/jobs/{id}/link`)**:
   - Payload: `{ "task_id": N, "schedule_id": M?, "claim_id": "job:<id>:task:<N>" }` (Rust 측은 동일 `(job_id, task_id)` 재호출에 멱등 `200 OK`, 다른 `task_id` 충돌 시 `409 Conflict` 반환).
   - **성공 응답 절대 선행 금지(Never Report `ok: true` Before Rust Confirms)**:
     - Rust `200 OK` 확인 시에만 `state = 'linked', linked_at = now`로 갱신하고 `tasks.updates_json`에 링크 감사 기록을 추가한 뒤 **`200 OK { ok: true, link_state: "linked", task, job }`** 반환.
     - Rust 타임아웃/5xx/네트워크 단절 시: `state = 'pending_link'`, `attempt_count += 1`, `last_error` 기록 후 **`202 Accepted { ok: false, link_state: "pending_link", retryable: true, task_id, job_id }`** 반환(절대 `ok: true` 반환 금지).
     - Rust 영구 오류(`404 job_not_found` 또는 `409 conflict`) 시: `state = 'failed'`로 전환하고 **`409` / `404`** 반환(`mode = 'create'`였고 아직 아무도 수정하지 않은 미연결 임시 업무라면 안전하게 `status = 'cancelled'`/`archived` 또는 운영자 정리 대상으로 표기하고 고아 노출 방지).
4. **Durable Outbox Reconciler**:
   - 브로커 백그라운드 리컨실러가 `state = 'pending_link'` 행을 지수 백오프(5s -> 15s -> 60s, 최대 재시도 후 운영자 경고)로 Rust `POST /internal/jobs/{id}/link`에 재전송해 늦게 복구된 사이드카에서도 최종적으로 `linked` 상태에 도달하게 한다.

#### C. `peers.db` Org/Business Linkage Hygiene (Strict Explicit vs Derived Separation)

- **자동 영속 금지**: `unique_role`이나 `company_cycles.bets_json`에서 추론된 `org_unit_id` / `business_unit_id`를 `tasks` 컬럼에 **절대 자동 저장(auto-persist)하지 않는다**. 봇의 조직 이동이나 사이클 변경 시 과거 업무 귀속이 오염(historical drift)되는 것을 방지하기 위함이다.
- **엄격한 이원 계약**:
  - **명시 귀속 (`explicit`)**: 사용자가 직접 `POST /api/tasks`, `PATCH /api/tasks/:id`, 또는 Task Workspace 1클릭 귀속 컨트롤로 승인·저장한 경우에만 `tasks.org_unit_id` / `tasks.business_unit_id`에 영속 기록한다(`company_units` 유효성 검증 필수).
  - **파생 스냅샷 (`derived_unique_role` / `derived_cycle_bet`)**: `broker/executive_overview.ts`가 조회 시점에 읽기 전용으로 계산해 반환하며, UI에는 `"추정(역할 기반)"` / `"추정(사이클)"` 읽기 전용 배지로 구분 표시하고 사용자가 원할 때만 1클릭으로 명시 저장할 수 있게 한다.

### 3.5 Cross-DB API, Auth, Shared-Room Isolation & Pagination Contracts

#### A. Rust Sidecar Internal Endpoints (`services/hubbot-rust/crates/peers-hubbot/src/main.rs`)

모든 `/internal/*` 엔드포인트는 기존 `require_bearer_auth` (`state.hub_token` constant-time SHA-256)로 보호된다.

1. **`GET /internal/jobs` (Additive Query Params)**:
   - 기존: `status`, `limit` (1..500), `view` (`card`).
   - 신규:
     - `task_id=<u64>`: **정확한 매칭만 허용** (`WHERE task_id = ?1`). 공유방 `room_id` 기반 광범위 매칭은 절대 수행하지 않는다.
     - `schedule_id=<u64>`: `WHERE schedule_id = ?1`.
     - `jobs_cursor=<job_id>` / `jobs_limit=<1..200>`: 작업 목록 명시적 커서 페이지네이션(`jobs_cursor` 미지정 시 첫 페이지, `jobs_limit` 기본 `50`, 상한 `200`). 응답은 항상 `jobs_total` / `jobs_has_more` / `jobs_next_cursor` 메타데이터를 포함하며, `jobs_limit` 뒤의 연결 작업을 **절대 묵시적으로 잘라내지 않는다**(남은 개수는 메타데이터로 명시).
     - `unlinked_with_task_room=1`: 브로커 권위 백필 전용 후보 조회(`WHERE task_id IS NULL AND source_room_id LIKE 'task:%'`).
     - `include=<csv>` (`plan,handoffs,progress,outreach`):
       - `progress`: `WHERE job_id IN (<matched_job_ids>)`
       - `handoffs`: `WHERE job_id IN (<matched_job_ids>)` (+ 전용 `task:<id>` 방일 때만 `OR scope_key = 'task:<id>'`)
       - `plan`: 전용 `scope_key = 'task:<id>'` 또는 `<matched_job_ids>`가 참조하는 `instance_id`만 반환(**공유 `direct:hubbot` 또는 `grp:*`의 무관한 활성 플랜 절대 포함 금지**).
       - `outreach`: `scope_room_id = 'task:<id>'` 또는 `<matched_job_ids>`의 `request_anchor`와 정확히 일치하는 행만 반환.
     - `view=task_summary&task_ids=1,2,3` (단일 호출 최대 200 IDs): 단일 인덱스 배치 집계로 `summaries: Record<string, TaskExecutionSummary>` 반환 (**Zero N+1**).
   - `view=card` 응답에 `task_id`, `schedule_id` 필드 추가.
2. **`POST /internal/jobs/{id}/link`**: `{ task_id, schedule_id?, claim_id }` -> 멱등 링크 확정 (`200 OK` / `409 Conflict` / `404 Not Found`), 활성 working plan 복제 금지.
3. **`POST /internal/jobs/backfill-links`**: 브로커 검증 완료 쌍 배열(`[{ job_id, task_id }]`, 최대 200건/배치)을 단일 트랜잭션으로 `WHERE id = ? AND task_id IS NULL` 조건부 갱신.

#### B. Broker Endpoints & Strict Least-Privilege Auth (`broker.remote-hub.ts`, `broker/peer_tokens.ts`)

`broker/peer_tokens.ts:340-342`에서 `HUMAN_PEER_ALLOWED_ROUTES`는 현재 `POST /api/approvals/:id/decide`만 허용하며, `broker.remote-hub.ts:2414-2422`에서 `hubBotRuntime()`은 Phase 3A-2b 이후 **항상 `"rust"`**이다(구 TS 엔진은 제거됨). 이에 따라 인증 및 폴백 계약을 최소 권한 원칙으로 고정한다.

| Method & Path | Auth Boundary (Least Privilege) | Contract, Pagination & Failure Semantics |
| :--- | :--- | :--- |
| **`GET /api/tasks/:id/workspace`** | **Operator Hub Token 또는 Authenticated Dashboard Cookie ONLY** (`broker.remote-hub.ts` `/api/executive-overview`와 동일하게 모든 Bot/Human Peer Token `403 Forbidden`; Flutter Mobile은 Operator Hub Token 사용) | 단일 요청 4계층 집계. `peers.db` 배치 조회(`tasks` 1건 + `bot_schedules WHERE task_id = ?` + `bot_schedule_series` + `bot_schedule_wake_attempts WHERE schedule_id IN (...)` + **`human_approvals WHERE task_id = ?`** + `rooms` 메타) + Rust `GET /internal/jobs?task_id=:id&include=plan,handoffs,progress,outreach&jobs_limit=50` 1회 호출(클라이언트가 보낸 선택적 `jobs_cursor` / `jobs_limit` 쿼리 파라미터를 그대로 전달). 응답 `execution`에는 **항상** `execution.jobs_total` / `execution.jobs_has_more` / `execution.jobs_next_cursor`가 포함된다 — `jobs_limit`(기본 `50`) 뒤의 연결 작업은 **절대 묵시적으로 잘리지 않는다**(`jobs_has_more = true`면 UI가 남은 개수를 명시 표시하고 `[더 보기]`로 `jobs_cursor = jobs_next_cursor` 재요청해 이어 불러온다). 사이드카 타임아웃/5xx 시에도 **HTTP 200**으로 `task`/`room`/`schedules`/`approvals`를 정상 반환하되 `execution.status = "unmeasured"`, `execution.runtime_available = false`, `execution.degraded_reason = "rust_sidecar_unavailable"`를 명시한다(절대 `0`으로 위장 금지). |
| **`GET /api/tasks?include_execution_summary=1`** | **`include_execution_summary=1`은 Operator Hub Token / Dashboard Cookie ONLY** (Bot/Human Peer Token이 해당 쿼리를 요청하면 **`403 Forbidden`** -> 타 봇 진행 내용/사용량/플랜 누출 원천 차단; 플래그 없는 기본 `GET /api/tasks`는 기존 봇 피어 접근 100% 유지) | **>200 업무 페이지네이션/청킹 계약(필수, `#504` 정합)**: `include_execution_summary=1` 조회는 **`limit <= 200` + `after_id` 커서 페이지네이션을 필수**로 강제한다 — 서버는 `limit > 200` 요청을 명시적으로 거부(`400 Bad Request`)하거나 `200`으로 클램프하고, 어느 경우든 `has_more` / `next_cursor`를 항상 반환해 잔여 업무를 이어 조회하게 한다(플래그 없는 기본 `GET /api/tasks`의 기존 `limit <= 500`(`broker.remote-hub.ts:10418`) 호환성은 유지). 이로써 요청당 `task_ids`는 항상 **200-ID 서버 배치 불변식**(단일 Rust `GET /internal/jobs?view=task_summary&task_ids=...` 호출, **Zero N+1**) 안에 들어온다. 사이드카 실패 시 각 업무의 `execution_summary`는 `null`(절대 `0` 금지)로, 최상위 필드는 `execution_summary_state: "unmeasured"` (일부 배치만 실패 시 `"partial"`) + `execution_summary_reason`으로 반환한다. |
| **`POST /api/hubbot/jobs/:id/promote-task`** | **Operator Hub Token 또는 Authenticated Dashboard Cookie ONLY** (모든 Peer Token `403 Forbidden`) | 3.4B의 `hubbot_job_task_promotions` UNIQUE 클레임 + 아웃박스 프로토콜 적용. Rust 링크 확인 전 절대 `ok: true` 반환 금지(`202 Accepted`, `link_state: "pending_link"`). |

#### C. Shared-Room Exact Correlation Rules (`grp:*`, `direct:*`)

공유 대화방(`grp:*`, `direct:hubbot`, `direct:<bot>`)에 속한 레코드가 `GET /api/tasks/:id/workspace`에 **과다 귀속(over-attribution)**되는 것을 막기 위해 아래 규칙을 강제한다:

- **`human_approvals`**: `WHERE task_id = :id`만 `approvals.pending` / `approvals.recent`에 포함한다. 같은 `direct:hubbot` 또는 `grp:*` 방에 있더라도 `task_id IS NULL`이거나 다른 `task_id`인 승인은 **제외**한다(방 컨텍스트에서 별도 표기가 필요할 경우에도 `unlinked_room_items`로 분리하고 업무 카운트에 합산 금지).
- **`hubbot_jobs` / `hubbot_handoffs` / `hubbot_job_progress`**: 오직 `hubbot_jobs.task_id = :id`에 연결된 작업 및 그 `job_id` 집합에 속한 progress/handoffs만 포함한다.
- **`hubbot_working_plans`**: `scope_key = 'task:<id>'` 또는 연결된 `job_id`가 직접 참조하는 `instance_id`만 반환하며, 공유 `direct:hubbot` / `grp:*`의 일반 활성 플랜을 업무 플랜으로 표시하지 않는다.

#### D. `GET /api/tasks/:id/workspace` Response Shape (Web + Flutter Mobile)

```json
{
  "ok": true,
  "hub_id": "default",
  "snapshot_at": "2027-01-01T00:00:00.000Z",
  "task": {
    "id": 212,
    "title": "목표 제목",
    "description": "마크다운 체크리스트 포함 설명",
    "status": "in_progress",
    "priority": "high",
    "assignees": ["hubbot"],
    "due_at": "2027-01-03T09:00:00.000Z",
    "room_id": null,
    "parent_room_id": "grp:shipmas",
    "source_room_id": "direct:hubbot",
    "org_unit_id": null,
    "business_unit_id": null,
    "org_link": { "id": 2, "name": "제품팀", "source": "derived_unique_role", "persisted": false },
    "business_link": { "id": 5, "name": "OpenHubBot", "source": "derived_cycle_bet", "persisted": false },
    "updates": [],
    "revision": 4,
    "version": 4
  },
  "room": {
    "context_room_id": "grp:shipmas",
    "fallback_room_id": "direct:hubbot",
    "exists": true,
    "message_count": 14,
    "is_ghost": false,
    "can_open_task_room": false
  },
  "schedules": {
    "items": [],
    "series": [],
    "recent_wake_attempts": []
  },
  "approvals": {
    "pending": [],
    "recent": []
  },
  "execution": {
    "status": "measured",
    "runtime_available": true,
    "degraded_reason": null,
    "summary": {
      "active_jobs": 1,
      "waiting_jobs": 1,
      "failed_jobs": 0,
      "total_jobs": 3,
      "latest_job_id": 1860,
      "latest_status": "waiting",
      "latest_progress_detail": "2단계 대기: 배포 로그 확인",
      "last_activity_at": "2027-01-01T00:10:00.000Z"
    },
    "active_plan": {
      "scope_key": "task:212",
      "instance_id": "plan-...",
      "goal": "...",
      "phase": "paused",
      "blocked_reason": null,
      "steps": [],
      "revision": 3
    },
    "pending_outreach": [],
    "jobs_total": 3,
    "jobs_has_more": false,
    "jobs_next_cursor": null,
    "jobs": [],
    "handoffs": []
  }
}
```

---

## 4. Unified Screen & Navigation Map (`docs/gates/ui-gate.md` Compliant)

### 4.1 Canonical SPA Route (Zero Collision with Legacy JSON `GET /tasks/:id`)

> **ROUTE COLLISION GUARD (`broker.remote-hub.ts:28154-28156`)**:  
> `GET /tasks/:id`는 이미 브로커 `clientDirectAlias`에 의해 JSON API `/api/tasks/:id`로 매핑되어 있다. 따라서 경로 기반 `/tasks/:id`는 **절대 SPA HTML 라우트로 사용하지 않으며**, 기존 CLI/API 클라이언트의 `GET /tasks/:id` JSON 호환성을 100% 보존한다.  
> 모든 웹 SPA 내비게이션과 공유 링크는 **해시 라우트 `#tasks/:id`**(및 하위 호환 `#object=task:<id>`)로 통일한다.

### 4.2 Entry-Point Convergence Table

| Entry Surface | Existing Behavior (Fragmented) | Unified Canonical Hash Route | Back-Navigation State Preserved |
| :--- | :--- | :--- | :--- |
| **Home KPI / Org / Business / Matrix Drilldown** (`07c`, `07e`) | `/api/tasks/:id` 액션 또는 보드 점프 후 필터 유실 | `#tasks/:id?from=home` | Home `window` (`24h`/`7d`/`30d`), `focus`, `activityMode`, `scrollTop`, 드릴다운 해시, 트리거 포커스 |
| **Board View** (`40-board-routing.js`) | `#taskInspectorDrawer` (우측 좁은 서랍) | `#tasks/:id?from=board` | `#board?...` 전체 쿼리(`q`, `priority`, `status`, `assignee`, `hideDone`, `groupBy`, `density`), 스크롤, 카드 포커스 |
| **List View** (`41-board-list-actions.js`) | `#taskInspectorDrawer` (우측 좁은 서랍) | `#tasks/:id?from=list` | `#board?viewMode=list&...` 정렬/컬럼 필터, 스크롤, 행 포커스 |
| **Schedule View** (`85-schedule-agenda-inspector.js`) | `#scheduleInspectorDrawer` (일정 단독 서랍) | `#tasks/:id?from=schedule&section=schedules` (빠른 시각 변경은 인라인 팝오버 유지, 상세는 통합 워크스페이스) | `#schedule?...` (`date`, `viewMode`, `bot`, `status`, `theme`, `q`, `activeBotsOnly`), 스크롤, 블록 포커스 |
| **Chat Job Card & Panel** (`76-messenger-job-cards.js`) | `#ktmJobPanel` (채팅 내부에만 고립) | `task_id` 존재 시: `#tasks/:id?from=chat&section=jobs&job_id=:jid`<br>`task_id == null` 시: **1클릭 "업무로 연결/승격"** -> `link_state: "linked"` 확인 시 `#tasks/:new_id` (`pending_link` 시 진행 배지 표시) | 열려 있던 채팅 방 ID(`room_id`), 메시지 앵커 스크롤 위치, 대화방 복귀 시 `#messengerDialog` 재오픈 |
| **HubBot Settings Jobs Tab** (`78-hubbot-jobs.js`) | `#hubbotJobList` (단순 실행 리스트) | `task_id` 배지 클릭 -> `#tasks/:id?from=jobs&section=jobs` 또는 1클릭 "업무로 연결/승격" | 설정 탭 복귀 정보 |
| **Legacy Share Link (`#object=task:<id>`)** (`40-board-route-owner.js`) | `resetBoardFiltersForRoute()` 후 `#taskInspectorDrawer` | `#tasks/:id`로 위임(**보드 필터 초기화 금지**) | 기존 보드 상태 유지 |

**Back-Navigation Mechanics**:
- Issue #494 Stage 2(`07e-exec-detail-workspace.js`)의 풀폭 상세 패턴(`<section id="taskWorkspaceSpace">` inside `<main class="workspace">`)과 동일한 `captureTaskWorkspaceOrigin()` / `restoreTaskWorkspaceOrigin()` 스냅샷을 사용한다.
- `← <이전 화면>` 버튼(`← 보드`, `← 일정`, `← 경영 홈`, `← 대화방`), `Alt+Left`, 브라우저 뒤로가기(`history.pushState` / `popstate`) 모두 직전 화면의 필터·기간·스크롤·포커스를 복원한다.

### 4.3 4-Section Full-Width Task Workspace Layout

```text
+----------------------------------------------------------------------------------+
| [← 보드]  업무 #212  [대기 | 진행 중 | 검토 | 완료]  [보통 | 높음]   [💬 대화방] |
| 제목 (인라인 편집) · 담당 봇 [허브봇] · 마감 [2027-01-03]                        |
| 조직 [제품팀 (추정 · 확정 저장)] · 사업 [OpenHubBot (추정 · 확정 저장)]          |
| 설명 & 마크다운 체크리스트 (접기/펼치기) · [주제방 열기 (실무 봇 배정 시만)]     |
+----------------------------------------------------------------------------------+
| SECTION 2: 진행 · 대기 · 승인 (Progress / Waiting / Approval)                    |
|  - 활성 Working Plan 단계 레일 (정확 매칭된 plan만 표시 · blocked_reason)        |
|  - Pending Outreach 카운트다운 (응답 대기 봇 + 경과 시간)                        |
|  - 대기 중 승인 카드 (human_approvals.task_id 정확 매칭 · 인라인 승인/반려)      |
|  - 통합 입력창: [후속 지시 보내기] / 활성 작업 있으면 [중간 지시(Steer) 전송]    |
+------------------------------------+---------------------------------------------+
| SECTION 3: 일정 (Schedules)        | SECTION 4: 작업 · 재시도 · 핸드오프 (Jobs)  |
|  - 연결된 bot_schedules 타임라인   |  - task_id 정확 매칭 hubbot_jobs 목록       |
|  - 반복 시리즈 (bot_schedule_series)|  - Usage Receipt 배지 (토큰/도구/모델/비용) |
|  - 기상 이력 (wake_attempts)       |  - steering_notes & handoffs depth/trigger  |
|  - [+ 일정 추가] [미루기] [완료]   |  - [중지] [재시도 요청] [대화에서 보기]     |
|                                    |  - (사이드카 장애 시: unmeasured 안내 배너) |
+------------------------------------+---------------------------------------------+
```

**작업 목록 묵시적 잘림 0건 (SECTION 4)**: `execution.jobs_has_more = true`면 남은 개수(`jobs_total - 렌더링된 작업 수`)를 `외 N건` 배지로 명시하고 `[더 보기]` 버튼이 `jobs_cursor = execution.jobs_next_cursor` 쿼리로 다음 페이지를 이어 불러온다(커서 페이지네이션, `jobs_limit` 기본 `50`). `jobs_limit` 뒤에 연결된 작업이 조용히 잘려 보이는 경우는 허용하지 않는다.

### 4.4 1-Click "업무로 연결/승격" Flow (`direct:hubbot` Multi-Step Jobs)

1. `job.task_id == null`이고 카드 표시 대상(`job_progress.rs: CARD_MIN_SECONDS = 60` 이상 다단계 작업)인 경우에만 `.job-card` / `#ktmJobPanel` 및 `#hubbotJobList`에 `업무로 연결/승격` 버튼을 노출한다.
2. 네이티브 `<select>` 없이 1클릭 인라인 팝오버로 **"새 업무로 승격"**(기본, `mode: "create"`)과 **"기존 업무에 연결"**(`mode: "link"`)을 제공한다.
3. 응답 상태에 따라 정직하게 표시한다:
   - `200 OK` (`link_state: "linked"`): 토스트 + `[업무 워크스페이스 열기]` (`#tasks/:id`).
   - `202 Accepted` (`link_state: "pending_link"`): `"업무는 생성되었으며 실행 연결을 확인 중입니다"` 상태 배지 표시(성공으로 오표기 금지), 리컨실러 완료 SSE 수신 시 자동으로 `#tasks/:id` 링크 활성화.
   - `409 Conflict`: 이미 연결된 기존 업무 링크(`existing_task_id`)로 안내.

### 4.5 UI Gate Compliance Checklist (`docs/gates/ui-gate.md`)

- **Single Brand Accent**: 기본 CTA·활성 세그먼트 필·포커스 링에 `--teal` (`#2dd4bf` dark / `#0f766e` light)만 사용. 레거시 블루(`#245fc2`, `#91b6ff`) 금지.
- **Approved Exceptions Only**: `[💬 대화방]` 점프 버튼에만 `.chat-launch` 노랑(`#fee500` / `#191919`); 주제방 배지/도트에만 10색 토픽 팔레트(`--topic-*`).
- **Interaction Minimalism & SSE Focus Protection**: 1클릭 인라인 세그먼트 필(네이티브 `<select>` 지양), `renderSig` + `document.activeElement` / `hasSelectionInside` 포커스 보호, 영구 숨김 계약(`.kt-react-row`, `#boardSavedViewsBar`, `#schedViewAgendaBtn`) 보존, 두꺼운 `border-left` 스트라이프 금지.
- **Accessibility, Security & Build Hygiene**: 다크/라이트 WCAG AA `>= 4.5:1`, `innerHTML` 0건, `eval(` 0건, `state.peers` 0건, 신규 em dash(`—`) 0건, 트랜지션 `<= 150ms`, 신규 `web/dashboard/js/43-task-workspace.js` `< 2,500` lines + trailing newline, `bun` & `node scripts/build_dashboard.mjs --check` 양쪽 통과.

---

## 5. Phased Rollout, Gate Sequencing & Acceptance Criteria (G3-A / G3-B)

모든 구현 PR은 소규모 독립 PR로 분리하며, 머지 및 A1 배포 전 사용자 승인 게이트를 거친다.

### Gate Sequencing Contract
- **Prerequisite Gate (G1-A + Wireframe)**: **G3-A** 착수 전 ① **G1-A (`jobs.rs` waiting continuity fix)**가 `main`에 머지되어야 하고, ② Task Workspace UI 와이어프레임 검증이 완료되어야 한다.
- **G3-A (Core 4-Layer Read-Bridge + Web Task Workspace)**: PR-1 -> PR-2.
- **G3-B (Mobile Parity + Executive KPI Integration)**: PR-3 (G3-A 머지 후 착수).

### G3-A · PR-1: Rust Sidecar + Broker Read-Bridge, Outbox & Additive Schema

- **Target Branch**: `feat/p1-pr1-task-job-bridge`
- **Owned Files**:
  - Rust: `services/hubbot-rust/crates/hubbot-rig/src/jobs.rs`, `job_progress.rs`, `services/hubbot-rust/crates/peers-hubbot/src/main.rs`
  - Broker: `broker.remote-hub.ts`, `broker/peer_tokens.ts`, `broker/executive_overview.ts` (read-only derived metadata helper 공유)
  - Tests: Rust unit/integration tests + Broker/pytest contract & fault-injection suite
- **Acceptance Criteria**:
  1. **Schema & Pre-`waiting` Upgrade Safety**: `jobs.rs`의 `ensure_task_linkage_columns(conn)` + `ensure_waiting_status_constraint(conn)`의 `CANONICAL_COLS` & `hubbot_jobs_waiting_mig` DDL이 모두 `task_id`, `schedule_id` 및 4개 인덱스를 포함하며, **pre-`waiting` 구형 DB 픽스처 업그레이드 테스트**가 통과한다.
  2. **Authoritative Backfill Verification**: 브로커 검증 백필이 존재하는 `tasks.id` + 일관된 `bot_schedules.task_id`만 연결하고, 삭제된 업무·고아·공유방(`grp:*`/`direct:*`)·충돌 레코드는 `unknown`/`unlinked`/`conflict`로 보존(강제 연결 0건)함을 테스트로 증명한다.
  3. **No Active Plan Cloning**: `POST /internal/jobs/{id}/link`가 활성 `direct:hubbot` working plan을 복제하지 않고 참조만 연결하며, 동시 실행 중인 다른 `direct:hubbot` 작업과 완전히 격리됨을 테스트로 증명한다.
  4. **Exact Shared-Room Correlation & `human_approvals.task_id`**: `human_approvals.task_id` 컬럼·인덱스가 추가되고, `GET /api/tasks/:id/workspace`가 `room_id = NULL` 업무의 승인만 정확히 반환하며 공유방 무관한 승인/플랜/핸드오프를 단 1건도 누출하지 않음을 증명한다.
  5. **Cross-DB Promote Fault-Injection Tests**: `hubbot_job_task_promotions` UNIQUE 클레임 + 아웃박스 리컨실러에 대해 필수 3종 장애 테스트 통과:
     - (a) 사이드카 크래시 mid-promote -> `202 pending_link` 반환(절대 `ok: true` 금지) + 사이드카 복구 후 리컨실러가 `linked` 완료.
     - (b) 늦은 사이드카 응답(HTTP 타임아웃 후 뒤늦게 커밋) -> 재시도 멱등 `200 OK`, 중복 업무 0건.
     - (c) **서로 다른 `mutation_id`를 가진 두 클라이언트의 동일 `job_id` 동시 레이스** -> 정확히 1개의 업무만 생성되고 2번째 클라이언트는 기존 클레임/충돌을 받음.
  6. **Auth, Zero-N+1, Mandatory `>200` Cursor Pagination & `unmeasured` Semantics**:
     - `/api/tasks/:id/workspace`, `/api/hubbot/jobs/:id/promote-task`, `GET /api/tasks?include_execution_summary=1` 모두 Bot/Human Peer Token 요청 시 `403 Forbidden`.
     - 250건 업무 조회 시 `limit <= 200` + `after_id` 커서로 2페이지(200 + 50)를 나눠 요청하고, 각 요청이 단일 200-ID 배치 호출(Zero N+1)로 전체 요약 정합성을 유지함을 검증한다. `limit > 200` 요청은 명시 거부(`400`) 또는 `200` 클램프 + `has_more`/`next_cursor` 반환을 테스트로 증명한다.
     - `GET /api/tasks/:id/workspace`가 **항상** `execution.jobs_total` / `execution.jobs_has_more` / `execution.jobs_next_cursor`를 반환함을 증명한다: 연결 작업 60건 + `jobs_limit = 50` 요청 시 50건 + `jobs_has_more = true` + `jobs_next_cursor`가 반환되고(묵시적 잘림 0건), `jobs_cursor` 재요청으로 나머지 10건을 이어 조회한다.
     - 사이드카 503 시 `execution.status = "unmeasured"` / `execution_summary: null` 반환(`0` 위장 0건).
  7. **Non-Regression**: `GET /tasks/:id` JSON API 호환성 100% 유지, `cargo test` + 브로커/pytest 회귀 스위트 100% 통과.

### G3-A · PR-2: Web Full-Width Task Workspace & Chat Promotion

- **Target Branch**: `feat/p1-pr2-web-task-workspace`
- **Depends On**: G3-A PR-1 merged + UI wireframe validation passed
- **Owned Files**:
  - New: `web/dashboard/js/43-task-workspace.js` (< 2,500 lines)
  - Updated: `40-board-route-owner.js`, `40-board-routing.js`, `41-board-list-actions.js`, `07c-exec-dashboard-v4.js`, `07e-exec-detail-workspace.js`, `85-schedule-agenda-inspector.js`, `76-messenger-job-cards.js`, `78-hubbot-jobs.js`, `web/dashboard/css/*`, `dashboard.html` (rebuilt)
- **Acceptance Criteria**:
  1. 모든 진입점(Home, Board, List, Schedule, Chat Job Card, HubBot Jobs 탭, `#object=task:<id>`)이 해시 라우트 **`#tasks/:id`** 풀폭 워크스페이스로 수렴하며 `GET /tasks/:id` JSON 경로를 건드리지 않는다.
  2. `← 돌아가기` / `Alt+Left` / 브라우저 Back 시 직전 화면의 필터·기간(`24h`/`7d`/`30d`)·스크롤·포커스가 100% 복원된다(`resetBoardFiltersForRoute()` 미호출).
  3. 4개 섹션(목표 헤더 + 명시/파생 org/biz 구분 배지 + `.chat-launch` 점프, 진행·대기·승인, 일정, 작업·재시도·핸드오프)이 렌더링되고, 사이드카 장애 시 `unmeasured` 배너를 표시한다. SECTION 4 작업 목록은 `jobs_has_more = true` 시 남은 개수 배지(`외 N건`) + `[더 보기]` 커서 페이지네이션(`jobs_cursor = jobs_next_cursor`)을 표시해 **묵시적 잘림 0건**을 보장한다.
  4. `direct:hubbot` 다단계 카드에서 1클릭 `업무로 연결/승격` 시 `200 linked` / `202 pending_link` / `409 conflict` 상태를 정확히 표시한다.
  5. UI Gate 전 항목 통과(`--teal`, WCAG AA 다크/라이트, `innerHTML`/`eval`/`state.peers`/em-dash 0건, SSE 포커스 보호, `bun` & `node scripts/build_dashboard.mjs --check`, Ego Lite 실렌더 스크린샷 검증).

### G3-B · PR-3: Flutter Mobile Task Workspace Parity & Home KPI Execution Integration

- **Target Branch**: `feat/p1-pr3-mobile-task-workspace`
- **Depends On**: G3-A (PR-1 + PR-2) merged
- **Owned Files**:
  - Mobile New: `apps/mobile/lib/screens/task_workspace_screen.dart`
  - Mobile Updated: `apps/mobile/lib/services/` (workspace & promote API client using Operator Hub Token), `board_tab.dart`, `bot_schedule_view.dart`, `chat_room_screen.dart`, `job_progress_sheet.dart`, `widgets/job_card.dart`
  - Web Home KPI Enhancement: `web/dashboard/js/07c-exec-dashboard-v4.js`, `07e-exec-detail-workspace.js` (execution summary badges with explicit `unmeasured` handling via batched `GET /api/tasks?include_execution_summary=1`)
- **Acceptance Criteria**:
  1. 모바일이 Web과 동일한 클라이언트 중립 API(`GET /api/tasks/:id/workspace`, `POST /api/hubbot/jobs/:id/promote-task`)만 소비하며 도메인 로직을 복제하지 않는다.
  2. Board, Schedule, Chat `JobCard` / `JobProgressSheet`에서 동일한 4섹션 `TaskWorkspaceScreen`으로 진입하고 뒤로가기 시 필터/탭 상태를 유지한다. SECTION 4 작업 목록의 남은 개수 배지 + `[더 보기]` 커서 페이지네이션(`jobs_cursor`/`jobs_limit`)도 Web과 동일하게 지원한다(묵시적 잘림 0건).
  3. `direct:hubbot` 작업 카드 1클릭 승격의 `200 linked` / `202 pending_link` / `409` 처리 및 사이드카 503 시 `unmeasured` 비파괴 폴백을 지원한다.
  4. Home KPI/드릴다운 실행 요약 배지가 `unmeasured`와 `0`을 엄격히 구분해 표시한다.
  5. `flutter analyze` 0 issues + `flutter test` + Web UI Gate 회귀 테스트 100% 통과.
