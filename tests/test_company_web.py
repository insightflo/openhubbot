"""The "회사" drawer: what moved is what it says first. Run against a small DOM."""

from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web/dashboard"
SCRIPT = (WEB / "js/77-hubbot-company.js").read_text(encoding="utf-8")

DOM = r"""
class Node {
 constructor(tag, cls, words) { Object.assign(this, { tag, className: cls || '', own: words || '', kids: [], attrs: {}, on: {}, hidden: false, disabled: false, value: '', classList: { add() {}, remove() {} } }); }
 append(...kids) { this.kids.push(...kids); }
 after(node) { page[node.id] = node; }
 replaceChildren(...kids) { this.kids = kids; }
 setAttribute(name, value) { this.attrs[name] = value; }
 addEventListener(name, run) { this.on[name] = run; }
 focus() {}
 all() { return [this, ...this.kids.flatMap(kid => kid.all())]; }
 querySelectorAll(tag) { return this.all().filter(node => node.tag === tag); }
 get textContent() { return this.own + this.kids.map(kid => kid.textContent).join(' '); }
 set textContent(words) { this.own = words; }
}
const API_BASE = '/api';
const page = { ktmHubBotReportsBtn: new Node('button') };
const $ = id => page[id] || null;
const el = (tag, cls, words) => new Node(tag, cls, words);
const document = { createElement: tag => new Node(tag), createTextNode: words => new Node('#text', '', words), readyState: 'complete', addEventListener() {} };
const createKubaiIcon = () => new Node('svg');
const text = value => value == null ? '' : String(value);
const lang = 'ko', t = ko => ko;
const setKubBtnLabel = () => {};
class MutationObserver { observe() {} }
const requestAnimationFrame = run => run();
const hubBotReportsState = { open: false };
const hbrDrawerHost = () => ({ append(drawer) { for (const node of drawer.all()) if (node.id) page[node.id] = node; } });
const measure = { id: 1, name: '다시 온 손님', unit: '명', unit_label: '명', kind: 'result', better: 'up', window: 'now', source: 'bot', reader: '장부봇', reader_bot_id: 'b1', target: 30, target_by: '', target_state: 'proposed',
 now: { value: 12, at: '2027-01-04T00:00:00Z' }, before: { value: 10 }, readings: [{ value: 12, note: '' }] };
let hub = { mode: 'act', hub_counts: [{ name: 'done_7d', label: '끝난 업무' }], bots: [{ id: 'b1', name: '장부봇' }], units: [{
 id: 7, name: '단골 관리', goal: '다시 찾는 가게', words: '', roles: [{ role: 'lead', bot_id: 'b1', bot: '장부봇' }], parent_id: null, status: 'active', review_days: 7,
 measures: [measure, { ...measure, id: 2, name: '보낸 쿠폰', kind: 'activity', target: null, before: null, now: { value: null, at: '' }, readings: [{ value: null, note: '장부 잠김' }] }],
 cycle: { no: 2, review_at: '2027-01-11T00:00:00Z', situation: '열두 명', because: '', changed: '안부를 물음', learned: '', bets: [{ kind_label: '작게 해 보기', title: '안부 묻기 <b>', bot: '알파', measure_id: 1, expect: 4, before: 10, after: 12 }] },
 draft: null, past: [{ no: 1, done_at: '2027-01-04T00:00:00Z', verdict: 'change', learned: '쿠폰은 안 통함', bets: [] }] }] };
const calls = [];
let answer = { ok: true, status: 200, json: async () => ({}) };
async function fetch(path, options) { calls.push([path, JSON.parse(options.body), Object.keys(options.headers)]); return answer; }
const hubBotOptionalGet = async () => hub;
const wait = () => new Promise(done => setTimeout(done, 5));
const shown = () => page.hubbotCompanyList.textContent;
const press = words => { const button = page.hubbotCompanyList.querySelectorAll('button').find(node => node.textContent === words); button.on.click(); };
"""


def run(steps: str) -> Any:
    node = shutil.which("node")
    if node is None:
        raise unittest.SkipTest("node is required")
    done = subprocess.run([node, "-e", f"{DOM}\n{SCRIPT}\n(async () => {{ const out = {{}};\n{steps}\nconsole.log(JSON.stringify(out)); }})();"], capture_output=True, text=True, timeout=20, check=False)
    if done.returncode:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


class CompanyWebTests(unittest.TestCase):
    def test_a_department_shows_what_moved_and_what_was_learned(self) -> None:
        shown = run("page.ktmHubBotCompanyBtn.on.click(); await wait(); out.shown = shown();")["shown"]
        for words in ("다시 찾는 가게", "12명 → 회차 시작 10명 → 목표 30명 (제안)", "2회차 진행 중", "안부 묻기 <b>", "+4명 기대 (10명 → 12명)", "바꾼 것  안부를 물음", "방법을 바꿈", "배운 것  쿠폰은 안 통함", "못 잰 까닭: 장부 잠김"):
            self.assertIn(words, shown)
        self.assertLess(shown.index("다시 온 손님"), shown.index("평가에는 쓰지 않음"))

    def test_editing_sends_only_what_the_form_holds(self) -> None:
        out = run("page.ktmHubBotCompanyBtn.on.click(); await wait(); press('고치기'); const form = page.hubbotCompanyList.kids[0];"
                  "form.on.submit({ preventDefault() {} }); await wait(); out.calls = calls; out.back = shown();")
        [[path, body, headers]] = out["calls"]
        self.assertEqual(headers, ["Content-Type"], "the session speaks here, never the token")
        self.assertEqual(path, "/api/hubbot/company/units")
        self.assertEqual((body["id"], body["name"], body["review_days"], body["parent_id"]), (7, "단골 관리", 7, None))
        self.assertEqual([(row["id"], row["source"], row["target"], row["target_state"]) for row in body["measures"]], [(1, "bot", 30, "proposed"), (2, "bot", None, "proposed")])
        self.assertEqual(body["roles"], {"lead": "b1"}, "a role the form does not show stays")
        self.assertIn("2회차 진행 중", out["back"])

    def test_a_refused_save_keeps_the_form_and_says_why(self) -> None:
        out = run("page.ktmHubBotCompanyBtn.on.click(); await wait(); press('고치기'); answer = { ok: false, status: 403, json: async () => ({ message: 'x' }) };"
                  "const form = page.hubbotCompanyList.kids[0]; const pair = form.all().find(node => node.attrs['aria-label'] === '방향'); pair.kids[1].on.click();"
                  "out.pressed = pair.kids.map(node => node.attrs['aria-pressed']); form.on.submit({ preventDefault() {} }); await wait();"
                  "const said = page.hubbotCompanyStatus; out.said = [said.attrs.role, said.className, said.textContent]; out.sent = calls[0][1].measures[0].better; out.kept = page.hubbotCompanyList.kids[0] === form;")
        self.assertEqual((out["pressed"], out["sent"], out["kept"]), (["false", "true"], "down", True))
        self.assertEqual(out["said"][:2], ["alert", "hbr-drawer-status error"])
        self.assertIn("새로고침", out["said"][2])

    def test_an_empty_or_an_older_hub(self) -> None:
        out = run("hub = { mode: 'off', units: [], bots: [], hub_counts: [] }; page.ktmHubBotCompanyBtn.on.click(); await wait(); out.empty = shown(); press('첫 목표 적기'); out.form = shown();"
                  "hub = null; await loadHubBotCompany(); out.old = page.hubbotCompanyStatus.textContent;")
        self.assertIn("부서 하나로 시작해도 됩니다", out["empty"])
        self.assertIn("무엇으로 재는지", out["form"])
        self.assertIn("아직 회사 기능이 없습니다", out["old"])

    def test_it_is_built_in_and_writes_no_markup(self) -> None:
        self.assertNotIn("innerHTML", SCRIPT)
        self.assertNotIn("—", SCRIPT)
        self.assertIn(SCRIPT, (ROOT / "dashboard.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
