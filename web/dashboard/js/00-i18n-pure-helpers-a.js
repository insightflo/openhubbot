const $ = id => document.getElementById(id);
const NS = 'http://www.w3.org/2000/svg';
let lang = document.documentElement.lang === 'en' ? 'en' : 'ko';
try {
 const storedLang = localStorage.getItem('peers_bridge.lang');
 if (storedLang === 'ko' || storedLang === 'en') lang = storedLang;
} catch {}
document.documentElement.lang = lang;
const t = (ko, en) => lang === 'en' ? en : ko;
const I18N = Object.freeze({
 'schedule.defer.rearm': {
  ko: '깨우기 이력을 지우고 재무장',
  en: 'Clear wake history and re-arm',
 },
 'chat.history.footer': {
  ko: '전체 대화기록 (읽기 전용) · 새 지시는 허브봇이나 그룹, 개별 봇 방에서 보내세요.',
  en: 'All History (read-only) · Send new commands from HubBot, a group, or a 1:1 bot chat.',
 },
 'chat.history.open_hubbot': {
  ko: '허브봇 대화 열기',
  en: 'Open HubBot Chat',
 },
 'onboarding.dialog.title': {
  ko: 'OpenHubBot 빠른 시작',
  en: 'OpenHubBot Quick Start',
 },
 'onboarding.dialog.subtitle': {
  ko: '처음 설치하셨나요? 3단계로 첫 번째 봇을 연결하고 바로 대화를 시작해 보세요.',
  en: 'Just installed? Connect your first bot in 3 quick steps and start chatting.',
 },
 'onboarding.step1.tab': {
  ko: '1 · 허브 & 내 프로필',
  en: '1 · Hub & Profile',
 },
 'onboarding.step2.tab': {
  ko: '2 · 첫 봇 선택',
  en: '2 · Pick First Bot',
 },
 'onboarding.step3.tab': {
  ko: '3 · 연결 & 감지',
  en: '3 · Connect & Detect',
 },
 'onboarding.gs.title': {
  ko: '시작하기',
  en: 'Get started',
 },
 'onboarding.gs.quick_title': {
  ko: '어떤 봇을 연결할까요?',
  en: 'Describe the bot or job',
 },
 'onboarding.token.description': {
  ko: '허브 토큰을 입력해 연결을 테스트하거나, 로컬 무인증 허브 연결을 확인할 수 있습니다.',
  en: 'Enter the hub token to test the connection, or verify an unauthenticated local hub.',
 },
 'onboarding.token.reveal': {
  ko: '토큰 표시',
  en: 'Show token',
 },
 'onboarding.token.hide': {
  ko: '토큰 숨기기',
  en: 'Hide token',
 },
 'onboarding.token.switch_hub': {
  ko: '허브 전환',
  en: 'Switch Hub',
 },
 'onboarding.install.token_warn': {
  ko: '토큰 포함됨 — 공유 주의',
  en: 'Token included — keep private',
 },
 'onboarding.checklist.all_done': {
  ko: '모든 단계 완료! 이제 봇과 바로 협업할 수 있습니다.',
  en: 'All steps complete! Your workspace is ready.',
 },
 'onboarding.empty.setup_guide': {
  ko: '설정 가이드 열기',
  en: 'Open Setup Guide',
 },
});
// Untrusted strings enter text nodes or form values only, never markup or selectors.
const text = value => value == null ? '' : String(value);
let pointerSelectingText = false;
const deferredSelectionRenders = new Set();
function setTextIfChanged(node, next) {
 const str = text(next);
 if (node && node.textContent !== str) node.textContent = str;
}
function hasSelectionInside(container) {
 if (!container) return false;
 if (pointerSelectingText) return true;
 if (typeof isApprovalFormFocused === 'function' && isApprovalFormFocused(container)) return true;
 const sel = window.getSelection && window.getSelection();
 if (!sel || sel.isCollapsed || !sel.rangeCount) return false;
 const anchor = sel.anchorNode, focus = sel.focusNode;
 return (anchor && container.contains(anchor)) || (focus && container.contains(focus));
}
function flushDeferredSelectionRenders() {
 if (pointerSelectingText || !deferredSelectionRenders.size) return;
 const sel = window.getSelection && window.getSelection();
 if (sel && !sel.isCollapsed) return;
 const jobs = [...deferredSelectionRenders];
 deferredSelectionRenders.clear();
 for (const job of jobs) {
  if (job === 'messenger') renderMessengerIfOpen();
  else if (job === 'pair') refreshOpenPairPopover();
  else if (job === 'flow') renderFlow();
  else if (job === 'history') renderSelectedMessages();
 }
}
document.addEventListener('pointerdown', e => {
 if (e.target && e.target.closest && e.target.closest('pre,code,.kt-bubble,.ktm-log,.popover-body,#flowList,#peerMsgList,.install,.svc-cmd-box')) pointerSelectingText = true;
}, true);
document.addEventListener('pointerup', () => { if (pointerSelectingText) { pointerSelectingText = false; flushDeferredSelectionRenders(); } }, true);
document.addEventListener('pointercancel', () => { if (pointerSelectingText) { pointerSelectingText = false; flushDeferredSelectionRenders(); } }, true);
document.addEventListener('selectionchange', () => {
 if (!pointerSelectingText && deferredSelectionRenders.size) {
  const sel = window.getSelection && window.getSelection();
  if (!sel || sel.isCollapsed) flushDeferredSelectionRenders();
 }
});
const num = value => Number.isFinite(Number(value)) ? Math.max(0, Number(value)) : 0;
function el(tag, className, content) { const node = document.createElement(tag); if (className) node.className = className; if (content != null) node.textContent = text(content); return node; }
function svg(tag, attrs = {}, content) { const node = document.createElementNS(NS, tag); for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, text(value)); if (content != null) node.textContent = text(content); return node; }
const KUB_SVG_NS = 'http://www.w3.org/2000/svg';
const KUB_ICONS = {
 chat: { anim: 'kub-ico-spark', els: [['path', { d: 'M21 12a8.5 8.5 0 0 1-12.5 7.5L4 21l1.4-4.2A8.5 8.5 0 1 1 21 12z', duo: 1 }], ['path', { d: 'M9 11.5h6M9 14.5h3.8' }]] },
 inbox: { anim: 'kub-ico-spark', els: [['path', { d: 'M4 5.5h16v10l-3 4H7l-3-4v-10z', duo: 1 }], ['path', { d: 'M4 12.5h4l1.5 2h5l1.5-2h4' }], ['path', { d: 'M8 8.5h8' }]] },
 board: { anim: 'ktm-ico-check', els: [['rect', { x: 3.5, y: 4, width: 17, height: 16, rx: 2.5, duo: 1 }], ['path', { d: 'M9 4v16M15 4v16M6.2 8.5h.1M12 8.5h.1M17.8 8.5h.1' }]] },
 plus: { anim: 'kub-ico-plus', els: [['circle', { cx: 12, cy: 12, r: 8.5, duo: 1 }], ['path', { d: 'M12 8v8M8 12h8' }]] },
 search: { anim: 'ktm-ico-search', els: [['circle', { cx: 11, cy: 11, r: 6.5, duo: 1 }], ['path', { d: 'm20 20-4.2-4.2' }]] },
 more: { anim: 'kub-ico-spark', els: [['rect', { x: 3, y: 8.5, width: 18, height: 7, rx: 3.5, duo: 1 }], ['circle', { cx: 8, cy: 12, r: 1, fill: 'currentColor', stroke: 'none' }], ['circle', { cx: 12, cy: 12, r: 1, fill: 'currentColor', stroke: 'none' }], ['circle', { cx: 16, cy: 12, r: 1, fill: 'currentColor', stroke: 'none' }]] },
 menu: { anim: 'kub-ico-sliders', els: [['rect', { x: 3.5, y: 5, width: 17, height: 14, rx: 3, duo: 1 }], ['path', { d: 'M7.5 9.5h9M7.5 12h9M7.5 14.5h6' }]] },
 sun: { anim: 'kub-ico-sun', els: [['circle', { cx: 12, cy: 12, r: 4, duo: 1 }], ['path', { d: 'M12 2.5v2M12 19.5v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2.5 12h2M19.5 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4' }]] },
 bolt: { anim: 'kub-ico-bolt', els: [['polygon', { points: '13 2.5 4.5 13.5 11.5 13.5 10.5 21.5 19.5 10.5 12.5 10.5 13 2.5', duo: 1 }]] },
 doc: { anim: 'ktm-ico-check', els: [['path', { d: 'M6 3.5h8l4 4v13a1.5 1.5 0 0 1-1.5 1.5h-10A1.5 1.5 0 0 1 5 20.5V5A1.5 1.5 0 0 1 6.5 3.5z', duo: 1 }], ['path', { d: 'M14 3.5v4h4M8.5 12h7M8.5 15.5h5' }]] },
 rocket: { anim: 'kub-ico-rocket', els: [['path', { d: 'M14.5 4.5c2.8-1 5-1 5-1s0 2.2-1 5c-1.1 3-3.5 5.4-6.5 6.5l-3-3c1.1-3 3.5-5.4 6.5-6.5z', duo: 1 }], ['path', { d: 'M9 12 5.5 13 4 16l3-.5M12 15l-1 3.5-3 1.5.5-3M14.5 9.5h.01' }]] },
 compass: { anim: 'kub-ico-compass', els: [['circle', { cx: 12, cy: 12, r: 8.5, duo: 1 }], ['polygon', { points: '15.5 8.5 13.4 13.4 8.5 15.5 10.6 10.6 15.5 8.5' }]] },
 zen: { anim: 'kub-ico-spark', els: [['circle', { cx: 12, cy: 12, r: 7.5, duo: 1 }], ['path', { d: 'M12 4.5v3M12 16.5v3M4.5 12h3M16.5 12h3' }], ['circle', { cx: 12, cy: 12, r: 2 }]] },
 moon: { anim: 'kub-ico-compass', els: [['path', { d: 'M20.2 13.4A8.2 8.2 0 1 1 10.6 3.8a6.4 6.4 0 0 0 9.6 9.6z', duo: 1 }]] },
 bell: { anim: 'ktm-ico-bell', els: [['path', { d: 'M18 9a6 6 0 1 0-12 0c0 5-2 6.8-2 6.8h16S18 14 18 9z', duo: 1 }], ['path', { d: 'M10 19a2 2 0 0 0 4 0' }]] },
 'bell-off': { anim: 'ktm-ico-bell', els: [['path', { d: 'M10.5 3.3A6 6 0 0 1 18 9c0 2.1.4 3.7.9 4.8M6.3 6.3A6 6 0 0 0 6 9c0 5-2 6.8-2 6.8h11.5', duo: 1 }], ['path', { d: 'M10 19a2 2 0 0 0 4 0M3 3l18 18' }]] },
 phone: { anim: 'ktm-ico-phone', els: [['path', { d: 'M6.5 4h3l1.4 3.6-1.8 1.5a11.5 11.5 0 0 0 5.8 5.8l1.5-1.8L20 14.5v3a2 2 0 0 1-2.2 2A15.8 15.8 0 0 1 4.5 6.2 2 2 0 0 1 6.5 4z', duo: 1 }]] },
 'mobile-install': { anim: 'kub-ico-down', els: [['rect', { x: 6.5, y: 3, width: 11, height: 18, rx: 2.2, duo: 1 }], ['path', { d: 'M12 8v6M9.5 11.8 12 14.3l2.5-2.5M11 17.8h2' }]] },
 'update-arrow': { anim: 'kub-ico-up', els: [['circle', { cx: 12, cy: 12, r: 8.5, duo: 1 }], ['path', { d: 'M12 16V8.5M8.8 11.5 12 8.2l3.2 3.3' }]] },
 globe: { anim: 'kub-ico-compass', els: [['circle', { cx: 12, cy: 12, r: 8.5, duo: 1 }], ['path', { d: 'M3.8 12h16.4M12 3.5a12.5 12.5 0 0 1 0 17M12 3.5a12.5 12.5 0 0 0 0 17' }]] },
 bubbles: { anim: 'kub-ico-spark', els: [['circle', { cx: 9.5, cy: 13.5, r: 5, duo: 1 }], ['circle', { cx: 16.5, cy: 7.5, r: 3, duo: 1 }], ['circle', { cx: 16.5, cy: 16.5, r: 2 }]] },
 save: { anim: 'kub-ico-down', els: [['path', { d: 'M5 4h11l3 3v12.5a1.5 1.5 0 0 1-1.5 1.5h-12A1.5 1.5 0 0 1 4 19.5V5.5A1.5 1.5 0 0 1 5.5 4z', duo: 1 }], ['path', { d: 'M8 4v5h7V4M8 20v-6h8v6' }]] },
 download: { anim: 'kub-ico-down', els: [['path', { d: 'M4.5 15.5v3A1.5 1.5 0 0 0 6 20h12a1.5 1.5 0 0 0 1.5-1.5v-3', duo: 1 }], ['path', { d: 'M12 4.5v10.5M8.5 11.5 12 15l3.5-3.5' }]] },
 chart: { anim: 'kub-ico-up', els: [['rect', { x: 4, y: 12, width: 3.5, height: 8, rx: 1, duo: 1 }], ['rect', { x: 10.25, y: 8, width: 3.5, height: 12, rx: 1, duo: 1 }], ['rect', { x: 16.5, y: 4.5, width: 3.5, height: 15.5, rx: 1, duo: 1 }]] },
 panel: { anim: 'ktm-ico-pane', els: [['rect', { x: 3.5, y: 4.5, width: 17, height: 15, rx: 2.5, duo: 1 }], ['path', { d: 'M14.5 4.5v15' }]] },
 pause: { anim: 'kub-ico-spark', els: [['rect', { x: 6, y: 5, width: 4, height: 14, rx: 1.2, duo: 1 }], ['rect', { x: 14, y: 5, width: 4, height: 14, rx: 1.2, duo: 1 }]] },
 play: { anim: 'kub-ico-spark', els: [['polygon', { points: '7 5 19 12 7 19 7 5', duo: 1 }]] },
 stop: { anim: 'kub-ico-spark', els: [['rect', { x: 6, y: 6, width: 12, height: 12, rx: 2.2, duo: 1 }]] },
 key: { anim: 'kub-ico-key', els: [['circle', { cx: 8.5, cy: 12, r: 4, duo: 1 }], ['path', { d: 'M12.5 12H20M17.5 12v3M15 12v2.2' }]] },
 filter: { anim: 'kub-ico-sliders', els: [['polygon', { points: '4 5 20 5 14 12.5 14 18.5 10 16.8 10 12.5 4 5', duo: 1 }]] },
 export: { anim: 'kub-ico-down', els: [['rect', { x: 4, y: 14, width: 16, height: 6, rx: 2, duo: 1 }], ['path', { d: 'M12 4v10M8.5 10.5 12 14l3.5-3.5' }]] },
 trash: { anim: 'ktm-ico-lid', els: [['path', { d: 'M5.5 7h13l-1 12.5a1.5 1.5 0 0 1-1.5 1.5H8a1.5 1.5 0 0 1-1.5-1.5L5.5 7z', duo: 1 }], ['path', { d: 'M4 7h16M9.5 4h5M10 11v6M14 11v6' }]] },
 palette: { anim: 'kub-ico-compass', els: [['path', { d: 'M12 3.5a8.5 8.5 0 1 0 0 17h1.4a2.2 2.2 0 0 0 1.6-3.7 1.8 1.8 0 0 1 1.3-3h1.2A3 3 0 0 0 20.5 10.8 8.5 8.5 0 0 0 12 3.5z', duo: 1 }], ['circle', { cx: 8.5, cy: 10.5, r: 1 }], ['circle', { cx: 12, cy: 8, r: 1 }], ['circle', { cx: 15.5, cy: 10, r: 1 }]] },
 plug: { anim: 'kub-ico-bolt', els: [['path', { d: 'M9 3.5v4.5M15 3.5v4.5M7 8h10v3.5a5 5 0 0 1-10 0V8z', duo: 1 }], ['path', { d: 'M12 16.5V21' }]] },
 mic: { anim: 'ktm-ico-mic', els: [['rect', { x: 9, y: 3.5, width: 6, height: 10, rx: 3, duo: 1 }], ['path', { d: 'M6 10.5a6 6 0 0 0 12 0M12 16.5v4M9 20.5h6' }]] },
 calendar: { anim: 'kub-ico-sliders', els: [['rect', { x: 4, y: 5.5, width: 16, height: 14.5, rx: 2.5, duo: 1 }], ['path', { d: 'M8 3.5v3M16 3.5v3M4 10h16M8.5 14h3M13.5 14h2' }]] },
 list: { anim: 'kub-ico-sliders', els: [['rect', { x: 4, y: 5, width: 16, height: 14, rx: 2.2, duo: 1 }], ['path', { d: 'M9 9.5h8M9 12h8M9 14.5h8M6.8 9.5h.1M6.8 12h.1M6.8 14.5h.1' }]] },
 check: { anim: 'ktm-ico-check', els: [['circle', { cx: 12, cy: 12, r: 8.5, duo: 1 }], ['path', { d: 'm8.5 12.3 2.4 2.4 4.8-5' }]] },
 eye: { anim: 'kub-ico-spark', els: [['path', { d: 'M2.5 12s3.5-6 9.5-6 9.5 6 9.5 6-3.5 6-9.5 6-9.5-6-9.5-6z', duo: 1 }], ['circle', { cx: 12, cy: 12, r: 2.6 }]] },
 flame: { anim: 'kub-ico-bolt', els: [['path', { d: 'M12.5 3.5c.8 2.8-1 4.6-2 5.8-1.4 1.6-2.5 3-2.5 5.2a4.5 4.5 0 0 0 9 0c0-3-1.8-5.3-3.2-6.8-.2 1.2-.8 2-1.7 2.4.7-2.2 1.2-4.2.4-6.6z', duo: 1 }]] },
 clock: { anim: 'kub-ico-compass', els: [['circle', { cx: 12, cy: 12, r: 8.5, duo: 1 }], ['path', { d: 'M12 7.5v4.8l3.2 1.9' }]] },
 chevron: { anim: 'kub-ico-sliders', els: [['circle', { cx: 12, cy: 12, r: 8.5, duo: 1 }], ['path', { d: 'm10 8.5 4 3.5-4 3.5' }]] },
 refresh: { anim: 'kub-ico-refresh', els: [['circle', { cx: 12, cy: 12, r: 7.5, duo: 1, stroke: 'none' }], ['path', { d: 'M19 8.5A7.5 7.5 0 0 0 6.3 6.8L4.5 8.5M4.5 4.5v4h4M5 15.5a7.5 7.5 0 0 0 12.7 1.7l1.8-1.7M19.5 19.5v-4h-4' }]] },
 host: { anim: 'kub-ico-sliders', els: [['rect', { x: 4, y: 4.5, width: 16, height: 6, rx: 1.8, duo: 1 }], ['rect', { x: 4, y: 13.5, width: 16, height: 6, rx: 1.8, duo: 1 }], ['path', { d: 'M7.5 7.5h.1M7.5 16.5h.1M11 7.5h5.5M11 16.5h5.5' }]] },
 bot: { anim: 'kub-ico-spark', els: [['rect', { x: 4.5, y: 7.5, width: 15, height: 11.5, rx: 3, duo: 1 }], ['path', { d: 'M12 4v3.5M9.5 12.5v1.2M14.5 12.5v1.2M9.5 16h5' }]] },
 cloud: { anim: 'kub-ico-spark', els: [['path', { d: 'M7 18h10a4 4 0 0 0 .8-7.9A5.5 5.5 0 0 0 7.2 8.5 3.8 3.8 0 0 0 7 18z', duo: 1 }]] },
 laptop: { anim: 'kub-ico-sliders', els: [['rect', { x: 4.5, y: 5, width: 15, height: 10.5, rx: 1.8, duo: 1 }], ['path', { d: 'M2.5 18.5h19' }]] },
 shield: { anim: 'kub-ico-spark', els: [['path', { d: 'M12 3.5 5 6.5v5.3c0 4.5 3 7.6 7 8.7 4-1.1 7-4.2 7-8.7V6.5l-7-3z', duo: 1 }], ['path', { d: 'm9.5 12 1.8 1.8 3.5-3.6' }]] },
 keyboard: { anim: 'kub-ico-sliders', els: [['rect', { x: 3, y: 6, width: 18, height: 12, rx: 2.5, duo: 1 }], ['path', { d: 'M7 10h.1M10.5 10h.1M14 10h.1M17.2 10h.1M8.5 14h7' }]] },
 pin: { anim: 'kub-ico-rocket', els: [['path', { d: 'M9 4.5h6l-1 5 2.5 2.5v1.5H7.5V12L10 9.5l-1-5z', duo: 1 }], ['path', { d: 'M12 13.5V20' }]] },
 users: { anim: 'kub-ico-spark', els: [['circle', { cx: 9, cy: 9, r: 3, duo: 1 }], ['circle', { cx: 16, cy: 10, r: 2.4, duo: 1 }], ['path', { d: 'M4 18.5a5 5 0 0 1 10 0M14.2 18.5a4 4 0 0 1 5.8-2.2' }]] },
 network: { anim: 'kub-ico-compass', els: [['circle', { cx: 12, cy: 12, r: 2.6, duo: 1 }], ['circle', { cx: 5.5, cy: 6.5, r: 2, duo: 1 }], ['circle', { cx: 18.5, cy: 6.5, r: 2, duo: 1 }], ['circle', { cx: 12, cy: 19, r: 2, duo: 1 }], ['path', { d: 'M7.2 7.8 10 10.2M16.8 7.8 14 10.2M12 14.6V17' }]] },
 command: { anim: 'kub-ico-spark', els: [['rect', { x: 9, y: 9, width: 6, height: 6, rx: 1, duo: 1 }], ['path', { d: 'M9 9V6.5a2 2 0 1 0-2 2H9zm6 0V6.5a2 2 0 1 1 2 2H15zm-6 6v2.5a2 2 0 1 1-2-2H9zm6 0v2.5a2 2 0 1 0 2-2H15z' }]] },
 swap: { anim: 'kub-ico-sliders', els: [['circle', { cx: 12, cy: 12, r: 8.5, duo: 1, stroke: 'none' }], ['path', { d: 'M7 9h10M14 6l3 3-3 3M17 15H7M10 12l-3 3 3 3' }]] },
 code: { anim: 'ktm-ico-prompt', els: [['rect', { x: 3.5, y: 5, width: 17, height: 14, rx: 2.5, duo: 1 }], ['path', { d: 'm9.5 9.5-2.5 2.5 2.5 2.5M14.5 9.5 17 12l-2.5 2.5' }]] },
 json: { anim: 'ktm-ico-braces', els: [['rect', { x: 4, y: 4.5, width: 16, height: 15, rx: 2.5, duo: 1 }], ['path', { d: 'M9.5 8.5c-1 0-1.5.5-1.5 1.5v1c0 .6-.4 1-1 1 .6 0 1 .4 1 1v1c0 1 .5 1.5 1.5 1.5M14.5 8.5c1 0 1.5.5 1.5 1.5v1c0 .6.4 1 1 1-.6 0-1 .4-1 1v1c0 1-.5 1.5-1.5 1.5' }]] },
 'arrow-left': { anim: 'kub-ico-sliders', els: [['circle', { cx: 12, cy: 12, r: 8.5, duo: 1, stroke: 'none' }], ['path', { d: 'M16.5 12h-9M11 8.5 7.5 12l3.5 3.5' }]] },
 reply: { anim: 'kub-ico-sliders', els: [['path', { d: 'M9 8 4.5 12 9 16', duo: 1 }], ['path', { d: 'M5 12h9.5a5 5 0 0 1 5 5v1.5' }]] },
 'wifi-off': { anim: 'kub-ico-spark', els: [['circle', { cx: 12, cy: 18, r: 1.5, duo: 1 }], ['path', { d: 'M4 4l16 16M5.2 9.5A10.8 10.8 0 0 1 12 7.2c2 0 3.9.5 5.5 1.5M8.4 13a6.2 6.2 0 0 1 6.7-.4' }]] },
 star: { anim: 'ktm-ico-star', els: [['polygon', { points: '12 3.5 14.6 8.8 20.5 9.6 16.2 13.7 17.2 19.5 12 16.7 6.8 19.5 7.8 13.7 3.5 9.6 9.4 8.8 12 3.5', duo: 1 }]] },
 broadcast: { anim: 'ktm-ico-wave', els: [['circle', { cx: 12, cy: 12, r: 2.5, duo: 1 }], ['path', { d: 'M8.2 8.2a5.4 5.4 0 0 0 0 7.6M15.8 8.2a5.4 5.4 0 0 1 0 7.6M5.3 5.3a9.5 9.5 0 0 0 0 13.4M18.7 5.3a9.5 9.5 0 0 1 0 13.4' }]] },
 copy: { anim: 'ktm-ico-check', els: [['rect', { x: 8.5, y: 8.5, width: 11, height: 12, rx: 2, duo: 1 }], ['path', { d: 'M6 15.5H5.5A1.5 1.5 0 0 1 4 14V5.5A1.5 1.5 0 0 1 5.5 4H14a1.5 1.5 0 0 1 1.5 1.5V6' }]] },
 tag: { anim: 'kub-ico-spark', els: [['path', { d: 'M4 11.2V5.5A1.5 1.5 0 0 1 5.5 4h5.7l8.3 8.3a1.6 1.6 0 0 1 0 2.3l-4.9 4.9a1.6 1.6 0 0 1-2.3 0L4 11.2z', duo: 1 }], ['circle', { cx: 8.5, cy: 8.5, r: 1.2, fill: 'currentColor', stroke: 'none' }]] },
 smartphone: { anim: 'kub-ico-sliders', els: [['rect', { x: 6.5, y: 3, width: 11, height: 18, rx: 2.2, duo: 1 }], ['path', { d: 'M10.5 17.5h3' }]] },
 link: { anim: 'kub-ico-sliders', els: [['rect', { x: 3.5, y: 8, width: 17, height: 8, rx: 4, duo: 1, stroke: 'none' }], ['path', { d: 'M10 13.5a3.5 3.5 0 0 0 5 0l2.8-2.8a3.5 3.5 0 0 0-5-5L11.3 7.2M14 10.5a3.5 3.5 0 0 0-5 0l-2.8 2.8a3.5 3.5 0 0 0 5 5l1.5-1.5' }]] },
 qr: { anim: 'kub-ico-spark', els: [['rect', { x: 4, y: 4, width: 6, height: 6, rx: 1, duo: 1 }], ['rect', { x: 14, y: 4, width: 6, height: 6, rx: 1, duo: 1 }], ['rect', { x: 4, y: 14, width: 6, height: 6, rx: 1, duo: 1 }], ['path', { d: 'M14 14h2.5v2.5M19.5 14v.1M14 19.5h2.5M19.5 17.5v2' }]] },
 speaker: { anim: 'ktm-ico-wave', els: [['path', { d: 'M11 5.5 6.5 9.2H3.5v5.6h3L11 18.5v-13z', duo: 1 }], ['path', { d: 'M15.2 9a4.5 4.5 0 0 1 0 6M18 6.5a8 8 0 0 1 0 11' }]] },
 'mic-off': { anim: 'ktm-ico-mic', els: [['rect', { x: 9, y: 3.5, width: 6, height: 10, rx: 3, duo: 1 }], ['path', { d: 'M6 10.5a6 6 0 0 0 10.3 4.2M12 16.5v4M9 20.5h6M3.5 3.5l17 17' }]] },
 hand: { anim: 'kub-ico-spark', els: [['path', { d: 'M8 13V6.5a1.3 1.3 0 0 1 2.6 0V11M10.6 10.5V5.2a1.3 1.3 0 0 1 2.6 0V11M13.2 10.5V6.2a1.3 1.3 0 0 1 2.6 0v5.3M15.8 11.5V8.5a1.3 1.3 0 0 1 2.6 0V14a6 6 0 0 1-6 6h-1.2a5.5 5.5 0 0 1-4.8-2.9L4.8 14a1.3 1.3 0 0 1 2.1-1.5L8 13z', duo: 1 }]] },
 share: { anim: 'kub-ico-up', els: [['rect', { x: 4, y: 12, width: 16, height: 8, rx: 2, duo: 1 }], ['path', { d: 'M12 14V4.5M8.5 8 12 4.5 15.5 8' }]] },
 edit: { anim: 'kub-ico-sliders', els: [['path', { d: 'M16.5 4.5a2.1 2.1 0 0 1 3 3L9 18l-4.5 1.2L5.7 14.7 16.5 4.5z', duo: 1 }], ['path', { d: 'm14.2 6.8 3 3' }]] },
 target: { anim: 'kub-ico-compass', els: [['circle', { cx: 12, cy: 12, r: 8.5, duo: 1 }], ['circle', { cx: 12, cy: 12, r: 4.5 }], ['circle', { cx: 12, cy: 12, r: 1.3, fill: 'currentColor', stroke: 'none' }]] },
 spark: { anim: 'kub-ico-spark', els: [['path', { d: 'M12 3.5 14 9.5 20 11.5 14 13.5 12 19.5 10 13.5 4 11.5 10 9.5 12 3.5z', duo: 1 }], ['path', { d: 'M18.5 4.5v2.5M17.25 5.75h2.5' }]] },
 paperclip: { anim: 'ktm-ico-clip', els: [['path', { d: 'M20 11.2 11.5 19.7a5.2 5.2 0 0 1-7.4-7.4l8.5-8.5a3.5 3.5 0 1 1 5 5l-8.5 8.5a1.8 1.8 0 0 1-2.5-2.5l7.8-7.8', duo: 1 }]] },
 gear: { anim: 'ktm-ico-gear', els: [['path', { d: 'M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z', duo: 1 }], ['circle', { cx: 12, cy: 12, r: 3 }]] },
 dice: { anim: 'kub-ico-compass', els: [['rect', { x: 4, y: 4, width: 16, height: 16, rx: 3, duo: 1 }], ['circle', { cx: 8.5, cy: 8.5, r: 1, fill: 'currentColor', stroke: 'none' }], ['circle', { cx: 15.5, cy: 8.5, r: 1, fill: 'currentColor', stroke: 'none' }], ['circle', { cx: 12, cy: 12, r: 1, fill: 'currentColor', stroke: 'none' }], ['circle', { cx: 8.5, cy: 15.5, r: 1, fill: 'currentColor', stroke: 'none' }], ['circle', { cx: 15.5, cy: 15.5, r: 1, fill: 'currentColor', stroke: 'none' }]] },
 book: { anim: 'kub-ico-sliders', els: [['path', { d: 'M4 5.5A2.5 2.5 0 0 1 6.5 3H12v16.5H6.5A2.5 2.5 0 0 0 4 21V5.5zM20 5.5A2.5 2.5 0 0 0 17.5 3H12v16.5h5.5A2.5 2.5 0 0 1 20 21V5.5z', duo: 1 }]] },
 mail: { anim: 'ktm-ico-plane', els: [['rect', { x: 3.5, y: 5.5, width: 17, height: 13, rx: 2.2, duo: 1 }], ['path', { d: 'm4.5 7 7.5 5.5L19.5 7' }]] },
 feather: { anim: 'kub-ico-rocket', els: [['path', { d: 'M19.5 4.5c-4.5.3-9 2.8-12 6.8L4.5 19.5l8.2-3c4-3 6.5-7.5 6.8-12z', duo: 1 }], ['path', { d: 'M4.5 19.5 15 9M11.5 12.5H16' }]] },
 'id-card': { anim: 'kub-ico-sliders', els: [['rect', { x: 3.5, y: 5.5, width: 17, height: 13, rx: 2.2, duo: 1 }], ['circle', { cx: 8.8, cy: 11, r: 1.7 }], ['path', { d: 'M6.4 15.5a2.8 2.8 0 0 1 4.8 0M14 10h4M14 13.5h3' }]] },
 user: { anim: 'kub-ico-spark', els: [['circle', { cx: 12, cy: 8.5, r: 3.5, duo: 1 }], ['path', { d: 'M5 19.5a7 7 0 0 1 14 0' }]] },
 alert: { anim: 'kub-ico-bolt', els: [['path', { d: 'M10.6 4.4a1.6 1.6 0 0 1 2.8 0l7.4 13.1a1.6 1.6 0 0 1-1.4 2.4H4.6a1.6 1.6 0 0 1-1.4-2.4l7.4-13.1z', duo: 1 }], ['path', { d: 'M12 9.5v4.2M12 16.5h.01' }]] },
};
const KUB_ICON_ALIASES = {
 today: 'sun', activity: 'bolt', report: 'doc', onboarding: 'compass', backup: 'save',
 restore: 'download', metrics: 'chart', inspector: 'panel', token: 'key', timeline: 'calendar',
 history: 'clock', server: 'host', lock: 'shield', kanban: 'board', csv: 'chart',
};
function createKubaiIcon(name, opts = {}) {
 const key = KUB_ICON_ALIASES[name] || name;
 const def = KUB_ICONS[key] || KUB_ICONS.spark || KUB_ICONS.bolt;
 const o = typeof opts === 'string' ? { animClass: opts } : (opts || {});
 const svgEl = document.createElementNS(KUB_SVG_NS, 'svg');
 const sizeCls = o.size === 'sm' ? ' kub-ico--sm' : (o.size === 'lg' ? ' kub-ico--lg' : '');
 const extraCls = o.className ? (' ' + o.className) : '';
 svgEl.setAttribute('class', 'ktm-ico kub-ico' + sizeCls + extraCls);
 svgEl.setAttribute('viewBox', '0 0 24 24');
 svgEl.setAttribute('fill', 'none');
 svgEl.setAttribute('stroke', 'currentColor');
 svgEl.setAttribute('stroke-width', '1.75');
 svgEl.setAttribute('stroke-linecap', 'round');
 svgEl.setAttribute('stroke-linejoin', 'round');
 svgEl.setAttribute('aria-hidden', 'true');
 svgEl.setAttribute('focusable', 'false');
 const animCls = o.animClass || def.anim || '';
 const container = animCls ? document.createElementNS(KUB_SVG_NS, 'g') : svgEl;
 if (animCls) {
  container.setAttribute('class', animCls);
  svgEl.appendChild(container);
 }
 for (const [tag, attrs] of def.els) {
  const node = document.createElementNS(KUB_SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
   if (k === 'duo') {
    node.setAttribute('class', 'ktm-ico-duo');
    node.setAttribute('fill', 'currentColor');
    node.setAttribute('fill-opacity', '0.14');
   } else {
    node.setAttribute(k, String(v));
   }
  }
  container.appendChild(node);
 }
 return svgEl;
}
function hydrateKubaiIconSlots(root = document) {
 if (!root || typeof root.querySelectorAll !== 'function') return;
 for (const slot of root.querySelectorAll('[data-kub-ico]')) {
  const name = slot.getAttribute('data-kub-ico');
  if (!name) continue;
  const size = slot.getAttribute('data-kub-size') || '';
  slot.replaceChildren(createKubaiIcon(name, { size }));
 }
}
function setKubSlotIcon(host, name, size = '') {
 if (!host || typeof host.querySelector !== 'function') return;
 const slot = host.querySelector('.kub-ico-slot');
 if (!slot) return;
 slot.setAttribute('data-kub-ico', name);
 slot.replaceChildren(createKubaiIcon(name, { size: size || slot.getAttribute('data-kub-size') || '' }));
}
function setKubBtnLabel(elOrId, labelText) {
 const node = typeof elOrId === 'string' ? $(elOrId) : elOrId;
 if (!node) return;
 const lbl = typeof node.querySelector === 'function' ? node.querySelector('.kub-lbl') : null;
 if (lbl) lbl.textContent = labelText;
 else node.textContent = labelText;
}
function status(id, message, kind = 'error') {
 const node = $(id);
 if (!node) return;
 const msg = text(message);
 const hasMsg = Boolean(msg.trim());
 node.textContent = msg;
 node.hidden = !hasMsg;
 node.classList.toggle('error', kind === 'error' || kind === 'bad');
 node.classList.toggle('success', kind === 'success' || kind === 'ok');
 if (id === 'ktmStatus') {
  const row = $('ktmStatusRow');
  if (row) {
   row.hidden = !hasMsg;
   row.classList.toggle('error', hasMsg && (kind === 'error' || kind === 'bad'));
   row.classList.toggle('success', hasMsg && (kind === 'success' || kind === 'ok'));
  }
 }
}
function relative(value) { const ms = Date.parse(value); if (!Number.isFinite(ms)) return t('기록 없음', 'Never seen'); const seconds = Math.max(0, Math.floor((Date.now() - ms) / 1000)); return seconds < 60 ? t(seconds + '초 전', seconds + 's ago') : seconds < 3600 ? t(Math.floor(seconds / 60) + '분 전', Math.floor(seconds / 60) + 'm ago') : seconds < 86400 ? t(Math.floor(seconds / 3600) + '시간 전', Math.floor(seconds / 3600) + 'h ago') : t(Math.floor(seconds / 86400) + '일 전', Math.floor(seconds / 86400) + 'd ago'); }
const online = peer => peer.status === 'online';
const peerDegraded = peer => Boolean(peer && online(peer) && peer.backend_status === 'degraded');
const peerBackendError = peer => String((peer && peer.backend_error) || '').trim();
const peerSupportsReconnect = peer => Boolean(peer && (peer.kind === 'openbot-host' || peer.kind === 'openbot' || Boolean(peer.host_id) || peer.backend_status === 'degraded'));
const DELIVERY_FAIL_PREFIXES = [
 'OpenBot 전달에 실패했습니다',
 'OpenBot 대상 에이전트를 찾을 수 없습니다',
 'Failed to deliver to OpenBot',
 'OpenBot target agent not found',
];
const peerReconnectInFlight = new Set();
const roomDeliveryFailState = new Map();
function isDeliveryFailureText(rawText) {
 const s = String(rawText || '').trim();
 if (!s) return false;
 return DELIVERY_FAIL_PREFIXES.some(prefix => s.includes(prefix));
}
function recordRoomDeliveryFailure(roomId, detail = '', peerId = '') {
 const rid = String(roomId || '').trim();
 if (!rid) return;
 roomDeliveryFailState.set(rid, {
  detail: String(detail || '').trim(),
  peerId: String(peerId || '').trim(),
  at: Date.now(),
 });
}
function clearRecoveredRoomDeliveryFailures(peerList) {
 if (!Array.isArray(peerList) || !roomDeliveryFailState.size) return;
 const byId = new Map();
 for (const p of peerList) {
  if (p && typeof p.id === 'string') byId.set(p.id, p);
 }
 for (const [rid, fail] of [...roomDeliveryFailState.entries()]) {
  const pid = (fail && fail.peerId) || (rid.startsWith('direct:') ? rid.slice(7) : '');
  const peer = pid ? byId.get(pid) : null;
  if (peer && online(peer) && peer.backend_status === 'ok') {
   roomDeliveryFailState.delete(rid);
  }
 }
}
function syncReconnectActionControls() {
 if (typeof renderPeers === 'function') renderPeers();
 if (typeof selected === 'string' && selected && typeof refreshEditorLiveStatus === 'function') refreshEditorLiveStatus();
 if (typeof renderMessengerIfOpen === 'function') renderMessengerIfOpen();
}
async function triggerPeerReconnect(peerId, mode = 'probe', triggerBtn = null) {
 const pid = String(peerId || '').trim();
 if (!pid) return;
 const reqMode = mode === 'restart' ? 'restart' : 'probe';
 if (peerReconnectInFlight.has(pid)) return;
 if (reqMode === 'restart') {
  const ok = window.confirm(t(
   '브리지 프로세스를 재시작할까요? (약 3초 뒤 자동 복구됩니다)',
   'Restart the bridge process? It will recover automatically in ~3 seconds.'
  ));
  if (!ok) return;
 }
 peerReconnectInFlight.add(pid);
 if (triggerBtn) {
  triggerBtn.disabled = true;
  triggerBtn.setAttribute('aria-busy', 'true');
 }
 syncReconnectActionControls();
 try {
  const res = await api('/api/peers/' + encodeURIComponent(pid) + '/reconnect', {
   method: 'POST',
   body: JSON.stringify({ mode: reqMode }),
  });
  const via = text(res && res.delivered_via).trim();
  const baseMsg = reqMode === 'restart'
   ? t('브리지 재시작을 요청했습니다', 'Bridge restart requested')
   : t('연결 재점검을 요청했습니다', 'Connection probe requested');
  const feedback = baseMsg + (via ? ' (' + via + ')' : '');
  showToast(feedback, 'success');
  if (typeof selected === 'string' && selected === pid) status('editStatus', feedback, 'ok');
  setTimeout(() => {
   if (typeof refresh === 'function') refresh().catch(() => {});
  }, 1500);
 } catch (error) {
  const errMsg = (error && error.message) ? error.message : String(error || t('재연결 요청에 실패했습니다', 'Reconnect request failed'));
  showToast(errMsg, 'error');
  if (typeof selected === 'string' && selected === pid) status('editStatus', errMsg, 'error');
 } finally {
  peerReconnectInFlight.delete(pid);
  if (triggerBtn && (!document || typeof document.contains !== 'function' || document.contains(triggerBtn))) {
   triggerBtn.disabled = false;
   triggerBtn.setAttribute('aria-busy', 'false');
  }
  syncReconnectActionControls();
 }
}
const managed = peer => peer.managed === true || peer.managed === 1;
const delivered = message => message.delivered === true || message.delivered === 1;
const UNANSWERED_UI_THRESHOLD_MS = 2 * 60 * 1000;
function isUnansweredCleared(item, recipient) {
 if (item && item.unanswered_cleared_at) return true;
 if (recipient && recipient.unanswered_cleared_at) return true;
 if (typeof localClearedUnansweredIds !== 'undefined' && localClearedUnansweredIds && typeof localClearedUnansweredIds.has === 'function') {
  if (recipient && recipient.msg_id != null) return localClearedUnansweredIds.has(String(recipient.msg_id));
  if (item && Array.isArray(item.ids) && item.ids.length) return item.ids.every(x => localClearedUnansweredIds.has(String(x)));
  if (item && item.id != null) return localClearedUnansweredIds.has(String(item.id));
 }
 return false;
}
function elapsedMinutesSince(timestamp) {
 const stamp = Date.parse(timestamp || '');
 if (!Number.isFinite(stamp)) return 0;
 return Math.max(0, Math.floor((Date.now() - stamp) / 60000));
}
function peerUnansweredLabel(count) {
 return t('봇 답장 대기 ' + count, 'Awaiting bot ' + count);
}
function peerUnansweredBadge(peer) {
 if (!peer || isHuman(peer)) return null;
 const count = Math.floor(Number(peer.unanswered_count) || 0);
 if (count <= 0) return null;
 const badge = el('span','badge unanswered-pill',peerUnansweredLabel(count));
 const minutes = peer.oldest_unanswered_at ? elapsedMinutesSince(peer.oldest_unanswered_at) : 0;
 badge.title = t('봇이 아직 답장하지 않은 내 메시지 ' + count + '건 — 가장 오래된 요청 ' + minutes + '분 전','Bot has not replied to ' + count + ' of your message(s) — oldest ' + minutes + 'm ago');
 badge.setAttribute('aria-label', badge.textContent + '. ' + badge.title);
 return badge;
}
function messageUnansweredLabel(minutes) {
 return t('수신됨 · 봇 답장 대기 ' + minutes + '분','Delivered · Awaiting bot ' + minutes + 'm');
}
function unansweredMinutesForMsg(item, now = Date.now()) {
 if (!item || item.unanswered_cleared_at || !Array.isArray(item.recipients)) return 0;
 let minutes = 0;
 for (const recipient of item.recipients) {
  if (!recipient || !recipient.delivered || recipient.replied_at || isUnansweredCleared(item, recipient)) continue;
  const target = peers().find(p => p.id === recipient.id);
  if (!target || isHuman(target)) continue;
  const stamp = Date.parse(recipient.sent_at || item.sent_at || '');
  if (!Number.isFinite(stamp) || now - stamp < UNANSWERED_UI_THRESHOLD_MS) continue;
  minutes = Math.max(minutes, Math.floor((now - stamp) / 60000));
 }
 return minutes;
}
function messageUnansweredBadge(item) {
 if (!item || item.unanswered_cleared_at || !Array.isArray(item.recipients)) return null;
 const now = Date.now();
 const minutes = unansweredMinutesForMsg(item, now);
 if (!minutes) return null;
 const names = [];
 for (const recipient of item.recipients) {
  if (!recipient || !recipient.delivered || recipient.replied_at || isUnansweredCleared(item, recipient)) continue;
  const target = peers().find(p => p.id === recipient.id);
  if (!target || isHuman(target)) continue;
  const stamp = Date.parse(recipient.sent_at || item.sent_at || '');
  if (!Number.isFinite(stamp) || now - stamp < UNANSWERED_UI_THRESHOLD_MS) continue;
  names.push(displayName(recipient.id));
 }
 const badge = el('span','badge unanswered-pill',messageUnansweredLabel(minutes));
 badge.title = names.length
  ? t(names.join(', ') + ' — 봇이 아직 답장하지 않았습니다', names.join(', ') + ' — waiting for bot reply')
  : t('봇이 아직 답장하지 않았습니다','Waiting for bot reply');
 badge.setAttribute('aria-label', badge.textContent + '. ' + badge.title);
 return badge;
}
// Peers without `kind` are ordinary address-book entries; hosts and their agent children keep their relative order.
const isHost = peer => peer.kind === 'openbot-host';
const isAgent = peer => peer.kind === 'openbot';
const isService = peer => peer && (peer.kind === 'service' || !!peer.service_config);
const isHuman = peer => peer && text(peer.role).toLowerCase() === 'human';
// The built-in HubBot is never a broker peer: keep it out of peers()/filtered()/botPeers()
// so counters, the peer list editor, and message-target selects stay untouched.
const isHubBot = peer => Boolean(peer && (peer.id === 'hubbot' || peer.kind === 'hubbot'));
function peerOrHubBotById(id) {
 const key = text(id);
 const peer = peers().find(candidate => candidate.id === key);
 if (peer) return peer;
 if (key === 'hubbot') {
  const hb = typeof hubBotSnapshot === 'function' ? hubBotSnapshot() : null;
  return hb ? hubBotPeer(hb) : null;
 }
 return null;
}
// Assignable pool for topic-split, group-member, and task-assignee pickers:
// the built-in HubBot pinned first (when available), then `botPeers()` (which
// never contains HubBot), deduped by id. `botPeers()` itself stays untouched
// so counters, the peer list editor, and message-target selects are unaffected.
function assignableBotsWithHubBot() {
 const list = [];
 const hb = typeof hubBotSnapshot === 'function' ? hubBotSnapshot() : null;
 const hubBotVirtualPeer = hb && typeof hubBotPeer === 'function' ? hubBotPeer(hb) : null;
 if (hubBotVirtualPeer && !list.some(p => p.id === hubBotVirtualPeer.id)) list.push(hubBotVirtualPeer);
 for (const bot of botPeers()) {
  if (!list.some(p => p.id === bot.id)) list.push(bot);
 }
 return list;
}
function hermesLegacyPluginUpdateCommand() {
 const origin = text(typeof location !== 'undefined' && location.origin ? location.origin : 'http://127.0.0.1:7899');
 const rawBase = 'https://raw.githubusercontent.com/insightflo/peers-bridge/main';
 return [
  'mkdir -p ~/.hermes/plugins/claude_peers_bridge',
  'cd ~/.hermes/plugins/claude_peers_bridge',
  'curl -fsSL "' + origin + '/api/bundle/hermes_bridge.py" -o bridge.py || curl -fsSL "' + rawBase + '/bridge.py" -o bridge.py',
  'curl -fsSL "' + origin + '/api/bundle/hermes_init.py" -o __init__.py || curl -fsSL "' + rawBase + '/__init__.py" -o __init__.py',
  'curl -fsSL "' + origin + '/api/bundle/hermes_schemas.py" -o schemas.py || curl -fsSL "' + rawBase + '/schemas.py" -o schemas.py',
  'curl -fsSL "' + origin + '/api/bundle/hermes_plugin.yaml" -o plugin.yaml || curl -fsSL "' + rawBase + '/plugin.yaml" -o plugin.yaml',
  'python3 -m py_compile bridge.py && echo OK',
 ].join('\n');
}
function resolvedPeerAdapter(peer) {
 const explicitAdapter = text(peer && peer.client_adapter).trim();
 if (explicitAdapter) return explicitAdapter;
 const role = text(peer && peer.role).trim().toLowerCase();
 if (role === 'hermes') return 'peers';
 return (peer && (isHost(peer) || isAgent(peer))) ? 'openbot_bridge.py' : 'peers_client.py';
}
function adapterUpdateCommand(peer) {
 const explicitAdapter = text(peer && peer.client_adapter).trim();
 if (explicitAdapter === 'claude_peers_bridge') return hermesLegacyPluginUpdateCommand();
 const adapter = resolvedPeerAdapter(peer);
 const role = text(peer && peer.role).trim().toLowerCase();
 if (adapter === 'peers' || adapter === 'peers-go' || adapter.startsWith('peers-') || (!explicitAdapter && role === 'hermes')) return 'peers self-update';
 return adapter === 'peers_client.py'
  ? 'python3 ~/.peers-bridge/peers_client.py update'
  : ('python3 ' + adapter + ' --self-update');
}
function peerUpdateMode(peer) {
 const explicit = text(peer && peer.update_mode).trim();
 if (explicit) return explicit;
 const adapter = resolvedPeerAdapter(peer);
 if (adapter === 'claude_peers_bridge') return 'manual';
 if (peer && (isHost(peer) || isAgent(peer))) return 'remote_bridge';
 if (adapter === 'peers' || adapter === 'peers-go' || adapter.startsWith('peers-')) return 'remote_bridge';
 return adapter !== 'peers_client.py' ? 'remote_bridge' : 'bot_chat';
}
function peerRemoteUpdateStatus(peer) {
 return text(peer && peer.remote_update_status).trim().toLowerCase();
}
function peerUpdateAttention(peer) {
 const state = peerRemoteUpdateStatus(peer);
 return !!(peer && (peer.update_available || state === 'queued' || state === 'updating' || state === 'failed'));
}
function peerUpdateBadgeLabel(peer) {
 const state = peerRemoteUpdateStatus(peer);
 if (state === 'queued' || state === 'updating') return t('⏳ 업데이트 중…', '⏳ Updating…');
 if (state === 'failed') return t('⚠️ 업데이트 실패', '⚠️ Update failed');
 return t('⬆️ 업데이트', '⬆️ Update');
}
function friendlyPeerVersion(value) {
 const clean = text(value).trim();
 if (!clean || clean.toLowerCase() === 'legacy' || clean.toLowerCase() === 'unknown') return t('구버전', 'Outdated');
 return 'v' + clean;
}
function peerVersionLabel(peer) {
 const current = friendlyPeerVersion(peer && peer.client_version);
 const latest = text(displayed && displayed.server_version).trim();
 return latest
  ? t('현재 ' + current + ' → 최신 v' + latest, 'Current ' + current + ' → Latest v' + latest)
  : t('현재 ' + current, 'Current ' + current);
}
let peerUpdateState = { peerId: '', roomId: '', feedback: '', feedbackKind: '' };
function setPeerUpdateStatus(message, kind = '') {
 const node = $('peerUpdateStatus');
 if (!node) return;
 node.textContent = text(message);
 node.hidden = !message;
 node.className = 'inline-status' + (kind === 'error' ? ' error' : kind === 'success' ? ' success' : '');
}
function renderPeerUpdateDialog() {
 const dlg = $('peerUpdateDialog');
 if (!dlg) return;
 const peer = peers().find(p => p.id === peerUpdateState.peerId);
 if (!peer) { if (dlg.open) dlg.close(); return; }
 const mode = peerUpdateMode(peer), remoteState = peerRemoteUpdateStatus(peer);
 const busy = remoteState === 'queued' || remoteState === 'updating';
 const detail = text(peer.remote_update_detail).trim();
 setKubBtnLabel('peerUpdateTitle', t(peerLabel(peer) + ' 업데이트', 'Update ' + peerLabel(peer)));
 $('peerUpdateVersion').textContent = peerVersionLabel(peer);
 $('peerUpdateDetail').textContent = detail;
 $('peerUpdateDetail').hidden = !detail;
 const modeBadge = $('peerUpdateModeBadge');
 modeBadge.textContent = mode === 'remote_bridge' ? t('자동 업데이트', 'Automatic') : mode === 'bot_chat' ? t('대화방 요청', 'Chat request') : t('수동', 'Manual');
 modeBadge.className = 'badge' + (mode === 'remote_bridge' ? ' ok' : '');
 $('peerUpdateDesc').textContent = mode === 'remote_bridge'
  ? t('버튼 한 번이면 연결된 봇 프로그램이 스스로 최신 버전으로 갱신됩니다. 잠시 후 자동으로 다시 연결됩니다.', 'One click asks the connected bot program to update itself. It reconnects automatically shortly after.')
  : mode === 'bot_chat'
   ? t('봇의 대화방에 업데이트 요청을 보냅니다. 봇이 확인 후 업데이트를 진행합니다.', 'Send an update request to the bot\'s chat room. The bot checks it and starts the update.')
   : t('이 봇은 자동 업데이트를 지원하지 않습니다. 아래 고급 메뉴의 명령을 직접 실행해 주세요.', 'This bot cannot update itself automatically. Run the manual command in Advanced below.');
 const runBtn = $('peerUpdateRunBtn');
 runBtn.hidden = mode === 'manual';
 runBtn.disabled = busy;
 setKubSlotIcon(runBtn, busy ? 'clock' : (mode === 'bot_chat' ? 'chat' : 'update-arrow'), 'sm');
 setKubBtnLabel(runBtn, busy ? t('업데이트 중…', 'Updating…') : (mode === 'bot_chat' ? t('봇에게 업데이트 요청 보내기', 'Ask Bot to Update') : t('지금 자동 업데이트', 'Update Automatically')));
 $('peerUpdateAdvancedSummary').textContent = t('고급 · 수동 실행 명령 보기', 'Advanced · Manual command');
 $('peerUpdateCmdPre').textContent = adapterUpdateCommand(peer);
 $('peerUpdateCmdCopyBtn').textContent = t('복사', 'Copy');
 $('peerUpdateCloseBtn').textContent = t('닫기', 'Close');
 const openChatBtn = $('peerUpdateOpenChatBtn');
 openChatBtn.hidden = !peerUpdateState.roomId;
 setKubBtnLabel(openChatBtn, t('대화방 열기', 'Open Chat'));
 if (busy) {
  setPeerUpdateStatus(t('⏳ 업데이트가 진행 중입니다. 완료되면 자동으로 다시 연결됩니다.', '⏳ Update in progress. The bot reconnects automatically when finished.'), '');
 } else if (remoteState === 'failed') {
  setPeerUpdateStatus(detail || t('자동 업데이트에 실패했습니다. 다시 시도하거나 고급 메뉴의 수동 명령을 사용해 주세요.', 'Automatic update failed. Try again or use the manual command in Advanced.'), 'error');
 } else {
  setPeerUpdateStatus(peerUpdateState.feedback, peerUpdateState.feedbackKind);
 }
}
function openPeerUpdateDialog(peer) {
 if (!peer) return;
 peerUpdateState = { peerId: peer.id, roomId: '', feedback: '', feedbackKind: '' };
 renderPeerUpdateDialog();
 const dlg = $('peerUpdateDialog');
 if (dlg && !dlg.open) dlg.showModal();
}
function renderPeerUpdateIfOpen() {
 const dlg = $('peerUpdateDialog');
 if (dlg && dlg.open) renderPeerUpdateDialog();
}
async function triggerPeerUpdateFromDialog() {
 const peer = peers().find(p => p.id === peerUpdateState.peerId);
 if (!peer) return;
 const btn = $('peerUpdateRunBtn');
 const mode = peerUpdateMode(peer);
 btn.disabled = true;
 peerUpdateState.feedback = t('업데이트 요청을 보내는 중…', 'Sending update request…');
 peerUpdateState.feedbackKind = '';
 renderPeerUpdateDialog();
 try {
  const res = await api('/api/peers/' + encodeURIComponent(peer.id) + '/update', { method: 'POST', body: '{}' });
  if (res && res.ok === false) throw new Error(text(res.detail || res.message || res.error || t('업데이트 요청 실패', 'Update request failed')));
  if (mode === 'bot_chat') {
   peerUpdateState.roomId = text(res && res.room_id) || ('direct:' + peer.id);
   peerUpdateState.feedback = t('✅ 대화방에 업데이트 요청을 보냈습니다.', '✅ Update request sent to the chat room.');
  } else {
   peerUpdateState.feedback = text(res && res.message) || t('⏳ 업데이트 요청을 보냈습니다. 봇이 자동으로 갱신 후 재연결됩니다…', '⏳ Update request sent. The bot will update and reconnect automatically…');
  }
  peerUpdateState.feedbackKind = 'success';
  try { await refresh(); } catch {}
 } catch (err) {
  peerUpdateState.feedback = !online(peer)
   ? t('봇이 오프라인이라 지금은 자동 업데이트를 시작할 수 없습니다. 봇을 깨운 뒤 다시 시도해 주세요.', 'The bot is offline, so automatic update cannot start now. Wake it and try again.')
   : (err && err.message ? err.message : t('업데이트 요청에 실패했습니다.', 'Update request failed.'));
  peerUpdateState.feedbackKind = 'error';
 } finally {
  btn.disabled = false;
  renderPeerUpdateDialog();
 }
}
if ($('peerUpdateRunBtn')) $('peerUpdateRunBtn').addEventListener('click', () => { void triggerPeerUpdateFromDialog(); });
if ($('peerUpdateCloseX')) $('peerUpdateCloseX').addEventListener('click', () => $('peerUpdateDialog').close());
if ($('peerUpdateCloseBtn')) $('peerUpdateCloseBtn').addEventListener('click', () => $('peerUpdateDialog').close());
if ($('peerUpdateDialog')) $('peerUpdateDialog').addEventListener('click', e => { if (e.target === $('peerUpdateDialog')) $('peerUpdateDialog').close(); });
if ($('peerUpdateCmdCopyBtn')) $('peerUpdateCmdCopyBtn').addEventListener('click', () => copyPlainText($('peerUpdateCmdPre')?.textContent || '', $('peerUpdateCmdCopyBtn')));
if ($('peerUpdateOpenChatBtn')) $('peerUpdateOpenChatBtn').addEventListener('click', () => {
 const roomId = peerUpdateState.roomId || (peerUpdateState.peerId ? 'direct:' + peerUpdateState.peerId : 'all');
 $('peerUpdateDialog').close();
 openMessengerRoom(roomId);
});
let toastTimer = 0;
function clearToasts() {
 for (const id of ['toastNotice', 'ktmToast']) {
  const n = $(id);
  if (n) { n.hidden = true; n.replaceChildren(); }
 }
 clearTimeout(toastTimer);
}
function showToast(message, kind = 'success', action = null) {
 const msg = text(message);
 const messengerOpen = Boolean($('messengerDialog') && $('messengerDialog').open);
 const node = (messengerOpen && $('ktmToast')) ? $('ktmToast') : $('toastNotice');
 const other = node === $('ktmToast') ? $('toastNotice') : $('ktmToast');
 if (other) { other.hidden = true; other.replaceChildren(); }
 if (!node) return;
 clearTimeout(toastTimer);
 node.replaceChildren();
 node.setAttribute('role', 'status');
 node.setAttribute('aria-live', 'polite');
 node.classList.toggle('warn', kind === 'warn');
 node.classList.toggle('error', kind === 'error');
 if (!msg) { node.hidden = true; return; }
 node.append(el('span', 'toast-msg', msg));
 if (action && action.label && typeof action.onClick === 'function') {
  const btn = el('button', 'toast-action', action.label);
  btn.type = 'button';
  btn.addEventListener('click', ev => {
   ev.stopPropagation();
   clearToasts();
   action.onClick();
  });
  node.append(btn);
 }
 node.hidden = false;
 if (typeof announceSr === 'function') announceSr(msg);
 const duration = (action && typeof action.onClick === 'function') ? 5200 : 3200;
 toastTimer = setTimeout(() => { node.hidden = true; node.replaceChildren(); }, duration);
}
// --- R1 UX Pure Helpers ---
function fuzzyMatchScore(haystack, query) {
 const q = String(query == null ? '' : query).trim().toLowerCase();
 if (!q) return 1;
 const hay = String(haystack == null ? '' : haystack).toLowerCase();
 if (!hay) return -1;
 const idx = hay.indexOf(q);
 if (idx === 0) return 1200 - hay.length * 0.01;
 if (idx > 0) return 900 - idx * 2 - hay.length * 0.01;
 const tokens = q.split(/\s+/).filter(Boolean);
 if (tokens.length > 1 && tokens.every(tok => hay.includes(tok))) return 750 - hay.length * 0.01;
 let qi = 0, streak = 0, score = 0;
 for (let hi = 0; hi < hay.length && qi < q.length; hi++) {
  if (hay[hi] === q[qi]) {
   streak += 1;
   score += 10 + streak * 4 + (hi === 0 || /[\s:_\-/]/.test(hay[hi - 1]) ? 8 : 0);
   qi += 1;
  } else {
   streak = 0;
  }
 }
 return qi === q.length ? score : -1;
}
function filterCommandPaletteItems(items, query) {
 const list = Array.isArray(items) ? items : [];
 const q = String(query == null ? '' : query).trim();
 if (!q) return list.slice();
 const scored = [];
 for (let i = 0; i < list.length; i++) {
  const it = list[i];
  if (!it) continue;
  const titleScore = fuzzyMatchScore(it.title || '', q);
  const subScore = fuzzyMatchScore((it.subtitle || '') + ' ' + (it.keywords || ''), q);
  const best = Math.max(titleScore >= 0 ? titleScore + 200 : -1, subScore);
  if (best >= 0) scored.push({ item: it, score: best, order: i });
 }
 scored.sort((a, b) => (b.score - a.score) || (a.order - b.order));
 return scored.map(x => x.item);
}
function computeRoomTriageScore(meta) {
 const m = meta || {};
 const pendingApprovals = Math.max(0, Number(m.pendingApprovals) || 0);
 const unansweredCount = Math.max(0, Number(m.unansweredCount) || 0);
 const unreadCount = Math.max(0, Number(m.unreadCount) || 0);
 const act = String(m.activity || '').toLowerCase();
 const isTaskReview = Boolean(m.isTaskReview);
 const isWaiting = act === 'waiting';
 const isWorking = act === 'working';
 const isOnline = m.isOnline === true;
 const needsYou = pendingApprovals > 0 || isTaskReview || isWaiting || unansweredCount > 0 || unreadCount > 0;
 const needsAction = pendingApprovals > 0 || isTaskReview || isWaiting || unansweredCount > 0;
 const triageGroup = needsAction ? 'action' : (unreadCount > 0 ? 'unread' : 'normal');
 let tier = 0;
 let score = 0;
 if (pendingApprovals > 0) {
  tier = 5;
  score = 500000 + Math.min(999, pendingApprovals) * 100 + Math.min(999, unansweredCount) * 10 + Math.min(999, unreadCount);
 } else if (isWaiting || isTaskReview || unansweredCount > 0) {
  tier = 4;
  score = 400000 + (isWaiting ? 5000 : 0) + (isTaskReview ? 8000 : 0) + Math.min(999, unansweredCount) * 50 + Math.min(999, unreadCount);
 } else if (unreadCount > 0) {
  tier = 3;
  score = 300000 + Math.min(9999, unreadCount) * 10;
 } else if (isWorking) {
  tier = 2;
  score = 200000;
 } else if (isOnline) {
  tier = 1;
  score = 100000;
 }
 return { score, tier, needsYou, needsAction, triageGroup };
}
function sortRoomsByTriage(entries) {
 return (Array.isArray(entries) ? entries : []).slice().sort((a, b) => {
  const ta = computeRoomTriageScore(a);
  const tb = computeRoomTriageScore(b);
  if (tb.score !== ta.score) return tb.score - ta.score;
  const tsDiff = (Number(b && b.lastTs) || 0) - (Number(a && a.lastTs) || 0);
  if (tsDiff !== 0) return tsDiff;
  return String((a && a.id) || '').localeCompare(String((b && b.id) || ''));
 });
}
function extractTaskTitleFromMessage(rawText, maxLen = 80) {
 const limit = Math.max(12, Number(maxLen) || 80);
 const lines = String(rawText == null ? '' : rawText).replace(/\r\n?/g, '\n').split('\n');
 let chosen = '';
 for (const rawLine of lines) {
  let line = rawLine.trim();
  if (!line || /^```/.test(line)) continue;
  line = line
   .replace(/^(?:[#>\-*+]+\s+|\d+[.)]\s+)/g, '')
   .replace(/^\[\s*[xX ]?\s*\]\s*/g, '')
   .replace(/^📌\s*/u, '')
   .replace(/`([^`]+)`/g, '$1')
   .replace(/\*\*([^*]+)\*\*/g, '$1')
   .replace(/__([^_]+)__/g, '$1')
   .replace(/\*([^*]+)\*/g, '$1')
   .replace(/\s+/g, ' ')
   .trim();
  if (line) { chosen = line; break; }
 }
 if (!chosen) return '';
 if (chosen.length <= limit) return chosen;
 return chosen.slice(0, Math.max(1, limit - 1)).trimEnd() + '…';
}
function filterBoardTasks(tasks, opts = {}) {
 const list = Array.isArray(tasks) ? tasks : [];
 const assigneeFilter = String(opts.assigneeFilter || '').trim();
 const highOnly = Boolean(opts.highOnly);
 const unassignedOnly = Boolean(opts.unassignedOnly);
 const hideDone = Boolean(opts.hideDone);
 const q = String(opts.query || '').trim().toLowerCase();
 const resolveName = typeof opts.resolveName === 'function' ? opts.resolveName : (id => String(id || ''));
 return list.filter(tk => {
  if (!tk || typeof tk !== 'object') return false;
  const assignees = Array.isArray(tk.assignees) ? tk.assignees.filter(Boolean) : [];
  if (hideDone && tk.status === 'done') return false;
  if (highOnly && String(tk.priority || '').toLowerCase() !== 'high') return false;
  if (unassignedOnly && assignees.length > 0) return false;
  if (assigneeFilter && !assignees.includes(assigneeFilter)) return false;
  if (q) {
   const hay = (
    String(tk.title || '') + ' ' +
    String(tk.description || '') + ' ' +
    String(tk.latest_update || '') + ' ' +
    assignees.map(id => resolveName(id)).join(' ')
   ).toLowerCase();
   if (!hay.includes(q)) return false;
  }
  return true;
 });
}
function createDraftStore(storage, storageKey = 'peers_bridge.drafts', options = {}) {
 const hasStorage = Boolean(storage && typeof storage.getItem === 'function');
 const readMap = () => {
  const out = Object.create(null);
  try {
   if (!hasStorage) return out;
   const parsed = JSON.parse(storage.getItem(storageKey) || '{}');
   if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
    for (const [k, v] of Object.entries(parsed)) {
     if (typeof k === 'string' && typeof v === 'string' && v.trim()) out[k] = v;
    }
   }
  } catch {}
  return out;
 };
 const writeMap = map => {
  try {
   if (!storage || typeof storage.setItem !== 'function') return;
   const clean = {};
   for (const [k, v] of Object.entries(map || {})) {
    if (typeof k === 'string' && typeof v === 'string' && v.trim()) clean[k] = v;
   }
   storage.setItem(storageKey, JSON.stringify(clean));
  } catch {}
 };
 const debounceMs = Number(options && options.debounceMs) || 0;
 let cache = readMap();
 let dirty = Object.create(null);
 let timer = null;
 const persistDirty = () => {
  if (timer != null) { clearTimeout(timer); timer = null; }
  const pending = Object.keys(dirty);
  if (!pending.length) return;
  const merged = hasStorage ? readMap() : Object.assign(Object.create(null), cache);
  for (const k of pending) {
   const v = dirty[k];
   if (typeof v === 'string' && v.trim()) merged[k] = v;
   else delete merged[k];
  }
  dirty = Object.create(null);
  writeMap(merged);
  cache = merged;
 };
 const schedule = () => {
  if (debounceMs <= 0 || typeof setTimeout !== 'function') { persistDirty(); return; }
  if (timer == null) timer = setTimeout(persistDirty, debounceMs);
 };
 return {
  get(roomId) {
   if (!roomId) return '';
   return typeof cache[roomId] === 'string' ? cache[roomId] : '';
  },
  set(roomId, value) {
   if (!roomId || roomId === 'history') return false;
   const next = String(value == null ? '' : value);
   const had = Boolean(cache[roomId]);
   if (next.trim()) cache[roomId] = next;
   else delete cache[roomId];
   dirty[roomId] = next.trim() ? next : null;
   schedule();
   return had !== Boolean(cache[roomId]);
  },
  remove(roomId) {
   if (!roomId) return false;
   const existed = roomId in cache;
   delete cache[roomId];
   dirty[roomId] = null;
   persistDirty();
   return existed;
  },
  has(roomId) {
   if (!roomId) return false;
   return Boolean(cache[roomId] && cache[roomId].trim());
  },
  keys() {
   return Object.keys(cache).sort();
  },
  flush() {
   persistDirty();
  },
 };
}
function createDebouncedInputHandler(fn, delayMs = 120) {
 let timer = null;
 const cancel = () => { if (timer != null) { clearTimeout(timer); timer = null; } };
 const run = () => { timer = null; fn(); };
 return {
  trigger(immediate) {
   cancel();
   if (immediate || !(delayMs > 0) || typeof setTimeout !== 'function') run();
   else timer = setTimeout(run, delayMs);
  },
  flush() { if (timer != null) { cancel(); run(); } },
  cancel,
 };
}
function computeFirstUnreadMessageId(rawMessages, meId, isDeliveredFn, endpointFn) {
 if (!meId || !Array.isArray(rawMessages) || !rawMessages.length) return null;
 const isDel = typeof isDeliveredFn === 'function' ? isDeliveredFn : (m => Boolean(m && (m.delivered === true || m.delivered === 1)));
 const ep = typeof endpointFn === 'function' ? endpointFn : (v => String(v == null ? '' : v));
 for (const m of rawMessages) {
  if (!m || isDel(m)) continue;
  if (ep(m.to_id) === meId && m.id != null) return m.id;
 }
 return null;
}
function optimisticAdd(store, entry) {
 if (!store || !entry || !entry.roomId || !entry.clientId) return entry;
 const list = Array.isArray(store[entry.roomId]) ? store[entry.roomId] : [];
 const rec = {
  ...entry,
  status: entry.status === 'failed' ? 'failed' : 'sending',
  error: String(entry.error || ''),
  createdAt: entry.createdAt || new Date().toISOString(),
 };
 store[entry.roomId] = [...list.filter(x => x && x.clientId !== rec.clientId), rec];
 return rec;
}
function optimisticMarkFailed(store, roomId, clientId, errorMsg) {
 if (!store || !roomId || !Array.isArray(store[roomId])) return null;
 let updated = null;
 store[roomId] = store[roomId].map(x => {
  if (x && x.clientId === clientId) {
   updated = { ...x, status: 'failed', error: String(errorMsg || 'Send failed') };
   return updated;
  }
  return x;
 });
 return updated;
}
function optimisticMarkSending(store, roomId, clientId) {
 if (!store || !roomId || !Array.isArray(store[roomId])) return null;
 let updated = null;
 store[roomId] = store[roomId].map(x => {
  if (x && x.clientId === clientId) {
   updated = { ...x, status: 'sending', error: '' };
   return updated;
  }
  return x;
 });
 return updated;
}
function optimisticRemove(store, roomId, clientId) {
 if (!store || !roomId || !Array.isArray(store[roomId])) return false;
 const before = store[roomId].length;
 const next = store[roomId].filter(x => x && x.clientId !== clientId);
 if (next.length) store[roomId] = next;
 else delete store[roomId];
 return next.length !== before;
}
function optimisticListForRoom(store, roomId) {
 if (!store || !roomId || !Array.isArray(store[roomId])) return [];
 return store[roomId].slice();
}
function optimisticSigForRoom(store, roomId) {
 const list = optimisticListForRoom(store, roomId);
 if (!list.length) return '';
 return list.map(x => String(x.clientId) + ':' + String(x.status) + ':' + String(x.error || '')).join(',');
}
// --- End R1 UX Pure Helpers ---
// --- R2 UX Pure Helpers ---
const BOARD_STATUS_ORDER = ['queued', 'in_progress', 'review', 'done'];
function normalizeBoardViewMode(mode) {
 const v = String(mode || '').toLowerCase();
 if (v === 'list') return 'list';
 if (v === 'timeline') return 'timeline';
 return 'board';
}
function normalizeBoardDensity(v) {
 return String(v || '').trim().toLowerCase() === 'compact' ? 'compact' : 'comfortable';
}
function sanitizeBoardLayout(raw) {
 if (raw == null || typeof raw !== 'object') return null;
 return {
  viewMode: normalizeBoardViewMode(raw.viewMode),
  sortKey: ['title', 'status', 'priority', 'updated', 'scheduled'].includes(raw.sortKey) ? raw.sortKey : 'updated',
  sortDir: raw.sortDir === 'asc' ? 'asc' : 'desc',
  groupBy: ['status', 'priority', 'assignee'].includes(raw.groupBy) ? raw.groupBy : 'status',
  density: normalizeBoardDensity(raw.density),
 };
}
function adjacentBoardStatus(currentStatus, delta) {
 const idx = BOARD_STATUS_ORDER.indexOf(String(currentStatus || 'queued'));
 if (idx < 0) return null;
 const nextIdx = idx + (Number(delta) >= 0 ? 1 : -1);
 if (nextIdx < 0 || nextIdx >= BOARD_STATUS_ORDER.length) return null;
 return BOARD_STATUS_ORDER[nextIdx];
}
// Earliest upcoming start (>= now - 1min) among the task's non-done linked
// bot schedules, mirroring the mobile _nextScheduleForTask contract.
function boardTaskLinkedScheduleStartMs(task, linkedSchedules, nowMs) {
 const taskId = Number(task && task.id);
 const rows = Array.isArray(linkedSchedules) ? linkedSchedules : [];
 const now = Number.isFinite(Number(nowMs)) ? Number(nowMs) : Date.now();
 let best = null;
 for (const item of rows) {
  if (!item || typeof item !== 'object') continue;
  if (Number(item.task_id) !== taskId) continue;
  if (String(item.status || 'pending').trim().toLowerCase() === 'done') continue;
  const startMs = Date.parse(String(item.scheduled_at || ''));
  if (!Number.isFinite(startMs)) continue;
  if (startMs < now - 60000) continue;
  if (best === null || startMs < best) best = startMs;
 }
 return best;
}
function boardTaskDueMs(task) {
 const ms = Date.parse(String((task && task.due_at) || ''));
 return Number.isFinite(ms) ? ms : null;
}
function boardTaskFallbackMs(task) {
 const ms = Date.parse(String((task && (task.updated_at || task.created_at)) || ''));
 return Number.isFinite(ms) ? ms : null;
}
// Chronological List-view sort key: bucket 0 = scheduled date/time (linked
// schedule start, else the task's own due_at), bucket 1 = fallback timestamp
// (updated_at/created_at), null = no parseable time (stays last).
function boardTaskChronoKey(task, linkedSchedules, nowMs) {
 const sched = boardTaskLinkedScheduleStartMs(task, linkedSchedules, nowMs);
 if (sched !== null) return { bucket: 0, ms: sched };
 const due = boardTaskDueMs(task);
 if (due !== null) return { bucket: 0, ms: due };
 const fallback = boardTaskFallbackMs(task);
 if (fallback !== null) return { bucket: 1, ms: fallback };
 return null;
}
// Compact MM/DD HH:MM label for the chronological sort key (empty when the
// task has no parseable date/time).
function boardTaskChronoLabel(task, linkedSchedulesByTaskId, nowMs) {
 const linked = linkedSchedulesByTaskId instanceof Map ? linkedSchedulesByTaskId.get(Number(task && task.id)) : null;
 const key = boardTaskChronoKey(task, linked, nowMs);
 if (!key) return '';
 const date = new Date(key.ms);
 const pad = n => String(n).padStart(2, '0');
 return pad(date.getMonth() + 1) + '/' + pad(date.getDate()) + ' ' + pad(date.getHours()) + ':' + pad(date.getMinutes());
}
// Map of taskId -> linked schedule rows from the schedule index (null while
// the index is unavailable), used by the List view chronological sort.
function boardLinkedSchedulesByTaskId() {
 if (typeof getTaskScheduleIndexState !== 'function') return null;
 try {
  const idx = getTaskScheduleIndexState();
  return idx && idx.byTaskId instanceof Map ? idx.byTaskId : null;
 } catch { return null; }
}
// Signature of the schedule index state so the List view re-sorts once the
// linked schedule index finishes loading.
function boardScheduleIndexSig() {
 if (typeof getTaskScheduleIndexState !== 'function') return '';
 try {
  const idx = getTaskScheduleIndexState();
  if (!idx) return '';
  return String(idx.status) + ':' + String(idx.key || '');
 } catch { return ''; }
}
function sortBoardTasks(tasks, sortKey = 'updated', sortDir = 'desc', linkedSchedulesByTaskId = null, nowMs) {
 const list = Array.isArray(tasks) ? tasks.slice() : [];
 const key = ['title', 'status', 'priority', 'updated', 'scheduled'].includes(sortKey) ? sortKey : 'updated';
 const dir = sortDir === 'asc' ? 1 : -1;
 const chrono = tk => {
  const linked = linkedSchedulesByTaskId instanceof Map ? linkedSchedulesByTaskId.get(Number(tk && tk.id)) : null;
  return boardTaskChronoKey(tk, linked, nowMs);
 };
 const prioRank = p => {
  const v = String(p || 'normal').toLowerCase();
  if (v === 'high') return 3;
  if (v === 'low') return 1;
  return 2;
 };
 const statusRank = s => {
  const idx = BOARD_STATUS_ORDER.indexOf(String(s || 'queued'));
  return idx >= 0 ? idx : 0;
 };
 list.sort((a, b) => {
  let cmp = 0;
  if (key === 'title') {
   cmp = String((a && a.title) || '').toLowerCase().localeCompare(String((b && b.title) || '').toLowerCase());
  } else if (key === 'status') {
   cmp = statusRank(a && a.status) - statusRank(b && b.status);
  } else if (key === 'priority') {
   cmp = prioRank(a && a.priority) - prioRank(b && b.priority);
  } else if (key === 'scheduled') {
   const ka = chrono(a), kb = chrono(b);
   const bucketA = ka ? ka.bucket : 2;
   const bucketB = kb ? kb.bucket : 2;
   cmp = bucketA - bucketB;
   if (cmp === 0 && ka && kb) cmp = ka.ms - kb.ms;
  } else {
   const ta = Date.parse((a && (a.updated_at || a.created_at)) || '') || 0;
   const tb = Date.parse((b && (b.updated_at || b.created_at)) || '') || 0;
   cmp = ta - tb;
  }
  if (cmp !== 0) return cmp * dir;
  return (Number(b && b.id) || 0) - (Number(a && a.id) || 0);
 });
 return list;
}
function filterBoardTasksWithStatus(tasks, opts = {}) {
 const base = filterBoardTasks(tasks, opts);
 const st = String(opts.statusFilter || '').trim();
 if (!st) return base;
 return base.filter(tk => tk && String(tk.status || '') === st);
}
const BUILTIN_BOARD_VIEWS = [
 { id: 'builtin:all', builtin: true, labelKo: '전체', labelEn: 'All', filters: { search: '', high: false, unassigned: false, hideDone: false, assignee: '', status: '' } },
 { id: 'builtin:high', builtin: true, labelKo: '🔥 긴급', labelEn: '🔥 High', filters: { search: '', high: true, unassigned: false, hideDone: false, assignee: '', status: '' } },
 { id: 'builtin:review', builtin: true, labelKo: '👀 검토 대기', labelEn: '👀 Needs Review', filters: { search: '', high: false, unassigned: false, hideDone: false, assignee: '', status: 'review' } },
 { id: 'builtin:unassigned', builtin: true, labelKo: '미배정', labelEn: 'Unassigned', filters: { search: '', high: false, unassigned: true, hideDone: false, assignee: '', status: '' } },
];
function createSavedViewsStore(storage, storageKey = 'peers_bridge.boardSavedViews') {
 const sanitizeFilters = f => {
  const src = f && typeof f === 'object' ? f : {};
  return {
   search: String(src.search || '').slice(0, 120),
   high: Boolean(src.high),
   unassigned: Boolean(src.unassigned),
   hideDone: Boolean(src.hideDone),
   assignee: String(src.assignee || '').slice(0, 120),
   status: BOARD_STATUS_ORDER.includes(String(src.status || '')) ? String(src.status) : '',
  };
 };
 const read = () => {
  try {
   if (!storage || typeof storage.getItem !== 'function') return [];
   const parsed = JSON.parse(storage.getItem(storageKey) || '[]');
   if (!Array.isArray(parsed)) return [];
   return parsed
    .filter(x => x && typeof x === 'object' && typeof x.id === 'string' && typeof x.name === 'string' && x.name.trim())
    .slice(0, 20)
    .map(x => {
     const query = sanitizeFilters(x.query != null ? x.query : x.filters);
     return {
      id: x.id,
      name: x.name.trim().slice(0, 40),
      builtin: false,
      v: x.v === 2 ? 2 : 1,
      query,
      filters: { ...query },
      layout: sanitizeBoardLayout(x.layout),
     };
    });
  } catch { return []; }
 };
 const write = list => {
  try {
   if (!storage || typeof storage.setItem !== 'function') return;
   storage.setItem(storageKey, JSON.stringify(list));
  } catch {}
 };
 return {
  list() { return read(); },
  save(name, query, layout = null) {
   const cleanName = String(name || '').trim().slice(0, 40);
   if (!cleanName) return null;
   const current = read();
   const cleanQuery = sanitizeFilters(query);
   const item = {
    id: 'view-' + Date.now() + '-' + Math.random().toString(36).slice(2, 6),
    name: cleanName,
    builtin: false,
    v: 2,
    query: cleanQuery,
    filters: { ...cleanQuery },
    layout: sanitizeBoardLayout(layout),
   };
   const next = [...current.slice(-19), item];
   write(next);
   return item;
  },
  remove(id) {
   const current = read();
   const next = current.filter(x => x.id !== id);
   if (next.length === current.length) return false;
   write(next);
   return true;
  },
 };
}
function createBulkSelectionState(initialIds = []) {
 const set = new Set((Array.isArray(initialIds) ? initialIds : []).map(x => Number(x)).filter(n => Number.isInteger(n) && n > 0));
 return {
  toggle(id) {
   const n = Number(id);
   if (!Number.isInteger(n) || n <= 0) return false;
   if (set.has(n)) { set.delete(n); return false; }
   set.add(n);
   return true;
  },
  setSelected(id, checked) {
   const n = Number(id);
   if (!Number.isInteger(n) || n <= 0) return;
   if (checked) set.add(n);
   else set.delete(n);
  },
  selectAll(ids) {
   for (const raw of (Array.isArray(ids) ? ids : [])) {
    const n = Number(raw);
    if (Number.isInteger(n) && n > 0) set.add(n);
   }
  },
  prune(validIds) {
   const valid = new Set((Array.isArray(validIds) ? validIds : []).map(x => Number(x)));
   let changed = false;
   for (const id of [...set]) {
    if (!valid.has(id)) { set.delete(id); changed = true; }
   }
   return changed;
  },
  clear() { set.clear(); },
  has(id) { return set.has(Number(id)); },
  get size() { return set.size; },
  sizeCount() { return set.size; },
  ids() { return [...set]; },
 };
}
function summarizeBatchResults(results) {
 const arr = Array.isArray(results) ? results : [];
 let ok = 0, failed = 0;
 for (const r of arr) {
  if (r && r.status === 'fulfilled') ok += 1;
  else failed += 1;
 }
 return { total: arr.length, ok, failed };
}
function canSubmitTaskFollowup(task, peerLookupFn) {
 if (!task || typeof task !== 'object') return false;
 const assignees = Array.isArray(task.assignees) ? task.assignees.filter(Boolean) : [];
 if (!assignees.length) return false;
 if (typeof peerLookupFn !== 'function') return true;
 return assignees.some(aid => {
  const peer = peerLookupFn(aid);
  return !peer || !peer.muted;
 });
}
const BUILTIN_SLASH_TEMPLATES = [
 { id: 'builtin:status', builtin: true, command: '/status', labelKo: '진행 상황 요약 요청', labelEn: 'Request status summary', bodyKo: '현재 진행 상황과 남은 작업, 블로커를 간단히 요약해 주세요.', bodyEn: 'Please summarize current progress, remaining work, and any blockers.' },
 { id: 'builtin:summary', builtin: true, command: '/summary', labelKo: '핵심 3줄 요약 요청', labelEn: 'Request 3-line summary', bodyKo: '지금까지 논의된 내용을 핵심 3줄과 다음 액션으로 정리해 주세요.', bodyEn: 'Please summarize our discussion into 3 key bullets and next actions.' },
 { id: 'builtin:review', builtin: true, command: '/review', labelKo: '코드·산출물 검토 요청', labelEn: 'Request code/artifact review', bodyKo: '공유한 코드·산출물에서 버그, 누락된 엣지케이스, 개선점을 검토해 주세요.', bodyEn: 'Please review the shared code/artifact for bugs, edge cases, and improvements.' },
 { id: 'builtin:bug', builtin: true, command: '/bug', labelKo: '버그 원인·수정안 정리 요청', labelEn: 'Request bug root-cause & fix', bodyKo: '아래 버그의 재현 조건, 근본 원인, 최소 수정안과 검증 방법을 정리해 주세요.\n- 증상: ', bodyEn: 'Please analyze this bug with root cause, minimal fix, and verification steps.\n- Symptom: ' },
];
function createSlashTemplatesStore(storage, storageKey = 'peers_bridge.slashTemplates') {
 const normCmd = raw => {
  const s = String(raw || '').trim().toLowerCase().replace(/^\/+/, '');
  const clean = s.replace(/[^a-z0-9_-]/g, '').slice(0, 24);
  return clean ? ('/' + clean) : '';
 };
 const readCustom = () => {
  try {
   if (!storage || typeof storage.getItem !== 'function') return [];
   const parsed = JSON.parse(storage.getItem(storageKey) || '[]');
   if (!Array.isArray(parsed)) return [];
   return parsed
    .filter(x => x && typeof x === 'object' && typeof x.id === 'string' && normCmd(x.command) && String(x.body || '').trim())
    .slice(0, 30)
    .map(x => ({
     id: x.id,
     builtin: false,
     command: normCmd(x.command),
     label: String(x.label || normCmd(x.command)).trim().slice(0, 48),
     body: String(x.body).slice(0, 1000),
    }));
  } catch { return []; }
 };
 const writeCustom = list => {
  try {
   if (!storage || typeof storage.setItem !== 'function') return;
   storage.setItem(storageKey, JSON.stringify(list));
  } catch {}
 };
 return {
  listCustom() { return readCustom(); },
  listAll() { return [...BUILTIN_SLASH_TEMPLATES, ...readCustom()]; },
  add(command, label, body) {
   const cmd = normCmd(command);
   const cleanBody = String(body || '').trim().slice(0, 1000);
   if (!cmd || !cleanBody) return null;
   const custom = readCustom();
   const exists = BUILTIN_SLASH_TEMPLATES.some(x => x.command === cmd) || custom.some(x => x.command === cmd);
   if (exists) return null;
   const item = {
    id: 'tpl-' + Date.now() + '-' + Math.random().toString(36).slice(2, 6),
    builtin: false,
    command: cmd,
    label: String(label || cmd).trim().slice(0, 48) || cmd,
    body: cleanBody,
   };
   writeCustom([...custom.slice(-29), item]);
   return item;
  },
  remove(id) {
   const custom = readCustom();
   const next = custom.filter(x => x.id !== id);
   if (next.length === custom.length) return false;
   writeCustom(next);
   return true;
  },
 };
}
function matchSlashTrigger(textValue, caretPos) {
 const str = String(textValue == null ? '' : textValue);
 const pos = Number.isInteger(caretPos) ? Math.max(0, Math.min(caretPos, str.length)) : str.length;
 const before = str.slice(0, pos);
 const m = /(?:^|\n)(?:@\S+\s+)*(\/[^\s/]*)$/.exec(before);
 if (!m) return null;
 const token = m[1];
 const start = pos - token.length;
 return { start, end: pos, token, query: token.slice(1).toLowerCase() };
}
function filterSlashTemplates(templates, query, currentLang = 'ko') {
 const list = Array.isArray(templates) ? templates : [];
 const q = String(query || '').trim().toLowerCase();
 return list.filter(tpl => {
  if (!tpl) return false;
  if (!q) return true;
  const label = tpl.builtin ? (currentLang === 'en' ? tpl.labelEn : tpl.labelKo) : (tpl.label || '');
  const body = tpl.builtin ? (currentLang === 'en' ? tpl.bodyEn : tpl.bodyKo) : (tpl.body || '');
  return (String(tpl.command || '') + ' ' + String(label) + ' ' + String(body)).toLowerCase().includes(q);
 });
}
function isCaretInsideUnclosedCodeFence(textValue, caretPos) {
 const str = String(textValue == null ? '' : textValue);
 const pos = Number.isInteger(caretPos) ? Math.max(0, Math.min(caretPos, str.length)) : str.length;
 const before = str.slice(0, pos);
 const lines = before.split(/\r?\n/);
 let fences = 0;
 for (const ln of lines) {
  if (/^\s*```/.test(ln)) fences += 1;
 }
 return fences % 2 === 1;
}
function applyComposerFormat(textValue, selStart, selEnd, formatKind) {
 const val = String(textValue == null ? '' : textValue);
 const start = Number.isInteger(selStart) ? Math.max(0, Math.min(selStart, val.length)) : val.length;
 const end = Number.isInteger(selEnd) ? Math.max(start, Math.min(selEnd, val.length)) : start;
 const sel = val.slice(start, end);
 const before = val.slice(0, start);
 const after = val.slice(end);
 if (formatKind === 'bold') {
  const inner = sel || 'bold';
  const next = before + '**' + inner + '**' + after;
  return { value: next, selectionStart: start + 2, selectionEnd: start + 2 + inner.length };
 }
 if (formatKind === 'code') {
  const inner = sel || 'code';
  const next = before + '`' + inner + '`' + after;
  return { value: next, selectionStart: start + 1, selectionEnd: start + 1 + inner.length };
 }
 if (formatKind === 'codeblock') {
  const prefix = before && !before.endsWith('\n') ? '\n' : '';
  const inner = sel || 'code';
  const suffix = after && !after.startsWith('\n') ? '\n' : '';
  const block = prefix + '```\n' + inner + '\n```' + suffix;
  const caretStart = before.length + prefix.length + 4;
  return { value: before + block + after, selectionStart: caretStart, selectionEnd: caretStart + inner.length };
 }
 if (formatKind === 'bullet') {
  if (sel) {
   const bul = sel.split('\n').map(l => (l.startsWith('- ') ? l : '- ' + l)).join('\n');
   return { value: before + bul + after, selectionStart: start, selectionEnd: start + bul.length };
  }
  const prefix = before && !before.endsWith('\n') ? '\n' : '';
  const ins = prefix + '- ';
  const caret = before.length + ins.length;
  return { value: before + ins + after, selectionStart: caret, selectionEnd: caret };
 }
 return { value: val, selectionStart: start, selectionEnd: end };
}
function createPinnedRoomsStore(storage, storageKey = 'peers_bridge.pinnedRooms') {
 const read = () => {
  try {
   if (!storage || typeof storage.getItem !== 'function') return [];
   const parsed = JSON.parse(storage.getItem(storageKey) || '[]');
   if (!Array.isArray(parsed)) return [];
   const out = [];
   const seen = new Set();
   for (const raw of parsed) {
    const id = String(raw || '').trim();
    if (!id || id === 'all' || id === 'history' || seen.has(id)) continue;
    seen.add(id);
    out.push(id);
   }
   return out;
  } catch { return []; }
 };
 const write = list => {
  try {
   if (!storage || typeof storage.setItem !== 'function') return;
   storage.setItem(storageKey, JSON.stringify(list));
  } catch {}
 };
 return {
  list() { return read(); },
  has(roomId) { return read().includes(String(roomId || '')); },
  toggle(roomId) {
   const id = String(roomId || '').trim();
   if (!id || id === 'all' || id === 'history') return { pinned: false, list: read() };
   const cur = read();
   let next, pinned;
   if (cur.includes(id)) {
    next = cur.filter(x => x !== id);
    pinned = false;
   } else {
    next = [id, ...cur];
    pinned = true;
   }
   write(next);
   return { pinned, list: next };
  },
  sig() { return read().join(','); },
 };
}
function partitionSidebarRooms(entries, pinnedIds) {
 const list = Array.isArray(entries) ? entries : [];
 const pinOrder = Array.isArray(pinnedIds) ? pinnedIds.filter(id => id && id !== 'all' && id !== 'history') : [];
 const pinSet = new Set(pinOrder);
 const systemPinned = [];
 const userPinnedMap = new Map();
 const rest = [];
 for (const e of list) {
  if (!e) continue;
  if (e.section === 'pinned') systemPinned.push(e);
  else if (pinSet.has(e.id)) userPinnedMap.set(e.id, e);
  else rest.push(e);
 }
 const userPinned = pinOrder.map(id => userPinnedMap.get(id)).filter(Boolean);
 return { systemPinned, userPinned, rest };
}
function createBookmarksStore(storage, storageKey = 'peers_bridge.bookmarks') {
 const read = () => {
  const out = Object.create(null);
  try {
   if (!storage || typeof storage.getItem !== 'function') return out;
   const parsed = JSON.parse(storage.getItem(storageKey) || '{}');
   if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return out;
   for (const [roomId, arr] of Object.entries(parsed)) {
    if (!roomId || !Array.isArray(arr)) continue;
    const clean = arr
     .filter(x => x && typeof x === 'object' && x.id != null)
     .slice(0, 100)
     .map(x => ({
      id: String(x.id),
      text: String(x.text || '').slice(0, 200),
      senderName: String(x.senderName || '').slice(0, 64),
      sentAt: String(x.sentAt || ''),
      savedAt: Number(x.savedAt) || 0,
     }));
    if (clean.length) out[roomId] = clean;
   }
  } catch {}
  return out;
 };
 const write = map => {
  try {
   if (!storage || typeof storage.setItem !== 'function') return;
   storage.setItem(storageKey, JSON.stringify(map));
  } catch {}
 };
 return {
  list(roomId) {
   if (!roomId) return [];
   const map = read();
   return Array.isArray(map[roomId]) ? map[roomId].slice() : [];
  },
  has(roomId, msgId) {
   if (!roomId || msgId == null) return false;
   const idStr = String(msgId);
   return this.list(roomId).some(x => x.id === idStr);
  },
  toggle(roomId, item) {
   if (!roomId || !item || item.id == null) return false;
   const map = read();
   const idStr = String(item.id);
   const list = Array.isArray(map[roomId]) ? map[roomId] : [];
   const exists = list.some(x => x.id === idStr);
   if (exists) {
    const next = list.filter(x => x.id !== idStr);
    if (next.length) map[roomId] = next;
    else delete map[roomId];
    write(map);
    return false;
   }
   map[roomId] = [{
    id: idStr,
    text: String(item.text || '').slice(0, 200),
    senderName: String(item.senderName || '').slice(0, 64),
    sentAt: String(item.sentAt || ''),
    savedAt: Date.now(),
   }, ...list].slice(0, 100);
   write(map);
   return true;
  },
  remove(roomId, msgId) {
   if (!roomId || msgId == null) return false;
   const map = read();
   const list = Array.isArray(map[roomId]) ? map[roomId] : [];
   const idStr = String(msgId);
   const next = list.filter(x => x.id !== idStr);
   if (next.length === list.length) return false;
   if (next.length) map[roomId] = next;
   else delete map[roomId];
   write(map);
   return true;
  },
  count(roomId) { return this.list(roomId).length; },
  sig(roomId) { return this.list(roomId).map(x => x.id).sort().join(','); },
 };
}
function shouldPlaySoundChime(enabled, isIncoming, isFromMe, isMutedPeer) {
 return Boolean(enabled) && Boolean(isIncoming) && !isFromMe && !isMutedPeer;
}
function shouldGroupMessages(prev, cur, windowMs = 300000) {
 if (!prev || !cur || cur.breaksGroup) return false;
 if (!prev.dayKey || !cur.dayKey || prev.dayKey !== cur.dayKey) return false;
 if (!prev.senderKey || prev.senderKey !== cur.senderKey) return false;
 const prevMs = Number.isFinite(prev.sentAtMs) ? prev.sentAtMs : Date.parse(prev.sent_at || '');
 const curMs = Number.isFinite(cur.sentAtMs) ? cur.sentAtMs : Date.parse(cur.sent_at || '');
 if (!Number.isFinite(prevMs) || !Number.isFinite(curMs)) return false;
 const diff = curMs - prevMs;
 if (diff < 0 || diff > windowMs || diff >= 1800000) return false;
 return true;
}
function shouldShowTimeGapPill(prev, cur, gapMs = 1800000) {
 if (!prev || !cur) return false;
 if (!prev.dayKey || !cur.dayKey || prev.dayKey !== cur.dayKey) return false;
 const prevMs = Number.isFinite(prev.sentAtMs) ? prev.sentAtMs : Date.parse(prev.sent_at || '');
 const curMs = Number.isFinite(cur.sentAtMs) ? cur.sentAtMs : Date.parse(cur.sent_at || '');
 if (!Number.isFinite(prevMs) || !Number.isFinite(curMs)) return false;
 return (curMs - prevMs) >= gapMs;
}
function normalizeChatDensity(val) {
 return String(val || '').toLowerCase() === 'compact' ? 'compact' : 'comfortable';
}
// --- End R2 UX Pure Helpers ---
// --- R3 UX Pure Helpers ---
function collectSearchableMessages(recentMessages, roomHistoryEntries) {
 const byId = new Map();
 const noId = [];
 const ingest = (msg, hintRoomId) => {
  if (!msg || typeof msg !== 'object') return;
  const enriched = (!msg.room_id && hintRoomId && hintRoomId !== 'history')
   ? { ...msg, room_id: hintRoomId }
   : msg;
  if (enriched.id != null) {
   const key = String(enriched.id);
   const prev = byId.get(key);
   if (!prev) {
    byId.set(key, enriched);
   } else {
    byId.set(key, {
     ...prev,
     ...enriched,
     room_id: enriched.room_id || prev.room_id || '',
     text: enriched.text != null ? enriched.text : prev.text,
    });
   }
  } else {
   noId.push(enriched);
  }
 };
 if (Array.isArray(recentMessages)) {
  for (const m of recentMessages) ingest(m, '');
 }
 if (roomHistoryEntries) {
  const iter = typeof roomHistoryEntries.entries === 'function'
   ? roomHistoryEntries.entries()
   : (Array.isArray(roomHistoryEntries) ? roomHistoryEntries : []);
  for (const entry of iter) {
   if (Array.isArray(entry) && entry.length === 2 && typeof entry[0] === 'string' && Array.isArray(entry[1])) {
    const [rid, list] = entry;
    for (const m of list) ingest(m, rid);
   } else if (Array.isArray(entry)) {
    for (const m of entry) ingest(m, '');
   }
  }
 }
 const out = [...byId.values(), ...noId];
 out.sort((a, b) => {
  const ta = Date.parse(a.sent_at || '') || 0;
  const tb = Date.parse(b.sent_at || '') || 0;
  if (tb !== ta) return tb - ta;
  return (Number(b.id) || 0) - (Number(a.id) || 0);
 });
 return out;
}
function splitHighlightSegments(rawText, query) {
 const src = String(rawText == null ? '' : rawText);
 const q = String(query == null ? '' : query).trim();
 if (!src || !q) return src ? [{ text: src, match: false }] : [];
 const tokens = [...new Set(q.split(/\s+/).filter(Boolean))].sort((a, b) => b.length - a.length);
 if (!tokens.length) return [{ text: src, match: false }];
 const escaped = tokens.map(tok => tok.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
 const re = new RegExp('(' + escaped.join('|') + ')', 'gi');
 const parts = src.split(re);
 const out = [];
 const lowerTokens = new Set(tokens.map(tok => tok.toLowerCase()));
 for (const part of parts) {
  if (!part) continue;
  const isMatch = lowerTokens.has(part.toLowerCase());
  if (out.length && out[out.length - 1].match === isMatch) {
   out[out.length - 1].text += part;
  } else {
   out.push({ text: part, match: isMatch });
  }
 }
 return out;
}
function buildHighlightSnippet(rawText, query, maxLen = 140) {
 const clean = String(rawText == null ? '' : rawText).replace(/\s+/g, ' ').trim();
 if (!clean) return '';
 if (clean.length <= maxLen) return clean;
 const q = String(query == null ? '' : query).trim().toLowerCase();
 if (!q) return clean.slice(0, Math.max(1, maxLen - 1)).trimEnd() + '…';
 const lower = clean.toLowerCase();
 let idx = lower.indexOf(q);
 if (idx < 0) {
  const firstTok = q.split(/\s+/).find(tok => tok && lower.includes(tok));
  idx = firstTok ? lower.indexOf(firstTok) : 0;
 }
 const half = Math.floor(maxLen / 2);
 let start = Math.max(0, idx - Math.floor(half * 0.6));
 let end = Math.min(clean.length, start + maxLen);
 if (end - start < maxLen && start > 0) start = Math.max(0, end - maxLen);
 const prefix = start > 0 ? '…' : '';
 const suffix = end < clean.length ? '…' : '';
 return prefix + clean.slice(start, end).trim() + suffix;
}
function buildGlobalSearchResults(options = {}) {
 const query = String(options.query == null ? '' : options.query).trim();
 const qLower = query.toLowerCase();
 const qTokens = qLower ? qLower.split(/\s+/).filter(Boolean) : [];
 const filter = ['all', 'rooms', 'messages', 'tasks', 'bots'].includes(options.filter) ? options.filter : 'all';
 const limit = Number.isFinite(options.limit) && options.limit > 0 ? options.limit : 60;
 const roomsList = Array.isArray(options.rooms) ? options.rooms : [];
 const messages = Array.isArray(options.messages) ? options.messages : [];
 const tasks = Array.isArray(options.tasks) ? options.tasks : [];
 const peersList = Array.isArray(options.peers) ? options.peers : [];
 const resolveName = typeof options.resolveName === 'function' ? options.resolveName : (id => String(id || ''));
 const resolveRoomName = typeof options.resolveRoomName === 'function' ? options.resolveRoomName : (rid => String(rid || ''));
 const resolveRoomId = typeof options.resolveRoomId === 'function' ? options.resolveRoomId : (m => String((m && m.room_id) || 'all'));
 const scoreText = hay => {
  if (!qLower) return 1;
  const h = String(hay == null ? '' : hay).toLowerCase();
  if (!h) return -1;
  const exactIdx = h.indexOf(qLower);
  if (exactIdx === 0) return 1400 - h.length * 0.01;
  if (exactIdx > 0) return 1000 - Math.min(exactIdx, 300) - h.length * 0.01;
  if (qTokens.length > 1 && qTokens.every(tok => h.includes(tok))) return 780 - h.length * 0.01;
  return -1;
 };
 const roomHits = [];
 const seenRoomIds = new Set();
 for (const r of roomsList) {
  if (!r) continue;
  const roomId = String(r.id ?? r.roomId ?? r.room_id ?? '').trim();
  if (!roomId || seenRoomIds.has(roomId)) continue;
  seenRoomIds.add(roomId);
  const title = String(r.name || r.title || resolveRoomName(roomId) || roomId).trim() || roomId;
  const memberIds = [];
  const memberNames = [];
  const seenMemberName = new Set();
  const pushMemberName = val => {
   const s = String(val || '').trim();
   if (!s) return;
   const lk = s.toLowerCase();
   if (seenMemberName.has(lk)) return;
   seenMemberName.add(lk);
   memberNames.push(s);
  };
  if (Array.isArray(r.memberAliases)) {
   for (const alias of r.memberAliases) pushMemberName(alias);
  }
  if (Array.isArray(r.memberNames)) {
   for (const alias of r.memberNames) pushMemberName(alias);
  }
  if (Array.isArray(r.members)) {
   for (const m of r.members) {
    if (!m) continue;
    if (typeof m === 'string') {
     memberIds.push(m);
     pushMemberName(resolveName(m) || m);
    } else if (typeof m === 'object') {
     const mid = String(m.id || '').trim();
     if (mid) memberIds.push(mid);
     pushMemberName(m.alias || m.name || (mid ? resolveName(mid) : ''));
    }
   }
  }
  const explicitSub = String(r.subtitle || '').trim();
  const membersSummary = memberNames.join(', ');
  const subParts = [];
  if (explicitSub) subParts.push(explicitSub);
  else if (membersSummary) subParts.push(membersSummary);
  if (roomId && roomId.toLowerCase() !== title.toLowerCase() && !subParts.join(' ').toLowerCase().includes(roomId.toLowerCase())) {
   subParts.push(roomId);
  }
  const rawSubtitle = subParts.join(' · ');
  const hay = [title, roomId, membersSummary, memberIds.join(' '), explicitSub, String(r.kind || r.type || '')].filter(Boolean).join(' ');
  const sc = scoreText(hay);
  if (sc < 0) continue;
  const titleBoost = qLower && scoreText(title) >= 0 ? 35 : 0;
  const subtitleText = buildHighlightSnippet(rawSubtitle, query, 140);
  roomHits.push({
   type: 'room',
   id: 'room:' + roomId,
   roomId,
   roomKind: String(r.kind || r.type || ''),
   title,
   subtitle: subtitleText,
   snippet: subtitleText,
   sentAt: String(r.lastSentAt || r.sent_at || ''),
   score: sc + titleBoost + (r.pinned ? 20 : 0),
  });
 }
 const msgHits = [];
 const seenMsgIds = new Set();
 for (const m of messages) {
  if (!m) continue;
  const mid = m.id != null ? String(m.id) : '';
  if (mid && seenMsgIds.has(mid)) continue;
  if (mid) seenMsgIds.add(mid);
  const body = String(m.text || '').trim();
  if (!body) continue;
  const roomId = resolveRoomId(m) || 'all';
  const roomName = resolveRoomName(roomId);
  const senderName = resolveName(m.from_id, m.from_alias);
  const hay = body + ' ' + senderName + ' ' + roomName;
  const sc = scoreText(hay);
  if (sc < 0) continue;
  const ts = Date.parse(m.sent_at || '') || 0;
  msgHits.push({
   type: 'messages',
   id: 'msg:' + (mid || String(msgHits.length)),
   msgId: m.id,
   roomId,
   title: senderName + (roomName ? (' · ' + roomName) : ''),
   snippet: buildHighlightSnippet(body, query, 140),
   sentAt: String(m.sent_at || ''),
   score: sc + (ts ? Math.min(ts / 1e13, 5) : 0),
  });
 }
 const taskHits = [];
 for (const tk of tasks) {
  if (!tk) continue;
  const assignees = Array.isArray(tk.assignees) ? tk.assignees.map(id => resolveName(id)).filter(Boolean) : [];
  const titleStr = '#' + String(tk.id ?? '') + ' ' + String(tk.title || '');
  const descStr = String(tk.description || tk.latest_update || '');
  const hay = titleStr + ' ' + descStr + ' ' + assignees.join(' ') + ' ' + String(tk.status || '') + ' ' + String(tk.priority || '');
  const sc = scoreText(hay);
  if (sc < 0) continue;
  taskHits.push({
   type: 'tasks',
   id: 'task:' + String(tk.id ?? taskHits.length),
   taskId: tk.id,
   status: String(tk.status || 'queued'),
   priority: String(tk.priority || 'normal'),
   title: titleStr.trim(),
   snippet: buildHighlightSnippet(descStr || assignees.join(', '), query, 140),
   sentAt: String(tk.updated_at || tk.created_at || ''),
   score: sc + (tk.priority === 'high' ? 40 : 0),
  });
 }
 const botHits = [];
 for (const p of peersList) {
  if (!p || !p.id) continue;
  const name = resolveName(p.id, p.alias) || String(p.alias || p.id);
  const hay = name + ' ' + String(p.id) + ' ' + String(p.role || '') + ' ' + String(p.summary || '') + ' ' + String(p.kind || '');
  const sc = scoreText(hay);
  if (sc < 0) continue;
  botHits.push({
   type: 'bots',
   id: 'bot:' + String(p.id),
   peerId: String(p.id),
   role: String(p.role || ''),
   kind: String(p.kind || ''),
   title: name,
   snippet: buildHighlightSnippet([p.role, p.summary].filter(Boolean).join(' · '), query, 140),
   sentAt: '',
   score: sc + (p.online ? 25 : 0),
  });
 }
 const byScore = (a, b) => b.score - a.score;
 roomHits.sort(byScore);
 msgHits.sort(byScore);
 taskHits.sort(byScore);
 botHits.sort(byScore);
 const counts = {
  all: roomHits.length + msgHits.length + taskHits.length + botHits.length,
  rooms: roomHits.length,
  messages: msgHits.length,
  tasks: taskHits.length,
  bots: botHits.length,
 };
 let items;
 if (filter === 'rooms') items = roomHits.slice(0, limit);
 else if (filter === 'messages') items = msgHits.slice(0, limit);
 else if (filter === 'tasks') items = taskHits.slice(0, limit);
 else if (filter === 'bots') items = botHits.slice(0, limit);
 else items = [...roomHits, ...botHits, ...taskHits, ...msgHits].sort(byScore).slice(0, limit);
 return { counts, items };
}
function computeBoardAnalytics(tasks, resolveName) {
 const list = Array.isArray(tasks) ? tasks : [];
 const nameOf = typeof resolveName === 'function' ? resolveName : (id => String(id || ''));
 const counts = { queued: 0, in_progress: 0, review: 0, done: 0 };
 let highActiveCount = 0;
 const botMap = new Map();
 for (const tk of list) {
  if (!tk) continue;
  const st = Object.prototype.hasOwnProperty.call(counts, tk.status) ? tk.status : 'queued';
  counts[st] += 1;
  const isDone = st === 'done';
  if (!isDone && String(tk.priority || '').toLowerCase() === 'high') highActiveCount += 1;
  const assignees = Array.isArray(tk.assignees) ? tk.assignees.filter(Boolean) : [];
  for (const rawId of assignees) {
   const pid = String(rawId);
   const entry = botMap.get(pid) || { peerId: pid, label: nameOf(pid) || pid, activeCount: 0, totalCount: 0 };
   entry.totalCount += 1;
   if (!isDone) entry.activeCount += 1;
   botMap.set(pid, entry);
  }
 }
 const total = list.length;
 const completionRate = total > 0 ? Math.round((counts.done / total) * 100) : 0;
 const segments = ['queued', 'in_progress', 'review', 'done'].map(status => ({
  status,
  count: counts[status],
  pct: total > 0 ? Number(((counts[status] / total) * 100).toFixed(1)) : 0,
 }));
 const workloadAll = [...botMap.values()]
  .filter(w => w.activeCount > 0)
  .sort((a, b) => (b.activeCount - a.activeCount) || (b.totalCount - a.totalCount) || a.label.localeCompare(b.label));
 const maxActive = workloadAll.length ? workloadAll[0].activeCount : 0;
 const workload = workloadAll.slice(0, 8).map(w => ({
  ...w,
  ratio: maxActive > 0 ? Number((w.activeCount / maxActive).toFixed(4)) : 0,
 }));
 return {
  total,
  queued: counts.queued,
  in_progress: counts.in_progress,
  review: counts.review,
  done: counts.done,
  completionRate,
  highActiveCount,
  segments,
  workload,
 };
}
function resolveBoardAnalyticsOpen(storedVal, taskCount) {
 if (storedVal === '1' || storedVal === 'true' || storedVal === true) return true;
 if (storedVal === '0' || storedVal === 'false' || storedVal === false) return false;
 return Number(taskCount || 0) > 0;
}
function resolveBoardAnalyticsOpenMobile(storedVal) {
 // Mobile keeps its own explicit preference; default (unset) is collapsed,
 // regardless of the desktop peers_bridge.boardAnalyticsOpen value.
 return storedVal === '1' || storedVal === 'true' || storedVal === true;
}
function formatTasksAsMarkdown(tasks, opts = {}) {
 const list = Array.isArray(tasks) ? tasks : [];
 const nameOf = typeof opts.resolveName === 'function' ? opts.resolveName : (id => String(id || ''));
 const langCode = opts.lang === 'en' ? 'en' : 'ko';
 const sections = [
  { id: 'in_progress', heading: langCode === 'en' ? 'In Progress' : '진행 중' },
  { id: 'review', heading: langCode === 'en' ? 'Review' : '확인 필요' },
  { id: 'queued', heading: langCode === 'en' ? 'Queued' : '대기' },
  { id: 'done', heading: langCode === 'en' ? 'Done' : '완료' },
 ];
 const lines = ['# ' + (langCode === 'en' ? 'Task Board Export' : '업무 현황판 내보내기') + ' (' + list.length + ')'];
 for (const sec of sections) {
  const group = list.filter(tk => tk && (tk.status || 'queued') === sec.id);
  if (!group.length) continue;
  lines.push('', '## ' + sec.heading + ' (' + group.length + ')');
  for (const tk of group) {
   const check = sec.id === 'done' ? '[x]' : '[ ]';
   const prio = String(tk.priority || '').toLowerCase() === 'high' ? ' [HIGH]' : '';
   const assignees = Array.isArray(tk.assignees) && tk.assignees.length
    ? (' — ' + tk.assignees.map(id => '@' + nameOf(id)).join(', '))
    : '';
   const idPrefix = tk.id != null ? ('#' + String(tk.id) + ' ') : '';
   lines.push('- ' + check + ' ' + idPrefix + String(tk.title || '').replace(/\s+/g, ' ').trim() + prio + assignees);
  }
 }
 return lines.join('\n') + '\n';
}
function csvEscapeField(value) {
 const str = value == null ? '' : String(value);
 if (/[",\r\n]/.test(str)) {
  return '"' + str.replace(/"/g, '""') + '"';
 }
 return str;
}
function formatTasksAsCsv(tasks, opts = {}) {
 const list = Array.isArray(tasks) ? tasks : [];
 const nameOf = typeof opts.resolveName === 'function' ? opts.resolveName : (id => String(id || ''));
 const headers = ['ID', 'Title', 'Status', 'Priority', 'Assignees', 'Description', 'Latest Update', 'Created At', 'Updated At'];
 const rows = [headers.map(csvEscapeField).join(',')];
 for (const tk of list) {
  if (!tk) continue;
  const assignees = Array.isArray(tk.assignees) ? tk.assignees.map(id => nameOf(id)).filter(Boolean).join('; ') : '';
  rows.push([
   tk.id ?? '',
   tk.title ?? '',
   tk.status ?? 'queued',
   tk.priority ?? 'normal',
   assignees,
   tk.description ?? '',
   tk.latest_update ?? '',
   tk.created_at ?? '',
   tk.updated_at ?? '',
  ].map(csvEscapeField).join(','));
 }
 return '\uFEFF' + rows.join('\r\n') + '\r\n';
}
function formatTasksAsJson(tasks, opts = {}) {
 const list = Array.isArray(tasks) ? tasks : [];
 const nameOf = typeof opts.resolveName === 'function' ? opts.resolveName : (id => String(id || ''));
 const normalized = list.filter(Boolean).map(tk => ({
  id: tk.id ?? null,
  title: String(tk.title || ''),
  status: String(tk.status || 'queued'),
  priority: String(tk.priority || 'normal'),
  assignees: Array.isArray(tk.assignees) ? tk.assignees.map(id => ({ id: String(id), name: nameOf(id) })) : [],
  description: String(tk.description || ''),
  latest_update: String(tk.latest_update || ''),
  created_at: tk.created_at || null,
  updated_at: tk.updated_at || null,
 }));
 return JSON.stringify({
  exported_at: opts.exportedAt || new Date().toISOString(),
  count: normalized.length,
  tasks: normalized,
 }, null, 2) + '\n';
}
function buildReplyThreadsIndex(timeline) {
 const items = Array.isArray(timeline) ? timeline : [];
 const idToCanon = new Map();
 const itemByCanon = new Map();
 const collectItemIds = it => {
  const out = [];
  if (!it) return out;
  if (it.id != null) out.push(String(it.id));
  if (Array.isArray(it.ids)) {
   for (const rawId of it.ids) {
    if (rawId != null) {
     const s = String(rawId);
     if (!out.includes(s)) out.push(s);
    }
   }
  }
  return out;
 };
 for (const it of items) {
  const itemIds = collectItemIds(it);
  if (!itemIds.length) continue;
  let canon = '';
  for (const rid of itemIds) {
   if (idToCanon.has(rid)) { canon = idToCanon.get(rid); break; }
  }
  if (!canon) canon = itemIds[0];
  if (!itemByCanon.has(canon)) itemByCanon.set(canon, it);
  for (const rid of itemIds) {
   idToCanon.set(rid, canon);
  }
 }
 const byRootId = Object.create(null);
 const seenPerRoot = new Map();
 for (const it of items) {
  if (!it) continue;
  const parentRaw = it.replyToId != null ? it.replyToId : (it.reply_to_id != null ? it.reply_to_id : null);
  const parentNum = Number(parentRaw);
  if (!Number.isFinite(parentNum) || parentNum <= 0) continue;
  const parentCanon = idToCanon.get(String(parentNum)) || String(parentNum);
  const itemIds = collectItemIds(it);
  if (itemIds.some(rid => (idToCanon.get(rid) || rid) === parentCanon)) continue;
  let seenReplyIds = seenPerRoot.get(parentCanon);
  if (!seenReplyIds) {
   seenReplyIds = new Set();
   seenPerRoot.set(parentCanon, seenReplyIds);
  }
  if (itemIds.length) {
   if (itemIds.some(rid => seenReplyIds.has(rid))) {
    for (const rid of itemIds) seenReplyIds.add(rid);
    continue;
   }
   for (const rid of itemIds) seenReplyIds.add(rid);
  } else {
   const fallbackKey = 'noid:' + String(it.fromId || it.from_id || '') + '|' + String(it.sent_at || '') + '|' + String(it.text || '');
   if (seenReplyIds.has(fallbackKey)) continue;
   seenReplyIds.add(fallbackKey);
  }
  if (!byRootId[parentCanon]) byRootId[parentCanon] = [];
  byRootId[parentCanon].push(it);
 }
 const counts = Object.create(null);
 const latestByRootId = Object.create(null);
 const sigParts = [];
 const sortedRoots = Object.keys(byRootId).sort((a, b) => (Number(a) || 0) - (Number(b) || 0));
 for (const rootId of sortedRoots) {
  const replies = byRootId[rootId];
  replies.sort((a, b) => {
   const ta = Number.isFinite(a.stamp) ? a.stamp : (Date.parse(a.sent_at || '') || 0);
   const tb = Number.isFinite(b.stamp) ? b.stamp : (Date.parse(b.sent_at || '') || 0);
   if (ta !== tb) return ta - tb;
   return (Number(a.id) || 0) - (Number(b.id) || 0);
  });
  counts[rootId] = replies.length;
  const last = replies[replies.length - 1];
  latestByRootId[rootId] = last && last.id != null ? String(last.id) : '';
  sigParts.push(rootId + ':' + replies.length + ':' + latestByRootId[rootId]);
 }
 const resolveKey = target => {
  if (target == null) return '';
  if (typeof target === 'object') {
   if (target.id != null && idToCanon.has(String(target.id))) return idToCanon.get(String(target.id));
   if (Array.isArray(target.ids)) {
    for (const rid of target.ids) {
     if (rid != null && idToCanon.has(String(rid))) return idToCanon.get(String(rid));
    }
   }
   return target.id != null ? String(target.id) : '';
  }
  const k = String(target);
  return idToCanon.get(k) || k;
 };
 return {
  byRootId,
  counts,
  latestByRootId,
  sig: sigParts.join(','),
  getRootItem(target) { return itemByCanon.get(resolveKey(target)) || null; },
  getCount(target) { const k = resolveKey(target); return k && counts[k] ? counts[k] : 0; },
  getReplies(target) { const k = resolveKey(target); return (k && byRootId[k]) ? byRootId[k] : []; },
  getLatestReplyId(target) { const k = resolveKey(target); return (k && latestByRootId[k]) ? latestByRootId[k] : ''; },
 };
}
function normalizeReducedMotion(val) {
 return val === true || val === '1' || String(val || '').toLowerCase() === 'true';
}
function createReducedMotionStore(storage, key = 'peers_bridge.reducedMotion') {
 return {
  get() {
   try { return normalizeReducedMotion(storage && storage.getItem(key)); } catch { return false; }
  },
  set(on) {
   const next = Boolean(on);
   try { if (storage) storage.setItem(key, next ? '1' : '0'); } catch {}
   return next;
  },
  toggle() { return this.set(!this.get()); },
 };
}
// --- End R3 UX Pure Helpers ---
// --- R4 UX Pure Helpers ---
const R4_CANONICAL_STATUSES = ['queued', 'in_progress', 'review', 'done'];
const R4_CANONICAL_PRIORITIES = ['high', 'normal', 'low'];

function normalizeTaskStatusCanonical(status) {
 const s = String(status || '').trim().toLowerCase();
 if (s === 'todo') return 'queued';
 return R4_CANONICAL_STATUSES.includes(s) ? s : 'queued';
}

function normalizeTaskPriorityCanonical(priority) {
 const p = String(priority || '').trim().toLowerCase();
 if (p === 'medium') return 'normal';
 return R4_CANONICAL_PRIORITIES.includes(p) ? p : 'normal';
}

function normalizeBoardGroupBy(val) {
 const m = String(val || '').trim().toLowerCase();
 return (m === 'priority' || m === 'assignee') ? m : 'status';
}

function groupBoardTasksBySwimlane(tasks, mode = 'status', peersList = []) {
 const groupMode = normalizeBoardGroupBy(mode);
 const list = Array.isArray(tasks) ? tasks.filter(Boolean) : [];
 const peerArr = Array.isArray(peersList) ? peersList.filter(Boolean) : [];
 const peerOrder = new Map();
 const peerNameMap = new Map();
 peerArr.forEach((p, idx) => {
  const pid = String(p.id || '').trim();
  if (!pid) return;
  peerOrder.set(pid, idx);
  const label = String(p.alias || p.name || pid).trim() || pid;
  peerNameMap.set(pid, label);
 });

 const makeBuckets = items => {
  const byStatus = { queued: [], in_progress: [], review: [], done: [] };
  for (const tk of items) {
   const st = normalizeTaskStatusCanonical(tk.status);
   byStatus[st].push(tk);
  }
  return byStatus;
 };

 if (groupMode === 'status') {
  const meta = {
   queued: { ko: '⏳ 대기', en: '⏳ Queued' },
   in_progress: { ko: '⚡ 진행 중', en: '⚡ In Progress' },
   review: { ko: '👀 확인 필요', en: '👀 Review' },
   done: { ko: '✅ 완료', en: '✅ Done' },
  };
  const buckets = makeBuckets(list);
  return R4_CANONICAL_STATUSES.map(st => ({
   key: st,
   kind: 'status',
   titleKo: meta[st].ko,
   titleEn: meta[st].en,
   count: buckets[st].length,
   tasks: buckets[st],
   byStatus: makeBuckets(buckets[st]),
  }));
 }

 if (groupMode === 'priority') {
  const meta = {
   high: { ko: '🔥 높음', en: '🔥 High Priority' },
   normal: { ko: '● 보통', en: '● Normal Priority' },
   low: { ko: '▽ 낮음', en: '▽ Low Priority' },
  };
  const byPrio = { high: [], normal: [], low: [] };
  for (const tk of list) {
   const pr = normalizeTaskPriorityCanonical(tk.priority);
   byPrio[pr].push(tk);
  }
  const lanes = [];
  for (const pr of R4_CANONICAL_PRIORITIES) {
   if (!byPrio[pr].length) continue;
   lanes.push({
    key: pr,
    kind: 'priority',
    priority: pr,
    titleKo: meta[pr].ko,
    titleEn: meta[pr].en,
    count: byPrio[pr].length,
    tasks: byPrio[pr],
    byStatus: makeBuckets(byPrio[pr]),
   });
  }
  return lanes;
 }

 // assignee mode
 const byAssignee = new Map();
 const unassigned = [];
 for (const tk of list) {
  const assignees = Array.isArray(tk.assignees)
   ? [...new Set(tk.assignees.map(a => String(a || '').trim()).filter(Boolean))]
   : [];
  if (!assignees.length) {
   unassigned.push(tk);
  } else {
   for (const aid of assignees) {
    if (!byAssignee.has(aid)) byAssignee.set(aid, []);
    byAssignee.get(aid).push(tk);
   }
  }
 }
 const sortedIds = [...byAssignee.keys()].sort((a, b) => {
  const oa = peerOrder.has(a) ? peerOrder.get(a) : Number.MAX_SAFE_INTEGER;
  const ob = peerOrder.has(b) ? peerOrder.get(b) : Number.MAX_SAFE_INTEGER;
  if (oa !== ob) return oa - ob;
  return (peerNameMap.get(a) || a).localeCompare(peerNameMap.get(b) || b);
 });
 const lanes = sortedIds.map(aid => {
  const items = byAssignee.get(aid) || [];
  const label = peerNameMap.get(aid) || aid;
  return {
   key: 'assignee:' + aid,
   kind: 'assignee',
   peerId: aid,
   titleKo: '🤖 ' + label,
   titleEn: '🤖 ' + label,
   count: items.length,
   tasks: items,
   byStatus: makeBuckets(items),
  };
 });
 if (unassigned.length) {
  lanes.push({
   key: 'assignee:__unassigned__',
   kind: 'assignee',
   peerId: '',
   titleKo: '👤 미배정',
   titleEn: '👤 Unassigned',
   count: unassigned.length,
   tasks: unassigned,
   byStatus: makeBuckets(unassigned),
  });
 }
 return lanes;
}

function parseMarkdownChecklist(rawText) {
 const str = String(rawText == null ? '' : rawText);
 const lines = str.split(/\r?\n/);
 const items = [];
 let inFence = false;
 let done = 0;
 for (let lineIndex = 0; lineIndex < lines.length; lineIndex++) {
  const line = lines[lineIndex];
  if (/^\s*```/.test(line)) {
   inFence = !inFence;
   continue;
  }
  if (inFence) continue;
  const m = /^(\s*[-*]\s+)\[([ xX])\](?:\s+(.*))?$/.exec(line);
  if (!m) continue;
  const checked = m[2].toLowerCase() === 'x';
  if (checked) done += 1;
  items.push({
   index: items.length,
   lineIndex,
   checked,
   text: String(m[3] || '').trim(),
  });
 }
 const total = items.length;
 return {
  items,
  done,
  total,
  ratio: total > 0 ? done / total : 0,
 };
}

function toggleMarkdownChecklistItem(rawText, targetIndex) {
 const str = String(rawText == null ? '' : rawText);
 const idx = Number(targetIndex);
 if (!Number.isInteger(idx) || idx < 0) return str;
 const eol = str.includes('\r\n') ? '\r\n' : '\n';
 const lines = str.split(/\r?\n/);
 let inFence = false;
 let seen = 0;
 let changed = false;
 for (let i = 0; i < lines.length; i++) {
  const line = lines[i];
  if (/^\s*```/.test(line)) {
   inFence = !inFence;
   continue;
  }
  if (inFence) continue;
  const m = /^(\s*[-*]\s+)\[([ xX])\]((?:\s+.*)?)$/.exec(line);
  if (!m) continue;
  if (seen === idx) {
   const nextMark = m[2].toLowerCase() === 'x' ? ' ' : 'x';
   lines[i] = m[1] + '[' + nextMark + ']' + (m[3] || '');
   changed = true;
   break;
  }
  seen += 1;
 }
 return changed ? lines.join(eol) : str;
}

function appendMarkdownChecklistItem(rawText, label) {
 const cleanLabel = String(label == null ? '' : label).replace(/\r?\n/g, ' ').trim();
 const base = String(rawText == null ? '' : rawText);
 if (!cleanLabel) return base;
 const trimmed = base.replace(/\s+$/, '');
 const line = '- [ ] ' + cleanLabel;
 return trimmed ? (trimmed + '\n' + line) : line;
}

function normalizeMessengerSplitMode(val) {
 const m = String(val || '').trim().toLowerCase();
 return (m === 'board' || m === 'room') ? m : 'off';
}

function nextMessengerSplitMode(cur) {
 const m = normalizeMessengerSplitMode(cur);
 if (m === 'off') return 'board';
 if (m === 'board') return 'room';
 return 'off';
}

function isSafeGalleryUrl(rawUrl) {
 const u = String(rawUrl == null ? '' : rawUrl).trim();
 if (!u) return false;
 if (u.startsWith('/')) return !u.startsWith('//');
 try {
  const parsed = new URL(u);
  const proto = parsed.protocol.toLowerCase();
  return proto === 'http:' || proto === 'https:';
 } catch {
  return false;
 }
}

function trimExtractedUrlPunct(rawUrl) {
 let u = String(rawUrl || '');
 while (u.length) {
  const last = u[u.length - 1];
  if (/[.,;:!?'"`>\]}]/.test(last)) {
   u = u.slice(0, -1);
   continue;
  }
  if (last === ')') {
   const opens = (u.match(/\(/g) || []).length;
   const closes = (u.match(/\)/g) || []).length;
   if (closes > opens) {
    u = u.slice(0, -1);
    continue;
   }
  }
  break;
 }
 return u;
}

function extractRoomGalleryItems(messages, opts = {}) {
 const list = Array.isArray(messages) ? messages : [];
 const buildAttUrl = typeof opts.buildAttachmentUrl === 'function'
  ? opts.buildAttachmentUrl
  : ((att, inline) => {
   if (att && att.url) return String(att.url);
   if (att && att.id) return '/api/attachments/' + encodeURIComponent(String(att.id)) + (inline ? '?inline=1' : '');
   return '';
  });
 const resolveSender = typeof opts.resolveSender === 'function'
  ? opts.resolveSender
  : (msg => String(msg.senderName || msg.fromAlias || msg.from_alias || msg.fromId || msg.from_id || '').trim());

 const byKey = new Map();
 const upsert = entry => {
  const existing = byKey.get(entry.key);
  if (!existing || entry.stamp > existing.stamp || (entry.stamp === existing.stamp && entry.msgIdNum > existing.msgIdNum)) {
   byKey.set(entry.key, entry);
  }
 };

 for (const msg of list) {
  if (!msg || typeof msg !== 'object') continue;
  const msgId = msg.id != null ? String(msg.id) : '';
  const msgIdNum = Number(msg.id) || 0;
  const sentAt = String(msg.sent_at || msg.sentAt || '');
  const stamp = Number.isFinite(msg.stamp) ? Number(msg.stamp) : (Date.parse(sentAt) || 0);
  const senderId = String(msg.fromId || msg.from_id || '');
  const senderName = resolveSender(msg) || senderId;

  const atts = Array.isArray(msg.attachments) ? msg.attachments : [];
  for (const att of atts) {
   if (!att || typeof att !== 'object') continue;
   const url = String(att.url || buildAttUrl(att, false) || '').trim();
   const inlineUrl = String(att.inlineUrl || buildAttUrl(att, true) || url).trim();
   if (!isSafeGalleryUrl(url)) continue;
   const safeInline = isSafeGalleryUrl(inlineUrl) ? inlineUrl : url;
   const label = String(att.name || att.filename || att.id || 'file').trim() || 'file';
   const mime = String(att.mime || '').toLowerCase();
   const isImg = mime.startsWith('image/') || /\.(?:png|jpe?g|gif|webp|avif|bmp|svg)$/i.test(label);
   const isVid = mime.startsWith('video/') || /\.(?:mp4|webm|mov|m4v|ogv)$/i.test(label);
   const isAud = mime.startsWith('audio/') || /\.(?:mp3|m4a|wav|ogg|aac|flac)$/i.test(label);
   const mediaKind = isImg ? 'image' : (isVid ? 'video' : (isAud ? 'audio' : 'file'));
   const key = 'att:' + String(att.id || url);
   upsert({
    key,
    category: 'files',
    mediaKind,
    url,
    inlineUrl: safeInline,
    label,
    mime,
    size: Number(att.size) || 0,
    host: '',
    msgId,
    msgIdNum,
    senderId,
    senderName,
    sentAt,
    stamp,
   });
  }

  const bodyText = String(msg.text || '');
  if (bodyText) {
   const urlRe = /https?:\/\/[^\s<>'"`]+/gi;
   let m;
   while ((m = urlRe.exec(bodyText)) !== null) {
    const cleanUrl = trimExtractedUrlPunct(m[0]);
    if (!isSafeGalleryUrl(cleanUrl)) continue;
    let host = '';
    try { host = new URL(cleanUrl).hostname; } catch {}
    upsert({
     key: 'url:' + cleanUrl,
     category: 'links',
     mediaKind: 'link',
     url: cleanUrl,
     inlineUrl: cleanUrl,
     label: cleanUrl,
     mime: '',
     size: 0,
     host,
     msgId,
     msgIdNum,
     senderId,
     senderName,
     sentAt,
     stamp,
    });
   }
  }
 }

 const items = [...byKey.values()].sort((a, b) => (b.stamp - a.stamp) || (b.msgIdNum - a.msgIdNum));
 let files = 0, links = 0;
 for (const it of items) {
  if (it.category === 'files') files += 1;
  else if (it.category === 'links') links += 1;
 }
 return {
  items,
  counts: { all: items.length, files, links },
 };
}

function codeArtifactExtForLang(lang) {
 const l = String(lang || '').trim().toLowerCase();
 const map = {
  py: 'py', python: 'py',
  js: 'js', javascript: 'js', mjs: 'js', cjs: 'js', jsx: 'js',
  ts: 'ts', typescript: 'ts', tsx: 'ts',
  dart: 'dart',
  json: 'json', jsonc: 'json',
  md: 'md', markdown: 'md',
  mermaid: 'mmd', mmd: 'mmd',
  svg: 'svg',
  html: 'html', htm: 'html',
  css: 'css', scss: 'css',
  sh: 'sh', bash: 'sh', zsh: 'sh', shell: 'sh',
  sql: 'sql',
  yml: 'yml', yaml: 'yml',
 };
 return map[l] || 'txt';
}

function buildCodeArtifactMeta(source, lang = 'code', kind = 'code') {
 const normalized = String(source == null ? '' : source).replace(/\r\n?/g, '\n');
 const normKind = (kind === 'mermaid' || kind === 'svg') ? kind : 'code';
 const normLang = String(lang || (normKind !== 'code' ? normKind : 'code')).trim().toLowerCase() || 'code';
 const lines = normalized === '' ? [] : normalized.split('\n');
 const ext = codeArtifactExtForLang(normKind === 'mermaid' ? 'mermaid' : (normKind === 'svg' ? 'svg' : normLang));
 const safeSlug = normLang.replace(/[^a-z0-9_-]+/g, '') || 'code';
 return {
  kind: normKind,
  lang: normLang,
  lineCount: lines.length,
  charCount: normalized.length,
  ext,
  filename: 'artifact-' + safeSlug + '.' + ext,
  lines,
 };
}
// --- End R4 UX Pure Helpers ---
