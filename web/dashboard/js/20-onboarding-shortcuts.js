// --- Progressive Sidebar Setup Wizard (#installDetails) ---
let installWizTarget = 'mcp';
let installWizStep = 1;
const installWizDone = new Set();
function installWizardToken(include) {
 return snippetHubToken(include);
}
function hubEnvFileLines(origin, tok, extraLines = []) {
 const lines = ['CLAUDE_PEERS_BROKER_URL=' + origin];
 if (tok) lines.push('CLAUDE_PEERS_BROKER_AUTH=' + tok);
 return lines.concat(extraLines);
}
function brokerAuthInstallerArg(tok) {
 return tok ? ' --broker-auth "' + tok + '"' : '';
}
function buildInstallWizardSteps(target, includeTok) {
 if (target === 'openbot-linux' || target === 'openbot-mac') target = 'herdr';
 if (!['appbot', 'cloud', 'mcp', 'herdr', 'hermes'].includes(target)) target = 'mcp';
 const origin = text(location.origin || 'http://127.0.0.1:7899');
 const tok = installWizardToken(includeTok);
 if (target === 'appbot') {
  return [
   {
    titleKo: '1단계 · 앱봇 (피클 · 부이) 등록',
    titleEn: 'Step 1 · Register the App Bot (Pickle · Bui)',
    descKo: '먼저 앱봇을 허브에 등록하세요. 이미 등록했다면 다음 단계로 바로 넘어가면 됩니다.',
    descEn: 'Register the App Bot on the hub first. If it is already registered, continue to the next step.',
    actionBtn: { labelKo: '+ 앱봇 등록 창 열기', labelEn: '+ Open App Bot Registration', cls: 'primary', onClick: () => { openRegisterModal('service'); const sel = $('servicePreset'); if (sel) { sel.value = 'pickle'; sel.dispatchEvent(new Event('change', { bubbles: true })); } } },
   },
   {
    titleKo: '2단계 · 토큰 없는 연결 글 + Vault ID/PW',
    titleEn: 'Step 2 · Token-free prompt + Vault ID/PW',
    descKo: '연결 글에는 허브 토큰을 넣지 않습니다. 앱봇이 물어보면 Peer ID를 Vault ID로, 허브 토큰(PEERS_BRIDGE_TOKEN)을 Vault PW로 복사해 알려 주세요.',
    descEn: 'The setup prompt never embeds the hub token. When the App Bot asks, copy the Peer ID as the Vault ID and the hub token (PEERS_BRIDGE_TOKEN) as the Vault PW.',
    cmds: [
     { titleKo: '앱봇 대화창에 붙여넣는 연결 글 예시 (토큰 없음)', titleEn: 'Token-free App Bot prompt example', cmd: buildAppBotVaultPrompt('<YOUR_PEER_ID>', 'AppBot', origin, !!stripBearerPrefix(effectiveMcpToken())) },
    ],
    liveCheck: true,
   },
  ];
 }
 if (target === 'cloud') {
  return [
   {
    titleKo: '1단계 · 클라우드 봇 등록',
    titleEn: 'Step 1 · Register the Cloud Bot',
    descKo: 'Muse · GrokBot · 기타 웹 봇을 허브에 등록하세요. Muse처럼 전용 Linux 인스턴스가 제공되면 내 PC 설치 없이 봇 인스턴스에 실시간 브릿지를 바로 설치할 수 있습니다.',
    descEn: 'Register Muse, GrokBot, or another web bot on the hub. On a provided Linux instance such as Muse, install the real-time bridge directly on the bot instance—no PC bridge needed.',
    actionBtn: { labelKo: '+ 클라우드 봇 등록 창 열기', labelEn: '+ Open Cloud Bot Registration', cls: 'primary', onClick: () => { openRegisterModal('service'); const sel = $('servicePreset'); if (sel) { sel.value = 'muse'; sel.dispatchEvent(new Event('change', { bubbles: true })); } } },
   },
   {
    titleKo: '2단계 · 봇 자체 대화창에 프롬프트 붙여넣기',
    titleEn: 'Step 2 · Paste the prompt into the bot chat',
    descKo: '등록 후 나오는 설정 프롬프트를 봇 자체 대화창에 전송하세요. Muse 전용 인스턴스는 30초 폴링 워처(peers_inbox_watch.py + 15초 훅, 대기 토큰 0)를 기본 설치하고, 백그라운드 불가 샌드박스만 무출력(quiet) inbox --coalesce 폴백을 씁니다.',
    descEn: 'Send the generated setup prompt directly in the cloud bot\'s own chat. On Muse\'s provided instance it installs the 30s inbox polling watcher (peers_inbox_watch.py + 15s hook, zero idle tokens) by default, falling back to quiet inbox --coalesce only when background execution is unavailable.',
    cmds: [
     { titleKo: '클라우드 봇 설정 프롬프트 예시 (토큰 없음)', titleEn: 'Token-free cloud bot setup prompt example', cmd: buildCloudAgentPrompt('Muse', {}, { includeToken: false, peerId: '' }) },
    ],
    liveCheck: true,
   },
  ];
 }
 if (target === 'mcp') {
  const aiAuth = hubAuthorizationValue(includeTok);
  const aiServerCfg = { url: origin + '/mcp' };
  if (aiAuth) aiServerCfg.headers = { Authorization: aiAuth };
  const aiJsonCfg = JSON.stringify({ mcpServers: { 'peers-bridge': aiServerCfg } }, null, 2);
  const aiUrlCfg = [
   '① ' + t('연결 주소 (URL)', 'Connection URL') + ': ' + origin + '/mcp',
   '② ' + t('인증 비밀번호 (헤더 값)', 'Auth password (header value)') + ': ' + (aiAuth || t('인증 없음', 'No auth required')),
  ].join('\n');
  return [
   {
    titleKo: '1단계 · AI 앱 연결 설정 열기 (가장 쉬움)',
    titleEn: 'Step 1 · Open AI App Connection Settings (Easiest)',
    descKo: 'Python 설치나 SSH 로그인 없이 URL + 인증 헤더 또는 JSON만 AI 앱(Claude · Cursor 등)에 붙여넣으면 8종 MCP 툴이 자동 활성화됩니다.',
    descEn: 'No Python or SSH needed — paste one Streamable HTTP URL + header or JSON into Claude, Cursor, or another AI app to unlock all 8 MCP tools.',
    actionBtn: { labelKo: '💬 AI 앱 연결 창 열기', labelEn: '💬 Open AI App Connection', cls: 'primary', onClick: () => openMcpDialog(selected || '') },
    cmds: [
     { titleKo: '간단 주소 + 인증 비밀번호', titleEn: 'Simple URL + auth password', cmd: aiUrlCfg },
     { titleKo: 'Cursor · Claude 데스크톱 JSON', titleEn: 'Cursor / Claude Desktop JSON', cmd: aiJsonCfg },
    ],
   },
   {
    titleKo: '2단계 · 앱에서 테스트 & 연결 확인',
    titleEn: 'Step 2 · Test in App & Verify Connection',
    descKo: '설정을 저장한 뒤 봇 대화창에서 "연결된 봇 목록 보여줘"라고 말하면 자동으로 허브에 연결됩니다.',
    descEn: 'After saving the MCP config, ask your bot "List connected peers" to verify the connection.',
    liveCheck: true,
   },
  ];
 }
 if (target === 'herdr') {
  const cliBotCmd = buildCliBotAgentSnippet({ cli: 'auto', label: 'Coding-CLI-Bot', includeToken: includeTok, origin });
  const openbotCmd = buildPeersOpenBotSnippet({ label: 'OpenBot-Host', includeToken: includeTok, origin });
  const doctorCmd = buildPeersDoctorCommand();
  const cliChoiceCmd = [
   '# auto 대신 사용할 CLI를 하나만 골라 --cli 값을 바꾸세요: claude · codex · gemini · agy · pi · opencode · grok',
   'PEERS_BIN="$(command -v peers || echo "$HOME/.local/bin/peers")" && "$PEERS_BIN" connect --env-file ~/.peers-bridge/hub.env --cli claude --name \'Claude-CLI-Bot\' --setup-mcp',
  ].join('\n');
  const headlessCmd = buildPeersHeadlessSnippet({ cli: 'auto', label: 'Coding-CLI-Bot', includeToken: includeTok, origin });
  const herdrLiveCmd = buildPeersHerdrLiveSessionCommand();
  const legacyCliCmd = buildLegacyCliBotAgentSnippet({ cli: 'auto', label: 'Coding-CLI-Bot', includeToken: includeTok, origin });
  const legacyEnvLines = hubEnvFileLines(origin, tok);
  const legacyEnvCmd = [
   'mkdir -p ~/.config/peers-bridge',
   'touch ~/.config/peers-bridge/hub.env',
   'chmod 600 ~/.config/peers-bridge/hub.env',
   "cat > ~/.config/peers-bridge/hub.env <<'EOF'",
   ...legacyEnvLines,
   'EOF',
   'chmod 600 ~/.config/peers-bridge/hub.env',
  ].join('\n');
  const legacyCfgCmd = [
   "cat > ~/.config/peers-bridge/herdr.json <<'EOF'",
   '{',
   '  "host_name": "Herdr-PC",',
   '  "sessions": [',
   '    { "alias": "MyCLI", "terminal": "<hc-session-name>", "cli": "claude" }',
   '  ]',
   '}',
   'EOF',
  ].join('\n');
  const legacyHerdrCmd = [
   '# Legacy Python path for live Herdr (hc) terminal users only — prefer peers connect --herdr above when possible',
   tok === '<YOUR_HUB_TOKEN>' ? '# Replace <YOUR_HUB_TOKEN> with your real hub token before running.' : '',
   'git clone https://github.com/insightflo/peers-bridge.git "$HOME/peers-bridge"',
   legacyEnvCmd,
   legacyCfgCmd,
   'hc ls',
   'python3 "$HOME/peers-bridge/herdr_bridge.py" --env-file ~/.config/peers-bridge/hub.env --config ~/.config/peers-bridge/herdr.json',
  ].filter(line => line !== '').join('\n\n');
  const legacyFullCmd = [
   '# Legacy Python fallbacks — use these only when the unified peers binary cannot run in this environment',
   '## cli_bridge.py fallback',
   legacyCliCmd,
   '## herdr_bridge.py fallback',
   legacyHerdrCmd,
  ].join('\n\n');
  return [
   {
    titleKo: '1단계 · OpenBot 또는 코딩 CLI 상시 봇 실행 (권장)',
    titleEn: 'Step 1 · Run OpenBot or a Coding CLI Bot with the peers Binary (Recommended)',
    descKo: 'Python 설치나 git clone 없이 OpenBot 호스트 또는 Claude Code · Codex · Gemini · agy · Pi · OpenCode · Grok을 상시 자동응답 봇으로 실행합니다. 허더(Herdr) 터미널이 필요 없는 Headless CLI 모드(--headless)도 같은 방식으로 동작합니다. hub.env(chmod 600)를 먼저 저장하고 install.sh가 OS/아키텍처에 맞는 단일 peers 바이너리를 안전하게 설치합니다.',
    descEn: 'Run an OpenBot host or Claude Code, Codex, Gemini, agy, Pi, OpenCode, or Grok as an always-on auto-reply agent with no Python setup and no git clone. Headless CLI mode (--headless) works the same way and needs no Herdr terminal. The snippet writes hub.env (chmod 600) first, then install.sh safely installs the correct single peers binary for the OS/architecture.',
    cmds: [
     { titleKo: 'OpenBot 호스트 안전한 1-커맨드 설치·연결', titleEn: 'OpenBot host safe 1-command install & connect', cmd: openbotCmd },
     { titleKo: '코딩 CLI 안전한 1-커맨드 설치·실행 (--cli auto --setup-mcp)', titleEn: 'Coding CLI safe 1-command install & launch (--cli auto --setup-mcp)', cmd: cliBotCmd },
    ],
   },
   {
    titleKo: '2단계 · peers doctor 점검 & CLI/Herdr 선택',
    titleEn: 'Step 2 · peers doctor Check & CLI/Herdr Selection',
    descKo: '--setup-mcp는 선택한 CLI에 peers-bridge MCP 도구도 함께 등록합니다. peers doctor로 CLI 인식과 허브 연결을 점검하고, auto가 다른 CLI를 고르면 --cli를 직접 지정하세요. 기존 live Herdr(hc) 세션은 peers connect --herdr로 연결할 수 있습니다. 세 가지 대화 입출력 방식 중에서 고르세요 — Headless CLI(peers connect --headless, 터미널·허더 불필요) · Herdr 실시간 터미널(peers connect --herdr) · ACP 상주 프로세스(peers connect --acp).',
    descEn: '--setup-mcp also registers peers-bridge MCP tools in the selected CLI. Use peers doctor to verify CLI detection and hub reachability, or set --cli explicitly if auto picks the wrong one. Existing live Herdr(hc) sessions can connect with peers connect --herdr. Choose one of three chat I/O modes — Headless CLI (peers connect --headless, no terminal or Herdr needed), Herdr live terminal (peers connect --herdr), or ACP resident process (peers connect --acp).',
    cmds: [
     { titleKo: '설치 점검 (peers doctor)', titleEn: 'Diagnostics (peers doctor)', cmd: doctorCmd },
     { titleKo: 'Headless CLI 모드 연결 (peers connect --headless · 허더 불필요)', titleEn: 'Headless CLI mode (peers connect --headless · no Herdr needed)', cmd: headlessCmd },
     { titleKo: 'CLI 직접 선택 예시 (--cli)', titleEn: 'Explicit CLI example (--cli)', cmd: cliChoiceCmd },
     { titleKo: 'live Herdr(hc) 세션 연결 (peers connect --herdr)', titleEn: 'Connect live Herdr(hc) sessions (peers connect --herdr)', cmd: herdrLiveCmd },
    ],
   },
   {
    titleKo: '3단계 · 대시보드 연결 확인',
    titleEn: 'Step 3 · Verify on Dashboard',
    descKo: '몇 초 안에 봇이 ONLINE으로 나타납니다. Python 레거시 경로는 peers 바이너리를 실행할 수 없는 제한된 환경에서만 펼쳐서 사용하세요.',
    descEn: 'The bot appears ONLINE within seconds. Open the Python legacy paths only when the unified peers binary cannot run in a restricted environment.',
    extraDetails: { summaryKo: '레거시 · Python cli_bridge.py / herdr_bridge.py 설정', summaryEn: 'Legacy · Python cli_bridge.py / herdr_bridge.py setup', titleKo: 'Python 레거시 명령', titleEn: 'Legacy Python commands', cmd: legacyFullCmd },
    liveCheck: true,
   },
  ];
 }
 if (target === 'openbot-linux') {
  const hostLabel = t('OpenBot-서버', 'OpenBot-Server');
  const openbotCmd = buildPeersOpenBotSnippet({ label: hostLabel, includeToken: includeTok, origin });
  const doctorCmd = buildPeersDoctorCommand();
  const manualUnit = [
   'mkdir -p ~/.config/systemd/user',
   'cat > ~/.config/systemd/user/peers-openbot-bridge.service <<EOF',
   '[Unit]',
   'Description=peers-bridge OpenBot host',
   'After=network-online.target',
   '',
   '[Service]',
   'ExecStart=/usr/bin/env python3 $HOME/peers-bridge/openbot_bridge.py',
   'Restart=always',
   'RestartSec=5',
   '',
   '[Install]',
   'WantedBy=default.target',
   'EOF',
   'systemctl --user daemon-reload && systemctl --user enable --now peers-openbot-bridge',
  ].join('\n');
  const legacyOpenbotCmd = [
   '# Legacy Python openbot_bridge.py path — prefer peers connect --openbot above when possible',
   'git clone https://github.com/insightflo/peers-bridge.git "$HOME/peers-bridge"',
   'mkdir -p ~/.config/peers-bridge',
   'touch ~/.config/peers-bridge/hub.env',
   'chmod 600 ~/.config/peers-bridge/hub.env',
   "cat > ~/.config/peers-bridge/hub.env <<'EOF'",
   ...hubEnvFileLines(origin, tok, ['CLAUDE_PEERS_NAME=' + hostLabel]),
   'EOF',
   'chmod 600 ~/.config/peers-bridge/hub.env',
   'python3 "$HOME/peers-bridge/openbot_bridge.py"',
  ].join('\n');
  return [
   {
    titleKo: '1단계 · peers 바이너리로 OpenBot 호스트 연결 (권장)',
    titleEn: 'Step 1 · Connect the OpenBot Host with the peers Binary (Recommended)',
    descKo: 'OpenBot 앱이 이미 이 Linux 서버에서 실행 중이라면 Python 설치 없이 단일 peers 바이너리로 호스트 브리지를 연결합니다. 앱 자체가 아직 없다면 2단계 설치를 먼저 끝낸 뒤 이 명령을 실행하세요.',
    descEn: 'If the OpenBot app is already running on this Linux server, connect the host bridge with the single Python-free peers binary. If the app itself is not installed yet, finish Step 2 first and then run this command.',
    cmds: [
     { titleKo: '안전한 1-커맨드 설치·연결 (peers connect --openbot)', titleEn: 'Safe 1-command install & connect (peers connect --openbot)', cmd: openbotCmd },
    ],
    extraDetails: { summaryKo: '레거시 · Python openbot_bridge.py 직접 실행', summaryEn: 'Legacy · run Python openbot_bridge.py directly', titleKo: 'openbot_bridge.py 레거시 명령', titleEn: 'Legacy openbot_bridge.py commands', cmd: legacyOpenbotCmd },
   },
   {
    titleKo: '2단계 · OpenBot 앱이 없다면 설치',
    titleEn: 'Step 2 · Install the OpenBot App if Needed',
    descKo: '앱 자체가 아직 없는 새 Linux 서버에서는 기존 설치 스크립트가 Xvfb·AppImage·로그인 준비까지 가장 빠르게 해결합니다. 설치 후에는 위 peers connect --openbot 경로를 사용하세요.',
    descEn: 'On a fresh Linux server without the app, the existing installer is still the fastest way to prepare Xvfb, the AppImage, and first login. After installation, prefer the peers connect --openbot path above.',
    cmds: [
     { titleKo: '저장소 받기', titleEn: 'Clone repository', cmd: 'git clone https://github.com/insightflo/peers-bridge.git "$HOME/peers-bridge" && cd "$HOME/peers-bridge"' },
     { titleKo: 'VNC 비밀번호 생성 (--vnc 사용 시 필수)', titleEn: 'Create VNC password (required for --vnc)', cmd: 'mkdir -p ~/.config/openbot && x11vnc -storepasswd ~/.config/openbot/vnc.passwd' },
     { titleKo: 'OpenBot 앱 설치 실행 (--vnc 선택)', titleEn: 'Install the OpenBot app (--vnc optional)', cmd: 'bash scripts/install-openbot-host-linux.sh --repo "$PWD" --name "' + hostLabel + '" --broker-url "' + origin + '"' + brokerAuthInstallerArg(tok) + ' --vnc' },
    ],
    extraDetails: { summaryKo: '수동 systemd user 유닛 설정 (레거시 Python 브리지)', summaryEn: 'Manual systemd user unit (legacy Python bridge)', cmd: manualUnit },
   },
   {
    titleKo: '3단계 · 연결 확인 & 에이전트 등록',
    titleEn: 'Step 3 · Verify Connection & Register Agents',
    descKo: 'peers doctor로 허브 연결과 OpenBot 감지를 점검하세요. 호스트가 ONLINE으로 나타나면 [+ 새 봇 추가 → OpenBot 에이전트]에서 하위 봇을 등록합니다.',
    descEn: 'Use peers doctor to verify hub connectivity and OpenBot detection. Once the host appears ONLINE, register child agents under [+ New Peer → OpenBot agent].',
    cmds: [
     { titleKo: '설치 점검 (peers doctor)', titleEn: 'Diagnostics (peers doctor)', cmd: doctorCmd },
    ],
    actionBtn: { labelKo: '+ OpenBot 에이전트 등록 열기', labelEn: '+ Register OpenBot Agents', onClick: () => openRegisterModal('openbot') },
    liveCheck: true,
   },
  ];
 }
 if (target === 'openbot-mac') {
  const openbotCmd = buildPeersOpenBotSnippet({ label: 'OpenBot-Mac', includeToken: includeTok, origin });
  const doctorCmd = buildPeersDoctorCommand();
  const macEnv = [
   'git clone https://github.com/insightflo/peers-bridge.git "$HOME/peers-bridge"',
   'mkdir -p ~/.config/peers-bridge',
   'touch ~/.config/peers-bridge/hub.env',
   'chmod 600 ~/.config/peers-bridge/hub.env',
   "cat > ~/.config/peers-bridge/hub.env <<'EOF'",
   ...hubEnvFileLines(origin, tok, ['CLAUDE_PEERS_NAME=OpenBot-Mac']),
   'EOF',
   'chmod 600 ~/.config/peers-bridge/hub.env',
  ].join('\n');
  const plistCmd = [
   'mkdir -p ~/Library/LaunchAgents ~/Library/Logs',
   'cat > ~/Library/LaunchAgents/com.insightflo.peers-openbot-bridge.plist <<EOF',
   '<?xml version="1.0" encoding="UTF-8"?>',
   '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">',
   '<plist version="1.0">',
   '<dict>',
   '  <key>Label</key><string>com.insightflo.peers-openbot-bridge</string>',
   '  <key>ProgramArguments</key>',
   '  <array>',
   '    <string>/usr/bin/env</string>',
   '    <string>python3</string>',
   '    <string>$HOME/peers-bridge/openbot_bridge.py</string>',
   '  </array>',
   '  <key>RunAtLoad</key><true/>',
   '  <key>KeepAlive</key><true/>',
   '  <key>StandardOutPath</key><string>$HOME/Library/Logs/openbot-peers-bridge.out.log</string>',
   '  <key>StandardErrorPath</key><string>$HOME/Library/Logs/openbot-peers-bridge.err.log</string>',
   '</dict>',
   '</plist>',
   'EOF',
  ].join('\n');
  const launchCmd = [
   'launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/com.insightflo.peers-openbot-bridge.plist',
   'tail -n 40 -f ~/Library/Logs/openbot-peers-bridge.err.log',
  ].join('\n');
  const legacyMacCmd = [
   '# Legacy Python openbot_bridge.py + launchd path — prefer peers connect --openbot above when possible',
   macEnv,
   plistCmd,
   launchCmd,
  ].join('\n\n');
  return [
   {
    titleKo: '1단계 · peers 바이너리로 OpenBot-Mac 연결 (권장)',
    titleEn: 'Step 1 · Connect OpenBot on macOS with the peers Binary (Recommended)',
    descKo: 'Mac에 OpenBot 앱이 설치·로그인돼 있다면 Python이나 launchd plist 없이 단일 peers 바이너리로 호스트 브리지를 연결합니다. 앱 자체는 기존 OpenBot 설치 경로를 그대로 사용하세요.',
    descEn: 'If the OpenBot app is installed and signed in on your Mac, connect the host bridge with the single peers binary — no Python or launchd plist needed. Keep using the normal OpenBot app installation itself.',
    cmds: [
     { titleKo: '안전한 1-커맨드 설치·연결 (peers connect --openbot)', titleEn: 'Safe 1-command install & connect (peers connect --openbot)', cmd: openbotCmd },
    ],
    extraDetails: { summaryKo: '레거시 · Python openbot_bridge.py + launchd 설정', summaryEn: 'Legacy · Python openbot_bridge.py + launchd setup', titleKo: 'openbot_bridge.py 레거시 명령', titleEn: 'Legacy openbot_bridge.py commands', cmd: legacyMacCmd },
   },
   {
    titleKo: '2단계 · 연결 확인 & 에이전트 등록',
    titleEn: 'Step 2 · Verify Connection & Register Agents',
    descKo: 'peers doctor로 허브 연결과 OpenBot 감지를 점검하세요. 약 15초 안에 Mac 호스트가 ONLINE으로 표시되면 하위 봇을 등록할 수 있습니다.',
    descEn: 'Use peers doctor to verify hub connectivity and OpenBot detection. Within ~15 s your Mac should appear ONLINE and its child agents can be registered.',
    cmds: [
     { titleKo: '설치 점검 (peers doctor)', titleEn: 'Diagnostics (peers doctor)', cmd: doctorCmd },
    ],
    actionBtn: { labelKo: '+ OpenBot 에이전트 등록 열기', labelEn: '+ Register OpenBot Agents', onClick: () => openRegisterModal('openbot') },
    liveCheck: true,
   },
  ];
 }
 if (target === 'hermes') {
  const hermesApiSetup = [
   'hermes config set API_SERVER_ENABLED true',
   'hermes config set API_SERVER_KEY "<strong-key-at-least-16-chars>"',
   'hermes gateway restart',
  ].join('\n');
  const hermesConnectSetup = [
   'mkdir -p ~/.config/peers-bridge',
   'touch ~/.config/peers-bridge/hub.env',
   'chmod 600 ~/.config/peers-bridge/hub.env',
   "cat > ~/.config/peers-bridge/hub.env <<'EOF'",
   ...hubEnvFileLines(origin, tok, ['CLAUDE_PEERS_NAME=Hermes']),
   'EOF',
   'chmod 600 ~/.config/peers-bridge/hub.env',
   'peers --env-file ~/.config/peers-bridge/hub.env --name Hermes connect --hermes',
  ].join('\n');
  const hermesMultiProfile = [
   'hermes profile create <name> --clone   # clones the default profile including API_SERVER_KEY',
   'peers --env-file ~/.config/peers-bridge/hub.env --name Hermes connect --hermes --profiles default,<name>',
  ].join('\n');
  const rawBase = 'https://raw.githubusercontent.com/insightflo/peers-bridge/main';
  const legacyHermesInstall = [
   'mkdir -p ~/.hermes/plugins/claude_peers_bridge',
   'cd ~/.hermes/plugins/claude_peers_bridge',
   'curl -fsSL "' + origin + '/api/bundle/hermes_bridge.py" -o bridge.py || curl -fsSL "' + rawBase + '/bridge.py" -o bridge.py',
   'curl -fsSL "' + origin + '/api/bundle/hermes_init.py" -o __init__.py || curl -fsSL "' + rawBase + '/__init__.py" -o __init__.py',
   'curl -fsSL "' + origin + '/api/bundle/hermes_schemas.py" -o schemas.py || curl -fsSL "' + rawBase + '/schemas.py" -o schemas.py',
   'curl -fsSL "' + origin + '/api/bundle/hermes_plugin.yaml" -o plugin.yaml || curl -fsSL "' + rawBase + '/plugin.yaml" -o plugin.yaml',
   'python3 -m py_compile bridge.py && echo OK',
  ].join('\n');
  return [
   {
    titleKo: '1단계 · Hermes Gateway API Server 켜기',
    titleEn: 'Step 1 · Enable the Hermes Gateway API Server',
    descKo: 'Hermes Agent v1.0.0 Bot Mode는 127.0.0.1:8642의 단일 멀티플렉스 게이트웨이를 사용합니다. API_SERVER_KEY는 16자 이상이어야 하고, 이름 있는 프로필(~/.hermes/profiles/<name>/.env)에는 각각 키가 필요합니다.',
    descEn: 'Hermes Agent v1.0.0 Bot Mode uses one multiplexed gateway on 127.0.0.1:8642. API_SERVER_KEY must be at least 16 characters, and each named profile under ~/.hermes/profiles/<name>/.env needs its own key.',
    cmds: [
     { titleKo: 'API Server 활성화·강한 키 설정·재시작', titleEn: 'Enable API Server, set a strong key, restart', cmd: hermesApiSetup },
    ],
   },
   {
    titleKo: '2단계 · peers connect --hermes 실행 (권장)',
    titleEn: 'Step 2 · Run peers connect --hermes (Recommended)',
    descKo: '통합 peers 브리지가 기본 프로필과 hermes profile create로 만든 모든 봇을 자동 발견해 허브에 연결합니다. canonical Bot Chat, 실시간 루틴·도구 활동, Hermes 아바타를 지원합니다.',
    descEn: 'The unified peers bridge auto-discovers the default profile and every hermes profile create bot, then connects them to the hub with canonical Bot Chat sync, real-time routine/tool activity, and the Hermes avatar.',
    cmds: [
     { titleKo: '허브 env 저장 후 멀티봇 브리지 실행', titleEn: 'Save hub env, then run the multi-bot bridge', cmd: hermesConnectSetup },
    ],
    docLink: { labelKo: '📖 Hermes Bot Mode 전체 가이드', labelEn: '📖 Full Hermes Bot Mode Guide', href: 'https://github.com/insightflo/peers-bridge/blob/main/docs/hermes-bot.md' },
    liveCheck: true,
   },
   {
    titleKo: '3단계 · 선택 · 멀티봇 프로필 또는 레거시 플러그인',
    titleEn: 'Step 3 · Optional Multi-Bot Profiles or Legacy Plugin',
    descKo: 'hermes profile create <name> --clone은 API_SERVER_KEY를 자동 복사합니다. 통합 peers 브리지를 쓸 수 없는 경우에만 아래 레거시 게이트웨이 플러그인을 펼쳐 사용하세요.',
    descEn: 'hermes profile create <name> --clone copies API_SERVER_KEY automatically. Open the legacy gateway plugin only when the unified peers bridge cannot run.',
    cmds: [
     { titleKo: '멀티봇 프로필 복제·연결 예시', titleEn: 'Clone and connect multi-bot profiles', cmd: hermesMultiProfile },
    ],
    extraDetails: { summaryKo: '레거시 · Hermes 게이트웨이 플러그인 설치', summaryEn: 'Legacy · Hermes gateway plugin install', titleKo: '레거시 claude_peers_bridge 플러그인 다운로드', titleEn: 'Legacy claude_peers_bridge plugin download', cmd: legacyHermesInstall },
    docLink: { labelKo: '📖 docs/hermes-bot.md', labelEn: '📖 docs/hermes-bot.md', href: 'https://github.com/insightflo/peers-bridge/blob/main/docs/hermes-bot.md' },
    liveCheck: true,
   },
  ];
 }
 return buildInstallWizardSteps('mcp', includeTok);
}
let installSnippetRevealed = false;
function renderInstallWizard() {
 const root = $('installWizardBody');
 if (!root) return;
 if (installWizTarget === 'openbot-linux' || installWizTarget === 'openbot-mac') installWizTarget = 'herdr';
 const tabLabels = {
  appbot: ['앱봇 (피클 · 부이)', 'App Bot (Pickle · Bui)'],
  cloud: ['클라우드 봇 (뮤즈 · 그록봇)', 'Cloud Bot (Muse · GrokBot)'],
  herdr: ['내 PC·서버 봇 (OpenBot · 코딩 CLI)', 'PC/Server Bot (OpenBot · Coding CLI)'],
  mcp: ['AI 앱 (Claude · Cursor)', 'AI App (Claude · Cursor)'],
  hermes: ['Hermes 연결 안내 보기', 'Hermes Connection Guide'],
 };
 for (const b of document.querySelectorAll('#installTargetTabs button[data-target], #installHermesDetails button[data-target]')) {
  const pair = tabLabels[b.dataset.target];
  if (pair) setKubBtnLabel(b, t(pair[0], pair[1]));
  b.setAttribute('aria-pressed', String(b.dataset.target === installWizTarget));
 }
 if ($('installTargetTabs')) $('installTargetTabs').setAttribute('aria-label', t('설치 대상 봇 선택', 'Select setup target'));
 const hermesSummary = $('installHermesSummary') || document.querySelector('#installHermesDetails > summary');
 if (hermesSummary) hermesSummary.textContent = t('고급 · Hermes', 'Advanced · Hermes');
 const installTokWrap = $('installIncludeTokenWrap') || ($('installIncludeToken') && $('installIncludeToken').closest('label'));
 if (installTokWrap) installTokWrap.hidden = installWizTarget === 'appbot' || installWizTarget === 'cloud';
 if ($('installIncludeTokenLabel')) $('installIncludeTokenLabel').textContent = t('토큰 자동 포함', 'Include saved token');
 const includeTok = !!($('installIncludeToken') && $('installIncludeToken').checked);
 const showTokWarn = !(installWizTarget === 'appbot' || installWizTarget === 'cloud') && includeTok;
 if (!showTokWarn) installSnippetRevealed = false;
 const warnBadge = $('installTokenWarnBadge');
 if (warnBadge) {
  warnBadge.hidden = !showTokWarn;
  warnBadge.textContent = t(I18N['onboarding.install.token_warn'].ko, I18N['onboarding.install.token_warn'].en);
 }
 const revealBtn = $('installRevealSnippetBtn');
 if (revealBtn) {
  revealBtn.hidden = !showTokWarn;
  revealBtn.setAttribute('aria-pressed', String(installSnippetRevealed));
  revealBtn.textContent = installSnippetRevealed
   ? t(I18N['onboarding.token.hide'].ko, I18N['onboarding.token.hide'].en)
   : t(I18N['onboarding.token.reveal'].ko, I18N['onboarding.token.reveal'].en);
  revealBtn.setAttribute('aria-label', installSnippetRevealed
   ? t('스니펫 토큰 숨기기', 'Hide token in preview snippet')
   : t('스니펫 토큰 표시', 'Reveal token in preview snippet'));
 }
 const steps = buildInstallWizardSteps(installWizTarget, includeTok);
 const maskOpts = { maskSecret: showTokWarn && !installSnippetRevealed, secretToken: effectiveMcpToken() };
 if (installWizStep < 1) installWizStep = 1;
 if (installWizStep > steps.length) installWizStep = steps.length;
 const dots = $('installStepDots');
 if (dots) {
  const dFrag = document.createDocumentFragment();
  for (let i = 1; i <= steps.length; i++) {
   const isDone = installWizDone.has(i) && i !== installWizStep;
   const d = el('button', 'wiz-dot' + (i === installWizStep ? ' active' : (isDone ? ' done' : '')), isDone ? '✓' : String(i));
   d.type = 'button';
   d.title = t(i + '단계로 이동', 'Go to step ' + i);
   d.addEventListener('click', () => { installWizStep = i; renderInstallWizard(); });
   dFrag.append(d);
  }
  dots.replaceChildren(dFrag);
 }
 const cur = steps[installWizStep - 1];
 const frag = document.createDocumentFragment();
 const box = el('div', 'install-option recommended');
 box.append(el('h3', '', t(cur.titleKo, cur.titleEn)));
 if (cur.descKo || cur.descEn) box.append(el('p', 'form-note', t(cur.descKo || '', cur.descEn || '')));
 if (cur.actionBtn) {
  const row = el('div', 'group'); row.style.margin = '8px 0';
  const ab = el('button', cur.actionBtn.cls || '', t(cur.actionBtn.labelKo, cur.actionBtn.labelEn));
  ab.type = 'button';
  ab.addEventListener('click', cur.actionBtn.onClick);
  row.append(ab);
  box.append(row);
 }
 if (Array.isArray(cur.cmds) && cur.cmds.length) {
  const list = el('div', 'wiz-subcmd-list');
  renderSubCmdCards(list, cur.cmds, maskOpts);
  box.append(list);
 }
 if (cur.extraDetails) {
  const det = document.createElement('details'); det.className = 'sub';
  det.append(el('summary', '', t(cur.extraDetails.summaryKo, cur.extraDetails.summaryEn)));
  const wrap = el('div', 'wiz-subcmd-list');
  renderSubCmdCards(wrap, [{ titleKo: cur.extraDetails.titleKo || 'systemd 유닛 명령', titleEn: cur.extraDetails.titleEn || 'systemd unit commands', cmd: cur.extraDetails.cmd }], maskOpts);
  det.append(wrap);
  box.append(det);
 }
 if (cur.docLink) {
  const row = el('div', 'group'); row.style.marginTop = '8px';
  const a = el('a', 'attachment', t(cur.docLink.labelKo, cur.docLink.labelEn));
  a.href = cur.docLink.href; a.target = '_blank'; a.rel = 'noopener noreferrer';
  row.append(a);
  box.append(row);
 }
 if (cur.liveCheck) {
  const nonHuman = peers().filter(p => !isHuman(p));
  const onlineNow = nonHuman.filter(online);
  const liveRow = el('div', 'wiz-live-row' + (onlineNow.length ? ' ok' : ''));
  liveRow.append(el('span', '', onlineNow.length
   ? t('🟢 현재 온라인 봇/호스트 ' + onlineNow.length + '개 (전체 ' + nonHuman.length + '개)', '🟢 ' + onlineNow.length + ' online bots/hosts (' + nonHuman.length + ' total)')
   : t('⏳ 아직 온라인 봇이 없습니다 (전체 ' + nonHuman.length + '개)', '⏳ No online bots yet (' + nonHuman.length + ' total)')));
  const refBtn = el('button', '', t('🔄 새로고침', '🔄 Refresh'));
  refBtn.type = 'button';
  refBtn.addEventListener('click', async () => {
   refBtn.disabled = true;
   try { await refresh(); } catch {}
   finally { refBtn.disabled = false; renderInstallWizard(); }
  });
  liveRow.append(refBtn);
  box.append(liveRow);
 }
 frag.append(box);
 root.replaceChildren(frag);
 const prevBtn = $('installPrevBtn'), nextBtn = $('installNextBtn');
 if (prevBtn) {
  prevBtn.hidden = installWizStep <= 1;
  prevBtn.textContent = t('← 이전', '← Back');
 }
 if (nextBtn) {
  if (installWizStep < steps.length) {
   nextBtn.hidden = false;
   nextBtn.textContent = t('완료 · 다음 단계 →', 'Done · Next Step →');
  } else {
   nextBtn.hidden = true;
  }
 }
}
function renderInstallWizardIfOpen() {
 const det = $('installDetails');
 if (det && det.open) renderInstallWizard();
}
if ($('installDetails')) {
 $('installDetails').addEventListener('toggle', () => {
  if ($('installDetails').open) { ensureMcpTokenLoaded(); renderInstallWizard(); }
  else { installSnippetRevealed = false; }
 });
}
for (const b of document.querySelectorAll('#installTargetTabs button[data-target], #installHermesDetails button[data-target]')) {
 b.addEventListener('click', () => {
  installWizTarget = b.dataset.target || 'mcp';
  installWizStep = 1;
  installWizDone.clear();
  renderInstallWizard();
 });
}
if ($('installIncludeToken')) $('installIncludeToken').addEventListener('change', () => {
 if (!$('installIncludeToken').checked) installSnippetRevealed = false;
 renderInstallWizard();
});
if ($('installRevealSnippetBtn')) $('installRevealSnippetBtn').addEventListener('click', () => {
 installSnippetRevealed = !installSnippetRevealed;
 renderInstallWizard();
});
if ($('installPrevBtn')) $('installPrevBtn').addEventListener('click', () => { installWizStep = Math.max(1, installWizStep - 1); renderInstallWizard(); });
if ($('installNextBtn')) $('installNextBtn').addEventListener('click', () => { installWizDone.add(installWizStep); installWizStep += 1; renderInstallWizard(); });

// --- First-Time Installer Onboarding Wizard (#onboardingDialog) ---
const ONBOARD_DISMISS_KEY = LEGACY_ONBOARDING_DISMISSED_KEY;
let onboardingStep = 1;
const onboardingDone = new Set();
let onboardingChoice = 'ai-app';
let onboardingAutoChecked = false;
let obLiveTimerId = null;
let obLiveStartedAt = 0;
let obLiveLastCheckedAt = 0;
function isOnboardingDismissed() {
 return readUnifiedOnboardingDismissed(typeof localStorage !== 'undefined' ? localStorage : null);
}
function stopOnboardingLiveTimer() {
 if (obLiveTimerId !== null) {
  clearInterval(obLiveTimerId);
  obLiveTimerId = null;
 }
}
function updateOnboardingLiveMeta() {
 const meta = $('obLiveMeta');
 const dlg = $('onboardingDialog');
 if (!dlg || !dlg.open || onboardingStep !== 3) {
  stopOnboardingLiveTimer();
  return;
 }
 if (!meta) return;
 const elapsed = obLiveStartedAt > 0 ? formatElapsedMmSs(Date.now() - obLiveStartedAt) : '00:00';
 const checkedStr = obLiveLastCheckedAt > 0 ? new Date(obLiveLastCheckedAt).toTimeString().slice(0, 8) : '—';
 meta.textContent = t('대기 ' + elapsed + ' · 마지막 확인 ' + checkedStr, 'Waiting ' + elapsed + ' · Last checked ' + checkedStr);
}
function startOnboardingLiveTimer() {
 const dlg = $('onboardingDialog');
 if (!dlg || !dlg.open || onboardingStep !== 3) {
  stopOnboardingLiveTimer();
  return;
 }
 if (!obLiveStartedAt) obLiveStartedAt = Date.now();
 if (!obLiveLastCheckedAt) obLiveLastCheckedAt = Date.now();
 updateOnboardingLiveMeta();
 if (obLiveTimerId === null) {
  obLiveTimerId = setInterval(updateOnboardingLiveMeta, 1000);
 }
}
function maybeAutoOpenOnboarding() {
 if (onboardingAutoChecked) return;
 onboardingAutoChecked = true;
 if (isOnboardingDismissed()) return;
 const nonHuman = peers().filter(p => !isHuman(p));
 if (nonHuman.length > 0) return;
 const blocked = ['tokenDialog', 'messengerDialog', 'registerDialog', 'onboardingDialog', 'svcGuideDialog', 'mcpDialog']
  .some(id => { const d = $(id); return d && d.open; });
 if (blocked) return;
 openOnboardingDialog(1);
}
function openOnboardingDialog(step = 1) {
 const dlg = $('onboardingDialog'); if (!dlg) return;
 onboardingStep = Math.max(1, Math.min(3, step));
 status('obMeStatus', '');
 if ($('obConnBadge')) { $('obConnBadge').hidden = true; $('obConnBadge').textContent = ''; $('obConnBadge').className = 'ob-conn-badge'; }
 obLiveStartedAt = 0;
 obLiveLastCheckedAt = Date.now();
 if (!dlg.open) dlg.showModal();
 renderOnboardingDialog();
 ensureMcpTokenLoaded();
}
function renderOnboardingIfOpen() {
 const dlg = $('onboardingDialog');
 if (dlg && dlg.open) renderOnboardingDialog();
}
function renderOnboardingDialog() {
 const dlg = $('onboardingDialog'); if (!dlg) return;
 if ($('obTitle')) setKubBtnLabel('obTitle', t('OpenHubBot 빠른 시작', 'OpenHubBot Quick Start'));
 if ($('obSubtitle')) $('obSubtitle').textContent = t('처음 설치하셨나요? 3단계로 첫 번째 봇을 연결하고 바로 대화를 시작해 보세요.', 'New here? Connect your first bot in 3 quick steps and start chatting right away.');
 if ($('obStepTab1')) $('obStepTab1').textContent = t('1 · 허브 & 내 프로필', '1 · Hub & Profile');
 if ($('obStepTab2')) $('obStepTab2').textContent = t('2 · 첫 봇 선택', '2 · Pick First Bot');
 if ($('obStepTab3')) $('obStepTab3').textContent = t('3 · 연결 & 감지', '3 · Connect & Detect');
 if ($('obIncludeTokenLabel')) $('obIncludeTokenLabel').textContent = t('토큰 자동 포함', 'Include saved token');
 if ($('obDismissBtn')) $('obDismissBtn').textContent = t('다시 보지 않기', "Don't show again");
 if ($('obDocsLink')) setKubBtnLabel('obDocsLink', t('소개 페이지', 'Overview Page'));
 if ($('obCloseBtn')) $('obCloseBtn').textContent = t('닫기', 'Close');

 const humanPeer = peers().find(isHuman);
 const nonHumanPeers = peers().filter(p => !isHuman(p));
 const onlineNonHuman = nonHumanPeers.filter(online);
 if (humanPeer) onboardingDone.add(1);
 if (nonHumanPeers.length > 0) { onboardingDone.add(1); onboardingDone.add(2); onboardingDone.add(3); }

 const stepper = $('obStepper');
 if (stepper) {
  for (const tab of stepper.querySelectorAll('.wiz-step-tab')) {
   const n = Number(tab.dataset.step);
   const isDone = onboardingDone.has(n) && n !== onboardingStep;
   tab.classList.toggle('active', n === onboardingStep);
   tab.classList.toggle('done', isDone);
   tab.setAttribute('aria-current', n === onboardingStep ? 'step' : 'false');
   const badge = tab.querySelector('.wiz-step-badge');
   if (badge) badge.textContent = isDone ? '✓' : String(n);
  }
 }
 $('obStep1').hidden = onboardingStep !== 1;
 $('obStep2').hidden = onboardingStep !== 2;
 $('obStep3').hidden = onboardingStep !== 3;

 // Step 1: Hub & Operator Profile
 if (onboardingStep === 1) {
  if ($('obStep1Title')) $('obStep1Title').textContent = t('1단계 · 허브 연결과 내 프로필 확인', 'Step 1 · Verify Hub & Your Profile');
  if ($('obCopyHubUrlBtn')) {
   setKubBtnLabel('obCopyHubUrlBtn', t('허브 주소 복사', 'Copy Hub URL'));
   $('obCopyHubUrlBtn').setAttribute('aria-label', t('허브 주소 복사', 'Copy hub URL'));
  }
  if ($('obTestConnBtn')) {
   setKubBtnLabel('obTestConnBtn', t('연결 테스트', 'Test Connection'));
   $('obTestConnBtn').setAttribute('aria-label', t('허브 연결 테스트', 'Test hub connection'));
  }
  const list = $('obHubStatusList');
  if (list) {
   const frag = document.createDocumentFragment();
   const hubItem = el('div', 'ob-status-item ok');
   const hubMain = el('div', 'ob-status-main');
   const hubIco = el('span', 'ob-status-ico'); hubIco.setAttribute('aria-hidden', 'true'); hubIco.append(createKubaiIcon('check', { size: 'sm' }));
   hubMain.append(hubIco, (() => {
    const d = document.createElement('div');
    d.append(el('strong', '', t('허브 정상 연결됨', 'Hub Connected')), el('small', '', location.origin + ' · ' + (effectiveMcpToken() ? t('인증 토큰 저장됨', 'Auth token saved') : t('로컬 무인증 모드', 'Local open mode'))));
    return d;
   })());
   hubItem.append(hubMain);
   frag.append(hubItem);

   const meItem = el('div', 'ob-status-item ' + (humanPeer ? 'ok' : 'warn'));
   const meMain = el('div', 'ob-status-main');
   const meIco = el('span', 'ob-status-ico'); meIco.setAttribute('aria-hidden', 'true'); meIco.append(createKubaiIcon(humanPeer ? 'check' : 'user', { size: 'sm' }));
   meMain.append(meIco, (() => {
    const d = document.createElement('div');
    d.append(
     el('strong', '', humanPeer ? t('내 프로필 준비 완료: ★ ' + peerLabel(humanPeer), 'Your Profile Ready: ★ ' + peerLabel(humanPeer)) : t('"★ 나" 운영자 프로필 만들기 (권장)', 'Create Your "★ Me" Operator Profile (Recommended)')),
     el('small', '', humanPeer ? t('봇들이 이 프로필로 직접 답장과 알림을 보낼 수 있습니다.', 'Bots can reply and notify you directly using this profile.') : t('내 프로필이 있어야 봇들이 대화방으로 답장과 푸시 알림을 보낼 수 있습니다.', 'Creating your operator profile lets bots reply and send notifications to you.'))
    );
    return d;
   })());
   meItem.append(meMain);
   if (!humanPeer) {
    const createBtn = el('button', 'primary', t('+ "★ 나" 프로필 만들기', '+ Create "★ Me" Profile'));
    createBtn.type = 'button';
    createBtn.addEventListener('click', async () => {
     createBtn.disabled = true;
     status('obMeStatus', '');
     try {
      await api('/api/peers', { method: 'POST', body: JSON.stringify({ alias: 'Me', role: 'human', summary: 'Operator (Human)' }) });
      await refresh();
      onboardingDone.add(1);
      status('obMeStatus', t('✅ "★ 나" 프로필이 생성되었습니다!', '✅ "★ Me" profile created!'), 'success');
      renderOnboardingDialog();
     } catch (err) {
      status('obMeStatus', '⚠️ ' + err.message, 'error');
     } finally {
      createBtn.disabled = false;
     }
    });
    meItem.append(createBtn);
   }
   frag.append(meItem);
   list.replaceChildren(frag);
  }
 }

 // Step 2: Choose first bot type
 if (onboardingStep === 2) {
  if ($('obStep2Title')) $('obStep2Title').textContent = t('2단계 · 연결할 첫 번째 봇 카드를 고르세요', 'Step 2 · Choose Your First Bot Card');
  if ($('obStep2Desc')) $('obStep2Desc').textContent = t('카드를 클릭하면 맞춤 연결 단계로 바로 이동합니다. 나중에 언제든 다른 봇도 추가할 수 있습니다.', 'Click any card to jump straight to tailored setup instructions. You can add more bots anytime.');
  const grid = $('obChoiceGrid');
  if (grid) {
   const choices = [
    { key: 'appbot', kubIcon: 'smartphone', titleKo: '앱봇 (피클 · 부이)', titleEn: 'App Bot (Pickle · Bui)', badgeKo: '가장 쉬움', badgeEn: 'Easiest', descKo: 'iOS · Mac 앱 대화창에 연결 글 하나만 붙여넣기', descEn: 'Paste one setup message into the iOS/Mac app chat' },
    { key: 'cloud', kubIcon: 'cloud', titleKo: '클라우드 봇 (뮤즈 · 그록봇)', titleEn: 'Cloud Bot (Muse · GrokBot)', badgeKo: '', badgeEn: '', descKo: 'Muse(전용 인스턴스 실시간 브릿지 · 대기 토큰 0) · GrokBot · 웹 봇 연결', descEn: 'Muse (provided instance real-time bridge, zero idle tokens), GrokBot, or web bot' },
    { key: 'herdr', kubIcon: 'laptop', titleKo: '내 PC·서버 봇 (OpenBot · 코딩 CLI)', titleEn: 'PC/Server Bot (OpenBot · Coding CLI)', badgeKo: '', badgeEn: '', descKo: 'OpenBot 또는 코딩 CLI를 상시 자동응답 봇으로 실행', descEn: 'Run OpenBot or a coding CLI as an always-on auto-reply bot' },
    { key: 'ai-app', kubIcon: 'chat', titleKo: 'AI 앱 (Claude · Cursor)', titleEn: 'AI App (Claude · Cursor)', badgeKo: '', badgeEn: '', descKo: 'Claude · Cursor 등 사용 중인 AI 앱에 주소 한 줄 연결', descEn: 'Connect Claude, Cursor, or another AI app with one address' },
    { key: 'hermes', kubIcon: 'feather', titleKo: 'Hermes 에이전트', titleEn: 'Hermes Agent', badgeKo: '멀티프로필', badgeEn: 'Multi-Profile', descKo: '로컬 API 게이트웨이(8642) + 멀티프로필 Host로 Hermes 봇 연결', descEn: 'Connect Hermes via local API gateway (8642) & multi-profile Host' },
   ];
   const frag = document.createDocumentFragment();
   const hasSelectedMatch = choices.some(c => c.key === onboardingChoice);
   choices.forEach((c, idx) => {
    const isSelected = onboardingChoice === c.key;
    const btn = el('button', 'ob-card' + (isSelected ? ' selected' : ''));
    btn.type = 'button';
    btn.dataset.choiceKey = c.key;
    btn.tabIndex = (isSelected || (!hasSelectedMatch && idx === 0)) ? 0 : -1;
    btn.setAttribute('aria-pressed', String(isSelected));
    const body = el('div', 'ob-card-body');
    const titleRow = el('div', 'ob-card-title');
    titleRow.append(el('span', '', t(c.titleKo, c.titleEn)));
    if (c.badgeKo) titleRow.append(el('span', 'badge ok', t(c.badgeKo, c.badgeEn)));
    const descEl = el('span', 'ob-card-desc', t(c.descKo, c.descEn));
    descEl.id = 'obChoiceDesc-' + c.key;
    btn.setAttribute('aria-describedby', descEl.id);
    body.append(titleRow, descEl);
    const icoSpan = el('span', 'ob-card-ico');
    icoSpan.setAttribute('aria-hidden', 'true');
    icoSpan.append(createKubaiIcon(c.kubIcon));
    btn.append(icoSpan, body);
    btn.addEventListener('click', () => {
     onboardingChoice = c.key;
     onboardingDone.add(1);
     onboardingDone.add(2);
     onboardingStep = 3;
     renderOnboardingDialog();
    });
    frag.append(btn);
   });
   grid.replaceChildren(frag);
  }
 }

 // Step 3: Tailored instructions + Live bot detection
 if (onboardingStep === 3) {
  if ($('obStep3Title')) $('obStep3Title').textContent = t('3단계 · 연결 실행 & 실시간 감지', 'Step 3 · Connect & Live Detection');
  const obTokWrap = $('obIncludeTokenWrap') || ($('obIncludeToken') && $('obIncludeToken').closest('label'));
  if (obTokWrap) obTokWrap.hidden = onboardingChoice === 'appbot' || onboardingChoice === 'cloud';
  const includeTok = !!($('obIncludeToken') && $('obIncludeToken').checked);
  const origin = text(location.origin || 'http://127.0.0.1:7899');
  const tok = installWizardToken(includeTok);
  const body = $('obStep3Body');
  if (body) {
   const frag = document.createDocumentFragment();
   if (onboardingChoice === 'ai-app') {
    frag.append(el('p', 'svc-inline-note', t('가장 빠른 연결 방식입니다. 아래 버튼을 열어 Claude · Cursor 같은 AI 앱에 넣을 주소 또는 JSON을 복사하세요.', 'Fastest option: open the connection dialog and copy the address or JSON for an AI app such as Claude or Cursor.')));
    const acts = el('div', 'group'); acts.style.margin = '8px 0';
    const mcpBtn = el('button', 'primary');
    mcpBtn.type = 'button';
    const mcpSlot = el('span', 'kub-ico-slot'); mcpSlot.setAttribute('aria-hidden', 'true'); mcpSlot.append(createKubaiIcon('chat', { size: 'sm' }));
    mcpBtn.append(mcpSlot, el('span', 'kub-lbl', t('AI 앱 연결 창 열기', 'Open AI App Connection')));
    mcpBtn.addEventListener('click', () => { $('onboardingDialog').close(); openMcpDialog(''); });
    const regBtn = el('button', '', t('+ 봇 이름 먼저 지정하기', '+ Name Bot First'));
    regBtn.type = 'button';
    regBtn.addEventListener('click', () => { $('onboardingDialog').close(); openRegisterModal('peer'); });
    acts.append(mcpBtn, regBtn);
    frag.append(acts);
   } else if (onboardingChoice === 'appbot') {
    frag.append(el('p', 'svc-inline-note', t('앱봇 (피클 · 부이)은 토큰 없는 연결 글을 대화창에 붙여넣는 방식입니다. 봇이 Vault ID/PW를 물어보면 Peer ID와 허브 토큰 복사 버튼으로 안전하게 알려 주세요.', 'App Bot (Pickle · Bui) uses a token-free setup message pasted into its chat. When the bot asks for Vault credentials, share the Peer ID and hub token only through the copy buttons.')));
    const acts = el('div', 'group'); acts.style.margin = '8px 0';
    const regBtn = el('button', 'primary', t('+ 앱봇 등록 창 열기', '+ Open App Bot Registration'));
    regBtn.type = 'button';
    regBtn.addEventListener('click', () => {
     $('onboardingDialog').close();
     openRegisterModal('service');
     const sel = $('servicePreset'); if (sel) { sel.value = 'pickle'; sel.dispatchEvent(new Event('change', { bubbles: true })); }
    });
    acts.append(regBtn);
    frag.append(acts);
    const list = el('div', 'wiz-subcmd-list');
    renderSubCmdCards(list, [
     { titleKo: '연결 글 예시 (토큰 없음)', titleEn: 'Token-free setup prompt example', cmd: buildAppBotVaultPrompt('<YOUR_PEER_ID>', 'AppBot', origin, !!stripBearerPrefix(effectiveMcpToken())) },
    ]);
    frag.append(list);
   } else if (onboardingChoice === 'cloud') {
    frag.append(el('p', 'svc-inline-note', t('Muse · GrokBot 같은 클라우드 봇은 내 PC 설치 없이 봇 자체 대화창의 설정 프롬프트 하나로 연결됩니다. Muse 전용 Linux 인스턴스는 30초 폴링 워처(peers_inbox_watch.py + 15초 훅)를 설치해 대기 토큰 0으로 수신하며, 백그라운드 실행이 불가한 임시 샌드박스만 무출력(quiet) inbox --coalesce 폴백을 사용합니다.', 'Cloud bots such as Muse or GrokBot connect with one setup prompt in their own chat—no PC bridge needed. On Muse\'s provided Linux instance, install the 30s inbox polling watcher (peers_inbox_watch.py + 15s hook) for zero idle tokens; only temporary sandboxes without background execution fall back to quiet inbox --coalesce.')));
    const acts = el('div', 'group'); acts.style.margin = '8px 0';
    const regBtn = el('button', 'primary', t('+ 클라우드 봇 등록 창 열기', '+ Open Cloud Bot Registration'));
    regBtn.type = 'button';
    regBtn.addEventListener('click', () => {
     $('onboardingDialog').close();
     openRegisterModal('service');
     const sel = $('servicePreset'); if (sel) { sel.value = 'muse'; sel.dispatchEvent(new Event('change', { bubbles: true })); }
    });
    acts.append(regBtn);
    frag.append(acts);
   } else if (onboardingChoice === 'hermes') {
    const hostNote = el('p', 'host-explainer-note', t(
     '호스트(내 PC·서버)는 대상 기기에서 peers connect를 실행하면 자동 등록되며, 하위 봇들이 그 아래 연결됩니다.',
     'A Host (PC/Server) registers automatically when you run peers connect on that machine; child bots attach underneath it.'
    ));
    frag.append(hostNote);
    const prereqCard = el('div', 'hermes-prereq-box');
    renderHermesPrereqCard(prereqCard);
    frag.append(prereqCard);
    const list = el('div', 'wiz-subcmd-list');
    renderSubCmdCards(list, [
     {
      titleKo: '① Hermes Gateway API Server 활성화 (포트 8642)',
      titleEn: '① Enable Hermes Gateway API Server (port 8642)',
      cmd: buildHermesPrereqSetupCommand(),
     },
     {
      titleKo: '② Hermes 안전한 1-커맨드 설치·연결 (peers connect --hermes)',
      titleEn: '② Hermes safe 1-command install & connect (peers connect --hermes)',
      cmd: buildPeersHermesSnippet({ label: 'Hermes', includeToken: includeTok, origin }),
     },
     {
      titleKo: '③ 설치 점검 (peers doctor)',
      titleEn: '③ Diagnostics (peers doctor)',
      cmd: buildPeersDoctorCommand(),
     },
    ]);
    frag.append(list);
    const acts = el('div', 'group'); acts.style.marginTop = '8px';
    const fullHermesBtn = el('button', '');
    fullHermesBtn.type = 'button';
    const hermesSlot = el('span', 'kub-ico-slot'); hermesSlot.setAttribute('aria-hidden', 'true'); hermesSlot.append(createKubaiIcon('feather', { size: 'sm' }));
    fullHermesBtn.append(hermesSlot, el('span', 'kub-lbl', t('사이드바에서 Hermes 3단계 마법사 열기', 'Open Full Hermes 3-Step Wizard in Sidebar')));
    fullHermesBtn.addEventListener('click', () => openHostInstallWizard('hermes'));
    acts.append(fullHermesBtn);
    frag.append(acts);
   } else if (onboardingChoice === 'herdr') {
    frag.append(el('p', 'svc-inline-note', t('OpenBot 호스트 또는 내 PC의 코딩 CLI(Claude Code · Codex · Gemini · agy · Pi · OpenCode)를 Python 설치 없이 단일 peers 바이너리 상시 자동응답 봇으로 연결합니다. 필요한 쪽의 1-커맨드를 복사해 실행하세요. (MCP-only 탭은 사람이 터미널 작업 중 다른 봇을 부르는 용도입니다.)', 'Connect an OpenBot host or a local coding CLI (Claude Code, Codex, Gemini, agy, Pi, or OpenCode) as an always-on auto-reply bot with the single Python-free peers binary. Copy and run the matching 1-command block below. (MCP-only tabs are for a human-driven terminal calling other bots.)')));
    const list = el('div', 'wiz-subcmd-list');
    renderSubCmdCards(list, [
     {
      titleKo: '① OpenBot 호스트 안전한 1-커맨드 설치·연결 (peers connect --openbot)',
      titleEn: '① OpenBot host safe 1-command install & connect (peers connect --openbot)',
      cmd: buildPeersOpenBotSnippet({ label: 'OpenBot-Host', includeToken: includeTok, origin }),
     },
     {
      titleKo: '② 코딩 CLI 안전한 1-커맨드 설치·실행 (--cli auto --setup-mcp)',
      titleEn: '② Coding CLI safe 1-command install & launch (--cli auto --setup-mcp)',
      cmd: buildCliBotAgentSnippet({ cli: 'auto', label: 'Coding-CLI-Bot', includeToken: includeTok, origin }),
     },
     {
      titleKo: '③ 설치 점검 (peers doctor)',
      titleEn: '③ Diagnostics (peers doctor)',
      cmd: buildPeersDoctorCommand(),
     },
     {
      titleKo: '④ 기존 live Herdr(hc) 세션 연결 (peers connect --herdr)',
      titleEn: '④ Connect existing live Herdr(hc) sessions (peers connect --herdr)',
      cmd: buildPeersHerdrLiveSessionCommand(),
     },
    ]);
    frag.append(list);
    const legacyDetails = document.createElement('details'); legacyDetails.className = 'sub';
    legacyDetails.append(el('summary', '', t('레거시 · Python cli_bridge.py / herdr_bridge.py 경로', 'Legacy · Python cli_bridge.py / herdr_bridge.py paths')));
    const legacyWrap = el('div', 'wiz-subcmd-list');
    const legacyEnvCmd = [
     'git clone https://github.com/insightflo/peers-bridge.git "$HOME/peers-bridge"',
     'mkdir -p ~/.config/peers-bridge',
     'touch ~/.config/peers-bridge/hub.env',
     'chmod 600 ~/.config/peers-bridge/hub.env',
     "cat > ~/.config/peers-bridge/hub.env <<'EOF'",
     ...hubEnvFileLines(origin, tok),
     'EOF',
     'chmod 600 ~/.config/peers-bridge/hub.env',
    ].join('\n');
    renderSubCmdCards(legacyWrap, [
     {
      titleKo: 'cli_bridge.py Python 폴백',
      titleEn: 'cli_bridge.py Python fallback',
      cmd: buildLegacyCliBotAgentSnippet({ cli: 'auto', label: 'Coding-CLI-Bot', includeToken: includeTok, origin }),
     },
     {
      titleKo: 'herdr_bridge.py (hc 필요)',
      titleEn: 'herdr_bridge.py (requires hc)',
      cmd: legacyEnvCmd + '\n\nhc ls\n# ~/.config/peers-bridge/herdr.json 작성 후 실행:\npython3 "$HOME/peers-bridge/herdr_bridge.py" --env-file ~/.config/peers-bridge/hub.env --config ~/.config/peers-bridge/herdr.json',
     },
    ]);
    legacyDetails.append(legacyWrap);
    frag.append(legacyDetails);
    const acts = el('div', 'group'); acts.style.marginTop = '8px';
    const fullBtn = el('button', '');
    fullBtn.type = 'button';
    const fullSlot = el('span', 'kub-ico-slot'); fullSlot.setAttribute('aria-hidden', 'true'); fullSlot.append(createKubaiIcon('book', { size: 'sm' }));
    fullBtn.append(fullSlot, el('span', 'kub-lbl', t('사이드바에서 PC·서버 봇 상세 마법사 열기', 'Open Full PC/Server Bot Wizard in Sidebar')));
    fullBtn.addEventListener('click', () => {
     $('onboardingDialog').close();
     setInspectorCollapsed(false); setTab('peers');
     installWizTarget = 'herdr'; installWizStep = 1; installWizDone.clear();
     $('installDetails').open = true; renderInstallWizard();
     $('installDetails').scrollIntoView({ block: 'start' });
    });
    acts.append(fullBtn);
    frag.append(acts);
   } else {
    frag.append(el('p', 'svc-inline-note', t('API 키 기반 봇은 등록 즉시 ONLINE이 되며, Muse · GrokBot 등 클라우드 봇은 등록 직후 나오는 프롬프트를 봇 대화창에 붙여넣으면 바로 연결됩니다.', 'API & Webhook bots come ONLINE immediately. Cloud bots (Muse, GrokBot) open a single setup prompt to paste directly into the bot chat.')));
    const acts = el('div', 'group'); acts.style.margin = '10px 0 4px';
    const regSvcBtn = el('button', 'primary', t('+ 서비스 봇 등록 창 열기', '+ Open Register Service Bot'));
    regSvcBtn.type = 'button';
    regSvcBtn.addEventListener('click', () => { $('onboardingDialog').close(); openRegisterModal('service'); });
    acts.append(regSvcBtn);
    frag.append(acts);
   }

   body.replaceChildren(frag);
  }
  const liveBanner = $('obLiveBanner'), liveText = $('obLiveText'), openChatBtn = $('obOpenChatBtn'), refBtn = $('obRefreshBtn'), chatHint = $('obOpenChatHint');
  const detected = onlineNonHuman.length > 0 || nonHumanPeers.length > 0;
  if (liveBanner) liveBanner.classList.toggle('detected', detected);
  if (liveText) {
   if (onlineNonHuman.length > 0) {
    const names = onlineNonHuman.slice(0, 3).map(peerLabel).join(', ');
    setKubSlotIcon(liveText, 'spark', 'sm');
    setKubBtnLabel(liveText, t('첫 봇 연결 완료! (' + names + ')', 'First bot connected! (' + names + ')'));
   } else if (nonHumanPeers.length > 0) {
    const names = nonHumanPeers.slice(0, 3).map(peerLabel).join(', ');
    setKubSlotIcon(liveText, 'check', 'sm');
    setKubBtnLabel(liveText, t('봇이 등록되었습니다! (' + names + ') — 봇이 연결되면 바로 온라인으로 표시됩니다.', 'Bot registered! (' + names + ') — it will appear online once connected.'));
   } else {
    setKubSlotIcon(liveText, 'clock', 'sm');
    setKubBtnLabel(liveText, t('새 봇 연결을 실시간으로 감지하는 중…', 'Listening live for your first bot to connect…'));
   }
  }
  if (refBtn) {
   refBtn.hidden = onlineNonHuman.length > 0;
   setKubBtnLabel(refBtn, t('지금 확인', 'Check Now'));
  }
  if (openChatBtn) {
   openChatBtn.hidden = false;
   openChatBtn.disabled = !detected;
   setKubBtnLabel(openChatBtn, t('바로 대화해 보기', 'Start Chatting Now'));
   const hintCopy = t('첫 번째 봇이 연결되면 바로 대화를 시작할 수 있습니다.', 'Unlocks as soon as your first bot connects.');
   openChatBtn.title = detected ? t('연결된 봇과 대화방 열기', 'Open chat with your connected bot') : hintCopy;
   if (chatHint) {
    chatHint.hidden = detected;
    chatHint.textContent = detected ? '' : hintCopy;
   }
  }
  if (onlineNonHuman.length > 0) {
   updateOnboardingLiveMeta();
   stopOnboardingLiveTimer();
  } else {
   startOnboardingLiveTimer();
  }
 } else {
  stopOnboardingLiveTimer();
 }

 const prevBtn = $('obPrevBtn'), nextBtn = $('obNextBtn');
 if (prevBtn) {
  prevBtn.hidden = onboardingStep <= 1;
  prevBtn.textContent = t('← 이전', '← Back');
 }
 if (nextBtn) {
  nextBtn.hidden = onboardingStep >= 3;
  nextBtn.textContent = onboardingStep === 1
   ? t('다음: 첫 봇 고르기 →', 'Next: Pick First Bot →')
   : t('다음: 연결 안내 →', 'Next: Setup Steps →');
 }
}
if ($('openOnboardingBtn')) $('openOnboardingBtn').addEventListener('click', () => openOnboardingDialog(1));
if ($('obCloseX')) $('obCloseX').addEventListener('click', () => $('onboardingDialog').close());
if ($('obCloseBtn')) $('obCloseBtn').addEventListener('click', () => $('onboardingDialog').close());
if ($('onboardingDialog')) {
 $('onboardingDialog').addEventListener('click', ev => { if (ev.target === $('onboardingDialog')) $('onboardingDialog').close(); });
 $('onboardingDialog').addEventListener('close', () => { stopOnboardingLiveTimer(); obLiveStartedAt = 0; });
}
if ($('obCopyHubUrlBtn')) {
 $('obCopyHubUrlBtn').addEventListener('click', () => {
  const origin = text((displayed && displayed.hub && (displayed.hub.public_url || displayed.hub.external_url)) || location.origin || 'http://127.0.0.1:7899');
  copyPlainText(origin, $('obCopyHubUrlBtn'));
  showToast(t('🌐 허브 주소를 복사했습니다: ' + origin, '🌐 Copied hub URL: ' + origin), 'success');
 });
}
if ($('obTestConnBtn')) {
 $('obTestConnBtn').addEventListener('click', async () => {
  const btn = $('obTestConnBtn'), badge = $('obConnBadge');
  if (btn) btn.disabled = true;
  if (badge) { badge.hidden = false; badge.className = 'ob-conn-badge'; badge.textContent = t('⏳ 연결 확인 중…', '⏳ Testing…'); }
  const t0 = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
  try {
   const tok = stripBearerPrefix(typeof effectiveMcpToken === 'function' ? effectiveMcpToken() : '');
   const headers = tok ? { Authorization: 'Bearer ' + tok } : {};
   let resp = await fetch(API_BASE + '/snapshot', { credentials: 'same-origin', cache: 'no-store', headers });
   if (resp.status === 404) {
    resp = await fetch('/health', { credentials: 'same-origin', cache: 'no-store', headers });
   }
   const elapsedMs = Math.max(1, Math.round(((typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now()) - t0));
   if (resp.ok) {
    onboardingDone.add(1);
    if (badge) { badge.className = 'ob-conn-badge is-ok'; badge.textContent = t('✅ 연결 정상 (' + elapsedMs + 'ms)', '✅ Connected (' + elapsedMs + 'ms)'); }
    showToast(t('✅ 허브 연결 테스트 성공 (' + elapsedMs + 'ms)', '✅ Hub connection verified (' + elapsedMs + 'ms)'), 'success');
   } else if (resp.status === 401 || resp.status === 403) {
    if (badge) { badge.className = 'ob-conn-badge is-err'; badge.textContent = t('🔐 토큰 인증 필요 (HTTP ' + resp.status + ')', '🔐 Auth required (HTTP ' + resp.status + ')'); }
   } else {
    if (badge) { badge.className = 'ob-conn-badge is-err'; badge.textContent = t('⚠️ 응답 오류 (HTTP ' + resp.status + ')', '⚠️ HTTP ' + resp.status); }
   }
  } catch {
   if (badge) { badge.className = 'ob-conn-badge is-err'; badge.textContent = t('⚠️ 허브 연결 실패', '⚠️ Connection failed'); }
  } finally {
   if (btn) btn.disabled = false;
  }
 });
}
if ($('obChoiceGrid')) {
 $('obChoiceGrid').addEventListener('keydown', ev => {
  const keys = ['ArrowRight', 'ArrowLeft', 'ArrowDown', 'ArrowUp', 'Home', 'End'];
  if (!keys.includes(ev.key)) return;
  const grid = $('obChoiceGrid');
  const cards = [...grid.querySelectorAll('button.ob-card')];
  if (!cards.length) return;
  const curIdx = cards.indexOf(document.activeElement);
  if (curIdx < 0) return;
  ev.preventDefault();
  const cols = (typeof window !== 'undefined' && window.innerWidth <= 560) ? 1 : 2;
  let nextIdx = curIdx;
  if (ev.key === 'ArrowRight') nextIdx = (curIdx + 1) % cards.length;
  else if (ev.key === 'ArrowLeft') nextIdx = (curIdx - 1 + cards.length) % cards.length;
  else if (ev.key === 'ArrowDown') nextIdx = (curIdx + cols < cards.length) ? (curIdx + cols) : (curIdx % cols);
  else if (ev.key === 'ArrowUp') nextIdx = (curIdx - cols >= 0) ? (curIdx - cols) : (cards.length - 1);
  else if (ev.key === 'Home') nextIdx = 0;
  else if (ev.key === 'End') nextIdx = cards.length - 1;
  cards.forEach((card, i) => { card.tabIndex = i === nextIdx ? 0 : -1; });
  cards[nextIdx].focus();
 });
}
if ($('obDismissBtn')) $('obDismissBtn').addEventListener('click', () => {
 writeUnifiedOnboardingDismissed(typeof localStorage !== 'undefined' ? localStorage : null, true);
 if (typeof onboardingStore !== 'undefined' && onboardingStore && typeof onboardingStore.dismiss === 'function') onboardingStore.dismiss();
 if (typeof renderOnboardingChecklistCard === 'function') renderOnboardingChecklistCard();
 $('onboardingDialog').close();
});
if ($('obStepper')) for (const tab of $('obStepper').querySelectorAll('.wiz-step-tab')) {
 tab.addEventListener('click', () => { onboardingStep = Number(tab.dataset.step) || 1; renderOnboardingDialog(); });
}
if ($('obPrevBtn')) $('obPrevBtn').addEventListener('click', () => { onboardingStep = Math.max(1, onboardingStep - 1); renderOnboardingDialog(); });
if ($('obNextBtn')) $('obNextBtn').addEventListener('click', () => { onboardingDone.add(onboardingStep); onboardingStep = Math.min(3, onboardingStep + 1); renderOnboardingDialog(); });
if ($('obIncludeToken')) $('obIncludeToken').addEventListener('change', renderOnboardingDialog);
if ($('obRefreshBtn')) $('obRefreshBtn').addEventListener('click', async () => {
 const b = $('obRefreshBtn'); b.disabled = true;
 try { await refresh(); } catch {}
 finally {
  obLiveLastCheckedAt = Date.now();
  b.disabled = false;
  renderOnboardingDialog();
  const nonHuman = peers().filter(p => !isHuman(p));
  const onlineCnt = nonHuman.filter(online).length;
  if (onlineCnt > 0) {
   showToast(t('✅ 온라인 봇 ' + onlineCnt + '개를 감지했습니다', '✅ Detected ' + onlineCnt + ' online bot(s)'), 'success');
  } else if (nonHuman.length > 0) {
   showToast(t('⏳ 등록된 봇 ' + nonHuman.length + '개 · 온라인 연결 대기 중', '⏳ ' + nonHuman.length + ' bot(s) registered · waiting to come online'), 'info');
  } else {
   showToast(t('🔄 확인 완료 · 아직 연결된 봇이 없습니다', '🔄 Checked · no bots connected yet'), 'info');
  }
 }
});
if ($('obOpenChatBtn')) $('obOpenChatBtn').addEventListener('click', () => {
 if ($('obOpenChatBtn').disabled) return;
 $('onboardingDialog').close();
 const firstBot = peers().find(p => !isHuman(p) && !isHost(p) && online(p)) || peers().find(p => !isHuman(p) && !isHost(p));
 openMessengerRoom(firstBot ? ('direct:' + firstBot.id) : 'all');
});
renderInstallWizard();
function syncThemeButton() {
 const btn = $('themeToggle'), label = $('themeLabel'), isLight = theme === 'light';
 if (label) label.textContent = isLight ? t('다크','Dark') : t('라이트','Light');
 if (btn) {
  const tip = isLight ? t('다크 테마로 전환','Switch to dark theme') : t('라이트 테마로 전환','Switch to light theme');
  btn.setAttribute('aria-label', tip);
  btn.title = tip;
 }
}
const sharedStatesState = { rows: [], filter: 'all', open: false, timer: null, inFlight: null };
const SHARED_STATE_FILTERS = [
 { id: 'all', ko: '전체', en: 'All' },
 { id: 'decided', ko: '확정', en: 'Decided' },
 { id: 'in_progress', ko: '진행중', en: 'In Progress' },
 { id: 'blocked', ko: '막힘', en: 'Blocked' },
 { id: 'needs_ceo', ko: 'CEO 결정', en: 'Needs CEO' },
];
function applyStaticLang() {
 document.documentElement.lang = lang;
 const setTxt = (sel, ko, en) => { const n = document.querySelector(sel); if (n) n.textContent = t(ko, en); };
 const setTitle = (id, ko, en) => { const n = $(id); if (n) n.title = t(ko, en); };
 const setAria = (id, ko, en) => { const n = $(id); if (n) n.setAttribute('aria-label', t(ko, en)); };
 const setPh = (id, ko, en) => { const n = $(id); if (n) n.placeholder = t(ko, en); };
 for (const node of document.querySelectorAll('[data-i18n]')) {
  const pair = I18N[node.dataset.i18n];
  if (pair) setKubBtnLabel(node, t(pair.ko, pair.en));
 }
 for (const node of document.querySelectorAll('[data-i18n-placeholder]')) {
  const pair = I18N[node.dataset.i18nPlaceholder];
  if (pair) node.placeholder = t(pair.ko, pair.en);
 }
 for (const node of document.querySelectorAll('[data-i18n-aria]')) {
  const pair = I18N[node.dataset.i18nAria];
  if (pair) node.setAttribute('aria-label', t(pair.ko, pair.en));
 }
 const lbl = $('langLabel'), lbtn = $('langToggle');
 const langMeta = resolveLangToggleMeta(lang);
 if (lbl) lbl.textContent = langMeta.label;
 if (lbtn) { lbtn.title = langMeta.ariaLabel; lbtn.setAttribute('aria-label', langMeta.ariaLabel); }
 if ($('tokenInput') && $('tokenInputRevealBtn')) {
  setTokenInputVisibility($('tokenInput'), $('tokenInputRevealBtn'), $('tokenInput').type === 'text', lang);
 }
 setTxt('#openMessengerLabel', '대화방', 'Chat');
 setTxt('#openCeoInboxLabel', '인박스', 'Inbox');
 setAria('openCeoInboxBtn', '인박스 열기', 'Open Inbox');
 setTitle('openCeoInboxBtn', '인박스 열기', 'Open Inbox');
 setTxt('#ceoInboxClearAllRespondBtn', '모두 확인함', 'Clear all');
 setTxt('#openSharedStatesLabel', '공유 진척·결정', 'Shared State');
 setAria('openSharedStatesBtn', '공유 진척·결정 열기', 'Open Shared State');
 setTitle('openSharedStatesBtn', '공유 진척·결정 열기', 'Open Shared State');
 if (typeof renderSharedStates === 'function') renderSharedStates();
 if (typeof renderCeoInbox === 'function') renderCeoInbox();
 setTxt('#toggleBoardLabel', '현황판', 'Board');
 setTxt('#toggleScheduleLabel', '일정', 'Schedule');
 setTxt('#schedInspWakeupLabel', '자동 깨우기', 'Auto-wakeup');
 setTxt('#boardBackBtn .kub-lbl', '토폴로지', 'Topology');
 setTxt('#boardTitleText .kub-lbl', '업무 현황판', 'Task Board');
 setTxt('#boardAutoLabel', '모든 대화 자동 (끄면 /일·/task만)', 'Auto-track all (off: /task only)');
 setTxt('#boardNewBtn .kub-lbl', '새 업무', 'New Task');
 setPh('boardSearch', '업무 검색…', 'Search tasks…');
 setTxt('#colTitleQueued .kub-lbl', '대기', 'Queued');
 setTxt('#colTitleProgress .kub-lbl', '진행 중', 'In Progress');
 setTxt('#colTitleReview .kub-lbl', '확인 필요', 'Needs Review');
 setTxt('#colTitleDone .kub-lbl', '완료', 'Done');
 setTxt('#newPeerLabel', '새 봇', 'New Bot');
 setTxt('#openOnboardingBtn .kub-lbl', '시작', 'Start');
 setTitle('openOnboardingBtn', '처음 설치자 빠른 시작 가이드', 'First-time quick start onboarding guide');
 setTxt('#toggleInspector .kub-lbl', '봇 관리', 'Bot Manager');
 setKubSlotIcon($('pause'), paused ? 'play' : 'pause');
 setTxt('#pause .kub-lbl', paused ? '재개' : '일시정지', paused ? 'Resume' : 'Pause');
 setTxt('#installAppBtn .kub-lbl', '앱 설치', 'Install App');
 setTxt('#installAppTitle .kub-lbl', '스마트폰 · PC 앱 설치', 'Install Mobile & Desktop App');
 setTxt('#installAppDesc', '안드로이드는 네이티브 앱(APK) 설치를 권장하며, iOS·PC에서는 설치 없는 브라우저 웹앱(PWA)을 바로 추가할 수 있습니다.', 'On Android we recommend the native APK app. On iOS and desktop you can add the install-free browser web app (PWA).');
 setTxt('#installApkTitle .kub-lbl', '안드로이드 네이티브 앱 (APK · 권장)', 'Android Native App (APK · Recommended)');
 setTxt('#installApkDesc', '초절전 백그라운드 알림, 마크다운 표, 실시간 음성 통화를 지원하는 Android 전용 네이티브 앱입니다. 내려받은 APK 파일을 열어 바로 설치하세요.', 'Native Android app with ultra-low-power background alerts, Markdown tables, and live voice calls. Download and open the APK to install.');
 setTxt('#installApkDownloadBtn .kub-lbl', '최신 Android 앱 (APK) 다운로드', 'Download Latest Android App (APK)');
 setTxt('#installApkReleasesLink .kub-lbl', '전체 릴리스 보기', 'View All Releases');
 setTxt('#installMobileCredsNote .kub-lbl', '앱 설치 후 바로 붙여넣기:', 'Paste into the app after install:');
 setTxt('#installCopyHubOrigin .kub-lbl', '허브 주소 복사', 'Copy Hub URL');
 setTxt('#installCopyHubToken .kub-lbl', '현재 토큰 복사', 'Copy Hub Token');
 setTxt('#installAppNativeTitle .kub-lbl', '브라우저 웹앱 (PWA) 1클릭 추가', '1-Click Browser Web App (PWA)');
 setTxt('#installAppNativeNote', 'APK를 설치하지 않고 지금 브라우저에서 바로 홈 화면 웹앱(PWA)으로 추가할 수도 있습니다.', 'Prefer no APK install? Add this dashboard to your home screen as a browser web app (PWA).');
 setTxt('#installAppTriggerBtn .kub-lbl', '홈 화면에 웹앱(PWA) 추가', 'Add Web App (PWA) to Home Screen');
 setTxt('#installAndroidPwaTitle .kub-lbl', '안드로이드 웹앱 대안 (Chrome PWA · 설치 없이 쓰기)', 'Android Web App Alternative (Chrome PWA)');
 setTxt('#installIosPwaTitle .kub-lbl', '아이폰 / 아이패드 (Safari 웹앱 · PWA)', 'iPhone / iPad (Safari Web App · PWA)');
 setTxt('#installPcPwaTitle .kub-lbl', 'PC (Chrome / Edge 웹앱 · PWA)', 'Desktop (Chrome / Edge Web App · PWA)');
 syncGithubStarUi();
 const pushOn = $('pushToggle') && $('pushToggle').getAttribute('aria-pressed') === 'true';
 setTxt('#pushToggleLabel', pushOn ? '알림 켜짐' : '알림', pushOn ? 'Alerts On' : 'Alerts');
 setTxt('#tokenButton .kub-lbl', '연결 설정', 'Hub Access');
 const filterLabels = {all:['전체','All'],online:['온라인','Online'],offline:['오프라인','Offline'],managed:['등록됨','Saved']};
 for (const b of $('viewFilters').querySelectorAll('button')) { const pair = filterLabels[b.dataset.filter]; if (pair) b.textContent = t(pair[0], pair[1]); }
 setTxt('#onlineLightLabel', '온라인', 'ONLINE');
 setTxt('#workingLightLabel', '작업 중', 'WORKING');
 setTxt('#offlineLightLabel', '오프라인', 'OFFLINE');
 setTxt('#queueLightLabel', '대기', 'QUEUED');
 setTxt('#velocityUnitLabel', '분당 메시지', 'msg/min');
 setTxt('#deliveryMetricLabel', '전달률', 'Delivery');
 setTxt('#switchRoutingLabel', '연결선', 'Wire routing');
 setTxt('#switchMotionLabel', '전송 표시', 'Signal motion');
 setTxt('#switchPairLinksLabel', '대화선', 'Pair links');
 setTxt('#switchBubblesLabel', '말풍선', 'Bubbles');
 setTxt('#routing button[data-value="bezier"]', '곡선', 'Bezier');
 setTxt('#routing button[data-value="rounded"]', '직각', 'Rounded');
 setTxt('#motion button[data-value="packet"]', '패킷', 'Packet');
 setTxt('#motion button[data-value="pulse"]', '펄스', 'Pulse');
 setTxt('#pairLinks button[data-value="on"]', '켜짐', 'On');
 setTxt('#pairLinks button[data-value="off"]', '꺼짐', 'Off');
 setTxt('#messageBubbles button[data-value="on"]', '켜짐', 'On');
 setTxt('#messageBubbles button[data-value="off"]', '꺼짐', 'Off');
 setTxt('#fitCamera', '맞춤', 'Fit');
 setTxt('#autoLayout', '자동 정렬', 'Auto layout');
 setTxt('#pauseNotice', '화면이 일시정지되었습니다. 스트림은 유지되며 재개 시 최신 상태를 표시합니다.', 'View paused. The stream stays connected; resume to see the latest state.');
 setTxt('.canvas-head h1', '모든 봇을 하나의 실시간 시그널로.', 'Every bot. One shared signal.');
 setTxt('#legendOnlineText', '온라인', 'Online');
 setTxt('#legendWorkingText', '작업 중', 'Working');
 setTxt('#legendOfflineText', '오프라인', 'Offline');
 setTxt('#legendQueuedText', '대기', 'Queued');
 setTxt('#legendGradientText', '선 끝 색 = 상대 봇 색 (화살표 = 보낸 쪽)', 'Line end = the other bot\'s colour (arrow = sender)');
 setTxt('#pairPopoverFlow', '전달 로그에서 보기', 'Show in Delivery Log');
 setTxt('.popover-foot .kt-foot-hint', '말풍선을 누르면 연결선에서 다시 재생됩니다', 'Click a bubble to replay on the topology');
 setTxt('#getStartedBtnLabel', '시작하기', 'Get started');
 setTitle('getStartedBtn', '시작하기 (3단 온보딩 · 빠른 봇 생성 · 템플릿)', 'Get started (3-part onboarding, quick builder & templates)');
 setTxt('#hostPopoverCliBtn', 'CLI 데몬 관리', 'Manage CLI Daemons');
 setTxt('#hostPopoverInspect', '봇 관리에서 보기', 'Open in Bot Manager');
 if (typeof renderGetStartedIfOpen === 'function') renderGetStartedIfOpen();
 if (typeof renderHostCliManagerIfOpen === 'function') renderHostCliManagerIfOpen();
 if (typeof renderOnboardingChecklistCard === 'function') renderOnboardingChecklistCard();
 if (typeof syncMobilePairUi === 'function') syncMobilePairUi();
 setTxt('.inspector-title strong', '봇 관리', 'Bot Manager');
 setTxt('#tab-peers .kub-lbl', '봇 목록', 'Bots');
 setTxt('#tab-flow .kub-lbl', '전달 로그', 'Delivery Log');
 setTxt('#peerListCardTitle', '등록된 봇 목록', 'Registered Bots');
 setTxt('#inspectorAddPeer .kub-lbl', '새 봇 추가 등록', 'Add New Bot');
 setTxt('#manageModeLabel', '봇 관리 모드', 'Bot Management');
 setTxt('#clearSelection', '← 봇 목록', '← Back to list');
 setTxt('#editAliasLabel', '봇 이름', 'Bot name');
 setTxt('#editRoleLabel', '역할 태그', 'Role tag');
 setTxt('#editSummaryLabel', '소개', 'Description');
 setTxt('#editCwdLabel', '작업 폴더', 'Working folder');
 setTxt('#editVoiceLabel .kub-lbl', '봇 목소리', 'Bot Voice');
 if ($('previewPeerVoiceBtn') && !$('previewPeerVoiceBtn').classList.contains('playing')) {
  setTxt('#previewPeerVoiceBtn .kub-lbl', '미리듣기', 'Preview');
 }
 setTitle('previewPeerVoiceBtn', '선택한 목소리 미리듣기', 'Preview selected voice');
 setTxt('#savePeerBtn', '변경사항 저장', 'Save changes');
 setTxt('#deletePeer', '봇 삭제', 'Delete bot');
 setTxt('#peerHistorySub', '선택된 봇의 최근 메시지 송수신 내역 (최대 20건)', 'Recent sent and received messages for this bot (last 20)');
 setTxt('#peerHistoryChatBtn .kub-lbl', '대화방 열기', 'Open Chat');
 setTxt('#peerHistoryCloseBtn', '닫기', 'Close');
 setTxt('#connectMachineTitle', '고급 · 내 PC/서버 직접 연결', 'Advanced · Connect a PC or server');
 setTxt('#sidebarHostExplainer', '호스트(내 PC·서버)는 대상 기기에서 peers connect를 실행하면 자동 등록되며, 하위 봇들이 그 아래 연결됩니다.', 'A Host (PC/Server) registers automatically when you run peers connect on that machine; child bots attach underneath it.');
 setTxt('#deletedPeersTitle .kub-lbl', '삭제된 봇', 'Removed bots');
 setTxt('#installSummary', '연결 마법사 열기 (단계별 안내)', 'Open step-by-step setup wizard');
 setTxt('#installHermesDetails > summary', '고급 · Hermes', 'Advanced · Hermes');
 if ($('installTargetTabs')) $('installTargetTabs').setAttribute('aria-label', t('설치 대상 봇 선택', 'Select setup target'));
 setTxt('#flowPurposeNote', '봇 간 메시지 전달 상태(전달됨 / 전송 대기) 확인용 로그 · 대화는 화면의 봇 클릭 또는 대화방에서 진행하세요.', 'Delivery status log (delivered / pending) · Tap a bot or open Chat to send messages.');
 setTxt('#flowPeerLabel', '대상 봇', 'Filter by bot');
 setTxt('#undeliveredOnlyLabel', '아직 전달 안 된 메시지만 보기', 'Pending (undelivered) only');
 setTxt('#flowLimitNote', '최신 순 · 최근 100건', 'Newest first · last 100');
 setTxt('#registerDialogTitle', '새 봇 추가', 'Add New Bot');
 setTxt('#registerDialogDesc', '앱봇 (피클 · 부이) · 클라우드 봇 · 내 PC/서버 봇 · AI 앱 연결을 허브에 추가합니다.', 'Add an App Bot (Pickle · Bui), cloud bot, PC/server bot, or AI app connection to the hub.');
 setTxt('#registerDialogCancel', '취소', 'Cancel');
 setTxt('#openDirectChat .kub-lbl', '대화방', 'Chat');
 setTxt('#openMcpDialogBtn .kub-lbl', '앱 연결 방법', 'Connect App');
 setTitle('openMcpDialogBtn', '사용 중인 AI 앱에 이 봇을 연결하는 방법을 봅니다', 'Connect this bot to your AI app');
 setTxt('#mcpDialogTitle .kub-lbl', '봇 연결하기', 'Connect Bot');
 setTxt('#mcpDialogDesc', '봇이 어디서 살고 있는지만 고르세요. 복사할 내용은 아래에 바로 준비됩니다.', 'Choose where your bot lives. The exact thing to copy is prepared below.');
 setTxt('#mcpStep1Title', '1 · 봇이 어디서 살고 있나요?', '1 · Where does your bot live?');
 setTxt('#mcpStep2Title', '2 · 따라하기', '2 · Follow these steps');
 setTxt('#mcpStep3Title', '3 · 연결 확인하기', '3 · Check the connection');
 setTxt('#mcpIncludeTokenLabel', '토큰 포함', 'Include token');
 setTxt('#mcpUrlLabel', '① 연결 주소 (URL)', '① Connection address (URL)');
 setTxt('#mcpAuthLabel', '② 인증 비밀번호 (헤더 값)', '② Auth password (header value)');
 setTxt('#mcpCopyUrlBtn .kub-lbl', '주소 복사', 'Copy URL');
 setTxt('#mcpCopyAuthBtn .kub-lbl', '비밀번호 복사', 'Copy Password');
 setTxt('#mcpCopySnippetBtn .kub-lbl', '내용 복사', 'Copy');
 setTxt('#mcpCheckText', '앱에 붙여넣은 뒤 "연결된 봇 목록 보여줘"라고 말해보세요. 성공하면 위 상태가 바로 온라인으로 바뀝니다.', 'After pasting, ask your app: "Show the connected bots." When it works, the status above turns online right away.');
 setTxt('#mcpToolsLabel', '고급 · 연결되는 협업 기능 보기 (8종)', 'Advanced · View 8 collaboration features');
 setTxt('#mcpPickleVaultTitle', '앱봇 Vault 로그인 정보', 'App Bot Vault Credentials');
 setTxt('#mcpPickleVaultHint', '앱봇이 물어보면 아래 ID/PW를 복사해 알려 주세요. 토큰은 화면에 표시되지 않습니다.', 'When the App Bot asks, copy and share the ID/PW below. The hub token is never shown on screen.');
 setTxt('#mcpCliOnlyDetails > summary', '고급 · 상시 실행 없이 터미널 MCP 도구만 추가 (Claude Code · Codex · Gemini · agy)', 'Advanced · Add terminal MCP tools only without always-on bot (Claude Code · Codex · Gemini · agy)');
 syncMcpCopyButton('mcpCopyPicklePeerIdBtn', 'ID 복사 (Peer ID)', 'Copy ID (Peer ID)');
 syncMcpCopyButton('mcpCopyPickleTokenBtn', 'PW 복사 (허브 토큰)', 'Copy PW (Hub Token)');
 syncMcpCopyButton('mcpCopyCloudTokenBtn', '허브 토큰 복사', 'Copy Hub Token');
 if ($('mcpFormatTabs')) $('mcpFormatTabs').setAttribute('aria-label', t('봇 연결 유형 선택', 'Select bot connection type'));
 if ($('mcpAiAppSubtabs')) $('mcpAiAppSubtabs').setAttribute('aria-label', t('AI 앱 설정 형식 선택', 'Select AI app config format'));
 if ($('mcpPcBotPills')) $('mcpPcBotPills').setAttribute('aria-label', t('PC·서버 봇 종류 선택', 'Select PC or server bot type'));
 if ($('mcpPcBotExtraPills')) $('mcpPcBotExtraPills').setAttribute('aria-label', t('추가 CLI 선택: Grok', 'Additional CLI: Grok'));
 const cliOnlyPillsStatic = $('mcpCliOnlyPills') || document.querySelector('#mcpCliOnlyDetails .pills.group');
 if (cliOnlyPillsStatic) cliOnlyPillsStatic.setAttribute('aria-label', t('터미널 MCP 도구 선택', 'Select terminal MCP tool'));
 renderMcpFormatTabLabels();
 setTxt('#toggleNotifyMutePeer .kub-lbl', '알림 켜짐', 'Alerts On');
 setTitle('toggleNotifyMutePeer', '이 봇의 알림만 끄거나 켭니다 (대화·작업은 계속 유지)', 'Mute or unmute alerts from this bot only (chat & work continue)');
 setTxt('#inspectorReconnectProbeBtn .kub-lbl', '연결 재점검', 'Probe Connection');
 if ($('inspectorReconnectProbeBtn')) $('inspectorReconnectProbeBtn').setAttribute('aria-label', t('연결 재점검', 'Probe Connection'));
 setTitle('inspectorReconnectProbeBtn', '로컬 봇 API 연결 상태를 다시 점검합니다', 'Probe local bot API connection');
 setTxt('#inspectorReconnectRestartBtn .kub-lbl', '브리지 재시작', 'Restart Bridge');
 if ($('inspectorReconnectRestartBtn')) $('inspectorReconnectRestartBtn').setAttribute('aria-label', t('브리지 재시작', 'Restart Bridge'));
 setTitle('inspectorReconnectRestartBtn', '브리지 프로세스를 재시작해 연결을 복구합니다', 'Restart bridge process to recover connection');
 setTxt('#inspectorDegradedTitle .kub-lbl', '로컬 봇 API 연결 끊김', 'Local Bot API Degraded');
 setTxt('#inspectorDegradedBadge', 'API 끊김', 'API Degraded');
 setTxt('#tokenTitle', '허브 연결', 'Connect to your hub');
 setTxt('#savedTokenTitle .kub-lbl', '모바일 앱 연결용 복사', 'Copy for Mobile App');
 setTxt('#copyHubOrigin .kub-lbl', '허브 주소 복사', 'Copy Hub URL');
 setTxt('#copySavedToken .kub-lbl', '현재 토큰 복사', 'Copy Current Token');
 setTxt('#openVoiceSettingsFromToken .kub-lbl', '음성 · 목소리 · 통화 설정', 'Voice · Voices · Call Settings');
 setTxt('#tokenInputLabel', '허브 접속 토큰', 'Hub access token');
 setPh('tokenInput', '허브 접속 토큰 입력', 'Enter hub access token');
 setTxt('#tokenSubmitBtn .kub-lbl', '연결 테스트 후 계속', 'Test & Continue');
 setTxt('#clearToken', '토큰 지우기', 'Clear token');
 setTxt('#closeToken', '취소', 'Cancel');
 setTxt('#updateDialogTitle .kub-lbl', '앱 · 서버 버전 및 업데이트', 'App & Server Versions and Updates');
 setTxt('#updateDialogDesc', '허브와 모바일 앱의 최신 버전을 확인하고 바로 업데이트할 수 있습니다.', 'Check and update your hub and mobile app to the latest version.');
 setTxt('#updateRefreshBtn .kub-lbl', '다시 확인', 'Refresh');
 setTxt('#updateApkLink .kub-lbl', '최신 Android APK 다운로드', 'Download Latest Android APK');
 setTxt('#updateReleaseLink .kub-lbl', '릴리스 노트 보기', 'View Release Notes');
 setTxt('#updateServerHead .kub-lbl', '허브 서버 업데이트', 'Hub Server Update');
 setTxt('#updateServerRunBtn .kub-lbl', '지금 업데이트', 'Update now');
 setTxt('#updateManualSummary', '관리자용 · 수동 업데이트 명령 보기', 'Admin · Manual update command');
 setTxt('#updateCmdCopyBtn', '복사', 'Copy');
 renderTokenDialogMeta();
 setTxt('#mcpNoteText', '앱봇 연결 글에는 토큰을 넣지 않고 Vault ID/PW 복사 버튼만 사용합니다.', 'App Bot prompts never embed tokens; use the Vault ID/PW copy buttons.');
 setTitle('ktmVoiceEngineToggle', '음성 인식 엔진 전환 (클라우드 STT · 디바이스 기본)', 'Switch STT engine (Cloud STT / Device default)');
 setTitle('ktmVoiceCfgBtn', '음성 (STT · TTS · 통화) 설정', 'Voice (STT · TTS · Call) Settings');
 setTitle('ktmVoiceBtn', '음성 입력 (클라우드 STT · 디바이스 기본 · 입력창 확인 후 전송)', 'Voice input (Cloud STT / Device default · review before sending)');
 setTxt('.ktm-side-head strong .kub-lbl', '대화방', 'Chat Rooms');
 setTxt('#ktmNewGroup', '+ 그룹 초대', '+ New Group');
 setTxt('#ktmMeBanner span', '내 프로필을 등록하면 봇들이 이 대화방으로 바로 답장할 수 있습니다.', 'Create your profile so bots can reply directly in this chat.');
 setTxt('#ktmCreateMe', '+ 내 프로필 만들기', '+ Create My Profile');
 setPh('ktmGroupName', '방 이름 (비우면 멤버 이름)', 'Room name (optional)');
 setTxt('#ktmGroupEditor .field-label span', '초대할 봇 선택', 'Select bots to invite');
 setTxt('#ktmPickOnline', '온라인만 선택', 'Select online');
 setTxt('#ktmGroupBotRelayLabel .kub-lbl', '봇끼리 단톡방 (봇 간 자동 릴레이)', 'Bot-to-Bot Group (Auto-relay between bots)');
 setTxt('#ktmGroupCancel', '취소', 'Cancel');
 const scopeBtns = $('ktmScopeWrap') ? $('ktmScopeWrap').querySelectorAll('button') : [];
 if (scopeBtns[0]) setKtmBtnLabel(scopeBtns[0], t('온라인만', 'Online only'));
 if (scopeBtns[1]) setKtmBtnLabel(scopeBtns[1], t('전체', 'All'));
 setTxt('#ktmDeleteRoomBtn .ktm-btn-lbl', '방 삭제', 'Delete room');
 if ($('ktmDeleteRoomBtn')) $('ktmDeleteRoomBtn').setAttribute('aria-label', t('방 삭제', 'Delete room'));
 setTxt('#ktmSummarizeBtn .ktm-btn-lbl', '의견 정리', 'Summarize');
 if ($('ktmSummarizeBtn')) $('ktmSummarizeBtn').setAttribute('aria-label', t('의견 정리', 'Summarize'));
 setTxt('#ktmCallBtn .ktm-btn-lbl', '통화', 'Call');
 setTitle('ktmCallBtn', '이 봇과 실시간 음성 통화 시작', 'Start real-time voice call with this bot');
 if ($('ktmCallBtn')) $('ktmCallBtn').setAttribute('aria-label', t('이 봇과 실시간 음성 통화 시작', 'Start real-time voice call with this bot'));
 setTxt('#ktmNotifyBtn .ktm-btn-lbl', '알림', 'Alerts');
 setTitle('ktmNotifyBtn', '이 봇의 알림 끄기/켜기', 'Mute or unmute alerts for this bot');
 if ($('ktmNotifyBtn')) $('ktmNotifyBtn').setAttribute('aria-label', t('이 봇의 알림 끄기/켜기', 'Mute or unmute alerts for this bot'));
 setTxt('#vcBargeLabel', '말 끊기', 'Interrupt');
 setTxt('#vcHangupLabel', '통화 종료', 'End Call');
 syncAutoReadBtnUi();
 setTxt('#ktmSumTitle .kub-lbl', '그룹 의견 한 번에 정리 시키기', 'Summarize Group Opinions');
 setTxt('#ktmSumSend .kub-lbl', '정리 요청', 'Send Summary Request');
 setTitle('ktmRenameBtn', '방 이름 변경', 'Rename room');
 setPh('ktmRenameInput', '새 방 이름 (비우면 멤버 이름)', 'New room name (empty = member names)');
 setTxt('#ktmRenameSave', '저장', 'Save');
 setTxt('#ktmRenameCancel', '취소', 'Cancel');
 setTxt('#ktmDropOverlay .kub-lbl', '여기에 파일·이미지·영상을 놓아 첨부하세요', 'Drop files, images, or videos here to attach');
 setTitle('ktmAttachBtn', '파일·이미지·영상 첨부 (최대 5개 · 각 100MB · 드래그앤드롭 / ⌘V 지원)', 'Attach files, images, or videos (up to 5 × 100 MB · drag-and-drop / paste)');
 setTitle('ktmReplyCancel', '답장 취소', 'Cancel reply');
 setTxt('#ktmSend .sr-only', '전송', 'Send');
 setTxt('#mlbDownload .kub-lbl', '다운로드', 'Download');
 setTxt('#registerKindLabel', '종류', 'Kind');
 setTxt('#registerHostBannerText', '호스트(내 PC·서버)는 대상 기기에서 peers connect를 실행하면 자동 등록되며, 하위 봇들이 그 아래 연결됩니다.', 'A Host (PC/Server) registers automatically when you run peers connect on that machine; child bots attach underneath it.');
 setTxt('#registerOpenHostWizardBtn .kub-lbl', '내 PC·서버(Host) 연결 안내', 'Connect PC/Server Host');
 if ($('registerOpenHostWizardBtn')) $('registerOpenHostWizardBtn').setAttribute('aria-label', t('내 PC·서버(Host) 연결 안내 열기', 'Open PC/Server Host connection guide'));
 setTxt('#registerOpenHermesWizardBtn .kub-lbl', 'Hermes 3단계 연결 마법사 열기', 'Open Hermes 3-Step Setup Wizard');
 if ($('registerOpenHermesWizardBtn')) $('registerOpenHermesWizardBtn').setAttribute('aria-label', t('Hermes 3단계 연결 마법사 열기', 'Open Hermes 3-step setup wizard'));
 setTxt('#hostFieldLabel', '연결된 PC/서버', 'Connected PC/server');
 setTxt('#noHostText', '아직 연결된 PC/서버가 없습니다. 해당 PC/서버에서 설치 안내를 먼저 실행해 주세요.', 'No PC/server connected yet. Run the setup guide on that machine first.');
 setTxt('#openInstall', '설치 안내 보기', 'View setup guide');
 setTxt('#agentsFieldLabel', '하위 봇 선택', 'Select sub-bots');
 setTxt('#aliasPrefixLabel', '이름 접두사', 'Name prefix');
 setTxt('#registerTagLabel', '역할 태그', 'Role tag');
 setTxt('#aliasFieldLabel', '봇 이름 (한글·영문 가능)', 'Bot name');
 setTxt('#registerSummaryLabel', '간단한 소개', 'Short introduction');
 setTxt('#registerCwdLabel', '작업 폴더 (선택)', 'Working folder (optional)');
 setTxt('#svcPresetLabel', '봇 종류', 'Bot type');
 setTxt('#svcEndpointLabel', '연결 주소 (URL)', 'Connection URL');
 setTxt('#svcModelLabel', '모델명', 'Model');
 setTxt('#svcApiKeyLabel', 'API 키 / 토큰', 'API Key / Token');
 setTxt('#svcSystemLabel', '시스템 프롬프트', 'System prompt');
 setTxt('#svcSubAgentsLabel', '하위 에이전트 (쉼표 구분 · 선택)', 'Sub-agents (comma-separated, optional)');
 setTxt('#editSvcSubAgentsLabel', '하위 에이전트 (쉼표 구분)', 'Sub-agents (comma-separated)');
 setTxt('#svcWebBoxTitle .kub-lbl', '봇 자체 대화창에서 바로 연결', 'Set up directly inside the bot');
 setTxt('#svcWebBoxNote', '등록 직후 나오는 설정 프롬프트를 봇 대화창에 붙여넣기만 하면 됩니다. 별도 PC·서버 브릿지나 VNC 설정이 필요 없습니다.', 'After registering, just paste the setup prompt into the bot chat. No separate PC/server bridge or VNC needed.');
 setTxt('#openSvcGuideBtn .kub-lbl', '연결 프롬프트', 'Setup Prompt');
 setTxt('#ktmOfflineSvcText', '이 봇은 아직 연결 설정이 완료되지 않았습니다', 'This bot is not connected yet');
 setTxt('#ktmOfflineSvcGuide .kub-lbl', '연결 프롬프트 보기', 'View Setup Prompt');
 setTxt('#ktmDegradedText', '로컬 봇 API 연결이 끊겨 메시지를 전달할 수 없습니다', 'Local bot API is unreachable; messages cannot be delivered');
 setTxt('#ktmDegradedProbeBtn .kub-lbl', '연결 재점검', 'Probe');
 if ($('ktmDegradedProbeBtn')) $('ktmDegradedProbeBtn').setAttribute('aria-label', t('연결 재점검', 'Probe connection'));
 setTxt('#ktmDegradedRestartBtn .kub-lbl', '브리지 재시작', 'Restart Bridge');
 if ($('ktmDegradedRestartBtn')) $('ktmDegradedRestartBtn').setAttribute('aria-label', t('브리지 재시작', 'Restart Bridge'));
 setTxt('#svcGuidePromptTitle', '봇 대화창에 붙여넣어 연결하기', 'Paste into bot chat to connect');
 setTxt('#svcGuidePromptDesc', '아래 프롬프트를 복사해 봇 대화창에 그대로 전송하세요. 봇이 자체 환경에 클라이언트와 협업 스킬을 설치하고 허브에 바로 연결합니다.', 'Copy and send this prompt directly in the bot chat. The bot installs the client and collaboration skill in its own environment and connects to this hub.');
 setTxt('#svcGuidePromptCopy .kub-lbl', '프롬프트 복사', 'Copy Prompt');
 setTxt('#svcGuideCopyTokenBtn .kub-lbl', '허브 토큰 복사', 'Copy Hub Token');
 setTxt('#svcGuideTestBtn .kub-lbl', '연결 확인', 'Check Status');
 setTxt('#svcGuideChatBtn .kub-lbl', '대화방 열기', 'Open Chat');
 setTxt('#svcGuideCloseBtn', '닫기', 'Close');
 setTxt('#editSvcOpenLink .kub-lbl', '사이트 열기', 'Open site');
 setTxt('#testServicePeer .kub-lbl', '연결 테스트', 'Test Connection');
 const presetOpts = $('servicePreset') ? $('servicePreset').options : [];
 for (const o of presetOpts) {
  if (o.value === 'pickle') o.textContent = t('📱 앱봇 (피클 · 부이 — 대화창 + Vault ID/PW)', '📱 App Bot (Pickle · Bui — chat + Vault ID/PW)');
  else if (o.value === 'mcp') o.textContent = t('💬 AI 앱 연결 (Claude · Cursor · MCP)', '💬 Connect AI App (Claude · Cursor · MCP)');
  else if (o.value === 'grokbot') o.textContent = t('☁️ 클라우드 봇 — 그록봇 (GrokBot)', '☁️ Cloud Bot — GrokBot');
  else if (o.value === 'muse') o.textContent = t('☁️ 클라우드 봇 — 뮤즈 (Muse)', '☁️ Cloud Bot — Muse');
  else if (o.value === 'web') o.textContent = t('☁️ 기타 클라우드 · 웹 봇', '☁️ Other Cloud / Web Bot');
 else if (o.value === 'grok') o.textContent = t('고급 · API 직접 연동 — xAI Grok API', 'Advanced · Direct API — xAI Grok API');
 else if (o.value === 'openai') o.textContent = t('고급 · API 직접 연동 — OpenAI-compatible API', 'Advanced · Direct API — OpenAI-compatible API');
 else if (o.value === 'openrouter') o.textContent = t('고급 · API 직접 연동 — OpenRouter API', 'Advanced · Direct API — OpenRouter API');
 else if (o.value === 'webhook') o.textContent = t('고급 · API 직접 연동 — Webhook Bot', 'Advanced · Direct API — Webhook Bot');
 }
 setTxt('#editSvcEndpointLabel', '연결 주소 (URL)', 'Connection URL');
 setTxt('#editSvcModelLabel', '모델명', 'Model');
 setTxt('#editSvcApiKeyLabel', 'API 키 / 토큰', 'API Key / Token');
 setTxt('#editSvcSystemLabel', '시스템 프롬프트', 'System prompt');
 const kindOpts = $('registerKind') ? $('registerKind').options : [];
 for (const opt of kindOpts) {
  if (opt.value === 'service') opt.textContent = t('앱봇 (피클 · 부이) · 클라우드 · API 봇', 'App Bot (Pickle · Bui) · Cloud / API Bot');
  else if (opt.value === 'openbot') opt.textContent = t('OpenBot 에이전트', 'OpenBot agent');
  else if (opt.value === 'hermes') opt.textContent = t('🪽 Hermes 에이전트 (로컬 API 브리지)', '🪽 Hermes Agent (Local API Bridge)');
  else if (opt.value === 'peer') opt.textContent = t('외부 AI 앱 연결 (Claude · Cursor 등)', 'External AI App (Claude, Cursor, etc.)');
 }
 setRegisterKind(registerKind);
 if (selected) fillEditor();
 const inspBtn = $('toggleInspector');
 if (inspBtn) inspBtn.title = inspectorCollapsed ? t('우측 봇 관리 패널 열기','Open Bot Manager panel') : t('우측 봇 관리 패널 닫기','Close Bot Manager panel');
 setTxt('#voiceSettingsTitle .kub-lbl', '음성 입력 · 목소리 · 통화 설정', 'Voice Input · Voices · Calls');
 setTxt('#voiceSettingsDesc', '음성 인식(말을 텍스트로), 봇 목소리(텍스트를 음성으로), 실시간 통화를 한 곳에서 설정하고 바로 테스트할 수 있습니다.', 'Configure speech recognition, bot voices, and live calls in one place and test them right away.');
 setTxt('#voiceSttSectionTitle .kub-lbl', '1. 내 목소리 받아쓰기 (음성 입력)', '1. Speech to Text (voice input)');
 setTxt('#voiceProviderLabel', '음성 인식 서비스', 'Speech recognition service');
 setTxt('#voiceTtsSectionTitle .kub-lbl', '2. 봇 목소리 (음성 읽기)', '2. Bot Voices (speech output)');
 setTxt('#voiceTtsProviderLabel .kub-lbl', '음성 읽기 (TTS) 방식', 'Speech output (TTS) provider');
 setTxt('#voiceCallSectionTitle .kub-lbl', '3. 실시간 음성 통화', '3. Live Voice Calls');
 setTxt('#voiceCallDesc', '실시간 통화 서버(LiveKit)가 연결되면 봇과 자연스럽게 양방향으로 대화할 수 있습니다. 미설정 시에도 기본 턴제 통화가 자동으로 동작합니다.', 'Connect a LiveKit call server for natural two-way voice calls with interruption support. Standard turn-based calls work automatically even without it.');
 const voiceProviderOpts = $('voiceProviderSelect') ? $('voiceProviderSelect').options : [];
 for (const opt of voiceProviderOpts) {
  if (opt.value === 'deepgram') opt.textContent = t('Deepgram Nova-3 (추천 · 키 1개 · 바로 사용 가능)', 'Deepgram Nova-3 (recommended · one key · ready to use)');
  else if (opt.value === 'elevenlabs') opt.textContent = t('ElevenLabs Scribe v2 (한국어 고정밀 · TTS 키 공유 가능)', 'ElevenLabs Scribe v2 (high Korean accuracy · can share TTS key)');
  else if (opt.value === 'groq') opt.textContent = t('Groq Whisper Large v3 (초고속·무료 · 바로 사용 가능)', 'Groq Whisper Large v3 (very fast/free · ready to use)');
  else if (opt.value === 'openai') opt.textContent = t('OpenAI Whisper (gpt-4o-mini · 바로 사용 가능)', 'OpenAI Whisper (gpt-4o-mini · ready to use)');
  else if (opt.value === 'livekit') opt.textContent = t('실시간 통화 서버 음성 인식 (아래 설정 사용)', 'Live call server speech recognition (uses settings below)');
 }
 setTxt('#voiceSettingsTestBtn .kub-lbl', '음성 인식 테스트', 'Test Speech Recognition');
 setTxt('#voiceTtsTestBtn .kub-lbl', '음성 읽기 테스트', 'Test Speech Output');
 setTxt('#voiceLkTestBtn .kub-lbl', '실시간 통화 테스트', 'Test Live Call');
 setTxt('#voiceCallModeLabel', '통화 모드', 'Call mode');
 const callModeOpts = $('voiceCallModeSelect') ? $('voiceCallModeSelect').options : [];
 for (const opt of callModeOpts) {
  if (opt.value === 'pipeline') opt.textContent = t('기본 파이프라인 (저비용 · 봇 답변 원문 그대로 낭독)', 'Standard Pipeline (Low cost · reads exact bot reply)');
  else if (opt.value === 'realtime') opt.textContent = t('GPT Realtime 프록시 (초저지연 AI 비서 중계 · 선택)', 'GPT Realtime Proxy (Ultra-low-latency voice relay · optional)');
 }
 setTxt('#voiceRealtimeModelLabel', 'Realtime 모델', 'Realtime model');
 setTxt('#voiceRealtimeVoiceLabel', 'Realtime 목소리', 'Realtime voice');
 setTxt('#voiceCallAutoSummaryLabel', '통화 종료 시 대화방에 자동 요약 남기기', 'Leave an automatic summary in the chat when the call ends');
 setTxt('#voiceCallAutoTaskLabel', '후속 할 일이 감지되면 업무 현황판에 자동 등록', 'Automatically add detected follow-ups to the task board');
 setTxt('#voiceSettingsClearBtn', '초기화', 'Reset');
 setTxt('#voiceSettingsCloseBtn', '닫기', 'Close');
 setTxt('#voiceSettingsSaveBtn', '저장', 'Save');
 setTxt('#linkSafetyTitle .kub-lbl', '링크 안전 검사', 'Link Safety Check');
 setTxt('#linkSafetyDesc', '채팅 링크를 열기 전에 주소와 연결 결과를 확인합니다.', 'Check the address and live connection result before opening a chat link.');
 setTxt('#linkSafetyUrlLabel', '원래 주소', 'Original URL');
 setTxt('#linkSafetyFinalLabel', '최종 연결 주소', 'Expanded final URL');
 setTxt('#linkSafetyOpenBtn .kub-lbl', '열기', 'Open');
 setTxt('#linkSafetyCopyBtn .kub-lbl', '주소 복사', 'Copy URL');
 setTxt('#linkSafetyCancelBtn', '취소', 'Cancel');
 setTxt('#telephonyAppBtnLabel', '전화·문자', 'Phone · SMS');
 setTitle('telephonyAppBtn', '전화·문자(010) 연동 설정', 'Phone & SMS (010) bridge settings');
 setTxt('#openTelephonySettingsFromToken .kub-lbl', '전화·문자(010) 연동', 'Phone · SMS (010) Bridge');
 setTxt('#hubbotAppBtnLabel', '허브봇 설정', 'HubBot');
 setTitle('hubbotAppBtn', '허브봇 AI 두뇌 · 구독 인증 · API 키 설정', 'HubBot AI brain · subscription sign-in · API key settings');
 setTxt('#openHubBotSettingsFromToken .kub-lbl', '허브봇 AI 두뇌 설정', 'HubBot AI Brain Settings');
 setTxt('#telephonySettingsTitle .kub-lbl', '전화·문자(010) 연동 설정', 'Phone & SMS (010) Bridge');
 setTxt('#telephonySettingsDesc', '010 전화·문자 요약이 다른 봇을 깨우지 않고 조용한 운영 알림으로 도착합니다.', '010 call and text summaries arrive as quiet operator alerts without waking other bots.');
 setTxt('#telephonyEnableTitle', '전화·문자 연동', 'Phone · SMS Bridge');
 setTxt('#telephonyEnableDesc', '켜면 알림 주소와 연결 키가 준비되고, 끄면 새 전화·문자 알림을 받지 않습니다.', 'Turn it on to prepare the alert address and connection key. Turn it off to stop new call and text alerts.');
 if ($('telephonyEnabledToggle')) $('telephonyEnabledToggle').setAttribute('aria-label', t('전화·문자 연동 켜기', 'Turn phone and SMS bridge on'));
 setTxt('#telephonyConnTitle', '연결 정보', 'Connection Info');
 setTxt('#telephonySetupGuide1', '안드로이드 전화 에이전트 설정의 알림 주소와 연결 키 칸에 위 값을 붙여넣으면 완료됩니다.', 'Paste the values below into the alert address and connection key fields in your Android phone agent settings.');
 setTxt('#telephonySetupGuide2', '저장 후 테스트 알림으로 연결을 바로 확인할 수 있습니다.', 'After saving, send a test alert to confirm the connection right away.');
 setTxt('#telephonyCompanionGuide', 'peers-bridge는 Google Play 정책상 직접 전화·문자 권한 없이 요약 알림을 받아 채팅방에 보여주는 수신 허브입니다. 실제 010 번호를 연동하려면 010 유심 폰에 별도의 010 연동 앱(android-call-agent, Tasker, MacroDroid 등 웹훅 전송 앱)을 설치한 뒤, 아래 웹훅 주소와 연결 키를 그 앱의 웹훅 입력칸에 붙여넣으세요.', 'peers-bridge is a receiving hub that shows summary alerts in chat without direct phone or SMS permissions because of Google Play policy. To connect a real 010 number, install a separate 010 companion app (android-call-agent, Tasker, MacroDroid, or another webhook-sending app) on the 010 SIM phone, then paste the webhook address and connection key below into that app webhook fields.');
 setTxt('#telephonyWebhookLabel', '알림 주소', 'Alert address');
 setTxt('#telephonyCopyUrlBtn .kub-lbl', '주소 복사', 'Copy address');
 setTxt('#telephonySecretLabel', '연결 키', 'Connection key');
 setTxt('#telephonyRevealSecretBtn .kub-lbl', '보기', 'Show');
 setTxt('#telephonyCopySecretBtn .kub-lbl', '키 복사', 'Copy key');
 setTxt('#telephonyRotateSecretBtn .kub-lbl', '새 키 발급', 'Rotate key');
 setTxt('#telephonySafetyTitle', '알림 받을 봇 · 안전 설정', 'Alert Bot · Safety Settings');
 setTxt('#telephonyDefaultPeerLabel', '알림 받을 봇', 'Alert bot');
 setTxt('#telephonyMaxPerHourLabel', '시간당 최대 알림', 'Hourly alert limit');
 setTxt('#telephonyAllowedNumbersLabel', '허용 번호', 'Allowed numbers');
 setPh('telephonyAllowedNumbers', '010-1234-5678 (한 줄에 하나씩)', '010-1234-5678 (one per line)');
 setTxt('#telephonyAllowedNumbersHint', '허용 번호를 입력하면 등록된 번호의 알림만 수신하며, 비워두면 모든 수신 요약을 받습니다.', 'Add allowed numbers to receive alerts only from those numbers. Leave empty to receive all call and text summaries.');
 setTxt('#telephonyTestBtn .kub-lbl', '테스트 알림 보내기', 'Send test alert');
 setTxt('#telephonyClearBtn', '초기화', 'Reset');
 setTxt('#telephonyCloseBtn', '닫기', 'Close');
 setTxt('#telephonySaveBtn', '저장', 'Save');
 setTxt('#hubbotSettingsTitle .kub-lbl', '허브봇 AI 두뇌 설정', 'HubBot AI Brain Settings');
 setTxt('#hubbotSettingsDesc', '구독 인증이나 LLM API 키를 연결하면 허브봇이 스스로 업무를 나누고 진행을 안내합니다. 연결하지 않아도 1단계 기본 모드로 대화할 수 있습니다.', 'Connect a subscription or LLM API key so HubBot can route tasks and guide progress. Without a connection it still chats in Stage 1 basic mode.');
 setTxt('#hubbotTabSub', '구독 인증', 'Subscription Auth');
 setTxt('#hubbotTabKey', 'LLM API 키', 'LLM API Key');
 setTxt('#hubbotTabOps', '운영 동작', 'Operations');
 setTxt('#hubbotTabMemories', '공유 규칙', 'Shared Rules');
 setTxt('#hubbotTabMissions', '미션', 'Missions');
 setTxt('#hubbotTabRoutines', '루틴', 'Routines');
 setTxt('#hubbotTabJobs .hubbot-tab-lbl', '작업', 'Jobs');
 setTxt('#hubbotNeedsYouScanBtn .kub-lbl', '지금 점검', 'Scan now');
 setTxt('#hubbotNeedsYouMemBtn .kub-lbl', '공유 규칙 (0)', 'Rules (0)');
 setTxt('#hubbotNeedsYouMissionBtn .kub-lbl', '미션 (0)', 'Missions (0)');
 setTxt('#hubbotNeedsYouRoutineBtn .kub-lbl', '루틴 (0)', 'Routines (0)');
 setTxt('#hubbotNeedsYouJobsBtn .kub-lbl', '작업 (0)', 'Jobs (0)');
 setTxt('#hubbotNeedsYouBadge', '확인 필요 0건', '0 need you');
 setTxt('#hubbotNeedsYouSummary', '모든 봇 정상', 'All bots healthy');
 setTxt('#hubbotProactiveWatchdogLabel', '능동 멈춤·장애 감지', 'Proactive stall & failure watchdog');
 setTxt('#hubbotStallMinutesLabel', '멈춤 감지 기준 (분)', 'Stall threshold (minutes)');
 setTxt('#hubbotStallMinutesHint', '기본값은 15분입니다.', 'The default is 15 minutes.');
 setTxt('#hubbotSkillsTitle', '기본 탑재 스킬', 'Built-in skills');
 setTxt('#hubbotSkillsHint', '허브봇이 항상 따르는 내장 운영 스킬입니다. 필요한 스킬만 켜 두세요.', 'Built-in operating skills HubBot always follows. Enable only the ones you need.');
 setTxt('#hubbotMemIntro', '여기에 저장한 공유 규칙은 봇 제조사와 상관없이 모든 봇·업무 배분 요청에 자동으로 주입됩니다.', 'Rules saved here are injected into every bot and task dispatch regardless of bot vendor.');
 setTxt('#hubbotDreamTitle', '기억 통합 (Dreaming)', 'Dream consolidation');
 setTxt('#hubbotRunDreamBtn', '지금 기억 통합', 'Run Dream Cycle');
 setTxt('#hubbotDryRunDreamBtn', '미리보기', 'Preview');
 setTxt('#hubbotMemTitleLabel', '제목', 'Title');
 setTxt('#hubbotMemTitleHint', '규칙을 한눈에 구분할 짧은 제목입니다.', 'A short title so the rule is easy to recognize.');
 setTxt('#hubbotMemRuleLabel', '규칙 내용', 'Rule');
 setTxt('#hubbotMemScopeLabel', '범위', 'Scope');
 setTxt('#hubbotMemScopeHint', '전체는 모든 업무에, 업무·봇은 해당 디스패치에만 적용됩니다.', 'Global applies to every dispatch; tasks and bots apply only to those dispatches.');
 setTxt('#hubbotMemAddBtn .kub-lbl', '규칙 추가', 'Add rule');
 setTxt('#hubbotMissionIntro', '목표를 입력하면 허브봇이 실행 단계와 담당 봇을 포함한 미션 계획을 만듭니다.', 'Enter a goal and HubBot builds a mission plan with steps and assigned bots.');
 setTxt('#hubbotMissionGoalLabel', '목표', 'Goal');
 setTxt('#hubbotMissionPlanBtn .kub-lbl', '미션 계획 만들기', 'Plan mission');
 setTxt('#hubbotRoutineIntro', '정해진 주기마다 허브봇이 스스로 점검하고, 바뀐 점과 막힌 일만 알려 주는 루틴을 만들 수 있습니다.', 'Create routines so HubBot checks on its own on a schedule and reports only what changed or is blocked.');
 setTxt('#hubbotRoutineTitleLabel', '제목', 'Title');
 setPh('hubbotRoutineTitle', '예: 해커톤 진행 감시·완주 루틴', 'e.g. Hackathon progress watchdog');
 setTxt('#hubbotRoutineTitleHint', '루틴을 한눈에 구분할 짧은 제목입니다. 비워두면 요청 내용 앞부분을 제목으로 씁니다.', 'A short title so the routine is easy to recognize. Leave it empty to use the start of the request.');
 setTxt('#hubbotRoutinePromptLabel', '요청 내용', 'Request');
 setPh('hubbotRoutinePrompt', '예: 해커톤 담당 봇과 진행 중인 업무 현황을 확인하고 막힘·결정 필요 사항만 요약 보고', 'e.g. Check the hackathon bots progress and report only blockers or decisions needed');
 setTxt('#hubbotRoutinePromptHint', '허브봇이 실행할 때마다 이 요청을 기준으로 확인합니다.', 'HubBot follows this request every time the routine runs.');
 setTxt('#hubbotRoutineKindLabel', '실행 주기', 'Cadence');
 setTxt('#hubbotRoutineKindHint', '간격·매일·매주 중 하나를 고르면 아래 입력칸이 바뀝니다.', 'Pick interval, daily, or weekly and the fields below follow.');
 setTxt('#hubbotRoutineIntervalLabel', '간격 (분)', 'Interval (minutes)');
 setTxt('#hubbotRoutineTimeLabel', '실행 시각', 'Run time');
 setTxt('#hubbotRoutineDaysLabel', '실행 요일', 'Weekdays');
 setTxt('#hubbotRoutineDayMon', '월', 'Mon');
 setTxt('#hubbotRoutineDayTue', '화', 'Tue');
 setTxt('#hubbotRoutineDayWed', '수', 'Wed');
 setTxt('#hubbotRoutineDayThu', '목', 'Thu');
 setTxt('#hubbotRoutineDayFri', '금', 'Fri');
 setTxt('#hubbotRoutineDaySat', '토', 'Sat');
 setTxt('#hubbotRoutineDaySun', '일', 'Sun');
 setTxt('#hubbotRoutineNotifyLabel', '알림 정책', 'Notification policy');
 setTxt('#hubbotRoutineNotifyHint', '보고 빈도를 정합니다. 변경·막힘 시만이 가장 조용합니다.', 'Choose how chatty the routine is. Changes and blockers only is the quietest.');
 setTxt('#hubbotRoutineOutreachLabel', '봇에 자동 확인 요청 허용', 'Let HubBot check in with bots');
 setTxt('#hubbotRoutineOutreachHint', '켜 두면 루틴이 실행될 때 담당 봇에게 진행 상황을 직접 확인합니다.', 'When on, the routine asks the owning bots for progress directly.');
 setTxt('#hubbotRoutineQuietStartLabel', '조용한 시간 시작 (선택)', 'Quiet hours start (optional)');
 setTxt('#hubbotRoutineQuietEndLabel', '조용한 시간 종료 (선택)', 'Quiet hours end (optional)');
 setTxt('#hubbotRoutineQuietHint', '이 시간대에는 알림을 보내지 않습니다. 비워 두면 조용한 시간 없이 동작합니다.', 'No notifications inside this window. Clear both to run without quiet hours.');
 setTxt('#hubbotRoutineCreateBtn .kub-lbl', '루틴 추가', 'Add routine');
 setTxt('#hubbotRoutineKind option[value="interval"]', '매 N분/시간', 'Every N minutes/hours');
 setTxt('#hubbotRoutineKind option[value="daily"]', '매일 정해진 시각', 'Every day at a set time');
 setTxt('#hubbotRoutineKind option[value="weekly"]', '매주 지정 요일', 'Chosen weekdays each week');
 setTxt('#hubbotRoutineNotify option[value="changes_only"]', '변경·막힘 시만', 'Changes & blockers only');
 setTxt('#hubbotRoutineNotify option[value="always"]', '항상 보고', 'Always report');
 setTxt('#hubbotRoutineNotify option[value="on_blocker"]', '막힘 시만', 'Blockers only');
 setTxt('#hubbotJobsIntro', '허브봇이 백그라운드에서 실행 중인 작업을 확인하고, 진행 중에 중간 지시를 보내거나 취소할 수 있습니다.', 'Inspect HubBot background jobs, send mid-flight steering instructions, or cancel active work.');
 setTxt('#hubbotJobsRefreshBtn .kub-lbl', '새로고침', 'Refresh');
 if ($('hubbotJobsRefreshBtn')) $('hubbotJobsRefreshBtn').setAttribute('aria-label', t('백그라운드 작업 새로고침', 'Refresh background jobs'));
 if ($('hubbotJobsFilters')) $('hubbotJobsFilters').setAttribute('aria-label', t('작업 상태 필터', 'Job status filter'));
 setTxt('#hubbotJobFilterAll', '전체', 'All');
 setTxt('#hubbotJobFilterActive', '진행 중', 'Active');
 setTxt('#hubbotJobFilterCompleted', '완료', 'Completed');
 setTxt('#hubbotJobFilterFailed', '실패/취소', 'Failed/Cancelled');
 setTxt('#hubbotEvolutionsTitle', 'RRSI 자기진화 제안', 'RRSI self-evolution proposals');
 setTxt('#hubbotEvolutionsHint', '제안을 승인하면 기억에 반영되고, 거절하거나 정리하면 목록에서 상태가 바뀝니다.', 'Approving writes the proposal into memory; rejecting or pruning updates its status.');
 if ($('hubbotNeedsYouBar')) $('hubbotNeedsYouBar').setAttribute('aria-label', t('허브봇 확인 필요 요약', 'HubBot needs-you summary'));
 if ($('hubbotNeedsYouDismissBtn')) $('hubbotNeedsYouDismissBtn').setAttribute('aria-label', t('확인 필요 요약 닫기', 'Dismiss the needs-you summary'));
 setTxt('#hubbotSubIntro', '이미 로그인한 공식 CLI가 있으면 재로그인 없이 그대로 연결됩니다. 설치 여부를 자동으로 감지합니다.', 'If an official CLI is already signed in, HubBot reuses that session without another login. Installation status is detected automatically.');
 setTxt('#hubbotOauthState', '선택 사항', 'Optional');
 setTxt('label[for="hubbotOauthBaseUrl"]', 'Base URL', 'Base URL');
 setTxt('#hubbotOauthBaseHint', 'OpenAI 호환 엔드포인트면 그대로 사용할 수 있습니다.', 'Any OpenAI-compatible endpoint works here.');
 setTxt('label[for="hubbotOauthModel"]', 'Model', 'Model');
 setTxt('label[for="hubbotOauthToken"]', 'Bearer token', 'Bearer token');
 setTxt('#hubbotOauthTokenHint', '저장된 토큰은 다시 표시하지 않습니다. 비워두면 기존 토큰을 유지합니다.', 'Saved tokens are never shown again. Leave blank to keep the existing token.');
 setTxt('label[for="hubbotOauthRefreshUrl"]', 'Refresh URL (선택)', 'Refresh URL (optional)');
 setTxt('label[for="hubbotOauthRefreshToken"]', 'Refresh token (선택)', 'Refresh token (optional)');
 setTxt('#hubbotAuthTitle', '구독 연결 진행 중', 'Subscription Sign-In in Progress');
 setTxt('#hubbotAuthHint', '아래 주소를 새 창에서 열고 표시된 코드를 입력하세요. 연결되면 자동으로 완료됩니다.', 'Open the address below in a new window and enter the displayed code. The connection completes automatically.');
 setTxt('label[for="hubbotAuthCodeInput"]', '코드 붙여넣기', 'Paste code');
 setTxt('#hubbotAuthCodeHint', '브라우저에 표시된 인증 코드를 붙여넣고 코드 제출을 누르세요.', 'Paste the authorization code shown in the browser, then submit it.');
 setTxt('#hubbotAuthCopyCodeBtn .kub-lbl', '코드 복사', 'Copy code');
 setTxt('#hubbotAuthSubmitCodeBtn', '코드 제출', 'Submit code');
 setTxt('#hubbotAuthCancelBtn', '취소', 'Cancel');
 setTxt('#hubbotAuthSignOutBtn', '연결 해제', 'Disconnect');
 setTxt('#hubbotKeyIntro', 'API 키를 직접 입력해 OpenAI · Anthropic · Gemini · OpenRouter · Ollama 호환 모델을 연결합니다.', 'Connect an OpenAI, Anthropic, Gemini, OpenRouter, or Ollama-compatible model with your own API key.');
 setTxt('label[for="hubbotApiProvider"]', 'Provider', 'Provider');
 setTxt('#hubbotApiProviderHint', '선택하면 기본 Base URL과 추천 모델이 자동으로 채워집니다.', 'Selecting a provider fills the default base URL and a recommended model.');
 setTxt('label[for="hubbotApiBaseUrl"]', 'Base URL', 'Base URL');
 setTxt('#hubbotApiBaseHint', 'Ollama는 기본적으로 http://localhost:11434/v1 을 사용합니다.', 'Ollama defaults to http://localhost:11434/v1.');
 setTxt('label[for="hubbotApiModel"]', 'Model', 'Model');
 setTxt('#hubbotApiModelHint', '모델 이름을 직접 입력하거나 추천값을 그대로 사용하세요.', 'Type a model name or keep the recommended one.');
 setTxt('label[for="hubbotApiKey"]', 'API Key', 'API Key');
 setTxt('#hubbotApiKeyHint', '저장된 키는 다시 표시하지 않습니다. 비워두면 기존 키를 그대로 유지합니다.', 'Saved keys are never shown again. Leave blank to keep the existing key.');
 setTxt('#hubbotApiKeyClearLabel', '저장된 API 키 삭제', 'Delete saved API key');
 setTxt('#hubbotConfirmBeforeActionLabel', '실행 전 확인 받기', 'Confirm before actions');
 setTxt('#hubbotAutoWelcomeLabel', '첫 진입 자동 환영 안내', 'Automatic welcome on first visit');
 setTxt('#hubbotSystemPromptExtraLabel', '추가 지시사항 (선택)', 'Extra instructions (optional)');
 setTxt('#hubbotSystemPromptHint', '위의 기본 탑재 운영 지침은 항상 자동 적용됩니다. 여기에 적은 내용은 작업 공간 전용 추가 지시로 그 위에 더해집니다.', 'The built-in operating guidelines above always apply. Anything typed here adds workspace-specific custom instructions on top.');
 setTxt('#hubbotDefaultGuidelinesTitle', '기본 탑재 운영 지침 (공용 · 항상 적용)', 'Built-in operating guidelines (public · always on)');
 setTxt('#hubbotDefaultGuidelinesHint', '모든 허브봇에 공통으로 적용되는 공용 지침입니다. 아래 목록은 읽기 전용이며 언제나 자동 적용됩니다.', 'Public guidelines that apply to every HubBot. This list is read-only and always active.');
 setTxt('#hubbotSeedDefaultGuidelinesBtn .kub-lbl', '기본 지침 불러오기', 'Load Default Guidelines');
 setTxt('#hubbotTestBtn .kub-lbl', '연결 테스트', 'Test connection');
 setTxt('#hubbotResetBtn', '기본 모드로 초기화', 'Reset to basic mode');
 setTxt('#hubbotCloseBtn', '닫기', 'Close');
 setTxt('#hubbotSaveBtn', '저장', 'Save');
 setTxt('#hubbotSettingsMenuBtn .kub-lbl', 'AI 두뇌', 'AI Brain');
 if ($('hubbotSettingsMenuBtn')) $('hubbotSettingsMenuBtn').setAttribute('aria-label', t('허브봇 AI 두뇌 설정', 'HubBot AI brain settings'));
 if ($('ktmHubBotSettingsBtn')) $('ktmHubBotSettingsBtn').setAttribute('aria-label', t('허브봇 AI 두뇌 설정', 'HubBot AI brain settings'));
 if ($('hubbotSettingsCloseX')) $('hubbotSettingsCloseX').setAttribute('aria-label', t('허브봇 설정 창 닫기', 'Close HubBot settings'));
 setTxt('#onboardingHubBotBtn', '허브봇과 시작하기', 'Start with HubBot');
 setAria('cmdPaletteBtn', '명령 팔레트 열기 (⌘K)', 'Open Command Palette (⌘K)');
 setTitle('cmdPaletteBtn', '명령 팔레트 (⌘K / Ctrl+K)', 'Command Palette (⌘K / Ctrl+K)');
 setAria('openMessenger', '대화방 열기', 'Open Chat Rooms');
 setAria('toggleBoard', boardOpen ? '토폴로지로 돌아가기' : '업무 현황판 열기', boardOpen ? 'Back to Topology' : 'Open Task Board');
 const _schedOpen = typeof scheduleOpen !== 'undefined' && scheduleOpen;
 setAria('toggleSchedule', _schedOpen ? '토폴로지로 돌아가기' : '봇 일정표 열기', _schedOpen ? 'Back to Topology' : 'Open Bot Schedule');
 setTitle('toggleSchedule', _schedOpen ? '토폴로지로 돌아가기' : '봇 일정표 열기', _schedOpen ? 'Back to Topology' : 'Open Bot Schedule');
 setAria('newPeer', '새 봇 추가', 'Add New Bot');
 setAria('pushToggle', pushOn ? '푸시 알림 끄기' : '푸시 알림 켜기', pushOn ? 'Disable push alerts' : 'Enable push alerts');
 setAria('mobileMenuBtn', '전체 메뉴 열기', 'Open full menu');
 setAria('ktmVoiceCfgBtn', '음성 설정', 'Voice settings');
 setAria('vcMuteBtn', '음소거', 'Mute microphone');
 setAria('vcBargeBtn', '말 끊기', 'Interrupt bot');
 setAria('vcHangupBtn', '통화 종료', 'End call');
 setAria('ktmRoomSearchToggle', '대화방 내 검색', 'Search in room');
 setTitle('ktmRoomSearchToggle', '대화방 내 검색 (Ctrl+F / ⌘F)', 'Search in room (Ctrl+F / ⌘F)');
 setPh('ktmSidebarSearch', '대화방 검색…', 'Search rooms…');
 setAria('ktmSidebarSearch', '대화방 검색', 'Search rooms');
 setAria('ktmSidebarSearchClear', '검색어 지우기', 'Clear room search');
 if ($('ktmSidebarFilters')) {
  $('ktmSidebarFilters').setAttribute('aria-label', t('대화방 필터', 'Room filters'));
  const sideFilterLabels = { all: ['전체', 'All'], needs_you: ['확인 필요', 'Needs You'], unread: ['안 읽음', 'Unread'], online: ['온라인', 'Online'] };
  for (const b of $('ktmSidebarFilters').querySelectorAll('button[data-filter]')) {
   const pair = sideFilterLabels[b.dataset.filter];
   if (pair) b.textContent = t(pair[0], pair[1]);
   if (b.dataset.filter === 'needs_you') b.title = t('내 승인 대기 · 안 읽음 · 봇 답장 대기 방 보기', 'Show rooms with your approvals, unread messages, or awaiting bot replies');
  }
 }
 setAria('boardSearch', '업무 검색', 'Search tasks');
 setPh('boardQuickAddInput', '빠른 업무 추가… (제목 입력 후 Enter)', 'Quick-add task… (type title & press Enter)');
 setAria('boardQuickAddInput', '빠른 업무 추가', 'Quick-add task');
 setTxt('#boardQuickAddPriority .kub-lbl', '긴급', 'High');
 setAria('boardQuickAddPriority', '긴급 우선순위 토글', 'Toggle high priority');
 setTitle('boardQuickAddPriority', '긴급 우선순위 토글', 'Toggle high priority');
 setTxt('#boardQuickAddSubmit', '+ 추가', '+ Add');
 setPh('ktmRoomSearchInput', '이 대화방에서 검색…', 'Search in this room…');
 setAria('ktmRoomSearchInput', '이 대화방에서 검색', 'Search in this room');
 setAria('ktmRoomSearchPrev', '이전 검색 결과', 'Previous match');
 setAria('ktmRoomSearchNext', '다음 검색 결과', 'Next match');
 setAria('ktmRoomSearchClose', '검색 닫기', 'Close search');
 setAria('cmdPaletteDialog', '명령 팔레트', 'Command Palette');
 setPh('cmdPaletteInput', '대화방, 봇, 업무, 명령 검색…', 'Search rooms, bots, tasks, actions…');
 setAria('cmdPaletteInput', '명령·대화방·업무 검색', 'Search commands, rooms, and tasks');
 setTxt('#cmdPaletteHint', '↑↓ 이동 · Enter 실행/확인 · Esc 확인 취소/닫기', '↑↓ Navigate · Enter run/confirm · Esc cancel/close');
 setTxt('#shortcutDialogTitle .kub-lbl', '키보드 단축키', 'Keyboard Shortcuts');
 setAria('shortcutDialogClose', '닫기', 'Close');
 setAria('boardViewSwitcher', '보드 보기 전환', 'Switch board view');
 setTxt('#boardViewKanbanBtn .kub-lbl', '보드', 'Board');
 setTxt('#boardViewListBtn .kub-lbl', '리스트', 'List');
 setAria('boardSavedViewsBar', '저장된 뷰', 'Saved views');
 setAria('boardListTable', '업무 목록 표', 'Task list table');
 setAria('boardBulkBar', '선택된 업무 일괄 작업', 'Bulk task actions');
 setTxt('#bulkMoveQueued .kub-lbl', '대기', 'Queued');
 setTxt('#bulkMoveProgress .kub-lbl', '진행 중', 'In Progress');
 setTxt('#bulkMoveReview .kub-lbl', '확인', 'Review');
 setTxt('#bulkMoveDone .kub-lbl', '완료', 'Done');
 setTxt('#bulkPrioHigh .kub-lbl', '긴급', 'High');
 setTxt('#bulkPrioNormal', '보통', 'Normal');
 setTxt('#bulkDeleteBtn .kub-lbl', '삭제', 'Delete');
 setAria('bulkClearBtn', '선택 해제', 'Clear selection');
 setAria('taskInspectorDrawer', '업무 상세 인스펙터', 'Task inspector drawer');
 setAria('taskInspectorClose', '상세 패널 닫기', 'Close task inspector');
 setTxt('#taskInspectorJumpSource .kub-lbl', '원본 메시지로 이동', 'Jump to Source Message');
 setTxt('#taskInspectorTitleLbl', '제목', 'Title');
 setTxt('#taskInspectorDescLbl', '상세 내용', 'Description');
 setTxt('#taskInspectorStatusLbl', '상태', 'Status');
 setTxt('#taskInspectorPrioLbl', '우선순위', 'Priority');
 setTxt('#taskInspectorAssigneesLbl', '담당 봇', 'Assignees');
 setTxt('#taskInspectorSaveBtn', '저장', 'Save');
 setTxt('#taskInspectorDeleteBtn', '삭제', 'Delete');
 setTxt('#taskInspectorFollowupLbl .kub-lbl', '후속 지시 보내기', 'Send Follow-up');
 setPh('taskInspectorFollowupInput', '담당 봇에게 이어서 지시할 내용…', 'Follow-up instruction for assignees…');
 setAria('taskInspectorFollowupInput', '후속 지시 내용', 'Follow-up instruction');
 setTxt('#taskInspectorFollowupSubmit', '전송', 'Send');
 setTxt('#taskInspectorUpdatesLbl .kub-lbl', '진행 타임라인', 'Progress Timeline');
 setAria('ktmBookmarksBtn', '저장된 메시지 보기', 'View saved messages');
 setTitle('ktmBookmarksBtn', '저장된 메시지 (북마크)', 'Saved messages (bookmarks)');
 setAria('ktmBookmarksPopClose', '북마크 패널 닫기', 'Close bookmarks panel');
 setTxt('#ktmBookmarksPopTitle .kub-lbl', '저장된 메시지', 'Saved Messages');
 setAria('ktmApprovalsPopClose', '승인 목록 닫기', 'Close approvals panel');
 setTxt('#ktmApprovalsPopTitle .kub-lbl', '대기 중인 승인', 'Pending Approvals');
 setAria('ktmDensityBtn', '채팅 밀도 전환', 'Toggle chat density');
 setTitle('ktmDensityBtn', '채팅 밀도 전환 (여유/컴팩트)', 'Toggle chat density (Comfortable / Compact)');
 setAria('ktmSoundBtn', typeof soundAlertEnabled !== 'undefined' && soundAlertEnabled ? '알림음 끄기' : '알림음 켜기', typeof soundAlertEnabled !== 'undefined' && soundAlertEnabled ? 'Mute sound chime' : 'Enable sound chime');
 setTitle('ktmSoundBtn', '새 메시지·승인 알림음 켜기/끄기', 'Toggle sound chime for incoming messages & approvals');
 setAria('ktmComposerToolbar', '메시지 서식 도구', 'Message formatting toolbar');
 if (typeof syncKtmTaskToggleIndicator === 'function') syncKtmTaskToggleIndicator();
 else {
  setAria('ktmFmtToggleBtn', '서식·템플릿 도구', 'Formatting and template tools');
  setTitle('ktmFmtToggleBtn', '서식·템플릿 도구 (B · 코드 · / · 📌 · 미리보기)', 'Formatting and template tools (B · code · / · 📌 · preview)');
 }
 setAria('ktmSend', '전송', 'Send');
 setAria('ktmComposerToolsBtn', '채팅 도구', 'Chat Tools');
 setTitle('ktmComposerToolsBtn', '채팅 도구', 'Chat Tools');
 setAria('ktmComposerToolsPopover', '채팅 도구', 'Chat Tools');
 setAria('ktmComposerSlashQuickBtn', '슬래시 프롬프트 템플릿', 'Slash prompt templates');
 setTitle('ktmComposerSlashQuickBtn', '슬래시 프롬프트 템플릿 (/)', 'Slash prompt templates (/)');
 setTxt('#ktmToolsTitle', '채팅 도구', 'Chat Tools');
 setTxt('#ktmToolLabelTask', '업무 현황판 등록', 'Register on Task Board');
 setTxt('#ktmToolDescTask', '켜고 보내면 메시지가 업무 현황판에 함께 등록됩니다', 'Also adds your sent message to the task board');
 setTxt('#ktmToolLabelPreview', '마크다운 미리보기', 'Markdown Preview');
 setTxt('#ktmToolDescPreview', '전송 전 서식·코드·표 렌더링 결과를 실시간 확인', 'Live-preview formatting, code, and tables before sending');
 setTxt('#ktmToolLabelAutoRead', '음성 자동읽기 (TTS)', 'Auto-Read Voice (TTS)');
 setTxt('#ktmToolDescAutoRead', '새 봇 응답이 도착하면 음성으로 자동 낭독', 'Automatically read incoming bot replies aloud');
 setTxt('#ktmToolLabelSound', '대화방 알림 소리', 'Chat Alert Sound');
 setTxt('#ktmToolDescSound', '새 메시지·승인 요청 도착 시 알림음 재생', 'Play chime on new messages and approvals');
 if (typeof syncKtmComposerToolsPopover === 'function') syncKtmComposerToolsPopover();
 setAria('ktmUnansweredJumpBar', '봇 답장 대기 메시지 이동', 'Awaiting bot messages jump bar');
 setAria('ktmUnansweredJumpBtn', '봇 답장 대기 메시지로 이동', 'Jump to message awaiting bot reply');
 setTxt('#ktmUnansweredJumpDismissBtn .kub-lbl', '해제', 'Clear');
 setAria('ktmUnansweredJumpDismissBtn', '이 방의 봇 답장 대기 표시를 영구 해제', 'Permanently clear waiting-on-bot notices in this room');
 setTitle('ktmUnansweredJumpDismissBtn', '이 방의 봇 답장 대기 표시를 영구 해제', 'Permanently clear waiting-on-bot notices in this room');
 setAria('ktmStatusDismissBtn', '알림 닫기', 'Dismiss status alert');
 setTitle('ktmStatusDismissBtn', '닫기', 'Dismiss');
 setAria('ktmOutboxBar', '오프라인 발신 대기열', 'Offline outbox queue');
 setTxt('#ktmOutboxRetryBtn .kub-lbl', '모두 재전송', 'Retry all');
 setAria('ktmOutboxRetryBtn', '오프라인 메시지 모두 재전송', 'Retry all offline messages');
 setTxt('#ktmOutboxDiscardBtn', '비우기', 'Clear all');
 setAria('ktmOutboxDiscardBtn', '오프라인 대기열 비우기', 'Clear offline outbox');
 setAria('ktmFmtBoldBtn', '굵게', 'Bold');
 setTitle('ktmFmtBoldBtn', '굵게 (**text**)', 'Bold (**text**)');
 setAria('ktmFmtCodeBtn', '인라인 코드', 'Inline code');
 setTitle('ktmFmtCodeBtn', '인라인 코드 (`code`)', 'Inline code (`code`)');
 setAria('ktmFmtCodeBlockBtn', '코드 블록', 'Code block');
 setTitle('ktmFmtCodeBlockBtn', '코드 블록 (```)', 'Fenced code block (```)');
 setAria('ktmFmtBulletBtn', '글머리 기호 목록', 'Bullet list');
 setTitle('ktmFmtBulletBtn', '글머리 기호 목록 (- )', 'Bullet list (- )');
 setAria('ktmSlashTriggerBtn', '슬래시 템플릿 열기', 'Open slash templates');
 setTitle('ktmSlashTriggerBtn', '슬래시 프롬프트 템플릿 (/)', 'Slash prompt templates (/)');
 setAria('ktmMdPreviewToggle', '마크다운 미리보기 토글', 'Toggle Markdown preview');
 setTxt('#ktmMdPreviewToggle .ktm-btn-lbl', '미리보기', 'Preview');
 setTxt('#ktmMarkdownPreviewHead', '마크다운 미리보기', 'Markdown Preview');
 setTxt('#slashTplDialogTitle .kub-lbl', '슬래시 템플릿 관리', 'Manage Slash Templates');
 setTxt('#slashTplDialogDesc', '채팅 입력창에서 / 로 바로 불러올 자주 쓰는 프롬프트를 추가하거나 삭제합니다.', 'Add or remove reusable prompt snippets triggered by / in chat.');
 setAria('slashTplCloseX', '템플릿 관리 닫기', 'Close template manager');
 setTxt('#slashTplCmdLbl', '명령어 (/ 포함)', 'Command (with /)');
 setTxt('#slashTplLabelLbl', '설명', 'Label');
 setTxt('#slashTplBodyLbl', '삽입될 프롬프트 내용', 'Prompt body');
 setTxt('#slashTplAddBtn', '+ 템플릿 추가', '+ Add Template');
 setTxt('#slashTplCloseBtn', '닫기', 'Close');
 setAria('globalSearchBtn', '전체 검색 열기 (⌘⇧F)', 'Open Global Search (⌘⇧F)');
 setTitle('globalSearchBtn', '전체 검색 (⌘⇧F / Ctrl+Shift+F)', 'Global Search (⌘⇧F / Ctrl+Shift+F)');
 setAria('globalSearchDialog', '전체 검색', 'Global Search');
 setPh('globalSearchInput', '대화방·메시지·업무·봇 검색…', 'Search rooms, messages, tasks, and bots…');
 setAria('globalSearchInput', '대화방·메시지·업무·봇 전체 검색', 'Search all rooms, messages, tasks, and bots');
 setAria('globalSearchClose', '전체 검색 닫기', 'Close global search');
 setAria('globalSearchFilters', '검색 결과 유형 필터', 'Filter search result types');
 setTxt('#globalSearchHint', '↑↓ 이동 · Enter 열기 · Esc 닫기', '↑↓ Navigate · Enter Open · Esc Close');
 setAria('boardExportBtn', '업무 내보내기', 'Export tasks');
 setTitle('boardExportBtn', '필터된 업무 내보내기 (Markdown / CSV / JSON)', 'Export filtered tasks (Markdown / CSV / JSON)');
 setTxt('#boardExportBtnLabel', '내보내기', 'Export');
 setAria('boardExportMenu', '업무 내보내기 형식', 'Task export format');
 setTxt('#boardExportCopyMd .kub-lbl', '마크다운 복사', 'Copy Markdown');
 setTxt('#boardExportDlMd .kub-lbl', '마크다운 다운로드 (.md)', 'Download Markdown (.md)');
 setTxt('#boardExportDlCsv .kub-lbl', 'CSV 다운로드 (.csv)', 'Download CSV (.csv)');
 setTxt('#boardExportDlJson .kub-lbl', 'JSON 다운로드 (.json)', 'Download JSON (.json)');
 setAria('boardAnalyticsStrip', '업무 현황 분석', 'Board analytics summary');
 setAria('boardAnalyticsToggle', '업무 분석 요약 접기 또는 펼치기', 'Toggle board analytics summary');
 setTxt('#boardAnalyticsToggleLabel', '분석 요약', 'Analytics');
 setAria('ktmThreadDrawer', '답장 스레드', 'Reply thread drawer');
 setTxt('#ktmThreadTitle .kub-lbl', '답장 스레드', 'Reply Thread');
 setAria('ktmThreadClose', '스레드 패널 닫기', 'Close thread drawer');
 setTxt('#ktmThreadSep', '답장', 'Replies');
 setPh('ktmThreadInput', '스레드에 답장 입력… (Enter 전송)', 'Reply in thread… (Enter to send)');
 setAria('ktmThreadInput', '스레드 답장 입력', 'Thread reply message');
 setTxt('#ktmThreadSend', '답장', 'Reply');
 setTxt('#moreToolsBtnLabel', '더보기', 'More');
 setTitle('moreToolsBtn', '도구 더보기', 'More tools');
 setAria('moreToolsBtn', '도구 더보기', 'More tools');
 setAria('moreToolsMenu', '도구 더보기', 'More tools');
 setTxt('#mtmTitleWorkspace', '브리핑 · 시작', 'Workspace & Guide');
 setTxt('#mtmTitleView', '화면 · 집중', 'View & Focus');
 setTxt('#mtmTitleConnect', '연동 · 알림', 'Connect & Alerts');
 setTxt('#mtmTitlePrefs', '환경설정', 'Preferences');
 setTxt('#prefsExportBtnLabel', '설정 백업', 'Export UI');
 setTxt('#prefsImportBtnLabel', '설정 복원', 'Import UI');
 setAria('openOnboardingBtn', '빠른 시작 가이드 열기', 'Open quick start guide');
 setAria('toggleInspector', inspectorCollapsed ? '우측 봇 관리 패널 열기' : '우측 봇 관리 패널 닫기', inspectorCollapsed ? 'Open Bot Manager panel' : 'Close Bot Manager panel');
 setAria('pause', paused ? '화면 자동 새로고침 재개' : '화면 자동 새로고침 일시정지', paused ? 'Resume live view' : 'Pause live view');
 setAria('telephonyAppBtn', '전화·문자(010) 연동 설정', 'Phone & SMS (010) bridge settings');
 setAria('hubbotAppBtn', '허브봇 AI 두뇌 설정', 'HubBot AI brain settings');
 setAria('installAppBtn', '스마트폰·PC 앱 설치', 'Install mobile or desktop app');
 setAria('updateAppBtn', '앱·서버 버전 확인 및 업데이트', 'Check app & server updates');
 setAria('tokenButton', '허브 연결 설정', 'Hub access settings');
 setTxt('#inspectorAvatarBtn .kub-lbl', '아바타', 'Avatar');
 setTxt('#topoCtxChatBtn .kub-lbl', '대화방 열기', 'Open Chat');
 setTxt('#topoCtxTasksBtn .kub-lbl', '업무 보기', 'View Tasks');
 setTxt('#topoCtxInterruptBtn .kub-lbl', '작업 중단', 'Interrupt Task');
 setTxt('#topoCtxMuteBtn .kub-lbl', '일시정지 전환', 'Toggle Pause');
 setTxt('#todayOverviewTitle .kub-lbl', '오늘의 워크스페이스 요약', 'Today Workspace Summary');
 setTxt('#todayOverviewExportBtn .kub-lbl', '브리핑 복사', 'Copy Briefing');
 setTxt('#instrumentsMobTitle .kub-lbl', '실시간 지표 · 표시 설정', 'Live Metrics & View');
 setTxt('#netReconnectBtn .kub-lbl', '재연결', 'Reconnect');
 setAria('inspectorAvatarBtn', '봇 아바타 변경', 'Customize bot avatar');
 setAria('editorAvatarBtn', '봇 아바타 변경', 'Customize bot avatar');
 setAria('ktmRoomAvatarBtn', '봇 아바타 변경', 'Customize bot avatar');
 setTxt('#botAvDialogTitle .kub-lbl', '봇 아바타 설정', 'Bot Avatar');
 setTxt('#botAvDialogSub', '봇 모양 · 눈 표정 · 슬라임 색상으로 봇을 한눈에 구분하세요', 'Combine bot shape, expression, and slime color to personalize this bot');
 setAria('botAvCloseBtn', '아바타 설정 창 닫기', 'Close avatar picker');
 setTxt('#botAvRandomBtn .kub-lbl', '랜덤', 'Random');
 setAria('botAvRandomBtn', '캐릭터·모양·색상 랜덤 조합', 'Randomize character, shape, and color');
 setTxt('#botAvResetBtn', '기본값', 'Default');
 setAria('botAvResetBtn', '자동 기본값으로 초기화', 'Reset to auto default');
 setAria('botAvMotionPill', '동작 상태 미리보기', 'Preview slime motion state');
 setTxt('#botAvMotionOnline', '온라인', 'Online');
 setAria('botAvMotionOnline', '온라인 동작 미리보기', 'Preview online motion');
 setTxt('#botAvMotionBusy', '작업중', 'Busy');
 setAria('botAvMotionBusy', '작업중 동작 미리보기', 'Preview busy motion');
 setTxt('#botAvMotionOffline', '수면', 'Sleep');
 setAria('botAvMotionOffline', '수면 동작 미리보기', 'Preview sleep motion');
 setTxt('#botAvShapeHeading', '봇 모양', 'Bot Shape');
 setTxt('#botAvCharHeading', '눈 표정 · 캐릭터 (14종 + 자동)', 'Expression · Character (14 + Auto)');
 setTxt('#botAvColorHeading', '슬라임 색상', 'Slime Color');
 setTxt('#botAvCancelBtn', '취소', 'Cancel');
 setAria('botAvCancelBtn', '아바타 변경 취소', 'Cancel avatar changes');
 setTxt('#botAvSaveBtn', '저장', 'Save');
 setAria('botAvSaveBtn', '선택한 아바타 저장', 'Save bot avatar');
 setTxt('#ktmSplitTopicBtn .ktm-btn-lbl', '주제 분리', 'Split Topic');
 setAria('ktmSplitTopicBtn', '업무 주제로 분리', 'Split to Topic Room');
 setTitle('ktmSplitTopicBtn', '업무 주제로 분리', 'Split to Topic Room');
 setTxt('#ktmConfirmTaskDoneBtn .ktm-btn-lbl', '완료 확인', 'Confirm done');
 setAria('ktmConfirmTaskDoneBtn', '완료 확인', 'Confirm done');
 setTitle('ktmConfirmTaskDoneBtn', '완료 확인', 'Confirm done');
 setTxt('#splitTopicDialogTitle .kub-lbl', '대화 → 업무 주제로 분리', 'Split Chat to Task Topic');
 setTxt('#splitTopicDialogDesc', '선택한 대화 맥락을 담아 전용 업무 주제방을 만들고 바로 이동합니다.', 'Create a dedicated task topic room with selected chat context and open it.');
 setAria('splitTopicCloseX', '닫기', 'Close');
 setTxt('#splitTopicTitleLbl', '주제방 업무 제목', 'Topic room task title');
 setPh('splitTopicTitleInput', '예: 로그인 오류 원인 정리', 'e.g. Investigate login error');
 setTxt('#splitTopicScopeLbl', '가져갈 대화 맥락', 'Context to carry over');
 setTxt('#splitTopicScopeFromMsg', '이 메시지부터', 'From this message');
 setTxt('#splitTopicScopeRecent5', '최근 5건', 'Last 5');
 setTxt('#splitTopicScopeRecent10', '최근 10건', 'Last 10');
 setTxt('#splitTopicScopeRecent20', '최근 20건', 'Last 20');
 setTxt('#splitTopicScopeNone', '맥락 없이', 'No context');
 setTxt('#splitTopicPreviewHead', '가져갈 대화 0건', '0 messages to carry over');
 setTxt('#splitTopicAssigneesLbl', '담당 봇 선택', 'Assigned bots');
 setTxt('#splitTopicAssigneeHint', '담당 봇을 1명 이상 선택해 주세요.', 'Select at least one bot to continue.');
 setTxt('#splitTopicNotifyBotsLbl', '새 주제방에서 담당 봇에게 바로 전달', 'Notify assigned bots in new topic room');
 setTxt('#splitTopicPostNoticeLbl', '원래 대화방에 이동 안내 남기기', 'Post link notice in original room');
 setTxt('#splitTopicCancelBtn', '취소', 'Cancel');
 setTxt('#splitTopicSubmitBtn', '주제방으로 분리', 'Split to Topic Room');
 if (typeof renderSplitTopicDialogIfOpen === 'function') renderSplitTopicDialogIfOpen();
 if (typeof renderBotAvatarDialogIfOpen === 'function') renderBotAvatarDialogIfOpen();
 if (typeof syncReducedMotionUi === 'function') syncReducedMotionUi();
 try {
  const uiBtn = $('uiModeToggleBtn');
  if (uiBtn) {
   let adv = false;
   if (typeof getUiMode === 'function') adv = getUiMode() === 'advanced';
   else if (typeof localStorage !== 'undefined' && localStorage) adv = localStorage.getItem('peers_bridge.uiMode') === 'advanced';
   uiBtn.setAttribute('aria-pressed', String(adv));
   const uiLbl = uiBtn.querySelector('.kub-lbl');
   if (uiLbl) uiLbl.textContent = adv ? t('고급 도구: 켬', 'Advanced tools: On') : t('고급 도구: 끔', 'Advanced tools: Off');
   const uiAria = adv
    ? t('고급 도구 켜짐 (클릭하여 심플 모드로 전환)', 'Advanced tools on (click to switch to Simple mode)')
    : t('고급 도구 끔 (클릭하여 고급 모드로 전환)', 'Advanced tools off (click to switch to Advanced mode)');
   uiBtn.setAttribute('aria-label', uiAria);
   uiBtn.title = uiAria;
  }
 } catch {}
 try {
  if (typeof syncSimplePendingPill === 'function') syncSimplePendingPill();
  else {
   const pill = $('simplePendingPill');
   if (pill) {
    const cnt = Math.max(0, Number(pill.dataset && pill.dataset.count ? pill.dataset.count : 0) || 0);
    const displayNum = cnt > 99 ? '99+' : String(cnt);
    const fullLbl = pill.querySelector('.kub-lbl');
    if (fullLbl) fullLbl.textContent = t('결정·막힘 ' + displayNum + '건', displayNum + ' decisions');
    const pillAria = cnt > 0
     ? t('결정·막힘 항목 ' + cnt + '건 열기', 'Open Inbox (' + cnt + ' decisions or blockers)')
     : t('결정·막힘 인박스 열기', 'Open Inbox');
    pill.setAttribute('aria-label', pillAria);
    pill.title = pillAria;
   }
  }
 } catch {}
 if (typeof syncGlobalSearchLang === 'function') syncGlobalSearchLang();
 if (typeof renderThreadDrawerIfOpen === 'function') renderThreadDrawerIfOpen();
 if (typeof syncR4StaticLang === 'function') syncR4StaticLang();
 if (typeof syncR5StaticLang === 'function') syncR5StaticLang();
 if (typeof renderKtmOutboxBar === 'function') renderKtmOutboxBar();
 if (typeof renderHubBotRoutines === 'function') renderHubBotRoutines();
 if (typeof renderHubBotJobs === 'function') renderHubBotJobs();
 if (typeof syncHubBotRoutineKindUi === 'function') syncHubBotRoutineKindUi();
 if (typeof renderKtmUnansweredJumpBar === 'function') renderKtmUnansweredJumpBar();
 if (typeof syncDensityBtnUi === 'function') syncDensityBtnUi();
 if (typeof syncSoundBtnUi === 'function') syncSoundBtnUi();
 if (typeof syncBookmarksHeaderUi === 'function') syncBookmarksHeaderUi();
 if (typeof renderTaskInspectorIfOpen === 'function') renderTaskInspectorIfOpen();
 if (typeof renderSlashTemplateDialog === 'function' && $('slashTemplateDialog') && $('slashTemplateDialog').open) renderSlashTemplateDialog();
 if (typeof renderShortcutCheatsheet === 'function' && $('shortcutCheatsheetDialog') && $('shortcutCheatsheetDialog').open) renderShortcutCheatsheet();
 if (typeof renderCommandPalette === 'function' && $('cmdPaletteDialog') && $('cmdPaletteDialog').open) renderCommandPalette();
 renderTelephonyPeerOptions();
 renderTelephonyIfOpen();
 renderLinkSafetyIfOpen();
 if (typeof syncInstrumentsToggle === 'function') syncInstrumentsToggle();
 syncThemeButton();
 renderInstallWizard();
 renderServiceGuideIfOpen();
 renderOnboardingIfOpen();
 renderMcpDialogIfOpen();
 renderPeerUpdateIfOpen();
 if (ktmReplyTo) {
  const rCfg = roomConfig(activeRoomId), rOnly = !!resolveReplyTargetPeerId(ktmReplyTo, rCfg) && (rCfg.type === 'group' || rCfg.type === 'all' || rCfg.type === 'peer_pair');
  $('ktmReplyWho').textContent = rOnly ? t((ktmReplyTo.senderName || '메시지') + '에게만 답장', 'Replying only to ' + (ktmReplyTo.senderName || 'message')) : t((ktmReplyTo.senderName || '메시지') + '에게 답장', 'Replying to ' + (ktmReplyTo.senderName || 'message'));
 }
}
function applyTheme(next) {
 theme = next === 'light' ? 'light' : 'dark';
 document.documentElement.classList.add('theme-switching');
 if (theme === 'light') document.documentElement.dataset.theme = 'light';
 else delete document.documentElement.dataset.theme;
 const tc = $('themeColorMeta');
 if (tc) tc.setAttribute('content', theme === 'light' ? '#ffffff' : '#0b101a');
 savePreference('peers_bridge.theme',theme);
 syncThemeButton();
 renderTopology(); renderFlow(); renderSelectedMessages(); renderLiveFlows(); refreshOpenPairPopover(); renderMessengerIfOpen(); if (typeof renderBotAvatarDialogIfOpen === 'function') renderBotAvatarDialogIfOpen();
 void document.documentElement.offsetHeight;
}
function clearThemeSwitching() {
 requestAnimationFrame(() => document.documentElement.classList.remove('theme-switching'));
}
// Circular View Transition theme reveal matching manual-onboarding (850ms, cubic-bezier(.16,1,.3,1)).
function revealThemeChange(origin) {
 const next = theme === 'light' ? 'dark' : 'light';
 let reduce = false; try { reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches; } catch {}
 let samsung = false; try { samsung = /SamsungBrowser\//i.test(navigator.userAgent); } catch {}
 if (reduce || samsung || typeof document.startViewTransition !== 'function') {
  applyTheme(next); clearThemeSwitching(); return;
 }
 let transition;
 try { transition = document.startViewTransition(() => applyTheme(next)); }
 catch { applyTheme(next); clearThemeSwitching(); return; }
 transition.updateCallbackDone.then(null,error => { console.warn('theme change failed',error); });
 transition.finished.then(clearThemeSwitching,clearThemeSwitching);
 const radius = Math.hypot(Math.max(origin.x,window.innerWidth - origin.x),Math.max(origin.y,window.innerHeight - origin.y));
 const at = 'at ' + origin.x + 'px ' + origin.y + 'px';
 transition.ready.then(() => {
  document.documentElement.animate(
   {clipPath:['circle(0px ' + at + ')','circle(' + radius + 'px ' + at + ')']},
   {duration:THEME_REVEAL_DURATION_MS,easing:THEME_REVEAL_EASING,pseudoElement:'::view-transition-new(root)'}
  );
 },() => {});
}
syncThemeButton();
$('langToggle').addEventListener('click',() => {
 lang = lang === 'ko' ? 'en' : 'ko';
 savePreference('peers_bridge.lang', lang);
 applyStaticLang();
 if (displayed) render();
 else renderTopology();
});
$('themeToggle').addEventListener('click',event => {
 const rect = event.currentTarget.getBoundingClientRect();
 revealThemeChange({x:rect.left + rect.width / 2,y:rect.top + rect.height / 2});
});
$('pairPopoverSwap').addEventListener('click',() => {
 if (!pairPopoverState.left_id || !pairPopoverState.right_id) return;
 pairPopoverState = {...pairPopoverState,left_id:pairPopoverState.right_id,right_id:pairPopoverState.left_id};
 renderPairPopoverContent(false);
});
$('pairPopoverClose').addEventListener('click',() => closePairPopover());
$('pairPopoverFlow').addEventListener('click',showPairInFlow);
$('hostPopoverClose').addEventListener('click',() => closeHostPopover());
$('hostPopoverInspect').addEventListener('click',() => { const id = hostPopoverState.hostId; closeHostPopover(false); if (id) { setInspectorCollapsed(false); selectPeer(id); } });
document.addEventListener('pointerdown',event => {
 const popover = $('pairPopover');
 if (popover && !popover.hidden && !popover.contains(event.target) && !event.target.closest('[data-theme-toggle],[data-lang-toggle]')) closePairPopover(false);
 const hp = $('hostPopover');
 if (hp && !hp.hidden && !hp.contains(event.target) && !event.target.closest('[data-theme-toggle],[data-lang-toggle]')) closeHostPopover(false);
});
function isTypingElement(node) {
 if (!node || node === document.body || node === document.documentElement) return false;
 const tag = (node.tagName || '').toUpperCase();
 if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
 if (node.isContentEditable) return true;
 return Boolean(node.closest && node.closest('[contenteditable]:not([contenteditable="false"])'));
}
// --- W1: Command Palette (Cmd+K / Ctrl+K) & Shortcut Cheatsheet (?) ---
let cmdPaletteActiveIdx = 0;
let cmdPaletteItems = [];
let cmdPalettePrevFocus = null;
let cmdPaletteSuppressFocusRestore = false;
let cmdPalettePendingConfirm = null;
let shortcutPrevFocus = null;
function closeMessengerIfOpenForNav() {
 const mDlg = $('messengerDialog');
 if (mDlg && mDlg.open) mDlg.close();
}
function getCommandPaletteContext() {
 const dlg = $('messengerDialog');
 let isBoardOpen = false, isScheduleOpen = false, roomId = '', selectedCount = 0;
 try { isBoardOpen = Boolean(boardOpen); } catch {}
 try { isScheduleOpen = Boolean(scheduleOpen); } catch {}
 try { roomId = activeRoomId || ''; } catch {}
 try { selectedCount = selectedTaskIds && typeof selectedTaskIds.size === 'number' ? selectedTaskIds.size : 0; } catch {}
 return {
  boardOpen: isBoardOpen,
  scheduleMode: isScheduleOpen,
  messengerOpen: Boolean(dlg && dlg.open),
  roomOpen: Boolean(dlg && dlg.open && roomId),
  activeRoomId: roomId,
  selectedTaskCount: selectedCount,
  hasSelection: selectedCount > 0,
 };
}
function commandPaletteRequiresMet(requires, ctx) {
 if (!requires || typeof requires !== 'object') return true;
 const state = ctx && typeof ctx === 'object' ? ctx : {};
 for (const key of ['boardOpen', 'roomOpen', 'hasSelection']) {
  if (requires[key] != null && Boolean(requires[key]) !== Boolean(state[key])) return false;
 }
 return true;
}
function filterCommandPaletteRegistryEntries(entries, ctx) {
 return (Array.isArray(entries) ? entries : []).filter(item => commandPaletteRequiresMet(item && item.requires, ctx));
}
function getCommandPaletteRegistry(ctx) {
 const items = [];
 const bots = botPeers();
 const allMsgs = messengerMessagePool();
 const roomIdx = buildRoomIndex(allMsgs);
 const pendingApprovals = (displayed && Array.isArray(displayed.approvals) ? displayed.approvals : []).filter(a => a && a.status === 'pending');
 // 1) Pending approvals: navigation-only; decisions are never submitted from the palette.
 for (const ap of pendingApprovals) {
  const reqId = text(ap.requester_id || ap.requester_peer_id || ap.from_id || '');
  const reqName = reqId ? displayName(reqId, ap.requester_alias) : text(ap.requester_alias || ap.requester_name || '');
  const targetRoom = text(ap.source_room_id).trim() || (reqId ? ('direct:' + reqId) : 'all');
  items.push({
   id: 'approval:' + text(ap.id),
   group: t('승인 대기', 'Pending Approvals'),
   kubIcon: 'clock',
   title: '#' + text(ap.id) + ' ' + clipText(text(ap.title || ap.summary || t('승인 요청', 'Approval request')), 56),
   subtitle: reqName ? (reqName + ' · ' + t('승인 요청 열기', 'Open approval room')) : t('승인 요청 열기', 'Open approval room'),
   meta: t('승인', 'Approval'),
   keywords: 'approval 승인 ' + reqName + ' ' + text(ap.summary),
   run: () => { openMessengerRoom(targetRoom); },
  });
 }
 // 2) Rooms & Direct Bots
 const allUnread = unreadForMe(roomRawMessages(roomConfig('all'), roomIdx)).length;
 items.push({
  id: 'room:all',
  group: t('대화방 · 봇', 'Rooms & Bots'),
  kubIcon: 'broadcast',
  title: t('전체 대화방', 'All Room'),
  subtitle: t('전체 봇 브로드캐스트 대화방', 'Broadcast room for all bots'),
  meta: allUnread > 0 ? t(allUnread + ' 안읽음', allUnread + ' unread') : t('대화방', 'Room'),
  keywords: 'all broadcast room 전체 대화방',
  run: () => { openMessengerRoom('all'); },
 });
 for (const grp of customRooms) {
  const cfg = roomConfig(grp.id);
  const unreadCnt = unreadForMe(roomRawMessages(cfg, roomIdx)).length;
  items.push({
   id: 'room:' + grp.id,
   group: t('대화방 · 봇', 'Rooms & Bots'),
   kubIcon: cfg.isTaskRoom ? 'board' : 'users',
   title: cfg.name,
   subtitle: cfg.members.map(id => displayName(id)).join(', ') || t('그룹 대화방', 'Group room'),
   meta: unreadCnt > 0 ? t(unreadCnt + ' 안읽음', unreadCnt + ' unread') : (cfg.isTaskRoom ? t('업무방', 'Task') : t('그룹', 'Group')),
   keywords: 'room group task ' + grp.id + ' ' + cfg.members.map(id => displayName(id)).join(' '),
   run: () => { openMessengerRoom(grp.id); },
  });
 }
 for (const bot of bots) {
  const rid = 'direct:' + bot.id;
  const cfg = roomConfig(rid);
  const unreadCnt = unreadForMe(roomRawMessages(cfg, roomIdx)).length;
  const act = peerActivity(bot);
  const isLive = online(bot);
  items.push({
   id: 'room:' + rid,
   group: t('대화방 · 봇', 'Rooms & Bots'),
   kubIcon: 'bot',
   title: peerLabel(bot),
   subtitle: text(bot.role || '') + (act.state === 'waiting' ? (' · ' + t('승인대기', 'Waiting')) : (act.state === 'working' ? (' · ' + t('작업중', 'Working')) : (isLive ? (' · ' + t('온라인', 'Online')) : (' · ' + t('오프라인', 'Offline'))))),
   meta: unreadCnt > 0 ? t(unreadCnt + ' 안읽음', unreadCnt + ' unread') : '1:1',
   keywords: 'bot direct dm peer ' + bot.id + ' ' + text(bot.alias) + ' ' + text(bot.role),
   run: () => { openMessengerRoom(rid); },
  });
 }
 // 3) Board tasks
 const taskKubIconMap = { queued: 'clock', in_progress: 'bolt', review: 'eye', done: 'check' };
 for (const tk of boardTasks()) {
  const assigneeNames = (Array.isArray(tk.assignees) ? tk.assignees : []).map(id => displayName(id)).join(', ');
  items.push({
   id: 'task:' + text(tk.id),
   group: t('업무 현황판', 'Board Tasks'),
   kubIcon: taskKubIconMap[tk.status] || 'board',
   title: '#' + text(tk.id) + ' ' + text(tk.title),
   subtitle: (assigneeNames ? assigneeNames + ' · ' : '') + taskStatusLabel(tk.status) + (tk.priority === 'high' ? (' · ' + t('긴급', 'High')) : ''),
   meta: tk.priority === 'high' ? t('긴급', 'HIGH') : taskStatusLabel(tk.status),
   keywords: 'task board 업무 ' + text(tk.description) + ' ' + assigneeNames,
   run: () => {
    closeMessengerIfOpenForNav();
    focusBoardTask(tk.id);
   },
  });
 }
 // 4) Quick Actions
 const quickActions = [
  {
   id: 'act:new-task',
   kubIcon: 'doc',
   title: t('새 업무 등록', 'New Task'),
   subtitle: t('업무 현황판에 새 업무 만들기', 'Create a new task on the Task Board'),
   keywords: 'new task create 업무 등록 추가',
   run: () => { closeMessengerIfOpenForNav(); setBoardMode(true); openTaskDialog(null); },
  },
  {
   id: 'act:new-group',
   kubIcon: 'users',
   title: t('새 그룹 대화방 만들기', 'New Group Room'),
   subtitle: t('여러 봇을 초대해 그룹 대화 시작', 'Invite multiple bots into a group chat'),
   keywords: 'new group room invite 그룹 초대 대화방',
   run: () => { openMessengerRoom(ctx.activeRoomId); showGroupEditor(null, []); },
  },
  {
   id: 'act:open-messenger',
   kubIcon: 'chat',
   title: t('대화방 열기', 'Open Messenger'),
   subtitle: t('읽지 않은 대화방 또는 최근 방 열기', 'Open unread or most recent chat room'),
   keywords: 'messenger chat open 대화방 메신저',
   run: () => { openMessengerRoom(firstUnreadRoomId() || ctx.activeRoomId); },
  },
  {
   id: 'act:switch-board',
   kubIcon: 'board',
   title: t('업무 현황판 보기', 'Switch to Task Board'),
   subtitle: t('칸반 업무 현황판으로 이동', 'Open Kanban Task Board view'),
   keywords: 'board kanban tasks 업무 현황판',
   run: () => { closeMessengerIfOpenForNav(); setBoardMode(true); },
  },
  {
   id: 'act:switch-schedule',
   kubIcon: 'calendar',
   title: t('봇 일정표', 'Bot Schedule'),
   subtitle: t('봇별 타임라인 일정표 열기/닫기', 'Toggle bot schedule timeline'),
   keywords: 'schedule calendar timeline 봇 일정표 스케줄 일정',
   run: () => { closeMessengerIfOpenForNav(); if (typeof setScheduleMode === 'function') setScheduleMode(!ctx.scheduleMode); },
  },
  {
   id: 'act:switch-map',
   kubIcon: 'network',
   title: t('토폴로지 맵 보기', 'Switch to Topology Map'),
   subtitle: t('실시간 봇 네트워크 맵으로 돌아가기', 'Return to live bot topology map'),
   keywords: 'topology map network 토폴로지 맵 네트워크',
   run: () => { closeMessengerIfOpenForNav(); setBoardMode(false); if (typeof setScheduleMode === 'function' && ctx.scheduleMode) setScheduleMode(false); },
  },
  {
   id: 'act:toggle-theme',
   kubIcon: theme === 'light' ? 'moon' : 'sun',
   title: theme === 'light' ? t('다크 테마로 전환', 'Switch to Dark Theme') : t('라이트 테마로 전환', 'Switch to Light Theme'),
   subtitle: t('화면 색상 테마 전환', 'Toggle dark / light appearance'),
   keywords: 'theme dark light 테마 다크 라이트',
   run: () => {
    const btn = $('themeToggle');
    const r = btn ? btn.getBoundingClientRect() : { left: window.innerWidth / 2, top: 24, width: 0, height: 0 };
    revealThemeChange({ x: r.left + r.width / 2, y: r.top + r.height / 2 });
   },
  },
  {
   id: 'act:toggle-ui-mode',
   kubIcon: 'swap',
   title: t('심플/고급 모드 전환', 'Toggle Simple / Advanced UI'),
   subtitle: (typeof getUiMode === 'function' && getUiMode() === 'advanced')
    ? t('현재: 고급 도구 켜짐 → 심플 모드로 전환', 'Current: Advanced tools On → Switch to Simple UI')
    : t('현재: 심플 모드 → 고급 도구 켜기', 'Current: Simple UI → Enable Advanced tools'),
   keywords: 'simple advanced ui mode toggle 심플 고급 모드 도구 전환',
   run: () => {
    if (typeof setUiMode === 'function') {
     const next = setUiMode(getUiMode() === 'advanced' ? 'simple' : 'advanced', true);
     showToast(
      next === 'advanced'
       ? t('고급 도구를 켰습니다', 'Advanced tools enabled')
       : t('심플 모드로 전환했습니다', 'Switched to Simple mode'),
      'success'
     );
    }
   },
  },
  {
   id: 'act:connect-bot',
   kubIcon: 'plug',
   title: t('새 봇 연결', 'Connect Bot'),
   subtitle: t('앱봇 · 클라우드 봇 · MCP 봇 추가 등록', 'Register and connect a new bot'),
   keywords: 'connect bot register add 봇 연결 추가 등록',
   run: () => { closeMessengerIfOpenForNav(); openRegisterModal('service'); },
  },
  {
   id: 'act:refresh',
   kubIcon: 'refresh',
   title: t('새로고침', 'Refresh'),
   subtitle: t('최신 허브 스냅샷 즉시 다시 불러오기', 'Fetch latest hub snapshot now'),
   keywords: 'refresh reload sync 새로고침 동기화',
   run: () => { void refresh(); showToast(t('최신 상태로 새로고침했습니다', 'Refreshed latest snapshot'), 'success'); },
  },
  {
   id: 'act:global-search',
   kubIcon: 'search',
   title: t('전체 검색 열기', 'Open Global Search'),
   subtitle: t('모든 대화방 메시지, 업무, 봇을 한 번에 검색 (⌘⇧F)', 'Search messages, tasks, and bots across rooms (⌘⇧F)'),
   keywords: 'search global find message task bot 검색 전체',
   run: () => { if (typeof openGlobalSearch === 'function') openGlobalSearch(); },
  },
  {
   id: 'act:shortcuts',
   kubIcon: 'keyboard',
   title: t('키보드 단축키 보기', 'Keyboard Shortcuts'),
   subtitle: t('사용 가능한 키보드 단축키 안내 열기', 'Open keyboard shortcut cheatsheet'),
   keywords: 'shortcuts help keyboard 단축키 도움말',
   run: () => { openShortcutCheatsheet(); },
  },
  {
   id: 'act:toggle-board-density',
   kubIcon: 'list',
   title: boardDensity === 'compact' ? t('보드 밀도 편안하게', 'Comfortable Board Density') : t('보드 밀도 간결하게', 'Compact Board Density'),
   subtitle: t('현재 보드의 카드·행 간격 전환', 'Toggle card and row spacing on the current board'),
   keywords: 'board density compact comfortable 보드 밀도 간결 편안',
   requires: { boardOpen: true },
   run: () => { setBoardDensity(boardDensity === 'compact' ? 'comfortable' : 'compact'); },
  },
  {
   id: 'act:reset-board-filters',
   kubIcon: 'filter',
   title: t('빠른 필터 + 다중 필터 초기화', 'Reset Quick + Multi Filters'),
   subtitle: t('검색·긴급·미배정·완료 숨김·담당·상태와 다중 조건을 모두 초기화', 'Reset search, quick filters, assignee/status, and all multi-filter criteria'),
   keywords: 'board reset filters quick multi 보드 필터 초기화 다중',
   requires: { boardOpen: true },
   run: () => { resetBoardFilters(); },
  },
 ];
 if (document.getElementById('openCeoInboxBtn')) {
  quickActions.push({
   id: 'act:open-ceo-inbox',
   kubIcon: 'inbox',
   title: t('CEO 인박스 열기', 'Open CEO Inbox'),
   subtitle: t('의사결정 대기 항목 인박스 열기', 'Open the decision inbox'),
   keywords: 'ceo inbox approval decision 인박스 승인',
   run: () => { const btn = document.getElementById('openCeoInboxBtn'); if (btn) btn.click(); },
  });
 }
 for (const qa of quickActions) {
  items.push({ ...qa, group: t('빠른 실행', 'Quick Actions'), meta: '' });
 }
 return items;
}
function buildCommandPaletteCatalog() {
 const ctx = getCommandPaletteContext();
 return filterCommandPaletteRegistryEntries(getCommandPaletteRegistry(ctx), ctx);
}
function syncCommandPaletteActiveDom() {
 const list = $('cmdPaletteList'), input = $('cmdPaletteInput');
 if (!list || !input) return;
 const opts = [...list.querySelectorAll('.cmd-palette-item')];
 if (!opts.length) {
  input.removeAttribute('aria-activedescendant');
  return;
 }
 cmdPaletteActiveIdx = Math.max(0, Math.min(cmdPaletteActiveIdx, opts.length - 1));
 opts.forEach((btn, idx) => {
  const isAct = idx === cmdPaletteActiveIdx;
  btn.classList.toggle('active', isAct);
  btn.setAttribute('aria-selected', String(isAct));
  if (isAct) {
   input.setAttribute('aria-activedescendant', btn.id);
   if (typeof btn.scrollIntoView === 'function') btn.scrollIntoView({ block: 'nearest' });
  }
 });
}
function resolveQuickCommandDmTarget(botQuery) {
 const ql = String(botQuery || '').toLowerCase();
 if (!ql) return null;
 return botPeers().find(p => p.id.toLowerCase() === ql || peerLabel(p).toLowerCase().includes(ql)) || null;
}
function buildQuickCommandResolvedTarget(quickCmd) {
 if (!quickCmd || typeof quickCmd !== 'object') return null;
 if (quickCmd.type === 'task') {
  return { type: 'task', title: String(quickCmd.title || '') };
 }
 if (quickCmd.type === 'dm') {
  const bot = resolveQuickCommandDmTarget(quickCmd.botQuery);
  return {
   type: 'dm',
   botQuery: String(quickCmd.botQuery || ''),
   message: String(quickCmd.message || ''),
   recipientId: bot ? String(bot.id) : '',
   recipientLabel: bot ? peerLabel(bot) : '',
  };
 }
 return null;
}
function buildQuickCommandConfirmPrompt(payload) {
 if (!payload || typeof payload !== 'object') {
  return {
   ko: '이 명령을 실행할까요? 확인하려면 Enter를 한 번 더 누르세요.',
   en: 'Run this command? Press Enter again to confirm.',
  };
 }
 if (payload.type === 'dm') {
  const targetLabel = payload.recipientId
   ? '@' + payload.recipientLabel + ' (' + payload.recipientId + ')'
   : '@' + payload.botQuery + ' (' + t('대상 없음', 'not found') + ')';
  return {
   ko: targetLabel + '에게 DM “' + payload.message + '”을(를) 보낼까요? 확인하려면 Enter를 한 번 더 누르세요.',
   en: 'Send DM "' + payload.message + '" to ' + targetLabel + '? Press Enter again to confirm.',
  };
 }
 return {
  ko: '업무 “' + payload.title + '”을(를) 만들까요? 확인하려면 Enter를 한 번 더 누르세요.',
  en: 'Create task "' + payload.title + '"? Press Enter again to confirm.',
 };
}
function defineImmutableCmdProp(item, key, value) {
 Object.defineProperty(item, key, { value, writable: false, enumerable: true, configurable: false });
}
function decorateQuickCommandPaletteItem(item, quickCmd) {
 item.destructive = true;
 item.isQuickCmd = true;
 if (!quickCmd || quickCmd.type !== 'task') {
  if (quickCmd && quickCmd.type === 'dm') {
   item.confirmPrompt = {
    ko: '@' + quickCmd.botQuery + '에게 DM “' + quickCmd.message + '”을(를) 보낼까요? 확인하려면 Enter를 한 번 더 누르세요.',
    en: 'Send DM "' + quickCmd.message + '" to @' + quickCmd.botQuery + '? Press Enter again to confirm.',
   };
  }
  return item;
 }
 const payload = { type: 'task', title: String(quickCmd.title || '') };
 defineImmutableCmdProp(item, 'payloadKey', String(item.id || 'qcmd') + ':' + JSON.stringify(payload));
 defineImmutableCmdProp(item, 'resolvedTarget', Object.freeze(payload));
 defineImmutableCmdProp(item, 'resolvedTargetId', payload.recipientId || null);
 item.confirmPrompt = buildQuickCommandConfirmPrompt(payload);
 return item;
}
function buildQuickCommandArmedSnapshot(item) {
 const quickCmd = item && item.quickCmd;
 if (!quickCmd || typeof quickCmd !== 'object') return null;
 let targetPeer = null;
 if (quickCmd.type === 'dm') {
  const bot = resolveQuickCommandDmTarget(quickCmd.botQuery);
  if (!bot) return null;
  targetPeer = Object.freeze({ ...bot });
 }
 const payload = buildQuickCommandResolvedTarget(quickCmd);
 if (!payload) return null;
 if (payload.type === 'dm' && !payload.recipientId) return null;
 const frozenPayload = Object.freeze(payload);
 return Object.freeze({
  targetPeer,
  targetId: frozenPayload.recipientId || null,
  targetName: frozenPayload.recipientLabel || frozenPayload.title || '',
  key: String(item.id || 'qcmd') + ':' + JSON.stringify(frozenPayload),
  prompt: Object.freeze(buildQuickCommandConfirmPrompt(frozenPayload)),
  payload: frozenPayload,
 });
}
function renderCommandPaletteConfirmBar() {
 const bar = $('cmdPaletteConfirmBar'), txt = $('cmdPaletteConfirmText'), okBtn = $('cmdPaletteConfirmBtn'), cancelBtn = $('cmdPaletteCancelConfirmBtn');
 if (!bar) return;
 if (!cmdPalettePendingConfirm) {
  const dlg = $('cmdPaletteDialog'), input = $('cmdPaletteInput'), active = document.activeElement;
  if ((!dlg || dlg.open) && input && active && typeof bar.contains === 'function' && bar.contains(active) && typeof input.focus === 'function') input.focus();
  bar.hidden = true;
  if (txt) txt.textContent = '';
  return;
 }
 const item = cmdPalettePendingConfirm.item;
 const prompt = cmdPalettePendingConfirm.prompt || (item && item.confirmPrompt);
 if (txt) txt.textContent = prompt && typeof prompt === 'object' ? t(prompt.ko, prompt.en) : text(prompt || t('이 명령을 실행할까요?', 'Run this command?'));
 if (okBtn) {
  okBtn.type = 'button';
  okBtn.textContent = t('확인 실행', 'Confirm');
  okBtn.setAttribute('aria-label', t('명령 실행 확인', 'Confirm command execution'));
 }
 if (cancelBtn) {
  cancelBtn.type = 'button';
  cancelBtn.textContent = t('취소', 'Cancel');
  cancelBtn.setAttribute('aria-label', t('명령 실행 확인 취소', 'Cancel command confirmation'));
 }
 bar.hidden = false;
}
function invalidateCommandPalettePendingConfirm() {
 if (!cmdPalettePendingConfirm) return;
 cmdPalettePendingConfirm = null;
 renderCommandPaletteConfirmBar();
}
function focusCommandPaletteInput() {
 const input = $('cmdPaletteInput');
 if (input && typeof input.focus === 'function') input.focus();
}
function armCommandPaletteItem(item) {
 if (!item) return false;
 const armedSnapshot = item.isQuickCmd ? buildQuickCommandArmedSnapshot(item) : null;
 if (item.isQuickCmd && !armedSnapshot) {
  if (item.quickCmd && item.quickCmd.type === 'dm') showToast(t('대상 봇을 찾을 수 없습니다: @' + item.quickCmd.botQuery, 'Bot not found: @' + item.quickCmd.botQuery), 'warn');
  renderCommandPaletteConfirmBar();
  focusCommandPaletteInput();
  return false;
 }
 cmdPalettePendingConfirm = {
  id: String(item.id || ''),
  payloadKey: armedSnapshot ? armedSnapshot.key : item.payloadKey,
  resolvedTargetId: armedSnapshot ? armedSnapshot.targetId : (item.resolvedTargetId || null),
  item,
  armed: armedSnapshot,
  prompt: armedSnapshot ? armedSnapshot.prompt : item.confirmPrompt,
 };
 renderCommandPaletteConfirmBar();
 focusCommandPaletteInput();
 return true;
}
function verifyCommandPalettePendingConfirm(pending) {
 if (!pending || !pending.item || pending.item.id !== pending.id) return false;
 const item = pending.item;
 if (item.isQuickCmd) {
  const armed = pending.armed;
  if (!armed || pending.payloadKey !== armed.key) return false;
  const payload = armed.payload;
  if (!payload || armed.key !== String(item.id || 'qcmd') + ':' + JSON.stringify(payload)) return false;
  if (item.payloadKey && item.payloadKey !== pending.payloadKey) return false;
  if (item.id === 'qcmd:dm') {
   if (!payload || payload.type !== 'dm' || !payload.recipientId || payload.recipientId !== pending.resolvedTargetId) return false;
   const current = resolveQuickCommandDmTarget(payload.botQuery);
   if (!current || String(current.id) !== String(pending.resolvedTargetId)) return false;
  }
  return true;
 }
 if (item.payloadKey !== pending.payloadKey) return false;
 const payload = item.resolvedTarget;
 if (item.id === 'qcmd:dm') {
  if (!payload || payload.type !== 'dm' || !payload.recipientId || payload.recipientId !== pending.resolvedTargetId) return false;
  const current = resolveQuickCommandDmTarget(payload.botQuery);
  if (!current || String(current.id) !== String(pending.resolvedTargetId)) return false;
 }
 return true;
}
function executeCommandPaletteItem(item, confirmation = null) {
 if (!item || typeof item.run !== 'function') return;
 const ctx = getCommandPaletteContext();
 if (!item.isQuickCmd && typeof cmdRecentStore !== 'undefined' && cmdRecentStore) cmdRecentStore.record(item);
 cmdPaletteSuppressFocusRestore = true;
 const dlg = $('cmdPaletteDialog');
 if (dlg && dlg.open) dlg.close();
 item.run(ctx, confirmation);
}
function commitCommandPalettePendingConfirm() {
 const pending = cmdPalettePendingConfirm;
 if (!pending) return false;
 if (!verifyCommandPalettePendingConfirm(pending)) {
  invalidateCommandPalettePendingConfirm();
  focusCommandPaletteInput();
  return false;
 }
 cmdPalettePendingConfirm = null;
 renderCommandPaletteConfirmBar();
 executeCommandPaletteItem(pending.item, pending);
 return true;
}
function cancelCommandPalettePendingConfirm() {
 if (!cmdPalettePendingConfirm) return;
 invalidateCommandPalettePendingConfirm();
 focusCommandPaletteInput();
}
function activateCommandPaletteItem(item, idx, source) {
 if (!item) return;
 if (Number.isInteger(idx)) {
  cmdPaletteActiveIdx = idx;
  syncCommandPaletteActiveDom();
 }
 if (!item.destructive) {
  executeCommandPaletteItem(item);
  return;
 }
 const pending = cmdPalettePendingConfirm;
 const sameArmed = pending && pending.id === String(item.id || '') && (pending.item === item || pending.payloadKey === item.payloadKey);
 if (sameArmed) {
  if (source === 'enter-input') commitCommandPalettePendingConfirm();
  else focusCommandPaletteInput();
  return;
 }
 if (pending) invalidateCommandPalettePendingConfirm();
 armCommandPaletteItem(item);
}
function renderCommandPalette() {
 invalidateCommandPalettePendingConfirm();
 const list = $('cmdPaletteList'), input = $('cmdPaletteInput'), cnt = $('cmdPaletteCount');
 if (!list || !input) return;
 const query = input.value || '';
 const catalog = buildCommandPaletteCatalog();
 const quickCmd = typeof parseQuickCommandInput === 'function' ? parseQuickCommandInput(query) : null;
 let matched = filterCommandPaletteItems(catalog, query);
 if (quickCmd) {
  const qItem = quickCmd.type === 'task'
   ? {
      id: 'qcmd:task',
      kubIcon: 'pin',
      title: t('빠른 업무 생성: ' + quickCmd.title, 'Quick Task: ' + quickCmd.title),
      subtitle: t('> task: Enter 두 번으로 확인 후 등록', '> task: press Enter twice to create'),
      group: t('빠른 명령', 'Quick Command'),
      meta: 'POST /api/tasks',
      quickCmd,
      run: (ctx, confirmation) => { if (typeof runQuickPaletteCommand === 'function') runQuickPaletteCommand(quickCmd, confirmation && confirmation.resolvedTargetId); },
     }
   : {
      id: 'qcmd:dm',
      kubIcon: 'chat',
      title: t('빠른 DM @' + quickCmd.botQuery + ': ' + quickCmd.message, 'Quick DM @' + quickCmd.botQuery + ': ' + quickCmd.message),
      subtitle: t('> dm @bot: Enter 두 번으로 확인 후 전송', '> dm @bot: press Enter twice to send'),
      group: t('빠른 명령', 'Quick Command'),
      meta: 'DM',
      quickCmd,
      run: (ctx, confirmation) => { if (typeof runQuickPaletteCommand === 'function') runQuickPaletteCommand(quickCmd, confirmation && confirmation.resolvedTargetId); },
     };
  decorateQuickCommandPaletteItem(qItem, quickCmd);
  matched = [qItem, ...matched];
 } else if (!query.trim() && typeof cmdRecentStore !== 'undefined' && cmdRecentStore) {
  const recentEntries = cmdRecentStore.list();
  const byId = new Map(catalog.map(c => [c.id, c]));
  const recentItems = recentEntries
   .map(r => byId.get(r.id))
   .filter(Boolean)
   .map(c => ({ ...c, group: t('최근 명령', 'Recent'), isRecent: true }));
  if (recentItems.length) {
   const seenRecent = new Set(recentItems.map(r => r.id));
   matched = [...recentItems, ...matched.filter(c => !seenRecent.has(c.id))];
  }
 }
 cmdPaletteItems = matched;
 if (cnt) cnt.textContent = String(cmdPaletteItems.length) + t('건', ' items');
 list.replaceChildren();
 if (!cmdPaletteItems.length) {
  input.removeAttribute('aria-activedescendant');
  const box = el('div', 'empty-state');
  box.append(el('p', 'empty', t('일치하는 대화방, 업무 또는 명령이 없습니다.', 'No matching rooms, tasks, or actions.')));
  const resetBtn = el('button', 'empty-state-cta', t('검색어 지우기', 'Clear search'));
  resetBtn.type = 'button';
  resetBtn.addEventListener('click', () => {
   input.value = '';
   renderCommandPalette();
   input.focus();
  });
  box.append(resetBtn);
  list.append(box);
  return;
 }
 cmdPaletteActiveIdx = Math.max(0, Math.min(cmdPaletteActiveIdx, cmdPaletteItems.length - 1));
 let lastGroup = '';
 cmdPaletteItems.forEach((item, idx) => {
  if ((!query.trim() || item.isQuickCmd) && item.group && item.group !== lastGroup) {
   lastGroup = item.group;
   list.append(el('div', 'cmd-palette-sec', item.group));
  }
  const btn = el('button', 'cmd-palette-item' + (idx === cmdPaletteActiveIdx ? ' active' : ''));
  btn.type = 'button';
  btn.id = 'cmdOpt-' + idx;
  btn.setAttribute('role', 'option');
  btn.setAttribute('aria-selected', String(idx === cmdPaletteActiveIdx));
  const left = el('span', 'cmd-palette-item-left');
  const ico = el('span', 'cmd-palette-item-ico');
  ico.setAttribute('aria-hidden', 'true');
  ico.append(createKubaiIcon(item.kubIcon || 'chevron', { size: 'sm' }));
  const txt = el('span', 'cmd-palette-item-text');
  const titleSpan = el('span', 'cmd-palette-item-title');
  const segs = (!item.isQuickCmd && query.trim() && typeof splitHighlightSegments === 'function')
   ? splitHighlightSegments(item.title, query)
   : [{ text: item.title, match: false }];
  for (const seg of segs) {
   if (seg.match) {
    const mk = document.createElement('mark');
    mk.className = 'cmd-hl';
    mk.textContent = seg.text;
    titleSpan.append(mk);
   } else {
    titleSpan.append(document.createTextNode(seg.text));
   }
  }
  txt.append(titleSpan);
  if (item.subtitle) txt.append(el('span', 'cmd-palette-item-sub', item.subtitle));
  left.append(ico, txt);
  btn.append(left);
  if (item.isRecent) btn.append(el('span', 'cmd-recent-badge', t('최근', 'Recent')));
  else if (item.meta) btn.append(el('span', 'cmd-palette-item-meta', item.meta));
  btn.addEventListener('mousemove', () => {
   if (cmdPaletteActiveIdx !== idx) {
    invalidateCommandPalettePendingConfirm();
    cmdPaletteActiveIdx = idx;
    syncCommandPaletteActiveDom();
   }
  });
  btn.addEventListener('click', () => activateCommandPaletteItem(item, idx, 'row-click'));
  list.append(btn);
 });
 syncCommandPaletteActiveDom();
}
function openCommandPalette() {
 const dlg = $('cmdPaletteDialog'), input = $('cmdPaletteInput');
 if (!dlg || !input) return;
 if (typeof markOnboardingMilestone === 'function') markOnboardingMilestone('cmdk');
 if (dlg.open) { input.focus(); input.select(); return; }
 cmdPalettePrevFocus = document.activeElement;
 cmdPaletteSuppressFocusRestore = false;
 cmdPalettePendingConfirm = null;
 cmdPaletteActiveIdx = 0;
 input.value = '';
 renderCommandPaletteConfirmBar();
 renderCommandPalette();
 dlg.showModal();
 input.focus();
}
function closeCommandPalette(restoreFocus = true) {
 const dlg = $('cmdPaletteDialog');
 invalidateCommandPalettePendingConfirm();
 if (!dlg || !dlg.open) return;
 if (!restoreFocus) cmdPaletteSuppressFocusRestore = true;
 dlg.close();
}
function moveCommandPaletteActive(delta) {
 invalidateCommandPalettePendingConfirm();
 if (!cmdPaletteItems.length) return;
 cmdPaletteActiveIdx = (cmdPaletteActiveIdx + delta + cmdPaletteItems.length) % cmdPaletteItems.length;
 syncCommandPaletteActiveDom();
}
function handleCommandPaletteEscapeDecision(event) {
 if (event) {
  event.preventDefault();
  event.stopPropagation();
 }
 if (cmdPalettePendingConfirm) {
  cancelCommandPalettePendingConfirm();
  return;
 }
 closeCommandPalette(true);
}
function handleCommandPaletteKeydown(event) {
 const key = event.key;
 const isEnterOrEscape = key === 'Enter' || key === 'Escape' || key === 'Esc';
 if (isEnterOrEscape && (event.repeat || event.isComposing || event.keyCode === 229)) {
  event.preventDefault();
  event.stopPropagation();
  return;
 }
 if (key === 'ArrowDown') {
  event.preventDefault();
  event.stopPropagation();
  moveCommandPaletteActive(1);
  return;
 }
 if (key === 'ArrowUp') {
  event.preventDefault();
  event.stopPropagation();
  moveCommandPaletteActive(-1);
  return;
 }
 if (key === 'Escape' || key === 'Esc') {
  handleCommandPaletteEscapeDecision(event);
  return;
 }
 if (key !== 'Enter') return;
 const target = event.target;
 if (target && (target.id === 'cmdPaletteCancelConfirmBtn' || target.id === 'cmdPaletteConfirmBtn')) return;
 event.preventDefault();
 event.stopPropagation();
 const row = target && typeof target.closest === 'function' ? target.closest('.cmd-palette-item') : null;
 if (row && row.id && row.id.startsWith('cmdOpt-')) {
  const rowIdx = Number(row.id.slice('cmdOpt-'.length));
  activateCommandPaletteItem(cmdPaletteItems[rowIdx], rowIdx, 'row-enter');
  return;
 }
 if (target && target.id === 'cmdPaletteInput') {
  activateCommandPaletteItem(cmdPaletteItems[cmdPaletteActiveIdx], cmdPaletteActiveIdx, 'enter-input');
 }
}
function renderShortcutCheatsheet() {
 const list = $('shortcutCheatsheetList');
 if (!list) return;
 const rows = [
  { keys: ['⌘K', 'Ctrl+K'], desc: t('명령 팔레트 열기 / 닫기', 'Open / toggle Command Palette') },
  { keys: ['⌘⇧F', 'Ctrl+Shift+F'], desc: t('전체 검색 열기 (메시지 · 업무 · 봇)', 'Open Global Search (Messages · Tasks · Bots)') },
  { keys: ['?'], desc: t('키보드 단축키 안내 열기', 'Open Keyboard Shortcuts') },
  { keys: ['/'], desc: t('활성 검색창 포커스 (대화방 / 현황판 / 팔레트)', 'Focus active search (Rooms / Board / Palette)') },
  { keys: ['⌘F', 'Ctrl+F'], desc: t('대화방 내 메시지 검색 (대화방 열림 시)', 'In-room message search (when Chat is open)') },
  { keys: ['Alt+↑', 'Alt+↓'], desc: t('대화방 위/아래 이동 (대화방 열림 시)', 'Step through visible rooms (when Chat is open)') },
  { keys: ['j', 'k'], desc: t('목록 다음 / 이전 항목 선택 (대화방 · 업무 보드)', 'Next / previous item in room or board list') },
  { keys: ['c'], desc: t('새 업무 바로 만들기', 'Create a new task') },
  { keys: ['g b', 'g m', 'g t', 'g h'], desc: t('보드 / 대화방 / 토폴로지 / 오늘 요약으로 이동', 'Go to Board / Messenger / Topology / Today') },
  { keys: ['⌘\\', 'Ctrl+\\'], desc: t('집중 모드 (Zen Mode) 전환', 'Toggle Zen / Focus mode') },
  { keys: ['Enter'], desc: t('메시지 전송 / 선택 실행 · 위험 명령은 두 번 확인 (Shift+Enter 줄바꿈)', 'Send message / run selection · destructive commands need a second Enter (Shift+Enter newline)') },
  { keys: ['Esc'], desc: t('팔레트 확인 취소 후 닫기 · 검색 · 대화창 닫기', 'Cancel palette confirmation first, then close dialogs or search') },
 ];
 list.replaceChildren();
 for (const row of rows) {
  const item = el('div', 'shortcut-row');
  item.append(el('span', '', row.desc));
  const keysWrap = el('span', 'shortcut-keys');
  for (const k of row.keys) keysWrap.append(el('kbd', 'cmd-kbd', k));
  item.append(keysWrap);
  list.append(item);
 }
}
function openShortcutCheatsheet() {
 const dlg = $('shortcutCheatsheetDialog');
 if (!dlg) return;
 if (dlg.open) return;
 shortcutPrevFocus = document.activeElement;
 renderShortcutCheatsheet();
 dlg.showModal();
 if ($('shortcutDialogClose')) $('shortcutDialogClose').focus();
}
function closeShortcutCheatsheet() {
 const dlg = $('shortcutCheatsheetDialog');
 if (dlg && dlg.open) dlg.close();
}
if ($('cmdPaletteBtn')) $('cmdPaletteBtn').addEventListener('click', () => openCommandPalette());
if ($('cmdPaletteInput')) {
 $('cmdPaletteInput').addEventListener('input', () => {
  invalidateCommandPalettePendingConfirm();
  cmdPaletteActiveIdx = 0;
  renderCommandPalette();
 });
}
if ($('cmdPaletteConfirmBtn')) $('cmdPaletteConfirmBtn').addEventListener('click', () => { commitCommandPalettePendingConfirm(); });
if ($('cmdPaletteCancelConfirmBtn')) $('cmdPaletteCancelConfirmBtn').addEventListener('click', () => { cancelCommandPalettePendingConfirm(); });
if ($('cmdPaletteDialog')) {
 $('cmdPaletteDialog').setAttribute('tabindex', '-1');
 $('cmdPaletteDialog').addEventListener('keydown', event => handleCommandPaletteKeydown(event));
 $('cmdPaletteDialog').addEventListener('click', event => { if (event.target === $('cmdPaletteDialog')) closeCommandPalette(true); });
 $('cmdPaletteDialog').addEventListener('cancel', event => { handleCommandPaletteEscapeDecision(event); });
 $('cmdPaletteDialog').addEventListener('close', () => {
  invalidateCommandPalettePendingConfirm();
  const prev = cmdPalettePrevFocus;
  const suppress = cmdPaletteSuppressFocusRestore;
  const closedDlg = $('cmdPaletteDialog');
  cmdPalettePrevFocus = null;
  cmdPaletteSuppressFocusRestore = false;
  if (!suppress && prev && prev.isConnected && typeof prev.focus === 'function') {
   requestAnimationFrame(() => {
    try {
     const palette = $('cmdPaletteDialog');
     if (palette && palette.open) return;
     const active = document.activeElement;
     const activeDialog = active && typeof active.closest === 'function' ? active.closest('dialog[open]') : null;
     const prevDialog = typeof prev.closest === 'function' ? prev.closest('dialog') : null;
     if (activeDialog && activeDialog !== closedDlg && activeDialog !== prevDialog) return;
     if (!prev.isConnected) return;
     prev.focus();
    } catch {}
   });
  }
 });
}
if ($('shortcutDialogClose')) $('shortcutDialogClose').addEventListener('click', closeShortcutCheatsheet);
if ($('shortcutCheatsheetDialog')) {
 $('shortcutCheatsheetDialog').addEventListener('click', event => { if (event.target === $('shortcutCheatsheetDialog')) closeShortcutCheatsheet(); });
 $('shortcutCheatsheetDialog').addEventListener('cancel', event => { event.preventDefault(); closeShortcutCheatsheet(); });
 $('shortcutCheatsheetDialog').addEventListener('close', () => {
  const prev = shortcutPrevFocus;
  shortcutPrevFocus = null;
  if (prev && prev.isConnected && typeof prev.focus === 'function') {
   requestAnimationFrame(() => { try { prev.focus(); } catch {} });
  }
 });
}
// --- W2: Mobile VisualViewport Height Sync (--ktm-vvh) ---
function syncVisualViewportHeight() {
 try {
  if (!window.visualViewport) return;
  const vh = Math.round(window.visualViewport.height);
  if (vh > 180) document.documentElement.style.setProperty('--ktm-vvh', vh + 'px');
 } catch {}
}
if (typeof window !== 'undefined' && window.visualViewport) {
 syncVisualViewportHeight();
 window.visualViewport.addEventListener('resize', syncVisualViewportHeight, { passive: true });
 window.visualViewport.addEventListener('scroll', syncVisualViewportHeight, { passive: true });
}
document.addEventListener('keydown',event => {
 const keyLower = (event.key || '').toLowerCase();
 // 1) Global Cmd+K / Ctrl+K -> toggle Command Palette
 if ((event.metaKey || event.ctrlKey) && !event.altKey && keyLower === 'k') {
  event.preventDefault();
  const dlg = $('cmdPaletteDialog');
  if (dlg && dlg.open) closeCommandPalette(true);
  else openCommandPalette();
  return;
 }
 // 1.2) Global Cmd+\ / Ctrl+\ -> toggle Zen / Focus Mode (#75)
 if ((event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && event.key === '\\') {
  event.preventDefault();
  if (typeof toggleZenMode === 'function') toggleZenMode();
  return;
 }
 // 1.5) Global Cmd+Shift+F / Ctrl+Shift+F -> toggle Global Cross-Room Search
 if ((event.metaKey || event.ctrlKey) && event.shiftKey && !event.altKey && keyLower === 'f') {
  event.preventDefault();
  const gsDlg = $('globalSearchDialog');
  if (gsDlg && gsDlg.open) { if (typeof closeGlobalSearch === 'function') closeGlobalSearch(true); }
  else if (typeof openGlobalSearch === 'function') openGlobalSearch();
  return;
 }
 // 2) Ctrl+F / Cmd+F inside Messenger -> open in-room message search
 if ((event.metaKey || event.ctrlKey) && !event.shiftKey && !event.altKey && keyLower === 'f') {
  const mDlg = $('messengerDialog'), cmdDlg = $('cmdPaletteDialog'), gsDlg = $('globalSearchDialog');
  if (mDlg && mDlg.open && !(cmdDlg && cmdDlg.open) && !(gsDlg && gsDlg.open) && typeof openKtmRoomSearch === 'function') {
   event.preventDefault();
   openKtmRoomSearch();
   return;
  }
 }
 // 2.5) Alt+Shift+ArrowDown -> Smart Next Unread / Needs You catch-up (guarded against inputs/IME)
 if (event.altKey && event.shiftKey && !event.ctrlKey && !event.metaKey && event.key === 'ArrowDown') {
  if (!event.isComposing && event.keyCode !== 229 && !isTypingElement(document.activeElement)) {
   const mDlg = $('messengerDialog'), cmdDlg = $('cmdPaletteDialog'), scDlg = $('shortcutCheatsheetDialog'), afDlg = $('activityFeedDialog');
   if (mDlg && mDlg.open && !(cmdDlg && cmdDlg.open) && !(scDlg && scDlg.open) && !(afDlg && afDlg.open)) {
    event.preventDefault();
    if (typeof jumpToNextNeedsYouRoom === 'function') jumpToNextNeedsYouRoom();
    return;
   }
  }
 }
 // 3) Alt+ArrowUp / Alt+ArrowDown inside Messenger -> step through visible rooms
 if (event.altKey && !event.shiftKey && !event.ctrlKey && !event.metaKey && (event.key === 'ArrowUp' || event.key === 'ArrowDown')) {
  const mDlg = $('messengerDialog'), cmdDlg = $('cmdPaletteDialog'), scDlg = $('shortcutCheatsheetDialog');
  if (mDlg && mDlg.open && !(cmdDlg && cmdDlg.open) && !(scDlg && scDlg.open)) {
   const roomButtons = [...($('ktmRoomList') ? $('ktmRoomList').querySelectorAll('.ktm-room-item[data-room-id]') : [])];
   if (roomButtons.length > 1) {
    event.preventDefault();
    const curIdx = roomButtons.findIndex(b => b.dataset.roomId === activeRoomId);
    const delta = event.key === 'ArrowDown' ? 1 : -1;
    const nextIdx = curIdx >= 0 ? (curIdx + delta + roomButtons.length) % roomButtons.length : 0;
    const nextId = roomButtons[nextIdx] && roomButtons[nextIdx].dataset.roomId;
    if (nextId && typeof selectMessengerRoom === 'function') selectMessengerRoom(nextId);
    return;
   }
  }
 }
 // 4) '?' shortcut cheatsheet (only when not typing)
 if (event.key === '?' && !event.ctrlKey && !event.metaKey && !event.altKey && !isTypingElement(document.activeElement)) {
  event.preventDefault();
  const scDlg = $('shortcutCheatsheetDialog');
  if (scDlg && scDlg.open) closeShortcutCheatsheet();
  else openShortcutCheatsheet();
  return;
 }
 // 5) '/' focus active search (only when not typing)
 if (event.key === '/' && !event.ctrlKey && !event.metaKey && !event.altKey && !event.shiftKey && !isTypingElement(document.activeElement)) {
  event.preventDefault();
  const mDlg = $('messengerDialog');
  if (mDlg && mDlg.open && $('ktmSidebarSearch') && $('ktmSidebarSearch').offsetParent !== null) {
   $('ktmSidebarSearch').focus();
   $('ktmSidebarSearch').select();
  } else if (boardOpen && $('boardSearch')) {
   $('boardSearch').focus();
   $('boardSearch').select();
  } else {
   openCommandPalette();
  }
  return;
 }
 // 5.5) Linear j/k list nav & chord shortcuts (c, g b, g m, g t, g h) (#55)
 if (!event.ctrlKey && !event.metaKey && !event.altKey && !event.isComposing && event.keyCode !== 229 && typeof dispatchLinearKeyboardShortcut === 'function') {
  if (dispatchLinearKeyboardShortcut(event)) return;
 }
 if (event.key !== 'Escape') return;
 if ($('topoContextMenu') && !$('topoContextMenu').hidden) { event.preventDefault(); event.stopPropagation(); if (typeof closeTopoContextMenu === 'function') closeTopoContextMenu(); return; }
 if ($('boardMultiFilterPopover') && !$('boardMultiFilterPopover').hidden) { event.preventDefault(); event.stopPropagation(); if (typeof closeBoardMultiFilter === 'function') closeBoardMultiFilter(true); return; }
 if ($('todayOverviewDialog') && $('todayOverviewDialog').open) { event.preventDefault(); event.stopPropagation(); if (typeof closeTodayOverviewDialog === 'function') closeTodayOverviewDialog(true); return; }
 if ($('activityFeedDialog') && $('activityFeedDialog').open) { event.preventDefault(); event.stopPropagation(); if (typeof closeActivityFeedDialog === 'function') closeActivityFeedDialog(true); return; }
 if ($('codeArtifactDialog') && $('codeArtifactDialog').open) { event.preventDefault(); event.stopPropagation(); if (typeof closeCodeArtifactDialog === 'function') closeCodeArtifactDialog(true); return; }
 if ($('globalSearchDialog') && $('globalSearchDialog').open) { event.preventDefault(); if (typeof closeGlobalSearch === 'function') closeGlobalSearch(true); return; }
 if ($('cmdPaletteDialog') && $('cmdPaletteDialog').open) { event.preventDefault(); closeCommandPalette(true); return; }
 if ($('shortcutCheatsheetDialog') && $('shortcutCheatsheetDialog').open) { event.preventDefault(); closeShortcutCheatsheet(); return; }
 if ($('ktmGalleryDrawer') && !$('ktmGalleryDrawer').hidden && $('messengerDialog') && $('messengerDialog').open) {
  event.preventDefault();
  event.stopPropagation();
  if (typeof closeGalleryDrawer === 'function') closeGalleryDrawer(true);
  return;
 }
 if ($('ktmThreadDrawer') && !$('ktmThreadDrawer').hidden && $('messengerDialog') && $('messengerDialog').open) {
  event.preventDefault();
  event.stopPropagation();
  if (typeof closeThreadDrawer === 'function') closeThreadDrawer(true);
  return;
 }
 if ($('ktmRoomSearchBar') && !$('ktmRoomSearchBar').hidden && $('messengerDialog') && $('messengerDialog').open) {
  event.preventDefault();
  if (typeof closeKtmRoomSearch === 'function') closeKtmRoomSearch(true);
  return;
 }
 if ($('ktmBookmarksPopover') && !$('ktmBookmarksPopover').hidden && $('messengerDialog') && $('messengerDialog').open) {
  event.preventDefault();
  if (typeof closeBookmarksPopover === 'function') closeBookmarksPopover(true);
  return;
 }
 if ($('ktmApprovalsPopover') && !$('ktmApprovalsPopover').hidden && $('messengerDialog') && $('messengerDialog').open) {
  event.preventDefault();
  if (typeof closeApprovalsPopover === 'function') closeApprovalsPopover(true);
  return;
 }
 if ($('boardExportMenu') && !$('boardExportMenu').hidden && boardOpen) {
  event.preventDefault();
  if (typeof closeBoardExportMenu === 'function') closeBoardExportMenu(true);
  return;
 }
 if ($('taskInspectorDrawer') && !$('taskInspectorDrawer').hidden && boardOpen) {
  event.preventDefault();
  if (typeof closeTaskInspector === 'function') closeTaskInspector(true);
  return;
 }
 const popover = $('pairPopover');
 if (popover && !popover.hidden) { event.preventDefault(); closePairPopover(); return; }
 const hp = $('hostPopover');
 if (hp && !hp.hidden) { event.preventDefault(); closeHostPopover(); }
});
let inspectorCollapsed = true;
try { inspectorCollapsed = localStorage.getItem('peers_bridge.inspectorCollapsed') !== '0'; } catch {}
function currentInspectorWidth() { const inspector = document.querySelector('.inspector'), w = inspector ? inspector.getBoundingClientRect().width : 0; return w > 0 ? w : (window.innerWidth <= 1050 ? 350 : 380); }
function setInspectorCollapsed(collapsed, options = {}) {
 inspectorCollapsed = !!collapsed;
 const workspace = $('workspace'), btn = $('toggleInspector');
 if (workspace) workspace.classList.toggle('inspector-collapsed', inspectorCollapsed);
 if (btn) {
  btn.setAttribute('aria-pressed', String(!inspectorCollapsed));
  btn.title = inspectorCollapsed ? t('우측 봇 관리 패널 열기','Open Bot Manager panel') : t('우측 봇 관리 패널 닫기','Close Bot Manager panel');
  btn.setAttribute('aria-label', btn.title);
 }
 if (options.persist !== false) savePreference('peers_bridge.inspectorCollapsed', inspectorCollapsed ? '1' : '0');
 updateCanvasSubtitle();
 if (!inspectorCollapsed) updateSplitterAria(currentInspectorWidth());
 if (options.refit !== false) {
  requestAnimationFrame(() => {
   if (atFit && topologyBounds) { camera = fitCameraForBounds(topologyBounds, topologySize); fitRefWidth = camera.w; applyCamera(); }
   else if (atFit) renderTopology();
  });
 }
}
$('toggleInspector').addEventListener('click',() => setInspectorCollapsed(!inspectorCollapsed));
$('collapseInspector').addEventListener('click',() => setInspectorCollapsed(true));
if ($('inspectorBackdrop')) $('inspectorBackdrop').addEventListener('click',() => setInspectorCollapsed(true));
if (window.innerWidth <= 760) inspectorCollapsed = true;
setInspectorCollapsed(inspectorCollapsed,{persist:false,refit:false});
let instrumentsCollapsed = window.innerWidth <= 760;
try {
 const savedInst = localStorage.getItem('peers_bridge.instrumentsCollapsed');
 if (savedInst === '1' || savedInst === '0') instrumentsCollapsed = savedInst === '1';
} catch {}
function syncInstrumentsToggle() {
 const btn = $('toggleInstruments');
 if (!btn) return;
 setKubBtnLabel(btn, instrumentsCollapsed ? t('지표 ▾','Metrics ▾') : t('지표 ▴','Metrics ▴'));
 btn.setAttribute('aria-pressed', String(!instrumentsCollapsed));
 btn.setAttribute('aria-expanded', String(!instrumentsCollapsed));
 btn.title = instrumentsCollapsed ? t('상단 지표 바 펼치기','Show metrics bar') : t('상단 지표 바 접기','Hide metrics bar');
 btn.setAttribute('aria-label', btn.title);
}
function setInstrumentsCollapsed(collapsed, options = {}) {
 instrumentsCollapsed = !!collapsed;
 const chrome = document.querySelector('header.chrome');
 if (chrome) chrome.classList.toggle('instruments-collapsed', instrumentsCollapsed);
 syncInstrumentsToggle();
 if (options.persist !== false) savePreference('peers_bridge.instrumentsCollapsed', instrumentsCollapsed ? '1' : '0');
 if (options.refit !== false) {
  requestAnimationFrame(() => {
   if (atFit && topologyBounds) { camera = fitCameraForBounds(topologyBounds, topologySize); fitRefWidth = camera.w; applyCamera(); }
   else if (atFit) renderTopology();
  });
 }
}
$('toggleInstruments').addEventListener('click',() => setInstrumentsCollapsed(!instrumentsCollapsed));
if ($('mobileInstrumentsClose')) $('mobileInstrumentsClose').addEventListener('click',() => setInstrumentsCollapsed(true));
setInstrumentsCollapsed(instrumentsCollapsed,{persist:false,refit:false});
function updateSplitterAria(width) {
 const splitter = $('inspectorSplitter'), bounds = inspectorWidthBounds(window.innerWidth);
 if (!splitter) return;
 splitter.setAttribute('aria-valuemin',String(bounds.min)); splitter.setAttribute('aria-valuemax',String(Math.max(bounds.min,bounds.max))); splitter.setAttribute('aria-valuenow',String(Math.round(width)));
}
function applyInspectorWidth(width) {
 const workspace = document.querySelector('.workspace');
 if (!workspace) return 0;
 const clamped = clampInspectorWidth(width,window.innerWidth);
 workspace.style.setProperty('--inspector-width',clamped + 'px');
 updateSplitterAria(clamped);
 return clamped;
}
function removeStoredInspectorWidth() { try { localStorage.removeItem('peers_bridge.inspectorWidth'); } catch { status('globalError','Browser storage is unavailable. This width will last only for this page session.'); } }
function resetInspectorWidth() {
 const workspace = document.querySelector('.workspace');
 if (workspace) workspace.style.removeProperty('--inspector-width');
 removeStoredInspectorWidth();
 const width = window.innerWidth <= 1050 ? 350 : 380;
 updateSplitterAria(width);
 if (atFit) renderTopology();
}
function initInspectorSplitter() {
 const splitter = $('inspectorSplitter'), workspace = document.querySelector('.workspace');
 if (!splitter || !workspace) return;
 let dragPointer = null, refitFrame = 0;
 try {
  const raw = localStorage.getItem('peers_bridge.inspectorWidth'), stored = raw == null ? NaN : Number(raw);
  if (Number.isFinite(stored)) applyInspectorWidth(stored); else updateSplitterAria(currentInspectorWidth());
 } catch { updateSplitterAria(currentInspectorWidth()); }
 function scheduleRefit() {
  if (refitFrame) return;
  refitFrame = requestAnimationFrame(() => { refitFrame = 0; if (atFit) renderTopology(); });
 }
 splitter.addEventListener('pointerdown',event => { if (event.button !== 0) return; event.preventDefault(); dragPointer = event.pointerId; workspace.classList.add('resizing'); });
 window.addEventListener('pointermove',event => {
  if (dragPointer == null || event.pointerId !== dragPointer) return;
  applyInspectorWidth(window.innerWidth - event.clientX - 3);
  scheduleRefit();
  event.preventDefault();
 });
 function endDrag(event) {
  if (dragPointer == null || event.pointerId !== dragPointer) return;
  dragPointer = null; workspace.classList.remove('resizing');
  const width = applyInspectorWidth(currentInspectorWidth());
  savePreference('peers_bridge.inspectorWidth',String(width));
 }
 window.addEventListener('pointerup',endDrag);
 window.addEventListener('pointercancel',endDrag);
 splitter.addEventListener('dblclick',resetInspectorWidth);
 splitter.addEventListener('keydown',event => {
  if (event.key === 'Home') { event.preventDefault(); resetInspectorWidth(); return; }
  if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
  event.preventDefault();
  const delta = event.key === 'ArrowLeft' ? 16 : -16, width = applyInspectorWidth(currentInspectorWidth() + delta);
  savePreference('peers_bridge.inspectorWidth',String(width));
  if (atFit) renderTopology();
 });
}
initInspectorSplitter();
const topologyRoot = $('topology');
topologyRoot.addEventListener('wheel',event => {
 if (!topologySize) return;
 event.preventDefault();
 if (!event.ctrlKey && (event.shiftKey || Math.abs(event.deltaX) > Math.abs(event.deltaY))) {
  const delta = screenDeltaToWorld(event.deltaX,event.deltaY);
  setCamera({x:camera.x + delta.x,y:camera.y + delta.y,w:camera.w,h:camera.h},true);
  return;
 }
 const factor = clampValue(Math.exp(-event.deltaY * (event.ctrlKey ? .01 : .0015)),.75,1.33);
 setCamera(zoomAt(camera,clientToWorld(event.clientX,event.clientY),factor,fitRefWidth || topologySize),true);
},{passive:false});
topologyRoot.addEventListener('gesturestart',event => { event.preventDefault(); },{passive:false});
topologyRoot.addEventListener('gesturechange',event => { event.preventDefault(); },{passive:false});
topologyRoot.addEventListener('pointerdown',topologyPointerDown);
window.addEventListener('pointermove',topologyPointerMove);
window.addEventListener('pointerup',topologyPointerEnd);
window.addEventListener('pointercancel',topologyPointerEnd);
window.addEventListener('resize',() => { if (atFit && topologyBounds) { camera = fitCameraForBounds(topologyBounds,topologySize); fitRefWidth = camera.w; applyCamera(); } });
topologyRoot.addEventListener('keydown',event => {
 if (event.target !== topologyRoot) return;
 if (event.key === '+' || event.key === '=') { event.preventDefault(); zoomStep(1.2); }
 else if (event.key === '-') { event.preventDefault(); zoomStep(1 / 1.2); }
 else if (event.key === '0') { event.preventDefault(); fitTopology(); }
 else if (event.key.startsWith('Arrow')) {
  event.preventDefault();
  const dx = event.key === 'ArrowLeft' ? -40 : event.key === 'ArrowRight' ? 40 : 0, dy = event.key === 'ArrowUp' ? -40 : event.key === 'ArrowDown' ? 40 : 0;
  if (dx || dy) setCamera({x:camera.x + dx,y:camera.y + dy,w:camera.w,h:camera.h},true);
 }
});
$('zoomOut').addEventListener('click',() => zoomStep(1 / 1.2));
$('zoomIn').addEventListener('click',() => zoomStep(1.2));
$('fitCamera').addEventListener('click',fitTopology);
$('autoLayout').addEventListener('click',() => { layout = Object.create(null); saveLayout(); atFit = true; renderTopology(); });

