// 44-peer-tokens.js · Per-peer API token management inside the Bot Inspector (#editor).
//
// Purpose: lets the operator issue, list and revoke per-peer API tokens through
// GET/POST/DELETE /api/peers/:id/tokens (backend: broker/peer_tokens.ts,
// handlePeerTokensRoute in broker.remote-hub.ts).
//
// Flow: a MutationObserver watches #editor[hidden], #editId text and the
// #workspace class list. fillEditor()/selectPeer() in 15-topology-sse.js already
// touch those nodes on every selection change, so this module follows the
// selected peer without editing that file. Every request captures a generation
// number; a response whose generation is stale (peer switched, or a newer
// request started) is dropped so peer A's slow reply never paints peer B.
//
// Security contract (do not weaken):
// - The plaintext token from POST lives only in #peerTokenRevealValue.value
//   (a DOM property, never an attribute, dataset, storage, URL or log line).
// - It is wiped on dismiss, Escape, peer switch, editor hide and inspector
//   collapse. A POST reply that arrives after the peer changed is discarded.
// - Labels and prefixes are rendered with textContent / el() only (no HTML strings).
const peerTokenUi = { peerId: '', gen: 0, tokens: [], confirmId: null, busy: false, lang: '', hubTokenMissing: false, forbidden: false };

// Static copy for the box. Called on first sync and whenever the language flips.
function ptApplyLabels() {
 const set = (id, ko, en) => { const n = $(id); if (n) n.textContent = t(ko, en); };
 set('peerTokensTitleText', '봇별 API 토큰', 'Per-bot API tokens');
 set('peerTokensBadge', '보안', 'Security');
 set('peerTokensNote', '봇별 토큰은 승인 결정(인간 전용)에 사용할 수 없으며, 유출 시 이 봇 토큰만 즉시 폐기할 수 있습니다.', 'Per-bot tokens cannot decide approvals (human only). If one leaks, revoke just this bot\'s token right away.');
 set('peerTokensRotateNote', '봇 기기에 허브 토큰이 남아 있으면 폐기 후에도 다시 발급받을 수 있으니, 유출 시에는 허브 토큰도 함께 바꾸세요.', 'If the hub token remains on the bot machine, it can re-issue a token after revocation; rotate the hub token as well if compromised.');
 set('peerTokenLabelText', '토큰 이름 (선택)', 'Token label (optional)');
 set('peerTokenIssueBtn', '새 토큰 발급', 'Issue new token');
 set('peerTokenRevealWarn', '이 토큰은 지금 한 번만 표시됩니다. 닫으면 다시 볼 수 없습니다.', 'This token is shown only once. You cannot see it again after closing.');
 set('peerTokenRevealHint', '봇 기기의 ~/.peers-bridge/hub.env에서 CLAUDE_PEERS_BROKER_AUTH= 값을 이 토큰으로 바꾸고 봇을 다시 시작하세요.', 'Set CLAUDE_PEERS_BROKER_AUTH= in ~/.peers-bridge/hub.env on the bot machine to this token and restart the bot.');
 set('peerTokenCopyBtn', '복사', 'Copy');
 set('peerTokenDismissBtn', '확인·숨기기', 'Done · Hide');
 set('peerTokenListTitle', '발급된 토큰', 'Issued tokens');
 const input = $('peerTokenLabelInput');
 if (input) input.placeholder = t('예: 노트북 브릿지', 'e.g. laptop bridge');
 const value = $('peerTokenRevealValue');
 if (value) value.setAttribute('aria-label', t('발급된 토큰 값', 'Issued token value'));
}

// Wipes the one-time plaintext. Safe to call any time.
function ptClearReveal() {
 const value = $('peerTokenRevealValue');
 if (value) value.value = '';
 const card = $('peerTokenReveal');
 if (card) card.hidden = true;
}

function ptInspectorVisible() {
 const editor = $('editor');
 const workspace = $('workspace');
 return Boolean(editor && !editor.hidden && !(workspace && workspace.classList.contains('inspector-collapsed')));
}

function ptStatus(message, kind = 'error') { status('peerTokenStatus', message, kind); }

function ptFormatTime(iso) {
 if (!iso) return '';
 const d = new Date(iso);
 if (Number.isNaN(d.getTime())) return text(iso);
 return d.toLocaleString(lang === 'en' ? 'en-US' : 'ko-KR', { year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

// Maps backend errors to an operator-readable note. 409/403 also lock the issue form.
function ptErrorMessage(error) {
 const code = error && error.status;
 if (code === 409 && error.code === 'hub_token_required') {
  peerTokenUi.hubTokenMissing = true;
  return t('허브 토큰(CLAUDE_PEERS_HUB_TOKEN)이 설정되지 않아 봇별 토큰을 쓸 수 없습니다. 허브 토큰을 먼저 설정하세요.', 'Per-bot tokens need the hub token (CLAUDE_PEERS_HUB_TOKEN). Set the hub token first.');
 }
 if (code === 403) {
  peerTokenUi.forbidden = true;
  return t('봇별 토큰으로는 토큰을 관리할 수 없습니다. 허브(운영자) 토큰으로 접속하세요.', 'Tokens cannot be managed with a per-bot token. Sign in with the hub (operator) token.');
 }
 if (code === 404) return t('이미 폐기되었거나 찾을 수 없는 토큰입니다.', 'Token already revoked or not found.');
 return (error && error.message) ? error.message : t('요청에 실패했습니다.', 'Request failed.');
}

function ptSyncControls() {
 const locked = peerTokenUi.hubTokenMissing || peerTokenUi.forbidden;
 const btn = $('peerTokenIssueBtn');
 if (btn) btn.disabled = peerTokenUi.busy || locked;
 const input = $('peerTokenLabelInput');
 if (input) input.disabled = locked;
}

function ptRenderList() {
 const list = $('peerTokenList');
 if (!list) return;
 const rows = [];
 for (const tok of peerTokenUi.tokens) {
  if (!tok || tok.id == null) continue;
  const revoked = Boolean(tok.revoked_at);
  const li = el('li', 'peer-token-row' + (revoked ? ' revoked' : ''));
  const head = el('div', 'peer-token-head');
  head.append(el('strong', 'peer-token-label', text(tok.label) || 'default'));
  head.append(el('code', 'peer-token-prefix', text(tok.token_prefix) + '…'));
  head.append(el('span', 'badge peer-token-state' + (revoked ? ' revoked' : ' ok'), revoked ? t('폐기됨', 'Revoked') : t('사용 중', 'Active')));
  const meta = el('p', 'peer-token-meta');
  const parts = [t('발급 ', 'Issued ') + ptFormatTime(tok.created_at)];
  parts.push(tok.last_used_at ? t('최근 사용 ', 'Last used ') + ptFormatTime(tok.last_used_at) : t('아직 사용 안 됨', 'Never used'));
  if (revoked) parts.push(t('폐기 ', 'Revoked ') + ptFormatTime(tok.revoked_at));
  meta.textContent = parts.join(' · ');
  li.append(head, meta);
  if (!revoked) {
   const acts = el('div', 'peer-token-acts');
   const tokenId = Number(tok.id);
   if (peerTokenUi.confirmId === tokenId) {
    const confirmBtn = el('button', 'danger peer-token-revoke-confirm', t('폐기 확인', 'Confirm revoke'));
    confirmBtn.type = 'button';
    confirmBtn.disabled = peerTokenUi.busy;
    confirmBtn.addEventListener('click', () => ptRevoke(tokenId));
    const cancelBtn = el('button', 'peer-token-revoke-cancel', t('취소', 'Cancel'));
    cancelBtn.type = 'button';
    cancelBtn.addEventListener('click', () => { peerTokenUi.confirmId = null; ptRenderList(); });
    acts.append(confirmBtn, cancelBtn);
   } else {
    const revokeBtn = el('button', 'danger peer-token-revoke', t('폐기', 'Revoke'));
    revokeBtn.type = 'button';
    revokeBtn.disabled = peerTokenUi.busy;
    revokeBtn.setAttribute('aria-label', t((text(tok.label) || 'default') + ' 토큰 폐기', 'Revoke token ' + (text(tok.label) || 'default')));
    revokeBtn.addEventListener('click', () => { peerTokenUi.confirmId = tokenId; ptRenderList(); const next = list.querySelector('.peer-token-revoke-confirm'); if (next) next.focus(); });
    acts.append(revokeBtn);
   }
   li.append(acts);
  }
  rows.push(li);
 }
 if (!rows.length && !peerTokenUi.hubTokenMissing && !peerTokenUi.forbidden) {
  rows.push(el('li', 'peer-token-empty', t('아직 발급된 토큰이 없습니다.', 'No tokens issued yet.')));
 }
 list.replaceChildren(...rows);
}

// Request wrapper: returns null when the reply is stale (peer switched or superseded).
async function ptRequest(path, options) {
 const gen = ++peerTokenUi.gen;
 const pid = peerTokenUi.peerId;
 const body = await api(path, options);
 if (gen !== peerTokenUi.gen || pid !== peerTokenUi.peerId) return null;
 return body;
}

function ptPath(pid, tokenId) {
 return '/api/peers/' + encodeURIComponent(pid) + '/tokens' + (tokenId != null ? '/' + encodeURIComponent(String(tokenId)) : '');
}

async function ptLoad() {
 const pid = peerTokenUi.peerId;
 if (!pid) return;
 const gen = peerTokenUi.gen + 1;
 try {
  const body = await ptRequest(ptPath(pid), { method: 'GET' });
  if (!body) return;
  peerTokenUi.tokens = Array.isArray(body.tokens) ? body.tokens : [];
  peerTokenUi.hubTokenMissing = false;
  peerTokenUi.forbidden = false;
  if (peerTokenUi.confirmId != null && !peerTokenUi.tokens.some(tok => Number(tok.id) === peerTokenUi.confirmId && !tok.revoked_at)) peerTokenUi.confirmId = null;
  ptRenderList();
  ptSyncControls();
 } catch (error) {
  if (gen !== peerTokenUi.gen || pid !== peerTokenUi.peerId) return;
  peerTokenUi.tokens = [];
  ptStatus(ptErrorMessage(error));
  ptRenderList();
  ptSyncControls();
 }
}

async function ptIssue() {
 const pid = peerTokenUi.peerId;
 if (!pid || peerTokenUi.busy) return;
 const input = $('peerTokenLabelInput');
 const label = input ? input.value.trim().slice(0, 64) : '';
 // gen is the value ptRequest will claim; finally only unlocks if this request still owns the box.
 const gen = peerTokenUi.gen + 1;
 peerTokenUi.busy = true;
 try {
  ptSyncControls();
  ptStatus('');
  ptClearReveal();
  const body = await ptRequest(ptPath(pid), { method: 'POST', body: JSON.stringify({ label }) });
  if (!body) return;
  const value = $('peerTokenRevealValue');
  // Never reveal into a panel the operator cannot see (editor hidden or inspector collapsed).
  if (!ptInspectorVisible()) {
   ptStatus(t('토큰이 발급되었지만 패널이 닫혀 있어 표시하지 않았습니다. 필요 없으면 목록에서 폐기하세요.', 'Token issued but not shown because the panel was closed. Revoke it from the list if unused.'));
  } else if (value && typeof body.token === 'string' && body.token) {
   value.value = body.token;
   $('peerTokenReveal').hidden = false;
   value.focus();
   value.select();
   ptStatus(t('새 토큰을 발급했습니다. 지금 복사해 두세요.', 'New token issued. Copy it now.'), 'success');
  }
  if (input) input.value = '';
 } catch (error) {
  if (gen === peerTokenUi.gen && pid === peerTokenUi.peerId) ptStatus(ptErrorMessage(error));
 } finally {
  // A stale reply (peer switched) must not unlock the new peer's in-flight request; ptResetForPeer already cleared busy.
  if (gen === peerTokenUi.gen && pid === peerTokenUi.peerId) { peerTokenUi.busy = false; ptSyncControls(); }
 }
 if (pid === peerTokenUi.peerId) await ptLoad();
}

async function ptRevoke(tokenId) {
 const pid = peerTokenUi.peerId;
 if (!pid || peerTokenUi.busy) return;
 const gen = peerTokenUi.gen + 1;
 peerTokenUi.busy = true;
 try {
  ptRenderList();
  ptSyncControls();
  const body = await ptRequest(ptPath(pid, tokenId), { method: 'DELETE' });
  if (!body) return;
  peerTokenUi.confirmId = null;
  ptStatus(t('토큰을 폐기했습니다. 이 토큰은 더 이상 사용할 수 없습니다.', 'Token revoked. It can no longer be used.'), 'success');
 } catch (error) {
  if (gen === peerTokenUi.gen && pid === peerTokenUi.peerId) { peerTokenUi.confirmId = null; ptStatus(ptErrorMessage(error)); }
 } finally {
  // A stale reply (peer switched) must not unlock the new peer's in-flight request; ptResetForPeer already cleared busy.
  if (gen === peerTokenUi.gen && pid === peerTokenUi.peerId) { peerTokenUi.busy = false; ptSyncControls(); }
 }
 if (pid === peerTokenUi.peerId) await ptLoad();
}

async function ptCopy() {
 const value = $('peerTokenRevealValue');
 if (!value || !value.value) return;
 try {
  await navigator.clipboard.writeText(value.value);
  ptStatus(t('토큰을 복사했습니다.', 'Token copied.'), 'success');
 } catch {
  value.focus();
  value.select();
  ptStatus(t('복사 권한이 없어 값을 선택해 두었습니다. ⌘C / Ctrl+C로 복사하세요.', 'Clipboard blocked. The value is selected: press ⌘C / Ctrl+C.'), 'success');
 }
}

function ptDismiss() {
 ptClearReveal();
 ptStatus('');
 const btn = $('peerTokenIssueBtn');
 if (btn && !btn.disabled) btn.focus();
}

// Switches the box to a new peer (or none). Bumping gen invalidates in-flight replies.
function ptResetForPeer(pid) {
 peerTokenUi.gen++;
 peerTokenUi.peerId = pid;
 peerTokenUi.tokens = [];
 peerTokenUi.confirmId = null;
 peerTokenUi.busy = false;
 peerTokenUi.hubTokenMissing = false;
 peerTokenUi.forbidden = false;
 ptClearReveal();
 ptStatus('');
 const input = $('peerTokenLabelInput');
 if (input) input.value = '';
 const list = $('peerTokenList');
 if (list) list.replaceChildren();
 ptSyncControls();
}

// Single entry point driven by the observer. Cheap when nothing changed.
function ptSyncWithEditor() {
 const box = $('peerTokensBox');
 if (!box) return;
 if (peerTokenUi.lang !== lang) {
  peerTokenUi.lang = lang;
  ptApplyLabels();
  if (peerTokenUi.peerId) ptRenderList();
 }
 const editor = $('editor');
 const workspace = $('workspace');
 if (workspace && workspace.classList.contains('inspector-collapsed')) ptClearReveal();
 const peer = editor && !editor.hidden ? peers().find(p => p.id === selected) : null;
 const pid = peer && !isHuman(peer) ? peer.id : '';
 if (pid === peerTokenUi.peerId) return;
 ptResetForPeer(pid);
 box.hidden = !pid;
 if (pid) ptLoad();
}

$('peerTokenIssueBtn').addEventListener('click', () => { ptIssue(); });
$('peerTokenLabelInput').addEventListener('keydown', event => {
 if (event.key === 'Enter' && !event.isComposing) { event.preventDefault(); ptIssue(); }
});
$('peerTokenCopyBtn').addEventListener('click', () => { ptCopy(); });
$('peerTokenDismissBtn').addEventListener('click', ptDismiss);
$('peerTokensBox').addEventListener('keydown', event => {
 if (event.key !== 'Escape') return;
 if (!$('peerTokenReveal').hidden) { event.preventDefault(); event.stopPropagation(); ptDismiss(); return; }
 if (peerTokenUi.confirmId != null) { event.preventDefault(); event.stopPropagation(); peerTokenUi.confirmId = null; ptRenderList(); }
});
(() => {
 const observer = new MutationObserver(ptSyncWithEditor);
 if ($('editor')) observer.observe($('editor'), { attributes: true, attributeFilter: ['hidden'] });
 if ($('editId')) observer.observe($('editId'), { childList: true, characterData: true, subtree: true });
 if ($('workspace')) observer.observe($('workspace'), { attributes: true, attributeFilter: ['class'] });
 window.addEventListener('pagehide', ptClearReveal);
 ptSyncWithEditor();
})();
