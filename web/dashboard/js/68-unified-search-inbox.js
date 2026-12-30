// --- W3 PR-7b: Unified Search & 4-Tab Inbox Switcher ---
// Additive module: injects one compact tab switcher bar into the command
// palette, global search, CEO inbox drawer, activity feed dialog, today
// overview dialog, and shared states drawer so the search surfaces
// (Commands / Global search / In this room) and the inbox surfaces
// (Approvals inbox / Activity feed / Today summary / Shared progress) stay a
// single tab apart. It only reads the public open/close hooks of the host
// modules (zero host edits) and syncs through MutationObservers only (no
// polling timers).
const OSI_SEARCH_TARGETS = ['cmd', 'global', 'room'];
const OSI_INBOX_TARGETS = ['inbox', 'activity', 'today', 'shared'];
const OSI_SEARCH_LABELS = { cmd: ['명령', 'Commands'], global: ['전체 검색', 'Global search'], room: ['방 내 검색', 'In this room'] };
const OSI_INBOX_LABELS = { inbox: ['승인·막힘 인박스', 'Approvals inbox'], activity: ['활동 피드', 'Activity feed'], today: ['오늘 요약', 'Today summary'], shared: ['공유 진척·결정', 'Shared progress'] };
const OSI_SEARCH_CONTROLS = { cmd: 'cmdPaletteDialog', global: 'globalSearchDialog', room: 'ktmRoomSearchBar' };
const OSI_INBOX_CONTROLS = { inbox: 'ceoInboxDrawer', activity: 'activityFeedDialog', today: 'todayOverviewDialog', shared: 'sharedStatesDrawer' };
// Only these inbox tabs get a live count pill; the today summary surface has
// no badge of its own (its #todayOverviewExportBtn briefing action already
// lives in the dialog header), so its tab stays a plain label.
const OSI_COUNT_SOURCES = { inbox: 'ceoInboxBadge', activity: 'activityFeedCount', shared: 'sharedStatesBadge' };
const osiSearchBars = [];
const osiInboxBars = [];
const osiTabOwners = new Map();
let osiLastSearchTarget = 'cmd';
let osiLastInboxTarget = 'inbox';

function osiIsEnglish() {
 try { return String((document.documentElement || {}).lang || '').toLowerCase() === 'en'; } catch { return false; }
}
function osiT(ko, en) { return osiIsEnglish() ? en : ko; }
function osiKbdHint(target) {
 let macLike = false;
 try { macLike = /mac|iphone|ipad|ipod/i.test(String((navigator || {}).platform || '')); } catch {}
 const keys = { cmd: ['⌘K', 'Ctrl+K'], global: ['⌘⇧F', 'Ctrl+Shift+F'], room: ['⌘F', 'Ctrl+F'] };
 return (keys[target] || keys.cmd)[macLike ? 0 : 1];
}
function osiSearchInputFor(target) { return $(target === 'cmd' ? 'cmdPaletteInput' : target === 'global' ? 'globalSearchInput' : target === 'room' ? 'ktmRoomSearchInput' : '') || null; }
function osiCurrentSearchTarget() {
 const gsDlg = $('globalSearchDialog'), cmdDlg = $('cmdPaletteDialog');
 if (gsDlg && gsDlg.open) return 'global';
 return cmdDlg && cmdDlg.open ? 'cmd' : '';
}
function osiRoomAvailable() { const mDlg = $('messengerDialog'); return Boolean(mDlg && mDlg.open); }
function osiCurrentInboxTarget() {
 const drawer = $('ceoInboxDrawer'), ssDrawer = $('sharedStatesDrawer');
 const todayDlg = $('todayOverviewDialog'), afDlg = $('activityFeedDialog');
 if (drawer && !drawer.hidden) return 'inbox';
 if (ssDrawer && !ssDrawer.hidden) return 'shared';
 if (todayDlg && todayDlg.open) return 'today';
 return afDlg && afDlg.open ? 'activity' : '';
}
function osiCurrentSearchQuery() {
 const input = osiSearchInputFor(osiCurrentSearchTarget());
 return input ? String(input.value || '') : '';
}
// Every DOM write is guarded by an equality check so the observers can never
// feed back into themselves (no infinite MutationObserver loops).
function osiSetAttr(node, name, value) { if (node && node.getAttribute(name) !== value) node.setAttribute(name, value); }
function osiSetText(node, value) { if (node && node.textContent !== value) node.textContent = value; }
function osiSyncSearchSwitcher() {
 const active = osiCurrentSearchTarget();
 if (active) osiLastSearchTarget = active;
 const roomOk = osiRoomAvailable();
 for (const entry of osiSearchBars) {
  if (entry.tabs.room && entry.tabs.room.hidden !== !roomOk) entry.tabs.room.hidden = !roomOk;
  for (const target of OSI_SEARCH_TARGETS) {
   const tab = entry.tabs[target];
   if (!tab) continue;
   osiSetAttr(tab, 'aria-selected', String(target === active));
   osiSetAttr(tab, 'tabindex', target === osiLastSearchTarget ? '0' : '-1');
  }
 }
}
function osiSyncInboxSwitcher() {
 const active = osiCurrentInboxTarget();
 if (active) osiLastInboxTarget = active;
 for (const entry of osiInboxBars) {
  for (const target of OSI_INBOX_TARGETS) {
   const tab = entry.tabs[target];
   if (!tab) continue;
   osiSetAttr(tab, 'aria-selected', String(target === active));
   osiSetAttr(tab, 'tabindex', target === osiLastInboxTarget ? '0' : '-1');
  }
 }
}
function osiSyncInboxCounts() {
 const badge = $('ceoInboxBadge'), afCnt = $('activityFeedCount'), ssBadge = $('sharedStatesBadge');
 const inboxRaw = badge ? String(badge.textContent || '').trim() : '';
 const inboxShown = Boolean(badge && !badge.hidden && inboxRaw !== '' && inboxRaw !== '0');
 const activityRaw = afCnt ? String(afCnt.textContent || '').trim() : '';
 const sharedRaw = ssBadge ? String(ssBadge.textContent || '').trim() : '';
 const sharedShown = Boolean(ssBadge && !ssBadge.hidden && sharedRaw !== '' && sharedRaw !== '0');
 for (const entry of osiInboxBars) {
  const pill = entry.pills.inbox;
  if (pill) {
   osiSetText(pill, inboxShown ? inboxRaw : '');
   if (pill.hidden !== !inboxShown) pill.hidden = !inboxShown;
  }
  osiSetText(entry.pills.activity, activityRaw === '' ? '0' : activityRaw);
  const ssPill = entry.pills.shared;
  if (ssPill) {
   osiSetText(ssPill, sharedShown ? sharedRaw : '');
   if (ssPill.hidden !== !sharedShown) ssPill.hidden = !sharedShown;
  }
 }
}
function syncUnifiedSwitcherLabels() {
 for (const entry of osiSearchBars) {
  for (const target of OSI_SEARCH_TARGETS) osiSetText(entry.labels[target], osiT(OSI_SEARCH_LABELS[target][0], OSI_SEARCH_LABELS[target][1]));
  osiSetAttr(entry.bar, 'aria-label', osiT('검색 전환', 'Switch search'));
 }
 for (const entry of osiInboxBars) {
  for (const target of OSI_INBOX_TARGETS) osiSetText(entry.labels[target], osiT(OSI_INBOX_LABELS[target][0], OSI_INBOX_LABELS[target][1]));
  osiSetAttr(entry.bar, 'aria-label', osiT('인박스 전환', 'Switch inbox'));
 }
}
function osiFireInput(input) {
 if (!input) return;
 try { input.dispatchEvent(new Event('input', { bubbles: true })); } catch {}
}
function osiFocusInputEnd(input) {
 if (!input) return;
 if (typeof input.focus === 'function') input.focus();
 try { const len = String(input.value || '').length; if (typeof input.setSelectionRange === 'function') input.setSelectionRange(len, len); } catch {}
}
function osiApplyQueryAndFocus(input, query) {
 if (!input) return;
 if (query) { input.value = query; osiFireInput(input); }
 osiFocusInputEnd(input);
}
function osiCloseSearchSource() {
 const cmdDlg = $('cmdPaletteDialog'), gsDlg = $('globalSearchDialog');
 if (cmdDlg && cmdDlg.open) { if (typeof closeCommandPalette === 'function') closeCommandPalette(false); else if (typeof cmdDlg.close === 'function') cmdDlg.close(); }
 else if (gsDlg && gsDlg.open) { if (typeof closeGlobalSearch === 'function') closeGlobalSearch(false); else if (typeof gsDlg.close === 'function') gsDlg.close(); }
}
function osiActivateSearchTarget(target) {
 if (target !== 'cmd' && target !== 'global' && target !== 'room') return;
 if (target === 'room') {
  if (!osiRoomAvailable()) return;
  const roomQuery = osiCurrentSearchQuery();
  osiCloseSearchSource();
  if (typeof openKtmRoomSearch === 'function') openKtmRoomSearch();
  else { const bar = $('ktmRoomSearchBar'); if (bar) bar.hidden = false; }
  osiApplyQueryAndFocus($('ktmRoomSearchInput'), roomQuery);
  osiSyncSearchSwitcher();
  return;
 }
 if (osiCurrentSearchTarget() === target) { osiFocusInputEnd(osiSearchInputFor(target)); return; }
 const query = osiCurrentSearchQuery();
 osiCloseSearchSource();
 if (target === 'cmd') { if (typeof openCommandPalette === 'function') openCommandPalette(); else { const dlg = $('cmdPaletteDialog'); if (dlg && !dlg.open && typeof dlg.showModal === 'function') dlg.showModal(); } }
 else { if (typeof openGlobalSearch === 'function') openGlobalSearch(); else { const dlg = $('globalSearchDialog'); if (dlg && !dlg.open && typeof dlg.showModal === 'function') dlg.showModal(); } }
 osiApplyQueryAndFocus(osiSearchInputFor(target), query);
 osiSyncSearchSwitcher();
}
// Close-order safety: always close the current surface with restoreFocus=false
// before opening the target. #ceoInboxDrawer and #sharedStatesDrawer mutually
// close each other inside their own open hooks, so the inbox <-> shared hop is
// idempotent no matter which path fires first.
function osiCloseInboxTarget(target) {
 if (target === 'inbox') { if (typeof closeCeoInboxDrawer === 'function') closeCeoInboxDrawer(false); else { const drawer = $('ceoInboxDrawer'); if (drawer) drawer.hidden = true; } }
 else if (target === 'activity') { if (typeof closeActivityFeedDialog === 'function') closeActivityFeedDialog(false); else { const dlg = $('activityFeedDialog'); if (dlg && dlg.open && typeof dlg.close === 'function') dlg.close(); } }
 else if (target === 'today') { if (typeof closeTodayOverviewDialog === 'function') closeTodayOverviewDialog(false); else { const dlg = $('todayOverviewDialog'); if (dlg && dlg.open && typeof dlg.close === 'function') dlg.close(); } }
 else if (target === 'shared') { if (typeof closeSharedStatesDrawer === 'function') closeSharedStatesDrawer(false); else { const drawer = $('sharedStatesDrawer'); if (drawer) drawer.hidden = true; } }
}
function osiOpenInboxTarget(target) {
 if (target === 'inbox') {
  if (typeof jumpToOverviewDecisions === 'function') { jumpToOverviewDecisions(document.activeElement); return; }
  if (typeof openCeoInboxDrawer === 'function') openCeoInboxDrawer(); else { const drawer = $('ceoInboxDrawer'); if (drawer) drawer.hidden = false; }
 }
 else if (target === 'activity') { if (typeof openActivityFeedDialog === 'function') openActivityFeedDialog(null); else { const dlg = $('activityFeedDialog'); if (dlg && !dlg.open && typeof dlg.showModal === 'function') dlg.showModal(); } }
 else if (target === 'today') { if (typeof openTodayOverviewDialog === 'function') openTodayOverviewDialog(); else { const dlg = $('todayOverviewDialog'); if (dlg && !dlg.open && typeof dlg.showModal === 'function') dlg.showModal(); } }
 else if (target === 'shared') { if (typeof openSharedStatesDrawer === 'function') openSharedStatesDrawer(); else { const drawer = $('sharedStatesDrawer'); if (drawer) drawer.hidden = false; } }
}
function osiActivateInboxTarget(target) {
 if (OSI_INBOX_TARGETS.indexOf(target) < 0) return;
 if (osiCurrentInboxTarget() === target) return;
 const source = osiCurrentInboxTarget();
 if (source) osiCloseInboxTarget(source);
 osiOpenInboxTarget(target);
 osiSyncInboxSwitcher();
 osiSyncInboxCounts();
}
function osiWireTab(tab, kind) {
 tab.addEventListener('click', () => {
  const target = tab.getAttribute('data-osi-target');
  if (kind === 'search') osiActivateSearchTarget(target);
  else osiActivateInboxTarget(target);
 });
 tab.addEventListener('keydown', event => {
  if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
  event.preventDefault();
  event.stopPropagation();
  const entry = osiTabOwners.get(tab);
  if (!entry) return;
  const order = kind === 'search' ? OSI_SEARCH_TARGETS : OSI_INBOX_TARGETS;
  const visible = order.map(tgt => entry.tabs[tgt]).filter(node => node && !node.hidden);
  const idx = visible.indexOf(tab);
  if (idx < 0 || visible.length < 2) return;
  const next = visible[(idx + (event.key === 'ArrowRight' ? 1 : -1) + visible.length) % visible.length];
  if (next && typeof next.focus === 'function') next.focus();
  if (kind === 'search') osiActivateSearchTarget(next.getAttribute('data-osi-target'));
  else osiActivateInboxTarget(next.getAttribute('data-osi-target'));
 });
}
function osiBuildBar(kind) {
 const targets = kind === 'search' ? OSI_SEARCH_TARGETS : OSI_INBOX_TARGETS;
 const controls = kind === 'search' ? OSI_SEARCH_CONTROLS : OSI_INBOX_CONTROLS;
 const entry = { kind, host: null, bar: null, tabs: {}, labels: {}, pills: {} };
 const bar = document.createElement('div');
 bar.className = 'osi-switcher';
 bar.setAttribute('role', 'tablist');
 entry.bar = bar;
 for (const target of targets) {
  const tab = document.createElement('button');
  tab.type = 'button';
  tab.className = 'osi-tab';
  tab.setAttribute('role', 'tab');
  tab.setAttribute('data-osi-target', target);
  tab.setAttribute('aria-selected', 'false');
  tab.setAttribute('tabindex', '-1');
  tab.setAttribute('aria-controls', controls[target]);
  const lbl = document.createElement('span');
  lbl.className = 'osi-lbl';
  tab.append(lbl);
  entry.labels[target] = lbl;
  if (kind === 'search') {
   const kbd = document.createElement('kbd');
   kbd.className = 'osi-kbd';
   kbd.textContent = osiKbdHint(target);
   kbd.setAttribute('aria-hidden', 'true');
   tab.append(kbd);
  } else if (OSI_COUNT_SOURCES[target]) {
   const pill = document.createElement('span');
   pill.className = 'osi-cnt';
   pill.hidden = true;
   tab.append(pill);
   entry.pills[target] = pill;
  }
  entry.tabs[target] = tab;
  osiTabOwners.set(tab, entry);
  osiWireTab(tab, kind);
  bar.append(tab);
 }
 return entry;
}
function osiInsertNode(host, node, refNode) {
 const ref = refNode || (host.firstElementChild != null ? host.firstElementChild : null);
 if (ref && typeof host.insertBefore === 'function') host.insertBefore(node, ref);
 else if (typeof host.append === 'function') host.append(node);
}
function osiInjectSwitcher(host, refNode, kind) {
 if (!host || host.getAttribute('data-osi-switcher')) return false;
 const entry = osiBuildBar(kind);
 entry.host = host;
 osiInsertNode(host, entry.bar, refNode);
 host.setAttribute('data-osi-switcher', kind);
 if (kind === 'search') osiSearchBars.push(entry);
 else osiInboxBars.push(entry);
 return true;
}
function osiObserve(target, options, handler) {
 if (!target || typeof MutationObserver === 'undefined') return;
 try { const observer = new MutationObserver(handler); observer.observe(target, options); } catch {}
}
function initUnifiedSearchInboxSwitchers() {
 osiInjectSwitcher($('cmdPaletteDialog'), null, 'search');
 osiInjectSwitcher($('globalSearchDialog'), null, 'search');
 osiInjectSwitcher($('ceoInboxDrawer'), $('ceoInboxTabs'), 'inbox');
 osiInjectSwitcher($('activityFeedDialog'), $('activityFeedTabs'), 'inbox');
 // #todayOverviewDialog: right below its <header>, above #todayOverviewBody
 // (whose header keeps hosting #todayOverviewExportBtn -> exportExecutiveBriefing).
 osiInjectSwitcher($('todayOverviewDialog'), $('todayOverviewBody'), 'inbox');
 // #sharedStatesDrawer: right below its <header>, above the filter nav.
 osiInjectSwitcher($('sharedStatesDrawer'), $('sharedStatesFilters'), 'inbox');
 syncUnifiedSwitcherLabels();
 osiSyncSearchSwitcher();
 osiSyncInboxSwitcher();
 osiSyncInboxCounts();
 osiObserve($('cmdPaletteDialog'), { attributes: true, attributeFilter: ['open'] }, () => osiSyncSearchSwitcher());
 osiObserve($('globalSearchDialog'), { attributes: true, attributeFilter: ['open'] }, () => osiSyncSearchSwitcher());
 osiObserve($('messengerDialog'), { attributes: true, attributeFilter: ['open'] }, () => osiSyncSearchSwitcher());
 osiObserve($('ceoInboxDrawer'), { attributes: true, attributeFilter: ['hidden', 'class'] }, () => { osiSyncInboxSwitcher(); osiSyncInboxCounts(); });
 osiObserve($('activityFeedDialog'), { attributes: true, attributeFilter: ['open'] }, () => { osiSyncInboxSwitcher(); osiSyncInboxCounts(); });
 osiObserve($('todayOverviewDialog'), { attributes: true, attributeFilter: ['open'] }, () => { osiSyncInboxSwitcher(); osiSyncInboxCounts(); });
 osiObserve($('sharedStatesDrawer'), { attributes: true, attributeFilter: ['hidden', 'class'] }, () => { osiSyncInboxSwitcher(); osiSyncInboxCounts(); });
 osiObserve($('ceoInboxBadge'), { childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ['hidden'] }, () => { osiSyncInboxSwitcher(); osiSyncInboxCounts(); });
 osiObserve($('activityFeedCount'), { childList: true, characterData: true, subtree: true }, () => { osiSyncInboxSwitcher(); osiSyncInboxCounts(); });
 osiObserve($('sharedStatesBadge'), { childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ['hidden'] }, () => { osiSyncInboxSwitcher(); osiSyncInboxCounts(); });
 osiObserve(document.documentElement, { attributes: true, attributeFilter: ['lang'] }, () => syncUnifiedSwitcherLabels());
}
initUnifiedSearchInboxSwitchers();
