// "앞으로 묻지 않는 일": the rules the owner accepted on a card
// (broker/ask_rules.ts). A change here applies at once, apart from the form's
// save button.
let hubBotAskRulesCache = null;

/** The hub's answer as rules, or null for a hub that has none of this. */
function hubBotAskRuleList(payload) {
 const rows = payload && Array.isArray(payload.rules) ? payload.rules : null;
 return rows && rows
  .filter(row => row && Number.isInteger(row.id) && text(row.words).trim())
  .map(row => ({
   id: row.id,
   tool: text(row.tool),
   kind: text(row.kind),
   words: text(row.words).trim(),
   bots: (Array.isArray(row.bots) ? row.bots : []).map(bot => text(bot && bot.name).trim()).filter(Boolean),
   enabled: row.enabled === true,
   used: Number(row.used_count) || 0,
  }));
}
function hubBotAskRuleDetail(rule) {
 const parts = [t(rule.kind, humanizeTraceToolPurpose(rule.tool, ''))];
 if (rule.bots.length) parts.push(rule.bots.join(', '));
 parts.push(rule.used ? t(rule.used + '번 묻지 않고 함', 'Used ' + rule.used + (rule.used === 1 ? ' time' : ' times')) : t('아직 쓴 적 없음', 'Not used yet'));
 return parts.join(' · ');
}
async function loadHubBotAskRules() {
 let failed = false;
 try {
  hubBotAskRulesCache = hubBotAskRuleList(await hubBotOptionalGet('/api/hubbot/rules'));
  status('hubbotAskRulesStatus', '', 'success');
 } catch (error) {
  failed = true;
  status('hubbotAskRulesStatus', error && error.message ? error.message : t('목록을 불러오지 못했습니다.', 'Could not load the list.'), 'error');
 }
 renderHubBotAskRules();
 const section = $('hubbotAskRulesSection');
 if (section && failed) section.hidden = false;
}
function renderHubBotAskRules() {
 const section = $('hubbotAskRulesSection'), host = $('hubbotAskRulesList');
 if (!section || !host) return;
 section.hidden = hubBotAskRulesCache === null;
 const rules = hubBotAskRulesCache || [];
 host.replaceChildren(...rules.map(hubBotAskRuleItem));
 if (hubBotAskRulesCache && !rules.length) {
  host.append(el('p', 'hubbot-ops-empty', t('아직 없습니다. 같은 일을 거듭 승인하시면 허브봇이 카드로 여쭙니다. 대화에서 "이런 건 앞으로 묻지 마"라고 하셔도 됩니다.', 'None yet. HubBot asks on a card once you have approved the same thing more than once. You can also tell it "do not ask me about this again".')));
 }
}
function hubBotAskRuleItem(rule) {
 const item = el('div', 'hubbot-ops-item' + (rule.enabled ? '' : ' is-inactive'));
 item.setAttribute('role', 'listitem');
 item.append(el('p', 'hubbot-ops-rule', rule.words), el('p', 'hubbot-card-note', hubBotAskRuleDetail(rule)));
 const acts = el('div', 'hubbot-ops-acts');
 const toggle = el('button', 'hubbot-ops-badge ' + (rule.enabled ? 'is-active' : 'is-muted'), rule.enabled ? t('묻지 않음', 'Not asked') : t('꺼짐 · 다시 물음', 'Off · asks again'));
 toggle.type = 'button';
 toggle.setAttribute('aria-pressed', String(rule.enabled));
 toggle.setAttribute('aria-label', t('묻지 않기 켜고 끄기: ', 'Switch the rule on or off: ') + rule.words);
 toggle.addEventListener('click', () => { void changeHubBotAskRule(rule, 'PATCH', acts); });
 const del = el('button', 'danger');
 del.type = 'button';
 del.setAttribute('aria-label', t('규칙 삭제: ', 'Delete the rule: ') + rule.words);
 del.append(createKubaiIcon('trash', { size: 'sm' }), el('span', 'kub-lbl', t('삭제', 'Delete')));
 del.addEventListener('click', () => { void changeHubBotAskRule(rule, 'DELETE', acts); });
 acts.append(toggle, del);
 item.append(acts);
 return item;
}
async function changeHubBotAskRule(rule, method, acts) {
 for (const button of acts.querySelectorAll('button')) button.disabled = true;
 const enabled = !rule.enabled;
 try {
  await api('/api/hubbot/rules/' + rule.id, { method, body: method === 'PATCH' ? JSON.stringify({ enabled }) : undefined });
  await loadHubBotAskRules();
  status('hubbotAskRulesStatus', method === 'DELETE' || !enabled
   ? t('이제 이 일은 다시 묻습니다.', 'HubBot asks about this again.')
   : t('이제 이 일은 묻지 않습니다.', 'HubBot no longer asks about this.'), 'success');
 } catch (error) {
  renderHubBotAskRules();
  status('hubbotAskRulesStatus', error && error.message ? error.message : t('규칙을 바꾸지 못했습니다.', 'Could not change the rule.'), 'error');
 }
}
