# OpenHubBot Issue Manager Playbook (오픈봇 이슈 담당자 운영 지식팩)

> 이 문서는 `insightflo/openhubbot` (`peers_bridge`) 저장소의 **전담 이슈 관리 에이전트(OpenBot / 향후 `teamd` 프로젝트)**가 결함을 접수·분류·추적하고, 구현 전담자인 **`peers 리드`**에게 수정 요청을 인계하기 위한 단일 기준 문서(SSOT)입니다.

---

## 1. 역할 분리 (Role Boundary)

| 역할 | 담당 주체 | 책임 범위 |
|---|---|---|
| **이슈 관리·검토·기록** | 오픈봇 이슈 담당자 (추후 `teamd` 프로젝트) | ① 허브봇 런타임 결함·CI 실패·대표님 제보 접수 및 GitHub 이슈 중복 정리<br>② 영역 분류(`area:*`), 우선순위·심각도·재현 조건 정리<br>③ **`peers 리드`에게 구조화된 수정 요청 인계**<br>④ 수정·배포 완료 확인 후 이슈 종료 및 `teamd` 처리 이력 기록 |
| **구현·테스트·배포** | `peers 리드` | ① 격리 워크트리 구현 + 회귀 테스트 추가<br>② `Fixes #<이슈번호>` 커밋·머지·푸시<br>③ A1 실서버 배포 + `[hubbot-canary] PASS 5/5` 및 APK 릴리즈<br>④ 완료 근거(커밋·테스트·카나리) 회신 |

---

## 2. 저장소 핵심 구조 맵 (Area Routing)

| 라벨 | 핵심 경로 | 대표 증상 | 검증 커맨드 |
|---|---|---|---|
| `area:rust` | `services/hubbot-rust/crates/hubbot-rig/src/` (`engine.rs`, `tools.rs`, `decision.rs`, `config.rs`, `guidelines.rs`, `broker_client.rs`) | 허브봇 응답 오류, 도구 실행 거부, 대상 봇 미해결, 아웃리치 대기 무응답, Decision 선조회 | `cd services/hubbot-rust && cargo fmt --all -- --check && cargo clippy --workspace --all-targets -- -D warnings && RUSTFLAGS="-D warnings" cargo test --workspace` |
| `area:broker` | `broker.remote-hub.ts`, `hubbot_auth.ts`, `hubbot_ops.ts`, `hubbot_routines.ts`, `hubbot_skills.ts` | 원장↔일정 불일치, `bot_id`/`assignee` 필터 0건, 피어 컨텍스트 축소 유실, API 4xx/5xx | `bun build --no-bundle broker.remote-hub.ts --outfile /tmp/broker_check.js && rm -f /tmp/broker_check.js` + `pytest -q tests/test_schedule_bot_id_alias_filter.py tests/test_hubbot_internal_context_peer_identity.py` |
| `area:web` | `web/dashboard/js/`, `web/dashboard/styles/`, `dashboard.html` | 웹 UI 깨짐, SVG 미표시, 보드 정렬/필터, 2,500줄 캡 초과 | `bun scripts/build_dashboard.mjs --check && node scripts/build_dashboard.mjs --check` |
| `area:mobile` | `apps/mobile/lib/screens/` (`board_tab.dart`, `chats_tab.dart`, `hubs_tab.dart`, `chat_room/`), `apps/mobile/android/` | 스크롤 불가, 360x640 오버플로우, 배터리 과소비, 봇 설정/원장 시트 오류 | `cd apps/mobile && flutter analyze && flutter test` |
| `area:go` | `internal/connect/herdr.go`, `internal/hub/client_tasks.go`, `cmd/peers/` | `herdr` 거짓 무응답 경고, Cloudflare Access 302, CLI 연결 오류 | `go test -race ./...` |
| `area:ci` | `.github/workflows/`, `tests/` | GitHub Actions 실패 (`Python Tests`, `Rust HubBot CI`, `HubBot RSI Regression Suite`, `Build Mobile App`) | `pytest -q tests/<target>.py` |

---

## 3. 필수 품질 게이트 (인계 전 검토 체크리스트)

1. **Architecture Gate (`docs/gates/architecture-gate.md`)**:
   - **허브봇 100% LLM-네이티브 원칙**: 사용자에게 보이는 하드코딩/기계적 한국어 템플릿(예: `"확인했어요. 잠시만요"`) 추가 금지.
   - **2단계 도메인 SSOT**: `주제방 = 목표 그룹 → 업무 = 일정` (미배정 없음, 기본 담당 `hubbot`).
   - **시크릿 무노출**: 이슈 본문·코멘트·로그에 API 키/토큰 절대 포함 금지 (`redact_secrets` 필수).
2. **UI Gate (`docs/gates/ui-gate.md`)**:
   - 단일 브랜드 강조색(`--teal`, `.chat-launch` 노랑 예외), 구 파란색 금지, `web/dashboard/js/` 모듈당 2,500줄 미만, `dashboard.html` 동기화 검증.
3. **허브봇 결함 회귀 잠금 (`hubbot-defect`)**:
   - 허브봇이 일을 못 하게 막힌 결함은 수정 커밋에 반드시 **Rust unit test** 또는 **브로커/RSI 회귀 테스트**를 포함해 동일 실패가 재발하지 않도록 잠근다.

---

## 4. 자동화 CLI 명령어 레퍼런스

```bash
# 1. A1 허브 대기 결함(hubbot_defect_reports status=pending) → GitHub 이슈 일괄 동기화
python3 scripts/github_auto_issue.py sync-hub-defects \
  --hub-url "$CLAUDE_PEERS_BROKER_URL" \
  --repo insightflo/openhubbot

# 2. 대표님 제보 / 허브봇 결함 수동·자동 등록 (시크릿 마스킹 + 핑거프린트 중복제거)
python3 scripts/github_auto_issue.py runtime-error \
  --repo insightflo/openhubbot \
  --source hubbot-defect \
  --summary "<1줄 핵심 증상>" \
  --detail "<재현 절차 / 실측 근거 / 관련 ID>" \
  --severity high

# 3. 미처리 이슈 우선순위 큐 조회 (ci-failure / runtime-error / hubbot-defect 우선)
python3 scripts/github_issue_triage.py queue --repo insightflo/openhubbot --json

# 4. 이슈 선점 (in-progress 라벨 부착 + fix/issue-<N> 브랜치 제안)
python3 scripts/github_issue_triage.py claim \
  --repo insightflo/openhubbot \
  --issue <번호> \
  --agent "이슈관리자"
```

---

## 5. `peers 리드` 수정 인계 포맷 (Standard Handoff Message)

이슈 담당자가 `peers 리드`에게 수정을 넘길 때는 아래 5개 항목을 항상 포함합니다:

```text
[이슈 수정 인계 · #<이슈번호>] <짧은 제목>
- GitHub: https://github.com/insightflo/openhubbot/issues/<번호>
- 영역/심각도: area:<rust|broker|web|mobile|go|ci> · <high|medium|low>
- 실측 근거: <에러 메시지 / 스크린샷 요약 / 관련 ID·시각>
- 의심 지점: <파일 경로 및 함수명>
- 완료 조건: Fixes #<번호> 커밋 + 회귀 테스트 통과 + (해당 시) A1 배포·카나리 5/5
```

---

## 6. `teamd` 프로젝트 처리 이력 기록 포맷 (종료 시)

`peers 리드`로부터 수정·배포 완료 회신을 받으면 이슈 담당자는 아래 형식으로 기록을 남깁니다:

```markdown
- **이슈**: `#<번호>` (<제목>)
- **발생 채널**: `hubbot-defect` | `ci-failure` | `ceo-reported`
- **근본 원인**: <1줄 요약>
- **수정 커밋 / 검증**: `<sha>` · <테스트 통과 수치> · <A1 카나리 / APK 버전>
- **재발 방지 잠금**: <추가된 회귀 테스트 파일·케이스명>
```
