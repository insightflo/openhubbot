"""Regression tests for Issue #225: extractUserCode must not treat OAuth URL
query params (e.g. ``?code=true``) or boolean literals as device user codes."""

from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CASES = [
    ("https://claude.ai/oauth/authorize?code=true&client_id=abc&code_challenge=xyz", None),
    ("Open this URL: https://claude.ai/oauth/authorize?code=true&response_type=code", None),
    ("code=true", None),
    ("code: false", None),
    ("code: null", None),
    ("Enter code: ABCD-1234", "ABCD-1234"),
    ("Your one-time user code is WXYZ-9876", "WXYZ-9876"),
    ("Your user code is WXYZ-9876", "WXYZ-9876"),
    ("일회용 코드: AB12-CD34", "AB12-CD34"),
    ("코드: 4829-1034", "4829-1034"),
    ("ABCD-EFGH", "ABCD-EFGH"),
    ("Visit https://claude.ai/device?code=true then enter code: AB12-CD34", "AB12-CD34"),
]

SCRIPT = """
import { extractUserCode } from "./hubbot_auth.ts";
const cases = JSON.parse(await Bun.stdin.text());
console.log(JSON.stringify(cases.map((c) => extractUserCode(c))));
"""


@unittest.skipUnless(shutil.which("bun"), "bun not installed")
class ExtractUserCodeTest(unittest.TestCase):
    def test_cases(self) -> None:
        inputs = [c[0] for c in CASES]
        proc = subprocess.run(
            ["bun", "-e", SCRIPT],
            input=json.dumps(inputs), cwd=ROOT, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        got = json.loads(proc.stdout.strip().splitlines()[-1])
        for (text, expected), actual in zip(CASES, got):
            with self.subTest(text=text):
                self.assertEqual(actual, expected)


if __name__ == "__main__":
    unittest.main()
