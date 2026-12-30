/* HUBBOT_JOBS_START */
const HUBBOT_JOB_STATUSES = ['queued', 'running', 'waiting', 'completed', 'failed', 'cancelled'];
const HUBBOT_JOB_KINDS = ['background', 'subagent', 'detached_turn', 'routine'];
const HUBBOT_JOB_FILTERS = ['all', 'active', 'completed', 'failed_cancelled'];
let hubBotJobsCache = [];
let hubBotRuntimeCache = null;
let hubBotJobsAvailable = true;
let hubBotJobsLoading = false;
let hubBotJobFilter = 'all';
let hubBotJobErrors = {};
let hubBotJobSteerDrafts = {};
function usageReceiptNumber(value, integerOnly = true) {
 const n = typeof value === 'number' ? value : (typeof value === 'string' && value.trim() !== '' ? Number(value) : Number.NaN);
 if (!Number.isFinite(n) || n < 0) return null;
 if (integerOnly && !Number.isSafeInteger(n)) return null;
 return n;
}
function usageReceiptText(value) {
 const out = text(value).trim();
 return out || null;
}
function normalizeUsageReceipt(raw) {
 const src = hubBotPlainObject(raw);
 if (!src) return null;
 const nested = hubBotPlainObject(src.receipt);
 const keys = ['input_tokens', 'output_tokens', 'total_tokens', 'tool_calls', 'duration_ms', 'provider', 'model', 'cost_usd', 'cost_status'];
 const valueOf = key => {
  if (nested && Object.prototype.hasOwnProperty.call(nested, key)) return nested[key];
  return Object.prototype.hasOwnProperty.call(src, key) ? src[key] : undefined;
 };
 const present = keys.some(key => {
  const value = valueOf(key);
  return value !== undefined && value !== null && !(typeof value === 'string' && value.trim() === '');
 });
 if (!present) return null;
 const rawCost = valueOf('cost_usd');
 const cost = typeof rawCost === 'number' ? rawCost : (typeof rawCost === 'string' && rawCost.trim() !== '' ? Number(rawCost) : Number.NaN);
 const costStatus = text(valueOf('cost_status')).trim().toLowerCase();
 const validKnownCost = costStatus === 'known' && Number.isFinite(cost) && cost >= 0;
 return {
  input_tokens: usageReceiptNumber(valueOf('input_tokens')),
  output_tokens: usageReceiptNumber(valueOf('output_tokens')),
  total_tokens: usageReceiptNumber(valueOf('total_tokens')),
  tool_calls: usageReceiptNumber(valueOf('tool_calls')),
  duration_ms: usageReceiptNumber(valueOf('duration_ms')),
  provider: usageReceiptText(valueOf('provider')),
  model: usageReceiptText(valueOf('model')),
  cost_usd: validKnownCost ? cost : null,
  cost_status: validKnownCost ? 'known' : 'unknown',
 };
}
function formatUsageReceiptBadge(receipt, isKo) {
 const src = hubBotPlainObject(receipt);
 if (!src) return '';
 const ko = isKo === true;
 const parts = [];
 const inputTokens = usageReceiptNumber(src.input_tokens);
 const outputTokens = usageReceiptNumber(src.output_tokens);
 const totalTokens = usageReceiptNumber(src.total_tokens);
 if (inputTokens !== null && outputTokens !== null) parts.push((ko ? '토큰 ' : 'tokens ') + inputTokens + '/' + outputTokens);
 else if (totalTokens !== null) parts.push((ko ? '토큰 ' : 'tokens ') + totalTokens);
 else parts.push(ko ? '토큰 미제공' : 'Tokens unknown');
 const toolCalls = usageReceiptNumber(src.tool_calls);
 if (toolCalls !== null) parts.push((ko ? '도구 ' : 'tools ') + toolCalls);
 const durationMs = usageReceiptNumber(src.duration_ms);
 if (durationMs !== null) {
  parts.push(durationMs >= 1000 ? ((durationMs / 1000).toFixed(durationMs % 1000 === 0 ? 0 : 1) + 's') : (durationMs + 'ms'));
 }
 const model = usageReceiptText(src.model);
 if (model) parts.push(model);
 const rawCost = src.cost_usd;
 const cost = typeof rawCost === 'number' ? rawCost : (typeof rawCost === 'string' && rawCost.trim() !== '' ? Number(rawCost) : Number.NaN);
 const validKnownCost = text(src.cost_status).trim().toLowerCase() === 'known' && Number.isFinite(cost) && cost >= 0;
 parts.push(validKnownCost ? ('$' + cost.toFixed(4)) : (ko ? '비용 미제공' : 'Cost unknown'));
 return parts.join(' · ');
}
function parseHubBotSteeringNotes(raw) {
 if (Array.isArray(raw)) {
  return raw.map(entry => {
   if (typeof entry === 'string') return entry.trim();
   const obj = hubBotPlainObject(entry);
   return obj ? text(obj.message || obj.text || obj.note).trim() : '';
  }).filter(Boolean);
 }
 const str = text(raw).trim();
 if (!str) return [];
 try {
  const parsed = JSON.parse(str);
  return Array.isArray(parsed) ? parseHubBotSteeringNotes(parsed) : [];
 } catch {
  return [];
 }
}
function normalizeHubBotJobStatus(value) {
 const raw = text(value).trim().toLowerCase();
 if (raw === 'pending') return 'queued';
 if (raw === 'in_progress' || raw === 'active') return 'running';
 if (raw === 'done' || raw === 'succeeded' || raw === 'ok' || raw === 'success') return 'completed';
 if (raw === 'error' || raw === 'failure') return 'failed';
 if (raw === 'canceled') return 'cancelled';
 return HUBBOT_JOB_STATUSES.indexOf(raw) >= 0 ? raw : 'queued';
}
function normalizeHubBotJob(raw, fallbackId = '') {
 const src = hubBotPlainObject(raw) || {};
 const rawId = src.id != null ? src.id : (src.job_id != null ? src.job_id : fallbackId);
 const id = text(rawId).trim();
 const kindRaw = text(src.kind || src.job_kind).trim().toLowerCase();
 const kind = HUBBOT_JOB_KINDS.indexOf(kindRaw) >= 0 ? kindRaw : 'background';
 const statusVal = normalizeHubBotJobStatus(src.status || src.state);
 const notesRaw = Array.isArray(src.steering_notes) ? src.steering_notes : src.steering_notes_json;
 const notes = parseHubBotSteeringNotes(notesRaw);
 const notesJson = typeof src.steering_notes_json === 'string' && src.steering_notes_json.trim()
  ? src.steering_notes_json.trim()
  : JSON.stringify(notes);
 return {
  id,
  kind,
  status: statusVal,
  title: text(src.title || src.name).trim(),
  prompt: text(src.prompt || src.request || src.instruction).trim(),
  room_id: text(src.room_id || src.source_room_id).trim(),
  batch_id: text(src.batch_id).trim(),
  progress_detail: text(src.progress_detail || src.progress).trim(),
  result_summary: text(src.result_summary || src.summary || src.output).trim(),
  error: text(src.error || src.last_error).trim(),
  steering_notes_json: notesJson,
  steering_notes: notes,
  requested_by: text(src.requested_by).trim(),
  allow_safe_outreach: src.allow_safe_outreach === true,
  created_at: text(src.created_at || src.createdAt).trim(),
  started_at: text(src.started_at || src.startedAt).trim(),
  finished_at: text(src.finished_at || src.finishedAt).trim(),
  receipt: normalizeUsageReceipt(src),
 };
}
function hubBotJobList(res) {
 const src = hubBotPlainObject(res);
 const list = Array.isArray(res) ? res : (src ? (Array.isArray(src.jobs) ? src.jobs : (Array.isArray(src.items) ? src.items : (Array.isArray(src.data) ? src.data : []))) : []);
 const jobs = [];
 for (let i = 0; i < list.length; i += 1) {
  const raw = hubBotPlainObject(list[i]);
  if (!raw) continue;
  const hasExplicitId = raw.id != null && text(raw.id).trim() !== '' || (raw.job_id != null && text(raw.job_id).trim() !== '');
  const job = normalizeHubBotJob(raw, '');
  if (!hasExplicitId && !job.title && !job.prompt) continue;
  if (!job.id) continue;
  jobs.push(job);
 }
 return jobs;
}
function hubBotJobFromResponse(res) {
 const src = hubBotPlainObject(res) || {};
 const nested = hubBotPlainObject(src.job);
 return nested ? normalizeHubBotJob(nested) : null;
}
function normalizeHubBotRuntime(runtimeRes, jobsRes = null) {
 const rSrc = hubBotPlainObject(runtimeRes);
 const jSrc = hubBotPlainObject(jobsRes);
 const rawRuntime = text((rSrc && rSrc.runtime) || (jSrc && jSrc.runtime)).trim().toLowerCase();
 const isRust = rawRuntime === 'rust' || rawRuntime === 'rust-rig';
 let rustHealthy = false;
 if (rSrc && typeof rSrc.rust_healthy === 'boolean') {
  rustHealthy = rSrc.rust_healthy;
 } else if (rawRuntime === 'rust-rig') {
  rustHealthy = true;
 }
 const rustHealth = rSrc ? hubBotPlainObject(rSrc.rust_health) : null;
 return {
  runtime: isRust ? 'rust' : (rawRuntime || 'bun'),
  raw_runtime: rawRuntime || 'bun',
  rust_healthy: isRust && rustHealthy,
  rust_url: rSrc ? text(rSrc.rust_url).trim() : '',
  rust_health: rustHealth,
  available: Boolean(rSrc || jSrc),
 };
}
function hubBotRuntimeBadgeInfo(rt) {
 const info = rt && typeof rt === 'object' ? rt : null;
 const raw = info ? text(info.runtime || info.raw_runtime).trim().toLowerCase() : '';
 const isRust = raw === 'rust' || raw === 'rust-rig';
 if (isRust && info.rust_healthy === true) {
  return { state: 'healthy', className: 'is-healthy', label: t('Rust 엔진 정상', 'Rust engine healthy') };
 }
 if (isRust) {
  return { state: 'fallback', className: 'is-fallback', label: t('Bun 폴백 대기', 'Bun fallback standby') };
 }
 return { state: 'bun', className: 'is-bun', label: t('Bun 런타임', 'Bun runtime') };
}
function isHubBotJobActive(job) {
 return Boolean(job && (job.status === 'queued' || job.status === 'running' || job.status === 'waiting'));
}
function hubBotJobCounts(jobs) {
 const list = Array.isArray(jobs) ? jobs : [];
 let running = 0;
 let queued = 0;
 let waiting = 0;
 let completed = 0;
 let failed = 0;
 let cancelled = 0;
 for (const job of list) {
  if (!job) continue;
  if (job.status === 'running') running += 1;
  else if (job.status === 'queued') queued += 1;
  else if (job.status === 'waiting') waiting += 1;
  else if (job.status === 'completed') completed += 1;
  else if (job.status === 'failed') failed += 1;
  else if (job.status === 'cancelled') cancelled += 1;
 }
 return { running, queued, waiting, active: running + queued + waiting, completed, failed, cancelled, total: list.length };
}
function hubBotActiveJobCount() {
 const fromList = hubBotJobCounts(hubBotJobsCache).active;
 if (fromList > 0) return fromList;
 if (hubBotRuntimeCache && hubBotRuntimeCache.rust_health) {
  return hubBotCount(hubBotRuntimeCache.rust_health.active_jobs);
 }
 return 0;
}
function hubBotJobCountersText(counts) {
 const c = counts || hubBotJobCounts([]);
 if (c.waiting > 0) {
  return t(
   '실행 중 ' + c.running + ' · 진행 대기 ' + c.waiting + ' · 대기 ' + c.queued + ' · 전체 ' + c.total,
   'Running ' + c.running + ' · Waiting ' + c.waiting + ' · Queued ' + c.queued + ' · Total ' + c.total
  );
 }
 return t(
  '실행 중 ' + c.running + ' · 대기 ' + c.queued + ' · 전체 ' + c.total,
  'Running ' + c.running + ' · Queued ' + c.queued + ' · Total ' + c.total
 );
}
function hubBotJobStatusLabel(statusKey) {
 const key = normalizeHubBotJobStatus(statusKey);
 if (key === 'running') return t('실행 중', 'Running');
 if (key === 'waiting') return t('진행 대기', 'Waiting');
 if (key === 'completed') return t('완료', 'Completed');
 if (key === 'failed') return t('실패', 'Failed');
 if (key === 'cancelled') return t('취소됨', 'Cancelled');
 return t('대기 중', 'Queued');
}
function hubBotJobKindLabel(kind) {
 const key = text(kind).trim().toLowerCase();
 if (key === 'subagent') return t('서브에이전트', 'Subagent');
 if (key === 'detached_turn') return t('분리 실행', 'Detached turn');
 if (key === 'routine') return t('루틴', 'Routine');
 return t('백그라운드', 'Background');
}
function filterHubBotJobs(jobs, filter = hubBotJobFilter) {
 const list = Array.isArray(jobs) ? jobs : [];
 const mode = HUBBOT_JOB_FILTERS.indexOf(filter) >= 0 ? filter : 'all';
 if (mode === 'active') return list.filter(isHubBotJobActive);
 if (mode === 'completed') return list.filter(job => job && job.status === 'completed');
 if (mode === 'failed_cancelled') return list.filter(job => job && (job.status === 'failed' || job.status === 'cancelled'));
 return list;
}
function hubBotJobDateTimeText(value) {
 const ms = Date.parse(text(value).trim());
 if (!Number.isFinite(ms)) return '';
 const at = new Date(ms);
 const pad = n => String(n).padStart(2, '0');
 return (at.getMonth() + 1) + '/' + at.getDate() + ' ' + pad(at.getHours()) + ':' + pad(at.getMinutes());
}
function hubBotJobDurationText(job, nowMs = Date.now()) {
 const j = job || {};
 const startMs = Date.parse(text(j.started_at || j.created_at).trim());
 if (!Number.isFinite(startMs)) return '';
 const endMs = j.finished_at ? Date.parse(text(j.finished_at).trim()) : (isHubBotJobActive(j) ? nowMs : NaN);
 if (!Number.isFinite(endMs) || endMs < startMs) return '';
 const totalSec = Math.max(0, Math.floor((endMs - startMs) / 1000));
 const hours = Math.floor(totalSec / 3600);
 const mins = Math.floor((totalSec % 3600) / 60);
 const secs = totalSec % 60;
 if (hours > 0) return hours + 'h ' + String(mins).padStart(2, '0') + 'm';
 if (mins > 0) return mins + 'm ' + String(secs).padStart(2, '0') + 's';
 return secs + 's';
}
function hubBotJobTimeLine(job, nowMs = Date.now()) {
 const j = job || {};
 const stamp = hubBotJobDateTimeText(j.started_at || j.created_at);
 const dur = hubBotJobDurationText(j, nowMs);
 if (stamp && dur) return stamp + ' · ' + dur;
 return stamp || dur || '';
}
function hubBotJobErrorMessage(error, fallbackKo, fallbackEn) {
 const code = typeof hubBotApiStatus === 'function' ? hubBotApiStatus(error) : (error && Number.isFinite(Number(error.status)) ? Number(error.status) : 0);
 const errCode = error && typeof error === 'object' ? text(error.code).trim() : '';
 const errMsg = error && typeof error === 'object' ? text(error.message).trim() : '';
 if (code === 503 || errCode === 'rust_runtime_unavailable' || /rust_runtime_unavailable/i.test(errMsg)) {
  return t('Rust 백그라운드 엔진을 사용할 수 없습니다 (503). 잠시 후 다시 시도하거나 런타임 상태를 확인해 주세요.', 'Rust background engine is unavailable (503). Try again shortly or check runtime status.');
 }
 if (typeof isHubBotEndpointMissing === 'function' && isHubBotEndpointMissing(error)) {
  return t('이 허브는 백그라운드 작업 API를 지원하지 않습니다.', 'This hub does not support the background jobs API.');
 }
 return errMsg || t(fallbackKo, fallbackEn);
}
function setHubBotJobFilter(nextFilter) {
 hubBotJobFilter = HUBBOT_JOB_FILTERS.indexOf(nextFilter) >= 0 ? nextFilter : 'all';
 renderHubBotJobs();
}
function mergeHubBotJobIntoCache(updated) {
 if (!updated || !updated.id) return;
 const idx = hubBotJobsCache.findIndex(j => j.id === updated.id);
 if (idx >= 0) hubBotJobsCache[idx] = { ...hubBotJobsCache[idx], ...updated };
 else hubBotJobsCache = [updated].concat(hubBotJobsCache);
}
async function loadHubBotJobs(force = false) {
 if (typeof hubBotSnapshot === 'function' && !hubBotSnapshot()) return;
 if (hubBotJobsLoading) return;
 if (!force && hubBotRuntimeCache && hubBotJobsCache.length) { renderHubBotJobs(); return; }
 hubBotJobsLoading = true;
 const refreshBtn = typeof $ === 'function' ? $('hubbotJobsRefreshBtn') : null;
 if (refreshBtn) { refreshBtn.disabled = true; refreshBtn.setAttribute('aria-busy', 'true'); }
 try {
  const results = await Promise.all([
   hubBotOptionalGet('/api/hubbot/runtime').catch(error => {
    if (typeof isHubBotEndpointMissing === 'function' && isHubBotEndpointMissing(error)) return null;
    return null;
   }),
   hubBotOptionalGet('/api/hubbot/jobs?limit=50'),
  ]);
  const runtimeRes = results[0];
  const jobsRes = results[1];
  if (runtimeRes == null && jobsRes == null) {
   hubBotJobsAvailable = false;
   hubBotRuntimeCache = normalizeHubBotRuntime(null, null);
   hubBotJobsCache = [];
  } else {
   hubBotJobsAvailable = true;
   hubBotRuntimeCache = normalizeHubBotRuntime(runtimeRes, jobsRes);
   if (jobsRes != null) hubBotJobsCache = hubBotJobList(jobsRes);
  }
  if (typeof status === 'function') status('hubbotJobsStatus', '', 'success');
 } catch (error) {
  if (typeof isHubBotEndpointMissing === 'function' && isHubBotEndpointMissing(error)) {
   hubBotJobsAvailable = false;
   hubBotJobsCache = [];
  } else if (typeof status === 'function') {
   status('hubbotJobsStatus', hubBotJobErrorMessage(error, '백그라운드 작업 목록을 불러오지 못했습니다.', 'Could not load background jobs.'), 'error');
  }
 } finally {
  hubBotJobsLoading = false;
  if (refreshBtn) { refreshBtn.disabled = false; refreshBtn.removeAttribute('aria-busy'); }
 }
 renderHubBotJobs();
 if (typeof renderHubBotNeedsYouBar === 'function') renderHubBotNeedsYouBar();
}
async function steerHubBotJob(job, messageText, controls = {}) {
 if (!job || !job.id) return false;
 const trimmed = text(messageText).trim();
 const errNode = controls.errorNode || null;
 const inputNode = controls.inputNode || null;
 const btnNode = controls.buttonNode || null;
 if (!trimmed) {
  const msg = t('전달할 중간 지시 내용을 입력해 주세요.', 'Enter a steering instruction to send.');
  hubBotJobErrors[job.id] = msg;
  if (errNode) { errNode.textContent = msg; errNode.hidden = false; }
  if (inputNode) {
   inputNode.setAttribute('aria-invalid', 'true');
   if (typeof inputNode.focus === 'function') inputNode.focus();
  }
  return false;
 }
 delete hubBotJobErrors[job.id];
 if (errNode) { errNode.textContent = ''; errNode.hidden = true; }
 if (inputNode) inputNode.removeAttribute('aria-invalid');
 if (btnNode) { btnNode.disabled = true; btnNode.setAttribute('aria-busy', 'true'); }
 try {
  const res = await api('/api/hubbot/jobs/' + encodeURIComponent(job.id) + '/message', {
   method: 'POST',
   body: JSON.stringify({ message: trimmed }),
  });
  delete hubBotJobSteerDrafts[job.id];
  const updated = hubBotJobFromResponse(res);
  if (updated) {
   mergeHubBotJobIntoCache(updated);
  } else {
   const nextNotes = (Array.isArray(job.steering_notes) ? job.steering_notes : []).concat([trimmed]);
   mergeHubBotJobIntoCache({ ...job, steering_notes: nextNotes, steering_notes_json: JSON.stringify(nextNotes) });
  }
  if (inputNode) inputNode.value = '';
  renderHubBotJobs();
  if (typeof status === 'function') status('hubbotJobsStatus', t('중간 지시를 전달했습니다.', 'Steering instruction sent.'), 'success');
  return true;
 } catch (error) {
  const msg = hubBotJobErrorMessage(error, '중간 지시를 보내지 못했습니다.', 'Could not send the steering instruction.');
  hubBotJobErrors[job.id] = msg;
  if (errNode) { errNode.textContent = msg; errNode.hidden = false; }
  if (inputNode) inputNode.setAttribute('aria-invalid', 'true');
  if (btnNode) { btnNode.disabled = false; btnNode.removeAttribute('aria-busy'); }
  return false;
 }
}
async function cancelHubBotJob(job, controls = {}) {
 if (!job || !job.id) return false;
 const label = job.title || ('#' + job.id);
 const confirmed = window.confirm(t(
  '"' + label + '" 백그라운드 작업을 취소할까요? 진행 중인 작업은 중단되며 되돌릴 수 없습니다.',
  'Cancel background job "' + label + '"? In-progress work will stop and cannot be undone.'
 ));
 if (!confirmed) return false;
 const errNode = controls.errorNode || null;
 const btnNode = controls.buttonNode || null;
 delete hubBotJobErrors[job.id];
 if (errNode) { errNode.textContent = ''; errNode.hidden = true; }
 if (btnNode) { btnNode.disabled = true; btnNode.setAttribute('aria-busy', 'true'); }
 try {
  const res = await api('/api/hubbot/jobs/' + encodeURIComponent(job.id) + '/cancel', {
   method: 'POST',
   body: JSON.stringify({}),
  });
  delete hubBotJobSteerDrafts[job.id];
  const updated = hubBotJobFromResponse(res);
  if (updated) mergeHubBotJobIntoCache(updated);
  else mergeHubBotJobIntoCache({ ...job, status: 'cancelled' });
  renderHubBotJobs();
  if (typeof renderHubBotNeedsYouBar === 'function') renderHubBotNeedsYouBar();
  if (typeof status === 'function') status('hubbotJobsStatus', t('백그라운드 작업을 취소했습니다.', 'Background job cancelled.'), 'success');
  return true;
 } catch (error) {
  const msg = hubBotJobErrorMessage(error, '작업을 취소하지 못했습니다.', 'Could not cancel the job.');
  hubBotJobErrors[job.id] = msg;
  if (errNode) { errNode.textContent = msg; errNode.hidden = false; }
  if (btnNode) { btnNode.disabled = false; btnNode.removeAttribute('aria-busy'); }
  return false;
 }
}
function renderHubBotJobs() {
 const counts = hubBotJobCounts(hubBotJobsCache);
 const tabCount = typeof $ === 'function' ? $('hubbotTabJobsCount') : null;
 if (tabCount) {
  const activeCount = hubBotActiveJobCount();
  tabCount.textContent = String(activeCount);
  tabCount.hidden = activeCount === 0;
 }
 const pill = typeof $ === 'function' ? $('hubbotJobsRuntimePill') : null;
 if (pill) {
  const badgeInfo = hubBotRuntimeBadgeInfo(hubBotRuntimeCache);
  pill.className = 'hubbot-job-runtime-pill ' + badgeInfo.className;
  pill.textContent = badgeInfo.label;
 }
 const countersEl = typeof $ === 'function' ? $('hubbotJobsCounters') : null;
 if (countersEl) countersEl.textContent = hubBotJobCountersText(counts);
 const filterHost = typeof $ === 'function' ? $('hubbotJobsFilters') : null;
 if (filterHost && typeof filterHost.querySelectorAll === 'function') {
  for (const btn of filterHost.querySelectorAll('button[data-job-filter]')) {
   btn.setAttribute('aria-pressed', String(btn.dataset.jobFilter === hubBotJobFilter));
  }
 }
 const host = typeof $ === 'function' ? $('hubbotJobList') : null;
 if (!host) return;
 host.replaceChildren();
 const buildRefreshCta = (ariaKo, ariaEn) => {
  const cta = el('button', 'primary');
  cta.type = 'button';
  cta.setAttribute('aria-label', t(ariaKo, ariaEn));
  cta.append(createKubaiIcon('refresh', { size: 'sm' }), el('span', 'kub-lbl', t('새로고침', 'Refresh')));
  cta.addEventListener('click', () => { void loadHubBotJobs(true); });
  return cta;
 };
 if (!hubBotJobsAvailable) {
  const empty = el('div', 'hubbot-ops-empty');
  empty.append(el('p', 'hubbot-jobs-empty-title', t('백그라운드 작업을 지원하지 않는 허브입니다.', 'Background jobs are not supported on this hub.')));
  empty.append(el('p', 'hubbot-jobs-empty-body', t('연결된 허브를 최신 버전으로 업데이트하면 백그라운드 작업 목록과 중간 지시 기능을 사용할 수 있습니다.', 'Update the connected hub to view background jobs and send mid-flight steering instructions.')));
  empty.append(buildRefreshCta('백그라운드 작업 다시 확인', 'Retry loading background jobs'));
  host.append(empty);
  return;
 }
 const runtimeMode = hubBotRuntimeCache ? hubBotRuntimeCache.runtime : 'bun';
 if (runtimeMode !== 'rust' && !hubBotJobsCache.length) {
  const empty = el('div', 'hubbot-ops-empty');
  empty.append(el('p', 'hubbot-jobs-empty-title', t('현재 Bun 런타임으로 실행 중입니다.', 'Running on the Bun runtime.')));
  empty.append(el('p', 'hubbot-jobs-empty-body', t('Rust 사이드카 런타임(HUBBOT_RUNTIME=rust)이 활성화되지 않아 백그라운드 작업 풀이 대기 상태입니다.', 'The background job pool is inactive until the Rust sidecar runtime (HUBBOT_RUNTIME=rust) is enabled.')));
  empty.append(buildRefreshCta('런타임 및 작업 상태 새로고침', 'Refresh runtime and job status'));
  host.append(empty);
  return;
 }
 if (!hubBotJobsCache.length) {
  const empty = el('div', 'hubbot-ops-empty');
  empty.append(el('p', 'hubbot-jobs-empty-title', t('진행 중인 백그라운드 작업이 없어요.', 'No background jobs yet.')));
  empty.append(el('p', 'hubbot-jobs-empty-body', t('허브봇 채팅에서 긴 작업을 맡기면 여기에 실시간으로 표시됩니다.', 'Assign a long-running task in HubBot chat and it will appear here in real time.')));
  empty.append(buildRefreshCta('백그라운드 작업 새로고침', 'Refresh background jobs'));
  host.append(empty);
  return;
 }
 const visibleJobs = filterHubBotJobs(hubBotJobsCache, hubBotJobFilter);
 if (!visibleJobs.length) {
  const empty = el('div', 'hubbot-ops-empty');
  empty.append(el('p', 'hubbot-jobs-empty-title', t('선택한 상태의 작업이 없습니다.', 'No jobs match this filter.')));
  empty.append(el('p', 'hubbot-jobs-empty-body', t('전체 필터로 돌아가면 모든 백그라운드 작업을 확인할 수 있습니다.', 'Switch back to All to inspect every recorded background job.')));
  const resetBtn = el('button', 'primary');
  resetBtn.type = 'button';
  resetBtn.setAttribute('aria-label', t('전체 작업 보기', 'Show all jobs'));
  resetBtn.textContent = t('전체 보기', 'Show all');
  resetBtn.addEventListener('click', () => setHubBotJobFilter('all'));
  empty.append(resetBtn);
  host.append(empty);
  return;
 }
 for (const job of visibleJobs) {
  const active = isHubBotJobActive(job);
  const item = el('div', 'hubbot-ops-item' + (active ? '' : ' is-inactive'));
  item.setAttribute('role', 'listitem');
  const head = el('div', 'hubbot-ops-head');
  head.append(el('span', 'hubbot-ops-name', job.title || clipText(job.prompt, 48) || ('#' + job.id)));
  const badges = el('div', 'hubbot-ops-badges');
  badges.append(el('span', 'hubbot-ops-badge st-' + job.status, hubBotJobStatusLabel(job.status)));
  badges.append(el('span', 'hubbot-ops-badge is-muted', hubBotJobKindLabel(job.kind)));
  if (job.batch_id) badges.append(el('span', 'hubbot-ops-badge hubbot-job-batch', t('배치 ' + job.batch_id, 'Batch ' + job.batch_id)));
  head.append(badges);
  item.append(head);
  const meta = el('div', 'hubbot-job-meta');
  meta.append(el('span', '', '#' + job.id));
  const timeText = hubBotJobTimeLine(job);
  if (timeText) meta.append(el('span', 'hubbot-job-time', timeText));
  if (job.room_id) meta.append(el('span', '', job.room_id));
  item.append(meta);
  const receiptText = job.receipt ? formatUsageReceiptBadge(job.receipt, lang !== 'en') : '';
  if (receiptText) item.append(el('p', 'hubbot-usage-receipt', receiptText));
  if ((job.status === 'running' || job.status === 'waiting') && job.progress_detail) {
   item.append(el('p', 'hubbot-job-detail', job.progress_detail));
  } else if (job.status === 'completed' && job.result_summary) {
   item.append(el('p', 'hubbot-job-detail', job.result_summary));
  } else if (job.prompt) {
   item.append(el('p', 'hubbot-ops-rule', clipText(job.prompt, 180)));
  }
  if (job.error) item.append(el('p', 'hubbot-job-error', job.error));
  if (Array.isArray(job.steering_notes) && job.steering_notes.length) {
   const latestNote = job.steering_notes[job.steering_notes.length - 1];
   item.append(el('p', 'hubbot-job-notes', t(
    '중간 지시 ' + job.steering_notes.length + '건 · 최근: ' + clipText(latestNote, 100),
    job.steering_notes.length + ' steering note(s) · Latest: ' + clipText(latestNote, 100)
   )));
  }
  if (active) {
   const safeKey = String(job.id).replace(/[^A-Za-z0-9_-]/g, '_');
   const inputId = 'hubbotJobSteer_' + safeKey;
   const errId = 'hubbotJobErr_' + safeKey;
   const existingErr = text(hubBotJobErrors[job.id]).trim();
   const steerRow = el('div', 'hubbot-job-steer');
   const steerLabel = document.createElement('label');
   steerLabel.className = 'sr-only';
   steerLabel.htmlFor = inputId;
   steerLabel.textContent = t((job.title || '#' + job.id) + ' 중간 지시 입력', 'Steering instruction for ' + (job.title || '#' + job.id));
   const steerInput = document.createElement('input');
   steerInput.type = 'text';
   steerInput.id = inputId;
   steerInput.className = 'hubbot-job-steer-input';
   steerInput.autocomplete = 'off';
   steerInput.maxLength = 500;
   steerInput.value = text(hubBotJobSteerDrafts[job.id]);
   steerInput.placeholder = t('진행 중인 작업에 중간 지시 입력…', 'Send a mid-flight steering note…');
   steerInput.setAttribute('aria-label', t((job.title || '#' + job.id) + ' 중간 지시', 'Steer ' + (job.title || '#' + job.id)));
   steerInput.setAttribute('aria-describedby', errId);
   if (existingErr) steerInput.setAttribute('aria-invalid', 'true');
   const steerBtn = el('button', 'primary');
   steerBtn.type = 'button';
   steerBtn.setAttribute('aria-label', t((job.title || '#' + job.id) + ' 중간 지시 전송', 'Send steer to ' + (job.title || '#' + job.id)));
   steerBtn.append(createKubaiIcon('reply', { size: 'sm' }), el('span', 'kub-lbl', t('지시 전송', 'Send steer')));
   const cancelBtn = el('button', 'danger');
   cancelBtn.type = 'button';
   cancelBtn.setAttribute('aria-label', t((job.title || '#' + job.id) + ' 작업 취소', 'Cancel job ' + (job.title || '#' + job.id)));
   cancelBtn.append(createKubaiIcon('stop', { size: 'sm' }), el('span', 'kub-lbl', t('취소', 'Cancel')));
   const errNode = el('p', 'hubbot-job-inline-err', existingErr);
   errNode.id = errId;
   errNode.setAttribute('role', 'alert');
   errNode.setAttribute('aria-live', 'polite');
   errNode.hidden = !existingErr;
   steerInput.addEventListener('input', () => {
    hubBotJobSteerDrafts[job.id] = steerInput.value;
    if (hubBotJobErrors[job.id]) {
     delete hubBotJobErrors[job.id];
     errNode.textContent = '';
     errNode.hidden = true;
     steerInput.removeAttribute('aria-invalid');
    }
   });
   steerInput.addEventListener('keydown', event => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    void steerHubBotJob(job, steerInput.value, { inputNode: steerInput, buttonNode: steerBtn, errorNode: errNode });
   });
   steerBtn.addEventListener('click', () => {
    void steerHubBotJob(job, steerInput.value, { inputNode: steerInput, buttonNode: steerBtn, errorNode: errNode });
   });
   cancelBtn.addEventListener('click', () => {
    void cancelHubBotJob(job, { buttonNode: cancelBtn, errorNode: errNode });
   });
   steerRow.append(steerLabel, steerInput, steerBtn, cancelBtn);
   item.append(steerRow, errNode);
  }
  host.append(item);
 }
}
/* HUBBOT_JOBS_END */
function renderHubBotApiProviderOptions() {
 const sel = $('hubbotApiProvider');
 if (!sel) return;
 const previous = text(sel.value).trim() || text((hubBotConfigCache || {}).provider).trim();
 const providers = hubBotProviderCatalog(hubBotConfigCache);
 sel.replaceChildren();
 for (const provider of providers) {
  const option = document.createElement('option');
  option.value = provider.id;
  option.textContent = provider.label || provider.id;
  sel.appendChild(option);
 }
 if (previous && !Array.from(sel.options).some(option => option.value === previous)) {
  const option = document.createElement('option');
  option.value = previous;
  option.textContent = previous;
  sel.appendChild(option);
 }
 if (previous && Array.from(sel.options).some(option => option.value === previous)) sel.value = previous;
}
function applyHubBotProviderDefaults() {
 const sel = $('hubbotApiProvider');
 if (!sel) return;
 const def = hubBotProviderDefaultsFor(hubBotConfigCache, sel.value);
 if (!def) return;
 const base = $('hubbotApiBaseUrl'), model = $('hubbotApiModel');
 if (base) base.value = def.baseUrl;
 if (model) model.value = def.model;
}
function applyHubBotProviderPreset(providerId) {
 if (typeof markHubBotOauthDirty === 'function') markHubBotOauthDirty();
 const def = hubBotProviderDefaultsFor(hubBotConfigCache, providerId);
 if (!def) return;
 if ($('hubbotOauthBaseUrl')) $('hubbotOauthBaseUrl').value = def.baseUrl;
 if ($('hubbotOauthModel')) $('hubbotOauthModel').value = def.model;
 if ($('hubbotOauthToken')) $('hubbotOauthToken').value = '';
 const tokenInput = $('hubbotOauthToken');
 if (tokenInput && typeof tokenInput.focus === 'function') tokenInput.focus();
 setHubBotSettingsStatus(t('ocx 게이트웨이 기본값을 채웠습니다. 실행 중인 ocx Base URL과 토큰을 확인하세요.', 'Filled the ocx gateway defaults. Check the running ocx base URL and token.'), 'success');
}

if ($('ktmHubBotSettingsBtn')) $('ktmHubBotSettingsBtn').addEventListener('click', () => {
 void openHubBotSettingsDialog($('ktmHubBotSettingsBtn'));
});
if ($('onboardingHubBotBtn')) $('onboardingHubBotBtn').addEventListener('click', () => openHubBotRoom());
if ($('hubbotSettingsCloseX')) $('hubbotSettingsCloseX').addEventListener('click', closeHubBotSettingsDialog);
if ($('hubbotCloseBtn')) $('hubbotCloseBtn').addEventListener('click', closeHubBotSettingsDialog);
if ($('hubbotSettingsDialog')) {
 $('hubbotSettingsDialog').addEventListener('click', event => { if (event.target === $('hubbotSettingsDialog')) closeHubBotSettingsDialog(); });
 $('hubbotSettingsDialog').addEventListener('cancel', () => { stopHubBotAuthPolling(); if (typeof hubBotOnProviderDialogClosed === 'function') hubBotOnProviderDialogClosed(); });
 $('hubbotSettingsDialog').addEventListener('close', () => {
  stopHubBotAuthPolling();
  if (typeof hubBotOnProviderDialogClosed === 'function') hubBotOnProviderDialogClosed();
  hubBotAuthFlow = null;
  setHubBotAuthStatus('', 'success');
  const focusTarget = hubBotSettingsReturnFocus;
  hubBotSettingsReturnFocus = null;
  if (focusTarget && typeof focusTarget.focus === 'function' && document.contains(focusTarget)) focusTarget.focus();
 });
}
// Roving focus walks the visible [role=tab] buttons in DOM order. The hidden
// #hubbotTabKey stays in the DOM for panel wiring but is never a stop, so
// Left/Right step 제공자 -> 모델 설정 -> 운영 동작 -> ...
function hubBotRovableTabs() {
 const list = Array.from(document.querySelectorAll('.hubbot-tabs [role="tab"]'));
 return list.filter(tab => {
  if (tab.hidden) return false;
  if (tab.getAttribute('aria-hidden') === 'true') return false;
  return tab.getClientRects().length > 0;
 });
}
for (const id of HUBBOT_TAB_IDS) {
 const tab = $(id);
 if (!tab) continue;
 tab.addEventListener('click', () => activateHubBotTab(id, false));
 tab.addEventListener('keydown', event => {
  if (!['ArrowRight', 'ArrowLeft', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) return;
  event.preventDefault();
  const tabs = hubBotRovableTabs();
  if (!tabs.length) return;
  const current = tabs.indexOf(tab);
  const nextIdx = hubBotNextTabIndex(current < 0 ? 0 : current, event.key, tabs.length);
  const next = tabs[nextIdx];
  if (next && next.id) activateHubBotTab(next.id, true);
 });
}
if ($('hubbotSettingsForm')) $('hubbotSettingsForm').addEventListener('submit', event => {
 event.preventDefault();
 const dlg = $('hubbotSettingsDialog');
 const footerMode = dlg && dlg.dataset ? dlg.dataset.footerMode : '';
 if (footerMode === 'master' || footerMode === 'detail-sub') return;
 void saveHubBotConfig();
});
if ($('hubbotDetectTimezoneBtn')) $('hubbotDetectTimezoneBtn').addEventListener('click', () => {
 const input = $('hubbotUserTimezone');
 if (!input) return;
 try {
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  if (zone) input.value = text(zone).trim();
 } catch {}
});
if ($('hubbotTestBtn')) $('hubbotTestBtn').addEventListener('click', () => { void testHubBotConnection(); });
if ($('hubbotDecisionMode')) $('hubbotDecisionMode').addEventListener('change', syncHubBotDecisionModeUi);
if ($('hubbotDecisionProvider')) $('hubbotDecisionProvider').addEventListener('change', applyHubBotDecisionProviderDefaults);
if ($('hubbotDecisionTestBtn')) $('hubbotDecisionTestBtn').addEventListener('click', () => { void testHubBotDecision(); });
if ($('hubbotDecisionThreshold')) $('hubbotDecisionThreshold').addEventListener('change', () => {
 const input = $('hubbotDecisionThreshold');
 if (input) input.value = hubBotDecisionThreshold(input.value).toFixed(2);
});
if ($('hubbotResetBtn')) $('hubbotResetBtn').addEventListener('click', () => { void resetHubBotConfig(); });
if ($('hubbotApiProvider')) $('hubbotApiProvider').addEventListener('change', applyHubBotProviderDefaults);
if ($('hubbotAuthSubmitCodeBtn')) $('hubbotAuthSubmitCodeBtn').addEventListener('click', () => { void submitHubBotAuthCode(); });
if ($('hubbotAuthCancelBtn')) $('hubbotAuthCancelBtn').addEventListener('click', () => { void cancelHubBotAuth(); });
if ($('hubbotAuthSignOutBtn')) $('hubbotAuthSignOutBtn').addEventListener('click', () => { void signOutHubBotAuth(); });
if ($('hubbotAuthCopyCodeBtn')) $('hubbotAuthCopyCodeBtn').addEventListener('click', async () => {
 const code = hubBotAuthFlow ? text(hubBotAuthFlow.user_code).trim() : '';
 if (!code) return;
 try { await navigator.clipboard.writeText(code); showToast(t('인증 코드를 복사했습니다.', 'Authorization code copied.'), 'success'); } catch {}
});
if ($('hubbotNeedsYouScanBtn')) $('hubbotNeedsYouScanBtn').addEventListener('click', () => { void scanHubBotWatchdog(); });
if ($('hubbotNeedsYouApprovalJumpBtn')) $('hubbotNeedsYouApprovalJumpBtn').addEventListener('click', () => {
 let item = null;
 const cachedItems = (hubBotBriefingCache && Array.isArray(hubBotBriefingCache.pending_approval_items)) ? hubBotBriefingCache.pending_approval_items : [];
 item = cachedItems.length ? cachedItems[0] : null;
 if (!item && displayed && Array.isArray(displayed.approvals)) {
  const fallback = displayed.approvals.find(a => a && a.status === 'pending') || null;
  if (fallback) {
   item = {
    room_id: text(fallback.room_id || fallback.source_room_id).trim(),
    source_room_id: text(fallback.source_room_id).trim(),
    peer_id: text(fallback.peer_id || fallback.requester_id).trim(),
    requester_id: text(fallback.requester_id).trim(),
   };
  }
 }
 if (!item) return;
 const peerId = text(item.peer_id).trim();
 const requesterId = text(item.requester_id).trim();
 const targetRoom = text(item.room_id).trim() || text(item.source_room_id).trim() || (peerId ? 'direct:' + peerId : (requesterId ? 'direct:' + requesterId : 'all'));
 openMessengerRoom(targetRoom);
});
if ($('hubbotNeedsYouMemBtn')) $('hubbotNeedsYouMemBtn').addEventListener('click', () => { void openHubBotSettingsDialog($('hubbotNeedsYouMemBtn'), 'hubbotTabMemories'); });
if ($('hubbotNeedsYouMissionBtn')) $('hubbotNeedsYouMissionBtn').addEventListener('click', () => { void openHubBotSettingsDialog($('hubbotNeedsYouMissionBtn'), 'hubbotTabMissions'); });
if ($('hubbotNeedsYouToggle')) $('hubbotNeedsYouToggle').addEventListener('click', () => {
 const bar = $('hubbotNeedsYouBar');
 if (!bar) return;
 bar.classList.toggle('is-collapsed');
 renderHubBotNeedsYouBar();
});
if ($('hubbotNeedsYouDismissBtn')) $('hubbotNeedsYouDismissBtn').addEventListener('click', () => {
 hubBotNeedsBarDismissed = true;
 try { sessionStorage.setItem(HUBBOT_NEEDS_BAR_SESSION_KEY, '1'); } catch {}
 closeHubBotStalledPopover(false);
 renderHubBotNeedsYouBar();
});
if ($('hubbotNeedsYouStalledBtn')) $('hubbotNeedsYouStalledBtn').addEventListener('click', () => {
 const btn = $('hubbotNeedsYouStalledBtn');
 const pop = $('hubbotStalledPopover');
 if (!btn || !pop) return;
 const willOpen = pop.hidden;
 if (!willOpen) {
  closeHubBotStalledPopover(false);
  return;
 }
 const briefing = normalizeHubBotBriefing(hubBotBriefingCache || {});
 const items = Array.isArray(briefing.stalled_task_items) ? briefing.stalled_task_items : [];
 if (!items.length) {
  closeHubBotStalledPopover(false);
  return;
 }
 renderHubBotStalledPopover(pop, items, hubBotStalledPopoverCallbacks());
 pop.hidden = false;
 btn.setAttribute('aria-expanded', 'true');
});
document.addEventListener('keydown', event => {
 if (event.key !== 'Escape' && event.key !== 'Esc') return;
 const cmdDlg = $('cmdPaletteDialog');
 if (cmdDlg && cmdDlg.open && event.target && typeof cmdDlg.contains === 'function' && cmdDlg.contains(event.target)) return;
 const pop = $('hubbotStalledPopover');
 if (!pop || pop.hidden) return;
 event.preventDefault();
 event.stopPropagation();
 closeHubBotStalledPopover(true);
}, true);
if ($('hubbotMemAddBtn')) $('hubbotMemAddBtn').addEventListener('click', () => { void addHubBotMemory(); });
if ($('hubbotMemNewBtn')) $('hubbotMemNewBtn').addEventListener('click', () => openHubBotMemForm(null));
if ($('hubbotMemFormBackBtn')) $('hubbotMemFormBackBtn').addEventListener('click', () => closeHubBotMemForm());
if ($('hubbotMissionNewBtn')) $('hubbotMissionNewBtn').addEventListener('click', () => openHubBotMissionForm());
if ($('hubbotMissionFormBackBtn')) $('hubbotMissionFormBackBtn').addEventListener('click', () => closeHubBotMissionForm());
if ($('hubbotRoutineNewBtn')) $('hubbotRoutineNewBtn').addEventListener('click', () => openHubBotRoutineForm(null));
if ($('hubbotRoutineFormBackBtn')) $('hubbotRoutineFormBackBtn').addEventListener('click', () => closeHubBotRoutineForm());
if ($('hubbotSeedDefaultGuidelinesBtn')) $('hubbotSeedDefaultGuidelinesBtn').addEventListener('click', () => { void seedHubBotDefaultGuidelines(); });
if ($('hubbotRunDreamBtn')) $('hubbotRunDreamBtn').addEventListener('click', () => { void runHubBotDream(false); });
if ($('hubbotDryRunDreamBtn')) $('hubbotDryRunDreamBtn').addEventListener('click', () => { void runHubBotDream(true); });
if ($('hubbotMemTitle')) $('hubbotMemTitle').addEventListener('keydown', event => {
 if (event.key !== 'Enter') return;
 event.preventDefault();
 void addHubBotMemory();
});
if ($('hubbotMissionPlanBtn')) $('hubbotMissionPlanBtn').addEventListener('click', () => { void planHubBotMission(); });
if ($('hubbotMissionGoal')) $('hubbotMissionGoal').addEventListener('keydown', event => {
 if (event.key !== 'Enter') return;
 event.preventDefault();
 void planHubBotMission();
});
if ($('hubbotRoutineKind')) $('hubbotRoutineKind').addEventListener('change', syncHubBotRoutineKindUi);
if ($('hubbotPrimaryModelProvider')) $('hubbotPrimaryModelProvider').addEventListener('change', () => {
 if (typeof onHubBotPrimaryModelProviderChange === 'function') onHubBotPrimaryModelProviderChange();
});
if ($('hubbotPrimaryModelInput')) $('hubbotPrimaryModelInput').addEventListener('input', () => {
 if (typeof onHubBotPrimaryModelInputChange === 'function') onHubBotPrimaryModelInputChange();
});
if ($('hubbotModelsEditPrimaryBtn')) $('hubbotModelsEditPrimaryBtn').addEventListener('click', () => {
 // Secondary link: open the provider list and land directly on the saved
 // provider's detail so API keys and credentials can be managed.
 const btn = $('hubbotModelsEditPrimaryBtn');
 const providerId = text(btn && btn.dataset ? btn.dataset.primaryProvider : '').trim();
 const cfg = hubBotPlainObject(hubBotConfigCache) || {};
 activateHubBotTab('hubbotTabSub', false);
 if (!providerId) return;
 const rows = typeof hubBotProviderRows === 'function' ? hubBotProviderRows(cfg) : [];
 const row = rows.find(entry => entry.id === providerId);
 if (row && typeof hubBotEnterProviderDetail === 'function') hubBotEnterProviderDetail(row.mode, row.id);
});
if ($('hubbotFrontierProvider')) $('hubbotFrontierProvider').addEventListener('change', () => {
 if (typeof onHubBotFrontierProviderChange === 'function') onHubBotFrontierProviderChange();
});
if ($('hubbotFrontierReasoningGroup')) {
 $('hubbotFrontierReasoningGroup').addEventListener('click', event => {
  const target = event.target;
  const btn = target && typeof target.closest === 'function' ? target.closest('button[data-frontier-effort]') : null;
  if (!btn) return;
  const group = $('hubbotFrontierReasoningGroup');
  if (group) group.dataset.effort = btn.dataset.frontierEffort;
  if (typeof syncHubBotFrontierEffortUi === 'function') syncHubBotFrontierEffortUi();
 });
}
if ($('hubbotRoutineCreateBtn')) $('hubbotRoutineCreateBtn').addEventListener('click', () => { void createHubBotRoutine(); });
if ($('hubbotRoutineTitle')) $('hubbotRoutineTitle').addEventListener('keydown', event => {
 if (event.key !== 'Enter') return;
 event.preventDefault();
 void createHubBotRoutine();
});
if ($('hubbotNeedsYouRoutineBtn')) $('hubbotNeedsYouRoutineBtn').addEventListener('click', () => { if (typeof cqtOpenHubBotTab === 'function') cqtOpenHubBotTab('hubbotTabRoutines'); });
if ($('hubbotNeedsYouJobsBtn')) $('hubbotNeedsYouJobsBtn').addEventListener('click', () => { if (typeof cqtOpenHubBotTab === 'function') cqtOpenHubBotTab('hubbotTabJobs'); });
if ($('hubbotJobsRefreshBtn')) $('hubbotJobsRefreshBtn').addEventListener('click', () => { void loadHubBotJobs(true); });
if ($('hubbotJobsFilters')) {
 for (const btn of $('hubbotJobsFilters').querySelectorAll('button[data-job-filter]')) {
  btn.addEventListener('click', () => setHubBotJobFilter(btn.dataset.jobFilter));
 }
}
syncHubBotRoutineKindUi();
if ($('hubbotStallMinutes')) $('hubbotStallMinutes').addEventListener('change', () => {
 const input = $('hubbotStallMinutes');
 if (input) input.value = String(hubBotClampStallMinutes(input.value));
});

// --- Chat quick tools popover (bell) + header online badge (start) ---
const CQT_POPOVER_ID = 'chatQuickToolsPopover';
const CQT_BELL_ID = 'chatQuickToolsBellBtn';
function cqtIconShapes(name) {
 const shapes = {
  bell: [['path', { d: 'M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9' }], ['path', { d: 'M10.3 21a1.94 1.94 0 0 0 3.4 0' }]],
  apps: [['rect', { x: '3.5', y: '3.5', width: '7', height: '7', rx: '1.6' }], ['rect', { x: '13.5', y: '3.5', width: '7', height: '7', rx: '1.6' }], ['rect', { x: '3.5', y: '13.5', width: '7', height: '7', rx: '1.6' }], ['rect', { x: '13.5', y: '13.5', width: '7', height: '7', rx: '1.6' }]],
  control: [['circle', { cx: '12', cy: '12', r: '3.2' }], ['path', { d: 'M12 3.4v2.2M12 18.4v2.2M4.6 7.9l1.9 1.1M17.5 15l1.9 1.1M4.6 16.1l1.9-1.1M17.5 9l1.9-1.1' }]],
  search: [['circle', { cx: '11', cy: '11', r: '6.5' }], ['path', { d: 'm20 20-4.2-4.2' }]],
  people: [['path', { d: 'M15.5 20.5v-1.8a3.7 3.7 0 0 0-3.7-3.7H6.7A3.7 3.7 0 0 0 3 18.7v1.8' }], ['circle', { cx: '9.2', cy: '7.6', r: '3.4' }], ['path', { d: 'M20.8 20.5v-1.8a3.7 3.7 0 0 0-2.8-3.6M15.6 4.4a3.7 3.7 0 0 1 0 7.1' }]],
  call: [['path', { d: 'M20.5 16.9v2.3a1.9 1.9 0 0 1-2.1 1.9 18.6 18.6 0 0 1-8.1-2.9 18.3 18.3 0 0 1-5.6-5.6A18.6 18.6 0 0 1 1.8 4.1 1.9 1.9 0 0 1 3.7 2h2.3a1.9 1.9 0 0 1 1.9 1.6c.1.9.3 1.7.6 2.5a1.9 1.9 0 0 1-.4 2L7 9.3a15 15 0 0 0 5.6 5.6l1.2-1.1a1.9 1.9 0 0 1 2-.4c.8.3 1.6.5 2.5.6a1.9 1.9 0 0 1 1.6 1.9z' }]],
  speaker: [['path', { d: 'M11 5 6.5 9H3v6h3.5L11 19V5z' }], ['path', { d: 'M15.5 8.5a5 5 0 0 1 0 7' }], ['path', { d: 'M18.8 5.2a10 10 0 0 1 0 13.6' }]],
  refresh: [['path', { d: 'M20.5 11.5a8.5 8.5 0 1 1-2.6-6' }], ['path', { d: 'M20.5 4v4.5H16' }]],
  more: [['circle', { cx: '6', cy: '12', r: '1.4' }], ['circle', { cx: '12', cy: '12', r: '1.4' }], ['circle', { cx: '18', cy: '12', r: '1.4' }]],
 };
 return shapes[name] || shapes.more;
}
function createCqtIcon(name, className) {
 const ns = 'http://www.w3.org/2000/svg';
 const svg = document.createElementNS(ns, 'svg');
 svg.setAttribute('class', className || 'cqt-tool-ico');
 svg.setAttribute('viewBox', '0 0 24 24');
 svg.setAttribute('fill', 'none');
 svg.setAttribute('stroke', 'currentColor');
 svg.setAttribute('stroke-width', '1.75');
 svg.setAttribute('stroke-linecap', 'round');
 svg.setAttribute('stroke-linejoin', 'round');
 svg.setAttribute('aria-hidden', 'true');
 svg.setAttribute('focusable', 'false');
 for (const shape of cqtIconShapes(name)) {
  const node = document.createElementNS(ns, shape[0]);
  for (const key of Object.keys(shape[1])) node.setAttribute(key, shape[1][key]);
  svg.appendChild(node);
 }
 return svg;
}
function cqtOpenHubBotTab(tabId) {
 if (typeof openHubBotSettingsDialog !== 'function') return;
 void openHubBotSettingsDialog($(CQT_BELL_ID), tabId);
}
function cqtClickIfPresent(id) {
 const node = $(id);
 if (!node || typeof node.click !== 'function') return false;
 node.click();
 return true;
}
function cqtOpenPeersPanel() {
 if (!($('panel-peers'))) return;
 if (typeof setInspectorCollapsed === 'function') setInspectorCollapsed(false);
 if (typeof setTab === 'function') setTab('peers');
 $('panel-peers').scrollTop = 0;
}
function cqtRefreshSnapshot() {
 if (typeof refresh !== 'function') return;
 void refresh();
}
function cqtOpenRoomMenu() {
 if (cqtClickIfPresent('ktmRoomMenuBtn')) return;
 cqtClickIfPresent('moreToolsBtn');
}
function chatQuickToolDefs() {
 return [
  { id: 'apps', ko: '앱·모듈', en: 'Apps', icon: 'apps', run: () => cqtOpenHubBotTab('hubbotTabOps') },
  { id: 'control', ko: '설정·제어', en: 'Controls', icon: 'control', run: () => cqtOpenHubBotTab('hubbotTabSub') },
  { id: 'search', ko: '검색', en: 'Search', icon: 'search', run: () => { if (typeof openKtmRoomSearch === 'function') openKtmRoomSearch(); } },
  { id: 'people', ko: '담당자', en: 'People', icon: 'people', run: () => cqtOpenPeersPanel() },
  { id: 'call', ko: '음성 통화', en: 'Voice call', icon: 'call', run: () => cqtClickIfPresent('ktmCallBtn') },
  { id: 'speaker', ko: '소리·스피커', en: 'Sound', icon: 'speaker', run: () => cqtClickIfPresent('ktmAutoReadBtn') },
  { id: 'refresh', ko: '새로고침', en: 'Refresh', icon: 'refresh', run: () => cqtRefreshSnapshot() },
  { id: 'more', ko: '더보기', en: 'More', icon: 'more', run: () => cqtOpenRoomMenu() },
 ];
}
function cqtNeedsCount() {
 try {
  if (typeof hubBotSnapshotNumber === 'function') return Math.max(0, Number(hubBotSnapshotNumber('needs_you_count')) || 0);
 } catch {}
 return 0;
}
function cqtPendingApprovals() {
 const rows = typeof displayed !== 'undefined' && displayed && Array.isArray(displayed.approvals) ? displayed.approvals : [];
 return rows.filter(ap => ap && ap.status === 'pending');
}
function cqtApprovalNeedsInput(ap) {
 return typeof approvalRequiresInput === 'function' && approvalRequiresInput(ap);
}
// A render that comes right after the jump can send the log back to its end.
// Go to the message again then, unless the user has started to move.
function cqtHoldJump(msgId, roomId) {
 const dlg = $('messengerDialog'), log = $('ktmLog');
 if (!dlg || !log) return;
 let checksLeft = 10, jumpsLeft = 3;
 const stop = () => { checksLeft = 0; };
 for (const type of ['wheel', 'touchstart', 'pointerdown', 'keydown']) dlg.addEventListener(type, stop, { once: true, passive: true });
 const check = () => {
  if (checksLeft <= 0 || jumpsLeft <= 0 || !dlg.open || activeRoomId !== roomId) return;
  checksLeft -= 1;
  const bubble = [...log.querySelectorAll('.kt-bubble')].find(node => node.dataset.msgId === String(msgId) || (node.dataset.msgIds || '').split(',').includes(String(msgId)));
  const box = bubble && bubble.getBoundingClientRect(), view = log.getBoundingClientRect();
  if (!box || box.bottom <= view.top || box.top >= view.bottom) {
   jumpsLeft -= 1;
   jumpToUnansweredMessage(msgId, { instant: true });
  }
  setTimeout(check, 300);
 };
 setTimeout(check, 300);
}
// Leads to the approval, never decides it: the room and message that carry its
// card or, when that message cannot be reached, the card in the in-chat sheet.
function cqtOpenApproval(ap) {
 closeChatQuickToolsPopover();
 if (cqtApprovalNeedsInput(ap) && typeof focusApprovalFullCard === 'function') { focusApprovalFullCard(ap); return; }
 const roomId = resolveCanonicalApprovalRoomId(ap) || 'direct:hubbot';
 const msgId = ap.relay_message_id != null ? ap.relay_message_id : ap.source_message_id;
 const shown = $('messengerDialog');
 if (!shown || !shown.open || activeRoomId !== roomId) openMessengerRoom(roomId, { explicitJump: true });
 const openedRoom = activeRoomId;
 let triesLeft = msgId != null ? 8 : 0;
 const reach = () => {
  const dlg = $('messengerDialog');
  if (!dlg || !dlg.open || activeRoomId !== openedRoom) return;
  if (triesLeft > 0) {
   triesLeft -= 1;
   if (jumpToUnansweredMessage(msgId, { instant: true })) cqtHoldJump(msgId, openedRoom);
   else setTimeout(reach, 250);
   return;
  }
  if (typeof focusApprovalFullCard === 'function') focusApprovalFullCard(ap);
 };
 requestAnimationFrame(reach);
}
function cqtOpenAllApprovals() {
 closeChatQuickToolsPopover();
 closeMessengerIfOpenForNav();
 if (typeof jumpToOverviewDecisions === 'function') {
  jumpToOverviewDecisions(document.activeElement);
  return;
 }
 ceoInboxState.lane = 'decide';
 openCeoInboxDrawer();
 renderCeoInbox();
}
function buildCqtApprovalRow(ap) {
 const row = el('button', 'cqt-approval');
 row.type = 'button';
 row.dataset.cqtApproval = text(ap.id);
 const requesterId = text(ap.requester_id || ap.requester_peer_id || ap.from_id);
 const requester = requesterId && typeof displayName === 'function' ? displayName(requesterId, ap.requester_alias) : text(ap.requester_alias);
 const main = el('span', 'cqt-approval-main');
 main.appendChild(el('span', 'cqt-approval-title', text(ap.title || ap.summary).trim() || t('승인 요청', 'Approval request')));
 if (requester) main.appendChild(el('span', 'cqt-approval-by', requester));
 row.append(main, el('span', 'cqt-approval-open', cqtApprovalNeedsInput(ap) ? t('입력하기', 'Fill in') : t('열기', 'Open')));
 row.addEventListener('click', () => cqtOpenApproval(ap));
 return row;
}
const CQT_APPROVAL_ROWS = 2;
function buildChatQuickToolsPopover(needsCount, approvals = cqtPendingApprovals()) {
 const count = Math.max(0, Number(needsCount) || 0, approvals.length);
 const body = el('div', 'cqt-body');
 const needs = el('div', count > 0 ? 'cqt-needs' : 'cqt-needs is-clear');
 const needsTitle = el('div', 'cqt-needs-title');
 needsTitle.appendChild(createCqtIcon('bell', 'cqt-needs-ico'));
 needsTitle.appendChild(el('span', 'cqt-needs-title-lbl', count > 0 ? t('확인 필요 ' + count + '건', count + ' need you') : t('확인 필요 0건', 'Nothing needs you')));
 needs.appendChild(needsTitle);
 if (approvals.length) {
  for (const ap of approvals.slice(0, CQT_APPROVAL_ROWS)) needs.appendChild(buildCqtApprovalRow(ap));
  const rest = approvals.length - CQT_APPROVAL_ROWS;
  if (rest > 0) {
   const moreBtn = el('button', 'cqt-approval-more', t('승인 ' + rest + '건 더 보기', rest + ' more approvals'));
   moreBtn.type = 'button';
   moreBtn.addEventListener('click', cqtOpenAllApprovals);
   needs.appendChild(moreBtn);
  }
 } else {
  needs.appendChild(el('p', 'cqt-needs-sub', count > 0
   ? t('승인·멈춤 작업이 기다리고 있습니다.', 'Approvals and stalled tasks are waiting.')
   : t('지금 확인하실 일이 없습니다.', 'Nothing needs you right now.')));
 }
 const needsLinks = el('div', 'cqt-needs-links');
 const scanBtn = el('button', 'cqt-needs-link', t('지금 점검', 'Scan now'));
 scanBtn.type = 'button';
 scanBtn.addEventListener('click', () => { closeChatQuickToolsPopover(); void scanHubBotWatchdog(); });
 const rulesBtn = el('button', 'cqt-needs-link', t('규칙·미션', 'Rules · Missions'));
 rulesBtn.type = 'button';
 rulesBtn.addEventListener('click', () => { closeChatQuickToolsPopover(); cqtOpenHubBotTab('hubbotTabMemories'); });
 needsLinks.append(scanBtn, rulesBtn);
 needs.appendChild(needsLinks);
 body.appendChild(needs);
 body.appendChild(el('div', 'cqt-sec-title', t('빠른 도구', 'Quick tools')));
 const grid = el('div', 'cqt-grid');
 for (const def of chatQuickToolDefs()) {
  const tool = el('button', 'cqt-tool');
  tool.type = 'button';
  tool.dataset.cqtTool = def.id;
  tool.setAttribute('aria-label', t(def.ko, def.en));
  tool.appendChild(createCqtIcon(def.icon, 'cqt-tool-ico'));
  tool.appendChild(el('span', 'cqt-tool-lbl', t(def.ko, def.en)));
  tool.addEventListener('click', () => {
   closeChatQuickToolsPopover();
   if (typeof def.run === 'function') def.run();
  });
  grid.appendChild(tool);
 }
 body.appendChild(grid);
 const foot = el('button', 'cqt-foot');
 foot.type = 'button';
 foot.dataset.cqtAction = 'settings';
 foot.appendChild(el('span', 'cqt-foot-lbl', t('알림 및 도구 설정', 'Notification & tool settings')));
 foot.appendChild(el('span', 'cqt-foot-chev', '>'));
 foot.addEventListener('click', () => { closeChatQuickToolsPopover(); cqtOpenHubBotTab('hubbotTabSub'); });
 body.appendChild(foot);
 return body;
}
function positionChatQuickToolsPopover() {
 const pop = $(CQT_POPOVER_ID), bell = $(CQT_BELL_ID);
 const host = pop ? pop.parentElement : null;
 if (!pop || !bell || !host) return;
 if (typeof bell.getBoundingClientRect !== 'function' || typeof host.getBoundingClientRect !== 'function') return;
 const bellRect = bell.getBoundingClientRect();
 const hostRect = host.getBoundingClientRect();
 if (!bellRect || !hostRect) return;
 const top = Math.round(bellRect.bottom - hostRect.top + 6);
 pop.style.top = (top > 0 ? top : 52) + 'px';
 if (hostRect.width > 0 && hostRect.width <= 520) {
  pop.style.left = '';
  pop.style.right = '';
  return;
 }
 const width = pop.offsetWidth || 0;
 if (width > 0 && hostRect.width > 0) {
  const maxLeft = Math.max(8, hostRect.width - width - 8);
  const left = Math.round(Math.min(Math.max(8, bellRect.right - hostRect.left - width), maxLeft));
  pop.style.left = left + 'px';
  pop.style.right = 'auto';
 }
}
function cqtBellDotShouldShow() {
 if (cqtNeedsCount() > 0 || cqtPendingApprovals().length) return true;
 try {
  if (typeof firstUnreadRoomId === 'function' && firstUnreadRoomId()) return true;
 } catch {}
 return false;
}
function syncChatQuickToolsBellDot() {
 const dot = document.querySelector('#' + CQT_BELL_ID + ' .cqt-bell-dot');
 if (!dot) return;
 dot.hidden = !cqtBellDotShouldShow();
}
function openChatQuickToolsPopover() {
 const pop = $(CQT_POPOVER_ID), bell = $(CQT_BELL_ID);
 if (!pop) return;
 pop.replaceChildren(buildChatQuickToolsPopover(cqtNeedsCount()));
 pop.hidden = false;
 if (bell) bell.setAttribute('aria-expanded', 'true');
 positionChatQuickToolsPopover();
 syncChatQuickToolsBellDot();
 const firstLink = pop.querySelector('.cqt-approval') || pop.querySelector('.cqt-needs-link');
 if (firstLink && typeof firstLink.focus === 'function') firstLink.focus({ preventScroll: true });
}
function closeChatQuickToolsPopover(restoreFocus = false) {
 const pop = $(CQT_POPOVER_ID), bell = $(CQT_BELL_ID);
 if (!pop || pop.hidden) return;
 pop.hidden = true;
 if (bell) {
  bell.setAttribute('aria-expanded', 'false');
  if (restoreFocus && typeof bell.focus === 'function') bell.focus({ preventScroll: true });
 }
}
function toggleChatQuickToolsPopover() {
 const pop = $(CQT_POPOVER_ID);
 if (!pop) return;
 if (pop.hidden) openChatQuickToolsPopover();
 else closeChatQuickToolsPopover(true);
}
function wireChatQuickToolsBell() {
 const badge = $('ktmHeadOnlineBadge');
 if (badge) {
  const onlineLabel = t('온라인', 'Online');
  badge.setAttribute('aria-label', onlineLabel);
  badge.title = onlineLabel;
 }
 const bell = $(CQT_BELL_ID);
 if (bell) {
  bell.setAttribute('aria-label', t('알림 및 빠른 도구', 'Notifications & quick tools'));
  bell.title = t('알림 및 빠른 도구', 'Notifications & quick tools');
  bell.addEventListener('click', event => {
   event.stopPropagation();
   toggleChatQuickToolsPopover();
  });
 }
 const pop = $(CQT_POPOVER_ID);
 if (pop) pop.addEventListener('click', event => event.stopPropagation());
 document.addEventListener('click', event => {
  const panel = $(CQT_POPOVER_ID);
  if (!panel || panel.hidden) return;
  const target = event.target;
  if (!target || typeof target.closest !== 'function') return;
  if (target.closest('#' + CQT_POPOVER_ID) || target.closest('#' + CQT_BELL_ID)) return;
  closeChatQuickToolsPopover();
 });
 document.addEventListener('keydown', event => {
  if (event.key !== 'Escape' && event.key !== 'Esc') return;
  const panel = $(CQT_POPOVER_ID);
  if (!panel || panel.hidden) return;
  event.preventDefault();
  closeChatQuickToolsPopover(true);
 });
 window.addEventListener('resize', () => {
  const panel = $(CQT_POPOVER_ID);
  if (panel && !panel.hidden) positionChatQuickToolsPopover();
 });
 syncChatQuickToolsBellDot();
}
// --- Chat quick tools popover (bell) + header online badge (end) ---
wireChatQuickToolsBell();
wireChatVisualLightbox();

function workspaceSurfaceHashPresent() {
 const hash = location.hash || '';
 return /^#room=.+/.test(hash) || /^#board(?:\?|$)/.test(hash) || /^#schedule(?:\?|$)/.test(hash) || /^#object=/.test(hash);
}
function readWorkspaceLastView() {
 try { return localStorage.getItem('peers_bridge.lastView') || ''; } catch { return ''; }
}
function initialMessengerLandingRoom() {
 const hb = typeof hubBotSnapshot === 'function' ? hubBotSnapshot() : null;
 const hubRoom = hb && typeof HUBBOT_ROOM_ID === 'string' ? HUBBOT_ROOM_ID : '';
 return firstUnreadRoomId() || hubRoom || activeRoomId || 'all';
}
function scheduleInitialMessengerLanding(attempt = 0) {
 workspaceAutoOpenLater(() => {
  if (workspaceSurfaceHashPresent() || boardOpen || scheduleOpen) return;
  if (document.body && document.body.classList.contains('overview-mode') && !isStandalonePwa()) return;
  if (!displayed) {
   if (bootstrapInFlight && attempt < 40) scheduleInitialMessengerLanding(attempt + 1);
   return;
  }
  if (botPeers().length < 1) return;
  if (readWorkspaceLastView() === 'topology') return;
  const dlg = $('messengerDialog');
  if (!dlg || dlg.open) return;
  openMessengerRoom(initialMessengerLandingRoom());
 }, attempt > 0 ? 250 : 550);
}

hydrateKubaiIconSlots(document);
getScheduleState();
setBoardMode(boardOpen, false);
if (scheduleOpen && typeof setScheduleMode === 'function') setScheduleMode(true, false);
applyStaticLang();
renderTopology(); bootstrap();
initPwaAndPush();
setTimeout(() => { void checkHubUpdates(false); void loadVoiceConfig(); void loadTelephonyConfig({ silent: true }); }, 1200);
if (/^#room=.+/.test(location.hash || '')) {
 workspaceAutoOpenLater(() => openUrlTargetFromPush(location.href), 600);
} else if (isStandalonePwa() && !boardOpen && !scheduleOpen && window.innerWidth <= 760) {
 // When launched as an installed mobile PWA on /dashboard, land directly in Messenger.
 scheduleInitialMessengerLanding();
} else if (!workspaceSurfaceHashPresent()) {
 scheduleInitialMessengerLanding();
}
