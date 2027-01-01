// --- Bot Avatar v2 Character Set & Same-Engine Role Badge Pure Helpers ---
const BOT_AVATAR_V2_CHARACTER_LIST = Object.freeze([
 'herdr',
 'grokbot',
 'hermes',
 'muse',
 'claude',
 'openbot',
 'pickle',
]);
const BOT_AVATAR_V2_CHARACTER_IDS = new Set(BOT_AVATAR_V2_CHARACTER_LIST);
const BOT_AVATAR_V2_SIZE_PX = Object.freeze({
 xs: 22,
 sm: 28,
 md: 36,
 lg: 44,
 xl: 76,
});

function isBotAvatarV2Character(charId) {
 const key = String(charId || '').trim().toLowerCase();
 return BOT_AVATAR_V2_CHARACTER_IDS.has(key);
}

function botAvatarSizeToPx(size) {
 if (typeof size === 'number' && Number.isFinite(size) && size > 0) return size;
 const key = String(size || 'md').trim().toLowerCase();
 return BOT_AVATAR_V2_SIZE_PX[key] || 36;
}

function botAvatarV2UsesFullVariant(size, opts = {}) {
 if (opts && typeof opts.full === 'boolean') return opts.full;
 const px = opts && Number.isFinite(Number(opts.px)) ? Number(opts.px) : botAvatarSizeToPx(size);
 return px >= 64;
}

function getBotAvatarV2ImageUrl(charId, opts = {}) {
 const key = String(charId || '').trim().toLowerCase();
 if (!BOT_AVATAR_V2_CHARACTER_IDS.has(key)) return '';
 const useFull = botAvatarV2UsesFullVariant(opts && opts.size, opts);
 return (useFull ? '/assets/bot-avatars/v2-full/' : '/assets/bot-avatars/v2/') + key + '.png';
}

// Pure deterministic non-color differentiator for same-engine bots (1:1 with Mobile).
// Uses immutable peer.id plus role/alias hints and returns a compact 1-char code
// (P/T/W, 1/2, D/R) or '' when no disambiguation badge is needed.
function resolveBotRoleBadge(peer) {
 if (!peer || typeof peer !== 'object') return '';
 const parts = [
  peer.id,
  peer.alias,
  peer.display_name,
  peer.agent_name,
  peer.role,
 ].filter(v => typeof v === 'string' && v.trim().length > 0);
 if (!parts.length) return '';
 const hay = parts.join(' ').toLowerCase();

 // Herdr / Lead multi-repo disambiguation: peers-team -> T, paperwork -> W, peers -> P
 if (/(?:^|[\s:_-])peers[\s_-]*team(?:$|[\s:_-])/.test(hay)) return 'T';
 if (/(?:^|[\s:_-])paperwork(?:$|[\s:_-])/.test(hay)) return 'W';
 if (/(?:^|[\s:_-])peers(?:$|[\s:_-])/.test(hay) && (/(?:리드|\blead\b|\bherdr\b)/.test(hay) || /peers[\s_-]*(?:lead|리드)/.test(hay))) {
  return 'P';
 }

 // Muse numbered instances: 뮤즈1 / muse-1 -> 1, 뮤즈2 / muse-2 -> 2
 const museNum = /(?:뮤즈|muse)[\s_-]*([1-9])(?:\b|$)/.exec(hay);
 if (museNum) return museNum[1];

 // Hermes role variants: researcher -> R, default -> D, ops -> O, coder -> C
 if (/(?:\bhermes\b|헤르메스)/.test(hay)) {
  if (/(?:researcher|research|리서치)/.test(hay)) return 'R';
  if (/(?:default|기본)/.test(hay)) return 'D';
  if (/(?:^|[\s:_-])ops(?:$|[\s:_-])|운영/.test(hay)) return 'O';
  if (/(?:coder|dev|개발)/.test(hay)) return 'C';
 }

 // Generic numbered multi-instance same-engine suffix (e.g. grok-2, claude-2, openbot-1)
 const engNum = /(?:grokbot|grok|그록|claude|클로드|openbot|오픈봇|herdr|hermes|헤르메스|pickle|피클)[\s_-]*([1-9])(?:\b|$)/.exec(hay);
 if (engNum) return engNum[1];

 return '';
}

function createBotAvatarV2Node(peer, resolved, size, slimeState, seed, opts = {}) {
 const px = opts && Number.isFinite(Number(opts.px)) ? Number(opts.px) : botAvatarSizeToPx(size);
 const useFull = botAvatarV2UsesFullVariant(size, opts);
 const src = getBotAvatarV2ImageUrl(resolved.character, { size, px, full: useFull });
 const frame = el('span', 'bot-av-v2-frame' + (useFull ? ' bot-av-v2-frame--full' : ' bot-av-v2-frame--face') + (slimeState === 'offline' ? ' is-offline' : ''));
 frame.dataset.v2Char = resolved.character;
 frame.dataset.v2Variant = useFull ? 'full' : 'face';

 const img = document.createElement('img');
 img.src = src;
 img.className = 'bot-av-v2-img';
 img.alt = (peer && (peer.alias || peer.display_name || peer.id)) ? String(peer.alias || peer.display_name || peer.id) : resolved.character;
 img.decoding = 'async';
 img.referrerPolicy = 'no-referrer';
 img.addEventListener('error', () => {
  if (!frame.isConnected) return;
  const fallbackWrap = el('span', 'bot-av-inner');
  if (typeof createBotSlimeSvg === 'function') {
   fallbackWrap.append(createBotSlimeSvg(resolved, { state: slimeState, seed }));
  }
  frame.replaceWith(fallbackWrap);
 });
 frame.append(img);

 if (px >= 36 && !(opts && opts.hideRoleBadge)) {
  const badgeCode = resolveBotRoleBadge(peer);
  if (badgeCode) {
   const badge = el('span', 'bot-av-role-badge', badgeCode);
   badge.dataset.roleBadge = badgeCode;
   badge.setAttribute('aria-hidden', 'true');
   frame.append(badge);
  }
 }
 return frame;
}
// --- End Bot Avatar v2 Character Set Pure Helpers ---
