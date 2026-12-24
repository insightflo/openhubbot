// --- Telephony Phone & SMS Bridge Settings ---
let telephonyConfigCache = null;
let telephonyRevealedSecret = '';
let telephonySecretVisible = false;
let telephonyConfigPromise = null;

function telephonyConfig() {
 return telephonyConfigCache && typeof telephonyConfigCache === 'object' ? telephonyConfigCache : {};
}
function telephonyDeliveryCount() {
 const value = Number(telephonyConfig().deliveries_last_hour);
 return Number.isFinite(value) ? Math.max(0, value) : 0;
}
function syncTelephonyTopbar() {
 const dot = $('telephonyActiveDot');
 if (dot) dot.hidden = !(telephonyConfigCache && telephonyConfigCache.enabled);
}
function setTelephonyStatus(message, kind = 'error') {
 status('telephonySettingsStatus', message, kind);
}
function syncTelephonyBadge() {
 const cfg = telephonyConfig(), enabled = cfg.enabled === true, count = telephonyDeliveryCount();
 const badge = $('telephonySettingsBadge');
 if (badge) {
  badge.hidden = false;
  badge.className = 'inline-status' + (enabled ? ' success' : '');
  setKubSlotIcon(badge, enabled ? 'check' : 'phone', 'sm');
  setKubBtnLabel(badge, enabled
   ? t('연동 켜짐 · 최근 1시간 ' + count + '건', 'Bridge ON · ' + count + ' alerts in the last hour')
   : t('꺼짐 · 아래 스위치로 바로 켤 수 있습니다', 'Off · use the switch below to turn it on'));
 }
 const state = $('telephonyConfigStateBadge');
 if (state) {
  state.textContent = enabled ? t('켜짐', 'ON') : t('꺼짐', 'OFF');
  state.className = 'badge' + (enabled ? ' ok' : ' off');
 }
 syncTelephonyTopbar();
}
function syncTelephonySecretDisplay() {
 const cfg = telephonyConfig();
 const node = $('telephonySecretDisplay');
 if (node) {
  if (telephonySecretVisible && telephonyRevealedSecret) node.textContent = telephonyRevealedSecret;
  else if (cfg.has_secret) node.textContent = text(cfg.secret_masked || '••••••••');
  else node.textContent = t('아직 키가 없습니다 · 켜면 자동으로 발급됩니다', 'No key yet · one is created when you turn the bridge on');
 }
 const state = $('telephonySecretStateBadge');
 if (state) state.textContent = telephonySecretVisible && telephonyRevealedSecret
  ? t('키 표시 중', 'Key visible')
  : (cfg.has_secret ? t('키 숨김', 'Key hidden') : t('키 없음', 'No key'));
}
function renderTelephonyPeerOptions(selectedValue) {
 const sel = $('telephonyDefaultPeer');
 if (!sel) return;
 const wanted = text(selectedValue != null ? selectedValue : sel.value);
 sel.textContent = '';
 const systemOpt = document.createElement('option');
 systemOpt.value = '';
 systemOpt.textContent = t('시스템 전체 알림 (기본)', 'System-wide alerts (default)');
 sel.appendChild(systemOpt);
 for (const peer of peers().filter(peer => peer && !isHuman(peer))) {
  const id = text(peer.id).trim();
  if (!id) continue;
  const opt = document.createElement('option');
  opt.value = id;
  opt.textContent = peerLabel(peer) + ' · ' + (online(peer) ? t('온라인', 'online') : t('오프라인', 'offline'));
  sel.appendChild(opt);
 }
 sel.value = wanted;
 if (sel.value !== wanted) sel.value = '';
}
function syncTelephonyDialog(cfg = telephonyConfigCache, { fillForm = true } = {}) {
 const conf = cfg && typeof cfg === 'object' ? cfg : {};
 if ($('telephonyEnabledToggle')) $('telephonyEnabledToggle').checked = conf.enabled === true;
 if (fillForm) {
  if ($('telephonyMaxPerHour')) {
   const limit = Number(conf.max_per_hour);
   $('telephonyMaxPerHour').value = Number.isFinite(limit) && limit > 0 ? String(Math.min(1000, Math.max(1, Math.round(limit)))) : '60';
  }
  if ($('telephonyAllowedNumbers')) {
   $('telephonyAllowedNumbers').value = Array.isArray(conf.allowed_numbers)
    ? conf.allowed_numbers.map(text).filter(Boolean).join('\n')
    : text(conf.allowed_numbers || '');
  }
 }
 renderTelephonyPeerOptions(fillForm ? text(conf.default_peer_id || '') : undefined);
 if ($('telephonyWebhookUrl')) $('telephonyWebhookUrl').textContent = text(conf.webhook_url) || t('연동을 켜면 표시됩니다', 'Shown after the bridge is turned on');
 syncTelephonyBadge();
 syncTelephonySecretDisplay();
}
async function loadTelephonyConfig({ force = false, silent = false } = {}) {
 if (!force && telephonyConfigCache) {
  syncTelephonyDialog(telephonyConfigCache);
  return telephonyConfigCache;
 }
 if (!force && telephonyConfigPromise) return telephonyConfigPromise;
 telephonyConfigPromise = api('/api/telephony/config').then(cfg => {
  telephonyConfigCache = cfg && typeof cfg === 'object' ? cfg : {};
  syncTelephonyDialog(telephonyConfigCache);
  return telephonyConfigCache;
 }).catch(err => {
  if (!silent) setTelephonyStatus(err && err.message ? err.message : String(err));
  return telephonyConfigCache;
 }).finally(() => {
  telephonyConfigPromise = null;
 });
 return telephonyConfigPromise;
}
async function updateTelephonyConfig(payload) {
 const res = await api('/api/telephony/config', { method: 'PUT', body: JSON.stringify(payload) });
 const merged = { ...telephonyConfig(), ...(res && typeof res === 'object' ? res : {}) };
 delete merged.webhook_secret;
 telephonyConfigCache = merged;
 if (res && res.webhook_secret) {
  telephonyRevealedSecret = text(res.webhook_secret);
  telephonySecretVisible = !!telephonyRevealedSecret;
 }
 syncTelephonyDialog(telephonyConfigCache);
 return res;
}
async function revealTelephonySecret() {
 const res = await api('/api/telephony/config/reveal', { method: 'POST', body: '{}' });
 telephonyRevealedSecret = text(res && res.webhook_secret);
 telephonySecretVisible = !!telephonyRevealedSecret;
 syncTelephonySecretDisplay();
 return telephonyRevealedSecret;
}
function buildTelephonySettingsPayload() {
 const rawLimit = Number($('telephonyMaxPerHour')?.value || 60);
 const maxPerHour = Number.isFinite(rawLimit) ? Math.min(1000, Math.max(1, Math.round(rawLimit))) : 60;
 const allowedNumbers = text($('telephonyAllowedNumbers')?.value || '')
  .split(/\r?\n/)
  .map(line => line.trim())
  .filter(Boolean);
 return {
  enabled: Boolean($('telephonyEnabledToggle')?.checked),
  default_peer_id: text($('telephonyDefaultPeer')?.value || ''),
  max_per_hour: maxPerHour,
  allowed_numbers: allowedNumbers,
 };
}
async function openTelephonySettingsDialog() {
 const dlg = $('telephonySettingsDialog');
 if (!dlg) return;
 setTelephonyStatus('', 'success');
 syncTelephonyDialog(telephonyConfig(), { fillForm: true });
 if (!dlg.open) dlg.showModal();
 await loadTelephonyConfig({ force: true });
}
function renderTelephonyIfOpen() {
 const dlg = $('telephonySettingsDialog');
 if (!dlg || !dlg.open) return;
 syncTelephonyDialog(telephonyConfig(), { fillForm: false });
}
if ($('telephonyAppBtn')) $('telephonyAppBtn').addEventListener('click', () => { void openTelephonySettingsDialog(); });
if ($('openTelephonySettingsFromToken')) $('openTelephonySettingsFromToken').addEventListener('click', () => {
 if ($('tokenDialog')?.open) $('tokenDialog').close();
 void openTelephonySettingsDialog();
});
if ($('hubbotAppBtn')) $('hubbotAppBtn').addEventListener('click', () => { void openHubBotSettingsDialog($('hubbotAppBtn')); });
// Relocate the static entry button next to #telephonyAppBtn inside the more-tools grid at runtime.
if ($('hubbotAppBtn') && $('telephonyAppBtn')) {
 const hubbotEntryGrid = $('telephonyAppBtn').parentElement;
 const hubbotEntryAnchor = $('installAppBtn');
 if (hubbotEntryGrid && $('hubbotAppBtn').parentElement !== hubbotEntryGrid) {
  hubbotEntryGrid.insertBefore($('hubbotAppBtn'), hubbotEntryAnchor && hubbotEntryAnchor.parentElement === hubbotEntryGrid ? hubbotEntryAnchor : null);
 }
}
if ($('openHubBotSettingsFromToken')) $('openHubBotSettingsFromToken').addEventListener('click', () => {
 if ($('tokenDialog')?.open) $('tokenDialog').close();
 void openHubBotSettingsDialog($('openHubBotSettingsFromToken'));
});
if ($('telephonySettingsCloseX')) $('telephonySettingsCloseX').addEventListener('click', () => $('telephonySettingsDialog')?.close());
if ($('telephonyCloseBtn')) $('telephonyCloseBtn').addEventListener('click', () => $('telephonySettingsDialog')?.close());
if ($('telephonySettingsDialog')) {
 $('telephonySettingsDialog').addEventListener('click', e => { if (e.target === $('telephonySettingsDialog')) $('telephonySettingsDialog').close(); });
 $('telephonySettingsDialog').addEventListener('close', () => {
  telephonySecretVisible = false;
  telephonyRevealedSecret = '';
  syncTelephonySecretDisplay();
 });
}
if ($('telephonyEnabledToggle')) $('telephonyEnabledToggle').addEventListener('change', async event => {
 const input = event.currentTarget;
 const next = input.checked;
 const hadSecret = !!(telephonyConfigCache && telephonyConfigCache.has_secret);
 input.disabled = true;
 setTelephonyStatus(next ? t('⏳ 연동을 켜는 중…', '⏳ Turning the bridge on…') : t('⏳ 연동을 끄는 중…', '⏳ Turning the bridge off…'), 'success');
 try {
  const res = await updateTelephonyConfig({ enabled: next });
  if (next && !text(res && res.webhook_secret) && !hadSecret) {
   try { await revealTelephonySecret(); } catch {}
  }
  const keyReady = next && !!(telephonySecretVisible && telephonyRevealedSecret);
  setTelephonyStatus(next
   ? (keyReady
    ? t('✅ 연동이 켜졌습니다. 연결 키가 아래에 표시됩니다.', '✅ Bridge is on. Your connection key is shown below.')
    : t('✅ 연동이 켜졌습니다.', '✅ Bridge is on.'))
   : t('✅ 연동이 꺼졌습니다.', '✅ Bridge is off.'), 'success');
 } catch (err) {
  input.checked = !next;
  setTelephonyStatus(err && err.message ? err.message : String(err));
 } finally {
  input.disabled = false;
 }
});
if ($('telephonyCopyUrlBtn')) $('telephonyCopyUrlBtn').addEventListener('click', async () => {
 const url = text(telephonyConfig().webhook_url);
 if (!url) {
  setTelephonyStatus(t('아직 알림 주소가 준비되지 않았습니다. 연동을 켜면 표시됩니다.', 'No alert address yet. Turn the bridge on first.'));
  return;
 }
 await copyPlainText(url, $('telephonyCopyUrlBtn'));
});
if ($('telephonyRevealSecretBtn')) $('telephonyRevealSecretBtn').addEventListener('click', async () => {
 const btn = $('telephonyRevealSecretBtn');
 btn.disabled = true;
 try {
  const secret = await revealTelephonySecret();
  setTelephonyStatus(secret ? t('연결 키를 표시했습니다.', 'Connection key is visible.') : t('표시할 연결 키가 없습니다.', 'No connection key to show.'), secret ? 'success' : 'error');
 } catch (err) {
  setTelephonyStatus(err && err.message ? err.message : String(err));
 } finally {
  btn.disabled = false;
 }
});
if ($('telephonyCopySecretBtn')) $('telephonyCopySecretBtn').addEventListener('click', async () => {
 const btn = $('telephonyCopySecretBtn');
 btn.disabled = true;
 try {
  let secret = telephonyRevealedSecret;
  if (!secret) secret = await revealTelephonySecret();
  if (!secret) throw new Error(t('아직 연결 키가 없습니다. 연동을 켜면 자동으로 발급됩니다.', 'No connection key yet. Turn the bridge on to create one.'));
  await copyPlainText(secret, btn);
 } catch (err) {
  setTelephonyStatus(err && err.message ? err.message : String(err));
 } finally {
  btn.disabled = false;
 }
});
if ($('telephonyRotateSecretBtn')) $('telephonyRotateSecretBtn').addEventListener('click', async () => {
 if (!window.confirm(t('새 연결 키를 발급하면 기존 키는 바로 사용할 수 없습니다. 계속할까요?', 'A new connection key replaces the current one right away. Continue?'))) return;
 const btn = $('telephonyRotateSecretBtn');
 btn.disabled = true;
 try {
  const res = await updateTelephonyConfig({ rotate_secret: true });
  if (!text(res && res.webhook_secret)) {
   try { await revealTelephonySecret(); } catch {}
  }
  setTelephonyStatus(t('✅ 새 연결 키를 발급했습니다. 아래 키를 다시 붙여넣어 주세요.', '✅ New connection key issued. Paste the key below again.'), 'success');
 } catch (err) {
  setTelephonyStatus(err && err.message ? err.message : String(err));
 } finally {
  btn.disabled = false;
 }
});
if ($('telephonyTestBtn')) $('telephonyTestBtn').addEventListener('click', async () => {
 const btn = $('telephonyTestBtn');
 btn.disabled = true;
 setTelephonyStatus(t('⏳ 테스트 알림을 보내는 중…', '⏳ Sending test alert…'), 'success');
 try {
  const res = await api('/api/telephony/test', { method: 'POST', body: '{}' });
  const room = text(res && res.room_id), target = text(res && res.target_id);
  const where = room ? t('방: ', 'Room: ') + room : (target ? t('대상: ', 'Target: ') + target : '');
  setTelephonyStatus('✅ ' + t('테스트 알림을 보냈습니다.', 'Test alert sent.') + (where ? ' · ' + where : ''), 'success');
 } catch (err) {
  setTelephonyStatus(err && err.message ? err.message : String(err));
 } finally {
  btn.disabled = false;
 }
});
if ($('telephonyClearBtn')) $('telephonyClearBtn').addEventListener('click', async () => {
 if (!window.confirm(t('전화·문자 연동 설정을 초기화할까요? 저장된 연결 키와 번호 설정이 지워집니다.', 'Reset phone and SMS bridge settings? This clears the saved connection key and number settings.'))) return;
 const btn = $('telephonyClearBtn');
 btn.disabled = true;
 try {
  const res = await api('/api/telephony/config', { method: 'DELETE' });
  telephonyConfigCache = { ...telephonyConfig(), ...(res && typeof res === 'object' ? res : {}) };
  telephonyRevealedSecret = '';
  telephonySecretVisible = false;
  syncTelephonyDialog(telephonyConfigCache);
  setTelephonyStatus(t('✅ 연동 설정을 초기화했습니다.', '✅ Bridge settings reset.'), 'success');
 } catch (err) {
  setTelephonyStatus(err && err.message ? err.message : String(err));
 } finally {
  btn.disabled = false;
 }
});
if ($('telephonySettingsForm')) $('telephonySettingsForm').addEventListener('submit', async event => {
 event.preventDefault();
 const saveBtn = $('telephonySaveBtn');
 if (saveBtn) saveBtn.disabled = true;
 try {
  await updateTelephonyConfig(buildTelephonySettingsPayload());
  setTelephonyStatus(t('✅ 저장했습니다.', '✅ Saved.'), 'success');
 } catch (err) {
  setTelephonyStatus(err && err.message ? err.message : String(err));
 } finally {
  if (saveBtn) saveBtn.disabled = false;
 }
});

// --- Per-Bot Voice Picker (Catalog + Preview) ---
let voiceCatalogCache = null;
let voiceCatalogPromise = null;
let peerVoicePreviewPlaying = false;

function formatVoiceCatalogLabel(v) {
 if (!v || typeof v !== 'object') return '';
 const primary = lang === 'en' ? (v.label_en || v.label_ko || v.name || v.id) : (v.label_ko || v.label_en || v.name || v.id);
 return text(primary || v.id);
}
async function loadVoiceCatalog(force = false) {
 if (!force && voiceCatalogCache) return voiceCatalogCache;
 if (!force && voiceCatalogPromise) return voiceCatalogPromise;
 voiceCatalogPromise = api('/api/voice/voices').then(res => {
  if (res && typeof res === 'object') {
   voiceCatalogCache = {
    provider: text(res.provider || ''),
    tts_enabled: Boolean(res.tts_enabled),
    presets: Array.isArray(res.presets) ? res.presets : [],
    custom_voices: Array.isArray(res.custom_voices) ? res.custom_voices : [],
   };
   const peer = selected ? peers().find(p => p.id === selected) : null;
   if (peer && !isHuman(peer) && $('editPeerVoice')) {
    populatePeerVoiceSelect(peer, { skipFetch: true });
   }
  }
  return voiceCatalogCache;
 }).catch(() => voiceCatalogCache).finally(() => {
  voiceCatalogPromise = null;
 });
 return voiceCatalogPromise;
}
function updatePeerVoiceHint(peer) {
 const hint = $('editPeerVoiceHint');
 const sel = $('editPeerVoice');
 if (!hint || !sel || !peer) return;
 const picked = sel.value.trim();
 if (!picked) {
  const effLabel = text(peer.effective_voice_label || peer.effective_voice_id || '');
  const effProv = text(peer.effective_voice_provider || '');
  if (effLabel) {
   hint.textContent = t('현재 자동 배정 목소리: ', 'Current auto-assigned voice: ') + effLabel + (effProv ? ' (' + effProv + ')' : '');
   hint.hidden = false;
  } else {
   hint.hidden = true;
  }
 } else {
  const opt = sel.selectedOptions && sel.selectedOptions[0];
  const lbl = text(opt?.dataset?.voiceLabel || opt?.textContent || picked);
  hint.textContent = t('저장 시 이 봇에 고정 적용됩니다: ', 'Pinned for this bot on save: ') + lbl;
  hint.hidden = false;
 }
}
function populatePeerVoiceSelect(peer, { skipFetch = false } = {}) {
 const sel = $('editPeerVoice');
 if (!sel || !peer) return;
 const currentOverride = text(peer.voice_id || '').trim();
 const cat = voiceCatalogCache;
 sel.replaceChildren();
 const autoOpt = document.createElement('option');
 autoOpt.value = '';
 autoOpt.textContent = t('자동 배정 (봇별 고유 목소리)', 'Auto-assigned (distinct per bot)');
 sel.append(autoOpt);
 const seen = new Set();
 if (cat && Array.isArray(cat.presets) && cat.presets.length) {
  const grp = document.createElement('optgroup');
  grp.label = t('프리셋 목소리', 'Preset Voices') + (cat.provider ? ' (' + cat.provider + ')' : '');
  for (const v of cat.presets) {
   const id = text(v && v.id).trim();
   if (!id || seen.has(id)) continue;
   seen.add(id);
   const opt = document.createElement('option');
   opt.value = id;
   const lbl = formatVoiceCatalogLabel(v);
   opt.textContent = lbl;
   opt.dataset.voiceLabel = text(v.label_ko || v.label_en || v.name || id);
   opt.dataset.voiceProvider = text(cat.provider || '');
   grp.append(opt);
  }
  if (grp.children.length) sel.append(grp);
 }
 if (cat && Array.isArray(cat.custom_voices) && cat.custom_voices.length) {
  const grp = document.createElement('optgroup');
  grp.label = t('ElevenLabs 커스텀 · 클론 목소리', 'ElevenLabs Custom / Cloned Voices');
  for (const v of cat.custom_voices) {
   const id = text(v && v.id).trim();
   if (!id || seen.has(id)) continue;
   seen.add(id);
   const opt = document.createElement('option');
   opt.value = id;
   const lbl = formatVoiceCatalogLabel(v);
   opt.textContent = lbl;
   opt.dataset.voiceLabel = text(v.label_ko || v.label_en || v.name || id);
   opt.dataset.voiceProvider = text(cat.provider || 'elevenlabs');
   grp.append(opt);
  }
  if (grp.children.length) sel.append(grp);
 }
 if (currentOverride && !seen.has(currentOverride)) {
  const opt = document.createElement('option');
  opt.value = currentOverride;
  opt.textContent = text(peer.voice_label || currentOverride);
  opt.dataset.voiceLabel = text(peer.voice_label || currentOverride);
  opt.dataset.voiceProvider = text(peer.voice_provider || '');
  sel.append(opt);
 }
 sel.value = currentOverride;
 updatePeerVoiceHint(peer);
 if (!cat && !skipFetch) void loadVoiceCatalog(false);
}
function syncPeerVoicePreviewBtn(playing) {
 peerVoicePreviewPlaying = Boolean(playing);
 const btn = $('previewPeerVoiceBtn');
 if (!btn) return;
 btn.classList.toggle('playing', peerVoicePreviewPlaying);
 setKubSlotIcon(btn, peerVoicePreviewPlaying ? 'stop' : 'play', 'sm');
 setKubBtnLabel(btn, peerVoicePreviewPlaying ? t('중지', 'Stop') : t('미리듣기', 'Preview'));
}
if ($('editPeerVoice')) {
 $('editPeerVoice').addEventListener('change', () => {
  const peer = selected ? peers().find(p => p.id === selected) : null;
  if (peer) updatePeerVoiceHint(peer);
 });
}
if ($('previewPeerVoiceBtn')) {
 $('previewPeerVoiceBtn').addEventListener('click', async () => {
  if (peerVoicePreviewPlaying || activeTtsKey === 'peer-voice-preview') {
   stopActiveTts();
   syncPeerVoicePreviewBtn(false);
   return;
  }
  const peer = selected ? peers().find(p => p.id === selected) : null;
  if (!peer) return;
  if (!voiceCatalogCache) await loadVoiceCatalog(false);
  const selectedVoiceId = ($('editPeerVoice')?.value || '').trim();
  const targetVoice = selectedVoiceId || text(peer.effective_voice_id || '');
  const previewText = t('안녕하세요, 목소리 테스트입니다.', 'Hello, this is a voice preview.');
  syncPeerVoicePreviewBtn(true);
  status('editStatus', '');
  await speakMessageText(previewText, null, 'peer-voice-preview', {
   peerId: peer.id,
   voice: targetVoice || undefined,
   tryCloudFirst: true,
   statusTarget: 'editStatus',
   onDone: () => syncPeerVoicePreviewBtn(false),
  });
 });
}

// --- Full-Duplex LiveKit & Turn-Mode Voice Call Overlay ---
const voiceCallState = {
 active: false,
 connecting: false,
 mode: 'turn', // 'livekit' | 'turn'
 turnMode: (() => { try { return localStorage.getItem('peers_bridge.call_turn_mode') === 'ptt' ? 'ptt' : 'auto'; } catch { return 'auto'; } })(), // 'auto' | 'ptt'
 pttSpeaking: false,
 pttMuteTimer: null,
 state: 'connecting', // 'connecting' | 'listening' | 'thinking' | 'speaking' | 'muted' | 'error'
 peerId: '',
 peerLabel: '',
 chatRoomId: '',
 voiceId: '',
 voiceLabel: '',
 voiceProvider: '',
 muted: false,
 startedAt: 0,
 timerId: null,
 room: null,
 turnRecording: false,
 turnSpeechRec: null,
 turnMediaRecorder: null,
 turnMediaStream: null,
 turnMediaChunks: [],
 turnDraftText: '',
 lastSeenMsgId: 0,
 spokenMsgIds: new Set(),
 renderedBotMsgIds: new Set(),
};

function formatCallDuration(ms) {
 const totalSec = Math.max(0, Math.floor(ms / 1000));
 const m = Math.floor(totalSec / 60);
 const s = totalSec % 60;
 return String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
}
function setVoiceCallNotice(msg, isErr = false) {
 const box = $('vcNotice');
 if (!box) return;
 if (!msg) {
  box.hidden = true;
  box.textContent = '';
  box.classList.remove('err');
  return;
 }
 box.hidden = false;
 box.textContent = msg;
 box.classList.toggle('err', Boolean(isErr));
}
function syncVoiceCallControlsUi() {
 const muteBtn = $('vcMuteBtn'), muteLbl = $('vcMuteLabel'), bargeBtn = $('vcBargeBtn'), bargeLbl = $('vcBargeLabel'), hangLbl = $('vcHangupLabel');
 if (bargeLbl) bargeLbl.textContent = t('말 끊기', 'Interrupt');
 if (hangLbl) hangLbl.textContent = t('통화 종료', 'End Call');
 if (bargeBtn) {
  const canBarge = voiceCallState.state === 'speaking' || voiceCallState.state === 'thinking';
  bargeBtn.classList.toggle('can-barge', canBarge);
  bargeBtn.title = t('봇 말 끊기 (Barge-in)', 'Interrupt bot (Barge-in)');
 }
 if (muteBtn && muteLbl) {
  if (voiceCallState.mode === 'turn') {
   const rec = voiceCallState.turnRecording;
   setKubSlotIcon(muteBtn, rec ? 'stop' : 'mic');
   muteBtn.classList.toggle('is-recording', rec);
   muteBtn.classList.remove('is-muted');
   muteBtn.setAttribute('aria-pressed', String(rec));
   muteLbl.textContent = rec ? t('말 끝 · 전송', 'Done · Send') : t('눌러서 말하기', 'Tap to Talk');
   muteBtn.title = rec ? t('녹음 종료 후 전송', 'Stop recording and send') : t('마이크를 켜고 말씀하세요', 'Tap to start speaking');
  } else {
   const m = voiceCallState.muted;
   setKubSlotIcon(muteBtn, m ? 'mic-off' : 'mic');
   muteBtn.classList.toggle('is-muted', m);
   muteBtn.classList.remove('is-recording');
   muteBtn.setAttribute('aria-pressed', String(m));
   muteLbl.textContent = m ? t('음소거 해제', 'Unmute') : t('음소거', 'Mute');
   muteBtn.title = m ? t('마이크 음소거 해제', 'Unmute microphone') : t('마이크 음소거', 'Mute microphone');
  }
 }
 const turnToggle = $('vcTurnToggle'), autoBtn = $('vcTurnAutoBtn'), pttModeBtn = $('vcTurnPttBtn');
 const pttBar = $('vcPttBar'), pttBtn = $('vcPttBtn'), pttCancelBtn = $('vcPttCancelBtn');
 const isLk = voiceCallState.mode === 'livekit';
 const isPtt = isLk && voiceCallState.turnMode === 'ptt';
 if (turnToggle) turnToggle.hidden = !isLk;
 if (autoBtn) {
  setKubBtnLabel(autoBtn, t('자동 감지', 'Auto'));
  autoBtn.classList.toggle('active', !isPtt);
  autoBtn.setAttribute('aria-pressed', String(!isPtt));
 }
 if (pttModeBtn) {
  setKubBtnLabel(pttModeBtn, t('무전기', 'Push-to-Talk'));
  pttModeBtn.classList.toggle('active', isPtt);
  pttModeBtn.setAttribute('aria-pressed', String(isPtt));
 }
 if (pttBar) pttBar.hidden = !isPtt;
 if (pttBtn) {
  const speaking = voiceCallState.pttSpeaking;
  pttBtn.classList.toggle('is-speaking', speaking);
  setKubSlotIcon(pttBtn, speaking ? 'stop' : 'mic', 'sm');
  setKubBtnLabel(pttBtn, speaking ? t('말 끝 · 전송', 'Done · Send') : t('눌러서 말하기', 'Tap to Speak'));
 }
 if (pttCancelBtn) {
  pttCancelBtn.hidden = !voiceCallState.pttSpeaking;
  pttCancelBtn.textContent = t('✕ 취소', '✕ Cancel');
 }
}
function setVoiceCallVisualState(nextState, customText = '') {
 voiceCallState.state = nextState;
 const dlg = $('voiceCallOverlay');
 if (dlg) dlg.dataset.state = nextState;
 const stEl = $('vcStateText');
 if (stEl) {
  if (customText) {
   stEl.textContent = customText;
  } else {
   const isPtt = voiceCallState.mode === 'livekit' && voiceCallState.turnMode === 'ptt';
   const labels = {
    connecting: t('통화 연결 중…', 'Connecting call…'),
    listening: voiceCallState.mode === 'turn'
     ? (voiceCallState.turnRecording ? t('듣고 있어요… (완료 시 ⏹ 탭)', 'Listening… (tap ⏹ to send)') : t('대기 중 · 🎙️ 버튼을 눌러 말씀하세요', 'Ready · tap 🎙️ to talk'))
     : (isPtt
      ? (voiceCallState.pttSpeaking ? t('말하는 중… 끝난 뒤 ⏹ 전송을 누르세요', 'Speaking… tap ⏹ Send when done') : t('무전기 대기 · 눌러서 말씀하세요', 'PTT ready · tap to speak'))
      : t('듣고 있어요… 말씀하세요', 'Listening… speak anytime')),
    thinking: t('봇이 생각하는 중…', 'Bot is thinking…'),
    speaking: t('봇이 말하는 중…', 'Bot is speaking…'),
    muted: t('마이크 음소거됨', 'Microphone muted'),
    error: t('연결 오류', 'Connection error'),
   };
   stEl.textContent = labels[nextState] || '';
  }
 }
 syncVoiceCallControlsUi();
}
function clearVoiceCallCaptions() {
 const log = $('vcCaptions');
 if (!log) return;
 log.replaceChildren(el('div', 'vc-cap-empty', t('실시간 자막이 여기에 표시됩니다.', 'Live captions will appear here.')));
}
function upsertVoiceCallInterimCaption(txt) {
 const log = $('vcCaptions');
 if (!log) return;
 const clean = text(txt).trim();
 const existing = log.querySelector('.vc-cap.interim');
 if (!clean) {
  if (existing) existing.remove();
  return;
 }
 const empty = log.querySelector('.vc-cap-empty');
 if (empty) empty.remove();
 if (existing) {
  existing.textContent = clean;
 } else {
  const node = el('div', 'vc-cap user interim', clean);
  log.append(node);
 }
 log.scrollTop = log.scrollHeight;
}
function appendVoiceCallCaption(role, txt) {
 const log = $('vcCaptions');
 if (!log) return;
 const clean = text(txt).trim();
 if (!clean) return;
 const empty = log.querySelector('.vc-cap-empty');
 if (empty) empty.remove();
 if (role === 'user') {
  const existingInterim = log.querySelector('.vc-cap.interim');
  if (existingInterim) existingInterim.remove();
 }
 const cls = role === 'user' ? 'vc-cap user' : (role === 'bot' ? 'vc-cap bot' : 'vc-cap sys');
 log.append(el('div', cls, clean));
 while (log.children.length > 60) log.firstElementChild.remove();
 log.scrollTop = log.scrollHeight;
}
function clearVoiceCallAudioElements() {
 const mount = $('voiceCallAudioMount');
 if (!mount) return;
 for (const a of [...mount.querySelectorAll('audio')]) {
  try { a.pause(); a.srcObject = null; a.src = ''; } catch {}
  a.remove();
 }
}
function sendLiveKitCallControl(cmdObj) {
 const room = voiceCallState.room;
 if (!room || !room.localParticipant) return;
 try {
  const encoded = new TextEncoder().encode(JSON.stringify(cmdObj));
  void room.localParticipant.publishData(encoded, { reliable: true, topic: 'call.control' });
 } catch {}
}
function handleLiveKitCallEvent(ev) {
 if (!ev || typeof ev !== 'object' || !voiceCallState.active) return;
 switch (ev.type) {
  case 'ready': {
   if (ev.peer_label) {
    voiceCallState.peerLabel = text(ev.peer_label);
    if ($('vcBotName')) $('vcBotName').textContent = voiceCallState.peerLabel;
   }
   if (ev.voice_label) {
    voiceCallState.voiceLabel = text(ev.voice_label);
    if ($('vcVoicePill')) {
     setKubBtnLabel('vcVoicePill', voiceCallState.voiceLabel);
     $('vcVoicePill').hidden = false;
    }
   }
   setVoiceCallNotice('');
   if (voiceCallState.turnMode === 'ptt') {
    sendLiveKitCallControl({ type: 'set_mode', mode: 'ptt' });
   }
   setVoiceCallVisualState(voiceCallState.muted ? 'muted' : 'listening');
   appendVoiceCallCaption('sys', t('실시간 음성 통화가 연결되었습니다', 'Real-time voice call connected'));
   break;
  }
  case 'mode_changed': {
   syncVoiceCallControlsUi();
   break;
  }
  case 'ptt_empty': {
   voiceCallState.pttSpeaking = false;
   upsertVoiceCallInterimCaption('');
   setVoiceCallVisualState(voiceCallState.muted ? 'muted' : 'listening', t('인식된 음성이 없습니다 · 다시 눌러 말씀하세요', 'No speech detected · tap to speak again'));
   break;
  }
  case 'bot_filler': {
   if (voiceCallState.state === 'thinking') {
    setVoiceCallVisualState('thinking', t('봇이 확인하는 중…', 'Bot is checking…'));
   }
   break;
  }
  case 'interim': {
   upsertVoiceCallInterimCaption(ev.text || '');
   break;
  }
  case 'user_sent': {
   upsertVoiceCallInterimCaption('');
   if (ev.text) appendVoiceCallCaption('user', ev.text);
   setVoiceCallVisualState('thinking');
   void refresh();
   break;
  }
  case 'bot_thinking': {
   setVoiceCallVisualState('thinking');
   break;
  }
  case 'bot_speaking': {
   setVoiceCallVisualState('speaking');
   const msgId = ev.message_id != null ? String(ev.message_id) : '';
   if (ev.text && (!msgId || !voiceCallState.renderedBotMsgIds.has(msgId))) {
    if (msgId) voiceCallState.renderedBotMsgIds.add(msgId);
    appendVoiceCallCaption('bot', ev.text);
   }
   void refresh();
   break;
  }
  case 'bot_done': {
   setVoiceCallVisualState(voiceCallState.muted ? 'muted' : 'listening');
   break;
  }
  case 'barge_in': {
   setVoiceCallVisualState(voiceCallState.muted ? 'muted' : 'listening', t('말 끊기 감지 · 듣고 있어요…', 'Interrupted · listening…'));
   appendVoiceCallCaption('sys', t('✋ 말 끊기', '✋ Interrupted'));
   break;
  }
  case 'bot_resumed': {
   setVoiceCallVisualState('speaking', t('주변 소음 무시 · 이어서 말하고 있어요…', 'Noise ignored · resuming reply…'));
   appendVoiceCallCaption('sys', t('▶ 이어서 안내 중', '▶ Resuming speech'));
   break;
  }
  case 'mode_info': {
   const fallbackReason = text(ev.fallback_reason || '').trim();
   if (fallbackReason) {
    const shortReason = fallbackReason.length > 140 ? fallbackReason.slice(0, 137) + '…' : fallbackReason;
    setVoiceCallNotice(t('Realtime 연결 실패 · 기본 파이프라인으로 전환됨 — ', 'Realtime unavailable · using standard pipeline — ') + shortReason);
   }
   if (text(ev.call_mode || '').trim() === 'realtime') {
    appendVoiceCallCaption('sys', t('⚡ Realtime 모드 연결됨', '⚡ Realtime mode connected'));
   }
   break;
  }
  case 'call_summary': {
   const summary = text(ev.summary || '').trim();
   if (summary) {
    const taskId = text(ev.task_id || '').trim();
    appendVoiceCallCaption('sys', '📝 ' + summary + (taskId ? '  ' + t('📌 업무 등록됨 #', '📌 Task created #') + taskId : ''));
   }
   break;
  }
  case 'error': {
   setVoiceCallNotice(text(ev.message || t('통화 서버 오류가 발생했습니다.', 'Call server error.')), true);
   break;
  }
 }
}
async function connectLiveKitCall(tok) {
 const LK = await loadLiveKitClientSdk();
 if (!voiceCallState.active) return;
 const room = new LK.Room({ adaptiveStream: false, dynacast: false });
 voiceCallState.room = room;
 const decoder = new TextDecoder();
 room.on(LK.RoomEvent.TrackSubscribed, (track, publication) => {
  const audioKind = (LK.Track && LK.Track.Kind && LK.Track.Kind.Audio) || 'audio';
  if (!track || track.kind !== audioKind) return;
  const mount = $('voiceCallAudioMount');
  const audioEl = document.createElement('audio');
  audioEl.autoplay = true;
  audioEl.playsInline = true;
  audioEl.setAttribute('autoplay', '');
  audioEl.setAttribute('playsinline', '');
  if (publication && publication.trackSid) audioEl.dataset.trackSid = publication.trackSid;
  if (publication && publication.trackName) audioEl.dataset.trackName = publication.trackName;
  track.attach(audioEl);
  if (mount) mount.appendChild(audioEl);
  audioEl.play().catch(() => {});
 });
 room.on(LK.RoomEvent.TrackUnsubscribed, track => {
  try {
   const detached = track.detach();
   for (const node of detached) {
    try { node.pause(); node.srcObject = null; } catch {}
    node.remove();
   }
  } catch {}
 });
 room.on(LK.RoomEvent.DataReceived, (payload, _participant, _kind, topic) => {
  if (!voiceCallState.active || voiceCallState.room !== room) return;
  if (topic && topic !== 'call.event') return;
  try {
   const ev = JSON.parse(decoder.decode(payload));
   handleLiveKitCallEvent(ev);
  } catch {}
 });
 room.on(LK.RoomEvent.Disconnected, () => {
  if (voiceCallState.room === room) {
   voiceCallState.room = null;
   clearVoiceCallAudioElements();
   if (voiceCallState.active) {
    setVoiceCallVisualState('error', t('통화 연결이 종료되었습니다.', 'Call disconnected.'));
    setVoiceCallNotice(t('LiveKit 통화 연결이 끊어졌습니다.', 'LiveKit call disconnected.'), true);
   }
  }
 });
 await room.connect(tok.url, tok.token);
 if (!voiceCallState.active) {
  try { await room.disconnect(); } catch {}
  return;
 }
 const startInPtt = voiceCallState.turnMode === 'ptt';
 voiceCallState.pttSpeaking = false;
 if (startInPtt) {
  try { await room.localParticipant.setMicrophoneEnabled(false); } catch {}
  sendLiveKitCallControl({ type: 'set_mode', mode: 'ptt' });
 } else {
  await room.localParticipant.setMicrophoneEnabled(true, {
   echoCancellation: true,
   noiseSuppression: true,
   autoGainControl: true,
  });
 }
 voiceCallState.mode = 'livekit';
 voiceCallState.muted = false;
 if ($('vcModeBadge')) {
  $('vcModeBadge').textContent = 'LiveKit WebRTC';
  $('vcModeBadge').classList.remove('turn');
 }
 setVoiceCallVisualState('listening');
}
async function setVoiceCallTurnMode(nextMode) {
 const normalized = nextMode === 'ptt' ? 'ptt' : 'auto';
 voiceCallState.turnMode = normalized;
 try { localStorage.setItem('peers_bridge.call_turn_mode', normalized); } catch {}
 if (voiceCallState.pttMuteTimer) {
  clearTimeout(voiceCallState.pttMuteTimer);
  voiceCallState.pttMuteTimer = null;
 }
 voiceCallState.pttSpeaking = false;
 if (!voiceCallState.active || voiceCallState.mode !== 'livekit') {
  syncVoiceCallControlsUi();
  return;
 }
 const room = voiceCallState.room;
 sendLiveKitCallControl({ type: 'set_mode', mode: normalized });
 if (normalized === 'ptt') {
  try { await room?.localParticipant?.setMicrophoneEnabled(false); } catch {}
  setVoiceCallVisualState('listening', t('무전기 모드 · 눌러서 말씀하세요', 'PTT mode · tap to speak'));
 } else {
  if (!voiceCallState.muted) {
   try {
    await room?.localParticipant?.setMicrophoneEnabled(true, {
     echoCancellation: true,
     noiseSuppression: true,
     autoGainControl: true,
    });
   } catch {}
  }
  setVoiceCallVisualState(voiceCallState.muted ? 'muted' : 'listening');
 }
}
async function toggleLiveKitPttSpeak() {
 if (!voiceCallState.active || voiceCallState.mode !== 'livekit' || voiceCallState.turnMode !== 'ptt') return;
 const room = voiceCallState.room;
 if (!room || !room.localParticipant) return;
 if (voiceCallState.pttMuteTimer) {
  clearTimeout(voiceCallState.pttMuteTimer);
  voiceCallState.pttMuteTimer = null;
 }
 if (!voiceCallState.pttSpeaking) {
  voiceCallState.pttSpeaking = true;
  voiceCallState.muted = false;
  sendLiveKitCallControl({ type: 'ptt_start' });
  try {
   await room.localParticipant.setMicrophoneEnabled(true, {
    echoCancellation: true,
    noiseSuppression: true,
    autoGainControl: true,
   });
   setVoiceCallVisualState('listening', t('말하는 중… 끝난 뒤 ⏹ 전송을 누르세요', 'Speaking… tap ⏹ Send when done'));
  } catch (err) {
   voiceCallState.pttSpeaking = false;
   setVoiceCallNotice(t('마이크 시작 실패: ', 'Mic error: ') + (err.message || String(err)), true);
   syncVoiceCallControlsUi();
  }
  return;
 }
 voiceCallState.pttSpeaking = false;
 sendLiveKitCallControl({ type: 'ptt_commit' });
 setVoiceCallVisualState('thinking', t('말씀 정리 후 전송 중…', 'Sending your message…'));
 voiceCallState.pttMuteTimer = setTimeout(() => {
  voiceCallState.pttMuteTimer = null;
  if (voiceCallState.active && voiceCallState.mode === 'livekit' && voiceCallState.turnMode === 'ptt' && !voiceCallState.pttSpeaking) {
   try { void voiceCallState.room?.localParticipant?.setMicrophoneEnabled(false); } catch {}
  }
 }, 320);
}
async function cancelLiveKitPttSpeak() {
 if (!voiceCallState.active || voiceCallState.mode !== 'livekit') return;
 if (voiceCallState.pttMuteTimer) {
  clearTimeout(voiceCallState.pttMuteTimer);
  voiceCallState.pttMuteTimer = null;
 }
 voiceCallState.pttSpeaking = false;
 sendLiveKitCallControl({ type: 'ptt_cancel' });
 try { await voiceCallState.room?.localParticipant?.setMicrophoneEnabled(false); } catch {}
 upsertVoiceCallInterimCaption('');
 setVoiceCallVisualState('listening', t('취소됨 · 눌러서 다시 말씀하세요', 'Cancelled · tap to speak'));
}
function enterTurnModeCall(reasonMsg) {
 voiceCallState.mode = 'turn';
 voiceCallState.muted = false;
 voiceCallState.turnRecording = false;
 voiceCallState.lastSeenMsgId = globalMaxMessageId();
 if ($('vcModeBadge')) {
  $('vcModeBadge').textContent = t('턴제 통화', 'Turn Call');
  $('vcModeBadge').classList.add('turn');
 }
 setVoiceCallNotice(reasonMsg || t('LiveKit 미설정 상태입니다. 턴제 통화 모드로 전환되었습니다 — 아래 🎙️ 버튼을 눌러 말씀하시면 봇이 음성으로 답장합니다.', 'LiveKit is not configured. Running in Turn Call mode — tap 🎙️ below to speak and hear the bot reply.'));
 setVoiceCallVisualState('listening');
}
async function stopTurnCallMicOnly() {
 voiceCallState.turnRecording = false;
 if (voiceCallState.turnSpeechRec) {
  const r = voiceCallState.turnSpeechRec;
  voiceCallState.turnSpeechRec = null;
  try { r.onend = null; r.onerror = null; r.stop(); } catch {}
 }
 if (voiceCallState.turnMediaRecorder) {
  const rec = voiceCallState.turnMediaRecorder;
  voiceCallState.turnMediaRecorder = null;
  try { rec.onstop = null; if (rec.state !== 'inactive') rec.stop(); } catch {}
 }
 if (voiceCallState.turnMediaStream) {
  const st = voiceCallState.turnMediaStream;
  voiceCallState.turnMediaStream = null;
  try { st.getTracks().forEach(tr => tr.stop()); } catch {}
 }
 voiceCallState.turnMediaChunks = [];
 voiceCallState.turnDraftText = '';
 upsertVoiceCallInterimCaption('');
}
async function sendTurnCallMessage(rawUtterance) {
 const txt = text(rawUtterance).trim();
 if (!txt || !voiceCallState.active || !voiceCallState.peerId) {
  if (voiceCallState.active) setVoiceCallVisualState('listening');
  return;
 }
 appendVoiceCallCaption('user', txt);
 setVoiceCallVisualState('thinking');
 try {
  const me = mePeer();
  const body = {
   text: txt,
   room_id: voiceCallState.chatRoomId || ('direct:' + voiceCallState.peerId),
   to_id: voiceCallState.peerId,
   voice_call: true,
  };
  if (me) body.from_id = me.id;
  await api('/api/messages', { method: 'POST', body: JSON.stringify(body) });
  void refresh();
 } catch (err) {
  setVoiceCallNotice(t('메시지 전송 실패: ', 'Failed to send: ') + (err.message || String(err)), true);
  setVoiceCallVisualState('listening');
 }
}
async function toggleTurnCallMic() {
 if (!voiceCallState.active || voiceCallState.mode !== 'turn') return;
 if (voiceCallState.state === 'speaking') stopActiveTts();

 if (voiceCallState.turnRecording) {
  voiceCallState.turnRecording = false;
  if (voiceCallState.turnMediaRecorder) {
   const rec = voiceCallState.turnMediaRecorder;
   voiceCallState.turnMediaRecorder = null;
   const stream = voiceCallState.turnMediaStream;
   voiceCallState.turnMediaStream = null;
   const blob = await new Promise(resolve => {
    try {
     rec.onstop = () => {
      const mime = rec.mimeType || 'audio/webm';
      resolve(new Blob(voiceCallState.turnMediaChunks, { type: mime }));
      voiceCallState.turnMediaChunks = [];
     };
     if (rec.state !== 'inactive') rec.stop();
     else resolve(null);
    } catch { resolve(null); }
   });
   try { stream?.getTracks().forEach(tr => tr.stop()); } catch {}
   if (!voiceCallState.active) return;
   if (blob && blob.size >= 64) {
    setVoiceCallVisualState('thinking', t('음성 변환 중…', 'Transcribing…'));
    try {
     const reqLang = voiceServerCfg.language || (lang === 'en' ? 'en' : 'ko');
     const headers = { 'Content-Type': blob.type || 'audio/webm' };
     if (token) headers['Authorization'] = 'Bearer ' + token;
     const resp = await fetch('/api/voice/transcribe?language=' + encodeURIComponent(reqLang), { method: 'POST', credentials: 'same-origin', headers, body: blob });
     const data = await resp.json().catch(() => ({}));
     if (!resp.ok || !data.ok) throw new Error(data.message || ('HTTP ' + resp.status));
     const transcript = text(data.text || '').trim();
     if (transcript) {
      await sendTurnCallMessage(transcript);
     } else {
      appendVoiceCallCaption('sys', t('음성이 인식되지 않았습니다. 다시 말씀해 주세요.', 'No speech detected. Try again.'));
      setVoiceCallVisualState('listening');
     }
    } catch (err) {
     setVoiceCallNotice(t('음성 변환 실패: ', 'Transcription failed: ') + (err.message || String(err)), true);
     setVoiceCallVisualState('listening');
    }
   } else {
    setVoiceCallVisualState('listening');
   }
   return;
  }
  if (voiceCallState.turnSpeechRec) {
   const r = voiceCallState.turnSpeechRec;
   voiceCallState.turnSpeechRec = null;
   const draft = voiceCallState.turnDraftText.trim();
   voiceCallState.turnDraftText = '';
   try { r.onend = null; r.stop(); } catch {}
   upsertVoiceCallInterimCaption('');
   if (draft) await sendTurnCallMessage(draft);
   else setVoiceCallVisualState('listening');
   return;
  }
  setVoiceCallVisualState('listening');
  return;
 }

 const useCloudStt = Boolean(voiceServerCfg.direct_stt_enabled && navigator.mediaDevices?.getUserMedia && typeof MediaRecorder !== 'undefined');
 if (useCloudStt) {
  try {
   const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
   if (!voiceCallState.active) { stream.getTracks().forEach(tr => tr.stop()); return; }
   voiceCallState.turnMediaStream = stream;
   voiceCallState.turnMediaChunks = [];
   const preferredMime = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg']
    .find(m => MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(m)) || '';
   const rec = preferredMime ? new MediaRecorder(stream, { mimeType: preferredMime }) : new MediaRecorder(stream);
   voiceCallState.turnMediaRecorder = rec;
   rec.ondataavailable = ev => { if (ev.data && ev.data.size > 0) voiceCallState.turnMediaChunks.push(ev.data); };
   rec.start(250);
   voiceCallState.turnRecording = true;
   setVoiceCallVisualState('listening', t('녹음 중… 말씀을 마친 뒤 ⏹ 탭', 'Recording… tap ⏹ when done'));
  } catch (err) {
   setVoiceCallNotice(t('마이크 권한/시작 실패: ', 'Mic error: ') + (err.message || String(err)), true);
   setVoiceCallVisualState('listening');
  }
  return;
 }

 const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
 if (!SR) {
  setVoiceCallNotice(t('이 브라우저는 음성 인식을 지원하지 않습니다. Chrome을 사용하거나 음성 설정에서 클라우드 STT를 설정해 주세요.', 'Speech recognition is not supported here. Use Chrome or configure Cloud STT in Voice Settings.'), true);
  return;
 }
 voiceCallState.turnDraftText = '';
 const rec = new SR();
 voiceCallState.turnSpeechRec = rec;
 rec.lang = lang === 'en' ? 'en-US' : 'ko-KR';
 rec.interimResults = true;
 rec.continuous = true;
 rec.onresult = event => {
  if (!voiceCallState.active) return;
  let finalPart = '', interimPart = '';
  for (let i = event.resultIndex; i < event.results.length; i++) {
   const tr = event.results[i][0]?.transcript || '';
   if (event.results[i].isFinal) finalPart += tr;
   else interimPart += tr;
  }
  if (finalPart.trim()) {
   voiceCallState.turnDraftText = (voiceCallState.turnDraftText ? voiceCallState.turnDraftText + ' ' : '') + finalPart.trim();
  }
  const preview = (voiceCallState.turnDraftText + (interimPart.trim() ? ' ' + interimPart.trim() : '')).trim();
  upsertVoiceCallInterimCaption(preview);
 };
 rec.onerror = event => {
  if (event.error !== 'no-speech' && event.error !== 'aborted') {
   setVoiceCallNotice(t('음성 인식 오류: ', 'Speech error: ') + event.error, true);
  }
  voiceCallState.turnRecording = false;
  voiceCallState.turnSpeechRec = null;
  if (voiceCallState.active) setVoiceCallVisualState('listening');
 };
 rec.onend = () => {
  if (!voiceCallState.active) return;
  if (voiceCallState.turnRecording) {
   voiceCallState.turnRecording = false;
   voiceCallState.turnSpeechRec = null;
   const draft = voiceCallState.turnDraftText.trim();
   voiceCallState.turnDraftText = '';
   upsertVoiceCallInterimCaption('');
   if (draft) void sendTurnCallMessage(draft);
   else setVoiceCallVisualState('listening');
  }
 };
 try {
  rec.start();
  voiceCallState.turnRecording = true;
  setVoiceCallVisualState('listening');
 } catch (err) {
  voiceCallState.turnSpeechRec = null;
  voiceCallState.turnRecording = false;
  setVoiceCallNotice(t('마이크 시작 실패: ', 'Mic error: ') + err.message, true);
 }
}
function handleVoiceCallIncomingMessage(msg) {
 if (!voiceCallState.active || voiceCallState.mode !== 'turn') return;
 if (!msg || typeof msg !== 'object') return;
 if (msg.from_id !== voiceCallState.peerId) return;
 const msgRoom = text(msg.room_id || '');
 if (msgRoom && msgRoom !== voiceCallState.chatRoomId && msgRoom !== ('direct:' + voiceCallState.peerId)) return;
 const bodyText = text(msg.text || '').trim();
 if (!bodyText) return;
 const msgId = num(msg.id);
 if (msgId > 0) {
  if (msgId <= voiceCallState.lastSeenMsgId) return;
  if (voiceCallState.spokenMsgIds.has(msgId)) return;
  voiceCallState.lastSeenMsgId = msgId;
  voiceCallState.spokenMsgIds.add(msgId);
 }
 appendVoiceCallCaption('bot', bodyText);
 setVoiceCallVisualState('speaking');
 void speakMessageText(bodyText, null, 'call:' + (msgId || Date.now()), {
  peerId: voiceCallState.peerId,
  voice: voiceCallState.voiceId || undefined,
  tryCloudFirst: true,
  statusTarget: null,
  onDone: () => {
   if (voiceCallState.active && voiceCallState.mode === 'turn' && !voiceCallState.turnRecording) {
    setVoiceCallVisualState('listening');
   }
  },
 });
}
function checkVoiceCallSnapshotReplies() {
 if (!voiceCallState.active || voiceCallState.mode !== 'turn' || !displayed) return;
 const recent = Array.isArray(displayed.recent_messages) ? displayed.recent_messages : [];
 const fresh = recent
  .filter(m => {
   if (!m || m.from_id !== voiceCallState.peerId || num(m.id) <= voiceCallState.lastSeenMsgId || !text(m.text).trim()) return false;
   const r = text(m.room_id || '');
   return !r || r === voiceCallState.chatRoomId || r === ('direct:' + voiceCallState.peerId);
  })
  .sort((a, b) => num(a.id) - num(b.id));
 if (fresh.length) {
  handleVoiceCallIncomingMessage(fresh[fresh.length - 1]);
 }
}
async function startVoiceCall(peer) {
 if (!peer || isHuman(peer)) return;
 if (!voiceServerCfg || !voiceServerCfg.livekit_enabled) {
  status('ktmStatus', t(
   'LiveKit이 설정되지 않아 통화가 비활성화되어 있습니다. 음성 설정에서 LiveKit을 연결해 주세요.',
   'Voice calls are disabled because LiveKit is not configured. Connect LiveKit in Voice Settings.'
  ));
  return;
 }
 if (voiceCallState.active && voiceCallState.peerId === peer.id) {
  const dlg = $('voiceCallOverlay');
  if (dlg && !dlg.open) dlg.showModal();
  return;
 }
 if (voiceCallState.active) await endVoiceCall({ silent: true });
 if (voiceActive) await stopVoiceInput();
 stopActiveTts();

 voiceCallState.active = true;
 voiceCallState.connecting = true;
 voiceCallState.mode = 'livekit';
 voiceCallState.peerId = peer.id;
 voiceCallState.peerLabel = peerLabel(peer);
 voiceCallState.chatRoomId = 'direct:' + peer.id;
 voiceCallState.voiceId = text(peer.effective_voice_id || peer.voice_id || '');
 voiceCallState.voiceLabel = text(peer.effective_voice_label || peer.voice_label || '');
 voiceCallState.voiceProvider = text(peer.effective_voice_provider || peer.voice_provider || '');
 voiceCallState.muted = false;
 voiceCallState.startedAt = Date.now();
 voiceCallState.lastSeenMsgId = globalMaxMessageId();
 voiceCallState.spokenMsgIds.clear();
 voiceCallState.renderedBotMsgIds.clear();

 const av = $('vcAvatar');
 if (av) {
  const c = paintColor(peer);
  av.textContent = peerInitials(voiceCallState.peerLabel);
  av.style.background = c;
  av.style.color = contrastTextForHex(c);
 }
 if ($('vcBotName')) $('vcBotName').textContent = voiceCallState.peerLabel;
 if ($('vcVoicePill')) {
  setKubBtnLabel('vcVoicePill', voiceCallState.voiceLabel || t('기본 목소리', 'Default voice'));
  $('vcVoicePill').hidden = !voiceCallState.voiceLabel;
 }
 if ($('vcModeBadge')) {
  $('vcModeBadge').textContent = 'LiveKit WebRTC';
  $('vcModeBadge').classList.remove('turn');
 }
 if ($('vcTimer')) $('vcTimer').textContent = '00:00';
 setVoiceCallNotice('');
 clearVoiceCallCaptions();
 clearVoiceCallAudioElements();
 setVoiceCallVisualState('connecting');

 const dlg = $('voiceCallOverlay');
 if (dlg && !dlg.open) dlg.showModal();
 renderMessengerIfOpen();

 if (voiceCallState.timerId) clearInterval(voiceCallState.timerId);
 voiceCallState.timerId = setInterval(() => {
  if (!voiceCallState.active) return;
  if ($('vcTimer')) $('vcTimer').textContent = formatCallDuration(Date.now() - voiceCallState.startedAt);
 }, 1000);

 try {
  const reqLang = voiceServerCfg.language || (lang === 'en' ? 'en' : 'ko');
  const tok = await api('/api/voice/call/token', {
   method: 'POST',
   body: JSON.stringify({
    peer_id: peer.id,
    room_id: 'direct:' + peer.id,
    language: reqLang,
   }),
  });
  if (!voiceCallState.active) return;
  voiceCallState.connecting = false;
  if (tok.call_enabled === false) {
   await endVoiceCall({ silent: true });
   status('ktmStatus', t(
    'LiveKit이 설정되지 않아 통화가 비활성화되어 있습니다. 음성 설정에서 LiveKit을 연결해 주세요.',
    'Voice calls are disabled because LiveKit is not configured. Connect LiveKit in Voice Settings.'
   ));
   return;
  }
  if (tok.peer_label) {
   voiceCallState.peerLabel = text(tok.peer_label);
   if ($('vcBotName')) $('vcBotName').textContent = voiceCallState.peerLabel;
  }
  if (tok.chat_room_id) voiceCallState.chatRoomId = text(tok.chat_room_id);
  if (tok.voice_id) voiceCallState.voiceId = text(tok.voice_id);
  if (tok.voice_label) {
   voiceCallState.voiceLabel = text(tok.voice_label);
   if ($('vcVoicePill')) {
    setKubBtnLabel('vcVoicePill', voiceCallState.voiceLabel);
    $('vcVoicePill').hidden = false;
   }
  }
  if (tok.voice_provider) voiceCallState.voiceProvider = text(tok.voice_provider);

  if (tok.mode === 'livekit' && tok.worker_online !== false && tok.url && tok.token) {
   try {
    await connectLiveKitCall(tok);
   } catch (lkErr) {
    if (!voiceCallState.active) return;
    enterTurnModeCall(
     t('LiveKit WebRTC 연결 실패로 턴제 통화 모드로 전환되었습니다 (', 'LiveKit WebRTC failed; switched to Turn Call mode (')
     + (lkErr.message || String(lkErr)) + ').'
    );
   }
  } else if (tok.mode === 'livekit' && tok.worker_online === false) {
   enterTurnModeCall(t('실시간 통화 서버가 현재 오프라인입니다. 턴제 통화 모드로 연결되었습니다 — 아래 🎙️ 버튼을 눌러 말씀하세요.', 'Live call server is currently offline. Connected in Turn Call mode — tap 🎙️ below to talk.'));
  } else {
   enterTurnModeCall(t('LiveKit 미설정 상태입니다. 턴제 음성 통화 모드로 연결되었습니다 — 아래 🎙️ 버튼을 눌러 말씀하시면 봇이 음성으로 답장합니다.', 'LiveKit is not configured. Connected in Turn Call mode — tap 🎙️ below to speak and hear bot replies.'));
  }
 } catch (err) {
  if (!voiceCallState.active) return;
  voiceCallState.connecting = false;
  enterTurnModeCall(
   t('통화 토큰 발급 실패로 턴제 모드로 전환되었습니다 (', 'Call token failed; using Turn mode (')
   + (err.message || String(err)) + ').'
  );
 }
}
async function toggleVoiceCallMute() {
 if (!voiceCallState.active) return;
 if (voiceCallState.mode === 'turn') {
  await toggleTurnCallMic();
  return;
 }
 const room = voiceCallState.room;
 if (!room || !room.localParticipant) return;
 const nextMuted = !voiceCallState.muted;
 try {
  await room.localParticipant.setMicrophoneEnabled(!nextMuted, !nextMuted ? {
   echoCancellation: true,
   noiseSuppression: true,
   autoGainControl: true,
  } : undefined);
  voiceCallState.muted = nextMuted;
  if (nextMuted) setVoiceCallVisualState('muted');
  else if (voiceCallState.state === 'muted') setVoiceCallVisualState('listening');
  else syncVoiceCallControlsUi();
 } catch (err) {
  setVoiceCallNotice(t('마이크 전환 실패: ', 'Mic toggle failed: ') + (err.message || String(err)), true);
 }
}
function triggerVoiceCallBargeIn() {
 if (!voiceCallState.active) return;
 if (voiceCallState.mode === 'livekit') {
  sendLiveKitCallControl({ type: 'interrupt' });
  setVoiceCallVisualState(voiceCallState.muted ? 'muted' : 'listening', t('말 끊기 요청됨 · 듣고 있어요…', 'Interrupt sent · listening…'));
  appendVoiceCallCaption('sys', t('✋ 말 끊기 요청', '✋ Interrupt sent'));
  return;
 }
 stopActiveTts();
 setVoiceCallVisualState('listening', t('말 끊기 완료 · 🎙️ 버튼을 눌러 말씀하세요', 'Interrupted · tap 🎙️ to speak'));
 appendVoiceCallCaption('sys', t('✋ 말 끊기', '✋ Interrupted'));
}
async function endVoiceCall({ silent = false } = {}) {
 const wasActive = voiceCallState.active;
 voiceCallState.active = false;
 voiceCallState.connecting = false;
 if (voiceCallState.timerId) {
  clearInterval(voiceCallState.timerId);
  voiceCallState.timerId = null;
 }
 if (voiceCallState.pttMuteTimer) {
  clearTimeout(voiceCallState.pttMuteTimer);
  voiceCallState.pttMuteTimer = null;
 }
 voiceCallState.pttSpeaking = false;
 await stopTurnCallMicOnly();
 stopActiveTts();
 const room = voiceCallState.room;
 voiceCallState.room = null;
 if (room) {
  try {
   if (!silent && room.localParticipant) {
    const encoded = new TextEncoder().encode(JSON.stringify({ type: 'hangup' }));
    await room.localParticipant.publishData(encoded, { reliable: true, topic: 'call.control' });
   }
  } catch {}
  try { await room.localParticipant?.setMicrophoneEnabled(false); } catch {}
  try { await room.disconnect(); } catch {}
 }
 clearVoiceCallAudioElements();
 voiceCallState.peerId = '';
 voiceCallState.muted = false;
 const dlg = $('voiceCallOverlay');
 if (dlg && dlg.open) {
  try { dlg.close(); } catch {}
 }
 if (wasActive) renderMessengerIfOpen();
}

if ($('ktmCallBtn')) {
 $('ktmCallBtn').addEventListener('click', () => {
  const cfg = roomConfig(activeRoomId);
  if (!cfg || cfg.type !== 'direct' || !cfg.members.length) return;
  const targetId = text(cfg.members[0]);
  const peer = peers().find(p => p.id === targetId) || (typeof peerOrHubBotById === 'function' ? peerOrHubBotById(targetId) : null);
  if (peer && !isHuman(peer)) void startVoiceCall(peer);
 });
}
if ($('vcMuteBtn')) $('vcMuteBtn').addEventListener('click', () => { void toggleVoiceCallMute(); });
if ($('vcBargeBtn')) $('vcBargeBtn').addEventListener('click', () => { triggerVoiceCallBargeIn(); });
if ($('vcHangupBtn')) $('vcHangupBtn').addEventListener('click', () => { void endVoiceCall(); });
if ($('vcCloseX')) $('vcCloseX').addEventListener('click', () => { void endVoiceCall(); });
if ($('vcTurnAutoBtn')) $('vcTurnAutoBtn').addEventListener('click', () => { void setVoiceCallTurnMode('auto'); });
if ($('vcTurnPttBtn')) $('vcTurnPttBtn').addEventListener('click', () => { void setVoiceCallTurnMode('ptt'); });
if ($('vcPttBtn')) $('vcPttBtn').addEventListener('click', () => { void toggleLiveKitPttSpeak(); });
if ($('vcPttCancelBtn')) $('vcPttCancelBtn').addEventListener('click', () => { void cancelLiveKitPttSpeak(); });
if ($('voiceCallOverlay')) {
 $('voiceCallOverlay').addEventListener('close', () => {
  if (voiceCallState.active || voiceCallState.room) void endVoiceCall({ silent: false });
 });
 $('voiceCallOverlay').addEventListener('click', ev => {
  if (ev.target === $('voiceCallOverlay')) void endVoiceCall();
 });
}

