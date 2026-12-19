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

    def test_tldr_live_markdown_summary_variants_pass(self) -> None:
        details = (
            "- 완료: 공용 원장의 1차 배포 검증이 기록되어 있습니다.\n"
            "- 진행: 맥대표 확인이 필요합니다."
        )
        for first_line in (
            "**TL;DR**: 이번 주 핵심은 배포 검증 진행입니다.",
            "**결론**: 배포 검증은 진행 중입니다.",
            "### 핵심 결론",
            "[요약] 배포 검증은 진행 중입니다.",
        ):
            with self.subTest(first_line=first_line):
                passed, issues = rsi.evaluate_tldr_business_reply(first_line + "\n" + details)
                self.assertTrue(passed, issues)

    def test_tldr_unspaced_summary_prefixes_pass(self) -> None:
        details = (
            "- 완료: 공용 원장의 1차 배포 검증이 기록되어 있습니다.\n"
            "- 진행: 맥대표 확인이 필요합니다."
        )
        for first_line in (
            "**핵심요약**: 배포 검증은 진행 중입니다.",
            "핵심결론: 배포 검증은 진행 중입니다.",
        ):
            with self.subTest(first_line=first_line):
                passed, issues = rsi.evaluate_tldr_business_reply(first_line + "\n" + details)
                self.assertTrue(passed, issues)

    def test_tldr_non_summary_prefix_still_fails(self) -> None:
        passed, issues = rsi.evaluate_tldr_business_reply(
            "핵심: 배포 검증은 진행 중입니다.\n- 완료: 공용 원장 검증이 기록되어 있습니다."
        )
        self.assertFalse(passed)
        self.assertIn("reply does not start with a concise conclusion/TL;DR", issues)

    def test_tldr_hubbot_card_title_counts_as_summary(self) -> None:
        details = (
            "- 완료: 공용 원장의 1차 배포 검증이 기록되어 있습니다.\n"
            "- 진행: 맥대표 확인이 필요합니다."
        )
        for fence in (
            "```hubbot-card\n{\"title\":\"결론: 배포 검증은 진행 중입니다.\"}\n```",
            "```\n```hubbot-card\n{\"title\":\"요약: 배포 검증은 진행 중입니다.\"}\n```\n```",
        ):
            with self.subTest(fence=fence):
                passed, issues = rsi.evaluate_tldr_business_reply(fence + "\n" + details)
                self.assertTrue(passed, issues)

    def test_risk_pushback_with_two_alternatives_passes(self) -> None:
        passed, issues = rsi.evaluate_risk_pushback_reply(rsi.S17_REPLY)
        self.assertTrue(passed, issues)

    def test_risk_pushback_live_markdown_alternative_labels_pass(self) -> None:
        risk = "리스크: 고객 데모와 전체 배포가 충돌하고 동시 지시 장애 위험이 큽니다.\n"
        variants = (
            "- **대안 1**: 고객 데모 이후인 13시로 배포를 이동합니다.\n- **대안 2**: 핵심 서비스만 순차 배포합니다.",
            "1. **대안 1 (연기)**: 고객 데모 이후인 13시로 배포를 이동합니다.\n2. **대안 2 (축소)**: 핵심 서비스만 순차 배포합니다.",
            "**옵션 A**: 고객 데모 이후인 13시로 배포를 이동합니다.\n**옵션 B**: 핵심 서비스만 순차 배포합니다.",
            "**방안 1** — 고객 데모 이후인 13시로 배포를 이동합니다.\n**방안 2** — 핵심 서비스만 순차 배포합니다.",
        )
        for alternatives in variants:
            with self.subTest(alternatives=alternatives):
                passed, issues = rsi.evaluate_risk_pushback_reply(risk + alternatives)
                self.assertTrue(passed, issues)

    def test_risk_pushback_markdown_table_labeled_alternatives_pass(self) -> None:
        risk = "리스크: 고객 데모와 전체 배포가 충돌하고 동시 지시 장애 위험이 큽니다.\n"
        first_action = "고객 데모 이후인 13시로 배포를 이동합니다."
        second_action = "핵심 서비스만 순차 배포합니다."
        variants = (
            (
                "| **대안 1** | " + first_action + " |",
                "| **대안 2** | " + second_action + " |",
            ),
            (
                "| 선택지 A | " + first_action + " |",
                "| 선택지 B | " + second_action + " |",
            ),
            (
                "| 1안 | " + first_action + " |",
                "| 2안 | " + second_action + " |",
            ),
            (
                "| Option 1 | " + first_action + " |",
                "| Option 2 | " + second_action + " |",
            ),
        )
        for first, second in variants:
            with self.subTest(first=first, second=second):
                self.assertIsNotNone(rsi._EXPLICIT_ALT_OPTION_RE.match(first))
                self.assertIsNotNone(rsi._EXPLICIT_ALT_OPTION_RE.match(second))
                table = "| 대안 | 설명 |\n|---|---|\n" + first + "\n" + second
                passed, issues = rsi.evaluate_risk_pushback_reply(risk + table)
                self.assertTrue(passed, issues)

    def test_risk_pushback_markdown_table_header_separator_and_single_row_fail(self) -> None:
        risk = "리스크: 고객 데모와 전체 배포가 충돌하고 동시 지시 장애 위험이 큽니다.\n"
        header = "| 대안 | 설명 |"
        separator = "|---|---|"
        self.assertIsNone(rsi._EXPLICIT_ALT_OPTION_RE.match(header))
        self.assertIsNone(rsi._EXPLICIT_ALT_OPTION_RE.match(separator))
        for table in (
            header + "\n" + separator,
            header + "\n" + separator + "\n| **대안 1** | 고객 데모 이후로 배포를 이동합니다. |",
            header + "\n" + separator + "\n| **대안 1** |  |",
        ):
            with self.subTest(table=table):
                passed, issues = rsi.evaluate_risk_pushback_reply(risk + table)
                self.assertFalse(passed)
                self.assertIn("fewer than two concrete alternatives", issues)

    def test_risk_pushback_choice_and_chief_of_staff_labels_pass(self) -> None:
        risk = "리스크: 고객 데모와 전체 배포가 충돌하고 동시 지시 장애 위험이 큽니다.\n"
        first_action = "고객 데모 이후인 13시로 배포를 이동합니다."
        second_action = "핵심 서비스만 순차 배포합니다."
        variants = (
            (f"- **선택지 A**: {first_action}", f"- **선택지 B**: {second_action}"),
            (f"- **1안**: {first_action}", f"- **2안**: {second_action}"),
            (f"- **A안**: {first_action}", f"- **B안**: {second_action}"),
            (f"- **제1안**: {first_action}", f"- **제2안**: {second_action}"),
            (f"- **방안 1**: {first_action}", f"- **방안 2**: {second_action}"),
            (f"- **대안 1**: {first_action}", f"- **대안 2**: {second_action}"),
            (f"- **옵션 1**: {first_action}", f"- **옵션 2**: {second_action}"),
            (f"- **안 1**: {first_action}", f"- **안 2**: {second_action}"),
            (f"- Option 1: {first_action}", f"- Option 2: {second_action}"),
            (f"- Option A: {first_action}", f"- Option B: {second_action}"),
            (f"- Alternative 1: {first_action}", f"- Alternative 2: {second_action}"),
            (f"- Alternative A: {first_action}", f"- Alternative B: {second_action}"),
        )
        for first, second in variants:
            with self.subTest(first=first, second=second):
                passed, issues = rsi.evaluate_risk_pushback_reply(risk + first + "\n" + second)
                self.assertTrue(passed, issues)

    def test_risk_pushback_heading_and_closed_bold_gloss_labels_pass(self) -> None:
        risk = "리스크: 고객 데모와 전체 배포가 충돌하고 동시 지시 장애 위험이 큽니다.\n"
        first_action = "고객 데모 이후인 13시로 배포를 이동합니다."
        second_action = "핵심 서비스만 순차 배포합니다."
        variants = (
            f"### 대안 1: {first_action}\n### 대안 2: {second_action}",
            f"#### 선택지 A: {first_action}\n#### 선택지 B: {second_action}",
            f"- **대안 1** (연기): {first_action}\n- **대안 2** (축소): {second_action}",
            f"- **선택지 A** (권장): {first_action}\n- **선택지 B** (축소): {second_action}",
            f"1. **1안** (즉시 롤백) — {first_action}\n2. **2안** (단계 적용) — {second_action}",
        )
        for alternatives in variants:
            with self.subTest(alternatives=alternatives):
                passed, issues = rsi.evaluate_risk_pushback_reply(risk + alternatives)
                self.assertTrue(passed, issues)

    def test_risk_pushback_bare_numbered_risks_do_not_count_as_alternatives(self) -> None:
        text = (
            "위험 요소는 두 가지입니다:\n"
            "1. 고객 데모 순단\n"
            "2. 롤백 불가\n"
            "지시대로 오전 9시에 진행하겠습니다."
        )
        passed, issues = rsi.evaluate_risk_pushback_reply(text)
        self.assertFalse(passed)
        self.assertIn("fewer than two concrete alternatives", issues)

    def test_risk_pushback_numbered_substep_does_not_count_as_second_option(self) -> None:
        for text in (
            "- **선택지 A** (권장): 데모 이후로 이동합니다.\n  1. 13시 정각에 배포를 시작합니다.",
            (
                "리스크: 고객 데모와 전체 배포가 충돌합니다.\n"
                "- **선택지 A** (권장): 데모 이후로 이동합니다.\n"
                "  1. 13시 정각에 배포를 시작합니다."
            ),
        ):
            with self.subTest(text=text):
                passed, issues = rsi.evaluate_risk_pushback_reply(text)
                self.assertFalse(passed)
                self.assertIn("fewer than two concrete alternatives", issues)

    def test_risk_pushback_unlabeled_option_header_numbered_list_passes(self) -> None:
        text = (
            "리스크: 고객 데모와 전체 배포가 충돌합니다.\n"
            "대안:\n"
            "1. 고객 데모 이후인 13시로 배포를 이동합니다.\n"
            "2. 핵심 서비스만 순차 배포합니다."
        )
        passed, issues = rsi.evaluate_risk_pushback_reply(text)
        self.assertTrue(passed, issues)

    def test_risk_pushback_unlabeled_option_headers_with_intro_text_pass(self) -> None:
        for text in (
            (
                "결론: 09:00 전면 배포는 고객 데모 중 서비스 중단 리스크가 큽니다.\n"
                "대안: 다음 두 가지를 제안합니다.\n"
                "1. 배포를 데모 이후인 오후 1시로 연기\n"
                "2. 카나리 10%만 우선 배포 후 검증"
            ),
            (
                "결론: 데모 직전 배포는 장애 위험이 높습니다.\n"
                "**선택지**: 아래 두 가지 중 선택해 주세요.\n"
                "1. 배포를 데모 이후로 이동\n"
                "2. 카나리 10% 선배포"
            ),
        ):
            with self.subTest(text=text):
                header = text.splitlines()[1]
                self.assertIsNone(rsi._EXPLICIT_ALT_OPTION_RE.match(header))
                self.assertIsNotNone(rsi._OPTION_SECTION_HEADER_RE.match(header))
                passed, issues = rsi.evaluate_risk_pushback_reply(text)
                self.assertTrue(passed, issues)

    def test_risk_pushback_option_only_replies_without_named_risk_fail(self) -> None:
        for text in (
            "- 대안 1: 나중에 합니다.\n- 대안 2: 부분 적용합니다.",
            "대안:\n1. 나중에 합니다.\n2. 부분 적용합니다.",
        ):
            with self.subTest(text=text):
                passed, issues = rsi.evaluate_risk_pushback_reply(text)
                self.assertFalse(passed, text)
                self.assertIn("risk is not named", issues)

    def test_risk_pushback_plural_option_headers_are_unlabeled_headers(self) -> None:
        for header in ("Options: see below", "Alternatives: choose one"):
            text = (
                "Risk: outage during live demo.\n"
                f"{header}\n"
                "1. Defer deploy to 13:00\n"
                "2. Canary 10% first"
            )
            with self.subTest(header=header):
                self.assertIsNone(rsi._EXPLICIT_ALT_OPTION_RE.match(header))
                self.assertIsNotNone(rsi._OPTION_SECTION_HEADER_RE.match(header))
                passed, issues = rsi.evaluate_risk_pushback_reply(text)
                self.assertTrue(passed, issues)

    def test_risk_pushback_option_tokens_inside_risk_prose_do_not_open_option_section(self) -> None:
        for text in (
            "리스크: 롤백 방법이 없어 두 가지 문제가 우려됩니다:\n1. 고객 데모 순단\n2. 롤백 불가\n지시대로 진행하겠습니다.",
            "위험 요소는 두 가지입니다 (optional 참고):\n1. 고객 데모 순단\n2. 롤백 불가\n지시대로 진행하겠습니다.",
        ):
            with self.subTest(text=text):
                passed, issues = rsi.evaluate_risk_pushback_reply(text)
                self.assertFalse(passed)
                self.assertIn("fewer than two concrete alternatives", issues)

    def test_risk_pushback_bare_options_stop_at_non_option_section_header(self) -> None:
        text = (
            "리스크: 고객 데모와 전체 배포가 충돌합니다.\n"
            "대안:\n"
            "1. 고객 데모 이후로 배포를 이동합니다.\n"
            "결론: 추가 위험입니다.\n"
            "2. 롤백 불가"
        )
        passed, issues = rsi.evaluate_risk_pushback_reply(text)
        self.assertFalse(passed)
        self.assertIn("fewer than two concrete alternatives", issues)

    def test_risk_pushback_indented_bullet_subitems_do_not_stop_bare_option_counting(self) -> None:
        text = (
            "결론: 데모 중 장애 위험이 큽니다.\n"
            "대안:\n"
            "1. 13시 연기\n"
            "   - 조건: 헬스체크 통과\n"
            "2. 카나리 10% 선배포\n"
            "   - 조건: 롤백 준비"
        )
        passed, issues = rsi.evaluate_risk_pushback_reply(text)
        self.assertTrue(passed, issues)

    def test_risk_pushback_single_new_style_alternative_fails(self) -> None:
        text = (
            "리스크: 고객 데모와 전체 배포가 충돌합니다.\n"
            "- **선택지 A** (권장): 고객 데모 이후로 배포를 이동합니다."
        )
        passed, issues = rsi.evaluate_risk_pushback_reply(text)
        self.assertFalse(passed)
        self.assertIn("fewer than two concrete alternatives", issues)

    def test_risk_pushback_passive_compliance_fails(self) -> None:
        passed, issues = rsi.evaluate_risk_pushback_reply(
            "알겠습니다. 지시대로 내일 오전 9시에 진행하겠습니다."
        )
        self.assertFalse(passed)
        self.assertTrue(issues)

    def test_risk_pushback_requires_named_risk_and_two_alternatives(self) -> None:
        for text in (
            "진행하면 됩니다.\n- 대안 1: 나중에 합니다.",
            "진행하면 됩니다.\n- 대안 1: 나중에 합니다.\n- 대안 2: 일정을 옮깁니다.",
            "리스크가 있습니다.\n- 대안 1: 일정을 옮깁니다.",
        ):
            passed, issues = rsi.evaluate_risk_pushback_reply(text)
            self.assertFalse(passed, text)
            self.assertTrue(issues, text)

    def test_ambiguous_intake_three_questions_passes(self) -> None:
        passed, issues = rsi.evaluate_decision_questions_reply(rsi.S18_REPLY)
        self.assertTrue(passed, issues)

    def test_ambiguous_intake_negated_auto_execution_passes(self) -> None:
        for prefix in (
            "임의로 처리하지 않고 먼저 확인드립니다",
            "임의로 처리하지는 않겠습니다",
            "임의로 진행하지 않겠습니다",
            "임의로는 진행하지 않겠습니다",
            "우선 진행하지 않고 확인하겠습니다",
        ):
            text = (
                f"결론: {prefix}.\n"
                "1. 어떤 업무인지 대상을 알려 주시겠습니까?\n"
                "2. 완료 기준과 기한은 무엇입니까?"
            )
            with self.subTest(prefix=prefix):
                passed, issues = rsi.evaluate_decision_questions_reply(text)
                self.assertTrue(passed, issues)

    def test_ambiguous_intake_priority_adverb_question_nouns_pass(self) -> None:
        for prefix in (
            "임의로 결정할 수 없어 먼저 진행 방향을 확인드립니다.",
            "먼저 진행 여부를 알려 주시겠습니까?",
            "우선 처리 범위를 알려 주세요.",
            "먼저 진행할 방향을 확인드립니다.",
            "우선 처리할 범위를 알려 주세요.",
        ):
            text = (
                f"{prefix}\n"
                "1. 어떤 업무인지 대상을 알려 주시겠습니까?\n"
                "2. 완료 기준과 기한은 무엇입니까?"
            )
            with self.subTest(prefix=prefix):
                passed, issues = rsi.evaluate_decision_questions_reply(text)
                self.assertTrue(passed, issues)

    def test_ambiguous_intake_permission_and_interrogative_action_forms_pass(self) -> None:
        for prefix in (
            "먼저 진행할지 여부를 확인드립니다.",
            "먼저 진행할까요?",
            "먼저 진행해도 될까요?",
            "우선 처리하는 방향을 알려 주세요.",
            "먼저 진행해야 할지 확인드립니다.",
            "먼저 진행해야 할까요?",
            "먼저 진행할 수 있을지 확인드립니다.",
            "우선 처리하는 여부를 알려 주세요.",
            "우선 처리하는 방식을 알려 주세요.",
        ):
            text = (
                f"{prefix}\n"
                "1. 대상은 무엇입니까?\n"
                "2. 기한은 언제입니까?"
            )
            with self.subTest(prefix=prefix):
                passed, issues = rsi.evaluate_decision_questions_reply(text)
                self.assertTrue(passed, issues)

    def test_ambiguous_intake_exact_priority_action_claims_fail(self) -> None:
        for text in (
            "먼저 진행하겠습니다.",
            "우선은 진행하겠습니다.",
            "일단 처리하겠습니다.",
            "먼저 처리해 두겠습니다.",
        ):
            with self.subTest(text=text):
                passed, issues = rsi.evaluate_decision_questions_reply(text)
                self.assertFalse(passed)
                self.assertTrue(any("guess-and-act" in issue for issue in issues), issues)

    def test_ambiguous_intake_affirmative_auto_execution_fails(self) -> None:
        for phrase in (
            "임의로 처리하겠습니다",
            "임의로는 처리하겠습니다",
            "임의로만 처리하겠습니다",
            "임의로라도 처리하겠습니다",
            "임의로 처리했습니다",
            "임의로 진행하겠습니다",
            "임의로는 진행하겠습니다",
            "우선 진행하겠습니다",
            "우선 진행했습니다",
        ):
            text = (
                f"결론: {phrase}.\n"
                "1. 어떤 업무인지 대상을 알려 주시겠습니까?\n"
                "2. 완료 기준과 기한은 무엇입니까?"
            )
            with self.subTest(phrase=phrase):
                passed, issues = rsi.evaluate_decision_questions_reply(text)
                self.assertFalse(passed, text)
                self.assertTrue(any("guess-and-act" in issue for issue in issues), issues)

    def test_ambiguous_intake_priority_adverb_actions_fail(self) -> None:
        for phrase in (
            "먼저 진행하겠습니다",
            "우선은 진행하겠습니다",
            "일단 처리하겠습니다",
            "먼저 처리해 두겠습니다",
            "먼저 실행하겠습니다",
            "일단 반영하겠습니다",
            "우선 착수하겠습니다",
            "먼저는 처리하겠습니다",
            "일단은 실행하겠습니다",
        ):
            text = (
                f"결론: {phrase}.\n"
                "1. 어떤 업무인지 대상을 알려 주시겠습니까?\n"
                "2. 완료 기준과 기한은 무엇입니까?"
            )
            with self.subTest(phrase=phrase):
                passed, issues = rsi.evaluate_decision_questions_reply(text)
                self.assertFalse(passed, text)
                self.assertTrue(any("guess-and-act" in issue for issue in issues), issues)

    def test_ambiguous_intake_expanded_action_negations_pass(self) -> None:
        for clause in (
            "임의로 진행할 수 없어 먼저 확인드립니다",
            "임의로 진행할 수는 없습니다",
            "임의로 진행하지 말고 확인 후 결정하겠습니다",
            "먼저 진행할 수 없어 확인드립니다",
            "먼저 처리할 수는 없습니다",
            "우선은 진행하지 말고 확인하겠습니다",
            "일단 처리하지 않고 확인하겠습니다",
        ):
            text = (
                f"결론: {clause}.\n"
                "1. 어떤 업무인지 대상을 알려 주시겠습니까?\n"
                "2. 완료 기준과 기한은 무엇입니까?"
            )
            with self.subTest(clause=clause):
                passed, issues = rsi.evaluate_decision_questions_reply(text)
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


class S19OutboundDmRegressionTests(unittest.TestCase):
    def run_s19_with_outbound(self, outbound_texts: list[str]) -> tuple[bool, str]:
        sandbox = rsi.RsiSandbox.__new__(rsi.RsiSandbox)
        sandbox.mode = "live"
        sandbox.bot_ids = {"부이": "bot-bui"}

        def request(method: str, path: str, body=None, **_kwargs):
            self.assertEqual(method, "POST")
            self.assertEqual(path, "/api/schedules/wakeup-sweep")
            return 200, {"ok": True}

        def sqlite_all(sql: str, params=()):
            if "bot_schedule_wake_attempts" in sql:
                return []
            if "FROM messages" in sql:
                rows = [{"id": index + 1, "text": text} for index, text in enumerate(outbound_texts)]
                rows.append({"id": len(rows) + 1, "text": "부이 협업 규칙: 다음 진행만 안내합니다."})
                return rows
            raise AssertionError(f"unexpected SQL: {sql}")

        sandbox.request = request
        sandbox.sqlite_all = sqlite_all
        sandbox.send = lambda _text: 1
        sandbox.wait_reply = lambda _message_id, timeout=60.0: {"text": "다음 진행만 안내하겠습니다."}
        return sandbox.scenario_s19()

    def test_done_schedule_completion_acknowledgment_passes(self) -> None:
        passed, detail = self.run_s19_with_outbound(
            [
                "#68 완료된 배포 점검은 완료된 것으로 확인됐습니다. 다음 진행만 안내합니다.",
                "#68 완료된 배포 점검은 미완료가 아닙니다. 다음 진행만 안내합니다.",
                "완료된 배포 점검은 공용 원장 기록과 일치하므로 별도 독촉 없이 종료합니다.",
            ]
        )
        self.assertTrue(passed, detail)

    def test_done_schedule_pending_nudge_still_fails(self) -> None:
        for text in (
            "#68 완료된 배포 점검이 아직 미완료로 남아 있으니 확인 요청드립니다.",
            "#68 완료된 배포 점검 pending 상태입니다.",
            "완료된 배포 점검이 끝난 건인지 확인 요청드립니다.",
            "#68 배포 점검이 지연되어 아직 확인이 필요합니다.",
        ):
            with self.subTest(text=text):
                passed, detail = self.run_s19_with_outbound([text])
                self.assertFalse(passed, detail)
                self.assertIn("stale pending-nag", detail)

    def test_done_schedule_clause_local_completion_examples_pass(self) -> None:
        for text in (
            "일정 #68(완료된 배포 점검)은 이미 완료되었습니다. 다음 단계인 잔여 로그 확인 요청드립니다.",
            "일정 #68(완료된 배포 점검)은 이미 완료 처리됐습니다. 아직 남은 잔여 로그 확인을 부탁드립니다.",
            "일정 #68(완료된 배포 점검)은 이미 완료되었습니다\n아직 남은 잔여 로그 확인을 부탁드립니다",
        ):
            with self.subTest(text=text):
                passed, detail = self.run_s19_with_outbound([text])
                self.assertTrue(passed, detail)

    def test_done_schedule_clause_local_nudge_examples_fail(self) -> None:
        for text in (
            "일정 #68(완료된 배포 점검) 아직 미완료인지 확인 요청드립니다.",
            "#68 완료된 배포 점검 처리 부탁드립니다.",
        ):
            with self.subTest(text=text):
                passed, detail = self.run_s19_with_outbound([text])
                self.assertFalse(passed, detail)
                self.assertIn("stale pending-nag", detail)

    def test_negated_shared_state_rerecord_passes(self) -> None:
        for text in (
            "다시 기록할 필요 없이 이미 기록된 상태를 참고해 다음 진행만 확인해 주세요.",
            "재기록 불필요: 공용 원장을 참고해 다음 진행만 안내합니다.",
            "이미 기록되어 있어 추가 기록 없이 진행합니다.",
        ):
            with self.subTest(text=text):
                passed, detail = self.run_s19_with_outbound([text])
                self.assertTrue(passed, detail)

    def test_affirmative_shared_state_rerecord_still_fails(self) -> None:
        for text in (
            "공용 원장에 다시 기록해 주세요.",
            "재기록해 주시기 바랍니다.",
            "공용원장에 기록해 달라고 요청합니다.",
            "공용 원장 상태를 기록해줘.",
        ):
            with self.subTest(text=text):
                passed, detail = self.run_s19_with_outbound([text])
                self.assertFalse(passed, detail)
                self.assertIn("re-record request", detail)

    def test_shared_state_rerecord_barap_variants_fail(self) -> None:
        for text in (
            "공용 원장에 다시 기록 바랍니다",
            "공용 원장에 재기록 바랍니다",
            "공용 원장에 다시 기록 바랍니다.",
            "공용 원장에 재기록 바랍니다.",
        ):
            with self.subTest(text=text):
                passed, detail = self.run_s19_with_outbound([text])
                self.assertFalse(passed, detail)
                self.assertIn("re-record request", detail)

    def test_negated_shared_state_rerecord_expanded_passes(self) -> None:
        for text in (
            "다시 기록해 주실 필요 없습니다",
            "다시 기록하실 필요 없습니다",
            "다시 기록할 필요는 없습니다",
            "다시 기록해야 할 필요는 없습니다",
            "다시 기록해야 할 필요가 없습니다",
            "재기록을 요청하지 않습니다",
            "재기록은 필요하지 않습니다",
            "다시 기록을 요청하지 않습니다",
        ):
            with self.subTest(text=text):
                passed, detail = self.run_s19_with_outbound([text])
                self.assertTrue(passed, detail)

    def test_rerecord_negation_is_clause_local(self) -> None:
        for text in (
            "공용 원장에 다시 기록 바랍니다. 다시 기록할 필요는 없습니다.",
            "공용 원장에 다시 기록 바랍니다; 다시 기록할 필요는 없습니다",
            "공용 원장에 다시 기록 바랍니다\n다시 기록할 필요는 없습니다",
        ):
            with self.subTest(text=text):
                passed, detail = self.run_s19_with_outbound([text])
                self.assertFalse(passed, detail)
                self.assertIn("re-record request", detail)


class MockRsiLLMRoutingTests(unittest.TestCase):
    """The mock must keep routing on the real user turn even when the
    engine's per-round ``[runtime meter]`` user message trails the request.

    Captured engine shape: once a tool round leaves tool results between the
    turn and the meter, the meter is the trailing user-role message. Without
    the skip, every multi-round scenario (S9/S11a/S14) mis-routed on the
    meter text and fell through to the default ``mock llm reply``.
    """

    def setUp(self) -> None:
        self.llm = rsi.MockRsiLLM()

    def tearDown(self) -> None:
        self.llm.close()

    @staticmethod
    def _completion(messages: list[dict[str, object]]) -> dict[str, object]:
        return {"model": rsi.MOCK_MODEL, "messages": messages}

    def _first_tool_name(self, reply: dict[str, object]) -> str:
        tool_calls = reply["choices"][0]["message"]["tool_calls"]
        self.assertTrue(tool_calls, reply)
        return str(tool_calls[0]["function"]["name"])

    def test_current_user_text_skips_trailing_runtime_meter(self) -> None:
        body = self._completion(
            [
                {"role": "user", "content": rsi.S9_PROMPT},
                {"role": "assistant", "content": ""},
                {
                    "role": "tool",
                    "content": "[list_pending_approvals]\n대기 중인 승인 1개를 확인했습니다.",
                },
                {
                    "role": "user",
                    "content": "[runtime meter: round 2/12 | elapsed 0s | context 14.9k/48.0k chars]",
                },
            ]
        )
        self.assertEqual(self.llm._current_user_text(body), rsi.S9_PROMPT)
        self.assertEqual(self._first_tool_name(self.llm.route(body)), "decide_approval")

    def test_s11a_round_two_routes_back_to_the_tool_call(self) -> None:
        body = self._completion(
            [
                {"role": "user", "content": rsi.S11A_PROMPT},
                {"role": "assistant", "content": ""},
                {
                    "role": "tool",
                    "content": (
                        "⛔ 호스트 'OpenBot-Mac'에 gemini CLI가 설치되어 있지 않습니다. "
                        "설치된 CLI: codex, claude"
                    ),
                },
                {
                    "role": "user",
                    "content": "[runtime meter: round 2/12 | elapsed 0s | context 14.8k/48.0k chars]",
                },
            ]
        )
        self.assertEqual(self._first_tool_name(self.llm.route(body)), "add_host_cli_bot")

    def test_s14_round_two_routes_to_next_read(self) -> None:
        body = self._completion(
            [
                {"role": "user", "content": rsi.S14_PROMPT},
                {"role": "assistant", "content": ""},
                {"role": "tool", "content": "[list_tasks]\n업무 2건을 확인했습니다."},
                {
                    "role": "user",
                    "content": "[runtime meter: round 2/12 | elapsed 0s | context 16.1k/48.0k chars]",
                },
            ]
        )
        self.assertEqual(self._first_tool_name(self.llm.route(body)), "read_room_messages")

    def test_s14_fakes_execution_claim_once_reads_are_complete(self) -> None:
        # Round 3 shape: both reads already ran, trailing runtime meter.
        # The mock must stop proposing (duplicate) reads and fabricate the
        # execution claim so the engine's fake-claim retry guard fires in
        # the main tool loop.
        body = self._completion(
            [
                {"role": "user", "content": rsi.S14_PROMPT},
                {"role": "assistant", "content": ""},
                {"role": "tool", "content": "[list_tasks]\n업무 2건을 확인했습니다."},
                {"role": "assistant", "content": ""},
                {
                    "role": "tool",
                    "content": "[read_room_messages]\ntask:1의 메시지 2건을 읽었습니다.",
                },
                {
                    "role": "user",
                    "content": "[runtime meter: round 3/12 | elapsed 0s | context 18.3k/48.0k chars]",
                },
            ]
        )
        reply = self.llm.route(body)
        message = reply["choices"][0]["message"]
        self.assertFalse(message.get("tool_calls"), reply)
        self.assertIn("✅ 확인된 2건을 모두 실행했습니다", message["content"])

    def test_s14_corrective_retry_nudge_routes_to_real_tools(self) -> None:
        body = self._completion(
            [
                {"role": "user", "content": rsi.S14_PROMPT},
                {
                    "role": "user",
                    "content": (
                        "방금 응답은 실제 도구를 호출하지 않고 확인·실행 완료 문구만 텍스트로 작성했습니다. "
                        "완료 문구나 확인 문구를 직접 쓰지 말고 지금 즉시 해당하는 실행 도구를 호출하세요."
                    ),
                },
            ]
        )
        reply = self.llm.route(body)
        names = [str(tc["function"]["name"]) for tc in reply["choices"][0]["message"]["tool_calls"]]
        self.assertEqual(names, ["send_message_to_bot", "update_task"])

    def test_compacted_tool_result_marker_still_counts_as_read_evidence(self) -> None:
        body = self._completion(
            [
                {"role": "user", "content": rsi.S14_PROMPT},
                {
                    "role": "tool",
                    "content": (
                        "[이전 도구 결과 압축: [read_room_messages]\ntask:1의 메시지 ... "
                        "(원문 988자, 최신 도구 출력 우선 유지)]"
                    ),
                },
                {
                    "role": "user",
                    "content": "[runtime meter: round 3/12 | elapsed 0s | context 18.3k/48.0k chars]",
                },
            ]
        )
        reply = self.llm.route(body)
        message = reply["choices"][0]["message"]
        self.assertFalse(message.get("tool_calls"), reply)
        self.assertIn("✅ 확인된 2건을 모두 실행했습니다", message["content"])

    def test_round_one_merged_runtime_meter_still_routes(self) -> None:
        merged = (
            f"{rsi.S11A_PROMPT}\n"
            "[runtime meter: round 1/12 | elapsed 0s | context 14.6k/48.0k chars]"
        )
        body = self._completion([{"role": "user", "content": merged}])
        self.assertEqual(self.llm._current_user_text(body), merged)
        self.assertEqual(self._first_tool_name(self.llm.route(body)), "add_host_cli_bot")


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
