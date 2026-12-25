function renderHubBotDefaultGuidelines() {
 const card = $('hubbotDefaultGuidelinesDetails');
 const cfg = hubBotConfigCache && typeof hubBotConfigCache === 'object' ? hubBotConfigCache : {};
 const guidelines = hubBotDefaultGuidelines(cfg);
 const show = guidelines.length > 0;
 if (card) {
  card.classList.toggle('hidden', !show);
  card.hidden = !show;
 }
 const count = $('hubbotDefaultGuidelinesCount');
 if (count) count.textContent = t(guidelines.length + '개', guidelines.length + (guidelines.length === 1 ? ' rule' : ' rules'));
 const host = $('hubbotDefaultGuidelinesList');
 if (host) {
  host.replaceChildren();
  for (const item of guidelines) {
   const li = el('li', 'hubbot-guidelines-item');
   li.setAttribute('role', 'listitem');
   li.append(el('strong', 'hubbot-guidelines-name', item.title));
   if (item.rule) li.append(el('span', 'hubbot-guidelines-rule', item.rule));
   if (item.category) li.append(el('span', 'hubbot-guidelines-tag', item.category));
   host.append(li);
  }
 }
 const seedBtn = $('hubbotSeedDefaultGuidelinesBtn');
 if (seedBtn) {
  const seedable = show && hubBotDefaultGuidelinesSeedAvailable;
  seedBtn.classList.toggle('hidden', !seedable);
  seedBtn.hidden = !seedable;
 }
}
async function seedHubBotDefaultGuidelines() {
 const btn = $('hubbotSeedDefaultGuidelinesBtn');
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 status('hubbotSeedDefaultGuidelinesStatus', '', 'success');
 try {
  const res = await api('/api/hubbot/memories/seed-defaults', { method: 'POST', body: JSON.stringify({}) });
  const payload = hubBotPlainObject(res) || {};
  const memories = hubBotMemoryList(payload);
  if (memories.length) hubBotMemoriesCache = memories;
  hubBotMemoriesAvailable = true;
  const created = hubBotCount(payload.created_count) || (Array.isArray(payload.created) ? payload.created.length : 0);
  renderHubBotDefaultGuidelines();
  if (memories.length) renderHubBotMemories(); else await loadHubBotMemories(true);
  renderHubBotNeedsYouBar();
  status('hubbotSeedDefaultGuidelinesStatus', created > 0
   ? t('공용 기본 지침 ' + created + '건을 공유 규칙으로 추가했습니다.', 'Added ' + created + ' built-in guideline' + (created === 1 ? '' : 's') + ' as shared rules.')
   : t('모든 공용 기본 지침이 이미 등록되어 있습니다.', 'All built-in guidelines are already registered.'), 'success');
 } catch (error) {
  if (isHubBotEndpointMissing(error)) {
   hubBotDefaultGuidelinesSeedAvailable = false;
   if (btn) { btn.disabled = true; btn.classList.add('hidden'); btn.hidden = true; }
   status('hubbotSeedDefaultGuidelinesStatus', '', 'success');
  } else {
   status('hubbotSeedDefaultGuidelinesStatus', error && error.message ? error.message : t('기본 지침을 불러오지 못했습니다.', 'Could not load the default guidelines.'), 'error');
  }
 } finally {
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
 }
}
// Shared list <-> form switcher for the three ops tabs. Each tab keeps its
// list view mounted and only toggles `hidden` so state and scroll survive.
function hubBotSetSubview(listId, formId, showForm) {
 const list = $(listId), form = $(formId);
 if (list) list.hidden = showForm === true;
 if (form) form.hidden = showForm !== true;
}
function hubBotSetSubviewTitle(id, textValue) {
 const node = $(id);
 if (node) node.textContent = textValue;
}
function hubBotSetButtonLabel(id, labelText) {
 const btn = $(id);
 if (!btn) return;
 const lbl = btn.querySelector('.kub-lbl');
 if (lbl) lbl.textContent = labelText;
 else btn.textContent = labelText;
}

let hubBotMemoryEditingId = '';
let hubBotRoutineEditingId = '';
let hubBotRoutineEditingTimezone = '';

// A rule may carry a scope outside the three presets (for example an older
// version's custom scope). Re-adding it as a temporary option keeps the PATCH
// lossless instead of silently downgrading the rule to `global`.
function hubBotApplyMemoryScope(scope) {
 const sel = $('hubbotMemScope');
 if (!sel) return;
 const wanted = text(scope).trim();
 for (const opt of Array.from(sel.options)) {
  if (HUBBOT_MEMORY_SCOPES.indexOf(opt.value) < 0) opt.remove();
 }
 if (wanted && !HUBBOT_MEMORY_SCOPES.includes(wanted)) {
  const opt = document.createElement('option');
  opt.value = wanted;
  opt.textContent = wanted;
  opt.dataset.tempScope = '1';
  sel.append(opt);
 }
 sel.value = wanted && Array.from(sel.options).some(o => o.value === wanted) ? wanted : 'global';
}
function openHubBotMemForm(mem) {
 const m = mem && typeof mem === 'object' ? mem : null;
 hubBotMemoryEditingId = m && m.id ? text(m.id).trim() : '';
 const titleEl = $('hubbotMemTitle'), ruleEl = $('hubbotMemRule');
 if (titleEl) titleEl.value = m ? text(m.title) : '';
 if (ruleEl) ruleEl.value = m ? text(m.rule) : '';
 hubBotApplyMemoryScope(m ? m.scope : 'global');
 hubBotSetSubviewTitle('hubbotMemFormTitle', hubBotMemoryEditingId ? t('공유 규칙 수정', 'Edit shared rule') : t('새 공유 규칙', 'New shared rule'));
 hubBotSetButtonLabel('hubbotMemAddBtn', hubBotMemoryEditingId ? t('규칙 저장', 'Save rule') : t('규칙 추가', 'Add rule'));
 status('hubbotMemStatus', '', 'success');
 status('hubbotMemListStatus', '', 'success');
 hubBotSetSubview('hubbotMemListView', 'hubbotMemFormView', true);
 const dlg = $('hubbotSettingsDialog');
 if (dlg) dlg.scrollTop = 0;
 if (titleEl && typeof titleEl.focus === 'function') titleEl.focus({ preventScroll: true });
}
function closeHubBotMemForm() {
 hubBotMemoryEditingId = '';
 const titleEl = $('hubbotMemTitle'), ruleEl = $('hubbotMemRule');
 if (titleEl) titleEl.value = '';
 if (ruleEl) ruleEl.value = '';
 hubBotApplyMemoryScope('global');
 hubBotSetSubviewTitle('hubbotMemFormTitle', t('새 공유 규칙', 'New shared rule'));
 hubBotSetButtonLabel('hubbotMemAddBtn', t('규칙 추가', 'Add rule'));
 hubBotSetSubview('hubbotMemListView', 'hubbotMemFormView', false);
}
function openHubBotMissionForm() {
 const goalEl = $('hubbotMissionGoal');
 if (goalEl) goalEl.value = '';
 status('hubbotMissionStatus', '', 'success');
 hubBotSetSubviewTitle('hubbotMissionFormTitle', t('새 미션 계획', 'New mission plan'));
 hubBotSetSubview('hubbotMissionListView', 'hubbotMissionFormView', true);
 const dlg = $('hubbotSettingsDialog');
 if (dlg) dlg.scrollTop = 0;
 if (goalEl && typeof goalEl.focus === 'function') goalEl.focus({ preventScroll: true });
}
function closeHubBotMissionForm() {
 const goalEl = $('hubbotMissionGoal');
 if (goalEl) goalEl.value = '';
 hubBotSetSubview('hubbotMissionListView', 'hubbotMissionFormView', false);
}
function resetHubBotOpsSubViews() {
 if (typeof closeHubBotMemForm === 'function') closeHubBotMemForm();
 if (typeof closeHubBotMissionForm === 'function') closeHubBotMissionForm();
 if (typeof closeHubBotRoutineForm === 'function') closeHubBotRoutineForm();
}
function renderHubBotMemories() {
 const host = $('hubbotMemList');
 if (!host) return;
 host.replaceChildren();
 if (!hubBotMemoriesAvailable) {
  host.append(el('p', 'hubbot-ops-empty', t('이 허브는 공유 규칙을 지원하지 않습니다. 연결된 허브를 업데이트하면 사용할 수 있습니다.', 'This hub does not support shared rules. Update the connected hub to use them.')));
  return;
 }
 if (!hubBotMemoriesCache.length) {
  const defaults = hubBotDefaultGuidelines(hubBotConfigCache);
  if (defaults.length) {
   host.append(el('p', 'hubbot-ops-empty', t('공용 기본 운영 지침 ' + defaults.length + '개가 이미 자동 적용 중입니다. 개별 규칙을 직접 켜고 끄거나 수정하려면 \'기본 지침 불러오기\'를 눌러 주세요.', defaults.length + ' built-in operating guidelines are already active. Press "Load Default Guidelines" to manage them individually.')));
   return;
  }
  host.append(el('p', 'hubbot-ops-empty', t('아직 공유 규칙이 없습니다. 오른쪽 위 + 새 규칙으로 첫 규칙을 추가해 보세요.', 'No shared rules yet. Use + New rule above to add the first one.')));
  return;
 }
 for (const mem of hubBotMemoriesCache) {
  const item = el('div', 'hubbot-ops-item' + (mem.active ? '' : ' is-inactive'));
  item.setAttribute('role', 'listitem');
  const head = el('div', 'hubbot-ops-head');
  head.append(el('span', 'hubbot-ops-name', mem.title || clipText(mem.rule, 40) || mem.id));
  const badges = el('div', 'hubbot-ops-badges');
  badges.append(el('span', 'hubbot-ops-badge', hubBotMemoryScopeLabel(mem.scope)));
  head.append(badges);
  item.append(head);
  if (mem.rule) item.append(el('p', 'hubbot-ops-rule', mem.rule));
  const acts = el('div', 'hubbot-ops-acts');
  const edit = el('button', 'hubbot-ops-edit');
  edit.type = 'button';
  edit.setAttribute('aria-label', t((mem.title || '규칙') + ' 수정', 'Edit ' + (mem.title || 'rule')));
  edit.append(createKubaiIcon('edit', { size: 'sm' }), el('span', 'kub-lbl', t('수정', 'Edit')));
  edit.addEventListener('click', () => openHubBotMemForm(mem));
  acts.append(edit);
  const toggle = el('button', 'hubbot-ops-badge ' + (mem.active ? 'is-active' : 'is-muted'), mem.active ? t('사용 중', 'Active') : t('꺼짐', 'Off'));
  toggle.type = 'button';
  toggle.setAttribute('aria-pressed', String(mem.active));
  toggle.setAttribute('aria-label', t('이 규칙 사용 여부 바꾸기', 'Toggle this rule'));
  toggle.addEventListener('click', () => { void toggleHubBotMemory(mem, toggle, item); });
  acts.append(toggle);
  const del = el('button', 'danger');
  del.type = 'button';
  del.setAttribute('aria-label', t('이 규칙 삭제', 'Delete this rule'));
  del.append(createKubaiIcon('trash', { size: 'sm' }), el('span', 'kub-lbl', t('삭제', 'Delete')));
  del.addEventListener('click', () => { void deleteHubBotMemory(mem); });
  acts.append(del);
  item.append(acts);
  host.append(item);
 }
}
async function loadHubBotSkills(force = false) {
 if (!hubBotSnapshot()) return;
 if (hubBotSkillsLoading) return;
 if (!force && hubBotSkillsCache.length) { renderHubBotSkills(); return; }
 hubBotSkillsLoading = true;
 try {
  const res = await hubBotOptionalGet('/api/hubbot/skills');
  hubBotSkillsAvailable = res != null;
  if (res != null) {
   hubBotSkillsCache = hubBotSkillList(res);
   hubBotEnabledSkillsCache = hubBotEnabledSkillIds(res, hubBotSkillsCache.filter(s => s.enabled).map(s => s.id));
  }
 } catch {} finally {
  hubBotSkillsLoading = false;
 }
 renderHubBotSkills();
}
function renderHubBotSkills() {
 const section = $('hubbotSkillsSection');
 const host = $('hubbotSkillsList');
 const count = $('hubbotSkillsCount');
 if (!section || !host) return;
 if (!hubBotSkillsAvailable) {
  section.hidden = true;
  return;
 }
 section.hidden = false;
 host.replaceChildren();
 const enabled = new Set(hubBotEnabledSkillsCache);
 if (count) count.textContent = enabled.size + '/' + hubBotSkillsCache.length;
 if (!hubBotSkillsCache.length) {
  host.append(el('p', 'hubbot-ops-empty', t('이 허브는 기본 탑재 스킬 정보를 제공하지 않습니다.', 'This hub does not expose built-in skill settings.')));
  return;
 }
 for (const skill of hubBotSkillsCache) {
  const row = el('label', 'hubbot-toggle-row');
  const body = el('span');
  const head = el('span', 'hubbot-ops-badges');
  head.append(el('strong', 'hubbot-card-title', skill.name), el('span', 'hubbot-ops-badge', hubBotSkillLicensePill(skill.license)));
  body.append(head);
  if (skill.summary) body.append(el('br'), el('span', 'hubbot-key-hint', skill.summary));
  const input = document.createElement('input');
  input.type = 'checkbox';
  input.checked = enabled.has(skill.id);
  input.dataset.skillId = skill.id;
  input.setAttribute('aria-label', skill.name);
  input.addEventListener('change', () => { void toggleHubBotSkill(skill, input); });
  row.append(body, input);
  host.append(row);
 }
}
async function toggleHubBotSkill(skill, input) {
 if (!skill || !skill.id) return;
 if (hubBotSkillsSaving) {
  if (input) input.checked = !input.checked;
  return;
 }
 const previous = hubBotEnabledSkillsCache.slice();
 const next = new Set(previous);
 if (input && input.checked) next.add(skill.id);
 else next.delete(skill.id);
 hubBotSkillsSaving = true;
 if (input) input.disabled = true;
 status('hubbotSkillsStatus', '', 'success');
 try {
  const res = await api('/api/hubbot/skills', { method: 'PUT', body: JSON.stringify({ enabled_skills: Array.from(next) }) });
  const list = hubBotSkillList(res);
  if (list.length) hubBotSkillsCache = list;
  hubBotEnabledSkillsCache = hubBotEnabledSkillIds(res, Array.from(next));
  hubBotSkillsCache = hubBotSkillsCache.map(s => ({ ...s, enabled: hubBotEnabledSkillsCache.indexOf(s.id) >= 0 }));
  status('hubbotSkillsStatus', t('스킬 설정을 저장했습니다.', 'Skill settings saved.'), 'success');
 } catch (error) {
  hubBotEnabledSkillsCache = previous;
  if (isHubBotEndpointMissing(error)) {
   hubBotSkillsAvailable = false;
  } else {
   status('hubbotSkillsStatus', error && error.message ? error.message : t('스킬 설정을 저장하지 못했습니다.', 'Could not save skill settings.'), 'error');
  }
 } finally {
  hubBotSkillsSaving = false;
  if (input) input.disabled = false;
  renderHubBotSkills();
 }
}
async function loadHubBotDreamHistory(force = false) {
 if (!hubBotSnapshot()) return;
 try {
  const res = await hubBotOptionalGet('/api/hubbot/dream/history');
  hubBotDreamAvailable = res != null;
  if (res != null) {
   const src = hubBotPlainObject(res) || {};
   const runs = Array.isArray(res) ? res : (Array.isArray(src.runs) ? src.runs : (Array.isArray(src.dreams) ? src.dreams : []));
   const latest = runs.length ? hubBotPlainObject(runs[0]) : null;
   if (latest) {
    hubBotDreamLastRun = latest;
    hubBotDreamSummaryCache = text(latest.summary).trim() || hubBotDreamSummaryText(latest);
   }
  }
 } catch {
  hubBotDreamAvailable = false;
 }
 renderHubBotDreamBar();
}
function hubBotDreamTimestampText(value) {
 const ms = Number(value);
 if (!Number.isFinite(ms) || ms <= 0) return '';
 try { return new Date(ms).toLocaleString(); } catch { return ''; }
}
function renderHubBotDreamBar() {
 const bar = $('hubbotDreamBar');
 if (!bar) return;
 if (!hubBotDreamAvailable) {
  bar.hidden = true;
  return;
 }
 bar.hidden = false;
 const state = $('hubbotDreamState');
 const summaryEl = $('hubbotDreamSummary');
 const hb = hubBotSnapshot() || {};
 const lastAt = hubBotCount(hb.last_dream_at) || hubBotCount(hubBotDreamLastRun && hubBotDreamLastRun.created_at);
 const summary = hubBotDreamSummaryCache || (hubBotDreamLastRun ? hubBotDreamSummaryText(hubBotDreamLastRun) : '');
 const when = hubBotDreamTimestampText(lastAt);
 if (state) {
  if (hubBotDreamRunning) state.textContent = t('실행 중…', 'Running…');
  else state.textContent = lastAt ? hubBotDreamTimestampText(lastAt) : t('대기', 'Idle');
 }
 if (summaryEl) {
  if (hubBotDreamRunning) summaryEl.textContent = t('기억을 통합하는 중입니다…', 'Consolidating memories…');
  else if (summary) summaryEl.textContent = summary + (when ? ' · ' + when : '');
  else if (when) summaryEl.textContent = t('최근 기억 통합: ', 'Last dream run: ') + when;
  else summaryEl.textContent = t('아직 실행 기록이 없습니다. 지금 기억 통합을 실행하면 중복 규칙과 모순이 정리됩니다.', 'No runs yet. Run dream consolidation to merge duplicates and surface contradictions.');
 }
}
async function runHubBotDream(dryRun) {
 if (hubBotDreamRunning) return;
 const runBtn = $('hubbotRunDreamBtn');
 const dryBtn = $('hubbotDryRunDreamBtn');
 hubBotDreamRunning = true;
 for (const btn of [runBtn, dryBtn]) {
  if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 }
 renderHubBotDreamBar();
 try {
  let res = null;
  try {
   res = await api('/api/hubbot/dream', { method: 'POST', body: JSON.stringify({ dry_run: dryRun === true }) });
  } catch (error) {
   if (!isHubBotEndpointMissing(error)) throw error;
  }
  if (!res) {
   hubBotDreamAvailable = false;
   renderHubBotDreamBar();
   showToast(t('이 허브는 기억 통합을 지원하지 않습니다.', 'This hub does not support dream consolidation.'), 'warn');
   return;
  }
  const dream = hubBotPlainObject(res.dream) || hubBotPlainObject(res.data && res.data.dream) || res;
  hubBotDreamLastRun = hubBotPlainObject(dream);
  hubBotDreamSummaryCache = text(dream.summary).trim() || hubBotDreamSummaryText(dream);
  renderHubBotDreamBar();
  showToast(dryRun === true ? t('미리보기를 마쳤습니다.', 'Preview complete.') : t('기억 통합을 마쳤습니다.', 'Dream cycle complete.'), 'success');
  if (dryRun !== true) {
   await refresh();
   hubBotMemoriesCache = [];
   hubBotEvolutionsCache = [];
   await loadHubBotMemories(true);
   await loadHubBotEvolutions(true);
  }
 } catch (error) {
  showToast(error && error.message ? error.message : t('기억 통합에 실패했습니다.', 'Dream cycle failed.'), 'error');
 } finally {
  hubBotDreamRunning = false;
  for (const btn of [runBtn, dryBtn]) {
   if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
  }
  renderHubBotDreamBar();
 }
}
async function loadHubBotEvolutions(force = false) {
 if (!hubBotSnapshot()) return;
 if (hubBotEvolutionsLoading) return;
 if (!force && hubBotEvolutionsCache.length) { renderHubBotEvolutions(); return; }
 hubBotEvolutionsLoading = true;
 try {
  const res = await hubBotOptionalGet('/api/hubbot/evolutions');
  hubBotEvolutionsAvailable = res != null;
  if (res != null) hubBotEvolutionsCache = hubBotEvolutionList(res);
 } catch {} finally {
  hubBotEvolutionsLoading = false;
 }
 renderHubBotEvolutions();
}
function hubBotEvolutionActionButton(evo, decision, label, primary) {
 const btn = el('button', primary ? 'primary' : '', label);
 btn.type = 'button';
 btn.setAttribute('aria-label', label + ' · ' + (evo.component || evo.id));
 btn.addEventListener('click', () => { void decideHubBotEvolution(evo, decision, btn); });
 return btn;
}
function renderHubBotEvolutions() {
 const section = $('hubbotEvolutionsSection');
 const host = $('hubbotEvolutionsList');
 const count = $('hubbotEvolutionsCount');
 if (!section || !host) return;
 if (!hubBotEvolutionsAvailable) {
  section.hidden = true;
  return;
 }
 section.hidden = false;
 host.replaceChildren();
 if (count) count.textContent = String(hubBotEvolutionsCache.length);
 if (!hubBotEvolutionsCache.length) {
  host.append(el('p', 'hubbot-ops-empty', t('아직 자기진화 제안이 없습니다.', 'No self-evolution proposals yet.')));
  return;
 }
 for (const evo of hubBotEvolutionsCache) {
  const item = el('div', 'hubbot-ops-item' + (evo.status === 'pruned' ? ' is-inactive' : ''));
  item.setAttribute('role', 'listitem');
  const head = el('div', 'hubbot-ops-head');
  head.append(el('span', 'hubbot-ops-name', evo.component || evo.id));
  const badges = el('div', 'hubbot-ops-badges');
  const tone = evo.status === 'accepted' ? 'st-done' : (evo.status === 'rejected' ? 'st-cancelled' : 'st-draft');
  badges.append(el('span', 'hubbot-ops-badge ' + tone, hubBotEvolutionStatusLabel(evo.status)));
  if (evo.hypothesis_hash) badges.append(el('span', 'hubbot-ops-badge is-muted', clipText(evo.hypothesis_hash, 12)));
  head.append(badges);
  item.append(head);
  if (evo.hypothesis) item.append(el('p', 'hubbot-ops-rule', evo.hypothesis));
  if (evo.diff_summary) item.append(el('p', 'hubbot-ops-rule', evo.diff_summary));
  if (evo.critic_note) item.append(el('p', 'hubbot-card-note', evo.critic_note));
  const acts = el('div', 'hubbot-ops-acts');
  if (evo.status === 'proposed') {
   acts.append(
    hubBotEvolutionActionButton(evo, 'accept', t('승인', 'Approve'), true),
    hubBotEvolutionActionButton(evo, 'reject', t('거절', 'Reject'), false),
   );
  } else if (evo.status === 'accepted') {
   acts.append(hubBotEvolutionActionButton(evo, 'prune', t('정리', 'Prune'), false));
  }
  if (acts.childNodes.length) item.append(acts);
  host.append(item);
 }
}
async function decideHubBotEvolution(evo, decision, btn) {
 if (!evo || !evo.id || hubBotEvolutionDeciding) return;
 if (['accept', 'reject', 'prune'].indexOf(decision) < 0) return;
 hubBotEvolutionDeciding = true;
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 status('hubbotEvolutionsStatus', '', 'success');
 try {
  let res = null;
  try {
   res = await api('/api/hubbot/evolutions/' + encodeURIComponent(evo.id) + '/decide', { method: 'POST', body: JSON.stringify({ decision }) });
  } catch (error) {
   if (!isHubBotEndpointMissing(error)) throw error;
  }
  if (!res) {
   hubBotEvolutionsAvailable = false;
   renderHubBotEvolutions();
   return;
  }
  status('hubbotEvolutionsStatus', t('제안 상태를 바꿨습니다.', 'Evolution updated.'), 'success');
  hubBotEvolutionsCache = [];
  hubBotMemoriesCache = [];
  await loadHubBotEvolutions(true);
  await loadHubBotMemories(true);
 } catch (error) {
  if (isHubBotEndpointMissing(error)) {
   hubBotEvolutionsAvailable = false;
   renderHubBotEvolutions();
  } else {
   status('hubbotEvolutionsStatus', error && error.message ? error.message : t('제안을 바꾸지 못했습니다.', 'Could not update evolution.'), 'error');
  }
 } finally {
  hubBotEvolutionDeciding = false;
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
 }
}
async function loadHubBotMissions(force = false) {
 if (!hubBotSnapshot()) return;
 if (hubBotMissionsLoading) return;
 if (!force && hubBotMissionsCache.length) return;
 hubBotMissionsLoading = true;
 try {
  const res = await hubBotOptionalGet('/api/hubbot/missions');
  hubBotMissionsAvailable = res != null;
  if (res != null) hubBotMissionsCache = hubBotMissionList(res);
 } catch {} finally {
  hubBotMissionsLoading = false;
 }
 renderHubBotMissions();
 renderHubBotNeedsYouBar();
}
async function planHubBotMission() {
 const goalEl = $('hubbotMissionGoal');
 const goal = goalEl ? goalEl.value.trim() : '';
 if (!goal) {
  status('hubbotMissionStatus', t('목표를 입력해 주세요.', 'Enter a goal.'), 'error');
  return;
 }
 const btn = $('hubbotMissionPlanBtn');
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 status('hubbotMissionStatus', t('계획을 만드는 중…', 'Planning…'), 'success');
 try {
  await api('/api/hubbot/missions', { method: 'POST', body: JSON.stringify({ goal, auto_plan: true }) });
  if (goalEl) goalEl.value = '';
  hubBotMissionsCache = [];
  await loadHubBotMissions(true);
  closeHubBotMissionForm();
  status('hubbotMissionStatus', '', 'success');
  status('hubbotMissionListStatus', t('미션 계획을 만들었습니다.', 'Mission plan created.'), 'success');
 } catch (error) {
  if (isHubBotEndpointMissing(error)) {
   hubBotMissionsAvailable = false;
   renderHubBotMissions();
   status('hubbotMissionStatus', t('이 허브는 미션을 지원하지 않습니다.', 'This hub does not support missions.'), 'error');
  } else {
   status('hubbotMissionStatus', error && error.message ? error.message : t('미션 계획을 만들지 못했습니다.', 'Could not create the mission plan.'), 'error');
  }
 } finally {
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
 }
}
async function runHubBotMissionAction(mem, action) {
 if (!mem || !mem.id) return;
 const path = '/api/hubbot/missions/' + encodeURIComponent(mem.id) + '/' + action;
 try {
  await api(path, { method: 'POST', body: '{}' });
  hubBotMissionsCache = [];
  await loadHubBotMissions(true);
  status('hubbotMissionListStatus', action === 'launch' ? t('미션을 실행했습니다.', 'Mission launched.') : t('미션을 취소했습니다.', 'Mission cancelled.'), 'success');
 } catch (error) {
  status('hubbotMissionListStatus', error && error.message ? error.message : t('미션을 바꾸지 못했습니다.', 'Could not update the mission.'), 'error');
 }
}
function renderHubBotMissions() {
 const host = $('hubbotMissionList');
 if (!host) return;
 host.replaceChildren();
 if (!hubBotMissionsAvailable) {
  host.append(el('p', 'hubbot-ops-empty', t('이 허브는 미션을 지원하지 않습니다. 연결된 허브를 업데이트하면 사용할 수 있습니다.', 'This hub does not support missions. Update the connected hub to use them.')));
  return;
 }
 if (!hubBotMissionsCache.length) {
  host.append(el('p', 'hubbot-ops-empty', t('아직 미션이 없습니다. 목표를 입력해 첫 미션을 계획해 보세요.', 'No missions yet. Enter a goal to plan the first mission.')));
  return;
 }
 for (const mission of hubBotMissionsCache) {
  const item = el('div', 'hubbot-ops-item');
  item.setAttribute('role', 'listitem');
  const head = el('div', 'hubbot-ops-head');
  head.append(el('span', 'hubbot-ops-name', mission.goal || mission.id));
  const badges = el('div', 'hubbot-ops-badges');
  badges.append(el('span', 'hubbot-ops-badge st-' + mission.status, hubBotMissionStatusLabel(mission.status)));
  if (mission.total_count || mission.steps.length) {
   badges.append(el('span', 'hubbot-ops-badge', t('진행 ' + mission.done_count + '/' + (mission.total_count || mission.steps.length), mission.done_count + '/' + (mission.total_count || mission.steps.length) + ' done')));
  }
  head.append(badges);
  item.append(head);
  if (mission.steps.length) {
   const list = el('ul', 'hubbot-ops-steps');
   for (const step of mission.steps) {
    const li = el('li', 'hubbot-ops-step');
    li.append(el('span', 'hubbot-ops-step-title', step.title || step.id));
    if (step.bot_id) li.append(el('span', 'hubbot-ops-step-bot', step.bot_id));
    if (step.status) li.append(el('span', 'hubbot-ops-badge is-muted', hubBotMissionStatusLabel(step.status)));
    list.append(li);
   }
   item.append(list);
  }
  const acts = el('div', 'hubbot-ops-acts');
  if (mission.status === 'draft') {
   const launch = el('button', 'primary');
   launch.type = 'button';
   launch.append(createKubaiIcon('play', { size: 'sm' }), el('span', 'kub-lbl', t('실행', 'Launch')));
   launch.addEventListener('click', () => { launch.disabled = true; void runHubBotMissionAction(mission, 'launch'); });
   acts.append(launch);
  }
  if (mission.status === 'draft' || mission.status === 'running') {
   const cancel = el('button', 'danger');
   cancel.type = 'button';
   cancel.append(createKubaiIcon('stop', { size: 'sm' }), el('span', 'kub-lbl', t('취소', 'Cancel')));
   cancel.addEventListener('click', () => { cancel.disabled = true; void runHubBotMissionAction(mission, 'cancel'); });
   acts.append(cancel);
  }
  if (acts.childNodes.length) item.append(acts);
  host.append(item);
 }
}
// --- HubBot routines: scheduled self-check routines (start) ---
const HUBBOT_ROUTINE_KINDS = ['interval', 'daily', 'weekly'];
const HUBBOT_ROUTINE_NOTIFY_POLICIES = ['changes_only', 'always', 'on_blocker', 'briefing'];
const HUBBOT_ROUTINE_DAY_KO = ['일', '월', '화', '수', '목', '금', '토'];
const HUBBOT_ROUTINE_DAY_EN = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const HUBBOT_ROUTINE_DEFAULT_INTERVAL = 120;
let hubBotRoutinesCache = [];
let hubBotRoutinesAvailable = true;
let hubBotRoutinesLoading = false;
function hubBotRoutineTimeValue(value) {
 const raw = text(value).trim();
 return /^([01]\d|2[0-3]):[0-5]\d$/.test(raw) ? raw : '09:00';
}
function hubBotClampRoutineInterval(value) {
 const n = Number(value);
 if (!Number.isFinite(n) || n <= 0) return HUBBOT_ROUTINE_DEFAULT_INTERVAL;
 return Math.min(10080, Math.max(5, Math.round(n)));
}
function hubBotRoutineTimezoneValue() {
 try {
  const cfg = hubBotConfigCache && typeof hubBotConfigCache === 'object' ? hubBotConfigCache : {};
  const configured = text(cfg.user_timezone).trim() || text(cfg.resolved_timezone).trim();
  if (configured) return configured;
 } catch {}
 try {
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  if (zone) return text(zone).trim();
 } catch {}
 return 'UTC';
}
function normalizeHubBotRoutineRun(raw) {
 const src = hubBotPlainObject(raw) || {};
 const receipt = normalizeUsageReceipt(src) || {
  input_tokens: null,
  output_tokens: null,
  total_tokens: null,
  tool_calls: null,
  duration_ms: null,
  provider: null,
  model: null,
  cost_usd: null,
  cost_status: null,
 };
 return {
  id: text(src.id || src.run_id).trim(),
  routine_id: text(src.routine_id).trim(),
  trigger: text(src.trigger).trim() || 'schedule',
  status: text(src.status).trim().toLowerCase(),
  notified: src.notified === true,
  actions: Array.isArray(src.actions) ? src.actions.map(text).filter(Boolean) : [],
  summary: text(src.summary).trim(),
  started_at: text(src.started_at).trim(),
  finished_at: text(src.finished_at).trim(),
  ...receipt,
 };
}
function normalizeHubBotRoutine(raw, fallbackId = '') {
 const src = hubBotPlainObject(raw) || {};
 const kindRaw = text(src.schedule_kind || src.kind || src.schedule).trim().toLowerCase();
 const kind = HUBBOT_ROUTINE_KINDS.indexOf(kindRaw) >= 0 ? kindRaw : 'interval';
 const notifyRaw = text(src.notify_policy || src.notify).trim().toLowerCase();
 const notify = HUBBOT_ROUTINE_NOTIFY_POLICIES.indexOf(notifyRaw) >= 0 ? notifyRaw : 'changes_only';
 const rawDays = Array.isArray(src.days_of_week) ? src.days_of_week : (Array.isArray(src.days) ? src.days : []);
 const days = [];
 for (const day of rawDays) {
  const n = Number(day);
  if (!Number.isFinite(n) || n < 0 || n > 6) continue;
  const value = Math.floor(n);
  if (days.indexOf(value) < 0) days.push(value);
 }
 const statusRaw = text(src.status || src.state).trim().toLowerCase();
 const recentRuns = Array.isArray(src.recent_runs) ? src.recent_runs.map(normalizeHubBotRoutineRun).filter(run => Boolean(run.id || run.started_at || run.finished_at || run.summary)) : [];
 return {
  id: text(src.id || src.routine_id || fallbackId).trim(),
  title: text(src.title || src.name).trim(),
  prompt: text(src.prompt || src.request || src.instruction).trim(),
  schedule_kind: kind,
  interval_minutes: hubBotCount(src.interval_minutes) || HUBBOT_ROUTINE_DEFAULT_INTERVAL,
  time_of_day: hubBotRoutineTimeValue(src.time_of_day || src.at),
  days_of_week: days,
  timezone: text(src.timezone || src.tz).trim() || 'Asia/Seoul',
  notify_policy: notify,
  allow_bot_outreach: src.allow_bot_outreach !== false && src.allowBotOutreach !== false,
  quiet_hours_start: text(src.quiet_hours_start).trim(),
  quiet_hours_end: text(src.quiet_hours_end).trim(),
  enabled: src.enabled !== false && src.paused !== true,
  status: statusRaw,
  running: src.running === true || statusRaw === 'running',
  error: text(src.error || src.last_error).trim(),
  next_run_at: text(src.next_run_at || src.nextRunAt).trim(),
  last_run_at: text(src.last_run_at || src.lastRunAt).trim(),
  last_status: text(src.last_status || src.last_run_status).trim().toLowerCase(),
  last_summary: text(src.last_summary || src.last_result || src.last_output).trim(),
  recent_runs: recentRuns,
 };
}
function hubBotRoutineList(res) {
 const src = hubBotPlainObject(res);
 const list = Array.isArray(res) ? res : (src ? (Array.isArray(src.routines) ? src.routines : (Array.isArray(src.items) ? src.items : (Array.isArray(src.data) ? src.data : []))) : []);
 const routines = [];
 for (let i = 0; i < list.length; i += 1) {
  const routine = normalizeHubBotRoutine(list[i], 'routine-' + i);
  if (!routine.title && !routine.prompt) continue;
  routines.push(routine);
 }
 return routines;
}
function hubBotRoutineFromResponse(res) {
 const src = hubBotPlainObject(res) || {};
 const nested = hubBotPlainObject(src.routine);
 return nested ? normalizeHubBotRoutine(nested) : null;
}
function hubBotRoutineRunFromResponse(res) {
 const src = hubBotPlainObject(res) || {};
 const run = hubBotPlainObject(src.run);
 return run ? normalizeHubBotRoutineRun(run) : null;
}
function hubBotRoutineTimezoneLabel(value) {
 const zone = text(value).trim();
 if (!zone) return 'KST';
 if (/seoul|kst/i.test(zone)) return 'KST';
 return zone;
}
function hubBotRoutineIntervalText(minutes) {
 const mins = hubBotClampRoutineInterval(minutes);
 if (mins % 60 === 0) {
  const hours = Math.round(mins / 60);
  return t(hours + '시간마다', 'every ' + hours + (hours === 1 ? ' hour' : ' hours'));
 }
 return t(mins + '분마다', 'every ' + mins + ' minutes');
}
function hubBotRoutineWeekdayText(days) {
 const list = Array.isArray(days) ? days : [];
 const ko = list.map(d => HUBBOT_ROUTINE_DAY_KO[d]).filter(Boolean).join('·');
 const en = list.map(d => HUBBOT_ROUTINE_DAY_EN[d]).filter(Boolean).join('·');
 if (!ko) return '';
 return t(ko, en);
}
function hubBotRoutineScheduleText(routine) {
 const r = routine || {};
 const zone = hubBotRoutineTimezoneLabel(r.timezone);
 const time = hubBotRoutineTimeValue(r.time_of_day);
 if (r.schedule_kind === 'daily') return t('매일 ' + time + ' · ' + zone, 'Daily at ' + time + ' · ' + zone);
 if (r.schedule_kind === 'weekly') {
  const weekdays = hubBotRoutineWeekdayText(r.days_of_week) || hubBotRoutineWeekdayText([1]);
  return t('매주 ' + weekdays + ' ' + time + ' · ' + zone, 'Weekly on ' + weekdays + ' at ' + time + ' · ' + zone);
 }
 return hubBotRoutineIntervalText(r.interval_minutes) + ' · ' + zone;
}
function hubBotRoutineNotifyLabel(policy) {
 if (policy === 'always') return t('항상 보고', 'Always report');
 if (policy === 'on_blocker') return t('막힘 시만', 'Blockers only');
 if (policy === 'briefing') return t('일일 브리핑에 적재', 'Queue for daily briefing');
 return t('변경·막힘 시만', 'Changes & blockers');
}
function hubBotRoutineStatusKey(routine) {
 const r = routine || {};
 if (r.running) return 'running';
 if (r.error || r.status === 'error' || r.status === 'failed') return 'error';
 if (r.enabled === false) return 'paused';
 return 'active';
}
function hubBotRoutineStatusLabel(key) {
 if (key === 'running') return t('실행 중', 'Running');
 if (key === 'error') return t('오류', 'Error');
 if (key === 'paused') return t('일시정지', 'Paused');
 return t('활성', 'Active');
}
function hubBotRoutineDateTimeText(value) {
 const ms = Date.parse(text(value).trim());
 if (!Number.isFinite(ms)) return '';
 const at = new Date(ms);
 const pad = n => String(n).padStart(2, '0');
 return (at.getMonth() + 1) + '/' + at.getDate() + ' ' + pad(at.getHours()) + ':' + pad(at.getMinutes());
}
function hubBotRoutineNextRunText(routine) {
 const r = routine || {};
 const stamp = hubBotRoutineDateTimeText(r.next_run_at);
 if (!stamp) return t('다음 실행: 아직 없음', 'Next run: not scheduled');
 return t('다음 실행: ' + stamp, 'Next run: ' + stamp);
}
function hubBotRoutineLastStatusLabel(value) {
 const key = text(value).trim().toLowerCase();
 if (key === 'ok' || key === 'success' || key === 'succeeded' || key === 'done' || key === 'completed') return t('성공', 'Succeeded');
 if (key === 'error' || key === 'failed' || key === 'failure') return t('오류', 'Failed');
 if (key === 'skipped' || key === 'quiet' || key === 'suppressed') return t('건너뜀', 'Skipped');
 if (key === 'running') return t('진행 중', 'Running');
 return t('기록 없음', 'No record');
}
function hubBotRoutineLastRunText(routine) {
 const r = routine || {};
 if (!r.last_run_at && !r.last_status && !r.last_summary) return '';
 const state = r.last_status ? hubBotRoutineLastStatusLabel(r.last_status) : t('기록 없음', 'No record');
 const stamp = hubBotRoutineDateTimeText(r.last_run_at);
 const summary = clipText(r.last_summary, 120);
 const head = t('최근 실행: ', 'Last run: ') + state + (stamp ? ' · ' + stamp : '');
 return summary ? head + ' · ' + summary : head;
}
function syncHubBotRoutineKindUi() {
 const kindEl = $('hubbotRoutineKind');
 const kind = kindEl ? text(kindEl.value).trim() : 'interval';
 const intervalRow = $('hubbotRoutineIntervalRow');
 const timeRow = $('hubbotRoutineTimeRow');
 const daysRow = $('hubbotRoutineDaysRow');
 if (intervalRow) intervalRow.hidden = kind !== 'interval';
 if (timeRow) timeRow.hidden = kind === 'interval';
 if (daysRow) daysRow.hidden = kind !== 'weekly';
}
function hubBotRoutineSelectedDays() {
 const host = $('hubbotRoutineDays');
 if (!host || typeof host.querySelectorAll !== 'function') return [];
 const picked = [];
 for (const input of host.querySelectorAll('input[type="checkbox"]')) {
  if (!input.checked) continue;
  const day = Number(input.value);
  if (Number.isFinite(day) && day >= 0 && day <= 6) picked.push(Math.floor(day));
 }
 return picked;
}
function openHubBotRoutineForm(routine) {
 const r = routine && typeof routine === 'object' ? routine : null;
 hubBotRoutineEditingId = r && r.id ? text(r.id).trim() : '';
 // Keeps the routine's own timezone on edit: never rewrite a stored zone with
 // the current browser/UI default just because the form was reopened.
 hubBotRoutineEditingTimezone = r ? text(r.timezone).trim() : '';
 const titleEl = $('hubbotRoutineTitle'), promptEl = $('hubbotRoutinePrompt');
 if (titleEl) titleEl.value = r ? text(r.title) : '';
 if (promptEl) promptEl.value = r ? text(r.prompt) : '';
 const kindEl = $('hubbotRoutineKind');
 if (kindEl) kindEl.value = r ? text(r.schedule_kind).trim() || 'interval' : 'interval';
 const intervalEl = $('hubbotRoutineInterval');
 if (intervalEl) intervalEl.value = String(r ? hubBotClampRoutineInterval(r.interval_minutes) : HUBBOT_ROUTINE_DEFAULT_INTERVAL);
 const timeEl = $('hubbotRoutineTime');
 if (timeEl) timeEl.value = r ? hubBotRoutineTimeValue(r.time_of_day) : '09:00';
 const notifyEl = $('hubbotRoutineNotify');
 if (notifyEl) notifyEl.value = r && HUBBOT_ROUTINE_NOTIFY_POLICIES.includes(r.notify_policy) ? r.notify_policy : 'changes_only';
 const outreachEl = $('hubbotRoutineOutreach');
 if (outreachEl) outreachEl.checked = r ? r.allow_bot_outreach !== false : true;
 // Empty quiet hours must clear the time inputs: a leftover `00:00` would
 // silently introduce a quiet window that was never configured.
 const quietStartEl = $('hubbotRoutineQuietStart'), quietEndEl = $('hubbotRoutineQuietEnd');
 if (quietStartEl) quietStartEl.value = r ? text(r.quiet_hours_start).trim() : '';
 if (quietEndEl) quietEndEl.value = r ? text(r.quiet_hours_end).trim() : '';
 const days = r && Array.isArray(r.days_of_week) ? r.days_of_week.map(Number) : [];
 const host = $('hubbotRoutineDays');
 if (host && typeof host.querySelectorAll === 'function') {
  for (const input of host.querySelectorAll('input[type="checkbox"]')) {
   input.checked = days.indexOf(Number(input.value)) >= 0;
  }
 }
 syncHubBotRoutineKindUi();
 hubBotSetSubviewTitle('hubbotRoutineFormTitle', hubBotRoutineEditingId ? t('루틴 수정', 'Edit routine') : t('새 루틴', 'New routine'));
 hubBotSetButtonLabel('hubbotRoutineCreateBtn', hubBotRoutineEditingId ? t('루틴 저장', 'Save routine') : t('루틴 추가', 'Add routine'));
 status('hubbotRoutineStatus', '', 'success');
 status('hubbotRoutineListStatus', '', 'success');
 hubBotSetSubview('hubbotRoutineListView', 'hubbotRoutineFormView', true);
 const dlg = $('hubbotSettingsDialog');
 if (dlg) dlg.scrollTop = 0;
 if (titleEl && typeof titleEl.focus === 'function') titleEl.focus({ preventScroll: true });
}
function closeHubBotRoutineForm() {
 hubBotRoutineEditingId = '';
 hubBotRoutineEditingTimezone = '';
 const titleEl = $('hubbotRoutineTitle'), promptEl = $('hubbotRoutinePrompt');
 if (titleEl) titleEl.value = '';
 if (promptEl) promptEl.value = '';
 const quietStartEl = $('hubbotRoutineQuietStart'), quietEndEl = $('hubbotRoutineQuietEnd');
 if (quietStartEl) quietStartEl.value = '';
 if (quietEndEl) quietEndEl.value = '';
 const host = $('hubbotRoutineDays');
 if (host && typeof host.querySelectorAll === 'function') {
  for (const input of host.querySelectorAll('input[type="checkbox"]')) input.checked = false;
 }
 hubBotSetSubviewTitle('hubbotRoutineFormTitle', t('새 루틴', 'New routine'));
 hubBotSetButtonLabel('hubbotRoutineCreateBtn', t('루틴 추가', 'Add routine'));
 hubBotSetSubview('hubbotRoutineListView', 'hubbotRoutineFormView', false);
}
function focusHubBotRoutineTitle() {
 openHubBotRoutineForm(null);
 const input = $('hubbotRoutineTitle');
 if (input && typeof input.focus === 'function') input.focus();
}
async function loadHubBotRoutines(force = false) {
 if (!hubBotSnapshot()) return;
 if (hubBotRoutinesLoading) return;
 if (!force && hubBotRoutinesCache.length) { renderHubBotRoutines(); return; }
 hubBotRoutinesLoading = true;
 try {
  const res = await hubBotOptionalGet('/api/hubbot/routines');
  hubBotRoutinesAvailable = res != null;
  if (res != null) hubBotRoutinesCache = hubBotRoutineList(res);
 } catch {} finally {
  hubBotRoutinesLoading = false;
 }
 renderHubBotRoutines();
 renderHubBotNeedsYouBar();
}
async function createHubBotRoutine() {
 const titleEl = $('hubbotRoutineTitle');
 const promptEl = $('hubbotRoutinePrompt');
 const kindEl = $('hubbotRoutineKind');
 const intervalEl = $('hubbotRoutineInterval');
 const timeEl = $('hubbotRoutineTime');
 const notifyEl = $('hubbotRoutineNotify');
 const outreachEl = $('hubbotRoutineOutreach');
 const quietStartEl = $('hubbotRoutineQuietStart');
 const quietEndEl = $('hubbotRoutineQuietEnd');
 const title = titleEl ? titleEl.value.trim() : '';
 const prompt = promptEl ? promptEl.value.trim() : '';
 const kindRaw = kindEl ? text(kindEl.value).trim().toLowerCase() : 'interval';
 const kind = HUBBOT_ROUTINE_KINDS.indexOf(kindRaw) >= 0 ? kindRaw : 'interval';
 if (!prompt) {
  status('hubbotRoutineStatus', t('요청 내용을 입력해 주세요.', 'Enter the routine request.'), 'error');
  if (promptEl && typeof promptEl.focus === 'function') promptEl.focus();
  return;
 }
 const days = hubBotRoutineSelectedDays();
 if (kind === 'weekly' && !days.length) {
  status('hubbotRoutineStatus', t('실행할 요일을 하나 이상 선택해 주세요.', 'Select at least one weekday.'), 'error');
  return;
 }
 const notifyRaw = notifyEl ? text(notifyEl.value).trim().toLowerCase() : 'changes_only';
 const editingId = hubBotRoutineEditingId;
 const payload = {
  title: title || clipText(prompt, 40),
  prompt,
  schedule_kind: kind,
  interval_minutes: hubBotClampRoutineInterval(intervalEl ? intervalEl.value : HUBBOT_ROUTINE_DEFAULT_INTERVAL),
  time_of_day: hubBotRoutineTimeValue(timeEl ? timeEl.value : ''),
  days_of_week: kind === 'weekly' ? days : [],
  timezone: (editingId ? hubBotRoutineEditingTimezone : '') || hubBotRoutineTimezoneValue(),
  notify_policy: HUBBOT_ROUTINE_NOTIFY_POLICIES.indexOf(notifyRaw) >= 0 ? notifyRaw : 'changes_only',
  allow_bot_outreach: outreachEl ? outreachEl.checked !== false : true,
  quiet_hours_start: quietStartEl ? text(quietStartEl.value).trim() : '',
  quiet_hours_end: quietEndEl ? text(quietEndEl.value).trim() : '',
 };
 // Editing never sends `enabled`, so a paused routine stays paused.
 if (!editingId) payload.enabled = true;
 const btn = $('hubbotRoutineCreateBtn');
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 status('hubbotRoutineStatus', editingId ? t('루틴을 저장하는 중…', 'Saving the routine…') : t('루틴을 만드는 중…', 'Creating the routine…'), 'success');
 try {
  const res = editingId
   ? await api('/api/hubbot/routines/' + encodeURIComponent(editingId), { method: 'PATCH', body: JSON.stringify(payload) })
   : await api('/api/hubbot/routines', { method: 'POST', body: JSON.stringify(payload) });
  const created = hubBotRoutineFromResponse(res);
  if (created) hubBotRoutinesCache = [created].concat(hubBotRoutinesCache.filter(r => r.id !== created.id));
  hubBotRoutinesAvailable = true;
  const savedMessage = editingId ? t('루틴을 수정했습니다.', 'Routine updated.') : t('루틴을 추가했습니다.', 'Routine added.');
  if (editingId) {
   hubBotRoutinesCache = [];
   closeHubBotRoutineForm();
   await loadHubBotRoutines(true);
  } else {
   if (titleEl) titleEl.value = '';
   if (promptEl) promptEl.value = '';
   renderHubBotRoutines();
   closeHubBotRoutineForm();
  }
  // Both create and edit return to list view; show the confirmation there so
  // re-opening the form cannot wipe it.
  status('hubbotRoutineStatus', '', 'success');
  status('hubbotRoutineListStatus', savedMessage, 'success');
  renderHubBotNeedsYouBar();
 } catch (error) {
  if (isHubBotEndpointMissing(error)) {
   hubBotRoutinesAvailable = false;
   renderHubBotRoutines();
   status('hubbotRoutineStatus', t('이 허브는 루틴을 지원하지 않습니다.', 'This hub does not support routines.'), 'error');
  } else {
   status('hubbotRoutineStatus', error && error.message ? error.message : t('루틴을 추가하지 못했습니다.', 'Could not add the routine.'), 'error');
  }
 } finally {
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
 }
}
async function runHubBotRoutine(routine, btn) {
 if (!routine || !routine.id) return;
 status('hubbotRoutineListStatus', t('루틴을 실행하는 중…', 'Running the routine…'), 'success');
 try {
  const res = await api('/api/hubbot/routines/' + encodeURIComponent(routine.id) + '/run', { method: 'POST', body: JSON.stringify({}) });
  const updated = hubBotRoutineFromResponse(res);
  const run = hubBotRoutineRunFromResponse(res);
  const idx = hubBotRoutinesCache.findIndex(r => r.id === routine.id);
  if (idx >= 0 && updated) hubBotRoutinesCache[idx] = { ...hubBotRoutinesCache[idx], ...updated };
  if (idx >= 0 && run) {
   const target = hubBotRoutinesCache[idx];
   target.last_status = text(run.status || run.last_status || target.last_status).trim().toLowerCase();
   target.last_summary = text(run.summary || run.last_summary || run.output || target.last_summary).trim();
   target.last_run_at = text(run.created_at || run.ran_at || run.started_at || new Date().toISOString()).trim();
   const priorRuns = Array.isArray(target.recent_runs) ? target.recent_runs : [];
   target.recent_runs = [run].concat(priorRuns.filter(entry => entry && entry.id !== run.id)).slice(0, 20);
  }
  renderHubBotRoutines();
  status('hubbotRoutineListStatus', t('루틴을 실행했습니다.', 'Routine ran.'), 'success');
 } catch (error) {
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
  if (isHubBotEndpointMissing(error)) {
   hubBotRoutinesAvailable = false;
   renderHubBotRoutines();
   status('hubbotRoutineListStatus', t('이 허브는 루틴 실행을 지원하지 않습니다.', 'This hub does not support running routines.'), 'error');
  } else {
   status('hubbotRoutineListStatus', error && error.message ? error.message : t('루틴을 실행하지 못했습니다.', 'Could not run the routine.'), 'error');
  }
 }
}
async function toggleHubBotRoutine(routine, btn) {
 if (!routine || !routine.id) return;
 const next = !routine.enabled;
 if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
 try {
  const res = await api('/api/hubbot/routines/' + encodeURIComponent(routine.id), { method: 'PATCH', body: JSON.stringify({ enabled: next }) });
  const updated = hubBotRoutineFromResponse(res);
  const idx = hubBotRoutinesCache.findIndex(r => r.id === routine.id);
  if (idx >= 0) {
   if (updated) hubBotRoutinesCache[idx] = { ...hubBotRoutinesCache[idx], ...updated };
   else hubBotRoutinesCache[idx].enabled = next;
  }
  renderHubBotRoutines();
  status('hubbotRoutineListStatus', next ? t('루틴을 다시 켰습니다.', 'Routine resumed.') : t('루틴을 일시정지했습니다.', 'Routine paused.'), 'success');
 } catch (error) {
  if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
  if (isHubBotEndpointMissing(error)) {
   hubBotRoutinesAvailable = false;
   renderHubBotRoutines();
   status('hubbotRoutineListStatus', t('이 허브는 루틴을 지원하지 않습니다.', 'This hub does not support routines.'), 'error');
  } else {
   status('hubbotRoutineListStatus', error && error.message ? error.message : t('루틴 상태를 바꾸지 못했습니다.', 'Could not update the routine.'), 'error');
  }
 }
}
async function deleteHubBotRoutine(routine) {
 if (!routine || !routine.id) return;
 const label = routine.title || routine.id;
 const confirmed = window.confirm(t('"' + label + '" 루틴을 삭제할까요? 예약된 점검도 함께 사라집니다.', 'Delete the "' + label + '" routine? Its scheduled checks are removed too.'));
 if (!confirmed) return;
 try {
  await api('/api/hubbot/routines/' + encodeURIComponent(routine.id), { method: 'DELETE' });
  hubBotRoutinesCache = hubBotRoutinesCache.filter(r => r.id !== routine.id);
  renderHubBotRoutines();
  renderHubBotNeedsYouBar();
  status('hubbotRoutineListStatus', t('루틴을 삭제했습니다.', 'Routine deleted.'), 'success');
 } catch (error) {
  status('hubbotRoutineListStatus', error && error.message ? error.message : t('루틴을 삭제하지 못했습니다.', 'Could not delete the routine.'), 'error');
 }
}
function renderHubBotRoutines() {
 const host = $('hubbotRoutineList');
 if (!host) return;
 host.replaceChildren();
 if (!hubBotRoutinesAvailable) {
  host.append(el('p', 'hubbot-ops-empty', t('이 허브는 루틴을 지원하지 않습니다. 연결된 허브를 업데이트하면 사용할 수 있습니다.', 'This hub does not support routines. Update the connected hub to use them.')));
  return;
 }
 if (!hubBotRoutinesCache.length) {
  const empty = el('div', 'hubbot-ops-empty');
  empty.append(el('p', 'hubbot-routine-empty-title', t('아직 루틴이 없습니다.', 'No routines yet.')));
  empty.append(el('p', 'hubbot-routine-empty-body', t('위 양식에 제목과 요청 내용을 적고 주기를 고르면, 허브봇이 정해진 시각에 스스로 확인하고 바뀐 점만 알려 줍니다.', 'Add a title, a request, and a cadence above and HubBot checks on its own and reports only what changed.')));
  const cta = el('button', 'primary');
  cta.type = 'button';
  cta.setAttribute('aria-label', t('첫 루틴 만들기 · 제목 입력칸으로 이동', 'Create the first routine · focus the title field'));
  cta.append(createKubaiIcon('plus', { size: 'sm' }), el('span', 'kub-lbl', t('첫 루틴 만들기', 'Create the first routine')));
  cta.addEventListener('click', focusHubBotRoutineTitle);
  empty.append(cta);
  host.append(empty);
  return;
 }
 for (const routine of hubBotRoutinesCache) {
  const statusKey = hubBotRoutineStatusKey(routine);
  const item = el('div', 'hubbot-ops-item' + (routine.enabled ? '' : ' is-inactive'));
  item.setAttribute('role', 'listitem');
  const head = el('div', 'hubbot-ops-head');
  head.append(el('span', 'hubbot-ops-name', routine.title || clipText(routine.prompt, 40) || routine.id));
  const badges = el('div', 'hubbot-ops-badges');
  badges.append(el('span', 'hubbot-ops-badge st-' + statusKey, hubBotRoutineStatusLabel(statusKey)));
  badges.append(el('span', 'hubbot-ops-badge', hubBotRoutineNotifyLabel(routine.notify_policy)));
  if (routine.allow_bot_outreach) badges.append(el('span', 'hubbot-ops-badge is-muted', t('봇 확인 요청', 'Bot check-in')));
  head.append(badges);
  item.append(head);
  if (routine.prompt) item.append(el('p', 'hubbot-ops-rule', routine.prompt));
  const meta = el('div', 'hubbot-routine-meta');
  meta.append(el('span', 'hubbot-routine-schedule', hubBotRoutineScheduleText(routine)));
  meta.append(el('span', 'hubbot-routine-next', hubBotRoutineNextRunText(routine)));
  if (routine.quiet_hours_start && routine.quiet_hours_end) {
   meta.append(el('span', 'hubbot-routine-quiet', t('조용한 시간 ' + routine.quiet_hours_start + '–' + routine.quiet_hours_end, 'Quiet hours ' + routine.quiet_hours_start + '–' + routine.quiet_hours_end)));
  }
  item.append(meta);
  const lastRun = hubBotRoutineLastRunText(routine);
  if (lastRun) item.append(el('p', 'hubbot-routine-last', lastRun));
  const latestReceipt = Array.isArray(routine.recent_runs) && routine.recent_runs.length ? normalizeUsageReceipt(routine.recent_runs[0]) : null;
  const receiptText = latestReceipt ? formatUsageReceiptBadge(latestReceipt, lang !== 'en') : '';
  if (receiptText) item.append(el('p', 'hubbot-usage-receipt', receiptText));
  const acts = el('div', 'hubbot-ops-acts');
  const editBtn = el('button', 'hubbot-ops-edit');
  editBtn.type = 'button';
  editBtn.setAttribute('aria-label', t((routine.title || '루틴') + ' 수정', 'Edit ' + (routine.title || 'routine')));
  editBtn.append(createKubaiIcon('edit', { size: 'sm' }), el('span', 'kub-lbl', t('수정', 'Edit')));
  editBtn.addEventListener('click', () => openHubBotRoutineForm(routine));
  acts.append(editBtn);
  const runBtn = el('button', 'primary');
  runBtn.type = 'button';
  runBtn.disabled = statusKey === 'running';
  runBtn.setAttribute('aria-label', t((routine.title || '루틴') + ' 지금 실행', 'Run ' + (routine.title || 'routine') + ' now'));
  runBtn.append(createKubaiIcon('play', { size: 'sm' }), el('span', 'kub-lbl', t('지금 실행', 'Run now')));
  runBtn.addEventListener('click', () => { runBtn.disabled = true; runBtn.setAttribute('aria-busy', 'true'); void runHubBotRoutine(routine, runBtn); });
  acts.append(runBtn);
  const toggleBtn = el('button', routine.enabled ? '' : 'primary');
  toggleBtn.type = 'button';
  toggleBtn.setAttribute('aria-pressed', String(!routine.enabled));
  toggleBtn.setAttribute('aria-label', routine.enabled ? t((routine.title || '루틴') + ' 일시정지', 'Pause ' + (routine.title || 'routine')) : t((routine.title || '루틴') + ' 재개', 'Resume ' + (routine.title || 'routine')));
  toggleBtn.append(createKubaiIcon(routine.enabled ? 'pause' : 'play', { size: 'sm' }), el('span', 'kub-lbl', routine.enabled ? t('일시정지', 'Pause') : t('재개', 'Resume')));
  toggleBtn.addEventListener('click', () => { toggleBtn.disabled = true; toggleBtn.setAttribute('aria-busy', 'true'); void toggleHubBotRoutine(routine, toggleBtn); });
  acts.append(toggleBtn);
  const delBtn = el('button', 'danger');
  delBtn.type = 'button';
  delBtn.setAttribute('aria-label', t((routine.title || '루틴') + ' 삭제', 'Delete ' + (routine.title || 'routine')));
  delBtn.append(createKubaiIcon('trash', { size: 'sm' }), el('span', 'kub-lbl', t('삭제', 'Delete')));
  delBtn.addEventListener('click', () => { void deleteHubBotRoutine(routine); });
  acts.append(delBtn);
  item.append(acts);
  host.append(item);
 }
}
// --- HubBot routines (end) ---
