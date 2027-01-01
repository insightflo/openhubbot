# OpenHubBot 상용 전환 실행계획 v1.0 (Adversarial-Review Reconciled)

- **작성일**: 2027-01-01 KST
- **대상 저장소**: `insightflo/openhubbot` (`main` 기준 커밋 `5b2abe67`, PR `#499` 병합 직후)
- **문서 성격**: docs-only 통합 실행계획 (런타임 코드 변경 없음 · 문서 PR 검토/병합이 곧 제품 기능·인프라·과금 승인을 의미하지 않음)
- **목표**: 1인/소규모 AI 회사가 복잡한 환경 설정 없이 자신의 AI 에이전트를 연결하고 업무를 지속적으로 운영할 수 있는 가입형 제품으로 전환한다. **기존 셀프호스팅 호환성을 영구 보존한다.**
- **기준 입력 및 교차 참조**:
  - 초안 v0.1 (`/tmp/openhubbot-commercial-readiness-plan-20270101.md`, sha256 `1480c03e1b27f82efeaec3f6fb395fb79ab3133b65a36cbed21a4cf07031ac6d`)
  - 프로젝트 품질 게이트: `docs/gates/architecture-gate.md`, `docs/gates/ui-gate.md`, `docs/architecture/multi-tenant-hub-core.md`
  - 동시 진행 중인 선행/형제 트랙 (중복 배차 금지):
    - P0 연속성 수정 브랜치: `fix/p0-hubbot-waiting-continuity`
    - P1 4계층 운영 UX 명세 PR `#503` (`docs/p1-task-centric-4layer-spec` → `docs/architecture/task-centric-4layer-spec.md`, OPEN)
    - P2 Workspace-per-Hub Control Plane 명세 PR `#502` (`docs/p2-workspace-hub-control-plane-spec` → `docs/architecture/workspace-hub-control-plane-spec.md`, OPEN)
  - 본 v1.0은 마닷(Maradot) 및 독립 적대적 리뷰어(Independent Adversarial Reviewer)가 제기한 **모든 Blocker 및 Major**를 명시적으로 통합·해소한다.

---

## 1. 작업 원칙

1. **연결·신뢰성·사용성·검증 우선**: 신규 기능 확장이 아니라 기존 핵심 기능의 연결, 장애 내성, 운영 UX 일관성, 외부 온보딩, 상용 격리·원가 검증을 우선한다.
2. **증거 기반 변경 절차**: 모든 코드 수정은 **구체적 장애/시나리오 → 실패 테스트 → 최소 수정 → 해당 전체 CI + 독립 재검증 → 별도 단계의 병합/배포** 순서를 따른다.
3. **선행 트랙 중복 배차 금지**: 이미 착수된 `fix/p0-hubbot-waiting-continuity`, PR `#503`, PR `#502`는 중복 착수하지 않고 본 계획의 게이트와 해소 조건에 맞춰 통합·보완한다.
4. **명시적 게이트 및 실패 복구**: 모든 하위 단계는 산출물, 종료(Exit) 기준, 실패 시 중단/롤백 방식, 다음 단계 진입 조건을 명시한다. **모니터링/관찰만으로 검증 통과를 보고하지 않으며, PR CI green만으로 운영 검증 완료로 간주하지 않는다.**
5. **승인 경계 엄수**: 운영 A1 배포, 운영 데이터/실제 피어 변경, 비용 발생 인프라, 외부 고객 모집, 실제 과금·약관·라이선스 확정, 시크릿 공유는 모두 **별도 CEO 명시 승인**을 필수로 한다(§7 참조).

---

## 2. 실측 기준선 (Verified Evidence Baseline, 2027-01-01)

| 영역 | 실측 사실 (Verified Evidence) | 미확정 / 주의 사항 |
|---|---|---|
| **G1 연속성 (`#466/#468`)** | `#466`은 첫 단계 완료 시 전체 목표 작업이 완료 처리되는 문제. `#468` merged (`93164a89`) 및 관련 CI 통과. A1 Rust `hubbot-rust.db`는 `waiting` 상태 제약과 실제 `waiting` 1건(`finished_at=NULL`) 존재. | 재시작·lease 만료·지연/중복 보고 시 목표 연속성 실제 E2E 미확정. `#470`(작업방 과다/분절), `#433`(중복 승인), `peer_not_found` 다수는 현행 `main` 기준 재현·분류 필요. |
| **G2 연결 (`#473` + `#499`)** | `#473` Gate-0A: 실제 Business 마닷(Dot) MCP OAuth / `list_peers` / 메시지 `6→7` / 예약 `8→9` 왕복 검증 및 임시 환경 정리 완료. `#499` (`5b2abe67`): `broker/pairing_bootstrap.ts` 기반 HTTPS pairing & download-free cloud polling 코드 병합 완료(운영 미배포). | 양쪽 모두 어댑터 후보일 뿐이며, 장기 OAuth refresh/revocation 보안 게이트(`deletePeerCascade` 내 `mcpOAuth` 철회 누락, `handleMcpRequest` 삭제 피어 부활 위험 등)와 통합 ACK 계약 미완. |
| **G3 데이터 단절 (A1)** | `peers.db`: `tasks` 291건(open 63건, `room_id` 15건, 영속 `org/biz_unit_id` 0건), `bot_schedules` 338건(101/101 active가 `task_id` 연결). `hubbot-rust.db`: `hubbot_jobs` 1,876건 + `hubbot_handoffs` 529건이 `task_id`/`schedule_id`와 **전혀 미연결**. | `Task` ↔ `Job` 승격·연결 원자성과 `task:N` backfill 충돌 처리, 공유 방 승인 귀속 정합성 필요. |
| **G5 A1 리소스·호스트 한계** | A1 실측: `42 peers` / `20,346 messages` / `291 tasks` / `338 schedules` / `1,876 jobs`. 디스크 합 약 `184 MiB` (`peers.db` 52.93 MiB + WAL 5.44 MiB + `hubbot-rust.db` 96.24 MiB + `attachments` 29.37 MiB). cgroup `MemoryCurrent` 합 약 `314 MiB` (`155.5 + 158.7 MiB`), 개별 `MemoryPeak` 합 약 `375 MiB` (`214.9 + 160.5 MiB`, **동시 peak 아님**). | A1은 디스크 여유 `46 GiB`에도 **swap `4.6 GiB` 사용 중**. 따라서 **A1은 SaaS 호스팅 및 컨테이너 벤치마크 대상에서 영구 제외**한다. |

---

## 3. 실행 순서 및 순환 의존 해소 (Execution Dependency Map)

초안 v0.1의 **`G4 ↔ G5` 순환 의존**을 해소하기 위해 G5를 **무과금 격리 프로토타입(`G5-Proto`)**과 **상용 파일럿·과금 출시(`G5-Commercial`)**로 분리하고, G1/G2/G3의 정확한 병렬·직렬 의존을 아래와 같이 고정한다.

```text
[Phase 1: Parallel Foundation]
  ├── G1-A (Rust P0 연속성: fix/p0-hubbot-waiting-continuity + 8종 fault injection)
  └── G2 PR-A (OAuth 보안 Blocker: immutable peer_id, 401/no-zombie, deletePeerCascade revoke, family_expires_at, SSO)
            │
            ▼ (G1-A + G2 PR-A 완료 후)
[Phase 2: Shared Contract & UX Read-Bridge]
  ├── G1-B + G2 PR-B (통합 Inbox/ACK/idempotency/room-reply 단일 계약 잠금 + #499 통합 + #470/#433/peer_not_found 트리아지)
  │         │
  │         ├──► G1-Soak (7일 혼합 봇 Soak — 반드시 G2 PR-A 머지 이후 착수!)
  │         └──► G2 PR-C (통합 '봇 추가→연결 승인→완료' UX + Capability 어댑터 라우팅)
  └── G3-A (반드시 G1-A 머지 이후 착수: PR-1 Read-Bridge/CAS → 와이어프레임 검증 → PR-2 Web Task Workspace)
            │
            ▼ (G3-A 완료 후)
  └── G3-B (PR-3 Flutter Mobile 패리티 + Home KPI 고도화)

[Phase 3: Unbilled Isolated Prototype → External Onboarding → Commercial Pilot]
  G5-Proto (Phase 0: 클린 ARM64 노드, A1 금지, 2 synthetic ws, Mock Entitlement, 4대 Broker SaaS Delta, B1–B4 벤치마크)
      │
      ▼ (G2 + G3 핵심 경로 + G5-Proto 통과 후)
  G4 (Step 1: 2+ OS 클린룸 자동 Preflight → CEO 승인 → Step 2: 실제 신규 외부 사용자 5명 Zero-Touch 온보딩)
      │
      ▼ (G1~G4 전 게이트 통과 + 별도 CEO 승인 후)
  G5-Commercial (1~5개 초대제 유료 파일럿 → WTP/원가 실증 → 단일 결제사 연동 → 유료 출시)
```

---

## 4. 5대 과제 상세 실행계획 (Blocker/Major 완전 해소)

### G1. 운영 안정화 (P0 — 최우선, 3단계 분리)

목표(`Task`)와 실행(`Job/attempt`)의 ID 및 종료 상태를 엄격히 분리하여, 하나의 업무가 `단계 1 완료 → 대기(waiting) → 후속 보고/재시작/일시 실패 → 동일 목표 재개 → 전 단계 완료`까지 유실·조기 종료·중복 부작용 없이 완주하도록 보장한다.

#### G1-A. Rust P0 연속성 PR (`fix/p0-hubbot-waiting-continuity`)
- **`DetachedTurn` 대기 복구**: `jobs.rs`의 `resumable = kind != DetachedTurn` 제외 조건으로 인해 재시작 또는 lease 만료 시 `waiting` 중인 `DetachedTurn` 목표 작업이 방치/유실되는 결함을 해소하고, 대기 중 재시작·lease 만료 복구 경로를 구현한다.
- **일시 장애 시 `waiting` 상태 보존(상한 적용)**: 모델/네트워크 등 일시 실패 발생 시 작업을 성급히 완료하거나 소멸시키지 않고 `waiting` 상태를 유지하되, **유한 재시도 상한(cap)과 백오프**, 실패 원인 및 회복 조치를 영속 기록한다.
- **시도별(per-attempt) 복구 컨텍스트 격리**: 각 실행 시도(attempt)의 컨텍스트를 분리하여 재시도/재개 시 이전 시도의 부분 출력이나 상태가 오염되지 않게 한다.
- **침묵 결함 및 조기 `waiting` 보고 차단**: `sync_waiting_jobs_for_plan_tx`의 침묵 실패/불일치 결함과 첫 단계 완료 직후 조기 `waiting`·`completed` 보고 전환을 차단하는 불변식 검사를 추가한다.
- **종료 게이트 — 8종 결정적(Deterministic) Fault-Injection 테스트 스위트** (모두 100% 통과, 거짓 완료 `0`, 유실 `0`, 중복 처리 `0`):
  1. `waiting` 중 실제 프로세스 재시작 (`DetachedTurn` 포함)
  2. Lease 만료 및 복구 인수인계
  3. 지연(delayed) / 역순(out-of-order) / 중복(duplicate) 보고 수신
  4. 일시적 모델/상위 오류 발생 및 retry cap·백오프 동작
  5. 연결 끊김 후 재연결(reconnect)
  6. 진행 중 명시적 취소(cancel/abort)
  7. 신규 작업과 동일 봇/방의 동시 실행(concurrency)
  8. 최종 종료(completed/cancelled) 이후 도착한 늦은 보고(late report) 무시·격리

#### G1-B. Broker Delivery-ACK / Idempotency 정합화 및 이력 결함 트리아지
- **G2 PR-B와의 단일 계약 잠금**: 전달 확인(Delivery ACK)과 작업 처리 결과를 엄격히 분리하고, 실패 전후 재전송/재처리에서 중복 부작용을 차단한다. 기존 SQLite 트랜잭션/outbox/lease/epoch 경계를 재사용하여 메시지·방(`room`)·답장(`reply`) 정확성을 보장한다.
- **현행 코드 기준 재현 및 분류**: `#470`(작업방 과다/분절 — 방 생성·재사용 조건 및 메시지/업무 연결), `#433`(중복 승인), `peer_not_found` 다발 오류는 `main` (`5b2abe67`) 기준 실제 코드 재현 테스트로 **현행 결함 vs 해소된 역사적 이슈**를 객관적으로 판정한다(역사적 이슈를 무조건 신규 결함으로 취급하지 않음).

#### G1-Soak. 7일 혼합 봇 Soak (PR 머지 게이트와 분리)
- **착수 조건**: 반드시 **`G1-A` + `G1-B` + `G2 PR-A`가 모두 병합된 뒤** 착수한다. (G2 PR-A 선행 이유: OAuth 피어가 7일 관찰 중 alias-drift 또는 삭제 피어 좀비 부활을 유발해 관찰 결과를 오염시키는 사고를 원천 차단.)
- **범위 및 기준**: 반복 실행되는 실제 혼합 봇 업무를 대상으로 관측 커버리지를 명시하며, 7일 이상 핵심 lifecycle 및 메시지 유실·중복 `0`, 미해결 P0 보안/업무 중단 `0`을 달성한다.
- **중단/롤백**: 운영 변경 전 격리 E2E 및 전체 CI 통과 필수. 운영 배포는 별도 CEO 승인 후 카나리·롤백·백업 검증 절차로만 진행한다.

---

### G2. 연결 단순화 (P0/P1 — G1과 분리된 범위로 병행)

사용자에게는 **`봇 추가 → 연결 승인 → 완료`**의 단일 경험을 제공하고, CLI/SSE · HTTP polling(`#499`) · Remote MCP OAuth(`#473`) · wake/event 차이는 백엔드 capability 어댑터로 은닉한다. **마닷(Dot) 방식이나 `#499` HTTP polling 어느 쪽도 전 봇 강제 표준으로 삼지 않으며**, 고유 `peer_id`·권한·전송/ACK/idempotency/room-reply 계약만 공통화한다.

#### G2 PR-A. OAuth 보안 Blocker 해소 (G1-A와 즉시 병렬 착수)
1. **불변 `peer_id` 바인딩**: `mcp_oauth_codes` 및 `mcp_oauth_tokens` (`broker/mcp_oauth.ts`)에 가변 별칭(alias)이 아닌 불변 `peer_id`를 영속 바인딩한다.
2. **삭제 피어 `401` 실패 및 좀비 부활 차단**: `broker.remote-hub.ts`의 `handleMcpRequest`에서 삭제된 피어에 대해 **자동 재등록/부활(zombie peer resurrection)을 전면 금지**하고 즉시 `401`을 반환한다.
3. **`deletePeerCascade` 내 OAuth 일괄 철회**: `deletePeerCascade`에서 기존 `peerTokens.revokeAllForPeer` · `pairingBootstrap.revokeAllForPeer`와 동일 트랜잭션/흐름으로 **`mcpOAuth.revokeAllForPeer(target)`**를 호출한다.
4. **절대 만료 상한(`family_expires_at`)**: refresh token family에 절대 만료 시한 `family_expires_at`을 강제하여 무한 갱신을 차단한다.
5. **운영자 OAuth 목록 조회·철회 API**: 운영자가 활성 OAuth 토큰/세션을 조회하고 개별 또는 피어 단위로 즉시 철회할 수 있는 API를 제공한다.
6. **`offline_access` 디스커버리·스코프 호환**: OAuth 메타데이터 디스커버리와 스코프 협상에서 `offline_access`를 표준 호환 처리한다.
7. **무토큰 `/oauth/authorize` 승인**: 인증된 운영자 세션 또는 SSO를 통해서만 `/oauth/authorize`를 승인하며, **원시 `HUB_TOKEN` 직접 입력을 0으로 제거**하고 채팅·로그 내 장기 토큰 노출을 금지한다.

#### G2 PR-B. 통합 Inbox / ACK / Idempotency 단일 계약 (G1-B와 계약 잠금)
- `/mcp` 도구(`check_inbox` + `ack_inbox` + `reply_message`/`send_message`의 `idempotency_key`)를 이미 병합된 `#499`(`broker/pairing_bootstrap.ts`의 `peer_adapter_state`, `idempotency_key` 기반 deferred side-effects, 어댑터 공용 room/reply validator)와 **하나의 계약으로 통합**한다.
- **제3의 분기된 ACK 트랙 신설 금지**: CLI/SSE, HTTP polling(`#499`), MCP OAuth(`#473`) 모두 동일한 delivery/ACK/idempotency/room-reply 불변식을 공유한다.

#### G2 PR-C. 통합 Add Bot UX 및 Capability 기반 어댑터 라우팅
- 단일 흐름: `봇 추가 → 종류/환경 선택 또는 자동 감지 → 연결 승인 → 첫 ping/답장 성공 및 상태 진단`.
- `Advanced` 수동 경로와 기존 레거시 봇 응답/호환성을 무중단 보존한다.
- Events/wake는 실제 클라이언트 지원과 비용이 검증된 경우에만 활성화하며, **10분 주기 예약 폴링을 '즉시 수신 보장'으로 절대 표기하지 않는다.**

#### G2 필수 검증 매트릭스 (Exit Gate)

| 검증 시나리오 | 대상 어댑터 범위 | 통과 기준 (Pass Criteria) | 필수 증거 |
|---|---|---|---|
| **`>1h` OAuth Refresh Rotation** | MCP OAuth (`#473`/Dot) | access 만료 후 refresh rotation 성공, 이전 refresh 재사용 시 family 전체 철회, `family_expires_at` 초과 시 거부 | 시간 제어 통합 테스트 + 실제 클라이언트 검증 로그 |
| **Delete-Peer Revocation** | MCP OAuth + HTTP `#499` + CLI | `deletePeerCascade` 호출 즉시 모든 토큰/OAuth 철회, 이후 `handleMcpRequest` `401` 반환, **좀비 피어 부활 0건** | 회귀 테스트 + DB 행 부재 확인 |
| **Rename Preserves `peer_id`** | 전 어댑터 | 피어 표시명/별칭 변경 후에도 기존 OAuth·페어링 세션 및 `peer_id` 유지, alias-drift `0` | 단위/통합 테스트 |
| **Mixed-Room Partial Failure Retry** | CLI(>=1) + Server(>=1) + MCP + HTTP `#499` | 동일 방 다중 봇 송수신 중 부분 실패·재전송 시 `idempotency_key`·`ack_inbox`로 중복 부작용 `0`, 정확한 `room`/`reply` 매핑 | 혼합 어댑터 계약 테스트 스위트 |
| **Pairing/Auth Edge & Reconnect** | HTTP `#499` + MCP + CLI | 1회성 페어링 소진·만료·철회·중복 차단, 오프라인→재연결 복구, 권한 부족 시 거부, 원시 `HUB_TOKEN`·장기 토큰 노출 `0` | 네거티브 보안 테스트 |
| **Legacy Compatibility** | 기존 CLI/서버 레거시 봇 | 기존 레거시 페이로드·응답 계약·`Advanced` 경로 변경 없이 정상 왕복 | 레거시 호환 회귀 테스트 |

---

### G3. 운영 UX (P1 설계 병행, 구현은 G1-A 머지 후)

#### 4계층 용어와 Architecture Gate §1 정합성 확정
`docs/gates/architecture-gate.md` §1 및 `docs/architecture/multi-tenant-hub-core.md`의 **2단계 도메인 SSOT(`주제방 = 목표 그룹 → 업무 = 일정`, 미배정 없음, 기본 `hubbot`, 비-`hubbot` 워커 배정 시에만 `task:N` lazy 생성, 클라이언트 중립 HTTP+SSE)**를 훼손하지 않고 실행 이력을 결합한다. 중복 의미의 신규 도메인 객체 생성은 금지한다.

| 계층 | 역할 및 정합 정의 | 저장 원천 (SSOT) |
|---|---|---|
| **작업그룹 · 대화방 (Room)** | 협업 맥락 컨테이너 (Level 1 주제방 = 목표 그룹, `task:N`은 워커 작업 시 lazy 생성; 단독 미배정 업무 카드 금지) | `peers.db` (Rooms/Messages) |
| **업무 (Task)** | 목표와 진행 단계의 단일 원천 (Level 2 SSOT, 소유자 필수·기본 `hubbot`) | `peers.db` (`tasks`) |
| **일정 (Schedule)** | Task의 실행 시점(단발·반복 occurrence) 뷰 — Task와 동일 SSOT, 별도 중복 객체 금지 | `peers.db` (`bot_schedules`, 단일 트랜잭션) |
| **작업 (Job / Run)** | 실제 실행·재시도·핸드오프·진행 이력 레이어 (Task에 귀속) | `hubbot-rust.db` (`hubbot_jobs`, `hubbot_handoffs`) |

#### PR `#503` (`docs/p1-task-centric-4layer-spec`) Blocker 해소 요건 (구현 전 필수 반영)
1. **권위적 영속 `job_id → task_id` 승격 클레임 CAS + Outbox/Reconciler**: `POST /api/hubbot/jobs/:id/promote-task`는 영속 unique 클레임 CAS와 durable pending/outbox/reconciler를 거쳐 **양쪽 DB 링크 확정 전에는 성공 응답을 반환하지 않는다.**
2. **Broker 검증 기반 `task:N` Backfill**: 기존 `hubbot_jobs`의 `task:N` 역채우기는 Broker의 실존 `tasks`와 대조 검증하며, 충돌·미존재 시 임의 추측 대신 명시적 **`unknown` / `unlinked`**로 표시한다.
3. **안정적 Working-Plan 참조만 허용**: 실행 중인 활성 plan 복제(active plan cloning)를 금지하고 안정적 working-plan 참조만 연결한다.
4. **공유 방 승인 귀속 정확성**: `human_approvals`에 additive `task_id`를 추가하고 공유 주제방에서도 승인 카드와 대상 업무를 정확히 상관(correlate)시킨다.
5. **Hash 라우팅 `#tasks/:id` 채택**: 웹 SPA 딥링크는 `#tasks/:id`를 사용하여 기존 REST JSON API `/tasks/:id`와의 경로 충돌을 완전히 방지한다.
6. **최소 권한 API 및 Fail-Open 계약**:
   - `GET /api/tasks/:id/workspace`는 **운영자 전용(operator-only)**으로 보호한다.
   - `GET /api/tasks/:id/workspace`는 연결된 작업 목록을 **절대 묵시적으로 잘라내지 않는다**: 응답 `execution`에 항상 `jobs_total` / `jobs_has_more` / `jobs_next_cursor`를 명시하고(`jobs_cursor` / `jobs_limit` 선택 쿼리 파라미터), UI는 남은 개수 + `[더 보기]` 커서 페이지네이션으로 이어 불러온다(zero silent 50-item truncation).
   - `GET /api/tasks?include_execution_summary=1`은 최소 권한·배치 조인(0 N+1)을 지키며, Rust sidecar `503` 시 `0`으로 위장하지 않고 **`null` / `unmeasured`**를 반환한다. `>200` 건 목록은 **필수 페이지네이션** — `limit <= 200` + `after_id` 커서(`limit > 200`은 명시 거부 또는 `200` 클램프 + `has_more`/`next_cursor`)으로 강제한다(`PR #503` 1:1 정합).
7. **명시적(Explicit) vs 추론(Derived) 조직/사업 단위 분리**: 영속 할당된 `org_unit_id`/`biz_unit_id`와 휴리스틱 추론 값을 별도 필드로 엄격 분리한다.
8. **`jobs.rs` `CANONICAL_COLS` 마이그레이션 안전성**: `hubbot_jobs`에 `task_id`/`schedule_id` 추가 시 `CANONICAL_COLS` 및 기존 쿼리/스냅샷 호환 마이그레이션을 무중단으로 보장한다.

#### UI Gate 및 시각화 기준 (`docs/gates/ui-gate.md`)
- Home = 조직·사업·운영 KPI, Topology = 관계; 시간 변화 `line` / 구성비 `donut` / 분포 적절 시각화. 기간 창은 운영 `24h`, 경영 `7d`, 장기 `30d` 고정. 관측 이력 없는 값은 `미측정`(`unmeasured`)으로 표시.
- 큰 상세는 본문 full-width Task Workspace, 간단한 편집만 side panel. 지표 클릭 → 동일 조건·정확한 집합 → 상세/실제 조치로 직결. CEO 결정카드는 근거·선택·취소/종료·동일 대화 맥락 재브리핑을 유지.
- `docs/gates/ui-gate.md` 전 항목 준수: 단일 강조색 `--teal`(`.chat-launch` 노랑 및 10색 토픽 분류 예외), 좌측 헤더 앵커 일치, 불필요 `<select>` 지양, SSE 포커스 보호, WCAG AA 대비, 파일 `< 2,500`줄, `bun`/`node scripts/build_dashboard.mjs --check`, `ibelick/skills` 시각 검증.

#### 단계 분리 (G3-A / G3-B)
- **G3-A (반드시 `G1-A` 병합 이후 착수)**:
  - **PR-1**: Rust + Broker Read-Bridge & Promotion CAS (위 8개 PR `#503` Blocker 해소 전량 포함).
  - **와이어프레임·시나리오 검증 게이트**: 전체 UI 확대 전, 실제 단일 업무 시나리오(보고서 작성 → 매주 일정 실행 → 실패 재시도 → 승인 대기 → 방에서 의사결정 + 분리된 업무/방 복구)가 모든 화면에서 **동일 ID·상태·기간·진행률**로 이어지는지 검증한다.
  - **PR-2**: Web Full-Width Task Workspace (`#tasks/:id`, 진입점 통합 시 원본 필터·기간·스크롤·포커스 보존).
- **G3-B (`G3-A` 이후)**:
  - **PR-3**: Flutter Mobile 패리티(동일 클라이언트 중립 HTTP+SSE API) + Home KPI 고도화(`24h`/`7d`/`30d`, explicit vs derived, `unmeasured`).

---

### G5-Proto → G4 → G5-Commercial (순환 의존 해소 및 단계적 상용 검증)

#### G5-Proto (Phase 0 — 무과금 격리 프로토타입, G4의 선행 기반)
PR `#502` (`docs/p2-workspace-hub-control-plane-spec`)의 아키텍처를 기반으로, **실제 과금 코드·쿠버네티스·공개 출시 없이** 가입·자동 프로비저닝·격리·원가 보정을 먼저 증명한다.
- **클린 ARM64 전용 노드 (A1 영구 금지)**: `4.6 GiB` swap을 사용 중인 운영 A1을 절대 사용하지 않고, 별도 클린 ARM64 노드(별도 CEO 인프라 승인 후)에 **합성(synthetic) 워크스페이스 2개**를 구동한다.
- **Workspace-per-Hub 컨테이너 격리**: `tenant_context.ts`는 현재 default-only 스캐폴드이므로 기존 단일 DB에 `tenant_id` 조건 몇 개를 덧씌워 다중 공유하지 않는다. 고객은 유저 단위가 아닌 **워크스페이스 단위**로 기존 하드닝 단일 컨테이너(독립 broker + HubBot + 별도 DB·첨부 namespace·OAuth/Vault 마스터/피어 키·기억·백업)를 할당받으며, 허브 URL/포트/토큰/설치를 직접 다루지 않는다.
- **필수 4대 Broker SaaS Additive Delta**:
  1. **Signed Edge Assertion + RBAC + 멤버십 철회 시 Live SSE 즉시 차단**: 사용자 입력 `hubId`/`Host`/헤더만 신뢰하지 않고 인증된 멤버십으로 라우팅을 확정하며, 멤버십/권한 철회 시 열려 있는 SSE 스트림을 즉시 종료한다.
  2. **Fail-Closed `.vault.key` 비활성화**: SaaS/관리형 모드에서는 로컬 `.vault.key` 파일 폴백을 전면 차단(fail-closed)하고 워크스페이스별 KMS 봉인 `CLAUDE_PEERS_VAULT_MASTER_KEY`만 허용한다.
  3. **`CLAUDE_PEERS_HUB_ID` 배선**: `tenant_context.ts`에 `CLAUDE_PEERS_HUB_ID`를 연결하고, Canonical-Origin OAuth (`CLAUDE_PEERS_PUBLIC_URL` + `PEERS_MCP_ALLOWED_HOSTS`)를 강제한다.
  4. **SaaS SSO `/oauth/authorize` (무토큰 승인)**: G2 PR-A와 동일하게 원시 `HUB_TOKEN` 입력을 0으로 제거한다.
- **일관된 Dual-DB + 첨부 백업 및 복구 경계**:
  - `peers.db` + `hubbot-rust.db` + 첨부파일의 정합 스냅샷을 **반드시 디스크 기반 스크래치 디렉터리(NEVER `/tmp` tmpfs)**에 스테이징한 뒤 암호화하여 오브젝트 스토리지로 전송한다.
  - 본 단계의 백업 수준은 **`RPO <= 1h` (NOT PITR)**로 정직하게 표기한다(실제 WAL 스트리밍 PITR 구현·검증 전까지 PITR이라 표기 금지).
  - **자동 복구(auto-recovery) = 컨테이너 재시작(restart) 전용**. 데이터 복원(restore)은 자동 실행하지 않고 **운영자 명시 승인 절차**로만 수행한다(오작동으로 인한 침묵 데이터 롤백 방지).
- **Idempotent Provisioning & `active` 준비 정의**:
  - 동시 중복 가입, 부분 실패, 재시도, orphan reconciler, 고유 볼륨/키 격리를 보장한다.
  - 워크스페이스 상태 `active` 및 라우트 등록 조건 = **`broker 정상` + `HubBot sidecar 정상` + `스토리지 마운트 정상` + `합성 첫 메시지 왕복 성공`**.
- **2-Workspace 교차 테넌트 네거티브 보안 테스트**:
  - 살아 있는 두 합성 워크스페이스(A, B)가 **동일한 `room`/`task`/`peer` ID**를 사용하도록 구성하고, A 권한으로 B의 Gateway / 직접 API / WS·SSE / MCP / OAuth callback / 파일·CDN / Push / Vault / 백업 / 복원 경로 접근 성공 **0건**을 검증한다.
  - A 장애·과부하의 B 영향 격리 및 삭제/복구 드릴은 **합성 워크스페이스 전용**으로 실행한다.
- **B1–B4 컨테이너 벤치마크 (가설 보정)**:
  - 사전 가설(`512 MiB` 기본 / `768 MiB–1 GiB` Pro RAM, `0.25–0.5 vCPU` 공유·버스트, `1 GiB` 논리 스토리지 + 첨부 분리, idle suspend 미보장 always-on 기준)을 B1(유휴)–B4(동시 피크) 실측으로 보정한다. 스토리지 하드 quota 도달 시에도 첨부 업로드만 제한하고 핵심 업무 메시지 유실은 `0`으로 유지한다.

#### G4. 외부 사용자 온보딩 및 패키징 (P1 — G2/G3 핵심 경로 + G5-Proto 완료 후)
셀프호스팅과 가입형 SaaS가 **동일한 G2 연결 계약**을 사용한다.
- **Step 1 — 자동화 클린룸(Zero-State) Preflight (인간 모집 전 선행 필수)**:
  - 기존 토큰·캐시·설정이 0인 새 환경에서 대상 OS **2개 이상**(Windows/macOS/Linux 중 고객 우선) + 모바일/PWA 핵심 경로를 자동 검증한다.
  - GitHub 릴리스 고정(pinning), SHA256 체크섬, 버전 호환성, 실제 다운로드를 검증하고 오래된 이슈·CI 실패를 현 버전 증거로 정리한다.
  - **`#497` Android APK 빌드 실패 분류**: 목표 온보딩 코호트가 Android APK 설치를 명시적으로 요구하지 않는 한 **별도 모바일 릴리스 트랙**으로 분리 관리한다(웹/데스크톱 온보딩과 혼합해 숨기거나 임의 차단하지 않음).
  - 오류 발생 시 해당 1단계부터 복구할 수 있는 자가 해결 문서 및 1회 설치/업데이트/이전/데이터 내보내기/연결 해제 경로를 제공한다.
- **Step 2 — 실제 신규 외부 사용자 5명 검증 (모집·발송 전 별도 CEO 승인 필수)**:
  - 가이드 문서는 제공하되 **운영자의 수동 원격 수정 및 대리 토큰 입력 0건** 조건으로 수행한다.
  - 목표: **5명 중 5명 첫 왕복 성공** + 후속 작업/예약 확인 + 복수 봇·장애 시 자가 복구 검증.
  - 측정 지표: 단계별 이탈 지점, 첫 가치 도달 시간(TTFV), 건당 지원 소요 시간. **동의 없는 개인정보 수집 금지.**

#### G5-Commercial (초대제 파일럿 1~5 → 유료 출시 — G1~G4 전 게이트 + CEO 별도 승인 후)
- **Stage 1 — 초대제 파일럿 (1~5개 워크스페이스)**: 실제 지불 의사(willingness-to-pay), 생존율, 동시 접속, 가입→첫 가치 전환율, 1인 운영 지원 시간을 실측한다.
- **Stage 2 — 단일 결제사 연동 (Stripe + PortOne 이중 구축 금지)**: 지불 의사 실증 및 별도 CEO 승인 이후에 **단일 결제 제공자**만 최소 범위로 연동한다.
- **재보정 단위 경제성(Unit Economics)**:
  - 고객 모델/API 비용은 **BYOK 기본**(운영사의 키 취급·재위탁 범위 명시; 크레딧 모델은 추후 하드 캡으로만 검토)으로 호스팅 원가와 엄격히 분리한다.
  - 월 워크스페이스당 원가에 컴퓨트·네트워크·스토리지·백업·관측뿐 아니라 **KMS CMK vs Envelope KEK 비용 구조**, **운영자 지원 시간 비용**, **결제 수수료**를 모두 포함해 B1–B4 + 파일럿 실측으로 가격 하한을 확정한다.
- **법무·라이선스·거버넌스 감사**: 상용 과금 전 `AGPL-3.0` (`LICENSE`), `LICENSE-COMMERCIAL.md`, 기여자 **CLA** 요건, 외부 의존성 라이선스, 개인정보 처리방침 및 이용약관을 정식 검토·확정한다.
- **안전한 Quota · 연체(`past_due`) · 해지 생명주기**:
  - 스토리지 soft 경고 + 하드 quota 시 첨부만 제한(중요 메시지 손실 금지).
  - 연체·구독 만료 시에도 **활성 루틴과 메시지를 무단 중단시키는 자동 일시정지(auto-suspend) 금지** — 유예 기간 + 읽기 전용(read-only) 및 데이터 내보내기(export) 창을 보장한다.
  - **만료나 과금 상태만으로 데이터·키를 자동 영구 파기(auto-shred)하는 동작을 절대 금지**하며, 보존 기간 경과 및 검증된 소유자/운영자 확정 절차 이후에만 파기한다.

---

## 5. 적대적 검토: 10대 실패 가설 및 v1.0 해소 매핑

초안 v0.1의 10대 적대적 실패 가설을 전량 보존하고 v1.0 통합 해소 게이트로 고정한다.

| # | 공격 / 실패 가설 | 심각도 | v1.0 통합 대응 및 강제 검증 게이트 |
|---|---|---|---|
| 1 | `#468` merged인데 중간 장애·재시작·지연 보고에서 완료됐다고 거짓 표시 | **치명** | **G1-A**: `DetachedTurn` 복구, retry cap, `sync_waiting_jobs_for_plan_tx` 수정 + **8종 결정적 fault-injection**(`0` 거짓 완료) + G1-Soak 분리. |
| 2 | Dot OAuth 1회 성공을 전체 어댑터·즉시 wake·장기 인증 성공이라 과장 | **높음** | **G2 PR-A/B/C**: 불변 `peer_id`, 삭제 피어 `401`(좀비 부활 `0`), `family_expires_at`, `#499` 단일 ACK 통합, 6종 어댑터 매트릭스, 10분 폴링 과장 표기 금지. |
| 3 | 작업·업무·일정·방을 또 다른 객체로 늘려 UX 복잡성/데이터 drift 심화 | **높음** | **G3-A**: `architecture-gate.md` §1 SSOT 유지, PR `#503` 8대 Blocker 해소(승격 CAS/outbox, `task:N` 검증 backfill, plan 비복제, `#tasks/:id`, `503`→`unmeasured`) + 단일 시나리오 종단 검증. |
| 4 | 컨테이너 격리를 멀티테넌트 보안으로 오인; Host/SSRF/SSE/파일/키/복구로 고객 간 누출 | **치명** | **G5-Proto**: 4대 Broker SaaS Delta(Signed Edge Assertion + Live SSE 철회, fail-closed `.vault.key`, `CLAUDE_PEERS_HUB_ID`, SSO `/oauth/authorize`) + 동일 ID 2-workspace 전 경로 교차 네거티브 테스트(`0` 성공). |
| 5 | 가입 중 부분 실패/재시도가 두 허브를 생성하거나 오염된 볼륨을 재사용 | **높음** | **G5-Proto**: idempotent provisioning saga + orphan reconciler + 고유 볼륨/키 + `active`(broker+sidecar+storage+합성 첫 메시지) 완료 후 라우트 등록. |
| 6 | 1 GiB 디스크 제한 또는 idle sleep으로 업무 메시지·루틴 유실 | **치명** | **G5-Proto / G5-Commercial**: B1–B4 벤치마크 보정, DB/백업 headroom 및 첨부 분리, 하드 quota 시 첨부만 제한, always-on 기준, 연체 시 auto-suspend/auto-shred 금지 + read-only export. |
| 7 | 가입·연결 지점마다 고객 지원이 필요해 1인 운영 비용 폭증 | **높음** | **G4 / G5-Commercial**: 클린룸 자동 preflight 선행 → 5명 무개입 온보딩(이탈·TTFV·지원시간 실측) → 원가표에 지원시간·KMS·결제수수료 포함 + 1~5 초대제 파일럿. |
| 8 | SaaS 개발이 본업 안정화와 연결 단순화 자원을 잠식 | **높음** | **실행 순서 잠금**: Phase 1은 `G1-A || G2 PR-A` 최우선. `G5-Proto`는 무과금 격리 프로토타입만, 결제·상용 출시는 G1~G4 완료 및 CEO 승인 이후로 격리. |
| 9 | 오픈소스 상용계획이 기존 사용자 신뢰 또는 라이선스/개인정보 요구와 충돌 | **높음** | **G4 / G5-Commercial**: 셀프호스팅 영구 호환, `AGPL-3.0`/`LICENSE-COMMERCIAL.md`/CLA·의존성 감사, 고지·동의·데이터 export·안전한 해지 절차 필수. |
| 10 | 7일 무결함 표본이 작아 수익화 안전을 과신 | **중간** | **G1-Soak + Fault Injection**: 7일 soak는 최소 진입 게이트일 뿐이며, 8종 의도적 fault injection·관측 커버리지 명시·안전한 카나리/롤백과 병행. |

---

## 6. 미검증 가설 및 반증 가능 테스트 매트릭스 (11대 검증 항목)

아래 11개 항목은 현재 시점(`5b2abe67`)에서 **가설(Hypothesis) 또는 미검증(Unverified)** 상태이며, 각 항목의 실행 가능한 반증 테스트(Falsifiable Test)를 통과하기 전에는 **검증된 사실(Verified Fact)로 승격·보고하지 않는다.**

| # | 사전 가설 / 현재 미검증 주장 | 현재 상태 | 실행 가능한 반증 테스트 (Executable Falsifiable Test) | 사실 승격 기준 (Promotion Criterion) |
|---|---|---|---|---|
| 1 | `#468` 병합 후 다단계 목표 작업이 재시작·lease 만료·지연/중복 보고에서도 연속성 유지 | 미검증 | **G1-A** 8종 결정적 fault-injection Rust 테스트 스위트 실행 (`fix/p0-hubbot-waiting-continuity`) | 8/8 시나리오 100% 통과, 거짓 완료 `0`, 유실 `0`, 중복 처리 `0` |
| 2 | `#470`(방 분절), `#433`(중복 승인), `peer_not_found`가 현재 `main`에서도 활성 결함인지 여부 | 미검증 | **G1-B** `5b2abe67` 기준 각 이슈별 자동 재현 스크립트 실행 및 코드 경로 추적 | 이슈별 `Active Defect` vs `Resolved/Historical` 판정 + 재현 로그/수정 회귀 테스트 확정 |
| 3 | Remote MCP OAuth(`#473`)가 1시간 이상 장기 세션, 피어 삭제, 피어 이름 변경에서 안전하게 동작 | 미검증 | **G2 PR-A** OAuth 통합/네거티브 테스트 (`>1h` refresh rotation, `family_expires_at`, `deletePeerCascade` → `401` 무좀비, rename 시 `peer_id` 유지) | 전 케이스 통과, 삭제 피어 부활 `0`, 원시 `HUB_TOKEN` 입력 경로 `0` |
| 4 | `/mcp`, `#499` HTTP polling, CLI/SSE가 단일 Inbox/ACK/Idempotency 계약으로 부분 실패 시 중복 부작용 차단 | 미검증 | **G1-B + G2 PR-B** 혼합 어댑터 부분 실패·재전송 계약 테스트 스위트 | 전 어댑터 `peer_adapter_state`·`idempotency_key` 정합 일치, 중복 부작용 `0`, 오배송 `0` |
| 5 | 혼합 봇 실제 반복 업무가 7일간 무유실·무중복으로 지속 작동 | 미검증 | **G1-Soak** (`G1-A`+`G1-B`+`G2 PR-A` 머지 후) 7일 연속 관측 + 커버리지 리포트 | 7일 연속 lifecycle/메시지 유실·중복 `0`, 미해결 P0 `0`, 관측 누락 구간 명시 |
| 6 | Cross-DB `Task ↔ Schedule ↔ Job ↔ Room` 연결 및 `task:N` backfill이 plan 복제·승인 오귀속 없이 일치 | 미검증 | **G3-A PR-1** 승격 CAS·outbox 장애 주입 테스트, 충돌 `task:N` backfill 테스트, 공유 방 승인 귀속 테스트 + 단일 시나리오 E2E | 미확정 링크 성공 응답 `0`, 충돌 시 `unknown`/`unlinked`, `503` 시 `unmeasured`, 전 화면 ID·상태·기간 일치 |
| 7 | `512 MiB` 기본 / `768 MiB–1 GiB` Pro RAM 및 `0.25–0.5 vCPU`가 동시 피크 부하를 OOM/루틴 기아 없이 감당 | 가설 (Pre-Benchmark) | **G5-Proto** 클린 ARM64 노드(A1 제외)에서 B1(유휴)–B4(동시 피크) 컨테이너 벤치마크 실행 | 동시 peak RSS·CPU throttle·p99 지연·루틴 정시율 실측 및 티어별 안전 하한 확정 |
| 8 | `1 GiB` 논리 스토리지 quota + 첨부 분리가 용량 포화 시 핵심 업무 메시지를 보존 | 가설 (Pre-Benchmark) | **G5-Proto** 합성 워크스페이스 디스크 quota 포화 주입 테스트 (soft 경고 → hard quota 도달 후 텍스트 업무 송수신) | soft 경고 정상 발송, hard quota 시 첨부만 거부, 핵심 텍스트 메시지·DB 트랜잭션 손실 `0` |
| 9 | 디스크 스크래치(non-`/tmp`) 기반 Dual-DB + 첨부 백업이 `RPO <= 1h` 정합 복원을 보장 | 미검증 | **G5-Proto** 합성 워크스페이스 부하 중 스냅샷 생성 → 클린 노드 복원 드릴 + 체크섬·교차 DB 무결성 검증 | `/tmp` tmpfs 사용 `0`, `peers.db`+`hubbot-rust.db`+첨부 정합 복원 100%, 측정 RPO `<= 1h` |
| 10 | 2개 라이브 합성 워크스페이스가 동일 ID 환경에서 전 경로 교차 테넌트 누출 `0` 및 Live SSE 즉시 차단 보장 | 미검증 | **G5-Proto** 동일 `room`/`task`/`peer` ID 2-workspace 자동 네거티브 보안 스위트 + 멤버십 철회 시 SSE 절단 + `.vault.key` fail-closed 테스트 | 교차 접근 성공 `0`(Gateway/API/WS·SSE/MCP/OAuth/파일/Push/Vault/백업/복원), 철회 즉시 SSE 종료, `.vault.key` 폴백 시 기동 실패 |
| 11 | 신규 외부 사용자가 운영자 개입 없이 `5/5` 첫 왕복을 완료하고, KMS/지원시간/결제수수료 포함 단위 경제성이 성립 | 미검증 | **G4** 2+ OS 클린룸 preflight + 5명 외부 코호트 측정 + **G5-Commercial** 1~5 초대제 파일럿 원가·WTP 원장 | 클린룸 100% + 외부 `5/5` 무개입 성공 + 파일럿 실측 기반 양(+)의 공헌이익 및 허용 지원시간 확인 |

---

## 7. 승인 경계표 (Strict Approval Boundaries)

| 구분 | 구체적 활동 범위 | 실행 권한 | 사전 조건 | CEO 별도 승인 |
|---|---|---|---|---|
| **자율 실행 (가역적 · 격리 · 라이브 영향 0)** | 문서·아키텍처 명세 PR 작성 (`docs/architecture/*`) | 에이전트 자율 (PR-only, 머지 금지) | 기준선 코드/게이트 대조 | 불필요 |
| **자율 실행 (가역적 · 격리 · 라이브 영향 0)** | `G1-A`, `G1-B`, `G2 PR-A/B/C`, `G3-A/B` 코드·테스트 PR 및 CI 실행 | 에이전트 자율 (PR-only, 머지 전 독립 리뷰 필수) | 실패 테스트 → 최소 수정 → CI | 불필요 (단, **병합·배포는 승인 필요**) |
| **자율 실행 (가역적 · 격리 · 라이브 영향 0)** | 로컬/CI 결정적 단위·fault-injection·계약·클린룸 자동 preflight 테스트, 읽기 전용 감사 | 에이전트 자율 | 합성/격리 데이터만 사용 | 불필요 |
| **승인 필수 (운영 변경)** | `main` 병합 후 **운영 A1 배포** (카나리·롤백 포함) | **차단 — 승인 대기** | 격리 E2E + CI + 독립 재검증 + 백업 검증 | **필수 (건별 명시 승인)** |
| **승인 필수 (비용 발생 인프라)** | 클린 ARM64 노드, 오브젝트 스토리지(R2/S3), KMS, 와일드카드 DNS/TLS 프로비저닝 | **차단 — 승인 대기** | G5-Proto 설계 검토 및 월 비용 추산 | **필수 (비용 상한 포함 승인)** |
| **승인 필수 (라이브 데이터/피어)** | 운영 DB 마이그레이션·데이터 수정, 실제 운영 피어 토큰/설정 변경 | **차단 — 승인 대기** | 사전 백업 + 롤백 계획 | **필수** |
| **승인 필수 (외부 커뮤니케이션)** | G4 신규 외부 사용자 5명 모집·연락, G5 초대제 파일럿 초대, 대외 공지/게시 | **차단 — 승인 대기** | G4 자동 클린룸 preflight 통과 | **필수** |
| **승인 필수 (상용화·법무·과금)** | 유료 가격표 확정, 단일 결제사 연동·실과금, 개인정보 고지·이용약관, `AGPL-3.0`/`LICENSE-COMMERCIAL.md`/CLA 결정, 유료 출시 | **차단 — 승인 대기** | G1~G4 전 게이트 + G5-Proto + 파일럿 WTP 실증 | **필수** |
| **승인 필수 (시크릿/외부 위탁)** | 시크릿·자격증명 공유, 외부 재위탁(sub-processor) 추가 | **차단 — 승인 대기** | 최소 권한 및 보안 검토 | **필수** |

---

## 8. 단계별 진입·종료 게이트 및 보고 규율

| 단계 | 진입 조건 (Entry Gate) | 종료 기준 (Exit Gate) | 실패 시 중단 / 복구 방식 |
|---|---|---|---|
| **G1-A** | `main` `5b2abe67` | 8종 fault-injection 100% 통과 + 전체 Rust CI + 독립 검증자 SHA 확인 | PR 병합 중단; 운영 A1 무영향 |
| **G2 PR-A** | `main` `5b2abe67` (G1-A와 병렬) | 불변 `peer_id`, 삭제 `401`/무좀비, `deletePeerCascade` 철회, `family_expires_at`, SSO `/oauth/authorize` 테스트 100% | PR 병합 중단; 기존 OAuth 배포 보류 |
| **G1-B + G2 PR-B** | G1-A + G2 PR-A 완료 | `/mcp` + `#499` 단일 Inbox/ACK/Idempotency 계약 통합 + `#470`/`#433`/`peer_not_found` 판정·수정 완료 | 계약 불일치 시 PR-C/Soak 착수 차단 |
| **G1-Soak** | **G1-A + G1-B + G2 PR-A 머지 완료** | 7일 혼합 봇 lifecycle/메시지 유실·중복 `0`, 미해결 P0 `0`, 관측 커버리지 명시 | 결함 재현 즉시 soak 중단 → 원인 PR 수정 후 타이머 초기화 |
| **G2 PR-C** | G2 PR-A + PR-B 완료 | 통합 Add Bot UX + Capability 라우팅 + 6종 검증 매트릭스 전 항목 통과 + 레거시 호환 유지 | 신규 UX 피처 플래그 비활성화 및 `Advanced` 경로 유지 |
| **G3-A** | **G1-A 머지 완료** | PR-1(PR `#503` 8대 Blocker 해소) → 와이어프레임 단일 시나리오 검증 → PR-2 Web Task Workspace + UI Gate 통과 | UI 확대 중단; 기존 뷰 유지, `503` 시 `unmeasured` fail-open |
| **G3-B** | G3-A 완료 | PR-3 Flutter Mobile 패리티 + Home KPI (`24h`/`7d`/`30d`, explicit vs derived, `unmeasured`) 통과 | 모바일/KPI 점진 롤백, 핵심 API 계약 무영향 |
| **G5-Proto** | PR `#502` 검토 + 클린 ARM64 노드 CEO 승인 | 4대 Broker SaaS Delta + 2-workspace 교차 누출 `0` + `RPO <= 1h` 복원 드릴 + B1–B4 벤치마크 완료 | 합성 노드 폐기/재생성(운영 A1 무영향); 자동 restore 금지 |
| **G4** | G2 + G3 핵심 경로 + G5-Proto 통과 | Step 1: 2+ OS 클린룸 자동 preflight 100% → CEO 승인 → Step 2: 외부 5명 중 5명 무개입 왕복 성공 + 지원시간 기록 | 이탈 지점 수정 전 추가 모집 중단; `#497`은 별도 모바일 트랙 분리 |
| **G5-Commercial** | **G1~G4 전 게이트 + G5-Proto + CEO 승인** | 1~5 초대제 파일럿 WTP·단위 경제성(KMS/지원시간/결제수수료) 실증 + 법무/라이선스 확정 → 단일 결제사 → 유료 출시 | 파일럿 단계에서 즉시 동결, 유예+read-only export 보장(auto-shred 금지) |

### 검수 및 진행 보고 규율
- 모든 진행 보고는 **(1) 실제 코드/PR SHA/CI 결과, (2) 현행 운영 상태, (3) 미검증 항목·리스크(§6 기준), (4) 다음 조치·승인 필요 결정** 4가지만 사실대로 보고한다.
- 장애나 차단 사유 발견 시 추측이나 관찰 요약으로 넘기지 않고, **재현 근거와 범위가 제한된 수정 지시**를 함께 기록한다.
