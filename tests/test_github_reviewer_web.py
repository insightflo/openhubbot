"""The box "GitHub 검토 앱" in the web settings, run against a small DOM."""

from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from typing import Any

SCRIPT = (Path(__file__).resolve().parents[1] / "web/dashboard/js/75-hubbot-github-reviewer.js").read_text(encoding="utf-8")

DOM = r"""
class Node {
 constructor(tag, cls, words) { Object.assign(this, { tag, className: cls || '', textContent: words || '', kids: [], on: {}, hidden: false, disabled: false }); }
 append(...kids) { this.kids.push(...kids); }
 replaceChildren(...kids) { this.kids = kids; }
 addEventListener(name, run) { this.on[name] = run; }
 querySelectorAll() { return this.kids.map(row => row.kids[1]).filter(box => box.checked); }
 submit() { sent.push([this.method, this.action, this.kids[0].name, this.kids[0].value]); }
}
const sent = [], calls = [];
const page = Object.fromEntries(['Section', 'Title', 'Hint', 'Bots', 'Btn', 'Choose'].map(id => ['hubbotReviewer' + id, new Node('div')]));
const $ = id => page[id];
const window = { addEventListener() {} };
const document = { body: new Node('body') };
const el = (tag, cls, words) => new Node(tag, cls, words);
const text = value => value == null ? '' : String(value);
const t = ko => ko;
const confirm = () => true;
const peers = () => [{ id: 'b1', alias: '알파' }, { id: 'b2', alias: '베타' }, { id: 'hubbot', alias: '허브봇' }, { id: 'me', alias: '나', role: 'human' }];
let said = ''; const status = (id, words) => { said = words; };
let hub = { ok: true, connected: false, reviewers: [] };
const hubBotOptionalGet = async () => hub;
async function api(path, options) { calls.push([options.method, path, options.body || null]); return { action: 'https://github.com/settings/apps/new?state=s', manifest: '{}' }; }
const names = () => page.hubbotReviewerBots.kids.map(row => [row.kids[0].textContent, row.kids[1].checked]);
const wait = () => new Promise(done => setTimeout(done, 5));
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


class GitHubReviewerWebTest(unittest.TestCase):
    def test_the_owner_picks_a_bot_and_goes_to_github(self) -> None:
        out = run("""
await loadHubBotReviewer(); out.names = names(); out.hint = page.hubbotReviewerHint.textContent;
page.hubbotReviewerBtn.onclick(); await wait(); out.none = [said, calls.length];
page.hubbotReviewerBots.kids[1].kids[1].checked = true;
page.hubbotReviewerBtn.onclick(); await wait(); out.calls = calls; out.sent = sent;""")
        self.assertEqual(out["names"], [["알파", False], ["베타", False]])
        self.assertIn("코드를 쓸 수 있는", out["hint"])
        self.assertEqual(out["none"], ["검토할 봇을 먼저 골라 주세요.", 0])
        self.assertEqual(out["calls"], [["POST", "/api/github-reviewer/start", '{"reviewers":["b2"]}']])
        self.assertEqual(out["sent"], [["post", "https://github.com/settings/apps/new?state=s", "manifest", "{}"]])

    def test_once_connected_it_names_the_repositories_and_changes_apply_at_once(self) -> None:
        out = run("""
hub = { connected: true, reviewers: [{ id: 'b1', name: '알파' }], repositories: ['acme/app'] };
await loadHubBotReviewer(); out.names = names(); out.hint = page.hubbotReviewerHint.textContent; out.button = page.hubbotReviewerBtn.textContent;
const box = page.hubbotReviewerBots.kids[1].kids[1]; box.checked = true; box.on.change(); await wait();
page.hubbotReviewerBtn.onclick(); await wait(); out.calls = calls;
hub = { connected: true, app: { slug: 'rev-x' }, reviewers: [], repositories: [] };
await loadHubBotReviewer(); out.choose = [page.hubbotReviewerChoose.hidden, page.hubbotReviewerChoose.href];
hub = null; await loadHubBotReviewer(); out.hidden = page.hubbotReviewerSection.hidden;""")
        self.assertEqual(out["names"], [["알파", True], ["베타", False]])
        self.assertEqual((out["hint"], out["button"]), ("연결된 저장소: acme/app", "연결 끊기"))
        self.assertEqual(out["calls"], [
            ["PUT", "/api/github-reviewer/reviewers", '{"reviewers":["b1","b2"]}'], ["DELETE", "/api/github-reviewer", None]])
        self.assertEqual(out["choose"], [False, "https://github.com/apps/rev-x/installations/new"])
        self.assertTrue(out["hidden"])


if __name__ == "__main__":
    unittest.main()
