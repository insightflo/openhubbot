// --- Hybrid Bot-First UI: Top Live Bots Presence Rail (#ktmLiveBotsRail) (start) ---
// Horizontal presence rail dynamically mounted at the top of the messenger room
// sidebar — inserted as the preceding sibling of the room list (#ktmRoomList,
// the web equivalent of the desktop #ktmRooms region) inside .ktm-sidebar.
// HubBot leads the rail, followed by online/working/idle agent bots rendered
// as compact tactile circular avatar buttons (role="button" + aria-label) with
// a live status ring (.is-working / .is-online / .is-idle) and a 1-line
// truncated alias. Clicking a button jumps straight to its direct:<bot_id>
// room through openMessengerRoom(). All DOM is built with
// createElement/textContent (zero HTML-string sinks), every label runs through
// t() for full KO/EN parity, and rendering piggybacks on every
// renderMessengerSidebar() call via a self-installing bridge so no existing
// module needs to change.
function ktmLiveBotsStatusLabel(state) {
 if (state === 'working') return t('작업 중', 'Working');
 if (state === 'idle') return t('대기 중', 'Idle');
 return t('온라인', 'Online');
}
function ktmLiveBotsStateRank(state) {
 if (state === 'working') return 0;
 if (state === 'online') return 1;
 return 2;
}
// Rail state from a peerActivity() result: working/waiting => working ring,
// an idle presence reason => idle ring, otherwise the plain online ring.
function ktmLiveBotsStateForActivity(act) {
 const state = act && act.state;
 if (state === 'working' || state === 'waiting') return 'working';
 if (act && act.presence_reason) return 'idle';
 return 'online';
}
function ktmLiveBotsInitial(name) {
 const trimmed = text(name).trim();
 if (!trimmed) return '#';
 return Array.from(trimmed)[0].toUpperCase();
}
// Pure model: HubBot (when the hub snapshot exists) first, then every online
// bot peer, each with its direct room id, display name and rail state.
function buildKtmLiveBotsRailModel() {
 const entries = [];
 const hb = typeof hubBotSnapshot === 'function' ? hubBotSnapshot() : null;
 if (hb) {
  const hbRoomId = typeof HUBBOT_ROOM_ID === 'string' ? HUBBOT_ROOM_ID : 'direct:hubbot';
  const hbPeer = typeof hubBotPeer === 'function' ? hubBotPeer(hb) : null;
  let hbState = 'online';
  if (hb.activity === 'working') hbState = 'working';
  else if (hb.online === false) hbState = 'idle';
  else if (typeof deriveHubBotPresenceReason === 'function' && deriveHubBotPresenceReason(hb)) hbState = 'idle';
  entries.push({
   id: 'hubbot',
   roomId: hbRoomId,
   name: text(hb.display_name).trim() || 'HubBot',
   state: hbState,
   peer: hbPeer,
   isHub: true,
  });
 }
 const bots = typeof botPeers === 'function' ? botPeers() : [];
 for (const bot of bots) {
  if (!bot || (typeof online === 'function' && !online(bot))) continue;
  const act = typeof peerActivity === 'function' ? peerActivity(bot) : null;
  const botId = text(bot.id).trim();
  if (!botId) continue;
  const botName = typeof peerLabel === 'function' ? text(peerLabel(bot)).trim() : (text(bot.alias).trim() || botId);
  entries.push({
   id: botId,
   roomId: 'direct:' + botId,
   name: botName || botId,
   state: ktmLiveBotsStateForActivity(act),
   peer: bot,
   isHub: false,
  });
 }
 entries.sort((a, b) => {
  const hubDelta = (a.isHub ? 0 : 1) - (b.isHub ? 0 : 1);
  if (hubDelta) return hubDelta;
  const rankDelta = ktmLiveBotsStateRank(a.state) - ktmLiveBotsStateRank(b.state);
  if (rankDelta) return rankDelta;
  return a.name.localeCompare(b.name);
 });
 return entries;
}
function buildKtmLiveBotsRailButton(entry) {
 const btn = el('button', 'ktm-lb-btn is-' + (entry.state || 'online'));
 btn.type = 'button';
 btn.setAttribute('role', 'button');
 btn.dataset.roomId = entry.roomId;
 btn.dataset.botId = entry.id;
 btn.dataset.state = entry.state || 'online';
 const statusLabel = ktmLiveBotsStatusLabel(entry.state);
 const fullLabel = entry.name + ' · ' + statusLabel;
 btn.setAttribute('aria-label', fullLabel);
 btn.title = fullLabel;
 const avatar = el('span', 'ktm-lb-av');
 const slimeState = entry.state === 'working' ? 'busy' : 'online';
 const botAvatar = (entry.peer && typeof createBotAvatarEl === 'function')
  ? createBotAvatarEl(entry.peer, 'sm', { state: slimeState })
  : null;
 if (botAvatar) avatar.append(botAvatar);
 else avatar.append(el('span', 'ktm-lb-av-fallback', ktmLiveBotsInitial(entry.name)));
 const ring = el('i', 'ktm-lb-ring');
 ring.setAttribute('aria-hidden', 'true');
 avatar.append(ring);
 btn.append(avatar, el('span', 'ktm-lb-name', entry.name));
 const isActive = typeof activeRoomId === 'string' && activeRoomId === entry.roomId;
 btn.setAttribute('aria-current', isActive ? 'true' : 'false');
 btn.addEventListener('click', () => {
  if (typeof openMessengerRoom === 'function') openMessengerRoom(entry.roomId);
 });
 return btn;
}
// The rail element never lives in static markup: it is created on demand and
// mounted as the top sibling of the room list inside the sidebar.
function ensureKtmLiveBotsRailMounted() {
 const existing = $('ktmLiveBotsRail');
 if (existing) return existing;
 const list = $('ktmRoomList');
 if (!list || !list.parentElement) return null;
 const rail = el('div', 'ktm-live-bots-rail');
 rail.id = 'ktmLiveBotsRail';
 rail.setAttribute('role', 'group');
 rail.setAttribute('aria-label', t('실시간 봇 프레즌스', 'Live bots presence'));
 list.parentElement.insertBefore(rail, list);
 return rail;
}
function renderKtmLiveBotsRail() {
 const rail = ensureKtmLiveBotsRailMounted();
 if (!rail) return;
 // Keep the group label bilingual even when the entries themselves are unchanged.
 rail.setAttribute('aria-label', t('실시간 봇 프레즌스', 'Live bots presence'));
 const entries = buildKtmLiveBotsRailModel();
 const renderSig = [
  lang,
  typeof activeRoomId === 'string' ? activeRoomId : '',
  entries.map(entry => entry.id + ':' + entry.roomId + ':' + entry.name + ':' + entry.state).join(','),
 ].join('|');
 if (rail.dataset.renderSig === renderSig) return;
 rail.dataset.renderSig = renderSig;
 rail.replaceChildren(...entries.map(buildKtmLiveBotsRailButton));
 rail.hidden = entries.length === 0;
}
// Wrap renderMessengerSidebar() so the rail refreshes together with the room
// list (initial mount, room switches, presence/language updates) without
// touching the existing sidebar module.
function installKtmLiveBotsRailBridge() {
 if (typeof renderMessengerSidebar !== 'function') return false;
 if (renderMessengerSidebar.name === 'renderMessengerSidebarWithLiveBotsRail') return true;
 const baseSidebarRender = renderMessengerSidebar;
 renderMessengerSidebar = function renderMessengerSidebarWithLiveBotsRail() {
  baseSidebarRender();
  renderKtmLiveBotsRail();
 };
 return true;
}
if (typeof renderMessengerSidebar === 'function') installKtmLiveBotsRailBridge();
// --- Hybrid Bot-First UI: Top Live Bots Presence Rail (#ktmLiveBotsRail) (end) ---
