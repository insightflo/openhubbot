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
// Only completely uncustomized non-personal service bots auto-default to v2.
// Personal personas (role=pickle / bui) stay on legacy default unless the user
// explicitly selects 'v2-pickle' in the avatar picker.
const BOT_AVATAR_V2_AUTO_CHARACTER_IDS = new Set([
 'herdr',
 'grokbot',
 'hermes',
 'muse',
 'claude',
 'openbot',
]);
const BOT_AVATAR_V2_PERSONAL_ROLES = new Set([
 'pickle',
 'bui',
 'personal',
 'human',
]);
const BOT_AVATAR_V2_PERSONAL_KINDS = new Set([
 'personal',
 'human',
]);
const BOT_AVATAR_V2_SIZE_PX = Object.freeze({
 xs: 22,
 sm: 28,
 md: 36,
 lg: 44,
 xl: 76,
});

function isPersonalBotAvatarPeer(peer) {
 if (!peer || typeof peer !== 'object') return false;
 const role = String(peer.role || '').trim().toLowerCase();
 const kind = String(peer.kind || '').trim().toLowerCase();
 return BOT_AVATAR_V2_PERSONAL_ROLES.has(role) || BOT_AVATAR_V2_PERSONAL_KINDS.has(kind);
}

function extractBotAvatarV2OptInKey(charId) {
 const key = String(charId || '').trim().toLowerCase();
 if (!key.startsWith('v2-')) return '';
 const base = key.slice(3);
 return BOT_AVATAR_V2_CHARACTER_IDS.has(base) ? base : '';
}

function isBotAvatarV2OptInCharacter(charId) {
 return Boolean(extractBotAvatarV2OptInKey(charId));
}

function isBotAvatarV2Character(charId) {
 const key = String(charId || '').trim().toLowerCase();
 return BOT_AVATAR_V2_CHARACTER_IDS.has(key) || isBotAvatarV2OptInCharacter(key);
}

function isBotAvatarV2AutoCharacter(charId) {
 const key = String(charId || '').trim().toLowerCase();
 return BOT_AVATAR_V2_AUTO_CHARACTER_IDS.has(key);
}

// Single source of truth for deciding whether a peer renders v2 3D clay vs legacy Slime:
//   Rule D: Explicit 'v2-*' opt-in -> V2Frame honoring user-chosen shape & color tint rim.
//   Rule A: Any explicit legacy customization (resolved.isCustom && not v2-*) -> legacy Slime!
//   Rule B: Personal peers (role in {pickle,bui,personal,human} or kind in {personal,human})
//           -> NEVER auto-switched to v2.
//   Rule C: Uncustomized non-personal service bot in {herdr,grokbot,hermes,muse,claude,openbot}
//           matched by an actual recognized service family (matchedByFamily === true,
//           NEVER hash_fallback) -> neutral unified V2Frame.
function resolveBotAvatarV2RenderPlan(peer, resolved, opts = {}) {
 if (opts && opts.forceSlime) return null;
 if (!resolved || typeof resolved !== 'object') return null;
 const charId = String(resolved.character || '').trim().toLowerCase();
 if (!charId) return null;

 const optInKey = extractBotAvatarV2OptInKey(charId);
 if (optInKey) {
  return {
   assetKey: optInKey,
   isOptIn: true,
   applyShapeAndColor: true,
   shape: String(resolved.shape || 'circle').trim().toLowerCase() || 'circle',
   color: String(resolved.color || 'slate').trim().toLowerCase() || 'slate',
  };
 }

 if (resolved.isCustom) return null;

 if (isPersonalBotAvatarPeer(peer)) return null;

 if (resolved.matchedByFamily !== true) return null;

 if (!BOT_AVATAR_V2_AUTO_CHARACTER_IDS.has(charId)) return null;

 return {
  assetKey: charId,
  isOptIn: false,
  applyShapeAndColor: false,
  shape: '',
  color: '',
 };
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
 const raw = String(charId || '').trim().toLowerCase();
 const key = extractBotAvatarV2OptInKey(raw) || raw;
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
 const plan = (opts && opts.v2Plan) || resolveBotAvatarV2RenderPlan(peer, resolved, opts);
 const assetKey = plan ? plan.assetKey : (extractBotAvatarV2OptInKey(resolved.character) || resolved.character);
 const applyStyled = Boolean(plan && plan.applyShapeAndColor);
 const styledShape = applyStyled ? (plan.shape || 'circle') : '';
 const styledColor = applyStyled ? (plan.color || 'slate') : '';
 const px = opts && Number.isFinite(Number(opts.px)) ? Number(opts.px) : botAvatarSizeToPx(size);
 const useFull = botAvatarV2UsesFullVariant(size, opts);
 const src = getBotAvatarV2ImageUrl(assetKey, { size, px, full: useFull });
 const frameCls = [
  'bot-av-v2-frame',
  useFull ? 'bot-av-v2-frame--full' : 'bot-av-v2-frame--face',
  slimeState === 'offline' ? 'is-offline' : '',
  applyStyled ? 'bot-av-v2-frame--styled' : '',
  applyStyled ? ('bot-av-v2-shape--' + styledShape) : '',
  applyStyled ? ('bot-av-v2-color--' + styledColor) : '',
 ].filter(Boolean).join(' ');
 const frame = el('span', frameCls);
 frame.dataset.v2Char = assetKey;
 frame.dataset.v2Variant = useFull ? 'full' : 'face';
 if (applyStyled) {
  frame.dataset.v2Styled = 'true';
  frame.dataset.v2Shape = styledShape;
  frame.dataset.v2Color = styledColor;
  const colMeta = (typeof BOT_AVATAR_COLORS !== 'undefined' && Array.isArray(BOT_AVATAR_COLORS))
   ? BOT_AVATAR_COLORS.find(c => c.id === styledColor)
   : null;
  if (colMeta && frame.style && typeof frame.style.setProperty === 'function') {
   frame.style.setProperty('--v2-rim-dark', colMeta.darkRing);
   frame.style.setProperty('--v2-rim-light', colMeta.lightRing);
   frame.style.setProperty('--v2-tint-dark', colMeta.darkBg);
   frame.style.setProperty('--v2-tint-light', colMeta.lightBg);
  }
 }

 const clip = el('span', 'bot-av-v2-clip');
 const img = document.createElement('img');
 img.src = src;
 img.className = 'bot-av-v2-img';
 img.alt = (peer && (peer.alias || peer.display_name || peer.id)) ? String(peer.alias || peer.display_name || peer.id) : assetKey;
 img.decoding = 'async';
 img.referrerPolicy = 'no-referrer';
 img.addEventListener('error', () => {
  if (!frame.isConnected) return;
  const fallbackWrap = el('span', 'bot-av-inner');
  if (typeof createBotSlimeSvg === 'function') {
   const fallbackResolved = Object.assign({}, resolved, { character: assetKey });
   fallbackWrap.append(createBotSlimeSvg(fallbackResolved, { state: slimeState, seed }));
  }
  frame.replaceWith(fallbackWrap);
 });
 clip.append(img);
 frame.append(clip);

 // For hex/badge opt-in shapes, draw a crisp vector rim along the exact canonical silhouette path
 if (applyStyled && (styledShape === 'hex' || styledShape === 'badge') && typeof svg === 'function' && typeof getSlimeBodyShape === 'function') {
  const shapeSpec = getSlimeBodyShape(styledShape);
  if (shapeSpec && shapeSpec.d) {
   const rimSvg = svg('svg', {
    class: 'bot-av-v2-rim-svg',
    viewBox: '0 0 100 100',
    'aria-hidden': 'true',
    focusable: 'false',
   });
   rimSvg.append(svg('path', {
    d: shapeSpec.d,
    fill: 'none',
    stroke: 'currentColor',
    'stroke-width': '3.4',
    'stroke-linejoin': 'round',
   }));
   frame.append(rimSvg);
  }
 }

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
