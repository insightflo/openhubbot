"""The box "연결된 서비스" in the web settings, run against a small DOM."""

from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from typing import Any

SCRIPT = (Path(__file__).resolve().parents[1] / "web/dashboard/js/75-hubbot-connections.js").read_text(encoding="utf-8")

DOM = r"""
class Node {
 constructor(tag, cls, words) { Object.assign(this, { tag, className: cls || '', own: words || '', kids: [], on: {}, hidden: false, disabled: false, value: '', attrs: {} }); }
 append(...kids) { this.kids.push(...kids); }
 replaceChildren(...kids) { this.kids = kids; }
 addEventListener(name, run) { (this.on[name] = this.on[name] || []).push(run); }
 fire(name, event) { for (const run of this.on[name] || []) run(event); }
 setAttribute(name, value) { this.attrs[name] = value; }
 get textContent() { return this.own + this.kids.map(kid => typeof kid === 'string' ? kid : kid.textContent).join(''); }
 set textContent(words) { this.own = words; this.kids = []; }
 all(test) { return this.kids.filter(kid => typeof kid !== 'string').flatMap(kid => [...(test(kid) ? [kid] : []), ...kid.all(test)]); }
 querySelector(tag) { return this.all(kid => kid.tag === tag)[0]; }
 scrollIntoView() { opened.push('scrolled'); }
}
const calls = [], went = [], opened = [], copied = [], replaced = [];
const page = Object.fromEntries(['Section', 'Title', 'Hint', 'List', 'Apps', 'Add', 'Form', 'Status'].map(id => ['hubbotConnections' + id, new Node('div')]));
const $ = id => page[id];
const window = { addEventListener() {} };
const location = { search: '', pathname: '/', hash: '', assign: url => went.push(url) };
const history = { replaceState: (a, b, url) => { replaced.push(url); location.search = ''; } };
const openHubBotSettingsDialog = async (trigger, tab) => { opened.push(tab); };
const copyPlainText = async value => { copied.push(value); };
const el = (tag, cls, words) => new Node(tag, cls, words);
const text = value => value == null ? '' : String(value);
const t = ko => ko;
const confirm = () => true;
let said = ''; const status = (id, words) => { if (words) said = words; };
const google = { id: 'google', name: 'Google', about: { ko: '메일', en: '' }, own_client: { page: 'https://console.cloud.google.com/x' },
 parts: [{ key: 'gmail', label: { ko: 'Gmail', en: 'Gmail' } }, { key: 'calendar', label: { ko: '캘린더', en: 'Calendar' } }] };
const notion = { id: 'notion', name: 'Notion', about: { ko: '페이지', en: '' }, own_client: null, parts: [{ key: 'notion', label: { ko: 'Notion', en: 'Notion' } }] };
let hub = { connections: [], services: [google, notion], return_address: 'https://hub.example/connections/callback', vault_problem: '' };
let answer = () => ({});
const hubBotOptionalGet = async () => { if (unproven) refuse('owner_proof_needed', 'Only the owner'); return hub; };
let unproven = false, adminKey = null; const ensureVaultAdminUnlocked = async () => adminKey;
async function api(path, options) { calls.push([options.method, path, options.body ? JSON.parse(options.body) : null, ...(options.headers ? [options.headers] : [])]); return answer(path, options); }
const refuse = (code, message) => { throw Object.assign(new Error('HTTP 409 · ' + message), { code }); };
const button = (host, words) => page['hubbotConnections' + host].all(kid => kid.tag === 'button' && kid.textContent === words)[0];
const inputs = host => page['hubbotConnections' + host].all(kid => kid.tag === 'input');
const wait = () => new Promise(done => setTimeout(done, 5));
const one = { id: 'google', name: 'Google', account: 'owner@example.com', changes: false, trusted: false, listed: true, needs_sign_in: false, signs_in: true, address: '',
 parts: [{ key: 'gmail', label: 'Gmail', problem: '', reads: 9, changes: 0 }, { key: 'calendar', label: '캘린더', problem: '<b>API off</b>', reads: 0, changes: 0 }] };
"""


def run(steps: str) -> Any:
    node = shutil.which("node")
    if node is None:
        raise unittest.SkipTest("node is required")
    script = f"{DOM}\n{SCRIPT}\n(async () => {{ const out = {{}};\n{steps}\nconsole.log(JSON.stringify(out)); }})();"
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=20, check=False)
    if done.returncode:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


class ConnectionsWebTest(unittest.TestCase):
    def test_google_from_the_guide_to_its_own_page(self) -> None:
        out = run("""
await loadHubBotConnections();
out.offer = page.hubbotConnectionsAdd.kids.map(kid => kid.textContent);
button('Add', 'Google').fire('click');
const form = page.hubbotConnectionsForm;
out.link = form.querySelector('a').href; out.text = form.textContent;
button('Form', '주소 복사').fire('click'); out.copied = copied;
const [gmail, calendar, id, secret, changes] = inputs('Form');
out.types = [id.type, secret.type, secret.autocomplete, changes.checked];
let stopped = 0; id.fire('keydown', { key: 'Enter', preventDefault() { stopped += 1; } }); out.stopped = stopped;
calendar.checked = false; id.value = ' 1-a.apps.googleusercontent.com '; secret.value = 'S';
answer = () => refuse('invalid_client', '다시 확인해 주세요.');
button('Form', 'Google에 로그인').fire('click'); await wait(); out.refused = [said, id.value, button('Form', 'Google에 로그인').disabled];
answer = () => ({ open: 'https://accounts.google.com/x' });
button('Form', 'Google에 로그인').fire('click'); await wait(); out.calls = calls; out.went = went;""")
        self.assertEqual(out["offer"], ["Google", "Notion", "다른 서비스"])
        self.assertEqual(out["link"], "https://console.cloud.google.com/x")
        self.assertIn("https://hub.example/connections/callback", out["text"])
        self.assertEqual(out["copied"], ["https://hub.example/connections/callback"])
        self.assertEqual(out["types"], ["text", "password", "new-password", False])
        self.assertEqual(out["stopped"], 1)
        # A refusal keeps what was typed.
        self.assertEqual(out["refused"], ["다시 확인해 주세요.", " 1-a.apps.googleusercontent.com ", False])
        self.assertEqual(out["calls"][1], ["POST", "/api/connections/start", {
            "service": "google", "changes": False, "parts": ["gmail"], "client_id": "1-a.apps.googleusercontent.com", "client_secret": "S"}])
        self.assertEqual(out["went"], ["https://accounts.google.com/x"])

    def test_google_is_told_to_need_https(self) -> None:
        out = run("""
hub.return_address = 'http://192.168.0.5:7899/connections/callback';
await loadHubBotConnections(); button('Add', 'Google').fire('click'); out.text = page.hubbotConnectionsForm.textContent;""")
        self.assertIn("https 주소만", out["text"])

    def test_a_service_by_its_address_is_connected_at_once(self) -> None:
        out = run("""
await loadHubBotConnections(); button('Add', '다른 서비스').fire('click');
const [name, url, key] = inputs('Form'); name.value = '위키'; url.value = 'https://wiki.example/mcp'; key.value = 'K';
button('Form', '연결하기').fire('click'); await wait();
out.calls = calls; out.went = went; out.closed = page.hubbotConnectionsForm.hidden; out.said = said;""")
        self.assertEqual(out["calls"], [["POST", "/api/connections/start", {
            "service": "custom", "changes": False, "name": "위키", "url": "https://wiki.example/mcp", "key": "K"}]])
        self.assertEqual((out["went"], out["closed"], out["said"]), ([], True, "연결했습니다."))

    def test_what_is_connected_can_be_changed_and_taken_away(self) -> None:
        out = run("""
hub.connections = [one, { ...one, id: 'wiki', name: 'Wiki', listed: false, signs_in: false, parts: [one.parts[0]] }];
await loadHubBotConnections();
const [first, second] = page.hubbotConnectionsList.kids;
out.text = first.textContent; out.switches = [first, second].map(row => row.all(kid => kid.tag === 'input').length);
out.apps = [page.hubbotConnectionsApps.hidden];
hub.for_hub_token = false; await loadHubBotConnections();
const app = page.hubbotConnectionsApps.querySelector('input'); out.apps.push(app.checked); app.checked = true; app.fire('change'); await wait();
out.again = second.all(kid => kid.tag === 'button' && kid.textContent === '다시 로그인')[0].hidden;
// Google asks once more before it lets HubBot change anything.
answer = path => path.endsWith('/start') ? { open: 'https://accounts.google.com/more' } : refuse('sign_in_needed', '한 번 더');
const box = first.querySelector('input'); box.checked = true; box.fire('change'); await wait();
answer = () => ({ revoked: false });
button('List', '연결 끊기').fire('click'); await wait();
out.calls = calls; out.went = went; out.said = said;""")
        self.assertIn("owner@example.com", out["text"])
        self.assertIn("<b>API off</b>", out["text"])
        self.assertEqual((out["switches"], out["again"]), ([1, 2], True))
        self.assertEqual(out["apps"], [True, False])
        self.assertEqual(out["calls"], [
            ["PATCH", "/api/connections", {"for_hub_token": True}],
            ["PATCH", "/api/connections/google", {"changes": True}],
            ["POST", "/api/connections/start", {"connection": "google", "changes": True}],
            ["DELETE", "/api/connections/google", None]])
        self.assertEqual(out["went"], ["https://accounts.google.com/more"])
        # Said plainly when the service could not be told.
        self.assertIn("그 서비스의 설정에서도", out["said"])

    def test_the_owner_shows_once_who_it_is(self) -> None:
        out = run("""
await loadHubBotConnections(); button('Add', 'Google').fire('click');
unproven = true; await loadHubBotConnections();
out.shown = [page.hubbotConnectionsSection.hidden, page.hubbotConnectionsForm.hidden, page.hubbotConnectionsAdd.kids.map(kid => kid.textContent)];
out.hint = page.hubbotConnectionsHint.textContent;
button('Add', '본인 확인').fire('click'); await wait(); out.closed = [calls.length, button('Add', '본인 확인').disabled];
adminKey = 'session'; answer = () => refuse('vault_human_auth_required', '아닙니다');
button('Add', '본인 확인').fire('click'); await wait(); out.refused = [said, went.length];
answer = () => ({ ok: true }); button('Add', '본인 확인').fire('click'); await wait();
out.calls = calls; out.went = went;""")
        self.assertEqual(out["shown"], [False, True, ["본인 확인"]])
        self.assertIn("볼트 관리자 키", out["hint"])
        self.assertEqual((out["closed"], out["refused"]), ([0, False], ["아닙니다", 0]))
        self.assertEqual(out["calls"], [["POST", "/api/connections/owner", {}, {"X-Vault-Admin-Token": "session"}]] * 2)
        # The page opens anew on this box: the chat was loaded for someone unknown.
        self.assertEqual(out["went"], ["/?settings=connections"])

    def test_nothing_can_be_added_without_the_vault_and_an_old_hub_shows_nothing(self) -> None:
        out = run("""
hub.vault_problem = 'master_key_missing'; await loadHubBotConnections();
out.off = page.hubbotConnectionsAdd.kids.every(kid => kid.disabled); out.hint = page.hubbotConnectionsHint.textContent;
hub = null; await loadHubBotConnections(); out.hidden = page.hubbotConnectionsSection.hidden;
location.search = '?settings=connections'; openHubBotConnectionsFromLink(); openHubBotConnectionsFromLink(); await wait();
out.opened = opened; out.replaced = replaced;""")
        self.assertTrue(out["off"] and out["hidden"])
        self.assertIn("master_key_missing", out["hint"])
        self.assertEqual((out["opened"], out["replaced"]), (["hubbotTabOps", "scrolled"], ["/"]))
