// Board settings popover (#boardSettingsWrap): hosts the "auto-register all chats as tasks"
// toggle (#boardAutoToggle). Lives next to the board filter button so it is reachable in both
// simple and advanced modes, independent of hub-token state (no ui-adv-only gate).
// Flow: SSE tick -> renderBoardIfOpen() -> syncBoardAutoSetting() keeps checkbox + KO/EN copy in sync;
// toggle change -> PATCH /api/settings {auto_task_enabled} -> refresh(), rollback on error.
// Caution: sync only writes DOM properties that actually changed, so SSE ticks never steal focus
// or reset a click; while a PATCH is in flight the checkbox state is left alone.
let boardAutoSettingInFlight = false;

function setBoardSettingText(id, prop, value) {
 const node = $(id);
 if (node && node[prop] !== value) node[prop] = value;
}
function setBoardSettingAttr(id, name, value) {
 const node = $(id);
 if (node && node.getAttribute(name) !== value) node.setAttribute(name, value);
}

// Input: global `displayed` snapshot (auto_task_enabled, default false) + current UI language via t().
function syncBoardAutoSetting() {
 const cb = $('boardAutoToggle');
 if (cb && displayed && !boardAutoSettingInFlight) {
  const want = displayed.auto_task_enabled === true;
  if (cb.checked !== want) cb.checked = want;
 }
 setBoardSettingText('boardAutoToggleLabel', 'textContent', t('모든 대화를 업무로 자동 등록', 'Auto-register all chats as tasks'));
 setBoardSettingText('boardAutoHint', 'textContent', t('기본값 꺼짐 · 켜면 모든 대화방 메시지가 업무로 자동 등록되고, 끄면 /일·/task 명령만 업무로 등록됩니다.', 'Default OFF · ON auto-registers every chat-room message as a task; OFF registers tasks only from /일 or /task commands.'));
 setBoardSettingAttr('boardSettingsBtn', 'aria-label', t('현황판 설정 열기', 'Open board settings'));
 setBoardSettingAttr('boardSettingsBtn', 'title', t('현황판 설정', 'Board settings'));
 setBoardSettingText('boardSettingsBtnLabel', 'textContent', t('설정', 'Settings'));
 setBoardSettingAttr('boardSettingsPopover', 'aria-label', t('현황판 설정', 'Board settings'));
 setBoardSettingText('boardSettingsCloseBtn', 'textContent', t('닫기', 'Close'));
 setBoardSettingAttr('boardSettingsCloseBtn', 'aria-label', t('현황판 설정 닫기', 'Close board settings'));
}

// Mobile (<=760px): the popover is position:fixed spanning the viewport width (see CSS);
// anchor its top just under the gear button so it never clips off the left edge.
function placeBoardSettingsPopover() {
 const pop = $('boardSettingsPopover'), btn = $('boardSettingsBtn');
 if (!pop || !btn) return;
 const mobile = window.matchMedia && window.matchMedia('(max-width:760px)').matches;
 const top = Math.round(btn.getBoundingClientRect().bottom + 6);
 pop.style.top = mobile ? top + 'px' : '';
 pop.style.maxHeight = mobile ? Math.max(160, window.innerHeight - top - 12) + 'px' : '';
}

function setBoardSettingsOpen(open, restoreFocus = false) {
 const pop = $('boardSettingsPopover'), btn = $('boardSettingsBtn');
 if (!pop || !btn) return;
 if (open) {
  const bmf = $('boardMultiFilterPopover');
  if (bmf && !bmf.hidden) { bmf.hidden = true; if ($('boardMultiFilterBtn')) $('boardMultiFilterBtn').setAttribute('aria-expanded', 'false'); }
  const exp = $('boardExportMenu');
  if (exp && !exp.hidden) { exp.hidden = true; if ($('boardExportBtn')) $('boardExportBtn').setAttribute('aria-expanded', 'false'); }
  syncBoardAutoSetting();
  pop.hidden = false;
  placeBoardSettingsPopover();
  btn.setAttribute('aria-expanded', 'true');
  if ($('boardAutoToggle')) $('boardAutoToggle').focus();
  return;
 }
 pop.hidden = true;
 btn.setAttribute('aria-expanded', 'false');
 if (restoreFocus && btn.isConnected) btn.focus();
}
function boardSettingsIsOpen() {
 const pop = $('boardSettingsPopover');
 return !!pop && !pop.hidden;
}

if ($('boardSettingsBtn')) $('boardSettingsBtn').addEventListener('click', () => setBoardSettingsOpen(!boardSettingsIsOpen()));
if ($('boardSettingsCloseBtn')) $('boardSettingsCloseBtn').addEventListener('click', () => setBoardSettingsOpen(false, true));
// Capture phase: the export button stops click propagation, so a bubbling listener would miss it.
document.addEventListener('click', ev => {
 const wrap = $('boardSettingsWrap');
 if (boardSettingsIsOpen() && wrap && !wrap.contains(ev.target)) setBoardSettingsOpen(false);
}, true);
// Capture phase so Escape closes this popover before the global shortcut handler acts on it.
document.addEventListener('keydown', ev => {
 if (ev.key !== 'Escape' || !boardSettingsIsOpen()) return;
 ev.preventDefault(); ev.stopPropagation();
 setBoardSettingsOpen(false, true);
}, true);
window.addEventListener('resize', () => { if (boardSettingsIsOpen()) placeBoardSettingsPopover(); });

if ($('boardAutoToggle')) {
 $('boardAutoToggle').addEventListener('change', async () => {
  const cb = $('boardAutoToggle');
  const enabled = cb.checked;
  boardAutoSettingInFlight = true;
  try { await api('/api/settings', {method:'PATCH', body:JSON.stringify({auto_task_enabled: enabled})}); }
  catch { cb.checked = !enabled; boardAutoSettingInFlight = false; return; }
  boardAutoSettingInFlight = false;
  // Saved on the server; refresh() pulls the new snapshot and the next sync confirms the state.
  try { await refresh(); } catch {}
 });
}
