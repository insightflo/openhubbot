# 로컬 허브와 휴대폰 접속

[English](./local-hub.md)

내 컴퓨터에서 월 0원으로 허브를 켜고, 필요하면 휴대폰과 다른 기기에서도 접속하는 방법입니다.

---

## 허브 켜기

[Bun](https://bun.sh) 1.x가 필요합니다. 저장소는 README와 같이 `~/peers-bridge`에 받았다고 가정합니다.

```bash
git clone https://github.com/insightflo/openhubbot.git "$HOME/peers-bridge"
bun ~/peers-bridge/scripts/start-hub.ts
```

허브와 허브봇이 함께 켜집니다. 브라우저에서 `http://127.0.0.1:7899/dashboard`를 여세요. 이대로는 이 컴퓨터에서만 열리고 로그인이 필요 없습니다. 끄려면 Ctrl+C를 누르세요.

| 상황 | 명령 |
| :--- | :--- |
| 이 컴퓨터에서만 쓰기 | `bun scripts/start-hub.ts` |
| 토큰으로 로그인하게 하기 | `bun scripts/start-hub.ts --token` |
| 같은 와이파이의 휴대폰과 다른 컴퓨터도 쓰기 | `bun scripts/start-hub.ts --lan` |

- **토큰**: `~/.peers-bridge/hub-server.env` 파일의 `CLAUDE_PEERS_HUB_TOKEN` 값입니다. 화면에는 나오지 않습니다.
- **데이터**: `~/.peers-bridge/hub/`에 대화, 업무, 첨부 파일이 저장됩니다. 예전 방식의 `~/.claude-peers.db`가 있으면 그 파일을 계속 씁니다.
- **허브봇 기록**: `~/.peers-bridge/logs/hubbot.log`

### Docker로 켜기

```bash
mkdir -p ~/.peers-bridge
[ -f ~/.peers-bridge/hub-server.env ] || (umask 077; echo "CLAUDE_PEERS_HUB_TOKEN=$(openssl rand -hex 32)" > ~/.peers-bridge/hub-server.env)
docker run -d --name peers-bridge --restart unless-stopped \
  -p 127.0.0.1:7899:7899 \
  -v peers_data:/data \
  --env-file ~/.peers-bridge/hub-server.env \
  ghcr.io/insightflo/openhubbot:latest
```

`docker compose`를 쓴다면 토큰은 저장소 폴더의 `.env`에 둡니다:

```bash
cd ~/peers-bridge
[ -f .env ] || (umask 077; echo "CLAUDE_PEERS_HUB_TOKEN=$(openssl rand -hex 32)" > .env)
docker compose up -d
```

Docker 이미지에는 Claude·Codex CLI가 없어서 허브봇에 구독 로그인을 쓸 수 없습니다. 허브봇 설정에 API 키를 넣거나, 구독을 쓰려면 CLI에 로그인된 컴퓨터에서 `start-hub.ts`로 켜세요.

---

## 휴대폰에서 접속하기

`127.0.0.1`은 "이 컴퓨터 자신"이라는 뜻이라 휴대폰에서는 열리지 않습니다. 방법은 셋입니다.

| 방법 | 채팅 | 휴대폰 알림 | 특징 |
| :--- | :---: | :---: | :--- |
| 같은 와이파이 (`--lan`) | 됨 | 브라우저 알림 안 됨 | 가장 간단하지만 암호화되지 않습니다. 집처럼 믿을 수 있는 네트워크에서만 쓰세요. |
| Tailscale | 됨 | 됨 | 추천. 밖에서도 되고 내 기기만 접속합니다. |
| Cloudflare Tunnel | 됨 | 됨 | 공개 주소가 생깁니다. 반드시 토큰을 쓰세요. |

### Tailscale로 접속하기

1. 허브 컴퓨터와 휴대폰에 [Tailscale](https://tailscale.com/download)을 설치하고 같은 계정으로 로그인합니다.
2. Tailscale 관리 화면의 **DNS**에서 **MagicDNS**와 **HTTPS Certificates**를 켭니다.
3. 허브를 `bun scripts/start-hub.ts --token`으로 켜고, 다른 창에서 실행합니다:

   ```bash
   tailscale serve --bg 7899
   tailscale serve status   # https://로 시작하는 내 주소가 나옵니다
   ```

4. 휴대폰에서 그 주소 뒤에 `/dashboard`를 붙여 열고 허브 토큰으로 로그인합니다.

---

## 잘 안 될 때

- **포트를 이미 쓰고 있다고 나올 때**: 허브가 벌써 켜져 있을 수 있습니다. 대시보드 주소를 먼저 열어 보세요. 다른 포트를 쓰려면 `CLAUDE_PEERS_PORT=7900 bun scripts/start-hub.ts`처럼 켭니다.
- **허브봇이 꺼져 있다고 나올 때**: 허브를 `bun broker.remote-hub.ts`로 켜면 허브봇은 켜지지 않습니다. 끄고 `bun scripts/start-hub.ts`로 다시 켜세요.
- **`--lan`인데 휴대폰에서 안 열릴 때**: 컴퓨터 방화벽에서 `bun`의 들어오는 연결을 허용하고, 휴대폰이 같은 와이파이에 있는지 확인하세요. 손님용 와이파이는 기기끼리의 연결을 막는 경우가 많습니다.
- **Tailscale 주소가 502를 낼 때**: 허브가 켜져 있는지 확인하고 `tailscale serve reset && tailscale serve --bg 7899`를 실행하세요.

방화벽 명령, 인증서, 역방향 프록시 설정은 [영어 문서](./local-hub.md)에 더 자세히 있습니다. 백업은 [저장소와 백업(영어)](./storage-and-backup.md)을 보세요.
