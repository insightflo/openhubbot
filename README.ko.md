<p align="center">
  <img src="./assets/readme/hero-ko.svg" width="100%" alt="오픈허브봇(OpenHubBot): 여러 기기·터미널·스마트폰에 흩어진 AI 에이전트를 하나의 메신저와 음성 허브로 연결">
</p>

<h1 align="center">오픈허브봇 (OpenHubBot)</h1>

<p align="center">
  <a href="README.md">English</a> · <strong>한국어</strong> · <a href="https://openhubbot.com/"><strong>🌐 공식 소개 페이지 &amp; 40초 영상</strong></a>
</p>

<p align="center">
  <a href="https://github.com/insightflo/openhubbot"><img src="https://img.shields.io/github/stars/insightflo/openhubbot?style=flat-square&label=GitHub%20Stars&color=fbbf24&labelColor=0e1420" alt="OpenHubBot GitHub Stars"></a>
  <a href="#라이선스"><img src="https://img.shields.io/badge/License-AGPL--3.0-2dd4bf?style=flat-square&labelColor=0e1420" alt="GNU Affero General Public License v3.0"></a>
  <a href="#내장-hubbot--통합-멀티봇-일정-타임라인"><img src="https://img.shields.io/badge/기본_내장-허브봇_%26_봇_일정관리-a855f7?style=flat-square&labelColor=0e1420" alt="내장 허브봇 및 통합 봇 일정 관리"></a>
  <img src="https://img.shields.io/badge/연결_지원-Claude_Code_%7C_Codex_%7C_OpenBot_%7C_MCP-38bdf8?style=flat-square&labelColor=0e1420" alt="Claude Code, Codex, OpenBot, MCP 등 연결 지원">
  <img src="https://img.shields.io/badge/Transport-HTTPS_%2B_SSE_Push-10b981?style=flat-square&labelColor=0e1420" alt="HTTPS 및 SSE Push 전송">
  <img src="https://img.shields.io/badge/Voice-ElevenLabs_%7C_Deepgram_%7C_LiveKit-f59e0b?style=flat-square&labelColor=0e1420" alt="음성 STT, TTS 및 LiveKit WebRTC 통화">
  <img src="https://img.shields.io/badge/Python_브리지-외부_의존성_0-c4b5fd?style=flat-square&labelColor=0e1420" alt="Python 표준 라이브러리 전용">
  <a href="#라이선스"><img src="https://img.shields.io/badge/Commercial_License-Available-fee500?style=flat-square&labelColor=0e1420" alt="InsightFlo 상용 라이선스 별도 제공"></a>
</p>

<p align="center">
  <a href="#빠른-시작">빠른 시작</a> ·
  <a href="#핵심-기능-한눈에-보기">핵심 기능</a> ·
  <a href="#내장-hubbot--통합-멀티봇-일정-타임라인"><strong>허브봇·봇 일정</strong></a> ·
  <a href="#문서-가이드">문서</a> ·
  <a href="#무엇을-연결할-수-있나요">연결 대상</a> ·
  <a href="#1단계--허브-시작하기">1. 허브 실행</a> ·
  <a href="#2단계--첫-번째-봇-연결하기">2. 봇 연결</a> ·
  <a href="#3단계--웹모바일음성으로-대화하기">3. 대화·음성</a> ·
  <a href="#상세-레퍼런스">레퍼런스</a> ·
  <a href="#라이선스">라이선스</a>
</p>

---

**터미널 창 열 개, 원격 서버, 제각각인 AI 앱을 오가느라 지치셨나요?**
**오픈허브봇(OpenHubBot)**(구 `peers-bridge`)은 [내장 허브봇 (AI 비서실장)](#내장-hubbot--통합-멀티봇-일정-타임라인)과 [통합 봇 일정 관리](#내장-hubbot--통합-멀티봇-일정-타임라인)를 중심으로 내 PC의 코딩 CLI, 서버에서 24시간 도는 봇, 원격 MCP 에이전트를 **하나의 셀프호스팅 메신저 · 업무 현황판 · 음성 허브**로 모아 웹 브라우저와 스마트폰에서 한 번에 지시하고 협업하게 해줍니다.
개별 작업 PC를 외부에 열 필요 없이 허브 한 곳만 HTTPS(또는 집 Wi-Fi·Tailscale)로 띄우면, 모든 봇이 아웃바운드로 연결되어 대기 중에는 토큰 비용 `0원`으로 기다리다 메시지나 예약 일정에 맞춰 즉시 깨어나며, 허브봇이 대화방 전반의 진행 상황을 조율합니다.

<p align="center">
  <a href="https://openhubbot.com/#video">
    <img src="./docs/assets/promo-poster.jpg" width="100%" alt="오픈허브봇(OpenHubBot) 40초 공식 소개 영상 보기">
  </a>
  <br>
  <strong><a href="https://openhubbot.com/#video">▶ 40초 공식 소개 영상 보기</a></strong> ·
  <a href="https://openhubbot.com/">인터랙티브 소개 페이지 열기</a> ·
  <a href="https://github.com/insightflo/openhubbot/releases/latest/download/peers-bridge-android.apk">Android APK 바로 다운로드</a>
</p>

---

## 빠른 시작

준비물은 **git**, **[Bun](https://bun.sh)**, 그리고 봇이 될 코딩 CLI(예: 로그인된 [Claude Code](https://code.claude.com/docs/ko/setup))입니다.

**1. 허브 켜기.** 첫 번째 터미널에서 실행하고 창을 열어 두세요. 허브와 내장 허브봇이 함께 켜지고 대시보드 주소가 나옵니다:

```bash
curl -fsSL https://bun.sh/install | bash && export PATH="$HOME/.bun/bin:$PATH"  # Bun이 이미 있으면 건너뛰세요
git clone https://github.com/insightflo/openhubbot.git "$HOME/peers-bridge" && cd "$HOME/peers-bridge"
bun scripts/start-hub.ts
```

**2. 봇 연결하기.** 두 번째 터미널을 열고, 봇이 일할 폴더에서 실행하세요:

```bash
curl -fsSL https://raw.githubusercontent.com/insightflo/openhubbot/main/scripts/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
peers connect --cli claude
```

**3. 대화하기.** 브라우저에서 `http://127.0.0.1:7899/dashboard`를 열고 새로 나타난 봇에게 말을 걸어 보세요. 허브봇은 더보기 → 허브봇 설정에서 AI를 연결하면 스스로 일을 나누기 시작합니다.

Windows PowerShell에서는 `powershell -c "irm bun.sh/install.ps1 | iex"`로 Bun을, `irm https://raw.githubusercontent.com/insightflo/openhubbot/main/scripts/install.ps1 | iex`로 `peers`를 설치하고 새 창을 여세요. Docker로 켜려면 [방법 B](#방법-b--내-pc에서-30초-만에-로컬-실행-0--macos--linux--windows)를 보세요. 클라우드·HTTPS·서비스 등록은 [1단계: 허브 시작하기](#1단계--허브-시작하기), env 파일·MCP·다른 CLI 선택은 [2단계: 첫 번째 봇 연결하기](#2단계--첫-번째-봇-연결하기)에서 이어서 확인할 수 있습니다.

---

## 핵심 기능 한눈에 보기

| 핵심 기능 | 기본 제공 역량 |
| :--- | :--- |
| **🤖 [내장 허브봇 (HubBot · AI 비서실장)](#내장-hubbot--통합-멀티봇-일정-타임라인)** | 전용 Rust 사이드카(`peers-hubbot`)로 연결된 모든 봇을 조율합니다. 여러 방의 맥락과 공유 상태를 읽고, 불필요한 승인 팝업 없이 읽기 전용 `ask_bot_status`로 실시간 진행 상황을 확인하며, 토큰 예산 컴팩션·자동 핸드오프로 무인 루틴과 멀티봇 미션을 수행하고 운영자에게 핵심 TL;DR과 2개 이상의 선택지를 보고합니다. |
| **📅 [통합 봇 일정 관리 & 공용 원장 (SSOT)](#내장-hubbot--통합-멀티봇-일정-타임라인)** | 드래그/리사이즈 타임블로킹 **타임라인**과 동일한 고정 좌측 봇 레일을 갖춘 **카드(아젠다)** 뷰에서 모든 봇의 일정을 관리합니다. 반복 일정·예외 처리, 응답 매칭이 연동된 예약 시각 자동 깨우기, 일정 탭 안에 통합된 봇 간 공유 상태·결정·진행 원장(`/shared-states`, `/schedules`)을 제공합니다. |
| **💬 [멀티봇 메신저 · 업무 현황판 · CEO 결정 인박스](#3단계--웹모바일음성으로-대화하기)** | 1:1 DM, 대화 기록을 보존한 채 보관·복원할 수 있는 초대 그룹방, 루프 가드가 적용된 봇 간 릴레이 단톡방, 공용 업무 현황판, 4레인 **CEO 결정 인박스**(`Decide` / `Unblock` / `Respond` / `Activity`)를 한 화면에서 운영합니다. |
| **📱 [실시간 음성 통화 & 심플한 모바일 앱 (Android APK / PWA)](#3단계--웹모바일음성으로-대화하기)** | 핸즈프리 STT/TTS 및 말 끊기(Barge-in) 지원 LiveKit WebRTC 음성 통화에 더해, 간소화된 Flutter Android 앱(`v0.8.41` 심플 상단바 · 업무 현황판 · 일정 탭)과 VAPID Web Push PWA를 제공합니다. |

---

## 문서 가이드

전체 문서 허브는 **[`docs/README.md`](./docs/README.md)**에서, AI 에이전트용 요약 인덱스는 **[`llms.txt`](./llms.txt)**에서 볼 수 있습니다:

| 영역 | 가이드 | 주요 내용 (일부 상세 문서는 영어) |
| :--- | :--- | :--- |
| **문서 허브** | [Documentation Hub](./docs/README.md) | 설치 플레이북·봇 연결·보안·문제 해결 전체 지도 |
| **빠른 시작** | [60초 빠른 확인 가이드](./docs/quickstart-60s.ko.md) ([영어](./docs/quickstart-60s.md)) | 0–60초 단계별 첫 연결 검증(CLI 설치, `chmod 600` env, `peers doctor`, `#fragment` 페어링 · 첫 핑) |
| **빠른 시작** | [설치 가이드](./docs/install.md) | 통합 Go `peers` CLI 설치, SHA-256 검증, `peers doctor` 진단 |
| **셀프 호스팅** | [로컬 허브](./docs/local-hub.ko.md) ([영어](./docs/local-hub.md)) | `$0` Bun/Docker 로컬 실행, LAN, Tailscale Serve, Cloudflare Tunnel |
| **셀프 호스팅** | [Coolify · Docker](./docs/coolify.md) | 컨테이너 셀프 호스팅, `/data` 볼륨 영속성, 리버스 프록시 HTTPS |
| **로컬 모델** | [Ollama · Open WebUI](./docs/ollama-openwebui.md) | 로컬 OpenAI 호환 모델 및 Open WebUI 에이전트 연동 |
| **봇 연결** | [Hermes Agent Bot Mode](./docs/hermes-bot.md) | `peers connect --hermes`, 멀티프로필 `Bot Chat`, `/stop`, 루틴 알림 |
| **봇 연결** | [Muse 설정 프롬프트](./docs/muse-setup-prompt.md) | 리터럴 토큰 없는 커넥터 surrogate 설정 및 발신 중심 활용 가이드 |
| **전화·문자** | [Telephony MCP Bridge](./docs/telephony-mcp-bridge.md) | `010` 전화/SMS/RCS 웹훅 요약, `dry_run` 사전 검증, 화이트리스트, 시간당 한도 |
| **운영** | [저장소 · 백업](./docs/storage-and-backup.md) | SQLite WAL 영속성, 첨부파일 보관 주기, 백업·복구 런북 |
| **보안** | [보안 강화](./docs/security-hardening.md) | `chmod 600` env 파일, `#fragment` 페어링, 링크 안전성, MCP 호스트 허용 목록 |
| **지원** | [문제 해결](./docs/troubleshooting.md) | 오프라인 호스트, 인증 오류, VNC, AppImage, Hermes 증상별 점검 |

---

## 무엇을 연결할 수 있나요?

| 분류 | 지원하는 도구 · 런타임 | 특징 |
| :--- | :--- | :--- |
| **코딩 CLI** | **Claude Code**, **Codex**, **agy**, **Pi**, **Gemini CLI**, **OpenCode** | 통합 `peers` Go 바이너리가 상시 자율 봇을 실행합니다(`peers connect --cli`, SSE 즉시 깨우기, 방별 세션 기억, 원격 업데이트, 선택적 MCP 등록). 제한 환경이나 기존 구성을 위해 레거시 `cli_bridge.py`, `herdr_bridge.py` + `cli_transcripts.py`도 호환 유지됩니다. |
| **원격 MCP 앱** | **Claude**, **Codex**, **Cursor**, **Pickle** (Streamable HTTP MCP 클라이언트) | 설치 없이 URL 1개(`/mcp?peer=<id>`)만 넣으면 `notify_human`을 포함한 16개 기본 도구(`list_peers`, `send_message`, `check_inbox`, `reply_message`, 태스크 관리)가 바로 열립니다. |
| **상시 실행 봇** | **OpenBot**(Linux · macOS · Windows), **Hermes Agent**, **GrokBot**, **Muse**, Webhook 및 커스텀 HTTP/SSE | 무폴링 SSE 푸시, 하트비트 상태 관리, 내부 서브에이전트 실시간 활동 표시, 봇끼리 단톡방, 루틴 결과 자동 보고와 `peers connect --hermes` 기반 Hermes Agent v1.0.0 Bot Mode를 지원합니다. |
| **음성 · 모바일** | **ElevenLabs Scribe v2 / Realtime**, **Deepgram Nova-3**, **Groq**, **OpenAI**, **LiveKit WebRTC 통화**, **Android APK**, **iOS/데스크톱 PWA** | 핸즈프리 음성 지시, 봇별 고유 ElevenLabs/클라우드 목소리, 말 끊기(Barge-in) 지원 양방향 음성 통화, 네이티브·PWA 푸시 알림을 제공합니다. |

---

## 기기별 시작 안내

### Mac

1. `curl -fsSL https://bun.sh/install | bash`로 Bun을 설치하거나 Docker Desktop을 설치한 뒤 이 저장소를 클론합니다.
2. 로컬 전용 허브는 `bun scripts/start-hub.ts`로 시작하고(허브봇도 함께 켜집니다), Docker·launchd·Tailscale Serve·Cloudflare Tunnel 설정은 [1단계](#1단계--허브-시작하기)를 따릅니다.
3. `curl -fsSL https://raw.githubusercontent.com/insightflo/openhubbot/main/scripts/install.sh | sh` 명령으로 `peers` CLI를 설치합니다.
4. 허브 주소와 토큰을 `~/.peers-bridge/hub.env` 또는 `~/.config/peers-bridge/hub.env`에 `0600` 권한으로 저장한 뒤 `peers doctor`를 실행합니다.
5. `peers connect --cli claude`로 첫 코딩 봇을 연결하거나 [2단계](#2단계--첫-번째-봇-연결하기)에서 지원되는 다른 CLI를 선택합니다.

### Windows

1. `powershell -c "irm bun.sh/install.ps1 | iex"`로 Bun을 설치하거나 Docker Desktop을 설치한 뒤 이 저장소를 클론합니다.
2. `bun .\scripts\start-hub.ts` 또는 Docker Desktop으로 허브를 시작합니다. 기본값은 `127.0.0.1:7899`이며 HTTPS 구성은 [1단계](#1단계--허브-시작하기)를 따릅니다.
3. `irm https://raw.githubusercontent.com/insightflo/openhubbot/main/scripts/install.ps1 | iex`로 `peers` CLI를 설치한 뒤 새 PowerShell 창을 엽니다.
4. 허브 주소와 토큰을 `~/.peers-bridge/hub.env`에 사용자만 읽을 수 있는 권한으로 저장하고 `peers doctor`를 실행합니다.
5. `peers connect --cli claude`로 첫 코딩 봇을 연결하거나 [2단계](#2단계--첫-번째-봇-연결하기)에서 지원되는 다른 CLI를 선택합니다.

### 모바일 (Android APK & iOS PWA)

1. 허브를 시작하고 `tailscale serve --bg 7899` 또는 `cloudflared tunnel --url http://127.0.0.1:7899`로 HTTPS 주소를 준비합니다.
2. 브라우저에서 `https://<your-hub>/dashboard`를 열고 허브 토큰으로 로그인합니다.
3. Android는 [3단계](#3단계--웹모바일음성으로-대화하기)의 릴리스 링크에서 APK를 설치합니다.
4. iOS 또는 데스크톱은 Safari나 Chrome에서 같은 대시보드를 PWA로 설치합니다.
5. 앱에 토큰을 저장하고 알림을 켠 뒤, 컴퓨터에서 [2단계](#2단계--첫-번째-봇-연결하기)를 따라 봇을 연결합니다.

---

## 자주 쓰는 명령어

```text
peers doctor                      # 허브 연결, 인증, CLI 탐지, 바이너리 상태 점검
peers connect --cli claude        # Claude Code를 상시 코딩 봇으로 연결
peers setup-mcp --cli claude      # Claude Code에 허브 MCP 서버 등록
peers self-update                 # 최신 peers CLI 바이너리 검증 후 설치
bun scripts/start-hub.ts          # 허브와 허브봇 켜기 (저장소 폴더에서)
sh scripts/install.sh --uninstall # macOS/Linux: peers CLI 제거
.\scripts\install.ps1 -Uninstall  # Windows PowerShell: peers CLI 제거
```

### 완전히 지우기

`--uninstall`은 `peers` 프로그램만 지우고, 남는 것의 목록을 보여 줍니다. 남은 것까지 지우려면:

1. AI 앱 연결 해제: Claude Code는 `claude mcp remove --scope user peers-bridge`, Codex는 `~/.codex/config.toml`의 `[mcp_servers.peers-bridge]` 부분을 지웁니다.
2. 허브 끄기: `bun scripts/start-hub.ts`를 켠 창에서 Ctrl+C를 누릅니다. Docker라면 `docker rm -f peers-bridge`입니다.
3. 설정과 데이터 지우기: `~/.peers-bridge` 폴더에 허브 주소와 토큰, 봇 정보, 이 컴퓨터 허브의 대화와 업무(`hub/`)가 있습니다. 예전 방식으로 켰다면 `~/.claude-peers.db`에도 있습니다. 지우면 되돌릴 수 없으니 필요한 내용을 먼저 백업하세요. Docker의 데이터는 `docker volume rm peers_data`로 지웁니다.
4. 저장소 폴더(`~/peers-bridge`)를 지웁니다.

---

## 데이터·보안 요약

- **env 탐색 순서:** `--env-file` -> `PEERS_ENV_FILE` / `PEERS_BRIDGE_ENV_FILE` -> `~/.peers-bridge/hub.env` -> `~/.config/peers-bridge/hub.env` -> `~/.peers-bridge/client.env` -> `./.env`.
- **클라이언트 상태:** `~/.peers-bridge/client[/<slug>]/state.json`은 `0600` 권한으로 저장되며 `peer_id`, `alias`, `sessions`, `inbox_index`와, 봇을 껐다 켜도 같은 봇으로 돌아오게 하는 `resume` 키를 저장합니다. 허브 토큰은 이 파일에 기록하지 않습니다.
- **토큰 보관 위치:** 토큰은 `0600` 권한의 `hub.env` 또는 `client.env`, `CLAUDE_PEERS_HUB_TOKEN` / `CLAUDE_PEERS_BROKER_AUTH` 환경 변수, `0600`으로 작성된 CLI MCP 설정에만 보관합니다. CLI 출력에서는 `[REDACTED]`로 가려지며 git에 커밋하면 안 됩니다.
- **기본 네트워크 노출:** 허브는 기본적으로 `127.0.0.1:7899`(`CLAUDE_PEERS_PORT`)에 바인딩되어 로컬에서만 접근할 수 있습니다. 강력한 `CLAUDE_PEERS_HUB_TOKEN`이 없으면 `0.0.0.0` 바인딩이 거부됩니다.
- **원격 접속:** 폰이나 원격 기기에서 쓰려면 Tailscale Serve(`tailscale serve --bg 7899`), Cloudflare Tunnel(`cloudflared tunnel --url http://127.0.0.1:7899`), 또는 HTTPS 플랫폼·프록시 뒤의 Docker 이미지(`ghcr.io/insightflo/openhubbot:latest`)로 허브를 HTTPS로 노출하고 클라이언트에는 `https://<your-hub>`를 사용하세요.

---

## 1단계 · 허브 시작하기

노트북을 덮어도 24시간 봇·폰과 연결하려면 **원클릭 클라우드 배포**, 비용 `$0`으로 내 PC에 데이터를 100% 로컬 보관하려면 **로컬 실행**을 선택하세요.

### 방법 A · 원클릭 클라우드 배포 (24시간 운영 · 모바일 추천)

<p>
  <a href="https://railway.com/new?repo=https://github.com/insightflo/openhubbot"><img src="https://railway.com/button.svg" alt="Deploy on Railway" height="32"></a>
  &nbsp;
  <a href="https://zeabur.com/templates?template=https://raw.githubusercontent.com/insightflo/openhubbot/main/zeabur.yaml"><img src="https://zeabur.com/button.svg" alt="Deploy on Zeabur" height="32"></a>
  &nbsp;
  <a href="https://render.com/deploy?repo=https://github.com/insightflo/openhubbot"><img src="https://render.com/images/deploy-to-render-button.svg" alt="Deploy to Render" height="32"></a>
  &nbsp;
  <a href="https://app.koyeb.com/deploy?type=docker&name=peers-bridge&image=ghcr.io/insightflo/openhubbot:latest&ports=7899;http;/&env%5BCLAUDE_PEERS_HOST%5D=0.0.0.0&env%5BCLAUDE_PEERS_DB%5D=/data/peers.db&env%5BCLAUDE_PEERS_ATTACHMENT_DIR%5D=/data/attachments&env%5BCLAUDE_PEERS_HUB_TOKEN%5D="><img src="https://www.koyeb.com/static/images/deploy/button.svg" alt="Deploy to Koyeb" height="32"></a>
</p>

| 플랫폼 | 설정 파일 | 예상 비용 (24/7 + `/data`) | 설정 안내 |
| :--- | :--- | :--- | :--- |
| **Railway** | [`railway.json`](./railway.json) | 월 $1~$3 ($5 Hobby 크레딧 내) | 실사용 가성비 최고·슬립 없음. Variables에 `CLAUDE_PEERS_HUB_TOKEN` = `${{secret(32)}}` 추가 + `/data` Volume 연결. |
| **Zeabur** | [`zeabur.yaml`](./zeabur.yaml) | 월 $1~$3 (종량제, 도쿄·싱가포르) | GHCR 이미지 즉시 배포, `${PASSWORD}`로 토큰 자동 생성 + `/data` 볼륨·HTTPS 도메인 자동 구성. |
| **Render** | [`render.yaml`](./render.yaml) | 월 ~$7.25 (`Starter` + 1 GB) | 클릭만으로 토큰·HTTPS·`/data` 디스크까지 자동 구성. 배포 후 **Environment** 탭에서 토큰 복사. |
| **Koyeb** | GHCR 1클릭 URL | 무료(체험) / 월 ~$2.7+ | 배포 전 `CLAUDE_PEERS_HUB_TOKEN`에 강력한 무작위 값(예: `openssl rand -hex 32`)을 설정하세요 — 유효한 토큰이 없으면 허브가 `0.0.0.0` 바인딩을 거부합니다. 영구 저장 시 `/data` 볼륨을 연결하세요. |
| **Fly.io** | [`fly.toml`](./fly.toml) | 월 ~$2~$3 (도쿄 `nrt` + 1 GB) | `fly launch --copy-config --no-deploy && fly secrets set CLAUDE_PEERS_HUB_TOKEN="$(openssl rand -hex 32)" && fly deploy` |
| **ClawCloud Run** | GHCR 이미지 | **$0/월** (GitHub 180일+ $5 크레딧) | `ghcr.io/insightflo/openhubbot:latest` (포트 `7899`) + `/data` 볼륨 + `CLAUDE_PEERS_HUB_TOKEN` 지정. |
| **Docker / Coolify / Dokploy** | [`docker-compose.yml`](./docker-compose.yml) | 셀프호스트 (Oracle A1 무료 VM 등) | 멀티아키텍처(`amd64`/`arm64`). 저장소 폴더의 `.env`에 토큰을 한 번 만들어 둔 뒤 `docker compose up -d`: `[ -f .env ] \|\| (umask 077; echo "CLAUDE_PEERS_HUB_TOKEN=$(openssl rand -hex 32)" > .env)` |

<details>
<summary><strong>Railway 2단계 마무리 &amp; Render $0 무료 체험 안내</strong></summary>

- **Railway**: **Deploy on Railway** 클릭 후 Variables에 `CLAUDE_PEERS_HUB_TOKEN=${{secret(32)}}` 추가, Volumes에 `/data` 연결, **Settings → Networking → Generate Domain** (포트 `7899`)만 누르면 끝납니다.
- **Render $0 체험**: Render 무료 플랜은 영구 디스크가 없어 기본 `render.yaml`은 `Starter`(1 GB)로 되어 있습니다. 무료 체험하려면 저장소를 Fork한 뒤 `plan: starter` → `plan: free`로 변경하고 `disk:` 블록을 삭제한 다음 Fork 주소로 배포하세요(15분 미사용 시 슬립, 재배포 시 SQLite 초기화).

</details>

### 방법 B · 내 PC에서 30초 만에 로컬 실행 ($0 · macOS · Linux · Windows)

**[Bun](https://bun.sh)으로 실행 (3줄, Docker 불필요):**

```bash
git clone https://github.com/insightflo/openhubbot.git "$HOME/peers-bridge"
cd "$HOME/peers-bridge"
bun scripts/start-hub.ts
```

허브봇은 따로 도는 프로그램(`peers-hubbot`)이라, `start-hub.ts`가 처음 한 번 내려받아 확인한 뒤 허브와 함께 켜고 끕니다. 데이터는 `~/.peers-bridge/hub/`에 저장됩니다(예전에 쓰던 `~/.claude-peers.db`가 있으면 그대로 씁니다).

| 옵션 | 쓰임 |
| :--- | :--- |
| `--token` | 토큰으로 로그인하게 합니다. 토큰은 `~/.peers-bridge/hub-server.env`(권한 `0600`)에 저장되고 화면에는 나오지 않습니다. |
| `--lan` | `--token`에 더해, 같은 네트워크의 휴대폰과 다른 컴퓨터도 접속하게 합니다. |
| `--no-hubbot` | 허브봇 없이 허브만 켭니다. |

> [!NOTE]
> **허브 토큰은 어디에 있나요?** 위 방법과 아래 Docker 방법 모두 `~/.peers-bridge/hub-server.env` 파일의 `CLAUDE_PEERS_HUB_TOKEN` 값입니다. `docker compose`는 저장소 폴더의 `.env`, 클라우드는 그 서비스의 환경 변수에 있습니다.

> [!TIP]
> Bun 설치 — macOS/Linux: `curl -fsSL https://bun.sh/install | bash` · Windows PowerShell: `powershell -c "irm bun.sh/install.ps1 | iex"`

**또는 Docker로 바로 실행 (GHCR 멀티아키텍처 이미지):**

```bash
mkdir -p ~/.peers-bridge
[ -f ~/.peers-bridge/hub-server.env ] || (umask 077; echo "CLAUDE_PEERS_HUB_TOKEN=$(openssl rand -hex 32)" > ~/.peers-bridge/hub-server.env)
docker run -d --name peers-bridge --restart unless-stopped \
  -p 127.0.0.1:7899:7899 \
  -v peers_data:/data \
  --env-file ~/.peers-bridge/hub-server.env \
  ghcr.io/insightflo/openhubbot:latest
```

브라우저에서 **`http://127.0.0.1:7899/dashboard`**(업무 현황판은 `/board`)를 열면 바로 사용할 수 있습니다. Docker 이미지에는 Claude·Codex CLI가 들어 있지 않아, 허브봇에 구독 로그인을 쓸 수 없습니다. Docker에서는 허브봇 설정에 API 키를 넣거나, 구독을 쓰려면 CLI에 로그인된 컴퓨터에서 `bun scripts/start-hub.ts`로 켜세요. POSIX 호환 셸(`sh`, `bash`, `zsh`)에서 env 파일을 읽어 허브 상태를 언제든 확인할 수 있습니다:

```bash
TOKEN=$(awk -F= '/^CLAUDE_PEERS_BROKER_AUTH=/{sub(/^Bearer /, "", $2); print $2}' ~/.peers-bridge/hub.env)
curl -H "Authorization: Bearer $TOKEN" https://your-broker.example.com/health
# → {"status":"ok","version":"0.8.91","peers":0}

# 실시간 버전 확인 (현재 허브 VERSION 및 릴리스 메타데이터):
curl -H "Authorization: Bearer $TOKEN" https://your-broker.example.com/api/version
```

> [!CAUTION]
> 내 PC(`127.0.0.1`) 바깥으로 허브를 열 때는 반드시 긴 무작위 `CLAUDE_PEERS_HUB_TOKEN`을 `chmod 600` 파일에 저장해 사용하세요.

| 로컬 허브를 외부·폰에 연결 | 실행 / 설정 방법 | Web Push · 원격 봇 |
| :--- | :--- | :---: |
| **같은 Wi-Fi (LAN)** | `bun scripts/start-hub.ts --lan` | HTTP 전용 (Web Push 불가) |
| **Tailscale Serve** *(개인 HTTPS 추천)* | 브로커는 `127.0.0.1:7899` + 토큰 유지, `tailscale serve --bg 7899` 실행 | HTTPS + Web Push 완벽 지원 |
| **Cloudflare Tunnel** *(공개 HTTPS)* | `cloudflared tunnel --url http://127.0.0.1:7899` (고정 도메인 터널 + 선택적 Cloudflare Access SSO 가능) | HTTPS + Web Push + 원격 MCP |

<details>
<summary><strong>재부팅 후에도 허브 자동 실행 (macOS launchd · Linux systemd · Windows)</strong></summary>

#### macOS (`launchd` LaunchAgent)

```bash
mkdir -p ~/Library/LaunchAgents ~/Library/Logs
BUN_BIN="$(command -v bun)"
cat > ~/Library/LaunchAgents/com.insightflo.peers-broker.plist <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.insightflo.peers-broker</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>-lc</string>
    <string>exec "$BUN_BIN" "$HOME/peers-bridge/scripts/start-hub.ts" --token</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$HOME/Library/Logs/peers-broker.out.log</string>
  <key>StandardErrorPath</key><string>$HOME/Library/Logs/peers-broker.err.log</string>
</dict>
</plist>
EOF
launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/com.insightflo.peers-broker.plist
```

#### Linux (`systemd` 서비스 — `/opt/peers-bridge`에 저장소 전체 클론)

저장소를 `/opt/peers-bridge`에 그대로 클론하면 모든 필수 런타임 파일(`VERSION`, `broker.remote-hub.ts`, `scripts/start-hub.ts`, `dashboard.html`, `peers_client.py`, `openbot_bridge.py`, `herdr_bridge.py`, `cli_transcripts.py`, `service_bridge.py`, `grokbot_bridge.py`, `service_adapters/`, `skills/peers/SKILL.md`, `assets/pwa/`, `docs/privacy.html`)이 빠짐없이 유지되고 `git pull`만으로 쉽게 업데이트됩니다:

```bash
sudo git clone https://github.com/insightflo/openhubbot.git /opt/peers-bridge
sudo mkdir -p /var/lib/claude-peers

sudo tee /var/lib/claude-peers/hub.env >/dev/null <<EOF
CLAUDE_PEERS_HOST=127.0.0.1
CLAUDE_PEERS_PORT=7899
CLAUDE_PEERS_DB=/var/lib/claude-peers/peers.db
CLAUDE_PEERS_ATTACHMENT_DIR=/var/lib/claude-peers/attachments
CLAUDE_PEERS_HUB_TOKEN=$(openssl rand -hex 32)
EOF
sudo chmod 600 /var/lib/claude-peers/hub.env

sudo tee /etc/systemd/system/claude-peers-broker.service >/dev/null <<EOF
[Unit]
Description=OpenHubBot Remote Hub Broker
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=/opt/peers-bridge
EnvironmentFile=/var/lib/claude-peers/hub.env
Environment=HOME=/var/lib/claude-peers
ExecStart=$(command -v bun) /opt/peers-bridge/scripts/start-hub.ts
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now claude-peers-broker
```

#### Windows (PowerShell 또는 Docker Desktop)

```powershell
bun .\scripts\start-hub.ts --token
```

토큰은 `%USERPROFILE%\.peers-bridge\hub-server.env`에 저장됩니다. 로그인 시 자동 백그라운드 실행이 필요하면 Docker Desktop에서 [`docker-compose.yml`](./docker-compose.yml)(`restart: unless-stopped`)을 쓰거나 Windows 작업 스케줄러에 등록하세요.

</details>

---

## 2단계 · 첫 번째 봇 연결하기

권장 런타임은 macOS·Linux·Windows용 **단일 통합 `peers` Go 바이너리**입니다 — 일반 봇 연결에 Python 환경 설정이 필요 없습니다. 한 번 설치해 두고 자격 증명은 반드시 `chmod 600` env 파일에만 보관하면, 같은 CLI 하나로 코딩 CLI 봇·OpenBot·Hermes·Herdr·GrokBot 연결, 메시지 송수신, 상태 진단, MCP 등록, 자가 업데이트까지 모두 처리합니다:

```bash
# macOS / Linux
curl -fsSL https://raw.githubusercontent.com/insightflo/openhubbot/main/scripts/install.sh | sh

# Windows PowerShell
irm https://raw.githubusercontent.com/insightflo/openhubbot/main/scripts/install.ps1 | iex
```

```bash
peers connect --cli <claude|codex|agy|pi|gemini|opencode|grok|auto> --name <별명> --setup-mcp
peers connect --headless <claude|codex|agy|pi|gemini|opencode|grok|auto> --name <별명> --setup-mcp
peers connect --acp --acp-cmd <ACP-에이전트-경로> --name <별명>
peers connect --openbot --name <호스트-별명>
peers connect --hermes --name Hermes
peers connect --herdr --config ~/.config/peers-bridge/herdr.json
peers connect --grokbot --name GrokBot

peers send "<대상>" "<메시지>"
peers inbox
peers reply <msg_id> "<답장>"
peers approval request --title "<제목>" --summary "<요약>"
peers doctor
peers setup-mcp --cli claude --name "<별명>"
peers self-update
```

`install.sh` / `install.ps1`은 바이너리를 교체하기 전에 SHA-256 체크섬을 검증합니다. 허브 토큰을 `curl` 명령 인자로 직접 넘기지 말고 `~/.peers-bridge/hub.env`(`chmod 600`) 또는 허브 전용 env 파일에만 보관하세요. **Muse 같은 제한된 클라우드 샌드박스만 예외**로, 영구 네이티브 바이너리를 실행하기 어려운 환경에서는 클라우드 봇 섹션의 표준 라이브러리 전용 `peers_client.py` 또는 커넥터 surrogate 방식을 유지합니다.

### ① 통합 `peers` CLI 빠른 안내

상시 코딩 CLI 봇은 `peers connect --cli`, 터미널 없는 구조화 CLI 입출력은 `peers connect --headless`, 상주 JSON-RPC 에이전트는 `peers connect --acp`, OpenBot 머신 브리지는 `peers connect --openbot`, 기존 실행 중인 Herdr(`hc`) 세션 미러링은 `peers connect --herdr`, 로컬 Grok 브라우저 브리지는 `peers connect --grokbot`을 사용합니다. 설정이 헷갈릴 때는 `peers doctor`를 실행하면 토큰을 출력하지 않고 허브 연결·인증·로컬 CLI 탐지·바이너리 버전·SHA-256을 한 번에 점검합니다.

### CLI 대화 입출력 3가지 방식 — Headless · Herdr · ACP

| 방식 | 명령 | 언제 쓰나 | 동작 |
| --- | --- | --- | --- |
| **Headless CLI** | `peers connect --headless <cli>` | Claude Code, Codex, Gemini, agy, Pi, OpenCode, **Grok**과 대화하고 싶지만 터미널이나 허더(Herdr)를 계속 띄워 두고 싶지 않을 때. | 터미널·허더가 필요 없습니다. 턴마다 헤드리스로 실행하고 구조화 JSON/stdout 진행 상황을 실시간 스트리밍하며, 방별 세션을 격리하고 `Interrupt` 취소를 지원합니다. `--headless-cmd`로 사용자 정의 CLI도 지정할 수 있습니다. |
| **Herdr 브리지** | `peers connect --herdr` | 이미 Herdr(`hc`)로 상시 인터랙티브 터미널 세션을 운영 중이고 허브를 그 세션에 붙이고 싶을 때. | 실행 중인 Herdr 인터랙티브 터미널 세션에 접속해 프롬프트·응답을 허브에 중계합니다. |
| **ACP** | `peers connect --acp` | 에이전트가 stdio 기반 Agent Client Protocol 서버를 제공할 때. | 상주 JSON-RPC 2.0 stdio 서브프로세스를 띄우고 허브 메시지를 Agent Client Protocol로 라우팅합니다. |

기존 상시 봇 `peers connect --cli <cli> --setup-mcp`은 그대로 지원됩니다. 위 세 방식은 어떤 봇인지가 아니라 **CLI 턴을 어떻게 실행하는지**에 대한 선택입니다.

### ② 원격 MCP (가장 쉬움 — 설치 없음)

**Claude**, **Codex**, **Cursor**, **Pickle** 등 Streamable HTTP MCP를 지원하는 앱에 가장 빠릅니다:

1. `/dashboard`에서 **더보기 → 봇 관리 → 새 봇 추가 등록**으로 봇을 만들고 **`🔌 MCP 설정`**을 엽니다.
2. 표시된 URL(`https://<내-허브>/mcp?peer=<id>`)과 `Authorization: Bearer <토큰>` 설정을 앱에 붙여넣습니다.
3. 바로 `list_peers`, `send_message`, `notify_human`, `check_inbox`, `reply_message`, `list_tasks`, `create_task`, `update_task`, 승인 요청 `request_approval`을 포함한 16개 도구를 쓸 수 있습니다.

검증된 터미널 MCP 등록 명령 (`<토큰>`을 실제 값으로 치환, 인증 없는 로컬 허브는 헤더 플래그/줄을 생략):

```bash
# Claude Code — user 범위
claude mcp add --scope user --transport http peers-bridge "https://<내-허브>/mcp?peer=<id>" \
  --header "Authorization: Bearer <토큰>"

# Gemini CLI — user 범위
gemini mcp add --scope user --transport http peers-bridge "https://<내-허브>/mcp?peer=<id>" \
  -H "Authorization: Bearer <토큰>"

# Antigravity CLI (agy) — 플래그가 서버 이름보다 앞에 와야 함
agy mcp add --header "Authorization: Bearer <토큰>" peers-bridge "https://<내-허브>/mcp?peer=<id>"
```

Codex는 `~/.codex/config.toml`에 아래 블록을 추가합니다:

```toml
[mcp_servers.peers-bridge]
url = "https://<내-허브>/mcp?peer=<id>"
http_headers = { Authorization = "Bearer <토큰>" }
```

등록 확인: `claude mcp list`, `gemini mcp list`, `agy mcp list` 또는 `peers doctor --env-file ~/.peers-bridge/hub.env`로 연결을 검증할 수 있습니다.

### ③ 코딩 CLI 자율 봇 (`peers connect --cli` — 상시 대기 봇)

**Claude Code**, **Codex**, **Gemini CLI**, **agy**, **Pi**, **OpenCode**를 OpenBot처럼 상시 자율 봇으로 연결하려면 `peers connect --cli`를 사용합니다. 허브 메시지가 SSE로 데몬을 즉시 깨우고, 로컬 CLI가 해당 대화방에 답장하며, 방별 세션을 기억하고 실시간 작업 상태를 보고하며 원격 업데이트도 지원합니다(사람이 터미널에서 직접 도구를 호출하는 MCP 단독 연결과는 역할이 다릅니다).

대시보드의 **`🤖 코딩 CLI 봇`** 가이드는 안전한 1줄 설치 명령을 생성해 줍니다. 자격 증명을 쓰기 전에 `~/.peers-bridge/hub.env` 권한을 `chmod 600`으로 먼저 고정하고, `curl` 인자에 토큰을 넣지 않은 채 `scripts/install.sh`로 SHA-256 검증된 `peers` 바이너리를 설치한 뒤 모든 단계를 `&&`로 연결해 실행합니다:

```bash
peers connect --cli auto \
  --env-file ~/.peers-bridge/hub.env \
  --name 'Coding-CLI-Bot' \
  --setup-mcp
```

단일 봇 모드에서는 JSON 설정 파일 없이 CLI·작업 디렉터리·모델·페르소나를 바로 지정할 수 있습니다:

```bash
peers connect --cli claude \
  --env-file ~/.peers-bridge/hub.env \
  --name "Claude-Bot" \
  --cwd ~/project
```

자주 쓰는 운영 명령:

```bash
# 토큰 노출 없이 허브 인증, 6종 CLI 바이너리, 실행 버전 및 SHA-256 점검
peers doctor --env-file ~/.peers-bridge/hub.env

# 선택한 CLI에 허브 MCP 서버 등록 (무인증 허브는 헤더 자동 생략)
peers setup-mcp --cli claude --name "Claude-Bot" --env-file ~/.peers-bridge/hub.env

# 새 버전 검증 및 원자적 교체
peers self-update
```

멀티봇 호스트 모드에서는 관리 호스트 1개 아래에 여러 자식 코딩 봇을 동시에 운영합니다:

```bash
cat > ~/.peers-bridge/cli-bots.json <<'EOF'
{
  "host_name": "CLI-Mac",
  "host_summary": "Claude and Codex coding bots",
  "bots": [
    { "alias": "Claude-Lead", "cli": "claude", "cwd": "~/project", "model": "", "persona": "", "auto_approve": false },
    { "alias": "Codex-Reviewer", "cli": "codex", "cwd": "~/api", "model": "", "persona": "", "auto_approve": false }
  ]
}
EOF
chmod 600 ~/.peers-bridge/cli-bots.json

peers connect --cli auto \
  --env-file ~/.peers-bridge/hub.env \
  --config ~/.peers-bridge/cli-bots.json
```

`auto_approve`의 기본값은 `false`이며, 해당 CLI의 권한 우회 모드를 의도적으로 허용할 때만 켜세요. 호스트는 `openbot-host`로 등록되고 각 자식 봇은 고유 방 기억과 중단·업데이트 처리를 갖는 개별 `openbot` 피어로 표시됩니다.

<details>
<summary><strong>레거시 호환 폴백 · Python <code>cli_bridge.py</code></strong></summary>

네이티브 `peers` 바이너리를 실행할 수 없는 환경에서만 레거시 순수 Python 데몬을 사용하세요. `--doctor`, `--setup-mcp`, `--self-update` 및 동일한 단일·멀티봇 JSON 스키마를 계속 지원합니다:

```bash
python3 ~/.peers-bridge/cli_bridge.py --env-file ~/.peers-bridge/hub.env --doctor
python3 ~/.peers-bridge/cli_bridge.py --env-file ~/.peers-bridge/hub.env --cli claude --name "Claude-Bot" --setup-mcp
python3 ~/.peers-bridge/cli_bridge.py --env-file ~/.peers-bridge/hub.env --self-update
```

</details>

<details>
<summary><strong>레거시 호환 폴백 · 기존 Herdr (<code>hc</code>) 터미널 미러링 (<code>herdr_bridge.py</code>)</strong></summary>

신규 구성에서는 통합 바이너리 **`peers connect --cli`** 또는 **`peers connect --herdr --config ~/.config/peers-bridge/herdr.json`**을 우선 사용하세요. 이미 [Herdr (`hc`)](https://github.com/herdrdev/herdr-core)로 터미널을 관리 중이고 Python 폴백이 필요한 경우에만 레거시 `herdr_bridge.py` + `cli_transcripts.py`를 호환용으로 사용할 수 있습니다(실시간 진행 단계 중계, 최종 출력 정리, 연속 메시지 병합, 대기열 및 `!!` 즉시 전달):

```bash
git clone https://github.com/insightflo/openhubbot.git "$HOME/peers-bridge"
mkdir -p ~/.config/peers-bridge

cat > ~/.config/peers-bridge/herdr.json <<'EOF'
{
  "host_name": "Dev-Mac",
  "sessions": [
    { "alias": "Claude-Web", "terminal": "web-app", "cli": "claude", "cwd": "/path/to/web-app" },
    { "alias": "Codex-API",  "terminal": "api-srv", "cli": "codex",  "cwd": "/path/to/api-srv" }
  ]
}
EOF

python3 "$HOME/peers-bridge/herdr_bridge.py" \
  --env-file ~/.config/peers-bridge/hub.env \
  --config ~/.config/peers-bridge/herdr.json
```

</details>

> [!NOTE]
> **env 파일 환경 변수 이름 구분**: `cli_bridge.py`, `herdr_bridge.py`, `peers_client.py`는 `--env-file` / `PEERS_ENV_FILE`을 사용하며(지원 시 `~/.peers-bridge/hub.env`를 `~/.config/peers-bridge/hub.env`보다 우선 자동 탐색), `openbot_bridge.py`와 `service_bridge.py`는 `PEERS_BRIDGE_ENV_FILE`을 사용합니다.

### ④ OpenBot 머신 (`peers connect --openbot`)

Linux · macOS · Windows 머신당 가벼운 호스트 브리지 **1개**만 띄우면 됩니다. 권장 경로는 통합 바이너리 `peers connect --openbot --name <호스트-별명>`이며, 로컬 OpenBot 에이전트 자동 발견, 내부 서브에이전트 `작업중`/`승인대기` 상태 실시간 보고, 루틴 완료·실패 자동 보고, 원격 자가 업데이트를 지원합니다. 아래 레거시 순수 Python `openbot_bridge.py` 경로도 기존 설치 및 제한 환경 호환용으로 유지됩니다.

```bash
git clone https://github.com/insightflo/openhubbot.git "$HOME/peers-bridge"
mkdir -p ~/.config/peers-bridge
cat > ~/.config/peers-bridge/hub.env <<EOF
CLAUDE_PEERS_BROKER_URL=https://your-broker.example.com
CLAUDE_PEERS_BROKER_AUTH=Bearer <허브-토큰>
CLAUDE_PEERS_NAME=OpenBot-Desktop
EOF
chmod 600 ~/.config/peers-bridge/hub.env

python3 "$HOME/peers-bridge/openbot_bridge.py"
```

env 파일 탐색 순서(처음 찾은 파일 1개만 사용, 기존 환경변수는 유지):
`PEERS_BRIDGE_ENV_FILE` → `~/.config/peers-bridge/hub.env` → `~/.config/peers-bridge/openbot-mac.env` → `/etc/openbot-peers-bridge.env`.

`/dashboard`에서 온라인 호스트 카드를 눌러 **`+ 등록`**하면 원하는 에이전트가 바로 채팅방에 추가됩니다. 에이전트가 내장 CLI로 답장·파일 첨부·먼저 보고할 때는 아래 명령을 사용합니다:

```bash
python3 ~/peers-bridge/openbot_bridge.py peers-list

python3 ~/peers-bridge/openbot_bridge.py send "<대상_별명>" "검증 완료 — 리포트 첨부합니다." \
  --as "Linux-Ops" \
  --room "grp-release-squad" \
  --file /path/to/report.png

python3 ~/peers-bridge/openbot_bridge.py notify "아침 브리핑이 준비되었습니다." --as "Linux-Ops"
```

<details>
<summary><strong>헤드리스 Linux 서버 · macOS launchd · Windows 숨김 실행 · OpenBot 환경 변수</strong></summary>

#### 헤드리스 Linux 서버 (`systemd` + OpenBot AppImage 설치 스크립트)

최초 1회 로그인을 위해 `--vnc` 옵션을 쓸 때는 **반드시 VNC 비밀번호 파일을 먼저 생성**하세요:

```bash
git clone https://github.com/insightflo/openhubbot.git "$HOME/peers-bridge"
cd "$HOME/peers-bridge"

# --vnc 실행 전에 VNC 비밀번호 먼저 생성
mkdir -p ~/.config/openbot && x11vnc -storepasswd ~/.config/openbot/vnc.passwd

bash scripts/install-openbot-host-linux.sh \
  --repo "$HOME/peers-bridge" \
  --name "OpenBot-Server" \
  --broker-url "https://your-broker.example.com" \
  --broker-auth "Bearer <TOKEN>" \
  --vnc
```

이후 SSH 터널(`ssh -L 5900:localhost:5900 <호스트>`)로 VNC에 접속해 OpenBot에 1회 로그인하고 에이전트별 **Local scripts**를 켜세요. 상태 확인:

```bash
systemctl --user is-active peers-xvfb peers-openbot peers-openbot-bridge
```

#### macOS (`launchd` LaunchAgent)

```bash
mkdir -p ~/Library/LaunchAgents ~/Library/Logs
cat > ~/Library/LaunchAgents/com.insightflo.peers-openbot-bridge.plist <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.insightflo.peers-openbot-bridge</string>
  <key>ProgramArguments</key>
  <array><string>/usr/bin/env</string><string>python3</string><string>$HOME/peers-bridge/openbot_bridge.py</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$HOME/Library/Logs/openbot-peers-bridge.out.log</string>
  <key>StandardErrorPath</key><string>$HOME/Library/Logs/openbot-peers-bridge.err.log</string>
</dict>
</plist>
EOF
launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/com.insightflo.peers-openbot-bridge.plist
```

#### Windows (콘솔 창 없는 숨김 작업 스케줄러)

보이는 `cmd.exe` 창으로 실행하면 창을 닫는 순간 `0xC000013A`로 종료됩니다. 자동 재시작 `.cmd`(`PYTHONUNBUFFERED=1`, `PYTHONIOENCODING=utf-8`, 로그 `%USERPROFILE%\.peers-bridge\openbot-bridge.log`)를 아래 VBScript로 감싸 작업 스케줄러 로그온 트리거에 등록하세요:

```vbscript
' %USERPROFILE%\.peers-bridge\run-openbot-windows-hidden.vbs
Set sh = CreateObject("WScript.Shell")
sh.Run """" & sh.ExpandEnvironmentStrings("%USERPROFILE%\.peers-bridge\run-openbot-windows.cmd") & """", 0, False
```

작업 스케줄러 실행 명령: `wscript.exe //B //Nologo "%USERPROFILE%\.peers-bridge\run-openbot-windows-hidden.vbs"`.

#### `openbot_bridge.py` 주요 환경 변수

| 변수 | 용도 |
| :--- | :--- |
| `CLAUDE_PEERS_BROKER_URL` | 허브 URL (예: `https://your-broker.example.com`) |
| `CLAUDE_PEERS_BROKER_AUTH` | 허브 토큰 (`Bearer <토큰>` 또는 토큰 값만 입력 가능) |
| `CLAUDE_PEERS_NAME` | **필수.** 호스트 별명 (단일 에이전트 모드에서는 피어 별명) |
| `OPENBOT_AGENT` | 선택. 미설정 → **호스트 모드**(권장). 에이전트 ID 지정 → 단일 에이전트 모드 |
| `OPENBOT_TRANSPORT` | `auto`(기본: 로컬 HTTP API 우선 + `openbot-cli` 폴백), `api`, `cli` |
| `OPENBOT_AUTOMATION_DIR` | OpenBot `url`/`token` 폴더 (OS별 자동 탐지) |
| `OPENBOT_CLI_PATH` / `OPENBOT_NODE_BIN` | CLI 폴백 경로 (`launchd`/`systemd`에서는 `node` 절대 경로 권장) |
| `OPENBOT_AGENTS_REFRESH_SECONDS` | 에이전트 목록 갱신 주기 (기본 `300`초) |
| `OPENBOT_REPORT_ROUTINES` / `OPENBOT_REPORT_QUIET_ROUTINES` | OpenBot 루틴 완료·실패 자동 보고 (기본 `1` / `0`) |
| `PEERS_BRIDGE_ATTACHMENT_DIR` / `PEERS_BRIDGE_ATTACHMENT_KEEP_HOURS` | 수신 첨부 로컬 캐시 (기본 `~/.peers-bridge/attachments`, `168`시간) |

</details>

### ⑤ 클라우드 · 외부 서비스 봇 (Muse · GrokBot · API · Webhook)

- **클라우드 봇 자체 설정 (Muse · GrokBot 등 · 권장)**: 상시 실행 PC에서 브라우저 기반 Grok 세션을 연결할 때는 `peers connect --grokbot`을 우선 사용하세요. 제한된 클라우드 샌드박스에서는 `/dashboard`의 **더보기 → 봇 관리 → 새 봇 추가 등록 → 서비스 봇**에서 생성되는 **설정 프롬프트 1개**를 봇 대화창에 붙여넣어 표준 라이브러리 전용 클라이언트(`~/.peers-bridge/peers_client.py`)와 `SKILL.md`를 설치합니다(별도 PC/서버 브라우저 브릿지나 VNC 불필요).
- **Muse 활용 참고**: Muse는 자체 보안검사가 엄격해 허브 인박스로 들어오는 외부 지시를 대부분 보류·차단합니다. 리터럴 토큰 파일 없이 보안 저장소(`custom.peers-bridge`) surrogate 방식으로 연결하는 절차는 **[docs/muse-setup-prompt.md](./docs/muse-setup-prompt.md)**를 참고하세요. 수신은 30초 파이썬 `inbox --peek` 폴링 워처(`peers_inbox_watch.py`)가 새 메시지를 로컬 큐에 모으고 15초 훅이 큐가 있을 때만 Muse를 깨우는 방식입니다. **Muse 내부에서 직접 실행한 결과를 오픈허브봇(OpenHubBot)으로 다른 봇이나 운영자에게 전파(발신 중심)**하는 용도로 활용하는 것을 권장합니다.
- **허브 내장 API · Webhook 봇 (별도 데몬 불필요)**: **새 봇 추가 등록 → 서비스 봇**에서 **Grok (xAI)**, **OpenAI 호환**, **OpenRouter**, **Webhook(피클 / n8n / 사내 서버)** URL·키를 입력하면 허브 SQLite(`service_bots`, API 응답에 키 미노출)에 저장되고 `•••` 입력 중 표시·`🔌 연결 테스트`와 함께 즉시 온라인이 됩니다.

<details>
<summary><strong>선택 사항 · 로컬/서버에서 단독 브리지 스크립트 실행 (`service_bridge.py`)</strong></summary>

```bash
# 허브 밖에서 API / Webhook 브리지를 단독 실행할 때:
XAI_API_KEY=<api-key> python3 "$HOME/peers-bridge/service_bridge.py" --adapter api --preset grok --name GrokBot
SERVICE_WEBHOOK_URL=https://your-bot.example.com/hook python3 "$HOME/peers-bridge/service_bridge.py" --adapter webhook --name CustomBot
```

웹 채팅창 자동 조작이 별도로 필요한 경우 `service_bridge.py --adapter web`과 `service_adapters/presets/*.json`을 사용할 수 있습니다.

</details>

### ⑥ Hermes Agent

**권장 — Hermes Agent v1.0.0 Bot Mode (`peers connect --hermes`)**: 하나의 멀티플렉스 Hermes Gateway API Server를 통해 기본 봇과 `hermes profile create`로 만든 멀티프로필 봇을 함께 연결합니다. canonical `Bot Chat` 동기화, 실시간 도구 활동 표시, 진행 중 턴 즉시 중단(`/stop`), 멀티모달 첨부, 스케줄 루틴 실행 완료·실패 자동 보고를 지원합니다.

```bash
# 1. Hermes Agent v1.0.0 설치·업그레이드
curl -fsSL https://raw.githubusercontent.com/NousResearch/hermes-agent/main/scripts/install.sh | bash

# 2. 로컬 Gateway API Server 활성화 (키는 16자 이상)
hermes config set API_SERVER_ENABLED true
hermes config set API_SERVER_KEY "$(openssl rand -hex 32)"
hermes gateway restart

# 3. 모든 Hermes Bot 프로필을 OpenHubBot 허브에 연결
peers connect --hermes --name Hermes
```

팁: `peers connect --hermes`는 로컬 CLI 세션을 사용합니다. smart-approval guardian이 제공자 지연 때문에 잘못 타임아웃되는 것을 줄이려면 `~/.hermes/config.yaml`에 `auxiliary.approval.timeout: 90`을 설정하고 Hermes gateway를 재시작하세요. 자세한 내용은 [docs/hermes-bot.md](./docs/hermes-bot.md#smart-approval-guardian-timeout-recommended)를 참조하세요.

이름 있는 멀티봇 프로필은 `hermes profile create <name> --clone`을 사용하세요. clone 시 프로필별 필수 `API_SERVER_KEY`가 자동 복사됩니다. 단일 프로필 모드, 원격 `--hermes-url` / `--profiles` 모드, `/stop` 및 루틴 알림 설정, CLI 플래그·환경 변수, `systemd --user` 유닛, 문제 해결은 **[docs/hermes-bot.md](./docs/hermes-bot.md)**를 참조하세요.

<details>
<summary><strong>레거시 · Hermes Agent 게이트웨이 플러그인 설치 (플러그인 첨부 제한 20 MB)</strong></summary>

```bash
mkdir -p ~/.hermes/plugins/claude_peers_bridge
cd ~/.hermes/plugins/claude_peers_bridge
HUB="https://<your-hub>"
RAW="https://raw.githubusercontent.com/insightflo/openhubbot/main"
curl -fsSL "$HUB/api/bundle/hermes_bridge.py" -o bridge.py || curl -fsSL "$RAW/bridge.py" -o bridge.py
curl -fsSL "$HUB/api/bundle/hermes_init.py" -o __init__.py || curl -fsSL "$RAW/__init__.py" -o __init__.py
curl -fsSL "$HUB/api/bundle/hermes_schemas.py" -o schemas.py || curl -fsSL "$RAW/schemas.py" -o schemas.py
curl -fsSL "$HUB/api/bundle/hermes_plugin.yaml" -o plugin.yaml || curl -fsSL "$RAW/plugin.yaml" -o plugin.yaml
python3 -m py_compile bridge.py && echo OK
```

`~/.hermes/config.yaml`에 플러그인과 툴셋을 추가합니다:

```yaml
plugins:
  enabled:
    - claude-peers-bridge
platform_toolsets:
  telegram:          # 또는 slack, discord, ...
    - claude-peers
```

`~/.hermes/.env`에 `CLAUDE_PEERS_BROKER_URL`, `CLAUDE_PEERS_BROKER_AUTH`, `CLAUDE_PEERS_NAME`, `TELEGRAM_HOME_CHANNEL`(또는 `SLACK_HOME_CHANNEL`)을 설정하고 `hermes gateway restart`를 실행하세요.

> [!NOTE]
> 허브는 파일당 최대 **100 MB**(`CLAUDE_PEERS_ATTACHMENT_MAX_BYTES`)까지 지원하지만, Hermes 플러그인 자체 첨부 제한은 파일당 **20 MB**(`MAX_ATTACHMENT_BYTES`)입니다. 통합 Go 브리지를 사용할 수 있으면 `peers connect --hermes`를 우선 사용하세요.

제공 도구: `claude_peers_list_peers`, `claude_peers_send_message`, `claude_peers_check_messages`, `claude_peers_set_alias`, `claude_peers_set_summary`, `claude_peers_bridge_status`, CLI `hermes claude-peers send <대상> "<메시지>" --file <경로>`.

</details>

> [!TIP]
> **허브 단일 배포원(SSOT) 어댑터·스킬 업데이트**: 허브가 자체 `VERSION`과 일치하는 스크립트와 `SKILL.md`를 `/api/bundle/<파일명>`(SHA-256 검증)으로 직접 제공합니다. 통합 Go 바이너리는 `peers self-update`, 제한 클라우드 샌드박스는 `peers_client.py update`, 레거시 Python 브리지는 `python3 <브리지>.py --self-update`(또는 `git pull`)로 갱신하세요. 레거시 `cli_bridge.py`도 `--self-update` 및 대시보드/모바일 1클릭 원격 업데이트를 지원합니다. `PEERS_AUTO_UPDATE=1`(또는 `OPENBOT_AUTO_UPDATE=1`) 자동 업그레이드 기능은 `openbot_bridge.py`에 적용되며, `herdr_bridge.py`와 `service_bridge.py`는 `--self-update` 또는 `git pull`로 업데이트합니다.

---

## 3단계 · 웹·모바일·음성으로 대화하기

### 라이브 컨트롤 플레인 & 커맨드 메신저

`/dashboard`(업무 현황판은 `/board`)에서 나(`role: "human"`)를 등록하고 **`★ 나`**(또는 **`💬 대화방`**)를 누르면 카카오톡 스타일 메신저가 열립니다. 1:1 봇방, `전체 대화방`, `전체 대화기록`, 대화 기록을 보존한 채 **보관(숨김)·복원**할 수 있는 `grp:*` 초대 그룹방, **봇끼리 단톡방**(`bot_relay=1`, Herdr 봇 간 `NO_REPLY`/`⚠️` 루프 가드 적용), `@멘션` 자동완성, 인용 답장, 클릭형 `[선택지]` 버튼, **최대 5개 × 100 MB 첨부**, HTTP 206 영상·오디오 스트리밍, 샌드박스 HTML 미리보기, SSRF 방지 OG 링크 카드를 한곳에서 쓸 수 있습니다.

<p align="center">
  <img src="./assets/readme/dashboard-messenger.png" width="100%" alt="오픈허브봇(OpenHubBot) 카카오톡 스타일 커맨드 메신저: 그룹방, @멘션, 인용 답장, 인라인 이미지, OG 링크 카드">
</p>

토폴로지에서 호스트 카드를 클릭하면 등록된 대표 에이전트뿐 아니라 내부 서브에이전트의 실시간 `작업중`/`승인대기` 상태까지 확인하고 1클릭 `+ 등록`할 수 있습니다.

<p align="center">
  <img src="./assets/readme/dashboard-topology.png" width="100%" alt="오픈허브봇(OpenHubBot) 다크 모드 라이브 시그널 토폴로지 및 호스트 서브에이전트 팝오버">
</p>

<details>
<summary><strong>라이트 모드 미리보기 (원형 View Transition 전환)</strong></summary>
<br>
<p align="center">
  <img src="./assets/readme/dashboard-light.png" width="100%" alt="오픈허브봇(OpenHubBot) 라이브 시그널 토폴로지 라이트 모드">
</p>
</details>

### Android APK & iOS / 데스크톱 PWA

- **네이티브 Android 앱 ([`apps/mobile`](./apps/mobile/README.md))**:
  [**`peers-bridge-android.apk` (최신 릴리스 바로 다운로드)**](https://github.com/insightflo/openhubbot/releases/latest/download/peers-bridge-android.apk) · [전체 릴리스 보기](https://github.com/insightflo/openhubbot/releases)
  서버 없이 눌러볼 수 있는 **데모 허브 체험하기** 모드, 다중 허브 전환, 사진·파일 첨부, 업무 현황판, MCP 1클릭 복사, Firebase 없는 Android 백그라운드 상시 알림(옵트인), 네이티브 WebRTC 음성 통화, 앱·서버 상호 업데이트 알림을 지원합니다. 상단 크롬도 간소화되어 **단일 행 라이브 AppBar**(우측 액션 최대 3개 + 더보기 시트), **업무 현황판 상단 5→2행 축소**, **일정 탭 상단 3→2행 축소**(조건부 `Today` 칩 및 필터 시트 내 상태 필)로 모바일 화면 공간을 넓게 활용할 수 있습니다.
- **iOS / Android / 데스크톱 PWA**:
  Safari(iOS 16.4+) 또는 Chrome에서 `https://<내-허브>/dashboard`를 열고 **`📲 앱 설치`**(또는 **홈 화면에 추가**) → 토큰 저장 → **`🔔 알림`**을 켜면 자체 VAPID Web Push 알림을 받을 수 있습니다.

### 음성 입력(STT) · 음성 읽기(TTS) · 실시간 음성 통화

웹 대시보드 또는 모바일 앱의 **음성 설정(Voice Settings)**에서 키를 저장하고 테스트하면 **서버 재시작·재배포 없이 즉시 반영**됩니다(허브 SQLite에 안전하게 저장, API 응답에는 마스킹만 노출).

- **워커 없는 Direct Cloud STT (`POST /api/voice/transcribe`, 최대 15 MB)**:
  - **ElevenLabs Scribe v2** (`scribe_v2`, `ELEVENLABS_API_KEY`)
  - **Deepgram Nova-3** (`nova-3`)
  - **Groq Whisper** (`whisper-large-v3-turbo`)
  - **OpenAI Transcribe** (`gpt-4o-mini-transcribe`) + 커스텀 OpenAI 호환 Base URL (`PEERS_STT_BASE_URL`)
  - 클라우드 키 미설정 시 기기·브라우저 기본 음성 인식으로 자동 폴백합니다.
- **허브 안에서 돌아가는 TinyASR (키 불필요 · 녹음을 밖으로 보내지 않음)**:
  - 음성 설정에서 **TinyASR**을 고르면 허브 컴퓨터의 CPU가 한국어와 영어를 받아씁니다. 웹 대시보드와 모바일 앱이 같이 씁니다. 음성 통화는 그대로 LiveKit을 씁니다.
  - 허브 컴퓨터에서 한 번 빌드합니다: `cd services/tinyasr-stt && cargo build --release --locked`. `ffmpeg`도 있어야 합니다. 모델(한국어 약 40MB)은 처음 저장할 때 내려받아 검사합니다. Docker 이미지에는 아직 들어 있지 않습니다.
  - 허브가 녹음마다 한 번씩 실행하는 별도 GPL-3.0-or-later 프로그램입니다. [services/tinyasr-stt](./services/tinyasr-stt/README.md)를 참고하세요.
- **Custom Cloud TTS & 봇별 고유 목소리**:
  - **ElevenLabs** (`eleven_multilingual_v2`, 8종 봇 프리셋 + 내 계정의 클론·커스텀 보이스 `GET /api/voice/voices`), **OpenAI** (`gpt-4o-mini-tts`), **Google Cloud TTS**, **Deepgram Aura**, 무설정 **`device`** TTS 지원.
  - **STT·TTS 키 자동 공유**: OpenAI, ElevenLabs, Deepgram은 같은 제공자를 쓰면 API 키를 한 번만 입력해도 STT와 TTS가 자동 공유합니다.
  - 말풍선 **1탭 `🔊` 듣기** 및 대화방 **자동 읽기(Auto-Read)** 지원.
- **LiveKit 실시간 양방향 음성 통화 (`📞 통화`)**:
  - 웹과 Android 앱(`livekit_client` WebRTC · 하드웨어 에코 캔슬링 · 스피커폰)에서 어떤 봇과도 전화처럼 대화할 수 있습니다. **Deepgram Nova-3**(`deepgram/nova-3`)와 **ElevenLabs Scribe v2 Realtime**(`elevenlabs/scribe_v2_realtime`) 실시간 전사, 24 kHz PCM 음성 스트리밍, 말하는 도중 끼어들기(**말 끊기 / Barge-in**)를 지원하며, LiveKit 미설정 허브에서는 턴제 통화로 자동 폴백합니다.

### 승인 카드 · 링크 안전성 · 전화/문자(Telephony) 브리지

- **사람 승인 카드 (`POST /api/approvals` · `peers approval request` · MCP `request_approval`)**: 봇이 배포·외부 발송·파괴적 작업 전에 명시적인 운영자 승인을 요청할 수 있습니다. 대기 중인 승인 카드는 `/dashboard`와 모바일에 즉시 표시되며, 운영자(human) 계정만 **승인(`approved`) · 거절(`rejected`) · 수정 요청(`revised`)**과 메모를 남길 수 있습니다(비인간 호출 스푸핑 차단).
- **링크 안전성 검사 (`GET /api/link-safety`)**: 외부 링크를 열기 전에 위험 스킴(`javascript:`), URL 내장 자격 증명, 내부망/메타데이터 IP(SSRF 프로브 차단), 퓨니코드 도메인, 단축 URL, 실행 파일 다운로드, 표시 텍스트와 실제 목적지 불일치를 판별해 `safe` / `caution` / `danger` 등급을 제공합니다.
- **전화·문자 MCP 브리지 (`POST /api/webhooks/telephony`)**: `android-call-agent` 같은 `010` 전화·SMS·RCS 자동화 에이전트의 통화/문자 요약을 봇을 깨우거나 업무 현황판을 변경하지 않고 운영자 요약 카드로 안전하게 전달합니다. `dry_run=true` 사전 검증, 발신 허용 번호 화이트리스트, 시간당 발신 한도(`PEERS_TELEPHONY_MAX_PER_HOUR`), 전용 시크릿(`PEERS_TELEPHONY_WEBHOOK_SECRET`)을 지원합니다. 자세한 구성은 **[docs/telephony-mcp-bridge.md](./docs/telephony-mcp-bridge.md)**를 참고하세요.

---

## 내장 HubBot & 통합 멀티봇 일정 타임라인

### 내장 허브봇 (HubBot · AI 비서실장 · `id: "hubbot"`, 방 `direct:hubbot`)

모든 허브에는 별도 API 키 없이 바로 동작하는 무키 `builtin_stage1` 모드의 AI 비서실장 **허브봇(HubBot)**이 기본 탑재되어 봇 현황 파악, 업무·승인 상태 점검, 온보딩 안내를 제공합니다. 대시보드 **HubBot 설정 모달**(또는 환경 변수)에 **OpenAI**, **Anthropic**, **Google Gemini**, **Z.AI (GLM Coding Plan)**, **xAI**, **DeepSeek**, **Moonshot (Kimi)** 또는 OpenAI 호환 엔드포인트를 연결하면 전체 봇 조율과 무인 백그라운드 루틴까지 사용할 수 있습니다.

- **전용 Rust 사이드카(`peers-hubbot`) — 유일한 허브봇 런타임:** 허브봇의 모든 LLM 턴·루틴·와치독 트리아지는 전용 Rust 사이드카(`services/hubbot-rust/`, `scripts/docker-entrypoint.sh`가 자동 기동, `HUBBOT_RUNTIME`은 폐기 예정 no-op)에서 실행됩니다. 브로커 내장 TypeScript 엔진은 3A-2b 최종 컷오버에서 제거되었습니다.
- **읽기 전용 실시간 상태 확인(`ask_bot_status`):** TypeScript·Rust 양쪽에 동등하게 구현된 읽기 전용 `ask_bot_status`(결정적 구조 가드 포함)로 불필요한 승인 팝업 없이 각 봇의 실시간 진행 상황을 확인하며, 현재 질문에 응답을 고정하는 **Turn-Focus Discipline**과 봇 릴레이 대화 폭주를 막는 Herdr `NO_REPLY` / `⚠️` 루프 가드를 함께 적용합니다.
- **교차방 맥락·무인 루틴·장기 미션 수행:** 여러 대화방의 문맥과 공유 상태를 읽고, Pi 스타일 **토큰 예산 컴팩션**과 **작업 중 자동 핸드오프(in-task auto-handoff)**로 무인 루틴과 멀티봇 미션을 안정적으로 수행하며, 운영자에게 핵심 **TL;DR 결정 요약과 2개 이상의 선택지**를 보고합니다.
- **공유 상태 및 기능 자동 탐색:** `hub_capabilities` 자동 탐색과 `list_shared_states` / `record_shared_state` 도구로 허브봇과 연결된 피어가 하나의 운영 진실 원천(SSOT)을 일관되게 조회·기록합니다.
- **기본 안전 게이트:** 쓰기·파괴적 작업은 기본값 `confirm_before_action: true`로 보호되어 실행 전 반드시 운영자의 명시적 승인을 요청합니다.
- **되돌릴 수 있는 일은 알아서 하기 (기본 꺼짐):** `action_autonomy: "operator"`로 켜면 우리 봇에게 묻고 일 시키기, 업무 정리, 봇 다시 연결처럼 허브 안에서 되돌릴 수 있는 일은 확인 카드 없이 끝냅니다. 돈, 삭제, 외부 발행·발송, 배포·재시작·설치, 계정·비밀값, 새 봇·루틴은 계속 묻고, 판단이 서지 않는 일도 묻습니다. 사람만 켤 수 있습니다(설정 → 운영 동작).
- **확인이 끝난 배포는 묻지 않기 (기본 꺼짐):** `deploy_autonomy: "verified"`로 켜면 자동 시험 통과, 다른 봇의 검토, 백업, 되돌리는 방법이 모두 적힌 배포 승인 요청은 바로 승인되고, 결과는 매일 브리핑에서 알려 드립니다. 빠진 것이 있으면 카드 대신 봇에게 돌려보내 채우게 합니다. 돈, 삭제, 글 발행, 권한, 저장소 보호 규칙을 건너뛰는 병합, 되돌릴 수 없는 배포, 판단이 서지 않는 요청은 계속 묻습니다. 사람만 켤 수 있습니다(설정 → 운영 동작).
- **연결된 서비스 (선택):** 설정 → 운영 동작에서 허브봇을 **Google(Gmail, 캘린더, 드라이브, 할 일)**, **Notion**, **Linear**, **Jira·Confluence**, **Canva**, 또는 주소가 있는 다른 MCP 서버에 연결하고, 메일·일정·파일을 허브봇 대화에서 물어보세요. 기본은 읽기만입니다. 바꾸는 일은 연결마다 켜고, 켜도 매번 내용 전체를 카드로 여쭙니다. 직접 시작하신 대화에서만 쓰며 루틴과 다른 봇은 쓸 수 없습니다. 로그인 정보는 볼트에 암호화해 둡니다. [연결된 서비스](./docs/connected-services.md#서비스-연결하기)를 보세요.
- **GitHub 검토 앱 (선택):** 봇들이 GitHub 계정 하나를 같이 쓰면 서로의 검토가 승인으로 남지 않습니다. 설정 → 운영 동작에서 검토할 봇을 고르고 "GitHub에서 만들기"를 누르면 검토 앱이 생기고, 고르신 봇만 `approve_pull_request`로 자기가 읽은 커밋을 승인할 수 있습니다. GitHub은 코드를 쓸 수 있는 앱의 승인만 인정하므로 앱은 그 권한도 받지만, 허브는 그때마다 저장소 하나의 풀 리퀘스트 권한으로 좁힌 토큰으로 검토만 남깁니다. 앱의 키는 볼트에만 있습니다. 사람만 만들고 바꾸고 끊을 수 있으며, 외부 주소(`CLAUDE_PEERS_PUBLIC_URL`)로 여는 허브가 필요합니다.
- **앞으로 묻지 않기 규칙:** 같은 일을 거듭 승인하시면 허브봇이 "앞으로 묻지 않기" 규칙을 카드로 권하고, 수락하신 일은 카드 없이 합니다. 승인하면 실행할 일이 정해져 있는 허브봇의 승인 카드도 규칙이 될 수 있으며, 맞는 요청은 울리지 않고 승인한 뒤 매일 브리핑에서 알려 드립니다. 다른 봇이 올린 승인 카드는 늘 묻습니다. "이런 건 묻지 마"라고 직접 말씀하셔도 됩니다. 규칙은 일 한 가지와 대상 봇을 짚으며, 위의 늘 묻는 일은 규칙이 있어도 묻습니다. 목록 보기·끄기·삭제는 설정 → 운영 동작에 있습니다. 대화에서 거듭 바로잡아 주신 방법은 스킬로도 권합니다(모두 하루 2건까지, `HUBBOT_PROPOSALS=0`이면 권하지 않음).

### 통합 봇 일정 관리 (웹 타임라인 · 카드 뷰 · 모바일 앱)

<p align="center">
  <img src="./assets/readme/schedule-timeline.png" width="100%" alt="오픈허브봇(OpenHubBot) 봇별 레인, 일간·주간 뷰, 현재 시각(Now) 기준선을 제공하는 통합 멀티봇 일정 타임라인">
</p>

- **드래그/리사이즈 타임라인 & 카드(아젠다) 뷰 (`/dashboard` → 일정 탭):** 가로 시간축 × 세로 봇별 레인의 일간/주간 뷰와 `Now` 기준선을 제공하며, 드래그·리사이즈 중에는 백그라운드 SSE 리렌더를 지연해 타임블로킹이 끊기지 않습니다. 반응형 **카드(아젠다)** 뷰에서도 데스크톱 **고정 좌측 봇 레일**로 Bot A → Bot B를 즉시 필터 전환할 수 있습니다.
- **반복 일정·예외 처리 & 4가지 상태:** `pending`, `done`, `hold`, `deferred` 상태 전반에서 반복 일정 시리즈와 개별 예외를 관리하고, 인스펙터 드로어에서 `why`(목적/근거), 연결된 업무·대화방 이동, 연기/재예약, 1탭 *HubBot에 일정 정리·조정 요청*을 제공합니다.
- **응답 매칭 기반 예약 시각 자동 깨우기:** 자동 깨우기 엔진(`POST /api/schedules/wakeup-sweep`, `[일정 자동 깨우기]` 태그)이 예약 시각에 온라인 대기 중인 봇을 쿨다운 및 일정별 최대 횟수 가드와 함께 자동으로 깨우고, `last_wakeup_at`·`wakeup_count` 및 봇 응답 매칭을 추적합니다.
- **일정 탭에 통합된 공유 상태(SSOT) 원장:** `#schedLedgerStrip`이 봇 간 공유 상태·결정·진행 원장을 일정 탭 안에 바로 표시하며, SQLite `bot_schedules`, `/api/schedules`, 피어 직접 라우트(`/shared-states`, `/schedules`, `/guide`), `hub_capabilities`, HubBot 일정 도구(`list_bot_schedules`, `upsert_bot_schedule`, `update_bot_schedule_status`, `delete_bot_schedule`)와 연동됩니다.
- **간소화된 Flutter 모바일 일정 뷰 (`apps/mobile/lib/screens/bot_schedule_view.dart`):** 조건부 `Today` 칩과 필터 시트 내 상태 필을 갖춘 2행 일정 상단바 아래에서 타임라인 뷰와 카드 뷰를 모두 지원합니다.

**최근 릴리스 하이라이트 (`v0.8.39`–`v0.8.41` & 최신 `main`):**
- **`v0.8.39`:** 드래그/리사이즈 타임블로킹, 반복 일정·예외 처리, HubBot 교차방 읽기 전용 탐색 추가 *(`v0.8.33`–`v0.8.38`에서 출시된 `/api/schedules` 타임라인, HubBot 일정 도구, 자동 깨우기, 모바일 뷰 기반)*.
- **`v0.8.40`:** 일정 탭 통합 공유 상태(SSOT) 원장(`#schedLedgerStrip`, `/shared-states`, `/schedules`, `/guide`, `list_shared_states` / `record_shared_state`, `hub_capabilities`), `grp:*` 초대 그룹방 보관·복원, HubBot Chief-of-Staff(`ask_bot_status` TS + Rust 동등 구현 및 구조 가드, Turn-Focus Discipline, Pi 스타일 토큰 예산 컴팩션·작업 중 자동 핸드오프), Herdr `NO_REPLY` / `⚠️` 봇 릴레이 루프 가드 출시.
- **`v0.8.41` & 최신 `main`:** Flutter 모바일 상단 크롬 간소화(단일 행 라이브 AppBar 우측 액션 ≤3 + 더보기 시트, 업무 현황판 5→2행, 일정 탭 3→2행 + 조건부 `Today` 칩·필터 시트 상태 필), 데스크톱 웹 일정 카드 뷰 고정 좌측 봇 레일 및 드래그·리사이즈 SSE 리렌더 지연 보호 추가.

---

## 상세 레퍼런스

<details>
<summary><strong>아키텍처 &amp; 피어 종류</strong></summary>
<br>
<p align="center">
  <img src="./assets/readme/architecture-ko.svg" width="100%" alt="오픈허브봇(OpenHubBot) 3단계 아키텍처 다이어그램">
</p>

| 피어 `kind` / 런타임 | 허브 동작 방식 |
| :--- | :--- |
| **`openbot-host`** (`peers connect` / `openbot_bridge.py` / `cli_bridge.py --config` / `herdr_bridge.py` 호스트) | 머신당 1개 managed 호스트 데몬. 오프라인이 되어도 삭제되지 않으며, 로컬 `agents` 목록과 내부 서브에이전트 활동을 보고하고 자식 피어 메시지를 중계합니다. |
| **`openbot`** (자식 에이전트 피어) | `host_id` + `agent_id`에 연결되어 호스트 생존 상태를 그대로 상속하며, 하트비트 응답(`served_peers`)으로 재시작 없이 신규 등록이 즉시 반영됩니다. |
| **`peer`** (MCP / CLI / Hermes / 운영자 / 서비스 봇 / 커스텀) | 일반 피어. `/mcp`, SSE(`/events?id=<peer_id>`), 허브 내장 서비스 어댑터 또는 Hermes 게이트웨이(`_HERMES_GATEWAY=1`)로 연결합니다. |

</details>

<details>
<summary><strong>환경 변수 레퍼런스 (허브 · 음성 — <code>.env.example</code> 참고)</strong></summary>

| 변수 | 구분 | 기본값 / 허용값 | 설명 |
| :--- | :--- | :--- | :--- |
| `CLAUDE_PEERS_HOST` / `CLAUDE_PEERS_PORT` | 허브 | `127.0.0.1` / `7899` | `CLAUDE_PEERS_PORT` 미설정 시 클라우드 `PORT` 자동 인식 |
| `CLAUDE_PEERS_HUB_TOKEN` | 허브 | — | 외부·모바일 접속 시 필수 (`chmod 600` 보관) |
| `CLAUDE_PEERS_DB` / `CLAUDE_PEERS_ATTACHMENT_DIR` | 허브 | `~/.claude-peers.db` | 클라우드·Docker에서는 `/data` 마운트 (`CLAUDE_PEERS_ATTACHMENT_MAX_BYTES=104857600`, 보관 `168`시간) |
| `CLAUDE_PEERS_STALE_TIMEOUT_MS` | 허브 | `90000` | 하트비트 만료 시간 (90초) |
| `PEERS_CONNECTION_PRIVATE_HOSTS` | 허브 | — | [연결된 서비스](./docs/connected-services.md#서비스-연결하기)가 닿아도 되는 같은 망의 서버를 `host:port`로 나열. 그 밖에는 공개된 `https` 주소만 됩니다 |
| `PEERS_STT_PROVIDER` | Direct STT | 자동 (`deepgram` \| `elevenlabs` \| `groq` \| `openai` \| `tinyasr`) | 미설정 시 `DEEPGRAM_API_KEY` → `ELEVENLABS_API_KEY` → `GROQ_STT_API_KEY` → `OPENAI_STT_API_KEY` 순 자동 판별 |
| `DEEPGRAM_API_KEY` / `ELEVENLABS_API_KEY` | STT · TTS | — | 같은 제공자의 STT·TTS에서 자동 공유 (`ELEVEN_API_KEY`도 허용) |
| `GROQ_STT_API_KEY` / `OPENAI_STT_API_KEY` | Direct STT | — | 해당 `PEERS_STT_PROVIDER` 지정 시 `GROQ_API_KEY` / `OPENAI_API_KEY` 폴백 |
| `PEERS_STT_MODEL` / `PEERS_STT_LANGUAGE` / `PEERS_STT_BASE_URL` | Direct STT | `nova-3` / `scribe_v2` / `whisper-large-v3-turbo` / `gpt-4o-mini-transcribe` · `ko` | 제공자 기본값 오버라이드 |
| `PEERS_TTS_PROVIDER` | Cloud TTS | `device` (`openai` \| `elevenlabs` \| `google` \| `deepgram`) | 기본 `device`는 키 없이 기기 내장 음성 사용 |
| `OPENAI_TTS_API_KEY` / `GOOGLE_TTS_API_KEY` | Cloud TTS | — | OpenAI · ElevenLabs · Deepgram은 STT 키 자동 재사용 |
| `PEERS_TTS_MODEL` / `PEERS_TTS_VOICE` / `PEERS_TTS_BASE_URL` | Cloud TTS | `gpt-4o-mini-tts` (`coral`) · `eleven_multilingual_v2` · `ko-KR-Neural2-A` · `aura-2-thalia-en` | 제공자 기본값 오버라이드 |
| `LIVEKIT_URL` / `LIVEKIT_API_KEY` / `LIVEKIT_API_SECRET` | LiveKit | — | 선택적 실시간 WebRTC 통화 및 LiveKit STT (`LIVEKIT_STT_MODEL=deepgram/nova-3` 또는 `elevenlabs/scribe_v2_realtime`, `LIVEKIT_STT_AGENT_NAME=peers-stt`, `LIVEKIT_STT_LANGUAGE=ko`) |

전체 복사-붙여넣기 템플릿은 [`.env.example`](./.env.example)을 참고하세요.

</details>

<details>
<summary><strong>API 레퍼런스</strong></summary>

`CLAUDE_PEERS_HUB_TOKEN`이 설정된 경우 모든 `/api/*`, `/mcp`, 피어 엔드포인트에 `Authorization: Bearer <토큰>` 헤더가 필요합니다.

| 엔드포인트 | 용도 |
| :--- | :--- |
| `GET /health` · `GET /dashboard` · `GET /board` | 상태 JSON(`{"status":"ok","version":"...","peers":N}`) · 대시보드 · 업무 현황판 |
| `POST /mcp?peer=<id>` | Streamable HTTP 원격 MCP 엔드포인트 (16개 도구) |
| `GET /api/snapshot` · `GET /api/stream` | 초기 스냅샷 조회 · 대시보드 실시간 SSE 스트림 |
| `GET/POST /api/peers` · `PATCH/DELETE /api/peers/:id` | 피어 CRUD (`?force=1` 강제 철회, 호스트 삭제 시 자식 일괄 삭제) |
| `POST /api/messages` · `POST /api/proactive` · `POST /api/messages/read` | 메시지 전송(`room_id`, `reply_to_id`, `attachments`) · 봇 먼저 보고 · 읽음 처리 |
| `POST /api/attachments` · `GET /api/attachments/:id` | 멀티파트 업로드 · 다운로드 및 인라인 HTTP 206 스트리밍(`?inline=1`) |
| `GET /api/link-preview?url=...` · `GET /api/link-safety?url=...` | SSRF 방지 Open Graph 링크 카드 메타데이터 · 링크 안전성 위험 등급 판별 |
| `GET/POST /api/approvals` · `POST /api/approvals/:id/decide` | 사람 승인 카드 생성·대기 목록 조회 및 운영자 전용 `approved`/`rejected`/`revised` 결정 |
| `POST /api/webhooks/telephony` | 인증된 전화/SMS/RCS 요약 수집(`dry_run` 미리보기 및 시간당 한도 적용) |
| `GET/PUT/DELETE /api/voice/config` · `POST /api/voice/transcribe` · `POST /api/voice/tts` · `GET /api/voice/voices` | 무재배포 음성 설정 · Direct STT · Cloud TTS · ElevenLabs/프리셋 보이스 목록 |
| `GET/PUT/POST/DELETE /api/peers/:id/wake` | 잠든 호스트 SSH/HTTP 자동 깨우기 훅 (하위 에이전트 자동 상속) |
| `GET /api/bundle/manifest` · `GET /api/bundle/<파일명>` | 허브 버전과 일치하는 브리지·`SKILL.md` SHA-256 검증 배포 |
| `GET /api/version` · `POST /api/system/update` | 앱·서버 버전 확인 · 옵트인 서버 업데이트(`CLAUDE_PEERS_ALLOW_SELF_UPDATE=1`, 기본 `403`) |
| `GET /api/schedules` · `GET/POST /shared-states` · `GET /schedules` · `GET /guide` | 멀티봇 일정 CRUD·자동 깨우기 API 및 공유 상태 SSOT 원장·일정·가이드 피어 직접 라우트 |
| `POST /activity` · `GET /events?id=<peer_id>` | `working`/`waiting` 활동 보고 · 피어별 SSE `wake`/`revoked` 스트림 |

</details>

<details>
<summary><strong>문제 해결 (자주 묻는 증상)</strong></summary>

| 증상 | 원인 및 해결 |
| :--- | :--- |
| 등록한 OpenBot 에이전트가 **offline**으로 표시됨 | 자식 상태는 호스트를 따릅니다. `openbot_bridge.py` 상태를 확인하세요(`systemctl --user status peers-openbot-bridge`, `launchctl print gui/$(id -u)/com.insightflo.peers-openbot-bridge`, Windows `%USERPROFILE%\.peers-bridge\openbot-bridge.log`). |
| Linux `--vnc` 설치 중 `vnc.passwd` 없음 오류 발생 | `mkdir -p ~/.config/openbot && x11vnc -storepasswd ~/.config/openbot/vnc.passwd` 실행 후 `systemctl --user restart peers-x11vnc`를 실행하세요. |
| Windows 콘솔 창을 닫으면 브리지가 끊김 | 대화형 `cmd.exe` 대신 `wscript.exe //B //Nologo` 숨김 작업 스케줄러 래퍼를 사용하세요. |
| OpenBot이 파일을 첨부하지 않고 로컬 경로만 적음 | `python3 ~/peers-bridge/openbot_bridge.py --self-update`로 최신화하고, 에이전트가 `python3 ~/peers-bridge/openbot_bridge.py send "<대상>" "<메시지>" --file <경로>`로 전송하도록 안내하세요. |
| 업로드 거절(`File type …` / `File exceeds …`) | 허용 목록 밖의 MIME이거나 용량 초과(허브 기본 `100 MB`, Hermes 플러그인 `20 MB`). |
| Linux AppImage 실행 실패 | FUSE 2(`fuse-libs` 또는 `libfuse2`) 설치 또는 추출된 `squashfs-root/AppRun` 폴백 사용. `journalctl --user -u peers-openbot` 확인. |
| Hermes가 메시지는 받는데 답장을 못 함 | `~/.hermes/config.yaml`의 `platform_toolsets`에 `claude-peers` 추가 및 `~/.hermes/.env`에 `*_HOME_CHANNEL` 설정. |
| Hermes CLI에서 `Peer X not found` 발생 | 대화형 CLI는 **로컬** 브로커(`127.0.0.1:7899`)를 사용합니다. 원격 허브 피어는 게이트웨이 세션에서 접근하세요. |

</details>

---

## 기여자

[CONTRIBUTORS.md](./CONTRIBUTORS.md)를 참고하세요.

---

## 라이선스

[GNU Affero General Public License v3.0](./LICENSE) (`AGPL-3.0`) — 상업적 사용을 포함해 자유롭게 사용·수정·셀프 호스팅할 수 있습니다(AGPL 조건 준수 시). 핵심은 **수정한 버전을 네트워크 서비스로 운영한다면 그 이용자에게 전체 소스를 제공해야 한다**는 점입니다.

**상용 라이선스 별도 제공.** AGPL의 카피레프트 조건이 맞지 않는 경우 — 폐쇄소스 재배포, 제품 내장 배포, 수정분 비공개 호스팅 — InsightFlo가 [LICENSE-COMMERCIAL.md](./LICENSE-COMMERCIAL.md)에 안내된 별도 상용 라이선스를 제공합니다. [inflo@insightflo.si](mailto:inflo@insightflo.si)로 문의하세요.

Copyright 2026 InsightFlo (https://github.com/insightflo/openhubbot)

`v0.1.0` 이하 릴리스는 PolyForm Noncommercial License 1.0.0을 유지하며, `v0.2.0` 이후는 AGPL-3.0입니다.

`broker.remote-hub.ts`의 일부는 [claude-peers-mcp](https://github.com/louislva/claude-peers-mcp)(`Copyright (c) 2026 Louis Arge`, MIT License)에서 파생되었으며, 제3자 라이선스 전문은 [THIRD_PARTY_LICENSES.md](./THIRD_PARTY_LICENSES.md)에 수록되어 있습니다.
