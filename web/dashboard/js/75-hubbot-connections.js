// "연결된 서비스" (broker/connectors.ts): the owner connects HubBot to Google,
// Notion or any other service here, and nobody else does. A change applies at
// once, apart from the form's save button.
let hubBotConnectionsCache = null;
/** This browser has not shown yet that it is the owner's: the hub token alone does not say so. */
let hubBotOwnerUnproven = false;
/** The service whose form is open: an id, 'custom', or nothing. */
let hubBotConnectionForm = '';
const HUBBOT_CONNECTION_ERRORS_EN = {
 invalid_client: 'Check the client ID and the secret. Copy both whole.',
 own_client_needed: 'This service needs a client ID and secret first.',
 invalid_url: 'Enter the MCP address exactly as the service gives it.',
 secret_in_url: 'The address holds a key. Put it into the access key field.',
 https_only: 'Only https addresses can be connected.',
 address_refused: 'This address is on a private network, which the hub does not open.',
 service_unreachable: 'The service could not be reached.',
 service_timeout: 'The service did not answer in time.',
 no_sign_in_server: 'This address does not say how to sign in. If you have an access key, use that.',
 not_connected: 'The service did not accept this.',
 no_parts: 'Choose at least one thing to connect.',
 connection_changed: 'The connection changed meanwhile. Look at it again, and sign in once more if needed.',
 vault_human_auth_required: 'The vault admin key was not accepted. Please try again.',
};
function hubBotConnectionFailed(error) {
 const said = text(error && error.message).replace(/^HTTP \d+ · /, '');
 status('hubbotConnectionsStatus', t(said || '하지 못했습니다.', HUBBOT_CONNECTION_ERRORS_EN[error && error.code] || said || 'This did not work.'), 'error');
}

async function loadHubBotConnections() {
 const section = $('hubbotConnectionsSection');
 if (!section) return;
 try {
  const answer = await hubBotOptionalGet('/api/connections');
  hubBotConnectionsCache = answer && Array.isArray(answer.connections) && Array.isArray(answer.services) ? answer : null;
  hubBotOwnerUnproven = false;
 } catch (error) {
  hubBotConnectionsCache = null;
  hubBotOwnerUnproven = Boolean(error && error.code === 'owner_proof_needed');
 }
 section.hidden = hubBotConnectionsCache === null && !hubBotOwnerUnproven;
 if (hubBotConnectionsCache) renderHubBotConnections();
 else if (hubBotOwnerUnproven) renderHubBotOwnerProof();
}
/** Once per browser: the vault's admin key, which only the owner has. */
function renderHubBotOwnerProof() {
 $('hubbotConnectionsTitle').textContent = t('연결된 서비스', 'Connected services');
 $('hubbotConnectionsHint').textContent = t('허브봇에게 메일, 일정, 파일을 연결하는 곳입니다. 허브 토큰은 봇들도 가지고 있어서, 대표님 본인인지 볼트 관리자 키로 한 번 확인합니다. 이 브라우저에서는 30일 동안 다시 묻지 않습니다.', 'This is where HubBot gets connected to your mail, calendar and files. Bots hold the hub token too, so the vault admin key shows once that it is you. This browser is not asked again for 30 days.');
 for (const id of ['List', 'Apps', 'Form']) $('hubbotConnections' + id).replaceChildren();
 $('hubbotConnectionsApps').hidden = $('hubbotConnectionsForm').hidden = true;
 hubBotConnectionForm = '';
 const button = el('button', 'primary', t('본인 확인', 'Show that it is me'));
 button.type = 'button';
 button.addEventListener('click', () => { void proveHubBotOwner(button); });
 $('hubbotConnectionsAdd').replaceChildren(button);
}
async function proveHubBotOwner(button) {
 button.disabled = true;
 try {
  const key = await ensureVaultAdminUnlocked();
  if (key) {
   await api('/api/connections/owner', { method: 'POST', body: '{}', headers: { 'X-Vault-Admin-Token': key } });
   // Opens this box again. The chat behind it was loaded for someone unknown.
   location.assign(location.pathname + '?settings=connections' + location.hash);
   return;
  }
 } catch (error) {
  hubBotConnectionFailed(error);
 }
 button.disabled = false;
}
function renderHubBotConnections() {
 const { connections, services, vault_problem: vaultProblem } = hubBotConnectionsCache;
 $('hubbotConnectionsTitle').textContent = t('연결된 서비스', 'Connected services');
 $('hubbotConnectionsHint').textContent = vaultProblem
  ? t('로그인 정보를 둘 볼트가 준비되지 않아 지금은 연결할 수 없습니다. 볼트에서 관리자 키부터 정해 주세요. (' + vaultProblem + ')', 'The vault that keeps the sign-ins is not ready, so nothing can be connected yet. Set its admin key first. (' + vaultProblem + ')')
  : t('허브봇이 대표님의 메일, 일정, 파일을 보고 답하게 합니다. 허브봇과의 1:1 대화에서 부탁하신 때만 쓰고, 다른 봇은 쓸 수 없습니다. 로그인 정보는 암호화해 두며 허브봇에게도 보이지 않습니다.', 'Lets HubBot look at your mail, calendar and files. It does so only when you ask in your own chat with it, and no other bot can. Sign-ins are kept encrypted, and HubBot never sees them.');
 $('hubbotConnectionsList').replaceChildren(...connections.map(hubBotConnectionItem));
 // An app that sends the hub's own token looks like any program that has it.
 const apps = $('hubbotConnectionsApps'), forHubToken = hubBotConnectionsCache.for_hub_token;
 apps.hidden = typeof forHubToken !== 'boolean' || !connections.length;
 apps.replaceChildren(...apps.hidden ? [] : [hubBotConnectionSwitch(
  t('허브 토큰으로 접속한 앱에서도 쓰기', 'Also for apps that use the hub token'),
  t('휴대폰 앱에 허브 토큰을 넣어 쓰시는데 허브봇이 본인인지 알 수 없다고 하면 켜세요. 같은 토큰을 가진 봇이나 프로그램도 허브봇에게 메일 내용을 물을 수 있게 됩니다.', 'Turn this on if HubBot tells you in the phone app that it cannot tell who you are. Any bot or program that has the same token can then ask HubBot about your mail as well.'),
  forHubToken, on => changeHubBotConnection(null, { for_hub_token: on }))]);
 $('hubbotConnectionsAdd').replaceChildren(...[
  ...services.map(service => [service.id, service.name]),
  ['custom', t('다른 서비스', 'Another service')],
 ].map(([id, name]) => {
  const button = el('button', '', name);
  button.type = 'button';
  button.disabled = Boolean(vaultProblem);
  button.setAttribute('aria-pressed', String(id === hubBotConnectionForm));
  button.addEventListener('click', () => {
   hubBotConnectionForm = hubBotConnectionForm === id ? '' : id;
   status('hubbotConnectionsStatus', '', 'success');
   renderHubBotConnections();
   renderHubBotConnectionForm();
  });
  return button;
 }));
}

// --- What is connected --------------------------------------------------------

function hubBotConnectionSwitch(label, hint, on, change) {
 const row = el('label', 'hubbot-toggle-row'), words = el('span'), box = el('input');
 words.append(el('strong', '', label), el('span', 'hubbot-key-hint', hint));
 box.type = 'checkbox';
 box.checked = on;
 box.addEventListener('change', () => { box.disabled = true; void change(box.checked); });
 row.append(words, box);
 return row;
}
function hubBotConnectionItem(one) {
 const item = el('div', 'hubbot-ops-item'), head = el('div', 'hubbot-ops-head');
 item.setAttribute('role', 'listitem');
 head.append(el('span', 'hubbot-ops-name', one.name), el('span', 'hubbot-ops-badge ' + (one.needs_sign_in ? 'st-error' : 'is-active'), one.needs_sign_in ? t('다시 로그인 필요', 'Sign in again') : t('연결됨', 'Connected')));
 item.append(head);
 if (one.account || one.address) item.append(el('p', 'hubbot-card-note', one.account || one.address));
 const several = one.parts.length > 1;
 for (const part of one.parts) {
  const counts = part.problem || t('읽기 도구 ' + part.reads + '개', part.reads + ' tools that read') + (one.changes ? t(', 바꾸기 도구 ' + part.changes + '개', ', ' + part.changes + ' that change') : '');
  item.append(el('p', part.problem ? 'hubbot-ops-rule error' : 'hubbot-ops-rule', several ? part.label + ': ' + counts : counts));
 }
 item.append(hubBotConnectionSwitch(
  t('바꾸는 일도 맡기기', 'Let it change things too'),
  t('일정 만들기, 메일 초안 쓰기 같은 일입니다. 매번 내용 전체를 카드로 보여 드리고 누르셔야 합니다.', 'Such as adding an event or drafting a mail. Each time a card shows all of it, and nothing happens until you press.'),
  one.changes, on => changeHubBotConnection(one, { changes: on })));
 if (!one.listed) {
  item.append(hubBotConnectionSwitch(
   t("이 서비스의 '읽기만' 표시 믿기", 'Trust what it marks as reading only'),
   t('켜면 서비스가 읽기만 한다고 표시한 도구를 묻지 않고 씁니다. 잘 아는 곳일 때만 켜세요.', 'HubBot then uses the tools it marks that way without asking. Only for a service you know well.'),
   one.trusted, on => changeHubBotConnection(one, { trusted: on })));
 }
 const acts = el('div', 'hubbot-ops-acts');
 const again = el('button', one.needs_sign_in ? 'primary' : '', t('다시 로그인', 'Sign in again'));
 again.type = 'button';
 again.hidden = !one.signs_in;
 again.addEventListener('click', () => { void startHubBotConnection({ connection: one.id }, again); });
 const off = el('button', 'danger', t('연결 끊기', 'Disconnect'));
 off.type = 'button';
 off.setAttribute('aria-label', t('연결 끊기: ', 'Disconnect: ') + one.name);
 off.addEventListener('click', () => { void removeHubBotConnection(one, off); });
 acts.append(again, off);
 item.append(acts);
 return item;
}
async function changeHubBotConnection(one, body) {
 try {
  await api('/api/connections' + (one ? '/' + encodeURIComponent(one.id) : ''), { method: 'PATCH', body: JSON.stringify(body) });
  status('hubbotConnectionsStatus', t('바꿨습니다.', 'Changed.'), 'success');
 } catch (error) {
  // The sign-in covers reading only, so the service asks once more.
  if (error && error.code === 'sign_in_needed') {
   if (await startHubBotConnection({ connection: one.id, ...body }, null)) return;
  } else hubBotConnectionFailed(error);
 }
 await loadHubBotConnections();
}
async function removeHubBotConnection(one, button) {
 if (!confirm(t(one.name + ' 연결을 끊고 저장된 로그인 정보를 지웁니다. 끊을까요?', 'This disconnects ' + one.name + ' and deletes the stored sign-in. Disconnect?'))) return;
 button.disabled = true;
 try {
  const { revoked } = await api('/api/connections/' + encodeURIComponent(one.id), { method: 'DELETE' });
  status('hubbotConnectionsStatus', revoked || !one.signs_in
   ? t('연결을 끊었습니다.', 'Disconnected.')
   : t('연결을 끊고 여기 있던 로그인 정보를 지웠습니다. 서비스 쪽 허용 목록에는 남아 있을 수 있으니 그 서비스의 설정에서도 지워 주세요.', 'Disconnected, and the sign-in kept here is deleted. The service may still list the permission, so remove it in its settings too.'), 'success');
 } catch (error) {
  hubBotConnectionFailed(error);
 }
 await loadHubBotConnections();
}

// --- A new one ----------------------------------------------------------------

function hubBotConnectionField(label, type, placeholder) {
 const row = el('label', 'hubbot-connection-field'), input = el('input');
 input.type = type;
 input.placeholder = placeholder;
 input.autocomplete = type === 'password' ? 'new-password' : 'off';
 input.spellcheck = false;
 input.setAttribute('autocapitalize', 'off');
 // Enter would save the settings around it.
 input.addEventListener('keydown', event => { if (event.key === 'Enter') event.preventDefault(); });
 row.append(el('span', '', label), input);
 return { row, input };
}
/** What the owner does at Google once, with the one address Google asks for. */
function hubBotConnectionGuide(service) {
 const address = hubBotConnectionsCache.return_address, host = el('div', 'hubbot-connection-guide');
 const link = el('a', '', t('Google의 개인용 클라이언트 만들기 화면', "Google's page for a personal client"));
 link.href = service.own_client.page;
 link.target = '_blank';
 link.rel = 'noopener noreferrer';
 const first = el('li');
 first.append(link, t('을 엽니다. 연결할 구글 계정으로 로그인하고, 처음이면 프로젝트를 하나 만듭니다.', ' opens in a new tab. Sign in with the account you want to connect, and make a project if you have none.'));
 const where = el('li', '', t('이름은 자유롭게 적고, 승인된 리디렉션 URI에 아래 주소를 붙여 넣습니다.', 'Name it as you like, and paste this address as the authorized redirect URI.'));
 const copy = el('button', '', t('주소 복사', 'Copy the address'));
 copy.type = 'button';
 copy.addEventListener('click', () => { void copyPlainText(address, copy); });
 where.append(el('code', 'hubbot-connection-address', address), copy);
 const steps = el('ol');
 steps.append(first, where,
  el('li', '', t("'AI 에이전트' 체크는 켜진 채로 두고, 구글의 정책을 읽고 동의하신 뒤 계속을 누릅니다.", 'Leave the "AI agent" box ticked, read and accept Google\'s policy, and continue.')),
  el('li', '', t('화면에 나온 클라이언트 ID와 보안 비밀을 아래에 넣습니다. 보안 비밀은 그때 한 번만 보입니다.', 'Put the client ID and the secret it shows into the fields below. Google shows the secret only once.')));
 host.append(el('p', 'hubbot-card-note', t('구글은 처음 한 번 본인만 쓰는 열쇠를 직접 만들게 합니다. 다음부터는 로그인만 하시면 됩니다.', 'Google has you make a key of your own, once. After that you only sign in.')), steps);
 if (!/^https:\/\/|^http:\/\/localhost[:/]/.test(address)) {
  host.append(el('p', 'hubbot-ops-rule error', t('구글은 https 주소만 받습니다. 허브를 https 주소로 연 뒤에 연결해 주세요.', 'Google accepts https addresses only. Open the hub at its https address first.')));
 }
 return host;
}
function renderHubBotConnectionForm() {
 const host = $('hubbotConnectionsForm');
 const service = hubBotConnectionsCache.services.find(one => one.id === hubBotConnectionForm);
 host.hidden = !hubBotConnectionForm;
 if (host.hidden) { host.replaceChildren(); return; }
 const custom = !service, rows = [];
 rows.push(el('p', 'hubbot-card-note', custom
  ? t('MCP를 지원하는 서비스는 주소만 있으면 연결됩니다. 주소는 그 서비스의 MCP 안내에 있습니다.', 'Any service that speaks MCP can be connected by its address, which its own MCP page gives.')
  : t(service.about.ko, service.about.en)));
 const boxes = [];
 if (service && service.parts.length > 1) {
  const choose = el('div', 'hubbot-connection-parts');
  for (const part of service.parts) {
   const row = el('label', 'check'), box = el('input');
   box.type = 'checkbox';
   box.value = part.key;
   box.checked = true;
   boxes.push(box);
   row.append(box, el('span', '', t(part.label.ko, part.label.en)));
   choose.append(row);
  }
  rows.push(choose);
 }
 const fields = {};
 const field = (name, label, type = 'text', placeholder = '') => {
  const { row, input } = hubBotConnectionField(label, type, placeholder);
  fields[name] = input;
  rows.push(row);
 };
 if (custom) {
  field('name', t('이름', 'Name'), 'text', t('예: 회사 위키', 'For example: Company wiki'));
  field('url', t('MCP 주소', 'MCP address'), 'url', 'https://');
  field('key', t('접근 키 (로그인 대신 키를 쓰는 곳만)', 'Access key (only where there is no sign-in)'), 'password');
 } else if (service.own_client) {
  rows.push(hubBotConnectionGuide(service));
  field('client_id', t('클라이언트 ID', 'Client ID'), 'text', '….apps.googleusercontent.com');
  field('client_secret', t('클라이언트 보안 비밀', 'Client secret'), 'password');
 }
 const changes = hubBotConnectionSwitch(t('바꾸는 일도 맡기기', 'Let it change things too'),
  t('끄면 읽기만 합니다. 켜도 바꿀 때마다 카드로 여쭙니다. 나중에 바꾸실 수 있습니다.', 'Off means reading only. Even when on, each change is put on a card. You can switch it later.'), false, async () => {});
 const box = changes.querySelector('input');
 box.addEventListener('change', () => { box.disabled = false; });
 const button = el('button', 'primary', custom ? t('연결하기', 'Connect') : t(service.name + '에 로그인', 'Sign in to ' + service.name));
 button.type = 'button';
 button.addEventListener('click', () => {
  const body = { service: custom ? 'custom' : service.id, changes: box.checked };
  if (boxes.length) body.parts = boxes.filter(one => one.checked).map(one => one.value);
  for (const [name, input] of Object.entries(fields)) if (input.value.trim()) body[name] = input.value.trim();
  void startHubBotConnection(body, button);
 });
 const acts = el('div', 'hubbot-ops-actions');
 acts.append(button);
 host.replaceChildren(...rows, changes, acts);
}
/** Goes to the service's own page, or finishes at once where there is no sign-in. */
async function startHubBotConnection(body, button) {
 if (button) button.disabled = true;
 status('hubbotConnectionsStatus', t('서비스에 묻는 중입니다.', 'Asking the service.'), 'success');
 try {
  const { open } = await api('/api/connections/start', { method: 'POST', body: JSON.stringify(body) });
  if (open) { location.assign(open); return true; }
  hubBotConnectionForm = '';
  await loadHubBotConnections();
  renderHubBotConnectionForm();
  status('hubbotConnectionsStatus', t('연결했습니다.', 'Connected.'), 'success');
  return true;
 } catch (error) {
  if (button) button.disabled = false;
  hubBotConnectionFailed(error);
  return false;
 }
}

/** The page a service sends the owner back to links here. */
function openHubBotConnectionsFromLink() {
 if (new URLSearchParams(location.search).get('settings') !== 'connections') return;
 history.replaceState(null, '', location.pathname + location.hash);
 void openHubBotSettingsDialog(null, 'hubbotTabOps').then(loadHubBotConnections).then(() => $('hubbotConnectionsSection').scrollIntoView({ block: 'start' }));
}
// The back button can bring this very page back from the service.
window.addEventListener('pageshow', event => { if (event.persisted && $('hubbotConnectionsSection')) void loadHubBotConnections(); });
