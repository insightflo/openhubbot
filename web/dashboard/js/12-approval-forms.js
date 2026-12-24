// Track 3: Interactive approval forms (Mode B option chips + Mode C typed fields).
// All DOM construction is pure createElement/textContent.
const approvalFormDrafts = new Map();
// 'sheet' = the in-chat approval form sheet inside #messengerDialog. It gets its
// own surface prefix so its input ids / radio names never collide with the same
// approval card rendered inline in #ktmLog behind it.
const APPROVAL_FORM_SURFACES = ['chat', 'inbox', 'banner', 'popover', 'trace', 'board', 'sheet'];
let approvalRenderSurface = 'chat';
const approvalFlushBoundNodes = new WeakSet();
// In-chat approval form sheet state (see openInChatApprovalForm).
let inChatApprovalFormId = '';
let inChatApprovalFormSig = '';
let inChatApprovalFormDeferred = false;
let inChatApprovalFormReturnFocus = null;

function approvalRequiresInput(ap) {
 return Boolean((Array.isArray(ap?.fields) && ap.fields.length > 0) || ap?.multi_select || (Array.isArray(ap?.options) && ap.options.length > 0));
}

function setApprovalRenderSurface(surface) {
 const next = text(surface).trim();
 approvalRenderSurface = APPROVAL_FORM_SURFACES.includes(next) ? next : 'chat';
}

function resolveApprovalSurface(surfaceKey) {
 const explicit = text(surfaceKey).trim();
 if (APPROVAL_FORM_SURFACES.includes(explicit)) return explicit;
 return APPROVAL_FORM_SURFACES.includes(approvalRenderSurface) ? approvalRenderSurface : 'chat';
}

function approvalSurfacePrefix(surfaceKey, ap) {
 const surface = resolveApprovalSurface(surfaceKey);
 const rawId = text(ap && ap.id != null ? ap.id : '').replace(/[^0-9A-Za-z_-]/g, '_');
 return surface + '-ap-' + rawId;
}

function isApprovalFormFocused(rootEl) {
 if (typeof document === 'undefined') return false;
 const active = document.activeElement;
 if (!active) return false;
 const tag = text(active.tagName).toUpperCase();
 if (tag !== 'INPUT' && tag !== 'TEXTAREA' && tag !== 'SELECT') return false;
 let scope = null;
 if (typeof active.closest === 'function') {
  scope = active.closest('.approval-form-card');
 } else {
  let node = active;
  while (node && !scope) {
   const cls = ' ' + text(node.className) + ' ';
   if (node.classList && typeof node.classList.contains === 'function' && node.classList.contains('approval-form-card')) scope = node;
   else if (cls.includes(' approval-form-card ')) scope = node;
   node = node.parentNode || null;
  }
 }
 if (!scope) return false;
 if (rootEl && typeof rootEl.contains === 'function') return rootEl.contains(scope);
 return !rootEl;
}

function approvalFormMode(ap) {
 if (!ap || typeof ap !== 'object') return 'classic';
 if (Array.isArray(ap.fields) && ap.fields.length > 0) return 'fields';
 if (ap.multi_select === true) return 'options';
 if (Array.isArray(ap.options) && ap.options.length > 0 && ap.allow_other) return 'options';
 return 'classic';
}

function approvalCardNeedsDelegatedForm(ap) {
 return approvalFormMode(ap) !== 'classic';
}

function approvalNormalizeOptions(rawOptions) {
 const out = [];
 const list = Array.isArray(rawOptions) ? rawOptions : [];
 for (const [idx, opt] of list.entries()) {
  if (opt && typeof opt === 'object') {
   const value = text(opt.value != null ? opt.value : (opt.id != null ? opt.id : (opt.label != null ? opt.label : idx))).trim();
   const label = text(opt.label != null ? opt.label : (opt.text != null ? opt.text : (opt.value != null ? opt.value : opt.id))).trim() || value;
   if (value) out.push({ value, label });
  } else {
   const value = text(opt).trim();
   if (value) out.push({ value, label: value });
  }
 }
 return out;
}

function approvalFieldList(ap) {
 if (!ap || !Array.isArray(ap.fields)) return [];
 return ap.fields.filter(field => field && typeof field === 'object');
}

function approvalFieldId(field, idx) {
 const raw = text(field && (field.id != null ? field.id : (field.key != null ? field.key : field.name))).trim();
 return raw || ('field_' + idx);
}

function approvalFieldType(field) {
 const raw = text(field && field.type).trim().toLowerCase();
 const allowed = ['single_select', 'multi_select', 'text', 'textarea', 'number', 'toggle', 'date', 'time', 'secret'];
 return allowed.includes(raw) ? raw : 'text';
}

function approvalRequiresVaultAdmin(ap) {
 if (!ap || typeof ap !== 'object') return false;
 if (ap.vault_lease && typeof ap.vault_lease === 'object') return true;
 return approvalFieldList(ap).some(field => approvalFieldType(field) === 'secret');
}

function approvalVaultStoredLabel(value, field) {
 const fieldSecret = Boolean(field && approvalFieldType(field) === 'secret');
 const obj = value && typeof value === 'object' && !Array.isArray(value) ? value : null;
 const objectStored = Boolean(obj && (obj.stored === true || obj.vault_ref != null || obj.vault_name != null));
 if (!fieldSecret && !objectStored) return null;
 let ref = '';
 if (obj) {
  ref = text(obj.vault_ref != null ? obj.vault_ref : (obj.vault_name != null ? obj.vault_name : '')).trim();
 }
 if (!ref && field) {
  ref = text(field.vault_ref != null ? field.vault_ref : (field.vault_name != null ? field.vault_name : (field.name != null ? field.name : ''))).trim();
 }
 if (!ref) ref = 'secret';
 if (!ref.startsWith('vault://')) ref = 'vault://' + ref;
 return '🔒 볼트 저장됨 (' + ref + ')';
}

function renderApprovalVaultLeaseBanner(ap, card) {
 if (!ap || !card || !ap.vault_lease || typeof ap.vault_lease !== 'object') return null;
 const lease = ap.vault_lease;
 const entryName = text(lease.entry_name != null ? lease.entry_name : lease.entry).trim();
 const botId = text(lease.bot_id != null ? lease.bot_id : '').trim();
 const ttlRaw = lease.ttl_seconds != null ? lease.ttl_seconds : lease.ttl;
 const ttlText = text(ttlRaw).trim();
 const reason = text(lease.reason != null ? lease.reason : '').trim();
 const banner = el('div', 'ap-vault-lease');
 banner.setAttribute('role', 'note');
 banner.dataset.entryName = entryName;
 banner.dataset.botId = botId;
 banner.dataset.ttlSeconds = ttlText;
 banner.append(el('div', 'ap-vault-lease-title', '🔐 볼트 1회성 임대 요청'));
 const facts = el('div', 'ap-vault-lease-facts');
 const addFact = (label, value) => {
  const fact = el('span', 'ap-vault-lease-fact');
  fact.append(el('strong', '', label), el('span', '', value));
  facts.append(fact);
 };
 addFact(t('비밀값', 'Secret'), entryName || '-');
 addFact(t('대상 봇', 'Bot'), botId || '-');
 addFact(t('유효 시간', 'TTL'), (ttlText || '-') + (ttlText ? t('초', 's') : ''));
 banner.append(facts);
 const quote = el('blockquote', 'ap-vault-lease-quote');
 quote.append(el('div', 'ap-vault-lease-quote-label', '봇 요청 사유 (미검증)'));
 quote.append(el('div', 'ap-vault-lease-quote-text', reason || t('사유 없음', 'No reason provided')));
 banner.append(quote);
 banner.append(el('div', 'ap-vault-lease-warning', t('승인하면 해당 봇에게 이 비밀값의 1회성 평문 조회 권한이 부여됩니다.', 'Approving grants this bot one-time plaintext retrieval of the secret.')));
 card.append(banner);
 return banner;
}

function clearApprovalSecretInputs(root) {
 const scope = root && typeof root.querySelectorAll === 'function' ? root : (typeof document !== 'undefined' ? document : null);
 if (!scope || typeof scope.querySelectorAll !== 'function') return;
 for (const node of scope.querySelectorAll('input[data-ap-secret-input],textarea[data-ap-secret-input],.ap-secret-input,.ap-secret-pem')) {
  if (node) node.value = '';
 }
}

function approvalFieldLabel(field, idx) {
 const raw = text(field && (field.label || field.title || field.name || field.id || field.key)).trim();
 return raw || t('항목 ' + (idx + 1), 'Field ' + (idx + 1));
}

function approvalFieldDefaultValue(field, type) {
 const def = field && Object.prototype.hasOwnProperty.call(field, 'default') ? field.default : undefined;
 if (type === 'toggle') return def === true || def === 'true' || def === 1 || def === '1' || def === 'on';
 if (type === 'multi_select') return Array.isArray(def) ? def.map(value => text(value)).filter(Boolean) : [];
 if (def == null) return '';
 return text(def);
}

function approvalFormDraftKey(ap) {
 return text(ap && ap.id != null ? ap.id : ap);
}

function ensureApprovalFormDraft(ap, mode) {
 const key = approvalFormDraftKey(ap);
 if (!key) return null;
 let draft = approvalFormDrafts.get(key);
 if (!draft || typeof draft !== 'object') {
  draft = {
   mode: mode || 'options',
   selected: [],
   selectedOption: '',
   otherOpen: false,
   otherText: '',
   fields: {},
   fieldOtherOpen: {},
   fieldOtherText: {},
  };
  approvalFormDrafts.set(key, draft);
 }
 if (mode) draft.mode = mode;
 return draft;
}

function clearApprovalFormDraft(id) {
 const key = text(id);
 if (!key) return;
 approvalFormDrafts.delete(key);
 try {
  if (typeof ceoInboxApprovalDrafts === 'function') ceoInboxApprovalDrafts().delete(key);
 } catch {}
}

function approvalFormHost(formEl) {
 if (!formEl) return null;
 if (typeof formEl.closest === 'function') {
  return formEl.closest('#ceoInboxList') || formEl.closest('.ktm-log') || formEl.closest('#ktmLog') || formEl.parentElement || null;
 }
 return formEl.parentNode || null;
}

function flushApprovalFormDeferredRefreshes() {
 try {
  if (typeof flushDeferredSelectionRenders === 'function') flushDeferredSelectionRenders();
 } catch {}
 try {
  if (typeof flushCeoInboxDeferredRender === 'function') flushCeoInboxDeferredRender();
 } catch {}
 try {
  if (inChatApprovalFormDeferred) syncInChatApprovalForm();
 } catch {}
}

function approvalFormCardOf(node) {
 if (!node) return null;
 if (typeof node.closest === 'function') return node.closest('.approval-form-card');
 let cur = node;
 while (cur) {
  if (cur.classList && typeof cur.classList.contains === 'function' && cur.classList.contains('approval-form-card')) return cur;
  cur = cur.parentNode || null;
 }
 return null;
}

function bindApprovalFormDeferredFlush(scope) {
 if (!scope || typeof scope.addEventListener !== 'function') return;
 if (approvalFlushBoundNodes.has(scope)) return;
 approvalFlushBoundNodes.add(scope);
 scope.addEventListener('focusout', event => {
  if (typeof setTimeout !== 'function') return;
  const sourceCard = approvalFormCardOf(event && event.target) || approvalFormCardOf(scope);
  // Focus moving within the same form card (for example to its Submit or
  // Reject button) must not trigger a deferred redraw that swallows the click.
  if (sourceCard && approvalFormCardOf(event && event.relatedTarget) === sourceCard) return;
  setTimeout(() => {
   const active = typeof document !== 'undefined' ? document.activeElement : null;
   if (sourceCard && approvalFormCardOf(active) === sourceCard) return;
   const isFormCard = Boolean(scope.classList && typeof scope.classList.contains === 'function' && scope.classList.contains('approval-form-card'));
   const root = isFormCard ? approvalFormHost(scope) : scope;
   if (isApprovalFormFocused(root)) return;
   flushApprovalFormDeferredRefreshes();
  }, 0);
 });
}

function makeApprovalErrorSummary(prefix) {
 const summary = el('div', 'ap-form-err-summary');
 summary.id = prefix + '-err-summary';
 summary.setAttribute('aria-live', 'polite');
 summary.setAttribute('role', 'status');
 summary.hidden = true;
 return summary;
}

function setApprovalFormErrorSummary(summary, messages) {
 if (!summary) return;
 const list = (Array.isArray(messages) ? messages : []).map(msg => text(msg).trim()).filter(Boolean);
 summary.replaceChildren();
 if (!list.length) {
  summary.hidden = true;
  return;
 }
 for (const msg of list) summary.append(el('div', '', msg));
 summary.hidden = false;
}

function makeApprovalInlineError(id) {
 const node = el('div', 'ap-form-err');
 node.id = id;
 node.hidden = true;
 return node;
}

function setApprovalFieldError(ref, message) {
 if (!ref) return;
 if (ref.errNode) {
  ref.errNode.textContent = message || '';
  ref.errNode.hidden = !message;
 }
 for (const control of Array.isArray(ref.controls) ? ref.controls : []) {
  if (!control || typeof control.setAttribute !== 'function') continue;
  if (message) control.setAttribute('aria-invalid', 'true');
  else control.removeAttribute('aria-invalid');
 }
}

function updateApprovalOptionsFormState(formWrap) {
 if (!formWrap || typeof formWrap.querySelector !== 'function') return;
 const multi = formWrap.dataset.approvalMulti === '1';
 const otherToggle = formWrap.querySelector('[data-ap-role="other-toggle"]');
 const otherRow = formWrap.querySelector('.ap-other-row');
 const otherInput = formWrap.querySelector('[data-ap-role="other-input"]');
 if (otherRow && otherToggle) otherRow.hidden = !otherToggle.checked;
 const submitBtn = formWrap.querySelector('.ap-form-submit');
 if (!submitBtn) return;
 let enabled = false;
 if (multi) {
  const optionInputs = [...formWrap.querySelectorAll('input[data-ap-role="option"]')];
  const anyChecked = optionInputs.some(input => input.type === 'checkbox' && input.checked);
  const otherText = otherInput ? otherInput.value.trim() : '';
  enabled = anyChecked || Boolean(otherText);
 } else {
  const checked = formWrap.querySelector('input[type="radio"][data-ap-role="option"]:checked, input[type="radio"][data-ap-role="other-toggle"]:checked');
  if (checked) enabled = checked.value === '__other__' ? Boolean(otherInput && otherInput.value.trim()) : true;
 }
 submitBtn.disabled = !enabled;
}

function syncApprovalDraftFromForm(formWrap) {
 if (!formWrap || !formWrap.dataset) return;
 const id = text(formWrap.dataset.approvalId).trim();
 if (!id) return;
 const mode = formWrap.dataset.approvalMode === 'fields' ? 'fields' : 'options';
 const draft = ensureApprovalFormDraft(id, mode);
 if (!draft) return;
 if (mode === 'options') {
  const multi = formWrap.dataset.approvalMulti === '1';
  const optionInputs = [...formWrap.querySelectorAll('input[data-ap-role="option"]')];
  const checked = optionInputs.find(input => input.type === (multi ? 'checkbox' : 'radio') && input.checked) || null;
  const otherToggle = formWrap.querySelector('[data-ap-role="other-toggle"]');
  const otherInput = formWrap.querySelector('[data-ap-role="other-input"]');
  const otherChecked = Boolean(otherToggle && otherToggle.checked);
  draft.selected = multi ? optionInputs.filter(input => input.type === 'checkbox' && input.checked).map(input => input.value) : [];
  draft.selectedOption = multi ? '' : (otherChecked ? '__other__' : (checked ? checked.value : ''));
  draft.otherOpen = otherChecked;
  draft.otherText = otherInput ? String(otherInput.value || '') : '';
  return;
 }
 draft.fields = {};
 draft.fieldOtherOpen = {};
 draft.fieldOtherText = {};
 for (const wrapper of formWrap.querySelectorAll('.ap-form-field')) {
  const fid = text(wrapper.dataset.fieldId).trim();
  const type = formWrap.dataset.approvalMode === 'fields' ? (wrapper.dataset.fieldType || 'text') : 'text';
  if (!fid) continue;
  if (type === 'secret') continue;
  if (type === 'toggle') {
   const cb = wrapper.querySelector('.ap-toggle-input');
   draft.fields[fid] = Boolean(cb && cb.checked);
   continue;
  }
  if (type === 'single_select') {
   const checkedOpt = wrapper.querySelector('input[data-ap-field-option]:checked');
   const otherToggle = wrapper.querySelector('[data-ap-field-other-toggle]');
   const otherInput = wrapper.querySelector('[data-ap-field-other-input]');
   const otherOn = Boolean(otherToggle && otherToggle.checked);
   draft.fieldOtherOpen[fid] = otherOn;
   draft.fieldOtherText[fid] = otherInput ? String(otherInput.value || '') : '';
   draft.fields[fid] = otherOn ? '' : (checkedOpt ? checkedOpt.value : '');
   continue;
  }
  if (type === 'multi_select') {
   const selected = [...wrapper.querySelectorAll('input[data-ap-field-option]:checked')].map(input => input.value);
   const otherToggle = wrapper.querySelector('[data-ap-field-other-toggle]');
   const otherInput = wrapper.querySelector('[data-ap-field-other-input]');
   draft.fields[fid] = selected;
   draft.fieldOtherOpen[fid] = Boolean(otherToggle && otherToggle.checked);
   draft.fieldOtherText[fid] = otherInput ? String(otherInput.value || '') : '';
   continue;
  }
  const input = wrapper.querySelector('input,textarea,select');
  draft.fields[fid] = input ? String(input.value == null ? '' : input.value) : '';
 }
}

function captureApprovalFormDrafts(root) {
 if (!root || typeof root.querySelectorAll !== 'function') return;
 for (const formWrap of root.querySelectorAll('.approval-form-card')) syncApprovalDraftFromForm(formWrap);
}

function applyApprovalDraftToForm(formWrap) {
 if (!formWrap || !formWrap.dataset) return;
 const id = text(formWrap.dataset.approvalId).trim();
 if (!id) return;
 const draft = approvalFormDrafts.get(id);
 if (!draft || typeof draft !== 'object') return;
 const mode = formWrap.dataset.approvalMode === 'fields' ? 'fields' : 'options';
 if (mode === 'options' && draft.mode === 'options') {
  const multi = formWrap.dataset.approvalMulti === '1';
  const selected = Array.isArray(draft.selected) ? draft.selected.map(text) : [];
  for (const input of formWrap.querySelectorAll('input[data-ap-role="option"]')) {
   input.checked = multi ? selected.includes(input.value) : draft.selectedOption === input.value;
  }
  const otherToggle = formWrap.querySelector('[data-ap-role="other-toggle"]');
  if (otherToggle) otherToggle.checked = multi ? Boolean(draft.otherOpen) : draft.selectedOption === '__other__';
  const otherInput = formWrap.querySelector('[data-ap-role="other-input"]');
  if (otherInput) otherInput.value = typeof draft.otherText === 'string' ? draft.otherText : '';
  updateApprovalOptionsFormState(formWrap);
  return;
 }
 if (mode !== 'fields' || draft.mode !== 'fields') return;
 for (const wrapper of formWrap.querySelectorAll('.ap-form-field')) {
  const fid = text(wrapper.dataset.fieldId).trim();
  const type = wrapper.dataset.fieldType || 'text';
  if (type === 'secret') continue;
  if (!fid || !Object.prototype.hasOwnProperty.call(draft.fields || {}, fid)) continue;
  const value = draft.fields[fid];
  const otherOpen = Boolean(draft.fieldOtherOpen && draft.fieldOtherOpen[fid]);
  const otherText = draft.fieldOtherText && draft.fieldOtherText[fid] != null ? text(draft.fieldOtherText[fid]) : '';
  if (type === 'single_select') {
   for (const radio of wrapper.querySelectorAll('input[data-ap-field-option]')) radio.checked = !otherOpen && radio.value === text(value);
   const otherToggle = wrapper.querySelector('[data-ap-field-other-toggle]');
   const otherInput = wrapper.querySelector('[data-ap-field-other-input]');
   if (otherToggle) otherToggle.checked = otherOpen;
   if (otherInput) otherInput.value = otherText;
   const row = wrapper.querySelector('.ap-other-row');
   if (row && otherToggle) row.hidden = !otherToggle.checked;
   continue;
  }
  if (type === 'multi_select') {
   const selected = Array.isArray(value) ? value.map(text) : [];
   for (const cb of wrapper.querySelectorAll('input[data-ap-field-option]')) cb.checked = selected.includes(cb.value);
   const otherToggle = wrapper.querySelector('[data-ap-field-other-toggle]');
   const otherInput = wrapper.querySelector('[data-ap-field-other-input]');
   if (otherToggle) otherToggle.checked = otherOpen;
   if (otherInput) otherInput.value = otherText;
   const row = wrapper.querySelector('.ap-other-row');
   if (row && otherToggle) row.hidden = !otherToggle.checked;
   continue;
  }
  if (type === 'toggle') {
   const cb = wrapper.querySelector('.ap-toggle-input');
   if (cb) cb.checked = Boolean(value);
   continue;
  }
  const input = wrapper.querySelector('input,textarea');
  if (input) input.value = value == null ? '' : String(value);
 }
}

function restoreApprovalFormDrafts(root) {
 if (!root || typeof root.querySelectorAll !== 'function') return;
 for (const formWrap of root.querySelectorAll('.approval-form-card')) applyApprovalDraftToForm(formWrap);
}

function buildApprovalSecondaryActions(ap, card, prefix, submitBtn) {
 const actions = el('div', 'kt-approval-actions');
 const rejectBtn = el('button', 'kt-approval-reject', t('반려', 'Reject'));
 const reviseBtn = el('button', 'kt-approval-revise', t('수정 요청', 'Request revision'));
 const cancelBtn = el('button', 'kt-approval-cancel', t('취소', 'Cancel'));
 for (const btn of [rejectBtn, reviseBtn, cancelBtn]) btn.type = 'button';
 const noteWrap = el('div', 'kt-approval-note-editor');
 noteWrap.hidden = true;
 const noteInput = document.createElement('input');
 noteInput.type = 'text';
 noteInput.className = 'kt-approval-note-input';
 noteInput.maxLength = 500;
 noteInput.id = prefix + '-note';
 noteInput.placeholder = t('수정 지시 내용 (필수)…', 'Revision note (required)…');
 noteInput.setAttribute('aria-label', t('수정 지시 내용', 'Revision instructions'));
 const noteSend = el('button', 'kt-approval-note-send', t('지시 보내기', 'Send instructions'));
 noteSend.type = 'button';
 const submitRevision = () => {
  const note = noteInput.value.trim();
  if (!note) {
   status('ktmStatus', t('수정 지시 내용을 입력해 주세요.', 'Enter revision instructions.'));
   noteInput.focus();
   return;
  }
  void submitApprovalDecision(ap, 'revised', note, card);
 };
 noteSend.addEventListener('click', event => { event.stopPropagation(); submitRevision(); });
 noteInput.addEventListener('click', event => event.stopPropagation());
 noteInput.addEventListener('keydown', event => {
  if (event.key === 'Enter') {
   event.preventDefault();
   event.stopPropagation();
   submitRevision();
  }
 });
 noteWrap.append(noteInput, noteSend);
 rejectBtn.addEventListener('click', event => { event.stopPropagation(); void submitApprovalDecision(ap, 'rejected', '', card); });
 cancelBtn.addEventListener('click', event => { event.stopPropagation(); void submitApprovalCancel(ap, card); });
 reviseBtn.addEventListener('click', event => {
  event.stopPropagation();
  noteWrap.hidden = !noteWrap.hidden;
  if (!noteWrap.hidden) noteInput.focus();
 });
 if (submitBtn) actions.append(submitBtn);
 actions.append(rejectBtn, reviseBtn, cancelBtn);
 return { actions, noteWrap };
}

function renderApprovalOptionsForm(ap, card, surfaceKey) {
 const surface = resolveApprovalSurface(surfaceKey);
 const prefix = approvalSurfacePrefix(surface, ap);
 const multi = ap.multi_select === true;
 const allowOther = ap.allow_other === true;
 const options = approvalNormalizeOptions(ap.options);
 const existing = approvalFormDrafts.get(approvalFormDraftKey(ap)) || null;
 const formWrap = el('div', 'approval-form-card');
 formWrap.dataset.approvalId = text(ap.id);
 formWrap.dataset.surface = surface;
 formWrap.dataset.approvalMode = 'options';
 formWrap.dataset.approvalMulti = multi ? '1' : '0';
 const summary = makeApprovalErrorSummary(prefix);
 formWrap.append(summary);
 const chipRow = el('div', 'ap-chip-row');
 chipRow.setAttribute('role', multi ? 'group' : 'radiogroup');
 chipRow.setAttribute('aria-label', t('선택지', 'Options'));
 for (const [idx, opt] of options.entries()) {
  const input = document.createElement('input');
  input.type = multi ? 'checkbox' : 'radio';
  input.id = prefix + '-opt-' + idx;
  input.value = opt.value;
  input.name = multi ? (prefix + '-opts') : (prefix + '-opt');
  input.dataset.apRole = 'option';
  input.checked = multi
   ? Boolean(existing && Array.isArray(existing.selected) && existing.selected.includes(opt.value))
   : Boolean(existing && existing.selectedOption === opt.value);
  const chip = el('label', 'ap-chip-opt');
  chip.setAttribute('for', input.id);
  chip.append(input, el('span', '', opt.label));
  chipRow.append(chip);
 }
 let otherToggle = null;
 let otherInput = null;
 let otherRow = null;
 if (allowOther) {
  const toggleId = prefix + '-other-toggle';
  otherToggle = document.createElement('input');
  otherToggle.id = toggleId;
  otherToggle.dataset.apRole = 'other-toggle';
  if (multi) {
   otherToggle.type = 'checkbox';
   otherToggle.name = prefix + '-other-toggle';
   otherToggle.checked = Boolean(existing && existing.otherOpen);
  } else {
   otherToggle.type = 'radio';
   otherToggle.name = prefix + '-opt';
   otherToggle.value = '__other__';
   otherToggle.checked = Boolean(existing && existing.selectedOption === '__other__');
  }
  const otherChip = el('label', 'ap-chip-opt ap-chip-other');
  otherChip.setAttribute('for', toggleId);
  otherChip.append(otherToggle, el('span', '', t('기타 (직접 입력)', 'Other (type in)')));
  chipRow.append(otherChip);
  otherRow = el('div', 'ap-other-row');
  otherInput = document.createElement('input');
  otherInput.type = 'text';
  otherInput.id = prefix + '-other';
  otherInput.maxLength = 400;
  otherInput.dataset.apRole = 'other-input';
  otherInput.placeholder = t('직접 입력…', 'Type here…');
  otherInput.setAttribute('aria-label', t('기타 직접 입력', 'Other value'));
  otherInput.setAttribute('aria-describedby', prefix + '-err');
  if (existing && typeof existing.otherText === 'string') otherInput.value = existing.otherText;
  otherRow.append(otherInput);
 }
 const errNode = makeApprovalInlineError(prefix + '-err');
 errNode.setAttribute('aria-live', 'polite');
 formWrap.append(chipRow);
 if (otherRow) formWrap.append(otherRow);
 formWrap.append(errNode);
 const submitBtn = el('button', 'primary ap-form-submit', t('제출 / 승인', 'Submit / Approve'));
 submitBtn.type = 'button';
 submitBtn.id = prefix + '-submit';
 const { actions, noteWrap } = buildApprovalSecondaryActions(ap, card, prefix, submitBtn);
 formWrap.append(actions, noteWrap);
 const clearError = () => {
  errNode.textContent = '';
  errNode.hidden = true;
  setApprovalFormErrorSummary(summary, []);
  for (const input of formWrap.querySelectorAll('input[aria-invalid="true"]')) input.removeAttribute('aria-invalid');
 };
 const failValidation = message => {
  errNode.textContent = message;
  errNode.hidden = false;
  setApprovalFormErrorSummary(summary, [message]);
  if (otherInput && allowOther) otherInput.setAttribute('aria-invalid', 'true');
  const firstInput = formWrap.querySelector('.ap-chip-row input');
  if (firstInput && typeof firstInput.focus === 'function') firstInput.focus();
 };
 submitBtn.addEventListener('click', event => {
  event.stopPropagation();
  if (multi) {
   const selected = [...formWrap.querySelectorAll('input[data-ap-role="option"]:checked')].map(input => input.value);
   const other = allowOther && otherInput ? otherInput.value.trim() : '';
   if (!selected.length && !other) {
    failValidation(t('선택지를 하나 이상 고르거나 기타 내용을 입력해 주세요.', 'Select at least one option or enter the other value.'));
    return;
   }
   clearError();
   const payload = { selected_options: selected };
   if (other) payload.other_text = other;
   void submitApprovalDecision(ap, 'approved', '', card, null, payload);
   return;
  }
  const checked = formWrap.querySelector('input[type="radio"][data-ap-role="option"]:checked, input[type="radio"][data-ap-role="other-toggle"]:checked');
  if (!checked) {
   failValidation(t('선택지를 하나 골라 주세요.', 'Choose one option.'));
   return;
  }
  if (checked.value === '__other__') {
   const other = otherInput ? otherInput.value.trim() : '';
   if (!other) {
    failValidation(t('기타 내용을 입력해 주세요.', 'Enter the other value.'));
    if (otherInput && typeof otherInput.focus === 'function') otherInput.focus();
    return;
   }
   clearError();
   void submitApprovalDecision(ap, 'approved', '', card, null, { other_text: other });
   return;
  }
  clearError();
  void submitApprovalDecision(ap, 'approved', '', card, checked.value, {});
 });
 formWrap.addEventListener('input', () => {
  updateApprovalOptionsFormState(formWrap);
  syncApprovalDraftFromForm(formWrap);
  clearError();
 });
 formWrap.addEventListener('change', () => {
  updateApprovalOptionsFormState(formWrap);
  syncApprovalDraftFromForm(formWrap);
  clearError();
 });
 updateApprovalOptionsFormState(formWrap);
 return formWrap;
}

function renderApprovalFieldsForm(ap, card, surfaceKey) {
 const surface = resolveApprovalSurface(surfaceKey);
 const prefix = approvalSurfacePrefix(surface, ap);
 const fields = approvalFieldList(ap);
 const existing = approvalFormDrafts.get(approvalFormDraftKey(ap)) || null;
 const formWrap = el('div', 'approval-form-card');
 formWrap.dataset.approvalId = text(ap.id);
 formWrap.dataset.surface = surface;
 formWrap.dataset.approvalMode = 'fields';
 const summary = makeApprovalErrorSummary(prefix);
 formWrap.append(summary);
 const refs = [];
 for (const [idx, field] of fields.entries()) {
  const fid = approvalFieldId(field, idx);
  const type = approvalFieldType(field);
  const labelText = approvalFieldLabel(field, idx);
  const required = Boolean(field.required);
  const baseId = prefix + '-f' + idx;
  const errId = baseId + '-err';
  const descId = baseId + '-desc';
  const wrapper = el('div', 'ap-form-field');
  wrapper.dataset.fieldId = fid;
  wrapper.dataset.fieldType = type;
  wrapper.dataset.fieldIndex = String(idx);
  const existingHasField = Boolean(existing && existing.fields && Object.prototype.hasOwnProperty.call(existing.fields, fid));
  const draftValue = existingHasField ? existing.fields[fid] : undefined;
  const draftOtherOpen = Boolean(existing && existing.fieldOtherOpen && existing.fieldOtherOpen[fid]);
  const draftOtherText = existing && existing.fieldOtherText && existing.fieldOtherText[fid] != null ? text(existing.fieldOtherText[fid]) : '';
  const controls = [];
  const displayNodes = [];
  const errNode = makeApprovalInlineError(errId);
  const descText = text(field.description || field.help || field.hint || field.description_text).trim();
  let otherRow = null;
  let otherToggle = null;
  let otherInput = null;
  let secretInputRef = null;
  let secretAreaRef = null;
  let pemToggleRef = null;
  if (type === 'single_select' || type === 'multi_select') {
   const options = approvalNormalizeOptions(field.options);
   const allowOther = field.allow_other === true;
   const initialValue = existingHasField ? draftValue : approvalFieldDefaultValue(field, type);
   const selectedList = type === 'multi_select'
    ? (Array.isArray(initialValue) ? initialValue.map(text) : [])
    : [];
   const singleValue = type === 'single_select' ? text(initialValue) : '';
   const matchedOption = options.some(opt => type === 'multi_select' ? selectedList.includes(opt.value) : opt.value === singleValue);
   const useOther = draftOtherOpen || (type === 'single_select' && allowOther && Boolean(singleValue) && !matchedOption) || (allowOther && Boolean(draftOtherText) && type === 'single_select');
   const initialOtherText = draftOtherText || (useOther && type === 'single_select' ? singleValue : '');
   const group = el('div', 'ap-chip-row');
   group.setAttribute('role', type === 'multi_select' ? 'group' : 'radiogroup');
   group.setAttribute('aria-label', labelText);
   for (const [oi, opt] of options.entries()) {
    const input = document.createElement('input');
    input.type = type === 'multi_select' ? 'checkbox' : 'radio';
    input.id = baseId + '-opt-' + oi;
    input.value = opt.value;
    input.name = type === 'multi_select' ? (baseId + '-opts') : (baseId + '-opt');
    input.dataset.apFieldOption = '1';
    input.setAttribute('aria-describedby', descText ? (descId + ' ' + errId) : errId);
    if (required) input.setAttribute('aria-required', 'true');
    input.checked = type === 'multi_select'
     ? selectedList.includes(opt.value)
     : (!useOther && singleValue === opt.value);
    const chip = el('label', 'ap-chip-opt');
    chip.setAttribute('for', input.id);
    chip.append(input, el('span', '', opt.label));
    group.append(chip);
    controls.push(input);
   }
   if (allowOther) {
    otherToggle = document.createElement('input');
    otherToggle.id = baseId + '-other-toggle';
    otherToggle.dataset.apFieldOtherToggle = '1';
    otherToggle.setAttribute('aria-describedby', descText ? (descId + ' ' + errId) : errId);
    if (required) otherToggle.setAttribute('aria-required', 'true');
    if (type === 'multi_select') {
     otherToggle.type = 'checkbox';
     otherToggle.name = baseId + '-opts';
     otherToggle.checked = Boolean(useOther || draftOtherOpen);
    } else {
     otherToggle.type = 'radio';
     otherToggle.name = baseId + '-opt';
     otherToggle.value = '__other__';
     otherToggle.checked = Boolean(useOther || draftOtherOpen);
    }
    const otherChip = el('label', 'ap-chip-opt ap-chip-other');
    otherChip.setAttribute('for', otherToggle.id);
    otherChip.append(otherToggle, el('span', '', t('기타 (직접 입력)', 'Other (type in)')));
    group.append(otherChip);
    controls.push(otherToggle);
    otherRow = el('div', 'ap-other-row');
    otherInput = document.createElement('input');
    otherInput.type = 'text';
    otherInput.id = baseId + '-other';
    otherInput.maxLength = 400;
    otherInput.dataset.apFieldOtherInput = '1';
    otherInput.placeholder = t('직접 입력…', 'Type here…');
    otherInput.setAttribute('aria-label', labelText + ' ' + t('기타 직접 입력', 'other value'));
    otherInput.setAttribute('aria-describedby', descText ? (descId + ' ' + errId) : errId);
    otherInput.value = initialOtherText;
    otherRow.append(otherInput);
    otherRow.hidden = !otherToggle.checked;
    controls.push(otherInput);
   }
   // If there are no options and no other toggle, keep a focusable fallback control.
   if (!controls.length) {
    const fallback = document.createElement('input');
    fallback.type = 'text';
    fallback.id = baseId;
    fallback.maxLength = 400;
    fallback.setAttribute('aria-describedby', descText ? (descId + ' ' + errId) : errId);
    group.append(fallback);
    controls.push(fallback);
   }
   displayNodes.push(group);
   if (otherRow) displayNodes.push(otherRow);
  } else if (type === 'secret') {
   const vaultName = text(field.vault_name != null ? field.vault_name : (field.name != null ? field.name : fid)).trim() || fid;
   const serviceHint = text(field.service_hint != null ? field.service_hint : field.service).trim();
   const target = el('div', 'ap-secret-target');
   target.dataset.vaultName = vaultName;
   target.append(el('span', 'ap-secret-target-label', '🔐 볼트 생성 전용'), el('strong', 'ap-secret-target-name', 'vault://' + vaultName));
   if (serviceHint) target.append(el('span', 'ap-secret-target-service', serviceHint));
   displayNodes.push(target);
   const secretInput = document.createElement('input');
   secretInput.type = 'password';
   secretInput.id = baseId;
   secretInput.className = 'ap-field-control ap-secret-input';
   secretInput.autocomplete = 'new-password';
   secretInput.dataset.apSecretInput = '1';
   secretInput.setAttribute('aria-describedby', descText ? (descId + ' ' + errId) : errId);
   if (required) secretInput.setAttribute('aria-required', 'true');
   const eyeBtn = el('button', 'ap-secret-eye', t('표시', 'Show'));
   eyeBtn.type = 'button';
   eyeBtn.setAttribute('aria-pressed', 'false');
   eyeBtn.setAttribute('aria-label', t('비밀값 표시 전환', 'Toggle secret visibility'));
   eyeBtn.addEventListener('click', event => {
    event.stopPropagation();
    const reveal = secretInput.type === 'password';
    secretInput.type = reveal ? 'text' : 'password';
    eyeBtn.textContent = reveal ? t('숨기기', 'Hide') : t('표시', 'Show');
    eyeBtn.setAttribute('aria-pressed', reveal ? 'true' : 'false');
   });
   const singleRow = el('div', 'ap-secret-single-row');
   singleRow.append(secretInput, eyeBtn);
   displayNodes.push(singleRow);
   const pemToggle = document.createElement('input');
   pemToggle.type = 'checkbox';
   pemToggle.id = baseId + '-pem';
   pemToggle.className = 'ap-secret-pem-toggle';
   pemToggle.setAttribute('aria-label', t('여러 줄 키(PEM)', 'Multi-line key (PEM)'));
   const pemToggleRow = el('label', 'ap-secret-pem-toggle-row');
   pemToggleRow.setAttribute('for', pemToggle.id);
   pemToggleRow.append(pemToggle, el('span', 'ap-secret-pem-label', t('여러 줄 키(PEM)', 'Multi-line key (PEM)')));
   displayNodes.push(pemToggleRow);
   const pemWrap = el('div', 'ap-secret-pem-wrap');
   pemWrap.hidden = true;
   const secretArea = document.createElement('textarea');
   secretArea.id = baseId + '-pem-input';
   secretArea.rows = 4;
   secretArea.autocomplete = 'off';
   secretArea.spellcheck = false;
   secretArea.className = 'ap-field-control ap-secret-pem';
   secretArea.dataset.apSecretInput = '1';
   secretArea.placeholder = t('PEM 키 전체를 붙여넣으세요', 'Paste the full PEM key');
   secretArea.setAttribute('aria-describedby', descText ? (descId + ' ' + errId) : errId);
   secretArea.setAttribute('aria-label', labelText + ' ' + t('여러 줄 키', 'multi-line key'));
   if (required) secretArea.setAttribute('aria-required', 'true');
   const pemEyeBtn = el('button', 'ap-secret-eye ap-secret-pem-eye', t('표시', 'Show'));
   pemEyeBtn.type = 'button';
   pemEyeBtn.setAttribute('aria-pressed', 'false');
   pemEyeBtn.setAttribute('aria-label', t('PEM 값 표시 전환', 'Toggle PEM visibility'));
   pemEyeBtn.addEventListener('click', event => {
    event.stopPropagation();
    const reveal = secretArea.classList.toggle('is-revealed');
    pemEyeBtn.textContent = reveal ? t('숨기기', 'Hide') : t('표시', 'Show');
    pemEyeBtn.setAttribute('aria-pressed', reveal ? 'true' : 'false');
   });
   pemToggle.addEventListener('change', () => {
    const pemOn = Boolean(pemToggle.checked);
    singleRow.hidden = pemOn;
    pemWrap.hidden = !pemOn;
    if (!pemOn) {
     secretArea.classList.remove('is-revealed');
     pemEyeBtn.textContent = t('표시', 'Show');
     pemEyeBtn.setAttribute('aria-pressed', 'false');
    }
   });
   pemWrap.append(secretArea, pemEyeBtn);
   displayNodes.push(pemWrap);
   controls.push(secretInput, secretArea);
   wrapper.dataset.secretField = '1';
   secretInputRef = secretInput;
   secretAreaRef = secretArea;
   pemToggleRef = pemToggle;
  } else if (type === 'toggle') {
   const initialToggle = existingHasField ? Boolean(draftValue) : approvalFieldDefaultValue(field, 'toggle');
   const toggleInput = document.createElement('input');
   toggleInput.type = 'checkbox';
   toggleInput.id = baseId;
   toggleInput.className = 'ap-toggle-input';
   toggleInput.checked = initialToggle;
   toggleInput.setAttribute('aria-describedby', descText ? (descId + ' ' + errId) : errId);
   toggleInput.setAttribute('aria-required', 'true');
   const toggleRow = el('div', 'ap-toggle-row');
   const track = el('label', 'ap-toggle-track');
   track.setAttribute('for', toggleInput.id);
   track.append(el('span', 'ap-toggle-thumb'));
   toggleRow.append(toggleInput, track);
   controls.push(toggleInput);
   displayNodes.push(toggleRow);
  } else if (type === 'textarea') {
   const area = document.createElement('textarea');
   area.id = baseId;
   area.rows = 3;
   area.maxLength = 2000;
   area.className = 'ap-field-control';
   area.value = existingHasField ? text(draftValue == null ? '' : draftValue) : approvalFieldDefaultValue(field, type);
   area.setAttribute('aria-describedby', descText ? (descId + ' ' + errId) : errId);
   if (required) area.setAttribute('aria-required', 'true');
   controls.push(area);
   displayNodes.push(area);
  } else {
   const input = document.createElement('input');
   input.type = type === 'number' ? 'number' : (type === 'date' ? 'date' : (type === 'time' ? 'time' : 'text'));
   input.id = baseId;
   if (type === 'text') input.maxLength = 400;
   if (type === 'number') {
    if (field.min != null && field.min !== '') input.min = text(field.min);
    if (field.max != null && field.max !== '') input.max = text(field.max);
    input.step = field.step != null && field.step !== '' ? text(field.step) : 'any';
   }
   input.className = 'ap-field-control';
   input.value = existingHasField ? text(draftValue == null ? '' : draftValue) : approvalFieldDefaultValue(field, type);
   input.setAttribute('aria-describedby', descText ? (descId + ' ' + errId) : errId);
   if (required) input.setAttribute('aria-required', 'true');
   controls.push(input);
   displayNodes.push(input);
  }
  const label = el('label', 'ap-form-label');
  label.setAttribute('for', controls.length && controls[0].id ? controls[0].id : baseId);
  label.append(text(labelText));
  if (required) {
   const star = el('span', 'ap-req', '*');
   star.setAttribute('aria-hidden', 'true');
   label.append(' ', star);
  }
  wrapper.append(label);
  if (descText) {
   const desc = el('div', 'ap-form-desc', descText);
   desc.id = descId;
   wrapper.append(desc);
  }
  for (const node of displayNodes) wrapper.append(node);
  wrapper.append(errNode);
  const ref = { field, fid, type, idx, labelText, wrapper, errNode, controls, otherRow, otherToggle, otherInput, secretInput: secretInputRef, secretArea: secretAreaRef, pemToggle: pemToggleRef };
  refs.push(ref);
  wrapper.addEventListener('input', () => {
   setApprovalFieldError(ref, '');
   setApprovalFormErrorSummary(summary, []);
   syncApprovalDraftFromForm(formWrap);
  });
  wrapper.addEventListener('change', () => {
   if (otherToggle && otherRow) otherRow.hidden = !otherToggle.checked;
   setApprovalFieldError(ref, '');
   setApprovalFormErrorSummary(summary, []);
   syncApprovalDraftFromForm(formWrap);
  });
  formWrap.append(wrapper);
 }
 const submitBtn = el('button', 'primary ap-form-submit', t('제출 / 승인', 'Submit / Approve'));
 submitBtn.type = 'button';
 submitBtn.id = prefix + '-submit';
 const { actions, noteWrap } = buildApprovalSecondaryActions(ap, card, prefix, submitBtn);
 formWrap.append(actions, noteWrap);
 submitBtn.addEventListener('click', event => {
  event.stopPropagation();
  const { answers, errors } = collectApprovalFieldAnswers(refs, summary);
  if (errors.length) {
   for (const { ref, message } of errors) setApprovalFieldError(ref, message);
   setApprovalFormErrorSummary(summary, errors.map(err => err.ref.labelText + ': ' + err.message));
   const firstRef = errors[0].ref;
   const target = firstRef.controls.find(control => control && control.id && typeof control.focus === 'function');
   if (target) target.focus();
   return;
  }
  for (const ref of refs) setApprovalFieldError(ref, '');
  setApprovalFormErrorSummary(summary, []);
  void submitApprovalDecision(ap, 'approved', '', card, null, { answers });
 });
 return formWrap;
}

function collectApprovalFieldAnswers(refs, summary) {
 const answers = {};
 const errors = [];
 for (const ref of refs) {
  const { field, fid, type, wrapper } = ref;
  const required = Boolean(field.required);
  let value;
  let message = '';
  if (type === 'single_select') {
   const checkedOpt = wrapper.querySelector('input[data-ap-field-option]:checked');
   const otherToggle = wrapper.querySelector('[data-ap-field-other-toggle]');
   const otherInput = wrapper.querySelector('[data-ap-field-other-input]');
   if (otherToggle && otherToggle.checked) {
    const otherText = otherInput ? otherInput.value.trim() : '';
    if (!otherText) message = t('기타 내용을 입력해 주세요.', 'Enter the other value.');
    value = otherText;
   } else {
    value = checkedOpt ? checkedOpt.value : '';
   }
   if (!message && required && !value) message = t('필수 항목입니다.', 'This field is required.');
  } else if (type === 'multi_select') {
   const selected = [...wrapper.querySelectorAll('input[data-ap-field-option]:checked')].map(input => input.value).filter(Boolean);
   const otherToggle = wrapper.querySelector('[data-ap-field-other-toggle]');
   const otherInput = wrapper.querySelector('[data-ap-field-other-input]');
   if (otherToggle && otherToggle.checked) {
    const otherText = otherInput ? otherInput.value.trim() : '';
    if (!otherText) message = t('기타 내용을 입력해 주세요.', 'Enter the other value.');
    else selected.push(otherText);
   }
   value = selected;
   if (!message && required && !selected.length) message = t('하나 이상 선택해 주세요.', 'Select at least one option.');
  } else if (type === 'secret') {
   const pemToggle = ref.pemToggle || wrapper.querySelector('.ap-secret-pem-toggle');
   const pemOn = Boolean(pemToggle && pemToggle.checked);
   const control = pemOn
    ? (ref.secretArea || wrapper.querySelector('textarea.ap-secret-pem'))
    : (ref.secretInput || wrapper.querySelector('input.ap-secret-input'));
   const raw = control ? String(control.value || '') : '';
   value = pemOn ? raw.replace(/\r\n/g, '\n').trim() : raw.trim();
   if (!value && required) message = t('필수 항목입니다.', 'This field is required.');
  } else if (type === 'toggle') {
   const input = wrapper.querySelector('.ap-toggle-input');
   value = Boolean(input && input.checked);
  } else {
   const input = wrapper.querySelector('input,textarea');
   const raw = input ? String(input.value || '').trim() : '';
   const badInput = Boolean(input && input.validity && input.validity.badInput && (type === 'number' || type === 'date' || type === 'time'));
   if (!raw && badInput) {
    message = type === 'number'
     ? t('숫자를 입력해 주세요.', 'Enter a number.')
     : type === 'date'
      ? t('날짜를 올바르게 입력해 주세요.', 'Enter a valid date.')
      : t('시간을 올바르게 입력해 주세요.', 'Enter a valid time.');
    value = '';
   } else if (!raw) {
    if (required) message = t('필수 항목입니다.', 'This field is required.');
    value = type === 'number' ? '' : '';
   } else if (type === 'number') {
    const numeric = Number(raw);
    const min = field.min != null && field.min !== '' ? Number(field.min) : null;
    const max = field.max != null && field.max !== '' ? Number(field.max) : null;
    if (!Number.isFinite(numeric)) message = t('숫자를 입력해 주세요.', 'Enter a number.');
    else if (min !== null && Number.isFinite(min) && numeric < min) message = t('최소 ' + min + ' 이상이어야 합니다.', 'Must be at least ' + min + '.');
    else if (max !== null && Number.isFinite(max) && numeric > max) message = t('최대 ' + max + ' 이하여야 합니다.', 'Must be at most ' + max + '.');
    value = Number.isFinite(numeric) ? numeric : raw;
   } else if (type === 'date') {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(raw)) message = t('날짜를 올바르게 입력해 주세요.', 'Enter a valid date.');
    value = raw;
   } else if (type === 'time') {
    if (!/^\d{2}:\d{2}(:\d{2})?$/.test(raw)) message = t('시간을 올바르게 입력해 주세요.', 'Enter a valid time.');
    value = raw;
   } else {
    value = raw;
   }
  }
  if (message) errors.push({ ref, message });
  const blankOptional = !required && (
   (type === 'number' || type === 'date' || type === 'time' || type === 'text' || type === 'textarea' || type === 'single_select' || type === 'secret')
   && (value === '' || value == null)
  );
  if (!blankOptional) answers[fid] = value;
 }
 return { answers, errors };
}

function renderDelegatedApprovalCardForm(ap, card, surfaceKey) {
 const mode = approvalFormMode(ap);
 if (!card || mode === 'classic') return null;
 const formWrap = mode === 'fields'
  ? renderApprovalFieldsForm(ap, card, surfaceKey)
  : renderApprovalOptionsForm(ap, card, surfaceKey);
 bindApprovalFormDeferredFlush(formWrap);
 card.append(formWrap);
 return formWrap;
}

function formatApprovalAnswerValue(value, field) {
 const vaultStored = approvalVaultStoredLabel(value, field);
 if (vaultStored) return vaultStored;
 if (Array.isArray(value)) {
  const list = value.map(item => text(item).trim()).filter(Boolean);
  return list.length ? list.join(', ') : '-';
 }
 if (typeof value === 'boolean') return value ? t('예', 'Yes') : t('아니요', 'No');
 if (field && approvalFieldType(field) === 'toggle') return value === true || value === 'true' ? t('예', 'Yes') : t('아니요', 'No');
 if (value == null || value === '') return '-';
 return text(value);
}

function approvalAnswerKeyLabel(key, fields) {
 if (key === 'selected_options' || key === 'selected_option') return t('선택 항목', 'Selected option');
 if (key === 'other_text') return t('직접 입력', 'Direct input');
 const idx = fields ? fields.findIndex((field, i) => approvalFieldId(field, i) === key) : -1;
 if (idx >= 0) return approvalFieldLabel(fields[idx], idx);
 return key;
}

function renderApprovalAnswersSummary(ap, card) {
 if (!ap || !card) return false;
 const answers = ap.answers && typeof ap.answers === 'object' && !Array.isArray(ap.answers) ? ap.answers : null;
 const hasAnswerKey = key => Boolean(answers && Object.prototype.hasOwnProperty.call(answers, key));
 const cleanList = value => Array.isArray(value) ? value.map(item => text(item).trim()).filter(Boolean) : [];
 const cleanText = value => text(value).trim();
 const topSelectedOptions = cleanList(ap.selected_options);
 const answerSelectedOptions = hasAnswerKey('selected_options') ? cleanList(answers.selected_options) : [];
 const selectedOptions = topSelectedOptions.length ? topSelectedOptions : answerSelectedOptions;
 const topOtherText = cleanText(ap.other_text);
 const answerOtherText = hasAnswerKey('other_text') ? cleanText(answers.other_text) : '';
 const otherText = topOtherText || answerOtherText;
 const selectedOption = cleanText(ap.selected_option);
 const hasAnswers = Boolean(answers && Object.keys(answers).length);
 const fields = approvalFieldList(ap);
 const fieldMode = fields.length > 0;
 if (!hasAnswers && !selectedOptions.length && !otherText && !selectedOption) return false;
 const dl = el('dl', 'ap-answers-summary');
 const addRow = (label, value) => {
  const row = el('div', 'ap-answers-row');
  row.append(el('dt', '', label), el('dd', '', value));
  dl.append(row);
 };
 if (fieldMode) {
  const hasSelectedOptionField = fields.some((field, idx) => approvalFieldId(field, idx) === 'selected_option');
  if (selectedOption && !hasSelectedOptionField && !hasAnswerKey('selected_option')) addRow(t('선택 항목', 'Selected option'), selectedOption);
 } else {
  if (selectedOptions.length) addRow(t('선택 항목', 'Selected options'), selectedOptions.join(', '));
  else if (selectedOption && selectedOption !== otherText) addRow(t('선택 항목', 'Selected option'), selectedOption);
  if (otherText) addRow(t('직접 입력', 'Direct input'), otherText);
 }
 if (hasAnswers) {
  const fieldById = new Map();
  for (const [idx, field] of fields.entries()) fieldById.set(approvalFieldId(field, idx), field);
  const keys = [];
  for (const [idx, field] of fields.entries()) {
   const fid = approvalFieldId(field, idx);
   if (Object.prototype.hasOwnProperty.call(answers, fid) && !keys.includes(fid)) keys.push(fid);
  }
  for (const key of Object.keys(answers)) if (!keys.includes(key)) keys.push(key);
  for (const key of keys) {
   const field = fieldById.get(key) || null;
   if (!field && (key === 'selected_option' || key === 'selected_options' || key === 'other_text')) continue;
   const label = field ? approvalFieldLabel(field, fields.indexOf(field)) : approvalAnswerKeyLabel(key, fields);
   const value = formatApprovalAnswerValue(answers[key], field);
   addRow(label, value);
  }
 }
 if (!dl.children.length) return false;
 card.append(dl);
 const note = cleanText(ap.decision_note);
 if (note) {
  const choices = [selectedOption, otherText, ...selectedOptions, selectedOptions.join(', '), selectedOptions.join(' / ')]
   .map(cleanText)
   .filter(Boolean);
  let extra = note;
  const sep = ' \u2014 ';
  if (selectedOption && note === selectedOption) extra = '';
  else if (selectedOption && note.startsWith(selectedOption + sep)) extra = note.slice(selectedOption.length + sep.length).trim();
  if (extra && !choices.includes(extra)) card.append(el('div', 'kt-approval-resolution', '💬 ' + extra));
 }
 return true;
}

function approvalDecisionPayload(ap, card, selectedOption) {
 if (!ap || ap.id == null) return null;
 const draft = approvalFormDrafts.get(approvalFormDraftKey(ap));
 if (!draft || typeof draft !== 'object') return null;
 const mode = approvalFormMode(ap);
 if (mode === 'options') {
  if (ap.multi_select === true) {
   const payload = { selected_options: Array.isArray(draft.selected) ? draft.selected.map(text).filter(Boolean) : [] };
   if (draft.otherText && text(draft.otherText).trim()) payload.other_text = text(draft.otherText).trim();
   return payload.selected_options.length || payload.other_text ? payload : null;
  }
  if (!selectedOption && draft.selectedOption === '__other__' && text(draft.otherText).trim()) {
   return { other_text: text(draft.otherText).trim() };
  }
  return null;
 }
 if (mode === 'fields') {
  const answers = {};
  for (const [idx, field] of approvalFieldList(ap).entries()) {
   const fid = approvalFieldId(field, idx);
   const type = approvalFieldType(field);
   if (type === 'secret') continue;
   const existing = draft.fields && Object.prototype.hasOwnProperty.call(draft.fields, fid)
    ? draft.fields[fid]
    : approvalFieldDefaultValue(field, type);
   const otherOpen = Boolean(draft.fieldOtherOpen && draft.fieldOtherOpen[fid]);
   const otherText = draft.fieldOtherText && draft.fieldOtherText[fid] != null ? text(draft.fieldOtherText[fid]).trim() : '';
   if ((type === 'single_select' || type === 'multi_select') && otherOpen && otherText) {
    if (type === 'single_select') answers[fid] = otherText;
    else answers[fid] = [...(Array.isArray(existing) ? existing.map(text) : []), otherText];
   } else {
    answers[fid] = existing;
   }
  }
  return { answers };
 }
 return null;
}

// "입력하기" entry point. While the chat dialog is open the form is resolved in
// place (in-chat sheet); the dialog is never closed and the CEO inbox drawer is
// never opened. Only non-chat callers fall back to the workspace inbox card.
function focusApprovalFullCard(ap) {
 if (!ap || ap.id == null) return false;
 const md = typeof document !== 'undefined' ? document.getElementById('messengerDialog') : null;
 if (md && md.open) {
  openInChatApprovalForm(ap);
  return true;
 }
 if (typeof focusWorkspaceApprovalCard === 'function') {
  try {
   focusWorkspaceApprovalCard(ap);
   return true;
  } catch {}
 }
 if (typeof openObjectThread === 'function') {
  void openObjectThread('approval', ap.id);
  return true;
 }
 return false;
}

// ---------------------------------------------------------------------------
// In-chat approval form sheet (#ktmApprovalFormSheet inside #messengerDialog).
// Purpose: let the CEO answer an approval that needs input ("입력하기") without
// leaving the chat room. The sheet overlays only the chat pane; the dialog stays
// open and #ceoInboxDrawer is never involved.
// Flow: focusApprovalFullCard -> openInChatApprovalForm -> renderApprovalCard
// (surface 'sheet') -> submit -> refresh() -> renderKtmApprovalBanner ->
// syncInChatApprovalForm closes the sheet once the approval is no longer pending.
// Caution: SSE refreshes must never wipe what the CEO is typing; re-renders are
// deferred while an input inside the sheet has focus and flushed on focusout.
// ---------------------------------------------------------------------------

function isInChatApprovalFormOpen() {
 const sheet = typeof document !== 'undefined' ? document.getElementById('ktmApprovalFormSheet') : null;
 return Boolean(sheet && !sheet.hidden);
}

function inChatApprovalLookup(id) {
 const key = text(id);
 const list = typeof displayed !== 'undefined' && displayed && Array.isArray(displayed.approvals) ? displayed.approvals : [];
 return list.find(item => item && text(item.id) === key) || null;
}

function inChatApprovalSig(ap) {
 try { return JSON.stringify(ap); } catch { return text(ap && ap.id) + ':' + text(ap && ap.status); }
}

// Renders the full interactive card into the sheet body, carrying drafts over
// from the previous render. The surface is restored afterwards so inline chat
// cards keep their own 'chat' prefix.
function renderInChatApprovalFormBody(ap) {
 const body = document.getElementById('ktmApprovalFormSheetBody');
 if (!body || !ap) return null;
 captureApprovalFormDrafts(body);
 const prevSurface = approvalRenderSurface;
 setApprovalRenderSurface('sheet');
 let card = null;
 try {
  card = typeof renderApprovalCard === 'function' ? renderApprovalCard(ap, 'sheet') : null;
 } finally {
  approvalRenderSurface = prevSurface;
 }
 body.replaceChildren();
 if (card) body.append(card);
 restoreApprovalFormDrafts(body);
 bindApprovalFormDeferredFlush(body);
 const title = document.getElementById('ktmApprovalFormSheetTitle');
 if (title) {
  const label = text(ap.title || ap.summary || '').trim();
  title.textContent = t('승인 입력', 'Approval input') + ' #' + text(ap.id) + (label ? ' · ' + clipText(label, 40) : '');
 }
 inChatApprovalFormSig = inChatApprovalSig(ap);
 inChatApprovalFormDeferred = false;
 return card;
}

function focusInChatApprovalFormStart(card) {
 const closeBtn = document.getElementById('ktmApprovalFormSheetClose');
 const candidates = card ? [...card.querySelectorAll('input:not([type="hidden"]), textarea')] : [];
 const first = candidates.find(node => !node.disabled && !node.closest('[hidden]'));
 const target = first || card || closeBtn;
 if (!target || typeof target.focus !== 'function') return;
 if (target === card && !card.hasAttribute('tabindex')) card.tabIndex = -1;
 try { target.focus({ preventScroll: true }); } catch { target.focus(); }
}

function openInChatApprovalForm(ap) {
 if (!ap || ap.id == null || typeof document === 'undefined') return false;
 const sheet = document.getElementById('ktmApprovalFormSheet');
 const body = document.getElementById('ktmApprovalFormSheetBody');
 if (!sheet || !body) return false;
 const live = inChatApprovalLookup(ap.id) || ap;
 if (sheet.hidden) inChatApprovalFormReturnFocus = document.activeElement || null;
 if (typeof closeApprovalsPopover === 'function') closeApprovalsPopover(false);
 if (inChatApprovalFormId && inChatApprovalFormId !== text(live.id)) captureApprovalFormDrafts(body);
 inChatApprovalFormId = text(live.id);
 const closeBtn = document.getElementById('ktmApprovalFormSheetClose');
 if (closeBtn) closeBtn.setAttribute('aria-label', t('승인 입력 닫기', 'Close approval input'));
 sheet.setAttribute('aria-label', t('승인 입력', 'Approval input'));
 sheet.hidden = false;
 const card = renderInChatApprovalFormBody(live);
 body.scrollTop = 0;
 focusInChatApprovalFormStart(card);
 return true;
}

function closeInChatApprovalForm(restoreFocus = false) {
 if (typeof document === 'undefined') return;
 const sheet = document.getElementById('ktmApprovalFormSheet');
 const body = document.getElementById('ktmApprovalFormSheetBody');
 const wasOpen = Boolean(sheet && !sheet.hidden);
 if (body) {
  // Keep a half-typed draft only while the approval is still answerable.
  const live = inChatApprovalFormId ? inChatApprovalLookup(inChatApprovalFormId) : null;
  if (live && text(live.status) === 'pending') captureApprovalFormDrafts(body);
  body.replaceChildren();
 }
 if (sheet) sheet.hidden = true;
 inChatApprovalFormId = '';
 inChatApprovalFormSig = '';
 inChatApprovalFormDeferred = false;
 const returnTo = inChatApprovalFormReturnFocus;
 inChatApprovalFormReturnFocus = null;
 if (!restoreFocus || !wasOpen) return;
 const md = document.getElementById('messengerDialog');
 if (md && !md.open) return;
 const fallback = document.getElementById('ktmInput');
 const target = returnTo && returnTo.isConnected && !returnTo.disabled && !returnTo.closest('[hidden]') ? returnTo : fallback;
 if (target && typeof target.focus === 'function') {
  try { target.focus({ preventScroll: true }); } catch { target.focus(); }
 }
}

// Called after a decision/cancel for `apId` finished (success or 409): close the
// sheet if it shows that approval and drop the draft for good.
function finishInChatApprovalForm(apId) {
 if (!inChatApprovalFormId || inChatApprovalFormId !== text(apId)) return;
 closeInChatApprovalForm(true);
 clearApprovalFormDraft(apId);
}

// Keeps the open sheet in sync with approval refreshes (SSE / refresh()).
function syncInChatApprovalForm() {
 if (!isInChatApprovalFormOpen() || !inChatApprovalFormId) return;
 const md = document.getElementById('messengerDialog');
 if (md && !md.open) { closeInChatApprovalForm(false); return; }
 const sheet = document.getElementById('ktmApprovalFormSheet');
 const body = document.getElementById('ktmApprovalFormSheetBody');
 const ap = inChatApprovalLookup(inChatApprovalFormId);
 if (!ap) return;
 if (text(ap.status) !== 'pending') {
  const hadFocus = Boolean(sheet && sheet.contains(document.activeElement));
  closeInChatApprovalForm(hadFocus);
  return;
 }
 if (isApprovalFormFocused(body)) {
  inChatApprovalFormDeferred = true;
  return;
 }
 inChatApprovalFormDeferred = false;
 if (inChatApprovalSig(ap) === inChatApprovalFormSig) return;
 renderInChatApprovalFormBody(ap);
}

(function wireInChatApprovalFormSheet() {
 if (typeof document === 'undefined') return;
 const closeBtn = document.getElementById('ktmApprovalFormSheetClose');
 const scrim = document.getElementById('ktmApprovalFormSheetScrim');
 const md = document.getElementById('messengerDialog');
 const closeOnly = event => {
  event.preventDefault();
  event.stopPropagation();
  closeInChatApprovalForm(true);
 };
 if (closeBtn) closeBtn.addEventListener('click', closeOnly);
 if (scrim) scrim.addEventListener('click', closeOnly);
 if (md) {
  md.addEventListener('close', () => closeInChatApprovalForm(false));
  // Fallback for Escape paths that reach the native dialog cancel (for example
  // when an input swallowed the keydown): close only the sheet.
  md.addEventListener('cancel', event => {
   if (!isInChatApprovalFormOpen()) return;
   event.preventDefault();
   event.stopImmediatePropagation();
   closeInChatApprovalForm(true);
  });
 }
})();
