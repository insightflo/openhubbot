// --- Stage 4 PR-2: Home three-axis strip (Chat / Board / Schedule) ---
// Purpose: give the home topology surface one visible strip for the three main
// spaces, without touching the header `.top-actions` or its permanent hide
// rules. The strip is injected right after `.canvas-head`.
// Flow: init on DOM ready -> mirror the legacy header badges, <html lang> and
// <body class> through MutationObserver (no polling).
// Connections: $ (module 00); setBoardMode (40) and setScheduleMode (88) are
// looked up only at click time, because this module loads before them.
// Edit notes: keep DOM writes guarded (unchanged value = no write) so the
// observers never feed themselves; do not read later modules' let/const state
// during init (temporal dead zone).
const HOME_AXIS_ITEMS = [
 { key: 'chat', id: 'homeAxisChat', legacyId: 'openMessenger', badgeId: 'messengerUnread', cls: 'home-axis-btn chat-launch', ko: '대화방', en: 'Chat', modeClass: '' },
 { key: 'board', id: 'homeAxisBoard', legacyId: 'toggleBoard', badgeId: 'boardReviewBadge', cls: 'home-axis-btn', ko: '현황판', en: 'Board', modeClass: 'board-mode' },
 { key: 'schedule', id: 'homeAxisSchedule', legacyId: 'toggleSchedule', badgeId: 'schedulePendingBadge', cls: 'home-axis-btn', ko: '일정', en: 'Schedule', modeClass: 'schedule-mode' },
];

function homeAxisIsEnglish() {
 return String((document.documentElement || {}).lang || '').toLowerCase() === 'en';
}
function homeAxisSetAttr(node, name, value) {
 if (node && node.getAttribute(name) !== value) node.setAttribute(name, value);
}
function homeAxisSetText(node, value) {
 if (node && node.textContent !== value) node.textContent = value;
}

// Re-derives every label, count and pressed state from the current DOM.
function syncHomeAxis() {
 const en = homeAxisIsEnglish();
 const nav = $('homeAxisStrip');
 if (!nav) return;
 homeAxisSetAttr(nav, 'aria-label', en ? 'Chat, board and schedule' : '대화방, 현황판, 일정 바로가기');
 for (const item of HOME_AXIS_ITEMS) {
  const btn = $(item.id);
  const label = $(item.id + 'Label');
  const count = $(item.id + 'Count');
  if (!btn || !label || !count) continue;
  const source = $(item.badgeId);
  const value = source && !source.hidden ? String(source.textContent || '').trim() : '';
  const shown = value !== '' && value !== '0';
  const name = en ? item.en : item.ko;
  homeAxisSetText(label, name);
  homeAxisSetText(count, shown ? value : '');
  if (count.hidden !== !shown) count.hidden = !shown;
  // aria-label replaces the button content, so it has to carry the count too.
  homeAxisSetAttr(btn, 'aria-label', shown ? name + (en ? ', ' + value + ' need attention' : ', 확인 필요 ' + value + '건') : name);
  if (item.modeClass) {
   homeAxisSetAttr(btn, 'aria-pressed', String(Boolean(document.body && document.body.classList.contains(item.modeClass))));
  }
 }
}

function openHomeAxis(key) {
 const item = HOME_AXIS_ITEMS.find(entry => entry.key === key);
 if (!item) return;
 if (key === 'board' && typeof setBoardMode === 'function') setBoardMode(true);
 else if (key === 'schedule' && typeof setScheduleMode === 'function') setScheduleMode(true);
 else $(item.legacyId)?.click();
}

function buildHomeAxisStrip() {
 const nav = document.createElement('nav');
 nav.id = 'homeAxisStrip';
 nav.className = 'home-axis-strip';
 nav.setAttribute('role', 'group');
 for (const item of HOME_AXIS_ITEMS) {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.id = item.id;
  btn.className = item.cls;
  btn.setAttribute('data-home-axis', item.key);
  if (!item.modeClass) btn.setAttribute('aria-haspopup', 'dialog');
  const label = document.createElement('span');
  label.id = item.id + 'Label';
  const count = document.createElement('span');
  count.id = item.id + 'Count';
  count.className = 'home-axis-cnt';
  count.hidden = true;
  btn.append(label, count);
  nav.append(btn);
 }
 nav.addEventListener('click', event => {
  const btn = event.target && event.target.closest ? event.target.closest('[data-home-axis]') : null;
  if (btn) openHomeAxis(btn.getAttribute('data-home-axis'));
 });
 return nav;
}

function initHomeAxis() {
 if ($('homeAxisStrip')) return;
 const head = document.querySelector('.canvas > .canvas-head');
 if (!head) return;
 head.after(buildHomeAxisStrip());
 syncHomeAxis();
 if (typeof MutationObserver === 'undefined') return;
 const observer = new MutationObserver(syncHomeAxis);
 for (const item of HOME_AXIS_ITEMS) {
  const source = $(item.badgeId);
  if (source) observer.observe(source, { childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ['hidden'] });
 }
 observer.observe(document.documentElement, { attributes: true, attributeFilter: ['lang'] });
 observer.observe(document.body, { attributes: true, attributeFilter: ['class'] });
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initHomeAxis);
else initHomeAxis();
