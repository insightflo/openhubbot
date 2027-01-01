// --- PWA Service Worker & Web Push Notifications ---
let swReg = null;
function b64UrlToUint8Array(base64Url) {
 const pad = '='.repeat((4 - (base64Url.length % 4)) % 4);
 const b64 = (base64Url + pad).replace(/-/g, '+').replace(/_/g, '/');
 const raw = atob(b64);
 const out = new Uint8Array(raw.length);
 for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
 return out;
}
function setPushButtonState(active) {
 const btn = $('pushToggle');
 if (!btn) return;
 btn.setAttribute('aria-pressed', active ? 'true' : 'false');
 const lbl = $('pushToggleLabel');
 if (lbl) lbl.textContent = active ? t('알림 켜짐', 'Alerts On') : t('알림', 'Alerts');
 btn.title = active
  ? t('푸시 알림이 켜져 있습니다 (클릭 시 해제)', 'Push notifications active (click to disable)')
  : t('모바일·브라우저 푸시 알림 켜기', 'Enable mobile & browser push notifications');
 btn.setAttribute('aria-label', active ? t('푸시 알림 끄기', 'Disable push alerts') : t('푸시 알림 켜기', 'Enable push alerts'));
}
function openUrlTargetFromPush(rawUrl) {
 try {
  const u = new URL(rawUrl, location.origin);
  if (u.hash && u.hash !== location.hash) {
   try { history.replaceState(null, '', location.pathname + u.hash); } catch {}
  }
  void dispatchWorkspaceRoute('push').then(handled => {
   if (handled) return;
   if (boardOpen) setBoardMode(false, false);
   if (scheduleOpen && typeof setScheduleMode === 'function') setScheduleMode(false, false);
   openMessengerRoom(firstUnreadRoomId() || activeRoomId);
  });
 } catch {}
}
function isStandalonePwa() {
 try {
  return window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone === true;
 } catch { return false; }
}
function isIosBrowser() {
 const ua = navigator.userAgent || '';
 return /iphone|ipad|ipod/i.test(ua) || (/macintosh/i.test(ua) && navigator.maxTouchPoints > 1);
}
let activePreviewFile = { name: '', text: '', mime: 'text/plain', dlHref: '' };
async function openTextFilePreview(inlineHref, dlHref, name, mime, size) {
 const dlg = $('pwaFilePreviewDialog');
 if (!dlg) { window.open(dlHref, '_blank', 'noopener'); return; }
 activePreviewFile = { name: name || 'file.txt', text: '', mime: mime || 'text/plain', dlHref };
 $('pwaFilePreviewTitle').textContent = name || 'file.txt';
 $('pwaFilePreviewMeta').textContent = fileSize(size) + (mime ? ' · ' + mime : '');
 $('pwaFilePreviewBody').textContent = t('파일 내용을 불러오는 중…', 'Loading file content…');
 const dl = $('pwaFileDownloadLink');
 dl.href = dlHref;
 dl.download = name || 'file.txt';
 setKubBtnLabel(dl, t('저장', 'Save'));
 setKubBtnLabel('pwaFileCopyBtn', t('복사', 'Copy'));
 const shareBtn = $('pwaFileShareBtn');
 if (shareBtn) {
  shareBtn.hidden = typeof navigator.share !== 'function';
  setKubBtnLabel(shareBtn, t('공유', 'Share'));
 }
 if (!dlg.open) dlg.showModal();
 try {
  const headers = token ? { Authorization: 'Bearer ' + token } : {};
  const resp = await fetch(inlineHref, { headers, credentials: 'include' });
  if (!resp.ok) throw new Error('HTTP ' + resp.status);
  const raw = await resp.text();
  const limit = 512 * 1024;
  const truncated = raw.length > limit;
  const shown = truncated ? raw.slice(0, limit) + '\n\n' + t('… (파일이 커서 앞부분만 표시했습니다. 저장 버튼으로 전체 파일을 받으세요)', '… (Truncated. Tap Save for full file.)') : raw;
  activePreviewFile.text = raw;
  $('pwaFilePreviewBody').textContent = shown;
 } catch (err) {
  $('pwaFilePreviewBody').textContent = t('미리보기를 불러오지 못했습니다: ', 'Failed to load preview: ') + (err && err.message ? err.message : String(err));
 }
}
if ($('pwaFileCloseBtn')) $('pwaFileCloseBtn').addEventListener('click', () => $('pwaFilePreviewDialog').close());
if ($('pwaFilePreviewDialog')) $('pwaFilePreviewDialog').addEventListener('click', ev => { if (ev.target === $('pwaFilePreviewDialog')) $('pwaFilePreviewDialog').close(); });
if ($('pwaFileCopyBtn')) $('pwaFileCopyBtn').addEventListener('click', async () => {
 if (!activePreviewFile.text) return;
 await copyPlainText(activePreviewFile.text, $('pwaFileCopyBtn'));
});
if ($('pwaFileShareBtn')) $('pwaFileShareBtn').addEventListener('click', async () => {
 if (typeof navigator.share !== 'function') return;
 try {
  const file = typeof File === 'function' ? new File([activePreviewFile.text || ''], activePreviewFile.name || 'file.txt', { type: 'text/plain' }) : null;
  if (file && typeof navigator.canShare === 'function' && navigator.canShare({ files: [file] })) {
   await navigator.share({ title: activePreviewFile.name, files: [file] });
  } else {
   await navigator.share({ title: activePreviewFile.name, text: activePreviewFile.text || activePreviewFile.dlHref });
  }
 } catch {}
});
async function initPwaAndPush() {
 if (isStandalonePwa() && $('installAppBtn')) {
  $('installAppBtn').hidden = true;
 }
 if (!('serviceWorker' in navigator)) return;
 try {
  swReg = await navigator.serviceWorker.register('/sw.js', { scope: '/' });
  navigator.serviceWorker.addEventListener('message', event => {
   if (event.data && event.data.type === 'peers-open-url' && event.data.url) {
    openUrlTargetFromPush(event.data.url);
   } else if (event.data && event.data.type === 'peers-push-rotated' && event.data.subscription) {
    api('/api/push/subscribe', { method: 'POST', body: JSON.stringify({ subscription: event.data.subscription, label: navigator.userAgent.slice(0, 80) }) }).catch(() => {});
   }
  });
  if (swReg.pushManager) {
   const existing = await swReg.pushManager.getSubscription();
   setPushButtonState(!!existing);
   if (existing) {
    // Silently keep server subscription table in sync after DB restarts.
    api('/api/push/subscribe', { method: 'POST', body: JSON.stringify({ subscription: existing.toJSON(), label: navigator.userAgent.slice(0, 80) }) }).catch(() => {});
   }
  }
 } catch {}
}
async function toggleWebPush() {
 const btn = $('pushToggle');
 if (!btn) return;
 if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
  if (isIosBrowser() && !isStandalonePwa()) {
   openInstallAppGuide({ iosPushHint: true });
   return;
  }
  status('globalError', isIosBrowser()
   ? t('iPhone/iPad에서는 iOS 16.4 이상 · 홈 화면에 추가된 앱에서 푸시 알림을 켤 수 있습니다.', 'On iOS, push notifications require iOS 16.4+ inside the Home Screen web app.')
   : t('이 브라우저는 Web Push 알림을 지원하지 않습니다. (HTTPS 환경 필요)', 'Web Push notifications are not supported in this browser (HTTPS required).'));
  return;
 }
 btn.disabled = true;
 try {
  status('globalError', '');
  if (!swReg) swReg = await navigator.serviceWorker.register('/sw.js', { scope: '/' });
  await navigator.serviceWorker.ready;
  const existing = await swReg.pushManager.getSubscription();
  if (existing) {
   await api('/api/push/subscribe', { method: 'DELETE', body: JSON.stringify({ endpoint: existing.endpoint }) }).catch(() => {});
   await existing.unsubscribe();
   setPushButtonState(false);
   return;
  }
  const perm = await Notification.requestPermission();
  if (perm !== 'granted') {
   status('globalError', t('브라우저 알림 권한이 거부되었습니다. 주소창 설정에서 알림을 허용해 주세요.', 'Notification permission was denied. Allow notifications in browser site settings.'));
   setPushButtonState(false);
   return;
  }
  const keyResp = await api('/api/push/public-key');
  const sub = await swReg.pushManager.subscribe({
   userVisibleOnly: true,
   applicationServerKey: b64UrlToUint8Array(keyResp.publicKey),
  });
  await api('/api/push/subscribe', {
   method: 'POST',
   body: JSON.stringify({ subscription: sub.toJSON(), label: navigator.userAgent.slice(0, 80) }),
  });
  setPushButtonState(true);
  // Send a quick confirmation push so the user sees notifications working immediately.
  api('/api/push/test', {
   method: 'POST',
   body: JSON.stringify({
    title: 'peers-bridge',
    body: t('푸시 알림이 켜졌습니다. 봇이 답장하면 바로 알려드릴게요!', 'Push alerts enabled. You will be notified when bots reply!'),
   }),
  }).catch(() => {});
 } catch (err) {
  status('globalError', err && err.message ? err.message : String(err));
 } finally {
  btn.disabled = false;
 }
}
if ($('pushToggle')) $('pushToggle').addEventListener('click', toggleWebPush);
// --- PWA 1-click install prompt & guide modal ---
let deferredInstallPrompt = null;
window.addEventListener('beforeinstallprompt', event => {
 event.preventDefault();
 deferredInstallPrompt = event;
 if ($('installAppNativeWrap')) $('installAppNativeWrap').hidden = false;
});
window.addEventListener('appinstalled', () => {
 deferredInstallPrompt = null;
 if ($('installAppNativeWrap')) $('installAppNativeWrap').hidden = true;
});
async function openInstallAppGuide(opts) {
 const showIosHint = !!(opts && opts.iosPushHint);
 if ($('installIosPushHint')) $('installIosPushHint').hidden = !showIosHint;
 if (!showIosHint && deferredInstallPrompt) {
  try {
   deferredInstallPrompt.prompt();
   const choice = await deferredInstallPrompt.userChoice;
   if (choice && choice.outcome === 'accepted') {
    deferredInstallPrompt = null;
    if ($('installAppNativeWrap')) $('installAppNativeWrap').hidden = true;
    return;
   }
  } catch {}
 }
 if ($('installAppNativeWrap')) $('installAppNativeWrap').hidden = !deferredInstallPrompt;
 const dlg = $('installAppDialog');
 if (dlg && !dlg.open) dlg.showModal();
}
if ($('installAppBtn')) $('installAppBtn').addEventListener('click', () => { ensureMcpTokenLoaded(); openInstallAppGuide(); });
if ($('installAppCloseX')) $('installAppCloseX').addEventListener('click', () => $('installAppDialog').close());
if ($('installAppCloseBtn')) $('installAppCloseBtn').addEventListener('click', () => $('installAppDialog').close());
if ($('installAppTriggerBtn')) $('installAppTriggerBtn').addEventListener('click', async () => {
 if (!deferredInstallPrompt) return;
 try {
  deferredInstallPrompt.prompt();
  await deferredInstallPrompt.userChoice;
 } catch {}
 deferredInstallPrompt = null;
 if ($('installAppNativeWrap')) $('installAppNativeWrap').hidden = true;
 if ($('installAppDialog').open) $('installAppDialog').close();
});
// --- GitHub Star Recommendation (skip if already starred; snooze on close) ---
var GITHUB_STAR_STORAGE_KEY = 'peers_bridge.github_star';
var GITHUB_STAR_SNOOZE_MS = 14 * 24 * 60 * 60 * 1000;
function readGithubStarState() {
 try { return localStorage.getItem(GITHUB_STAR_STORAGE_KEY || 'peers_bridge.github_star') || ''; } catch { return ''; }
}
function isGithubStarred() { return readGithubStarState() === 'starred'; }
function shouldShowGithubStarBanner() {
 const state = readGithubStarState();
 if (state === 'starred') return false;
 if (state.startsWith('snooze:')) {
  const until = Number(state.slice(7));
  if (Number.isFinite(until) && Date.now() < until) return false;
 }
 return true;
}
function syncGithubStarUi() {
 const starred = isGithubStarred();
 const banner = $('starBanner');
 if (banner) banner.hidden = !shouldShowGithubStarBanner();
 if ($('installStarBox')) $('installStarBox').hidden = starred;
 if ($('updateStarBox')) $('updateStarBox').hidden = starred;
 const setT = (id, ko, en) => { setKubBtnLabel(id, t(ko, en)); };
 setT('starBannerText', 'OpenHubBot이 도움이 되셨나요? GitHub Star 하나가 오픈소스 개발에 큰 힘이 됩니다.', 'Finding OpenHubBot useful? A GitHub Star helps support open-source development.');
 setT('starBannerGo', 'GitHub Star', 'Star on GitHub');
 setT('starBannerAlready', '이미 했어요', 'Already starred');
 setT('installStarTitle', 'GitHub Star로 응원해 주세요', 'Support with a GitHub Star');
 setT('installStarDesc', 'OpenHubBot이 유용하셨다면 GitHub 저장소에 Star를 눌러주세요. 이미 누르셨다면 제외할 수 있습니다.', 'If OpenHubBot is useful, consider starring it on GitHub. Already starred? Dismiss anytime.');
 setT('installStarGo', 'GitHub Star 하러 가기', 'Star on GitHub');
 setT('installStarAlready', '이미 했어요', 'Already starred');
 setT('updateStarTitle', 'GitHub Star로 응원해 주세요', 'Support with a GitHub Star');
 setT('updateStarDesc', '오픈소스 OpenHubBot이 도움이 되셨다면 Star로 응원해 주세요. 이미 하셨다면 숨길 수 있습니다.', 'Support open-source OpenHubBot with a GitHub Star. Hide this if you already starred.');
 setT('updateStarGo', 'GitHub Star 하러 가기', 'Star on GitHub');
 setT('updateStarAlready', '이미 했어요', 'Already starred');
}
function markGithubStarred() {
 try { localStorage.setItem(GITHUB_STAR_STORAGE_KEY, 'starred'); } catch {}
 syncGithubStarUi();
}
function snoozeGithubStarBanner() {
 try { localStorage.setItem(GITHUB_STAR_STORAGE_KEY, 'snooze:' + (Date.now() + GITHUB_STAR_SNOOZE_MS)); } catch {}
 syncGithubStarUi();
}
for (const id of ['starBannerGo', 'starBannerAlready', 'installStarGo', 'installStarAlready', 'updateStarGo', 'updateStarAlready']) {
 if ($(id)) $(id).addEventListener('click', markGithubStarred);
}
if ($('starBannerClose')) $('starBannerClose').addEventListener('click', snoozeGithubStarBanner);
syncGithubStarUi();
// --- Mobile Overflow Bottom Sheet & Long-Press Icon Tooltip ---
function renderMobileMenuSheet() {
 const list = $('mobileMenuList');
 if (!list) return;
 setKubBtnLabel('mobileMenuTitle', t('전체 메뉴', 'All Menu'));
 if ($('mobileMenuHint')) $('mobileMenuHint').textContent = t('상단 아이콘을 길게 누르면 이름을 바로 볼 수 있습니다.', 'Long-press any top icon to preview its label.');
 const pushOn = $('pushToggle') && $('pushToggle').getAttribute('aria-pressed') === 'true';
 const instOpen = !document.querySelector('.chrome')?.classList.contains('instruments-collapsed');
 const inspOpen = !$('workspace')?.classList.contains('inspector-collapsed');
 const unreadTxt = !$('messengerUnread')?.hidden ? $('messengerUnread').textContent : '';
 const inboxTxt = !$('ceoInboxBadge')?.hidden ? $('ceoInboxBadge').textContent : '';
 const sharedStatesTxt = !$('sharedStatesBadge')?.hidden ? $('sharedStatesBadge').textContent : '';
 const reviewTxt = !$('boardReviewBadge')?.hidden ? $('boardReviewBadge').textContent : '';
 const schedTxt = !$('schedulePendingBadge')?.hidden ? $('schedulePendingBadge').textContent : '';
 const items = [
  { kubIcon: 'command', label: t('명령 팔레트 (빠른 이동)', 'Command Palette'), meta: '⌘K', target: 'cmdPaletteBtn', action: () => { openCommandPalette(); } },
  { kubIcon: 'chat', label: t('대화방 열기', 'Open Messenger'), meta: unreadTxt ? t(`미읽음 ${unreadTxt}`, `${unreadTxt} unread`) : '', target: 'openMessenger' },
  { kubIcon: 'inbox', label: t('인박스', 'Inbox'), meta: inboxTxt ? t(`확인 필요 ${inboxTxt}`, `${inboxTxt} need attention`) : '', target: 'openCeoInboxBtn' },
  { kubIcon: 'target', label: t('공유 진척·결정', 'Shared State'), meta: sharedStatesTxt ? t(`CEO 결정 ${sharedStatesTxt}건`, `${sharedStatesTxt} need CEO decision`) : '', target: 'openSharedStatesBtn' },
  { kubIcon: 'board', label: t('업무 현황판', 'Task Board'), meta: reviewTxt ? t(`확인필요 ${reviewTxt}`, `${reviewTxt} review`) : (boardOpen ? t('열림', 'Open') : ''), target: 'toggleBoard' },
  { kubIcon: 'calendar', label: t('봇 일정표', 'Bot Schedule'), meta: schedTxt ? t(`미완료 ${schedTxt}`, `${schedTxt} pending`) : (scheduleOpen ? t('열림', 'Open') : ''), target: 'toggleSchedule' },
  { kubIcon: 'plus', label: t('새 봇 추가', 'Add New Bot'), meta: '', target: 'newPeer' },
  { kubIcon: 'compass', label: t('시작 가이드', 'Quick Start Guide'), meta: '', target: 'openOnboardingBtn' },
  { kubIcon: 'compass', label: t('화면 안내 다시 보기', 'Replay guided tour'), meta: '', target: 'replayTourMenuBtn' },
  { kubIcon: 'chart', label: t('상단 지표 바', 'Top Metrics Bar'), meta: instOpen ? t('열림', 'Shown') : t('접힘', 'Hidden'), target: 'toggleInstruments' },
  { kubIcon: 'bot', label: t('봇 관리', 'Bot Manager'), meta: inspOpen ? t('열림', 'Open') : t('닫힘', 'Closed'), target: 'toggleInspector' },
  { kubIcon: 'gear', label: t('허브봇 설정', 'HubBot Settings'), meta: '', action: () => { void openHubBotSettingsDialog($('mobileMenuBtn')); } },
  { kubIcon: 'mic', label: t('음성 · 목소리 · 통화 설정', 'Voice & Call Settings'), meta: '', action: () => { void openVoiceSettingsDialog(); } },
  { kubIcon: 'phone', label: t('전화·문자(010) 연동', 'Phone · SMS (010) Bridge'), meta: telephonyConfigCache?.enabled ? t('켜짐', 'ON') : t('꺼짐', 'OFF'), target: 'telephonyAppBtn', action: () => { void openTelephonySettingsDialog(); } },
  ...(isStandalonePwa() ? [] : [{ kubIcon: 'mobile-install', label: t('스마트폰·PC 앱 설치', 'Install App'), meta: deferredInstallPrompt ? t('1클릭 가능', '1-tap ready') : t('안내 보기', 'Guide'), target: 'installAppBtn' }]),
  { kubIcon: 'update-arrow', label: t('앱 · 허브 업데이트', 'App & Hub Updates'), meta: hubVersionInfo && hubVersionInfo.server_update_available ? t('새 버전 있음!', 'Update!') : (hubVersionInfo ? 'v' + hubVersionInfo.server_version : t('확인', 'Check')), target: 'updateAppBtn' },
  { kubIcon: 'bell', label: t('푸시 알림 설정', 'Push Notifications'), meta: pushOn ? t('켜짐', 'On') : t('꺼짐', 'Off'), target: 'pushToggle' },
  { kubIcon: paused ? 'play' : 'pause', label: paused ? t('화면 자동 새로고침 재개', 'Resume Live View') : t('화면 자동 새로고침 일시정지', 'Pause Live View'), meta: paused ? t('일시정지됨', 'Paused') : 'LIVE', target: 'pause' },
  { kubIcon: 'key', label: t('허브 연결 설정', 'Hub Connection'), meta: '', target: 'tokenButton' },
  { kubIcon: 'globe', label: t('언어 전환', 'Switch Language'), meta: lang === 'ko' ? '한국어 → EN' : 'EN → 한국어', target: 'langToggle' },
  { kubIcon: theme === 'light' ? 'moon' : 'sun', label: t('화면 테마 전환', 'Switch Theme'), meta: theme === 'light' ? t('라이트', 'Light') : t('다크', 'Dark'), target: 'themeToggle' },
  { kubIcon: 'swap', label: t('고급 도구 모드', 'Advanced Tools Mode'), meta: (typeof getUiMode === 'function' && getUiMode() === 'advanced') ? t('켬', 'On') : t('끔', 'Off'), target: 'uiModeToggleBtn' },
 ];
 const simple = typeof getUiMode === 'function' && getUiMode() === 'simple';
 list.textContent = '';
 for (const item of items) {
  // Simple mode mirrors the header: advanced-only targets stay hidden, the mode toggle never does.
  if (simple && item.target !== 'uiModeToggleBtn' && $(item.target)?.classList.contains('ui-adv-only')) continue;
  const b = el('button', 'mob-sheet-item');
  b.type = 'button';
  const left = el('span', 'mob-sheet-left');
  const icoSpan = el('span', 'mob-sheet-ico');
  icoSpan.setAttribute('aria-hidden', 'true');
  icoSpan.append(createKubaiIcon(item.kubIcon));
  left.append(icoSpan, el('span', 'kub-lbl', item.label));
  b.append(left);
  if (item.meta) b.append(el('span', 'mob-sheet-meta', item.meta));
  b.addEventListener('click', () => {
   const dlg = $('mobileMenuDialog');
   if (dlg && dlg.open) dlg.close();
   if (typeof item.action === 'function') { item.action(); return; }
   const target = $(item.target);
   if (target) target.click();
  });
  list.append(b);
 }
}
if ($('mobileMenuBtn')) $('mobileMenuBtn').addEventListener('click', () => {
 renderMobileMenuSheet();
 const dlg = $('mobileMenuDialog');
 if (dlg && !dlg.open) dlg.showModal();
});
if ($('mobileMenuClose')) $('mobileMenuClose').addEventListener('click', () => $('mobileMenuDialog').close());
if ($('mobileMenuDialog')) $('mobileMenuDialog').addEventListener('click', e => {
 if (e.target === $('mobileMenuDialog')) $('mobileMenuDialog').close();
});
// Long-press tooltip pill on icon-only mobile top buttons
(function bindMobileLongPressTips() {
 const tip = $('mobTip');
 if (!tip) return;
 let timer = null, hideTimer = null, suppressNextClick = false;
 function showTip(btn) {
  const txt = lang === 'ko' ? (btn.dataset.tipKo || btn.title) : (btn.dataset.tipEn || btn.title);
  if (!txt) return;
  const r = btn.getBoundingClientRect();
  tip.textContent = txt;
  tip.hidden = false;
  const cx = Math.max(70, Math.min(window.innerWidth - 70, r.left + r.width / 2));
  tip.style.left = cx + 'px';
  tip.style.top = (r.bottom + 8) + 'px';
  clearTimeout(hideTimer);
  hideTimer = setTimeout(() => { tip.hidden = true; }, 1800);
 }
 for (const btn of document.querySelectorAll('.top-actions .mob-primary')) {
  btn.addEventListener('pointerdown', e => {
   if (window.innerWidth > 760 || e.button === 2) return;
   clearTimeout(timer);
   suppressNextClick = false;
   timer = setTimeout(() => { suppressNextClick = true; showTip(btn); }, 350);
  });
  const cancel = () => { clearTimeout(timer); };
  btn.addEventListener('pointerup', cancel);
  btn.addEventListener('pointercancel', cancel);
  btn.addEventListener('pointerleave', cancel);
  btn.addEventListener('click', e => {
   if (suppressNextClick) { e.preventDefault(); e.stopImmediatePropagation(); suppressNextClick = false; }
  }, true);
 }
})();
// --- App & Server Mutual Update Sync Dialog ---
let hubVersionInfo = null;
function renderUpdateUi() {
 const info = hubVersionInfo;
 const btnLbl = $('updateAppBtnLabel'), badge = $('updateAppBadge');
 if (info && btnLbl) {
  btnLbl.textContent = info.server_update_available
   ? t('업데이트', 'Update')
   : ('v' + info.server_version);
 }
 if (badge) badge.hidden = !(info && info.server_update_available);
 if (typeof syncMoreToolsDot === 'function') syncMoreToolsDot();
 if (!info) return;
 const rel = info.latest_release;
 const sumEl = $('updateVerSummaryText');
 if (sumEl) {
  if (rel && info.server_update_available) {
   sumEl.textContent = t(
    `현재 서버 v${info.server_version} → 최신 릴리스 v${rel.version} 업데이트가 있습니다.`,
    `Server v${info.server_version} → latest release v${rel.version} is available.`,
   );
  } else if (rel) {
   sumEl.textContent = t(
    `현재 서버 v${info.server_version} · 최신 릴리스 v${rel.version} (최신 상태)`,
    `Server v${info.server_version} · Latest release v${rel.version} (up to date)`,
   );
  } else {
   sumEl.textContent = t(
    `현재 서버 v${info.server_version} (${info.check_error === 'no_releases_yet' ? '아직 발행된 GitHub 릴리스 없음' : '최신 릴리스 확인 대기 중'})`,
    `Server v${info.server_version} (${info.check_error || 'release check pending'})`,
   );
  }
 }
 const notesEl = $('updateReleaseNotes');
 if (notesEl) {
  const txt = rel && rel.notes ? rel.notes : '';
  notesEl.textContent = txt;
  notesEl.hidden = !txt;
 }
 if ($('updateApkLink')) {
  $('updateApkLink').href = (rel && rel.apk_url) ? rel.apk_url : `https://github.com/${info.repo || 'insightflo/openhubbot'}/releases/latest`;
 }
 if ($('updateReleaseLink')) {
  $('updateReleaseLink').href = (rel && rel.html_url) ? rel.html_url : `https://github.com/${info.repo || 'insightflo/openhubbot'}/releases`;
 }
 if ($('updateDeployBadge')) $('updateDeployBadge').textContent = info.deploy_mode || 'local';
 if ($('updateSelfRunWrap')) $('updateSelfRunWrap').hidden = !info.self_update_enabled;
 if ($('updateServerDesc')) {
  $('updateServerDesc').textContent = info.self_update_enabled
   ? t('허브 서버가 최신 버전으로 스스로 업데이트됩니다. 잠시 후 자동으로 다시 연결됩니다.', 'The hub server updates itself to the latest version and reconnects automatically shortly after.')
   : t('이 허브는 자동 업데이트가 꺼져 있어 관리자가 업데이트해야 합니다.', 'Automatic updates are turned off on this hub. Please ask your hub administrator to update it.');
 }
 if ($('updateCmdPre')) $('updateCmdPre').textContent = info.update_command || '';
}
async function checkHubUpdates(forceRefresh = false) {
 try {
  const q = forceRefresh ? '?refresh=1' : '';
  hubVersionInfo = await api('/api/version' + q);
  renderUpdateUi();
 } catch {}
}
function openUpdateDialog() {
 const dlg = $('updateDialog');
 if (dlg && !dlg.open) dlg.showModal();
 status('updateDialogStatus', '', '');
 renderUpdateUi();
 void checkHubUpdates(false);
}
if ($('updateAppBtn')) $('updateAppBtn').addEventListener('click', openUpdateDialog);
if ($('updateDialogCloseX')) $('updateDialogCloseX').addEventListener('click', () => $('updateDialog').close());
if ($('updateDialogCloseBtn')) $('updateDialogCloseBtn').addEventListener('click', () => $('updateDialog').close());
if ($('updateDialog')) $('updateDialog').addEventListener('click', e => { if (e.target === $('updateDialog')) $('updateDialog').close(); });
if ($('updateRefreshBtn')) $('updateRefreshBtn').addEventListener('click', async () => {
 const btn = $('updateRefreshBtn'); btn.disabled = true;
 try { await checkHubUpdates(true); } finally { btn.disabled = false; }
});
if ($('updateCmdCopyBtn')) $('updateCmdCopyBtn').addEventListener('click', () => {
 copyPlainText($('updateCmdPre')?.textContent || '', $('updateCmdCopyBtn'));
});
if ($('updateServerRunBtn')) $('updateServerRunBtn').addEventListener('click', async () => {
 const btn = $('updateServerRunBtn'); btn.disabled = true;
 status('updateDialogStatus', t('서버 업데이트 실행 중…', 'Running server update…'), '');
 try {
  const res = await api('/api/system/update', { method: 'POST', body: '{}' });
  status('updateDialogStatus', res.message || t('업데이트 완료', 'Updated'), res.ok ? 'ok' : '');
  await checkHubUpdates(true);
 } catch (err) {
  status('updateDialogStatus', err.message);
 } finally {
  btn.disabled = false;
 }
});
// ---- Voice Input (Device STT + LiveKit Inference Deepgram Nova-3) & Device/Cloud TTS ----
const AUTO_READ_TTS_STORAGE_KEY = 'peers_bridge.auto_read_tts.v1';
let autoReadTtsEnabled = (() => {
 try {
  const v = localStorage.getItem(AUTO_READ_TTS_STORAGE_KEY);
  return v === 'true' || v === '1';
 } catch { return false; }
})();
let autoReadBaselineReady = false;
let autoReadBaselineRoomId = '';
let autoReadBaselineMaxId = 0;
const autoReadSpokenIds = new Set();

let activeTtsBtn = null;
let activeTtsKey = '';
let activeTtsState = 'idle'; // 'idle' | 'loading' | 'playing'
let activeTtsSeq = 0;
let activeTtsAudio = null;
let activeTtsBlobUrl = '';
let activeTtsOnDone = null;

function canUseTts() {
 return ('speechSynthesis' in window) || Boolean(voiceServerCfg && voiceServerCfg.tts_enabled && voiceServerCfg.tts_provider && voiceServerCfg.tts_provider !== 'device');
}
function makeTtsMessageKey(item) {
 if (item && item.id != null) return 'msg:' + item.id;
 return 'tmp:' + text(item && item.sent_at) + ':' + text(item && item.fromId) + ':' + text(item && item.text).slice(0, 32);
}
function applyTtsBtnState(btn, state) {
 if (!btn) return;
 const isLoading = state === 'loading';
 const isPlaying = state === 'playing';
 btn.classList.toggle('tts-loading', isLoading);
 btn.classList.toggle('tts-playing', isPlaying);
 btn.setAttribute('aria-pressed', String(isLoading || isPlaying));
 setSpeakBtnIcon(btn, isLoading ? 'loading' : (isPlaying ? 'playing' : 'idle'));
 btn.title = isPlaying
  ? t('음성 재생 중지', 'Stop reading aloud')
  : (isLoading
   ? t('음성 생성 중… (클릭하여 취소)', 'Generating audio… (click to cancel)')
   : t('음성으로 듣기 (클릭하여 재생)', 'Read aloud (click to play)'));
 btn.setAttribute('aria-label', btn.title);
}
function refreshVisibleTtsButtons() {
 const log = $('ktmLog');
 if (!log) return;
 for (const btn of log.querySelectorAll('[data-tts-key]')) {
  const key = btn.dataset.ttsKey || '';
  const st = (activeTtsKey && key === activeTtsKey) ? activeTtsState : 'idle';
  applyTtsBtnState(btn, st);
 }
}
function syncAutoReadBtnUi() {
 const btn = $('ktmAutoReadBtn');
 if (!btn) return;
 setKtmBtnLabel(btn, t('자동읽기', 'Auto-Read'));
 btn.setAttribute('aria-pressed', String(autoReadTtsEnabled));
 btn.classList.toggle('auto-read-on', autoReadTtsEnabled);
 const lbl = autoReadTtsEnabled
  ? t('자동읽기 켜짐 — 새 봇 메시지를 자동으로 읽습니다 (클릭하여 끄기)', 'Auto-Read ON — new bot messages are read aloud automatically (click to disable)')
  : t('새 봇 메시지 자동 읽기 켜기', 'Enable automatic reading of new bot messages');
 btn.setAttribute('aria-label', lbl);
 btn.title = lbl;
 if (typeof syncKtmComposerToolsPopover === 'function') syncKtmComposerToolsPopover();
}
function saveAutoReadTtsPref(enabled) {
 autoReadTtsEnabled = Boolean(enabled);
 try { localStorage.setItem(AUTO_READ_TTS_STORAGE_KEY, autoReadTtsEnabled ? 'true' : 'false'); } catch {}
 syncAutoReadBtnUi();
}
function globalMaxMessageId() {
 let maxId = 0;
 const recent = displayed && Array.isArray(displayed.recent_messages) ? displayed.recent_messages : [];
 for (const m of recent) {
  const id = num(m && m.id);
  if (id > maxId) maxId = id;
 }
 return maxId;
}
function maxIdInList(list) {
 let maxId = 0;
 if (!Array.isArray(list)) return 0;
 for (const it of list) {
  const id = num(it && it.id);
  if (id > maxId) maxId = id;
 }
 return maxId;
}
function resetAutoReadBaseline() {
 autoReadBaselineReady = false;
 autoReadBaselineRoomId = '';
}
function advanceAutoReadBaselineFromMessages(roomId, messages) {
 if (!roomId || roomId !== autoReadBaselineRoomId) return;
 const m = maxIdInList(messages);
 if (m > autoReadBaselineMaxId) autoReadBaselineMaxId = m;
}
function ensureAutoReadBaseline(cfg, timeline) {
 if (!cfg || !displayed) return true;
 if (!autoReadBaselineReady || autoReadBaselineRoomId !== cfg.id) {
  autoReadBaselineRoomId = cfg.id;
  autoReadBaselineMaxId = Math.max(globalMaxMessageId(), maxIdInList(timeline));
  autoReadBaselineReady = true;
  return true;
 }
 return false;
}
function seedAutoReadBaselineCurrentRoom() {
 const dlg = $('messengerDialog');
 if (!dlg || !dlg.open || !displayed) return;
 const cfg = roomConfig(activeRoomId);
 const roomIdx = buildRoomIndex(messengerMessagePool(cfg.id));
 const raw = roomRawMessages(cfg, roomIdx);
 autoReadBaselineRoomId = cfg.id;
 autoReadBaselineMaxId = Math.max(autoReadBaselineMaxId, globalMaxMessageId(), maxIdInList(raw));
 autoReadBaselineReady = true;
}
function handleAutoReadNewMessages(cfg, timeline, log, { skipSpeak = false } = {}) {
 if (!cfg || !displayed || !autoReadBaselineReady || cfg.id !== autoReadBaselineRoomId) return;
 const latestInTimeline = maxIdInList(timeline);
 if (skipSpeak || cfg.type === 'history') {
  if (latestInTimeline > autoReadBaselineMaxId) autoReadBaselineMaxId = latestInTimeline;
  return;
 }
 const newBotItems = [];
 for (const item of timeline) {
  const msgId = num(item && item.id);
  if (msgId <= 0 || msgId <= autoReadBaselineMaxId) continue;
  if (item.fromMe || isMeSender(item.fromId)) continue;
  const senderPeer = peers().find(p => p.id === linkEndpointId(item.fromId)) || peers().find(p => p.id === item.fromId) || null;
  if (isNotifyMuted(senderPeer)) continue;
  if (!text(item.text).trim()) continue;
  if (autoReadSpokenIds.has(msgId)) continue;
  newBotItems.push(item);
 }
 if (latestInTimeline > autoReadBaselineMaxId) autoReadBaselineMaxId = latestInTimeline;
 if (!autoReadTtsEnabled || !newBotItems.length || !canUseTts()) return;
 if (voiceCallState && voiceCallState.active) return;
 const dlg = $('messengerDialog');
 if (!dlg || !dlg.open) return;
 for (const item of newBotItems) autoReadSpokenIds.add(num(item.id));
 if (autoReadSpokenIds.size > 500) {
  const cutoff = autoReadBaselineMaxId - 200;
  for (const id of autoReadSpokenIds) {
   if (id < cutoff) autoReadSpokenIds.delete(id);
  }
 }
 const target = newBotItems[newBotItems.length - 1];
 const key = makeTtsMessageKey(target);
 const targetBtn = log ? [...log.querySelectorAll('[data-tts-key]')].find(b => b.dataset.ttsKey === key) || null : null;
 void speakMessageText(target.text, targetBtn, key, { isAutoRead: true, peerId: target.fromId || '' });
}
let activeTtsAbort = null;
const ttsBlobCache = new Map();
function cleanTextForChatSpeech(rawText) {
 let s = stripChatVisualFencesForSpeech(rawText);
 s = s.replace(/```[\s\S]*?```/g, ' ');
 s = s.split(/\n\s*\[(?:선택지|Choices)\]\s*\n/i)[0];
 s = s.replace(/\[([^\]]+)\]\((?:https?|file):\/\/[^)]+\)/g, '$1');
 s = s.replace(/https?:\/\/\S+/g, '');
 s = s.replace(/[`*_~#>|]+/g, ' ');
 return s.replace(/\s+/g, ' ').trim().slice(0, 1500);
}
function splitSpeechChunks(clean, firstMax = 110, chunkMax = 240) {
 if (!clean) return [];
 if (clean.length <= firstMax) return [clean];
 const rawParts = clean.split(/(?<=[.!?。！？])\s+/).map(p => p.trim()).filter(Boolean);
 const units = [];
 for (const part of rawParts) {
  const limit = units.length === 0 ? firstMax : chunkMax;
  if (part.length <= limit) { units.push(part); continue; }
  const subs = part.split(/(?<=[,;·:])\s+/).map(p => p.trim()).filter(Boolean);
  let buf = '';
  for (const sp of subs) {
   const curLim = (units.length === 0 && !buf) ? firstMax : chunkMax;
   if (buf && (buf.length + 1 + sp.length) > curLim) { units.push(buf); buf = sp; }
   else { buf = buf ? (buf + ' ' + sp) : sp; }
  }
  if (buf) units.push(buf);
 }
 const chunks = [];
 let cur = '';
 for (const u of units) {
  const lim = chunks.length === 0 ? firstMax : chunkMax;
  if (!cur) cur = u;
  else if (cur.length + 1 + u.length <= lim) cur = cur + ' ' + u;
  else { chunks.push(cur); cur = u; }
 }
 if (cur) chunks.push(cur);
 return chunks;
}
async function fetchTtsChunkBlob(chunkText, ttsLang, opts, signal) {
 const peerId = (opts && opts.peerId) ? String(opts.peerId) : '';
 const voice = (opts && opts.voice) ? String(opts.voice) : '';
 const cacheKey = `${voiceServerCfg.tts_provider || ''}|${peerId}|${voice}|${ttsLang}|${chunkText}`;
 if (ttsBlobCache.has(cacheKey)) {
  const hit = ttsBlobCache.get(cacheKey);
  ttsBlobCache.delete(cacheKey);
  ttsBlobCache.set(cacheKey, hit);
  return hit;
 }
 const headers = { 'Content-Type': 'application/json' };
 if (token) headers['Authorization'] = 'Bearer ' + token;
 const ttsBody = { text: chunkText, language: ttsLang, stream: true };
 if (peerId) ttsBody.peer_id = peerId;
 if (voice) ttsBody.voice = voice;
 const resp = await fetch('/api/voice/tts', {
  method: 'POST',
  credentials: 'same-origin',
  headers,
  body: JSON.stringify(ttsBody),
  signal,
 });
 if (!resp.ok) {
  const errObj = await resp.json().catch(() => ({}));
  throw new Error(errObj.message || ('HTTP ' + resp.status));
 }
 const blob = await resp.blob();
 ttsBlobCache.set(cacheKey, blob);
 if (ttsBlobCache.size > 40) {
  const oldest = ttsBlobCache.keys().next().value;
  if (oldest !== undefined) ttsBlobCache.delete(oldest);
 }
 return blob;
}
function stopActiveTts() {
 activeTtsSeq += 1;
 if (activeTtsAbort) {
  try { activeTtsAbort.abort(); } catch {}
  activeTtsAbort = null;
 }
 if (activeTtsAudio) {
  try { activeTtsAudio.onended = null; activeTtsAudio.onerror = null; activeTtsAudio.pause(); activeTtsAudio.src = ''; } catch {}
  activeTtsAudio = null;
 }
 if (activeTtsBlobUrl) {
  try { URL.revokeObjectURL(activeTtsBlobUrl); } catch {}
  activeTtsBlobUrl = '';
 }
 if ('speechSynthesis' in window) {
  try { window.speechSynthesis.cancel(); } catch {}
 }
 const prevBtn = activeTtsBtn;
 const onDone = activeTtsOnDone;
 activeTtsBtn = null;
 activeTtsKey = '';
 activeTtsState = 'idle';
 activeTtsOnDone = null;
 if (prevBtn) applyTtsBtnState(prevBtn, 'idle');
 refreshVisibleTtsButtons();
 if (typeof syncKtmTtsBar === 'function') syncKtmTtsBar();
 if (typeof onDone === 'function') {
  try { onDone(); } catch {}
 }
}
async function speakMessageText(rawText, btn = null, ttsKey = '', opts = {}) {
 const clean = cleanTextForChatSpeech(rawText);
 if (!clean) {
  if (opts && typeof opts.onDone === 'function') { try { opts.onDone(); } catch {} }
  return;
 }
 const key = ttsKey || (btn && btn.dataset && btn.dataset.ttsKey) || '';
 if ((key && activeTtsKey === key) || (btn && activeTtsBtn === btn)) {
  stopActiveTts();
  return;
 }
 stopActiveTts();
 const seq = activeTtsSeq;
 activeTtsBtn = btn || null;
 activeTtsKey = key;
 activeTtsState = 'loading';
 activeTtsOnDone = (opts && typeof opts.onDone === 'function') ? opts.onDone : null;
 if (activeTtsBtn) applyTtsBtnState(activeTtsBtn, 'loading');
 refreshVisibleTtsButtons();
 if (typeof syncKtmTtsBar === 'function') syncKtmTtsBar();

 const statusTarget = (opts && 'statusTarget' in opts) ? opts.statusTarget : 'ktmStatus';
 const useCloudTts = Boolean(
  (voiceServerCfg.tts_enabled && voiceServerCfg.tts_provider && voiceServerCfg.tts_provider !== 'device')
  || (opts && opts.tryCloudFirst && voiceCatalogCache && voiceCatalogCache.tts_enabled)
 );
 const ttsLang = /[가-힣]/.test(clean) ? 'ko-KR' : (lang === 'en' ? 'en-US' : 'ko-KR');
 if (useCloudTts) {
  const abortCtrl = typeof AbortController === 'function' ? new AbortController() : null;
  activeTtsAbort = abortCtrl;
  const chunks = splitSpeechChunks(clean);
  try {
   let curPromise = fetchTtsChunkBlob(chunks[0], ttsLang, opts, abortCtrl ? abortCtrl.signal : undefined);
   for (let i = 0; i < chunks.length; i++) {
    const blob = await curPromise;
    if (seq !== activeTtsSeq) return;
    // Prefetch the next sentence immediately while the current chunk plays.
    const nextPromise = (i + 1 < chunks.length)
     ? fetchTtsChunkBlob(chunks[i + 1], ttsLang, opts, abortCtrl ? abortCtrl.signal : undefined).catch(err => ({ __ttsErr: err }))
     : null;
    if (activeTtsBlobUrl) {
     try { URL.revokeObjectURL(activeTtsBlobUrl); } catch {}
     activeTtsBlobUrl = '';
    }
    const objUrl = URL.createObjectURL(blob);
    const audio = new Audio(objUrl);
    if (typeof ttsRate !== 'undefined') audio.playbackRate = ttsRate;
    activeTtsAudio = audio;
    activeTtsBlobUrl = objUrl;
    if (i === 0) {
     activeTtsState = 'playing';
     if (activeTtsBtn) applyTtsBtnState(activeTtsBtn, 'playing');
     refreshVisibleTtsButtons();
     if (typeof syncKtmTtsBar === 'function') syncKtmTtsBar();
    }
    await new Promise((resolve, reject) => {
     audio.onended = () => resolve();
     audio.onerror = () => resolve();
     const playRes = audio.play();
     if (playRes && typeof playRes.then === 'function') {
      playRes.catch(reject);
     }
    });
    if (seq !== activeTtsSeq) return;
    if (nextPromise) {
     const resolved = await nextPromise;
     if (seq !== activeTtsSeq) return;
     if (resolved && resolved.__ttsErr) throw resolved.__ttsErr;
     curPromise = Promise.resolve(resolved);
    }
   }
   if (seq === activeTtsSeq) stopActiveTts();
   return;
  } catch (err) {
   if (seq !== activeTtsSeq || (err && err.name === 'AbortError')) return;
   if (activeTtsAudio) {
    try { activeTtsAudio.onended = null; activeTtsAudio.onerror = null; activeTtsAudio.pause(); activeTtsAudio.src = ''; } catch {}
    activeTtsAudio = null;
   }
   if (activeTtsBlobUrl) {
    try { URL.revokeObjectURL(activeTtsBlobUrl); } catch {}
    activeTtsBlobUrl = '';
   }
   if (err && err.name === 'NotAllowedError') {
    stopActiveTts();
    if (opts && opts.isAutoRead && statusTarget) {
     status(statusTarget, t('브라우저 자동재생 정책으로 자동 읽기가 차단되었습니다. 말풍선 🔊 버튼을 한 번 눌러 활성화하세요.', 'Browser autoplay blocked Auto-Read. Click any 🔊 button once to enable audio.'));
    }
    return;
   }
   if (statusTarget) {
    status(statusTarget, t('클라우드 TTS 실패 (기본 TTS로 전환): ', 'Cloud TTS failed (fallback to device): ') + (err.message || String(err)));
   }
   if (seq !== activeTtsSeq) return;
  }
 }

 if (!('speechSynthesis' in window)) {
  if (seq === activeTtsSeq) stopActiveTts();
  return;
 }
 const utter = new SpeechSynthesisUtterance(clean.slice(0, 1200));
 utter.lang = ttsLang;
 if (typeof ttsRate !== 'undefined') utter.rate = ttsRate;
 utter.onend = utter.onerror = () => {
  if (seq === activeTtsSeq) stopActiveTts();
 };
 activeTtsState = 'playing';
 if (activeTtsBtn) applyTtsBtnState(activeTtsBtn, 'playing');
 refreshVisibleTtsButtons();
 if (typeof syncKtmTtsBar === 'function') syncKtmTtsBar();
 window.speechSynthesis.speak(utter);
}
if ($('ktmAutoReadBtn')) {
 $('ktmAutoReadBtn').addEventListener('click', () => {
  const next = !autoReadTtsEnabled;
  saveAutoReadTtsPref(next);
  if (!next) {
   stopActiveTts();
  } else {
   seedAutoReadBaselineCurrentRoom();
  }
 });
}

let voiceServerCfg = { provider: 'device', direct_stt_enabled: false, direct_provider: 'deepgram', direct_model: 'nova-3', livekit_enabled: false, tts_provider: 'device', call_enabled: false, model: 'deepgram/nova-3', language: 'ko', agent_name: 'peers-stt' };
let voiceEnginePref = (() => { try { return localStorage.getItem('peers_bridge.voiceEngine') || 'auto'; } catch { return 'auto'; } })();
let voiceActive = false;
let voiceBaseText = '';
let voiceLkRoom = null;
let voiceSpeechRec = null;
let voiceLkSdkPromise = null;
let voiceMediaRecorder = null;
let voiceMediaStream = null;
let voiceMediaChunks = [];

function hasCloudVoiceConfigured() {
 return !!(voiceServerCfg.direct_stt_enabled || voiceServerCfg.livekit_enabled);
}
function voiceProviderShortLabel() {
 const p = voiceServerCfg.provider || (voiceServerCfg.direct_stt_enabled ? voiceServerCfg.direct_provider : (voiceServerCfg.livekit_enabled ? 'livekit' : 'none'));
 if (p === 'deepgram') return 'Nova-3';
 if (p === 'elevenlabs') return 'Scribe';
 if (p === 'groq') return 'Groq';
 if (p === 'openai') return 'Whisper';
 if (p === 'cohere') return 'Cohere';
 if (p === 'tinyasr') return 'TinyASR';
 if (p === 'livekit') {
  const m = String(voiceServerCfg.model || '').toLowerCase();
  if (m.startsWith('elevenlabs/') || m.startsWith('scribe_')) return 'Scribe';
  return 'Nova-3';
 }
 return t('기본', 'Device');
}
function effectiveVoiceEngine() {
 if (voiceEnginePref === 'device') return 'device';
 if (voiceServerCfg.provider === 'device') return 'device';
 if (voiceServerCfg.provider === 'livekit' && voiceServerCfg.livekit_enabled) return 'livekit';
 if (voiceServerCfg.direct_stt_enabled) return 'cloud';
 if (voiceServerCfg.livekit_enabled) return 'livekit';
 return 'device';
}
function updateVoiceUiState(statusLabel = '') {
 const btn = $('ktmVoiceBtn'), bar = $('ktmVoiceBar'), engBtn = $('ktmVoiceEngineToggle'), st = $('ktmVoiceStatusText');
 const eng = effectiveVoiceEngine();
 if (btn) {
  btn.classList.toggle('recording', voiceActive);
  btn.setAttribute('aria-pressed', String(voiceActive));
  setKtmBtnIconSwap(btn, voiceActive);
  const vLbl = voiceActive ? t('음성 입력 중지', 'Stop voice input') : t('음성 입력 시작', 'Start voice input');
  btn.setAttribute('aria-label', vLbl);
 }
 if (bar) bar.hidden = !voiceActive;
 if (st && statusLabel) st.textContent = statusLabel;
 if (engBtn) {
  engBtn.textContent = eng === 'device' ? t('기본', 'Device') : voiceProviderShortLabel();
  engBtn.classList.toggle('lk', eng !== 'device');
  engBtn.title = hasCloudVoiceConfigured()
   ? t('클릭하여 클라우드 STT ↔ 디바이스 기본 전환', 'Switch between Cloud STT and Device STT')
   : t('음성 설정에서 Deepgram/Groq/OpenAI 키를 입력하면 고품질 STT 활성화', 'Add a Deepgram/Groq/OpenAI API key in Voice Settings');
 }
}
function applyTranscriptToInput(committedPrefix, segmentText, commitFinal) {
 const inp = $('ktmInput'); if (!inp) return;
 const cleanSeg = text(segmentText).trim();
 const sep = committedPrefix && !/\s$/.test(committedPrefix) && cleanSeg ? ' ' : '';
 const combined = cleanSeg ? (committedPrefix + sep + cleanSeg) : committedPrefix;
 inp.value = combined;
 if (typeof syncKtmComposerMeta === 'function') syncKtmComposerMeta();
 inp.scrollTop = inp.scrollHeight;
 if (commitFinal) voiceBaseText = combined;
}
function loadLiveKitClientSdk() {
 if (window.LivekitClient) return Promise.resolve(window.LivekitClient);
 if (voiceLkSdkPromise) return voiceLkSdkPromise;
 const urls = [
  'https://cdn.jsdelivr.net/npm/livekit-client@2/dist/livekit-client.umd.min.js',
  'https://unpkg.com/livekit-client@2/dist/livekit-client.umd.min.js',
 ];
 voiceLkSdkPromise = new Promise((resolve, reject) => {
  let idx = 0;
  const tryNext = () => {
   if (window.LivekitClient) return resolve(window.LivekitClient);
   if (idx >= urls.length) { voiceLkSdkPromise = null; return reject(new Error(t('livekit-client SDK를 불러올 수 없습니다.', 'Failed to load livekit-client SDK.'))); }
   const sc = document.createElement('script');
   sc.src = urls[idx++];
   sc.async = true;
   sc.onload = () => window.LivekitClient ? resolve(window.LivekitClient) : tryNext();
   sc.onerror = tryNext;
   document.head.appendChild(sc);
  };
  tryNext();
 });
 return voiceLkSdkPromise;
}
async function stopVoiceInput() {
 voiceActive = false;
 if (voiceMediaRecorder) {
  const rec = voiceMediaRecorder;
  voiceMediaRecorder = null;
  const stream = voiceMediaStream;
  voiceMediaStream = null;
  const stoppedBlob = await new Promise(resolve => {
   try {
    rec.onstop = () => {
     const mime = rec.mimeType || 'audio/webm';
     resolve(new Blob(voiceMediaChunks, { type: mime }));
     voiceMediaChunks = [];
    };
    if (rec.state !== 'inactive') rec.stop();
    else resolve(null);
   } catch {
    resolve(null);
   }
  });
  try { stream?.getTracks().forEach(tr => tr.stop()); } catch {}
  if (stoppedBlob && stoppedBlob.size >= 64) {
   const bar = $('ktmVoiceBar'), st = $('ktmVoiceStatusText');
   if (bar) bar.hidden = false;
   if (st) st.textContent = t('⏳ 음성 변환 중 (' + voiceProviderShortLabel() + ')…', '⏳ Transcribing (' + voiceProviderShortLabel() + ')…');
   try {
    const reqLang = voiceServerCfg.language || (lang === 'en' ? 'en' : 'ko');
    const headers = { 'Content-Type': stoppedBlob.type || 'audio/webm' };
    if (token) headers['Authorization'] = 'Bearer ' + token;
    const resp = await fetch('/api/voice/transcribe?language=' + encodeURIComponent(reqLang), {
     method: 'POST',
     credentials: 'same-origin',
     headers,
     body: stoppedBlob,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || !data.ok) {
     throw new Error(data.message || ('HTTP ' + resp.status));
    }
    if (typeof data.text === 'string' && data.text.trim()) {
     applyTranscriptToInput(voiceBaseText, data.text, true);
    } else {
     status('ktmStatus', t('음성이 인식되지 않았습니다. 다시 말씀해 주세요.', 'No speech detected. Please try again.'));
    }
   } catch (err) {
    status('ktmStatus', t('음성 변환 실패: ', 'Transcription failed: ') + (err.message || String(err)));
   }
  }
 }
 if (voiceSpeechRec) {
  try { voiceSpeechRec.onend = null; voiceSpeechRec.stop(); } catch {}
  voiceSpeechRec = null;
 }
 if (voiceLkRoom) {
  const r = voiceLkRoom; voiceLkRoom = null;
  try { await r.localParticipant?.setMicrophoneEnabled(false); } catch {}
  try { await r.disconnect(); } catch {}
 }
 updateVoiceUiState();
 const inp = $('ktmInput');
 if (inp) { inp.focus(); }
}
async function startDirectCloudVoiceInput() {
 if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
  status('ktmStatus', t('이 브라우저는 오디오 녹음을 지원하지 않습니다.', 'Audio recording is not supported in this browser.'));
  return;
 }
 voiceActive = true;
 voiceBaseText = ($('ktmInput')?.value || '').trimEnd();
 voiceMediaChunks = [];
 updateVoiceUiState(t('마이크 준비 중…', 'Preparing microphone…'));
 try {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  if (!voiceActive) { stream.getTracks().forEach(tr => tr.stop()); return; }
  voiceMediaStream = stream;
  const preferredMime = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg']
   .find(m => MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(m)) || '';
  const rec = preferredMime ? new MediaRecorder(stream, { mimeType: preferredMime }) : new MediaRecorder(stream);
  voiceMediaRecorder = rec;
  rec.ondataavailable = ev => { if (ev.data && ev.data.size > 0) voiceMediaChunks.push(ev.data); };
  rec.start(250);
  updateVoiceUiState(t('녹음 중 · ' + voiceProviderShortLabel() + ' (말한 뒤 완료 클릭)', 'Recording · ' + voiceProviderShortLabel() + ' (tap Done to transcribe)'));
 } catch (err) {
  await stopVoiceInput();
  status('ktmStatus', t('마이크 시작 실패: ', 'Failed to start mic: ') + (err.message || String(err)));
 }
}
async function startLiveKitVoiceInput() {
 voiceActive = true;
 voiceBaseText = ($('ktmInput')?.value || '').trimEnd();
 updateVoiceUiState(t('LiveKit Nova-3 연결 중…', 'Connecting LiveKit Nova-3…'));
 try {
  const [LK, tok] = await Promise.all([
   loadLiveKitClientSdk(),
   api('/api/voice/token', { method: 'POST', body: JSON.stringify({ language: lang === 'en' ? 'en' : 'ko', room_id: activeRoomId }) }),
  ]);
  if (!voiceActive) return;
  const room = new LK.Room({ adaptiveStream: false, dynacast: false });
  voiceLkRoom = room;
  const decoder = new TextDecoder();
  room.on(LK.RoomEvent.DataReceived, (payload, _participant, _kind, topic) => {
   if (!voiceActive) return;
   if (topic && topic !== 'stt.transcript') return;
   try {
    const msg = JSON.parse(decoder.decode(payload));
    if (msg.type === 'ready') {
     updateVoiceUiState(t('듣는 중 · LiveKit Nova-3 (입력창 확인 후 전송)', 'Listening · LiveKit Nova-3 (review before send)'));
     return;
    }
    if (typeof msg.text === 'string' && msg.text.trim()) {
     const isFinal = msg.is_final === true || msg.type === 'final';
     applyTranscriptToInput(voiceBaseText, msg.text, isFinal);
    }
   } catch {}
  });
  room.on(LK.RoomEvent.Disconnected, () => { if (voiceActive) void stopVoiceInput(); });
  await room.connect(tok.url, tok.token);
  if (!voiceActive) { await room.disconnect(); return; }
  await room.localParticipant.setMicrophoneEnabled(true);
  updateVoiceUiState(t('듣는 중 · LiveKit Nova-3 (입력창 확인 후 전송)', 'Listening · LiveKit Nova-3 (review before send)'));
 } catch (err) {
  await stopVoiceInput();
  status('ktmStatus', t('LiveKit 음성 입력 실패: ', 'LiveKit STT failed: ') + err.message);
 }
}
function startDeviceVoiceInput() {
 const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
 if (!SR) {
  status('ktmStatus', t('이 브라우저는 기본 음성 인식을 지원하지 않습니다. 음성 설정에서 클라우드 STT(Deepgram·ElevenLabs·Groq·OpenAI)를 켜거나 Chrome을 사용해 주세요.', 'Device speech recognition is not supported in this browser. Enable Cloud STT in Voice Settings or use Chrome.'));
  return;
 }
 voiceActive = true;
 voiceBaseText = ($('ktmInput')?.value || '').trimEnd();
 updateVoiceUiState(t('듣는 중 · 디바이스 기본 (입력창 확인 후 전송)', 'Listening · Device STT (review before send)'));
 const rec = new SR();
 voiceSpeechRec = rec;
 rec.lang = lang === 'en' ? 'en-US' : 'ko-KR';
 rec.interimResults = true;
 rec.continuous = true;
 rec.onresult = event => {
  let finalChunk = '', interimChunk = '';
  for (let i = event.resultIndex; i < event.results.length; i++) {
   const tr = event.results[i][0]?.transcript || '';
   if (event.results[i].isFinal) finalChunk += tr;
   else interimChunk += tr;
  }
  if (finalChunk.trim()) applyTranscriptToInput(voiceBaseText, finalChunk, true);
  if (interimChunk.trim()) applyTranscriptToInput(voiceBaseText, interimChunk, false);
 };
 rec.onerror = event => {
  if (event.error !== 'no-speech' && event.error !== 'aborted') {
   status('ktmStatus', t('음성 인식 오류: ', 'Speech error: ') + event.error);
  }
  void stopVoiceInput();
 };
 rec.onend = () => { if (voiceActive) void stopVoiceInput(); };
 try { rec.start(); } catch (err) {
  void stopVoiceInput();
  status('ktmStatus', t('마이크 시작 실패: ', 'Failed to start mic: ') + err.message);
 }
}
async function toggleVoiceInput() {
 if (voiceActive) { await stopVoiceInput(); return; }
 status('ktmStatus', '');
 const eng = effectiveVoiceEngine();
 if (eng === 'cloud') await startDirectCloudVoiceInput();
 else if (eng === 'livekit') await startLiveKitVoiceInput();
 else startDeviceVoiceInput();
}
async function loadVoiceConfig() {
 try {
  const cfg = await api('/api/voice/config');
  if (cfg && typeof cfg === 'object') {
   voiceServerCfg = { ...voiceServerCfg, ...cfg };
   updateVoiceUiState();
   renderMessengerIfOpen();
  }
 } catch {}
}
function defaultDirectModelForProvider(p) {
 if (p === 'elevenlabs') return 'scribe_v2';
 if (p === 'groq') return 'whisper-large-v3-turbo';
 if (p === 'openai') return 'gpt-4o-mini-transcribe';
 if (p === 'cohere') return 'cohere-transcribe-2.0';
 if (p === 'tinyasr') return 'tinyasr';
 return 'nova-3';
}
function syncVoiceProviderFields(resetDefaultModel = false) {
 const p = ($('voiceProviderSelect')?.value || 'device').trim();
 const isLk = p === 'livekit';
 const isDev = p === 'device';
 if ($('voiceDirectFields')) $('voiceDirectFields').hidden = isLk || isDev;
 // LiveKit Call fields stay ALWAYS visible so users can pair Direct STT + ElevenLabs TTS + LiveKit Calls.
 const lkBadge = $('voiceLkCallBadge');
 if (lkBadge) {
  if (voiceServerCfg.livekit_enabled && voiceServerCfg.worker_online) {
   lkBadge.className = 'badge ok';
   lkBadge.textContent = t('통화 준비됨', 'Ready');
  } else if (voiceServerCfg.livekit_enabled) {
   lkBadge.className = 'badge warn';
   lkBadge.textContent = t('통화 서버 대기 중', 'Call server offline');
  } else {
   lkBadge.className = 'badge';
   lkBadge.textContent = t('선택 · 미설정', 'Optional');
  }
 }
 if (!isLk && !isDev) {
  const labelMap = {
   deepgram: 'Deepgram API Key',
   elevenlabs: t('ElevenLabs API Key (비우면 TTS 키 자동 공유)', 'ElevenLabs API Key (optional if shared with TTS)'),
   groq: 'Groq API Key',
   openai: 'OpenAI API Key',
   cohere: 'Cohere API Key',
  };
  const phMap = { deepgram: 'dg_xxxxxxxx…', elevenlabs: 'sk_xxxxxxxx…', groq: 'gsk_xxxxxxxx…', openai: 'sk-xxxxxxxx…', cohere: 'co_xxxxxxxx...' };
  // TinyASR runs on the hub: there is no key or model to fill in, only the language.
  const isLocal = p === 'tinyasr';
  if ($('voiceDirectKeyField')) $('voiceDirectKeyField').hidden = isLocal;
  if ($('voiceDirectModelField')) $('voiceDirectModelField').hidden = isLocal;
  if ($('voiceTinyAsrNote')) $('voiceTinyAsrNote').hidden = !isLocal;
  if ($('voiceDirectKeyLabel')) $('voiceDirectKeyLabel').textContent = labelMap[p] || 'API Key';
  if ($('voiceDirectKey')) {
   const isSameSaved = voiceServerCfg.direct_api_key_set && voiceServerCfg.direct_provider === p;
   const canShareTts = p === 'elevenlabs' && voiceServerCfg.tts_api_key_set && voiceServerCfg.tts_provider === 'elevenlabs';
   $('voiceDirectKey').placeholder = isSameSaved
    ? t('저장됨 (' + (voiceServerCfg.direct_api_key_hint || '***') + ') — 변경 시 입력', 'Saved (' + (voiceServerCfg.direct_api_key_hint || '***') + ') — enter to replace')
    : (canShareTts
      ? t('TTS ElevenLabs 키 자동 공유됨 (' + (voiceServerCfg.tts_api_key_hint || '***') + ')', 'Reusing ElevenLabs TTS key (' + (voiceServerCfg.tts_api_key_hint || '***') + ')')
      : (phMap[p] || 'API Key'));
  }
  if ($('voiceDirectModel')) {
   const defModel = defaultDirectModelForProvider(p);
   $('voiceDirectModel').placeholder = defModel;
   if (resetDefaultModel || !$('voiceDirectModel').value.trim()) {
    $('voiceDirectModel').value = defModel;
   }
  }
 }
}
function defaultTtsDefaults(p) {
 if (p === 'elevenlabs') return { model: 'eleven_multilingual_v2', voice: '21m00Tcm4TlvDq8ikWAM', label: 'ElevenLabs API Key', ph: 'sk_xxxxxxxx…' };
 if (p === 'google') return { model: 'ko-KR-Neural2-A', voice: 'ko-KR-Neural2-A', label: 'Google Cloud TTS API Key', ph: 'AIzaSyxxxxxx…' };
 if (p === 'deepgram') return { model: 'aura-2-thalia-en', voice: 'aura-2-thalia-en', label: 'Deepgram API Key (비우면 STT 키 공유)', ph: 'dg_xxxxxxxx…' };
 return { model: 'gpt-4o-mini-tts', voice: 'coral', label: 'OpenAI API Key (비우면 STT 키 공유)', ph: 'sk-xxxxxxxx…' };
}
function syncVoiceTtsFields(resetDefaults = false) {
 const tp = ($('voiceTtsProviderSelect')?.value || 'device').trim();
 const isDev = tp === 'device';
 if ($('voiceTtsFields')) $('voiceTtsFields').hidden = isDev;
 if (!isDev) {
  const d = defaultTtsDefaults(tp);
  if ($('voiceTtsKeyLabel')) $('voiceTtsKeyLabel').textContent = d.label;
  if ($('voiceTtsKey')) {
   const same = voiceServerCfg.tts_api_key_set && voiceServerCfg.tts_provider === tp;
   $('voiceTtsKey').placeholder = same
    ? (voiceServerCfg.tts_reusing_stt_key
      ? t('STT API 키 자동 공유됨 (' + (voiceServerCfg.tts_api_key_hint || '***') + ')', 'Reusing STT API key (' + (voiceServerCfg.tts_api_key_hint || '***') + ')')
      : t('저장됨 (' + (voiceServerCfg.tts_api_key_hint || '***') + ') — 변경 시 입력', 'Saved (' + (voiceServerCfg.tts_api_key_hint || '***') + ') — enter to replace'))
    : d.ph;
  }
  if ($('voiceTtsVoice')) {
   $('voiceTtsVoice').placeholder = d.voice;
   if (resetDefaults || !$('voiceTtsVoice').value.trim()) $('voiceTtsVoice').value = d.voice;
  }
  if ($('voiceTtsModel')) {
   $('voiceTtsModel').placeholder = d.model;
   if (resetDefaults || !$('voiceTtsModel').value.trim()) $('voiceTtsModel').value = d.model;
  }
 }
}
function setVoiceRealtimeVoiceValue(rawVoice) {
 const sel = $('voiceRealtimeVoice');
 if (!sel) return;
 const voice = String(rawVoice || 'coral').trim() || 'coral';
 const exists = Array.from(sel.options).some(opt => opt.value === voice);
 if (!exists) {
  const opt = document.createElement('option');
  opt.value = voice;
  opt.textContent = voice;
  sel.appendChild(opt);
 }
 sel.value = voice;
}
function syncVoiceCallConfigInputs() {
 if ($('voiceCallModeSelect')) $('voiceCallModeSelect').value = voiceServerCfg.call_mode === 'realtime' ? 'realtime' : 'pipeline';
 if ($('voiceRealtimeModel')) $('voiceRealtimeModel').value = voiceServerCfg.realtime_model || 'openai/gpt-realtime-2.1';
 setVoiceRealtimeVoiceValue(voiceServerCfg.realtime_voice || 'coral');
 if ($('voiceCallAutoSummary')) $('voiceCallAutoSummary').checked = voiceServerCfg.call_auto_summary !== false;
 if ($('voiceCallAutoTask')) $('voiceCallAutoTask').checked = voiceServerCfg.call_auto_task === true;
 if ($('voiceSaveTranscript')) $('voiceSaveTranscript').checked = voiceServerCfg.save_transcript === true;
 if ($('voiceCallTaskMode')) {
  const rawMode = String(voiceServerCfg.call_task_mode || (voiceServerCfg.call_auto_task === true ? 'auto_create' : 'off'));
  $('voiceCallTaskMode').value = ['off','auto_create','proposal_review'].includes(rawMode) ? rawMode : 'off';
 }
 syncVoiceCallModeFields();
}
function syncVoiceCallModeFields() {
 const mode = ($('voiceCallModeSelect')?.value || 'pipeline').trim() === 'realtime' ? 'realtime' : 'pipeline';
 if ($('voiceRealtimeFields')) $('voiceRealtimeFields').hidden = mode !== 'realtime';
 if (mode === 'realtime') {
  if ($('voiceRealtimeModel') && !$('voiceRealtimeModel').value.trim()) $('voiceRealtimeModel').value = 'openai/gpt-realtime-2.1';
  if ($('voiceRealtimeVoice') && !$('voiceRealtimeVoice').value.trim()) $('voiceRealtimeVoice').value = 'coral';
 }
}
async function openVoiceSettingsDialog() {
 await loadVoiceConfig();
 const dlg = $('voiceSettingsDialog'); if (!dlg) return;
 const cfgProvider = String(voiceServerCfg.provider || '');
 const cloudConfigured = !!(voiceServerCfg.direct_stt_enabled || voiceServerCfg.livekit_enabled);
 const initialProvider = (cfgProvider && cfgProvider !== 'none')
  ? cfgProvider
  : (cloudConfigured ? (voiceServerCfg.direct_provider || 'deepgram') : 'device');
 if ($('voiceProviderSelect')) $('voiceProviderSelect').value = initialProvider;
 if ($('voiceDirectKey')) $('voiceDirectKey').value = '';
 if ($('voiceDirectModel')) $('voiceDirectModel').value = voiceServerCfg.direct_model || defaultDirectModelForProvider(initialProvider);
 if ($('voiceLkUrl')) $('voiceLkUrl').value = voiceServerCfg.url || '';
 if ($('voiceLkKey')) {
  $('voiceLkKey').value = '';
  $('voiceLkKey').placeholder = voiceServerCfg.api_key_set
   ? t('저장됨 (' + (voiceServerCfg.api_key_hint || '***') + ') — 변경 시 입력', 'Saved (' + (voiceServerCfg.api_key_hint || '***') + ') — enter to replace')
   : 'APIxxxxxxxxxxxx';
 }
 if ($('voiceLkSecret')) {
  $('voiceLkSecret').value = '';
  $('voiceLkSecret').placeholder = voiceServerCfg.api_secret_set
   ? t('저장됨 · 바꿀 때만 입력', 'Saved · enter only to replace')
   : 'API Secret';
 }
 if ($('voiceLkModel')) $('voiceLkModel').value = voiceServerCfg.model || 'deepgram/nova-3';
 if ($('voiceLkLang')) $('voiceLkLang').value = voiceServerCfg.language || 'ko';
 syncVoiceCallConfigInputs();
 if ($('voiceEngineSelect')) $('voiceEngineSelect').value = voiceEnginePref === 'device' ? 'device' : 'auto';
 const initialTts = voiceServerCfg.tts_provider || 'device';
 if ($('voiceTtsProviderSelect')) $('voiceTtsProviderSelect').value = initialTts;
 if ($('voiceTtsKey')) $('voiceTtsKey').value = '';
 if ($('voiceTtsVoice')) $('voiceTtsVoice').value = voiceServerCfg.tts_voice || (initialTts !== 'device' ? defaultTtsDefaults(initialTts).voice : '');
 if ($('voiceTtsModel')) $('voiceTtsModel').value = voiceServerCfg.tts_model || (initialTts !== 'device' ? defaultTtsDefaults(initialTts).model : '');
 syncVoiceProviderFields(false);
 syncVoiceTtsFields(false);
 const badge = $('voiceSettingsBadge');
 if (badge) {
  badge.hidden = false;
  if (voiceServerCfg.direct_stt_enabled && voiceServerCfg.provider !== 'livekit') {
   badge.className = 'inline-status success';
   badge.textContent = t('✅ ' + voiceProviderShortLabel() + ' 음성 인식이 바로 사용 가능합니다', '✅ ' + voiceProviderShortLabel() + ' speech recognition is ready to use');
  } else if (voiceServerCfg.livekit_enabled && voiceServerCfg.worker_online) {
   badge.className = 'inline-status success';
   badge.textContent = t('✅ 실시간 통화 서버가 준비되었습니다', '✅ Live call server is ready');
  } else if (voiceServerCfg.livekit_enabled) {
   badge.className = 'inline-status';
   badge.textContent = t('⚠️ 실시간 통화 서버가 아직 연결되지 않았습니다 — 기본 턴제 통화는 사용할 수 있습니다', '⚠️ Live call server offline — basic turn-based calls still work');
  } else {
   badge.className = 'inline-status';
   badge.textContent = t('⚪ 클라우드 STT 미설정 — 현재 디바이스 기본 내장 STT 사용 중', '⚪ Cloud STT not configured — using built-in device STT');
  }
 }
 status('voiceSettingsStatus', '');
 if (!dlg.open) dlg.showModal();
}
if ($('ktmVoiceBtn')) $('ktmVoiceBtn').addEventListener('click', () => { void toggleVoiceInput(); });
if ($('ktmVoiceStopBtn')) $('ktmVoiceStopBtn').addEventListener('click', () => { void stopVoiceInput(); });
if ($('ktmVoiceCfgBtn')) $('ktmVoiceCfgBtn').addEventListener('click', () => { void openVoiceSettingsDialog(); });
if ($('openVoiceSettingsFromToken')) $('openVoiceSettingsFromToken').addEventListener('click', () => {
 if ($('tokenDialog')?.open) $('tokenDialog').close();
 void openVoiceSettingsDialog();
});
if ($('ktmVoiceEngineToggle')) $('ktmVoiceEngineToggle').addEventListener('click', async () => {
 if (!hasCloudVoiceConfigured()) {
  await openVoiceSettingsDialog();
  return;
 }
 const next = effectiveVoiceEngine() === 'device' ? 'auto' : 'device';
 voiceEnginePref = next;
 try { localStorage.setItem('peers_bridge.voiceEngine', next); } catch {}
 const wasActive = voiceActive;
 if (wasActive) await stopVoiceInput();
 updateVoiceUiState();
 if (wasActive) await toggleVoiceInput();
});
if ($('voiceProviderSelect')) $('voiceProviderSelect').addEventListener('change', () => syncVoiceProviderFields(true));
if ($('voiceTtsProviderSelect')) $('voiceTtsProviderSelect').addEventListener('change', () => syncVoiceTtsFields(true));
if ($('voiceCallModeSelect')) $('voiceCallModeSelect').addEventListener('change', () => syncVoiceCallModeFields());
if ($('voiceCallTaskMode')) $('voiceCallTaskMode').addEventListener('change', () => {
 const mode = ($('voiceCallTaskMode')?.value || 'off').trim();
 if ($('voiceCallAutoTask')) $('voiceCallAutoTask').checked = mode === 'auto_create';
 if (mode === 'proposal_review' && $('voiceSaveTranscript') && !$('voiceSaveTranscript').checked) {
  $('voiceSaveTranscript').checked = true;
 }
});
if ($('voiceSaveTranscript')) $('voiceSaveTranscript').addEventListener('change', () => {
 if (!$('voiceSaveTranscript').checked && ($('voiceCallTaskMode')?.value || '') === 'proposal_review') {
  $('voiceCallTaskMode').value = 'off';
 }
});
document.querySelectorAll('.voice-lk-preset').forEach(btn => {
 btn.addEventListener('click', () => {
  const m = btn.getAttribute('data-model') || '';
  if (m && $('voiceLkModel')) $('voiceLkModel').value = m;
 });
});
if ($('voiceSettingsCloseX')) $('voiceSettingsCloseX').addEventListener('click', () => $('voiceSettingsDialog')?.close());
if ($('voiceSettingsCloseBtn')) $('voiceSettingsCloseBtn').addEventListener('click', () => $('voiceSettingsDialog')?.close());
if ($('voiceSettingsDialog')) $('voiceSettingsDialog').addEventListener('click', e => { if (e.target === $('voiceSettingsDialog')) $('voiceSettingsDialog').close(); });
function buildVoiceSettingsPayload() {
 const provider = ($('voiceProviderSelect')?.value || 'deepgram').trim();
 const ttsProvider = ($('voiceTtsProviderSelect')?.value || 'device').trim();
 const lkUrl = ($('voiceLkUrl')?.value || '').trim();
 const lkKey = ($('voiceLkKey')?.value || '').trim();
 const lkSecret = ($('voiceLkSecret')?.value || '').trim();
 const lkModel = ($('voiceLkModel')?.value || 'deepgram/nova-3').trim();
 const callPart = {
  call_mode: ($('voiceCallModeSelect')?.value || 'pipeline').trim() === 'realtime' ? 'realtime' : 'pipeline',
  realtime_model: ($('voiceRealtimeModel')?.value || 'openai/gpt-realtime-2.1').trim(),
  realtime_voice: ($('voiceRealtimeVoice')?.value || 'coral').trim(),
  call_auto_summary: Boolean($('voiceCallAutoSummary')?.checked ?? true),
  call_auto_task: Boolean($('voiceCallAutoTask')?.checked ?? false),
  save_transcript: Boolean($('voiceSaveTranscript')?.checked ?? false),
  call_task_mode: ($('voiceCallTaskMode')?.value || 'off').trim(),
 };
 const lkPart = {
  ...(lkUrl ? { url: lkUrl } : {}),
  ...(lkKey ? { api_key: lkKey } : {}),
  ...(lkSecret ? { api_secret: lkSecret } : {}),
  model: lkModel,
 };
 const ttsPart = {
  tts_provider: ttsProvider,
  ...(ttsProvider !== 'device' ? {
   tts_api_key: ($('voiceTtsKey')?.value || '').trim(),
   tts_voice: ($('voiceTtsVoice')?.value || '').trim(),
   tts_model: ($('voiceTtsModel')?.value || '').trim(),
  } : {}),
 };
 if (provider === 'livekit') {
  return {
   provider: 'livekit',
   url: lkUrl,
   api_key: lkKey,
   api_secret: lkSecret,
   model: lkModel,
   language: ($('voiceLkLang')?.value || 'ko').trim(),
   ...callPart,
   ...ttsPart,
  };
 }
 if (provider === 'device') {
  return {
   provider: 'device',
   language: ($('voiceLkLang')?.value || 'ko').trim(),
   ...lkPart,
   ...callPart,
   ...ttsPart,
  };
 }
 return {
  provider,
  direct_api_key: ($('voiceDirectKey')?.value || '').trim(),
  direct_model: ($('voiceDirectModel')?.value || defaultDirectModelForProvider(provider)).trim(),
  language: ($('voiceLkLang')?.value || 'ko').trim(),
  ...lkPart,
  ...callPart,
  ...ttsPart,
 };
}
if ($('voiceSettingsForm')) $('voiceSettingsForm').addEventListener('submit', async e => {
 e.preventDefault();
 const saveBtn = $('voiceSettingsSaveBtn'); if (saveBtn) saveBtn.disabled = true;
 try {
  const pref = $('voiceEngineSelect')?.value === 'device' ? 'device' : 'auto';
  voiceEnginePref = pref;
  try { localStorage.setItem('peers_bridge.voiceEngine', pref); } catch {}
  const payload = buildVoiceSettingsPayload();
  const res = await api('/api/voice/config', { method: 'PUT', body: JSON.stringify(payload) });
  voiceServerCfg = { ...voiceServerCfg, ...res };
  voiceCatalogCache = null;
  voiceCatalogPromise = null;
  void loadVoiceCatalog(true);
  updateVoiceUiState();
  renderMessengerIfOpen();
  const enabled = !!(res.direct_stt_enabled || res.livekit_enabled);
  const tiny = payload.provider === 'tinyasr' && res.tinyasr?.state !== 'ready';
  status('voiceSettingsStatus', tiny ? t('✅ 저장했습니다. TinyASR 모델을 받는 중이라 1분쯤 뒤부터 쓸 수 있습니다. 음성 인식 테스트로 확인해 주세요.', '✅ Saved. The TinyASR model is downloading and will be ready in about a minute. Press Test Speech Recognition to check.') : enabled ? t('✅ 저장 완료! ' + voiceProviderShortLabel() + ' 음성 입력이 활성화되었습니다.', '✅ Saved! ' + voiceProviderShortLabel() + ' voice input is now enabled.') : t('✅ 저장되었습니다. API 키를 입력하면 클라우드 STT가 활성화됩니다.', '✅ Saved. Enter an API key to enable cloud STT.'), 'success');
  if ($('voiceDirectKey')) $('voiceDirectKey').value = '';
  if ($('voiceLkKey')) $('voiceLkKey').value = '';
  if ($('voiceLkSecret')) $('voiceLkSecret').value = '';
  syncVoiceProviderFields(false);
 } catch (err) {
  status('voiceSettingsStatus', err.message || String(err));
 } finally {
  if (saveBtn) saveBtn.disabled = false;
 }
});
if ($('voiceSettingsTestBtn')) $('voiceSettingsTestBtn').addEventListener('click', async () => {
 const testBtn = $('voiceSettingsTestBtn');
 if (testBtn) testBtn.disabled = true;
 status('voiceSettingsStatus', t('⏳ STT API 연결 상태를 확인하는 중…', '⏳ Testing STT connection…'), 'info');
 try {
  const payload = buildVoiceSettingsPayload();
  const res = await api('/api/voice/test', { method: 'POST', body: JSON.stringify(payload) });
  voiceServerCfg = { ...voiceServerCfg, worker_online: !!res.worker_online };
  const msg = res.detail || (res.ok ? t('✅ 연결 테스트 성공!', '✅ Connection test succeeded!') : t('❌ 연결 테스트 실패', '❌ Connection test failed'));
  status('voiceSettingsStatus', res.ok ? '✅ ' + msg : (res.server_auth_ok ? '⚠️ ' + msg : '❌ ' + msg), res.ok ? 'success' : (res.server_auth_ok ? 'info' : 'error'));
 } catch (err) {
  status('voiceSettingsStatus', '❌ ' + (err.message || String(err)), 'error');
 } finally {
  if (testBtn) testBtn.disabled = false;
 }
});
if ($('voiceLkTestBtn')) $('voiceLkTestBtn').addEventListener('click', async () => {
 const lkBtn = $('voiceLkTestBtn');
 if (lkBtn) lkBtn.disabled = true;
 status('voiceSettingsStatus', t('⏳ 실시간 통화 서버 상태를 확인하는 중…', '⏳ Testing live call server…'), 'info');
 try {
  const payload = {
   provider: 'livekit',
   url: ($('voiceLkUrl')?.value || '').trim(),
   api_key: ($('voiceLkKey')?.value || '').trim(),
   api_secret: ($('voiceLkSecret')?.value || '').trim(),
   model: ($('voiceLkModel')?.value || 'deepgram/nova-3').trim(),
   language: ($('voiceLkLang')?.value || 'ko').trim(),
  };
  const res = await api('/api/voice/test', { method: 'POST', body: JSON.stringify(payload) });
  voiceServerCfg = { ...voiceServerCfg, worker_online: !!res.worker_online };
  syncVoiceProviderFields(false);
  const msg = res.detail || (res.ok ? t('✅ LiveKit 통화 준비 완료!', '✅ LiveKit call ready!') : t('❌ LiveKit 연결 실패', '❌ LiveKit test failed'));
  status('voiceSettingsStatus', res.ok ? '✅ ' + msg : (res.server_auth_ok ? '⚠️ ' + msg : '❌ ' + msg), res.ok ? 'success' : (res.server_auth_ok ? 'info' : 'error'));
 } catch (err) {
  status('voiceSettingsStatus', '❌ ' + (err.message || String(err)), 'error');
 } finally {
  if (lkBtn) lkBtn.disabled = false;
 }
});
if ($('voiceTtsTestBtn')) $('voiceTtsTestBtn').addEventListener('click', async () => {
 const testBtn = $('voiceTtsTestBtn');
 if (testBtn) testBtn.disabled = true;
 status('voiceSettingsStatus', t('⏳ TTS API 연결 상태를 확인하는 중…', '⏳ Testing TTS connection…'), 'info');
 try {
  const payload = buildVoiceSettingsPayload();
  const res = await api('/api/voice/tts/test', { method: 'POST', body: JSON.stringify(payload) });
  const msg = res.detail || (res.ok ? t('✅ TTS 테스트 성공!', '✅ TTS test succeeded!') : t('❌ TTS 테스트 실패', '❌ TTS test failed'));
  status('voiceSettingsStatus', res.ok ? '✅ ' + msg : '❌ ' + msg, res.ok ? 'success' : 'error');
 } catch (err) {
  status('voiceSettingsStatus', '❌ ' + (err.message || String(err)), 'error');
 } finally {
  if (testBtn) testBtn.disabled = false;
 }
});
if ($('voiceSettingsClearBtn')) $('voiceSettingsClearBtn').addEventListener('click', async () => {
 try {
  const res = await api('/api/voice/config', { method: 'DELETE' });
  voiceServerCfg = { ...voiceServerCfg, ...res };
  voiceCatalogCache = null;
  voiceCatalogPromise = null;
  updateVoiceUiState();
  renderMessengerIfOpen();
  if ($('voiceLkUrl')) $('voiceLkUrl').value = voiceServerCfg.url || '';
  if ($('voiceLkKey')) $('voiceLkKey').value = '';
  if ($('voiceLkSecret')) $('voiceLkSecret').value = '';
  syncVoiceCallConfigInputs();
  status('voiceSettingsStatus', t('LiveKit 키 설정이 초기화되었습니다.', 'LiveKit credentials cleared.'), 'success');
 } catch (err) {
  status('voiceSettingsStatus', err.message || String(err));
 }
});

