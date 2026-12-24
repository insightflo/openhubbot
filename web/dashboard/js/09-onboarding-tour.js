// --- Stage 4 PR-1a: Lightweight --teal Spotlight Onboarding Tour ---
// Additive module: a zero-dependency, non-modal spotlight tour for the simple
// mode header. 4 stops in CEO order (Board -> Chat -> Inbox -> Add bot) with
// fallback target selectors for controls hidden on mobile or behind
// #moreToolsMenu. The spotlight is pure CSS (the ring's huge box-shadow paints
// the dimmed cutout; no canvas/SVG/clip-path), positioned from
// getBoundingClientRect with safe viewport clamping at 1280px and 360px, and
// gracefully centers the card when no target is visible. Public API:
// window.openHubBotTour / openHubBotTour / closeHubBotTour /
// isHubBotTourDismissed / resetHubBotTour / hubBotTourStepAction. Skip
// persists peers_bridge.tourDismissed=1 (try/catch safe); Escape closes
// cleanly without dismissal so replay stays effortless. KO/EN copy follows
// document.documentElement.lang via MutationObserver (no polling).
const HBT_TOUR_KEY = 'peers_bridge.tourDismissed';
const HBT_TOUR_STEPS = [
 { id: 'board', targets: ['#toggleBoard'],
  ko: ['현황판에서 업무를 한눈에', '보드·리스트·일정으로 모든 업무 상태를 확인합니다.'],
  en: ['Track tasks on the Board', 'View all tasks across Board, List, and Schedule.'] },
 { id: 'chat', targets: ['#openMessenger'],
  ko: ['대화방에서 봇과 협업', '허브봇과 1:1 또는 주제방에서 바로 지시하고 결과를 받습니다.'],
  en: ['Work with bots in Chat', 'Message HubBot directly or inside topic rooms.'] },
 { id: 'inbox', targets: ['#simplePendingPill:not([hidden])', '#openCeoInboxBtn', '#moreToolsBtn', '#mobileMenuBtn'],
  ko: ['인박스에서 승인·요약 모아보기', '승인·막힘·활동 피드·오늘 요약·공유 진척을 탭 4개로 한곳에서 확인합니다.'],
  en: ['Review approvals & summaries in Inbox', 'Check approvals, activity feed, today summary, and shared progress in one 4-tab view.'] },
 { id: 'add_bot', targets: ['#newPeer', '#getStartedBtn', '#moreToolsBtn', '#mobileMenuBtn'],
  ko: ['첫 봇 추가하기', '봇 추가 마법사로 PC·클라우드·앱봇을 연결하세요. 연결 전에 허브봇이 로컬 환경을 먼저 확인합니다.'],
  en: ['Add your first bot', 'Connect a PC, cloud, or app bot. HubBot checks your hub & local setup first.'] },
];
let hbtTourState = null, hbtTourOverlay = null, hbtTourRing = null, hbtTourCard = null;
let hbtTourStepEl = null, hbtTourTitleEl = null, hbtTourBodyEl = null;
let hbtTourSkipBtn = null, hbtTourPrevBtn = null, hbtTourNextBtn = null;

function hbtIsEnglish() {
 try { return String((document.documentElement || {}).lang || '').toLowerCase() === 'en'; } catch { return false; }
}
// Guarded DOM writes only, so the lang MutationObserver never loops.
function hbtSetText(node, value) { if (node && node.textContent !== value) node.textContent = value; }
function hbtTourStore() {
 try { return (typeof localStorage !== 'undefined' && localStorage) ? localStorage : null; } catch { return null; }
}
function isHubBotTourDismissed() { const store = hbtTourStore(); return Boolean(store && store.getItem(HBT_TOUR_KEY) === '1'); }
function hbtWriteDismissed(dismissed) {
 const store = hbtTourStore();
 if (!store) return;
 try { if (dismissed) store.setItem(HBT_TOUR_KEY, '1'); else store.removeItem(HBT_TOUR_KEY); } catch {}
}
function resetHubBotTour() { hbtWriteDismissed(false); }
function hbtClampNum(value, min, max) { if (!isFinite(value)) value = min; if (max < min) max = min; return Math.max(min, Math.min(value, max)); }
// #id selectors resolve through getElementById so headless/fake DOMs without
// querySelector keep working; the real browser always uses querySelector.
function hbtQuerySelector(selector) {
 const sel = String(selector || '');
 try { if (typeof document.querySelector === 'function') return document.querySelector(sel); } catch {}
 const idMatch = /^#([A-Za-z][A-Za-z0-9_-]*)$/.exec(sel);
 if (idMatch && typeof $ === 'function') return $(idMatch[1]);
 return null;
}
function hbtTargetRect(el) {
 let rect = null;
 try { rect = el.getBoundingClientRect(); } catch { rect = null; }
 if (!rect || !isFinite(rect.left) || !isFinite(rect.top)) return null;
 return { left: rect.left, top: rect.top, width: Math.max(0, Number(rect.width) || 0), height: Math.max(0, Number(rect.height) || 0) };
}
function hbtIsTargetVisible(el) {
 if (!el || el.hidden) return false;
 try { if (typeof el.closest === 'function' && el.closest('[hidden]')) return false; } catch {}
 const rect = hbtTargetRect(el);
 return Boolean(rect && rect.width > 0 && rect.height > 0);
}
function hbtFindTarget(step) {
 for (const selector of step.targets) {
  const el = hbtQuerySelector(selector);
  if (hbtIsTargetVisible(el)) return el;
 }
 return null;
}
function hbtViewport() {
 let vw = 0, vh = 0;
 try { vw = window.innerWidth || (document.documentElement && document.documentElement.clientWidth) || 0; vh = window.innerHeight || (document.documentElement && document.documentElement.clientHeight) || 0; } catch {}
 if (!vw || vw < 120) vw = 360;
 if (!vh || vh < 120) vh = 640;
 return { vw, vh };
}
function hbtCardSize() {
 let w = 0, h = 0;
 try { w = Number(hbtTourCard.offsetWidth) || 0; h = Number(hbtTourCard.offsetHeight) || 0; } catch {}
 if (!w || !h) { const rect = hbtTargetRect(hbtTourCard); if (rect) { w = rect.width; h = rect.height; } }
 return { w: w || 320, h: h || 200 };
}
// Viewport-clamped placement: the ring never crosses the viewport edge and
// the card (max-width min(340px, 100vw - 24px) in CSS) stays fully inside,
// so a 360px screen never overflows horizontally.
function hbtPositionTour(target) {
 if (!hbtTourCard) return;
 const vp = hbtViewport();
 const pad = 10;
 const card = hbtCardSize();
 let ringLeft = 0, ringTop = 0, ringW = 0, ringH = 0;
 let hasRing = false;
 const rect = target ? hbtTargetRect(target) : null;
 if (rect) {
  hasRing = true;
  ringW = hbtClampNum(rect.width, 0, Math.max(0, vp.vw - pad * 2));
  ringH = hbtClampNum(rect.height, 0, Math.max(0, vp.vh - pad * 2));
  ringLeft = hbtClampNum(rect.left, pad, Math.max(pad, vp.vw - pad - ringW));
  ringTop = hbtClampNum(rect.top, pad, Math.max(pad, vp.vh - pad - ringH));
 }
 if (hbtTourRing) {
  hbtTourRing.hidden = !hasRing;
  hbtTourRing.style.left = Math.round(ringLeft) + 'px';
  hbtTourRing.style.top = Math.round(ringTop) + 'px';
  hbtTourRing.style.width = Math.round(ringW) + 'px';
  hbtTourRing.style.height = Math.round(ringH) + 'px';
 }
 const minLeft = 12;
 const maxLeft = Math.max(minLeft, vp.vw - 12 - card.w);
 let left, top;
 if (hasRing) {
  left = hbtClampNum(ringLeft, minLeft, maxLeft);
  const below = ringTop + ringH + 12;
  if (below + card.h <= vp.vh - 12) top = below;
  else top = hbtClampNum(ringTop - card.h - 12, 12, Math.max(12, vp.vh - 12 - card.h));
 } else {
  left = hbtClampNum((vp.vw - card.w) / 2, minLeft, maxLeft);
  top = hbtClampNum((vp.vh - card.h) / 2, 12, Math.max(12, vp.vh - 12 - card.h));
 }
 hbtTourCard.style.left = Math.round(left) + 'px';
 hbtTourCard.style.top = Math.round(top) + 'px';
}
function hbtIsLastStep() { return Boolean(hbtTourState && hbtTourState.step >= HBT_TOUR_STEPS.length - 1); }
function hbtRenderTourStep() {
 if (!hbtTourState || !hbtTourCard) return;
 const step = HBT_TOUR_STEPS[hbtTourState.step];
 const en = hbtIsEnglish();
 hbtSetText(hbtTourStepEl, (hbtTourState.step + 1) + ' / ' + HBT_TOUR_STEPS.length);
 hbtSetText(hbtTourTitleEl, (en ? step.en : step.ko)[0]);
 hbtSetText(hbtTourBodyEl, (en ? step.en : step.ko)[1]);
 hbtSetText(hbtTourSkipBtn, en ? 'Skip' : '건너뛰기');
 hbtSetText(hbtTourPrevBtn, en ? 'Back' : '이전');
 hbtSetText(hbtTourNextBtn, hbtIsLastStep() ? (en ? 'Done' : '완료') : (en ? 'Next' : '다음'));
 if (hbtTourPrevBtn) hbtTourPrevBtn.disabled = hbtTourState.step === 0;
 const target = hbtFindTarget(step);
 hbtTourState.target = target;
 hbtPositionTour(target);
}
function hbtTourGo(step, focusPrimary) {
 if (!hbtTourState) return;
 hbtTourState.step = hbtClampNum(step, 0, HBT_TOUR_STEPS.length - 1);
 hbtRenderTourStep();
 if (focusPrimary && hbtTourNextBtn && typeof hbtTourNextBtn.focus === 'function') hbtTourNextBtn.focus();
}
function hbtOnCardKeydown(event) {
 if (!event || !hbtTourState) return;
 if (event.key === 'Escape') { event.preventDefault(); hubBotTourStepAction('close'); return; }
 if (event.key === 'ArrowRight' && !hbtIsLastStep()) { event.preventDefault(); hubBotTourStepAction('next'); return; }
 if (event.key === 'ArrowLeft' && hbtTourState.step > 0) { event.preventDefault(); hubBotTourStepAction('prev'); return; }
}
function hbtOnDocKeydown(event) { if (event && hbtTourState && event.key === 'Escape') hubBotTourStepAction('close'); }
function hbtMake(tag, className, id) {
 const el = document.createElement(tag);
 if (className) el.className = className;
 if (id) el.id = id;
 return el;
}
function hbtBuildTour() {
 if (hbtTourCard) return;
 hbtTourOverlay = hbtMake('div', 'hbt-tour-backdrop');
 hbtTourRing = hbtMake('div', 'hbt-tour-ring');
 hbtTourRing.setAttribute('aria-hidden', 'true');
 hbtTourCard = hbtMake('div', 'hbt-tour-card');
 hbtTourCard.setAttribute('role', 'dialog');
 hbtTourCard.setAttribute('aria-modal', 'false');
 hbtTourCard.setAttribute('aria-labelledby', 'hbtTourTitle');
 hbtTourCard.setAttribute('aria-describedby', 'hbtTourBody');
 hbtTourStepEl = hbtMake('span', 'hbt-tour-step', 'hbtTourStep');
 hbtTourTitleEl = hbtMake('h2', 'hbt-tour-title', 'hbtTourTitle');
 hbtTourBodyEl = hbtMake('p', 'hbt-tour-body', 'hbtTourBody');
 hbtTourSkipBtn = hbtMake('button', 'hbt-tour-skip');
 hbtTourPrevBtn = hbtMake('button', 'hbt-tour-prev');
 hbtTourNextBtn = hbtMake('button', 'hbt-tour-next');
 hbtTourSkipBtn.type = 'button';
 hbtTourPrevBtn.type = 'button';
 hbtTourNextBtn.type = 'button';
 hbtTourSkipBtn.addEventListener('click', () => hubBotTourStepAction('skip'));
 hbtTourPrevBtn.addEventListener('click', () => hubBotTourStepAction('prev'));
 hbtTourNextBtn.addEventListener('click', () => hubBotTourStepAction(hbtIsLastStep() ? 'done' : 'next'));
 hbtTourCard.addEventListener('keydown', hbtOnCardKeydown);
 const acts = hbtMake('div', 'hbt-tour-acts');
 acts.append(hbtTourSkipBtn, hbtTourPrevBtn, hbtTourNextBtn);
 hbtTourCard.append(hbtTourStepEl, hbtTourTitleEl, hbtTourBodyEl, acts);
 hbtTourOverlay.append(hbtTourRing, hbtTourCard);
}
// The single action dispatcher for every tour control (buttons, Escape,
// arrow keys, and programmatic callers like the Stage 4 PR-1b wizard).
function hubBotTourStepAction(action) {
 if (!hbtTourState) return false;
 const act = String(action || '');
 if (act === 'next') { hbtTourGo(hbtTourState.step + 1, true); return true; }
 if (act === 'prev') { hbtTourGo(hbtTourState.step - 1, true); return true; }
 if (act === 'skip') { hbtWriteDismissed(true); closeHubBotTour(true); return true; }
 if (act === 'done' || act === 'close') {
  const onComplete = hbtTourState.onComplete;
  const done = act === 'done';
  if (done) hbtWriteDismissed(true);
  closeHubBotTour(true);
  if (done && typeof onComplete === 'function') { try { onComplete(); } catch {} }
  return true;
 }
 return false;
}
function openHubBotTour(opts) {
 const options = (opts && typeof opts === 'object') ? opts : {};
 if (!options.force && isHubBotTourDismissed()) return false;
 hbtBuildTour();
 let step = Number(options.startStep);
 if (!Number.isInteger(step)) step = 0;
 step = hbtClampNum(step, 0, HBT_TOUR_STEPS.length - 1);
 let trigger = null;
 try { trigger = document.activeElement || null; } catch { trigger = null; }
 hbtTourState = { step, trigger, target: null, onComplete: typeof options.onComplete === 'function' ? options.onComplete : null };
 if (!hbtTourOverlay.parentNode) document.body.append(hbtTourOverlay);
 hbtRenderTourStep();
 try { if (typeof document.addEventListener === 'function') document.addEventListener('keydown', hbtOnDocKeydown); } catch {}
 if (typeof hbtTourNextBtn.focus === 'function') hbtTourNextBtn.focus();
 return true;
}
function closeHubBotTour(restoreFocus) {
 if (!hbtTourState) return false;
 const state = hbtTourState;
 hbtTourState = null;
 try { if (typeof document.removeEventListener === 'function') document.removeEventListener('keydown', hbtOnDocKeydown); } catch {}
 try { if (hbtTourOverlay && hbtTourOverlay.parentNode) hbtTourOverlay.remove(); } catch {}
 if (restoreFocus !== false && state.trigger && state.trigger.isConnected !== false && typeof state.trigger.focus === 'function') {
  try { state.trigger.focus(); } catch {}
 }
 return true;
}
function initHubBotTour() {
 try {
  if (typeof MutationObserver !== 'undefined' && document.documentElement) {
   const observer = new MutationObserver(() => { if (hbtTourState) hbtRenderTourStep(); });
   observer.observe(document.documentElement, { attributes: true, attributeFilter: ['lang'] });
  }
 } catch {}
 try { if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') window.addEventListener('resize', () => { if (hbtTourState) hbtPositionTour(hbtTourState.target); }); } catch {}
 try {
  if (typeof window !== 'undefined') {
   window.openHubBotTour = openHubBotTour;
   window.closeHubBotTour = closeHubBotTour;
   window.isHubBotTourDismissed = isHubBotTourDismissed;
   window.resetHubBotTour = resetHubBotTour;
   window.hubBotTourStepAction = hubBotTourStepAction;
  }
 } catch {}
}
initHubBotTour();
