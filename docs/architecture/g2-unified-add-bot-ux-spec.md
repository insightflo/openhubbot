# G2 PR-C: 통합 '봇 추가' 프런트도어 UX 및 어댑터 라우팅 설계 명세서

> **Status**: Design Specification v1.1 (G2 PR-C, Docs-Only · Clean-Room · P1 Review Resolved)
> **Issue / Plan**: Issue `#473` · 상용 전환 실행계획 [`commercial-readiness-plan-20270101.md`](./commercial-readiness-plan-20270101.md) (PR `#504`) **G2 PR-C**
> **Baseline**: `origin/main` (`b0c23aff`, PR `#499` 병합) · 선행 PR `#506` (`G2 PR-A`: OAuth 보안 하드닝) · 선행 PR `#508` (`G2 PR-B`: `/mcp` + `#499` 단일 Inbox/ACK/Idempotency 계약)
> **Compliance**: [`docs/gates/ui-gate.md`](../gates/ui-gate.md) · [`docs/gates/architecture-gate.md`](../gates/architecture-gate.md) · [`docs/security-hardening.md`](../security-hardening.md) · [`docs/architecture/multi-tenant-hub-core.md`](./multi-tenant-hub-core.md)
> **Entry Gate**: G2 PR-A (`#506`) + G2 PR-B (`#508`) 머지 완료 후 구현 PR-C 착수 (본 문서 PR은 런타임 코드 무변경)

---

## 1. Executive Summary & Non-Negotiable Principles

### 1.1 핵심 목표 (CEO UX Mandate)

> *"연결 방식을 단일화하고 복잡한 건 뒤에서 처리하게 하는 거야"*

현재 웹 대시보드와 모바일 앱의 봇 연결 경로는 앱봇, 클라우드 봇, OpenBot, Hermes, 외부 앱 연결, 호스트 터미널 마법사 등으로 분산되어 있으며(`web/dashboard/markup/10-dialogs-core.html` `#registerDialog`, `web/dashboard/js/19-bot-discovery.js`, `20-onboarding-guide.js`), 사용자가 전송 프로토콜·환경 파일·토큰 종류를 직접 판단해야 한다.

**G2 PR-C**는 다음 두 축을 명확히 분리하여 이 문제를 해결한다.

1. **단일 사용자 프런트도어 (Unified Front-Door)**: 웹과 모바일 모두 **`봇 추가 -> 봇/앱 선택 -> 연결 승인 -> 연결 확인 (4단계 진행: 연결 승인됨 · 다음 확인 예정 · 왕복 검증됨 · 실패)`**의 단일 흐름으로 통합한다. 기본 화면에는 실제 봇·앱 이름과 구체적인 승인/설치 안내만 보여주고, 모든 전송·프로토콜 용어는 접이식 `고급 설정 (Advanced)` / `진단 상세`로 격리한다.
2. **얇은 공통 계약 + 이기종 백엔드 어댑터 (Thin Contract, Heterogeneous Adapters)**: 공통화 대상은 **고유 불변 `peer_id` · 권한 경계 · 전송/ACK/idempotency/room-reply 검증 계약**뿐이다. 뒤단의 전송·인증·깨우기(wake) 메커니즘(`cli_sse`, `mcp_oauth`, `http_poll`, 향후 `webhook`)은 어느 하나로 강제하거나 무조건 특정 방식(예: CLI)을 1순위로 고정하지 않고, 사용자의 실제 실행 환경과 봇의 능력(capability)에 따라 자동 선택한다.

### 1.2 Non-Negotiable Principles (절대 원칙)

1. **인증·동의·신뢰 경계 우회 금지 (Zero Security Bypass)**: 편의성을 이유로 원시 `CLAUDE_PEERS_HUB_TOKEN` 복사/입력, GET 링크 토큰 소모, OAuth 동의 생략, 삭제 피어 자동 부활(zombie resurrection)을 절대 허용하지 않는다.
2. **레거시 무중단 보존 (Zero Regression)**: 기존 CLI(`peers connect`), 서버 봇, Remote MCP 클라이언트, `#499` HTTP 페어링 봇, 그리고 수동 `고급 설정 / Advanced` 경로는 100% 하위 호환을 유지한다.
3. **셀프호스팅·관리형 공용 프런트도어**: 셀프호스팅 허브와 향후 관리형 SaaS(`openhubbot.com`, PR `#502` / `G5-Proto`)가 동일한 클라이언트 중립 HTTP+SSE API와 `hub_id` 테넌트 경계 위에서 같은 `'봇 추가'` UX를 사용한다.
4. **클린룸 법적 경계 (Clean-Room Legal Boundary)**: 본 설계와 구현은 공개 표준(**OAuth 2.1 + PKCE S256 + RFC 7591 DCR + RFC 9728/8414 Metadata + RFC 7009 Revoke**, **MCP Streamable HTTP**, **HTTPS POST Pairing + Poll**, **Webhooks**) 및 본 저장소의 기존 내부 모듈만 참조한다. 외부 클로즈드소스 제품 코드·UI·문구의 복제를 전면 금지한다.
5. **정직한 확인 대기·검증 상태 표기 (Honest Cadence & Proof)**:
   - 메시지 전달(`last_delivery_at`)과 응답 검증(`last_verified_at` / `last_response_at`)을 엄격히 분리한다.
   - 예약형 봇에 표시되는 대기 시간은 오직 **규칙적 폴링이 정상 동작한다는 가정 하의 '다음 확인 예정 대기시간'(`expected_next_checkin_wait`)**일 뿐이며, 실제 답변 생성 시간·외부 플랫폼 속도 제한/장애·스케줄러 실행 지터(wake jitter)는 별개다. 응답 SLA나 평균/최대 응답 시간 보장 문구를 절대 사용하지 않는다.
   - 실측 텔레메트리나 선언된 확인 주기가 아직 없으면 UI는 반드시 **`미측정 (Unmeasured)`**으로 표시한다(가짜 평균 생성 금지).
   - 서버 챌린지 유효 기간은 기존 `broker/pairing_bootstrap.ts`의 **`CHALLENGE_MAX_TTL_MS` (30분, `1,800,000 ms`)**를 재사용해 예약형 봇의 첫 확인 주기를 충분히 수용하며, 30분 초과 초저빈도 봇은 거짓 완료나 반복 타임아웃 루프 대신 **`verification_pending_slow_cadence` (사용자 수동 확인 또는 검증 대기)**로 정직하게 전환한다.
6. **비기술 기본 UX, 능력 기반 라우팅 & 검증된 경로 게이팅 (Non-Technical Default UI, Capability-First Routing & Verified-Capability Gating)**:
   - 기본 사용자 흐름(Step 1~5, 웹 모달·모바일 바텀시트)에서 원시 전송/프로토콜 약어(`MCP`, `SSE`, `HTTP`, `OAuth 2.1`, `PKCE`, `cli_sse`, `http_poll`)를 제거하고, 실제 봇/앱 이름과 쉬운 행동 안내만 노출한다. 기술 식별자는 접이식 `고급 설정 (Advanced)` 및 `진단 상세` 내부에만 배치한다.
   - 어댑터 선택은 절대 무조건 `cli_sse` 우선(CLI-first)이 아니다. 사용자의 실제 환경(클라우드 앱 vs 상시 로컬/서버), 인증/동의 지원, 실행 능력, 비용/주기, 상시 가동성에 따라 결정한다.
   - **검증된 경로만 표준 노출 (Verified-Capability UI Gating)**: 실제 제품·워크스페이스의 설치 가능성과 안전한 자격증명 저장 능력이 검증된 연결 경로만 표준 1-클릭 경로로 노출한다. 미지원이거나 프로덕션 검증이 완료되지 않은 흐름은 표준 원클릭 경로처럼 안내하지 않고 반드시 **`미지원`** 또는 **`실험·미확인`** 배지로 명시 구분한다.

---

## 2. End-to-End User Flow (Web & Mobile `'봇 추가'`)

사용자가 웹 대시보드 또는 모바일 앱에서 `'봇 추가'`를 누르면 아래 5단계 흐름을 거친다. 기본 화면에서는 터미널 명령어, `git`, `bun`, `.env` 파일 경로, 원시 토큰 문자열, 전송 프로토콜 약어를 노출하지 않으며, 전문 운영자용 설정과 기술 진단은 접이식 `고급 설정 (Advanced)` / `진단 상세` 아래 보존한다.

### Step 1. `'봇 추가'` 진입 및 연결할 봇/앱 선택

- **기본 진입 (비기술 사용자 친화형 1-클릭 카드)**: `web/dashboard/js/18-bot-add-presets.js`를 확장하여 프로토콜 이름 대신 **실제 봇/앱 이름과 검증된 연결 조건**으로 대상을 선택한다. 네이티브 `<select>` 2-클릭 드롭다운 대신 1-클릭 카드/세그먼트 칩을 사용한다.
  - **`Claude 앱 연결`**: 앱 안에서 로그인 후 승인 버튼 한 번으로 연결
  - **`ChatGPT / Dot (Business · Enterprise · Edu)`**: 워크스페이스 관리자/소유자가 커스텀 앱 연결을 설정한 뒤 앱 안에서 로그인·승인으로 연결 *(Gate-0A 실측 검증 경로 · 커스텀 앱 설정을 지원하지 않는 일반/개인 요금제는 **`미지원`** 배지로 안내)*
  - **`클라우드 · 웹 에이전트 연결`**: 안전한 자격증명 저장과 아웃바운드 요청이 확인된 호스팅 AI 봇·외부 웹 서비스에 1회용 연결 링크 전달 *(미검증 클라이언트·요금제는 **`실험·미확인`** 배지로 구분)*
  - **`내 컴퓨터 · 서버 에이전트 연결`**: 내 PC나 서버에서 직접 실행 중인 에이전트를 연결
  - **`잘 모르겠음 (자동 안내)`**: 봇의 실행 환경·지원 요금제·저장 능력을 간단히 확인해 검증된 연결 단계만 자동 선택
- **UI 노출 게이팅 규칙 (Verified-Capability Gating Rule)**: 실제 제품/워크스페이스 설치 가능성과 안전한 자격증명 저장 능력이 검증된 연결 경로만 표준 1-클릭 경로로 노출한다. **모든 ChatGPT/Dot 요금제가 단순 링크 붙여넣기만으로 연결되는 것처럼 표기하거나 암시하지 않으며**, 미지원 요금제·환경은 **`미지원`**, 합성 실행 가능성만 확인되고 프로덕션 저장·설치 검증이 끝나지 않은 흐름은 **`실험·미확인`** 배지로 명시 격리한다.
- **최소 입력**: 봇 표시 이름(`alias`) 1개(선택: 간단한 역할 설명).
- **고급 설정 (`Advanced`, 기본 접힘)**: 기존 수동 등록(`openRegisterModal` 레거시 분기), 호스트 멀티에이전트 설치(`herdr`/`hermes`/OpenBot host), 수동 `ohb_pt_*` 토큰 발급(`44-peer-tokens.js`), 연결 어댑터 직접 지정(`cli_sse` / `mcp_oauth` / `http_poll`), 확인 주기(`checkin_every_minutes`) 수동 입력에 접근한다.

### Step 2. 연결 승인 또는 1회용 연결 링크 전달

선택한 봇/앱의 검증된 능력에 따라 **앱 내 원클릭 승인** 또는 **1회용 연결 링크 전달** 중 하나만 제시한다. **어느 경로에서도 사용자에게 원시 `CLAUDE_PEERS_HUB_TOKEN` 복사·붙여넣기를 요구하지 않는다.**

- **사용자 기본 화면 안내 (비기술 문구)**:
  - **앱 승인형 (예: `Claude 앱 연결`, `ChatGPT / Dot (Business · Enterprise · Edu)`)**: 허브 주소를 앱(또는 워크스페이스 관리자 커스텀 앱 설정)에 등록한 뒤 열리는 승인 화면에서 지금 로그인된 계정으로 **`연결 승인`** 버튼만 누르면 완료된다고 안내한다.
  - **연결 링크형 (예: 검증된 `클라우드 · 웹 에이전트 연결`, `내 컴퓨터 · 서버 에이전트 연결`)**: 안전한 자격증명 저장과 외부 요청을 지원하는 대상 봇/에이전트에 30분 동안 유효한 **1회용 연결 링크**를 `[ 링크 복사 ]` 버튼으로 전달하도록 안내한다. 메신저에 공유해 미리보기가 떠도 링크가 소모되지 않는다는 안심 문구를 함께 표시한다. *(일반 ChatGPT/Dot 요금제에 대해 단순 링크 붙여넣기만으로 프로덕션 연결이 완료된다고 안내하지 않으며, 미검증 경로는 **`실험·미확인`** 또는 **`미지원`** 배지로 표기한다.)*

#### 내부 승인 프로토콜 계약 (백엔드 구현 기준 · UI에서는 `고급 설정 / 진단 상세`로 격리)

| 내부 경로 | 적용 대상 | 발급/승인 방식 | 보안 불변식 |
| :--- | :--- | :--- | :--- |
| **Path A: POST-only 단기 1회용 페어링** | 안전한 자격증명 저장이 확인된 클라우드·웹 에이전트, 로컬/서버 브리지(자동 클레임) *(주의: `#499` Phase 0-B는 10분 주기 합성 실행 가능성 검증이며 프로덕션 Vault 저장 미해결 -> 일반 ChatGPT/Dot 범용 원클릭 온보딩 미검증, `실험·미확인` 게이팅)* | 운영자 세션으로 `POST /api/peers/:id/pairing` 호출 -> `ohb_pair_*` 단기 코드(기본 TTL 30분, `PAIRING_DEFAULT_TTL_MS`) + 안내 링크(`/pairing/<code>`) 생성. 대상 봇은 **`POST /api/pairing/claim`** JSON body로만 클레임하여 피어 전용 `ohb_pt_*` 토큰을 1회 수령. | `GET/HEAD /pairing/<code>`는 읽기 전용 미리보기(`get_consumes_code: false`). 링크 프리뷰어·크롤러·브라우저 프리페치가 코드를 절대 소모하지 못함. URL query에 코드 포함 시 `400 code_must_be_in_body`. |
| **Path B: 플랫폼 표준 OAuth 2.1 + PKCE 동의** | 표준 원격 앱 승인을 지원하는 AI 앱 (`Claude 앱`, **Gate-0A 실측 검증된 `ChatGPT / Dot (Business · Enterprise · Edu)`** 커스텀 MCP 등; Dot은 워크스페이스 관리자/소유자의 커스텀 MCP 설정 필요) | 클라이언트가 `/mcp` 호출 -> `401` + `WWW-Authenticate` -> `/.well-known/oauth-protected-resource` / `oauth-authorization-server` -> `/register`(DCR) -> `GET /oauth/authorize` 승인 화면. 운영자는 기존 **대시보드 세션 쿠키(`ohb_sse`), Cloudflare Access, 또는 SaaS SSO**로 1-클릭 승인. | 원시 `HUB_TOKEN` 입력 0건(PR `#506`). 승인 시점에 불변 `peer_id`를 1회 확정 바인딩하고, PKCE `S256` + `family_expires_at`(최대 90일)을 적용. |

### Step 3. 능력 기반 어댑터 자동 선택 매트릭스 (Capability-Based Routing — NOT CLI-First)

> **핵심 원칙 (No Unconditional CLI-First & Verified-Capability Gating)**: `cli_sse`를 모든 사용자에게 무조건 1순위로 시도하거나 추천하지 않는다. 어댑터는 오직 **① 사용자의 실제 실행 환경 ② 인증·동의 지원 여부 ③ 실행 능력(로컬 셸 vs 원격 도구 vs 아웃바운드 요청) ④ 비용·확인 주기 ⑤ 상시 가동성**과 **실제 제품·워크스페이스 설치 및 안전한 자격증명 저장 검증 여부**의 조합으로 결정한다. 미지원·미검증 경로는 표준 원클릭 경로로 노출하지 않고 **`미지원`** 또는 **`실험·미확인`** 배지로 명시 구분한다.

#### 3.1 환경·능력별 결정 규칙 및 검증 근거 구분

1. **로컬 셸이 없는 호스팅/클라우드 AI 앱 (검증 근거를 엄격히 구분)**:
   - 로컬 CLI를 탐색(probe)하거나 터미널 설치를 제안하지 않는다.
   - **Business/Enterprise/Edu Dot (Gate-0A 실측 검증 완료)**: 실제 **OAuth 2.1 Custom MCP 인터랙티브 + 예약 깨우기(`Peers Gate0A Test`)**가 검증되었으며 워크스페이스 관리자/소유자의 커스텀 MCP 설정이 필요하다 -> **`mcp_oauth`**를 선택한다. (커스텀 MCP 설정을 지원하지 않는 일반 ChatGPT/Dot 요금제는 표준 경로로 노출하지 않고 **`미지원`** 배지로 안내한다.)
   - **Claude 앱 등 표준 원격 앱 승인 지원 앱**: OAuth 2.1 + Streamable HTTP 승인을 지원하므로 곧바로 **`mcp_oauth`**를 선택한다.
   - **HTTPS Pairing + Poll (`#499` Phase 0-B)**: 10분 주기 **합성(synthetic) 실행 가능성**은 검증되었으나 **프로덕션 Vault 자격증명 저장이 미해결**이며, **모든 ChatGPT/Dot 요금제의 범용 1회 붙여넣기 프로덕션 온보딩으로 검증되지 않았다**. 따라서 안전한 자격증명 저장과 아웃바운드 요청이 확인된 클라우드·웹 에이전트에만 표준 **`http_poll`**을 연결하고, ChatGPT/Dot 일반 요금제 등 미검증 조합은 반드시 **`실험·미확인`** 또는 **`미지원`** 배지로 게이팅한다.
2. **상시 가동 로컬 PC 또는 서버에서 사용자가 명시적으로 `내 컴퓨터 · 서버 에이전트 연결`을 선택한 경우**:
   - 상시 프로세스를 유지할 수 있고 사용자가 로컬 실행 의도를 명시했으므로 **`cli_sse`**를 선택한다.
   - 반대로 덮으면 절전되는 노트북·모바일이거나 사용자가 별도 설치 없이 가볍게 연결하려는 경우, `cli_sse`를 강제하지 않고 실제 지원이 검증된 `mcp_oauth` 또는 `http_poll`을 안내한다.
3. **복수 능력이 공존하는 환경 (`자동 안내` 선택 시)**:
   - 무조건 로컬 CLI를 먼저 시도하는 대신 아래 **능력 기반 의사결정 매트릭스**로 실제 제품 설치·보안 저장이 검증된 어댑터 중 가장 마찰이 적고 지속 가능한 경로만 선택한다.

#### 3.2 능력 기반 의사결정 매트릭스 (백엔드 내부 매핑 · UI 기본 화면에는 어댑터 코드 미노출)

| 사용자 환경 · 실행 조건 | 검증 상태 · UI 게이팅 | 인증/동의 지원 | 실행 능력 · 상시 가동성 | 선택 어댑터 (`adapter_kind`) | 검증 모드 | 기본 UI 대기/상태 안내 (정직 표기) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 호스팅 AI 앱 (`Claude 앱`, **Business/Enterprise/Edu Dot** — 워크스페이스 관리자/소유자 커스텀 MCP 설정 필요), 로컬 셸 없음 | **검증됨 (표준 노출)** *(Business/Enterprise/Edu Dot: Gate-0A `Peers Gate0A Test` OAuth 2.1 Custom MCP 인터랙티브 + 예약 깨우기 실측 완료)* | 표준 앱 승인(OAuth 2.1 + PKCE) 지원 | 원격 도구 호출 지원 (실시간 인터랙티브 세션 또는 예약 호출) | **`mcp_oauth`** (로컬 CLI 탐색·제안 안 함) | 라이브 세션이면 **즉시형**, 예약 깨우기면 **예약형** | 라이브: `실시간 확인 가능` · 예약형: `다음 확인 예정 대기시간` (미측정 시 **`미측정 (Unmeasured)`**) |
| 안전한 자격증명 저장과 아웃바운드 HTTPS 요청이 확인된 호스팅/웹 클라우드 에이전트 (로컬 셸·상시 소켓 없음) | **검증된 저장 환경만 표준 노출** *(주의: `#499` Phase 0-B는 10분 주기 합성 가능성 검증이며 프로덕션 Vault 저장 미해결 -> 일반 ChatGPT/Dot 1회 붙여넣기 온보딩은 **`실험·미확인`** 게이팅, 커스텀 앱 미지원 요금제는 **`미지원`** 배지)* | 1회용 페어링 링크(`POST /api/pairing/claim`) + 검증된 커넥터/시크릿 저장소 | 아웃바운드 HTTPS 요청 + 주기 실행 (비용·주기 제약 존재) | **`http_poll`** (로컬 CLI 탐색·제안 안 함) | **예약형** (30분 초과 시 `verification_pending_slow_cadence`) | 주기 설정 시: `다음 확인 예정 대기시간` (규칙적 폴링 정상 동작 가정 · 실제 응답 생성/플랫폼 지연 별도) · 미설정/실측 전: **`미측정 (Unmeasured)`** |
| 사용자가 명시적으로 선택한 상시 가동 PC · 서버 에이전트 | **검증됨 (표준 노출)** | 1회용 페어링 링크 또는 기존 피어 토큰 (`ohb_pt_*`) | 로컬 셸 실행 가능 + 상시 리스너 유지 가능 | **`cli_sse`** | **즉시형** | `상시 연결 (실시간 수신)` |
| 외부 이벤트 콜백 서명 수신을 명시적으로 지원하는 서버 (향후 확장) | **`실험·미확인` / 옵트인 전용** (실측 검증 전 비활성) | 전용 HMAC/서명 시크릿 (허브 토큰과 완전 격리, `docs/security-hardening.md` §4) | 인바운드 서명 콜백 수신 가능 + 비용·보안 경계 확인됨 | **`webhook`** (옵트인 전용, 미검증 시 비활성) | 서명 콜백 왕복 확인 | 실측 지원 확인 시에만 활성화 |

### Step 4. 능력·주기별 합성 검증 핸드셰이크 (Capability-Aware Verification Window)

자격증명 발급만으로 `왕복 검증됨`을 선언하지 않는다. PR-C는 기존 `broker/pairing_bootstrap.ts`의 챌린지 테이블(`pairing_verification_challenges`)과 상수 계약을 그대로 재사용하되, **고정 120초 챌린지 만료를 전면 폐기**한다.

> **왜 고정 120초 챌린지 만료를 폐기하는가?**
> 균일 도착(uniform arrival) 가정 하에 10분(600초) 주기 `http_poll` 봇은 120초 안에 첫 폴링이 도달할 확률이 최대 `120 / 600 = 20%`뿐이다. 즉 응답 생성 시간까지 감안하면 **80%를 넘는 정상 봇이 첫 폴링도 하기 전에 거짓 만료 실패**를 겪는다.

#### 4.1 기존 브로커 상수 재사용 및 검증 창 분기 (`broker/pairing_bootstrap.ts`)

`broker/pairing_bootstrap.ts`는 이미 다음 상수와 챌린지 레코드 필드를 제공한다. PR-C는 더 짧은 임의 상한을 새로 만들지 않고 **`CHALLENGE_MAX_TTL_MS` (30분, `1,800,000 ms`)**를 그대로 상한으로 재사용한다.

- **기존 상수 (`broker/pairing_bootstrap.ts`)**:
  - `CHALLENGE_MIN_TTL_MS = 1_000` (1초)
  - `CHALLENGE_DEFAULT_TTL_MS = 5 * 60_000` (5분, 300,000 ms)
  - `CHALLENGE_MAX_TTL_MS = 30 * 60_000` (30분, 1,800,000 ms)
- **기존 챌린지 레코드 필드 (`pairing_verification_challenges`)**:
  - `id`, `hub_id`, `peer_id`, `challenge_id`, `nonce`, `room_id`, `message_id`, `issued_at`, `expires_at`, `polled_at`, `verified_at`

실제 검증 창은 대상 봇의 능력·선언 주기(`checkin_every_minutes`)·최근 관측 폴링 간격에 따라 세 경로로 분기한다.

1. **즉시형 (Immediate / Realtime)**: `cli_sse` 또는 인터랙티브 라이브 `mcp_oauth` 세션
   - UI는 즉각적인 피드백을 위해 **짧은 인터랙티브 활성 스피너(예: 60~120초 화면 대기 표시)**를 보여주되, 백엔드 챌린지 레코드는 동일한 `pairing_verification_challenges` 테이블에서 `CHALLENGE_DEFAULT_TTL_MS` (5분) 기반으로 유지한다(UI 스피너 경과가 서버 챌린지를 조기 만료시키지 않음).
2. **예약형 (Scheduled / Polled, 주기 `<= CHALLENGE_MAX_TTL_MS`)**: `http_poll` 또는 예약 깨우기형 `mcp_oauth`
   - 서버 챌린지 TTL(`ttl_sec`)은 **선언된 확인 주기(`checkin_every_minutes`) 또는 최근 관측 폴링 간격 + 응답 여유 시간(headroom, 예: `cadence + 5분`)**으로 계산하며, **`CHALLENGE_MAX_TTL_MS` (30분, `1,800,000 ms`)**를 상한으로 캡한다.
   - 예: 10분 주기 `http_poll` 봇은 `ttl_sec = 900` (15분 = 10분 주기 + 5분 여유) 등 `CHALLENGE_MAX_TTL_MS` 이내의 충분한 창을 부여받아, 120초를 훨씬 지난 시점에 첫 폴링이 도착해도 정상적으로 왕복 검증을 완료한다.
   - UI는 **`다음 확인 예정` (`awaiting_checkin`)** 상태와 예상 확인 시각(`next_expected_at`)을 표시하며, 사용자가 모달을 열어둔 채 기다리지 않도록 **`닫고 백그라운드에서 기다리기`** 버튼을 제공한다.
   - **재진입 상태 보존 (Idempotent Resume)**: 사용자가 모달을 닫았다가 다시 열면 `GET /api/peers/:id/onboarding-status`가 기존 미만료(`expires_at > now`, `verified_at IS NULL`) 활성 챌린지를 반환하고, 프런트엔드는 **동일한 보류 `challenge_id`를 그대로 이어받아 표시**한다(중복 챌린지 재발행 금지).
3. **30분 초과 초저빈도 주기 (`cadence > CHALLENGE_MAX_TTL_MS`)**: 예: 60분 주기, 하루 1회 실행 봇
   - 30분 서버 챌린지 상한을 넘어서는 봇에 짧은 타임아웃을 반복 발행하지 않는다.
   - 자격증명 발급 직후 **`verification_pending_slow_cadence` (사용자 수동 확인 또는 검증 대기)** 상태로 명시 전이한다.
   - **절대 거짓으로 `왕복 검증됨` 처리하지 않으며**, **반복 타임아웃 실패 루프에 빠뜨리지 않는다**.
   - **재페어링 없는 수동 확인 계약 (`[지금 확인 요청]`)**: `verification_pending_slow_cadence` 상태에서 사용자가 **`[지금 확인 요청]`**을 누르면, 기존 승인(발급된 피어 토큰 또는 OAuth 세션)과 **불변 `peer_id`를 그대로 유지한 채** 1회 수동 검증 챌린지를 발행하고, 봇의 수동 폴링 + 정확 상관 왕복(`exact room_id + reply_to_id + nonce`)을 완료하여 **`왕복 검증됨` (`verified`)**에 도달해야 한다(**재페어링 0건, 중복 피어·연결 행 생성 0건, 신규 자격증명 발급 0건**).

#### 4.2 합성 검증 시퀀스 (공통 브로커 트랜잭션)

```text
[Web/Mobile UI]                      [Broker Core]                         [Target Bot Adapter]
       |                                   |                                        |
       |-- POST /api/pairing/challenge --->|                                        |
       |   { peer_id }                     |-- check active pending challenge       |
       |   (or resume existing pending     |   (reuse same challenge_id if active;  |
       |    challenge_id on re-entry)      |    else compute ttl_sec from cadence   |
       |                                   |    + headroom, capped at               |
       |                                   |    CHALLENGE_MAX_TTL_MS = 30m;         |
       |                                   |    if cadence > 30m -> slow_cadence)   |
       |                                   |                                        |
       |                                   |-- sendMessage(direct:<peer_id>,        |
       |                                   |     challenge_id + 128-bit nonce) ---->|
       |<-- 201/200 { challenge_id,        |                                        |
       |     message_id, room_id,          |                                        |
       |     expires_at, next_expected_at, |                                        |
       |     verification_mode, reused } --|                                        |
       |                                   |                                        |
       |  [Scheduled: awaiting_checkin]    |          (1) poll / SSE / check_inbox  |
       |  user may click "닫고 백그라운드  |<-- sets polled_at & last_delivery_at --|
       |  에서 기다리기" & reopen safely   |                                        |
       |                                   |          (2) reply to message_id in    |
       |                                   |              exact room_id with nonce  |
       |                                   |<-- POST /api/pairing/respond OR        |
       |                                   |    /mcp reply_message OR /send-message |
       |                                   |                                        |
       |                                   |-- Single Immediate SQLite TX:          |
       |                                   |   * verify peer_id == replyParent.to_id|
       |                                   |   * verify exact room_id & reply_to_id |
       |                                   |   * verify polled_at IS NOT NULL       |
       |                                   |   * timingSafeEqual(nonce) & unexpired |
       |                                   |   * mark verified_at, last_verified_at,|
       |                                   |     last_response_at, ack_ids          |
       |<-- SSE peer_adapter_state --------|                                        |
       |    verified_correlation: true     |                                        |
```

- **검증 통과 조건 (`verified_correlation: true`)**:
  1. 챌린지 메시지가 실제 대상 피어에 의해 조회되었을 것(`polled_at IS NOT NULL`, `cli_sse`·`mcp_oauth`의 경우 수신/폴링 확인 경로에서 동일하게 마킹).
  2. 응답 메시지가 **정확한 `room_id`(`direct:<peer_id>`)**와 **정확한 `reply_to_id`(`challenge.message_id`)**를 참조할 것(교차 방 스푸핑 차단).
  3. 만료 전(`expires_at > now`, 최대 `CHALLENGE_MAX_TTL_MS` = 30분)이며 128-bit `nonce`가 상수 시간 비교(`timingSafeStringEqual` 또는 토큰 경계 일치 `textContainsExactToken`)로 일치할 것.
  4. 단일 immediate SQLite 트랜잭션에서 `pairing_verification_challenges.verified_at`을 1회 소비하고, `peer_adapter_state.last_verified_at`과 `last_response_at`을 동시에 기록할 것.

### Step 5. 승인 이후 4단계 진행 상태 (4-State Post-Auth Progression)

이진 `연결됨 / 실패` 대신, 승인 이후의 현실을 정확히 반영하는 **명시적 4단계 상태**를 사용한다.

| 단계 상태 (UI 라벨) | 내부 상태 코드 | 의미 및 조건 | 사용자 화면 표시 & 주 액션 |
| :--- | :--- | :--- | :--- |
| **1. `연결 승인됨`** | `authorized` / `paired` | 자격증명(페어링 토큰 또는 OAuth 세션)이 발급되어 불변 `peer_id`에 바인딩됨. 아직 첫 왕복 응답 검증 전. | 봇 이름과 승인 완료 배지 표시. 즉시형은 검증 요청 시작, 예약형은 `다음 확인 예정`으로 자동 전환. |
| **2. `다음 확인 예정`** | `awaiting_checkin` *(30분 초과 주기: `verification_pending_slow_cadence`)* | 예약형 봇이 첫 확인 시각(`next_expected_at`)을 기다리는 정상 대기 상태. 30분 초과 저빈도 봇은 타임아웃 루프 없이 수동 확인/검증 대기 유지. | **다음 확인 예정 시각**과 정직한 안내(규칙적 확인 정상 동작 가정 · 실제 응답 생성 및 서비스 지연 별도 · 실측 전 `미측정`) 표시. **`[ 닫고 백그라운드에서 기다리기 ]`** 버튼 제공(닫았다가 다시 열어도 동일 `challenge_id` 그대로 복원, 중복 발급 0건). |
| **3. `왕복 검증됨`** | `verified` | 정확한 `room_id + reply_to_id + nonce` 왕복 확인 완료(`verified_correlation: true`, `last_verified_at` 및 `last_response_at` 기록). | 최근 확인 시각과 정직한 확인 주기 안내(실측 없으면 `미측정 (Unmeasured)`) 표시. 주 버튼 **`[ 대화방 열기 ]`** (`direct:<peer_id>` 이동). |
| **4. `실패`** | `failed` | 자격증명 만료/철회, 권한 불일치, 검증 창 초과, 상관 불일치 등 명확한 오류 발생. | **쉬운 한국어 원인 요약(1개)** + **즉시 실행 가능한 다음 조치(1개)** 버튼. 기술 오류 코드와 상세 파라미터는 접이식 `진단 상세`에 배치. |

#### 실패 원인별 사용자 안내 및 단일 다음 조치 (기본 UI 비기술 문구 / 내부 코드 분리)

| 기본 UI 사용자 요약 (비기술 문구) | 단일 구체적 다음 조치 (1 Action) | 내부 실패 코드 (`진단 상세` / API) |
| :--- | :--- | :--- |
| 연결 링크의 유효 시간(30분)이 지났거나 이미 사용되었습니다. | **[ 새 연결 링크 만들기 ]** (기존 미사용 링크·토큰 자동 정리) | `pairing_expired_or_used` (`410`) |
| 이 봇은 최근 15분 안에 활동 중입니다. 기존 연결을 교체할까요? | **[ 기존 연결 교체하고 다시 연결 ]** (`reconnect: true` 명시 재발급) | `active_peer_requires_reconnect` (`409`) |
| 보안 업그레이드로 앱 연결을 한 번 다시 승인해야 합니다. | **[ 앱 연결 다시 승인 ]** (기존 대화방·이력 100% 유지) | `oauth_legacy_reapproval_required` (`401`) |
| 삭제되었거나 사용할 수 없는 봇입니다. | **[ 새 봇으로 다시 연결 ]** (삭제된 봇 부활 없이 신규 등록) | `oauth_peer_deleted_or_invalid` (`401`) |
| 연결은 승인되었지만 설정된 확인 창 안에 첫 응답이 오지 않았습니다. | **[ 연결 상태 다시 확인 ]** (봇 실행 상태 및 마지막 확인 시각 표시) | `challenge_not_polled_timeout` |
| 봇이 답장을 보냈지만 확인 요청과 일치하지 않습니다. | **[ 확인 요청 다시 보내기 ]** (신규 확인 요청 발급 + `진단 상세` 안내) | `challenge_correlation_mismatch` |
| 현재 허브 주소가 보안 허용 목록에 등록되어 있지 않습니다. | **[ 허브 주소 허용 방법 보기 ]** (`docs/security-hardening.md` §3 안내) | `dns_rebinding_blocked` (`403`) |

> **중요**: `verification_pending_slow_cadence` (확인 주기가 30분 `CHALLENGE_MAX_TTL_MS`를 초과하는 저빈도 봇)는 **`실패` (`failed`)가 아니다**. `연결 승인됨` 이후의 정상적인 검증 대기 하위 상태로 표시하며, 거짓 `왕복 검증됨` 처리나 반복 타임아웃 실패를 절대 발생시키지 않는다.

---

## 3. Existing Module Reuse Table (No Reinventing Auth)

PR-C는 인증·토큰·OAuth·ACK·멱등성 로직을 새로 작성하지 않는다. `main` + `#499` + `#506` + `#508`의 검증된 모듈을 그대로 조합하고, **얇은 오케스트레이션·능력 기반 추천·4단계 상태 집계·UI 델타**만 추가한다.

| UX 단계 | 재사용할 기존 모듈 (브랜치/PR 기준) | 기존 제공 심볼 / 엔드포인트 | PR-C 최소 추가 델타 (Minimal Delta) |
| :--- | :--- | :--- | :--- |
| **Step 1. 프리셋 · 대상 선택** | `web/dashboard/js/18-bot-add-presets.js` (`main`), `19-bot-discovery.js` (`main`), `apps/mobile/lib/screens/hubs_tab/get_started_onboarding_sheet.dart` (`main`) | `listBotAddPresets()`, `botAddPreset()`, `ONBOARDING_BOT_TEMPLATES`, `CLAUDE_CONNECT_GUIDE_SOURCE` | 프리셋을 실제 봇/앱 중심 비기술 라벨(`Claude 앱 연결`, `ChatGPT / Dot (Business · Enterprise · Edu)`, 검증된 `클라우드 · 웹 에이전트 연결`, `내 컴퓨터 · 서버 에이전트 연결` 등)로 정리하고, 환경/능력 및 검증 게이팅 메타데이터(`environmentKind`, `authSupport`, `alwaysOnHint`, `verificationBadge`: `verified` / `experimental_unverified` / `unsupported`) 추가; 단일 모달/바텀시트 진입점으로 통합 |
| **Step 2A. 단기 페어링 발급·클레임** | `broker/pairing_bootstrap.ts` (`main` `#499`), `broker/peer_tokens.ts` (`main`), `broker.remote-hub.ts` (`main`) | `POST /api/peers/:id/pairing`, `GET/HEAD /pairing/:code`, `POST /api/pairing/claim`, `PAIRING_DEFAULT_TTL_MS` (30분), `peerTokens.issue/revokeUnusedByLabel`, `ACTIVE_PEER_RECLAIM_GUARD_MS` | 신규 `GET /api/peers/:id/onboarding-status` (읽기 전용 집계: 4단계 상태 `authorized` / `awaiting_checkin` / `verification_pending_slow_cadence` / `verified` / `failed`, 활성 보류 `challenge_id`, `next_expected_at`, 정직한 `expected_next_checkin_wait` / `unmeasured` 반환) |
| **Step 2B. 원격 앱 OAuth 2.1 승인** | `broker/mcp_oauth.ts` (`#506` G2 PR-A), `broker/sse_cookie.ts` (`main`), `broker.remote-hub.ts` (`#506`) | `/.well-known/*`, `/register`, `/oauth/authorize` (세션 쿠키/CF Access/SSO 무토큰 승인), `/oauth/token` (PKCE S256 + `family_expires_at`), `GET /api/mcp/oauth/sessions`, `POST /api/mcp/oauth/peers/:id/revoke` | 모달 내 쉬운 앱 연결 안내 + 활성 세션 상태 배지 + 레거시 `peer_id IS NULL` 철회 시 1-클릭 재승인 안내 연동 |
| **Step 3. 능력 기반 어댑터 추천 · 상태 기록** | `broker/pairing_bootstrap.ts` (`#499` + `#508`), `web/dashboard/js/19-bot-discovery.js` (`main`) | `peer_adapter_state` 테이블 (`VALID_ADAPTER_KINDS`: `http_poll`, `cli_sse`, `mcp_oauth`, `webhook`), `checkin_every_minutes`, `expected_reply_latency_sec` (하위 호환 필드), `recordAdapterPoll`, `recordAdapterResponse` (`#508`) | 브로커 공용 순수 함수 `recommendAdapter(capabilities)` 추가 (환경·인증지원·실행능력·비용/주기·상시가동성 기반, **CLI-first 편향 금지**); `expected_next_checkin_wait` 정직 직렬화(실측/주기 미존재 시 `unmeasured`); `cli_sse` `/events`·`/heartbeat` 타임스탬프 일관 업데이트 |
| **Step 4. 주기 인식 합성 검증 핸드셰이크** | `broker/pairing_bootstrap.ts` (`#499` + `#508`), `broker.remote-hub.ts` (`#508`) | `POST /api/pairing/challenge`, `CHALLENGE_DEFAULT_TTL_MS` (5분), `CHALLENGE_MAX_TTL_MS` (30분, `1,800,000 ms`), `pairing_verification_challenges`, `executeIdempotentSendOrReply`, `ackOwnedMessages`, `/mcp` `check_inbox` / `ack_inbox` / `reply_message` | 능력·주기별 `resolveChallengeWindow()` 추가 (예약형 `cadence + headroom`을 `CHALLENGE_MAX_TTL_MS` 30분 상한 내 적용, `>30분`은 `verification_pending_slow_cadence`); 재진입 시 미만료 보류 `challenge_id` 재사용(중복 챌린지 발행 방지); `cli_sse`(`/send-message`)·`/mcp` `reply_message`에 동일 `verified_correlation` 검증 훅 배선 |
| **Step 5. 4단계 상태 진단 · 토큰/세션 관리** | `web/dashboard/js/44-peer-tokens.js` (`main`), `broker.remote-hub.ts` (`#506`), `docs/guides/mcp-oauth-reconnect-guide.md` (`#508`) | `GET/POST/DELETE /api/peers/:id/tokens`, `GET /api/mcp/oauth/sessions`, `POST /api/mcp/oauth/families/:id/revoke`, `deletePeerCascade` | 통합 4단계 상태 카드(`연결 승인됨` / `다음 확인 예정` / `왕복 검증됨` / `실패`), 비기술 오류 요약 + 1개 복구 액션 매퍼, 접이식 `진단 상세` |
| **레거시 호환 (`Advanced`)** | `broker.remote-hub.ts:24105` `createCloudBootstrap` / `serveCloudBootstrapScript`, `web/dashboard/js/17-inspector-snippets.js`, `20-onboarding-guide.js` | `POST /api/peers/:id/cloud-bootstrap`, `/bootstrap/:code`, `openRegisterModal` | **무수정 보존** (접이식 `고급 설정 / Advanced` 아래 유지, 신규 프런트도어 기본 흐름과 분리) |

---

## 4. Security & Lifecycle Boundaries

### 4.1 POST-Only 페어링 클레임 vs GET/HEAD 미리보기 안전성

- **신규 프런트도어 불변식 (`broker/pairing_bootstrap.ts`, `broker.remote-hub.ts:28461-28493`)**:
  - `GET /pairing/:code` 및 `HEAD /pairing/:code`는 **엄격한 읽기 전용**이다(`previewPairing`). 응답에 `get_consumes_code: false`와 `claim_method: "POST"`, `claim_url: "<origin>/api/pairing/claim"`만 반환하고, 코드를 소비하거나 토큰을 발급하지 않는다.
  - 메신저(Slack, KakaoTalk, Telegram 등), 이메일 클라이언트, 브라우저 프리페처가 링크 미리보기를 생성해도 페어링 코드가 조기 소진되지 않는다.
  - 실제 교환은 **`POST /api/pairing/claim`** JSON body(`{ "code": "ohb_pair_..." }`)로만 수행된다. URL query string에 `code` 또는 `pairing_code`가 있으면 즉시 `400 code_must_be_in_body`로 거부한다.
  - 모든 페어링 응답에는 `Cache-Control: no-store`, `Referrer-Policy: no-referrer`, `X-Robots-Tag: noindex, nofollow`를 강제하고, 서버 로그에서는 `/pairing/ohb_pair_...` 및 `/bootstrap/...` 경로를 `[redacted]`로 마스킹한다(`broker.remote-hub.ts:30460-30461`).
  - IP별 클레임 속도 제한(`CLAIM_RATE_MAX_PER_IP = 30 / 60s`, `429 rate_limited`)과 SQLite `db.transaction(...).immediate()` 조건부 `UPDATE ... WHERE claimed_at IS NULL AND revoked_at IS NULL`으로 동시 중복 클레임 레이스를 차단한다.
- **레거시 `/bootstrap/:code` 경계**: `broker.remote-hub.ts:24243`의 기존 `serveCloudBootstrapScript`는 GET 호출 시 즉시 1회 소모하는 레거시 호환 경로다. **신규 `'봇 추가'` 프런트도어는 `/bootstrap/:code`를 절대 기본 링크로 발급하지 않으며**, 기존 `Advanced` 수동 클라우드 부트스트랩 호환 용도로만 격리 유지한다.

### 4.2 `chmod 600` 로컬 파일 vs 프로덕션 Vault 경계

`docs/security-hardening.md` 및 PR `#502` (`docs/architecture/workspace-hub-control-plane-spec.md`)의 보안 경계를 `'봇 추가'` UX 및 안내 문구에 명확히 구분한다.

| 배포 모드 / 클라이언트 | 허용되는 자격증명 저장 방식 | 금지 사항 및 경계 |
| :--- | :--- | :--- |
| **셀프호스팅 로컬/서버 에이전트 브리지** | 소유자 전용 디렉터리(`chmod 700 ~/.peers-bridge`) 내부의 `chmod 600 ~/.peers-bridge/hub.env` 또는 `client.env`에 **피어 전용 `ohb_pt_*` 토큰** 저장 (`--env-file` 전달) | `curl` argv·URL query·채팅 로그에 토큰 노출 금지. 가능하면 마스터 `HUB_TOKEN` 대신 피어 토큰 발급. `0600` 파일은 단일 호스트 OS 권한 모델이며, 프로덕션 멀티테넌트 시크릿 볼트와 동등하지 않음을 명시. |
| **원격 앱 승인 클라이언트 (`Claude 앱`, Business/Enterprise/Edu Dot 등 · 셀프호스팅·관리형 공용)** | 클라이언트 플랫폼의 자체 OAuth 토큰 저장소 (Access 1h + Rotating Refresh + `family_expires_at` 90d, `aud = <canonical_origin>/mcp` 한정). **Business/Enterprise/Edu Dot**은 Gate-0A(`Peers Gate0A Test`)에서 워크스페이스 관리자/소유자 커스텀 MCP 설정 기반 OAuth 2.1 인터랙티브 + 예약 깨우기 실측 완료. | `/mcp` OAuth 토큰은 `/api/*`나 승인 API에 절대 통용 불가. 승인 시 원시 `HUB_TOKEN` 입력창 미노출. 커스텀 MCP 미지원 일반 ChatGPT/Dot 요금제는 표준 경로 노출 금지(`미지원` 배지). |
| **클라우드 에이전트 (검증된 서러게이트/커넥터 저장소 지원)** | 플랫폼 내장 보안 커넥터/시크릿 저장소(surrogate injection) | 워크스페이스 내 평문 리터럴 토큰 파일 생성 금지. **`#499` Phase 0-B (HTTPS Pairing + Poll)**는 10분 주기 합성(synthetic) 실행 가능성만 검증되었으며 **프로덕션 Vault 자격증명 저장이 미해결**이므로, 모든 ChatGPT/Dot 요금제의 범용 1회 붙여넣기 프로덕션 온보딩으로 노출 금지(`실험·미확인` 또는 `미지원` 배지로 게이팅). |
| **관리형 SaaS (`openhubbot.com`, G5-Proto/Commercial)** | 워크스페이스별 KMS 봉인 `CLAUDE_PEERS_VAULT_MASTER_KEY` + Signed Edge Assertion + SSO `/oauth/authorize` | **로컬 평문 `.vault.key` 파일 폴백 전면 차단(fail-closed, `broker/vault.ts` SaaS delta)**. 사용자 브라우저 `localStorage`/`sessionStorage`에 원시 피어 토큰 저장 금지(PR-4e 메모리 `Map` 계약 준수). |

### 4.3 철회 · 재연결 · 토큰 수명 상한 · 레거시 OAuth 마이그레이션 UX

1. **피어 삭제 시 일괄 철회 (Zero Zombie Resurrection)**:
   - `deletePeerCascade` (`broker.remote-hub.ts:20798-20799` + PR `#506`)는 동일 흐름에서 `peerTokens.revokeAllForPeer(target)`, `pairingBootstrap.revokeAllForPeer(target)`, `mcpOAuth.revokeAllForPeer(target)`를 모두 호출한다.
   - 이후 삭제된 피어의 토큰이나 OAuth access/refresh 토큰으로 요청하면 `handleMcpRequest` 및 `/api/*`가 즉시 **`401`**을 반환하며, 삭제된 피어를 자동 재등록하거나 부활시키지 않는다.
   - 피어 토큰 응답 계약에 `stop_on_401: true`를 유지하여 철회된 폴링 클라이언트가 무한 재시도 루프를 중단하도록 강제한다.
2. **안전한 재연결 가드 (`ACTIVE_PEER_RECLAIM_GUARD_MS`)**:
   - 미사용 코드/토큰(`last_used_at IS NULL`)은 재발급 시 자동 정리한다(`revokeUnusedByLabel`).
   - 최근 15분 이내 활동한 살아 있는 피어에 새 페어링을 발급할 때는 명시적 `reconnect: true` 확인을 UI에서 요구하여 의도치 않은 세션 탈취·끊김을 방지한다.
3. **OAuth Family 절대 만료 상한 (`family_expires_at`)**:
   - PR `#506`에서 도입된 `FAMILY_MAX_TTL_MS`(기본 90일)에 따라 리프레시 회전은 무한 연장되지 않는다.
   - 만료 임박(예: 7일 이내) 또는 만료 후에는 봇 상태 카드에 `재승인 필요` 배지와 1-클릭 **[ 앱 연결 다시 승인 ]** 버튼을 노출한다.
4. **PR `#506` 레거시 OAuth 행 마이그레이션 UX (`docs/guides/mcp-oauth-reconnect-guide.md`)**:
   - PR `#506` 이전 발급되어 `peer_id IS NULL`인 레거시 OAuth 행은 업그레이드 시 fail-closed 철회된다(별칭 기반 backfill 금지).
   - 해당 봇이 `401 invalid_token`을 반환하면 대시보드/모바일은 쉬운 안내(`보안 업그레이드로 앱 연결을 한 번 다시 승인해야 합니다`)를 표시하고, 기존 `ohb_sse` 세션으로 1-클릭 재승인 시 **동일한 기존 `peer_id`에 재바인딩**되어 대화방·이력·일정이 100% 보존됨을 안내한다.
   - 비-OAuth 자격증명(정적 `HUB_TOKEN`, `ohb_pt_*` 피어 토큰, `pairing_bootstrap_codes`, `ohb_sse` 쿠키)은 영향 0건이다.

### 4.4 교차 어댑터 Idempotency (`409 Conflict`), Quiet-on-Empty, 정직한 확인 대기 표기

- **단일 Inbox / ACK / Idempotency 계약 (PR `#508` + `#499`)**:
  - `broker/pairing_bootstrap.ts`의 `executeIdempotentSendOrReply`, `ackOwnedMessages`, `recordAdapterPoll`, `recordAdapterResponse`가 `/api/pairing/poll`, `/api/pairing/respond`, `/mcp`(`check_inbox`, `ack_inbox`, `send_message`, `reply_message`)를 하나의 SQLite 트랜잭션 계약으로 묶는다.
  - `(hub_id, peer_id, idempotency_key)`에 대해 `computeCanonicalRequestFingerprint`로 정규 SHA-256 지문을 저장한다.
    - 동일 키 + 동일 페이로드 재전송 -> 기존 `message_id`와 함께 `duplicate: true` 반환(중복 행·중복 알림 0건).
    - 동일 키 + **다른 페이로드** 재전송 -> **`409 idempotency_key_conflict`**(또는 레거시 `request_fingerprint IS NULL` 불확실 행에 대해 **`409 idempotency_key_fingerprint_unknown`**)로 fail-closed 거부한다.
  - `ack_inbox` / `ack_message_ids`는 `filterOwnedUndeliveredIds`로 호출 피어 소유 메시지만 선별 처리하며 타 피어 ID는 `skipped_ids`로 무시한다(IDOR 0건).
- **Quiet-on-Empty 및 정직한 '다음 확인 예정 대기시간' (`expected_next_checkin_wait`) 계약**:
  - `POST /api/pairing/poll`은 미확인 메시지가 없을 때 `{ ok: true, idle: true, messages: [] }`를 반환하고 기본 `mark_delivered: false`(peek-first)로 동작해 크래시 시 메시지 유실을 막는다.
  - **Gate-0A(Business/Enterprise/Edu Dot의 실제 OAuth 2.1 Custom MCP 인터랙티브 + 예약 깨우기, `Peers Gate0A Test`, 관리자/소유자 커스텀 MCP 설정 필요)**와 **`#499` Phase 0-B(HTTPS Pairing + Poll 10분 주기 합성 가능성 검증 · 프로덕션 Vault 저장 미해결 · 모든 ChatGPT/Dot 요금제 범용 1회 붙여넣기 온보딩 미검증)**의 능력·검증 수준 차이를 UI에서 숨기지 않는다.
  - 예약형 봇의 주기 기반 수치는 오직 **규칙적 폴링이 정상 동작한다는 가정 하의 '다음 확인 예정 대기시간' (`expected_next_checkin_wait`)**으로만 표기한다. 실제 응답 생성 시간, 플랫폼 속도 제한/장애, 스케줄러 깨우기 지터(wake jitter)는 별도임을 명시하고, 응답 시간 SLA나 보장 문구를 전면 금지한다.
  - 실측 텔레메트리(`last_poll_at` 간격)나 선언된 확인 주기(`checkin_every_minutes`)가 아직 없는 경우, UI는 반드시 **`미측정 (Unmeasured)`**으로 표시한다(가짜 평균·최대 응답 시간 생성 금지).
  - 기존 `broker/pairing_bootstrap.ts`의 `expected_reply_latency_sec` 필드는 기존 호출자 하위 호환용으로만 유지하며, 신규 `GET /api/peers/:id/onboarding-status`와 프런트도어 UI는 반드시 `expected_next_checkin_wait` 의미 체계(및 `unmeasured: true` 플래그)로 소비한다.

---

## 5. UI Wireframe & State Machine (UI Gate + Architecture Gate Compliance)

### 5.1 프런트도어 상태 머신 (Client-Agnostic 4-State Post-Auth Machine)

```text
                       +------------+
                       |    IDLE    |
                       +-----+------+
                             | click "봇 추가"
                             v
                   +-------------------+
                   |  PRESET_SELECT    |----[접힘: 고급 설정 / Advanced]---> (Legacy Modal / Host CLI / Manual Token)
                   +---------+---------+
                             | pick bot/app + alias
                             | (capability-based adapter decision; NO CLI-first bias)
              +--------------+--------------+
              | Path A (1회용 연결 링크)      | Path B (앱 원클릭 승인)
              v                             v
    +-------------------+         +--------------------+
    |  PAIRING_ISSUED   |         |   OAUTH_PENDING    |
    | (30분 유효 링크)    |         | (세션/SSO 1-클릭)   |
    +---------+---------+         +---------+----------+
              | POST /api/pairing/claim     | /oauth/token bound peer_id
              +--------------+--------------+
                             v
           +-----------------------------------+
           | [1] AUTHORIZED (연결 승인됨)       |  immutable peer_id bound
           +--------+--------+--------+--------+
                    |        |        |
     즉시형          |        |        | 초저빈도 (> CHALLENGE_MAX_TTL_MS, 30분 초과)
  (cli_sse / live)  |        |        +-----------------------------------------+
                    |        | 예약형 (<= 30분, ttl = cadence + headroom <= 30m) |
                    v        v                                                  v
     +-------------------+  +---------------------------------------+  +----------------------------------+
     | IMMEDIATE_CHECK   |  | [2] AWAITING_CHECKIN (다음 확인 예정)  |  | VERIFICATION_PENDING_SLOW_CADENCE|
     | (짧은 UI 스피너,   |  |  * next_expected_at 표시              |  |  (사용자 수동 확인 또는 검증 대기) |
     |  서버 챌린지 5분)  |  |  * [닫고 백그라운드에서 기다리기]       |  |  * 거짓 검증 완료 금지            |
     +----+---------+----+  |  * 닫기/재진입 시 동일 challenge_id 유지|  |  * 반복 타임아웃 루프 금지        |
          |         |       +----+-----------------------+----------+  |  * [지금 확인 요청] (재페어링 0)  |
          |         |            |                       |             +----------------+-----------------+
          |         |  verified_correlation=true         | expires_at 초과 /            | [지금 확인 요청] ->
          |         |  (exact room_id+reply_to_id+nonce) | 401/403/410/mismatch         | 수동 폴링 + 정확 상관 왕복
          v         |            v                       v                              | (기존 승인·peer_id 유지)
    +---------------+------------+-----------------------+------------------------------+
    |               |            |                       |
    |    +----------+------------+------+         +------+------------------------------+
    |    | [3] VERIFIED (왕복 검증됨)    |         | [4] FAILED (실패)                   |
    |    |  * last_verified_at 기록      |         |  * 쉬운 한국어 원인 1개              |
    |    |  * [대화방 열기]              |         |  * 단일 다음 조치 1개                |
    |    +------------------------------+         |  * [접힘: 진단 상세]                |
    |                                             +------+------------------------------+
    +----------------------------------------------------+ click 1 action (재발급 / 재승인 / 다시 확인)
```

- **SSE 포커스 보호, 재진입 상태 보존 & 초저빈도 수동 확인 불변식**:
  - 백그라운드 `/events` 스냅샷 틱이 도착해도 열린 `'봇 추가'` 모달/시트 내부의 입력 필드 포커스, 현재 단계, 1회성 연결 링크 카드가 리렌더로 파괴되지 않도록 `renderSig` 분리 및 모달 활성 시 배경 갱신 defer 규칙을 적용한다.
  - `AWAITING_CHECKIN` 상태에서 사용자가 **`닫고 백그라운드에서 기다리기`**를 눌러 모달을 닫아도 서버의 보류 챌린지는 유지되며, 다시 모달을 열면 `GET /api/peers/:id/onboarding-status`가 기존 `challenge_id`와 `next_expected_at`을 그대로 복원한다(중복 챌린지 발행 0건).
  - `VERIFICATION_PENDING_SLOW_CADENCE` 상태(`>30분` 주기, 예: 60분)에서 사용자가 **`[지금 확인 요청]`**을 트리거하면, **기존 승인과 불변 `peer_id`를 그대로 보존**한 채 수동 폴링 + 정확 상관 왕복(`exact room_id + reply_to_id + nonce`)을 완료하여 **`VERIFIED` (`왕복 검증됨`)**로 전이한다(**재페어링 0건, 중복 `peers`/연결 행 생성 0건, 신규 토큰·OAuth 자격증명 발급 0건**).

### 5.2 ASCII 와이어프레임 (Desktop Web Modal & Mobile Bottom Sheet)

> **와이어프레임 카피 규칙**: 기본 사용자 화면(Step 1~5)에는 `MCP`, `SSE`, `HTTP`, `OAuth 2.1`, `PKCE`, `cli_sse`, `http_poll` 같은 원시 전송/프로토콜 용어와 em dash(`—`)를 사용하지 않는다. 모든 기술 식별자는 접이식 `고급 설정 (Advanced)` 또는 `진단 상세` 안에만 표시한다.

#### Desktop Web Modal (`#registerDialog` 진화형, 단일 `--teal` 강조색)

```text
+----------------------------------------------------------------------+
|  봇 추가                                                        [ x ] |
|  복잡한 설정 없이 AI 봇을 허브에 연결하고 첫 응답까지 확인합니다.       |
+----------------------------------------------------------------------+
|  [1. 봇 선택]   [2. 연결 승인]   [3. 연결 확인]                       |
|                                                                      |
|  어떤 봇이나 앱을 연결할까요? (1-클릭 선택, 드롭다운 미사용)            |
|  +---------------------------+  +---------------------------+        |
|  | [*] Claude 앱 연결        |  | [ ] ChatGPT / Dot         |        |
|  |     앱 안에서 원클릭 승인  |  |     기업·교육 관리자 승인  |        |
|  +---------------------------+  +---------------------------+        |
|  +---------------------------+  +---------------------------+        |
|  | [ ] 클라우드 · 웹 에이전트 |  | [ ] 내 컴퓨터 · 서버 봇   |        |
|  |     지원 저장소 링크 전달  |  |     내 기기 에이전트 연결  |        |
|  +---------------------------+  +---------------------------+        |
|  +----------------------------------------------------------+        |
|  | [ ] 잘 모르겠음 (자동 안내: 지원 환경에 맞춰 단계 선택)   |        |
|  +----------------------------------------------------------+        |
|  * 일반 ChatGPT [미지원] · 미검증 링크 연결 [실험·미확인]            |
|                                                                      |
|  봇 이름                                                             |
|  [ 예: 리서치봇                                         ]            |
|                                                                      |
|  > 고급 설정 (Advanced: 수동 등록 · 연결 방식 직접 지정 · 토큰) [접힘] |
+----------------------------------------------------------------------+
|                                        [ 취소 ]   [ 다음: 연결 준비 ] |
+----------------------------------------------------------------------+

--- Step 2/4 (예약형 봇 · 4단계 중 [2] 다음 확인 예정 상태) ---
+----------------------------------------------------------------------+
|  봇 추가 · 리서치봇                                             [ x ] |
+----------------------------------------------------------------------+
|  [v 1. 봇 선택]  [v 2. 연결 승인]  [* 3. 연결 확인]                   |
|                                                                      |
|  1회용 연결 링크 (30분 유효 · 미리보기 안전)                          |
|  +----------------------------------------------+  +--------------+  |
|  | https://hub.example/pairing/ohb_pair_9xK2... |  |  링크 복사   |  |
|  +----------------------------------------------+  +--------------+  |
|                                                                      |
|  연결 진행 상태                                                      |
|  [v] 1. 연결 승인됨 (리서치봇 등록 완료)                              |
|  [*] 2. 다음 확인 예정 (예상 시각 14:30 · 10분 주기 설정 기준)        |
|  [ ] 3. 왕복 검증됨 (첫 답장 확인 후 자동 완료)                       |
|                                                                      |
|  참고: 표시된 대기 시간은 규칙적인 확인이 정상 동작할 때의            |
|  '다음 확인 예정 대기시간'이며, 실제 답변 생성 시간·외부 서비스       |
|  지연이나 장애는 별도입니다. 실측 전에는 '미측정'으로 표시됩니다.      |
|                                                                      |
|  > 진단 상세 (고급: 어댑터 · 챌린지 ID · 최근 확인 시각) [접힘]        |
+----------------------------------------------------------------------+
|  [ 지금 다시 확인 ]              [ 닫고 백그라운드에서 기다리기 ]      |
+----------------------------------------------------------------------+

--- Step 4b (확인 주기 30분 초과 초저빈도 봇: 수동 확인 / 검증 대기) ---
+----------------------------------------------------------------------+
|  [i] 연결 승인됨 · 검증 대기 (긴 확인 주기 봇)                        |
|  리서치봇의 확인 주기(60분)가 자동 대기 한도(30분)보다 깁니다.        |
|  오류가 아니며, 다음 실행 때 답장이 오면 자동으로 '왕복 검증됨'으로    |
|  바뀝니다. 기존 연결을 다시 맺지 않고 지금 바로 확인할 수 있습니다.    |
|                                                                      |
|  [지금 확인 요청]                [ 닫고 백그라운드에서 기다리기 ]      |
+----------------------------------------------------------------------+

--- Step 5 (종단 상태: [4] 실패 예시) ---
+----------------------------------------------------------------------+
|  [!] 연결 실패 · 연결 링크가 만료되었습니다                           |
|  발급된 1회용 연결 링크의 유효 시간(30분)이 지났습니다.               |
|                                                                      |
|  [ 새 연결 링크 만들기 ]   (단일 주 조치 · --teal 강조)               |
|  > 진단 상세 (코드: pairing_expired_or_used) [접힘]                   |
+----------------------------------------------------------------------+
```

#### Mobile Bottom Sheet (`apps/mobile`, Flutter Material 3, 동일 HTTP+SSE 계약)

```text
+--------------------------------------+
|              ========                |
|  봇 추가                        [x]  |
|  단계 1/3 · 연결할 봇 선택           |
+--------------------------------------+
|  [ Claude 앱 연결             > ]    |
|  [ ChatGPT / Dot (기업·교육)  > ]    |
|  [ 클라우드 · 웹 에이전트      > ]    |
|  [ 내 컴퓨터 · 서버 에이전트   > ]    |
|  [ 잘 모르겠음 (자동 안내)     > ]    |
|  * 개인 ChatGPT [미지원]             |
|    미검증 링크 연결 [실험·미확인]     |
+--------------------------------------+
|  봇 이름                             |
|  [ 예: 리서치봇                ]     |
|                                      |
|  > 고급 설정 (수동 / 직접 지정)      |
+--------------------------------------+
|  [======== 다음: 연결 준비 ========] |  <-- 단일 --teal 버튼
+--------------------------------------+
```

모바일 바텀시트 역시 `다음 확인 예정` 상태에서 **`[ 닫고 백그라운드에서 기다리기 ]`** 버튼을 제공하며, 시트를 닫았다가 다시 열어도 동일한 보류 `challenge_id` 상태를 그대로 이어받는다.

### 5.3 UI Gate (`docs/gates/ui-gate.md`) 체크리스트 대조

| UI Gate 항목 | PR-C 준수 설계 |
| :--- | :--- |
| **단일 브랜드 강조색 `--teal`** | 주 버튼(`다음`, `링크 복사`, `새 연결 링크 만들기`, `닫고 백그라운드에서 기다리기`), 활성 단계 배지, 선택 카드 테두리는 `--teal` (`#2dd4bf` dark / `#0f766e` light)만 사용. 레거시 파랑(`#245fc2`, `#91b6ff`) 금지. 최종 `대화방 열기` 버튼이 `.chat-launch`를 재사용할 때만 승인된 노랑 예외 적용. |
| **비기술 기본 카피 & 정직한 지연 표기** | 기본 Step 1~5 및 와이어프레임 라벨/버튼/힌트에서 `MCP`/`SSE`/`HTTP`/`OAuth 2.1`/`PKCE`/`cli_sse`/`http_poll` 약어 제거(접이식 `고급 설정`·`진단 상세` 전용). 응답 시간 보장 문구 금지(`expected_next_checkin_wait` / `미측정 (Unmeasured)`만 표기). |
| **불필요 `<select>` 지양** | 기존 `#registerKind` `<select>` 대신 1-클릭 프리셋 카드 그리드 사용(레거시 `Advanced` 내부 호환 경로만 유지). |
| **SSE 포커스 보호 & 재진입 보존** | 모달/시트 내부 DOM은 독립 `renderSig`로 관리하며, SSE 스냅샷 틱이 활성 입력·버튼 포커스나 복사 직전 1회성 링크 표시를 덮어쓰지 않도록 interaction defer 적용. 모달 닫기/재진입 시 동일 `challenge_id` 복원. |
| **WCAG AA 대비 (`>= 4.5:1`)** | 다크·라이트 양쪽 테마에서 4단계 상태 배지(`연결 승인됨`, `다음 확인 예정`, `왕복 검증됨`, `실패`), 안내 텍스트, 버튼 대비 `>= 4.5:1` 검증. |
| **보안·위생·전환 속도** | `innerHTML` 0건(`el()`/`textContent` 전용), `eval(` 0건, `state.peers` 직접 참조 0건, UI 문구 내 em dash(`—`) 0건, 트랜지션 `<= 150ms`. |
| **모듈 크기 `< 2,500`줄 + 빌드 패리티** | 기존 `20-onboarding-guide.js`(2,032줄), `17-inspector-snippets.js`(1,730줄)에 누적 추가하지 않고 신규 분리 모듈(`web/dashboard/js/18b-unified-add-bot.js`)로 작성(2,500줄 캡 안전 준수). 빌드 후 `bun scripts/build_dashboard.mjs --check` AND `node scripts/build_dashboard.mjs --check` 모두 통과 필수. |
| **시각 검증 (`ibelick/skills`)** | 구현 시 `ui-skills-root` -> `baseline-ui` + `fixing-accessibility` 적용 및 다크/라이트 렌더링 또는 DOM/스타일 회귀 테스트로 검증. |

### 5.4 Architecture Gate (`docs/gates/architecture-gate.md`) 체크리스트 대조

| Architecture Gate 항목 | PR-C 준수 설계 |
| :--- | :--- |
| **2단계 도메인 SSOT 준수** | `'봇 추가'`는 `peers`·`peer_adapter_state`·`pairing_*`·`mcp_oauth_*` 인증/연결 레이어만 다루며, 신규 업무/일정/방 도메인 객체를 추가하지 않는다. 검증 챌린지는 `direct:<peer_id>`만 사용한다(`task:N` 유령 방 생성 0건). |
| **클라이언트 중립 HTTP+SSE 경계** | 모든 페어링 발급·클레임·주기 인식 챌린지·4단계 상태 집계(`GET /api/peers/:id/onboarding-status`)와 오류 코드가 브로커 HTTP+SSE API에 존재한다. 웹과 모바일(Flutter)은 동일 API를 호출하며 비즈니스 규칙을 중복 구현하지 않는다. |
| **멀티테넌트 `hub_id` 준비** | `pairing_bootstrap_codes`, `peer_adapter_state`, `pairing_respond_idempotency`, `pairing_verification_challenges`, `peer_api_tokens`, `mcp_oauth_*` 전 테이블이 `hub_id` 스코프를 이미 보유하며, 신규 상태 조회·활성 챌린지 재사용 쿼리도 예외 없이 `hub_id = ?`를 조건에 포함한다. |
| **무거운 로컬 작업의 Hub Core 분리** | 로컬 CLI 실행, 환경 파일 작성, 프로세스 감시는 사용자가 명시적으로 로컬/서버 에이전트를 선택한 기기에서만 수행하며 중앙 Hub Core에 로컬 셸 의존성을 넣지 않는다. |
| **Living Operator Manual 동기화 트리거** | PR-C 구현 중 Go `peers` CLI 플래그/모드(예: `peers connect --pairing-code`), 환경변수 탐색 순서, 또는 HubBot 운영자 도구를 변경하는 경우 **반드시 같은 PR에서 `services/hubbot-rust/crates/hubbot-rig/src/operator_manual.rs`를 함께 갱신**하고 CI parity 검증을 통과시킨다. (HTTP/UI-only 범위면 무변경 확인 명시.) |
| **단일 트랜잭션 원자성** | 페어링 클레임, 활성 챌린지 재사용/신규 발급, 챌린지 검증 소비 + `last_verified_at` 갱신, `deletePeerCascade` 철회는 모두 단일 SQLite immediate 트랜잭션 및 배치 조인으로 처리한다. |

---

## 6. PR-C Implementation Breakdown & Acceptance Test Matrix

### 6.1 Concrete File Touch List (구현 PR-C 예상 변경 범위)

| 레이어 | 파일 경로 | 변경 목적 (최소 델타) |
| :--- | :--- | :--- |
| **Broker Core** | `broker/pairing_bootstrap.ts` | 능력 기반 어댑터 추천 순수 함수(`recommendAdapter`, CLI-first 편향 금지), `CHALLENGE_MAX_TTL_MS`(30분) 기반 주기 인식 검증 창 산출(`resolveChallengeWindow`, `>30분` -> `verification_pending_slow_cadence`), 보류 챌린지 재진입 재사용(`findActivePendingChallenge`), 4단계 온보딩 상태 집계(`getOnboardingStatus`, `expected_next_checkin_wait` / `unmeasured`), `cli_sse`/`mcp_oauth` 공용 챌린지 완료 훅(`verifyChallengeReply`) |
| **Broker Core** | `broker.remote-hub.ts` | `GET /api/peers/:id/onboarding-status` 라우트(운영자 전용, `hub_id` 스코프), `/send-message`·`/events`·`/heartbeat`에서 `cli_sse` 어댑터 상태·챌린지 훅 배선 |
| **Web Dashboard** | `web/dashboard/js/18-bot-add-presets.js` | 비기술 봇/앱 프리셋(`Claude 앱 연결`, `ChatGPT / Dot (Business · Enterprise · Edu)`, 검증된 `클라우드 · 웹 에이전트`, `내 컴퓨터 · 서버 에이전트`, `자동 안내`) 및 환경/능력·검증 게이팅 배지(`미지원` / `실험·미확인`) 메타데이터 추가 |
| **Web Dashboard** | `web/dashboard/js/18b-unified-add-bot.js` *(신규)* | 4단계 승인 후 상태 머신(`연결 승인됨` · `다음 확인 예정` · `왕복 검증됨` · `실패` + `verification_pending_slow_cadence`), `닫고 백그라운드에서 기다리기` 및 재진입 `challenge_id` 복원, 정직한 `expected_next_checkin_wait`/`미측정` 표기, 접이식 `진단 상세`, 비기술 실패+1액션 매퍼 (`< 800`줄 유지) |
| **Web Dashboard** | `web/dashboard/styles/38b-unified-add-bot.css` *(신규)* | `--teal` 단일 강조색, 1-클릭 프리셋 카드, 4단계 배지, 다크/라이트 WCAG AA 대비, `<= 150ms` 전환 |
| **Web Dashboard** | `web/dashboard/markup/10-dialogs-core.html`, `web/dashboard/index.template.html` | `#registerDialog`에 통합 프런트도어 컨테이너 + 접이식 `Advanced` 슬롯 추가, 신규 JS/CSS 번들 등록 후 `dashboard.html` 재빌드 |
| **Flutter Mobile** | `apps/mobile/lib/services/hub_api_client.dart`, `apps/mobile/lib/screens/hubs_tab/get_started_onboarding_sheet.dart`, `apps/mobile/lib/screens/peers_tab/peers_host_daemon_and_connect.dart` | 동일 HTTP+SSE API(`POST /api/peers/:id/pairing`, `POST /api/pairing/challenge`, `GET /api/peers/:id/onboarding-status`) 연동, 비기술 프리셋·4단계 상태·`닫고 백그라운드에서 기다리기` 재진입 복원 패리티 |
| **Manual (조건부)** | `services/hubbot-rust/crates/hubbot-rig/src/operator_manual.rs` | Go `peers` CLI에 페어링 클레임 플래그를 추가하는 경우 같은 PR에서 동기화 |
| **Tests** | `tests/test_g2_pr_c_unified_add_bot.py`, `apps/mobile/test/unified_add_bot_test.dart` *(신규)* | 아래 6.2 Acceptance Test Matrix 전 항목 자동 검증 (clock-controlled 10분 폴링 테스트 포함) |

### 6.2 Acceptance Test Matrix (Synthetic E2E + Negative Security + G2 Exit Gate)

상용 전환 실행계획(`#504`)의 **G2 6종 필수 검증 매트릭스**와 PR-C 보안·UX·주기 경계를 1:1 매핑한 인수 테스트 기준이다. 모든 테스트는 격리된 임시 SQLite DB와 합성 피어만 사용한다(운영 A1 무영향).

| ID | 카테고리 | 테스트 시나리오 | 기대 결과 (Pass Criteria) | 매핑 게이트 |
| :--- | :--- | :--- | :--- | :--- |
| **T1** | Security (Preview Safety) | 봇 페어링 발급 후 크롤러/프리뷰어가 `GET /pairing/<code>`와 `HEAD /pairing/<code>`를 5회 연속 호출 | 모두 `200`, `get_consumes_code: false`, `Cache-Control: no-store`; DB `claimed_at IS NULL` 유지; 이어지는 정상 `POST /api/pairing/claim` 성공(`200`) | G2 Edge & Reconnect |
| **T2** | Security (Query Rejection) | `POST /api/pairing/claim?code=ohb_pair_...`로 URL query에 코드를 실어 전송 | 즉시 `400 code_must_be_in_body`; 코드 미소비 | G2 Edge & Reconnect |
| **T3** | Security (Single-Use & TTL) | 이미 클레임된 코드 재사용, 만료(`expires_at <= now`) 코드 클레임, 운영자가 철회한 코드 클레임 | 모두 `410 pairing_expired_or_used`, 신규 토큰 발급 0건 | G2 Edge & Reconnect |
| **T4** | Security (Auth Boundary) | 비인증 요청 또는 피어 토큰(`ohb_pt_*`)으로 `POST /api/peers/:id/pairing`, `POST /api/pairing/challenge`, `GET /api/peers/:id/onboarding-status`, `GET /api/mcp/oauth/sessions` 호출 | 비인증 `401`, 피어 토큰 `403`(운영자 전용 경계 엄수) | G2 Edge & Reconnect |
| **T5** | Security (Cross-Room Spoof) | 챌린지 발급(`direct:botA`, `message_id=M1`, `nonce=N1`) 후 (a) 다른 방 `grp:other`로 응답, (b) 잘못된 `reply_to_id`로 응답, (c) 타 피어 `botB`가 대신 응답, (d) 오답 nonce 응답 | 교차 방/타 피어 `403 foreign_room_or_message_forbidden`; 오답 nonce/미폴링 응답은 `verified_correlation: false`, `last_verified_at IS NULL` 유지 | G2 Mixed-Room / Verification |
| **T6** | Security (Revoke & No Zombie) | 활성 `cli_sse`, `http_poll`, `mcp_oauth` 피어에 `deletePeerCascade` 실행 후 각 기존 토큰/OAuth로 `/api/pairing/poll`, `/mcp`, `/oauth/token` 재호출 | 모든 경로 즉시 `401` (또는 refresh `invalid_grant`), `stop_on_401` 유도, DB `peers` 테이블 좀비 부활 **0건** | G2 Delete-Peer Revocation |
| **T7** | Security (Rename & OAuth Ceiling) | 피어 `alias` 변경 후 기존 `mcp_oauth` 및 `http_poll` 세션 왕복 + `>1h` access 만료 후 refresh rotation + 이전 refresh 재사용 + `family_expires_at` 초과 | rename 후에도 동일 불변 `peer_id`로 정상 왕복(alias-drift 0); 이전 refresh 재사용 시 family 전체 철회; `family_expires_at` 초과 시 거부 | G2 `>1h` Refresh + Rename |
| **T8** | Contract (Cross-Adapter 409) | 동일 `(peer_id, idempotency_key)`로 (a) 동일 페이로드 재전송(`/api/pairing/respond` 및 `/mcp` `reply_message`), (b) 본문/수신자 변경 재전송 | (a) `duplicate: true` + 원본 `message_id`(중복 행·알림 0건), (b) **`409 idempotency_key_conflict`** (신규 행 0건); 혼합 방 부분 실패 재시도 시 `ack_inbox` IDOR 0건 | G2 Mixed-Room Partial Failure |
| **T9** | E2E (All Adapters + Clock-Controlled Scheduled Verify + Slow Cadence Manual Check-In + Modal Re-entry) | (a) 합성 E2E: `cli_sse` / `mcp_oauth` / `http_poll` 각 1대씩 `'봇 추가'` -> 승인 -> `challenge` -> 수신 -> 정확 상관 답장. (b) **시계 제어(clock-controlled / time-warped) 10분 주기 `http_poll` 테스트**: 챌린지 발행 후 가상 시계를 과거 고정 120초 한도를 넘는 시점(예: +6분~+10분)으로 전진시킨 뒤 첫 폴링과 답장 수행. (c) **30분 초과 초저빈도 봇(`checkin_every_minutes=60` > `CHALLENGE_MAX_TTL_MS`) 대기 + `[지금 확인 요청]` 수동 검증 테스트**: 먼저 `verification_pending_slow_cadence` 유지 상태를 검증한 뒤, **`[지금 확인 요청]`**을 트리거해 수동 폴링 + 정확 상관 왕복(`exact room_id + reply_to_id + nonce`)을 끝까지 수행. (d) **`다음 확인 예정` (`awaiting_checkin`) 중 모달 닫기(`닫고 백그라운드에서 기다리기`) 및 재진입 테스트**. (e) **능력 기반 라우팅 및 검증 경로 게이팅 확인**: 호스팅 클라우드 앱 선택 시 로컬 CLI 탐색/제안 없음 확인 + 미지원·미검증 경로(예: 일반 ChatGPT/Dot 단순 링크 붙여넣기)의 `미지원` / `실험·미확인` 배지 게이팅 확인. | (a) 전 어댑터 `verified_correlation: true`, `last_verified_at`·`last_response_at` 동시 갱신, UI `왕복 검증됨` 도달. (b) 10분 `http_poll` 봇이 **120초를 지난 뒤에도 조기 만료되지 않고** `CHALLENGE_MAX_TTL_MS`(30분, `1,800,000 ms`) 창 안에서 경량 왕복 검증을 깔끔하게 통과. (c) 초기에는 `verification_pending_slow_cadence`에 머무르며 **거짓 `왕복 검증됨` 처리 0건**(`last_verified_at IS NULL`) 및 **반복 타임아웃 실패 루프 0건**; 이어 **`[지금 확인 요청]`** 실행 시 수동 폴링 + 정확 상관 왕복을 거쳐 **`왕복 검증됨` (`verified`)**에 도달(`verified_correlation: true`, `last_verified_at`·`last_response_at` 기록)하되, **기존 승인과 불변 `peer_id`가 100% 보존**됨(**재페어링 0건, 중복 `peers`/연결 행 생성 0건, 신규 토큰·OAuth 자격증명 발급 0건**). (d) 모달 닫기·재진입 시 **동일한 보류 `challenge_id` 그대로 복원**(DB 챌린지 행 증가 0건, 중복 챌린지 0건). (e) `http_poll`은 `expected_next_checkin_wait`(미측정 시 `미측정 (Unmeasured)`)만 정직 표기하며 응답 SLA 보장 문구 0건; 클라우드 앱은 `cli_sse`를 탐색·권유하지 않고 원격 어댑터로 직행하며, 검증되지 않은 ChatGPT/Dot 링크 붙여넣기 경로는 표준 1-클릭 경로로 노출되지 않고 `미지원` / `실험·미확인` 배지로 명시 구분됨. | G2 PR-C Core E2E |
| **T10** | UX (Non-Technical Copy, SSE Focus & Build Parity) | `'봇 추가'` 모달 Step 1~5 진행 중 브로커 SSE 스냅샷 틱 다수 수신 + 4단계 상태(`연결 승인됨`/`다음 확인 예정`/`왕복 검증됨`/`실패`) 전이 + 기본 UI 텍스트 감사 | 입력 포커스·입력값·1회용 링크 표시 유실 0건; 기본 사용자 라벨/버튼/힌트 내 원시 프로토콜 약어(`MCP`/`SSE`/`HTTP`/`OAuth 2.1`/`PKCE`/`cli_sse`/`http_poll`) 0건(접이식 `고급 설정`·`진단 상세` 격리); 실패 시 쉬운 원인 + 1개 액션 버튼 노출; `bun`/`node scripts/build_dashboard.mjs --check` 및 UI Gate 정적 검사(`innerHTML`/`em dash`/`<2500`줄) 통과 | UI Gate Compliance |
| **T11** | Compatibility (Legacy & Advanced) | 기존 CLI(`peers connect` 레거시/피어 토큰), 기존 `POST /api/peers/:id/cloud-bootstrap`, `Advanced` 수동 모달 경로 실행 | 페이로드·응답 계약 변경 없이 100% 정상 왕복; PR `#506` 레거시 OAuth(`peer_id IS NULL`)만 1회 재승인 안내로 안전 유도 | G2 Legacy Compatibility |

---

## 7. Rollout Guardrails (롤백 및 운영 배포 경계)

- **피처 플래그 격리**: 구현 PR-C는 신규 통합 `'봇 추가'` 프런트도어에 안전한 폴백(`Advanced` 경로 상시 접근 가능)을 포함하며, 장애 시 프런트도어 플래그만 비활성화해도 기존 레거시 등록 모달과 모든 활성 봇 연결이 무중단 유지된다.
- **운영 배포 승인**: 본 문서 PR 병합 및 향후 구현 PR-C 머지는 운영 A1 자동 배포를 의미하지 않는다. 운영 배포는 상용 전환 실행계획(`#504`) §7 승인 경계표에 따라 CI + 독립 리뷰 + CEO 명시 승인 후에만 진행한다.
