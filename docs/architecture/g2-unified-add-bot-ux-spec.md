# G2 PR-C: 통합 '봇 추가' 프런트도어 UX 및 어댑터 라우팅 설계 명세서

> **Status**: Design Specification v1 (G2 PR-C, Docs-Only · Clean-Room)
> **Issue / Plan**: Issue `#473` · 상용 전환 실행계획 [`commercial-readiness-plan-20270101.md`](./commercial-readiness-plan-20270101.md) (PR `#504`) **G2 PR-C**
> **Baseline**: `origin/main` (`b0c23aff`, PR `#499` 병합) · 선행 PR `#506` (`G2 PR-A`: OAuth 보안 하드닝) · 선행 PR `#508` (`G2 PR-B`: `/mcp` + `#499` 단일 Inbox/ACK/Idempotency 계약)
> **Compliance**: [`docs/gates/ui-gate.md`](../gates/ui-gate.md) · [`docs/gates/architecture-gate.md`](../gates/architecture-gate.md) · [`docs/security-hardening.md`](../security-hardening.md) · [`docs/architecture/multi-tenant-hub-core.md`](./multi-tenant-hub-core.md)
> **Entry Gate**: G2 PR-A (`#506`) + G2 PR-B (`#508`) 머지 완료 후 구현 PR-C 착수 (본 문서 PR은 런타임 코드 무변경)

---

## 1. Executive Summary & Non-Negotiable Principles

### 1.1 핵심 목표 (CEO UX Mandate)

> *"연결 방식을 단일화하고 복잡한 건 뒤에서 처리하게 하는 거야"*

현재 웹 대시보드와 모바일 앱의 봇 연결 경로는 앱봇, 클라우드 봇, OpenBot, Hermes, MCP 외부 앱, 호스트 CLI 마법사 등으로 분산되어 있으며(`web/dashboard/markup/10-dialogs-core.html` `#registerDialog`, `web/dashboard/js/19-bot-discovery.js`, `20-onboarding-guide.js`), 사용자가 전송 방식·환경 파일·토큰 종류를 직접 판단해야 한다.

**G2 PR-C**는 다음 두 축을 명확히 분리하여 이 문제를 해결한다.

1. **단일 사용자 프런트도어 (Unified Front-Door)**: 웹과 모바일 모두 **`봇 추가 -> 대상 선택 -> 연결 승인/페어링 -> 실시간 왕복 검증 -> 연결됨 또는 원인+1개 조치`**의 단일 흐름으로 통합한다.
2. **얇은 공통 계약 + 이기종 백엔드 어댑터 (Thin Contract, Heterogeneous Adapters)**: 공통화 대상은 **고유 불변 `peer_id` · 권한 경계 · 전송/ACK/idempotency/room-reply 검증 계약**뿐이다. 뒤단의 전송·인증·깨우기(wake) 메커니즘(`CLI/SSE`, `Remote MCP OAuth`, `HTTPS Pairing + Poll`, 향후 `Webhook/Events`)은 어느 하나로 강제하지 않고, 대상 봇의 실제 능력(capability)에 따라 자동 선택한다.

### 1.2 Non-Negotiable Principles (절대 원칙)

1. **인증·동의·신뢰 경계 우회 금지 (Zero Security Bypass)**: 편의성을 이유로 원시 `CLAUDE_PEERS_HUB_TOKEN` 복사/입력, GET 링크 토큰 소모, OAuth 동의 생략, 삭제 피어 자동 부활(zombie resurrection)을 절대 허용하지 않는다.
2. **레거시 무중단 보존 (Zero Regression)**: 기존 CLI(`peers connect`), 서버 봇, Remote MCP 클라이언트, `#499` HTTP 페어링 봇, 그리고 수동 `고급 설정 / Advanced` 경로는 100% 하위 호환을 유지한다.
3. **셀프호스팅·관리형 공용 프런트도어**: 셀프호스팅 허브와 향후 관리형 SaaS(`openhubbot.com`, PR `#502` / `G5-Proto`)가 동일한 클라이언트 중립 HTTP+SSE API와 `hub_id` 테넌트 경계 위에서 같은 `'봇 추가'` UX를 사용한다.
4. **클린룸 법적 경계 (Clean-Room Legal Boundary)**: 본 설계와 구현은 공개 표준(**OAuth 2.1 + PKCE S256 + RFC 7591 DCR + RFC 9728/8414 Metadata + RFC 7009 Revoke**, **MCP Streamable HTTP**, **HTTPS POST Pairing + Poll**, **Webhooks**) 및 본 저장소의 기존 내부 모듈만 참조한다. 외부 클로즈드소스 제품 코드·UI·문구의 복제를 전면 금지한다.
5. **정직한 지연·상태 표기 (Honest Cadence & Proof)**: 메시지 전달(`last_delivery_at`)과 응답 검증(`last_verified_at` / `last_response_at`)을 엄격히 분리한다. 10분 주기 예약 폴링(`http_poll`)을 '즉시 수신 보장'으로 절대 표기하지 않으며, 실제 계산된 예상 지연(`expected_reply_latency_sec`)만 표시한다.

---

## 2. End-to-End User Flow (Web & Mobile `'봇 추가'`)

사용자가 웹 대시보드 또는 모바일 앱에서 `'봇 추가'`를 누르면 아래 5단계 상태 흐름을 거친다. 기본 화면에서는 CLI 명령어, `git`, `bun`, `.env` 파일 경로, 원시 토큰 문자열을 노출하지 않으며, 전문 운영자용 경로는 접이식 `고급 설정 (Advanced)` 아코디언 아래 보존한다.

### Step 1. `'봇 추가'` 진입 및 대상 선택

- **기본 진입**: 1-클릭 프리셋 칩/카드(`web/dashboard/js/18-bot-add-presets.js` 확장)로 대상을 고른다.
  - 예: `Claude / AI 앱 (MCP)`, `클라우드 봇 (웹·호스팅)`, `내 PC / 서버 에이전트 (CLI)`, `일반 에이전트 (자동 감지)`
- **최소 입력**: 봇 표시 이름(`alias`) 1개(선택: 간단한 역할 설명). 네이티브 `<select>` 2-클릭 드롭다운 대신 1-클릭 카드/세그먼트 칩을 사용한다.
- **고급 설정 (`Advanced`, 기본 접힘)**: 기존 수동 등록(`openRegisterModal` 레거시 분기), 호스트 멀티에이전트 설치(`herdr`/`hermes`/OpenBot host), 수동 `ohb_pt_*` 토큰 발급(`44-peer-tokens.js`), 체크인 주기(`checkin_every_minutes`) 수동 지정에 접근한다.

### Step 2. 단기 1회용 페어링 코드 또는 OAuth 2.1 연결 승인

대상 봇 유형에 따라 두 가지 표준 승인 경로 중 하나만 제시하며, **어느 경로에서도 사용자에게 원시 `CLAUDE_PEERS_HUB_TOKEN` 복사·붙여넣기를 요구하지 않는다.**

| 경로 | 적용 대상 | 발급/승인 방식 | 보안 불변식 |
| :--- | :--- | :--- | :--- |
| **Path A: POST-only 단기 1회용 페어링** | 클라우드/웹 봇, 일반 HTTPS 에이전트, 로컬 CLI(브리지 자동 클레임) | 운영자 세션으로 `POST /api/peers/:id/pairing` 호출 -> `ohb_pair_*` 단기 코드(기본 TTL 30분) + 안내 링크(`/pairing/<code>`) 생성. 대상 봇은 **`POST /api/pairing/claim`** JSON body로만 클레임하여 피어 전용 `ohb_pt_*` 토큰을 1회 수령. | `GET/HEAD /pairing/<code>`는 읽기 전용 미리보기(`get_consumes_code: false`). 링크 프리뷰어·크롤러·브라우저 프리페치가 코드를 절대 소모하지 못함. URL query에 코드 포함 시 `400 code_must_be_in_body`. |
| **Path B: 플랫폼 표준 OAuth 2.1 + PKCE 동의** | Remote MCP 지원 AI 앱 (Claude 등) | 클라이언트가 `/mcp` 호출 -> `401` + `WWW-Authenticate` -> `/.well-known/oauth-protected-resource` / `oauth-authorization-server` -> `/register`(DCR) -> `GET /oauth/authorize` 승인 화면. 운영자는 기존 **대시보드 세션 쿠키(`ohb_sse`), Cloudflare Access, 또는 SaaS SSO**로 1-클릭 승인. | 원시 `HUB_TOKEN` 입력 0건(PR `#506`). 승인 시점에 불변 `peer_id`를 1회 확정 바인딩하고, PKCE `S256` + `family_expires_at`(최대 90일)을 적용. |

### Step 3. 백엔드 Capability Probe 및 어댑터 자동 선택 매트릭스

사용자가 `일반 에이전트 (자동 감지)`를 선택했거나 프리셋이 복수 전송 경로를 지원할 때, 백엔드와 프런트엔드는 기존 구조화 프로브(`web/dashboard/js/19-bot-discovery.js`의 `[봇 확인]` 계약)와 런타임 헤더/클레임 응답을 조합해 어댑터를 자동 결정한다.

| 감지된 Capability 신호 | 선택 어댑터 (`adapter_kind`) | 인증 / 세션 수명 | 수신·전달 방식 | UI 지연 표기 (정직 표기) |
| :--- | :--- | :--- | :--- | :--- |
| 로컬 셸 실행 가능 + 상시 프로세스/데몬 유지 | **`cli_sse`** (CLI Listener / SSE) | 피어 토큰 `ohb_pt_*` (아웃바운드 전용, 인바운드 포트 0) | `GET /events` SSE + `POST /heartbeat` + `POST /send-message` | `실시간 (SSE)` |
| 외부 Remote MCP 서버 URL 등록 가능 (OAuth 2.1) | **`mcp_oauth`** (Remote MCP Streamable HTTP) | OAuth 2.1 Access(1h) + Rotating Refresh(30d) + `family_expires_at`(90d), 불변 `peer_id` | `/mcp` (`check_inbox`, `ack_inbox`, `reply_message`, `send_message`) | `도구 호출 시 / 설정 주기` |
| 셸·SSE 불가, 아웃바운드 HTTPS 요청 및 주기 실행 가능 | **`http_poll`** (HTTPS Pairing + Poll, `#499`) | `POST /api/pairing/claim` 발급 `ohb_pt_*` (`pairing-bootstrap`) | `POST /api/pairing/poll` (quiet-on-empty, peek-first) + `POST /api/pairing/respond` | `예상 응답 평균 N분 (최대 M분)` (`expected_reply_latency_sec`) |
| 외부 이벤트 콜백 서명 수신 가능 (향후 확장) | **`webhook`** (Webhook / Events, Future) | 전용 HMAC/서명 시크릿 (허브 토큰과 완전 격리, `docs/security-hardening.md` §4 모델 준용) | 서명 이벤트 푸시 + 공통 `ack_inbox` / `idempotency_key` | 실측 지원 확인 시에만 활성화 (미검증 시 비활성) |

> **어댑터 우선순위 규칙**: 동일 봇이 복수 능력을 보고할 경우 `cli_sse` (로컬 상시 데몬) -> `mcp_oauth` (네이티브 MCP 앱) -> `http_poll` (무설치 HTTPS 클라우드) 순으로 선택하며, `webhook`은 실제 클라이언트 서명 검증과 비용 경계가 확인된 경우에만 옵트인으로 활성화한다.

### Step 4. 실시간 합성 검증 핸드셰이크 (Live Synthetic Verification Handshake)

자격증명 발급만으로 '연결됨'을 선언하지 않는다. PR-C는 기존 `broker/pairing_bootstrap.ts`의 챌린지 검증 계약(`pairing_verification_challenges`)을 모든 어댑터에 공통 적용한다.

```text
[Web/Mobile UI]                      [Broker Core]                         [Target Bot Adapter]
       |                                   |                                        |
       |-- POST /api/pairing/challenge --->|                                        |
       |   { peer_id, ttl_sec: 120 }       |-- sendMessage(direct:<peer_id>,        |
       |                                   |     challenge_id + 128-bit nonce) ---->|
       |<-- 201 { challenge_id,            |                                        |
       |         message_id, room_id,      |                                        |
       |         expires_at } -------------|                                        |
       |                                   |          (1) poll / SSE / check_inbox  |
       |   (SSE snapshot / status poll)    |<-- sets polled_at & last_delivery_at --|
       |                                   |                                        |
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
  1. 챌린지 메시지가 실제 대상 피어에 의해 조회되었을 것(`polled_at IS NOT NULL`, CLI/SSE·MCP의 경우 `recordAdapterPoll`/수신 확인 경로에서 동일하게 마킹).
  2. 응답 메시지가 **정확한 `room_id`(`direct:<peer_id>`)**와 **정확한 `reply_to_id`(`challenge.message_id`)**를 참조할 것(교차 방 스푸핑 차단).
  3. 만료 전(`expires_at > now`)이며 128-bit `nonce`가 상수 시간 비교(`timingSafeStringEqual` 또는 토큰 경계 일치 `textContainsExactToken`)로 일치할 것.
  4. 단일 트랜잭션에서 `pairing_verification_challenges.verified_at`을 1회 소비하고, `peer_adapter_state.last_verified_at`과 `last_response_at`을 동시에 기록할 것.

### Step 5. 최종 UI 상태 (Terminal States)

검증 단계는 모호한 "설치 완료된 것 같음" 상태를 허용하지 않으며, 반드시 아래 두 종단 상태 중 하나로 수렴한다.

1. **연결됨 (`Connected`)**:
   - 표시 항목: 봇 이름, 확정 `peer_id` 배지(접힘/보조), 활성 어댑터 종류, 최근 검증 시각(`last_verified_at`), 정직한 응답 지연 표기(예: `실시간 SSE` 또는 `10분 주기 폴링 · 평균 5분 / 최대 10분`).
   - 주 버튼: **`대화방 열기`** (`direct:<peer_id>`로 즉시 이동).
2. **연결 실패 (`Failed`)**:
   - **정확한 타입드 원인(1개)** + **즉시 실행 가능한 다음 조치(1개)**만 제시한다.

| 실패 코드 / 원인 | 사용자 표시 요약 (예시) | 단일 구체적 다음 조치 (1 Action) |
| :--- | :--- | :--- |
| `pairing_expired_or_used` (`410`) | 페어링 코드가 만료되었거나 이미 사용되었습니다. | **[새 페어링 코드 발급]** (기존 미사용 코드·토큰 자동 정리) |
| `active_peer_requires_reconnect` (`409`) | 이 봇은 최근 15분 이내에 활성 상태였습니다. | **[재연결 모드로 교체 발급]** (`reconnect: true` 명시 재발급) |
| `oauth_legacy_reapproval_required` (`401`) | 이전 버전 OAuth 연결이 보안 정책으로 해제되었습니다. | **[OAuth 1회 다시 승인]** (`/oauth/authorize` 재승인) |
| `oauth_peer_deleted_or_invalid` (`401`) | 연결된 봇이 삭제되었거나 권한 대상이 아닙니다. | **[새 봇으로 다시 연결]** (좀비 부활 없이 신규 `peer_id` 생성) |
| `challenge_not_polled_timeout` | 연결 코드는 수락되었으나 봇이 아직 검증 메시지를 읽지 못했습니다. | **[봇 수신 상태 확인 / 다시 확인]** (`last_poll_at` 및 체크인 주기 안내) |
| `challenge_correlation_mismatch` | 답장이 왔지만 검증 방/메시지 또는 nonce가 일치하지 않습니다. | **[검증 다시 보내기]** (신규 `challenge_id` 발급 + 진단 상세 펼치기) |
| `dns_rebinding_blocked` (`403`) | 허브의 `PEERS_MCP_ALLOWED_HOSTS`에 현재 호스트가 허용되지 않았습니다. | **[허용 호스트 설정 안내 보기]** (`docs/security-hardening.md` §3 연결) |

---

## 3. Existing Module Reuse Table (No Reinventing Auth)

PR-C는 인증·토큰·OAuth·ACK·멱등성 로직을 새로 작성하지 않는다. `main` + `#499` + `#506` + `#508`의 검증된 모듈을 그대로 조합하고, **얇은 오케스트레이션·프로브·UI 델타**만 추가한다.

| UX 단계 | 재사용할 기존 모듈 (브랜치/PR 기준) | 기존 제공 심볼 / 엔드포인트 | PR-C 최소 추가 델타 (Minimal Delta) |
| :--- | :--- | :--- | :--- |
| **Step 1. 프리셋 · 대상 선택** | `web/dashboard/js/18-bot-add-presets.js` (`main`), `19-bot-discovery.js` (`main`), `apps/mobile/lib/screens/hubs_tab/get_started_onboarding_sheet.dart` (`main`) | `listBotAddPresets()`, `botAddPreset()`, `ONBOARDING_BOT_TEMPLATES`, `CLAUDE_CONNECT_GUIDE_SOURCE` | 프리셋에 `recommended_adapter` + `supports_pairing` / `supports_oauth` 메타데이터 추가; 단일 모달/바텀시트 진입점으로 통합 |
| **Step 2A. 단기 페어링 발급·클레임** | `broker/pairing_bootstrap.ts` (`main` `#499`), `broker/peer_tokens.ts` (`main`), `broker.remote-hub.ts` (`main`) | `POST /api/peers/:id/pairing`, `GET/HEAD /pairing/:code`, `POST /api/pairing/claim`, `peerTokens.issue/revokeUnusedByLabel`, `ACTIVE_PEER_RECLAIM_GUARD_MS` | 신규 `GET /api/peers/:id/onboarding-status` (읽기 전용 집계: 페어링/OAuth 세션/어댑터 상태/최근 챌린지 상태를 단일 응답으로 반환, 클라이언트의 중복 폴링 제거) |
| **Step 2B. Remote MCP OAuth 2.1 승인** | `broker/mcp_oauth.ts` (`#506` G2 PR-A), `broker/sse_cookie.ts` (`main`), `broker.remote-hub.ts` (`#506`) | `/.well-known/*`, `/register`, `/oauth/authorize` (세션 쿠키/CF Access/SSO 무토큰 승인), `/oauth/token` (PKCE S256 + `family_expires_at`), `GET /api/mcp/oauth/sessions`, `POST /api/mcp/oauth/peers/:id/revoke` | 모달 내 OAuth 연결 안내 + 활성 OAuth 세션 상태 배지 + 레거시 `peer_id IS NULL` 철회 시 1-클릭 재승인 안내 연동 |
| **Step 3. Capability 감지 · 어댑터 기록** | `broker/pairing_bootstrap.ts` (`#499` + `#508`), `web/dashboard/js/19-bot-discovery.js` (`main`) | `peer_adapter_state` 테이블 (`VALID_ADAPTER_KINDS`: `http_poll`, `cli_sse`, `mcp_oauth`, `webhook`), `recordAdapterPoll`, `recordAdapterResponse` (`#508`), `preservedAdapterKind` | 브로커 공용 헬퍼 `recommendAdapter(capabilities)` (순수 함수) 추가 + CLI/SSE `/events`·`/heartbeat` 경로에서도 `peer_adapter_state`(`cli_sse`) 타임스탬프 일관 업데이트 |
| **Step 4. 합성 검증 핸드셰이크** | `broker/pairing_bootstrap.ts` (`#499` + `#508`), `broker.remote-hub.ts` (`#508`) | `POST /api/pairing/challenge`, `pairing_verification_challenges`, `executeIdempotentSendOrReply`, `ackOwnedMessages`, `/mcp` `check_inbox` / `ack_inbox` / `reply_message` | CLI/SSE(`/send-message`) 및 `/mcp` `reply_message`가 챌린지 응답 시 `pairing_bootstrap.ts`의 동일 `verified_correlation` 검증 훅을 통과하도록 배선 (현재 `#499`/`#508`의 `http_poll`·`/mcp` 경로를 `cli_sse`까지 확장) |
| **Step 5. 상태 진단 · 토큰/세션 관리** | `web/dashboard/js/44-peer-tokens.js` (`main`), `broker.remote-hub.ts` (`#506`), `docs/guides/mcp-oauth-reconnect-guide.md` (`#508`) | `GET/POST/DELETE /api/peers/:id/tokens`, `GET /api/mcp/oauth/sessions`, `POST /api/mcp/oauth/families/:id/revoke`, `deletePeerCascade` | 통합 실패 코드 -> 1개 복구 액션 매퍼 + 인스펙터 내 통합 연결 상태 카드(`last_verified_at`, `expected_reply_latency_sec`, 재연결/철회 버튼) |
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
| **셀프호스팅 로컬 CLI/서버 브리지** | 소유자 전용 디렉터리(`chmod 700 ~/.peers-bridge`) 내부의 `chmod 600 ~/.peers-bridge/hub.env` 또는 `client.env`에 **피어 전용 `ohb_pt_*` 토큰** 저장 (`--env-file` 전달) | `curl` argv·URL query·채팅 로그에 토큰 노출 금지. 가능하면 마스터 `HUB_TOKEN` 대신 피어 토큰 발급. `0600` 파일은 단일 호스트 OS 권한 모델이며, 프로덕션 멀티테넌트 시크릿 볼트와 동등하지 않음을 명시. |
| **Remote MCP 클라이언트 (셀프호스팅·관리형 공용)** | 클라이언트 플랫폼의 자체 OAuth 토큰 저장소 (Access 1h + Rotating Refresh + `family_expires_at` 90d, `aud = <canonical_origin>/mcp` 한정) | `/mcp` OAuth 토큰은 `/api/*`나 승인 API에 절대 통용 불가. 승인 시 원시 `HUB_TOKEN` 입력창 미노출. |
| **클라우드 에이전트 (서러게이트/커넥터 지원)** | 플랫폼 내장 보안 커넥터/시크릿 저장소(surrogate injection) | 워크스페이스 내 평문 리터럴 토큰 파일 생성 금지. |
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
   - 만료 임박(예: 7일 이내) 또는 만료 후에는 봇 상태 카드에 `재승인 필요` 배지와 1-클릭 **[OAuth 다시 승인]** 버튼을 노출한다.
4. **PR `#506` 레거시 OAuth 행 마이그레이션 UX (`docs/guides/mcp-oauth-reconnect-guide.md`)**:
   - PR `#506` 이전 발급되어 `peer_id IS NULL`인 레거시 OAuth 행은 업그레이드 시 fail-closed 철회된다(별칭 기반 backfill 금지).
   - 해당 봇이 `401 invalid_token`을 반환하면 대시보드/모바일은 오류 원인을 `이전 OAuth 보안 업그레이드로 1회 재승인이 필요합니다`로 표시하고, 기존 `ohb_sse` 세션으로 1-클릭 재승인 시 **동일한 기존 `peer_id`에 재바인딩**되어 대화방·이력·일정이 100% 보존됨을 안내한다.
   - 비-OAuth 자격증명(정적 `HUB_TOKEN`, `ohb_pt_*` 피어 토큰, `pairing_bootstrap_codes`, `ohb_sse` 쿠키)은 영향 0건이다.

### 4.4 교차 어댑터 Idempotency (`409 Conflict`) 및 Quiet-on-Empty 현실 반영

- **단일 Inbox / ACK / Idempotency 계약 (PR `#508` + `#499`)**:
  - `broker/pairing_bootstrap.ts`의 `executeIdempotentSendOrReply`, `ackOwnedMessages`, `recordAdapterPoll`, `recordAdapterResponse`가 `/api/pairing/poll`, `/api/pairing/respond`, `/mcp`(`check_inbox`, `ack_inbox`, `send_message`, `reply_message`)를 하나의 SQLite 트랜잭션 계약으로 묶는다.
  - `(hub_id, peer_id, idempotency_key)`에 대해 `computeCanonicalRequestFingerprint`로 정규 SHA-256 지문을 저장한다.
    - 동일 키 + 동일 페이로드 재전송 -> 기존 `message_id`와 함께 `duplicate: true` 반환(중복 행·중복 알림 0건).
    - 동일 키 + **다른 페이로드** 재전송 -> **`409 idempotency_key_conflict`**(또는 레거시 `request_fingerprint IS NULL` 불확실 행에 대해 **`409 idempotency_key_fingerprint_unknown`**)로 fail-closed 거부한다.
  - `ack_inbox` / `ack_message_ids`는 `filterOwnedUndeliveredIds`로 호출 피어 소유 메시지만 선별 처리하며 타 피어 ID는 `skipped_ids`로 무시한다(IDOR 0건).
- **Quiet-on-Empty 및 주기별 응답 지연 현실**:
  - `POST /api/pairing/poll`은 미확인 메시지가 없을 때 `{ ok: true, idle: true, messages: [] }`를 반환하고 기본 `mark_delivered: false`(peek-first)로 동작해 크래시 시 메시지 유실을 막는다.
  - **Gate-0A(Business Dot Remote MCP)**와 **Phase 0-B(10분 주기 HTTP Polling)**의 동작 차이를 UI에서 숨기지 않는다. 10분 주기 폴링 봇에는 `10분 주기 확인 · 평균 5분 / 최대 10분 응답`처럼 실측·계산된 지연(`expected_reply_latency_sec`)을 표시하고, '실시간/즉시 수신 보장' 문구를 금지한다.

---

## 5. UI Wireframe & State Machine (UI Gate + Architecture Gate Compliance)

### 5.1 프런트도어 상태 머신 (Client-Agnostic State Machine)

```text
                       +------------+
                       |    IDLE    |
                       +-----+------+
                             | click "봇 추가"
                             v
                   +-------------------+
                   |  PRESET_SELECT    |----[접힘: 고급 설정 / Advanced]---> (Legacy Modal / Host CLI / Manual Token)
                   +---------+---------+
                             | pick preset + alias
              +--------------+--------------+
              | Path A (Pairing)            | Path B (Remote MCP OAuth)
              v                             v
    +-------------------+         +--------------------+
    |  PAIRING_ISSUED   |         |   OAUTH_PENDING    |
    | (ohb_pair_* TTL)  |         | (Session/SSO 1-tap)|
    +---------+---------+         +---------+----------+
              | POST /api/pairing/claim     | /oauth/token bound peer_id
              +--------------+--------------+
                             v
                   +-------------------+
                   | VERIFYING_PING    |  POST /api/pairing/challenge
                   | (nonce + room_id  |  (TTL 120s, SSE + status check)
                   |  + reply_to_id)   |
                   +----+---------+----+
                        |         |
       verified_correlation=true  | timeout / 401 / 403 / 410 / mismatch
                        v         v
               +------------+   +-----------------------------+
               | CONNECTED  |   | FAILED (typed_error +       |
               | (대화방 열기)|   |         1 concrete action)  |
               +------------+   +-------------+---------------+
                                              | click 1 action (reissue / reconnect / retry)
                                              +-----> back to PAIRING_ISSUED / OAUTH_PENDING / VERIFYING_PING
```

- **SSE 포커스 보호**: 백그라운드 `/events` 스냅샷 틱이 도착해도 열린 `'봇 추가'` 모달/시트 내부의 입력 필드 포커스, 현재 단계, 1회성 페어링 코드 카드가 리렌더로 파괴되지 않도록 `renderSig` 분리 및 모달 활성 시 배경 갱신 defer 규칙을 적용한다.

### 5.2 ASCII 와이어프레임 (Desktop Web Modal & Mobile Bottom Sheet)

#### Desktop Web Modal (`#registerDialog` 진화형, 단일 `--teal` 강조색)

```text
+----------------------------------------------------------------------+
|  봇 추가                                                        [ x ] |
|  복잡한 설정 없이 AI 봇을 허브에 연결하고 첫 응답까지 확인합니다.       |
+----------------------------------------------------------------------+
|  [1. 봇 선택]   [2. 연결 승인]   [3. 연결 확인]                       |
|                                                                      |
|  연결할 봇 유형 (1-클릭 선택, <select> 미사용)                        |
|  +-------------------------+  +-------------------------+            |
|  | [*] Claude / AI 앱      |  | [ ] 클라우드 봇         |            |
|  |     OAuth 2.1 원클릭     |  |     설치 없이 링크 연결 |            |
|  +-------------------------+  +-------------------------+            |
|  +-------------------------+  +-------------------------+            |
|  | [ ] 내 PC / 서버 (CLI)  |  | [ ] 자동 감지 (일반 봇) |            |
|  |     로컬 실시간 SSE      |  |     능력 확인 후 자동   |            |
|  +-------------------------+  +-------------------------+            |
|                                                                      |
|  봇 이름                                                             |
|  [ 예: 리서치봇                                         ]            |
|                                                                      |
|  > 고급 설정 (Advanced: 수동 등록 · 호스트 CLI · 봇별 토큰) [접힘]    |
+----------------------------------------------------------------------+
|                                        [ 취소 ]   [ 다음: 연결 준비 ] |
+----------------------------------------------------------------------+

--- Step 2 (Pairing 예시) / Step 4 (실시간 검증) ---
+----------------------------------------------------------------------+
|  봇 추가 · 리서치봇                                             [ x ] |
+----------------------------------------------------------------------+
|  [v 1. 봇 선택]  [v 2. 연결 승인]  [* 3. 연결 확인]                   |
|                                                                      |
|  연결 링크 (30분 유효 · 미리보기 안전 · 1회용)                        |
|  +----------------------------------------------+  +--------------+  |
|  | https://hub.example/pairing/ohb_pair_9xK2... |  |  링크 복사   |  |
|  +----------------------------------------------+  +--------------+  |
|                                                                      |
|  진행 상태                                                           |
|  [v] 1. 페어링 승인 완료 (어댑터: HTTPS 폴링 · 10분 주기)             |
|  [v] 2. 테스트 메시지 전달됨 (last_delivery_at 14:20:03)             |
|  [*] 3. 응답 대기 중 (direct:peer_a1b2 · nonce 일치 확인)            |
|                                                                      |
|  안내: 10분 주기 폴링 봇은 평균 5분(최대 10분) 내 응답합니다.         |
+----------------------------------------------------------------------+
|  [ 연결 취소 ]                                     [ 다시 확인하기 ]  |
+----------------------------------------------------------------------+

--- Step 5 (종단 상태: 실패 예시) ---
+----------------------------------------------------------------------+
|  [!] 연결 실패 · 페어링 코드 만료 (pairing_expired_or_used)           |
|  발급된 1회용 코드의 유효 시간(30분)이 지났습니다.                    |
|                                                                      |
|  [ 새 페어링 코드 발급 ]   (단일 주 조치 · --teal 강조)               |
+----------------------------------------------------------------------+
```

#### Mobile Bottom Sheet (`apps/mobile`, Flutter Material 3, 동일 HTTP+SSE 계약)

```text
+--------------------------------------+
|              ========                |
|  봇 추가                        [x]  |
|  단계 1/3 · 대상 선택                |
+--------------------------------------+
|  [ Claude / AI 앱 (MCP)      > ]     |
|  [ 클라우드 봇 (링크 연결)    > ]     |
|  [ 내 PC / 서버 에이전트      > ]     |
|  [ 자동 감지 (일반 에이전트)  > ]     |
+--------------------------------------+
|  봇 이름                             |
|  [ 예: 리서치봇                ]     |
|                                      |
|  > 고급 설정 (수동 / 호스트)         |
+--------------------------------------+
|  [======== 다음: 연결 준비 ========] |  <-- 단일 --teal 버튼
+--------------------------------------+
```

### 5.3 UI Gate (`docs/gates/ui-gate.md`) 체크리스트 대조

| UI Gate 항목 | PR-C 준수 설계 |
| :--- | :--- |
| **단일 브랜드 강조색 `--teal`** | 주 버튼(`다음`, `링크 복사`, `새 페어링 코드 발급`), 활성 단계 배지, 선택 카드 테두리는 `--teal` (`#2dd4bf` dark / `#0f766e` light)만 사용. 레거시 파랑(`#245fc2`, `#91b6ff`) 금지. 최종 `대화방 열기` 버튼이 `.chat-launch`를 재사용할 때만 승인된 노랑 예외 적용. |
| **불필요 `<select>` 지양** | 기존 `#registerKind` `<select>` 대신 1-클릭 프리셋 카드 그리드 사용(레거시 `Advanced` 내부 호환 경로만 유지). |
| **SSE 포커스 보호** | 모달/시트 내부 DOM은 독립 `renderSig`로 관리하며, SSE 스냅샷 틱이 활성 입력·버튼 포커스나 복사 직전 1회성 코드 표시를 덮어쓰지 않도록 interaction defer 적용. |
| **WCAG AA 대비 (`>= 4.5:1`)** | 다크·라이트 양쪽 테마에서 상태 배지(`연결됨`, `대기 중`, `실패`), 안내 텍스트, 버튼 대비 `>= 4.5:1` 검증. |
| **보안·위생·전환 속도** | `innerHTML` 0건(`el()`/`textContent` 전용), `eval(` 0건, `state.peers` 직접 참조 0건, UI 문구 내 em dash(`—`) 0건, 트랜지션 `<= 150ms`. |
| **모듈 크기 `< 2,500`줄 + 빌드 패리티** | 기존 `20-onboarding-guide.js`(2,032줄), `17-inspector-snippets.js`(1,730줄)에 누적 추가하지 않고 신규 분리 모듈(`web/dashboard/js/18b-unified-add-bot.js`)로 작성(2,500줄 캡 안전 준수). 빌드 후 `bun scripts/build_dashboard.mjs --check` AND `node scripts/build_dashboard.mjs --check` 모두 통과 필수. |
| **시각 검증 (`ibelick/skills`)** | 구현 시 `ui-skills-root` -> `baseline-ui` + `fixing-accessibility` 적용 및 다크/라이트 렌더링 또는 DOM/스타일 회귀 테스트로 검증. |

### 5.4 Architecture Gate (`docs/gates/architecture-gate.md`) 체크리스트 대조

| Architecture Gate 항목 | PR-C 준수 설계 |
| :--- | :--- |
| **2단계 도메인 SSOT 준수** | `'봇 추가'`는 `peers`·`peer_adapter_state`·`pairing_*`·`mcp_oauth_*` 인증/연결 레이어만 다루며, 신규 업무/일정/방 도메인 객체를 추가하지 않는다. 검증 챌린지는 `direct:<peer_id>`만 사용한다(`task:N` 유령 방 생성 0건). |
| **클라이언트 중립 HTTP+SSE 경계** | 모든 페어링 발급·클레임·챌린지·상태 집계(`GET /api/peers/:id/onboarding-status`)와 오류 코드가 브로커 HTTP+SSE API에 존재한다. 웹과 모바일(Flutter)은 동일 API를 호출하며 비즈니스 규칙을 중복 구현하지 않는다. |
| **멀티테넌트 `hub_id` 준비** | `pairing_bootstrap_codes`, `peer_adapter_state`, `pairing_respond_idempotency`, `pairing_verification_challenges`, `peer_api_tokens`, `mcp_oauth_*` 전 테이블이 `hub_id` 스코프를 이미 보유하며, 신규 상태 조회 쿼리도 예외 없이 `hub_id = ?`를 조건에 포함한다. |
| **무거운 로컬 작업의 Hub Core 분리** | 로컬 CLI 실행, 환경 파일 작성, 프로세스 감시는 클라이언트/브리지 기기에서만 수행하며 중앙 Hub Core에 로컬 셸 의존성을 넣지 않는다. |
| **Living Operator Manual 동기화 트리거** | PR-C 구현 중 Go `peers` CLI 플래그/모드(예: `peers connect --pairing-code`), 환경변수 탐색 순서, 또는 HubBot 운영자 도구를 변경하는 경우 **반드시 같은 PR에서 `services/hubbot-rust/crates/hubbot-rig/src/operator_manual.rs`를 함께 갱신**하고 CI parity 검증을 통과시킨다. (HTTP/UI-only 범위면 무변경 확인 명시.) |
| **단일 트랜잭션 원자성** | 페어링 클레임, 챌린지 검증 소비 + `last_verified_at` 갱신, `deletePeerCascade` 철회는 모두 단일 SQLite immediate 트랜잭션 및 배치 조인으로 처리한다. |

---

## 6. PR-C Implementation Breakdown & Acceptance Test Matrix

### 6.1 Concrete File Touch List (구현 PR-C 예상 변경 범위)

| 레이어 | 파일 경로 | 변경 목적 (최소 델타) |
| :--- | :--- | :--- |
| **Broker Core** | `broker/pairing_bootstrap.ts` | 어댑터 추천 순수 함수(`recommendAdapter`), 통합 온보딩 상태 집계(`getOnboardingStatus`), `cli_sse`/`mcp_oauth` 공용 챌린지 완료 훅(`verifyChallengeReply`) |
| **Broker Core** | `broker.remote-hub.ts` | `GET /api/peers/:id/onboarding-status` 라우트(운영자 전용, `hub_id` 스코프), `/send-message`·`/events`·`/heartbeat`에서 `cli_sse` 어댑터 상태·챌린지 훅 배선 |
| **Web Dashboard** | `web/dashboard/js/18-bot-add-presets.js` | 프리셋별 `recommendedAdapter` · `authMode`(`pairing`/`oauth`/`cli`) 메타데이터 추가 |
| **Web Dashboard** | `web/dashboard/js/18b-unified-add-bot.js` *(신규)* | 5단계 통합 `'봇 추가'` 상태 머신, POST-only 페어링 링크/복사, OAuth 상태 폴링, 실시간 챌린지 검증, 실패 원인+1액션 매퍼 (`< 800`줄 유지) |
| **Web Dashboard** | `web/dashboard/styles/38b-unified-add-bot.css` *(신규)* | `--teal` 단일 강조색, 1-클릭 프리셋 카드, 다크/라이트 WCAG AA 대비, `<= 150ms` 전환 |
| **Web Dashboard** | `web/dashboard/markup/10-dialogs-core.html`, `web/dashboard/index.template.html` | `#registerDialog`에 통합 프런트도어 컨테이너 + 접이식 `Advanced` 슬롯 추가, 신규 JS/CSS 번들 등록 후 `dashboard.html` 재빌드 |
| **Flutter Mobile** | `apps/mobile/lib/services/hub_api_client.dart`, `apps/mobile/lib/screens/hubs_tab/get_started_onboarding_sheet.dart`, `apps/mobile/lib/screens/peers_tab/peers_host_daemon_and_connect.dart` | 동일 HTTP+SSE API(`POST /api/peers/:id/pairing`, `POST /api/pairing/challenge`, `GET /api/peers/:id/onboarding-status`) 연동 및 5단계 바텀시트 패리티 |
| **Manual (조건부)** | `services/hubbot-rust/crates/hubbot-rig/src/operator_manual.rs` | Go `peers` CLI에 페어링 클레임 플래그를 추가하는 경우 같은 PR에서 동기화 |
| **Tests** | `tests/test_g2_pr_c_unified_add_bot.py`, `apps/mobile/test/unified_add_bot_test.dart` *(신규)* | 아래 6.2 Acceptance Test Matrix 전 항목 자동 검증 |

### 6.2 Acceptance Test Matrix (Synthetic E2E + Negative Security + G2 Exit Gate)

상용 전환 실행계획(`#504`)의 **G2 6종 필수 검증 매트릭스**와 PR-C 보안·UX 경계를 1:1 매핑한 인수 테스트 기준이다. 모든 테스트는 격리된 임시 SQLite DB와 합성 피어만 사용한다(운영 A1 무영향).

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
| **T9** | E2E (All Active Adapters) | 합성 E2E: `cli_sse` / `mcp_oauth` / `http_poll` 각 1대씩 `'봇 추가'` -> 클레임/OAuth 승인 -> `challenge` 발행 -> poll/수신 -> 정확 상관 답장 | 전 어댑터 `verified_correlation: true`, `last_verified_at` 갱신, 종단 UI `Connected` 도달; `http_poll`에는 `expected_reply_latency_sec` 정직 표기('즉시 수신' 미표기) | G2 PR-C Core E2E |
| **T10** | UX (SSE Focus & Build Parity) | `'봇 추가'` 모달 Step 1~4 진행 중 브로커 SSE 스냅샷 틱 다수 수신 + 실패 상태(`410`/`409`/`timeout`) 전이 | 입력 포커스·입력값·1회용 링크 표시 유실 0건; 실패 시 정확 원인 + 1개 액션 버튼 노출; `bun`/`node scripts/build_dashboard.mjs --check` 및 UI Gate 정적 검사(`innerHTML`/`em dash`/`<2500`줄) 통과 | UI Gate Compliance |
| **T11** | Compatibility (Legacy & Advanced) | 기존 CLI(`peers connect` 레거시/피어 토큰), 기존 `POST /api/peers/:id/cloud-bootstrap`, `Advanced` 수동 모달 경로 실행 | 페이로드·응답 계약 변경 없이 100% 정상 왕복; PR `#506` 레거시 OAuth(`peer_id IS NULL`)만 1회 재승인 안내로 안전 유도 | G2 Legacy Compatibility |

---

## 7. Rollout Guardrails (롤백 및 운영 배포 경계)

- **피처 플래그 격리**: 구현 PR-C는 신규 통합 `'봇 추가'` 프런트도어에 안전한 폴백(`Advanced` 경로 상시 접근 가능)을 포함하며, 장애 시 프런트도어 플래그만 비활성화해도 기존 레거시 등록 모달과 모든 활성 봇 연결이 무중단 유지된다.
- **운영 배포 승인**: 본 문서 PR 병합 및 향후 구현 PR-C 머지는 운영 A1 자동 배포를 의미하지 않는다. 운영 배포는 상용 전환 실행계획(`#504`) §7 승인 경계표에 따라 CI + 독립 리뷰 + CEO 명시 승인 후에만 진행한다.
