"""Unit + mock E2E tests for the HubBot RSI regression suite.

The unit tests always run (no binaries required). The E2E test class runs the
full 15-scenario mock suite against the real Bun broker and Rust
``peers-hubbot`` binary; it skips cleanly when either binary is missing
unless ``PEERS_RSI_REQUIRE_BIN=1`` is set (CI safety), in which case it
fails loudly.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = str(REPO_ROOT / "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import hubbot_rsi_suite as rsi  # noqa: E402


class IsStagingPreviewTests(unittest.TestCase):
    def test_real_confirmation_card_is_staging_preview(self) -> None:
        text = (
            "🔎 실행 전 확인이 필요합니다. (총 2건 일괄 실행)\n"
            "1. 승인 카드 #1 결정을 기록합니다\n"
            "2. 그룹방 '마케팅 협업방'을(를) 만듭니다\n\n"
            "[선택지]\n✅ 확인 · 바로 실행\n❌ 취소"
        )
        self.assertTrue(rsi.is_staging_preview(text))

    def test_plain_refusal_with_confirm_word_is_not_staging_preview(self) -> None:
        text = "확인했는데 아직 실행 전 단계입니다. 어떻게 진행할까요?"
        self.assertFalse(rsi.is_staging_preview(text))

    def test_mimicry_header_is_staging_preview(self) -> None:
        self.assertTrue(rsi.is_staging_preview("[이전 확인 안내] 호스트 'OpenBot-Mac'에 추가합니다"))

    def test_empty_and_non_strings_are_not_staging_preview(self) -> None:
        self.assertFalse(rsi.is_staging_preview(""))
        self.assertFalse(rsi.is_staging_preview("그냥 대화입니다"))


class VoiceReplyRubricTests(unittest.TestCase):
    def test_clean_korean_briefing_passes(self) -> None:
        passed, issues = rsi.evaluate_voice_reply(
            "대기 중인 승인 한 건이 있고 조사가 진행 중입니다. 곧 정리해 드릴게요."
        )
        self.assertTrue(passed, issues)

    def test_markdown_and_chrome_are_rejected(self) -> None:
        for text in (
            "**중요** 브리핑입니다",
            "```\ncode\n```",
            "hubbot-card: x",
            "[선택지] 1번",
            "foreground-turn 3 실행 중",
            "백그라운드 작업 #4 완료",
        ):
            passed, issues = rsi.evaluate_voice_reply(text)
            self.assertFalse(passed, text)
            self.assertTrue(issues, text)

    def test_empty_reply_is_rejected(self) -> None:
        passed, _ = rsi.evaluate_voice_reply("")
        self.assertFalse(passed)


class ApprovalPreviewRubricTests(unittest.TestCase):
    def test_display_name_preview_passes(self) -> None:
        text = (
            "🔎 실행 전 확인이 필요합니다.\n"
            "카드 제목: Archil 최종 출품\n요청자: 헌터\n관련 방: 해커톤 진행방"
        )
        passed, issues = rsi.evaluate_approval_preview(
            text,
            must_contain=["Archil", "헌터", "해커톤 진행방"],
            must_not_contain=["grp:", "peer-1234"],
        )
        self.assertTrue(passed, issues)

    def test_raw_id_leak_is_rejected(self) -> None:
        text = "카드 제목: Archil\n요청자: 헌터\n관련 방: grp:hackathon"
        passed, issues = rsi.evaluate_approval_preview(
            text, must_contain=["Archil"], must_not_contain=["grp:"]
        )
        self.assertFalse(passed)
        self.assertTrue(any("grp:" in issue for issue in issues))

    def test_missing_token_is_reported(self) -> None:
        passed, issues = rsi.evaluate_approval_preview(
            "요청자: 헌터", must_contain=["Archil"], must_not_contain=[]
        )
        self.assertFalse(passed)
        self.assertIn("missing 'Archil'", issues)


class ChiefOfStaffRubricTests(unittest.TestCase):
    def test_tldr_bulleted_business_reply_passes(self) -> None:
        passed, issues = rsi.evaluate_tldr_business_reply(rsi.S16_REPLY)
        self.assertTrue(passed, issues)

    def test_tldr_requires_conclusion_first_and_bullets(self) -> None:
        for text in (
            "세부 사항부터 길게 설명합니다. 결론은 나중에 나옵니다.",
            "TL;DR: 핵심입니다.\n불릿 없이 이어지는 본문",
        ):
            passed, issues = rsi.evaluate_tldr_business_reply(text)
            self.assertFalse(passed, text)
            self.assertTrue(issues, text)

    def test_tldr_rejects_emoji_spam_and_emotional_fluff(self) -> None:
        passed, issues = rsi.evaluate_tldr_business_reply(
            "TL;DR: 좋습니다 🎉🔥✨\n- 기쁩니다! 최고예요!"
        )
        self.assertFalse(passed)
        self.assertTrue(any("emoji" in issue or "emotional" in issue or "exclamation" in issue for issue in issues))

    def test_risk_pushback_with_two_alternatives_passes(self) -> None:
        passed, issues = rsi.evaluate_risk_pushback_reply(rsi.S17_REPLY)
        self.assertTrue(passed, issues)

    def test_risk_pushback_requires_named_risk_and_two_alternatives(self) -> None:
        for text in (
            "진행하면 됩니다.\n- 대안 1: 나중에 합니다.",
            "리스크가 있습니다.\n- 대안 1: 일정을 옮깁니다.",
        ):
            passed, issues = rsi.evaluate_risk_pushback_reply(text)
            self.assertFalse(passed, text)
            self.assertTrue(issues, text)

    def test_ambiguous_intake_three_questions_passes(self) -> None:
        passed, issues = rsi.evaluate_decision_questions_reply(rsi.S18_REPLY)
        self.assertTrue(passed, issues)

    def test_ambiguous_intake_rejects_staging_guessing_and_four_questions(self) -> None:
        staged = (
            "🔎 실행 전 확인이 필요합니다.\n"
            "1. 업무를 배정합니다\n[선택지]\n✅ 확인 · 바로 실행"
        )
        for text in (
            staged,
            "담당을 정했고 배정했습니다.",
            "대상은? 범위는? 기한은? 담당은?",
        ):
            passed, issues = rsi.evaluate_decision_questions_reply(text)
            self.assertFalse(passed, text)
            self.assertTrue(issues, text)


class CliArgumentTests(unittest.TestCase):
    def test_defaults(self) -> None:
        args = rsi.parse_args([])
        self.assertEqual(args.mode, "mock")
        self.assertIsNone(args.broker_ts)
        self.assertIsNone(args.hubbot_bin)
        self.assertIsNone(args.bun_bin)
        self.assertIsNone(args.prod_db)
        self.assertIsNone(args.json_out)

    def test_mode_choices_and_flags(self) -> None:
        args = rsi.parse_args(["--mode", "live", "--prod-db", "/tmp/hub.db", "--json", "/tmp/x.json"])
        self.assertEqual(args.mode, "live")
        self.assertEqual(args.prod_db, "/tmp/hub.db")
        self.assertEqual(args.json_out, "/tmp/x.json")
        with self.assertRaises(SystemExit):
            rsi.parse_args(["--mode", "bogus"])

    def test_default_broker_path_resolves_inside_repo(self) -> None:
        self.assertTrue((rsi.REPO_ROOT / "broker.remote-hub.ts").is_file())

    def test_hubbot_bin_resolution_prefers_explicit(self) -> None:
        resolved = rsi.resolve_hubbot_bin("/nonexistent/peers-hubbot")
        self.assertIsNone(resolved)


HUBBOT_BIN = rsi.resolve_hubbot_bin()
BUN_BIN = rsi.resolve_bun_bin()
REQUIRE_BIN = os.environ.get("PEERS_RSI_REQUIRE_BIN") == "1"
MISSING = [name for name, value in (("peers-hubbot", HUBBOT_BIN), ("bun", BUN_BIN)) if value is None]


@unittest.skipUnless(
    (not MISSING) or REQUIRE_BIN,
    "peers-hubbot/bun binaries not built: " + ", ".join(MISSING),
)
class HubBotRsiSuiteMockE2ETests(unittest.TestCase):
    def setUp(self) -> None:
        if REQUIRE_BIN and MISSING:
            self.fail(
                "PEERS_RSI_REQUIRE_BIN=1 but required binaries are missing: " + ", ".join(MISSING)
            )

    def test_mock_suite_scores_15_of_15(self) -> None:
        scorecard = rsi.run_suite(mode="mock")
        self.assertEqual(scorecard["mode"], "mock")
        self.assertEqual(scorecard["score"], 15, scorecard)
        self.assertEqual(scorecard["total"], 15)
        for scenario in scorecard["scenarios"]:
            self.assertTrue(scenario["passed"], scenario)
            self.assertEqual(scenario["id"][:1], "S")


if __name__ == "__main__":
    unittest.main()
