# OpenHubBot Glossary · UI Copy Drift Audit (Wave 3 PR-5)

Who reads this: operators (CEO) choosing words for the product, and AI coding agents writing UI copy.
What it decides: one Korean label and one English label per concept, plus the list of places that still drift.

- Baseline: `0876f3a` (branch `docs/glossary-and-copy-unify`).
- Every `file:line` below comes from `rg` on that baseline. Line numbers move as code changes; re-run the command in the "Re-check" section before editing.
- This document changes no code. Fixes go to the follow-up waves listed in section 2.

## 1. Canonical terms

Rule: user-facing UI uses the KO / EN label. Code, API fields, CLI flags and env vars keep their technical names (`peer`, `broker`, `task`, `routine`).

| KO (canonical) | EN (canonical) | Avoid in UI (legacy / synonyms) | Notes |
|---|---|---|---|
| 허브 | Hub | 브로커, broker server, 서버 (when it means the hub) | The service people connect to. `broker` stays in code, file names (`broker/**`) and env vars (`CLAUDE_PEERS_BROKER_AUTH`). |
| 봇 | Bot | 피어, peer, 에이전트 (as a list item), 세션 | One connected AI. `peer` / `peer_id` / `Peer ID` stays in API, CLI (`peers_api.py`) and Advanced views only. 에이전트 is fine when describing a CLI program (Claude Code, Codex), not a hub entry. |
| 주제방 | Topic Room | 업무방, 업무 주제, 업무 주제방, task room, 채널 | A room created for one goal. Domain SSOT: 주제방 = goal group, 업무 = schedule item (see `docs/gates/architecture-gate.md`). |
| 업무 | Task | 태스크, 작업 (as a noun for a board item), todo, 할 일 | A board card. 하위 할 일 / Subtask is allowed only for checklist items inside one 업무. 작업 is fine as a generic verb-noun ("작업 중"), not as the item name. |
| 일정 | Schedule (one-off) | 예약 (alone), 루틴 | A single dated item on the timeline. |
| 루틴 | Routine | 반복 일정 (for a HubBot job), 반복 작업, 예약 작업 | A recurring job that HubBot actually runs at its set time (wakes, executes, leaves run history). UI: `web/dashboard/js/74-hubbot-routines.js` (`새 루틴`, `루틴 추가`). Code and API keep `routine`. Not the same object as 반복 일정. |
| 반복 일정 | Recurring schedule | 루틴, 반복 예약, routine | A calendar-only recurrence rule (`schedule-series`). It only shows occurrences on the timeline; it never wakes a bot or creates run history. Real copy: `web/dashboard/js/88-schedule-series-voice.js:1267` `t('반복 일정을 만들었습니다.', 'Recurring series created.')` and `:1257` `t('반복 규칙을 확인해 주세요.', 'Please check the recurrence rule.')`; `web/dashboard/js/80-schedule-timeline-a.js:749` `캘린더 전용 반복 발생입니다. 실제 깨우기나 실행 기록은 만들지 않습니다.` |
| 승인 | Approval | 결재, 결정 (for approval cards), decision (for approval cards) | Human yes/no on a bot request. Buttons are locked: 승인 / Approve and 거절 / Reject (not 반려, 거부, Deny). 결정 stays only for the Shared State ledger ("CEO 결정 필요"), which is a different object. |
| 허브 토큰 | Hub token | 인증 비밀번호, 마스터 토큰, 비밀번호, 토큰 (alone), 현재 토큰 | Operator secret (`CLAUDE_PEERS_HUB_TOKEN`). OAuth first: AI apps that support OAuth sign in through the hub's approval page and never need this value. The header value is only for apps without OAuth. The OAuth page may say "허브 토큰(기존 비밀번호)" once, as a migration hint. |
| 봇별 토큰 | Per-bot token | peer API token, 피어 토큰, 봇 API 토큰 | One token per bot, revocable on its own. It cannot decide approvals (human only) and cannot manage tokens. #267 uses "봇별 API 토큰 / Per-bot API tokens" as the section title: acceptable, keep. |
| 볼트 | Vault | 시크릿 볼트, 보안 저장소, 보안 금고, Secret Vault | Encrypted secret store with leases. First mention on a screen may add "(보안 금고)" once. |
| 허브봇 설정 | HubBot Settings | AI 두뇌, AI brain | One entry only. Never reintroduce a second "AI 두뇌" menu. |
| 봇 관리 | Bot Manager | 봇 관리 모드, Bot Management, 봇 인스펙터, Inspector (in UI), 인스펙터 | Right-side bot panel. `Inspector` stays in code ids (`toggleInspector`, `taskInspectorDrawer`). 업무 상세 / Task details for the task drawer. |
| 기본 모드 | Simple mode | 심플 모드, Simple / Advanced UI, Basic mode | Simple UI mode only (advanced tools hidden). Never used for HubBot's LLM state or the Bun runtime. Locked by D1. |
| 고급 모드 | Advanced mode | 고급 도구 켜짐/끔 (as the mode name) | UI with technical tools (`peer`, `SSE`, IDs) visible. |
| LLM 미연결 | LLM not connected | 기본 모드, Basic mode (for this state) | HubBot with no LLM provider connected. Today `web/dashboard/js/73-hubbot-web-search.js:557` shows `t('기본 모드', 'Basic mode')`. Locked by D1. |
| Bun 런타임 | Bun runtime | Bun 기본 모드, Bun default mode | HubBot jobs running on the default Bun runtime. Today `web/dashboard/js/78-hubbot-jobs.js:187` shows `t('Bun 기본 모드', 'Bun default mode')`. Locked by D1. |
| 실시간 연결 | Live connection | 브로커 SSE 스트림, SSE (in Simple mode), live stream | The browser's live update link to the hub. `SSE` allowed only in Advanced mode and diagnostics. |

### Locked decisions

Decided in the Duet review of #269. Still reversible at the CEO merge review; until then, follow-up waves use these labels.

| ID | Decision | Evidence | Labels |
|---|---|---|---|
| D1 | "기본 모드" had three meanings. Split them so each concept has one label. | `web/dashboard/js/73-hubbot-web-search.js:557` `t('기본 모드', 'Basic mode')`; `web/dashboard/markup/10-dialogs-core.html:1090` `기본 모드로 초기화`; `web/dashboard/js/78-hubbot-jobs.js:187` `t('Bun 기본 모드', 'Bun default mode')` | `기본 모드` / `Simple mode` = Simple UI mode only. `LLM 미연결` / `LLM not connected` = HubBot with no LLM. `Bun 런타임` / `Bun runtime` = default Bun runtime. |
| D2 | Approval button verbs. | `web/dashboard/js/10-topology-canvas-a.js:913`, `web/dashboard/js/74-hubbot-routines.js:430` (`거절`); `web/dashboard/js/12-approval-forms.js:459` (`반려`); `broker/mcp_oauth.ts:861` (`거부 / Deny`) | `승인` / `Approve` and `거절` / `Reject` everywhere. `broker/mcp_oauth.ts:861` moves to `거절 / Reject` in the follow-up copy PR (W4). |
| D3 | 루틴 and 반복 일정 are two different objects. Do not merge or rename one into the other. | `web/dashboard/js/74-hubbot-routines.js` (HubBot jobs that run); `web/dashboard/js/88-schedule-series-voice.js:1267`, `web/dashboard/js/80-schedule-timeline-a.js:749` (calendar-only series) | `루틴` / `Routine` = HubBot runs it. `반복 일정` / `Recurring schedule` = calendar display only. |

## 2. Drift audit (B5 terms · B6 copy)

Scope searched: `web/dashboard/js/`, `web/dashboard/markup/`, `broker/mcp_oauth.ts`, `docs/`.
Wave column: W4 = next UI copy PR (not yet opened). "Done in #NNN" = already handled by an open PR; do not duplicate.

### 2.1 Term drift

| File:Line | Observed string | Recommended canonical string | Follow-up wave |
|---|---|---|---|
| `web/dashboard/js/79-hubbot-provider-list.js:363` | `t('AI 두뇌 제공자 선택', 'AI brain provider picker')` (aria-label) | `t('허브봇 모델 제공자 선택', 'HubBot provider picker')` | W4 |
| `web/dashboard/js/05-pure-helpers-b.js:937` | `'브로커 SSE 스트림 연결 대기 중'` | `실시간 연결 대기 중` / `Waiting for live connection` | W4 |
| `web/dashboard/markup/20-dialogs-chat-drawers.html:17` | `"나" 피어를 등록하면 봇들이 이 대화방으로 직접 답장할 수 있습니다.` · `+ "나" 피어 등록` | `"나"를 봇 목록에 등록하면 …` · `+ "나" 등록` | W4 |
| `web/dashboard/js/15-topology-sse.js:747` | `t('이 에이전트를 허브 피어로 등록해 1:1 대화가 가능하게 합니다', …)` | `t('이 에이전트를 허브에 봇으로 등록해 1:1 대화를 엽니다', 'Register this agent as a hub bot for 1:1 chat')` | W4 |
| `web/dashboard/js/17-inspector-snippets.js:764` · `:771` · `:777` | `허브 피어 목록에서 … ONLINE` / `hub peer list` | `허브 봇 목록` / `hub bot list` | W4 |
| `web/dashboard/js/33-messenger-bot-panel-trace.js:229` · `:230` | `['피어 정보 갱신', 'Update peer']` · `['피어 작업 중단', 'Interrupt peer']` | `['봇 정보 갱신', 'Update bot']` · `['봇 작업 중단', 'Interrupt bot']` | W4 |
| `web/dashboard/js/17-inspector-snippets.js:156` · `:159` · `:202` | `새 피어 연결`, `피어 별칭`, `## 피어 등록` (setup prompt pasted into bots) | Low priority: the prompt is read by bots, and `peer` matches the CLI. Keep, or switch to `봇` together with `docs/muse-setup-prompt.md:1` · `:4` · `:32`. | W5 (optional) |
| `web/dashboard/js/60-ux-r3-r10-a.js:275` | `t('업무방', 'task')` | `t('주제방', 'Topic room')` | W4 |
| `web/dashboard/js/25-command-palette-shortcuts.js:72` | `t('업무방', 'Task')` | `t('주제방', 'Topic room')` | W4 |
| `web/dashboard/js/32-messenger-room-controls.js:376` · `:377` · `:728` · `:729` · `:742` | `완료 업무방 목록에서 숨기기`, `완료 업무방 자동숨김 켜기` … | `완료 주제방 …` / `completed topic rooms` | W4 |
| `web/dashboard/js/30-messenger-core.js:2183` · `:2193` · `:2209` · `:2210` | `완료 업무방을 목록에서 숨겼습니다.` … | `완료 주제방 …` | W4 |
| `web/dashboard/js/33-messenger-bot-panel-trace.js:227` · `:228` | `['업무방 숨기기', 'Hide task room']` · `['완료 업무방 정리', …]` | `['주제방 숨기기', 'Hide topic room']` · `['완료 주제방 정리', 'Hide completed topic rooms']` | W4 |
| `web/dashboard/markup/20-dialogs-chat-drawers.html:52` | `title="완료 업무방 목록에서 숨기기"` | `완료 주제방 목록에서 숨기기` | W4 |
| `web/dashboard/markup/10-dialogs-core.html:201` · `:202` · `:208` and `web/dashboard/js/40-board-routing.js:2277` | `업무 주제로 분리`, `업무 주제방을 만들고 바로 이동`, `업무 주제방 만들기` | `주제방으로 분리`, `주제방을 만들고 바로 이동`, `주제방 만들기` (same file already uses `주제방으로 분리` at `10-dialogs-core.html:231`) | W4 |
| `web/dashboard/js/32-messenger-room-controls.js:426` · `:721` · `:993` · `:1801` and `web/dashboard/markup/20-dialogs-chat-drawers.html:62` | `업무 주제방`, `업무 주제로 분리` | `주제방`, `주제방으로 분리` | W4 |
| `web/dashboard/js/33-messenger-bot-panel-trace.js:1029` | `봇 1:1·업무 주제·그룹 대화방에서만 인스펙터 패널을 열 수 있습니다.` | `봇 1:1·주제방·그룹 대화방에서만 봇 관리 패널을 열 수 있습니다.` | W4 |
| `web/dashboard/markup/00-shell-board-schedule.html:546` | `<dt>연결 작업</dt>` (schedule inspector) | `<dt>연결 업무</dt>` | W4 |
| `web/dashboard/js/33-messenger-bot-panel-trace.js:828` | `t('방 작업 보드', 'Room work board')` | `t('방 업무 보드', 'Room task board')` | W4 |
| `docs/PLAY_STORE_RELEASE.md:139` · `:259` · `:268`, `docs/PRIVACY_POLICY.md:104` · `:141`, `docs/privacy.html:459` · `:461` | `태스크 보드`, `태스크` | `업무 보드`, `업무` (store listing / policy text: change together with the next store submission) | W5 (docs) |
| `web/dashboard/js/73-hubbot-web-search.js:557` | `t('기본 모드', 'Basic mode')` (HubBot with no LLM) | `t('LLM 미연결', 'LLM not connected')` | W4 (D1) |
| `web/dashboard/js/78-hubbot-jobs.js:187` · `:462` | `t('Bun 기본 모드', 'Bun default mode')`, `t('현재 Bun 기본 모드로 실행 중입니다.', 'Running in Bun default mode.')` | `t('Bun 런타임', 'Bun runtime')`, `t('현재 Bun 런타임으로 실행 중입니다.', 'Running on the Bun runtime.')` | W4 (D1) |
| `web/dashboard/js/25-command-palette-shortcuts.js:261` | `t('의사결정 대기 항목 인박스 열기', 'Open the decision inbox')` | `t('승인·막힘 인박스 열기', 'Open approvals inbox')` | W4 |
| `web/dashboard/js/65-ux-r3-r10-b.js:2122` · `:2126` · `:2127` and `web/dashboard/js/20-onboarding-guide.js:1902` · `:1904` · `:1905` | `결정·막힘 N건`, `결정·막힘 인박스 열기` / `N decisions` | `승인·막힘 N건`, `승인·막힘 인박스 열기` / `N approvals or blockers` (same string duplicated in two files: fix both) | W4 |
| `web/dashboard/js/30-messenger-core.js:930` · `:961` | `결정·막힘·회신 필요 N건`, `decide: t('결정', 'Decide')` | `승인·막힘·회신 필요 N건`, `t('승인', 'Approve')` | W4 |
| `web/dashboard/js/12-approval-forms.js:459` | `t('반려', 'Reject')` | `t('거절', 'Reject')` (matches `10-topology-canvas-a.js:913` and `74-hubbot-routines.js:430`) | W4 |
| `broker/mcp_oauth.ts:861` | `거부 / Deny` (OAuth consent page) | `거절 / Reject` (D2) | W4: joins the follow-up copy PR (broker owner; avoid while #268 touches `broker/**`) |
| `web/dashboard/js/20-onboarding-guide.js:1148` | `setTxt('#installCopyHubToken .kub-lbl', '현재 토큰 복사', 'Copy Hub Token')` (KO and EN disagree) | `'허브 토큰 복사', 'Copy hub token'` | W4 (after #265 merges; same file) |
| `web/dashboard/js/20-onboarding-guide.js:1244` · `:1253` · `:1369`, `web/dashboard/js/17-inspector-snippets.js:302` · `:833` · `:837` | `'Copy Hub Token'` (Title Case) vs `'Hub token (…)'` at `20-onboarding-guide.js:1279` | Sentence case everywhere: `Copy hub token`, `Hub token` | W4 |
| `web/dashboard/js/17-inspector-snippets.js:849` | `인증 없음 — 이 허브는 열린 모드이므로 비밀번호가 필요 없습니다` | `인증 없음 · 열린 허브라 허브 토큰이 필요 없습니다` | W4 |
| `web/dashboard/js/17-inspector-snippets.js:976` | `비밀번호 입력 칸에 ② 값을 붙여넣고 저장하세요` | Keep 비밀번호 for the *app's* field name, add the term: `앱의 비밀번호 칸에 ② 허브 토큰을 붙여넣고 저장하세요` | W4 |
| `web/dashboard/markup/10-dialogs-core.html:1161` | `🔐 시크릿 볼트` | `🔐 볼트` | W4 |
| `web/dashboard/js/17-inspector-snippets.js:698` | `Vault(보안 저장소)` | `볼트(보안 금고)` on first mention, `볼트` after | W4 |
| `web/dashboard/js/17-inspector-snippets.js:172` | `## 0. 토큰 (가장 먼저 — 보안 저장소 설정)` | `## 0. 토큰 (가장 먼저 · 볼트 설정)` | W5 (bot prompt) |
| `web/dashboard/js/20-onboarding-guide.js:1203` | `setTxt('#manageModeLabel', '봇 관리 모드', 'Bot Management')` | `'봇 관리', 'Bot Manager'` (matches `:1136`, `:1198`) | W4 (after #265/#266 merge; same file) |
| `web/dashboard/js/25-command-palette-shortcuts.js:157` and `web/dashboard/js/33-messenger-bot-panel-trace.js:842` · `:1461` · `:1463` · `:1466` | `봇 인스펙터 패널`, `Bot Inspector Panel` | `봇 관리 패널`, `Bot Manager panel` | W4 |
| `web/dashboard/markup/00-shell-board-schedule.html:332` and `web/dashboard/js/20-onboarding-guide.js:1693` | `aria-label="업무 상세 인스펙터"` | `업무 상세` / `Task details` | W4 |
| `web/dashboard/js/25-command-palette-shortcuts.js:188` · `:199` and `web/dashboard/js/65-ux-r3-r10-b.js:2145` · `:2177`, `web/dashboard/js/20-onboarding-guide.js:1888` | `심플/고급 모드 전환`, `심플 모드로 전환했습니다`, `Toggle Simple / Advanced UI` | `기본/고급 모드 전환`, `기본 모드로 전환했습니다`, `Switch Simple / Advanced mode` (D1 locked) | W4 |

### 2.2 Already handled by open PRs (do not duplicate)

| PR | What it fixes | Evidence in PR diff |
|---|---|---|
| #265 | Star banner product name `peers-bridge` → `OpenHubBot` (`starBannerText`, `installStarDesc`, `updateStarDesc`) | `+ setT('starBannerText', 'OpenHubBot이 도움이 되셨나요? …')` |
| #266 | Auto-register label moved to board settings, new wording | `+ t('모든 대화를 업무로 자동 등록', 'Auto-register all chats as tasks')` (old `모든 대화 자동 등록 (끄면 /일·/task만)`) |
| #267 | Per-bot token section labels and the "cannot decide approvals" note | `+ set('peerTokensTitleText', '봇별 API 토큰', 'Per-bot API tokens')`, `+ set('peerTokensNote', '봇별 토큰은 승인 결정(인간 전용)에 사용할 수 없으며, …')` |

None of the drift rows in 2.1 appear in the diffs of #263, #265, #266, #267 or #268 (checked with `gh pr diff <n> | rg` on each string). Rows marked "after #265 merges" share a file with that PR, so wait to avoid merge conflicts.

Note on #267 wording: the note says `승인 결정(인간 전용)`. Under this glossary prefer `승인(사람만 가능)`; fix in a later wave, not inside #267.

### 2.3 Em dash (`—`) counts

Counted with `rg -o '—' <file> | wc -l`. "In `t()`" = matches of `t('…—…'` (single-quoted KO strings only, so it is a lower bound). Totals include code comments and empty-value placeholders.

UI files:

| File | Total `—` | In `t()` KO strings |
|---|---:|---:|
| `web/dashboard/js/17-inspector-snippets.js` | 28 | 7 |
| `web/dashboard/js/20-onboarding-guide.js` | 24 | 7 |
| `web/dashboard/markup/00-shell-board-schedule.html` | 18 | 0 |
| `web/dashboard/js/80-schedule-timeline-a.js` | 15 | 0 |
| `web/dashboard/js/50-pwa-voice-livekit.js` | 14 | 4 |
| `web/dashboard/js/33-messenger-bot-panel-trace.js` | 11 | 0 |
| `web/dashboard/js/55-telephony-sms.js` | 10 | 5 |
| `web/dashboard/js/15-topology-sse.js` | 8 | 2 |
| `web/dashboard/js/37-messenger-composer.js` | 8 | 2 |
| `web/dashboard/markup/10-dialogs-core.html` | 8 | 0 |
| `web/dashboard/js/00-i18n-pure-helpers-a.js` | 7 | 0 |
| `web/dashboard/js/65-ux-r3-r10-b.js` | 7 | 0 |
| `web/dashboard/js/35-messenger-visuals.js` | 6 | 2 |
| `web/dashboard/js/60-ux-r3-r10-a.js` | 6 | 2 |
| `web/dashboard/js/05-pure-helpers-b.js` | 5 | 0 |
| `web/dashboard/js/32-messenger-room-controls.js` | 4 | 1 |
| `web/dashboard/js/10-topology-canvas-a.js` | 3 | 1 |
| `web/dashboard/js/85-schedule-agenda-inspector.js` | 2 | 0 |
| `web/dashboard/markup/20-dialogs-chat-drawers.html` | 2 | 0 |
| `web/dashboard/js/40-board-routing.js` | 1 | 0 |
| `broker/mcp_oauth.ts` | 0 | 0 |

Docs (`docs/plans/` and `docs/superpowers/`: 0):

| File | Total `—` |
|---|---:|
| `docs/PLAY_STORE_RELEASE.md` | 15 |
| `docs/PRIVACY_POLICY.md` | 15 |
| `docs/storage-and-backup.md` | 11 |
| `docs/muse-setup-prompt.md` | 10 |
| `docs/bb-architecture-roadmap.md` | 8 |
| `docs/hermes-bot.md`, `docs/install.md`, `docs/ollama-openwebui.md`, `docs/troubleshooting.md`, `docs/vm-wake-watchdog.md` | 6 each |
| `docs/coolify.md`, `docs/local-hub.md`, `docs/security-hardening.md`, `docs/telephony-mcp-bridge.md` | 4 each |
| `docs/quickstart-60s.md` | 3 |
| `docs/gates/architecture-gate.md` | 2 |
| `docs/gates/ui-gate.md` | 1 |

Highest-visibility em dashes in UI copy (fix in W4 with `·` or `:`):

| File:Line | Observed string | Recommended |
|---|---|---|
| `web/dashboard/js/20-onboarding-guide.js:1379` · `:1380` | `☁️ 클라우드 봇 — 그록봇 (GrokBot)`, `☁️ 클라우드 봇 — 뮤즈 (Muse)` | `☁️ 클라우드 봇 · 그록봇 (GrokBot)` |
| `web/dashboard/js/20-onboarding-guide.js:1382`–`:1385` | `고급 · API 직접 연동 — xAI Grok API` … | `고급 · API 직접 연동: xAI Grok API` |
| `web/dashboard/js/17-inspector-snippets.js:264` · `:799` | `연결 대기 중 — 아래 프롬프트를 봇 대화창에 붙여넣으세요` | `연결 대기 중 · 아래 프롬프트를 봇 대화창에 붙여넣으세요` |
| `web/dashboard/js/37-messenger-composer.js:1693` | `📡 오프라인 상태 — 발신 대기열에 저장했습니다` | `📡 오프라인 · 발신 대기열에 저장했습니다` |
| `web/dashboard/js/15-topology-sse.js:508` and `web/dashboard/js/50-pwa-voice-livekit.js:1242` | `저장됨 — 변경 시에만 입력` | `저장됨 · 바꿀 때만 입력` |
| `web/dashboard/js/60-ux-r3-r10-a.js:944` | `체크리스트 저장 실패 — 변경을 되돌렸습니다` | `체크리스트 저장 실패: 변경을 되돌렸습니다` |
| `web/dashboard/js/55-telephony-sms.js:45` | `아직 키가 없습니다 — 켜면 자동으로 발급됩니다` | `아직 키가 없습니다 · 켜면 자동으로 발급됩니다` |

Allowed exception: a lone `—` as an empty-value placeholder (for example `web/dashboard/markup/00-shell-board-schedule.html:419` `<div id="schedRangeLabel" …>—</div>`, `:545` `schedInspTime …>—`). Keep those; they are not sentences.

## 3. Copy style rules (for future PRs)

1. Short, plain Korean and English. One idea per label.
2. No internal jargon in Simple mode (the UI labels 루틴 / Routine are fine): `peer`, `broker`, `SSE`, `ID`, `Inspector`, `schedule-series` appear only in Advanced mode, diagnostics, CLI snippets or code.
3. No em dash (`—`) in new UI copy. Use `·` to join items and `:` before an explanation. A lone `—` placeholder for "no value" is allowed.
4. One action = one verb across buttons, menus and toasts:
   - 승인 / Approve, 거절 / Reject (not 반려, 거부, Deny)
   - 복사 / Copy, 숨기기 / Hide, 다시 보이기 / Restore, 추가 / Add, 저장 / Save
   - Toast echoes the button verb: button `숨기기` → toast `…숨겼습니다.`
5. No duplicate menu entries. `허브봇 설정` is the only entry for HubBot model/provider settings; `AI 두뇌` must not return.
6. KO and EN must say the same thing (bad: `'현재 토큰 복사', 'Copy Hub Token'`).
7. English uses sentence case for labels and buttons (`Copy hub token`, not `Copy Hub Token`). Product names keep their case (`HubBot`, `OpenHubBot`).
8. When a duplicated string lives in two files (for example `결정·막힘` in `20-onboarding-guide.js` and `65-ux-r3-r10-b.js`), fix both in the same PR.
9. New terms: add them to the table in section 1 in the same PR that introduces them.

## Re-check

Run from the repo root before acting on any row:

```sh
S=(web/dashboard/js web/dashboard/markup broker/mcp_oauth.ts)
rg -n 'AI 두뇌|피어|브로커|업무방|업무 주제|결정·막힘|반려|시크릿 볼트|봇 인스펙터|심플 모드|현재 토큰 복사' "${S[@]}"
rg -n '태스크' docs
for f in $(rg -l '—' "${S[@]}" docs); do printf '%s %s\n' "$f" "$(rg -o '—' "$f" | wc -l)"; done
```
