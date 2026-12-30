// "회사": goals, result numbers and rounds (broker/company.ts), beside the reports
// in the HubBot room. What moved comes first; how much was done is only a side note.
const HUBBOT_COMPANY_WINDOWS = Object.freeze([
 { id: 'now', ko: '지금 값', en: 'Current value' },
 { id: 'total', ko: '모두 더한 값 (한 주에 늘어난 만큼으로 봄)', en: 'Running total (judged by its weekly pace)' },
 { id: 'day', ko: '하루', en: 'One day' },
 { id: '7d', ko: '최근 7일', en: 'Last 7 days' },
 { id: '28d', ko: '최근 28일', en: 'Last 28 days' },
]);
const HUBBOT_COMPANY_TONES = Object.freeze({ moved: 'success', worse: 'danger', flat: 'review', unread: 'review', not_done: 'neutral', answered: 'success', dropped: 'neutral' });
const HUBBOT_COMPANY_VERDICTS = Object.freeze({ keep: ['이어 감', 'Keep going'], change: ['방법을 바꿈', 'Change the way'], stop: ['그만둠', 'Stop'] });
const hubBotCompany = { open: false, data: null, error: '', editing: null, returnFocus: null };

function hbcNumber(measure, value) {
 return value === null || value === undefined ? t('못 잼', 'Not measured') : Number(value).toLocaleString() + text(measure.unit_label);
}
function hbcDay(value) {
 const ms = Date.parse(value);
 return Number.isFinite(ms) ? new Date(ms).toLocaleDateString(lang === 'en' ? 'en-US' : 'ko-KR', { month: 'short', day: 'numeric' }) : '';
}
/** One measure in words: where it stands, where the round began, where it should get to. */
function hbcMeasureLine(measure) {
 const now = measure.now || {}, before = measure.before && measure.before.value;
 const parts = [hbcNumber(measure, now.value)];
 if (before !== null && before !== undefined && before !== now.value) parts.push(t('회차 시작 ', 'round began at ') + hbcNumber(measure, before));
 if (measure.target !== null && measure.target !== undefined) {
  parts.push(t('목표 ', 'target ') + hbcNumber(measure, measure.target) + (measure.target_by ? ' · ' + measure.target_by : '') + (measure.target_state === 'confirmed' ? '' : t(' (제안)', ' (proposed)')));
 }
 return parts.join(' → ') + (measure.reached ? t(' · 목표에 닿음', ' · target reached') : '');
}
function hbcMeasure(measure) {
 const row = el('div', 'hbc-measure' + (measure.kind === 'activity' ? ' is-activity' : ''));
 row.append(el('span', 'hbc-measure-name', measure.name), el('span', 'hbc-measure-value', hbcMeasureLine(measure)));
 const last = (measure.readings || []).at(-1);
 const why = last && last.value === null ? t('못 잰 까닭: ', 'Why not: ') + last.note : '';
 row.append(el('span', 'hbc-note', [
  measure.now && measure.now.at ? hbcDay(measure.now.at) + t('에 잼', ' reading') : t('아직 잰 적 없음', 'No reading yet'),
  t('재는 곳: ', 'Read by ') + text(measure.reader), measure.window === '28d' ? t('28일 합계라 회차보다 앞선 날도 섞임', 'A 28-day sum still holds days from before the round') : '', measure.self_read ? t('일한 봇이 직접 잼', 'read by the bot that does the work') : '', why,
 ].filter(Boolean).join(' · ')));
 return row;
}
function hbcBet(bet, measures) {
 const item = el('li', 'hbc-bet'), measure = measures.find(row => row.id === bet.measure_id);
 const head = el('div', 'hbc-bet-head');
 head.append(el('span', 'hbr-badge', text(bet.kind_label)), el('span', 'hbc-bet-title', text(bet.title)));
 if (bet.outcome) head.append(el('span', 'hbr-badge is-' + (HUBBOT_COMPANY_TONES[bet.outcome] || 'neutral'), text(bet.outcome_label)));
 else if (bet.held) head.append(el('span', 'hbr-badge is-review', t('승인 기다림', 'Waits for you')));
 item.append(head);
 if (measure) {
  const moved = bet.before === undefined ? '' : ' (' + hbcNumber(measure, bet.before) + ' → ' + hbcNumber(measure, bet.after) + ')';
  item.append(el('p', 'hbc-note', text(bet.bot) + ' · ' + measure.name + (bet.shows_by ? t(' 결과는 ', ' result shows ') + bet.shows_by : ' ' + (bet.expect > 0 ? '+' : '') + bet.expect + text(measure.unit_label) + t(' 기대', ' expected')) + moved));
 }
 return item;
}
function hbcRound(cycle, measures, label) {
 const box = el('section', 'hbc-round');
 box.append(el('h4', 'hbc-round-title', label));
 const line = (name, value) => { if (text(value).trim()) { const row = el('p', 'hbc-line'); row.append(el('b', '', name + ' '), document.createTextNode(text(value))); box.append(row); } };
 line(t('상황', 'Where it stands'), cycle.situation);
 line(t('까닭', 'Why'), cycle.because);
 line(t('바꾼 것', 'What changed'), cycle.changed);
 const bets = el('ul', 'hbc-bets');
 bets.append(...(cycle.bets || []).map(bet => hbcBet(bet, measures)));
 box.append(bets);
 line(t('배운 것', 'Learned'), cycle.learned);
 return box;
}
function hbcUnit(unit, over) {
 const card = el('article', 'hbc-unit');
 const head = el('div', 'hbc-unit-head');
 const name = el('h3', 'hbc-unit-name', unit.name);
 const edit = el('button', 'hbr-tool-btn', t('고치기', 'Edit'));
 edit.type = 'button';
 edit.id = 'hbcEdit' + unit.id;
 edit.setAttribute('aria-label', unit.name + ' ' + t('고치기', 'edit'));
 edit.addEventListener('click', () => { hbcEdit(unit); });
 head.append(name, edit);
 card.append(head, el('p', 'hbc-goal', unit.goal || t('아직 목표가 없습니다.', 'No goal yet.')));
 if (over) card.append(el('p', 'hbc-note', over));
 if (unit.roles && unit.roles.length) card.append(el('p', 'hbc-note', unit.roles.map(row => row.role + ': ' + row.bot).join(' · ')));
 const measures = unit.measures || [];
 card.append(...measures.filter(row => row.kind === 'result').map(hbcMeasure));
 const activity = measures.filter(row => row.kind === 'activity');
 if (activity.length) {
  const more = el('details', 'hbc-more');
  more.append(el('summary', '', t('참고: 한 일의 양 (평가에는 쓰지 않음)', 'For reference: how much was done (not used to judge)')), ...activity.map(hbcMeasure));
  card.append(more);
 }
 if (unit.cycle) card.append(hbcRound(unit.cycle, measures, unit.cycle.no + t('회차 진행 중 · 평가 ', ' · running, review ') + hbcDay(unit.cycle.review_at)));
 else if (unit.draft) card.append(hbcRound(unit.draft, measures, t('허브봇이 세워 본 계획 (아직 시작하지 않음)', 'A plan HubBot tried out (not started)')));
 else if (measures.some(row => row.kind === 'result') && measures.every(row => row.kind !== 'result' || row.reached)) card.append(el('p', 'hbc-note', t('목표에 닿아 있어 재기만 합니다. 멀어지면 다시 회차를 시작합니다.', 'At its target, so it is only read. A new round starts when it slips.')));
 const past = unit.past || [];
 if (past.length) {
  const more = el('details', 'hbc-more');
  more.append(el('summary', '', t('지난 회차 ', 'Past rounds ') + past.length), ...past.map(cycle => {
   const verdict = HUBBOT_COMPANY_VERDICTS[cycle.verdict];
   return hbcRound(cycle, measures, cycle.no + t('회차 · ', ' · ') + hbcDay(cycle.done_at) + (verdict ? ' · ' + t(verdict[0], verdict[1]) : ''));
  }));
  card.append(more);
 }
 return card;
}
function hbcField(label, node) {
 const wrap = el('label', 'hbc-field');
 wrap.append(el('span', '', label), node);
 return wrap;
}
function hbcInput(value, max, area) {
 const node = document.createElement(area ? 'textarea' : 'input');
 node.value = value === null || value === undefined ? '' : String(value);
 if (max) node.maxLength = max;
 return node;
}
/** Two choices, one press each. Reads and writes like the select it replaces. */
function hbcPair(label, options, value) {
 const box = el('div', 'hbc-pair');
 box.setAttribute('role', 'group');
 box.setAttribute('aria-label', label);
 const state = { value: text(value) };
 const buttons = options.map(([id, words]) => {
  const button = el('button', 'ti-seg-btn', words);
  button.type = 'button';
  button.addEventListener('click', () => { state.value = id; sync(); });
  box.append(button);
  return [id, button];
 });
 const sync = () => { for (const [id, button] of buttons) button.setAttribute('aria-pressed', String(id === state.value)); };
 sync();
 const wrap = el('div', 'hbc-field');
 wrap.append(el('span', '', label), box);
 return { wrap, state };
}
function hbcSelect(options, value) {
 const node = document.createElement('select');
 for (const [id, label] of options) {
  const option = document.createElement('option');
  option.value = id;
  option.textContent = label;
  node.append(option);
 }
 node.value = text(value);
 return node;
}
function hbcBots() {
 return [['', t('허브봇이 정함', 'HubBot decides')], ...((hubBotCompany.data && hubBotCompany.data.bots) || []).map(bot => [bot.id, bot.name])];
}
/** The fields of one measure, and how to read them back. */
function hbcMeasureForm(measure) {
 const old = measure || { kind: 'result', better: 'up', window: 'now', source: 'bot' };
 const box = el('fieldset', 'hbc-measure-form');
 const name = hbcInput(old.name, 60), unit = hbcInput(old.unit, 12), target = hbcInput(old.target), by = hbcInput(old.target_by, 10), how = hbcInput(old.how, 300);
 target.type = 'number'; target.step = 'any'; by.type = 'date';
 const counts = (hubBotCompany.data && hubBotCompany.data.hub_counts) || [];
 const kind = hbcPair(t('종류', 'Kind'), [['result', t('결과', 'Result')], ['activity', t('한 일의 양 (참고만)', 'Amount of work (reference only)')]], old.kind);
 const better = hbcPair(t('방향', 'Direction'), [['up', t('높을수록 좋음', 'Higher is better')], ['down', t('낮을수록 좋음', 'Lower is better')]], old.better);
 const span = hbcSelect(HUBBOT_COMPANY_WINDOWS.map(row => [row.id, t(row.ko, row.en)]), old.window);
 const source = hbcSelect([['', t('봇이 잼', 'A bot reads it')], ...counts.map(row => [row.name, t('허브가 셈: ', 'The hub counts: ') + row.label])], old.source === 'hub' ? old.how : '');
 const reader = hbcSelect(hbcBots(), old.reader_bot_id);
 const agreed = document.createElement('input');
 agreed.type = 'checkbox';
 agreed.checked = old.target_state === 'confirmed' || !measure;
 const byBot = [hbcField(t('재는 봇', 'Read by'), reader), hbcField(t('어디서 재는지', 'Where to read it'), how)];
 const sync = () => { for (const field of byBot) field.hidden = Boolean(source.value); };
 source.addEventListener('change', sync);
 sync();
 // Readings of one kind are never mixed with another, so these stay once there are any.
 if (measure && (measure.readings || []).length) { span.disabled = true; source.disabled = true; unit.disabled = true; }
 box.append(el('legend', '', measure ? measure.name : t('새 지표', 'New measure')), hbcField(t('지표 이름', 'Measure'), name), hbcField(t('단위', 'Unit'), unit), kind.wrap, better.wrap, hbcField(t('기간', 'Over'), span),
  hbcField(t('재는 방법', 'How'), source), ...byBot, hbcField(t('목표값', 'Target'), target), hbcField(t('언제까지', 'By'), by), hbcField(t('이 목표값으로 정함', 'I agree to this target'), agreed));
 let gone = false;
 const drop = el('button', 'danger', t('지표 빼기', 'Remove'));
 drop.type = 'button';
 drop.addEventListener('click', () => { gone = true; box.hidden = true; });
 box.append(drop);
 const read = () => {
  if (gone) return measure ? { id: measure.id, active: false } : null;
  if (!name.value.trim() && !measure) return null;
  const hub = Boolean(source.value);
  return {
   ...(measure ? { id: measure.id } : {}), name: name.value.trim(), unit: unit.value.trim(), kind: kind.state.value, better: better.state.value, window: span.value,
   source: hub ? 'hub' : old.source === 'hub' ? 'bot' : old.source, how: hub ? source.value : how.value.trim(), reader_bot_id: hub ? '' : reader.value,
   target: target.value === '' ? null : Number(target.value), target_by: by.value, target_state: agreed.checked ? 'confirmed' : old.target_state === 'declined' && old.target === (target.value === '' ? null : Number(target.value)) ? 'declined' : 'proposed',
  };
 };
 return { box, read };
}
function hbcForm(unit) {
 const fresh = !unit.id, form = el('form', 'hbc-form');
 const name = hbcInput(unit.name, 60), goal = hbcInput(unit.goal, 300, true), words = hbcInput(unit.words, 600, true), days = hbcInput(unit.review_days || 7);
 name.id = 'hbcName';
 days.type = 'number'; days.min = '1'; days.max = '90';
 const others = ((hubBotCompany.data && hubBotCompany.data.units) || []).filter(row => row.id !== unit.id);
 const parent = hbcSelect([['', t('없음 (회사 전체)', 'None (the whole company)')], ...others.map(row => [String(row.id), row.name])], unit.parent_id || (fresh && others.length ? others[0].id : ''));
 const role = id => ((unit.roles || []).find(row => row.role === id) || {}).bot_id || '';
 const roles = [['strategy', '기획', 'Strategy'], ['research', '조사', 'Research'], ['execution', '실행', 'Execution'], ['evaluation', '실적 재기', 'Measuring']]
  .map(([id, ko, en]) => ({ id, label: t(ko, en), node: hbcSelect(hbcBots(), role(id)) }));
 const list = el('div', 'hbc-measure-forms');
 const measures = [];
 const add = measure => { const row = hbcMeasureForm(measure); measures.push(row); list.append(row.box); };
 for (const measure of unit.measures || []) add(measure);
 if (!measures.length) add(null);
 const more = el('button', 'hbr-tool-btn', t('지표 더하기', 'Add a measure'));
 more.type = 'button';
 more.addEventListener('click', () => add(null));
 const save = el('button', 'primary', t('저장', 'Save'));
 save.type = 'submit';
 const cancel = el('button', '', t('취소', 'Cancel'));
 cancel.type = 'button';
 cancel.addEventListener('click', () => hbcLeaveForm());
 const acts = el('div', 'hbc-acts');
 acts.append(save, cancel);
 if (!fresh) {
  const pause = el('button', '', unit.status === 'paused' ? t('다시 시작', 'Resume') : t('잠시 멈춤', 'Pause'));
  pause.type = 'button';
  pause.addEventListener('click', () => { void saveHubBotCompany({ id: unit.id, status: unit.status === 'paused' ? 'active' : 'paused' }, form); });
  acts.append(pause);
 }
 form.append(hbcField(t('이름', 'Name'), name), hbcField(t('목표 (어디에 닿고 싶은지)', 'Goal (where it should get to)'), goal), hbcField(t('내 말로 덧붙이기', 'In your own words'), words),
  hbcField(t('어디에 속하는지', 'Belongs to'), parent), hbcField(t('며칠마다 평가할지', 'Days between reviews'), days),
  ...roles.map(row => hbcField(row.label, row.node)), el('h4', 'hbc-round-title', t('무엇으로 재는지', 'How it is measured')), list, more, acts);
 form.addEventListener('submit', event => {
  event.preventDefault();
  void saveHubBotCompany({
   ...(fresh ? {} : { id: unit.id }), name: name.value.trim(), goal: goal.value.trim(), words: words.value.trim(), parent_id: parent.value ? Number(parent.value) : null, review_days: Number(days.value) || 7,
   // A role this form does not know stays as it is.
   roles: Object.fromEntries([...(unit.roles || []).filter(row => !roles.some(shown => shown.id === row.role)).map(row => [row.role, row.bot_id]), ...roles.filter(row => row.node.value).map(row => [row.id, row.node.value])]), measures: measures.map(row => row.read()).filter(Boolean),
  }, form);
 });
 return form;
}
function hbcEdit(unit) {
 hubBotCompany.editing = unit;
 hbcSay('');
 renderHubBotCompany();
 const first = $('hbcName');
 if (first) first.focus();
}
/** Back to the list, with the focus on the button the form was opened from. */
function hbcLeaveForm() {
 const id = hubBotCompany.editing && hubBotCompany.editing.id;
 hubBotCompany.editing = null;
 renderHubBotCompany();
 const back = $(id ? 'hbcEdit' + id : 'hbcAdd');
 if (back) back.focus();
}
/** Setting goals takes a signed-in session, so the request goes out as the session, never as the token. */
async function hbcSend(body) {
 const reply = await fetch(API_BASE + '/hubbot/company/units', { method: 'POST', credentials: 'same-origin', cache: 'no-store', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
 const said = await reply.json().catch(() => ({}));
 if (!reply.ok) throw new Error(reply.status === 401 || reply.status === 403 ? t('로그인한 웹 화면에서만 목표를 바꿀 수 있습니다. 새로고침한 뒤 다시 해 주세요.', 'Goals can only be changed while signed in on the web. Reload and try again.') : said.message || t('저장하지 못했습니다.', 'Could not save.'));
}
async function saveHubBotCompany(body, form) {
 const buttons = form.querySelectorAll('button');
 for (const button of buttons) button.disabled = true;
 try {
  await hbcSend(body);
  await loadHubBotCompany();
  hbcLeaveForm();
 } catch (error) {
  for (const button of buttons) button.disabled = false;
  hbcSay(error && error.message ? error.message : t('저장하지 못했습니다.', 'Could not save.'), true);
 }
}
function hbcSay(words, wrong) {
 const node = $('hubbotCompanyStatus');
 if (!node) return;
 node.setAttribute('role', wrong ? 'alert' : 'status');
 node.className = 'hbr-drawer-status' + (wrong ? ' error' : '');
 node.textContent = words;
 node.hidden = !words;
}
async function loadHubBotCompany() {
 if (!hubBotCompany.data) hbcSay(t('불러오는 중입니다.', 'Loading.'));
 try {
  hubBotCompany.data = await hubBotOptionalGet('/api/hubbot/company');
  hbcSay(hubBotCompany.data ? '' : t('이 허브에는 아직 회사 기능이 없습니다.', 'This hub does not have this yet.'));
 } catch (error) {
  hbcSay(error && error.message ? error.message : t('불러오지 못했습니다.', 'Could not load.'), true);
 }
 renderHubBotCompany();
 if (typeof renderHomeOverviewIfVisible === 'function') renderHomeOverviewIfVisible();
}
function renderHubBotCompany() {
 const list = $('hubbotCompanyList');
 if (!list || !hubBotCompany.data) return;
 if (hubBotCompany.editing) {
  list.replaceChildren(hbcForm(hubBotCompany.editing));
  return;
 }
 const { mode } = hubBotCompany.data, units = hubBotCompany.data.units || [];
 const kids = [el('p', 'hbc-mode', mode === 'act' ? t('허브봇이 회차마다 재고, 평가하고, 다시 계획해 일을 맡깁니다.', 'Each round HubBot measures, judges, plans again and hands out the work.')
  : mode === 'record' ? t('허브봇이 재고 평가하고 계획을 적어 봅니다. 일은 아직 맡기지 않습니다.', 'HubBot measures, judges and writes plans down. It starts nothing yet.')
  : t('지금은 적어 두기만 합니다. 회차를 돌리려면 허브 설정 PEERS_COMPANY를 켜 주세요.', 'For now this is only kept. Turn on PEERS_COMPANY on the hub to run rounds.'))];
 if (!units.length) kids.push(el('p', 'hbr-empty', t('회사와 부서의 목표를 적으면, 허브봇이 그 목표로 일을 정하고 결과로 평가합니다. 부서 하나로 시작해도 됩니다.', 'Write down where the company should get to. HubBot picks the work from there and judges it by results. One department is enough to start.')));
 const names = new Map(units.map(unit => [unit.id, unit.name]));
 kids.push(...units.map(unit => hbcUnit(unit, [unit.parent_id && names.get(unit.parent_id), unit.status === 'paused' && t('잠시 멈춤', 'Paused')].filter(Boolean).join(' · '))));
 const add = el('button', 'primary', units.length ? t('부서 더하기', 'Add a department') : t('첫 목표 적기', 'Write the first goal'));
 add.type = 'button';
 add.id = 'hbcAdd';
 add.addEventListener('click', () => { hbcEdit({}); });
 kids.push(add);
 list.replaceChildren(...kids);
}
function hbcEnsureDrawer() {
 let drawer = $('hubbotCompanyDrawer');
 if (drawer) return drawer;
 drawer = el('aside', 'hbr-drawer');
 drawer.id = 'hubbotCompanyDrawer';
 drawer.setAttribute('role', 'dialog');
 drawer.setAttribute('aria-modal', 'false');
 drawer.setAttribute('aria-labelledby', 'hubbotCompanyTitle');
 drawer.hidden = true;
 const head = el('header', 'hbr-drawer-head'), main = el('div', 'hbr-drawer-head-main'), title = el('h2', 'hbr-drawer-title', t('회사', 'Company'));
 title.id = 'hubbotCompanyTitle';
 main.append(title, el('p', 'hbr-drawer-sub', t('목표, 결과, 이번 회차', 'Goals, results and this round')));
 const close = el('button', 'hbr-drawer-close', '×');
 close.type = 'button';
 close.id = 'hubbotCompanyClose';
 close.setAttribute('aria-label', t('회사 닫기', 'Close company'));
 close.addEventListener('click', () => closeHubBotCompany(true));
 head.append(main, close);
 const said = el('div', 'hbr-drawer-status');
 said.id = 'hubbotCompanyStatus';
 said.setAttribute('role', 'status');
 said.hidden = true;
 const list = el('div', 'hbr-drawer-list');
 list.id = 'hubbotCompanyList';
 drawer.append(head, said, list);
 drawer.addEventListener('keydown', event => {
  if (event.key !== 'Escape' || event.defaultPrevented) return;
  event.preventDefault();
  event.stopPropagation();
  closeHubBotCompany(true);
 });
 hbrDrawerHost().append(drawer);
 return drawer;
}
function openHubBotCompany() {
 if (hubBotReportsState.open) closeHubBotReportsDrawer(false);
 const drawer = hbcEnsureDrawer();
 Object.assign(hubBotCompany, { open: true, editing: null, returnFocus: $('ktmHubBotCompanyBtn') });
 drawer.hidden = false;
 hbcEnsureButton();
 requestAnimationFrame(() => {
  if (!hubBotCompany.open) return;
  drawer.classList.add('is-open');
  $('hubbotCompanyClose').focus();
 });
 void loadHubBotCompany();
}
function closeHubBotCompany(restoreFocus) {
 const drawer = $('hubbotCompanyDrawer');
 hubBotCompany.open = false;
 if (drawer) { drawer.classList.remove('is-open'); drawer.hidden = true; }
 hbcEnsureButton();
 if (restoreFocus && hubBotCompany.returnFocus) hubBotCompany.returnFocus.focus();
}
/** Beside the reports button, and shown exactly when that one is. */
function hbcEnsureButton() {
 const reports = $('ktmHubBotReportsBtn');
 if (!reports) return;
 let btn = $('ktmHubBotCompanyBtn');
 if (!btn) {
  btn = el('button', 'ktm-icon-tab ktm-hubbot-reports-btn');
  btn.type = 'button';
  btn.id = 'ktmHubBotCompanyBtn';
  const slot = el('span', 'kub-ico-slot');
  slot.setAttribute('aria-hidden', 'true');
  slot.append(createKubaiIcon('target', { size: 'sm' }));
  btn.append(slot, el('span', 'ktm-btn-lbl kub-lbl'));
  btn.addEventListener('click', () => { if (hubBotCompany.open) closeHubBotCompany(true); else openHubBotCompany(); });
  reports.after(btn);
  new MutationObserver(() => {
   btn.hidden = reports.hidden;
   if (reports.hidden && hubBotCompany.open) closeHubBotCompany(false);
  }).observe(reports, { attributes: true, attributeFilter: ['hidden'] });
 }
 btn.hidden = reports.hidden;
 setKubBtnLabel(btn, t('회사', 'Company'));
 const label = t('회사 목표와 회차 열기', 'Open company goals and rounds');
 btn.setAttribute('aria-label', label);
 btn.title = label;
 btn.setAttribute('aria-expanded', String(hubBotCompany.open));
 btn.setAttribute('aria-controls', 'hubbotCompanyDrawer');
}
hbcEnsureButton();
if ($('messengerDialog')) $('messengerDialog').addEventListener('close', () => { if (hubBotCompany.open) closeHubBotCompany(false); });
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => hbcEnsureButton(), { once: true });
