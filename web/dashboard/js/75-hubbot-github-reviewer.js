// "GitHub 검토 앱" (broker/github_reviewer.ts): the owner makes the app on
// GitHub's own page and names the bots that may approve with it. A change here
// applies at once, apart from the form's save button.
let hubBotReviewerCache = null;

async function loadHubBotReviewer() {
 const section = $('hubbotReviewerSection');
 if (!section) return;
 try {
  const answer = await hubBotOptionalGet('/api/github-reviewer');
  hubBotReviewerCache = answer && typeof answer.connected === 'boolean' ? answer : null;
 } catch {
  hubBotReviewerCache = null;
 }
 section.hidden = hubBotReviewerCache === null;
 if (hubBotReviewerCache) renderHubBotReviewer();
}
/** What the app may do stands here before the owner goes to GitHub. */
function hubBotReviewerHint(state) {
 if (!state.connected) {
  return t(
   '봇들이 GitHub 계정 하나를 같이 쓰면 서로의 검토가 승인으로 남지 않습니다. 검토 앱을 만들면 아래에서 고른 봇의 검토가 승인으로 남습니다. GitHub은 코드를 쓸 수 있는 앱의 승인만 인정하므로 앱은 그 권한도 받지만, 허브는 검토를 남기는 데만 씁니다. 저장소는 GitHub에서 고르십니다.',
   'Bots that share one GitHub account cannot approve each other. With a review app, the review of a bot you choose below counts as an approval. GitHub counts only an app that could write code, so the app gets that permission too, but the hub uses it for reviews alone. You choose the repositories on GitHub.');
 }
 if (!Array.isArray(state.repositories)) return t('앱은 있지만 GitHub에서 확인하지 못했습니다: ', 'The app is there, but GitHub could not be asked: ') + text(state.problem);
 return state.repositories.length
  ? t('연결된 저장소: ', 'Repositories: ') + state.repositories.join(', ')
  : t('앱은 만들었지만 아직 저장소를 고르지 않으셨습니다.', 'The app is made, but no repository is chosen yet.');
}
function renderHubBotReviewer() {
 const state = hubBotReviewerCache, button = $('hubbotReviewerBtn');
 const chosen = new Set((state.reviewers || []).map(bot => bot.id));
 $('hubbotReviewerTitle').textContent = t('GitHub 검토 앱', 'GitHub review app');
 $('hubbotReviewerHint').textContent = hubBotReviewerHint(state);
 const choose = $('hubbotReviewerChoose');
 choose.hidden = !state.connected || !Array.isArray(state.repositories) || state.repositories.length > 0;
 choose.textContent = t('저장소 고르기', 'Choose repositories');
 choose.href = state.connected ? 'https://github.com/apps/' + encodeURIComponent(text(state.app && state.app.slug)) + '/installations/new' : '#';
 const bots = peers().filter(peer => peer && peer.id && peer.role !== 'human' && peer.id !== 'hubbot' && peer.id !== 'dashboard');
 $('hubbotReviewerBots').replaceChildren(...bots.map(bot => {
  const row = el('label', 'hubbot-toggle-row'), box = el('input');
  box.type = 'checkbox';
  box.value = bot.id;
  box.checked = chosen.has(bot.id);
  box.addEventListener('change', () => { if (state.connected) void saveHubBotReviewers(); });
  row.append(el('span', '', text(bot.display_name || bot.alias || bot.id)), box);
  return row;
 }));
 button.disabled = false;
 button.className = state.connected ? 'danger' : 'primary';
 button.textContent = state.connected ? t('연결 끊기', 'Disconnect') : t('GitHub에서 만들기', 'Make it on GitHub');
 button.onclick = () => { void (state.connected ? removeHubBotReviewer() : startHubBotReviewer()); };
}
const hubBotReviewerChoice = () => [...$('hubbotReviewerBots').querySelectorAll('input:checked')].map(box => box.value);
function hubBotReviewerFailed(error) {
 status('hubbotReviewerStatus', error && error.message ? error.message : t('하지 못했습니다.', 'This did not work.'), 'error');
}
async function saveHubBotReviewers() {
 try {
  await api('/api/github-reviewer/reviewers', { method: 'PUT', body: JSON.stringify({ reviewers: hubBotReviewerChoice() }) });
  status('hubbotReviewerStatus', t('검토할 봇을 바꿨습니다.', 'The reviewers are changed.'), 'success');
 } catch (error) {
  hubBotReviewerFailed(error);
  await loadHubBotReviewer();
 }
}
async function startHubBotReviewer() {
 const reviewers = hubBotReviewerChoice(), button = $('hubbotReviewerBtn');
 if (!reviewers.length) { status('hubbotReviewerStatus', t('검토할 봇을 먼저 골라 주세요.', 'Choose a reviewer bot first.'), 'error'); return; }
 button.disabled = true;
 try {
  const { action, manifest } = await api('/api/github-reviewer/start', { method: 'POST', body: JSON.stringify({ reviewers }) });
  const form = el('form'), field = el('input');
  form.method = 'post';
  form.action = action;
  field.type = 'hidden';
  field.name = 'manifest';
  field.value = manifest;
  form.append(field);
  document.body.append(form);
  form.submit();
 } catch (error) {
  button.disabled = false;
  hubBotReviewerFailed(error);
 }
}
// The back button can bring this very page back from GitHub.
window.addEventListener('pageshow', event => { if (event.persisted && $('hubbotReviewerBtn')) void loadHubBotReviewer(); });
async function removeHubBotReviewer() {
 if (!confirm(t('허브에서 앱의 키를 지웁니다. 앱 자체는 GitHub 설정에서 지우실 수 있습니다. 끊을까요?', 'The hub deletes the app\'s key. You can delete the app itself in your GitHub settings. Disconnect?'))) return;
 try {
  await api('/api/github-reviewer', { method: 'DELETE' });
  status('hubbotReviewerStatus', t('연결을 끊었습니다.', 'Disconnected.'), 'success');
 } catch (error) {
  hubBotReviewerFailed(error);
 }
 await loadHubBotReviewer();
}
