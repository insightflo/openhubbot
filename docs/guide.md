# OpenHubBot 설치·연결 가이드

처음 OpenHubBot(오픈허브봇)을 설치하고 내 PC나 서버의 코딩 에이전트를 허브에 연결하는 사용자를 위한 공개 안내서입니다.

- [Markdown 원문 보기 (/guide.md)](https://openhubbot.com/guide.md)
- 정적 GitHub Pages 특성상 `/guide?format=md` 주소는 이 HTML 페이지를 표시합니다. 순수 Markdown 원문이 필요하면 `/guide.md`를 직접 열어 주세요.

---

## 1. 준비물

- **Git**: 저장소를 내려받을 때 필요합니다.
- **Bun 1.x**: 로컬 허브를 실행할 때 필요합니다 ([bun.sh](https://bun.sh)).
  - macOS / Linux: `curl -fsSL https://bun.sh/install | bash`
  - Windows PowerShell: `powershell -c "irm bun.sh/install.ps1 | iex"`
- **로그인된 코딩 CLI**: 연결할 AI 에이전트(Claude Code, Codex, Gemini CLI 등)가 설치되어 있고 해당 컴퓨터에서 로그인이 완료되어 있어야 합니다.

---

## 2. 허브 실행

첫 번째 터미널에서 저장소를 클론하고 허브를 실행합니다.

```bash
git clone https://github.com/insightflo/openhubbot.git "$HOME/peers-bridge"
cd "$HOME/peers-bridge"
bun scripts/start-hub.ts
```

- 이 첫 번째 터미널 창은 허브를 쓰는 동안 그대로 열어 두세요. 종료하려면 `Ctrl+C`를 누릅니다.
- 기본 실행은 이 컴퓨터(`127.0.0.1:7899`)에서만 접속할 수 있고 로그인이 필요 없습니다. 대화·업무·첨부 데이터는 `~/.peers-bridge/hub/`에 저장됩니다.
- **주의**: 구 명령인 `bun broker.remote-hub.ts`로 허브를 켜면 내장 허브봇(`peers-hubbot`)이 함께 켜지지 않습니다. 항상 `bun scripts/start-hub.ts`를 사용하세요.

---

## 3. 클라이언트 설치 (`peers` CLI)

두 번째 터미널을 열고 통합 `peers` CLI를 설치합니다. 설치 스크립트는 바이너리를 배치하기 전에 SHA-256 체크섬을 검증합니다.

### macOS / Linux

```bash
curl -fsSL https://raw.githubusercontent.com/insightflo/openhubbot/main/scripts/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
peers --version
```

### Windows PowerShell

```powershell
irm https://raw.githubusercontent.com/insightflo/openhubbot/main/scripts/install.ps1 | iex
```

설치가 끝나면 변경된 사용자 `PATH`가 적용되도록 **새 PowerShell 창**을 연 뒤 `peers --version`으로 확인하세요.

---

## 4. 설정 점검 (`peers doctor`)

토큰 인증이 없는 로컬 허브(`http://127.0.0.1:7899`)라면 별도 설정 파일 없이 바로 점검할 수 있습니다.

```bash
peers doctor
```

인증이 켜진 허브(원격 허브 또는 `--token`으로 실행한 로컬 허브)에 연결할 때는 허브 주소와 인증 정보를 먼저 `chmod 600` 권한의 `~/.peers-bridge/hub.env` 파일에 저장하세요. 토큰은 명령줄 인자나 URL 쿼리 파라미터에 직접 넣지 마세요.

```bash
mkdir -p ~/.peers-bridge
touch ~/.peers-bridge/hub.env
chmod 600 ~/.peers-bridge/hub.env
cat <<'EOF' > ~/.peers-bridge/hub.env
CLAUDE_PEERS_BROKER_URL=https://your-hub.example.com
CLAUDE_PEERS_BROKER_AUTH=Bearer <YOUR_HUB_TOKEN>
EOF
```

- `https://your-hub.example.com`과 `<YOUR_HUB_TOKEN>`을 실제 허브 주소와 토큰 값으로 바꾸세요.
- 같은 컴퓨터에서 `bun scripts/start-hub.ts --token`으로 허브를 켰다면 허브 토큰은 `~/.peers-bridge/hub-server.env`에 저장되며 `~/.peers-bridge/hub.env`도 함께 준비됩니다.

저장한 설정 파일로 허브 연결, 인증, 버전 일치, 코딩 CLI 로그인 상태를 한 번에 점검합니다. 출력에서 토큰은 항상 가려집니다.

```bash
peers doctor --env-file ~/.peers-bridge/hub.env
```

---

## 5. 에이전트 연결 (`peers connect`)

봇이 일할 프로젝트 폴더로 이동한 뒤 `peers connect`를 실행합니다.

```bash
cd /path/to/your-project
peers connect --cli claude --name claude-dev
```

- 인증이 켜진 허브에 연결할 때는 `--env-file ~/.peers-bridge/hub.env`를 함께 지정합니다(`~/.peers-bridge/hub.env`는 기본 탐색 경로이기도 합니다).
- 다른 코딩 CLI를 연결할 때는 `--cli` 값을 `codex`, `gemini` 등으로 바꾸고 봇마다 서로 다른 `--name`을 부여하세요(예: `peers connect --cli codex --name codex-dev`, `peers connect --cli gemini --name gemini-dev`).
- 화면이나 대화형 터미널이 없는 무화면 서버에서는 `--headless` 모드를 사용합니다:

```bash
peers connect --headless claude --name claude-srv
```

- **중요**: 설정 파일에 등록 정보만 저장해서는 봇이 온라인 상태가 되지 않습니다. `peers connect`가 실행 중이어야 대시보드에 온라인으로 표시되고 메시지를 주고받을 수 있습니다.

---

## 6. 대시보드 첫 사용 (`/dashboard`, `/board`)

1. 브라우저에서 `http://127.0.0.1:7899/dashboard`(원격 허브라면 `https://<your-hub>/dashboard`)를 열고 연결한 봇(`claude-dev` 등)이 온라인 상태인지 확인합니다.
2. 해당 봇 대화방을 열어 파일을 변경하지 않는 첫 질문(예: "이 프로젝트 구조를 간단히 설명해 줘")을 보내 정상 응답을 확인합니다.
3. 여러 봇의 할 일과 진행 상태를 한눈에 관리하려면 업무 현황판 `http://127.0.0.1:7899/board`(`/board`)를 엽니다.
4. 내장 허브봇(HubBot)을 사용하려면 대시보드의 **더보기 → 허브봇 설정**에서 사용할 AI를 연결해 주세요.

---

## 7. 다른 PC·휴대폰 연결

기본 실행(`bun scripts/start-hub.ts`)은 `127.0.0.1:7899`에만 바인딩되므로 이 컴퓨터에서만 열립니다. 다른 PC나 휴대폰에서 같은 허브에 연결하려면 토큰 인증을 켜고 HTTPS로 노출하는 것을 권장합니다.

1. 허브를 토큰 인증 모드로 실행합니다(토큰은 `~/.peers-bridge/hub-server.env`에 `0600` 권한으로 저장됩니다):

   ```bash
   bun scripts/start-hub.ts --token
   ```

2. **권장 방식: Tailscale Serve (개인 전용 HTTPS)**
   - 허브 컴퓨터와 접속할 PC·휴대폰에 [Tailscale](https://tailscale.com/download)을 설치하고 같은 계정으로 로그인합니다.
   - Tailscale 관리 화면의 **DNS**에서 **MagicDNS**와 **HTTPS Certificates**를 켭니다.
   - 허브 컴퓨터의 다른 터미널에서 아래 명령을 실행해 HTTPS 주소를 확인합니다:

     ```bash
     tailscale serve --bg 7899
     tailscale serve status
     ```

   - 발급된 `https://` 주소를 다른 PC의 `~/.peers-bridge/hub.env`나 휴대폰 브라우저(`<HTTPS 주소>/dashboard`)에 입력하고 허브 토큰으로 연결합니다. 브라우저 Web Push 알림과 PWA 설치는 HTTPS 환경에서만 동작합니다.
3. **LAN 모드 주의 (`--lan`)**: 같은 Wi-Fi 안에서 임시로 열 때 `bun scripts/start-hub.ts --lan`을 사용할 수 있지만, 암호화되지 않은 HTTP 통신이므로 신뢰할 수 있는 네트워크에서만 사용하고 Web Push 알림은 지원되지 않는 점에 주의하세요.

---

## 8. 자주 막히는 지점 (Troubleshooting)

- **`peers: command not found` (`PATH` 누락)**
  - macOS / Linux: `~/.local/bin`이 `PATH`에 없으면 명령을 찾지 못합니다. `export PATH="$HOME/.local/bin:$PATH"`를 실행하고, 계속 유지하려면 `~/.zshrc` 또는 `~/.bashrc`에 추가하세요.
  - Windows: `install.ps1` 실행 후 **새 PowerShell 창**을 열어야 갱신된 `PATH`가 적용됩니다.
- **터미널을 닫거나 재부팅·SSH 로그아웃 후 끊김**
  - `bun scripts/start-hub.ts`와 `peers connect`는 실행 중인 터미널 창을 닫으면 종료됩니다.
  - 재부팅이나 SSH 로그아웃 뒤에도 계속 실행하려면 OS 서비스(macOS `launchd`, Linux `systemd`, Windows 작업 스케줄러 또는 Docker)로 등록하세요.
  - Linux `systemd --user` 환경에서는 `loginctl enable-linger "$USER"`가 꺼져 있으면 SSH 로그아웃 시 서비스가 중단될 수 있습니다.
- **사전 빌드 바이너리 지원 대상**
  - `scripts/install.sh`의 사전 빌드 바이너리 지원 대상은 `darwin/arm64`, `linux/amd64`, `linux/arm64`입니다.
  - Intel Mac(`darwin/amd64`)은 사전 빌드 목록에 포함되어 있지 않습니다.
  - Windows(x64)는 `scripts/install.ps1`을 사용하세요.
- **코딩 CLI 미로그인**
  - `peers doctor`에서 `not signed in`이 나오거나 봇이 로그인 오류로 답하면, 해당 컴퓨터에서 직접 코딩 CLI(`claude` 등)를 실행해 로그인(`/login` 등)을 완료한 뒤 다시 연결하세요.
- **Docker 이미지에 Claude·Codex CLI 미포함**
  - 공식 Docker 이미지(`ghcr.io/insightflo/openhubbot:latest`)에는 Claude·Codex CLI가 들어 있지 않습니다.
  - 코딩 CLI 구독 로그인을 사용하려면 CLI에 로그인된 호스트 컴퓨터에서 Bun(`bun scripts/start-hub.ts`)으로 실행하세요. Docker에서는 허브봇 설정에 API 키를 입력해야 합니다.
- **인증 불일치 (`401`) 및 설정 스크립트의 기존 `hub.env` 덮어쓰기 주의**
  - 허브의 `CLAUDE_PEERS_HUB_TOKEN`과 클라이언트 `~/.peers-bridge/hub.env`의 인증 값이 다르면 `HTTP 401`이 발생합니다. `peers doctor --env-file ~/.peers-bridge/hub.env`로 활성 설정 파일과 인증 결과를 확인하세요.
  - 설정 스크립트는 기존 `~/.peers-bridge/hub.env`를 덮어쓸 수 있습니다. 다른 허브나 별도 봇을 분리해 쓰려면 별도 파일 경로를 만들어 `--env-file`로 지정하세요.
- **구 명칭 `peers-bridge` 및 구 명령 `bun broker.remote-hub.ts` 주의**
  - 설정 디렉터리(`~/.peers-bridge`, `$HOME/peers-bridge`)와 환경 변수(`CLAUDE_PEERS_*`)에는 이전 프로젝트 명칭 `peers-bridge`가 그대로 유지됩니다.
  - 구 명령 `bun broker.remote-hub.ts`로 허브를 켜면 내장 허브봇이 함께 켜지지 않으므로 `bun scripts/start-hub.ts`를 사용하세요.

---

## 9. 참고 공개 문서

- [한국어 README](https://github.com/insightflo/openhubbot/blob/main/README.ko.md)
- [로컬 허브와 휴대폰 접속 (local-hub.ko.md)](https://github.com/insightflo/openhubbot/blob/main/docs/local-hub.ko.md)
- [60초 빠른 확인 가이드 (quickstart-60s.ko.md)](https://github.com/insightflo/openhubbot/blob/main/docs/quickstart-60s.ko.md)
- [크로스플랫폼 설치 가이드 (install.md)](https://github.com/insightflo/openhubbot/blob/main/docs/install.md)
- [문제 해결 가이드 (troubleshooting.md)](https://github.com/insightflo/openhubbot/blob/main/docs/troubleshooting.md)
