"""Parity tests for Track A morning guards (`hubbot_shared.ts`).

Covers:
1. Recent executed outreach dedup cooldown (§1.A) including alias -> canonical peer ID
   normalization, #5616 complaint suppression, benign ping suppression, distinct
   directive allowance, explicit resend allowance, and non-blocking `handlePending`.
2. User-directed single-peer status-inquiry confirmation relaxation (§1.B) plus
   directive/mutation blocklist, mixed-round guard, and multi-bot fan-out guard.
3. Silent reply markers (§2): background watchdog suppression (#5652), false-positive
   safety on mid-sentence Korean mentions, and foreground silent-reply rewrite.
4. KST timestamp localization (§3): `formatIsoInUserTimeZone`, `formatDueAtLabel`,
   `formatBotSchedules`, `formatRoomMessages`, `formatSearchHits`, and confirmation
   previews while preserving raw ISO strings in `execution.data`.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import unittest
from typing import Any


REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SHARED_TS = REPO_ROOT / "hubbot_shared.ts"


def _run_bun_ts(script: str) -> dict[str, Any]:
    rendered = script.replace("__SHARED_PATH__", json.dumps(str(SHARED_TS)))
    proc = subprocess.run(
        ["bun", "-e", rendered],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"bun script failed (rc={proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    if not lines:
        raise AssertionError(f"bun script produced no stdout\nSTDERR:\n{proc.stderr}")
    return json.loads(lines[-1])


class HubBotMorningGuardsTsParityTests(unittest.TestCase):
    def test_silent_reply_marker_and_watchdog_verdict(self) -> None:
        data = _run_bun_ts(
            """
            import {
              isSilentReplyMarker,
              parseWatchdogBackgroundVerdict,
            } from __SHARED_PATH__;

            const samples = {
              empty: isSilentReplyMarker(""),
              spaces: isSilentReplyMarker("   "),
              silentExact: isSilentReplyMarker("[SILENT]"),
              silentDash: isSilentReplyMarker("[SILENT] — 이미 보고됨"),
              noAlert: isSilentReplyMarker("[NO_ALERT]"),
              noReply: isSilentReplyMarker("NO_REPLY: waiting"),
              korean5652: isSilentReplyMarker("[무응답 — 맥대표에게 제가 보낸 확인 요청에 대한 회신 대기 중]"),
              koreanParen: isSilentReplyMarker("(침묵) 특이사항 없음"),
              midSentenceSafe: isSilentReplyMarker("맥대표가 아직 무응답 상태라 13시에 다시 확인하겠습니다."),
              multiParagraphSafe: isSilentReplyMarker("[무응답 요약]\\n\\n상세 보고 본문입니다."),
              verdict5652: parseWatchdogBackgroundVerdict("[무응답 — 맥대표에게 제가 보낸 확인 요청에 대한 회신 대기 중]"),
              verdictEmpty: parseWatchdogBackgroundVerdict(""),
              verdictNormal: parseWatchdogBackgroundVerdict("맥대표가 아직 무응답 상태라 13시에 다시 확인하겠습니다."),
            };
            console.log(JSON.stringify(samples));
            """
        )
        self.assertFalse(data["empty"])
        self.assertFalse(data["spaces"])
        self.assertTrue(data["silentExact"])
        self.assertTrue(data["silentDash"])
        self.assertTrue(data["noAlert"])
        self.assertTrue(data["noReply"])
        self.assertTrue(data["korean5652"])
        self.assertTrue(data["koreanParen"])
        self.assertFalse(data["midSentenceSafe"])
        self.assertFalse(data["multiParagraphSafe"])
        self.assertEqual(data["verdict5652"], {"silent": True, "text": ""})
        self.assertEqual(data["verdictEmpty"], {"silent": True, "text": ""})
        self.assertFalse(data["verdictNormal"]["silent"])
        self.assertIn("무응답 상태", data["verdictNormal"]["text"])

    def test_kst_timestamp_helpers_preserve_raw_data(self) -> None:
        # 3A-2b final cutover: the engine tool-message formatting moved out of
        # scope with hubbot_engine.ts; the KST helpers live in hubbot_shared.ts.
        data = _run_bun_ts(
            """
            import {
              formatDueAtLabel,
              formatIsoInUserTimeZone,
            } from __SHARED_PATH__;

            const iso = "2026-12-16T00:22:20Z";
            const now = Date.parse("2026-12-15T23:22:20Z");
            console.log(JSON.stringify({
              kstDirect: formatIsoInUserTimeZone(iso, "Asia/Seoul"),
              utcDirect: formatIsoInUserTimeZone(iso, "UTC"),
              invalidDirect: formatIsoInUserTimeZone("not-a-date", "Asia/Seoul"),
              dueKst: formatDueAtLabel(iso, now, "Asia/Seoul"),
              dueDefaultUtc: formatDueAtLabel(iso, now),
              dueNull: formatDueAtLabel(null, now),
            }));
            """
        )
        self.assertEqual(data["kstDirect"], "2026-12-16 09:22 KST")
        self.assertEqual(data["utcDirect"], "2026-12-16 00:22 UTC")
        self.assertEqual(data["invalidDirect"], "not-a-date")
        self.assertTrue(data["dueKst"].startswith("2026-12-16 09:22 KST ("))
        self.assertNotIn("UTC", data["dueKst"])
        self.assertTrue(data["dueDefaultUtc"].startswith("2026-12-16 00:22 UTC ("))
        self.assertEqual(data["dueNull"], "")

    def test_foreground_silent_rewrite_and_outreach_helpers(self) -> None:
        # 3A-2b final cutover: hubbot_engine.ts is gone. The engine-level
        # ask_bot_status gating/dedup rounds are covered by the Rust parity
        # suites; the shared helpers below stay under test here.
        data = _run_bun_ts(
            """
            import {
              HUBBOT_FOREGROUND_SILENT_REPLY_FALLBACK,
              formatAskBotStatusWireText,
              isSilentReplyMarker,
              userRequestsOutreachResend,
            } from __SHARED_PATH__;

            const topic = "Shipmas";
            const question = "현재 진행 상태와 막힌 점을 알려주세요";
            const newline = String.fromCharCode(10);
            console.log(JSON.stringify({
              fallbackConst: HUBBOT_FOREGROUND_SILENT_REPLY_FALLBACK,
              exportedWire: formatAskBotStatusWireText(` ${topic} `, ` ${question} `),
              expectedWire: `[상태 확인 요청 · ${topic}]${newline}${question}${newline}(현황·진행 상태 회신 전용 — 신규 작업 실행 금지)`,
              resendDetected: userRequestsOutreachResend("다시 보내줘"),
              resendPlainNotDetected: userRequestsOutreachResend("상태 확인해줘"),
              silentMarkerKorean: isSilentReplyMarker("[무응답 — 맥대표에게 제가 보낸 확인 요청에 대한 회신 대기 중]"),
              normalReplyNotSilent: isSilentReplyMarker("맥대표가 아직 무응답 상태라 13시에 다시 확인하겠습니다."),
            }));
            """
        )
        expected_wire = "[상태 확인 요청 · Shipmas]\n현재 진행 상태와 막힌 점을 알려주세요\n(현황·진행 상태 회신 전용 — 신규 작업 실행 금지)"
        self.assertEqual(data["fallbackConst"], "현재 추가로 보고할 변동 사항이 없으며, 앞서 보낸 요청의 회신을 대기 중입니다.")
        self.assertEqual(data["exportedWire"], expected_wire)
        self.assertEqual(data["expectedWire"], expected_wire)
        self.assertTrue(data["resendDetected"])
        self.assertFalse(data["resendPlainNotDetected"])
        self.assertTrue(data["silentMarkerKorean"])
        self.assertFalse(data["normalReplyNotSilent"])


if __name__ == "__main__":
    unittest.main()
