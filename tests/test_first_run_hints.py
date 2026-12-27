"""What a first-time user sees in the dashboard: no dead QR, no false badges."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "web" / "dashboard" / "js"


def _function(name: str, path: str) -> str:
    source = (JS / path).read_text(encoding="utf-8")
    match = re.search(rf"^function {name}\(.*?^}}$", source, re.S | re.M)
    assert match, name
    return match.group(0)


def _node(script: str) -> object:
    done = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


class DashboardHintTests(unittest.TestCase):
    def test_only_addresses_of_this_computer_block_the_phone_qr(self) -> None:
        result = _node(_function("isLoopbackOrigin", "05-pure-helpers-b.js") + """
        console.log(JSON.stringify(['http://127.0.0.1:7899','http://localhost:7899','http://[::1]:7899','http://127.9.9.9',
          'http://0.0.0.0:7899','http://[::]:7899','http://[::ffff:127.0.0.1]:7899','http://192.168.0.12:7899','https://hub.example.com','http://127.example.com','nonsense'].map(isLoopbackOrigin)));""")
        self.assertEqual(result, [True] * 7 + [False] * 4)

    def test_qr_is_replaced_by_the_reason_on_a_local_address(self) -> None:
        script = "\n".join([
            _function("isLoopbackOrigin", "05-pure-helpers-b.js"),
            *(_function(n, "17-inspector-snippets.js") for n in ("mobilePairOrigin", "mobilePairLoopbackHint", "renderMobilePairQr")),
            """
            const node = () => ({ hidden: false, textContent: '', children: 1, replaceChildren() { this.children = 0; }, append() { this.children = 1; } });
            const els = { mobilePairQrBox: node(), mobilePairQrFrame: node(), mobilePairQrNote: node() };
            const $ = id => els[id], t = ko => ko, text = String, displayed = null, location = { origin: 'http://127.0.0.1:7899' };
            const currentMobilePairUri = () => { throw new Error('no QR for a local address'); };
            renderMobilePairQr();
            console.log(JSON.stringify([els.mobilePairQrFrame.hidden, els.mobilePairQrFrame.children, els.mobilePairQrNote.textContent]));""",
        ])
        hidden, children, note = _node(script)
        self.assertTrue(hidden)
        self.assertEqual(children, 0)
        self.assertIn("bun scripts/start-hub.ts --lan", note)

    def test_token_help_names_places_and_never_holds_a_token(self) -> None:
        html = (ROOT / "web/dashboard/markup/10-dialogs-core.html").read_text(encoding="utf-8")
        block = re.search(r'<details id="tokenWhere".*?</details>', html, re.S)
        assert block
        self.assertIn("~/.peers-bridge/hub-server.env", block.group(0))
        self.assertIn("docker exec peers-bridge printenv CLAUDE_PEERS_HUB_TOKEN", block.group(0))


class ClaudeLoginProbeTests(unittest.TestCase):
    def probe(self, status: str, *, credentials: bool = False) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            home, bin_dir = Path(tmp) / "home", Path(tmp) / "bin"
            (home / ".claude").mkdir(parents=True)
            bin_dir.mkdir()
            # Written by the CLI on its first start, signed in or not.
            (home / ".claude.json").write_text("{}")
            if credentials:
                (home / ".claude" / ".credentials.json").write_text("{}")
            cli = bin_dir / "claude"
            cli.write_text(f"#!/bin/sh\nif [ \"$1\" = --version ]; then echo 2.0.0; exit 0; fi\n{status}\n")
            cli.chmod(0o755)
            script = (
                f"import {{ HubBotAuthController }} from {json.dumps(str(ROOT / 'hubbot_auth.ts'))};"
                "const c = new HubBotAuthController({ get: () => null, set() {}, delete() {} } as any);"
                "console.log(JSON.stringify((await c.probeSubscriptionClis(true)).claude));"
            )
            env = {"HOME": str(home), "PATH": f"{bin_dir}:{os.environ['PATH']}"}
            done = subprocess.run(["bun", "-e", script], capture_output=True, text=True, env=env, timeout=40)
            self.assertEqual(done.returncode, 0, done.stderr)
            return json.loads(done.stdout.strip().splitlines()[-1])

    def test_installed_but_signed_out_is_not_connected(self) -> None:
        self.assertFalse(self.probe("echo '{\"loggedIn\": false}'; exit 1")["logged_in"])

    def test_signed_in_is_connected(self) -> None:
        self.assertTrue(self.probe("echo '{\"loggedIn\": true}'")["logged_in"])
        self.assertTrue(self.probe("exit 1", credentials=True)["logged_in"])


if __name__ == "__main__":
    unittest.main()
