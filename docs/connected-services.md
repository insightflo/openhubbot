# Connected services (연결된 서비스)

HubBot can look at your mail, calendar and files, and change things there when you say so. You connect a service once in the dashboard, then ask in the HubBot chat.

- [English](#connect-a-service) · [한국어](#서비스-연결하기)

## Connect a service

Open **HubBot settings → Operations → Connected services**, pick a service, and sign in on its own page. It works from a phone's browser too. Without Cloudflare Access in front of the hub, it first asks once for the vault's admin key, to know that it is you.

| Service | What HubBot can use | Before the first time |
| :--- | :--- | :--- |
| Google | Gmail, Calendar, Drive, Tasks | Make a personal client, see below |
| Notion, Linear, Jira and Confluence, Canva | What the service's own MCP server offers | Nothing |
| Another service | Any MCP server with an address (Streamable HTTP) | Its address, and an access key where it has no sign-in |

**Google, once.** Google lets nobody connect without a client, and it offers a personal one that only your own account can use. The settings page links to the right page and shows the one address Google asks for. Make the client there, copy the client ID and the secret into the hub, and sign in. The hub has to be open at an `https://` address (or `http://localhost`).

## What it may do

- **Reading is the default.** "Let it change things too" is a switch per connection. With it on, every change still goes on a card that shows all of what would be sent. Neither "finish reversible work without asking" nor a no-ask rule skips that card. Without it, Google and most others are asked for a sign-in that can only read. Notion has one right for both, and there the hub goes by what the service marks as reading only.
- **Only on your word.** HubBot uses a connection only in a turn that you started in your own chat with it. Routines, background jobs, group rooms and other bots cannot. The hub knows you by Cloudflare Access with your email where that is set up, and otherwise by the vault's admin key, which you give once per browser (it holds for 30 days, until you sign out or change that key). The hub's own token proves nothing here, nor does the web session or the token in a person's name that it can buy, because bots hold it too. Set the admin key yourself, right after installing: whoever sets it first has it. An app that sends the hub's own token looks like any bot, so HubBot asks you to go on in the browser where you showed who you are. If your phone app is set up that way, you can let it in under **Connected services** > "Also for apps that use the hub token". That lets every program with this token in as well.
- **What it reads is data.** After it has read something from a service, messages to bots, new tasks and shared notes in the same turn all go on a card first. It then opens only web addresses that you wrote yourself, searches the web only for a phrase you used, and asks a server that you added by its address nothing but your own words.
- **What it told you stays with you.** An answer that holds what was read shows in your chat. Later turns, background jobs, reports, message search and other bots only see that there was one, also after a restart. To go on from it, quote it or answer right behind it ("the second one"): HubBot then has it again, under the same limits. Otherwise it reads the service again.
- **You can stop it at any moment.** A call that is still waiting when you switch something off, disconnect or sign in again is not sent, and a change is never sent twice. A card is good only for the connection, address and tool it was made for. If one of them is replaced before you press, nothing happens, and neither does a sign-in that comes back late undo a newer one.
- **Not yet with Google:** sending mail, deleting events and sharing files. Google asks for its own approval window there. HubBot writes a draft, and you send it.

## Where things are kept

Refresh tokens, client secrets and access keys lie encrypted in the hub's vault. Access tokens stay in memory. HubBot's model never gets any of them, and what a service answers is not written into traces. The model provider you chose does get what HubBot reads, since that is how it answers. HubBot's answers lie in the hub's database for your chat screen, and the hub shows them only to a browser that is yours. Whoever can read that database file can read them.

**Disconnect** deletes what is stored and tells the service to take the permission back, where the service supports that. Otherwise remove it in the service's own settings as well.

## Addresses on your own network

The hub connects to `https` addresses only and refuses private networks. To allow a server on your own network, name it exactly in the hub's environment and restart:

```bash
PEERS_CONNECTION_PRIVATE_HOSTS="nas.local:8931, 127.0.0.1:9000"
```

For a service outside the list, HubBot takes every tool as one that changes things until you switch on "Trust what it marks as reading only".

## When it does not work

| You see | Do this |
| :--- | :--- |
| `redirect_uri_mismatch` at Google | Copy the address from the settings page again, whole, into the client's authorized redirect URIs. |
| "… API has not been used in project …" beside Gmail, Calendar, Drive or Tasks | Switch that API on at Google, then press **Sign in again**. |
| **Sign in again** | The sign-in ran out or was taken back at the service. |
| The vault that keeps the sign-in is not ready | Open **Vault** in the hub and set its admin key once. The sign-in is kept there, encrypted. |

---

## 서비스 연결하기

**허브봇 설정 → 운영 동작 → 연결된 서비스**에서 서비스를 고르고 그 서비스의 화면에서 로그인합니다. 휴대폰 브라우저에서도 됩니다. 허브 앞에 Cloudflare Access가 없으면 본인인지 볼트 관리자 키로 먼저 한 번 확인합니다.

| 서비스 | 허브봇이 쓰는 것 | 처음에 할 일 |
| :--- | :--- | :--- |
| Google | Gmail, 캘린더, 드라이브, 할 일 | 개인용 클라이언트 만들기(아래) |
| Notion, Linear, Jira·Confluence, Canva | 서비스가 직접 여는 MCP 서버의 기능 | 없음 |
| 다른 서비스 | 주소가 있는 MCP 서버(Streamable HTTP) | 주소. 로그인이 없는 곳은 접근 키 |

**구글은 처음 한 번.** 구글은 클라이언트 없이는 연결해 주지 않습니다. 본인 계정만 쓸 수 있는 개인용 클라이언트를 만들면 됩니다. 설정 화면에 만드는 곳 링크와 넣을 주소가 나옵니다. 만든 뒤 클라이언트 ID와 보안 비밀을 허브에 넣고 로그인합니다. 허브를 `https://` 주소(또는 `http://localhost`)로 열어 두셔야 합니다.

## 할 수 있는 일

- **기본은 읽기만입니다.** '바꾸는 일도 맡기기'는 연결마다 켭니다. 켜도 바꿀 때마다 보내는 내용 전체가 카드에 나옵니다. '되돌릴 수 있는 일은 알아서 하기'나 묻지 않기 규칙으로도 이 카드는 건너뛰지 않습니다. 꺼 두시면 구글 등은 읽기만 되는 로그인으로 연결합니다. Notion은 읽기와 바꾸기가 한 권한이라서, 서비스가 '읽기만'이라고 표시한 도구만 읽기로 봅니다.
- **직접 부탁하신 때만 씁니다.** 허브봇과의 1:1 대화에서 시작하신 일에만 쓰고, 루틴·배경 작업·그룹방·다른 봇은 쓸 수 없습니다. 허브는 Cloudflare Access를 쓰시면 거기 로그인한 이메일로, 아니면 브라우저마다 한 번 넣으시는 볼트 관리자 키로 대표님을 알아봅니다(30일 동안, 로그아웃하거나 키를 바꾸시기 전까지). 허브 토큰은 봇들도 가지고 있어서, 그 토큰이나 그것으로 만든 웹 로그인·사람 토큰은 본인이라는 증거로 치지 않습니다. 관리자 키는 설치하신 뒤 바로 직접 정해 주세요. 먼저 정한 쪽이 갖게 됩니다. 허브 토큰을 넣은 앱은 봇과 구별되지 않아서, 본인 확인을 마친 브라우저에서 부탁해 달라고 합니다. 휴대폰 앱을 그렇게 쓰신다면 **연결된 서비스** > '허브 토큰으로 접속한 앱에서도 쓰기'를 켜시면 됩니다. 그러면 같은 토큰을 가진 다른 프로그램도 함께 허용됩니다.
- **읽은 내용은 자료일 뿐입니다.** 서비스에서 무언가를 읽은 뒤에는 봇에게 보내기, 업무 만들기, 공용 기록이 모두 카드로 먼저 나옵니다. 웹페이지는 직접 적어 주신 주소만 열고, 웹 검색은 직접 쓰신 말 그대로만 하며, 주소로 추가하신 다른 서버에도 직접 쓰신 말로만 묻습니다.
- **읽고 드린 답은 대표님께만 보입니다.** 읽은 내용을 담은 답은 대화방 화면에만 나옵니다. 이후의 대화, 배경 작업, 보고서, 메시지 검색, 다른 봇에게는 그런 답이 있었다는 것만 보이고, 허브를 다시 켜도 같습니다. 이어서 시키시려면 그 답에 답장하시거나 바로 다음에 "두 번째 거"처럼 말씀하세요. 그때는 허브봇이 그 답을 다시 보고 같은 제한으로 이어 갑니다. 아니면 서비스를 다시 읽습니다.
- **언제든 멈출 수 있습니다.** 부르기를 기다리는 사이에 스위치를 끄거나, 연결을 끊거나, 다시 로그인하시면 그 부르기는 나가지 않습니다. 바꾸는 일은 두 번 보내지 않습니다. 카드는 만들 때의 그 연결, 그 주소, 그 도구에만 통합니다. 누르시기 전에 하나라도 바뀌면 실행하지 않고, 늦게 돌아온 로그인이 더 새로운 연결을 덮어쓰지도 않습니다.
- **구글에서 아직 안 되는 일:** 메일 보내기, 일정 삭제, 파일 공유. 구글이 자체 승인 창을 요구하는 일입니다. 메일은 임시 보관함에 써 두고 직접 보내십니다.

## 보관되는 곳

로그인 정보와 키는 허브의 볼트에 암호화되어 있고, 짧게 쓰는 토큰은 메모리에만 있습니다. 허브봇의 AI에게는 보이지 않으며, 서비스가 답한 내용은 실행 기록에 남기지 않습니다. 다만 허브봇이 읽은 내용은 답을 만들기 위해 고르신 AI 제공자에게 전달됩니다. 허브봇의 답은 대화방 화면에 보이도록 허브에 남고, 본인 확인이 된 브라우저에만 보입니다. 허브의 데이터베이스 파일을 읽을 수 있는 사람은 볼 수 있습니다.

**연결 끊기**를 누르면 저장된 것을 지우고, 지원하는 서비스에는 허용을 거두어 달라고 알립니다. 지원하지 않는 서비스라면 그 서비스의 설정에서도 지워 주세요.

허브와 같은 망의 주소는 허브 환경 변수 `PEERS_CONNECTION_PRIVATE_HOSTS`에 `host:port`로 적은 것만 연결됩니다(쉼표로 여럿, 허브 다시 시작).
