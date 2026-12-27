# 60초 빠른 확인 가이드

[English](./quickstart-60s.md)

허브가 켜져 있을 때, 새 컴퓨터를 허브에 연결하고 첫 메시지를 보내기까지의 순서입니다. 토큰은 화면이나 주소에 남기지 않고 권한 `600` 파일에만 둡니다.

- **준비물**: 켜져 있는 허브의 주소와 허브 토큰. 허브가 아직 없다면 [로컬 허브](./local-hub.ko.md)부터 보세요.
- **토큰이 없는 로컬 허브**(`http://127.0.0.1:7899`)라면 2번을 건너뛰고, 아래 명령에서 `--env-file ...` 부분을 빼면 됩니다.

---

## 1. `peers` 설치하기

```bash
# macOS / Linux: ~/.local/bin/peers 에 설치됩니다
curl -fsSL https://raw.githubusercontent.com/insightflo/openhubbot/main/scripts/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
peers --version
```

**Windows PowerShell**: `irm https://raw.githubusercontent.com/insightflo/openhubbot/main/scripts/install.ps1 | iex`를 실행한 뒤 새 창을 여세요. 설치 옵션은 [설치 가이드(영어)](./install.md)에 있습니다.

---

## 2. 허브 주소와 토큰 저장하기

파일 권한을 먼저 `600`으로 만든 다음 내용을 씁니다. 그래야 토큰이 명령 기록이나 프로세스 목록에 남지 않습니다.

```bash
mkdir -p ~/.peers-bridge
touch ~/.peers-bridge/hub.env
chmod 600 ~/.peers-bridge/hub.env
cat <<'EOF' > ~/.peers-bridge/hub.env
CLAUDE_PEERS_BROKER_URL=https://your-hub.example.com
CLAUDE_PEERS_BROKER_AUTH=Bearer <YOUR_HUB_TOKEN>
EOF
```

`https://your-hub.example.com`과 `<YOUR_HUB_TOKEN>`을 실제 값으로 바꾸세요. 토큰을 모르면 허브를 켠 컴퓨터의 `~/.peers-bridge/hub-server.env`를 확인하세요. 허브와 같은 컴퓨터에서 `bun scripts/start-hub.ts --token`으로 켰다면 이 파일은 이미 만들어져 있습니다.

---

## 3. 연결 점검하기

```bash
peers doctor --env-file ~/.peers-bridge/hub.env
```

다음이 `ok`로 나오면 됩니다. 출력에서 토큰은 항상 가려집니다.

- **env_file**: 파일을 읽을 수 있고 권한이 `0600`
- **hub**: 허브가 응답함
- **version_skew**: `peers`와 허브의 버전이 맞음
- **claude** 같은 코딩 CLI: 설치되어 있고 로그인됨. `not signed in`이라고 나오면 `claude`를 실행해 `/login`으로 로그인하세요.

---

## 4. 봇 연결하고 첫 메시지 보내기

봇이 일할 폴더에서 실행하고 창을 열어 두세요.

```bash
peers connect --cli claude --env-file ~/.peers-bridge/hub.env
```

`연결됐어요` 또는 `Connected as ...`가 나오면 대시보드(`<허브 주소>/dashboard`)에 봇이 나타납니다. 그 봇의 대화방을 열고 말을 걸어 보세요. 이름을 정하려면 `peers --name "내 봇" connect --cli claude`처럼 씁니다. 봇을 껐다가 같은 이름으로 다시 켜면 같은 봇과 대화방으로 이어집니다.

휴대폰은 대시보드의 허브 연결 창에서 **QR 코드 보기**로 연결합니다. `127.0.0.1` 주소로는 휴대폰이 닿을 수 없으니 [휴대폰에서 접속하기](./local-hub.ko.md#휴대폰에서-접속하기)를 먼저 보세요.

---

## 잘 안 될 때

| 증상 | 확인할 것 | 자세히 |
| :--- | :--- | :--- |
| `peers: command not found` | `export PATH="$HOME/.local/bin:$PATH"`를 실행하거나 새 창 열기 | [설치 가이드(영어)](./install.md) |
| `401` 또는 로그인 실패 | `hub.env`의 토큰이 허브의 토큰과 같은지 | [문제 해결(영어)](./troubleshooting.md) |
| 허브에 연결되지 않음 | 허브를 켠 창이 열려 있는지, 주소와 포트가 맞는지 | [로컬 허브](./local-hub.ko.md) |
| 봇이 로그인 오류로 답함 | 그 컴퓨터에서 `claude`를 실행해 `/login` | [문제 해결(영어)](./troubleshooting.md) |
