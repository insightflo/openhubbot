"""The list "앞으로 묻지 않는 일" in the web settings, run against a small DOM."""

from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web/dashboard"
SCRIPT = (WEB / "js/75-hubbot-ask-rules.js").read_text(encoding="utf-8")

# Just enough of a page: nodes with children, attributes and click handlers.
DOM = r"""
class Node {
 constructor(tag, cls, words) { Object.assign(this, { tag, className: cls || '', own: words || '', kids: [], attrs: {}, on: {}, hidden: false, disabled: false }); }
 append(...kids) { this.kids.push(...kids); }
 replaceChildren(...kids) { this.kids = kids; }
 setAttribute(name, value) { this.attrs[name] = value; }
 addEventListener(name, run) { this.on[name] = run; }
 all() { return [this, ...this.kids.flatMap(kid => kid.all())]; }
 querySelectorAll(tag) { return this.all().filter(node => node.tag === tag); }
 get textContent() { return this.own + this.kids.map(kid => kid.textContent).join(' '); }
}
const page = { hubbotAskRulesSection: new Node('div'), hubbotAskRulesList: new Node('div') };
const $ = id => page[id];
const el = (tag, cls, words) => new Node(tag, cls, words);
const createKubaiIcon = () => new Node('svg');
const text = value => value == null ? '' : String(value);
const t = ko => ko;
const humanizeTraceToolPurpose = tool => ({ send_message_to_bot: '봇에게 메시지 전달' })[tool] || tool;
let said = ''; const status = (id, words) => { if (words) said = words; };
let hub = { rules: [
 { id: 3, tool: 'send_message_to_bot', kind: '봇에게 메시지 보내기', words: '수정 요청을 알파에게 보내기 <b>', bots: [{ id: 'b1', name: '알파' }], enabled: true, used_count: 2 },
 { id: 4, tool: 'create_room', kind: '대화방 만들기', words: '새 방 만들기', bots: [], enabled: false, used_count: 0 },
 { id: 'x', words: 'broken' },
] };
let fail = '', broken = ''; const calls = [];
async function api(path, options) {
 calls.push([options.method, path, options.body || null]);
 if (fail) throw new Error(fail);
 const rule = hub.rules.find(row => path.endsWith('/' + row.id));
 if (options.method === 'DELETE') hub.rules = hub.rules.filter(row => row !== rule);
 else rule.enabled = JSON.parse(options.body).enabled;
 return { ok: true };
}
const hubBotOptionalGet = async () => { if (broken) throw new Error(broken); return hub && JSON.parse(JSON.stringify(hub)); };
const list = page.hubbotAskRulesList;
const shown = () => list.kids.map(item => ({ words: item.textContent, buttons: item.querySelectorAll('button').map(b => [b.textContent.trim(), b.attrs['aria-pressed'] || '', b.attrs['aria-label']]) }));
const press = (item, button) => { list.kids[item].querySelectorAll('button')[button].on.click(); return new Promise(done => setTimeout(done, 5)); };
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


class HubBotAskRulesWebTests(unittest.TestCase):
    def test_the_list_says_what_is_not_asked_and_for_whom(self) -> None:
        out = run("await loadHubBotAskRules(); out.shown = shown();")
        first, second = out["shown"]
        self.assertIn("수정 요청을 알파에게 보내기 <b>", first["words"])
        self.assertIn("봇에게 메시지 보내기 · 알파 · 2번 묻지 않고 함", first["words"])
        self.assertEqual(first["buttons"][0][:2], ["묻지 않음", "true"])
        self.assertIn("아직 쓴 적 없음", second["words"])
        self.assertEqual(second["buttons"][0][:2], ["꺼짐 · 다시 물음", "false"])
        for _, _, label in first["buttons"]:
            self.assertIn("수정 요청", label)

    def test_switching_off_and_deleting_apply_at_once(self) -> None:
        out = run(
            "await loadHubBotAskRules(); await press(0, 0); out.off = shown()[0].buttons[0]; out.offSaid = said;"
            "await press(0, 0); out.onSaid = said; await press(1, 1); out.left = list.kids.length; out.calls = [...calls];"
            "fail = '연결이 끊겼습니다'; await press(0, 1); out.failed = said; out.still = shown()[0].buttons.length;"
        )
        self.assertEqual(out["off"][:2], ["꺼짐 · 다시 물음", "false"])
        self.assertEqual((out["offSaid"], out["onSaid"]), ("이제 이 일은 다시 묻습니다.", "이제 이 일은 묻지 않습니다."))
        self.assertEqual(out["calls"], [
            ["PATCH", "/api/hubbot/rules/3", '{"enabled":false}'],
            ["PATCH", "/api/hubbot/rules/3", '{"enabled":true}'],
            ["DELETE", "/api/hubbot/rules/4", None],
        ])
        self.assertEqual((out["left"], out["failed"], out["still"]), (1, "연결이 끊겼습니다", 2))

    def test_an_empty_list_says_how_rules_come_and_an_old_hub_shows_none(self) -> None:
        out = run(
            "hub = { rules: [] }; await loadHubBotAskRules(); out.empty = list.textContent; out.shown = !page.hubbotAskRulesSection.hidden;"
            "hub = null; await loadHubBotAskRules(); out.old = page.hubbotAskRulesSection.hidden;"
            "broken = '연결이 끊겼습니다'; await loadHubBotAskRules(); out.failed = [page.hubbotAskRulesSection.hidden, said, list.textContent];"
        )
        self.assertIn("이런 건 앞으로 묻지 마", out["empty"])
        self.assertEqual((out["shown"], out["old"]), (True, True))
        self.assertEqual(out["failed"], [False, "연결이 끊겼습니다", ""])

    def test_it_is_part_of_the_settings_dialog(self) -> None:
        self.assertNotIn("innerHTML", SCRIPT)
        self.assertNotIn("—", SCRIPT)
        dialog = (WEB / "markup/10-dialogs-core.html").read_text(encoding="utf-8")
        panel = dialog.split('id="hubbotPanelOps"', 1)[1].split('id="hubbotPanelMemories"', 1)[0]
        self.assertIn('id="hubbotAskRulesList"', panel)
        self.assertIn(SCRIPT, (ROOT / "dashboard.html").read_text(encoding="utf-8"))
        self.assertIn("void loadHubBotAskRules();", (WEB / "js/70-hubbot-drawer.js").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
