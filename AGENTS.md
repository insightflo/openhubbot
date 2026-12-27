<!-- dgate:begin v=2026-11-24 — dg setup가 관리하는 블록. 직접 수정 말 것, 갱신은 `dg setup`. -->
## dgate 오케스트레이션 계약 (요약)

- **자동 병렬 기본값**: 겹치지 않는 독립 작업이 2개 이상이면 명시 요청 없이 격리 `git worktree` + 병렬 워커(`dg dispatch` + `dg wrap`/`dg pipeline run`)를 기본 동시 기동한다(직렬은 동일 파일 충돌·`--after` 의존만 예외). 착수 전 `dg suggest-sublead --scopes <p1,p2,...>`로 비겹침 그룹 수와 추천 병렬 배치를 확인.
- **리드 역할 분리·탐색 위임**: 리드는 계획·판단·배차·통합만 수행한다. **파일 3개 이상 탐색·코드 구조 파악·CI 실패 로그 분석·브리프 초안 조사**는 리드가 직접 `read_file`/`rg`/`gh run view`를 반복하지 말고 `dg explore "<조사 범위>"`(병렬 시 `--bg`)로 로스터의 저비용 읽기전용 `explore` 워커에 위임한다. **단순 수정·검증 P2/P3 소수 보완**도 리드가 직접 편집하지 말고 하위 코더에 위임한다(1~2개 파일 단순 확인만 리드 직접 허용).
- **워커 실행**: `dg wrap --label <역할>-<주제> --fork <게이트발급>` 후 `hc run --bg`로 띄운다. `nohup`/`disown` 분리 금지, wrap 없는 직접 CLI 실행 금지(stall 감시·텔레메트리 누락).
- **배차**: strict dispatch 모드에서 delegate_swarm wrap은 `dg dispatch`/`dg route`가 발급한 `--fork`로만 실행된다(게이트 자동 판정 경유).
- **대기·보고**: 워커 대기는 `hc wait`(sleep·폴링 금지), 완료 보고는 `dg send $HC_TERMINAL_ID <내용>`(전달 확인·재전송 내장, 미확인 exit 1).
- **정리**: 끝난 워커 터미널은 즉시 `hc kill; hc rm` (또는 `dg reap` 일괄 정리).
- **자문 3관문**: ① 계획 확정 전(g1) ② 같은 오류 2회째(g2) ③ 최종 머지 전(g3) — `dg wrap --label advisor-g<N>-<주제>`로 자문 세션, 판정 마커 `[advisor:pass]` / `[advisor:challenge:<이유>]`, pass는 `.herdr/verify/advisor-pass*` 파일로 기록, 판정 후 즉시 정리. g3 pass 없이 머지 금지(리드 세션 생성 시 `HERDR_MERGE_GATE=1`이면 물리 차단).
- **자원 상한**: worktree는 저장소별 상한(기본 5, `.herdr/limits.json` `maxWorktrees`)까지만 만든다 — `dg hook --guard`가 초과 `git worktree add`를 거부하고 `dg dispatch`가 `[block]`으로 알린다. 상한에 걸리면 기존 worktree를 `dg worktree remove`로 정리하거나 순차 진행한다.
- **wrap 없이 워커를 띄울 때**: `hc run … --label dg.fork=<fork_id>`를 붙인다. 종료 뒤 `dg reconcile`(또는 `dg settle-orphans`)이 터미널 exit 코드로 fork를 닫아 TTL 고아(`abandoned`)가 되지 않는다.
- **검증 역귀속**: 독립 검증 판정은 `.herdr/verify/<fork_id>-verdict.json` + `dg backprop --verdict-file`로 원본 fork에 반영.
- **검증 pi 워커 격리**: `pi --no-session` 워커는 `PI_CODING_AGENT_DIR=~/.pi/agent-verify` 환경으로 실행(세션 의존 확장 충돌 회피).
- 전체 계약·설명: dgate 저장소 `skills/dgate/SKILL.md`.

<!-- dgate:end -->
- **TODO 위치 등록**: `TODO.md` · `.sdd/`(`sdd-tool` 최초 진행 태스크) · `.todo-flow/`(`todo-flow` 후속 트랙)는 자동 감지된다. 그 외 위치에 프로젝트 TODO 파일을 새로 만들거나 옮겼으면 `dg todo-location <위치규칙> --repo <루트>`로 등록한다(웹 대시보드 할 일 패널이 바로 읽음). 이미 등록된 저장소는 규칙을 덮어쓰지 말고 그 위치에 만든다.
- **외부 코드 가져오기**: 패키지·싱크·서브트리·서브모듈 중 무엇을 쓸지와 원본 커밋 기록은 `CONTRIBUTING.md`의 "Bringing in outside code"를 따른다.

## 프로젝트 전용 품질 게이트 (UI Gate · Architecture Gate — 필수)

- **UI Gate (`docs/gates/ui-gate.md`)**: 웹·모바일 UI 변경은 Gate 1(계획)·Gate 3(머지 전)에서 반드시 `docs/gates/ui-gate.md` 체크리스트(단일 브랜드 강조색 `--teal`·`.chat-launch` 노랑 예외, 보드/리스트/일정 좌측 헤더 앵커 일치, 불필요 `<select>` 지양, SSE 포커스 보호, WCAG AA 대비, 2,500줄 캡, `bun`/`node --check`)를 대조한다.
- **Architecture Gate (`docs/gates/architecture-gate.md`)**: API·DB·허브봇·구조 변경은 Gate 1(계획)에서 반드시 `docs/gates/architecture-gate.md` 체크리스트(2단계 도메인 SSOT `주제방=목표 그룹 → 업무=일정`·미배정 없음·기본 `hubbot`, 멀티테넌트 `hub_id` 준비, 클라이언트 중립 HTTP+SSE 경계, 허브봇 LLM-네이티브 원칙, 트랜잭션 원자성·배치 조인)를 대조한다.
- **Living Operator Manual (`docs/gates/architecture-gate.md`)**: Go `peers` CLI 플래그/모드·환경변수 탐색 순서·HubBot 운영 도구를 바꾸는 기능 변경은 같은 변경에서 `services/hubbot-rust/crates/hubbot-rig/src/operator_manual.rs`를 함께 갱신하고 Architecture Gate에서 대조한다(CI가 참조 플래그·도구·환경 순서·주제 parity·Dockerfile 전이 import 드리프트를 검증). 2계층 계약을 정확히 지킨다: 기본 매뉴얼(`operator_manual.rs`)은 항상 권위 있는 기준이며, Broker의 수동 메모(`hubbot_manual.ts`)는 `/hubbot/memories`와 동일한 Bearer 인증으로 쓰지만 HubBot LLM의 쓰기는 항상 사람 확인이 필요하다.
- **Bun 버전 (`.bun-version`)**: CI는 운영 허브(A1)와 같은 Bun으로 검사한다. A1의 Bun을 올릴 때는 먼저 `.bun-version`을 새 버전으로 바꿔 CI가 통과하는지 본 뒤 A1을 올린다.

## 자동 GitHub 이슈 등록 · 검토 · 수정 계약 (Auto-Issue & HubBot Defect Loop — 필수)

- **모든 결함의 자동 이슈화**: CI/런타임 오류뿐 아니라 **대표님이 대화로 제보하는 기능·UX 결함**(스크롤 불가, SVG 미표시, 봇 이름 변경 미대응 등)과 **특히 허브봇이 일을 제대로 못하는 결함**(대상 미해결, 사실 확인 누락, 원장↔일정 불일치, `[구조 수정 요청]` 에스컬레이션)이 발생하면 `scripts/github_auto_issue.py runtime-error --repo insightflo/openhubbot --source <hubbot-defect|mobile|web|broker> --summary "..." --detail "..."`로 시크릿 마스킹·핑거프린트 중복제거 GitHub 이슈를 먼저 등록한다.
- **자동 트리아지 및 회귀 잠금**: 등록된 이슈는 `.github/workflows/issue-auto-triage.yml` (`scripts/github_issue_triage.py`)가 영역 라벨·재현 커맨드·체크리스트를 자동 부착하며, 에이전트는 `scripts/github_issue_triage.py queue` / `claim`으로 픽업해 수정 커밋에 `Fixes #<이슈번호>`와 회귀 테스트(허브봇 결함은 Rust unit test 또는 `hubbot_rsi_suite`)를 반드시 포함한다.
- **이슈 담당자 지식팩 동기화**: 아키텍처·API·품질 게이트 변경 시 운영 전용 플레이북 `/var/lib/claude-peers/private/issue-manager-playbook.md`(또는 `CLAUDE_PEERS_ISSUE_MANAGER_PLAYBOOK_PATH` 지정 경로)을 함께 갱신해 인증 필수 `GET /api/guide/issue-manager` (`ETag`/`X-Playbook-Sha256`)가 항상 최신본을 제공하도록 유지한다. 플레이북은 공개 저장소에 커밋하지 않는다(`docs/issue-manager-playbook.md`은 gitignore).
