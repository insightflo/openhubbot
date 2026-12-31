# Task-Centric 4-Layer Domain & Unified Workspace Specification (P1)

> **Status**: Design Specification (P1 Architecture & API Contract, Docs-Only)  
> **Baseline**: A1 Read-Only Production Snapshot (`2027-01-01`) · Repo `HEAD` `5b2abe67`  
> **Compliance**: `docs/gates/architecture-gate.md` · `docs/gates/ui-gate.md` · `docs/architecture/multi-tenant-hub-core.md`

---

## 1. Problem Statement & Live Baseline (A1 Read-Only Snapshot 2027-01-01)

### 1.1 Production Data Baseline (`peers.db` vs `hubbot-rust.db`)

현재 OpenHubBot / Peers Bridge의 업무 상태와 실행 이력은 **두 개의 분리된 SQLite DB**에 나뉘어 저장되어 있으며, 브로커 도메인 원장(`peers.db`)과 Rust 사이드카 런타임(`hubbot-rust.db`) 사이에 식별자 연결이 끊어져 있다.

| Store / Table | A1 Live Snapshot (2027-01-01) | Current Linkage State |
| :--- | :--- | :--- |
| `peers.db` · `tasks` | **63 open** (total active backlog) | **15/63**만 `room_id` 보유, **0/63**에 `org_unit_id` / `business_unit_id` 영속 저장 (조회 시 `broker/executive_overview.ts`의 `unique_role` / `cycle_bet` 런타임 추론에 의존) |
| `peers.db` · `bot_schedules` | **101 open** | **101/101**이 `task_id -> tasks.id` 연결 (Task=Schedule SSOT 100% 준수), **34/101**에 `room_id` 보유 |
| `hubbot-rust.db` (96.24 MB) · `hubbot_jobs` | **1,876 rows** | **`source_room_id`만 존재** (`task_id` 컬럼 없음, `schedule_id` 컬럼 없음 -> 0% 직접 연결) |
| `hubbot-rust.db` · `hubbot_working_plans` | Active/historical plans | `scope_key` (`direct:hubbot` \| `task:<id>` \| `grp:<id>` \| `schedule:<id>` \| `approval:<id>` \| `job:<id>`) 단독 키 |
| `hubbot-rust.db` · `hubbot_handoffs` | **529 rows** | `scope_key` + `job_id`만 보유 (`task_id` 직접 인덱스 없음) |
| `hubbot-rust.db` · `hubbot_job_progress` | Watched card snapshots | `job_id` PK + `request_message_id` / `plan_json` / `direction_json` (채팅 말풍선 앵커 전용) |

### 1.2 Why Users Experience Fragmentation Today

1. **협소한 업무 상세 서랍 (`#taskInspectorDrawer`, `web/dashboard/js/40-board-routing.js`)**:
   - `#object=task:<id>` 진입 시 `resetBoardFiltersForRoute()`가 기존 보드 필터를 초기화하고 우측 좁은 서랍을 연다.
   - `GET /api/tasks/:id`는 `tasks` 기본 필드, `updates_json`, 단일 `next_schedule` 요약만 반환하므로 연결된 전체 일정 목록, 실행 중인 `hubbot_jobs`, `working_plan` 단계, `handoffs`, 대기 중 승인(`human_approvals`)을 볼 수 없다.
2. **분리된 일정 탭·서랍 (`#scheduleInspectorDrawer`, `web/dashboard/js/85-schedule-agenda-inspector.js`)**:
   - `bot_schedules`가 101/101로 `task_id`에 연결되어 있음에도 일정 클릭 시 별도 서랍이 열리며, 해당 일정이 트리거한 실행 작업(`hubbot_jobs`)이나 상위 업무의 전체 진행/승인 맥락과 단절된다.
3. **채팅에 떠 있는 작업 카드 & 설정 내 작업 목록 (`76-messenger-job-cards.js`, `78-hubbot-jobs.js`)**:
   - 채팅 내 `.job-card` / `#ktmJobPanel`과 허브봇 설정의 `#hubbotJobList`는 `GET /api/hubbot/jobs` -> Rust `GET /internal/jobs`를 직접 조회한다.
   - `direct:hubbot`에서 시작된 다단계 작업이 `tasks.id`와 연결되지 않은 채 채팅 말풍선(`request_message_id`) 아래에만 떠 있어, 보드/경영 홈/일정에서 추적하거나 1클릭으로 업무에 편입할 경로가 없다.

---

## 2. 4-Layer Domain Model (Reconciling `Task + Schedule SSOT` with Runtime `Job/Run`)

`docs/gates/architecture-gate.md`의 **2단계 도메인 SSOT(`주제방 = 목표 그룹` -> `업무 = 일정`)**를 훼손하지 않고, 런타임 실행 계층(`Job/Run`)을 명시적으로 결합하는 **4계층 도메인 모델**을 정의한다.

| Layer | Korean / English Term | Authoritative Store & PK | Role & Invariants |
| :--- | :--- | :--- | :--- |
| **L1** | **업무 (Task)** | `peers.db` · `tasks.id` | **목표 SSOT**. 무엇을 달성할지(`title`, `description`, `status`, `priority`, `due_at`), 책임 담당(`assignees_json`, 미배정 금지, 기본 `["hubbot"]`), 조직/사업 귀속(`org_unit_id`, `business_unit_id`)의 단일 원본. |
| **L2** | **일정 (Schedule)** | `peers.db` · `bot_schedules.id` (`task_id -> tasks.id`) | **언제 실행할지(시간 축 투영)**. 별도 할 일 원장이 아니라 `tasks.id`의 시간 배치(`scheduled_at`, `duration_min`, `status`), 반복 규칙(`bot_schedule_series.task_id`), 기상 이력(`bot_schedule_wake_attempts.schedule_id`). `scheduled_at` 포함 업무 생성 시 단일 트랜잭션으로 동시 기록. |
| **L3** | **작업 (Job / Run)** | `hubbot-rust.db` · `hubbot_jobs.id` (`task_id?`, `schedule_id?`) | **실행·재시도·핸드오프 이력**. 런타임 실행 세션(`background` \| `detached_turn` \| `routine`), 단계 계획(`hubbot_working_plans`), 진행 카드(`hubbot_job_progress`), 핸드오프(`hubbot_handoffs`), 컨텍스트 압축(`hubbot_compactions`), 대기 아웃리치(`hubbot_pending_outreach`). 단순 1턴 질의는 `task_id = NULL` 유지, 다단계 작업은 업무에 연결/승격 가능. |
| **L4** | **작업그룹·대화방 (Room)** | `peers.db` · `rooms.id` | **협업·대화 맥락**. ① `grp:*` 주제방(`tasks.parent_room_id`): 목표/프로젝트 그룹 컨테이너(절대 단독 미배정 업무 카드가 되지 않음). ② `task:<id>`: 비-`hubbot` 실무 봇이 배정되고 `open_room: true` 또는 첫 메시지 발생 시에만 지연 생성(`is_ghost` / `message_count` 필터 적용). ③ `direct:hubbot` / `direct:<bot>`: 코디네이터 및 1:1 DM. |

### 2.1 Entity-Relationship Diagram (Cross-DB Logical Model)

```mermaid
erDiagram
    ROOMS ||--o{ TASKS : "parent_room_id / room_id (0..N)"
    COMPANY_UNITS ||--o{ TASKS : "org_unit_id / business_unit_id (0..N)"
    TASKS ||--o{ BOT_SCHEDULES : "task_id (0..N, single-tx on create)"
    TASKS ||--o{ BOT_SCHEDULE_SERIES : "task_id (0..N)"
    BOT_SCHEDULES ||--o{ BOT_SCHEDULE_WAKE_ATTEMPTS : "schedule_id (0..N)"
    ROOMS ||--o{ HUMAN_APPROVALS : "room_id / source_room_id (0..N)"
    TASKS ||--o{ HUBBOT_JOBS : "logical task_id (0..N cross-DB)"
    BOT_SCHEDULES ||--o{ HUBBOT_JOBS : "logical schedule_id (0..N optional)"
    HUBBOT_JOBS ||--o| HUBBOT_JOB_PROGRESS : "job_id (0..1 card snapshot)"
    HUBBOT_JOBS ||--o{ HUBBOT_HANDOFFS : "job_id (0..N retry/handoff)"
    ROOMS ||--o| HUBBOT_WORKING_PLANS : "scope_key (0..1 active plan)"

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
        int org_unit_id FK "nullable"
        int business_unit_id FK "nullable"
        text due_at
        int version
    }
    BOT_SCHEDULES {
        int id PK
        int task_id FK "NOT NULL in practice (101/101)"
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
        text source_room_id
        text status "pending|approved|rejected|revised|cancelled"
        text title
    }
    HUBBOT_JOBS {
        int id PK
        int task_id "NEW additive nullable"
        int schedule_id "NEW additive nullable"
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
        text scope_key PK "task:N | direct:hubbot | grp:*"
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

### 2.2 Architecture Flow & Boundary Compliance

```mermaid
flowchart LR
    subgraph Clients["Client-Agnostic Consumers"]
        WEB["Web Dashboard (43-task-workspace.js)"]
        MOB["Flutter Mobile (task_workspace_screen.dart)"]
    end

    subgraph Broker["Hub Core Broker (Bun, tenant_context hub_id)"]
        API["HTTP + SSE Boundary (/api/tasks/:id/workspace, /api/tasks, /api/hubbot/jobs/:id/promote-task)"]
        PEERSDB[("peers.db: tasks, bot_schedules, rooms, human_approvals")]
        API --> PEERSDB
    end

    subgraph Sidecar["Rust HubBot Sidecar (peers-hubbot, Bearer hub_token)"]
        INT["Internal API (/internal/jobs?task_id=..., view=task_summary, /internal/jobs/:id/link)"]
        RUSTDB[("hubbot-rust.db: hubbot_jobs, working_plans, handoffs, job_progress")]
        INT --> RUSTDB
    end

    WEB -->|"Bearer / Cookie Auth + SSE"| API
    MOB -->|"Bearer Auth + SSE"| API
    API -->|"Batched Internal HTTP (Zero N+1, Fail-Open)"| INT
```

### 2.3 Architecture Gate Invariant Matrix

| Architecture Gate Invariant | How 4-Layer Design Complies |
| :--- | :--- |
| **No Unassigned Tasks (`미배정` 금지)** | 모든 `tasks` 생성·승격(`promote-task`) 경로에서 `assigneesWithDefaultTaskOwner()`를 통해 비어 있는 담당자를 `["hubbot"]`로 정규화한다. |
| **Lazy `task:N` Rooms** | `hubbot` 단독 업무는 `direct:hubbot` 또는 `parent_room_id`를 유지하며 유령 `task:N` 방을 만들지 않는다. `POST /api/tasks/:id/room`은 실무 봇 배정 또는 명시적 열기 요청에만 호출되며, 스냅샷의 `message_count`/`is_ghost` 계약을 유지한다. |
| **Single-Transaction Writes** | `scheduled_at` 포함 업무 생성 및 `promote-task(mode=create)`의 `tasks` + `bot_schedules` 기록은 단일 `peers.db` 트랜잭션 안에서 커밋한다. |
| **Multi-Tenant `hub_id` & Client-Agnostic API** | 모든 신규 브로커 엔드포인트는 `tenant_context.ts`(`hub_id = "default"`)를 경유하며, Web과 Flutter Mobile이 동일한 HTTP+SSE JSON 계약을 소비한다. |
| **LLM-Native HubBot** | Rust `engine.rs`에 정규식 기반 업무 자동 생성/분류 라우팅을 추가하지 않는다. 링크/승격은 명시적 구조화 ID(`task_id`, `schedule_id`) 전달 및 사용자 1클릭 액션으로만 수행한다. |
| **Living Operator Manual Parity** | PR-1에서 HubBot LLM 도구 스키마나 Go `peers` CLI 플래그를 변경하지 않는 한 매뉴얼 변경 불필요; 추후 도구 인자 확장 시 같은 PR에서 `services/hubbot-rust/crates/hubbot-rig/src/operator_manual.rs`를 동시 갱신한다. |

---

## 3. Exact Schema & Migration Contract (Additive, Zero Breaking Changes)

### 3.1 `hubbot-rust.db` Additive Schema & Safe Backfill (`services/hubbot-rust/crates/hubbot-rig/src/jobs.rs`)

기존 `initialize_schema()` 말미의 `ensure_*_columns(conn)` 패턴(`ensure_usage_receipt_columns`, `ensure_lease_columns` 등)과 동일하게 **`ensure_task_linkage_columns(conn)`**을 추가한다. 테이블 재생성이나 destructive migration은 수행하지 않는다.

```sql
-- 1. Additive nullable columns on hubbot_jobs (idempotent PRAGMA table_info check)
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

-- 3. Safe deterministic one-time/idempotent backfill (ONLY exact `task:<positive_int>`)
UPDATE hubbot_jobs
SET task_id = CAST(substr(source_room_id, 6) AS INTEGER)
WHERE task_id IS NULL
  AND source_room_id GLOB 'task:[1-9]*'
  AND substr(source_room_id, 6) NOT GLOB '*[^0-9]*';
```

**Backfill Safety Rules**:
- **Deterministic Only**: `source_room_id = 'task:<digits>'` 형태만 자동 백필한다. `direct:hubbot`이나 `grp:*` 작업의 제목/프롬프트를 휴리스틱으로 추측하여 `task_id`를 채우지 않는다.
- **Write-Time Propagation**:
  - `HubBotJobInput` 및 `HubBotJobRecord`에 `#[serde(default, skip_serializing_if = "Option::is_none")] pub task_id: Option<i64>`, `pub schedule_id: Option<i64>`를 추가한다.
  - `insert_job_row()`는 호출자가 `task_id`를 생략했더라도 `source_room_id`가 `task:<positive_int>`이면 자동으로 `task_id`를 파생 저장한다.
  - 브로커의 일정 자동 기상(schedule wakeup) 및 루틴 실행 경로가 Rust 사이드카로 턴/작업을 위임할 때 알고 있는 `task_id`, `schedule_id`를 함께 전달한다.
  - `hubbot_job_progress` 기반 카드 응답(`GET /internal/jobs?view=card`)에도 `task_id`와 `schedule_id`를 추가 필드로 노출해 채팅 카드가 연결 여부(열기 vs 승격)를 즉시 판별한다.

### 3.2 `peers.db` `tasks` Linkage Hygiene (`broker.remote-hub.ts` & `broker/executive_overview.ts`)

`peers.db`의 `tasks` 테이블에는 이미 `org_unit_id INTEGER`, `business_unit_id INTEGER` 및 인덱스(`idx_tasks_org_unit_id`, `idx_tasks_business_unit_id`)가 존재하지만, A1 스냅샷 기준 0/63 open task만 영속 값을 가진다.

1. **Read-Time Fallback 보존**: `broker/executive_overview.ts`의 기존 분류 로직(`explicit` 우선 -> `unique_role` / `cycle_bet` 폴백 -> `none`)은 그대로 유지해 기존 경영 홈 숫자 정합성을 깨뜨리지 않는다.
2. **Explicit Persistence Hygiene**:
   - `POST /api/tasks`, `PATCH /api/tasks/:id`, `POST /api/hubbot/jobs/:id/promote-task`에서 `org_unit_id` 및 `business_unit_id`를 명시적으로 수용하고, `company_units` 유효성(`unit_kind = 'org'` / `'business'` 또는 활성 unit)을 검증한다.
   - `POST /api/tasks` 생성 시 `org_unit_id`가 생략되었더라도 배정된 비-`hubbot` 실무 봇이 단 하나의 `org` 유닛에만 소속되어 있으면(`unique_role` 유일 매칭) 생성 시점에 `org_unit_id`를 영속 기록한다. 모호(0개 또는 2개 이상)하면 `NULL`을 유지하고 절대 추측하지 않는다.
   - Task Workspace 헤더에서 현재 귀속 상태(`explicit` vs `inferred` vs `미연결`)를 표시하고 1클릭으로 `PATCH /api/tasks/:id` 영속 저장을 제공한다.

### 3.3 Cross-DB Boundary & API Contract

#### A. Rust Sidecar Internal Endpoints (`services/hubbot-rust/crates/peers-hubbot/src/main.rs`)

모든 `/internal/*` 라우트는 기존 `require_bearer_auth` (`state.hub_token` constant-time SHA-256 비교)를 그대로 사용한다.

1. **`GET /internal/jobs` (Additive Query Params)**:
   - 기존 파라미터: `status`, `limit` (1..500), `view` (`card`).
   - 신규 파라미터:
     - `task_id=<u64>`: `WHERE (task_id = ?1 OR (task_id IS NULL AND source_room_id = 'task:' || ?1))`
     - `room_id=<string>`: 선택적 추가 매칭(예: `task.room_id`가 `grp:*`인 경우 보조 조회, `task_id`와 병행 시 명확히 구분).
     - `schedule_id=<u64>`: `WHERE schedule_id = ?`
     - `include=<csv>`: `plan,handoffs,progress,outreach` 지정 시 단일 요청 내에서 `hubbot_working_plans` (`scope_key = 'task:<id>'`), `hubbot_handoffs` (`WHERE job_id IN (...) OR scope_key = 'task:<id>'`), `hubbot_job_progress` (`WHERE job_id IN (...)`), `hubbot_pending_outreach` (`WHERE scope_room_id = 'task:<id>'`)를 배치 조회해 반환.
     - `view=task_summary&task_ids=1,2,3` (최대 200개 ID): 단일 `GROUP BY` + 최신 행 조회로 `summaries: Record<string, TaskExecutionSummary>` 반환 (**Zero N+1**).
2. **`POST /internal/jobs/{id}/link` (New Internal Endpoint)**:
   - Request: `{ "task_id": 212, "schedule_id": 45 }` (`task_id` 필수 양의 정수, `schedule_id` 선택).
   - Behavior: `hubbot_jobs.task_id` / `schedule_id`를 갱신하고(이미 동일 `task_id`면 idempotent 200 OK, 다른 `task_id`로 덮어쓰기 시 `force?: boolean` 없으면 `409 Conflict`), `hubbot_working_plans`에 `direct:hubbot` 활성 계획이 이 작업과 묶여 있다면 `task:<id>`로 참조 사본/스냅샷을 동기화한다(실행 중인 lease/heartbeat는 중단하지 않음).

#### B. Broker Aggregation & Promotion Endpoints (`broker.remote-hub.ts`)

| Method & Path | Auth Boundary | Purpose & Zero-N+1 Contract |
| :--- | :--- | :--- |
| **`GET /api/tasks/:id/workspace`** | Operator Hub Token 또는 Human Peer Token (`isBotPeerTokenCaller(req)` -> `403`, `/api/executive-overview`와 동일) | Task Workspace 단일 집계 SSOT. `peers.db` 배치 조회(`tasks` 1건 + `bot_schedules WHERE task_id = ?` + `bot_schedule_series WHERE task_id = ?` + `bot_schedule_wake_attempts WHERE schedule_id IN (...)` + `human_approvals` + `rooms` 메타) + Rust `GET /internal/jobs?task_id=:id&include=plan,handoffs,progress,outreach&limit=50` 1회 호출. |
| **`GET /api/tasks?include_execution_summary=1`** | 기존 `/api/tasks` 인증 유지 (봇 피어 토큰 포함, opt-in 플래그) | 기존 `attachNextSchedulesToTasks()` 배치 조인 직후 Rust `GET /internal/jobs?view=task_summary&task_ids=...`를 **단 1회** 호출(타임아웃 1,500ms, fail-open)해 각 `TaskPublic`에 `execution_summary` 필드를 부착. |
| **`POST /api/hubbot/jobs/:id/promote-task`** | Operator Hub Token 또는 Human Peer Token (`403` for bot peers) | 1클릭 "업무로 연결/승격". `mode: "link"` (기존 `task_id` 연결) 또는 `mode: "create"` (단일 `peers.db` 트랜잭션으로 `tasks` + 선택적 `bot_schedules` 생성 후 Rust `POST /internal/jobs/:id/link` 호출). `mutation_id`로 멱등성 보장. |

#### C. `GET /api/tasks/:id/workspace` Response Shape (Client-Agnostic: Web + Flutter Mobile)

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
    "room_id": "task:212",
    "parent_room_id": "grp:shipmas",
    "source_room_id": "direct:hubbot",
    "org_unit_id": 2,
    "business_unit_id": 5,
    "org_link": { "id": 2, "name": "제품팀", "source": "explicit" },
    "business_link": { "id": 5, "name": "OpenHubBot", "source": "cycle_bet" },
    "updates": [],
    "revision": 4,
    "version": 4
  },
  "room": {
    "context_room_id": "task:212",
    "fallback_room_id": "direct:hubbot",
    "exists": true,
    "message_count": 14,
    "is_ghost": false,
    "can_open_task_room": true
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
    "runtime": "rust",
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
      "goal": "...",
      "phase": "paused",
      "blocked_reason": null,
      "steps": [],
      "revision": 3
    },
    "pending_outreach": [],
    "jobs": [],
    "handoffs": []
  }
}
```

**Graceful Degradation Contract**:
- `HUBBOT_RUNTIME !== "rust"`이거나 Rust 사이드카가 타임아웃/`503`을 반환해도 `GET /api/tasks/:id/workspace`는 **HTTP 200**으로 `task`, `room`, `schedules`, `approvals`를 정상 반환하고 `execution.runtime_available = false`, `execution.degraded_reason = "rust_runtime_unavailable"`로 표시한다. 업무 관리 자체가 런타임 장애에 막히지 않는다.

---

## 4. Unified Screen & Navigation Map (`docs/gates/ui-gate.md` Compliant)

### 4.1 Entry-Point Convergence Table

모든 업무·일정·작업 진입점은 좁은 개별 서랍 대신 **단일 풀폭 Task Workspace**(`#tasks/:id`, SPA 경로 폴백 `/tasks/:id`)로 수렴한다. 기존 `#object=task:<id>` 공유 링크는 호환성을 유지하면서 `#tasks/:id`로 위임한다(단, 기존처럼 `resetBoardFiltersForRoute()`를 호출해 보드 필터를 파괴하지 않는다).

| Entry Surface | Existing Behavior (Fragmented) | Unified Target Route | Back-Navigation State Preserved |
| :--- | :--- | :--- | :--- |
| **Home KPI / Org / Business / Matrix Drilldown** (`07c`, `07e`) | `/api/tasks/:id` 액션 또는 보드 점프 후 필터 유실 | `#tasks/:id?from=home` | Home `window` (`24h`/`7d`/`30d`), `focus`, `activityMode`, `scrollTop`, 드릴다운 해시, 트리거 포커스 |
| **Board View** (`40-board-routing.js`) | `#taskInspectorDrawer` (우측 좁은 서랍) | `#tasks/:id?from=board` | `#board?...` 전체 쿼리(`q`, `priority`, `status`, `assignee`, `hideDone`, `groupBy`, `density`), 스크롤, 카드 포커스 |
| **List View** (`41-board-list-actions.js`) | `#taskInspectorDrawer` (우측 좁은 서랍) | `#tasks/:id?from=list` | `#board?viewMode=list&...` 정렬/컬럼 필터, 스크롤, 행 포커스 |
| **Schedule View** (`85-schedule-agenda-inspector.js`) | `#scheduleInspectorDrawer` (일정 단독 서랍) | `#tasks/:id?from=schedule&section=schedules` (빠른 시간 변경은 인라인 팝오버 유지, 상세는 통합 워크스페이스) | `#schedule?...` (`date`, `viewMode`, `bot`, `status`, `theme`, `q`, `activeBotsOnly`), 스크롤, 블록 포커스 |
| **Chat Job Card & Panel** (`76-messenger-job-cards.js`) | `#ktmJobPanel` (채팅 내부에만 고립) | `task_id` 존재 시: `#tasks/:id?from=chat&section=jobs&job_id=:jid`<br>`task_id == null` 시: **1클릭 "업무로 연결/승격"** -> 완료 즉시 `#tasks/:new_id` | 열려 있던 채팅 방 ID(`room_id`), 메시지 앵커 스크롤 위치, 대화방 복귀 시 `#messengerDialog` 재오픈 |
| **HubBot Settings Jobs Tab** (`78-hubbot-jobs.js`) | `#hubbotJobList` (단순 실행 리스트) | `task_id` 배지 클릭 -> `#tasks/:id?from=jobs&section=jobs` 또는 1클릭 "업무로 연결/승격" | 설정 탭 복귀 정보 |

**Back-Navigation Mechanics**:
- Issue #494 Stage 2(`07e-exec-detail-workspace.js`)의 풀폭 상세 패턴(`<section id="taskWorkspaceSpace">` inside `<main class="workspace">`)과 동일한 `captureTaskWorkspaceOrigin()` / `restoreTaskWorkspaceOrigin()` 스냅샷 스택을 사용한다.
- `← <이전 화면>` 버튼(예: `← 보드`, `← 일정`, `← 경영 홈`, `← 대화방`), `Alt+Left`, 브라우저 뒤로가기(`history.pushState` / `popstate`) 모두 동일한 복원 경로를 탄다.

### 4.2 4-Section Full-Width Task Workspace Layout

```text
+----------------------------------------------------------------------------------+
| [← 보드]  업무 #212  [대기 | 진행 중 | 검토 | 완료]  [보통 | 높음]   [💬 대화방] |
| 제목 (인라인 편집) · 담당 봇 [허브봇] · 마감 [2027-01-03] · 조직 [제품팀] · 사업 |
| 설명 & 마크다운 체크리스트 (접기/펼치기) · [주제방 열기 (실무 봇 배정 시만)]     |
+----------------------------------------------------------------------------------+
| SECTION 2: 진행 · 대기 · 승인 (Progress / Waiting / Approval)                    |
|  - 활성 Working Plan 단계 레일 (N단계 중 M단계 · owner_bot_id · blocked_reason)   |
|  - Pending Outreach 카운트다운 (응답 대기 중인 봇 + 경과 시간)                   |
|  - 대기 중 승인 카드 (human_approvals 인라인 승인/반려/응답)                     |
|  - 통합 입력창: [후속 지시 보내기] / 실행 중 작업 있으면 [중간 지시(Steer) 전송] |
+------------------------------------+---------------------------------------------+
| SECTION 3: 일정 (Schedules)        | SECTION 4: 작업 · 재시도 · 핸드오프 (Jobs)  |
|  - 연결된 bot_schedules 타임라인   |  - 연결된 hubbot_jobs 목록 (상태/종류/시간) |
|  - 반복 시리즈 (bot_schedule_series)|  - Usage Receipt 배지 (토큰/도구/모델/비용) |
|  - 기상 이력 (wake_attempts)       |  - steering_notes & handoffs depth/trigger  |
|  - [+ 일정 추가] [미루기] [완료]   |  - [중지] [재시도 요청] [대화에서 보기]     |
|                                    |  - (사이드카 503 시: 비파괴 안내 배너)      |
+------------------------------------+---------------------------------------------+
```

### 4.3 1-Click "업무로 연결/승격" Flow (`direct:hubbot` Multi-Step Jobs)

`direct:hubbot`에서 시작된 다단계 작업(`job.task_id == null`)이 `.job-card` / `#ktmJobPanel` 또는 `#hubbotJobList`에 표시될 때, 우측 헤더/푸터에 **단일 액션 버튼 `업무로 연결/승격`**을 노출한다.

1. **원클릭 인라인 팝오버 (네이티브 `<select>` 미사용)**:
   - 기본 탭 **"새 업무로 승격"**: 작업 `title`/`prompt`가 자동 채워진 1줄 확인 -> 클릭 즉시 `POST /api/hubbot/jobs/:id/promote-task` (`{ mode: "create", mutation_id }`) 호출 -> `tasks` 생성(기본 담당 `["hubbot"]`, 유령 `task:N` 방 미생성) + `hubbot_jobs.task_id` 연결 -> 토스트에 `[업무 워크스페이스 열기]` 제공.
   - 보조 탭 **"기존 업무에 연결"**: 진행 중 업무 검색 칩 선택 -> `POST /api/hubbot/jobs/:id/promote-task` (`{ mode: "link", task_id, mutation_id }`).
2. **가드레일**: 1턴 단발 채팅 응답(카드가 생성되지 않는 60초 미만 작업, `job_progress.rs: CARD_MIN_SECONDS = 60`)에는 승격 UI를 노출하지 않아 업무 원장 노이즈를 방지한다.

### 4.4 UI Gate Compliance Checklist (`docs/gates/ui-gate.md`)

- **Single Brand Accent**: 모든 기본 CTA·활성 세그먼트 필·포커스 링에 `--teal` (`#2dd4bf` dark / `#0f766e` light) 사용. 레거시 블루(`#245fc2`, `#91b6ff`) 금지.
- **Approved Exceptions Only**:
  - `[💬 대화방]` 점프 버튼에만 `.chat-launch` 웜 옐로우(`#fee500` / `#191919`) 적용.
  - 주제방 배지/도트에만 10색 토픽 팔레트(`--topic-*`) 적용.
- **Header Symmetry & Interaction Minimalism**:
  - 상태(`대기|진행 중|검토|완료`), 우선순위(`보통|높음`), 섹션 필터에 2클릭 네이티브 `<select>` 대신 1클릭 인라인 세그먼트 필 사용.
  - 두꺼운 `border-left` 초승달 스트라이프 금지.
- **SSE Focus Protection**:
  - `renderSig` 비교 + `document.activeElement` / 텍스트 선택(`hasSelectionInside`) 보호로 5초 폴링·SSE 틱이 입력 중인 제목/설명/지시문 포커스를 빼앗거나 클릭을 유실하지 않게 보장.
  - 영구 숨김 계약 유지: `.kt-react-row{display:none!important}`, `#boardSavedViewsBar{display:none!important}`, `#schedViewAgendaBtn{display:none!important}`.
- **Accessibility, Security & Build Hygiene**:
  - 다크/라이트 양 테마 WCAG AA 대비 `>= 4.5:1`.
  - `innerHTML` 0건, `eval(` 0건, `state.peers` 0건, 신규 em dash(`—`) 0건, 트랜지션 `<= 150ms`.
  - 신규 모듈 `web/dashboard/js/43-task-workspace.js`는 `< 2,500` lines + trailing newline 유지, `bun scripts/build_dashboard.mjs` 빌드 후 `bun`과 `node` 양쪽 `--check` 통과 필수.

---

## 5. Phased Implementation & Acceptance Criteria (Separate Small PRs, Approval-Gated)

각 단계는 독립 배포·롤백 가능한 소규모 PR로 분리하며, 머지 및 A1 배포 전 사용자 승인 게이트를 거친다.

### PR-1: Rust Sidecar + Broker Read-Bridge & Additive Schema

- **Target Branch**: `feat/p1-pr1-task-job-bridge`
- **Owned Files**:
  - Rust: `services/hubbot-rust/crates/hubbot-rig/src/jobs.rs`, `services/hubbot-rust/crates/hubbot-rig/src/job_progress.rs`, `services/hubbot-rust/crates/peers-hubbot/src/main.rs`
  - Broker: `broker.remote-hub.ts`, `broker/peer_tokens.ts`, `broker/executive_overview.ts` (필요 시 `org_unit_id` 자동 영속 헬퍼 공유)
  - Tests: Rust unit/integration tests (`jobs.rs`, `peers-hubbot/src/main.rs`), Python/Bun broker API contract tests (`tests/`)
- **Acceptance Criteria**:
  1. `hubbot_jobs`에 `task_id`, `schedule_id` 및 4개 인덱스가 무중단 additive migration으로 생성되고, `source_room_id = 'task:<id>'` 백필이 멱등(2회 실행 시 변경 0건)이며 `direct:hubbot` 행은 `NULL`로 보존된다.
  2. `GET /internal/jobs`가 `task_id`, `schedule_id`, `room_id`, `include=plan,handoffs,progress,outreach`, `view=task_summary&task_ids=...`를 지원하고, `view=card` 응답에 `task_id`/`schedule_id`가 포함된다.
  3. `GET /api/tasks/:id/workspace`가 단일 요청으로 4계층 데이터를 반환하며, Rust 사이드카 503/비활성 환경에서도 HTTP 200 + `execution.runtime_available: false`로 안전하게 폴백한다.
  4. `GET /api/tasks?include_execution_summary=1`가 100건 업무 조회 시 Rust 호출 1회 + SQL 배치 조인으로 **Zero N+1**을 테스트로 증명한다.
  5. `POST /api/hubbot/jobs/:id/promote-task`가 `mode=create`에서 `tasks`+`bot_schedules` 단일 트랜잭션, 기본 담당 `hubbot`, `mutation_id` 멱등성, `bot peer token -> 403` 인증 경계를 통과한다.
  6. `cargo test` + 브로커/pytest 회귀 스위트 100% 통과, 기존 `/api/tasks`, `/api/schedules`, `/api/hubbot/jobs` 응답 계약 무파괴(Non-Regression).

### PR-2: Web Full-Width Task Workspace & Chat Promotion

- **Target Branch**: `feat/p1-pr2-web-task-workspace`
- **Depends On**: PR-1 merged
- **Owned Files**:
  - New: `web/dashboard/js/43-task-workspace.js` (< 2,500 lines)
  - Updated: `web/dashboard/js/40-board-route-owner.js`, `40-board-routing.js`, `41-board-list-actions.js`, `07c-exec-dashboard-v4.js`, `07e-exec-detail-workspace.js`, `85-schedule-agenda-inspector.js`, `76-messenger-job-cards.js`, `78-hubbot-jobs.js`, `web/dashboard/css/*`, `dashboard.html` (rebuilt)
- **Acceptance Criteria**:
  1. Home KPI/드릴다운, Board, List, Schedule, Chat Job Card, HubBot Jobs 탭 모두 `#tasks/:id` (`/tasks/:id` 폴백 포함) 풀폭 워크스페이스로 수렴한다.
  2. `← 돌아가기` / `Alt+Left` / 브라우저 Back 시 직전 화면의 필터, 기간(`24h`/`7d`/`30d`), 스크롤, 키보드 포커스가 100% 복원된다(`#object=task:<id>`가 보드 필터를 초기화하지 않음).
  3. 4개 섹션(목표 헤더+맥락방 점프, 진행·대기·승인, 일정 타임라인, 작업·재시도·핸드오프 이력)이 모두 렌더링되며, SSE/5초 갱신 중 입력 중인 폼 포커스가 유지된다.
  4. `direct:hubbot` 다단계 작업 카드에서 1클릭 `업무로 연결/승격` 후 즉시 새/기존 Task Workspace로 이동할 수 있다.
  5. UI Gate 전 항목 통과: `--teal` 단일 강조색, `.chat-launch` 노랑 예외, WCAG AA 대비(다크/라이트), `innerHTML`/`eval`/`state.peers`/em-dash 0건, `bun scripts/build_dashboard.mjs --check` AND `node scripts/build_dashboard.mjs --check` 통과, Ego Lite 실렌더 스크린샷 검증 완료.

### PR-3: Flutter Mobile Task Workspace Parity

- **Target Branch**: `feat/p1-pr3-mobile-task-workspace`
- **Depends On**: PR-1 merged (PR-2와 병렬 진행 가능)
- **Owned Files**:
  - New: `apps/mobile/lib/screens/task_workspace_screen.dart`
  - Updated: `apps/mobile/lib/services/` (workspace & promote API client), `apps/mobile/lib/screens/board_tab.dart`, `bot_schedule_view.dart`, `chat_room_screen.dart`, `job_progress_sheet.dart`, `apps/mobile/lib/widgets/job_card.dart`
- **Acceptance Criteria**:
  1. 모바일이 Web과 동일한 클라이언트 중립 API(`GET /api/tasks/:id/workspace`, `POST /api/hubbot/jobs/:id/promote-task`)만 소비하며 모바일 전용 도메인 계산 로직을 복제하지 않는다.
  2. Board, Schedule, Chat `JobCard` / `JobProgressSheet`에서 동일한 4섹션 `TaskWorkspaceScreen`으로 진입하고 뒤로가기 시 필터/탭 상태를 유지한다.
  3. `direct:hubbot` 작업 카드에서 1클릭 "업무로 연결/승격" 바텀시트 동작 및 Rust 사이드카 503 시 비파괴 폴백을 지원한다.
  4. `flutter analyze` 0 issues, `flutter test` 신규 위젯/모델/계약 테스트 포함 100% 통과.
